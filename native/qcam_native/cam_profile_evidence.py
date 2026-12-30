"""Project measured stepped profiles onto the exact local CAM occurrences."""

from collections import Counter
from html import escape

from qcam_core import stepped_profiles
from qcam_core.study_report import volume_text

from .design import RESULT, WARNING
from .qt_compat import QtWidgets as W
from .region_canvas import ProfileSection
from .setup_widgets import box, label


_COUNTERBORE_STATUS = {"full": "Full nominal", "partial": "Partial nominal", "unresolved": "Unresolved"}
_UNASSESSED = "Compound coverage unassessed"
_STAGES = ("Wide entry", "Pilot")
_LIMITS = ("Nominal disk envelope only. Physical entry, approach, shoulder transition, shafts and holders, "
           "registration, fixture, machine clearance and real stock are unassessed.")


def counterbore_index(study):
    """Index unique results; callers look them up by the full verified Profile."""
    results = study.counterbores
    count = Counter(result.profile for result in results)
    return {result.profile: result for result in results
            if count[result.profile] == 1 and result.library_sha256 == study.library.sha256}


def counterbore_summary(profiles, study):
    results = counterbore_index(study)
    counts = Counter(results[profile].status for profile in profiles if profile in results)
    return "   ·   ".join(f"{counts[status]} {name.lower()}"
                          for status, name in _COUNTERBORE_STATUS.items() if counts[status])


def index_compounds(body, study):
    """Build a source-bound index for one browser or comparison invocation."""
    if (body is None or not body.regions or body.key != study.source_key
            or body.index.geometry_digest != study.geometry):
        return {}
    try:
        profiles = stepped_profiles.verified(body)
    except ValueError:
        return {}
    if not profiles or any((profile.source_key, profile.geometry) != (study.source_key, study.geometry)
                           for profile in profiles):
        return {}
    result = {}
    for index, choice in enumerate(study.choices):
        match = stepped_profiles.member(profiles, choice.hole.faces)
        if match is not None:
            result[index] = match
    return result


def _vector(values):
    return ", ".join("0" if abs(value) < 1e-12 else f"{value:.6g}" for value in values)


def _volume(assessment):
    return (f"Nominal {volume_text(assessment.nominal_mm3)} mm³   ·   "
            f"Covered {volume_text(assessment.covered_mm3)} mm³   ·   "
            f"Remaining {volume_text(assessment.remaining_mm3)} mm³")


def _assignment(stage, *, compact=False):
    if stage.tool is None:
        return "Unavailable" if compact else f"Unavailable   ·   {stage.reason}"
    cutter = stage.tool
    record = f"Row {cutter.row} · Ø{cutter.diameter:.6g} mm ({len(stage.ties)} tied)"
    return record if compact else "Covered   ·   " + record


def _record_details(role, stage):
    if stage.tool is None:
        return f"{role}: {stage.reason}"
    cutter = stage.tool
    name = cutter.description or cutter.label
    tied = ", ".join(f"Row {tool.row} ({tool.guid})" for tool in stage.ties)
    return (f"{role}: Row {cutter.row} · {name}\nFusion ID {cutter.guid} · "
            f"LCF {cutter.flute:.12g} mm · {stage.candidates} eligible\nTied records: {tied}")


def _dimensions(role, stage, start):
    end = start + stage.depth_mm
    return (f"{role} F{stage.face + 1} · Ø{stage.start_diameter_mm:.6g} mm · "
            f"{start:.6g}–{end:.6g} mm · LCF ≥ {end:.6g} mm")


class CompoundPanel(W.QWidget):
    """Whole-opening evidence alongside the legacy local wall details."""
    def __init__(self):
        super().__init__()
        row = box(self, horizontal=True, spacing=12)
        self.section = ProfileSection()
        row.addWidget(self.section)
        notes = box(spacing=2)
        row.addLayout(notes, 1)
        self.scope = label("", "warning", True)
        self.detail = label("", "", True)
        self.detail.setAccessibleName("Compound opening evidence")
        notes.addWidget(self.scope)
        notes.addWidget(self.detail)
        self.hide()

    def present(self, match, *, assessment=None, sides=None, concise=False):
        if match is None:
            self.scope.clear()
            self.detail.clear()
            self.detail.setToolTip("")
            self.detail.setAccessibleDescription("")
            self.section.present()
            self.hide()
            return
        profile, index = match
        if assessment is not None or (sides is not None and any(result is not None for result in sides)):
            self._present_counterbore(profile, index, assessment, sides, concise)
        else:
            self._present_unassessed(profile, index, concise)
        self.show()

    def _set_evidence(self, scope, lines, exact=(), *, full=False):
        self.scope.setText(scope)
        ink = f"color:{RESULT if full else WARNING}"
        if self.scope.styleSheet() != ink:
            self.scope.setStyleSheet(ink)
        self.detail.setText("\n".join(lines))
        description = "\n".join((scope, *lines, *exact))
        self.detail.setAccessibleDescription(description)
        self.detail.setToolTip("<qt>" + "<br>".join(escape(description).splitlines()) + "</qt>" if exact else "")

    def _present_unassessed(self, profile, index, concise):
        wall = profile.stages[index].face + 1
        role = "wider" if index == 0 else "lower"
        lines = [f"Measured {profile.kind}   ·   Selected wall F{wall} ({role} stage)   ·   Local result only"]
        if not concise:
            for stage in profile.stages:
                diameter = f"Ø{stage.start_diameter_mm:.6g}"
                if stage.kind == "cone":
                    diameter += f" → Ø{stage.end_diameter_mm:.6g}"
                lines.append(f"F{stage.face+1}   ·   {diameter} mm   ·   {stage.depth_mm:.6g} mm deep")
            if profile.shoulder_face is not None:
                lines[-1] += f"   ·   Shoulder F{profile.shoulder_face+1}"
            lines.append(f"Compound entry XYZ (mm)   {_vector(profile.entry_mm)}"
                         f"   ·   Outward axis   {_vector(profile.axis)}")
            self.section.present(profile, index)
        else:
            self.section.present()
        self._set_evidence(_UNASSESSED, lines)

    def _present_counterbore(self, profile, index, assessment, sides, concise):
        wide, pilot = profile.stages
        selected = profile.stages[index].face + 1
        local = " · Local result above" if sides is not None else ""
        lines = [f"Selected wall F{selected} ({_STAGES[index].lower()})   ·   "
                 f"Shoulder F{profile.shoulder_face + 1} at {wide.depth_mm:.6g} mm{local}",
                 f"Axial intervals and required reach (LCF) from wide mouth F{profile.entry_face + 1}"]
        dimensions = (_dimensions(_STAGES[0], wide, 0), _dimensions(_STAGES[1], pilot, wide.depth_mm))
        exact = [f"Wide mouth F{profile.entry_face + 1} at XYZ (mm) {_vector(profile.entry_mm)} · "
                 f"Outward axis {_vector(profile.axis)} · Pilot exit F{profile.exit_face + 1}"]
        self.section.present(None if concise else profile, None if concise else index, assessment=assessment)
        if sides is None:
            scope = "Counterbore · " + _COUNTERBORE_STATUS[assessment.status]
            lines.extend(f"{geometry}   ·   {_assignment(stage)}"
                         for geometry, stage in zip(dimensions, assessment.stages))
            lines.append(_volume(assessment))
            exact.extend(_record_details(role, stage) for role, stage in zip(_STAGES, assessment.stages))
        else:
            scope = "Counterbore · Whole opening"
            lines.append("   /   ".join(dimensions))
            for side, result in zip(("A", "B"), sides):
                if result is None:
                    lines.append(f"{side}   ·   {_UNASSESSED}")
                    continue
                assignments = (_STAGES[i] + " " + _assignment(stage, compact=True)
                               for i, stage in enumerate(result.stages))
                lines.append("   ·   ".join((side, _COUNTERBORE_STATUS[result.status], *assignments)))
                exact.append(f"{side}   ·   {_volume(result)}")
                exact.extend(_record_details(f"{side} {_STAGES[i]}", stage)
                             for i, stage in enumerate(result.stages))
        lines.append(_LIMITS)
        self._set_evidence(scope, lines, exact, full=assessment is not None and assessment.status == "full")

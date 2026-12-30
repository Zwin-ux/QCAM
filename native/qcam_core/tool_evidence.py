"""Read-only cutter and holder evidence for an existing automatic study."""

from dataclasses import dataclass, replace
import math
from typing import Literal

from qcam_core.catalog import MAX_EVENTS
from qcam_core.cutter_library import Cutter
from qcam_core.simulation import (
    EPS, Choice, PocketResidual, Study, _full_selection, _pocket_issue, _pocket_residual,
    _pocket_volume, _positive_length, _preview, _slot_flute_short, _slot_geometry_issue, excluded,
)
from qcam_core.study_report import report, status_of

# The simulator shares ranking work across repeated openings. A report pays
# for every occurrence, including every row of an unsupported feature.
MAX_PAIRS = 20_000
_SLOTS = ("Through slot", "Blind slot")


@dataclass(frozen=True, slots=True)
class Gap:
    """Measured distance from one boundary in the nominal model, in millimetres."""
    kind: Literal["too_wide", "too_narrow", "core", "short_flute"]
    rows: tuple[int, ...]
    difference_mm: float
    required_mm: float
    actual_mm: float


@dataclass(frozen=True, slots=True)
class PocketEnvelopeGroup:
    """Records sharing one nominal end envelope and its containment witness."""
    residual: PocketResidual
    records: tuple[Cutter, ...]
    contained_by: Cutter | None


@dataclass(frozen=True, slots=True)
class PocketOptions:
    total_records: int
    modeled_records: int
    groups: tuple[PocketEnvelopeGroup, ...]


@dataclass(frozen=True, slots=True)
class PocketRecordComparison:
    """Target gaps and signed remainder changes from the automatic preview."""
    target_depth_mm: float
    target_corner_radius_mm: float
    depth_gap_mm: float
    corner_radius_gap_mm: float
    depth_delta_mm3: float
    corners_delta_mm3: float
    remaining_delta_mm3: float
    same_envelope: bool


def _envelope_key(reach_mm: float, radius_mm: float) -> tuple[float, float]:
    # Comparing the gap can lose a small difference between two shorter
    # reaches when both are subtracted from a much larger target depth.
    return -reach_mm, radius_mm


def pocket_options(study: Study, index: int) -> PocketOptions | None:
    """Read the documented end envelopes for the selected Partial pocket."""
    if type(index) is not int or not 0 <= index < len(study.choices):
        raise ValueError("Choose a recognized feature by its original index.")
    choice = study.choices[index]
    if not choice.pocket or status_of(choice) != "partial":
        return None

    cutters = study.library.rows
    if len(cutters) > MAX_EVENTS:
        raise ValueError("The cutter library exceeds the record limit.")

    envelopes = {}
    modeled = 0
    matched_preview = False
    for cutter in cutters:
        residual = _pocket_residual(choice.hole, cutter)
        if residual is None:
            continue
        modeled += 1
        matched_preview = matched_preview or cutter is choice.preview
        key = _envelope_key(residual.reach_mm, residual.radius_mm)
        _, records = envelopes.setdefault(key, (residual, []))
        records.append(cutter)

    if not matched_preview or modeled != choice.preview_candidates:
        raise ValueError("The pocket options disagree with the study's partial coverage choice.")

    groups = []
    smallest_radius = math.inf
    smallest_cutter = None
    # Earlier groups reach at least as deep. Only a strictly smaller radius
    # can escape containment by the earliest group attaining the best radius.
    for _, (residual, records) in sorted(envelopes.items()):
        ordered = tuple(sorted(records, key=lambda cutter: (cutter.row, cutter.guid)))
        witness = smallest_cutter if residual.radius_mm >= smallest_radius else None
        if witness is None:
            smallest_radius, smallest_cutter = residual.radius_mm, ordered[0]
        groups.append(PocketEnvelopeGroup(residual, ordered, witness))

    return PocketOptions(len(cutters), modeled, tuple(groups))


def compare_pocket_record(choice: Choice, browsed: PocketEnvelopeGroup | None) -> PocketRecordComparison | None:
    """Compare an existing group from this exact pocket and library with its preview."""
    if browsed is None or not choice.pocket or status_of(choice) != "partial" or choice.tool is not None:
        return None
    preview = choice.pocket_residual
    if preview is None:
        return None

    hole = choice.hole
    residual = browsed.residual
    depth_delta = residual.depth_mm3 - preview.depth_mm3
    corners_delta = residual.corners_mm3 - preview.corners_mm3
    same_envelope = (_envelope_key(residual.reach_mm, residual.radius_mm)
                     == _envelope_key(preview.reach_mm, preview.radius_mm))
    return PocketRecordComparison(
        target_depth_mm=hole.depth,
        target_corner_radius_mm=hole.radius,
        depth_gap_mm=residual.depth_gap_mm,
        corner_radius_gap_mm=residual.radius_mm - hole.radius,
        depth_delta_mm3=depth_delta,
        corners_delta_mm3=corners_delta,
        remaining_delta_mm3=depth_delta + corners_delta,
        same_envelope=same_envelope,
    )


def _single_gap(hole, cutter):
    # Isolate the two existing dimension checks. The temporary copies never
    # change a study or participate in assignment, ranking or evidence rows.
    width_fails = bool(excluded(hole, replace(cutter, flute=hole.depth)))
    if hole.kind == "Through slot":
        # Changing the diameter would switch a narrow record to the exact
        # pool's numerical reach check and could hide a second failure.
        flute_fails = _slot_flute_short(hole, cutter)
    else:
        flute_fails = bool(excluded(hole, replace(cutter, diameter=hole.diameter)))
    if width_fails == flute_fails:
        return None
    if flute_fails:
        return "short_flute", hole.depth, cutter.flute
    if cutter.diameter > hole.diameter:
        return "too_wide", hole.diameter, cutter.diameter
    if hole.kind == "Through slot":
        return "too_narrow", hole.diameter / 2, cutter.diameter
    if hole.kind == "Blind slot":
        return "too_narrow", hole.diameter, cutter.diameter
    return "core", hole.diameter / 2, cutter.diameter


def unresolved_gap(study: Study, index: int) -> Gap | None:
    """Return one unambiguous closest dimension gap for the selected occurrence."""
    if type(index) is not int or not 0 <= index < len(study.choices) or len(study.library.rows) > MAX_PAIRS:
        return None
    choice = study.choices[index]
    hole = choice.hole
    if (status_of(choice) != "unresolved" or choice.candidates or choice.ties
            or hole.kind not in (*_SLOTS, "Through hole", "Blind hole")
            or not all(map(_positive_length, (hole.diameter, hole.depth))) or _slot_geometry_issue(hole)):
        return None

    closest = {}
    for cutter in study.library.rows:
        if (cutter.reason or cutter.kind != "flat end mill" or cutter.unit not in ("inches", "millimeters")
                or not all(map(_positive_length, (cutter.diameter, cutter.flute)))):
            continue
        if not excluded(hole, cutter):
            return None
        measured = _single_gap(hole, cutter)
        if measured is None:
            continue
        kind, required, actual = measured
        difference = abs(required - actual)
        prior = closest.get(kind)
        if prior is None or (actual < prior[2] if kind == "too_wide" else actual > prior[2]):
            closest[kind] = difference, required, actual, [cutter.row]
        elif actual == prior[2]:
            prior[3].append(cutter.row)

    # Comparing width/diameter with axial reach would pick between unlike
    # constraints. Equal distances in opposite directions also need both facts.
    if not closest or ("short_flute" in closest and len(closest) > 1):
        return None
    ordered = sorted(closest.items(), key=lambda item: item[1][0])
    kind, (difference, required, actual, rows) = ordered[0]
    if len(ordered) > 1 and ordered[1][1][0] - difference <= EPS:
        return None
    return Gap(kind, tuple(sorted(rows)), difference, required, actual)


def validate_preview(choice: Choice, cutters: tuple[Cutter, ...]) -> None:
    """Verify the winning original row without enumerating the tied IDs."""
    if len(cutters) > MAX_EVENTS:
        raise ValueError("The cutter library exceeds the record limit.")
    winner, ties, candidates = None, 0, 0
    if choice.pocket and choice.tool is None:
        winner, ties, candidates = _preview(choice.hole, cutters)
    if (winner is not choice.preview or type(choice.preview_ties) is not int
            or type(choice.preview_candidates) is not int or choice.preview_ties != ties
            or choice.preview_candidates != candidates
            or (winner is not None and (choice.ties or choice.candidates or not choice.reason
                                        or choice.reason != excluded(choice.hole, winner)))):
        raise ValueError("The cutter evidence disagrees with the study's partial coverage choice.")


def preview_tie_guids(choice: Choice, cutters: tuple[Cutter, ...]) -> tuple[str, ...]:
    """Inspect the verified pocket's existing preview tie for the desktop."""
    validate_preview(choice, cutters)
    disk = choice.preview
    if disk is None:
        return ()

    hole = choice.hole
    volume = _pocket_volume(hole, disk, 1.)
    tied = tuple(sorted(cutter.guid for cutter in cutters if not _pocket_issue(hole, cutter)
                        and _pocket_volume(hole, cutter, 1.) == volume))
    tied_ids = set(tied)
    matching_rows = sum(cutter.guid in tied_ids for cutter in cutters)
    # The preview policy compares unrounded volumes exactly, then chooses
    # the first normalized Fusion ID. Full coverage is checked separately.
    if (not tied or len(tied) != choice.preview_ties or matching_rows != len(tied_ids)
            or tied[0] != disk.guid):
        raise ValueError("The cutter evidence disagrees with the study's partial coverage choice.")
    return tied


def checked_full_selection(choice: Choice, cutters: tuple[Cutter, ...]):
    """Check the complete assignment separately from a partial pocket preview."""
    if len(cutters) > MAX_EVENTS:
        raise ValueError("The cutter library exceeds the record limit.")
    selection = _full_selection(choice.hole, cutters)
    if (type(choice.candidates) is not int or type(choice.ties) is not int
            or selection.candidates != choice.candidates or len(selection.ties) != choice.ties
            or selection.tool is not choice.tool):
        raise ValueError("The cutter evidence disagrees with the study's full coverage choice.")
    return selection


def _evidence(choice: Choice, cutters: tuple[Cutter, ...]) -> dict:
    hole, disk = choice.hole, choice.disk
    selection = checked_full_selection(choice, cutters)
    rows = []
    for cutter, reason in zip(cutters, selection.reasons, strict=True):
        unit = cutter.unit if cutter.unit in ("inches", "millimeters") else None
        rows.append(dict(row=cutter.row, guid=cutter.guid, source_unit=unit,
                         diameter_mm=cutter.diameter,
                         flute_mm=cutter.flute, reason=reason, eligible=not reason))
    tie_guids = sorted(cutter.guid for cutter in selection.ties)

    coverage = choice.reason
    if choice.tool:
        if choice.slot_offset_mm is not None:
            coverage = "An offset sweep covers the measured through slot in a nominal capsule envelope."
        elif choice.slot:
            coverage = "A single straight sweep matches the slot width."
        elif choice.pocket:
            coverage = "The disk reaches the pocket depth and fits the corners."
        elif choice.sweep:
            coverage = "One circular sweep covers the center and rim."
        else:
            coverage = "A centered disk covers the opening."

    holder = None
    if disk is not None:
        if not any(disk is cutter for cutter in cutters):
            raise ValueError("The study's disk is missing from its exact cutter library.")
        holder = dict(guid=disk.guid, name=disk.holder_name,
                      segments_mm=[list(segment) for segment in disk.segments],
                      issue=disk.holder_issue)

    return dict(coverage=coverage, reason=choice.reason,
                selected_guid=choice.tool.guid if choice.tool else None,
                preview_guid=choice.preview.guid if choice.partial else None,
                tie_guids=tie_guids, rows=rows, holder=holder)


def explain(study: Study) -> dict:
    """Project exclusions, full ties and each assigned disk's own holder into JSON."""
    if len(study.choices) * len(study.library.rows) > MAX_PAIRS:
        raise ValueError(f"Detail exceeds {MAX_PAIRS} feature and library row pairs.")
    cutters = tuple(sorted(study.library.rows, key=lambda row: row.row))
    base = report(study)
    for row, choice in zip(base["features"], study.choices, strict=True):
        validate_preview(choice, cutters)
        if "center_mm" in row:
            row["center_mm"] = list(row["center_mm"])
            row["axis"] = list(row["axis"])
        if "length_axis" in row:
            row["length_axis"] = list(row["length_axis"])
        row.update(_evidence(choice, cutters))
    ids = base["sources_sha256"]
    return dict(part_sha256=ids["part"], geometry_sha256=ids["geometry"],
                length_unit=base["length_unit"], volume_unit=base["volume_unit"],
                library_sha256=ids["library"], unclassified_faces=base["unclassified_faces"],
                scope=base["scope"] + " Holder profiles do not establish setup, reach or clearance.",
                full_selection_rule="Largest eligible diameter, then lowest normalized Fusion ID among ties.",
                features=base["features"])

"""Verify pocket options against untouched public STEP and Fusion originals."""
import argparse
from contextlib import ExitStack
from dataclasses import FrozenInstanceError, dataclass, replace
import json
from math import isclose, pi
import os
from pathlib import Path
import re
import runpy
import sys
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tests.public_pocket_comparison import (
    CARBIDE, COPENHAGEN, COVER, DENHAC, DRAWER, LANGMUIR, PINS, SENSOR, SIZES, VERK,
    original_paths, verify_originals,
)


# Measured opening #1 on the original STEP. Both sections have sharp corners.
SECTIONS = {SENSOR: (6.25, 2.25, 10.0), DRAWER: (99.25, 96.5, 15.5)}
# Independent lead measurements pin the total, modeled, distinct and option
# counts, and each uncontained envelope and its original row numbers.
CASES = {
    (SENSOR, VERK): ((120, 17, 6, 4), (
        (0, 1, (65, 71, 77, 91, 97, 105)), (2, .75, (51,)),
        (3, .5, (50,)), (7, .3, (117,)))),
    (SENSOR, DENHAC): ((31, 3, 3, 2), (
        (3.65, .79375, (25,)), (8.4125, .396875, (27,)))),
    (SENSOR, CARBIDE): ((10, 2, 2, 2), (
        (3.65, .79375, (9,)), (8.4125, .396875, (1,)))),
    (DRAWER, COPENHAGEN): ((15, 11, 5, 1), ((0, 2, (1, 3, 4, 8, 12)),)),
    (DRAWER, LANGMUIR): ((5, 4, 4, 2), ((0, 3.175, (3,)), (2.8, 1.5875, (1,)))),
}
PREVIEWS = {(SENSOR, VERK): (105, (65, 71, 77, 91, 97, 105)),
            (SENSOR, DENHAC): (25, (25,)), (SENSOR, CARBIDE): (9, (9,)),
            (DRAWER, COPENHAGEN): (1, (1, 3, 4, 8, 12)), (DRAWER, LANGMUIR): (3, (3,))}
# Row-level pins i.e. reached depth, gap, radius, below-depth volume, corners.
COMPONENTS = {
    (VERK, 51): (8., 2., .75, 28.125, 3.862833059),
    (VERK, 105): (10., 0., 1., 0., 8.584073464),
    (DENHAC, 19): (6.096, 3.904, .79375, 54.9, 3.296900654),
    (DENHAC, 25): (6.35, 3.65, .79375, 51.328125, 3.434271515),
}
FIELDS = ("reach_mm", "depth_gap_mm", "radius_mm", "depth_mm3", "corners_mm3")
FILTER_ROWS = (50, 51, 65, 71, 77, 91, 97, 105, 117)


def near(actual, expected):
    assert type(actual) in (int, float), (actual, expected)
    assert isclose(actual, expected, abs_tol=1e-7, rel_tol=0), (actual, expected)


def read_export(path):
    if path.name == COPENHAGEN:
        with ZipFile(path) as archive:
            return json.loads(archive.read("tools.json"))["data"]
    return json.loads(path.read_bytes())["data"]


@dataclass(frozen=True)
class Envelope:
    reach: float
    gap: float
    radius: float
    below: float
    corners: float
    rows: tuple[int, ...]
    witness: int | None

    @property
    def values(self):
        return self.reach, self.gap, self.radius, self.below, self.corners


def oracle(model, records):
    """Group original Fusion dimensions and check all pairs for containment."""
    length, width, depth = SECTIONS[model]
    groups = {}
    for row, record in enumerate(records, 1):
        if record["type"] != "flat end mill":
            continue
        scale = {"millimeters": 1, "inches": 25.4}[record["unit"]]
        diameter, flute = (record["geometry"][key] * scale for key in ("DC", "LCF"))
        assert diameter > 0 and flute > 0
        if diameter <= width:
            groups.setdefault((min(depth, flute), diameter / 2), []).append(row)
    result = []
    order = sorted(groups, key=lambda pair: (-pair[0], pair[1]))
    for reach, radius in order:
        rows = groups[reach, radius]
        dominators = [(other_radius, -other_reach, other_rows[0])
                      for (other_reach, other_radius), other_rows in groups.items()
                      if other_reach >= reach and other_radius <= radius
                      and (other_reach, other_radius) != (reach, radius)]
        # Four corner squares minus their inscribed circle per modeled layer.
        gap = depth - reach
        result.append(Envelope(reach, gap, radius, length * width * gap,
                               (4 - pi) * radius ** 2 * reach, tuple(rows),
                               min(dominators)[2] if dominators else None))
    return tuple(result)


def check_oracle(paths):
    exports = {name: read_export(paths[name]) for _, name in CASES}
    projected = {}
    for (model, name), (counts, options) in CASES.items():
        records = exports[name]
        projected[model, name] = envelopes = oracle(model, records)
        visible = [group for group in envelopes if group.witness is None]
        assert (len(records), sum(len(g.rows) for g in envelopes), len(envelopes), len(visible)) == counts
        for actual, (gap, radius, rows) in zip(visible, options, strict=True):
            near(actual.gap, gap)
            near(actual.radius, radius)
            assert actual.rows == rows, (model, name, actual.rows, rows)
    for (name, row), values in COMPONENTS.items():
        envelope, = [g for g in projected[SENSOR, name] if row in g.rows]
        for actual, expected in zip(envelope.values, values, strict=True):
            near(actual, expected)
    den = {row: g for g in projected[SENSOR, DENHAC] for row in g.rows}
    assert den[19].witness == 25 and den[19].corners < den[25].corners
    assert den[19].radius == den[25].radius and den[19].reach < den[25].reach
    return exports, projected


def require_value_error(invoke):
    try:
        invoke()
    except ValueError:
        return
    raise AssertionError("Expected the pocket option projection to refuse inconsistent input")


def require_frozen(record, field):
    try:
        setattr(record, field, getattr(record, field))
    except FrozenInstanceError:
        return
    raise AssertionError(f"Expected {type(record).__name__} to be immutable")


def check_pure(paths, reader, exports, expected):
    from qcam_core import simulation, tool_evidence
    from qcam_core.cutter_library import load_cutters
    from qcam_core.library_delta import compare
    from qcam_core.setup_project import import_step
    from qcam_core.study_report import report, status_of
    from qcam_core.tool_evidence import PocketEnvelopeGroup, PocketOptions, pocket_options, preview_tie_guids

    # Scalar arithmetic boundary. Reaches that differ by one representable
    # step can have the same depth gap, even on the 10 mm sensor pocket.
    from math import inf, nextafter
    target = SECTIONS[SENSOR][2]
    short = 1.
    longer = nextafter(short, inf)
    assert short < longer and target - short == target - longer
    key = tool_evidence._envelope_key
    assert key(longer, .75) < key(short, .75) < key(short, 1.)
    bodies = {model: import_step(paths[model], reader, Event()) for model in (SENSOR, DRAWER, COVER)}
    for model, body in bodies.items():
        assert body.key == "step:" + PINS[model] and body.raw == paths[model].read_bytes()
    libraries = {name: load_cutters(paths[name]) for name in exports}
    cases = (*CASES, (SENSOR, COPENHAGEN), (COVER, COPENHAGEN))
    studies = {key: simulation.simulate(bodies[key[0]], libraries[key[1]]) for key in cases}

    def project(study, index):
        fail = AssertionError("Inspecting pocket options ranked or scanned the model")
        with patch.object(tool_evidence, "_preview", side_effect=fail), \
                patch.object(simulation, "_preview", side_effect=fail), \
                patch.object(simulation, "scan_openings", side_effect=fail), \
                patch.object(simulation, "scan_slots", side_effect=fail):
            return pocket_options(study, index)

    for (model, name), envelopes in expected.items():
        study = studies[model, name]
        anchor = studies[model, COPENHAGEN if model == DRAWER else CARBIDE]
        assert (study.source_key, study.geometry, study.library.sha256) == (
            "step:" + PINS[model], bodies[model].index.geometry_digest, PINS[name])
        choice = study.choices[0]
        assert status_of(choice) == "partial" and choice.pocket and choice.hole.key == "feature:0"
        assert choice.hole.faces[0] == {SENSOR: 132, DRAWER: 4}[model]
        for actual, pinned in zip((choice.hole.length, choice.hole.width, choice.hole.depth),
                                  SECTIONS[model], strict=True):
            near(actual, pinned)
        near(choice.hole.radius, 0)
        rows = {cutter.row: cutter for cutter in study.library.rows}
        count, modeled, distinct, _ = CASES[model, name][0]
        chosen, tied = PREVIEWS[model, name]
        tie_guids = tuple(sorted(exports[name][row - 1]["guid"].lower() for row in tied))
        assert choice.preview is rows[chosen] and choice.preview.guid == tie_guids[0]
        assert choice.preview_candidates == modeled and choice.preview_ties == len(tie_guids)
        assert preview_tie_guids(choice, study.library.rows) == tie_guids

        reported = report(study)
        compared = compare(anchor, study)
        projection = project(study, 0)
        assert isinstance(projection, PocketOptions) and type(projection.groups) is tuple
        assert (projection.total_records, projection.modeled_records, len(projection.groups)) == (
            count, modeled, distinct)
        require_frozen(projection, "groups")
        for group, envelope in zip(projection.groups, envelopes, strict=True):
            assert isinstance(group, PocketEnvelopeGroup) and type(group.records) is tuple
            assert isinstance(group.residual, simulation.PocketResidual)
            require_frozen(group, "contained_by")
            assert tuple(cutter.row for cutter in group.records) == envelope.rows
            for cutter in group.records:
                assert cutter is rows[cutter.row]
                raw = exports[name][cutter.row - 1]
                assert (cutter.kind, cutter.unit, cutter.guid) == (
                    raw["type"], raw["unit"], raw["guid"].lower())
            assert group.contained_by is rows.get(envelope.witness)
            for field, pinned in zip(FIELDS, envelope.values, strict=True):
                near(getattr(group.residual, field), pinned)
            if chosen in envelope.rows:
                assert group.residual == choice.pocket_residual
            if envelope.below == 0:
                assert group.residual.depth_mm3 == 0

        reversed_library = replace(study.library, rows=study.library.rows[::-1])
        for reverse in (replace(study, library=reversed_library),
                        simulation.simulate(bodies[model], reversed_library)):
            assert reverse.choices[0].preview is choice.preview
            assert preview_tie_guids(reverse.choices[0], reverse.library.rows) == tie_guids
            reversed_projection = project(reverse, 0)
            assert reversed_projection == projection
            for group, original in zip(reversed_projection.groups, projection.groups, strict=True):
                assert all(a is b for a, b in zip(group.records, original.records, strict=True))
                assert group.contained_by is original.contained_by
            assert report(reverse) == reported and compare(anchor, reverse) == compared
        assert report(study) == reported and compare(anchor, study) == compared

    unresolved = studies[SENSOR, COPENHAGEN]
    assert unresolved.choices[0].pocket and status_of(unresolved.choices[0]) == "unresolved"
    assert project(unresolved, 0) is None
    cover = studies[COVER, COPENHAGEN]
    assert tuple(cover.choices[i].hole.kind for i in range(3)) == (
        "Blind hole", "Through hole", "Bore segment")
    assert status_of(cover.choices[0]) == "full" and status_of(cover.choices[2]) == "unsupported"
    assert all(project(cover, i) is None for i in range(3))

    verk = studies[SENSOR, VERK]
    first = verk.choices[0]
    for invalid in (-1, True, False, 0.0, .5, "0", len(verk.choices)):
        require_value_error(lambda: project(verk, invalid))
    nonmodeled = next(row for row in verk.library.rows if row.row not in {
        row for envelope in expected[SENSOR, VERK] for row in envelope.rows})
    for bad_choice in (replace(first, preview_candidates=first.preview_candidates + 1),
                       replace(first, preview=nonmodeled)):
        damaged = replace(verk, choices=(bad_choice, *verk.choices[1:]))
        require_value_error(lambda: project(damaged, 0))
    assert project(verk, 0) is not None and verk.choices[0] is first
    return studies


def check_native(reader, paths, studies, expected, private, views):
    from PySide6.QtTest import QTest
    from qcam_core import part, setup_project, simulation, tool_evidence
    from qcam_core.cutter_library import load_cutters
    from qcam_core.library_delta import compare
    from qcam_native import cutter_panel, simulation as native_simulation
    from qcam_native.qt_compat import Qt, QtCore as C, QtWidgets as W
    from tests.public_first_use import resize, visible
    from tests.public_floors import click
    from tests.public_library_set import WorkspaceCheck, escape_dialog, modal_run, track_worker

    def tab_to(dialog, target):
        for _ in dialog.findChildren(W.QWidget):
            if target.hasFocus():
                break
            focused = dialog.focusWidget()
            assert focused is not None
            QTest.keyClick(focused, Qt.Key_Tab)
        assert target.hasFocus(), target.accessibleName()

    def within(dialog, widget):
        visible(widget)
        assert dialog.rect().contains(C.QRect(widget.mapTo(dialog, C.QPoint()), widget.size()))

    def readable_label(dialog, field):
        within(dialog, field)
        if field.hasHeightForWidth():
            assert field.heightForWidth(field.width()) <= field.height(), field.text()

    def visible_records(dialog, study):
        rows_by_id = {row.guid: row for row in study.library.rows}
        result = []
        for index in range(dialog.table.rowCount()):
            if dialog.table.isRowHidden(index):
                continue
            item = dialog.table.item(index, 0)
            guid = item.data(Qt.UserRole)
            record = rows_by_id[guid]
            assert item.text().split()[0] == str(record.row) and guid in item.toolTip()
            result.append(record.row)
        return tuple(result)

    def current_record(dialog, record):
        table = dialog.table
        item = table.item(table.currentRow(), 0)
        assert item.data(Qt.UserRole) == record.guid
        assert table.viewport().rect().contains(table.visualItemRect(item).center()), (
            record.row, table.visualItemRect(item), table.viewport().rect(),
            table.verticalScrollBar().value(), table.verticalScrollBar().maximum())

    def pointer_record(dialog, record):
        table = dialog.table
        index, = [i for i in range(table.rowCount()) if not table.isRowHidden(i)
                  and table.item(i, 0).data(Qt.UserRole) == record.guid]
        item = table.item(index, 0)
        table.scrollToItem(item, W.QAbstractItemView.PositionAtCenter)
        point = table.visualItemRect(item).center()
        assert table.viewport().rect().contains(point), record.row
        QTest.mouseClick(table.viewport(), Qt.LeftButton, pos=point)
        current_record(dialog, record)

    def filtered_count(dialog, shown, total):
        field = dialog._record_count
        readable_label(dialog, field)
        assert field.width() >= field.sizeHint().width(), (field.width(), field.sizeHint())
        assert field.fontMetrics().horizontalAdvance(field.text()) <= field.contentsRect().width()
        text = field.text()
        assert re.search(rf"\b{shown}\s+(?:records?\s+)?(?:of|/)\s+{total}\b", text), text

    def available(dialog, model, name, study):
        count, modeled, distinct, options = CASES[model, name][0]
        assert dialog.table.hasFocus() and visible_records(dialog, study) == tuple(range(1, count + 1))
        assert dialog.preview is not None and dialog.preview.guid == study.choices[0].preview.guid
        assert dialog.selected is None
        current_record(dialog, dialog.preview)
        counts = dialog.pocket_counts
        assert isinstance(counts, W.QLabel) and counts.textFormat() == Qt.PlainText
        assert counts.accessibleName() == "Pocket option counts" and counts.focusPolicy() == Qt.NoFocus
        readable_label(dialog, counts)
        plain = counts.text().casefold()
        for expression in (
                rf"\b{modeled}\s+(?:of|/)\s+{count}\b.*modeled",
                rf"\b{distinct}\b\s+distinct\s+envelopes",
                rf"\b{options}\b\s+depth\s+and\s+corner\s+options?"):
            assert re.search(expression, plain), plain
        control = dialog.pocket_filter
        within(dialog, control)
        assert control.isEnabled() and control.isCheckable() and not control.isChecked()
        assert (control.accessibleName() or control.text()) == "Depth and corner options only"
        readable_label(dialog, dialog.summary)
        summary = dialog.summary.text()
        assert dialog.preview.guid in summary and f"0 of {count} records cover the nominal shape" in summary
        within(dialog, dialog.table)
        within(dialog, dialog.detail)
        done, = [button for button in dialog.findChildren(W.QAbstractButton) if button.text() == "Done"]
        within(dialog, done)
        return summary

    numbers = (
        ("modeled depth", "mm"), ("depth gap", "mm"), ("modeled corner radius", "mm"),
        ("below modeled depth|material below modeled depth", "mm³"),
        ("corners in modeled layers|remaining corners(?: in modeled layers)?", "mm³"),
    )

    def check_detail(dialog, study, model, name, row, reason):
        record = study.library.rows[row - 1]
        current_record(dialog, record)
        detail = dialog.detail
        within(dialog, detail)
        assert detail.isReadOnly() and not detail.horizontalScrollBar().isVisible()
        text = detail.toPlainText()
        assert text.startswith(f"Row {row} · {record.label}\n")
        assert f"Fusion ID   {record.guid}\n" in text and f"Source unit   {record.unit}" in text
        assert "Embedded holder   Unavailable" in text and "No holder declared." in text
        assert not dialog.profile.isVisible()
        status = dialog.table.item(dialog.table.currentRow(), 3)
        assert reason in status.text() and reason in status.toolTip() and status.text() in text
        for column, dimension in ((1, record.diameter), (2, record.flute)):
            assert dialog.table.item(dialog.table.currentRow(), column).text() == f"{dimension:g}"
        envelope = next((g for g in expected[model, name] if row in g.rows), None)
        for (caption, unit), value in zip(numbers, envelope.values if envelope else (None,) * 5, strict=True):
            match = re.search(rf"(?:{caption})[^\d\n]*([\d,.]+)\s+{unit}(?![\w³])", text, re.I)
            if value is None:
                assert match is None, text
            else:
                assert match is not None, (caption, text)
                number = match[1].replace(",", "")
                assert isclose(float(number), value, abs_tol=.000500001, rel_tol=0), (number, value)
                if value == 0:
                    assert number == "0", text
        if envelope is None:
            assert "depth and corner option" not in text.casefold() and "same envelope" not in text.casefold()
        elif envelope.witness is None:
            assert "depth and corner option" in text.casefold(), text
        else:
            assert re.search(rf"\brow\s+{envelope.witness}\b", text, re.I), text
            assert "at least as deep" in text.casefold() and "no larger corners" in text.casefold(), text
        if envelope and len(envelope.rows) > 1:
            assert re.search(rf"\b{len(envelope.rows)}\b[^\n]*\benvelope\b", text, re.I), text

    def no_options(dialog, study, index, summary):
        assert all(widget is None or not widget.isVisible()
                   for widget in (getattr(dialog, "pocket_counts", None), getattr(dialog, "pocket_filter", None)))
        assert visible_records(dialog, study) == tuple(range(1, len(study.library.rows) + 1))
        assert summary in dialog.summary.text()
        selected = study.choices[index].disk
        if selected:
            assert selected.guid in dialog.summary.text()
            current_record(dialog, selected)
        details = dialog.detail.toPlainText().casefold()
        assert all(re.search(caption, details) is None for caption, _ in numbers)

    options = cutter_panel.pocket_options

    class OptionsCheck(WorkspaceCheck):
        def snapshot(self):
            result = super().snapshot()
            sim = self.sim
            choice = sim.study.choices[sim.current()]
            result["assignment"] = choice.disk, choice.preview_ties, tuple(map(id, sim.study.library.rows))
            result["recess"] = sim.recess.camera_pose(), sim.recess.index, sim.recess.fraction
            result["receipt"] = self.window.path, sim.source.regions
            return result

        def compare_set(self, model, a_name, b_name, check, *, keyboard=False):
            self.window.activateWindow()
            QTest.qWait(40)
            before = self.snapshot()
            filename = paths[b_name]
            a, b = studies[model, a_name], studies[model, b_name]
            with ExitStack() as context:
                trace = context.enter_context(track_worker())
                watchers = [
                    context.enter_context(patch.object(module, name, wraps=getattr(module, name)))
                    for module, name in (
                        (part, "read_part"), (setup_project, "import_step"), (setup_project, "load"),
                        (native_simulation, "simulate"), (native_simulation, "load_cutters"),
                    )
                ]

                def inspect(pair):
                    assert pair.tree.hasFocus() and pair.selected_index() == self.sim.current()
                    comparison = compare(a, b)
                    assert pair.rows == comparison["features"] and not pair.switch
                    assert trace.reads == [filename] and trace.counts() == (1, 1, 1)
                    assert trace.ranks[0][2].sha256 == PINS[b_name]
                    check(pair, a, b)
                    assert trace.counts() == (1, 1, 1) and pair.rows == comparison["features"]
                    escape_dialog(pair)

                steps = (self.search(activate=True),) if keyboard else ()
                self.chooser([filename], self.command if keyboard else self.compare_click,
                             *steps, self.pair(inspect))
                for spy in watchers:
                    spy.assert_not_called()
            assert self.sim.delta.hasFocus(), "Pair dismissal did not restore Compare libraries"
            self.unchanged(before)

        def inspect_cutter(self, pair, button, examine, *, keyboard=False, damaged=False):
            current = pair.tree.currentItem()
            before = pair.selected_index(), pair.filter.currentIndex(), tuple(d.text() for d in pair.details)
            destroyed = []

            def project(study, index):
                if damaged:
                    choice = study.choices[index]
                    broken = replace(choice, preview_candidates=choice.preview_candidates + 1)
                    study = replace(study, choices=(*study.choices[:index], broken, *study.choices[index + 1:]))
                return options(study, index)

            def inspect(dialog):
                dialog.destroyed.connect(lambda: destroyed.append(True))
                assert dialog.parentWidget() is pair and dialog.table.hasFocus()
                start = projection.call_count
                if damaged or dialog.preview:
                    assert start == 1, "A partial inspection should project the opening once"
                fail = AssertionError("Browsing restarted the reader, ranker or pocket projection")
                with ExitStack() as context:
                    for module, name in (
                            (cutter_panel, "pocket_options"), (tool_evidence, "pocket_options"),
                            (tool_evidence, "_preview"), (simulation, "_preview"),
                            (simulation, "simulate"), (simulation, "simulate_against")):
                        context.enter_context(patch.object(module, name, side_effect=fail))
                    examine(dialog)
                assert projection.call_count == start
                escape_dialog(dialog)

            if keyboard:
                tab_to(pair, button)
                activate = lambda: QTest.keyClick(button, Qt.Key_Space)
            else:
                activate = lambda: click(button)
            with patch.object(cutter_panel, "pocket_options", side_effect=project) as projection:
                modal_run(activate, (cutter_panel.CutterDialog, inspect))
            C.QCoreApplication.sendPostedEvents(None, C.QEvent.DeferredDelete)
            assert destroyed == [True], "The cutter dialog should be deleted on return"
            assert W.QApplication.activeModalWidget() is pair and pair.isActiveWindow()
            assert button.hasFocus() and pair.tree.currentItem() is current
            assert (pair.selected_index(), pair.filter.currentIndex(), tuple(d.text() for d in pair.details)) == before

        def select_pocket(self):
            sim = self.sim
            sim.pause()
            sim.jump(0)
            sim.show_scene(3)
            sim.slider.setValue(720)
            assert sim.current() == sim.recess.index == 0 and sim.slider.value() == 720
            assert sim.recess.isVisible() and not sim.timer.isActive()
            near(sim.recess.fraction, .72)

        def check_verk(self, pair, carbide, verk, *, keyboard):
            self.inspect_cutter(pair, pair.inspect_a, lambda dialog: available(
                dialog, SENSOR, CARBIDE, carbide))

            def browse(dialog):
                summary = available(dialog, SENSOR, VERK, verk)
                assert "6 tied for preview volume" in summary and "Assigned row 105" in summary
                assert "Motion unavailable" in summary
                assert not any("Use Motion" in label.text() for label in dialog.findChildren(W.QLabel)
                               if label.isVisible())
                assert "Also tied rows 65, 71, 77, 91, 97" in summary
                check_detail(dialog, verk, SENSOR, VERK, 105, "Sharp corners remain")
                self.capture(dialog, "verk-all-selected-105")
                check = dialog.pocket_filter
                if keyboard:
                    tab_to(dialog, check)
                    QTest.keyClick(check, Qt.Key_Space)
                else:
                    click(check)
                assert check.isChecked() and visible_records(dialog, verk) == FILTER_ROWS
                current_record(dialog, verk.library.rows[104])
                filtered_count(dialog, 9, 120)
                pointer_record(dialog, verk.library.rows[50])
                check_detail(dialog, verk, SENSOR, VERK, 51, "Flute limits depth to 8 mm")
                self.capture(dialog, "verk-options-browsed-51")
                assert dialog.table.hasFocus()
                for row in FILTER_ROWS[FILTER_ROWS.index(51) + 1:]:
                    QTest.keyClick(dialog.table, Qt.Key_Down)
                    current_record(dialog, verk.library.rows[row - 1])
                check_detail(dialog, verk, SENSOR, VERK, 117, "Flute limits depth to 3 mm")
                assert dialog.summary.text() == summary and dialog.preview.row == 105
                filtered_count(dialog, 9, 120)
                self.capture(dialog, "verk-options-browsed-117")
                width, height = self.window.width(), self.window.height()
                baseline = self.snapshot()
                for transition in (1149, 1150, width):
                    resize(self.window, transition, height)
                    assert check.isChecked() and visible_records(dialog, verk) == FILTER_ROWS
                    check_detail(dialog, verk, SENSOR, VERK, 117, "Flute limits depth to 3 mm")
                    assert self.snapshot() == baseline
                if keyboard:
                    tab_to(dialog, check)
                    QTest.keyClick(check, Qt.Key_Space)
                else:
                    click(check)
                assert not check.isChecked() and visible_records(dialog, verk) == tuple(range(1, 121))
                assert dialog._record_count.text() == "120 records"
                assert dialog._record_count.width() >= dialog._record_count.sizeHint().width()
                current_record(dialog, verk.library.rows[116])
                pointer_record(dialog, verk.library.rows[0])
                check_detail(dialog, verk, SENSOR, VERK, 1, "Wider than the pocket")
                click(check)
                assert visible_records(dialog, verk) == FILTER_ROWS
                current_record(dialog, verk.library.rows[49])
                check_detail(dialog, verk, SENSOR, VERK, 50, "Flute limits depth to 7 mm")
                click(check)
                assert visible_records(dialog, verk) == tuple(range(1, 121))
                current_record(dialog, verk.library.rows[49])
                assert dialog.summary.text() == summary and dialog.preview.row == 105

            self.inspect_cutter(pair, pair.inspect_b, browse, keyboard=keyboard)
            self.capture(pair, "verk-pair-after-return")
            self.inspect_cutter(pair, pair.inspect_b, lambda dialog: no_options(
                dialog, verk, 0, "Assigned row 105"), damaged=True)
            self.inspect_cutter(pair, pair.inspect_b, lambda dialog: available(dialog, SENSOR, VERK, verk))

        def check_denhac(self, pair, denhac, carbide, *, keyboard):
            def browse(dialog):
                summary = available(dialog, SENSOR, DENHAC, denhac)
                pointer_record(dialog, denhac.library.rows[18])
                check_detail(dialog, denhac, SENSOR, DENHAC, 19, "Flute limits depth to 6.096 mm")
                self.capture(dialog, "denhac-contained-row-19")
                toggle = dialog.pocket_filter
                tab_to(dialog, toggle)
                QTest.keyClick(toggle, Qt.Key_Space)
                assert visible_records(dialog, denhac) == (25, 27)
                filtered_count(dialog, 2, 31)
                check_detail(dialog, denhac, SENSOR, DENHAC, 25, "Flute limits depth to 6.35 mm")
                assert dialog.summary.text() == summary and dialog.preview.row == 25

            self.inspect_cutter(pair, pair.inspect_a, browse, keyboard=keyboard)
            self.capture(pair, "denhac-pair-after-return")
            self.inspect_cutter(pair, pair.inspect_b, lambda dialog: available(
                dialog, SENSOR, CARBIDE, carbide))

        def command_availability(self):
            w, sim = self.window, self.sim
            before = self.snapshot()
            try:
                sim.delta.setEnabled(False)
                modal_run(self.command, self.search(present=False))
            finally:
                sim.delta.setEnabled(True)
            click(w.inspector_button)
            assert not sim.panel.isVisible() and not sim.delta.isVisible()
            width, height = w.width(), w.height()
            for transition in (1149, 1150, width):
                resize(w, transition, height)
                assert not sim.panel.isVisible() and sim.current() == before["opening"]
            modal_run(self.command, self.search(present=False))
            click(w.inspector_button)
            self.unchanged(before)

        def direct(self, check):
            before = self.snapshot()

            def inspect(dialog):
                assert dialog.table.hasFocus() and dialog.parentWidget() is self.sim
                check(dialog)
                escape_dialog(dialog)

            modal_run(lambda: click(self.sim.why), (cutter_panel.CutterDialog, inspect))
            self.unchanged(before)

        def run(self):
            w = self.window
            w.show()
            w.activateWindow()
            try:
                resize(w, *SIZES[0])
                self.load(SENSOR, CARBIDE)
                self.sim.memory.remember(paths[CARBIDE], PINS[CARBIDE])
                self.select_pocket()
                for width, height in SIZES:
                    resize(w, width, height)
                    keyboard = width == SIZES[1][0]
                    self.compare_set(SENSOR, CARBIDE, VERK,
                                     lambda pair, a, b: self.check_verk(pair, a, b, keyboard=keyboard),
                                     keyboard=keyboard)
                    self.command_availability()
                self.load(SENSOR, DENHAC)
                self.select_pocket()
                for width, height in SIZES:
                    resize(w, width, height)
                    keyboard = width == SIZES[0][0]
                    self.compare_set(SENSOR, DENHAC, CARBIDE,
                                     lambda pair, a, b: self.check_denhac(pair, a, b, keyboard=keyboard),
                                     keyboard=keyboard)
                    self.direct(lambda dialog: available(dialog, SENSOR, DENHAC, studies[SENSOR, DENHAC]))
                self.load(SENSOR, COPENHAGEN)
                self.select_pocket()
                self.direct(lambda dialog: no_options(dialog, studies[SENSOR, COPENHAGEN], 0, "No coverage"))
                self.load(COVER, COPENHAGEN)
                self.sim.pause()
                for width, height in SIZES:
                    resize(w, width, height)
                    for index, summary in ((0, "Full coverage"), (1, "Full coverage"),
                                           (2, "Unassessed geometry")):
                        self.sim.jump(index)
                        self.direct(lambda dialog: no_options(dialog, studies[COVER, COPENHAGEN], index, summary))
            finally:
                w.hide()
                w.recovery.release()
                self.app.processEvents()

    OptionsCheck(reader, paths, private, views).run()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("floors", "fixtures", "libraries"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--views", type=Path)
    args = parser.parse_args()
    runpy.run_path(str(ROOT / "launch.py"))["verify"]()
    assert os.environ.get("QT_QPA_PLATFORM") == "offscreen", "Use tools/quiet_check.py"
    paths = original_paths(args.floors, args.fixtures, args.libraries)
    verify_originals(paths)
    reader = Path(os.environ["QCAM_READER_PYTHON"])
    if args.views:
        assert not args.views.resolve().is_relative_to(ROOT)
        args.views.mkdir(mode=0o700)
    try:
        exports, expected = check_oracle(paths)
        studies = check_pure(paths, reader, exports, expected)
        with TemporaryDirectory() as folder:
            check_native(reader, paths, studies, expected, Path(folder).resolve(), args.views)
    finally:
        verify_originals(paths)
    print("PASS CAM pocket options", flush=True)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions")
    main()

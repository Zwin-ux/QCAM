"""Compare browsed pocket dimensions with the preview on pinned public originals."""
import argparse
from contextlib import ExitStack
from dataclasses import FrozenInstanceError, replace
from math import isclose, nextafter, pi
import os
from pathlib import Path
import re
import runpy
import sys
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tests.public_pocket_comparison import (
    CARBIDE, COPENHAGEN, COVER, DENHAC, DRAWER, LANGMUIR, PINS, SENSOR, SIZES, VERK,
    from_export, near, original_paths, raw_dimensions, verify_originals,
)

# Length, width, depth and corner radius measured on opening #1 of each STEP.
SECTIONS = {SENSOR: (6.25, 2.25, 10.0, 0.0), DRAWER: (99.25, 96.5, 15.5, 0.0)}
# Each case pins the automatic row, the browsed row and the expected gaps and
# signed changes. The changes below are depth, corners and their sum.
CASES = (
    (SENSOR, VERK, 105, 51, (2, .75, 28.125, -4.721240405, 23.403759595)),
    (SENSOR, VERK, 105, 117, (7, .30, 98.4375, -8.352303481, 90.085196519)),
    (SENSOR, VERK, 105, 65, (0, 1., 0, 0, 0)),
    (SENSOR, DENHAC, 25, 19, (3.904, .79375, 3.571875, -.137370861, 3.434504139)),
    (DRAWER, LANGMUIR, 3, 1, (2.8, 1.5875, 26817.35, -106.651707508, 26710.698292492)),
)
FILTER_ROWS = (50, 51, 65, 71, 77, 91, 97, 105, 117)
COUNTS = {(SENSOR, VERK): (120, 17, 6, 4), (SENSOR, DENHAC): (31, 3, 3, 2),
          (DRAWER, LANGMUIR): (5, 4, 4, 2)}
DELTA_FIELDS = ("depth_delta_mm3", "corners_delta_mm3", "remaining_delta_mm3")
GAP_FIELDS = ("depth_gap_mm", "corner_radius_gap_mm")
STUDIES = ((SENSOR, CARBIDE), (SENSOR, VERK), (SENSOR, DENHAC), (SENSOR, COPENHAGEN),
           (DRAWER, COPENHAGEN), (DRAWER, LANGMUIR), (COVER, COPENHAGEN), (COVER, CARBIDE))


def envelope(model, record):
    """Compute the slab and four wedge volumes from the original dimensions."""
    length, width, depth, corner = SECTIONS[model]
    assert corner == 0  # These two input sections both have sharp corners.
    diameter, flute = raw_dimensions(record)
    assert 0 < diameter <= width and flute > 0
    reach = min(depth, flute)
    gap = depth - reach
    radius = diameter / 2
    wedge_area = radius ** 2 - pi * radius ** 2 / 4
    return reach, gap, radius, length * width * gap, 4 * wedge_area * reach


def check_oracle(paths):
    exports = {name: from_export(paths[name]) for name in (VERK, DENHAC, LANGMUIR)}
    expected = {}
    for model, library, preview, browsed, pinned in CASES:
        original, alternate = (envelope(model, exports[library][row - 1]) for row in (preview, browsed))
        depth, corners = alternate[3] - original[3], alternate[4] - original[4]
        values = (*alternate[1:3], depth, corners, depth + corners)
        for observed, wanted in zip(values, pinned, strict=True):
            near(observed, wanted)
        expected[model, library, browsed] = values
        expected[model, library, preview] = (*original[1:3], 0., 0., 0.)
    gap, radius = expected[SENSOR, DENHAC, 25][:2]
    near(gap, 3.65)
    near(radius, .79375)
    return expected


def check_pure(paths, reader, expected):
    from qcam_core import simulation, tool_evidence
    from qcam_core.cutter_library import load_cutters
    from qcam_core.library_delta import compare
    from qcam_core.setup_project import import_step
    from qcam_core.study_report import report, status_of
    from qcam_core.tool_evidence import PocketRecordComparison, compare_pocket_record, pocket_options

    bodies = {model: import_step(paths[model], reader, Event()) for model in (SENSOR, DRAWER, COVER)}
    libraries = {name: load_cutters(paths[name]) for name in {name for _, name in STUDIES}}
    studies = {key: simulation.simulate(bodies[key[0]], libraries[key[1]]) for key in STUDIES}
    options = {(model, name): pocket_options(studies[model, name], 0)
               for model, name, _, _, _ in CASES}
    for key, projected in options.items():
        assert (projected.total_records, projected.modeled_records, len(projected.groups),
                sum(group.contained_by is None for group in projected.groups)) == COUNTS[key]
    reports = {key: report(study) for key, study in studies.items()}
    anchors = {SENSOR: CARBIDE, DRAWER: COPENHAGEN}
    pairs = tuple((studies[model, anchors[model]], studies[model, name]) for model, name in options)
    pair_reports = tuple(compare(a, b) for a, b in pairs)
    fail = AssertionError("Comparing an existing envelope must not re-scan, group or rank")
    with ExitStack() as guards:
        for module, attr in ((tool_evidence, "pocket_options"), (tool_evidence, "_preview"),
                             (simulation, "_preview"), (simulation, "scan_openings"),
                             (simulation, "scan_slots")):
            guards.enter_context(patch.object(module, attr, side_effect=fail))
        for model, library, preview, row, _ in CASES:
            study = studies[model, library]
            picked = study.choices[0]
            assert study.source_key == "step:" + PINS[model] and study.library.sha256 == PINS[library]
            assert status_of(picked) == "partial" and picked.hole.key == "feature:0"
            assert picked.preview is study.library.rows[preview - 1]
            for value, target in zip((picked.hole.length, picked.hole.width, picked.hole.depth,
                                      picked.hole.radius), SECTIONS[model], strict=True):
                near(value, target)
            group, = [g for g in options[model, library].groups
                      if any(c is study.library.rows[row - 1] for c in g.records)]
            delta = compare_pocket_record(picked, group)
            assert isinstance(delta, PocketRecordComparison)
            near(delta.target_depth_mm, SECTIONS[model][2])
            near(delta.target_corner_radius_mm, SECTIONS[model][3])
            values = tuple(getattr(delta, field) for field in GAP_FIELDS + DELTA_FIELDS)
            for actual, wanted in zip(values, expected[model, library, row], strict=True):
                near(actual, wanted)
            assert delta.same_envelope is (row == 65)
            assert delta.depth_delta_mm3 + delta.corners_delta_mm3 == delta.remaining_delta_mm3
            total_difference = group.residual.total_mm3 - picked.pocket_residual.total_mm3
            near(delta.remaining_delta_mm3, total_difference)
            if row == 65:
                assert values[2:] == (0., 0., 0.)
                assert tuple(c.row for c in group.records) == (65, 71, 77, 91, 97, 105)
                assert picked.preview_ties == 6
            if library == DENHAC:
                assert group.contained_by is picked.preview
                assert group.residual.radius_mm == picked.pocket_residual.radius_mm
                assert delta.depth_delta_mm3 > 0 > delta.corners_delta_mm3
            try:
                delta.depth_gap_mm = 0
            except FrozenInstanceError:
                pass
            else:
                raise AssertionError("PocketRecordComparison is mutable")

        sensor = studies[SENSOR, VERK]
        assert compare_pocket_record(sensor.choices[0], None) is None
        assert tuple(status_of(cover) for cover in studies[COVER, COPENHAGEN].choices[:3]) == (
            "full", "full", "unsupported")
        unresolved = studies[SENSOR, COPENHAGEN].choices[0]
        assert status_of(unresolved) == "unresolved"
        # Use an original record that is wider than this pocket to model a
        # missing preview envelope. No new cutter or geometry is synthesized.
        missing = replace(sensor.choices[0], preview=sensor.library.rows[0])
        assert missing.partial and missing.pocket_residual is None
        original_group = options[SENSOR, VERK].groups[0]
        for choice in (unresolved, missing, *studies[COVER, COPENHAGEN].choices[:3]):
            assert compare_pocket_record(choice, original_group) is None

    assert all(report(study) == reports[key] for key, study in studies.items())
    assert tuple(compare(a, b) for a, b in pairs) == pair_reports
    return studies


def check_format(amount, change):
    assert amount(0., "mm") == "0 mm"
    assert change(0.) == change(-0.) == "0 mm³"
    for value in (nextafter(0., 1.), .0005, nextafter(.001, 0.)):
        assert re.fullmatch(r"(?:<|less than )0\.001 mm", amount(value, "mm"))
        assert re.fullmatch(r"(?:<|less than )0\.001 mm³ more", change(value))
        assert re.fullmatch(r"(?:<|less than )0\.001 mm³ less", change(-value))
    for value, displayed in ((.001, "0.001"), (1234.56789, "1234.568")):
        assert change(value).replace(",", "") == f"+{displayed} mm³"
        assert change(-value).replace(",", "").replace("−", "-") == f"-{displayed} mm³"


def check_native(reader, paths, studies, expected, private, views):
    from PySide6.QtTest import QTest
    from qcam_core import cutter_library, part, setup_project, simulation, tool_evidence
    from qcam_core.library_delta import compare
    from qcam_core.review_brief import encode
    from qcam_native import cutter_panel, simulation as native_simulation
    from qcam_native.qt_compat import Qt, QtCore as C, QtWidgets as W
    from tests.public_first_use import resize
    from tests.public_floors import click
    from tests.public_library_set import WorkspaceCheck, escape_dialog, modal_run, track_worker

    check_format(cutter_panel._pocket_amount, cutter_panel._pocket_change)

    def tab_to(dialog, target):
        for _ in dialog.findChildren(W.QWidget):
            if target.hasFocus():
                break
            focused = dialog.focusWidget()
            assert focused is not None
            QTest.keyClick(focused, Qt.Key_Tab)
        assert target.hasFocus(), target.accessibleName()

    def visible_records(dialog):
        table = dialog.table
        return tuple(int(table.item(row, 0).text().split()[0]) for row in range(table.rowCount())
                     if not table.isRowHidden(row))

    def current_item(dialog, record):
        table = dialog.table
        item = table.item(table.currentRow(), 0)
        assert item is not None and item.data(Qt.UserRole) == record.guid
        assert table.viewport().rect().contains(table.visualItemRect(item).center()), record.row
        return item

    def browse(dialog, record):
        table = dialog.table
        item, = [table.item(row, 0) for row in range(table.rowCount()) if not table.isRowHidden(row)
                 and table.item(row, 0).data(Qt.UserRole) == record.guid]
        table.scrollToItem(item, W.QAbstractItemView.PositionAtCenter)
        point = table.visualItemRect(item).center()
        assert table.viewport().rect().contains(point), record.row
        QTest.mouseClick(table.viewport(), Qt.LeftButton, pos=point)
        current_item(dialog, record)

    def within(dialog, widget):
        assert widget.isVisible()
        assert dialog.rect().contains(C.QRect(widget.mapTo(dialog, C.QPoint()), widget.size()))

    absence = r"measured target|corner radius gap|remaining vs preview|same modeled envelope|browsed minus preview"

    def check_absent(dialog):
        details = dialog.detail.toPlainText()
        assert re.search(absence, details, re.I) is None, details
        return details

    def check_identity(dialog, record):
        item = current_item(dialog, record)
        assert str(record.row) == item.text().split()[0] and record.guid in item.toolTip()
        detail = dialog.detail
        within(dialog, detail)
        within(dialog, dialog.table)
        assert detail.isReadOnly() and not detail.horizontalScrollBar().isVisible()
        assert not dialog.table.horizontalScrollBar().isVisible()
        done, = [button for button in dialog.findChildren(W.QAbstractButton) if button.text() == "Done"]
        within(dialog, done)
        text = detail.toPlainText()
        assert text.startswith(f"Row {record.row} · {record.label}\n"), text
        assert f"Fusion ID   {record.guid}\n" in text and f"Source unit   {record.unit}" in text
        assert f"Embedded holder   {record.holder_name or 'Unavailable'}" in text
        if record.holder_issue:
            assert record.holder_issue in text
        assert dialog.profile.segments == (() if record.holder_issue else record.segments)
        if record.segments:
            height, lower, upper = record.segments[0]
            assert f"Height {height:g} mm" in text and f"Lower Ø {lower:g} mm" in text
            assert f"Upper Ø {upper:g} mm" in text
        table = dialog.table
        assert table.item(table.currentRow(), 3).text() in text
        for column, value in ((1, record.diameter), (2, record.flute)):
            assert table.item(table.currentRow(), column).text() == f"{value:g}"
        return text

    def displayed(value, pinned):
        assert isclose(float(value.replace(",", "")), pinned, rel_tol=0, abs_tol=.000500001)

    def check_text(dialog, model, library, row, preview):
        study = studies[model, library]
        record = study.library.rows[row - 1]
        assert dialog.preview.guid == study.library.rows[preview - 1].guid and dialog.selected is None
        text = check_identity(dialog, record)
        target, = [line for line in text.splitlines() if "measured target" in line.casefold()]
        assert "depth" in target.casefold() and "corner radius" in target.casefold(), target
        values = re.findall(r"([\d,.]+)\s+mm\b", target)
        for actual, pinned in zip(values, SECTIONS[model][2:], strict=True):
            displayed(actual, pinned)
        values = expected[model, library, row]
        for label, pinned in zip(("Depth gap", "Corner radius gap"), values[:2], strict=True):
            match = re.search(rf"{label}\s+([\d,.]+)\s+mm(?!³)", text, re.I)
            assert match is not None, (label, text)
            displayed(match[1], pinned)
            if pinned == 0:
                assert match[1] == "0", text
        assert "Sharp corners remain" in text
        if values[0]:
            reach = SECTIONS[model][2] - values[0]
            assert f"Flute limits depth to {reach:g} mm" in text
        assert "Material below modeled depth" in text and "Corners in modeled layers" in text
        if row == preview:
            assert not re.search(r"remaining vs preview|same modeled envelope|browsed minus preview", text, re.I)
        elif row == 65 and library == VERK:
            assert f"same modeled envelope as preview row {preview} · 0 mm³ change" in text.casefold()
            assert "remaining vs preview" not in text.casefold()
        else:
            comparison = text.casefold().partition(f"remaining vs preview row {preview}")[2]
            comparison = comparison.partition("embedded holder")[0].replace("−", "-")
            assert "browsed minus preview" in comparison, text
            assert all(phrase in comparison for phrase in ("change below layers", "change in corners")), text
            numbers = re.findall(r"([+-][\d,.]+)\s*mm³", comparison)
            # The readout starts with the total, then the below-depth and corner contributions.
            for actual, pinned in zip(numbers, (values[4], values[2], values[3]), strict=True):
                displayed(actual, pinned)
            if library == DENHAC:
                assert "contained by row 25" in text.casefold() and "no larger corners" in text.casefold()
                assert "fewer modeled layers" in comparison, text
        return text

    def check_initial_view(dialog, *, equal_radius=False):
        phrases = ("Remaining vs preview", "Change below layers", "Change in corners",
                   "Measured target", "Depth gap", "Corner radius gap")
        if equal_radius:
            phrases += ("Same radius, fewer modeled layers.",)
        for phrase in phrases:
            cursor = dialog.detail.document().find(phrase)
            assert not cursor.isNull(), phrase
            assert dialog.detail.viewport().rect().contains(dialog.detail.cursorRect(cursor)), phrase

    class DimensionsCheck(WorkspaceCheck):
        def select_pocket(self):
            sim = self.sim
            sim.pause()
            sim.jump(0)
            sim.show_scene(3)
            sim.slider.setValue(720)
            assert sim.current() == sim.recess.index == 0 and sim.recess.isVisible()
            near(sim.recess.fraction, .72)

        def snapshot(self):
            w, sim = self.window, self.sim
            baseline = super().snapshot()
            choice = sim.study.choices[sim.current()]
            baseline.update(
                review_bytes=encode(w.review_document(), w.stock, w.pin),
                recess=(sim.recess.camera_pose(), sim.recess.index, sim.recess.fraction),
                assignment=(id(choice), id(choice.disk), choice.preview_ties, choice.preview_candidates),
            )
            return baseline

        def inspect(self, pair, button, check, *, keyboard=False):
            item = pair.tree.currentItem()
            baseline = (pair.selected_index(), pair.filter.currentIndex(), tuple(d.text() for d in pair.details))
            projector = cutter_panel.pocket_options
            projections = []

            def project(study, index):
                projections.append((study, index))
                return projector(study, index)

            def child(dialog):
                assert dialog.parentWidget() is pair and dialog.table.hasFocus()
                assert len(projections) == int(dialog.preview is not None)
                fail = AssertionError("Browsing reran import, reader, ranker or the envelope group projection")
                with ExitStack() as guards:
                    for module, attr in (
                        (cutter_panel, "pocket_options"), (tool_evidence, "pocket_options"),
                        (part, "read_part"), (setup_project, "import_step"), (cutter_library, "load_cutters"),
                        (simulation, "_preview"), (simulation, "simulate"), (simulation, "simulate_against"),
                        (native_simulation, "load_cutters"), (native_simulation, "simulate"),
                    ):
                        guards.enter_context(patch.object(module, attr, side_effect=fail))
                    check(dialog)
                assert len(projections) == int(dialog.preview is not None)
                if keyboard:
                    escape_dialog(dialog)
                else:
                    done, = [b for b in dialog.findChildren(W.QAbstractButton) if b.text() == "Done"]
                    click(done)

            if keyboard:
                tab_to(pair, button)
                trigger = lambda: QTest.keyClick(button, Qt.Key_Space)
            else:
                trigger = lambda: click(button)
            with patch.object(cutter_panel, "pocket_options", side_effect=project):
                modal_run(trigger, (cutter_panel.CutterDialog, child))
            assert W.QApplication.activeModalWidget() is pair
            assert button.hasFocus() and pair.tree.currentItem() is item
            assert (pair.selected_index(), pair.filter.currentIndex(), tuple(d.text() for d in pair.details)) == baseline

        def compare_pair(self, model, active, alternate, check, *, keyboard=False):
            self.window.activateWindow()
            QTest.qWait(40)
            before = self.snapshot()
            a, b = studies[model, active], studies[model, alternate]
            original = compare(a, b)["features"]

            def pair_check(pair):
                assert pair.tree.hasFocus() and pair.selected_index() == self.sim.current()
                assert pair.rows == original and not pair.switch
                assert trace.reads == [paths[alternate]] and trace.counts() == (1, 1, 1)
                assert trace.ranks[0][2].sha256 == PINS[alternate]
                check(pair)
                assert trace.counts() == (1, 1, 1) and pair.rows == original
                escape_dialog(pair)

            steps = (self.search(activate=True),) if keyboard else ()
            with track_worker() as trace:
                self.chooser([paths[alternate]], self.command if keyboard else self.compare_click,
                             *steps, self.pair(pair_check))
            assert self.sim.delta.hasFocus(), "Pair dismissal should focus Compare libraries"
            self.unchanged(before)

        def verk(self, pair, *, keyboard):
            model, library, preview = SENSOR, VERK, 105
            rows = studies[model, library].library.rows

            def check(dialog):
                assert visible_records(dialog) == tuple(range(1, 121))
                assert "17 of 120" in dialog.pocket_counts.text() and "6 distinct envelopes" in dialog.pocket_counts.text()
                assert "4 depth and corner options" in dialog.pocket_counts.text()
                summary = dialog.summary.text()
                assert "6 tied for preview volume" in summary and "Assigned row 105" in summary
                assert "Also tied rows 65, 71, 77, 91, 97" in summary
                check_text(dialog, model, library, preview, preview)
                toggle = dialog.pocket_filter
                within(dialog, toggle)
                if keyboard:
                    tab_to(dialog, toggle)
                    QTest.keyClick(toggle, Qt.Key_Space)
                else:
                    click(toggle)
                assert toggle.isChecked() and visible_records(dialog) == FILTER_ROWS
                current_item(dialog, rows[preview - 1])
                browse(dialog, rows[50])
                check_text(dialog, model, library, 51, preview)
                check_initial_view(dialog)
                self.capture(dialog, "verk-browsed-51")
                assert dialog.table.hasFocus()
                QTest.keyClick(dialog.table, Qt.Key_Down)
                check_text(dialog, model, library, 65, preview)
                self.capture(dialog, "verk-browsed-65")
                # End moves across a QTableWidget row. Follow each filtered record vertically.
                for row in FILTER_ROWS[3:]:
                    QTest.keyClick(dialog.table, Qt.Key_Down)
                    current_item(dialog, rows[row - 1])
                check_text(dialog, model, library, 117, preview)
                width, height = self.window.width(), self.window.height()
                before = self.snapshot()
                for transition in (1149, 1150, width):
                    resize(self.window, transition, height)
                    assert toggle.isChecked() and visible_records(dialog) == FILTER_ROWS
                    check_text(dialog, model, library, 117, preview)
                    assert self.snapshot() == before
                if keyboard:
                    tab_to(dialog, toggle)
                    QTest.keyClick(toggle, Qt.Key_Space)
                else:
                    click(toggle)
                assert not toggle.isChecked() and visible_records(dialog) == tuple(range(1, 121))
                current_item(dialog, rows[116])
                browse(dialog, rows[0])
                assert "Wider than the pocket" in check_identity(dialog, rows[0])
                check_absent(dialog)
                browse(dialog, rows[50])
                check_text(dialog, model, library, 51, preview)
                with patch.object(cutter_panel, "compare_pocket_record", return_value=None):
                    browse(dialog, rows[116])
                    assert "Flute limits depth to 3 mm" in check_identity(dialog, rows[116])
                    check_absent(dialog)
                dialog._show_record(-1)
                assert not dialog.detail.toPlainText() and not dialog.profile.isVisible()
                browse(dialog, rows[preview - 1])
                check_text(dialog, model, library, preview, preview)
                assert dialog.summary.text() == summary

            self.inspect(pair, pair.inspect_b, check, keyboard=keyboard)
            self.capture(pair, "verk-pair-after-return")

        def alternate(self, pair, model, name, row, preview, *, keyboard):
            def check(dialog):
                study = studies[model, name]
                check_text(dialog, model, name, preview, preview)
                browse(dialog, study.library.rows[row - 1])
                check_text(dialog, model, name, row, preview)
                check_initial_view(dialog, equal_radius=name == DENHAC)
                self.capture(dialog, f"{name.split('.')[0].lower()}-browsed-{row}")
                if model == DRAWER:
                    scroll = dialog.detail.verticalScrollBar()
                    if scroll.maximum():
                        scroll.setValue(scroll.maximum())
                        assert scroll.value() == scroll.maximum()
                    assert dialog.profile.isVisible(), "The original embedded holder must remain visible"

            self.inspect(pair, pair.inspect_a if name == DENHAC else pair.inspect_b, check, keyboard=keyboard)

        def empty_cases(self, pair, model):
            indexes = (0,) if model == SENSOR else (0, 1, 2)
            for index in indexes:
                pair.tree.setCurrentItem(pair.items[index])
                summary = ("No coverage" if model == SENSOR else
                           "Unassessed geometry" if index == 2 else "Full coverage")

                def check(dialog):
                    assert summary in dialog.summary.text()
                    assert dialog.pocket_counts is None and dialog.pocket_filter is None
                    assert "Embedded holder" in check_absent(dialog)

                self.inspect(pair, pair.inspect_a, check)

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

        def run(self):
            w = self.window
            w.show()
            w.activateWindow()
            try:
                resize(w, *SIZES[0])
                # The inherited snapshot verifies the preference bytes on
                # every comparison. Create them only in this temporary home.
                self.sim.memory.remember(paths[CARBIDE], PINS[CARBIDE])
                for model, active, alternate, check in (
                    (SENSOR, CARBIDE, VERK, self.verk),
                    (SENSOR, DENHAC, CARBIDE, lambda pair, **keys: self.alternate(pair, SENSOR, DENHAC, 19, 25, **keys)),
                    (DRAWER, COPENHAGEN, LANGMUIR, lambda pair, **keys: self.alternate(pair, DRAWER, LANGMUIR, 1, 3, **keys)),
                ):
                    self.load(model, active)
                    self.select_pocket()
                    for width, height in SIZES:
                        resize(w, width, height)
                        keyboard = width == 1440
                        self.compare_pair(model, active, alternate, lambda pair: check(pair, keyboard=keyboard),
                                          keyboard=keyboard)
                        if alternate == VERK:
                            self.command_availability()
                for model in (SENSOR, COVER):
                    self.load(model, COPENHAGEN)
                    self.sim.pause()
                    self.compare_pair(model, COPENHAGEN, CARBIDE,
                                      lambda pair: self.empty_cases(pair, model))
            finally:
                w.hide()
                w.recovery.release()
                self.app.processEvents()

    DimensionsCheck(reader, paths, private, views).run()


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
        expected = check_oracle(paths)
        studies = check_pure(paths, reader, expected)
        with TemporaryDirectory() as folder:
            check_native(reader, paths, studies, expected, Path(folder).resolve(), args.views)
    finally:
        verify_originals(paths)
    print("PASS CAM pocket dimensions", flush=True)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions")
    main()

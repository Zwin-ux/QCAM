"""Offscreen acceptance for the Design slot table on unchanged public originals."""
from dataclasses import dataclass, replace
from hashlib import sha256
from math import dist, isclose
import argparse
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

from tests.public_cutters import FILES
from tests.public_opening_offsets import original_paths, reference_catalog, run_oracle
from tests.public_plane_measure import BOTTOM, LONG, ORIGINALS, PLATFORM, READER_SHA, REV, SHORT, verify_inputs


@dataclass(frozen=True)
class Case:
    key: str
    faces: tuple[int, ...]
    side: int
    axis: tuple[float, float, float]
    size: tuple[float, float]
    center: tuple[float, float, float]
    occurrence: int
    cutter: int | None
    floor: int | None = None


# N47 lead's analytical rim evidence. Keys are not CAM indices.
SHORT_FIRST = Case("slot:0", (1, 28, 29, 30), 2, (1, 0, 0), (4, 8.686291501015),
                   (-21.5, 24, -35.156854249492), 10, 1)
SHORT_ROTATED = Case("slot:2", (3, 21, 50, 51), 2, (1, 0, 0), (4, 4.686291501015),
                     (-21.5, 8.242640687119, -13.257359312881), 11, 1)
LONG_FIRST = Case("slot:0", (1, 63, 160, 161), 2, (1, 0, 0), (4, 4.686291501015),
                  (-21.5, 135.757359312881, -29.742640687119), 30, 1)
REV_FIRST = Case("slot:0", (1, 2, 3, 4), 5, (1, 0, 0), (3.2, 5.372088326299),
                 (22.5, 7.892304845413, 3.5), 4, None)
BLIND = Case("feature:5", (81, 28, 29, 30, 31), 2, (0, 0, 1), (6.35, 26.5),
             (24.130247902114, -13.931605121898, 7), 6, 2, 81)
SHORT_BORE, REV_BORE, BLIND_DATUM = "feature:1", "feature:0", "feature:4"
SIZES = ((1024, 680), (1440, 900))
TERMS = ("Hole table", "Bore coordinates", "Slot coordinates")
COPENHAGEN, CARBIDE = "Copenhagen.tools", "Carbide3D.json"
TOL = 1e-8


def near(actual, expected, context, *, tolerance=TOL):
    assert isclose(actual, expected, rel_tol=0, abs_tol=tolerance), (context, actual, expected)


def analytical_references(reader, paths):
    from qcam_core import obrounds, setup_project

    references, other_opening = {}, None
    for filename, cases, count in ((SHORT, (SHORT_FIRST, SHORT_ROTATED), 12),
                                   (LONG, (LONG_FIRST,), 40), (PLATFORM, (BLIND,), 6),
                                   (REV, (REV_FIRST,), 10)):
        path = paths[filename]
        body = setup_project.import_step(path, reader, Event())
        rows = run_oracle(reader, filename, path, reference_catalog(filename, body))["entries"]
        references[filename] = by_key = {row["key"]: row for row in rows}
        assert sum(row["kind"].endswith(" slot") for row in rows) == count, filename
        for case in cases:
            row = by_key[case.key]
            assert tuple(i + 1 for i in row["faces"]) == case.faces, case
            assert case.side - 1 in row["supports"], case
            near(dist(row["center_mm"], case.center), 0, case.key)
            near(dist(row["axis"], case.axis), 0, case.key)
            near(row["size_mm"], case.size[0], case.key)
            near(row["length_mm"], case.size[1], case.key)
        if filename == LONG:
            other_opening, = (slot for slot in obrounds.scan_slots(body) if slot.key == LONG_FIRST.key)
    assert references[SHORT][SHORT_BORE]["faces"] == [9]
    assert references[REV][REV_BORE]["faces"] == [10]
    assert references[PLATFORM][BLIND_DATUM]["faces"][0] == 84
    return references, other_opening


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("SHORT_STEP", "LONG_STEP", "RECESSES", "REV_STEP", "LIBRARIES"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--extra", metavar="WORKBENCH", type=Path)
    parser.add_argument("--views", metavar="DIR", type=Path)
    args = parser.parse_args()
    assert __debug__ and os.environ.get("QT_QPA_PLATFORM") == "offscreen", "Use tools/quiet_check.py"
    assert Path.home().name.startswith("qcam-check-"), "Use the isolated quiet-check profile"
    runpy.run_path(str(ROOT / "launch.py"))["verify"]()
    paths = original_paths(args.SHORT_STEP, args.LONG_STEP, args.RECESSES, args.REV_STEP, args.extra)
    libraries = {name: args.LIBRARIES.absolute() / name for name in (COPENHAGEN, CARBIDE)}
    reader = Path(os.environ["QCAM_READER_PYTHON"])
    assert reader.is_absolute() and reader.is_file()
    engine = ROOT / "qcam_geometry" / "step_engine.py"

    def inputs():
        verify_inputs(paths)
        assert sha256(engine.read_bytes()).hexdigest() == READER_SHA
        for name, path in libraries.items():
            assert path.is_file() and not path.is_symlink(), name
            assert sha256(path.read_bytes()).hexdigest() == FILES[name][0], name

    inputs()
    views = args.views.resolve() if args.views else None
    if views:
        roots = {ROOT, *(path.parent.resolve() for path in (*paths.values(), *libraries.values()))}
        assert not any(views.is_relative_to(root) for root in roots)
        views.mkdir(mode=0o700)
    try:
        refs, other_opening = analytical_references(reader, paths)
        native(reader, paths, libraries, refs, other_opening, views)
    finally:
        inputs()


def native(reader, paths, libraries, refs, other_opening, views):
    from PySide6.QtTest import QTest
    from qcam_core.study_report import status_of
    from qcam_native import opening_navigation
    from qcam_native.hole_table import HoleTable
    from qcam_native.navigation import CommandDialog, enabled
    from qcam_native.qt_compat import Qt, QtCore as C, QtWidgets as W
    from qcam_native.recovery import DraftShelf
    from qcam_native.workspace import MainWindow
    from tests.public_hole_table import NUMBER, detail_vector, displayed, number, row_keys, row_number, select, selected
    from tests.public_opening_navigation import camera, edit_record, last_good
    from tests.public_rim import click
    from tests.public_workbench import modal, wait
    from tests.test_code_panel import modals, tab_to

    def words(dialog):
        return "\n".join([dialog.detail.toPlainText(), *(label.text() for label in dialog.findChildren(W.QLabel)
                                                       if label.isVisible())]).casefold()

    def search(dialog, query, *, keyboard=False):
        if keyboard:
            focused = W.QApplication.focusWidget()
            assert focused is not None and focused.window() is dialog
            QTest.keyClick(focused, Qt.Key_F, Qt.ControlModifier)
            assert dialog.query.hasFocus(), W.QApplication.focusWidget()
            dialog.query.selectAll()
            if query:
                QTest.keyClicks(dialog.query, query)
            else:
                QTest.keyClick(dialog.query, Qt.Key_Backspace)
        else:
            click(dialog.query)
            dialog.query.setText(query)

    def datum(dialog, name, *, keyboard=False):
        combo = dialog.datum
        i = combo.findData(name)
        assert i >= 0, name
        if keyboard:
            tab_to(combo)
            QTest.keyClick(combo, Qt.Key_Home)
            for _ in range(i):
                QTest.keyClick(combo, Qt.Key_Down)
        else:
            click(combo)
            view = combo.view()
            wait(view.isVisible)
            item = combo.model().index(i, combo.modelColumn(), combo.rootModelIndex())
            view.scrollTo(item)
            QTest.qWait(W.QApplication.doubleClickInterval() + 50)
            point = view.visualRect(item).center()
            assert view.indexAt(point) == item
            QTest.mouseMove(view.viewport(), point)
            click(view.viewport(), point)
            wait(lambda: not view.isVisible())
            wait(dialog.isActiveWindow)
            assert W.QApplication.focusWidget() is not None
            assert W.QApplication.focusWidget().window() is dialog
        assert combo.currentData() == name, combo.currentText()

    def row_reading(dialog, filename, case, datum_key=None):
        reference = refs[filename][case.key]
        origin = refs[filename][datum_key]["center_mm"] if datum_key else (0, 0, 0)
        xyz = tuple(a - b for a, b in zip(reference["center_mm"], origin))
        distance = dist(reference["center_mm"], origin) if datum_key else None
        reading = dialog.slot_reading
        assert selected(dialog) == case.key and reading is not None
        assert reading.entry is dialog.slot_table.entry(case.key)
        assert reading.datum is (dialog.slot_table.entry(datum_key) if datum_key else None)
        assert tuple(i + 1 for i in reading.entry.faces) == case.faces
        near(dist(reading.delta_mm, xyz), 0, case.key)
        if distance is not None:
            near(reading.distance_mm, distance, case.key)
        else:
            assert reading.distance_mm is None
        table = dialog.table
        r = row_number(dialog, case.key)
        headers = [table.horizontalHeaderItem(i).text().casefold() for i in range(table.columnCount())]
        cells = [table.item(r, i).text().strip() for i in range(table.columnCount())]
        assert reference["kind"].casefold() in [cell.casefold() for cell in cells], cells

        def field(term):
            index, = (i for i, header in enumerate(headers) if term in header.split() or term == header)
            return cells[index]

        displayed(field("width"), case.size[0])
        displayed(field("length"), case.size[1])
        for axis, value in zip("xyz", xyz):
            text = field(("δ" if datum_key else "") + axis)
            displayed(text, value)
            assert text.startswith("+") == bool(datum_key and value > TOL), text
        if distance is not None:
            displayed(field("3d"), distance)
        detail = dialog.detail.toPlainText()
        detail_vector(detail, ("reference rim center", "xyz"), reference["center_mm"])
        detail_vector(detail, ("outward axis", "xyz"), reference["axis"])
        if datum_key is not None:
            detail_vector(detail, ("δ", "xyz"), xyz)
            assert "3d" in detail.casefold() and re.search(r"\bmm\b", detail)
        assert set(case.faces).issubset(map(int, re.findall(r"\bF(\d+)\b", detail))), detail
        assert "depth" in detail.casefold(), detail
        if case.floor:
            assert any(f"F{case.floor}" in line and "floor" in line.casefold()
                       for line in detail.splitlines()), detail
            assert any("open side" in line.casefold() for line in detail.splitlines()), detail
            assert any("depth" in line.casefold() and "2.2" in line for line in detail.splitlines()), detail
        else:
            assert "recorded rim" in detail.casefold(), detail
        return detail

    def fit(dialog, window):
        assert dialog.width() < window.width() and dialog.height() < window.height()
        assert dialog.table.horizontalScrollBar().maximum() == 0
        assert dialog.detail.horizontalScrollBar().maximum() == 0
        for widget in (dialog.table, dialog.query, dialog.datum, dialog.detail, dialog.show_cam, dialog.precision):
            assert widget.isVisible() and not widget.visibleRegion().isEmpty(), widget
        table = dialog.table
        header = table.horizontalHeader()
        for r in range(table.rowCount()):
            if table.isRowHidden(r):
                continue
            for c in range(table.columnCount()):
                item = table.item(r, c)
                if NUMBER.fullmatch(item.text()):
                    assert table.fontMetrics().horizontalAdvance(item.text()) + 10 <= header.sectionSize(c), item.text()
        combo = dialog.datum
        assert combo.currentText() and combo.accessibleName()
        for i in range(1, combo.count()):
            assert combo.itemData(i, Qt.ToolTipRole) or combo.itemData(i, Qt.AccessibleDescriptionRole), i

    class Check:
        def __init__(self, window, width, height):
            self.w, self.sim, self.holes = window, window.simulation, window.tools.holes
            self.width, self.height = width, height

        def size(self, width):
            self.w.resize(width, self.height)
            W.QApplication.processEvents()
            assert self.w.size() == C.QSize(width, self.height)
            assert (self.w.rail.width() < 60) == (width < 1150)

        def capture(self, widget, name):
            if views:
                assert widget.grab().save(str(views / f"{name}-{self.width}.png")), name

        def protected(self):
            path = self.w.recovery.path
            return path.read_bytes() if path.is_file() else None

        def state(self):
            return last_good(self.w), self.protected()

        def design_state(self):
            w, v = self.w, self.w.viewport
            return (id(w.doc), edit_record(w), w.generation, camera(v), v.plane,
                    v.measurement, tuple(v._faces), self.protected())

        def focus(self, widget):
            # Offscreen setup. Focus return is checked before this is called again.
            self.w.activateWindow()
            widget.setFocus()
            wait(lambda: self.w.isActiveWindow() and widget.hasFocus())

        def focus_return(self, *widgets):
            assert self.w.focusWidget() in widgets, self.w.focusWidget()
            if self.w.isActiveWindow():
                assert W.QApplication.focusWidget() in widgets

        def read(self, name):
            w = self.w
            with patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Discard):
                assert w.open_path(paths[name], preview=True), w.alert.text()
                wait(lambda: not w.job)
            assert w.brief_active and w.doc.primary.key == "step:" + ORIGINALS[name][0]
            if self.sim.library:
                assert self.sim.active and self.sim.source is w.doc.primary
                self.sim.leave()

        def command_results(self, dialog, target):
            assert isinstance(dialog, CommandDialog) and dialog.query.hasFocus()
            for term in TERMS:
                dialog.query.clear()
                QTest.keyClicks(dialog.query, term)
                result = [dialog.entries[dialog.results.item(i).data(Qt.UserRole)][1]
                          for i in range(dialog.results.count())]
                assert result == ([target] if target else []), (term, result)

        def command(self, target=None, inspect=None):
            w = self.w
            self.focus(w.commands)

            def chooser(dialog):
                self.command_results(dialog, target)
                QTest.keyClick(dialog.query, Qt.Key_Return if inspect else Qt.Key_Escape)

            trigger = lambda: QTest.keyClick(w.commands, Qt.Key_K, Qt.ControlModifier)
            if inspect:
                modals(trigger, (CommandDialog, chooser), (HoleTable, inspect))
            else:
                modal(trigger, chooser)

        def browse(self, inspect):
            self.focus(self.holes)
            modal(lambda: click(self.holes), inspect)

        def slots(self, dialog, *, keyboard=False):
            assert isinstance(dialog, HoleTable) and dialog.windowTitle() == "Hole table"
            assert dialog.bores.isChecked() and dialog.bores.isVisible() and dialog.slots.isVisible()
            assert dialog.slot_table is None and dialog.slot_reading is None
            assert all(key.startswith("feature:") for key in row_keys(dialog))
            if keyboard:
                # A stacked command sheet can report a modal before Qt has
                # delivered its first focus event. Observe the real Tab chain.
                wait(lambda: dialog.isActiveWindow() and dialog.focusWidget() is not None
                     and dialog.focusWidget().hasFocus())
                tab_to(dialog.bores)
                QTest.keyClick(dialog.bores, Qt.Key_Right)
                assert dialog.slots.hasFocus()
                if not dialog.slots.isChecked():
                    QTest.keyClick(dialog.slots, Qt.Key_Space)
            else:
                click(dialog.slots)
            assert dialog.slots.isChecked() and dialog.slot_table is not None
            assert dialog.datum.currentData() is None and dialog.datum.currentText() == "Model origin"
            assert dialog.show_cam.isVisible() and not dialog.show_feature.isVisible()

        def parent_setup(self):
            w = self.w
            if not w.brief.isVisible():
                click(w.inspector_button)
            w.brief.open_detail("geometry", picked=SHORT_BORE)
            w.viewport.look("Isometric")
            click(w.tools.fit)
            assert w.brief.isVisible() and w.doc.selection == SHORT_BORE
            w.tools.section.setCurrentIndex(w.tools.section.findData("Z"))
            click(w.tools.measure)
            pair = w.tools.pair
            for combo, feature in ((pair.a, "feature:0"), (pair.b, SHORT_BORE)):
                i = combo.findData(feature)
                assert i >= 0
                combo.setCurrentIndex(i)
            pair.name.setText("Slot table datum check")
            click(pair.pin)
            assert w.review_document().inspection.pins and self.protected()
            assert w.doc.inspection.section == "Z" and w.viewport.measurement is not None

        def short_view(self, dialog, *, keyboard=False, connected=False, capture=False):
            assert selected(dialog) == SHORT_BORE
            if capture and not connected:
                self.capture(dialog, "indexed-bores")
            self.slots(dialog, keyboard=keyboard)
            assert len(row_keys(dialog)) == 12 and not dialog.stepped.isVisible()
            for face in (1, 10, 28):
                search(dialog, f"f{face}", keyboard=keyboard)
                expected = [key for key, row in refs[SHORT].items()
                            if row["kind"] == "Through slot" and face - 1 in row["faces"]]
                assert row_keys(dialog) == expected, (face, row_keys(dialog), expected)
            select(dialog, SHORT_FIRST.key)
            search(dialog, "tHrOuGh SlOt 8.68629 f28", keyboard=keyboard)
            assert row_keys(dialog) == [SHORT_FIRST.key]
            row_reading(dialog, SHORT, SHORT_FIRST)
            datum(dialog, SHORT_BORE, keyboard=keyboard)
            assert "bore entry" in dialog.datum.currentText().casefold() and "F10" in dialog.datum.currentText()
            assert dialog.query.text() == "tHrOuGh SlOt 8.68629 f28"
            row_reading(dialog, SHORT, SHORT_FIRST, SHORT_BORE)
            assert dialog.show_cam.isEnabled() == connected
            if not connected:
                assert "no cam library" in words(dialog)
                QTest.keyClick(dialog.table, Qt.Key_Return)
                assert dialog.isVisible()
            fit(dialog, self.w)
            if capture:
                search(dialog, "F28")
                row_reading(dialog, SHORT, SHORT_FIRST, SHORT_BORE)
                self.capture(dialog, "slots-f28-from-f10" + ("-cam" if connected else ""))
            rounded = dialog.detail.toPlainText()
            click(dialog.precision)
            full = row_reading(dialog, SHORT, SHORT_FIRST, SHORT_BORE)
            assert len(full) > len(rounded)
            precise = [number(value) for value in NUMBER.findall(full)]
            assert any(abs(value - SHORT_FIRST.center[2]) <= TOL for value in precise), full
            assert any(abs(value - 30.716917227737) <= TOL for value in precise), full
            if self.width == 1440 and capture and not connected:
                for edge in (1149, 1150, self.width):
                    self.size(edge)
                    fit(dialog, self.w)
                    row_reading(dialog, SHORT, SHORT_FIRST, SHORT_BORE)
            search(dialog, "F50", keyboard=keyboard)
            assert row_keys(dialog) == [SHORT_ROTATED.key] and dialog.slot_reading is None
            assert not dialog.show_cam.isEnabled()
            search(dialog, "", keyboard=keyboard)
            assert selected(dialog) == SHORT_FIRST.key
            datum(dialog, SHORT_FIRST.key, keyboard=keyboard)
            row_reading(dialog, SHORT, SHORT_FIRST, SHORT_FIRST.key)
            search(dialog, "f28", keyboard=keyboard)
            click(dialog.bores)
            assert dialog.bores.isChecked() and not dialog.query.text() and not dialog.precision.isChecked()
            search(dialog, "F10", keyboard=keyboard)
            assert row_keys(dialog) == [SHORT_BORE]
            click(dialog.slots)
            assert dialog.slots.isChecked() and dialog.query.text() == "f28"
            assert dialog.precision.isChecked() and dialog.datum.currentData() == SHORT_FIRST.key
            row_reading(dialog, SHORT, SHORT_FIRST, SHORT_FIRST.key)
            dialog.query.setFocus()
            QTest.keyClick(dialog.query, Qt.Key_Escape)
            assert dialog.isVisible() and not dialog.query.text() and len(row_keys(dialog)) == 12
            if keyboard:
                old = selected(dialog)
                direction = Qt.Key_Down if row_keys(dialog)[-1] != old else Qt.Key_Up
                QTest.keyClick(dialog.query, direction)
                assert selected(dialog) in row_keys(dialog) and selected(dialog) != old
            QTest.keyClick(W.QApplication.focusWidget(), Qt.Key_Escape)
            assert dialog.result() == W.QDialog.Rejected and not dialog.isVisible()

        def matching(self, dialog, filename, case, datum_key=None, *, keyboard=False):
            self.slots(dialog, keyboard=keyboard)
            search(dialog, f"F{case.faces[0]}", keyboard=keyboard)
            assert row_keys(dialog) == [case.key], row_keys(dialog)
            select(dialog, case.key)
            if datum_key is not None:
                datum(dialog, datum_key, keyboard=keyboard)
            row_reading(dialog, filename, case, datum_key)
            return dialog.slot_reading.entry

        def destination(self, filename, case, position, activation, datum_key=None):
            w, sim = self.w, self.sim
            before = self.design_state()
            study, library = sim.study, sim.library
            target = study.choices[case.occurrence - 1]
            name = {PLATFORM: "blind", REV: "no-cutter"}.get(
                filename, "rotated" if activation == "return" else "resumed")

            def follow(d):
                entry = self.matching(d, filename, case, datum_key, keyboard=activation == "return")
                assert d.show_cam.isEnabled(), words(d)
                assert target.hole == entry.opening and type(target.hole) is type(entry.opening)
                assert self.design_state() == before
                fit(d, self.w)
                self.capture(d, name + "-datum")
                if activation == "return":
                    tab_to(d.query)
                    QTest.keyClick(d.query, Qt.Key_Return)
                elif activation == "double":
                    select(d, case.key, double=True)
                else:
                    click(d.show_cam)
                assert d.result() == W.QDialog.Accepted and not d.isVisible()

            self.browse(follow)
            assert sim.active and w.pages.currentWidget() is sim
            assert sim.source is w.doc.primary and sim.study is study and sim.library is library
            assert sim.scenes.currentWidget() is sim.view and sim.view.study is study
            assert sim.current() == sim.view.index == case.occurrence - 1 and sim.slider.value() == position
            near(sim.view.fraction, (position % 1000) / 1000, case.key)
            assert not sim.timer.isActive() and sim.study.choices[sim.current()] is target
            assert sim.view._selected() is target.hole and target.hole.key == case.key
            assert tuple(face + 1 for face in target.hole.faces) == case.faces
            assert status_of(target) == ("full" if case.cutter else "unresolved")
            assert (target.disk.row if target.disk else None) == case.cutter
            if case.cutter:
                assert target.disk is library.rows[case.cutter - 1]
            assert self.design_state() == before
            W.QApplication.processEvents()
            self.capture(w, name + "-in-cam")

        def back_to_design(self, filename, case):
            """Start with the actual paused CAM slot, including a blind floor or missing cutter."""
            w, sim = self.w, self.sim
            target = sim.study.choices[sim.current()]
            assert case.key == target.hole.key
            assert sim.show_design.isVisible() and sim.show_design.isEnabled()
            assert sim.show_design.accessibleName() == "Show in Design"
            assert "Slot coordinates" in sim.show_design.accessibleDescription()
            saved, origin = self.design_state(), self.state()
            name = {SHORT: "rotated", REV: "no-cutter", PLATFORM: "blind"}[filename]

            def presented(d):
                assert d.slots.isChecked() and d._selected().key == case.key
                assert not d.query.text() and d.datum.currentData() is None
                assert d.show_cam.isVisible() and d.show_cam.isEnabled(), words(d)
                assert not sim.active and self.design_state() == saved
                wait(lambda: d.table.hasFocus())
                r = d.table.visualItemRect(d.table.currentItem())
                assert d.table.viewport().rect().contains(r.center())
                row_reading(d, filename, case)
                fit(d, w)

            def dismiss(d):
                presented(d)
                self.capture(d, name + "-from-cam")
                search(d, "F" + str(case.faces[0]), keyboard=True)
                QTest.keyClick(d.query, Qt.Key_Escape)
                assert d.isVisible() and not d.query.text()
                QTest.keyClick(d.query, Qt.Key_Escape)
                assert not d.isVisible() and d.result() == W.QDialog.Rejected

            def choose(d):
                for query in ("Show in Design", "Slot coordinates"):
                    d.query.clear()
                    QTest.keyClicks(d.query, query)
                    assert d.results.count() == 1, query
                    assert d.entries[d.results.item(0).data(Qt.UserRole)][1] is sim.show_design
                QTest.keyClick(d.query, Qt.Key_Return)

            def confirm(d):
                presented(d)
                QTest.keyClick(d.table, Qt.Key_Return)
                assert d.result() == W.QDialog.Accepted

            self.focus(sim.show_design)
            modals(lambda: click(sim.show_design), (HoleTable, dismiss))
            assert self.state() == origin
            self.focus_return(sim.show_design)
            if filename == SHORT:
                # Cancel from the same opening in Stock with the inspector closed.
                click(sim.buttons[0])
                click(sim.stock_view.cameras["Plan"])
                stock_camera = sim.stock_view.camera_pose()
                assert stock_camera[-1] == "Plan"
                click(w.inspector_button)
                assert not sim.panel.isVisible() and sim.scenes.currentWidget() is sim.stock_view
                before = self.state()
                self.capture(w, "stock-slot-hidden-inspector")
                modals(lambda: click(sim.show_design), (HoleTable, lambda d: (presented(d), d.reject())))
                assert self.state() == before and not sim.panel.isVisible()
                assert sim.stock_view.camera_pose() == stock_camera
                self.focus_return(sim.show_design)
                click(w.inspector_button)
                click(sim.buttons[1])
            at = sim.slider.value()
            self.focus(sim.view)
            modals(lambda: QTest.keyClick(sim.view, Qt.Key_K, Qt.ControlModifier),
                   (CommandDialog, choose), (HoleTable, confirm))
            assert sim.active and sim.slider.value() == at
            assert sim.study.choices[sim.current()] is target and sim.view._selected() is target.hole
            assert self.design_state() == saved
            self.focus_return(sim.view)
            if filename != SHORT:
                return

            request, reason = opening_navigation.offer(w, "design")
            assert request is not None and not reason
            paused = self.state()
            with patch.object(HoleTable, "_start_slot", side_effect=ValueError):
                assert not opening_navigation.activate(w, request)
            assert self.state() == paused and "Slot evidence changed" in w.alert.text()
            self.focus_return(sim.show_design)
            w.message()

            def reject_outbound(window, outbound):
                window.message("Rejected slot transfer.")
                return False

            with patch.object(opening_navigation, "_activate_slot", side_effect=reject_outbound):
                modals(lambda: click(sim.show_design), (HoleTable, confirm))
            assert self.state() == paused and w.alert.text() == "Rejected slot transfer."
            self.focus_return(sim.show_design)
            w.message()

            def choose_another(d):
                presented(d)
                select(d, SHORT_FIRST.key)
                row_reading(d, SHORT, SHORT_FIRST)
                click(d.show_cam)

            click(sim.buttons[0])
            prior = self.state()
            stock_camera = sim.stock_view.camera_pose()
            with patch.object(opening_navigation, "_arrived", return_value=False) as arrival:
                modals(lambda: click(sim.show_design), (HoleTable, choose_another))
                assert arrival.call_count == 1 and arrival.call_args.args[2] == 9000
            assert self.state() == prior and sim.stock_view.camera_pose() == stock_camera
            assert w.alert.text() == "Could not show the verified slot."
            self.focus_return(sim.show_design)
            w.message()
            modals(lambda: click(sim.show_design), (HoleTable, choose_another))
            assert sim.active and sim.view._selected().key == SHORT_FIRST.key
            assert sim.slider.value() == (SHORT_FIRST.occurrence - 1) * 1000
            assert self.design_state() == saved
            self.focus_return(sim.view)
            # The same index and faces cannot authorize an old library's command.
            request, reason = opening_navigation.offer(w, "design")
            assert request is not None and not reason
            assert sim.connect_file(libraries[CARBIDE], expected_sha256=FILES[CARBIDE][0])
            self.refusal(request)
            assert sim.connect_file(libraries[COPENHAGEN], expected_sha256=FILES[COPENHAGEN][0])
            self.refusal(request)
            request, reason = opening_navigation.offer(w, "design")
            assert request is not None and not reason
            old = sim.study.choices
            overlap = list(old)
            overlap[SHORT_ROTATED.occurrence - 1] = old[SHORT_FIRST.occurrence - 1]
            object.__setattr__(sim.study, "choices", tuple(overlap))
            try:
                self.refusal(request)
            finally:
                object.__setattr__(sim.study, "choices", old)

        def offer(self, filename, case):
            collected = []

            def read(d):
                entry = self.matching(d, filename, case)
                request, reason = opening_navigation.offer_slot(self.w, d.slot_table, entry)
                assert request is not None and not reason, reason
                before = self.state()
                assert not opening_navigation.activate(self.w, request), "Transfer during a live modal"
                assert self.state() == before
                collected.extend((request, d.slot_table, entry))
                d.reject()

            self.browse(read)
            return collected

        def refusal(self, request):
            before = self.state()
            assert not opening_navigation.activate(self.w, request)
            assert self.state() == before

        def accepted_then_changed(self):
            # Change a binding precisely after accepting the real modal and
            # before its request can follow. Reject it and consume it once.
            w, sim = self.w, self.sim
            forward = opening_navigation.activate
            before = self.state()
            for name, changed in (("library", replace(sim.library)), ("study", replace(sim.study))):
                collected = []

                def inspect(d):
                    self.matching(d, SHORT, SHORT_FIRST)
                    assert d.show_cam.isEnabled()
                    click(d.show_cam)
                    assert d.result() == W.QDialog.Accepted and d._cam_request is not None

                def intercept(owner, request):
                    assert owner is w and request.owner._cam_request is request
                    assert W.QApplication.activeModalWidget() is None
                    with patch.object(sim, name, changed):
                        followed = forward(owner, request)
                    collected.append((followed, request))
                    return followed

                with patch.object(opening_navigation, "activate", side_effect=intercept):
                    self.browse(inspect)
                (followed, request), = collected
                assert not followed and request.owner._cam_request is None
                self.refusal(request)
                assert self.state() == before

        def altered_choices(self):
            sim = self.sim
            study = sim.study
            original = study.choices
            target = SHORT_FIRST.occurrence - 1
            neighbor = SHORT_ROTATED.occurrence - 1
            primary, other = original[target], original[neighbor]
            variants = (
                ("missing", target, other),
                ("same key from another original", target, replace(primary, hole=other_opening)),
                ("competing owned face", neighbor, replace(other, hole=replace(other.hole,
                   faces=(primary.hole.faces[0], *other.hole.faces[1:])))),
                ("duplicate exact key", neighbor, primary),
            )
            for label, index, choice in variants:
                request, _, _ = self.offer(SHORT, SHORT_FIRST)
                changed = list(original)
                changed[index] = choice
                object.__setattr__(study, "choices", tuple(changed))
                try:
                    def inspect(d):
                        entry = self.matching(d, SHORT, SHORT_FIRST)
                        offer, reason = opening_navigation.offer_slot(self.w, d.slot_table, entry)
                        assert offer is None and reason and not d.show_cam.isEnabled(), label
                        QTest.keyClick(d.table, Qt.Key_Return)
                        assert d.isVisible() and d.slot_reading.entry is entry, label
                        d.reject()

                    before = self.state()
                    self.browse(inspect)
                    self.refusal(request)
                    assert self.state() == before, label
                finally:
                    object.__setattr__(study, "choices", original)

        def stale(self):
            w, sim = self.w, self.sim
            request, foreign_table, foreign_entry = self.offer(SHORT, SHORT_FIRST)
            prior = sim.library
            assert sim.connect_file(libraries[CARBIDE], expected_sha256=FILES[CARBIDE][0])
            sim.leave()
            assert sim.library is not prior and sim.library.sha256 == FILES[CARBIDE][0]
            self.refusal(request)
            assert sim.connect_file(libraries[COPENHAGEN], expected_sha256=FILES[COPENHAGEN][0])
            sim.leave()
            request, _, _ = self.offer(SHORT, SHORT_FIRST)
            body = w.doc.primary
            self.read(SHORT)
            assert w.doc.primary is not body and w.doc.primary.key == body.key
            self.refusal(request)
            request, _, _ = self.offer(SHORT, SHORT_FIRST)

            def replace_under_dialog(d, *, hidden=False):
                self.matching(d, SHORT, SHORT_FIRST)
                if hidden:
                    click(d.bores)
                    assert d.bores.isChecked() and d.slot_table is not None
                self.read(LONG)
                assert d.isVisible() and w.doc.primary.key != body.key
                if hidden:
                    click(d.slots)
                assert d.slots.isChecked() and d.table.rowCount() == 0 and d.datum.count() == 1
                assert d.slot_table is None and not d.detail.toPlainText()
                assert d.slot_reading is None and not d.show_cam.isEnabled() and "reopen" in words(d)
                before = self.state()
                QTest.keyClick(d.query, Qt.Key_Return)
                assert self.state() == before and d.isVisible()
                d.reject()

            self.browse(replace_under_dialog)
            self.refusal(request)
            self.read(SHORT)
            self.browse(lambda d: replace_under_dialog(d, hidden=True))

            def long_mirror(d):
                entry = self.matching(d, LONG, LONG_FIRST)
                assert entry.key == foreign_entry.key and entry.faces != foreign_entry.faces
                for table, selection in ((d.slot_table, foreign_entry), (foreign_table, foreign_entry)):
                    offer, reason = opening_navigation.offer_slot(w, table, selection)
                    assert offer is None and reason
                assert d.show_cam.isEnabled()
                d.reject()

            self.browse(long_mirror)

        def empty_and_stepped(self):
            self.read(BOTTOM)
            before = self.state()

            def inspect(d):
                assert d.stepped.isVisible() and d.slot_table is None
                click(d.stepped)
                keys = row_keys(d)
                assert keys and all(key.startswith("profile:") for key in keys)
                selected_profile = selected(d)
                click(d.precision)
                click(d.slots)
                assert d.slots.isChecked() and not row_keys(d) and d.slot_reading is None
                assert not d.show_cam.isEnabled() and "no verified slots" in words(d)
                click(d.stepped)
                assert row_keys(d) == keys and d.precision.isChecked() and selected(d) == selected_profile
                d.reject()

            self.browse(inspect)
            assert self.state() == before

        def run(self):
            w, sim = self.w, self.sim
            self.command()
            self.read(SHORT)
            self.parent_setup()
            before = self.state()
            self.browse(lambda d: self.short_view(d, capture=True))
            self.focus_return(self.holes, w.viewport)
            assert self.state() == before
            self.command(self.holes, lambda d: self.short_view(d, keyboard=True))
            self.focus_return(w.commands, w.viewport)
            assert self.state() == before
            for hide in (False, True):
                if hide:
                    self.holes.hide()
                else:
                    self.holes.setEnabled(False)
                assert self.holes not in [control for _, control, _ in enabled(w)]
                self.command()
                if hide:
                    self.holes.show()
                else:
                    self.holes.setEnabled(True)
            click(w.inspector_button)
            assert not w.brief.isVisible() and self.holes.isVisible()
            before = self.state()
            self.browse(self.short_view)
            assert self.state() == before
            click(w.inspector_button)
            assert sim.connect_file(libraries[COPENHAGEN], expected_sha256=FILES[COPENHAGEN][0])
            assert sim.active and sim.source is w.doc.primary
            sim.show_scene(1)
            sim.slider.setValue(4375)
            click(w.sim_button)
            assert not sim.active and not sim.timer.isActive() and sim.slider.value() == 4375
            before = self.state()
            self.browse(lambda d: self.short_view(d, connected=True, capture=True))
            assert self.state() == before
            click(w.sim_button)
            assert sim.active and sim.slider.value() == 4375
            click(sim.play)
            wait(lambda: sim.slider.value() > 4375)
            click(sim.play)
            assert not sim.timer.isActive()
            sim.slider.setValue(4375)
            click(w.sim_button)
            self.destination(SHORT, SHORT_ROTATED, 10000, "return", SHORT_FIRST.key)
            sim.slider.setValue(10375)
            click(w.sim_button)
            self.destination(SHORT, SHORT_ROTATED, 10375, "double", SHORT_FIRST.key)
            self.back_to_design(SHORT, SHORT_ROTATED)
            sim.leave()
            if self.width == 1440:
                self.accepted_then_changed()
                self.altered_choices()
                self.stale()
            self.read(PLATFORM)
            self.destination(PLATFORM, BLIND, 5000, "pointer", BLIND_DATUM)
            self.back_to_design(PLATFORM, BLIND)
            self.read(REV)
            self.destination(REV, REV_FIRST, 3000, "pointer", REV_BORE)
            self.back_to_design(REV, REV_FIRST)
            if self.width == 1440:
                self.empty_and_stepped()

    app = W.QApplication([])
    assert app.platformName() == "offscreen"
    for width, height in SIZES:
        with TemporaryDirectory(prefix="qcam-slot-table-") as temp:
            shelf = DraftShelf(Path(temp).resolve() / "Drafts")
            w = MainWindow(reader_python=reader, recovery=shelf.new())
            check = Check(w, width, height)
            try:
                w.show()
                w.activateWindow()
                check.size(width)
                check.run()
            finally:
                with patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Discard):
                    w.close()
                app.processEvents()
        print(f"PASS offscreen slot coordinates from CAM {width}", flush=True)
        print(f"PASS offscreen slot table {width}", flush=True)


if __name__ == "__main__":
    main()

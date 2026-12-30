"""Exercise the public Plate controls and sections for nominal through-slot sweeps."""
import argparse
from hashlib import sha256
import math
import os
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT / "launch.py"))["verify"]()
sys.path.insert(0, str(ROOT))

from PySide6.QtTest import QTest
from qcam_native.cut_section import _section
from qcam_native.cutter_panel import CutterDialog
from qcam_native.feature_browser import FeatureBrowser
from qcam_native.library_delta import Comparison
from qcam_native.navigation import CommandDialog
from qcam_native.qt_compat import Qt, QtCore as C, QtGui as G, QtWidgets as W
from qcam_native.recovery import DraftShelf
from qcam_native.simulation import STEPS
from qcam_native.workspace import MainWindow
from tests.public_cutters import FILES
from tests.public_floors import click, wait
from tests.public_library_set import escape_dialog, modal_run
from tests.public_offset_slot_sweep import (
    PLATE_PINS, VERKSTADEN, VERKSTADEN_PIN, checked_bytes, close, expected_phase,
    fusion_rows, nominal_dimensions, read_sections, reference_pool, slot_area,
)

COPENHAGEN = "Copenhagen.tools"
CARBIDE = "Carbide3D.json"
LANGMUIR = "Langmuir.json"
SIZES = ((1024, 680), (1440, 900))


def has_ink(image, rgba):
    # Test the painted cutter, independent of the section and preview data.
    pixels = image.convertToFormat(G.QImage.Format_RGBA8888)
    return pixels.constBits().tobytes().count(bytes.fromhex(rgba)) > 0


class OffsetSlotViewCheck:
    def __init__(self, reader, private, views, plates, exports, pins, originals, geometry):
        self.app = W.QApplication([])
        assert self.app.platformName() == "offscreen"
        self.shelf = DraftShelf(private / "Drafts")
        self.shelf.root.mkdir(mode=0o700)
        self.window = MainWindow(reader_python=reader, recovery=self.shelf.new())
        self.sim = self.window.simulation
        self.views = views
        self.plates = plates
        self.exports = exports
        self.pins = pins
        self.originals = originals
        self.geometry = geometry

    def capture(self, name, widget=None):
        widget = widget or self.window
        QTest.qWait(40)
        assert widget.isVisible() and not self.window.alert.isVisible(), self.window.alert.text()
        assert widget.width() <= self.window.width() and widget.height() <= self.window.height()
        image = widget.grab()
        assert not image.isNull()
        if self.views:
            assert image.save(str(self.views / f"{name}-{self.window.width()}.png"))
        return image.toImage()

    def resize(self, width, height):
        self.window.resize(width, height)
        QTest.qWait(60)
        assert self.window.size() == C.QSize(width, height), self.window.size()

    def snapshot(self):
        w, s = self.window, self.sim
        drafts = tuple((p.relative_to(self.shelf.root), sha256(p.read_bytes()).digest())
                       for p in sorted(self.shelf.root.rglob("*")) if p.is_file())
        return (id(w.doc), id(s.source), id(s.study), s.library_path, s.library.sha256,
                s.slider.value(), s.scenes.currentIndex(), s.stock_view.camera_pose(),
                w.dirty, drafts)

    def load(self, plate, library, full):
        w, s = self.window, self.sim
        assert w.open_path(self.exports[library], preview=True)
        assert w.open_path(self.plates[plate], preview=True)
        wait(lambda: not w.job)
        assert s.active and s.stock.available and s.stock_view.isVisible()
        assert s.source is w.doc.primary and s.source.raw == self.originals[self.plates[plate]]
        assert s.study.source_key == "step:" + self.pins[self.plates[plate]]
        assert s.study.geometry == s.source.index.geometry_digest
        assert s.study.library is s.library and s.library_path == self.exports[library]
        assert s.library.sha256 == self.pins[self.exports[library]] and s.study.simulated == full
        assert not w.dirty and not s.timer.isActive()

    def expected_slot(self, plate, library, index, wanted_row, wanted_width):
        s = self.sim
        choice = s.study.choices[index]
        h = choice.hole
        geometry = self.geometry[plate]
        faces = tuple(sorted(h.faces))
        first, second = ([loop for loop in phase["openings"] if tuple(loop["owners"]) == faces]
                         for phase in geometry["sections"])
        opening, = first
        again, = second
        assert len(faces) == 4 and h.key == f"slot:{faces[0]}" and h.kind == "Through slot"
        assert len(opening["ends"]) == 2
        close(math.dist(*opening["ends"]), math.dist(*again["ends"]))
        close(opening["radius"], again["radius"])
        close(opening["area"], again["area"])
        center = tuple((a + b) / 2 for a, b in zip(*opening["ends"], strict=True))
        close(math.dist(h.center[1:], center), 0)
        height = geometry["bounds"][3] - geometry["bounds"][0]
        span = math.dist(*opening["ends"])
        width = 2 * opening["radius"]
        close(width, wanted_width)
        close(h.span, span)
        close(h.depth, height)
        close(choice.volume, opening["area"] * height)

        path = self.exports[library]
        records = fusion_rows(self.originals[path], library)
        _, _, _, row = reference_pool(records, width, height)
        assert row == wanted_row
        assert choice.tool.row == row and choice.tool is s.library.rows[row - 1]
        record = records[row - 1]
        assert choice.tool.guid == record["guid"].strip().lower()
        diameter, _ = nominal_dimensions(record)
        close(choice.size, diameter)
        close(s.stock.target, geometry["volume"])
        return choice, (height, span, diameter / 2, width / 2), record

    def seek(self, index, progress):
        s = self.sim
        s.slider.setValue(index * STEPS + progress)
        assert s.current() == s.view.index == index
        close(s.view.fraction, progress / STEPS, 1e-12)
        assert not s.timer.isActive()

    def pick_stock(self, index):
        view = self.sim.stock_view
        view.repaint()
        point = view._hits[index].boundingRect().center().toPoint()
        assert view.rect().contains(point)
        QTest.mouseClick(view, Qt.LeftButton, pos=point)
        assert self.sim.current() == index

    def phase(self, index, geometry, progress):
        s = self.sim
        self.seek(index, progress)
        fraction = progress / STEPS
        height, span, disk, rim = geometry
        depth, left, right, radius = expected_phase(fraction, height, span, disk, rim)
        section = s.section
        mode, limits = section._cut[-1]
        assert mode == "offset slot" and _section(*section._cut) == limits
        z, tip_a, tip_b, cut_a, cut_b = limits
        for actual, expected in ((z, depth), (cut_a, left - radius), (cut_b, right + radius)):
            close(actual, expected, 1e-9)
        if progress > 675:
            assert tip_a is tip_b is None
            assert "no unique cutter position" in section.accessibleDescription()
        else:
            close(tip_a, right - disk, 1e-9)
            close(tip_b, right + disk, 1e-9)
        assert s.stage.text() == f"Offset sweep · {2 * rim:g} mm slot · Ø{2 * disk:g} mm"
        assert s.stage.visible_text() == s.stage.text(), s.stage.visible_text()
        assert "normalized progress" in s.stage.toolTip()
        assert "Physical suitability is unassessed" in s.stage.toolTip()
        assert section.isVisible() and "Offset sweep" in section.accessibleDescription()
        expected = depth * slot_area(left, right, radius)
        close(s.stock.at(index, fraction) - s.stock.at(index, 0), expected, 1e-7)
        amount = s.amount.text()
        assert amount.startswith("Axial section") and "mm³ swept" in amount, amount
        assert s.profile.isVisible() and "Ø3.175 mm" in s.profile.text()
        assert "Row " in s.detail.text() and "Full nominal coverage" in s.detail.toolTip()
        image = section.grab().toImage()
        if progress in (500, 675, 838, 999):
            assert has_ink(image, "00654fff") == (progress <= 675)
            if s.stock_view.isVisible():
                assert has_ink(s.stock_view.grab().toImage(), "07564aff") == (progress <= 675)
        return image

    def check_command(self, *, expect_hidden=False):
        w, s = self.window, self.sim

        def inspect(dialog):
            assert dialog.query.hasFocus()
            entries = [button for _, button, _ in dialog.entries]
            assert all(button.isVisibleTo(w) and button.isEnabled() for button in entries)
            assert not s.edit_hole.isVisible() and s.edit_hole not in entries
            assert not s.issue.isVisible() and s.issue not in entries
            for search, button in (("enlarge hole", s.edit_hole),
                                   ("needs review", s.issue),
                                   ("compare libraries", s.delta),
                                   ("inspect cutters and holders", s.why)):
                dialog.query.setText(search)
                hits = [dialog.entries[dialog.results.item(i).data(Qt.UserRole)][1]
                        for i in range(dialog.results.count())]
                assert hits == ([button] if button in (s.why, s.delta) and not expect_hidden else []), search
            escape_dialog(dialog)

        modal_run(lambda: QTest.keyClick(w, Qt.Key_K, Qt.ControlModifier),
                  (CommandDialog, inspect))

    def browse(self, index, choice, *, command):
        w, s = self.window, self.sim

        def inspect(dialog):
            assert dialog.table.hasFocus() and dialog.study is s.study and dialog.body is s.source
            dialog.query.setText("no such pinned opening")
            assert dialog.table.rowCount() == 0 and not dialog.show_feature.isEnabled()
            dialog.query.setText(f"#{index + 1}")
            assert dialog.table.rowCount() == 1
            assert dialog.table.item(0, 0).data(Qt.UserRole) == index
            text = dialog.detail.toPlainText()
            for term in ("Offset sweep", "Full", choice.tool.guid, "0.0125 mm", "Holder available"):
                combined = dialog.caption.text() + " " + text + " " + " ".join(
                    dialog.table.item(0, column).text() for column in range(dialog.table.columnCount()))
                assert term in combined, term
            assert all(f"F{face + 1}" in dialog.caption.toolTip() for face in choice.hole.faces)
            assert dialog.show_feature.isEnabled()
            self.capture("rev-feature-browser", dialog)
            if command:
                QTest.keyClick(dialog.query, Qt.Key_Down)
                assert dialog.table.hasFocus()
                QTest.keyClick(dialog.table, Qt.Key_Return)
            else:
                click(dialog.show_feature)

        def find(dialog):
            assert dialog.query.hasFocus()
            QTest.keyClicks(dialog.query, "browse features and tools")
            assert dialog.results.count() == 1
            item = dialog.results.item(0)
            assert dialog.entries[item.data(Qt.UserRole)][1] is w.cam_button
            QTest.keyClick(dialog.query, Qt.Key_Return)

        if command:
            modal_run(lambda: QTest.keyClick(w, Qt.Key_K, Qt.ControlModifier),
                      (CommandDialog, find), (FeatureBrowser, inspect))
        else:
            modal_run(lambda: click(s.explore), (FeatureBrowser, inspect))
        assert s.view.hasFocus(), "Show feature did not focus the Openings view"
        assert s.scenes.currentWidget() is s.view and s.current() == index and s.view.fraction == 0

    def cutters(self, choice, original, name):
        s = self.sim
        before = self.snapshot()

        def inspect(dialog):
            assert dialog.selected is choice.tool and dialog._choice is choice
            assert "Offset sweep" in dialog.summary.text()
            assert f"{choice.slot_offset_mm:g} mm" in dialog.summary.text()
            assert choice.tool.guid in dialog.detail.toPlainText()
            holder = original.get("holder")
            if holder:
                assert holder["description"] in dialog.detail.toPlainText() and dialog.profile.isVisible()
                assert dialog.profile.segments == choice.tool.segments
            else:
                assert "No holder declared." in dialog.detail.toPlainText() and not dialog.profile.isVisible()
            self.capture(name, dialog)
            escape_dialog(dialog)

        modal_run(lambda: click(s.why), (CutterDialog, inspect))
        assert self.snapshot() == before

    def boundaries(self, width, height):
        w, s = self.window, self.sim
        before = self.snapshot()
        for edge in (1149, 1150):
            self.resize(edge, height)
            assert w.rail.width() == (52 if edge == 1149 else 72)
        for inner in (819, 820):
            for _ in range(3):
                w.resize(w.width() + inner - s.view_bar.width(), height)
                QTest.qWait(35)
                if s.view_bar.width() == inner:
                    break
            assert s.view_bar.width() == inner
            assert all(b.iconSize().width() == (16 if inner == 820 else 0) for b in s.buttons)
        self.resize(width, height)
        assert self.snapshot() == before

    def rev(self, width, height):
        w, s = self.window, self.sim
        self.load(2, LANGMUIR, 13)
        index = 3
        choice, geometry, original = self.expected_slot(2, LANGMUIR, index, 1, 3.2)
        assert choice.hole.faces == (0, 1, 2, 3)
        close(choice.slot_offset_mm, .0125)
        click(s.stock_view.cameras["Plan"])
        assert s.stock_view.cameras["Plan"].text() == "YZ"
        self.pick_stock(index)
        cube = s.stock_view.cube
        assert cube.isVisible() and cube.front[0] < -.999999
        assert cube.face_label(0) == "−X" and "Viewing from −X." in cube.accessibleDescription()
        assert not cube.signed  # Direction is a label. Stock has one entry-facing plan.
        camera = s.stock_view.camera_pose()
        self.check_command()
        images = {}
        for progress in (0, 350, 500, 675, 838, 999, 500):
            image = self.phase(index, geometry, progress)
            if progress in images:
                assert image == images[progress], "Reverse seek changed the section"
            else:
                images[progress] = image
                self.capture(f"rev-stock-{progress:04d}")
        assert images[675] != images[838]
        self.boundaries(width, height)
        assert s.stock_view.camera_pose() == camera

        click(w.inspector_button)
        assert not s.panel.isVisible() and s.stage.visible_text() == s.stage.text()
        self.check_command(expect_hidden=True)
        self.capture("rev-stock-inspector-closed")
        click(w.inspector_button)
        assert s.panel.isVisible() and s.current() == index
        self.cutters(choice, original, "rev-cutters")

        self.seek(index, 300)
        click(s.play)
        wait(lambda: s.view.fraction > .35)
        click(s.play)
        assert s.current() == index and s.view.fraction > .35
        self.seek(index, 600)
        click(s.play)
        wait(lambda: s.view.fraction > .675)
        click(s.play)
        assert s.current() == index and s.view.fraction > .675

        # Check the browser's focus return before assigning focus to the offscreen transport.
        self.browse(index, choice, command=width == 1440)
        s.slider.setFocus()
        assert s.slider.hasFocus()
        QTest.keyClick(s.slider, Qt.Key_End)
        assert s.slider.value() == s.slider.maximum()
        QTest.keyClick(s.slider, Qt.Key_Home)
        assert s.slider.value() == 0
        self.seek(index, 500)
        QTest.keyClick(s.slider, Qt.Key_Right)
        assert s.slider.value() == index * STEPS + 550
        QTest.keyClick(s.slider, Qt.Key_Left)
        assert s.slider.value() == index * STEPS + 500

        click(s.view.cameras["YZ"])
        assert s.view.cameras["YZ"].isChecked()
        assert s.view.study.choices[s.view.index].hole.faces == choice.hole.faces
        assert has_ink(self.capture("rev-openings-center"), "eafffaff")
        view = s.view
        pose = view.camera_pose()
        QTest.mousePress(view, Qt.LeftButton, pos=C.QPoint(200, 180))
        QTest.mouseMove(view, C.QPoint(242, 207))
        QTest.mouseRelease(view, Qt.LeftButton, pos=C.QPoint(242, 207))
        assert view.camera_pose() != pose and s.current() == index and view.fraction == .5
        click(view.cameras["YZ"])
        self.phase(index, geometry, 838)
        assert not has_ink(self.capture("rev-openings-expanding"), "eafffaff")

        click(s.buttons[2])
        click(s.machine.section)
        assert s.machine.section.isChecked()
        assert "Centered for scale only" in s.machine.accessibleDescription()
        self.capture("rev-machine-expanding")
        assert s.machine.slice.lines and s.machine.index == index
        assert {face for face, *_ in s.machine.slice.lines} & set(choice.hole.faces)
        assert s.machine.study.choices[s.machine.index] is choice
        self.phase(index, geometry, 500)
        self.capture("rev-machine-center")

        _, last_geometry, _ = self.expected_slot(2, LANGMUIR, 12, 1, 3.2)
        click(s.buttons[1])
        self.phase(12, last_geometry, 1000)
        self.capture("rev-last-slot-complete")
        self.phase(index, geometry, 500)
        click(s.buttons[0])
        assert s.stock_view.camera_pose() == camera and s.stock_view.index == index
        click(s.result)
        assert s.slider.value() == s.slider.maximum() and s.balance.isVisible()
        assert s.volume.text() == "0.0 mm³ excess at end" and s.balance.rows["Excess"].text() == "0.0"
        self.capture("rev-result")

        s.slider.setFocus()
        assert s.slider.hasFocus()
        QTest.keyClick(s.slider, Qt.Key_Escape)
        assert not s.active and w.brief.isVisible() and not w.dirty

        self.load(2, COPENHAGEN, 1)
        click(s.stock_view.cameras["Plan"])
        self.pick_stock(index)
        self.seek(index, 838)
        assert s.missing == tuple(range(1, 13))
        assert s.profile.text() == "Unresolved" and not s.section.isVisible()
        assert "0.8 mm" in s.detail.text() and not s.edit_hole.isVisible()
        self.capture("rev-unresolved")

    def short(self):
        w, s = self.window, self.sim
        self.load(1, COPENHAGEN, 21)
        index = 9
        straight, geometry, _ = self.expected_slot(1, COPENHAGEN, index, 1, 4.)
        click(s.stock_view.cameras["Plan"])
        self.pick_stock(index)
        self.seek(index, 500)
        assert straight.slot_offset_mm is None and s.section._cut[-1] == "slot"
        assert "Linear sweep" in s.stage.text()
        tip, left, right, a, b = _section(*s.section._cut)
        close(tip, geometry[0])
        close(right - left, 4.)
        close(b - a, 4. + geometry[1] * (.5 - .35) / .65)
        self.capture("short-straight")
        before = self.snapshot()

        def compare(accept):
            def inspect(dialog):
                assert dialog.selected_index() == index
                assert "Straight sweep" in dialog.details[0].text()
                text = dialog.details[1].text()
                assert "Offset sweep" in text and "0.4125 mm" in text and "No usable holder" in text
                self.capture("short-library-methods", dialog)
                if accept:
                    click(dialog.change)
                else:
                    escape_dialog(dialog)

            with patch.object(W.QFileDialog, "getOpenFileNames",
                              return_value=([str(self.exports[CARBIDE])], "")) as picker:
                modal_run(lambda: click(s.delta), (Comparison, inspect))
                picker.assert_called_once()

        with patch.object(W.QFileDialog, "getOpenFileNames", return_value=([], "")) as cancelled:
            click(s.delta)
            cancelled.assert_called_once()
        assert self.snapshot() == before
        compare(False)
        assert self.snapshot() == before
        compare(True)
        assert s.study.choices[index].hole == straight.hole and s.current() == index
        assert s.source is w.doc.primary and not w.dirty
        assert s.study.simulated == 20 and s.missing == (0,)
        choice, geometry, original = self.expected_slot(1, CARBIDE, index, 5, 4.)
        close(choice.slot_offset_mm, .4125)
        assert not choice.tool.segments
        click(s.buttons[0])
        click(s.stock_view.cameras["Plan"])
        view = s.stock_view
        view.repaint()
        anchor = view._hits[index].boundingRect().center()
        wheel = G.QWheelEvent(anchor, C.QPointF(view.mapToGlobal(anchor.toPoint())), C.QPoint(),
                              C.QPoint(0, 480), Qt.NoButton, Qt.NoModifier,
                              Qt.ScrollUpdate, False)
        W.QApplication.sendEvent(view, wheel)
        assert view._zoom > 1
        images = {}
        for progress in (500, 675, 838, 999):
            images[progress] = self.phase(index, geometry, progress)
            self.capture(f"short-offset-{progress:04d}")
        assert images[675] != images[838] and images[838] != images[999]
        self.cutters(choice, original, "short-offset-cutter")

        self.load(0, CARBIDE, 64)
        assert s.missing == tuple(range(5))
        click(s.result)
        assert s.volume.text() == "1,924.2 mm³ excess at end"

    def run(self):
        w = self.window
        try:
            w.show()
            w.activateWindow()
            for width, height in SIZES:
                self.resize(width, height)
                w.activateWindow()
                self.rev(width, height)
                self.short()
        finally:
            w.hide()
            w.recovery.release()
            self.app.processEvents()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("long_plate", "short_plate", "rev_plate", "library_folder", "fixture_folder"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--views", type=Path)
    args = parser.parse_args()
    plates = tuple(p.resolve(strict=True) for p in (args.long_plate, args.short_plate, args.rev_plate))
    exports = {name: (args.library_folder / name).resolve(strict=True)
               for name in (COPENHAGEN, CARBIDE, LANGMUIR)}
    exports[VERKSTADEN] = (args.fixture_folder / VERKSTADEN).resolve(strict=True)
    pins = dict(zip(plates, PLATE_PINS, strict=True))
    pins.update({path: FILES[name][0] for name, path in exports.items() if name != VERKSTADEN})
    pins[exports[VERKSTADEN]] = VERKSTADEN_PIN
    assert all(not path.is_relative_to(ROOT) for path in pins)
    originals = {path: checked_bytes(path, pin) for path, pin in pins.items()}
    if args.views:
        assert not args.views.resolve().is_relative_to(ROOT)
        args.views.mkdir(mode=0o700)
    reader = Path(os.environ["QCAM_READER_PYTHON"])
    try:
        geometry = {i: read_sections(reader, pins[plates[i]], originals[plates[i]]) for i in (1, 2)}
        with TemporaryDirectory() as private:
            OffsetSlotViewCheck(reader, Path(private), args.views, plates, exports, pins,
                                originals, geometry).run()
    finally:
        assert all(checked_bytes(path, pin) == originals[path] for path, pin in pins.items())
    for width, _ in SIZES:
        print(f"PASS offscreen CAM offset slot view {width}", flush=True)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions")
    main()

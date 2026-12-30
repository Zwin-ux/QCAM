"""Offscreen measurement transitions, pinned visibility and framed orbit on the public short plate."""
import argparse
from hashlib import sha256
from math import dist
import os
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
ROOT = Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT / "launch.py"))["verify"]()
sys.path.insert(0, str(ROOT))

from PySide6.QtTest import QTest
from qcam_native.qt_compat import Qt, QtCore as C, QtWidgets as W
from qcam_native.recovery import DraftShelf
from qcam_native.workspace import MainWindow
from tests.public_cutters import FILES
from tests.public_rim import click, endpoints
from tests.public_stock import PLATES
from tests.public_workbench import wait


def exercise(app, plate, tools, folder, width, height, views):
    a, b = (-21.5, 8., -5.5), (-21.5, 40., -5.5)
    shelf = DraftShelf(folder / "Drafts")
    w = MainWindow(reader_python=Path(os.environ["QCAM_READER_PYTHON"]), recovery=shelf.new())
    pair, box = w.tools.pair, W.QMessageBox

    def capture(name):
        if views:
            assert w.grab().save(str(views / f"{name}-{width}.png"))

    def pick(point):
        click(view, view._model_point(point).toPoint())

    def cancel_transition(button):
        doc = w.doc
        keys = pair.a.currentData(), pair.b.currentData()
        name = pair.name.text()
        points = tuple(map(tuple, view.preview["endpoints"]))
        with patch.object(W.QFileDialog, "getOpenFileName", return_value=(str(plate), "")), \
                patch.object(box, "question", return_value=box.Cancel) as question:
            click(button)
            question.assert_called_once()
        assert w.doc is doc and not w.job and w.mode == "setup" and w.brief_active
        assert w.nav["setup"].isChecked() and pair.active and pair.isVisible()
        assert (pair.a.currentData(), pair.b.currentData()) == keys and pair.name.text() == name
        assert tuple(map(tuple, view.preview["endpoints"])) == points

    def marker_crops():
        # Compare actual pixels at both projected centers, independent of the ink color or display DPI.
        image = view.grab().toImage()
        ratio = image.devicePixelRatio()
        result = []
        for point in (a, b):
            center = view._model_point(point)
            assert view._safe_area().contains(center)
            crop = C.QRect(0, 0, round(12 * ratio), round(12 * ratio))
            crop.moveCenter((center * ratio).toPoint())
            result.append(image.copy(crop))
        return result

    def check_pins(visible):
        toggle = w.tools.annotations
        assert toggle.isChecked()
        on = marker_crops()
        capture("pins-front" if visible else "pins-occluded")
        click(toggle)
        assert not toggle.isChecked()
        off = marker_crops()
        assert [x != y for x, y in zip(on, off)] == [visible, visible]
        click(toggle)
        click(w.tools.measure)
        targets = dict(view._targets())
        assert [key in targets for key in keys] == [visible, visible]
        click(pair.cancel)

    def rotate():
        assert app.focusWidget() is view
        QTest.keyClick(app.focusWidget(), Qt.Key_Right)

    try:
        w.resize(width, height)
        w.show()
        w.activateWindow()
        assert w.open_path(tools) and w.open_path(plate, preview=True)
        wait(lambda: not w.job)
        assert w.simulation.active and len(w.simulation.study.choices) == 21
        click(w.nav["setup"])
        assert w.size() == C.QSize(width, height)
        view, cube = w.viewport, w.viewport.cube
        # Create an owned recovery draft so this really tests Set aside.
        w.brief.quick_note.setFocus()
        QTest.keyClicks(w.brief.quick_note, "Plate check")
        assert w.local_copy and w.new_button.text() == "Set aside"
        click(cube, cube.faces[0].boundingRect().center().toPoint())
        assert view._view_name == "Right"
        click(w.tools.measure)
        pick(a)
        pick(b)
        endpoints(view.preview, a, b)
        keys = pair.a.currentData(), pair.b.currentData()
        assert all(keys) and not pair.name.text() and pair.pin.isEnabled()
        for button in (w.new_button, w.nav["catalog"], w.open_button):
            cancel_transition(button)

        click(pair.name)
        QTest.keyClicks(pair.name, "Outer centers")
        QTest.keyClick(pair.b, Qt.Key_Home)
        assert not pair.b.currentData() and pair.name.text() == "Outer centers"
        assert not pair.pin.isEnabled()
        cancel_transition(w.new_button)
        pick(b)
        endpoints(view.preview, a, b)
        click(pair.pin)
        pin, = w.doc.inspection.pins
        assert (pin.start, pin.end, pin.name) == (*keys, "Outer centers")
        check_pins(True)
        for _ in range(8):
            rotate()
        assert view._rotation == (120., 0.)
        check_pins(False)

        click(w.tools.reset)
        click(cube, cube.faces[0].boundingRect().center().toPoint())
        pick(b)
        assert dist(view.bore.center, b) < 1e-5 and abs(view.bore.diameter - 4) < 1e-5
        assert app.focusWidget() is view
        QTest.keyClick(app.focusWidget(), Qt.Key_F)
        assert view._zoom > 1
        for _ in range(6):
            rotate()
            # The bore spans X = -24 to -21.5. Its midpoint should stay centered through edge-on.
            middle = view._model_point((-22.75, 40., -5.5))
            offset = middle - C.QRectF(view.rect()).center()
            assert offset.manhattanLength() < .13 * min(view.width(), view.height()), offset
            assert view._safe_area().contains(view._model_point(b))
        assert view._rotation == (90., 0.) and view.bore.key == keys[1]
        capture("framed-rotation")
    finally:
        with patch.object(box, "question", return_value=box.Discard):
            w.close()
        app.processEvents()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plate", type=Path)
    parser.add_argument("libraries", type=Path)
    parser.add_argument("--views", type=Path)
    args = parser.parse_args()
    plate = args.plate.absolute()
    tools = args.libraries.absolute() / "Copenhagen.tools"
    assert "step:" + sha256(plate.read_bytes()).hexdigest() == PLATES[1][0]
    assert sha256(tools.read_bytes()).hexdigest() == FILES[tools.name][0]
    if args.views:
        assert not args.views.resolve().is_relative_to(ROOT)
        args.views.mkdir(mode=0o700, exist_ok=True)
    app = W.QApplication([])
    assert app.platformName() == "offscreen"
    for width, height in ((1024, 680), (1440, 900)):
        with TemporaryDirectory() as temp:
            exercise(app, plate, tools, Path(temp).resolve(), width, height, args.views)
    print("Verified canceled transitions, pin visibility and framed orbit at both widths.")


if __name__ == "__main__":
    main()

"""Protect the attached Prusa frame and its units during DXF replacement."""
import argparse
from hashlib import sha256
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
from qcam_native.qt_compat import Qt, QtWidgets as W
from qcam_native.workspace import MainWindow
from tests.public_drawing import PINS
from tests.public_stock import PLATES
from tests.public_variant import wait


def exercise(plate, frame, front, invalid, width, height, views):
    w = MainWindow(reader_python=Path(os.environ["QCAM_READER_PYTHON"]))
    w.resize(width, height)
    w.show()
    assert w.open_path(plate, preview=True)
    wait(lambda: not w.job)
    assert w.doc and w.doc.primary.key == PLATES[1][0]
    QTest.mouseClick(w.nav["review"], Qt.LeftButton)
    assert w.desk.reviewing_part and w.desk.same_primary(w.doc)
    dialog = w.desk.part_panel.review.reference
    box = W.QMessageBox
    with patch.object(box, "question", return_value=box.Cancel) as question:
        assert w.open_path(frame)
        wait(dialog.isVisible)
        assert not dialog.standalone and dialog.dirty
        view = dialog.view
        view.units.setCurrentIndex(1)
        assert view.select(124) and view.select(130)

        def retained():
            assert dialog.dirty and dialog.view is view
            assert dialog.data == frame.read_bytes()
            assert view.document.source_sha256 == PINS[frame.name]
            assert view.confirmed_units == dialog.units == "mm"
            assert (view.anchor, view.selected) == (124, 130)
            assert "350.000 mm" in view.spacing()

        assert not dialog.open_path(invalid)
        question.assert_not_called()
        retained()
        with patch.object(W.QFileDialog, "getOpenFileName", return_value=(str(front), "")):
            QTest.mouseClick(dialog.open_button, Qt.LeftButton)
        question.assert_called_once()
        assert question.call_args.args[3] == box.Discard | box.Cancel
        retained()
        if views:
            QTest.qWait(50)
            assert dialog.grab().save(str(views / f"dxf-retained-{width}.png"))
        dialog.reject()
        question.reset_mock()
        assert not w.open_path(front)
        question.assert_called_once()
        retained()
        if dialog.isVisible():
            dialog.reject()
        question.reset_mock()
        question.return_value = box.Discard
        assert w.open_path(front)
        question.assert_called_once()
        assert dialog.dirty and dialog.view is not view
        assert dialog.view.document.source_sha256 == PINS[front.name]
        assert dialog.data == front.read_bytes()
        assert dialog.units is dialog.view.confirmed_units is None
        assert dialog.view.anchor is dialog.view.selected is None
        dialog.reject()
        assert w.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plate", type=Path)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--views", type=Path)
    args = parser.parse_args()
    if args.views:
        assert not args.views.resolve().is_relative_to(ROOT)
        args.views.mkdir(mode=0o700, exist_ok=True)
    frame, front = args.folder / "MK3v8b.dxf", args.folder / "MK3-front-plate.dxf"
    assert "step:" + sha256(args.plate.read_bytes()).hexdigest() == PLATES[1][0]
    for path in (frame, front):
        assert sha256(path.read_bytes()).hexdigest() == PINS[path.name]
    app = W.QApplication([])
    with TemporaryDirectory() as temp:
        invalid = Path(temp) / "truncated.dxf"
        invalid.write_bytes(front.read_bytes()[:40])
        for width, height in ((1024, 680), (1440, 900)):
            exercise(args.plate, frame, front, invalid, width, height, args.views)
    print("Attached DXF replacement retained units and selection on rejection or cancel at both widths.")


if __name__ == "__main__":
    main()

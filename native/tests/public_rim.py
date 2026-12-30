"""Offscreen Design checks on the original goBILDA 48 × 48 mm plate."""
import argparse
from hashlib import sha256
import json
from math import dist, sqrt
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
from qcam_core import review_brief
from qcam_native.qt_compat import Qt, QtCore as C, QtWidgets as W
from qcam_native.workspace import MainWindow
from tests.public_cutters import FILES
from tests.public_stock import PLATES
from tests.public_workbench import wait


def click(widget, pos=None):
    assert widget.isVisible() and widget.isEnabled(), widget.accessibleName()
    point = pos if pos is not None else widget.rect().center()
    assert widget.visibleRegion().contains(point), (widget.accessibleName(), point)
    QTest.mouseClick(widget, Qt.LeftButton, pos=point)
    QTest.qWait(40)


def endpoints(row, a, b):
    first, second = row["endpoints"]
    assert dist(first, a) < 1e-5 and dist(second, b) < 1e-5, row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plate", type=Path)
    parser.add_argument("libraries", type=Path)
    parser.add_argument("--views", type=Path)
    args = parser.parse_args()
    plate, tools = args.plate.absolute(), args.libraries.absolute() / "Copenhagen.tools"
    assert "step:" + sha256(plate.read_bytes()).hexdigest() == PLATES[1][0]
    assert sha256(tools.read_bytes()).hexdigest() == FILES[tools.name][0]
    if args.views:
        assert not args.views.resolve().is_relative_to(ROOT)
        args.views.mkdir(mode=0o700)

    app = W.QApplication([])
    assert app.platformName() == "offscreen"
    w = MainWindow(reader_python=Path(os.environ["QCAM_READER_PYTHON"]))
    pair = w.tools.pair
    big = (-21.5, 24., -21.5)
    a, b = (-21.5, 8., -5.5), (-21.5, 40., -5.5)
    ra, rb = (-21.5, 10., -5.5), (-21.5, 38., -5.5)

    def capture(name):
        if args.views:
            assert w.grab().save(str(args.views / f"{name}-{w.width()}.png"))

    def pick(point):
        click(view, view._model_point(point).toPoint())

    def verify_label():
        from qcam_native import instruments
        with patch.object(instruments,"leader",wraps=instruments.leader) as leader:
            view.grab()
            assert leader.called and leader.call_args.args[2]=="Ø14 mm"
            pos=leader.call_args.args[1]
            assert view._safe_area().contains(pos)
            return pos

    def cancel():
        focus = app.focusWidget()
        assert focus is not None
        QTest.keyClick(focus, Qt.Key_Escape)
        assert not pair.active and not view.preview and not view.targets
        assert w.doc is selected and not w.review_document().inspection.pins
        assert w.sim_button.isVisible()

    try:
        w.resize(1024, 680)
        w.show()
        w.activateWindow()
        assert w.open_path(tools) and w.open_path(plate, preview=True)
        wait(lambda: not w.job)
        assert w.simulation.active and len(w.simulation.study.choices) == 21
        click(w.nav["setup"])
        view = w.viewport
        for width, height in ((1024, 680), (1440, 900)):
            w.resize(width, height)
            if not w.brief.isVisible():
                click(w.inspector_button)
            QTest.qWait(60)
            assert w.size() == C.QSize(width, height)
            w.brief.summary()
            click(w.brief.rows["group0"])
            assert w.brief.section.isVisible() and w.brief.items.hasFocus()
            assert abs(view.bore.diameter-14)<1e-5
            # In the fixed isometric view this ray hits the central cylindrical wall.
            pick((-21.5, 28., -25.5))
            assert app.focusWidget() is view
            selected, bore = w.doc, view.bore
            assert bore.key == selected.selection and bore.kind == "Through hole" and not bore.reason
            assert dist(bore.center, big) < 1e-5 and dist(bore.axis, (1, 0, 0)) < 1e-5
            assert abs(bore.diameter - 14) < 1e-5 and abs(bore.depth - 2.5) < 1e-5
            assert w.brief.section.isVisible() and not w.brief.section.visibleRegion().isEmpty()
            verify_label()
            capture("section")
            cube=view.cube
            assert cube.isVisible() and len(cube.faces)==3
            click(cube,cube.faces[0].boundingRect().center().toPoint())
            assert view._view_name=="Right" and view.hasFocus()
            radius=verify_label()-view._model_point(big)
            unit=view._model_point(a)-view._model_point(b)
            assert abs((radius.x()**2+radius.y()**2)/(unit.x()**2+unit.y()**2)-(7/32)**2)<.0002
            capture("face-on")
            pick(b)
            assert view.hasFocus() and dist(view.bore.center,b)<1e-5
            assert abs(view.bore.diameter-4)<1e-5 and w.brief.section.hole is view.bore
            before=w.review_document().inspection.zoom
            QTest.keyClick(app.focusWidget(),Qt.Key_F)
            assert view._zoom>before and w.review_document().inspection.zoom==before
            for _ in range(2):
                click(w.inspector_button)
                assert view._safe_area().contains(view._model_point(b))
            click(w.edit_setup)
            click(w.brief_button)
            assert view._safe_area().contains(view._model_point(b)) and view._zoom==before
            click(cube,cube.faces[0].boundingRect().center().toPoint())
            pick(big)
            selected=w.doc
            assert view._view_name=="Right" and dist(view.bore.center,big)<1e-5
            QTest.keyClick(app.focusWidget(),Qt.Key_Left)
            assert view._view_name=="Custom" and w.doc is selected
            click(cube,cube.faces[0].boundingRect().center().toPoint())
            assert view._view_name=="Right"
            for _ in range(8):
                QTest.keyClick(app.focusWidget(),Qt.Key_Right)
            assert cube.front[0]<0 and len(cube.faces)>1
            click(cube,cube.faces[0].boundingRect().center().toPoint())
            assert view._view_name=="Left"
            verify_label()
            click(cube,cube.faces[0].boundingRect().center().toPoint())
            assert view._view_name=="Isometric" and w.doc is selected
            verify_label()
            click(w.brief.centers)
            assert pair.active and pair.a.currentData() == selected.selection
            pick(a)
            assert "22.627 mm" in pair.reading.text() and "13.627 mm" in pair.reading.text()
            click(pair.rim)
            assert "Center offsets" in pair.reading.text()
            assert app.focusWidget() is pair.rim
            QTest.keyClick(app.focusWidget(),Qt.Key_Space)
            assert not pair.rim.isChecked() and app.focusWidget() is pair.rim
            QTest.keyClick(app.focusWidget(),Qt.Key_Space)
            assert pair.rim.isChecked() and app.focusWidget() is pair.rim
            k = 1 / sqrt(2)
            endpoints(view.preview, (-21.5, 24-7*k, -21.5+7*k), (-21.5, 8+2*k, -5.5-2*k))
            capture("unequal-rims")
            cancel()

            w.tools.section.setCurrentIndex(w.tools.section.findData("X"))
            click(w.tools.measure)
            view.grab()
            assert not list(view._targets())
            pair.pick(w.doc.selection)
            assert pair.a.currentData() is None
            pair.a.setCurrentIndex(pair.a.findData(w.doc.selection))
            assert "outside section" in w.tools.visibility.text()
            click(pair.cancel)
            assert "Center outside" not in w.tools.visibility.text()
            click(w.tools.reset)
            selected=w.doc

            click(w.inspector_button)
            assert not w.brief.isVisible()
            click(w.tools.measure)
            pick(a)
            pick(b)
            endpoints(view.preview, a, b)
            assert "32.000 mm" in pair.reading.text() and "28.000 mm" in pair.reading.text()
            assert not pair.rim.isChecked()
            click(pair.rim)
            assert "Rim gap" in view.preview["caption"]
            endpoints(view.preview, ra, rb)
            click(pair.rim)
            endpoints(view.preview, a, b)
            click(pair.rim)
            click(pair.swap)
            endpoints(view.preview, rb, ra)
            capture("swapped-rims")
            pair.name.setText("Clear web")
            keys=pair.a.currentData(),pair.b.currentData()
            for modifier,center in ((Qt.ShiftModifier,b),(Qt.NoModifier,a)):
                view.grab()
                origin=view._model_point(center).toPoint()
                assert any((p-origin).manhattanLength()<=2 for _,p in view._targets())
                finish=origin+C.QPoint(18,7)
                pan,angles=view._pan,view._rotation
                QTest.mousePress(view,Qt.LeftButton,modifier,origin)
                QTest.mouseMove(view,finish)
                QTest.mouseRelease(view,Qt.LeftButton,modifier,finish)
                QTest.qWait(40)
                assert keys==(pair.a.currentData(),pair.b.currentData()), "Drag replaced a center"
                assert pair.name.text()=="Clear web" and pair.name.isVisible() and pair.rim.isChecked()
                endpoints(view.preview, rb, ra)
                if modifier==Qt.ShiftModifier:
                    assert view._pan==pan+C.QPointF(18,7) and angles==view._rotation
                else:
                    assert view._pan==pan and angles!=view._rotation
            QTest.keyClick(view,Qt.Key_1)
            QTest.keyClick(view,Qt.Key_Home)
            QTest.qWait(60)
            QTest.keyClick(pair.plane, Qt.Key_Down)
            assert pair.plane.currentData() == "XY" and "projected" in pair.reading.text()
            assert not (pair.rim.isVisible() and pair.rim.isEnabled())
            assert "Rim gap" not in pair.reading.text() + (view.preview.get("caption") or "")
            endpoints(view.preview, b, a)
            cancel()

        click(w.tools.measure)
        pick(a)
        pick(b)
        click(pair.rim)
        endpoints(view.preview, ra, rb)
        keys = pair.a.currentData(), pair.b.currentData()
        click(pair.pin)
        assert not pair.active and not view.preview
        endpoints(view.measurement, a, b)
        with TemporaryDirectory() as folder:
            path = Path(folder) / "Centers.qbrief"
            digest = sha256(review_brief.encode(w.doc, w.stock, w.pin)).hexdigest()
            assert w.save_to(path, new=True, preview=digest), w.alert.text()
            payload = json.loads(path.read_bytes())["payload"]
            pin, = payload["inspection"]["pins"]
            row, = payload["evidence"]["inspection"]["view"]["measurements"]
            assert (pin["start"], pin["end"]) == keys and "endpoints" not in pin
            assert pin["plane"] == "3D" and abs(row["value"] - 32) < 1e-5
            endpoints(row, a, b)
        assert "step:" + sha256(plate.read_bytes()).hexdigest() == PLATES[1][0]
        assert sha256(tools.read_bytes()).hexdigest() == FILES[tools.name][0]
        print("PASS offscreen bore section, center and rim witnesses, swap, projection, Escape and saved centers")
    finally:
        with patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Discard):
            w.close()
        app.processEvents()


if __name__ == "__main__":
    main()

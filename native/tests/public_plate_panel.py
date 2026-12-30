"""Design, revise, cancel, publish and reopen a verified public plate."""
import argparse
from hashlib import sha256
import os
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT / "launch.py"))["verify"]()
sys.path.insert(0,str(ROOT))

from PySide6.QtTest import QTest
from qcam_native.qt_compat import Qt, QtCore as C, QtWidgets as W
from qcam_native.workspace import MainWindow
from qcam_native.plate_panel import PlateDialog
from tests.public_workbench import modal, wait
from tests.public_stock import PLATES
from tests.public_cutters import FILES


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("plate", type=Path)
    parser.add_argument("libraries", type=Path)
    parser.add_argument("--views", type=Path)
    args = parser.parse_args()
    if args.views:
        assert not args.views.resolve().is_relative_to(ROOT)
        args.views.mkdir(mode=0o700,exist_ok=True)
    plate = args.plate.absolute()
    tools = args.libraries.absolute() / "Copenhagen.tools"
    assert "step:" + sha256(plate.read_bytes()).hexdigest() == PLATES[1][0]
    assert sha256(tools.read_bytes()).hexdigest() == FILES[tools.name][0]
    app = W.QApplication([])
    w = MainWindow(reader_python=Path(os.environ["QCAM_READER_PYTHON"]))
    sim = w.simulation
    w.resize(1024,680)
    w.show()
    w.activateWindow()
    QTest.qWait(40)
    assert w.open_path(tools) and w.open_path(plate, preview=True)
    wait(lambda:not w.job)
    assert sim.active and w.plate_button.isVisible()
    def capture(d,name):
        QTest.qWait(50)
        print(name,d.size(),d.canvas.size(),d.message.text(),flush=True)
        assert d.width()<=w.width() and d.height()<=w.height()
        if args.views:
            assert d.grab().save(str(args.views / f"{name}-{w.width()}.png"))

    def exercise(d):
        assert isinstance(d,PlateDialog)
        assert d.target=="+Y" and not d.apply_button.isEnabled()
        assert not d.dirty() and not d.save_project.isEnabled()
        view=d.canvas
        original=sim.source
        hist=d.history
        QTest.qWait(35)
        assert d.amount.hasFocus()
        d.amount.setValue(.00002)
        assert "48.00002 mm" in d.numbers[0][1].text()
        d.cancel()
        for plane,side in (("XZ","+Z"),("XY","-Y")):
            QTest.mouseClick(view.cameras[plane],Qt.LeftButton)
            d.tree.setCurrentItem(d.items[side])
            view.repaint()
            assert d.target==side and not view._hits and not view._edges and view._handle is None
            edge=view._origin+view._vector(view._normal)*view._depth*.5
            QTest.mouseClick(view,Qt.LeftButton,pos=edge.toPoint())
            assert d.target==side and not d._pending()
            d.amount.setValue(.1)
            assert d._pending() and d.apply_button.isEnabled()
            d.cancel()
        QTest.mouseClick(view.cameras["Low"],Qt.LeftButton)
        for _ in range(8):
            QTest.keyClick(view, Qt.Key_Minus)
        view.repaint()
        bore=next(i for i,c in enumerate(sim.study.choices)
                  if abs(c.hole.center[1]-8)<1e-5 and abs(c.hole.center[2]+5.5)<1e-5)
        QTest.mouseClick(view,Qt.LeftButton,pos=view._hits[bore].boundingRect().center().toPoint())
        assert d.target==bore
        QTest.keyClick(view, Qt.Key_Home)
        view.repaint()
        for side in ("-Y","+Z","-Z","+Y"):
            a,b=view._edges[side]
            QTest.mouseClick(view,Qt.LeftButton,pos=((a+b)/2).toPoint())
            assert d.target==side, (side,d.target)
            QTest.qWait(25)
        QTest.mouseClick(d.inspect_toggle,Qt.LeftButton)
        assert not d.inspector.isVisible()
        view.repaint()
        start,tip,vec=view._handle
        QTest.mousePress(view,Qt.LeftButton,pos=tip.toPoint())
        QTest.mouseMove(view,(tip+vec*2).toPoint(),20)
        QTest.mouseRelease(view,Qt.LeftButton,pos=(tip+vec*2).toPoint())
        assert d._pending() and d.inspector.isVisible() and d.cancel_button.isVisible()
        with patch.object(W.QMessageBox,"question",return_value=W.QMessageBox.Cancel) as prompt:
            QTest.keyClick(d,Qt.Key_Escape)
            assert d.isVisible() and not d._pending() and not prompt.called
        view.repaint()
        start,tip,vec=view._handle
        QTest.mousePress(view,Qt.LeftButton,pos=tip.toPoint())
        QTest.mouseMove(view,(tip+vec*2).toPoint(),20)
        QTest.mouseRelease(view,Qt.LeftButton,pos=(tip+vec*2).toPoint())
        assert abs(d.amount.value()-2)<.25
        d.reverse.click()
        assert d.amount.value()<0
        d.amount.setValue(-6.)
        assert not d.apply_button.isEnabled() and not view.allowed and "opening" in d.message.text()
        capture(d,"plate-rejected")
        d.amount.setFocus()
        d.amount.selectAll()
        QTest.keyClicks(d.amount,"2")
        assert d.amount.value()==2
        capture(d,"move-face")
        assert d.apply_button.isEnabled() and not d.cam.isEnabled()
        QTest.mouseClick(d.apply_button,Qt.LeftButton)
        assert d.job and not d.save_step.isEnabled() and d.cancel_button.isVisible()
        QTest.mouseClick(d.cancel_button,Qt.LeftButton)
        wait(lambda:d.job is None)
        assert d.history is hist and "cancel" in d.message.text().lower() and d.apply_button.isEnabled()
        QTest.mouseClick(d.apply_button,Qt.LeftButton)
        wait(lambda:d.job is None)
        assert d.history.cursor==1, d.message.text()
        assert abs(d.history.current.body.mesh["size"][1]-50)<1e-5
        assert d.dirty() and d.save_step.isEnabled() and d.cam.isEnabled()
        one=d.history.current
        i=next(i for i,c in enumerate(d.state.study.choices) if abs(c.hole.diameter-14)<1e-5)
        QTest.qWait(30)
        slot=next(i for i,c in enumerate(d.state.study.choices) if c.slot)
        QTest.mouseClick(view,Qt.LeftButton,pos=view._hits[slot].boundingRect().center().toPoint())
        assert d.target==slot and d.amount.isEnabled() and not d.apply_button.isEnabled()
        rim = d.state.study.choices[slot].hole
        assert abs(d.amount.value() - (rim.diameter + rim.span)) < 1e-6
        assert not d._pending() and d.history.current is one
        QTest.mouseClick(view,Qt.LeftButton,pos=view._hits[i].boundingRect().center().toPoint())
        assert d.target==i
        d.amount.setValue(36.)
        assert not d.apply_button.isEnabled() and not view.allowed
        d.amount.setValue(15.)
        capture(d,"enlarge-bore")
        # Never lose a pending dimension through a shortcut, focus change or
        # selection signal, including programmatic changes to a disabled list.
        d.timeline.setCurrentRow(0)
        assert d.history.current is one and d.timeline.currentRow()==1
        assert d.amount.value()==15. and d.target==i and d.apply_button.isEnabled()
        assert not any(b.isEnabled() for b in (d.undo,d.redo,d.revise_button,d.timeline,d.tree))
        d.revise()
        d.seek(0)
        d.select(i)
        d.tree.setCurrentItem(d.items["+Y"])
        QTest.mouseClick(view,Qt.LeftButton,pos=view._hits[slot].boundingRect().center().toPoint())
        view.setFocus()
        QTest.keyClick(view,Qt.Key_Z,Qt.ControlModifier)
        QTest.qWait(160)
        assert d.history.current is one and view.study is one.study and not d.step
        assert d.target==i and d.amount.value()==15. and d.tree.currentItem() is d.items[i]
        assert d.cancel_button.isVisible() and d.cancel_button.text()=="Discard preview"
        QTest.mouseClick(d.cancel_button,Qt.LeftButton)
        assert abs(d.amount.value()-14)<1e-6 and d.undo.isEnabled() and d.tree.isEnabled()
        assert not d.apply_button.isEnabled() and not d.cancel_button.isVisible()
        d.amount.setValue(15.)
        QTest.mouseClick(d.apply_button,Qt.LeftButton)
        wait(lambda:d.job is None)
        assert d.history.cursor==2 and d.history.current.study is view.study, d.message.text()
        two=d.history.current
        assert sim.source is original and sim.study is d.study
        capture(d,"plate-history")
        def check_browser(browser):
            assert browser.study is two.study and browser._index()==d.target
            assert abs(browser.study.choices[d.target].hole.diameter-15)<1e-5
            assert browser.body is two.body and browser.body is not original
            assert browser.locate.isVisible() and browser.locate.isEnabled()
            def face(report):
                assert report.body is two.body and report.report["sha256"]==two.body.key[5:]
                assert report.selected in two.study.choices[d.target].hole.faces
                assert abs(report.body.mesh["faces"][report.selected]["radius"]-7.5)<1e-5
                report.reject()
            modal(browser.locate.click,face)
            browser.query.setText("#2")
            browser.show_feature.click()
        modal(d.cam.click,check_browser)
        assert d.target==1
        d.activateWindow()
        QTest.qWait(30)
        view.setFocus()
        QTest.keyClick(view,Qt.Key_Z,Qt.ControlModifier)
        QTest.qWait(160)  # QAbstractButton shortcuts use animateClick.
        assert d.history.current is one and view.study is one.study
        QTest.keyClick(view,Qt.Key_Z,Qt.ControlModifier|Qt.ShiftModifier)
        QTest.qWait(160)
        assert d.history.current is two and view.study is two.study
        QTest.keyClick(view,Qt.Key_I,Qt.ControlModifier|Qt.AltModifier)
        QTest.qWait(160)
        assert not d.inspector.isVisible()
        QTest.mouseClick(d.tree_toggle,Qt.LeftButton)
        assert not d.sidebar.isVisible()
        capture(d,"plate-focus")
        d.tree_toggle.click()
        d.inspect_toggle.click()
        d.timeline.setCurrentRow(1)
        d.amount.setValue(.000001)
        assert not d.redo.isEnabled() and not d.save_project.isEnabled()
        d.cancel_button.click()
        assert d.redo.isEnabled()
        d.revise_button.click()
        assert d.step==1 and view.study is d.history.original.study and not d.save_step.isEnabled()
        d.amount.setValue(3.)
        d.select(d.target)
        assert d.amount.value()==3.
        capture(d,"plate-revise")
        assert not d.tree.isEnabled() and not d.undo.isEnabled()
        d.apply_button.click()
        wait(lambda:d.job is None)
        assert not d.step and d.history.cursor==1 and d.redo.isEnabled()
        assert abs(d.state.body.mesh["size"][1]-51)<1e-5
        d.redo.click()
        revised=d.history.current
        assert abs(revised.body.mesh["size"][1]-51)<1e-5 and revised.body.key!=two.body.key
        assert any(abs(c.hole.diameter-15)<1e-5 for c in revised.study.choices)
        assert sim.source is original and sim.study is d.study
        d.select("-Y")
        with patch.object(W.QMessageBox,"question",return_value=W.QMessageBox.Cancel):
            QTest.keyClick(d,Qt.Key_Escape)
        assert d.isVisible()
        assert not d.publish(step.with_suffix(".wrong"),False)
        assert d.publish(step,False) and step.read_bytes()==revised.body.raw
        assert not d.publish(step,False) and step.read_bytes()==revised.body.raw and d.dirty()
        d.undo.click()
        assert d.history.cursor==1
        with patch.object(W.QFileDialog,"getSaveFileName",return_value=(str(project),"")):
            d.save_project.click()
        assert project.exists() and not d.dirty()
        raw=project.read_bytes()
        assert not d.publish(project,True) and project.read_bytes()==raw
        d.reject()
        assert not d.isVisible()

    with TemporaryDirectory() as temp:
        for width,height in ((1024,680),(1440,900)):
            w.resize(width,height)
            w.activateWindow()
            QTest.qWait(60)
            project=Path(temp)/f"edited{width}.qplate"
            step=project.with_suffix(".step")
            if width==1024:
                modal(lambda:QTest.keyClick(w,Qt.Key_7,Qt.ControlModifier),exercise)
            else:
                modal(w.plate_button.click,exercise)
            assert sim.source.raw==plate.read_bytes()
            assert w.open_path(project)
            wait(lambda:not w.job)
            d=app.activeModalWidget()
            assert isinstance(d,PlateDialog) and d.history.cursor==1 and d.redo.isEnabled()
            assert not d.dirty() and abs(d.history.current.body.mesh["size"][1]-51)<1e-5
            d.redo.click()
            assert d.dirty() and d.history.current.body.raw==step.read_bytes()
            d.undo.click()
            assert not d.dirty()
            d.reject()
            wait(lambda:app.activeModalWidget() is None)
            QTest.qWait(40)
    assert "step:" + sha256(plate.read_bytes()).hexdigest()==PLATES[1][0]
    assert sha256(tools.read_bytes()).hexdigest()==FILES[tools.name][0]
    w.close()
    print("Plate design checks passed.")

if __name__=="__main__":
    main()

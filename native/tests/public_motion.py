"""End-to-end Qt checks using unmodified public STEP, Fusion and spindle files."""
import argparse
from hashlib import sha256
import math
import os
from pathlib import Path
import runpy
import sys
from threading import Event
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT/"launch.py"))["verify"]()
sys.path.insert(0,str(ROOT))
from PySide6.QtTest import QTest
from qcam_core import motion
from qcam_native.workspace import MainWindow
from qcam_native.qt_compat import Qt, QtCore as C, QtWidgets as W
from tests.public_fixture_workflow import PART,JAW,original
from tests.public_floors import click,wait

LIB="e274c7d1fac0a85a24e32aea6fab750747299b5451f578f478c2f5133a6f8b4c"


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixtures",type=Path)
    parser.add_argument("libraries",type=Path)
    parser.add_argument("spindle",type=Path)
    parser.add_argument("--views",type=Path)
    parser.add_argument("--archive",type=Path)
    args=parser.parse_args()
    drawer=original(args.fixtures/"Voltavox.step",PART)
    jaw=original(args.fixtures/"straight-jaw.step",JAW)
    library=original(args.libraries/"Langmuir.json",LIB)
    spindle=original(args.spindle,motion.HTNC)
    if args.views:
        assert not args.views.resolve().is_relative_to(ROOT)
        args.views.mkdir(mode=0o700)
    app=W.QApplication([])
    reader=Path(os.environ["QCAM_READER_PYTHON"])
    w=MainWindow(reader_python=reader)
    s=w.simulation
    m=s.motion
    f=s.fixture
    w.resize(1024,680)
    w.show()
    w.activateWindow()

    def settled():
        wait(lambda:not w.job and not m.busy and not f.busy)
        assert m.active and m.data and m.view.isVisible(),m.detail.text()
        assert m.data["request_id"]==sha256(m.request).hexdigest()
        assert not w.dirty and not w.alert.isVisible(),w.alert.text()
        return m.data["results"]

    def capture(name):
        QTest.qWait(80)
        assert not w.dirty and not w.job
        image=w.grab()
        if args.views:
            assert image.save(str(args.views/(name+".png")))
        print("PASS",name,app.platformName(),w.width(),w.height(),flush=True)

    try:
        assert s.connect_file(library)
        assert w.open_path(drawer,preview=True)
        wait(lambda:not w.job)
        assert s.active and s.buttons[5].isHidden()
        assert f.load(jaw)
        wait(lambda:not w.job and not f.busy)
        click(s.buttons[5])
        r=settled()
        assert set(r)=={"holder-part","holder-fixture"} and "unassessed" in m.origin.text()
        assert m.load(spindle)
        r=settled()
        assert (w.width(),w.height())==(1024,680)
        assert m.selected=="holder-fixture" and m.view._shared
        assert r["holder-part"]["status"]=="overlap" and r["holder-part"]["fraction"]==.25
        assert r["holder-fixture"]["fraction"]==.5
        assert math.isclose(r["holder-fixture"]["volume"],1458.600836,abs_tol=1e-5)
        assert r["spindle-fixture"]["status"]=="separated" and r["spindle-part"]["lower_bound"]>0
        assert math.isclose(math.dist(m.data["start"],m.data["end"]),172)
        capture("holder")
        assert m.data["diameter"]==67. and "67" in m.diameter.text()
        old = m.data
        if args.archive:
            assert m.load(args.archive)
            wait(lambda:not w.job)
            dlg = m.dialog
            assert dlg and not dlg.apply.isEnabled(),w.alert.text()
            assert dlg.solids.count()>1 and dlg._checked()==[]
            QTest.keyClick(dlg,Qt.Key_Escape)
            wait(lambda:not m.dialog)
            assert m.data is old and m.spindle.digest==motion.HTNC
        click(m.edit_group)
        wait(lambda:not w.job)
        dlg = m.dialog
        assert dlg and dlg.solids.count()==5 and dlg.isVisible(),w.alert.text()
        assert dlg.selection()==([1,2,3],"+Y",[0.,0.,0.])
        assert dlg.rect().contains(dlg.axis.geometry()),dlg.axis.geometry()
        QTest.keyClick(dlg.solids,Qt.Key_Space)
        assert dlg.selection()[0]==[2,3]
        QTest.keyClick(dlg.solids,Qt.Key_Space)
        click(dlg.isolate)
        assert dlg.shown==(0,1,2) and dlg.view.isVisible()
        # Pick the body from the rendered pixels, leaving the other two checked.
        dlg.view.grab()
        point = next(C.QPoint(x,y) for y in range(45,dlg.view.height()-45,6)
                     for x in range(12,dlg.view.width()-12,6) if dlg.view.face_at(C.QPoint(x,y))==0)
        QTest.mouseClick(dlg.view,Qt.LeftButton,pos=point)
        assert dlg.selection()[0]==[2,3]
        QTest.keyClick(dlg.solids,Qt.Key_Space)
        assert dlg.selection()[0]==[1,2,3]
        dlg.datum[0].setText("nan")
        assert not dlg.apply.isEnabled()
        dlg.datum[0].setText("0")
        assert dlg.apply.isEnabled()
        if args.views:
            assert dlg.grab().save(str(args.views/"assembly.png"))
        QTest.keyClick(dlg,Qt.Key_Escape)
        wait(lambda:not m.dialog)
        assert m.data is old and not m.spindle.indices
        click(m.edit_group)
        wait(lambda:not w.job)
        dlg = m.dialog
        if args.views:
            QTest.qWait(100)
            assert dlg.grab().save(str(args.views/"selection.png"))
        click(dlg.apply)
        r=settled()
        assert m.spindle.indices==(1,2,3) and m.data["request_id"]!=old["request_id"]
        assert m.data["diameter"]==67. and r==old["results"]
        changed=m.spindle.bind([1,3],"+Y",[0.,0.,0.])
        assert motion.assess(m.request,s.source.raw,f.body.raw,changed,reader,Event())["error"]=="Spindle selection changed."
        print("PASS assembly grouping, cancel, apply and changed selection")
        if app.platformName()=="offscreen":
            # This plugin does not restore the active window on modal dismissal.
            w.activateWindow()
            wait(w.isActiveWindow)
        m.slider.setValue(0)
        click(m.play)
        wait(lambda:m.slider.value()>200)
        QTest.keyClick(m.slider,Qt.Key_Space)
        assert not m.timer.isActive() and not m.view._shared
        m.slider.setValue(4890)
        click(m.play)
        wait(lambda:not m.timer.isActive())
        assert m.view._shared and m.slider.value()==5000
        m.slider.setValue(5330)
        assert not m.view._shared
        click(m.jump)
        assert m.view._shared and m.slider.value()==5000
        for key in (Qt.Key_X,Qt.Key_X,Qt.Key_F,Qt.Key_Home):
            QTest.keyClick(m.view,key)
        click(m.rows["holder-part"])
        assert m.slider.value()==2500 and m.view._shared
        with TemporaryDirectory() as folder:
            path = Path(folder)/"Virtual.qmotion"
            with patch("qcam_native.picker.ROOT", Path(folder).resolve()):
                assert not m.publish_setup(path) and not path.exists()
            assert m.save_setup.isEnabled()
            with patch.object(W.QFileDialog, "getSaveFileName",return_value=(str(path.with_suffix("")),"")):
                click(m.save_setup)
            saved=path.read_bytes()
            before=m.data
            assert not m.publish_setup(path) and path.read_bytes()==saved
            assert not m.publish_setup(path.with_suffix(".step"))
            bad=path.with_name("Partial.qmotion")
            bad.write_bytes(saved[:-14])
            click(w.inspector_button)
            assert not s.panel.isVisible()
            assert not w.open_path(bad) and m.data is before and m.selected=="holder-part"
            assert w.alert.isVisible() and "refused" in w.alert.text()
            click(w.inspector_button)
            w.message()
            with patch.object(W.QFileDialog, "getOpenFileName",return_value=("","")):
                click(m.open_setup)
            assert m.data is before
            m.axis.setCurrentIndex(1)
            m.offsets[0].setValue(7.25)
            f.set_offset((0.,0.,65.))
            m.attach(changed)
            assert not m.save_setup.isEnabled() and not m.publish_setup(path.with_name("Busy.qmotion"))
            with patch.object(W.QFileDialog, "getOpenFileName",return_value=(str(path),"")):
                click(m.open_setup)
            assert m.data is None and not m.save_setup.isEnabled()
            r=settled()
            assert m.selected=="holder-part" and m.slider.value()==2500 and m.view._shared
            assert m.data is not before and m.data["request_id"]==before["request_id"]
            assert m.spindle.indices==(1,2,3) and f.offset==(0.,0.,0.)
            assert m.axis.currentIndex()==0 and m.offsets[0].value()==0
            assert r==before["results"] and m.save_setup.isEnabled() and saved==path.read_bytes()
            capture("restored")
            print("PASS reopened motion setup, selected witness, no overwrite and fresh assessment")
        click(m.rows["spindle-fixture"])
        assert m.view._closest and not m.view._shared
        click(w.inspector_button)
        assert not s.panel.isVisible() and m.transport.isVisible()
        capture("sample")
        click(w.inspector_button)
        previous=m.data
        raw=m.request
        cancel=Event()
        cancel.set()
        inputs=(raw,s.source.raw,f.body.raw,m.spindle,reader)
        assert motion.assess(*inputs,cancel)["error"]=="Canceled"
        assert "error" in motion.assess(raw,s.source.raw,s.source.raw,m.spindle,reader,Event())
        assert "error" in motion.assess(*inputs,Event(),timeout=0)
        assert not motion._validate(dict(r["holder-part"],volume=-1),1)
        assert not motion._validate(dict(r["spindle-part"],lower_bound=None),3)
        click(s.buttons[4])
        f.axes[2].setValue(65)
        assert m.data is None and not m.view.moving
        click(s.buttons[5])
        wait(lambda:m.job is not None)
        old=m.serial
        m.offsets[1].setValue(12)
        m._receive(old,previous)
        assert m.data is None and not m.view.moving
        r=settled()
        assert m.data["request_id"]!=previous["request_id"]
        assert r["holder-fixture"]["status"]=="separated"
        assert r["holder-part"]["status"]=="separated"
        assert r["spindle-fixture"]["status"]=="overlap"
        assert math.isclose(r["spindle-fixture"]["volume"],3387.452591,abs_tol=1e-5)
        assert m.selected=="spindle-fixture" and m.view._shared
        w.resize(1440,900)
        capture("spindle")
        QTest.keyClick(m.view,Qt.Key_F)
        capture("focus")
        m.axis.setCurrentIndex(1)
        m.offsets[1].setValue(-48)
        r=settled()
        assert m.data["start"][2]>m.data["end"][2]
        assert r["spindle-fixture"]["status"]=="overlap"
        capture("vertical")
        click(m.unload)
        r=settled()
        assert not m.spindle and len(r)==2 and "spindle" not in m.view.moving
        assert s.connect_file(args.libraries/"Copenhagen.tools")
        wait(lambda:not w.job and not f.busy and not m.busy)
        assert m.active and not m.data and not m.view.moving and not m.transport.isVisible()
        assert m.library.isVisible() and "holder" in m.detail.text().lower()
        capture("unknown")
        QTest.keyClick(m.view,Qt.Key_Escape)
        wait(lambda:not s.active)
        assert not w.dirty
        print("PASS translation, spindle-only interference, holder change and stale results",flush=True)
    finally:
        w.close()
        app.processEvents()


if __name__=="__main__":
    main()

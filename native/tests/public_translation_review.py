"""Replay a real public translation while changing view, acknowledgements and pair scope."""
import argparse
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
from math import isclose
import os
from pathlib import Path
import runpy
import sys

ROOT=Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT/"launch.py"))["verify"]()
sys.path.insert(0,str(ROOT))

from PySide6.QtTest import QTest
from qcam_core import motion
from qcam_native.navigation import enabled
from qcam_native.qt_compat import Qt, QtCore as C, QtWidgets as W
from qcam_native.translation_panel import TranslationDialog
from qcam_native.workspace import MainWindow
from tests.public_fixture_workflow import PART,JAW,original
from tests.public_motion import LIB
from tests.public_workbench import modal,wait


def fail(fn,*args):
    try:
        fn(*args)
    except ValueError:
        return
    raise AssertionError("Inconsistent evidence accepted")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixtures",type=Path)
    parser.add_argument("libraries",type=Path)
    parser.add_argument("spindle",type=Path)
    parser.add_argument("--views",type=Path)
    args=parser.parse_args()
    if args.views:
        assert not args.views.resolve().is_relative_to(ROOT)
        args.views.mkdir(mode=0o700,exist_ok=True)
    drawer=original(args.fixtures/"Voltavox.step",PART)
    jaw=original(args.fixtures/"straight-jaw.step",JAW)
    lib=original(args.libraries/"Langmuir.json",LIB)
    spindle=original(args.spindle,motion.HTNC)
    app=W.QApplication([])
    w=MainWindow(reader_python=Path(os.environ["QCAM_READER_PYTHON"]))
    s=w.simulation
    m=s.motion
    w.resize(1024,680)
    w.show()
    w.activateWindow()
    QTest.qWait(35)

    def capture(d,name):
        QTest.qWait(60)
        assert d.width()<=w.width() and d.height()<=w.height(),(d.size(),w.size())
        image=d.grab()
        if args.views:
            assert image.save(str(args.views/f"{name}-{w.width()}.png"))
        print(name,d.width(),d.height(),flush=True)

    def wait_for_motion():
        wait(lambda:not w.job and not m.busy and not s.fixture.busy)
        assert m.active and m.data and m.inspect_button.isVisible(),m.detail.text()
        assert m.data["request_id"]==sha256(m.request).hexdigest()
        assert any(b is m.inspect_button for _,b,_ in enabled(w))

    def exercise(d):
        assert isinstance(d,TranslationDialog) and d.pairs.hasFocus()
        assert d.pair=="holder-fixture" and d.report["revision"]==0
        request,review,report=d.request,d.review,d.report
        assert d.request==m.request and review.current(report,request)
        assert not report["registered"] and report["skipped_intervals"] is None
        assert report["evidence"]["fixture"]["sha256"]==JAW
        assert report["evidence"]["part"]["sha256"]==PART
        assert report["evidence"]["tool"]["library"]==LIB
        assert len(report["pairs"])==8 and len(report["findings"])==2
        assert report["counts"]==dict(checked=4 if m.spindle else 2,missing=4 if m.spindle else 6,
                                       excluded=0,unassessed=0)
        assert d.view.fraction==.5 and d.view._shared
        assert "1458" in d.measure.text().replace(",","")
        assert not d.layers["stock"].isEnabled() and not d.layers["machine"].isEnabled()
        assert not review.current(report,request[:-1])
        wrong=deepcopy(report)
        wrong["revision"]=False
        assert not review.current(wrong,request)
        fail(review.report,request[:-1])
        fail(review.edit,request,False,d.pair,"omit")
        fail(review.edit,request,0,"holder-stock","missing")
        fail(review.edit,request,0,d.pair,"   ")
        fail(review.edit,request,0,d.pair,"text\nother")
        inputs=list(d._inputs())
        inputs[1]=replace(inputs[1],raw=inputs[1].raw[:-10])
        fail(review.verify,*inputs)
        inputs=list(d._inputs())
        reply=dict(inputs[-1])
        reply["results"]=dict(reply["results"])
        modified=dict(reply["results"][d.pair])
        modified["volume"]+=.04
        reply["results"][d.pair]=modified
        inputs[-1]=reply
        fail(review.verify,*inputs)
        assert review.current(report,request)
        if not m.spindle:
            assert not d.layers["spindle"].isEnabled()
            d.go("spindle-part")
            assert "No spindle" in d.measure.text() and not d.jump.isVisible()
            capture(d,"setup-no-spindle")
            return
        assert report["evidence"]["spindle"]["solids"]==[1,2,3]
        assert report["evidence"]["spindle"]["sha256"]==motion.HTNC
        assert "spindle" in d.view.rendered and "witness" in d.view.rendered
        capture(d,"setup-review")
        assert d.view.anchor is not None
        assert isclose(report["pairs"][d.pair]["result"]["volume"],1458.600836,abs_tol=1e-5)
        d.layers["spindle"].click()
        d.layers["part"].click()
        d.view.setFocus()
        QTest.keyClick(d.view,Qt.Key_F)
        capture(d,"setup-focus")
        assert set(d.view.rendered)=={"fixture","holder","witness"}
        assert d.view.anchor is not None
        d.layers["witness"].click()
        QTest.qWait(25)
        assert not d.view.anchor and set(d.view.rendered)=={"fixture","holder"}
        assert report==d.report and "hidden" in d.view._motion_label()[0]
        assert d.view.accessibleDescription().endswith(d.view._motion_label()[0])
        d.all_layers.click()
        QTest.keyClick(d.view,Qt.Key_X)
        QTest.qWait(50)
        assert "witness" not in d.view.rendered and d.view.anchor is None
        QTest.keyClick(d.view,Qt.Key_X)
        QTest.qWait(45)
        assert "witness" in d.view.rendered
        d.axis.setCurrentIndex(1)
        capture(d,"setup-section")
        assert d.view.plane[0]==0 and not d.layers["trace"].isEnabled()
        assert "witness" in d.view.rendered and d.view._partial
        assert d.view.accessibleDescription().endswith(d.view._motion_label()[0]), (
            d.view.accessibleDescription(),d.view._motion_label()[0])
        d.level.setValue(d.view.scene[0]-1.)
        QTest.qWait(40)
        assert d.view.rendered==() and d.view.anchor is None
        assert d.view.accessibleDescription().endswith(d.view._motion_label()[0]), (
            d.view.accessibleDescription(),d.view._motion_label()[0])
        assert d.report==report
        d.next_section()
        assert d.view.plane is None and d.layers["trace"].isEnabled()
        d.slider.setValue(5100)
        QTest.qWait(50)
        assert d.view.fraction==.51 and not d.view._shared and not d.view.anchor
        assert "witness" not in d.view.rendered
        # The same pair has the closest measurement. No combo change to emit.
        QTest.mouseClick(d.previous,Qt.LeftButton)
        assert d.view.fraction==.5 and d.slider.value()==5000 and d.view._shared
        d.slider.setValue(4900)
        QTest.mouseClick(d.next,Qt.LeftButton)
        assert d.view.fraction==.5 and d.view._shared and d.pair=="holder-fixture"
        d.slider.setValue(5100)
        d.jump.setFocus()
        QTest.keyClick(d.jump,Qt.Key_Return)
        assert d.view.fraction==.5 and d.view._shared
        d.previous.click()
        assert d.view.fraction==.25 and d.pair=="holder-part"
        d.next.click()
        assert d.view.fraction==.5 and d.pair=="holder-fixture"
        d.view.fit()
        d.matrix_button.click()
        capture(d,"setup-pairs")
        d.matrix_rows["spindle-fixture"].click()
        assert d.view._closest and not d.view._shared and d.inspector.currentIndex()==0
        QTest.qWait(50)
        assert d.view.accessibleDescription().endswith(d.view._motion_label()[0])
        assert d.report["pairs"][d.pair]["result"]["lower_bound"]>0
        recorded=d.view.fraction
        tag=f"{recorded:.2%}".replace(".00%","%")
        assert tag in d.measure.text() and "this pose" not in d.measure.text()
        d.slider.setValue(100 if recorded>.5 else 9900)
        assert d.view.fraction!=recorded and d.focus_label.text()=="Illustrative pose"
        assert tag in d.measure.text() and "this pose" not in d.measure.text()
        d.go(d.pair)
        assert d.view.fraction==recorded and d.focus_label.text()=="At measurement"
        d.go("holder-fixture")
        d.exclude_button.click()
        assert d.editor.isVisible() and not d.apply_button.isEnabled()
        d.reason.setText(" Review")
        assert not d.apply_button.isEnabled()
        d.cancel.click()
        assert d.report==report
        d.exclude_button.click()
        QTest.keyClicks(d.reason,"Review spindle separately")
        assert d.apply_button.isEnabled()
        QTest.keyClick(d.reason,Qt.Key_Return)
        assert d.report["counts"]["excluded"]==1 and d.report["findings"]==["holder-part"]
        assert not d.view._shared and not d.view._closest and d.view.witness is None
        assert not d.report["pairs"][d.pair]["result"] and not review.current(report,request)
        assert d.pair=="holder-fixture" and not d.jump.isVisible() and "Review" in d.measure.text()
        capture(d,"setup-exclusion")
        d.exclude_button.click()
        assert d.report["revision"]==2 and not review.current(report,request)
        assert d.report["pairs"]==report["pairs"] and d.view._shared
        fail(review.edit,request,0,d.pair,"discard stale")
        d.evidence_button.click()
        capture(d,"setup-inputs")
        d.inspect_button.click()
        assert not d.inspector.isVisible() and d.view.isVisible()
        d.go("spindle-part")
        assert d.inspector.isVisible() and d.view.fraction==.25 and d.view._closest
        d.view.setFocus()
        QTest.keyClick(d.view,Qt.Key_Escape)
        assert not d.isVisible()

    assert s.connect_file(lib)
    assert w.open_path(drawer,preview=True)
    wait(lambda:not w.job)
    assert s.active and s.fixture.load(jaw)
    wait(lambda:not w.job and not s.fixture.busy)
    s.buttons[5].click()
    wait_for_motion()
    modal(m.inspect_button.click,exercise)
    assert m.load(spindle)
    wait_for_motion()
    data=deepcopy(m.data)
    for width,height in ((1024,680),(1440,900)):
        w.resize(width,height)
        QTest.qWait(40)
        if width>1100:
            w.inspector_button.click()
            assert not s.panel.isVisible()
        capture(w,"motion-setup")
        modal(lambda:QTest.mouseClick(m.inspect_button,Qt.LeftButton),exercise)
        assert m.data==data and not w.dirty and m.view._shared and m.selected=="holder-fixture"
        assert s.active and m.active and not app.activeModalWidget()
    s.show_scene(1)
    assert not m.data and not m.inspect_button.isVisible()
    assert not any(b is m.inspect_button for _,b,_ in enabled(w))
    w.close()
    for path,pin in ((drawer,PART),(jaw,JAW),(lib,LIB),(spindle,motion.HTNC)):
        original(path,pin)
    print("Translation review verified on original inputs.")


if __name__=="__main__":
    main()

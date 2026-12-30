"""Real STEP cutaway, changing library and section through the original triangle mesh."""
import argparse
import math
import os
from pathlib import Path
import runpy
import sys
from time import monotonic

ROOT = Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT/"launch.py"))["verify"]()
sys.path.insert(0, str(ROOT))
from PySide6.QtTest import QTest
from qcam_native.qt_compat import Qt, QtWidgets as W, QtCore as C
from qcam_native.workspace import MainWindow
from qcam_core.machine_reference import DRAWN, LISTED
from tests.public_recess_view import CASES


def wait(test):
    until = monotonic()+60
    while not test():
        if monotonic() > until:
            raise AssertionError("Window did not settle")
        QTest.qWait(25)


def click(button):
    assert button.isVisible() and button.isEnabled(), button.text()
    QTest.mouseClick(button,Qt.LeftButton)
    QTest.qWait(60)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", type=Path)
    parser.add_argument("libraries", type=Path)
    parser.add_argument("--views", type=Path)
    args = parser.parse_args()
    if args.views:
        assert not args.views.resolve().is_relative_to(ROOT)
        args.views.mkdir(mode=0o700)
    keys = {name:"step:"+sha for name,sha,*_ in CASES}
    app = W.QApplication([])
    w = MainWindow(reader_python=Path(os.environ["QCAM_READER_PYTHON"]))
    w.resize(1024,680)
    w.show()
    w.activateWindow()
    s = w.simulation
    m = s.machine

    def load(name):
        assert w.open_path((args.inputs/name).absolute(),preview=True)
        wait(lambda: not w.job)
        assert s.active and s.study.source_key==keys[name] and s.source is w.doc.primary
        assert s.recess.isVisible() and s.buttons[3].isChecked()
        assert not s.stock.available and s.buttons[0].isHidden() and s.result.isHidden()
        assert s.current()==0 and s.recess.study is m.study is s.view.study is s.study
        assert not w.dirty and not w.alert.isVisible(), w.alert.text()

    def grab(name):
        QTest.qWait(70)
        assert not w.alert.isVisible() and not w.dirty
        image=w.grab()
        assert not image.isNull()
        if args.views:
            assert image.save(str(args.views / (name+".png")))
        print("PASS",app.platformName(),name,w.width(),w.height(),flush=True)

    def detail():
        QTest.qWait(40)
        return m.grab(m.detail.toAlignedRect()).toImage()

    try:
        assert w.open_path((args.libraries/"Copenhagen.tools").absolute())
        load("MAGNETIC_PLATFORM.STEP")
        assert w.size()==C.QSize(1024,680)
        assert s.study.simulated==6 and len(s.missing)==3 and len(s.recess.indices)==6
        assert s.study.choices[0].slot and s.section.closed_floor
        assert math.isclose(s.study.choices[0].volume,351.1677783759,abs_tol=1e-5)
        s.slider.setValue(677)
        grab("slot-cutaway")
        QTest.keyClick(s.recess,Qt.Key_Right)
        assert s.current()==1 and s.recess.index==1
        s.slider.setValue(677)
        click(s.buttons[1])
        assert s.view.isVisible() and s.slider.value()==677
        grab("platform")
        click(s.buttons[2])
        assert m.isVisible() and m.index==0 and m.fraction==.677
        click(m.section)
        assert m.slice.floor==79 and m._show_coverage()
        original=detail()
        s.slider.setValue(105)
        assert detail()!=original and m.slice.floor==79
        s.slider.setValue(677)
        assert detail()==original
        m.projection.setCurrentIndex(1)
        grab("slot-section")
        assert m.table==DRAWN and m.table.width==368
        m.projection.setCurrentIndex(2)
        grab("slot-catalog")
        assert m.table==LISTED and m.table.width==356 and s.slider.value()==677
        click(w.inspector_button)
        assert not s.panel.isVisible()
        click(s.buttons[3])
        assert s.recess.fraction==.677
        click(w.inspector_button)
        click(s.issue)
        assert s.current()==6 and not s.recess.isVisible() and s.view.isVisible()
        assert s.study.choices[6].reason and not s.section.isVisible()
        click(s.buttons[3])
        assert s.current()==0 and s.recess.isVisible()
        load("MINI-fsenzor-box.STEP")
        first = s.study.choices[0]
        assert first.blind and first.hole.kind=="Pocket" and not first.tool
        assert math.isclose(first.volume,140.625) and "sharp" in s.detail.text()
        assert not s.section.isVisible()
        grab("rectangular")
        click(s.buttons[2])
        m.projection.setCurrentIndex(1)
        click(m.section)
        assert m.slice.floor==132 and not m._show_coverage()
        blocked=detail()
        s.slider.setValue(975)
        assert detail()==blocked
        grab("rectangular-section")
        load("COVERCHECK_BOTTOM.STEP")
        assert len(s.recess.indices)==1 and all(71 not in c.hole.faces for c in s.study.choices)
        s.jump(1)
        assert s.view.isVisible() and not s.recess.isVisible() and not s.section.closed_floor
        grab("stepped")
        h=900 if app.platformName()!="cocoa" else min(900,w.screen().availableGeometry().height()-40)
        w.resize(1440,h)
        load("Ko-Base.STEP")
        assert len(s.recess.indices)==s.study.simulated==4
        click(s.buttons[2])
        m.projection.setCurrentIndex(2)
        s.slider.setValue(220)
        grab("tilted-table")
        click(m.section)
        assert m.slice.floor==65
        grab("tilted-floor")
        load("Ko-Case.STEP")
        assert not s.study.simulated and s.play.isHidden()
        old=s.study
        assert s.connect_file((args.libraries/"Carbide3D.json").absolute())
        assert old is not s.study and old.source_key==s.study.source_key
        assert old.library.sha256!=s.study.library.sha256 and s.study.simulated==10
        assert s.recess.isVisible() and s.play.isVisible()
        click(s.play)
        wait(lambda: s.slider.value()>100)
        click(s.play)
        assert not s.timer.isActive()
        grab("library-change")
        print("PASS automatic floors, section, rejected open step, replay and library reset", flush=True)
    finally:
        w.hide()


if __name__=="__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions")
    main()

"""Offscreen public workholding study. The path editor remains an independent session."""
import argparse
from collections import Counter
from hashlib import sha256
import os
from pathlib import Path
import runpy
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT / "launch.py"))["verify"]()
sys.path.insert(0,str(ROOT))
from PySide6.QtTest import QTest
from qcam_core import mill_fixture
from qcam_native.qt_compat import Qt,QtCore as C,QtWidgets as W
from qcam_native.review_window import ReviewWindow
from qcam_native.workspace import MainWindow


def wait(panel):
    deadline = time.monotonic()+70
    while panel.job and time.monotonic()<deadline:
        QTest.qWait(35)
    assert panel.job is None and panel.state, panel.status.text()
    QTest.qWait(60)


def click_body(view, number):
    image = view.grab()
    assert not image.isNull()
    pixels,w,h = view._hit
    # Choose an interior point independently of monitor pixel density.
    for i in range(3*w,len(pixels)-3*w,w):
        x = pixels.find(bytes([number])*7,i,i+w)
        if x<0 or pixels[x+3+3*w]!=number or pixels[x+3-3*w]!=number:
            continue
        point = C.QPoint(round(view.area.x()+(x%w+3)*view.area.width()/w),
                         round(view.area.y()+i*view.area.height()/(w*h)))
        QTest.mouseClick(view,Qt.LeftButton,pos=point)
        QTest.qWait(35)
        return
    raise AssertionError("No visible interior pixel for the selected solid.")


def exercise(win,base,width,height,views):
    win.resize(width,height)
    win.show()
    dialog=ReviewWindow(win)
    dialog.setModal(True)
    dialog.show()
    QTest.qWait(70)
    mill=dialog.mill
    panel=mill.holding
    view=panel.view

    def fixture_commands(*expected):
        found = {button for _,button,area in dialog.actions_here() if area=="Fixture camera"}
        assert found == set(expected), [button.text() for button in found]

    def capture(name):
        QTest.qWait(55)
        print(name,dialog.width(),dialog.height(),view.width(),view.height(),flush=True)
        assert dialog.width()<=width and dialog.height()<=height
        assert panel.apply.mapTo(dialog,panel.apply.rect().bottomRight()).x()<dialog.width()
        assert mill.title.text()=="Independent study"
        assert "Static" in panel.status.text() and "unregistered" in panel.status.text()
        assert panel.summary.fontMetrics().horizontalAdvance(panel.summary.text())<=panel.summary.width()
        if views:
            assert dialog.grab().save(str(views/f"fixture-{name}-{width}.png"))

    try:
        program=next((base/"linuxcnc/tests/interp/g81/g19/g98").glob("*.ngc"))
        assert mill.editor.open_path(program)
        revision=mill.editor.session.working
        mill.fixture_button.click()
        assert panel.job
        token=panel.job
        panel.cancel_button.click()
        assert panel.job is None and token.is_set() and panel.state is None
        fixture_commands()
        with tempfile.TemporaryDirectory() as directory:
            original=base/"Carvera-vise.step"
            damaged=Path(directory)/original.name
            damaged.write_bytes(original.read_bytes()[:-1])
            panel.open_path(damaged)
            assert not panel.job and "missing or changed" in panel.status.text()
            linked=Path(directory)/"alias.step"
            linked.symlink_to(original)
            panel.open_path(linked)
            assert not panel.job
        panel.open_path(original)
        wait(panel)
        baseline=panel.baseline
        assert panel.state is baseline and panel.pairs.count()==136 and panel.parts.count()==15
        assert Counter(row.kind for row in baseline.pairs)==dict(separated=114,uncertain=20,overlap=2)
        assert panel.measure.text().endswith("mm³ shared") and view._shared
        panel._receive(token,None,"obsolete")
        assert panel.state is baseline and panel.status.text()!="obsolete"
        fixture_commands(view._fit,view._xray,view._focus)
        capture("source")
        view.setFocus()
        before=view._yaw
        QTest.keyClick(view,Qt.Key_Right)
        assert before!=view._yaw
        QTest.keyClick(view,Qt.Key_F)
        assert view._pivot and view._xray.isChecked()
        capture("common")
        QTest.keyClick(view,Qt.Key_Home)
        QTest.keyClick(view,Qt.Key_X)
        assert not view._xray.isChecked()
        click_body(view,2)
        assert panel.leaf==1 and panel.parts.currentRow()==1
        panel.limit.click()
        assert panel.pairs.count()==16
        pair=next(i for i in range(panel.pairs.count()) if panel.pairs.item(i).text().startswith("2 × 4 "))
        panel.pairs.setCurrentRow(pair)
        assert view.result.kind=="uncertain" and view.result.numbers==(2,4)
        panel.declare.click()
        assert panel.state.contacts==((2,4),) and panel.declare.isChecked()
        panel.role.setCurrentIndex(panel.role.findData("excluded_region"))
        panel.role.activated.emit(panel.role.currentIndex())
        assert not panel.state.contacts and not panel.declare.isEnabled()
        panel.undo.click()
        assert panel.state.contacts==((2,4),)
        panel.offsets[0].setValue(1)
        panel.limit.click()
        assert panel.apply.isEnabled() and panel.offsets[0].value()==1
        panel.parts.setCurrentRow(7)
        assert "pending" in panel.status.text().lower()
        panel.parts.setCurrentRow(1)
        assert panel.apply.isEnabled() and panel.offsets[0].value()==1
        panel.limit.click()
        panel.pairs.setCurrentRow(pair)
        assert panel.apply.isEnabled() and panel.offsets[0].value()==1
        panel.apply.click()
        wait(panel)
        assert not panel.state.contacts and view.result.kind=="separated"
        assert abs(view.result.gap-1)<1e-7 and view._closest
        assert sum(a==b for a,b in zip(baseline.pairs,panel.state.pairs))>=120
        panel.isolate.click()
        capture("gap")
        panel.offsets[0].setValue(-1)
        panel.apply.click()
        wait(panel)
        assert view.result.numbers==(2,4) and view.result.kind=="overlap" and view._shared
        assert abs(view.result.shared-1224.96682223)<1e-5
        view._xray.click()
        capture("changed")
        panel.filter.setCurrentIndex(panel.filter.findData("changed"))
        assert 0<panel.pairs.count()<=16
        panel.filter.setCurrentIndex(panel.filter.findData("expected"))
        assert not panel.pairs.count() and not panel.declare.isEnabled() and not view._shared
        fixture_commands(view._fit,view._xray)
        panel.filter.setCurrentIndex(0)
        panel.limit.click()
        panel.isolate.click()
        panel.reset.click()
        assert panel.state is baseline and not panel.reset.isEnabled()
        panel.parts.setCurrentRow(7)
        assert view.active==(8,9)
        panel.offsets[2].setValue(.1)
        panel.apply.click()
        assert panel.job
        pending=panel.job
        fixture_commands()
        panel.cancel_button.click()
        assert pending.is_set() and panel.state is baseline
        mill.program.click()
        assert mill.editor.session.working is revision and mill.editor.isVisible()
        fixture_commands()
        QTest.keyClick(mill.editor,Qt.Key_4,Qt.ControlModifier)
        QTest.qWait(35)
        assert panel.isVisible() and panel.state is baseline
        assert sha256(original.read_bytes()).hexdigest()==mill_fixture._SOURCE_ID
        panel.apply.click()
        assert panel.job
        pending=panel.job
        dialog.reject()
        assert pending.is_set() and not dialog.isVisible()
        print("PASS",width,"fixture, 17 solids · 136 measurements · two translated poses · cancellation and undo")
    finally:
        panel.cancel()
        dialog.hide()
        dialog.deleteLater()
        QTest.qWait(60)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("inputs",type=Path)
    parser.add_argument("--views",type=Path)
    args=parser.parse_args()
    base=args.inputs.resolve()
    if args.views:
        assert not args.views.resolve().is_relative_to(ROOT) and not args.views.resolve().is_relative_to(base)
        args.views.mkdir(mode=0o700,parents=True,exist_ok=True)
    app=W.QApplication([])
    win=MainWindow(reader_python=Path(os.environ["QCAM_READER_PYTHON"]))
    win.mill_library=base
    for width,height in ((1024,680),(1440,900)):
        exercise(win,base,width,height,args.views)
    win.hide()
    app.processEvents()


if __name__=="__main__":
    main()

"""Published pass UI, with original records and isolated local save targets."""
import argparse
import os
from pathlib import Path
import runpy
import sys
import tempfile
import time
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT/"launch.py"))["verify"]()
sys.path.insert(0,str(ROOT))

from PySide6.QtTest import QTest
from qcam_core import mill_project
from qcam_native.qt_compat import Qt, QtCore as C, QtWidgets as W
from qcam_native.mill_examples import CASES
from qcam_native.review_window import ReviewWindow
from qcam_native.workspace import MainWindow


def wait(m):
    until=time.monotonic()+18
    while m.job and time.monotonic()<until:
        QTest.qWait(15)
    QTest.qWait(55)
    assert m.job is None and m.study and m._current(m.study),m.editor.status.text()


def exercise(win,width,height,base,folder,views):
    def dialog():
        window=ReviewWindow(win)
        window.setModal(True)
        window.show()
        QTest.qWait(35)
        return window

    def shot(tag):
        QTest.qWait(55)
        print(tag,window.width(),window.height(),flush=True)
        if views:
            assert window.grab().save(str(views/f"passes-{tag}-{width}.png"))
        assert window.width()<=width and window.height()<=height
        assert window.isVisible()

    def click(button):
        assert button.isVisible() and button.isEnabled() and not button.visibleRegion().isEmpty()
        QTest.mouseClick(button,Qt.LeftButton)
        QTest.qWait(15)

    def row(i):
        cells=q.lines
        item=q.rows[i]
        cells.scrollToItem(item)
        QTest.qWait(12)
        pos=cells.visualItemRect(item).center()
        assert cells.itemAt(pos)==item
        QTest.mouseClick(cells.viewport(),Qt.LeftButton,pos=pos)
        assert p.index==q.index==i and cells.currentItem()==item

    def command(button):
        return any(b==button for _,b,_ in window.actions_here())

    win.resize(width,height)
    win.show()
    case=next(c for c in CASES if c.title=="Compensated paths")
    source=base/case.path
    raw=source.read_bytes()
    published=source.with_name("expected").read_bytes()
    target=folder/f"pass-{width}.millreview"
    window=dialog()
    try:
        m=window.mill
        q,p=m.passes,m.player
        v=q.view
        assert not command(p.compare_passes) and not command(q.open)
        assert m.examples.open(case,passes=True)
        wait(m)
        assert q.isVisible() and q.study is p.study is m.study
        assert m.study.working.review.blocker.line==1 and not m.study.alignment.rows
        assert q.index==p.index==2 and len(q.groups)==25 and len(q.rows)==25
        assert len(q.plan.segments)==624 and q.plan.endpoint_count==624
        assert all(seg.points[-1]==p.events[seg.index].end_mm for seg in q.plan.segments)
        assert sum(len(s.points)-1 for s in q.plan.segments if s.kind=="arc")==37891
        assert v.pitch==90 and not v.cube.isVisible()
        assert "42 arc centers" in q.summary.text() and "0.000049" in q.summary.text()
        assert "ROW 12" in q.row.text() and "Body line 8" in q.note.text()
        assert "-99.5626" in q.point.text() and "-102.0972" in q.point.text()
        assert not command(q.prev) and command(q.next) and not command(p.compare_passes)
        shot("baseline")
        for control in [q.open,q.lines,q.prev,q.next,q.number,q.fit,*q.layers]:
            assert control.visibleRegion().contains(control.rect().center()),control
        assert v.rulers and v.width()>=420 and v.height()>=305
        assert q.summary.fontMetrics().horizontalAdvance(q.summary.text())<=q.summary.width()
        segments={s.index:s for s in v.plot.segments}
        assert set(segments)==set(q.rows)-{0,7,16}
        pts=segments[2].points
        original=next(s for s in m.study.reference_plot.segments if s.index==2)
        assert len(original.points)==15 and len(pts)==278 and v.plot.tolerance_mm==.00005
        assert (pts[0],pts[-1])==(original.points[0],original.points[-1])
        midpoint=tuple((a+b)/2 for a,b in zip(pts[138],pts[139]))
        assert abs(midpoint[0]+97.9000617)<.00005 and abs(midpoint[1]+101.64827585)<.00005
        assert "-301.69°" in q.name.text()
        QTest.keyClick(v,Qt.Key_F)
        shot("focus")
        assert v.zoom>1 and all(v.area.contains(v._map(pt)) for pt in pts)
        QTest.keyClick(v,Qt.Key_Home)
        QTest.keyClick(v,Qt.Key_Left)
        assert p.index==q.index==1
        QTest.keyClick(v,Qt.Key_Right)
        assert p.index==q.index==2
        row(0)
        assert v.entry==(-100.,-100.,0.) and "Entry point" in q.name.text()
        click(q.focus_motion)
        assert v.zoom>1 and (v._map(v.entry)-v.area.center()).manhattanLength()<.001
        click(q.fit)
        row(6)
        assert "Exit feed" in q.name.text() and v._selection_pen("feed").dashPattern()
        # The three passes share an exact approach endpoint. Only the first feeds
        # can be picked here. The preceding traverse must never be a hit.
        point=v._map((-100.,-100.,0.))
        v._zoom(3,point)
        QTest.qWait(45)
        camera=(v.scale,v.pan,v.mid)
        for i in (1,8,17,1):
            QTest.mouseClick(v,Qt.LeftButton,pos=point.toPoint())
            assert q.index==p.index==i,(i,q.index,v._last)
            if i!=1:
                assert q.result.text()=="Published record only"
                assert "No source motion assigned" in q.note.text()
        click(q.layers[1])
        assert camera==(v.scale,v.pan,v.mid) and 8 not in q.rows
        for i in (1,17):
            QTest.mouseClick(v,Qt.LeftButton,pos=point.toPoint())
            assert q.index==p.index==i
        click(q.layers[2])
        assert q.index in range(7) and len(q.rows)==7
        click(q.layers[0])
        assert q.layers[0].isChecked() and len(q.rows)==7
        click(q.layers[2])
        click(q.layers[1])
        click(q.fit)
        assert v.zoom==1 and v.pitch==90 and v.pan==C.QPointF()
        # Pan a known path under the left ruler. A click there must be inert.
        point=v._map((-100.,-100.,0.)).toPoint()
        to=C.QPoint(40,point.y())
        QTest.mousePress(v,Qt.LeftButton,pos=point)
        QTest.mouseMove(v,to)
        QTest.mouseRelease(v,Qt.LeftButton,pos=to)
        QTest.qWait(40)
        assert abs(v._map((-100.,-100.,0.)).x()-40)<1 and not v.area.contains(to)
        row(2)
        QTest.mouseClick(v,Qt.LeftButton,pos=to)
        assert q.index==2
        QTest.keyClick(v,Qt.Key_Home)
        assert v.zoom==1 and v.pan==C.QPointF()
        row(9)
        shot("right")
        assert "Marker rows 20 and 28" in q.note.text() and "CCW" in q.name.text()
        QTest.keyClick(v,Qt.Key_PageDown)
        assert q.number.value()==2 and "RIGHT" in q.row.text()
        QTest.keyClick(v,Qt.Key_PageUp)
        assert q.number.value()==1 and "RIGHT" in q.row.text()
        q.number.setFocus()
        for n in (2,3):
            QTest.keyClick(q.number,Qt.Key_Up)
            assert q.number.hasFocus() and q.number.value()==n
        seen=[]
        for n in range(1,26):
            q.number.setValue(n)
            assert q.group.number==n and q.index==p.index
            assert len(q.rows)==len(v.plot.segments)+3
            assert q.number.value()==n and q.next.isEnabled()==(n<25)
            seen.extend(q.rows)
        assert seen==list(range(624)) and not command(q.next)
        old=m.files.disclosure()
        row(623)
        assert "ROW 880" in q.row.text() and "Exit follows" in q.note.text()
        shot("left")
        assert not m.files.save_path(target,old.pin) and not target.exists()
        assert "changed" in q.summary.text()
        project=m.files.capture()
        assert (project.page,project.line,project.event)==("record",880,623)
        assert m.files.save_path(target,m.files.disclosure().pin)
        assert project==mill_project.load(target)
        receipt=folder/f"pass-{width}.json"
        assert m.files.save_path(receipt,m.files.disclosure(receipt=True).pin,receipt=True)
        assert m.files.verify_path(receipt)
        click(q.open)
        assert p.isVisible() and p.events[p.index].record==880 and m.files.capture()==project
        assert command(p.compare_passes) and not command(q.open)
        shot("record")
        click(p.compare_passes)
        assert q.index==623 and q.group.number==25 and q.isVisible()
        click(q.return_button)
        assert p.index==623 and p.isVisible()
        p.mode.setCurrentIndex(p.mode.findData("working"))
        assert not command(p.compare_passes) and not p.compare_passes.isVisible()
        m.show_passes()
        assert p.isVisible()
    finally:
        window.mill.cancel()
        window.hide()
        window.deleteLater()
    window=dialog()
    try:
        m=window.mill
        q,p=m.passes,m.player
        assert m.files.open_path(target)
        wait(m)
        assert p.isVisible() and p.ref_mode and m.files.capture()==project
        assert m.files.verify_path(receipt)
        click(p.compare_passes)
        assert q.index==623 and q.group.number==25
        row(622)
        assert m.files.capture().line==878
        assert m.examples.open(next(c for c in CASES if c.title=="Door latch cam"))
        wait(m)
        assert q.study is None and not q.rows and not command(p.compare_passes)
        # Change workspace before an assessment-for-save completes. No dialog
        # may open on top of an unrelated workspace.
        m.show_editor()
        m.profile.setCurrentIndex((m.profile.currentIndex()+1)%m.profile.count())
        assert not m.study
        m.files.save_dialog()
        assert m.job and m.job is m.files.after_run
        window.park("review")
        with patch.object(m.files,"save_dialog") as ask:
            wait(m)
            assert not ask.called and m.files.after_run is None
        window.show()
        QTest.qWait(55)
        assert "Save again" in p.context.text()
        changed=folder/"test.ngc"
        changed.write_bytes(raw)
        changed.with_name("expected").write_bytes(published[:-1])
        m.show_editor()
        assert m.editor.open_path(changed)
        m.request(page="record")
        wait(m)
        assert not m.study.reference and not command(p.compare_passes)
        assert m.examples.open(case)
        wait(m)
        assert p.isVisible() and command(p.compare_passes)
        click(p.compare_passes)
        assert q.isVisible()
        m.show_editor()
        editor=m.editor
        editor._choose_line(1)
        editor.editor.setText(raw.splitlines()[0][:-1].decode("ascii"))
        assert editor._pending() and not q.rows and not m.study
        click(editor.apply_button)
        assert editor.dirty()
        m.request(page="record")
        wait(m)
        assert p.ref_mode and not command(p.compare_passes)
        m.show_passes()
        assert p.isVisible() and q.study is None
        shot("modified")
        assert raw==source.read_bytes() and published==source.with_name("expected").read_bytes()
    finally:
        window.mill.cancel()
        window.hide()
        window.deleteLater()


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
    with tempfile.TemporaryDirectory(prefix="pass-review-") as temp:
        for width,height in ((1024,680),(1440,900)):
            exercise(win,width,height,base,Path(temp).resolve(),args.views)
    win.hide()
    app.processEvents()
    print("PASS pass panel, 25 groups, picking and hidden layers, cursor, save, reopen, mismatched and edited pairs")


if __name__=="__main__":
    main()

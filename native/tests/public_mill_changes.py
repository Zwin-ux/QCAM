"""Event navigation and matched resolution checks on the four external stock studies."""
import argparse
from dataclasses import replace
from hashlib import sha256
from math import ceil, floor
import os
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT/"launch.py"))["verify"]()
sys.path.insert(0,str(ROOT))
from PySide6.QtTest import QTest
from qcam_core import mill_material, mill_study
from qcam_native.qt_compat import Qt, QtCore as C, QtWidgets as W
from qcam_native.review_window import ReviewWindow
from qcam_native.workspace import MainWindow
from tests.public_floors import wait,click
from tests.public_removal_events import PINS


def check(window,size,root,views):
    window.resize(*size)
    window.show()
    dialog=ReviewWindow(window)
    dialog.setModal(True)
    dialog.show()
    dialog.activateWindow()
    wait(dialog.isActiveWindow)
    m=dialog.mill
    p=m.player
    v=p.view
    focus=W.QApplication.focusWidget

    def snap(name):
        QTest.qWait(70)
        assert dialog.width()<=size[0] and dialog.height()<=size[1],dialog.size()
        assert p.info.horizontalScrollBar().maximum()==0
        assert p.finer.geometry().right()<p.finer.parent().width()
        if views:
            assert dialog.grab().save(str(views/f"{name}-{size[0]}.png"))

    def ready():
        # Yield Python execution to the solver as a real Qt event loop
        # does. Repeated QTest.qWait holds the GIL on the Mac build.
        until=monotonic()+60
        while m.job and monotonic()<until:
            W.QApplication.processEvents()
            sleep(.01)
        assert not m.job, (m.title.text(),m.pitch.currentText())
        QTest.qWait(55)
        assert m._current(m.study) and p.study is m.study and p.isVisible()
        assert not p.timer.isActive()

    def refine():
        before=p.study
        print("Refining",before.removal.stock.source.name,before.pitch,"µm",flush=True)
        frame=p.index,p.line,v.yaw,v.pitch,v.zoom,v.pan
        stops=p.stops.playback
        QTest.mouseClick(p.finer,Qt.LeftButton)
        assert m.job and p.refining and p.study is before
        ready()
        assert p.study.pitch==before.pitch//2 and p.study.original is before.original
        assert frame==(p.index,p.line,v.yaw,v.pitch,v.zoom,v.pan)
        assert stops is p.stops.playback and p.info.comparison.isVisible()
        assert p.previous_grid==(before.pitch,before.removal.volumes)
        assert f"{before.removal.volumes[p.index+1]:,.2f}" in p.info.comparison.text()
        assert p.surface.result is p.study.removal
        assert v.surface is p.surface

    try:
        for name,(sha,meta) in PINS.items():
            src=mill_material.SOURCES[sha]
            path=root/"camotics"/src.path
            assert sha256(path.read_bytes()).hexdigest()==sha
            assert sha256(mill_material.document(path,sha)).hexdigest()==meta
            m.show_editor()
            assert m.editor.open_path(path)
            first={"Rotating squares":6,"Bear relief":6,"Flower mold":80,"Scorpion":5}[name]
            m.pitch.setCurrentIndex(m.pitch.findData(500))
            m.request()
            ready()
            assert p.display.currentData()=="path" and not p.cut_steps.isVisible()
            assert not p.info.comparison.isVisible() and p.previous_grid is None
            click(p.display.buttons["stock"])
            p.seek(0)
            assert p.finer.isEnabled() and p.cut_steps.isVisible()
            assert not p.changes[-1].isEnabled() and not p.info.distances.isVisible()
            assert focus() is v
            # A coarse center can miss an edge contact. Seek real log changes.
            records=p.study.removal
            changes=[i for i,(a,b) in enumerate(zip(records.offsets,records.offsets[1:])) if b>a]
            QTest.keyClick(focus(),Qt.Key_BracketRight)
            assert p.index==changes[0] and not p.changes[-1].isEnabled()
            assert p.info.distances.isVisible() and "lowered" in p.info.change.text()
            click(p.changes[1])
            assert p.index==changes[1] and focus() is v
            QTest.keyClick(focus(),Qt.Key_BracketLeft)
            assert p.index==changes[0]
            p.seek(len(p.events)-1)
            assert not p.changes[1].isEnabled() and not v._is_move
            assert not p.info.change.isVisible() and not p.info.distances.isVisible()
            click(p.changes[-1])
            assert p.index==changes[-1]
            p.seek(first)
            assert p.info.distances.isVisible() and p.info.change.isVisible()
            if name=="Flower mold":
                p.seek(4)
                assert "No sampled" in p.info.change.text()
                assert p.info.distances.isVisible()
            if name=="Bear relief":
                assert "+2.6320" in p.info.distances.text() and "-1.5865" in p.info.distances.text()
            if name=="Rotating squares":
                p.seek(136)
                assert p.surface.cursor.volume==10965.
                click(p.left_button)
                assert p.left_side.isVisible()
                snap("feed-with-source")
                click(p.left_button)
                old=p.study
                QTest.mouseClick(p.finer,Qt.LeftButton)
                token=m.job
                QTest.mouseClick(p.finer,Qt.LeftButton)
                assert token.is_set() and not m.job and p.study is old and p.index==136
                # A computation refusal must keep the active evidence.
                with patch("qcam_native.mill_workspace.refine",side_effect=ValueError("Budget exceeded.")):
                    click(p.finer)
                    ready()
                    assert p.study is old and p.surface.result is records
                    assert "retained" in p.context.text() and p.index==136
                for stale in (replace(old,coverage=None),replace(old,key="")):
                    try:
                        mill_study.refine(stale,path.read_bytes())
                    except ValueError:
                        continue
                    raise AssertionError("Refined stale evidence")
            click(p.cameras["XY"])
            QTest.keyClick(focus(),Qt.Key_P)
            assert p.probe.isVisible() and v.pin is not None
            v.grab()
            assert v.rulers and p.info.axis_caption.isVisible()
            assert p.info.axis_caption.text()=="ENDPOINT"
            old_xy=p.surface.probe(v.pin)[:2]
            refine()
            assert p.study.pitch==250 and v.pin is not None
            new=p.surface.result
            for a,b,pitch in zip(old_xy,p.surface.probe(v.pin)[:2],(new.pitch_x,new.pitch_y)):
                assert abs(a-b)<=pitch/2+1e-8
            click(p.probe.clear)
            if name=="Rotating squares":
                assert p.index==136 and p.surface.cursor.volume==10952.25
                assert "-12.750" in p.info.comparison.text()
                p.seek(len(p.events)-1)
                assert "+111.750" in p.info.comparison.text()
                p.seek(6)
                assert "2.25" in p.info.change.text() and "12 centers" in p.info.change.text()
                click(p.changes[1])
                assert p.index==7 and "160 centers" in p.info.change.text()
                click(p.display.buttons["coverage"])
                assert not p.cut_steps.isVisible() and not p.info.comparison.isVisible()
                low,high=p.surface.frame.removed_mm3
                assert f"{ceil(high)-floor(low):,}" in p.scope.text()
                click(p.display.buttons["stock"])
            if name=="Scorpion":
                p.seek(len(p.events)-1)
                click(p.display.buttons["depth"])
                image=v.grab().toImage()
                # Deep blue, not transparent, in a known through region.
                depth=[]
                for y in range(55,v.height()-50,4):
                    for x in range(50,v.width()-80,4):
                        cell=p.surface.cell(v,C.QPointF(x,y))
                        if cell is not None and p.surface.height[cell]==0:
                            c=image.pixelColor((C.QPointF(x,y)*image.devicePixelRatio()).toPoint())
                            if c.blue()>c.red()+65:
                                depth.append(cell)
                assert len(set(depth))>30
            if name in ("Bear relief","Flower mold"):
                assert not p.study.coverage
                click(p.display.buttons["depth"])
                p.seek(len(p.events)//2)
                assert p.info.comparison.isVisible()
                with TemporaryDirectory() as tmp:
                    saved=Path(tmp).resolve()/"study.millreview"
                    old=(p.index,p.study.key,p.surface.cursor.volume)
                    assert m.files.save_path(saved,m.files.disclosure().pin)
                    assert m.files.open_path(saved)
                    ready()
                    assert (p.index,p.study.key,p.surface.cursor.volume)==old
                    assert p.display.currentData()=="depth" and p.previous_grid is None
                click(p.display.buttons["stock"])
                refine()
                assert p.study.pitch==125 and not p.finer.isEnabled()
                click(p.cameras["Iso"])
            snap(name.split()[0].lower()+"-refined")
            print("PASS",name,size,p.index,p.study.pitch,p.surface.cursor.volume,flush=True)
    finally:
        dialog.hide()
        dialog.deleteLater()
        QTest.qWait(70)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("inputs",type=Path)
    parser.add_argument("--views",type=Path)
    args=parser.parse_args()
    root=args.inputs.resolve()
    if args.views:
        assert not args.views.resolve().is_relative_to(ROOT) and not args.views.resolve().is_relative_to(root)
        args.views.mkdir(mode=0o700,exist_ok=True)
    app=W.QApplication([])
    assert app.platformName()=="offscreen"
    w=MainWindow(reader_python=Path(os.environ["QCAM_READER_PYTHON"]))
    w.mill_library=root
    for size in ((1024,680),(1440,900)):
        check(w,size,root,args.views)
    w.hide()
    app.processEvents()
    print("PASS stock changes, extents, refinement, cancellation and cold reopen")


if __name__=="__main__":
    main()

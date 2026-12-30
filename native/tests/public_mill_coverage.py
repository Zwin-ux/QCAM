"""Offline XY coverage. Results survive only in their original registered grid."""
import argparse
import os
from pathlib import Path
import runpy
import sys
import tempfile
from dataclasses import replace
import time
from hashlib import sha256

ROOT = Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT / "launch.py"))["verify"]()
sys.path.insert(0,str(ROOT))
from PySide6.QtTest import QTest
from qcam_core import mill_material, mill_project, mill_replay
from qcam_native.mill_examples import CASES
from qcam_native.qt_compat import Qt,QtCore as C,QtWidgets as W
from qcam_native.review_window import ReviewWindow
from qcam_native.workspace import MainWindow


def exercise(win,base,width,height,views):
    win.resize(width,height)
    win.show()
    dialog=ReviewWindow(win)
    dialog.setModal(True)
    dialog.show()
    QTest.qWait(60)
    m=dialog.mill
    e,p=dialog.panel,m.player
    def ready():
        deadline=time.monotonic()+25
        while m.job and time.monotonic()<deadline:
            W.QApplication.processEvents()
            time.sleep(.01)  # Release the GIL to the solver as the Qt event loop would.
        QTest.qWait(60)
        assert not m.job and m._current(m.study) and p.isVisible() and p.study is m.study,(
            e.filename.text(),e.status.text(),bool(m.job),p.isVisible())

    def capture(name):
        QTest.qWait(70)
        assert dialog.width()<=width and dialog.height()<=height
        if views:
            assert dialog.grab().save(str(views/f"coverage-{name}-{width}.png"))

    def reject(fn,*args):
        try:
            fn(*args)
        except ValueError:
            return
        raise AssertionError("A changed project reused original coverage.")

    try:
        for name,full,boundary in (("Rotating squares",86160,48300),("Scorpion",26803,24037)):
            case=next(c for c in CASES if c.title==name)
            assert m.examples.open(case)
            ready()
            position=len(p.events)-1
            p.seek(position)
            assert p.surface and p.display.currentData()=="stock"
            p.view.view("Iso")
            old_camera=p.view.yaw,p.view.pitch,p.view.zoom
            p.display.setCurrentIndex(p.display.findData("coverage"))
            QTest.qWait(55)
            surface=p.view.surface
            assert surface and surface.mode=="coverage" and p.view.pitch==90 and p.view.yaw==0
            assert not p.cameras["Iso"].isEnabled() and p.cameras["XY"].isEnabled()
            QTest.keyClick(p.view,Qt.Key_Equal)
            zoom=p.view.zoom
            assert zoom>1.
            for key in (Qt.Key_1,Qt.Key_3,Qt.Key_4):
                QTest.keyClick(p.view,key)
                assert p.view.zoom==zoom and p.cameras["XY"].isChecked(), "disabled projection moved coverage"
            QTest.keyClick(p.view,Qt.Key_Home)
            assert p.view.zoom==1.
            assert surface.frame.index==position and (surface.frame.full,surface.frame.boundary)==(full,boundary)
            allowed=surface.frame.removed_mm3
            assert allowed[0]<=surface.cursor.volume<=allowed[1]
            capture("star" if name=="Rotating squares" else "scorpion")
            frame=surface.frame
            grid=m.study.coverage
            # Pick an actual visible edge cell. The central sample alone may have missed it.
            v=p.view
            chosen=None
            for y in range(48,v.height()-40,3):
                for x in range(20,v.width()-20,3):
                    key=surface.cell(v,C.QPointF(x,y))
                    if key is not None and frame.mask[key]==1:
                        possible,certain=grid.visits(key%grid.columns,key//grid.columns)
                        if possible is not None:
                            assert certain is None
                            chosen=C.QPoint(x,y),possible
                            break
                if chosen:
                    break
            assert chosen
            point,first=chosen
            QTest.mouseMove(dialog.windowHandle(),v.mapTo(dialog,v.rect().center()))
            QTest.qWait(20)
            QTest.mouseMove(dialog.windowHandle(),v.mapTo(dialog,point))
            QTest.qWait(60)
            v.grab()
            assert "Uncertain edge" in v.accessibleDescription(),(
                point, v.probe_pos, v.accessibleDescription(), v.mapToGlobal(point),
                type(W.QApplication.widgetAt(v.mapToGlobal(point))).__name__, v.isEnabled(), v.hasMouseTracking(),
                dialog.geometry(), v.window().isActiveWindow(), v.geometry())
            QTest.mouseClick(v,Qt.LeftButton,pos=point)
            QTest.qWait(45)
            assert p.index==first and surface.frame.index==first
            capture("cell" if name=="Rotating squares" else "cut")
            assert surface.frame.mask[surface.cell(v,point)]==1
            p.seek(0)
            assert surface.frame.full==0 and surface.frame.boundary==0
            p.seek(position)
            assert surface.frame==frame
            p.display.setCurrentIndex(p.display.findData("stock"))
            assert (p.view.yaw,p.view.pitch,p.view.zoom)==old_camera
            p.display.setCurrentIndex(p.display.findData("coverage"))
            assert p.view.pitch==90
            project=m.files.capture()
            assert project.display=="coverage" and project.pitch==250 and project.event==position
            reject(lambda: mill_project.preflight(replace(project,pitch=100)))
            reject(lambda: mill_replay.resume(replace(project,pitch=125)))
            reject(lambda: mill_project.preflight(replace(project,original=None)))
            reject(lambda: mill_replay.resume(replace(project,material=project.material[:-1])))
            with tempfile.TemporaryDirectory() as tmp:
                path=Path(tmp).resolve()/"cells.millreview"
                assert m.files.save_path(path,m.files.disclosure().pin),e.status.text()
                assert m.files.open_path(path)
                ready()
                assert (p.display.currentData(),p.view.pitch,p.index)==("coverage",90,position)
                assert p.surface.frame==frame and not p.timer.isActive()
                assert sha256((base/case.path).read_bytes()).hexdigest()==case.digest
            m.show_editor()
            e._choose_line(2)
            e.editor.setText(e.editor.text()+" ")
            e.apply_button.click()
            assert e.text_changed() and m.study is None
            m.request()
            ready()
            assert not p.display.isVisible() and p.view.surface is None
            p.mode.setCurrentIndex(p.mode.findData("original"))
            assert p.display.isVisible()
            p.display.setCurrentIndex(p.display.findData("coverage"))
            assert p.view.surface and p.surface.coverage is not grid
            m.show_editor()
            e.undo_button.click()
            assert not e.dirty() and not m.study
            m.pitch.setCurrentIndex(m.pitch.findData(1000))
            m.request()
            ready()
            p.seek(len(p.events)-1)
            p.display.setCurrentIndex(p.display.findData("coverage"))
            assert p.surface.frame.full==0 and p.surface.frame.boundary>0
            capture("coarse" if name=="Rotating squares" else "coarse-scorpion")
            assert p.finer.isVisible() and p.finer.isEnabled()
            p.finer.click()
            cancelled=m.job
            assert cancelled and "Cancel" in p.finer.text()
            p.finer.click()
            assert cancelled.is_set() and not m.job and m.study.pitch==1000
            target=p.index
            p.stops.mark.click()
            prior_stops=p.stops.playback
            for pitch in (500,250,125):
                before=p.surface.frame
                old_key=p.study.key
                p.finer.click()
                assert m.job and m.study.key==old_key and p.surface.frame is before
                ready()
                assert m.pitch.currentData()==p.study.pitch==pitch and p.study.key!=old_key
                assert p.index==target and p.stops.playback is prior_stops
                assert p.surface.frame.removed_mm3[0]>before.removed_mm3[0]
                assert p.surface.frame.removed_mm3[1]<before.removed_mm3[1]
                assert p.view.surface is p.surface and p.surface is not surface
            assert not p.finer.isEnabled()
            fine=m.files.capture()
            assert fine.pitch==125 and fine.display=="coverage" and fine.study_key==m.study.key
            capture("fine" if name=="Rotating squares" else "fine-scorpion")
            with tempfile.TemporaryDirectory() as tmp:
                saved=Path(tmp).resolve()/"fine.millreview"
                assert m.files.save_path(saved,m.files.disclosure().pin)
                expected=p.surface.frame
                assert m.files.open_path(saved)
                ready()
                assert m.study.pitch==125 and p.surface.frame==expected
                assert not p.timer.isActive() and p.index==target
        for digest,source in mill_material.SOURCES.items():
            if source.name in ("Rotating squares","Scorpion"):
                continue
            m.show_editor()
            assert e.open_path(base/"camotics"/source.path)
            m.pitch.setCurrentIndex(m.pitch.findData(1000))
            m.request()
            ready()
            assert m.study.removal and not m.study.coverage and p.display.findData("coverage")==-1
            assert m.study.removal.stock.sha==digest
        print("PASS",width,"stock coverage, cell pick, original-only guard, replay, unsupported projects")
    finally:
        p.pause()
        dialog.hide()
        dialog.deleteLater()
        QTest.qWait(50)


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

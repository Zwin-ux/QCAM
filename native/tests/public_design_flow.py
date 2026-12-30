"""Exercise startup choices, resumed mill edits and missing project evidence at two sizes."""
import argparse
from hashlib import sha256
import os
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT/"launch.py"))["verify"]()
sys.path.insert(0,str(ROOT))

from PySide6.QtTest import QTest
from qcam_core import mill_material
from qcam_native.qt_compat import Qt, QtWidgets as W
from qcam_native.recovery import DraftShelf
from qcam_native.workspace import MainWindow
from tests.public_cutters import FILES
from tests.public_stock import PLATES
from tests.public_workbench import modal,wait
from tests.public_program import LICENSE,LICENSE_SHA256


def exercise(args,width,height,temp):
    folder=Path(temp).resolve()
    library=folder/"Selected.tools"
    original=(args.libraries/"Copenhagen.tools").read_bytes()
    alternate=(args.libraries/"Langmuir.json").read_bytes()
    assert sha256(original).hexdigest()==FILES["Copenhagen.tools"][0]
    assert sha256(alternate).hexdigest()==FILES["Langmuir.json"][0]
    assert "step:"+sha256(args.plate.read_bytes()).hexdigest()==PLATES[1][0]
    assert sha256(LICENSE.read_bytes()).hexdigest()==LICENSE_SHA256
    library.write_bytes(original)
    shelf=DraftShelf(folder/"Drafts")

    def start():
        w=MainWindow(reader_python=Path(os.environ["QCAM_READER_PYTHON"]),recovery=shelf.new())
        w.mill_library=args.inputs.resolve()
        w.resize(width,height)
        w.show()
        w.activateWindow()
        wait(w.isActiveWindow)
        return w

    def capture(widget,name):
        QTest.qWait(55)
        assert widget.width()<=width and widget.height()<=height,(name,widget.size())
        if args.views:
            assert widget.grab().save(str(args.views/f"{name}-{width}.png"))

    def pin(dialog):
        assert dialog.remember.isEnabled() and not dialog.forget.isEnabled()
        QTest.mouseClick(dialog.remember,Qt.LeftButton)
        assert dialog.forget.isEnabled() and not dialog.remember.isEnabled()
        assert str(library) in dialog.next_launch.text()
        QTest.keyClick(dialog.close_button,Qt.Key_Return)

    def forget(dialog):
        assert not dialog.remember.isEnabled() and dialog.forget.isEnabled()
        QTest.mouseClick(dialog.forget,Qt.LeftButton)
        assert not dialog.forget.isEnabled()
        QTest.keyClick(dialog,Qt.Key_Escape)

    w=start()
    assert not w.simulation.restore_startup() and not w.simulation.library
    assert w.simulation.connect_file(library)
    assert not (folder/"Settings").exists()
    modal(w.home.startup.click,pin)
    assert w.close()
    w=start()
    sim=w.simulation
    assert sim.restore_startup() and sim.library.sha256==sha256(original).hexdigest()
    assert w.open_path(args.plate.absolute(),preview=True)
    wait(lambda:not w.job)
    assert sim.active and len(sim.study.choices)==21
    study=sim.study
    sim.jump(4)
    assert sim.current()==4
    w.design_workspace()
    assert w.can_resume() and w.plate_button.isVisible() and w.cam_button.isVisible()
    QTest.mouseClick(w.edit_setup,Qt.LeftButton)
    for choice in (w.drawing,w.unit_in,w.model,w.unit_mm):
        assert choice.isEnabled() and choice.isVisible()
        QTest.mouseClick(choice,Qt.LeftButton)
        assert sim.study is study and sim.current()==4
    QTest.mouseClick(w.brief_button,Qt.LeftButton)
    assert w.can_resume() and w.sketch_button.isVisible() and w.plate_button.isVisible()
    w.route("cam")
    assert sim.active and sim.study is study and sim.current()==4
    retained=[]

    def edit(dialog):
        m=dialog.mill
        assert m.editor.open_path(LICENSE)
        m.editor.editor.end(False)
        m.editor.editor.insert(" · review")
        assert m.editor.dirty() and not m.review.isEnabled()
        retained.append((dialog,m.editor.editor.text()))
        dialog.park("setup")

    def resumed(dialog):
        assert dialog is retained[0][0] and dialog.panel.editor.text()==retained[0][1]
        panel=dialog.panel
        assert panel.dirty()
        with patch.object(W.QMessageBox,"question",return_value=W.QMessageBox.Cancel):
            dialog.close_button.click()
            assert dialog.isVisible()
        panel.revert_button.click()
        assert not panel.dirty()
        m=dialog.mill

        def command(search):
            assert search.query.hasFocus()
            search.query.setText("assembly isolate")
            assert search.results.count()==0
            search.query.setText("mill machines")
            assert search.results.count()==1
            QTest.keyClick(search.query,Qt.Key_Return)
        if width<1150:
            modal(dialog.commands.click,command)
        else:
            dialog.commands.setFocus()
            wait(dialog.commands.hasFocus)
            modal(lambda:QTest.keyClick(dialog.commands,Qt.Key_K,Qt.ControlModifier),command)
        assert m.machines.isVisible()
        assert m.show_models("vmc")
        v=m.rigs.view
        QTest.qWait(80)
        v.grab()
        assert v.cube.isVisible() and len(v.cube.faces)==3
        QTest.mouseClick(v.cube,Qt.LeftButton,pos=v.cube.faces[2].boundingRect().center().toPoint())
        v.grab()
        assert v.cameras["XY"].isChecked()
        QTest.keyClick(v.cube,Qt.Key_1)
        v.grab()
        assert v.cameras["Iso"].isChecked()
        m.rigs.controls["X"].value.setValue(20.)
        dialog.park("cam")

    def path(dialog):
        m=dialog.mill
        assert m.rigs.isVisible() and m.rigs.positions["X"]==20.
        m.show_editor()
        src=mill_material.SOURCES[mill_material.STAR]
        real=args.inputs/"camotics"/src.path
        material=mill_material.document(real,mill_material.STAR)
        copy=folder/"expect"/real.name
        copy.parent.mkdir()
        copy.write_bytes(real.read_bytes())
        assert m.editor.open_path(copy)
        m.request()
        wait(lambda:m.job is None)
        p=m.player
        assert p.warning.isVisible() and p.retry.isVisible() and p.view.surface is None
        assert "unavailable" in p.reason.text()
        p.mode.setCurrentIndex(1)
        assert p.warning.isVisible() and not p.display.isVisible()
        p.mode.setCurrentIndex(0)
        p.seek(110)
        capture(dialog,"missing-project")
        expected=folder/"data"/src.companion
        expected.parent.mkdir()
        expected.write_bytes(material)
        p.retry.click()
        wait(lambda:m.job is None)
        assert not p.warning.isVisible() and p.display.isVisible() and p.index==110
        assert p.surface and not p.view.surface
        QTest.mouseClick(p.display.buttons["stock"],Qt.LeftButton)
        assert p.view.surface and not p.left_side.isVisible() and p.info.isVisible()
        QTest.mouseClick(p.left_button,Qt.LeftButton)
        assert p.left_side.isVisible()
        QTest.mouseClick(p.left_button,Qt.LeftButton)
        assert m.title.isVisible() and m.title.width()>35
        assert W.QApplication.focusWidget() is p.view
        QTest.mouseClick(p.cameras["Iso"],Qt.LeftButton)
        assert W.QApplication.focusWidget() is p.view
        # P must work directly from the default 3D view.
        QTest.keyClick(W.QApplication.focusWidget(),Qt.Key_P)
        assert p.view.pin is not None and p.cameras["XY"].isChecked()
        QTest.keyClick(W.QApplication.focusWidget(),Qt.Key_Backspace)
        QTest.mouseClick(p.cameras["XY"],Qt.LeftButton)
        assert W.QApplication.focusWidget() is p.view
        p.view.grab()
        QTest.keyClick(W.QApplication.focusWidget(),Qt.Key_P)
        assert p.view.pin is not None and p.probe.isVisible()
        prior=p.view.pin
        QTest.keyClick(W.QApplication.focusWidget(),Qt.Key_Right,Qt.ShiftModifier)
        assert p.view.pin==prior+1
        capture(dialog,"sample-probe")
        QTest.mouseClick(p.cameras["XZ"],Qt.LeftButton)
        assert W.QApplication.focusWidget() is p.view
        event=p.index
        QTest.keyClick(W.QApplication.focusWidget(),Qt.Key_Right,Qt.ShiftModifier)
        assert p.index==event and p.view.pin==prior+1
        QTest.keyClick(W.QApplication.focusWidget(),Qt.Key_Right)
        assert p.index==event+1
        QTest.keyClick(W.QApplication.focusWidget(),Qt.Key_Backspace)
        assert p.view.pin is None and not p.probe.isVisible()
        p.play()
        assert p.timer.isActive()
        dialog.park("setup")
        assert not p.timer.isActive()

    modal(w.mill_button.click,edit)
    assert w.parked_mill is retained[0][0] and not sim.active
    with patch.object(W.QMessageBox,"question",return_value=W.QMessageBox.Cancel) as ask:
        assert not w.close() and ask.call_count==1 and w.parked_mill
    modal(w.mill_button.click,resumed)
    assert sim.active and sim.study is study and sim.current()==4
    modal(w.mill_button.click,path)
    assert w.parked_mill and not sim.active
    modal(w.mill_button.click,lambda d:d.close_button.click())
    assert not w.parked_mill
    assert w.close()
    library.write_bytes(alternate)
    w=start()
    assert not w.simulation.restore_startup() and not w.simulation.library
    assert w.alert.isVisible() and "changed" in w.alert.text()
    modal(w.home.startup.click,forget)
    assert not w.alert.isVisible() and not w.simulation.library_issue
    assert not w.simulation.memory.read() and w.close()
    assert sha256(LICENSE.read_bytes()).hexdigest()==LICENSE_SHA256
    print("PASS",width,"startup, stale library, retained park, search, orientation, recheck and probes",flush=True)


def main():
    parser=argparse.ArgumentParser()
    for name in ("plate","libraries","inputs"):
        parser.add_argument(name,type=Path)
    parser.add_argument("--views",type=Path)
    args=parser.parse_args()
    if args.views:
        assert not args.views.resolve().is_relative_to(ROOT)
        args.views.mkdir(mode=0o700,parents=True,exist_ok=True)
    app=W.QApplication([])
    for width,height in ((1024,680),(1440,900)):
        with TemporaryDirectory() as temp:
            exercise(args,width,height,temp)
            app.processEvents()


if __name__=="__main__":
    main()

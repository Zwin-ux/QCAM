"""Public Vismach meshes, picking, linked joints and reference separation."""
import argparse
import os
from pathlib import Path
import runpy
import sys
import tempfile
from math import dist, isclose

ROOT = Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT / "launch.py"))["verify"]()
sys.path.insert(0,str(ROOT))
from PySide6.QtTest import QTest
from qcam_core import mill_rig
from qcam_native.qt_compat import Qt,QtCore as C,QtWidgets as W
from qcam_native.review_window import ReviewWindow
from qcam_native.workspace import MainWindow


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
    QTest.qWait(50)
    m=dialog.mill
    panel=m.rigs
    view=panel.view

    def capture(name):
        QTest.qWait(180)
        print("assembly",name,dialog.width(),dialog.height(),view.width(),view.height(),flush=True)
        assert dialog.width()<=width and dialog.height()<=height
        assert panel.reset.isVisible() and panel.reset.mapTo(dialog,panel.reset.rect().bottomRight()).y()<height
        assert all(f.value.isVisible() and f.value.width()>55 for f in panel.controls.values())
        assert not view.grab().isNull()
        if views:
            assert dialog.grab().save(str(views/f"model-{name}-{width}.png"))

    try:
        m.machine_button.click()
        QTest.qWait(30)
        assert m.machines.definition
        selected=m.machines.definition
        m.machines.models.click()
        QTest.qWait(80)
        assert panel.isVisible() and panel.model.key=="vmc"
        assert panel.parts.count()==6 and len(panel.controls)==5
        assert sum(len(b.triangles)//3 for b in view.bodies)==5428
        assert "Independent study" in m.title.text()
        initial=view.bodies
        # Local table and saddle translations precede the shared Y displacement.
        assert abs(initial[1].bounds[1]-48.88713)<1e-6
        assert abs(initial[2].bounds[1]-47.94712)<1e-6
        assert abs(initial[3].bounds[2]-94.96662)<1e-6
        capture("mill")
        click_body(view,3)
        assert panel.parts.currentRow()==2
        panel.controls["X"].value.setValue(120.)
        panel.controls["Y"].value.setValue(-24.)
        panel.controls["Z"].value.setValue(-165.)
        panel.controls["Arm"].value.setValue(22.)
        panel.controls["Carousel"].value.setValue(1.25)
        assert "idx" in panel.controls["Carousel"].value.text() and "36°" in panel.scope.text()
        assert view.bodies[0]==initial[0]
        for i,shift in ((1,(0.,-2.4,0.)),(2,(12.,-2.4,0.)),(3,(0.,0.,-16.5))):
            assert all(dist(tuple(a-b for a,b in zip(here,before)),shift)<1e-10
                       for here,before in zip(view.bodies[i].xyz,initial[i].xyz))
        assert view.bodies[5]!=initial[5] and view.bodies[4]!=initial[4]
        panel.parts.setCurrentRow(5)
        assert "Arm → Carousel" in panel.parentage.text()
        capture("carousel")
        panel.isolate.click()
        assert view.visible==(6,)
        view.setFocus()
        QTest.keyClick(view,Qt.Key_2)
        assert isclose(view._tilt,1.5707963267948966)
        capture("isolated")
        panel.isolate.click()
        QTest.keyClick(view,Qt.Key_Home)
        yaw=view._yaw
        point=view.rect().center()
        QTest.mousePress(view,Qt.LeftButton,pos=point)
        QTest.mouseMove(view,point+C.QPoint(90,28))
        QTest.mouseRelease(view,Qt.LeftButton,pos=point+C.QPoint(90,28))
        assert view._yaw!=yaw
        panel.reset.click()
        assert view.bodies==initial and not any(panel.positions.values())
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            target=root/mill_rig.MODELS["vmc"][1]
            target.mkdir(parents=True)
            real=base/mill_rig.MODELS["vmc"][1]
            for path in real.glob("*.stl"):
                (target/path.name).write_bytes(path.read_bytes())
            (target/"table.stl").write_bytes((real/"saddle.stl").read_bytes())
            assert not panel.open(root,"vmc") and panel.root==base and view.bodies==initial
            assert "Previous model kept" in panel.status.text()
            (target/"table.stl").unlink()
            (target/"table.stl").symlink_to(real/"table.stl")
            assert not panel.open(root,"vmc")
            assert not panel.open(root,"router") and panel.choose.currentData()=="vmc"
        panel.choose.setCurrentIndex(panel.choose.findData("router"))
        panel.choose.activated.emit(panel.choose.currentIndex())
        assert panel.model.key=="router" and len(panel.controls)==3
        assert sum(len(b.triangles)//3 for b in view.bodies)==5502
        still=view.bodies
        capture("router")
        panel.controls["Y"].value.setValue(-1280.)
        panel.controls["X"].value.setValue(680.)
        panel.controls["Z"].value.setValue(64.)
        panel.parts.setCurrentRow(5)
        assert view.bodies[:3]==still[:3]
        assert [body.joints for body in view.bodies[3:]]==[("Y",),("Y","X"),("Y","X","Z")]
        assert "illustrative" in panel.scope.text().lower()
        for field in panel.controls.values():
            assert "model units" in field.value.text()
            assert "model units" in field.range.accessibleDescription()
            assert field.value.lineEdit().fontMetrics().horizontalAdvance(field.value.text()) + 3 < field.value.lineEdit().width()
        capture("gantry")
        panel.isolate.click()
        panel.view.camera("YZ")
        panel.choose.activated.emit(panel.choose.currentIndex())
        assert panel.positions["Y"]==-1280. and panel.parts.currentRow()==5 and panel.isolate.isChecked()
        assert panel.open(base,"vmc") and panel.open(base,"router")
        assert panel.positions["Y"]==-1280. and panel.parts.currentRow()==5 and panel.isolate.isChecked()
        assert panel.view.visible==(6,) and panel.view._tilt==0.
        panel.isolate.click()
        for field in panel.controls.values():
            for extreme in (0,10000,5000):
                field.range.setValue(extreme)
                assert field.joint.low<=panel.positions[field.joint.key]<=field.joint.high
        value=panel.controls["X"].value
        value.setFocus()
        before=value.value()
        QTest.keyClick(value,Qt.Key_Up)
        assert panel.positions["X"]==before+1
        panel.catalog.click()
        assert m.machines.definition is selected and m.machines.isVisible()
        m.machines.models.click()
        assert panel.positions["X"]==before+1
        assert not m.study and m.editor.session.working is None
        print("PASS",width,"two external 3D assemblies, picking, layers, controls and integrity",flush=True)
    finally:
        dialog.hide()
        dialog.deleteLater()
        QTest.qWait(55)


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

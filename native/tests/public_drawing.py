"""Inspect actual Autodesk-format references from the public Prusa i3 frame folder."""
from collections import Counter
from hashlib import sha256
from math import hypot,isclose,pi
from pathlib import Path
import argparse
import os
import runpy
import sys

ROOT = Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT/"launch.py"))["verify"]()
sys.path.insert(0,str(ROOT))

from PySide6.QtTest import QTest
from qcam_core.dxf_reference import read_dxf, DxfError
from qcam_native.qt_compat import Qt, QtCore as C, QtWidgets as W
from qcam_native.workspace import MainWindow
from qcam_native.interchange_panel import Reference

# prusa3d/Original-Prusa-i3, 529e5ad6892ce3b25015b7cca7f0481b8335a76c/Frame
PINS = {
    "MK3v8b.dxf":"1a774b60d5b2fc692bf4bf8c66a495c0ab8b05006095ab351ed4057bc1ad1e50",
    "MK3-front-plate.dxf":"f8ace3d427b7b9c78794d454802cc792591a9c677cca1034955e8b48675dfdf1",
}


def rejected(fn):
    try:
        fn()
    except DxfError:
        return
    raise AssertionError("Invalid reference accepted")


def verify(frame,other):
    assert Counter(e.kind for e in frame.entities)==dict(CIRCLE=71,LINE=184,ARC=12,LWPOLYLINE=13)
    assert frame.suppressed=={"znaceniA":"frozen","znaceniB":"frozen"}
    assert frame.excluded==dict(MTEXT=13,SPLINE=4,BLOCK=3,LEADER=4)
    assert sum(frame.omissions.values())==24
    assert frame.unit_hint=="mm" and not frame.supports("in")
    assert len(other.entities)==552 and other.unit_hint is None and not other.excluded
    assert not other.suppressed and other.supports("in") and other.supports("mm")
    a,b=124,130
    ids={e.handle:i for i,e in enumerate(frame.entities)}
    assert ids["106"]==a and ids["10C"]==b
    def measure(*indices,**kw):
        return frame.measure(frame.source_sha256,*indices,units="mm",**kw)
    assert isclose(measure(a),3) and isclose(measure(b,a),350)
    assert isclose(measure(ids["C0"]),pi*3,abs_tol=1e-6)
    assert isclose(measure(ids["E2"]),hypot(6,22)+hypot(18,22))
    for i,e in enumerate(frame.entities):
        if e.kind=="ARC":
            x,y,r,start,sweep=e.coords
            assert abs(sweep-180)<1e-5 and isclose(r,3.)
            assert e.distance(*e.arc_point(start+90))<1e-7
            assert e.distance(*e.arc_point(start-90))>3.9
        if e.kind=="LWPOLYLINE":
            for p,q in zip(e.points(),e.points()[1:]):
                assert e.distance((p[0]+q[0])/2,(p[1]+q[1])/2)<1e-9
        if e.layer in frame.suppressed:
            rejected(lambda:measure(i))
    rejected(lambda:measure(a,b,hidden={"M3"}))
    rejected(lambda:measure(a,a))
    rejected(lambda:measure(True))
    rejected(lambda:measure(ids["E2"],b))
    rejected(lambda:frame.measure(other.source_sha256,a,units="mm"))
    rejected(lambda:frame.measure(frame.source_sha256,b,units="in"))
    rejected(lambda:other.measure(other.source_sha256,0))
    assert isclose(other.measure(other.source_sha256,0,units="mm"),26)
    return ids


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("folder",type=Path)
    parser.add_argument("--views",type=Path)
    args=parser.parse_args()
    if args.views:
        assert not args.views.resolve().is_relative_to(ROOT)
        args.views.mkdir(mode=0o700,exist_ok=True)
    def originals():
        blobs=[]
        for name,pin in PINS.items():
            data=(args.folder/name).read_bytes()
            assert sha256(data).hexdigest()==pin
            blobs.append(data)
        return blobs
    data,other=originals()
    frame,front=read_dxf(data),read_dxf(other)
    ids=verify(frame,front)
    app=W.QApplication([])
    w=MainWindow(reader_python=Path(os.environ["QCAM_READER_PYTHON"]))
    w.show()
    for width,height in ((1024,680),(1440,900)):
        w.resize(width,height)
        w.activateWindow()
        QTest.qWait(40)
        assert w.open_path(args.folder/"MK3v8b.dxf")
        QTest.qWait(75)
        d=app.activeModalWidget()
        assert isinstance(d,Reference) and d.standalone and not d.dirty
        v=d.view
        assert d.width()<=width and d.height()<=height and v.document==frame
        assert v.hidden==set(frame.suppressed) and len(v.canvas._visible)==276
        assert v.confirmed_units is None and not v.set_units("in")
        assert not v.units.model().item(2).isEnabled()
        assert not v.select(next(i for i,e in enumerate(frame.entities) if e.layer in frame.suppressed))
        assert not v.select(False)
        v.units.setCurrentIndex(1)
        assert d.units=="mm" and not d.dirty
        def pick_circle(handle):
            x,y,_=frame.entities[ids[handle]].coords
            point=v.canvas.transform().map(C.QPointF(x,y)).toPoint()
            QTest.mouseClick(v.canvas,Qt.LeftButton,pos=point)
            assert v.selected==ids[handle],(handle,v.selected)
        pick_circle("106")
        pick_circle("10C")
        assert "350.000 mm" in v.spacing() and "3.000 mm" in v.properties.text()
        def capture(tag):
            QTest.qWait(60)
            if args.views:
                assert d.grab().save(str(args.views/f"{tag}-{width}.png"))
        capture("drawing")
        box=v.canvas.spacing_box
        assert box and not v.canvas.transform().map(v.canvas._path).intersects(box)
        assert C.QRectF(v.canvas.rect()).contains(box)
        v.layers.setCurrentRow(frame.layers.index("M3"))
        v.isolate.click()
        assert len(v.canvas._visible)==33 and "350.000" in v.spacing()
        capture("drawing-isolate")
        v.layers.setFocus()
        QTest.keyClick(v.layers,Qt.Key_Space)
        assert not v.canvas._visible and v.selected is v.anchor is None
        v.restore.click()
        assert len(v.canvas._visible)==276 and v.hidden==set(frame.suppressed)
        assert v.select(ids["C0"]) and "9.425 mm" in v.properties.text()
        assert v.select(ids["E2"]) and "51.229 mm" in v.properties.text()
        v.toggle.click()
        assert not v.sidebar.isVisible()
        QTest.keyClick(v.canvas,Qt.Key_Escape)
        assert v.selected is None and d.isVisible()
        QTest.keyClick(v.canvas,Qt.Key_BracketRight)
        assert v.selected==v.canvas._visible[0]
        assert not d.open_path(args.folder/"missing.dxf") and d.view is v and d.units=="mm"
        assert d.open_path(args.folder/"MK3-front-plate.dxf")
        assert d.view.document==front and d.view.confirmed_units is d.units is None
        assert d.view.select(0)
        assert "26.000" not in d.view.properties.text()
        d.view.units.setCurrentIndex(2)
        assert "660.400 mm" in d.view.properties.text()
        d.view.units.setCurrentIndex(1)
        assert "26.000 mm" in d.view.properties.text()
        capture("drawing-front")
        d.reject()
        QTest.qWait(50)
        assert not w.doc
    w.close()
    assert originals()==[data,other]
    print("Verified 832 references across two public DXFs, layer isolation, 24 omissions and unit decisions.")

if __name__=="__main__":
    main()

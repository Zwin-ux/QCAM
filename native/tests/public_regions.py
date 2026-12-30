"""Read seven original public STEP parts and exercise the automatic CAM geometry review."""
import argparse
from dataclasses import replace
from hashlib import sha256
import json
from math import isclose
import os
from pathlib import Path
import runpy
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT/"launch.py"))["verify"]()
sys.path.insert(0,str(ROOT))

from PySide6.QtTest import QTest
from qcam_core import regions
from qcam_native.qt_compat import Qt, QtCore as C, QtWidgets as W
from qcam_native.workspace import MainWindow
from qcam_native.navigation import enabled
from qcam_native.region_panel import RegionDialog
from qcam_native.feature_browser import FeatureBrowser
from tests.public_workbench import wait, modal
from tests.public_cutters import FILES

# Original public Prusa parts, including the opposed-mouth and two-island cases.
PINS={
    "COVERCHECK_BOTTOM":("2b9b78c100c49496123c06c7da94850c7630f883134e8533d4165c1f7f530c39",72,1,1),
    "MINI-display-box":("0cbce7139089d4feb493b02a0f27a429514f3251af5969f166aed4c6ce705855",183,1,8),
    "MAGNETIC_PLATFORM":("013d70cf2cbebd0c58b35a6908193a5608f8e8195156de37cc795ee91bc13f7f",90,3,6),
    "MINI-inspection-door":("fae711f6b62a2fd163d7db5607017f51038f1951b9969606643ead0b99b61d62",48,0,1),
    "MINI-fsenzor-cover":("e6391172f932b141483f7b8b1a0b560c4260ba1116e588873916ba0ecacb2bd5",61,1,3),
    "COVERCHECK_TOP":("1e9aae402d3923ba53df33b8c43e07148d1f5ba919bc6d510179d4a10ba56a0d",84,0,2),
    "MINI-fsenzor-box":("c8b06ef5271166c367d27be13e9c8f93a7ae07707033e4d23bd1ed5997285cb6",166,4,7)
}


def reject(body):
    try:
        regions.inspect(body)
    except ValueError:
        return
    raise AssertionError("Stale observation accepted")


def confirm(source,study,path,library):
    digest,count,n,number=PINS[path.stem]
    assert source.key=="step:"+digest and source.raw==path.read_bytes()
    report=regions.inspect(source)
    staged=report["staged"]
    floors=report["floors"]
    assert staged["face_count"]==floors["face_count"]==count==len(source.mesh["faces"])
    assert len(staged["openings"])==n and len(floors["floors"])==number
    assert report["sha256"]==staged["sha256"]==floors["sha256"]==digest
    assert regions.inspect(replace(source,regions=None)) is None
    reject(replace(source,raw=source.raw[:-1]))
    reject(replace(source,regions=source.regions[:-1]))
    reject(replace(source,regions=b'{"sha256":"'+digest.encode()+b'",'+source.regions[1:]))
    stale=regions.inspect(source)
    stale["staged"]["unclassified"].pop()
    reject(replace(source,regions=json.dumps(stale).encode()))
    assert regions.inspect(source)==report
    found={x["face"]:x for x in floors["floors"]}
    if path.stem=="COVERCHECK_BOTTOM":
        a=staged["openings"][0]
        assert a["kind"]=="counterbore" and a["axis"][2]<-.999999
        assert [s["face"] for s in a["stages"]]==[62,68]
        assert a["shoulder_face"]==63 and isclose(a["volume_mm3"],166.25308323)
        for s,diameter,depth in zip(a["stages"],(6.,4.8),(3.,4.5)):
            assert isclose(s["start_diameter_mm"],diameter) and isclose(s["depth_mm"],depth)
        assert found[71]["kind"]=="open" and "stock" in found[71]["reason"].lower()
        assert {s["edge"]:s["sense"] for s in found[71]["outer"]}=={186:"rise",192:"rise",194:"rise",195:"drop"}
        assert study.simulated==2 and len(study.choices)==3
        command=[sys.executable,"-IB",str(ROOT/"tools/spindle.py"),"regions",
                 "--part",str(path),"--library",str(library),"--part-sha256"]
        for pin in (digest,PINS["COVERCHECK_TOP"][0]):
            proc=subprocess.run(command+[pin],capture_output=True,timeout=90)
            data=json.loads(proc.stdout)
            if pin==digest:
                assert proc.returncode==0 and data["schema"]=="qcam.regions/1"
                assert data["observations"]==report and data["geometry"]==study.geometry
                assert data["features"]==3 and data["simulated"]==2
            else:
                assert proc.returncode==2 and "observations" not in data
    elif path.stem=="MINI-display-box":
        result, = study.counterbores
        assert result.status=="partial" and result.profile.faces==(168,162,163)
        assert isclose(result.remaining_mm3,74.5637381375)
        assert [s["cap"] for s in found[106]["islands"]]==[108,114]
        assert found[86]["islands"][0]["cap"]==88 and 51 not in found
        assert isclose(found[106]["area_mm2"],27.430271266)
        stale=regions.inspect(source)
        row=next(i for i in stale["floors"]["floors"] if i["face"]==106)
        shed=row["islands"].pop()
        row["boundary_edges"]=[e for e in row["boundary_edges"] if e not in shed["edges"]]
        reject(replace(source,regions=json.dumps(stale).encode()))
    elif path.stem=="MAGNETIC_PLATFORM":
        assert all(o["kind"]=="countersink" and isclose(o["volume_mm3"],36.91371368)
                   and o["axis"][2]>.999999 for o in staged["openings"])
    elif path.stem=="MINI-inspection-door":
        assert staged["excluded"][0]["faces"]==[33,34,44]
        assert "opposed" in staged["excluded"][0]["reason"]
    elif path.stem=="MINI-fsenzor-cover":
        a=staged["openings"][0]
        assert a["axis"]==[0,1,0] and len(staged["excluded"])==2
        assert isclose(a["stages"][0]["depth_mm"],.86602540378)
    elif path.stem=="COVERCHECK_TOP":
        assert found[27]["islands"][0]["cap"]==38
    elif path.stem=="MINI-fsenzor-box":
        assert found[111]["kind"]=="open" and found[127]["kind"]==found[132]["kind"]=="walled"
        assert isclose(found[111]["area_mm2"],143.98584777)
    print(path.stem,count,n,number,len(study.choices),study.simulated,flush=True)
    return report


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("parts",type=Path)
    parser.add_argument("libraries",type=Path)
    parser.add_argument("--views",type=Path)
    opt=parser.parse_args()
    if opt.views:
        assert not opt.views.resolve().is_relative_to(ROOT)
        opt.views.mkdir(mode=0o700,exist_ok=True)
    lib=opt.libraries.absolute()/"Copenhagen.tools"
    paths={name:opt.parts.absolute()/(name+".STEP") for name in PINS}
    def hashes():
        assert sha256(lib.read_bytes()).hexdigest()==FILES[lib.name][0]
        assert all(sha256(path.read_bytes()).hexdigest()==PINS[name][0] for name,path in paths.items())
    hashes()
    app=W.QApplication([])
    w=MainWindow(reader_python=Path(os.environ["QCAM_READER_PYTHON"]))
    sim=w.simulation
    w.resize(1024,680)
    w.show()
    w.activateWindow()
    QTest.qWait(35)
    assert w.open_path(lib)

    def capture(d,name):
        QTest.qWait(55)
        assert d.width()<=w.width() and d.height()<=w.height(),(d.size(),w.size())
        if opt.views:
            assert d.grab().save(str(opt.views/f"{name}-{w.width()}.png"))

    def exercise(d):
        assert isinstance(d,RegionDialog) and d.report==report and d.query.hasFocus()
        assert {f for i in d.entries for f in i.faces}==set(range(len(sim.source.mesh["faces"])))
        assert d.part._mesh
        def exact(number,text=None):
            index=number-1
            d.query.setText(text or f"F{number}")
            assert d.rows and all(index in d.entries[i].faces for i in d.rows), (number,list(d.rows))
            assert d.current in d.rows and d.tree.currentItem() is d.rows[d.current]
            assert d.rows[d.current].text(0).endswith(f" F{number}")
            assert d.face.currentData()==d.selected==index and d.part._faces=={index}
            assert d.canvas.selected==index
        if name=="COVERCHECK_BOTTOM":
            assert d.title.text()=="Counterbore"
            capture(d,"counterbore")
            assert d.pages.currentWidget() is d.canvas
            for fid in (62,68):
                pos=d.canvas.areas[fid].boundingRect().center().toPoint()
                QTest.mouseClick(d.canvas,Qt.LeftButton,pos=pos)
                assert d.selected==fid and d.part._faces=={fid}
            QTest.keyClick(d.canvas,Qt.Key_Plus)
            assert d.canvas.scale>1
            QTest.keyClick(d.canvas,Qt.Key_Home)
            assert d.canvas.scale==1
            d.face.setCurrentIndex(d.face.findData(63))
            assert d.pages.currentWidget() is d.part
            assert d.face.currentText().startswith("F64 ") and d.camera.currentText()=="Entry"
            capture(d,"counterbore-part")
            assert 63 in d.part._ids
            QTest.mouseClick(d.frame,Qt.LeftButton)
            assert d.part._zoom>1.
            QTest.qWait(40)
            assert d.part.face_at(C.QPoint(d.part.width()//2,d.part.height()//2))!=63
            d.part.setFocus()
            QTest.keyClick(d.part,Qt.Key_Home)
            assert d.part._zoom==1.
            p=d.part.rect().center()
            QTest.mousePress(d.part,Qt.LeftButton,pos=p)
            QTest.mouseMove(d.part,p+C.QPoint(44,35),20)
            assert d.part._preview
            QTest.mouseRelease(d.part,Qt.LeftButton,pos=p+C.QPoint(44,35))
            assert not d.part._preview and d.camera.currentText()=="Custom"
            assert d.selected==63
            QTest.keyClick(d.part,Qt.Key_Up)
            capture(d,"orbit-opening")
            visible=next((C.QPoint(x,y) for y in range(54,d.part.height()-45,7)
                          for x in range(3,d.part.width()-4,7)
                          if d.part.face_at(C.QPoint(x,y)) not in (63,None)),None)
            assert visible
            hit=d.part.face_at(visible)
            QTest.mouseClick(d.part,Qt.LeftButton,pos=visible)
            assert hit in d.entries[d.current].faces and d.selected==hit
            d.focus_query()
            for number in (1,29,64,69,63):
                exact(number)
                if number==64:
                    assert d.pages.currentWidget() is d.part and d.camera.currentText()=="Entry"
                if number==69:
                    assert d.pages.currentWidget() is d.canvas
            exact(69,"counterbore f69 F63")
            for query in ("F0","F73","counterbore F29","F1 F64"):
                d.query.setText(query)
                assert d.current is None and not d.part._faces and not d.rows
            d.query.clear()
            QTest.keyClicks(d.query,"stock f72")
            assert d.title.text()=="Open floor" and d.reason.isVisible()
            capture(d,"open-floor")
        elif name=="MINI-display-box":
            exact(163,"counterbore f163 f169")
            assert d.title.text()=="Counterbore" and d.pages.currentWidget() is d.canvas
            d.query.clear()
            QTest.keyClicks(d.query,"F107")
            QTest.keyClick(d.query,Qt.Key_Return)
            assert d.tree.hasFocus() and d.title.text()=="Island floor"
            assert d.selected==106
            capture(d,"island-floor")
            exact(115,"island f115")
            exact(107)
            QTest.qWait(50)
            for cap in (108,114):
                area=d.canvas.areas[cap]
                pt=area.boundingRect().center().toPoint()
                if not area.contains(pt):
                    pt=next(C.QPoint(x,y) for x in range(d.canvas.width()) for y in range(d.canvas.height())
                            if area.contains(C.QPointF(x,y)))
                QTest.mouseClick(d.canvas,Qt.LeftButton,pos=pt)
                assert d.selected==cap and d.part._faces=={cap}
            d.inspect_toggle.click()
            d.tree_toggle.click()
            capture(d,"islands-focus")
            QTest.keyClick(d.canvas,Qt.Key_F,Qt.ControlModifier)
            assert d.sidebar.isVisible() and d.query.hasFocus()
            QTest.keyClick(d.query,Qt.Key_I,Qt.ControlModifier | Qt.AltModifier)
            QTest.qWait(180)
            assert d.inspector.isVisible()
        elif name=="MAGNETIC_PLATFORM":
            assert d.title.text()=="Countersink"
            capture(d,"countersink")
        elif name=="MINI-fsenzor-cover":
            d.whole.click()
            d.orient(0)
            QTest.qWait(50)
            assert d.camera.currentText()=="Entry" and 0 in d.part._ids
            capture(d,"entry-side")
        elif name=="MINI-inspection-door":
            QTest.keyClicks(d.query,"opposed")
            assert "opposed" in d.reason.text() and not d.local.isEnabled()
            assert d.part._faces=={33,34,44}
            capture(d,"ambiguous-opening")
        d.query.setText("impossible-record")
        assert d.current is None and d.pages.currentWidget() is d.empty and not d.part._faces
        d.query.clear()
        assert d.current==0 and d.face.count()
        QTest.keyClick(d.query,Qt.Key_Escape)
        assert not d.isVisible()

    def nested(d):
        assert isinstance(d,FeatureBrowser) and d.geometry_button.isVisible()
        modal(lambda:QTest.mouseClick(d.geometry_button,Qt.LeftButton),exercise)
        assert d.isVisible()

    def paired(browser):
        assert browser.study is study and browser.body is source
        browser.query.setText("F70000")
        assert not browser.locate.isEnabled() and not browser.show_feature.isEnabled()
        browser.query.setText("F72")
        assert browser.table.rowCount()==0
        for number,face in ((2,69),(3,63)):
            browser.query.setText(f"#{number}")
            assert browser.locate.isVisible() and browser.locate.isEnabled()
            assert browser._index()==number-1
            assert face-1 in study.choices[number-1].hole.faces
            browser.query.setText(f"F{face}")
            assert browser.table.rowCount()==1 and browser._index()==number-1
            def exact(d):
                assert d.body is source and d.title.text()=="Counterbore" and d.selected==face-1
                assert d.part._faces=={face-1} and d.canvas.selected==face-1
                assert set(d.entries[d.current].faces)=={62,63,68}
                assert isclose(d.entries[d.current].target["volume_mm3"],166.25308323)
                capture(d,"linked-face-"+str(face))
                QTest.keyClick(d.query,Qt.Key_Escape)
            modal(browser.locate.click,exact)
            assert browser.isVisible() and browser._index()==number-1
        assert browser.selection is None
        browser.reject()

    prior=None
    for name,path in paths.items():
        assert w.open_path(path,preview=True)
        wait(lambda:not w.job)
        QTest.qWait(50)
        assert w.cam_button.isVisible() and sim.active and sim.geometry_button.isVisible()
        source,study,index=sim.source,sim.study,sim.current()
        report=confirm(source,study,path,lib)
        if prior:
            reject(replace(source,regions=prior))
        prior=source.regions
        for width,height in ((1024,680),(1440,900)):
            w.resize(width,height)
            QTest.qWait(50)
            def listed():
                return [b for title,b,area in enabled(w) if "countersinks" in title.casefold()]
            assert listed()==[sim.geometry_button]
            if name=="COVERCHECK_BOTTOM":
                capture(w,"geometry-study")
                modal(lambda:QTest.mouseClick(sim.geometry_button,Qt.LeftButton),exercise)
                modal(lambda:QTest.mouseClick(w.cam_button,Qt.LeftButton),paired)
            else:
                modal(lambda:QTest.keyClick(w,Qt.Key_8,Qt.ControlModifier),exercise)
            QTest.qWait(35)
            if name in ("MINI-display-box","MAGNETIC_PLATFORM"):
                w.inspector_button.click()
                assert not listed()
                if name=="MINI-display-box":
                    modal(lambda:QTest.keyClick(w,Qt.Key_8,Qt.ControlModifier),exercise)
                else:
                    modal(lambda:QTest.mouseClick(w.cam_button,Qt.LeftButton),nested)
                w.inspector_button.click()
                QTest.qWait(35)
            assert w.doc.primary is source is sim.source and study is sim.study and index==sim.current()
            assert regions.inspect(source)==report and sim.active and not app.activeModalWidget()
    sim.invalidate()
    assert sim.geometry_button.isHidden() and not sim.region_summary
    w.close()
    hashes()
    print("Automatic profiles, trimmed floors and modal navigation passed.")


if __name__=="__main__":
    main()

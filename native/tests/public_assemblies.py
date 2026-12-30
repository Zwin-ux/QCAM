"""Exercise the actual workspace on unchanged, external goBILDA STEP assemblies."""
import argparse
from dataclasses import replace
from hashlib import sha256
import json
import os
import subprocess
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from threading import Event
from unittest.mock import patch
import traceback

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from qcam_core import part, review_brief, setup_project, structure
from qcam_native.qt_compat import QtWidgets as W, QtCore as C, Qt
from qcam_native.recovery import DraftShelf
from qcam_native.workspace import MainWindow
from PySide6.QtTest import QTest

# Original file hashes, instances, unique leaf definitions, nested assemblies, solids, faces.
CASES={
    "1613-0516-0008":("70faa90eef9e3fd4d406feb96d88938d5df16a6388f5d7435ec2b3b9669ef38a",
                      12,3,0,12,170,"washer","occ:11","occ:12"),
    "1614-0016-0008":("1ad276726b1cb57f3f4070f4ca752ca6bd872a94f2ba8ffd8b6e288cfc909038",
                      3,2,0,7,738,"1611","occ:2","occ:3"),
    "3624-0014-0096":("2d00aabe5586487599c1b83375ec162e122141a924092d7be27b3e3667a3d0da",
                      59,6,18,59,6168,"Roller:1","occ:3.1","occ:3.2"),
}


def exception(*info):
    traceback.print_exception(*info)
    os._exit(2)  # A Qt callback exception must fail the check.


def wait(window):
    deadline=monotonic()+140
    while window.job:
        assert monotonic()<deadline,"Loading timed out"
        app.processEvents()
        sleep(.01)
    app.processEvents()
    assert window.doc and window.doc.components and not window.job,window.alert.text()


def press(widget):
    assert widget.isVisible() and widget.isEnabled(),widget.accessibleName()
    QTest.mouseClick(widget,Qt.LeftButton)
    app.processEvents()


def cold_branch(path):
    """Inspect a saved branch in a process with no active body or original path."""
    before=path.read_bytes()
    w=MainWindow(reader_python=Path(os.environ["QCAM_READER_PYTHON"]))
    w.resize(1024,680)
    w.show()
    try:
        assert w.open_path(path,preview=True)
        wait(w)
        assert w.doc.primary.key=="step:"+CASES["3624-0014-0096"][0]
        assert review_brief.encode(w.review_document(),w.stock,w.pin)==before
        tree,v=w.brief.browser,w.viewport
        hidden={"occ:3.1.1","occ:3.1.2","occ:3.1.3"}
        tenth={"occ:3.10.1","occ:3.10.2","occ:3.10.3"}

        def selected():
            assert w.doc.selection=="occ:3.10"
            assert tree.tree.currentItem() is tree.rows["occ:3.10"]
            assert w.tools.section.currentData()==w.doc.inspection.section=="Y"

        def visible_owners():
            mesh=w.doc.primary.mesh
            return {structure.key(structure.at_face(mesh,i)) for i in set(v._display_mesh().owners)}

        selected()
        assert w.doc.inspection.isolate and set(w.doc.inspection.hidden)==hidden
        assert not w.tools.restore.isVisible() and v.isolated is tree.nodes["occ:3.10"]
        assert v.plane[0]==1 and abs(v.plane[1]+5.7)<1e-7 and v.plane[2]==-1
        assert visible_owners()==tenth
        press(w.tools.isolate)
        selected()
        assert v.isolated is None and abs(v.plane[1])<1e-7 and set(v.hidden)==hidden
        assert tree.rows["occ:3.1"].font(0).strikeOut()
        assert not tree.rows["occ:3.10"].font(0).strikeOut()
        assert w.tools.restore.text()=="Show all (3)"
        partial=visible_owners()
        # Only the upper edge of the tenth tire extends past the wheel Y midpoint.
        assert len(partial)==39 and partial.isdisjoint(hidden) and partial & tenth=={"occ:3.10.3"}
        w.resize(1440,900)
        QTest.qWait(60)
        press(w.tools.restore)
        selected()
        assert not w.doc.inspection.hidden and not v.hidden and not w.tools.restore.isVisible()
        assert not tree.rows["occ:3.1"].font(0).strikeOut()
        assert visible_owners()==partial | hidden
        w.tools.section.setCurrentIndex(0)
        app.processEvents()
        assert v.plane is None and w.doc.selection=="occ:3.10"
        assert len(structure.leaves(w.doc.components))==59
        assert visible_owners()==structure.leaves(w.doc.components)
        assert path.read_bytes()==before
    finally:
        w.hide()
    print("PASS cold wheel, branch 3.10, hidden sibling 3.1, section, Exit isolation, Show all",flush=True)


def save_branch(w,dest):
    tree=w.brief.browser
    tree.choose("occ:3.1")
    press(w.tools.visibility_action)
    assert w.doc.inspection.hidden==("occ:3.1.1","occ:3.1.2","occ:3.1.3")
    tree.choose("occ:3.10")
    press(w.tools.isolate)
    w.tools.section.setCurrentIndex(w.tools.section.findData("Y"))
    app.processEvents()
    assert w.doc.selection=="occ:3.10" and w.doc.inspection.isolate and w.doc.inspection.section=="Y"
    checked=review_brief.encode(w.review_document(),w.stock,w.pin)
    assert w.save_to(dest,new=True,preview=sha256(checked).hexdigest())
    assert dest.read_bytes()==checked and not w.dirty


def inspect(path,out):
    start=monotonic()
    stem=path.stem
    identity,instances,definitions,groups,solids,faces,filter_text,a,b=CASES[stem]
    source=setup_project.read_bounded(path,setup_project.STEP_LIMIT)
    assert sha256(source).hexdigest()==identity,"Unrecognized revision"
    out.mkdir(mode=0o700)
    with TemporaryDirectory() as private:
        shelf=DraftShelf(Path(private)/"Drafts")
        reader=Path(os.environ["QCAM_READER_PYTHON"])

        def window():
            win=MainWindow(reader_python=reader,recovery=shelf.new())
            win.resize(1024,680)
            win.show()
            win.activateWindow()
            QTest.qWait(60)
            return win

        def shot(name):
            QTest.qWait(60)
            assert w.width()<=1440 and w.height()<=900 and w.viewport.isVisible()
            assert w.grab().save(str(out/(name+".png")))

        w=window()
        assert w.open_path(path,preview=True)
        wait(w)
        assert w.size()==C.QSize(1024,680) and not w.dirty and w.brief_active
        assert w.doc.primary.raw==source and w.doc.primary.key=="step:"+identity
        assert w.brief.browser and not w.tools.measure.isVisible()
        assert not w.edit_setup.isVisible()
        nodes=w.doc.components
        stats=structure.summary(nodes)
        assert stats==dict(instances=instances,definitions=definitions,subassemblies=groups,solids=solids)
        assert len(w.doc.primary.mesh["faces"])==faces
        tree=w.brief.browser
        assert len(tree.rows)==instances+groups
        if groups:
            assert abs(w.doc.primary.mesh["size"][0]-96)<1e-5
        shot("01-open")
        print(stem,stats,"faces",faces,"first view",round(monotonic()-start,3),flush=True)
        # Hit a real rasterized surface. Resolve its owner independently of the tree.
        v=w.viewport
        point=None
        for x in range(v.width()//2,10,-6):
            for y in range(62,v.height()-60,8):
                face=v.face_at(C.QPoint(x,y))
                if face is not None:
                    point=C.QPoint(x,y)
                    break
            if point is not None:
                break
        assert point is not None
        hit=structure.key(structure.at_face(w.doc.primary.mesh,face))
        QTest.mouseClick(v,Qt.LeftButton,pos=point)
        app.processEvents()
        assert w.doc.selection==hit and tree.tree.currentItem() is tree.rows[hit]
        assert v._faces==frozenset(w.doc.primary.index.items[hit].face_ids)
        press(w.inspector_button)
        assert not w.brief.isVisible()
        QTest.keyClick(w,Qt.Key_F,Qt.ControlModifier)
        app.processEvents()
        assert w.brief.isVisible() and tree.query.hasFocus()
        QTest.keyClicks(tree.query,"no component match")
        assert tree.none.isVisible() and w.doc.selection==hit
        QTest.keyClick(tree.query,Qt.Key_Escape)
        assert not tree.query.text() and not tree.none.isVisible()
        tree.query.setFocus()
        QTest.keyClicks(tree.query,filter_text)
        QTest.keyClick(tree.query,Qt.Key_Return)
        assert w.doc.selection==a and w.tools.isolate.isVisible()
        tree.query.clear()
        press(tree.next)
        assert w.doc.selection==b
        assert tree.nodes[b]["definition"]==tree.nodes[a]["definition"]
        assert tree.nodes[b]["transform"]!=tree.nodes[a]["transform"]
        assert tree.nodes[b]["bounds"]!=tree.nodes[a]["bounds"]
        w.resize(1440,900)
        shot("02-next-copy")
        press(w.tools.isolate)
        assert w.doc.inspection.isolate and v.isolated is tree.nodes[b]
        assert set(v._display_mesh().owners)==set(w.doc.primary.index.items[b].face_ids)
        shot("03-isolated")
        w.tools.section.setCurrentIndex(w.tools.section.findData("Y"))
        assert v.plane and w.doc.inspection.section=="Y"
        shot("04-section")
        press(w.tools.reset)
        assert not w.doc.inspection.isolate and not v.plane
        tree.choose("occ:1")
        press(w.tools.visibility_action)
        assert w.doc.inspection.hidden==("occ:1",)
        assert set(v._display_mesh().owners).isdisjoint(w.doc.primary.index.items["occ:1"].face_ids)
        shot("05-hidden")
        press(w.tools.restore)
        assert not w.doc.inspection.hidden
        press(w.tools.visibility_action)
        tree.choose(b)
        w.brief.quick_note.setText(tree.nodes[b]["name"]+"    "+b.removeprefix("occ:"))
        doc=w.review_document()
        assert w.local_copy and w._check_current()
        for invalid in (("occ:999",),tuple(sorted(structure.leaves(nodes)))):
            try:
                replace(doc,inspection=replace(doc.inspection,hidden=invalid))
            except setup_project.SetupError:
                pass
            else:
                raise AssertionError("Accepted missing or all-hidden visibility")
        assert w.open_path(path,preview=True)
        w.cancel()
        app.processEvents()
        assert w.doc is doc and w._check_current()
        if stem=="1613-0516-0008":
            w.new()
            assert w.close()
            w=window()
            assert len(w.home.rows)==1
            QTest.keyClick(w.home.rows[0],Qt.Key_Return)
            wait(w)
            assert w.doc.selection==b and w.doc.inspection==doc.inspection and w._check_current()
        receipt=review_brief.encode(w.review_document(),w.stock,w.pin)
        digest=sha256(receipt).hexdigest()
        dest=Path(private)/"Review.qbrief"
        assert w.save_to(dest,new=True,preview=digest),w.alert.text()
        assert dest.read_bytes()==receipt and not w.dirty and not shelf.scan()[0]
        assert w.doc.primary.assembly_v2
        reopened=monotonic()
        with patch.object(part,"_worker",side_effect=AssertionError("Repeated STEP transfer")):
            assert w.open_path(dest,preview=True)
            wait(w)
            assert w.doc.selection==b and w.doc.inspection==doc.inspection
            assert review_brief.encode(w.review_document(),w.stock,w.pin)==receipt
            assert not w.grab().isNull()
            print("PASS active model reopen",stem,round(monotonic()-reopened,3),flush=True)
            assert w.open_path(path,preview=True)
            wait(w)
            assert w.doc.selection=="part" and not w.review_document().inspection.hidden
            assert not w.dirty and not w.review_document().inspection.note
        if stem=="1613-0516-0008":
            body=w.doc.primary
            # A changed vertex array may still fit the original bounding box.
            mesh=dict(body.mesh)
            mesh["vertices"]=list(mesh["vertices"])
            mesh["vertices"][0]=mesh["bounds"][0]
            if mesh["vertices"][0]==body.mesh["vertices"][0]:
                mesh["vertices"][0]=mesh["bounds"][3]
            try:
                setup_project.import_step(path,reader,Event(),
                                          active=replace(body,mesh=mesh))
            except (setup_project.SetupError,part.PartError):
                pass
            else:
                raise AssertionError("Reused changed geometry")
        if groups:
            branch=Path(private)/"Branch.qbrief"
            save_branch(w,branch)
        assert w.close()
        if groups:
            with TemporaryDirectory(dir=private) as folder:
                env=dict(PATH=os.defpath,HOME=folder,TMPDIR=folder,QT_QPA_PLATFORM="offscreen",
                         QCAM_READER_PYTHON=str(reader))
                subprocess.run([sys.executable,"-IB",Path(__file__).resolve(),"--cold-wheel",branch],
                               cwd=folder,env=env,stdin=subprocess.DEVNULL,check=True,timeout=210)
        final=out/(stem+".qbrief")
        with final.open("xb") as stream:
            stream.write(dest.read_bytes())
        assert final.read_bytes()==receipt
        payload=json.loads(receipt)["payload"]
        assert payload["evidence"]["assembly"]["nodes"]==nodes
        assert payload["evidence"]["inspection"]["view"]["hidden"]==["occ:1"]
        assert sha256(path.read_bytes()).hexdigest()==identity
        print("PASS",app.platformName(),stem,b,"hidden occ:1",digest,round(monotonic()-start,3),flush=True)


if __name__=="__main__":
    if len(sys.argv)==3 and sys.argv[1]=="--cold-wheel":
        if not (__debug__ and sys.flags.isolated and sys.dont_write_bytecode
                and os.environ.get("QT_QPA_PLATFORM")=="offscreen"):
            raise SystemExit("Use offscreen Python -IB with assertions enabled.")
        os.umask(0o077)
        sys.excepthook=exception
        app=W.QApplication([])
        app.setQuitOnLastWindowClosed(False)
        cold_branch(Path(sys.argv[2]))
        raise SystemExit(0)
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs",type=Path)
    parser.add_argument("output",type=Path)
    parser.add_argument("--only",choices=CASES)
    args=parser.parse_args()
    if not __debug__ or any(d.resolve().is_relative_to(ROOT) for d in (args.inputs,args.output)):
        parser.error("Run without optimization and choose external input and output folders.")
    os.umask(0o077)
    sys.excepthook=exception
    app=W.QApplication.instance() or W.QApplication([])
    app.setQuitOnLastWindowClosed(False)
    args.output.mkdir(exist_ok=True,mode=0o700)
    for sku in ([args.only] if args.only else CASES):
        inspect(args.inputs/(sku+".STEP"),args.output/sku)

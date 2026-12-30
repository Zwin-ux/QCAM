"""Whole Qt session. Only unmodified public input files, never a customer draft."""
import argparse
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import runpy
import sys
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT/"launch.py"))["verify"]()
sys.path.insert(0,str(ROOT))
from PySide6.QtTest import QTest
from qcam_native.workspace import MainWindow
from qcam_native.qt_compat import Qt, QtWidgets as W
from qcam_core import fixture_check, solid_overlap
from qcam_core.simulation import frame
from tests.public_floors import click, wait

PART = "eb2ca0dc954416e628931b09fa0285e4f8809c49c0dbc8bc5962b475bee597bf"
JAW = "eb9be8a39cf72832955cb3899035810aaf8491feb5671f48cb34437e62cec9e2"
LIB = "1153ecb12fc4f3fcae837eb7948582a2f760be287fcdcc0060a4fa9af8a3cdbf"
MINI = "c8b06ef5271166c367d27be13e9c8f93a7ae07707033e4d23bd1ed5997285cb6"


def original(path, key):
    assert sha256(path.read_bytes()).hexdigest()==key
    return path.absolute()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixtures",type=Path)
    parser.add_argument("recesses",type=Path)
    parser.add_argument("libraries",type=Path)
    parser.add_argument("--views",type=Path)
    args=parser.parse_args()
    part=original(args.fixtures/"Voltavox.step",PART)
    fixture=original(args.fixtures/"straight-jaw.step",JAW)
    library=original(args.fixtures/"Verkstaden5.tools",LIB)
    mini=original(args.recesses/"MINI-fsenzor-box.STEP",MINI)
    if args.views:
        assert not args.views.resolve().is_relative_to(ROOT)
        args.views.mkdir(mode=0o700)
    app=W.QApplication([])
    w=MainWindow(reader_python=Path(os.environ["QCAM_READER_PYTHON"]))
    w.resize(1024,680)
    w.show()
    w.activateWindow()
    s=w.simulation
    f=s.fixture

    def capture(name):
        QTest.qWait(100)
        assert not w.dirty and not w.alert.isVisible(),w.alert.text()
        assert w.width()<=1440 and not w.job
        image=w.grab()
        assert not image.isNull()
        if args.views:
            assert image.save(str(args.views/(name+".png")))
        print("PASS",app.platformName(),name,w.width(),w.height(),flush=True)

    def settle():
        wait(lambda: not w.job and not f.busy)
        assert f.view.isVisible() and f.body.key=="step:"+JAW
        assert set(f.results)=={0,1}, f.results.keys()
        assert all(fixture_check.matches(f.queries[k],r) for k,r in f.results.items())
        assert all(r.kind!="unassessed" for r in f.results.values())
        assert f.view.result is f.results[f.selected]

    try:
        assert s.connect_file(args.libraries/"Copenhagen.tools")
        assert w.open_path(part,preview=True)
        wait(lambda:not w.job)
        assert (w.width(),w.height())==(1024,680)
        assert s.active and s.recess.isVisible()
        c,=s.study.choices
        assert c.partial and not c.tool and not s.study.simulated and s.play.isVisible()
        assert math.isclose(c.residual,(4-math.pi)*4*15.5)
        click(s.play)
        wait(lambda:s.slider.value()>50)
        click(s.play)
        s.slider.setValue(660)
        capture("drawer")
        assert f.load(fixture)
        settle()
        assert f.offset==(0.,0.,0.) and not s.dock.isVisible()
        assert solid_overlap.bounds_relation(f.view.part.bounds,f.view.placed)=="overlap"
        assert f.results[0].kind=="separated" and math.isclose(f.results[0].gap_mm,2.25)
        assert f.results[1].kind=="overlap" and math.isclose(f.results[1].shared_mm3,f.body.mesh["volume"])
        assert f.results[0].closest and f.results[1].triangles
        centered_queries, centered_bounds = f.queries.copy(), f.view.placed
        capture("gap")
        click(f.targets[1])
        assert f.view.result.kind=="overlap" and f.view.subject=="Final pocket"
        capture("pocket-interference")
        click(s.buttons[2])
        assert s.slider.value()==660 and s.machine._fixture is f.body
        s.machine.projection.setCurrentIndex(1)
        click(s.machine.section)
        assert s.machine._show_coverage()
        capture("vf-table")
        click(s.buttons[4])
        assert f.view.isVisible() and f.selected==1
        old,previous=f.serial,f.results[1]
        f.axes[0].setValue(6)
        assert not f.results and f.view.result is None
        f._receive(old,1,previous)
        assert not f.results and f.view.result is None
        settle()
        assert f.results[0].kind=="overlap" and math.isclose(f.results[0].shared_mm3,240.)
        assert f.view._shared
        capture("interference")
        QTest.keyClick(f.view,Qt.Key_F)
        capture("intersection")

        # Use the normal replacement action and an unchanged second STEP.
        # Only the picker response and availability of the reader are simulated.
        doc, study, jaw = w.doc, s.study, f.body
        queries, results, serial = f.queries.copy(), f.results.copy(), f.serial
        with patch.object(w, "reader", None), patch.object(
            W.QFileDialog, "getOpenFileName", return_value=(str(mini), "")
        ) as picker:
            click(f.replace)
            wait(lambda: not w.job)
            picker.assert_called_once()
        assert w.alert.isVisible() and "STEP reader unavailable" in w.alert.text()
        assert w.doc is doc and s.study is study and not w.dirty and not f.busy
        assert f.body is jaw and s.machine._fixture is jaw and f.serial == serial
        assert f.offset == f.view.offset == s.machine._offset == (6., 0., 0.)
        assert f.queries == queries and all(f.results[k] is r for k, r in results.items())
        assert f.view.isVisible() and f.selected == 0 and f.view.result is results[0] and f.view._shared
        assert s.slider.value() == 660 and not s.timer.isActive()
        w.message()

        # Source puts the original jaw back at its exported coordinates.
        click(f.origin)
        settle()
        assert math.dist(f.offset, (-6.25, -39.125, 35.1)) < 1e-8
        assert f.offset == f.view.offset == s.machine._offset
        assert math.dist(f.view.placed, jaw.mesh["bounds"]) < 1e-8
        for target, query in f.queries.items():
            assert math.dist(json.loads(query)["matrix"], (1,0,0,0, 0,1,0,0, 0,0,1,0)) < 1e-8
            assert f.results[target].kind == "separated" and f.results[target].gap_mm > 0
        click(f.center)
        settle()
        assert f.offset == f.view.offset == s.machine._offset == (0., 0., 0.)
        assert f.queries == centered_queries and f.view.placed == centered_bounds
        assert f.results[0].kind == "separated" and math.isclose(f.results[0].gap_mm, 2.25)
        assert f.results[1].kind == "overlap" and math.isclose(f.results[1].shared_mm3, jaw.mesh["volume"])
        assert w.doc is doc and s.study is study and f.body is jaw and s.slider.value() == 660
        assert sha256(fixture.read_bytes()).hexdigest() == JAW and sha256(mini.read_bytes()).hexdigest() == MINI

        precise = (0.,1.234546,-2.249966)
        f.set_offset(precise,delay=350)
        f.axes[0].setValue(6)
        assert f.offset==(6.,)+precise[1:]
        assert f.view.offset==f.offset
        f.set_offset((0.,0.,-2.25))
        settle()
        assert f.results[0].kind=="uncertain"
        capture("uncertain")
        f.set_offset((0.,0.,-3.25))
        wait(lambda:f.job is not None)
        f.set_offset((120.,0.,0.))
        settle()
        assert math.isclose(f.results[0].gap_mm,25.5) and not f.view._shared
        click(w.inspector_button)
        assert not s.panel.isVisible()
        capture("isolated")
        click(w.inspector_button)
        # No stale result or implicit edits when a library changes.
        assert s.connect_file(library)
        settle()
        assert s.study.library.sha256==LIB and len(s.study.library.rows)==120
        assert f.offset==(120.,0.,0.) and f.results[1].request_id!=previous.request_id
        click(s.buttons[3])
        assert s.recess.isVisible()
        assert w.open_path(mini,preview=True)
        wait(lambda:not w.job)
        assert not f.results and not f.body and not s.machine._fixture
        c=s.study.choices[0]
        assert c.partial and c.limit_depth==10 and c.limit_radius==1
        assert math.isclose(c.residual,(4-math.pi)*10)
        assert c.tool is None and c.pocket_residual.depth_mm3 == 0
        assert math.isclose(c.pocket_residual.corners_mm3, 8.584073464102069)
        assert s.section._residual == s.recess._split == c.pocket_residual
        assert "8.584" in s.recess.corner_result.text()
        assert math.isclose(frame(c,1).removed,140.625-c.residual)
        s.slider.setValue(910)
        QTest.keyClick(s.recess,Qt.Key_P)
        assert s.recess.plan.isChecked()
        capture("corners")
        h=900 if app.platformName()!="cocoa" else min(900,w.screen().availableGeometry().height()-40)
        w.resize(1440,h)
        assert s.connect_file(args.libraries/"Carbide3D.json")
        assert math.isclose(s.study.choices[0].residual,54.7623965,abs_tol=1e-6)
        s.slider.setValue(910)
        split = s.study.choices[0].pocket_residual
        assert s.section._residual == s.recess._split == split
        assert math.isclose(split.depth_mm3,51.328125) and math.isclose(split.corners_mm3,3.43427151457377)
        assert "3.434" in s.recess.corner_result.text() and "51.328" in s.recess.depth_result.text()
        capture("depth-limit")
        click(s.buttons[2])
        click(s.machine.section)
        assert s.machine._show_coverage()
        capture("depth-section")
        assert s.connect_file(args.libraries/"Copenhagen.tools")
        assert not s.study.choices[0].disk and not s.section.isVisible()
        assert s.section._residual is None and s.recess._split is None
        assert not f.busy and not w.dirty
        print("PASS pocket volume, fixture solids, pose changes and library reset",flush=True)
    finally:
        f.cancel()
        w.hide()


if __name__=="__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions")
    main()

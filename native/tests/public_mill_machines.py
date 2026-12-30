"""Catalog identity, frames, selector behavior and external sample loading."""
import argparse
from hashlib import sha256
import os
from pathlib import Path
import runpy
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT / "launch.py"))["verify"]()
sys.path.insert(0, str(ROOT))

from PySide6.QtTest import QTest
from qcam_core import mill_machine as data
from qcam_native.mill_examples import CASES
from qcam_native.qt_compat import Qt,QtCore as C,QtWidgets as W
from qcam_native.review_window import ReviewWindow
from qcam_native.workspace import MainWindow


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("inputs",type=Path)
    parser.add_argument("--views",type=Path)
    args=parser.parse_args()
    base=args.inputs.resolve()
    if args.views:
        assert not args.views.resolve().is_relative_to(ROOT) and not args.views.resolve().is_relative_to(base)
        args.views.mkdir(mode=0o700,parents=True,exist_ok=True)
    # The 24 earlier originals remain available in their original relative order.
    vcarve = "5ea6646a9d7a3b173292f66cd37d4c8f99ba11b060c8795308998bd33a61236a"
    baseline = "".join(c.digest for c in CASES if c.digest != vcarve)
    assert sha256(baseline.encode("ascii")).hexdigest() == \
        "4cc6747d3c097532a00510fc74282b815bd754b74dd91fee7c7c57173f56e75a"
    assert len(CASES) == len({c.digest for c in CASES}) == 25
    wide = ("Rotating squares", "Bear relief", "DXF", "Door latch cam", "G18 · G98 cycle",
            "Medium Metric arc", "V-carve")
    assert all(sum(c.title == title for c in CASES) == 1 for title in wide)
    for case in CASES:
        assert sha256((base/case.path).read_bytes()).hexdigest()==case.digest
    app=W.QApplication([])
    win=MainWindow(reader_python=Path(os.environ["QCAM_READER_PYTHON"]))
    win.mill_library=base
    for width,height in ((1024,680),(1440,900)):
        win.resize(width,height)
        win.show()
        dialog=ReviewWindow(win)
        dialog.setModal(True)
        dialog.show()
        QTest.qWait(55)
        m=dialog.mill
        panel=m.machines

        def capture(name):
            QTest.qWait(65)
            print(name,dialog.width(),dialog.height(),flush=True)
            assert dialog.width()<=width and dialog.height()<=height
            if args.views:
                assert dialog.grab().save(str(args.views/f"{name}-{width}.png"))
        try:
            m.machine_button.click()
            QTest.qWait(50)
            assert panel.isVisible() and len(panel.rows)==516 and len(panel.local)==25 and not panel.issues
            assert panel.model.filename=="haas vf-2.mch"
            assert panel.search.hasFocus()
            QTest.keyClicks(panel.search,"vf-2")
            assert len(panel.filtered)==5
            panel.pin.click()
            assert panel.select_file("haas vf-2ssyt.mch")
            assert "406 mm" in panel.difference.text() and "508 mm" in panel.difference.text()
            capture("machine-compare")
            assert panel.select_file("haas vf-2 tr.mch")
            assert panel.axis.name=="A"
            panel.value.setValue(37.)
            assert panel.diagram.frames["table"].z!=panel.definition.table.z
            panel.diagram.setFocus()
            QTest.keyClick(panel.diagram,Qt.Key_Right)
            assert panel.values["A"]==38.
            here=panel.diagram.rect().center()
            QTest.mousePress(panel.diagram,Qt.LeftButton,pos=here)
            QTest.mouseMove(panel.diagram,here+C.QPoint(45,25))
            QTest.mouseRelease(panel.diagram,Qt.LeftButton,pos=here+C.QPoint(45,25))
            assert panel.diagram.yaw!=-34.
            capture("machine-trunnion")
            panel.axis_name.setCurrentIndex(panel.axis_name.findData("X"))
            panel.value.setValue(25.)
            panel.search.setText("haas vf-2")
            assert panel.values["A"]==38. and panel.values["X"]==25.
            assert "A 38°" in panel.positions.text() and "X 25 mm" in panel.positions.text()
            panel.axis_name.setCurrentIndex(panel.axis_name.findData("A"))
            QTest.qWait(45)
            assert "illustrative" in panel.diagram.accessibleDescription().lower()
            assert all(a.name+" " in panel.positions.text() for a in panel.definition.axes)
            capture("machine-multiaxis")
            prior=panel.diagram.yaw,panel.diagram.pitch,panel.diagram.zoom
            assert panel.select_file("haas vf-2ssyt.mch")
            assert not any(panel.values.values())
            assert panel.select_file("haas vf-2 tr.mch")
            assert panel.values["A"]==38. and panel.values["X"]==25. and panel.axis.name=="A"
            assert (panel.diagram.yaw,panel.diagram.pitch,panel.diagram.zoom)==prior
            panel.reset.click()
            assert not any(panel.values.values())
            panel.pin.click()
            panel.search.clear()
            assert panel.select_file("autodesk 4ax table head xzyb.mch")
            panel.pin.click()
            assert panel.select_file("dmg dmu 60 evo linear.mch")
            for fragment in ("B span", "240°", "185°", "B direction", "0 / 1 / 0", "0.5849",
                             "B pivot", "277.00304", "B branch", "Head → Table"):
                assert fragment in " ".join(panel.difference.text().split()), fragment
            panel.inspector.ensureWidgetVisible(panel.difference)
            capture("machine-axes")
            panel.pin.click()
            panel.only.click()
            assert panel.list.count()==516
            for n,total in ((3,214),(4,63),(5,239)):
                panel.count.setCurrentIndex(panel.count.findData(n))
                assert panel.list.count()==total
            panel.count.setCurrentIndex(0)
            index=next(i for i,entry in enumerate(panel.filtered) if entry.digest not in panel.local)
            panel.list.setCurrentRow(index)
            assert not panel.controls.isVisible() and panel.diagram.definition is None
            capture("machine-index")
            panel.only.click()
            assert panel.list.count()==25
            for index in range(25):
                panel.list.setCurrentRow(index)
                assert panel.definition and not panel.definition.differences
                for i in range(panel.axis_name.count()):
                    panel.axis_name.setCurrentIndex(i)
                    for k in (0,10000,5000):
                        panel.range.setValue(k)
                        assert not panel.diagram.grab().isNull()
            assert panel.select_file("penta machine pocket nc v2-10.mch")
            panel.value.setValue(28.)
            capture("machine-desktop")
            panel.search.setText("vf-2ss.machine")
            assert panel.model is None and not panel.controls.isVisible()
            panel.search.clear()

            with tempfile.TemporaryDirectory() as temp:
                folder=Path(temp).resolve()
                index_path=folder/"machines.json"
                index_source=(base/"machines/machines.json").read_bytes()
                index_path.write_bytes(index_source[:-1])
                previous=panel.model
                assert not panel.load_folder(folder) and panel.model is previous
                index_path.write_bytes(index_source)
                (folder/"haas vf-2.mch").write_bytes((base/"machines/haas vf-2ssyt.mch").read_bytes())
                (folder/"haas vf-2ssyt.mch").symlink_to(base/"machines/haas vf-2ssyt.mch")
                assert panel.load_folder(folder) and len(panel.issues)==2 and not panel.local
                assert panel.definition is None and not panel.tools.isVisible()
                assert panel.load_folder(base/"machines")
                m.examples.root=folder
                assert not m.examples.open(CASES[0]) and m.editor.session.original is None
                m.examples.root=base

            scope = CASES if width == 1024 else tuple(c for c in CASES if c.title in wide)
            for case in scope:
                assert m.examples.open(case)
                limit=time.monotonic()+22
                while m.job and time.monotonic()<limit:
                    QTest.qWait(10)
                assert m.study and m.study.original.review.sha256==case.digest, m.editor.status.text()
                assert m.player.isVisible() and not m.player.timer.isActive()
                if case.show=="record":
                    assert m.player.ref_mode and m.study.original.review.blocker
                elif case.show=="stock":
                    assert m.player.view.surface and m.player.surface.cursor.volume>0
                if case.digest == vcarve:
                    assert case.title == "V-carve" and case.show == "stock"
                    assert m.profile.currentData() == "nominal_xyz" and m.player.problem is None
                    assert len(m.player.events) == 4156 and m.player.display.currentData() == "stock"
                    assert sha256(m.study.material).hexdigest() == \
                        "741f199b1d0cc63accd92383fb326d87896db6c2ea8d2b46aedd4655eeb52156"
                    capture("sample-vcarve")
                if "Bear" in case.title:
                    capture("sample-relief")
            before=m.study,m.player.index
            QTest.keyClick(m.player.view,Qt.Key_3,Qt.ControlModifier)
            assert panel.isVisible() and m.study is before[0]
            m.review.click()
            assert (m.study,m.player.index)==before
            print("Verified",len(scope),"external examples, 25 local definitions and 516 index entries",flush=True)
        finally:
            m.cancel()
            dialog.reject()
            dialog.deleteLater()
            app.processEvents()
    win.close()
    print("PASS machine references, views, filters, comparisons, sample choices and mismatches.")


if __name__=="__main__":
    main()

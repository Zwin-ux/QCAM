"""Exercise offline mill views, using external pinned public originals only."""
import argparse
from hashlib import sha256
import os
from pathlib import Path
import runpy
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT / "launch.py"))["verify"]()
sys.path.insert(0, str(ROOT))

from PySide6.QtTest import QTest
from qcam_core.mill_reference import LINUX, CAMOTICS
from qcam_native.qt_compat import Qt, QtCore as C, QtWidgets as W
from qcam_native.review_window import ReviewWindow
from qcam_native.workspace import MainWindow


def wait_for(mill):
    deadline = time.monotonic() + 20
    while mill.job and time.monotonic() < deadline:
        W.QApplication.processEvents()
        time.sleep(.01)
    QTest.qWait(40)
    assert mill.study and mill.player.isVisible(), mill.editor.status.text()
    assert mill._current(mill.study)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("inputs", type=Path)
    parser.add_argument("--views", type=Path)
    args = parser.parse_args()
    base = args.inputs.resolve()
    if args.views:
        assert not args.views.resolve().is_relative_to(ROOT) and not args.views.resolve().is_relative_to(base)
        args.views.mkdir(mode=0o700, parents=True, exist_ok=True)
    app = W.QApplication([])
    win = MainWindow(reader_python=Path(os.environ["QCAM_READER_PYTHON"]))

    def linux(index):
        pair = LINUX[index]
        path = base / "linuxcnc/tests/interp" / pair.path
        assert sha256(path.read_bytes()).hexdigest() == pair.source
        return path

    def tplang(name):
        path = base / "camotics/tests/tplTests" / name / "expect/stdout"
        assert CAMOTICS[sha256(path.read_bytes()).hexdigest()] == name
        return path

    for width, height in ((1024, 680), (1440, 900)):
        win.resize(width, height)
        win.show()
        dialog = ReviewWindow(win)
        dialog.setModal(True)
        dialog.show()
        QTest.qWait(60)
        m, editor = dialog.mill, dialog.panel
        p = m.player

        def capture(name):
            QTest.qWait(65)
            print(name, dialog.width(), dialog.height(), flush=True)
            if args.views:
                assert dialog.grab().save(str(args.views / f"{name}-{width}.png"))
            assert dialog.width() <= width and dialog.height() <= height
            assert dialog.isVisible()

        def open_file(path):
            m.show_editor()
            assert editor.open_path(path), editor.status.text()
            assert m.study is None
            QTest.mouseClick(m.run_button, Qt.LeftButton)
            wait_for(m)
            assert p.study is m.study

        try:
            assert not m.run_button.isEnabled()
            open_file(linux(2))
            assert p.study.alignment.complete and p.study.alignment.total == 38
            p.lines.setCurrentIndex(p.lines.records.index(32,0))
            assert p.line == 33 and p.events[p.index].occurrence == 1
            second = next(i for i,e in enumerate(p.events) if e.line == 33 and e.occurrence == 2)
            p.view.setFocus()
            p.seek(second-1)
            QTest.keyClick(p.view, Qt.Key_Right)
            assert p.index == second and p.events[second].leg == 1
            capture("mill-cycle")
            assert "Visit 2" in p.info.link.text()
            assert p.lines.currentIndex().row() == 32
            p.side_button.click()
            p.unit.setCurrentIndex(1)
            assert p.view.units == "in" and not p.info.isVisible() and p.index == second
            QTest.keyClick(p.view, Qt.Key_2)
            capture("mill-plan")
            p.side_button.click()
            p.unit.setCurrentIndex(0)
            p.cameras["Iso"].click()
            p.pace.setCurrentIndex(3)
            QTest.keyClick(p.view, Qt.Key_Space)
            QTest.qWait(165)
            QTest.keyClick(p.view, Qt.Key_Space)
            assert p.index > second and not p.timer.isActive()
            p.seek(second)
            p.mode.setCurrentIndex(p.mode.findData("record"))
            assert p.ref_mode and len(p.events)==38 and not p.edit_button.isVisible()
            p.mode.setCurrentIndex(0)
            assert p.index == second
            QTest.mouseClick(p.edit_button, Qt.LeftButton)
            assert editor.isVisible() and editor.session.selection == 33
            capture("mill-editor")

            open_file(linux(0))
            assert p.problem and p.problem.line == 1 and not p.events
            assert not p.play_button.isEnabled() and p.view.plot.bounds is None
            capture("mill-stop")
            p.mode.setCurrentIndex(p.mode.findData("record"))
            p.seek(93)
            assert p.ref_mode and len(p.events) == 317
            capture("mill-reference")
            open_file(linux(12))
            p.seek(3)
            assert p.events[p.index].arc and p.study.alignment.complete
            capture("mill-arc")

            open_file(tplang("StarTest"))
            p.seek(136)
            assert len(p.indices)==281 and not p.problem
            capture("mill-star")
            assert p.display.isVisible() and p.surface
            p.display.setCurrentIndex(1)
            assert p.surface.cursor.volume == 10952.25
            capture("stock-middle")
            p.seek(286)
            assert p.surface.cursor.volume == 20169.75
            capture("stock-star")
            p.cameras["XY"].click()
            capture("stock-plan")
            current = p.surface
            witness = p.view._map((-75+78.5*.25,-75+364.5*.25,0.))
            QTest.mouseClick(p.view, Qt.LeftButton, pos=witness.toPoint())
            assert 0 <= p.index < 286, p.index
            p.seek(9)
            assert current.cursor.volume == 91.875
            p.seek(136)
            assert current.cursor.volume == 10952.25
            p.cameras["XZ"].click()
            capture("stock-section")
            assert current.section
            for name in ("bear","flower_mold","scorpion"):
                open_file(base / "camotics/examples" / name / (name+".nc"))
                assert p.display.isVisible() and p.surface
                assert not p.problem and p.study.mode == "project"
                p.display.setCurrentIndex(1)
                p.seek(len(p.events)-1)
                capture("stock-"+name)
                assert p.surface.cursor.volume>0
                p.display.setCurrentIndex(2)
                p.cameras["XY"].click()
                capture("depth-"+name)
                p.seek(0)
                assert p.surface.cursor.volume==0
            open_file(tplang("DXFTest"))
            p.seek(1500)
            assert len(p.indices)==2346 and not p.problem
            capture("mill-dxf")
            open_file(tplang("DowelTest"))
            p.seek(1680)
            assert len(p.indices)==2883 and not p.problem
            capture("mill-dowel")
            assert not editor.dirty()
        finally:
            m.cancel()
            if not editor.dirty():
                dialog.reject()
            dialog.deleteLater()
            app.processEvents()
    win.close()
    print("PASS source, cycle visits, camera, transport, inspector, unknowns and published records.")


if __name__ == "__main__":
    main()

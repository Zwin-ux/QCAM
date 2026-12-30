"""Navigate the published cam and corner records independently of landmark parsing."""
import argparse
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
from qcam_native.mill_examples import CASES
from qcam_native.qt_compat import Qt, QtWidgets as W
from qcam_native.review_window import ReviewWindow
from qcam_native.workspace import MainWindow


def record(source):
    rows = source.with_name("expected").read_text(encoding="ascii").splitlines()
    moves = [i for i, line in enumerate(rows, 1) if line.strip().startswith(
        ("N..... STRAIGHT_FEED(", "N..... STRAIGHT_TRAVERSE(", "N..... ARC_FEED("))]
    return rows, moves


def wait(m):
    until = time.monotonic() + 18
    while m.job and time.monotonic() < until:
        QTest.qWait(15)
    QTest.qWait(55)
    assert m.job is None and m.study and m._current(m.study), m.editor.status.text()


def click(button):
    assert button.isVisible() and button.isEnabled()
    assert button.visibleRegion().contains(button.rect().center()), button
    QTest.mouseClick(button, Qt.LeftButton)
    QTest.qWait(15)


def exercise(win, width, height, base, views):
    win.resize(width, height)
    win.show()
    window = ReviewWindow(win)
    window.setModal(True)
    window.show()
    QTest.qWait(35)
    m = window.mill
    p = m.player
    b = p.landmarks

    def load(title):
        case = next(c for c in CASES if c.title == title)
        assert m.examples.open(case)
        wait(m)
        assert p.isVisible() and p.ref_mode and b.isVisible()
        rows, moves = record(base / case.path)
        assert [e.record for e in p.events] == moves
        return rows, moves

    def shot(tag):
        QTest.qWait(50)
        assert window.isVisible() and window.width() <= width and window.height() <= height
        assert b.position.fontMetrics().horizontalAdvance(b.position.text())<=b.position.width()
        assert b.target.fontMetrics().horizontalAdvance(b.target.currentText())<b.target.width()-18
        for widget in (b.kind, b.target, b.previous, b.next, p.view):
            assert widget.visibleRegion().contains(widget.rect().center()), (tag, widget)
        print(tag, width, p.index, p.events[p.index].record, flush=True)
        if views:
            assert window.grab().save(str(views / f"{tag}-{width}.png"))

    def kind(name, starts):
        old = p.index
        choice = b.kind.findData(name)
        assert choice >= 0
        b.kind.setCurrentIndex(choice)
        assert p.index == old and b.kind.currentData() == name
        assert [b.target.itemData(i) for i in range(b.target.count())] == starts

    def commands():
        return [button for _, button, _ in window.actions_here()
                if button in (b.previous, b.next, b.partner)]

    def cursor(index, start):
        assert p.index == p.view.index == index, (p.index, p.view.index, index)
        assert b.target.currentData() == start, (index, b.target.currentData(), start)
        if start is None:
            assert b.target.currentIndex() == -1
        paired = start is not None and b.kind.currentData() == "contour"
        assert (b.partner.isVisible() and b.partner.isEnabled()) == paired
        offered = commands()
        assert (b.partner in offered) == paired
        for button, expected in ((b.previous, index > b.target.itemData(0)),
                                 (b.next, index < b.target.itemData(b.target.count()-1))):
            assert button.isEnabled() == expected and (button in offered) == expected

    def captured(index, row):
        project = m.files.capture()
        assert (project.page, project.event, project.line) == ("record", index, row)
        assert p.events[index].record == row

    def shortcut(back=False):
        p.view.setFocus()
        QTest.keyClick(p.view, Qt.Key_F8, Qt.ShiftModifier if back else Qt.NoModifier)
        QTest.qWait(15)

    try:
        assert not b.isVisible() and not commands()
        rows, moves = load("Door latch cam")
        # Physical markers immediately before each level and each radius pass.
        levels = [i for i, r in enumerate(moves) if '"to new Z level"' in rows[r-2]]
        radii = [i for i, r in enumerate(moves)
                 if any(s in rows[r-2] for s in ('"one pass CCW around shaft"', '"left side of air pass"'))]
        assert (len(moves), len(levels), len(radii)) == (317, 14, 58)
        assert b.kind.count() == 3 and b.kind.currentData() == "level"
        assert b.isolate.isChecked() and len(p.view.plot.segments)==46
        kind("level", levels)
        p.seek(0)
        assert not b.isolate.isEnabled() and p.view.plot is m.study.reference_plot
        cursor(0, None)
        shortcut()
        cursor(5, 5)
        shortcut()
        cursor(21, 21)
        shortcut(True)
        cursor(5, 5)
        click(b.isolate)
        assert [s.index for s in p.view.plot.segments]==list(range(5,21))
        for k, index, row in ((5, 85, 387), (6, 101, 451), (10, 131, 572)):
            b.target.setCurrentIndex(k)
            cursor(index, index)
            assert p.events[index].end_mm[2] == -4.17
            captured(index, row)
        shot("cam-level")
        kind("operation", [5, 101, 131])
        assert [s.index for s in p.view.plot.segments]==list(range(131,315))
        for first, stop in ((5, 101), (101, 129), (131, 315)):
            p.seek(stop-1)
            cursor(stop-1, first)
            click(b.previous)
            cursor(first, first)
        for i in (4, 129, 130, 315, 316):
            p.seek(i)
            cursor(i, None)
        p.seek(130)
        click(b.next)
        cursor(131, 131)
        kind("radius", radii)
        cursor(131, None)
        click(b.next)
        cursor(132, 132)
        captured(132, 586)
        click(b.isolate)
        b.target.setCurrentIndex(57)
        cursor(306, 306)
        captured(306, 1174)
        assert [s.index for s in p.view.plot.segments]==list(range(306,315))
        shot("cam-radius")
        for mode in ("working", "original"):
            p.mode.setCurrentIndex(p.mode.findData(mode))
            assert not p.ref_mode and not b.isVisible() and not commands()
        p.mode.setCurrentIndex(p.mode.findData("record"))
        assert b.isVisible() and p.ref_mode
        assert p.view.plot is m.study.reference_plot and not b.isolate.isChecked()
        captured(306, 1174)

        _, moves = load("Inside corners")
        contours = [(4, 43), (48, 98), (103, 154), (157, 196), (198, 248), (250, 301)]
        assert len(moves) == 302 and b.kind.count() == 1
        kind("contour", [a for a, _ in contours])
        for k, (first, stop) in enumerate(contours):
            p.seek(first-1)
            cursor(first-1, None)
            b.target.setCurrentIndex(k)
            cursor(first, first)
            p.seek(stop-1)
            cursor(stop-1, first)
            click(b.partner)
            other, end = contours[(k+3) % 6]
            cursor(end-1, other)
            click(b.partner)
            cursor(stop-1, first)
            p.seek(stop)
            cursor(stop, None)
        # The same local arc is on physical rows 34 (XY) and 316 (ZX).
        p.seek(6)
        click(b.isolate)
        click(p.cameras["XY"])
        cursor(6, 4)
        captured(6, 34)
        shot("corner-xy")
        click(b.partner)
        cursor(159, 157)
        captured(159, 316)
        assert p.cameras["XZ"].isChecked()
        assert [s.index for s in p.view.plot.segments]==list(range(157,196))
        xy, zx = p.events[6], p.events[159]
        assert (xy.plane, zx.plane) == ("G17", "G18")
        assert xy.end_mm[:2] == (zx.end_mm[2], zx.end_mm[0])
        assert xy.arc.center_uv == zx.arc.center_uv and xy.arc.turns == zx.arc.turns == 1
        click(p.cameras["XZ"])
        shot("corner-zx")
        click(b.partner)
        cursor(6, 4)
        assert p.cameras["XY"].isChecked()
        captured(6, 34)
        assert "Record in inches" in p.info.motion.text()
        p.unit.setCurrentIndex(p.unit.findData("in"))
        assert p.info.axes[0].text()=="1.2281" and p.info.axes[1].text()=="1.3456"
        p.unit.setCurrentIndex(p.unit.findData("mm"))
        assert p.info.axes[0].text()=="31.19374" and p.info.axes[1].text()=="34.17824"
        shortcut(True)
        cursor(4, 4)
        shortcut()
        cursor(48, 48)

        # Retain the original program but break its sibling digest in isolation.
        source = base / next(c.path for c in CASES if c.title == "Inside corners")
        with tempfile.TemporaryDirectory(prefix="landmark-review-") as folder:
            copy = Path(folder).resolve() / source.name
            copy.write_bytes(source.read_bytes())
            copy.with_name("expected").write_bytes(source.with_name("expected").read_bytes()[:-1])
            m.show_editor()
            assert m.editor.open_path(copy)
            m.request(page="record")
            wait(m)
            assert not m.study.reference and not b.isVisible() and p.mode.findData("record") < 0
            assert not commands()
    finally:
        m.cancel()
        window.hide()
        window.deleteLater()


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
    win.mill_library = base
    for width, height in ((1024, 680), (1440, 900)):
        exercise(win, width, height, base, args.views)
    win.hide()
    app.processEvents()
    print("PASS landmark navigation, repeated depths, paired contours, record cursor and mismatched reference")


if __name__ == "__main__":
    main()

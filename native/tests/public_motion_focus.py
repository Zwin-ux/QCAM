"""Focus an assessed motion or a published record without changing the cursor."""
import argparse
from hashlib import sha256
from math import dist
import os
from pathlib import Path
import re
import runpy
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT / "launch.py"))["verify"]()
sys.path.insert(0, str(ROOT))

from PySide6.QtTest import QTest
from qcam_native.mill_examples import CASES
from qcam_native.qt_compat import Qt, QtWidgets as W
from qcam_native.review_window import ReviewWindow
from qcam_native.workspace import MainWindow


def click(button):
    assert button.isVisible() and button.isEnabled(), button
    assert button.visibleRegion().contains(button.rect().center()), button
    QTest.mouseClick(button, Qt.LeftButton)
    QTest.qWait(20)


def exercise(win, width, height, base, views):
    win.resize(width, height)
    win.show()
    window = ReviewWindow(win)
    window.setModal(True)
    window.show()
    QTest.qWait(35)
    m = window.mill
    p = m.player
    v, b = p.view, p.landmarks

    def load(title, record=True):
        case = next(c for c in CASES if c.title == title)
        assert sha256((base / case.path).read_bytes()).hexdigest() == case.digest
        assert m.examples.open(case)
        until = time.monotonic() + 18
        while m.job and time.monotonic() < until:
            QTest.qWait(15)
        QTest.qWait(55)
        assert not m.job and m.study and m._current(m.study), m.editor.status.text()
        assert p.isVisible() and p.ref_mode == record and v.isVisible()
        assert p.focus_motion.text() == "Focus motion"
        if not p.info.isVisible():
            click(p.side_button)
        p.unit.setCurrentIndex(p.unit.findData("mm"))

    def shot(tag):
        QTest.qWait(45)
        assert window.isVisible() and window.width() <= width and window.height() <= height
        for control in (v, p.focus_motion, p.info):
            assert control.visibleRegion().contains(control.rect().center()), (tag, control)
        print(tag, width, p.index, p.line, v.zoom, flush=True)
        if views:
            assert window.grab().save(str(views / f"{tag}-{width}.png"))

    def key(code):
        v.setFocus()
        QTest.keyClick(v, code)
        QTest.qWait(35)

    def cursor():
        return (p.index, v.index, p.line, p.track.value(), p.go_line.value(),
                tuple(label.text() for label in p.info.axes), p.unit.currentData())

    def home():
        before = cursor()
        key(Qt.Key_Home)
        assert cursor() == before and v.zoom == 1 and v.pan.isNull()
        assert v._detail is None
        assert all(v.area.contains(v._map(pt)) for s in v.plot.segments for pt in s.points)

    def focus(index, *, keyboard=False, playing=False, center=None):
        QTest.qWait(35)
        assert p.focus_motion.isVisible() and p.focus_motion.isEnabled()
        assert v.index == p.index == p.track.value() == index
        segment = next(s for s in v.plot.segments if s.index == index)
        assert segment.points[-1] == p.events[index].end_mm
        before = cursor()
        orientation = v.yaw, v.pitch
        if playing:
            p.play()
            assert p.timer.isActive()
        if keyboard:
            key(Qt.Key_F)
        else:
            click(p.focus_motion)
        QTest.qWait(35)
        assert not p.timer.isActive() and not v.playing
        assert cursor() == before and (v.yaw, v.pitch) == orientation
        assert v.zoom > 1 and all(v.area.contains(v._map(pt)) for pt in segment.points)
        assert v._on_screen[index][1] == v._map(segment.points[-1])
        # Use the actual drawing and pick points, including the finer arc samples.
        pts = next(points for _, i, points in v._hits if i == index)
        assert all(v.area.contains(pt) for pt in pts)
        for value, middle in (([pt.x() for pt in pts], v.area.center().x()),
                              ([pt.y() for pt in pts], v.area.center().y())):
            assert abs((min(value)+max(value))*.5 - middle) < 1
        if center is not None:
            assert len(pts) > len(segment.points)
            assert dist(v._detail[2], center) < 1e-7

    def disabled():
        QTest.qWait(25)
        assert not p.focus_motion.isEnabled() and v._detail is None
        state = cursor(), v.zoom, v.pan, v.yaw, v.pitch
        key(Qt.Key_F)
        assert (cursor(), v.zoom, v.pan, v.yaw, v.pitch) == state

    def arc(axes, values, unit):
        p.unit.setCurrentIndex(p.unit.findData(unit))
        QTest.qWait(25)
        text = p.info.arc.text()
        assert p.info.arc.isVisible() and unit in text, text
        pairs = re.findall(r"C([xyz])\s*[:=]?\s*([+-]?\d+(?:\.\d+)?)", text)
        assert "".join(axis for axis, _ in pairs) == axes, text
        for (_, value), expected in zip(pairs, values, strict=True):
            assert abs(float(value)-expected) < .000006, (text, values)

    def published(index, row):
        assert p.events[index].record == row
        result = m.files.capture()
        assert (result.page, result.event, result.line) == ("record", index, row)

    def isolate(start, stop):
        if not b.isolate.isChecked():
            click(b.isolate)
        assert [s.index for s in v.plot.segments] == list(range(start, stop))

    try:
        load("Door latch cam")
        p.seek(133)
        isolate(131, 177)
        click(p.cameras["XY"])
        arc("xy", (-13.315, 2.644), "mm")
        focus(133, playing=True, center=(-13.315, 2.644, -4.17))
        published(133, 588)
        shot("focus-cam")
        home()
        click(b.isolate)
        assert v.plot is m.study.reference_plot and p.index == 133
        # Record rows 86 and 147 are complete circles at different Z levels.
        # They must be identical XY paths in the painted and pickable view.
        p.seek(6)
        assert (p.events[6].record,p.events[22].record)==(86,147)
        focus(6,center=(0.,0.,0.))
        paths={i:pts for _,i,pts in v._hits}
        assert len(paths[6])==len(paths[22]) and len(paths[6])>100
        assert all((a-b).manhattanLength()<1e-6 for a,b in zip(paths[6],paths[22]))
        point=paths[6][len(paths[6])//4].toPoint()
        for expected in (6,22,38):
            QTest.mouseClick(v,Qt.LeftButton,pos=point)
            QTest.qWait(10)
            assert p.index==expected,(p.index,expected,v._last)
        home()
        assert not v._samples

        load("Inside corners")
        p.seek(6)
        isolate(4, 43)
        click(p.cameras["XY"])
        # Identical printed local centers in inches, with different ordered axes.
        arc("xy", (.628, 1.0458), "in")
        arc("xy", (15.9512, 26.56332), "mm")
        focus(6, keyboard=True, playing=True, center=(15.9512, 26.56332, -2.54))
        published(6, 34)
        shot("focus-xy")
        click(b.partner)
        assert p.index == 159 and p.cameras["XZ"].isChecked()
        isolate(157, 196)
        arc("zx", (15.9512, 26.56332), "mm")
        arc("zx", (.628, 1.0458), "in")
        focus(159, center=(26.56332, 0., 15.9512))
        published(159, 316)
        shot("focus-zx")
        v.show_kind("arc", False)
        disabled()
        v.show_kind("arc", True)
        home()
        focus(159, keyboard=True)
        published(159, 316)

        load("Compensated paths")
        assert not b.isVisible()
        p.seek(2)
        click(p.cameras["Iso"])
        arc("xy", (-98.9043, -102.0972), "mm")
        focus(2, keyboard=True, center=(-98.9043, -102.0972, 0.))
        published(2, 12)
        shot("focus-record")
        home()

        load("G17 · G98 cycle", record=False)
        # First return from Z -1 to Z +2 inches, companion record row 17.
        i = next(i for i, event in enumerate(p.events)
                 if event.line == 18 and event.kind == "rapid" and event.start_mm[2] == -25.4)
        p.seek(i)
        assert p.events[i].end_mm == (25.4, 25.4, 50.8)
        assert m.study.alignment.rows[i] == 17 and not p.info.arc.isVisible()
        click(p.cameras["XZ"])
        focus(i, playing=True)
        shot("focus-assessed")
        p.go_line.setValue(19)
        assert p.line == 19
        disabled()
        p.seek(i)
        home()
        focus(i, keyboard=True)
        assert p.line == 18 and not p.ref_mode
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
    print("PASS motion focus, isolation, arc coordinates, assessed return and disabled selections")


if __name__ == "__main__":
    main()

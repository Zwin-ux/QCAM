"""Exercise the actual automatic page on two unmodified manufacturer parts."""
from pathlib import Path
import argparse
from collections import Counter
import math
import os
import runpy
import sys
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT/"launch.py"))["verify"]()
sys.path.insert(0, str(ROOT))
from PySide6.QtTest import QTest
from qcam_core.simulation import frame
from qcam_native.qt_compat import Qt, QtCore as C, QtWidgets as W
from qcam_native.workspace import MainWindow


def wait(predicate):
    deadline = time.monotonic()+55
    while not predicate():
        if time.monotonic()>deadline:
            raise RuntimeError("Window did not reach requested state")
        QTest.qWait(20)


class ReviewClock:
    """Hold elapsed time fixed while Qt delivers a change of playback rate."""
    now = 0

    def start(self):
        self.anchor = self.now

    def elapsed(self):
        return self.now - self.anchor


def check_rates(sim):
    study, stock = sim.study, sim.stock
    start, initial_volume = sim.slider.value(), sim.volume.text()
    assert sim.stock_view.isVisible() and sim.speed.isVisible() and sim.speed.isEnabled()
    assert not sim.timer.isActive() and sim.speed.currentText() == "1×"
    clock = ReviewClock()
    expected = start
    with patch.object(sim, "clock", clock):
        QTest.mouseClick(sim.play, Qt.LeftButton)
        # Each 120 ms interval advances a known fraction of a 1.2 s opening.
        # Deliver a frame at each rate change before advancing the clock.
        for key, rate, advance in (
            (None, "1×", 100), (Qt.Key_Up, "½×", 50), (Qt.Key_Down, "1×", 100),
            (Qt.Key_Down, "2×", 200), (Qt.Key_Down, "4×", 400),
            (Qt.Key_Up, "2×", 200), (Qt.Key_Up, "1×", 100),
        ):
            before = sim.volume.text()
            if key is not None:
                QTest.keyClick(sim.speed, key)
            assert sim.timer.isActive() and sim.speed.currentText() == rate
            sim.timer.timeout.emit()
            assert sim.slider.value() == expected and sim.volume.text() == before
            clock.now += 120
            sim.timer.timeout.emit()
            expected += advance
            index, ticks = divmod(expected, 1000)
            assert sim.slider.value() == expected and sim.current() == index
            assert (sim.stock_view.index, sim.stock_view.fraction) == (index, ticks / 1000)
            assert sim.volume.text() == f"{stock.at(index, ticks / 1000):,.1f} mm³ removed"
            assert sim.study is study and sim.stock is stock and not sim.host.dirty
        QTest.mouseClick(sim.play, Qt.LeftButton)
        assert not sim.timer.isActive() and sim.slider.value() == expected
    sim.slider.setValue(start)
    assert sim.volume.text() == initial_volume and not sim.host.dirty


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("plate", type=Path)
    parser.add_argument("second", type=Path)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--views", type=Path)
    parser.add_argument("--rev", type=Path)
    args = parser.parse_args()
    if args.views:
        if args.views.resolve().is_relative_to(ROOT):
            raise ValueError("Use an external capture folder.")
        args.views.mkdir(mode=0o700)
    app=W.QApplication([])
    window = MainWindow(reader_python=Path(os.environ["QCAM_READER_PYTHON"]))
    window.resize(1024,680)
    window.show()
    window.activateWindow()
    sim = window.simulation

    def grab(name):
        QTest.qWait(100)
        assert not window.alert.isVisible(),window.alert.text()
        image = window.grab()
        assert not image.isNull()
        if args.views:
            assert image.save(str(args.views/(name+".png")))
        print("PASS",app.platformName(),name,window.width(),window.height(),flush=True)

    def load(path):
        assert window.open_path(path.absolute(),preview=True)
        wait(lambda:not window.job)
        assert sim.active and sim.study and sim.source is window.doc.primary
        assert sim.study.source_key == window.doc.primary.key and window.doc.selection=="part"
        assert not window.dirty and sim.isVisible() and sim.stock_view.isVisible()
        return sim.study

    try:
        assert window.home_open.isVisible() and not sim.active
        assert window.open_path((args.folder/"Copenhagen.tools").absolute())
        grab("home")
        first=load(args.plate)
        assert first.source_key=="step:7d339d45bc1b8324045a3fe8a59feb29a4a74ea79a6fd9fe31d2c618ea7a1911"
        assert first.simulated==len(first.choices)==69
        assert len(first.library.rows)==15 and first.other_faces==6
        assert len(sim.rows)==5, len(sim.rows)
        assert window.size()==C.QSize(1024,680)
        assert sim.stock.available and not sim.issue.isVisible()
        assert abs(sim.stock.target - 12629.461110912) < 1e-6
        assert sim.stock.unresolved < 1e-5 and "0.0 mm³ removed" == sim.volume.text()
        assert sim.stock_view.isVisible() and sim.buttons[0].isChecked()
        grab("automatic")
        check_rates(sim)
        # Camera changes must never select another opening or alter the stock.
        viewport=sim.stock_view
        source=viewport.grab().toImage()
        QTest.keyClick(viewport,Qt.Key_Right)
        QTest.keyClick(viewport,Qt.Key_Plus)
        assert source != viewport.grab().toImage() and sim.slider.value()==0
        QTest.keyClick(viewport,Qt.Key_Home)
        assert source == viewport.grab().toImage()
        point = viewport._hits[3].boundingRect().center().toPoint()
        QTest.mouseClick(viewport,Qt.LeftButton,Qt.NoModifier,point)
        assert sim.current()==3
        QTest.mouseClick(sim.result, Qt.LeftButton)
        assert sim.slider.value()==sim.slider.maximum() and sim.stage.text()=="Final stock"
        assert sim.balance.isVisible() and sim.balance.bar.stock is sim.stock
        assert sim.why.text()==sim.why.accessibleName() and "last opening" in sim.why.text()
        assert not sim.section.isVisible() and not sim.profile.isVisible() and not sim.edit_hole.isVisible()
        assert sim.balance.rows["Blank"].text()=="17,280.0"
        assert sim.balance.rows["Remaining"].text()=="12,629.5"
        assert sim.balance.rows["Excess"].text()=="0.0"
        QTest.mouseClick(sim.result, Qt.LeftButton)
        assert sim.slider.value()==0 and not window.dirty
        assert sim.profile.isVisible() and sim.section.isVisible() and not sim.balance.isVisible()
        assert sim.why.text()==sim.why.accessibleName() and "last opening" not in sim.why.text()
        caps = [c for c in first.choices if c.slot]
        assert Counter(round(c.hole.span,5) for c in caps)=={.68629:24,1.37258:6,4.68629:10}
        for c in caps:
            h=c.hole
            assert c.ties==5 and c.tool.row==1 and len(h.faces)==4
            assert math.isclose(h.diameter,4) and math.isclose(h.depth,2.5)
            for t in (1.,.35,.07,0.,.5):
                state=frame(c,t)
                travel=h.span*max(0.,(t-.35)/.65)
                assert math.isclose(state.removed,(math.pi*4+4*travel)*min(1.,t/.35)*2.5)
        QTest.mouseClick(sim.play,Qt.LeftButton)
        wait(lambda:sim.slider.value()>150)
        QTest.mouseClick(sim.play,Qt.LeftButton)
        frozen=sim.slider.value()
        QTest.qWait(100)
        assert not sim.timer.isActive() and sim.slider.value()==frozen
        sim.slider.setValue(684)
        assert math.isclose(sim.view.fraction,.684) and not window.dirty
        height=900 if app.platformName()!="cocoa" else min(900,window.screen().availableGeometry().height()-40)
        window.resize(1440,height)
        assert "0.0 mm³ removed" != sim.volume.text()
        grab("sweep")
        QTest.mouseClick(sim.buttons[2],Qt.LeftButton)
        assert sim.machine.isVisible() and not sim.volume.isVisible()
        assert sim.slider.value()==684 and sim.study is first
        grab("machine")
        QTest.mouseClick(sim.buttons[1],Qt.LeftButton)
        assert sim.view.isVisible() and sim.view.fraction==.684 and sim.machine.index==0
        grab("openings")
        def check_table():
            dialog = W.QApplication.activeModalWidget()
            if dialog:
                try:
                    rows.append(dialog.table.rowCount())
                finally:
                    dialog.reject()
        rows=[]
        C.QTimer.singleShot(160,check_table)
        QTest.mouseClick(sim.why,Qt.LeftButton)
        assert rows==[15]
        QTest.mouseClick(sim.next,Qt.LeftButton)
        assert sim.current()==1
        sim.groups.setCurrentRow(2)
        assert sim.study.choices[sim.current()].slot
        sim.slider.setValue(sim.slider.value()+722)
        grab("slot")
        QTest.mouseClick(window.inspector_button,Qt.LeftButton)
        assert not sim.panel.isVisible() and sim.view.isVisible()
        QTest.mouseClick(window.inspector_button,Qt.LeftButton)
        QTest.mouseClick(sim.buttons[0],Qt.LeftButton)
        sim.slider.setValue(43720)
        assert sim.stock_view.isVisible() and sim.current()==43
        grab("stock")
        sim.slider.setFocus()
        QTest.keyClick(sim.slider,Qt.Key_End)
        assert sim.slider.value()==sim.slider.maximum() and sim.view.fraction==1.
        assert sim.volume.text()=="0.0 mm³ excess at end"
        grab("complete")
        QTest.keyClick(sim.slider,Qt.Key_Home)
        assert sim.current()==0 and sim.view.fraction==0.
        sim.slider.setValue(sim.slider.maximum()-40)
        sim.toggle()
        wait(lambda:not sim.timer.isActive())
        assert sim.view.fraction==1.
        assert not sim.connect_file(args.second)
        assert sim.study is first and sim.active
        assert window.open_path(args.folder/"Carbide3D.json",preview=True)
        assert sim.study.library.sha256!=first.library.sha256 and sim.study.simulated==64
        assert not sim.study.choices[0].tool and sim.current()==0
        assert sim.issue.isVisible() and len(sim.missing)==5
        assert sim.stock_view.isVisible()
        spans = (12 - 8 * math.sqrt(2), 24 - 16 * math.sqrt(2), 16 - 8 * math.sqrt(2))
        slot_volume = 2.5 * sum(count * (4 * math.pi + 4 * span)
                                 for span, count in zip(spans, (24, 6, 10), strict=True))
        assert math.isclose(sim.stock.covered, 24 * 10 * math.pi + slot_volume)
        assert math.isclose(sim.stock.unresolved, 5 * 2.5 * math.pi * 7**2)
        assert all(math.isclose(c.slot_offset_mm, .4125)
                   for c in sim.study.choices if c.slot)
        assert [c.hole.key for c in first.choices]==[c.hole.key for c in sim.study.choices]
        assert tuple(c.hole.key for c in sim.study.choices if c.tool) == tuple(
            c.hole.key for c in first.choices[5:])
        sim.jump(3)
        QTest.mouseClick(sim.issue, Qt.LeftButton)
        assert sim.current()==4 and not sim.timer.isActive()
        # The last unresolved feature keeps the volume fixed until the next bore.
        check_rates(sim)
        grab("partial")
        QTest.mouseClick(sim.result,Qt.LeftButton)
        assert sim.volume.text()=="1,924.2 mm³ excess at end"
        assert sim.balance.isVisible() and sim.balance.rows["Excess"].text()=="1,924.2"
        assert not sim.section.isVisible() and not sim.profile.isVisible()
        grab("excess")
        QTest.mouseClick(sim.issue, Qt.LeftButton)
        assert sim.current()==0 and not sim.section.isVisible()
        assert sim.volume.text()=="0.0 mm³ removed"
        window.activateWindow()
        sim.slider.setFocus()
        wait(lambda: window.isActiveWindow() and sim.slider.hasFocus())
        QTest.keyClick(sim.slider, Qt.Key_Escape)
        assert not sim.active and window.brief.isVisible()
        QTest.mouseClick(window.sim_button,Qt.LeftButton)
        assert sim.active
        sim.leave()
        assert window.open_path(args.folder/"Carbide3D.json",preview=True)
        assert sim.active and sim.study.simulated==64 and not window.stock
        assert sim.connect_file(args.folder/"Copenhagen.tools")
        assert sim.study==first and sim.study is not first
        assert sim.stock.available and sim.stock.unresolved < 1e-5
        assert not sim.issue.isVisible() and sim.current()==0
        second=load(args.second)
        assert len(second.choices)==second.simulated==21 and first.source_key!=second.source_key
        assert sum(c.slot for c in second.choices)==12
        grab("second")
        if args.rev:
            window.resize(1024,680)
            third=load(args.rev)
            assert third.simulated==1 and len(third.choices)==13 and len(sim.missing)==12
            assert abs(sim.stock.target-2462.253879652)<1e-6
            assert sim.current()==0
            QTest.mouseClick(sim.issue,Qt.LeftButton)
            assert sim.current()==1 and sim.study.choices[1].tool is None
            grab("rev")
            QTest.mouseClick(sim.buttons[2],Qt.LeftButton)
            assert sim.machine.isVisible() and sim.current()==1
            grab("rev-machine")
            QTest.mouseClick(window.inspector_button,Qt.LeftButton)
            assert not sim.panel.isVisible() and sim.machine.isVisible()
            QTest.mouseClick(sim.buttons[0],Qt.LeftButton)
            assert sim.stock_view.isVisible()
            grab("rev-wide")
            print("PASS REV 13 openings, 1 covered, 12 unresolved and compact scene switching")
        assert not window.dirty
        print("PASS 69 automatic openings, 40 slots, 15 rows, playback, partial coverage, repeat, 21 on replacement")
    finally:
        window.hide()


if __name__=="__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions")
    main()

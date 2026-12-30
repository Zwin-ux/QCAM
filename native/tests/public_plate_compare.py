"""Inspect the current plate revision without disturbing the paused original study."""
import argparse
from hashlib import sha256
import math
import os
from pathlib import Path
import runpy
import sys
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT / "launch.py"))["verify"]()
sys.path.insert(0, str(ROOT))

from PySide6.QtTest import QTest
from qcam_native.plate_panel import PlateDialog
from qcam_native.qt_compat import Qt, QtWidgets as W
from qcam_native.stock_view import StockView
from qcam_native.workspace import MainWindow
from tests.public_cutters import FILES
from tests.public_plate_edit import footprint
from tests.public_stock import PLATES, SPANS
from tests.public_workbench import modal, wait


# Public 48 mm plate. Eight Ø4 bores, one Ø14 bore and twelve 4 mm slots.
BLANK = 48 * 48 * 2.5
BORES = 2.5 * math.pi * (8 * 2**2 + 7**2)
SLOTS = 2.5 * sum(n * (4 * math.pi + 4 * span) for n, span in zip((8, 2, 2), SPANS, strict=True))
EXTRA = 2.5 * math.pi * (5**2 - 4**2) / 4


def near(actual, expected):
    assert math.isclose(actual, expected, abs_tol=1e-6, rel_tol=0), (actual, expected)


def pick(view, index):
    view.repaint()
    point = view._hits[index].boundingRect().center().toPoint()
    assert view.rect().contains(point)
    QTest.mouseClick(view, Qt.LeftButton, pos=point)


def check_preview(d, state, location, library, edited):
    view = d.preview
    assert view.isVisible() and not d.canvas.isVisible()
    assert not d.save_step.isEnabled()
    assert d.balance.bar.stock is state.stock and "Excess    0.0 mm³" in d.difference.text()
    assert d.history.current is d.state is state and d.history.cursor == int(edited)
    assert d.timeline.currentRow() == d.history.cursor
    assert d.summary.isVisible() and "21 openings" in d.summary.text()
    body, study, stock = state.body, state.study, state.stock
    assert view.study is study and study.library.sha256 == FILES[library][0]
    assert study.source_key == body.key == "step:" + sha256(body.raw).hexdigest()
    assert study.geometry == body.index.geometry_digest
    assert stock.available and len(study.choices) == 21
    assert (view.index, view.fraction) == (20, 1.)
    assert study.simulated == 21 and all(c.tool for c in study.choices)
    slots = [c for c in study.choices if c.slot]
    assert len(slots) == 12
    straight = library == "Copenhagen.tools"
    for slot in slots:
        assert slot.tool.row == 1
        near(slot.tool.diameter, 4. if straight else 3.175)
        if straight:
            assert slot.slot_offset_mm is None
        else:
            near(slot.slot_offset_mm, .4125)
    holes = BORES + (EXTRA if edited else 0)
    near(stock.initial, BLANK)
    near(stock.target, BLANK - holes - SLOTS)
    near(body.mesh["volume"], BLANK - holes - SLOTS)
    near(stock.unresolved, 0)
    near(stock.covered, holes + SLOTS)
    near(stock.at(view.index, view.fraction), stock.covered)

    # Reimport reorders faces. Check the physical bore and the actual painted
    # rim relative to the Ø14 reference, including after a same-size rebind.
    choices = study.choices
    index, = (i for i, c in enumerate(choices) if footprint(c) == location)
    ref, = (i for i, c in enumerate(choices) if math.isclose(c.hole.diameter, 14))
    diameter = 5 if edited else 4
    near(choices[index].hole.diameter, diameter)
    view.repaint()
    assert len(view._hits) == len(choices)
    ratio = view._hits[index].boundingRect().width() / view._hits[ref].boundingRect().width()
    assert abs(14 * ratio - diameter) < .01
    if isinstance(d.target, int):
        assert d.target == index
    assert d.tree.currentItem() is d.items[d.target]
    return index


def exercise(w, library, views):
    sim = w.simulation
    body, study, stock = sim.source, sim.study, sim.stock
    assert body.key == PLATES[1][0] and study.library.sha256 == FILES[library][0]
    old = max(i for i, c in enumerate(study.choices) if not c.slot and math.isclose(c.hole.diameter, 4))
    location = footprint(study.choices[old])
    sim.slider.setValue(0)
    QTest.mouseClick(sim.play, Qt.LeftButton)
    wait(lambda: sim.timer.isActive() and sim.slider.value() > 0)
    QTest.mouseClick(sim.play, Qt.LeftButton)
    sim.slider.setValue(old * 1000 + 437)
    QTest.keyClick(sim.stock_view, Qt.Key_Right)

    def paused():
        v = sim.stock_view
        assert sim.active and not sim.timer.isActive() and not w.dirty
        assert sim.source is w.doc.primary is body and sim.study is v.study is study
        assert sim.stock is stock and sim.library is study.library and sim.scenes.currentWidget() is v
        assert sim.current() == v.index == old and v.fraction == .437
        return sim.slider.value(), sim.stage.text(), sim.volume.text(), v._angle, v._tilt, v._zoom

    frozen = paused()

    def capture(widget, name):
        assert widget.width() <= w.width() and widget.height() <= w.height()
        if views:
            file = views / f"{Path(library).stem}-{w.width()}-{name}.png"
            assert widget.grab().save(str(file))

    def inspect(d):
        assert isinstance(d, PlateDialog) and isinstance(d.preview, StockView)
        assert d.preview is not sim.stock_view and d.canvas.isVisible() and not d.preview.isVisible()
        original = d.history.original
        assert original.body is body and original.study is study

        def toggle():
            assert d.preview_button.isEnabled() and d.preview_button.isVisible()
            QTest.mouseClick(d.preview_button, Qt.LeftButton)
            W.QApplication.processEvents()

        toggle()
        assert check_preview(d, original, location, library, False) == old
        capture(d, "original")
        previous = d.target
        pick(d.preview, old)
        assert d.target == previous and not d.dirty()
        angle = d.preview._angle
        QTest.keyClick(d.preview, Qt.Key_Right)
        assert d.preview._angle != angle and paused() == frozen
        QTest.keyClick(d.preview, Qt.Key_Home)
        toggle()
        assert d.canvas.isVisible() and not d.preview.isVisible()
        pick(d.canvas, old)
        assert d.target == old
        d.amount.setValue(3)
        assert not d.apply_button.isEnabled() and not d.preview_button.isEnabled()
        QTest.mouseClick(d.cancel_button, Qt.LeftButton)
        assert d.amount.value() == 4 and d.preview_button.isEnabled() and not d.dirty()
        d.amount.setFocus()
        d.amount.selectAll()
        QTest.keyClicks(d.amount, "5")
        assert d.amount.value() == 5 and d.apply_button.isEnabled()
        assert not d.preview_button.isEnabled()
        QTest.mouseClick(d.preview_button, Qt.LeftButton)
        d.preview.picked.emit(0)
        pick(d.canvas, 0)
        assert d.target == old and d.amount.value() == 5 and d.history.current is original
        assert not d.preview.isVisible() and d.canvas.isVisible()
        QTest.mouseClick(d.apply_button, Qt.LeftButton)
        assert d.job and not d.preview_button.isEnabled()
        wait(lambda: d.job is None)
        assert d.history.cursor == 1 and d.dirty(), d.message.text()
        edited = d.history.current
        assert edited.body.key != body.key and edited.study.geometry != study.geometry
        toggle()
        new = check_preview(d, edited, location, library, True)
        assert new != old and d.target == new
        assert d.preview.selected==new
        capture(d, "enlarged")
        d.preview.grab()
        assert d.preview.callout and all(not d.preview.callout.intersects(h.boundingRect())
                                         for h in d.preview._hits)
        pick(d.preview, old)
        d.preview.picked.emit(old)
        assert d.target == new and d.history.current is edited and paused() == frozen

        d.preview.setFocus()
        QTest.keyClick(d.preview, Qt.Key_Z, Qt.ControlModifier)
        wait(lambda: d.history.cursor == 0)
        assert check_preview(d, original, location, library, False) == old
        capture(d, "undo")
        QTest.mouseClick(d.redo, Qt.LeftButton)
        assert check_preview(d, edited, location, library, True) == new
        capture(d, "redo")
        QTest.mouseClick(d.inspect_toggle,Qt.LeftButton)
        assert not d.inspector.isVisible()
        d.timeline.setFocus()
        QTest.keyClick(d.timeline,Qt.Key_Up)
        assert d.history.cursor==0 and d.timeline.hasFocus() and not d.inspector.isVisible()
        assert d.preview.selected==old
        QTest.keyClick(d.timeline,Qt.Key_Down)
        assert d.history.cursor==1 and d.timeline.hasFocus() and not d.inspector.isVisible()
        assert d.preview.selected==new
        QTest.mouseClick(d.inspect_toggle,Qt.LeftButton)
        toggle()
        assert d.save_step.isEnabled()
        assert d.canvas.study is edited.study and d.canvas.isVisible()
        QTest.mouseClick(d.revise_button, Qt.LeftButton)
        assert d.step == 1 and d.state is original and not d.preview_button.isEnabled()
        assert d.target == old
        d.preview.picked.emit(new)
        assert d.target == old and not d.preview.isVisible()
        QTest.mouseClick(d.cancel_button, Qt.LeftButton)
        assert not d.step and d.state is edited and paused() == frozen
        with patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Cancel) as ask:
            QTest.keyClick(d, Qt.Key_Escape)
            assert ask.called and d.isVisible() and d.history.current is edited
        with patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Discard):
            QTest.mouseClick(d.close_button, Qt.LeftButton)
        assert not d.isVisible()

    capture(w, "paused")
    if w.width() == 1024:
        modal(lambda: QTest.keyClick(w, Qt.Key_7, Qt.ControlModifier), inspect)
    else:
        modal(lambda: QTest.mouseClick(w.plate_button, Qt.LeftButton), inspect)
    wait(lambda: W.QApplication.activeModalWidget() is None)
    assert sim.stock_view.isVisible() and paused() == frozen
    capture(w, "returned")
    assert sim.fixture.body is None and sim.lib.isVisible()
    current=sim.library_path
    other=current.with_name("Langmuir.json" if library=="Copenhagen.tools" else "Copenhagen.tools")
    for path in (other,current):
        before=sim.study
        with patch.object(W.QFileDialog,"getOpenFileName",return_value=(str(path),"")) as picker:
            QTest.mouseClick(sim.lib,Qt.LeftButton)
            assert picker.called
        assert sim.study is not before and sim.source is body and sim.stock_view.study is sim.study
        assert sim.library.sha256==FILES[path.name][0] and sim.study.library is sim.library
        assert sim.study.simulated == 21
        near(sim.stock.covered, stock.covered)
        for first, second in zip(study.choices, sim.study.choices, strict=True):
            assert first.hole == second.hole
            if second.slot:
                if path.name == "Copenhagen.tools":
                    assert second.slot_offset_mm is None
                else:
                    near(second.slot_offset_mm, .4125)
        assert sim.current()==old and sim.slider.value()==old*1000+437
        assert footprint(sim.study.choices[sim.current()])==location
        assert sim.stock_view.index==old and sim.stock_view.fraction==.437
        assert (sim.stock_view._angle,sim.stock_view._tilt,sim.stock_view._zoom)==frozen[3:]
        assert not sim.timer.isActive() and not w.dirty
    capture(w, "reconnected")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plate", type=Path)
    parser.add_argument("libraries", type=Path)
    parser.add_argument("--views", type=Path)
    args = parser.parse_args()
    if args.views:
        assert not args.views.resolve().is_relative_to(ROOT)
        args.views.mkdir(mode=0o700)
    plate = args.plate.absolute()
    original = plate.read_bytes()
    assert "step:" + sha256(original).hexdigest() == PLATES[1][0]
    app = W.QApplication([])
    w = MainWindow(reader_python=Path(os.environ["QCAM_READER_PYTHON"]))
    try:
        w.show()
        for name in ("Copenhagen.tools", "Langmuir.json"):
            path = args.libraries.absolute() / name
            assert sha256(path.read_bytes()).hexdigest() == FILES[name][0]
            assert w.open_path(path)
            if not w.doc:
                assert w.open_path(plate, preview=True)
            wait(lambda: not w.job and w.simulation.active)
            for width, height in ((1024, 680), (1440, 900)):
                w.resize(width, height)
                w.activateWindow()
                wait(lambda: w.isActiveWindow() and w.plate_button.isVisible())
                assert (w.width(), w.height()) == (width, height)
                exercise(w, name, args.views)
                assert w.simulation.source.raw == original == plate.read_bytes()
                print("PASS", app.platformName(), name, width, height, flush=True)
            assert sha256(path.read_bytes()).hexdigest() == FILES[name][0]
    finally:
        w.close()
        app.processEvents()


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions")
    main()

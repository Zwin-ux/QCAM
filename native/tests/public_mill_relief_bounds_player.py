"""Exercise the opt-in Flower mold depth range with the offscreen native controls."""

import argparse
from contextlib import contextmanager
from hashlib import sha256
import os
from pathlib import Path
import runpy
from shutil import copyfile
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SIZES = ((1024, 680), (1440, 900))
FLOWER = Path("camotics/examples/flower_mold/flower_mold.nc")
BEAR = Path("camotics/examples/bear/bear.nc")
VCARVE = Path("camotics/examples/vcarve/vcarve.ngc")
PINS = {
    FLOWER: "145b29613e6cc0d4574a2db55ff2bd07d881ada9fa6bcb2557003b81911baebe",
    FLOWER.with_suffix(".camotics"): "7ee681f2c1030f6f1a926fb5427f20ebe23e8e78c8d21d4da8d9fb61012e7a27",
    BEAR: "43e8321cb74ffffa96564b2e85230d779d9b02de17bbdad233f7a19df1508940",
    BEAR.with_suffix(".camotics"): "f3279abd67594a8016a56ed6dc68d0cb90bd0ea2811ea43fdb40219d3855a7df",
    VCARVE: "5ea6646a9d7a3b173292f66cd37d4c8f99ba11b060c8795308998bd33a61236a",
    VCARVE.with_suffix(".camotics"): "741f199b1d0cc63accd92383fb326d87896db6c2ea8d2b46aedd4655eeb52156",
}
DEEP_CELL = (165, 81)
WIDE_CELL = (144, 33)
DEEP_READOUT = ("X 37.293 Y 16.441 mm", "Depth 9.23–9.24 mm", "Width ≤0.01 mm")
WIDE_READOUT = ("X 32.062 Y 4.444 mm", "Depth 1.45–6.35 mm", "Width ≤4.90 mm")
REMOVED = {
    80: "0–0", 81: "0–1", 82: "0–1", 3494: "2,799–3,075", 3495: "2,802–3,075",
    3496: "2,806–3,075", 5000: "4,277–4,569", 16557: "13,871–14,465",
    16558: "13,871–14,465", 16562: "13,871–14,465",
}


def verify_inputs(folder):
    for relative, digest in PINS.items():
        assert sha256((folder / relative).read_bytes()).hexdigest() == digest, relative


def require(actual, *phrases):
    text = " ".join(actual.casefold().split())
    for phrase in phrases:
        assert " ".join(phrase.casefold().split()) in text, (phrase, actual)


def exercise(app, folder, width, height, *, inputs=None, views=None):
    from PySide6.QtTest import QTest
    from shiboken6 import isValid
    from qcam_core import mill_project
    from qcam_native import mill_workspace
    from qcam_native.navigation import CommandDialog
    from qcam_native.qt_compat import Qt, QtCore as C, QtWidgets as W
    from qcam_native.recovery import DraftShelf
    from qcam_native.review_window import ReviewWindow
    from qcam_native.workspace import MainWindow

    recovery = Path.home() / str(width)
    main = MainWindow(reader_python=Path(os.environ["QCAM_READER_PYTHON"]),
                      recovery=DraftShelf(recovery / "Drafts").new())
    main.resize(width, height)
    main.show()
    owner = ReviewWindow(main)
    owner.setModal(True)
    owner.resize(width, height)
    owner.show()
    owner.activateWindow()
    m = owner.mill
    p, v = m.player, m.player.view
    review = folder / "flower-depth.millreview"
    source = folder / FLOWER.name
    companion = source.with_suffix(".camotics")

    def wait(predicate, reason, seconds=18):
        deadline = monotonic() + seconds
        while not predicate():
            assert monotonic() < deadline, f"{width}: timed out waiting for {reason}"
            QTest.qWait(10)

    def focus(widget):
        # Qt offscreen can require reactivation after a nested dialog.
        if not owner.isActiveWindow():
            owner.activateWindow()
            wait(owner.isActiveWindow, "owning window activation", 2)
        widget.setFocus(Qt.OtherFocusReason)
        wait(widget.hasFocus, widget.accessibleName() or "offscreen focus", 1.5)

    def click(widget):
        assert widget.isVisible() and widget.isEnabled(), widget.accessibleName()
        assert widget.visibleRegion().contains(widget.rect().center()), widget.accessibleName()
        QTest.mouseClick(widget, Qt.LeftButton)
        QTest.qWait(10)

    def fits(widget):
        assert widget.isVisible(), widget.accessibleName()
        assert owner.rect().contains(C.QRect(widget.mapTo(owner, C.QPoint()), widget.size()))
        assert widget.visibleRegion().boundingRect() == widget.rect(), widget.accessibleName()

    def panes(opened):
        for button, pane in ((p.left_button, p.left_side), (p.side_button, p.info)):
            if button.isChecked() != opened:
                click(button)
            assert pane.isVisible() == opened

    def capture(stem):
        QTest.qWait(20)
        assert (owner.width(), owner.height()) == (width, height)
        if views:
            target = views / f"{stem}-{width}.png"
            assert owner.grab().save(str(target)), target.name
            target.chmod(0o600)

    def modal(trigger, kind, inspect):
        visited, errors = [], []

        def observe():
            dialog = app.activeModalWidget()
            visited.append(dialog)
            try:
                assert isinstance(dialog, kind), (kind.__name__, type(dialog).__name__)
                assert QTest.qWaitForWindowActive(dialog, 2000), dialog.windowTitle()
                inspect(dialog)
            except BaseException as exc:
                errors.append(exc)
            finally:
                if isinstance(dialog, W.QDialog) and dialog is not owner and isValid(dialog) and dialog.isVisible():
                    dialog.reject()

        timer = C.QTimer(owner)
        timer.setSingleShot(True)
        timer.timeout.connect(observe)
        timer.start(60)
        try:
            trigger()
            wait(lambda: bool(visited), f"{kind.__name__} shown", 1.5)
            if errors:
                raise errors[0]
        finally:
            timer.stop()
            timer.deleteLater()

    def command(queries, *, run=False, keyboard=True, stale=None):
        focus(v if p.isVisible() else owner.commands)
        origin = owner.focusWidget()

        def inspect(dialog):
            wait(dialog.query.hasFocus, "initial Commands query focus", 2)
            assert app.focusWidget() is dialog.query
            for words, expected in queries.items():
                dialog.query.clear()
                QTest.keyClicks(dialog.query, words)
                hits = [dialog.entries[dialog.results.item(i).data(Qt.UserRole)][1]
                        for i in range(dialog.results.count())]
                assert hits == expected, (words, [button.text() for button in hits])
                assert all(button.isEnabled() and button.isVisibleTo(owner) for button in hits)
            if stale:
                stale()
            if run and not keyboard:
                current = dialog.results.currentItem()
                assert current is not None
                QTest.mouseClick(dialog.results.viewport(), Qt.LeftButton,
                                 pos=dialog.results.visualItemRect(current).center())
            else:
                QTest.keyClick(dialog.query, Qt.Key_Return if run else Qt.Key_Escape)
            assert not dialog.isVisible()

        trigger = (lambda: QTest.keyClick(origin, Qt.Key_K, Qt.ControlModifier)) if keyboard else (
            lambda: click(owner.commands))
        modal(trigger, CommandDialog, inspect)

    def no_command():
        assert not any(button in (p.depth_range, p.cancel_range) for _, button, _ in owner.actions_here())
        command({"depth range": [], "range": []}, keyboard=width == 1024)

    def pick(path):
        if m.pages.currentWidget() is not m.entry:
            click(m.program)
        with patch.object(W.QFileDialog, "getOpenFileName", return_value=(str(path), "")) as dialog:
            click(m.editor.open_button)
            assert dialog.call_count == 1

    def choose(combo, value):
        index = combo.findData(value)
        assert index >= 0 and combo.isEnabled()
        focus(combo)
        QTest.keyClick(combo, Qt.Key_Home)
        for _ in range(index):
            QTest.keyClick(combo, Qt.Key_Down)
        assert combo.currentData() == value

    def ready():
        wait(lambda: m.job is None, "current Mill work")
        assert m.study is p.study and m._current(m.study), m.editor.status.text()
        assert p.isVisible() and not p.timer.isActive()

    def display(name):
        click(p.display.buttons[name])
        assert p.display.buttons[name].isChecked() and p.display.currentData() == name

    def selected(number, kind=None):
        assert (p.index, p.line, p.track.value(), p.go_line.value()) == (number - 1, number, number - 1, number)
        event = p.events[p.index]
        assert (event.line, event.occurrence, event.leg) == (number, 1, 1)
        if kind:
            assert event.kind == kind
        require(p.position.text(), f"Event {number:,} / 16,562")
        if p.left_side.isVisible():
            assert p.lines.currentIndex().row() == number - 1
        return event

    def enter_line(number):
        edit = p.go_line.lineEdit()
        focus(p.go_line)
        p.go_line.selectAll()
        QTest.keyClicks(edit, str(number))
        QTest.keyClick(edit, Qt.Key_Return)

    def go(number, kind=None):
        enter_line(number)
        return selected(number, kind)

    def camera():
        return v.yaw, v.pitch, v.zoom, v.pan.x(), v.pan.y()

    def identity():
        session = m.editor.session
        return id(session), id(session.original), id(session.working), session.revision, id(p.run)

    def position():
        return p.index, p.line, p.track.value(), v.pin, camera()

    def cell_key(cell):
        col, row = cell
        return row * v.surface.result.columns + col

    def pin(cell, *, keyboard=False):
        key = cell_key(cell)
        assert not v.grab().isNull()
        # Use the extent of the existing center grid to locate the pointer.
        result = v.surface.result
        col, row = cell
        origin = result.stock.lo
        xy = origin[0] + (col + .5) * result.pitch_x, origin[1] + (row + .5) * result.pitch_y
        point = v._map((*xy, result.stock.hi[2])).toPoint()
        assert v.visibleRegion().contains(point) and v.surface.cell(v, C.QPointF(point)) == key, (
            cell, point, v.scale
        )
        if keyboard:
            focus(v)
            handle = owner.windowHandle()
            QTest.mouseMove(handle, v.mapTo(owner, v.rect().center()))
            QTest.mouseMove(handle, v.mapTo(owner, point))
            wait(lambda: v.surface.cell(v, v.probe_pos) == key, "offscreen cell hover", 1.5)
            QTest.keyClick(v, Qt.Key_P)
        else:
            QTest.mouseClick(v, Qt.LeftButton, pos=point)
        assert v.pin == key and p.info.isVisible()

    def pin_readout(cell, phrases):
        assert v.pin == cell_key(cell)
        assert p.probe.heading.text() == "PINNED CELL" and p.probe.isVisible()
        require(p.probe.text.text(), *phrases)
        require(p.probe.text.accessibleDescription(), *phrases, "below the blank top at the current event")

    def range_frame(number, kind="feed"):
        event = selected(number, kind)
        assert p.range_active and v.range_active and p.depth_range.isChecked()
        assert p.display.currentData() == "depth" and v.surface.mode == "range"
        assert v.accessibleName() == "Depth range width in XY" and camera()[:2] == (0., 90.)
        assert not v.cube.isVisible()
        assert v.surface.range_cursor.index == number - 1
        assert (m.study.pitch, v.surface.range_image.width(), v.surface.range_image.height()) == (250, 261, 260)
        wording = {"feed": "Modeled feed", "rapid": "Rapid excluded", "end": "End marker"}[kind]
        if number in (80, 16557):
            wording += " · Bounds unchanged"
        summary = f"Removed {REMOVED[number]} mm³ · ≤0.25 mm · L{number:,} · {wording}"
        assert p.scope.text() == p.scope.accessibleDescription() == summary
        require(p.info.removed.text(), "Removed range", f"{REMOVED[number]} mm³")
        require(p.info.material.text(), "261 × 260 cells", "Pitch ≤0.25 mm")
        require(p.material_basis.text(), "Modeled feeds · Ø1 mm flat")
        require(p.info.source.text(), "below the blank top", "rapids are excluded", "reach and clearance are unknown")
        assert v.feed_marker == (kind == "feed")
        return event

    def range_absent():
        assert not p.depth_range.isVisible() and not p.cancel_range.isVisible()
        assert not p.range_active and not v.range_active

    @contextmanager
    def hold_bounds(*, completed=False):
        """Gate an actual pinned build so cancellation and receipt order are repeatable."""
        original = mill_workspace.build_relief_bounds
        started, release, finished = Event(), Event(), Event()
        payload = []

        def held(study, raw, **kwargs):
            try:
                if completed:
                    payload.append((study, original(study, raw, **kwargs)))
                started.set()
                assert release.wait(18)
                if completed:
                    return payload[0][1]
                return original(study, raw, **kwargs)
            finally:
                finished.set()

        with patch.object(mill_workspace, "build_relief_bounds", held):
            try:
                yield started, payload
            finally:
                release.set()
                if started.is_set():
                    wait(finished.is_set, "released depth range worker")

    try:
        wait(owner.isActiveWindow, "offscreen review", 1.5)
        if inputs is None:
            assert not source.exists() and not companion.exists()
            with patch.object(W.QFileDialog, "getOpenFileName", return_value=(str(review), "")) as dialog:
                focus(m.editor.open_button)
                QTest.keyClick(m.editor.open_button, Qt.Key_O, Qt.ControlModifier | Qt.ShiftModifier)
                assert dialog.call_count == 1
            ready()
            loaded = mill_project.load(review)
            assert m.editor.source_path is None and m.embedded == loaded and m.files.capture() == loaded
            assert loaded.display == "depth" and (loaded.line, loaded.event, loaded.pitch) == (5000, 4999, 250)
            assert sha256(loaded.original).hexdigest() == sha256(loaded.working).hexdigest() == PINS[FLOWER]
            assert sha256(loaded.material).hexdigest() == PINS[FLOWER.with_suffix(".camotics")]
            selected(5000, "feed")
            assert not p.range_active and p.range_result is None and v.pin is None
            assert p.depth_range.isVisible() and p.depth_range.isEnabled()
            panes(True)
            capture("cold-depth")
            command({"depth range": [p.depth_range]}, run=True)
            ready()
            range_frame(5000)
            assert m.files.capture() == loaded
            capture("cold-recomputed-range")
            return

        range_absent()
        no_command()
        copyfile(inputs / FLOWER, source)
        copyfile(inputs / FLOWER.with_suffix(".camotics"), companion)
        pick(source)
        assert m.profile.currentData() == "project"
        choose(m.pitch, 500)
        with patch.object(mill_workspace, "build_relief_bounds", wraps=mill_workspace.build_relief_bounds) as build:
            click(m.run_button)
            ready()
            assert m.study.original is m.study.working and m.study.material == companion.read_bytes()
            assert m.study.pitch == 500 and len(p.events) == 16_562
            if p.display.currentData() != "path":
                display("path")
            range_absent()
            no_command()
            display("stock")
            range_absent()
            no_command()
            display("depth")
            choose(p.mode, "original")
            assert p.display.currentData() == "depth"
            range_absent()
            no_command()
            choose(p.mode, "working")
            panes(True)
            assert p.depth_range.isVisible() and p.depth_range.isEnabled()
            assert p.range_result is None and build.call_count == 0

        go(5000, "feed")
        captured_identity = identity()
        nominal = m.files.capture()
        coarse = v.surface
        assert (coarse.result.columns, coarse.result.rows) == (131, 130)
        click(p.cameras["XY"])
        pin((83, 40), keyboard=True)
        click(p.cameras["Iso"])
        focus(v)
        QTest.keyClick(v, Qt.Key_Equal)
        previous = position()
        assert previous[-1][:2] == (-32., 32.) and previous[-1][2] > 1.

        def round_trip_while_searching():
            # Deliver a selection change to the underlying control during the modal.
            p.go_line.setValue(5001)
            p.go_line.setValue(5000)
            assert p.depth_range.isVisible() and p.depth_range.isEnabled()

        command({"depth range": [p.depth_range]}, run=True, stale=round_trip_while_searching)
        assert m.job is None and p.range_result is None and position() == previous

        with hold_bounds() as (started, _):
            click(p.depth_range)
            wait(started.is_set, "range worker start")
            token = m.job
            assert token and not p.depth_range.isEnabled() and p.depth_range.isVisible()
            assert not p.range_active and p.range_result is None and v.surface is coarse
            assert p.cancel_range.isEnabled() and not p.finer.isEnabled()
            require(p.range_message.text(), "Calculating depth range…")
            fits(p.cancel_range)
            assert position() == previous
            capture("calculating-range")
            command({"depth range": [], "range": [p.cancel_range]})
            assert m.job is token and not token.is_set(), "Commands Escape must close only Commands"
            focus(v)
            QTest.keyClick(v, Qt.Key_Escape)
            assert token.is_set() and m.job is None
            assert p.depth_range.hasFocus(), "Escape must return offscreen focus to Depth range"
            require(p.range_message.text(), "Depth range cancelled")
        assert not p.cancel_range.isVisible() and p.range_result is None and position() == previous
        assert m.files.capture() == nominal and identity() == captured_identity
        capture("cancelled-range")

        with hold_bounds() as (started, _):
            click(p.depth_range)
            wait(started.is_set, "second range worker start")
            token = m.job
            click(p.cancel_range)
            assert token.is_set() and m.job is None and position() == previous

        with hold_bounds(completed=True) as (computed, pending):
            click(p.depth_range)
            token = m.job
            wait(computed.is_set, "completed and held range payload")
            display("stock")
            assert token.is_set() and m.job is None
            range_absent()
            display("depth")
            # In addition to normal worker cancellation, exercise a real receipt
            # arriving after its token was retired and the same view reopened.
            m.range_finished.emit(token, pending[0], "")
            assert p.range_result is None and m.job is None and position() == previous
        assert identity() == captured_identity

        with hold_bounds(completed=True) as (computed, _):
            command({"depth range": [p.depth_range], "range": [p.depth_range]}, run=True, keyboard=width == 1024)
            assert m.job is not None
            go(5001, "feed")
            source_focus = owner.focusWidget()
            assert source_focus in (p.go_line, p.go_line.lineEdit())
            wait(computed.is_set, "range success held before publication")
            assert not p.range_active and v.surface is coarse
        ready()
        selected(5001, "feed")
        assert p.range_active and v.surface.range_cursor.index == 5000 and source_focus.hasFocus()
        assert v.pin == cell_key((83, 40)) and camera()[:2] == (0., 90.)
        click(p.depth_range)
        assert not p.range_active and camera() == previous[-1] and v.surface.cursor.index == 5000
        go(5000, "feed")
        assert m.files.capture() == nominal and identity() == captured_identity

        click(p.cameras["XY"])
        click(p.cameras["Fit"])
        cached = p.range_result
        click(p.depth_range)
        assert p.range_active and p.range_result is cached and m.job is None
        active_pose = camera()
        require(p.finer.text(), "Refine to 0.25 mm")
        click(p.finer)
        ready()
        range_frame(5000)
        assert v.surface is not coarse and p.range_result is not cached and m.study.removal is v.surface.result
        assert camera() == active_pose and identity() == captured_identity
        # Y lands on an exact new-cell boundary, owned by the higher row.
        assert v.pin == cell_key((166, 81))
        focus(v)
        QTest.keyClick(v, Qt.Key_Left, Qt.ShiftModifier)
        pin_readout(DEEP_CELL, DEEP_READOUT)
        require(p.info.remaining.text(), "Remaining range", "37,469–37,761 mm³")
        assert p.info.horizontalScrollBar().maximum() == 0
        assert v.surface.range_image.pixelIndex(*DEEP_CELL) == 1

        before = position()
        click(p.depth_range)
        assert position() == before and not p.range_active
        capture("nominal-depth")
        click(p.depth_range)
        range_frame(5000)
        assert position() == before
        pin_readout(DEEP_CELL, DEEP_READOUT)
        for widget in (p.depth_range, p.material_basis, p.position, p.scope, p.track, p.go_line, v):
            fits(widget)
        capture("depth-range-deep-pin")

        for name in ("Iso", "XZ", "YZ"):
            assert not p.cameras[name].isEnabled()
        assert p.cameras["XY"].isChecked() and p.cameras["Fit"].isEnabled()
        assert not p.this_feed.isVisible() and not p.cut_steps.isVisible()
        assert all(not button.isVisible() for button in p.probe.buttons.values())
        command({"this feed": [], "sample previous": [], "camera iso": [], "camera xz": [], "camera yz": []})
        focus(v)
        for key in (Qt.Key_1, Qt.Key_3, Qt.Key_4, Qt.Key_Comma, Qt.Key_Period,
                    Qt.Key_BracketLeft, Qt.Key_BracketRight):
            QTest.keyClick(v, key)
            assert position() == before
        QTest.keyClick(v, Qt.Key_Home)
        assert camera() == active_pose

        panes(False)
        assert v.width() >= 640
        capture("depth-range-panes-closed")
        for target in (1189, 1190, width):
            owner.resize(target, height)
            QTest.qWait(25)
            assert owner.width() == target and owner.commands.text().startswith("Commands") == (target >= 1190)
            assert position() == before
            fits(p.depth_range)
        panes(True)
        assert position() == before

        old_study, old_surface, old_bounds = m.study, v.surface, p.range_result
        old_intervals = old_surface.range_cursor.removed_mm3, old_surface.range_cursor.remaining_mm3
        with hold_bounds() as (started, _):
            click(p.finer)
            wait(started.is_set, "fine center grid built while old range remains visible")
            token = m.job
            assert p.refining and p.finer.text() == "Cancel refinement"
            require(p.range_message.text(), "Refining depth range…")
            assert m.study is old_study and v.surface is old_surface and p.range_result is old_bounds
            assert position() == before and not p.depth_range.isEnabled()
            capture("refining-range")
            click(p.finer)
            assert token.is_set() and m.job is None and not p.refining
        assert m.study is old_study and v.surface is old_surface and p.range_result is old_bounds
        assert (old_surface.range_cursor.removed_mm3, old_surface.range_cursor.remaining_mm3) == old_intervals
        assert position() == before
        require(p.range_message.text(), "Refinement cancelled", "Previous depth range retained")
        capture("cancelled-refinement")

        go(80)
        range_frame(80)
        assert v.surface.range_cursor.removed_mm3 == (0., 0.)
        assert v.surface.range_image.pixelIndex(*WIDE_CELL) == 0
        focus(v)
        QTest.keyClick(v, Qt.Key_Right)
        range_frame(81)
        first = v.surface.range_cursor.removed_mm3
        assert .035 < first[0] < .05221 < first[1] < .073
        QTest.keyClick(v, Qt.Key_Right)
        range_frame(82)
        second = v.surface.range_cursor.removed_mm3
        assert .158 < second[0] < .217 < second[1] < .278
        QTest.keyClick(v, Qt.Key_Left)
        range_frame(81)
        assert v.surface.range_cursor.removed_mm3 == first

        go(3494)
        range_frame(3494)
        lower_before = v.surface.range_cursor.removed_mm3[0]
        focus(v)
        QTest.keyClick(v, Qt.Key_Right)
        falling = range_frame(3495)
        falling_interval = v.surface.range_cursor.removed_mm3
        assert falling.start_mm[2] > falling.end_mm[2] and falling_interval[0] > lower_before
        QTest.keyClick(v, Qt.Key_Right)
        rising = range_frame(3496)
        rising_interval = v.surface.range_cursor.removed_mm3
        assert rising.start_mm == falling.end_mm and rising.end_mm[2] > rising.start_mm[2]
        assert rising_interval[0] > falling_interval[0] and rising_interval[1] > falling_interval[1]
        capture("depth-range-reversal")
        QTest.keyClick(v, Qt.Key_Left)
        range_frame(3495)
        assert v.surface.range_cursor.removed_mm3 == falling_interval
        pin_readout(DEEP_CELL, DEEP_READOUT)

        # A failed raster allocation rolls back the whole active seek.
        before_seek = position()
        previous_image = old_surface.range_image
        previous_mask = old_surface.range_cursor.width_mask()
        with patch.object(type(old_surface), "_width_image", side_effect=MemoryError) as allocate:
            enter_line(5000)
            assert allocate.call_count == 1
        range_frame(3495)
        assert position() == before_seek and m.study is old_study and p.range_result is old_bounds
        assert old_surface.range_image is previous_image
        assert old_surface.range_cursor.width_mask() == previous_mask
        assert old_surface.range_cursor.removed_mm3 == falling_interval
        require(p.range_message.text(), "Previous event retained")
        go(5000)
        range_frame(5000)
        assert old_surface.range_cursor.width_mask() != previous_mask

        # Cached bounds must still allocate before replacing ordinary Depth at a new event.
        click(p.depth_range)
        go(3495)
        ordinary = position()
        before_depth_draw = old_surface.cursor.index
        with patch.object(type(old_surface), "_width_image", side_effect=MemoryError) as allocate:
            click(p.depth_range)
            assert allocate.call_count == 1
        selected(3495, "feed")
        assert not p.range_active and not p.depth_range.isChecked() and v.surface.mode == "depth"
        assert position() == ordinary and m.study is old_study and v.surface is old_surface
        assert old_surface.cursor.index == before_depth_draw and p.range_result is old_bounds
        require(p.range_message.text(), "Previous view retained")
        click(p.depth_range)
        range_frame(3495)
        pin_readout(DEEP_CELL, DEEP_READOUT)

        go(16557)
        range_frame(16557)
        final_interval = v.surface.range_cursor.removed_mm3
        click(p.next)
        range_frame(16558, "rapid")
        assert v.surface.range_cursor.removed_mm3 == final_interval
        capture("depth-range-excluded-rapid")
        focus(p.track)
        QTest.keyClick(p.track, Qt.Key_End)
        range_frame(16562, "end")
        assert v.surface.range_cursor.removed_mm3 == final_interval
        pin(WIDE_CELL)
        range_frame(16562, "end")
        pin_readout(WIDE_CELL, WIDE_READOUT)
        assert v.surface.range_image.pixelIndex(*WIDE_CELL) > 100
        capture("depth-range-final-wide-pin")
        focus(v)
        QTest.keyClick(v, Qt.Key_Backspace)
        assert v.pin is None and not p.probe.isVisible()
        range_frame(16562, "end")

        go(5000)
        pin(DEEP_CELL)
        range_frame(5000)
        pin_readout(DEEP_CELL, DEEP_READOUT)
        saved = m.files.capture()
        assert (saved.display, saved.page, saved.line, saved.event, saved.pitch) == ("depth", "working", 5000, 4999, 250)
        assert saved.original == saved.working == source.read_bytes() and saved.material == companion.read_bytes()
        assert identity() == captured_identity

        def approve(dialog):
            require(dialog.informativeText(), "Working line 5,000", "Event 5,000")
            click(dialog.button(W.QMessageBox.Save))

        with patch.object(W.QFileDialog, "getSaveFileName", return_value=(str(review), "")) as dialog:
            focus(v)
            modal(lambda: QTest.keyClick(v, Qt.Key_S, Qt.ControlModifier), W.QMessageBox, approve)
            assert dialog.call_count == 1
        assert mill_project.load(review) == saved
        assert p.range_active and p.range_result is old_bounds

        click(m.program)
        range_absent()
        no_command()
        click(m.review)
        ready()
        assert p.display.currentData() == "depth" and not p.range_active
        selected(5000, "feed")
        for relative, shape in ((VCARVE, "conical"), (BEAR, "ballnose")):
            pick(inputs / relative)
            if relative == BEAR:
                choose(m.pitch, 500)
            click(m.run_button)
            ready()
            display("depth")
            assert m.study.material and v.surface and v.surface.stock.shape == shape
            if relative == BEAR:
                assert m.study.pitch == 500 and m.study.original is m.study.working
                assert p.depth_range.isVisible() and p.depth_range.isEnabled()
                assert not p.depth_range.isChecked() and p.range_result is None
                command({"depth range": [p.depth_range], "range": [p.depth_range], "cancel range": []},
                        keyboard=width == 1024)
            else:
                range_absent()
                no_command()
        assert source.read_bytes() == saved.original and companion.read_bytes() == saved.material
        source.unlink()
        companion.unlink()
    finally:
        m.cancel()
        owner.hide()
        owner.deleteLater()
        main.hide()
        main.deleteLater()
        C.QCoreApplication.sendPostedEvents(None, C.QEvent.Type.DeferredDelete)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("mill_folder", type=Path, metavar="MILL_FOLDER")
    parser.add_argument("--views", type=Path, metavar="NEW_DIR")
    parser.add_argument("--cold-root", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    assert os.environ.get("QT_QPA_PLATFORM") == "offscreen", "Use tools/quiet_check.py"
    inputs = args.mill_folder.resolve(strict=True)
    views = args.views.resolve() if args.views else None
    cold = args.cold_root
    if views:
        assert not views.is_relative_to(ROOT) and not views.is_relative_to(inputs)
    if cold is None:
        assert Path.home().name.startswith("qcam-check-")
        verify_inputs(inputs)
        if views:
            views.mkdir(mode=0o700)
    else:
        assert cold.resolve(strict=True) == cold and cold.name.startswith("qcam-depth-range-")
        assert Path.home().resolve() == cold / "cold-home"
        assert views is None or views.is_dir()

    runpy.run_path(str(ROOT / "launch.py"))["verify"]()
    sys.path.insert(0, str(ROOT))
    from qcam_native.qt_compat import QtWidgets as W

    app = W.QApplication([])
    assert app.platformName() == "offscreen"
    try:
        if cold is not None:
            for width, height in SIZES:
                exercise(app, cold / str(width), width, height, views=views)
            return
        with TemporaryDirectory(prefix="qcam-depth-range-") as temporary:
            scratch = Path(temporary).resolve()
            for width, height in SIZES:
                folder = scratch / str(width)
                folder.mkdir(mode=0o700)
                exercise(app, folder, width, height, inputs=inputs, views=views)
            home = scratch / "cold-home"
            home.mkdir(mode=0o700)
            env = dict(os.environ, HOME=str(home), TMPDIR=str(home), XDG_DATA_HOME=str(home),
                       XDG_CACHE_HOME=str(home), XDG_CONFIG_HOME=str(home))
            command = [sys.executable, "-IB", str(Path(__file__).resolve()), str(inputs),
                       "--cold-root", str(scratch)]
            if views:
                command += ["--views", str(views)]
            subprocess.run(command, cwd=ROOT, env=env, check=True, stdin=subprocess.DEVNULL, timeout=90)
    finally:
        app.quit()
        if cold is None:
            verify_inputs(inputs)

    for width, _ in SIZES:
        print(f"PASS offscreen depth range {width}", flush=True)


if __name__ == "__main__":
    main()

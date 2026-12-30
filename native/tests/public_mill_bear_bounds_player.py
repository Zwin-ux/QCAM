"""Exercise paired Bear ballnose depth ranges through the native controls."""

import argparse
from contextlib import contextmanager
from dataclasses import replace
from hashlib import sha256
import os
from pathlib import Path
import re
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
BEAR = Path("camotics/examples/bear/bear.nc")
COMPANION = BEAR.with_suffix(".camotics")
PINS = {
    BEAR: "43e8321cb74ffffa96564b2e85230d779d9b02de17bbdad233f7a19df1508940",
    COMPANION: "f3279abd67594a8016a56ed6dc68d0cb90bd0ea2811ea43fdb40219d3855a7df",
}
TARGET = 7582
COARSE_PIN = (80, 60)
FINE_PIN = (161, 121)
WIDE_PIN = (0, 126)
# Outward integer endpoints from the frozen arithmetic study, in mm³.
COARSE_TARGET = ("31,792–33,335", "94,665–96,208")
FINE_TARGET = ("32,103–32,850", "95,150–95,897")
COARSE_FINAL = ("87,112–89,181", "38,819–40,888")
FINE_FINAL = ("87,771–88,736", "39,264–40,229")
FULL_BLANK = ("0–0", "128,000–128,000")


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
    from qcam_native import mill_surface, mill_workspace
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
    review = folder / "bear-depth.millreview"
    source = folder / BEAR.name
    companion = source.with_suffix(".camotics")

    def wait(predicate, reason, seconds=35):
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

    def ready(seconds=35):
        wait(lambda: m.job is None, "current Mill work", seconds)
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
        require(p.position.text(), f"Event {number:,} / 15,163")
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
        return (id(session), id(session.original), id(session.working), session.revision, id(p.run),
                m.study.material, m.study.mode)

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
        # A fitted compact plot can show less than one screen pixel per
        # fine cell. Land on the nearest hittable neighbor, then use the
        # same Shift+arrow steps available to a reviewer. Never substitute
        # that neighbor for the requested numerical reading.
        def hit(position):
            if v.visibleRegion().contains(position):
                return v.surface.cell(v, C.QPointF(position))
            return None

        landed = hit(point)
        if landed != key:
            assert min(result.pitch_x, result.pitch_y) * v.scale <= 1, (cell, point, v.scale)
            choices = []
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    nearby = point + C.QPoint(dx, dy)
                    candidate = hit(nearby)
                    if candidate is not None:
                        i, j = candidate % result.columns, candidate // result.columns
                        choices.append((abs(i-col) + abs(j-row), candidate, nearby))
            assert choices, (cell, point, v.scale)
            distance, landed, point = min(choices, key=lambda choice: choice[0])
            assert distance <= 2, (cell, point, v.scale, landed)
        if keyboard:
            focus(v)
            handle = owner.windowHandle()
            QTest.mouseMove(handle, v.mapTo(owner, v.rect().center()))
            QTest.mouseMove(handle, v.mapTo(owner, point))
            wait(lambda: v.surface.cell(v, v.probe_pos) == landed, "offscreen cell hover", 1.5)
            QTest.keyClick(v, Qt.Key_P)
        else:
            QTest.mouseClick(v, Qt.LeftButton, pos=point)
        assert v.pin == landed
        if landed != key:
            focus(v)
            assert (v.yaw, v.pitch) == (0., 90.)
            x, y = landed % result.columns, landed // result.columns
            for delta, minus, plus in ((col-x, Qt.Key_Left, Qt.Key_Right), (row-y, Qt.Key_Down, Qt.Key_Up)):
                for _ in range(abs(delta)):
                    QTest.keyClick(v, minus if delta < 0 else plus, Qt.ShiftModifier)
        assert v.pin == key and p.info.isVisible()

    def pin_readout(cell, phrases):
        assert v.pin == cell_key(cell)
        assert p.probe.heading.text() == "PINNED CELL" and p.probe.isVisible()
        require(p.probe.text.text(), *phrases)
        require(p.probe.text.accessibleDescription(), *phrases, "below the blank top at the current event")


    def range_frame(number, intervals=None, *, kind="feed", changed=True, pitch=250):
        event = selected(number, kind)
        assert p.range_active and v.range_active and p.depth_range.isChecked()
        assert p.display.currentData() == "depth" and v.surface.mode == "range"
        assert v.accessibleName() == "Depth range width in XY" and camera()[:2] == (0., 90.)
        assert not v.cube.isVisible()
        surface = v.surface
        cursor = surface.range_cursor
        size = 80_000 // pitch
        assert (m.study.pitch, surface.range_image.width(), surface.range_image.height()) == (pitch, size, size)
        assert m.study is p.study and m.study.removal is surface.result
        assert surface.range_result.review is p.run.review and surface.range_result.width_ceiling_mm == 1.0
        assert cursor.index == number - 1 and cursor.event_changed == changed
        pitch_label = f"≤{pitch / 1000:g} mm"
        wording = {"feed": "Modeled feed", "rapid": "Rapid excluded", "state": "State change",
                   "end": "End marker"}[kind]
        if kind == "feed" and not changed:
            wording += " · Bounds unchanged"
        summary = p.scope.text()
        assert summary == p.scope.accessibleDescription()
        assert summary.endswith(f" mm³ · {pitch_label} · L{number:,} · {wording}"), summary
        if intervals is not None:
            removed, remaining = intervals
            # The initial rapid is the sole warning stop in this original.
            warning = "Unknown approach    ·    " if number == 5 else ""
            assert summary == f"{warning}Removed {removed} mm³ · {pitch_label} · L{number:,} · {wording}", summary
            require(p.info.removed.text(), "Removed range", f"{removed} mm³")
            require(p.info.remaining.text(), "Remaining range", f"{remaining} mm³")
        require(p.info.material.text(), f"{size} × {size} cells", f"Pitch {pitch_label}")
        require(p.material_basis.text(), "Modeled feeds · Ø3.175 mm ballnose")
        require(p.info.source.text(), "ideal upright ballnose", "below the blank top", "rapids are excluded",
                "reach and clearance are unknown", "Widths of 1 mm or more share the end color")
        assert v.feed_marker == (kind == "feed")
        return event

    def range_absent():
        assert not p.depth_range.isVisible() and not p.cancel_range.isVisible()
        assert not p.range_active and not v.range_active

    def intervals_now():
        cursor = v.surface.range_cursor
        return cursor.removed_mm3, cursor.remaining_mm3

    def nudge_and_return():
        number = p.line
        p.go_line.setValue(number + 1)
        selected(number + 1, "feed")
        p.go_line.setValue(number)
        selected(number, "feed")

    @contextmanager
    def hold_bounds(*, completed=False):
        """Keep the real worker in flight at a chosen point for each cancellation check."""
        original = mill_workspace.build_relief_bounds
        started, release, finished = Event(), Event(), Event()
        payload = []

        def held(study, raw, **kwargs):
            try:
                if completed:
                    payload.append((study, original(study, raw, **kwargs)))
                started.set()
                assert release.wait(35)
                return payload[0][1] if completed else original(study, raw, **kwargs)
            finally:
                finished.set()

        with patch.object(mill_workspace, "build_relief_bounds", held):
            try:
                yield started, payload
            finally:
                release.set()
                if started.is_set():
                    wait(finished.is_set, "released range worker")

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
            assert (loaded.display, loaded.page, loaded.line, loaded.event, loaded.pitch) == (
                "depth", "working", TARGET, TARGET - 1, 250)
            assert sha256(loaded.original).hexdigest() == sha256(loaded.working).hexdigest() == PINS[BEAR]
            assert sha256(loaded.material).hexdigest() == PINS[COMPANION]
            selected(TARGET, "feed")
            assert not p.range_active and p.range_result is None and v.pin is None
            assert p.depth_range.isVisible() and p.depth_range.isEnabled()
            panes(True)
            capture("cold-depth")
            command({"depth range": [p.depth_range]}, run=True)
            ready()
            range_frame(TARGET, FINE_TARGET)
            assert m.files.capture() == loaded and v.pin is None
            capture("cold-recomputed-range")
            return

        range_absent()
        no_command()
        copyfile(inputs / BEAR, source)
        copyfile(inputs / COMPANION, companion)
        pick(source)
        assert m.profile.currentData() == "project"
        choose(m.pitch, 500)
        with patch.object(mill_workspace, "build_relief_bounds", wraps=mill_workspace.build_relief_bounds) as build:
            click(m.run_button)
            ready()
            assert m.study.original is m.study.working and m.study.material == companion.read_bytes()
            assert m.study.pitch == 500 and m.study.removal.stock.shape == "ballnose" and len(p.events) == 15_163
            for name in ("path", "stock"):
                if p.display.currentData() != name:
                    display(name)
                range_absent()
                no_command()
            display("depth")
            choose(p.mode, "original")
            range_absent()
            no_command()
            choose(p.mode, "working")
            assert build.call_count == 0 and p.range_result is None

        panes(True)
        go(TARGET, "feed")
        require(m.title.text(), "Bear relief")
        captured_identity = identity()
        nominal = m.files.capture()
        coarse = v.surface
        assert (coarse.result.columns, coarse.result.rows) == (160, 160)
        click(p.cameras["XY"])
        pin(COARSE_PIN, keyboard=True)
        click(p.cameras["Iso"])
        focus(v)
        QTest.keyClick(v, Qt.Key_Equal)
        center = v.rect().center()
        moved = center + C.QPoint(19, 12)
        QTest.mousePress(v, Qt.LeftButton, Qt.ShiftModifier, center)
        QTest.mouseMove(v, moved)
        QTest.mouseRelease(v, Qt.LeftButton, Qt.ShiftModifier, moved)
        previous = position()
        assert previous[-1][:2] == (-32., 32.) and previous[-1][2] > 1.
        assert previous[-1][3:] != (0., 0.)

        command({"depth range": [p.depth_range], "range": [p.depth_range]}, run=True, stale=nudge_and_return)
        assert m.job is None and p.range_result is None and position() == previous

        with hold_bounds() as (started, _):
            click(p.depth_range)
            wait(started.is_set, "range worker start")
            token = m.job
            assert token and p.depth_range.isVisible() and not p.depth_range.isEnabled()
            assert not p.range_active and p.range_result is None and v.surface is coarse
            assert p.cancel_range.isEnabled() and not p.finer.isEnabled() and not p.timer.isActive()
            require(p.range_message.text(), "Calculating depth range…")
            fits(p.cancel_range)
            assert position() == previous
            capture("calculating-range")
            command({"depth range": [], "range": [p.cancel_range], "cancel range": [p.cancel_range], "refine": []})
            assert m.job is token and not token.is_set(), "Commands Escape must close only Commands"
            focus(v)
            QTest.keyClick(v, Qt.Key_Escape)
            assert token.is_set() and m.job is None
            assert p.depth_range.hasFocus(), "Escape must return offscreen focus to Depth range"
            require(p.range_message.text(), "Depth range cancelled")
        assert m.files.capture() == nominal and identity() == captured_identity and position() == previous

        with hold_bounds(completed=True) as (computed, pending):
            command({"depth range": [p.depth_range], "range": [p.depth_range]}, run=True, keyboard=width == 1024)
            token = m.job
            wait(computed.is_set, "completed Bear range held before delivery")
            command({"cancel range": [p.cancel_range]}, run=True, stale=nudge_and_return)
            assert m.job is token and not token.is_set()
            display("stock")
            assert token.is_set() and m.job is None
            range_absent()
            display("depth")
            m.range_finished.emit(token, pending[0], "")
            assert p.range_result is None and m.job is None and position() == previous
            accepted, result = pending[0]

        for malformed in (replace(result, engine="mill-relief-depth-range-1"),
                          replace(result, metadata_sha256=PINS[BEAR]),
                          replace(result, columns=159)):
            with hold_bounds() as (started, _):
                click(p.depth_range)
                wait(started.is_set, "pending Bear range before bad receipt")
                m.range_finished.emit(m.job, (accepted, malformed), "")
                assert m.job is None and p.range_result is None and not p.range_active
                assert v.surface is coarse and position() == previous
                require(p.range_message.text(), "Previous view retained")

        with hold_bounds(completed=True) as (computed, _):
            focus(p.depth_range)
            QTest.keyClick(p.depth_range, Qt.Key_Backtab)
            origin = owner.focusWidget()
            assert origin is not None and origin is not p.depth_range
            QTest.keyClick(origin, Qt.Key_Tab)
            assert p.depth_range.hasFocus(), "Tab must reach Depth range offscreen"
            QTest.keyClick(p.depth_range, Qt.Key_Space)
            assert m.job is not None
            go(TARGET + 1, "feed")
            source_focus = owner.focusWidget()
            assert source_focus in (p.go_line, p.go_line.lineEdit())
            wait(computed.is_set, "success held while scrubbing")
            assert not p.range_active and v.surface is coarse
        ready()
        range_frame(TARGET + 1, pitch=500)
        assert source_focus.hasFocus(), "Late delivery changed the new offscreen focus"
        assert v.pin == cell_key(COARSE_PIN)
        click(p.depth_range)
        assert not p.range_active and camera() == previous[-1] and v.surface.cursor.index == TARGET
        go(TARGET, "feed")
        assert m.files.capture() == nominal and identity() == captured_identity

        click(p.cameras["XY"])
        click(p.cameras["Fit"])
        click(p.depth_range)
        range_frame(TARGET, COARSE_TARGET, pitch=500)
        assert m.job is None and v.pin == cell_key(COARSE_PIN)
        active_pose, before = camera(), position()
        old_bounds = p.range_result
        require(p.finer.text(), "Refine to 0.25 mm")
        command({"refine": [p.finer]}, run=True, stale=nudge_and_return)
        assert m.job is None and p.range_result is old_bounds and position() == before

        with hold_bounds(completed=True) as (computed, pending):
            command({"refine": [p.finer]}, run=True)
            token = m.job
            wait(computed.is_set, "fine grid and bounds held before publication")
            assert token and p.refining and p.finer.text() == "Cancel refinement"
            assert not p.depth_range.isEnabled() and not p.cancel_range.isVisible()
            assert v.surface is coarse and p.range_result is old_bounds and position() == before
            require(p.range_message.text(), "Refining depth range…")
            capture("refining-range")
            command({"range": [], "cancel refinement": [p.finer]}, run=True, stale=nudge_and_return)
            assert m.job is token and not token.is_set()
            command({"cancel refinement": [p.finer]}, run=True)
            assert token.is_set() and m.job is None and not p.refining
            m.range_finished.emit(token, pending[0], "")
            assert v.surface is coarse and p.range_result is old_bounds and position() == before
            assert m.files.capture() == nominal and identity() == captured_identity
            require(p.range_message.text(), "Refinement cancelled", "Previous depth range retained")

        go(15158, "feed")
        range_frame(15158, COARSE_FINAL, pitch=500)
        coarse_final = intervals_now()[0]
        go(TARGET, "feed")
        click(p.finer)
        ready()
        range_frame(TARGET, FINE_TARGET)
        assert v.surface is not coarse and p.range_result is not old_bounds
        assert camera() == active_pose and identity() == captured_identity
        assert v.pin == cell_key(FINE_PIN), "The old center lies on both finer boundaries"

        fine, fine_study, fine_bounds = v.surface, m.study, p.range_result
        refine_limit = position()
        assert p.finer.isVisible() and not p.finer.isEnabled()
        assert p.finer.text() == "Finest range" and p.finer.accessibleName() == "Finest range"
        require(p.finer.accessibleDescription(), "Turn off Depth range", "0.125 mm")
        command({"finest range": [], "refine": [], "cancel refinement": [], "range": [p.depth_range]})
        m.refine_grid()
        assert m.job is None and v.surface is fine and p.range_result is fine_bounds and position() == refine_limit
        assert p.info.horizontalScrollBar().maximum() == 0
        narrow = ("X 40.375 Y 30.375 mm", "Depth 7.73–7.76 mm", "Width ≤0.03 mm")
        pin_readout(FINE_PIN, narrow)
        assert 0 < fine.range_image.pixelIndex(*FINE_PIN) < 255

        # The two captures share one grid, selection, fit and pin.
        matched = position()
        click(p.depth_range)
        assert position() == matched and not p.range_active and fine.mode == "depth"
        capture("nominal-depth")
        click(p.depth_range)
        range_frame(TARGET, FINE_TARGET)
        assert position() == matched and v.surface is fine
        with patch.object(mill_surface, "_label", wraps=mill_surface._label) as paint_label:
            assert not v.grab().isNull()
        labels = [call.args[1] for call in paint_label.call_args_list]
        assert "Depth range width" in labels and "0–1+ mm" in labels, labels
        for widget in (p.depth_range, p.material_basis, p.position, p.scope, p.track, p.go_line, v):
            fits(widget)
        require(p.scope.visible_text(), "Removed 32,103–32,850 mm³", "≤0.25 mm")
        pin_readout(FINE_PIN, narrow)
        capture("depth-range-narrow-pin")

        pin(WIDE_PIN)
        assert fine.range_image.pixelIndex(*WIDE_PIN) == 255
        pin_readout(WIDE_PIN, ("X 0.125 Y 31.625 mm", "Depth", "Width"))
        lo, hi = fine.range_cursor.depth_mm(cell_key(WIDE_PIN))
        match = re.search(r"Width ≤([\d.]+) mm", p.probe.text.text())
        assert match and 16 < hi - lo <= float(match[1]) <= hi - lo + .010000001
        capture("depth-range-saturated-pin")
        focus(v)
        QTest.keyClick(v, Qt.Key_Backspace)
        assert v.pin is None and not p.probe.isVisible()
        pin(FINE_PIN, keyboard=True)
        focus(v)
        QTest.keyClick(v, Qt.Key_Left, Qt.ShiftModifier)
        assert v.pin == cell_key((160, 121))
        QTest.keyClick(v, Qt.Key_Right, Qt.ShiftModifier)
        assert position() == matched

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
            assert position() == matched
        QTest.keyClick(v, Qt.Key_Equal)
        assert camera()[2] > active_pose[2]
        QTest.keyClick(v, Qt.Key_Home)
        assert position() == matched

        panes(False)
        capture("depth-range-panes-closed")
        assert v.width() >= 640
        require(p.scope.visible_text(), "Removed 32,103–32,850 mm³", "≤0.25 mm")
        click(p.depth_range)
        assert position() == matched
        capture("nominal-depth-panes-closed")
        click(p.depth_range)
        for target in (1079, 1080, 1189, 1190, width):
            owner.resize(target, height)
            QTest.qWait(25)
            assert owner.width() == target and owner.commands.text().startswith("Commands") == (target >= 1190)
            assert bool(owner.close_button.text()) == (target >= 1190)
            assert m.review.text() == ("Path review" if target >= 1080 else "Path")
            assert position() == matched
            fits(p.depth_range)
        panes(True)
        assert position() == matched

        for number in range(1, 7):
            go(number)
            event = range_frame(number, FULL_BLANK, kind="state" if number <= 4 else "rapid", changed=False)
            if number == 4:
                assert event.start_mm is None and event.end_mm is None
            assert not any(fine.range_cursor.width_mask())
        require(p.info.remaining.accessibleDescription(), "128,000–128,000 cubic millimeters")
        assert p.info.remaining.fontMetrics().horizontalAdvance("128,000–128,000 mm³") <= p.info.remaining.width()
        capture("depth-range-before-feed")
        focus(v)
        QTest.keyClick(v, Qt.Key_Right)
        range_frame(7, ("27–42", "127,958–127,973"))
        first = intervals_now()
        assert first[0][0] < 33.38362 < first[0][1]
        assert fine.range_cursor.depth_mm(0)[0] > 0
        assert fine.range_cursor.depth_mm(320 * 320 - 1) == (0., 0.)
        QTest.keyClick(v, Qt.Key_Left)
        range_frame(6, FULL_BLANK, kind="rapid", changed=False)
        assert fine.range_cursor.depth_mm(0) == (0., 0.)
        QTest.keyClick(v, Qt.Key_Right)
        range_frame(7, ("27–42", "127,958–127,973"))
        assert intervals_now() == first

        for number in (561, 820):
            go(number - 1, "feed")
            range_frame(number - 1)
            before_no_change, mask = intervals_now(), fine.range_cursor.width_mask()
            focus(v)
            QTest.keyClick(v, Qt.Key_Right)
            range_frame(number, changed=False)
            assert intervals_now() == before_no_change and fine.range_cursor.width_mask() == mask
            QTest.keyClick(v, Qt.Key_Right)
            range_frame(number + 1)
            assert intervals_now() != before_no_change
            QTest.keyClick(v, Qt.Key_Left)
            range_frame(number, changed=False)
            assert intervals_now() == before_no_change and fine.range_cursor.width_mask() == mask

        # Reject a failed image update without changing the accepted event or display.
        before = position()
        image, mask = fine.range_image, fine.range_cursor.width_mask()
        with patch.object(type(fine), "_width_image", side_effect=MemoryError) as allocate:
            enter_line(TARGET)
            assert allocate.call_count == 1
        range_frame(820, changed=False)
        assert position() == before and v.surface is fine and p.range_result is fine_bounds
        assert fine.range_image is image and fine.range_cursor.width_mask() == mask
        require(p.range_message.text(), "Previous event retained")

        click(p.depth_range)
        go(TARGET, "feed")
        before = position()
        with patch.object(type(fine), "_width_image", side_effect=MemoryError) as allocate:
            click(p.depth_range)
            assert allocate.call_count == 1
        assert not p.range_active and fine.mode == "depth" and fine.cursor.index == TARGET - 1
        assert position() == before and v.surface is fine and p.range_result is fine_bounds
        require(p.range_message.text(), "Previous view retained")
        click(p.depth_range)
        range_frame(TARGET, FINE_TARGET)

        seek_times = []
        for number in (15158, TARGET, 7, TARGET, 15158):
            start = monotonic()
            p.go_line.setValue(number)
            seek_times.append(monotonic() - start)
            selected(number, "feed")
        range_frame(15158, FINE_FINAL)
        final = intervals_now()
        lo, hi = final[0]
        assert hi - lo < (coarse_final[1] - coarse_final[0]) / 2
        capture("depth-range-final-feed")
        for number in range(15159, 15164):
            click(p.next)
            range_frame(number, FINE_FINAL, kind="rapid" if number <= 15162 else "end", changed=False)
            assert intervals_now() == final
        capture("depth-range-end")
        focus(p.track)
        QTest.keyClick(p.track, Qt.Key_Home)
        range_frame(1, FULL_BLANK, kind="state", changed=False)
        QTest.keyClick(p.track, Qt.Key_End)
        range_frame(15163, FINE_FINAL, kind="end", changed=False)
        assert intervals_now() == final
        for cell in ((0, 0), (319, 319)):
            pin(cell)
            col, row = cell
            assert fine_bounds.extent(v.pin) == (col / 4, row / 4, (col + 1) / 4, (row + 1) / 4)
        print(f"Bear {width} offscreen event change max of {len(seek_times)} {1000 * max(seek_times):.1f} ms",
              flush=True)

        go(TARGET, "feed")
        pin(FINE_PIN)
        range_frame(TARGET, FINE_TARGET)
        saved = m.files.capture()
        assert (saved.display, saved.page, saved.line, saved.event, saved.pitch) == (
            "depth", "working", TARGET, TARGET - 1, 250)
        assert saved.original == saved.working == source.read_bytes() and saved.material == companion.read_bytes()
        assert identity() == captured_identity

        def approve(dialog):
            require(dialog.informativeText(), "Working line 7,582", "Event 7,582")
            click(dialog.button(W.QMessageBox.Save))

        with patch.object(W.QFileDialog, "getSaveFileName", return_value=(str(review), "")) as dialog:
            focus(v)
            modal(lambda: QTest.keyClick(v, Qt.Key_S, Qt.ControlModifier), W.QMessageBox, approve)
            assert dialog.call_count == 1
        assert mill_project.load(review) == saved and p.range_active and p.range_result is fine_bounds

        click(p.depth_range)
        command({"refine": [p.finer], "depth range": [p.depth_range]})
        click(p.finer)
        # The 640 × 640 center-only rebuild can exceed 35 s. Keep this
        # computation budget independent from event and input waits.
        started_finest = monotonic()
        ready(seconds=120)
        print(f"Bear {width} finest rebuild {monotonic() - started_finest:.2f} s", flush=True)
        selected(TARGET, "feed")
        range_absent()
        no_command()
        assert (m.study.pitch, v.surface.result.columns, v.surface.result.rows) == (125, 640, 640)
        assert v.pin == cell_key((323, 243)) and v.surface.mode == "depth" and v.surface.cursor.index == TARGET - 1
        assert identity() == captured_identity and mill_project.load(review) == saved
        capture("center-only-finest")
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
        assert cold.resolve(strict=True) == cold and cold.name.startswith("qcam-bear-range-")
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
        with TemporaryDirectory(prefix="qcam-bear-range-") as temporary:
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
            subprocess.run(command, cwd=ROOT, env=env, check=True, stdin=subprocess.DEVNULL, timeout=180)
    finally:
        app.quit()
        if cold is None:
            verify_inputs(inputs)

    for width, _ in SIZES:
        print(f"PASS offscreen Bear depth range {width}", flush=True)


if __name__ == "__main__":
    main()

"""Exercise the native programmed-feed transport offscreen with pinned public files."""
import argparse
from hashlib import sha256
from math import pi
import os
from pathlib import Path
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event, current_thread
from time import monotonic_ns
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
NS = 1_000_000_000
LATE = 60 * NS
COLD_REVIEW = "feed-pace.millreview"


def inputs(public, arcs):
    from tests.public_mill_feed_clock import DXF_PIN, B99_PIN
    from tests.public_mill_metrics import ARC_PINS, MILL_PINS, record_readings
    from tests.public_mill_metrics_player import PINS

    entries = {name: MILL_PINS[name] for name in ("A", "B", "B record", "D", "D record")}
    entries.update(B99=B99_PIN, DXF=DXF_PIN, Star=PINS["F"], **{"Star stock": PINS["F stock"]})
    paths = {}
    for root, pins in ((public, entries), (arcs, ARC_PINS)):
        for name, (relative, digest) in pins.items():
            path = root / relative
            assert sha256(path.read_bytes()).hexdigest() == digest, f"Changed public pin {name}"
            paths[name] = path
    square = paths["A"].read_text().splitlines()
    assert square[1:3] == ["F400", "G0 Z5"] and square[5:7] == ["G1 Z-3", "G1 X11"]
    cycle = paths["B"].read_text().splitlines()
    assert cycle[4].startswith("g20 ") and cycle[6] == "f10"
    assert cycle[32] == "g91 g81 x1 y1 z-2 r-1 l2"
    record = tuple((row, reading.seconds)
                   for row, reading in record_readings(paths["B record"].read_bytes())
                   if reading.kind == "feed")
    assert dict(record)[42] == dict(record)[46] == 12 and sum(sec for _, sec in record) == 99
    assert paths["DXF"].read_text().splitlines()[880:885] == [
        "G1 Y11", "G1", "(polyline)", "G1 Y11", "G1 Y12.873075"]
    star = paths["Star"].read_text().splitlines()
    assert star[1] == "F400" and star[69:74] == ["G1 Z-3", "G1 X50", "G1 Y50", "G1 X-50", "G1 Y-50"]
    return paths


def normalized(value):
    return " ".join(value.casefold().split())


def require(value, *terms):
    for term in terms:
        assert normalized(term) in normalized(value), (term, value)


def native(app, paths, views, scratch, *, cold=None):
    from PySide6.QtTest import QTest
    from shiboken6 import isValid

    from qcam_core import mill_feed_clock, mill_project
    from qcam_native import mill_player
    from qcam_native.mill_metrics import MetricsDialog
    from qcam_native.mill_pauses import PauseDialog
    from qcam_native.navigation import CommandDialog
    from qcam_native.qt_compat import Qt, QtCore as C, QtWidgets as W
    from qcam_native.recovery import DraftShelf
    from qcam_native.review_window import ReviewWindow
    from qcam_native.workspace import MainWindow

    def wait(predicate, reason, ms=5000):
        deadline = monotonic_ns() + ms * 1_000_000
        while not predicate():
            assert monotonic_ns() < deadline, f"Timed out waiting for {reason}"
            QTest.qWait(10)

    def click(widget):
        assert widget.isVisible() and widget.isEnabled(), widget.accessibleName()
        assert widget.visibleRegion().contains(widget.rect().center()), widget.accessibleName()
        QTest.mouseClick(widget, Qt.LeftButton)

    def combo(widget, value):
        index = widget.findData(value)
        assert index >= 0, (widget.accessibleName(), value)
        widget.setCurrentIndex(index)
        assert widget.currentData() == value

    class Case:
        def __init__(self, width, height):
            self.width, self.height = width, height
            folder = scratch / str(width)
            folder.mkdir(mode=0o700)
            self.main = MainWindow(reader_python=Path(os.environ["QCAM_READER_PYTHON"]),
                                   recovery=DraftShelf(folder / "Drafts").new())
            self.main.resize(width, height)
            self.main.show()
            self.owner = ReviewWindow(self.main)
            self.owner.setModal(True)
            self.owner.resize(width, height)
            self.owner.show()
            self.owner.activateWindow()
            wait(self.owner.isActiveWindow, "offscreen Mill window")
            self.m = self.owner.mill
            self.p = self.m.player
            self.v = self.p.view
            self.button = self.p.feed_pace
            self.now = 1000 * NS
            self.anchor = None

        def close(self):
            self.p.pause()
            self.p.cancel_feed_pace()
            self.m.cancel()
            for widget in (self.owner, self.main):
                widget.hide()
                widget.deleteLater()
            C.QCoreApplication.sendPostedEvents(None, C.QEvent.Type.DeferredDelete)

        def ready(self):
            wait(lambda: self.m.job is None, "reviewed public path", 20_000)
            assert self.p.isVisible(), self.m.editor.status.text()
            assert self.m._current(self.m.study) and self.p.study is self.m.study
            assert not self.p.timer.isActive()

        def open_file(self, path):
            if self.m.pages.currentWidget() is not self.m.entry:
                click(self.m.program)
            # Supply the user's file at the platform boundary and exercise Open program.
            with patch.object(W.QFileDialog, "getOpenFileName", return_value=(str(path), "")) as picker:
                click(self.m.editor.open_button)
            assert picker.call_count == 1

        def open(self, name, profile):
            self.open_file(paths[name])
            assert self.m.editor.session.original.data == paths[name].read_bytes()
            combo(self.m.profile, profile)
            click(self.m.run_button)
            self.ready()
            assert self.m.study.mode == profile and self.p.mode.currentData() == "working"
            self.events_rate()

        def fit(self, widget):
            assert widget.isVisible(), widget.accessibleName()
            rect = C.QRect(widget.mapTo(self.owner, C.QPoint()), widget.size())
            assert self.owner.rect().contains(rect), (widget.accessibleName(), rect)
            assert widget.visibleRegion().boundingRect() == widget.rect(), (widget.accessibleName(), rect)

        def capture(self, name):
            app.processEvents()
            position = self.p.position
            self.fit(position)
            assert position.fontMetrics().horizontalAdvance(position.text()) <= position.width(), (
                position.text(), position.width())
            stops = self.p.stops.options
            if stops.isVisible():
                self.fit(stops)
                assert stops.fontMetrics().horizontalAdvance(stops.text()) + 20 <= stops.width(), (
                    stops.text(), stops.width())
            if views:
                output = views / f"{name}-{self.width}.png"
                assert self.owner.grab().save(str(output)), output.name
                output.chmod(0o600)

        def modal(self, invoke, kind, inspect):
            result, errors = [], []

            def visit():
                dialog = app.activeModalWidget()
                try:
                    assert isinstance(dialog, kind), type(dialog).__name__
                    assert dialog.parentWidget().window() is self.owner
                    wait(dialog.isActiveWindow, "offscreen modal")
                    inspect(dialog)
                    result.append(True)
                except Exception as error:
                    errors.append(error)
                finally:
                    if isinstance(dialog, W.QDialog) and dialog is not self.owner and isValid(dialog):
                        if dialog.isVisible():
                            dialog.reject()

            timer = C.QTimer(self.owner)
            timer.setSingleShot(True)
            timer.timeout.connect(visit)
            timer.start(60)
            try:
                invoke()
                wait(lambda: result or errors, kind.__name__)
                if errors:
                    raise errors[0]
            finally:
                timer.stop()
                timer.deleteLater()

        def focus_view(self):
            # The offscreen platform can need explicit focus return after a modal.
            self.owner.activateWindow()
            self.v.setFocus(Qt.OtherFocusReason)
            wait(self.v.hasFocus, "offscreen viewport focus")

        def commands(self, *, available=True, accept=False, switch=None, keyboard=True):
            def inspect(dialog):
                assert dialog.query.hasFocus()
                for query in ("feed pace", "programmed feed"):
                    dialog.query.clear()
                    QTest.keyClicks(dialog.query, query)
                    hits = [dialog.entries[dialog.results.item(i).data(Qt.UserRole)]
                            for i in range(dialog.results.count())]
                    if available:
                        assert len(hits) == 1 and hits[0][1:] == (self.button, "Path"), (query, hits)
                        if not self.p.preparing_pace:
                            assert hits[0][0] == "Programmed feed pace", hits
                    else:
                        assert not hits, (query, hits)
                if switch:
                    switch()
                QTest.keyClick(dialog.query, Qt.Key_Return if accept else Qt.Key_Escape)
                assert not dialog.isVisible()

            def invoke():
                if keyboard:
                    self.focus_view()
                    QTest.keyClick(self.v, Qt.Key_K, Qt.ControlModifier)
                else:
                    click(self.owner.commands)

            self.modal(invoke, CommandDialog, inspect)
            if self.p.isVisible():
                self.focus_view()

        def available(self, visible, enabled):
            assert self.button.isVisible() == visible
            if visible:
                assert self.button.isEnabled() == enabled
            hits = [entry for entry in self.owner.actions_here() if entry[1] is self.button]
            assert bool(hits) == (visible and enabled), hits

        def events_rate(self):
            p = self.p
            assert p.pace.isVisible() and not p.feed_rate.isVisible()
            assert not p.feed_pace.isChecked() and not p.preparing_pace and p.feed_clock is None
            assert not p.timer.isActive()

        def active(self):
            p = self.p
            wait(lambda: not p.preparing_pace, "prepared feed pace")
            assert p.feed_clock is not None, p.feed_clock_status.text()
            assert p.feed_clock.review is p.run.review
            assert p.feed_rate.isVisible() and not p.pace.isVisible()
            assert self.button.isCheckable() and self.button.isChecked()
            assert self.button.text() == "Feed pace" and self.button.accessibleName() == "Programmed feed pace"
            assert not p.timer.isActive()
            return p.feed_clock

        def reading(self, *terms, detail=(), painted=()):
            status = self.p.feed_clock_status
            self.fit(status)
            require(status.text(), *terms)
            require(status.accessibleName(), *terms)
            require(status.accessibleDescription(), *terms, *detail,
                    "end markers", "actual cycle time and rapid travel unknown")
            require(status.visible_text(), *painted)

        def position(self, event, line=None, visit=None, leg=None):
            p = self.p
            expected_line = event if line is None else line
            assert (p.index + 1, p.line, p.track.value()) == (
                event, expected_line, max(0, event - 1)), (p.index + 1, p.line, p.track.value())
            if event:
                require(p.position.text(), f"Event {event:,} /")
            paired = p.view.surface is not None and p.view.surface is p.paired_surface
            prefix = "Line " if paired and not p.view.surface.conical else "L"
            require(p.scope.text(), f"{prefix}{expected_line:,} ")
            if visit is not None:
                assert (p.events[p.index].occurrence, p.events[p.index].leg) == (visit, leg)
                require(p.info.link.text(), f"Visit {visit}", f"Leg {leg}")

        def seek(self, event, line=None):
            self.p.seek(event - 1)
            self.position(event, line)

        def source(self, line):
            rows = self.p.lines
            index = rows.model().index(line - 1, 0)
            rows.scrollTo(index)
            point = rows.visualRect(index).center()
            assert index.isValid() and rows.viewport().rect().contains(point), line
            QTest.mouseClick(rows.viewport(), Qt.LeftButton, pos=point)
            assert self.p.line == line

        def pane(self, button, visible):
            if button.isChecked() != visible:
                click(button)

        def panes(self, visible):
            self.pane(self.p.left_button, visible)
            self.pane(self.p.side_button, visible)
            assert self.p.left_side.isVisible() == self.p.info.isVisible() == visible

        def camera(self):
            v = self.v
            return v.yaw, v.pitch, v.zoom, v.pan.x(), v.pan.y()

        def stock(self):
            cursor = self.v.surface.cursor
            return cursor.index, cursor.volume, sha256(cursor.heights.tobytes()).digest()

        def frame(self):
            p, v, session = self.p, self.v, self.m.editor.session
            return (session.original, session.working, self.m.editor.dirty(), self.m.study,
                    p.run, p.index, p.line, v.point, v.pin, self.camera(), p.mode.currentData(),
                    p.display.currentData(), self.stock() if v.surface and v.surface.cursor else None)

        def tab_space(self):
            self.focus_view()
            for _ in range(100):
                if self.button.hasFocus():
                    break
                target = self.owner.focusWidget()
                assert target is not None
                QTest.keyClick(target, Qt.Key_Tab)
            assert self.button.hasFocus(), "Feed pace missing from the Tab sequence"
            QTest.keyClick(self.button, Qt.Key_Space)

        def filters(self, *enabled):
            def inspect(dialog):
                for key, checkbox in dialog.selectors.items():
                    checked = key in enabled
                    if checkbox.isChecked() != checked:
                        assert checkbox.isVisible() and checkbox.isEnabled(), key
                        checkbox.setFocus(Qt.OtherFocusReason)
                        assert checkbox.hasFocus(), key
                        QTest.keyClick(checkbox, Qt.Key_Space)
                    assert checkbox.isChecked() == checked, key
                click(dialog.done_button)

            self.modal(lambda: click(self.p.stops.options), PauseDialog, inspect)
            self.focus_view()
            current = self.p.stops.choice.filters
            assert set(current["kinds"] + current["changes"] + current["warnings"]) == set(enabled), current
            assert not self.p.timer.isActive()

        def play(self, *, keyboard=False):
            assert not self.p.timer.isActive()
            self.anchor = self.now
            if keyboard:
                self.focus_view()
                QTest.keyClick(self.v, Qt.Key_Space)
            else:
                click(self.p.play_button)
            assert self.p.timer.isActive()

        def tick(self, elapsed, *, playing):
            assert self.p.timer.isActive()
            assert self.anchor + elapsed >= self.now
            self.now = self.anchor + elapsed
            self.p._tick()
            assert self.p.timer.isActive() == playing, (elapsed, self.p.index + 1, self.p.line)

        def cycle(self):
            p = self.p
            self.available(False, False)
            self.commands(available=False, keyboard=False)
            self.open("B", "explicit")
            assert self.m.record == paths["B record"].read_bytes()
            combo(p.pace, 20)
            combo(p.unit, "mm")
            self.panes(True)
            click(p.cameras["Iso"])
            click(p.cameras["Fit"])
            self.seek(22, 33)
            self.position(22, 33, 1, 3)
            self.capture("b-visit-1-events")
            before = self.frame()
            self.available(True, True)
            self.commands(accept=True)
            clock = self.active()
            assert self.frame() == before
            assert [(p.feed_rate.itemText(i), p.feed_rate.itemData(i)) for i in range(p.feed_rate.count())] == [
                ("¼×", 1), ("1×", 4), ("4×", 16)]
            assert p.feed_rate.currentData() == 4
            for unit in ("in", "mm"):
                combo(p.unit, unit)
                self.position(22, 33, 1, 3)
                self.reading("feed clock 45 s / 99 s", "9/9 feeds measured", "Feed 12 s",
                             "rapid and state time omitted", painted=("45 s / 99 s", "9/9 feeds measured"))
            assert self.frame() == before and p.feed_clock is clock
            self.capture("b-visit-1-feed")
            self.commands()
            assert p.feed_clock is clock and self.frame() == before
            for target_width in (1079, 1080, 1110, 1189, 1190, 1200, 1190, 1189, 1110, 1080, 1079, self.width):
                self.owner.resize(target_width, self.height)
                app.processEvents()
                assert self.owner.size() == C.QSize(target_width, self.height)
                assert self.m.review.text() == ("Path" if target_width < 1080 else "Path review")
                assert bool(self.owner.commands.text()) == bool(self.owner.close_button.text()) == (target_width >= 1190)
                for control in (self.button, p.feed_rate, p.track, p.play_button, p.prev, p.next,
                                p.stops.options, p.left_button, p.side_button, self.v):
                    self.fit(control)
                assert self.frame() == before
            for button in (p.left_button, p.side_button):
                self.pane(button, False)
                self.reading("feed clock 45 s / 99 s", "Feed 12 s", painted=("45 s / 99 s",))
            wait(lambda: p.view.width() == p.width(), "full-width plot with both panels closed")
            self.capture("b-visit-1-panes-closed")
            self.panes(True)
            self.filters("rapid")
            self.play(keyboard=True)
            for event, elapsed in ((23, LATE), (24, 0), (25, 0)):
                self.tick(elapsed, playing=False)
                assert p.index + 1 == event and p.events[p.index].kind == "rapid", (
                    event, p.index + 1, p.events[p.index].kind, p.stops.choice.filters)
                require(p.scope.text(), "rapid")
                self.reading("feed clock 45 s / 99 s", "Rapid time unavailable")
                if event == 23:
                    self.capture("b-tied-stop")
                self.play()
            self.tick(12 * NS - 1, playing=True)
            assert p.index + 1 == 25
            self.tick(12 * NS, playing=False)  # The first rapid after E26 is also due.
            assert p.index + 1 == 27 and p.events[p.index].kind == "rapid"
            self.focus_view()
            QTest.keyClick(self.v, Qt.Key_Left)
            self.position(26, 33, 2, 3)
            self.reading("feed clock 57 s / 99 s", "Feed 12 s")
            self.capture("b-visit-2-feed")
            self.filters()
            QTest.keyClick(self.v, Qt.Key_F9)
            assert p.stops.choice.filters["breakpoints"] == (33,)
            QTest.keyClick(self.v, Qt.Key_F8, Qt.ShiftModifier)
            self.position(24, 33, 2, 1)
            QTest.keyClick(self.v, Qt.Key_F8, Qt.ShiftModifier)
            self.position(20, 33, 1, 1)
            QTest.keyClick(self.v, Qt.Key_F8)
            self.position(24, 33, 2, 1)
            QTest.keyClick(self.v, Qt.Key_F9)
            assert p.stops.choice.filters["breakpoints"] == ()
            self.seek(22, 33)
            self.position(22, 33, 1, 3)
            self.reading("feed clock 45 s / 99 s", "Feed 12 s")

            def metrics(dialog):
                def totals():
                    return " ".join(item.text() for item in dialog.findChildren(W.QLabel) if item.isVisible())
                wait(lambda: "99 s" in totals(), "existing Path metrics reading")
                require(totals(), "12 s", "99 s")

            self.modal(lambda: click(p.path_metrics), MetricsDialog, metrics)
            assert p.feed_clock is clock
            self.position(22, 33, 1, 3)
            self.tab_space()
            self.events_rate()
            assert p.pace.currentData() == 20
            assert self.frame() == before
            self.tab_space()
            self.active()
            combo(p.mode, "record")
            assert p.ref_mode and p.events[p.index].record == 42
            self.events_rate()
            self.available(False, False)
            self.commands(available=False)
            self.capture("b-published-events")
            combo(p.mode, "original")
            self.position(22, 33, 1, 3)
            self.events_rate()
            click(self.button)
            assert self.active().review is self.m.study.original.review
            self.reading("feed clock 45 s / 99 s")

        def square(self):
            p = self.p
            self.open("A", "tplang")
            self.filters()
            self.seek(1)
            click(self.button)
            self.active()
            self.play()
            self.tick(0, playing=True)
            self.position(5)
            self.tick(1_200_000_000 - 1, playing=True)
            self.position(5)
            self.tick(1_200_000_000, playing=True)
            self.position(6)
            self.reading("feed clock 1.2 s / 7.2 s", "5/5 feeds measured", "Feed 1.2 s")
            self.tick(7_200_000_000, playing=False)
            self.position(13)
            self.reading("feed clock 7.2 s / 7.2 s", "No modeled duration")
            click(p.start)
            self.position(1)
            self.seek(5)
            combo(p.feed_rate, 1)
            self.play()
            self.tick(4_800_000_000 - 1, playing=True)
            self.position(5)
            self.tick(4_800_000_000, playing=True)
            self.position(6)
            self.tick(5_200_000_000, playing=True)
            self.position(6)
            combo(p.feed_rate, 16)
            assert not p.timer.isActive()
            self.position(6)
            self.play()
            self.tick(375_000_000 - 1, playing=True)
            self.position(6)
            self.tick(375_000_000, playing=True)
            self.position(7)
            self.focus_view()
            QTest.keyClick(self.v, Qt.Key_Space)
            assert not p.timer.isActive()
            self.position(7)

            # A press and a release are distinct Qt events. No scheduled frame
            # should slip between them and invalidate the pressed action.
            pos = self.button.rect().center()
            assert self.button.visibleRegion().contains(pos)
            self.play()
            QTest.mousePress(self.button, Qt.LeftButton, pos=pos)
            assert not p.timer.isActive(), "Feed pace button must pause on press"
            assert p.feed_clock is not None and not p.preparing_pace
            self.now += LATE
            QTest.qWait(80)  # Allow a scheduled review tick to arrive if still armed.
            self.position(7)
            QTest.mouseRelease(self.button, Qt.LeftButton, pos=pos)
            self.events_rate()
            self.position(7)

        def dxf(self):
            p = self.p
            self.open("DXF", "tplang")
            self.panes(True)
            self.filters()
            self.seek(866, 882)
            click(self.button)
            self.active()
            self.reading("No modeled duration")
            self.source(883)
            self.position(866, 883)
            self.reading("No evaluated event on L883")
            self.seek(867, 884)
            self.reading("Feed 0 s")
            self.focus_view()
            QTest.keyClick(self.v, Qt.Key_F9)
            self.seek(865, 881)
            self.play()
            self.tick(0, playing=False)
            self.position(867, 884)
            require(p.scope.text(), "breakpoint")
            self.play()
            self.tick(2_247_690_000 - 1, playing=True)
            self.position(867, 884)
            self.tick(2_247_690_000, playing=True)
            self.position(868, 885)
            self.reading("Feed 2.2477 s")
            click(p.play_button)

        def arcs(self):
            p = self.p
            self.open("H", "xy_end")
            self.filters()
            self.seek(7)
            click(self.button)
            self.active()
            self.reading("/ 0.8189 s", "17/17 feeds measured")
            self.play()
            self.tick(331_794_288, playing=True)
            self.position(7)
            self.tick(331_794_289, playing=True)
            self.position(8)
            self.reading("Feed 0.3318 s")
            click(p.play_button)
            self.seek(16)
            self.play()
            self.tick(86_300_373, playing=True)
            self.position(16)
            self.tick(86_300_374, playing=True)
            self.position(17)
            self.reading("Arc 0.0863 s", detail=("interpreted curve",))
            self.capture("h-interpolated-arc")
            self.tick(LATE, playing=False)
            self.position(20)
            self.reading("0.8189 s / 0.8189 s", "No modeled duration")
            self.open("H", "xy")
            self.filters()
            self.seek(19)
            self.focus_view()
            QTest.keyClick(self.v, Qt.Key_F9)
            self.seek(17)
            click(self.button)
            self.active()
            self.play()
            self.tick(LATE, playing=False)
            self.position(19)
            self.reading("0.8189 s / 0.8189 s", "Assessed prefix", detail=("stopped at L20",))
            assert p.issue.isVisible()
            click(p.play_button)
            self.position(19, 20)
            assert not p.timer.isActive()
            self.reading("No evaluated event on L20")
            self.capture("h-blocker-after-last-stop")
            self.focus_view()
            QTest.keyClick(self.v, Qt.Key_Left)
            self.position(19)
            self.open("J", "xy")
            self.filters()
            click(self.button)
            self.active()
            for event in (7, 9):
                self.seek(event - 1)
                rounded_ns = round(1.2 * pi * NS)
                self.play()
                self.tick(rounded_ns - 1, playing=True)
                self.position(event - 1)
                self.tick(rounded_ns, playing=True)
                self.position(event)
                self.reading("/ 51.7339 s", "Arc 3.7699 s", "Assessed prefix", "8/8 feeds measured",
                             detail=("no end marker",))
                click(p.play_button)
            self.play()
            self.tick(LATE, playing=False)
            self.position(10)
            self.reading("51.7339 s / 51.7339 s", "Assessed prefix", detail=("no end marker",),
                         painted=("No end marker",))
            assert len(p.events) == 10 and not p.issue.isVisible()

        def refusals(self):
            p = self.p
            self.open("D", "explicit")
            assert self.m.record == paths["D record"].read_bytes()
            assert not p.events and (p.index, p.line) == (-1, 1)
            self.available(True, False)
            require(p.feed_clock_status.text(), "Feed pace unavailable", "No assessed events")
            self.commands(available=False)
            self.capture("d-no-assessed-events")
            combo(p.mode, "record")
            assert p.ref_mode and p.events
            self.events_rate()
            self.available(False, False)
            self.commands(available=False, keyboard=False)

        def completed_during_press(self, *, drag_outside):
            p, button = self.p, self.button
            before = self.frame()
            ready, release = Event(), Event()
            workers = []
            original = mill_feed_clock.build

            def held(review, *, cancelled=None):
                result = original(review, cancelled=cancelled)
                workers.append((current_thread(), cancelled))
                ready.set()
                if not release.wait(8):
                    raise ValueError("Offscreen handle did not release the feed pace result")
                return result

            with patch.object(mill_feed_clock, "build", held):
                click(button)
                wait(ready.is_set, "held cancellable feed pace result")
                assert p.preparing_pace and button.text() == "Cancel pace"
                window = self.owner.windowHandle()
                center = button.rect().center()
                inside = button.mapTo(self.owner, center)
                outside = button.mapTo(self.owner, C.QPoint(center.x(), -18))
                assert self.owner.rect().contains(outside)
                QTest.mousePress(window, Qt.LeftButton, pos=inside)
                try:
                    assert button.isDown(), "Cancel pace did not receive the press"
                    release.set()
                    thread, cancelled = workers[0]
                    wait(lambda: not thread.is_alive(), "exited feed pace worker")
                    QTest.qWait(80)
                    assert button.isDown() and button.text() == "Cancel pace"
                    assert p.preparing_pace and p.feed_clock is None and self.frame() == before
                    if drag_outside:
                        QTest.mouseMove(window, outside)
                        QTest.mouseRelease(window, Qt.LeftButton, pos=outside)
                        assert not button.isDown()
                        self.active()
                        assert not cancelled() and self.frame() == before
                    else:
                        QTest.mouseRelease(window, Qt.LeftButton, pos=inside)
                        assert not button.isDown() and cancelled()
                        self.events_rate()
                        assert self.frame() == before
                finally:
                    release.set()
                    if button.isDown():
                        QTest.mouseRelease(window, Qt.LeftButton, pos=outside)

            if not drag_outside:
                click(button)
                self.active()
                assert self.frame() == before
            click(button)
            self.events_rate()

        def lifecycle(self):
            p = self.p
            self.open("H", "xy_end")
            self.seek(8)
            initial = self.frame()
            first = p.run.review
            original = mill_feed_clock.build
            ready, release, returned = Event(), Event(), Event()
            fresh_ready, fresh_release = Event(), Event()
            builds = []

            def held(review, *, cancelled=None):
                # Hold genuine results after calculation to test late delivery.
                report = original(review, cancelled=cancelled)
                builds.append((review, cancelled))
                if len(builds) == 1:
                    ready.set()
                    try:
                        assert release.wait(8), "Did not release stale feed pace worker"
                        return report
                    finally:
                        returned.set()
                fresh_ready.set()
                assert fresh_release.wait(8), "Did not release fresh feed pace worker"
                return report

            try:
                with patch.object(mill_feed_clock, "build", held):
                    click(self.button)
                    wait(ready.is_set, "held feed pace result")
                    assert p.preparing_pace and p.feed_clock is None
                    require(p.feed_clock_status.text(), "Preparing feed pace")
                    assert self.button.text() == "Cancel pace" and p.pace.isVisible() and not p.feed_rate.isVisible()
                    assert self.frame() == initial and builds[0][0] is first
                    self.capture("h-preparing-feed-pace")
                    self.commands()
                    assert p.preparing_pace and self.owner.isVisible()
                    QTest.keyClick(self.v, Qt.Key_Escape)
                    assert builds[0][1]() and self.owner.isVisible()
                    self.events_rate()
                    assert self.frame() == initial

                    # Restore the same view and event during Commands. Identity of
                    # the visible controls and bytes alone would let its stale item run.
                    def switch_back():
                        combo(p.mode, "original")
                        combo(p.mode, "working")
                        self.position(8)
                        self.available(True, True)

                    self.commands(accept=True, switch=switch_back)
                    self.events_rate()
                    assert self.frame() == initial and len(builds) == 1
                    click(self.button)
                    assert p.preparing_pace
                    release.set()
                    wait(returned.is_set, "released stale result")
                    wait(fresh_ready.is_set, "fresh result after cancelled binding")
                    assert p.preparing_pace and p.feed_clock is None
                    assert builds[1][0] is first and not builds[1][1]()
                    fresh_release.set()
                    self.active()
                    assert self.frame() == initial
            finally:
                release.set()
                fresh_release.set()

            # A command captured while playback was running may still act after
            # Commands pauses it. It uses the post-pause binding.
            self.play()
            self.commands(accept=True)
            self.events_rate()
            self.position(8)
            self.completed_during_press(drag_outside=False)
            self.completed_during_press(drag_outside=True)
            with patch.object(mill_feed_clock, "build", side_effect=ValueError("Offscreen failure")):
                click(self.button)
                wait(lambda: not p.preparing_pace, "failed feed pace build")
                self.events_rate()
                require(p.feed_clock_status.text(), "Feed pace unavailable", "Events/s")
                assert self.frame() == initial

            click(self.button)
            self.active()
            self.owner.park("review")
            assert not self.owner.isVisible() and self.owner.destination == "review"
            self.owner.show()
            self.owner.activateWindow()
            wait(self.owner.isActiveWindow, "returned offscreen Mill window")
            self.events_rate()
            self.position(8)
            assert self.frame() == initial
            click(self.button)
            self.active()
            click(self.m.program)
            self.available(False, False)
            self.commands(available=False, keyboard=False)
            click(self.m.review)
            self.ready()
            self.events_rate()
            self.position(8)
            click(self.m.machine_button)
            self.available(False, False)
            self.commands(available=False, keyboard=False)
            click(self.m.fixture_button)
            self.available(False, False)
            self.commands(available=False, keyboard=False)

        def paired_stock(self):
            p, v = self.p, self.v
            self.open("Star", "tplang")
            assert self.m.study.material == paths["Star stock"].read_bytes()
            assert self.m.study.coverage and p.local_preview is None
            if p.display.currentData() != "stock":
                click(p.display.buttons["stock"])
            self.seek(71)
            click(p.cameras["Iso"])
            surface = v.surface
            assert surface.result is self.m.study.removal
            lo, hi = surface.result.offsets[70:72]
            assert hi > lo
            pin = memoryview(surface.result.ids).cast("I")[(lo + hi) // 2]
            v.pin_cell(pin)
            assert v.pin == pin
            camera = self.camera()
            before = self.frame()
            click(self.button)
            clock = self.active()
            assert self.frame() == before and v.surface is surface
            self.reading("Feed 15 s")
            click(p.display.buttons["coverage"])
            assert v.surface is surface and surface.mode == "coverage" and v.pin == pin
            assert surface.frame.index == p.index == 70 and surface.frame.mask[pin]
            assert p.feed_clock is clock
            self.reading("Feed 15 s")
            self.capture("star-feed-pace-coverage")
            click(p.display.buttons["stock"])
            assert self.camera() == camera and v.pin == pin and p.feed_clock is clock
            click(p.display.buttons["depth"])
            assert v.pin == pin and p.feed_clock is clock
            self.reading("Feed 15 s")
            click(p.display.buttons["stock"])
            self.filters()
            self.seek(70)
            previous = self.stock()
            for event in (71, 72, 73):
                click(p.next)
                self.position(event)
            manual = self.stock()
            assert manual[0] == 72 and manual[1] > previous[1] and manual[2] != previous[2]
            self.seek(70)
            assert self.stock() == previous
            self.play()
            self.tick(15 * NS - 1, playing=True)
            assert self.stock() == previous and v.pin == pin
            self.position(70)
            self.tick(45 * NS, playing=True)
            self.position(73)
            assert self.stock() == manual and v.pin == pin and self.camera() == camera
            click(p.play_button)
            self.seek(70)
            assert self.stock() == previous
            self.seek(73)
            assert self.stock() == manual and v.pin == pin
            self.reading("Feed 15 s")

        def changes(self):
            # Use the original G98 source and the one published return-mode
            # line from the G99 case used by the review and recovery checks.
            p, m, editor = self.p, self.m, self.m.editor
            self.open("B", "explicit")
            assert p.index == 0 and not p.timer.isActive()
            assert not p.delta.isVisible() and not p.other_difference.isVisible()
            original = paths["B"].read_bytes()
            click(m.program)
            editor._choose_line(2)
            editor.editor.setText(paths["B99"].read_bytes().splitlines()[1].decode("ascii"))
            click(editor.apply_button)
            assert editor.dirty() and m.study is None
            click(m.run_button)
            self.ready()
            assert p.index == 0 and p.events[0].kind == "state"
            assert editor.session.original.data == original
            assert m.study.comparison.first_state.index == 2
            assert m.study.comparison.first_motion.index == 5
            self.panes(True)
            combo(p.unit, "mm")
            click(p.overlay)
            assert self.v.overlay is m.study.original.plot
            camera = self.camera()

            def command(title, control, *, switch=False):
                def inspect(dialog):
                    QTest.keyClicks(dialog.query, title)
                    hits = [dialog.entries[dialog.results.item(i).data(Qt.UserRole)] for i in range(dialog.results.count())]
                    assert hits == [(title, control, "Path")], hits
                    if switch:
                        combo(p.mode, "original")
                        combo(p.mode, "working")
                    QTest.keyClick(dialog.query, Qt.Key_Return)

                self.focus_view()
                self.modal(lambda: QTest.keyClick(self.v, Qt.Key_K, Qt.ControlModifier), CommandDialog, inspect)
                self.focus_view()

            def controls():
                for control in (p.delta, p.other_difference):
                    self.fit(control)
                    assert control.isEnabled()
                    assert control.width() >= control.fontMetrics().horizontalAdvance(control.text()) + 20
                assert p.delta.text() == "First difference" and p.other_difference.text() == "Changed move"
                require(p.delta.toolTip(), "Row state", "Original L2", "Working L2", "retract")
                require(p.other_difference.toolTip(), "Motion", "Original L18", "Working L18")

            controls()
            click(p.delta)
            self.position(2, 2)
            require(p.context.text(), "Row state", "retract")
            assert self.camera() == camera
            self.capture("b-first-difference")
            command("Changed move", p.other_difference)
            self.position(10, 18, 1, 4)
            assert self.camera() == camera and self.v.overlay is m.study.original.plot
            self.capture("b-changed-motion")
            click(self.button)
            self.active()
            command("First difference", p.delta)
            self.position(2, 2)
            assert p.feed_clock is not None and self.camera() == camera
            click(p.other_difference)
            self.position(10, 18, 1, 4)
            command("First difference", p.delta, switch=True)
            self.position(10, 18, 1, 4)
            self.events_rate()
            combo(p.mode, "original")
            controls()
            click(p.delta)
            self.position(2, 2)
            click(p.other_difference)
            self.position(10, 18, 1, 4)
            assert self.camera() == camera
            combo(p.mode, "record")
            assert not p.delta.isVisible() and not p.other_difference.isVisible()
            assert not any(b in (p.delta, p.other_difference) for _, b, _ in self.owner.actions_here())
            assert paths["B"].read_bytes() == original

        def real_timer_and_save(self):
            p = self.p
            self.open("H", "xy_end")
            self.filters()
            self.seek(7)
            click(self.button)
            self.active()
            events = []

            def arrived():
                events.append((monotonic_ns(), p.index + 1, p.line))

            p.selected.connect(arrived)
            try:
                started = monotonic_ns()
                click(p.play_button)
                assert p.timer.isActive()
                wait(lambda: not p.timer.isActive(), "real offscreen short programmed-feed playback", 5000)
            finally:
                p.selected.disconnect(arrived)
            self.position(20)
            assert events and events[0][0] - started >= 331_794_289, events
            assert all(8 <= event == line <= 20 for _, event, line in events), events
            assert all(a[1] < b[1] for a, b in zip(events, events[1:])), events
            self.seek(17)
            files = self.m.files
            before = files.capture()
            assert before.original == before.working == paths["H"].read_bytes()
            assert (before.event, before.line) == (16, 17)
            combo(p.feed_rate, 1)
            after = files.capture()
            assert after == before
            output = scratch / COLD_REVIEW
            assert files.save_path(output, files.disclosure().pin)
            assert mill_project.load(output) == before
            assert b"feed pace" not in output.read_bytes().lower()

        def cold_reopen(self, path):
            self.open_file(path)
            self.ready()
            self.events_rate()
            assert self.p.pace.currentData() == 4
            assert self.p.mode.currentData() == "working"
            self.position(17)
            assert self.m.files.capture() == mill_project.load(path)
            click(self.button)
            self.active()
            self.reading("Arc 0.0863 s", "17/17 feeds measured")

    if cold:
        case = Case(1024, 680)
        try:
            case.cold_reopen(cold)
        finally:
            case.close()
        return

    for width, height in ((1024, 680), (1440, 900)):
        case = Case(width, height)
        try:
            with patch.object(mill_player, "monotonic_ns", lambda: case.now):
                for name in ("cycle", "square", "dxf", "arcs", "refusals", "lifecycle", "paired_stock"):
                    try:
                        getattr(case, name)()
                    except AssertionError as error:
                        raise AssertionError(f"Feed pace {width} / {name}: {error}") from error
            if width == 1024:
                case.real_timer_and_save()
            case.changes()
        finally:
            case.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("public_mill", type=Path)
    parser.add_argument("public_arc_examples", type=Path)
    parser.add_argument("--views", type=Path, metavar="NEW_DIRECTORY")
    parser.add_argument("--cold-root", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    assert os.environ.get("QT_QPA_PLATFORM") == "offscreen", "Use tools/quiet_check.py"
    public = args.public_mill.resolve(strict=True)
    arcs = args.public_arc_examples.resolve(strict=True)
    views = args.views.resolve() if args.views else None
    home = Path.home().resolve()
    cold = args.cold_root
    if cold:
        assert views is None and cold == cold.resolve(strict=True) and cold.is_absolute()
        assert cold.name.startswith("qcam-feed-pace-") and not cold.is_relative_to(ROOT)
        assert home == cold / "cold-home" and cold.stat().st_uid == os.geteuid()
    else:
        assert home.name.startswith("qcam-check-")

    runpy.run_path(str(ROOT / "launch.py"))["verify"]()
    sys.path.insert(0, str(ROOT))
    paths = inputs(public, arcs)
    if views:
        assert not any(views.is_relative_to(root) for root in (ROOT, public, arcs))
        views.mkdir(mode=0o700)

    from qcam_native.qt_compat import QtCore as C, QtWidgets as W

    app = W.QApplication([])
    assert app.platformName() == "offscreen"
    try:
        if cold:
            output = cold / COLD_REVIEW
            assert output.is_file() and not output.is_symlink() and output.stat().st_uid == os.geteuid()
            native(app, paths, None, home, cold=output)
            return
        with TemporaryDirectory(prefix="qcam-feed-pace-") as directory:
            scratch = Path(directory).resolve()
            native(app, paths, views, scratch)
            cold_home = scratch / "cold-home"
            cold_home.mkdir(mode=0o700)
            env = dict(os.environ, HOME=str(cold_home), TMPDIR=str(cold_home), XDG_DATA_HOME=str(cold_home),
                       XDG_CACHE_HOME=str(cold_home), XDG_CONFIG_HOME=str(cold_home))
            subprocess.run([sys.executable, "-IB", str(Path(__file__).resolve()), str(public), str(arcs),
                            "--cold-root", str(scratch)], cwd=ROOT, env=env, check=True,
                           stdin=subprocess.DEVNULL, timeout=45)
    finally:
        C.QCoreApplication.sendPostedEvents(None, C.QEvent.Type.DeferredDelete)
        app.quit()
        assert inputs(public, arcs) == paths
    for width in (1024, 1440):
        print(f"PASS offscreen feed pace {width}", flush=True)


if __name__ == "__main__":
    main()

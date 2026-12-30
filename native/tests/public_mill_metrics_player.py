"""Check native Mill path metrics, evidence and guarded activation on pinned programs offscreen."""
import argparse
from hashlib import sha256
from math import dist, pi
import os
from pathlib import Path
import re
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
PINS = {
    "Dowel": ("camotics/tests/tplTests/DowelTest/expect/stdout",
              "2c45f6a27541c1f5626ce5e289c7f198464c492b2c3b4e02edcf0b0441e0b619"),
    "R": ("camotics/tests/tplTests/RotateTest/expect/stdout",
          "66c2699e3bc70606346e0add234d5a874967affd0c3feb3673b29f86d0e6fba0"),
    "B": ("linuxcnc/tests/interp/g81/g17/g98/g17-g98-g81.ngc",
          "d17f3733f49379b4273924c9186876b0ed444109e911cfa6461e4c785da64f20"),
    "B record": ("linuxcnc/tests/interp/g81/g17/g98/expected",
                 "d5817727fc68f385b1645d62dea4b5e03fa56b44ea1ccb09a96302e6e061a0b6"),
    "D": ("linuxcnc/tests/interp/cam-nisley/cam.ngc",
          "53b44dd2d014595eaccae098364aaf904fbd27bc2278bf3f368536a961972a4a"),
    "D record": ("linuxcnc/tests/interp/cam-nisley/expected",
                 "eaa5ccb98fa0c852c3141f9b229450b09aea313a4b53d06995f291e9704856fc"),
    "F": ("camotics/tests/tplTests/StarTest/expect/stdout",
          "97f4176de479deabe512a768c3c116272a132e0a03a8bf420553c139ea3c6a5b"),
    "F stock": ("camotics/tests/tplTests/StarTest/data/project.xml",
                "44b7abc43180e7c4c491ff91e3cbf52df7b503200d71d50718ed8cdba4e9f129"),
}
ARCS = {
    "H": ("bug424_long.ngc", "61c9cb2fa8f87658f1b8c2e7af02c9a0fd25eb7df3a7dd3fd40ce538f334cbd4"),
    "J": ("g2-arc.gcode", "087814e847174be097090748f853d71ff2a6d10ea1ec9ecc0a5fbcad3b558aef"),
}
H_SETUP = ((53, -65, -5), (65, -53, 1), 2, 250)
H_TOTAL = (100.762001616324, .818925335305084)
H8 = dist((62.104, -60.15, 0), (62.158, -59.927, -3.31))
H17 = .863003736510091  # Independent curve integration in the frozen lead witnesses.
H19 = dist((62.069, -55.733, -3.495), (62.023, -55.583, -3.495))
SCOPE = "Constant programmed-feed equivalent. Actual cycle time and rapid travel unknown."


def pin_paths(public, candidates):
    paths = {}
    for root, entries in ((public, PINS), (candidates, ARCS)):
        for name, (relative, expected) in entries.items():
            path = root / relative
            assert path.is_file(), f"Missing public original {path}"
            assert sha256(path.read_bytes()).hexdigest() == expected, f"Changed public original {path}"
            paths[name] = path
    return paths


def normalized(text):
    return " ".join(text.casefold().split())


def expected_number(number, unit):
    if 0 < number < .0001:
        return f"< 0.0001 {unit}"
    return f"{number:.4f}".rstrip("0").rstrip(".") + f" {unit}"


def native(app, paths, views, scratch, *, cold=None):
    from PySide6.QtTest import QTest
    from shiboken6 import isValid

    from qcam_core import mill_local_stock as local, mill_project
    from qcam_native import mill_metrics, mill_workspace
    from qcam_native.mill_local_stock import StockDialog
    from qcam_native.navigation import CommandDialog
    from qcam_native.qt_compat import Qt, QtCore as C, QtWidgets as W
    from qcam_native.recovery import DraftShelf
    from qcam_native.review_window import ReviewWindow
    from qcam_native.setup_widgets import WorkspaceDialog
    from qcam_native.workspace import MainWindow

    # Exercise the formatter's finite extremes independently of program input.
    assert mill_metrics._number(1e48, "s") == "1.0000e+48 s"
    assert mill_metrics._number(1.25e12, "mm") == "1.2500e+12 mm"
    assert mill_metrics._number(0, "s") == "0 s"
    assert mill_metrics._number(1e-6, "s") == "< 0.0001 s"

    def wait(predicate, reason, ms=4000):
        for _ in range(ms // 10):
            if predicate():
                return
            QTest.qWait(10)
        raise AssertionError(f"Timed out waiting for {reason}")

    def click(widget):
        assert widget.isVisible() and widget.isEnabled(), widget.accessibleName()
        assert widget.visibleRegion().contains(widget.rect().center()), widget.accessibleName()
        QTest.mouseClick(widget, Qt.LeftButton)

    def visible_text(widget):
        return " ".join(label.text() for label in widget.findChildren(W.QLabel) if label.isVisible())

    def require(text, *phrases):
        for phrase in phrases:
            assert normalized(phrase) in normalized(text), (phrase, text)

    def numeric(text, number, unit):
        value = expected_number(number, unit)
        ungrouped = re.sub(r"(?<=\d)[,\u202f](?=\d{3}\b)", "", text)
        assert re.search(r"(?<![.\d])" + re.escape(value) + r"(?![\w/])", ungrouped), (value, text)

    def combo(widget, value):
        index = widget.findData(value)
        assert index >= 0, (widget.accessibleName(), value)
        widget.setCurrentIndex(index)
        assert widget.currentData() == value

    class Case:
        def __init__(self, width, height):
            self.width, self.height = width, height
            self.folder = scratch / str(width)
            self.folder.mkdir(mode=0o700)
            self.main = MainWindow(reader_python=Path(os.environ["QCAM_READER_PYTHON"]),
                                   recovery=DraftShelf(self.folder / "Drafts").new())
            self.main.resize(width, height)
            self.main.show()
            self.owner = ReviewWindow(self.main)
            self.owner.setModal(True)
            self.owner.resize(width, height)
            self.owner.show()
            self.owner.activateWindow()
            wait(self.owner.isActiveWindow, "offscreen Mill owner")
            self.m = self.owner.mill
            self.p = self.m.player
            self.v = self.p.view
            self.button = self.p.path_metrics
            self.name = None

        def dispose(self):
            self.m.cancel()
            for widget in (self.owner, self.main):
                widget.hide()
                widget.deleteLater()
            C.QCoreApplication.sendPostedEvents(None, C.QEvent.Type.DeferredDelete)

        def modal(self, action, kind, inspect, *, delay=75):
            # Observe both synchronous exec() dialogs and modeless Qt open() calls.
            observed, errors = [], []

            def probe():
                dialog = app.activeModalWidget()
                observed.append(type(dialog).__name__)
                try:
                    assert isinstance(dialog, kind), (kind.__name__, observed)
                    assert dialog.parentWidget().window() is self.owner
                    wait(dialog.isActiveWindow, "active offscreen modal")
                    inspect(dialog)
                except Exception as error:
                    errors.append(error)
                finally:
                    if isinstance(dialog, W.QDialog) and dialog is not self.owner and isValid(dialog):
                        if dialog.isVisible():
                            dialog.reject()

            timer = C.QTimer(self.owner)
            timer.setSingleShot(True)
            timer.timeout.connect(probe)
            timer.start(delay)
            try:
                action()
                wait(lambda: bool(observed), f"opening {kind.__name__}")
                if errors:
                    raise errors[0]
            finally:
                timer.stop()
                timer.deleteLater()
            QTest.qWait(20)

        def ready(self):
            wait(lambda: self.m.job is None, "Mill study or preview", 20000)
            assert self.p.isVisible() and self.m.study is self.p.study and self.m._current(self.m.study)
            assert not self.p.timer.isActive()

        def open(self, name, mode):
            self.name = name
            self.m.show_editor()
            assert self.m.editor.open_path(paths[name])
            combo(self.m.profile, mode)
            if name == "B":
                self.profile_scope()
            click(self.m.run_button)
            if self.m.job is not None:
                assert not self.m.scope_button.isEnabled()
                assert not any(item[1] is self.m.scope_button for item in self.owner.actions_here())
            self.ready()
            assert self.m.study.mode == mode
            assert not self.m.scope_button.isVisible() and not any(
                item[1] is self.m.scope_button for item in self.owner.actions_here())

        def seek(self, event, line=None):
            self.p.seek(event - 1)
            assert (self.p.index + 1, self.p.line) == (event, line or event)

        def source(self, line):
            lines = self.p.lines
            index = lines.model().index(line - 1, 0)
            lines.scrollTo(index)
            point = lines.visualRect(index).center()
            assert index.isValid() and lines.viewport().rect().contains(point), line
            QTest.mouseClick(lines.viewport(), Qt.LeftButton, pos=point)
            assert self.p.line == line

        def panes(self, shown):
            for button in (self.p.left_button, self.p.side_button):
                if button.isChecked() != shown:
                    click(button)
            assert self.p.left_side.isVisible() == self.p.info.isVisible() == shown

        def stock(self):
            def enter(dialog):
                lo, hi, diameter, pitch = H_SETUP
                for field, value in zip((*dialog.minimum, *dialog.maximum, dialog.diameter),
                                        (*lo, *hi, diameter), strict=True):
                    field.setFocus()
                    field.selectAll()
                    QTest.keyClicks(field, str(value))
                combo(dialog.spacing, pitch)
                assert not dialog.interpolate.isChecked() and not dialog.preview.isEnabled()
                QTest.keyClick(dialog.diameter, Qt.Key_Tab)
                assert dialog.spacing.hasFocus()
                QTest.keyClick(dialog.spacing, Qt.Key_Tab)
                assert dialog.interpolate.hasFocus()
                QTest.keyClick(dialog.interpolate, Qt.Key_Space)
                assert dialog.interpolate.isChecked() and dialog.preview.isEnabled()
                click(dialog.preview)

            self.modal(lambda: click(self.p.local_stock), StockDialog, enter)
            self.ready()
            assert self.p.local_preview.setup == local.Setup(*H_SETUP, interpolate_xy=True)
            assert self.v.surface.result is self.p.local_preview.removal

        def state(self):
            p, v, m = self.p, self.v, self.m
            session, surface = m.editor.session, v.surface
            cursor = surface.cursor if surface else None
            geometry = (id(surface), id(surface.result), id(cursor), cursor.index, cursor.volume,
                        sha256(cursor.heights.tobytes()).digest()) if cursor else None
            return (id(m.study), id(p.run), id(p.local_preview), id(v.plot), p.index, p.line,
                    p.track.value(), v.point, v.pin, geometry, p.display.currentData(),
                    p.mode.currentData(), p.unit.currentData(), p.pace.currentData(), p.timer.isActive(),
                    (v.yaw, v.pitch, v.zoom, v.pan.x(), v.pan.y()),
                    tuple((name, button.isChecked()) for name, button in p.cameras.items()),
                    p.left_button.isChecked(), p.side_button.isChecked(), p.this_feed.isChecked(),
                    frozenset(v.visible_kinds), v.history_only,
                    None if p.ref_mode else dict(p.stops.choice.filters),
                    session.original, session.working, m.editor.dirty(),
                    session.revision, tuple(session._undo), tuple(session._redo), m.record)

        def capture(self, name, widget=None):
            if views:
                output = views / f"{name}-{self.width}.png"
                QTest.qWait(25)
                assert (widget or self.owner).grab().save(str(output)), output.name
                output.chmod(0o600)

        def fits(self, widget, parent):
            assert widget.isVisible(), widget.accessibleName()
            bounds = C.QRect(widget.mapTo(parent, C.QPoint()), widget.size())
            assert parent.rect().contains(bounds), (widget.accessibleName(), bounds, parent.rect())
            assert widget.visibleRegion().boundingRect() == widget.rect(), (widget.text(), bounds)
            if isinstance(widget, W.QPushButton):
                assert widget.fontMetrics().horizontalAdvance(widget.text()) + 8 <= widget.width()
            elif widget.wordWrap():
                assert widget.heightForWidth(widget.width()) <= widget.height(), (widget.text(), bounds)
            else:
                widest = max(map(widget.fontMetrics().horizontalAdvance, widget.text().splitlines()))
                assert widest <= widget.contentsRect().width(), (widget.text(), bounds)

        def availability(self, expected):
            registered = [entry for entry in self.owner.actions_here() if entry[1] is self.button]
            actual = [("Path metrics…", self.button, "Path")] if expected else []
            assert registered == actual, registered
            assert (self.p.metrics_token is not None) == expected
            assert (self.button.isVisible() and self.button.isEnabled()) == expected
            return actual

        def commands(self, *, available=True, accept=False, switch=None, keyboard=True, during_play=False):
            # Commands pauses playback before enumerating its entries.
            if during_play:
                self.availability(False)
                registered = [("Path metrics…", self.button, "Path")]
            else:
                registered = self.availability(available)

            def inspect(dialog):
                assert dialog.query.hasFocus()
                for query in ("metrics", "path metrics"):
                    dialog.query.clear()
                    QTest.keyClicks(dialog.query, query)
                    hits = [dialog.entries[dialog.results.item(i).data(Qt.UserRole)]
                            for i in range(dialog.results.count())]
                    assert hits == registered, (query, hits)
                if switch:
                    switch()
                    assert self.availability(True) == registered
                QTest.keyClick(dialog.query, Qt.Key_Return if accept else Qt.Key_Escape)
                assert not dialog.isVisible()

            def invoke():
                if keyboard:
                    QTest.keyClick(self.owner.focusWidget() or self.owner, Qt.Key_K, Qt.ControlModifier)
                else:
                    click(self.owner.commands)

            unexpected = []

            def watchdog():
                dialog = app.activeModalWidget()
                if isinstance(dialog, mill_metrics.MetricsDialog):
                    unexpected.append("A stale command opened a metrics sheet")
                    dialog.reject()

            timer = C.QTimer(self.owner)
            timer.setSingleShot(True)
            timer.timeout.connect(watchdog)
            if switch:
                timer.start(400)
            try:
                self.modal(invoke, CommandDialog, inspect)
                if switch:
                    watchdog()
                    assert not unexpected, unexpected
            finally:
                timer.stop()
                timer.deleteLater()

        def keyboard(self, button=None):
            button = self.button if button is None else button
            self.v.setFocus(Qt.OtherFocusReason)
            wait(self.v.hasFocus, "offscreen initial plot focus")
            for _ in range(100):
                if button.hasFocus():
                    break
                target = self.owner.focusWidget()
                assert target is not None
                QTest.keyClick(target, Qt.Key_Tab)
            assert button.hasFocus()
            QTest.keyClick(button, Qt.Key_Space)

        def close_button(self, dialog):
            buttons = [button for button in dialog.findChildren(W.QPushButton) if button.isVisible()]
            assert len(buttons) == 1 and buttons[0].text() == "Close", buttons
            return buttons[0]

        def details(self, *selection, position, source="Metric source", coverage="Through end marker",
                    stock=("No stock",), capture=None, playing=False, keyboard=False, change=None, partial=False):
            m, p = self.m, self.p
            before = self.state()
            assert self.owner.size() == C.QSize(self.width, self.height)

            def invoke():
                if playing:
                    click(p.play_button)
                    assert p.timer.isActive()
                if keyboard:
                    self.keyboard(p.evidence_button)
                else:
                    click(p.evidence_button)

            def inspect(dialog):
                assert dialog.windowTitle() == "Path evidence" and dialog.isModal()
                assert not p.timer.isActive() and self.state() == before
                assert dialog.width() <= self.owner.width() and dialog.height() <= self.owner.height()
                close = self.close_button(dialog)
                for widget in (dialog.document, dialog.selection, *dialog.facts.values(), close):
                    self.fits(widget, dialog)
                require(dialog.document.visible_text(), paths[self.name].name, f"Rev {m.editor.session.revision}",
                        "Unsaved changes" if m.editor.dirty() else "No unsaved edits")
                title = dialog.selection.visible_text()
                require(title, p.mode.currentText(), *selection)
                facts = {key: field.visible_text() for key, field in dialog.facts.items()}
                require(facts["Source"], "LinuxCNC" if p.ref_mode else m.profile.currentText(), source)
                require(facts["Coverage"], coverage)
                require(facts["Stock"], *stock)
                require(facts["Machine"], "Unknown")
                if position is None:
                    require(facts["Position"], "Unknown")
                    assert not re.search(r"\d", facts["Position"]), facts
                    self.no_readings(title, "Visit", "Leg")
                elif partial:
                    require(facts["Position"], position, "Partial opening")
                    self.no_readings(facts["Position"], "Program endpoint")
                else:
                    require(facts["Position"], position,
                            "Published endpoint" if p.ref_mode else "Program endpoint")
                if p.ref_mode:
                    assert p.stops.choice is None
                    self.no_readings(title, "Event", "L33", "Visit", "Leg")

                report, = dialog.findChildren(W.QPlainTextEdit)
                assert report.isVisible() and report.isReadOnly()
                assert report.accessibleName() == "Assumptions, coverage and exact digests"
                text = report.toPlainText()
                require(text, m.editor.session.original.digest, m.editor.session.working.digest, m.study.key,
                        "Profile scope", "100,000 events", "1 MiB", "180,000", "work offsets")
                if m.record:
                    require(text, sha256(m.record).hexdigest())
                if m.study.material:
                    require(text, sha256(m.study.material).hexdigest())
                if p.problem:
                    require(text, p.problem.reason)
                if capture:
                    self.capture(capture, dialog)
                if change:
                    change()
                else:
                    QTest.keyClick(close, Qt.Key_Escape)
                wait(lambda: not isValid(dialog) or not dialog.isVisible(), "closing Path evidence")

            self.modal(invoke, mill_workspace.StudyDetails, inspect)
            if not change:
                if keyboard:
                    wait(p.evidence_button.hasFocus, "offscreen focus return to Details")
                assert self.state() == before

        def sheet(self, check, *, action=None, capture=None, command=False, close_key=Qt.Key_Escape):
            self.availability(True)
            before = self.state()
            if capture:
                self.capture(capture + "-before")

            def inspect(dialog):
                assert isinstance(dialog, WorkspaceDialog) and dialog.windowTitle() == "Path metrics"
                assert dialog.isModal()
                close = self.close_button(dialog)
                wait(close.hasFocus, "offscreen metrics Close focus")
                wait(lambda: "assessed path" in normalized(visible_text(dialog))
                     and "calculating path metrics" not in normalized(visible_text(dialog)),
                     "metrics values", 2000)
                result = visible_text(dialog)
                # Reopening a portable review uses the review's own filename.
                document = cold.name if cold else paths[self.name].name
                assert self.m.editor.filename.text() == document
                require(result, document, self.p.mode.currentText(), self.m.profile.currentText(),
                        "selected event", "assessed path", SCOPE)
                assert re.search(r"\b(?:rev(?:ision)?\.?\s+)" + str(self.m.editor.session.revision) + r"\b",
                                 result, re.IGNORECASE), result
                label_widgets = [label for label in dialog.findChildren(W.QLabel)
                                 if label.isVisible() and label.text()]
                assert dialog.width() <= self.owner.width() and dialog.height() <= self.owner.height()
                for widget in (*label_widgets, close):
                    self.fits(widget, dialog)
                check(*re.split("assessed path", result, maxsplit=1, flags=re.IGNORECASE))
                assert self.state() == before
                if capture:
                    self.capture(capture + "-modal", dialog)
                QTest.keyClick(close, close_key)
                assert not dialog.isVisible()

            self.modal(action or (lambda: click(self.button)), mill_metrics.MetricsDialog, inspect,
                       delay=240 if command else 75)
            wait(self.button.hasFocus, "offscreen focus return to Path metrics")
            assert self.state() == before
            if capture:
                self.capture(capture + "-after")

        def feed(self, event, line, length, rate, seconds, *, visit=1, leg=1, arc=None,
                 totals=None, rapid=None, coverage=None, measured=None):
            unit = self.p.unit.currentData()
            scale = 25.4 if unit == "in" else 1

            def check(selected, assessed):
                require(selected, f"Event {event} · L{line} · Visit {visit} · Leg {leg}",
                        "Feed distance", "Programmed rate", "At stated feed rate")
                numeric(selected, length / scale, unit)
                numeric(selected, rate / scale, unit + "/min")
                numeric(selected, seconds, "s")
                if arc:
                    require(selected, arc)
                    if arc == "Visual XY arc":
                        self.no_readings(selected, "Interpolated visual XY arc")
                if totals:
                    require(assessed, "Feed distance", "At stated feed rates", "Rapid endpoint chords")
                    numeric(assessed, totals[0] / scale, unit)
                    numeric(assessed, totals[1], "s")
                if rapid is not None:
                    numeric(assessed, rapid / scale, unit)
                if coverage:
                    require(assessed, coverage)
                if measured:
                    for known, assessed_count in measured:
                        pattern = rf"(?<!\d){known}\s*(?:measured\s*)?(?:/|of)\s*{assessed_count}(?!\d)"
                        assert re.search(pattern, assessed, re.IGNORECASE), (pattern, assessed)

            return check

        def h_feed(self, event):
            length = {8: H8, 17: H17, 19: H19}[event]
            return self.feed(event, event, length, 600, length / 10,
                             arc="Interpolated visual XY arc" if event == 17 else None,
                             totals=H_TOTAL, coverage="Ended at L20" if self.m.study.mode == "xy_end"
                             else "Stopped at L20 · Assessed through L19", measured=((17, 17), (0, 1)))

        def transitions(self):
            for width in (1079, 1080, 1189, 1190, self.width):
                self.owner.resize(width, self.height)
                QTest.qWait(25)
                assert self.owner.size() == C.QSize(width, self.height)
                assert self.m.review.text() == ("Path" if width < 1080 else "Path review")
                assert bool(self.owner.commands.text()) == bool(self.owner.close_button.text()) == (width >= 1190)
                self.fits(self.button, self.owner)
                self.fits(self.p.evidence_button, self.owner)
                assert self.button.text() == "Path metrics…"

        def hidden(self):
            assert not self.button.isVisible()
            self.commands(available=False, keyboard=False)

        def immediate(self):
            p = self.p
            assert self.button.accessibleName() == "Path metrics"
            assert self.button.toolTip() == "Distances and feed equivalents for the current interpreted path"
            self.hidden()
            self.open("H", "xy_end")
            click(p.cameras["Iso"])
            self.v.setFocus(Qt.OtherFocusReason)
            original_zoom = self.v.zoom
            QTest.keyClick(self.v, Qt.Key_Equal)
            assert self.v.zoom != original_zoom
            combo(p.pace, 1)
            assert p.cameras["Iso"].isChecked()
            self.seek(8)
            for page in ("original", "working"):
                combo(p.mode, page)
                assert self.v.surface is None
                self.seek(8)
                for shown in (True, False):
                    self.panes(shown)
                    panes = "open" if shown else "closed"
                    self.sheet(self.h_feed(8), capture=f"h8-{page}-path-panes-{panes}")
            self.stock()
            self.panes(True)
            self.v.pin_cell(756)
            assert self.v.pin == 756 and p.probe.isVisible()
            self.transitions()
            self.seek(8)
            self.details("Event 8", "L8", position="X 62.158 Y -59.927 Z -3.31 mm",
                         stock=("Temporary", "Ø2 mm"), keyboard=True)
            for event in (8, 17):
                self.seek(event)
                self.sheet(self.h_feed(event), capture=f"h{event}-working-stock")
                assert self.v.pin == 756 and p.cameras["Iso"].isChecked()

            self.panes(False)
            click(p.display.buttons["depth"])
            self.seek(8)
            self.sheet(self.h_feed(8), action=self.keyboard, capture="h8-working-depth-panes-closed",
                       close_key=Qt.Key_Return)
            self.sheet(self.h_feed(8), action=lambda: self.commands(accept=True), command=True)
            token = p.metrics_token
            self.seek(17)
            self.seek(8)
            assert p.metrics_token is not None and p.metrics_token is not token
            self.commands(accept=True, switch=lambda: (self.seek(17), self.seek(8)))
            assert app.activeModalWidget() in (None, self.owner), "A stale command opened a metrics sheet"
            self.suspend_stock()
            self.persist()

        def suspend_stock(self):
            p = self.p
            before = self.state()
            ready, release, done = Event(), Event(), Event()
            solve = local.solve

            def wait_stock(*args, **kwargs):
                ready.set()
                try:
                    assert release.wait(10)
                    return solve(*args, **kwargs)
                finally:
                    done.set()

            try:
                with patch.object(local, "solve", wait_stock):
                    assert self.m.preview_stock(local.Setup(*H_SETUP[:3], 1000, interpolate_xy=True))
                    assert ready.wait(2)
                    self.commands(available=False, keyboard=False)
                    click(p.cancel_preview)
                    release.set()
                    assert done.wait(3)
            finally:
                release.set()
            self.availability(True)
            assert self.state() == before
            assert not self.m.preview_stock(local.Setup(*H_SETUP, interpolate_xy=False))
            self.availability(True)
            assert self.state() == before
            if p.dismiss_stock.isVisible():
                click(p.dismiss_stock)

        def persist(self):
            files = self.m.files
            self.seek(17)
            before = files.capture()
            assert files.drafts.protect()
            draft = files.drafts.entry.data
            review_pin = files.disclosure().pin
            receipt_pin = files.disclosure(receipt=True).pin
            self.sheet(self.h_feed(17))
            assert files.capture() == before and files.drafts.entry.data == draft
            assert files.disclosure().pin == review_pin and files.disclosure(receipt=True).pin == receipt_pin
            review, receipt = self.folder / "mixed.millreview", self.folder / "receipt.json"
            publish = mill_project.publish

            def observed_publish(*args, **kwargs):
                assert files.drafts.pending
                self.commands(available=False, keyboard=False)
                return publish(*args, **kwargs)

            with patch.object(mill_project, "publish", observed_publish):
                assert files.save_path(review, review_pin)
            assert files.save_path(receipt, receipt_pin, receipt=True)
            self.availability(True)
            assert mill_project.load(review) == mill_project.decode(draft) == before
            assert before.original == before.working == paths["H"].read_bytes()
            assert (before.event, before.line, before.page, before.display) == (16, 17, "working", "path")
            for data in (draft, review.read_bytes(), receipt.read_bytes()):
                assert not any(field in data.lower() for field in
                               (b"path metrics", b"feed_distance", b"feed_seconds", b"rapid_chord",
                                b"metrics_token", b"0.863", b"0.8189", b"100.762"))

        def profile_scope(self):
            from qcam_core.mill_scope import scope
            m = self.m
            button = m.scope_button
            session = m.editor.session
            before = (session.original, session.working, session.revision, session.selection, m.editor.dirty())
            expected = [("Profile scope…", button, "Program")]

            def registered():
                return [e for e in self.owner.actions_here() if e[1] is button]

            def inspect(dialog, mode, retire=False):
                assert dialog.windowTitle() == "Profile scope" and dialog.isModal()
                assert dialog is m._scope_dialog and dialog.parentWidget() is self.owner
                assert dict(scope(mode, detailed=True)) == {k: f.text() for k, f in dialog.fields.items()}
                self.fits(dialog.close_button, dialog)
                assert dialog.scroll.horizontalScrollBar().maximum() == 0
                for name, field in dialog.fields.items():
                    dialog.scroll.ensureWidgetVisible(field, 0, 2)
                    QTest.qWait(5)
                    assert field.isVisible() and field.wordWrap()
                    assert field.heightForWidth(field.width()) <= field.height() + 1, (name, field.size())
                    assert field.accessibleName() == name + ". " + field.text()
                    assert dialog.scroll.viewport().width() >= field.width()
                dialog.scroll.verticalScrollBar().setValue(0)
                if mode == "explicit" and not retire:
                    self.capture("profile-rules", dialog)
                if retire:
                    combo(m.profile, "xy")
                else:
                    QTest.keyClick(dialog.close_button, Qt.Key_Escape)
                assert not dialog.isVisible()

            assert button.isVisible() and button.isEnabled() and registered() == expected
            self.fits(button, self.owner)
            self.fits(m.run_button, self.owner)
            self.fits(m.note, self.owner)
            self.capture("profile-entry")
            # Ordinary keyboard arrival from the profile selection.
            m.profile.setFocus()
            wait(m.profile.hasFocus, "profile selector focus")
            QTest.keyClick(m.profile, Qt.Key_Tab)
            assert button.hasFocus()
            self.modal(lambda: QTest.keyClick(button, Qt.Key_Space), mill_workspace.ProfileScope,
                       lambda d: inspect(d, "explicit"))
            wait(button.hasFocus, "profile button focus after Escape")
            for mode in ("xy_end", "tplang", "project", "nominal_xyz"):
                combo(m.profile, mode)
                self.modal(lambda: click(button), mill_workspace.ProfileScope, lambda d: inspect(d, mode))
            combo(m.profile, "explicit")
            self.modal(lambda: click(button), mill_workspace.ProfileScope, lambda d: inspect(d, "explicit", True))
            assert m.profile.currentData() == "xy" and m._scope_dialog is None

            def choose(dialog, stale):
                QTest.keyClicks(dialog.query, "profile scope")
                results = [dialog.entries[dialog.results.item(i).data(Qt.UserRole)]
                           for i in range(dialog.results.count())]
                assert results == expected, results
                if stale:
                    combo(m.profile, "project")
                    combo(m.profile, "xy")
                QTest.keyClick(dialog.query, Qt.Key_Return)

            def invoke(stale):
                self.modal(lambda: click(self.owner.commands), CommandDialog, lambda d: choose(d, stale))

            # The action must be the bound control, hidden or disabled while unavailable.
            with patch.object(m, "show_scope", wraps=m.show_scope) as calls:
                with patch.object(mill_workspace.ProfileScope, "exec", return_value=W.QDialog.Rejected) as execute:
                    invoke(True)
                    execute.assert_not_called()
                assert not calls.called
            self.modal(lambda: invoke(False), mill_workspace.ProfileScope, lambda d: inspect(d, "xy"), delay=190)
            assert m._scope_dialog is None
            combo(m.profile, "explicit")
            assert before == (session.original, session.working, session.revision, session.selection, m.editor.dirty())
            assert m.study is None and m.job is None

        def limits_and_record(self):
            p = self.p
            self.open("B", "explicit")
            assert self.m.record == paths["B record"].read_bytes()
            self.panes(True)
            combo(p.unit, "mm")
            self.seek(25, 33)
            p.track.setFocus()
            QTest.keyClick(p.track, Qt.Key_Right)
            assert (p.index, p.line, p.track.value()) == (25, 33, 25)
            self.source(34)
            assert p.index == 26 and p.info.title.text() == "No event"
            self.source(33)
            assert p.index == 25 and "Visit 2" in p.info.link.text() and "Leg 3" in p.info.link.text()
            assert p.events[25].line == p.line and p.track.value() == p.view.index == 25
            click(p.focus_motion)
            QTest.qWait(50)
            pts = next(pts for _, i, pts in p.view._hits if i == 25)
            at = (pts[0] * .55 + pts[-1] * .45).toPoint()
            assert p.view.rect().contains(at)
            for ordinal in (25, 26, 25):
                QTest.mouseClick(p.view, Qt.LeftButton, pos=at)
                QTest.qWait(15)
                assert p.track.value() == p.view.index == p.index == ordinal, (ordinal, p.index, p.view._last)
                assert p.line == 33 and "Visit 2" in p.info.link.text()
            QTest.keyClick(p.view, Qt.Key_Home)
            self.panes(False)
            for event, visit in ((22, 1), (26, 2), (22, 1)):
                self.seek(event, 33)
                self.sheet(self.feed(event, 33, 50.8, 254, 12, visit=visit, leg=3, totals=(419.1, 99),
                                     rapid=1724.715992314514, coverage="Ended at L44",
                                     measured=((9, 9), (28, 29))),
                           capture=f"b-visit-{visit}" if event == 26 else None)
            self.details("Event 22", "L33", "Visit 1", "Leg 3", position="X 279.4 Y 25.4 Z -25.4 mm",
                         source="Inch source", capture="details-b", playing=True)
            combo(p.unit, "in")
            self.sheet(self.feed(22, 33, 50.8, 254, 12, leg=3, totals=(419.1, 99)))
            # A later visit to the very same line must retire the earlier evidence.
            self.details("Event 22", "L33", "Visit 1", "Leg 3", position="X 11 Y 1 Z -1 in",
                         source="Inch source", change=lambda: self.seek(26, 33))
            assert (p.index, p.line) == (25, 33)
            self.seek(22, 33)
            combo(p.mode, "record")
            assert p.ref_mode and p.events[p.index].record == 42
            assert p.info.tag.text() == "RECORD ROW 42"
            assert "Record row 42" in p.track.accessibleDescription()
            self.hidden()
            self.details("Row 42", position="X 11 Y 1 Z -1 in", source="Inch source",
                         coverage="published", capture="details-record")
            combo(p.mode, "original")
            assert (p.index, p.line) == (21, 33)
            self.sheet(self.feed(22, 33, 50.8, 254, 12, leg=3))
            # Changing copies also retires the dialog when both copies have the same selection.
            self.details("Event 22", "L33", "Visit 1", "Leg 3", position="X 11 Y 1 Z -1 in",
                         source="Inch source", change=lambda: combo(p.mode, "working"))
            assert (p.mode.currentData(), p.index, p.line) == ("working", 21, 33)

            self.open("D", "explicit")
            assert self.m.record == paths["D record"].read_bytes()
            assert (p.index, p.line, len(p.events)) == (-1, 1, 0)
            self.sheet(lambda selected, assessed: (
                require(selected, "L1", "No assessed event on this line"),
                require(assessed, "Stopped at L1", "No assessed lines", "No feed events", "No rapid events")),
                capture="d-first-blocker")
            self.details("Stopped at L1", position=None, source="No evaluated state",
                         coverage="No assessed lines")
            combo(p.mode, "record")
            assert p.ref_mode and p.events
            assert f"Record row {p.events[p.index].record}" in p.track.accessibleDescription()
            self.hidden()

            self.open("Dowel", "project")
            combo(p.unit, "mm")
            self.panes(True)
            assert p.problem and p.problem.line == p.line == 5 and p.index == 3 and not p.indices
            assert p.view.point is None
            assert p.info.link.text() == "Partial position through L4"
            assert p.info.axis_caption.text() == "KNOWN AXES"
            assert tuple(w.text() for w in p.info.axes) == ("-5", "—", "1")
            require(p.track.accessibleDescription(), "Partial position through L4", "X -5 mm", "Y unknown", "Z 1 mm")
            require(p.info.alert.text(), p.problem.reason, "known XYZ starting position")
            self.capture("dowel-blocked")
            self.details("Stopped at L5", position=None, source="No evaluated state",
                         coverage="Stopped at L5 · Assessed through L4")
            self.seek(4)
            assert p.info.link.text() == "Partial opening position"
            self.details("Event 4", position="X -5 Y unknown Z 1 mm", coverage="Stopped at L5",
                         partial=True, capture="dowel-known")
            self.seek(3)
            assert tuple(w.text() for w in p.info.axes) == ("—", "—", "1")
            require(p.track.accessibleDescription(), "X unknown", "Y unknown", "Z 1 mm")
            self.seek(2)
            assert all(w.text() == "—" for w in p.info.axes)
            self.no_readings(p.track.accessibleDescription(), "Partial opening", "Partial position")

            self.open("H", "xy")
            combo(p.unit, "mm")
            self.panes(True)
            self.seek(19)
            self.source(20)
            assert (p.index, p.line) == (18, 20)
            assert "No evaluated state" in p.info.motion.text() and p.info.arc.isHidden()
            assert "/min" not in p.info.motion.text() and p.problem.reason in p.info.alert.text()
            self.sheet(lambda selected, assessed: (
                require(selected, "L20", "No assessed event on this line", "Last assessed frame · Event 19 · L19"),
                require(assessed, "Stopped at L20 · Assessed through L19"),
                self.no_readings(selected, "Feed distance", "Programmed rate")), capture="h20-stopped")
            self.details("Stopped at L20", position=None, source="No evaluated state",
                         coverage="Stopped at L20", capture="details-blocker")
            self.seek(19)
            self.sheet(self.h_feed(19))
            self.open("H", "xy_end")
            self.seek(20)
            self.sheet(lambda selected, assessed: (
                require(selected, "Event 20 · L20 · Visit 1 · Leg 1", "No motion"),
                require(assessed, "Ended at L20")), capture="h20-ended")
            self.seek(2)
            self.sheet(lambda selected, assessed: (
                require(selected, "Event 2 · L2", "Start unknown"),
                require(assessed, "Rapid endpoint chords", "Unavailable"),
                self.no_readings(selected, "Programmed rate", "At stated feed rate")))
            self.seek(6)
            self.sheet(self.feed(6, 6, .103008369779293, 120000, .103008369779293 / 2000,
                                 arc="Interpolated visual XY arc"))

            self.open("J", "xy")
            self.seek(9)
            self.sheet(self.feed(9, 9, 5 * pi, 250, 5 * pi * 60 / 250, arc="Visual XY arc",
                                 totals=(215.558062159629, 51.733934918311),
                                 coverage="No end marker · Assessed through L10", measured=((8, 8), (0, 1))),
                       capture="j9-visual-arc")
            self.details("Event 9", "L9", position="X 40 Y 10 Z 0 mm", coverage="No end marker")
            self.open("R", "tplang")
            self.panes(True)
            self.source(12)
            assert (p.index, p.line) == (9, 12)
            assert "No evaluated state" in p.info.motion.text() and p.info.arc.isHidden()
            self.sheet(lambda selected, assessed: (
                require(selected, "L12", "No assessed event on this line", "Last assessed frame · Event 10 · L11"),
                require(assessed, "Ended at L324"),
                self.no_readings(selected, "Rapid endpoint chord", "Programmed rate")), capture="r-carried")
            self.seek(25, 29)
            self.sheet(lambda selected, assessed: (
                require(selected, "Event 25 · L29 · Visit 1 · Leg 1", "Rapid endpoint chord"),
                numeric(selected, 1.281231918168604, "mm"),
                self.no_readings(selected, "Programmed rate", "At stated feed rate")), capture="r-rapid")
            self.source(12)
            self.details("No event", "L12", position=None, source="No evaluated state",
                         change=lambda: self.m.editor.open_path(paths["J"]))
            assert self.m.study is None and self.m.editor.session.original.digest == ARCS["J"][1]

        def distinct_paths(self):
            self.open("H", "xy_end")
            m, p = self.m, self.p
            editor = m.editor
            session = editor.session
            original = session.original
            self.seek(8)
            previous_token = p.metrics_token
            with patch.object(mill_metrics, "measure", wraps=mill_metrics.measure) as calls:
                click(p.edit_button)
                assert session.selection == 8 and session.working is original
                span = original.lines[7]
                # The ordinary line editor adds and undoes one inert trailing space.
                editor.editor.setText(editor.editor.text() + " ")
                assert editor.apply_button.isEnabled() and editor._pending()
                assert p.metrics_token is None and not m.review.isEnabled()
                self.hidden()
                assert session.working is original and calls.call_count == 0
                click(editor.apply_button)
                assert editor.dirty() and not editor._pending() and m.study is None
                working = session.working
                assert session.original is original and working is not original
                assert working.data == original.data[:span.end] + b" " + original.data[span.end:]
                click(m.run_button)
                self.ready()
                study = m.study
                assert study.original is not study.working and study.original.review is not study.working.review
                self.seek(8)
                self.details("Event 8", "L8", position="X 62.158 Y -59.927 Z -3.31 mm")
                expected_reviews = []
                for page, path, snapshot in (("working", study.working, working),
                                             ("original", study.original, original),
                                             ("working", study.working, working)):
                    combo(p.mode, page)
                    self.seek(8)
                    token = p.metrics_token
                    assert token is not None and token is not previous_token
                    assert p.run is path and p.lines.records.snapshot is snapshot
                    assert path.review.sha256 == snapshot.digest
                    self.sheet(self.h_feed(8))
                    expected_reviews.append(path.review)
                    previous_token = token
                assert len(calls.call_args_list) == len(expected_reviews)
                for call, review in zip(calls.call_args_list, expected_reviews, strict=True):
                    assert call.args[0] is review

                click(p.edit_button)
                click(editor.undo_button)
                assert session.working is original and not editor.dirty() and m.study is None
                click(m.run_button)
                self.ready()
                assert m.study.original is m.study.working and m.study.working.review is not study.working.review
                self.seek(8)
                self.sheet(self.h_feed(8))
                assert calls.call_count == 4 and calls.call_args.args[0] is m.study.working.review
            assert paths["H"].read_bytes() == original.data

        def paired_coverage(self):
            self.open("F", "tplang")
            m, p, v = self.m, self.p, self.v
            assert m.study.coverage is not None and m.study.material == paths["F stock"].read_bytes()
            assert m.study.pitch == 250 and p.local_preview is None
            if p.display.currentData() != "stock":
                click(p.display.buttons["stock"])
            self.seek(71)
            click(p.cameras["Iso"])
            original_zoom = v.zoom
            QTest.keyClick(v, Qt.Key_Equal)
            assert v.zoom != original_zoom
            stock_camera = v.yaw, v.pitch, v.zoom, v.pan.x(), v.pan.y()
            surface = v.surface
            assert surface and surface.result is m.study.removal
            first, stop = surface.result.offsets[70:72]
            assert stop > first
            cells = memoryview(surface.result.ids).cast("I")
            pin = cells[(first + stop) // 2]
            v.pin_cell(pin)

            token = p.metrics_token
            click(p.display.buttons["coverage"])
            assert p.metrics_token is not None and p.metrics_token is not token
            assert p.display.currentData() == "coverage" and v.surface is surface and v.pin == pin
            assert p.cameras["XY"].isChecked() and (v.yaw, v.pitch) == (0, 90)
            assert all(not p.cameras[name].isEnabled() for name in ("Iso", "XZ", "YZ"))
            state = self.state()
            for key in (Qt.Key_1, Qt.Key_3, Qt.Key_4):
                QTest.keyClick(v, key)
                assert self.state() == state
            frame = surface.frame
            assert surface.mode == "coverage" and frame.index == p.index == 70 and frame.mask[pin]
            # The pinned program sets F400 at L2, then moves X -50 to X50 at L71.
            self.sheet(self.feed(71, 71, 100, 400, 15), capture="f71-working-coverage")
            self.details("Event 71", "L71", position="X 50 Y -50 Z -3 mm", stock=("Paired", "cylindrical"))
            assert self.state() == state and surface.frame == frame and v.pin == pin

            click(p.display.buttons["stock"])
            assert p.display.currentData() == "stock" and surface.mode == "stock" and v.surface is surface
            assert (p.index, p.line, v.pin) == (70, 71, pin) and p.cameras["Iso"].isChecked()
            assert (v.yaw, v.pitch, v.zoom, v.pan.x(), v.pan.y()) == stock_camera

        @staticmethod
        def no_readings(section, *labels):
            assert all(normalized(label) not in normalized(section) for label in labels), section

        def lifecycle(self):
            m, p = self.m, self.p
            self.open("H", "xy_end")
            self.seek(8)
            combo(p.pace, 1)
            click(p.play_button)
            assert p.timer.isActive()
            self.availability(False)
            self.commands(during_play=True)
            assert not p.timer.isActive()
            self.availability(True)

            click(m.program)
            self.hidden()
            click(m.machine_button)
            self.hidden()
            click(m.fixture_button)
            self.hidden()
            # This input has no paired passes. Exercise the actual shell page transition.
            m.pages.setCurrentWidget(m.passes)
            self.hidden()
            click(m.review)
            self.availability(True)
            self.seek(8)

            def fail(*args, **kwargs):
                raise ValueError("Path calculation witness")

            def report_failure(dialog):
                wait(lambda: "Path calculation witness" in visible_text(dialog), "failed calculation")
                self.no_readings(visible_text(dialog), "Feed distance", "At stated feed rates")
                QTest.keyClick(self.close_button(dialog), Qt.Key_Escape)

            with patch.object(mill_metrics, "measure", fail):
                self.modal(lambda: click(self.button), mill_metrics.MetricsDialog, report_failure)
            self.sheet(self.h_feed(8))
            self.recheck()

            def away_and_back():
                self.seek(17)
                self.seek(8)

            for name, change in (("escape", None),
                                 ("seek-away-back", away_and_back),
                                 ("page", m.show_editor),
                                 ("replace", lambda: self.open("J", "xy")),
                                 ("hide", self.owner.hide)):
                self.delayed(name, change)
                if name == "page":
                    self.hidden()
                if name == "hide":
                    assert p.metrics_token is None
                    self.owner.show()
                    self.owner.activateWindow()
                    wait(self.owner.isActiveWindow, "offscreen owner after hide")
                if name in ("page", "replace", "hide"):
                    self.open("H", "xy_end")
                self.seek(8)
                self.sheet(self.h_feed(8))

        def recheck(self):
            started, release = Event(), Event()
            build = mill_workspace.build
            study = self.m.study
            original_token = self.p.metrics_token

            def deferred(*args, **kwargs):
                started.set()
                assert release.wait(5)
                return build(*args, **kwargs)

            try:
                with patch.object(mill_workspace, "build", deferred):
                    self.m.request(page="working", selection=(7, 8), recheck=True)
                    assert started.wait(2)
                    self.commands(available=False, keyboard=False)
                    release.set()
                    self.ready()
            finally:
                release.set()
            assert self.m.study is not study
            assert self.p.metrics_token is not None and self.p.metrics_token is not original_token
            assert (self.p.index, self.p.line) == (7, 8)

        def delayed(self, name, change):
            ready, release, done = Event(), Event(), Event()
            fresh_ready, fresh_release = Event(), Event()
            calls = []
            measure = mill_metrics.measure
            before, token = self.state(), self.p.metrics_token

            def defer(review, *, cancelled=None):
                report = measure(review)
                calls.append((review, cancelled))
                if len(calls) == 2:
                    fresh_ready.set()
                    assert fresh_release.wait(10)
                    return report
                ready.set()
                try:
                    assert release.wait(10)
                    return report
                finally:
                    done.set()

            def inspect(dialog):
                assert ready.wait(2)
                require(visible_text(dialog), "Calculating path metrics…")
                close = self.close_button(dialog)
                wait(close.hasFocus, "offscreen Close focus during calculation")
                assert len(calls) == 1 and calls[0][0] is self.p.run.review
                self.capture(f"h8-{name}-calculating", dialog)
                if change is None:
                    QTest.keyClick(close, Qt.Key_Escape)
                else:
                    change()
                wait(lambda: not isValid(dialog) or not dialog.isVisible(), f"closing on {name}")
                assert calls[0][1] is not None and calls[0][1](), name
                if change is not None:
                    assert self.p.metrics_token is not token, name
                if name in ("escape", "seek-away-back"):
                    assert self.state() == before, name
                if name == "seek-away-back":
                    self.reopen_during_reply(fresh_ready, fresh_release, release, done)
                    assert len(calls) == 2 and calls[0][0] is calls[1][0]
                else:
                    release.set()
                    assert done.wait(2)
                QTest.qWait(25)
                assert app.activeModalWidget() in (None, self.owner), name

            try:
                with patch.object(mill_metrics, "measure", defer):
                    self.modal(lambda: click(self.button), mill_metrics.MetricsDialog, inspect)
            finally:
                release.set()
                fresh_release.set()

        def reopen_during_reply(self, fresh_ready, fresh_release, old_release, old_done):
            def inspect(dialog):
                assert fresh_ready.wait(2)
                require(visible_text(dialog), "Calculating path metrics…")
                old_release.set()
                assert old_done.wait(2)
                QTest.qWait(65)
                assert dialog.isVisible()
                require(visible_text(dialog), "Calculating path metrics…")
                self.no_readings(visible_text(dialog), "Feed distance")
                fresh_release.set()
                wait(lambda: "3.3179 mm" in visible_text(dialog), "fresh readings after the stale reply")
                QTest.keyClick(self.close_button(dialog), Qt.Key_Escape)

            self.modal(lambda: click(self.button), mill_metrics.MetricsDialog, inspect)

        def reopen(self, path):
            self.name = "H"
            measure = mill_metrics.measure
            with patch.object(mill_metrics, "measure", wraps=measure) as calls:
                assert self.m.files.open_path(path)
                self.ready()
                assert self.p.mode.currentData() == "working" and self.p.display.currentData() == "path"
                assert (self.p.index, self.p.line, self.p.track.value()) == (16, 17, 16)
                assert self.p.local_preview is self.v.surface is None
                assert self.m.files.capture() == mill_project.load(path)
                self.availability(True)
                assert calls.call_count == 0
                self.sheet(self.h_feed(17))
                assert calls.call_count == 1

    if cold:
        case = Case(1024, 680)
        try:
            case.reopen(cold)
        finally:
            case.dispose()
        return

    for width, height in ((1024, 680), (1440, 900)):
        case = Case(width, height)
        try:
            with patch.object(mill_metrics, "measure", wraps=mill_metrics.measure) as calls:
                case.immediate()
                assert calls.call_count == 9, calls.call_count
            case.limits_and_record()
            case.distinct_paths()
            case.paired_coverage()
            case.lifecycle()
        finally:
            case.dispose()


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("public_mill", type=Path)
    parser.add_argument("arc_candidates", type=Path)
    parser.add_argument("--views", type=Path)
    parser.add_argument("--cold-root", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    assert os.environ.get("QT_QPA_PLATFORM") == "offscreen", "Use tools/quiet_check.py"
    public = args.public_mill.resolve(strict=True)
    candidates = args.arc_candidates.resolve(strict=True)
    paths = pin_paths(public, candidates)
    views = args.views.resolve() if args.views else None
    cold = args.cold_root
    if cold:
        assert views is None and cold == cold.resolve(strict=True) and cold.is_absolute()
        assert cold.name.startswith("qcam-metrics-") and not cold.is_relative_to(ROOT)
        assert Path.home().resolve() == cold / "cold-home"
    else:
        assert Path.home().name.startswith("qcam-check-")
    if views:
        assert not any(views.is_relative_to(root) for root in (ROOT, public, candidates))
        views.mkdir(mode=0o700)

    runpy.run_path(str(ROOT / "launch.py"))["verify"]()
    sys.path.insert(0, str(ROOT))

    from qcam_native.qt_compat import QtCore as C, QtWidgets as W

    app = W.QApplication([])
    assert app.platformName() == "offscreen"
    try:
        if cold:
            output = cold / "1024" / "mixed.millreview"
            assert output.is_file() and not output.is_symlink() and output.stat().st_uid == os.geteuid()
            native(app, paths, None, Path.home(), cold=output)
            return
        with TemporaryDirectory(prefix="qcam-metrics-") as temporary:
            scratch = Path(temporary).resolve()
            native(app, paths, views, scratch)
            home = scratch / "cold-home"
            home.mkdir(mode=0o700)
            env = dict(os.environ, QT_QPA_PLATFORM="offscreen", HOME=str(home), TMPDIR=str(home),
                       XDG_DATA_HOME=str(home), XDG_CACHE_HOME=str(home), XDG_CONFIG_HOME=str(home))
            subprocess.run([sys.executable, "-IB", str(Path(__file__).resolve()), str(public),
                            str(candidates), "--cold-root", str(scratch)], cwd=ROOT, env=env, check=True,
                           stdin=subprocess.DEVNULL, timeout=45)
    finally:
        C.QCoreApplication.sendPostedEvents(None, C.QEvent.Type.DeferredDelete)
        app.quit()
        assert pin_paths(public, candidates) == paths
    for width in (1024, 1440):
        print("PASS offscreen path metrics", width, flush=True)


if __name__ == "__main__":
    main()

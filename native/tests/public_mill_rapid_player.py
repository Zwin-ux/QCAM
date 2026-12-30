"""Exercise Compare rapid in the offscreen Mill player with pinned public inputs."""
import argparse
from hashlib import sha256
from math import isclose
import os
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
PUBLIC = {
    "R": ("camotics/tests/tplTests/RotateTest/expect/stdout",
          "66c2699e3bc70606346e0add234d5a874967affd0c3feb3673b29f86d0e6fba0"),
    "A": ("camotics/tests/tplTests/SquareTest/expect/stdout",
          "bdc846019d398f837cc8875c67d785d2631885a91aa5a297be94379df216bc58"),
    "B": ("linuxcnc/tests/interp/g81/g17/g98/g17-g98-g81.ngc",
          "d17f3733f49379b4273924c9186876b0ed444109e911cfa6461e4c785da64f20"),
    "B record": ("linuxcnc/tests/interp/g81/g17/g98/expected",
                 "d5817727fc68f385b1645d62dea4b5e03fa56b44ea1ccb09a96302e6e061a0b6"),
    "C": ("linuxcnc/tests/interp/good/good-arc.small.metric.center-format.ngc",
          "e9d0dcf149f31edf40506beb3071ae6736f443e4c34d458d6e522aab1f6d058a"),
    "C record": ("linuxcnc/tests/interp/good/good-arc.small.metric.center-format.ngc.expected",
                 "b2ed9540fd37e1776b54bb0dce499f974460f2f95119bf42fd23186bcbb8af2b"),
    "F": ("camotics/tests/tplTests/StarTest/expect/stdout",
          "97f4176de479deabe512a768c3c116272a132e0a03a8bf420553c139ea3c6a5b"),
    "F stock": ("camotics/tests/tplTests/StarTest/data/project.xml",
                "44b7abc43180e7c4c491ff91e3cbf52df7b503200d71d50718ed8cdba4e9f129"),
}
ARCS = {
    "H": ("bug424_long.ngc", "61c9cb2fa8f87658f1b8c2e7af02c9a0fd25eb7df3a7dd3fd40ce538f334cbd4"),
    "J": ("g2-arc.gcode", "087814e847174be097090748f853d71ff2a6d10ea1ec9ecc0a5fbcad3b558aef"),
}
MODES = {"R": "tplang", "A": "tplang", "B": "explicit", "C": "xy",
         "F": "tplang", "H": "xy_end", "J": "xy_end"}
R_STOCK = ((-2, -2, -1), (52, 28, 1), 2, 125)
A_STOCK = ((0, 0, -4), (12, 12, 0), 2, 1000)
B_STOCK = ((274.4, 20.4, -5), (310.4, 56.4, 0), 2, 1000)
H_STOCK = ((53, -65, -5), (65, -53, 1), 2, 250)
CATEGORIES = (("empty", "At floor"), ("above", "Face above"), ("near", "Near equal"),
              ("below", "Face below"), ("edge", "Edge unresolved"))


def pin_paths(public, candidates):
    paths = {}
    for root, pins in ((public, PUBLIC), (candidates, ARCS)):
        for name, (relative, digest) in pins.items():
            path = root / relative
            assert sha256(path.read_bytes()).hexdigest() == digest, f"Changed public input {name}"
            paths[name] = path
    return paths


def tidy(value):
    return " ".join(value.casefold().split())


def native(paths, views, scratch):
    from PySide6.QtTest import QTest
    from qcam_core import mill_local_stock as local, mill_project
    from qcam_native import mill_workspace
    from qcam_native.design import MATERIAL, MILL_LABEL_BREAK
    from qcam_native.mill_local_stock import StockDialog
    from qcam_native.mill_rapid import RapidDialog, rapid
    from qcam_native.navigation import CommandDialog
    from qcam_native.qt_compat import Qt, QtCore as C, QtGui as G, QtWidgets as W
    from qcam_native.recovery import DraftShelf
    from qcam_native.review_window import ReviewWindow
    from qcam_native.workspace import MainWindow

    app = W.QApplication([])
    assert app.platformName() == "offscreen"

    def wait(predicate, reason, ms=25000):
        for _ in range(ms // 10):
            if predicate():
                return
            QTest.qWait(10)
        raise AssertionError(f"Timed out waiting for {reason}")

    def clicked(button):
        assert button.isVisible() and button.isEnabled(), button.accessibleName()
        assert button.visibleRegion().contains(button.rect().center()), button.accessibleName()
        QTest.mouseClick(button, Qt.LeftButton)

    def label_text(widget, phrase):
        assert tidy(phrase) in tidy(widget.text()), (phrase, widget.text())
        assert tidy(phrase) in tidy(widget.accessibleName()), (phrase, widget.accessibleName())

    def pixel_near(image, dpr, x, y, color, tolerance=72):
        px, py = round(x * dpr), round(y * dpr)
        if not 0 <= px < image.width() or not 0 <= py < image.height():
            return False
        got = image.pixelColor(px, py)
        return sum(abs(a - b) for a, b in zip(got.getRgb()[:3], color.getRgb()[:3])) <= tolerance

    class Case:
        def __init__(self, width, height):
            self.width, self.height = width, height
            self.folder = scratch / str(width)
            self.folder.mkdir(mode=0o700)
            self.main = MainWindow(reader_python=Path(os.environ["QCAM_READER_PYTHON"]),
                                   recovery=DraftShelf(self.folder / "Drafts").new())
            self.main.resize(width, height)
            self.main.show()
            self.owner = self.new_owner()
            self.m = self.owner.mill
            self.p = self.m.player
            self.v = self.p.view
            self.button = self.p.compare_rapid

        def new_owner(self):
            owner = ReviewWindow(self.main)
            owner.setModal(True)
            owner.resize(self.width, self.height)
            owner.show()
            owner.activateWindow()
            wait(owner.isActiveWindow, "offscreen Mill owner", 2000)
            return owner

        def dispose(self):
            self.m.cancel()
            self.owner.hide()
            self.owner.deleteLater()
            self.main.hide()
            self.main.deleteLater()
            C.QCoreApplication.sendPostedEvents(None, C.QEvent.Type.DeferredDelete)

        def modal(self, trigger, kind, inspect, *, delay=70):
            errors, visits = [], []

            def active():
                dialog = app.activeModalWidget()
                visits.append(type(dialog).__name__)
                try:
                    assert isinstance(dialog, kind), visits
                    assert dialog.parentWidget().window() is self.owner and dialog.isModal()
                    wait(dialog.isActiveWindow, "active modal", 1500)
                    inspect(dialog)
                except Exception as exc:
                    errors.append(exc)
                finally:
                    if isinstance(dialog, W.QDialog) and dialog is not self.owner and dialog.isVisible():
                        dialog.reject()

            timer = C.QTimer(self.owner)
            timer.setSingleShot(True)
            timer.timeout.connect(active)
            timer.start(delay)
            try:
                trigger()
                if errors:
                    raise errors[0]
                assert visits == [kind.__name__], visits
            finally:
                timer.stop()
                timer.deleteLater()
            QTest.qWait(20)

        def wait_study(self, workspace=None):
            m = workspace or self.m
            wait(lambda: m.job is None, "Mill study or temporary stock")
            assert m.player.isVisible() and m.player.study is m.study and m._current(m.study)
            assert not m.player.timer.isActive()

        def open(self, name, *, mode=None, record=True):
            m = self.m
            m.show_editor()
            assert m.editor.open_path(paths[name]), (name, m.editor.status.text())
            m.profile.setCurrentIndex(m.profile.findData(mode or MODES[name]))
            assert m.profile.currentData() == (mode or MODES[name])
            if record:
                clicked(m.run_button)
                self.wait_study()
            else:
                with patch.object(mill_workspace, "record_bytes", return_value=None):
                    clicked(m.run_button)
                    self.wait_study()

        def stock(self, setup, *, wait_for_result=True, reject_input=False, interpolate=False):
            lo, hi, diameter, pitch = setup

            def enter(dialog):
                if reject_input:
                    before = self.p.local_preview
                    dialog.maximum[0].clear()
                    QTest.keyClicks(dialog.maximum[0], str(before.setup.lo[0]))
                    assert not dialog.preview.isEnabled() and dialog.issue.isVisible()
                    QTest.keyClick(dialog, Qt.Key_Escape)
                    return
                fields = (*dialog.minimum, *dialog.maximum, dialog.diameter)
                for field, value in zip(fields, (*lo, *hi, diameter)):
                    field.setFocus()
                    field.selectAll()
                    QTest.keyClicks(field, str(value))
                dialog.spacing.setCurrentIndex(dialog.spacing.findData(pitch))
                if interpolate:
                    assert dialog.interpolate is not None
                    if not dialog.interpolate.isChecked():
                        dialog.interpolate.setFocus()
                        QTest.keyClick(dialog.interpolate, Qt.Key_Space)
                    assert dialog.interpolate.isChecked() and dialog.preview.isEnabled(), dialog.issue.text()
                else:
                    assert dialog.interpolate is None
                clicked(dialog.preview)

            self.modal(lambda: clicked(self.p.local_stock), StockDialog, enter)
            if wait_for_result and not reject_input:
                self.wait_study()
                preview, surface = self.p.local_preview, self.v.surface
                assert preview.setup == local.Setup(*setup, interpolate_xy=interpolate)
                assert surface.result is preview.removal and surface.cursor.index == self.p.index

        def seek(self, event):
            self.p.seek(event - 1)
            assert self.p.index == event - 1 and not self.p.timer.isActive()

        def line_event(self):
            event = self.p.events[self.p.index]
            return self.p.index + 1, self.p.line, event.occurrence, event.leg

        def display(self, name):
            clicked(self.p.display.buttons[name])
            assert self.p.display.currentData() == name

        def page(self, name):
            self.p.mode.setCurrentIndex(self.p.mode.findData(name))
            assert self.p.mode.currentData() == name

        def panes(self, opened):
            for pane in (self.p.left_button, self.p.side_button):
                if pane.isChecked() != opened:
                    clicked(pane)
                assert pane.isChecked() == opened

        def capture(self, name, widget=None):
            if views:
                widget = widget or self.owner
                if isinstance(widget, RapidDialog) and widget.result_data is not None:
                    self.text_fits(widget)
                file = views / f"{name}-{self.width}.png"
                assert widget.grab().save(str(file)), file.name
                file.chmod(0o600)

        def unobscured(self, widget, owner):
            assert widget.isVisible(), widget.accessibleName()
            assert widget.visibleRegion().boundingRect() == widget.rect(), (
                widget.accessibleName(), widget.rect(), widget.visibleRegion().boundingRect())
            assert owner.rect().contains(C.QRect(widget.mapTo(owner, C.QPoint()), widget.size()))

        def fit(self):
            p = self.p
            file = self.m.files.button
            self.unobscured(file, self.owner)
            assert file.geometry().right() < self.m.examples.button.geometry().left()
            assert file.width() >= file.fontMetrics().horizontalAdvance(file.text()) + 16, (
                file.width(), file.text(), file.sizeHint())
            for widget in (self.button, p.this_feed, p.local_stock, p.track, *p.cameras.values(),
                           *p.changes.values()):
                self.unobscured(widget, self.owner)
            assert self.v.width() >= 450, (self.owner.width(), p.width(), self.v.width())
            assert p.this_feed.text() == "This feed"
            expected = "Rapid…" if p.width() < MILL_LABEL_BREAK else "Compare rapid…"
            assert self.button.text() == expected
            assert self.button.accessibleName() == "Compare rapid with temporary stock"
            assert self.button.fontMetrics().horizontalAdvance(expected) + 8 <= self.button.width(), (
                self.owner.width(), expected, self.button.width(), self.button.sizeHint(),
                p.cut_steps.width(), p.cut_steps.sizeHint())

        def state(self, *, panes=None):
            p, v = self.p, self.v
            surface = v.surface
            grid = surface.result
            cursor = surface.cursor
            if panes is None:
                panes = p.left_button.isChecked(), p.side_button.isChecked()
            return (self.line_event(), p.mode.currentData(), p.display.currentData(), p.unit.currentData(),
                    (v.yaw, v.pitch, v.zoom, v.pan.x(), v.pan.y()), v.pin, p.this_feed.isChecked(),
                    v.feed_active, v.feed_frame, *panes,
                    dict(p.stops.choice.filters), self.m.editor.session.revision, self.m.editor.dirty(),
                    p.local_preview.key, id(cursor), cursor.index, cursor.volume,
                    sha256(cursor.heights.tobytes()).digest(),
                    grid.offsets, grid.volumes, tuple(surface.history(v.pin)) if v.pin is not None else (),
                    p.timer.isActive())

        def availability(self, *, visible, enabled=False, reason=None):
            assert self.button.isVisible() == visible, (self.p.index, self.p.line, visible)
            assert bool(self.p.rapid_token) == enabled
            if visible:
                assert self.button.isEnabled() == enabled
            if reason:
                assert tidy(reason) in tidy(self.button.toolTip()), self.button.toolTip()
                assert tidy(reason) in tidy(self.button.accessibleDescription())
            actual = [entry for entry in self.owner.actions_here() if entry[1] is self.button]
            assert actual == ([("Compare rapid…", self.button, "Stock")] if enabled else [])
            assert self.m.rapid_dialog is None
            return actual

        def command(self, *, enabled=True, activate=False, stale=None):
            actual = [entry for entry in self.owner.actions_here() if entry[1] is self.button]
            assert bool(actual) == enabled
            before = self.p.rapid_token

            def choose(dialog):
                assert dialog.query.hasFocus()
                for query in ("rapid", "compare rapid", "stock rapid"):
                    dialog.query.clear()
                    QTest.keyClicks(dialog.query, query)
                    hits = [dialog.entries[dialog.results.item(i).data(Qt.UserRole)]
                            for i in range(dialog.results.count())]
                    assert [entry for entry in hits if entry[1] is self.button] == actual, (query, hits)
                    assert all(button.isVisibleTo(self.owner) and button.isEnabled() for _, button, _ in hits)
                # Review rapids may still be available on a comment or an
                # unknown start. Check Return with the exact action query.
                dialog.query.clear()
                QTest.keyClicks(dialog.query, "compare rapid")
                assert dialog.results.count() == int(enabled)
                if stale:
                    stale()
                    assert self.p.rapid_token is not None and self.p.rapid_token is not before
                    assert [entry for entry in self.owner.actions_here() if entry[1] is self.button] == actual
                    QTest.keyClick(dialog.query, Qt.Key_Return)
                elif activate:
                    QTest.keyClick(dialog.query, Qt.Key_Return)
                else:
                    if not enabled:
                        QTest.keyClick(dialog.query, Qt.Key_Return)
                        assert dialog.isVisible() and dialog.results.count() == 0
                    QTest.keyClick(dialog.query, Qt.Key_Escape)

            trigger = lambda: QTest.keyClick(self.owner.focusWidget() or self.owner, Qt.Key_K, Qt.ControlModifier)
            self.modal(trigger, CommandDialog, choose)
            assert self.m.rapid_dialog is None and self.owner.isVisible()

        def keyboard_trigger(self):
            self.v.setFocus(Qt.TabFocusReason)
            wait(self.v.hasFocus, "offscreen focus before rapid activation", 1500)
            visited = set()
            while not self.button.hasFocus():
                target = self.owner.focusWidget()
                assert target is not None and target not in visited, "Compare rapid was skipped in the tab order"
                visited.add(target)
                QTest.keyClick(target, Qt.Key_Tab)
            QTest.keyClick(self.button, Qt.Key_Space)

        def settled(self, dialog, counts):
            wait(lambda: dialog.result_data is not None, "rapid comparison")
            result = dialog.result_data
            assert dialog is self.m.rapid_dialog and not self.button.isEnabled() and self.p.rapid_token is None
            assert dialog.close_button.text() == "Close" and dialog.key.isEnabled()
            assert result.count == sum(counts)
            if result.count == 1:
                assert dialog.summary.text().splitlines()[0] == "1 sample center"
                label_text(dialog.summary, "1 sample center")
            else:
                label_text(dialog.summary, f"{result.count:,} sample centers")
            for (field, title), expected in zip(CATEGORIES, counts):
                assert getattr(result, field) == expected, (field, getattr(result, field), expected)
                label_text(dialog.summary, f"{title} {expected:,}")
            assert dialog.key.hasFocus() or dialog.key.lineEdit().hasFocus()
            assert dialog.key.accessibleName() == "Sample ID"
            if result.focus_key is not None:
                assert dialog.key.value() == result.focus_key == dialog.plot.pin
            else:
                assert dialog.plot.pin is None
            self.bounds(dialog)
            self.text_fits(dialog)
            return result

        @staticmethod
        def text_fits(dialog):
            for widget in (dialog.summary, dialog.reading, dialog.notice):
                height = widget.heightForWidth(widget.width())
                assert 0 < height <= widget.height(), (
                    widget.text(), widget.size(), height)
                assert widget.fontMetrics().lineSpacing() * widget.text().count("\n") < widget.height()

        def bounds(self, dialog):
            labels = [item for item in dialog.findChildren(W.QLabel) if item.isVisible()]
            text = tidy(" ".join(item.text() for item in labels))
            number, line, visit, leg = self.line_event()
            for phrase in ("Compare rapid", "Temporary stock", "Working rev", "XY spacing", "Entered XYZ bounds",
                           "Straight segment assumed", "Flat disk", "Sample centers only",
                           "Actual rapid path unknown. Stock is unchanged.", "Contact and clearance unassessed.",
                           f"Event {number:,} / {len(self.p.events):,}", f"Line {line:,}",
                           f"Visit {visit:,}", f"Leg {leg:,}", self.p.run.review.sha256[:10]):
                assert tidy(phrase) in text, phrase
            for widget in (*labels, dialog.plot, dialog.close_button, dialog.key):
                self.unobscured(widget, dialog)
            assert dialog.width() <= self.owner.width() and dialog.height() <= self.owner.height()

        def inspect_key(self, dialog, key, *, pointer=False):
            if pointer:
                pos = dialog.plot.point_for_key(key).toPoint()
                assert dialog.plot.rect().contains(pos), (key, pos)
                QTest.mouseClick(dialog.plot, Qt.LeftButton, pos=pos)
            else:
                dialog.key.setFocus(Qt.TabFocusReason)
                editor = dialog.key.lineEdit()
                editor.selectAll()
                QTest.keyClicks(editor, str(key))
                assert editor.text() == str(key), editor.text()
                QTest.keyClick(editor, Qt.Key_Return)
            assert dialog.isVisible() and dialog.key.value() == key == dialog.plot.pin
            self.text_fits(dialog)
            return dialog.result_data.sample(key)

        def reading(self, dialog, key, *, prior, entry, exit_, minimum, face, difference, pointer):
            sample = self.inspect_key(dialog, key, pointer=pointer)
            assert sample.kind == "below"
            for actual, expected in zip(
                    (sample.prior_z, sample.entry, sample.exit, sample.minimum_t, sample.face_z, sample.delta_z),
                    (prior, entry, exit_, minimum, face, difference)):
                assert isclose(actual, expected, abs_tol=1e-9, rel_tol=0.), (actual, expected)
            for phrase in (f"Prior Z {prior:.5f} mm", f"Lowest face Z {face:.5f} mm",
                           f"Face − prior {difference:.5f} mm".replace("-", "−"), "Fraction at minimum"):
                label_text(dialog.reading, phrase)
            return sample

        def plot_pixels(self, dialog):
            plot = dialog.plot
            point = plot.point_for_key(53202)
            x = plot.point_for_key(53203) - point
            y = plot.point_for_key(53634) - point
            assert x.x() > 0 and y.y() < 0 and isclose(x.x(), -y.y(), abs_tol=1e-9)
            assert abs(x.y()) < 1e-9 and abs(y.x()) < 1e-9
            pix = plot.grab()
            image, dpr = pix.toImage(), pix.devicePixelRatio()
            indigo = G.QColor("#494093")
            for key in (52767, 53201, 53202):
                center = plot.point_for_key(key)
                assert sum(pixel_near(image, dpr, center.x() + dx, center.y() + dy, indigo)
                           for dx in range(-4, 5) for dy in range(-4, 5)) >= 3, (key, center)
            # Check an outside center separated from the nearest classified mark.
            interior = plot.rect().adjusted(20, 20, -20, -50)
            marks = tuple(plot.point_for_key(key) for key in dialog.result_data.ids)
            blank = None
            for key in (53202 + 432 * row + col for row in range(-17, 18) for col in range(-20, 21)):
                candidate = plot.point_for_key(key)
                if (interior.contains(candidate.toPoint())
                        and dialog.result_data.sample(key).kind == "outside"
                        and all((point - candidate).manhattanLength() > 14 for point in marks)):
                    blank = candidate
                    break
            assert blank is not None
            for color in (indigo, G.QColor("#76828a"), G.QColor("#236b70")):
                assert not any(pixel_near(image, dpr, blank.x() + dx, blank.y() + dy, color)
                               for dx in range(-3, 4) for dy in range(-3, 4))

        def dashed_pixels(self, dialog):
            # Busy R25 has the projection but no sample marks or selected pin.
            plot = dialog.plot
            pix = plot.grab()
            image, dpr = pix.toImage(), pix.devicePixelRatio()
            event = self.p.events[self.p.index]
            origin = plot.point_for_key(0)
            pitch = plot.point_for_key(1).x() - origin.x()
            scale = pitch / .125

            def point(t):
                x, y = (a + t * (b - a) for a, b in zip(event.start_mm[:2], event.end_mm[:2]))
                return origin.x() + (x + 1.9375) * scale, origin.y() - (y + 1.9375) * scale

            checks = []
            for i in range(15, 86):
                x, y = point(i / 100)
                checks.append(any(pixel_near(image, dpr, x, y + dy, G.QColor(MATERIAL.primary), 156)
                                  for dy in (-1, 0, 1)))
            assert any(checks) and not all(checks), checks

        def matched(self, event, *, depth=False):
            p, v = self.p, self.v
            parent = self.state()
            display = p.display.currentData()
            if depth:
                assert not p.info.isVisible() and not p.left_side.isVisible() and v.pin == 100
            name = f"R{event}-{display}"
            before = []
            self.fit()
            self.capture(f"{name}-before")

            def inspect(dialog):
                counts = (0, 348, 0, 3, 0) if event == 25 else (0, 226, 0, 125, 0)
                result = self.settled(dialog, counts)
                assert self.state() == parent
                self.capture(f"{name}-comparison", dialog)
                if event == 25:
                    assert result.focus_key == 52767
                    sample = self.reading(dialog, 53202, prior=1., entry=.4270211567635883,
                                          exit_=1., minimum=.4270211567635883, face=.9600314832235071,
                                          difference=-.0399685167764929, pointer=True)
                    self.plot_pixels(dialog)
                else:
                    sample = self.reading(dialog, 29930, prior=.8706223110767619, entry=0.,
                                          exit_=.857898436317672, minimum=.857898436317672,
                                          face=.8042952884040695, difference=-.0663270226726924,
                                          pointer=False)
                assert self.state() == parent
                self.capture(f"{name}-pin", dialog)
                widget_size = dialog.size()
                center = dialog.plot.point_for_key(sample.key)
                dialog.resize(widget_size.width() - 36, widget_size.height() - 25)
                QTest.qWait(20)
                self.bounds(dialog)
                assert dialog.plot.point_for_key(sample.key) != center
                assert dialog.result_data.sample(sample.key) == sample and dialog.plot.pin == sample.key
                assert self.state() == parent
                before.append((result, sample))
                if depth:
                    dialog.key.setFocus(Qt.TabFocusReason)
                    QTest.keyClick(dialog.key, Qt.Key_Tab)
                    assert dialog.close_button.hasFocus()
                    QTest.keyClick(dialog.close_button, Qt.Key_Escape)
                elif event == 25:
                    clicked(dialog.close_button)
                else:
                    dialog.close()

            if depth:
                self.modal(lambda: self.command(activate=True), RapidDialog, inspect, delay=160)
            else:
                self.modal(self.keyboard_trigger if event == 256 else lambda: clicked(self.button),
                           RapidDialog, inspect)
            assert self.state() == parent and self.m.rapid_dialog is None
            if v.isVisible() and self.owner.isActiveWindow():
                assert self.button.hasFocus(), "Focus did not return to Compare rapid in the offscreen owner"
            self.capture(f"{name}-after")
            return before[0]

        def busy_dialog(self, dialog):
            assert dialog is self.m.rapid_dialog and dialog.result_data is None
            assert dialog.plot.pin is None and not dialog.summary.text()
            assert not dialog.key.isEnabled() and dialog.close_button.text() == "Cancel"
            label_text(dialog.notice, "Comparing sampled heights")
            assert not self.button.isEnabled() and self.p.rapid_token is None
            self.bounds(dialog)

        def stale_and_busy(self):
            compare = rapid.compare
            parent = self.state()

            def stale():
                self.seek(24)
                self.seek(25)

            unexpected = C.QTimer(self.owner)
            unexpected.setSingleShot(True)

            def dismiss_unexpected():
                dialog = self.m.rapid_dialog
                if dialog is not None:
                    dialog.reject()

            unexpected.timeout.connect(dismiss_unexpected)
            unexpected.start(800)
            try:
                with patch.object(rapid, "capture", wraps=rapid.capture) as capture:
                    self.command(stale=stale)
                    assert not capture.called, "The stale A → B → A command requested a comparison"
                    assert self.state() == parent
            finally:
                unexpected.stop()
                unexpected.deleteLater()

            self.seek(25)
            capture_calls = []

            def log_capture(*args, **kwargs):
                capture_calls.append(self.p.index)
                return capture(*args, **kwargs)

            capture = rapid.capture
            with patch.object(rapid, "capture", log_capture):
                for event in (24, 25, 26, 27, 25):
                    self.seek(event)
                    assert self.m.rapid_dialog is None
                clicked(self.p.play_button)
                assert self.p.timer.isActive()
                self.availability(visible=True, reason="Pause playback")
                clicked(self.p.play_button)
                self.availability(visible=True, enabled=True)
                assert capture_calls == []

            # The first real calculation is ready before cancellation, then returns
            # while the next dialog for that same event is open.
            ready, unblock, returned = Event(), Event(), Event()
            jobs = []

            def slow(snapshot, *, cancelled):
                first = not jobs
                jobs.append(snapshot)
                result = compare(snapshot, cancelled=cancelled)
                if first:
                    ready.set()
                    if not unblock.wait(15):
                        raise RuntimeError("The offscreen comparison was not released")
                    assert cancelled()
                    returned.set()
                return result

            def cancel_first(dialog):
                assert ready.wait(8)
                self.busy_dialog(dialog)
                self.dashed_pixels(dialog)
                self.capture("R25-busy", dialog)
                clicked(dialog.close_button)

            def reopen(dialog):
                result = self.settled(dialog, (0, 348, 0, 3, 0))
                assert result.snapshot is jobs[1] and result.snapshot is not jobs[0]
                unblock.set()
                assert returned.wait(3)
                QTest.qWait(35)
                assert dialog.result_data is result and dialog.plot.pin == 52767
                assert self.state() == parent
                QTest.keyClick(dialog.key, Qt.Key_Escape)

            try:
                with patch.object(rapid, "compare", slow):
                    self.modal(lambda: clicked(self.button), RapidDialog, cancel_first)
                    assert self.state() == parent
                    self.modal(lambda: clicked(self.button), RapidDialog, reopen)
            finally:
                unblock.set()

            # Leave Qt's real queued result pending while cancelling the dialog.
            worker_waiting, publish, emitted = Event(), Event(), Event()
            queued = []

            def deferred(snapshot, *, cancelled):
                result = compare(snapshot, cancelled=cancelled)
                worker_waiting.set()
                if not publish.wait(15):
                    raise RuntimeError("The queued-result test did not release the worker")
                return result

            def cancel_queued(dialog):
                def observed(result, issue):
                    queued.append((result, issue))
                    emitted.set()

                dialog._finished.connect(observed, Qt.DirectConnection)
                assert worker_waiting.wait(8)
                self.busy_dialog(dialog)
                publish.set()
                assert emitted.wait(5) and queued[0][0] is not None and not queued[0][1]
                assert dialog.result_data is None
                QTest.keyClick(dialog.close_button, Qt.Key_Escape)

            try:
                with patch.object(rapid, "compare", deferred):
                    self.modal(lambda: clicked(self.button), RapidDialog, cancel_queued)
                    assert self.state() == parent
            finally:
                publish.set()

            def after_queued(dialog):
                result = self.settled(dialog, (0, 348, 0, 3, 0))
                assert result.snapshot is not queued[0][0].snapshot

            self.modal(lambda: clicked(self.button), RapidDialog, after_queued)

        def stock_job(self):
            parent = self.state()
            solve = local.solve
            ready, unblock, returned = Event(), Event(), Event()

            def delay(*args, **kwargs):
                result = solve(*args, **kwargs)
                ready.set()
                if not unblock.wait(15):
                    raise RuntimeError("The pending stock test did not release the worker")
                returned.set()
                return result

            try:
                with patch.object(local, "solve", delay):
                    self.stock((*R_STOCK[:3], 500), wait_for_result=False)
                    assert ready.wait(10) and self.m.previewing_stock
                    job = self.m.job
                    self.availability(visible=True, reason="Sampling temporary stock")
                    self.command(enabled=False)
                    assert self.state() == parent
                    clicked(self.p.cancel_preview)
                    assert job.is_set() and self.m.job is None
                    unblock.set()
                    assert returned.wait(3)
            finally:
                unblock.set()
            QTest.qWait(25)
            assert self.state() == parent
            self.stock(R_STOCK, reject_input=True)
            assert self.state() == parent

        def resize_path(self):
            # Both panels were explicitly opened at the starting width.
            # The other layout still has its default Material inspector.
            state, alternate = self.state(), self.state(panes=(False, True))
            assert self.p.left_side.isVisible() and self.p.info.isVisible()
            token = self.p.rapid_token
            for width in (1079, 1080, 1109, 1110, 1189, 1190, 1189, 1110, 1109, 1080, 1079, self.width):
                self.owner.resize(width, self.height)
                QTest.qWait(15)
                assert self.owner.width() == width and self.p.width() > 0, (
                    width, self.owner.width(), self.owner.minimumWidth(), self.p.minimumSizeHint(),
                    self.p.info.width(), self.p.left_side.width(), self.v.minimumSizeHint())
                expected = "Path" if self.owner.width() < 1080 else "Path review"
                assert self.m.review.text() == expected
                icon = 0 if self.p.width() < 1110 else 17
                assert all(b.iconSize().width() == icon for b in self.p.display.buttons.values())
                self.fit()
                other = (width < 1190) != (self.width < 1190)
                assert self.p.left_side.isVisible() == (not other) and self.p.info.isVisible()
                assert self.p.rapid_token is token
                assert self.state() == (alternate if other else state)
            assert self.state() == state

        def save_and_reopen(self, before, receipt, draft):
            files = self.m.files
            assert files.capture() == before and files.disclosure(receipt=True).pin == receipt
            assert (before.page, before.event, before.line, before.display, before.material) == (
                "working", 24, 29, "path", None)
            assert draft.entry.data == mill_project.encode(before)
            from qcam_core import mill_recovery
            data = mill_recovery.recover(draft.root, draft.entry.slot).data
            assert data == draft.entry.data
            review = self.folder / "rotate.millreview"
            audit = self.folder / "rotate-receipt.json"
            assert files.save_path(audit, receipt, receipt=True) and files.verify_path(audit)
            assert files.save_path(review, files.disclosure().pin)
            assert mill_project.load(review) == before and sha256(audit.read_bytes()).hexdigest() == receipt
            forbidden = (b"compare rapid", b"temporary stock", b"rapid_token", b"rapid_dialog", b"focus_key",
                         b"sample id", b"53202", b"0.03997", self.p.local_preview.key.encode())
            for saved in (review.read_bytes(), audit.read_bytes(), data):
                assert not any(term in saved.lower() for term in forbidden)

            fresh = self.new_owner()
            try:
                m, p = fresh.mill, fresh.mill.player
                assert m.files.open_path(review)
                self.wait_study(m)
                assert m.files.capture() == before and (p.index, p.line) == (24, 29)
                assert p.display.currentData() == "path" and p.local_preview is None
                assert p.view.surface is None and p.view.pin is None and not p.this_feed.isChecked()
                assert not p.temporary.isVisible() and not p.compare_rapid.isVisible()
                assert p.rapid_token is None and m.rapid_dialog is None
                assert not any(button is p.compare_rapid for _, button, _ in fresh.actions_here())
                self.capture("R25-reopened", fresh)
            finally:
                fresh.hide()
                fresh.deleteLater()
                self.owner.activateWindow()
                wait(self.owner.isActiveWindow, "offscreen return from reopened review", 2000)

        def rotate(self):
            p, v, m = self.p, self.v, self.m
            self.open("R")
            self.seek(25)
            self.availability(visible=False)
            self.command(enabled=False)
            self.stock(R_STOCK)
            self.panes(True)
            clicked(p.cameras["XY"])
            clicked(p.cameras["Fit"])
            assert self.line_event() == (25, 29, 1, 1) and p.unit.currentData() == "mm"
            assert p.display.currentData() == "stock" and not p.this_feed.isChecked()
            assert self.owner.size() == C.QSize(self.width, self.height)
            self.availability(visible=True, enabled=True)
            capture = m.files.capture()
            receipt = m.files.disclosure(receipt=True).pin
            draft = m.files.drafts
            assert draft.protect()
            original_draft = draft.entry

            result, sample = self.matched(25)
            for event, height in ((26, .400542), (27, .22798325232171154), (25, 1.), (24, 1.), (25, 1.)):
                self.seek(event)
                assert isclose(v.surface.cursor.heights[53202], height, abs_tol=1e-9, rel_tol=0.)
                self.availability(visible=event in (24, 25), enabled=event in (24, 25))
                assert result.sample(53202) == sample
            p.go_line.setValue(28)
            assert p.line == 28 and p.events[p.index].line == 27
            self.availability(visible=False)
            self.command(enabled=False)
            self.seek(24)

            def near(dialog):
                self.settled(dialog, (0, 246, 5, 0, 0))
                pin = self.inspect_key(dialog, 51053)
                assert pin.kind == "near"
                label_text(dialog.reading, "Near equal")

            self.modal(lambda: clicked(self.button), RapidDialog, near)
            self.seek(25)
            self.stale_and_busy()
            self.stock_job()
            self.resize_path()
            assert original_draft is draft.entry
            self.save_and_reopen(capture, receipt, draft)

            self.seek(256)
            assert self.line_event() == (256, 293, 1, 1)
            self.matched(256)
            self.display("depth")
            self.panes(False)
            clicked(p.this_feed)
            clicked(p.cameras["Fit"])
            QTest.keyClick(v, Qt.Key_Equal)
            center = v.rect().center()
            QTest.mousePress(v, Qt.LeftButton, Qt.ShiftModifier, center)
            QTest.mouseMove(v, center + C.QPoint(28, -18))
            QTest.mouseRelease(v, Qt.LeftButton, Qt.ShiftModifier, center + C.QPoint(28, -18))
            assert v.zoom > 1. and v.pan != C.QPointF()
            p.unit.setCurrentIndex(p.unit.findData("in"))
            v.pin_cell(100)
            # A fresh pin opens the inspector. Explicitly dismiss it and
            # wait for both panes to leave before checking the full plot.
            assert p.info.isVisible()
            self.panes(False)
            wait(lambda: not p.info.isVisible() and not p.left_side.isVisible()
                 and v.width() > self.owner.width() * .8, "full-width Depth")
            assert v.pin == 100 and v.feed_active and v.feed_frame is None
            assert "no feed selected" in tidy(p.feed_legend.accessibleName() + " " +
                                               p.feed_legend.accessibleDescription())
            self.matched(256, depth=True)
            self.seek(25)
            self.matched(25, depth=True)
            self.seek(26)
            assert v.feed_active and v.feed_frame is not None and v.feed_frame.index == 25
            self.availability(visible=False)
            self.seek(25)
            assert v.feed_active and v.feed_frame is None and v.pin == 100

            def changed(dialog):
                self.settled(dialog, (0, 348, 0, 3, 0))
                self.seek(26)
                assert not dialog.isVisible() and dialog.result_data is None and dialog.plot.pin is None

            self.modal(lambda: clicked(self.button), RapidDialog, changed)
            assert self.line_event()[:2] == (26, 30) and v.feed_frame.index == 25
            self.seek(25)
            self.display("path")
            self.availability(visible=False)
            self.display("stock")
            self.panes(True)
            self.stock((*R_STOCK[:3], 500))
            self.seek(25)

            def coarse(dialog):
                wait(lambda: dialog.result_data is not None, "500 µm rapid comparison")
                result = dialog.result_data
                assert result.count == 21 and result.below == 0
                label_text(dialog.summary, "21 sample centers")
                label_text(dialog.summary, "Face below 0")
                self.capture("R25-500um", dialog)

            self.modal(lambda: clicked(self.button), RapidDialog, coarse)

        def repeated_visits(self):
            p, m = self.p, self.m
            for record in (True, False):
                self.open("B", record=record)
                assert bool(m.study.alignment) == record
                if record:
                    assert m.record == paths["B record"].read_bytes()
                self.stock(B_STOCK)
                self.seek(6)
                self.availability(visible=True, reason="Start position unknown")
                self.command(enabled=False)

                def above(dialog):
                    result = self.settled(dialog, (0, 4, 0, 0, 0))
                    sample = result.sample(result.focus_key)
                    assert sample.kind == "above" and sample.prior_z == 0.
                    label_text(dialog.reading, "Face above")

                self.seek(21)
                assert self.line_event() == (21, 33, 1, 2)
                self.modal(lambda: clicked(self.button), RapidDialog, above)
                for event, visit, keys in ((23, 1, (148, 149, 184, 185)), (27, 2, (1074, 1109, 1110))):
                    self.seek(event)
                    assert self.line_event() == (event, 33, visit, 4)

                    def empty(dialog):
                        result = self.settled(dialog, (len(keys), 0, 0, 0, 0))
                        assert tuple(result.ids) == keys
                        sample = self.inspect_key(dialog, keys[-1])
                        assert sample.kind == "empty" and sample.prior_z == -5 and sample.face_z == -25.4
                        assert sample.delta_z is None
                        label_text(dialog.reading, "Already at floor")
                        label_text(dialog.reading, "Face below entered floor")
                        assert "Face − prior" not in dialog.reading.text()
                        if record:
                            self.capture(f"B{event}-visit-{visit}", dialog)

                    self.modal(lambda: clicked(self.button), RapidDialog, empty)
                if record:
                    self.page("record")
                    for line in (43, 47):
                        p.go_line.setValue(line)
                        self.availability(visible=False)
                    self.command(enabled=False)
                self.page("original")
                self.availability(visible=False)
                self.command(enabled=False)

        def boundaries(self):
            self.open("A")
            self.stock(A_STOCK)
            self.seek(11)

            def vertical(dialog):
                result = self.settled(dialog, (0, 0, 4, 0, 0))
                event = result.snapshot.event
                assert event.start_mm[:2] == event.end_mm[:2] and event.start_mm[2] != event.end_mm[2]
                assert tuple(result.ids) == (0, 1, 12, 13)
                sample = self.inspect_key(dialog, 13)
                assert (sample.prior_z, sample.entry, sample.exit) == (-3., 0., 1.)
                self.capture("A11-vertical", dialog)

            self.modal(lambda: clicked(self.button), RapidDialog, vertical)
            for upper, count, final in (((16, 16, 0), 16384, 16383),
                                        ((16.125, 16, 0), 16512, 16511),
                                        ((120, 120, 0), 502660, 921599)):
                self.stock((A_STOCK[0], upper, 200, 125))
                self.seek(3)

                def dense(dialog):
                    result = self.settled(dialog, (0, 0, count, 0, 0))
                    assert result.focus_key == 0
                    if count == 16384:
                        assert len(result.ids) == len(result.marks) == count
                        key = 10240
                    else:
                        assert result.ids is None and result.marks is None
                        label_text(dialog.notice, "Marks hidden above 16,384 centers")
                        label_text(dialog.notice, "Near equal groups differences")
                        label_text(dialog.notice, "Edge unresolved uses")
                        key = 10240 if count == 16512 else 767067
                    assert self.inspect_key(dialog, key).kind == "near"
                    sample = self.inspect_key(dialog, final)
                    assert sample.kind == ("outside" if count == 502660 else "near")
                    near = G.QColor("#236b70")
                    pix = dialog.plot.grab()
                    image, dpr = pix.toImage(), pix.devicePixelRatio()
                    point = dialog.plot.point_for_key(key)
                    if count <= 16512:
                        # The diameter exceeds both entered spans. The occupied
                        # region should still be big enough for a useful detail.
                        assert dialog.plot.point_for_key(final).x() - dialog.plot.point_for_key(0).x() > 150
                    glyph = any(pixel_near(image, dpr, point.x() + dx, point.y() + dy, near)
                                for dx in range(-3, 4) for dy in range(-3, 4))
                    assert glyph == (count == 16384), (key, point, glyph)
                    self.capture(f"A3-{count}-centers", dialog)

                self.modal(lambda: clicked(self.button), RapidDialog, dense)

            self.stock(((-.0625, -1.0625, -1), (.0625, -.9375, 1), 2, 125))
            self.seek(3)

            def edge(dialog):
                result = self.settled(dialog, (0, 0, 0, 0, 1))
                sample = result.sample(0)
                assert result.focus_key == 0 and sample.kind == "edge"
                assert sample.entry is sample.exit is sample.minimum_t is sample.face_z is sample.delta_z is None
                label_text(dialog.reading, "Edge unresolved")
                assert "Lowest face" not in dialog.reading.text()
                self.capture("A3-edge", dialog)

            self.modal(lambda: clicked(self.button), RapidDialog, edge)

            # A six-significant-digit label collapses all three diameters to
            # 2 mm even though the tangent center changes classification.
            for diameter, kind in ((2.000001, "below"), (1.999999, "outside")):
                self.stock(((-.0625, -1.0625, -1), (.0625, -.9375, 1), diameter, 125))
                self.seek(3)
                text = f"Ø{diameter} mm"
                assert text in self.p.info.tool.text()

                def precise(dialog):
                    result = self.settled(dialog, (0, 0, 0, int(kind == "below"), 0))
                    assert result.sample(0).kind == kind
                    assert any(text in w.text() for w in dialog.findChildren(W.QLabel) if w.isVisible())
                    self.capture(f"A3-{kind}-precise", dialog)

                self.modal(lambda: clicked(self.button), RapidDialog, precise)

            self.stock(((80000, 80000, -1), (81000, 81000, 1), 2, 1000))
            self.seek(3)

            def no_center(dialog):
                self.settled(dialog, (0, 0, 0, 0, 0))
                label_text(dialog.notice, "No sample centers in range")
                for key in (999999, 0):
                    assert self.inspect_key(dialog, key).kind == "outside"
                    label_text(dialog.reading, "Outside assumed XY disk range")
                    assert "Lowest face" not in dialog.reading.text()
                self.capture("A3-zero", dialog)

            self.modal(lambda: clicked(self.button), RapidDialog, no_center)
            self.stock(A_STOCK)
            self.seek(3)
            self.modal(lambda: clicked(self.button), RapidDialog,
                       lambda dialog: self.settled(dialog, (0, 0, 1, 0, 0)))

        def scope_changes(self):
            p, m = self.p, self.m
            self.open("C")
            self.stock(R_STOCK, interpolate=True)
            self.seek(3)
            self.availability(visible=True, reason="Start position unknown")
            self.seek(4)
            self.availability(visible=False)
            self.open("H", mode="xy")
            assert p.problem is not None and p.problem.line == 20
            assert not p.local_stock.isVisible()
            self.availability(visible=False)
            self.open("H")
            self.stock(H_STOCK, interpolate=True)
            self.seek(2)
            self.availability(visible=True, reason="Start position unknown")
            self.open("J")
            assert not p.local_stock.isVisible()
            self.availability(visible=False)
            self.open("F")
            assert m.study.material == paths["F stock"].read_bytes()
            if p.display.currentData() != "stock":
                self.display("stock")
            assert v_has_paired_stock(m, p)
            rapid_index = next(i for i, event in enumerate(p.events)
                               if event.kind == "rapid" and event.start_mm is not None)
            self.seek(rapid_index + 1)
            self.availability(visible=False)
            self.display("coverage")
            self.availability(visible=False)
            self.command(enabled=False)

            self.open("R")
            self.stock(R_STOCK)
            self.seek(25)

            def invalidate(change):
                def check(dialog):
                    self.settled(dialog, (0, 348, 0, 3, 0))
                    change()
                    assert not dialog.isVisible() and dialog.result_data is None and dialog.plot.pin is None
                self.modal(lambda: clicked(self.button), RapidDialog, check)
                assert self.m.rapid_dialog is None

            def replacement():
                assert m.preview_stock(local.Setup(*R_STOCK[:3], 500))

            invalidate(replacement)
            self.wait_study()
            assert p.local_preview.setup.pitch == 500 and (p.index, p.line) == (24, 29)
            self.stock(R_STOCK)
            invalidate(lambda: p.display.setCurrentIndex(p.display.findData("depth")))
            assert p.display.currentData() == "depth"
            invalidate(p.play)
            assert p.timer.isActive()
            p.pause()
            self.seek(25)
            invalidate(m.show_editor)
            assert m.pages.currentWidget() is m.entry
            clicked(m.run_button)
            self.wait_study()
            self.seek(25)
            if p.local_preview is None:
                self.stock(R_STOCK)
            invalidate(p.clear_local_preview)
            assert p.local_preview is None
            self.stock(R_STOCK)
            invalidate(lambda: m.profile.setCurrentIndex(m.profile.findData("explicit")))
            assert m.study is None and p.local_preview is None
            self.open("R")
            self.stock(R_STOCK)
            self.seek(25)
            selection = m.editor.session.selection
            invalidate(p.release)
            assert p.study is None and p.local_preview is None
            m.show_editor()
            assert m.pages.currentWidget() is m.entry and m.editor.session.selection == selection
            self.open("R")
            self.stock(R_STOCK)
            self.seek(25)
            invalidate(lambda: self.owner.park("review"))
            assert not self.owner.isVisible() and app.activeWindow() is not self.owner

    def v_has_paired_stock(workspace, player):
        return (player.local_preview is None and player.view.surface is not None
                and player.view.surface.result is workspace.study.removal)

    try:
        for width, height in ((1024, 680), (1440, 900)):
            case = Case(width, height)
            try:
                case.rotate()
                case.repeated_visits()
                case.boundaries()
                case.scope_changes()
            finally:
                case.dispose()
            print(f"PASS offscreen rapid comparison {width}", flush=True)
    finally:
        C.QCoreApplication.sendPostedEvents(None, C.QEvent.Type.DeferredDelete)
        app.quit()


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("public_mill", type=Path)
    parser.add_argument("arc_candidates", type=Path)
    parser.add_argument("--views", type=Path, metavar="NEW_DIRECTORY")
    args = parser.parse_args()
    if os.environ.get("QT_QPA_PLATFORM") != "offscreen":
        parser.error("Use tools/quiet_check.py for the offscreen Mill check.")
    runpy.run_path(str(ROOT / "launch.py"))["verify"]()
    sys.path.insert(0, str(ROOT))
    public = args.public_mill.resolve(strict=True)
    candidates = args.arc_candidates.resolve(strict=True)
    assert public.is_dir() and candidates.is_dir()
    paths = pin_paths(public, candidates)
    views = args.views.resolve() if args.views else None
    if views:
        assert not any(views.is_relative_to(root) for root in (ROOT, public, candidates))
        views.mkdir(mode=0o700)
    try:
        with TemporaryDirectory(prefix="qcam-rapid-comparison-") as directory:
            native(paths, views, Path(directory).resolve())
    finally:
        pin_paths(public, candidates)


if __name__ == "__main__":
    main()

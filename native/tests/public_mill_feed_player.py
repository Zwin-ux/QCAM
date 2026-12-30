"""Exercise the selected-feed layer offscreen with unchanged public Mill inputs."""
import argparse
from dataclasses import replace
from hashlib import sha256
from math import isclose
import os
from pathlib import Path
import re
import runpy
import sys
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
PUBLIC = {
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
MODES = {"A": "tplang", "B": "explicit", "C": "xy", "F": "tplang", "H": "xy_end", "J": "xy_end"}
H_SETUP = ((53, -65, -5), (65, -53, 1), 2, 250)
B_SETUP = ((274.4, 20.4, -5), (310.4, 56.4, 0), 2, 1000)
C_SETUP = ((-2, -2, -1), (52, 28, 1), 2, 125)
A_SETUP = ((0, 0, -4), (12, 12, 0), 2, 1000)
H_MARKS = "507428b848a8043627fa47243b153175330e09ebe36a8b1ed49af86a52da8dfb"
C_MARKS = "ffcb37dc4fc98cb5e6d94628a979387ed7e4afae759c82e85201979f254ed9f2"


def pin_paths(public, candidates):
    paths = {}
    for root, specs in ((public, PUBLIC), (candidates, ARCS)):
        for name, (relative, expected) in specs.items():
            path = root / relative
            assert sha256(path.read_bytes()).hexdigest() == expected, f"Changed public input {name}"
            paths[name] = path
    return paths


def center(result, key):
    row, col = divmod(key, result.columns)
    return (result.stock.lo[0] + (col + .5) * result.pitch_x,
            result.stock.lo[1] + (row + .5) * result.pitch_y, result.stock.hi[2])


def clean(text):
    return " ".join(text.casefold().replace("−", "-").split())


def native(paths, views, scratch):
    from PySide6.QtTest import QTest
    from qcam_core import mill_local_stock as local, mill_project, review_counts
    from qcam_native import mill_workspace
    from qcam_native.mill_local_stock import StockDialog
    from qcam_native.navigation import CommandDialog
    from qcam_native.qt_compat import Qt, QtCore as C, QtGui as G, QtWidgets as W
    from qcam_native.recovery import DraftShelf
    from qcam_native.review_window import ReviewWindow
    from qcam_native.workspace import MainWindow
    from tests.public_mill_arc_stock import mixed_oracle

    app = W.QApplication([])
    assert app.platformName() == "offscreen"
    h_ledger, h_volume, h_heights = mixed_oracle(paths["H"].read_bytes())

    def wait(test, purpose, milliseconds=22000):
        for _ in range(milliseconds // 10):
            if test():
                return
            QTest.qWait(10)
        raise AssertionError(f"Timed out waiting for {purpose}")

    class Case:
        def __init__(self, width, height):
            self.width, self.height = width, height
            self.folder = scratch / str(width)
            self.folder.mkdir(mode=0o700)
            self.window = MainWindow(reader_python=Path(os.environ["QCAM_READER_PYTHON"]),
                                     recovery=DraftShelf(self.folder / "Drafts").new())
            self.window.resize(width, height)
            self.window.show()
            self.owner = self.new_owner()
            self.m = self.owner.mill
            self.p = self.m.player
            self.v = self.p.view

        def new_owner(self):
            owner = ReviewWindow(self.window)
            owner.setModal(True)
            owner.resize(self.width, self.height)
            owner.show()
            owner.activateWindow()
            wait(owner.isActiveWindow, "offscreen Mill window", 2000)
            return owner

        def close(self):
            self.m.cancel()
            for widget in (self.owner, self.window):
                widget.hide()
                widget.deleteLater()
            C.QCoreApplication.sendPostedEvents(None, C.QEvent.Type.DeferredDelete)

        def click(self, button):
            assert button.isVisible() and button.isEnabled(), button.accessibleName()
            assert button.visibleRegion().contains(button.rect().center()), button.accessibleName()
            QTest.mouseClick(button, Qt.LeftButton)
            QTest.qWait(15)

        def modal(self, trigger, dialog_type, check):
            errors, calls = [], []

            def inspect():
                dialog = app.activeModalWidget()
                calls.append(type(dialog).__name__)
                try:
                    assert isinstance(dialog, dialog_type), calls
                    wait(dialog.isActiveWindow, "offscreen dialog", 1200)
                    check(dialog)
                except Exception as exc:
                    errors.append(exc)
                finally:
                    if isinstance(dialog, W.QDialog) and dialog is not self.owner and dialog.isVisible():
                        dialog.reject()

            timer = C.QTimer(self.owner)
            timer.setSingleShot(True)
            timer.timeout.connect(inspect)
            timer.start(70)
            try:
                trigger()
                assert len(calls) == 1, (dialog_type.__name__, calls)
                if errors:
                    raise errors[0]
            finally:
                timer.stop()
                timer.deleteLater()
            QTest.qWait(18)

        def present(self, mill=None):
            m = mill if mill is not None else self.m
            wait(lambda: m.job is None, "path or stock result")
            QTest.qWait(25)
            assert m.player.isVisible() and m.study is m.player.study and m._current(m.study), m.editor.status.text()
            assert not m.player.timer.isActive()

        def open(self, name, *, mode=None, record=True):
            m = self.m
            m.show_editor()
            assert m.editor.open_path(paths[name]), m.editor.status.text()
            m.profile.setCurrentIndex(m.profile.findData(mode or MODES[name]))
            assert m.profile.currentData() == (mode or MODES[name])
            if record:
                self.click(m.run_button)
                self.present()
            else:
                # Emulate a missing companion. Both studies read the same pinned program.
                with patch.object(mill_workspace, "record_bytes", return_value=None):
                    self.click(m.run_button)
                    self.present()

        def preview(self, setup):
            assert self.m.preview_stock(setup)
            self.present()
            surface = self.v.surface
            assert self.p.local_preview.setup == setup and surface.result is self.p.local_preview.removal
            assert surface.cursor.index == self.p.index

        def page(self, name):
            index = self.p.mode.findData(name)
            assert index >= 0, name
            self.p.mode.setCurrentIndex(index)
            QTest.qWait(22)
            assert self.p.mode.currentData() == name

        def pane(self, button, visible):
            if button.isChecked() != visible:
                self.click(button)

        def capture(self, name):
            QTest.qWait(20)
            assert self.owner.size() == C.QSize(self.width, self.height)
            if views:
                file = views / f"{name}-{self.width}.png"
                assert self.owner.grab().save(str(file)), name
                file.chmod(0o600)

        def camera(self):
            return self.v.yaw, self.v.pitch, self.v.zoom, C.QPointF(self.v.pan)

        def selection(self):
            e = self.p.events[self.p.index]
            return self.p.index + 1, self.p.line, e.occurrence, e.leg

        def legend(self):
            legend = self.p.feed_legend
            texts = [legend.accessibleName(), legend.accessibleDescription()]
            if isinstance(legend, W.QLabel):
                texts.append(legend.text())
            texts.extend(item.text() for item in legend.findChildren(W.QLabel) if item.isVisible())
            return clean(" ".join(texts))

        def controls_fit(self):
            p = self.p
            widgets = [p.this_feed, p.track, p.play_button, p.position, *p.cameras.values(),
                       *p.changes.values()]
            if p.finer.isVisible():
                widgets.append(p.finer)
            if p.temporary.isVisible():
                widgets.append(p.temporary)
            if p.feed_legend.isVisible():
                widgets.append(p.feed_legend)
            for widget in widgets:
                assert widget.isVisible() and widget.visibleRegion().boundingRect() == widget.rect(), (
                    widget.accessibleName(), type(widget).__name__, widget.visibleRegion().boundingRect(),
                    widget.rect(), self.owner.width(), p.width()
                )
                assert self.owner.rect().contains(C.QRect(widget.mapTo(self.owner, C.QPoint()), widget.size()))
            assert p.this_feed.text() == "This feed"
            assert p.this_feed.fontMetrics().horizontalAdvance(p.this_feed.text()) + 8 <= p.this_feed.width()
            assert p.this_feed.accessibleName() == "Show this feed in XY"
            assert all(word in clean(p.this_feed.toolTip()) for word in ("xy", "pin", "feed"))
            if p.info.isVisible():
                assert p.info.horizontalScrollBar().maximum() == 0
            assert self.v.width() >= 450, (self.owner.width(), p.width(), self.v.width())
            if p.lines.isVisible():
                row = p.lines.visualRect(p.lines.currentIndex())
                assert p.lines.currentIndex().row() == p.line - 1
                assert row.isValid() and 0 <= row.top() <= row.bottom() < p.lines.viewport().height(), row

        def absent(self, *, hidden=True):
            p, v = self.p, self.v
            assert not p.this_feed.isChecked() and not p.feed_legend.isVisible()
            assert not v.feed_active and v.feed_frame is None and v.feed_segment is None
            if hidden:
                assert not p.this_feed.isVisible()
            else:
                assert p.this_feed.isVisible() and p.this_feed.isEnabled()

        def no_feed(self, number=None):
            p, v = self.p, self.v
            if number is not None:
                p.seek(number - 1)
                assert p.index + 1 == number and p.track.value() == p.index
            assert p.this_feed.isChecked() and p.feed_legend.isVisible()
            assert v.feed_active and v.feed_frame is None and v.feed_segment is None
            assert "no feed selected" in self.legend(), self.legend()
            assert "no feed selected" in clean(p.track.accessibleDescription())
            if v.pin is not None:
                assert "no feed selected" in clean(p.probe.text.text())

        def frame(self, number, *, first, deeper, volume, ids=None, change_count=None, digest=None):
            p, v = self.p, self.v
            assert p.this_feed.isChecked() and p.feed_legend.isVisible() and v.feed_active
            assert p.index + 1 == number and p.track.value() == p.index
            value, segment = v.feed_frame, v.feed_segment
            assert value is not None and segment is not None, self.selection()
            assert value.index == segment.index == v.surface.cursor.index == p.index
            assert value.result is v.surface.result
            event = p.events[p.index]
            assert event is p.run.review.events[p.index] and event.line == p.line
            assert segment is next(piece for piece in p.run.plot.segments if piece.index == p.index)
            assert segment.kind == event.kind and segment.points[-1] == event.end_mm
            expected_count = change_count if change_count is not None else first + deeper
            assert (value.count, value.first, value.deeper) == (expected_count, first, deeper)
            assert isclose(value.volume, volume, rel_tol=0, abs_tol=1e-7), (number, volume, value.volume)
            assert value.ids.readonly and value.before.readonly and value.after.readonly
            assert value.ids.obj is value.result.ids and value.before.obj is value.result.before
            assert value.after.obj is value.result.after
            if ids is not None:
                assert tuple(value.ids) == tuple(ids)
            description = self.legend()
            timeline = clean(p.track.accessibleDescription())
            assert f"event {number:,}" in timeline, timeline
            assert re.search(rf"\b(?:l|line )({p.line:,})\b", timeline), timeline
            assert re.search(rf"\bvisit {event.occurrence}\b", timeline), timeline
            assert re.search(rf"\bleg {event.leg}\b", timeline), timeline
            assert ("mm³" in timeline or "mm³" in description), (timeline, description)
            if value.marks is None:
                assert first is deeper is None
                assert "marks hidden above 16,384 changes" in description, description
                assert f"{expected_count:,}" in description
            elif expected_count:
                assert len(value.marks) == expected_count
                for term, count in (("first", first), ("deeper", deeper)):
                    assert re.search(rf"\b{term}\s+{count:,}\b", description), description
            else:
                assert value.marks == b"" and "no sampled lowering" in description, description
            if digest:
                expanded = bytearray(value.result.columns * value.result.rows)
                for key, mark in zip(value.ids, value.marks, strict=True):
                    expanded[key] = mark
                assert sha256(expanded).hexdigest() == digest
            if p.info.isVisible():
                assert "endpoint" in clean(p.info.axis_caption.text())
                assert f"visit {event.occurrence}" in clean(p.info.link.text())
                assert f"leg {event.leg}" in clean(p.info.link.text())
            return value

        def h_frame(self, number, *, seek=True):
            if seek:
                self.p.seek(number - 1)
            changes = h_ledger[number - 1]
            first = sum(before == 1 for _, before, _ in changes)
            delta = sum((before - after) / 16 for _, before, after in changes)
            value = self.frame(number, first=first, deeper=len(changes) - first, volume=delta,
                               ids=[key for key, _, _ in changes], digest=H_MARKS if number == 8 else None)
            for (_, expected_before, expected_after), before, after in zip(
                    changes, value.before, value.after, strict=True):
                assert isclose(before, expected_before, rel_tol=0, abs_tol=1e-10)
                assert isclose(after, expected_after, rel_tol=0, abs_tol=1e-10)
            assert all(isclose(self.v.surface.cursor.heights[key], height, rel_tol=0, abs_tol=1e-10)
                       for key, height in enumerate(h_heights[number - 1]))
            assert isclose(self.v.surface.cursor.volume, h_volume[number - 1], rel_tol=0, abs_tol=1e-8)
            return value

        def command(self, *, available, activate=None, stale=None, pointer=False):
            actual = [entry for entry in self.owner.actions_here() if entry[1] is self.p.this_feed]
            assert len(actual) == int(available), actual
            if available:
                assert actual[0][2] == "Stock"

            def check(dialog):
                assert dialog.query.hasFocus()
                for query in ("this feed", "stock feed"):
                    dialog.query.clear()
                    QTest.keyClicks(dialog.query, query)
                    hits = [dialog.entries[dialog.results.item(i).data(Qt.UserRole)]
                            for i in range(dialog.results.count())]
                    assert hits == actual, (query, hits)
                    assert all(b.isVisibleTo(self.owner) and b.isEnabled() for _, b, _ in hits)
                if stale is not None:
                    stale()
                    assert self.p.this_feed not in [b for _, b, _ in self.owner.actions_here()]
                    QTest.keyClick(dialog.query, Qt.Key_Return)
                    if dialog.isVisible():
                        assert not dialog.results.count()
                        QTest.keyClick(dialog.query, Qt.Key_Escape)
                    assert not dialog.isVisible()
                elif activate == "keyboard":
                    QTest.keyClick(dialog.query, Qt.Key_Return)
                    assert not dialog.isVisible()
                elif activate == "pointer":
                    point = dialog.results.visualItemRect(dialog.results.currentItem()).center()
                    QTest.mouseClick(dialog.results.viewport(), Qt.LeftButton, pos=point)
                    assert not dialog.isVisible()
                else:
                    if not available:
                        QTest.keyClick(dialog.query, Qt.Key_Return)
                        assert dialog.isVisible()
                    QTest.keyClick(dialog.query, Qt.Key_Escape)
                    assert not dialog.isVisible()

            target = self.owner.focusWidget() or self.owner
            trigger = (lambda: QTest.mouseClick(self.owner.commands, Qt.LeftButton)) if pointer else (
                lambda: QTest.keyClick(target, Qt.Key_K, Qt.ControlModifier))
            self.modal(trigger, CommandDialog, check)

        def tab_to_toggle(self):
            self.owner.activateWindow()
            self.v.setFocus()
            wait(self.v.hasFocus, "offscreen viewport focus", 1500)
            for _ in range(100):
                source = self.owner.focusWidget()
                assert source is not None
                if source is self.p.this_feed:
                    break
                QTest.keyClick(source, Qt.Key_Tab)
            assert self.p.this_feed.hasFocus(), "This feed was skipped in the tab order"
            QTest.keyClick(self.p.this_feed, Qt.Key_Space)
            assert self.v.hasFocus(), "This feed did not return focus to the viewport"

        def mouse_event(self, one_based):
            track = self.p.track
            x = round(12 + (track.width() - 24) * (one_based - 1) / track.maximum())
            QTest.mouseClick(track, Qt.LeftButton, pos=C.QPoint(x, 19))
            assert self.p.index + 1 == one_based and not self.p.timer.isActive()

        def cell_point(self, key):
            self.v.grab()
            point = self.v._map(center(self.v.surface.result, key))
            assert self.v.surface.cell(self.v, C.QPointF(point.toPoint())) == key, (key, point)
            return point.toPoint()

        def pin_text(self, verdict, pair=None):
            p = self.p
            text = clean(p.probe.text.text())
            assert verdict in text, text
            assert " mm" in text and self.v.pin is not None
            if pair is not None:
                readings = [(float(before), float(after)) for before, after in re.findall(
                    r"(-?\d+(?:\.\d+)?)\s*→\s*(-?\d+(?:\.\d+)?)\s*mm", text)]
                assert any(all(isclose(a, b, rel_tol=0, abs_tol=.000006) for a, b in zip(actual, pair))
                           for actual in readings), (readings, pair, text)
            return text

        def raster(self):
            return self.v.grab().toImage()

        def sample_pixels(self, image, xyz, radius=3):
            point = self.v._map(xyz)
            assert self.v.area.adjusted(5, 5, -5, -5).contains(point), (xyz, point, self.v.area)
            ratio = image.devicePixelRatio()
            x, y = round(point.x() * ratio), round(point.y() * ratio)
            radius = round(radius * ratio)
            return image.copy(x - radius, y - radius, 2 * radius + 1, 2 * radius + 1)

        def base_at_selection(self):
            v = self.v
            frame, segment = v.feed_frame, v.feed_segment
            v.set_feed(active=False)
            base = self.raster()
            v.set_feed(active=True, frame=frame, segment=segment)
            return base

        def check_clip(self, shown, base):
            area = self.v.area
            ratio = shown.devicePixelRatio()
            left, top, right, bottom = (round(coord * ratio) for coord in
                                         (area.left(), area.top(), area.right(), area.bottom()))
            width, height = shown.width(), shown.height()
            assert shown.size() == base.size() and shown != base
            for bounds in ((0, 0, width, top - 2), (0, bottom + 2, width, height - bottom - 2),
                           (0, top, left - 2, bottom - top),
                           (right + 2, top, width - right - 2, bottom - top)):
                assert shown.copy(*bounds) == base.copy(*bounds), bounds

        def h_pixels(self):
            v = self.v
            ink, blank = self.raster(), self.base_at_selection()
            assert ink.size() == blank.size()
            for key in (802, 1142):
                xyz = center(v.surface.result, key)
                assert self.sample_pixels(ink, xyz) != self.sample_pixels(blank, xyz), key
            unchanged = (58.125, -57.125, 1.)
            assert self.sample_pixels(ink, unchanged) == self.sample_pixels(blank, unchanged)

        def focus_short_feed(self):
            # No lowered centers on this grid. Any additional blue ink away
            # from the red endpoint must belong to the assessed feed trace.
            v, p = self.v, self.p
            before = self.selection(), v.pin, tuple(v.surface.cursor.heights), v.surface.cursor.volume
            assert "f to focus feed" in self.legend()
            assert self.legend().count("focus") == 1 and "home to fit" in self.legend()
            hint_ink = p.feed_legend.grab().toImage()
            v.setFocus()
            QTest.keyClick(v, Qt.Key_F)
            QTest.qWait(30)
            assert v.zoom > 1 and not p.timer.isActive()
            shown = self.raster()
            assert "f to focus feed" not in self.legend()
            assert self.legend().count("focus") == 1 and "home to fit" in self.legend()
            assert p.feed_legend.grab().toImage() != hint_ink
            assert v._feed_image is not None
            layer = v._feed_image
            assert self.raster() == shown and v._feed_image is layer
            points = v.feed_segment.points
            middle = points[len(points) // 2]
            assert not v.feed_frame.count
            assert (v._map(middle) - v._map(points[-1])).manhattanLength() > 10
            patch_on = self.sample_pixels(shown, middle, 4)
            self.capture("H6-focus-arc")
            self.click(p.this_feed)
            self.absent(hidden=False)
            patch_off = self.sample_pixels(self.raster(), middle, 4)
            assert patch_off != patch_on
            assert any(pixel.blue() > pixel.red() + 70 and pixel.blue() > pixel.green() + 30
                       and pixel != patch_off.pixelColor(x, y)
                       for x in range(patch_on.width()) for y in range(patch_on.height())
                       for pixel in [patch_on.pixelColor(x, y)])
            self.click(p.this_feed)
            assert self.sample_pixels(self.raster(), middle, 4) == patch_on
            QTest.keyClick(v, Qt.Key_Home)
            assert v.zoom == 1 and p.this_feed.isChecked()
            assert (self.selection(), v.pin, tuple(v.surface.cursor.heights), v.surface.cursor.volume) == before

        def mixed(self):
            p, v, m = self.p, self.v, self.m
            setup = local.Setup(*H_SETUP, interpolate_xy=True)
            self.absent()
            self.open("H", mode="xy")
            assert p.problem.line == 20 and not m.preview_stock(setup)
            self.absent()
            self.open("J")
            assert not m.study.working.review.state.ended and not m.preview_stock(setup)
            self.absent()
            self.open("H")
            assert not p.problem and len(p.events) == 20 and p.events[-1].kind == "end"
            assert not m.preview_stock(replace(setup, interpolate_xy=False))
            self.absent()
            self.command(available=False)

            self.preview(setup)
            self.absent(hidden=False)
            self.pane(p.left_button, True)
            self.pane(p.side_button, True)
            self.mouse_event(8)
            self.click(p.cameras["XY"])
            self.click(p.cameras["Fit"])
            assert self.selection() == (8, 8, 1, 1)
            pose = self.camera()
            saved = m.files.capture()
            counts = review_counts.mill(m.study, m.editor.session)
            self.capture("H8-stock-off")

            self.click(p.this_feed)
            assert v.hasFocus() and self.camera() == pose and not p.timer.isActive()
            assert p.temporary.text() == "Temporary · Interpolated XY"
            first = self.h_frame(8, seek=False)
            self.controls_fit()
            self.h_pixels()
            self.capture("H8-stock-on")

            point = self.cell_point(756)
            QTest.mouseClick(v, Qt.LeftButton, pos=point)
            assert v.pin == 756 and self.selection() == (8, 8, 1, 1)
            assert v.point == p.events[7].end_mm != center(first.result, 756)
            assert first.sample(756) == (0., -0.369412228378383)
            self.pin_text("deeper this feed", (0., -.369412228378383))
            self.capture("H8-stock-pin")

            QTest.keyClick(v, Qt.Key_Left)
            self.h_frame(7, seek=False)
            self.pin_text("first lowering", (1., 0.))
            assert v.pin == 756
            self.capture("H7-stock-same-pin")
            QTest.keyClick(v, Qt.Key_Right)
            self.h_frame(8, seek=False)
            self.pin_text("deeper this feed", (0., -.369412228378383))
            QTest.keyClick(v, Qt.Key_Right)
            self.h_frame(9, seek=False)
            assert "histor" in self.pin_text("unchanged this feed")
            QTest.keyClick(v, Qt.Key_Comma)
            self.h_frame(8, seek=False)
            self.click(p.probe.buttons["first"])
            self.h_frame(7, seek=False)
            self.click(p.probe.buttons["next"])
            self.h_frame(8, seek=False)
            self.click(p.probe.buttons["previous"])
            self.h_frame(7, seek=False)
            v.setFocus()
            QTest.keyClick(v, Qt.Key_Period)
            self.h_frame(8, seek=False)
            QTest.keyClick(v, Qt.Key_Right, Qt.ShiftModifier)
            assert v.pin == 757 and p.index == 7
            QTest.keyClick(v, Qt.Key_Left, Qt.ShiftModifier)
            assert v.pin == 756 and p.index == 7
            QTest.keyClick(v, Qt.Key_Backspace)
            assert v.pin is None and self.selection() == (8, 8, 1, 1)
            # A real hover provides the XY center for the keyboard probe.
            QTest.mouseMove(self.owner.windowHandle(), v.mapTo(self.owner, v.rect().center()))
            QTest.mouseMove(self.owner.windowHandle(), v.mapTo(self.owner, self.cell_point(756)))
            wait(lambda: v.surface.cell(v, v.probe_pos) == 756, "offscreen sample hover", 1000)
            QTest.keyClick(v, Qt.Key_P)
            assert v.pin == 756 and self.selection() == (8, 8, 1, 1)

            self.click(p.this_feed)
            self.absent(hidden=False)
            assert self.camera() == pose and v.pin == 756
            QTest.mouseClick(v, Qt.LeftButton, pos=self.cell_point(756))
            assert p.index == 6 and v.pin == 756, "ordinary click no longer visits the first lowering"
            self.mouse_event(8)
            self.click(p.cameras["Iso"])
            p.pace.setCurrentIndex(p.pace.findData(1))
            p.play()
            assert p.timer.isActive()
            self.tab_to_toggle()
            assert p.cameras["XY"].isChecked() and not p.timer.isActive()
            self.h_frame(8, seek=False)

            self.command(available=True)
            assert p.this_feed.isChecked() and self.selection() == (8, 8, 1, 1)
            self.command(available=True, activate="keyboard")
            self.absent(hidden=False)
            assert v.hasFocus() and self.camera() == pose and v.pin == 756
            self.command(available=True, activate="pointer", pointer=True)
            assert v.hasFocus() and self.camera() == pose
            self.h_frame(8, seek=False)
            assert m.files.capture() == saved and review_counts.mill(m.study, m.editor.session) == counts

            self.h_frame(6)
            self.capture("H6-stock-on")
            self.h_frame(17)
            assert "clockwise" in clean(p.info.link.text()) and "counterclockwise" not in clean(p.info.link.text())
            self.capture("H17-stock-clockwise")
            self.no_feed(20)
            assert self.raster() == self.base_at_selection()
            self.no_feed(1)
            self.no_feed(2)
            self.h_frame(8)

            # Invalid event-bound drawing data must paint no stale feed over the current base.
            _, stale_segment = v.feed_frame, v.feed_segment
            stale_frame = self.h_frame(7)
            old_segment = v.feed_segment
            live = self.h_frame(8)
            blank = self.base_at_selection()
            for frame, segment in ((stale_frame, old_segment), (live, old_segment), (stale_frame, stale_segment)):
                v.set_feed(active=True, frame=frame, segment=segment)
                assert self.raster() == blank
                self.h_frame(8)

            # Zoom and a real shift-drag keep the overlay in the new map.
            QTest.keyClick(v, Qt.Key_Equal)
            self.raster()
            across = v.area.center().toPoint()
            QTest.mousePress(v, Qt.LeftButton, Qt.ShiftModifier, pos=across)
            QTest.mouseMove(v, across + C.QPoint(13, 8))
            QTest.mouseRelease(v, Qt.LeftButton, Qt.ShiftModifier, pos=across + C.QPoint(13, 8))
            assert v.zoom > 1 and not v.pan.isNull()
            zoomed = self.camera()
            self.h_pixels()
            self.click(p.display.buttons["depth"])
            assert self.camera() == zoomed and v.pin == 756 and self.selection() == (8, 8, 1, 1)
            self.h_frame(8, seek=False)
            self.h_pixels()
            for width in (1079, 1080, 1109, 1110, 1189, 1190, 1440, 1190, 1189, 1110, 1109, 1080, 1079, self.width):
                self.owner.resize(width, self.height)
                QTest.qWait(13)
                assert self.owner.width() == width
                assert bool(self.owner.commands.text()) == (width >= 1190)
                assert m.review.text() == ("Path review" if width >= 1080 else "Path")
                assert bool(p.display.buttons["stock"].iconSize().width()) == (p.width() >= 1110)
                assert self.camera() == zoomed and v.pin == 756
                self.controls_fit()
                self.h_frame(8, seek=False)
            self.h_pixels()
            self.pane(p.left_button, False)
            self.h_frame(8, seek=False)
            self.pane(p.side_button, False)
            assert not p.left_side.isVisible() and not p.info.isVisible()
            self.h_frame(8, seek=False)
            self.capture("H8-depth-no-panes")
            self.pane(p.left_button, True)
            self.pane(p.side_button, True)

            self.click(p.cameras["XZ"])
            self.absent(hidden=False)
            assert self.selection() == (8, 8, 1, 1)
            self.click(p.this_feed)
            assert p.cameras["XY"].isChecked()
            self.h_frame(8, seek=False)
            self.command(available=True, stale=lambda: p.display.setCurrentIndex(p.display.findData("path")))
            self.absent()
            self.command(available=False)
            self.click(p.display.buttons["stock"])
            self.absent(hidden=False)
            self.click(p.this_feed)
            self.page("original")
            self.absent()
            self.page("working")
            self.absent(hidden=False)
            self.click(p.this_feed)
            v.pin_cell(756)
            self.h_frame(8)
            self.cancel_preview(setup)
            self.save_review(saved)
            second = self.folder / "same-selection.json"
            assert m.files.save_path(second, m.files.disclosure(receipt=True).pin, receipt=True)

            # A replacement changes only the grid. Its valid zero-change arc is drawable.
            previous_grid = v.feed_frame
            assert p.context.toolTip() == p.context.text() and "Receipt saved" in p.context.text()
            self.preview(replace(setup, pitch=1000))
            assert p.context.toolTip() == p.context.text() and "Absolute · XY · M30" in p.context.text()
            assert p.run.review.sha256[:10] in p.context.text()
            self.absent(hidden=False)
            assert v.pin is None and self.selection() == (8, 8, 1, 1)
            self.click(p.this_feed)
            assert v.feed_frame.result is not previous_grid.result and v.feed_frame.index == previous_grid.index
            base = self.base_at_selection()
            v.set_feed(active=True, frame=previous_grid, segment=v.feed_segment)
            assert self.raster() == base
            p.seek(5)
            self.frame(6, first=0, deeper=0, volume=0.)
            assert len(v.feed_segment.points) > 2
            self.capture("H6-coarse-zero")
            self.focus_short_feed()
            v.setFocus()
            QTest.keyClick(v, Qt.Key_BracketRight)
            assert p.index > 5 and v.feed_frame.count > 0
            QTest.keyClick(v, Qt.Key_BracketLeft)
            assert p.index < 5 and v.feed_frame.count > 0
            p.seek(17)
            p.pace.setCurrentIndex(p.pace.findData(10))
            QTest.keyClick(v, Qt.Key_Space)
            assert p.timer.isActive()
            wait(lambda: not p.timer.isActive(), "offscreen playback end", 4000)
            assert p.index == 19
            self.no_feed()

            def clear(dialog):
                assert dialog.clear.isVisible() and dialog.clear.isEnabled()
                QTest.mouseClick(dialog.clear, Qt.LeftButton)
                assert not dialog.isVisible()

            self.modal(lambda: QTest.mouseClick(p.local_stock, Qt.LeftButton), StockDialog, clear)
            self.absent()
            assert p.local_preview is None and v.surface is None
            m.show_editor()
            self.absent()
            self.command(available=False)
            m.profile.setCurrentIndex(m.profile.findData("xy"))
            assert m.study is None
            self.absent()

        def cancel_preview(self, setup):
            p, v, m = self.p, self.v, self.m
            live = p.local_preview
            selected, camera, pin = self.selection(), self.camera(), v.pin
            alternative = replace(setup, pitch=1000)

            def retained():
                assert p.local_preview is live and v.surface.result is live.removal
                assert (self.selection(), self.camera(), v.pin) == (selected, camera, pin)
                self.h_frame(8, seek=False)

            # The genuine worker result has been queued, but Escape wins before Qt delivers it.
            queued = Event()
            replies = []

            def emitted(token, result, issue):
                replies.append((token, result, issue))
                queued.set()

            m.stock_finished.connect(emitted, Qt.DirectConnection)
            try:
                assert m.preview_stock(alternative)
                token = m.job
                assert queued.wait(10) and m.job is token
                assert len(replies) == 1 and replies[0][0] is token and not replies[0][2]
                assert replies[0][1].setup == alternative and replies[0][1].key != live.key
                assert p.this_feed.isVisible() and not p.this_feed.isEnabled()
                assert p.this_feed not in [button for _, button, _ in self.owner.actions_here()]
                retained()
                QTest.keyClick(self.owner, Qt.Key_Escape)
                assert token.is_set() and not m.previewing_stock and self.owner.isVisible()
                QTest.qWait(30)
            finally:
                m.stock_finished.disconnect(emitted)
            retained()

            # Delay an actual returned result while searching Commands and clicking Cancel.
            solve = local.solve
            ready, release, returned = Event(), Event(), Event()

            def deferred(*args, **kwargs):
                result = solve(*args, **kwargs)
                ready.set()
                if not release.wait(10):
                    raise RuntimeError("Temporary preview test did not release the result")
                returned.set()
                return result

            try:
                with patch.object(local, "solve", deferred):
                    assert m.preview_stock(alternative) and ready.wait(8)
                    token = m.job
                    self.command(available=False)
                    assert m.job is token and p.this_feed.isVisible() and not p.this_feed.isEnabled()
                    retained()
                    self.click(p.cancel_preview)
                    assert token.is_set() and m.job is None
                    release.set()
                    assert returned.wait(3)
            finally:
                release.set()
            QTest.qWait(30)
            retained()
            with patch.object(local, "solve", side_effect=ValueError("Sample work budget exhausted.")):
                assert m.preview_stock(alternative)
                self.present()
            assert "budget" in clean(p.stock_message.text())
            retained()
            self.click(p.dismiss_stock)

        def save_review(self, prior):
            before = self.m.files.capture()
            assert before == prior and before.event == 7 and before.line == 8
            assert before.display == "path" and before.material is None
            review, receipt = self.folder / "mixed.millreview", self.folder / "receipt.json"
            files = self.m.files
            assert files.save_path(review, files.disclosure().pin)
            assert files.save_path(receipt, files.disclosure(receipt=True).pin, receipt=True)
            assert files.verify_path(receipt) and mill_project.load(review) == before
            assert "Receipt saved" in self.p.context.text()
            self.p.seek(6)
            assert self.p.run.review.sha256[:10] in self.p.context.text() == self.p.context.toolTip()
            self.p.seek(7)
            assert files.capture() == before
            for path in (review, receipt):
                data = path.read_bytes().lower()
                transient = (b"this feed", b"this_feed", b"feed_frame", b"temporary",
                             b"0.369412", self.p.local_preview.key.encode())
                assert not any(term in data for term in transient), path.name
            fresh = self.new_owner()
            try:
                mill, player = fresh.mill, fresh.mill.player
                assert mill.files.open_path(review)
                self.present(mill)
                assert mill.files.capture() == before
                assert player.index == 7 and player.line == 8 and player.local_preview is None
                assert player.view.surface is None and not player.this_feed.isVisible()
                assert not player.this_feed.isChecked() and not player.feed_legend.isVisible()
                assert not player.view.feed_active and player.view.feed_frame is None
            finally:
                fresh.hide()
                fresh.deleteLater()
                self.owner.activateWindow()
                wait(self.owner.isActiveWindow, "offscreen return from the independent review", 1800)

        def repeated_visits(self):
            p, v = self.p, self.v
            setup = local.Setup(*B_SETUP)
            for paired in (True, False):
                self.open("B", record=paired)
                assert bool(self.m.study.alignment) == paired
                if paired:
                    assert self.m.record == paths["B record"].read_bytes()
                    assert self.m.study.alignment.complete
                    assert (self.m.study.alignment.rows[21], self.m.study.alignment.rows[25]) == (42, 46)
                self.preview(setup)
                self.absent(hidden=False)
                self.pane(p.left_button, True)
                self.pane(p.side_button, True)
                p.seek(21)
                self.click(p.this_feed)
                self.click(p.cameras["Fit"])
                first = self.frame(22, first=4, deeper=0, volume=20., ids=(148, 149, 184, 185))
                assert self.selection() == (22, 33, 1, 3)
                assert v.feed_segment.points[0][:2] == v.feed_segment.points[-1][:2]
                assert first.sample(148) == (0., -5.) and first.sample(1074) is None
                if paired:
                    self.capture("B22-stock")
                self.mouse_event(26)
                second = self.frame(26, first=3, deeper=0, volume=15., ids=(1074, 1109, 1110))
                assert self.selection() == (26, 33, 2, 3)
                assert second.sample(148) is None and second.sample(1074) == (0., -5.)
                if paired:
                    self.capture("B26-stock")
                for event in (23, 24, 25, 23):
                    self.no_feed(event)
                    assert p.line == 33 and p.events[p.index].kind == "rapid"
                self.mouse_event(22)
                self.frame(22, first=4, deeper=0, volume=20., ids=(148, 149, 184, 185))
                p.go_line.setValue(17)
                assert p.line == 17 and p.events[p.index].line != p.line
                self.no_feed()
                self.mouse_event(26)
                QTest.mouseClick(v, Qt.LeftButton, pos=self.cell_point(148))
                assert v.pin == 148 and self.selection() == (26, 33, 2, 3)
                assert "histor" in self.pin_text("unchanged this feed")

        def semicircle(self):
            p, v = self.p, self.v
            self.open("C")
            assert self.m.record == paths["C record"].read_bytes() and self.m.study.alignment.complete
            self.preview(local.Setup(*C_SETUP, interpolate_xy=True))
            self.pane(p.left_button, True)
            self.pane(p.side_button, True)
            p.seek(3)
            self.click(p.this_feed)
            self.click(p.cameras["Fit"])
            self.frame(4, first=10261, deeper=0, volume=160.328125, digest=C_MARKS)
            self.controls_fit()
            assert len(v.feed_segment.points) > 2
            # Mid-arc has visible ink, away from either endpoint and the stock ruler.
            middle = v.feed_segment.points[len(v.feed_segment.points) // 2]
            surface = v.surface
            before = tuple(surface.cursor.heights)
            volume = surface.cursor.volume
            shown = self.raster()
            base = self.base_at_selection()
            assert self.sample_pixels(shown, middle) != self.sample_pixels(base, middle)
            self.capture("C4-stock-arc")
            assert ("zoom for centers" in self.legend()) == (surface.result.pitch_x * v.scale < 3)
            self.no_feed(5)
            assert tuple(surface.cursor.heights) == before and surface.cursor.volume == volume
            cleared = self.raster()
            assert cleared == self.base_at_selection()
            assert self.sample_pixels(cleared, middle) == self.sample_pixels(base, middle)
            self.capture("C5-stock-end")
            p.seek(3)
            self.frame(4, first=10261, deeper=0, volume=160.328125, digest=C_MARKS)
            assert self.raster() == shown
            self.no_feed(3)
            p.seek(3)
            self.frame(4, first=10261, deeper=0, volume=160.328125, digest=C_MARKS)
            for _ in range(2):
                anchor = v._map(middle)
                wheel = G.QWheelEvent(anchor, v.mapToGlobal(anchor), C.QPoint(), C.QPoint(0, 480),
                                      Qt.NoButton, Qt.NoModifier, Qt.ScrollUpdate, False)
                W.QApplication.sendEvent(v, wheel)
                assert wheel.isAccepted()
                self.raster()
            QTest.qWait(150)
            zoomed = self.raster()
            mapped = [v._map(point) for point in v.feed_segment.points]
            assert any(v.area.contains(point) for point in mapped)
            assert any(not v.area.contains(point) for point in mapped)
            self.check_clip(zoomed, self.base_at_selection())
            assert "zoom for centers" not in self.legend()
            self.dense_pixels()
            self.capture("C4-zoom-arc")
            self.page("record")
            self.absent()
            assert p.ref_mode and v.surface is None
            self.command(available=False)
            self.page("working")
            self.absent(hidden=False)
            assert p.index == 3 and v.surface is surface

        def dense_pixels(self, *, full=False):
            # Read the layer independently of the model and path marker.
            # At this magnification one cell is at least 2 logical pixels.
            v = self.v
            self.raster()
            image, value = v._feed_image, v.feed_frame
            ratio = image.devicePixelRatio()
            result = value.result
            assert 2. <= min(result.pitch_x, result.pitch_y) * v.scale <= 12.
            keys = set(value.ids)
            count = gaps = 0
            interior = v.area.adjusted(2, 2, -2, -2)
            for key in keys:
                point = v._map(center(result, key))
                if not interior.contains(point):
                    continue
                x, y = int(point.x() * ratio), int(point.y() * ratio)
                assert image.pixelColor(x, y).alpha() > 120, (key, point, v.scale)
                count += 1
                if not full and key % result.columns and key - 1 not in keys:
                    adjacent = v._map(center(result, key - 1))
                    if interior.contains(adjacent):
                        pixel = image.pixelColor(int(adjacent.x() * ratio), int(adjacent.y() * ratio))
                        assert pixel.alpha() < 20, (key, adjacent, v.scale)
                        gaps += 1
            if full:
                assert count == len(keys) == 16_384
            else:
                assert count > 100 and gaps > 5, (count, gaps)

        def mark_limit(self):
            p, v = self.p, self.v
            self.open("A")
            p.seek(5)
            small = local.Setup(*A_SETUP)
            self.preview(small)
            self.click(p.this_feed)
            for event, count in ((6, 4), (7, 20), (8, 20), (9, 20), (10, 16)):
                p.seek(event - 1)
                self.frame(event, first=count, deeper=0, volume=count * 3.)
            for event in (11, 12, 13):
                self.no_feed(event)
            p.seek(5)
            for w, length, count, expected_volume in (
                    (16, 16, 16384, 768.), (16.125, 16, 16512, 774.),
                    (120, 120, 515524, 24165.1875)):
                self.preview(local.Setup((0, 0, -4), (w, length, 0), 200, 125))
                self.absent(hidden=False)
                assert p.index == 5
                self.click(p.this_feed)
                first, deeper = (count, 0) if count <= 16384 else (None, None)
                frame = self.frame(6, first=first, deeper=deeper, volume=expected_volume, change_count=count)
                assert frame.sample(0) == (0., -3.)
                self.click(p.cameras["Fit"])
                if count <= 16384:
                    assert self.raster() != self.base_at_selection()
                    self.dense_pixels(full=True)
                    self.capture("A6-full-grid")
                    continue
                # Above the cap, an exact pin is still available and no sample glyphs fill the cut stock.
                xyz = (7., 7., 0.)
                assert self.sample_pixels(self.raster(), xyz) == self.sample_pixels(self.base_at_selection(), xyz)
                v.pin_cell(0)
                self.pin_text("first lowering", (0., -3.))
                if count == 515524:
                    assert frame.sample(774755) == (0., -3.)
                    v.pin_cell(774755)
                    self.pin_text("first lowering", (0., -3.))
                    last = frame.result.columns * frame.result.rows - 1
                    assert frame.sample(last) is None
                    v.pin_cell(last)
                    self.pin_text("unchanged this feed")
                    v.clear_pin()
                    self.capture("A6-stock-large")
                else:
                    self.capture("A6-stock-above-limit")
            self.preview(small)
            self.absent(hidden=False)
            assert v.pin is None
            self.click(p.this_feed)
            self.frame(6, first=4, deeper=0, volume=12.)

        def paired(self):
            p, v, m = self.p, self.v, self.m
            self.open("F")
            assert m.study.pitch == 250 and m.study.material == paths["F stock"].read_bytes()
            assert p.local_preview is None and not p.local_stock.isVisible()
            if p.display.currentData() != "stock":
                self.click(p.display.buttons["stock"])
            p.seek(70)
            self.pane(p.left_button, True)
            self.pane(p.side_button, True)
            self.click(p.this_feed)
            frame = self.frame(71, first=1600, deeper=0, volume=300.)
            old = frame.result
            cell = frame.ids[len(frame.ids) // 2]
            v.pin_cell(cell)
            selected = self.selection()
            self.capture("F71-paired")
            self.controls_fit()
            self.click(p.display.buttons["coverage"])
            self.absent()
            assert self.selection() == selected and v.surface.result is old and v.surface.mode == "coverage"
            self.command(available=False)
            self.click(p.display.buttons["stock"])
            self.absent(hidden=False)
            self.click(p.this_feed)
            self.frame(71, first=1600, deeper=0, volume=300.)
            v.pin_cell(cell)
            pose = self.camera()

            refine = mill_workspace.refine
            ready, release, returned = Event(), Event(), Event()

            def deferred(*args, **kwargs):
                ready.set()
                if not release.wait(12):
                    raise RuntimeError("Paired refinement test did not release the worker")
                try:
                    return refine(*args, **kwargs)
                finally:
                    returned.set()

            try:
                with patch.object(mill_workspace, "refine", deferred):
                    self.click(p.finer)
                    assert ready.wait(3) and p.refining and p.this_feed.isVisible() and not p.this_feed.isEnabled()
                    self.frame(71, first=1600, deeper=0, volume=300.)
                    self.command(available=False)
                    self.click(p.finer)
                    assert not p.refining and m.job is None
                    release.set()
                    assert returned.wait(4)
            finally:
                release.set()
            assert (self.selection(), self.camera(), v.pin) == (selected, pose, cell)
            assert v.surface.result is old
            self.frame(71, first=1600, deeper=0, volume=300.)
            self.click(p.finer)
            self.present()
            self.absent(hidden=False)
            new = v.surface.result
            row, col = divmod(cell, old.columns)
            remapped = ((2 * row + 1) * new.rows // (2 * old.rows) * new.columns
                        + (2 * col + 1) * new.columns // (2 * old.columns))
            assert m.study.pitch == 125 and m.study.removal is new and new is not old
            assert v.pin == remapped and self.selection() == selected
            QTest.keyClick(v, Qt.Key_Right, Qt.ShiftModifier)
            assert v.pin == remapped + 1 and self.selection() == selected
            self.capture("F71-refined-reset")

            # An in-memory comment/whitespace edit leaves the pinned original intact.
            self.click(p.this_feed)
            self.click(p.edit_button)
            self.absent()
            m.editor._choose_line(1)
            m.editor.editor.setText(m.editor.editor.text() + " ")
            self.click(m.editor.apply_button)
            assert m.editor.dirty() and m.editor.session.original.data == paths["F"].read_bytes()
            self.click(m.run_button)
            self.present()
            assert p.mode.currentData() == "working" and v.surface is None
            self.absent()
            self.command(available=False)
            self.page("original")
            self.click(p.display.buttons["stock"])
            self.absent(hidden=False)
            self.click(p.this_feed)
            assert v.surface.result is m.study.removal and v.feed_active
            self.page("working")
            self.absent()

    try:
        for width, height in ((1024, 680), (1440, 900)):
            case = Case(width, height)
            try:
                case.mixed()
                case.repeated_visits()
                case.semicircle()
                case.mark_limit()
                case.paired()
            finally:
                case.close()
            print(f"PASS offscreen selected feed {width} × {height}", flush=True)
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
    paths = pin_paths(public, candidates)
    views = args.views.resolve() if args.views else None
    if views:
        assert not any(views.is_relative_to(root) for root in (ROOT, public, candidates))
        views.mkdir(mode=0o700)
    try:
        with TemporaryDirectory(prefix="qcam-selected-feed-") as folder:
            native(paths, views, Path(folder).resolve())
    finally:
        pin_paths(public, candidates)


if __name__ == "__main__":
    main()

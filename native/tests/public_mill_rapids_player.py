"""Exercise Review rapids in the offscreen Mill player on pinned public programs."""
import argparse
from hashlib import sha256
import os
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
# Isolated Python omits the script directory. These N44 imports do no native work.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from public_mill_rapid import PINS, rotate_moves
from public_mill_rapid_player import A_STOCK, B_STOCK, H_STOCK, MODES, R_STOCK, tidy

PINS = {
    **PINS,
    "D": ("camotics/tests/tplTests/DXFTest/expect/stdout",
          "b5291b26fcbe1994e51ded4ba59f907e9d957d3e79f5afc9f1a6f73169e6fc96"),
    "B99": ("linuxcnc/tests/interp/g81/g17/g99/g17-g99-g81.ngc",
            "c63edc3fd02e9be972320b34018741645ab69d97f805c6a0779c26b20b7df35f"),
    "B99 record": ("linuxcnc/tests/interp/g81/g17/g99/expected",
                   "4baa516fd793a4dae4d59080492b9a662a1433cf492a9c46fd71ea8dca7f3b07"),
}
STOCK_EDGE = ((-.0625, -1.0625, -1), (.0625, -.9375, 1), 2, 125)
STOCK_DISTANT = ((80000, 80000, -1), (81000, 81000, 1), 2, 1000)
STOCK_DENSE = ((0, 0, -4), (120, 120, 0), 200, 125)
STOCK_REFUSAL = ((0, 0, -4), (200, 125, 0), 1000, 125)
BELOW_R = ((4, 2013), (11, 72), (18, 57), (25, 3), (256, 125),
           (263, 115), (270, 100), (277, 57))
A_RAPIDS = (3, 4, 11)
FILTERS = ("all", "below", "edge", "unassessed")
CATEGORIES = ("At floor", "Face above", "Near equal", "Face below", "Edge unresolved")
COMMAND_TITLE = "Review rapids… (rapid list)"


def pin_paths(public, candidates):
    paths = {}
    for name, (relative, digest) in PINS.items():
        path = (candidates if name in ("H", "J") else public) / relative
        assert sha256(path.read_bytes()).hexdigest() == digest, f"Changed public input {name}"
        paths[name] = path
    return paths


def native(paths, views, scratch):
    from PySide6.QtTest import QTest
    from qcam_core import mill_local_stock as local, mill_project, mill_rapids as rapids
    from qcam_native import mill_workspace
    from qcam_native.mill_local_stock import StockDialog
    from qcam_native.mill_rapid import RapidDialog
    from qcam_native.navigation import CommandDialog
    from qcam_native.qt_compat import Qt, QtCore as C, QtWidgets as W
    from qcam_native.recovery import DraftShelf
    from qcam_native.review_window import ReviewWindow
    from qcam_native.workspace import MainWindow

    app = W.QApplication([])
    assert app.platformName() == "offscreen"
    # The N44 literal reader enumerates the admitted source blocks independently
    # of the production event stream. The frozen other cases use N45 LEAD values.
    moves = rotate_moves(paths["R"].read_bytes())
    r_identities = tuple((i, move.line, 1, 1) for i, move in enumerate(moves, 1)
                         if move.kind == "rapid")
    r_events = tuple(row[0] for row in r_identities)

    def wait(predicate, reason, ms=25000):
        for _ in range(ms // 10):
            if predicate():
                return
            QTest.qWait(10)
        raise AssertionError(f"Timed out waiting for {reason}")

    def click(button):
        assert button.isVisible() and button.isEnabled(), button.accessibleName()
        assert button.visibleRegion().contains(button.rect().center()), button.accessibleName()
        QTest.mouseClick(button, Qt.LeftButton)

    def contains(text, *phrases):
        for phrase in phrases:
            assert tidy(phrase) in tidy(text), (phrase, text)

    def raw_text(dialog):
        return " ".join(label.text() for label in dialog.findChildren(W.QLabel)
                        if label.isVisible())

    def display_number(text):
        return int(str(text).replace(",", "").replace(" ", "").replace("\u202f", ""))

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
            self.rapids = self.p.rapids
            self.button = self.rapids.button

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

        def modal(self, trigger, dialog_of, inspect, *, delay=55):
            errors, visited = [], []

            def active():
                dialog = app.activeModalWidget()
                visited.append(dialog)
                try:
                    assert dialog is not None and dialog_of(dialog), type(dialog).__name__
                    assert dialog.parentWidget().window() is self.owner and dialog.isModal()
                    wait(dialog.isActiveWindow, "active offscreen modal", 2000)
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
                wait(lambda: bool(visited), "modal scheduled by the action", delay + 500)
                if errors:
                    raise errors[0]
            finally:
                timer.stop()
                timer.deleteLater()
            QTest.qWait(30)

        def wait_study(self, workspace=None):
            m = workspace or self.m
            wait(lambda: m.job is None, "Mill study or temporary stock")
            assert m.player.isVisible() and m.player.study is m.study and m._current(m.study)
            assert not m.player.timer.isActive()

        def open(self, name, *, mode=None, record=True):
            m = self.m
            m.show_editor()
            assert m.editor.open_path(paths[name]), (name, m.editor.status.text())
            profile = mode or MODES.get(name, "explicit")
            m.profile.setCurrentIndex(m.profile.findData(profile))
            assert m.profile.currentData() == profile
            if record:
                click(m.run_button)
                self.wait_study()
            else:
                with patch.object(mill_workspace, "record_bytes", return_value=None):
                    click(m.run_button)
                    self.wait_study()

        def stock(self, setup, *, interpolate=False, reject=False, pending=False):
            lo, hi, diameter, spacing = setup

            def enter(dialog):
                if reject:
                    dialog.maximum[0].clear()
                    QTest.keyClicks(dialog.maximum[0], str(lo[0]))
                    assert dialog.issue.isVisible() and not dialog.preview.isEnabled()
                    QTest.keyClick(dialog, Qt.Key_Escape)
                    return
                for field, value in zip((*dialog.minimum, *dialog.maximum, dialog.diameter),
                                        (*lo, *hi, diameter), strict=True):
                    field.setFocus()
                    field.selectAll()
                    QTest.keyClicks(field, str(value))
                dialog.spacing.setCurrentIndex(dialog.spacing.findData(spacing))
                if interpolate:
                    assert dialog.interpolate is not None
                    if not dialog.interpolate.isChecked():
                        assert dialog.interpolate.isVisible() and dialog.interpolate.isEnabled()
                        dialog.interpolate.setFocus(Qt.TabFocusReason)
                        QTest.keyClick(dialog.interpolate, Qt.Key_Space)
                    assert dialog.interpolate.isChecked()
                else:
                    assert dialog.interpolate is None
                click(dialog.preview)

            self.modal(lambda: click(self.p.local_stock), lambda d: isinstance(d, StockDialog), enter)
            if not reject and not pending:
                self.wait_study()
                preview = self.p.local_preview
                assert preview.setup == local.Setup(*setup, interpolate_xy=interpolate)
                assert self.v.surface.result is preview.removal

        def seek(self, event):
            self.p.seek(event - 1)
            assert self.p.index + 1 == event and not self.p.timer.isActive()

        def position(self):
            p = self.p
            selected = p.events[p.index] if p.index >= 0 else None
            return p.index + 1, p.line, selected.occurrence if selected else None, selected.leg if selected else None

        def display(self, name):
            click(self.p.display.buttons[name])
            assert self.p.display.currentData() == name

        def page(self, name):
            self.p.mode.setCurrentIndex(self.p.mode.findData(name))
            assert self.p.mode.currentData() == name

        def panes(self, opened):
            for control in (self.p.left_button, self.p.side_button):
                if control.isChecked() != opened:
                    click(control)
            wait(lambda: self.p.info.isVisible() == opened and self.p.left_side.isVisible() == opened,
                 "Mill panes", 2000)
            # Hiding both panes posts a layout request after visibility changes.
            # Settle the inspector and viewport before recording the camera.
            QTest.qWait(75)
            if not opened:
                assert self.v.width() >= self.p.width() - 2, (self.v.size(), self.p.size())

        def stable(self, *, panes=None):
            """Invariant settings and accepted bytes across a normal explicit jump."""
            p, v, editor = self.p, self.v, self.m.editor
            surface = v.surface
            if panes is None:
                panes = p.left_button.isChecked(), p.side_button.isChecked()
            return (id(p.study), id(p.local_preview), id(surface), id(surface.result), id(surface.cursor),
                    p.local_preview.key, p.mode.currentData(), p.display.currentData(), p.unit.currentData(),
                    (v.yaw, v.pitch, v.zoom, v.pan.x(), v.pan.y()), v.pin, p.this_feed.isChecked(),
                    *panes, dict(p.stops.choice.filters),
                    editor.session.original.data, editor.session.working.data,
                    editor.session.revision, editor.dirty(), self.m.record,
                    surface.result.offsets, surface.result.volumes,
                    tuple(surface.history(v.pin)) if v.pin is not None else ())

        def state(self, *, panes=None):
            cursor = self.v.surface.cursor
            return (self.stable(panes=panes), self.position(), cursor.index, cursor.volume,
                    sha256(cursor.heights.tobytes()).digest(), self.p.timer.isActive())

        def receipt(self):
            return (self.m.files.capture(), self.m.files.disclosure(receipt=True).pin)

        def capture(self, name, widget=None):
            if views:
                widget = widget or self.owner
                image = views / f"{name}-{self.width}.png"
                assert widget.grab().save(str(image)), image.name
                image.chmod(0o600)

        def unobscured(self, widget, owner):
            assert widget.isVisible(), widget.accessibleName()
            assert widget.visibleRegion().boundingRect() == widget.rect(), (
                widget.accessibleName(), widget.rect(), widget.visibleRegion().boundingRect())
            assert owner.rect().contains(C.QRect(widget.mapTo(owner, C.QPoint()), widget.size())), (
                widget.accessibleName(), widget.geometry(), owner.size())

        def button_fit(self, widget, owner):
            self.unobscured(widget, owner)
            assert widget.fontMetrics().horizontalAdvance(widget.text()) + 8 <= widget.width(), (
                widget.text(), widget.width())

        def owner_fit(self):
            p = self.p
            for widget in (self.button, p.temporary, p.local_stock, p.this_feed, p.track):
                self.unobscured(widget, self.owner)
            self.button_fit(self.button, self.owner)
            assert p.temporary.mapTo(self.owner, C.QPoint()).x() < self.button.mapTo(self.owner, C.QPoint()).x()
            assert self.v.width() >= 450, (self.owner.width(), self.v.width())
            assert "rapid" in self.button.accessibleName().casefold()
            if p.compare_rapid.isVisible():
                self.button_fit(p.compare_rapid, self.owner)
                assert p.compare_rapid.text() != self.button.text()

        def dialog_fit(self, dialog):
            QTest.qWait(35)
            assert dialog.width() <= self.owner.width() and dialog.height() <= self.owner.height(), (
                dialog.size(), self.owner.size())
            for widget in (dialog.filter, dialog.table, dialog.go, dialog.origin, dialog.close_button):
                if widget.isVisible():
                    self.unobscured(widget, dialog)
                    if isinstance(widget, W.QPushButton):
                        self.button_fit(widget, dialog)
            for label in dialog.findChildren(W.QLabel):
                if label.isVisible() and label.text():
                    self.unobscured(label, dialog)
                    if label.wordWrap():
                        assert 0 < label.heightForWidth(label.width()) <= label.height(), (
                            label.text(), label.size(), label.heightForWidth(label.width()))
                    elif type(label) is W.QLabel:
                        advance = max(label.fontMetrics().horizontalAdvance(line)
                                      for line in label.text().splitlines())
                        assert advance <= label.contentsRect().width(), (label.text(), label.size())
            if dialog.filter.isEnabled():
                selector = dialog.filter
                advance = max(selector.fontMetrics().horizontalAdvance(selector.itemText(i))
                              for i in range(selector.count()))
                assert selector.width() >= advance + 16, (advance, selector.size())
            table, model = dialog.table, dialog.table.model()
            if table.isVisible() and model is not None and model.columnCount():
                assert table.horizontalScrollBar().maximum() == 0, table.size()
                header = table.horizontalHeader()
                for column in range(model.columnCount()):
                    assert not table.isColumnHidden(column)
                    heading = model.headerData(column, Qt.Horizontal, Qt.DisplayRole)
                    if heading:
                        assert header.fontMetrics().horizontalAdvance(str(heading)) + 4 <= table.columnWidth(column), (
                            heading, table.columnWidth(column))
                current = table.currentIndex()
                if current.isValid():
                    for column in range(model.columnCount()):
                        index = model.index(current.row(), column)
                        value = str(index.data() or "")
                        rect = table.visualRect(index)
                        assert rect.width() >= table.fontMetrics().horizontalAdvance(value) + 4, (value, rect)
                        assert table.viewport().rect().contains(rect), (value, rect, table.viewport().size())

        def view_bounds(self):
            return C.QRect(self.v.mapTo(self.owner, C.QPoint()), self.v.size())

        def command_title(self):
            if self.button.text().startswith("Back"):
                return self.button.text() + " (review rapids · rapid list)"
            return COMMAND_TITLE

        def commands(self):
            return [entry for entry in self.owner.actions_here() if entry[1] is self.button]

        def availability(self, *, visible, enabled=False):
            assert self.button.isVisible() == visible, (self.position(), visible)
            assert (self.rapids.token is not None) == enabled
            if visible:
                assert self.button.isEnabled() == enabled
            assert self.commands() == ([(self.command_title(), self.button, "Stock")] if enabled else [])
            if not enabled and not visible:
                assert self.rapids.dialog is None

        def command(self, *, enabled=True, activate=False, stale=None):
            expected = [(self.command_title(), self.button, "Stock")] if enabled else []

            def choose(dialog):
                assert dialog.query.hasFocus()
                queries = ["review rapids", "rapid list", "stock rapid list"]
                if self.button.text().startswith("Back"):
                    queries.extend(("back to rapids", "back to list"))
                for query in queries:
                    dialog.query.clear()
                    QTest.keyClicks(dialog.query, query)
                    hits = [dialog.entries[dialog.results.item(i).data(Qt.UserRole)]
                            for i in range(dialog.results.count())]
                    assert hits == expected, (query, hits)
                    assert all(button.isVisibleTo(self.owner) and button.isEnabled() for _, button, _ in hits)
                if stale:
                    token = self.rapids.token
                    stale()
                    assert self.rapids.token is not None and self.rapids.token is not token
                    assert self.commands() == expected
                    QTest.keyClick(dialog.query, Qt.Key_Return)
                elif activate:
                    QTest.keyClick(dialog.query, Qt.Key_Return)
                else:
                    if not enabled:
                        QTest.keyClick(dialog.query, Qt.Key_Return)
                        assert dialog.isVisible()
                    QTest.keyClick(dialog.query, Qt.Key_Escape)

            self.modal(lambda: QTest.keyClick(self.owner.focusWidget() or self.owner,
                                              Qt.Key_K, Qt.ControlModifier),
                       lambda d: isinstance(d, CommandDialog), choose)

        def tab_trigger(self):
            self.v.setFocus(Qt.TabFocusReason)
            wait(self.v.hasFocus, "keyboard start on Mill viewport", 2000)
            visited = set()
            while not self.button.hasFocus():
                target = self.owner.focusWidget()
                assert target is not None and target not in visited, "Review rapids was skipped by Tab"
                visited.add(target)
                QTest.keyClick(target, Qt.Key_Tab)
            QTest.keyClick(self.button, Qt.Key_Space)

        def review(self, inspect, *, trigger=None, delay=55):
            self.modal(trigger or (lambda: click(self.button)),
                       lambda d: d is self.rapids.dialog, inspect, delay=delay)
            assert self.rapids.dialog is None

        def settled(self, dialog, *, events=None, totals=None):
            wait(lambda: dialog.summary is not None, "whole-program rapid result")
            summary = dialog.summary
            assert self.rapids.summary is summary
            assert summary.study is self.p.study and summary.preview is self.p.local_preview
            self.availability(visible=True)
            assert self.m.rapid_dialog is None
            assert dialog.table.editTriggers() == W.QAbstractItemView.NoEditTriggers
            assert not dialog.table.isSortingEnabled()
            assert tuple(dialog.filter.itemData(i) for i in range(dialog.filter.count())) == FILTERS
            if events is not None:
                assert tuple(row.index + 1 for row in summary.rows) == events
            if totals is not None:
                assert (summary.assessed, summary.with_below, summary.with_edge, summary.outside,
                        summary.unknown, summary.stationary) == totals
            return summary

        @staticmethod
        def events(dialog):
            model = dialog.table.model()
            events = tuple(model.index(i, 0).data(Qt.UserRole) for i in range(model.rowCount()))
            assert all(type(event) is int for event in events)
            return tuple(event + 1 for event in events)

        def filter(self, dialog, name, expected, *, keyboard=False):
            selector = dialog.filter
            index = selector.findData(name)
            assert index >= 0
            if keyboard:
                selector.setFocus(Qt.TabFocusReason)
                QTest.keyClick(selector, Qt.Key_Space)
                wait(lambda: selector.view().isVisible(), "rapid filter popup", 1000)
                QTest.keyClick(selector.view(), Qt.Key_Home)
                for _ in range(index):
                    QTest.keyClick(selector.view(), Qt.Key_Down)
                QTest.keyClick(selector.view(), Qt.Key_Return)
            else:
                click(selector)
                wait(lambda: selector.view().isVisible(), "rapid filter popup", 1000)
                model_index = selector.model().index(index, 0)
                popup = selector.view()
                popup.scrollTo(model_index)
                # Let the popup finish opening before a separate pointer
                # gesture. Qt suppresses releases immediately after opening.
                QTest.qWait(W.QApplication.doubleClickInterval() + 50)
                point = popup.visualRect(model_index).center()
                assert popup.viewport().rect().contains(point) and popup.indexAt(point) == model_index
                QTest.mouseMove(popup.viewport(), point)
                QTest.mouseClick(popup.viewport(), Qt.LeftButton, pos=point)
                wait(lambda: not popup.isVisible(), "rapid selection accepted", 1500)
            assert selector.currentData() == name, (selector.currentData(), name)
            assert self.events(dialog) == expected
            assert dialog.go.isEnabled() == bool(expected)
            if not expected:
                contains(raw_text(dialog), "no")

        def select(self, dialog, event):
            table = dialog.table
            index = table.model().index(self.events(dialog).index(event), 0)
            table.scrollTo(index)
            point = table.visualRect(index).center()
            assert table.viewport().rect().contains(point)
            QTest.mouseClick(table.viewport(), Qt.LeftButton, pos=point)
            assert self.selected(dialog) == event
            return point

        @staticmethod
        def selected(dialog):
            current = dialog.table.currentIndex()
            if current.isValid():
                return current.siblingAtColumn(0).data(Qt.UserRole) + 1
            return None

        @staticmethod
        def row_values(dialog, event):
            model = dialog.table.model()
            index = Case.events(dialog).index(event)
            return tuple(model.index(index, i).data(Qt.DisplayRole) for i in range(model.columnCount()))

        def expect_row(self, dialog, event, identity, counts):
            values = self.row_values(dialog, event)
            assert tuple(map(display_number, values[:4])) == identity, values
            assert tuple(map(display_number, values[4:7])) == counts, values

        def close_list(self, dialog, *, keyboard=False):
            if keyboard:
                QTest.keyClick(dialog.table, Qt.Key_Escape)
            else:
                click(dialog.close_button)

        def detail(self, counts, key, *, capture=None):
            self.availability(visible=True, enabled=True)
            before = self.state()
            summary = self.rapids.summary

            def inspect(dialog):
                wait(lambda: dialog.result_data is not None, "single-event rapid comparison")
                result = dialog.result_data
                assert (result.empty, result.above, result.near, result.below, result.edge) == counts
                assert result.focus_key == key == dialog.plot.pin
                assert self.state() == before
                self.availability(visible=True)
                if capture:
                    self.capture(capture, dialog)
                QTest.keyClick(dialog.close_button, Qt.Key_Escape)

            self.modal(lambda: click(self.p.compare_rapid), lambda d: isinstance(d, RapidDialog), inspect)
            assert self.state() == before and self.rapids.summary is summary
            self.availability(visible=True, enabled=True)

        def resize_owner(self, *, dialog=None):
            before, token = self.state(), self.rapids.token
            # The starting Material layout has both panes. The other width
            # remembers its own inspector-only layout across repeated resizes.
            assert self.p.left_button.isChecked() and self.p.side_button.isChecked()
            alternate = self.state(panes=(False, True))
            selection = self.selected(dialog) if dialog is not None else None
            for width in (1079, 1080, 1189, 1190, 1279, 1280, 1279, self.width):
                self.owner.resize(width, self.height)
                QTest.qWait(25)
                assert self.owner.size() == C.QSize(width, self.height), self.owner.size()
                assert self.m.review.text() == ("Path" if width < 1080 else "Path review")
                self.owner_fit()
                other = (width < 1190) != (self.width < 1190)
                assert self.p.left_side.isVisible() == (not other) and self.p.info.isVisible()
                assert self.state() == (alternate if other else before) and self.rapids.token is token
                if dialog is not None:
                    assert self.selected(dialog) == selection
                    self.dialog_fit(dialog)
            assert self.state() == before

        def rotate(self, *, depth):
            p, v = self.p, self.v
            display = "depth" if depth else "stock"
            if p.display.currentData() != display:
                self.display(display)
            self.seek(26)
            click(p.cameras["XY"])
            click(p.cameras["Fit"])
            if not p.this_feed.isChecked():
                click(p.this_feed)
            assert p.this_feed.isChecked()
            if depth:
                p.go_line.setValue(28)
                assert self.position() == (24, 28, 1, 1) and p.events[p.index].line == 27
                v.setFocus(Qt.TabFocusReason)
                QTest.keyClick(v, Qt.Key_Equal)
                center = v.rect().center()
                QTest.mousePress(v, Qt.LeftButton, Qt.ShiftModifier, center)
                QTest.mouseMove(v, center + C.QPoint(28, -18))
                QTest.mouseRelease(v, Qt.LeftButton, Qt.ShiftModifier, center + C.QPoint(28, -18))
                v.pin_cell(100)
                assert v.zoom > 1. and v.pan != C.QPointF()
            else:
                assert self.position() == (26, 30, 1, 1)
                v.pin_cell(53202)
                assert v.feed_frame is not None and v.feed_frame.index == 25
            self.panes(not depth)
            assert v.pin == (100 if depth else 53202)
            assert self.owner.size() == C.QSize(self.width, self.height)
            self.availability(visible=True, enabled=True)
            self.owner_fit()
            before = self.state()
            start_position = self.position()
            before_review = self.receipt()
            saved_result = []
            name = f"R-{display}"
            view_bounds = self.view_bounds()
            self.capture(f"{name}-01-before")
            below_events = tuple(e for e, _ in BELOW_R)

            def first(dialog):
                result = self.settled(dialog, events=r_events, totals=(80, 8, 0, 0, 0, 0))
                saved_result.append(result)
                assert self.events(dialog) == r_events
                assert tuple((row.index + 1, row.line, row.occurrence, row.leg)
                             for row in result.rows) == r_identities
                assert tuple((row.index + 1, row.below) for row in result.rows if row.below) == BELOW_R
                assert tuple(sum(getattr(row, attr) for row in result.rows)
                             for attr in ("empty", "above", "near", "below", "edge")) == (
                                 11099, 13207, 46, 2542, 0)
                assert dialog.table.hasFocus()
                assert self.selected(dialog) in ((24, r_events[0]) if depth else (r_events[0],))
                contains(raw_text(dialog), "Working", "temporary", "flat", "straight",
                         "prior", "actual travel unknown", "stock unchanged", "clearance",
                         "80", "125", "mm", p.run.review.sha256[:10])
                self.dialog_fit(dialog)
                self.capture(f"{name}-02-all", dialog)
                # Tab leaves the event table in one stroke, including when
                # the return action is still disabled. Test both directions.
                selected = self.selected(dialog)
                QTest.keyClick(dialog.table, Qt.Key_Tab)
                assert dialog.close_button.hasFocus()
                QTest.keyClick(dialog.close_button, Qt.Key_Backtab, Qt.ShiftModifier)
                assert dialog.table.hasFocus()
                QTest.keyClick(dialog.table, Qt.Key_Backtab, Qt.ShiftModifier)
                assert dialog.filter.hasFocus()
                QTest.keyClick(dialog.filter, Qt.Key_Tab)
                assert dialog.table.hasFocus() and self.selected(dialog) == selected
                # Navigating the list does not seek the playback cursor.
                QTest.keyClick(dialog.table, Qt.Key_End)
                assert self.selected(dialog) == r_events[-1]
                QTest.keyClick(dialog.table, Qt.Key_Up)
                assert self.selected(dialog) == r_events[-2]
                QTest.keyClick(dialog.table, Qt.Key_Home)
                QTest.keyClick(dialog.table, Qt.Key_Down)
                assert self.selected(dialog) == r_events[1]
                self.filter(dialog, "below", below_events, keyboard=depth)
                self.select(dialog, 25)
                self.expect_row(dialog, 25, (25, 29, 1, 1), (351, 3, 0))
                assert self.state() == before and self.receipt() == before_review
                text = raw_text(dialog)
                contains(text, *CATEGORIES, "80", "8")
                self.dialog_fit(dialog)
                self.capture(f"{name}-03-below", dialog)
                if depth:
                    QTest.keyClick(dialog.table, Qt.Key_Return)
                else:
                    click(dialog.go)

            def second(dialog):
                result = self.settled(dialog)
                assert result is saved_result[0]
                assert dialog.filter.currentData() == "below"
                assert self.events(dialog) == below_events and self.selected(dialog) == 25
                self.dialog_fit(dialog)
                self.capture(f"{name}-05-back", dialog)
                assert dialog.table.hasFocus()
                QTest.keyClick(dialog.table, Qt.Key_Tab)
                assert dialog.origin.hasFocus()
                QTest.keyClick(dialog.origin, Qt.Key_Backtab, Qt.ShiftModifier)
                assert dialog.table.hasFocus() and self.selected(dialog) == 25
                point = self.select(dialog, 256)
                self.expect_row(dialog, 256, (256, 293, 1, 1), (351, 125, 0))
                QTest.mouseDClick(dialog.table.viewport(), Qt.LeftButton, pos=point)

            def return_to_origin(dialog):
                assert self.settled(dialog) is saved_result[0]
                assert dialog.filter.currentData() == "below" and self.selected(dialog) == 256
                assert dialog.origin.isEnabled()
                contains(dialog.origin.text(), "return to start")
                text = tidy(raw_text(dialog) + " " + dialog.origin.text() + " " + dialog.origin.toolTip())
                event, line = start_position[:2]
                assert f"e{event}" in text or f"event {event}" in text, text
                assert f"l{line}" in text or f"line {line}" in text, text
                self.dialog_fit(dialog)
                click(dialog.origin)

            with (patch.object(rapids, "summarize", wraps=rapids.summarize) as scan,
                  patch.object(p, "seek", wraps=p.seek) as seek,
                  patch.object(p, "_show", wraps=p._show) as show):
                if depth:
                    self.review(first, trigger=lambda: self.command(activate=True), delay=190)
                else:
                    self.review(first)
                assert self.position() == (25, 29, 1, 1)
                assert seek.call_count == show.call_count == 1 and seek.call_args.args == (24,)
                assert scan.call_count == 1 and self.stable() == before[0]
                wait(self.button.hasFocus, "focus on Back to rapids after jump", 1500)
                assert "back" in self.button.text().casefold()
                self.owner_fit()
                self.detail((0, 348, 0, 3, 0), 52767, capture=f"{name}-04-compare")
                self.review(second, trigger=self.tab_trigger if depth else lambda: self.command(activate=True),
                            delay=55 if depth else 190)
                assert self.position() == (256, 293, 1, 1)
                assert seek.call_count == show.call_count == 2 and seek.call_args.args == (255,)
                assert scan.call_count == 1 and self.stable() == before[0]
                self.detail((0, 226, 0, 125, 0), 29929)
                self.review(return_to_origin)
                assert scan.call_count == 1 and seek.call_count == 2 and show.call_count == 3
                assert show.call_args.args == (start_position[0] - 1, start_position[1])
            assert self.rapids.summary is None and self.state() == before
            assert self.receipt() == before_review
            wait(self.button.hasFocus, "focus after Return to start", 1500)
            assert "back" not in self.button.text().casefold()
            QTest.qWait(75)
            assert self.view_bounds() == view_bounds, (self.view_bounds(), view_bounds)
            self.capture(f"{name}-06-return")

        def retain_scroll_and_save(self):
            p = self.p
            self.display("stock")
            self.panes(True)
            self.seek(26)
            self.resize_owner()
            files = self.m.files
            assert files.drafts.protect()
            original_draft = files.drafts.entry
            initial = self.state()
            retained = []

            def first(dialog):
                summary = self.settled(dialog, events=r_events)
                point = self.select(dialog, 256)
                scroll = dialog.table.verticalScrollBar().value()
                assert scroll > 0
                retained.append((summary, scroll))
                assert self.state() == initial
                assert files.drafts.entry is original_draft
                QTest.mouseDClick(dialog.table.viewport(), Qt.LeftButton, pos=point)

            def second(dialog):
                summary, scroll = retained[0]
                assert self.settled(dialog) is summary
                assert self.selected(dialog) == 256 and dialog.filter.currentData() == "all"
                assert dialog.table.verticalScrollBar().value() == scroll
                self.resize_owner(dialog=dialog)
                width = dialog.width()
                dialog.resize(530, dialog.height())
                self.dialog_fit(dialog)
                assert self.selected(dialog) == 256
                dialog.resize(width, dialog.height())
                self.dialog_fit(dialog)
                selector = dialog.filter
                click(selector)
                wait(lambda: selector.view().isVisible(), "rapid lists filter popup", 1000)
                QTest.keyClick(selector.view(), Qt.Key_Escape)
                assert dialog.isVisible() and not selector.view().isVisible()
                assert self.selected(dialog) == 256 and dialog.origin.isEnabled()
                self.close_list(dialog, keyboard=True)

            with patch.object(rapids, "summarize", wraps=rapids.summarize) as scan:
                self.review(first)
                assert self.position() == (256, 293, 1, 1)
                jumped = self.state()
                self.review(second)
                assert scan.call_count == 1 and self.state() == jumped
                wait(self.button.hasFocus, "offscreen focus after Escape", 1500)

            project, receipt = self.receipt()
            assert (project.page, project.event, project.line, project.display, project.material) == (
                "working", 255, 293, "path", None)
            # Check the explicit draft checkpoint before saving can reconcile it.
            files.drafts.update_now()
            draft_data = files.drafts.entry.data
            assert draft_data == mill_project.encode(project)
            review = self.folder / "rotate-list.millreview"
            audit = self.folder / "rotate-list-receipt.json"
            assert files.save_path(audit, receipt, receipt=True) and files.verify_path(audit)
            assert files.save_path(review, files.disclosure().pin)
            assert mill_project.load(review) == project and sha256(audit.read_bytes()).hexdigest() == receipt
            forbidden = (b"review rapids", b"back to rapids", b"rapid list", b"rapid_token",
                         b"focus_key", b"temporary stock", p.local_preview.key.encode())
            for data in (review.read_bytes(), audit.read_bytes(), draft_data):
                assert not any(term in data.lower() for term in forbidden)

            # A same-process window is separate from the integrator's cold test.
            owner = self.new_owner()
            try:
                m = owner.mill
                assert m.files.open_path(review)
                self.wait_study(m)
                assert m.files.capture() == project
                reopened = m.player
                assert (reopened.index, reopened.line) == (255, 293)
                assert reopened.display.currentData() == "path" and reopened.local_preview is None
                assert reopened.view.pin is None and not reopened.this_feed.isChecked()
                assert reopened.rapids.summary is reopened.rapids.dialog is reopened.rapids.token is None
                assert not reopened.rapids.button.isVisible()
                assert not any(button is reopened.rapids.button for _, button, _ in owner.actions_here())
                self.capture("R-reopened-path", owner)
            finally:
                owner.hide()
                owner.deleteLater()
                self.owner.activateWindow()
                wait(self.owner.isActiveWindow, "offscreen return to original review", 2000)
            assert self.state() == jumped
            self.seek(24)
            assert self.rapids.summary is None and "back" not in self.button.text().casefold()

        def repeated_visits(self, name, *, record):
            self.open(name, record=record)
            if record:
                assert self.m.record == paths[f"{name} record"].read_bytes()
            else:
                assert self.m.study.alignment is None
            self.stock(B_STOCK)
            self.panes(True)
            self.seek(23)
            before = self.state()
            target = 27 if name == "B" else 26
            target_leg = 4 if name == "B" else 3
            expected_rapid_count = 29 if name == "B" else 28
            assert self.position() == (23, 33, 1, 4)

            def linked(row):
                if name == "B" and record:
                    contains(self.p.info.scope.text(), f"Endpoint matches row {row}")
                    assert self.m.study.alignment.rows[self.p.index] == row

            def forward(dialog):
                summary = self.settled(dialog, totals=(expected_rapid_count - 1, 0, 0, 21, 1, 0))
                events = self.events(dialog)
                assert len(events) == expected_rapid_count and self.selected(dialog) == 23
                if name == "B":
                    assert tuple(row.index + 1 for row in summary.rows if row.line == 33) == (
                        20, 21, 23, 24, 25, 27)
                unknown, = (row for row in summary.rows if row.status == "unknown")
                assert unknown.index + 1 == 6 and unknown.count is None
                self.filter(dialog, "below", ())
                if record and name == "B":
                    self.capture("B-empty-below", dialog)
                self.filter(dialog, "unassessed", (6,), keyboard=True)
                self.select(dialog, 6)
                values = self.row_values(dialog, 6)
                assert all(str(value).strip() in ("—", "–", "-", "None", "") for value in values[4:7]), values
                contains(raw_text(dialog), "unknown")
                if record and name == "B":
                    self.dialog_fit(dialog)
                    self.capture("B-unknown", dialog)
                self.filter(dialog, "all", events)
                self.select(dialog, target)
                self.expect_row(dialog, target, (target, 33, 2, target_leg), (3, 0, 0))
                if record and name == "B":
                    self.capture("B-visit-2-leg-4", dialog)
                assert self.state() == before
                click(dialog.go)

            def backward(dialog):
                self.settled(dialog)
                assert self.selected(dialog) == target
                self.select(dialog, 23)
                self.expect_row(dialog, 23, (23, 33, 1, 4), (4, 0, 0))
                QTest.keyClick(dialog.table, Qt.Key_Enter, Qt.KeypadModifier)

            linked(43)
            with patch.object(rapids, "summarize", wraps=rapids.summarize) as scan:
                self.review(forward)
                assert self.position() == (target, 33, 2, target_leg)
                linked(47)
                self.review(backward)
                assert self.position() == (23, 33, 1, 4)
                linked(43)
                assert scan.call_count == 1 and self.state() == before

                def unknown_jump(dialog):
                    self.settled(dialog)
                    self.filter(dialog, "unassessed", (6,))
                    click(dialog.go)

                self.review(unknown_jump)
                assert self.p.index == 5 and self.p.events[self.p.index].start_mm is None
                self.availability(visible=True, enabled=True)
                assert self.p.rapid_token is None
                assert scan.call_count == 1
            if record:
                self.page("record")
                self.availability(visible=False)
                self.command(enabled=False)
            self.page("original")
            self.availability(visible=False)
            self.command(enabled=False)

        def small_and_large(self):
            self.open("A")
            self.stock(A_STOCK)
            self.seek(3)

            def small(dialog):
                summary = self.settled(dialog, events=A_RAPIDS, totals=(3, 0, 0, 0, 0, 0))
                assert tuple(row.count for row in summary.rows) == (1, 4, 4)
                assert self.events(dialog) == A_RAPIDS
                self.dialog_fit(dialog)
                self.close_list(dialog)

            self.review(small)
            assert self.rapids.summary is None
            self.stock(STOCK_EDGE)

            def edge(dialog):
                self.settled(dialog, events=A_RAPIDS, totals=(3, 0, 2, 1, 0, 0))
                self.filter(dialog, "edge", (3, 4))
                self.select(dialog, 3)
                values = self.row_values(dialog, 3)
                assert tuple(map(display_number, values[4:7])) == (1, 0, 1), values
                contains(raw_text(dialog), "edge unresolved")
                self.dialog_fit(dialog)
                self.capture("A-edge", dialog)
                self.close_list(dialog, keyboard=True)

            self.review(edge)
            for diameter, totals, count in ((2.000001, (3, 1, 0, 1, 0, 0), 1),
                                             (1.999999, (3, 0, 0, 3, 0, 0), 0)):
                self.stock((*STOCK_EDGE[:2], diameter, STOCK_EDGE[-1]))

                def resolved(dialog):
                    self.settled(dialog, events=A_RAPIDS, totals=totals)
                    contains(raw_text(dialog), f"Ø{diameter} mm")
                    assert display_number(self.row_values(dialog, 3)[4]) == count
                    self.dialog_fit(dialog)
                    self.close_list(dialog)

                self.review(resolved)
            self.stock(STOCK_DISTANT)

            def distant(dialog):
                self.settled(dialog, events=A_RAPIDS, totals=(3, 0, 0, 3, 0, 0))
                values = self.row_values(dialog, 3)
                assert tuple(map(display_number, values[4:7])) == (0, 0, 0), values
                contains(str(values[7]), "no", "center")
                self.dialog_fit(dialog)
                self.capture("A-no-centers", dialog)

            self.review(distant)
            self.stock(STOCK_DENSE)

            def dense(dialog):
                self.settled(dialog, events=A_RAPIDS, totals=(3, 0, 0, 0, 0, 0))
                assert tuple(display_number(self.row_values(dialog, event)[4])
                             for event in A_RAPIDS) == (502660, 515524, 515524)
                self.select(dialog, 11)
                self.dialog_fit(dialog)
                self.capture("A-large-counts", dialog)

            self.review(dense)
            self.stock(STOCK_REFUSAL)
            self.seek(3)
            before, receipt = self.state(), self.receipt()

            def refused(dialog):
                wait(lambda: dialog.close_button.text() == "Close", "rapid list refusal", 45000)
                assert self.rapids.summary is None and dialog.summary is None
                assert not dialog.go.isEnabled() and (dialog.table.model() is None
                                                       or dialog.table.model().rowCount() == 0)
                assert not dialog.origin.isEnabled()
                contains(raw_text(dialog), "limit", "compare rapid")
                self.dialog_fit(dialog)
                self.capture("A-work-limit", dialog)
                click(dialog.close_button)

            self.review(refused)
            assert self.state() == before and self.receipt() == receipt
            self.availability(visible=True, enabled=True)

            def single_still_works(dialog):
                wait(lambda: dialog.result_data is not None, "single rapid after list work refusal", 45000)
                assert dialog.result_data.count == 1_600_000
                assert self.state() == before
                click(dialog.close_button)

            self.modal(lambda: click(self.p.compare_rapid), lambda d: isinstance(d, RapidDialog),
                       single_still_works)
            self.stock(A_STOCK)
            self.review(small)

        def delivery_races(self):
            p = self.p
            self.display("stock")
            self.seek(26)
            before, receipt = self.state(), self.receipt()
            solve = rapids.summarize

            def a_b_a():
                self.seek(27)
                self.seek(26)

            # If the stale command bypasses its token check, dismiss the extra
            # modal to surface the assertion instead of blocking the gate.
            timer = C.QTimer(self.owner)
            timer.setSingleShot(True)
            timer.timeout.connect(lambda: self.rapids.dialog and self.rapids.dialog.reject())
            timer.start(1000)
            try:
                with patch.object(rapids, "summarize", wraps=solve) as scan:
                    self.command(stale=a_b_a)
                    assert scan.call_count == 0 and self.rapids.dialog is None
                    assert self.state() == before and self.receipt() == receipt
            finally:
                timer.stop()
                timer.deleteLater()

            with patch.object(rapids, "summarize", wraps=solve) as scan:
                for event in (24, 25, 26):
                    self.seek(event)
                    self.availability(visible=True, enabled=True)
                click(p.play_button)
                assert p.timer.isActive()
                self.availability(visible=True)
                # Commands pauses first, so this query sees the restored action.
                self.command()
                assert not p.timer.isActive() and self.m.job is None and scan.call_count == 0
            self.seek(26)

            def busy(dialog):
                assert dialog.summary is self.rapids.summary is None
                assert not dialog.go.isEnabled() and not dialog.origin.isEnabled()
                assert dialog.close_button.text() == "Cancel"
                assert dialog.table.model() is None or dialog.table.model().rowCount() == 0
                self.availability(visible=True)

            first_ready, release_old, old_finished = Event(), Event(), Event()
            results, observed_cancel = [], []

            def held(study, preview, *, cancelled, **kwargs):
                result = solve(study, preview, cancelled=cancelled, **kwargs)
                first = not results
                results.append(result)
                if first:
                    first_ready.set()
                    if not release_old.wait(25):
                        raise RuntimeError("Offscreen gate did not release the older rapid result")
                    observed_cancel.append(cancelled())
                    old_finished.set()
                return result

            def cancel_first(dialog):
                assert first_ready.wait(12)
                busy(dialog)
                self.capture("R-scan-busy", dialog)
                click(dialog.close_button)

            def newer(dialog):
                result = self.settled(dialog, events=r_events)
                assert len(results) == 2 and result is results[1] and result is not results[0]
                release_old.set()
                assert old_finished.wait(3)
                QTest.qWait(100)
                assert observed_cancel == [True]
                assert dialog.summary is result and self.rapids.summary is result
                assert self.state() == before
                self.close_list(dialog, keyboard=True)

            try:
                with patch.object(rapids, "summarize", held):
                    self.review(cancel_first)
                    assert self.rapids.summary is None and self.state() == before
                    self.review(newer)
            finally:
                release_old.set()

            def queued(*, change):
                computing, release = Event(), Event()
                delivered, errors = [], []

                def deferred(*args, **kwargs):
                    result = solve(*args, **kwargs)
                    computing.set()
                    if not release.wait(15):
                        raise RuntimeError("Offscreen gate did not release a queued rapid result")
                    return result

                def observe(dialog):
                    def before_ui_receive(result, issue):
                        try:
                            assert result is not None and not issue
                            assert dialog.summary is None
                            delivered.append(result)
                            change(dialog)
                        except Exception as exc:
                            errors.append(exc)

                    dialog._finished.connect(before_ui_receive, Qt.DirectConnection)
                    assert computing.wait(12)
                    busy(dialog)
                    release.set()
                    wait(lambda: bool(delivered or errors), "queued rapid delivery")
                    if errors:
                        raise errors[0]

                try:
                    with patch.object(rapids, "summarize", deferred):
                        self.review(observe)
                finally:
                    release.set()
                assert len(delivered) == 1 and self.rapids.summary is None
                assert self.state() == before and self.receipt() == receipt
                self.availability(visible=True, enabled=True)
                return delivered[0]

            cancelled = queued(change=lambda d: QTest.keyClick(d.close_button, Qt.Key_Escape))
            changed = queued(change=lambda _d: a_b_a())

            def after(dialog):
                result = self.settled(dialog, events=r_events)
                assert result is not cancelled and result is not changed
                assert self.state() == before
                self.close_list(dialog)

            self.review(after)
            assert self.rapids.summary is None and self.receipt() == receipt

        def pending_stock(self):
            p = self.p
            self.seek(26)
            before = self.state()
            ready, release, returned = Event(), Event(), Event()
            solve = local.solve

            def deferred(*args, **kwargs):
                result = solve(*args, **kwargs)
                ready.set()
                if not release.wait(20):
                    raise RuntimeError("Offscreen gate did not release the replacement stock")
                returned.set()
                return result

            try:
                with patch.object(local, "solve", deferred):
                    self.stock((*R_STOCK[:3], 500), pending=True)
                    assert ready.wait(12) and self.m.previewing_stock
                    job = self.m.job
                    self.availability(visible=True)
                    self.command(enabled=False)
                    click(p.cancel_preview)
                    assert job.is_set() and self.m.job is None
                    release.set()
                    assert returned.wait(3)
            finally:
                release.set()
            QTest.qWait(40)
            assert self.state() == before
            self.availability(visible=True, enabled=True)
            self.stock(R_STOCK, reject=True)
            assert self.state() == before
            self.availability(visible=True, enabled=True)

        def scope_boundaries(self):
            p, m = self.p, self.m
            for name, mode in (("H", "xy"), ("J", None), ("G18", None), ("G19", None)):
                self.open(name, mode=mode)
                assert not p.local_stock.isVisible(), name
                self.availability(visible=False)
                self.command(enabled=False)

            for name, setup, event in (("C", R_STOCK, 3), ("H", H_STOCK, 2)):
                self.open(name)
                self.availability(visible=False)
                self.stock(setup, interpolate=True)
                self.seek(event)

                def unknown(dialog):
                    result = self.settled(dialog, events=(event,), totals=(0, 0, 0, 0, 1, 0))
                    row, = result.rows
                    assert row.status == "unknown" and row.count is None and row.focus_key is None
                    self.filter(dialog, "unassessed", (event,))
                    contains(raw_text(dialog), "interpolated", "unknown")
                    self.capture(f"{name}-unknown", dialog)

                self.review(unknown)

            self.open("F")
            assert m.study.material == paths["F stock"].read_bytes()
            if p.display.currentData() != "stock":
                self.display("stock")
            assert p.local_preview is None and self.v.surface.result is m.study.removal
            self.availability(visible=False)
            self.command(enabled=False)
            self.display("coverage")
            self.availability(visible=False)
            self.command(enabled=False)

            self.open("R")
            self.stock(R_STOCK)
            self.seek(26)
            self.display("path")
            self.availability(visible=False)
            self.command(enabled=False)
            self.display("stock")
            self.availability(visible=True, enabled=True)
            token = self.rapids.token
            before = self.state()
            # Simulate unapplied text through the existing scope predicate so
            # this check exercises a pending edit without writing new program text.
            with patch.object(m.editor, "_pending", return_value=True):
                m._sync_stock_controls()
                self.availability(visible=False)
                self.command(enabled=False)
            m._sync_stock_controls()
            self.availability(visible=True, enabled=True)
            assert self.rapids.token is not token and self.state() == before

            def invalidates(change):
                def show(dialog):
                    self.settled(dialog, events=r_events)
                    change()
                    assert not dialog.isVisible()
                self.review(show)
                assert self.rapids.summary is None

            invalidates(lambda: p.display.setCurrentIndex(p.display.findData("depth")))
            assert p.display.currentData() == "depth"
            self.availability(visible=True, enabled=True)
            invalidates(p.play)
            assert p.timer.isActive()
            p.pause()
            self.seek(26)
            invalidates(p.clear_local_preview)
            self.availability(visible=False)
            self.stock(R_STOCK)
            self.seek(26)
            invalidates(lambda: m.profile.setCurrentIndex(m.profile.findData("explicit")))
            self.availability(visible=False)
            self.open("R")
            self.stock(R_STOCK)
            self.seek(26)
            invalidates(p.release)
            assert p.study is None and p.local_preview is None
            self.availability(visible=False)
            self.open("R")
            self.stock(R_STOCK)
            self.seek(26)
            invalidates(lambda: self.owner.park("review"))
            assert not self.owner.isVisible() and app.activeWindow() is not self.owner
            self.availability(visible=False)
            self.owner.show()
            self.owner.activateWindow()
            wait(self.owner.isActiveWindow, "offscreen reopened paused Mill", 2000)
            self.availability(visible=True, enabled=True)
            assert self.position() == (26, 30, 1, 1)
            self.review(lambda d: self.settled(d, events=r_events))

        def run(self):
            self.open("R")
            self.seek(26)
            self.availability(visible=False)
            self.command(enabled=False)
            self.stock(R_STOCK)
            self.rotate(depth=False)
            self.rotate(depth=True)
            self.retain_scroll_and_save()
            self.delivery_races()
            self.pending_stock()
            self.repeated_visits("B", record=True)
            self.repeated_visits("B", record=False)
            self.repeated_visits("B99", record=True)
            self.small_and_large()
            self.scope_boundaries()

    try:
        for width, height in ((1024, 680), (1440, 900)):
            case = Case(width, height)
            try:
                case.run()
            finally:
                case.dispose()
            print(f"PASS offscreen rapid list {width}", flush=True)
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
        with TemporaryDirectory(prefix="qcam-rapid-list-") as directory:
            native(paths, views, Path(directory).resolve())
    finally:
        pin_paths(public, candidates)


if __name__ == "__main__":
    main()

"""Exercise the offscreen rapid sample spacing comparison on pinned programs."""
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
sys.path.insert(0, str(Path(__file__).resolve().parent))  # Python -I
from public_mill_rapid import rotate_oracle
from public_mill_rapid_player import A_STOCK, B_STOCK, H_STOCK, MODES, R_STOCK, tidy
from public_mill_rapids import pinned
from public_mill_rapids_player import CATEGORIES, FILTERS, STOCK_DISTANT, STOCK_EDGE

COMPARE_FILTERS = ("all", "changed", "below_changed", "edge_changed", "coverage_changed",
                   "counts_only", "unassessed")
CHANGED = (17, 18, 25, 31, 94, 95, 186, 192, 262, 263, 269)
BELOW_CHANGED = (18, 25)
R_COUNTS = {
    18: ((2, 18, 0, 3, 0), (0, 6, 0, 0, 0)),
    25: ((0, 21, 0, 0, 0), (0, 6, 0, 1, 0)),
}
SQUARE_RAPIDS = (3, 4, 11)
BOUNDED_REFUSAL = ((0, 0, -4), (200, 125, 0), 1000, 500)
OFF_PATH = ((40, 40, -4), (52.25, 52.5, 0), 2, 1000)
STRESS = ((0, 0, -4), (120, 120, 0), 200, 500)
DASHES = ("—", "–", "-", "", "None")


def native(public, candidates, views, scratch, r_counts, focus_keys):
    from PySide6.QtTest import QTest
    from shiboken6 import isValid
    from qcam_core import mill_local_stock as local, mill_project, mill_rapids as rapids
    from qcam_native import mill_workspace
    from qcam_native.mill_local_stock import StockDialog
    from qcam_native.mill_rapid import RapidDialog
    from qcam_native.mill_rapids import RapidListDialog
    from qcam_native.navigation import CommandDialog
    from qcam_native.qt_compat import Qt, QtCore as C, QtWidgets as W
    from qcam_native.recovery import DraftShelf
    from qcam_native.review_window import ReviewWindow
    from qcam_native.workspace import MainWindow
    from public_mill_rapids_player import pin_paths

    paths = pin_paths(public, candidates)
    app = W.QApplication([])
    assert app.platformName() == "offscreen"

    def wait(predicate, reason, ms=20000):
        for _ in range(ms // 10):
            if predicate():
                return
            QTest.qWait(10)
        raise AssertionError(f"Timed out waiting for {reason}")

    def click(widget):
        assert widget.isVisible() and widget.isEnabled(), widget.accessibleName()
        assert widget.visibleRegion().contains(widget.rect().center()), widget.accessibleName()
        QTest.mouseClick(widget, Qt.LeftButton)

    def contains(got, *phrases):
        for phrase in phrases:
            assert tidy(phrase) in tidy(got), (phrase, got)

    def labels(widget):
        return " ".join(child.text() for child in widget.findChildren(W.QLabel) if child.isVisible())

    def number(value):
        return int(str(value).replace(",", "").replace("\u202f", ""))

    def counts(row):
        return row.empty, row.above, row.near, row.below, row.edge

    def keys(selector):
        return tuple(selector.itemData(i) for i in range(selector.count()))

    def choose(selector, value, *, keyboard=False):
        assert selector.isEnabled(), selector.accessibleName()
        index = selector.findData(value)
        assert index >= 0, (value, keys(selector))
        popup = selector.view()
        if keyboard:
            assert selector.hasFocus(), selector.accessibleName()
            QTest.keyClick(selector, Qt.Key_Space)
            wait(popup.isVisible, "keyboard combo popup", 1200)
            QTest.keyClick(popup, Qt.Key_Home)
            for _ in range(index):
                QTest.keyClick(popup, Qt.Key_Down)
            QTest.keyClick(popup, Qt.Key_Return)
        else:
            click(selector)
            wait(popup.isVisible, "pointer combo popup", 1200)
            item = selector.model().index(index, 0)
            popup.scrollTo(item)
            QTest.qWait(W.QApplication.doubleClickInterval() + 50)
            point = popup.visualRect(item).center()
            assert popup.indexAt(point) == item
            QTest.mouseMove(popup.viewport(), point)
            QTest.mouseClick(popup.viewport(), Qt.LeftButton, pos=point)
        wait(lambda: not popup.isVisible(), "combo acceptance", 1500)
        assert selector.currentData() == value, (value, selector.currentData())

    def events(dialog):
        model = dialog.table.model()
        ids = tuple(model.index(i, 0).data(Qt.UserRole) for i in range(model.rowCount()))
        assert all(type(index) is int for index in ids), ids
        return tuple(index + 1 for index in ids)

    def values(dialog, event):
        model = dialog.table.model()
        row = events(dialog).index(event)
        return tuple(model.index(row, col).data(Qt.DisplayRole) for col in range(model.columnCount()))

    def selected(dialog):
        index = dialog.table.currentIndex()
        return index.siblingAtColumn(0).data(Qt.UserRole) + 1 if index.isValid() else None

    def select(dialog, event):
        table = dialog.table
        index = table.model().index(events(dialog).index(event), 0)
        table.scrollTo(index)
        point = table.visualRect(index).center()
        assert table.viewport().rect().contains(point)
        QTest.mouseClick(table.viewport(), Qt.LeftButton, pos=point)
        assert selected(dialog) == event

    def list_state(dialog):
        return dialog.filter.currentData(), selected(dialog), dialog.table.verticalScrollBar().value()

    def set_filter(dialog, key, visible=None, *, keyboard=False):
        selector = dialog.filter
        if keyboard:
            selector.setFocus(Qt.TabFocusReason)
            choose(selector, key, keyboard=True)
        else:
            selector.setCurrentIndex(selector.findData(key))
        assert selector.currentData() == key
        shown = events(dialog)
        if visible is not None:
            assert shown == visible, (key, shown, visible)
        assert dialog.go.isEnabled() == bool(shown)
        if not shown:
            assert dialog.notice.isVisible() and dialog.notice.text() == "No events match this filter."

    class Case:
        def __init__(self, width, height):
            self.width, self.height = width, height
            self.folder = scratch / str(width)
            self.folder.mkdir(mode=0o700)
            recovery = DraftShelf(self.folder / "Drafts").new()
            self.main = MainWindow(reader_python=Path(os.environ["QCAM_READER_PYTHON"]), recovery=recovery)
            self.main.resize(width, height)
            self.main.show()
            self.owner = self.new_owner()
            self.m = self.owner.mill
            self.p = self.m.player
            self.v = self.p.view
            self.rapid = self.p.rapids
            self.button = self.rapid.button

        def new_owner(self):
            owner = ReviewWindow(self.main)
            owner.setModal(True)
            owner.resize(self.width, self.height)
            owner.show()
            owner.activateWindow()
            wait(owner.isActiveWindow, "offscreen Mill owner", 2000)
            return owner

        def dispose(self):
            if isValid(self.owner):
                self.m.cancel()
                self.owner.hide()
                self.owner.deleteLater()
            self.main.hide()
            self.main.deleteLater()
            C.QCoreApplication.sendPostedEvents(None, C.QEvent.Type.DeferredDelete)

        def modal(self, trigger, kind, inspect, *, delay=55):
            errors, visits = [], []

            def observe():
                dialog = app.activeModalWidget()
                visits.append(dialog)
                try:
                    assert isinstance(dialog, kind), (kind.__name__, type(dialog).__name__)
                    assert dialog.parentWidget().window() is self.owner
                    assert dialog.isModal()
                    wait(dialog.isActiveWindow, "active offscreen dialog", 2000)
                    inspect(dialog)
                except Exception as exc:
                    errors.append(exc)
                finally:
                    if isinstance(dialog, W.QDialog) and dialog is not self.owner and isValid(dialog):
                        if dialog.isVisible():
                            dialog.reject()

            timer = C.QTimer()
            timer.setSingleShot(True)
            timer.timeout.connect(observe)
            timer.start(delay)
            try:
                trigger()
                wait(lambda: bool(visits), "dialog opened by action", delay + 500)
                if errors:
                    raise errors[0]
            finally:
                timer.stop()
            QTest.qWait(30)

        def ready(self, m=None):
            m = m or self.m
            wait(lambda: m.job is None, "current Mill study or preview")
            assert m.player.study is m.study and m._current(m.study) and m.player.isVisible()

        def open(self, name, *, record=True, mode=None):
            m = self.m
            m.show_editor()
            assert m.editor.open_path(paths[name]), name
            mode = mode or MODES.get(name, "explicit")
            m.profile.setCurrentIndex(m.profile.findData(mode))
            assert m.profile.currentData() == mode
            if record:
                click(m.run_button)
                self.ready()
            else:
                with patch.object(mill_workspace, "record_bytes", return_value=None):
                    click(m.run_button)
                    self.ready()
                assert m.study.alignment is None

        def stock(self, setup, *, interpolate=False):
            lo, hi, diameter, pitch = setup

            def enter(dialog):
                fields = (*dialog.minimum, *dialog.maximum, dialog.diameter)
                for field, value in zip(fields, (*lo, *hi, diameter), strict=True):
                    field.setFocus()
                    field.selectAll()
                    QTest.keyClicks(field, str(value))
                dialog.spacing.setCurrentIndex(dialog.spacing.findData(pitch))
                if interpolate:
                    assert dialog.interpolate is not None and dialog.interpolate.isVisible()
                    if not dialog.interpolate.isChecked():
                        assert not dialog.preview.isEnabled()
                        QTest.keyClick(dialog.diameter, Qt.Key_Tab)
                        assert dialog.spacing.hasFocus()
                        QTest.keyClick(dialog.spacing, Qt.Key_Tab)
                        assert dialog.interpolate.hasFocus()
                        QTest.keyClick(dialog.interpolate, Qt.Key_Space)
                    assert dialog.interpolate.isChecked()
                else:
                    assert dialog.interpolate is None
                assert dialog.preview.isEnabled(), dialog.issue.text()
                click(dialog.preview)

            self.modal(lambda: click(self.p.local_stock), StockDialog, enter)
            self.ready()
            assert self.p.local_preview.setup == local.Setup(*setup, interpolate_xy=interpolate)
            assert self.v.surface.result is self.p.local_preview.removal

        def seek(self, event):
            self.p.seek(event - 1)
            assert self.p.index + 1 == event and not self.p.timer.isActive()

        def position(self):
            e = self.p.events[self.p.index]
            return self.p.index + 1, self.p.line, e.occurrence, e.leg

        def display(self, mode):
            if self.p.display.currentData() != mode:
                click(self.p.display.buttons[mode])
            assert self.p.display.currentData() == mode

        def panes(self, show):
            for button in (self.p.left_button, self.p.side_button):
                if button.isChecked() != show:
                    click(button)
            assert self.p.info.isVisible() == self.p.left_side.isVisible() == show
            QTest.qWait(75)
            if not show:
                assert self.v.width() >= self.p.width() - 2, (self.v.size(), self.p.size())

        def stable(self, *, panes=None):
            p, v, m = self.p, self.v, self.m
            session, surface = m.editor.session, v.surface
            removal = surface.result
            if panes is None:
                panes = p.left_button.isChecked(), p.side_button.isChecked()
            return (id(p.study), id(p.local_preview), id(surface), id(removal), id(surface.cursor),
                    p.local_preview.key, p.mode.currentData(), p.display.currentData(), p.unit.currentData(),
                    (v.yaw, v.pitch, v.zoom, v.pan.x(), v.pan.y()), v.pin, p.this_feed.isChecked(),
                    *panes, dict(p.stops.choice.filters),
                    session.original.data, session.working.data, session.revision, m.editor.dirty(), m.record,
                    removal.offsets, removal.volumes, removal.feed_extents,
                    tuple(sha256(data).digest() for data in (removal.ids, removal.before, removal.after)),
                    tuple(surface.history(v.pin)) if v.pin is not None else ())

        def state(self, *, panes=None):
            cursor = self.v.surface.cursor
            return (self.stable(panes=panes), self.position(), cursor.index, cursor.volume,
                    sha256(cursor.heights.tobytes()).digest(), self.p.timer.isActive())

        def receipt(self):
            return self.m.files.capture(), self.m.files.disclosure(receipt=True).pin

        def capture(self, name, widget=None):
            if views:
                name = views / f"{name}-{self.width}.png"
                assert (widget or self.owner).grab().save(str(name)), name.name
                name.chmod(0o600)

        def fit(self, dialog):
            QTest.qWait(35)
            assert dialog.width() <= self.owner.width() and dialog.height() <= self.owner.height(), (
                dialog.size(), self.owner.size())
            for widget in (dialog.table, dialog.filter, dialog.other_pitch, dialog.compare_spacing,
                           dialog.clear_spacing, dialog.origin, dialog.close_button, dialog.go,
                           *dialog.findChildren(W.QLabel)):
                if not widget.isVisible() or isinstance(widget, W.QLabel) and not widget.text():
                    continue
                origin = widget.mapTo(dialog, C.QPoint())
                assert dialog.rect().contains(C.QRect(origin, widget.size())), (widget.accessibleName(), origin)
                assert widget.visibleRegion().boundingRect() == widget.rect(), (
                    widget.accessibleName(), widget.visibleRegion().boundingRect(), widget.rect())
                if isinstance(widget, W.QPushButton):
                    assert widget.fontMetrics().horizontalAdvance(widget.text()) + 8 <= widget.width(), (
                        widget.text(), widget.width())
                elif isinstance(widget, W.QComboBox):
                    option = W.QStyleOptionComboBox()
                    widget.initStyleOption(option)
                    available = widget.style().subControlRect(W.QStyle.CC_ComboBox, option,
                                                              W.QStyle.SC_ComboBoxEditField, widget)
                    assert widget.fontMetrics().horizontalAdvance(widget.currentText()) <= available.width(), (
                        widget.currentText(), available.width())
                elif isinstance(widget, W.QLabel) and widget.wordWrap():
                    assert widget.heightForWidth(widget.width()) <= widget.height(), (widget.text(), widget.size())
                elif type(widget) is W.QLabel:
                    assert max(map(widget.fontMetrics().horizontalAdvance, widget.text().splitlines())) <= (
                        widget.contentsRect().width()), (widget.text(), widget.size())
            table, model = dialog.table, dialog.table.model()
            assert table.horizontalScrollBar().maximum() == 0 and not table.isSortingEnabled()
            assert table.editTriggers() == W.QAbstractItemView.NoEditTriggers
            for column in range(model.columnCount()):
                heading = str(model.headerData(column, Qt.Horizontal, Qt.DisplayRole) or "")
                assert not table.isColumnHidden(column)
                assert table.horizontalHeader().fontMetrics().horizontalAdvance(heading) + 4 <= (
                    table.columnWidth(column)), (heading, table.columnWidth(column))
                current = table.currentIndex()
                if current.isValid():
                    index = current.siblingAtColumn(column)
                    cell = table.visualRect(index)
                    text = str(index.data() or "")
                    assert table.viewport().rect().contains(cell), (text, cell, table.viewport().rect())
                    assert table.fontMetrics().horizontalAdvance(text) + 4 <= cell.width(), (text, cell)

        def resize(self, dialog):
            event, state = selected(dialog), self.state()
            # The starting layout was set to both or neither, and the
            # other layout keeps its own inspector-only Material view.
            both = self.p.left_button.isChecked()
            assert self.p.side_button.isChecked() == both
            alternate = self.state(panes=(False, True))
            for width, height in ((1079, self.height), (1080, self.height), (1189, self.height),
                                  (1190, self.height), (1279, 819), (1280, 820), (1279, 819),
                                  (self.width, self.height)):
                self.owner.resize(width, height)
                QTest.qWait(25)
                assert self.owner.size() == C.QSize(width, height)
                assert self.m.review.text() == ("Path" if width < 1080 else "Path review")
                other = (width < 1190) != (self.width < 1190)
                assert self.p.left_side.isVisible() == (both and not other)
                assert self.p.info.isVisible() == (both or other)
                assert selected(dialog) == event and self.state() == (alternate if other else state)
                self.fit(dialog)
            assert self.state() == state
            width, height = dialog.width(), dialog.height()
            dialog.resize(530, height)
            self.fit(dialog)
            assert selected(dialog) == event
            dialog.resize(width, height)

        def command(self):
            def activate(dialog):
                assert dialog.query.hasFocus()
                for query in ("review rapids", "rapid list"):
                    dialog.query.clear()
                    QTest.keyClicks(dialog.query, query)
                    hits = [dialog.entries[dialog.results.item(i).data(Qt.UserRole)]
                            for i in range(dialog.results.count())]
                    assert hits == [("Review rapids… (rapid list)", self.button, "Stock")], hits
                QTest.keyClick(dialog.query, Qt.Key_Return)

            self.modal(lambda: QTest.keyClick(self.owner.focusWidget() or self.owner,
                                              Qt.Key_K, Qt.ControlModifier), CommandDialog, activate)

        def review(self, inspect, *, command=False):
            trigger = self.command if command else lambda: click(self.button)
            self.modal(trigger, RapidListDialog, inspect, delay=195 if command else 55)
            assert self.rapid.dialog is None

        def settled(self, dialog, *, ordinary=True):
            wait(lambda: dialog.summary is not None, "base rapid list")
            base = dialog.summary
            assert self.rapid.summary is base and base.preview is self.p.local_preview
            assert base.study is self.p.study and self.rapid.dialog is dialog
            assert not self.button.isEnabled()
            assert not any(button is self.button or button is dialog.compare_spacing
                           for _, button, _ in self.owner.actions_here())
            if ordinary:
                assert keys(dialog.filter) == FILTERS and dialog.spacing_result is None
                assert keys(dialog.other_pitch) == (None, *(p for p in (125, 250, 500, 1000)
                                                            if p != base.preview.setup.pitch))
                assert dialog.other_pitch.currentData() is None and dialog.other_pitch.isEnabled()
                assert not dialog.compare_spacing.isEnabled()
                assert not (dialog.clear_spacing.isVisible() and dialog.clear_spacing.isEnabled())
                contains(dialog.other_pitch.accessibleName(), "maximum sample spacing", "mm")
                contains(dialog.compare_spacing.accessibleName(), "compare rapid events at two sample spacings")
            return base

        def compared(self, dialog, base, pitch):
            wait(lambda: not dialog.spacing_busy, "completed alternate comparison", 45000)
            result = dialog.spacing_result
            assert result is not None, labels(dialog)
            assert dialog.summary is self.rapid.summary is result.current is base
            assert result.other_setup.pitch == dialog.other_pitch.currentData() == pitch
            assert tuple(row.current is old for row, old in zip(result.rows, base.rows, strict=True)) == (
                True,) * len(base.rows)
            assert keys(dialog.filter) == COMPARE_FILTERS
            assert not dialog.other_pitch.isEnabled()
            assert dialog.clear_spacing.isVisible() and dialog.clear_spacing.isEnabled()
            assert not (dialog.compare_spacing.isVisible() and dialog.compare_spacing.isEnabled())
            contains(labels(dialog), "sample centers are not paired", "go to event uses current stock")
            return result

        def detail(self, expected_counts, focus, capture=None):
            before = self.state()

            def inspect(dialog):
                wait(lambda: dialog.result_data is not None, "single rapid on current grid")
                result = dialog.result_data
                assert counts(result) == expected_counts
                assert result.focus_key == dialog.plot.pin == focus
                assert self.state() == before
                if capture:
                    self.capture(capture, dialog)
                QTest.keyClick(dialog.close_button, Qt.Key_Escape)

            self.modal(lambda: click(self.p.compare_rapid), RapidDialog, inspect)
            assert self.state() == before

        def rotate(self, *, depth=False, reverse=False):
            p, v = self.p, self.v
            active, other = (1000, 500) if reverse else (500, 1000)
            self.open("R")
            self.stock((*R_STOCK[:3], active))
            self.display("depth" if depth else "stock")
            self.seek(26)
            click(p.cameras["XY"])
            click(p.cameras["Fit"])
            if not p.this_feed.isChecked():
                click(p.this_feed)
            v.pin_cell(100)
            assert v.pin == 100
            self.panes(not depth)
            if depth:
                p.go_line.setValue(28)
                assert self.position() == (24, 28, 1, 1) and p.events[p.index].line == 27
                v.setFocus(Qt.TabFocusReason)
                QTest.keyClick(v, Qt.Key_Equal)
                center = v.rect().center()
                QTest.mousePress(v, Qt.LeftButton, Qt.ShiftModifier, center)
                QTest.mouseMove(v, center + C.QPoint(28, -18))
                QTest.mouseRelease(v, Qt.LeftButton, Qt.ShiftModifier, center + C.QPoint(28, -18))
                assert v.zoom > 1. and v.pan != C.QPointF()
            else:
                assert self.position() == (26, 30, 1, 1)
            start, before, receipt = self.position(), self.state(), self.receipt()
            view_bounds = C.QRect(v.mapTo(self.owner, C.QPoint()), v.size())
            name = "R-reverse" if reverse else "R-depth" if depth else "R-stock"
            self.capture(f"{name}-01-before")
            retained = {}

            def begin(dialog):
                base = self.settled(dialog)
                retained["base"] = base
                assert len(base.rows) == 80 and base.with_below == 7
                assert dialog.table.hasFocus()
                assert tuple(row.index + 1 for row in base.rows) == r_events
                below_events = tuple(row.index + 1 for row in base.rows if row.below)
                assert len(below_events) == 7
                self.fit(dialog)
                self.capture(f"{name}-02-list", dialog)
                QTest.keyClick(dialog.table, Qt.Key_End)
                assert selected(dialog) == r_events[-1]
                QTest.keyClick(dialog.table, Qt.Key_Home)
                assert selected(dialog) == r_events[0]
                QTest.keyClick(dialog.table, Qt.Key_Tab)
                assert dialog.close_button.hasFocus()
                QTest.keyClick(dialog.close_button, Qt.Key_Backtab, Qt.ShiftModifier)
                assert dialog.table.hasFocus()
                set_filter(dialog, "below", below_events)
                ordinary_event = 25 if reverse else 18
                select(dialog, ordinary_event)
                retained["ordinary"] = list_state(dialog)
                # Separate the spacing combo's Escape from Escape on the list.
                QTest.keyClick(dialog.table, Qt.Key_Backtab, Qt.ShiftModifier)
                assert dialog.filter.hasFocus()
                QTest.keyClick(dialog.filter, Qt.Key_Backtab, Qt.ShiftModifier)
                assert dialog.other_pitch.hasFocus()
                QTest.keyClick(dialog.other_pitch, Qt.Key_Space)
                wait(dialog.other_pitch.view().isVisible, "Other max popup", 1000)
                QTest.keyClick(dialog.other_pitch.view(), Qt.Key_Escape)
                assert dialog.isVisible() and dialog.other_pitch.currentData() is None
                if depth:
                    dialog.other_pitch.setFocus(Qt.TabFocusReason)
                    choose(dialog.other_pitch, other, keyboard=True)
                else:
                    choose(dialog.other_pitch, other)
                assert alt.call_count == 0 and scan.call_count == 1
                assert dialog.compare_spacing.isEnabled() and self.state() == before
                if depth:
                    QTest.keyClick(dialog.other_pitch, Qt.Key_Tab)
                    assert dialog.compare_spacing.hasFocus()
                    QTest.keyClick(dialog.compare_spacing, Qt.Key_Return)
                else:
                    click(dialog.compare_spacing)
                result = self.compared(dialog, base, other)
                retained["result"] = result
                assert dialog.filter.currentData() == "changed", dialog.filter.currentData()
                wait(dialog.table.hasFocus, "rapid table focus after comparison", 1200)
                assert selected(dialog) == ordinary_event and events(dialog) == CHANGED
                assert (result.changed, result.counts_only, result.same, result.unassessed) == (11, 69, 0, 0)
                assert result.below_changed == 2 and result.edge_changed == result.coverage_changed == 0
                assert sum(row.other[3] > 0 for row in result.rows) == 7
                contains(dialog.totals.text(), "11", "69", "7", "Face below")
                contains(labels(dialog), "108 × 60", "54 × 30", "0.5", "1 mm", "Ø2 mm", "temporary",
                         "Working", "prior sample heights", "straight", "actual travel unknown", "clearance")
                assert self.state() == before and self.receipt() == receipt
                self.fit(dialog)
                self.capture(f"{name}-03-changed", dialog)
                set_filter(dialog, "edge_changed", ())
                set_filter(dialog, "counts_only", tuple(event for event in r_events if event not in CHANGED))
                set_filter(dialog, "below_changed", BELOW_CHANGED, keyboard=depth)
                for event, line in ((18, 21), (25, 29)):
                    select(dialog, event)
                    row = values(dialog, event)
                    left, right = R_COUNTS[event][::-1] if reverse else R_COUNTS[event]
                    assert tuple(map(number, row[:6])) == (event, line, 1, 1, left[3], right[3]), row
                    change = next(row for row in result.rows if row.current.index + 1 == event)
                    assert counts(change.current) == left and change.other == right
                    shown = tuple(tuple(number(field.text()) for field in side) for side in dialog.spacing_readings)
                    assert shown == (left, right)
                    contains(labels(dialog), *CATEGORIES, "Current", "Other")
                    contains(dialog.reading.text(), "Current", "Other", "Face below")
                    self.fit(dialog)
                    self.capture(f"{name}-04-E{event}", dialog)
                self.resize(dialog)
                assert self.state() == before and self.receipt() == receipt
                retained["compared"] = list_state(dialog)
                if depth:
                    QTest.keyClick(dialog.table, Qt.Key_Return)
                else:
                    click(dialog.go)

            def back(dialog):
                base = self.settled(dialog, ordinary=False)
                assert base is retained["base"]
                assert self.compared(dialog, base, other) is retained["result"]
                assert list_state(dialog) == retained["compared"]
                assert dialog.origin.isEnabled() and dialog.table.hasFocus()
                self.fit(dialog)
                self.capture(f"{name}-07-back", dialog)
                jumped, saved = self.state(), self.receipt()
                click(dialog.clear_spacing)
                assert self.settled(dialog) is base
                assert list_state(dialog) == retained["ordinary"]
                assert self.state() == jumped and self.receipt() == saved
                self.fit(dialog)
                self.capture(f"{name}-08-current-only", dialog)
                click(dialog.origin)

            with (patch.object(local, "solve", wraps=local.solve) as alt,
                  patch.object(rapids, "summarize", wraps=rapids.summarize) as scan,
                  patch.object(p, "seek", wraps=p.seek) as seek,
                  patch.object(p, "_show", wraps=p._show) as show):
                self.review(begin, command=depth)
                assert self.position() == (25, 29, 1, 1) and self.stable() == before[0]
                assert seek.call_count == show.call_count == 1 and seek.call_args.args == (24,)
                wait(self.button.hasFocus, "offscreen focus after exact jump", 1500)
                assert "back" in self.button.text().casefold()
                self.capture(f"{name}-05-jump")
                self.detail(r_counts[active][25], focus_keys[active], f"{name}-06-detail")
                self.review(back)
                assert alt.call_count == 1 and scan.call_count == 2 and seek.call_count == 1
                assert show.call_count == 2 and show.call_args.args == (start[0] - 1, start[1])
            assert self.rapid.summary is None and self.state() == before and self.receipt() == receipt
            wait(self.button.hasFocus, "offscreen focus after exact return", 1500)
            QTest.qWait(75)
            assert C.QRect(v.mapTo(self.owner, C.QPoint()), v.size()) == view_bounds
            self.capture(f"{name}-09-return")

        def repeated(self, name, *, record=True, reverse=False):
            self.open(name, record=record)
            active, other = (1000, 500) if reverse else (500, 1000)
            self.stock((*B_STOCK[:3], active))
            self.panes(True)
            self.seek(23)
            before = self.state()
            assert self.position() == (23, 33, 1, 4)
            target, leg, total, changed_counts = (27, 4, 29, 7) if name == "B" else (26, 3, 28, 6)
            held = []

            def exact_link(num):
                if record and name == "B":
                    assert self.m.study.alignment.rows[self.p.index] == num
                    contains(self.p.info.scope.text(), f"Endpoint matches row {num}")

            def first(dialog):
                base = self.settled(dialog)
                dialog.other_pitch.setCurrentIndex(dialog.other_pitch.findData(other))
                click(dialog.compare_spacing)
                result = self.compared(dialog, base, other)
                held.append(result)
                assert (result.changed, result.counts_only, result.same, result.unassessed) == (
                    0, changed_counts, 21, 1)
                assert dialog.filter.currentData() == "all" and len(events(dialog)) == total
                assert selected(dialog) == 23
                for event, visit, expected_leg in ((23, 1, 4), (target, 2, leg)):
                    select(dialog, event)
                    row = values(dialog, event)
                    assert tuple(map(number, row[:6])) == (event, 33, visit, expected_leg, 0, 0), row
                    change = next(row for row in result.rows if row.current.index + 1 == event)
                    if name == "B":
                        expected = (12, 4) if event == 23 else (13, 3)
                        assert (change.current.empty, change.other[0]) == (expected[::-1] if reverse else expected)
                if name == "B" and record:
                    self.fit(dialog)
                    self.capture("B-visit-2", dialog)
                assert self.state() == before
                click(dialog.go)

            def seek_back(dialog):
                assert self.compared(dialog, self.settled(dialog, ordinary=False), other) is held[0]
                assert selected(dialog) == target
                select(dialog, 23)
                QTest.keyClick(dialog.table, Qt.Key_Return)

            def unknown(dialog):
                assert self.compared(dialog, self.settled(dialog, ordinary=False), other) is held[0]
                assert selected(dialog) == 23
                set_filter(dialog, "unassessed", (6,))
                row = values(dialog, 6)
                assert all(str(value) in DASHES for value in row[4:6]), row
                contains(labels(dialog), "unknown")
                self.fit(dialog)
                if record and name == "B":
                    self.capture("B-unknown", dialog)
                click(dialog.go)

            exact_link(43)
            with patch.object(local, "solve", wraps=local.solve) as solve:
                self.review(first)
                assert self.position() == (target, 33, 2, leg)
                exact_link(47)
                self.review(seek_back)
                assert self.state() == before
                exact_link(43)
                self.review(unknown)
                assert self.p.index == 5 and self.p.events[5].start_mm is None
                assert self.p.rapid_token is None and not self.p.compare_rapid.isEnabled()
                assert solve.call_count == 1

        def zeros_and_refusals(self):
            self.open("A")
            self.stock(OFF_PATH)
            self.seek(3)
            before = self.state()

            def zero(dialog):
                base = self.settled(dialog)
                dialog.other_pitch.setCurrentIndex(dialog.other_pitch.findData(500))
                click(dialog.compare_spacing)
                result = self.compared(dialog, base, 500)
                assert result.changed == result.counts_only == result.unassessed == 0 and result.same == 3
                assert dialog.filter.currentData() == "all" and events(dialog) == SQUARE_RAPIDS
                assert (result.other_setup.pitch, base.preview.removal.columns, base.preview.removal.rows) == (
                    500, 13, 13)
                assert all(row.other == (0, 0, 0, 0, 0) for row in result.rows)
                contains(labels(dialog), "13 × 13", "25 × 25", "0.94230769", "0.96153846", "0.49", "0.5",
                         "no centers")
                assert tuple(map(number, values(dialog, 3)[4:6])) == (0, 0)
                self.fit(dialog)
                self.capture("A-zero-centers", dialog)
                click(dialog.close_button)

            self.review(zero)
            assert self.state() == before and self.rapid.summary is None
            for name, setup, pitch, reason, calls in (
                    ("same-grid", STOCK_EDGE, 500, "same sample grid", 0),
                    ("grid-limit", STOCK_DISTANT, 500, "limit", 0),
                    ("scan-limit", BOUNDED_REFUSAL, 125, "limit", 1)):
                self.stock(setup)
                self.seek(3)
                before, receipt = self.state(), self.receipt()

                def denied(dialog):
                    base = self.settled(dialog)
                    select(dialog, 3)
                    ordinary = list_state(dialog)
                    dialog.other_pitch.setCurrentIndex(dialog.other_pitch.findData(pitch))
                    assert solve.call_count == 0
                    click(dialog.compare_spacing)
                    wait(lambda: not dialog.spacing_busy, "alternate refusal", 45000)
                    contains(labels(dialog), reason)
                    assert dialog.spacing_result is None and dialog.summary is self.rapid.summary is base
                    assert list_state(dialog) == ordinary and keys(dialog.filter) == FILTERS
                    assert events(dialog) == SQUARE_RAPIDS and dialog.go.isEnabled()
                    assert dialog.other_pitch.isEnabled() and dialog.compare_spacing.isEnabled()
                    assert self.state() == before and self.receipt() == receipt
                    self.fit(dialog)
                    self.capture(f"A-{name}", dialog)
                    click(dialog.go)

                with patch.object(local, "solve", wraps=local.solve) as solve:
                    self.review(denied)
                    assert solve.call_count == calls
                assert self.state() == before
                if name == "scan-limit":
                    def single(dialog):
                        wait(lambda: dialog.result_data is not None, "current single rapid after refusal")
                        assert dialog.result_data.count > 0
                        click(dialog.close_button)

                    self.modal(lambda: click(self.p.compare_rapid), RapidDialog, single)

        def unknown_interpolated(self, name, event, setup):
            self.open(name)
            self.stock((*setup[:3], 500), interpolate=True)
            self.seek(event)
            before = self.state()

            def check(dialog):
                base = self.settled(dialog)
                dialog.other_pitch.setCurrentIndex(dialog.other_pitch.findData(1000))
                click(dialog.compare_spacing)
                result = self.compared(dialog, base, 1000)
                assert result.other_setup.interpolate_xy
                assert result.changed == result.counts_only == result.same == 0 and result.unassessed == 1
                assert dialog.filter.currentData() == "all" and events(dialog) == (event,)
                contains(labels(dialog), "interpolated", "unknown", "1 rapid event")
                assert "1 rapid events" not in tidy(labels(dialog))
                assert all(str(value) in DASHES for value in values(dialog, event)[4:6])
                self.fit(dialog)
                self.capture(f"{name}-unknown-only", dialog)

            self.review(check)
            assert self.state() == before

        def coverage_changes(self):
            self.open("R")
            self.stock((*A_STOCK[:3], 500))
            self.seek(26)
            before = self.state()
            shifted = (31, 32, 60, 66, 220, 221, 249, 255)

            def compare(dialog):
                base = self.settled(dialog)
                assert base.outside == 22 and base.with_below == 0
                dialog.other_pitch.setCurrentIndex(dialog.other_pitch.findData(125))
                click(dialog.compare_spacing)
                result = self.compared(dialog, base, 125)
                assert (result.changed, result.counts_only, result.same, result.unassessed) == (11, 55, 14, 0)
                assert result.coverage_changed == len(shifted) and result.below_changed == 0
                assert sum(not any(row.other) for row in result.rows) == 14
                set_filter(dialog, "coverage_changed", shifted)
                contains(dialog.filter.currentText(), "no centers on one grid")
                select(dialog, 31)
                self.fit(dialog)
                self.capture("R-no-centers-changed", dialog)

            self.review(compare)
            assert self.state() == before and self.rapid.summary is None

        def excluded_scopes(self):
            def unavailable():
                assert not self.button.isVisible() and self.rapid.token is None
                assert not any(button is self.button for _, button, _ in self.owner.actions_here())

            for name, mode in (("J", None), ("H", "xy"), ("G18", None), ("G19", None)):
                self.open(name, mode=mode)
                assert not self.p.local_stock.isVisible()
                unavailable()
            self.open("F")
            self.display("stock")
            assert self.m.study.material == paths["F stock"].read_bytes() and self.p.local_preview is None
            unavailable()
            self.display("coverage")
            unavailable()
            self.open("B")
            self.stock((*B_STOCK[:3], 500))
            self.seek(23)
            for page in ("record", "original"):
                self.p.mode.setCurrentIndex(self.p.mode.findData(page))
                assert self.p.mode.currentData() == page
                unavailable()

        def cancel_in_phase(self, phase):
            self.open("A")
            self.stock(STRESS)
            self.seek(3)
            before, receipt = self.state(), self.receipt()
            module, method = (local, "solve") if phase == "solve" else (rapids, "summarize")
            original = getattr(module, method)
            entered, release, exited = Event(), Event(), Event()
            cancellation = []

            def held(*args, cancelled, **kwargs):
                pitch = args[3].pitch if phase == "solve" else args[1].setup.pitch
                if pitch != 125 or entered.is_set():
                    return original(*args, cancelled=cancelled, **kwargs)

                def poll():
                    if not entered.is_set():
                        entered.set()
                        if not release.wait(30):
                            raise RuntimeError("Offscreen gate did not release cancellation poll")
                        cancellation.append(cancelled())
                    return cancelled()

                try:
                    return original(*args, cancelled=poll, **kwargs)
                finally:
                    exited.set()

            def cancel(dialog):
                base = self.settled(dialog)
                select(dialog, 4)
                ordinary = list_state(dialog)
                dialog.other_pitch.setCurrentIndex(dialog.other_pitch.findData(125))
                click(dialog.compare_spacing)
                wait(entered.is_set, f"alternate {phase} cancellation poll")
                assert dialog.spacing_busy and dialog.spacing_result is None
                assert dialog.summary is base and events(dialog) == SQUARE_RAPIDS
                assert not dialog.filter.isEnabled() and not dialog.go.isEnabled() and not dialog.origin.isEnabled()
                assert not dialog.other_pitch.isEnabled() and dialog.close_button.isEnabled()
                assert not dialog.table.isEnabled() and dialog.table.isVisible()
                contains(dialog.compare_spacing.text(), "cancel comparison")
                assert self.state() == before and self.receipt() == receipt
                self.fit(dialog)
                self.capture(f"A-{phase}-busy", dialog)
                if phase == "solve":
                    QTest.keyClick(dialog.compare_spacing, Qt.Key_Escape)
                else:
                    click(dialog.compare_spacing)
                assert dialog.isVisible() and not dialog.spacing_busy
                assert list_state(dialog) == ordinary and dialog.spacing_result is None
                assert dialog.summary is self.rapid.summary is base and dialog.go.isEnabled()
                assert dialog.compare_spacing.isEnabled()
                assert self.state() == before and self.receipt() == receipt
                release.set()
                wait(exited.is_set, f"cancelled alternate {phase} stopped")
                assert cancellation == [True]
                click(dialog.compare_spacing)
                self.compared(dialog, base, 125)
                assert self.state() == before and self.receipt() == receipt
                click(dialog.close_button)

            try:
                with patch.object(module, method, held):
                    self.review(cancel)
            finally:
                release.set()
            assert self.state() == before and self.receipt() == receipt and self.rapid.summary is None

        def delivery(self, action):
            from qcam_core import mill_spacing

            self.open("R")
            self.stock((*R_STOCK[:3], 500))
            self.seek(26)
            before, receipt = self.state(), self.receipt()
            original = mill_spacing.compare
            ready, release, returned = Event(), Event(), Event()
            results, cancellation, old = [], [], {}

            def held(*args, cancelled, **kwargs):
                result = original(*args, cancelled=cancelled, **kwargs)
                results.append(result)
                if len(results) == 1:
                    ready.set()
                    if not release.wait(30):
                        raise RuntimeError("Offscreen gate did not release older spacing result")
                    cancellation.append(cancelled())
                    returned.set()
                return result

            def new_attempt(dialog, pitch):
                dialog.other_pitch.setCurrentIndex(dialog.other_pitch.findData(pitch))
                click(dialog.compare_spacing)

            def invalidated(dialog):
                base = self.settled(dialog)
                new_attempt(dialog, 1000)
                wait(ready.is_set, "computed older spacing reply")
                assert dialog.spacing_busy and dialog.spacing_result is None
                assert dialog.summary is base
                old["attempt"] = dialog._spacing_attempt
                if action == "retry":
                    QTest.keyClick(dialog.compare_spacing, Qt.Key_Escape)
                    assert not dialog.spacing_busy
                    new_attempt(dialog, 250)
                    assert dialog.spacing_busy and dialog.spacing_result is None
                    # Retry waits for the cancelled worker to relinquish its slot.
                    QTest.qWait(100)
                    assert len(results) == 1
                    dialog._spacing_received(old["attempt"], results[0], "")
                    assert dialog.spacing_result is None and dialog.spacing_busy
                    release.set()
                    result = self.compared(dialog, base, 250)
                    assert result is results[1] and result is not results[0]
                    assert cancellation == [True]
                    click(dialog.clear_spacing)
                    dialog._spacing_received(old["attempt"], results[0], "")
                    assert self.settled(dialog) is base
                    click(dialog.close_button)
                elif action == "seek":
                    self.seek(27)
                    self.seek(26)
                elif action == "display":
                    self.p.display.setCurrentIndex(self.p.display.findData("depth"))
                    self.p.display.setCurrentIndex(self.p.display.findData("stock"))
                elif action == "edit":
                    with patch.object(self.m.editor, "_pending", return_value=True):
                        self.m._sync_stock_controls()
                    self.m._sync_stock_controls()
                elif action == "park":
                    self.owner.park("review")
                else:
                    click(dialog.close_button)
                assert not dialog.isVisible()

            def replacement(dialog):
                base = self.settled(dialog)
                new_attempt(dialog, 250)
                assert dialog.spacing_busy and dialog.spacing_result is None
                QTest.qWait(100)
                assert len(results) == 1
                # Dispatch a real older comparison to the current dialog with
                # its original attempt identity, then release the worker too.
                dialog._spacing_received(old["attempt"], results[0], "")
                assert dialog.spacing_result is None and dialog.spacing_busy
                release.set()
                result = self.compared(dialog, base, 250)
                assert result is results[1] and result is not results[0]
                assert cancellation == [True]
                click(dialog.close_button)

            try:
                with patch.object(mill_spacing, "compare", held):
                    self.review(invalidated)
                    if action == "park":
                        assert not self.owner.isVisible()
                        self.owner.show()
                        self.owner.activateWindow()
                        wait(self.owner.isActiveWindow, "offscreen owner after park", 2000)
                    if action != "retry":
                        assert self.rapid.summary is None and self.state() == before
                        self.review(replacement)
                    assert returned.is_set()
            finally:
                release.set()
            assert self.state() == before and self.receipt() == receipt
            assert self.rapid.summary is None

        def save_jump(self):
            self.open("R")
            self.stock((*R_STOCK[:3], 500))
            self.seek(26)
            files = self.m.files
            assert files.drafts.protect()

            def jump(dialog):
                base = self.settled(dialog)
                dialog.other_pitch.setCurrentIndex(dialog.other_pitch.findData(1000))
                click(dialog.compare_spacing)
                self.compared(dialog, base, 1000)
                set_filter(dialog, "all", r_events)
                select(dialog, 256)
                scroll = dialog.table.verticalScrollBar().value()
                assert scroll > 0
                comparison.append((dialog.spacing_result, list_state(dialog)))
                click(dialog.go)

            def back_and_close(dialog):
                assert self.compared(dialog, self.settled(dialog, ordinary=False), 1000) is comparison[0][0]
                assert list_state(dialog) == comparison[0][1]
                click(dialog.close_button)

            comparison = []
            with patch.object(local, "solve", wraps=local.solve) as solve:
                self.review(jump)
                jumped = self.state()
                self.review(back_and_close)
                assert self.state() == jumped and solve.call_count == 1
            project, receipt = self.receipt()
            assert (project.page, project.event, project.line, project.display, project.material) == (
                "working", 255, 293, "path", None)
            files.drafts.update_now()
            data = files.drafts.entry.data
            assert data == mill_project.encode(project)
            review, audit = self.folder / "spacing-jump.millreview", self.folder / "spacing-receipt.json"
            assert files.save_path(audit, receipt, receipt=True) and files.verify_path(audit)
            assert files.save_path(review, files.disclosure().pin)
            assert mill_project.load(review) == project and sha256(audit.read_bytes()).hexdigest() == receipt
            forbidden = (b"back to rapids", b"compare spacing", b"spacing_result", b"other_pitch",
                         b"rapid list", b"temporary stock", self.p.local_preview.key.encode())
            for payload in (review.read_bytes(), audit.read_bytes(), data):
                assert not any(term in payload.lower() for term in forbidden)

            owner = self.new_owner()
            try:
                m = owner.mill
                assert m.files.open_path(review)
                self.ready(m)
                reopened = m.player
                assert m.files.capture() == project
                assert (reopened.index, reopened.line) == (255, 293)
                assert reopened.display.currentData() == "path" and reopened.local_preview is None
                assert reopened.rapids.summary is reopened.rapids.dialog is reopened.rapids.token is None
                assert reopened.view.pin is None and not reopened.rapids.button.isVisible()
                assert not any(button is reopened.rapids.button for _, button, _ in owner.actions_here())
                self.capture("R-reopened-path", owner)
            finally:
                owner.hide()
                owner.deleteLater()
                self.owner.activateWindow()
                wait(self.owner.isActiveWindow, "offscreen original review focused", 2000)
            assert self.stable() == jumped[0] and self.position() == jumped[1]

        def destroyed_owner(self):
            from qcam_core import mill_spacing

            self.open("R")
            self.stock((*R_STOCK[:3], 500))
            self.seek(26)
            original = mill_spacing.compare
            ready, release, returned = Event(), Event(), Event()
            cancellation = []

            def held(*args, cancelled, **kwargs):
                result = original(*args, cancelled=cancelled, **kwargs)
                ready.set()
                if not release.wait(30):
                    raise RuntimeError("Offscreen gate did not release destroyed owner's result")
                cancellation.append(cancelled())
                returned.set()
                return result

            def destroy(dialog):
                self.settled(dialog)
                dialog.other_pitch.setCurrentIndex(dialog.other_pitch.findData(1000))
                click(dialog.compare_spacing)
                wait(ready.is_set, "older result before owner destruction")
                assert dialog.spacing_busy and dialog.spacing_result is None
                self.owner.deleteLater()
                C.QCoreApplication.sendPostedEvents(self.owner, C.QEvent.Type.DeferredDelete)
                assert not isValid(self.owner) and not isValid(dialog)
                release.set()
                wait(returned.is_set, "result worker returned after owner destruction")

            try:
                with patch.object(mill_spacing, "compare", held):
                    self.modal(lambda: click(self.button), RapidListDialog, destroy)
            finally:
                release.set()
            assert cancellation == [True] and self.rapid.dialog is None

        def run(self):
            self.rotate()
            self.rotate(depth=True)
            self.rotate(reverse=True)
            self.repeated("B")
            self.repeated("B", record=False, reverse=True)
            self.repeated("B99")
            self.zeros_and_refusals()
            self.unknown_interpolated("C", 3, R_STOCK)
            self.unknown_interpolated("H", 2, H_STOCK)
            self.coverage_changes()
            self.excluded_scopes()
            for phase in ("solve", "scan"):
                self.cancel_in_phase(phase)
            for action in ("retry", "close", "seek", "display", "edit", "park"):
                self.delivery(action)
            self.save_jump()
            self.destroyed_owner()

    try:
        r_events = tuple(r_counts[500])
        for width, height in ((1024, 680), (1440, 900)):
            case = Case(width, height)
            try:
                case.run()
            finally:
                case.dispose()
            print(f"PASS offscreen rapid spacing {width}", flush=True)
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
    public = args.public_mill.resolve(strict=True)
    candidates = args.arc_candidates.resolve(strict=True)
    assert public.is_dir() and candidates.is_dir()
    programs = pinned(public, candidates)
    assert len(programs) == 15
    r_counts, focus = {}, {}
    for pitch in (500, 1000):
        _, masks = rotate_oracle(programs["R"], pitch, range(1, 285))
        r_counts[pitch] = {event: tuple(mask.count(kind) for kind in range(1, 6))
                           for event, (mask, _) in masks.items()}
        mask = masks[25][0]
        focus[pitch] = next((key for key, mark in enumerate(mask) if mark == 4), None)
        if focus[pitch] is None:
            focus[pitch] = next(key for key, mark in enumerate(mask) if mark)
        assert len(masks) == 80 and sum(row[3] > 0 for row in r_counts[pitch].values()) == 7
    for event, expected in R_COUNTS.items():
        assert (r_counts[500][event], r_counts[1000][event]) == expected
    assert tuple(event for event, counts in r_counts[500].items()
                 if tuple(map(bool, counts)) != tuple(map(bool, r_counts[1000][event]))) == CHANGED
    assert tuple(event for event, counts in r_counts[500].items()
                 if bool(counts[3]) != bool(r_counts[1000][event][3])) == BELOW_CHANGED

    runpy.run_path(str(ROOT / "launch.py"))["verify"]()
    sys.path.insert(0, str(ROOT))
    views = args.views.resolve() if args.views else None
    if views:
        assert not any(views.is_relative_to(root) for root in (ROOT, public, candidates))
        views.mkdir(mode=0o700)
    try:
        with TemporaryDirectory(prefix="qcam-rapid-spacing-") as directory:
            native(public, candidates, views, Path(directory).resolve(), r_counts, focus)
    finally:
        assert pinned(public, candidates) == programs


if __name__ == "__main__":
    main()

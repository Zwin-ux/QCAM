"""Review rapid events in a temporary Working preview."""
from bisect import bisect_left
from dataclasses import dataclass, field
from operator import attrgetter
from queue import Empty, SimpleQueue
from threading import Event, Thread

from shiboken6 import isValid

from qcam_core import mill_rapids
from qcam_core.mill_local_stock import _PITCHES
from qcam_core.mill_spacing import Comparison
from qcam_core.mill_study import MODES

from .design import MATERIAL, MILL_LABEL_BREAK
from .mill_controls import ContextLabel, stock_dimension
from . import mill_spacing as spacing
from .qt_compat import Qt, QtCore as C, QtWidgets as W, Signal
from .setup_widgets import WorkspaceDialog, action, box, label, rule

_TIP = "Review assumed straight rapids at prior temporary stock sample heights."
_ACCESSIBLE_NAME = "Review rapids in temporary stock"
_FILTERS = (("All", "all"), ("Face below", "below"), ("Edge unresolved", "edge"),
            ("Unassessed", "unassessed"))
_EVENT_INDEX = attrgetter("index")
_CHANGE_INDEX = attrgetter("current.index")
_COMPARE_SPACING_NAME = "Compare rapid events at two sample spacings"


@dataclass(frozen=True, slots=True)
class _ListState:
    filter: str
    index: int
    scroll: int


@dataclass(slots=True, eq=False)
class _Visit:
    origin: tuple[int, int]
    summary: mill_rapids.Summary | None = None
    list_state: _ListState | None = None
    spacing_result: Comparison | None = None
    spacing_state: _ListState | None = None
    jumped: bool = False


@dataclass(frozen=True, slots=True, eq=False)
class _Request:
    scope: object
    visit: _Visit
    position: tuple[int, int]


@dataclass(frozen=True, slots=True, eq=False)
class _SpacingAttempt:
    summary: mill_rapids.Summary = field(repr=False)
    pitch: int
    source: bytes = field(repr=False)
    working: bytes = field(repr=False)
    state: _ListState
    cancel: Event = field(default_factory=Event, repr=False)
    outbox: SimpleQueue = field(default_factory=SimpleQueue, repr=False)


def _scan(study, preview, source, working, cancel, outbox):
    """Run against immutable inputs and return through a Python-only mailbox."""
    result, issue = None, ""
    try:
        result = mill_rapids.summarize(study, preview, source=source, working=working,
                                      cancelled=cancel.is_set)
    except ValueError as exc:
        issue = str(exc)
    except Exception:
        issue = "The temporary sample heights could not be reviewed."
    if not cancel.is_set():
        outbox.put((result, issue))


def _number(value):
    return "—" if value is None else f"{value:,}"


def _position_text(position):
    index, line = position
    event = f"E{index + 1:,}" if index >= 0 else "Before first event"
    return f"{event} · L{line:,}"


def _status(row):
    if row.status == "unknown":
        return "Start unknown"
    if row.status == "stationary":
        return "No movement"
    return "Assessed" if row.count else "No sample centers"


class RapidRows(C.QAbstractTableModel):
    _ORDINARY = ("Event", "Line", "Visit", "Leg", "Centers", "Face below", "Edge unresolved", "Status")
    _COMPARED = ("Event", "Line", "Visit", "Leg", "Current below", "Other below", "Status")

    def __init__(self, parent):
        super().__init__(parent)
        self.rows = ()
        self.compared = False

    @property
    def headings(self):
        return self._COMPARED if self.compared else self._ORDINARY

    def set_rows(self, rows, *, compared):
        self.beginResetModel()
        self.rows = rows
        self.compared = compared
        self.endResetModel()

    def rowCount(self, parent=C.QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=C.QModelIndex()):
        return 0 if parent.isValid() else len(self.headings)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation != Qt.Horizontal or not 0 <= section < len(self.headings):
            return None
        if self.compared and section in (4, 5) and role in (Qt.ToolTipRole, Qt.AccessibleTextRole):
            return f"{self.headings[section].split()[0]} Face below"
        if role == Qt.DisplayRole:
            return self.headings[section]
        return None

    def entry_for(self, index):
        if index.isValid() and index.model() is self and 0 <= index.row() < len(self.rows):
            return self.rows[index.row()]
        return None

    def row_for(self, index):
        entry = self.entry_for(index)
        return entry.current if entry is not None and self.compared else entry

    def index_for(self, event):
        key = _CHANGE_INDEX if self.compared else _EVENT_INDEX
        position = bisect_left(self.rows, event, key=key)
        if position < len(self.rows) and key(self.rows[position]) == event:
            return self.index(position, 0)
        return C.QModelIndex()

    def data(self, index, role=Qt.DisplayRole):
        row = self.row_for(index)
        if row is None:
            return None
        column = index.column()
        if role == Qt.UserRole and column == 0:
            return row.index
        status_column = len(self.headings) - 1
        if role == Qt.TextAlignmentRole and column < status_column:
            return int(Qt.AlignRight | Qt.AlignVCenter)
        if role in (Qt.DisplayRole, Qt.AccessibleTextRole):
            values = (row.index + 1, row.line, row.occurrence, row.leg)
            status = _status(row)
            if self.compared:
                change = self.entry_for(index)
                values += (row.below, change.other[3] if change.other is not None else None)
                status = spacing.STATUSES.get(change.status, status)
                if change.status == "same" and not row.count:
                    status = "No centers"
            else:
                values += (row.count, row.below, row.edge)
            if column == status_column:
                return status
            value = values[column]
            if role == Qt.AccessibleTextRole:
                heading = self.headerData(column, Qt.Horizontal, role) or self.headings[column]
                return f"{heading} {_number(value) if value is not None else 'unassessed'}"
            return _number(value)
        return None


class RapidTable(W.QTableView):
    go = Signal(C.QModelIndex)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Home, Qt.Key_End) and not event.modifiers():
            event.accept()
            total = self.model().rowCount()
            if total:
                row = 0 if event.key() == Qt.Key_Home else total - 1
                self.setCurrentIndex(self.model().index(row, 0))
            return
        if event.key() in (Qt.Key_Return, Qt.Key_Enter) and event.modifiers() in (Qt.NoModifier, Qt.KeypadModifier):
            event.accept()
            if not event.isAutoRepeat():
                self.go.emit(self.currentIndex())
            return
        super().keyPressEvent(event)


class RapidListDialog(WorkspaceDialog):
    _finished = Signal(object, str)
    _spacing_finished = Signal(object, object, str)

    def __init__(self, owner, controller, request, document, inputs):
        super().__init__(owner)
        from .mill_player import combo

        self.controller, self.request = controller, request
        self._inputs = inputs
        self._cancel = Event()
        self._outbox = SimpleQueue()
        self._started = False
        self._spacing_attempt = None
        self._spacing_started = False
        self._spacing_destroy = None
        self.intent = None
        self.summary = None
        self.destroyed.connect(lambda *_, cancel=self._cancel: cancel.set())
        self.setWindowTitle("Review rapids")
        self.setObjectName("rapidList")
        self.setWindowModality(Qt.WindowModal)
        self.setStyleSheet(MATERIAL.style("""
            QDialog#rapidList QLabel#result {color:$result}
            QDialog#rapidList QPushButton#main {background:$primary}
            QDialog#rapidList QPushButton#main:hover {background:#00584b}
            QDialog#rapidList QPushButton#main:disabled {background:#ccd9d9;color:#41535a}
            QDialog#rapidList QPushButton:focus, QDialog#rapidList QComboBox:focus,
            QDialog#rapidList QTableView:focus {border:1px solid $focus}
            QDialog#rapidList QTableView {outline:0;selection-background-color:$checked;
                                         selection-color:$ink}
            QDialog#rapidList QTableView:disabled {color:$muted}
        """))
        self._fit_owner(owner.size())
        owner.installEventFilter(self)

        col = box(self, margins=(17, 12, 17, 12), spacing=6)
        head = box(horizontal=True, spacing=11)
        head.addWidget(label("Review rapids", "big"))
        study, preview, _, _ = inputs
        stock, grid = preview.setup, preview.removal
        basis = "Temporary · Interpolated XY" if stock.interpolate_xy else "Temporary · Entered stock"
        head.addWidget(label(basis, "result"))
        head.addStretch()
        col.addLayout(head)

        review = study.working.review
        context = box(horizontal=True)
        source_sha = study.original.review.sha256
        source_name = f"{document}  ·  {source_sha[:10]}" if document else f"Source {source_sha[:10]}"
        name = ContextLabel(source_name, "muted", Qt.ElideMiddle)
        name.setAccessibleName(f"{document or 'Source'} · {source_sha}")
        name.setToolTip(name.accessibleName())
        context.addWidget(name, 1)
        revision = label(f"Working rev {review.revision}  ·  {review.sha256[:10]}  ·  {MODES[study.mode][0]}",
                         "muted")
        revision.setToolTip(f"Working revision {review.revision} · {review.sha256} · {MODES[study.mode][0]}")
        context.addWidget(revision)
        col.addLayout(context)
        start = _position_text(request.visit.origin)
        current_grid = spacing.grid_text("Current", stock, grid.columns, grid.rows, grid.pitch_x, grid.pitch_y)
        col.addWidget(label(f"Start {start}  ·  {current_grid}  ·  "
                            f"Flat Ø{stock_dimension(stock.diameter)} mm", "muted", True))
        bounds = " to ".join("(" + ", ".join(map(stock_dimension, corner)) + ")"
                             for corner in (stock.lo, stock.hi))
        col.addWidget(label(f"Entered XYZ bounds {bounds} mm", "muted", True))
        col.addWidget(label("Straight segments · prior sample heights only. Actual travel unknown. Stock unchanged.",
                            "", True))
        col.addWidget(label("Material between sample centers, contact and clearance remain unassessed.",
                            "muted", True))
        self.spacing_context = label("", "muted", True)
        self.spacing_context.hide()
        col.addWidget(self.spacing_context)
        col.addWidget(rule())

        self.totals = label("", "heading", True)
        self.totals.hide()
        col.addWidget(self.totals)
        controls = box(horizontal=True)
        other_title = label("Other max")
        options = [("Choose…", None)]
        options.extend((f"{pitch / 1000:g} mm", pitch) for pitch in _PITCHES if pitch != stock.pitch)
        self.other_pitch = combo("Other maximum sample spacing in mm", options)
        self.other_pitch.setSizeAdjustPolicy(W.QComboBox.AdjustToContents)
        self.other_pitch.setEnabled(False)
        other_title.setBuddy(self.other_pitch)
        controls.addWidget(other_title)
        controls.addWidget(self.other_pitch)
        self.compare_spacing = action("Compare spacing", self._compare_or_cancel, "line")
        self.compare_spacing.setAccessibleName(_COMPARE_SPACING_NAME)
        self.compare_spacing.setEnabled(False)
        controls.addWidget(self.compare_spacing)
        self.clear_spacing = action("Current only", self._clear_spacing, "line")
        self.clear_spacing.hide()
        controls.addWidget(self.clear_spacing)
        controls.addSpacing(6)
        title = label("Show")
        self.filter = combo("Filter rapid events", _FILTERS)
        self.filter.setSizeAdjustPolicy(W.QComboBox.AdjustToContents)
        title.setBuddy(self.filter)
        self.filter.setEnabled(False)
        controls.addWidget(title)
        controls.addWidget(self.filter)
        self.notice = label("Reviewing sampled heights…", "muted", True)
        controls.addWidget(self.notice, 1)
        col.addLayout(controls)
        self.spacing_note = label("", "muted", True)
        self.spacing_note.hide()
        col.addWidget(self.spacing_note)

        self.table = RapidTable()
        self.table.setAccessibleName("Rapid events in program order")
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(W.QAbstractItemView.SelectRows)
        self.table.setSelectionMode(W.QAbstractItemView.SingleSelection)
        # Focus walks between controls, while arrows browse complete events.
        self.table.setTabKeyNavigation(False)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.table.setMinimumHeight(130)
        self.table.setEnabled(False)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(28)
        self.model = RapidRows(self.table)
        self.table.setModel(self.model)
        self._size_columns()
        col.addWidget(self.table, 1)

        self.spacing_counts = W.QWidget()
        readings = W.QGridLayout(self.spacing_counts)
        readings.setContentsMargins(0, 0, 0, 0)
        readings.setHorizontalSpacing(6)
        readings.setVerticalSpacing(0)
        readings.setColumnStretch(6, 1)
        readings.addWidget(label("Centers", "muted"), 0, 0)
        for column, (title, _) in enumerate(spacing.CATEGORIES, 1):
            heading = label(title, "muted")
            heading.setAlignment(Qt.AlignCenter)
            readings.addWidget(heading, 0, column)
        self.spacing_readings = tuple(self._count_line(readings, i, side)
                                      for i, side in enumerate(("Current", "Other"), 1))
        self.spacing_counts.hide()
        col.addWidget(self.spacing_counts)
        initial = "  ·  ".join(f"{title}  —" for title, _ in spacing.CATEGORIES)
        self.reading = label(initial, "", True)
        col.addWidget(self.reading)
        col.addWidget(rule())
        footer = box(horizontal=True, spacing=10)
        self.origin = action("Return to start", self._return, "line",
                             f"Return to start at {start}")
        self.origin.setEnabled(request.visit.jumped)
        self.origin.setAccessibleDescription(start)
        footer.addWidget(self.origin)
        footer.addWidget(label(start, "muted"), 1)
        self.close_button = action("Close" if request.visit.summary else "Cancel", self.reject, "line")
        self.close_button.setMinimumWidth(75)
        footer.addWidget(self.close_button)
        self.go = action("Go to event", lambda: self._choose(self.table.currentIndex()), "main")
        self.go.setEnabled(False)
        footer.addWidget(self.go)
        col.addLayout(footer)
        self.setTabOrder(self.other_pitch, self.compare_spacing)
        self.setTabOrder(self.compare_spacing, self.clear_spacing)
        self.setTabOrder(self.clear_spacing, self.filter)
        self.setTabOrder(self.filter, self.table)
        self.setTabOrder(self.table, self.origin)
        self.setTabOrder(self.origin, self.close_button)
        self.setTabOrder(self.close_button, self.go)
        self.close_button.setFocus()

        self.filter.currentIndexChanged.connect(self._filter)
        self.other_pitch.currentIndexChanged.connect(self._pitch_changed)
        self.table.selectionModel().currentChanged.connect(self._selected)
        self.table.go.connect(self._choose)
        self.table.doubleClicked.connect(self._choose)
        self._finished.connect(self._received, Qt.QueuedConnection)
        self._pump = C.QTimer(self)
        self._pump.setInterval(12)
        self._pump.timeout.connect(self._poll)
        self._spacing_finished.connect(self._spacing_received, Qt.QueuedConnection)
        self._spacing_pump = C.QTimer(self)
        self._spacing_pump.setInterval(12)
        self._spacing_pump.timeout.connect(self._poll_spacing)

    @property
    def spacing_busy(self):
        return self._spacing_attempt is not None

    @property
    def spacing_result(self):
        return self.request.visit.spacing_result

    def _count_line(self, layout, line, side):
        layout.addWidget(label(side), line, 0)
        fields = tuple(label("", "muted") for _ in spacing.CATEGORIES)
        for i, field in enumerate(fields, 1):
            field.setAlignment(Qt.AlignCenter)
            layout.addWidget(field, line, i)
        return fields

    def _size_columns(self):
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(W.QHeaderView.Fixed)
        header.setSectionResizeMode(len(self.model.headings) - 1, W.QHeaderView.Stretch)
        widths = []
        for i, heading in enumerate(self.model.headings[:-1]):
            digits = "1,600,000" if i >= 4 else "100,000"
            width = max(header.fontMetrics().horizontalAdvance(heading) + 26,
                        self.table.fontMetrics().horizontalAdvance(digits) + 24)
            self.table.setColumnWidth(i, width)
            widths.append(width)
        # Reserve room for the status, frame, and scroll bar at a direct resize.
        status_width = max(156, self.table.fontMetrics().horizontalAdvance("Changed categories") + 24)
        self.table.setMinimumWidth(sum(widths) + status_width + self.table.verticalScrollBar().sizeHint().width())

    def _fit_owner(self, size):
        self.resize(min(1090 if size.width() >= 1280 else 865, size.width() - 40),
                    min(680 if size.height() >= 820 else 565, size.height() - 48))

    def eventFilter(self, watched, event):
        if event.type() == C.QEvent.Resize and watched is self.parentWidget():
            self._fit_owner(event.size())
        return super().eventFilter(watched, event)

    def showEvent(self, event):
        super().showEvent(event)
        self._pump.start()

    def _poll(self):
        if not self._started:
            if not self.controller.current(self):
                self.invalidate()
                return
            if self.request.visit.summary is not None:
                self._pump.stop()
                self._ready(self.request.visit.summary)
                return
            if self.controller.start_worker(self._inputs, self._cancel, self._outbox):
                self._started = True
                self._inputs = None
            return
        try:
            result, issue = self._outbox.get_nowait()
        except Empty:
            return
        self._pump.stop()
        self._finished.emit(result, issue)

    def _received(self, result, issue):
        if self._cancel.is_set():
            return
        if not self.controller.current(self):
            self.invalidate()
            return
        self.close_button.setText("Close")
        self.close_button.setAccessibleName("Close")
        if (not isinstance(result, mill_rapids.Summary)
                or result.study is not self.controller.player.study
                or result.preview is not self.controller.player.local_preview):
            reason = issue or "The rapid list is unavailable."
            self.notice.setText(f"{reason} Pause on a known rapid to use Compare rapid.")
            self.notice.setAccessibleName(self.notice.text())
            return
        self.request.visit.summary = result
        self._ready(result)

    def _ready(self, summary):
        self.summary = summary
        if self.spacing_result is not None:
            self._show_spacing(self.spacing_result, self.request.visit.spacing_state)
            return
        self._show_ordinary(self.request.visit.list_state, self.request.position[0])

    def _show_ordinary(self, state, prefer):
        summary = self.summary
        total = len(summary.rows)
        below, edge = summary.with_below, summary.with_edge
        unknown, stationary = summary.unknown, summary.stationary
        text = (f"{total:,} rapid {'event' if total == 1 else 'events'}  ·  "
                f"{summary.assessed:,} assessed  ·  {unknown:,} start unknown  ·  "
                f"{stationary:,} stationary\n"
                f"{below:,} with Face below  ·  {edge:,} with an unresolved edge  ·  "
                f"{summary.outside:,} with no centers")
        self.totals.setText(text)
        self.totals.show()
        self.spacing_context.hide()
        self.spacing_counts.hide()
        self._update_spacing_controls()
        self._load_filters(_FILTERS, (total, below, edge, unknown + stationary), "all", state, prefer)

    def _show_spacing(self, result, state, prefer=None):
        changed = result.changed
        self.totals.setText(spacing.totals(result))
        self.totals.show()
        self.spacing_context.setText(
            f"{spacing.other_grid_text(result.other_setup)}\n"
            "Compare events only. Sample centers are not paired. Go to event uses current stock.")
        self.spacing_context.show()
        self.spacing_counts.show()
        with C.QSignalBlocker(self.other_pitch):
            self.other_pitch.setCurrentIndex(self.other_pitch.findData(result.other_setup.pitch))
        self._update_spacing_controls()
        counts = (len(result.rows), changed, result.below_changed, result.edge_changed,
                  result.coverage_changed, result.counts_only, result.unassessed)
        self._load_filters(spacing.FILTERS, counts, "changed" if changed else "all", state, prefer)

    def _load_filters(self, filters, counts, default, state, prefer):
        with C.QSignalBlocker(self.filter):
            self.filter.clear()
            for (title, code), count in zip(filters, counts, strict=True):
                self.filter.addItem(f"{title} ({count:,})", code)
            self.filter.setCurrentIndex(self.filter.findData(default if state is None else state.filter))
        self.filter.setEnabled(True)
        self.table.setEnabled(True)
        self._filter(prefer=state.index if state is not None else prefer)
        self.layout().activate()
        self.table.doItemsLayout()
        if state is not None:
            self.table.verticalScrollBar().setValue(state.scroll)
        self.restore_after_popup(self.other_pitch, self.filter)
        self.table.setFocus(Qt.OtherFocusReason)

    def _filter(self, _index=-1, *, prefer=None):
        if self.summary is None or self.spacing_busy:
            return
        current = self.model.row_for(self.table.currentIndex())
        preferred = current.index if prefer is None and current is not None else prefer
        code = self.filter.currentData()
        rows = self.summary.rows
        compared = self.spacing_result is not None
        if compared:
            rows = spacing.filtered(self.spacing_result.rows, code)
        elif code in ("below", "edge"):
            rows = tuple(row for row in rows if getattr(row, code))
        elif code == "unassessed":
            rows = tuple(row for row in rows if row.status != "assessed")
        resized = self.model.compared != compared
        self.model.set_rows(rows, compared=compared)
        if resized:
            self._size_columns()
        self.notice.setText("" if rows else ("No events match this filter." if self.summary.rows
                                             else "No rapids in the Working path."))
        if rows:
            wanted = self.model.index_for(-1 if preferred is None else preferred)
            self.table.setCurrentIndex(wanted if wanted.isValid() else self.model.index(0, 0))
            self.table.scrollTo(self.table.currentIndex())
        self._selected(self.table.currentIndex())

    def _selected(self, index, _previous=None):
        row = self.model.row_for(index)
        self.go.setEnabled(row is not None and not self.spacing_busy)
        if self.model.compared:
            values = self._show_comparison_reading(self.model.entry_for(index))
        else:
            values = "  ·  ".join(f"{title}  {_number(getattr(row, kind, None))}"
                                  for title, kind in spacing.CATEGORIES)
        self.reading.setText(values)
        self.reading.setAccessibleName(values)

    def _show_comparison_reading(self, change):
        current = change.current if change is not None else None
        left = tuple(getattr(current, kind, None) for _, kind in spacing.CATEGORIES)
        right = change.other if change is not None and change.other is not None else (None,) * len(left)
        for side, fields, counts in zip(("Current", "Other"), self.spacing_readings, (left, right)):
            for (title, _), field, count in zip(spacing.CATEGORIES, fields, counts):
                field.setText(_number(count))
                field.setAccessibleName(f"{side} {title} · {_number(count)} sampled centers" if count is not None
                                        else f"{side} {title} · unassessed")
        if change is None:
            return "Select an event to inspect its sampled centers."
        if change.status == "unassessed":
            return f"Unassessed · {_status(current)}"
        current_categories = spacing.category_names(change.only_current)
        other_categories = spacing.category_names(change.only_other)
        details = [f"Only on Current · {current_categories}", f"Only on Other · {other_categories}"]
        if not current.count:
            details.append("Current has no centers")
        if not any(right):
            details.append("Other has no centers")
        if change.status == "counts_only":
            details.append("Same categories, different counts")
        return "  ·  ".join(details)

    def _set_spacing_note(self, message):
        self.spacing_note.setText(message)
        self.spacing_note.setAccessibleName(message)
        self.spacing_note.setVisible(bool(message))

    def _update_spacing_controls(self):
        completed = self.summary is not None
        compared = self.spacing_result is not None
        self.other_pitch.setEnabled(completed and not compared and not self.spacing_busy)
        self.compare_spacing.setVisible(not compared)
        self.compare_spacing.setEnabled(self.spacing_busy or (
            completed and not compared and self.other_pitch.currentData() is not None))
        self.compare_spacing.setText("Cancel comparison" if self.spacing_busy else "Compare spacing")
        self.compare_spacing.setAccessibleName("Cancel comparison" if self.spacing_busy else _COMPARE_SPACING_NAME)
        self.clear_spacing.setVisible(compared)

    def _pitch_changed(self, _index):
        if not self.spacing_busy:
            self._set_spacing_note("")
        self._update_spacing_controls()

    def _live_summary(self):
        if self._cancel.is_set() or not self.isVisible() or not self.controller.current(self):
            return False
        player = self.controller.player
        return (self.summary is not None and self.summary is self.request.visit.summary
                and self.summary.study is player.study and self.summary.preview is player.local_preview)

    def _compare_or_cancel(self):
        if self.spacing_busy:
            self._cancel_spacing()
            return
        pitch = self.other_pitch.currentData()
        if self.spacing_result is not None or type(pitch) is not int or pitch not in _PITCHES:
            return
        if not self._live_summary():
            self.invalidate()
            return
        session = self.controller.player.session
        try:
            attempt = _SpacingAttempt(self.summary, pitch, session.original.data, session.working.data,
                                      self._list_state(self.table.currentIndex()))
            connection = self.destroyed.connect(lambda *_, cancel=attempt.cancel: cancel.set())
        except (MemoryError, RuntimeError):
            self._set_spacing_note("The spacing worker could not start. Try comparing again.")
            return
        self._spacing_attempt = attempt
        self._spacing_destroy = connection
        self._set_spacing_note("Comparing temporary sample spacings…")
        self._update_spacing_controls()
        self.filter.setEnabled(False)
        self.table.setEnabled(False)
        self.origin.setEnabled(False)
        self.go.setEnabled(False)
        self._spacing_pump.start()

    def _poll_spacing(self):
        attempt = self._spacing_attempt
        if attempt is None:
            return
        if not self._spacing_started:
            if not self._live_summary():
                self.invalidate()
                return
            if not self._spacing_inputs_match(attempt):
                self._cancel_spacing()
                return
            self._spacing_started = self.controller.start_spacing_worker(attempt)
            return
        try:
            result, issue = attempt.outbox.get_nowait()
        except Empty:
            return
        self._spacing_pump.stop()
        self._spacing_finished.emit(attempt, result, issue)

    def _spacing_received(self, attempt, result, issue):
        if attempt is None or attempt is not self._spacing_attempt or attempt.cancel.is_set():
            return
        if not self._live_summary():
            self.invalidate()
            return
        if not self._spacing_inputs_match(attempt):
            self._cancel_spacing()
            return
        self._stop_spacing()
        if (type(result) is not Comparison or result.current is not self.summary
                or result.other_setup.pitch != attempt.pitch):
            self._restore_after_spacing(attempt.state, issue or "The spacing comparison is unavailable.")
            return
        visit = self.request.visit
        visit.list_state = attempt.state
        visit.spacing_result = result
        visit.spacing_state = None
        self.origin.setEnabled(visit.jumped)
        self._set_spacing_note("")
        self._show_spacing(result, None, attempt.state.index)

    def _spacing_inputs_match(self, attempt):
        session = self.controller.player.session
        state = self._list_state(self.table.currentIndex())
        return (attempt.summary is self.summary and attempt.source is session.original.data
                and attempt.working is session.working.data and attempt.pitch == self.other_pitch.currentData()
                and (state.filter, state.index) == (attempt.state.filter, attempt.state.index))

    def _stop_spacing(self):
        attempt, self._spacing_attempt = self._spacing_attempt, None
        if attempt is None:
            return
        attempt.cancel.set()
        self._spacing_pump.stop()
        self._spacing_started = False
        C.QObject.disconnect(self._spacing_destroy)
        self._spacing_destroy = None

    def _restore_after_spacing(self, state, message):
        self._set_spacing_note(message)
        self._update_spacing_controls()
        self.table.setEnabled(True)
        self.filter.setEnabled(True)
        self.origin.setEnabled(self.request.visit.jumped)
        current = self._list_state(self.table.currentIndex())
        if (current.filter, current.index) != (state.filter, state.index):
            with C.QSignalBlocker(self.filter):
                self.filter.setCurrentIndex(self.filter.findData(state.filter))
            self._filter(prefer=state.index)
        else:
            self._selected(self.table.currentIndex())
        self.layout().activate()
        self.table.doItemsLayout()
        self.table.verticalScrollBar().setValue(state.scroll)
        if self.isActiveWindow():
            self.compare_spacing.setFocus(Qt.OtherFocusReason)

    def _cancel_spacing(self):
        attempt = self._spacing_attempt
        if attempt is None:
            return
        self._stop_spacing()
        self._restore_after_spacing(attempt.state, "Spacing comparison cancelled.")

    def _clear_spacing(self):
        if self.spacing_result is None:
            return
        if not self._live_summary():
            self.invalidate()
            return
        visit = self.request.visit
        visit.spacing_result = visit.spacing_state = None
        with C.QSignalBlocker(self.other_pitch):
            self.other_pitch.setCurrentIndex(0)
        self._show_ordinary(visit.list_state, self.request.position[0])

    def keyPressEvent(self, event):
        if (event.key() == Qt.Key_Escape and not event.modifiers() and self.spacing_busy
                and W.QApplication.activePopupWidget() is None):
            event.accept()
            self._cancel_spacing()
            return
        super().keyPressEvent(event)

    def _choose(self, index):
        if self.spacing_busy:
            return
        row = self.model.row_for(index)
        if row is None:
            return
        if not self.controller.current(self) or not self.controller.current_row(row):
            self.invalidate()
            return
        self._save_list_state(index)
        self.intent = row
        self.accept()

    def _return(self):
        if self.spacing_busy:
            return
        if not self.controller.current(self) or not self.request.visit.jumped:
            self.invalidate()
            return
        self.intent = self.request.visit.origin
        self.accept()

    def _remember(self):
        if not self.request.visit.jumped or self.summary is None or self.intent is not None:
            return
        self._save_list_state(self.table.currentIndex())

    def _list_state(self, index):
        row = self.model.row_for(index)
        return _ListState(self.filter.currentData(), -1 if row is None else row.index,
                          self.table.verticalScrollBar().value())

    def _save_list_state(self, index):
        state = self._spacing_attempt.state if self.spacing_busy else self._list_state(index)
        if self.spacing_result is None:
            self.request.visit.list_state = state
        else:
            self.request.visit.spacing_state = state

    def discard(self):
        self._cancel.set()
        self._pump.stop()
        self._stop_spacing()
        self._inputs = None

    def invalidate(self):
        if self._cancel.is_set():
            return
        self.intent = None
        self.discard()
        W.QDialog.done(self, W.QDialog.Rejected)

    def done(self, result):
        self._remember()
        self.discard()
        super().done(result)


class RapidReview:
    """Own the transient list and exact back route for one live player."""

    def __init__(self, player):
        self.player = player
        self.button = action("Review rapids…", self.open, "line", _TIP)
        self.button.setAccessibleName(_ACCESSIBLE_NAME)
        self.button.setEnabled(False)
        self.button.hide()
        self.token = self.dialog = self.scoped_surface = None
        self._scope = self._position = self._request = self._visit = None
        self._destination = None
        self._workers = []
        self._spacing_worker = None
        self._scope_inputs = self._scope_surface = None
        self._scope_valid = False
        self._blocked = ""
        self._comparing = False

    @property
    def summary(self):
        return self._visit.summary if self._visit is not None else None

    @property
    def command_title(self):
        if self._visit is not None and self._visit.jumped:
            return f"{self.button.text()} (review rapids · rapid list)"
        return "Review rapids… (rapid list)"

    def widths(self):
        narrow = self.player.width() < MILL_LABEL_BREAK
        back = self._visit is not None and self._visit.jumped
        caption = ("Back to list…" if narrow else "Back to rapids…") if back else (
            "Rapids…" if narrow else "Review rapids…")
        if self.button.text() != caption:
            self.button.setText(caption)
        self.button.setAccessibleName("Back to rapids in temporary stock" if back else _ACCESSIBLE_NAME)

    def _abandon(self):
        self._visit = None
        dialog, self.dialog = self.dialog, None
        if dialog is not None:
            dialog.invalidate()

    def reset(self):
        self.token = self.scoped_surface = self._scope = self._position = self._destination = None
        self._scope_inputs = self._scope_surface = None
        self._scope_valid = False
        self._abandon()
        self.button.setEnabled(False)
        self.button.hide()
        self.widths()

    def navigating(self, index, line):
        """Called before the normal player moves, including a repeated manual seek."""
        self.token = None
        destination, self._destination = self._destination, None
        if destination == (index, line):
            self._position = destination
            return
        self._abandon()

    def _valid_position(self, index, line):
        p = self.player
        review = p.run.review
        if (p.lines.records.snapshot is not p.session.working
                or type(line) is not int or not 1 <= line <= len(review.rows)
                or type(index) is not int or not -1 <= index < len(p.events)):
            return False
        row = review.rows[line - 1]
        if row.line != line:
            return False
        if not row.event_count:
            return index == row.first_event - 1
        return row.first_event <= index < row.first_event + row.event_count and p.events[index].line == line

    def _in_scope(self, scoped, surface):
        if surface is None:
            self._scope_inputs = self._scope_surface = None
            self._scope_valid = False
            return False
        # The workspace's full check also validates the study key. Recheck that
        # on identity or scope changes and at activation, outside playback refresh.
        owner = getattr(scoped, "__self__", None)
        if owner is None:
            return scoped()
        p = self.player
        inputs = (owner.pages.currentWidget() is p, owner.study is p.study,
                  owner.editor.session is p.session, owner.files.drafts.pending,
                  bool(owner.editor._pending()), owner.profile.currentData(), owner.pitch.currentData())
        stable = (inputs == self._scope_inputs and self._scope_surface is not None
                  and all(a is b for a, b in zip(surface[0], self._scope_surface[0])))
        if not stable:
            self._scope_valid = scoped()
            self._scope_inputs, self._scope_surface = inputs, surface
        return self._scope_valid

    def sync(self, *, scoped, busy, comparing, surface):
        p = self.player
        surface = surface if self._in_scope(scoped, surface) else None
        old = self.scoped_surface
        same_surface = (surface is old or surface is not None and old is not None
                        and surface[1] == old[1] and all(a is b for a, b in zip(surface[0], old[0])))
        self.scoped_surface = surface
        self._comparing = comparing

        position = None
        if surface is not None and self._valid_position(p.index, p.line):
            cursor = p.view.surface.cursor
            removal = p.local_preview.removal
            if cursor.index == p.index and len(cursor.heights) == removal.columns * removal.rows:
                position = (p.index, p.line)
        blocked = ""
        if p.previewing_stock:
            blocked = "Sampling temporary stock…"
        elif busy or p.refining:
            blocked = "Wait for the current path job to finish."
        elif p.timer.isActive():
            blocked = "Pause playback to review rapids."
        if not same_surface or position != self._position or blocked != self._blocked:
            self.token = None
            self._scope = object() if position is not None and not blocked else None
            self._position = position
            self._blocked = blocked
            self._abandon()
        enabled = self._scope is not None and not comparing and self._request is None
        if enabled:
            if self.token is None:
                self.token = object()
        else:
            self.token = None
        self.button.setVisible(position is not None)
        self.button.setEnabled(enabled)
        note = blocked or ("A rapid comparison is open." if comparing else "")
        tip = f"{note} {_TIP}" if note else _TIP
        if self.button.toolTip() != tip:
            self.button.setToolTip(tip)
            self.button.setAccessibleDescription(tip)
        self.widths()

    def _matches(self, request):
        return (self._scope is not None and request.scope is self._scope
                and request.visit is self._visit and request.position == self._position
                and not self._comparing and isValid(self.player) and self.player.isVisible())

    def current(self, dialog):
        if dialog is not self.dialog or dialog.request is not self._request or not isValid(self.player):
            return False
        self._scope_inputs = None
        self.player.rapid_changed.emit()
        return (dialog is self.dialog and isValid(dialog) and self._matches(dialog.request)
                and W.QApplication.activeModalWidget() in (None, dialog, self.player.window()))

    def current_row(self, row):
        p, summary = self.player, self.summary
        if (summary is None or summary.study is not p.study or summary.preview is not p.local_preview
                or not self._valid_position(row.index, row.line)):
            return False
        pos = bisect_left(summary.rows, row.index, key=_EVENT_INDEX)
        event = p.events[row.index]
        return (pos < len(summary.rows) and summary.rows[pos] is row
                and event.kind == "rapid" and event.line == row.line
                and (event.occurrence, event.leg) == (row.occurrence, row.leg))

    def start_worker(self, inputs, cancel, outbox):
        return self._start_worker(_scan, (*inputs, cancel, outbox), outbox,
                                  "Review temporary Mill rapids", "The rapid review worker could not start.")

    def start_spacing_worker(self, attempt):
        if self._spacing_worker is not None and self._spacing_worker.is_alive():
            return False
        self._spacing_worker = None
        args = attempt.summary, attempt.pitch, attempt.source, attempt.working, attempt.cancel, attempt.outbox
        return self._start_worker(spacing.scan, args, attempt.outbox, "Compare rapid spacing",
                                  "The spacing worker could not start. Try comparing again.", alternate=True)

    def _start_worker(self, run, args, outbox, name, issue, *, alternate=False):
        # Permit a retry while one cancelled computation unwinds. Keep a
        # fixed upper bound even when repeated cancellation outpaces the worker.
        self._workers = [worker for worker in self._workers if worker.is_alive()]
        if len(self._workers) >= 2:
            return False
        try:
            worker = Thread(target=run, args=args, name=name, daemon=True)
            self._workers.append(worker)
            if alternate:
                self._spacing_worker = worker
            worker.start()
        except (MemoryError, RuntimeError):
            outbox.put((None, issue))
        return True

    def open(self):
        p = self.player
        owner = p.window()
        if self._request is not None or W.QApplication.activeModalWidget() not in (None, owner):
            return
        self._scope_inputs = None
        p.rapid_changed.emit()
        if self.token is None or not self.button.isVisible() or not self.button.isEnabled():
            return
        if self._visit is None:
            self._visit = _Visit(self._position)
        request = _Request(self._scope, self._visit, self._position)
        inputs = p.study, p.local_preview, p.session.original.data, p.session.working.data
        mill = getattr(owner, "mill", None)
        document = mill.editor.filename.text() if mill is not None else ""
        dialog = RapidListDialog(owner, self, request, document, inputs)
        self.dialog, self._request = dialog, request
        p.rapid_changed.emit()
        intent = None
        try:
            if self.dialog is dialog and isValid(dialog) and self._matches(request):
                dialog.exec()
        finally:
            valid = self.dialog is dialog and isValid(dialog)
            self.dialog = self._request = None
            if isValid(dialog):
                dialog.discard()
                intent = dialog.intent
                dialog.deleteLater()
        if not isValid(p) or not isValid(owner):
            self._visit = None
            return
        self._scope_inputs = None
        p.rapid_changed.emit()
        if (not valid or not self._matches(request)
                or W.QApplication.activeModalWidget() not in (None, owner)):
            return
        if isinstance(intent, mill_rapids.Row) and self.current_row(intent):
            request.visit.jumped = True
            self._destination = intent.index, intent.line
            p.seek(intent.index)
        elif intent is request.visit.origin and request.visit.jumped and self._valid_position(*intent):
            self._abandon()
            p.pause()
            p._show(*intent)
        elif not request.visit.jumped:
            self._abandon()
        self.widths()
        if (self.button.isVisible() and self.button.isEnabled()
                and W.QApplication.applicationState() == Qt.ApplicationActive
                and W.QApplication.activeModalWidget() in (None, owner)):
            # A combo's closed popup can still own the active window until
            # the next event loop pass. Only restore this live modal owner.
            if W.QApplication.activeWindow() is owner:
                self.button.setFocus(Qt.OtherFocusReason)
            elif W.QApplication.activeModalWidget() is owner:
                token = self.token
                C.QTimer.singleShot(0, self.button, lambda: self._restore_modal_focus(owner, token))

    def _restore_modal_focus(self, owner, token):
        if (token is not None and token is self.token and isValid(owner)
                and W.QApplication.applicationState() == Qt.ApplicationActive
                and W.QApplication.activeWindow() in (None, owner) and W.QApplication.activeModalWidget() is owner
                and W.QApplication.activePopupWidget() is None and owner.isEnabled()
                and not owner.isMinimized() and self.button.isVisible() and self.button.isEnabled()):
            if W.QApplication.activeWindow() is None:
                owner.activateWindow()
            self.button.setFocus(Qt.OtherFocusReason)

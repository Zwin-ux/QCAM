"""On-demand metrics for the exact selected local Mill path."""
from queue import Empty, SimpleQueue
from threading import Event, Thread

from qcam_core.mill_metrics import Report, measure

from .design import MATERIAL
from .mill_controls import FACTOR
from .qt_compat import Qt, QtCore as C, QtWidgets as W
from .setup_widgets import WorkspaceDialog, action, box, label, rule


_LIMIT = "Constant programmed-feed equivalent. Actual cycle time and rapid travel unknown."
_ARC_BASIS = {"xy-arc": "Visual XY arc", "interpolated-xy-arc": "Interpolated visual XY arc"}


def _calculate(review, cancel, outbox):
    """Leave all owner state and Qt work on the GUI thread."""
    report, issue = None, ""
    try:
        report = measure(review, cancelled=cancel.is_set)
    except ValueError as exc:
        issue = str(exc)
    except Exception:
        issue = "The interpreted path could not be measured."
    if not cancel.is_set():
        outbox.put((report, issue))


def _number(value, unit, factor=1):
    reading = value / factor
    if value > 0 and reading < .0001:
        return f"< 0.0001 {unit}"
    if reading >= 1e12:
        return f"{reading:.4e} {unit}"
    return f"{reading:,.4f}".rstrip("0").rstrip(".") + f" {unit}"


def _scope(report):
    review = report.review
    assessed = f"Assessed through L{review.last_line:,}" if review.last_line else "No assessed lines"
    if report.coverage == "stopped":
        return f"Stopped at L{review.blocker.line:,} · {assessed}"
    if report.coverage == "ended":
        return f"Ended at L{report.end_line:,}"
    return f"No end marker · {assessed}"


class MetricsDialog(WorkspaceDialog):
    """A cancellable sheet whose result belongs to one paused selection."""

    def __init__(self, owner, token, review, index, line, unit, document, context, *, current):
        super().__init__(owner)
        self.token = token
        self._review = review
        self._index, self._line = index, line
        self._unit, self._factor = unit, FACTOR[unit]
        self._current = current
        self._cancel = Event()
        self._outbox = SimpleQueue()
        self._poll = C.QTimer(self)
        self._poll.setInterval(16)
        self._poll.timeout.connect(self._receive)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setWindowTitle("Path metrics")
        self.setWindowModality(Qt.WindowModal)
        self.setObjectName("pathMetrics")
        self.setStyleSheet(MATERIAL.style("""
            QDialog#pathMetrics QPushButton#line:focus {border-color:$focus}
            QDialog#pathMetrics QLabel#result {color:$result}
        """))
        self.setFixedWidth(max(320, min(590, owner.width() - 40)))
        self.resize(self.width(), 416)

        col = box(self, margins=(20, 16, 20, 14), spacing=7)
        col.addWidget(label("Path metrics", "big"))
        name = label(document, wrap=True)
        name.setToolTip(document)
        col.addWidget(name)
        col.addWidget(label(context, "muted", True))
        col.addWidget(rule())

        body = W.QWidget()
        self._body = box(body)
        self._status = label("Calculating path metrics…", "muted", True)
        self._body.addWidget(self._status)
        col.addWidget(body)
        col.addStretch()
        col.addWidget(rule())
        col.addWidget(label(_LIMIT, "muted", True))
        self.close_button = action("Close", self.accept, "line")
        self.close_button.setMinimumWidth(74)
        col.addWidget(self.close_button, alignment=Qt.AlignRight)
        self.close_button.setFocus(Qt.OtherFocusReason)

    def start(self, workers):
        if self._cancel.is_set():
            return
        workers[:] = [worker for worker in workers if worker.is_alive()]
        # Allow a new sheet while one cancelled pass finishes. Repeated
        # dismissal cannot accumulate an unlimited number of live scans.
        if len(workers) >= 2:
            self._status.setText("Previous path calculations are still closing. Close and try again.")
            return
        try:
            worker = Thread(target=_calculate, args=(self._review, self._cancel, self._outbox),
                            name="Measure Mill path", daemon=True)
            worker.start()
            workers.append(worker)
        except (MemoryError, RuntimeError):
            self._status.setText("The path metrics worker could not start.")
            return
        self._poll.start()

    def _receive(self):
        try:
            report, issue = self._outbox.get_nowait()
        except Empty:
            return
        self._poll.stop()
        if self._cancel.is_set():
            return
        if not self._current(self):
            self.invalidate()
            return
        if type(report) is not Report or report.review is not self._review:
            self._status.setText(issue or "Path metrics are unavailable for this review.")
            return
        self._status.hide()
        self._selected(report)
        self._assessed(report)

    def _distance(self, value):
        return _number(value, self._unit, self._factor)

    @staticmethod
    def _grid():
        grid = W.QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(5)
        grid.setColumnStretch(0, 1)
        return grid

    @staticmethod
    def _reading(grid, name, value, *, measured=True, count=""):
        row = grid.rowCount()
        grid.addWidget(label(name), row, 0)
        grid.addWidget(label(value, "result" if measured else "muted"), row, 1, Qt.AlignRight)
        if count:
            grid.addWidget(label(count, "muted"), row, 2, Qt.AlignRight)

    def _selected(self, report):
        col = self._body
        col.addWidget(label("Selected event", "heading"))
        selected = report.selected(self._index, self._line)
        if selected is None:
            col.addWidget(label(f"L{self._line:,}  ·  No assessed event on this line"))
            if self._index >= 0:
                prior = report.review.events[self._index]
                col.addWidget(label(f"Last assessed frame · Event {self._index + 1:,} · L{prior.line:,}", "muted"))
            return
        col.addWidget(label(f"Event {selected.index + 1:,} · L{selected.line:,} · "
                            f"Visit {selected.occurrence:,} · Leg {selected.leg:,}"))
        if selected.basis == "non-motion":
            col.addWidget(label("No motion", "muted"))
            return
        if selected.basis in _ARC_BASIS:
            col.addWidget(label(_ARC_BASIS[selected.basis], "muted"))
        problem = {"unknown-start": "Start unknown",
                   "outside-arc-scope": "Arc outside measured XY scope"}.get(selected.basis)
        distance = self._distance(selected.distance_mm) if selected.distance_mm is not None else problem
        grid = self._grid()
        name = "Rapid endpoint chord" if selected.kind == "rapid" else "Feed distance"
        self._reading(grid, name, distance, measured=selected.distance_mm is not None)
        if selected.kind != "rapid":
            rate = _number(selected.feed_mm_min, f"{self._unit}/min", self._factor)
            self._reading(grid, "Programmed rate", rate)
            seconds = selected.feed_seconds
            unavailable = "Equivalent unavailable" if selected.distance_mm is not None else "Unavailable"
            self._reading(grid, "At stated feed rate", _number(seconds, "s") if seconds is not None else unavailable,
                          measured=seconds is not None)
        col.addLayout(grid)

    def _assessed(self, report):
        col = self._body
        col.addWidget(rule())
        col.addWidget(label("Assessed path" if report.coverage == "ended" else "Assessed path subtotal", "heading"))
        col.addWidget(label(_scope(report), "muted", True))
        if report.review.blocker:
            col.addWidget(label(report.review.blocker.reason, "warning", True))
        grid = self._grid()
        for name, value, known, total, format_value, kind in (
            ("Feed distance", report.feed_distance_mm, report.feed_distance_count,
             report.feed_count, self._distance, "feed"),
            ("At stated feed rates", report.feed_seconds, report.feed_seconds_count,
             report.feed_count, lambda seconds: _number(seconds, "s"), "feed"),
            ("Rapid endpoint chords", report.rapid_chord_mm, report.rapid_chord_count,
             report.rapid_count, self._distance, "rapid"),
        ):
            absent = "Unavailable" if total else f"No {kind} events"
            self._reading(grid, name, format_value(value) if value is not None else absent,
                          measured=value is not None, count=f"{known:,} / {total:,} measured")
        col.addLayout(grid)
        arcs = []
        if report.xy_arc_count:
            arcs.append(f"Measured XY arcs {report.xy_arc_count:,}")
        if report.interpolated_xy_arc_count:
            arcs.append(f"Interpolated {report.interpolated_xy_arc_count:,}")
        if report.outside_scope_arc_count:
            arcs.append(f"Arcs outside measured XY scope {report.outside_scope_arc_count:,}")
        if arcs:
            col.addWidget(label("  ·  ".join(arcs), "muted", True))

    def _discard(self):
        self._cancel.set()
        self._poll.stop()

    def invalidate(self):
        if not self._cancel.is_set():
            self._discard()
            W.QDialog.done(self, W.QDialog.Rejected)

    def done(self, result):
        self._discard()
        super().done(result)

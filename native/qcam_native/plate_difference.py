"""Transient exact comparison of two verified revisions in one Plate editor."""
from dataclasses import dataclass
from html import escape
from threading import Event, Thread

from qcam_core import plate_difference, solid_difference

from .difference_view import DifferenceView, _caption, _quantity
from .navigation import brand
from .qt_compat import Qt, QtCore as C, QtWidgets as W, Signal
from .setup_widgets import ContextLabel, WorkspaceDialog, action, box, label


_FAILURES = {
    "input": "The revision pair could not be verified. Reopen Plate to check the current history.",
    "reader": "The isolated STEP reader could not verify this pair. Check the reader and retry.",
    "timeout": "The STEP comparison timed out. Retry or close the comparison.",
    "unresolved": "This STEP pair did not yield a reliable material measurement.",
    "invalid_result": "The comparison returned inconsistent measurements.",
    "budget": "This pair exceeded the comparison’s geometry limits.",
    "cancelled": "Comparison canceled. Retry or choose a different baseline.",
}
_UNAVAILABLE = "The material comparison could not be verified."
_STALE = "Plate, its reader or its active study changed. Reopen Compare edits."


@dataclass(frozen=True, slots=True)
class _Owner:
    plate: object
    simulation: object
    host: object
    document: object
    generation: int
    review_epoch: int
    reader: object
    history: object
    cursor: int
    state: object
    study: object
    library: object

    @classmethod
    def capture(cls, plate):
        sim = plate.sim
        host = sim.host
        state = plate.state
        return cls(plate, sim, host, host.doc, host.generation, host.review_epoch,
                   host.reader, plate.history, plate.history.cursor, state,
                   state.study, state.study.library)

    def current(self, parent):
        plate, sim, host = self.plate, self.simulation, self.host
        return (parent is plate and plate.isVisible() and plate._compare_ready()
                and plate.sim is sim and sim.host is host and host.simulation is sim
                and host.doc is self.document and host.generation == self.generation
                and host.review_epoch == self.review_epoch and host.reader is self.reader
                and plate.history is self.history and plate.history.cursor == self.cursor
                and plate.state is self.state and plate.canvas.study is self.study
                and plate.state.study is self.study and sim.library is self.library)


def _step(state, index):
    return f"Step {index} · {' '.join(state.change.label.split())}" if index else "Original · Step 0"


def _identity(state, index):
    return f"{_step(state, index)}\nSTEP {state.body.key}\nGeometry {state.body.index.geometry_digest}"


def _tip(text):
    return "<p>" + escape(text).replace("\n", "<br>") + "</p>"


class PlateDifferenceDialog(WorkspaceDialog):
    ready = Signal(int, object, object)

    def __init__(self, plate):
        super().__init__(plate)
        self._owner = owner = _Owner.capture(plate)
        self._serial = 0
        self._closed = False
        self.job = self.measurement = None
        self.setWindowTitle("Compare edits")
        self.setMinimumSize(674, 518)
        self.resize(min(1250, max(674, plate.width()-38)),
                    min(780, max(518, plate.height()-42)))
        self.ready.connect(self._receive, Qt.QueuedConnection)

        layout = box(self, spacing=0)
        header = W.QWidget()
        header.setObjectName("workBar")
        top = box(header, horizontal=True, margins=(16, 8, 16, 8), spacing=10)
        brand(top)
        top.addWidget(label("Plate  /  Compare edits", "heading"))
        top.addWidget(label("›", "separator"))
        source = ContextLabel(plate.source.name, "")
        source.setToolTip(_tip(plate.source.name))
        top.addWidget(source, 1)
        layout.addWidget(header)

        content = box(margins=(16, 12, 16, 10), spacing=8)
        controls = box(horizontal=True, spacing=8)
        from_label = label("From", "muted")
        controls.addWidget(from_label)
        self.baseline = W.QComboBox()
        self.baseline.setAccessibleName("From revision")
        self.baseline.addItem("Original · Step 0", 0)
        if owner.cursor > 1:
            self.baseline.addItem(f"Previous · Step {owner.cursor-1}", owner.cursor-1)
        for row in range(self.baseline.count()):
            index = self.baseline.itemData(row)
            details = _identity(owner.history.states[index], index)
            self.baseline.setItemData(row, details, Qt.AccessibleTextRole)
            self.baseline.setItemData(row, _tip(details), Qt.ToolTipRole)
        from_label.setBuddy(self.baseline)
        controls.addWidget(self.baseline)
        controls.addWidget(label("To", "muted"))
        destination = ContextLabel(_step(owner.state, owner.cursor), "", Qt.ElideRight)
        details = _identity(owner.state, owner.cursor)
        destination.setAccessibleName(details)
        destination.setToolTip(_tip(details))
        controls.addWidget(destination, 1)
        self.net = label("Net   —", "big")
        controls.addWidget(self.net)
        content.addLayout(controls)

        study = owner.study
        coverage = ContextLabel(
            f"Current cutter coverage   {study.simulated}/{len(study.choices)}   ·   {owner.library.name}",
            "muted", Qt.ElideRight)
        coverage_description = (
            f"{coverage.text()}\nFusion library SHA-256 {owner.library.sha256}\n"
            "Nominal coverage for the current revision’s automatic study.")
        coverage.setAccessibleName(coverage_description)
        coverage.setToolTip(_tip(coverage_description))
        content.addWidget(coverage)
        self.view = DifferenceView(self)
        content.addWidget(self.view, 1)
        layout.addLayout(content, 1)

        footer = W.QWidget()
        footer.setObjectName("statusBar")
        bar = box(footer, horizontal=True, margins=(16, 8, 16, 8), spacing=8)
        self.status = ContextLabel("", "muted", Qt.ElideRight)
        bar.addWidget(self.status, 1)
        self.cancel_button = action("Cancel", self._cancel, "line", "Cancel material comparison")
        self.retry_button = action("Retry", self._measure, "line", "Retry material comparison")
        self.close_button = action("Close", self.reject, "line", "Close material comparison")
        for button in (self.cancel_button, self.retry_button, self.close_button):
            bar.addWidget(button)
        layout.addWidget(footer)
        self.setTabOrder(self.baseline, self.view.regions)
        self.setTabOrder(self.view.faces, self.cancel_button)
        self.setTabOrder(self.cancel_button, self.retry_button)
        self.setTabOrder(self.retry_button, self.close_button)
        self.baseline.currentIndexChanged.connect(self._choose)
        self.view.regions.currentIndexChanged.connect(self._restore_popup)
        self._watch = C.QTimer(self)
        self._watch.setInterval(120)
        self._watch.timeout.connect(self._check_owner)
        self._watch.start()
        self._measure()
        self.baseline.setFocus()

    def _restore_popup(self):
        C.QTimer.singleShot(0, self, lambda: self.restore_after_popup(self.baseline, self.view.regions))

    def _choose(self):
        self._restore_popup()
        self._stop()
        self._measure()

    def _stop(self):
        pending, self.job = self.job, None
        if pending is not None:
            pending.set()

    def _clear_result(self):
        self.measurement = None
        self.view.clear()
        _caption(self.net, "Net   —")

    def _status(self, text, *, busy=False, retry=False):
        _caption(self.status, text)
        self.cancel_button.setVisible(busy)
        self.cancel_button.setEnabled(busy and self.job is not None and not self.job.is_set())
        self.retry_button.setVisible(retry)

    def _check_owner(self):
        if self._closed:
            return False
        if self._owner.current(self.parentWidget()):
            return True
        self._watch.stop()
        self._stop()
        self._clear_result()
        self.baseline.setEnabled(False)
        self._status(_STALE)
        return False

    def _measure(self):
        if self.job is not None or not self._check_owner():
            return
        self._clear_result()
        owner = self._owner
        history, after_index, reader = owner.history, owner.cursor, owner.reader
        before_index = self.baseline.currentData()
        if type(before_index) is not int or before_index not in (0, after_index-1):
            self._status(_UNAVAILABLE)
            return
        baseline = history.states[before_index]
        self.baseline.setAccessibleDescription(_identity(baseline, before_index))
        self.baseline.setToolTip(_tip(_identity(baseline, before_index)))
        cancel = self.job = Event()
        self._serial += 1
        serial, deliver = self._serial, self.ready.emit
        self._status("Measuring added and removed material…", busy=True)

        def work():
            try:
                result = plate_difference.compare(history, before_index, after_index, reader, cancel)
                reply = (before_index, baseline, result, "")
            except solid_difference.DifferenceError as exc:
                reply = (before_index, baseline, None, _FAILURES.get(exc.code, _UNAVAILABLE))
            except Exception:
                reply = (before_index, baseline, None, _UNAVAILABLE)
            try:
                deliver(serial, cancel, reply)
            except RuntimeError:
                pass

        try:
            # Finish reaping the isolated reader and deleting its two STEP
            # snapshots even when the user closes the last window.
            Thread(target=work, name="plate-difference", daemon=False).start()
        except (OSError, RuntimeError):
            self._stop()
            self._status(_UNAVAILABLE, retry=True)

    def _cancel(self):
        if self.job is not None and not self.job.is_set():
            self.job.set()
            self._status("Canceling comparison…", busy=True)

    def _receive(self, serial, cancel, reply):
        if self._closed or serial != self._serial or cancel is not self.job:
            return
        self.job = None
        if not self._check_owner():
            return
        if cancel.is_set():
            self._status(_FAILURES["cancelled"], retry=True)
            return
        index, baseline, result, failure = reply
        owner = self._owner
        if index != self.baseline.currentData() or baseline is not owner.history.states[index]:
            self._clear_result()
            self._status(_UNAVAILABLE, retry=True)
            return
        if result is None:
            self._status(failure, retry=True)
            return
        try:
            if type(result) is not solid_difference.Result or result.offset != (0., 0., 0.):
                raise ValueError("Expected a comparison in the shared STEP frame.")
            self.view.set_result(baseline.body, owner.state.body, result)
        except ValueError:
            self._clear_result()
            self._status(_UNAVAILABLE, retry=True)
            return
        self.measurement = result
        net = result.net_mm3
        _caption(self.net, f"Net   {_quantity(net, signed=True)}", f"Net {net:+.17g} mm³")
        self._status("Verified in the shared STEP frame. Cutter coverage is a separate nominal study.")

    def keyPressEvent(self, event):
        if (event.key() == Qt.Key_Escape and event.modifiers() == Qt.NoModifier
                and self.job is not None and not self.job.is_set()
                and W.QApplication.activePopupWidget() is None):
            self._cancel()
            event.accept()
            return
        return super().keyPressEvent(event)

    def done(self, code):
        if not self._closed:
            self._closed = True
            self._watch.stop()
            self._stop()
            self._clear_result()
        super().done(code)

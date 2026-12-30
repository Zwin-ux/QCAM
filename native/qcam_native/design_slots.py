"""Show verified through slots in Design without requiring a cutter library."""
from html import escape
from threading import Thread

from qcam_core import slot_coordinates
from .qt_compat import Qt, QtCore as C, QtWidgets as W, Signal


def _through(table):
    return tuple(entry for entry in table.entries if entry.kind == "Through slot")


def _caption(entries):
    # Match the precision of adjacent feature labels. The issued table keeps
    # every measurement at full precision for navigation and computation.
    widths = {f"{entry.width_mm:.6g}" for entry in entries}
    count = len(entries)
    text = f"{count} through slot" + ("s" if count != 1 else "")
    if len(widths) == 1:
        return f"{text}    ·    {next(iter(widths))} mm wide"
    return f"{text}    ·    Varied widths"


class SlotSummary(C.QObject):
    """One in-flight scan per inspector. Only the latest live body can receive its rows."""

    finished = Signal(object, object)

    def __init__(self, brief):
        super().__init__(brief)
        self.brief = brief
        self.finished.connect(self._adopt, Qt.QueuedConnection)
        self._running = None
        self.clear()

    def clear(self):
        self._body = self._token = self._table = None
        self._checked = False
        self._queued = False
        self._entries = ()
        self._empty = None

    def attach(self, row, empty):
        self._empty = empty
        row.hide()
        row.clicked.connect(self._open)
        self.sync()

    def _deferred_scan(self, token):
        if self._token is not token:
            return
        self._queued = False
        from . import hole_table
        w = self.brief.w
        if (self._running is None and not self._checked and self.brief.page == "summary"
                and w.inspector_button.isChecked() and hole_table._model(w) is self._body
                and hole_table._can_browse(w)):
            self._start(self._body)

    def _start(self, body):
        # Let a pending automatic study take the foreground. The table validates
        # raw bytes, mesh, face references and ownership independently of CAM.
        token = self._token
        self._running = token

        def scan():
            try:
                table = slot_coordinates.Table(body)
            except (ValueError, TypeError, IndexError, ArithmeticError, MemoryError):
                table = None
            try:
                self.finished.emit(token, table)
            except RuntimeError:  # the inspector closed during the read
                pass

        try:
            Thread(target=scan, name="QCAM opening summary", daemon=False).start()
        except (OSError, RuntimeError):
            self._running = None
            self._checked = True
            self.sync()

    def _adopt(self, token, table):
        if self._running is not token:
            return
        self._running = None
        if self._token is token:
            self._checked = True
            if table is not None and table.body is self._body:
                self._table = table
                self._entries = _through(table)
        self.sync()

    def sync(self):
        from . import hole_table
        panel, w = self.brief, self.brief.w
        row = panel.rows.get("through_slots")
        if row is None:
            return
        body = hole_table._model(w)
        current = body is not None and panel.page == "summary" and w.inspector_button.isChecked()
        if current and body is not self._body:
            self._body, self._token = body, object()
            self._table, self._entries, self._checked, self._queued = None, (), False, False
        ready = current and hole_table._can_browse(w)
        if ready and not self._checked and not self._queued and self._running is None:
            self._queued = True
            token = self._token
            C.QTimer.singleShot(0, self, lambda: self._deferred_scan(token))
        found = current and bool(self._entries)
        if found:
            title = _caption(self._entries)
            if row.accessibleName() != title:
                row.setAccessibleName(title)
                hint = "Show the through entries in the slot table"
                row.setToolTip("<qt>" + escape(title + ". " + hint) + "</qt>")
                row.setAccessibleDescription(hint)
                row.title_label.setText(row.title_label.fontMetrics().elidedText(title, Qt.ElideRight, 248))
        row.setVisible(found)
        row.setEnabled(ready and found)
        if self._empty is not None:
            self._empty.setVisible(not found and (self._checked or body is None))

    def _open(self):
        from . import hole_table
        panel, w = self.brief, self.brief.w
        row = panel.rows.get("through_slots")
        if (row is None or self.sender() is not row or not row.isVisible() or not row.isEnabled()
                or panel.page != "summary" or hole_table._model(w) is not self._body
                or not hole_table._can_browse(w) or W.QApplication.activeModalWidget()
                or not self._entries or self._table is None):
            return
        try:
            self._table.validate()
        except ValueError:
            self._table, self._entries = None, ()
            self.sync()
            w.message("Slot evidence changed. Reopen the STEP to check its openings.")
            return
        hole_table.show_table(w, initial_slot=(self._table, self._entries[0]), slot_query="Through slot")

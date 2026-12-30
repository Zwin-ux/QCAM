"""One temporary U coordinate and a vertical reading shared by two section plots."""

from PySide6 import QtCore as C, QtWidgets as W
from PySide6.QtCore import Qt

from studio import seat_station as station
from studio.controls import label, row


class StationEdit(W.QLineEdit):
    cancel = C.Signal()
    confirmed = C.Signal()

    def __init__(self):
        super().__init__()
        self.setAccessibleName("Signed U position in mm")
        self.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.setFixedWidth(126)
        self.setMaxLength(256)
        self.setToolTip("Up or Down changes U by 0.1 mm. Enter confirms. Escape clears the measurement.")

    def keyPressEvent(self, event):
        k = event.key()
        if k == Qt.Key_Escape:
            self.cancel.emit()
        elif k in (Qt.Key_Up, Qt.Key_Down):
            updated = station.step(self.text(), 1 if k == Qt.Key_Up else -1)
            if updated is not None:
                self.setText(updated)
                self.confirmed.emit()
                self.selectAll()
        elif k in (Qt.Key_Return, Qt.Key_Enter):
            u = station.parse(self.text())
            if u is not None:
                self.setText(station.coordinate(u))
                self.confirmed.emit()
            self.selectAll()
        else:
            super().keyPressEvent(event)
            return
        event.accept()


class StationBar(W.QWidget):
    moved = C.Signal(object)

    def __init__(self, toggle):
        super().__init__()
        self.toggle = toggle
        self.pair = self.u = self.last = None
        self.cuts, self.results = {}, {}
        line = row(self, gap=12)
        self.field = StationEdit()
        caption = label("U (mm)", "name")
        caption.setBuddy(self.field)
        line.addWidget(caption)
        line.addWidget(self.field)
        self.reports = {}
        for side in ("before", "after"):
            item = label()
            item.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Preferred)
            item.setMinimumWidth(1)
            line.addWidget(item, 1)
            self.reports[side] = item
        self.notice = label("", "warning")
        line.addWidget(self.notice, 1)
        self.removed, self.added = label("", "old"), label("", "accent")
        line.addWidget(self.removed)
        line.addWidget(self.added)
        self.hide()
        toggle.setCheckable(True)
        toggle.toggled.connect(self.toggle_measurement)
        self.field.textChanged.connect(self.recalculate)
        self.field.cancel.connect(self.cancel)
        self.field.editingFinished.connect(self.commit)
        self.field.confirmed.connect(self.commit)

    def load(self, pair, cuts):
        self.setUpdatesEnabled(False)
        try:
            self.toggle.setChecked(False)
            self.pair, self.cuts = pair, cuts
            self.last = self.u = None
            self.results = {}
            self.field.clear()
            self.summarize()
            for item in (self.removed, self.added, self.notice):
                item.clear()
            self.moved.emit(None)
            usable = any(cut and getattr(pair, k)["guard_mm"] is not None for k, cut in cuts.items())
            self.toggle.setEnabled(usable)
            self.toggle.setToolTip(
                "Pick a position on either section or type a signed U in mm"
                if usable
                else "A resolved section with an edge guard is required"
            )
        finally:
            self.setUpdatesEnabled(True)

    def commit(self):
        if self.u is not None:
            self.last = self.u

    def cancel(self):
        if self.u != self.last and self.last is not None:
            self.field.setText(station.coordinate(self.last))
            self.field.selectAll()
            return
        self.toggle.setChecked(False)
        self.toggle.setFocus(Qt.OtherFocusReason)

    def toggle_measurement(self, active):
        self.setVisible(active)
        if active:
            self.pick(self.last if self.last is not None else self.default())
        else:
            self.u = None
            self.results = {}
            self.moved.emit(None)

    def default(self):
        for side in ("after", "before"):
            entry = getattr(self.pair, side)
            if entry and self.cuts[side] and entry["guard_mm"] is not None:
                nominal = entry["nominal"]
                return (nominal["inner_radius_mm"] + nominal["outer_radius_mm"]) / 2

    def pick(self, value):
        if not self.toggle.isEnabled():
            return
        if not self.toggle.isChecked():
            # A plot click must not briefly publish the default station.
            with C.QSignalBlocker(self.toggle):
                self.toggle.setChecked(True)
            self.show()
        text = station.coordinate(value)
        if self.field.text() == text:
            self.recalculate()
        else:
            self.field.setText(text)
        self.commit()
        self.field.setFocus(Qt.OtherFocusReason)
        self.field.selectAll()

    def recalculate(self):
        if not self.toggle.isChecked():
            return
        self.u = station.parse(self.field.text())
        self.results = {}
        if self.u is not None:
            self.results = station.measurements(self.pair, self.cuts, self.u)
        self.notice.setText("Enter −1500 to 1500 mm, up to six decimal places." if self.u is None else "")
        self.notice.setVisible(self.u is None)
        changes = station.delta(self.results)
        for control, name, index in ((self.removed, "Removed", 0), (self.added, "Added", 1)):
            control.setText(name + " " + station.length(changes[index]) if changes else "")
            control.setVisible(bool(changes))
        for side, item in self.reports.items():
            item.setVisible(side in self.results)
        self.layout().activate()
        self.summarize()
        self.moved.emit(self.u)

    def summarize(self):
        for side, item in self.reports.items():
            sample = self.results.get(side)
            if sample is None:
                item.clear()
                item.setAccessibleName("")
                item.setToolTip("")
                continue
            mark = "A   " if side == "before" else "B   "
            full = mark + station.inline(sample)
            compact = mark + station.short(sample)
            item.setAccessibleName(full)
            item.setToolTip(full)
            item.setText(full if item.fontMetrics().horizontalAdvance(full) + 2 <= item.width() else compact)
            role = "warning" if sample.status in ("edge", "unavailable") else "body"
            if item.property("role") != role:
                item.setProperty("role", role)
                item.style().unpolish(item)
                item.style().polish(item)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.summarize()

    def notes(self):
        if not self.toggle.isChecked():
            return ""
        return self.notice.text() if self.u is None else station.notes(self.pair, self.u, self.results)

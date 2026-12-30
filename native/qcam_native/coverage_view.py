"""Feature-only inventory review. No geometry inference, row ranking or automatic links."""
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
import re

from .qt_compat import Qt, QtCore as C, QtGui as G, QtWidgets as W

# Selection uses the existing teal independently of the inventory tints.
COLORS = {"single": "#436994", "ambiguous": "#79579a", "none": "#ab531f",
          "unassessed": "#646e78", "mixed": "#63516b"}
STATUSES = tuple(k for k in COLORS if k != "mixed")


def _field(row, name):
    return getattr(row, name) if hasattr(row, name) else row[name]


@dataclass(frozen=True)
class _Entry:
    status: str
    dimension: str
    ids: tuple
    reason: str


def _entry(row):
    status = _field(row, "status")
    if status not in STATUSES:
        raise ValueError("Unknown inventory state")
    value = _field(row, "dimension_mm")
    ids = _field(row, "row_ids")
    if isinstance(ids, str):
        raise ValueError("Expected a row ID sequence")
    return _Entry(status, "" if value is None else f"{value} mm",
                  tuple(map(str, ids)), str(_field(row, "reason")))


def _icon(status):
    tile = G.QPixmap(12, 12)
    tile.fill(C.Qt.transparent)
    painter = G.QPainter(tile)
    try:
        painter.setRenderHint(G.QPainter.Antialiasing)
        painter.setPen(G.QPen(G.QColor(COLORS[status]), 1.5))
        if status == "single":
            painter.setBrush(G.QColor(COLORS[status]))
            painter.drawEllipse(2, 2, 8, 8)
        elif status == "none":
            painter.drawRect(2, 2, 8, 8)
        elif status == "ambiguous":
            painter.drawEllipse(1, 1, 6, 6)
            painter.drawEllipse(5, 5, 6, 6)
        else:
            painter.drawLine(1, 6, 11, 6)
    finally:
        painter.end()
    return G.QIcon(tile)


class CoverageView(W.QWidget):
    """Filter emits 'all' or a B1 status. Activation emits the original feature key.

    focus_item synchronizes an external selection without activating it. Optionally
    pass ReviewIndex to set_index to replace ordinal labels with feature names.
    """

    itemActivated = C.Signal(str)
    filterChanged = C.Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.generation = -1
        self.rows = {}
        self._labels = {}
        self._affected = set()
        self._entries = {}
        self._icons = {s: _icon(s) for s in STATUSES}
        self.setAccessibleName("Dimensional inventory coverage")
        col = W.QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(5)
        row = W.QHBoxLayout()
        self.search = W.QLineEdit()
        self.search.setAccessibleName("Find features, dimensions, reasons or record IDs")
        self.search.setPlaceholderText("Find feature")
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(40)
        self.search.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Fixed)
        self.filter = W.QComboBox()
        self.filter.setAccessibleName("Isolate inventory status")
        self.filter.addItem("All", "all")
        for status in STATUSES:
            self.filter.addItem(self._icons[status], status.capitalize(), status)
        row.addWidget(self.search, 1)
        row.addWidget(self.filter)
        col.addLayout(row)
        self.legend = W.QLabel()
        self.legend.setTextFormat(Qt.PlainText)
        self.legend.setWordWrap(True)
        self.legend.setStyleSheet("color:#535a64;font-size:12px")
        col.addWidget(self.legend)
        self.list = W.QListWidget()
        self.list.setAccessibleName("Feature coverage. Enter to inspect geometry")
        self.list.setUniformItemSizes(True)
        self.list.setMinimumHeight(50)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setStyleSheet("""
            QListWidget {border:0; background:white; font-size:12px}
            QListWidget::item {padding:5px 2px; border-radius:4px}
            QListWidget::item:selected {background:#d9eee9; color:#164d42}
            QListWidget:focus {border:1px solid #00795d}
        """)
        col.addWidget(self.list, 1)
        row = W.QHBoxLayout()
        self.count = W.QLabel()
        self.next_change = W.QPushButton("Next change")
        self.next_change.setAccessibleName("Jump to next changed feature")
        self.next_change.setAutoDefault(False)
        row.addWidget(self.count)
        row.addStretch()
        row.addWidget(self.next_change)
        col.addLayout(row)
        self.reason = W.QLabel()
        self.reason.setTextFormat(Qt.PlainText)
        self.reason.setWordWrap(True)
        self.reason.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Preferred)
        self.reason.setStyleSheet("font-size:12px;color:#38434a")
        self.reason.setTextInteractionFlags(Qt.TextSelectableByKeyboard | Qt.TextSelectableByMouse)
        col.addWidget(self.reason)
        self.setFocusProxy(self.search)
        self.search.installEventFilter(self)
        self.list.installEventFilter(self)
        self.search.textChanged.connect(self._refresh)
        self.search.returnPressed.connect(self._activate)
        self.filter.currentIndexChanged.connect(self._filter)
        self.list.currentItemChanged.connect(self._describe)
        self.list.itemClicked.connect(self._activate)
        self.next_change.clicked.connect(self._next)
        self._refresh()

    def set_index(self, index):
        self._labels = {k: v.label for k, v in index.items.items() if k.startswith("feature:")}
        self._rebuild()

    def set_rows(self, generation, rows, affected_keys):
        if type(generation) is not int or generation < self.generation or generation < 0:
            return False
        try:
            if any(not re.fullmatch(r"feature:(0|[1-9][0-9]{0,8})", k) for k in rows):
                return False
            entries = {k: _entry(rows[k]) for k in sorted(rows, key=lambda x: int(x[8:]))}
            affected = set(affected_keys).intersection(entries)
        except (ValueError, TypeError, KeyError, AttributeError):
            return False
        if generation != self.generation:
            if self.generation != -1:
                self._labels.clear()
            self.list.clear()
            for widget in (self.filter, self.search):
                old = widget.blockSignals(True)
                try:
                    if widget is self.filter:
                        widget.setCurrentIndex(0)
                    else:
                        widget.clear()
                finally:
                    widget.blockSignals(old)
        self.generation = generation
        self.rows, self._affected = entries, affected
        if not self._labels:
            owner = self.parentWidget()
            while owner is not None:
                index = getattr(owner, "index", None)
                if isinstance(getattr(index, "items", None), Mapping):
                    self._labels = {k: v.label for k, v in index.items.items() if k in entries}
                    break
                owner = owner.parentWidget()
        self._rebuild()
        return True

    def _rebuild(self):
        current = self._key()
        self.list.clear()
        self._entries.clear()
        for key, entry in self.rows.items():
            label = self._labels.get(key, f"Feature {int(key[8:])+1}")
            fields = [label, entry.status.capitalize(), entry.dimension]
            if key in self._affected:
                fields.insert(0, "Changed")
            caption = "  ·  ".join(filter(None, fields))
            item = W.QListWidgetItem(self._icons[entry.status], caption)
            item.setData(Qt.UserRole, key)
            item.setData(Qt.UserRole+1, " ".join((key, caption, entry.reason, *entry.ids)).casefold())
            item.setData(Qt.AccessibleDescriptionRole, entry.reason)
            self.list.addItem(item)
            self._entries[key] = item
        if current in self._entries:
            self.list.setCurrentItem(self._entries[current])
        self._refresh()

    def _key(self):
        item = self.list.currentItem()
        return item.data(Qt.UserRole) if item is not None else None

    def _filter(self):
        self._refresh()
        self.filterChanged.emit(self.filter.currentData())

    def _refresh(self):
        counts = Counter(r.status for r in self.rows.values())
        self.legend.setText("   ·   ".join(f"{counts[s]} {s}" for s in STATUSES))
        query = self.search.text().strip().casefold()
        status = self.filter.currentData()
        visible = []
        for key, item in self._entries.items():
            show = (status == "all" or self.rows[key].status == status) and query in item.data(Qt.UserRole+1)
            item.setHidden(not show)
            if show:
                visible.append(key)
        if self._key() not in visible:
            self.list.setCurrentRow(self.list.row(self._entries[visible[0]]) if visible else -1)
        self.count.setText(f"{len(visible)} of {len(self.rows)} features")
        self.next_change.setEnabled(bool(self._affected))
        self._describe()

    def _describe(self):
        key = self._key()
        if key in self.rows:
            row = self.rows[key]
            detail = row.reason
            if row.ids:
                detail += "  ·  " + ", ".join(row.ids[:3])
                if len(row.ids) > 3:
                    detail += f" (+{len(row.ids)-3})"
            self.reason.setText(detail)
        else:
            self.reason.setText("No matching features" if self.rows else "No feature rows")

    def focus_item(self, key):
        if key not in self._entries:
            return False
        item = self._entries[key]
        if item.isHidden():
            self.search.clear()
            if item.isHidden():
                self.filter.setCurrentIndex(0)
        self.list.setCurrentItem(item)
        self.list.scrollToItem(item)
        return True

    def _activate(self):
        key = self._key()
        if key in self._entries and not self._entries[key].isHidden():
            self.itemActivated.emit(key)

    def _next(self):
        keys = list(self.rows)
        first = keys.index(self._key())+1 if self._key() in keys else 0
        for key in keys[first:]+keys[:first]:
            if key in self._affected:
                self.focus_item(key)
                self._activate()
                break

    def eventFilter(self, obj, event):
        if event.type() == C.QEvent.KeyPress:
            if obj is self.search and event.key() == Qt.Key_Down:
                self.list.setFocus()
                return True
            if obj is self.list and event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
                self._activate()
                return True
        return super().eventFilter(obj, event)

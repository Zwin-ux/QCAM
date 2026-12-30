"""Exact source search and physical line numbers for the program previews."""

from bisect import bisect_right
from dataclasses import dataclass
from math import ceil
from operator import attrgetter

from qcam_core.mill_source import Snapshot

from .qt_compat import Qt, QtCore as C, QtGui as G, QtWidgets as W


PREVIEW_BYTES = 2048
DISPLAY_ESCAPES = str.maketrans({"\u2028": r"\u2028", "\u2029": r"\u2029"})
_LINE_START = attrgetter("start")
_GUTTER_PADDING = 7


@dataclass(frozen=True, slots=True)
class Match:
    line: int
    start: int
    end: int
    columns: tuple[int, int] | None


def find_match(
    snapshot: Snapshot, query: str, previous: int | None = None, backwards: bool = False
) -> Match | None:
    if not query or len(query) > 256 or "\r" in query or "\n" in query:
        return None
    try:
        needle = query.encode("utf-8")
    except UnicodeEncodeError:
        return None

    data = snapshot.data
    length = len(needle)
    if backwards:
        # rfind bounds the end of a match. Keep overlapping earlier starts eligible.
        boundary = len(data) if previous is None else max(0, previous + length - 1)
        start = data.rfind(needle, 0, boundary)
        if start < 0 and previous is not None:
            start = data.rfind(needle)
    else:
        boundary = 0 if previous is None else max(0, previous + 1)
        start = data.find(needle, boundary)
        if start < 0 and previous is not None:
            start = data.find(needle)
    if start < 0:
        return None

    line = bisect_right(snapshot.lines, start, key=_LINE_START)
    span = snapshot.lines[line - 1]
    end = start + length
    columns = None
    if end <= span.start + PREVIEW_BYTES:
        prefix = data[span.start:start].decode("utf-8").translate(DISPLAY_ESCAPES)
        shown = query.translate(DISPLAY_ESCAPES)
        left = len(prefix.encode("utf-16-le")) // 2
        columns = (left, left + len(shown.encode("utf-16-le")) // 2)
    return Match(line, start, end, columns)


class _LineNumberGutter(W.QWidget):
    def __init__(self, preview):
        super().__init__(preview)
        self._preview = preview
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def paintEvent(self, event):
        preview = self._preview
        palette = preview.palette()
        painter = G.QPainter(self)
        painter.fillRect(event.rect(), palette.alternateBase())
        painter.setPen(palette.mid().color())
        painter.drawLine(self.width() - 1, event.rect().top(), self.width() - 1, event.rect().bottom())
        painter.setFont(preview.font())
        painter.setPen(palette.text().color())
        metrics = painter.fontMetrics()
        offset = preview.contentOffset()
        block = preview.firstVisibleBlock()
        while block.isValid():
            bounds = preview.blockBoundingGeometry(block).translated(offset)
            if bounds.top() > event.rect().bottom():
                break
            if block.isVisible() and bounds.bottom() >= event.rect().top() and block.layout().lineCount():
                first_line = block.layout().lineAt(0)
                if first_line.isValid():
                    label = str(block.blockNumber() + 1)
                    x = self.width() - _GUTTER_PADDING - metrics.horizontalAdvance(label)
                    baseline = bounds.top() + first_line.y() + first_line.ascent()
                    painter.drawText(C.QPointF(x, baseline), label)
            block = block.next()
        painter.end()


class NumberedPreview(W.QPlainTextEdit):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.syntax = None
        self.gutter = _LineNumberGutter(self)
        self.blockCountChanged.connect(self.update_gutter)
        self.updateRequest.connect(self._update_gutter)
        self.update_gutter()

    def paintEvent(self, event):
        if self.syntax:
            self.syntax.visible(self)
        super().paintEvent(event)

    def update_gutter(self):
        metrics = G.QFontMetricsF(self.font())
        digit_width = max(metrics.horizontalAdvance(digit) for digit in "0123456789")
        width = ceil(digit_width * len(str(self.blockCount()))) + 2 * _GUTTER_PADDING
        if self.viewportMargins().left() != width:
            self.setViewportMargins(width, 0, 0, 0)
        self._place_gutter()
        self.gutter.update()

    def _place_gutter(self):
        area = self.viewport().geometry()
        width = self.viewportMargins().left()
        self.gutter.setGeometry(area.left() - width, area.top(), width, area.height())

    def _update_gutter(self, rect, dy):
        self._place_gutter()
        if dy:
            self.gutter.scroll(0, dy)
        else:
            self.gutter.update(0, rect.y(), self.gutter.width(), rect.height())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "gutter"):
            self._place_gutter()

    def changeEvent(self, event):
        super().changeEvent(event)
        if not hasattr(self, "gutter"):
            return
        if event.type() in (C.QEvent.Type.FontChange, C.QEvent.Type.StyleChange):
            self.update_gutter()
        elif event.type() == C.QEvent.Type.PaletteChange:
            self.gutter.update()

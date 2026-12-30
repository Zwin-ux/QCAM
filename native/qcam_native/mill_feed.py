"""The selected feed’s path and sampled lowerings in the XY plan."""
from math import sqrt

from qcam_core.mill_feed import MARK_LIMIT

from .design import INK, MUTED
from .qt_compat import Qt, QtCore as C, QtGui as G, QtWidgets as W

SEGMENT_LIMIT = 8_192
UNAVAILABLE = "Selected feed details are unavailable."
_PATH = "#185995"
_FIRST = "#172537"
_DEEPER = "#6b2b9b"
_EDGE = "#f9fbff"
_DIAGONAL = sqrt(.5)

Point = C.QPointF
Rect = C.QRectF


def _pen(ink, width):
    pen = G.QPen(G.QColor(ink), width)
    pen.setCapStyle(Qt.RoundCap)
    return pen


def _stroke(painter, method, geometry, ink, width, edge):
    painter.setPen(_pen(_EDGE, edge))
    method(geometry)
    painter.setPen(_pen(ink, width))
    method(geometry)


def zoom_hint(frame, segment, scale):
    """Only suggest a closer look for overlapping marks or a small XY trace."""
    x, y, _ = segment.points[-1]
    extent = 0.
    for u, v, _ in segment.points:
        extent = max(extent, abs(x - u), abs(y - v))
        if extent * scale >= 16:
            break
    if 0 < extent * scale < 16:
        return "F to focus feed"
    if frame.marks and min(frame.result.pitch_x, frame.result.pitch_y) * scale < 3:
        return "Zoom for centers"
    return ""


class FeedLegend(W.QWidget):
    """A fixed-height row with the same symbols as the drawing."""

    def __init__(self):
        super().__init__()
        self.setFixedHeight(24)
        self.setAccessibleName("This feed")
        self._hint = ""
        self.set_feed(None)

    def _show(self, *, path=False, marks=None, status="", description=None):
        self._path, self._marks, self._status = path, marks, status
        self._description = description or status
        self.set_hint(self._hint if path else "")
        self.update()

    def set_hint(self, text):
        self._hint = text
        description = self._description
        if text:
            description += " " + text + "."
        if self._path:
            if text == "F to focus feed":
                description += " Press Home to fit the stock."
            else:
                description += " Press F to focus this feed or Home to fit the stock."
        if self.accessibleDescription() != description:
            self.setAccessibleDescription(description)
            self.setToolTip(description)
            self.update()

    def set_feed(self, frame):
        if frame is None:
            self._show(status="No feed selected")
        elif not frame.count:
            self._show(path=True, status="No sampled lowering",
                       description="Feed path. No sampled lowering. 0 mm³.")
        else:
            estimate = f"Estimated change {frame.volume:,.12g} mm³."
            total = f"{frame.count:,} centers lowered"
            if frame.marks is None:
                notice = f"Marks hidden above {MARK_LIMIT:,} changes"
                self._show(path=True, status=f"{frame.count:,} lowered · {notice}",
                           description=f"Feed path. {total}. {notice}. {estimate} Click to inspect a sample.")
            else:
                marks = f"First {frame.first:,}", f"Deeper {frame.deeper:,}"
                self._show(path=True, marks=marks,
                           description=f"Feed path. {total}. {marks[0]}. {marks[1]}. {estimate}")

    def set_unavailable(self):
        self._show(status=UNAVAILABLE)

    def paintEvent(self, event):
        p = G.QPainter(self)
        try:
            p.fillRect(self.rect(), G.QColor("#f1f3f4"))
            p.setRenderHint(G.QPainter.Antialiasing)
            font = self.font()
            font.setPixelSize(12)
            p.setFont(font)
            metrics = p.fontMetrics()
            y = self.height() / 2
            baseline = round(y + (metrics.ascent() - metrics.descent()) / 2)
            x, right = 8, self.width() - 8
            if self._path:
                text = "Feed path"
                if self.width() < 16 + 27 + metrics.horizontalAdvance(text + self._status):
                    text = "Path"
                p.setPen(_pen(_EDGE, 3.4))
                p.drawLine(Point(x, y), Point(x + 14, y))
                p.setPen(_pen(_PATH, 1.7))
                p.drawLine(Point(x, y), Point(x + 14, y))
                x += 20
                p.setPen(G.QColor(INK))
                p.drawText(x, baseline, text)
                x += metrics.horizontalAdvance(text) + 15
            if self._marks is not None:
                first, deeper = self._marks
                _stroke(p, p.drawPoint, Point(x + 4, y), _FIRST, 4.2, 6.4)
                p.setPen(G.QColor(INK))
                p.drawText(x + 13, baseline, first)
                x += 26 + metrics.horizontalAdvance(first)
                diamond = G.QPolygonF([Point(x + 4, y - 4), Point(x + 8, y),
                                       Point(x + 4, y + 4), Point(x, y)])
                _stroke(p, p.drawPolygon, diamond, _DEEPER, 1.35, 2.6)
                p.setPen(G.QColor(INK))
                p.drawText(x + 13, baseline, deeper)
                x += 13 + metrics.horizontalAdvance(deeper)
            elif self._status:
                p.setPen(G.QColor(MUTED))
                p.drawText(x, baseline, metrics.elidedText(self._status, Qt.ElideRight, max(0, right - x)))
                x += metrics.horizontalAdvance(self._status)
            if self._hint:
                start = right - metrics.horizontalAdvance(self._hint)
                if start >= x + 14:
                    p.setPen(G.QColor(MUTED))
                    p.drawText(start, baseline, self._hint)
        finally:
            p.end()


def _clip(a, b, bounds):
    """Clip one interval in scalar coordinates before passing it to Qt."""
    x, y = a
    dx, dy = b[0] - x, b[1] - y
    left, top, right, bottom = bounds
    start, end = 0., 1.
    for step, limit in ((-dx, x - left), (dx, right - x), (-dy, y - top), (dy, bottom - y)):
        if step < 0.:
            start = max(start, limit / step)
        elif step > 0.:
            end = min(end, limit / step)
        elif limit < 0.:
            return None
        if start > end:
            return None
    return (a if start == 0. else (x + start * dx, y + start * dy),
            b if end == 1. else (x + end * dx, y + end * dy))


def _centerline(painter, points, offset, scale, bounds):
    ox, oy = offset
    mapped = ((ox + x * scale, oy - y * scale) for x, y, _ in points)
    first = previous = next(mapped)
    end = None
    moves = False
    path = G.QPainterPath()
    left, top, right, bottom = bounds

    def inside(point):
        return left <= point[0] <= right and top <= point[1] <= bottom

    was_inside = inside(previous)
    for current in mapped:
        if current == previous:
            continue
        moves = True
        is_inside = inside(current)
        visible = (previous, current) if was_inside and is_inside else _clip(previous, current, bounds)
        previous, was_inside = current, is_inside
        if visible is None:
            end = None
            continue
        start, stop = visible
        if start != end:
            path.moveTo(*start)
        path.lineTo(*stop)
        # An interval ending outside the frame cannot connect to the next.
        end = stop if is_inside else None

    if not path.isEmpty():
        _stroke(painter, painter.drawPath, path, _PATH, 1.7, 3.4)
    elif not moves and was_inside:
        _stroke(painter, painter.drawPoint, Point(*first), _PATH, 4.6, 6.4)


def _dot_runs(painter, spans, dx, dy, diameter):
    """Paint the same circular stamp across exact contiguous centers in each row."""
    # Align the repeated tile near the first visible center, keeping the
    # transform small even on a deeply zoomed and panned stock surface.
    size = 64
    tile = G.QImage(size, size, G.QImage.Format_ARGB32_Premultiplied)
    tile.fill(Qt.transparent)
    feather = .5 / painter.device().devicePixelRatioF()
    radius = diameter * .5
    core = radius * .65
    edge = min(feather, core * .8)
    outer = min(radius + feather, dx * .5, dy * .5)
    brush = G.QRadialGradient(dx * .5, dy * .5, outer)
    brush.setColorAt(0., G.QColor(_FIRST))
    brush.setColorAt((core - edge) / outer, G.QColor(_FIRST))
    brush.setColorAt((core + edge) / outer, G.QColor(_EDGE))
    brush.setColorAt(1., G.QColor(Qt.transparent))
    stamp = G.QPainter(tile)
    try:
        stamp.scale(size / dx, size / dy)
        stamp.fillRect(Rect(0., 0., dx, dy), G.QBrush(brush))
    finally:
        stamp.end()
    pattern = G.QBrush(tile)
    pattern.setTransform(G.QTransform().translate(spans[0].x(), spans[0].y()).scale(dx / size, dy / size))
    painter.save()
    try:
        painter.setRenderHint(G.QPainter.Antialiasing, False)
        painter.setRenderHint(G.QPainter.SmoothPixmapTransform)
        painter.setPen(Qt.NoPen)
        painter.setBrush(pattern)
        painter.drawRects(spans)
    finally:
        painter.restore()


def _samples(painter, frame, offset, scale, bounds):
    if not frame.marks:
        return
    result = frame.result
    dx, dy = result.pitch_x * scale, result.pitch_y * scale
    x0 = offset[0] + result.stock.lo[0] * scale + dx * .5
    y0 = offset[1] - result.stock.lo[1] * scale - dy * .5
    left, top, right, bottom = bounds
    pitch = min(dx, dy)
    dot = min(6.4, max(1.5, pitch * .74))
    diamond = min(4.2, max(1.5, pitch * .46))
    half = diamond * _DIAGONAL
    columns = result.columns
    first, deeper = [], []
    # Dense fields otherwise pay for two antialiased round strokes per
    # sample. Never bridge a missing center, an intervening deeper cut or a
    # row boundary. Keep the point painter when the stamps overlap.
    rows = frame.first >= 512 and 2. <= pitch and max(dx, dy) <= 12
    last = -2
    for key, mark in zip(frame.ids, frame.marks, strict=True):
        row, col = divmod(key, columns)
        x, y = x0 + col * dx, y0 - row * dy
        if not (left <= x <= right and top <= y <= bottom):
            continue
        if mark == 1:
            if not rows:
                first.append(Point(x, y))
            elif col and last + 1 == key:
                first[-1].setRight(x + .5 * dx)
            else:
                first.append(Rect(x - .5 * dx, y - .5 * dy, dx, dy))
            last = key
        else:
            # Inverse rotation preserves each screen center for the batched outlines.
            deeper.append(Rect((x + y) * _DIAGONAL - half, (y - x) * _DIAGONAL - half,
                               2 * half, 2 * half))
    if first and rows:
        _dot_runs(painter, first, dx, dy, dot)
    elif first:
        dots = G.QPolygonF(first)
        _stroke(painter, painter.drawPoints, dots, _FIRST, dot * .65, dot)
    if deeper:
        painter.save()
        painter.rotate(45.)
        edge = min(2.6, diamond * .74)
        _stroke(painter, painter.drawRects, deeper, _DEEPER, edge * .51, edge)
        painter.restore()


def feed_image(view, frame, segment):
    """Rasterize one layer for the current camera, independently of stock."""
    ratio = view.devicePixelRatioF()
    image = G.QImage(view.size() * ratio, G.QImage.Format_ARGB32_Premultiplied)
    image.setDevicePixelRatio(ratio)
    image.fill(Qt.transparent)
    p = G.QPainter(image)
    try:
        p.setRenderHint(G.QPainter.Antialiasing)
        p.setClipRect(view.area)
        p.setBrush(Qt.NoBrush)
        scale = view.scale
        offset = view.origin.x() - view.mid[0] * scale, view.origin.y() + view.mid[1] * scale
        # Keep antialiased caps and glyphs at the margin within the painter clip.
        rect = view.area.adjusted(-7, -7, 7, 7)
        bounds = rect.left(), rect.top(), rect.right(), rect.bottom()
        _samples(p, frame, offset, scale, bounds)
        _centerline(p, segment.points, offset, scale, bounds)
    finally:
        p.end()
    return image

"""Inspect one assumed straight rapid against frozen temporary stock samples."""
from math import floor, log10, ulp
from threading import Event, Thread

from qcam_core import mill_rapid as rapid
from qcam_core.mill_study import MODES

from .design import INK, MATERIAL, MUTED
from .mill_controls import ContextLabel, stock_dimension
from .qt_compat import Qt, QtCore as C, QtGui as G, QtWidgets as W, Signal
from .setup_widgets import WorkspaceDialog, action, box, label, rule

Point = C.QPointF
Rect = C.QRectF
Color = G.QColor

# Mark codes are in the order of the immutable comparison bytes.
_MARKS = (
    ("×", "At floor", "empty", "#556c75"),
    ("•", "Face above", "above", "#76828a"),
    ("–", "Near equal", "near", "#236b70"),
    ("□", "Face below", "below", "#494093"),
    ("△", "Edge unresolved", "edge", "#805c33"),
)
_COUNT_ORDER = (3, 1, 2, 0, 4)
_NAMES = {kind: title for _, title, kind, _ in _MARKS}
_GUARDS = ("Near equal groups differences within ±10⁻⁹ mm. "
           "Edge unresolved uses a ±10⁻⁸ mm XY guard.")


def _number(value, signed=False):
    digits = ".6g" if 0 < abs(value) < .0001 else ".5f"
    sign = "+" if signed and value else ""
    return format(value or 0., sign + digits).replace("-", "−")


def _xyz(values, other=None):
    """Round ordinary labels, preserving any movement lost at that precision."""
    parts = []
    for axis, value in enumerate(values):
        shown = format(value, ".12g")
        if other is not None and value != other[axis] and shown == format(other[axis], ".12g"):
            shown = repr(float(value))
        parts.append(shown.replace("-", "−"))
    return "(" + ", ".join(parts) + ")"


def _compare(snapshot, token, deliver):
    result, issue = None, ""
    try:
        result = rapid.compare(snapshot, cancelled=token.is_set)
    except ValueError as exc:
        issue = str(exc)
    except Exception:
        issue = "The temporary sample heights could not be compared."
    if not token.is_set():
        try:
            deliver.emit(result, issue)
        except RuntimeError:
            pass  # The modal was destroyed while the worker was returning.


class RapidPlot(W.QWidget):
    picked = Signal(int)
    resized = Signal()

    def __init__(self, grid, event):
        super().__init__()
        self.grid = grid
        self.start, self.end = event.start_mm[:2], event.end_mm[:2]
        ax, ay = self.start
        bx, by = self.end
        diameter = grid.stock.diameter
        self.middle = ((ax + bx) / 2, (ay + by) / 2)
        margin = max(diameter * .15, max(abs(bx - ax), abs(by - ay)) * .04)
        self.fit = (abs(bx - ax) + diameter + 2 * margin,
                    abs(by - ay) + diameter + 2 * margin)
        # When a disk covers the entire entered region, framing its diameter
        # can compress thousands of centers into a few pixels. Keep both
        # endpoints visible and use the entered region for scale in that case.
        x0, y0, _ = grid.stock.lo
        x1, y1, _ = grid.stock.hi
        span = max(x1 - x0, y1 - y0)
        if (span < diameter and x0 <= ax <= x1 and x0 <= bx <= x1
                and y0 <= ay <= y1 and y0 <= by <= y1):
            self.middle = ((x0 + x1) / 2, (y0 + y1) / 2)
            self.fit = (x1 - x0 + .16 * span, y1 - y0 + .16 * span)
        self.result_data = self.pin = None
        self._paths = None
        self.setMinimumSize(310, 193)
        self.setAccessibleName("XY detail of the assumed straight rapid")

    def _frame(self):
        area = Rect(self.rect()).adjusted(12, 12, -12, -43)
        scale = min(area.width() / self.fit[0], area.height() / self.fit[1])
        return area, scale

    def _visible_bounds(self, area, scale):
        cx, cy = self.middle
        half_x, half_y = area.width() / (2 * scale), area.height() / (2 * scale)
        return cx - half_x, cy - half_y, cx + half_x, cy + half_y

    def _point(self, x, y, center, scale):
        return Point(center.x() + (x - self.middle[0]) * scale,
                     center.y() - (y - self.middle[1]) * scale)

    def coordinates(self, key):
        g = self.grid
        if type(key) is not int or not 0 <= key < g.columns * g.rows:
            raise ValueError("Sample outside the temporary stock grid.")
        row, col = divmod(key, g.columns)
        return g.stock.lo[0] + (col + .5) * g.pitch_x, g.stock.lo[1] + (row + .5) * g.pitch_y

    def point_for_key(self, key):
        """Map an exact center into the plot widget's logical coordinates."""
        area, scale = self._frame()
        return self._point(*self.coordinates(key), area.center(), scale)

    def shows_key(self, key):
        return self._frame()[0].contains(self.point_for_key(key))

    def set_result(self, result):
        self.result_data, self.pin = result, None
        self._paths = None
        self.update()

    def set_pin(self, key):
        self.pin = key
        self.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.resized.emit()

    def mousePressEvent(self, event):
        area, scale = self._frame()
        if event.button() != Qt.LeftButton or self.result_data is None or not area.contains(event.position()):
            return super().mousePressEvent(event)
        g = self.grid
        origin = self._point(g.stock.lo[0], g.stock.lo[1], area.center(), scale)
        # Convert in screen space, retaining a roundoff margin so an exact
        # internal boundary belongs to the cell on its higher-index side.
        x, y = event.position().x() - origin.x(), origin.y() - event.position().y()
        column = self._cell(x, origin.x(), g.pitch_x * scale, g.columns)
        row = self._cell(y, origin.y(), g.pitch_y * scale, g.rows)
        if column is not None and row is not None:
            self.picked.emit(row * g.columns + column)
            event.accept()

    @staticmethod
    def _cell(distance, origin, step, count):
        at = distance / step
        boundary = round(at)
        if abs(at - boundary) <= 4 * ulp(max(abs(origin), abs(distance), 1.)) / step:
            at = boundary
        return min(count - 1, floor(at)) if 0 <= at <= count else None

    def _stock(self, painter, area, scale, center):
        l, b, r, t = self._visible_bounds(area, scale)
        x0, y0, _ = self.grid.stock.lo
        x1, y1, _ = self.grid.stock.hi
        low_x, high_x = max(l, x0), min(r, x1)
        low_y, high_y = max(b, y0), min(t, y1)
        if low_x >= high_x or low_y >= high_y:
            return "Entered stock outside this detail"

        nw = self._point(low_x, high_y, center, scale)
        se = self._point(high_x, low_y, center, scale)
        painter.fillRect(Rect(nw, se), Color("#f9fcfb"))
        painter.setPen(G.QPen(Color("#91a6a7"), 1))
        if x0 == low_x:
            painter.drawLine(nw, Point(nw.x(), se.y()))
        if x1 == high_x:
            painter.drawLine(Point(se.x(), nw.y()), se)
        if y0 == low_y:
            painter.drawLine(Point(nw.x(), se.y()), se)
        if y1 == high_y:
            painter.drawLine(nw, Point(se.x(), nw.y()))
        return ("Full stock bounds in detail" if (low_x, low_y, high_x, high_y) == (x0, y0, x1, y1)
                else "Stock extends beyond detail")

    def _endpoints(self, painter, center, scale):
        a, b = self._point(*self.start, center, scale), self._point(*self.end, center, scale)
        painter.setPen(G.QPen(Color(MATERIAL.primary), 1))
        if self.start == self.end:
            painter.drawEllipse(a, 5, 5)
            painter.drawLine(a + Point(-3, 0), a + Point(3, 0))
            return
        painter.setPen(G.QPen(Color(MATERIAL.primary), 1, Qt.DashLine))
        painter.drawLine(a, b)
        painter.setPen(G.QPen(Color(MATERIAL.primary), 1.4))
        painter.drawEllipse(a, 4, 4)
        painter.setBrush(Color(MATERIAL.primary))
        painter.drawRect(Rect(b - Point(3, 3), b + Point(3, 3)))
        painter.setBrush(Qt.NoBrush)
        # Label the shapes in the XYZ row above the plot. Text drawn beside
        # the two points can be clipped or hidden by a dense sample field.

    def _mark_paths(self, center, scale, pitch):
        result = self.result_data
        paths = [G.QPainterPath() for _ in _MARKS]
        g = self.grid
        x0, y0, _ = g.stock.lo
        s = max(.45, min(3.1, .29 * pitch))
        for key, mark in zip(result.ids, result.marks):
            row, col = divmod(key, g.columns)
            point = self._point(x0 + (col + .5) * g.pitch_x, y0 + (row + .5) * g.pitch_y,
                                center, scale)
            x, y = point.x(), point.y()
            path = paths[mark - 1]
            if mark == 4:
                path.addRect(x - s, y - s, 2 * s, 2 * s)
            elif mark == 5:
                path.moveTo(x, y - s)
                path.lineTo(x + s, y + s)
                path.lineTo(x - s, y + s)
                path.closeSubpath()
            elif mark == 1:
                path.moveTo(x - s, y - s)
                path.lineTo(x + s, y + s)
                path.moveTo(x - s, y + s)
                path.lineTo(x + s, y - s)
            else:
                size = s if mark == 3 else .3
                path.moveTo(x - size, y)
                path.lineTo(x + size, y)
        return paths

    def _draw_marks(self, painter, center, scale):
        result = self.result_data
        if result is None or result.ids is None:
            return
        pitch = min(self.grid.pitch_x, self.grid.pitch_y) * scale
        # Cache only the current logical projection. Moving the pin changes
        # no centers. Qt still rasterizes each stroke at the current DPI.
        frame = (center.x(), center.y(), scale)
        if self._paths is None or self._paths[0] != frame:
            self._paths = frame, self._mark_paths(center, scale, pitch)
        paths = self._paths[1]
        # Mark the lower faces last so the squares read over the segment and the
        # neighboring gray dots when the screen compresses a dense grid.
        for index in (1, 0, 2, 4, 3):
            # A near-equal tick can span just a pixel on a dense figure.
            # Keep the short horizontal stroke crisp at that resolution.
            pixel_tick = index == 2 and pitch < 3.
            width = 1. if pixel_tick else 1.6 if index in (1, 3) else 1.15
            if pixel_tick:
                painter.setRenderHint(G.QPainter.Antialiasing, False)
            painter.setPen(G.QPen(Color(_MARKS[index][3]), width, Qt.SolidLine, Qt.RoundCap))
            painter.drawPath(paths[index])
            if pixel_tick:
                painter.setRenderHint(G.QPainter.Antialiasing)

    def _draw_pin(self, painter, area):
        if self.pin is None:
            return
        point = self.point_for_key(self.pin)
        if not area.contains(point):
            return
        for ink, width in (("#ffffff", 3.5), (INK, 1.6)):
            painter.setPen(G.QPen(Color(ink), width))
            for x, y in ((-1, -1), (-1, 1), (1, -1), (1, 1)):
                outer = point + Point(x * 7, y * 7)
                painter.drawLine(outer, point + Point(x * 3, y * 7))
                painter.drawLine(outer, point + Point(x * 7, y * 3))

    @staticmethod
    def _ruler(painter, area, scale, crop):
        y = area.bottom() + 20
        x = area.left() + 7
        painter.setPen(G.QPen(Color(MUTED), 1))
        painter.drawLine(Point(x, y), Point(x + 21, y))
        painter.drawLine(Point(x, y), Point(x, y - 12))
        painter.drawLine(Point(x + 21, y), Point(x + 17, y - 3))
        painter.drawLine(Point(x, y - 12), Point(x - 3, y - 8))
        painter.drawText(Point(x + 24, y + 4), "X")
        painter.drawText(Point(x + 4, y - 9), "Y")

        upper = 76 / scale
        decade = 10. ** floor(log10(upper))
        span = max((factor * decade for factor in (1., 2., 5.) if factor * decade <= upper),
                   default=.5 * decade)
        end = area.right() - 4
        start = end - span * scale
        painter.drawLine(Point(start, y), Point(end, y))
        for tick in (start, end):
            painter.drawLine(Point(tick, y - 4), Point(tick, y + 4))
        text = f"{span:g} mm"
        painter.drawText(Point(end - painter.fontMetrics().horizontalAdvance(text), y + 17), text)
        painter.drawText(Rect(x + 45, y - 16, start - x - 56, 30),
                         Qt.AlignVCenter | Qt.TextWordWrap, crop)

    def paintEvent(self, event):
        area, scale = self._frame()
        center = area.center()
        painter = G.QPainter(self)
        try:
            painter.setRenderHint(G.QPainter.Antialiasing)
            painter.fillRect(self.rect(), Color("#edf2f3"))
            painter.fillRect(area, Color("#e4ecee"))
            painter.setClipRect(area)
            crop = self._stock(painter, area, scale, center)
            self._draw_marks(painter, center, scale)
            self._endpoints(painter, center, scale)
            self._draw_pin(painter, area)
            painter.setClipping(False)
            painter.setPen(G.QPen(Color("#b2c1c4"), 1))
            painter.drawRect(area)
            self._ruler(painter, area, scale, crop)
        finally:
            painter.end()


class RapidDialog(WorkspaceDialog):
    _finished = Signal(object, str)

    def __init__(self, owner, study, preview, index, document, *, snapshot, issue, current):
        super().__init__(owner)
        self.setWindowTitle("Compare rapid")
        self.setObjectName("rapidComparison")
        self.setWindowModality(Qt.WindowModal)
        self.setStyleSheet(MATERIAL.style("""
            QDialog#rapidComparison QPushButton#line:focus,
            QDialog#rapidComparison QSpinBox:focus {border:1px solid $focus}
            QDialog#rapidComparison QLabel#result {color:$result}
        """))
        self.resize(min(1050 if owner.width() >= 1280 else 860, owner.width() - 40),
                    min(660 if owner.height() >= 820 else 550, owner.height() - 47))
        self._current = current
        self._snapshot = snapshot
        self._cancel = Event()
        self._started = False
        self._edited = False
        self._sample = None
        self.invalidated = False
        self.result_data = None
        self._finished.connect(self._received, Qt.QueuedConnection)

        col = box(self, margins=(17, 12, 17, 12), spacing=7)
        head = box(horizontal=True, spacing=11)
        head.addWidget(label("Compare rapid", "big"))
        head.addWidget(label("Temporary stock", "result"))
        head.addStretch()
        col.addLayout(head)

        review = study.working.review
        event = review.events[index]
        context = box(horizontal=True)
        name = ContextLabel(document, "muted", Qt.ElideRight)
        name.setAccessibleName(document)
        name.setToolTip(document)
        context.addWidget(name, 1)
        context.addWidget(label(f"Working rev {review.revision}  ·  {review.sha256[:10]}  ·  "
                                f"{MODES[study.mode][0]}", "muted"))
        col.addLayout(context)
        identity = (f"Event {index + 1:,} / {len(review.events):,}  ·  Line {event.line:,}  ·  "
                    f"Visit {event.occurrence:,}  ·  Leg {event.leg:,}")
        col.addWidget(label(identity, "heading", True))
        col.addWidget(label("Straight segment assumed · Flat disk · Sample centers only"))
        col.addWidget(label("Actual rapid path unknown. Stock is unchanged. Contact and clearance unassessed.",
                            "muted", True))
        a, b = event.start_mm, event.end_mm
        first, last = ("⊖ Shared XY  ·  Start", "End") if a[:2] == b[:2] else ("○ Start", "■ End")
        coordinates = label(f"{first} {_xyz(a, b)}  ·  {last} {_xyz(b, a)} mm", "muted", True)
        coordinates.setAccessibleName(f"Start {a} mm. End {b} mm.")
        coordinates.setToolTip(coordinates.accessibleName())
        col.addWidget(coordinates)

        grid = preview.removal
        stock = preview.setup
        basis = "straight + interpolated XY feeds" if stock.interpolate_xy else "straight feeds"
        col.addWidget(label(f"Prior heights from {basis}  ·  Ø{stock_dimension(stock.diameter)} mm  ·  "
                            f"XY spacing {grid.pitch_x:.8g} × {grid.pitch_y:.8g} mm  ·  "
                            f"{grid.columns:,} × {grid.rows:,} grid", "muted", True))
        bounds = " to ".join("(" + ", ".join(map(stock_dimension, corner)) + ")"
                             for corner in (stock.lo, stock.hi))
        col.addWidget(label(f"Entered XYZ bounds {bounds} mm", "muted", True))

        body = box(horizontal=True, spacing=13)
        self.plot = RapidPlot(grid, event)
        self.plot.picked.connect(self._pick)
        self.plot.resized.connect(self._show_reading)
        body.addWidget(self.plot, 5)
        body.addWidget(rule(True))
        side = W.QWidget()
        side.setMinimumWidth(276)
        side.setMaximumWidth(361)
        panel = self._measurements = box(side, spacing=6)
        self.summary = label("", "", True)
        self.summary.setToolTip(_GUARDS)
        panel.addWidget(self.summary)
        panel.addWidget(rule())

        selector = box(horizontal=True)
        title = label("Sample ID")
        self.key = W.QSpinBox()
        self.key.setAccessibleName("Sample ID")
        self.key.setAccessibleDescription("Zero-based sample center in row order")
        self.key.setRange(0, grid.columns * grid.rows - 1)
        self.key.setKeyboardTracking(False)
        self.key.setEnabled(False)
        self.key.setMinimumWidth(110)
        self.key.lineEdit().setPlaceholderText("Choose ID")
        self.key.lineEdit().clear()
        title.setBuddy(self.key)
        self.key.valueChanged.connect(self._select)
        self.key.lineEdit().textEdited.connect(self._key_edited)
        self.key.editingFinished.connect(self._commit_key)
        selector.addWidget(title)
        selector.addWidget(self.key, 1)
        panel.addLayout(selector)
        self.reading = label("", "", True)
        self.reading.setTextInteractionFlags(Qt.TextSelectableByMouse)
        panel.addWidget(self.reading)
        panel.addStretch()
        body.addWidget(side, 3)
        col.addLayout(body, 1)

        footer = box(horizontal=True, spacing=12)
        self.notice = label("", "muted", True)
        footer.addWidget(self.notice, 1)
        self.close_button = action("Cancel" if snapshot is not None else "Close", self.reject, "line")
        self.close_button.setMinimumWidth(75)
        footer.addWidget(self.close_button)
        col.addWidget(rule())
        col.addLayout(footer)
        self.setTabOrder(self.key, self.close_button)
        self._write(self.notice, issue or "Comparing sampled heights…")
        self.close_button.setFocus()

    @staticmethod
    def _write(label, text, accessible=None):
        label.setText(text)
        label.setAccessibleName(text if accessible is None else accessible)

    def showEvent(self, event):
        super().showEvent(event)
        if self._snapshot is not None and not self._started:
            self._started = True
            C.QTimer.singleShot(0, self._start)

    def _start(self):
        if self._cancel.is_set():
            return
        if not self._current(self):
            self.invalidate()
            return
        try:
            Thread(target=_compare, args=(self._snapshot, self._cancel, self._finished),
                   name="Compare temporary Mill rapid", daemon=True).start()
        except RuntimeError:
            self._received(None, "The rapid comparison worker could not start.")

    def _received(self, result, issue):
        if self._cancel.is_set():
            return
        if not self._current(self):
            self.invalidate()
            return
        self.close_button.setText("Close")
        self.close_button.setAccessibleName("Close")
        if type(result) is not rapid.Comparison or result.snapshot is not self._snapshot:
            self._snapshot = None
            self._write(self.notice, issue or "Sample comparison unavailable.")
            return
        self.result_data = result
        self._snapshot = None
        self.plot.set_result(result)
        total = f"{result.count:,} sample center" + ("" if result.count == 1 else "s")
        visible = [total]
        accessible = [total]
        for at in _COUNT_ORDER:
            symbol, title, kind, _ = _MARKS[at]
            count = getattr(result, kind)
            visible.append(f"{symbol}  {title}   {count:,}")
            accessible.append(f"{title} {count:,}")
        self._write(self.summary, "\n".join(visible), ". ".join(accessible))
        if result.count == 0:
            notice = "No sample centers in range. Choose a Sample ID to inspect an outside center."
        elif result.ids is None:
            notice = (f"Marks hidden above {rapid.MARK_LIMIT:,} centers. Choose a Sample ID. "
                      + _GUARDS)
        else:
            notice = _GUARDS
        self._write(self.notice, notice)
        self.key.setEnabled(True)
        if result.focus_key is None:
            self.key.lineEdit().clear()
            self._write(self.reading, "Choose a sample center.")
        else:
            self._pick(result.focus_key)
        self._refresh_measurements()
        self.key.setFocus()
        self.key.selectAll()

    def _refresh_measurements(self):
        # The result and the pin can change in the same event as a grab or
        # resize. Reflow the parent and the side panel before returning.
        self.layout().activate()
        self._measurements.invalidate()
        self._measurements.activate()

    def _key_edited(self, _text):
        self._edited = True

    def _commit_key(self):
        if self._edited:
            self._edited = False
            if self.key.hasAcceptableInput():
                self._select(self.key.value())

    def _pick(self, key):
        if self.key.value() != key:
            self.key.setValue(key)
        else:
            self.key.lineEdit().setText(str(key))
            self._select(key)

    def _select(self, key):
        if self.result_data is None:
            return
        if not self._current(self):
            self.invalidate()
            return
        try:
            self._sample = self.result_data.sample(key)
        except ValueError as exc:
            self._sample = None
            self.plot.set_pin(None)
            self._write(self.reading, str(exc))
            return
        self.plot.set_pin(key)
        self._show_reading()
        self._refresh_measurements()

    def _show_reading(self):
        sample = self._sample
        if sample is None:
            return
        x, y = self.plot.coordinates(sample.key)
        lines = [f"X {_number(x)}  ·  Y {_number(y)} mm",
                 f"Prior Z  {_number(sample.prior_z)} mm"]
        if sample.kind == "outside":
            lines.append("Outside assumed XY disk range.")
        elif sample.kind == "edge":
            lines.append("Edge unresolved. The closest XY distance is within the numerical guard.")
        else:
            lines.append("Already at floor" if sample.kind == "empty" else _NAMES[sample.kind])
            lines.append(f"Entry {_number(sample.entry)}  ·  Exit {_number(sample.exit)}")
            lines.append(f"Fraction at minimum  {_number(sample.minimum_t)}")
            lines.append(f"Lowest face Z  {_number(sample.face_z)} mm")
            if sample.delta_z is not None:
                lines.append(f"Face − prior  {_number(sample.delta_z, signed=True)} mm")
            floor_z = self.plot.grid.stock.lo[2]
            if sample.face_z < floor_z:
                lines.append(f"Face below entered floor ({_number(floor_z)} mm).")
        if not self.plot.shows_key(sample.key):
            lines.append("Selected pin is outside this XY detail.")
        self._write(self.reading, "\n".join(lines))

    def discard(self):
        self._cancel.set()
        self._sample = self._snapshot = self.result_data = None
        self.plot.set_result(None)

    def invalidate(self):
        self.invalidated = True
        self.discard()
        W.QDialog.done(self, W.QDialog.Rejected)

    def done(self, result):
        self.discard()
        super().done(result)

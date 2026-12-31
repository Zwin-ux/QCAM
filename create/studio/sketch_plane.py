"""Pointer-driven XY drafting on Plate paper, with a world-space geometry output."""

from copy import deepcopy
from math import atan2, ceil, copysign, cos, degrees, floor, hypot, isfinite, log10, radians, sin

from PySide6 import QtCore as C, QtGui as G, QtWidgets as W
from PySide6.QtCore import Qt

from design_plan import Invalid, MAX_VERTICES, MIN_MM, instances
from studio.controls import BLUE, BORDER, INK, MUTED


P = C.QPointF
R = C.QRectF
_PAPER = "#f6f8fc"
_MAJOR = "#d6e0ed"
_MINOR = "#e9eef6"
_REFERENCE = "#40516a"
_AXIS_X = "#b96b72"
_AXIS_Y = "#599283"
_LEFT, _TOP = 39, 25
_SLOT_WIDTH = 8.0
_TOOL_NAMES = {"select", "rectangle", "circle", "slot", "polygon"}
_EPS = 1e-7
_DRAG_PX = 5
_CLOSE_PX = 9


def _number(value):
    rounded = round(value, 3) or 0.0
    return f"{rounded:.3f}".rstrip("0").rstrip(".")


def _font(size, weight=G.QFont.Weight.Medium):
    font = G.QFont()
    font.setPixelSize(size)
    font.setWeight(weight)
    return font


def _pen(color, width=1.0, style=Qt.PenStyle.SolidLine):
    return G.QPen(G.QColor(color), width, style, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)


def _profile_geometry(feature):
    """Take the controller's geometry fields without its operation or pattern metadata."""
    shape = feature["shape"]
    if shape == "polygon":
        return {"shape": shape, "points": [list(point) for point in feature["points"]]}
    keys = {
        "rectangle": ("x", "y", "width", "height", "radius", "angle"),
        "circle": ("x", "y", "diameter"),
        "slot": ("x", "y", "length", "width", "angle"),
    }[shape]
    return {"shape": shape, **{key: feature[key] for key in keys}}


def _path(feature):
    path = G.QPainterPath()
    try:
        profile = _profile_geometry(feature)
        shape = profile["shape"]
        if shape == "polygon":
            points = profile["points"]
            if not 3 <= len(points) <= MAX_VERTICES or not all(
                isfinite(x) and isfinite(y) for x, y in points
            ):
                return path
            path.addPolygon(G.QPolygonF([P(x, y) for x, y in points]))
            path.closeSubpath()
            return path
        if not all(isfinite(value) for key, value in profile.items() if key != "shape"):
            return path
        x, y = profile["x"], profile["y"]
        if shape == "circle":
            radius = profile["diameter"] / 2
            if radius > 0:
                path.addEllipse(P(x, y), radius, radius)
            return path
        if shape == "rectangle":
            width, height, radius = profile["width"], profile["height"], profile["radius"]
            radius = min(max(0.0, radius), min(width, height) / 2)
        else:
            width, height = profile["length"], profile["width"]
            if width < height:
                return path
            radius = height / 2
        if min(width, height) <= 0:
            return path
        rect = R(-width / 2, -height / 2, width, height)
        if radius:
            path.addRoundedRect(rect, radius, radius)
        else:
            path.addRect(rect)
        pose = G.QTransform()
        pose.translate(x, y)
        pose.rotate(profile["angle"])
        return pose.map(path)
    except (KeyError, TypeError, ValueError, OverflowError):
        return path


def _outlines(profile):
    """Re-use normalized plan instances. Keep an uncommitted malformed draft recoverable."""
    if not isinstance(profile, dict):
        return ()
    features = (profile,)
    if profile.get("pattern") is not None:
        try:
            features = instances(profile)
        except (Invalid, KeyError, TypeError, OverflowError):
            pass
    return tuple(path for feature in features if not (path := _path(feature)).isEmpty())


def _moved_profile(profile, delta):
    shape = _profile_geometry(profile)
    dx, dy = delta.x(), delta.y()
    if shape["shape"] == "polygon":
        shape["points"] = [[round(x + dx, 9), round(y + dy, 9)] for x, y in shape["points"]]
    else:
        shape["x"], shape["y"] = round(shape["x"] + dx, 9), round(shape["y"] + dy, 9)
    return shape


class SketchPlane(W.QWidget):
    """An orthographic drawing surface independent of the three-dimensional view.

    Drawing and selected-seed moves emit only geometry. The controller owns
    feature operations, pattern parameters, acceptance and the undo history.
    """

    drawn = C.Signal(object)
    moved = C.Signal(str)
    cancelled = C.Signal()
    picked = C.Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("sketchPlane")
        self.setMinimumSize(260, 215)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.setAccessibleName("XY sketch plane")
        self.setAccessibleDescription(
            "Draw with a drag or two clicks. Polygon vertices are placed with clicks. "
            "Enter finishes a polygon, Escape cancels, and Home fits the drawing. "
            "Use the mouse wheel to zoom and middle button or Space drag to pan."
        )
        self._features = ()
        self._paths = ()
        self._selected = -1
        self._numeric = None
        self._numeric_paths = ()
        self._blocked = False
        self._name = "select"
        self._center = P()
        self._zoom = 1.0
        self._snap = 1.0
        self._hover = self._cursor = self._anchor = None
        self._vertices = []
        self._gesture = None
        self._space = False
        self._last_status = ""
        self._set_cursor()

    def set_profiles(self, features: list, selected: int = -1) -> None:
        """Show the current plan. Selection refers to the original feature order."""
        items = tuple(deepcopy(features))
        selected = selected if type(selected) is int and 0 <= selected < len(items) else -1
        if items != self._features or selected != self._selected:
            self._clear_gesture()
            self._features, self._selected = items, selected
            self._paths = tuple(_outlines(item) for item in items)
            self.update()

    def draft(self, profile_or_none, *, invalid=False):
        """Overlay the numerical draft while retaining the original for comparison."""
        self._blocked = invalid
        self._numeric = deepcopy(profile_or_none)
        self._numeric_paths = _outlines(self._numeric)
        self.update()

    def tool(self, name: str) -> None:
        if name not in _TOOL_NAMES:
            raise ValueError("Choose Select, Rectangle, Circle, Slot or Polygon.")
        self._name = name
        self._clear_gesture()
        self._set_cursor()
        self._refresh_pointer()

    def snap(self, mm):
        if type(mm) not in (int, float) or not isfinite(mm) or not 0 <= mm <= 500:
            raise ValueError("Choose a finite snap spacing from 0 to 500 mm.")
        self._snap = float(mm)
        self._refresh_pointer()

    def point(self, x: float, y: float) -> C.QPoint:
        """Map an XY point in millimetres to its current widget pixel."""
        return self._transform().map(P(x, y)).toPoint()

    def fit(self) -> None:
        paths = [path for group in self._paths for path in group]
        paths.extend(self._numeric_paths)
        if not paths:
            self._center, self._zoom = P(), 1.0
        else:
            bounds = paths[0].boundingRect()
            for path in paths[1:]:
                bounds = bounds.united(path.boundingRect())
            self._center = bounds.center()
            paper = self._paper()
            scale = min(
                max(10.0, paper.width() - 115) / max(28.0, bounds.width()),
                max(10.0, paper.height() - 95) / max(22.0, bounds.height()),
            )
            self._zoom = self._limited_zoom(scale / self._base_scale())
        self._refresh_pointer()

    @staticmethod
    def _limited_zoom(zoom):
        return max(0.06, min(32.0, zoom))

    def _paper(self):
        return R(_LEFT, _TOP, max(1, self.width() - _LEFT), max(1, self.height() - _TOP))

    def _base_scale(self):
        paper = self._paper()
        return max(0.01, min(paper.width() / 215, paper.height() / 152))

    def _scale(self):
        return self._base_scale() * self._zoom

    def _transform(self):
        pivot, scale = self._paper().center(), self._scale()
        result = G.QTransform()
        result.translate(pivot.x(), pivot.y())
        result.scale(scale, -scale)
        result.translate(-self._center.x(), -self._center.y())
        return result

    def _world(self, point, snapped=False):
        pivot, scale = self._paper().center(), self._scale()
        x = self._center.x() + (point.x() - pivot.x()) / scale
        y = self._center.y() - (point.y() - pivot.y()) / scale
        if snapped and self._snap >= 1e-9:
            step = self._snap
            x, y = (copysign(floor(abs(value) / step + 0.5) * step, value) for value in (x, y))
        return P(round(x, 9) or 0.0, round(y, 9) or 0.0)

    def _refresh_pointer(self):
        self._hover = self._world(self._cursor, True) if self._cursor is not None else None
        self._status()
        self.update()

    def _say(self, message):
        if message != self._last_status:
            self._last_status = message
            self.moved.emit(message)

    def _status(self):
        if self._hover is not None:
            x, y = self._hover.x(), self._hover.y()
            self._say(f"X {_number(x)}  ·  Y {_number(y)} mm")
        else:
            self._say("")

    def _clear_gesture(self):
        self._gesture = self._anchor = None
        self._vertices.clear()

    def _set_cursor(self):
        if self._gesture and self._gesture[0] in ("pan", "move"):
            cursor = Qt.CursorShape.ClosedHandCursor
        elif self._space:
            cursor = Qt.CursorShape.OpenHandCursor
        elif self._name == "select":
            cursor = Qt.CursorShape.ArrowCursor
        else:
            cursor = Qt.CursorShape.CrossCursor
        self.setCursor(cursor)

    def _outline_at(self, screen, index, seed_only=False):
        group = self._numeric_paths if index is None else self._paths[index]
        paths = group[:1] if seed_only else group
        transform = self._transform()
        stroker = G.QPainterPathStroker()
        stroker.setWidth(11.0)
        for path in paths:
            mapped = transform.map(path)
            if mapped.contains(screen) or stroker.createStroke(mapped).contains(screen):
                return True
        return False

    def _pick(self, screen):
        return next((i for i in reversed(range(len(self._paths))) if self._outline_at(screen, i)), -1)

    def _drag_shape(self, point):
        if self._anchor is None or point is None:
            return None
        a, b = self._anchor, point
        dx, dy = b.x() - a.x(), b.y() - a.y()
        value = {"shape": self._name, "x": round((a.x() + b.x()) / 2, 9), "y": round((a.y() + b.y()) / 2, 9)}
        if self._name == "rectangle" and min(abs(dx), abs(dy)) >= MIN_MM - _EPS:
            return dict(value, width=round(abs(dx), 9), height=round(abs(dy), 9), radius=0.0, angle=0.0)
        distance = hypot(dx, dy)
        if self._name == "circle" and 2 * distance >= MIN_MM - _EPS:
            return dict(value, x=a.x(), y=a.y(), diameter=round(2 * distance, 9))
        if self._name == "slot" and distance >= MIN_MM - _EPS:
            return dict(
                value,
                length=round(distance + _SLOT_WIDTH, 9),
                width=_SLOT_WIDTH,
                angle=round(degrees(atan2(dy, dx)) % 360, 9) % 360,
            )
        return None

    def _move_delta(self):
        if not self._gesture or self._gesture[0] != "move" or self._hover is None:
            return None
        delta = self._hover - self._gesture[2]
        return delta if hypot(delta.x(), delta.y()) >= _EPS else None

    def _move_outlines(self, delta):
        paths = self._gesture[4]
        pattern = self._gesture[3].get("pattern")
        if pattern and pattern.get("kind") == "radial":
            # Cached valid outlines have the same rotation order as design_plan.
            moved = []
            for index, path in enumerate(paths):
                angle = radians(index * 360.0 / pattern["count"])
                c, s = cos(angle), sin(angle)
                moved.append(path.translated(c * delta.x() - s * delta.y(), s * delta.x() + c * delta.y()))
            return tuple(moved)
        return tuple(path.translated(delta) for path in paths)

    def _commit(self, geometry, feature=None):
        request = {"op": "through"} if feature is None else dict(feature)
        try:
            geometry = _profile_geometry(instances({**request, **geometry})[0])
        except Invalid as error:
            self._say(str(error))
            self.update()
            return False
        self._clear_gesture()
        self._set_cursor()
        self.update()
        self.drawn.emit(geometry)
        return True

    def _closes(self, screen, point):
        if len(self._vertices) < 3:
            return False
        first = self._vertices[0]
        # Distinct snaps remain distinct even when the user is zoomed out.
        if self._snap >= 1e-9:
            return point == first
        anchored = self._transform().map(first)
        return hypot(screen.x() - anchored.x(), screen.y() - anchored.y()) <= _CLOSE_PX

    def _finish_polygon(self):
        points = [[point.x(), point.y()] for point in self._vertices]
        self._commit({"shape": "polygon", "points": points})

    def _polygon_click(self, screen, point, finish=False):
        if self._closes(screen, point):
            self._finish_polygon()
        else:
            if (not self._vertices or self._vertices[-1] != point) and len(self._vertices) < MAX_VERTICES:
                self._vertices.append(point)
            if finish:
                self._finish_polygon()
            elif len(self._vertices) == MAX_VERTICES:
                self._say(f"{MAX_VERTICES} vertices. Press Enter to finish.")
        self.update()

    def mousePressEvent(self, event):
        screen = event.position()
        if not self._paper().contains(screen):
            super().mousePressEvent(event)
            return
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        self._cursor, self._hover = screen, self._world(screen, True)
        button = event.button()
        if button in (Qt.MouseButton.MiddleButton, Qt.MouseButton.RightButton) or (
            button == Qt.MouseButton.LeftButton and self._space
        ):
            self._gesture = ("pan", screen, P(self._center), button)
        elif button != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        elif self._name == "polygon":
            self._gesture = ("vertex", screen)
        elif self._name == "select" and (self._blocked or self._numeric is not None):
            # While dimensions are being edited, the blue draft owns the drag.
            # Committed geometry is shown only as a reference.
            if not self._blocked and self._outline_at(screen, None, seed_only=True):
                self._gesture = ("move", screen, self._hover, self._numeric, self._numeric_paths)
            else:
                self._gesture = None
        elif self._name == "select":
            hit = self._pick(screen)
            if hit >= 0 and hit == self._selected and self._outline_at(screen, hit, seed_only=True):
                self._gesture = ("move", screen, self._hover, self._features[hit], self._paths[hit])
            else:
                self._gesture = ("pick", screen, hit)
        else:
            finishing = self._anchor is not None
            if not finishing:
                self._anchor = self._hover
            self._gesture = ("finish" if finishing else "start", screen)
        self._set_cursor()
        self._status()
        self.update()
        event.accept()

    def _pan_to(self, screen):
        _, start, center, _ = self._gesture
        offset = screen - start
        scale = self._scale()
        self._center = P(center.x() - offset.x() / scale, center.y() + offset.y() / scale)

    def mouseMoveEvent(self, event):
        screen = event.position()
        if self._gesture and self._gesture[0] == "pan":
            self._pan_to(screen)
        self._cursor = screen if self._gesture or self._paper().contains(screen) else None
        self._refresh_pointer()
        if self._cursor is not None:
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        gesture = self._gesture
        if not gesture:
            super().mouseReleaseEvent(event)
            return
        kind, start = gesture[:2]
        button = gesture[3] if kind == "pan" else Qt.MouseButton.LeftButton
        if event.button() != button:
            super().mouseReleaseEvent(event)
            return
        screen = event.position()
        if kind == "pan":
            self._pan_to(screen)
        on_paper = self._paper().contains(screen)
        self._cursor = screen if on_paper else None
        self._hover = self._world(screen, True) if on_paper else None
        distance = hypot(screen.x() - start.x(), screen.y() - start.y())
        if kind == "move" and on_paper and distance >= _DRAG_PX and (delta := self._move_delta()) is not None:
            self._gesture = None
            self._set_cursor()
            self._commit(_moved_profile(gesture[3], delta), gesture[3])
        else:
            self._gesture = None
            self._set_cursor()
            if on_paper and kind == "vertex" and distance < _DRAG_PX:
                self._polygon_click(screen, self._hover)
            elif on_paper and kind == "pick" and distance < _DRAG_PX:
                self.picked.emit(gesture[2])
            elif on_paper and (kind == "finish" or kind == "start" and distance >= _DRAG_PX):
                geometry = self._drag_shape(self._hover)
                if geometry:
                    self._commit(geometry)
                else:
                    self._say("Continue to a different point to define the profile.")
            self.update()
        event.accept()

    def mouseDoubleClickEvent(self, event):
        if (
            self._name == "polygon"
            and event.button() == Qt.MouseButton.LeftButton
            and self._paper().contains(event.position())
        ):
            self._gesture = None
            self._cursor = event.position()
            self._hover = self._world(self._cursor, True)
            self._polygon_click(self._cursor, self._hover, finish=True)
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def leaveEvent(self, event):
        if not self._gesture:
            self._cursor = self._hover = None
            self._status()
            self.update()
        super().leaveEvent(event)

    def _zoom_at(self, factor, screen):
        anchor = self._world(screen)
        self._zoom = self._limited_zoom(self._zoom * factor)
        self._center = self._center + anchor - self._world(screen)
        self._refresh_pointer()

    def wheelEvent(self, event):
        screen = event.position()
        if not self._paper().contains(screen):
            super().wheelEvent(event)
            return
        degrees_y = event.angleDelta().y()
        pixels_y = event.pixelDelta().y()
        delta = degrees_y / 120 if degrees_y else pixels_y / 48
        if delta:
            self._cursor = screen
            self._zoom_at(1.2 ** max(-3, min(3, delta)), screen)
            event.accept()
        else:
            super().wheelEvent(event)

    def keyPressEvent(self, event):
        if event.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.MetaModifier):
            # The workspace owns undo, redo and save.
            super().keyPressEvent(event)
            return
        key = event.key()
        if key == Qt.Key.Key_Escape:
            self._space = False
            self._clear_gesture()
            self._set_cursor()
            self._refresh_pointer()
            self.cancelled.emit()
        elif key == Qt.Key.Key_Space:
            self._space = True
            self._set_cursor()
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self._name == "polygon":
            self._finish_polygon()
        elif key == Qt.Key.Key_Backspace and self._name == "polygon" and self._vertices:
            self._vertices.pop()
            self.update()
        elif key == Qt.Key.Key_Home:
            self.fit()
        elif key in (Qt.Key.Key_Plus, Qt.Key.Key_Equal, Qt.Key.Key_Minus):
            self._zoom_at(1 / 1.2 if key == Qt.Key.Key_Minus else 1.2, self._paper().center())
        else:
            super().keyPressEvent(event)
            return
        event.accept()

    def keyReleaseEvent(self, event):
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            self._space = False
            self._set_cursor()
            event.accept()
        else:
            super().keyReleaseEvent(event)

    def focusOutEvent(self, event):
        self._space = False
        if self._gesture:
            self._gesture = None
        self._set_cursor()
        super().focusOutEvent(event)

    def _grid(self, painter, paper, transform):
        scale = self._scale()
        target = 60.0 / scale
        order = 10 ** floor(log10(target))
        major = next(value * order for value in (1, 2, 5, 10) if value * order >= target)
        minor = major / 5.0
        lower = self._world(paper.bottomLeft())
        upper = self._world(paper.topRight())
        ticks_x, ticks_y = [], []
        origin = transform.map(P(0, 0))
        painter.save()
        painter.setClipRect(paper)
        for axis, (lo, hi) in enumerate(((lower.x(), upper.x()), (lower.y(), upper.y()))):
            for index in range(ceil(lo / minor - _EPS), floor(hi / minor + _EPS) + 1):
                value = index * minor
                point = transform.map(P(value, 0) if axis == 0 else P(0, value))
                if index == 0:
                    color = _AXIS_Y if axis == 0 else _AXIS_X
                else:
                    color = _MAJOR if index % 5 == 0 else _MINOR
                painter.setPen(_pen(color, 1.15 if index == 0 else 1.0))
                if axis == 0:
                    painter.drawLine(P(point.x(), paper.top()), P(point.x(), paper.bottom()))
                    if index % 5 == 0:
                        ticks_x.append((value, point.x()))
                else:
                    painter.drawLine(P(paper.left(), point.y()), P(paper.right(), point.y()))
                    if index % 5 == 0:
                        ticks_y.append((value, point.y()))
        if paper.contains(origin):
            painter.setPen(_pen(INK, 1.2))
            painter.setBrush(G.QColor("white"))
            painter.drawEllipse(origin, 3.3, 3.3)
        painter.restore()

        painter.fillRect(R(0, 0, self.width(), _TOP), G.QColor("#ffffff"))
        painter.fillRect(R(0, _TOP, _LEFT, paper.height()), G.QColor("#ffffff"))
        painter.setPen(_pen(BORDER))
        painter.drawLine(P(0, _TOP), P(self.width(), _TOP))
        painter.drawLine(P(_LEFT, 0), P(_LEFT, self.height()))
        painter.setFont(_font(10))
        painter.setPen(G.QColor(MUTED))
        painter.drawText(R(0, 0, _LEFT - 1, _TOP - 2), Qt.AlignmentFlag.AlignCenter, "mm")
        for value, x in ticks_x:
            if _LEFT + 13 <= x <= self.width() - 13:
                painter.drawLine(P(x, _TOP - 4), P(x, _TOP))
                painter.drawText(R(x - 25, 1, 50, _TOP - 6), Qt.AlignmentFlag.AlignCenter, _number(value))
        for value, y in ticks_y:
            if _TOP + 7 <= y <= self.height() - 7:
                painter.drawLine(P(_LEFT - 4, y), P(_LEFT, y))
                painter.drawText(
                    R(0, y - 8, _LEFT - 8, 16),
                    Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                    _number(value),
                )

    def _draw_outline(self, painter, transform, path, color, width, style, fill_alpha):
        painter.setPen(_pen(color, width, style))
        fill = G.QColor(color)
        fill.setAlpha(fill_alpha)
        painter.setBrush(fill if fill_alpha else Qt.BrushStyle.NoBrush)
        painter.drawPath(transform.map(path))

    def _dimension(self, painter, a, b, outward, label, paper):
        span = hypot(b.x() - a.x(), b.y() - a.y())
        normal = hypot(outward.x(), outward.y())
        if span < 5 or not normal:
            return
        axis = P((b.x() - a.x()) / span, (b.y() - a.y()) / span)
        out = P(outward.x() / normal, outward.y() / normal)
        pad = 22.0
        first, second = a + out * pad, b + out * pad
        painter.setPen(_pen(BLUE, 1.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for base, end in ((a, first), (b, second)):
            painter.drawLine(base + out * 3, end + out * 3)
        painter.drawLine(first, second)
        if span > 17:
            reference = P(-axis.y(), axis.x())
            for end, sign in ((first, 1), (second, -1)):
                inside = end + axis * (sign * 5)
                painter.drawLine(end, inside + reference * 2.25)
                painter.drawLine(end, inside - reference * 2.25)
        text = G.QFontMetricsF(painter.font())
        width = text.horizontalAdvance(label) + 12
        height = text.height() + 4
        middle = (first + second) * 0.5 + out * (11 if span < width + 14 else 0.0)
        left = max(paper.left() + 2, min(paper.right() - width - 2, middle.x() - width / 2))
        top = max(paper.top() + 2, min(paper.bottom() - height - 2, middle.y() - height / 2))
        pill = R(left, top, width, height)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(G.QColor("#ffffff"))
        painter.drawRoundedRect(pill, 4, 4)
        painter.setPen(G.QColor(BLUE))
        painter.drawText(pill, Qt.AlignmentFlag.AlignCenter, label)

    def _dimensions(self, painter, profile, paper, transform):
        outline = _path(profile)
        if outline.isEmpty():
            return
        painter.setFont(_font(12, G.QFont.Weight.DemiBold))
        shape = profile["shape"]
        if shape == "circle":
            cx, cy, diameter = profile["x"], profile["y"], profile["diameter"]
            start, end = transform.map(P(cx - diameter / 2, cy)), transform.map(P(cx + diameter / 2, cy))
            self._dimension(painter, start, end, P(0, 1), f"Ø {_number(diameter)} mm", paper)
            return
        if shape == "polygon":
            box = outline.boundingRect()
            cx, cy = box.center().x(), box.center().y()
            width, height, angle, first = box.width(), box.height(), 0.0, "W"
        else:
            cx, cy = profile["x"], profile["y"]
            if shape == "slot":
                width, height, first = profile["length"], profile["width"], "L"
            else:
                width, height, first = profile["width"], profile["height"], "W"
            angle = radians(profile["angle"])
        c, s = cos(angle), sin(angle)

        def screen(x, y):
            return transform.map(P(cx + x * c - y * s, cy + x * s + y * c))

        half_w, half_h = width / 2, height / 2
        lower_left = screen(-half_w, -half_h)
        lower_right, upper_left = screen(half_w, -half_h), screen(-half_w, half_h)
        self._dimension(painter, lower_left, lower_right, P(s, c), f"{first} {_number(width)} mm", paper)
        second = "W" if shape == "slot" else "H"
        self._dimension(painter, lower_left, upper_left, P(-c, s), f"{second} {_number(height)} mm", paper)

    def _polygon_preview(self, painter, transform):
        if not self._vertices:
            return
        points = [transform.map(p) for p in self._vertices]
        close = (
            self._cursor is not None and self._hover is not None and self._closes(self._cursor, self._hover)
        )
        painter.setPen(_pen(BLUE, 1.6))
        if len(points) > 1:
            painter.drawPolyline(G.QPolygonF(points))
        if self._hover is not None:
            painter.setPen(_pen(BLUE, 1.4, Qt.PenStyle.DashLine))
            painter.drawLine(points[-1], points[0] if close else transform.map(self._hover))
        painter.setPen(_pen(BLUE, 1.2))
        painter.setBrush(G.QColor("#ffffff"))
        for i, point in enumerate(points):
            radius = 5 if i == 0 and close else 3.0
            painter.drawEllipse(point, radius, radius)

    def _pointer(self, painter, transform):
        if self._hover is None or self._name == "select" or self._gesture and self._gesture[0] == "pan":
            return
        point = transform.map(self._hover)
        painter.setPen(_pen("#7294d8", 1, Qt.PenStyle.DashLine))
        painter.drawLine(point - P(14, 0), point + P(14, 0))
        painter.drawLine(point - P(0, 14), point + P(0, 14))
        painter.setPen(_pen(BLUE, 1.15))
        painter.setBrush(G.QColor("#ffffff"))
        painter.drawEllipse(point, 2.25, 2.25)

    def paintEvent(self, event):
        painter = G.QPainter(self)
        try:
            painter.setRenderHints(
                G.QPainter.RenderHint.Antialiasing | G.QPainter.RenderHint.TextAntialiasing
            )
            painter.fillRect(self.rect(), G.QColor(_PAPER))
            paper, transform = self._paper(), self._transform()
            self._grid(painter, paper, transform)
            painter.setClipRect(paper)
            delta = self._move_delta()
            moving = _moved_profile(self._gesture[3], delta) if delta is not None else None
            sketching = self._drag_shape(self._hover)
            preview = moving or sketching or self._numeric
            for i, paths in enumerate(self._paths):
                feature = self._features[i]
                selected = i == self._selected and preview is None
                for copy, path in enumerate(paths):
                    editing = i == self._selected and preview is not None
                    color = BLUE if selected else "#5274cd" if editing else INK if not i else _REFERENCE
                    dashed = editing or copy > 0 or feature.get("op") == "through"
                    style = Qt.PenStyle.DashLine if dashed else Qt.PenStyle.SolidLine
                    self._draw_outline(
                        painter,
                        transform,
                        path,
                        color,
                        1.7 if selected or not i else 1.25,
                        style,
                        12 if selected else 2,
                    )
            if preview is not None:
                if moving is not None:
                    paths = self._move_outlines(delta)
                elif sketching is not None:
                    paths = (_path(sketching),)
                else:
                    paths = self._numeric_paths
                for copy, path in enumerate(paths):
                    dashed = copy or moving is not None or sketching is not None
                    style = Qt.PenStyle.DashLine if dashed else Qt.PenStyle.SolidLine
                    self._draw_outline(
                        painter, transform, path, BLUE, 1.7 if copy else 2.05, style, 15 if copy else 25
                    )
            elif self._selected >= 0:
                preview = self._features[self._selected]
            if preview:
                self._dimensions(painter, preview, paper, transform)
            self._polygon_preview(painter, transform)
            self._pointer(painter, transform)
            if self.hasFocus():
                focus = G.QColor(BLUE)
                focus.setAlpha(100)
                painter.setPen(G.QPen(focus, 1.0))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRect(paper.adjusted(0.5, 0.5, -0.5, -0.5))
        finally:
            painter.end()

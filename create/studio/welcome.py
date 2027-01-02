"""Small orthographic illustrations for the blank workspace. Never a document or a camera."""

from functools import lru_cache
import math

from PySide6 import QtCore as C, QtGui as G, QtWidgets as W
from PySide6.QtCore import Qt

import portable
from studio import language

# Alternate open and solid profiles, long and short legs, and different bolt patterns.
# These are public library references, not a second set of starter dimensions.
SAMPLES = ("F02", "P08", "A01", "F14", "P12", "A08", "F04", "P07", "A05", "F03", "P14", "F10")
PERIOD = 8000
P = C.QPointF


@lru_cache(maxsize=len(SAMPLES) + 3)
def illustration(request):
    # Only the fixed catalog and Chat.EXAMPLES reach this cache. Never parse a user's draft here.
    spec = language.parse(request)
    t = spec["thickness"]
    profiles = portable._profiles(spec)
    faces = {}
    for (axis, level), rims in profiles.items():
        if level != t:
            continue
        outline, holes = G.QPainterPath(), G.QPainterPath()
        for i, ((x1, y1, x2, y2), radius) in enumerate(rims):
            box = C.QRectF(P(x1, y1), P(x2, y2)).adjusted(-radius, -radius, radius, radius)
            (holes if i else outline).addRoundedRect(box, radius, radius)
        faces[axis] = (outline, holes)
    return spec, faces


def metal(left, right, colors):
    sheen = G.QLinearGradient(left, right)
    for at, color in colors:
        sheen.setColorAt(at, G.QColor(color))
    return G.QBrush(sheen)


def draw_part(p, request, phase):
    """Project the drawing rims with fixed magnification per part, including the far side of bores."""
    spec, faces = illustration(request)
    kind = spec["kind"]
    angle = kind == "angle"
    t = spec["thickness"]
    turn = math.sin(phase)
    lift = math.sin(phase * 0.5) ** 2
    if angle:
        # Always see the inside corner and both drilled faces.
        az, el = 126 + 17 * turn, 24 + 8 * lift
        scale = 144 / math.sqrt(sum(spec[k] ** 2 for k in ("length", "width", "height")))
    elif kind == "plate":
        az, el = -56 + 13 * turn, 31 + 10 * lift
        scale = 150 / math.hypot(spec["length"], spec["width"])
    else:
        # A washer is rotationally symmetric. A change in elevation reveals the bore.
        az, el = -61 + 16 * turn, 29 + 14 * lift
        scale = 125 / spec["diameter"]
    a, e = math.radians(az), math.radians(el)
    x = P(-math.sin(a), math.cos(a) * math.sin(e)) * scale
    y = P(math.cos(a), math.sin(a) * math.sin(e)) * scale
    z = P(0, -math.cos(e) * scale)
    edge = G.QPen(G.QColor("#667fa5"), 1.15)
    light = 0.43 + 0.16 * turn
    top = metal(P(-69, -28), P(69, 24), [(0, "#c0d2ed"), (light, "#f8fbff"), (1, "#b3c9eb")])
    side = metal(P(-65, 0), P(65, 0), [(0, "#829dc4"), (light, "#c4d6f0"), (1, "#7892b8")])

    def face(axis, v, depth, brush):
        offset = depth * t
        matrix = G.QTransform(x.x(), x.y(), v.x(), v.y(), offset.x(), offset.y())
        rim, holes = (matrix.map(path) for path in faces[axis])
        p.setPen(edge)
        if not angle:
            # The visible wall joins the two convex profiles along the silhouette tangents.
            points = rim.toFillPolygon()
            left, right = min(points, key=P.x), max(points, key=P.x)
            wall = rim.translated(-offset)
            bridge = G.QPainterPath()
            bridge.addPolygon(G.QPolygonF([left, right, right - offset, left - offset]))
            p.setBrush(side)
            p.drawPath(wall.united(bridge))
        p.setBrush(brush)
        p.drawPath(rim)
        if not holes.isEmpty():
            p.save()
            p.setClipPath(holes, Qt.IntersectClip)
            p.fillPath(holes, metal(P(-54, 0), P(60, 0), [(0, "#50698d"), (1, "#879fc3")]))
            p.fillPath(holes.translated(-offset), G.QColor("#f4f7fc"))
            p.restore()
            p.setBrush(Qt.NoBrush)
            p.drawPath(holes)

    p.save()
    try:
        if angle:
            length, width, height = spec["length"], spec["width"], spec["height"]
            # Center the two legs together, then draw the exposed end and return edges.
            p.translate(-(y * width + z * height) * 0.5)
            lo, hi = x * (-length / 2), x * (length / 2)
            p.setPen(edge)
            p.setBrush(side)
            p.drawPolygon(
                G.QPolygonF(
                    [
                        lo,
                        lo + y * width,
                        lo + y * width + z * t,
                        lo + (y + z) * t,
                        lo + z * height + y * t,
                        lo + z * height,
                    ]
                )
            )
            for outer, inner in ((y * width, z * t), (z * height, y * t)):
                p.drawPolygon(G.QPolygonF([lo + outer, hi + outer, hi + outer + inner, lo + outer + inner]))
            face(1, z, y, side)
        else:
            p.translate(-z * (t / 2))
        face(2, y, z, top)
    finally:
        p.restore()


def sample(index):
    return f"Build {SAMPLES[index % len(SAMPLES)]}."


def draw_preview(p, elapsed, preview=None):
    """One quiet turn per shape. Blend complete silhouettes when the example changes."""
    index, offset = divmod(elapsed, PERIOD)
    phase = math.tau * offset / PERIOD
    if preview or offset <= PERIOD - 640:
        draw_part(p, preview or sample(index), phase)
        return
    progress = (offset - PERIOD + 640) / 640
    blend = progress * progress * (3 - 2 * progress)
    # Composite entire solids so overlapping walls and holes stay opaque within each drawing.
    layer = G.QImage(352, 320, G.QImage.Format_ARGB32_Premultiplied)
    layer.setDevicePixelRatio(2)
    for i, alpha in ((index, 1 - blend), (index + 1, blend)):
        layer.fill(Qt.transparent)
        brush = G.QPainter(layer)
        try:
            brush.setRenderHint(G.QPainter.Antialiasing)
            brush.translate(88, 80)
            draw_part(brush, sample(i), phase)
        finally:
            brush.end()
        p.save()
        p.setOpacity(alpha)
        p.drawImage(P(-88, -80), layer)
        p.restore()


class Welcome(C.QObject):
    """Animate only the small illustration while its empty window is in use."""

    def __init__(self, canvas, chat):
        super().__init__(canvas)
        self.canvas, self.chat = canvas, chat
        self.enabled = False
        self.elapsed = 0
        self.target = self.preview = None
        self.clock = C.QElapsedTimer()
        self.timer = C.QTimer(self)
        self.timer.setInterval(40)
        self.timer.timeout.connect(self.tick)
        # Keep the parent wrapper alive. PySide invalidates the child when a
        # temporary QStyleHints wrapper is collected before the first show event.
        self.style_hints = G.QGuiApplication.styleHints()
        self.hints = self.style_hints.accessibility()
        self.hints.motionPreferenceChanged.connect(self.sync)
        app = W.QApplication.instance()
        app.focusWindowChanged.connect(self.sync)
        app.applicationStateChanged.connect(self.sync)
        chat.prompt.textChanged.connect(self.sync)
        canvas.installEventFilter(self)
        chat.picker.installEventFilter(self)
        for tip in chat.tips:
            tip.installEventFilter(self)

    def eventFilter(self, obj, event):
        kind = event.type()
        if obj is self.canvas:
            if kind == C.QEvent.Hide:
                self.timer.stop()
            elif kind in (C.QEvent.Show, C.QEvent.WindowActivate):
                self.sync()
            elif kind == C.QEvent.WindowDeactivate:
                self.timer.stop()
        elif obj is self.chat.picker:
            if kind in (C.QEvent.Show, C.QEvent.Hide):
                self.sync()
        elif kind in (C.QEvent.Enter, C.QEvent.FocusIn, C.QEvent.Leave, C.QEvent.FocusOut):
            if kind in (C.QEvent.Enter, C.QEvent.FocusIn):
                self.target = obj
            elif self.target is obj:
                self.target = next((b for b in self.chat.tips if b is not obj and b.hasFocus()), None)
            self.sync()
        return False

    def enable(self, enabled):
        self.enabled = enabled
        self.sync()

    def sync(self):
        visible = self.enabled and self.canvas.isVisible() and not self.canvas.spec
        if not visible:
            self.timer.stop()
            self.target = self.preview = None
            return
        draft = self.chat.prompt.toPlainText().strip()
        self.preview = next(
            (
                text
                for tip, (_, text) in zip(self.chat.tips, self.chat.EXAMPLES)
                if tip is self.target or (self.target is None and draft == text)
            ),
            None,
        )
        window = self.canvas.window()
        active = window.isActiveWindow() and not window.isMinimized() and not self.chat.picker.isVisible()
        reduced = self.hints.motionPreference() == Qt.MotionPreference.ReducedMotion
        if active and not reduced and not draft:
            if not self.timer.isActive():
                self.clock.start()
                self.timer.start()
        else:
            self.timer.stop()
        if reduced:
            self.elapsed = 0
        elif draft and not self.preview:
            # Do not leave a half-dissolved pair behind a custom request.
            self.elapsed -= self.elapsed % PERIOD
        self.refresh()

    def refresh(self):
        self.canvas.update(self.canvas.width() // 2 - 89, self.canvas.height() // 2 - 109, 178, 162)

    def tick(self):
        self.elapsed = (self.elapsed + self.clock.restart()) % (len(SAMPLES) * PERIOD)
        self.refresh()

    def draw(self, p):
        p.save()
        try:
            p.translate(0, -15)
            draw_preview(p, self.elapsed, self.preview)
        except (OSError, ValueError, KeyError):
            # An unavailable local catalog must not prevent starting a new design.
            self.timer.stop()
        finally:
            p.restore()

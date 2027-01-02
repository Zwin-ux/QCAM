"""Native orthographic viewport with a single-frame, latest-request Metal queue."""

from dataclasses import replace
import json
import math
from pathlib import Path

from PySide6 import QtWidgets as W, QtGui as G, QtCore as C
from PySide6.QtCore import Qt

from studio.camera import Camera, ANGLES
from studio import projection
from viewer import number

P = C.QPointF
R = C.QRectF
INK = "#202d41"
BLUE = "#133ff2"
PAPER = "#f4f7fc"


def font(size, weight=500):
    f = G.QFont()
    f.setPixelSize(size)
    f.setWeight(G.QFont.Weight(weight))
    return f


def tag(p, x, y, words, ink=INK, back="#ffffff", padding=10, align=0.5):
    fm = G.QFontMetricsF(p.font())
    w = fm.horizontalAdvance(words) + padding * 2
    h = fm.height() + 10
    r = R(x - w * align, y - h / 2, w, h)
    p.setPen(G.QPen(G.QColor("#d5deec"), 1))
    p.setBrush(G.QColor(back))
    p.drawRoundedRect(r, 6, 6)
    p.setPen(G.QColor(ink))
    p.drawText(r, Qt.AlignCenter, words)


class Canvas(W.QWidget):
    orbitChanged = C.Signal(str)
    rendered = C.Signal()
    stockShown = C.Signal(object)

    def __init__(self, renderer=None):
        super().__init__()
        self.setObjectName("partCanvas")
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName("3D part view")
        self.setAccessibleDescription(
            "Arrow keys orbit, plus and minus zoom. Keys 1 to 4 change view. Home fits."
        )
        self.setMinimumSize(365, 285)
        self.setMouseTracking(True)
        self.setCursor(Qt.OpenHandCursor)
        self.camera = Camera()
        self.view = "Iso"
        self.spec = None
        self.welcome = None
        self.grid = True
        self.cobalt = False
        self.show_dimensions = False
        self.interval = None
        self.comparison = None
        self.cam_focus = None
        self.inspection_focus = None
        self.stock_plan = self.stock_frame = self.stock_slice = self.painted_stock = None
        self.drag = None
        self.stamp = 0
        self.last_frame = None
        self._desired = None
        self._in_flight = None
        self._buffer = bytearray()
        self._settle = C.QTimer(self)
        self._settle.setSingleShot(True)
        self._settle.timeout.connect(self._final)
        self._frame_age = C.QElapsedTimer()
        self._deadline = C.QTimer(self)
        self._deadline.setSingleShot(True)
        self._deadline.timeout.connect(self._fallback)
        self._proc = None
        self.ready = False
        if renderer:
            self._proc = engine = C.QProcess(self)
            engine.setProcessChannelMode(C.QProcess.SeparateChannels)
            engine.readyReadStandardOutput.connect(self._image)
            engine.finished.connect(self._fallback)
            engine.errorOccurred.connect(self._fallback)
            engine.setProcessEnvironment(C.QProcessEnvironment())
            engine.start(str(renderer), [str(Path(__file__).resolve().with_name("Viewport.metal"))])

    def close_display(self):
        self._deadline.stop()
        self._settle.stop()
        proc, self._proc = self._proc, None
        if proc and proc.state() != C.QProcess.NotRunning:
            proc.closeWriteChannel()
            if not proc.waitForFinished(700):
                proc.kill()
                proc.waitForFinished(600)

    def _fallback(self, *_):
        proc, self._proc = self._proc, None
        self._desired = self._in_flight = None
        self._buffer.clear()
        self._deadline.stop()
        if proc and proc.state() != C.QProcess.NotRunning:
            proc.kill()
        self.last_frame = None
        self.painted_stock = None
        self.ready = True
        self.update()

    def _send(self):
        if not self._proc or self._in_flight or not self._desired:
            return
        self._in_flight = self._desired
        self._desired = None
        self._frame_age.start()
        self._deadline.start(7500)
        lens = self._in_flight[2]
        self._proc.write(json.dumps(lens, allow_nan=False).encode("ascii") + b"\n")

    def _image(self):
        if not self._proc or not self._in_flight:
            return
        stamp, pose, lens, scale, state = self._in_flight
        w, h = lens[:2]
        block = self._proc.readAllStandardOutput().data()
        self._buffer.extend(block)
        # A high-DPI frame can arrive across many pipe reads. Renew only
        # on real progress, with an absolute cap even for a trickling worker.
        remaining = 20000 - self._frame_age.elapsed()
        if len(self._buffer) > w * h * 4 or remaining <= 0:
            self._fallback()
            return
        if len(self._buffer) < w * h * 4:
            if block:
                self._deadline.start(min(7500, remaining))
            return
        self._in_flight = None
        self._deadline.stop()
        if self.stamp == stamp:
            im = G.QImage(self._buffer, w, h, w * 4, G.QImage.Format_RGBA8888).copy()
            self.last_frame = (im, pose, scale, state)
            self.ready = self._desired is None and not self._settle.isActive()
            self.update()
            if self.ready:
                self.rendered.emit()
        self._buffer.clear()
        self._send()

    def redraw(self, fast=False):
        if fast:
            self._settle.start(110)
        else:
            self._settle.stop()
        self.ready = False
        if self.spec and self._proc:
            w, h = self.width(), self.height()
            lens = self.camera.lens(
                self.spec,
                w,
                h,
                not fast,
                self.grid,
                self.cobalt,
                self.devicePixelRatioF(),
                stock=self.stock_slice,
            )
            self._desired = (self.stamp, replace(self.camera), lens, w / lens[7], self.stock_frame)
            self._send()
        else:
            self.ready = True
            self.update()

    def _final(self):
        self.redraw()

    def model(self, spec, reset=False):
        if self.spec is None or not spec or self.spec["kind"] != spec["kind"]:
            reset = True
        if spec and self.welcome:
            self.welcome.enable(False)
        self.spec = spec
        self.interval = None
        self.comparison = None
        self.cam_focus = None
        self.inspection_focus = None
        self.stock_plan = self.stock_frame = self.stock_slice = self.painted_stock = None
        self.stamp += 1
        self._desired = None
        self.last_frame = None
        if reset:
            self.show_dimensions = False
            self.camera.reset("Iso", spec["kind"] if spec else None)
            self.view = "Iso"
        self.orbitChanged.emit(self.view)
        self.update()
        self.redraw()

    def show_stock(self, plan, frame=None, fast=False):
        # Invalidate the old image when moving between the design and the stock.
        # A slow response from a prior mode must never be labelled as the current one.
        if plan is not self.stock_plan:
            self.stamp += 1
            self._desired = None
            self.last_frame = None
        if plan is not self.stock_plan or frame is not self.stock_frame:
            self.painted_stock = None
        self.stock_plan = plan
        self.stock_frame = frame
        self.stock_slice = (frame["mask"], frame["active_bit"], frame["fraction"]) if frame else None
        self.redraw(fast)

    def free_to_animate(self):
        return not self._proc or (self._in_flight is None and self._desired is None)

    def _stock_marks(self, p, c, scale, state):
        # These are entry planes on the top surface, so only draw them from above.
        plan = self.stock_plan
        complete = state["completed"]
        steps = plan["steps"]
        if state["fraction"]:
            header = f"Step   {complete + 1} / {len(steps)}    ·    {round(100 * state['fraction'])}% depth"
        else:
            header = f"Stock preview    {complete} / {len(steps)}"
        p.setFont(font(14, 600))
        tag(p, 20, 34, header, ink=BLUE, align=0)
        if c.axes()[2][2] < 0.08:
            return
        project = self._projector(c, scale)

        def outline(opening, color, style):
            a, b, z = opening["center_mm"]
            curve = G.QPolygonF()
            if "diameter_mm" in opening:
                r = opening["diameter_mm"] * 0.5
                for index in range(97):
                    theta = math.tau * index / 96
                    curve.append(project((a + r * math.cos(theta), b + r * math.sin(theta), z)))
            elif "width_mm" in opening and "length_mm" in opening:
                r = opening["width_mm"] * 0.5
                straight = max(0.0, (opening["length_mm"] - opening["width_mm"]) * 0.5)
                for side in (1, -1):
                    for k in range(49):
                        angle = math.pi * (k / 48 - 0.5) + (0 if side > 0 else math.pi)
                        u = side * straight + r * math.cos(angle)
                        v = r * math.sin(angle)
                        curve.append(project((a + u, b + v, z)))
                curve.append(curve[0])
            else:
                return
            p.setPen(G.QPen(G.QColor("white"), 3.5))
            p.drawPolyline(curve)
            p.setPen(G.QPen(G.QColor(color), 1.85, style))
            p.drawPolyline(curve)

        for opening in plan["omitted"]:
            outline(opening, "#a54d0e", Qt.DashLine)
        index = complete if state["active_bit"] is not None else complete - 1
        if 0 <= index < len(steps):
            outline(steps[index], BLUE, Qt.SolidLine)

    def preset(self, key):
        if not self.spec or key not in ANGLES:
            return
        self.camera.reset(key, self.spec["kind"])
        self.view = key
        self.orbitChanged.emit(self.view)
        self.redraw()

    def fit(self):
        self.camera.zoom = 1.0
        self.camera.pan = (0.0, 0.0)
        self.redraw()

    def zoom(self, amount):
        self.camera.magnify(amount)
        self.redraw(True)

    def rotate(self, dx, dy):
        self.view = ""
        self.camera.orbit(dx, dy)
        self.orbitChanged.emit(self.view)
        self.redraw(True)

    def wheelEvent(self, event):
        if self.spec:
            self.zoom(1.12 ** max(-4, min(4, event.angleDelta().y() / 120)))
            event.accept()

    def mousePressEvent(self, event):
        if not self.spec:
            return
        if event.button() in (Qt.LeftButton, Qt.MiddleButton, Qt.RightButton):
            self.drag = event.position()
            self.panning = event.button() != Qt.LeftButton or bool(event.modifiers() & Qt.ShiftModifier)
            self.setCursor(Qt.ClosedHandCursor)
            event.accept()

    def mouseMoveEvent(self, event):
        if self.drag is not None:
            delta = event.position() - self.drag
            self.drag = event.position()
            if self.panning:
                self.camera.slide(delta.x(), delta.y(), self.width(), self.height())
                self.redraw(True)
            else:
                self.rotate(-delta.x() * 0.41, delta.y() * 0.39)

    def mouseReleaseEvent(self, event):
        if self.drag is not None:
            self.drag = None
            self.setCursor(Qt.OpenHandCursor)
            self.redraw()

    def mouseDoubleClickEvent(self, event):
        self.fit()

    def keyPressEvent(self, event):
        k = event.key()
        if not self.spec or event.modifiers() & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier):
            return super().keyPressEvent(event)
        directions = {Qt.Key_Left: (9, 0), Qt.Key_Right: (-9, 0), Qt.Key_Up: (0, 9), Qt.Key_Down: (0, -9)}
        if k in directions:
            self.rotate(*directions[k])
        elif Qt.Key_1 <= k <= Qt.Key_4:
            self.preset(list(ANGLES)[k - Qt.Key_1])
        elif k == Qt.Key_Home:
            self.fit()
        elif k in (Qt.Key_Plus, Qt.Key_Equal, Qt.Key_Minus):
            self.zoom(1 / 1.15 if k == Qt.Key_Minus else 1.15)
        else:
            return super().keyPressEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.redraw(True)

    def _paper(self, p, area=None):
        area = self.rect() if area is None else area
        p.fillRect(area, G.QColor(PAPER))
        if self.grid:
            p.setPen(G.QPen(G.QColor("#c1cfe2"), 1.7))
            # Keep the dot origin fixed when only the welcome illustration repaints.
            area = area.adjusted(-2, -2, 2, 2)
            x0 = area.left() + (self.width() // 2 - area.left()) % 28
            y0 = area.top() + (self.height() // 2 - area.top()) % 28
            for x in range(x0, area.right() + 1, 28):
                for y in range(y0, area.bottom() + 1, 28):
                    p.drawPoint(x, y)

    def _cpu(self, p):
        c = self.camera
        p.setRenderHint(G.QPainter.Antialiasing, False)
        p.setPen(Qt.NoPen)
        faces = projection.project(
            self.spec, self.width(), self.height(), c.az, c.el, c.zoom, c.pan, stock=self.stock_slice
        )
        for rgb, pts in faces:
            r, g, b = rgb
            tint = G.QColor(r // 4, g // 2, b) if self.cobalt else G.QColor(r, g, b)
            p.setBrush(tint)
            p.drawPolygon(G.QPolygonF([P(*pt) for pt in pts]))
        p.setRenderHint(G.QPainter.Antialiasing, True)

    def _axes(self, p, c):
        p.save()
        p.translate(65, self.height() - 63)
        p.setFont(font(12, 600))
        right, up, toward = c.axes()
        colors = ("#bf4143", "#12835d", "#2052ca")
        for i in sorted(range(3), key=toward.__getitem__):
            if abs(toward[i]) > 0.98:
                continue
            pt = P(right[i], -up[i])
            p.setPen(G.QPen(G.QColor(colors[i]), 2.2))
            p.drawLine(P(), pt * 31)
            p.drawText(R(pt.x() * 44 - 10, pt.y() * 44 - 10, 20, 20), Qt.AlignCenter, "XYZ"[i])
        p.setPen(Qt.NoPen)
        p.setBrush(G.QColor(INK))
        p.drawEllipse(P(), 3.0, 3.0)
        p.restore()

    def _projector(self, c, scale):
        s = self.spec
        width, height = self.width(), self.height()
        right, up, _ = c.axes()
        target, _ = c.span(s, width, height)

        def xy(q):
            v = [a - b for a, b in zip(q, target)]
            return P(
                width * 0.5 + scale * sum(a * b for a, b in zip(v, right)),
                height * 0.5 - scale * sum(a * b for a, b in zip(v, up)),
            )

        return xy

    def _opening_mark(self, p, c, scale, f, text, ink):
        # Use the same entry projection for CAM features and inspection results.
        project = self._projector(c, scale)
        x, y, z = f["center_mm"]
        center = project((x, y, z))
        along_y = abs(f["axis"][1]) > 0.999
        width = f.get("diameter_mm", f.get("width_mm", 0))
        if not width:
            return
        radius = width * 0.5
        straight = max(0.0, (f.get("length_mm", width) - width) * 0.5)
        path = G.QPolygonF()
        for side in (1, -1):
            for k in range(65):
                angle = math.pi * (k / 64 - 0.5) + (0 if side > 0 else math.pi)
                u = side * straight + radius * math.cos(angle)
                v = radius * math.sin(angle)
                path.append(project((x + u, y, z + v) if along_y else (x + u, y + v, z)))
        path.append(path[0])
        p.setPen(G.QPen(G.QColor("white"), 4.0))
        p.drawPolyline(path)
        p.setPen(G.QPen(G.QColor(ink), 2.0))
        p.drawPolyline(path)
        if self.rect().contains(center.toPoint()):
            p.setFont(font(14, 600))
            fm = G.QFontMetrics(p.font())
            tag(p, 21, 35, fm.elidedText(text, Qt.ElideRight, self.width() - 65), ink=ink, align=0)

    def _facts(self, p, c, scale):
        """Project nominal features with the displayed frame's camera."""
        s = self.spec
        width = self.width()
        xy = self._projector(c, scale)

        def inside(a):
            return self.rect().adjusted(5, 5, -5, -5).contains(a.toPoint())

        def lead(a, caption, left=False, ink=BLUE, y=48.0):
            if not inside(a):
                return
            size = (20 if width >= 880 else 16) if self.interval else (15 if width >= 880 else 14)
            p.setFont(font(size, 600))
            dx = G.QFontMetricsF(p.font()).horizontalAdvance(caption)
            if dx > width * 0.48:
                p.setFont(font(12, 600))
                dx = G.QFontMetricsF(p.font()).horizontalAdvance(caption)
            offset = 23.0
            x = offset if left else width - offset
            elbow = x + (dx + 20) * (0.65 if left else -0.65)
            line = G.QPolygonF([a, P(elbow, y + 34), P(elbow, y)])
            for color, weight in (("#dfffffff", 3.6), (ink, 1.6)):
                p.setPen(G.QPen(G.QColor(color), weight))
                p.drawPolyline(line)
            p.setBrush(G.QColor("white"))
            p.drawEllipse(a, 3.6, 3.6)
            tag(p, x, y, caption, ink=ink, align=0 if left else 1)

        if self.interval:
            caption, start, end = self.interval
            a, b = xy(start), xy(end)
            if inside(a) and inside(b):
                ink = "#00694d"
                for color, weight in (("white", 6.0), (ink, 3.0)):
                    p.setPen(G.QPen(G.QColor(color), weight))
                    p.drawLine(a, b)
                p.setPen(G.QPen(G.QColor(ink), 2.0))
                p.setBrush(G.QColor("white"))
                for v in (a, b):
                    p.drawEllipse(v, 4.0, 4.0)
                distance = number(round(math.dist(start, end), 6))
                lead((a + b) * 0.5, f"{caption}   {distance} mm", ink=ink)
            return
        size = s["thickness"]
        if s["kind"] == "flange":
            bore = s["bore_diameter"]
            count = s["bolt_count"]
            if count:
                radius = s["bolt_circle"] / 2
                p.setPen(G.QPen(G.QColor(BLUE), 1.3, Qt.DashLine))
                points = G.QPolygonF()
                for i in range(145):
                    t = i * math.pi / 72
                    points.append(xy((radius * math.cos(t), radius * math.sin(t), size)))
                p.drawPolyline(points)
                centers = []
                for i in range(count):
                    t = i * 2 * math.pi / count
                    a = xy((radius * math.cos(t), radius * math.sin(t), size))
                    centers.append(a)
                    p.setPen(G.QPen(G.QColor(BLUE), 1.6))
                    p.setBrush(G.QColor("#fff"))
                    p.drawEllipse(a, 3.4, 3.4)
                point = min(centers, key=lambda a: a.x() + a.y() * 0.76)
                lead(
                    point,
                    f"{count} × Ø{number(s['hole_diameter'])}   ·   Ø{number(s['bolt_circle'])} mm PCD",
                    True,
                )
            if bore:
                # An edge of the actual opening, independent of the viewing angle.
                right, _, _ = c.axes()
                x, y = (v * bore * 0.5 for v in right[:2])
                lead(xy((x, y, size)), f"Ø{number(bore)} mm bore")
            elif not count:
                lead(xy((0, 0, size)), f"Ø{number(s['diameter'])} mm")
            return
        if s["kind"] == "plate" and s["slot_width"]:
            pt = (s["slot_length"] / 2, 0, size)
            caption = f"{number(s['slot_length'])} × {number(s['slot_width'])} mm slot"
            if s["hole_diameter"]:
                hole = (-s["length"] / 2 + s["inset_x"], s["width"] / 2 - s["inset_y"], size)
                lead(xy(hole), f"4 × Ø{number(s['hole_diameter'])} mm", left=True)
        elif s["hole_diameter"]:
            x = s["length"] / 2 - s["inset_x"]
            pt = (
                (x, (s["width"] + size) / 2, size)
                if s["kind"] == "angle"
                else (x, s["width"] / 2 - s["inset_y"], size)
            )
            caption = f"4 × Ø{number(s['hole_diameter'])} mm"
        else:
            pt = (0, 0, size)
            caption = f"{number(size)} mm thick"
        lead(xy(pt), caption)

    def _legend(self, p, scale):
        w, h = self.width(), self.height()
        target = 91 / scale
        base = 10 ** math.floor(math.log10(target))
        mm = base * (5 if target >= base * 5 else 2 if target >= base * 2 else 1)
        left = w - 29 - mm * scale
        end = w - 29
        y = h - 27
        p.setFont(font(12, 500))
        p.setPen(G.QPen(G.QColor("#46566e"), 1.6))
        p.drawLine(P(left, y), P(end, y))
        for x in (left, end):
            p.drawLine(P(x, y - 4), P(x, y + 4))
        p.drawText(R(w - 170, y - 31, 141, 23), Qt.AlignVCenter | Qt.AlignRight, number(mm) + " mm")

    def paintEvent(self, event):
        state = None
        p = G.QPainter(self)
        p.setRenderHints(
            G.QPainter.Antialiasing | G.QPainter.TextAntialiasing | G.QPainter.SmoothPixmapTransform
        )
        try:
            if not self.spec:
                self._paper(p, event.rect())
                self._empty(p)
            else:
                if self._proc and self.last_frame:
                    im, c, scale, state = self.last_frame
                    p.drawImage(self.rect(), im)
                else:
                    self._paper(p)
                    c = self.camera
                    _, span = c.span(self.spec, self.width(), self.height())
                    scale = self.width() / span
                    self._cpu(p)
                    state = self.stock_frame
                if state is not None and self.stock_plan:
                    self._stock_marks(p, c, scale, state)
                elif self.comparison is not None:
                    from studio import marks

                    marks.draw(p, self._projector(c, scale), self.comparison, self.spec)
                elif self.inspection_focus is not None:
                    f = self.inspection_focus
                    ink = {"outside": "#9c3807", "inside": "#00684b"}.get(f["status"], BLUE)
                    self._opening_mark(p, c, scale, f, f["caption"], ink)
                elif self.cam_focus is not None:
                    f = self.cam_focus
                    text = f"Opening {f['feature']:02d}   ·   {f['status'].capitalize()}"
                    ink = "#00694d" if f["status"] == "full" else "#aa5015"
                    self._opening_mark(p, c, scale, f, text, ink)
                elif self.show_dimensions:
                    self._facts(p, c, scale)
                self._axes(p, c)
                self._legend(p, scale)
                if self.hasFocus():
                    p.setPen(G.QPen(G.QColor("#4f77ef"), 2))
                    p.setBrush(Qt.NoBrush)
                    p.drawRect(self.rect().adjusted(1, 1, -1, -1))
        finally:
            p.end()
        # A queued update or a completed Metal request can precede the actual
        # repaint. Publish only the stock drawn, even on the software path.
        if state is not None and state is not self.painted_stock and self.stock_plan:
            if not self._proc or self.last_frame and self.last_frame[-1] is state:
                self.painted_stock = state
                self.stockShown.emit(state)

    def _empty(self, p):
        self._axes(p, self.camera)
        p.save()
        p.translate(self.width() / 2, self.height() / 2 - 13)
        if self.welcome:
            self.welcome.draw(p)
        else:
            p.setPen(G.QPen(G.QColor("#899dbf"), 1.75))
            for dy in (18, 0):
                p.setBrush(G.QColor("#EAF1FE"))
                p.drawEllipse(P(0, dy - 24), 61.0, 31.0)
                p.setBrush(G.QColor(PAPER))
                p.drawEllipse(P(0, dy - 24), 22.0, 11.0)
            for x in (-61, 61):
                p.drawLine(P(x, -24), P(x, -6))
        p.setFont(font(19, 600))
        p.setPen(G.QColor("#4c5f79"))
        p.drawText(R(-160, 55, 320, 32), Qt.AlignCenter, "New part")
        p.restore()

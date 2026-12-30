"""Orthographic cutaway of verified rectangular virtual stock.

The selected opening has a time-dependent cross-section. Earlier cuts are
through; blocked choices retain their material in both directions of playback.
"""
import math

from qcam_core.simulation import contour, frame
from .cut_view import _cross, _rim
from .studio import drafting_surface, decorate
from . import instruments
from .camera_controls import presets, sync_projection
from .setup_widgets import action
from .part_viewport import PAPER
from .qt_compat import Qt, QtCore as C, QtGui as G, QtWidgets as W, Signal


Point = C.QPointF
Ink = G.QColor


def _gradient(start, end, stops):
    g = G.QLinearGradient(start, end)
    for t, color in stops:
        g.setColorAt(t, Ink(color))
    return g


def _path(points):
    out = G.QPainterPath()
    out.addPolygon(G.QPolygonF(points))
    out.closeSubpath()
    return out


def _unit(i):
    return tuple(float(j == i) for j in range(3))


HOME_VIEW = math.radians(29), math.radians(48)
EXTRA_VIEWS = ("Low",)


class StockView(W.QWidget):
    """One camera facing the opening side. Camera state never changes the study."""
    picked = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(240, 180)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName("Virtual plate stock")
        self.setToolTip("Drag to orbit · Shift-drag to pan · Scroll to zoom · Home to fit")
        self.setCursor(Qt.OpenHandCursor)
        self._fit = action("Fit", self.fit, "resetView", "Reset view (Home)")
        self._fit.setParent(self)
        self._fit.setFixedSize(48, 32)
        self._fit.setAccessibleName("Fit virtual stock")
        decorate(self._fit, "fit", size=13)
        self._fit.clicked.connect(lambda _:self.setFocus())
        self.cube = instruments.ViewCube(self,self._orient,signed=False,label_direction=True)
        self.cube.setToolTip("Signs show the viewing side. X selects YZ, Y selects XZ, Z selects XY. Click again for Iso.  1–4")
        self.clear()

    def clear(self):
        self.study = None
        self._layer = self._layer_key = self._active_item = None
        self._fit.hide()
        self.cube.hide()
        for b in getattr(self, "cameras", {}).values():
            b.hide()
        self.index = 0
        self.fraction = 0.
        self._hits = []
        self._press = None
        self.setCursor(Qt.OpenHandCursor)
        self.setAccessibleDescription("")
        self.fit()

    def bind(self, study, stock, body):
        self.clear()
        if (not stock.available or study.source_key != body.key
                or study.geometry != body.index.geometry_digest):
            return False
        self.study = study
        self._fit.show()
        for b in getattr(self, "cameras", {}).values():
            b.show()
        self._normal = stock.normal
        if hasattr(self,"cameras"):
            self._configure_planes(stock.axis)
        self.cube.setVisible(hasattr(self,"_controls") and self.width()>=400)
        bounds = body.mesh["bounds"]
        spans = tuple(bounds[i+3] - bounds[i] for i in range(3))
        x = max(((stock.axis+1) % 3, (stock.axis+2) % 3), key=lambda i: round(spans[i], 7))
        self._u = _unit(x)
        self._v = _cross(self._normal, self._u)
        self._width = spans[x]
        self._height = spans[3 - x - stock.axis]
        self._depth = spans[stock.axis]
        self._center = tuple((bounds[i] + bounds[i+3])/2 for i in range(3))
        self._allowance = min(.44 * self._width,
                              max((c.tool.flute for c in study.choices if c.tool), default=0.))
        self.setAccessibleDescription(
            f"Plate {self._width:g} by {self._height:g} by {self._depth:g} mm. "
            "Drag to orbit. Shift-drag to pan. Scroll to zoom. Home to fit.")
        self.update()
        return True

    def set_frame(self, index, fraction):
        if not self.study:
            return
        if (type(index) is not int or not 0 <= index < len(self.study.choices)
                or type(fraction) not in (int, float) or not 0 <= fraction <= 1):
            raise ValueError("Invalid stock playback position")
        self.index, self.fraction = index, fraction
        self.update()

    def fit(self):
        self._active_camera("3D")
        self._angle, self._tilt = HOME_VIEW
        self._zoom = 1.
        self._pan = Point()
        self.update()

    def camera_pose(self):
        name=next((k for k,b in getattr(self,"cameras",{}).items() if b.isChecked()),None)
        return self._angle,self._tilt,self._zoom,Point(self._pan),name

    def restore_camera(self,pose):
        self._angle,self._tilt,self._zoom,self._pan,_=pose
        self._sync_camera()
        self.update()

    def add_cameras(self):
        self.cameras = {}
        self._controls = presets(self._orient, style="resetView", extra=EXTRA_VIEWS)
        for i, button in enumerate(self._controls.values()):
            button.setParent(self)
            button.setGeometry(12+i*42,9,39,30)
            button.hide()

    def _configure_planes(self,axis):
        # The STEP's opening axis can be X, Y or Z. Never rename a stock
        # plan as XY simply because the part can be put flat on the page.
        self.plan=("YZ","XZ","XY")[axis]
        self.cameras.clear()
        for i,(name,button) in enumerate(self._controls.items(),1):
            tag="Plan" if name==self.plan else "3D" if name=="Iso" else name
            note={"Plan":"Plan · Along the opening axis", "Low":"Low angle across the stock",
                  "3D":"Angled stock view"}.get(tag,name+" edge view")
            button.setAccessibleName(note)
            button.setToolTip(f"{note}    {i}")
            button.setChecked(tag=="3D")
            self.cameras[tag]=button
            button.show()

    def _orient(self, name):
        if not self.study:
            return
        if name=="Iso":
            name="3D"
        if name==getattr(self,"plan",None):
            name="Plan"
        self._zoom, self._pan = 1., Point()
        self._angle, self._tilt = self._preset(name)
        self._active_camera(name)
        self.setFocus()
        self.update()

    def _preset(self, name):
        if name == "3D":
            return HOME_VIEW
        if name == "Plan":
            return 0., math.pi/2
        if name == "Low":
            return 0., .24
        k = ("YZ", "XZ", "XY").index(name)
        sign = -1 if k == 1 else 1
        return math.atan2(-self._u[k]*sign, -self._v[k]*sign), 0.

    def _sync_camera(self):
        if self.study and getattr(self, "cameras", None):
            angles = {name: tuple(map(math.degrees, self._preset(name))) for name in self.cameras}
            sync_projection(self.cameras, angles, math.degrees(self._angle), math.degrees(self._tilt))

    def _active_camera(self, name):
        for k, button in getattr(self, "cameras", {}).items():
            button.setChecked(k == name)

    def resizeEvent(self, event):
        if hasattr(self,"_controls"):
            step=min(42,(self.width()-64)//5)
            for i,button in enumerate(self._controls.values()):
                button.setGeometry(10+i*step,9,step-3,30)
            self._fit.move(11+5*step,8)
        else:
            self._fit.move(self.width()-58,8)
        self.cube.move(self.width()-91,5)
        self.cube.setVisible(bool(self.study and hasattr(self,"_controls") and self.width()>=400))
        super().resizeEvent(event)

    def _magnify(self, steps, anchor):
        old = self._zoom
        self._zoom = max(.35, min(12., old*1.16**max(-8., min(8., steps))))
        delta = anchor - Point(self.width()/2, self.height()/2)
        self._pan = delta - (delta-self._pan)*(self._zoom/old)
        self.update()

    def wheelEvent(self, event):
        amount = event.pixelDelta().y()/40 if event.pixelDelta().y() else event.angleDelta().y()/120
        self._magnify(amount, event.position())
        event.accept()

    def keyPressEvent(self, event):
        key = event.key()
        if hasattr(self,"_controls") and (name := instruments.projection_key(event, EXTRA_VIEWS)):
            self._orient(name)
        elif key == Qt.Key_Home:
            self.fit()
        elif key in (Qt.Key_Plus, Qt.Key_Minus, Qt.Key_Equal):
            self._magnify(-1 if key == Qt.Key_Minus else 1, Point(self.width()/2, self.height()/2))
        elif key in (Qt.Key_Left, Qt.Key_Right, Qt.Key_Up, Qt.Key_Down):
            self._rotate((key == Qt.Key_Right) - (key == Qt.Key_Left),
                         (key == Qt.Key_Up) - (key == Qt.Key_Down))
        else:
            return super().keyPressEvent(event)
        event.accept()

    def _rotate(self, dx, dy):
        self._angle = (self._angle + dx*.09) % math.tau
        self._tilt = max(.18, min(math.pi/2, self._tilt + dy*.09))
        self._sync_camera()
        self.update()

    def mousePressEvent(self, event):
        if event.button() in (Qt.LeftButton, Qt.RightButton, Qt.MiddleButton):
            self.setFocus(Qt.MouseFocusReason)
            self._press = self._last = event.position()
            self._panning = event.button() != Qt.LeftButton or bool(event.modifiers() & Qt.ShiftModifier)
            self._dragging = False
            self.setCursor(Qt.ClosedHandCursor)
            event.accept()

    def mouseMoveEvent(self, event):
        if self._press is None:
            return
        pos = event.position()
        if not self._dragging and (pos - self._press).manhattanLength() < 4:
            return
        self._dragging = True
        delta = pos - self._last
        self._last = pos
        if self._panning:
            self._pan += delta
            self.update()
        else:
            self._rotate(delta.x()/12, -delta.y()/12)
        event.accept()

    def mouseReleaseEvent(self, event):
        self.setCursor(Qt.OpenHandCursor)
        if self._press is None:
            return
        self._press = None
        if not self._dragging and not self._panning:
            for i, path in enumerate(self._hits):
                if path.contains(event.position()):
                    self.picked.emit(i)
                    break
        event.accept()

    def _camera(self):
        # Horizontal screen direction and down, expressed in the real STEP axes.
        a, b = math.cos(self._angle), math.sin(self._angle)
        c, d = math.cos(self._tilt), math.sin(self._tilt)
        width = abs(a)*self._width + abs(b)*self._height
        allowance=self._allowance if self._tilt else 0.
        height = (abs(b)*self._width + abs(a)*self._height)*d + c*(self._depth+allowance)
        scale = min((self.width()-78)/width, (self.height()-82)/height)*self._zoom
        self._scale = scale
        self._columns = tuple(Point(a*u-b*v, -d*(b*u+a*v)-c*n)*scale
                              for u,v,n in zip(self._u,self._v,self._normal))
        self._origin = self._pan + Point(self.width()/2, (self.height()+c*scale*allowance)/2)
        self.cube.orient(tuple(line.x()/scale for line in self._columns),
                         tuple(line.y()/scale for line in self._columns))

    def _vector(self, v):
        return self._columns[0]*v[0] + self._columns[1]*v[1] + self._columns[2]*v[2]

    def _project(self, point):
        return self._origin + self._vector(tuple(x-y for x,y in zip(point, self._center)))

    def avoid_labels(self):
        blocked=[path.boundingRect() for path in self._hits]
        if self.cube.isVisible():
            blocked.append(C.QRectF(self.cube.geometry()))
        return blocked

    def _plate(self, p):
        x = self._vector(self._u)*(self._width/2)
        y = self._vector(self._v)*(self._height/2)
        z = self._vector(self._normal)*(self._depth/2)
        top = self._origin + z
        corners = (top-x-y, top+x-y, top+x+y, top-x+y)
        instruments.footprint(p,[pt-2*z for pt in corners])
        for i, start in enumerate(corners):
            end = corners[(i+1)%4]
            if end.x() > start.x():
                p.setPen(G.QPen(Ink("#697079"), .8))
                p.setBrush(_gradient(start, end, (
                    (0,"#757d87"), (.55,"#969fa9"), (1,"#737a85")) if i%2 == 0 else (
                    (0,"#545c66"), (.6,"#727983"), (1,"#626872"))))
                p.drawPath(_path([start,end,end-2*z,start-2*z]))
        surface = _path(corners)
        p.setPen(G.QPen(Ink("#939aa3"), .8))
        p.setBrush(_gradient(corners[3], corners[1], (
            (0,"#d2d7da"), (.22,"#e9ebed"), (.46,"#c3c8cd"), (.75,"#d9dee1"), (1,"#b9c1c8"))))
        p.drawPath(surface)
        p.setBrush(Qt.NoBrush)
        p.setPen(G.QPen(Ink(255,255,255,180), 1.))
        p.drawPath(surface.translated(0,.5))

    def _opening(self, h):
        # A through feature may be indexed at either rim. Normalize to the
        # viewing skin without inferring a physical approach direction.
        rim_center = h.center
        if sum(v*n for v,n in zip(h.axis, self._normal)) < 0:
            rim_center = tuple(x-a*h.depth for x,a in zip(h.center, h.axis))
        origin = self._project(rim_center)
        # Keep the same local tangent convention as the analytical sweep.
        if h.kind == "Through slot":
            tangent = h.direction
        else:
            seed = _unit(min(range(3), key=lambda i: abs(h.axis[i])))
            vec = _cross(h.axis, seed)
            norm = math.hypot(*vec)
            tangent = tuple(v/norm for v in vec)
        u = self._vector(tangent)
        v = self._vector(_cross(h.axis, tangent))
        r = h.diameter/2
        if h.kind == "Through slot":
            path = G.QPainterPath()
            path.addRoundedRect(C.QRectF(-r-h.span/2, -r, 2*r+h.span, 2*r), r, r)
            path = G.QTransform(u.x(),u.y(),v.x(),v.y(),origin.x(),origin.y()).map(path)
        else:
            path = _rim(origin, u, v, r)
        return path, origin, u, v

    @staticmethod
    def _cavity(p, rim, drop, through):
        # Clip each extrusion to its upper opening. The translated base is
        # visible only where the viewing ray clears the walls.
        rect = rim.boundingRect()
        p.save()
        p.setClipPath(rim, Qt.IntersectClip)
        p.fillPath(rim, _gradient(rect.topLeft(), rect.topRight(), (
            (0,"#535e66"),(.2,"#3b444c"),(.47,"#67717c"),(.72,"#979ea6"),(1,"#535b65"))))
        lower = rim.translated(drop)
        p.setPen(G.QPen(Ink("#555f66"), .9))
        p.setBrush(Ink(PAPER if through else "#a5b6b7"))
        p.drawPath(lower)
        p.restore()
        p.setBrush(Qt.NoBrush)
        p.setPen(G.QPen(Ink(255,255,255,215), 1.2))
        p.drawPath(rim.translated(0,.65))
        p.setPen(G.QPen(Ink("#838d96"), .65))
        p.drawPath(rim)

    def _draw(self, p):
        # Static plate and completed walls are identical across all animation
        # frames of one opening. Retain at most one viewport-sized image.
        ratio = self.devicePixelRatioF()
        key = (self.size(), ratio, self._angle, self._tilt, self._zoom,
               self._pan.x(), self._pan.y(), self.index, self.fraction == 1)
        if key != self._layer_key:
            size = self.size()*ratio
            self._layer = self._layer_key = None
            if size.width()*size.height() <= 8_000_000:
                image = G.QImage(size, G.QImage.Format_ARGB32_Premultiplied)
                if not image.isNull():
                    image.setDevicePixelRatio(ratio)
                    image.fill(Qt.transparent)
                    layer = G.QPainter(image)
                    try:
                        layer.setRenderHint(G.QPainter.Antialiasing)
                        self._active_item = self._background(layer)
                    finally:
                        layer.end()
                    self._layer, self._layer_key = image, key
        if self._layer is not None:
            p.drawImage(Point(), self._layer)
        else:
            self._active_item = self._background(p)
        if self._active_item:
            self._active(p, *self._active_item)

    def _background(self, p):
        self._camera()
        self._plate(p)
        self._hits = []
        active = None
        for i, choice in enumerate(self.study.choices):
            h = choice.hole
            path, center, u, v = self._opening(h)
            self._hits.append(path)
            if not self.rect().intersects(path.boundingRect().toAlignedRect()) and i != self.index:
                continue
            if not choice.tool:
                p.setPen(G.QPen(Ink("#a3590d"), 1.25, Qt.DashLine))
                p.setBrush(Ink(255,190,99,148))
                p.drawPath(path)
            elif i < self.index or (i == self.index and self.fraction == 1):
                self._cavity(p, path, -self._vector(self._normal)*h.depth, True)
            else:
                p.setPen(G.QPen(Ink(18,100,88,145), .95))
                p.setBrush(Ink(19,129,111,18))
                p.drawPath(path)
            if i == self.index and self.fraction < 1:
                active = choice, path, center, u, v
        return active

    def _active(self, p, choice, path, center, u, v):
        h = choice.hole
        n = self._vector(self._normal)
        if choice.tool:
            state = frame(choice, self.fraction)
            if state.depth > 0:
                cut = _path([center + u*x + v*y for x,y in contour(choice, state)])
                self._cavity(p, cut, -n*state.depth, state.depth >= h.depth)
        p.setBrush(Qt.NoBrush)
        p.setPen(G.QPen(Ink("white"), 4.5))
        p.drawPath(path)
        p.setPen(G.QPen(Ink("#00695a" if choice.tool else "#a3590d"), 2))
        p.drawPath(path)
        if not choice.tool or state.angle is None or state.offset is None:
            return
        point = center + (u*math.cos(state.angle)+v*math.sin(state.angle))*state.offset
        tip = point - n*state.depth
        end = tip + n*choice.tool.flute
        r = choice.size/2
        w = self._scale*r
        if (tip-end).manhattanLength() > .5:
            left = Point(-w,0)
            right = Point(w,0)
            # Tangent generators join the projected circular caps. Do not
            # draw a flat chord across either end of the translucent envelope.
            ry = math.hypot(u.y(), v.y())*r
            side = G.QPainterPath(end + left)
            side.arcTo(C.QRectF(end.x()-w, end.y()-ry, 2*w, 2*ry), 180, 180)
            side.lineTo(tip + right)
            side.arcTo(C.QRectF(tip.x()-w, tip.y()-ry, 2*w, 2*ry), 0, -180)
            side.closeSubpath()
            p.setPen(G.QPen(Ink("#117a6b"), 1))
            p.setBrush(_gradient(tip+left,tip+right,(
                (0,"#a007675b"),(.22,"#7859c8b6"),(.36,"#45b5f3e8"),
                (.54,"#6507a996"),(1,"#b0006058"))))
            p.drawPath(side)
        p.setPen(G.QPen(Ink("#007766"), 1.15))
        p.setBrush(Ink(117,222,202,152))
        p.drawPath(_rim(end, u, v, r))
        p.setBrush(Ink(10,133,118,123))
        p.setPen(G.QPen(Ink("#07564a"), 1.3))
        p.drawPath(_rim(tip, u, v, r))

    def _axes(self, p):
        origin = Point(46,self.height()-44)
        font = self.font()
        font.setPixelSize(11)
        p.setFont(font)
        for line, value, ink in zip(self._columns, "XYZ", ("#b74a3c","#0a776c","#4573a5")):
            ray = line/self._scale
            if ray.manhattanLength() > .08:
                p.setPen(G.QPen(Ink(ink),1.6))
                p.drawLine(origin, origin + ray*25)
                p.drawText(origin + ray*35 + Point(-4,4),value)
        size = 80/self._scale
        base = 10**math.floor(math.log10(size))
        mm = max((n*base for n in (1,2,5) if n*base <= size), default=base)
        span = mm*self._scale
        p.setPen(G.QPen(Ink("#5b666e"),1.))
        end = Point(self.width()-18,self.height()-20)
        p.drawLine(end-Point(span,0),end)
        for x in (end,end-Point(span,0)):
            p.drawLine(x-Point(0,3), x+Point(0,3))
        p.drawText(C.QRectF(end.x()-span/2-58,end.y()-24,116,20),Qt.AlignCenter, f"{mm:g} mm")

    def paintEvent(self, event):
        p = G.QPainter(self)
        try:
            instruments.stage(p,self.rect())
            p.setRenderHint(G.QPainter.Antialiasing)
            if self.study:
                if self._tilt:
                    self._draw(p)
                else:
                    # The modeled openings are interior. A true edge view
                    # shows solid skin. Retire all face-on hit targets.
                    self._layer=self._layer_key=self._active_item=None
                    self._hits=[]
                    self._edges={}
                    self._handle=None
                    self._camera()
                    self._plate(p)
                    p.setPen(Ink("#354662"))
                    p.drawText(C.QRectF(9,58,self.width()-105,54),Qt.AlignLeft|Qt.TextWordWrap,
                               "Edge view · Choose "+self.plan+" to see the openings.")
                self._axes(p)
        finally:
            p.end()

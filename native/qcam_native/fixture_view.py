"""STEP pair and illustrative translations. Only worker evidence is highlighted."""
from collections.abc import Mapping
from itertools import product
import math
from typing import NamedTuple

from qcam_core.assembly import _bounds, _triple
from .studio import drafting_surface
from .part_viewport import PAPER, _Mesh, _project, _surface, _outlines
from .qt_compat import Qt, QtCore as C, QtGui as G, QtWidgets as W
from .setup_widgets import action

Point, Color, Rect = C.QPointF, G.QColor, C.QRectF
PART, FIXTURE, SHARED = "#137563", "#4d6986", "#c64123"
MOVING = {"holder": (4, "#9a682a"), "spindle": (5, "#63578f")}
AMBER, MUTED = "#96540e", "#535f69"
ZERO = (0., 0., 0.)


class _Witness(NamedTuple):
    component: str
    target: str
    fraction: float
    mesh: _Mesh | None
    points: tuple
    kind: str | None


def _middle(bounds):
    return tuple((a+b)/2 for a,b in zip(bounds[:3], bounds[3:]))


def _corners(bounds):
    return tuple(product(*zip(bounds[:3], bounds[3:])))


def _extent(points):
    axes = tuple(zip(*points))
    return tuple(map(min, axes)) + tuple(map(max, axes))


def _plus(xyz, delta):
    return tuple(a+b for a,b in zip(xyz, delta))


def _fraction(value):
    if type(value) not in (int, float) or not 0 <= value <= 1:
        raise ValueError("Expected a fraction from 0 to 1")
    return float(value)


def _display_mesh(mesh):
    """The worker supplies oriented faces without STEP edge indices."""
    if "schema" in mesh:
        return _project(mesh)
    return _project(dict(schema="qcam.part/1", bounds=_bounds(mesh["vertices"]),
                         vertices=mesh["vertices"], triangles=mesh["triangles"], edges=()))


def _finish(shaded, xyz, lines, depths, width, height):
    """Satin light and depth-tested creases, masked to the source solids."""
    if not any(edges for _, edges in lines):
        return shaded
    light = G.QLinearGradient(width*.28, 0, width*.72, height)
    for at, rgba in ((0., (241,246,255,72)), (.32, (236,246,255,6)),
                     (.51, (18,27,45,30)), (.72, (255,247,229,17)), (1., (9,15,26,74))):
        light.setColorAt(at, Color(*rgba))
    painter = G.QPainter(shaded)
    try:
        painter.setCompositionMode(G.QPainter.CompositionMode_SourceAtop)
        painter.fillRect(shaded.rect(), light)
        painter.setRenderHint(G.QPainter.Antialiasing)
        for tag, edges in lines:
            if edges:
                path = _outlines(xyz, edges, depths, width, height)
                painter.strokePath(path, G.QPen(Color(10,15,25,32), 5.))
                painter.strokePath(path, G.QPen(Color(10,16,28,157), 2.4))
                painter.strokePath(path.translated(-.35,-.95), G.QPen(Color(255,255,251,192), 1.24))
    finally:
        painter.end()
    return shaded


def _render(layers, width, height, *, palette=None, identities=None, paints=None):
    """One depth pass for opaque display, independent passes for X-ray.

    Tint by object ID. Stroke only supplied STEP edges or hard creases on
    reference models. Internal triangle seams stay hidden.
    """
    xyz, indices, owners, lines = [], [], [], []
    for tag, points, triangles, edges in layers:
        start = len(xyz)
        xyz.extend(points)
        indices.extend(i+start for i in triangles)
        owners.extend([-1-tag]*(len(triangles)//3))
        lines.append((tag, tuple(i+start for i in edges)))
    pixels = bytearray(width*height) if identities is None else identities
    shaded, depths, _ = _surface(xyz, indices, width, height, owners, pixels,paints=paints)
    if paints:
        return _finish(shaded, xyz, lines, depths, width, height)
    raw = bytes(pixels)
    mask = G.QImage(raw, width, height, width, G.QImage.Format_Indexed8)
    table = palette or [0, Color(31,153,132,143).rgba(), Color(116,151,184,140).rgba(),
                        Color(240,63,24,210).rgba(), Color(208,151,70,155).rgba(),
                        Color(126,110,181,153).rgba()]
    mask.setColorTable(table)
    image = shaded.convertToFormat(G.QImage.Format_ARGB32_Premultiplied)
    painter = G.QPainter(image)
    try:
        painter.drawImage(0, 0, mask)
        mask.setColorTable([0] + [0xffffffff]*(len(table)-1))
        painter.setCompositionMode(G.QPainter.CompositionMode_DestinationIn)
        painter.drawImage(0, 0, mask)
        painter.setCompositionMode(G.QPainter.CompositionMode_SourceOver)
        painter.setRenderHint(G.QPainter.Antialiasing)
        for tag, edges in lines:
            if edges:
                ink = Color("#1a554b" if tag == 1 else "#3f5265")
                painter.strokePath(_outlines(xyz, edges, depths, width, height), G.QPen(ink, 1.1))
    finally:
        painter.end()
    return image


class FixtureView(W.QWidget):
    """Orbit the source pair. Localization comes only from the solid worker."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(240, 180)
        self.setFocusPolicy(Qt.StrongFocus)
        self._fit = action("Fit", self.fit, tip="Fit both STEP bodies (Home)")
        self._focus = action("Focus", self.focus_result, tip="Center the shared mesh or closest points (F)")
        self._xray = action("X-ray", self._refresh, tip="See through the bodies (X)")
        self._xray.setCheckable(True)
        for button, width in ((self._fit,48), (self._focus,66), (self._xray,62)):
            button.setParent(self)
            button.setFixedSize(width, 32)
        self.clear()

    def _refresh(self):
        self._cache = None
        self._translation_layers = None
        if self.moving and self._press is None:
            self.setAccessibleDescription(self._description+" "+self._motion_label()[0])
        self.update()

    def _reset_motion(self):
        self.setAccessibleName("Static STEP pair inspection")
        self._fit.setToolTip("Fit both STEP bodies (Home)")
        self._fit.setAccessibleName(self._fit.toolTip())
        self.moving = {}
        self.witness = None
        self.fraction = 0.

    def clear(self):
        self._reset_motion()
        self.part = self.fixture = self.offset = self.result = None
        self._shared = self._closest = ()
        self.subject = "Part"
        self._press = None
        self._xray.setChecked(False)
        for b in (self._fit, self._focus, self._xray):
            b.hide()
        self.setCursor(Qt.ArrowCursor)
        self.setAccessibleDescription("No pair")
        self.fit()

    def bind(self, primary, fixture, offset):
        self.clear()
        part = _project(primary.mesh)
        other = _project(fixture.mesh)
        offset = tuple(_triple(offset))
        self.part, self.fixture = part, other
        self._description = (f"Part {primary.name}. Fixture {fixture.name}. "
                             "Drag or use arrow keys to orbit. Shift-drag to pan. "
                             "Scroll to zoom. Home to fit. F to focus. X for X-ray.")
        self.setAccessibleDescription(self._description)
        self.setCursor(Qt.OpenHandCursor)
        self._xray.show()
        self._fit.show()
        self.set_offset(offset)
        return True

    def set_offset(self, offset):
        offset = tuple(_triple(offset))
        if not self.part or offset == self.offset:
            return
        self.clear_motion()
        self.offset = offset
        # Exact source bounds define the pivot, not asymmetric display vertices.
        a, b = self.part.bounds, self.fixture.bounds
        self.shift = tuple(x+d-y for x,d,y in zip(_middle(a),offset,_middle(b)))
        self.placed = tuple(v+self.shift[i%3] for i,v in enumerate(b))
        self.boxes = (_corners(a), _corners(self.placed))
        self.scene = _extent(self.boxes[0]+self.boxes[1])
        self._pan, self._zoom = Point(), 1.
        self.set_result(None)

    def set_subject(self, text):
        if text not in ("Part", "Final pocket"):
            raise ValueError("Invalid comparison subject")
        if self.subject != text:
            self.subject = text
            self.set_result(None)
            self.update()

    def set_result(self, result):
        # The request owner has checked the ticket for the current pair and
        # pose. Never substitute an intersection of boxes for missing mesh.
        if not self.part or (result is not None and result is self.result):
            return
        self.result = result
        if self.moving:
            return
        if self._pivot is not None:
            self._pivot = None
            self._zoom, self._pan = 1., Point()
        self._shared = self._closest = ()
        if result and result.kind == "overlap" and result.vertices and result.triangles:
            self._shared = tuple(zip(*[iter(result.vertices)]*3))
            self._xray.setChecked(True)
        elif result and result.kind in ("separated","uncertain"):
            self._closest = result.closest
        self._focus.setVisible(bool(self._shared or self._closest))
        self._refresh()

    def set_motion(self, moving, start, end):
        """Translate the supplied local meshes together in the part frame."""
        if not self.part or not moving or not moving.keys() <= MOVING.keys():
            raise ValueError("Expected a bound pair and moving display meshes")
        meshes = {key:_display_mesh(moving[key]) for key in MOVING if key in moving}
        start, end = tuple(_triple(start)), tuple(_triple(end))
        if not self.moving:
            self._static_xray = self._xray.isChecked()
        self.moving, self.start, self.end = meshes, start, end
        # The extents of a pure translation are covered by its two endpoints.
        self.boxes = self.boxes[:2] + tuple(
            tuple(_plus(pt, shift) for pt in _corners(mesh.bounds))
            for mesh in meshes.values() for shift in (start,end))
        self.scene = _extent(sum(self.boxes, ()))
        self._anchor = _middle(_extent(sum(self.boxes[2::2], ())))
        self._pivot, self._pan, self._zoom = None, Point(), 1.
        self._xray.setChecked(True)
        self.setAccessibleName("Illustrative STEP translation")
        self._fit.setToolTip("Fit the complete translation (Home)")
        self._fit.setAccessibleName(self._fit.toolTip())
        self.fraction = 0.
        self._translation_layers = None
        self.set_witness(None, 0.)

    def clear_motion(self):
        if not self.moving:
            return
        self._reset_motion()
        self.boxes = self.boxes[:2]
        self.scene = _extent(self.boxes[0]+self.boxes[1])
        self._pivot, self._pan, self._zoom = None, Point(), 1.
        self.setAccessibleDescription(self._description)
        static_result, self.result = self.result, None
        self.set_result(static_result)
        self._xray.setChecked(self._static_xray)

    def set_witness(self, component, fraction, common=None, points=(), *,
                    target="fixture", kind=None):
        """Bind one exact worker sample without changing the displayed pose."""
        witness = None
        if component is not None and kind != "unassessed":
            if component not in self.moving or target not in ("fixture", "part"):
                raise ValueError("Unknown witness pair")
            if common and not isinstance(common, Mapping):
                common = dict(vertices=common[0], triangles=common[1])
            mesh = _display_mesh(common) if common else None
            pair = tuple(tuple(_triple(p)) for p in points) if points else ()
            if (mesh and kind not in (None, "overlap")) or (
                    pair and (mesh or len(pair)!=2 or kind not in (None,"separated","uncertain"))):
                raise ValueError("Expected closest points or a common mesh matching the result")
            witness = _Witness(component, target, _fraction(fraction), mesh, pair, kind)
        self.witness = witness
        if self.moving:
            self._pose()

    def set_fraction(self, fraction):
        fraction = _fraction(fraction)
        if self.moving and self.fraction != fraction:
            self.fraction = fraction
            self._pose()

    def _pose(self):
        t = self.fraction
        self.translation = tuple(a+t*(b-a) for a,b in zip(self.start,self.end))
        self._shared = self._closest = ()
        if self.witness and t == self.witness.fraction:
            self._closest = self.witness.points
            if self.witness.mesh:
                self._shared = self.witness.mesh.xyz
        self._focus.setVisible(bool(self._shared or self._closest))
        self.setAccessibleDescription(self._description+" "+self._motion_label()[0])
        self._cache = None
        self.update()

    def fit(self):
        self._yaw, self._tilt = math.radians(37), math.radians(31)
        self._pivot = None
        self._pan, self._zoom = Point(), 1.
        self._refresh()

    def focus_result(self):
        if self._shared or self._closest:
            self._xray.setChecked(True)
            self._pivot = _middle(_extent(self._shared or self._closest))
            self._pan, self._zoom = Point(), 1.
            self._camera()
            region = [self._point(pt) - self._origin for pt in (self._shared or self._closest)]
            width = max(abs(p.x()) for p in region)*2
            height = max(abs(p.y()) for p in region)*2
            self._zoom = max(1., min(14., self.area.width()*.6/max(1., width),
                                      self.area.height()*.6/max(1., height)))
            self._refresh()

    def resizeEvent(self, event):
        for b, right in ((self._fit,58), (self._xray,123), (self._focus,192)):
            b.move(self.width()-right, 8)
        self._refresh()
        super().resizeEvent(event)

    def _zoom_by(self, steps, pivot):
        old = self._zoom
        self._zoom = max(.35, min(18., old*1.16**max(-8., min(8., steps))))
        delta = pivot - Rect(self.rect()).center()
        self._pan = delta - (delta-self._pan)*(self._zoom/old)
        self._refresh()

    def wheelEvent(self, event):
        delta = event.pixelDelta().y()/40 if event.pixelDelta().y() else event.angleDelta().y()/120
        self._zoom_by(delta, event.position())
        event.accept()

    def _rotate(self, dx, dy):
        self._yaw = (self._yaw + dx) % math.tau
        self._tilt = max(-math.pi/2, min(math.pi/2, self._tilt + dy))
        self._refresh()

    def keyPressEvent(self, event):
        key = event.key()
        if key == Qt.Key_Home:
            self.fit()
        elif key == Qt.Key_F:
            self.focus_result()
        elif key == Qt.Key_X and self.part:
            self._xray.click()
        elif key in (Qt.Key_Plus, Qt.Key_Equal, Qt.Key_Minus):
            self._zoom_by(-1 if key == Qt.Key_Minus else 1, Rect(self.rect()).center())
        elif key in (Qt.Key_Left, Qt.Key_Right, Qt.Key_Up, Qt.Key_Down):
            dx, dy = (key == Qt.Key_Right)-(key == Qt.Key_Left), (key == Qt.Key_Up)-(key == Qt.Key_Down)
            if event.modifiers() & Qt.ShiftModifier:
                self._pan += Point(dx*20, -dy*20)
                self._refresh()
            else:
                self._rotate(dx*.15,dy*.15)
        else:
            return super().keyPressEvent(event)
        event.accept()

    def mousePressEvent(self, event):
        if self.part and event.button() in (Qt.LeftButton, Qt.RightButton, Qt.MiddleButton):
            self.setFocus(Qt.MouseFocusReason)
            self._press = event.position()
            self._panning = event.button()!=Qt.LeftButton or bool(event.modifiers() & Qt.ShiftModifier)
            self.setCursor(Qt.ClosedHandCursor)
            event.accept()

    def mouseMoveEvent(self, event):
        if self._press is not None:
            delta = event.position()-self._press
            self._press = event.position()
            if self._panning:
                self._pan += delta
                self._refresh()
            else:
                self._rotate(delta.x()*.008,-delta.y()*.008)
            event.accept()

    def mouseReleaseEvent(self, event):
        if self._press is not None:
            self._press = None
            self.setCursor(Qt.OpenHandCursor)
            self.update()
            event.accept()

    def _camera(self):
        self.area = Rect(self.rect()).adjusted(*getattr(self,"_margins",(0,44,0,-44)))
        a, b = math.cos(self._yaw), math.sin(self._yaw)
        c, d = math.cos(self._tilt), math.sin(self._tilt)
        self._basis = ((a,b,0.),(b*d,-a*d,-c),(b*c,-a*c,d))
        # Articulated models retain their last fitted world frame while an
        # axis moves. A static inspection always fits the current bodies.
        boxes, scene = getattr(self, "_frame_bounds", None) or (self.boxes, self.scene)
        self._center = self._pivot or _middle(scene)
        # Use each projected box separately. The outer 3D union can contain
        # large empty corners and leave an off-center part unnecessarily tiny.
        self._origin, self._scale = Point(), 1.
        bounds = G.QPolygonF([self._point(pt) for box in boxes for pt in box]).boundingRect()
        self._scale = self._zoom * min((self.area.width()-55)/bounds.width(),
                                       (self.area.height()-24)/bounds.height())
        self._origin = self.area.center()+self._pan
        if not self._pivot:
            self._origin -= bounds.center()*self._scale

    def _point(self, xyz):
        x,y,z = (p-o for p,o in zip(xyz,self._center))
        (a,b,_), (d,e,f), _ = self._basis
        return self._origin + Point(a*x+b*y, d*x+e*y+f*z)*self._scale

    def _projection(self):
        budget = getattr(self, "_raster_limit", 1152)
        ratio = min(getattr(self, "_sampling", 1.6), budget / max(self.area.width(), self.area.height()))
        w, h = round(self.area.width()*ratio), round(self.area.height()*ratio)
        origin = (self._origin-self.area.topLeft())*ratio
        ox, oy = origin.x(), origin.y()
        scale = self._scale*ratio
        (a,b,_), (d,e,f), (g,j,k) = self._basis

        def project(points, shift=ZERO):
            x0,y0,z0 = (s-o for s,o in zip(shift,self._center))
            x1 = ox + (a*x0+b*y0)*scale
            y1 = oy + (d*x0+e*y0+f*z0)*scale
            z1 = (g*x0+j*y0+k*z0)*scale
            return [(x1+(a*x+b*y)*scale, y1+(d*x+e*y+f*z)*scale, z1+(g*x+j*y+k*z)*scale)
                    for x,y,z in points]
        return project,w,h

    def _raster(self):
        project,w,h=self._projection()
        # Under orthographic projection a translation shifts every pixel by the
        # same vector. Reuse full X-ray layers during a seek. If zoom or pan
        # clips a moving layer, rasterize the new pose instead.
        if self._translation_layers:
            anchor, fixed, moving = self._translation_layers
            delta = self._point(self.translation)-anchor
            layers = fixed+[(image,opacity,delta) for image,opacity in moving]
        else:
            part = 1, project(self.part.xyz), self.part.triangles, self.part.edges
            other = 2, project(self.fixture.xyz,self.shift), self.fixture.triangles, self.fixture.edges
            bodies = [(MOVING[k][0], project(m.xyz,self.translation), m.triangles,m.edges)
                      for k,m in self.moving.items()]
            if not self._xray.isChecked():
                return [(_render((part,other,*bodies),w,h), 1., Point())]
            fixed = [(_render((other,),w,h), .58 if bodies else .44, Point()),
                     (_render((part,),w,h), .38 if bodies else .55, Point())]
            moving = [(_render((body,),w,h), .82) for body in bodies]
            layers = fixed+[(image,opacity,Point()) for image,opacity in moving]
            if bodies and all(self.area.adjusted(2,2,-2,-2).contains(self._point(pt))
                              for box in self.boxes[2:] for pt in box):
                self._translation_layers = self._point(self.translation), fixed, moving
        if self._shared:
            triangles = self.witness.mesh.triangles if self.moving else self.result.triangles
            common = 3, project(self._shared), triangles, ()
            layers.append((_render((common,),w,h), 1.,Point()))
        return layers

    def _wire(self, p):
        # Keep orbit interactive. Only draw original edges on the stationary pair.
        for mesh, shift, ink in ((self.fixture,self.shift,FIXTURE), (self.part,ZERO,PART)):
            projected = {}
            path = G.QPainterPath()
            for i, key in enumerate(mesh.edges):
                if key not in projected:
                    projected[key] = self._point(tuple(x+y for x,y in zip(mesh.xyz[key], shift)))
                (path.lineTo if i%2 else path.moveTo)(projected[key])
            p.strokePath(path, G.QPen(Color(ink), .9))
        # Worker display meshes have no source edge indices.
        for key, mesh in self.moving.items():
            box = tuple(_plus(pt,self.translation) for pt in _corners(mesh.bounds))
            self._draw_box(p,box,MOVING[key][1])

    def _draw_box(self,p,box,ink):
        p.setPen(G.QPen(Color(ink), 1., Qt.DashLine))
        for i, point in enumerate(box):
            for step in (1,2,4):
                if not i & step:
                    p.drawLine(self._point(point), self._point(box[i+step]))

    def _path(self,p):
        a = self._point(self._anchor)
        b = a + self._point(self.end)-self._point(self.start)
        if (a-b).manhattanLength() < 8:
            return
        p.setPen(G.QPen(Color(255,255,255,146), 3))
        p.drawLine(a,b)
        p.setPen(G.QPen(Color(55,62,78,175), 1.3, Qt.DashLine))
        p.drawLine(a,b)
        p.setBrush(Color(PAPER))
        p.setPen(G.QPen(Color(MUTED),1.2))
        p.drawEllipse(a,3.5,3.5)
        p.drawRect(Rect(b-Point(3,3),C.QSizeF(6,6)))
        p.setBrush(Color("#344456"))
        p.setPen(G.QPen(Color("white"),1.5))
        p.drawEllipse(a+(b-a)*self.fraction,4.2,4.2)
        p.setBrush(Qt.NoBrush)

    def _markers(self,p):
        if self._closest:
            a,b = map(self._point, self._closest)
            near = (self.witness if self.moving else self.result).kind == "uncertain"
            inks = (PART,FIXTURE)
            if self.moving:
                inks = MOVING[self.witness.component][1], PART if self.witness.target=="part" else FIXTURE
            p.setPen(G.QPen(Color("white"), 4))
            p.drawLine(a,b)
            p.setPen(G.QPen(Color(AMBER if near else "#203541"), 1.6, Qt.DashLine))
            p.drawLine(a,b)
            p.setPen(G.QPen(Color("white"), 2))
            for point,ink in zip((a,b),inks):
                p.setBrush(Color(AMBER if near else ink))
                p.drawEllipse(point, 5.,5.)
            p.setBrush(Qt.NoBrush)
            if near:
                p.setPen(G.QPen(Color(AMBER), 1.5, Qt.DashLine))
                p.drawEllipse((a+b)/2, 11.,11.)
        elif self._shared and self.moving and self._xray.isChecked():
            area = G.QPolygonF([self._point(pt) for pt in self._shared]).boundingRect()
            if max(area.width(),area.height()) < 22:
                p.setPen(G.QPen(Color(SHARED),1.5))
                p.drawEllipse(area.center(), 15.,15.)
        elif not self._shared and not self.moving:
            for box, ink in zip(self.boxes,(PART,FIXTURE)):
                self._draw_box(p,box,ink)

    def _motion_label(self):
        pose = f"{self.fraction:.1%}".replace(".0%","%")
        if self._press is not None and self._cache is None:
            return "STEP edges · Moving bounds", MUTED
        if not self.witness or self.fraction != self.witness.fraction:
            return f"Illustrative translation · {pose}", MUTED
        pair = f"{self.witness.component.title()} and {self.witness.target} · "
        if self._shared:
            if self._xray.isChecked():
                return pair + f"Shared volume at {pose}", SHARED
            return pair + "Shared mesh hidden", MUTED
        if self.witness.kind == "uncertain":
            return pair + f"Uncertain at {pose}", AMBER
        if self._closest:
            return pair + f"Closest points at {pose}", MUTED
        return pair + "Highlight unavailable", MUTED

    def _legend(self):
        return [("Part",PART),("Fixture",FIXTURE)]+[(k.title(),MOVING[k][1]) for k in self.moving]

    def _labels(self,p):
        font = self.font()
        font.setPixelSize(12)
        p.setFont(font)
        origin = Point(20, 24)
        legend = self._legend()
        for text, ink in legend:
            if origin.x()+18+p.fontMetrics().horizontalAdvance(text) > self.width()-196:
                break
            p.setPen(Qt.NoPen)
            p.setBrush(Color(ink))
            swatch = Rect(origin.x(),18,12,12)
            if text.lower() in self.moving:
                p.drawEllipse(swatch)
            else:
                p.drawRoundedRect(swatch, 3, 3)
            p.setPen(Color("#28343c"))
            p.drawText(origin+Point(18,4),text)
            origin += Point(max(66,34+p.fontMetrics().horizontalAdvance(text)),0)
        p.setBrush(Qt.NoBrush)
        if not self.moving and self.subject != "Part" and self.width() > 510:
            p.setPen(Color(MUTED))
            p.drawText(origin+Point(17,4),f"{self.subject} check")
        if self.moving:
            label, ink = self._motion_label()
        elif self._press is not None and self._cache is None:
            label, ink = "STEP edges", MUTED
        elif self._shared:
            label, ink = ("Shared volume · X-ray", SHARED) if self._xray.isChecked() else ("Shared mesh hidden", MUTED)
        elif self._closest:
            label, ink = ("Within uncertainty band", AMBER) if self.result.kind=="uncertain" else ("Closest points", MUTED)
        else:
            label, ink = "Dashed lines · body bounds only", AMBER
        if not self.moving and self.subject != "Part" and (self._shared or self._closest):
            label = self.subject + " · " + label
        p.setPen(Color(ink))
        if self.width()-180 < p.fontMetrics().horizontalAdvance(label):
            p.drawText(Rect(6,self.height()-41,self.width()-12,30), Qt.AlignCenter,
                       p.fontMetrics().elidedText(label,Qt.ElideMiddle,self.width()-12))
            return
        p.drawText(Rect(80,self.height()-41,self.width()-180,30), Qt.AlignCenter,label)
        origin = Point(43,self.height()-42)
        for unit, name, ink in zip(zip(*self._basis), "XYZ", ("#b74a3c","#0a776c","#4573a5")):
            ray = Point(*unit[:2])
            if ray.manhattanLength() > .1:
                p.setPen(G.QPen(Color(ink),1.6))
                p.drawLine(origin,origin+ray*23)
                p.drawText(origin+ray*34+Point(-4,4),name)
        size = 72/self._scale
        base = 10**math.floor(math.log10(size))
        mm = max(n*base for n in (1,2,5) if n*base <= size)
        span = mm*self._scale
        p.setPen(G.QPen(Color(MUTED),1.))
        end = Point(self.width()-19,self.height()-18)
        p.drawLine(end-Point(span,0),end)
        for x in (end,end-Point(span,0)):
            p.drawLine(x-Point(0,3),x+Point(0,3))
        p.drawText(Rect(end.x()-span/2-56,end.y()-24,112,20),Qt.AlignCenter,f"{mm:g} mm")

    def _backdrop(self,p):
        drafting_surface(p,self.rect())

    def _underlay(self,p):
        pass

    def paintEvent(self, event):
        p = G.QPainter(self)
        try:
            self._backdrop(p)
            if not self.part:
                return
            p.setRenderHint(G.QPainter.Antialiasing)
            p.setRenderHint(G.QPainter.SmoothPixmapTransform)
            self._camera()
            self._underlay(p)
            p.save()
            p.setClipRect(self.area)
            if self.moving:
                self._path(p)
            if self._press is not None and self._cache is None:
                self._wire(p)
            else:
                if self._cache is None:
                    self._cache = self._raster()
                for image, opacity, delta in self._cache:
                    p.setOpacity(opacity)
                    p.drawImage(self.area.translated(delta), image)
                p.setOpacity(1.)
            self._markers(p)
            p.restore()
            self._labels(p)
            if self.hasFocus():
                p.setPen(G.QPen(Color(getattr(self,"focus_color",PART)),1.5))
                p.drawRoundedRect(self.rect().adjusted(2,2,-2,-2),5,5)
        finally:
            p.end()
        if self.moving:
            # Sections, zoom and drag can change witness visibility during painting.
            description = self._description+" "+self._motion_label()[0]
            if self.accessibleDescription() != description:
                self.setAccessibleDescription(description)

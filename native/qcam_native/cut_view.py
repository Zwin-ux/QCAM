"""Project each opening and the active virtual disk onto the existing STEP view."""
import math

from qcam_core.simulation import contour, frame
from .camera_controls import presets, sync_projection
from .design import PLATE
from . import instruments
from .orbit_view import OrbitView, VIEWS
from .qt_compat import Qt, QtCore as C, QtGui as G
from .setup_widgets import action


_VIEWS = {"Iso": "Isometric", "XY": "Top", "XZ": "Front", "YZ": "Right"}
_ANGLES = {key: VIEWS[name] for key, name in _VIEWS.items()}


def _cross(a, b):
    return tuple(a[i-2]*b[i-1] - a[i-1]*b[i-2] for i in range(3))


def _plane(hole, project):
    # Build the local drawing frame from the verified cylinder, never screen X/Y.
    n = hole.axis
    seed = min(((1,0,0), (0,1,0), (0,0,1)), key=lambda s: abs(sum(a*b for a,b in zip(s,n))))
    axis = _cross(n, seed)
    length = math.hypot(*axis)
    u = hole.direction if hole.kind in ("Through slot", "Blind slot", "Pocket") else tuple(x / length for x in axis)
    v = _cross(n, u)
    origin = project(hole.center)
    def direction(vector):
        return project(tuple(a+b for a,b in zip(hole.center, vector))) - origin
    a, b = direction(u), direction(v)
    return origin, a, b, direction(n)


def _rim(center, a, b, radius):
    path = G.QPainterPath()
    path.addEllipse(C.QPointF(), radius, radius)
    return G.QTransform(a.x(), a.y(), b.x(), b.y(), center.x(), center.y()).map(path)


def _extrusion(points, drop):
    """Union of a profile, translated profile and leading wall faces."""
    def cross(a, b):
        return a.x()*b.y() - a.y()*b.x()

    outline = list(points)
    if sum(cross(a,b) for a,b in zip(outline, outline[1:]+outline[:1])) < 0:
        outline.reverse()
    path = G.QPainterPath()
    path.setFillRule(Qt.WindingFill)
    path.addPolygon(G.QPolygonF(outline))
    path.addPolygon(G.QPolygonF([a+drop for a in outline]))
    for a,b in zip(outline,outline[1:]+outline[:1]):
        if cross(b-a,drop) > 0:
            path.addPolygon(G.QPolygonF([a,b,b+drop,a+drop]))
    return path


def _corner_profiles(h, radius, center, u, v):
    """Keep four disjoint wedges. Shared tangent edges have no residual area."""
    def arc(r):
        offset = center + u*(sx*(h.length/2-r)) + v*(sy*(h.width/2-r))
        if r == 0:
            return [offset]
        return [offset + (u*math.cos(a)+v*math.sin(a))*r
                for a in ((quarter+i/48)*math.pi/2 for i in range(49))]

    for quarter,(sx,sy) in enumerate(((1,1),(-1,1),(-1,-1),(1,-1))):
        yield arc(h.radius)+arc(radius)[::-1]


def _pocket_layers(p, c, state, center, u, v, normal, rim):
    """One analytic layer in local or STEP projection. No point trajectory."""
    points = [center+u*x+v*y for x,y in contour(c,state,192)]
    layer = G.QPainterPath()
    layer.addPolygon(G.QPolygonF(points))
    layer.closeSubpath()
    depth = -normal*state.depth
    stop = -normal*c.limit_depth
    plan = normal.isNull()
    p.save()
    try:
        if not plan and c.limit_depth < c.hole.depth:
            # The complete footprint below the maximum layer is unresolved.
            slab = _extrusion(rim.toFillPolygon(), -normal*(c.hole.depth-c.limit_depth))
            slab.translate(stop)
            p.save()
            try:
                if state.depth > 0:
                    # The slab's projected faces overlap. Subtracting the layer
                    # as a path can drop entire faces at some zoom levels.
                    mask = G.QPainterPath()
                    mask.setFillRule(Qt.OddEvenFill)
                    mask.addRect(slab.boundingRect().adjusted(-1,-1,1,1))
                    mask.addPath(layer.translated(depth))
                    p.setClipPath(mask, Qt.IntersectClip)
                p.fillPath(slab,G.QColor(245,171,72,106))
                p.fillPath(slab,G.QBrush(G.QColor(146,82,12,104),Qt.BDiagPattern))
            finally:
                p.restore()
            p.strokePath(rim.translated(stop),G.QPen(G.QColor("#a85e14"),1.,Qt.DashLine))
        if state.depth > 0:
            if not plan:
                p.fillPath(_extrusion(points,depth),G.QColor(0,147,124,58))
            p.fillPath(layer.translated(depth),G.QColor(34,187,159,126))
        if c.limit_radius > c.hole.radius:
            # Only the corners ABOVE the short-depth slab belong to this term.
            p.setPen(G.QPen(G.QColor("#98520c"),1.))
            p.setBrush(G.QColor("#efb468"))
            for wedge in _corner_profiles(c.hole,c.limit_radius,center,u,v):
                if not plan:
                    p.fillPath(_extrusion(wedge,stop),G.QColor(248,172,75,118))
                p.drawPolygon(G.QPolygonF(wedge))
        pen = G.QPen(G.QColor("#006d5d"),1.5,Qt.SolidLine if state.depth else Qt.DashLine)
        p.strokePath(layer.translated(depth),pen)
    finally:
        p.restore()


class CutView(OrbitView):
    study = None
    index = 0
    fraction = 0.
    final_coverage = False
    picked = C.Signal(int)

    def __init__(self):
        super().__init__()
        self.setAccessibleName("Opening simulation on the STEP model")
        self.facePicked.connect(self._pick_face)
        self.hits = []
        self._hit_frame = None
        self._locator = None
        self.cameras = {}
        self._fit.show()
        self._fit.setAccessibleName("Fit openings to the window")
        self.setToolTip("Click an opening · Drag to orbit · Shift-drag to pan · F frames the opening · Home fits")

    def add_cameras(self, pause):
        self._pause = pause
        self.cameras = presets(self._camera, style="resetView")
        for i, control in enumerate(self.cameras.values()):
            control.setParent(self)
            control.setGeometry(12 + 42*i, 8, 39, 32)
        for name, x, tip in (("Frame", 180, "Frame selected feature   F"),
                             ("Entry", 245, "Look along the opening axis and frame its entry")):
            control = action(name, lambda key=name: self._camera(key), "resetView", tip)
            control.setParent(self)
            control.setGeometry(x, 8, 62, 32)
            self.cameras[name] = control
        self.cameras["Fit"] = self._fit
        self._fit.setToolTip("Fit the part in the current projection   Home")
        self.cameraChanged.connect(self.sync_camera)
        self.sync_camera()

    def set_part(self, part, generation):
        if not super().set_part(part, generation):
            return False
        self.hits = []
        self._locator = self._hit_frame = None
        self.setAccessibleDescription(self.toolTip())
        self.sync_camera()
        return True

    def _model_title(self):
        return "" if self.cameras else super()._model_title()

    def _selected(self):
        if self.study and self._mesh and 0 <= self.index < len(self.study.choices):
            return self.study.choices[self.index].hole
        return None

    def sync_camera(self):
        if self.cameras:
            sync_projection(self.cameras, _ANGLES, *self._rotation)
            h = self._selected()
            self.cameras["Frame"].setEnabled(bool(h and h.faces))
            self.cameras["Entry"].setEnabled(bool(h and h.faces and not h.reason))

    def reveal_selection(self):
        """Keep the camera for a visible target, recenter an explicit offscreen jump."""
        h = self._selected()
        if not h or not h.faces:
            return
        self._ensure_model()
        point = self._face_bounds().center() if h.reason and self._faces else self._model_point(h.center)
        if not C.QRectF(self.rect()).adjusted(12, 54, -12, -54).contains(point):
            self.frame_selection()

    def camera_pose(self):
        return self._rotation, self._view_name, self._zoom, C.QPointF(self._pan), self._anchor

    def restore_camera(self, pose):
        angles, name, self._zoom, self._pan, self._anchor = pose
        self._orient(angles, name)

    def _camera(self, name):
        if name in _VIEWS:
            self.look(_VIEWS[name])
        elif name == "Frame":
            self.frame_selection()
        elif name == "Entry":
            h = self._selected()
            if not h or h.reason or not h.faces:
                return
            self._pause()
            self.look("Entry", h.axis)
            self._frame_faces(h.faces)
        self.setFocus(Qt.OtherFocusReason)

    def frame_selection(self):
        h = self._selected()
        if h and h.faces:
            if self.cameras:
                self._pause()
            self._frame_faces(h.faces)

    def keyPressEvent(self, event):
        if self.cameras and (name := instruments.projection_key(event)):
            self._camera(name)
            event.accept()
            return
        super().keyPressEvent(event)

    def _pick_face(self, generation, face):
        if self.study and generation == self.generation:
            for i, decision in enumerate(self.study.choices):
                if face in decision.hole.faces:
                    self.picked.emit(i)
                    break

    def _projection(self):
        return self.generation, id(self.study), self.size(), self.camera_pose()

    def _click(self, event):
        # A drag beginning on an opening must orbit without first jumping to it.
        # No picking against stale hit geometry after a camera change.
        if not 42 <= event.position().y() < self.height()-42:
            return
        if self._hit_frame != self._projection():
            self.repaint()
        if self._hit_frame == self._projection():
            for i, path in reversed(self.hits):
                if path.contains(event.position()):
                    self.picked.emit(i)
                    event.accept()
                    return
        super()._click(event)

    def _annotations(self, p, project, axis):
        self.hits = []
        self._hit_frame = self._projection()
        if not self.study:
            return
        p.save()
        try:
            active = None
            for i, c in enumerate(self.study.choices):
                if c.hole.reason:
                    continue
                center, a, b, normal = _plane(c.hole, project)
                if c.slot or c.hole.kind == "Pocket":
                    width = c.hole.diameter
                    length = width+c.hole.span if c.slot else c.hole.length
                    r = width/2 if c.slot else c.hole.radius
                    local = G.QPainterPath()
                    local.addRoundedRect(C.QRectF(-length/2, -width/2, length, width), r, r)
                    path = G.QTransform(a.x(), a.y(), b.x(), b.y(), center.x(), center.y()).map(local)
                else:
                    path = _rim(center, a, b, c.hole.diameter/2)
                self.hits.append((i, path))
                if self.index == i:
                    active = (c, center, a, b, normal, path)
                complete = self.final_coverage or i < self.index or (i == self.index and self.fraction == 1)
                ink = "#007a68" if c.tool else "#ad590f"
                p.setPen(G.QPen(G.QColor(ink), 1.4, Qt.SolidLine if c.tool else Qt.DashLine))
                material = G.QColor("#8d9c9d")
                if c.partial:
                    material = G.QColor(142,155,162,95)
                elif not c.tool:
                    material = G.QColor("#efc98f")
                elif complete:
                    material = G.QColor(43, 186, 153, 50)
                p.setBrush(material)
                p.drawPath(path)
                if complete and c.pocket and c.disk and i != self.index:
                    _pocket_layers(p,c,frame(c,1.),center,a,b,normal,path)
            if active:
                self._disk(p, *active)
            elif self._faces and self.cameras:
                self._mark_faces(p)
        finally:
            p.restore()

    def _face_bounds(self):
        """Screen extent of recorded mesh vertices, including occluded ones."""
        image = self._cache[0]
        key = self.generation, self._rotation, self._faces, image.size()
        if not self._locator or self._locator[0] != key:
            x0 = y0 = math.inf
            x1 = y1 = -math.inf
            for face in self._faces:
                for i in self._mesh.spans[face]:
                    for vertex in self._mesh.triangles[i:i+3]:
                        x, y, _ = self._projected[vertex]
                        x0, x1 = min(x, x0), max(x, x1)
                        y0, y1 = min(y, y0), max(y, y1)
            self._locator = key, C.QRectF(x0, y0, x1-x0, y1-y0)
        bounds = self._locator[1]
        target = self._target(image)
        ratio = target.width() / image.width()
        return C.QRectF(target.topLeft() + bounds.topLeft()*ratio, bounds.size()*ratio)

    def _mark_faces(self, p):
        # Use the selection color and no material fill. A projected box cannot
        # establish an entry, an axis, visibility or the shape of an opening.
        bounds = self._face_bounds().adjusted(-4, -4, 4, 4)
        area = C.QRectF(self.rect()).adjusted(6, 45, -6, -45)
        visible = area.intersects(bounds)
        caption = "Projected bounds" if visible else "Outside view · F to frame"
        if len(self._faces) == 1:
            caption = f"F{next(iter(self._faces))+1}   ·   " + caption
        ink = G.QColor(PLATE.primary)
        p.setBrush(Qt.NoBrush)
        if visible:
            p.setPen(G.QPen(G.QColor("#ffffff"), 3))
            p.drawRect(bounds)
            p.setPen(G.QPen(ink, 1.5, Qt.DashLine))
            p.drawRect(bounds)
        width = p.fontMetrics().horizontalAdvance(caption) + 16
        side = area.left()+6 if bounds.center().x() > area.center().x() else area.right()-width-6
        top = area.top()+4 if bounds.center().y() > area.center().y() else area.bottom()-28
        tag = C.QRectF(side, top, width, 24)
        if visible and not bounds.intersects(tag):
            point = C.QPointF(min(bounds.right(), max(bounds.left(), tag.center().x())),
                              min(bounds.bottom(), max(bounds.top(), tag.center().y())))
            p.setPen(G.QPen(G.QColor("#ffffff"), 3))
            p.drawLine(point, tag.center())
            p.setPen(G.QPen(ink, 1))
            p.drawLine(point, tag.center())
            p.setBrush(ink)
            p.drawEllipse(point, 2.5, 2.5)
        p.setPen(G.QPen(ink, 1))
        p.setBrush(G.QColor("#ffffff"))
        p.drawRoundedRect(tag, 4, 4)
        p.drawText(tag, Qt.AlignCenter, caption)

    def _disk(self, p, c, center, a, b, normal, path):
        amber = G.QColor("#a0500a")
        p.setBrush(Qt.NoBrush)
        p.setPen(G.QPen(G.QColor("#ffffff"), 4.6))
        p.drawPath(path)
        p.setPen(G.QPen(G.QColor("#026856") if c.tool else amber, 2.3))
        p.drawPath(path)
        if c.pocket and c.disk:
            _pocket_layers(p,c,frame(c,self.fraction),center,a,b,normal,path)
            return
        if not c.tool:
            return
        state = frame(c, self.fraction)
        is_offset_slot = state.slot_radius_mm is not None
        if state.depth and (self.fraction < 1 or is_offset_slot):
            points = [center + a*x + b*y for x,y in contour(c, state)]
            if is_offset_slot and not normal.isNull():
                drop = -normal * state.depth
                p.fillPath(_extrusion(points, drop), G.QColor(0, 147, 124, 58))
                points = [point + drop for point in points]
            p.setBrush(G.QColor(18, 186, 151, 110))
            p.setPen(Qt.NoPen)
            p.drawPolygon(G.QPolygonF(points))
        if self.fraction == 1 or state.angle is None or state.offset is None:
            return
        point = center + (a*math.cos(state.angle) + b*math.sin(state.angle))*state.offset
        tip = point - normal*state.depth
        # The colored band is the declared cutting length only, projected as
        # an x-ray. The model remains the unchanged, finished STEP underneath.
        end = tip + normal*c.tool.flute
        r = c.size/2
        side = C.QPointF(-normal.y(), normal.x())
        extent = math.hypot(side.x(), side.y())
        if extent > 1e-7:
            edge = side/extent * (r*math.sqrt((a.x()**2+b.x()**2+normal.x()**2)))
            wash = G.QLinearGradient(tip, end)
            wash.setColorAt(0, G.QColor(0, 99, 86, 194))
            wash.setColorAt(1, G.QColor(54, 185, 162, 85))
            p.setBrush(wash)
            p.setPen(G.QPen(G.QColor("#167463"), 1.1))
            p.drawPolygon(G.QPolygonF([tip+edge, end+edge, end-edge, tip-edge]))
        p.setPen(G.QPen(G.QColor("#087965"), 1.3))
        p.setBrush(G.QColor("#c2f1e7"))
        p.drawPath(_rim(end, a, b, r))
        p.setBrush(G.QColor(7, 109, 91, 185))
        p.setPen(G.QPen(G.QColor("#eafffa"), 1.3))
        p.drawPath(_rim(tip, a, b, r))

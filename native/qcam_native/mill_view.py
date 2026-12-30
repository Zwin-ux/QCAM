"""Orthographic program-space drawing. Picking and rendering share one projection."""
from bisect import bisect_left
from math import cos, sin, radians, log10, floor, hypot
from operator import attrgetter

from qcam_core.mill_feed import Feed, MARK_LIMIT
from qcam_core.mill_plot import Segment

from .qt_compat import Qt, QtCore as C, QtGui as G, QtWidgets as W, Signal
from .studio import drafting_surface
from .instruments import ViewCube, footprint, projection_key
from .mill_feed import SEGMENT_LIMIT, UNAVAILABLE, feed_image, zoom_hint

Point = C.QPointF
Rect = C.QRectF
Color = G.QColor
INK = "#233955"
COLOR = {"rapid": "#916124", "feed": "#14796e", "arc": "#1956bd"}
PICK = "#b73213"
LOOK = {"Iso": (-32., 32.), "XY": (0., 90.), "XZ": (0., 0.), "YZ": (-90., 0.)}
_INDEX = attrgetter("index")


def _gap(p, a, b):
    x, y = b.x() - a.x(), b.y() - a.y()
    dx, dy = p.x() - a.x(), p.y() - a.y()
    length = x*x + y*y
    t = 0. if length == 0 else max(0., min(1., (x*dx + y*dy) / length))
    return hypot(dx - t*x, dy - t*y)


def _nice(units):
    whole = 10.**floor(log10(max(1e-12, units)))
    return whole * max(value for value in (1, 2, 5, 10) if value <= max(1., units / whole))


def _pen(ink, width, dashed=False):
    pen = G.QPen(Color(ink), width)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    if dashed:
        pen.setDashPattern([4., 3.5])
    return pen


class PathView(W.QWidget):
    plan_only = False
    focus_requested = Signal()
    layers_changed = Signal()
    picked = Signal(int)
    step = Signal(int)
    play = Signal()
    changed = Signal()
    pinned = Signal()
    feed_pick = Signal()
    feed_hint = Signal(str)
    jump_cut = Signal(int)

    def __init__(self):
        super().__init__()
        self.setSizePolicy(W.QSizePolicy.Expanding, W.QSizePolicy.Expanding)
        self.setMinimumSize(215, 180)
        self.setCursor(Qt.OpenHandCursor)
        self.setMouseTracking(True)
        self.probe_pos = None
        self.pin = None
        self.feed_marker = False
        self.feed_active = False
        self._feed_surface = None
        self._feed_unavailable = False
        self._clear_feed_drawing()
        # Slices have one documented direction per plane, including XY plan.
        self.cube = ViewCube(self,self.view,signed=False)
        self.cube.setToolTip("X selects YZ, Y selects XZ, Z selects XY. Click again for Iso.  1–4")
        self.cube.hide()
        self.playing = False
        self._settle = C.QTimer(self)
        self._settle.setSingleShot(True)
        self._settle.timeout.connect(self.redraw)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName("Virtual Mill path in program coordinates")
        self._detail = None
        self._samples = {}
        self.plot = None
        self.frame_plot = None
        self.index = -1
        self.yaw, self.pitch = LOOK["Iso"]
        self.zoom, self.pan = 1., Point()
        self.scale = 1.
        self.units = "mm"
        self.visible_kinds = set(COLOR)
        self.history_only = False
        self._press = None
        self._drag = False
        self._cache = None
        self._hits = ()
        self._on_screen = {}
        self._last = None
        self._message = "No path in this view"
        self._selected_message = ""
        self._is_move = False
        self.overlay = None
        self.surface = None
        self.point = None
        self.setToolTip("Pick a path to inspect its event. Drag to orbit. Shift-drag to pan. "
                        "Scroll to zoom. F frames a motion. Home fits the path. Left and Right step.")

    def bind(self, plot, message="", overlay=None, keep_view=False):
        self.set_feed(active=False)
        self.clear_pin()
        self._detail = None
        self._samples = {}
        self.plot = plot
        self.overlay = overlay
        self.frame_plot = None
        self.surface = None
        self.point = None
        self.index = -1
        self._message = message or "No measured positions in this view"
        if not keep_view:
            self.yaw, self.pitch = LOOK["Iso"]
            self.zoom, self.pan = 1., Point()
        self._last = None
        self._is_move = False
        self._press = None
        self.redraw()

    def _clear_feed_drawing(self):
        self.feed_frame = self.feed_segment = None
        self._feed_image = self._feed_projection = None

    def _feed_ready(self):
        return bool(self.surface and self.surface.mode in ("stock", "depth")
                    and self.plot and self.plot.bounds and self.pitch == 90. and self.yaw % 360 == 0.)

    def _feed_matches(self, frame, segment):
        if (not isinstance(frame, Feed) or not isinstance(segment, Segment)
                or self.surface.result is not frame.result or not self._is_move
                or not frame.index == segment.index == self.surface.cursor.index == self.index
                or segment.kind not in ("feed", "arc") or not 1 <= len(segment.points) <= SEGMENT_LIMIT + 1
                or segment.points[-1] != self.point or frame.count != len(frame.ids)):
            return False
        if frame.marks is None:
            if frame.count <= MARK_LIMIT:
                return False
        elif frame.count > MARK_LIMIT or len(frame.marks) != frame.count:
            return False
        segments = self.plot.segments
        rank = bisect_left(segments, frame.index, key=_INDEX)
        return rank < len(segments) and segments[rank] is segment

    def set_feed(self, *, active, frame=None, segment=None):
        """Attach one selected feed, or clear the drawing on every other selection."""
        ready = bool(active and self._feed_ready())
        valid = not active or ready and (frame is None and segment is None or self._feed_matches(frame, segment))
        if not ready or not valid or self.feed_frame is not frame or self.feed_segment is not segment:
            self._clear_feed_drawing()
        self.feed_active = ready
        self._feed_surface = self.surface if ready else None
        self._feed_unavailable = ready and not valid
        if ready and valid:
            self.feed_frame, self.feed_segment = frame, segment
        self.update()
        return bool(valid)

    def _paint_feed(self, painter):
        if not self.feed_active:
            return ""
        if self.surface is not self._feed_surface or not self._feed_ready():
            self.set_feed(active=False)
            return ""
        frame, segment = self.feed_frame, self.feed_segment
        if frame is None:
            return UNAVAILABLE if self._feed_unavailable else ""
        if not self._feed_matches(frame, segment):
            self._clear_feed_drawing()
            self._feed_unavailable = True
            return UNAVAILABLE
        projection = (self.size(), self.devicePixelRatioF(), self.area, self.origin, self.mid, self.scale)
        if projection != self._feed_projection:
            self._feed_image = feed_image(self, frame, segment)
            self._feed_projection = projection
            self.feed_hint.emit(zoom_hint(frame, segment, self.scale))
        painter.drawImage(Point(), self._feed_image)
        return ""

    def _keep_feed_event(self):
        if self.feed_active and self.surface is self._feed_surface and self._feed_ready():
            self.feed_pick.emit()
            return True
        return False

    @property
    def interactive(self):
        return self.playing or (self._press is not None and self._drag) or self._settle.isActive()

    def select(self, index, description, is_move=True):
        if index!=self.index:
            self._detail=None
            self._last=None
        self._is_move = is_move
        self.index = index
        self._selected_message = description
        if self.history_only:
            self.redraw()
        else:
            self.update()

    def reset_layers(self):
        self.visible_kinds = set(COLOR)
        self.history_only = False
        self.redraw()
        self.layers_changed.emit()

    def show_kind(self, key, show):
        if key not in COLOR:
            raise ValueError("Unknown drawing layer.")
        if show:
            self.visible_kinds.add(key)
        else:
            self.visible_kinds.discard(key)
        self.redraw()
        self.layers_changed.emit()

    @property
    def range_active(self):
        return self.surface is not None and self.surface.mode == "range"

    def _fixed_plan(self):
        return self.plan_only or self.range_active or self.surface and self.surface.mode == "coverage"

    def view(self, mode):
        if self.range_active and mode not in ("XY", "Fit"):
            return
        self._detail = None
        self._samples = {}
        self.probe_pos = None
        if self._fixed_plan():
            mode = "XY"
        if mode in LOOK:
            self.yaw, self.pitch = LOOK[mode]
        self.zoom, self.pan = 1., Point()
        self.redraw()
        self.changed.emit()

    def redraw(self):
        self._cache = None
        self._hits = ()
        self._on_screen = {}
        self.update()

    def _matrix(self):
        a, b = radians(self.yaw), radians(self.pitch)
        ca, sa, cb, sb = cos(a), sin(a), cos(b), sin(b)
        self.right = (ca, -sa, 0.)
        self.down = (-sa*sb, -ca*sb, -cb)
        self.cube.orient(self.right,self.down)

    def is_section(self):
        return self.pitch==0 and self.yaw%360 in (0,270)

    def _project(self, pt):
        return (sum(x*y for x, y in zip(pt, self.right)),
                sum(x*y for x, y in zip(pt, self.down)))

    def _camera(self):
        self._matrix()
        show = bool(not self._fixed_plan() and self.plot and self.plot.bounds and self.width()>=410)
        if self.cube.isHidden()==show:
            self.cube.setVisible(show)
        self.rulers = bool((self.surface or self.plan_only) and self.pitch==90 and not self.yaw%360
                           and self.width()>=420 and self.height()>=305)
        self.area = (Rect(self.rect()).adjusted(60,60,-23,-45) if self.rulers else
                     Rect(self.rect()).adjusted(19,40,-19,-44))
        self.origin = self.area.center() + self.pan
        bounds = [s.bounds for s in (self.plot, self.overlay, self.frame_plot) if s and s.bounds]
        if self.surface:
            bounds = [(self.surface.stock.lo, self.surface.stock.hi)]
        if not bounds:
            return
        lo = [min(pair[0][axis] for pair in bounds) for axis in range(3)]
        hi = [max(pair[1][axis] for pair in bounds) for axis in range(3)]
        width = [v-u for u, v in zip(lo, hi)]
        self.mid = tuple((u+v)*.5 for u, v in zip(lo, hi))
        def size(vector):
            return max(.001, max(width)*.04, sum(abs(v)*w for v, w in zip(vector, width)))
        fit = .984 if self.surface and not self.is_section() else .90
        self.scale = max(.001, min(self.area.width()/size(self.right),
                                   self.area.height()/size(self.down)) * fit * self.zoom)
        self.focus = self._project(self.mid)
        self.extent = lo, hi

    def _map(self, point):
        x, y, z = point
        a, b, _ = self.right
        d, e, f = self.down
        return Point(self.origin.x() + self.scale * (a*x + b*y - self.focus[0]),
                     self.origin.y() + self.scale * (d*x + e*y + f*z - self.focus[1]))

    def _grid(self, painter):
        # A drafting grid at the lowest plotted Z, never a stock or machine table.
        lo, hi = self.extent
        if abs(self.pitch) < 12 or not any(hi[i] > lo[i] for i in (0, 1)):
            return
        span = _nice(max((hi[0]-lo[0])/6, (hi[1]-lo[1])/6, 70/self.scale))
        x0, y0 = (floor(lo[i] / span) * span for i in (0, 1))
        x1, y1 = ((floor(hi[i] / span) + 1) * span for i in (0, 1))
        painter.setPen(_pen("#cfdae6", .8))
        for n in range(min(48, int(round((x1 - x0) / span)) + 1)):
            x = x0 + n * span
            painter.drawLine(self._map((x, y0, lo[2])), self._map((x, y1, lo[2])))
        for n in range(min(48, int(round((y1 - y0) / span)) + 1)):
            y = y0 + n * span
            painter.drawLine(self._map((x0, y, lo[2])), self._map((x1, y, lo[2])))

    def _layer(self,seg):
        return seg.kind

    def _pens(self):
        return {k:_pen(ink,1.25 if k=="rapid" else 1.75,k=="rapid") for k,ink in COLOR.items()}

    def _path_frame(self):
        return self.area if self.rulers else Rect(self.rect()).adjusted(0,32,0,-30)

    def _paths(self, painter, plot, ghost=False):
        pens=self._pens()
        paths = {k: G.QPainterPath() for k in pens}
        hits = []
        visible = {}
        bounds = self._path_frame().adjusted(-7, -7, 7, 7)
        for seg in plot.segments:
            if self.history_only and seg.index > self.index:
                break
            if seg.kind not in self.visible_kinds:
                continue
            # Count the path and any overlay before clipping to the camera.
            self._layers_empty = False
            points=seg.points if ghost else self._samples.get(seg.index,seg.points)
            pts = [self._map(p) for p in points]
            path = paths[self._layer(seg)]
            item = G.QPainterPath()
            item.moveTo(pts[0])
            if len(pts) == 1:
                item.addEllipse(pts[0], 1.5, 1.5)
            for pt in pts[1:]:
                item.lineTo(pt)
            if len(pts) > 1 and pts[0] == pts[-1] and len(pts) == 2:
                item.addEllipse(pts[0], 1.5, 1.5)
            rect = item.boundingRect().adjusted(-1., -1., 1., 1.)
            if not bounds.intersects(rect):
                continue
            path.addPath(item)
            if not ghost:
                hits.append((rect.adjusted(-7, -7, 7, 7), seg.index, pts))
                visible[seg.index] = (item, pts[-1], seg.kind)
        for kind, path in paths.items():
            if path.isEmpty():
                continue
            if ghost:
                painter.strokePath(path, _pen("#8a729a", 2.4, True))
            else:
                painter.strokePath(path, pens[kind])
        if not ghost:
            self._hits = hits
            self._on_screen = visible

    def _base(self):
        image = G.QImage(self.size() * self.devicePixelRatioF(), G.QImage.Format_ARGB32_Premultiplied)
        image.setDevicePixelRatio(self.devicePixelRatioF())
        image.fill(Color("#edf2f8"))
        p = G.QPainter(image)
        try:
            if self.surface:
                p.fillRect(self.rect(),Color("#f1f3f4"))
                p.setPen(_pen("#c3cbd0",1.1))
                p.drawPoints([Point(x,y) for x in range(12,self.width(),22)
                              for y in range(10,self.height(),22)])
                if not self.is_section() and self.pitch<90:
                    stock=self.surface.stock
                    lo,hi=stock.lo,stock.hi
                    footprint(p,[self._map((x,y,lo[2])) for x,y in (
                        (lo[0],lo[1]),(hi[0],lo[1]),(hi[0],hi[1]),(lo[0],hi[1]))],8)
            else:
                drafting_surface(p, self.rect())
            p.setRenderHint(G.QPainter.Antialiasing)
            if self.plot and self.plot.bounds:
                p.setClipRect(self._path_frame())
                if self.surface:
                    self.surface.draw(p, self, self.point)
                    return image
                self._grid(p)
                self._layers_empty = True
                if self.overlay:
                    self._paths(p, self.overlay, True)
                self._paths(p, self.plot)
        finally:
            p.end()
        return image

    def fit_points(self, points):
        """Center only the selected motion in the current projection."""
        if not points:
            return
        self._camera()
        projected=[self._map(pt) for pt in points]
        left,right=min(pt.x() for pt in projected),max(pt.x() for pt in projected)
        top,bottom=min(pt.y() for pt in projected),max(pt.y() for pt in projected)
        middle=Point((left+right)*.5,(top+bottom)*.5)
        # Do not turn an entry endpoint or edge-on segment into an unbounded zoom.
        ratio=.70*min(self.area.width()/max(.5*self.scale,right-left),
                      self.area.height()/max(.5*self.scale,bottom-top))
        zoom=max(1.,min(60.,self.zoom*ratio))
        self.pan=(self.origin-middle)*(zoom/self.zoom)
        self.zoom=zoom
        self._last=None
        self.redraw()
        self.changed.emit()
        self.setFocus()

    def clear_focus(self):
        if self._detail is not None or self._samples:
            self._detail=None
            self._samples={}
            self.redraw()

    def _refine_arcs(self,events):
        """Use one tolerance for the entire visible range, including repeated passes."""
        from qcam_core.mill_curves import polyline
        if self.overlay or self._samples or self.plot.tolerance_mm<=.0002:
            return
        arcs=[]
        budget=48000
        # Retain the existing plot on large files instead of refining one pass,
        # which would separate coincident projections in the pick buffer.
        for segment in self.plot.segments:
            if segment.kind!="arc":
                continue
            m=events[segment.index]
            count=m.arc.describe(m.start_mm,m.end_mm).intervals(.0002)
            budget-=count
            if budget<0 or count>8192:
                return
            arcs.append((segment.index,m))
        self._samples={i:polyline(m.start_mm,m.end_mm,m.arc,tolerance_mm=.0002)
                       for i,m in arcs}

    def focus_move(self,events):
        if not 0<=self.index<len(events):
            return
        move=events[self.index]
        if (self.surface or not self.plot or not self.plot.bounds
                or move.kind not in self.visible_kinds):
            return
        seg=next((s for s in self.plot.segments if s.index==self.index),None)
        if not seg or seg.kind!=move.kind or seg.points[-1]!=move.end_mm:
            return
        points=seg.points
        center=None
        if move.arc:
            from qcam_core.mill_curves import from_plane
            curve=move.arc.describe(move.start_mm,move.end_mm)
            if curve.z0==curve.z1:
                center=from_plane(curve.plane,curve.u,curve.v,curve.z0)
            self._refine_arcs(events)
            points=self._samples.get(self.index,points)
        self._detail=self.index,points,center
        self.fit_points(points)

    def _radii(self,p,pts,center):
        if center is not None and pts:
            origin=self._map(center)
            p.save()
            try:
                p.setClipRect(self._path_frame())
                p.setPen(_pen("#77526c",1.,True))
                for point in (pts[0],pts[-1]):
                    p.drawLine(origin,self._map(point))
                p.setPen(_pen("#63374e",1.6))
                for arm in (Point(0.,5.),Point(5.,0.)):
                    p.drawLine(origin-arm,origin+arm)
            finally:
                p.restore()

    def _arrow(self,p,pts):
        """Show direction along the curve without covering the endpoint."""
        j=len(pts)//2
        a=self._map(pts[j-1])
        b=self._map(pts[j])
        delta=b-a
        span=hypot(delta.x(),delta.y())
        if span*(len(pts)-1)<60 or span<.0001:
            return
        unit=delta/span
        normal=Point(-unit.y(),unit.x())
        tip=(a+b)*.5+unit*4
        if (tip-self._map(pts[-1])).manhattanLength()<23:
            return
        p.save()
        try:
            p.setClipRect(self._path_frame())
            for ink,width in (("#ffffff",5.),(PICK,2.2)):
                p.setPen(_pen(ink,width))
                for side in (-1,1):
                    p.drawLine(tip,tip-unit*8+normal*(5*side))
        finally:
            p.restore()

    def _selection_pen(self, kind):
        return _pen(PICK, 3.4, kind == "rapid")

    def _marker(self, p):
        if self.surface:
            if not self.point or self.surface.section or not self._is_move:
                return False
            end = self._map(self.point)
            if not self.area.contains(end):
                return False
            radius = self.scale * self.surface.stock.radius
            minor = radius * abs(sin(radians(self.pitch)))
            # A tiny entered blank can project the complete cutter rim far
            # beyond the plot. Keep the true center, never invent a smaller rim.
            visible_rim = minor <= hypot(self.area.width(), self.area.height())
            p.save()
            p.setPen(_pen(PICK, 1.7))
            p.setBrush(Qt.NoBrush)
            # Numeric radius is a tool envelope, not a minimum marker size
            # and not the contact patch of a ball end.
            for ink,width in (("white",3.1),(PICK,1.4)):
                p.setPen(_pen(ink,width))
                p.drawLine(end-Point(5,0),end+Point(5,0))
                p.drawLine(end-Point(0,5),end+Point(0,5))
                if self.feed_marker and visible_rim:
                    if self.surface.conical:
                        p.setPen(_pen(ink, width, dashed=True))
                    p.drawEllipse(end, radius, minor)
            p.restore()
            return True
        selected = self._on_screen.get(self.index)
        if not selected:
            return False
        path, end, kind = selected
        points=()
        if self._detail is not None and self._detail[0]==self.index:
            _,points,center=self._detail
            self._radii(p,points,center)
        p.save()
        try:
            frame = self._path_frame()
            p.setClipRect(frame)
            p.strokePath(path, _pen("#ffffff", 6.0))
            p.strokePath(path, self._selection_pen(kind))
            if len(points)>1:
                self._arrow(p,points)
            if not frame.contains(end):
                return False
            p.setPen(_pen("white", 2.5))
            p.setBrush(Color(PICK))
            p.drawEllipse(end, 5.8, 5.8)
            p.setPen(_pen(PICK, 1.35))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(end, 11., 11.)
            return True
        finally:
            p.restore()

    def _legend(self, p):
        p.save()
        font = self.font()
        font.setPixelSize(12)
        font.setWeight(G.QFont.Medium)
        p.setFont(font)
        left = 12
        kinds = {s.kind for s in self.plot.segments} if self.plot else set()
        for key in COLOR:
            if key not in self.visible_kinds or key not in kinds:
                continue
            ink = COLOR[key]
            p.setPen(_pen(ink, 2., key == "rapid"))
            p.drawLine(Point(left, 19), Point(left + 15, 19))
            p.setPen(Color(INK))
            p.drawText(left + 20, 23, key.title())
            left += p.fontMetrics().horizontalAdvance(key.title()) + 34
        if self.overlay and self.width() > left + 94:
            p.setPen(_pen("#785b85", 2., True))
            p.drawLine(Point(left, 19), Point(left + 15, 19))
            p.drawText(left + 20, 23, "Original")
        p.restore()

    def _axes(self, p):
        p.save()
        pos = Point(41, self.height() - 46)
        font = self.font()
        font.setPixelSize(11)
        p.setFont(font)
        for i, (axis, ink) in enumerate(zip("XYZ", ("#b53727", "#14796e", "#205cc1"))):
            v = Point(self.right[i], self.down[i])
            if v.manhattanLength() < .15:
                continue
            p.setPen(_pen(ink, 1.6))
            p.drawLine(pos, pos+v*21.)
            label = pos+v*31.
            p.drawText(Rect(label.x()-6, label.y()-7, 12, 14), Qt.AlignCenter, axis)
        factor = 25.4 if self.units == "in" else 1.
        value = _nice(76. / (self.scale * factor))
        span = value * self.scale * factor
        end = Point(self.width()-18, self.height()-14)
        p.setPen(_pen("#45627d", 1.2))
        p.drawLine(end, end-Point(span, 0))
        for x in (0, span):
            p.drawLine(end-Point(x, 3), end-Point(x, -3))
        p.drawText(Rect(end.x()-97, end.y()-22, 98, 17), Qt.AlignRight, f"{value:g} {self.units}")
        p.restore()

    def _rulers(self,p):
        """Program coordinates on a true XY view only."""
        if not self.rulers:
            return
        p.save()
        try:
            font=p.font()
            font.setPixelSize(11)
            p.setFont(font)
            unit=25.4 if self.units=="in" else 1.
            step=_nice(147/(self.scale*unit))
            p.setPen(Color("#465e73"))
            p.drawText(Rect(9,34,41,17),Qt.AlignRight|Qt.AlignVCenter,self.units)
            for axis in (0,1):
                sign=1 if axis==0 else -1
                begin=self.area.left() if not axis else self.area.top()
                stop=self.area.right() if not axis else self.area.bottom()-36
                if axis==0 and self.cube.isVisible():
                    stop=min(stop,self.cube.x()-15)
                base=(self.origin.x() if not axis else self.origin.y())-sign*self.mid[axis]*self.scale
                span=step*self.scale*unit
                for k in range(floor((begin-base)/span),floor((stop-base)/span)+1):
                    pos=base+k*span
                    for j in range(5):
                        tick=pos+j*span/5
                        if begin<=tick<=stop:
                            h=6 if not j else 3
                            p.setPen(_pen("#81939f" if not j else "#afbfc9",1))
                            if axis:
                                p.drawLine(Point(56-h,tick),Point(56,tick))
                            else:
                                p.drawLine(Point(tick,56-h),Point(tick,56))
                    if not begin<=pos<=stop:
                        continue
                    text=f"{sign*k*step:g}" if k else "0"
                    p.setPen(Color("#465e73"))
                    if axis:
                        p.drawText(Rect(3,pos-9,44,18),Qt.AlignRight|Qt.AlignVCenter,text)
                    elif pos>begin+10:
                        p.drawText(Rect(pos-28,32,56,17),Qt.AlignCenter,text)
        finally:
            p.restore()

    def _pin_legend(self,p):
        if self.pin is None or self.pitch!=90 or self.width()<407:
            return
        p.save()
        try:
            font=p.font()
            font.setPixelSize(12)
            p.setFont(font)
            base=Point(self.width()/2-88,self.height()-21)
            p.setPen(_pen("#112239",1.5))
            p.setBrush(Qt.NoBrush)
            p.drawRect(Rect(base.x()-4,base.y()-4,8,8))
            p.drawText(base+Point(11,4),"Pinned cell")
            if self._is_move:
                base+=Point(100,0)
                p.setPen(_pen(PICK,1.65))
                p.drawLine(base-Point(5,0),base+Point(5,0))
                p.drawLine(base-Point(0,5),base+Point(0,5))
                p.setPen(Color(INK))
                p.drawText(base+Point(11,4),"Endpoint")
        finally:
            p.restore()

    def paintEvent(self, event):
        p = G.QPainter(self)
        try:
            self._camera()
            if self._cache is None or self._cache.devicePixelRatio() != self.devicePixelRatioF():
                self._cache = self._base()
            p.drawImage(Point(), self._cache)
            p.setRenderHint(G.QPainter.Antialiasing)
            description = self._selected_message
            if message := self._paint_feed(p):
                description += " " + message
            if self.plot and self.plot.bounds:
                on = self._marker(p)
                if self.surface:
                    self.surface.legend(p, self)
                    self._rulers(p)
                    self._pin_mark(p)
                    self._pin_legend(p)
                else:
                    self._legend(p)
                if not self.surface or not self.surface.section:
                    self._axes(p)
                if self.surface and self.surface.section:
                    note = ""
                    description += ". " + self.surface.section_info
                elif self.surface and (key := self.surface.cell(self,self.probe_pos)) is not None:
                    note = ""
                    p.save()
                    font = self.font()
                    font.setPixelSize(12)
                    p.setFont(font)
                    if self.range_active:
                        lines = self.surface.range_probe(key)
                    elif self.surface.mode == "coverage":
                        lines = self.surface.footprint(key)
                    else:
                        x, y, z, depth = self.surface.probe(key)
                        lines = (f"Sample   X {x:.3f}   Y {y:.3f} mm", f"Z {z:.4f}    Depth {depth:.4f} mm")
                    w = max(p.fontMetrics().horizontalAdvance(text) for text in lines) + 20
                    panel = Rect(12, self.height()-129, min(self.width()-24,w), 49 if len(lines) == 2 else 63)
                    p.setPen(_pen("#bdcddd",1.))
                    p.setBrush(Color("#fbfdff"))
                    p.drawRoundedRect(panel,4,4)
                    p.setPen(Color(INK))
                    p.drawText(panel.adjusted(9,4,-5,-4),Qt.AlignLeft|Qt.AlignVCenter,"\n".join(lines))
                    p.restore()
                    description += ". " + ". ".join(lines)
                elif self.surface and self.pin is not None:
                    note=""
                    if self.range_active:
                        description += ". Pinned. " + ". ".join(self.surface.range_probe(self.pin))
                    elif self.surface.mode=="coverage":
                        description+=". Pinned. "+". ".join(self.surface.footprint(self.pin))
                    else:
                        x,y,z,depth=self.surface.probe(self.pin)
                        description+=f". Pinned X {x:.3f}, Y {y:.3f}, Z {z:.4f}, depth {depth:.4f} mm"
                elif not self.visible_kinds and not self.surface:
                    note = "All layers hidden"
                elif not self.surface and self._layers_empty:
                    note = "Layers hide all moves"
                elif not on and self.index >= 0 and self._is_move:
                    note = "Endpoint hidden or out of view"
                else:
                    note = ""
                if note:
                    p.setPen(Color("#89410c"))
                    p.drawText(Rect(73, self.height()-32, self.width()-185, 26),
                               Qt.AlignCenter, p.fontMetrics().elidedText(note, Qt.ElideRight,
                                                                         max(1, self.width()-185)))
                    description += ". " + note
            else:
                p.setPen(Color(INK))
                p.drawText(Rect(self.rect()).adjusted(20, 20, -20, -20),
                           Qt.AlignCenter | Qt.TextWordWrap, self._message)
                description = self._message
            if self.hasFocus():
                p.setPen(_pen("#2d65cd", 1.5))
                p.drawRect(self.rect().adjusted(1, 1, -1, -1))
        finally:
            p.end()
        if self.accessibleDescription() != description:
            self.setAccessibleDescription(description)

    def resizeEvent(self, event):
        self.cube.move(self.width()-92,7)
        self.probe_pos = None
        self.redraw()
        super().resizeEvent(event)

    def _pin_mark(self,p):
        if self.pin is None or self.pitch!=90:
            return
        r=self.surface.result
        if self.range_active:
            left, bottom, right, top = map(float, self.surface.range_result.extent(self.pin))
            z = self.surface.stock.hi[2]
            at = self._map(((left + right) / 2, (bottom + top) / 2, z))
            corners = G.QPolygonF([self._map((x, y, z)) for x, y in
                                   ((left, bottom), (left, top), (right, top), (right, bottom))])
        else:
            x,y,z,_=self.surface.probe(self.pin)
            at=self._map((x,y,z))
            corners=G.QPolygonF([self._map((x+i*r.pitch_x*.5,y+j*r.pitch_y*.5,z))
                                 for i,j in ((-1,-1),(-1,1),(1,1),(1,-1))])
        p.save()
        p.setClipRect(self.area)
        p.setBrush(Qt.NoBrush)
        for ink,weight in (("white",3.5),("#112239",1.5)):
            p.setPen(_pen(ink,weight))
            p.drawPolygon(corners)
            if max(r.pitch_x,r.pitch_y)*self.scale<15:
                for dx,dy in ((1,0),(-1,0),(0,-1),(0,1)):
                    v=Point(dx,dy)
                    p.drawLine(at+v*5,at+v*12)
        p.restore()

    def pin_cell(self,key):
        if not self.surface or type(key) is not int or not 0<=key<len(self.surface.height):
            raise ValueError("Choose a sample in this grid.")
        self.probe_pos=None
        self.pin=key
        if self.is_section():
            self.redraw()
        else:
            self.update()
        self.pinned.emit()

    def clear_pin(self):
        self.probe_pos=None
        if self.pin is not None:
            self.pin=None
            self.redraw()
            self.pinned.emit()

    def target(self,which):
        if self.pin is None or self.surface is None or self.range_active:
            return None
        surface=self.surface
        if surface.mode=="coverage":
            columns=surface.result.columns
            first,full=surface.coverage.visits(self.pin%columns,self.pin//columns)
            return {"first":first,"full":full}.get(which)
        changes=surface.history(self.pin)
        if which=="first" and changes:
            return changes[0][0]
        if which=="previous":
            return next((i for i,_,_ in reversed(changes) if i<surface.cursor.index),None)
        if which=="next":
            return next((i for i,_,_ in changes if i>surface.cursor.index),None)
        return None

    def visit(self,which):
        target=self.target(which)
        if target is not None:
            self.picked.emit(target)

    def _move_pin(self,key):
        if not self.surface:
            return False
        r=self.surface.result
        if key==Qt.Key_P:
            if self.pitch!=90:
                self.view("XY")
                self._camera()
                if self.pin is not None:
                    return True
            center=self.surface.cell(self,self.probe_pos)
            if center is None:
                center=self.surface.cell(self,self.area.center())
            if center is not None:
                self._keep_feed_event()
                self.pin_cell(center)
            return True
        if self.pitch!=90 or self.pin is None:
            return False
        delta={Qt.Key_Left:(-1,0),Qt.Key_Right:(1,0),Qt.Key_Up:(0,-1),Qt.Key_Down:(0,1)}.get(key)
        if not delta:
            return False
        u,v=delta
        i,j=(round(u*a+v*b) for a,b in zip(self.right[:2],self.down[:2]))
        col,row=self.pin%r.columns+i,self.pin//r.columns+j
        if 0<=col<r.columns and 0<=row<r.rows:
            self.pin_cell(row*r.columns+col)
        return True

    def _pick(self, pos):
        if not hasattr(self,"area") or not self._path_frame().contains(pos):
            return
        if self.surface:
            key=self.surface.cell(self,pos)
            if key is not None:
                same_event = self._keep_feed_event()
                self.pin_cell(key)
                if not same_event and not self.range_active:
                    self.visit("first")
            return
        choices = []
        for rect, index, pts in self._hits:
            if not rect.contains(pos):
                continue
            gap = min((_gap(pos, a, b) for a, b in zip(pts, pts[1:])),
                      default=hypot(pts[0].x()-pos.x(), pts[0].y()-pos.y()))
            if gap <= 7:
                choices.append((gap, index))
        if not choices:
            return
        nearest = min(choices)[0]
        # Repeated clicks cycle through coincident passes in source order.
        stack = tuple(i for gap, i in choices if gap <= nearest+.75)
        if self._last == stack and self.index in stack:
            selected = stack[(stack.index(self.index) + 1) % len(stack)]
        else:
            # First click confirms the active move when several paths overlap.
            selected = self.index if self.index in stack else stack[0]
        plot = self.plot
        self.picked.emit(selected)
        if self.plot is plot and self.index == selected:
            self._last = stack

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.setFocus(Qt.MouseFocusReason)
            self._press = (event.position(), self.pan, self.yaw, self.pitch,
                           bool(event.modifiers() & Qt.ShiftModifier))
            self._drag = False
            self.setCursor(Qt.ClosedHandCursor)
            event.accept()

    def mouseMoveEvent(self, event):
        if self._press is None:
            if self.surface and self.pitch == 90:
                self.probe_pos = event.position()
                self.update()
            return
        pos, pan, yaw, pitch, shift = self._press
        delta = event.position() - pos
        if delta.manhattanLength() < 4 and not self._drag:
            return
        self._drag = True
        self.probe_pos = None
        if shift or self._fixed_plan():
            self.pan = pan + delta
        else:
            self.pitch = min(90., max(6. if self.surface else -90., pitch+delta.y()*.48))
            self.yaw = (yaw+delta.x()*.48) % 360
        self.redraw()
        self.changed.emit()

    def mouseReleaseEvent(self, event):
        if self._press is not None and event.button() == Qt.LeftButton:
            self._press = None
            self.setCursor(Qt.OpenHandCursor)
            if not self._drag:
                self._pick(event.position())
            elif self.surface:
                self.redraw()
            event.accept()

    def leaveEvent(self,event):
        self.probe_pos = None
        self.update()
        super().leaveEvent(event)

    def _zoom(self, rate, anchor=None):
        self.probe_pos = None
        if self.surface:
            self._settle.start(130)
        value = max(.15, min(60., self.zoom * rate))
        d = (anchor - self.area.center()) if anchor is not None and hasattr(self, "area") else Point()
        self.pan = d + (self.pan - d) * (value / self.zoom)
        self.zoom = value
        self.redraw()
        self.changed.emit()

    def wheelEvent(self, event):
        if event.angleDelta().y():
            self._zoom(1.2**max(-4., min(4., event.angleDelta().y()/120)), event.position())
        event.accept()

    def keyPressEvent(self, event):
        key = event.key()
        if name := projection_key(event):
            if name == "XY" or not self._fixed_plan():
                self.view(name)
        elif event.modifiers()==Qt.ShiftModifier and key in (Qt.Key_Left,Qt.Key_Right,Qt.Key_Up,Qt.Key_Down):
            self._move_pin(key)
        elif event.modifiers() and not (key==Qt.Key_Plus and event.modifiers()==Qt.ShiftModifier):
            return super().keyPressEvent(event)
        elif self.pin is not None and key in (Qt.Key_Backspace,Qt.Key_Delete):
            self.clear_pin()
        elif self.pin is not None and key in (Qt.Key_Comma,Qt.Key_Period):
            if self.range_active:
                pass
            elif self.surface.mode=="coverage":
                self.visit("first" if key==Qt.Key_Comma else "full")
            else:
                self.visit("previous" if key==Qt.Key_Comma else "next")
        elif key==Qt.Key_P and self._move_pin(key):
            pass
        elif (key in (Qt.Key_BracketLeft,Qt.Key_BracketRight) and self.surface
              and self.surface.mode not in ("coverage", "range")):
            self.jump_cut.emit(-1 if key==Qt.Key_BracketLeft else 1)
        elif key in (Qt.Key_Left, Qt.Key_Right):
            self.step.emit(-1 if key == Qt.Key_Left else 1)
        elif key == Qt.Key_Space:
            self.play.emit()
        elif (key == Qt.Key_F and self.feed_active and self.feed_frame is not None
              and self._feed_ready() and self._feed_matches(self.feed_frame, self.feed_segment)):
            self.feed_pick.emit()
            self.fit_points(self.feed_segment.points)
        elif key==Qt.Key_F and not self.surface:
            self.focus_requested.emit()
        elif key in (Qt.Key_Home, Qt.Key_F):
            self.view("Fit")
        elif key in (Qt.Key_Plus, Qt.Key_Equal, Qt.Key_Minus):
            self._zoom(1/1.25 if key == Qt.Key_Minus else 1.25)
        else:
            return super().keyPressEvent(event)
        event.accept()

"""Travel dimensions and a synchronized, enlarged view of the actual STEP."""
import math

from qcam_core.machine_reference import (
    CLOSED, DRAWING, DRAWN, LISTED, SOURCE, TRAVEL_MM, basis, illustrate, profile, section,
)
from qcam_core.simulation import contour, frame, slot_section
from .cut_section import _section
from .studio import drafting_surface
from .part_viewport import PAPER, U, V, PartViewport
from .qt_compat import Qt, QtCore as C, QtGui as G, QtWidgets as W

Point, Rect, Color = C.QPointF, C.QRectF, G.QColor
INK, MUTED, TEAL, AMBER = "#252c31", "#606971", "#007965", "#a65b12"


def _iso(x, y, z):
    return Point((x+y)*U, (x-y-2*z)*V)


def _dimension(p, a, b, text, ink):
    """Offset a dimension line to the outside of the projected silhouette."""
    v = b-a
    length = math.hypot(v.x(), v.y())
    p.save()
    p.translate(a)
    p.rotate(math.degrees(math.atan2(v.y(), v.x())))
    p.setPen(G.QPen(Color("#a5adb4"), 1))
    for x in (0., length):
        p.drawLine(Point(x, 4), Point(x, 18))
        p.drawLine(Point(x-2.5, 15.5), Point(x+2.5, 10.5))
    p.drawLine(Point(0, 13), Point(length, 13))
    p.setPen(Color(ink))
    if a.x() == b.x():
        p.translate(length, 50)
        p.rotate(180)
    p.drawText(Rect(length/2-46, 16, 92, 18), Qt.AlignCenter, text)
    p.restore()


def _material(lines):
    """Shade only closed mesh sections. A broken or branching contour stays unfilled."""
    links = {}
    for _, a, b in lines:
        u, v = ((round(x, 6), round(y, 6)) for x,y in (a,b))
        if u != v:
            links.setdefault(u, []).append(v)
            links.setdefault(v, []).append(u)
    if any(len(neighbors) != 2 for neighbors in links.values()):
        return None
    path = G.QPainterPath()
    while links:
        start = previous = next(iter(links))
        path.moveTo(*start)
        current = links.pop(start)[0]
        while current != start:
            path.lineTo(*current)
            a, b = links.pop(current)
            previous, current = current, a if a != previous else b
        path.closeSubpath()
    return path


class MachineView(PartViewport):
    """Same raster and model coordinates for the reference and detail."""
    picked = C.Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._fit.setAccessibleName("Fit STEP detail")
        self._fit.setToolTip("Fit STEP detail (Home). Wheel or +/− to zoom. ← and → select openings.")
        self.setToolTip("")
        self.source = W.QLabel(self)
        self.source.setStyleSheet("color:#606971;font-size:12px;background:transparent")
        self.source.move(16, 39)
        self.projection = W.QComboBox(self)
        self.projection.setAccessibleName("VF-2SS comparison drawing")
        self.projection.addItems(["Travel · 3D", "Table · drawing", "Table · spec"])
        self.projection.setToolTip("Compare the same STEP with two different published table widths.")
        self.projection.setFixedWidth(154)
        self.projection.move(75, 8)
        self.projection.currentIndexChanged.connect(self._change_projection)
        self.section = W.QPushButton("Section", self)
        self.section.setCheckable(True)
        self.section.setAccessibleName("Section through the selected opening")
        self.section.setToolTip("Intersect the original STEP mesh through the selected opening.")
        self.section.setFixedSize(78, 32)
        self.section.toggled.connect(self._section_changed)
        self._change_projection(0)
        self.setMouseTracking(True)
        self.clear()

    def clear(self):
        self.study = self.plate = self._thumbnail = self._silhouette = None
        self._slice_index = self.slice = self._material = None
        self.set_fixture(None)
        self.section.setChecked(False)
        self.hits = []
        self.index, self.fraction = 0, 0.
        self.issue = "Open a solid to compare its scale."
        super().clear(self.generation + 1)
        self.setAccessibleName("VF-2SS travel reference")
        self._fit.hide()
        self.source.hide()
        self.projection.hide()
        self.section.hide()
        self.unsetCursor()

    def bind(self, study, stock, body):
        self.clear()
        try:
            plate = illustrate(study, stock, body)
        except ValueError as exc:
            self.issue = str(exc)
            return
        if not self.set_part(body.mesh, self.generation + 1):
            self.issue = "The STEP mesh cannot be displayed."
            return
        self.study, self.plate, self.issue = study, plate, ""
        self.setAccessibleName("VF-2SS travel reference and STEP detail")
        dimensions = ", ".join(f"{k} {n}" for k, n in zip("XYZ", TRAVEL_MM))
        self.setAccessibleDescription(f"{dimensions} mm. Centered for scale only. "
                                      "Actual pose and fixture unknown. Use arrows to select an opening.")
        self._fit.show()
        self.source.show()
        self.projection.show()
        self.section.setVisible(any(plate.rims))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.section.move(self.width()-140, 8)

    @property
    def rim(self):
        return self.plate.rims[self.index] if self.plate and self.plate.rims else None

    def _change_projection(self, i):
        self.table = (None, DRAWN, LISTED)[i]
        self.source.setText(self.table.source if self.table else "Haas drawing · 17 Jan 2023, p. 4")
        url = self.table.url if self.table else DRAWING + "#page=4"
        self.source.setToolTip((self.table.source if self.table else SOURCE) + "\n" + url)
        self.source.adjustSize()
        self.update()

    def _section_changed(self):
        self.hits = []
        self.fit()

    def _magnify(self, steps):
        # Small recesses can occupy fewer than five pixels on a long part.
        self._zoom = max(.4, min(40, self._zoom * 1.15**max(-10, min(10, steps))))
        self.update()

    def set_frame(self, index, fraction):
        if (self.study and type(index) is int and 0 <= index < len(self.study.choices)
                and type(fraction) in (float, int) and 0 <= fraction <= 1):
            self.index, self.fraction = index, fraction
            self.update()

    def _hit(self, point):
        if self.hits and self.detail.contains(point):
            return next((i for i, path in self.hits if path.contains(point)), None)

    def mouseMoveEvent(self, event):
        self.setCursor(Qt.PointingHandCursor if self._hit(event.position()) is not None else Qt.ArrowCursor)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.setFocus(Qt.MouseFocusReason)
            index = self._hit(event.position())
            if index is not None:
                self.picked.emit(index)
                event.accept()
                return
        event.ignore()

    def keyPressEvent(self, event):
        if self.study and event.key() in (Qt.Key_Left, Qt.Key_Right):
            i = self.index + (1 if event.key() == Qt.Key_Right else -1)
            if 0 <= i < len(self.study.choices):
                self.picked.emit(i)
            return
        super().keyPressEvent(event)

    def _detail_target(self, image):
        # The raster includes a narrow margin. Use its actual pixels/mm.
        w = image.width() * self.detail_scale / self._scale
        h = image.height() * self.detail_scale / self._scale
        rect = Rect(0, 0, w, h)
        rect.moveCenter(self.detail.center())
        # Keep the current opening visible while zoomed or seeking.
        if self._zoom > 1 and self.rim:
            pos = _iso(*(v-o for v,o in zip(self.rim,self.plate.center)))*self.detail_scale
            dx = max(0., (w - self.detail.width())/2)
            dy = max(0., (h - self.detail.height())/2)
            rect.translate(-max(-dx, min(pos.x(), dx)), -max(-dy, min(pos.y(), dy)))
        return rect

    def _target(self, image):
        return self._detail_rect

    def _top_view(self):
        # All upward facing STEP triangles, projected along +Z. Winding fill
        # preserves real holes and overhangs without tracing mesh diagonals.
        if self._silhouette is None:
            path = G.QPainterPath()
            path.setFillRule(Qt.WindingFill)
            cx, cy, _ = self.plate.center
            xyz, indices = self._mesh.xyz, self._mesh.triangles
            for i in range(0, len(indices), 3):
                a, b, c = (xyz[k] for k in indices[i:i+3])
                if (b[0]-a[0])*(c[1]-a[1]) > (b[1]-a[1])*(c[0]-a[0]):
                    path.moveTo(a[0]-cx, cy-a[1])
                    path.lineTo(b[0]-cx, cy-b[1])
                    path.lineTo(c[0]-cx, cy-c[1])
                    path.closeSubpath()
            self._silhouette = path
        return self._silhouette

    def set_fixture(self, body, offset=(0.,0.,0.)):
        # Two exact projections of the imported triangles, centered relative
        # to the same unrotated STEP as the collision worker.
        if body is None or getattr(self,"_fixture",None) is not body:
            self._fixture = body
            self._outlines = {}
        self._offset = offset
        self.update()

    def _draw_fixture(self,p,center,scale,plan):
        if self._fixture is None:
            return
        project = (lambda x,y,z: Point(x,-y)) if plan else _iso
        if plan not in self._outlines:
            mesh = self._fixture.mesh
            v,t,b = mesh["vertices"],mesh["triangles"],mesh["bounds"]
            cx,cy,cz = ((a+d)/2 for a,d in zip(b[:3],b[3:]))
            points = [project(v[i]-cx,v[i+1]-cy,v[i+2]-cz) for i in range(0,len(v),3)]
            outline = G.QPainterPath()
            outline.setFillRule(Qt.WindingFill)
            for i in range(0,len(t),3):
                a,b,c = (points[t[j]] for j in range(i,i+3))
                if (b.x()-a.x())*(c.y()-a.y()) < (b.y()-a.y())*(c.x()-a.x()):
                    outline.moveTo(a)
                    outline.lineTo(b)
                    outline.lineTo(c)
                    outline.closeSubpath()
            self._outlines[plan] = outline
        p.save()
        p.translate(center+project(*self._offset)*scale)
        p.scale(scale,scale)
        p.fillPath(self._outlines[plan],Color(56,111,180,215))
        p.restore()

    def _table_plan(self, p, area):
        table = self.table
        other = LISTED if table == DRAWN else DRAWN
        # Keep the scale fixed when comparing the two published widths.
        scale = min((area.width()-68) / max(table.length, self.plate.size[0]),
                    (area.height()-118) / max(DRAWN.width, LISTED.width, self.plate.size[1]))
        center = area.center() + Point(14, -28)
        rect = Rect(0, 0, table.length*scale, table.width*scale)
        rect.moveCenter(center)
        p.setPen(G.QPen(Color("#87949d"), 1.2))
        p.setBrush(Color("#e2e6ea"))
        p.drawRect(rect)
        # A plan of the published openings only, with the listed width
        # range represented by its two boundaries, never an average.
        for offset in (-table.pitch, 0, table.pitch):
            for width, ink in zip(reversed(table.slot), ("#65737c", "#a0acb4")):
                y = center.y() + (offset-width/2)*scale
                p.fillRect(Rect(rect.left(), y, rect.width(), width*scale), Color(ink))
        p.setBrush(Qt.NoBrush)
        p.setPen(G.QPen(Color(AMBER), 1, Qt.DashLine))
        for sign in (-1, 1):
            y = center.y() + sign*other.width*scale/2
            p.drawLine(Point(rect.left(),y), Point(rect.right(),y))
        _dimension(p, rect.bottomLeft(), rect.bottomRight(), f"X   {table.length} mm", "#974a40")
        _dimension(p, rect.topLeft(), rect.bottomLeft(), f"Y   {table.width} mm", "#176e5d")
        p.save()
        p.translate(center)
        p.scale(scale, scale)
        p.fillPath(self._top_view(), Color("#23323d"))
        p.restore()
        self._draw_fixture(p,center,scale,True)
        if self.rim:
            x, y, _ = (v-o for v,o in zip(self.rim,self.plate.center))
            self._marker(p, center + Point(x, -y)*scale)
        low, high = table.slot
        width = f"{low:g}" if low == high else f"{low:.2f}–{high:.2f}"
        p.setPen(Color(MUTED))
        p.drawText(Rect(area.x(),rect.top()-35,area.width(),23), Qt.AlignCenter,
                   f"XY plan    ·    {width} mm slots    ·    {table.pitch} mm pitch")
        p.setPen(Color(AMBER))
        alternate = "Specification" if table == DRAWN else "Drawing"
        p.drawText(Rect(area.x(),rect.bottom()+40,area.width(),23), Qt.AlignCenter,
                   f"{alternate} width shown dashed   ·   {other.width} mm")
        return scale

    def _marker(self, p, point):
        covered = self.study.choices[self.index].tool is not None
        p.setPen(G.QPen(Color("white"), 1.3))
        p.setBrush(Color(TEAL if covered else AMBER))
        p.drawEllipse(point, 3.3, 3.3)
        p.setBrush(Qt.NoBrush)
        if covered:
            p.setPen(G.QPen(Color(TEAL), 1.7))
            p.drawArc(Rect(point.x()-6, point.y()-6, 12, 12), 90*16, -round(self.fraction*360*16))

    def _reference(self, p, area):
        x, y, z = TRAVEL_MM
        # Give the part and the three reference spans one common scale.
        scale = min((area.width()-76) / max((x+y)*U, self._mesh.width),
                    (area.height()-56) / max((x+y+2*z)*V, self._mesh.height))
        center = area.center() + Point(12, -15)
        ex, ey, ez = _iso(x,0,0)*scale, _iso(0,y,0)*scale, _iso(0,0,z)*scale
        a = center-(ex+ey+ez)/2
        b, d = a+ex, a+ey
        c = b+ey

        # Wire dimensions only. The dashed edges are behind the model.
        p.setPen(G.QPen(Color("#c2c9ce"), 1, Qt.DashLine))
        for point in (a, c, d+ez):
            p.drawLine(d, point)
        p.setPen(G.QPen(Color("#96a2ab"), 1.1))
        p.drawPolyline(G.QPolygonF([a, b, c, c+ez, d+ez, a+ez, a]))
        p.drawPolyline(G.QPolygonF([a+ez, b+ez, c+ez]))
        p.drawLine(b, b+ez)
        _dimension(p, a, b, f"X   {x} mm", "#a24b40")
        _dimension(p, b, c, f"Y   {y} mm", "#16715e")
        _dimension(p, a+ez, a, f"Z   {z} mm", "#336792")

        image = self._cache[0]
        target = Rect(0, 0, image.width()*scale/self._scale, image.height()*scale/self._scale)
        target.moveCenter(center)
        # Smoothly reduce the full-resolution mesh even at thumbnail scale.
        size = (target.size()*self.devicePixelRatioF()).toSize().expandedTo(C.QSize(1,1))
        if self._thumbnail is None or size != self._thumbnail.size():
            self._thumbnail = image.scaled(size, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        p.drawImage(target, self._thumbnail)
        self._draw_fixture(p,center,scale,False)
        if self.rim:
            self._marker(p, center + _iso(*(v-o for v,o in zip(self.rim,self.plate.center)))*scale)
        return scale

    def _annotations(self, p, project, axis):
        active = None
        for i, (choice, rim) in enumerate(zip(self.study.choices, self.plate.rims)):
            if rim is None:
                continue
            h = choice.hole
            center = project(rim)
            u, v = basis(h)
            a, b = (project(tuple(x+y for x,y in zip(rim,d)))-center for d in (u,v))
            length, width, radius = profile(h)
            local = G.QPainterPath()
            local.addRoundedRect(Rect(-length/2,-width/2,length,width), radius, radius)
            path = G.QTransform(a.x(), a.y(), b.x(), b.y(), center.x(), center.y()).map(local)
            self.hits.append((i, path))
            if self.index == i:
                active = path
            if not choice.tool:
                p.fillPath(path, Color(247, 195, 121, 172))
                p.strokePath(path, G.QPen(Color(AMBER), 1, Qt.DashLine))
            elif i < self.index or (i == self.index and self.fraction == 1):
                p.fillPath(path, Color(40, 195, 162, 107))
            elif i == self.index and choice.slot_offset_mm is not None:
                state = frame(choice, self.fraction)
                if state.depth > 0:
                    cut = G.QPainterPath()
                    cut.addPolygon(G.QPolygonF([center + a*x + b*y for x, y in contour(choice, state)]))
                    p.fillPath(cut, Color(40, 195, 162, 107))
        if active:
            ink = TEAL if self.study.choices[self.index].tool else AMBER
            p.strokePath(active, G.QPen(Color("white"), 5))
            p.strokePath(active, G.QPen(Color(ink), 2.6))

    def _show_coverage(self):
        choice = self.study.choices[self.index]
        return bool(choice.disk and self.slice.lines and
                    (not choice.blind or self.slice.floor is not None))

    def _draw_coverage(self, p, x, top, length, scale):
        # Keep the mesh fixed. Only shade the measured opening, bounded by
        # the verified floor on blind features.
        choice = self.study.choices[self.index]
        depth = choice.hole.depth
        if choice.slot_offset_mm is not None:
            limits = slot_section(choice, frame(choice, self.fraction))
        else:
            style = ("pocket",choice.limit_depth) if choice.pocket else "slot" if choice.slot else choice.sweep
            limits = _section(length, depth, choice.size, self.fraction, style)
        z, left, right, start, end = limits
        box = Rect(x-length*scale/2, top, length*scale, depth*scale)
        p.save()
        p.setClipRect(box, Qt.IntersectClip)
        swept = Rect(x+start*scale, top, (end-start)*scale, z*scale)
        p.fillRect(swept, Color(51, 183, 147, 92))
        if choice.pocket:
            if choice.limit_depth < depth:
                p.fillRect(Rect(x+start*scale,top+choice.limit_depth*scale,
                                (end-start)*scale,(depth-choice.limit_depth)*scale),Color(217,145,44,96))
        elif self.fraction < 1 and left is not None and right is not None:
            p.setPen(G.QPen(Color(TEAL), 1.6))
            p.drawLine(Point(x+left*scale,top+z*scale), Point(x+right*scale,top+z*scale))
        p.restore()

    def _draw_section(self, p):
        h = self.study.choices[self.index].hole
        if self._slice_index != self.index:
            m = self._mesh
            self.slice = section(h, m.xyz, m.triangles, m.owners)
            self._material = _material(self.slice.lines)
            self._slice_index = self.index
        length, _, _ = profile(h)
        center = self.detail.center()
        scale = self._zoom*min((self.detail.width()-28)/(1.6*length),
                               (self.detail.height()-80)/(1.5*h.depth))
        self.detail_scale = scale
        if not self.slice.lines:
            p.drawText(self.detail, Qt.AlignCenter, "No section in the display mesh")
            return
        top, base = center.y()-scale*h.depth/2, center.y()+scale*h.depth/2
        if self._material:
            outline = G.QTransform(scale, 0, 0, scale, center.x(), top).map(self._material)
            p.fillPath(outline, Color("#d8dfe4"))
            p.fillPath(outline, G.QBrush(Color("#b7c3cb"), Qt.BDiagPattern))
        if self._show_coverage():
            self._draw_coverage(p, center.x(), top, length, scale)
        # Preserve every intersection. The darker lines are the selected
        # STEP faces. Any break between lines remains open.
        outside, selected = [], []
        for face, a, b in self.slice.lines:
            points = selected if face in h.faces else outside
            points.append(C.QLineF(center.x()+scale*a[0], top+scale*a[1],
                                   center.x()+scale*b[0], top+scale*b[1]))
        p.setPen(G.QPen(Color("#86949e"), 1.5))
        p.drawLines(outside)
        p.setPen(G.QPen(Color(INK), 2.3))
        p.drawLines(selected)
        p.setPen(G.QPen(Color("#637481"), 1.1, Qt.DashLine))
        p.drawLine(Point(center.x(), top), Point(center.x(), base))
        p.setBrush(Color("white"))
        p.setPen(G.QPen(Color(INK), 1.4))
        p.drawEllipse(Point(center.x(), top), 3, 3)
        if self.slice.floor is not None:
            p.setBrush(Color(INK))
            p.drawEllipse(Point(center.x(), base), 3, 3)
        p.setBrush(Qt.NoBrush)
        width = length*scale
        if self.detail.top()+43 < top and width < self.detail.width()-16:
            p.setPen(G.QPen(Color("#86949e"), 1))
            for sign in (-1,1):
                x = center.x() + sign*width/2
                p.drawLine(Point(x,top-4), Point(x,top-24))
                p.drawLine(Point(x-3,top-15), Point(x+3,top-21))
            p.drawLine(Point(center.x()-width/2, top-18), Point(center.x()+width/2, top-18))
            p.setPen(Color(INK))
            p.drawText(Rect(center.x()-58,top-42,116,18), Qt.AlignCenter, f"{length:.5g} mm")
        if base-top > 24 and width > 130:
            p.drawText(Rect(center.x()+8,center.y()-10,90,20), Qt.AlignVCenter, f"{h.depth:.5g} mm")

    def paintEvent(self, event):
        self.hits = []
        p = G.QPainter(self)
        try:
            drafting_surface(p, self.rect())
            p.setRenderHint(G.QPainter.Antialiasing)
            p.setRenderHint(G.QPainter.SmoothPixmapTransform)
            font = self.font()
            font.setPixelSize(12)
            p.setFont(font)
            p.setPen(Color(MUTED))
            if self.issue:
                p.drawText(self.rect().adjusted(24,0,-24,0), Qt.AlignCenter | Qt.TextWordWrap, self.issue)
                return
            self._ensure_model()
            w, h = self.width(), self.height()
            split = int(w*.52)
            ref = Rect(0, 60, split, h-115)
            self.detail = Rect(split+12, 60, w-split-26, h-115)
            self.reference_scale = self._table_plan(p, ref) if self.table else self._reference(p, ref)
            sliced = self.section.isChecked() and self.rim is not None
            p.save()
            p.setClipRect(self.detail)
            if sliced:
                self._draw_section(p)
            else:
                self.detail_scale = self._zoom * min((self.detail.width()-20)/self._mesh.width,
                                                    (self.detail.height()-24)/self._mesh.height)
                self._detail_rect = self._detail_target(self._cache[0])
                self._model(p)
            p.restore()
            font.setPixelSize(13)
            font.setWeight(G.QFont.DemiBold)
            p.setFont(font)
            p.setPen(Color(INK))
            p.drawText(Point(16, 29), "VF-2SS")
            title = "Section" if sliced else "STEP"
            p.drawText(Point(split+16, 29), f"{title}   ·   {self.detail_scale/self.reference_scale:.1f}×")
            font.setPixelSize(12)
            font.setWeight(G.QFont.Normal)
            p.setFont(font)
            p.setPen(Color(MUTED))
            dims = " × ".join(f"{n:.6g}" for n in self.plate.size)
            p.drawText(Point(split+16, 51), f"X, Y, Z    {dims} mm")
            p.drawText(Rect(12,h-53,split-24,49), Qt.AlignCenter | Qt.TextWordWrap,
                       ("Centered for scale only.\nActual pose and fixture unknown."
                        if self._fixture is None else "Blue fixture · Illustrative pose\nCheck solids in Fixture"))
            foot = Rect(split+6,h-53,w-split-12,49)
            if not self.rim:
                p.drawText(foot, Qt.AlignCenter, "STEP only · No verified opening here")
            elif sliced:
                hole = self.study.choices[self.index].hole
                end = "Through" if hole.kind not in CLOSED else "Floor unconfirmed"
                if self.slice.floor is not None:
                    end = f"Floor · Face {self.slice.floor+1}"
                key = "Teal shows simulated removal" if self._show_coverage() else "STEP mesh section"
                p.drawText(foot, Qt.AlignCenter, f"{end}    ·    Depth {hole.depth:g} mm\n{key}")
            elif self.study.choices[self.index].hole.kind in CLOSED:
                hole = self.study.choices[self.index].hole
                direction = "Rear rim projected" if hole.axis[0]-hole.axis[1]+hole.axis[2] <= 0 else "Rim projected"
                p.drawText(foot, Qt.AlignCenter, f"{direction}    ·    Depth {hole.depth:g} mm")
            elif w-split > 220:
                base = Point(self.detail.center().x()-84, h-28)
                for text, line, fill in (("Simulated", TEAL, "#a1dbcf"), ("Unresolved", AMBER, "#f4d7ad")):
                    p.setPen(G.QPen(Color(line), 1.2, Qt.SolidLine if line == TEAL else Qt.DashLine))
                    p.setBrush(Color(fill))
                    p.drawEllipse(base, 4.5, 4.5)
                    p.setBrush(Qt.NoBrush)
                    p.setPen(Color(MUTED))
                    p.drawText(base+Point(11,4), text)
                    base += Point(90,0)
            if self.hasFocus():
                p.setPen(G.QPen(Color(TEAL), 1.5))
                p.drawRoundedRect(self.rect().adjusted(2,2,-2,-2), 5, 5)
        finally:
            p.end()

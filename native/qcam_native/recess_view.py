"""Measured local recesses. No stock outline or material below the floor is inferred."""
import math

from qcam_core.simulation import contour, frame
from qcam_core.study_report import volume_text
from .cut_view import _cross, _extrusion, _pocket_layers, _rim
from .qt_compat import Qt, QtCore as C, QtGui as G, QtWidgets as W
from .stock_view import StockView, Point, Ink, _gradient, _path, _unit
from .studio import INK, drafting_surface

TEAL, AMBER = "#007C75", "#AF580B"


def _profile(choice):
    """Return measured overall length, width and radius in the feature plane."""
    if not choice.blind:
        return None
    h = choice.hole
    if h.kind == "Blind hole":
        dims = h.diameter, h.diameter, h.diameter/2
    else:
        dims = h.length, h.width, h.radius
    length, width, radius = dims
    if (not all(math.isfinite(n) for n in (*dims, h.depth))
            or min(length, width, h.depth) <= 0 or not 0 <= radius <= min(length,width)/2 + 1e-7):
        return None
    return dims


def _outline(length, width, radius):
    # Walk the actual cap arcs counterclockwise in the local tangent plane.
    # A circle and an obround are the limiting cases of the same section.
    dx, dy = length/2-radius, width/2-radius
    for j, (x, y) in enumerate(((dx,dy),(-dx,dy),(-dx,-dy),(dx,-dy))):
        if not radius:
            yield x, y
            continue
        for i in range(49):
            a = (j+i/48)*math.pi/2
            yield x+radius*math.cos(a), y+radius*math.sin(a)


class RecessView(StockView):
    """Local rim-to-floor cutaway synchronized to the shared event index."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAccessibleName("Measured recess section")
        self._fit.setAccessibleName("Fit recess")
        self.setToolTip("Drag to orbit · Shift-drag to pan · Scroll to zoom · Home to fit")
        self.plan = W.QPushButton("Plan",self)
        self.plan.setAccessibleName("Show pocket plan")
        self.plan.setToolTip("Inspect corners from above (P)")
        self.plan.setCheckable(True)
        self.plan.setFixedSize(59,32)
        self.plan.setCursor(Qt.PointingHandCursor)
        self.plan.setObjectName("line")
        self.plan.toggled.connect(self._toggle_plan)
        self.plan.hide()
        self.depth_result = W.QPushButton(self)
        self.corner_result = W.QPushButton(self)
        self._results = W.QButtonGroup(self)
        for button in (self.depth_result, self.corner_result):
            button.setObjectName("line")
            button.setCheckable(True)
            button.setCursor(Qt.PointingHandCursor)
            self._results.addButton(button)
            button.hide()
        self.depth_result.clicked.connect(lambda: self.plan.setChecked(False))
        self.corner_result.clicked.connect(lambda: self.plan.setChecked(True))

    def _place_results(self):
        split = self._split
        show = split is not None and self.width() >= 360 and self.height() >= 260
        self.depth_result.setVisible(show)
        self.corner_result.setVisible(show)
        if not show:
            return
        width = min(184, (self.width()-28)//2)
        for button, x, name, value in (
                (self.depth_result, -width-4, "Depth", split.depth_mm3),
                (self.corner_result, 4, "Corners", split.corners_mm3)):
            button.setGeometry(self.width()//2+x, self.height()-45, width, 33)
            text = f"{name}   {volume_text(value)} mm³"
            if button.fontMetrics().horizontalAdvance(text) > width-26:
                text = f"{name}   {value:.4g} mm³"
            button.setText(text)

    def _set_results(self, split):
        if self._split == split:
            return
        self._split = split
        if split is not None:
            self.depth_result.setToolTip(
                f"Show cutaway (D) · {split.depth_gap_mm:g} mm below the reachable layers "
                "across the entire pocket floor.")
            self.corner_result.setToolTip(
                f"Show plan (C) · Four corners above the {split.reach_mm:g} mm limit. "
                f"Modeled radius {split.radius_mm:g} mm.")
            (self.corner_result if self.plan.isChecked() else self.depth_result).setChecked(True)
        else:
            for button in (self.depth_result, self.corner_result):
                button.setText("")
                button.setToolTip("")
        self._place_results()

    def _toggle_plan(self, checked):
        previous = self._zoom,self._pan
        self._zoom,self._pan = self._other_camera
        self._other_camera = previous
        if self._split is not None:
            (self.corner_result if checked else self.depth_result).setChecked(True)
        self.setToolTip("Drag to pan · Scroll to zoom · P for cutaway" if checked else
                        "Drag to orbit · Shift-drag to pan · Scroll to zoom · Home to fit")
        self.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.plan.move(self.width()-122,8)
        self._place_results()

    def clear(self):
        if hasattr(self,"plan"):
            self.plan.setChecked(False)
            self.plan.hide()
            self._set_results(None)
        self._split = None
        self._other_camera = 1.,Point()
        super().clear()
        self.indices = ()
        self._geometry = {}
        self._section = G.QPainterPath()
        self._floor = G.QPainterPath()
        self.issue = "Select a measured recess."

    def bind(self, study, stock, body):
        # Deliberately independent of whole-plate eligibility.
        self.clear()
        if study.source_key != body.key or study.geometry != body.index.geometry_digest:
            self.issue = "Reopen the original solid to verify this section."
            return False
        for i, choice in enumerate(study.choices):
            profile = _profile(choice)
            if profile:
                self._geometry[i] = profile
        if not self._geometry:
            return False
        self.indices = tuple(self._geometry)
        self.study = study
        self.set_frame(0, 0.)
        return True

    def set_frame(self, index, fraction):
        if not self.study:
            return
        changed = index != self.index
        super().set_frame(index, fraction)
        if changed:
            self._section = G.QPainterPath()
            self._floor = G.QPainterPath()
        self._fit.setVisible(index in self._geometry)
        pocket = index in self._geometry and self.study.choices[index].pocket
        self._set_results(self.study.choices[index].pocket_residual if pocket else None)
        if not pocket:
            self.plan.setChecked(False)
        self.plan.setVisible(pocket)
        if index not in self._geometry:
            self.issue = "This event has no verified flat floor."
            self.setAccessibleDescription(self.issue)
            return
        self.issue = ""
        choice = self.study.choices[index]
        h = choice.hole
        extra = " P toggles the plan." if pocket else ""
        if self._split:
            split = self._split
            extra += (f" Final material at {split.reach_mm:g} mm reach. "
                      f"Depth {volume_text(split.depth_mm3)} cubic mm. "
                      f"Corners {volume_text(split.corners_mm3)} cubic mm. "
                      "D for depth, C for corners.")
        elif pocket:
            extra += " No supported disk. Depth and corner contributions unknown."
        self.setAccessibleDescription(
            f"{h.kind}, {h.depth:g} mm deep. Left and right select measured recesses. "
            "Drag to orbit. Shift-drag to pan. Scroll to zoom. Home to fit." + extra)

    def fit(self):
        super().fit()
        self._angle, self._tilt = math.radians(25), math.radians(33)

    def _rotate(self, dx, dy):
        if self.plan.isChecked():
            self._pan += Point(dx, -dy)*24
            self.update()
            return
        super()._rotate(dx, dy)
        # Always leave both the depth and the floor visible.
        self._tilt = min(math.radians(77), self._tilt)

    def keyPressEvent(self, event):
        if (self._split and event.modifiers() == Qt.NoModifier and
                event.key() in (Qt.Key_D, Qt.Key_C)):
            self.plan.setChecked(event.key() == Qt.Key_C)
            event.accept()
        elif event.key() == Qt.Key_P and event.modifiers() == Qt.NoModifier and not self.plan.isHidden():
            self.plan.toggle()
            event.accept()
        elif self.study and event.key() in (Qt.Key_Left, Qt.Key_Right):
            if event.key() == Qt.Key_Right:
                target = next((i for i in self.indices if i > self.index), None)
            else:
                target = next((i for i in reversed(self.indices) if i < self.index), None)
            if target is not None:
                self.picked.emit(target)
            event.accept()
        else:
            super().keyPressEvent(event)

    def mousePressEvent(self, event):
        super().mousePressEvent(event)
        if self.plan.isChecked():
            self._panning = True

    def mouseReleaseEvent(self, event):
        pick = (self._press is not None and not self._panning and not self._dragging
                and self._section.contains(event.position()))
        super().mouseReleaseEvent(event)
        if pick:
            self.picked.emit(self.index)

    def _projection(self, dims, h):
        depth = h.depth
        length, width, radius = dims
        plan = self.plan.isChecked()
        a,b = (1.,0.) if plan else (math.cos(self._angle), math.sin(self._angle))
        c,d = (0.,1.) if plan else (math.cos(self._tilt), math.sin(self._tilt))
        # Exact projected dimensions of a rectangle offset by its corner radius.
        span_x = abs(a)*(length-2*radius) + abs(b)*(width-2*radius) + 2*radius
        span_y = abs(b)*(length-2*radius) + abs(a)*(width-2*radius) + 2*radius
        reserve = 182 if not self.depth_result.isHidden() else 114
        scale = min((self.width()-(122 if plan else 174))/span_x, (self.height()-reserve)/(d*span_y+c*depth))
        self._scale = scale*self._zoom
        self._u = Point(a,-d*b)*self._scale
        self._v = Point(-b,-d*a)*self._scale
        self._drop = Point(0.,c*depth*self._scale)
        offset = 0 if plan else 46*self._zoom
        self._origin = self._pan + Point(self.width()/2-offset,self.height()/2) - self._drop/2
        # The camera faces the selected feature. Recover the original STEP
        # directions for the triad, including tilted and underside recesses.
        if h.kind == "Blind hole":
            seed = _unit(min(range(3), key=lambda i: abs(h.axis[i])))
            vec = _cross(h.axis, seed)
            tangent = tuple(x/math.hypot(*vec) for x in vec)
        else:
            tangent = h.direction
        self._columns = tuple(self._u*u+self._v*v-self._drop*(n/depth)
                              for u,v,n in zip(tangent,_cross(h.axis,tangent),h.axis))
        return [self._origin + self._u*x + self._v*y for x,y in _outline(*dims)]

    def _surfaces(self, p, rim):
        # The convex outline is counterclockwise in model coordinates. Keep
        # only the far half of the wall, exposing the full measured floor.
        left = min(range(len(rim)), key=lambda i: (rim[i].x(), rim[i].y()))
        right = max(range(len(rim)), key=lambda i: (rim[i].x(), -rim[i].y()))
        far = rim[right:left+1] if left > right else rim[right:]+rim[:left+1]
        wall = _path(far + [pt+self._drop for pt in reversed(far)])
        self._floor = _path([pt+self._drop for pt in rim])
        self._section = wall.united(self._floor)
        # Vary luminance by the inward-facing normal. A long flat wall keeps
        # one shade up to a sharp corner; circular caps roll into that shade.
        gradient = G.QLinearGradient(Point(far[-1].x(),0),Point(far[0].x(),0))
        width = far[0].x()-far[-1].x()
        for a,b in zip(far,far[1:]):
            dx,dy = a.x()-b.x(), (b.y()-a.y())/math.sin(self._tilt)
            if dx <= 1e-7:
                continue
            light = int(76+(64*dx+27*dy)/math.hypot(dx,dy))
            shade = Ink(light,light+11,light+22)
            for pos in (b.x()+dx*.01,a.x()-dx*.01):
                gradient.setColorAt((pos-far[-1].x())/width,shade)
        p.setPen(G.QPen(Ink("#656e78"), 1.))
        p.setBrush(gradient)
        p.drawPath(wall)
        p.setBrush(Qt.NoBrush)
        p.setPen(G.QPen(Ink(255,255,255,180),1.3))
        p.drawPolyline(G.QPolygonF([pt+Point(0,1) for pt in far]))
        rect = self._floor.boundingRect()
        p.setPen(G.QPen(Ink("#687481"),1.1))
        p.setBrush(_gradient(rect.topLeft(),rect.bottomRight(),(
            (0,"#9aa6af"),(.36,"#c2cbd1"),(.74,"#e3e8eb"),(1,"#c8d1da"))))
        p.drawPath(self._floor)
        p.save()
        p.setClipPath(self._floor)
        p.setBrush(Qt.NoBrush)
        for size in (20, 10, 4):
            p.setPen(G.QPen(Ink(27,38,49,18),size))
            p.drawPolyline(G.QPolygonF([pt+self._drop for pt in far]))
        p.restore()
        return rim[right]

    def _coverage(self, p, choice, state):
        down = self._drop*(state.depth/choice.hole.depth)
        if state.depth > 0:
            points = [self._origin+self._u*x+self._v*y for x,y in contour(choice,state)]
            p.fillPath(_extrusion(points, down), Ink(0,157,133,42))
            p.setPen(G.QPen(Ink("#148373"),1.3))
            p.setBrush(Ink(44,192,164,96))
            p.drawPath(_path(points).translated(down))
        if self.fraction < 1 and state.angle is not None and state.offset is not None:
            position = self._origin+(self._u*math.cos(state.angle)+self._v*math.sin(state.angle))*state.offset
            tip = position+down
            disk = _rim(tip,self._u,self._v,choice.size/2)
            p.setPen(G.QPen(Ink("#106452"),1.8))
            p.setBrush(Ink(7,123,104,91))
            p.drawPath(disk)
            p.setPen(G.QPen(Ink("#d7fff3"),1.1))
            p.drawLine(tip-Point(5,0),tip+Point(5,0))
            p.drawLine(tip-Point(0,5),tip+Point(0,5))

    def _depth(self, p, anchor, depth, state, limit=None):
        end = anchor + self._drop
        x = anchor.x()+35
        label = f"{depth:.5g} mm"
        if (x+20+p.fontMetrics().horizontalAdvance(label) > self.width()
                or x < 0 or anchor.y()<38 or end.y()>self.height()-39):
            return False
        p.setPen(G.QPen(Ink("#78838e"),1.))
        for tip in (anchor,end):
            p.drawLine(tip+Point(5,0), Point(x+6,tip.y()))
            p.drawLine(Point(x-3,tip.y()+3),Point(x+3,tip.y()-3))
        p.drawLine(Point(x,anchor.y()),Point(x,end.y()))
        if limit and limit < depth:
            stop = anchor.y()+self._drop.y()*limit/depth
            p.setPen(G.QPen(Ink(AMBER),2))
            p.drawLine(Point(x,stop),Point(x,end.y()))
            p.drawLine(Point(x-4,stop),Point(x+4,stop))
            gap = f"{depth-limit:.4g} mm left"
            if (end.y()-stop>36 and stop-anchor.y()>36 and
                    x+16+p.fontMetrics().horizontalAdvance(gap)<self.width()):
                p.drawText(Point(x+11,(stop+end.y())/2+4),gap)
        if state:
            here = Point(x,anchor.y()+self._drop.y()*state.depth/depth)
            p.setPen(G.QPen(Ink(TEAL),2.5))
            p.drawLine(Point(x,anchor.y()),here)
            p.setPen(Qt.NoPen)
            p.setBrush(Ink(TEAL))
            p.drawEllipse(here,3.5,3.5)
        p.setPen(Ink("#5c6671"))
        p.drawText(Point(x+11,anchor.y()-6),"Rim")
        p.drawText(Point(x+11,end.y()+14),"Floor")
        p.setPen(Ink("#1f292f"))
        p.drawText(Point(x+11,(anchor.y()+end.y())/2+4),label)
        return True

    def _plan_view(self, p, choice, state, rim):
        self._section = self._floor = _path(rim)
        p.fillPath(self._floor,Ink("#dce2e6"))
        p.strokePath(self._floor,G.QPen(Ink(INK),1.2))
        if state:
            _pocket_layers(p,choice,state,self._origin,self._u,self._v,Point(),self._floor)
            bounds = self._floor.boundingRect()
            radius = choice.limit_radius
            if radius > choice.hole.radius and bounds.top()>72 and bounds.right()<self.width()-14:
                # Witness points to the actual rounded boundary, not a tool center.
                gap = self._scale*radius*(1-1/math.sqrt(2))
                point = bounds.topRight()+Point(-gap,gap)
                end = bounds.topRight()+Point(-22,-19)
                p.setPen(G.QPen(Ink(AMBER),1.1))
                p.drawLine(point,end)
                text = f"R {radius:g} mm"
                p.drawText(end-Point(p.fontMetrics().horizontalAdvance(text)+6,-4),text)
        else:
            p.fillPath(self._floor,Ink(230,169,85,95))

    def paintEvent(self, event):
        p = G.QPainter(self)
        try:
            drafting_surface(p, self.rect())
            p.setRenderHint(G.QPainter.Antialiasing)
            p.setPen(Ink(INK))
            font = self.font()
            font.setPixelSize(13)
            p.setFont(font)
            if self.issue:
                p.drawText(self.rect(), Qt.AlignCenter, self.issue)
                return
            choice = self.study.choices[self.index]
            h = choice.hole
            dims = self._geometry[self.index]
            rim = self._projection(dims,h)
            state = frame(choice,self.fraction) if choice.disk else None
            if self.plan.isChecked():
                self._plan_view(p,choice,state,rim)
                dimensioned = False
            else:
                anchor = self._surfaces(p,rim)
                p.setPen(G.QPen(Ink(TEAL if choice.tool else AMBER),1.3,Qt.DashLine))
                p.setBrush(Qt.NoBrush)
                p.drawPath(_path(rim))
                if state and choice.pocket:
                    _pocket_layers(p,choice,state,self._origin,self._u,self._v,
                                   -self._drop/h.depth,_path(rim))
                elif state:
                    self._coverage(p,choice,state)
                dimensioned = self._depth(p,anchor,h.depth,state,choice.limit_depth if choice.pocket else None)
            p.setPen(Ink(INK))
            profile = f"Ø {h.diameter:g}" if h.kind == "Blind hole" else f"{dims[0]:g} × {dims[1]:g}"
            size = f"{profile} mm" if dimensioned else f"{profile} mm   ·   {h.depth:g} mm deep"
            room = self.width() - (148 if choice.pocket else 86)
            p.drawText(Point(18,27),p.fontMetrics().elidedText(size, Qt.ElideRight, room))
            if not self.depth_result.isHidden():
                p.setPen(Ink("#52647A"))
                # Avoid subtracting two nearly equal volumes at the final layer.
                left = self._split.total_mm3 if self.fraction == 1 else choice.volume - state.removed
                progress = f"Layer {state.depth:.4g} mm   ·   {volume_text(left)} mm³ left now"
                p.drawText(Point(18,49),progress)
                font.setBold(True)
                p.setFont(font)
                p.setPen(Ink(AMBER if self._split.total_mm3 else TEAL))
                p.drawText(C.QRectF(0,self.height()-74,self.width(),25), Qt.AlignCenter,
                           f"{volume_text(self._split.total_mm3)} mm³ left at end")
                if self.width() >= 600:
                    self._axes(p)
                return
            p.setPen(Ink(TEAL if choice.tool else AMBER))
            status = (f"{state.removed:,.2f} of {choice.volume:,.2f} mm³ removed" if state
                      else f"{volume_text(choice.volume)} mm³ unresolved")
            if self._split:
                status = (f"Depth {volume_text(self._split.depth_mm3)}   ·   "
                          f"Corners {volume_text(self._split.corners_mm3)} mm³")
            elif choice.pocket:
                status += "   ·   Split unavailable"
            status = p.fontMetrics().elidedText(status, Qt.ElideRight, self.width()-16)
            p.drawText(C.QRectF(0,self.height()-39,self.width(),28),Qt.AlignCenter,status)
            if self.width() > 464 and p.fontMetrics().horizontalAdvance(status) < self.width()-210:
                self._axes(p)
        finally:
            p.end()

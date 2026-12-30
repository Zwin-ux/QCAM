"""Dimensioned opening sections and top views of real trimmed STEP faces."""
from collections import Counter
from math import floor, log10

from .design import WARNING
from .qt_compat import Qt, QtCore as C, QtGui as G, QtWidgets as W, Signal
from .studio import INK, BLUE, PAPER


def value(number):
    text = f"{number:,.4f}".rstrip("0").rstrip(".")
    return text if text != "-0" else "0"


def _face_plan(mesh, index):
    """A face-local mesh silhouette. Use boundary incidence to keep internal holes."""
    face = mesh["faces"][index]
    span = range(face["start"], face["start"] + face["count"], 3)
    xyz, triangles = mesh["vertices"], mesh["triangles"]
    fill = G.QPainterPath()
    fill.setFillRule(Qt.WindingFill)
    edges = Counter()
    for i in span:
        a, b, c = (tuple(xyz[3*j:3*j+2]) for j in triangles[i:i+3])
        if (b[0]-a[0])*(c[1]-a[1]) < (b[1]-a[1])*(c[0]-a[0]):
            b,c = c,b
        fill.moveTo(*a)
        fill.lineTo(*b)
        fill.lineTo(*c)
        fill.closeSubpath()
        for x, y in ((a,b),(b,c),(c,a)):
            edges[tuple(sorted((x,y)))] += 1
    outline = G.QPainterPath()
    for (a,b),count in edges.items():
        if count == 1:
            outline.moveTo(*a)
            outline.lineTo(*b)
    return fill, outline


def _line(p, x, y, xx, yy):
    p.drawLine(C.QLineF(x,y,xx,yy))


def _text(p,x,y,content,ink=INK):
    fm = p.fontMetrics()
    w = fm.horizontalAdvance(content)+15
    rect = C.QRectF(x-w/2,y-fm.height()/2-3,w,fm.height()+6)
    p.setPen(Qt.NoPen)
    p.setBrush(G.QColor("#f8fbff"))
    p.drawRoundedRect(rect,4,4)
    p.setPen(G.QColor(ink))
    p.drawText(rect,Qt.AlignCenter,content)


def _dimension(p,x,y,end_x,end_y,text):
    p.setPen(G.QPen(G.QColor("#516782"),1.15))
    _line(p,x,y,end_x,end_y)
    for xx,yy in ((x,y),(end_x,end_y)):
        _line(p,xx-3.5,yy+3.5,xx+3.5,yy-3.5)
    if x==end_x:
        _text(p,x+22,(y+end_y)/2,text)
    else:
        _text(p,(x+end_x)/2,y,text)


def _axial_section(p, target, x, top, scale, selected, *, compact=False, coverage=None):
    """Draw the same two verified walls at either inspection scale."""
    first, pilot = target["stages"]
    mid = top + first["depth_mm"] * scale
    base = top + (first["depth_mm"] + pilot["depth_mm"]) * scale
    areas = {}
    for i, (stage, upper, lower, fill, edge) in enumerate((
            (first, top, mid, "#c1d7ff", "#245cbd"),
            (pilot, mid, base, "#a7e5df", "#007870"))):
        start = stage["start_diameter_mm"] * scale / 2
        end = stage["end_diameter_mm"] * scale / 2
        path = G.QPainterPath()
        path.moveTo(x-start, upper)
        path.lineTo(x+start, upper)
        path.lineTo(x+end, lower)
        path.lineTo(x-end, lower)
        path.closeSubpath()
        face = stage["face"]
        areas[face] = path
        active = selected == face
        if coverage is not None and not coverage[i]:
            fill, edge = "#ffefd9", WARNING
        elif coverage is None and compact and not active and selected is not None:
            fill = "#e9edf2"
        p.fillPath(path, G.QColor(fill))
        p.setPen(G.QPen(G.QColor(edge), 1, Qt.DashLine))
        _line(p, x-start, upper, x+start, upper)
        _line(p, x-end, lower, x+end, lower)
        weight = (2.6 if active else 1.3) if compact else (3.6 if active else 2.2)
        p.setPen(G.QPen(G.QColor(edge), weight))
        for side in (-1, 1):
            _line(p, x+side*start, upper, x+side*end, lower)
    if target["shoulder_face"] is not None:
        outer = first["end_diameter_mm"] * scale / 2
        inner = pilot["start_diameter_mm"] * scale / 2
        p.setPen(G.QPen(G.QColor(INK if coverage is not None else "#245cbd"), 1.3 if compact else 2.2))
        for side in (-1, 1):
            _line(p, x+side*outer, mid, x+side*inner, mid)
    p.setPen(G.QPen(G.QColor("#52708d"), 1, Qt.DashDotLine))
    extra = 5 if compact else 13
    _line(p, x, top-extra, x, base+extra)
    return areas


class ProfileSection(W.QWidget):
    """A passive axial view. Reading one wall must never change the current study."""
    def __init__(self):
        super().__init__()
        self.setFocusPolicy(Qt.NoFocus)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAccessibleName("Opening section · wide entry above pilot")
        self.setFixedWidth(148)
        self.setMinimumHeight(76)
        self.target = self.selected = self.coverage = None
        self.hide()

    def present(self, profile=None, stage=None, *, assessment=None):
        target = profile.target() if profile is not None else None
        self.target = target
        self.selected = profile.stages[stage].face if stage is not None else None
        self.coverage = (tuple(stage.tool is not None for stage in assessment.stages)
                         if target and assessment is not None else None)
        if target:
            wide, lower = (f"F{s.face + 1}" for s in profile.stages)
            name = f"{profile.kind.capitalize()}. Entry wall {wide}. Pilot wall {lower}."
            if self.selected is not None:
                name += f" Selected wall F{self.selected + 1}."
            if profile.shoulder_face is not None:
                name += f" Shoulder F{profile.shoulder_face + 1} at {profile.stages[0].depth_mm:.6g} mm."
            if self.coverage is not None:
                mouth, pilot = ("covered" if covered else "unavailable" for covered in self.coverage)
                name += f" Wide entry {mouth}. Pilot {pilot}. Nominal disk envelope only."
            self.setAccessibleDescription(name)
        else:
            self.setAccessibleDescription("")
        self.setVisible(target is not None)
        self.update()

    def paintEvent(self, event):
        if not self.target:
            return
        p = G.QPainter(self)
        try:
            p.setRenderHint(G.QPainter.Antialiasing)
            p.fillRect(self.rect(), G.QColor("#f5f8fc"))
            w, h = self.width(), self.height()
            first, pilot = self.target["stages"]
            depth = first["depth_mm"] + pilot["depth_mm"]
            width = first["start_diameter_mm"]
            font = self.font()
            font.setPixelSize(12)
            font.setWeight(G.QFont.DemiBold)
            faces = [s['face'] for s in (first, pilot)]
            shoulder = self.target["shoulder_face"]
            if shoulder is not None:
                faces.append(shoulder)
            label_width = max(G.QFontMetrics(font).horizontalAdvance(f"F{face+1}") for face in faces)
            diagram = w - label_width - 31
            scale = min((diagram - 16)/width, (h - 20)/depth)
            if scale <= 0:
                return
            x = diagram/2
            top = (h-depth*scale)/2
            mid = top + first["depth_mm"] * scale
            shoulder_label_y = min(h-30, max(30, mid))
            divide, gap = (shoulder_label_y, 17) if shoulder is not None else (h/2, 10)
            areas = _axial_section(p, self.target, x, top, scale, self.selected,
                                   compact=True, coverage=self.coverage)
            for i, stage in enumerate((first, pilot)):
                face = stage["face"]
                active = self.selected == face
                ink = "#245cbd" if not i else "#007870"
                if self.coverage is not None and not self.coverage[i]:
                    ink = WARNING
                bounds = areas[face].boundingRect()
                y = bounds.center().y()
                label_y = max(12, min(divide-gap, y)) if not i else min(h-12, max(divide+gap, y))
                edge = (stage["start_diameter_mm"] + stage["end_diameter_mm"]) * scale / 4
                p.setPen(G.QPen(G.QColor(ink if active else "#8595a9"), 1.6 if active else 1))
                _line(p, x+edge+2, y, diagram+4, label_y)
                _line(p, diagram+4, label_y, diagram+10, label_y)
                if active:
                    p.setBrush(G.QColor(ink))
                    p.drawEllipse(C.QPointF(diagram+10, label_y), 2.4, 2.4)
                p.setPen(G.QColor(ink if active or self.selected is None else "#555f6f"))
                font.setWeight(G.QFont.DemiBold if active else G.QFont.Normal)
                p.setFont(font)
                box = C.QRectF(diagram+16, label_y-11, label_width+6, 22)
                p.drawText(box, Qt.AlignLeft | Qt.AlignVCenter, f"F{face+1}")
            if shoulder is not None:
                outer = first["end_diameter_mm"] * scale / 2
                p.setPen(G.QPen(G.QColor(INK), 1, Qt.DotLine))
                _line(p, x+outer+2, mid, diagram+4, shoulder_label_y)
                _line(p, diagram+4, shoulder_label_y, diagram+10, shoulder_label_y)
                p.setPen(G.QColor(INK))
                font.setWeight(G.QFont.Normal)
                p.setFont(font)
                box = C.QRectF(diagram+16, shoulder_label_y-11, label_width+6, 22)
                p.drawText(box, Qt.AlignLeft | Qt.AlignVCenter, f"F{shoulder+1}")
        finally:
            p.end()


class RegionCanvas(W.QWidget):
    """The highlighted area is measured profile or floor, never surrounding stock."""
    picked = Signal(int)

    def __init__(self, mesh):
        super().__init__()
        self.mesh = mesh
        self.target = None
        self.plans, self.areas = {}, {}
        self.selected = None
        self._at = None
        self.setMinimumSize(280,210)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName("Local geometry")
        self.setToolTip("Pick a stage, floor or island. Drag to pan. Wheel or +/− to zoom. Home to fit.")
        self.fit()

    def bind(self, target):
        self.target = target
        self.plans = {}
        self.areas = {}
        if target and "islands" in target:
            for i in [target["face"]]+[a["cap"] for a in target["islands"]]:
                self.plans[i] = _face_plan(self.mesh, i)
        self.selected = None
        self.fit()

    def fit(self):
        self.scale, self.shift = 1., C.QPointF()
        self._at = None
        self.update()

    def magnify(self, steps, point=None):
        before = self.scale
        self.scale = min(16., max(.35, before*1.2**max(-12,min(12,steps))))
        point = point or C.QPointF(self.rect().center())
        anchor = point-C.QPointF(self.width()*.5,self.height()*.5)
        self.shift = anchor + (self.shift-anchor)*(self.scale/before)
        self.update()

    def wheelEvent(self, event):
        self.magnify(event.angleDelta().y()/120., event.position())
        event.accept()

    def keyPressEvent(self,event):
        key = event.key()
        if key in (Qt.Key_Plus,Qt.Key_Equal,Qt.Key_Minus):
            self.magnify(-1 if key==Qt.Key_Minus else 1)
        elif key==Qt.Key_Home:
            self.fit()
        elif key in (Qt.Key_Left,Qt.Key_Right,Qt.Key_Up,Qt.Key_Down):
            self.shift += {Qt.Key_Left:C.QPointF(-24,0),Qt.Key_Right:C.QPointF(24,0),
                           Qt.Key_Up:C.QPointF(0,-24),Qt.Key_Down:C.QPointF(0,24)}[key]
            self.update()
        else:
            super().keyPressEvent(event)
            return
        event.accept()

    def mousePressEvent(self,event):
        if event.button()==Qt.LeftButton:
            self._at = (event.position(), self.shift)
            self.setFocus()
            event.accept()

    def mouseMoveEvent(self,event):
        if self._at and event.buttons() & Qt.LeftButton:
            delta = event.position()-self._at[0]
            if delta.manhattanLength()>3:
                self.shift = self._at[1]+delta
                self.setCursor(Qt.ClosedHandCursor)
                self.update()

    def mouseReleaseEvent(self,event):
        if event.button()==Qt.LeftButton and self._at:
            at,self._at = self._at,None
            self.unsetCursor()
            if (event.position()-at[0]).manhattanLength()<=3:
                for i,area in reversed(list(self.areas.items())):
                    if area.contains(event.position()):
                        self.picked.emit(i)
                        break

    def paintEvent(self,event):
        p=G.QPainter(self)
        try:
            p.fillRect(self.rect(),G.QColor(PAPER))
            p.setPen(G.QPen(G.QColor("#d5dfed"),1.4))
            for y in range(14,self.height(),22):
                for x in range(14,self.width(),22):
                    p.drawPoint(x,y)
            p.setRenderHint(G.QPainter.Antialiasing)
            p.setFont(self.font())
            self.areas = {}
            if self.target:
                c = C.QPointF(self.width()/2,self.height()/2)+self.shift
                if self.plans:
                    self._floor(p,c)
                else:
                    self._profile(p,c)
            if self.hasFocus():
                p.setBrush(Qt.NoBrush)
                p.setPen(G.QPen(G.QColor(BLUE),2))
                p.drawRect(self.rect().adjusted(1,1,-1,-1))
        finally:
            p.end()

    def _floor(self,p,c):
        item = self.target
        bounds = self.plans[item["face"]][0].boundingRect()
        if bounds.isEmpty():
            return
        scale = self.scale*min((self.width()-116)/bounds.width(),(self.height()-126)/bounds.height())
        view = G.QTransform()
        view.translate(c.x(),c.y())
        view.scale(scale,-scale)
        view.translate(-bounds.center().x(),-bounds.center().y())
        for i,(fill,path) in self.plans.items():
            cap = i!=item["face"]
            color = "#a2590a" if cap else "#245cbd"
            paint = "#ffcd86" if cap else "#c0d7ff"
            selected = self.selected==i
            self.areas[i] = view.map(fill)
            p.fillPath(self.areas[i],G.QColor(paint))
            p.setPen(G.QPen(G.QColor("#0d3468" if selected else color),3 if selected else 1.6))
            p.setBrush(Qt.NoBrush)
            p.drawPath(view.map(path))
            if cap:
                box = self.areas[i].boundingRect()
                if box.width()>38 and box.height()>24:
                    _text(p,box.center().x(),box.center().y(),f"F{i+1}",color)
        length = 10**floor(log10(100/scale))
        length *= next(f for f in (5,2,1) if length*scale*f<=100.01)
        xx,y = 20.,self.height()-24.
        p.setPen(G.QPen(G.QColor("#435975"),1.5))
        _line(p,xx,y,xx+length*scale,y)
        for x in (xx,xx+length*scale):
            _line(p,x,y-4,x,y+4)
        p.drawText(C.QPointF(xx+length*scale+10,y+4),f"{value(length)} mm")
        p.drawText(C.QPointF(self.width()-94,y+4),"X →   Y ↑")

    def _profile(self,p,c):
        first, pilot = self.target["stages"]
        wide, small = first["start_diameter_mm"], pilot["start_diameter_mm"]
        total = first["depth_mm"]+pilot["depth_mm"]
        scale = self.scale*min((self.width()-174)/wide,(self.height()-166)/total)
        x = c.x()-18*self.scale
        top = c.y()-scale*total/2
        mid,base = top+first["depth_mm"]*scale,top+total*scale
        radius,r = wide*scale/2, small*scale/2
        transition = first["end_diameter_mm"]*scale/2
        self.areas = _axial_section(p, self.target, x, top, scale, self.selected)
        pos = x+radius+25
        p.setPen(G.QPen(G.QColor("#8698ad"),1))
        for yy,rr in ((top,radius),(mid,transition),(base,r)):
            _line(p,x+rr+3,yy,pos+7,yy)
        for yy,rr,offset in ((top,radius,-32),(base,r,32)):
            for xx in (x-rr,x+rr):
                _line(p,xx,yy+(4 if offset>0 else -4),xx,yy+offset*1.2)
        for yy,rr,offset,dia in ((top,radius,-32,wide),(base,r,32,small)):
            _dimension(p,x-rr,yy+offset,x+rr,yy+offset,"Ø "+value(dia))
        _dimension(p,pos,top,pos,mid,value(first["depth_mm"]))
        _dimension(p,pos,mid,pos,base,value(pilot["depth_mm"]))

"""Orbitable schematic of two reference frames. Symbols have no dimensional meaning."""
from math import cos, sin, hypot, pi, radians
from qcam_core.mill_machine import add, subtract, scaled
from .qt_compat import Qt, QtCore as C, QtGui as G, QtWidgets as W, Signal
from .studio import drafting_surface
from .instruments import projection_key

Point,Rect,Color = C.QPointF,C.QRectF,G.QColor
COLORS = {"head":"#2257b8","table":"#04796f"}
DIR = ("#b44728","#147560","#3065bf")
VIEWS = {"Iso":(-34.,26.), "XY":(0.,90.), "XZ":(0.,0.), "YZ":(-90.,0.)}


def _line(ink,width=1.,dash=False):
    pen = G.QPen(Color(ink),width)
    pen.setCapStyle(Qt.RoundCap)
    if dash:
        pen.setStyle(Qt.DashLine)
    return pen


def _dust(frame,x,y,z=0.):
    return add(frame.origin,add(add(scaled(frame.x,x),scaled(frame.y,y)),scaled(frame.z,z)))


class Diagram(W.QWidget):
    step = Signal(int)
    orientation_changed = Signal()

    def __init__(self):
        super().__init__()
        self.setAccessibleName("Reference attachment frames, schematic diagram")
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.OpenHandCursor)
        self.setMinimumSize(182,180)
        self.setSizePolicy(W.QSizePolicy.Expanding,W.QSizePolicy.Expanding)
        self.definition = None
        self.selected = None
        self.message = "Select a machine definition to inspect its frames."
        self.drag = None
        self.setToolTip("Drag to orbit. Scroll to zoom. Home fits. Left and right move the selected diagram axis.")
        self.camera("Iso")

    def camera(self, name):
        if name in VIEWS:
            self.yaw,self.pitch=VIEWS[name]
        self.zoom=1.
        self.orientation_changed.emit()
        self.update()

    def restore_camera(self, yaw, pitch, zoom):
        self.yaw, self.pitch, self.zoom = yaw, pitch, zoom
        self.orientation_changed.emit()
        self.update()

    def project(self, xyz):
        x,y,z=xyz
        return Point(self.c*x-self.s*y, -(self.s*x+self.c*y)*self.up-z*self.front)

    def screen(self, xyz):
        return self.origin+self.project(xyz)*self.scale

    def bind(self, definition, message):
        self.definition = definition
        self.selected = None
        self.message = message
        self.positions = {}
        self.frames = {}
        self.sweep = ()
        self.drag = None
        self.camera("Iso")

    def set_axis(self, name, values):
        self.selected = self.definition.joint(name)
        self.positions = dict(values)
        self.frames = {key:self.definition.transform(key,values) for key in COLORS}
        self.update()

    def _fit(self):
        a,b=radians(self.yaw),radians(self.pitch)
        self.c,self.s,self.up,self.front=cos(a),sin(a),sin(b),cos(b)
        d = self.definition
        separation = hypot(*subtract(d.head.origin,d.table.origin))
        span = max((j.high-j.low for j in d.axes if j.kind=="linear" and
                     None not in (j.low,j.high)),default=0.)
        self.radius = max(.001,separation,span)*.22
        lo,hi = self.selected.window
        link = self.selected.link
        sweep = []
        points = [d.head.origin,d.table.origin,self.frames["table"].origin,self.frames["head"].origin]
        if None not in (lo,hi):
            n = 2 if self.selected.kind=="linear" else 57
            if hi-lo>360. and self.selected.kind=="rotary":
                lo,hi = max(-180.,lo),min(180.,hi)
            for i in range(n):
                v = dict(self.positions)
                v[self.selected.name] = lo if i==0 else hi if i==n-1 else lo+(hi-lo)*i/(n-1)
                frame = d.transform(link,v)
                points.append(frame.origin)
                sweep.append(self._witness(frame))
        self.sweep = tuple(sweep)
        projected = [self.project(p) for p in points+sweep]
        x,y=[q.x() for q in projected],[q.y() for q in projected]
        r = self.radius
        width,height=max(x)-min(x)+r*2.65,max(y)-min(y)+r*2.8
        self.scale = self.zoom*min(max(60,self.width()-60)/width,max(60,self.height()-70)/height)
        self.origin = Rect(self.rect()).center()-Point(min(x)+max(x),min(y)+max(y))*(self.scale/2)

    def _witness(self, frame):
        # A radial marker makes a coaxial rotation visible when the attachment point stays fixed.
        if self.selected.kind=="rotary":
            return _dust(frame,self.radius*.87,self.radius*.28)
        return frame.origin

    def _segment(self,p,a,b,ink,width=1.,dash=False):
        p.setPen(_line(ink,width,dash))
        p.drawLine(self.screen(a),self.screen(b))

    def _plane(self,p,f):
        r=self.radius
        coords=[self.screen(_dust(f,x*r,y*r)) for x,y in
                ((-1.,-.67),(1.,-.67),(1.,.67),(-1.,.67))]
        p.setPen(_line(COLORS["table"],1.3))
        p.setBrush(Color("#242d9488"))
        p.drawPolygon(G.QPolygonF(coords))
        p.setBrush(Qt.NoBrush)
        for i in range(-4,5):
            x=i/5*r
            self._segment(p,_dust(f,x,-r*.67),_dust(f,x,r*.67),"#679d9e",.7)
        for i in range(-2,3):
            y=i*.22*r
            self._segment(p,_dust(f,-r,y),_dust(f,r,y),"#679d9e",.7)

    def _rings(self,p,f):
        r = self.radius
        for u,rad in ((0.,.2),(.26,.32),(.51,.32)):
            poly = G.QPolygonF([self.screen(_dust(f,r*rad*cos(i*pi/32),r*rad*sin(i*pi/32),r*u))
                               for i in range(65)])
            p.setPen(_line(COLORS["head"],1.25))
            p.setBrush(Color("#22384dcd"))
            p.drawPolygon(poly)
            p.setBrush(Qt.NoBrush)
        for i in range(4):
            x,y=cos(i*pi/2)*r,sin(i*pi/2)*r
            self._segment(p,_dust(f,x*.2,y*.2),_dust(f,x*.32,y*.32,.26*r),COLORS["head"])
            self._segment(p,_dust(f,x*.32,y*.32,.26*r),_dust(f,x*.32,y*.32,.51*r),COLORS["head"])

    def _frame(self,p,f):
        base=self.screen(f.origin)
        for ink,letter,v in zip(DIR,"XYZ",(f.x,f.y,f.z)):
            delta=self.project(v)
            if delta.manhattanLength()<.12:
                continue
            p.setPen(_line(ink,1.8))
            end=base+delta*max(23,min(52,self.scale*self.radius*.7))
            p.drawLine(base,end)
            center=end+delta*11
            p.drawText(Rect(center.x()-8,center.y()-9,16,18),Qt.AlignCenter,letter)
        p.setPen(_line(COLORS[f.name],2.))
        p.setBrush(Color("white"))
        p.drawEllipse(base,4.,4.)
        p.setBrush(Qt.NoBrush)
        left = f.name=="table"
        dx = -1 if left else 1
        spot = base+Point(dx*62,23 if left else -26)
        spot = Point(max(36,min(self.width()-36,spot.x())),max(40,min(self.height()-45,spot.y())))
        p.setPen(_line(COLORS[f.name],1.,True))
        p.drawLine(base,spot)
        tag=Rect(spot.x()-29,spot.y()-11,58,22)
        p.setPen(Qt.NoPen)
        p.setBrush(Color(COLORS[f.name]))
        p.drawRoundedRect(tag,4,4)
        p.setPen(Color("#ffffff"))
        p.drawText(tag,Qt.AlignCenter,f.name.title())
        p.setBrush(Qt.NoBrush)

    def paintEvent(self,event):
        p = G.QPainter(self)
        try:
            drafting_surface(p,self.rect())
            p.setRenderHint(G.QPainter.Antialiasing)
            font = self.font()
            font.setPixelSize(12)
            p.setFont(font)
            p.setPen(Color("#395675"))
            if not self.definition or not self.selected:
                p.drawText(Rect(self.rect()).adjusted(24,24,-24,-24),
                           Qt.AlignCenter|Qt.TextWordWrap,self.message)
                self.setAccessibleDescription(self.message)
                return
            self._fit()
            p.save()
            p.setClipRect(self.rect().adjusted(0,30,0,-30))
            for name,f in self.frames.items():
                original = getattr(self.definition,name)
                if hypot(*subtract(original.origin,f.origin))>1e-6:
                    self._segment(p,original.origin,f.origin,COLORS[name],1.2,True)
            head,table = self.frames["head"],self.frames["table"]
            self._segment(p,head.origin,table.origin,"#889aaf",1.,True)
            self._plane(p,table)
            self._rings(p,head)
            if self.sweep:
                line = G.QPolygonF([self.screen(q) for q in self.sweep])
                p.setPen(_line("#b96114",1.6,True))
                p.drawPolyline(line)
                for end in (line[0],line[-1]):
                    p.drawEllipse(end,3.,3.)
                now = self.screen(self._witness(self.frames[self.selected.link]))
                p.setPen(_line("#b96114",2.))
                p.setBrush(Qt.NoBrush)
                p.drawEllipse(now,8.,8.)
            self._frame(p,table)
            self._frame(p,head)
            p.restore()
            rotary = self.selected.kind=="rotary"
            first = (self.selected.name + ("    /    Illustrative rotation marker" if rotary
                                          else "    /    Attachment displacement"))
            second = "Diagram only    ·    No geometry or clearance check"
            p.setPen(Color("#375171"))
            for text,y in ((first,20),(second,self.height()-13)):
                p.drawText(Point(13,y),p.fontMetrics().elidedText(text,Qt.ElideRight,self.width()-25))
            self.setAccessibleDescription(f"{first}. {self.selected.link}. {second}.")
            if self.hasFocus():
                p.setPen(_line("#295fd1",1.5))
                p.drawRect(self.rect().adjusted(1,1,-1,-1))
        finally:
            p.end()

    def mousePressEvent(self,event):
        if event.button()==Qt.LeftButton:
            self.setFocus()
            self.drag = event.position(),self.yaw,self.pitch
            self.setCursor(Qt.ClosedHandCursor)

    def mouseMoveEvent(self,event):
        if self.drag:
            start,yaw,pitch = self.drag
            delta = event.position()-start
            self.yaw = (yaw+delta.x()*.45)%360
            self.pitch = max(-90.,min(90.,pitch+delta.y()*.45))
            self.orientation_changed.emit()
            self.update()

    def mouseReleaseEvent(self,event):
        self.drag = None
        self.setCursor(Qt.OpenHandCursor)

    def wheelEvent(self,event):
        self.zoom = max(.3,min(8.,self.zoom*1.2**max(-3,min(3,event.angleDelta().y()/120))))
        self.update()

    def keyPressEvent(self,event):
        if event.modifiers() not in (Qt.NoModifier, Qt.KeypadModifier):
            return super().keyPressEvent(event)
        key = event.key()
        if key in (Qt.Key_Left,Qt.Key_Right):
            self.step.emit(1 if key==Qt.Key_Right else -1)
        elif key==Qt.Key_Home:
            self.camera("Fit")
        elif name := projection_key(event):
            self.camera(name)
        else:
            super().keyPressEvent(event)

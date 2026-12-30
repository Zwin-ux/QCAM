"""Small, shared viewport instruments drawn in logical pixels."""
from .design import PROJECTIONS
from .qt_compat import Qt, QtCore as C, QtGui as G, QtWidgets as W, Signal

Point, Rect, Color = C.QPointF, C.QRectF, G.QColor


def projection_key(event, extra=()):
    """Map ordinary and keypad digits alike, leaving shell shortcuts untouched."""
    if event.modifiers() not in (Qt.NoModifier, Qt.KeypadModifier):
        return None
    index = event.key() - Qt.Key_1
    names = PROJECTIONS + extra
    return names[index] if 0 <= index < len(names) else None


def stage(painter, rect, *, dark=False, grid=True):
    """Screen-space construction paper. Scales and dimensions use the actual projection."""
    painter.save()
    try:
        painter.setClipRect(rect)
        palette = (("#555f6b","#3a424e","#242932") if dark else
                   ("#fffefd","#eeeff1","#e1e3e7"))
        g = G.QRadialGradient(rect.width()*.48,rect.height()*.42,max(rect.width(),rect.height())*.76)
        for pos,ink in zip((0.,.61,1.),palette):
            g.setColorAt(pos,Color(ink))
        painter.fillRect(rect,g)
        if not grid:
            return
        # Recording a short transparent tile keeps the paper independent of
        # zoom. Its lines are never used for snapping or measurement.
        name = "qcam-iso-paper-" + ("dark" if dark else "light")
        tile = G.QPixmapCache.find(name)
        if tile is None:
            tile = G.QPixmap(384,192)
            tile.fill(Qt.transparent)
            tile.setDevicePixelRatio(3)
            p = G.QPainter(tile)
            try:
                p.setRenderHint(G.QPainter.Antialiasing)
                ink = Color(218,232,251,32) if dark else Color(45,56,79,27)
                p.setPen(G.QPen(ink,.82))
                for x in (-128.,0.,128.):
                    p.drawLine(Point(x,0),Point(x+128.,64))
                    p.drawLine(Point(x,64),Point(x+128.,0))
            finally:
                p.end()
            G.QPixmapCache.insert(name,tile)
        painter.drawTiledPixmap(rect,tile)
    finally:
        painter.restore()


def shadow(p,center,w,h,opacity=68):
    """A soft display shadow anchored to a projected footprint."""
    if w<=0 or h<=0:
        return
    p.save()
    p.translate(center)
    p.scale(w*.5,h*.5)
    gradient = G.QRadialGradient(0,0,1.)
    gradient.setColorAt(0,Color(9,15,22,opacity))
    gradient.setColorAt(.53,Color(9,15,22,opacity//2))
    gradient.setColorAt(1,Color(9,15,22,0))
    p.setPen(Qt.NoPen)
    p.setBrush(gradient)
    p.drawEllipse(Rect(-1,-1,2,2))
    p.restore()


def footprint(p,points,distance=6,*,dark=False):
    """Soft contact shadow hugging an actual projected support polygon."""
    if len(points)<3:
        return
    path=G.QPainterPath()
    path.addPolygon(G.QPolygonF(points))
    path.closeSubpath()
    p.save()
    try:
        p.setRenderHint(G.QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        for blur in range(10,0,-1):
            offset=distance*blur*.17
            shifted=path.translated(offset*.6,offset)
            c=Color(7,11,16,(11 if dark else 5)+(4 if blur<=4 else 0))
            stroke=G.QPainterPathStroker()
            stroke.setWidth(2.5*offset)
            stroke.setJoinStyle(Qt.RoundJoin)
            p.fillPath(shifted.united(stroke.createStroke(shifted)),c)
    finally:
        p.restore()


class ViewCube(W.QWidget):
    """Faces follow the displayed basis. Every pointer action has a keyboard equivalent."""
    chosen = Signal(str)

    def __init__(self,parent,callback,*,dark=False,signed=True,label_direction=False):
        super().__init__(parent)
        self.dark = dark
        self.signed = signed
        # Stock can indicate its viewing side without providing opposing
        # presets. Its Plan orientation follows the verified opening axis.
        self.label_direction = label_direction
        self.basis = None
        self.faces = {}
        self.hover = None
        self.chosen.connect(callback)
        self.setMouseTracking(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(82,82)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName("Orientation cube")
        self.setAccessibleDescription("1 isometric, 2 XY, 3 XZ, 4 YZ. Space returns to isometric.")
        self.setToolTip("Choose a face to look along that axis. Click again for Iso.  1–4")

    def orient(self,right,down):
        fresh = tuple(right),tuple(down)
        if fresh==self.basis:
            return
        self.basis = fresh
        u,v = fresh
        self.front = (v[1]*u[2]-v[2]*u[1], v[2]*u[0]-v[0]*u[2], v[0]*u[1]-v[1]*u[0])
        self.faces.clear()
        center = Point(41,41)
        axes = [Point(x*20.,y*20.) for x,y in zip(u,v)]
        for i,depth in enumerate(self.front):
            if abs(depth)<.0001:
                continue
            middle = center + axes[i]*(1. if depth>0 else -1.)
            a,b = axes[(i+1)%3],axes[(i+2)%3]
            self.faces[i]=G.QPolygonF((middle+a+b,middle-a+b,middle-a-b,middle+a-b))
        self.hover = None
        if self.label_direction:
            names = ", ".join(self.face_label(i) for i in self.faces if abs(self.front[i]) > .30)
            message = f"Viewing from {names}. 1 isometric, 2 XY, 3 XZ, 4 YZ. Space returns to isometric."
            if message != self.accessibleDescription():
                self.setAccessibleDescription(message)
        self.update()

    def face_label(self,i):
        negative = (self.signed or self.label_direction) and self.front[i] < 0
        return ("−" if negative else "") + "XYZ"[i]

    def paintEvent(self,ev):
        p = G.QPainter(self)
        try:
            p.setRenderHint(G.QPainter.Antialiasing)
            font = self.font()
            font.setPixelSize(12)
            font.setWeight(G.QFont.DemiBold)
            p.setFont(font)
            palette = ("#373c46","#494f5a","#666f7b") if self.dark else ("#e1e7ec","#eef2f4","#ffffff")
            edge = "#eff1f4" if self.dark else "#7c8793"
            for i,shape in self.faces.items():
                active = i==self.hover
                p.setPen(G.QPen(Color(edge),1.1,Qt.SolidLine,Qt.RoundCap,Qt.RoundJoin))
                p.setBrush(Color(("#ae4a00" if self.dark else "#cae6ff") if active else palette[i]))
                p.drawPolygon(shape)
                if abs(self.front[i])>.30:
                    p.setPen(Color("#fffefe" if self.dark else "#273341"))
                    p.drawText(shape.boundingRect(),Qt.AlignCenter,self.face_label(i))
            if self.hasFocus():
                p.setPen(G.QPen(Color("#ff9a36" if self.dark else "#1864dc"),1.5))
                p.setBrush(Qt.NoBrush)
                p.drawRoundedRect(Rect(self.rect()).adjusted(2,2,-2,-2),7,7)
        finally:
            p.end()

    def face(self,pos):
        return next((i for i,shape in self.faces.items() if shape.containsPoint(pos,Qt.OddEvenFill)),None)

    def mouseMoveEvent(self,event):
        self.hover = self.face(event.position())
        self.update()

    def leaveEvent(self,event):
        self.hover = None
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self,event):
        if event.button()!=Qt.LeftButton:
            return super().mousePressEvent(event)
        face = self.face(event.position())
        if face is not None:
            key=("YZ","XZ","XY")[face]
            if self.signed and self.front[face]*(1,-1,1)[face]<0:
                key=("Left","Back","Bottom")[face]
            self.chosen.emit(key if len(self.faces)>1 else "Iso")
        event.accept()

    def keyPressEvent(self,event):
        if event.key() in (Qt.Key_Home,Qt.Key_Return,Qt.Key_Space):
            self.chosen.emit("Iso")
        elif name := projection_key(event):
            self.chosen.emit(name)
        elif self.signed and Qt.Key_2<=event.key()<=Qt.Key_4 and event.modifiers()==Qt.ShiftModifier:
            self.chosen.emit(("Bottom","Back","Left")[event.key()-Qt.Key_2])
        else:
            return super().keyPressEvent(event)
        event.accept()


def axis_triad(p,base,right,down,*,dark=False,length=24):
    p.save()
    p.setRenderHint(G.QPainter.Antialiasing)
    colors=("#ff9554","#5ee0a2","#76b4ff") if dark else ("#bc341f","#008062","#1c55cd")
    font=p.font()
    font.setPixelSize(11)
    font.setWeight(G.QFont.DemiBold)
    p.setFont(font)
    for i,ink in enumerate(colors):
        d = Point(right[i],down[i])
        n = (d.x()**2+d.y()**2)**.5
        if n<.15:
            continue
        tip = base + d*length
        u=d*(1./n)
        v=Point(-u.y(),u.x())
        p.setPen(G.QPen(Color(ink),1.6))
        p.drawLine(base,tip)
        p.setBrush(Color(ink))
        p.drawPolygon(G.QPolygonF((tip+u*3.,tip-u*2.+v*1.6,tip-u*2.-v*1.6)))
        p.drawText(Rect(tip+u*13.-Point(8,8),C.QSizeF(16,16)),Qt.AlignCenter,"XYZ"[i])
    p.restore()


def _callout_position(anchor,rect,w,side,obstacles,rim):
    """Prefer a clear label, then an unobstructed line from the visible rim."""
    clear=rect.adjusted(7,8,-7,-8)
    best=None
    for direction in (side,-side):
        start=(max(rim,key=lambda pt:direction*pt.x()) if rim else anchor)
        for gap in (81,44,128):
            x=start.x()+direction*gap-(w if direction<0 else 0)
            x=max(clear.left(),min(clear.right()-w,x))
            edge=x+(w if direction<0 else 0)
            reach=(edge-start.x())*direction
            if reach<23:
                continue
            for dy in (-58,56,-103,103,-155,155,0):
                y=max(clear.top()+15,min(clear.bottom()-15,start.y()+dy))
                label=Rect(x,y-15,w,30)
                end=Point(edge,y)
                bend=end-Point(direction*min(30.,reach*.45),0)
                cost=abs(dy+58)*.025+abs(reach-81)*.035+int(direction!=side)*2.
                line=G.QPainterPath(start)
                line.lineTo(bend)
                line.lineTo(end)
                for obj in obstacles:
                    item=obj.adjusted(-4,-4,4,4)
                    if item.intersects(label):
                        overlap=item.intersected(label)
                        cost+=1000+overlap.width()*overlap.height()
                    elif not item.contains(start) and line.intersects(item):
                        cost+=40
                if not best or cost<best[0]:
                    best=cost,label,G.QPolygonF((start,bend,end))
                    if cost==0:
                        return best[1:]
    return best[1:] if best else None


def leader(p,anchor,text,rect,*,dark=False,ink="#173fd7",side=None,obstacles=(),rim=()):
    """Place the label clear of the selected pixel, even on a compact canvas."""
    if not rect.contains(anchor):
        return
    p.save()
    try:
        p.setRenderHint(G.QPainter.Antialiasing)
        font=p.font()
        font.setPixelSize(14)
        font.setWeight(G.QFont.DemiBold)
        p.setFont(font)
        w=p.fontMetrics().horizontalAdvance(text)+22
        if rect.width()<w+84:
            return
        if side is None:
            side = 1 if anchor.x()<=rect.center().x() else -1
        choice=_callout_position(anchor,rect,w,side,obstacles,rim)
        if not choice:
            return
        plate,line=choice
        anchor=line[0]
        solid=Color("#fafbfc" if dark else ink)
        base=Color(23,29,35,233) if dark else Color(255,255,255,244)
        for color,width in ((base,4.2),(solid,1.7)):
            p.setPen(G.QPen(color,width,Qt.SolidLine,Qt.RoundCap,Qt.RoundJoin))
            p.drawPolyline(line)
        p.setBrush(base)
        p.drawRoundedRect(plate,5,5)
        p.setBrush(Color("#ff8124" if dark else ink))
        p.setPen(G.QPen(Color("#ffffff"),1.6))
        p.drawEllipse(anchor,4.1,4.1)
        p.setPen(solid)
        p.drawText(plate,Qt.AlignCenter,text)
        return plate
    finally:
        p.restore()

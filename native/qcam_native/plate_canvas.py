"""Projection of a verified through plate. Dimensions and drag distances use STEP axes."""
from dataclasses import replace
import math

from .design import PLATE
from .qt_compat import Qt, QtCore as C, QtGui as G, Signal
from .stock_view import StockView, Point, Ink, _path, _unit
from .instruments import leader


def _direction(vec):
    return vec / max(math.hypot(vec.x(), vec.y()), 1e-12)


def _distance(pos, a, b):
    d = b-a
    t = max(0., min(1., Point.dotProduct(d, pos-a)/max(Point.dotProduct(d,d), 1e-8)))
    return (pos-a-t*d).manhattanLength()


def _tip(painter, point, unit, ink, size=9):
    perp = Point(-unit.y(),unit.x())*.36*size
    painter.fillPath(_path([point,point-unit*size+perp,point-unit*size-perp]), Ink(ink))


def _number(mm):
    return f"{mm:.6f}".rstrip("0").rstrip(".")


class PlateCanvas(StockView):
    sidePicked = Signal(str)
    offsetDragged = Signal(float)

    def __init__(self):
        super().__init__()
        self.add_cameras()
        self.setAccessibleName("Editable plate")
        self.setToolTip("Pick an outer edge, bore or slot · Drag a side arrow · Drag elsewhere to orbit")
        self._pull = None
        self._handle = None
        self._edges = {}
        self._orientation = None
        self._sides = ()
        self.target = None
        self.amount = 0.
        self.allowed = True

    def show_state(self, state):
        view = self.camera_pose()
        if not self.bind(state.study, state.stock, state.body):
            raise ValueError("Cannot show this plate.")
        if self._orientation is None:
            # Do not flip a near-square plate or exchange axes after a rebuild.
            self._orientation = self._normal, self._u, self._v
        else:
            self.restore_camera(view)
        self._normal, self._u, self._v = self._orientation
        self._width, self._height, self._depth = (
            abs(sum(d*n for d,n in zip(state.body.mesh["size"], v)))
            for v in (self._u, self._v, self._normal))
        self._allowance = 0.
        self._sides = state.surfaces
        self._pull = self._handle = None
        self._edges.clear()
        self.setAccessibleDescription("Select a side, bore or slot in the model list. Arrow keys orbit. Home fits.")
        self.update()

    def propose(self, target, amount, allowed):
        self.target, self.amount, self.allowed = target, amount, allowed
        self.update()

    def _camera(self):
        super()._camera()
        # Reserve space for arrows and dimension witnesses at Fit.
        margin = min(.86, (self.width()-134)/max(1.,self.width()-78),
                     (self.height()-152)/max(1.,self.height()-82))
        factor = max(.35,margin)
        self._scale *= factor
        self._columns = tuple(c*factor for c in self._columns)

    def _draw(self, p):
        self._camera()
        self._plate(p)
        drop = -self._vector(self._normal)*self._depth
        self._hits = []
        self._edges = {}
        self._handle = None
        selected = None
        for i, choice in enumerate(self.study.choices):
            rim, center, u, v = self._opening(choice.hole)
            self._hits.append(rim)
            if rim.boundingRect().intersects(C.QRectF(self.rect())):
                self._cavity(p, rim, drop, True)
            if self.target == i:
                selected = (rim, center, u, v, choice)
        for side in self._sides:
            other = 3 - side.axis - max(range(3),key=lambda j:abs(self._normal[j]))
            midpoint = self._project([(side.bounds[k]+side.bounds[k+3])/2 for k in range(3)]) - drop/2
            half = self._vector(_unit(other)) * ((side.bounds[other+3]-side.bounds[other])/2)
            self._edges[side.name] = midpoint-half, midpoint+half
        if isinstance(self.target, str) and self.target in self._edges:
            side = next(s for s in self._sides if s.name == self.target)
            self._side(p, side, drop)
        elif selected is not None:
            self._selected_opening(p,*selected)

    def _side(self, p, side, drop):
        a,b = self._edges[side.name]
        basis = self._vector(side.normal)
        unit = _direction(basis)
        # Keep an excessively large request legible without suggesting it fits the view.
        length = math.hypot(basis.x(), basis.y())
        proposed = basis*self.amount
        offset = proposed if abs(self.amount)*length < 4*(self.width()+self.height()) else Point()
        near, far = a+offset, b+offset
        color = "#103cf2" if self.allowed else "#b53d24"
        active = "#205cdb" if self.allowed else "#b53d24"
        p.setPen(G.QPen(Ink(color), 1.5))
        p.setBrush(Ink(21,187,168,87) if self.allowed else Ink(182,59,28,62))
        p.drawPath(_path([near,far,far+drop,near+drop]))
        p.drawPath(_path([a,b,far,near]))
        p.setPen(G.QPen(Ink(color),2))
        p.drawLine(near,far)
        if self.amount:
            p.setPen(G.QPen(Ink("#526983"),1,Qt.DashLine))
            p.drawLine(a,b)
        p.setPen(Qt.NoPen)
        p.setBrush(Ink(color))
        for pt in (near,far):
            p.drawEllipse(pt,3,3)
        origin = (near+far+drop)*.5
        tip = origin+unit*53
        self._handle = (origin,tip,basis)
        p.setPen(G.QPen(Ink(active), 2.5, Qt.SolidLine, Qt.RoundCap))
        p.setBrush(Qt.white)
        p.drawLine(origin,tip-unit*5)
        p.drawEllipse(origin,5,5)
        _tip(p,tip,unit,active,13)
        # Pick the upper edge for the leader and offset the text away from the solid.
        midpoint = (a+b)*.5
        start = min((a,b), key=lambda pt: (pt.y(),pt.x()))
        base = start-basis*side.span
        end = start+offset
        outward = _direction(start-midpoint)
        perp = Point(-unit.y(),unit.x())
        if Point.dotProduct(perp,outward)<0:
            perp = -perp
        first,second = base+perp*28, end+perp*28
        p.setPen(G.QPen(Ink("#48596c"),.95))
        p.drawLine(base+perp*5, first+perp*6)
        p.drawLine(end+perp*5, second+perp*6)
        p.setPen(G.QPen(Ink("#132c4a"),1.15))
        p.drawLine(first,second)
        _tip(p,first,-unit,"#132c4a")
        _tip(p,second,unit,"#132c4a")
        self._callout(p, (first+second)*.5, _number(side.span+self.amount)+" mm", color)

    def _selected_opening(self, p, rim, center, u, v, choice):
        h = choice.hole
        color = (PLATE.primary if choice.slot else "#007e79") if self.allowed else "#b53d24"
        p.setPen(G.QPen(Ink(color),2.2))
        p.setBrush(Ink(16,60,242,40) if self.allowed else Ink(190,55,30,44))
        p.drawPath(rim)
        if choice.slot:
            length = h.span+h.diameter
            text = "L "+_number(length)
            if self.allowed and self.amount > length+1e-5:
                proposed, *_ = self._opening(replace(h, span=self.amount-h.diameter))
                p.setBrush(Qt.NoBrush)
                p.setPen(G.QPen(Ink(color),1.6,Qt.DashLine))
                p.drawPath(proposed)
                text += " → "+_number(self.amount)
        else:
            text = "Ø"+_number(h.diameter)
            if abs(h.diameter-self.amount)>1e-5:
                text += " → "+_number(self.amount)
        if not choice.slot and 0 < self.amount < 4*(self._width+self._height):
            from .cut_view import _rim
            p.setBrush(Qt.NoBrush)
            p.setPen(G.QPen(Ink(color),1.6,Qt.DashLine))
            p.drawPath(_rim(center,u,v,self.amount/2))
        shift = -1 if center.x()>self.width()*.6 else 1
        area=C.QRectF(self.rect()).adjusted(6,43,-6,-49)
        points=[rim.pointAtPercent(i/64) for i in range(64)]
        edge=max((pt for pt in points if area.contains(pt)),key=lambda pt:shift*pt.x(),default=None)
        if edge is not None:
            leader(p,edge,text+" mm",area,side=shift,ink=color,obstacles=self.avoid_labels(),
                   rim=[pt for pt in points if area.contains(pt)])

    def _callout(self,p,center,text,color):
        p.save()
        font = p.font()
        font.setPixelSize(14)
        font.setWeight(G.QFont.DemiBold)
        p.setFont(font)
        w = p.fontMetrics().horizontalAdvance(text)+20
        box = C.QRectF(center.x()-w/2,center.y()-14,w,28)
        if C.QRectF(self.rect()).intersects(box):
            box.moveLeft(max(6., min(self.width()-w-6., box.x())))
            box.moveTop(max(45., min(self.height()-34., box.y())))
            p.setPen(G.QPen(Ink(color),1))
            p.setBrush(Ink("#ffffff"))
            p.drawRoundedRect(box,5,5)
            p.setPen(Ink("#102b48"))
            p.drawText(box,Qt.AlignCenter,text)
        p.restore()

    def mousePressEvent(self,event):
        if event.button()==Qt.LeftButton and not event.modifiers() and self._handle:
            a,b,basis=self._handle
            if _distance(event.position(), a,b)<13:
                self._pull = event.position(), self.amount, basis
                self.setCursor(Qt.ClosedHandCursor)
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self,event):
        if self._pull:
            pos, value, basis = self._pull
            amount = value + Point.dotProduct(event.position()-pos,basis)/max(1e-8,Point.dotProduct(basis,basis))
            step = .01 if event.modifiers() & Qt.ShiftModifier else .1
            self.offsetDragged.emit(round(round(amount/step)*step,4))
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self,event):
        if self._pull:
            self._pull = None
            self.setCursor(Qt.OpenHandCursor)
            event.accept()
            return
        if self._press is not None and not self._dragging and not self._panning:
            rims = sum(path.contains(event.position()) for path in self._hits)
            if rims > 1:
                self._press = None
                self.setCursor(Qt.OpenHandCursor)
                event.accept()
                return
            hit = min(((_distance(event.position(),a,b),key) for key,(a,b) in self._edges.items()),
                      default=(20,None))
            if hit[0] < 8 and not rims:
                self._press = None
                self.setCursor(Qt.OpenHandCursor)
                self.sidePicked.emit(hit[1])
                event.accept()
                return
        super().mouseReleaseEvent(event)

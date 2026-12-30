"""A local axial section of a verified round opening, in model millimetres."""
from .qt_compat import Qt, QtCore as C, QtGui as G, QtWidgets as W

Point, Rect, Color = C.QPointF, C.QRectF, G.QColor


def mm(value):
    return f"{value:.6g}\u00a0mm"


class BoreSection(W.QWidget):
    """Dimensioned at a common scale. Hatched walls break before the outer contour."""
    hole = None

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(176)
        self.setMaximumHeight(352)
        self.setAccessibleName("Through hole dimensions and axial section")
        self.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Expanding)
        self.hide()

    def bind(self, hole):
        self.hole = hole
        self.setVisible(hole is not None)
        if hole:
            self.rows = (("Diameter", mm(hole.diameter)), ("Depth", mm(hole.depth)),
                         ("Center", "   ".join(f"{n:.5g}" for n in hole.center) + " mm"))
            self.setAccessibleDescription(
                f"Through hole. Diameter {mm(hole.diameter)}. Depth {mm(hole.depth)}. "
                f"Entry center X, Y, Z {self.rows[-1][1]}. Axial section with local walls only.")
            self.setToolTip(self.accessibleDescription())
        else:
            self.setAccessibleDescription("")
            self.setToolTip("")
        self.update()

    def paintEvent(self, event):
        h = self.hole
        if not h:
            return
        p = G.QPainter(self)
        try:
            p.setRenderHint(G.QPainter.Antialiasing)
            ink, blue = Color("#19202c"), Color("#103cf2")
            w, total = self.width(), self.height()
            font = self.font()
            row = min(40, max(24, (total-102)//3))
            for i, (name, value) in enumerate(self.rows):
                rect = Rect(0, i*row, w, row)
                font.setPixelSize(14 if row>29 else 13)
                font.setWeight(G.QFont.Normal)
                p.setFont(font)
                p.setPen(Color("#4d5662"))
                label = "Entry XYZ" if i==2 else name
                p.drawText(rect, Qt.AlignLeft|Qt.AlignVCenter, label)
                room = w-p.fontMetrics().horizontalAdvance(label)-8
                font.setWeight(G.QFont.DemiBold)
                p.setFont(font)
                while font.pixelSize()>11 and p.fontMetrics().horizontalAdvance(value)>room:
                    font.setPixelSize(font.pixelSize()-1)
                    p.setFont(font)
                p.setPen(ink)
                p.drawText(rect, Qt.AlignRight|Qt.AlignVCenter, p.fontMetrics().elidedText(
                    value, Qt.ElideMiddle, max(0,room)))
                p.setPen(G.QPen(Color("#d9dbdf"),1))
                p.drawLine(rect.bottomLeft(),rect.bottomRight())

            font.setPixelSize(12)
            font.setWeight(G.QFont.Medium)
            p.setFont(font)
            y0 = row*3
            padding = p.fontMetrics().horizontalAdvance(mm(h.depth))+16
            usable = w-padding-12
            scale = min(usable*.52/h.diameter, (total-y0-68)/h.depth)
            if scale<=0:
                return
            center = padding+usable*.5
            radius = h.diameter*scale*.5
            half = h.depth*scale*.5
            mid = (y0+total-24)*.5
            left, right = center-radius, center+radius
            top, bottom = mid-half, mid+half
            # A dimension remains available in the numeric readout even when
            # its projected gap is too small for two distinct witness lines.
            if min(radius,half)<1 or usable<90:
                p.setPen(ink)
                p.drawText(Rect(0,y0,w,total-y0),Qt.AlignCenter,"Section too fine to display")
                return
            p.setPen(G.QPen(Color("#808b9b"),1,Qt.DashDotLine))
            p.drawLine(Point(center,top-15),Point(center,bottom+19))
            for side,edge in ((-1,left),(1,right)):
                outer = edge+side*min(53,usable*.5-radius)
                wall = Rect(Point(outer,top),Point(edge,bottom)).normalized()
                p.fillRect(wall,Color("#f1f2f4"))
                p.save()
                p.setClipRect(wall)
                p.setPen(G.QPen(Color("#929aa8"),.8))
                for x in range(int(wall.left()-2*half-1),int(wall.right())+1,7):
                    p.drawLine(Point(x,bottom),Point(x+2*half,top))
                p.restore()
                p.setPen(G.QPen(ink,1.3))
                p.drawLine(Point(outer,top),Point(edge,top))
                p.drawLine(Point(outer,bottom),Point(edge,bottom))
                p.setPen(G.QPen(blue,1.8))
                p.drawLine(Point(edge,top),Point(edge,bottom))
                p.setPen(G.QPen(ink,1,Qt.DashLine))
                p.drawLine(Point(outer,top),Point(outer,bottom))

            x = padding-6
            y = bottom+20
            p.setBrush(ink)
            p.setPen(G.QPen(ink,1))
            for v,sign in ((top,-1),(bottom,1)):
                p.drawLine(Point(x-6,v),Point(left-3,v))
                p.drawLine(Point(x,v),Point(x,v+sign*16))
                p.drawPolygon(G.QPolygonF((Point(x,v),Point(x-2,v+sign*6),Point(x+2,v+sign*6))))
            p.drawText(Rect(0,mid-10,x-6,20),Qt.AlignVCenter|Qt.AlignRight,mm(h.depth))
            for a,sign in ((left,1),(right,-1)):
                p.drawLine(Point(a,bottom+4),Point(a,y+6))
                direction = sign if radius>=10 else -sign
                p.drawLine(Point(a,y),Point(a+direction*13,y))
                p.drawPolygon(G.QPolygonF((Point(a,y),Point(a+direction*6,y-2),Point(a+direction*6,y+2))))
            p.drawLine(Point(left,y),Point(right,y))
            p.drawText(Rect(padding,y+5,usable,18),Qt.AlignCenter,"Ø"+mm(h.diameter))
        finally:
            p.end()

"""The ring and the relieved corner share one geometry at every native scale."""
from math import cos,pi,sin
from .design import LAYOUTS
from .qt_compat import QtCore as C,QtGui as G,Qt


def symbol(size,*,tile=False,finish="paper"):
    image = G.QImage(size,size,G.QImage.Format_ARGB32_Premultiplied)
    image.fill(Qt.transparent)
    p = G.QPainter(image)
    try:
        p.setRenderHint(G.QPainter.Antialiasing)
        p.scale(size/100,size/100)
        p.setPen(Qt.NoPen)
        if tile:
            brush=G.QLinearGradient(15,0,85,100)
            brush.setColorAt(0,G.QColor("#293341"))
            brush.setColorAt(1,G.QColor("#10131a"))
            p.setBrush(brush)
            p.drawRoundedRect(C.QRectF(4,4,92,92),21,21)
            finish="graphite"
        p.translate(49,49)
        if tile:
            p.scale(.76,.76)
        tones = {layout.finish: layout.logo for layout in LAYOUTS}
        low,high,tip = (G.QColor(s) for s in tones[finish])
        def edge(k,r):
            angle = (k+.5)*pi/4
            return C.QPointF(cos(angle)*r,sin(angle)*r)
        ring = G.QPainterPath()
        for r in (49,28):
            ring.addPolygon(G.QPolygonF([edge(k,r) for k in range(8)]))
            ring.closeSubpath()
        p.fillPath(ring,low)
        for k,level in enumerate((.23,.04,.48,.77,.23,.54,1.,.65)):
            ink = G.QColor(*(round(a+(b-a)*level) for a,b in zip(low.getRgb()[:3],high.getRgb()[:3])))
            p.setBrush(ink)
            p.drawPolygon(G.QPolygonF([edge(k,49),edge(k+1,49),edge(k+1,28),edge(k,28)]))
        p.setCompositionMode(G.QPainter.CompositionMode_Clear if not tile else G.QPainter.CompositionMode_SourceOver)
        p.setBrush(G.QColor("#151922"))
        p.drawPolygon(G.QPolygonF([C.QPointF(x,y) for x,y in ((2,16),(17,2),(51,37),(36,51))]))
        p.setCompositionMode(G.QPainter.CompositionMode_SourceOver)
        p.setBrush(tip)
        p.drawPolygon(G.QPolygonF([C.QPointF(x,y) for x,y in ((6,17),(17,6),(47,36),(36,47))]))
    finally:
        p.end()
    return image

"""Independent, read-only XY document. All transforms use source coordinates."""
from collections import Counter
from math import floor, hypot, log10
from html import escape
from qcam_core.dxf_reference import DxfDocument
from .studio import drafting_surface, decorate
from .setup_widgets import action, box, rule
from .qt_compat import Qt, QtCore as C, QtGui as G, QtWidgets as W

P, Color = C.QPointF, G.QColor


def _label(text="", style="muted"):
    label = W.QLabel(text)
    label.setObjectName(style)
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(True)
    label.setMinimumWidth(0)
    label.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Preferred)
    return label


def _point(event):
    return event.position() if hasattr(event, "position") else event.posF() if hasattr(event, "posF") else event.localPos()


def _bounds(entity):
    corners = entity.points()
    x,y = zip(*corners)
    return min(x),min(y),max(x),max(y)


def _append(path,entity):
    x,y,*rest = entity.coords
    if entity.kind == "CIRCLE":
        path.addEllipse(P(x,y),rest[0],rest[0])
    elif entity.kind == "ARC":
        r,start,sweep = rest
        rect = C.QRectF(x-r, y-r, 2*r, 2*r)
        # Qt defines positive arcs toward negative Y. The world transform flips Y once.
        path.arcMoveTo(rect,-start)
        path.arcTo(rect,-start,-sweep)
    else:
        path.moveTo(x,y)
        for point in entity.points()[1:]:
            path.lineTo(*point)


class _Canvas(W.QWidget):
    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self.setMinimumSize(145, 100)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName("Independent DXF geometry")
        self.setToolTip("Drag to pan · Wheel or +/− to zoom · Home to fit · [ or ] to select · Esc to clear")
        self._drag = None
        self.spacing_box = None
        self._visible = []
        self._path = G.QPainterPath()
        self._bounds = (0,0,1,1)
        self.fit()

    def rebuild(self):
        doc = self.owner.document
        self._visible = [i for i, e in enumerate(doc.entities)
                         if e.layer not in self.owner.hidden] if doc else []
        if self._visible:
            bounds = [_bounds(doc.entities[i]) for i in self._visible]
            self._bounds = tuple((min if j < 2 else max)(b[j] for b in bounds) for j in range(4))
        self._path = G.QPainterPath()
        for i in self._visible:
            _append(self._path,doc.entities[i])
        self.fit()

    def fit(self):
        self.zoom = 1.0
        self.offset = P()
        self._drag = None
        self.update()

    def transform(self):
        x,y,u,v = self._bounds
        scale = self.zoom*min((self.width()-64)/max(u-x, 1e-12),
                              (self.height()-72)/max(v-y, 1e-12))
        return G.QTransform(scale, 0, 0, -scale, self.width()/2+self.offset.x()-(x+u)*scale/2,
                            self.height()/2+self.offset.y()+(y+v)*scale/2)

    def magnify(self, steps, point=None):
        old = self.zoom
        self.zoom = min(64, max(.2, old*1.2**max(-10,min(10,steps))))
        delta = (point-P(self.width()/2,self.height()/2)) if point is not None else P()
        self.offset = delta + (self.offset-delta)*(self.zoom/old)
        self.update()

    def wheelEvent(self, event):
        self.magnify(event.angleDelta().y()/120, _point(event))
        event.accept()

    def keyPressEvent(self, event):
        key = event.key()
        if key == Qt.Key_Home:
            self.fit()
        elif key in (Qt.Key_Equal, Qt.Key_Plus, Qt.Key_Minus):
            self.magnify(-1 if key == Qt.Key_Minus else 1)
        elif key in (Qt.Key_Left, Qt.Key_Right, Qt.Key_Up, Qt.Key_Down):
            self.offset += {Qt.Key_Left:P(-22,0), Qt.Key_Right:P(22,0),
                            Qt.Key_Up:P(0,-22), Qt.Key_Down:P(0,22)}[key]
            self.update()
        elif key in (Qt.Key_BracketLeft, Qt.Key_BracketRight):
            ids = self._visible
            if ids:
                step = 1 if key == Qt.Key_BracketRight else -1
                pos = ids.index(self.owner.selected) if self.owner.selected in ids else (-1 if step == 1 else 0)
                self.owner.select(ids[(pos+step)%len(ids)])
        elif key == Qt.Key_Escape:
            self.owner.select(None)
        else:
            super().keyPressEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._drag = (_point(event), self.offset)
            event.accept()

    def mouseMoveEvent(self, event):
        if self._drag:
            start, offset = self._drag
            if (_point(event)-start).manhattanLength() > 3:
                self.offset = offset+(_point(event)-start)
                self.setCursor(Qt.ClosedHandCursor)
                self.update()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self._drag:
            start, offset = self._drag
            self._drag = None
            self.unsetCursor()
            if (_point(event)-start).manhattanLength() <= 3:
                self.owner.select(self.hit(_point(event)))
            else:
                self.offset = offset+(_point(event)-start)
                self.update()

    def hit(self, point):
        transform = self.transform()
        p = transform.inverted()[0].map(point)
        best, found = 7/transform.m11(), None
        center = None
        for i in self._visible:
            entity = self.owner.document.entities[i]
            # A dimension leader can end within a fraction of a pixel of a bore center.
            if entity.kind == "CIRCLE":
                x,y,_ = entity.coords
                d = hypot(p.x()-x,p.y()-y)
                if d*transform.m11() <= 3.5 and (center is None or d<center[0]):
                    center = d,i
            distance = entity.distance(p.x(),p.y())
            if distance <= best:
                best, found = distance, i
        return center[1] if center else found

    def paintEvent(self, event):
        painter = G.QPainter(self)
        try:
            self.spacing_box = None
            drafting_surface(painter,self.rect())
            painter.setRenderHint(G.QPainter.Antialiasing)
            painter.setPen(Color("#535c63"))
            if not self._visible:
                text = "No visible geometry" if self.owner.document else "No drawing reference"
                painter.drawText(self.rect(), Qt.AlignCenter, text)
                return
            t = self.transform()
            geometry = t.map(self._path)
            painter.strokePath(geometry, G.QPen(Color("#263f60"), 1.25))
            centers = []
            for index in (self.owner.anchor, self.owner.selected):
                if index is None:
                    continue
                item = self.owner.document.entities[index]
                x,y,*rest = item.coords
                pt = t.map(P(x,y))
                painter.setPen(G.QPen(Color("#007960"), 2.4))
                if item.kind == "CIRCLE":
                    r = rest[0]*t.m11()
                    painter.setBrush(Color(0,140,112,30))
                    painter.drawEllipse(pt,r,r)
                    centers.append(pt)
                else:
                    selection = G.QPainterPath()
                    _append(selection,item)
                    painter.setBrush(Qt.NoBrush)
                    painter.drawPath(t.map(selection))
                    painter.setBrush(Color("white"))
                    points = item.points()
                    ends = points[:2] if item.kind=="ARC" else (points[0],points[-1])
                    for vertex in ends:
                        painter.drawEllipse(t.map(P(*vertex)),3,3)
            if len(centers) == 2:
                pen = G.QPen(Color("#007960"), 1.25)
                pen.setStyle(Qt.DashLine)
                painter.setPen(pen)
                painter.drawLine(*centers)
                if self.owner.confirmed_units:
                    label = self.owner.spacing()
                    fm = painter.fontMetrics()
                    w,h = fm.horizontalAdvance(label)+14,fm.height()+9
                    mid = (centers[0]+centers[1])*.5
                    # Try both sides of the measured span. The footer keeps the value
                    # available when every nearby location would cover original geometry.
                    bounds = C.QRectF(self.rect()).adjusted(8,8,-8,-8)
                    hud = (C.QRectF(0,0,145,33),C.QRectF(self.width()-120,self.height()-46,120,46))
                    vec = centers[1]-centers[0]
                    normal = P(vec.y(),-vec.x()) / max(.001,hypot(vec.x(),vec.y()))
                    distance = abs(normal.x())*w/2 + abs(normal.y())*h/2 + 10
                    for offset in (distance,-distance,distance+h,-distance-h):
                        pos = mid+normal*offset
                        rect = C.QRectF(pos.x()-w/2,pos.y()-h/2,w,h)
                        margin = rect.adjusted(-3,-3,3,3)
                        if (not bounds.contains(rect) or any(margin.intersects(area) for area in hud)
                                or geometry.intersects(margin)):
                            continue
                        self.spacing_box = rect
                        painter.setPen(G.QPen(Color("#007960"),1))
                        painter.drawLine(mid,pos)
                        painter.setBrush(Color("#ffffff"))
                        painter.drawRoundedRect(rect,4,4)
                        painter.setPen(Color("#006452"))
                        painter.drawText(rect,Qt.AlignCenter,label)
                        break
            painter.setPen(G.QPen(Color("#006452"),1.5))
            for pt in centers:
                painter.drawLine(pt-P(5,0),pt+P(5,0))
                painter.drawLine(pt-P(0,5),pt+P(0,5))
            painter.setPen(Color("#4a627f"))
            painter.drawText(P(12,21),"XY   ·   "+str(len(self._visible))+" visible")
            if self.owner.confirmed_units:
                span = 80/t.m11()
                base = 10**floor(log10(span))
                length = max(n*base for n in (1,2,5) if n*base <= span+base*1e-9)
                a = P(self.width()-20,self.height()-14)
                b = a-P(length*t.m11(),0)
                painter.drawLine(a,b)
                for pt in (a,b):
                    painter.drawLine(pt-P(0,3),pt+P(0,3))
                painter.drawText(C.QRectF(a.x()-100,a.y()-24,108,21),Qt.AlignRight,
                                 f"{length:g} {self.owner.confirmed_units}")
            if self.hasFocus():
                painter.setBrush(Qt.NoBrush)
                painter.setPen(G.QPen(Color("#007960"),1.5))
                painter.drawRect(C.QRectF(self.rect()).adjusted(1,1,-1,-1))
        finally:
            painter.end()


class DxfView(W.QWidget):
    """Reference-only viewer. Unit confirmation and selection stay with this document."""
    unitsChanged = C.Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.document = self.confirmed_units = self.selected = self.anchor = None
        self.hidden = set()
        col = box(self,spacing=0)
        tools = W.QWidget()
        tools.setObjectName("viewBar")
        row = box(tools,True,(10,5,10,5))
        self.toggle = action("Layers",self._sidebar,tip="Show layers and omitted entities")
        self.toggle.setCheckable(True)
        self.toggle.setChecked(True)
        self.toggle.setShortcut("Ctrl+Alt+M")
        row.addWidget(decorate(self.toggle,"tree"))
        row.addWidget(rule(True))
        self.info = _label()
        row.addWidget(self.info,1)
        self.units = W.QComboBox()
        self.units.setAccessibleName("Confirm source units")
        self.units.setToolTip("Confirm each drawing independently. Conflicting units are unavailable.")
        for caption, code in (("Unscaled",None),("Confirm mm","mm"),("Confirm in","in")):
            self.units.addItem(caption, code)
        self.units.setEnabled(False)
        self.units.currentIndexChanged.connect(self._unit_change)
        row.addWidget(self.units)
        self.fit_button = action("Fit", self.fit,tip="Fit the drawing (Home)")
        row.addWidget(decorate(self.fit_button,"fit"))
        col.addWidget(tools)
        body = box(horizontal=True,spacing=0)
        col.addLayout(body,1)
        self.sidebar = W.QWidget()
        self.sidebar.setFixedWidth(220)
        side = box(self.sidebar,margins=(11,14,11,10),spacing=7)
        side.addWidget(_label("DRAWING LAYERS","eyebrow"))
        self.layers = W.QListWidget()
        self.layers.setAccessibleName("Drawing layers. Space toggles the current layer")
        self.layers.setUniformItemSizes(True)
        self.layers.itemChanged.connect(self._layers)
        self.layers.currentRowChanged.connect(self._can_isolate)
        side.addWidget(self.layers,3)
        actions = box(horizontal=True)
        self.isolate = action("Isolate",lambda:self._filter(True),"line")
        self.restore = action("Reset",lambda:self._filter(False),"line","Restore source layer visibility")
        actions.addWidget(self.isolate,1)
        actions.addWidget(self.restore,1)
        side.addLayout(actions)
        side.addWidget(rule())
        self.summary = _label("", "warning")
        side.addWidget(self.summary)
        self.details = W.QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setTabChangesFocus(True)
        self.details.setAccessibleName("Layer breakdown and DXF omissions")
        side.addWidget(self.details,2)
        body.addWidget(self.sidebar)
        self.divider = rule(True)
        body.addWidget(self.divider)
        self.canvas = _Canvas(self)
        body.addWidget(self.canvas,1)
        footer = W.QWidget()
        footer.setObjectName("statusBar")
        foot = box(footer,True,(12,5,12,5))
        self.properties = _label("", "selected")
        foot.addWidget(self.properties,1)
        self.previous = action("Previous",lambda:self._advance(-1),tip="Previous visible entity  [")
        self.next = action("Next",lambda:self._advance(1),tip="Next visible entity  ]")
        foot.addWidget(self.previous)
        foot.addWidget(self.next)
        col.addWidget(footer)
        self.setFocusProxy(self.canvas)
        self._describe()

    def _advance(self,amount):
        ids = self.canvas._visible
        if ids:
            pos = ids.index(self.selected) if self.selected in ids else (-1 if amount>0 else 0)
            self.select(ids[(pos+amount)%len(ids)])

    def _sidebar(self):
        self.sidebar.setVisible(self.toggle.isChecked())
        self.divider.setVisible(self.toggle.isChecked())
        self.canvas.setFocus()

    def set_reference(self,document,confirmed_units=None):
        if (document is not None and not isinstance(document,DxfDocument)
                or confirmed_units is not None and (not document or not document.supports(confirmed_units))):
            return False
        self.document = d = document
        self.hidden = set(d.suppressed) if d else set()
        self.selected = self.anchor = None
        self.units.setEnabled(bool(d) and d.insunits in (None,0,1,4))
        for i in (1,2):
            self.units.model().item(i).setEnabled(bool(d and d.supports(self.units.itemData(i))))
        self.info.clear()
        self.summary.clear()
        self.details.clear()
        with C.QSignalBlocker(self.layers):
            self.layers.clear()
            if d:
                counts = Counter(e.layer for e in d.entities)
                for name in d.layers:
                    state = d.suppressed.get(name)
                    caption = f"{name}   ·   {state or counts[name]}"
                    item = W.QListWidgetItem(caption)
                    item.setData(Qt.UserRole,name)
                    item.setToolTip(escape(caption))
                    item.setFlags((item.flags() & ~Qt.ItemIsEnabled) if state else
                                  item.flags() | Qt.ItemIsUserCheckable)
                    item.setCheckState(Qt.Unchecked if state else Qt.Checked)
                    self.layers.addItem(item)
                self.layers.setCurrentRow(next((i for i,n in enumerate(d.layers) if
                                                n not in self.hidden and counts[n]),-1))
        if d:
            hint = ("Unit hint "+d.unit_hint if d.unit_hint else
                    "Unsupported units" if d.insunits else "Units unknown")
            self.info.setText(f"{d.version or 'ASCII DXF'}    ·    {hint}    ·    Independent XY")
            self.summary.setText(f"{len(d.entities)} supported   ·   {sum(d.excluded.values())} omitted")
            lines = [f"{kind}   × {n}" for kind,n in sorted(Counter(e.kind for e in d.entities).items())]
            if d.omissions:
                lines += ["", "Omitted records"]
                lines += [f"{name}   /   {kind} × {n}   ({reason})"
                          for (name,kind,reason),n in sorted(d.omissions.items())]
            if d.suppressed:
                lines += ["","Source visibility",*(f"{n}   ·   {s}" for n,s in d.suppressed.items())]
            lines += ["","Source SHA-256",d.source_sha256]
            self.details.setPlainText("\n".join(lines))
        self._can_isolate()
        self.canvas.rebuild()
        return self.set_units(confirmed_units)

    def set_units(self,units):
        if units is not None and (not self.document or not self.document.supports(units)):
            return False
        self.confirmed_units = units
        with C.QSignalBlocker(self.units):
            self.units.setCurrentIndex((None,"mm","in").index(units))
        self._describe()
        self.canvas.update()
        return True

    def _unit_change(self,i):
        if self.set_units(self.units.itemData(i)):
            self.unitsChanged.emit(self.confirmed_units)
        else:
            self.set_units(self.confirmed_units)

    def _can_isolate(self):
        row = self.layers.currentRow()
        self.isolate.setEnabled(row>=0 and self.document is not None and
                                self.document.layers[row] not in self.document.suppressed)

    def _filter(self,solo):
        if not self.document or solo and not self.isolate.isEnabled():
            return
        with C.QSignalBlocker(self.layers):
            for i,name in enumerate(self.document.layers):
                active = name not in self.document.suppressed and (not solo or self.layers.currentRow()==i)
                self.layers.item(i).setCheckState(Qt.Checked if active else Qt.Unchecked)
        self._layers()

    def _layers(self):
        if not self.document:
            return
        self.hidden = {name for i,name in enumerate(self.document.layers)
                       if self.layers.item(i).checkState()!=Qt.Checked} | set(self.document.suppressed)
        self.canvas.rebuild()
        if any(i is not None and i not in self.canvas._visible for i in (self.anchor,self.selected)):
            self.select(None)
        self._describe()

    def fit(self):
        self.canvas.fit()
        self.canvas.setFocus()

    def select(self,index):
        if index is not None and (type(index) is not int or index not in self.canvas._visible):
            return False
        previous = self.selected
        self.anchor = None
        if index is not None and self.document.entities[index].kind=="CIRCLE":
            if previous is not None and previous!=index and self.document.entities[previous].kind=="CIRCLE":
                self.anchor = previous
        self.selected = index
        self._describe()
        self.canvas.update()
        return True

    def _format(self,first,second=None):
        value = self.document.measure(self.document.source_sha256,first,second,
                                      units=self.confirmed_units,hidden=self.hidden)
        if self.confirmed_units=="in":
            return f"{value:.4f} in ({value*25.4:.3f} mm)"
        return f"{value:.3f} mm"

    def spacing(self):
        if self.anchor is None or not self.confirmed_units:
            return ""
        return "Centers   "+self._format(self.anchor,self.selected)

    def _describe(self):
        self.previous.setEnabled(bool(self.canvas._visible))
        self.next.setEnabled(bool(self.canvas._visible))
        if self.selected is None:
            text = "Pick a curve or two circle centers    ·    [ ] to browse"
        else:
            e = self.document.entities[self.selected]
            identity = "#"+e.handle if e.handle else str(self.selected+1)
            text = f"{e.kind}  {identity}   ·   {e.layer}"
            if self.confirmed_units:
                title = {"ARC":"Arc length","CIRCLE":"Diameter"}.get(e.kind,"Length")
                text += "   ·   "+title+" "+self._format(self.selected)
                if self.anchor is not None:
                    text += "   ·   "+self.spacing()
        if self.document and not self.confirmed_units:
            text += ("   ·   Confirm units for dimensions" if self.units.isEnabled() else
                     "   ·   Scale unavailable")
        self.properties.setText(text)
        self.canvas.setAccessibleDescription(text)

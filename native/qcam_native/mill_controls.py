"""Program, event and transport controls for one offline result."""
from .qt_compat import Qt, QtCore as C, QtGui as G, QtWidgets as W, Signal
from .program_search import DISPLAY_ESCAPES
from .setup_widgets import ContextLabel, action, box, label, rule
from .studio import decorate, scaled_type, type_scale
from .mill_view import COLOR
from .mill_syntax import SourceRows

TITLES = {"rapid": "Rapid", "feed": "Linear feed", "arc": "Arc feed",
          "state": "State change", "end": "End marker"}
FACTOR = {"mm": 1., "in": 25.4}


def elastic(widget):
    widget.setMinimumWidth(0)
    widget.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Preferred)
    return widget


def stock_dimension(value):
    """Preserve the numerical setup used by the temporary stock solver."""
    return repr(float(value)).removesuffix(".0").replace("-", "−")


def format_number(value, unit="mm"):
    if value is None:
        return "—"
    text = f"{value / FACTOR[unit]:,.5f}".rstrip("0").rstrip(".")
    return "0" if text == "-0" else text


def toggle(caption, fn, checked=True, tip=""):
    button = action(caption, fn, "line", tip)
    button.setCheckable(True)
    button.setChecked(checked)
    return button


class LineModel(C.QAbstractListModel):
    """Only decode visible source rows. Reference rows show their own record numbers."""
    def __init__(self, parent):
        super().__init__(parent)
        self.snapshot = None
        self.trace = None
        self.blocker = None
        self.breakpoints = frozenset()
        self.revision = None
        self.last = 0
        self.fixed = G.QFontDatabase.systemFont(G.QFontDatabase.FixedFont)
        self.fixed.setPixelSize(round(12 * type_scale()))
        self.row_height = max(32, G.QFontMetrics(self.fixed).height() + 8)

    def bind(self, snapshot=None, review=None, trace=None):
        self.beginResetModel()
        self.snapshot = snapshot
        self.trace = trace
        self.blocker = review.blocker if review else None
        self.breakpoints = frozenset()
        self.revision = review.revision if review else None
        self.last = review.last_line if review else 0
        self.endResetModel()

    def rowCount(self, parent=C.QModelIndex()):
        if parent.isValid():
            return 0
        if self.trace:
            return len(self.trace.motions)
        return len(self.snapshot.lines) if self.snapshot else 0

    def payload(self, desc):
        return self.snapshot.data[desc.start:desc.visible_end].decode("utf-8").translate(DISPLAY_ESCAPES)

    def text(self, idx):
        if self.trace:
            event = self.trace.motions[idx]
            return event.record, TITLES[event.kind]
        line = self.snapshot.lines[idx]
        end = min(line.end, line.start + 240)
        content = self.snapshot.data[line.start:end].decode("utf-8", errors="ignore")
        return idx + 1, content.translate(DISPLAY_ESCAPES).replace("\t", "  ") + ("…" if line.end>end else "")

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or not 0 <= index.row() < self.rowCount():
            return None
        idx = index.row()
        blocked = self.blocker and idx+1 == self.blocker.line
        if role == Qt.SizeHintRole:
            return C.QSize(100, self.row_height)
        if role == Qt.FontRole:
            return self.fixed
        if role == Qt.ForegroundRole:
            if self.trace:
                return G.QColor(COLOR[self.trace.motions[idx].kind])
            if blocked:
                return G.QColor("#b42917")
            if idx >= self.last:
                return G.QColor("#68768c")
        if role == Qt.BackgroundRole and blocked:
            return G.QColor("#ffeadf")
        if role in (Qt.DisplayRole, Qt.AccessibleTextRole):
            number, text = self.text(idx)
            if role == Qt.AccessibleTextRole:
                prefix = "Reference row" if self.trace else "Source line"
                qualifier = ", first unassessed line" if blocked else ""
                if not self.trace and idx+1 in self.breakpoints:
                    qualifier += ", breakpoint"
                return f"{prefix} {number}{qualifier}. {text}"
            return f"{number:>4}  {'! ' if blocked else ''}{text}"
        return None


class Lines(W.QListView):
    chosen = Signal(int)
    mark_requested = Signal(int)

    def __init__(self):
        super().__init__()
        self.records = LineModel(self)
        self.setModel(self.records)
        self.setItemDelegate(SourceRows(self))
        self.setUniformItemSizes(True)
        self.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
        self.setSelectionMode(W.QAbstractItemView.SingleSelection)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setTextElideMode(Qt.ElideRight)
        self.setFrameShape(W.QFrame.NoFrame)
        self.setStyleSheet("QListView{border:0;background:white;color:#263c55;outline:none}"
                           "QListView:focus{border:1px solid #215cd6}"
                           "QListView::item:selected{background:#dceaff;color:#153e90}"
                           "QListView::item:hover:!selected{background:#eff4fa}")
        self._syncing = False
        self.selectionModel().currentChanged.connect(self._selected)

    def mousePressEvent(self, event):
        if (self.records.snapshot and event.button()==Qt.LeftButton and event.position().x()<=14
                and not event.modifiers()):
            index = self.indexAt(event.position().toPoint())
            if index.isValid():
                self.setCurrentIndex(index)
                self.mark_requested.emit(index.row()+1)
                event.accept()
                return
        super().mousePressEvent(event)

    def _selected(self, index, previous):
        if not self._syncing and index.isValid():
            self.chosen.emit(index.row())

    def resizeEvent(self, event):
        # A banner can shorten this list while the selected row is at its
        # bottom. Keep that line visible without undoing a manual scroll away.
        index = self.currentIndex()
        old = event.oldSize().height()
        top = self.visualRect(index).top() if index.isValid() else -1
        super().resizeEvent(event)
        if 0 <= top < old and event.size().height() < old:
            if self.visualRect(index).bottom() >= self.viewport().height():
                self.scrollTo(index, W.QAbstractItemView.PositionAtBottom)

    def mark(self, row):
        self._syncing = True
        try:
            index = self.records.index(row, 0)
            self.setCurrentIndex(index)
            if index.isValid():
                self.scrollTo(index, W.QAbstractItemView.EnsureVisible)
        finally:
            self._syncing = False


class Track(W.QSlider):
    """A discrete event index with familiar slider accessibility and direct seeking."""
    play = Signal()
    step = Signal(int)

    def __init__(self):
        super().__init__(Qt.Horizontal)
        self.setMinimumWidth(95)
        self.setFixedHeight(34)
        self.setAccessibleName("Event position")
        self.setToolTip("Left and Right step through events. Space plays or pauses.")
        self.events = ()
        self.marks = ()
        self.pauses = self.pause_bins = ()
        self.blocked = False
        self._grabbing = False

    def bind(self, events, blocked):
        self.events = events
        self.pauses = ()
        self.blocked = blocked
        self.setRange(0, max(0, len(events)-1))
        self.setPageStep(max(1, len(events)//20))
        self._prepare()

    def _prepare(self):
        span = max(1, self.width() - 24)
        count = max(1, len(self.events)-1)
        bins = {}
        for index, event in enumerate(self.events):
            px = round(span * index / count)
            if event.kind in COLOR or px not in bins:
                bins[px] = event.kind
        self.marks = tuple(bins.items())
        self.set_pauses(self.pauses)

    def set_pauses(self, indices):
        self.pauses = indices
        scale = max(1,self.width()-24)/max(1,len(self.events)-1)
        self.pause_bins = tuple(sorted({round(i*scale) for i in indices}))
        self.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._prepare()

    def paintEvent(self, event):
        p = G.QPainter(self)
        try:
            p.setRenderHint(G.QPainter.Antialiasing)
            y = 19.
            x = 12. + (self.width()-24) * self.value() / max(1, self.maximum())
            p.setPen(Qt.NoPen)
            p.setBrush(G.QColor("#d8e0ea"))
            p.drawRoundedRect(C.QRectF(12, y-2.5, self.width()-24, 5), 2, 2)
            for px, kind in self.marks:
                ink = G.QColor(COLOR.get(kind, "#657995"))
                p.fillRect(C.QRectF(11.25+px, 5, 1.5, 6 if kind in COLOR else 3), ink)
            if self.blocked:
                p.fillRect(self.width()-6, 4, 3, 24, G.QColor("#b83421"))
            for px in self.pause_bins:
                p.fillRect(C.QRectF(10.5+px,27,3,5),G.QColor("#ab3a27"))
            if self.events:
                grad=G.QLinearGradient(12,0,self.width()-12,0)
                grad.setColorAt(0,G.QColor("#39cbb2"))
                grad.setColorAt(1,G.QColor("#007768"))
                p.setBrush(grad)
                p.drawRoundedRect(C.QRectF(12, y-3, x-12, 6), 2, 2)
                p.setPen(G.QPen(G.QColor("#007263"), 2.5))
                p.setBrush(G.QColor("white"))
                p.drawEllipse(C.QPointF(x, y), 6., 6.)
            if self.hasFocus():
                p.setPen(G.QPen(G.QColor("#4d83da"), 1.5))
                p.setBrush(Qt.NoBrush)
                p.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 5, 5)
        finally:
            p.end()

    def keyPressEvent(self, event):
        key = event.key()
        if event.modifiers() == Qt.NoModifier:
            if key == Qt.Key_Space:
                if not event.isAutoRepeat():
                    self.play.emit()
                event.accept()
                return
            if key in (Qt.Key_Left, Qt.Key_Right):
                # A blocked line can share its slider position with the last
                # assessed event. Step through the same boundary as the plot.
                self.step.emit(-1 if key == Qt.Key_Left else 1)
                event.accept()
                return
        super().keyPressEvent(event)

    def _at(self, event):
        frac = min(1., max(0., (event.position().x()-12) / max(1, self.width()-24)))
        self.setValue(round(self.maximum()*frac))
        event.accept()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._grabbing = True
            self.sliderPressed.emit()
            self._at(event)

    def mouseMoveEvent(self, event):
        if self._grabbing:
            self._at(event)

    def mouseReleaseEvent(self, event):
        if self._grabbing and event.button() == Qt.LeftButton:
            self._grabbing = False
            self._at(event)
            self.sliderReleased.emit()


class DisplayModes(W.QFrame):
    """All available material displays share the same selection and shortcuts."""
    currentIndexChanged = Signal(int)
    activated = Signal()

    def __init__(self):
        super().__init__()
        self.setObjectName("displayModes")
        self.setAccessibleName("Path or material view")
        self.row=box(self,True,(3,3,3,3),2)
        self.buttons={}
        self.active=None
        for title,code in (("Path","path"),("Stock","stock"),("Depth","depth")):
            self.addItem(title,code)

    def findData(self,code):
        return tuple(self.buttons).index(code) if code in self.buttons else -1

    def currentData(self):
        return self.active

    def setCurrentIndex(self,index):
        if not 0<=index<len(self.buttons):
            return
        key=tuple(self.buttons)[index]
        changed=key!=self.active
        self.active=key
        for code,button in self.buttons.items():
            button.setChecked(code==key)
        if changed:
            self.currentIndexChanged.emit(index)

    def addItem(self,name,code):
        glyph = {"path":"motion","stock":"cube","depth":"layers","coverage":"section"}[code]
        button=action(name,lambda:self.setCurrentIndex(self.findData(code)),tip="Show "+name.lower())
        button.clicked.connect(lambda _:self.activated.emit())
        button.setCheckable(True)
        self.row.addWidget(decorate(button,glyph,"#124b49",17))
        self.buttons[code]=button
        if self.active is None:
            self.setCurrentIndex(0)

    def removeItem(self,index):
        code=tuple(self.buttons)[index]
        button=self.buttons.pop(code)
        self.row.removeWidget(button)
        button.hide()
        button.deleteLater()
        if self.active==code:
            self.setCurrentIndex(0)


class Probe(W.QWidget):
    """A sample follows a grid coordinate through time, even with the source list closed."""
    def __init__(self,player):
        super().__init__()
        self.p=player
        self.view=player.view
        col=box(self,spacing=5)
        head=box(horizontal=True)
        self.heading = label("PINNED SAMPLE", "eyebrow")
        head.addWidget(self.heading, 1)
        self.clear=decorate(action("",self.view.clear_pin,"line","Clear pin   Delete"),"close",size=13)
        self.clear.setFixedWidth(32)
        head.addWidget(self.clear)
        col.addLayout(head)
        self.text=label("","",True)
        self.text.setStyleSheet(scaled_type("font-size:12px"))
        self.text.setTextInteractionFlags(Qt.TextSelectableByMouse)
        col.addWidget(self.text)
        self.buttons={}
        row=box(horizontal=True,spacing=4)
        for code,name in (("first","First"),("previous","Prev"),("next","Next"),("full","First full")):
            b=action(name,lambda k=code:self.view.visit(k),"line")
            b.setStyleSheet(scaled_type("QPushButton{padding:0 5px;font-size:12px}"))
            self.buttons[code]=b
            row.addWidget(b,1)
        col.addLayout(row)
        col.addWidget(rule())
        self.hide()
        self.view.pinned.connect(self.picked)

    def picked(self):
        self.sync()
        if self.view.pin is not None:
            self.p.pause()
            self.p.side_button.setChecked(True)
            self.p._panes()
            self.p.info.verticalScrollBar().setValue(0)

    def _selected_change(self, key):
        if self.p.feed_unavailable:
            return "Selected feed details unavailable"
        value = self.view.feed_frame
        if value is None:
            return "No feed selected"
        change = value.sample(key)
        if change is None:
            return "Unchanged this feed"
        old, new = change
        before, after = format_number(old), format_number(new)
        verdict = "First lowering" if old == value.result.stock.hi[2] else "Deeper this feed"
        text = f"{verdict}\n{before} → {after} mm"
        if before == after:
            text += f"\nLowered {old-new:.5g} mm"
        return text

    def sync(self):
        key=self.view.pin
        surface=self.view.surface
        shown=surface is not None and key is not None
        active_arc = (self.p.local_visible and 0 <= self.p.index < len(self.p.events)
                      and self.p.events[self.p.index].kind == "arc"
                      and self.p.events[self.p.index].line == self.p.line)
        self.p.info.axis_caption.setVisible(shown or active_arc or self.view.feed_active)
        self.setVisible(shown)
        if not shown:
            return
        self.heading.setText("PINNED CELL" if self.view.range_active else "PINNED SAMPLE")
        if self.view.range_active:
            text = "\n".join(surface.range_probe(key))
            self.text.setText(text)
            self.text.setToolTip(text)
            self.text.setAccessibleDescription(text + " below the blank top at the current event.")
            for button in self.buttons.values():
                button.hide()
                button.setEnabled(False)
            return
        coverage=surface.mode=="coverage"
        x,y,z,d=surface.probe(key)
        if coverage:
            a,b=surface.footprint(key)
            text=a.replace("    ·    Cell ","  ·  ")+"\n"+b.replace("    Y ","\nY ")
        else:
            history=surface.history(key)
            count=sum(i<=self.p.index for i,_,_ in history)
            text=f"X {x:.3f}   Y {y:.3f} mm\nZ {z:.4f} mm\nDepth {d:.4f} mm\n"
            active = self.view.feed_active
            if active:
                try:
                    text += "\n" + self._selected_change(key) + "\n\nHistory · "
                except ValueError:
                    # The large-frame lookup can reject a malformed ledger entry.
                    # Refresh clears that frame and synchronizes the scoped readouts.
                    self.p._refresh()
                    return
            text += ("No sampled cuts" if not history else
                     f"{count} of {len(history)} cut" + ("s" if len(history)!=1 else ""))
            if count:
                i,old,new=history[count-1]
                if not active:
                    text += f"   ·   L{self.p.events[i].line}\n{old:.4f} → {new:.4f} mm"
                elif self.view.feed_frame is None or i != self.view.feed_frame.index:
                    text += f"\nEvent {i+1:,}  ·  L{self.p.events[i].line:,}\n{old:.4f} → {new:.4f} mm"
        self.text.setText(text)
        self.text.setToolTip(text)
        self.text.setAccessibleDescription(text)
        self.buttons["first"].setText("Possible" if coverage else "First")
        for code,b in self.buttons.items():
            b.setVisible(code in (("first","full") if coverage else ("first","previous","next")))
            index=self.view.target(code)
            b.setEnabled(index is not None)
            tip=("First possible contact" if coverage and code=="first" else
                 "First full coverage" if coverage else code.title()+" sampled cut")
            if index is not None:
                tip+=f"  ·  Event {index+1:,}  ·  L{self.p.events[index].line:,}"
            else:
                tip+=" unavailable"
            b.setAccessibleName(tip)
            b.setToolTip(tip)


class Inspector(W.QScrollArea):
    def __init__(self):
        super().__init__()
        self.setAccessibleName("Event details")
        self.setWidgetResizable(True)
        self.setFrameShape(W.QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        body = W.QWidget()
        self.setWidget(body)
        self.col = box(body, margins=(15, 14, 15, 14), spacing=8)
        self.tag = self.add("eyebrow")
        self.title = self.add("big")
        self.link = self.add("muted")
        self.removed = self.add("result")
        self.removed.setStyleSheet(scaled_type("font-size:15px;color:#007262;font-weight:650"))
        self.removed.hide()
        self.remaining = self.add("muted")
        self.remaining.hide()
        self.comparison = self.add("muted")
        self.comparison.setStyleSheet(scaled_type("font-size:12px;color:#374960"))
        self.comparison.hide()
        self.limit = self.add("warning")
        self.limit.setStyleSheet("background:#fff0d6;color:#884506;border-radius:6px;padding:6px")
        self.limit.hide()
        self.change = self.add("")
        self.change.hide()
        self.col.addWidget(rule())
        self.axes = []
        self.axis_caption=self.add("eyebrow")
        self.axis_caption.hide()
        for axis, ink in zip("XYZ", ("#b33b31", "#117361", "#1e59b5")):
            row = box(horizontal=True)
            name = label(axis)
            name.setStyleSheet(f"color:{ink};font-weight:700;")
            row.addWidget(name)
            value = label("—")
            value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            value.setStyleSheet(scaled_type("font-family:Menlo;font-size:16px;color:#10243e;"))
            value.setTextInteractionFlags(Qt.TextSelectableByMouse)
            row.addWidget(value, 1)
            self.axes.append(value)
            self.col.addLayout(row)
        self.col.addWidget(rule())
        self.tool = self.add("heading")
        self.tool.hide()
        self.material = self.add("muted")
        self.material.hide()
        self.scope = self.add("result")
        self.scope.setStyleSheet(scaled_type("font-size:15px;color:#007262;font-weight:650"))
        self.distances = self.add("muted")
        self.distances.hide()
        self.motion = self.add("muted")
        self.arc = self.add("muted")
        self.alert = self.add("warning")
        self.col.addStretch(1)
        self.source = self.add("muted")

    def add(self, style):
        field = label("", style, True)
        self.col.addWidget(field)
        return field

    def coordinates(self, xyz, unit):
        for axis, field, number in zip("XYZ", self.axes, xyz or (None,) * 3):
            value = format_number(number, unit)
            field.setText(value)
            field.setAccessibleName(f"{axis} {value} {unit}" if number is not None else f"{axis} unknown")
            field.setToolTip(field.accessibleName())

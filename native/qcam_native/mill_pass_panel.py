"""Plan comparison of the 25 published LinuxCNC pass triples. No evaluator links."""
from dataclasses import replace
from math import degrees

from qcam_core import mill_passes
from qcam_core.mill_plot import sketch
from .qt_compat import Qt, QtCore as C, QtWidgets as W, Signal
from .setup_widgets import action, box, label, rule
from .mill_controls import ContextLabel
from .mill_view import PathView, Color, Rect, _pen
from .studio import decorate

ROLES = ("Baseline", "Right", "Left")
INK = ("#244cbd", "#047662", "#a55300")


class PassView(PathView):
    """Share the regular mill camera and picking code. Keep original motion indices."""
    plan_only = True
    group_step = Signal(int)

    def __init__(self):
        super().__init__()
        self.setAccessibleName("Published pass comparison in XY")
        self.setToolTip("Click a path. Click again for coincident passes. Drag to pan. "
                        "Scroll to zoom. F frames a motion. Home fits the group. "
                        "Left and Right step the visible rows. Page Up and Page Down change group.")
        self.layers = {}
        self.entry = self.center = None

    def frame(self, plot, group, shown, reset):
        # Bounds are shared by the three passes, including hidden layers.
        # Never include a rapid from an earlier pass, even in picking.
        layers = {}
        for slot, part in enumerate(group.passes):
            for index in range(part.first+1, part.stop):
                layers[index] = slot, index == part.stop-1
        lines = [s for s in plot.segments if s.index in layers]
        points = [p for line in lines for p in line.points]
        bounds = tuple(tuple(op(a) for a in zip(*points)) for op in (min, max))
        visible = tuple(s for s in lines if shown[layers[s.index][0]])
        self.layers = layers
        self.entry = self.center = None
        self.bind(replace(plot, segments=visible, bounds=bounds, endpoint_count=len(visible)),
                  keep_view=not reset)
        if reset:
            self.view("XY")

    def _layer(self, seg):
        return self.layers[seg.index]

    def frame_motion(self):
        """Frame only this recorded segment. An entry carries no approach."""
        if not self.plot or self.index<0:
            return
        self.fit_points(self._selected_points())

    def _selected_points(self):
        if self.entry is not None:
            return (self.entry,)
        return next((s.points for s in self.plot.segments if s.index==self.index),())

    def _pens(self):
        styles = {}
        for slot, ink in enumerate(INK):
            for exit_feed in (False, True):
                pen = _pen(ink, 1.6 if exit_feed else 2.3)
                if exit_feed:
                    pen.setDashPattern([1.,3.])
                elif slot == 1:
                    pen.setDashPattern([5.5,2.6])
                elif slot == 2:
                    pen.setDashPattern([7.,2.6,1.2,2.6])
                styles[slot,exit_feed] = pen
        return styles

    def _legend(self, p):
        self._rulers(p)
        p.save()
        try:
            p.setPen(Color("#465970"))
            p.drawText(Rect(14,6,self.width()-28,20), Qt.AlignLeft|Qt.AlignVCenter,
                       "XY   ·   Published paths    /    Dots mark the exit feed")
        finally:
            p.restore()

    def _selection_pen(self, kind):
        pen = super()._selection_pen(kind)
        if self.layers[self.index][1]:
            pen.setDashPattern([1., 3.])
        return pen

    def _marker(self, p):
        if self.entry is None:
            pts=self._selected_points()
            self._radii(p,pts,self.center)
            on=super()._marker(p)
            if len(pts)>1:
                self._arrow(p,pts)
            return on
        pos = self._map(self.entry)
        if not self._path_frame().contains(pos):
            return False
        p.save()
        try:
            p.setClipRect(self._path_frame())
            p.setPen(_pen("#ffffff",4.5))
            p.drawEllipse(pos,7.,7.)
            p.setPen(_pen("#b73213",2.))
            p.drawEllipse(pos,7.,7.)
            return True
        finally:
            p.restore()

    def keyPressEvent(self,event):
        if not event.modifiers() and event.key()==Qt.Key_F:
            self.frame_motion()
            event.accept()
        elif not event.modifiers() and event.key() in (Qt.Key_PageUp,Qt.Key_PageDown):
            self.group_step.emit(1 if event.key()==Qt.Key_PageDown else -1)
            event.accept()
        else:
            super().keyPressEvent(event)


def motion_name(move, part, index):
    if index == part.first:
        return "Entry point"
    if index == part.stop-1:
        return "Exit feed"
    if move.arc:
        return "CW arc" if move.arc.turns<0 else "CCW arc"
    return "Feed"


def maximum_error(checks):
    return max(n for item in checks for n in (*item.endpoint_error,*(item.center_error or ())))


class PassPanel(W.QWidget):
    """A read-only lens on a verified record, synchronized to the record cursor."""
    chosen = Signal(int)
    back = Signal()

    def __init__(self):
        super().__init__()
        self.setObjectName("passPanel")
        self.setStyleSheet("""
            QWidget#passPanel{background:#fff}
            QWidget#passPanel QWidget#strip{background:#f1f4f6}
            QWidget#passPanel QTreeWidget{background:#fff;border:0;outline:none}
            QWidget#passPanel QTreeWidget::item{padding:3px 1px;min-height:21px}
            QWidget#passPanel QTreeWidget::item:selected{background:#d2f3eb;color:#064d43}
            QWidget#passPanel QTreeWidget:focus{border:1px solid #176fc9}
            QWidget#passPanel QPushButton#main{background:#006659;color:#fff}
            QWidget#passPanel QPushButton#main:hover{background:#035044}
            QWidget#passPanel QLabel#datum{font-family:Menlo;font-size:13px;color:#173149}
        """)
        self.study = self.group = None
        self.groups = ()
        self.index = -1
        self.rows = {}
        self.view = PassView()
        self.view.picked.connect(self.select)
        self.view.step.connect(self.step)
        self.view.group_step.connect(self.change_group)
        outer = box(self,spacing=0)
        bar = W.QWidget()
        top = box(bar,True,(13,8,13,8),8)
        self.return_button = action("Back to record",self.back.emit,"line","Return to the selected published row")
        top.addWidget(self.return_button)
        top.addSpacing(6)
        top.addWidget(label("Compare passes","heading"))
        top.addSpacing(12)
        self.summary = ContextLabel("", "muted", Qt.ElideRight)
        top.addWidget(self.summary,5)
        outer.addWidget(bar)
        outer.addWidget(rule())
        row = box(horizontal=True,spacing=0)
        outer.addLayout(row,1)
        rail = W.QWidget()
        rail.setFixedWidth(221)
        left = box(rail,spacing=0)
        group = box(horizontal=True,margins=(9,9,9,9),spacing=5)
        self.prev = action("‹",lambda:self.change_group(-1),"line","Previous group   Page Up")
        self.next = action("›",lambda:self.change_group(1),"line","Next group   Page Down")
        self.number = W.QSpinBox()
        self.number.setRange(1,25)
        self.number.setPrefix("Group ")
        self.number.setSuffix(" / 25")
        self.number.setKeyboardTracking(False)
        self.number.setAccessibleName("Published pass group")
        self.number.valueChanged.connect(self.jump)
        self.prev.setFixedWidth(34)
        self.next.setFixedWidth(34)
        group.addWidget(self.prev)
        group.addWidget(self.number,1)
        group.addWidget(self.next)
        left.addLayout(group)
        self.lines = W.QTreeWidget()
        self.lines.setAccessibleName("Motions by physical record row")
        self.lines.setColumnCount(3)
        self.lines.setHeaderLabels(["Row","Pass","Motion"])
        self.lines.setRootIsDecorated(False)
        self.lines.setUniformRowHeights(True)
        self.lines.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.lines.header().setStretchLastSection(True)
        self.lines.setColumnWidth(0,44)
        self.lines.setColumnWidth(1,68)
        self.lines.currentItemChanged.connect(self._pick)
        self.lines.itemDoubleClicked.connect(lambda *_:self.view.frame_motion())
        left.addWidget(self.lines,1)
        self.total = label("","muted")
        self.total.setMargin(10)
        left.addWidget(self.total)
        row.addWidget(rail)
        row.addWidget(rule(True))
        center=box(spacing=0)
        toolbar=W.QWidget()
        toolbar.setObjectName("strip")
        controls=box(toolbar,True,(9,6,9,6),6)
        self.layers=[]
        for slot,(name,ink) in enumerate(zip(ROLES,INK,strict=True)):
            button=action(name,lambda i=slot:self.toggle(i),"line",f"Show {name.lower()} pass")
            button.setCheckable(True)
            button.setChecked(True)
            button.setStyleSheet("QPushButton{padding:0 9px} QPushButton:checked{background:%s;"
                                 "color:white;border-color:%s} QPushButton:focus{border:2px solid #071424}"%
                                 (ink,ink))
            controls.addWidget(button)
            self.layers.append(button)
        controls.addStretch()
        self.focus_motion=action("Focus motion",self.view.frame_motion,"line",
                                 "Frame selected motion   F")
        controls.addWidget(self.focus_motion)
        self.fit=decorate(action("",self.reset,"line","Fit group in XY   Home"),"fit")
        self.fit.setFixedWidth(37)
        controls.addWidget(self.fit)
        center.addWidget(toolbar)
        center.addWidget(self.view,1)
        row.addLayout(center,1)
        row.addWidget(rule(True))
        panel = W.QWidget()
        panel.setFixedWidth(252)
        right = box(panel,margins=(15,14,15,12),spacing=9)
        self.row = label("","eyebrow")
        self.name = label("","big",True)
        self.call = label("","muted",True)
        self.point = label("","datum")
        self.point.setTextInteractionFlags(Qt.TextSelectableByMouse|Qt.TextSelectableByKeyboard)
        self.result = label("","heading",True)
        self.note = label("","",True)
        self.limit = label("Absolute XY and incremental IJ assumed. "
                           "The record has no source line numbers.","muted",True)
        self.group_note = label("","muted",True)
        right.addWidget(self.row)
        right.addWidget(self.name)
        right.addWidget(self.call)
        right.addWidget(rule())
        right.addWidget(label("RECORD   /   MM","eyebrow"))
        right.addWidget(self.point)
        right.addWidget(rule())
        right.addWidget(self.result)
        right.addWidget(self.note)
        right.addStretch()
        right.addWidget(self.group_note)
        right.addWidget(self.limit)
        self.open = action("Show record row",self.back.emit,"main")
        right.addWidget(self.open)
        row.addWidget(panel)
        outer.addWidget(rule())
        bottom=box(horizontal=True,margins=(12,8,12,8),spacing=10)
        bottom.addWidget(label("Source stopped at L1","warning"))
        scope=label("LinuxCNC 2.9.10   ·   Published XY only   ·   Approaches omitted   ·   "
                    "No Z or compensation calculation","muted",True)
        scope.setAlignment(Qt.AlignRight|Qt.AlignVCenter)
        bottom.addWidget(scope,1)
        outer.addLayout(bottom)

    def release(self):
        self.study = self.group = None
        self.plan = None
        self.groups = ()
        self.index = -1
        self.rows = {}
        with C.QSignalBlocker(self.lines):
            self.lines.clear()
        self.view.bind(None)
        self.view.layers = {}
        self.view.entry = self.view.center = None
        self.summary.clear()
        self.summary.setToolTip("")

    def bind(self,study,source,record,index):
        from qcam_core.mill_reference import parse_record
        groups=mill_passes.compare(source,record)
        if (not study.reference or not study.reference_plot or study.working is not study.original
                or study.original.review.sha256!=study.reference.pair.source
                or not study.original.review.blocker or study.original.review.blocker.line!=1
                or study.original.review.events
                or study.reference!=parse_record(study.original.review.sha256,record)):
            raise ValueError("Pass comparison requires the paired original record.")
        g,_=mill_passes.locate(groups,index)
        # A group can be magnified far beyond the whole-record scale. Reuse
        # the same radial interpolation with finer display subdivision only.
        self.plan=sketch(study.reference.motions,tolerance_mm=.00005)
        self.groups=groups
        self.study=study
        checks=[c for group in groups for c in group.checks]
        arcs=sum(c.turn is not None for c in checks)
        self.summary.setText(f"Baseline    /    {len(checks)} XY endpoints    ·    {arcs} arc centers    "
                             f"·    Max. difference {maximum_error(checks)/1e6:.6f} mm")
        self.summary.setToolTip(self.summary.text())
        for b in self.layers:
            b.setChecked(True)
        self._display(g,index,True)

    def reset(self):
        self.view.view("XY")
        self.view.setFocus()

    def _pick(self,item,old):
        if item:
            self.select(item.data(0,Qt.UserRole))

    def step(self,delta):
        if self.index in self.rows:
            visible=list(self.rows)
            j=visible.index(self.index)+delta
            if 0<=j<len(visible):
                self.select(visible[j])

    def change_group(self,delta):
        if self.group:
            self.jump(self.group.number+delta)

    def jump(self,number):
        if self.group and 1<=number<=len(self.groups) and number!=self.group.number:
            _,slot=mill_passes.locate(self.groups,self.index)
            # Keep the selected role, never imply that unlike paths have
            # one-to-one motion correspondences.
            self._display(number-1,self.groups[number-1].passes[slot].first+1,True)
            if not self.number.hasFocus():
                self.view.setFocus()

    def toggle(self,slot):
        if not self.group:
            return
        if not any(b.isChecked() for b in self.layers):
            self.layers[slot].setChecked(True)
            return
        self._display(self.group.number-1,self.index,False)
        self.view.setFocus()

    def _display(self,g,index,reset):
        self.group=group=self.groups[g]
        with C.QSignalBlocker(self.number):
            self.number.setValue(group.number)
        self.prev.setEnabled(g>0)
        self.next.setEnabled(g+1<len(self.groups))
        self.rows={}
        shown=[b.isChecked() for b in self.layers]
        self.view.frame(self.plan,group,shown,reset)
        with C.QSignalBlocker(self.lines):
            self.lines.clear()
            for slot,part in enumerate(group.passes):
                if not shown[slot]:
                    continue
                for i in range(part.first,part.stop):
                    move=self.study.reference.motions[i]
                    values=[str(move.record),ROLES[slot],motion_name(move,part,i)]
                    item=W.QTreeWidgetItem(values)
                    item.setData(0,Qt.UserRole,i)
                    item.setForeground(1,Color(INK[slot]))
                    item.setToolTip(0,f"Physical row {move.record} · Motion {i+1}")
                    self.lines.addTopLevelItem(item)
                    self.rows[i]=item
        self.total.setText(f"{len(self.rows)} visible motions   ·   O{group.subroutine}")
        if index not in self.rows:
            index=next(p.first+1 for p in group.passes if p.first in self.rows)
        self.select(index)

    def select(self,index):
        if index not in self.rows:
            return
        self.index=index
        group=self.group
        _,slot=mill_passes.locate(self.groups,index)
        move=self.study.reference.motions[index]
        part=group.passes[slot]
        kind=motion_name(move,part,index)
        item=self.rows[index]
        with C.QSignalBlocker(self.lines):
            self.lines.setCurrentItem(item)
            self.lines.scrollToItem(item)
        self.view.entry=move.end_mm if index==part.first else None
        self.view.center=(*move.arc.center_uv,0.) if move.arc else None
        self.view.select(index,f"{ROLES[slot]} pass. {kind}. Record row {move.record}.")
        self.row.setText(f"RECORD ROW {move.record}    /    {ROLES[slot].upper()}")
        if move.arc:
            curve=move.arc.describe(move.start_mm,move.end_mm)
            self.name.setText(f"{kind}   {degrees(curve.sweep):+.2f}°")
            self.name.setToolTip("Sweep from printed endpoints and center. "
                                 "The drawn radius varies linearly if the radii differ.")
        else:
            self.name.setText(kind)
            self.name.setToolTip("")
        self.open.setText(f"Show record row {move.record}")
        self.open.setAccessibleName(self.open.text())
        self.call.setText(f"Group {group.number}   ·   Motion {index+1} of {len(self.study.reference.motions)}")
        x,y,_=move.end_mm
        point=f"X   {x:>11.4f}\nY   {y:>11.4f}"
        if move.arc:
            a,b=move.arc.center_uv
            point+=f"\nCx  {a:>11.4f}\nCy  {b:>11.4f}"
        self.point.setText(point)
        if slot==0:
            check=group.checks[index-part.first]
            self.result.setText("Agrees at printed precision")
            errors=" · ".join(f"{n/1e6:.6f}" for n in check.endpoint_error)
            detail=f"Body line {check.source_line} by order\nAbsolute XY difference, mm\n{errors}"
            if check.center_error is not None:
                diff=" · ".join(f"{n/1e6:.6f}" for n in check.center_error)
                detail+=f"\nCenter difference, mm\n{diff}"
            self.note.setText(detail)
        else:
            self.result.setText("Published record only")
            scope=("Entry precedes the marker." if index==part.first else
                   "Exit follows the off marker." if index==part.stop-1 else
                   f"Between {part.role} and off markers.")
            self.note.setText(f"Marker rows {part.on_row} and {part.off_row}\n{scope}\n"
                              "No source motion assigned.")
        self.group_note.setText(f"O{group.subroutine}   ·   Pass call on line {part.call_line}\n"
                                "Passes matched by order.")
        self.chosen.emit(index)

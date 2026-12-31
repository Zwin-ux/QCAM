"""Inspect one completed virtual translation without editing the saved setup."""
from html import escape
from math import dist

from qcam_core import translation_review
from qcam_core.study_report import volume_text
from .pose_view import PoseView, LAYERS
from .fixture_view import _extent, _middle
from .qt_compat import Qt, QtCore as C, QtGui as G, QtWidgets as W
from .setup_widgets import WorkspaceDialog, action, box, group, label, rule
from .studio import decorate


def _elastic(item):
    item.setSizePolicy(W.QSizePolicy.Ignored,W.QSizePolicy.Preferred)
    return item


def _xyz(values):
    return "    ".join((f"{v:,.4f}".rstrip("0").rstrip(".") or "0") for v in values)+" mm"


def _pair_name(key):
    group,target=key.split("-")
    return f"{group.title()} / {target}"


def _status(row):
    if row["result"]:
        return row["result"]["status"].capitalize()
    return row["state"].capitalize()


def _metric(row):
    if not row["result"]:
        return row["reason"]
    r=row["result"]
    at=f' at {r["fraction"]:.2%}'.replace(".00%","%")
    if r["status"]=="overlap":
        return f'{volume_text(r["volume"])} mm³ shared'+at
    if r["status"]=="separated":
        return f'{r["gap"]:,.4g} mm'+at
    return (f'Within {r["band_mm"]:,.4g} mm band'+at if r["gap"]<=r["band_mm"]
            else "Interval unresolved"+at)


class TranslationDialog(WorkspaceDialog):
    """View-local exclusions and layer controls. Always return to the complete study."""
    scale=10000

    def __init__(self,panel):
        super().__init__(panel.sim.host)
        self.panel=panel
        self.source=panel.sim.source
        self.fixture=panel.sim.fixture.body
        self.request=panel.request
        self.data=panel.data
        self.revision=panel.serial
        self.review=translation_review.Review(*self._inputs())
        self.report=self.review.report(self.request)
        self.pair=panel.selected
        self.setWindowTitle("Setup review")
        host=panel.sim.host
        self.resize(min(1410,host.width()-24),min(885,host.height()-32))
        col=box(self,spacing=0)
        self._header(col)
        row=box(horizontal=True,spacing=0)
        center=box(spacing=0)
        self.view=PoseView()
        center.addWidget(self.view,1)
        self.view.bind(self.source,self.fixture,panel.sim.fixture.offset)
        self.view.set_motion(self.data["moving"],self.data["start"],self.data["end"])
        self._transport(center)
        row.addLayout(center,1)
        self.divider=rule(True)
        row.addWidget(self.divider)
        self._inspector(row)
        col.addLayout(row,1)
        self._footer(col)
        self._adapt()
        self._pairs()
        self.pairs.setFocus()
        C.QTimer.singleShot(0,self.context_view)

    def _inputs(self):
        p=self.panel
        if (p.serial!=self.revision or p.request!=self.request or p.data is not self.data
                or p.sim.source is not self.source or p.sim.fixture.body is not self.fixture
                or p.busy or not p.active or not p.sim.active):
            raise ValueError("Reopen this check after recalculation.")
        return (self.source,self.fixture,p.sim.fixture.offset,p.sim.study,p.sim.current(),p.spindle,
                ("X","Z")[p.axis.currentIndex()],tuple(field.value() for field in p.offsets),
                self.request,self.data)

    def _header(self,col):
        top=W.QWidget()
        top.setObjectName("topBar")
        bar=box(top,True,(16,9,12,9),10)
        bar.addWidget(label("Create","wordmark"))
        bar.addSpacing(7)
        bar.addWidget(label("Mill    /    Setup review    /","breadcrumb"))
        self.filename=_elastic(label())
        self.filename.setToolTip(escape(self.source.name))
        bar.addWidget(self.filename,1)
        bar.addWidget(label("Virtual study","breadcrumb"))
        self.close_button=decorate(action("",self.reject,tip="Close setup review"),"close","#c8d8f3",18)
        bar.addWidget(self.close_button)
        col.addWidget(top)
        tools=W.QWidget()
        tools.setObjectName("viewBar")
        line=box(tools,True,(10,5,10,5),5)
        self.scene_button=decorate(action("Context",self.context_view,tip="Frame the part and fixture"),"setup")
        line.addWidget(self.scene_button)
        line.addWidget(rule(True))
        line.addWidget(decorate(action("Section",self.next_section,tip="Toggle a section through this pose"),"cut"))
        self.axis=W.QComboBox()
        self.axis.setAccessibleName("Section in part coordinates")
        self.axis.addItems(["Off","X ≤","X ≥","Y ≤","Y ≥","Z ≤","Z ≥"])
        self.axis.currentIndexChanged.connect(self._plane)
        line.addWidget(self.axis)
        self.level=W.QDoubleSpinBox()
        self.level.setAccessibleName("Section coordinate in millimetres")
        self.level.setDecimals(3)
        self.level.setRange(-100000000,100000000)
        self.level.setKeyboardTracking(False)
        self.level.setSuffix(" mm")
        self.level.setFixedWidth(144)
        self.level.valueChanged.connect(self._cut)
        self.level.hide()
        line.addWidget(self.level)
        self.slice_note=_elastic(label("","muted"))
        line.addWidget(self.slice_note,1)
        self.layers_button=action("Review",lambda:self.show_panel(0))
        self.evidence_button=action("Inputs",lambda:self.show_panel(1))
        self.matrix_button=action("All pairs",lambda:self.show_panel(2))
        self.page_group=group([self.layers_button,self.evidence_button,self.matrix_button])
        self.layers_button.setChecked(True)
        for button in self.page_group.buttons():
            line.addWidget(button)
        line.addWidget(rule(True))
        self.inspect_button=decorate(action("",self._toggle,tip="Show setup inspector"),"inspector")
        self.inspect_button.setCheckable(True)
        self.inspect_button.setChecked(True)
        self.inspect_button.setShortcut("Ctrl+Alt+I")
        line.addWidget(self.inspect_button)
        col.addWidget(tools)

    def _transport(self,col):
        dock=W.QWidget()
        dock.setObjectName("playback")
        strip=box(dock,margins=(14,8,14,10),spacing=5)
        header=box(horizontal=True)
        self.motion_label=_elastic(label("","heading"))
        self.position=label("","badge")
        header.addWidget(self.motion_label,1)
        header.addWidget(self.position)
        strip.addLayout(header)
        line=box(horizontal=True,spacing=6)
        self.previous=action("‹",lambda:self.advance(-1),"openingStep","Previous measured pose")
        self.next=action("›",lambda:self.advance(1),"openingStep","Next measured pose")
        self.slider=W.QSlider(Qt.Horizontal)
        self.slider.setAccessibleName("Pose along the illustrative translation")
        self.slider.setRange(0,self.scale)
        self.slider.setPageStep(1000)
        self.slider.setSingleStep(100)
        self.slider.valueChanged.connect(self.seek)
        for button in (self.previous,self.next):
            button.setFixedWidth(34)
            line.addWidget(button)
        line.addWidget(self.slider,1)
        self.focus_label=label("","muted")
        line.addWidget(self.focus_label)
        strip.addLayout(line)
        col.addWidget(dock)

    def _inspector(self,row):
        self.inspector=W.QStackedWidget()
        row.addWidget(self.inspector)
        def page():
            scroll=W.QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            inner=W.QWidget()
            scroll.setWidget(inner)
            self.inspector.addWidget(scroll)
            return box(inner,margins=(16,14,16,14),spacing=7)
        col=page()
        col.addWidget(label("Setup review","big"))
        col.addWidget(rule())
        line=box(horizontal=True)
        line.addWidget(label("GEOMETRY","eyebrow"),1)
        self.all_layers=action("Show all",self.show_all)
        line.addWidget(self.all_layers)
        col.addLayout(line)
        self.layers={}
        for key,caption,info in (
                ("part","Part","Imported"),("fixture","Fixture","Imported"),
                ("holder","Holder","Library"),("spindle","Spindle","Imported"),
                ("witness","Measurement","Solver"),("trace","Translation","Illustrative"),
                ("stock","Stock","Missing"),("machine","Machine","Unverified")):
            line=box(horizontal=True)
            switch=W.QCheckBox(caption)
            switch.setAccessibleName(caption+" layer")
            exists=key in LAYERS and (key!="spindle" or bool(self.panel.spindle))
            if key=="spindle" and not exists:
                info="Missing"
            switch.setEnabled(exists)
            switch.setChecked(exists)
            switch.toggled.connect(self._layers)
            self.layers[key]=switch
            line.addWidget(switch,1)
            line.addWidget(label(info,"muted" if exists else "warning"))
            col.addLayout(line)
        col.addSpacing(3)
        col.addWidget(rule())
        col.addWidget(label("SELECTED PAIR","eyebrow"))
        self.pairs=W.QComboBox()
        self.pairs.setAccessibleName("Pair to inspect")
        self.pairs.setMinimumContentsLength(9)
        self.pairs.setSizeAdjustPolicy(W.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.pairs.currentIndexChanged.connect(self._pick)
        col.addWidget(self.pairs)
        self.state=label("","heading",True)
        self.measure=label("","",True)
        self.limit=label("","muted",True)
        col.addWidget(self.state)
        col.addWidget(self.measure)
        col.addWidget(self.limit)
        self.jump=action("Show pose",self.locate,"main","Return to the exact measured pose")
        col.addWidget(self.jump)
        self.exclude_button=action("Exclude from review…",self.exclude,"line")
        col.addWidget(self.exclude_button)
        self.editor=W.QWidget()
        controls=box(self.editor)
        self.reason=W.QLineEdit()
        self.reason.setMaxLength(240)
        self.reason.setPlaceholderText("Reason for exclusion")
        self.reason.setAccessibleName("Reason for excluding this pair")
        self.reason.textChanged.connect(self._check_reason)
        self.reason.returnPressed.connect(self._apply)
        controls.addWidget(self.reason)
        line=box(horizontal=True)
        self.cancel=action("Cancel",self.cancel_edit)
        self.apply_button=action("Exclude pair",self._apply,"line")
        line.addWidget(self.cancel)
        line.addWidget(self.apply_button)
        controls.addLayout(line)
        controls.addWidget(label("Applies here until the review closes. The original stays intact.","muted",True))
        self.editor.hide()
        col.addWidget(self.editor)
        col.addStretch()
        self._evidence(page())
        self.matrix=page()
        self.matrix.addWidget(label("All pairs","big"))
        self.matrix.addWidget(label("Checked, missing or excluded in this review.","muted",True))
        self.matrix_rows={}
        for key in translation_review.PAIRS:
            b=action("",lambda k=key:self.go(k),"line")
            self.matrix_rows[key]=b
            self.matrix.addWidget(b)
        self.matrix.addWidget(label("Closing the review restores all pairs. Visibility never changes the results.",
                                    "muted",True))
        self.matrix.addStretch()

    def _evidence(self,col):
        facts=self.report["evidence"]
        col.addWidget(label("Setup inputs","big"))
        def item(caption,text,style=""):
            col.addWidget(label(caption,"muted",True))
            note=label(text,style,True)
            note.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
            col.addWidget(note)
        for key,model in (("part",self.source),("fixture",self.fixture)):
            body=facts[key]
            col.addWidget(rule())
            item(key.title()+"    ·    imported",model.name,"heading")
            item("Bounds along X, Y, Z",_xyz(body["size_mm"]))
            item("STEP    ·    SHA-256",body["sha256"])
        col.addWidget(rule())
        item("Frame",facts["source_frame"]+"    ·    mm")
        item("Fixture center offset    ·    virtual",_xyz(facts["placement_mm"]))
        item("Holder offsets    ·    virtual",_xyz(facts["offsets_mm"]))
        item("Translation    ·    fixed orientation",facts["axis"]+" axis")
        item("Start",_xyz(facts["start_mm"]))
        item("End",_xyz(facts["end_mm"]))
        col.addWidget(rule())
        tool=facts["tool"]
        item("Fusion holder    ·    library",f'Row {tool["row"]}    ·    {len(tool["segments_mm"])} segments')
        item("Tool ID",tool["guid"])
        item("Library    ·    SHA-256",tool["library"])
        spindle=facts["spindle"]
        if spindle:
            item("Spindle    ·    imported",self.panel.spindle.name)
            item("Solids",", ".join(str(i) for i in spindle["solids"]))
            item("Axis    ·    "+("entered" if spindle["declared"] else "assumed"),spindle["axis"])
            if spindle["datum_mm"] is not None:
                item("Datum    ·    entered",_xyz(spindle["datum_mm"]))
            item("STEP    ·    SHA-256",spindle["sha256"])
        else:
            item("Spindle","No geometry supplied.","warning")
        col.addWidget(rule())
        col.addWidget(label("Missing evidence","heading"))
        for key,reason in facts["missing"].items():
            item(key.replace("_"," ").title(),reason)
        item("Request    ·    SHA-256",self.report["request_id"])
        col.addStretch()

    def _footer(self,col):
        footer=W.QWidget()
        footer.setObjectName("statusBar")
        line=box(footer,True,(14,6,14,6),10)
        self.counts=_elastic(label("","muted"))
        line.addWidget(self.counts,1)
        line.addWidget(label("Machine registration unverified","warning"))
        col.addWidget(footer)

    def _adapt(self):
        self.inspector.setFixedWidth(288 if self.width()<1100 else 313)
        self.filename.setText(self.filename.fontMetrics().elidedText(self.source.name,Qt.ElideMiddle,
                                                                    max(70,self.width()-540)))

    def resizeEvent(self,event):
        super().resizeEvent(event)
        if hasattr(self,"inspector"):
            self._adapt()

    def show_panel(self,index):
        self.inspector.setCurrentIndex(index)
        self.inspect_button.setChecked(True)
        (self.layers_button,self.evidence_button,self.matrix_button)[index].setChecked(True)
        self._toggle()

    def _toggle(self):
        visible=self.inspect_button.isChecked()
        self.inspector.setVisible(visible)
        self.divider.setVisible(visible)

    def _layers(self,*_):
        active={k for k,c in self.layers.items() if c.isEnabled() and c.isChecked()}
        self.view.visible_layers(active)
        self.all_layers.setEnabled(any(c.isEnabled() and not c.isChecked() for c in self.layers.values()))
        self._notice()

    def show_all(self):
        for key,check in self.layers.items():
            with C.QSignalBlocker(check):
                if check.isEnabled():
                    check.setChecked(True)
        self._layers()

    def _notice(self):
        if self.axis.currentIndex():
            self.slice_note.setText("Section of display meshes   ·   Trace hidden")
        else:
            self.slice_note.setText("Drag to orbit   ·   Shift-drag to pan")
        self.slice_note.setToolTip(self.slice_note.text())

    def next_section(self):
        self.axis.setCurrentIndex(0 if self.axis.currentIndex() else 5)

    def _plane(self,index):
        self.level.setVisible(index>0)
        if index:
            axis=(index-1)//2
            points=self.view._shared or self.view._closest
            center=_middle(_extent(points)) if points else _middle(self.view.part.bounds)
            with C.QSignalBlocker(self.level):
                self.level.setValue(center[axis])
        self._cut()

    def _cut(self,*_):
        i=self.axis.currentIndex()
        self.view.section(((i-1)//2,self.level.value(),1 if i%2 else -1) if i else None)
        trace=self.layers["trace"]
        trace.setEnabled(not i)
        self._layers()

    def _pairs(self):
        pairs=self.report["pairs"]
        with C.QSignalBlocker(self.pairs):
            self.pairs.clear()
            for key,row in pairs.items():
                name=_pair_name(key)
                self.pairs.addItem(name,key)
                b=self.matrix_rows[key]
                text=f"{name}    ·    {_status(row)}"
                b.setText(text)
                b.setAccessibleName(text)
                b.setToolTip(escape(_metric(row)))
                status=_status(row)
                b.setStyleSheet("color:#ac3215" if status=="Overlap" else
                                "color:#86500f" if status!="Separated" else "")
            self.pairs.setCurrentIndex(self.pairs.findData(self.pair))
        n=self.report["counts"]
        self.counts.setText(f'{len(self.report["findings"])} overlaps    ·    {n["checked"]} checked'
                            f'    ·    {n["excluded"]} excluded    ·    {n["missing"]} missing'
                            +(f'    ·    {n["unassessed"]} unassessed' if n["unassessed"] else ""))
        self._pick()

    def go(self,key):
        self.show_panel(0)
        index=self.pairs.findData(key)
        if index<0:
            return
        if index==self.pairs.currentIndex():
            self.locate()
        else:
            self.pairs.setCurrentIndex(index)
        self.pairs.setFocus()

    def _pick(self,*_):
        self.pair=self.pairs.currentData()
        row=self.report["pairs"][self.pair]
        r=row["result"]
        status=_status(row)
        self.cancel_edit()
        self.jump.setVisible(bool(r))
        self.exclude_button.setVisible(bool(r) or row["state"]=="excluded")
        self.exclude_button.setText("Restore pair" if row["state"]=="excluded" else "Exclude from review…")
        self.exclude_button.setAccessibleName(self.exclude_button.text())
        info=_metric(row)
        if r:
            component,target=self.pair.split("-")
            raw=self.data["results"][self.pair]
            self.view.set_witness(component,r["fraction"],raw["common"],raw["points"],
                                  target=target,kind=r["status"])
            if r["status"]=="overlap":
                limit="First contact is unknown."
                if not raw["common"]:
                    limit+=" Shared mesh unavailable."
            elif r["status"]=="separated":
                limit=f'Lower bound {r["lower_bound"]:.5g} mm. Exact minimum unknown.'
            else:
                limit="Full separation could not be verified."
            if component=="spindle":
                ids=self.report["evidence"]["spindle"]["solids"]
                limit=f'Spindle solid {ids[r["component"]-1]}. '+limit
            self.locate()
        else:
            self.view.set_witness(None,0.)
            limit="Unevaluated in this review." if row["state"]=="excluded" else "No result for this pair."
        color=("#ab3118" if r and r["status"]=="overlap" else
               "#273c5c" if r and r["status"]=="separated" else "#8a4b0b")
        self.state.setStyleSheet("color:"+color)
        self.state.setText(status)
        self.measure.setText(info)
        self.limit.setText(limit)
        witness=self.layers["witness"]
        witness.setEnabled(bool(r and (self.view._shared or self.view._closest)))
        self._layers()
        if r and self.axis.currentIndex():
            self._plane(self.axis.currentIndex())
        self._pose_label()

    def _pose_label(self):
        t=self.view.fraction
        self.position.setText(f"{t:.2%}".replace(".00%","%"))
        self.motion_label.setText(f'{_pair_name(self.pair)}    ·    {dist(self.data["start"],self.data["end"]):g} mm translation')
        self.focus_label.setText("At measurement" if self.view.witness and t==self.view.witness.fraction
                                 else "Illustrative pose")
        fractions=[self._time(k) for k in self.report["pairs"] if self._time(k) is not None]
        self.previous.setEnabled(any(f<t for f in fractions))
        self.next.setEnabled(any(f>t for f in fractions))

    def _time(self,key):
        result=self.report["pairs"][key]["result"]
        return result["fraction"] if result else None

    def advance(self,direction):
        t=self.view.fraction
        choices=[(direction*(self._time(k)-t),k) for k in self.report["pairs"]
                 if self._time(k) is not None and (self._time(k)-t)*direction>0]
        if choices:
            self.go(min(choices)[1])

    def seek(self,value):
        self.view.set_fraction(value/self.scale)
        self._pose_label()

    def locate(self):
        t=self._time(self.pair)
        if t is not None:
            with C.QSignalBlocker(self.slider):
                self.slider.setValue(round(t*self.scale))
            self.view.set_fraction(t)
            self._pose_label()

    def context_view(self):
        self.view.focus_scene("holder")

    def cancel_edit(self):
        self.editor.hide()
        self.reason.clear()
        self.exclude_button.setEnabled(True)
        self.inspector.widget(0).verticalScrollBar().setValue(0)

    def _check_reason(self,*_):
        reason=self.reason.text()
        self.apply_button.setEnabled(bool(reason.strip()) and reason==reason.strip() and reason.isprintable())

    def exclude(self):
        if self.report["pairs"][self.pair]["state"]=="excluded":
            self._replace(None)
            return
        self._check_reason()
        self.exclude_button.setEnabled(False)
        self.editor.show()
        self.reason.setFocus()
        C.QTimer.singleShot(0,lambda:self.inspector.widget(0).ensureWidgetVisible(self.apply_button))

    def _apply(self):
        if self.apply_button.isEnabled() and self.editor.isVisible():
            self._replace(self.reason.text())

    def _replace(self,reason):
        try:
            self.review.verify(*self._inputs())
            self.report=self.review.edit(self.request,self.report["revision"],self.pair,reason)
        except ValueError as exc:
            self.panel.detail.setText(str(exc))
            self.reject()
            return
        self._pairs()
        self.pairs.setFocus()

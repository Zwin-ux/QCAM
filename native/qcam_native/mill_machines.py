"""Catalog entries stay distinct from verified, orbitable machine definitions."""
from pathlib import Path
from qcam_core import mill_machine as machine
from .mill_controls import elastic, toggle
from .mill_diagram import Diagram, VIEWS
from .camera_controls import camera_strip, sync_projection
from .mill_player import combo
from .qt_compat import Qt, QtCore as C, QtGui as G, QtWidgets as W
from .setup_widgets import action, box, label, rule
from .studio import decorate


def number(value):
    return "—" if value is None else f"{value:,.5f}".rstrip("0").rstrip(".")


def xyz(vector):
    return "  /  ".join(number(0. if abs(v)<.000005 else v) for v in vector)


def span(axis):
    if axis is None:
        return "Absent"
    if axis.low is None or axis.high is None:
        return "Open range"
    return number(axis.high-axis.low) + axis.unit


def branch(names):
    return "  →  ".join(names) or "Fixed"


def changes(ref, target):
    """Report simultaneous differences separately. Only compare definition data."""
    before, after = ({a.name:a for a in definition.axes} for definition in (ref,target))
    for key in sorted(set(before)|set(after)):
        a,b = before.get(key),after.get(key)
        if span(a)!=span(b):
            yield f"{key} span   {span(a)} → {span(b)}"
        if not a or not b:
            continue
        if (a.low,a.high)!=(b.low,b.high):
            def interval(joint):
                return f"{number(joint.low)} to {number(joint.high)}{joint.unit}"
            yield f"{key} limits   {interval(a)} → {interval(b)}"
        if a.link!=b.link:
            yield f"{key} branch   {a.link.title()} → {b.link.title()}"
        if a.kind!=b.kind:
            yield f"{key} type   {a.kind} → {b.kind}"
        if xyz(a.direction)!=xyz(b.direction):
            yield f"{key} direction   {xyz(a.direction)} → {xyz(b.direction)}"
        aa,bb = (xyz(j.pivot) if j.pivot else "—" for j in (a,b))
        if aa!=bb:
            yield f"{key} pivot in mm   {aa} → {bb}"
    for key in ("head","table"):
        a,b = getattr(ref,key),getattr(target,key)
        if a.chain!=b.chain:
            yield f"{key.title()} chain   {branch(a.chain)} → {branch(b.chain)}"
        for field,title in (("origin","position in mm"),("x","X direction"),("z","Z direction")):
            aa,bb = xyz(getattr(a,field)),xyz(getattr(b,field))
            if aa!=bb:
                yield f"{key.title()} {title}   {aa} → {bb}"


class ModelRow(W.QStyledItemDelegate):
    def sizeHint(self,option,index):
        return C.QSize(120,max(53,option.fontMetrics.height()*2+14))

    def paint(self,p,option,index):
        p.save()
        selected = option.state & W.QStyle.State_Selected
        rect = option.rect
        if selected:
            p.fillRect(rect,G.QColor("#dceaff"))
            p.fillRect(rect.adjusted(0,0,-rect.width()+3,0),G.QColor("#295cce"))
        elif option.state & W.QStyle.State_MouseOver:
            p.fillRect(rect,G.QColor("#edf3fa"))
        title,detail = index.data().split("\n",1)
        font = G.QFont(option.font)
        font.setBold(True)
        p.setFont(font)
        p.setPen(G.QColor("#143251"))
        left = rect.left()+13
        h = p.fontMetrics().height()
        width = max(10,rect.width()-22)
        p.drawText(C.QRect(left,rect.center().y()-h-1,width,h),Qt.AlignVCenter|Qt.AlignLeft,
                   p.fontMetrics().elidedText(title,Qt.ElideRight,width))
        font.setBold(False)
        p.setFont(font)
        p.setPen(G.QColor("#446480"))
        p.drawText(C.QRect(left,rect.center().y()+2,width,h),Qt.AlignVCenter|Qt.AlignLeft,
                   p.fontMetrics().elidedText(detail,Qt.ElideMiddle,width))
        p.restore()


class Machines(W.QWidget):
    def __init__(self, show_models=None):
        super().__init__()
        self.rows = self.filtered = ()
        self.local = {}
        self.issues = set()
        self.model = self.definition = self.axis = self.reference = None
        self.values = {}
        self.poses = {}
        self.folder = None
        self._ui(show_models)

    def _ui(self, show_models):
        col = box(self,spacing=0)
        top = box(horizontal=True,margins=(14,8,14,8))
        self.search = W.QLineEdit()
        self.search.setPlaceholderText("Vendor, model or file…")
        self.search.setAccessibleName("Filter machine references by name, file or digest")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.filter)
        top.addWidget(self.search,2)
        self.count = combo("Axis count",[("All axes",0),("3 axes",3),("4 axes",4),("5 axes",5)])
        self.count.currentIndexChanged.connect(self.filter)
        top.addWidget(self.count)
        self.only = toggle("On this Mac",self.filter,True,"Show only definitions with verified local files")
        top.addWidget(self.only)
        self.status = elastic(label("No reference folder", "muted"))
        top.addWidget(self.status,2)
        self.models = action("3D models", show_models or (lambda:None), "line",
                             "Inspect the independent LinuxCNC mill and router assemblies")
        self.models.setVisible(show_models is not None)
        top.addWidget(self.models)
        self.load = decorate(action("Open folder…",self.choose,"line","Open a folder with machines.json and definitions"),"open")
        top.addWidget(self.load)
        col.addLayout(top)
        col.addWidget(rule())
        body = box(horizontal=True,spacing=0)
        self.list = W.QListWidget()
        self.list.setAccessibleName("Machine references")
        self.list.setItemDelegate(ModelRow(self.list))
        self.list.setUniformItemSizes(True)
        self.list.setMouseTracking(True)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.currentRowChanged.connect(self.select)
        body.addWidget(self.list)
        body.addWidget(rule(True))
        center = box(spacing=0)
        head = box(horizontal=True,margins=(13,9,10,8))
        self.title = elastic(label("Machine references","heading"))
        self.pin = toggle("Pin for comparison", self.compare, False)
        self.pin.setEnabled(False)
        head.addWidget(self.title,1)
        head.addWidget(self.pin)
        center.addLayout(head)
        self.note = elastic(label("Open the folder containing the public machine index.","muted"))
        sub = box(horizontal=True,margins=(13,0,10,9))
        sub.addWidget(self.note,1)
        center.addLayout(sub)
        center.addWidget(rule())
        self.tools = W.QWidget()
        self.tools.setObjectName("viewBar")
        nav = box(self.tools,True,(10,5,10,5),2)
        self.diagram = Diagram()
        self.cameras = camera_strip(nav, self.diagram.camera,
                                    fit_tip="Fit diagram without rotating   Home", fit_text="Fit")
        self.diagram.orientation_changed.connect(self._orientation)
        for button in self.cameras.values():
            button.clicked.connect(lambda _: self.diagram.setFocus())
        nav.addStretch()
        center.addWidget(self.tools)
        self.diagram.step.connect(self.step)
        center.addWidget(self.diagram,1)
        self.controls = W.QWidget()
        controls = box(self.controls,margins=(14,8,14,10),spacing=6)
        self.positions = label("", "muted", True)
        self.positions.setAccessibleName("All displayed displacements")
        self.positions.setTextInteractionFlags(Qt.TextSelectableByMouse|Qt.TextSelectableByKeyboard)
        controls.addWidget(self.positions)
        row = box(horizontal=True)
        self.axis_name = combo("Axis to illustrate",[])
        self.axis_name.currentIndexChanged.connect(self.joint)
        self.value = W.QDoubleSpinBox()
        self.value.setDecimals(3)
        self.value.setKeyboardTracking(False)
        self.value.setAccessibleName("Illustrative axis displacement")
        self.value.valueChanged.connect(self.changed)
        row.addWidget(self.axis_name,1)
        row.addWidget(self.value)
        self.reset = action("Reset axes",self.home,"line")
        row.addWidget(self.reset)
        controls.addLayout(row)
        row = box(horizontal=True)
        self.low = label("","muted")
        self.high = label("","muted")
        self.range = W.QSlider(Qt.Horizontal)
        self.range.setRange(0,10000)
        self.range.setAccessibleName("Position in diagram only")
        self.range.valueChanged.connect(self.scrub)
        row.addWidget(self.low)
        row.addWidget(self.range,1)
        row.addWidget(self.high)
        controls.addLayout(row)
        center.addWidget(self.controls)
        body.addLayout(center,1)
        body.addWidget(rule(True))
        self.inspector = W.QScrollArea()
        self.inspector.setWidgetResizable(True)
        self.inspector.setFrameShape(W.QFrame.NoFrame)
        self.inspector.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll = W.QWidget()
        self.inspector.setWidget(scroll)
        side = box(scroll,margins=(15,15,15,14),spacing=9)
        self.source = label("Reference only","eyebrow",True)
        side.addWidget(self.source)
        self.branch = label("","heading",True)
        side.addWidget(self.branch)
        self.chain = label("","muted",True)
        side.addWidget(self.chain)
        self.ranges = label("","",True)
        self.ranges.setTextInteractionFlags(Qt.TextSelectableByMouse|Qt.TextSelectableByKeyboard)
        side.addWidget(self.ranges)
        side.addWidget(rule())
        self.selected = label("","heading",True)
        self.description = label("","muted",True)
        self.difference = label("","result",True)
        for field in (self.selected,self.description,self.difference):
            field.setTextInteractionFlags(Qt.TextSelectableByMouse|Qt.TextSelectableByKeyboard)
            side.addWidget(field)
        side.addStretch()
        side.addWidget(label("Diagram positions are independent of the program. No machine, fixture or tool registration.",
                             "muted",True))
        body.addWidget(self.inspector)
        col.addLayout(body,1)
        self.select(-1)
        self._widths()

    def _orientation(self):
        sync_projection(self.cameras, VIEWS, self.diagram.yaw, self.diagram.pitch)

    def _widths(self):
        self.list.setFixedWidth(max(190,min(316,int(self.width()*.233))))
        self.inspector.setFixedWidth(max(221,min(304,int(self.width()*.232))))

    def resizeEvent(self,event):
        self._widths()
        super().resizeEvent(event)

    def choose(self):
        folder = W.QFileDialog.getExistingDirectory(self,"Machine reference folder")
        if folder:
            self.load_folder(Path(folder))

    def load_folder(self, folder):
        try:
            rows,local,issues = machine.directory(folder)
        except (OSError,ValueError) as exc:
            self.status.setText("Folder unavailable. Previous references kept." if self.rows else
                                "Select a folder with the verified machines.json.")
            self.status.setToolTip(str(exc))
            return False
        self._remember()
        self.rows,self.local,self.issues = rows,local,issues
        self.folder = folder
        self.model = self.definition = self.reference = None
        self.only.setChecked(bool(local))
        with C.QSignalBlocker(self.search),C.QSignalBlocker(self.count):
            self.search.clear()
            self.count.setCurrentIndex(0)
        self.filter()
        self.select_file("haas vf-2.mch")
        return True

    def select_file(self,filename):
        for i,entry in enumerate(self.filtered):
            if entry.filename==filename:
                self.list.setCurrentRow(i)
                return True
        return False

    def filter(self):
        results = [item for item in self.rows if item.matches(self.search.text(),self.count.currentData())
                   and (not self.only.isChecked() or item.digest in self.local)]
        self.filtered = tuple(results)
        width = str(len(self.rows))
        info = f"{len(results):,} / {width} entries    ·    {len(self.local)} definitions"
        if self.issues:
            info += f"   ·   {len(self.issues)} rejected"
        self.status.setText(info)
        self.status.setToolTip(info)
        selected = -1
        names = set()
        variants = set()
        for item in self.rows:
            if item.title in names:
                variants.add(item.title)
            names.add(item.title)
        with C.QSignalBlocker(self.list):
            self.list.clear()
            for i,item in enumerate(results):
                if item is self.model:
                    selected=i
                if item.title in variants:
                    hint = item.filename.removesuffix(".mch")
                else:
                    hint = "Definition" if item.digest in self.local else "Catalog"
                detail = f"{len(item.axes)} axes   ·   {hint}"
                row = W.QListWidgetItem(item.title+"\n"+detail)
                row.setToolTip(item.filename+"\n"+item.digest)
                self.list.addItem(row)
            self.list.setCurrentRow(max(0,selected) if results else -1)
        # Updating a search should preserve the pose if the same row remains selected.
        if selected < 0 or not self.model:
            self.select(self.list.currentRow())

    def _remember(self):
        if self.definition and self.axis and self.model:
            diagram = self.diagram
            self.poses[self.model.digest] = (dict(self.values),self.axis.name,
                                            diagram.yaw,diagram.pitch,diagram.zoom)

    def select(self,index):
        self._remember()
        item = self.filtered[index] if 0<=index<len(self.filtered) else None
        self.model = item
        d = self.definition = self.local.get(item.digest) if item else None
        self.axis = None
        self.values = {}
        self.positions.clear()
        self.controls.setVisible(bool(d))
        self.tools.setVisible(bool(d))
        self.pin.setEnabled(bool(d or self.reference))
        self.pin.setChecked(bool(self.reference))
        self.pin.setText("Clear comparison" if self.reference else "Pin for comparison")
        for field in (self.branch,self.chain,self.selected,self.description,self.ranges,self.difference):
            field.clear()
        if not item:
            self.title.setText("Machine references")
            self.note.setText("Search vendor names, models, filenames and fingerprints.")
            message = ("No matches. Clear the filter or show the full index." if self.rows else
                       "Choose the folder with the published machine index and local .mch files.")
            self.diagram.bind(None,message)
            self.source.setText("REFERENCE ONLY")
            return
        self.title.setText(item.title)
        self.title.setToolTip(item.title)
        self.note.setText(f"{item.filename}    ·    v{item.version}    ·    {item.digest[:12]}")
        self.note.setToolTip(item.filename+"\nSHA-256 "+item.digest)
        self.source.setText("LOCAL DEFINITION" if d else "CATALOG ENTRY")
        self.branch.setText(f"{len(item.axes)} axes")
        for_head,for_table = (d.head.chain,d.table.chain) if d else (item.names("head"),item.names("table"))
        self.chain.setText(f"Head     {branch(for_head)}\nTable     {branch(for_table)}" if d else
                           f"Head     {', '.join(for_head) or '—'}\nTable     {', '.join(for_table) or '—'}")
        axes = d.axes if d else item.axes
        self.ranges.setText("\n".join(f"{a.name}     {number(a.low)}  to  {number(a.high)}{a.unit}"
                                     if None not in (a.low,a.high) else f"{a.name}     No finite bounds"
                                     for a in axes))
        if not d:
            issue = ("The local definition failed its identity or kinematics check."
                     if item.digest in self.issues else "No verified local definition for this entry.")
            self.diagram.bind(None,issue+"\n\nAdd the matching file to the index folder and reopen it.")
            self.selected.setText("Catalog values only")
            self.description.setText("The index omits units, attachment points and axis directions. "
                                     "No diagram or range comparison is available.")
            return
        self.diagram.bind(d,"")
        prior = self.poses.get(item.digest)
        self.values = dict(prior[0]) if prior else {axis.name:0. for axis in axes}
        if prior:
            self.diagram.restore_camera(*prior[2:])
        with C.QSignalBlocker(self.axis_name):
            self.axis_name.clear()
            for a in axes:
                self.axis_name.addItem(f"{a.name}   ·   {a.link.title()}",a.name)
            rotary = next((a for a in axes if a.kind=="rotary"),None)
            key = prior[1] if prior else rotary.name if rotary else "Y"
            self.axis_name.setCurrentIndex(max(0,self.axis_name.findData(key)))
        self.joint()
        self.compare_text()

    def joint(self):
        if not self.definition or self.axis_name.currentIndex()<0:
            return
        axis = self.axis = self.definition.joint(self.axis_name.currentData())
        lo,hi = axis.window
        if None in (lo,hi) or lo>=hi or not lo<=0<=hi:
            self.diagram.bind(None,"No bounded displacement diagram for this reference.")
            self.controls.setVisible(False)
            self.tools.hide()
            return
        self.low.setText(number(lo)+axis.unit)
        self.high.setText(number(hi)+axis.unit)
        with C.QSignalBlocker(self.value):
            self.value.setRange(lo,hi)
            self.value.setSuffix(axis.unit)
            self.value.setValue(self.values[axis.name])
        self.selected.setText(axis.name + "   ·   "+axis.kind.capitalize()+" "+axis.link)
        self.changed(self.values[axis.name])

    def changed(self, value):
        if not self.axis:
            return
        axis = self.axis
        lo,hi = axis.window
        value = max(lo,min(hi,value))
        self.values[axis.name]=value
        self.positions.setText("     ·     ".join(
            f"{a.name} {number(self.values[a.name])}{a.unit}" for a in self.definition.axes))
        with C.QSignalBlocker(self.range):
            self.range.setValue(round((value-lo)/(hi-lo)*10000))
        self.diagram.set_axis(axis.name,self.values)
        active = self.diagram.frames[axis.link]
        details = ["Direction   "+xyz(axis.direction)]
        if axis.pivot:
            details.append("Center in mm\n"+xyz(axis.pivot))
        if None in (axis.low,axis.high):
            details.append("The slider illustrates one turn. No finite limits are listed.")
        details.append("Attachment in mm\n"+xyz(active.origin))
        self.description.setText("\n".join(details))
        self.range.setAccessibleDescription(f"{axis.name} diagram {number(value)}{axis.unit}")

    def scrub(self, tick):
        if self.axis:
            lo,hi = self.axis.window
            self.value.setValue(lo+(hi-lo)*tick/10000)

    def step(self, delta):
        if self.axis:
            self.value.setValue(self.value.value()+delta*self.value.singleStep())

    def home(self):
        self.values = dict.fromkeys(self.values,0.)
        self.joint()
        self.diagram.camera("Fit")

    def compare(self):
        self.reference = self.definition if self.pin.isChecked() else None
        self.pin.setText("Clear comparison" if self.reference else "Pin for comparison")
        self.compare_text()

    def compare_text(self):
        d,ref = self.definition,self.reference
        self.difference.clear()
        if not d or not ref:
            return
        lines=["Pinned   "+ref.item.filename.removesuffix(".mch")]
        if ref.item.digest==d.item.digest:
            lines.append("Select another local definition to compare.")
        else:
            lines.extend(changes(ref,d))
            if len(lines)==1:
                lines.append("No difference at the displayed precision.")
        self.difference.setText("\n".join(lines))

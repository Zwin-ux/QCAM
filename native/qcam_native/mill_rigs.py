"""Source geometry, independent of every program, setup and vendor catalog."""
from math import degrees, radians, hypot
from pathlib import Path
from qcam_core import mill_rig as rig
from .fixture_view import _corners, _extent, Point, Color
from .part_viewport import _surface
from .instruments import ViewCube, axis_triad, leader, stage, footprint, projection_key
from .mill_controls import elastic, toggle
from .mill_scene import AssemblyView
from .qt_compat import Qt, QtCore as C, QtGui as G, QtWidgets as W
from .setup_widgets import WorkspaceDialog, action, box, label, rule
from .studio import decorate
from .design import ASSEMBLY_BREAK, MACHINE
from .camera_controls import camera_strip, sync_projection


CAMERAS = {"Iso":(142.,22.),"XY":(0.,90.),"XZ":(0.,0.),"YZ":(90.,0.)}
OPPOSITE = {"Bottom":(0.,-90.),"Back":(180.,0.),"Left":(-90.,0.)}
PIGMENT = {
    "base": (177,182,193), "saddle": (119,130,142), "table": (210,216,226),
    "head": (69,110,171), "arm": (215,215,219), "carousel": (199,162,116),
    "rangka": (140,153,169), "bed": (213,217,224), "atc": (185,146,97),
    "gantri": (67,113,175), "headz": (209,217,225),
}

# Only geometry review uses dark chrome. Keep the widgets, focus behavior and
# hit targets identical to the paper and material workspaces.
DARK = MACHINE.style("""
QWidget#rig, QWidget#partsDock{background:#181c22}
QWidget#axisTray{background:#20242b;border-top:1px solid #424953}
QWidget#rig QLabel{color:#f6f7f9}
QWidget#rig QLabel#muted,QWidget#rig QLabel#eyebrow{color:#b5bdca}
QWidget#rig QLabel#result{color:#ffab59}
QWidget#rig QLabel#warning{color:#f8d6b0;font-weight:500}
QWidget#rig QLabel#big{font-size:18px;font-weight:600}
QWidget#rig QFrame#rule{background:#3b434f;border:0}
QWidget#rig QListWidget{color:#ecf1f6;border:1px solid transparent;background:#181c22;outline:none}
QWidget#rig QListWidget::item{padding:1px 4px;height:39px;border:0;border-left:3px solid transparent;border-radius:2px}
QWidget#rig QListWidget::item:selected{color:white;background:$checked;border-left-color:$primary;font-weight:600}
QWidget#rig QListWidget::item:hover:!selected{background:#303744}
QWidget#rig QComboBox,QWidget#rig QAbstractSpinBox{color:#f5f7fa;border:1px solid #535c6a;background:#13181e}
QWidget#rig QComboBox{font-size:16px;font-weight:600;padding-left:9px;min-height:33px}
QWidget#rig QComboBox QAbstractItemView{color:white;background:#252b34;selection-background-color:#5e381c}
QWidget#rig QAbstractSpinBox{font-family:Menlo;font-size:13px;padding-left:3px}
QWidget#rig QAbstractSpinBox::up-button,QWidget#rig QAbstractSpinBox::down-button{background:#1f262f;width:21px}
QWidget#rig QAbstractSpinBox::up-button:hover,QWidget#rig QAbstractSpinBox::down-button:hover{background:#454d5b}
QWidget#rig QComboBox::drop-down{background:#181e26;width:22px;border-radius:3px}
QWidget#rig QPushButton,QWidget#rig QPushButton#line{background:#242933;color:#ebedf0;border:1px solid #414a58}
QWidget#rig QPushButton:checked,QWidget#rig QPushButton#line:checked{background:#674021;border-color:#d67b33;color:white}
QWidget#rig QPushButton:hover,QWidget#rig QPushButton#line:hover{background:#414955;border-color:#798698}
QWidget#rig QPushButton:focus,QWidget#rig QPushButton#line:focus,QWidget#rig QAbstractSpinBox:focus,
QWidget#rig QComboBox:focus,QWidget#rig QListWidget:focus{border:1px solid $focus}
QWidget#rig QPushButton:disabled,QWidget#rig QPushButton#line:disabled{color:#98a2b1;background:#1f242d}
QWidget#rig QSlider::groove:horizontal{background:#4c5360;height:4px;border-radius:2px}
QWidget#rig QSlider::sub-page:horizontal{background:#a1a8b3;border-radius:2px}
QWidget#rig QSlider::handle:horizontal{background:#f7fafc;border:1px solid #e0e3e6;width:13px;margin:-5px 0;border-radius:7px}
QWidget#rig QSlider::handle:horizontal:focus{background:#ff9638;border-color:#ffbd80}
QWidget#rig QSlider::sub-page:horizontal:focus{background:#fb8a22}
QWidget#rig QFrame#projection{background:#1b2028;border-radius:7px;border:1px solid #69727f}
QWidget#rig QFrame#projection QPushButton{min-width:30px;min-height:29px;background:transparent;padding:0 5px;
  border:1px solid transparent;color:#eef2f9}
QWidget#rig QFrame#projection QPushButton:checked{background:#4c5665;color:white;font-weight:600}
QWidget#rig QFrame#projection QPushButton:hover{background:#424b57}
QWidget#rig QFrame#projection QPushButton:focus{border:1px solid $focus}
""")


def crease_indices(body):
    """Find open borders and hard breaks on a pinned rigid mesh.

    The OBJ can split vertices along a normal seam. Join exact duplicates
    for adjacency only. Preserve the original vertex and triangle arrays.
    """
    vertices, edges = {}, {}
    weld = [vertices.setdefault(xyz, i) for i, xyz in enumerate(body.xyz)]
    for start in range(0, len(body.triangles), 3):
        i, j, k = (weld[n] for n in body.triangles[start:start+3])
        a, b, c = body.xyz[i], body.xyz[j], body.xyz[k]
        u,v,w = (x-y for x,y in zip(b,a))
        x,y,z = (s-t for s,t in zip(c,a))
        normal = (v*z-w*y, w*x-u*z, u*y-v*x)
        size = hypot(*normal)
        if size <= 1e-12:
            continue
        unit = tuple(q/size for q in normal)
        for p,q in ((i,j),(j,k),(k,i)):
            pair = (p,q) if p<q else (q,p)
            edges.setdefault(pair,[]).append(unit)
    indices = []
    for pair, normals in edges.items():
        if (len(normals) == 1 or
                any(abs(sum(a*b for a,b in zip(normals[0], n))) < .86 for n in normals[1:])):
            indices.extend(pair)
    return tuple(indices)


def miniature(body):
    """Project the same mesh as a recognizable assembly thumbnail."""
    u,v,d = 2**-.5,6**-.5,3**-.5
    projected = [((x+y)*u,(x-y-2*z)*v,(x-y+z)*d) for x,y,z in body.xyz]
    xx,yy,zz=zip(*projected)
    scale=min(86/max(max(xx)-min(xx),1e-9),58/max(max(yy)-min(yy),1e-9))
    cx,cy=(max(xx)+min(xx))*.5,(max(yy)+min(yy))*.5
    xyz=[(46+(x-cx)*scale,32+(y-cy)*scale,z*scale) for x,y,z in projected]
    image=_surface(xyz,body.triangles,92,64,None,paints=[(214,219,226)])[0]
    image.setDevicePixelRatio(2.)
    return G.QIcon(G.QPixmap.fromImage(image))


class RigView(AssemblyView):
    def __init__(self):
        super().__init__()
        self.setAccessibleName("Independent virtual machine assembly")
        self.setMinimumSize(320,240)
        self.common = None
        self._sampling = 2.
        self._creases = {}
        self._raster_limit = 2048
        self._idle = C.QTimer(self)
        self._idle.setSingleShot(True)
        self._idle.timeout.connect(self.refine)
        self._fit.setToolTip("Fit visible model (Home)")
        self._fit.setAccessibleName(self._fit.toolTip())
        self._xray.setToolTip("See the selected mesh through the assembly (X)")
        self._xray.setAccessibleName(self._xray.toolTip())
        self._isolated = False
        self._angles = CAMERAS.copy()
        self._margins = 0,52,0,-18
        self.focus_color = "#ff9938"
        self.projection = W.QFrame(self)
        self.projection.setObjectName("projection")
        tools=box(self.projection,True,(4,4,4,4),2)
        self.cameras = camera_strip(tools, self.camera, style="line")
        for button in (*self.cameras.values(), self._fit):
            button.clicked.connect(lambda _: self.setFocus())
        self._fit.setText("")
        decorate(self._fit,"fit","#ecf1f7",18)
        self._fit.setFixedWidth(34)
        self.projection.adjustSize()
        self.cube=ViewCube(self,self.camera,dark=True)
        self.witness=None

    def refine(self):
        self._raster_limit = 2048
        self._refresh()

    def resizeEvent(self,event):
        super().resizeEvent(event)
        self.projection.adjustSize()
        self.projection.move(14,13)
        right=self.projection.geometry().right()+9
        self._fit.move(right,16)
        self._xray.move(right+40,16)
        self.cube.move(self.width()-self.cube.width()-12,8)
        self.cube.setVisible(self.width()>right+207)

    def camera(self, name):
        self.fit()
        yaw, tilt = self._angles[name] if name in self._angles else OPPOSITE[name]
        self._yaw = radians(yaw)
        self._tilt = radians(tilt)

    def fit(self):
        super().fit()
        self._frame_bounds = (self.boxes, self.scene) if self.part else None
        yaw, tilt = getattr(self, "_angles", CAMERAS)["Iso"]
        self._yaw, self._tilt = radians(yaw), radians(tilt)

    def bind(self, key):
        self._angles["Iso"] = CAMERAS["Iso"] if key=="vmc" else (-33.,22.)
        self._xray.setChecked(False)
        self._fit.show()
        self._xray.show()
        self.setCursor(Qt.OpenHandCursor)
        self.fit()
        self._frame_bounds = None

    def show_pose(self, bodies, selected, isolated, *, quick=False):
        refit = (not self._frame_bounds or self._isolated != isolated
                 or isolated and self.active != (selected+1,))
        self.bodies = bodies
        self.part = bodies[0]
        self.numbers = ()
        self.active = (selected+1,)
        self.visible = self.active if isolated else tuple(range(1,len(bodies)+1))
        self.boxes = tuple(_corners(bodies[i-1].bounds) for i in self.visible)
        self.scene = _extent(pt for bbox in self.boxes for pt in bbox)
        self._xray.setEnabled(not isolated)
        if refit:
            self._isolated = isolated
            self._frame_bounds = self.boxes, self.scene
            self._pan, self._zoom = Point(), 1.
        if quick:
            self._raster_limit = 438
            self._idle.start(155)
        self.current = bodies[selected]
        self.setAccessibleDescription(self.current.label + " selected. " +
                                      ("Isolated." if isolated else "Whole assembly."))
        self._refresh()

    def _raster(self):
        project,w,h = self._projection()
        paints=[(255,126,9) if i in self.active else PIGMENT[part.filename.split(".")[0]]
                for i,part in enumerate(self.bodies,1)]
        strokes = {}
        if self._press is None and self._raster_limit > 438:
            for n in self.visible:
                body = self.bodies[n-1]
                if body.filename not in self._creases:
                    self._creases[body.filename] = crease_indices(body)
                strokes[n] = self._creases[body.filename]
        layers = self.render_pose(project,w,h,None,paints=paints,creases=strokes)
        # Anchor only on an interior visible pixel of this solid. A hidden
        # selection keeps its assembly row without pointing at another body.
        self.witness=None
        if self._press is None:
            pixels=self._hit[0]
            tag=bytes(self.active)
            a,b=pixels.find(tag),pixels.rfind(tag)
            if a>=0:
                y=(a//w+b//w)//2
                for distance in range(0,h//2+1):
                    for row in (y+distance,y-distance):
                        if 0<=row<h:
                            x=pixels.rfind(tag*9,row*w,(row+1)*w)
                            if x>=0:
                                self.witness=Point(self.area.x()+(x%w+4.5)*self.area.width()/w,
                                                   self.area.y()+(row+.5)*self.area.height()/h)
                                return layers
        return layers

    def _wire(self, p):
        prior = self._raster_limit
        self._raster_limit = 380
        try:
            for image, opacity, _ in self._raster():
                p.setOpacity(opacity)
                p.drawImage(self.area,image)
            p.setOpacity(1.)
        finally:
            self._raster_limit = prior

    def _backdrop(self,p):
        stage(p,self.rect(),dark=True)

    def _underlay(self,p):
        self.cube.orient(*self._basis[:2])
        sync_projection(self.cameras, self._angles, degrees(self._yaw), degrees(self._tilt))
        if self._tilt<=0 or self._isolated:
            return
        base = self.bodies[0].bounds
        footprint(p,[self._point((base[i],base[j],base[2]))
                     for i,j in ((0,1),(3,1),(3,4),(0,4))],dark=True)

    def _markers(self,p):
        if self.witness is not None and self._press is None and not self._isolated:
            leader(p,self.witness,self.current.label,self.area.adjusted(7,22,-7,-30),
                   dark=True,side=1)

    def _labels(self,p):
        center=Point(56,self.height()-56)
        axis_triad(p,center,*self._basis[:2],dark=True,length=30)
        if self._isolated or self.witness is None and not self._press:
            p.setPen(Color("#f1f3f7"))
            text=self.current.label+("   ·   Isolated" if self._isolated else "   ·   Selected in list")
            p.drawText(C.QRectF(107,self.height()-42,self.width()-125,30),
                       Qt.AlignLeft|Qt.AlignVCenter,text)

    def keyPressEvent(self, ev):
        if self.part and (name := projection_key(ev)):
            self.camera(name)
            ev.accept()
            return
        super().keyPressEvent(ev)


def _chevrons(widget,option,control,arrows):
    """Use the native hit rectangles even with an offscreen or monochrome style."""
    widget.initStyleOption(option)
    painter=G.QPainter(widget)
    try:
        painter.setRenderHint(G.QPainter.Antialiasing)
        for sub,sign in arrows:
            area=widget.style().subControlRect(control,option,sub,widget)
            center=Point(area.center())
            painter.fillRect(C.QRectF(center.x()-6,center.y()-4,13,9),Color("#1f262f"))
            painter.setPen(G.QPen(Color("#e8eef7"),1.6,Qt.SolidLine,Qt.RoundCap,Qt.RoundJoin))
            painter.drawPolyline(G.QPolygonF([center+Point(-3,-sign),center+Point(0,sign*1.6),
                                             center+Point(3,-sign)]))
    finally:
        painter.end()


class ModelChoice(W.QComboBox):
    def paintEvent(self,event):
        super().paintEvent(event)
        _chevrons(self,W.QStyleOptionComboBox(),W.QStyle.CC_ComboBox,((W.QStyle.SC_ComboBoxArrow,1),))


class AxisBox(W.QDoubleSpinBox):
    def paintEvent(self,event):
        super().paintEvent(event)
        _chevrons(self,W.QStyleOptionSpinBox(),W.QStyle.CC_SpinBox,
                  ((W.QStyle.SC_SpinBoxUp,-1),(W.QStyle.SC_SpinBoxDown,1)))


class Displacement(W.QWidget):
    def __init__(self, joint, change):
        super().__init__()
        self.joint = joint
        self.change = change
        col = box(self,spacing=2)
        row = box(horizontal=True)
        field = label(joint.key,"heading")
        field.setToolTip(joint.note)
        row.addWidget(field)
        self.value = AxisBox()
        self.value.setDecimals(3)
        self.value.setRange(joint.low,joint.high)
        self.value.setValue(0.)
        self.value.setSuffix(joint.suffix)
        self.value.setSingleStep(.25 if joint.key=="Carousel" else 1.)
        self.value.setAccessibleName(joint.key+" display position")
        self.value.setToolTip(joint.note)
        self.value.setKeyboardTracking(False)
        self.value.setMinimumWidth(76)
        self.value.setSizePolicy(W.QSizePolicy.Ignored,W.QSizePolicy.Fixed)
        self.value.setAlignment(Qt.AlignCenter)
        row.addWidget(self.value,1)
        col.addLayout(row)
        self.range = W.QSlider(Qt.Horizontal)
        self.range.setRange(0,10000)
        self.range.setAccessibleName(joint.key+" diagram displacement")
        self.range.setToolTip(joint.note)
        self.range.valueChanged.connect(self.scrub)
        self.value.valueChanged.connect(self.spin)
        col.addWidget(self.range)
        self.move_slider(0.)

    def move_slider(self,v):
        j = self.joint
        with C.QSignalBlocker(self.range):
            self.range.setValue(round((v-j.low)*10000/(j.high-j.low)))
        self.range.setAccessibleDescription(f"{v:g}{j.suffix}. {j.note}")

    def scrub(self,t):
        j = self.joint
        self.value.setValue(j.low+(j.high-j.low)*t/10000.)

    def spin(self,v):
        j = self.joint
        v = min(j.high,max(j.low,v))
        self.move_slider(v)
        self.change(j.key,v)


class RigPanel(W.QWidget):
    def __init__(self,mill):
        super().__init__()
        self.mill = mill
        self.root = self.model = None
        self.controls = {}
        self.positions = {}
        self.poses = {}
        self.setObjectName("rig")
        self.setAttribute(Qt.WA_StyledBackground,True)
        self.setStyleSheet(DARK)
        self.thumbnails={}
        col = box(self,spacing=0)
        self.content = W.QWidget()
        row = box(self.content,True,spacing=0)
        self.dock = W.QWidget()
        self.dock.setObjectName("partsDock")
        self.dock.setFixedWidth(234)
        items = box(self.dock,margins=(13,14,13,13),spacing=9)
        self.choose = ModelChoice()
        self.choose.setAccessibleName("Virtual assembly")
        for key,data in rig.MODELS.items():
            self.choose.addItem(data[0],key)
        self.choose.activated.connect(self.change)
        items.addWidget(self.choose)
        self.source = elastic(label("Vismach   /   "+rig.VERSION,"muted"))
        items.addWidget(self.source)
        items.addWidget(rule())
        group=box(horizontal=True)
        group.addWidget(label("Assembly","heading"))
        group.addStretch()
        group.addWidget(label("6","muted"))
        items.addLayout(group)
        self.parts = W.QListWidget()
        self.parts.setAccessibleName("Components in source scene")
        self.parts.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.parts.setIconSize(C.QSize(41,30))
        self.parts.setMinimumHeight(96)
        self.parts.setMaximumHeight(260)
        self.parts.currentRowChanged.connect(self.select)
        items.addWidget(self.parts,1)
        self.isolate = decorate(toggle("Isolate selection",self.redraw,False),"setup","#e3eaf2")
        items.addWidget(self.isolate)
        items.addWidget(rule())
        self.title = label("", "result")
        items.addWidget(self.title)
        self.parentage = label("","muted",True)
        items.addWidget(self.parentage)
        self.hint = label("Click a part to inspect it. Drag to orbit. Shift-drag to pan.","muted",True)
        items.addStretch()
        items.addWidget(self.hint)
        self.counts = elastic(label("", "muted"))
        items.addWidget(self.counts)
        items.addWidget(rule())
        self.catalog = action("Library",mill.show_machines,"line","Back to the machine definition index")
        self.details = action("Details",self.evidence,"line","Model details and source limits")
        self.load = decorate(action("",self.folder,"line","Open the local study inputs folder"),"open","#f0f2f5")
        self.load.setFixedWidth(35)
        actions = box(horizontal=True,spacing=5)
        for b in (self.catalog,self.details,self.load):
            actions.addWidget(b)
        items.addLayout(actions)
        row.addWidget(self.dock)
        row.addWidget(rule(True))
        self.view = RigView()
        self.view.picked.connect(lambda n:self.parts.setCurrentRow(n-1))
        row.addWidget(self.view,1)
        col.addWidget(self.content,1)
        self.tray=W.QWidget()
        self.tray.setObjectName("axisTray")
        controls=box(self.tray,True,(17,10,15,10),12)
        self.fields = box(horizontal=True,spacing=18)
        controls.addLayout(self.fields,1)
        self.reset = decorate(action("",self.reset_pose,"line","Reset positions"),"reset","#e8ecf1",19)
        self.reset.setFixedSize(40,40)
        controls.addWidget(self.reset)
        col.addWidget(self.tray)
        col.addWidget(rule())
        helpbar = box(horizontal=True,margins=(15,6,14,6),spacing=13)
        self.status = elastic(label("", "warning", True))
        self.status.setMinimumHeight(24)
        self.scope = elastic(label("","muted",True))
        self.scope.setAlignment(Qt.AlignRight|Qt.AlignVCenter)
        helpbar.addWidget(self.status,1)
        helpbar.addWidget(self.scope,2)
        col.addLayout(helpbar)
        self._sync()

    def resizeEvent(self,event):
        short = self.height()<680
        self.dock.setFixedWidth(226 if self.width()<ASSEMBLY_BREAK else 254)
        self.fields.setSpacing(9 if self.width()<ASSEMBLY_BREAK else 19)
        self.hint.setVisible(not short)
        self.counts.setVisible(not short)
        self.parentage.setVisible(self.height()>=586)
        self.title.setVisible(self.height()>=586)
        super().resizeEvent(event)

    def _sync(self):
        self.view.setVisible(bool(self.model))
        self.tray.setEnabled(bool(self.model))
        self.isolate.setEnabled(bool(self.model))
        self.details.setEnabled(bool(self.model))

    def folder(self):
        text = W.QFileDialog.getExistingDirectory(self,"Open the local public study inputs folder")
        if text:
            self.open(Path(text), self.choose.currentData())

    def change(self):
        if self.model and self.choose.currentData()==self.model.key:
            return
        self.open(self.root or self.mill.examples.root, self.choose.currentData())

    def open(self,root,key):
        try:
            if not root or self.mill.editor.in_drafts(root):
                raise ValueError("Choose the public study inputs folder.")
            model = rig.load(root,key)
        except ValueError as exc:
            self.status.setText(str(exc) + (" Previous model kept." if self.model else ""))
            if self.model:
                self.choose.setCurrentIndex(self.choose.findData(self.model.key))
            return False
        # Only cache numeric view state. Reload and verify every requested file
        # before restoring values for the same pinned assembly.
        v=self.view
        if self.model:
            self.poses[self.model.key] = (self.parts.currentRow(),self.isolate.isChecked(),
                                         dict(self.positions),v._yaw,v._tilt,v._zoom,
                                         Point(v._pan),v._xray.isChecked(),v._frame_bounds)
        prior=self.poses.get(model.key)
        self.model,self.root = model,root
        self.choose.setCurrentIndex(self.choose.findData(key))
        self.status.setText("Independent model   ·   No clearance check")
        self.status.setToolTip("Separate Vismach study. No program, vendor definition, tool or fixture is registered.")
        self.scope.setText("XYZ in mm. Illustrative rotation · 36° per carousel index."
                           if key=="vmc" else
                           "Illustrative slider ranges follow the model size. "
                           "Physical units and equipment travel are unknown.")
        with C.QSignalBlocker(self.parts):
            self.parts.clear()
            for i,part in enumerate(model.parts,1):
                icon_key=key,part.filename
                if icon_key not in self.thumbnails:
                    self.thumbnails[icon_key]=miniature(part)
                item = W.QListWidgetItem(self.thumbnails[icon_key],f" {i}   {part.label}",self.parts)
                item.setToolTip(part.filename)
            self.parts.setCurrentRow(prior[0] if prior else 2 if key=="vmc" else 4)
        for field in self.controls.values():
            self.fields.removeWidget(field)
            field.hide()
            field.deleteLater()
        self.controls.clear()
        self.positions = dict(prior[2]) if prior else {a.key:0. for a in model.controls}
        for a in model.controls:
            panel = Displacement(a,self.move_joint)
            with C.QSignalBlocker(panel.value):
                panel.value.setValue(self.positions[a.key])
                panel.move_slider(self.positions[a.key])
            self.controls[a.key] = panel
            self.fields.addWidget(panel,1)
        self.isolate.setChecked(bool(prior and prior[1]))
        self.view.bind(key)
        self._sync()
        self.select()
        if prior:
            v._yaw,v._tilt,v._zoom,v._pan = prior[3:7]
            v._xray.setChecked(prior[7])
            v._frame_bounds = prior[8]
            v._refresh()
        self.view.setFocus()
        return True

    def reset_pose(self):
        for joint in self.controls.values():
            with C.QSignalBlocker(joint.value):
                joint.value.setValue(0.)
            joint.move_slider(0.)
            self.positions[joint.joint.key]=0.
        self.redraw()

    def move_joint(self,key,v):
        self.positions[key]=v
        self.redraw(quick=True)

    def select(self):
        if not self.model or self.parts.currentRow()<0:
            return
        body=self.model.parts[self.parts.currentRow()]
        self.title.setText(body.label)
        chain = " → ".join(body.joints) or "Fixed"
        self.parentage.setText(f"{body.filename}\n{len(body.triangles)//3:,} triangles\n\nFollows   {chain}")
        self.redraw()

    def redraw(self,*,quick=False):
        if not self.model:
            return
        bodies=self.model.pose(self.positions)
        self.view.show_pose(bodies,self.parts.currentRow(),self.isolate.isChecked(),quick=quick)
        faces=sum(len(bodies[i-1].triangles)//3 for i in self.view.visible)
        self.counts.setText(f"{faces:,} triangles")
        self.reset.setEnabled(any(self.positions.values()))

    def evidence(self):
        if not self.model:
            return
        model=self.model
        owner=self.window()
        panel=WorkspaceDialog(owner)
        panel.setWindowTitle("Model details")
        panel.resize(min(700,owner.width()-50),min(720,owner.height()-60))
        col=box(panel,margins=(18,15,18,16),spacing=10)
        row=box(horizontal=True)
        row.addWidget(label(rig.MODELS[model.key][0],"big"))
        row.addStretch()
        row.addWidget(action("Close",panel.accept,"line"))
        col.addLayout(row)
        text=W.QPlainTextEdit()
        text.setReadOnly(True)
        text.setAccessibleName("Virtual scene source, assumptions, displacements and mesh digests")
        lines=[rig.VERSION,rig.COMMIT,rig.MODELS[model.key][1],"",
               "Original external mesh files. Only geometry and model transforms are displayed.",
               "No controller, tool cycle, collision, travel verification or physical registration.",
               "Mesh coordinates use scene units. Display values are independent inputs.",""]
        for a in model.controls:
            lines.extend([f"{a.key}   {self.positions[a.key]:g}{a.suffix}   /   {a.low:g} to {a.high:g}",
                          a.note,""])
        for body in model.parts:
            lines.extend([body.filename+"    ·    "+(" → ".join(body.joints) or "Fixed"),
                          rig.PIN[body.filename],""])
        text.setPlainText("\n".join(lines))
        col.addWidget(text,1)
        panel.exec()
        panel.deleteLater()

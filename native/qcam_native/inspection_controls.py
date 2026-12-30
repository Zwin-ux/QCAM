"""Controls for a static inspection within the existing workspace."""
from qcam_core import inspection as model, setup_project as core, structure
from .qt_compat import Qt, QtCore as C, QtGui as G, QtWidgets as W
from .setup_widgets import label, action, box, rule
from . import hole_table
from .measure import Measure
from .studio import decorate, icon


def choices(title, pairs):
    field = W.QComboBox()
    field.setAccessibleName(title)
    field.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Fixed)
    field.setMinimumWidth(58)
    field.setFocusPolicy(Qt.StrongFocus)
    field.setMinimumHeight(28)
    for name, key in pairs:
        field.addItem(name, key)
    return field


def selectors():
    product = choices("Source family", [("Unspecified", None)]+[(k,k) for k in model.PRODUCTS])
    reference = choices("Informational reference", [("Unspecified", None)]+list(
        (model.CAPTION[k], k) for k in model.REFERENCES))
    return product, reference


def sync(combo, value):
    with C.QSignalBlocker(combo):
        combo.setCurrentIndex(combo.findData(value) if value is not None else 0)


class InspectionTools(W.QWidget):
    def __init__(self, window):
        super().__init__()
        self.w = window
        self.generation = -1
        self.setObjectName("designTools")
        form = box(self, margins=(10,6,10,6),spacing=6)
        self.identity = W.QWidget()
        line = box(self.identity, spacing=5)
        self.product, self.reference = selectors()
        for field, title in ((self.product, "Source family"),
                             (self.reference, "Informational reference")):
            section = box(spacing=2)
            tag = label(title, "muted")
            tag.setBuddy(field)
            section.addWidget(tag)
            section.addWidget(field)
            line.addLayout(section)
        bar = box(horizontal=True, spacing=5)
        form.addLayout(bar)
        self.pair = Measure(window, choices)
        self.select=action("Select",self.begin_select,tip="Select a face or feature")
        self.select.setCheckable(True)
        self.select.setChecked(True)
        decorate(self.select,"select","#1435b9",18)
        bar.addWidget(self.select)
        self.measure = action("Measure", self.pair.toggle, tip="Measure feature centers (M)")
        self.measure.setCheckable(True)
        decorate(self.measure,"dimension","#27313e",18)
        bar.addWidget(self.measure)
        self.holes = hole_table.button(window)
        bar.addWidget(self.holes)
        self.section = choices("Section plane", [("Section", None)]+[
            ("Section "+key, key) for key in "XYZ"])
        for i in range(self.section.count()):
            self.section.setItemIcon(i,icon("section","#27313e"))
        self.section.setToolTip("Show the full model or a section along X, Y or Z")
        self.section.setSizePolicy(W.QSizePolicy.Fixed, W.QSizePolicy.Fixed)
        self.section.setFixedWidth(131)
        bar.addWidget(self.section)
        self.isolate=action("Isolate",self.toggle_isolate,"line",tip="Show only the selected component")
        bar.addWidget(self.isolate)
        self.visibility_action=action("Hide",self.toggle_visibility)
        bar.addWidget(self.visibility_action)
        self.restore=action("Show all",lambda:self.update_field("hidden",()))
        bar.addWidget(self.restore)
        self.annotations = W.QCheckBox("Dimensions")
        self.annotations.setToolTip("Show center-to-center dimensions on visible features")
        self.annotations.setFocusPolicy(Qt.StrongFocus)
        bar.addWidget(self.annotations)
        bar.addStretch()
        self.reset = action("Reset", self.reset_view, tip="Fit and remove the section")
        decorate(self.reset,"reset","#27313e")
        self.fit=action("Fit",lambda: self.w.viewport.fit(),tip="Fit to window (Home)")
        decorate(self.fit,"fit","#27313e",18)
        bar.addWidget(self.fit)
        bar.addWidget(self.reset)
        form.addWidget(self.pair)
        self.visibility = label("", "muted", True)
        form.addWidget(self.visibility)
        self.product.currentIndexChanged.connect(lambda: self.update_field("product",self.product.currentData()))
        self.reference.currentIndexChanged.connect(lambda: self.update_field("reference",self.reference.currentData()))
        self.section.currentIndexChanged.connect(lambda: self.update_field("section",self.section.currentData()))
        self.annotations.toggled.connect(lambda value: self.update_field("annotations",value))

    def adapt_measurements(self, compact):
        # Leave room for the Dimensions switch on a narrow canvas. The section
        # picker keeps its full field, including the native drop-down arrow.
        self.holes.setText("" if compact else "Holes && slots")
        self.reset.setText("" if compact else "Reset")

    def begin_select(self):
        if self.pair.active:
            self.pair.stop()
        self.select.setChecked(True)
        self.w.viewport.setFocus()

    def update_field(self, key, value):
        self.w.adjust_inspection(self.generation, **{key:value})

    def reset_view(self):
        if self.w.adjust_inspection(self.generation,section=None,annotations=True,zoom=1.0,isolate=False,hidden=()):
            if self.w.viewport._free:
                self.w.viewport.look("Isometric")

    def toggle_visibility(self):
        doc=self.w.review_document()
        if doc.components and doc.selection!="part" and not doc.inspection.isolate:
            keys=structure.leaves(doc.components,doc.selection)
            hidden=set(doc.inspection.hidden)
            hidden=hidden-keys if keys<=hidden else hidden|keys
            self.update_field("hidden",tuple(sorted(hidden)))

    def toggle_isolate(self):
        if self.w.doc and self.w.doc.selection.startswith("occ:"):
            shown=self.w.review_document().inspection.isolate
            self.w.adjust_inspection(self.generation,isolate=not shown,zoom=1.0)

    def bind(self, doc):
        self.generation = self.w.generation
        state = doc.inspection
        sync(self.product,state.product)
        sync(self.reference,state.reference)
        sync(self.section,state.section)
        self.section.setEnabled(doc.fixture is None and doc.view=="model")
        self.select.setVisible(not doc.components and doc.view=="model")
        self.fit.setVisible(bool(doc.view=="model" and not doc.components and not doc.fixture and not state.section))
        with C.QSignalBlocker(self.annotations):
            self.annotations.setChecked(state.annotations)
        self.annotations.setVisible(bool(state.pins) and doc.view=="model" and not self.pair.active)
        self.measure.setVisible(doc.view=="model" and len(tuple(model.anchors(doc.primary)))>=2)
        self.status(doc)

    def status(self, doc):
        self.isolate.setVisible(doc.selection.startswith("occ:"))
        isolated=doc.inspection.isolate
        hidden=set(doc.inspection.hidden)
        active=(bool(doc.components) and doc.selection!="part" and not isolated)
        self.visibility_action.setVisible(active)
        if active:
            keys=structure.leaves(doc.components,doc.selection)
            self.visibility_action.setText("Show" if keys<=hidden else "Hide")
            self.visibility_action.setAccessibleName(self.visibility_action.text()+" component")
        self.restore.setVisible(bool(hidden) and not isolated)
        self.restore.setText(f"Show all ({len(hidden)})")
        self.isolate.setText("Exit isolation" if isolated else "Isolate")
        self.isolate.setAccessibleName(self.isolate.text())
        self.isolate.setToolTip("Return to the assembly" if doc.inspection.isolate else
                                "Show only the selected component")
        plane = model.plane(doc)
        removed = self.w.viewport.selection_hidden(doc)
        text = ""
        if plane:
            axis,level,side=plane
            text = f"Open section    {'XYZ'[axis]} {'≤' if side>0 else '≥'} {level:.2f} mm"
            if removed:
                text += "    ·    Selection hidden by section"
            if doc.inspection.pins and any(self.w.viewport.is_removed(p)
                    for p in doc.inspection.pins[0].resolve(doc.primary)["endpoints"]):
                text += "    ·    Pinned center outside section"
            if self.pair.active:
                if any(self.w.viewport.is_removed(self.w.viewport.targets[key])
                       for key in (self.pair.a.currentData(),self.pair.b.currentData()) if key):
                    text+="    ·    Center outside section. Distances use the whole solid."
        if active and keys<=hidden:
            text="    ·    ".join(filter(None,(text,"Selection hidden")))
        self.visibility.setText(text)
        self.visibility.setVisible(bool(text))


def evidence_lines(doc):
    state = doc.inspection
    observed = model.header(doc.primary, names=True)
    result = ["Opened file", observed["file"], "", "STEP header",
              observed.get("declared_file","No readable name"), observed.get("declared_time","No readable date"),
              "Header system    "+(observed.get("originating_system") or ("Unspecified" if observed["header"]=="read" else "Unread")),
              "Preprocessor    "+(observed.get("preprocessor") or ("Unspecified" if observed["header"]=="read" else "Unread")),
              "", "Selected labels", state.product or "Unspecified", model.reference_caption(state.reference),
              "Source unverified   ·   E0", "", "Documented identity"]
    d = state.declaration
    if d:
        result += [d.origin+"   ·   Rev "+d.revision, d.product or "Unspecified",
                   model.reference_caption(d.reference), "Version    "+(d.version or "Unknown"),
                   "Support    "+d.support, d.reason, state.comparison]
    else:
        result.append("No document recorded")
    result += ["", "Declared count    "+state.count.display]
    for row in model.pinned(doc.primary, state.pins):
        result += ["",row["name"] or "Feature centers", " → ".join(row["labels"]),
                   model.caption(row),model.offsets(row)]
        for tag,point in zip("AB",row["endpoints"]):
            result.append(tag+"    "+",  ".join(f"{v:.4f}" for v in point)+" mm")
    return "\n".join(result)


class DocumentDialog(W.QDialog):
    """An explicit transcription, never filled by a selector or a file extension."""
    def __init__(self, parent, state):
        super().__init__(parent)
        self.setWindowTitle("Documented identity")
        self.resize(460,510)
        self.setMinimumWidth(412)
        col=box(self,margins=(20,16,20,16),spacing=9)
        col.addWidget(label("Documented identity","heading"))
        col.addWidget(label("Record a document you have reviewed. These fields stay separate from your selections.",
                            "muted",True))
        self.use=W.QCheckBox("Include a document reference")
        col.addWidget(self.use)
        self.group=W.QWidget()
        grid=W.QFormLayout(self.group)
        grid.setContentsMargins(0,0,0,0)
        grid.setFieldGrowthPolicy(W.QFormLayout.AllNonFixedFieldsGrow)
        col.addWidget(self.group)
        self.fields={}
        self.product,self.reference=selectors()
        self.support=choices("Document support",[(s.capitalize(),s) for s in
                                                  ("unknown","declared","unread","unsupported")])
        for name,title in (("origin","Document"),("revision","Revision"),("product","Source family"),
                           ("reference","Reference"),("version","Version"),("support","Support"),("reason","Reason")):
            field=getattr(self,name,None)
            if name not in ("product","reference","support"):
                field=W.QLineEdit()
                field.setMaxLength(120)
                field.setAccessibleName(title)
            if state.declaration:
                value=getattr(state.declaration,name)
                if isinstance(field,W.QComboBox):
                    sync(field,value)
                else:
                    field.setText(value)
            grid.addRow(title,field)
            self.fields[name]=field
        self.use.toggled.connect(self.group.setEnabled)
        self.use.setChecked(state.declaration is not None)
        self.group.setEnabled(self.use.isChecked())
        col.addWidget(rule())
        row=box(horizontal=True)
        self.count=choices("Declared count",[(s,k) for k,s in zip(model.STATES,
                           ("Absent","Unknown","Reported","Unread","Unsupported"))])
        self.amount=W.QLineEdit()
        self.amount.setPlaceholderText("Whole number")
        self.amount.setAccessibleName("Reported count")
        self.amount.setMaxLength(9)
        self.amount.setMaximumWidth(135)
        sync(self.count,state.count.state)
        if state.count.value is not None:
            self.amount.setText(str(state.count.value))
        self.count.currentIndexChanged.connect(self.count_state)
        self.count_state()
        row.addWidget(label("Declared count"))
        row.addWidget(self.count,1)
        row.addWidget(self.amount)
        col.addLayout(row)
        self.problem=label("","muted",True)
        self.problem.setStyleSheet("color:#905914")
        col.addWidget(self.problem)
        bottom=box(horizontal=True)
        bottom.addStretch()
        bottom.addWidget(action("Cancel",self.reject))
        self.apply=action("Apply",self.validate,"main")
        bottom.addWidget(self.apply)
        col.addLayout(bottom)

    def count_state(self):
        self.amount.setEnabled(self.count.currentData()=="present")

    def validate(self):
        try:
            d=None
            if self.use.isChecked():
                values={k:(field.currentData() if isinstance(field,W.QComboBox) else field.text())
                        for k,field in self.fields.items()}
                d=model.Declaration(**values)
            s=self.amount.text()
            v=None
            if self.count.currentData()=="present":
                core.require(s.isascii() and s.isdigit() and str(int(s))==s, "Enter a whole number including zero.")
                v=int(s)
            self.values=dict(declaration=d,count=model.Count(self.count.currentData(),v))
            self.accept()
        except core.SetupError as e:
            self.problem.setText(str(e))


class Preview(W.QDialog):
    def __init__(self,parent,doc,stock,pin,digest):
        super().__init__(parent)
        self.setWindowTitle("Save review")
        self.resize(530,505)
        col=box(self,margins=(22,18,22,18),spacing=12)
        col.addWidget(label("Review contents","big"))
        state=doc.inspection
        self.pages=W.QStackedWidget()
        col.addWidget(self.pages,1)
        scroll=W.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        paper=W.QWidget()
        scroll.setWidget(paper)
        layout=box(paper,margins=(0,2,12,2),spacing=8)
        self.pages.addWidget(scroll)

        def field(title, value, unknown=False):
            row=box(horizontal=True,spacing=12)
            title=label(title,"muted")
            title.setFixedWidth(110)
            row.addWidget(title,0,Qt.AlignTop)
            text=label(value,wrap=True)
            text.setTextInteractionFlags(Qt.TextSelectableByMouse|Qt.TextSelectableByKeyboard)
            if unknown:
                text.setStyleSheet("color:#8c5313")
            row.addWidget(text,1)
            layout.addLayout(row)

        field("STEP",doc.primary.name+"   ·   "+doc.primary.unit)
        if doc.components:
            counts=structure.summary(doc.components)
            field("Assembly",f'{counts["instances"]} instances   ·   {counts["definitions"]} unique parts')
            if doc.selection!="part":
                field("Isolated" if state.isolate else "Selection",doc.primary.index.items[doc.selection].label)
            if state.hidden:
                field("Hidden",f"{len(state.hidden)} in the assembly view. All components are included.")
        if doc.fixture:
            field("Second solid",doc.fixture.name)
        field("Inventory",stock.name+"   ·   Entire file" if stock else "None attached")
        field("Catalog item",pin.details.name+"   ·   Rev "+pin.revision if pin else "None pinned")
        if pin:
            field("Quantity",pin.details.amount,pin.details.quantity is None)
        if not doc.components:
            field("Material",doc.material or "Unknown",not doc.material)
        if state.pins:
            field("Measurements",f'{len(state.pins)} pinned   ·   '+
                  model.caption(state.pins[0].resolve(doc.primary)))
        layout.addWidget(rule())
        field("Source family",state.product or "Unspecified")
        field("Reference",model.reference_caption(state.reference))
        field("Source status","Unverified   ·   E0")
        field("Document",state.comparison,state.comparison=="Labels differ")
        field("Declared count",state.count.display)
        if state.note:
            field("Review note",state.note)
        field("Excluded","Live catalog and unselected catalog items")
        if getattr(parent,"recovery",None):
            field("Recovery","A private draft keeps applied edits until you save or discard this review.")
        layout.addStretch()
        rows=[doc.primary.name+"   ·   STEP   ·   "+doc.primary.unit, "Input SHA-256   "+doc.primary.key[5:],
              "Fixture   "+(doc.fixture.name if doc.fixture else "Absent"),
              "Inventory file   "+(stock.name+"   ·   Full file" if stock else "Absent"),
              "Pinned item   "+(pin.details.name+"   ·   Rev "+pin.revision if pin else "Absent")]
        if doc.fixture:
            rows.append("Fixture SHA-256   "+doc.fixture.key[5:])
        if stock:
            rows += ["Inventory SHA-256   "+core.digest(stock.raw),
                     "Mapping SHA-256   "+(stock.mapping_sha256 or "Absent")]
        if pin:
            rows += [pin.details.reference or "No reference", "Catalog   "+pin.catalog_id,
                     "Item   "+pin.item_id, "Snapshot SHA-256   "+pin.sha256,
                     "Stock   "+pin.details.amount, "Category   "+pin.details.category,
                     "Description   "+(pin.details.description or "Absent")]
        rows += ["",evidence_lines(doc),"Material    "+(doc.material or "Unknown"),
                 "Selection    "+doc.selection,"Section    "+(state.section or "Off"),
                 "Reader SHA-256   "+model.READER_DIGEST, "Zoom   "+str(state.zoom),
                 "Dimensions   "+("Shown" if state.annotations else "Hidden"),
                 "Note    "+(state.note or "Absent"),"","Excluded    Live catalog and unselected catalog items",
                 "Receipt SHA-256    "+digest]
        self.contents=W.QPlainTextEdit()
        self.contents.setTabChangesFocus(True)
        self.contents.setReadOnly(True)
        self.contents.setAccessibleName("Included evidence, exclusions and unknown fields")
        self.contents.setPlainText("\n".join(rows))
        self.contents.setFont(G.QFontDatabase.systemFont(G.QFontDatabase.FixedFont))
        self.pages.addWidget(self.contents)
        col.addWidget(rule())
        col.addWidget(label("Save to a new file. Existing reviews stay unchanged.","muted",True))
        row=box(horizontal=True)
        self.details=action("Details",self.toggle)
        row.addWidget(self.details)
        row.addStretch()
        row.addWidget(action("Cancel",self.reject))
        self.confirm=action("Choose location…",self.accept,"main")
        row.addWidget(self.confirm)
        col.addLayout(row)

    def toggle(self):
        details=self.pages.currentIndex()==0
        self.pages.setCurrentIndex(int(details))
        self.details.setText("Summary" if details else "Details")
        self.details.setAccessibleName(self.details.text())

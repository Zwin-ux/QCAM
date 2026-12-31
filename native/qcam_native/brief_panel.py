"""Native model intake and drill-down. Feature selections are shared with the setup."""
import json
from html import escape

from pathlib import Path
from qcam_core import review_brief as brief, catalog_library, inspection, setup_project as core
from . import navigation, plane_panel
from .components import Components
from .design_slots import SlotSummary
from .bore_detail import BoreSection
from .studio import decorate
from .inspection_controls import evidence_lines
from .qt_compat import Qt, QtCore as C, QtGui as G, QtWidgets as W
from .setup_widgets import ActionButton, action, box, label, rule, geometry_icon


def dimensions(values):
    return " × ".join(f"{v:.6g}" for v in values)+" mm"


def number(value):
    return f"{value:,.3f}".rstrip("0").rstrip(".") if round(value,3) else "0"


class Row(ActionButton):
    def __init__(self,title,summary,callback,*,unknown=False,icon=None):
        super().__init__()
        self.setObjectName("fact")
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName(title+"   "+summary)
        self.setToolTip("<qt>"+escape(title+"   "+summary)+"</qt>")
        self.standard=35 if not summary else 48
        self.row_height=0
        self.setSizePolicy(W.QSizePolicy.Ignored,W.QSizePolicy.Fixed)
        self.row_style="""
            QPushButton#fact {min-height:HEIGHTpx;max-height:HEIGHTpx;border:1px solid transparent; border-radius:8px;padding:0}
            QPushButton#fact:hover {background:#f4f4f5}
            QPushButton#fact:focus {border-color:#76837f}
        """
        if callback is not None:
            self.clicked.connect(lambda _:callback())
        row=box(self,True,(10,3,10,3),6)
        if icon:
            glyph=label()
            glyph.setPixmap(geometry_icon(icon).pixmap(19,19))
            glyph.setAttribute(Qt.WA_TransparentForMouseEvents)
            row.addWidget(glyph)
        content=box(spacing=2)
        row.addLayout(content,1)
        for i,value in enumerate((title,summary)):
            if not value:
                continue
            txt=label()
            if i == 0:
                self.title_label = txt
            txt.setSizePolicy(W.QSizePolicy.Ignored,W.QSizePolicy.Preferred)
            txt.setAttribute(Qt.WA_TransparentForMouseEvents)
            txt.setStyleSheet("background:transparent;color:"+(
                "#97600b" if unknown and i else "#666b72" if i else "#242628")+
                (";font-size:13px" if i else ";font-size:14px;font-weight:500"))
            txt.setText(txt.fontMetrics().elidedText(value,Qt.ElideRight,248 if icon else 277))
            content.addWidget(txt)
        arrow=label("›","muted")
        arrow.setStyleSheet("font-size:18px;color:#868a90")
        arrow.setAttribute(Qt.WA_TransparentForMouseEvents)
        row.addWidget(arrow)


class BriefPanel(W.QWidget):
    def __init__(self,window):
        super().__init__()
        self.w=window
        self.slot_summary = SlotSummary(self)
        self.setObjectName("paper")
        self.setFixedWidth(370)
        self.page="summary"
        self._plane_revision=0
        self._plane_context=None
        self._plane_dialog=None
        self.planes_summary_reason=None
        self.data=None
        self.rows={}
        self.browser=None
        self.entries=None
        self.features=[]
        layout=box(self,True,spacing=0)
        layout.addWidget(rule(True))
        col=box(margins=(18,15,18,15),spacing=8)
        layout.addLayout(col,1)
        self.back=action("‹  Review brief",self.summary)
        self.back.setStyleSheet("text-align:left;padding-left:3px;color:#555a60")
        col.addWidget(self.back)
        self.title=label("Review brief")
        self.title.setStyleSheet("font-size:20px;font-weight:600;padding:4px 6px")
        col.addWidget(self.title)
        self.content=W.QStackedWidget()
        col.addWidget(self.content,1)
        self.scroll=W.QScrollArea()
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setWidgetResizable(True)
        self.content.addWidget(self.scroll)
        self.detail=W.QWidget()
        self.content.addWidget(self.detail)
        right=box(self.detail,margins=(6,4,6,2),spacing=10)
        self.description=label("","muted",True)
        self.description.setTextInteractionFlags(Qt.TextSelectableByMouse)
        right.addWidget(self.description)
        right.addWidget(window.tools.identity)
        self.from_here=self.centers=action("Measure centers", self.start_feature,"line",
                                           "Measure from this center")
        decorate(self.centers,"cross","#19202c",19)
        self.compare=action("Verify a STEP file…",self.compare_source,"line")
        self.verification=label("","muted",True)
        self.items=W.QListWidget()
        self.search=W.QLineEdit()
        self.search.setAccessibleName("Filter faces by number or surface")
        self.search.setPlaceholderText("Find a face number or surface")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.filter_faces)
        right.addWidget(self.search)
        self.items.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.items.setTextElideMode(Qt.ElideRight)
        self.items.setStyleSheet("""
            QListWidget {border:0;outline:0}
            QListWidget::item {padding:1px 5px;border-radius:5px}
            QListWidget::item:selected {background:#e6ecff;color:#1337c2}
            QListWidget:focus {border:1px solid #9eb4ff}
        """)
        self.items.currentRowChanged.connect(self.show_entry)
        self.items.setMinimumHeight(54)
        right.addWidget(self.items,2)
        self.section=BoreSection()
        right.addWidget(self.section,3)
        self.explanation=W.QPlainTextEdit()
        self.explanation.setReadOnly(True)
        self.explanation.setMinimumHeight(112)
        self.explanation.setTabChangesFocus(True)
        self.explanation.setAccessibleName("Evidence and source")
        self.explanation.setStyleSheet("background:#f6f6f7;border:0;border-radius:8px;padding:8px;font-size:13px")
        right.addWidget(self.explanation,1)
        self.detail_action=action("",self.on_action,"line")
        feature_actions=box(horizontal=True,spacing=6)
        right.addLayout(feature_actions)
        feature_actions.addWidget(self.from_here,1)
        self.show_cam=navigation.opening_button(window,"cam")
        feature_actions.addWidget(self.show_cam)
        self.measure_planes=plane_panel.bind_button(window)
        feature_actions.addWidget(self.measure_planes,1)
        self.planes_reason=label("","muted",True)
        self.planes_reason.hide()
        right.addWidget(self.planes_reason)
        right.addWidget(self.verification)
        right.addWidget(self.compare)
        links=box(horizontal=True,spacing=4)
        right.addLayout(links)
        links.addWidget(self.detail_action,1)
        self.trace_button=action("Evidence…",self.trace_dialog,tip="View source evidence…")
        links.addWidget(self.trace_button)
        col.addWidget(rule())
        self.privacy=label("","muted",True)
        self.privacy.setStyleSheet("font-size:12px;padding:1px 5px")
        col.addWidget(self.privacy)
        self.save=action("Save review…",window.save_receipt_as,"main")
        self.save.setStyleSheet("min-height:35px")
        col.addWidget(self.save)

    def edit_note(self,text):
        field=self.sender()
        if (field is not self.quick_note or self.page!="summary"
                or not self.w.doc or not self.w.brief_active):
            return
        if not self.w.adjust_inspection(self.w.generation,note=text):
            with C.QSignalBlocker(field):
                field.setText(self.w.review_document().inspection.note)

    def compare_source(self):
        doc=self.w.doc
        name,_=W.QFileDialog.getOpenFileName(self,"Verify against the reviewed STEP",
                            self.w._picker_directory(),"STEP files (*.step *.stp *.STEP *.STP)")
        if not name or self.w.doc is not doc:
            return
        self.verification.setToolTip("")
        try:
            path=Path(name)
            core.require(not self.w.shelf or not self.w.shelf.contains(path))
            digest=core.digest(core.read_bounded(path,core.STEP_LIMIT))
        except (ValueError,OSError,RuntimeError):
            result="Cannot read that file. Choose a regular STEP file up to 16 MiB."
        else:
            status="Exact byte match" if digest==doc.primary.key[5:] else "Different file contents"
            result=f"{status}    ·    {digest[:12]}"
            self.verification.setToolTip(escape(path.name)+"    "+digest)
        self.verification.setText(result)
        self.verification.show()

    def bind(self,doc,stock,pin=None):
        self.data=brief.observe(doc,stock,pin)
        self.features=self.data["geometry"]["features"]
        self.header=inspection.header(doc.primary,names=True)
        self.different=bool(self.header.get("declared_file") and
                            self.header["declared_file"]!=doc.primary.name)
        self.verification.clear()
        self.verification.hide()
        self.privacy.setText("Includes STEP and the full inventory file."
                             if stock else "Includes the original STEP files.")
        if pin:
            self.privacy.setText("Includes STEP, full inventory and pinned item." if stock else
                                 "Includes STEP and the pinned item.")
        self.summary()

    def start_feature(self):
        if self.entries and self.page=="geometry" and self.items.currentRow()>=0:
            self.w.tools.pair.begin(start=self.entries[self.items.currentRow()]["key"])

    def filter_faces(self,text):
        if self.page!="faces":
            return
        self._plane_revision+=1
        query=text.strip().casefold()
        first=None
        for i in range(self.items.count()):
            item=self.items.item(i)
            found=query in item.text().casefold()
            item.setHidden(not found)
            if found and first is None:
                first=i
        self.detail_action.setEnabled(first is not None)
        self.trace_button.setEnabled(first is not None)
        if first is None:
            self.items.setCurrentRow(-1)
            self.explanation.setPlainText("No matching face. Clear the filter to see all surfaces.")
            self.w.viewport.bore=None
            self.w.viewport.set_overlay(self.w.generation,(),(),None)
        elif self.items.currentRow()<0 or self.items.currentItem().isHidden():
            self.items.setCurrentRow(first)
        plane_panel.sync(self.w)

    def refresh_evidence(self):
        doc=self.w.review_document()
        previous=self.data["inspection"]["comparison"]
        self.data=brief.observe(doc,self.w.stock,self.w.pin)
        if self.browser and self.page=="summary":
            self.browser.visibility(doc)
        if self.page=="summary" and previous!=doc.inspection.comparison:
            self.summary()
        elif self.page=="reference":
            state=doc.inspection
            prefix="Labels differ    ·    " if state.comparison=="Labels differ" else ""
            self.description.setText(prefix+("File name differs from STEP header" if self.different
                                              else "Source evidence   ·   E0"))
            text=evidence_lines(doc)
            if text!=self.explanation.toPlainText():
                self.explanation.setPlainText(text)

    def clear(self):
        self.slot_summary.clear()
        self._plane_revision+=1
        self.measure_planes.hide()
        self.planes_reason.hide()
        self.data=None
        self.features=[]
        self.entries=None
        self.issue=None
        self.explanation.clear()
        self.items.clear()
        self.rows={}
        self.browser=None
        self.planes_summary_reason=None
        old=self.scroll.takeWidget()
        if old:
            old.deleteLater()

    def summary(self):
        self._plane_revision+=1
        self.page="summary"
        self.w.tools.identity.hide()
        self.entries=None
        self.title.setText("Review brief")
        self.back.hide()
        self.content.setCurrentWidget(self.scroll)
        self.w.viewport.set_selection(self.w.review_document())
        content=W.QWidget()
        col=box(content,spacing=1)
        self.rows={}
        self.browser=None
        self.planes_summary_reason=None
        def entry(key,title,value,callback,unknown=False,icon=None):
            row=Row(title,value,callback,unknown=unknown,icon=icon)
            col.addWidget(row)
            self.rows[key]=row

        def group(text):
            col.addSpacing(6)
            col.addWidget(rule())
            heading=label(text,"muted")
            heading.setStyleSheet("padding:7px 9px 2px;font-weight:500")
            col.addWidget(heading)

        d=self.data
        geo=d["geometry"]
        inv=d["inventory"]
        doc=self.w.review_document()
        material=doc.material
        state=doc.inspection
        if doc.components:
            self.title.setText("Assembly")
            self.back.setText("‹  Assembly")
            self.browser=Components(self.w,doc)
            col.addWidget(self.browser)
        else:
            self.back.setText("‹  Review brief")
            entry("geometry",dimensions(geo["size_mm"]),
                  f'{geo["faces"]} faces   ·   {number(geo["volume_mm3"])} mm³',
                  lambda:self.open_detail("geometry"),icon="part")
            group("Recognized features")
            sizes={}
            for feat in self.features:
                dim=feat["dimensions_mm"]
                diameter=dim.get("diameter")
                width=dim.get("width")
                size=(f"Ø{diameter:.6g}" if diameter else f"{width:.6g} wide" if width else "")
                sizes.setdefault((feat["kind"],size),[]).append(feat["key"])
            empty = None
            if not sizes:
                empty = label("No recognized features","muted")
                col.addWidget(empty)
            for n,((kind,size),keys) in enumerate(sizes.items()):
                title=(f"{len(keys)} {kind.lower()}" + ("s" if len(keys)!=1 else ""))
                if size:
                    title+=f"    ·    {size} mm"
                entry("group"+str(n),title,"",
                      lambda k=keys:self.open_detail("geometry",group_keys=k),icon=kind)
            if doc.view == "model" and doc.fixture is None and doc.primary.key.startswith("step:"):
                entry("through_slots","Through slots","",None,icon="Slot")
                self.slot_summary.attach(self.rows["through_slots"], empty)
            entry("faces","Browse all "+str(geo["faces"])+" faces","",
                  lambda:self.open_detail("faces"),icon="face")
            center_available=doc.view=="model" and len(tuple(inspection.anchors(doc.primary)))>=2
            plane_model=(doc.view=="model" and doc.fixture is None and doc.primary.key.startswith("step:")
                         and not doc.primary.assembly_v2 and "components" not in doc.primary.mesh)
            if state.pins or center_available or plane_model:
                group("Measurements")
                if plane_model:
                    entry("planes","Measure planes…","",None,icon="face")
                    plane_panel.bind_button(self.w,self.rows["planes"])
                    self.planes_summary_reason=label("","muted",True)
                    self.planes_summary_reason.setContentsMargins(10,0,8,0)
                    self.planes_summary_reason.hide()
                    col.addWidget(self.planes_summary_reason)
                for i,(pin,row) in enumerate(zip(state.pins,inspection.pinned(doc.primary,state.pins))):
                    entry("pin"+str(i),pin.name or " → ".join(row["labels"]),inspection.caption(row),
                          lambda p=pin:self.w.tools.pair.begin(p))
                if center_available:
                    entry("measure","Measure centers…","",lambda:self.w.tools.pair.begin())
        compact_links=bool(doc.components and not inv and not self.w.pin)
        if compact_links:
            col.addSpacing(6)
            col.addWidget(rule())
            links=box(horizontal=True,spacing=0)
            links.addWidget(action("Attach inventory…",self.w.choose_inventory))
            links.addWidget(action("Link catalog item…",lambda:self.w.switch("catalog")))
            col.addLayout(links)
        else:
            group("Review details")
        if not doc.components:
            entry("material","Material    ·    "+(material or "Unknown"),
              "" if material else "Add a material label",lambda:self.open_detail("material"),not material)
        if inv:
            omitted=len(inv["omissions"])
            desc=f'{len(inv["records"])} records   ·   {omitted} omitted   ·   Rev {inv["revision"]}'
            entry("inventory",inv["name"],desc,lambda:self.open_detail("inventory"),bool(omitted))
            for i,issue in enumerate(d["proposal"]):
                if issue["topic"]=="geometry" and issue["features"]:
                    entry("issue"+str(i),issue["reason"]+"    ·    "+str(len(issue["features"])),"",
                          lambda v=issue:self.open_detail("geometry",v))
        elif not compact_links:
            entry("inventory","Attach inventory…","",lambda:self.w.choose_inventory())
        snap=self.w.pin
        if snap:
            entry("catalog",snap.details.name,"Catalog revision "+snap.revision+"    ·    "+snap.details.amount,
                  lambda:self.open_detail("catalog"))
        elif not compact_links:
            entry("catalog","Link catalog item…","",lambda:self.w.switch("catalog"))
        observed=d["inspection"]["observed"]
        status=d["inspection"]["comparison"]
        desc="STEP    ·    "+observed["sha256"][:12]
        if state.declaration:
            desc+="    ·    "+status
        if self.different:
            desc="Name differs from STEP header"
        entry("reference","Source evidence",desc,lambda:self.open_detail("reference"),
              self.different or status=="Labels differ")
        self.quick_note=W.QLineEdit()
        self.quick_note.setPlaceholderText("Add a review note")
        self.quick_note.setAccessibleName("Review note")
        self.quick_note.setMaxLength(240)
        self.quick_note.setText(state.note)
        # Cocoa accessibility sets the value directly, without a key event.
        self.quick_note.textChanged.connect(self.edit_note)
        col.addSpacing(5)
        col.addWidget(self.quick_note)
        col.addStretch()
        old=self.scroll.takeWidget()
        if old:
            old.deleteLater()
        self.adjust_rows()
        self.scroll.setWidget(content)
        self.scroll.verticalScrollBar().setValue(0)
        (self.browser.tree if self.browser else self.rows["geometry"]).setFocus(Qt.OtherFocusReason)
        plane_panel.sync(self.w)

    def adjust_rows(self):
        compact=self.height()<640
        if self.browser:
            rows=max(5,min(12,(self.height()-465)//27))
            self.browser.tree.setFixedHeight(2+27*rows)
        for row in self.rows.values():
            height=row.standard-(4 if compact else 0)
            if row.row_height!=height:
                row.row_height=height
                row.setStyleSheet(row.row_style.replace("HEIGHT",str(height-2)))

    def resizeEvent(self,event):
        super().resizeEvent(event)
        self.adjust_rows()

    def open_detail(self,topic,issue=None,picked=None,*,group_keys=()):
        self._plane_revision+=1
        self.page=topic
        self.section.bind(None)
        self.description.show()
        self.explanation.show()
        self.content.setCurrentWidget(self.detail)
        self.back.show()
        self.detail_action.hide()
        self.detail_action.setEnabled(True)
        self.trace_button.setEnabled(True)
        with C.QSignalBlocker(self.search):
            self.search.clear()
        self.search.setVisible(topic=="faces")
        self.w.tools.identity.setVisible(topic=="reference")
        self.from_here.hide()
        self.show_cam.hide()
        self.measure_planes.hide()
        self.planes_reason.hide()
        self.compare.setVisible(topic=="reference")
        self.verification.setVisible(topic=="reference" and bool(self.verification.text()))
        self.explanation.clear()
        self.w.viewport.set_selection(self.w.review_document())
        d=self.data
        source=d["source"]
        inv=d["inventory"]
        geo=d["geometry"]
        self.entries=[]
        self.issue=issue
        self.title.setText(topic.capitalize())
        self.items.setAccessibleName(topic.capitalize()+" evidence")
        short=lambda value:self.description.fontMetrics().elidedText(value,Qt.ElideMiddle,215)
        self.items.hide()
        if topic=="geometry":
            summary=dimensions(geo["size_mm"])+"   ·   "+str(geo["faces"])+" faces"
            note=f'{number(geo["volume_mm3"])} mm³   ·   {short(source["name"])}'
            self.description.setText((issue["reason"]+"\n" if issue else "")+summary+"\n"+note)
            focus=set(issue["features"] if issue else group_keys)
            self.entries=[r for r in self.features if not focus or r["key"] in focus]
            titles=[]
            for r in self.entries:
                dims=r["dimensions_mm"]
                size=dims.get("diameter",dims.get("width"))
                titles.append(r["label"]+(f"    {size:.6g} mm" if size else ""))
            if not titles:
                self.explanation.setPlainText("No classified features. Inspect the original solid in Setup.")
            self.detail_action.setText("Inspect in setup")
            self.detail_action.show()
        elif topic=="faces":
            body=self.w.doc.primary
            self.description.setText("Individual STEP surfaces   ·   "+str(geo["faces"])+" faces")
            self.entries=[dict(key=f"face:{i}",number=i+1,kind=face["kind"],face_ids=[i])
                          for i,face in enumerate(body.mesh["faces"])]
            titles=[f'Face {row["number"]}    ·    {row["kind"]}' for row in self.entries]
            if picked is None:
                picked=self.w.doc.selection
            self.detail_action.setText("Inspect in setup")
            self.detail_action.show()
        elif topic=="inventory":
            self.detail_action.setText("Replace inventory…" if inv else "Import inventory…")
            self.detail_action.show()
            if inv:
                self.description.setText(f'{short(inv["name"])}\n{short(inv["library_id"]+"   ·   Rev "+inv["revision"])}   ·   {inv["units"]}\n'
                                         f'{len(inv["records"])} accepted   ·   {len(inv["omissions"])} omitted')
                self.entries=inv["records"]+inv["omissions"]
                titles=[str(r["position"])+"    "+(r["label"] if "id" in r else r["reason"]) for r in self.entries]
            else:
                self.description.setText("No records attached")
                self.explanation.setPlainText("Import a Create Mill library JSON or map the columns and units of a CSV. Only exact nominal dimensions are compared.")
        elif topic=="catalog":
            item=d["catalog"]["item"]
            info=item["details"]
            self.description.setText("Pinned revision "+item["revision"]+"   ·   "+info["category"])
            self.explanation.setPlainText(
                info["name"]+"\n"+(info["reference"] or "No item reference")+"\n\nQuantity   "+
                self.w.pin.details.amount+"\n\n"+(catalog_library.display_note(self.w.pin.details)[0] or "No description")+
                "\n\nItem ID\n"+item["item_id"]+
                "\n\nThis snapshot stays with the receipt. Current catalog status is separate.")
            self.detail_action.setText("Open catalog")
            self.detail_action.show()
        elif topic=="material":
            value=d["material"]["value"]
            self.description.setText(short(value) if value else "Unknown")
            self.explanation.setPlainText(("Declared in Setup. Source field  ·  setup.material\n\n"+value)
                if value else "Setup has no material label. No material was inferred from shape, filename or inventory.")
            self.detail_action.setText("Edit material")
            self.detail_action.show()
        else:
            self.title.setText("Source evidence")
            self.refresh_evidence()
            self.detail_action.setText("Documented identity…")
            self.detail_action.show()
        if self.entries:
            with C.QSignalBlocker(self.items):
                self.items.clear()
                for title,r in zip(titles,self.entries):
                    item=W.QListWidgetItem(title)
                    if "face_ids" in r:
                        item.setIcon(geometry_icon("face" if topic=="faces" else r["kind"]))
                    self.items.addItem(item)
            self.items.setMinimumHeight(40)
            self.items.setMaximumHeight(max(45,min(310,len(self.entries)*36+4)))
            self.items.show()
            if topic=="geometry" and picked is None:
                picked=self.w.doc.selection
            index=next((i for i,r in enumerate(self.entries) if r.get("key")==picked),0)
            if topic=="inventory" and issue and inv["omissions"]:
                index=len(inv["records"])
            self.items.setCurrentRow(index)
            self.items.setFocus()
        else:
            self.detail_action.setFocus()
        self.detail_action.setAccessibleName(self.detail_action.text())
        navigation.sync_openings(self.w)
        plane_panel.sync(self.w)

    def show_entry(self,index):
        if self.page=="faces":
            self._plane_revision+=1
        if not self.entries or not 0<=index<len(self.entries):
            plane_panel.sync(self.w)
            return
        row=self.entries[index]
        v=self.w.viewport
        v._selected_id=None
        faces=[]
        if self.page=="geometry":
            self.w.inspect_selection(row["key"])
            faces=row["face_ids"]
            bore=v.bore if v.bore and v.bore.key==row["key"] else None
            # Keep the original, scrollable evidence for questions and
            # comparisons. A clean solid gets the dimensioned local section.
            detailed=bool(bore and not self.issue and not self.w.stock)
            self.section.bind(bore if detailed else None)
            self.description.setVisible(not detailed)
            self.explanation.setVisible(not detailed)
            self.title.setText(bore.kind if detailed else "Geometry")
            self.items.setMaximumHeight(42 if detailed else max(45,min(310,len(self.entries)*36+4)))
            self.items.scrollToItem(self.items.currentItem())
            dims=row["dimensions_mm"]
            values="\n".join(f"{k.replace('_',' ').capitalize()}    {n:.6g} mm" for k,n in dims.items())
            ids=", ".join(row["record_ids"])
            face_numbers=", ".join(str(n+1) for n in faces)
            basis={"none":"No equal nominal width or diameter","ambiguous":"Multiple equal nominal records",
                   "single":"One equal nominal record","unassessed":"Outside nominal comparison"}.get(
                       row["comparison"],row["basis"])
            key=row["key"]
            body=self.w.doc.primary
            item=body.index.items[key]
            anchors=tuple(inspection.anchors(body))
            self.from_here.setVisible(key in anchors and len(anchors)>1 and self.w.doc.view=="model")
            center=""
            if key in anchors:
                center="Center    "+",  ".join(f"{v:.3f}" for v in item.center_mm)+" mm\n"
            info=center+values
            if self.w.stock:
                info+="\n\n"+basis
            if ids:
                info+="\nRecord IDs   "+ids
            info+="\nFaces   "+face_numbers
        elif self.page=="faces":
            self.w.inspect_selection(row["key"])
            faces=row["face_ids"]
            face=self.w.doc.primary.mesh["faces"][faces[0]]
            values=[f'{row["kind"]}    ·    {number(face["area"])} mm²']
            if "radius" in face:
                values.append(f'Radius    {number(face["radius"])} mm')
            for name in ("axis","normal"):
                if name in face:
                    values.append(name.title()+"    "+",  ".join(number(n) for n in face[name]))
            values+=["", "Bounds in model coordinates"]
            for k,axis in enumerate("XYZ"):
                values.append(f'{axis}    {number(face["bounds"][k])} to {number(face["bounds"][k+3])} mm')
            matched=[r["label"] for r in self.features if faces[0] in r["face_ids"]]
            values+=["",", ".join(matched) or "No recognized feature on this face"]
            info="\n".join(values)
        elif "id" in row:
            linked=[f for f in self.features if row["id"] in f["record_ids"]]
            faces=sorted({n for r in linked for n in r["face_ids"]})
            matches=", ".join(r["label"] for r in linked) or "None"
            info=(f'{row["label"]}   ·   ID {row["id"]}\nRecord {row["position"]}   ·   {row["kind"]}'
                  f'   ·   {row["nominal_mm"]} mm\nEqual nominal dimensions   {matches}')
        else:
            info=f'Record {row["position"]} omitted\n{row["reason"]}'
        self.explanation.setPlainText(info)
        if self.page!="geometry":
            v.bore=None
        v.set_overlay(self.w.generation,faces,(),None)
        navigation.sync_openings(self.w)
        plane_panel.sync(self.w)

    def on_action(self):
        if self.entries and self.items.currentRow()<0:
            return
        if self.page not in ("inventory","reference") and not self.w.tools.pair.confirm_transition():
            return
        if self.page=="material":
            self.w.show_brief(False)
            self.w.inspector_button.setChecked(True)
            self.w.toggle_inspector()
            self.w.material.setFocus()
            self.w.material.selectAll()
        elif self.page=="inventory":
            self.w.choose_inventory()
        elif self.page=="catalog":
            self.w.switch("catalog")
        elif self.page=="reference":
            self.w.edit_document()
        else:
            key=self.entries[self.items.currentRow()]["key"] if self.entries else "part"
            self.w.show_brief(False)
            self.w.select(key)

    def trace(self):
        d=self.data
        index=self.items.currentRow()
        record=self.entries[index] if self.entries and index>=0 else None
        origin=dict(source=d["source"],revision_sha256=d["revision_sha256"],scope=d["scope"])
        origin["header"]=self.header
        if "inspection" in d:
            origin["inspection"]=d["inspection"]
        if self.issue:
            origin["question"]=self.issue
        if self.page=="geometry":
            origin["geometry"]={k:v for k,v in d["geometry"].items() if k!="features"}
            origin["feature"]=record
        elif self.page=="inventory":
            origin["record"]=record
        elif self.page=="faces":
            if record is None:
                return origin
            face=self.w.doc.primary.mesh["faces"][record["number"]-1]
            origin["surface"]=dict(number=record["number"],
                    **{k:face[k] for k in ("kind","bounds","area","axis","normal","radius") if k in face})
        else:
            origin[self.page]=d[self.page]
        inv=d["inventory"]
        if inv and self.page in ("geometry","inventory"):
            origin["inventory"]={k:v for k,v in inv.items() if k not in ("records","omissions")}
            if self.page=="geometry" and record:
                ids=set(record["record_ids"])
                origin["records"]=[r for r in inv["records"] if r["id"] in ids]
        return origin

    def trace_dialog(self):
        if self.entries and self.items.currentRow()<0:
            return
        evidence=self.trace()
        source=evidence["source"]
        feature=evidence.get("feature")
        stock=evidence.get("inventory")
        record=evidence.get("record")
        dialog=W.QDialog(self)
        dialog.setWindowTitle("Source evidence")
        dialog.resize(644,515)
        col=box(dialog,margins=(22,20,22,20),spacing=12)
        title=feature["label"] if feature else self.page.capitalize()
        col.addWidget(label(title+"   ·   Source evidence","heading"))
        pages=W.QStackedWidget()
        col.addWidget(pages,1)
        panel=W.QScrollArea()
        panel.setWidgetResizable(True)
        panel.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        paper=W.QWidget()
        panel.setWidget(paper)
        pages.addWidget(panel)
        fields=box(paper,margins=(0,0,12,4),spacing=10)

        def fact(name,value):
            row=box(horizontal=True,spacing=12)
            key=label(name,"muted")
            key.setFixedWidth(132)
            row.addWidget(key,0,Qt.AlignTop)
            txt=label(str(value),"",True)
            txt.setTextInteractionFlags(Qt.TextSelectableByMouse|Qt.TextSelectableByKeyboard)
            if name.endswith("SHA-256"):
                txt.setStyleSheet("font-family:Menlo;font-size:11px")
                txt.setText(str(value)[:32]+"\n"+str(value)[32:])
            row.addWidget(txt,1)
            fields.addLayout(row)

        fact("STEP file",source["name"])
        fact("Header name",self.header.get("declared_file","Unavailable"))
        fact("Header date",self.header.get("declared_time","Unavailable"))
        if self.w.doc.inspection:
            for row in inspection.pinned(self.w.doc.primary,self.w.doc.inspection.pins):
                fact(row["name"] or "Centers"," → ".join(row["labels"])+"\n"+
                     inspection.caption(row)+"\n"+inspection.offsets(row))
        fact("Source units",source["unit"])
        if "surface" in evidence:
            face=evidence["surface"]
            fact("Model face",str(face["number"])+"   ·   "+face["kind"])
            fact("Area",number(face["area"])+" mm²")
        if feature:
            fact("Observed",feature["basis"])
            fact("Model faces",", ".join(str(i+1) for i in feature["face_ids"]))
            fact("Record IDs",", ".join(feature["record_ids"]) or "None")
        if self.page=="material":
            fact("Setup material",evidence["material"]["value"] or "No label supplied")
        if self.page=="catalog":
            pinned=evidence["catalog"]
            item=pinned["item"]
            fact("Catalog ID",item["catalog_id"])
            fact("Item ID",item["item_id"])
            fact("Item",item["details"]["name"])
            fact("Reference",item["details"]["reference"] or "Unspecified")
            fact("Revision",item["revision"])
            note,source_hash=catalog_library.display_note(self.w.pin.details)
            if source_hash:
                fact("Library details",note)
                fact("Recorded SHA-256",source_hash)
            fact("Quantity",self.w.pin.details.amount)
            fact("Item SHA-256",pinned["sha256"])
        if self.page=="reference":
            fact("Reference",evidence["reference"]["label"])
            observed=evidence["inspection"]["observed"]
            fact("Original reader SHA-256" if observed["reader"]=="qcam.xde/1" else "Reader SHA-256",
                 observed["reader_sha256"])
            if "bounds" in observed:
                fact("Bounds",observed["bounds"])
            fact("Compatibility","E0   ·   Unverified")
        if stock:
            fields.addWidget(rule())
            fact("Inventory",stock["name"])
            fact("Revision",stock["library_id"]+"   ·   "+stock["revision"])
            if record:
                fact("Source record",record["position"])
                if "id" in record:
                    fact("Record ID",record["id"])
            fact("Inventory SHA-256",stock["source_sha256"])
        fields.addWidget(rule())
        fact("STEP SHA-256",source["sha256"])
        fact("Geometry SHA-256",source["geometry_sha256"])
        fact("Review SHA-256",evidence["revision_sha256"])
        fields.addStretch()
        raw=W.QPlainTextEdit()
        raw.setReadOnly(True)
        raw.setTabChangesFocus(True)
        raw.setAccessibleName("Exact local source trace")
        raw.setFont(G.QFontDatabase.systemFont(G.QFontDatabase.FixedFont))
        raw.setPlainText(json.dumps(evidence,ensure_ascii=False,indent=2))
        pages.addWidget(raw)
        footer=box(horizontal=True)
        def toggle():
            data=pages.currentIndex()==0
            pages.setCurrentIndex(1 if data else 0)
            switch.setText("Summary" if data else "Exact data")
            switch.setAccessibleName(switch.text())
        switch=action("Exact data",toggle)
        footer.addWidget(switch)
        footer.addStretch()
        footer.addWidget(action("Done",dialog.accept,"main"))
        col.addLayout(footer)
        dialog.exec()
        dialog.deleteLater()

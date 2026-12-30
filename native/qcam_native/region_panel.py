"""Search a solid's observed profiles and trimmed floors independently of coverage."""
from dataclasses import dataclass
from html import escape
from math import atan2, degrees

from qcam_core import regions, stepped_profiles
from .orbit_view import OrbitView, VIEWS
from .qt_compat import Qt, QtCore as C, QtGui as G, QtWidgets as W, QShortcut
from .region_canvas import RegionCanvas, value
from .setup_widgets import WorkspaceDialog, action, box, group, label, rule
from .studio import decorate, icon
from .navigation import brand


def _elastic(item):
    item.setSizePolicy(W.QSizePolicy.Ignored,W.QSizePolicy.Preferred)
    return item


def _dim(v):
    return value(v)+" mm"


def _vector(v):
    return "   ".join(value(x) for x in v)


def _faces(ids):
    return "  ·  ".join(f"F{i+1}" for i in ids)


def _count(n,noun):
    return f"{n} {noun}"+("s" if n!=1 else "")


def checked_report(body):
    """Reject inconsistent stepped observations while retaining independent floors."""
    report = regions.inspect(body)
    staged = report and report["staged"]
    if not staged or not staged["openings"]:
        return report, ()
    try:
        profiles = stepped_profiles.verified(body)
    except ValueError:
        profiles = None
    if not profiles or [profile.target() for profile in profiles] != staged["openings"]:
        # A display copy only. Never change the original receipt or infer an
        # assessed zero from a failed identity check.
        return dict(report, staged=dict(staged, openings=[], unavailable=True)), None
    return report, profiles


def summary(report):
    if not report or not (report["staged"] or report["floors"]):
        return ""
    staged,floors = report["staged"],report["floors"]
    profiles = _count(len(staged["openings"]), "profile") if staged else "Profiles unknown"
    if staged and staged.get("unavailable"):
        profiles = "Profiles unavailable"
    return "   ·   ".join([profiles, _count(len(floors["floors"]), "floor") if floors else "Floors unknown"])


@dataclass(frozen=True)
class Entry:
    group: str
    name: str
    faces: tuple
    detail: tuple
    target: dict | None
    reason: str = ""

    def search(self):
        return " ".join((self.group,self.name,_faces(self.faces),self.reason,
                         *(item for pair in self.detail for item in pair))).casefold()


def _opening_entries(staged, *, directed=False):
    for item in staged["openings"] if staged else ():
        a,b = item["stages"]
        ids = (a["face"],b["face"])
        details = [("Entry diameter","Ø "+_dim(a["start_diameter_mm"])),
                   ("Entry depth",_dim(a["depth_mm"]))]
        if a["kind"]=="cone":
            angle = 2*degrees(atan2(a["start_diameter_mm"]-a["end_diameter_mm"],2*a["depth_mm"]))
            details.append(("Included angle",value(angle)+"°"))
        else:
            ids += (item["shoulder_face"],)
            details.append(("Shoulder",f'F{item["shoulder_face"]+1}'))
        if directed:
            details.insert(0, ("Entry wall", f'F{a["face"] + 1} · {a["kind"]}'))
            if a["kind"] == "cone":
                details.insert(2, ("Cone exit diameter", "Ø " + _dim(a["end_diameter_mm"])))
            details.append(("Pilot wall", f'F{b["face"] + 1} · {b["kind"]}'))
        details.extend([("Pilot diameter","Ø "+_dim(b["start_diameter_mm"])),
                        ("Pilot depth",_dim(b["depth_mm"])),
                        ("Total depth",_dim(a["depth_mm"]+b["depth_mm"])),
                        ("Profile volume",value(item["volume_mm3"])+" mm³"),
                        ("Entry center  ·  mm",_vector(item["entry_mm"])),
                        ("Outward axis",_vector(item["axis"])),
                        ("Entry / exit",_faces((item["entry_face"],item["exit_face"])))])
        yield Entry("Openings",item["kind"].capitalize(),ids,tuple(details),item)


def _entries(report,mesh):
    seen = set()
    staged,floors = report["staged"], report["floors"]
    for entry in _opening_entries(staged):
        seen.update(entry.faces)
        yield entry
    for item in sorted(floors["floors"] if floors else (),key=lambda r:r["kind"]):
        ids = [item["face"]]
        caps=item["islands"]
        sides=item["outer"]
        details = [("Floor Z",_dim(item["z_mm"])),
                   ("Trimmed area",value(item["area_mm2"])+" mm²"),
                   ("Boundary edges",str(len(item["boundary_edges"]))),
                   ("Rising sides",str(sum(s["sense"]=="rise" for s in sides))),
                   ("Falling sides",str(sum(s["sense"]=="drop" for s in sides)))]
        for cap in caps:
            ids.append(cap["cap"])
            details.extend([(f'Island F{cap["cap"]+1}',_dim(cap["height_mm"])+" high"),
                            ("Cap area",value(cap["area_mm2"])+" mm²")])
        seen.update(ids)
        name={"island":"Island floor","open":"Open floor","walled":"Walled floor"}[item["kind"]]
        yield Entry("Floors",name,tuple(ids),tuple(details),item,item["reason"] or "")
    for name,rows in (("Opening",staged),("Floor",floors)):
        for row in rows["excluded"] if rows else ():
            ids=tuple(row["faces"]) if "faces" in row else (row["face"],)
            seen.update(ids)
            yield Entry("Excluded",name+" check",ids,(),None,row["reason"])
    for index,face in enumerate(mesh["faces"]):
        if index not in seen:
            yield Entry("Other faces",face["kind"],(index,),(),None,
                        "No available profile or floor classification for this face.")


def match_entry(entries,faces):
    """Return a single owning observation, or no link for ambiguous walls."""
    requested=frozenset(faces)
    if not requested:
        return None
    hits=[(i,requested.intersection(entry.faces)) for i,entry in enumerate(entries)
          if not requested.isdisjoint(entry.faces)]
    if len(hits)!=1:
        return None
    index,overlap=hits[0]
    if len(overlap)>1 and overlap!=set(entries[index].faces):
        return None
    return index,next(iter(overlap)) if len(overlap)==1 else None


class RegionDialog(WorkspaceDialog):
    def __init__(self,parent,body,*,design=False):
        super().__init__(parent)
        self.body = body
        self._design = design
        self.report, self.profiles = checked_report(body)
        if design:
            profiles = self.profiles
            if not profiles:
                raise ValueError("Stepped profiles are unavailable for this model.")
            self.entries = tuple(_opening_entries(self.report["staged"], directed=True))
            if len(self.entries) != len(profiles) or any(
                    entry.faces != profile.faces or entry.target != profile.target()
                    for entry, profile in zip(self.entries, profiles)):
                raise ValueError("Stepped profile faces do not match the original STEP evidence.")
        else:
            if not summary(self.report):
                raise ValueError("Profile and floor checks are unavailable for this model.")
            self.entries = tuple(_entries(self.report,body.mesh))
        self.current = self.selected = None
        self.setWindowTitle("Design geometry" if design else "CAM geometry")
        host=parent.window()
        while host.parentWidget() is not None and host.parentWidget().window() is not host:
            host=host.parentWidget().window()
        self.resize(min(1380,max(900,host.width()-24)), min(890,max(600,host.height()-32)))
        col = box(self,spacing=0)
        self._header(col)
        middle = box(horizontal=True,spacing=0)
        self._tree(middle)
        self._canvas(middle)
        self._inspector(middle)
        col.addLayout(middle,1)
        footer = W.QWidget()
        footer.setObjectName("statusBar")
        foot = box(footer,True,(13,7,13,7),10)
        self.note = _elastic(label("", "muted"))
        foot.addWidget(self.note,1)
        foot.addWidget(label("STEP    "+self.report["sha256"][:12],"muted"))
        col.addWidget(footer)
        self.find = QShortcut(G.QKeySequence("Ctrl+F"),self)
        self.find.activated.connect(self.focus_query)
        self._adapt()
        self.refresh()
        self.query.setFocus()

    def locate(self,faces):
        match=match_entry(self.entries,faces)
        if match is None:
            return False
        index,face=match
        return self._locate(index, face)

    def locate_profile(self, profile):
        """Initial Design selection requires the complete directed observation."""
        if not self._design:
            return False
        target = profile.target()
        matches = [index for index, entry in enumerate(self.entries)
                   if entry.group == "Openings" and entry.faces == profile.faces and entry.target == target]
        return len(matches) == 1 and self._locate(matches[0], None)

    def _locate(self,index,face):
        self.query.clear()
        row=self.rows[index]
        row.parent().setExpanded(True)
        self.tree.setCurrentItem(row)
        self.tree.scrollToItem(row)
        if face is None and self._design and self.selected is not None:
            self.face.setCurrentIndex(0)
        elif face is not None:
            self.select_face(face)
        return self.current==index and self.selected==face

    def _header(self,col):
        top = W.QWidget()
        top.setObjectName("workBar")
        bar = box(top,True,(16,9,12,9),9)
        brand(bar)
        bar.addWidget(label(("Design" if self._design else "CAM") + "    /    Geometry","heading"))
        bar.addWidget(label("›","separator"))
        self.filename = _elastic(label())
        self.filename.setToolTip(escape(self.body.name))
        bar.addWidget(self.filename,1)
        counts = _count(len(self.entries), "verified profile") if self._design else summary(self.report)
        bar.addWidget(label(counts,"breadcrumb"))
        bar.addSpacing(7)
        self.close_button = decorate(action("",self.reject,tip="Close " + self.windowTitle()),"close","#303847",18)
        bar.addWidget(self.close_button)
        col.addWidget(top)
        tools = W.QWidget()
        tools.setObjectName("viewBar")
        bar = box(tools,True,(9,5,9,5),5)
        self.tree_toggle = decorate(action("Features",self._panels,tip="Show geometry list"),"tree")
        self.inspect_toggle = decorate(action("Inspector",self._panels,tip="Show measured dimensions"),"inspector")
        for toggle,key in ((self.tree_toggle,"Ctrl+Alt+M"),(self.inspect_toggle,"Ctrl+Alt+I")):
            toggle.setCheckable(True)
            toggle.setChecked(True)
            toggle.setShortcut(key)
        bar.addWidget(self.tree_toggle)
        bar.addWidget(rule(True))
        self.local = decorate(action("Detail",lambda:self.show_view(True),tip="Show local geometry"),"cut")
        self.whole = decorate(action("Part",lambda:self.show_view(False),tip="Locate faces on the STEP"),"setup")
        self.views = group([self.local,self.whole])
        bar.addWidget(self.local)
        bar.addWidget(self.whole)
        bar.addSpacing(6)
        self.heading = _elastic(label("","muted"))
        bar.addWidget(self.heading,1)
        self.camera = W.QComboBox()
        self.camera.setAccessibleName("Part orientation")
        self.camera.addItems(["Entry",*VIEWS,"Custom"])
        self.camera.model().item(self.camera.count()-1).setEnabled(False)
        self.camera.activated.connect(self.orient)
        bar.addWidget(self.camera)
        self.frame = action("Focus",lambda:self.part.frame_selection(),tip="Frame selected faces   F")
        bar.addWidget(self.frame)
        self.fit_button = decorate(action("Fit",self.fit,tip="Fit geometry"),"fit")
        bar.addWidget(self.fit_button)
        bar.addWidget(rule(True))
        bar.addWidget(self.inspect_toggle)
        col.addWidget(tools)

    def _tree(self,row):
        self.sidebar = W.QWidget()
        col = box(self.sidebar,margins=(10,14,10,12),spacing=8)
        col.addWidget(label("  GEOMETRY", "eyebrow"))
        self.query = W.QLineEdit()
        self.query.addAction(icon("search"),W.QLineEdit.LeadingPosition)
        self.query.setClearButtonEnabled(True)
        self.query.setMaxLength(100)
        self.query.setPlaceholderText("Type, size or face")
        self.query.setToolTip("Enter F and the face number for an exact match. Combine it with a type or size.")
        self.query.setAccessibleName("Find a profile type, dimension, wall or shoulder" if self._design
                                     else "Find a type, dimension, face or exclusion")
        self.query.textChanged.connect(self.refresh)
        self.query.returnPressed.connect(self.focus_tree)
        col.addWidget(self.query)
        self.tree = W.QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setIndentation(12)
        self.tree.setAccessibleName("Verified stepped profiles" if self._design
                                    else "Detected geometry and unchecked faces")
        self.tree.setUniformRowHeights(not self._design)
        self.tree.currentItemChanged.connect(self._pick)
        col.addWidget(self.tree,1)
        col.addWidget(rule())
        self.account = label("", "muted", True)
        col.addWidget(self.account)
        row.addWidget(self.sidebar)
        self.left_rule = rule(True)
        row.addWidget(self.left_rule)

    def _canvas(self,row):
        self.pages = W.QStackedWidget()
        self.canvas = RegionCanvas(self.body.mesh)
        if self._design:
            self.canvas.setAccessibleName("Directed section of the original STEP opening")
            self.canvas.setToolTip("Pick the entry or pilot stage. Drag to pan. Wheel or +/− to zoom. Home to fit.")
        self.canvas.picked.connect(self.select_face)
        self.pages.addWidget(self.canvas)
        self.part = OrbitView()
        self.part.cameraChanged.connect(self.camera.setCurrentText)
        if not self.part.set_part(self.body.mesh,1):
            raise ValueError("Cannot show this model.")
        self.part.facePicked.connect(self._pick_model)
        self.pages.addWidget(self.part)
        self.empty = label("No geometry matches. Clear the filter to see the full part.","muted",True)
        self.empty.setAlignment(Qt.AlignCenter)
        self.pages.addWidget(self.empty)
        row.addWidget(self.pages,1)

    def _inspector(self,row):
        self.right_rule = rule(True)
        row.addWidget(self.right_rule)
        self.inspector = W.QScrollArea()
        self.inspector.setWidgetResizable(True)
        self.inspector.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        body = W.QWidget()
        self.inspector.setWidget(body)
        col = box(body,margins=(15,15,15,15),spacing=8)
        col.addWidget(label("OBSERVATION","eyebrow"))
        self.title = label("", "big", True)
        col.addWidget(self.title)
        self.face = W.QComboBox()
        self.face.setAccessibleName("Highlight a face")
        self.face.setMinimumContentsLength(8)
        self.face.setSizeAdjustPolicy(W.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.face.currentIndexChanged.connect(self._face_choice)
        col.addWidget(self.face)
        self.reason = label("", "warning",True)
        col.addWidget(self.reason)
        col.addWidget(rule())
        self.metrics = box(spacing=8)
        col.addLayout(self.metrics)
        col.addStretch()
        col.addWidget(rule())
        col.addWidget(label("Geometry only", "heading"))
        if self._design:
            col.addWidget(label("Local view of the original STEP solid.", "muted", True))
        col.addWidget(label("These measurements do not add tool coverage or verify access and clearance.",
                            "muted",True))
        row.addWidget(self.inspector)

    def _adapt(self):
        compact = self.width()<1100
        self.sidebar.setFixedWidth(208 if compact else 240)
        self.inspector.setFixedWidth(253 if compact else 285)
        self.filename.setText(self.filename.fontMetrics().elidedText(self.body.name,Qt.ElideMiddle,
                                                                    max(60,self.width()-580)))

    def resizeEvent(self,event):
        super().resizeEvent(event)
        if hasattr(self,"inspector"):
            self._adapt()

    def _panels(self):
        self.sidebar.setVisible(self.tree_toggle.isChecked())
        self.left_rule.setVisible(self.tree_toggle.isChecked())
        self.inspector.setVisible(self.inspect_toggle.isChecked())
        self.right_rule.setVisible(self.inspect_toggle.isChecked())

    def focus_query(self):
        if not self.tree_toggle.isChecked():
            self.tree_toggle.click()
        self.query.setFocus()
        self.query.selectAll()

    def focus_tree(self):
        if self.tree.currentItem():
            self.tree.setFocus()

    def refresh(self,*_):
        terms=self.query.text().casefold().split()
        # A stage's entry/exit labels can reference other faces. Limit F# tokens
        # to faces selectable in this result, using the visible one-based IDs.
        ids=[int(t[1:])-1 for t in terms if t.startswith("f") and t[1:].isdecimal()]
        words=[t for t in terms if not (t.startswith("f") and t[1:].isdecimal())]
        self.query_face=ids[0] if ids else None
        prior=self.current
        self.rows = {}
        headers={}
        with C.QSignalBlocker(self.tree):
            self.tree.clear()
            for i,entry in enumerate(self.entries):
                if not all(face in entry.faces for face in ids):
                    continue
                if words:
                    text=entry.search()
                    if not all(t in text for t in words):
                        continue
                if entry.group not in headers:
                    header=W.QTreeWidgetItem(self.tree,[entry.group])
                    header.setFlags(header.flags() & ~Qt.ItemIsSelectable)
                    font=header.font(0)
                    font.setWeight(G.QFont.DemiBold)
                    header.setFont(0,font)
                    headers[entry.group]=header
                face=ids[0] if ids else entry.faces[0]
                caption = (entry.name + "\n" + _faces(entry.faces) if self._design
                           else f"{entry.name}   F{face + 1}")
                row=W.QTreeWidgetItem(headers[entry.group],[caption])
                row.setToolTip(0,escape(entry.name+"   "+_faces(entry.faces)+"   "+entry.reason))
                row.setData(0,Qt.UserRole,i)
                if entry.reason:
                    row.setForeground(0,G.QColor("#8f541b" if entry.group!="Other faces" else "#52647a"))
                self.rows[i]=row
            first = next(iter(self.rows),None)
            pick = prior if prior in self.rows else first
            for name,header in headers.items():
                header.setText(0,f"{name}   {header.childCount()}")
                header.setExpanded(bool(terms) or name in ("Openings","Floors")
                                   or (pick is not None and self.entries[pick].group==name))
            self.tree.setCurrentItem(self.rows.get(pick))
        self.show_entry(pick)
        if self._design:
            self.account.setText("Search by either wall or shoulder. Entry and exit planes are references.")
            return
        def line(key,title):
            data=self.report[key]
            if data and data.get("unavailable"):
                return title+" unavailable. Reopen the original STEP."
            return title+("   "+str(len(data["unclassified"])) if data else "   unavailable")
        self.account.setText("Unclassified faces\n"+line("staged","Opening check")+"\n"+line("floors","Floor check"))

    def _pick(self,item,*_):
        if item and item.data(0,Qt.UserRole) is not None:
            self.show_entry(item.data(0,Qt.UserRole))

    def show_entry(self,index):
        if index!=self.current and self.camera.currentText()=="Entry":
            self.part.keep_orientation()
        self.current = index
        self.selected = None
        self.inspector.verticalScrollBar().setValue(0)
        self.face.blockSignals(True)
        self.face.clear()
        while self.metrics.count():
            w = self.metrics.takeAt(0).widget()
            w.hide()
            w.deleteLater()
        entry = self.entries[index] if index is not None else None
        self.whole.setEnabled(bool(entry))
        self.local.setEnabled(bool(entry and entry.target))
        self.fit_button.setEnabled(bool(entry))
        self.frame.setVisible(False)
        self.camera.setVisible(False)
        self.title.setText(entry.name if entry else "No selection")
        self.reason.setText(entry.reason if entry else "")
        self.reason.setVisible(bool(entry and entry.reason))
        self.face.setVisible(bool(entry))
        self.canvas.bind(entry.target if entry else None)
        if entry is None:
            self.face.blockSignals(False)
            self.part.set_overlay(1,(),(),None)
            self.pages.setCurrentWidget(self.empty)
            self.note.setText("No matches")
            self.heading.clear()
            return
        if len(entry.faces)>1:
            self.face.addItem("All profile faces" if self._design else "All feature faces",None)
        roles = ("Entry wall", "Pilot wall", "Shoulder")
        for position, i in enumerate(entry.faces):
            kind=self.body.mesh["faces"][i]["kind"]
            caption = f"{roles[position]} ({kind})" if self._design else kind
            self.face.addItem(f"F{i+1}    ·    {caption}",i)
            self.face.setItemData(self.face.count()-1,f"STEP face index {i} in the terminal report",Qt.ToolTipRole)
        self.face.blockSignals(False)
        for name,text in entry.detail:
            piece=W.QWidget()
            horizontal = (self.fontMetrics().horizontalAdvance(name+"   "+text)<self.inspector.width()-50)
            col=box(piece,horizontal,spacing=3)
            field=label(name,"muted",True)
            col.addWidget(field,1)
            number=label(text,"",not horizontal)
            number.setTextInteractionFlags(Qt.TextSelectableByMouse)
            col.addWidget(number)
            self.metrics.addWidget(piece)
        self._face_choice()
        self.camera.model().item(0).setEnabled(bool(entry.target))
        if self.pages.currentWidget() is not self.part:
            self.part.look("Isometric")
        self.show_view(bool(entry.target))
        if self.query_face is not None:
            self.select_face(self.query_face)

    def _face_choice(self,*_):
        if self.current is None:
            return
        entry = self.entries[self.current]
        self.selected = self.face.currentData()
        if self._design:
            self.face.setToolTip(self.face.currentText())
            self.face.setAccessibleDescription(self.face.currentText())
        self.canvas.selected = self.selected
        self.canvas.update()
        self.part.set_overlay(1,entry.faces if self.selected is None else (self.selected,),(),None)
        if self.selected is not None and entry.target and self.selected==entry.target.get("shoulder_face"):
            self.show_view(False)
            self.orient(0)

    def select_face(self,index):
        if self.current is None or index not in self.entries[self.current].faces:
            return
        self.face.setCurrentIndex(self.face.findData(index))

    def _pick_model(self,generation,face):
        if generation!=1 or self.current is None:
            return
        if face not in self.entries[self.current].faces:
            index=next((i for i,e in enumerate(self.entries) if face in e.faces),None)
            if index is None:
                return
            if index not in self.rows:
                self.query.clear()
            self.tree.setCurrentItem(self.rows[index])
            self.tree.scrollToItem(self.rows[index])
        self.select_face(face)
        self.show_view(False)

    def show_view(self,local):
        if self.current is None:
            return
        entry = self.entries[self.current]
        self.camera.setVisible(not (local and entry.target))
        self.frame.setVisible(not (local and entry.target))
        if local and entry.target:
            self.pages.setCurrentWidget(self.canvas)
            self.local.setChecked(True)
            if "stages" in entry.target:
                self.heading.setText("Axial section    ·    mm")
                note="Entry above, pilot below    ·    Blue and teal show the two opening stages."
                if self._design:
                    note = "Original STEP    ·    " + note
            else:
                self.heading.setText("Top    ·    XY    ·    mm")
                note="Blue shows the trimmed floor. Amber marks protected islands. Outlines follow the display mesh."
        else:
            self.pages.setCurrentWidget(self.part)
            self.whole.setChecked(True)
            self.heading.setText("STEP solid")
            note="Click a face   ·   Drag to orbit   ·   Shift-drag to pan   ·   F to frame selection"
        self.note.setText(note)
        self.note.setToolTip(note)
        self.canvas.setAccessibleDescription(entry.name+"   "+_faces(entry.faces))

    def orient(self,index):
        if self.current is None:
            return
        target=self.entries[self.current].target
        axis=target.get("axis",(0,0,1)) if target else None
        self.part.look(self.camera.itemText(index),axis)

    def fit(self):
        if self.current is not None:
            self.pages.currentWidget().fit()

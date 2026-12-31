"""Local, explicit inventory declarations and step-level revision review."""
from copy import deepcopy
from pathlib import Path

from qcam_core import library_review as lib, part_review
from .coverage_view import CoverageView
from . import picker
from .qt_compat import QtWidgets as W, QtCore as C, Qt
from .review_panel import text, button, bar
from . import project

CATEGORIES = tuple((x.capitalize(),x) for x in lib.CATEGORIES)


def line(name):
    field = W.QLineEdit()
    field.setAccessibleName(name)
    field.setPlaceholderText(name)
    field.setClearButtonEnabled(True)
    return field


def choice(name):
    field = W.QComboBox()
    field.setAccessibleName(name)
    field.setSizeAdjustPolicy(W.QComboBox.AdjustToMinimumContentsLengthWithIcon)
    field.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Fixed)
    return field


def note(title):
    field = W.QPlainTextEdit()
    field.setReadOnly(True)
    field.setAccessibleName(title)
    field.setTabChangesFocus(True)
    field.setStyleSheet("background:#f5f6f7; color:#34373a; font-size:13px; padding:6px")
    return field


class LibraryPanel(W.QWidget):
    def __init__(self, review):
        super().__init__()
        self.r = review
        self.setObjectName("paper")
        self.mappings = []
        self.libraries = []
        self.bindings = {}
        self.rows, self.affected, self.deltas = {}, {}, {}
        self.blocked = False
        self.filter = ""
        self.picks = set()
        self.dialog = None
        self.setStyleSheet("""
            QPushButton {font-size:13px; padding:0 6px; min-height:29px}
            QTabBar::tab {font-size:13px; padding:6px 7px; color:#4e555a}
            QTabBar::tab:selected {color:#006951; background:#e6f3ef}
            QCheckBox {font-size:13px;color:#34373a}
            QComboBox {font-size:13px}
        """)
        col = W.QVBoxLayout(self)
        col.setContentsMargins(11,10,11,8)
        col.setSpacing(6)
        self.summary = text("", "title")
        self.summary.setMaximumHeight(42)
        col.addWidget(self.summary)
        self.origin = text("", "muted")
        col.addWidget(self.origin)
        actions = bar(col)
        self.import_button = button(actions, "Import…", self.choose_import)
        self.import_button.setToolTip("Import inventory CSV or Create Mill library")
        self.import_button.setAccessibleName("Import inventory CSV or library")
        self.compare = button(actions, "Compare…", lambda: self.choose_import(True))
        self.resume = button(actions, "Resume", self.resume_previous)
        self.reset = button(actions, "Reset", self.reset_library)
        self.pages = W.QTabWidget()
        self.pages.setElideMode(Qt.ElideNone)
        col.addWidget(self.pages, 1)
        self.features = W.QWidget()
        self.pages.addTab(self.features, "Features")
        box = W.QVBoxLayout(self.features)
        box.setContentsMargins(0,5,0,0)
        box.setSpacing(5)
        self.coverage = CoverageView()
        self.coverage.set_index(review.index)
        self.coverage.itemActivated.connect(self.activate)
        self.coverage.filterChanged.connect(self.filter_faces)
        box.addWidget(self.coverage, 1)
        self.empty = text("Choose a local inventory.", "muted")
        box.addWidget(self.empty)
        tools = bar(box)
        self.mark = button(tools, "Select", self.mark_feature)
        self.add = button(tools, "Add to review", self.add_marked, True)
        self.clear = button(tools, "Clear", self.clear_marks)
        self.records = W.QWidget()
        self.pages.addTab(self.records,"Records")
        stack = W.QVBoxLayout(self.records)
        stack.setContentsMargins(0,6,0,0)
        stack.setSpacing(5)
        self.search = line("Search ID, number, name or holder")
        self.search.textChanged.connect(self.list_records)
        stack.addWidget(self.search)
        self.assets = W.QListWidget()
        self.assets.setAccessibleName("Inventory records")
        self.assets.currentRowChanged.connect(self.row_detail)
        stack.addWidget(self.assets, 1)
        self.detail = note("Before and after")
        stack.addWidget(self.detail,1)
        self.info = button(bar(stack),"Source, omissions and changes…",self.source_detail)
        self.changes = W.QWidget()
        self.pages.addTab(self.changes,"Review changes")
        queue = W.QVBoxLayout(self.changes)
        queue.setContentsMargins(0,5,0,0)
        queue.setSpacing(5)
        self.counts = text("", "muted")
        queue.addWidget(self.counts)
        self.only = W.QCheckBox("Affected only")
        self.only.toggled.connect(self.list_steps)
        nav = bar(queue)
        nav.addWidget(self.only)
        nav.addStretch()
        self.prev = button(nav,"Previous",lambda: self.jump(-1))
        self.next = button(nav,"Next",lambda: self.jump(1))
        self.prev.setAccessibleName("Previous change")
        self.next.setAccessibleName("Next change")
        self.queue = W.QListWidget()
        self.queue.setAccessibleName("Steps by setup. Shift or Control selects several.")
        self.queue.setSelectionMode(W.QAbstractItemView.ExtendedSelection)
        self.queue.currentRowChanged.connect(self.queue_focus)
        self.queue.itemSelectionChanged.connect(self.enable_edit)
        queue.addWidget(self.queue,1)
        self.reason = note("Step link and review reason")
        self.reason.setFixedHeight(92)
        queue.addWidget(self.reason)
        self.edit = button(bar(queue),"Setup and links…",self.edit_steps,True)
        self.foot = text("Dimensions only · No tooling recommendation", "muted")
        col.addWidget(self.foot)
        self.pages.currentChanged.connect(self.page_changed)
        self.refresh()

    def page_changed(self, *_):
        self.r.pause()
        if self.pages.currentWidget() is self.changes:
            self.list_steps()

    def token(self):
        return self.r.identity, self.r.serial

    def current(self, token):
        return self.r.active and self.token()==token

    def warn(self, message):
        self.r.warn(message)

    def activate(self, key):
        if self.r.active and key in self.rows and not self.blocked and key!=self.r.selected:
            self.r.select(key)

    def filter_faces(self, value):
        self.filter = value
        self.paint_faces()

    def paint_faces(self):
        status = {}
        affected = set()
        keys = self.affected_keys()
        for k, row in self.rows.items():
            if self.blocked:
                break
            if self.filter in ("single","ambiguous","none","unassessed") and self.filter!=row["status"]:
                continue
            if self.filter=="affected" and k not in keys:
                continue
            for face in self.r.index.items[k].face_ids:
                status[face] = row["status"] if status.get(face,row["status"])==row["status"] else "mixed"
                if k in keys:
                    affected.add(face)
        self.r.viewport.set_coverage(self.r.identity[0],status,affected)

    def focus(self):
        key = self.r.selected
        if key in self.rows and not self.blocked:
            self.coverage.focus_item(key)
        self.mark.setEnabled(key in self.rows and not self.blocked)
        self.mark.setText("Deselect" if key in self.picks else "Select")
        self.clear.setEnabled(bool(self.picks))
        self.add.setText(f"Add {len(self.picks)} steps" if self.picks else "Add to review")
        self.add.setEnabled(bool(self.picks or key in self.rows) and not
                            (self.blocked or self.r.draft or len(self.r.steps)+max(1,len(self.picks))>100))
        self.queue.setEnabled(not self.r.draft and not self.blocked)
        self.prev.setEnabled(bool(self.affected) and not self.r.draft and not self.blocked)
        self.next.setEnabled(self.prev.isEnabled())
        self.enable_edit()

    def follow_step(self):
        if self.pages.currentWidget() is not self.changes:
            return
        # A queue click already owns its multi-selection. Only follow external seeks.
        item = self.queue.currentItem()
        if item is not None and item.data(Qt.UserRole)==self.r.cursor:
            return
        self.list_steps()

    def mark_feature(self):
        if self.r.selected in self.rows:
            self.picks.symmetric_difference_update({self.r.selected})
            self.focus()

    def clear_marks(self):
        self.picks.clear()
        self.focus()

    def add_marked(self):
        keys = self.picks.copy() or {self.r.selected}
        if self.blocked or not keys.issubset(self.rows):
            return False
        if not self.r.add_keys([k for k in self.r.keys if k in keys]):
            return False
        self.clear_marks()
        self.only.setChecked(False)
        self.pages.setCurrentWidget(self.changes)
        self.queue.blockSignals(True)
        self.queue.clearSelection()
        first = len(self.r.steps)-len(keys)
        for i in range(self.queue.count()):
            item = self.queue.item(i)
            item.setSelected(item.data(Qt.UserRole) is not None and item.data(Qt.UserRole)>=first)
        self.queue.blockSignals(False)
        self.enable_edit()
        return True

    def selected_steps(self):
        return sorted(item.data(Qt.UserRole) for item in self.queue.selectedItems() if item.data(Qt.UserRole) is not None)

    def enable_edit(self):
        selected = self.selected_steps()
        self.edit.setEnabled(bool(selected and self.libraries and not self.blocked and not self.r.draft))
        self.edit.setText("Setup and links…" if len(selected)<2 else f"Edit {len(selected)} steps…")

    def queue_focus(self, row):
        if row<0 or self.r.draft:
            return
        i = self.queue.item(row).data(Qt.UserRole)
        if i is not None:
            self.r.seek(i)
            self.show_reason(i)

    def jump(self, direction):
        indexes = [i for i,step in enumerate(self.r.steps) if step["id"] in self.affected]
        if not indexes or self.r.draft or self.blocked:
            return
        if direction<0:
            indexes.reverse()
        i = next((i for i in indexes if direction*(i-self.r.cursor)>0),indexes[0])
        self.r.seek(i)
        self.list_steps()
        self.queue.setFocus()

    def choose_import(self, compare=False):
        self.r.pause()
        token = self.token()
        path,_ = W.QFileDialog.getOpenFileName(self, "Compare revision" if compare else "Open local library",
                                              "", "Inventory (*.csv *.CSV *.json);;Inventory CSV (*.csv *.CSV);;Create Mill library (*.json)")
        if path and self.current(token):
            return self.import_path(path,compare)

    def csv_preview(self, data, compare=False):
        from .interchange_panel import InventoryDialog
        self.r.pause()
        try:
            dialog = InventoryDialog(self, data, compare)
        except ValueError:
            self.reject_library()
            return None
        dialog.finished.connect(dialog.deleteLater)
        self.dialog = dialog
        dialog.open()
        return dialog

    def import_path(self,path,compare=False):
        try:
            path = Path(path)
            if not path.is_file():
                raise ValueError
            with path.open("rb") as f:
                data = f.read(1048577)
        except (ValueError,OSError):
            self.reject_library()
            return False
        if path.suffix.lower()==".csv":
            return self.csv_preview(data,compare) is not None
        return self.import_bytes(data,compare)

    def reject_library(self):
        self.r.pause()
        self.r.serial += 1
        self.blocked = True
        self.refresh()
        self.warn("Library rejected. Resume the historical library or import a valid file.")

    def resume_previous(self):
        if self.libraries:
            self.r.pause()
            self.blocked = False
            self.r.serial += 1
            self.r.notice.hide()
            self.refresh()

    def confirm_replace(self):
        return not self.libraries or W.QMessageBox.question(self, "Replace local library",
            "Clear library revisions and step links? Geometry, measurements and review steps stay.",
            W.QMessageBox.Discard|W.QMessageBox.Cancel, W.QMessageBox.Cancel)==W.QMessageBox.Discard

    def reset_library(self):
        self.r.pause()
        token = self.token()
        if self.confirm_replace() and self.current(token):
            self.install([],{},True)

    def choose_save(self):
        token = self.token()
        self.r.pause()
        path,_ = W.QFileDialog.getSaveFileName(self,"Save full library review",picker.suggestion("Review", ".qlreview.json"),
                                               "Library review (*.qlreview.json)")
        if path and self.current(token):
            self.save_plan(path)

    def save_plan(self,path):
        r = self.r
        r.pause()
        if (self.blocked or not self.libraries or r.draft or r.anchor or not r.active
                or not str(path).lower().endswith(".qlreview.json")):
            self.warn("Resolve the draft or library first and use a new .qlreview.json name.")
            return False
        try:
            payload = lib.encode_plan(r.index, self.state(), self.libraries, self.bindings)
            project._publish(Path(path),payload)
        except (ValueError,OSError):
            self.warn("Could not save this review. Check the links and choose a new name.")
            return False
        r.dirty = False
        r.unsaved.clear()
        r.serial += 1
        self.warn("Saved a full local review with its inventory snapshots.")
        return True

    def state(self):
        return dict(steps=self.r.steps, fixture=self.r.fixture, measurement=self.r.measurement)

    def edit_steps(self):
        selection = self.selected_steps()
        if not selection or self.blocked or not self.libraries or self.r.draft:
            return
        self.r.pause()
        token = self.token()
        first = self.bindings[self.r.steps[selection[0]]["id"]]
        dialog = W.QDialog(self)
        dialog.setWindowTitle("Review step details")
        dialog.setMinimumWidth(470)
        dialog.setStyleSheet("QDialog {background:white}")
        col = W.QVBoxLayout(dialog)
        col.setContentsMargins(20,18,20,18)
        col.setSpacing(8)
        col.addWidget(text(f"Edit {len(selection)} selected step"+("s" if len(selection)>1 else ""), "title"))
        col.addWidget(text("Setup", "muted"))
        setup = choice("Setup")
        setup.setEditable(True)
        setup.addItems(list(dict.fromkeys(b["setup"] for b in self.bindings.values())))
        selected = [self.bindings[self.r.steps[i]["id"]] for i in selection]
        mixed = len({b["setup"] for b in selected})>1
        setup.setCurrentText("" if mixed else first["setup"])
        if mixed:
            setup.lineEdit().setPlaceholderText("Keep individual setups")
        col.addWidget(setup)
        col.addWidget(text("Review category","muted"))
        category = choice("Review category")
        for title, code in CATEGORIES:
            category.addItem(title,code)
        if len({b["category"] for b in selected})>1:
            category.insertItem(0,"Keep individual categories",None)
            category.setCurrentIndex(0)
        else:
            category.setCurrentIndex(category.findData(first["category"]))
        col.addWidget(category)
        col.addWidget(text("Link action","muted"))
        action = choice("Link action")
        action.addItems(["Keep current links","Link selected record","Unlink","Acknowledge change"])
        col.addWidget(action)
        records = choice("Stable record ID")
        records.addItem("Choose a local record",None)
        for key,record in self.latest.rows.items():
            records.addItem(self.describe(record),key)
        records.setEnabled(False)
        action.currentIndexChanged.connect(lambda i: records.setEnabled(i==1))
        col.addWidget(records)
        col.addWidget(text("Links identify inventory records only. Acknowledgement never restores a removed record.", "muted"))
        error = text("", "warning")
        col.addWidget(error)
        row = bar(col)
        row.addStretch()
        button(row,"Cancel",dialog.reject)
        def apply():
            if not self.current(token):
                dialog.reject()
                return
            mode = action.currentIndex()
            if mode==1 and records.currentData() is None:
                error.setText("Choose a record first.")
                return
            if self.edit_bindings(selection,None if mixed and not setup.currentText() else setup.currentText(),category.currentData(),
                                  ["keep","link","unlink","review"][mode],records.currentData()):
                dialog.accept()
            else:
                error.setText("Check the setup label and link. Resolve missing records by relinking or unlinking.")
        button(row,"Apply",apply,True)
        self.dialog = dialog
        dialog.finished.connect(dialog.deleteLater)
        dialog.open()
        setup.setFocus()

    def list_steps(self, *_):
        steps = self.r.steps
        self.queue.blockSignals(True)
        self.queue.clear()
        self.reason.clear()
        by_setup = {}
        for i,step in enumerate(steps):
            key = step["id"]
            if self.only.isChecked() and key not in self.affected:
                continue
            setup = self.bindings.get(key,{}).get("setup","No library")
            by_setup.setdefault(setup,[]).append(i)
        for name,indices in by_setup.items():
            heading = W.QListWidgetItem(name)
            heading.setFlags(Qt.NoItemFlags)
            self.queue.addItem(heading)
            for i in indices:
                step = steps[i]
                uid = step["id"]
                link = self.bindings.get(uid,{}).get("row_id")
                suffix = " · changed" if uid in self.affected else ""
                item = W.QListWidgetItem(f'{i+1}   {step["label"]}   ·   {link or "Unlinked"}{suffix}')
                item.setData(Qt.UserRole,i)
                self.queue.addItem(item)
                if i==self.r.cursor:
                    self.queue.setCurrentItem(item)
                    self.show_reason(i)
        self.queue.blockSignals(False)
        self.counts.setText(f"{len(self.affected)} affected · {len(steps)} steps   ·   Shift to select several"
                            if steps else "Select features, then add them to the review.")
        self.enable_edit()
        self.prev.setEnabled(bool(self.affected) and not self.blocked and not self.r.draft)
        self.next.setEnabled(self.prev.isEnabled())

    def affected_keys(self):
        return {s["item_key"] for s in self.r.steps if s["id"] in self.affected} | set(self.deltas)

    def show_reason(self,i):
        uid = self.r.steps[i]["id"]
        b = self.bindings.get(uid)
        if not b:
            self.reason.setPlainText("Load a library to assign a setup and record.")
            return
        category = next(title for title,code in CATEGORIES if code==b["category"])
        record = b["row_id"]
        info = [f'{b["setup"]} · {category}',f'{record or "Unlinked"} · {b["state"]}']
        if uid in self.affected:
            old = next(s["library"] for s in self.libraries
                       if s["library"].raw_sha256==b["library_sha256"])
            if old.library_id!=self.latest.library_id or record not in self.latest.rows:
                info.append(self.affected[uid])
            else:
                before, after = old.rows[record], self.latest.rows[record]
                for field, caption in (("nominal_mm","Nominal (mm)"), ("kind","Kind"),
                                       ("label","Label"), ("holder_label","Holder"), ("number","Number")):
                    a,c = getattr(before,field),getattr(after,field)
                    if a!=c:
                        info.append(f"{caption}   {a if a is not None else '—'} → {c if c is not None else '—'}")
                if self.r.steps[i]["item_key"] in self.rows:
                    status = self.rows[self.r.steps[i]["item_key"]]["status"]
                    info.append("Current correspondence · "+status)
        if record and record not in self.latest.rows:
            info.append("Missing record · Relink or unlink explicitly")
        self.reason.setPlainText("\n".join(info))

    def list_records(self,*_):
        self.assets.clear()
        self.detail.clear()
        if not self.libraries:
            return
        query = self.search.text().strip().casefold()
        before = self.before
        after = self.latest
        for key in sorted(set(before.rows)|set(after.rows)):
            row = after.rows.get(key) or before.rows[key]
            description = self.describe(row)
            if query and query not in (description+" "+str(row.holder_label or "")).casefold():
                continue
            item = W.QListWidgetItem(description)
            item.setData(Qt.UserRole,key)
            self.assets.addItem(item)
        if self.assets.count():
            self.assets.setCurrentRow(0)
        else:
            self.detail.setPlainText("No matching records.")

    def row_detail(self,i):
        if i<0:
            return
        key = self.assets.item(i).data(Qt.UserRole)
        self.detail.setPlainText(self.difference(key))

    def source_detail(self):
        self.r.pause()
        dialog = W.QDialog(self)
        dialog.setWindowTitle("Local inventory · Revision history")
        dialog.resize(570,480)
        layout = W.QVBoxLayout(dialog)
        doc = note("Inventory history and changes")
        layout.addWidget(doc)
        doc.setPlainText(self.report())
        button(bar(layout),"Close",dialog.accept)
        dialog.finished.connect(dialog.deleteLater)
        self.dialog = dialog
        dialog.open()

    @property
    def latest(self):
        return self.libraries[-1]["library"]

    @property
    def before(self):
        return self.libraries[-2]["library"] if len(self.libraries)>1 else self.latest

    def import_bytes(self,data,compare=False,origin="imported"):
        r = self.r
        if not r.active:
            return False
        r.pause()
        token = self.token()
        try:
            incoming = lib.read_library(data)
            if compare and not self.libraries:
                raise ValueError
            libraries = self.libraries.copy() if compare else []
            libraries.append(dict(origin=origin,library=incoming))
            bindings = deepcopy(self.bindings) if compare else {}
            result = self.analyze(libraries,bindings,r.steps)
            for uid in result["affected"]:
                bindings[uid]["state"] = "pending"
            lib.encode_plan(r.index,self.state(),libraries,bindings)
        except (ValueError,ArithmeticError,RecursionError) as error:
            self.reject_library()
            if "100,000" in str(error):
                self.warn("Coverage exceeds 100,000 feature × record pairs. Use a smaller inventory.")
            return False
        if (not compare and not self.confirm_replace()) or not self.current(token):
            return False
        self.install(libraries,bindings,True,result)
        if compare:
            self.only.setChecked(bool(self.affected))
            self.pages.setCurrentWidget(self.changes if self.affected else self.records)
            if self.affected:
                self.jump(1)
        else:
            self.pages.setCurrentWidget(self.features)
        return True

    def analyze(self,libraries,bindings,steps):
        libs = [entry["library"] for entry in libraries]
        return lib.impact(self.r.index,steps,bindings,libs[-2] if len(libs)>1 else libs[-1],
                          libs[-1],part=self.r.part,history=libs)

    def install(self,libraries,bindings,changed,result=None,rows=None):
        self.r.pause()
        if libraries:
            if rows is None:
                rows = lib.coverage(self.r.part,self.r.index,libraries[-1]["library"])
            if result is None:
                result = self.analyze(libraries,bindings,self.r.steps)
        self.rows = rows or {}
        self.mappings = [m for m in self.mappings if changed and
                         any(x["library"].raw_sha256==m["library_sha256"] for x in libraries)]
        self.libraries,self.bindings = libraries,bindings
        self.blocked = False
        self.picks.clear()
        self.only.blockSignals(True)
        self.only.setChecked(False)
        self.only.blockSignals(False)
        self.search.clear()
        self.filter = ""
        self.coverage.filter.setCurrentIndex(0)
        self.coverage.search.clear()
        self.r.notice.hide()
        if changed:
            self.r.change()
        self.sync_steps(result)

    def sync_steps(self,result=None):
        if self.libraries:
            self.bindings = {step["id"]: self.bindings.get(step["id"],dict(
                setup="Setup 1",category=lib.CATEGORIES[0],row_id=None,library_sha256=None,
                state="pending")) for step in self.r.steps}
            if result is None:
                result = lib.impact(self.r.index,self.r.steps,self.bindings,self.before,self.latest,part=self.r.part,
                                    history=[e["library"] for e in self.libraries])
        self.result = result or {}
        self.affected = self.result.get("affected",{})
        self.deltas = set(self.result.get("lost",{})) | set(self.result.get("gained",{}))
        self.refresh()

    def refresh(self):
        loaded = bool(self.libraries)
        self.resume.setVisible(self.blocked and loaded)
        self.compare.setVisible(loaded and not self.blocked)
        self.reset.setVisible(loaded)
        self.info.setEnabled(loaded)
        self.pages.setTabEnabled(1,loaded)
        self.pages.setTabEnabled(2,loaded)
        self.coverage.setVisible(loaded and not self.blocked)
        self.empty.setVisible(not loaded or self.blocked)
        self.empty.setText("Historical inventory · Resume before making new links." if self.blocked and loaded
                           else "Choose a local inventory.")
        self.summary.setText("Local inventory")
        self.origin.setText("Feature dimensions · Read-only records")
        if loaded:
            x = self.latest
            revisions = f"{self.before.revision} → {x.revision}" if len(self.libraries)>1 else x.revision
            title = x.library_id+"  ·  "+revisions
            self.summary.setText(self.summary.fontMetrics().elidedText(title,Qt.ElideMiddle,320))
            source = "Historical · suspended" if self.blocked else self.libraries[-1]["origin"].capitalize()
            self.origin.setText(f"{source} · {len(x.rows)} records · {len(x.skipped)} skipped · {x.raw_sha256[:10]}")
        self.r.plan_button.setVisible(loaded)
        self.r.plan_button.setEnabled(loaded and not (self.blocked or self.r.draft or self.r.anchor))
        self.r.save_button.setText("Geometry…" if loaded else "Save as…")
        self.r.save_button.setToolTip("Save geometry review only. Library and links excluded.")
        self.r.plan_button.setToolTip("Save full review with library snapshots, setup and links")
        self.coverage.set_rows(self.r.identity[0],self.rows,self.affected_keys())
        self.foot.setText("Different library · Relink explicitly" if loaded and not self.result["same_lineage"]
                          else "Dimensions only · No tooling recommendation")
        self.paint_faces()
        self.list_records()
        self.list_steps()
        self.focus()

    def edit_bindings(self,indices,setup,category,mode="keep",row_id=None):
        r = self.r
        if not r.active or self.blocked or r.draft or not self.libraries or not indices:
            return False
        r.pause()
        changes = deepcopy(self.bindings)
        for i in indices:
            if not 0<=i<len(r.steps):
                return False
            uid = r.steps[i]["id"]
            entry = changes[uid]
            if setup is not None:
                entry["setup"] = setup
            if category is not None:
                entry["category"] = category
            if mode=="link" and row_id in self.latest.rows:
                entry.update(row_id=row_id,library_sha256=self.latest.raw_sha256,state="pending")
            elif mode=="unlink":
                entry.update(row_id=None,library_sha256=None,state="pending")
            elif mode=="review":
                if entry["row_id"] not in self.latest.rows or not any(
                        snap["library"].raw_sha256==entry["library_sha256"]
                        and snap["library"].library_id==self.latest.library_id for snap in self.libraries):
                    return False
                entry["state"]="reviewed"
            elif mode!="keep":
                return False
        try:
            lib.encode_plan(r.index,self.state(),self.libraries,changes)
        except ValueError:
            return False
        self.bindings = changes
        r.change()
        self.sync_steps()
        return True

    def describe(self,row):
        return f"{row.id} · #{row.number} · {row.label} · {row.nominal_mm} mm"

    def difference(self,key):
        a,b = self.before.rows.get(key),self.latest.rows.get(key)
        lines = [key]
        if not self.result["same_lineage"]:
            lines.append("Different library · Explicit relink required")
        elif not b:
            lines.append("Removed")
        elif not a:
            lines.append("Added")
        elif key not in self.result["modified"]:
            lines.append("Unchanged" if len(self.libraries)>1 else "Local record")
        for field in ("nominal_mm","kind","number","label","holder_label"):
            left,right = (getattr(row,field,None) for row in (a,b))
            if a and b and left!=right and self.result["same_lineage"]:
                lines.append(field.replace("_"," ").capitalize()+f"   {left} → {right}")
        for title,row in (("Before",a),("Current",b)):
            if row and (title=="Current" or a!=b or not self.result["same_lineage"]):
                lines.append(title+" · "+self.describe(row))
                lines.append(f"{row.kind} · Holder {row.holder_label or 'unknown'}")
                if row.duplicate_number:
                    lines.append("Repeated number · ID distinguishes records")
        return "\n".join(lines)

    def report(self):
        out = []
        for entry in self.libraries:
            x = entry["library"]
            out.extend([f"{x.library_id} · {x.revision} · {entry['origin']} · {x.units}",
                        "SHA-256 "+x.raw_sha256,f"{len(x.rows)} usable · {len(x.skipped)} skipped"])
            out.extend(f"Row {s['position']} · {s['reason']}" for s in x.skipped)
            for receipt in self.mappings:
                if receipt["library_sha256"]==x.raw_sha256:
                    out.extend(["CSV "+receipt["source_sha256"],"Mapping "+receipt["mapping_sha256"]])
            out.append("")
        for name in ("added","removed","modified","unchanged"):
            values = self.result[name]
            out.append(f"{name.capitalize()} ({len(values)})  "+", ".join(values))
        for field in ("lost","gained"):
            out.append("\n"+field.capitalize()+" correspondences")
            out.extend(self.r.index.items[k].label+" · "+", ".join(ids)
                       for k,ids in self.result[field].items())
        return "\n".join(out)

    def load_plan(self,path):
        r = self.r
        r.pause()
        token = self.token()
        try:
            path = Path(path)
            if not path.name.lower().endswith(".qlreview.json") or not path.is_file():
                raise ValueError
            with path.open("rb") as stream:
                plan = lib.decode_plan(r.index,stream.read(lib.MAX_PLAN+1),part=r.part)
            state = plan["review_state"]
            frames = part_review.evaluate(r.index,state["steps"],state["fixture"])
        except (OSError,ValueError,ArithmeticError,RecursionError):
            self.warn("Review unchanged. Check the file, geometry and original library snapshots.")
            return False
        if not r.confirm_discard() or not self.current(token):
            return False
        r.serial += 1
        r.dirty = False
        r.steps,r.frames,r.fixture = state["steps"],frames,state["fixture"]
        m = state["measurement"]
        r.measurement = m if len(m)==2 else []
        r.anchor = m[0] if len(m)==1 else None
        r.cursor = -1
        r._show_fixture()
        self.install(plan["libraries"],plan["bindings"],False,plan["impact"],plan["coverage"])
        r._refresh_steps(0)
        r.show_library()
        self.pages.setCurrentWidget(self.changes if r.steps else self.features)
        self.list_steps()
        return True

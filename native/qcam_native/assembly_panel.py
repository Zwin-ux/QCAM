"""Two static arrangements bound to one saved local review."""
from copy import deepcopy
from hashlib import sha256
import json
import math
from pathlib import Path
from uuid import uuid4

from qcam_core import assembly as core, library_review, part_review
from . import project
from .part_panel import PartRequests
from .review_panel import text, button, bar
from .library_panel import LibraryPanel
from . import picker
from .qt_compat import QtCore as C, QtWidgets as W, Qt


class BoundLibrary(LibraryPanel):
    """Keep the original bytes, including noncanonical whitespace, on successful load."""

    def save_plan(self, path):
        if not super().save_plan(path):
            return False
        # The existing encoder is deterministic and _publish verifies the written bytes.
        self.r.bind_plan(library_review.encode_plan(self.r.index, self.state(),
                                                    self.libraries, self.bindings))
        return True

    def load_plan(self, path):
        r = self.r
        r.pause()
        token = self.token()
        try:
            path = Path(path)
            if not path.name.lower().endswith(".qlreview.json") or not path.is_file():
                raise ValueError
            with path.open("rb") as stream:
                data = stream.read(library_review.MAX_PLAN+1)
            plan = library_review.decode_plan(r.index, data, part=r.part)
            state = plan["review_state"]
            frames = part_review.evaluate(r.index, state["steps"], state["fixture"])
        except (OSError, ValueError, ArithmeticError, RecursionError):
            self.warn("Review unchanged. Check the file, geometry and original library snapshots.")
            return False
        if not r.confirm_discard() or not self.current(token):
            return False
        r.serial += 1
        r.dirty = False
        r.steps, r.frames, r.fixture = state["steps"], frames, state["fixture"]
        m = state["measurement"]
        r.measurement = m if len(m)==2 else []
        r.anchor = m[0] if len(m)==1 else None
        r.cursor = -1
        r._show_fixture()
        self.install(plan["libraries"], plan["bindings"], False, plan["impact"], plan["coverage"])
        r._refresh_steps(0)
        r.bind_plan(data, replace=True)
        r.show_library()
        self.pages.setCurrentWidget(self.changes if r.steps else self.features)
        self.list_steps()
        return True


class AssemblyPanel(W.QWidget):
    def __init__(self, review, reader_python=None, read_part=None):
        super().__init__()
        self.r = review
        self.reader = PartRequests(reader_python, read_part)
        self.reader.completed.connect(self._completed, Qt.QueuedConnection)
        self.pending = None
        self.assets = {}
        self.names = {}
        self.poses = [[], []]
        self.scenes = [(), ()]
        self.side = 0
        self.selected_id = None
        self.revision = 0
        self.epoch = 0
        self.dirty = self.draft = False
        self.rows = {}
        self.changed = []
        self.step_snapshot = ()
        self.setObjectName("paper")
        self.setStyleSheet("""
            QTabBar::tab {padding:6px 10px}
            QLineEdit {padding:0 6px;min-height:28px}
            QPushButton {font-size:13px;min-height:28px;padding:0 7px}
            QCheckBox {font-size:13px;color:#34373a}
            QListWidget::item {padding:5px}
        """)
        col = W.QVBoxLayout(self)
        col.setContentsMargins(13,9,13,9)
        col.setSpacing(6)
        top = bar(col)
        self.title = text("Assembly","title")
        top.addWidget(self.title,1)
        self.open = button(top,"Open…",self.choose_load)
        self.save = button(top,"Save as…",self.choose_save)
        self.binding = text("","muted")
        col.addWidget(self.binding)
        row = bar(col)
        group = W.QButtonGroup(self)
        self.a = button(row,"A",lambda: self.switch(0))
        self.b = button(row,"B",lambda: self.switch(1))
        for widget in (self.a,self.b):
            widget.setCheckable(True)
            widget.setAccessibleName("Arrangement "+widget.text())
            group.addButton(widget)
        self.a.setChecked(True)
        self.copy = button(row,"Copy A to B",self.copy_a_to_b)
        self.ghost = W.QCheckBox("Ghost")
        self.ghost.setChecked(True)
        self.ghost.toggled.connect(self.render)
        row.addWidget(self.ghost)
        self.pages = W.QTabWidget()
        self.pages.setElideMode(Qt.ElideNone)
        col.addWidget(self.pages,1)
        self.place_page = W.QWidget()
        self.pages.addTab(self.place_page,"Placement")
        layout = W.QVBoxLayout(self.place_page)
        layout.setContentsMargins(0,6,0,0)
        layout.setSpacing(5)
        row = bar(layout)
        self.add = button(row,"Add fixture…",self.choose_fixture,True)
        self.cancel_button = button(row,"Cancel",self.cancel)
        self.duplicate = button(row,"Duplicate",self.duplicate_instance)
        self.remove = button(row,"Remove",self.remove_instance)
        self.instances = W.QListWidget()
        self.instances.setAccessibleName("Fixture instances and asset digests")
        self.instances.setMinimumHeight(52)
        self.instances.currentRowChanged.connect(self.select_row)
        layout.addWidget(self.instances,1)
        row = bar(layout)
        self.properties = button(row,"Placement details",self.toggle_properties)
        self.properties.setCheckable(True)
        self.properties.setChecked(True)
        row.addStretch()
        self.visible = W.QCheckBox("Visible")
        self.visible.clicked.connect(self.set_visible)
        row.addWidget(self.visible)
        self.form = W.QWidget()
        layout.addWidget(self.form)
        grid = W.QGridLayout(self.form)
        grid.setContentsMargins(0,0,0,0)
        grid.setSpacing(5)
        self.fields = []
        for i,axis in enumerate("XYZ"):
            grid.addWidget(text(axis,"muted"),0,i+1)
        for j,label in enumerate(("Center · mm","Rotation · °")):
            grid.addWidget(text(label,"muted"),j+1,0)
            for i,axis in enumerate("XYZ"):
                field = W.QLineEdit()
                field.setAccessibleName(label+" "+axis)
                field.setSizePolicy(W.QSizePolicy.Ignored,W.QSizePolicy.Fixed)
                field.textChanged.connect(self.edited)
                grid.addWidget(field,j+1,i+1)
                self.fields.append(field)
        self.bounds = text("","muted")
        layout.addWidget(self.bounds)
        row = bar(layout)
        self.revert_button = button(row,"Revert",self.revert)
        self.apply_button = button(row,"Apply",self.apply,True)
        self.compare_page = W.QWidget()
        self.pages.addTab(self.compare_page,"Compare")
        queue = W.QVBoxLayout(self.compare_page)
        queue.setContentsMargins(0,8,0,0)
        self.stats = text("","title")
        queue.addWidget(self.stats)
        self.results = W.QListWidget()
        self.results.setAccessibleName("Review step and fixture · A compared with B")
        self.results.currentRowChanged.connect(self.result_selected)
        queue.addWidget(self.results,1)
        row = bar(queue)
        self.previous = button(row,"Previous change",lambda: self.jump(-1))
        self.next = button(row,"Next change",lambda: self.jump(1))
        self.message = text("","warning")
        self.message.hide()
        col.addWidget(self.message)
        from .solid_panel import SolidPanel
        self.solids = SolidPanel(self)
        self.pages.addTab(self.solids, "Solids")
        note = text("Mesh bounds only · Empty space may lie inside an envelope.", "muted")
        col.addWidget(note)
        self.pages.currentChanged.connect(lambda _: note.setVisible(self.pages.currentWidget() is not self.solids))
        self.r.viewport.instancePicked.connect(self.pick)
        self.refresh()

    def token(self):
        return self.r.identity, self.r.serial, self.epoch

    def current(self, token):
        return self.r.active and token==self.token()

    def status(self, message=""):
        self.message.setText(message)
        self.message.setVisible(bool(message))

    def ready(self):
        r = self.r
        return bool(r.plan_bytes and not (r.anchor or r.draft or r.dirty or
                    (r.library and r.library.blocked)))

    def controls(self):
        ok = not self.draft and self.pending is None
        selected = self.selected_id is not None
        self.title.setText("Assembly"+(" · Edited" if self.dirty else ""))
        self.binding.setText("Saved plan · "+sha256(self.r.plan_bytes).hexdigest()[:16]
                             if self.ready() else "Save or open a current plan to bind the assembly.")
        self.save.setEnabled(ok and self.ready() and bool(self.assets))
        self.open.setEnabled(ok and self.ready())
        self.cancel_button.setVisible(self.pending is not None)
        self.add.setVisible(self.pending is None)
        self.add.setEnabled(ok and len(self.poses[self.side])<8)
        self.duplicate.setEnabled(self.add.isEnabled() and selected)
        self.remove.setEnabled(ok and selected)
        self.copy.setEnabled(ok and bool(self.poses[0]))
        for w in (self.a,self.b,self.instances):
            w.setEnabled(ok)
        self.visible.setEnabled(ok and selected)
        self.form.setEnabled(selected and self.pending is None)
        self.apply_button.setEnabled(self.draft)
        self.revert_button.setEnabled(self.draft)
        self.previous.setEnabled(ok and bool(self.changed) and not self.r.draft)
        self.next.setEnabled(self.previous.isEnabled())
        self.results.setEnabled(ok and not self.r.draft)
        self.r.play.setEnabled(bool(self.r.frames) and ok)
        self.solids.sync()

    def toggle_properties(self):
        self.form.setVisible(self.properties.isChecked())

    def render(self,*_):
        self.revision += 1
        view = self.r.viewport
        if not self.assets:
            view.clear_assembly(self.r.identity[0], self.revision)
            return
        other = self.scenes[1-self.side] if self.ghost.isChecked() else ()
        view.set_assembly(self.r.identity[0],self.revision,self.scenes[self.side],other,self.selected_id)

    def refresh(self):
        poses = self.poses[self.side]
        self.instances.blockSignals(True)
        self.instances.clear()
        for i,p in enumerate(poses):
            key = p["asset_key"]
            caption = f"{i+1}   {self.names[key]} · {key[5:13]}"
            if not p["visible"]:
                caption += " · hidden"
            self.instances.addItem(caption)
        pos = next((i for i,p in enumerate(poses) if p["id"]==self.selected_id),0 if poses else -1)
        self.instances.setCurrentRow(pos)
        self.instances.blockSignals(False)
        self.select_row(pos)

    def select_row(self, i):
        if self.draft:
            return
        self.r.pause()
        pose = self.poses[self.side][i] if i>=0 else None
        self.selected_id = pose["id"] if pose else None
        self.visible.setChecked(bool(pose and pose["visible"]))
        values = list(pose["center_mm"])+list(pose["rotation_deg"]) if pose else []
        for j,field in enumerate(self.fields):
            field.blockSignals(True)
            field.setText(str(values[j]) if values else "")
            field.blockSignals(False)
        if pose:
            b = self.scenes[self.side][i].mesh.bounds_mm
            fmt = lambda triple: ", ".join(f"{value:.6g}" for value in triple)
            self.bounds.setText(f"World bounds · mm\n{fmt(b[:3])}  →  {fmt(b[3:])}")
        else:
            self.bounds.setText("Add a STEP solid, or copy A into B.")
        self.controls()
        self.render()

    def pick(self,generation,revision,uid):
        if (not self.r.active or self.draft or self.pending or
                (generation,revision)!=(self.r.identity[0],self.revision)):
            return
        for i,p in enumerate(self.poses[self.side]):
            if p["id"]==uid and p["visible"]:
                self.r.show_assembly()
                self.pages.setCurrentWidget(self.place_page)
                self.instances.setCurrentRow(i)
                self.instances.setFocus()
                return

    def edited(self,*_):
        self.r.pause()
        self.epoch += 1
        self.draft = True
        self.status("Draft · Showing the committed placement until Apply.")
        self.list_results({})
        self.controls()

    def revert(self):
        self.draft = False
        self.epoch += 1
        self.status()
        self.list_results(self.rows)
        self.refresh()

    def apply(self):
        poses = deepcopy(self.poses)
        try:
            vals = [float(f.text()) for f in self.fields]
            if not all(math.isfinite(v) for v in vals):
                raise ValueError
            pose = next(p for p in poses[self.side] if p["id"]==self.selected_id)
            pose.update(center_mm=vals[:3],rotation_deg=vals[3:])
        except (ValueError,StopIteration):
            self.status("Enter six finite values. Placement unchanged.")
            return False
        return self.commit(self.assets,self.names,poses,self.selected_id)

    def duplicate_instance(self):
        if self.draft or not self.selected_id:
            return False
        poses = deepcopy(self.poses)
        p = deepcopy(poses[self.side][self.instances.currentRow()])
        p["id"] = uuid4().hex
        poses[self.side].append(p)
        return self.commit(self.assets,self.names,poses,p["id"])

    def remove_instance(self):
        if self.draft or not self.selected_id:
            return False
        poses = deepcopy(self.poses)
        poses[self.side].pop(self.instances.currentRow())
        return self.commit(self.assets,self.names,poses,None)

    def set_visible(self, checked):
        if self.draft or not self.selected_id:
            return False
        poses = deepcopy(self.poses)
        poses[self.side][self.instances.currentRow()]["visible"] = bool(checked)
        return self.commit(self.assets,self.names,poses,self.selected_id)

    def copy_a_to_b(self):
        if self.draft or not self.poses[0]:
            return False
        token = self.token()
        if self.poses[1] and W.QMessageBox.question(self,"Replace B","Replace arrangement B with a copy of A?",
                W.QMessageBox.Yes|W.QMessageBox.Cancel,W.QMessageBox.Cancel)!=W.QMessageBox.Yes:
            return False
        if self.current(token):
            return self.commit(self.assets,self.names,[self.poses[0],deepcopy(self.poses[0])],self.selected_id,side=1)
        return False

    def switch(self,side):
        if self.draft or self.pending or side not in (0,1):
            return
        self.side = side
        (self.a,self.b)[side].setChecked(True)
        self.refresh()

    def confirm(self):
        self.r.pause()
        return not (self.dirty or self.draft) or W.QMessageBox.question(
            self, "Unsaved assembly", "Discard unsaved placements and assembly changes?",
            W.QMessageBox.Discard|W.QMessageBox.Cancel, W.QMessageBox.Cancel)==W.QMessageBox.Discard

    def plan_bound(self,replace):
        self.cancel()
        if replace:
            self.commit({}, {}, [[],[]], None, side=0, saved=True)
        else:
            self.rows = core.compare(self.r.index,self.r.steps,*self.scenes)
            self.list_results({} if self.draft else self.rows)
            self.controls()

    def plan_edited(self):
        self.cancel()
        if self.assets:
            self.dirty = True
        self.rows = {}
        self.list_results({})
        self.controls()

    def list_results(self,rows):
        self.results.blockSignals(True)
        self.results.clear()
        self.changed = []
        labels = {s["id"]: s["label"] for s in self.r.steps}
        numbers = list(dict.fromkeys(p["id"] for poses in self.poses for p in poses))
        for k,v in rows.items():
            step,uid = k
            label = labels[step]
            changed = v["changed"]
            if changed:
                self.changed.append(self.results.count())
            name = f'{label}   ·   Fixture {numbers.index(uid)+1}'+("   ·   Changed" if changed else "")
            item = W.QListWidgetItem(name+f'\nA   {v["relation_a"]}     →     B   {v["relation_b"]}')
            item.setData(Qt.UserRole,[step,uid])
            self.results.addItem(item)
        self.results.blockSignals(False)
        summary = f"Assembly · {len(self.changed)} of {len(rows)} changed"
        if not rows:
            summary = ("Apply or revert placement edits" if self.draft else
                       "Add review steps" if not labels else "Add a fixture" if not numbers else
                       "Save the edited plan to refresh")
        self.stats.setText(summary)

    def result_selected(self,row):
        if row<0 or self.pending or self.draft or self.r.draft:
            return
        step,uid = self.results.item(row).data(Qt.UserRole)
        i = next((i for i,s in enumerate(self.r.steps) if s["id"]==step),None)
        if i is None:
            return
        self.r.seek(i)
        self.selected_id = uid
        if not any(p["id"]==uid for p in self.poses[self.side]):
            self.switch(1-self.side)
        else:
            self.refresh()
        self.status("" if self.visible.isChecked() else "Selected fixture hidden. Bounds still compared.")

    def jump(self, direction):
        if not self.changed or self.draft or self.r.draft or self.pending:
            return
        indexes = self.changed if direction>0 else self.changed[::-1]
        current = self.results.currentRow()
        target = next((i for i in indexes if direction*(i-current)>0),indexes[0])
        if target==current:
            self.result_selected(target)
        else:
            self.results.setCurrentRow(target)
        self.results.setFocus()

    def commit(self,assets,names,poses,selected,side=None,saved=False,decoded=None):
        self.r.pause()
        keys = {p["asset_key"] for scene in poses for p in scene}
        try:
            if decoded is None:
                scenes = [core.build_scene(assets,ps) for ps in poses]
                rows = core.compare(self.r.index,self.r.steps,*scenes)
            else:
                scenes = [decoded["scene_a"],decoded["scene_b"]]
                rows = decoded["rows"]
        except (ValueError,OverflowError,KeyError,TypeError):
            self.status("Unchanged · Check placement, eight-instance and 180,000 triangle limits.")
            return False
        self.assets = {k:assets[k] for k in keys}
        self.names = {k:names[k] for k in keys}
        self.poses,self.scenes,self.rows = poses,scenes,rows
        self.selected_id = selected
        self.draft = False
        self.dirty = not saved
        self.epoch += 1
        self.r.serial += 1
        if side is not None:
            self.side = side
        (self.a,self.b)[self.side].setChecked(True)
        self.status()
        self.list_results(rows)
        self.refresh()
        return True

    def choose_fixture(self):
        self.r.pause()
        token = self.token()
        path,_ = W.QFileDialog.getOpenFileName(self,"Add fixture solid","","STEP (*.step *.stp *.STEP *.STP)")
        if path and self.current(token):
            self.add_fixture(path)

    def add_fixture(self,path):
        if not self.r.active or self.draft:
            return False
        self.cancel()
        return self._start(path,None)

    def _start(self,path,restore):
        path = Path(path)
        if path.suffix.lower() not in (".stp",".step"):
            self.status("Choose a single STEP solid. Assembly unchanged.")
            return False
        self.r.pause()
        self.reader.start(path)
        self.pending = (self.reader.serial,self.token(),restore)
        self.status("Reading fixture…")
        self.controls()
        return True

    def cancel(self):
        self.solids.cancel()
        if self.pending:
            self.reader.cancel()
            self.pending = None
            self.epoch += 1
            self.status("Fixture import canceled. Assembly unchanged.")
            self.controls()

    def _completed(self,serial,content):
        if self.pending is None or serial!=self.pending[0] or serial!=self.reader.serial:
            return
        _,token,restore = self.pending
        self.reader.cancel_event = None
        self.pending = None
        self.controls()
        if not self.current(token):
            self.status("Review changed. Fixture import discarded.")
            return
        if isinstance(content,str):
            self.status(content+" Assembly unchanged.")
            return
        part,name,_ = content
        key = "step:"+part["step_id"]
        if restore is not None:
            if key!=restore["key"]:
                self.status("Fixture digest mismatch. Assembly unchanged.")
                return
            restore["assets"][key] = part
            restore["names"][key] = name
            restore["sources"][key] = getattr(content, "source", None)
            self._resolve(restore)
            return
        poses = deepcopy(self.poses)
        uid = uuid4().hex
        poses[self.side].append(dict(id=uid,asset_key=key,visible=True,
                                     center_mm=[0.,0.,0.],rotation_deg=[0.,0.,0.]))
        if self.commit({**self.assets,key:part},{**self.names,key:name},poses,uid):
            self.solids.bind({key: getattr(content, "source", None)})
            self.pages.setCurrentWidget(self.place_page)
            self.properties.setChecked(True)
            self.form.show()
            self.fields[0].setFocus()
            self.fields[0].selectAll()

    def choose_save(self):
        self.r.pause()
        token = self.token()
        path,_ = W.QFileDialog.getSaveFileName(self,"Save new assembly",picker.suggestion("Comparison", ".qassembly.json"),
                                              "Assembly (*.qassembly.json)")
        if path and self.current(token):
            self.save_scene(path)

    def save_scene(self,path):
        self.r.pause()
        if (self.pending or not self.r.active or self.draft or not self.ready() or not self.assets
                or not str(path).lower().endswith(".qassembly.json")):
            self.status("Apply edits and save the current plan before saving an assembly.")
            return False
        try:
            data = core.encode_scene(self.r.index,self.r.plan_bytes,self.assets,*self.poses)
            project._publish(Path(path),data)
        except (OSError,ValueError,OverflowError):
            self.status("Could not save. Use a new .qassembly.json name.")
            return False
        self.dirty = False
        self.status("Assembly saved. Keep the original plan and fixture files.")
        self.controls()
        return True

    def choose_load(self):
        self.r.pause()
        token = self.token()
        path,_ = W.QFileDialog.getOpenFileName(self,"Open assembly","","Assembly (*.qassembly.json)")
        if path and self.current(token):
            self.load_scene(path)

    def load_scene(self,path,resolve=None):
        """True means accepted or waiting for explicitly selected STEP files."""
        self.r.pause()
        if self.pending or not self.r.active or self.draft or not self.ready():
            return False
        token = self.token()
        try:
            path = Path(path)
            if not path.name.lower().endswith(".qassembly.json") or not path.is_file():
                raise ValueError
            with path.open("rb") as stream:
                data = stream.read(core.MAX_BYTES+1)
            if len(data)>core.MAX_BYTES:
                raise ValueError
            doc = json.loads(data.decode("utf-8"))
            keys = doc["assets"]
            if (doc["schema"]!=core.SCHEMA or doc["source_key"]!=self.r.index.source_key
                    or doc["geometry_digest"]!=self.r.index.geometry_digest
                    or doc["plan_sha256"]!=sha256(self.r.plan_bytes).hexdigest()
                    or not isinstance(keys,dict) or len(keys)>16 or
                    any(not k.startswith("step:") or len(k)!=69 or
                        any(ch not in "0123456789abcdef" for ch in k[5:]) for k in keys)):
                raise ValueError
        except (OSError,ValueError,TypeError,KeyError,RecursionError):
            self.status("Check the exact plan, primary solid and assembly file. Nothing replaced.")
            return False
        return self._resolve(dict(data=data,token=token,keys=list(keys),assets=dict(self.assets),
                                  names=dict(self.names),sources={},resolve=resolve))

    def _resolve(self,job):
        if not self.current(job["token"]) or not self.ready():
            return False
        for key in job["keys"]:
            if key not in job["assets"]:
                job["key"] = key
                if job["resolve"] is not None:
                    path = job["resolve"](key)
                else:
                    path,_ = W.QFileDialog.getOpenFileName(self,"Locate fixture · SHA-256 "+key[5:21],
                                                          "","STEP (*.step *.stp *.STEP *.STP)")
                if not path or not self.current(job["token"]):
                    self.status("Open canceled. Assembly unchanged.")
                    return False
                return self._start(path,job)
        try:
            decoded = core.decode_scene(self.r.index,self.r.plan_bytes,job["assets"],job["data"])
        except (ValueError,TypeError,OverflowError,RecursionError):
            self.status("Invalid assembly or mismatched geometry. Nothing replaced.")
            return False
        if not self.confirm() or not self.current(job["token"]):
            self.status("Assembly retained.")
            return False
        if self.commit(job["assets"],job["names"],[decoded["poses_a"],decoded["poses_b"]],
                       None,side=0,saved=True,decoded=decoded):
            self.solids.bind(job["sources"])
            return True
        return False

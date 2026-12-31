"""Private review exchange. Only validated, explicitly selected files enter a session."""
from hashlib import sha256
from html import escape
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from qcam_core import assembly, part_review
from . import picker
from .qt_compat import QtCore as C, QtWidgets as W, Qt, event_loop
from .part_panel import PartPanel, PartRequests
from .review_panel import bar, button, text
from .library_panel import choice, line, note
from .assembly_panel import AssemblyPanel


class ArchiveAssembly(AssemblyPanel):
    """Preserve even noncanonical JSON bytes, invalidated with the original binding."""
    scene_bytes = None

    def commit(self, *args, **kwargs):
        if not super().commit(*args, **kwargs):
            return False
        self.scene_bytes = None
        return True

    def _resolve(self, job):
        if not super()._resolve(job):
            return False
        if self.pending is None:
            self.scene_bytes = job["data"]
        return True

    def save_scene(self, path):
        if not super().save_scene(path):
            return False
        self.scene_bytes = assembly.encode_scene(self.r.index, self.r.plan_bytes,
                                                 self.assets, *self.poses)
        return True

    def plan_bound(self, replace):
        if self.scene_bytes and json.loads(self.scene_bytes)["plan_sha256"] != sha256(self.r.plan_bytes).hexdigest():
            self.scene_bytes = None
            self.dirty = bool(self.assets)
        super().plan_bound(replace)


def limited(path, size):
    path = Path(path)
    if path.is_symlink() or not path.is_file():
        raise ValueError
    with path.open("rb") as stream:
        data = stream.read(size+1)
    if len(data)>size:
        raise ValueError
    return data


class Canceled(Exception):
    pass


def locate(parent, key):
    path, _ = W.QFileDialog.getOpenFileName(parent, "Locate STEP · SHA-256 "+key[5:25],
                                             "", "STEP (*.step *.stp *.STEP *.STP)")
    if not path:
        raise Canceled
    return Path(path)


def review_contents(parent, items, writing):
    dialog = W.QDialog(parent)
    dialog.setWindowTitle("Save review folder" if writing else "Open review folder")
    dialog.resize(534, 404)
    col = W.QVBoxLayout(dialog)
    col.addWidget(text("Review contents" if writing else "Verified manifest · Review inputs", "title"))
    col.addWidget(text("Library plans contain inventory snapshots. Raw CSV and application files are excluded.", "muted"))
    desc = note("Included files")
    lines = []
    for role in ("plan", "assembly", "drawing"):
        data = items[role]
        if data:
            lines.append(f"{role.capitalize()}    {len(data):,} bytes    {sha256(data).hexdigest()[:16]}")
    lines.append(f"{len(items['mappings'])} CSV mapping receipts")
    boxes = {}
    for key, data in items["assets"].items():
        label = "Primary STEP" if key==source(items) else "Fixture STEP"
        lines.append(label+"    "+key[5:])
        if writing:
            boxes[key] = label+" · "+key[5:21]
        else:
            lines.append("    Included" if data is not None else "    Relink by digest")
    desc.setPlainText("\n".join(lines))
    col.addWidget(desc, 1)
    checks = {}
    if boxes:
        col.addWidget(text("Copy selected STEP snapshots into this folder. Unchecked files require relinking."))
        scroll = W.QScrollArea()
        scroll.setWidgetResizable(True)
        body = W.QWidget()
        layout = W.QVBoxLayout(body)
        for key, label in boxes.items():
            checks[key] = W.QCheckBox(label)
            layout.addWidget(checks[key])
        scroll.setWidget(body)
        col.addWidget(scroll, 1)
    actions = bar(col)
    actions.addStretch()
    button(actions, "Cancel", dialog.reject)
    button(actions, "Choose destination…" if writing else "Validate and open", dialog.accept, True)
    if not event_loop(dialog):
        raise Canceled
    return {k for k, v in checks.items() if v.isChecked()}


def source(items):
    doc = json.loads(items["plan"])
    return doc.get("review", doc)["source_key"]


class FolderActions(C.QObject):
    def __init__(self, window, action):
        super().__init__(window)
        self.w = window
        menu = W.QMenu(action)
        menu.addAction("Open review folder…").triggered.connect(self.choose_open)
        menu.addAction("Save review folder…").triggered.connect(self.choose_save)
        action.setMenu(menu)
        self.busy = False

    def snapshot(self):
        r = self.w.part_panel.review
        if not self.w.reviewing_part or not r or not r.assembly:
            raise ValueError
        a = r.assembly
        if (not a.ready() or a.dirty or a.draft or a.pending or self.w.part_busy
                or (a.assets and not a.scene_bytes)):
            raise ValueError
        doc = json.loads(r.plan_bytes)
        ids = {x["raw_sha256"] for x in doc.get("libraries", [])}
        if ids != {x["library"].raw_sha256 for x in r.library.libraries}:
            raise ValueError
        keys = dict.fromkeys(a.assets)
        if r.index.source_key != part_review.SAMPLE_KEY:
            keys[r.index.source_key] = None
        return dict(plan=r.plan_bytes, assembly=a.scene_bytes, assets=keys,
                    drawing=r.reference.data, units=r.reference.units,
                    mappings=[m for m in r.library.mappings if m["library_sha256"] in ids])

    def choose_save(self):
        try:
            items = self.snapshot()
            self.w.part_panel.review.pause()
            selected = review_contents(self.w, items, True)
            path, _ = W.QFileDialog.getSaveFileName(self.w, "Name a new review folder", picker.suggestion("Review", ""),
                                "", options=W.QFileDialog.DontConfirmOverwrite)
            if path and items==self.snapshot():
                # Include only checked keys. Prefer the exact snapshot the user reviewed.
                available=self.w.part_panel.review.assembly.solids.sources
                approved={k:(available[k] if k in available else locate(self.w,k)) for k in selected}
                if items==self.snapshot():
                    self.save_folder(Path(path),approved)
        except Canceled:
            pass
        except ValueError:
            self.w._feedback("Open a part and save the current full plan and any assembly changes first.")

    def save_folder(self, folder, include=None):
        """Map only explicitly approved STEP identities to bytes or local paths."""
        from qcam_core import case_folder
        try:
            if Path(folder).resolve().is_relative_to(Path(__file__).resolve().parents[1]):
                raise ValueError
            items = self.snapshot()
            for key, path in (include or {}).items():
                if key not in items["assets"]:
                    raise ValueError
                if type(path) is bytes:
                    if sha256(path).hexdigest()!=key[5:]:
                        raise ValueError
                    items["assets"][key]=path
                else:
                    items["assets"][key] = case_folder.relink(key, Path(path))
            case_folder.save_new(Path(folder), items)
            self.w.part_panel.review.reference.dirty = False
        except (ValueError, OSError, TypeError, KeyError):
            self.w._feedback("Folder not saved. Check file digests and choose a new folder name.")
            return False
        self.w._feedback("Review folder saved. Raw CSV and program files excluded.")
        return True

    def choose_open(self):
        path = W.QFileDialog.getExistingDirectory(self.w, "Open review folder",
                                                  "", W.QFileDialog.DontResolveSymlinks)
        if path:
            self.open_folder(Path(path), preview=True)

    def _read(self, files, directory):
        # Read byte snapshots, never paths inside the selected folder.
        w = self.w
        base = w.part_requests
        jobs = PartRequests(base.reader_python, base.reader)
        dialog = W.QProgressDialog("Validating geometry…", "Cancel", 0, len(files), w)
        dialog.setWindowModality(Qt.ApplicationModal)
        dialog.setMinimumDuration(0)
        dialog.setAutoClose(False)
        dialog.setAutoReset(False)
        result = {}
        loop = C.QEventLoop()
        def completed(serial, content):
            if serial==jobs.serial:
                result[key] = content
                loop.quit()
        jobs.completed.connect(completed, Qt.QueuedConnection)
        dialog.canceled.connect(loop.quit)
        try:
            for i, (key, data) in enumerate(files.items()):
                path = None
                if data is not None:
                    # The portable format records identity but omits original filenames.
                    path = directory/f"Review-{key[5:17]}.step"
                    path.write_bytes(data)
                dialog.setValue(i)
                if dialog.wasCanceled():
                    raise Canceled
                jobs.start(path)
                event_loop(loop)
                if dialog.wasCanceled() or key not in result:
                    raise Canceled
                if isinstance(result[key], str):
                    raise ValueError
                if path and "step:"+result[key][0]["step_id"]!=key:
                    raise ValueError
            return result
        finally:
            jobs.cancel()
            dialog.hide()
            dialog.deleteLater()

    def _stage(self, items, files, directory):
        w = self.w
        old = w.part_panel
        primary = source(items)
        contents = self._read(files, directory)
        stage = PartPanel(old.viewport_factory, *old.fixture_reader)
        try:
            if not stage.commit(contents[primary], w.part_requests.serial+1):
                raise ValueError
            r = stage.review
            name = "plan.qlreview.json" if "libraries" in json.loads(items["plan"]) else "plan.qreview.json"
            path = directory/name
            path.write_bytes(items["plan"])
            if not r.load_review(path) or r.plan_bytes!=items["plan"]:
                raise ValueError
            r.library.mappings = list(items["mappings"])
            if items["drawing"] is not None:
                r.reference.install(items["drawing"], items["units"])
            if items["assembly"] is not None:
                a = r.assembly
                keys = json.loads(items["assembly"])["assets"]
                assets = {k:contents[k][0] for k in keys}
                names = {k:contents[k][1] for k in keys}
                decoded = assembly.decode_scene(r.index, r.plan_bytes, assets, items["assembly"])
                if not a.commit(assets, names, [decoded["poses_a"], decoded["poses_b"]],
                                None, side=0, saved=True, decoded=decoded):
                    raise ValueError
                a.solids.bind({k: getattr(contents[k], "source", None) for k in keys})
                a.scene_bytes = items["assembly"]
                r.show_assembly()
                a.pages.setCurrentWidget(a.compare_page)
            return stage
        except Exception:
            stage.deleteLater()
            raise

    def open_folder(self, folder, resolve=None, *, preview=False):
        from qcam_core import case_folder
        w = self.w
        old = w.part_panel
        if self.busy or w.part_busy or (old.review and old.review.assembly and old.review.assembly.pending):
            return False
        def token():
            return (w.part_requests.serial,w.context_generation,old.review.serial if old.review else None)
        start = token()
        self.busy = True
        stage = None
        try:
            items = case_folder.inspect_folder(Path(folder))
            if source(items)==part_review.SAMPLE_KEY:
                w._feedback("This folder needs a legacy sample. Choose a review with a STEP source.")
                return False
            if preview:
                review_contents(w, items, False)
            files = dict(items["assets"])
            for key, data in files.items():
                if data is None:
                    path = resolve(key) if resolve else locate(w, key)
                    if not path:
                        raise Canceled
                    files[key] = case_folder.relink(key, Path(path))
            with TemporaryDirectory() as folder_name:
                stage = self._stage(items, files, Path(folder_name))
            if start!=token() or not w.confirm_reference() or not old.confirm_review() or start!=token():
                raise Canceled
            w.pause()
            w.part_requests.cancel()
            if old.review:
                old.review.suspend()
            w.pages.addWidget(stage)
            w.part_panel = stage
            stage = None
            w._bindings[True] = None
            w._set_page()
            w.pages.removeWidget(old)
            old.deleteLater()
            w.part_panel.copy_button.setFocus()
            return True
        except Canceled:
            w._feedback("Open canceled. Previous session retained.")
        except (ValueError, OSError, TypeError, KeyError, RuntimeError, ArithmeticError):
            w._feedback("Review unchanged. Check the manifest, original geometry, digests and drawing.")
        finally:
            if stage is not None:
                stage.deleteLater()
            self.busy = False
        return False

class Reference(W.QDialog):
    def __init__(self, review, *, standalone=False):
        super().__init__(review)
        from .setup_widgets import action, box, label
        from .studio import decorate
        self.r = review
        self.standalone = standalone
        self.setWindowTitle("Independent drawing reference")
        host = review.window()
        self.resize(min(1380,max(850,host.width()-24)),min(890,max(570,host.height()-32)))
        self.data = self.units = self.view = None
        self.dirty = False
        self.col = box(self,spacing=0)
        top = W.QWidget()
        top.setObjectName("topBar")
        row = box(top,True,(16,9,12,9),10)
        row.addWidget(label("Create","wordmark"))
        row.addWidget(label("Drawing    /","breadcrumb"))
        self.message = label("Open an ASCII DXF to inspect model space.","breadcrumb",True)
        row.addWidget(self.message,1)
        self.open_button = action("Open DXF…",self.choose,"line")
        self.open_button.setShortcut("Ctrl+O")
        row.addWidget(decorate(self.open_button,"open","#e2ecff"))
        row.addWidget(action("Done",self.accept,"main"))
        self.col.addWidget(top)
        self.placeholder = text("Model space · XY lines, circles, arcs and straight polylines")
        self.placeholder.setAlignment(Qt.AlignCenter)
        self.col.addWidget(self.placeholder, 1)

    def show_reference(self):
        self.r.pause()
        self.open()
        if not self.data:
            self.choose()

    def choose(self):
        path, _ = W.QFileDialog.getOpenFileName(self,"Drawing reference","","ASCII DXF (*.dxf *.DXF)")
        if path and (self.standalone or self.r.active):
            self.open_path(path)

    def open_path(self, path):
        try:
            if not self.install(limited(path, 4<<20),replacing=True):
                return False
        except (OSError, ValueError):
            self.message.setText("DXF rejected. Check file size, ASCII format and supported entities. Previous view retained.")
            return False
        self.dirty = not self.standalone
        return True

    def install(self, data, units=None, *, replacing=False):
        from qcam_core.dxf_reference import read_dxf
        from .dxf_view import DxfView
        doc = read_dxf(data)
        view = DxfView(self)
        if not view.set_reference(doc, units):
            view.deleteLater()
            raise ValueError
        if replacing and self.view and self.dirty and not self.standalone:
            # The candidate has passed validation. Keep the old widget and
            # every choice in it live until this specific replacement wins.
            current=(self.view,self.units,self.data)
            box=W.QMessageBox
            decision=box.question(self,"Replace attached drawing?",
                "Discard the current unsaved drawing reference and its unit selection?",
                box.Discard | box.Cancel,box.Cancel)
            if (decision!=box.Discard or not self.r.active or
                    current!=(self.view,self.units,self.data) or not self.dirty):
                view.deleteLater()
                return False
        if self.view:
            self.col.removeWidget(self.view)
            self.view.hide()
            self.view.deleteLater()
        self.placeholder.hide()
        self.col.addWidget(view, 1)
        self.view, self.data, self.units = view, data, units
        scope = "Read-only" if self.standalone else "Attached to review"
        self.message.setText(f"DXF   {doc.source_sha256[:12]}    ·    {scope}")
        view.unitsChanged.connect(self.units_changed)
        view.canvas.setFocus()
        return True

    def units_changed(self, units):
        if units != self.units:
            self.units = units
            self.dirty = not self.standalone


class InventoryDialog(W.QDialog):
    """Freeze the mapping and exact preview bytes before permitting a commit."""
    def __init__(self, panel, data, compare=False, *, mapping_only=False):
        from qcam_core.interchange import preview_csv
        preview = preview_csv(data)
        super().__init__(panel)
        self.panel, self.data, self.preview = panel, data, preview
        self.compare = compare
        self.mapping_only = mapping_only
        self.token = None if mapping_only else panel.token()
        self.candidate = None
        self.setWindowTitle("Compare inventory CSV" if compare else "Import inventory CSV")
        self.resize(860, 550)
        self.setObjectName("paper")
        layout = W.QVBoxLayout(self)
        head = bar(layout)
        self.lineage, self.rev = line("Library ID"), line("Revision")
        self.units = choice("Confirmed units")
        self.units.addItems(["Confirm units", "mm", "in"])
        self.units.setSizePolicy(W.QSizePolicy.Fixed, W.QSizePolicy.Fixed)
        self.units.setFixedWidth(155)
        self.rev.setMaximumWidth(175)
        for caption, field in (("Library",self.lineage), ("Revision",self.rev), ("Units",self.units)):
            tag = text(caption, "muted")
            tag.setWordWrap(False)
            tag.setBuddy(field)
            head.addWidget(tag)
            head.addWidget(field)
        body = bar(layout)
        form = W.QFormLayout()
        form.setFieldGrowthPolicy(W.QFormLayout.AllNonFixedFieldsGrow)
        body.addLayout(form, 2)
        self.columns, self.tags = {}, {}
        for key, name in (("id","Stable ID"),("number","Number"),("label","Label"),
                          ("category","Category"),("nominal_diameter","Diameter"),
                          ("holder_label","Holder")):
            box = choice(name)
            box.setMinimumWidth(135)
            box.addItem("Optional" if key=="holder_label" else "Choose column")
            box.addItems(list(preview.headers))
            form.addRow(name, box)
            self.columns[key] = box
        self.values = choice("External category")
        self.tag = choice("Local tag")
        self.values.setMinimumWidth(135)
        self.tag.setMinimumWidth(135)
        self.tag.addItems(["Skip", "slot","pocket","hole"])
        form.addRow(text("Assign each external category explicitly.", "muted"))
        form.addRow("Source",self.values)
        form.addRow("Local tag",self.tag)
        self.tag_list = note("Category choices")
        form.addRow(self.tag_list)
        right = W.QVBoxLayout()
        body.addLayout(right, 3)
        rows = preview.rows[:50]
        right.addWidget(text(f"First {len(rows)} of {len(preview.rows)} records · {preview.source_sha256[:16]}", "muted"))
        grid = W.QTableWidget(len(rows),len(preview.headers))
        grid.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
        grid.setHorizontalHeaderLabels(list(preview.headers))
        grid.setVerticalHeaderLabels([str(n+2) for n in range(len(rows))])
        for n, row in enumerate(rows):
            for j, value in enumerate(row):
                cell = W.QTableWidgetItem(value)
                cell.setToolTip("<pre>"+escape(value)+"</pre>")
                grid.setItem(n,j,cell)
        grid.setStyleSheet("QTableWidget {font-size:13px; gridline-color:#e5e8ea;} "
                           "QHeaderView::section {color:#34373a; font-size:13px; padding:4px; background:#f4f6f7; border:0;}")
        grid.resizeColumnsToContents()
        for j in range(grid.columnCount()):
            grid.setColumnWidth(j,max(52,min(230,grid.columnWidth(j))))
        right.addWidget(grid, 2)
        self.notes = note("Omissions and mapping receipts")
        right.addWidget(self.notes, 1)
        self.summary = text("", "title")
        layout.addWidget(self.summary)
        actions = bar(layout)
        button(actions, "Cancel", self.reject)
        actions.addStretch()
        button(actions, "Preview mapping", self.stage).setDefault(True)
        self.apply = button(actions, "Compare" if compare else "Apply", self.commit, True)
        self.lineage.textChanged.connect(self.invalidate)
        self.rev.textChanged.connect(self.invalidate)
        self.units.currentIndexChanged.connect(self.invalidate)
        for box in self.columns.values():
            box.currentIndexChanged.connect(self.invalidate)
        self.columns["category"].currentIndexChanged.connect(self.reset_tags)
        self.values.currentIndexChanged.connect(self.show_tag)
        self.tag.currentIndexChanged.connect(self.set_tag)
        self.invalidate()
        self.tag.setEnabled(False)

    def invalidate(self, *_):
        self.apply.setEnabled(False)
        self.candidate = None
        self.notes.clear()
        self.summary.setText("Preview the current mapping before confirmation.")

    def reset_tags(self, index):
        self.tags.clear()
        self.tag_list.clear()
        self.values.clear()
        if index:
            self.values.addItems(sorted({r[index-1] for r in self.preview.rows if r[index-1].strip()}))
        self.tag.setEnabled(bool(self.values.count()))

    def show_tag(self, *_):
        self.tag.blockSignals(True)
        self.tag.setCurrentText(self.tags.get(self.values.currentText(),"Skip"))
        self.tag.blockSignals(False)

    def set_tag(self, index):
        value = self.values.currentText()
        if index:
            self.tags[value] = self.tag.currentText()
        else:
            self.tags.pop(value,None)
        self.tag_list.setPlainText("\n".join(k+" → "+v for k,v in self.tags.items()))
        self.invalidate()

    def stage(self):
        from qcam_core.interchange import map_inventory
        self.invalidate()
        config = dict(library_id=self.lineage.text(), revision=self.rev.text(),
                      units=self.units.currentText(), categories=self.tags.copy(),
                      columns={k:b.currentIndex()-1 for k,b in self.columns.items() if b.currentIndex()})
        try:
            result = map_inventory(self.data, config)
        except ValueError as exc:
            self.summary.setText(str(exc)[:180])
            self.omissions(getattr(exc,"omissions",()))
            return False
        self.config = config
        self.candidate = result
        self.summary.setText(f"{len(result.accepted_rows)} accepted · {len(result.omissions)} skipped · "
                             f"{config['units']} · Mapping {result.mapping_sha256[:12]}")
        self.omissions(result.omissions)
        self.notes.appendPlainText("Accepted records   "+", ".join(map(str,result.accepted_rows)))
        self.apply.setEnabled(True)
        return True

    def omissions(self, rows):
        self.notes.setPlainText("\n".join(f"Record {x.row} · {x.reason}" for x in rows))

    def commit(self):
        if self.mapping_only and self.candidate:
            self.accept()
            return True
        if not self.candidate or not self.panel.current(self.token):
            return False
        result = self.candidate
        if not self.panel.import_bytes(result.normalized_bytes, self.compare, "imported"):
            if self.panel.blocked:
                self.reject()
            return False
        receipt = dict(source_sha256=result.source_sha256, mapping_sha256=result.mapping_sha256,
                       library_sha256=result.normalized_sha256)
        if receipt not in self.panel.mappings:
            self.panel.mappings.append(receipt)
        self.accept()
        return True

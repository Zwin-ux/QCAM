"""Offline inspection, dimensioning and ordered bounds review for one part."""
from pathlib import Path
from uuid import uuid4

from qcam_core import part_review as core
from . import project
from . import picker
from .qt_compat import QtCore as C, QtWidgets as W, Qt


def text(value="", style=""):
    label = W.QLabel()
    label.setTextFormat(Qt.PlainText)
    label.setObjectName(style)
    label.setText(value)
    label.setWordWrap(True)
    return label


def bar(parent):
    row = W.QHBoxLayout()
    row.setSpacing(4)
    parent.addLayout(row)
    return row


def button(row, title, callback, primary=False):
    widget = W.QPushButton(title)
    widget.setCursor(Qt.PointingHandCursor)
    widget.clicked.connect(lambda checked=False: callback())
    if primary:
        widget.setObjectName("primary")
    row.addWidget(widget)
    return widget


def combo(row, name, values, handler):
    widget = W.QComboBox()
    widget.setAccessibleName(name)
    widget.addItems(values)
    widget.currentIndexChanged.connect(handler)
    row.addWidget(widget)
    return widget


class ReviewPanel(W.QWidget):
    def __init__(self, part, index, generation, viewport, reader_python=None, read_part=None):
        super().__init__()
        self.part, self.index, self.viewport = part, index, viewport
        self.identity = (generation, index.source_key, index.geometry_digest)
        self.active = False
        self.selected = None
        self.anchor = None
        self.measurement = []
        self.steps, self.frames, self.fixture = [], (), None
        self.cursor = -1
        self.draft = self.dirty = False
        self.serial = 0
        self.timer = C.QTimer(self)
        self.timer.setInterval(1200)
        self.timer.timeout.connect(self.advance)
        self.setStyleSheet("""
            QTabWidget::pane { border:0; background:white; }
            QTabBar::tab { padding:10px 4px; font-size:13px; }
            QTabBar::tab:selected { color:#163f92; background:#e4edff; }
            QTabBar::tab:focus {border-bottom:2px solid #215cd6;}
            QListWidget {border:1px solid #e4e6e8; border-radius:6px; background:white;
                         font-size:14px; color:#25272a; outline:none;}
            QListWidget::item {padding:6px;}
            QListWidget::item:selected {background:#e4edff; color:#163f92;}
            QListWidget:focus {border-color:#215cd6;}
            QPushButton {padding:0 7px;font-size:13px;}
            QPushButton:checked {background:#e4edff;color:#163f92;}
        """)
        row = W.QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(1)
        self.tabs = W.QTabWidget()
        self.tabs.setElideMode(Qt.ElideNone)
        self.tabs.setFixedWidth(332)
        row.addWidget(self.tabs)
        self._inspect()
        self._sequence()
        self._fixture()
        canvas = W.QWidget()
        canvas.setObjectName("paper")
        row.addWidget(canvas, 1)
        col = W.QVBoxLayout(canvas)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)
        top = bar(col)
        top.setContentsMargins(8, 5, 8, 5)
        self.sidebar = button(top, "Pane", self.toggle_pane)
        self.sidebar.setCheckable(True)
        self.sidebar.setChecked(True)
        self.sidebar.setAccessibleName("Show review pane")
        self.views = W.QButtonGroup(self)
        self.model = button(top, "Model", lambda: self.set_view("model"))
        self.drawing = button(top, "Drawing", lambda: self.set_view("drawing"))
        from .interchange_panel import Reference
        self.reference = Reference(self)
        self.reference_button = button(top, "DXF…", self.reference.show_reference)
        self.reference_button.setAccessibleName("Drawing reference · Independent DXF")
        for widget in (self.model, self.drawing):
            widget.setCheckable(True)
            self.views.addButton(widget)
        self.model.setChecked(True)
        self.units = combo(top, "Display units", ["mm", "in"], self.details)
        top.addStretch()
        self.unsaved = text("", "warning")
        top.addWidget(self.unsaved)
        self.open_button = button(top, "Open review…", self.choose_load)
        self.save_button = button(top, "Save as…", self.choose_save)
        self.plan_button = button(top,"Save full…",lambda: self.library.choose_save(),True)
        self.plan_button.hide()
        col.addWidget(viewport, 1)
        self.notice = text("", "warning")
        self.notice.setMargin(6)
        self.notice.hide()
        col.addWidget(self.notice)
        self.step_controls = W.QWidget()
        group = W.QVBoxLayout(self.step_controls)
        group.setContentsMargins(0, 0, 0, 0)
        group.setSpacing(0)
        col.addWidget(self.step_controls)
        dock = bar(group)
        dock.setContentsMargins(12, 6, 12, 0)
        self.prev = button(dock, "Previous", lambda: self.seek(self.cursor-1))
        self.play = button(dock, "Play", self.play_pause, True)
        self.next = button(dock, "Next", lambda: self.seek(self.cursor+1))
        self.scrub = W.QSlider(Qt.Horizontal)
        self.scrub.setAccessibleName("Review step")
        self.scrub.valueChanged.connect(self.seek)
        dock.addWidget(self.scrub, 1)
        self.position = text()
        dock.addWidget(self.position)
        bottom = bar(group)
        bottom.setContentsMargins(14, 4, 14, 8)
        bottom.addWidget(text("Manual box · bounds only", "muted"))
        self.relation = text("", "warning")
        self.relation.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        bottom.addWidget(self.relation, 1)
        self.keys = [f"feature:{i}" for i in range(len(part["features"]))]
        self.keys += [f"face:{i}" for i in range(len(part["faces"]))]
        self.items.addItems([index.items[key].label for key in self.keys])
        self.items.currentRowChanged.connect(self._select_row)
        self.assembly = self.plan_bytes = None
        self.library = None
        if hasattr(viewport, "set_coverage"):
            from .assembly_panel import BoundLibrary as LibraryPanel
            self.library = LibraryPanel(self)
            self.tabs.addTab(self.library, "Library")
            self.tabs.currentChanged.connect(self._review_tab)
        if hasattr(viewport,"set_assembly"):
            from .interchange_panel import ArchiveAssembly as AssemblyPanel
            self.assembly = AssemblyPanel(self,reader_python,read_part)
            self.tabs.addTab(self.assembly,"Assembly")
            self.assembly.pages.currentChanged.connect(self._static_view)
            self.tabs.currentChanged.connect(self._static_view)
        viewport.facePicked.connect(self.pick)
        self.details()
        self.controls()

    def page(self, title):
        page = W.QWidget()
        page.setObjectName("paper")
        self.tabs.addTab(page, title)
        col = W.QVBoxLayout(page)
        col.setContentsMargins(14, 15, 14, 14)
        col.setSpacing(9)
        return col

    def _inspect(self):
        col = self.page("Inspect")
        self.inspect_page = col.parentWidget()
        col.addWidget(text("Features and faces", "title"))
        self.items = W.QListWidget()
        self.items.setAccessibleName("Features and faces. Shift or Control selects multiple items.")
        self.items.setSelectionMode(W.QAbstractItemView.ExtendedSelection)
        col.addWidget(self.items, 1)
        self.owners = combo(bar(col), "Possible features", [], self._owner)
        self.owners.hide()
        self.selection = text("", "title")
        self.dimensions = text()
        col.addWidget(self.selection)
        col.addWidget(self.dimensions)
        row = bar(col)
        self.measure = button(row, "Measure from here", self.measure_from)
        self.clear = button(row, "Clear", self.clear_measurement)
        self.distance = text("", "selected")
        col.addWidget(self.distance)
        self.add = button(bar(col), "Add review step", self.add_step, True)

    def _sequence(self):
        col = self.page("Steps")
        col.addWidget(text("Review sequence", "title"))
        self.sequence = W.QListWidget()
        self.sequence.setAccessibleName("Review sequence")
        self.sequence.currentRowChanged.connect(self.seek)
        col.addWidget(self.sequence, 1)
        row = bar(col)
        self.up = button(row, "Move up", lambda: self.move(-1))
        self.down = button(row, "Move down", lambda: self.move(1))
        self.remove = button(row, "Remove", self.remove_step)
        self.rename = button(bar(col), "Rename step…", self.choose_rename)
        col.addWidget(text("Add features or faces from Inspect. Playback highlights one selection at a time.", "muted"))

    def _fixture(self):
        col = self.page("Fixture")
        col.addWidget(text("Virtual box", "title"))
        col.addWidget(text("Limits in part coordinates · mm", "muted"))
        grid = W.QGridLayout()
        col.addLayout(grid)
        self.limits = [None]*6
        for i, label in enumerate(("Minimum", "Maximum")):
            grid.addWidget(text(label, "muted"), 0, i+1)
            for j, axis in enumerate("XYZ"):
                if not i:
                    grid.addWidget(text(axis), j+1, 0)
                field = W.QLineEdit()
                field.setAccessibleName(axis+" "+label)
                field.setPlaceholderText("—")
                field.textChanged.connect(self.invalidate_fixture)
                grid.addWidget(field, j+1, i+1)
                self.limits[3*i+j] = field
        row = bar(col)
        self.apply = button(row, "Apply box", self.apply_fixture, True)
        self.reset = button(row, "Reset", self.reset_fixture)
        self.clear_box = button(row, "Clear", self.clear_fixture)
        col.addWidget(text("Only axis-aligned bounds are compared. Overlap does not establish contact or clearance.", "muted"))
        col.addStretch()

    def _static_view(self, *_):
        # Manual bounds playback and the selected STEP pair are independent.
        active = (self.assembly is not None and self.tabs.currentWidget() is self.assembly and
                  self.assembly.pages.currentWidget() is self.assembly.solids)
        if active:
            self.pause()
        self.step_controls.setVisible(not active and bool(self.steps or self.fixture))

    def _review_tab(self, *_):
        if self.library:
            showing = self.tabs.currentWidget() is self.library
            self.tabs.setFixedWidth(378 if self.assembly else (364 if showing else 332))
            if self.assembly and self.tabs.currentWidget() is self.assembly:
                self.pause()
                self.assembly.controls()
            if showing:
                self.pause()
                self.library.focus()

    def show_assembly(self):
        self.sidebar.setChecked(True)
        self.tabs.show()
        self.tabs.setCurrentWidget(self.assembly)

    def bind_plan(self, data, replace=False):
        self.plan_bytes = data
        if self.assembly:
            self.assembly.plan_bound(replace)

    def show_library(self):
        self.sidebar.setChecked(True)
        self.tabs.show()
        self.tabs.setCurrentWidget(self.library)

    def show_inspect(self):
        self.sidebar.setChecked(True)
        self.tabs.show()
        self.tabs.setCurrentWidget(self.inspect_page)

    def toggle_pane(self):
        self.tabs.setVisible(self.sidebar.isChecked())

    def set_view(self, mode):
        self.viewport.set_view(mode)
        (self.model if mode == "model" else self.drawing).setChecked(True)
        self.overlay()

    def suspend(self):
        self.pause()
        if self.assembly:
            self.assembly.cancel()
        self.serial += 1
        self.active = False

    def pick(self, generation, face):
        if (not self.active or self.identity != (generation, self.index.source_key, self.index.geometry_digest)
                or f"face:{face}" not in self.index.items):
            return
        owners = [key for key in self.keys if key.startswith("feature:")
                  and face in self.index.items[key].face_ids]
        in_library = self.library and self.tabs.currentWidget() is self.library and len(owners)==1
        if not in_library:
            self.show_inspect()
        self.select(owners[0] if len(owners)==1 else f"face:{face}")
        if in_library:
            self.library.pages.setCurrentWidget(self.library.features)
        else:
            self.items.setFocus()

    def _owner(self, i):
        if i > 0:
            self.select(self.owners.itemData(i))

    def _select_row(self, i):
        if i >= 0:
            self.select(self.keys[i], from_list=True)

    def select(self, key, from_list=False):
        self.pause()
        self.notice.hide()
        self.cursor = -1
        self._highlight(key, from_list)
        if self.anchor and self.anchor != key:
            if self.index.items[key].center_mm is None:
                self.warn("This face has no center. Choose a feature with a center.")
            else:
                self.measurement = [self.anchor, key]
                self.anchor = None
                self.change()
        self.details()
        self.controls()

    def _highlight(self, key, from_list=False):
        self.selected = key
        self.items.blockSignals(True)
        if not from_list:
            self.items.setCurrentRow(self.keys.index(key) if key else -1, C.QItemSelectionModel.ClearAndSelect)
        self.items.blockSignals(False)
        self.owners.blockSignals(True)
        self.owners.clear()
        self.owners.addItem("Choose owning feature…")
        if key and key.startswith("face:"):
            face = int(key.split(":")[1])
            for candidate in self.keys[:len(self.part["features"])]:
                item = self.index.items[candidate]
                if face in item.face_ids:
                    self.owners.addItem(item.label, candidate)
        self.owners.setVisible(self.owners.count()>1)
        self.owners.blockSignals(False)

    def measure_from(self):
        if not self.selected or self.index.items[self.selected].center_mm is None:
            return False
        self.pause()
        self.anchor = self.selected
        self.serial += 1
        self.controls()
        self.details()
        return True

    def clear_measurement(self):
        self.pause()
        self.anchor = None
        if self.measurement:
            self.measurement = []
            self.change()
        self.controls()
        self.details()

    def details(self, *_):
        inch = self.units.currentIndex()==1
        def fmt(x):
            return f"{x/25.4:.4f}" if inch else f"{x:.3f}"
        unit = self.units.currentText()
        item = self.index.items[self.selected] if self.selected else None
        self.selection.setText(item.label if item else "Choose a feature or face")
        dims = ""
        if item:
            if self.selected.startswith("feature:"):
                f = self.part["features"][int(self.selected.split(":")[1])]
                if all(k in f and f[k] is not None for k in ("length","width","depth")):
                    dims = "L × W × D   "+" × ".join(fmt(f[k]) for k in ("length","width","depth"))
                elif f.get("diameter") is not None:
                    dims = "Ø "+fmt(f["diameter"])
                    if f.get("depth") is not None:
                        dims += "   Depth "+fmt(f["depth"])
            if not dims and item.bounds_mm is not None:
                b = item.bounds_mm
                dims = "XYZ   "+" × ".join(fmt(b[i+3]-b[i]) for i in range(3))
        self.dimensions.setText(dims+" "+unit if dims else "Dimensions unavailable" if item else "Pick on the model or use the list.")
        self.measure.setEnabled(bool(item and item.center_mm is not None))
        self.add.setEnabled(bool(item and len(self.steps)<100 and not self.draft))
        self.clear.setEnabled(bool(self.anchor or self.measurement))
        if self.anchor:
            note = self.index.items[self.anchor].label+" → Choose a second center"
        elif self.measurement:
            dx,dy,length = core.measure_xy(self.index,*self.measurement)
            note = f"XY  {fmt(length)} {unit}\nΔX  {fmt(dx)}    ΔY  {fmt(dy)}"
        else:
            note = "XY · No dimension"
        self.distance.setText(note)
        self.overlay()

    def overlay(self):
        keys = [self.anchor] if self.anchor else self.measurement
        points = [self.index.items[k].center_mm for k in keys]
        faces = self.index.items[self.selected].face_ids if self.selected else ()
        self.viewport.set_overlay(self.identity[0], faces, points, None if self.draft else self.fixture)

    def change(self):
        self.plan_bytes = None
        if self.assembly:
            self.assembly.plan_edited()
        self.serial += 1
        self.dirty = True
        self.unsaved.setText("Edited")

    def pause(self):
        self.timer.stop()
        self.play.setText("Play")

    def controls(self):
        self._static_view()
        count = len(self.frames)
        self.scrub.blockSignals(True)
        self.scrub.setRange(-1 if self.cursor<0 else 0, max(0, count-1))
        self.scrub.setValue(self.cursor)
        self.scrub.blockSignals(False)
        self.scrub.setEnabled(count>1 or (count==1 and self.cursor<0))
        self.sequence.blockSignals(True)
        self.sequence.setCurrentRow(self.cursor)
        self.sequence.blockSignals(False)
        self.sequence.setEnabled(not self.draft)
        self.position.setText(f"{self.cursor+1} of {count}")
        self.play.setEnabled(bool(count))
        self.prev.setEnabled(self.cursor>0)
        self.up.setEnabled(self.cursor>0)
        self.next.setEnabled(self.cursor<count-1)
        self.down.setEnabled(0<=self.cursor<count-1)
        self.rename.setEnabled(self.cursor>=0)
        self.remove.setEnabled(self.cursor>=0)
        self.save_button.setEnabled(not self.draft and not self.anchor)
        status = "Unassessed"
        if self.cursor>=0:
            label = self.steps[self.cursor]["label"]
            status = label[:22]+("…" if len(label)>22 else "")+" · "+self.frames[self.cursor].relation.capitalize()
        self.relation.setText(status)
        if self.assembly:
            self.assembly.controls()
        if self.library:
            self.library.focus()
            self.plan_button.setEnabled(not (self.draft or self.anchor or self.library.blocked))

    def seek(self, i, automatic=False):
        if not 0<=i<len(self.frames):
            return
        if not automatic:
            self.pause()
        self.cursor = i
        self._highlight(self.frames[i].item_key)
        if self.library:
            self.library.follow_step()
        self.controls()
        self.details()

    def play_pause(self):
        if self.assembly and (self.assembly.draft or self.assembly.pending):
            return
        if self.timer.isActive():
            self.pause()
        elif self.frames and self.active:
            if self.cursor<0 or self.cursor==len(self.frames)-1:
                self.seek(0)
            self.play.setText("Pause")
            self.timer.start()

    def advance(self):
        if self.active and self.timer.isActive() and self.cursor+1<len(self.frames):
            self.seek(self.cursor+1, True)
        if not self.active or self.cursor>=len(self.frames)-1:
            self.pause()

    def _refresh_steps(self, cursor):
        self.sequence.blockSignals(True)
        self.sequence.clear()
        for j,step in enumerate(self.steps):
            self.sequence.addItem(f"{j+1}   "+step["label"])
        self.sequence.blockSignals(False)
        self.cursor = -1
        if self.frames:
            self.seek(max(0,min(cursor,len(self.frames)-1)))
        else:
            self._highlight(None)
            self.controls()
            self.details()

    def revise(self, steps, cursor):
        self.pause()
        if self.draft:
            return False
        try:
            frames = core.evaluate(self.index, steps, self.fixture)
        except ValueError:
            self.warn("Use a short step label without paths or instructions.")
            return False
        self.steps, self.frames = steps, frames
        if self.library:
            self.library.sync_steps()
        self.change()
        self._refresh_steps(cursor)
        self.notice.hide()
        return True

    def add_step(self):
        keys = [self.keys[i.row()] for i in sorted(self.items.selectedIndexes(),key=lambda i:i.row())]
        return self.add_keys(keys or ([self.selected] if self.selected else []))

    def add_keys(self,keys):
        if not keys or self.draft or len(self.steps)+len(keys)>100:
            self.warn("Apply the fixture draft first and keep the review within 100 steps.")
            return False
        additions = [dict(id=uuid4().hex,item_key=key,label=self.index.items[key].label)
                     for key in keys]
        return self.revise(self.steps+additions,len(self.steps)+len(additions)-1)

    def move(self, delta):
        i = self.cursor
        j = i + delta
        if i>=0 and 0<=j<len(self.steps):
            steps = self.steps.copy()
            steps[i], steps[j] = steps[j], steps[i]
            return self.revise(steps, j)

    def remove_step(self):
        i = self.cursor
        if i>=0:
            return self.revise(self.steps[:i]+self.steps[i+1:], i)

    def rename_step(self, name):
        if self.cursor>=0:
            steps = self.steps.copy()
            steps[self.cursor] = dict(steps[self.cursor], label=name.strip())
            return self.revise(steps,self.cursor)

    def choose_rename(self):
        self.pause()
        serial = self.serial
        name, ok = W.QInputDialog.getText(self, "Rename review step", "Label", W.QLineEdit.Normal,
                                          self.steps[self.cursor]["label"])
        if ok and self.active and serial==self.serial:
            self.rename_step(name)

    def invalidate_fixture(self, *_):
        self.pause()
        self.serial += 1
        self.draft = True
        self.frames, self.cursor = (), -1
        self.unsaved.setText("Draft")
        self.warn("Unassessed · Apply or reset the box to update the review.")
        self.details()
        self.controls()

    def _show_fixture(self):
        for i, field in enumerate(self.limits):
            field.blockSignals(True)
            field.setText(str(self.fixture[i]) if self.fixture is not None else "")
            field.blockSignals(False)
        self.draft = False
        self.unsaved.setText("Edited" if self.dirty else "")
        self.notice.hide()

    def apply_fixture(self, clear=False, reset=False):
        self.pause()
        try:
            fixture = self.fixture if reset else None if clear else [float(f.text()) for f in self.limits]
            frames = core.evaluate(self.index, self.steps, fixture)
        except (ValueError, OverflowError):
            self.warn("Enter six finite values with each maximum above its minimum.")
            return False
        if fixture!=self.fixture:
            self.change()
        self.fixture, self.frames = fixture, frames
        self._show_fixture()
        self._refresh_steps(self.cursor)
        return True

    def reset_fixture(self):
        return self.apply_fixture(reset=True)

    def clear_fixture(self):
        return self.apply_fixture(clear=True)

    def warn(self, message):
        self.notice.setText(message)
        self.notice.show()

    def confirm_discard(self):
        self.pause()
        if self.assembly and not self.assembly.confirm():
            return False
        return not (self.dirty or self.draft or self.anchor) or W.QMessageBox.question(
            self, "Unsaved review", "Discard unsaved review changes and drafts?",
            W.QMessageBox.Discard | W.QMessageBox.Cancel, W.QMessageBox.Cancel)==W.QMessageBox.Discard

    def choose_save(self):
        self.pause()
        serial = self.serial
        path,_ = W.QFileDialog.getSaveFileName(self, "Save geometry review only · Library and links excluded", picker.suggestion("Part", ".qreview.json"),
                                              "Part review (*.qreview.json)")
        if path and self.active and serial==self.serial:
            self.save_review(path)

    def choose_load(self):
        self.pause()
        serial = self.serial
        path,_ = W.QFileDialog.getOpenFileName(self, "Open review for this part", "",
                                               "Local reviews (*.qreview.json *.qlreview.json)")
        if path and self.active and serial==self.serial:
            self.load_review(path)

    def save_review(self, path):
        self.pause()
        if not self.active or self.draft or self.anchor or not str(path).lower().endswith(".qreview.json"):
            self.warn("Finish the draft and choose a new .qreview.json file.")
            return False
        try:
            state = dict(steps=self.steps, fixture=self.fixture, measurement=self.measurement)
            payload = core.encode_review(self.index, state)
            project._publish(Path(path), payload)
        except (OSError, ValueError, TypeError):
            self.warn("Could not save. Check labels and choose a new .qreview.json filename.")
            return False
        if self.library and self.library.libraries:
            self.warn("Geometry only saved. Use Save full for library records and links.")
            return True
        self.dirty = False
        self.unsaved.clear()
        self.bind_plan(payload)
        self.warn("Review saved as a new local copy.")
        return True

    def load_review(self, path):
        if self.library and str(path).lower().endswith(".qlreview.json"):
            return self.library.load_plan(path)
        self.pause()
        serial = self.serial
        try:
            path = Path(path)
            if not path.is_file() or not path.name.lower().endswith(".qreview.json"):
                raise ValueError
            with path.open("rb") as stream:
                data = stream.read(262145)
                state = core.decode_review(self.index,data)
            steps, fixture, measurement = state["steps"], state["fixture"], state["measurement"]
            frames = core.evaluate(self.index, steps, fixture)
        except (OSError, ValueError, TypeError, KeyError):
            self.warn("Review unchanged. Check the file and the original geometry.")
            return False
        if not self.confirm_discard() or not self.active or self.serial!=serial:
            return False
        if self.library:
            self.library.install([],{},False)
        self.serial += 1
        self.dirty = False
        self.anchor = None
        self.measurement = measurement if len(measurement)==2 else []
        self.anchor = measurement[0] if len(measurement)==1 else None
        self.steps, self.frames, self.fixture = steps, frames, fixture
        self._show_fixture()
        self._refresh_steps(0)
        self.bind_plan(data, replace=True)
        self.tabs.setCurrentWidget(self.sequence.parentWidget() if self.steps else self.inspect_page)
        return True

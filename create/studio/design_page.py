"""Native manual sketching with a replayable, undoable single-solid feature history."""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6 import QtCore as C, QtGui as G, QtWidgets as W
from PySide6.QtCore import Qt

import design_plan
import delivery_formats
from studio import assembly_data, design_build, design_stock, documents
from studio.assembly_view import AssemblyView
from studio.controls import button, icon, label, row, rule, spacer, Selector
from studio.design_form import FeatureForm, SHAPES, OPS, LABELS
from studio.sketch_plane import SketchPlane


_VIEW_ERROR = "The part view could not open. Your editable design is still available."
_DATA_ERROR = "Part data changed. Save and reopen the editable design to rebuild."


def _plan(features):
    return dict(format="qcam.design/1", units="mm", features=features)


def _profile_name(f):
    base = "Bore" if f["op"] == "through" and f["shape"] == "circle" else SHAPES[f["shape"]]
    if "pattern" in f:
        base += f"  × {len(design_plan.instances(f))}"
    return base


def _fmt(value):
    return f"{value:,.3f}".rstrip("0").rstrip(".")


class DesignPage(W.QWidget):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.setObjectName("partDesign")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet("""
        QWidget#partDesign, QWidget#profileEditor, QScrollArea#profileScroll {background:white}
        QScrollArea#profileScroll {border:0}
        QFrame#detailStrip {background:#f7f9fe;border:1px solid #e0e6f0;border-radius:8px}
        QFrame#noticeBox {background:#fff4e4;border:1px solid #efcd9f;border-radius:8px}
        QListWidget#features {background:white;border:0;outline:none;padding:0}
        QListWidget#features::item {padding:3px 5px;margin:1px 0;border:1px solid transparent;border-radius:7px}
        QListWidget#features::item:hover {background:#f4f6fa}
        QListWidget#features::item:selected {color:#123cd2;background:#e9efff;border-color:#d4dfff}
        QListWidget#features:focus::item:selected {border-color:#4165f2}
        QLineEdit:focus {border:1px solid #2146ea;background:#f7faff}
        """)
        self.features = []
        self.past = []
        self.future = []
        self.saved = []
        self.document_name = "Untitled part"
        self.asset = self.receipt = self.job = self.pending = self.form = None
        self.edit_index = None
        self.review = None
        self.baseline = None
        self.drawing = "select"
        self.check_timer = C.QTimer(self)
        self.check_timer.setSingleShot(True)
        self.check_timer.timeout.connect(lambda: self.abort("The build timed out. Try a simpler profile."))
        main = row(self, gap=0, vertical=True)
        self.header(main)
        main.addWidget(rule())
        self.toolbar(main)
        main.addWidget(rule())
        body = row(gap=0)
        main.addLayout(body, 1)
        center = row(gap=0, vertical=True)
        body.addLayout(center, 1)
        self.views = W.QStackedWidget()
        self.plane = SketchPlane()
        self.solid = AssemblyView(owner, owner.assembly_display, single_part=True)
        self.solid.setAccessibleName("Verified STEP solid")
        self.solid.setAccessibleDescription("Drag to orbit, right drag to pan, scroll to zoom. Home fits.")
        self.solid.moved.connect(self.orbit)
        self.solid.failed.connect(self.view_failed)
        self.plane.drawn.connect(self.drawn)
        self.plane.cancelled.connect(self.cancel)
        self.plane.moved.connect(self.position)
        self.plane.picked.connect(self.select)
        self.views.addWidget(self.plane)
        self.views.addWidget(self.solid)
        center.addWidget(self.views, 1)
        self.foot(center)
        body.addWidget(rule(True))
        self.side = W.QFrame()
        self.side.setObjectName("chatPane")
        self.side.setFixedWidth(348)
        body.addWidget(self.side)
        aside = row(self.side, gap=0, vertical=True)
        self.inspector = W.QStackedWidget()
        aside.addWidget(self.inspector, 1)
        self.tree_panel()
        self.edit_panel()
        self.notice = W.QFrame()
        self.notice.setObjectName("noticeBox")
        notice = row(self.notice, (10, 8, 10, 8))
        self.problem = label("", "warning", True)
        self.problem.setMinimumWidth(1)
        notice.addWidget(self.problem, 1)
        notice.addWidget(button("Dismiss", self.notice.hide, symbol="close", only=True))
        self.notice.hide()
        aside.addWidget(self.notice)
        self.shortcuts = []
        for key, fn in (
            ("Escape", self.cancel),
            ("Ctrl+S", self.save),
            ("Ctrl+O", self.open),
            ("Ctrl+N", self.new),
            ("Ctrl+Z", lambda: self.undo.click()),
            ("Ctrl+Shift+Z", lambda: self.redo.click()),
            ("Ctrl+K", self.commands),
            ("R", lambda: self.tools["rectangle"].click()),
            ("C", lambda: self.tools["circle"].click()),
            ("S", lambda: self.tools["slot"].click()),
            ("P", lambda: self.tools["polygon"].click()),
        ):
            binding = G.QShortcut(G.QKeySequence(key), self)
            binding.setContext(Qt.WidgetWithChildrenShortcut)
            binding.activated.connect(fn)
            self.shortcuts.append(binding)
        self.plane.snap(1.0)
        self.refresh()
        self.set_view(False)

    def header(self, main):
        bar = W.QFrame()
        bar.setFixedHeight(56)
        cells = row(bar, (15, 0, 14, 0), 8)
        main.addWidget(bar)
        mark = label()
        mark.setPixmap(self.owner.windowIcon().pixmap(30, 30))
        cells.addWidget(mark)
        cells.addWidget(label("Create", "mark"))
        cells.addSpacing(7)
        self.back = button(
            "Back", self.leave, symbol="left", role="line", tip="Return to Create and keep this design open"
        )
        cells.addWidget(self.back)
        self.filename = label("", "name")
        self.filename.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Preferred)
        cells.addWidget(self.filename, 1)
        self.undo = button(
            "Undo", lambda: self.travel(-1), only=True, symbol="undo", tip="Undo feature change"
        )
        self.redo = button(
            "Redo", lambda: self.travel(1), only=True, symbol="redo", tip="Redo feature change"
        )
        self.search = button("Commands", self.commands, only=True, symbol="search")
        self.new_button = button("New", self.new, symbol="add")
        self.open_button = button(
            "Open", self.open, symbol="folder", tip="Open an editable design or saved comparison"
        )
        self.compare_button = button("Compare…", self.compare_design, role="line")
        self.review_button = button("Stock", self.review_stock, role="line", tip="Review stock for a plate")
        self.save_button = button("Save design", self.save, role="line")
        self.export_button = button("Export STEP", self.export, role="primary", symbol="export")
        self.more_exports = button("More export formats", None, only=True, symbol="down", role="line")
        menu = W.QMenu(self.more_exports)
        self.more_exports.setMenu(menu)
        self.formats = {}
        for kind, title in {
            **delivery_formats.MESH,
            "glb": "GLB for Blender (metres)",
            "3mf": "3MF for 3D printing (mm)",
            "stl": "STL mesh (mm)",
            "zip": "Editable design, STEP and meshes (.zip)",
        }.items():
            action = menu.addAction(title + "…")
            action.triggered.connect(lambda checked=False, fmt=kind: self._save(fmt))
            self.formats[kind] = action
        for w in (
            self.undo,
            self.redo,
            spacer(),
            self.search,
            self.new_button,
            self.open_button,
            self.compare_button,
            self.review_button,
            self.save_button,
            self.export_button,
            self.more_exports,
        ):
            cells.addWidget(w)

    def toolbar(self, main):
        band = W.QWidget()
        main.addWidget(band)
        band.setFixedHeight(50)
        cells = row(band, (13, 0, 14, 0), 4)
        self.tools = {}
        for key, name, symbol in (
            ("select", "Select", "select"),
            ("rectangle", "Rectangle", "rectangle"),
            ("circle", "Circle", "disc"),
            ("slot", "Slot", "slot"),
            ("polygon", "Polygon", "polygon"),
        ):
            item = button(name, lambda checked=False, k=key: self.tool(k), role="tab", symbol=symbol)
            item.setCheckable(True)
            self.tools[key] = item
            cells.addWidget(item)
        cells.addStretch(1)
        self.snap = Selector()
        self.snap.setAccessibleName("Sketch snap interval")
        for title, amount in (
            ("Snap 1 mm", 1.0),
            ("0.5 mm", 0.5),
            ("0.1 mm", 0.1),
            ("5 mm", 5.0),
            ("Snap off", 0.0),
        ):
            self.snap.addItem(title, amount)
        self.snap.setFixedWidth(116)
        self.snap.currentIndexChanged.connect(lambda *_: self.plane.snap(self.snap.currentData()))
        cells.addWidget(self.snap)
        self.cameras = {}
        for name in ("Iso", "Top", "Front", "Right"):
            b = button(name, lambda checked=False, k=name: self.orient(k), role="tab")
            b.setCheckable(True)
            self.cameras[name] = b
            cells.addWidget(b)
        self.fit_button = button("Fit", self.fit, symbol="fit")
        cells.addWidget(self.fit_button)
        cells.addWidget(spacer())
        self.flat = button("Sketch", lambda: self.set_view(False), symbol="draw", role="tab")
        self.volume = button(
            "3D", lambda: self.set_view(True), symbol="cube", role="tab", tip="See the last verified solid"
        )
        for w in (self.flat, self.volume):
            w.setCheckable(True)
            cells.addWidget(w)

    def foot(self, layout):
        layout.addWidget(rule())
        foot = W.QWidget()
        foot.setFixedHeight(43)
        cells = row(foot, (15, 0, 15, 0), 12)
        self.note = label("", "muted")
        self.note.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Preferred)
        self.coords = label("", "small")
        cells.addWidget(self.note, 1)
        self.change = label("", "body")
        self.before = button(
            "Show before", self.compare, role="tab", tip="Inspect the last version before this edit"
        )
        self.before.setCheckable(True)
        cells.addWidget(self.change)
        cells.addWidget(self.before)
        self.retry_button = button("Retry 3D", self.retry_3d, role="line")
        self.retry_button.hide()
        cells.addWidget(self.retry_button)
        cells.addWidget(self.coords)
        cells.addWidget(label("mm", "small"))
        layout.addWidget(foot)

    def tree_panel(self):
        page = W.QWidget()
        self.inspector.addWidget(page)
        col = row(page, (15, 17, 15, 15), 9, True)
        title = row(gap=8)
        title.addWidget(label("Features", "lead"))
        title.addStretch()
        self.total = label("", "small")
        title.addWidget(self.total)
        col.addLayout(title)
        self.hint = label("", "muted", True)
        self.hint.setMinimumWidth(1)
        col.addWidget(self.hint)
        self.tree = W.QListWidget()
        self.tree.setObjectName("features")
        self.tree.setAccessibleName("Feature history")
        self.tree.setWordWrap(False)
        self.tree.setVerticalScrollMode(W.QAbstractItemView.ScrollPerPixel)
        self.tree.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.tree.currentRowChanged.connect(self.selected)
        self.tree.itemActivated.connect(self.begin_edit)
        self.tree.setMinimumHeight(65)
        col.addWidget(self.tree, 1)
        self.edit = button("Edit feature", self.begin_edit, role="line", symbol="draw")
        self.remove = button("Remove", self.remove_feature, role="line")
        buttons = row(gap=6)
        buttons.addWidget(self.edit, 1)
        buttons.addWidget(self.remove)
        col.addLayout(buttons)
        self.facts = W.QFrame()
        self.facts.setObjectName("detailStrip")
        info = row(self.facts, (12, 12, 12, 12), 6, True)
        self.summary = label("", "green")
        self.dimensions = label("", "name", True)
        self.amount = label("", "muted", True)
        self.status = label("", "small", True)
        verification = row(gap=5)
        self.verified = W.QLabel()
        self.verified.setPixmap(icon("check", "#008458").pixmap(18, 18))
        verification.addWidget(self.verified)
        verification.addWidget(self.summary, 1)
        info.addLayout(verification)
        for w in (self.dimensions, self.amount, self.status):
            w.setMinimumWidth(1)
            info.addWidget(w)
        col.addWidget(self.facts)
        self.finishes = W.QWidget()
        colors = row(self.finishes, gap=5)
        self.edges = W.QCheckBox("Edges")
        self.edges.setAccessibleName("Show visible edges")
        self.edges.setToolTip("Outline visible edges in the solid view")
        self.edges.setChecked(True)
        self.solid.edges = True
        self.edges.toggled.connect(self.edge_display)
        colors.addWidget(self.edges)
        colors.addWidget(spacer(19))
        colors.addWidget(label("Finish", "muted"))
        colors.addStretch()
        self.tints = {}
        for key, title in (
            ("silver", "Aluminum"),
            ("blue", "Cobalt"),
            ("carbon", "Graphite"),
            ("amber", "Gold"),
        ):
            w = button(
                title, lambda checked=False, k=key: self.finish(k), only=True, tip=title + " display finish"
            )
            w.setCheckable(True)
            w.setIconSize(C.QSize(18, 18))
            color = assembly_data.MATERIALS[key][0]
            w.setStyleSheet(
                "QPushButton{background:#" + color + ";border:3px solid white;border-radius:10px}"
                "QPushButton:focus{border:2px solid #1c49f4}"
            )
            colors.addWidget(w)
            self.tints[key] = w
        self.tint = "silver"
        col.addWidget(self.finishes)

    def edit_panel(self):
        page = W.QWidget()
        self.inspector.addWidget(page)
        col = row(page, gap=0, vertical=True)
        self.scroll = W.QScrollArea()
        self.scroll.setObjectName("profileScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setAccessibleName("Profile and operation dimensions")
        self.waiting = W.QWidget()
        pending = row(self.waiting, (16, 18, 16, 18), 9, True)
        self.work_title = label("", "lead", True)
        self.work_content = label("", "muted", True)
        pending.addWidget(self.work_title)
        pending.addWidget(self.work_content)
        pending.addStretch(1)
        self.waiting.hide()
        col.addWidget(self.waiting, 1)
        col.addWidget(self.scroll, 1)
        col.addWidget(rule())
        buttons = row(margins=(14, 10, 14, 12), gap=8)
        self.abort_button = button("Cancel", self.cancel, role="line")
        self.apply = button("Apply", self.confirm, role="primary", symbol="check")
        buttons.addWidget(self.abort_button)
        buttons.addWidget(self.apply, 1)
        col.addLayout(buttons)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.side.setFixedWidth(max(318, min(374, round(self.width() * 0.26))))
        small = self.width() < 1180
        for name, w in self.tools.items():
            w.setText("" if small and name == "select" else SHAPES.get(name, "Select"))
        self.open_button.setText("" if small else "Open")
        self.new_button.setText("" if small else "New")
        self.save_button.setText("Save" if small else "Save design")
        self.export_button.setText("STEP" if small else "Export STEP")
        self.title()

    def title(self):
        changed = self.features != self.saved
        prefix = "•   " if changed else ""
        compact = self.width() < 1180
        room = max(48, self.width() - (898 if compact else 1102))
        metrics = self.filename.fontMetrics()
        name = self.document_name
        if name.lower().endswith(".qdesign") and (compact or metrics.horizontalAdvance(prefix + name) > room):
            # Keep both the part number and its revision ahead of the common extension.
            name = Path(name).stem
        self.filename.setText(metrics.elidedText(prefix + name, Qt.ElideMiddle, room))
        self.filename.setToolTip(self.document_name)
        self.filename.setAccessibleName(self.document_name + (", modified" if changed else ""))

    def set_view(self, solid):
        solid = bool(solid and self.features and self.form is None)
        self.views.setCurrentIndex(int(solid))
        self.flat.setChecked(not solid)
        self.volume.setChecked(solid)
        self.snap.setVisible(not solid)
        for b in self.cameras.values():
            b.setVisible(solid)
        self.finishes.setVisible(solid)
        for widget in (self.change, self.before):
            widget.setVisible(bool(solid and self.baseline))
        self.coords.clear()
        if solid:
            self.drawing = "select"
            self.plane.tool("select")
            self.solid.setFocus()
            if not self.solid.proc and not self.solid.problem:
                self.show_mesh()
            self.note.setText(
                "Current" if self.baseline else "Drag to orbit   ·   Right-drag to pan   ·   Scroll to zoom"
            )
        else:
            self.plane.setFocus()
            self.notes()
        for key, b in self.tools.items():
            b.setChecked(not solid and self.drawing == key)
        self.sync_retry()

    def position(self, text):
        if self.views.currentWidget() is self.plane:
            self.coords.setText(text)

    def notes(self):
        if self.job:
            self.note.setText("Rebuilding the solid and checking STEP…")
            return
        self.note.setText(
            {
                "rectangle": "Draw between opposite corners.",
                "circle": "Place the center, then set the radius.",
                "slot": "Draw between the two end centers.",
                "polygon": "Click vertices. Enter or click the first vertex to close.",
                "select": "Edit the profile in the inspector."
                if self.form
                else "Select a feature or draw another profile."
                if self.features
                else "Draw a profile to start your part.",
            }[self.drawing]
        )

    def orient(self, name):
        if self.solid.camera:
            self.solid.camera.reset(name)
            self.solid.redraw()
            for key, w in self.cameras.items():
                w.setChecked(key == name)

    def orbit(self):
        for b in self.cameras.values():
            b.setChecked(False)

    def fit(self):
        if self.views.currentWidget() is self.plane:
            self.plane.fit()
        elif self.solid.camera:
            self.solid.camera.fit()
            self.solid.redraw()

    def tool(self, name):
        if self.job or self.form:
            return
        self.select(-1)
        self.drawing = name
        self.set_view(False)
        self.plane.tool(name)

    def issue(self, text):
        self.problem.setText(text)
        self.notice.setVisible(bool(text))

    def refresh(self, index=-1):
        self.title()
        self.tree.blockSignals(True)
        self.tree.clear()
        for i, f in enumerate(self.features):
            name = f"{i + 1:02d}    {OPS[f['op']]}   ·   {_profile_name(f)}"
            entry = W.QListWidgetItem(icon("disc" if f["shape"] == "circle" else f["shape"]), name)
            entry.setToolTip(name)
            self.tree.addItem(entry)
        self.tree.setCurrentRow(index)
        self.tree.blockSignals(False)
        self.total.setText(str(len(self.features)) + " / 32" if self.features else "")
        self.facts.setVisible(bool(self.features))
        self.selected(index)
        if self.features:
            self.describe()
        self.controls()

    def selected(self, index):
        if self.form or self.job:
            return
        self.plane.set_profiles(self.features, index)
        self.hint.setText(
            "Draw a profile and give it depth. Dimensions stay editable."
            if not self.features
            else "Edit a step to rebuild the features after it."
        )
        if self.features and index >= 0:
            stages = self.receipt["stages"]
            change = stages[index]["volume_mm3"] - (stages[index - 1]["volume_mm3"] if index else 0)
            sign = "+" if change > 0 else "−"
            self.status.setText(f"Step {index + 1:02d}    {sign}{_fmt(abs(change))} mm³")
        else:
            self.status.setText("Last verified feature")
        for widget in (self.edit, self.remove):
            widget.setVisible(bool(self.features))
            widget.setEnabled(index >= 0)

    def select(self, index):
        if not self.form and not self.job and -1 <= index < len(self.features):
            self.tree.setCurrentRow(index)

    def plan(self):
        return _plan(self.features)

    def compare_design(self, *, saved_path=None):
        if self.review or not self.open_button.isEnabled() or self.owner.pages.currentWidget() is not self:
            return
        from studio.design_comparison import enter

        enter(self, saved_path)

    def review_stock(self):
        if self.job or self.form or self.review or not self.features:
            return
        from studio.design_review import DesignReview

        try:
            page = DesignReview(self)
        except (ValueError, TypeError, KeyError, OSError):
            self.issue("Can’t verify plate stock. Rebuild the part and check its profile.")
            return
        self.review = page
        self.owner.pages.addWidget(page)
        self.owner.pages.setCurrentWidget(page)
        page.show_source()

    def controls(self):
        self.sync_retry()
        free = not self.job and not self.form and not self.before.isChecked()
        self.before.setEnabled(not self.job and not self.form)
        loaded = bool(self.features)
        for key, w in self.tools.items():
            w.setEnabled(free and (key == "select" or len(self.features) < 32))
        self.volume.setEnabled(free and loaded)
        self.flat.setEnabled(free)
        self.undo.setEnabled(free and bool(self.past))
        self.redo.setEnabled(free and bool(self.future))
        self.save_button.setEnabled(free and loaded)
        self.export_button.setEnabled(free and loaded)
        self.more_exports.setEnabled(free and loaded)
        self.more_exports.setToolTip(
            "Export for Blender, printing or another CAD tool"
            if free and loaded
            else "Finish a feature or open a design to export."
        )
        self.compare_button.setEnabled(free and loaded)
        tip = (
            (
                "Compare the last edit or choose an earlier design."
                if self.baseline
                else "Compare with a saved .qdesign part."
            )
            if free and loaded
            else "Finish a feature or open a design before comparing."
        )
        self.compare_button.setToolTip(tip)
        self.compare_button.setAccessibleDescription(tip)
        supported = False
        tip = "Start with a centered plate, then add four symmetric holes or a centered slot."
        if loaded and free:
            try:
                design_stock.project(self.plan())
                supported = True
                tip = "Review stock and tool coverage for this plate."
            except ValueError as exc:
                tip = str(exc)
        self.review_button.setToolTip(tip)
        self.review_button.setAccessibleDescription(tip)
        self.review_button.setEnabled(supported)
        self.new_button.setEnabled(free)
        self.open_button.setEnabled(free)
        self.back.setEnabled(free)
        self.snap.setEnabled(not self.job)
        self.tree.setEnabled(free)
        self.finishes.setEnabled(free)
        busy = bool(self.job and not self.form)
        self.waiting.setVisible(busy)
        self.scroll.setVisible(not busy)
        self.scroll.setEnabled(not self.job)
        self.plane.setEnabled(not self.job)
        if self.form:
            self.validate()
        elif self.job:
            self.apply.setEnabled(False)
        self.abort_button.setText("Stop" if self.job else "Cancel")
        self.abort_button.setAccessibleName("Stop rebuild" if self.job else "Cancel edit")

    def drawn(self, shape):
        if self.job:
            return
        if self.form:
            self.form.reposition(shape)
            return
        if self.drawing == "select":
            i = self.tree.currentRow()
            if i >= 0 and shape["shape"] == self.features[i]["shape"]:
                self.start_edit({**self.features[i], **shape}, i)
            return
        if self.drawing != shape.get("shape"):
            return
        first = not self.features
        self.start_edit(dict(shape, op="pad", z=0, depth=8) if first else dict(shape, op="through"), None)

    def begin_edit(self, *_):
        i = self.tree.currentRow()
        if self.job or self.form or i < 0:
            return
        self.start_edit(self.features[i], i)

    def start_edit(self, f, i):
        self.edit_index = i
        first = not self.features or i == 0
        top = 0
        if not first:
            top = self.receipt["stages"][-1 if i is None else i - 1]["bounds_mm"][5]
        self.drawing = "select"
        self.plane.tool("select")
        self.plane.set_profiles(self.features, -1 if i is None else i)
        self.inspector.setCurrentIndex(1)
        self.form = FeatureForm(deepcopy(f), first, round(top, 8))
        self.form.setContentsMargins(16, 15, 16, 10)
        self.form.changed.connect(self.validate)
        self.form.confirmed.connect(self.confirm)
        self.scroll.setWidget(self.form)
        self.scroll.verticalScrollBar().setValue(0)
        self.set_view(False)
        self.controls()

    def candidate(self):
        features = self.features.copy()
        edited = self.form.profile()
        if self.edit_index is None:
            features.append(edited)
        else:
            features[self.edit_index] = edited
        return design_plan.validate(_plan(features))

    def validate(self):
        if not self.form:
            return
        self.apply.setEnabled(False)
        title = "Update feature" if self.edit_index is not None else OPS[self.form.operation]
        self.apply.setText(title)
        self.apply.setAccessibleName(title)
        try:
            plan = self.candidate()
        except ValueError as e:
            self.form.show_heights(None)
            self.form.show_changes(None, None)
            self.issue(str(e))
            self.plane.draft(None, invalid=True)
            return
        self.issue("")
        features = plan["features"]
        profile = features[-1 if self.edit_index is None else self.edit_index]
        self.form.show_heights(profile)
        if self.edit_index is not None:
            i = self.edit_index
            self.form.show_changes(self.features[i], profile, len(features) - i - 1)
        self.plane.draft(profile)
        self.apply.setEnabled(not self.job and self.features != features)

    def drop_form(self):
        if self.form:
            w = self.scroll.takeWidget()
            w.hide()
            w.deleteLater()
            self.form = None
        self.edit_index = None
        self.plane.draft(None)
        self.inspector.setCurrentIndex(0)

    def cancel(self):
        if self.before.isChecked():
            self.before.click()
            return
        if self.job:
            self.abort("Stopped. The last checked design is unchanged.")
            return
        self.issue("")
        if self.form:
            i = self.edit_index
            self.drop_form()
            self.refresh(i if i is not None else -1)
            self.set_view(bool(self.features))
        elif self.drawing != "select":
            self.tool("select")
        elif self.views.currentWidget() is self.plane and self.features:
            self.set_view(True)
        else:
            self.select(-1)

    def confirm(self):
        if self.job or not self.form or not self.apply.isEnabled():
            return
        try:
            plan = self.candidate()
        except ValueError as e:
            self.issue(str(e))
            return
        self.run(
            plan["features"], "edit", self.edit_index if self.edit_index is not None else len(self.features)
        )

    def remove_feature(self):
        i = self.tree.currentRow()
        if self.job or self.form or i < 0:
            return
        features = self.features[:i] + self.features[i + 1 :]
        try:
            if features:
                design_plan.validate(_plan(features))
        except ValueError as e:
            self.issue(f"Can’t remove this step. {e}")
            return
        self.run(features, "edit", min(i, len(features) - 1))

    def travel(self, direction):
        source = self.past if direction < 0 else self.future
        if source and not self.job and not self.form:
            features = source[-1]
            self.run(features, "undo" if direction < 0 else "redo", len(features) - 1)

    def run(self, features, action, index, name=None):
        if self.job:
            return
        self.issue("")
        if not features:
            self.adopt([], action, index, name, None, None)
            return
        try:
            payload = design_plan.dumps(_plan(features))
            tmp = TemporaryDirectory(prefix="qcam-design-")
        except (OSError, ValueError):
            self.issue("Couldn’t prepare a private design build.")
            return
        self.pending = (features, action, index, name, tmp)
        self.job = job = C.QProcess(self)
        job.setProcessEnvironment(self.owner.private_environment())
        job.setWorkingDirectory(tmp.name)
        job.readyReadStandardOutput.connect(lambda: self.limit(job))
        job.errorOccurred.connect(
            lambda *_: self.abort("Couldn’t start the local solid builder.") if self.job is job else None
        )
        job.finished.connect(lambda code, status: self.complete(job, code, status))
        self.inspector.setCurrentIndex(1)
        if not self.form:
            self.work_title.setText(
                {"undo": "Undoing change", "redo": "Redoing change", "open": "Opening design"}.get(
                    action, "Updating part"
                )
            )
            count = len(features)
            self.work_content.setText(
                f"Rebuilding {count} {'feature' if count == 1 else 'features'} and reopening STEP to check the result."
            )
        self.controls()
        self.apply.setText("Rebuilding…")
        self.notes()
        self.check_timer.start(90000)
        job.start(str(self.owner.worker_python), ["-IB", str(Path(__file__).with_name("design_build.py"))])
        if self.job is job:
            job.write(payload)
            job.closeWriteChannel()

    def limit(self, job):
        if job is self.job and job.bytesAvailable() > design_build.REPLY_LIMIT:
            self.abort(design_build.ERROR)

    def abort(self, text):
        if not self.job:
            return
        self.check_timer.stop()
        process, self.job = self.job, None
        self.solid.dispose(process)
        self.pending[-1].cleanup()
        self.pending = None
        if not self.form:
            self.inspector.setCurrentIndex(0)
        self.controls()
        self.notes()
        self.issue(text)

    def complete(self, job, code, status):
        if job is not self.job:
            return
        self.check_timer.stop()
        features, action, index, name, tmp = self.pending
        raw = job.readAllStandardOutput().data()
        error = design_build.ERROR
        try:
            if code or status != C.QProcess.NormalExit:
                if 0 < len(raw) <= design_build.REPLY_LIMIT:
                    reason = json.loads(raw)
                    if type(reason) is dict and type(reason.get("error")) is str:
                        text = reason["error"]
                        if (
                            text.isprintable()
                            and 0 < len(text) <= 230
                            and "/" not in text
                            and "\\" not in text
                        ):
                            error = text
                self.abort(error)
                return
            receipt = design_build.verify(raw, _plan(features), Path(tmp.name))
        except (ValueError, TypeError, KeyError, IndexError, RecursionError, OSError, OverflowError):
            self.abort(error)
            return
        self.job = self.pending = None
        job.deleteLater()
        self.adopt(features, action, index, name, tmp, receipt)

    def adopt(self, features, action, index, name, tmp, receipt):
        self.issue("")
        self.drop_form()
        if action in ("open", "new"):
            self.past.clear()
            self.future.clear()
            self.saved = features
            self.document_name = name
            self.tint = "silver"
        elif action == "undo":
            self.future.append(self.features)
            self.past.pop()
        else:
            self.past.append(self.features)
            self.past = self.past[-80:]
            if action == "redo":
                self.future.pop()
            else:
                self.future.clear()
        previous = self.asset
        self.transition(action, features, receipt)
        self.asset, self.receipt = tmp, receipt
        self.features = features
        self.drawing = "select"
        self.plane.tool("select")
        self.refresh(index)
        if features:
            self.show_mesh(keep_pose=action != "open" and previous is not None)
        else:
            self.solid.shutdown()
            self.solid.camera = None
            self.solid.image = None
        if previous and not self.baseline:
            previous.cleanup()
        if action in ("new", "open"):
            self.plane.fit()
        self.set_view(bool(features))
        C.QTimer.singleShot(0, self.reveal_selected)

    def release_baseline(self):
        if self.baseline:
            self.baseline[0].cleanup()
            self.baseline = None

    def transition(self, action, features, receipt):
        self.release_baseline()
        self.before.setChecked(False)
        self.before.setText("Show before")
        if not self.asset or action in ("new", "open") or not features or len(features) != len(self.features):
            return
        changed = [i for i, (a, b) in enumerate(zip(self.features, features)) if a != b]
        if not changed:
            return
        self.baseline = (self.asset, self.receipt, self.features)
        idx = changed[0]
        old, new = self.features[idx], features[idx]
        caption = f"Step {idx + 1:02d}"
        fields = [k for k in new if old.get(k) != new[k]]
        if len(fields) == 1 and fields[0] in LABELS and fields[0] in old:
            field = fields[0]
            suffix = "" if field == "angle" else " mm"
            caption = LABELS[field] + f"  {old[field]:g} → {new[field]:g}" + suffix
        delta = receipt["geometry"]["volume_mm3"] - self.receipt["geometry"]["volume_mm3"]
        change = ("+" if delta > 0.0005 else "−" if delta < -0.0005 else "") + _fmt(abs(delta))
        self.change.setText(f"{caption}     ·     Net {change} mm³")
        self.change.setToolTip("Net change in solid volume. Equal volume can still mean different shapes.")
        self.before.setAccessibleName("Show before")

    def compare(self, previous):
        if not self.baseline or self.job or self.form:
            self.before.setChecked(False)
            return
        self.before.setText("Show current" if previous else "Show before")
        self.before.setAccessibleName(self.before.text())
        self.before.setToolTip(
            "Return to current design" if previous else "Inspect the last version before this edit"
        )
        self.controls()
        self.tree.setEnabled(not previous)
        self.selected(self.tree.currentRow())
        if previous:
            self.hint.setText("Before the edit. Return to current to make changes.")
            self.edit.setEnabled(False)
            self.remove.setEnabled(False)
            self.status.setText("Previous version   ·   Read only")
        for i, f in enumerate(self.baseline[2] if previous else self.features):
            title = f"{i + 1:02d}    {OPS[f['op']]}   ·   {_profile_name(f)}"
            item = self.tree.item(i)
            item.setText(title)
            item.setToolTip(title)
        self.describe()
        self.show_mesh()
        self.note.setText("Before edit" if previous else "Current")
        self.before.setFocus()

    def describe(self):
        previous = self.before.isChecked()
        g = (self.baseline[1] if previous else self.receipt)["geometry"]
        bounds = g["bounds_mm"]
        self.verified.setVisible(not previous)
        self.summary.setText("Before edit   ·   Read only" if previous else "STEP reopened   ·   1 solid")
        self.dimensions.setText(" × ".join(_fmt(b - a) for a, b in zip(bounds, bounds[3:])) + " mm")
        self.amount.setText(_fmt(g["volume_mm3"]) + " mm³")

    def reveal_selected(self):
        if self.tree.currentItem():
            self.tree.scrollToItem(self.tree.currentItem(), W.QAbstractItemView.EnsureVisible)

    def edge_display(self, on):
        self.solid.edges = on
        if self.solid.isVisible():
            self.solid.redraw()

    def can_retry(self):
        return bool(
            self.solid.problem
            and not self.solid.proc
            and self.solid.display
            and self.views.currentWidget() is self.solid
            and self.asset
            and self.receipt
            and not self.job
            and not self.form
        )

    def sync_retry(self):
        self.retry_button.setVisible(self.can_retry())

    def view_failed(self):
        self.sync_retry()
        self.issue(_VIEW_ERROR)

    def retry_3d(self):
        if not self.isVisible() or not self.can_retry():
            return
        self.show_mesh()
        if self.solid.proc:
            self.solid.setFocus()

    def show_mesh(self, keep_pose=True):
        if not self.receipt:
            return
        if not self.solid.display:
            self.solid.failure()
            return
        try:
            if self.before.isChecked():
                asset, receipt, features = self.baseline
                other = self.receipt
            else:
                asset, receipt, features = self.asset, self.receipt, self.features
                other = self.baseline[1] if self.baseline else None
            folder = Path(asset.name)
            if self.solid.problem:
                plan = design_plan.dumps(_plan(features))
                step = assembly_data._read(folder, "model.step", design_build.STEP_LIMIT)
                if sha256(plan).hexdigest() != receipt["plan"] or sha256(step).hexdigest() != receipt["step"]:
                    raise ValueError
            path = folder / "part.mesh"
            mesh = assembly_data._read(folder, path.name, design_build.MESH_LIMIT)
            if sha256(mesh).hexdigest() != receipt["mesh"]:
                raise ValueError
            expected_mesh = receipt["mesh"]
            if self.tint != "silver":
                offset = assembly_data.HEADER.size
                path = folder / (self.tint + ".mesh")
                visual = (
                    mesh[:offset]
                    + design_build.material(self.tint)
                    + mesh[offset + assembly_data.PART.size :]
                )
                if not path.exists():
                    with path.open("xb") as f:
                        f.write(visual)
                if assembly_data._read(folder, path.name, design_build.MESH_LIMIT) != visual:
                    raise ValueError
                expected_mesh = sha256(visual).hexdigest()
            for k, w in self.tints.items():
                selected = k == self.tint
                w.setChecked(selected)
                ink = "#172238" if k in ("silver", "amber") else "#ffffff"
                w.setIcon(icon("check", ink) if selected else G.QIcon())
            box = receipt["geometry"]["bounds_mm"]
            if other:
                limits = other["geometry"]["bounds_mm"]
                box = [(min if i < 3 else max)(a, b) for i, (a, b) in enumerate(zip(box, limits))]
            self.solid.part(path, box, keep_pose, mesh_sha256=expected_mesh, finish=self.tint)
            if not keep_pose:
                self.orbit()
                self.cameras["Iso"].setChecked(True)
            if not self.solid.problem and self.problem.text() in (_VIEW_ERROR, _DATA_ERROR):
                self.issue("")
        except (ValueError, OSError):
            self.solid.failure()
            self.issue(_DATA_ERROR)
        finally:
            self.sync_retry()

    def finish(self, name):
        if self.receipt and not self.job and name in self.tints:
            self.tint = name
            self.show_mesh()
            self.note.setText("Display and glTF finish   ·   STEP geometry is unchanged")

    def document_scope(self):
        """Remember the editable owner and state across a native dialog."""
        owners = (
            self.owner.pages.currentWidget(),
            self.asset,
            self.receipt,
            self.features,
            self.saved,
            self.job,
            self.form,
            self.review,
            self.baseline,
        )
        state = (
            self.document_name,
            self.drawing,
            self.before.isChecked(),
            self.owner._closing,
            self.tree.currentRow(),
        )
        return owners, state

    def current_document(self, scope):
        owners, state = self.document_scope()
        return state == scope[1] and all(a is b for a, b in zip(owners, scope[0]))

    def confirm_replace(self):
        if self.job or self.form or self.drawing != "select" or self.features != self.saved:
            scope = self.document_scope()
            result = W.QMessageBox.question(
                self,
                "Keep this design?",
                "Discard unsaved changes to this manual design?",
                W.QMessageBox.Cancel | W.QMessageBox.Discard,
                W.QMessageBox.Cancel,
            )
            return result == W.QMessageBox.Discard and self.current_document(scope)
        return True

    def can_replace_design(self):
        return (
            self.owner.pages.currentWidget() is self
            and not self.owner._closing
            and not self.review
            and not self.before.isChecked()
            and not self.job
            and not self.form
        )

    def new(self):
        if not self.can_replace_design():
            return
        scope = self.document_scope()
        if self.confirm_replace() and self.current_document(scope):
            self.adopt([], "new", -1, "Untitled part", None, None)

    def open(self):
        if not self.can_replace_design():
            return
        scope = self.document_scope()
        path, _ = W.QFileDialog.getOpenFileName(
            self,
            "Open design or comparison",
            "",
            "Create designs and comparisons (*.qdesign *.qcompare);;Editable design (*.qdesign);;Saved comparison (*.qcompare)",
        )
        if not path or not self.current_document(scope):
            return
        if Path(path).suffix.lower() == ".qcompare":
            self.compare_design(saved_path=path)
            return
        try:
            raw = documents.read_document(path, design_build.PLAN_LIMIT)
            plan = design_plan.loads(raw.decode("utf-8"))
        except (ValueError, OSError, RecursionError):
            self.issue("Open a valid .qdesign file, up to 256 KiB. Your current part is unchanged.")
            return
        if self.confirm_replace() and self.current_document(scope):
            self.run(plan["features"], "open", len(plan["features"]) - 1, Path(path).name)

    def _save(self, kind):
        if not self.can_replace_design() or not self.features:
            return
        scope = self.document_scope()
        asset, receipt, finish = self.asset, deepcopy(self.receipt), self.tint
        editable = kind == "qdesign"
        caption = "Save editable design" if editable else "Export " + kind.upper()
        path, _ = W.QFileDialog.getSaveFileName(
            self,
            caption,
            "part." + kind,
            caption + " (*." + kind + ")",
            options=W.QFileDialog.DontConfirmOverwrite,
        )
        if not path:
            return
        dest = Path(path)
        if dest.suffix.lower() != "." + kind:
            dest = dest.with_name(dest.name + "." + kind)

        def check():
            if not self.current_document(scope) or self.tint != finish or self.receipt != receipt:
                raise ValueError
            design_build.export_inputs(kind, self.plan(), Path(asset.name), receipt)

        try:
            if not self.current_document(scope) or self.tint != finish:
                raise ValueError
            data = design_build.export_file(kind, self.plan(), Path(asset.name), receipt, finish)
            documents.publish(dest, data, before_write=check)
        except delivery_formats.DesignMeshError:
            self.issue("Mesh check failed. Export STEP to keep the solid or save the editable design.")
            return
        except FileExistsError:
            self.issue("That file already exists. Choose a new name.")
            return
        except (OSError, ValueError):
            self.issue("Couldn’t verify and save the file. The open design is unchanged.")
            return
        if editable:
            self.document_name = dest.name
            self.saved = self.features
            self.title()
        self.issue("")
        self.note.setText(
            ("Saved design   ·   " if editable else "Exported " + kind.upper() + "   ·   ") + dest.name
        )

    def save(self):
        self._save("qdesign")

    def export(self):
        self._save("step")

    def commands(self):
        scope = self.document_scope()

        def available():
            return self.action_list() if self.current_document(scope) else []

        self.owner.command_dialog(available)

    def action_list(self):
        options = [
            ("Back to Create", self.back),
            ("New design", self.new_button),
            ("Open design or comparison…", self.open_button),
            ("Compare designs…", self.compare_button),
            ("Save design…", self.save_button),
            ("Export STEP…", self.export_button),
            ("Review plate stock", self.review_button),
            (self.before.text(), self.before),
            ("Undo", self.undo),
            ("Redo", self.redo),
            ("Show sketch", self.flat),
            ("Show solid", self.volume),
            ("Retry 3D", self.retry_button),
            ("Edit feature", self.edit),
            ("Remove feature", self.remove),
            ("Fit", self.fit_button),
            (self.abort_button.text(), self.abort_button),
            (self.apply.text(), self.apply),
        ]
        options.extend(
            ("Draw " + SHAPES[k].lower() if k != "select" else "Select", b) for k, b in self.tools.items()
        )
        options.extend((k + " view", b) for k, b in self.cameras.items())
        if self.form:
            options.extend((b.accessibleName(), b) for b in self.form.height_buttons)
            # The active operation already has the apply action. An identically
            # named selector would silently do nothing when chosen in Commands.
            options.extend(("Switch to " + OPS[k], b) for k, b in self.form.ops.items() if not b.isChecked())
            options.extend(
                (b.text() + " pattern", b)
                for b in getattr(self.form, "patterns", {}).values()
                if not b.isChecked()
            )
        if self.more_exports.isVisible() and self.more_exports.isEnabled():
            options.extend(("Export " + action.text(), action) for action in self.formats.values())
        return [(text, w) for text, w in options if w.isEnabled() and w.isVisible()]

    def leave(self):
        if self.job or self.form:
            return
        self.owner.pages.setCurrentIndex(0)
        for shortcut in self.owner.shortcuts:
            shortcut.setEnabled(True)
        self.owner.design_action.setText("Resume design")
        self.owner.manual.setText("Resume design")
        self.owner.manual.setAccessibleName("Resume design")
        self.owner.manual.setToolTip("Resume design")
        if self.owner.manual.isVisible():
            self.owner.manual.setFocus()
        else:
            self.owner.focus_prompt()

    def shutdown(self):
        if self.review:
            self.review.shutdown()
        if self.job:
            self.abort("")
        self.solid.shutdown()
        self.release_baseline()
        if self.asset:
            self.asset.cleanup()
            self.asset = None

"""Create desktop. All model state belongs to the checked revision."""

import json
import os
import sys
from pathlib import Path
from hashlib import sha256

from PySide6 import QtGui as G, QtWidgets as W, QtCore as C
from PySide6.QtCore import Qt

import delivery_formats
import project
import schema
import viewer
from studio import (
    continuity,
    transport,
    measure,
    documents,
    interface,
    angle_review,
    marks,
    clarify,
    language,
)
from studio.workspace import SessionActions
from studio.review import ReviewPane
from studio.cam_panel import CutterPane
from studio.stock_panel import StockPanel
from studio.camera import ANGLES
from studio.canvas import Canvas
from studio.chat import Chat
from studio.welcome import Welcome
from studio.controls import button, label, row, rule, spacer, css, icon


def title(spec):
    if spec["kind"] == "plate" and spec["slot_length"]:
        return "Slotted plate"
    if spec["kind"] == "flange":
        if spec["bolt_count"]:
            return "Bolt flange"
        return "Spacer ring" if spec["bore_diameter"] else "Disk"
    return viewer.TITLES[spec["kind"]]


def measure_fields(spec):
    # Serialized projects sort their keys. Keep controls in the same order after reopening.
    required, optional = schema.FAMILIES[spec["kind"]]
    for key in required + optional:
        value = spec.get(key, 0)
        if key in viewer.LABELS and value:
            yield viewer.LABELS[key], viewer.number(value) + (" mm" if key != "bolt_count" else ""), key


def check_result(payload, base):
    if not isinstance(payload, dict) or type(payload.get("reply")) is not str:
        raise ValueError()
    if "folder" not in payload:
        if set(payload) - {"reply", "advisory"}:
            raise ValueError()
        return
    file = payload["folder"]
    if not transport.FOLDER.fullmatch(file) or not transport.check_private(base):
        raise ValueError()
    folder = base / file
    if not transport.check_private(folder):
        raise ValueError()
    spec = dict(schema.validate(payload["spec"]), units="mm")
    if spec != payload["spec"] or not payload["closed"]:
        raise ValueError()
    expected = {
        "preview.png",
        "model.stl",
        "model.html",
        "model.scad",
        "part.zip",
        "report.json",
        "parameters.json",
    }
    if payload["step"]:
        expected.add("model.step")
    if set(payload["sha256"]) != expected:
        raise ValueError()
    for name, digest in payload["sha256"].items():
        if sha256(transport.checked_bytes(folder, name)).hexdigest() != digest:
            raise ValueError()
    if json.loads(transport.checked_bytes(folder, "parameters.json")) != spec:
        raise ValueError()


class Window(SessionActions, W.QMainWindow):
    settled = C.Signal()

    def __init__(self, worker_python, renderer=None):
        super().__init__()
        self.worker_python = Path(worker_python)
        self.root = Path(__file__).resolve().parent.parent
        self.output = Path.home() / project.FOLDER
        self.revisions = []
        self.index = -1
        self._pending = None
        self._token = 0
        self._cancelled = False
        self._closing = False
        self._view_scale = 1
        self.shortcuts = []
        self.setWindowTitle("Create")
        self.setWindowIcon(G.QIcon(str(self.root / "assets/icon.png")))
        self.setMinimumSize(1024, 680)
        self.resize(1440, 900)
        self.setStyleSheet(css())
        shell = W.QWidget()
        shell.setObjectName("sheet")
        self.pages = W.QStackedWidget()
        self.pages.addWidget(shell)
        self.setCentralWidget(self.pages)
        self.project_page = None
        self.design_page = self.design_action = None
        self.can_sketch = self.worker_python != Path(sys.executable) or project.has_step()
        self.project_key = None
        self.gallery = None
        self.browse_action = None
        col = row(shell, gap=0, vertical=True)
        header = W.QFrame()
        header.setObjectName("toolbar")
        header.setFixedHeight(58)
        bar = row(header, (15, 0, 14, 0), 8)
        self.mark = label()
        self.mark.setPixmap(self.windowIcon().pixmap(30, 30))
        bar.addWidget(self.mark)
        bar.addWidget(label("Create", "mark"))
        bar.addSpacing(6)
        self.create = button("File", None, role="primary")
        self.create.setFixedWidth(109)
        self.create.setIcon(icon("down", "#ffffff"))
        self.create.setLayoutDirection(Qt.RightToLeft)
        self.create.setAccessibleName("File and project actions")
        bar.addWidget(self.create)
        self.new_menu = W.QMenu(self.create)
        self.create.setMenu(self.new_menu)
        self.new_menu.setToolTipsVisible(True)
        self.fresh = self.new_menu.addAction(icon("add"), "New part", self.new_project)
        self.fresh.setToolTip("Start a blank part with a new chat.")
        self.start_section_end = self.new_menu.addSeparator()
        self.setup_sessions()
        self.keep_local = self.chat_menu.addAction("Keep chat offline")
        self.keep_local.setToolTip("Turn off agents until you uncheck this option or quit Create.")
        self.keep_local.setCheckable(True)
        self.keep_local.toggled.connect(self.set_local_only)
        self.enlarge = self.chat_menu.addAction("Increase text size", lambda: self.text_size(1))
        self.reduce = self.chat_menu.addAction("Decrease text size", lambda: self.text_size(-1))
        self.default_size = self.chat_menu.addAction("Reset text size", lambda: self.text_size(0))
        self.new_menu.addAction("Find a command…", self.commands)
        bar.addSpacing(4)
        bar.addWidget(label("›", "muted"))
        self.doc = label("New part", "name")
        self.doc.setMinimumWidth(124)
        bar.addWidget(self.doc)
        bar.addStretch()
        self.history = button("History", None, symbol="history", tip="Switch revisions or view changes")
        self.history_menu = W.QMenu(self.history)
        self.history.setMenu(self.history_menu)
        self.history_menu.aboutToShow.connect(self.rebuild_history)
        self.back = button(
            "Previous",
            lambda: self.show_revision(self.index),
            symbol="left",
            tip="Previous revision",
            only=True,
        )
        self.next = button(
            "Next", lambda: self.show_revision(self.index + 2), symbol="right", tip="Next revision", only=True
        )
        self.search = button("Commands", self.commands, symbol="search", only=True, tip="Find a command · ⌘K")
        for w in (self.back, self.history, self.next, spacer(), self.search):
            bar.addWidget(w)
        self.new = button("New", self.new_project, symbol="add", tip="New part")
        bar.addWidget(self.new)
        self.export = button(
            "Export", None, role="primary", symbol="export", tip="Save files for the selected revision"
        )
        bar.addWidget(self.export)
        self.file_menu = W.QMenu(self.export)
        self.file_menu.aboutToShow.connect(self.rebuild_exports)
        self.export.setMenu(self.file_menu)
        self.panel = button(
            "Inspector", self.toggle_panel, symbol="panel", only=True, tip="Show or hide design chat"
        )
        self.panel.setCheckable(True)
        self.panel.setChecked(True)
        bar.addWidget(self.panel)
        col.addWidget(header)
        col.addWidget(rule())
        workspace = row(gap=0)
        col.addLayout(workspace, 1)
        drawing = row(gap=0, vertical=True)
        workspace.addLayout(drawing, 1)
        ribbon = W.QFrame()
        ribbon.setFixedHeight(49)
        tools = row(ribbon, (11, 0, 12, 0), 3)
        self.view_buttons = {}
        for name in ANGLES:
            action = button(
                name,
                lambda checked=False, preset=name: self.canvas.preset(preset),
                symbol="cube" if name == "Iso" else "",
                tip=name + " view",
            )
            action.setCheckable(True)
            tools.addWidget(action)
            self.view_buttons[name] = action
        tools.addWidget(spacer())
        self.dimensions = button("Measure", self.facts, symbol="ruler", tip="Show nominal callouts")
        self.dimensions.setCheckable(True)
        tools.addWidget(self.dimensions)
        self.finish = button("Finish", self.finish_view, symbol="color", tip="Toggle blue finish", only=True)
        self.finish.setCheckable(True)
        tools.addWidget(self.finish)
        self.in_context = button(
            "Assembly", self.preview_revision, role="line", symbol="cube", tip="Preview revision in assembly"
        )
        tools.addWidget(self.in_context)
        tools.addStretch()
        self.minus = button("Zoom out", lambda: self.canvas.zoom(1 / 1.17), symbol="subtract", only=True)
        self.plus = button("Zoom in", lambda: self.canvas.zoom(1.17), symbol="add", only=True)
        self.fit = button("Fit", lambda: self.canvas.fit(), symbol="fit", tip="Fit part · Home")
        for ctrl in (self.minus, self.plus, self.fit):
            tools.addWidget(ctrl)
        drawing.addWidget(ribbon)
        drawing.addWidget(rule())
        self.canvas = Canvas(renderer)
        self.canvas.orbitChanged.connect(self.orbit)
        drawing.addWidget(self.canvas, 1)
        self.ribbon = ribbon
        from studio.launch import safe_renderer
        from studio import assembly_data

        self.assembly_display = safe_renderer("Assembly") if renderer else None
        if self.assembly_display and assembly_data.FOLDER.is_dir():
            from studio.projects import Gallery

            try:
                self.gallery = Gallery(self)
            except (ValueError, OSError):
                self.gallery = None
            if self.gallery:
                drawing.addWidget(self.gallery, 1)
                self.browse_action = G.QAction(icon("cube"), "Explore assemblies", self.new_menu)
                self.browse_action.triggered.connect(lambda: self.browse("inspection"))
                self.new_menu.insertAction(self.start_section_end, self.browse_action)
        title = "Sketch a part" if self.can_sketch else "Set up sketching…"
        self.design_action = G.QAction(icon("draw"), title, self.new_menu)
        self.design_action.triggered.connect(self.design)
        self.new_menu.insertAction(self.browse_action or self.start_section_end, self.design_action)
        if self.gallery:
            self.manual = self.gallery.manual
        else:
            # The sketch workspace needs a verified STEP worker, never a sample gallery.
            blank = row(self.canvas, gap=0, vertical=True)
            blank.addStretch()
            blank.addSpacing(216)
            self.manual = button(title, self.design, role="primary", symbol="draw")
            blank.addWidget(self.manual, 0, Qt.AlignHCenter)
            blank.addStretch()
        drawing.addWidget(rule())
        foot = W.QFrame()
        foot.setFixedHeight(43)
        footrow = row(foot, (16, 0, 13, 0), 15)
        self.size_text = label("Millimetres", "muted")
        self.solid = label("", "green")
        self.mesh = label("", "green")
        self.volume = label("", "muted")
        footrow.addWidget(self.size_text)
        footrow.addWidget(self.volume)
        footrow.addStretch()
        footrow.addWidget(self.mesh)
        footrow.addWidget(self.solid)
        drawing.addWidget(foot)
        self.divide = rule(True)
        workspace.addWidget(self.divide)
        self.inspector = W.QFrame()
        self.inspector.setObjectName("chatPane")
        side = row(self.inspector, gap=0, vertical=True)
        tabs = W.QFrame()
        tabs.setFixedHeight(49)
        head = row(tabs, (11, 0, 11, 0))
        self.talk = button("Design chat", None, role="tab", symbol="chat")
        self.props = button("Dimensions", None, role="tab", symbol="ruler")
        self.review = button("Review", None, role="tab", symbol="list")
        self.cam = button("CAM", None, role="tab", tip="CAM · Local cutter coverage")
        # The toolbar order differs from the inspector stack. Accessibility
        # actions can change checked state without emitting clicked.
        self.inspector_tabs = (self.talk, self.props, self.review, self.cam)
        for index, tab in enumerate(self.inspector_tabs):
            tab.setCheckable(True)
            tab.toggled.connect(lambda _checked, page=index: self.tab(page))
        for tab in (self.talk, self.props, self.cam, self.review):
            head.addWidget(tab)
        head.addStretch()
        side.addWidget(tabs)
        side.addWidget(rule())
        self.deck = W.QStackedWidget()
        self.chat = Chat()
        self.canvas.welcome = Welcome(self.canvas, self.chat)
        self.chat.send.connect(self.submit)
        self.chat.cancel.connect(self.stop)
        self.chat.restore.connect(self.show_revision)
        self.chat.measure.connect(self.measure_span)
        self.chat.inspect.clicked.connect(self.check_mounting_change)
        self.deck.addWidget(self.chat)
        self.inspect = W.QScrollArea()
        self.inspect.setWidgetResizable(True)
        self.inspect.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.inspect.setAccessibleName("Model dimensions and checks")
        self.deck.addWidget(self.inspect)
        self.reviewer = ReviewPane(self)
        self.deck.addWidget(self.reviewer)
        self.cutters = CutterPane(self)
        self.deck.addWidget(self.cutters)
        self.stock = StockPanel(self, drawing, foot)
        self.deck.addWidget(self.stock)
        self.canvas.stockShown.connect(self.stock.display)
        self.cam.setVisible(True)
        side.addWidget(self.deck)
        workspace.addWidget(self.inspector)
        for key, slot in (
            ("Ctrl+=", lambda: self.text_size(1)),
            ("Ctrl++", lambda: self.text_size(1)),
            ("Ctrl+-", lambda: self.text_size(-1)),
            ("Ctrl+0", lambda: self.text_size(0)),
            ("Ctrl+O", self.open_session),
            ("Ctrl+S", self.save_session),
            ("Ctrl+K", self.commands),
            ("Ctrl+J", self.focus_prompt),
            ("Ctrl+N", self.new_project),
            ("Ctrl+Shift+E", self.open_folder),
            ("Escape", self.stop),
            ("Ctrl+[", lambda: self.show_revision(self.index)),
            ("Ctrl+]", lambda: self.show_revision(self.index + 2)),
        ):
            sc = G.QShortcut(G.QKeySequence(key), self)
            sc.activated.connect(slot)
            self.shortcuts.append(sc)
        self.tab(0)
        self.controls()
        self._layout()
        self.chat.prompt.setFocus()

    def text_size(self, delta):
        self.focus_prompt()
        self.chat.zoom_text(self.chat.font_step + delta if delta else 0)
        self._layout()
        self.controls()

    def set_local_only(self, checked):
        self.focus_prompt()
        self.chat.local_only(checked)

    def _layout(self):
        self.inspector.setFixedWidth(max(337, min(464, round(self.width() * 0.309))))
        compact = self.inspector.width() < 430
        self.talk.setText("Chat" if compact else "Design chat")
        for tab, symbol in ((self.talk, "chat"), (self.props, "ruler"), (self.review, "list")):
            tab.setIcon(G.QIcon() if compact else icon(symbol))
        self.volume.setVisible(self.width() >= 1160 or not self.panel.isChecked())
        self.chat.prompt.setFixedHeight((63 if self.height() < 740 else 79) + 4 * self.chat.font_step)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "chat"):
            self._layout()

    def toggle_panel(self):
        on = self.panel.isChecked()
        if self.stock.plan and not on:
            self.stock.pause()
        self.divide.setVisible(on)
        self.inspector.setVisible(on)
        if on and self.talk.isChecked():
            self.chat.prompt.setFocus()
        elif not on:
            self.canvas.setFocus()
        self._layout()
        self.reviewer.sync_overlay()
        self.cutters.sync()

    def focus_prompt(self):
        if not self.panel.isChecked():
            self.panel.click()
        self.tab(0)
        self.chat.prompt.setFocus()

    def tab(self, index):
        if index and self.index < 0:
            return
        if self.stock.plan:
            self.stock.close_study()
        self.deck.setCurrentIndex(index)
        for page, tab in enumerate(self.inspector_tabs):
            with C.QSignalBlocker(tab):
                tab.setChecked(index == page)
        self.reviewer.sync_overlay()
        self.cutters.sync()
        if not index:
            self.chat.follow()

    def measure_span(self, n, question):
        if self.opening or self._pending is not None or not 1 <= n <= len(self.revisions):
            return
        interval = measure.model_span(question, self.revisions[n - 1]["spec"])
        if interval:
            if self.index != n - 1:
                self.show_revision(n)
            self.canvas.show_dimensions = True
            self.canvas.interval = interval
            upright = self.canvas.spec["kind"] == "angle" and interval[1][1] == interval[2][1] == 0
            self.canvas.preset("Front" if upright else "Top")

    def facts(self):
        if self.dimensions.isChecked():
            self.reviewer.stop_overlay()
            self.cutters.clear_focus()
        self.canvas.interval = None
        self.canvas.show_dimensions = self.dimensions.isChecked()
        self.canvas.update()

    def finish_view(self):
        self.canvas.cobalt = self.finish.isChecked()
        self.canvas.redraw()

    def orbit(self, tag):
        for name, action in self.view_buttons.items():
            action.setChecked(tag == name)
        self.dimensions.setChecked(self.canvas.show_dimensions)

    def controls(self):
        has = self.index >= 0
        idle = self._pending is None and self.opening is None
        for action in (
            *self.view_buttons.values(),
            self.minus,
            self.plus,
            self.fit,
            self.dimensions,
            self.finish,
        ):
            action.setEnabled(has)
        if self.stock.plan:
            self.dimensions.setEnabled(False)
        if self.gallery is not None:
            self.gallery.setVisible(not has)
            self.gallery.setEnabled(idle)
            self.ribbon.setVisible(has)
            self.canvas.setVisible(has)
            self.browse_action.setEnabled(idle)
        self.design_action.setEnabled(idle and not self.stock.plan)
        self.manual.setEnabled(self.design_action.isEnabled())
        self.manual.setVisible(not has)
        self.canvas.welcome.enable(not has and idle and self.gallery is None and not self._closing)
        self.in_context.setVisible(
            has and self.project_key is not None and self.revisions[self.index]["step"]
        )
        self.in_context.setEnabled(idle and not self.stock.plan)
        self.history.setEnabled(has and idle)
        self.cam.setEnabled(has)
        self.review.setEnabled(has)
        self.chat.inspect.setEnabled(idle)
        self.reviewer.setEnabled(idle)
        if getattr(self.cutters, "drawing", None):
            self.cutters.drawing.setEnabled(idle)
        for preview in self.cutters.simulations:
            preview.setEnabled(idle)
        self.open_saved.setEnabled(idle)
        self.open_project_action.setEnabled(self.project_ready())
        self.save_project_action.setEnabled(self.project_ready() and has)
        self.library_action.setEnabled(self.project_ready())
        self.catalog_action.setEnabled(self.project_ready())
        self.timeline_action.setEnabled(self.project_ready() and has)
        self.recover_action.setEnabled(self.project_ready() and has)
        self.restore_action.setEnabled(self.project_ready() and has and self.index < len(self.revisions) - 1)
        self.restore_action.setToolTip(
            f"Add a copy of R{self.index + 1:02d} after the latest revision."
            if self.restore_action.isEnabled()
            else "Choose an earlier revision to duplicate it."
        )
        for item, tip in self.model_hints.items():
            item.setToolTip(tip if has else "Create or open a part first.")
        self.open_part.setEnabled(idle and not self.stock.plan and not self.project_key)
        self.keep_local.setEnabled(idle)
        self.enlarge.setEnabled(self.chat.font_step < 3)
        self.reduce.setEnabled(self.chat.font_step > 0)
        self.default_size.setEnabled(self.chat.font_step > 0)
        self.save_saved.setEnabled(idle and has)
        self.note_action.setEnabled(idle and has)
        if self.demo:
            self.demo.setEnabled(idle)
        self.props.setEnabled(has)
        self.inspect.setEnabled(idle)
        self.back.setEnabled(self.index > 0 and idle)
        self.next.setEnabled(self.index < len(self.revisions) - 1 and idle)
        self.export.setEnabled(has and idle and not self.stock.plan)
        self.export.setText(f"Export · {self.index + 1:02d}" if has else "Export")
        self.export.setAccessibleName(f"Export revision {self.index + 1:02d}" if has else "Export")
        pair = self.revision_pair()
        self.compare_action.setEnabled(bool(pair))
        self.compare_action.setText(
            f"Save comparison as HTML · R{pair[0]:02d} → R{pair[1]:02d}…"
            if pair
            else "Save comparison as HTML…"
        )
        self.compare_action.setToolTip(
            "Save both revisions in one offline page with editable parts and available STEP files."
            if pair
            else "Make an edit to compare two revisions of the same kind."
        )
        pair = self.revision_pair(mill=True)
        self.mill_action.setEnabled(bool(pair))
        self.mill_action.setText(
            f"Export pair for Create Mill · R{pair[0]:02d} → R{pair[1]:02d}…"
            if pair
            else "Export pair for Create Mill…"
        )
        self.mill_action.setToolTip(
            "Save two STEP files, editable parts and their dimension changes."
            if pair
            else "Select a revision with STEP files for both this part and the revision it came from."
        )
        self.new.setEnabled(idle)
        self.fresh.setEnabled(idle)
        self.history.setText(("Rev %02d" % (self.index + 1)) if has else "History")
        self.setWindowTitle(self.doc.text() + " · Create" if has else "Create")

    def rebuild_history(self):
        # Detach File's action before clear() can invalidate its PySide wrapper.
        self.history_menu.removeAction(self.timeline_action)
        self.history_menu.clear()
        self.history_menu.addAction(self.timeline_action)
        self.history_menu.addSeparator()
        for i in range(len(self.revisions), 0, -1):
            data = self.revisions[i - 1]
            base = self.parent_number(i)
            spec = data["spec"]
            prior = self.revisions[base - 1]["spec"] if base else None
            summary, detail = continuity.revision_text(data, prior, title(spec))
            name = f"R{i:02d}   {summary}"
            action = self.history_menu.addAction(name, lambda checked=False, n=i: self.show_revision(n))
            action.setToolTip(detail)
            action.setCheckable(True)
            action.setChecked(i - 1 == self.index)

    def rebuild_exports(self):
        # These actions also belong to File submenus and outlive this popup.
        for action in (self.compare_action, self.mill_action, self.save_project_action, self.save_saved):
            self.file_menu.removeAction(action)
        self.file_menu.clear()
        if self.index < 0:
            return
        data = self.revisions[self.index]
        self.file_menu.addAction("Editable part for Create (.qpart)…", lambda: self.export_formats("qpart"))
        if "model.step" in data["sha256"]:
            self.file_menu.addAction("STEP for SolidWorks or Fusion…", lambda: self.save_as("model.step"))
        self.file_menu.addAction("GLB for Blender…", lambda: self.export_formats("glb"))
        self.file_menu.addAction("3MF for 3D printing…", lambda: self.export_formats("3mf"))
        self.file_menu.addAction("All available formats (.zip)…", lambda: self.export_formats("all"))
        more = self.file_menu.addMenu("More formats")
        for fmt, text in delivery_formats.MESH.items():
            if fmt not in ("glb", "3mf"):
                more.addAction(text + "…", lambda checked=False, f=fmt: self.export_formats(f))
        for name, text in [
            ("part.zip", "Original model files (.zip)"),
            ("model.stl", "STL · mm"),
            ("model.scad", "OpenSCAD"),
            ("preview.png", "Preview image (.png)"),
            ("model.html", "Offline viewer · HTML"),
            ("parameters.json", "Dimensions · JSON"),
            ("report.json", "Model checks (.json)"),
        ]:
            if name in data["sha256"]:
                more.addAction(text + "…", lambda checked=False, k=name: self.save_as(k))

        self.file_menu.addSeparator()
        self.file_menu.addAction("Save supplier review (.zip)…", self.reviewer.export_zip)
        if self.compare_action.isEnabled():
            self.file_menu.addAction(self.compare_action)
        if self.mill_action.isEnabled():
            self.file_menu.addAction(self.mill_action)
        self.file_menu.addSeparator()
        self.file_menu.addAction(self.save_project_action)
        self.file_menu.addAction(self.save_saved)
        self.file_menu.addAction(icon("open"), "Preview in browser", lambda: self.open_folder("model.html"))
        self.file_menu.addAction(
            icon("folder"),
            "Show files in Finder" if sys.platform == "darwin" else "Show files in folder",
            self.open_folder,
        )

    def revision_pair(self, *, mill=False):
        n = self.index + 1
        if not self.project_ready() or not 1 <= n <= len(self.revisions):
            return None
        base = self.parent_number(n)
        if not base or not 1 <= base < n:
            return None
        a, b = self.revisions[base - 1], self.revisions[n - 1]
        if a["spec"]["kind"] == b["spec"]["kind"] and (not mill or (a["step"] and b["step"])):
            return base, n
        return None

    def export_mill(self):
        self._export_pair(mill=True)

    def export_comparison(self):
        self._export_pair(mill=False)

    def _export_pair(self, *, mill):
        pair = self.revision_pair(mill=mill)
        if pair is None:
            return
        base, n = pair
        selected = {i: self.revisions[i - 1] for i in pair}
        sources = {}

        def read(i, key):
            raw = documents.checked_file(self.output, selected[i], key)[1]
            if key == "parameters.json" and json.loads(raw) != selected[i]["spec"]:
                raise ValueError("The dimensions changed. Check the revision and try again.")
            sources[i, key] = raw
            return raw

        def recheck():
            if (
                self.revision_pair(mill=mill) != pair
                or any(self.revisions[i - 1] is not revision for i, revision in selected.items())
                or any(
                    documents.checked_file(self.output, selected[i], key)[1] != data
                    for (i, key), data in sources.items()
                )
            ):
                raise ValueError("The selected pair changed. Choose the revisions again.")

        try:
            if mill:
                data = delivery_formats.mill_pair(base, n, read)
                caption = "Export pair for Create Mill"
                name = f"create-mill-r{base:02d}-r{n:02d}.zip"
            else:
                data = delivery_formats.comparison_page(base, n, read)
                caption = "Save comparison as HTML"
                name = f"compare-r{base:02d}-r{n:02d}.html"
            if documents.new_document(
                self,
                f"{caption} · Revisions {base:02d} → {n:02d}",
                name,
                data,
                before_write=recheck,
            ):
                self.notify_status(
                    "Extract the ZIP to compare both revisions or open the STEP files in Create Mill."
                    if mill
                    else f"Open the saved HTML file to compare revisions {base:02d} and {n:02d} offline."
                )
        except ValueError as exc:
            self.warn(str(exc))
        except (OSError, transport.Unavailable):
            self.warn("Couldn’t verify both revisions. Check the original files.")

    def export_formats(self, fmt):
        index = self.index
        if not 0 <= index < len(self.revisions) or not self.export.isEnabled():
            return
        revision = self.revisions[index]
        formats = [fmt]
        if fmt == "all":
            formats = [f for f in delivery_formats.FORMATS if f != "step" or revision["step"]]
        sources = {}

        def read(key):
            if key not in sources:
                sources[key] = documents.checked_file(self.output, revision, key)[1]
            return sources[key]

        def recheck():
            if (
                self._closing
                or self.index != index
                or not self.export.isEnabled()
                or index >= len(self.revisions)
                or self.revisions[index] is not revision
                or any(self.verified_file(k)[1] != data for k, data in sources.items())
            ):
                raise ValueError("The checked export changed. Choose the current revision and try again.")

        try:
            files = delivery_formats.exports(formats, read, revision=index + 1)
            data = delivery_formats.bundle(files) if fmt == "all" else next(iter(files.values()))
            name = title(revision["spec"]).lower().replace(" ", "-") + f"-r{index + 1:02d}"
            name += "-exports.zip" if fmt == "all" else "." + fmt
            if documents.new_document(
                self, f"Export revision {index + 1:02d}", name, data, before_write=recheck
            ):
                self.notify_status(
                    "Exported " + str(len(files)) + " formats."
                    if fmt == "all"
                    else "Exported " + fmt.upper() + "."
                )
        except ValueError as exc:
            self.warn(str(exc))
        except (OSError, transport.Unavailable):
            self.warn("Couldn’t export this revision. Check the original and use a new filename.")

    def verified_file(self, key):
        return documents.checked_file(self.output, self.revisions[self.index], key)

    def notify_status(self, message):
        self.statusBar().showMessage(message, 4000)
        self.statusBar().show()
        C.QTimer.singleShot(
            4100, lambda: self.statusBar().hide() if not self.statusBar().currentMessage() else None
        )

    def check_revision(self, model):
        check_result(dict(model, reply=""), self.output)

    def revision_label(self, n):
        return title(self.revisions[n - 1]["spec"])

    def warn(self, message):
        self.focus_prompt()
        self.chat.append("Create", message, error=True)

    def open_folder(self, key=None):
        if self.stock.plan:
            self.stock.pause()
            self.notify_status("Exit the stock preview to open the original design files.")
            return
        if self.index < 0:
            return
        try:
            path, _ = self.verified_file(key if key else "part.zip")
            if not G.QDesktopServices.openUrl(C.QUrl.fromLocalFile(str(path if key else path.parent))):
                raise ValueError()
        except (OSError, ValueError, transport.Unavailable):
            self.warn("Couldn’t open the checked output. The files may have moved or changed.")

    def save_as(self, key):
        index = self.index
        if not 0 <= index < len(self.revisions):
            return
        revision = self.revisions[index]
        try:
            src, data = self.verified_file(key)
            unit = title(revision["spec"]).lower().replace(" ", "-")
            name = f"{unit}-r{index + 1:02d}" + src.suffix

            def current_export():
                if (
                    self._closing
                    or self.index != index
                    or index >= len(self.revisions)
                    or self.revisions[index] is not revision
                    or not self.export.isEnabled()
                    or self.verified_file(key) != (src, data)
                ):
                    raise ValueError("The checked export changed. Choose the current revision and try again.")

            if documents.new_document(
                self, f"Export revision {index + 1:02d}", name, data, before_write=current_export
            ):
                self.notify_status("Exported a checked copy.")
        except ValueError as exc:
            self.warn(str(exc))
        except (OSError, transport.Unavailable):
            self.warn("Couldn’t export the verified file. Check the original and the destination.")

    def edit_dimension(self, key):
        if self.opening or self._pending is not None or self.index < 0:
            return
        s = self.revisions[self.index]["spec"]
        value = viewer.number(s[key])
        field = viewer.LABELS[key]
        if key not in ("inset_x", "inset_y"):
            field = field.lower()
        if key == "diameter" and s["kind"] == "flange":
            field = "outside diameter"
        if s["kind"] == "plate" and s["slot_width"] and key in ("length", "width"):
            prefix, suffix = f"set {key}=", " units=mm"
        else:
            prefix = "Use " if key == "bolt_count" else "Set the " + field + " to "
            suffix = " holes." if key == "bolt_count" else " mm."
        self.focus_prompt()
        self.chat.prefill(prefix + value + suffix)
        cursor = self.chat.prompt.textCursor()
        cursor.setPosition(len(prefix))
        cursor.setPosition(len(prefix) + len(value), G.QTextCursor.KeepAnchor)
        self.chat.prompt.setTextCursor(cursor)

    def details(self, data):
        page = W.QWidget()
        page.setObjectName("rows")
        fields = row(page, (19, 18, 19, 20), 9, True)
        fields.addWidget(label(title(data["spec"]), "lead"))
        fields.addWidget(label("Select a value to revise it in chat.", "muted", True))
        fields.addSpacing(6)
        for key, value, source in measure_fields(data["spec"]):
            line = row()
            line.addWidget(label(key, "body", True), 1)
            tweak = button(
                value,
                lambda checked=False, n=source: self.edit_dimension(n),
                role="property",
                tip="Edit " + key.lower() + " · " + value,
            )
            line.addWidget(tweak)
            fields.addLayout(line)
        fields.addSpacing(7)
        fields.addWidget(rule())
        fields.addWidget(label("Verification", "name"))
        for k, v in [
            ("STEP", "1 solid reopened" if data["step"] else "Unavailable"),
            ("STL", "1 closed shell"),
            ("Through features", str(data["features"])),
            ("Nominal volume", f"{data['volume']:,.2f} mm³"),
        ]:
            line = row()
            line.addWidget(label(k, "muted"))
            line.addStretch()
            line.addWidget(label(v))
            fields.addLayout(line)
        fields.addWidget(
            label(
                "Nominal geometry only. Fit, loads and machine clearance need separate checks.", "muted", True
            )
        )
        fields.addStretch()
        self.inspect.setWidget(page)

    def show_revision(self, n):
        if self.opening or self._pending is not None or not 1 <= n <= len(self.revisions):
            return
        if self.stock.plan:
            self.tab(3)
        if self.index != n - 1:
            self.clear_status()
            self.chat.clear_clarification()
        self.index = n - 1
        data = self.revisions[self.index]
        s = data["spec"]
        self.doc.setText(title(s))
        self.size_text.setText(data["size"])
        self.solid.setText("✓  STEP reopened" if data["step"] else "STL only")
        self.solid.setStyleSheet("" if data["step"] else "color:#895010;")
        self.mesh.setText("✓  STL closed")
        self.volume.setText(f"{data['volume']:,.2f} mm³")
        self.canvas.model(s)
        self.details(data)
        base = self.parent_number(n)
        self.reviewer.display(n, base)
        self.change_alert(n, base)
        self.cutters.display(n)
        if not self.project_key and self.gallery and self.revisions:
            # A saved component conversation has no path to a project. Restore
            # its optional view only after matching the complete original spec.
            from studio import assembly_data

            for name in assembly_data.NAMES:
                try:
                    info = json.loads(
                        assembly_data._read(assembly_data.FOLDER, name + ".json", assembly_data.MAX_MANIFEST)
                    )
                    if info["editable"]["spec"] == self.revisions[0]["spec"]:
                        self.project_key = name
                        break
                except (OSError, ValueError, KeyError, TypeError):
                    continue
        self.controls()

    def change_alert(self, n, base):
        self.chat.picker.dismiss()
        self.chat.impact.hide()
        self.impact_overlay = False
        if not base or base == n:
            return
        old = self.revisions[base - 1]["spec"]
        new = self.revisions[n - 1]["spec"]
        if new["kind"] != old["kind"]:
            return
        if new["kind"] == "angle":
            faces = angle_review.compare(old, new)["faces"]
            changed = [
                key
                for key, face in faces.items()
                if any(entry["state"] != "unchanged" for entry in face["rows"])
            ]
            if changed:
                self.impact_overlay = True
                who = (
                    {"base": "Base", "upright": "Upright"}[changed[0]]
                    if len(changed) == 1
                    else "Base and upright"
                )
                self.chat.overlap.setText(f"{who} holes changed since Rev {base:02d}")
                self.chat.overlap.setToolTip(
                    "Each bracket face uses its own mounting datum. Inspect base XY and upright XZ separately."
                )
                self.chat.impact.show()
            return
        check = interface.compare(old, new)
        matched = len(check["shared"])
        before = matched + len(check["left_only"])
        if check["left_only"]:
            text = f"{matched} of {before} mounting centers match Rev {base:02d}"
        elif any(pair["diameter_changed"] for pair in check["shared"]):
            text = f"Mounting diameters changed since Rev {base:02d}"
        elif event := marks.slot_change(old, new):
            self.impact_overlay = True
            text = f"Center slot {event} since Rev {base:02d}"
        elif check["right_only"]:
            text = f"New mounting centers since Rev {base:02d}"
        else:
            return
        self.chat.overlap.setText(text)
        self.chat.overlap.setToolTip(
            "Compared in the same centered XY frame. Actual fit depends on tolerances and position."
        )
        self.chat.impact.show()

    def check_mounting_change(self):
        if self._pending or self.opening or self.index < 0 or not self.chat.impact.isVisible():
            return
        n = self.index + 1
        base = self.parent_number(n)
        if not base:
            return
        self.reviewer.display(n, base)
        self.tab(2)
        kind = self.revisions[n - 1]["spec"]["kind"]
        self.canvas.preset("Iso" if kind == "angle" else "Top")
        if self.reviewer.overlay and self.impact_overlay:
            self.reviewer.overlay.setChecked(True)
            self.reviewer.sync_overlay()
        elif self.reviewer.mounts:
            self.reviewer.check_mounts()

    def clear_status(self):
        status = self.findChild(W.QStatusBar)
        if status is not None:
            status.clearMessage()
            status.hide()

    def _enter_workspace(self, page):
        # A notice from chat must leave with it so its expiry cannot reframe the new view.
        self.clear_status()
        for shortcut in self.shortcuts:
            shortcut.setEnabled(False)
        self.pages.setCurrentWidget(page)

    def design(self):
        if not self.design_action or self.opening or self._pending is not None or self.stock.plan:
            return
        if self.pages.currentIndex() != 0:
            return
        if not self.can_sketch:
            notice = W.QMessageBox(self)
            notice.setWindowTitle("Set up sketching")
            notice.setTextFormat(Qt.PlainText)
            notice.setText("Sketching needs the local STEP engine.")
            notice.setInformativeText(
                "The desktop can still make parts from chat. To draw and edit profiles, install the pinned "
                "desktop requirements in a Python 3.12 environment and reopen Create with that interpreter. "
                "See the Desktop section in README.md."
            )
            notice.setDetailedText(
                "From the source folder, in a fresh Python 3.12 environment\n\n"
                "python -m pip install -r requirements-desktop.txt\npython -IB studio/launch.py"
            )
            notice.setStandardButtons(W.QMessageBox.Ok)
            notice.exec()
            return
        from studio.design_page import DesignPage

        self.chat.picker.dismiss()
        if self.design_page is None:
            self.design_page = DesignPage(self)
            self.pages.addWidget(self.design_page)
        self._enter_workspace(self.design_page)
        self.design_page.views.currentWidget().setFocus()

    def browse(self, key):
        if not self.gallery or self.opening or self._pending is not None:
            return
        if self.stock.plan:
            self.stock.pause()
        self.chat.picker.dismiss()
        if self.project_page is None:
            from studio.projects import Projects

            self.project_page = Projects(self, self.assembly_display)
            self.pages.addWidget(self.project_page)
        self._enter_workspace(self.project_page)
        self.project_page.select(key)

    def exit_projects(self):
        if not self.project_page or self.pages.currentIndex() == 0:
            return
        self.project_page.shutdown()
        self.pages.setCurrentIndex(0)
        for shortcut in self.shortcuts:
            shortcut.setEnabled(True)
        if self.gallery.isVisible():
            self.gallery.tiles[self.project_page.key].setFocus()
        else:
            self.focus_prompt()

    def edit_component(self, request):
        if not self.project_page or self.pages.currentWidget() is not self.project_page:
            return
        if self._pending or self.opening or self.project_page.live or not self.safe_to_replace():
            return
        if request != self.project_page.request:
            return
        self.exit_projects()
        self.reset_workspace()
        self.project_key = self.project_page.key
        self.submit("local", request)

    def preview_revision(self):
        if (
            self.index < 0
            or not self.project_key
            or self.opening
            or self._pending
            or self.stock.plan
            or not self.revisions[self.index]["step"]
        ):
            return
        self.browse(self.project_key)
        if self.project_page and not self.project_page.view.problem:
            self.project_page.variant.compare(self.revisions[self.index], self.index + 1)

    def new_project(self):
        if self.opening or self._pending is not None:
            return
        if self.unsaved_note:
            if not self.confirm_note_exit():
                return
        elif self.chat.messages or self.chat.prompt.toPlainText().strip():
            ans = W.QMessageBox.question(
                self,
                "New part",
                "Start a new part? This closes the current chat and revision history. Saved files stay on this Mac.",
                W.QMessageBox.Yes | W.QMessageBox.Cancel,
                W.QMessageBox.Cancel,
            )
            if ans != W.QMessageBox.Yes:
                return
        self.reset_workspace()

    def reset_workspace(self):
        self.clear_status()
        if self.stock.plan:
            self.tab(0)
        self.project_key = None
        self.turns.clear()
        self.notes.clear()
        self.unsaved_note = False
        self.revisions.clear()
        self.reviewer.clear()
        self.cutters.clear()
        self.index = -1
        self.doc.setText("New part")
        self.size_text.setText("Millimetres")
        for field in (self.solid, self.mesh, self.volume):
            field.clear()
        self.chat.clear()
        self.finish.setChecked(False)
        self.canvas.cobalt = False
        self.canvas.model(None)
        self.controls()
        self.focus_prompt()

    def private_environment(self):
        env = C.QProcessEnvironment()
        for k in ("HOME", "LANG", "TMPDIR", "SYSTEMROOT", "TMP", "TEMP"):
            if k in os.environ:
                env.insert(k, os.environ[k])
        env.insert("PATH", os.defpath)
        return env

    def import_part(self):
        def available():
            return (
                self.pages.currentIndex() == 0
                and not self.opening
                and self._pending is None
                and not self.stock.plan
                and not self.project_key
                and not self._closing
            )

        if not available():
            return
        if self.chat.prompt.toPlainText().strip():
            self.warn("Send or clear your draft before opening a part.")
            return
        token = self._token
        revision = self.revisions[self.index] if self.index >= 0 else None
        try:
            data = documents.pick_document(self, "Open part", ".qpart", 8192)
            if data is None or not available() or self.chat.prompt.toPlainText().strip():
                return
            active = self.revisions[self.index] if self.index >= 0 else None
            if token != self._token or active is not revision:
                return
            spec = language.part_file(data)
        except (ValueError, OSError):
            self.warn("Couldn’t open this part. Choose a complete .qpart file in millimetres.")
            return
        self.focus_prompt()
        self.chat.choose("local")
        size = viewer.size_text(schema.expected(spec)["bounds_mm"])
        self.submit("local", json.dumps(spec, allow_nan=False), caption=f"Open part · {title(spec)} · {size}")

    def submit(self, provider, text, *, caption=None):
        if self.opening or self._pending is not None or provider not in transport.NAMES:
            return
        if (
            self.chat.login.process is not None
            or provider != self.chat.provider
            or (provider != "local" and self.chat.locked)
        ):
            return
        if len(text) > 1300:
            self.warn("Shorten the request to 1,300 characters or fewer.")
            return
        if not all(c.isprintable() or c == "\n" for c in text):
            self.warn("Use plain text and ordinary line breaks for your request.")
            return
        revision = self.revisions[self.index] if self.index >= 0 else None
        current = revision["spec"] if revision is not None else None
        if provider == "local":
            if self.chat.clarification_matches(text, revision):
                command = self.chat.clarification_command
                if command is None:
                    return
                text = command
                self.chat.clear_clarification()
            else:
                self.chat.clear_clarification()
                try:
                    choices = clarify.preflight(text, current)
                except schema.Invalid as error:
                    self.warn(str(error))
                    return
                if choices is not None:
                    self.chat.show_clarification(text, revision, choices)
                    return
        request = dict(provider=provider, text=text, current=current)
        self._cancelled = False
        self._token += 1
        token = self._token
        worker = C.QProcess(self)
        self._pending = (worker, provider, token)
        self._request = text
        self._caption = caption or text
        self.chat.append("You", self._caption)
        self.chat.prompt.clear()
        self.chat.waiting(True)
        self.controls()
        worker.setProcessEnvironment(self.private_environment())
        worker.setWorkingDirectory(str(self.root))
        worker.finished.connect(lambda code, reason: self.receive(token, code == 0))
        worker.errorOccurred.connect(lambda error: self.failure(token, error))
        worker.start(str(self.worker_python), ["-IB", str(self.root / "studio/worker.py")])
        worker.write(json.dumps(request, ensure_ascii=False, allow_nan=False).encode("utf-8"))
        worker.closeWriteChannel()

    def failure(self, token, error):
        if error == C.QProcess.FailedToStart:
            self.receive(token, False)

    def review_proposal(self, provider, request, spec):
        """Keep free-form interpretation distinct from exact prompt verification."""
        previous = self.revisions[self.index]["spec"] if self.index >= 0 else {}
        dialog = W.QDialog(self)
        dialog.setWindowTitle("Review proposed model")
        dialog.setFixedWidth(484)
        layout = row(dialog, (20, 18, 20, 16), 8, True)
        layout.addWidget(label(title(spec) + "   ·   " + transport.NAMES[provider], "lead"))
        layout.addWidget(
            label(
                "Create checked the geometry. It couldn’t independently match your words to every dimension. Review the proposed values before adding this model.",
                "muted",
                True,
            )
        )
        message = W.QPlainTextEdit()
        message.setReadOnly(True)
        message.setPlainText(request)
        message.setAccessibleName("Your original request")
        message.setFixedHeight(69)
        message.setTabChangesFocus(True)
        layout.addWidget(message)
        same = previous.get("kind") == spec["kind"]
        fields = row(gap=6, vertical=True)
        for key, value in spec.items():
            if key not in viewer.LABELS or not (value or same and previous[key]):
                continue
            line = row()
            line.addWidget(label(viewer.LABELS[key], "muted"), 1)

            def printed(v):
                return str(int(v)) if key == "bolt_count" else viewer.number(v) + " mm"

            changed = same and previous[key] != value
            values = printed(value)
            if changed:
                values = printed(previous[key]) + "   →   " + values
            line.addWidget(label(values, "accent" if changed else "body", True))
            fields.addLayout(line)
        layout.addLayout(fields)
        layout.addWidget(label("The generated files stay in QCAM Models either way.", "muted", True))
        actions = W.QDialogButtonBox()
        reject = actions.addButton(
            "Keep current design" if previous else "Cancel", W.QDialogButtonBox.RejectRole
        )
        accept = actions.addButton("Add revision", W.QDialogButtonBox.AcceptRole)
        accept.setProperty("role", "primary")
        accept.setAutoDefault(False)
        reject.setDefault(True)
        reject.setFocus()
        actions.accepted.connect(dialog.accept)
        actions.rejected.connect(dialog.reject)
        layout.addWidget(actions)
        choice = dialog.exec()
        dialog.deleteLater()
        return choice == W.QDialog.Accepted

    def receive(self, token, ok):
        if not self._pending or token != self._pending[2]:
            return
        proc, provider, _ = self._pending
        self._pending = None
        proc.deleteLater()
        if self._closing:
            return
        self.chat.waiting(False)
        accepted = False
        try:
            if self._cancelled:
                self.chat.append(
                    "Create",
                    "Stopped. The active revision is unchanged. Any completed files remain in QCAM Models.",
                )
            else:
                if not ok:
                    raise ValueError()
                data = json.loads(bytes(proc.readAllStandardOutput()))
                if isinstance(data.get("error"), str):
                    self.chat.append("Create", data["error"], error=True)
                else:
                    check_result(data, self.output)
                    ident = len(self.revisions) + 1 if data.get("folder") else 0
                    proposal = ident and data.get("proposal")
                    if proposal and not self.review_proposal(provider, self._request, data["spec"]):
                        self.chat.append("Create", "Proposal declined. The current design is unchanged.")
                    else:
                        if proposal:
                            check_result(data, self.output)
                        turn = dict(
                            request=self._caption,
                            provider=provider,
                            base=self.index + 1,
                            revision=ident,
                            reply=data["reply"],
                            style="summary"
                            if data.get("local_summary")
                            else "advice"
                            if data.get("advisory")
                            else "reply",
                        )
                        self.turns.append(turn)
                        if ident:
                            self.clear_status()
                            self.revisions.append(data)
                            self.show_revision(ident)
                        self.present_turn(turn)
                        accepted = True
        except (AttributeError, TypeError, ValueError, KeyError, OSError, transport.Unavailable):
            self.chat.append(
                "Create", "I couldn’t verify the response. The current revision is unchanged.", error=True
            )
        if not accepted:
            self.chat.prefill(self._request)
        self._request = ""
        self._caption = ""
        self.controls()
        self.settled.emit()

    def stop(self):
        if self.chat.login.process is not None:
            self.chat.cancel_login()
            return
        if self.chat.dismiss_clarification():
            return
        if self.stock.plan:
            self.stock.escape()
            if not self.opening:
                return
        if self.opening:
            self.cancel_open()
        if self._pending and not self._cancelled:
            self._cancelled = True
            proc, _, token = self._pending
            proc.terminate()
            C.QTimer.singleShot(3800, lambda: self.force_stop(token))

    def force_stop(self, token):
        if self._pending and self._pending[2] == token:
            self._pending[0].kill()

    def closeEvent(self, event):
        if not self.confirm_note_exit():
            event.ignore()
            return
        if self.design_page and not self.design_page.confirm_replace():
            event.ignore()
            return
        self._closing = True
        self.chat.login.stop()
        if self.design_page:
            self.design_page.shutdown()
        if self.project_page:
            self.project_page.shutdown()
        self.stock.timer.stop()
        self.cutters.shutdown()
        if self.opening:
            proc = self.opening
            self.cancel_open()
            if not proc.waitForFinished(1000):
                proc.kill()
                proc.waitForFinished(500)
        if self._pending:
            proc, _, _ = self._pending
            self.stop()
            if not proc.waitForFinished(3300):
                proc.kill()
                proc.waitForFinished(900)
        self.canvas.welcome.enable(False)
        self.canvas.close_display()
        event.accept()

    def action_list(self):
        visible = [
            ("New part", self.new),
            ("Previous revision", self.back),
            ("Next revision", self.next),
            ("Export files", self.export),
            ("Show or hide inspector", self.panel),
            ("Show design chat", self.talk),
            ("Show model dimensions", self.props),
            ("Review revision", self.review),
            ("Check CAM cutter coverage", self.cam),
            ("Measure openings", self.dimensions),
            ("Preview revision in assembly", self.in_context),
            ("Toggle blue finish", self.finish),
            ("Zoom in", self.plus),
            ("Zoom out", self.minus),
            ("Fit part to view", self.fit),
        ]
        visible.extend(self.stock.commands())
        visible.append(("Inspect mounting changes", self.chat.inspect))
        if getattr(self.cutters, "drawing", None):
            visible.append(("Preview drawn bores", self.cutters.drawing))
        visible.extend((w.accessibleName(), w) for w in self.cutters.simulations)
        visible.extend((name + " view", w) for name, w in self.view_buttons.items())
        visible.append((self.chat.agent.text(), self.chat.picker.trigger))
        visible.append((self.chat.sign_in.accessibleName(), self.chat.sign_in))
        visible.extend((w.accessibleName(), w) for w in self.chat.providers.values())
        actions = (
            self.open_part,
            self.open_project_action,
            self.save_project_action,
            self.library_action,
            self.catalog_action,
            self.timeline_action,
            self.recover_action,
            self.compare_action,
            self.mill_action,
            self.restore_action,
            self.open_saved,
            self.browse_action,
            self.design_action,
            self.save_saved,
            self.note_action,
            self.demo,
            self.keep_local,
            self.enlarge,
            self.reduce,
            self.default_size,
        )
        visible.extend((entry.text(), entry) for entry in actions if entry is not None)
        return [(name, w) for name, w in visible if w.isVisible() and w.isEnabled()]

    def commands(self):
        if self.stock.plan:
            self.stock.pause()
        self.command_dialog(self.action_list)

    def command_dialog(self, available):
        if W.QApplication.activeModalWidget():
            return
        dialog = W.QDialog(self)
        dialog.setWindowTitle("Commands")
        dialog.resize(447, 375)
        field = W.QLineEdit()
        field.setAccessibleName("Find a command")
        field.setPlaceholderText("Search available commands…")
        field.setMinimumHeight(37)
        matches = W.QListWidget()
        matches.setAccessibleName("Available commands")
        stack = row(dialog, (14, 14, 14, 14), 9, True)
        stack.addWidget(field)
        stack.addWidget(matches, 1)
        controls = []

        def search(text):
            matches.clear()
            controls.clear()
            query = " ".join(text.casefold().split()).rstrip("…")
            for key, widget in available():
                keywords = key.casefold() + " " + self.command_keywords(widget)
                if all(term in keywords for term in query.split()):
                    controls.append((key, widget))
            # An exact visible label takes precedence over a historical alias.
            if query:
                controls.sort(key=lambda item: item[0].casefold().rstrip("…") != query)
            for name, _ in controls:
                matches.addItem(name)
            if controls:
                matches.setCurrentRow(0)

        field.textChanged.connect(search)
        field.returnPressed.connect(lambda: dialog.accept() if controls else None)
        matches.itemActivated.connect(dialog.accept)
        matches.itemClicked.connect(dialog.accept)
        for k, dx in [("Down", 1), ("Up", -1)]:
            move = G.QShortcut(G.QKeySequence(k), dialog)
            move.activated.connect(
                lambda d=dx: matches.setCurrentRow(min(len(controls) - 1, max(0, matches.currentRow() + d)))
            )
        search("")
        field.setFocus()
        accepted = dialog.exec()
        pos = matches.currentRow()
        dialog.deleteLater()
        if accepted and 0 <= pos < len(controls) and controls[pos] in available():
            w = controls[pos][1]
            if isinstance(w, G.QAction):
                w.trigger()
            elif w.menu():
                w.showMenu()
            else:
                w.click()

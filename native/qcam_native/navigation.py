"""Workspace navigation and keyboard command search over available native actions."""
from .qt_compat import Qt, QtCore as C, QtGui as G, QtWidgets as W, QShortcut
from .design import RAIL_BREAK
from .identity import symbol
from .setup_widgets import action, box, group, label, rule, WorkspaceDialog
from .studio import decorate, icon


def key(value):
    return G.QKeySequence(value).toString(G.QKeySequence.NativeText)


def brand(bar,finish="paper"):
    mark = label()
    mark.setFixedSize(32,32)
    word = label("Create","wordmark")
    word.setSizePolicy(W.QSizePolicy.Fixed,W.QSizePolicy.Preferred)
    bar.addWidget(mark)
    bar.addWidget(word)
    bar.addSpacing(12)
    recolor(mark,finish)
    return mark


def recolor(mark,finish):
    pix = G.QPixmap.fromImage(symbol(96,finish=finish))
    pix.setDevicePixelRatio(3)
    mark.setPixmap(pix)


def routes(host):
    """Only expose destinations the main window can currently enter."""
    yield "Design","setup","cube",host.nav["setup"]
    if host.simulation.active or host.can_resume():
        yield "CAM","cam","layers",host.cam_button
    yield "Resume mill" if host.parked_mill else "Virtual mill","mill","spindle",host.mill_button
    yield "Inventory","catalog","catalog",host.nav["catalog"]
    yield "Reviews","review","review",host.nav["review"]


def switcher(host,button,review=None):
    if review:
        review.mill.player.pause()
    menu = W.QMenu(button)
    options = {}
    for title,code,glyph,control in routes(host):
        if code=="mill" and review or not control.isVisibleTo(host):
            continue
        entry=menu.addAction(icon(glyph,"#283343"),title)
        entry.setEnabled(control.isEnabled())
        options[entry]=code
    choice = menu.exec(button.mapToGlobal(button.rect().bottomLeft()))
    menu.deleteLater()
    if choice in options:
        code = options[choice]
        if review:
            review.park(code)
        else:
            host.route(code)


def navigation(host, outer):
    top = W.QWidget()
    top.setObjectName("workBar")
    bar = box(top, True, (16, 9, 14, 9), 5)
    outer.addWidget(top)
    host.setWindowIcon(G.QIcon(G.QPixmap.fromImage(symbol(128))))
    brand(bar)
    host.crumb = action("Design   ⌄",lambda:switcher(host,host.crumb),"main","Switch workspace")
    bar.addWidget(host.crumb)
    bar.addSpacing(6)
    host.separator = label("›","separator")
    bar.addWidget(host.separator)
    bar.addSpacing(4)
    host.caption = label()
    host.caption.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Preferred)
    bar.addWidget(host.caption, 1)
    from .code_panel import attach
    attach(host,bar)
    outer.addWidget(host.sharing_band)
    host.commands = action("Commands", lambda: choose(host), "commands", "Find a command   "+key("Ctrl+K"))
    bar.addWidget(decorate(host.commands, "search", "#222a35",18))
    command_key = QShortcut(G.QKeySequence("Ctrl+K"), host)
    command_key.activated.connect(host.commands.click)
    host.shortkeys.append(command_key)
    bar.addSpacing(4)

    row = box(horizontal=True, spacing=0)
    outer.addLayout(row, 1)
    rail = host.rail = W.QWidget()
    rail.setObjectName("rail")
    stack = box(rail, margins=(5, 12, 5, 10), spacing=5)
    row.addWidget(rail)
    content = box(spacing=0)
    row.addLayout(content, 1)
    host.rail_items = []

    def item(name, glyph, route, number, description):
        button = W.QToolButton()
        button.setText(name)
        button.setAccessibleName(description)
        button.setToolTip(description+"   "+key("Ctrl+"+str(number)))
        button.setFocusPolicy(Qt.StrongFocus)
        button.setCursor(Qt.PointingHandCursor)
        button.clicked.connect(lambda _: route())
        decorate(button, glyph, "#293342", 22)
        selected = button.icon()
        selected.addPixmap(icon(glyph,"#123ee4").pixmap(66,66),G.QIcon.Normal,G.QIcon.On)
        button.setIcon(selected)
        stack.addWidget(button)
        host.rail_items.append(button)
        return button

    workspace = item("Design", "setup", host.design_workspace, 1, "Design workspace")
    host.plate_button = item("Plate", "plate", host.open_plate, 7, "Edit plate faces and bores")
    host.sketch_button = item("Sketch", "sketch", host.open_sketch, 5, "Sketch on this plate")
    host.cam_button = item("CAM", "layers", host.browse_features, 6, "Browse CAM features")
    host.mill_button = item("Mill", "spindle", host.open_mill, 4, "Virtual Mill program review")
    stack.addSpacing(5)
    stack.addWidget(rule())
    stack.addSpacing(5)
    host.nav = {"setup":workspace,
                "review":item("Reviews", "review", lambda:host.switch("review"), 2, "Reviews"),
                "catalog":item("Inventory", "catalog", lambda:host.switch("catalog"), 3, "Inventory")}
    host.nav["review"].setVisible(bool(host.reader))
    host.modes = group([*host.nav.values(),host.cam_button])
    stack.addStretch()
    host.version = label("N51")
    host.version.setAlignment(Qt.AlignCenter)
    host.version.setStyleSheet("font-size:11px;color:#626b7a;font-weight:600;letter-spacing:1px")
    stack.addWidget(host.version)

    host.new_button = action("New", host.new)
    host.open_button = action("Open…", host.choose_open, tip="Open file   "+key("Ctrl+O"))
    host.history_button = decorate(action("Undo", host.undo), "undo")
    host.redo_button = decorate(action("Redo", host.redo), "redo")
    host.inspector_button = action("Inspector", host.toggle_inspector, tip="Toggle inspector   "+key("Ctrl+Alt+I"))
    host.inspector_button.setCheckable(True)
    host.inspector_button.setChecked(True)
    host.save_as_button = action("Save As…", host.save_as)
    host.save_button = action("Save", host.save, "main")
    host.cancel_button = action("Cancel", host.cancel, "line")
    host.edit_setup = action("Edit setup", lambda:host.show_brief(False), "line")
    host.sim_button = action("Simulate", host.toggle_simulation, "main")
    decorate(host.sim_button, "play", "#ffffff")
    for widget in (host.sim_button, host.edit_setup, host.desk.tools, host.new_button, host.open_button,
                   host.inspector_button, host.save_as_button, host.save_button, host.cancel_button):
        bar.addWidget(widget)
    for button, name in ((host.new_button, "new"), (host.open_button, "open"),
                         (host.inspector_button, "inspector"), (host.save_button, "save")):
        decorate(button, name, "#ffffff" if button is host.save_button else "#273449")
    adapt(host)
    return content


def adapt(host):
    compact = host.width() < RAIL_BREAK
    width = 52 if compact else 72
    host.rail.setFixedWidth(width)
    for button in host.rail_items:
        button.setFixedSize(width-10, 42 if compact else 58)
        button.setToolButtonStyle(Qt.ToolButtonIconOnly if compact else Qt.ToolButtonTextUnderIcon)
    host.commands.setText("" if compact else key("Ctrl+K")+"   Commands")
    host.inspector_button.setText("" if compact else "Inspector")


def stock_button(sim):
    """Only the study on which this specific press began may open a comparison."""
    from . import stock_comparison
    request = None

    def press():
        nonlocal request
        # Preserve the exact pose at pointer-down. A real press can span
        # several playback frames before Qt emits clicked on release.
        request = stock_comparison.offer(sim)
        if request is not None and sim.timer.isActive():
            sim.pause()
            request = stock_comparison.offer(sim)

    def open_comparison():
        nonlocal request
        selected, request = request, None
        if selected is not None and button.isVisible() and button.isEnabled():
            stock_comparison.activate(sim, selected)

    button = action("Compare stock…", open_comparison, "line")
    button.setToolTip("Compare another STEP with this part for excess and shortfall")
    button.setAccessibleDescription(button.toolTip())
    button.pressed.connect(press)
    return decorate(button, "compare")


def opening_button(host, destination):
    """Capture the occurrence on press, including keyboard activation."""
    from . import opening_navigation
    title = "Show in CAM" if destination == "cam" else "Show in Design"
    request = None

    def press():
        nonlocal request
        request, _ = opening_navigation.offer(host, destination)

    def follow():
        nonlocal request
        selected, request = request, None
        if selected is not None and button.isVisibleTo(host) and button.isEnabled():
            opening_navigation.activate(host, selected)

    button = action(title, follow, "line")
    button.pressed.connect(press)
    button.hide()
    button.setEnabled(False)
    return button


def _opening_controls(host):
    return ("cam", host.brief.show_cam), ("design", host.simulation.show_design)


def sync_openings(host):
    """Keep the visible actions and their command targets in the same state."""
    if not hasattr(host, "brief") or not hasattr(host, "simulation"):
        return
    from . import opening_navigation
    for destination, button in _opening_controls(host):
        selected, reason = opening_navigation.offer(host, destination)
        if selected is None and not reason:
            button.hide()
            button.setEnabled(False)
            continue
        caption, tip = opening_navigation.describe(destination, selected, reason)
        button.setText(caption)
        button.setToolTip(tip)
        button.setAccessibleDescription(tip)
        button.setEnabled(selected is not None)
        button.show()


def available(host):
    """Resolve at selection time as well as presentation time. Only explicit UI actions."""
    for name, button in host.nav.items():
        yield button.accessibleName(), button, "Workspace"
    verb = "Resume" if host.parked_mill else "Open"
    from .code_panel import actions
    yield from actions(host)
    yield "Virtual Mill  ·  "+verb+" program review", host.mill_button, "Mill"
    yield "Browse features and tools", host.cam_button, "CAM"
    yield "Move face  ·  Edit plate and bore history", host.plate_button, "Design"
    yield "Sketch on this plate", host.sketch_button, "Design"
    for button in (host.new_button, host.open_button, host.save_button, host.save_as_button, host.brief.save,
                   host.sim_button, host.edit_setup, host.sources_button, host.brief_button,
                   host.add, host.review_primary, host.model, host.drawing, host.reference):
        yield button.text(), button, "Document"
    yield "Hide inspector" if host.inspector_button.isChecked() else "Show inspector", host.inspector_button, "View"
    if host.reader:
        yield "Open file  ·  STEP or DXF", host.home_open, "Document"
        setup = "Hide CAM setup" if host.home.setup.isChecked() else "CAM setup  ·  Connect Fusion library"
        yield setup, host.home.setup, "Tooling"
        yield "Connect Fusion library", host.home.library, "Tooling"
        yield "Startup library settings",host.home.startup,"Tooling"
        yield "Open review folder", host.home_folder, "Document"
    if host.mode == "review":
        for button in (host.desk.open_button, host.desk.folder_button, host.desk.empty_open,
                       host.desk.empty_folder, host.desk.context_button, host.desk.transfer):
            yield button.text(), button, "Review"
    if host.mode == "catalog":
        catalog = host.catalog
        for button in (catalog.add, catalog.open_button, catalog.empty_button,
                       catalog.import_button, catalog.export_button, catalog.clear_filters,
                       catalog.edit, catalog.duplicate):
            yield button.text(), button, "Inventory"
    if (host.mode == "setup" and host.brief_active and not host.simulation.active
            and not host.job and not host.publication and not host.tools.pair.active):
        from . import plane_panel
        yield "Measure distance  ·  DI", host.tools.measure, "Design"
        planes = plane_panel.command(host)
        if planes is not None:
            plane_name = "Measure planes  ·  Spacing and angle  ·  Opening offsets"
            if planes is host.brief.measure_planes:
                # A selected planar face can change the visible action to
                # Measure from F2. Keep the same action discoverable both ways.
                request = plane_panel.offer(host, planes)
                if request is not None and request.face is not None:
                    plane_name = f"{planes.text()}  ·  {plane_name}"
            yield plane_name, planes, "Design"
        yield "Hole table  ·  Bore coordinates for holes  ·  Slot coordinates", host.tools.holes, "Design"
        slot_row = host.brief.rows.get("through_slots")
        if slot_row is not None and host.brief.page == "summary":
            yield "Through slots  ·  Widths and lengths", slot_row, "Design"
        yield "Show in CAM  ·  Selected hole", host.brief.show_cam, "Opening"
    sim = host.simulation
    if sim.active:
        slot = sim.study and sim.study.choices and sim.study.choices[sim.current()].slot
        detail = "Slot coordinates" if slot else "Selected hole"
        yield "Show in Design  ·  " + detail, sim.show_design, "Opening"
        from . import stock_comparison
        if stock_comparison.offer(sim) is not None:
            yield "Compare stock…  ·  STEP excess and shortfall", sim.stock_compare, "CAM"
        if sim.offer is not None:
            yield sim.review_offer.accessibleName(), sim.review_offer, "CAM"
            yield sim.dismiss_offer.accessibleName(), sim.dismiss_offer, "CAM"
        yield "Geometry  ·  Counterbores, countersinks and floors", sim.geometry_button, "CAM"
        yield "Setup review  ·  Layers, section and pairs", sim.motion.inspect_button, "Mill"
        for button in sim.view.cameras.values():
            yield button.text()+"  ·  "+button.accessibleName(), button, "Camera"
        for button in sim.stock_view.cameras.values():
            yield button.text()+"  ·  "+button.accessibleName(), button, "Camera"
        for button in sim.buttons:
            yield button.text(), button, "Simulation"
        for button in (sim.edit_hole, sim.why, sim.issue, sim.delta, sim.play, sim.result):
            title = button.accessibleName() if button is sim.issue else button.text()
            yield title, button, "Simulation"
        yield "Change Fusion library", sim.lib, "Tooling"
        yield "Startup library settings",sim.startup,"Tooling"


def enabled(host):
    return [(name, b, area) for name, b, area in available(host)
            if name and b.isVisibleTo(host) and b.isEnabled()]


def _command_entries(host):
    from . import opening_navigation, plane_panel
    planes = plane_panel.command(host)
    directions = {button: destination for destination, button in _opening_controls(host)}
    entries, requests, measurements = [], {}, {}
    for entry in enabled(host):
        button = entry[1]
        if button in directions:
            request, _ = opening_navigation.offer(host, directions[button])
            if request is None:
                continue
            requests[button] = request
        elif button is planes:
            request = plane_panel.offer(host, button)
            if request is None:
                continue
            measurements[button] = request
        entries.append(entry)
    return entries, requests, measurements


class CommandDialog(WorkspaceDialog):
    def __init__(self, host, entries=None):
        super().__init__(host)
        self.setWindowTitle("Find a command")
        self.resize(510, 430)
        self.selected = None
        self.entries, self.openings, self.measurements = (
            _command_entries(host) if entries is None else (entries, {}, {}))
        self.stock_request = None
        self.pending_offer = host.simulation.offer if entries is None else None
        if entries is None and any(b is host.simulation.stock_compare for _, b, _ in self.entries):
            from . import stock_comparison
            self.stock_request = stock_comparison.offer(host.simulation)
        self.measure = host.tools.measure if entries is None else None
        layout = box(self, margins=(18, 16, 18, 14), spacing=10)
        self.query = W.QLineEdit()
        self.query.setPlaceholderText("Find a command")
        self.query.setAccessibleName("Find an available command")
        self.query.setClearButtonEnabled(True)
        self.query.setMaxLength(100)
        self.query.addAction(icon("search"), W.QLineEdit.LeadingPosition)
        self.query.setStyleSheet("QLineEdit{font-size:16px;min-height:39px}")
        layout.addWidget(self.query)
        self.results = W.QListWidget()
        self.results.setAccessibleName("Available commands")
        self.results.setStyleSheet("QListWidget::item{height:36px;padding:0 8px}")
        layout.addWidget(self.results, 1)
        self.hint = label("", "muted")
        layout.addWidget(self.hint)
        self.query.textChanged.connect(self.refresh)
        self.query.returnPressed.connect(self.run)
        self.results.itemActivated.connect(self.run)
        self.results.itemClicked.connect(self.run)
        self.query.installEventFilter(self)
        self.refresh("")
        self.query.setFocus()

    def refresh(self, text):
        self.results.clear()
        words = text.casefold().split()
        measure = self.measure
        exact_distance = (words in (["di"], ["dist"])
                          and any(button is measure for _, button, _ in self.entries))
        for i, (title, button, category) in enumerate(self.entries):
            if exact_distance:
                if button is not measure:
                    continue
            elif not all(term in (category+" "+title).casefold() for term in words):
                continue
            item = W.QListWidgetItem(button.icon(), title+"     ·     "+category)
            item.setData(Qt.UserRole, i)
            self.results.addItem(item)
        if self.results.count():
            self.results.setCurrentRow(0)
            self.hint.setText("↑ ↓   Navigate         Return   Select         Esc   Close")
        else:
            self.hint.setText("No matching action in this view.")

    def eventFilter(self, obj, event):
        if obj is self.query and event.type() == C.QEvent.KeyPress and event.key() in (Qt.Key_Up,Qt.Key_Down):
            if self.results.count():
                step = 1 if event.key() == Qt.Key_Down else -1
                self.results.setCurrentRow((self.results.currentRow()+step) % self.results.count())
            return True
        return super().eventFilter(obj, event)

    def run(self, *_):
        row = self.results.currentItem()
        if row is not None:
            self.selected = self.entries[row.data(Qt.UserRole)]
            self.accept()


def choose(host):
    if W.QApplication.activeModalWidget():
        return
    sim = host.simulation
    if sim.timer.isActive() or sim.motion.timer.isActive():
        sim.pause()
    dialog = CommandDialog(host)
    try:
        if not dialog.exec() or dialog.selected is None:
            return
        button = dialog.selected[1]
        if button in (sim.review_offer, sim.dismiss_offer) and sim.offer is not dialog.pending_offer:
            host.message("The terminal proposal changed. Open Commands again.")
            return
        if dialog.selected not in enabled(host):
            if button in dialog.openings:
                host.message("Opening changed. Select it again.")
            elif button in dialog.measurements:
                host.message("The selection changed. Open Measure planes again.")
            return
        if button is sim.stock_compare:
            if dialog.stock_request is not None:
                from . import stock_comparison
                stock_comparison.activate(sim, dialog.stock_request)
        elif button in dialog.measurements:
            from . import plane_panel
            plane_panel.activate(host, dialog.measurements[button], invoking=host.commands)
        elif button in dialog.openings:
            from . import opening_navigation
            opening_navigation.activate(host, dialog.openings[button])
        else:
            button.click()
    finally:
        dialog.deleteLater()

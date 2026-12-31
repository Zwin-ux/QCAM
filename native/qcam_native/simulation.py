"""An automatic, read-only simulation page inside the existing workspace."""
from bisect import bisect_right
from html import escape
from pathlib import Path

from qcam_core.cutter_library import load_cutters
from qcam_core.simulation import frame, simulate
from qcam_core.review_counts import cam as cam_counts
from qcam_core.study_report import status_of, volume_text
from qcam_core.plate_stock import analyze_stock
from . import navigation
from .cam_profile_evidence import counterbore_summary
from .region_panel import checked_report, summary as geometry_summary
from .cut_view import CutView
from .cutter_panel import gap_description
from .library_delta import compare_libraries
from .study_link import SlotOffer, StudyLink
from .variant import VariantDialog
from .machine_view import MachineView
from .fixture_panel import FixturePanel, metric
from .motion_panel import MotionPanel
from .stock_view import StockView
from .recess_view import RecessView
from .cut_section import CutSection
from .stock_balance import StockBalance
from .qt_compat import Qt, QtCore as C, QtGui as G, QtWidgets as W, QShortcut
from .setup_widgets import ContextLabel, box, label, rule, action
from . import picker
from .studio import decorate, icon
from .library_memory import LibraryMemory

STEPS = 1000


def title(c):
    h = c.hole
    if h.reason:
        return h.kind
    if h.kind == "Pocket":
        return f"{h.length:g} × {h.width:g} mm pocket"
    if h.kind == "Blind hole":
        return f"Ø{h.diameter:g} mm blind hole"
    if h.kind == "Blind slot":
        return f"{h.length:g} × {h.width:g} mm blind slot"
    if c.slot:
        return f"{h.diameter:g} × {h.diameter+h.span:.3f} mm slot"
    return f"Ø{h.diameter:g} mm hole"


class Simulation(W.QWidget):
    """The result is a projection of the two inputs, never a saved review edit."""
    def __init__(self, window):
        super().__init__()
        self.host = window
        self.library = self.study = self.source = self.stock = None
        self._counterbore_context = None
        self.region_summary = ""
        self.missing = ()
        self.library_path = None
        self.library_issue = ""
        self.startup_issue = ""
        self.memory = LibraryMemory(window.shelf.root.parent/"Settings") if window.shelf and window.reader else None
        self.timer = C.QTimer(self)
        self.timer.setInterval(32)
        self.timer.timeout.connect(self._tick)
        self.clock = C.QElapsedTimer()
        self.last = None
        outer = box(self, True, spacing=0)
        canvas = W.QWidget()
        canvas.setObjectName("canvas")
        left = box(canvas, spacing=0)
        outer.addWidget(canvas, 1)
        controls = W.QWidget()
        controls.setObjectName("viewBar")
        mode_row = box(controls, True, margins=(12, 7, 14, 7), spacing=9)
        modes = box(horizontal=True, spacing=2)
        mode_row.addLayout(modes)
        self.view_bar = controls
        self.scenes = W.QStackedWidget()
        self.modes = W.QButtonGroup(self)
        self.stock_view = StockView()
        self.stock_view.add_cameras()
        self.view = CutView()
        self.view.add_cameras(self.pause)
        self.machine = MachineView()
        self.recess = RecessView()
        self.fixture = FixturePanel(self)
        self.motion = MotionPanel(self)
        self.pending_fixture = None
        self.buttons = []
        for scene, name, tip in (
                (self.stock_view, "Stock", "Show cumulative removal from a virtual rectangular blank"),
                (self.view, "Openings", "Inspect individual openings on the original STEP"),
                (self.machine, "VF-2SS", "Compare the model with documented table and travel dimensions"),
                (self.recess, "Cutaway", "Inspect the first or current measured floor")):
            scene.picked.connect(self.jump)
            mode = self.scenes.addWidget(scene)
            button = action(name, lambda n=mode: self.show_scene(n), tip=tip)
            button.setCheckable(True)
            self.modes.addButton(button, mode)
            self.buttons.append(button)
            modes.insertWidget(1 if mode == 3 else -1, button)
        button = action("Fixture",lambda:self.show_scene(4),tip="Compare an imported fixture at one pose")
        button.setCheckable(True)
        self.modes.addButton(button,self.scenes.addWidget(self.fixture.view))
        self.buttons.append(button)
        modes.addWidget(button)
        button = action("Motion",lambda:self.show_scene(5),tip="Check a moving holder and spindle")
        button.setCheckable(True)
        self.modes.addButton(button,self.scenes.addWidget(self.motion.scene))
        self.buttons.append(button)
        modes.addWidget(button)
        button.hide()
        for b, glyph in zip(self.buttons, ("setup","bore","machine","cut","fixture","motion")):
            decorate(b, glyph)
        self._modes = modes
        self.volume = ContextLabel("", "muted", Qt.ElideMiddle)
        self.volume.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        mode_row.addWidget(self.volume)
        mode_row.setStretch(mode_row.indexOf(self.volume), 1)
        left.addWidget(controls)
        left.addWidget(self.scenes, 1)
        self.dock = W.QWidget()
        self.dock.setObjectName("playback")
        left.addWidget(self.dock)
        dock = box(self.dock, margins=(17,10,17,12), spacing=6)
        head = box(horizontal=True)
        self.stage = ContextLabel("", "heading", Qt.ElideRight)
        self.number = label("", "badge")
        head.addWidget(self.stage,1)
        head.addWidget(self.number)
        self.show_design = navigation.opening_button(window, "design")
        head.addWidget(self.show_design)
        self.offer = None
        self._pressed_offer = None
        self.review_offer = action("", lambda: self._activate_offer(True), "line")
        self.dismiss_offer = action("×", lambda: self._activate_offer(False), tip="Dismiss terminal proposal")
        self.review_offer.pressed.connect(self._capture_offer)
        self.dismiss_offer.pressed.connect(self._capture_offer)
        self.clear_offer()
        head.addWidget(self.review_offer)
        head.addWidget(self.dismiss_offer)
        self.edit_hole = action("Enlarge hole…", self.enlarge_hole, "line")
        decorate(self.edit_hole, "sketch")
        head.addWidget(self.edit_hole)
        self.link = StudyLink(self)
        head.addWidget(decorate(self.link.button, "link"))
        self._transport_icons = [(button, button.icon()) for button in (self.edit_hole, self.link.button)]
        dock.addLayout(head)
        line = box(horizontal=True, spacing=7)
        self.prev = action("‹", lambda:self.jump(self.current()-1), tip="Previous opening")
        self.play = action("Play",self.toggle,"main","Play simulation")
        self.play.setFixedWidth(94)
        decorate(self.play, "play", "#ffffff")
        self.next = action("›", lambda:self.jump(self.current()+1), tip="Next opening")
        for b in (self.prev,self.next):
            b.setFixedWidth(34)
            b.setObjectName("openingStep")
        self.slider = W.QSlider(Qt.Horizontal)
        self.slider.setAccessibleName("Opening playback")
        self.slider.setSingleStep(50)
        self.slider.setPageStep(STEPS)
        self.slider.sliderPressed.connect(self.pause)
        self.slider.actionTriggered.connect(self.pause)
        self.slider.valueChanged.connect(self.render_frame)
        self.slider.setFixedHeight(25)
        line.addWidget(self.prev)
        line.addWidget(self.play)
        line.addWidget(self.next)
        line.addWidget(self.slider,1)
        self.speed = W.QComboBox()
        self.speed.setAccessibleName("Playback rate")
        self.speed.addItems(["½×", "1×", "2×", "4×"])
        self.speed.setCurrentIndex(1)
        self.speed.setMinimumWidth(65)
        self.speed.currentIndexChanged.connect(self._restart_clock)
        line.addWidget(self.speed)
        self.result = action("Result", self.show_result, "line", "Show final stock")
        self.result.setFixedWidth(75)
        line.addWidget(self.result)
        dock.addLayout(line)
        self.space = QShortcut(G.QKeySequence("Space"),self)
        self.space.setContext(Qt.WidgetWithChildrenShortcut)
        self.space.activated.connect(self.toggle)

        self.panel = W.QWidget()
        outer.addWidget(self.panel)
        self.panel.setFixedWidth(338)
        edge = box(self.panel, True, spacing=0)
        edge.addWidget(rule(True))
        scroll = W.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        side = W.QWidget()
        edge.addWidget(scroll)
        self.panels = W.QStackedWidget()
        self.panels.addWidget(side)
        self.panels.addWidget(self.fixture)
        self.panels.addWidget(self.motion)
        scroll.setWidget(self.panels)
        self.analysis_scroll = scroll
        col = box(side, margins=(18,14,18,12), spacing=5)
        analyses = box(horizontal=True)
        analyses.addWidget(label("Modeled coverage","big"),1)
        self.explore = decorate(action("Browse",window.browse_features,"line","Browse every feature   Ctrl+6"), "search")
        analyses.addWidget(self.explore)
        col.addLayout(analyses)
        self.summary = label("", "result", True)
        col.addWidget(self.summary)
        self.machine_scope = label("Machine reference unverified", "muted", True)
        self.machine_scope.setStyleSheet("color:#915314")
        col.addWidget(self.machine_scope)
        self.lib = action("Choose Fusion library…",self.choose)
        self.lib.setSizePolicy(W.QSizePolicy.Ignored,W.QSizePolicy.Fixed)
        library_row=box(horizontal=True,spacing=3)
        library_row.addWidget(decorate(self.lib, "library"),1)
        self.startup=decorate(action("",self.manage_startup,"line","Startup library settings"),"inspector")
        self.startup.setFixedWidth(35)
        self.startup.setVisible(self.memory is not None)
        library_row.addWidget(self.startup)
        col.addLayout(library_row)
        self.counterbores = label("", "muted", True)
        self.counterbores.setAccessibleName("Counterbores")
        self.counterbores.setToolTip("Verified whole openings assessed as nominal disk envelopes. "
                                      "Browse either wall for the two stage results.")
        self.counterbores.hide()
        col.addWidget(self.counterbores)
        self.geometry_button = decorate(action("Inspect geometry",window.browse_geometry,"line",
            "Inspect counterbores, countersinks, floors and excluded faces"),"cut")
        self.geometry_button.hide()
        col.addWidget(self.geometry_button)
        self.progress = W.QProgressBar()
        self.progress.setAccessibleName("Fully covered features")
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(5)
        self.progress.setStyleSheet("QProgressBar{border:none;background:#e3eaf4;border-radius:2px}"
                                   "QProgressBar::chunk{background:#008980;border-radius:2px}")
        col.addWidget(self.progress)
        col.addSpacing(4)
        self.issue = action("Review next", self.next_issue, "line")
        self.issue.setStyleSheet("color:#84470c;border-color:#ead8be;background:#fffbf5")
        col.addWidget(self.issue)
        self.groups = W.QListWidget()
        self.groups.setAccessibleName("Detected opening groups")
        self.groups.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.groups.setStyleSheet("""
            QListWidget {background:#f6f9fd;border:1px solid #dde5f1;border-radius:5px}
            QListWidget::item {height:32px;padding-left:6px;border-radius:3px}
            QListWidget::item:selected {background:#e1ecff;color:#174599;font-weight:600}
            QListWidget:focus {border-color:#215cd6}
        """)
        self.groups.currentRowChanged.connect(self._select_group)
        col.addWidget(self.groups)
        col.addWidget(rule())
        self.profile = label("","heading",True)
        self.detail = label("","muted",True)
        self.tool_heading=label("TOOL SECTION", "eyebrow")
        col.addWidget(self.tool_heading)
        col.addWidget(self.profile)
        col.addWidget(self.detail)
        self.section = CutSection()
        self.section.setFixedHeight(94)
        col.addWidget(self.section)
        self.amount = label("","muted",True)
        col.addWidget(self.amount)
        self.balance=StockBalance()
        self.balance.hide()
        col.addWidget(self.balance)
        self.why = action("Inspect cutters and holders…",self.compare,"line")
        col.addWidget(decorate(self.why, "bore"))
        col.addStretch()
        col.addWidget(rule())
        self.delta = action("Compare libraries…", lambda:compare_libraries(self), "line",
                            "Compare one to eight Fusion exports with the active library")
        col.addWidget(decorate(self.delta, "compare"))
        self.stock_compare = navigation.stock_button(self)
        col.addWidget(self.stock_compare)

        self.note = label("","muted",True)
        col.addWidget(self.note)
        self.view_bar.installEventFilter(self)
        window.pages.addWidget(self)

    def eventFilter(self, obj, event):
        if obj is self.view_bar and event.type() in (C.QEvent.Resize, C.QEvent.Show):
            # Inspector toggles change only the inner canvas. Reserve the
            # checked label and icon together, even before a button is picked.
            wide = obj.width() >= 820
            size = 16 if wide else 0
            for button in self.buttons:
                button.setIconSize(C.QSize(size, size))
                option = W.QStyleOptionButton()
                button.initStyleOption(option)
                content = button.style().subElementRect(W.QStyle.SE_PushButtonContents, option, button)
                frame = option.rect.width() - content.width()
                font = G.QFont(button.font())
                font.setWeight(G.QFont.DemiBold)
                caption = G.QFontMetrics(font).horizontalAdvance(button.text())
                button.setMinimumWidth(frame + caption + (size + 8 if wide else 2))
            # Keep the action names and give the current sweep the space used
            # by their decorative icons at full width.
            for button, glyph in self._transport_icons:
                if button.icon().isNull() == wide:
                    button.setIcon(glyph if wide else G.QIcon())
        return super().eventFilter(obj, event)

    @property
    def active(self):
        return self.host.pages.currentWidget() is self

    def choose(self):
        self.pause()
        name,_ = W.QFileDialog.getOpenFileName(self.host,"Choose a Fusion tool library",
            str(picker.directory(self.library_path)), "Fusion library (*.tools *.json *.TOOLS *.JSON)")
        if name:
            return self.connect_file(Path(name))
        return False

    def connect_file(self,path,*,expected_sha256=None):
        w = self.host
        self.pause()
        if w.job or w.publication or w.desk.busy:
            return False
        try:
            if w.shelf and w.shelf.contains(path):
                raise ValueError("Choose a library outside the drafts folder.")
            library = load_cutters(path,expected_sha256=expected_sha256)
        except (OSError,ValueError) as exc:
            self.library_issue = str(exc)
            w.message(self.library_issue + ("  Previous library retained." if self.library else ""))
            return False
        return self._connect(path,library)

    def restore_startup(self):
        if not self.memory or self.library or self.host.job or self.host.publication:
            return False
        try:
            selected=self.memory.resolve()
            if not selected:
                return False
            pin,library=selected
            if self.host.shelf.contains(pin.path):
                raise ValueError("Choose a library outside the drafts folder.")
            return self._connect(pin.path,library)
        except ValueError as exc:
            self.library_issue=str(exc)
            self.startup_issue=self.library_issue
            self.host.home.reveal_setup()
            self.host.home.startup.setText("Check startup library…")
            self.host.message(self.library_issue)
            return False

    def manage_startup(self):
        if not self.memory or self.host.job or self.host.publication or self.host.desk.busy:
            return
        from .library_settings import LibrarySettings
        self.pause()
        dialog=LibrarySettings(self)
        try:
            dialog.exec()
        finally:
            dialog.deleteLater()

    def _connect(self,path,library):
        w=self.host
        rebuild=(w.doc and w.mode=="setup" and (w.brief_active or self.source is w.doc.primary)
                 and not w.doc.components and not w.doc.fixture)
        prepared=retained=position=pose=opening_pose=scene=None
        if rebuild:
            # Verify eligibility on the loaded body before retiring a usable
            # study. A library change is never a request to move a fixture.
            try:
                prepared=simulate(w.doc.primary,library)
                if self.study and self.source is w.doc.primary:
                    index=self.current()
                    scene=self.scenes.currentIndex()
                    opening_pose=self.view.camera_pose()
                    if self.stock_view.study:
                        pose=self.stock_view.camera_pose()
                    # A completed stock run starts over on the new library.
                    # A fixture still refers to one specific opening, even at End.
                    if index>=0 and (self.fixture.body or self.slider.value()<self.slider.maximum()):
                        hole=self.study.choices[index].hole
                        hits=[i for i,c in enumerate(prepared.choices) if c.hole==hole]
                        if len(hits)!=1:
                            raise ValueError("Cannot identify the same opening in the new study.")
                        position=hits[0]*STEPS+(self.slider.value()-index*STEPS)
                    if self.fixture.body:
                        motion=self.motion
                        retained=(self.fixture.body,self.fixture.offset,motion.spindle,
                                  motion.axis.currentIndex(),tuple(f.value() for f in motion.offsets))
            except ValueError as exc:
                self.library_issue=str(exc)
                w.message(self.library_issue+("  Previous library retained." if self.library else ""))
                return False
        if not w.tools.pair.confirm_transition():
            return False
        self.library_issue = ""
        self.startup_issue = ""
        self.library, self.library_path = library, path
        self.invalidate()
        w.message()
        if hasattr(w.home, "library"):
            name = w.home.library.fontMetrics().elidedText(library.name,Qt.ElideMiddle,218)
            w.home.library.setText("Library   ·   " + name.replace("&","&&"))
            w.home.library.setToolTip(escape(library.name))
            w.home.library.setAccessibleName("Change Fusion library "+library.name)
            w.home.setup.setText("CAM setup  ·  Connected")
            w.home.setup.setAccessibleName("CAM setup with Fusion library "+library.name)
            w.home.setup.setToolTip("Automatic CAM with "+escape(library.name))
        if rebuild:
            # A library can be opened while editing a project name. Replace
            # the frozen study without navigating away from uncommitted fields.
            started = self.start(prepared=prepared) if w.brief_active else self._bind_study(prepared)
            if started:
                if position is not None:
                    self.slider.setValue(position)
                if pose is not None and self.stock_view.study:
                    self.stock_view.restore_camera(pose)
                if opening_pose is not None:
                    self.view.restore_camera(opening_pose)
                if retained:
                    fixture,offset,spindle,axis,offsets=retained
                    self.fixture.bind(fixture,offset)
                    self.motion.place(spindle,axis,offsets)
                if scene is not None and (scene in (0,1,2,3) or retained):
                    self.show_scene(scene)
                # The inspector now describes a different library. The previous
                # Compare button's scroll position can clip Browse and the tally.
                if self.panels.currentIndex() == 0:
                    bar = self.analysis_scroll.verticalScrollBar()
                    bar.setValue(bar.minimum())
            if not w.brief_active:
                w._state()
            return started
        w._state()
        return True

    def invalidate(self):
        self.balance.hide()
        self.link.stop()
        self.clear_offer()
        self.pause()
        if self.active:
            self.host.pages.setCurrentWidget(self.host.editor)
        self.study = self.source = self.view.study = self.last = self.stock = None
        self.region_summary = ""
        self._clear_counterbores()
        self.stock_compare.setEnabled(False)
        self.geometry_button.hide()
        self.missing = ()
        self.fixture.clear()
        self.machine.clear()
        self.recess.clear()
        self.stock_view.clear()
        self.volume.clear()
        self.volume.setToolTip("")
        self.view.hits = []
        self.view.clear(self.view.generation)
        self.view.index = 0
        self.view.fraction = 0.
        self.section.clear()

    def _bind_study(self,study):
        """Install a fresh study after invalidation. Navigation stays with the caller."""
        w = self.host
        if not self.view.set_part(w.doc.primary.mesh,self.view.generation+1):
            w._state()
            w.message("The model cannot be displayed for simulation.")
            return False
        self.source = w.doc.primary
        self.study = self.view.study = study
        self.stock_compare.setEnabled(w.reader is not None and not self.source.assembly_v2)
        self.stock = analyze_stock(self.source, study)
        self.buttons[0].setVisible(self.stock.available)
        if self.stock.available:
            self.stock_view.bind(study, self.stock, self.source)
        self.machine.bind(study, self.stock, self.source)
        self.buttons[2].setVisible(not self.machine.issue)
        closed = self.recess.bind(study, self.stock, self.source)
        self.buttons[3].setVisible(closed)
        self.scenes.setCurrentWidget(self.view)
        self._populate()
        self.show_scene(0 if self.stock.available else 3 if closed else 1)
        return True

    def start(self,*,prepared=None):
        w = self.host
        if (not w.doc or w.job or w.publication or w.doc.components or w.doc.fixture or
                w.mode!="setup" or not w.brief_active):
            return False
        if not self.library:
            return self.choose()
        if not w.tools.pair.confirm_transition():
            return False
        self.pause()
        if self.source is not w.doc.primary:
            self.invalidate()
            try:
                study = prepared if prepared is not None else simulate(w.doc.primary,self.library)
            except ValueError as exc:
                w._state()
                w.message(str(exc))
                return False
            if not self._bind_study(study):
                return False
        w.pages.setCurrentWidget(self)
        w.inspector_button.setChecked(True)
        w.message()
        w._state()
        pending, self.pending_fixture = self.pending_fixture, None
        if pending and pending[0] == w.ticket:
            self.fixture.load(pending[1],spindle=pending[2] if len(pending)>2 else None)
        if self.study.choices:
            self.slider.setFocus(Qt.OtherFocusReason)
        else:
            self.view.setFocus(Qt.OtherFocusReason)
        return True

    def show_result(self):
        self.pause()
        if self.stock and self.stock.available:
            if self.slider.value() == self.slider.maximum() and self.stock_view.isVisible():
                self.slider.setValue(0)
            else:
                self.slider.setValue(self.slider.maximum())
                self.show_scene(0)

    def fixture_status(self):
        if self.scenes.currentIndex() != 4:
            return
        f = self.fixture
        result = f.results.get(f.selected)
        prefix = "Pocket" if f.selected else "Part"
        self.volume.setText(prefix+"   ·   "+(metric(result) if result else "Checking…"))
        self.volume.setStyleSheet("color:#a14526" if result and result.kind=="overlap" else "")
        self.volume.setToolTip("Final modeled pocket volume" if f.selected else "Imported part")

    def show_scene(self, mode):
        if not self.study or self.buttons[mode].isHidden():
            return
        if mode == 4 and self.fixture.body is None:
            self.buttons[self.scenes.currentIndex()].setChecked(True)
            self.fixture.choose()
            return
        if mode == 3 and self.current() not in self.recess.indices:
            if not self.recess.indices:
                return
            self.jump(self.recess.indices[0])
        if mode!=5 and self.motion.active:
            self.motion.invalidate()
        self.buttons[mode].setChecked(True)
        self.scenes.setCurrentIndex(mode)
        self.volume.setVisible((self.stock.available and mode == 0) or mode==4)
        self.volume.setStyleSheet("")
        self.panels.setCurrentIndex({4:1,5:2}.get(mode,0))
        self.dock.setVisible(bool(self.study.choices) and mode not in (4,5))
        self.space.setEnabled(mode!=4)
        if mode==5:
            self.pause()
            self.motion.refresh()
            return
        if mode==4:
            self.pause()
            if self.fixture.index != self.current() or not self.fixture.queries:
                self.fixture.refresh()
            self.fixture_status()
            return
        if self.stock.available:
            self.volume.setToolTip(f"Total modeled removal  {self.stock.covered:,.1f} mm³\n"
                                   f"Excess at the end  {self.stock.unresolved:,.1f} mm³")
        self.render_frame()
        navigation.sync_openings(self.host)

    def next_issue(self):
        if self.missing:
            next_index = bisect_right(self.missing, self.current()) % len(self.missing)
            self.jump(self.missing[next_index])

    def leave(self):
        self.pause()
        w = self.host
        w.pages.setCurrentWidget(w.editor)
        w._state()
        w.viewport.setFocus()

    def _populate(self):
        s = self.study
        self._show_balance(False)
        profiles = None
        try:
            report, profiles = checked_report(self.source)
            self.region_summary = geometry_summary(report)
        except ValueError:
            self.region_summary = ""
        self._show_counterbores(profiles)
        self.geometry_button.setVisible(bool(self.region_summary))
        self.geometry_button.setText("Geometry    ·    "+self.region_summary)
        self.geometry_button.setAccessibleName("Inspect geometry   "+self.region_summary)
        counts = cam_counts(s)
        total, count, partial = counts["features"], counts["full"], counts["partial"]
        self.summary.setText((f"{count} of {total} covered   ·   {partial} partial" if partial
                              else f"{count} of {total} features covered") if total else
                             "No supported openings detected")
        if total==1 and partial:
            self.summary.setText("Partial pocket coverage")
        self.summary.setAccessibleName("Modeled coverage. " + self.summary.text() + ". "
                                       + self.machine_scope.text())
        self.summary.setStyleSheet("color:#915314" if count<total or not total else "color:#11614e")
        self.missing = tuple(i for i, c in enumerate(s.choices) if status_of(c) != "full")
        self.issue.setVisible(bool(self.missing) and total>1)
        issues = "   ·   ".join(f"{counts[name]} {name}" for name in
                                ("partial", "unresolved", "unsupported") if counts[name])
        self.issue.setText(f"Needs review   ·   {len(self.missing)}      Next  →")
        self.issue.setAccessibleName(f"Needs review   ·   {issues}   ·   Next opening")
        self.issue.setToolTip("Jump to the next opening that needs review.\n" + issues)
        self.lib.setText(self.lib.fontMetrics().elidedText(s.library.name,Qt.ElideMiddle,206).replace("&","&&")+"   ▾")
        self.lib.setAccessibleName("Change Fusion library "+s.library.name)
        self.lib.setToolTip("Change session library · "+escape(s.library.name))
        if self.stock.available:
            self.note.setText(f"Blank  {self.stock.initial:,.1f} mm³   ·   STEP  {self.stock.target:,.1f} mm³")
            self.note.setToolTip("Virtual rectangular blank and measured STEP volume")
            self.volume.setToolTip(f"Total modeled removal  {self.stock.covered:,.2f} mm³\n"
                                   f"Excess at the end  {self.stock.unresolved:,.2f} mm³")
        else:
            self.note.setText("Local volumes only" if self.recess.indices else
                              "Individual openings only. " + self.stock.reason)
            self.note.setToolTip(self.stock.reason)
        self.result.setVisible(self.stock.available)
        self.why.setVisible(bool(total))
        self.progress.setVisible(bool(total))
        self.progress.setRange(0, max(1,total))
        self.progress.setValue(count)
        self.dock.setVisible(bool(total))
        self.groups.setVisible(bool(total))
        self.explore.setEnabled(bool(total or self.region_summary))
        self.play.setEnabled(bool(count or partial))
        self.play.setVisible(bool(count or partial))
        sets = {}
        for i,c in enumerate(s.choices):
            key = (c.hole.kind, title(c), round(c.hole.depth, 6),
                   round(getattr(c.hole, "radius", 0), 6), c.tool and c.tool.guid, status_of(c), c.reason)
            sets.setdefault(key, []).append(i)
        self.rows = list(sets.values())
        self.row_at = {}
        with C.QSignalBlocker(self.groups):
            self.groups.clear()
            for row, indexes in enumerate(self.rows):
                for i in indexes:
                    self.row_at[i] = row
                c = s.choices[indexes[0]]
                target = f"Ø{c.tool.diameter:g}" if c.tool else status_of(c).capitalize()
                suffix = "s" if len(indexes) != 1 else ""
                summary = f"{len(indexes)}   {title(c)}{suffix}   →   {target}"
                item = W.QListWidgetItem(self.groups.fontMetrics().elidedText(summary,Qt.ElideMiddle,276))
                item.setToolTip(summary + (f" · {c.hole.depth:g} mm deep" if c.blind else ""))
                if not c.tool:
                    item.setForeground(G.QColor("#905315"))
                self.groups.addItem(item)
        self.groups.setFixedHeight(30*min(len(self.rows),5)+4)
        self.last = None
        with C.QSignalBlocker(self.slider):
            self.slider.setRange(0,total*STEPS)
            self.slider.setValue(0)
        self.render_frame()

    def _show_counterbores(self, profiles):
        self._clear_counterbores()
        if profiles and self.library is self.study.library:
            summary = counterbore_summary(profiles, self.study)
            if summary:
                self._counterbore_context = (self.source, self.source.index, self.source.regions, self.study)
                self.counterbores.setText("Counterbores   ·   " + summary)
                self.counterbores.setAccessibleDescription(summary)
                self.counterbores.show()

    def _clear_counterbores(self):
        self._counterbore_context = None
        self.counterbores.clear()
        self.counterbores.setAccessibleDescription("")
        self.counterbores.hide()

    def _check_counterbores(self):
        if self._counterbore_context is None:
            return
        source, index, receipt, study = self._counterbore_context
        if (self.source is not source or getattr(self.host.doc, "primary", None) is not source
                or source.index is not index or source.regions != receipt or self.study is not study
                or self.library is not study.library):
            self._clear_counterbores()

    def _select_group(self,row):
        if 0 <= row < len(self.rows):
            self.jump(self.rows[row][0])

    def current(self):
        return min(self.slider.value()//STEPS, len(self.study.choices)-1)

    def jump(self,index):
        self.pause()
        if self.study and 0 <= index < len(self.study.choices):
            self.slider.setValue(index*STEPS)

    def _restart_clock(self):
        self.clock.start()
        self.start_value = self.slider.value()

    def pause(self):
        self.motion.pause()
        self.timer.stop()
        self.play.setText("Play")
        self.play.setIcon(icon("play", "#ffffff"))
        self.play.setAccessibleName("Play simulation")
        navigation.sync_openings(self.host)

    def toggle(self):
        if self.motion.active:
            return self.motion.toggle()
        if self.scenes.currentIndex()==4 or not self.study or not self.active or not self.play.isEnabled() or self.host.job:
            return
        if self.timer.isActive():
            self.pause()
            return
        if self.slider.value()==self.slider.maximum():
            self.slider.setValue(0)
        self.play.setText("Pause")
        self.play.setIcon(icon("pause", "#ffffff"))
        self.play.setAccessibleName("Pause simulation")
        self._restart_clock()
        self.timer.start()
        navigation.sync_openings(self.host)

    def _tick(self):
        if not self.active or self.host.job or not self.study:
            self.pause()
            return
        speed = (.5,1,2,4)[self.speed.currentIndex()]
        self.slider.setValue(self.start_value + int(self.clock.elapsed() * speed / 1.2))
        if self.slider.value()==self.slider.maximum():
            self.pause()

    def _capture_offer(self):
        # Press and release need to refer to the same request even if a
        # terminal disconnects or a new Link is opened in between.
        self._pressed_offer = self.offer

    def _activate_offer(self, review):
        expected, self._pressed_offer = self._pressed_offer, None
        if expected is None or expected is not self.offer:
            return
        if review:
            self.review_proposal()
        else:
            self.dismiss_proposal()

    def offer_slot(self, index, length_mm):
        if self.offer is not None:
            raise ValueError("Dismiss the pending terminal proposal first.")
        offer = SlotOffer.capture(self, index, length_mm)
        self.offer = offer
        length = f"{offer.length_mm:.6f}".rstrip("0").rstrip(".")
        description = f"Review slot proposal · Through slot {index+1} · Overall length {length} mm"
        self.review_offer.setText(f"Review slot {index+1}")
        self.review_offer.setAccessibleName(description)
        self.review_offer.setToolTip(description)
        self.review_offer.show()
        self.dismiss_offer.show()
        self.edit_hole.hide()
        navigation.sync_openings(self.host)

    @property
    def slot_proposed(self):
        return isinstance(self.offer, SlotOffer)

    def dismiss_proposal(self):
        self.clear_offer()
        if self.link.button.isVisible() and self.link.button.isEnabled():
            self.link.button.setFocus(Qt.OtherFocusReason)

    def offer_hole(self, index, diameter):
        if (self.offer is not None or not self.active or not self.study or not self.stock.available
                or type(index) is not int or not 0 <= index < len(self.study.choices)):
            raise ValueError("Choose a verified plate and dismiss any pending change.")
        h = self.study.choices[index].hole
        if (h.kind != "Through hole" or type(diameter) not in (int, float)
                or not h.diameter + 1e-5 < diameter <= 100000 or round(diameter, 6) != diameter):
            raise ValueError("Use a larger round through hole diameter in mm.")
        self.offer = (index, diameter)
        self.review_offer.setText(f"Review #{index+1} · Ø{diameter:g}")
        self.review_offer.setAccessibleName(f"Review hole {index+1} proposal, {diameter:g} mm")
        self.review_offer.setToolTip(self.review_offer.accessibleName())
        self.review_offer.show()
        self.dismiss_offer.show()
        self.edit_hole.hide()
        navigation.sync_openings(self.host)

    def clear_offer(self):
        self.offer = self._pressed_offer = None
        self.review_offer.hide()
        self.dismiss_offer.hide()
        if self.study and self.stock and self.study.choices:
            final = self.scenes.currentWidget() is self.stock_view and self.slider.value() == self.slider.maximum()
            self.edit_hole.setVisible(self.stock.available and not final and
                                      self.study.choices[self.current()].hole.kind == "Through hole")
            navigation.sync_openings(self.host)

    def review_proposal(self):
        offer = self.offer
        if isinstance(offer, SlotOffer):
            if W.QApplication.activeModalWidget() or W.QApplication.activePopupWidget():
                return
            if not offer.current(self):
                if self.offer is offer:
                    self.link.stop()
                    self.clear_offer()
                self.host.message("The linked study changed. Review a new proposal for this plate.")
                return
            # The editor receives just the geometric reference and dimension.
            # Opening the editor revokes Link before showing the preview.
            self.host.open_plate(slot_offer=(offer.target, offer.length_mm))
            if (self.active and self.link.button.isVisible() and self.link.button.isEnabled()
                    and W.QApplication.activeModalWidget() is None):
                self.link.button.setFocus(Qt.OtherFocusReason)
        elif offer:
            self.enlarge_hole(*offer)

    def open_revision(self, path):
        from qcam_core import bore_revision, setup_project
        try:
            if (self.host.mode != "setup" or not self.active or not self.study or not self.stock.available
                    or self.offer or W.QApplication.activeModalWidget()):
                raise ValueError
            text = setup_project.read_bounded(path, 8192).decode("ascii")
            index, diameter = bore_revision.target(text, self.study)
        except (ValueError, TypeError, ArithmeticError, OSError, RecursionError):
            self.host.message("Open the matching plate and library in Simulation. Dismiss other proposals first.")
            return False
        self.pause()
        self.link.stop()
        dialog = VariantDialog(self, index)
        dialog._start(diameter, text)
        dialog.exec()
        dialog.deleteLater()
        return True

    def enlarge_hole(self, index=None, diameter=None):
        if not self.active or not self.study or not self.stock.available:
            return
        if index is None:
            index = self.current()
        if index < 0 or self.study.choices[index].hole.kind != "Through hole":
            return
        self.pause()
        self.link.stop()
        self.clear_offer()
        self.jump(index)
        dialog = VariantDialog(self, index, diameter)
        dialog.exec()
        dialog.deleteLater()

    def hideEvent(self,event):
        self.link.stop()
        self.pause()
        super().hideEvent(event)

    def _show_balance(self,final):
        self.balance.setVisible(final)
        for widget in (self.tool_heading,self.profile,self.detail,self.amount):
            widget.setVisible(not final)
        if final:
            self.balance.bind(self.stock)
            self.section.clear()
            self.section.hide()
            self.edit_hole.hide()
            self.profile.clear()
            self.detail.clear()
            self.amount.clear()

    def render_frame(self):
        self._check_counterbores()
        if not self.study or self.scenes.currentIndex() in (4,5):
            return
        i = self.current()
        if i < 0:
            self.profile.setText("No simulation")
            self.detail.setText("Open a solid with recognized cylindrical openings or straight slots.")
            self.section.clear()
            self.section.hide()
            self.amount.clear()
            return
        c = self.study.choices[i]
        slot_offset = c.slot_offset_mm
        t = (self.slider.value()-i*STEPS)/STEPS
        self.view.index, self.view.fraction = i, t
        at_end = False
        scene = self.scenes.currentWidget()
        # Unsupported or through events must not retain a previous blind floor.
        if scene is self.recess and not c.blind:
            self.buttons[1].setChecked(True)
            self.scenes.setCurrentWidget(self.view)
            scene = self.view
        if scene is not self.view:
            scene.set_frame(i, t)
        if self.stock.available:
            at_end = scene is self.stock_view and self.slider.value() == self.slider.maximum()
            self.result.setText("Start" if at_end else "Result")
            tip = "Show initial stock" if at_end else "Show final stock"
            self.result.setToolTip(tip)
            self.result.setAccessibleName(tip)
            if scene is self.stock_view:
                removed = self.stock.at(i, t)
                if at_end:
                    self.volume.setText(f"{self.stock.unresolved:,.1f} mm³ excess at end")
                else:
                    self.volume.setText(f"{removed:,.1f} mm³ removed")
        self.view.update()
        if (i, at_end) != self.last:
            self.last = (i, at_end)
            self.view.set_overlay(self.view.generation,c.hole.faces if c.hole.reason else (),(),None)
            self.view.sync_camera()
            with C.QSignalBlocker(self.groups):
                self.groups.setCurrentRow(self.row_at[i])
            self.prev.setEnabled(i > 0)
            self.next.setEnabled(i+1 < len(self.study.choices))
            self.number.setText(f"{i+1} of {len(self.study.choices)}")
            self._show_balance(at_end)
            navigation.sync_openings(self.host)
            self.edit_hole.setVisible(not self.offer and self.stock.available and
                                      c.hole.kind == "Through hole" and not at_end)
            if at_end:
                self.stage.setText("Final stock")
                self.stage.setToolTip("Nominal stock at the last opening. Amber areas remain uncut.")
                self.why.setText("Inspect last opening’s cutters…")
                self.why.setAccessibleName(self.why.text())
                return
            self.why.setText("Inspect cutters and holders…")
            self.why.setAccessibleName(self.why.text())
            self.section.closed_floor = c.blind
            self.section.setVisible(bool(c.disk))
            if not c.disk:
                self.section.clear()
            mode = "Linear sweep" if c.slot else "Circular sweep" if c.sweep else "Centered disk"
            if c.pocket:
                mode = "Partial layers" if c.partial else "Layers"
            caption = title(c)+" · "+(mode if c.disk else status_of(c).capitalize())
            tip = caption+"\nVirtual removal in feature order. Playback time is illustrative."
            if slot_offset is not None:
                caption = f"Offset sweep · {c.hole.diameter:g} mm slot · Ø{c.size:g} mm"
                tip = (
                    f"<p>{caption}<br>{title(c)} · Row {c.tool.row} · {escape(self.study.library.name)}</p>"
                    f"<p>The modeled capsule reaches a maximum cutter center offset of {slot_offset:g} mm. "
                    "Playback uses normalized progress. Widening shows the envelope without a unique cutter position. "
                    "Physical suitability is unassessed.</p>"
                )
            self.stage.setText(caption)
            self.stage.setToolTip(tip)
            self.detail.setToolTip("")
            if c.partial:
                self.profile.setText(f"Ø{c.disk.diameter:g} mm   ·   Partial")
                self.detail.setText(f"Row {c.disk.row}   ·   {c.disk.flute:g} mm flute\n"+c.reason)
            elif c.tool:
                self.profile.setText(f"Ø{c.tool.diameter:g} mm flat end mill")
                row = f"Row {c.tool.row}   ·   {c.tool.flute:g} mm flute"
                self.detail.setText(self.detail.fontMetrics().elidedText(c.tool.label,Qt.ElideRight,267)+"\n"+row + (f"   ·   {c.ties} tied" if c.ties > 1 else
                                            f"   ·   {c.candidates} eligible"))
                if slot_offset is not None:
                    holder = "Holder available" if c.tool.segments and not c.tool.holder_issue else "No usable holder"
                    self.detail.setToolTip(f"<p>{escape(c.tool.label)}<br>{row}<br>Full nominal coverage · {holder}</p>")
            else:
                self.profile.setText(status_of(c).capitalize())
                self.detail.setText(gap_description(self.study, i) or c.reason or c.hole.reason)
                if c.hole.kind == "Through slot":
                    self.detail.setToolTip(c.reason)
                group = self.rows[self.row_at[i]]
                if c.hole.reason:
                    self.amount.setText("Unassessed geometry")
                elif self.stock.available:
                    excess = sum(self.study.choices[j].volume for j in group)
                    self.amount.setText(f"{excess:,.1f} mm³ left in this group")
                elif c.blind:
                    self.amount.setText(f"Floor at {c.hole.depth:g} mm   ·   {volume_text(c.volume)} mm³ unresolved")
                else:
                    self.amount.setText("No coverage for this group.")
        if at_end:
            return
        if c.disk:
            h = c.hole
            state = frame(c, t)
            if c.pocket:
                self.section.set_pocket_result(c, t)
            elif slot_offset is not None:
                self.section.set_offset_slot(c, state, t)
            elif c.slot:
                self.section.set_slot(h.diameter, h.span, h.depth, t)
            elif c.sweep:
                self.section.set_sweep(h.diameter, h.depth, c.size, t)
            else:
                self.section.set_cut(h.diameter, h.depth, c.size, t)
            if c.pocket:
                self.amount.setText(f"Layer {state.depth:.2f} of {h.depth:g} mm\n"
                                    f"{volume_text(c.residual)} mm³ left at end")
                return
            if slot_offset is not None:
                self.amount.setText(f"Axial section · {volume_text(state.removed)} of {volume_text(c.volume)} mm³ swept")
                return
            caption = f"Floor at {h.depth:g} mm" if c.blind else "Axial section"
            self.amount.setText(f"{caption}   ·   {state.removed:.1f} of {c.volume:.1f} mm³ swept")

    def compare(self):
        self.pause()
        s = self.study
        if not s or not s.choices:
            return
        from .cutter_panel import CutterDialog
        dlg = CutterDialog(s, self.current(), self)
        dlg.exec()
        dlg.deleteLater()

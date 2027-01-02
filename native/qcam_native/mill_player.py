"""Linked, reversible navigation through assessed events and separate reference records."""
from bisect import bisect_right
from math import ceil, floor
from time import monotonic_ns
from qcam_core import mill_relief_bounds
from qcam_core.mill_compare import change_points
from qcam_core.mill_feed import MARK_LIMIT, frame as feed_frame
from qcam_core.mill_local_stock import Preview
from qcam_core.mill_study import MODES
from qcam_core.mill_material import Cursor, event_change
from .qt_compat import Qt, QtCore as C, QtGui as G, QtWidgets as W, Signal
from .mill_view import LOOK, PathView
from .mill_visit import caption as visit_caption
from .mill_feed import FeedLegend
from .mill_feed_clock import FeedPace
from .mill_rapids import RapidReview
from .mill_surface import Surface, range_interval
from .mill_pauses import Stops
from .mill_landmark_bar import Landmarks
from .mill_controls import (ContextLabel, DisplayModes, Inspector, Lines, Probe, Track,
                            TITLES, format_number, stock_dimension, elastic, toggle)
from .setup_widgets import box, action, label, rule
from .studio import decorate
from .camera_controls import camera_strip, sync_projection
from .design import MATERIAL, MILL_LABEL_BREAK

_PLANES = {"G17": "XY", "G18": "ZX", "G19": "YZ"}
_MODES = {"G90": "Absolute", "G91": "Incremental"}
_RAPID_TIP = ("Compare a straight interpolation against the temporary stock sample centers. "
              "Actual rapid path unknown. Stock is unchanged.")
_RANGE_REASON = ("Depth is measured below the blank top. Width is the difference between "
                 "the two depth limits. A narrow range can be shallow or deep.")


def _volume(value, decimals=2, *, mark="≈ ", positive=False):
    """Keep a strict distinction between a true zero and a small estimate."""
    if value < .0001 and (positive or value > 0):
        return "< 0.0001"
    if decimals == 4 or 0 < value < .1:
        return mark + f"{value:,.4f}".rstrip("0").rstrip(".")
    return mark + f"{value:,.{decimals}f}"


def combo(name, pairs):
    control = W.QComboBox()
    control.setAccessibleName(name)
    for text, data in pairs:
        control.addItem(text, data)
    return control


class Player(W.QWidget):
    edit = Signal(int)
    evidence = Signal()
    selected = Signal()
    refine_requested = Signal()
    retry_requested = Signal()
    passes_requested = Signal()
    stock_requested = Signal()
    stock_cancelled = Signal()
    rapid_requested = Signal()
    rapid_changed = Signal()
    metrics_requested = Signal()
    metrics_changed = Signal()
    range_requested = Signal()
    range_cancelled = Signal()
    range_context_changed = Signal()

    def __init__(self):
        super().__init__()
        self.study = self.session = None
        self.timer = C.QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.events = self.indices = ()
        self.index = self.line = -1
        self.cursor = {}
        self._visits = {}
        self.ref_mode = False
        self.problem = None
        self.run = None
        self.surface = self.paired_surface = self.local_surface = None
        self.local_preview = None
        self.paired_display = "path"
        self.local_display = "stock"
        self.previewing_stock = False
        self.previous_grid = None
        self.coverage_camera = None
        self.path_camera = None
        self.range_camera = None
        self.range_busy = ""
        self._range_seek_failed = False
        self.refining = False
        self.feed_unavailable = False
        self.rapid_token = self._rapid_scope_token = self._rapid_binding = None
        self.metrics_token = None
        self.rapids = RapidReview(self)
        self._ui()

    def _ui(self):
        self.setObjectName("eventReview")
        self.setStyleSheet(MATERIAL.style("""
            QWidget#eventReview QFrame#displayModes{background:#f9faf9;border:1px solid #c6d4d4;border-radius:8px}
            QFrame#displayModes QPushButton{padding:0 10px;font-weight:550;color:#16353b;border-radius:5px}
            QFrame#displayModes QPushButton:checked{background:$checked;color:#063e37;border-color:#9aeadb}
            QFrame#displayModes QPushButton:hover{background:#d0f6ed}
            QFrame#displayModes QPushButton:focus{border:1px solid $focus}
            QWidget#eventReview QPushButton#main{background:$primary;color:white}
            QWidget#eventReview QPushButton#main:hover{background:#00584b}
            QWidget#eventReview QPushButton#main:disabled{background:#ccd9d9;color:#41535a}
            QWidget#eventReview QPushButton#line:checked{background:#e1f7f3;color:#064b43;border-color:#92d8c7}
            QWidget#eventReview QPushButton#line:checked:focus,
            QWidget#eventReview QWidget#strip QPushButton#line:checked:focus{border-color:$focus}
            QWidget#eventReview QWidget#strip QPushButton#line:checked:disabled{color:#52676a}
            QWidget#eventReview QWidget#strip{background:#f1f3f4}
            QWidget#eventReview QWidget#strip QPushButton:checked{background:#d1efe9;color:#075b4f;border-color:#93d4c5}
        """))
        self._pane_choices = {}
        self._compact = None
        self._material = False
        col = box(self, spacing=0)
        top = box(horizontal=True, margins=(10, 6, 10, 6))
        self.mode = combo("View a revision or published record", [])
        self.mode.currentIndexChanged.connect(self._switch)
        top.addWidget(self.mode)
        self.display = DisplayModes()
        self.display.currentIndexChanged.connect(lambda _: self._display())
        self.context = ContextLabel("", "muted", Qt.ElideRight)
        self._selection_notice = False
        self._review_context = ""
        top.addWidget(self.context, 1)
        self.compare_passes=action("Compare passes",self.passes_requested.emit,"main",
                                   "Compare baseline, right and left published passes")
        self.compare_passes.hide()
        top.addWidget(self.compare_passes)
        top.addWidget(self.display)
        top.addSpacing(6)
        self.unit = combo("Coordinate display units", [("mm","mm"), ("in","in")])
        self.unit.currentIndexChanged.connect(self._refresh)
        self.left_button = toggle("Source", self._panes, tip="Toggle the source or record list")
        self.side_button = toggle("", self._panes, tip="Toggle event inspector")
        decorate(self.left_button, "mill")
        decorate(self.side_button, "inspector")
        self.evidence_button = action("Details", self.evidence.emit, "line", "Inspect assumptions and revisions")
        self.path_metrics = action("Path metrics…", self.metrics_requested.emit, "line",
                                   "Distances and feed equivalents for the current interpreted path")
        self.path_metrics.setAccessibleName("Path metrics")
        self.path_metrics.setEnabled(False)
        self.path_metrics.hide()
        self.local_stock = action("Set stock…", self.stock_requested.emit, "line",
                                  "Set temporary stock and flat cutter")
        self.local_stock.hide()
        for button in (self.unit, self.left_button, self.evidence_button, self.path_metrics,
                       self.local_stock, self.side_button):
            top.addWidget(button)
        col.addLayout(top)
        col.addWidget(rule())
        self.material_strip = W.QWidget()
        basis_row = box(self.material_strip, True, (12, 3, 12, 3), 8)
        self.material_basis = elastic(label("", "muted", True))
        self.material_basis.hide()
        self.range_message = elastic(label("", "muted", True))
        self.depth_range = toggle("Depth range", self.range_requested.emit, False,
                                  "Show the interval width of modeled feed depth in XY")
        self.depth_range.setAccessibleName("Depth range")
        self.cancel_range = action("Cancel range", self.range_cancelled.emit, "line")
        for widget in (self.range_message, self.depth_range, self.cancel_range, self.material_strip):
            widget.hide()
        basis_row.addWidget(self.material_basis, 1)
        basis_row.addWidget(self.range_message, 2)
        basis_row.addStretch()
        basis_row.addWidget(self.depth_range)
        basis_row.addWidget(self.cancel_range)
        col.addWidget(self.material_strip)
        self.stock_status = W.QWidget()
        row = box(self.stock_status, True, (13, 4, 13, 4), 8)
        self.stock_message = label("", "muted", True)
        self.cancel_preview = action("Cancel preview", self.stock_cancelled.emit, "line")
        self.cancel_preview.hide()
        self.dismiss_stock = action("Dismiss", self._dismiss_stock, "line", "Dismiss stock message")
        self.dismiss_stock.hide()
        row.addWidget(self.stock_message, 1)
        row.addWidget(self.cancel_preview)
        row.addWidget(self.dismiss_stock)
        self.stock_status.hide()
        col.addWidget(self.stock_status)
        self.warning=W.QWidget()
        row=box(self.warning,True,(13,4,13,4),8)
        self.reason=elastic(label("","warning",True))
        row.addWidget(self.reason,1)
        self.retry=action("Recheck files",self.retry_requested.emit,"line",
                          "Verify the original and its companion again")
        row.addWidget(self.retry)
        self.warning.hide()
        col.addWidget(self.warning)
        self.landmarks=Landmarks(self)
        col.addWidget(self.landmarks)
        body = box(horizontal=True, spacing=0)
        self.left_side = W.QWidget()
        left = box(self.left_side, spacing=0)
        caption = box(horizontal=True, margins=(12, 9, 9, 9))
        self.list_title = label("PROGRAM", "eyebrow")
        self.list_count = label("", "muted")
        caption.addWidget(self.list_title)
        caption.addStretch()
        caption.addWidget(self.list_count)
        left.addLayout(caption)
        self.lines = Lines()
        self.stops = Stops(self)
        caption.addWidget(self.stops.mark)
        self.lines.chosen.connect(self._line)
        left.addWidget(self.lines, 1)
        foot = box(horizontal=True, margins=(10, 6, 10, 7))
        self.go_line = W.QSpinBox()
        self.go_line.setKeyboardTracking(False)
        self.go_line.valueChanged.connect(lambda number: self._line(number-1))
        foot.addWidget(self.go_line, 1)
        self.edit_button = action("Edit line", self._back, "line")
        foot.addWidget(self.edit_button)
        left.addLayout(foot)
        self.info = Inspector()
        # On a compact window either view can use the same column. The toolbar
        # toggles still let the reviewer open both views or devote all space to the plot.
        self.panels = W.QWidget()
        column = box(self.panels, spacing=0)
        self.pane_tabs = W.QWidget()
        self.pane_tabs.setObjectName("strip")
        tabs = box(self.pane_tabs, True, (8, 5, 8, 5), 4)
        self.event_tab = toggle("Event", lambda: self._single_pane(False), tip="Switch to event panel")
        self.source_tab = toggle("Source", lambda: self._single_pane(True), False, "Switch to source panel")
        tabs.addWidget(self.event_tab, 1)
        tabs.addWidget(self.source_tab, 1)
        column.addWidget(self.pane_tabs)
        pair = box(horizontal=True, spacing=0)
        self.side_rule = rule(True)
        self.left_rule = rule(True)
        for widget in (self.info, self.side_rule, self.left_side, self.left_rule):
            pair.addWidget(widget)
        column.addLayout(pair, 1)
        body.addWidget(self.panels)
        center = box(spacing=0)
        toolbar = W.QWidget()
        toolbar.setObjectName("strip")
        # Let a direct resize use the narrower rapid label in _widths()
        # before the previous wide row imposes a minimum on the dialog.
        toolbar.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Preferred)
        row = box(toolbar, True, (7, 4, 6, 4), 2)
        self.view = PathView()
        self.cameras = camera_strip(row, self.view.view, fit_tip="Fit visible path   Home")
        row.addStretch()
        self.focus_motion=action("Focus motion",self._focus_motion,"line",
                                 "Frame the selected visible path motion   F")
        self.focus_motion.setEnabled(False)
        row.addWidget(self.focus_motion)
        self.layer_button = action("Layers", self._layers, "line")
        row.addWidget(self.layer_button)
        self.cut_steps=W.QWidget()
        cuts=box(self.cut_steps,True,spacing=4)
        self.changes={}
        self.this_feed = toggle("This feed", self._toggle_feed, False,
                                "Show the selected path and sample centers lowered by this feed. "
                                "Switches to XY. Click to pin without leaving this event. "
                                "Press F to focus this feed or Home to fit the stock.")
        self.this_feed.setAccessibleName("Show this feed in XY")
        self.this_feed.setEnabled(False)
        self.this_feed.hide()
        for sign,caption in ((-1,"‹"),(1,"›")):
            if sign>0:
                cuts.addWidget(self.this_feed)
            b=action(caption,lambda s=sign:self._jump_cut(s),"line")
            b.setFixedWidth(32)
            cuts.addWidget(b)
            self.changes[sign]=b
        self.compare_rapid = action("Compare rapid…", self.rapid_requested.emit, "line", _RAPID_TIP)
        self.compare_rapid.setAccessibleName("Compare rapid with temporary stock")
        self.compare_rapid.setEnabled(False)
        self.compare_rapid.hide()
        cuts.addWidget(self.compare_rapid)
        self.cut_steps.hide()
        row.addWidget(self.cut_steps)
        self.finer = action("Refine",self.refine_requested.emit,"line",
                            "Halve the XY grid spacing and recompute the material range")
        self.finer.hide()
        row.addWidget(self.finer)
        self.overlay = toggle("Compare", self._overlay, False, "Overlay original coordinates")
        row.addWidget(self.overlay)
        center.addWidget(toolbar)
        self.feed_legend = FeedLegend()
        self.feed_legend.hide()
        center.addWidget(self.feed_legend)
        self.view.jump_cut.connect(self._jump_cut)
        self.view.feed_pick.connect(self.pause)
        self.view.feed_hint.connect(self.feed_legend.set_hint)
        self.view.focus_requested.connect(self._focus_motion)
        self.view.layers_changed.connect(self._sync_focus)
        # Returning focus is part of the gesture. Programmatic restores
        # and background study updates must not steal it from the user.
        self.display.activated.connect(self.view.setFocus)
        self.view.cube.chosen.connect(lambda _:self.view.setFocus())
        for ctrl in (self.left_button,self.side_button,*self.cameras.values()):
            ctrl.clicked.connect(lambda _:self.view.setFocus())
        self.view.picked.connect(self.seek)
        self.view.step.connect(self.step)
        self.view.play.connect(self.play)
        self.view.changed.connect(self._orientation)
        self.probe=Probe(self)
        self.info.col.insertWidget(0,self.probe)
        center.addWidget(self.view, 1)
        body.addLayout(center, 1)
        col.addLayout(body, 1)
        col.addWidget(rule())
        transport = box(margins=(12, 7, 12, 9), spacing=3)
        head = box(horizontal=True, spacing=8)
        self.position = label("", "heading")
        self.temporary = label("Temporary · Entered stock", "muted")
        self.temporary.setStyleSheet(MATERIAL.style("color: $result; font-weight: 600;"))
        self.temporary.hide()
        self.scope = ContextLabel("", "muted", Qt.ElideRight)
        self.issue = action("", self.blocker, "line", "Inspect first unsupported line")
        self.last_valid = action("Last frame",lambda:self.seek(len(self.events)-1),"line",
                                 "Go to the final assessed event before the blocker")
        self._change_points, self.change_token, self._change_press = (), object(), None
        self.delta = action("First difference", lambda: self._jump_change(0), "line")
        self.other_difference = action("Changed move", lambda: self._jump_change(1), "line")
        self.delta.pressed.connect(lambda: self._press_change(0))
        self.other_difference.pressed.connect(lambda: self._press_change(1))
        for w in (self.position, self.temporary, self.rapids.button, self.scope, self.delta, self.other_difference,
                  self.last_valid, self.issue,
                  self.stops.previous, self.stops.options, self.stops.next):
            head.addWidget(w, int(w is self.scope))
        transport.addLayout(head)
        self.visit = ContextLabel("", "muted", Qt.ElideRight)
        self.visit.setAccessibleName("Source visit")
        self.visit.hide()
        transport.addWidget(self.visit)
        row = box(horizontal=True, spacing=5)
        self.start = action("", lambda:self.seek(0), "line", "Rewind to the first event")
        self.prev = action("", lambda:self.step(-1), "line", "Previous event")
        self.next = action("", lambda:self.step(1), "line", "Next event")
        for b,name in ((self.start,"rewind"),(self.prev,"previous"),(self.next,"next")):
            decorate(b,name,"#213a41",17)
            b.setFixedWidth(37)
        self.play_button = action("Play", self.play, "main")
        self.play_button.setMinimumWidth(86)
        decorate(self.play_button, "play", "white")
        self.track = Track()
        self.track.valueChanged.connect(self.seek)
        self.track.sliderPressed.connect(self.pause)
        self.track.play.connect(self.play)
        self.track.step.connect(self.step)
        self.pace = combo("Playback rate in events per second",
                          [(f"{n} / s", n) for n in (1, 4, 10, 20, 40)])
        self.pace.setCurrentIndex(1)
        self.pace.setToolTip("Events per second. No machine timing.")
        self.pace.currentIndexChanged.connect(self._rate)
        self._feed_pacing = FeedPace(self, combo)
        for w in (self.play_button, self.prev, self.next, self.start, self.feed_pace,
                  self.pace, self.feed_rate, self.track):
            row.addWidget(w, int(w is self.track))
        transport.addLayout(row)
        transport.addWidget(self.feed_clock_status)
        col.addLayout(transport)
        self._widths()

    def _widths(self):
        compact = self.width() < MILL_LABEL_BREAK
        column = max(210, min(314, int(self.width()*.224)))
        self.left_side.setFixedWidth(column)
        self.info.setFixedWidth(column if compact else max(210, min(272, int(self.width()*.218))))
        if compact != self._compact:
            self._compact = compact
            self._restore_panes()
        for b in self.display.buttons.values():
            b.setIconSize(C.QSize(0,0) if self.width()<1110 else C.QSize(17,17))
        caption = "Rapid…" if self.width() < MILL_LABEL_BREAK else "Compare rapid…"
        if self.compare_rapid.text() != caption:
            self.compare_rapid.setText(caption)
            if self.cut_steps.isVisible():
                # Commit the new group width with the caption. Otherwise the
                # nested layout may paint the wide title in the compact slot.
                toolbar = self.cut_steps.parentWidget().layout()
                toolbar.invalidate()
                toolbar.activate()
                self.cut_steps.layout().activate()
        self.rapids.widths()

    def _orientation(self):
        v = self.view
        sync_projection(self.cameras, LOOK, v.yaw, v.pitch)
        if self.this_feed.isChecked() and not self._feed_plan():
            self._clear_feed()
            self._refresh()

    def resizeEvent(self, event):
        self._widths()
        super().resizeEvent(event)

    def _single_pane(self, source):
        self.left_button.setChecked(source)
        self.side_button.setChecked(not source)
        self._panes()
        self.view.setFocus()

    def _restore_panes(self):
        source, inspector = self._pane_choices.get(
            (self._compact, self._material), (not self._compact and not self._material, True))
        self.left_button.setChecked(source)
        self.side_button.setChecked(inspector)
        self._panes()

    def _panes(self):
        source, inspector = self.left_button.isChecked(), self.side_button.isChecked()
        self._pane_choices[self._compact, self._material] = source, inspector
        self.panels.setVisible(source or inspector)
        self.pane_tabs.setVisible(self._compact and source != inspector)
        self.source_tab.setChecked(source)
        self.event_tab.setChecked(inspector)
        for widget in (self.left_side, self.left_rule):
            widget.setVisible(source)
        for widget in (self.info, self.side_rule):
            widget.setVisible(inspector)
        if source and self.lines.currentIndex().isValid():
            self.lines.scrollTo(self.lines.currentIndex(), W.QAbstractItemView.EnsureVisible)

    def _layers(self):
        self.pause()
        menu = W.QMenu(self)
        for name in ("rapid", "feed", "arc"):
            option = menu.addAction(TITLES[name])
            option.setCheckable(True)
            option.setChecked(name in self.view.visible_kinds)
            option.toggled.connect(lambda on, k=name:self.view.show_kind(k, on))
        menu.addSeparator()
        history = menu.addAction("Up to current event")
        history.setCheckable(True)
        history.setChecked(self.view.history_only)
        history.toggled.connect(self.history)
        menu.exec(self.layer_button.mapToGlobal(self.layer_button.rect().bottomLeft()))
        menu.deleteLater()

    def history(self, value):
        self.view.history_only = value
        self.view.redraw()

    def _overlay(self):
        self.view.clear_focus()
        self.view.overlay = self.study.original.plot if self.overlay.isChecked() else None
        self.view.redraw()
        self._refresh()

    @property
    def range_active(self):
        return self.range_camera is not None

    @property
    def range_result(self):
        return self.paired_surface.range_result if self.paired_surface is not None else None

    @property
    def range_can_refine(self):
        if not self.range_active or self.study is None:
            return False
        study = self.study
        return mill_relief_bounds.supported(study.working.review.sha256, study.material,
                                            study.pitch / 2000)

    def _restore_range_camera(self):
        if self.range_active:
            self.view.yaw, self.view.pitch, self.view.zoom, self.view.pan = self.range_camera
            self.range_camera = None
            self.view.probe_pos = None
            self.view.setAccessibleName("Virtual Mill path in program coordinates")
            self.depth_range.setChecked(False)

    def leave_depth_range(self):
        if self.range_active:
            self._restore_range_camera()
            self._display(pause=False)

    def adopt_depth_range(self, result):
        surface = self.paired_surface
        # Prepare cached results at the live event before changing any view state.
        if result is not surface.range_result or surface.range_cursor.index != self.index:
            surface.set_range(result, self.index)
        v = self.view
        self.range_camera = v.yaw, v.pitch, v.zoom, C.QPointF(v.pan)
        self.depth_range.setChecked(True)
        v.setAccessibleName("Depth range width in XY")
        self._clear_feed()
        try:
            self._display(pause=False)
        except (MemoryError, ValueError):
            self._restore_range_camera()
            self._display(pause=False, keep_pin=True)
            raise

    def set_range_status(self, busy="", text=""):
        self.range_busy = busy
        self._range_seek_failed = False
        self.range_message.setText(text)
        self.range_message.setToolTip(text)
        self.range_message.setVisible(bool(text))
        self.cancel_range.setVisible(busy == "calculate")
        self._sync_refine_control()
        self._sync_material_strip()

    def _sync_material_strip(self):
        self.material_strip.setVisible(any(not part.isHidden() for part in
            (self.material_basis, self.range_message, self.depth_range, self.cancel_range)))

    def _display(self, *, pause=True, keep_pin=False):
        if not self.study:
            return
        self.metrics_changed.emit()
        if pause:
            self.pause()
        display = self.display.currentData()
        local = self._local_working()
        if local and display == "coverage":
            with C.QSignalBlocker(self.display):
                self.display.setCurrentIndex(self.display.findData(self.local_display))
            display = self.display.currentData()
        can_sample = self._can_sample()
        if not can_sample and display != "path":
            with C.QSignalBlocker(self.display):
                self.display.setCurrentIndex(self.display.findData("path"))
            display = "path"
        if can_sample:
            if local:
                self.local_display = display
            else:
                self.paired_display = display
        visible = display != "path" and can_sample
        if self.range_active and (not visible or display != "depth" or local
                                  or self.mode.currentData() != "working"):
            self._restore_range_camera()
        coverage = visible and display == "coverage"
        cell_view = coverage or self.range_active
        if not visible or cell_view or self.view.surface is not self.surface:
            self._clear_feed()
        if self._material != visible:
            self._material = visible
            self._restore_panes()
        self._widths()
        for key,button in self.cameras.items():
            button.setEnabled(not cell_view or key in ("XY","Fit"))
        if not (local and visible) and self.path_camera is not None:
            self.view.yaw,self.view.pitch,self.view.zoom,self.view.pan = self.path_camera
            self.path_camera = None
        if coverage and self.coverage_camera is None:
            self.coverage_camera = self.view.yaw,self.view.pitch,self.view.zoom,self.view.pan
            self.view.view("XY")
        elif not coverage and self.coverage_camera is not None:
            self.view.yaw,self.view.pitch,self.view.zoom,self.view.pan = self.coverage_camera
            self.coverage_camera = None
            self.view.probe_pos = None
        self.layer_button.setVisible(not visible)
        self.focus_motion.setVisible(not visible)
        self.cut_steps.setVisible(visible and not cell_view)
        if self.view.surface is not (self.surface if visible else None) and not keep_pin:
            self.view.clear_pin()
        self.view.probe_pos=None
        self.view.surface = self.surface if visible else None
        if visible:
            self.surface.mode = "range" if self.range_active else display
            if self.range_active:
                self.view.cube.hide()
                if not self._feed_plan():
                    self.view.view("XY")
            elif self.view.pitch < 5 and not self.view.is_section():
                if local and self.path_camera is None:
                    self.path_camera = self.view.yaw,self.view.pitch,self.view.zoom,self.view.pan
                self.view.view("Iso")
        self.set_refining(self.refining)
        local_visible = local and visible
        if local_visible:
            self.temporary.setText("Temporary · Interpolated XY" if self.local_preview.setup.interpolate_xy
                                   else "Temporary · Entered stock")
        self.temporary.setVisible(local_visible)
        comparison = self.study.comparison
        overlay = bool(comparison and self.mode.currentData() == "working" and self.study.original.plot
                       and not local_visible)
        self.overlay.setVisible(overlay)
        self.view.overlay = self.study.original.plot if overlay and self.overlay.isChecked() else None
        self._show_changes(local_visible)
        self._orientation()
        self.view.redraw()
        self._refresh()
        self.range_context_changed.emit()

    def set_refining(self,busy):
        self.refining = busy
        self.metrics_changed.emit()
        self.mode.setEnabled(not busy and not self.previewing_stock)
        if self.study and self.study.mode == "nominal_xyz":
            self.play_button.setEnabled(bool(self.events) and not (busy or self.previewing_stock))
        self._sync_feed_control()
        self.rapid_changed.emit()
        self._sync_refine_control()

    def _sync_refine_control(self):
        if not self.study:
            self.finer.hide()
            return
        active = self._can_sample() and not self._local_working() and self.display.currentData()!="path"
        grid_can_refine = self.study.pitch > 125
        range_limit = self.range_active and grid_can_refine and not self.range_can_refine
        self.finer.setVisible(active or self.refining)
        self.finer.setEnabled(self.refining or active and grid_can_refine
                              and not range_limit and not self.range_busy)
        text = ("Cancel refinement" if self.refining else
                "Finest range" if range_limit else
                "Finest grid" if not grid_can_refine else f"Refine to {self.study.pitch / 2000:g} mm")
        if self.refining:
            tip = "Cancel and keep the current result"
        elif range_limit:
            tip = f"Turn off Depth range to refine the center samples to {self.study.pitch / 2000:g} mm."
        else:
            tip = ("Halve the XY spacing and compare the same event. Pinned samples move "
                   "to the finer cell containing the original center.")
        self.finer.setText(text)
        self.finer.setAccessibleName(text)
        self.finer.setToolTip(tip)
        self.finer.setAccessibleDescription(tip)

    def adopt_grid(self,study, *, depth_range=None):
        surface = Surface(study.removal, study.coverage)
        if depth_range is not None:
            surface.set_range(depth_range, self.index)
        else:
            self.pause()
        # Remember only the previous cumulative values. Do not retain two
        # complete height fields or their multi-million-entry event logs.
        if depth_range is not None:
            previous = self.study, self.paired_surface, self.previous_grid, self.view.pin
        prior = self.study.removal
        self.previous_grid = self.study.pitch, prior.volumes
        key = self.view.pin
        self._clear_feed()
        self.study = study
        self.local_preview = self.local_surface = None
        self.paired_surface = surface
        self._clear_selection_notice()
        self._choose_surface()
        if key is not None:
            # Cell-center coordinates in the unchanged stock box. At an exact
            # boundary prefer the higher index, matching Surface.cell.
            new=study.removal
            j,i=divmod(key,prior.columns)
            col=(2*i+1)*new.columns//(2*prior.columns)
            row=(2*j+1)*new.rows//(2*prior.rows)
            key = row*new.columns+col
        if depth_range is not None:
            self.view.pin = key
            try:
                self._display(pause=False, keep_pin=True)
            except (MemoryError, ValueError):
                # Keep the accepted grid and the player's study in lockstep with
                # the workspace if drawing the replacement fails at publication.
                self.study, self.paired_surface, self.previous_grid, self.view.pin = previous
                self._choose_surface()
                self._display(pause=False, keep_pin=True)
                raise
        else:
            self._display()
            if key is not None and self.view.surface:
                self.view.pin_cell(key)

    def _can_sample(self):
        return (self.study is not None and self.surface is not None and not self.ref_mode
                and (self._local_working() or self.run is self.study.original))

    def _local_working(self):
        return self.local_preview is not None and self.mode.currentData() == "working"

    @property
    def local_visible(self):
        return self._local_working() and self.view.surface is self.local_surface

    def _choose_surface(self):
        local = self._local_working()
        self.surface = self.local_surface if local else self.paired_surface
        can_sample = self._can_sample()
        coverage = self.display.buttons.get("coverage")
        if coverage is not None:
            coverage.setVisible(can_sample and not local)
        preferred = self.local_display if local else self.paired_display
        with C.QSignalBlocker(self.display):
            self.display.setCurrentIndex(self.display.findData(preferred if can_sample else "path"))
        self.display.setVisible(can_sample)

    def adopt_local_preview(self, preview):
        self.pause()
        surface = Surface(preview.removal)
        surface.seek(self.index)
        self._clear_feed()
        self.local_preview, self.local_surface = preview, surface
        self._clear_selection_notice()
        self.local_display = "stock"
        self._choose_surface()
        self._display()

    def clear_local_preview(self):
        self._clear_selection_notice()
        self._clear_feed()
        self.local_preview = self.local_surface = None
        self._choose_surface()
        self._display()

    def _dismiss_stock(self):
        if not self.previewing_stock:
            self.set_stock_status(False)
            (self.local_stock if self.local_stock.isEnabled() and self.local_stock.isVisible()
             else self.view).setFocus(Qt.OtherFocusReason)

    def set_stock_status(self, busy, text=""):
        self.previewing_stock = busy
        self.metrics_changed.emit()
        self.mode.setEnabled(not busy and not self.refining)
        self._sync_feed_control()
        self.play_button.setEnabled(not busy and bool(self.events))
        self.cancel_preview.setVisible(busy)
        self.dismiss_stock.setVisible(bool(text) and not busy)
        self.stock_message.setText(text)
        self.stock_status.setVisible(busy or bool(text))
        self.rapid_changed.emit()

    def release(self):
        self.rapids.reset()
        self.pause()
        self._clear_feed()
        self._restore_range_camera()
        self.warning.hide()
        self.refining = False
        self.finer.hide()
        self.stops.release()
        self.focus_motion.setEnabled(False)
        self.landmarks.release()
        self.compare_passes.hide()
        self.study = self.session = self.run = self.problem = None
        self._change_points, self.change_token, self._change_press = (), object(), None
        self.delta.hide()
        self.other_difference.hide()
        self.surface = self.paired_surface = self.local_surface = None
        self.local_preview = None
        self.paired_display = "path"
        self.local_display = "stock"
        self.local_stock.hide()
        self.temporary.hide()
        self.material_basis.hide()
        self.depth_range.hide()
        self.set_range_status()
        self.previous_grid = None
        self.coverage_camera = None
        self.path_camera = None
        self.events = self.indices = ()
        self._feed_pacing.reset()
        self.set_stock_status(False)
        self.index = self.line = -1
        self.visit.hide()
        self.visit.clear()
        self.visit.setToolTip("")
        self.visit.setAccessibleDescription("")
        self.cursor.clear()
        self._visits.clear()
        self.lines.records.bind()
        self.view.bind(None)
        with C.QSignalBlocker(self.track):
            self.track.bind((), False)
        self.range_context_changed.emit()

    def bind(self, study, session, mode="working", selection=None, *, record=None):
        self.release()
        self.study, self.session = study, session
        self.landmarks.load(study,record)
        self.paired_surface = Surface(study.removal,study.coverage) if study.removal else None
        with C.QSignalBlocker(self.display):
            self.display.setCurrentIndex(0)
            if self.display.findData("coverage")>=0:
                self.display.removeItem(self.display.findData("coverage"))
            if study.coverage:
                self.display.addItem("Coverage","coverage")
        if selection:
            self.cursor[mode] = selection
        with C.QSignalBlocker(self.mode):
            self.mode.clear()
            self.mode.addItem("Working path", "working")
            self.mode.addItem("Original path", "original")
            if study.reference:
                self.mode.addItem("Published record", "record")
            self.mode.setCurrentIndex(max(0, self.mode.findData(mode)))
        self._switch()

    def show_notice(self, text, *, selection=False):
        self.context.setText(text)
        self.context.setToolTip(text)
        self._selection_notice = selection

    def _clear_selection_notice(self):
        if self._selection_notice:
            self.show_notice(self._review_context)

    def _switch(self):
        self.metrics_changed.emit()
        self.pause()
        self._feed_pacing.reset()
        name = self.mode.currentData()
        if not self.study or not name:
            return
        self._restore_range_camera()
        self._clear_feed()
        first = self.run is None
        link = self._linked_selection(name) if not first else None
        self.ref_mode = name == "record"
        self.compare_passes.setVisible(self.ref_mode and self.study.original is self.study.working
                                       and self.study.reference.pair.path=="crazy-paths/test.ngc")
        self.run = self.study.original if name == "original" else self.study.working
        self._choose_surface()
        review = self.run.review
        snap = self.session.original if name == "original" else self.session.working
        self.problem = None if self.ref_mode else review.blocker
        self.overlay.setChecked(False)
        self.issue.setVisible(bool(self.problem))
        self.last_valid.setVisible(bool(self.problem and review.events))
        if self.problem:
            self.issue.setText(f"Stopped at L{self.problem.line}")
            self.issue.setAccessibleName(f"Inspect blocker on line {self.problem.line}")
        if self.ref_mode:
            ref = self.study.reference
            self.events = ref.motions
            self.lines.records.bind(trace=ref)
            self.list_title.setText("RECORD ROWS")
            self.list_count.setText(f"{len(self.events):,}")
            self.lines.setAccessibleName("Published motions by physical record row")
            self.go_line.setAccessibleName("Go to motion number")
            self.go_line.setPrefix("№ ")
            self.context.setText(f"{ref.pair.name}    ·    LinuxCNC 2.9.10    ·    Reference only")
            self.view.bind(self.study.reference_plot, keep_view=not first)
        else:
            self.events = review.events
            self.lines.records.bind(snap, review)
            self.list_title.setText("SOURCE LINES")
            self.list_count.setText(f"{len(snap.lines):,}")
            self.lines.setAccessibleName("Physical lines of the " + name + " program")
            self.go_line.setAccessibleName("Go to physical source line")
            self.go_line.setPrefix("L ")
            mode_label = MODES[self.study.mode][0]
            self.context.setText(f"Rev {review.revision}    ·    {mode_label}    ·    {review.sha256[:10]}")
            empty = self.run.issue or "No assessed motion in this copy."
            if self.problem and not self.run.issue:
                scope = (f"Assessed through L{review.last_line:,}" if review.last_line
                         else "No assessed lines")
                empty = f"Stopped at L{self.problem.line:,}   ·   {scope}\n{self.problem.reason}"
            self.view.bind(self.run.plot, empty, keep_view=not first)
            if self.study.comparison:
                self.view.frame_plot = (self.study.working if name=="original" else self.study.original).plot
        self._review_context = self.context.text()
        self.show_notice(self._review_context)
        self.left_button.setText("Records" if self.ref_mode else "Source")
        self.source_tab.setText(self.left_button.text())
        self.event_tab.setText("Motion" if self.ref_mode else "Event")
        for tab in (self.source_tab, self.event_tab):
            tip = "Switch to " + tab.text().lower() + " panel"
            tab.setAccessibleName(tip)
            tab.setToolTip(tip)
        self.edit_button.setVisible(not self.ref_mode)
        self.edit_button.setText("Edit line" if name == "working" else "Editor")
        self.indices = tuple(i for i, e in enumerate(self.events) if e.end_mm is not None)
        with C.QSignalBlocker(self.track):
            self.track.bind(self.events, bool(self.problem))
        # Reserve the widest numerator once per copy. Playback ticks can outrun
        # the next layout pass when crossing a digit or thousands boundary.
        noun = "Motion" if self.ref_mode else "Event"
        metrics = self.position.fontMetrics()
        total = f"{len(self.events):,}"
        widest = max("0123456789", key=metrics.horizontalAdvance)
        count = "".join(widest if c.isdigit() else c for c in total)
        caption = f"{noun} {count} / {total}" if self.events else "No assessed events"
        self.position.setMinimumWidth(metrics.horizontalAdvance(caption) + 4)
        self.stops.bind(name,review,snap)
        self.landmarks.show_record(self.ref_mode)
        with C.QSignalBlocker(self.go_line):
            self.go_line.setRange(1, max(1, self.lines.records.rowCount()))
        self.index = self.line = -1
        if link is not None:
            self.seek(link)
        elif name in self.cursor:
            index, line = self.cursor[name]
            self._show(index, line)
        elif self.problem:
            self.blocker()
        else:
            self.seek(0)
        self._display()

    def _linked_selection(self, name):
        """Use verified physical record links. A record row is never a source number."""
        alignment = self.study.alignment
        if self.index < 0 or not alignment:
            return None
        if self.ref_mode and (name == "original" or self.study.original is self.study.working):
            row = self.events[self.index].record
            return next((i for i, value in enumerate(alignment.rows) if value == row), None)
        if (name == "record" and not self.ref_mode and self.run is self.study.original
                and self.events[self.index].line == self.line):
            row = alignment.rows[self.index]
            if row:
                return next((i for i, move in enumerate(self.study.reference.motions)
                             if move.record == row), None)
        return None

    def _line(self, row):
        if not self.study or row < 0:
            return
        self.pause()
        if self.ref_mode:
            self.seek(row)
            return
        line = row + 1
        # A repeated cycle has several visits and legs on one physical
        # line. Following the selected row must keep the exact event.
        index = self._visits.get((self.mode.currentData(), line))
        if index is None:
            index = self.run.index_at(line)
        if index is None:
            limit = min(line-1, self.run.review.last_line)
            previous = self.run.review.rows[limit-1] if limit else None
            index = previous.first_event + previous.event_count - 1 if previous else -1
        self._show(index, line)

    def _back(self):
        self.pause()
        self.edit.emit(max(1, self.line))

    def _show_changes(self, local_visible):
        self.change_token = object()
        diff = self.study.comparison
        self._change_points = ()
        if diff and not self.ref_mode and not local_visible:
            self._change_points = change_points(self.run.review, diff, working=self.mode.currentData() == "working")
        for rank, button in enumerate((self.delta, self.other_difference)):
            visible = rank < len(self._change_points) and (not rank or self._change_points[0].event != self._change_points[1].event)
            button.setVisible(visible)
            if visible:
                point = self._change_points[rank]
                name = "First difference" if not rank else (
                    "Changed move" if point.kind == "motion" else "Changed state")
                button.setText(name)
                button.setAccessibleName(name)
                summary = self._change_description(point)
                button.setToolTip(summary)
                button.setAccessibleDescription(summary)

    def _change_description(self, point):
        detail = []
        for item in self._change_points:
            if item.event == point.event:
                diff = item.difference
                label = "Row state" if item.kind == "state" else "Motion"
                fields = ", ".join(field.replace("_", " ") for field in diff.fields)
                detail.append(f"{label} · Original L{diff.left.line} → Working L{diff.right.line} · {fields}")
        return "   /   ".join(detail)

    def _press_change(self, rank):
        self.pause()
        self._change_press = self.change_token, rank

    def _jump_change(self, rank):
        activation, self._change_press = self._change_press, None
        if (activation != (self.change_token, rank) or rank >= len(self._change_points)
                or not self.study or self.ref_mode or not self.isVisible()):
            return
        point = self._change_points[rank]
        self.seek(point.event)
        if self.index == point.event and activation[0] is self.change_token:
            self.show_notice(self._change_description(point), selection=True)

    def blocker(self):
        if self.problem:
            self.pause()
            self._show(len(self.events)-1, self.problem.line)

    def seek(self, index):
        self.pause()
        self._move(index)

    def _move(self, index):
        index = min(len(self.events)-1, max(0, index))
        line = index+1 if self.ref_mode else (self.events[index].line if index >= 0 else 1)
        self._show(index, line)

    def _show(self, index, line):
        if not self.study:
            return
        index = max(-1, min(index, len(self.events)-1))
        if self.range_active and index != self.index:
            # Finalize the indexed image before publishing a different program line.
            try:
                changed = self.surface.seek(index)
            except (MemoryError, ValueError):
                self.pause()
                with C.QSignalBlocker(self.track):
                    self.track.setValue(max(0, self.index))
                with C.QSignalBlocker(self.go_line):
                    self.go_line.setValue(self.line)
                self.lines.mark(self.line-1)
                self.set_range_status(self.range_busy, "Range unavailable. Previous event retained.")
                self._range_seek_failed = True
                return
            if changed:
                self.view.redraw()
            if not self.range_busy and self._range_seek_failed:
                self.set_range_status()
        self.rapids.navigating(index, line)
        previous = self.index, self.line
        self.index = index
        self.line = max(1, min(line, self.lines.records.rowCount()))
        if (self.index, self.line) != previous:
            self._feed_pacing.changed()
            self._clear_selection_notice()
        self.cursor[self.mode.currentData()] = self.index, self.line
        if (not self.ref_mode and self.index >= 0 and self.events[self.index].line == self.line
                and self.run.review.rows[self.line-1].event_count > 1):
            self._visits[self.mode.currentData(), self.line] = self.index
        with C.QSignalBlocker(self.track):
            self.track.setValue(max(0, self.index))
        with C.QSignalBlocker(self.go_line):
            self.go_line.setValue(self.line)
        self.lines.mark(self.line-1)
        self._refresh()
        self.selected.emit()

    def _jump_cut(self, sign):
        if self.range_active or self.cut_steps.isHidden() or not self.study or not self.view.surface:
            return
        target=self.changes[sign].property("target")
        if target is not None:
            self.seek(target)
        self.view.setFocus()

    def _rapid_surface(self):
        """Describe the accepted Working surface without reading its height data."""
        preview, study, session = self.local_preview, self.study, self.session
        surface, run = self.view.surface, self.run
        display = self.display.currentData()
        if (type(preview) is not Preview or study is None or session is None or run is not study.working
                or self.mode.currentData() != "working" or self.ref_mode or self.problem
                or display not in ("stock", "depth")
                or surface is None or surface is not self.surface or surface is not self.local_surface
                or surface.mode != display or self.view.plot is None or self.view.plot is not run.plot):
            return None
        review, removal, cursor = run.review, preview.removal, surface.cursor
        original, working = session.original, session.working
        if (original is None or working is None or review.blocker or not review.state.ended
                or review is not preview._review or study.original.review is not preview._original
                or original.digest != preview._original.sha256 or working.digest != review.sha256
                or session.revision != review.revision or self.events is not review.events
                or removal is not preview._registered or surface.result is not removal
                or removal.stock is not preview.setup or surface.stock is not preview.setup
                or type(cursor) is not Cursor or cursor.record is not removal):
            return None
        owners = (session, original, working, study, run, review, run.plot, preview,
                  preview.setup, removal, surface, cursor, cursor.heights)
        values = (session.revision, study.mode, review.profile, display, removal.columns,
                  removal.rows, removal.pitch_x, removal.pitch_y)
        return owners, values

    def _rapid_selection(self, common):
        """Check the additional requirements for inspecting one rapid."""
        if common is None:
            return None
        review = self.run.review
        if (type(self.index) is not int or not 0 <= self.index < len(review.events)
                or type(self.line) is not int or not 1 <= self.line <= len(review.rows)):
            return None
        cursor = self.view.surface.cursor
        removal = self.local_preview.removal
        event, row = review.events[self.index], review.rows[self.line - 1]
        if (event.line != self.line or event.kind != "rapid" or event.arc is not None
                or event.feed_mm_min is not None or row.line != self.line
                or not row.first_event <= self.index < row.first_event + row.event_count):
            return None
        reason = ""
        if event.start_mm is None:
            reason = "Start position unknown."
        elif event.end_mm is None:
            reason = "End position unknown."
        elif event.start_mm == event.end_mm:
            reason = "The rapid has no change in XYZ position."
        elif cursor.index != self.index or len(cursor.heights) != removal.columns * removal.rows:
            reason = "The sampled surface is on another event."
        owners, values = common
        return (*owners, event, row), (*values, self.index, self.line), reason

    def sync_rapid(self, *, scoped, busy, comparing):
        surface = self._rapid_surface() if self.isVisible() else None
        self.rapids.sync(scoped=scoped, busy=busy, comparing=comparing, surface=surface)
        binding = self._rapid_selection(self.rapids.scoped_surface)
        reason = ""
        if binding is not None:
            owners, values, reason = binding
            if not reason:
                if self.previewing_stock:
                    reason = "Sampling temporary stock…"
                elif busy or self.refining:
                    reason = "Wait for the current path job to finish."
                elif self.timer.isActive():
                    reason = "Pause playback to compare this rapid."
            binding = (owners, values, reason)
        previous = self._rapid_binding
        same = (binding is not None and previous is not None
                and binding[1:] == previous[1:]
                and all(a is b for a, b in zip(binding[0], previous[0])))
        if not same:
            self._rapid_binding = binding
            self._rapid_scope_token = object() if binding is not None and not reason else None
            self.rapid_token = None
        in_dialog = comparing or self.rapids.dialog is not None
        enabled = self._rapid_scope_token is not None and not in_dialog
        if enabled and self.rapid_token is None:
            self.rapid_token = object()
        elif not enabled:
            self.rapid_token = None
        button = self.compare_rapid
        button.setVisible(binding is not None)
        button.setEnabled(enabled)
        note = reason or ("A rapid comparison is open." if in_dialog else "")
        tip = f"{note} {_RAPID_TIP}" if note else _RAPID_TIP
        if button.toolTip() != tip:
            button.setToolTip(tip)
            button.setAccessibleDescription(tip)
        return self._rapid_scope_token

    def _feed_scope(self):
        surface = self.view.surface
        display, page = self.display.currentData(), self.mode.currentData()
        if (self.range_active or not self.study or not self.session or not self.run or surface is None
                or surface is not self.surface or display not in ("stock", "depth")
                or surface.mode != display or page not in ("working", "original")
                or self.ref_mode or self.run.review.blocker
                or not self.run.plot or not self.run.plot.bounds or self.view.plot is not self.run.plot
                or self.run is not (self.study.working if page == "working" else self.study.original)):
            return False
        original, working = self.session.original, self.session.working
        if (original is None or working is None
                or original.digest != self.study.original.review.sha256
                or working.digest != self.study.working.review.sha256
                or self.session.revision != self.study.working.review.revision):
            return False
        if self._local_working():
            preview = self.local_preview
            return (surface is self.local_surface and surface.result is preview.removal is preview._registered
                    and surface.stock is preview.setup and self.run.review is preview._review
                    and self.study.original.review is preview._original)
        return (surface is self.paired_surface and surface.result is self.study.removal
                and self.run is self.study.original)

    def _feed_plan(self):
        return self.view.pitch == 90 and self.view.yaw % 360 == 0

    def _sync_feed_control(self):
        eligible = self._feed_scope()
        self.this_feed.setVisible(eligible)
        self.this_feed.setEnabled(eligible and not (self.previewing_stock or self.refining))
        return eligible

    def _clear_feed(self):
        self.this_feed.setChecked(False)
        self.feed_legend.hide()
        self.feed_legend.set_feed(None)
        self.view.set_feed(active=False)
        self.feed_unavailable = False

    def _toggle_feed(self):
        if not self.this_feed.isVisible() or not self._sync_feed_control() or not self.this_feed.isEnabled():
            self._clear_feed()
            return
        self.pause()
        if not self.this_feed.isChecked():
            self._clear_feed()
        elif not self._feed_plan():
            self.view.view("XY")
        self._refresh()
        owner = self.window()
        if (W.QApplication.activeWindow() in (None, owner)
                and W.QApplication.activeModalWidget() in (None, owner)):
            self.view.setFocus(Qt.OtherFocusReason)

    def _invalid_feed(self):
        self.feed_unavailable = True
        self.view.set_feed(active=True)
        self.feed_legend.set_unavailable()
        self.info.change.setText("Selected feed details unavailable")
        self.info.change.setAccessibleDescription(self.feed_legend.accessibleDescription())

    def _bind_feed(self, selected, rank, detail):
        if not self._sync_feed_control() or not self._feed_plan() or not self.this_feed.isChecked():
            if self.this_feed.isChecked() or self.view.feed_active:
                self._clear_feed()
            return ""
        self.feed_legend.show()
        self.feed_unavailable = False
        self.info.change.show()
        surface, at = self.view.surface, self.index
        if not selected or selected.line != self.line or selected.kind not in ("feed", "arc"):
            self.view.set_feed(active=True)
            self.feed_legend.set_feed(None)
            self.info.change.setText("No feed selected")
            self.info.change.setAccessibleDescription("No feed selected")
            return " No feed selected."

        segments = self.run.plot.segments
        segment = segments[rank-1] if 0 < rank <= len(segments) else None
        value = self.view.feed_frame
        events = self.run.review.events
        if (not 0 <= at < len(events) or selected is not events[at]
                or surface.cursor.record is not surface.result or surface.cursor.index != at
                or segment is None or segment.index != at or segment.kind != selected.kind):
            value = None
        else:
            try:
                if value is None or value.result is not surface.result or value.index != at:
                    value = feed_frame(surface.result, at)
                if value is not None and value.marks is None and self.view.pin is not None:
                    value.sample(self.view.pin)
            except ValueError:
                value = None
        source_units = {"G20": "inches", "G21": "mm"}.get(
            self.run.review.rows[self.line-1].state.units, "unknown")
        identity = (f"Event {at+1:,}, line {self.line:,}, visit {selected.occurrence}, leg {selected.leg}. "
                    f"Source units {source_units}. Sample heights in mm.")
        if value is None or not self.view.set_feed(active=True, frame=value, segment=segment):
            self._invalid_feed()
        else:
            self.feed_legend.set_feed(value)
            if value.count:
                counts = (f"Marks hidden above {MARK_LIMIT:,} changes" if value.marks is None else
                          f"First {value.first:,}  ·  Deeper {value.deeper:,}")
                self.info.change.setText(self.info.change.text() + "\n" + counts)
            self.info.source.setText("Click to pin a sample at this event. " + self.info.source.text())
        description = f"{identity} {self.feed_legend.accessibleDescription()}"
        self.info.link.setAccessibleDescription(f"{detail}. {identity}")
        self.info.change.setAccessibleDescription(description)
        return " " + description

    def _change(self, result, at, current):
        """Keep event changes separate from one sample's cut history."""
        change=event_change(result,at) if at>=0 else None
        for sign,button in self.changes.items():
            if not change:
                if sign>0 and self.events:
                    first=event_change(result,0)
                    target=0 if first.cells else first.following
                else:
                    target=None
            elif sign<0:
                target=change.previous if current or not change.cells else at
            else:
                target=change.following
            name="Previous stock change   [" if sign<0 else "Next stock change   ]"
            if target is not None:
                name+=f"   ·   Event {target+1:,}   ·   L{self.events[target].line:,}"
            button.setProperty("target",target)
            button.setToolTip(name)
            button.setAccessibleName(name)
            button.setEnabled(target is not None)
        info=self.info
        feed=bool(current and change and change.feed)
        info.change.setVisible(feed)
        info.change.setAccessibleDescription("")
        info.distances.setVisible(feed)
        if feed:
            count=change.cells
            amount=_volume(change.volume, 4, positive=bool(count))
            samples="center" if count==1 else "centers"
            info.change.setText((f"This feed   {amount} mm³\n{count:,} {samples} lowered"
                                 if count else "No sampled lowering"))
            info.distances.setText(f"Tip to floor   {change.floor:+.4f} mm\n"
                                   f"Edge to side   {change.side:+.4f} mm")
            if self.view.surface.conical:
                radius_note = "XY uses the cone’s nominal envelope radius."
            else:
                radius_note = "XY uses the full tool radius" + ("." if self.local_visible else ", including a ball.")
            explanation = ("Minimum feed distances to stock planes. Negative means beyond the stock. "
                           + radius_note + " Contact and clearance are unknown.")
            info.distances.setToolTip(explanation)
            info.distances.setAccessibleDescription(explanation)

    def _sync_focus(self):
        event=self.events[self.index] if 0<=self.index<len(self.events) else None
        enabled=bool(event and self.view.plot and not self.view.surface
                     and event.end_mm is not None and event.kind in self.view.visible_kinds
                     and (self.ref_mode or event.line==self.line and
                          (not self.problem or self.line<self.problem.line)))
        self.focus_motion.setEnabled(enabled)
        if not enabled:
            self.view.clear_focus()
        return enabled

    def _focus_motion(self):
        if self._sync_focus():
            self.pause()
            self.view.focus_move(self.events)

    def _range_readout(self, surface, kind):
        info, cursor, result = self.info, surface.range_cursor, surface.range_result
        removed = range_interval(cursor.removed_mm3, 0)
        remaining = range_interval(cursor.remaining_mm3, 0)
        pitch = f"≤{result.pitch:g} mm"
        info.removed.setText(f"Removed range\n{removed} mm³")
        info.removed.setAccessibleDescription(f"Removed range {removed} cubic millimeters.")
        info.remaining.setText(f"Remaining range\n{remaining} mm³")
        info.remaining.setAccessibleDescription(f"Remaining range {remaining} cubic millimeters.")
        stock = result.stock
        ballnose = stock.shape == "ballnose"
        tool = "ballnose" if ballnose else "flat"
        basis = f"Modeled feeds · Ø{2 * stock.radius:g} mm {tool}"
        shape = "ballnose" if ballnose else "flat disk"
        info.limit.setText("Cumulative feed sweep")
        info.tool.setText(basis)
        info.tool.setToolTip(f"Ideal upright {shape} in the paired {stock.source.name} project.")
        info.material.setText(f"{result.columns:,} × {result.rows:,} cells\nPitch {pitch}")
        scope = _RANGE_REASON + " Rapids are excluded. Reach and clearance are unknown."
        ceiling = result.width_ceiling_mm
        if ballnose:
            scope = f"The model uses an ideal upright ballnose. {scope}"
        if ceiling < stock.spans[2]:
            scope += f" Widths of {ceiling:g} mm or more share the end color."
        info.source.setText(scope)
        event_kind = {"feed": "Modeled feed", "rapid": "Rapid excluded", "state": "State change",
                      "end": "End marker"}.get(kind, "No event")
        if kind == "feed" and not cursor.event_changed:
            event_kind += " · Bounds unchanged"
        return f"Removed {removed} mm³ · {pitch} · L{self.line:,} · {event_kind}", basis

    def _refresh(self):
        if not self.study:
            return
        self.metrics_changed.emit()
        at = self.index
        selected = self.events[at] if at >= 0 else None
        review = self.run.review
        nominal = self.study.mode == "nominal_xyz"
        unit = self.unit.currentData()
        self.view.units = unit
        n = len(self.events)
        self.start.setEnabled(at > 0 or bool(self.problem and at == 0 and self.line >= self.problem.line))
        stopped = bool(self.problem and self.line >= self.problem.line)
        self.prev.setEnabled(at > 0 or bool(n and stopped))
        self.next.setEnabled(at+1 < n or bool(self.problem and n and not stopped))
        self.track.setEnabled(n > 1 or bool(n and self.problem))
        self.play_button.setEnabled(n > 0 and not (self.previewing_stock or nominal and self.refining))
        self.pace.setEnabled(n > 0)
        self._feed_pacing.sync()
        info = self.info
        info.link.setAccessibleDescription("")
        status = ""
        message = ""
        detail = ""
        kind = selected.kind if selected else ""
        rank = bisect_right(self.indices, at)
        last_move = self.indices[rank-1] if rank else -1
        point = self.events[last_move].end_mm if last_move >= 0 else None
        title = TITLES.get(kind, "No event")
        if self.ref_mode:
            trace = self.study.reference
            assert selected is not None
            self.landmarks.follow(at)
            info.tag.setText(f"RECORD ROW {selected.record:,}")
            info.link.setText(f"Published endpoint   ·   {unit}")
            info.source.setText("LinuxCNC test output. Source line numbers were not supplied.")
            info.scope.setText("Reference only")
            status = f"Record row {selected.record:,}    ·    No source position assumed"
            if self.landmarks.framed is not None:
                status = "Isolated " + self.landmarks.framed.kind + "   ·   " + status
            plane = _PLANES[selected.plane]
            detail = f"{plane} plane   ·   Record in {'inches' if selected.units == 'G20' else 'mm'}"
        else:
            blocked = self.problem and self.line >= self.problem.line
            info.tag.setText(f"LINE {self.line:,}    /    {unit.upper()}")
            if blocked:
                title = "Stopped" if self.line == self.problem.line else "Unassessed"
                message = self.problem.reason
                if self.line > self.problem.line:
                    message = f"Stopped at line {self.problem.line}. " + message
                info.link.setText("Last assessed position" if point else "No assessed position")
            elif not selected or selected.line != self.line:
                title = "No event"
                info.link.setText("Prior position" if point else "No position")
                message = "This line contains no evaluated action."
            elif nominal and selected.end_mm is None:
                info.link.setText("Last programmed position" if point else "No position yet")
            else:
                info.link.setText(f"Visit {selected.occurrence}    ·    Leg {selected.leg}"
                                  if selected.end_mm else "Current position")
            status = f"L{self.line:,}    ·    {rank:,} / {len(self.indices):,} moves"
            if nominal:
                status = (f"L{self.line:,}   ·   Nominal XYZ endpoints   ·   G64 blending unmodeled"
                          f"   ·   {rank:,} / {len(self.indices):,} moves")
            if self.problem:
                status += f"    ·    Assessed through L{review.last_line:,}" if review.last_line else "    ·    No assessed lines"
            alignment = self.study.alignment if self.run is self.study.original else None
            if alignment:
                if alignment.complete:
                    status += f"    ·    {alignment.agreed:,} endpoints match"
                elif not self.problem:
                    status += f"    ·    {alignment.discrepancy}"
                if at >= 0 and alignment.rows[at] and not blocked and selected.line == self.line:
                    info.scope.setText(f"Endpoint matches row {alignment.rows[at]}")
                else:
                    info.scope.setText("No linked record")
            elif self.study.comparison:
                info.scope.setText("Edited copy" if self.mode.currentData()=="working" else "Unchanged original")
            else:
                info.scope.setText("Program coordinates")
            info.source.setText(MODES[self.study.mode][3])
            if alignment and at >= 0 and alignment.rows[at] and not blocked and selected.line == self.line:
                info.source.setText("Published endpoint in motion order. Timing and machine effects unknown. "
                                    + info.source.text())
            state = review.rows[selected.line-1].state if selected else review.initial
            details = [_PLANES.get(state.plane, "Plane unknown"), _MODES.get(state.distance, "Distance unknown")]
            if state.units:
                details.append("Inch source" if state.units == "G20" else "Metric source")
            if state.retract and state.motion == "G81":
                details.append(state.retract)
            if state.spindle:
                details.append(state.spindle[0] + " marker")
            detail = "   ·   ".join(details)
        attached = bool(selected and (self.ref_mode or selected.line == self.line))
        if not attached:
            detail = "No evaluated state on this line"
        if attached and selected.feed_mm_min is not None:
            detail += f"\nFeed   {format_number(selected.feed_mm_min, unit)} {unit}/min"
        if attached and selected.arc:
            curve = selected.arc.describe(selected.start_mm, selected.end_mm)
            first, last = (format_number(r, unit) for r in (curve.r0, curve.r1))
            direction = "Clockwise" if curve.sweep < 0 else "Counterclockwise"
            turn = f"{direction}   ·   {abs(curve.sweep)*57.295779513:.2f}°"
            if self.local_visible and selected.line == self.line:
                # Keep the sweep above the fold alongside this occurrence.
                info.link.setText(f"{turn}\n{info.link.text()}")
                text = ""
            else:
                text = turn
            plane=_PLANES[selected.arc.plane]
            for axis,value in zip(plane,selected.arc.center_uv,strict=True):
                text += f"\nC{axis.lower()}   {format_number(value,unit)} {unit}"
            text += f"\nRadius   {first}" + (f" → {last}" if first != last else "") + f" {unit}"
            info.arc.setText(text.lstrip())
            info.arc.show()
            if abs(curve.r0 - curve.r1) > 1e-9 and not message:
                message = "Unequal radii. The drawn path interpolates between them."
        else:
            info.arc.hide()
        if selected and selected.end_mm and selected.start_mm is None and not message:
            message = "The first endpoint is known. The approach is unknown."
        partial_position = None
        if not self.ref_mode and selected:
            partial_position = review.rows[selected.line-1].state.opening
        if partial_position is not None:
            point = partial_position
            label = (f"Partial position through L{selected.line:,}" if not attached
                     else "Partial opening position")
            info.link.setText(label)
            if not message:
                message = "The opening rapid supplies only part of the position. No segment is drawn."
        info.scope.setVisible(not self.view.surface)
        local = self.local_visible
        show_range = self.view.range_active
        show_difference=bool(self.view.surface and self.previous_grid and not local and
                             self.view.surface.mode not in ("coverage", "range"))
        info.comparison.setVisible(show_difference)
        info.remaining.setVisible(show_range)
        if not show_range:
            info.removed.setAccessibleDescription("")
        if not self.view.surface or self.view.surface.mode in ("coverage", "range"):
            info.change.hide()
            info.distances.hide()
        for field in (info.tool,info.material,info.limit,info.removed):
            field.setVisible(bool(self.view.surface))
        basis = ""
        current = attached and not self.ref_mode
        if show_range:
            surface = self.view.surface
            self.view.feed_marker = current and kind == "feed"
            self.view.point = point if point and None not in point else None
            if surface.seek(at):
                self.view.redraw()
            status, basis = self._range_readout(surface, kind if current else "")
        elif self.view.surface:
            surface = self.view.surface
            self.view.feed_marker=current and kind in ("feed","arc")
            moved = surface.seek(at)
            self.view.point = point if point and None not in point else None
            if moved or abs(self.view.pitch)<5.:
                self.view.redraw()
            stock = surface.stock
            resolution = max(surface.result.pitch_x, surface.result.pitch_y)
            volume = surface.cursor.volume
            info.removed.setText(f"Removed\n{_volume(volume)} mm³")
            if show_difference:
                pitch,totals=self.previous_grid
                prior=totals[at+1]
                delta=volume-prior
                change=(f"{delta:+,.3f}" if abs(delta)>=.0005 else
                        "0" if not delta else "under 0.001")
                info.comparison.setText(f"At ≤ {pitch/1000:g} mm   {_volume(prior, mark='')} mm³\n"
                                        f"Change   {change} mm³")
                note=("Previous grid at this same event. The volume difference is a sampling "
                      "comparison only. It is not an error bound.")
                info.comparison.setToolTip(note)
                info.comparison.setAccessibleDescription(note)
            r=surface.result
            grid=f"{r.columns:,} × {r.rows:,} samples\nPitch ≤ {ceil(resolution*10000)/10000:g} mm"
            remaining=f"{_volume(max(0.,stock.volume-volume), 1)} mm³ remaining"
            info.source.setText("P pins a sample in XY. Shift + arrows move it. "
                                "XZ and YZ follow it. [ and ] jump between stock changes. "
                                "Feed rings show tool diameter. Contact is unknown.")
            if local:
                info.tool.setText(f"Vertical flat cutter\nØ{stock_dimension(stock.diameter)} mm")
                info.tool.setToolTip("Entered diameter. Cutting reach is unknown.")
                info.material.setText(f"{grid}\n{remaining}")
                interpolated = self.local_preview.setup.interpolate_xy
                info.limit.setText("Sampled estimate\nInterpolated XY" if interpolated
                                   else "Sampled estimate · Feeds only")
                status = f"L{self.line:,}   ·   {_volume(volume)} mm³ removed   ·   {remaining}   ·   Feeds only"
                note = "XY arcs follow Create Mill’s interpolation. " if interpolated else ""
                if not volume:
                    note += "No centers lowered through this event. "
                if self.view.point and self.view.point[2] < stock.lo[2]:
                    note += "Tip below the entered floor. Use XY to see its position. "
                info.source.setText(note + info.source.text())
            elif surface.conical:
                tool = (f"Conical cutter\nØ{2*stock.radius:g} mm nominal envelope\n"
                        f"{stock.length:g} mm modeled axial height")
                steps = f"{r.pitch_x:.6g} × {r.pitch_y:.6g} mm"
                info.tool.setText(tool)
                info.tool.setToolTip("Upright ideal cone tapering to the programmed tip. Cutting reach is unassessed.")
                info.material.setText(f"Paired {stock.source.name} project\n{r.columns:,} × {r.rows:,} samples\n"
                                      f"Actual XY steps {steps}\n{remaining}")
                info.limit.setText("Feed-only sampled estimate")
                info.source.setText("G64 blending unmodeled. Dashed rings show the nominal envelope. "
                                    "Some rapid endpoints are below blank top. Actual rapid travel and contact are unknown.")
                basis = (f"Paired {stock.source.name} project   ·   " + tool.replace("\n", "   ·   ")
                         + "   ·   G64 blending unmodeled")
                status = (f"L{self.line:,}   ·   Feed-only sampled estimate   ·   "
                          f"Actual XY steps {steps}   ·   {_volume(volume)} mm³ removed")
            else:
                tool = "Flat" if stock.shape == "cylindrical" else "Ball"
                marker = ("Tool 1 marker" if state.tool == 1 else "Tool 1 not yet selected") if stock.tool_selected else "Sole project tool assumed"
                info.tool.setText(f"{tool}   Ø{2*stock.radius:g} mm")
                info.tool.setToolTip(f"Listed length {stock.length:g} mm. Cutting reach is unassessed.")
                info.material.setText(f"{marker}\n{grid}\n{remaining}")
                info.limit.setText("Nominal · Feeds only")
                status = f"Line {self.line:,}    ·    {volume/stock.volume:.2%} removed    ·    Nominal only"
            if surface.mode=="coverage":
                f = surface.frame
                low,high = f.removed_mm3
                a,b=f.remaining_mm3
                info.material.setText(f"{marker}\n{grid}\nCut Z   {surface.coverage.cut_z:g} mm\n"
                     f"{f.full:,} full cells · {f.boundary:,} uncertain\n"
                     f"{floor(a):,}–{ceil(b):,} mm³ remaining")
                info.removed.setText(f"Removed range\n{floor(low):,}–{ceil(high):,} mm³")
                info.limit.setText("Flat layer · Feeds only")
                info.source.setText("XY only. Orange cells could be partly or fully cut. "
                                    "Click for first possible contact. Only feed moves are included.")
                status = f"Line {self.line:,}    ·    Displayed width   {ceil(high)-floor(low):,} mm³"
            else:
                self._change(r,at,current)
                if surface.conical and current and kind == "rapid":
                    info.change.setText("0 sampled change · Rapid excluded")
                    info.change.show()
                    status += "   ·   Rapid excluded"
        elif self.study.removal and not self._can_sample():
            text = "Stock is bound to the original program. Edited stock is unassessed."
            info.source.setText(f"{text} {info.source.text()}" if nominal else text)
        elif self._can_sample() and not message:
            info.source.setText("Select Stock to inspect material. " + info.source.text())
        info.title.setText(title)
        reason = self.stops.describe_selection()
        if reason:
            status = status + "    ·    " + reason if nominal else reason + "    ·    " + status
        info.motion.setText(detail)
        endpoint = self.view.surface and current and kind in ("rapid", "feed", "arc")
        info.axis_caption.setText("KNOWN AXES" if partial_position is not None else
                                  "ENDPOINT" if endpoint else "LAST POSITION")
        info.coordinates(point, unit)
        info.alert.setText(message)
        info.alert.setVisible(bool(message))
        visit = visit_caption(self.study, self.mode.currentData(), at, self.line)
        self.visit.setText(visit.text)
        self.visit.setToolTip(visit.tooltip)
        self.visit.setAccessibleDescription(visit.text + ". " + visit.detail)
        self.visit.show()
        self.scope.setText(status)
        self.scope.setToolTip(status)
        self.scope.setAccessibleDescription(status)
        self.material_basis.setText(basis)
        self.material_basis.setVisible(bool(basis))
        self._sync_material_strip()
        noun = "Motion" if self.ref_mode else "Event"
        self.position.setText(f"{noun} {at+1:,} / {n:,}" if n else "No assessed events")
        if local:
            basis = self.temporary.text()
        if basis:
            basis += ". "
        description = f"{self.position.text()}. {basis}{status}. {title}."
        if show_range:
            description += " " + info.source.text()
        if attached and selected.arc:
            description += " " + turn + "."
        if point and None not in point:
            description += " " + ", ".join(f"{k} {format_number(v, unit)}" for k, v in zip("XYZ", point)) + f" {unit}."
        elif partial_position is not None:
            description += " " + info.link.text() + ". " + ", ".join(
                field.accessibleName() for field in info.axes) + "."
        if message:
            description += " " + message
        moving=(current and kind in ("rapid","feed","arc") if self.view.surface else last_move>=0)
        self.view.select(last_move, description, moving)
        self.track.setAccessibleDescription(description + self._bind_feed(selected, rank, detail)
                                            + " " + visit.text)
        self._sync_focus()
        self.probe.sync()
        self.rapid_changed.emit()

    def step(self, delta):
        if not self.events:
            return
        if self.problem:
            if self.line >= self.problem.line:
                if delta < 0:
                    self.seek(len(self.events)-1)
                return
            if self.index + delta >= len(self.events):
                self.blocker()
                return
        self.seek(self.index + delta)

    @property
    def feed_clock(self):
        return self._feed_pacing.clock

    @property
    def feed_command(self):
        return self._feed_pacing.token

    @property
    def preparing_pace(self):
        return self._feed_pacing.pending is not None

    def cancel_feed_pace(self):
        return self._feed_pacing.cancel()

    def _rate(self):
        self.timer.setInterval(25 if self.feed_clock else round(1000 / self.pace.currentData()))

    def play(self):
        if self.timer.isActive():
            self.pause()
            return
        if (self.previewing_stock or not self.events
                or self.refining and self.study.mode == "nominal_xyz"):
            return
        self._feed_pacing.changed()
        if self.index+1 >= len(self.events):
            if self.problem and self.line < self.problem.line:
                self.blocker()
                return
            self._move(0)
            if self.index != 0 or (self.stops.playback and self.stops.playback.at(0).reasons):
                return
        if self.feed_clock:
            self._feed_pacing.start(monotonic_ns())
        self._rate()
        self.view.playing = True
        self.timer.start()
        self.metrics_changed.emit()
        self.play_button.setText("Pause")
        self.play_button.setAccessibleName("Pause")
        decorate(self.play_button, "pause", "white")
        self.rapid_changed.emit()

    def pause(self):
        self._feed_pacing.anchor = None
        if self.timer.isActive():
            self.timer.stop()
            self._feed_pacing.changed()
            self.metrics_changed.emit()
            self.view.playing = False
            if self.view.surface:
                self.view.redraw()
            self.play_button.setText("Play")
            self.play_button.setAccessibleName("Play")
            decorate(self.play_button, "play", "white")
            self.rapid_changed.emit()

    def _tick(self):
        if not self.isVisible():
            self.pause()
        elif self.feed_clock:
            self._feed_pacing.tick(monotonic_ns())
        elif self.stops.playback:
            target = self.stops.playback.advance(self.index)
            if target is None:
                self.pause()
            elif target.index is None:
                self.blocker()
            else:
                self._move(target.index)
                if target.reasons:
                    self.pause()
        elif self.index+1 < len(self.events):
            self._move(self.index+1)
        elif self.problem:
            self.blocker()
        else:
            self.pause()

    def hideEvent(self, event):
        self.metrics_changed.emit()
        self.rapids.reset()
        self.pause()
        self._feed_pacing.reset()
        if self.this_feed.isChecked() or self.view.feed_active:
            self._clear_feed()
            self._refresh()
        super().hideEvent(event)
        self.rapid_changed.emit()

    def showEvent(self, event):
        super().showEvent(event)
        self.metrics_changed.emit()
        self.rapid_changed.emit()

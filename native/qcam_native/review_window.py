"""Keep each offline mill session independent of the active design."""
from .qt_compat import Qt, QtGui as G, QtWidgets as W, QShortcut
from .setup_widgets import WorkspaceDialog, action, box, label
from .studio import decorate
from .design import MACHINE, MATERIAL, MILL_LABEL_BREAK, MILL_PATH_BREAK
from . import navigation


class ReviewWindow(WorkspaceDialog):
    def __init__(self,parent,sketch=False):
        super().__init__(parent)
        self.destination = None
        self.setWindowTitle("Plate sketch" if sketch else "Create Mill")
        self.resize(min(1320 if sketch else 1560, parent.width()-24),
                    min(900 if sketch else 1100, parent.height()-24))
        layout = box(self,spacing=0)
        self.bar = bar = W.QWidget()
        bar.setObjectName("workBar" if sketch else "millBar")
        if not sketch:
            # A wide header must not impose its old caption width during a direct shrink.
            bar.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Preferred)
        head = box(bar,True,(15,8,13,8),5)
        self.logo = navigation.brand(head)
        self.mill = None
        if sketch:
            head.addWidget(label("Design   /   Plate sketch","heading"))
            head.addStretch()
        else:
            from .mill_workspace import MillWorkspace
            self.crumb = action("Mill   ⌄",lambda:navigation.switcher(parent,self.crumb,self),
                                "workspace","Switch workspace and keep this mill session")
            head.addWidget(self.crumb)
            head.addSpacing(6)
            self.mill = MillWorkspace(self,head)
            from .code_panel import attach
            attach(self,head,mill=True)
            self.mill.pages.currentChanged.connect(self.review_access.check)
            self.commands = action("",self.search,"commands",
                                   "Find a command   "+navigation.key("Ctrl+K"))
            head.addWidget(decorate(self.commands,"search","#ebf0f7",17))
            self.command_key = QShortcut(G.QKeySequence("Ctrl+K"),self)
            self.command_key.activated.connect(self.search)
            self.mill.pages.currentChanged.connect(self.appearance)
        self.close_button = decorate(action("",self.reject,"line","Close "+self.windowTitle()),
                                     "close","#303847" if sketch else "#e3eefb",16)
        head.addWidget(self.close_button)
        layout.addWidget(bar)
        if not sketch:
            layout.addWidget(self.sharing_band)
        if sketch:
            from .sketch_panel import SketchPanel
            self.panel = SketchPanel(parent.simulation,self)
        else:
            self.panel = self.mill.editor
            self.appearance()
        self.panel.setContentsMargins(6,4,6,5)
        layout.addWidget(self.mill or self.panel,1)

    def appearance(self):
        m = self.mill
        surface = m.pages.currentWidget() in (m.player,m.passes)
        layout = MATERIAL if surface else MACHINE
        navigation.recolor(self.logo,layout.finish)
        self.bar.setStyleSheet(layout.style("""
            QWidget#millBar{background:$header;border-bottom:1px solid #414951}
            QWidget#millBar QLabel{color:#fafcfe}
            QWidget#millBar QLabel#wordmark{font-size:20px;font-weight:750;letter-spacing:1px}
            QWidget#millBar QLabel#breadcrumb{color:#d1d8df;font-size:13px}
            QWidget#millBar QPushButton{color:#f3f5f6;padding:0 8px;min-height:33px;
                border:1px solid transparent;border-radius:5px;background:transparent}
            QWidget#millBar QPushButton#workspace{font-size:15px;font-weight:600;
                border-bottom:2px solid $indicator;background:$headerActive}
            QWidget#millBar QPushButton#commands{border:1px solid #69777e}
            QWidget#millBar QPushButton:checked{font-weight:600;color:$indicator;background:$headerActive}
            QWidget#millBar QPushButton:hover:!checked{background:#39474d}
            QWidget#millBar QPushButton:disabled{color:#a0adb6}
            QWidget#millBar QPushButton:focus{border:1px solid $indicator}
        """))
        self.compact()

    def resizeEvent(self,event):
        super().resizeEvent(event)
        if getattr(self,"mill",None):
            self.compact()

    def compact(self):
        labels = self.width() >= MILL_LABEL_BREAK
        self.code_button.setText("Code" if labels else "")
        self.commands.setText("Commands    "+navigation.key("Ctrl+K") if labels else "")
        self.close_button.setText("Close" if labels else "")
        self.mill.review.setText("Path review" if self.width()>=MILL_PATH_BREAK else "Path")

    def actions_here(self):
        from .code_panel import actions
        for title, button, area in actions(self):
            if button.isVisibleTo(self) and button.isEnabled():
                yield title, button, area
        m = self.mill
        p,e,d,r,h = m.player,m.editor,m.machines,m.rigs,m.holding
        if p.rapid_token is not None and p.compare_rapid.isEnabled() and p.compare_rapid.isVisibleTo(self):
            yield "Compare rapid…", p.compare_rapid, "Stock"
        if (p.rapids.token is not None and p.rapids.button.isEnabled()
                and p.rapids.button.isVisibleTo(self)):
            yield p.rapids.command_title, p.rapids.button, "Stock"
        if (p.metrics_token is not None and p.path_metrics.isEnabled()
                and p.path_metrics.isVisibleTo(self)):
            yield "Path metrics…", p.path_metrics, "Path"
        if p.feed_pace.isEnabled() and p.feed_pace.isVisibleTo(self):
            yield p.feed_pace.accessibleName(), p.feed_pace, "Path"
        for tab in (p.event_tab, p.source_tab):
            if tab.isEnabled() and tab.isVisibleTo(self) and not tab.isChecked():
                yield tab.accessibleName(), tab, "Path"
        if m.range_binding() is not None:
            for name, button in (("Depth range", p.depth_range), ("Cancel range", p.cancel_range)):
                if button.isEnabled() and button.isVisibleTo(self):
                    yield name, button, "Stock"
        groups = [
            ("Mill",(m.files.button,m.files.cancel_open,m.examples.button,m.program,m.review,m.machine_button,m.fixture_button)),
            ("Program",(e.open_button,e.find_button,e.producer_button,e.apply_button,e.revert_button,
                        e.undo_button,e.redo_button,e.digest_button,e.next_change,e.previous_change,m.scope_button,m.stop)),
            ("Path",(p.left_button,p.side_button,p.edit_button,p.layer_button,p.focus_motion,p.finer,p.overlay,p.compare_passes,
                     p.evidence_button,p.retry,p.issue,p.last_valid,p.delta,p.other_difference,p.start,p.prev,p.play_button,p.next,
                     *p.stops.widgets,*p.display.buttons.values())),
            ("Sample",(p.probe.clear,*p.probe.buttons.values())),
            ("Passes",(m.passes.return_button,m.passes.prev,m.passes.next,
                       *m.passes.layers,m.passes.open,m.passes.focus_motion,m.passes.fit)),
            ("Records",(p.landmarks.previous,p.landmarks.next,p.landmarks.isolate,p.landmarks.partner)),
            ("Stock",(p.local_stock,p.cancel_preview,p.dismiss_stock,p.this_feed,*p.changes.values())),
            ("Camera",tuple(p.cameras.values())),
            ("Machines",(d.only,d.models,d.load,d.pin,d.reset)),
            ("Machine camera",tuple(d.cameras.values())),
            ("Assembly",(r.isolate,r.catalog,r.details,r.load,r.reset,r.view._xray)),
            ("Assembly camera",(*r.view.cameras.values(),r.view._fit)),
            ("Fixture camera",(h.view._fit,h.view._xray,h.view._focus)),
            ("Fixture",(h.load,h.cancel_button,h.reset,h.undo,h.isolate,h.declare,h.zero,h.apply))]
        for area,buttons in groups:
            for b in buttons:
                if b.isEnabled() and b.isVisibleTo(self):
                    name = b.text() if len(b.text())>1 else b.accessibleName()
                    if b is m.files.button and name == "File":
                        name = "File · Open or save review or stock project"
                    if b is m.scope_button:
                        name = "Profile scope…"
                    if b is m.review:
                        name = "Path review"  # Keep the same search term when the control reads Path.
                    if name:
                        yield name,b,area

    def search(self):
        if W.QApplication.activeModalWidget() not in (None,self):
            return
        player = self.mill.player
        player.pause()
        rapid = player.rapid_token
        review = player.rapids.token
        metrics = player.metrics_token
        feed_command = player.feed_command
        scope_token = self.mill.scope_token
        change_token = player.change_token
        depth_range = self.mill.range_binding()
        refinement = self.mill.refinement_binding()
        dialog = navigation.CommandDialog(self,list(self.actions_here()))
        try:
            if dialog.exec() and dialog.selected in self.actions_here():
                button = dialog.selected[1]
                if button is player.compare_rapid and (rapid is None or rapid is not player.rapid_token):
                    return
                if button is player.rapids.button and (review is None or review is not player.rapids.token):
                    return
                if button is player.path_metrics and (metrics is None or metrics is not player.metrics_token):
                    return
                if button in (player.delta, player.other_difference) and change_token is not player.change_token:
                    return
                if button is self.mill.scope_button and scope_token is not self.mill.scope_token:
                    return
                if button is player.feed_pace and feed_command is not player.feed_command:
                    return
                if button is player.finer and (refinement is None or refinement is not self.mill.refinement_binding()):
                    return
                if button is player.depth_range or button is player.cancel_range:
                    if depth_range is None or depth_range is not self.mill.range_binding():
                        return
                button.click()
        finally:
            dialog.deleteLater()

    def park(self,code):
        """Suspend in memory. The explicit close action still goes through discard checks."""
        m = self.mill
        if not m or code not in ("setup","cam","catalog","review"):
            return
        m.player.pause()
        m.cancel_depth_range(restore_focus=False)
        m.cancel_stock_preview(restore_focus=False)
        self.destination=code
        super().done(W.QDialog.Accepted)

    def confirm_close(self):
        if self.mill:
            self.mill.player.pause()
        retained = self.mill and self.mill.files.drafts.retained()
        protected = retained and not self.panel._pending() and not self.panel.unsaved_declaration()
        uncertain = self.mill and self.mill.files.drafts.entry and not retained
        if self.panel.dirty() and not protected or uncertain:
            prompt = ("Applied changes remain in the local draft. Discard any unprotected changes and close?"
                      if retained else "Discard unsaved changes in this window and close?")
            if uncertain:
                prompt = "The local draft is missing, changed or unconfirmed. Close without protecting this copy?"
            if not self.isVisible():
                prompt="Virtual Mill is paused with changes. "+prompt
            choice = W.QMessageBox.question(
                self if self.isVisible() else self.parentWidget(),"Discard changes?",prompt,
                W.QMessageBox.Discard | W.QMessageBox.Cancel,W.QMessageBox.Cancel)
            if choice!=W.QMessageBox.Discard:
                return False
        if self.mill:
            self.mill.cancel()
            self.mill.holding.cancel()
        return True

    def keyPressEvent(self,event):
        if event.key()==Qt.Key_Escape and not event.modifiers():
            if self.mill and self.mill.player.cancel_feed_pace():
                event.accept()
                return
            if self.mill and self.mill.cancel_depth_range():
                event.accept()
                return
            if self.mill and self.mill.cancel_stock_preview():
                event.accept()
                return
            if not self.mill and self.panel._pending():
                self.panel.cancel()
                event.accept()
                return
        super().keyPressEvent(event)

    def done(self,code):
        if self.confirm_close():
            super().done(code)

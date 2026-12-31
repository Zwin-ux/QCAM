"""Native workspace for local STEP documents, reviews and inventory."""
from dataclasses import replace
from hashlib import sha256
import os
from pathlib import Path
import sys
from threading import Event, Thread

from . import picker
from .brief_panel import BriefPanel
from .home import Home
from . import hole_table, navigation, plane_panel
from .catalog_panel import CatalogPanel
from qcam_core import review_brief as brief, inspection
from .inspection_controls import InspectionTools, Preview, DocumentDialog
from .qt_compat import Qt, QtCore as C, QtGui as G, QtWidgets as W, Signal, QShortcut
from .setup_widgets import (BASE, ReferenceDialog, SetupView, action, box,
                            edit, geometry_icon, group, label, rule)
from qcam_core import setup_project as core, part, solid_overlap, structure


class MainWindow(W.QMainWindow):
    completed = Signal(int,object)

    def __init__(self, *, reader_python=None, reader_issue=None, recovery=None):
        super().__init__()
        hints=W.QApplication.styleHints()
        if sys.platform=="darwin" and hasattr(hints,"setColorScheme"):
            hints.setColorScheme(Qt.ColorScheme.Light)
        self.pin=self.saved_pin=None
        self.reader=reader_python
        self.reader_issue=reader_issue
        self.recovery=recovery
        self.shelf=recovery.shelf if recovery else None
        self.retained_saves={}
        self.recovery_issue=False
        self.review_session=False
        self.restoring=False
        self.stock=self.saved_stock=None
        self.brief_active=False
        self.doc=self.saved=self.path=self.file_digest=None
        self._setup_source=None
        self.origin_doc=None
        self.origin_label=""
        self.ticket=0
        self.review_epoch=0
        self.publication=None
        self.setup_inspector_open=True
        self.job=self.result=None
        self.generation=0
        self.items={}
        self.history=[]
        self.redo_history=[]
        self.baseline={}
        self.shortkeys=[]
        self.completed.connect(self._finish,Qt.QueuedConnection)
        from .studio import workspace_style
        self.setStyleSheet(workspace_style())
        self.setMinimumSize(960,620)
        self.setAcceptDrops(True)
        self.resize(1280,780)
        base=W.QWidget()
        base.setObjectName("paper")
        self.setCentralWidget(base)
        col=box(base,spacing=0)
        from .desk import ReviewDesk
        self.mode="setup"
        self.parked_mill=None
        self.desk=ReviewDesk(reader_python,self.choose_open,self.use_review_part)
        col = navigation.navigation(self, col)
        self.alert=label("","message",True)
        self.alert.setMinimumHeight(32)
        self.alert.hide()
        col.addWidget(self.alert)
        self.recovery_bar=W.QWidget()
        line=box(self.recovery_bar,True,margins=(16,6,16,6))
        self.destination=label()
        self.destination.setSizePolicy(W.QSizePolicy.Ignored,W.QSizePolicy.Preferred)
        self.destination.setTextInteractionFlags(Qt.TextSelectableByMouse)
        line.addWidget(self.destination,1)
        self.recover=action("Keep local draft…",self.keep_recovery,"line",
                            "Save the review and pending destination in a private recovery file")
        self.verify_button=action("Check destination",self.check_destination,"main")
        line.addWidget(self.recover)
        line.addWidget(self.verify_button)
        col.addWidget(self.recovery_bar)
        self.pages=W.QStackedWidget()
        col.addWidget(self.pages,1)
        from .simulation import Simulation
        self.simulation = Simulation(self)
        self._home()
        self.pages.setCurrentWidget(self.home)
        self.pages.currentChanged.connect(self.review_access.stop)
        self.simulation.scenes.currentChanged.connect(self.review_access.check)
        self._editor()
        self.pages.addWidget(self.desk)
        self.catalog=CatalogPanel(self)
        self.pages.addWidget(self.catalog)
        self.catalog.changed.connect(self._state)
        self._footer(col)
        self._cleanup_status()
        self.desk.updated.connect(self._state)
        for key, handler in (("Ctrl+O",self.choose_open),("Ctrl+S",self.save_active),
                ("Ctrl+Shift+S",lambda:self.save_active(True)),("Ctrl+1",self.design_workspace),
                ("Ctrl+2",lambda:self.switch("review")),("Ctrl+3",lambda:self.switch("catalog")),
                ("Ctrl+6",self.cam_button.click),("Ctrl+4",self.mill_button.click),("Ctrl+5",self.sketch_button.click),
                ("Ctrl+7",self.plate_button.click),("Ctrl+8",self.browse_geometry),
                ("Ctrl+F",self.find_in_context),
                ("Ctrl+Shift+K",lambda:self.desk.open_context() if self.mode=="review" else None),
                ("Escape",self.escape)):
            shortcut=QShortcut(G.QKeySequence(key),self)
            shortcut.activated.connect(handler)
            self.shortkeys.append(shortcut)
        self.catalog_keys=[]
        for key,handler in (("Ctrl+N",self.catalog.begin_new), ("Ctrl+D",self.catalog.begin_duplicate),
                            ("Ctrl+E",self.catalog.begin_edit)):
            shortcut=QShortcut(G.QKeySequence(key),self)
            shortcut.activated.connect(handler)
            self.catalog_keys.append(shortcut)
        self.setup_keys=[]
        for key, handler in (("Ctrl+N",self.new),("Ctrl+Z",self.undo),("Ctrl+Shift+Z",self.redo),
                             ("Ctrl+Alt+I",self.inspector_button.click)):
            shortcut=QShortcut(G.QKeySequence(key),self)
            shortcut.activated.connect(handler)
            self.setup_keys.append(shortcut)
        self._state()

    def design_workspace(self):
        if (self.simulation.active and self.mode == "setup" and not self.job
                and not self.publication and not W.QApplication.activeModalWidget()):
            self.simulation.leave()
        else:
            self.switch("setup")

    def can_resume(self):
        sim=self.simulation
        return bool(self.doc and self.mode=="setup" and self.brief_active and
                    not self.job and not self.publication and not self.tools.pair.active and
                    not self.doc.components and not self.doc.fixture and sim.study and
                    sim.source is self.doc.primary and sim.library is sim.study.library)

    def route(self,code):
        """Revalidate a workspace choice after the menu or modal has returned."""
        if W.QApplication.activeModalWidget() or self.job or self.publication or self.desk.busy:
            return
        if code=="cam":
            if self.can_resume() and not self.simulation.active:
                self.simulation.start()
        elif code=="mill":
            self.open_mill()
        elif code=="setup":
            self.design_workspace()
        elif code in ("catalog","review"):
            self.switch(code)

    def _enter_study(self,control):
        if (not control.isVisible() or not control.isEnabled() or W.QApplication.activeModalWidget()
                or self.job or self.publication):
            return False
        if self.simulation.active:
            return True
        if not self.can_resume() or not self.simulation.start():
            self._state()
            return False
        return True

    def browse_geometry(self):
        from .region_panel import RegionDialog
        sim = self.simulation
        if (self.mode!="setup" or self.job or self.publication or not self.doc
                or not sim.active or not sim.study or not sim.region_summary
                or sim.source is not self.doc.primary or W.QApplication.activeModalWidget()):
            return
        sim.pause()
        sim.link.stop()
        try:
            dialog = RegionDialog(self,sim.source)
        except ValueError as exc:
            self.message(str(exc))
            return
        try:
            dialog.exec()
        finally:
            dialog.deleteLater()

    def browse_features(self):
        from .feature_browser import FeatureBrowser
        sim = self.simulation
        if not self._enter_study(self.cam_button) or not sim.study:
            return
        if not sim.study.choices:
            self.browse_geometry()
            return
        sim.pause()
        sim.link.stop()
        study, source = sim.study, sim.source
        dialog = FeatureBrowser(sim)
        try:
            if (dialog.exec() and sim.active and sim.study is study and sim.source is source
                    and not self.job and not self.publication and type(dialog.selection) is int
                    and 0 <= dialog.selection < len(study.choices)):
                sim.show_scene(1)
                sim.jump(dialog.selection)
                sim.view.reveal_selection()
                sim.view.setFocus()
        finally:
            dialog.deleteLater()

    def open_mill(self):
        self._working_copy(self.mill_button)

    def open_sketch(self):
        if self._enter_study(self.sketch_button):
            self._working_copy(self.sketch_button)

    def open_plate(self, *, slot_offer=None):
        if not self._enter_study(self.plate_button):
            return
        from .plate_panel import PlateDialog
        self.simulation.pause()
        self.simulation.link.stop()
        try:
            dialog = PlateDialog(self.simulation, slot_offer=slot_offer)
        except ValueError as exc:
            self.message(str(exc))
            return
        dialog.exec()
        dialog.deleteLater()

    def _working_copy(self,button):
        if not button.isVisible() or not button.isEnabled() or W.QApplication.activeModalWidget():
            return
        from .review_window import ReviewWindow
        self.review_access.stop()
        self.simulation.pause()
        self.simulation.link.stop()
        if button is self.mill_button and self.parked_mill is not None:
            dialog,self.parked_mill=self.parked_mill,None
            self._state()
            return self.run_review_window(dialog)
        try:
            dialog=ReviewWindow(self,button is self.sketch_button)
        except ValueError:
            self.message("Reopen the current plate and verify its geometry before sketching.")
            return
        self.run_review_window(dialog)

    def run_review_window(self,dialog):
        dialog.destination=None
        dialog.exec()
        if dialog.destination:
            self.parked_mill=dialog
            self._state()
            self.route(dialog.destination)
        else:
            dialog.deleteLater()

    def _home(self):
        self.home=Home(self)
        self.pages.addWidget(self.home)

    def _editor(self):
        self.editor=W.QWidget()
        self.pages.addWidget(self.editor)
        row=box(self.editor,True,spacing=0)
        left=W.QWidget()
        left.setObjectName("sidebar")
        left.setFixedWidth(214)
        pane=box(left,False,(10,14,8,11),10)
        name=label("Project","heading")
        name.setMargin(5)
        pane.addWidget(name)
        self.tree=W.QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setIndentation(10)
        self.tree.setAccessibleName("Parts, features and faces")
        self.tree.setUniformRowHeights(True)
        self.tree.setTextElideMode(Qt.ElideMiddle)
        self.tree.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.tree.currentItemChanged.connect(self._tree_changed)
        pane.addWidget(self.tree,1)
        self.add=action("Add fixture…",self.choose_fixture,"line")
        self.remove=action("Remove fixture",self.remove_fixture)
        self.review_primary=action("Review part",self.review_part,"line",
                                "Open the primary STEP and its selection in Review")
        self.brief_button=action("Review brief",lambda:self.show_brief(True),"line")
        pane.addWidget(self.brief_button)
        pane.addWidget(self.review_primary)
        pane.addWidget(self.add)
        pane.addWidget(self.remove)
        self.sidebar=left
        self.left_rule=rule(True)
        row.addWidget(left)
        row.addWidget(self.left_rule)
        canvas=W.QWidget()
        canvas.setObjectName("canvas")
        center=box(canvas,spacing=0)
        toggle=box(horizontal=True,margins=(10,7,10,2),spacing=2)
        self.model=action("3D model",lambda:self.change_view("model"))
        self.drawing=action("Drawing",lambda:self.change_view("drawing"))
        self.views=group([self.model,self.drawing])
        toggle.addWidget(self.model)
        toggle.addWidget(self.drawing)
        toggle.addStretch()
        toggle.addWidget(self.history_button)
        toggle.addWidget(self.redo_button)
        toggle.addStretch()
        self.unit_mm=action("mm",lambda:self.change_units("mm"),tip="Display millimeters")
        self.unit_in=action("in",lambda:self.change_units("in"),tip="Display inches")
        self.unit_group=group([self.unit_mm,self.unit_in])
        toggle.addWidget(self.unit_mm)
        toggle.addWidget(self.unit_in)
        self.view_tools=W.QWidget()
        self.view_tools.setLayout(toggle)
        center.addWidget(self.view_tools)
        self.tools=InspectionTools(self)
        center.addWidget(self.tools)
        self.viewport=SetupView()
        self.viewport.facePicked.connect(self._pick)
        self.viewport.instancePicked.connect(self._pick_fixture)
        center.addWidget(self.viewport,1)
        row.addWidget(canvas,1)
        self.inspector=W.QWidget()
        self.inspector.setFixedWidth(288)
        row.addWidget(self.inspector)
        self._inspector()
        self.brief=BriefPanel(self)
        row.addWidget(self.brief)
        self.brief.hide()

    def _inspector(self):
        outer=box(self.inspector,True,spacing=0)
        outer.addWidget(rule(True))
        scroll=W.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        outer.addWidget(scroll)
        page=W.QWidget()
        page.setObjectName("paper")
        scroll.setWidget(page)
        col=box(page,False,(15,15,15,12),8)
        self.subject=label("","heading")
        self.subject.setSizePolicy(W.QSizePolicy.Ignored,W.QSizePolicy.Preferred)
        self.source=label("","muted",True)
        self.info=label("","",True)
        self.info.setTextInteractionFlags(Qt.TextSelectableByMouse)
        for w in (self.subject,self.source,self.info):
            col.addWidget(w)
        col.addWidget(rule())
        self.title_edit=edit("Project name")
        self.material=edit("Material label",64)
        self.material.setPlaceholderText("Optional")
        for field,title in ((self.title_edit,"Project"),(self.material,"Material")):
            line=box(horizontal=True)
            tag=label(title,"muted")
            tag.setFixedWidth(58)
            tag.setBuddy(field)
            line.addWidget(tag)
            line.addWidget(field,1)
            col.addLayout(line)
        self.datum_label=label("Datum","heading")
        col.addWidget(self.datum_label)
        self.datum=self._axes(col,"Datum")
        controls=box(horizontal=True,spacing=1)
        self.use_center=action("Use selection",self.use_selection,"line",
                               "Use center of selected bounds as the virtual datum")
        self.origin=action("Origin",lambda:self.edit_datum((0.,0.,0.)))
        controls.addWidget(self.use_center)
        controls.addWidget(self.origin)
        controls.addStretch()
        col.addLayout(controls)
        self.pose_panel=W.QWidget()
        place=box(self.pose_panel)
        place.addWidget(rule())
        self.place_label=label("Fixture center","heading")
        place.addWidget(self.place_label)
        self.center=self._axes(place,"Fixture center")
        turn=box(horizontal=True)
        self.angle=edit("Fixture rotation about Z in degrees",18)
        self.angle.setMaximumWidth(94)
        turn.addWidget(label("Z rotation · °","muted"))
        turn.addWidget(self.angle,1)
        turn.addStretch()
        place.addLayout(turn)
        col.addWidget(self.pose_panel)
        self.edits=[self.title_edit,self.material,*self.datum,*self.center,self.angle]
        for field in self.edits:
            field.textChanged.connect(self._edited)
            field.returnPressed.connect(self.apply)
        self.draft_bar=W.QWidget()
        buttons=box(self.draft_bar,True)
        buttons.addWidget(action("Revert",self.revert,"line"))
        self.apply_button=action("Apply changes",self.apply,"main")
        buttons.addWidget(self.apply_button)
        col.addWidget(self.draft_bar)
        col.addStretch()
        self.check_area=W.QWidget()
        line=box(self.check_area)
        line.addWidget(rule())
        self.verdict=label("","result",True)
        self.verdict.setAccessibleName("Static pair result")
        self.check=action("Check solids",self.assess,"line")
        line.addWidget(self.verdict)
        line.addWidget(self.check)
        col.addWidget(self.check_area)
        col.addWidget(label("Virtual setup · STEP coordinates","muted"))

    def _axes(self,col,name):
        grid=W.QGridLayout()
        grid.setContentsMargins(0,0,0,0)
        grid.setHorizontalSpacing(5)
        grid.setVerticalSpacing(3)
        fields=[]
        for i,axis in enumerate("XYZ"):
            field=edit(name+" "+axis,19)
            field.setStyleSheet("QLineEdit {font-size:12px; padding:0 3px;}")
            tag=label(axis,"muted")
            tag.setBuddy(field)
            grid.addWidget(tag,0,i)
            grid.addWidget(field,1,i)
            grid.setColumnStretch(i,1)
            fields.append(field)
        col.addLayout(grid)
        return fields

    def _footer(self,col):
        foot=W.QWidget()
        foot.setObjectName("statusBar")
        col.addWidget(foot)
        row=box(foot,True,margins=(15,4,12,4))
        self.status=label("","muted")
        self.status.setSizePolicy(W.QSizePolicy.Ignored,W.QSizePolicy.Preferred)
        row.addWidget(self.status,1)
        self.cleanup_button=action("Retry cleanup",self.retry_cleanup,"line")
        row.addWidget(self.cleanup_button)
        self.discard_button=action("Discard draft…",self.discard_draft,
                                   tip="Discard only the current local draft")
        row.addWidget(self.discard_button)
        self.sources_button=action("Sources",self.sources,tip="Source files and applied changes")
        row.addWidget(self.sources_button)
        self.reference=action("Compatibility   ·   E0",self.compatibility,
                              tip="Compatibility and reference details")
        self.reference.setObjectName("evidence")
        self.reference.setAccessibleName(self.reference.text())
        row.addWidget(self.reference)

    def sources(self):
        from .source_details import SourcesDialog
        if self.mode=="setup" and self.doc and not self.job:
            dialog=SourcesDialog(self)
            dialog.exec()
            dialog.deleteLater()

    def compatibility(self):
        self.simulation.pause()
        ReferenceDialog(self).exec()

    def message(self,txt=""):
        self.alert.setText(txt)
        self.alert.setVisible(bool(txt))

    @property
    def draft(self):
        return bool(self.doc and any(e.text()!=s for e,s in self.baseline.items()))

    @property
    def local_copy(self):
        return bool(self.recovery and self.recovery.identity is not None and not self.restoring)

    @property
    def dirty(self):
        return bool(self.doc and (self.draft or self.saved!=self.doc or self.stock!=self.saved_stock
                    or self.pin!=self.saved_pin or self.publication or self.local_copy or self.recovery_issue))

    def _state(self):
        setup=self.mode=="setup"
        self.nav[self.mode].setChecked(True)
        locked=self.publication is not None
        for shortcut in self.setup_keys:
            new=shortcut.key()==G.QKeySequence("Ctrl+N")
            allowed=not locked or bool(new and self.shelf and self.local_copy)
            shortcut.setEnabled(setup and allowed and
                (not self.brief_active or new or shortcut.key()==G.QKeySequence("Ctrl+Alt+I")))
        for b in self.nav.values():
            b.setEnabled(not locked and not self.job and not self.desk.part_busy)
        catalog=self.mode=="catalog"
        for shortcut in self.catalog_keys:
            shortcut.setEnabled(catalog)
        self.desk.tools.setVisible(not setup and not catalog)
        loaded=bool(self.doc) and setup
        self.reference.setVisible(loaded or self.mode=="review")
        self.code_button.setVisible(setup)
        self.code_button.setEnabled(not (self.job or locked or self.desk.busy))
        self.review_access.check()
        busy=bool(self.job)
        draft=self.draft
        for b in (self.save_button,self.save_as_button,self.inspector_button,
                  self.history_button,self.redo_button):
            b.setVisible(loaded and not busy and not self.brief_active)
        self.new_button.setVisible(loaded and not busy)
        aside=bool(self.shelf and self.local_copy)
        self.new_button.setText("Set aside" if aside else "New")
        self.new_button.setAccessibleName(self.new_button.text())
        self.new_button.setToolTip("Keep this draft and return to Home" if aside else "New workspace")
        self.discard_button.setVisible(loaded and not busy and aside)
        self.edit_setup.setVisible(loaded and self.brief_active and not self.doc.components and not busy and not locked)
        sim=self.simulation.active
        self.mill_button.setEnabled(not (busy or locked or self.desk.busy))
        resumed = self.parked_mill is not None
        self.mill_button.setText("Resume" if resumed else "Mill")
        name = "Resume Virtual Mill" if resumed else "Virtual Mill program review"
        self.mill_button.setAccessibleName(name)
        self.mill_button.setToolTip(name+"   "+navigation.key("Ctrl+4"))
        stock=self.simulation.stock
        ready=loaded and (sim or self.can_resume()) and not busy and not locked
        self.cam_button.setVisible(bool(ready
            and self.simulation.study and (self.simulation.study.choices or self.simulation.region_summary)))
        if sim and not self.cam_button.isHidden():
            self.cam_button.setChecked(True)
        self.sketch_button.setVisible(bool(ready
            and self.simulation.study and stock and stock.available))
        self.plate_button.setVisible(not self.sketch_button.isHidden() and self.mode == "setup")
        self.sim_button.setVisible(loaded and self.brief_active and not busy and not locked
            and not self.doc.components and not self.doc.fixture and not self.tools.pair.active)
        self.sim_button.setText("Inspect" if sim else "Simulate")
        if self.sim_button.property("inspect")!=sim:
            self.sim_button.setProperty("inspect",sim)
            navigation.decorate(self.sim_button,"inspect" if sim else "play","#ffffff",16)
        self.sim_button.setAccessibleName(self.sim_button.text())
        self.simulation.panel.setVisible(self.inspector_button.isChecked())
        self.simulation.setEnabled(not busy and not locked)
        self.brief.from_here.setEnabled(not self.tools.pair.active and not busy and not locked)
        if sim:
            self.edit_setup.hide()
            if busy:
                self.simulation.pause()
        self.brief_button.setEnabled(not draft)
        self.review_primary.setEnabled(not draft and not busy and not locked)
        self.inspector_button.setVisible(loaded and not busy)
        self.brief.setVisible(self.brief_active and self.inspector_button.isChecked())
        self.tools.setVisible(self.brief_active)
        hole_table.sync(self)
        plane_panel.sync(self)
        navigation.sync_openings(self)
        self.recovery_bar.setVisible(locked)
        if locked:
            pending=self.publication
            self.destination.setText(self.destination.fontMetrics().elidedText(
                str(pending.path),Qt.ElideMiddle,max(180,self.width()-432)))
            self.destination.setToolTip("Pending file  "+str(pending.path)+"\nSHA-256  "+pending.digest)
            self.destination.setAccessibleName("Pending destination "+str(pending.path))
        self.brief.save.setVisible(not locked)
        evidence = ("Haas VF-2SS reference   ·   Unverified" if sim else
                    "Source unverified   ·   E0" if self.brief_active and loaded else "Compatibility   ·   E0")
        if self.reference.text() != evidence:
            self.reference.setText(evidence)
            self.reference.setAccessibleName(evidence)
            # Fit the changing reference before the first frame after a STEP drop.
            self.reference.parentWidget().layout().activate()
        self.sidebar.setVisible(not self.brief_active)
        self.left_rule.setVisible(not self.brief_active)
        self.view_tools.setVisible(not self.brief_active)
        self.inspector.setVisible(not self.brief_active and self.inspector_button.isChecked())
        self.open_button.setVisible(loaded and not busy and not locked)
        self.sources_button.setVisible(loaded and not busy and not sim)
        self.home.setEnabled(not busy)
        self.cancel_button.setVisible(busy)
        self.editor.setEnabled(not busy and not locked)
        self.history_button.setEnabled(bool(self.history) and not draft)
        self.redo_button.setEnabled(bool(self.redo_history) and not draft)
        self.draft_bar.setVisible(draft)
        self.check.setEnabled(not draft and not busy)
        self.save_button.setEnabled(self.dirty or not self.path)
        self.inspector_button.setEnabled(not draft and not locked)
        self.tree.setEnabled(not draft)
        self.viewport.setEnabled(not draft)
        for b in (self.model,self.drawing,self.unit_mm,self.unit_in,self.add,self.remove,
                  self.use_center,self.origin):
            b.setEnabled(not draft)
        if catalog:
            panel=self.catalog
            panel.update_link()
            title=panel.path.name if panel.path else ("Untitled catalog" if panel.operation else "")
            self._title(title+("  ·  Edited" if panel.dirty else ""),
                        "Unsaved item" if panel.dirty else "Local catalog    ·    "+panel.path.name if panel.path else "Local catalog")
            return
        if not setup:
            desk=self.desk
            title=desk.part_panel.title if desk.reviewing_part else ""
            note="Part review   ·   STEP, CSV, DXF and review folders"
            if desk.reviewing_part and self.doc:
                same=desk.same_primary(self.doc)
                note=("Same primary as Workspace" if same else "Different part from Workspace")+"    ·    "+note
            self._title(title,note)
            return
        title=self.doc.title if loaded else ""
        tag="  ·  Edited" if self.dirty else ""
        if busy:
            note=self.job[0]
        elif draft:
            note="Draft · View shows the applied setup. Apply or revert your edits."
        elif loaded:
            note=("Edited" if self.dirty else "Saved" if self.path else "Imported") + "    ·    " + self.doc.primary.name
            if self.doc.fixture:
                note+="    +    "+self.doc.fixture.name
        else:
            note="Ready" if self.reader else "Inventory available offline"
        if self.brief_active and loaded and not busy:
            status="Edited   ·   " if self.dirty else "Saved   ·   " if self.path else ""
            note=status+self.doc.primary.name+"    ·    STEP "+self.doc.primary.key[5:17]+"    ·    "+self.doc.primary.unit
            self.brief.save.setText("Save new revision…" if self.receipt_path else "Save review…")
            self.brief.save.setAccessibleName(self.brief.save.text())
        if loaded and not busy:
            if self.recovery_issue:
                note="Latest changes unprotected   ·   Check local storage before closing"
            elif not draft and self.local_copy:
                state="Save unconfirmed" if locked else "Local draft"
                note=state+"   ·   "+self.doc.primary.name+"   ·   "+self.doc.primary.unit
        if sim and self.simulation.study and not busy and not self.recovery_issue and not self.local_copy:
            note=self.doc.primary.name+"    ·    Nominal geometry    ·    mm"
        self._title(title+tag,note)
        if loaded and self.local_copy and self.recovery.attempt and not locked:
            self.status.setToolTip(note+"\nPrevious destination   "+str(self.recovery.attempt.path))
        self._verdict()

    def _title(self,title,note):
        context = {"setup":"Design", "review":"Reviews", "catalog":"Inventory"}[self.mode]
        self.crumb.setText(("CAM" if self.simulation.active else context)+"   ⌄")
        self.crumb.setEnabled(not self.job and not self.publication and not self.desk.busy)
        self.separator.setVisible(bool(title))
        self.caption.setText(self.caption.fontMetrics().elidedText(title,Qt.ElideMiddle,max(80,self.width()-800)))
        self.caption.setToolTip(title)
        self.status.setText(self.status.fontMetrics().elidedText(note,Qt.ElideMiddle,max(250,self.width()-395)))
        self.status.setToolTip(note)
        self.setWindowTitle("Create · "+(title or self.mode.capitalize()))

    def find_in_context(self):
        if self.mode=="catalog":
            self.catalog.find()
        elif self.mode=="setup" and self.brief_active and self.doc and self.doc.components and not (
                self.job or self.publication):
            if not self.inspector_button.isChecked():
                self.inspector_button.click()
            if self.brief.page!="summary":
                self.brief.summary()
            self.brief.browser.query.setFocus(Qt.ShortcutFocusReason)
            self.brief.browser.query.selectAll()

    def switch(self,mode):
        # Mode changes preserve independent unsaved state. Only explicit transfers replace a part.
        if mode=="review" and not self.reader:
            return False
        if self.publication or mode not in self.nav or self.job or self.desk.busy or W.QApplication.activeModalWidget():
            self._state()
            return False
        if mode==self.mode:
            self._state()
            return True
        if mode=="review" and self.doc and not self.doc.components and not self.desk.part_panel.review and not self.draft:
            return self.review_part()
        return self._activate(mode)

    def _activate(self,mode):
        if mode!="setup" and not self.tools.pair.confirm_transition():
            return False
        if self.mode=="review" and mode!="review":
            self.desk.suspend()
        self.mode=mode
        self.message()
        if mode=="setup":
            self.pages.setCurrentWidget(self.editor if self.doc else self.home)
            target=self.viewport if self.doc else None
            if self.draft:
                target=next(e for e,s in self.baseline.items() if e.text()!=s)
        elif mode=="catalog":
            self.pages.setCurrentWidget(self.catalog)
            target=self.catalog.focus_here()
        else:
            self.desk._set_page()
            self.pages.setCurrentWidget(self.desk)
            if self.desk.reviewing_part:
                target=self.desk.part_panel.review.viewport
            else:
                target=self.desk.pages.currentWidget().findChild(W.QPushButton)
        self._state()
        if target:
            target.setFocus()
        elif mode=="setup" and not self.doc:
            self.home.focus_start()
        return True

    def review_part(self):
        if self.job or self.draft or not self.doc or self.doc.components or self.desk.busy:
            self._state()
            return False
        if not self.tools.pair.confirm_transition():
            return False
        try:
            if self.desk.review_setup(self.doc):
                return self._activate("review")
        except (ValueError,KeyError,TypeError):
            self.message("Part could not be transferred. Previous review retained.")
        self._state()
        return False

    def use_review_part(self):
        if self.desk.busy or self.job or not self.desk.reviewing_part or self.mode!="review":
            return False
        panel=self.desk.part_panel
        try:
            body=panel.setup_primary()
            selected=panel.review.selected
            if self.desk.same_primary(self.doc):
                self._activate("setup")
                if self.draft:
                    self.message("Apply or revert the draft before transferring a selection.")
                    return False
                if selected in body.index.items:
                    self.select(selected)
                return True
            project=replace(core.new_project(body),units=panel.review.units.currentText(),
                            selection=selected if selected in body.index.items else "part")
            self._activate("setup")
            if not self._can_replace():
                self._activate("review")
                return False
            self._accept_project(project,None,None,"Part review")
            return True
        except (ValueError,TypeError,KeyError):
            self.message("Cannot use this snapshot. Open the original STEP part.")
            return False

    def save_active(self,copy=False):
        if self.simulation.active:
            self.simulation.pause()
            self.message("Simulation is temporary. Choose Inspect to save a design review.")
            return False
        if self.publication:
            self.verify_button.setFocus()
            return False
        if self.mode=="catalog":
            return self.catalog.choose_save(copy)
        if self.mode=="setup":
            if self.brief_active:
                return self.save_receipt_as() if copy or not self.receipt_path else self.save()
            return self.save_as() if copy else self.save()
        if self.desk.busy:
            return False
        if self.desk.reviewing_part:
            r=self.desk.part_panel.review
            return r.library.choose_save() if r.library.libraries else r.choose_save()
        return False

    def _picker_directory(self):
        source = self._setup_source if self.mode=="setup" else None
        return str(picker.directory(source))

    def open_folder_dialog(self):
        path=W.QFileDialog.getExistingDirectory(self,"Open review folder",self._picker_directory(),
                                                 W.QFileDialog.DontResolveSymlinks)
        if path:
            self.open_path(path,preview=True)

    def resizeEvent(self,event):
        super().resizeEvent(event)
        if hasattr(self,"status"):
            navigation.adapt(self)
            self._state()

    def toggle_simulation(self):
        if self.simulation.active:
            self.simulation.leave()
        else:
            self.simulation.start()

    def toggle_inspector(self):
        self.simulation.panel.setVisible(self.inspector_button.isChecked())
        self.inspector.setVisible(not self.brief_active and self.inspector_button.isChecked())
        self.brief.setVisible(self.brief_active and self.inspector_button.isChecked())
        hole_table.sync(self)
        plane_panel.sync(self)
        navigation.sync_openings(self)

    def _edited(self):
        if self.sender() and not self.sender().signalsBlocked() and self.doc:
            self.review_epoch+=1
            self.message()
            if self.draft:
                self.result=None
            self._state()

    def _fields(self):
        d=self.doc
        values=[d.title,d.material,*[core.display(x,d.units) for x in (*d.datum,*d.center)],
                core.display(d.angle,"mm")]
        self.baseline=dict(zip(self.edits,values))
        for e,value in self.baseline.items():
            with C.QSignalBlocker(e):
                e.setText(value)
                e.setCursorPosition(0)
        self.datum_label.setText("Datum  ·  "+d.units)
        self.place_label.setText("Fixture center  ·  "+d.units)
        self.pose_panel.setVisible(bool(d.fixture))
        self.check_area.setVisible(bool(d.fixture))
        self.remove.setVisible(bool(d.fixture))
        self.add.setText("Replace fixture…" if d.fixture else "Add fixture…")
        for field in (*self.datum,*self.center):
            field.setToolTip(field.accessibleName()+"   "+field.text()+" "+d.units)

    def revert(self):
        if self.doc and not self.job:
            self._fields()
            self.message()
            self._state()

    def apply(self):
        if self.job or not self.doc:
            return False
        if not self.draft:
            return True
        d=self.doc
        def number(e,old,unit):
            if self.baseline[e]==e.text():
                return old
            try:
                return core.from_field(e.text(),unit)
            except core.SetupError:
                e.setFocus()
                e.selectAll()
                raise
        try:
            new=replace(d,title=self.title_edit.text().strip(),material=self.material.text().strip(),
                    datum=tuple(number(f,x,d.units) for f,x in zip(self.datum,d.datum)),
                    center=tuple(number(f,x,d.units) for f,x in zip(self.center,d.center)),
                    angle=number(self.angle,d.angle,"mm"))
            self._change(new)
            self._fields()
            self._state()
            return True
        except core.SetupError as e:
            self.message(str(e))
            return False
        except (ValueError,OverflowError):
            self.message("Check the fixture placement. The prior setup is unchanged.")
            return False

    def edit_datum(self,values):
        if self.doc and not self.draft and not self.job:
            self._change(replace(self.doc,datum=values))

    def use_selection(self):
        if self.doc.selection=="fixture":
            self.edit_datum(self.doc.center)
            return
        bounds=self._bounds()
        if bounds:
            self.edit_datum(tuple((bounds[i]+bounds[i+3])/2 for i in range(3)))

    def _bounds(self):
        d=self.doc
        if d.selection=="fixture":
            return self.scene[0].mesh.bounds_mm
        if d.selection=="part":
            return d.primary.mesh["bounds"]
        return d.primary.index.items[d.selection].bounds_mm

    def _describe(self):
        d=self.doc
        body=d.fixture if d.selection=="fixture" else d.primary
        item=body.index.items.get(d.selection)
        title=item.label if item else body.name
        self.subject.setText(self.subject.fontMetrics().elidedText(title,Qt.ElideMiddle,240))
        self.subject.setToolTip(title)
        self.source.setText("Source   "+self.source.fontMetrics().elidedText(body.name,Qt.ElideMiddle,155)+"   ·   "+body.unit)
        self.source.setToolTip(body.name+"\nSHA-256  "+body.key[5:])
        b=self._bounds()
        fmt=lambda x:core.display(x,d.units,4)
        dims=" × ".join(fmt(b[i+3]-b[i]) for i in range(3))+" "+d.units if b else "Bounds unavailable"
        if d.selection.startswith("face:"):
            face=body.mesh["faces"][int(d.selection.split(":")[1])]
            more=face["kind"]+"   ·   "+f'{face["area"]/float(core.FACTORS[d.units])**2:.5g} {d.units}²'
        elif item:
            more=f"{len(item.face_ids)} faces"
        else:
            more=f'{len(body.mesh["faces"])} faces   ·   {body.mesh["volume"]/float(core.FACTORS[d.units])**3:.6g} {d.units}³'
        self.info.setText(dims+"\n"+more)
        if b:
            self.info.setToolTip("Bounds center relative to datum\n"+", ".join(fmt((b[i]+b[i+3])/2-d.datum[i])
                                      for i in range(3))+" "+d.units)

    def _tree(self):
        d=self.doc
        with C.QSignalBlocker(self.tree):
            self.tree.clear()
            self.items={}
            icons={}
            def add(parent,key,title,kind):
                if kind not in icons:
                    icons[kind]=geometry_icon(kind)
                row=W.QTreeWidgetItem(parent,[title])
                row.setIcon(0,icons[kind])
                row.setData(0,Qt.UserRole,key)
                row.setToolTip(0,title)
                self.items[key]=row
                return row
            p=add(self.tree,"part",d.primary.name,"part")
            if d.components:
                # Components live in the brief. Avoid thousands of hidden face rows.
                return
            if d.fixture:
                add(self.tree,"fixture",d.fixture.name,"fixture")
            for key,item in d.primary.index.items.items():
                if key.startswith("feature:"):
                    add(p,key,item.label,d.primary.mesh["features"][int(key.split(":")[1])]["kind"])
            faces=W.QTreeWidgetItem(p,[f'Faces  ·  {len(d.primary.mesh["faces"])}'])
            faces.setFlags(faces.flags() & ~Qt.ItemIsSelectable)
            for i,face in enumerate(d.primary.mesh["faces"]):
                add(faces,f"face:{i}",f"Face {i+1}  ·  {face['kind']}","face")
            p.setExpanded(True)
            self.items["faces"]=faces

    def _tree_changed(self,row,old):
        key=row.data(0,Qt.UserRole) if row else None
        if key:
            self.select(key)

    def _pick(self,generation,face):
        if generation==self.generation and self.doc and not self.job and not self.draft:
            if self.brief_active:
                if self.doc.components:
                    if self.brief.page!="summary":
                        self.brief.summary()
                    self.inspect_selection(structure.key(structure.at_face(self.doc.primary.mesh,face)))
                    return
                row=next((r for r in self.brief.features if face in r["face_ids"]),None)
                if self.tools.pair.active:
                    self.tools.pair.pick(row["key"] if row else None)
                    return
                if row:
                    self.brief.open_detail("geometry",picked=row["key"])
                    self.viewport.setFocus(Qt.MouseFocusReason)
                    return
                self.brief.open_detail("faces",picked=f"face:{face}")
                self.viewport.setFocus(Qt.MouseFocusReason)
                return
            self.select(f"face:{face}")

    def _pick_fixture(self,generation,revision,key):
        if generation==self.generation and revision==self.scene_revision and key=="fixture":
            if self.tools.pair.active:
                self.tools.pair.pick(None)
                return
            if self.brief_active:
                self.show_brief(False)
            self.select("fixture")

    def select(self,key):
        if self.doc and not self.draft and not self.job and key in self.items and key!="faces":
            self._change(replace(self.doc,selection=key),record=False)

    def change_units(self,unit):
        if self.doc and not self.draft and not self.job:
            self._change(replace(self.doc,units=unit))

    def change_view(self,mode):
        if self.doc and not self.draft and not self.job:
            self._change(replace(self.doc,view=mode),record=False)

    def review_document(self):
        if self.doc.inspection is not None:
            return self.doc
        return replace(self.doc,inspection=inspection.Inspection(zoom=self.viewport.review_zoom(),
                                                               explicit_measurements=True))

    def adjust_inspection(self,generation,**changes):
        if self.publication or self.job or generation!=self.generation or not self.doc or not self.brief_active:
            return False
        try:
            doc=self.review_document()
            changed=replace(doc,inspection=replace(doc.inspection,**changes))
            inspection.plane(changed)
        except core.SetupError as exc:
            self.message(str(exc))
            self.tools.bind(self.review_document())
            return False
        if changed==self.doc:
            return True
        self.doc=changed
        self.review_epoch+=1
        self.viewport.inspect(self.doc)
        self.tools.bind(self.doc)
        self.brief.refresh_evidence()
        self.message()
        self._protect_edit()
        self._state()
        return True

    def inspect_selection(self,key):
        if self.publication or not self.doc or not self.brief_active or self.job:
            return
        if self.doc.components:
            if structure.node_for(self.doc.primary.mesh,key) is None:
                return
        elif key not in self.doc.primary.index.items:
            return
        if self.doc.selection!=key:
            self.review_epoch+=1
            if self.doc.components:
                state=self.review_document().inspection
                if key=="part" and state.isolate:
                    state=replace(state,isolate=False,zoom=1.0)
                self.doc=replace(self.doc,selection=key,inspection=state)
            else:
                self.doc=replace(self.doc,selection=key)
                with C.QSignalBlocker(self.tree):
                    self.tree.setCurrentItem(self.items[key])
            self.brief.refresh_evidence()
            self._protect_edit()
            self._state()
        self.viewport.set_selection(self.review_document())
        self.tools.status(self.review_document())
        if self.doc.components and self.brief.browser:
            self.brief.browser.sync(self.review_document())

    def _zoom_changed(self,generation,zoom):
        if self.brief_active and self.doc and self.viewport._mode==self.doc.view:
            self.adjust_inspection(generation,zoom=float(zoom))

    def show_context(self):
        if self.brief_active and self.doc and not self.job:
            self.inspector_button.setChecked(True)
            self.toggle_inspector()
            self.brief.open_detail("reference")

    def edit_document(self):
        if not self.brief_active or self.job or not self.doc:
            return
        generation=self.generation
        dialog=DocumentDialog(self,self.review_document().inspection)
        if dialog.exec()==W.QDialog.Accepted:
            self.adjust_inspection(generation,**dialog.values)
        dialog.deleteLater()

    def show_brief(self,active):
        if not self.doc or self.job or self.draft or self.mode!="setup":
            return
        if self.doc.components and not active:
            return
        if not self.tools.pair.confirm_transition():
            return
        if active:
            self.review_session=True
            if not self.brief_active:
                self.setup_inspector_open=self.inspector_button.isChecked()
            self.inspector_button.setChecked(True)
            doc=self.review_document()
            self.tools.bind(doc)
            self.brief.bind(doc,self.stock,self.pin)
        else:
            self.inspector_button.setChecked(self.setup_inspector_open)
            self.viewport.set_selection(replace(self.doc,inspection=None))
            self._describe()
        self.brief_active=active
        if active:
            self.viewport.inspect(self.review_document())
            self.tools.status(self.review_document())
        self.message()
        self._state()
        self.viewport.setFocus(Qt.OtherFocusReason)

    def pin_item(self,pin):
        if self.job or self.desk.busy or self.draft or not self.doc or self.mode!="catalog":
            return False
        self._activate("setup")
        self.pin=pin
        self.review_epoch+=1
        self.show_brief(True)
        self._protect_edit()
        self._state()
        self.brief.open_detail("catalog")
        return True

    def choose_inventory(self):
        name,_=W.QFileDialog.getOpenFileName(self,"Attach inventory",self._picker_directory(),
                    "Inventory (*.csv *.CSV *.json *.JSON)")
        if name:
            return self.attach_inventory(Path(name))
        return False

    def attach_inventory(self,path):
        if self.publication or self.job or not self.doc or not self.brief_active or self.mode!="setup":
            return False
        try:
            path=Path(path)
            raw=core.read_bounded(path,brief.library.MAX_LIBRARY)
            mapping=None
            if path.suffix.lower()==".csv":
                from .interchange_panel import InventoryDialog
                dialog=InventoryDialog(self.brief,raw,mapping_only=True)
                try:
                    if not dialog.exec() or not dialog.candidate:
                        return False
                    mapping=dialog.config
                finally:
                    dialog.deleteLater()
            stock=brief.inventory(path.name,raw,mapping)
            if core.read_bounded(path,brief.library.MAX_LIBRARY)!=raw:
                self.message("Inventory changed during import. Reopen the file.")
                return False
            if self.stock and self.stock!=stock and W.QMessageBox.question(self,
                "Replace inventory","Replace the attached inventory in this brief?",
                W.QMessageBox.Yes|W.QMessageBox.Cancel,W.QMessageBox.Cancel)!=W.QMessageBox.Yes:
                return False
            self.brief.bind(self.review_document(),stock,self.pin)
            self.stock=stock
            self.review_epoch+=1
            self.message()
            self._protect_edit()
            self._state()
            self.brief.open_detail("inventory")
            return True
        except (ValueError,OSError,TypeError,ArithmeticError,RecursionError):
            self.message("Cannot read that inventory. Check the file format and revision.")
            return False

    def _publish(self,new):
        # Stage validation off the live view. Nothing becomes current on reader failure.
        old=self.doc
        if new.inspection and (new.fixture or new.view!="model") and new.inspection.section:
            new=replace(new,inspection=replace(new.inspection,section=None))
        primary=not old or old.primary is not new.primary
        bodies=primary or old.fixture is not new.fixture
        moved=bodies or old.center!=new.center or old.angle!=new.angle
        if old and old.datum!=new.datum:
            self.result=None
        if moved:
            scene=new.scene()
            if primary:
                candidate=SetupView()
                if not candidate.set_part(new.primary.mesh,self.generation+1):
                    candidate.deleteLater()
                    raise core.SetupError("The source does not produce a displayable mesh.")
                if not candidate.set_assembly(self.generation+1,1,scene,(),None):
                    candidate.deleteLater()
                    raise core.SetupError("The setup cannot be displayed.")
                candidate.zoomChanged.connect(self._zoom_changed)
                candidate.centerPicked.connect(self.tools.pair.pick)
                candidate.facePicked.connect(self._pick)
                candidate.instancePicked.connect(self._pick_fixture)
                former=self.viewport
                former.parentWidget().layout().replaceWidget(former,candidate)
                former.hide()
                former.deleteLater()
                self.viewport=candidate
                candidate.show()
                self.generation+=1
                self.scene_revision=1
            else:
                if not self.viewport.set_assembly(self.generation,self.scene_revision+1,scene,(),None):
                    raise core.SetupError("Check the fixture and placement.")
                self.scene_revision+=1
            self.scene=scene
            self.result=None
        sim=self.simulation
        # Presentation changes can revisit the same frozen study. Input,
        # setup or library changes still retire the complete simulation.
        if (not moved and sim.study and sim.source is new.primary
                and sim.library is sim.study.library and not new.fixture and not new.components
                and replace(old,title=new.title,selection=new.selection,view=new.view,units=new.units,
                            inspection=new.inspection)==new):
            sim.pause()
            sim.link.stop()
            sim.clear_offer()
        else:
            sim.invalidate()
        self.tools.pair.reset()
        self.doc=new
        self.review_epoch+=1
        if self.brief_active:
            self.brief_active=False
        if bodies:
            self._tree()
        with C.QSignalBlocker(self.tree):
            item=self.items["part" if new.components else new.selection]
            if new.selection.startswith("face:"):
                self.items["faces"].setExpanded(True)
            self.tree.setCurrentItem(item)
            self.tree.scrollToItem(item)
        self.viewport.set_selection(replace(new,inspection=None))
        self.pages.setCurrentWidget(self.editor)
        (self.unit_mm if new.units=="mm" else self.unit_in).setChecked(True)
        (self.model if new.view=="model" else self.drawing).setChecked(True)
        self._describe()
        self._fields()
        self.message()
        self._state()

    def _change(self,new,record=True):
        old=self.doc
        if new==old or self.publication:
            return
        self._publish(new)
        self._protect_edit()
        if record:
            if old.fixture is not new.fixture:
                self.history.clear()
            self.history.append(old)
            del self.history[:-32]
            self.redo_history.clear()
        self._state()

    def _restore_setup(self,target):
        # Inspection edits have their own lifetime. Traversing the setup
        # stack must not overwrite later notes, pins or declarations.
        if self.doc.primary is target.primary:
            target=replace(target,inspection=self.doc.inspection)
        self._publish(target)
        self._protect_edit()

    def undo(self):
        if self.history and not self.draft and not self.job and not self.publication:
            old=self.doc
            self._restore_setup(self.history[-1])
            self.history.pop()
            self.redo_history.append(old)
            self._state()

    def redo(self):
        if self.redo_history and not self.draft and not self.job and not self.publication:
            old=self.doc
            self._restore_setup(self.redo_history[-1])
            self.redo_history.pop()
            self.history.append(old)
            self._state()

    def _start(self,name,work,callback):
        if self.job:
            return False
        self.message()
        self.ticket+=1
        ticket=self.ticket
        cancel=Event()
        self.job=(name,cancel,callback)
        self._state()

        def run():
            try:
                result=work(cancel)
            except core.SetupError as exc:
                result=str(exc)
            except part.PartError as exc:
                result=exc.message
            except Exception:
                result="Unable to read this local file. Current project retained."
            if not cancel.is_set():
                try:
                    self.completed.emit(ticket,result)
                except RuntimeError:
                    pass

        Thread(target=run,name="QCAM setup review",daemon=False).start()
        return True

    def _finish(self,ticket,result):
        if not self.job or ticket!=self.ticket:
            return
        callback=self.job[2]
        self.job=None
        try:
            if isinstance(result,str):
                self.message(result)
            else:
                callback(result)
        except (core.SetupError,OSError,RuntimeError) as exc:
            self.message(str(exc))
        except (TypeError,ValueError,KeyError,OverflowError):
            self.message("Invalid setup geometry. Reopen the original STEP solid.")
        if self.restoring:
            self.restoring=False
            if self.doc is None:
                self._release_record()
                self.home.refresh_drafts()
                self.message("Could not restore this draft. Its local files were kept.")
        self._state()

    def cancel(self):
        if self.job:
            self.job[1].set()
            self.ticket+=1
            self.job=None
            if self.restoring:
                self.restoring=False
                self._release_record()
                self.home.refresh_drafts()
            self._state()
            self.message("Canceled. No changes applied.")

    def keyPressEvent(self,event):
        focus=W.QApplication.focusWidget()
        if (not self.simulation.active and self.mode=="setup" and self.brief_active and not self.job and not self.publication
                and event.key()==Qt.Key_M and not event.modifiers() and not event.isAutoRepeat()
                and self.tools.measure.isVisible()
                and not isinstance(focus,(W.QLineEdit,W.QTextEdit,W.QPlainTextEdit,W.QComboBox))):
            self.tools.pair.toggle()
            event.accept()
            return
        super().keyPressEvent(event)

    def escape(self):
        if self.publication:
            self.verify_button.setFocus()
            return
        if self.job:
            return self.cancel()
        if self.mode=="catalog":
            return self.catalog.escape()
        if self.mode!="setup":
            if self.desk.part_busy:
                self.desk.cancel_part()
            else:
                self.desk.feedback.hide()
                self.message()
            return
        if self.simulation.active:
            if self.simulation.slot_proposed:
                self.simulation.dismiss_proposal()
            else:
                self.simulation.leave()
        elif self.tools.pair.active:
            self.tools.pair.stop()
        elif self.brief_active and self.brief.page!="summary":
            self.brief.summary()
        elif self.brief_active and self.doc.components:
            if self.brief.browser.query.text():
                self.brief.browser.query.clear()
            elif self.review_document().inspection.isolate:
                self.tools.toggle_isolate()
            elif self.doc.selection!="part":
                self.inspect_selection("part")
            else:
                self.viewport.setFocus()
        elif self.brief_active:
            self.show_brief(False)
        elif self.draft:
            self.revert()
        else:
            self.message()

    def confirm_leave(self, *, before_choice=None):
        if self.publication:
            answer=W.QMessageBox.question(self,"Unresolved save",
                "Discard this draft without checking the destination? The file may already exist. "
                "Cancel to check it or keep a local recovery draft.",
                W.QMessageBox.Discard|W.QMessageBox.Cancel,W.QMessageBox.Cancel)
            return answer==W.QMessageBox.Discard and self._clear_checkpoint()
        if not self.dirty:
            return True
        title="Unsaved review" if self.local_copy or self.recovery_issue else "Unsaved setup"
        question=("Save the review? Discard removes the private draft and leaves existing files alone."
                  if self.local_copy else "Save changes to the current setup?")
        if self.recovery_issue:
            question="The latest edits have no verified recovery copy. Save before leaving?"
        answer=W.QMessageBox.question(self,title,question,
            W.QMessageBox.Save|W.QMessageBox.Discard|W.QMessageBox.Cancel,W.QMessageBox.Cancel)
        if before_choice is not None and not before_choice(answer):
            return False
        if answer==W.QMessageBox.Save:
            return self.save()
        return answer==W.QMessageBox.Discard and self._clear_checkpoint()

    def _check_current(self):
        if self.draft:
            self.message("Apply or revert the setup fields before setting this review aside.")
            return False
        try:
            self.recovery.verify_edit(self.review_document(),self.stock,self.pin,self.publication)
        except (OSError,ValueError,RuntimeError,TypeError,OverflowError):
            self.recovery_issue=True
            self.message("The local draft differs from this review. Keep it open and check storage.")
            self._state()
            return False
        self.recovery_issue=False
        return True

    def _can_replace(self, *, before_choice=None):
        if not self.tools.pair.confirm_transition():
            return False
        if self.shelf and self.local_copy and not self.recovery_issue:
            return self._check_current()
        return self.confirm_leave(before_choice=before_choice)

    def _release_record(self):
        self.recovery.release()
        if self.shelf:
            self.recovery=self.shelf.new()

    def discard_draft(self):
        if self.job or self.mode!="setup" or not self.shelf or not self.doc or not self.local_copy:
            return
        if not self.tools.pair.confirm_transition():
            return
        warning=" The destination may already exist." if self.publication else ""
        answer=W.QMessageBox.question(self,"Discard this local draft?",
            "All unsaved edits to this review will be lost. Other drafts and saved files stay intact."
            +warning,W.QMessageBox.Discard|W.QMessageBox.Cancel,W.QMessageBox.Cancel)
        if answer==W.QMessageBox.Discard and self._clear_checkpoint():
            self._return_home()

    def new(self):
        if self.job or self.mode!="setup" or not self._can_replace():
            return
        if self.shelf and self.local_copy:
            self._release_record()
        self._return_home()

    def _return_home(self):
        self.simulation.invalidate()
        self.tools.pair.reset()
        self.publication=None
        self.review_session=self.recovery_issue=False
        self.doc=self.saved=self.file_digest=self.path=self.result=self.origin_doc=None
        self.brief_active=False
        self.stock=self.saved_stock=None
        self.pin=self.saved_pin=None
        self.brief.clear()
        self._setup_source=None
        self.history.clear()
        self.redo_history.clear()
        self.scene=()
        self.viewport.clear(self.generation)
        self.items.clear()
        self.tree.clear()
        self.pages.setCurrentWidget(self.home)
        self.message()
        self._state()
        self.home.focus_start()

    def choose_open(self):
        if self.publication:
            self.verify_button.setFocus()
            return False
        if not self.reader and self.mode!="catalog":
            self._activate("catalog")
        if self.mode=="catalog":
            return self.catalog.choose_open()
        if self.job or self.desk.busy:
            return
        self.desk.pause()
        self.simulation.pause()
        name,_=W.QFileDialog.getOpenFileName(self,"Open a local file",self._picker_directory(),
                "Supported files (*.qmotion *.QMOTION *.qplate *.QPLATE *.qrev *.QREV *.qcatalog *.QCATALOG *.step *.stp *.qsetup *.qbrief *.qdraft *.dxf *.csv *.STEP *.STP *.QSETUP *.QBRIEF *.QDRAFT *.DXF *.CSV *.json *.JSON *.tools *.TOOLS);;"
                "Fusion library (*.tools *.TOOLS *.json *.JSON);;"
                "Parts and setups (*.qplate *.QPLATE *.qrev *.QREV *.step *.stp *.qsetup *.qbrief *.qdraft *.STEP *.STP *.QSETUP *.QBRIEF *.QDRAFT);;"
                "Drawing or inventory (*.dxf *.csv *.DXF *.CSV)")
        if name:
            self.open_path(name,preview=True)

    def open_path(self,path,*,preview=False):
        if self.publication:
            self.verify_button.setFocus()
            return False
        path=Path(path).absolute()
        if self.shelf and self.shelf.contains(path):
            self.message("Open local drafts from Home. Choose a document outside the drafts folder.")
            return False
        ext=path.suffix.lower()
        if self.job or self.desk.busy or path.is_symlink() or not (path.is_file() or path.is_dir()):
            self.message("Finish the current read and choose a local file or folder directly.")
            return False
        if ext==".qmotion":
            if not self.simulation.active or not self.simulation.motion.active:
                self.message("Use Motion with the matching part, library, fixture and optional spindle first.")
                return False
            self.message()
            if not self.simulation.motion.restore_setup(path):
                self.message("Motion setup refused. Check the file and loaded inputs. Previous settings retained.")
                return False
            return True
        if ext==".qrev":
            return self.simulation.open_revision(path)
        if ext==".qcatalog" and not path.is_dir():
            return self._activate("catalog") and self.catalog.open_path(path)
        if ext==".dxf" and self.mode=="setup" and not self.doc:
            if W.QApplication.activeModalWidget():
                return False
            from .interchange_panel import Reference
            dialog=Reference(self,standalone=True)
            if not dialog.open_path(path):
                self.message(dialog.message.text())
                dialog.deleteLater()
                return False
            dialog.setAttribute(Qt.WA_DeleteOnClose)
            dialog.open()
            return True
        if not self.reader and (path.is_dir() or self.mode!="catalog" or ext not in (".csv",".tsv",".json",".tools")):
            self.message("This document needs the CAD reader. See Workspace for setup.")
            return False
        if path.is_dir():
            return self._activate("review") and self.desk.folders.open_folder(path,preview=preview)
        if self.mode=="setup" and (ext==".tools" or (ext==".json" and (
                self.simulation.active or not self.doc or not self.brief_active))):
            return self.simulation.connect_file(path)
        if self.mode=="setup" and self.brief_active and ext in (".csv",".json"):
            if self.simulation.active:
                self.simulation.pause()
                self.message("Choose Inspect to attach an inventory.")
                return False
            if ext==".json":
                # An existing Create Mill inventory has its own schema. Never treat
                # a Fusion library as an edit to the current review.
                try:
                    brief.library.read_library(core.read_bounded(path,brief.library.MAX_LIBRARY))
                except (ValueError,OSError,TypeError,ArithmeticError,RecursionError):
                    return self.simulation.connect_file(path)
            return self.attach_inventory(path)
        if self.mode=="catalog" and ext in (".csv",".tsv",".json",".tools"):
            return self.catalog.import_path(path)
        if ext in (".dxf",".csv"):
            # Never route an attachment to an unrelated document hidden in another pane.
            if self.mode!="review":
                if self.mode!="setup" or not self.doc:
                    self.message("Choose a part in Review before adding an inventory or drawing.")
                    return False
                if self.desk.part_panel.review and not self.desk.same_primary(self.doc):
                    self.message("Review contains a different part. Choose Review part to use this STEP first.")
                    return False
                if self.draft:
                    self.message("Apply or revert your setup edits before opening the attachment.")
                    return False
            if not self.switch("review") or not self.desk.reviewing_part:
                self.message("Open a STEP part in Review before attaching a drawing or inventory.")
                return False
            r=self.desk.part_panel.review
            if ext==".csv":
                r.show_library()
                return r.library.import_path(path)
            r.pause()
            r.reference.open()
            return r.reference.open_path(path)
        if ext in (".step",".stp") and self.mode=="review":
            return self.desk._start_part(path)
        if ext==".qplate":
            return self._open_plate_project(path)
        if ext not in (".step",".stp",".qsetup",".qbrief",".qdraft"):
            self.message("Choose a STEP, setup, review, recovery draft, CSV or DXF.")
            return False
        if self.mode!="setup":
            self._activate("setup")
        if not self._can_replace():
            return False
        reader=self.reader
        active=self.doc.primary if self.doc and self.doc.components else None
        if ext in (".qbrief",".qdraft"):
            origin="Recovery draft" if ext==".qdraft" else "Review receipt"
            return self._start("Verifying review…",lambda c:brief.load_complete(path,reader,c,with_pending=True,active=active),
                       lambda result:self._accept_project(result[0],result[1],path,origin,
                                                           stock=result[2],pin=result[3],pending=result[4],overview=True))
        return self._start("Reading STEP…" if ext in (".step",".stp") else "Opening setup…",
             lambda c:core.load(path,reader,c,active=active),
             lambda result:self._accept_project(*result,path,overview=preview and ext in (".step",".stp")))

    def _open_plate_project(self, path):
        from qcam_core import plate_history, plate_project
        from .variant import VariantDialog
        sim=self.simulation
        library, reader=sim.library, self.reader
        if not reader:
            self.message("Set up the CAD reader in Workspace before opening a plate project.")
            return False
        if not library:
            self.message("Connect the same Fusion library before opening this plate project.")
            return False
        if self.job or self.publication or self.desk.busy or W.QApplication.activeModalWidget():
            return False

        document, generation, review_epoch = self.doc, self.generation, self.review_epoch
        mode, ticket = self.mode, self.ticket+1

        def current(stamp):
            # Leave and Save dialogs run nested event loops after the worker's
            # final byte comparison. Refuse a replacement at the same path.
            try:
                same_file = part._stamp(path.lstat()) == stamp
            except OSError:
                same_file = False
            if not same_file:
                self.message("The plate project changed during verification. Open it again.")
                return False
            if sim.library is not library:
                self.message("The library changed. Connect the same Fusion library and open the plate project again.")
                return False
            if self.reader is not reader:
                self.message("The CAD reader changed. Open the plate project again.")
                return False
            if (self.simulation is not sim or self.doc is not document or self.generation!=generation
                    or self.review_epoch!=review_epoch or self.mode!=mode or self.ticket!=ticket
                    or self.job or self.publication or self.desk.busy or W.QApplication.activeModalWidget()):
                self.message("The workspace changed. Open the plate project again.")
                return False
            return True

        def read(cancel):
            try:
                part._cancelled(cancel)
                payload=core.read_bounded(path,plate_project.MAX_BYTES)
            except OSError:
                raise core.SetupError("Choose a readable local plate project.") from None
            try:
                schema = plate_history.project_schema(payload)
                decoder = plate_project if schema == "qcam.plate/1" else plate_history
                project=decoder.restore(payload,library,reader,cancel)
            except ValueError as exc:
                raise core.SetupError(str(exc)) from None
            part._cancelled(cancel)
            try:
                stamp = part._stamp(path.lstat())
                unchanged = (core.read_bounded(path,plate_project.MAX_BYTES) == payload
                             and part._stamp(path.lstat()) == stamp)
            except (core.SetupError,OSError):
                unchanged = False
            core.require(unchanged,"The plate project changed during verification. Open it again.")
            part._cancelled(cancel)
            return project, stamp

        def show(result):
            plate, stamp = result
            # The previous setup stays owned through worker verification. A Save
            # in the leave prompt can commit pending fields or inspection data.
            nonlocal document, review_epoch
            save_requested = False
            had_fields = self.draft

            def before_choice(answer):
                nonlocal save_requested
                save_requested = answer == W.QMessageBox.Save
                return current(stamp)

            if not current(stamp) or not self._can_replace(before_choice=before_choice):
                return
            if save_requested:
                if (self.dirty or self.doc is None or self.saved is not self.doc
                        or self.doc.primary is not document.primary or self.doc.fixture is not document.fixture
                        or self.review_epoch - review_epoch not in ((0, 1) if had_fields else (0,))
                        or (not had_fields and replace(self.doc, inspection=document.inspection) != document)):
                    self.message("The workspace changed. Open the plate project again.")
                    return
                document, review_epoch = self.doc, self.review_epoch
            if not current(stamp) or not self.switch("setup"):
                return
            timeline = isinstance(plate, plate_history.History)
            source = plate.original.body if timeline else plate.source
            study = plate.original.study if timeline else plate.study
            self._accept_project(core.new_project(source),None,path,"Plate project",overview=True)
            if not self.doc or self.doc.primary is not source or not sim.start(prepared=study):
                return
            if timeline:
                from .plate_panel import PlateDialog
                sim.pause()
                sim.link.stop()
                dialog=PlateDialog(sim,plate)
                dialog.setAttribute(Qt.WA_DeleteOnClose)
                dialog.open()
                return
            sim.jump(plate.index)
            dialog=VariantDialog(sim,plate.index)
            dialog.setAttribute(Qt.WA_DeleteOnClose)
            dialog.present(plate.result,plate.record,True)
            dialog.open()

        activity = "Verifying original STEP and rebuilding plate…"
        started = self._start(activity,read,show)
        if started and mode!="setup":
            self.message(activity)
        return started

    def _accept_project(self,project,stamp,path,origin=None,*,stock=None,pin=None,pending=None,overview=False):
        overview=overview or bool(project.components)
        # Hold the old lock through asynchronous parsing and display validation.
        # A failed, canceled or stale open must still own the original draft.
        replacing=self.shelf and self.local_copy
        if replacing and not self._check_current():
            return
        self._publish(project)
        if replacing:
            self._release_record()
        self.review_session=bool(overview or project.inspection or stock or pin)
        self.recovery_issue=False
        self.publication=None
        self.brief.clear()
        self.stock=self.saved_stock=stock
        self.pin=self.saved_pin=pin
        self.origin_doc=project
        self._setup_source=path
        self.origin_label=origin or ("Saved setup" if stamp else "On import")
        self.saved=project if stamp or origin in ("Example","Plate project") or (path and path.suffix.lower() in (".step",".stp")) else None
        self.path=path if stamp and not path.resolve().is_relative_to(BASE) else None
        self.file_digest=stamp if self.path else None
        if stamp and not self.path:
            self.origin_label="Example"
        self.history.clear()
        self.redo_history.clear()
        self.inspector_button.setChecked(True)
        self.toggle_inspector()
        self.viewport.setFocus()
        self._state()
        if overview:
            self.show_brief(True)
            if pending:
                self._hold_save(pending,"Recovered review. Check the destination to find out whether it was saved.")
            elif origin=="Recovery draft":
                previous=self.recovery.attempt if self.restoring else None
                if previous:
                    self.message("Recovered unsaved edits. The last check found "
                                 +("an empty destination." if self.recovery.status=="absent"
                                   else "a different file. Choose a new name."))
                elif not self.shelf:
                    self.message("Recovered unsaved review. Save when ready.")

            if (origin is None and self.simulation.library and not project.components and not project.fixture
                    and path and path.suffix.lower() in (".step",".stp")):
                self.simulation.start()
            elif origin is None and self.simulation.library_issue:
                self.message(self.simulation.library_issue+"  Use Simulate to select another library.")

    def choose_fixture(self):
        name,_=W.QFileDialog.getOpenFileName(self,"Open fixture STEP",self._picker_directory(),
                                              "STEP (*.step *.stp *.STEP *.STP)")
        if name:
            self.add_fixture(name)

    def add_fixture(self,path):
        if self.job or self.draft or not self.doc:
            return False
        previous=self.doc
        reader=self.reader
        return self._start("Reading fixture…",lambda c:core.import_step(path,reader,c),
                           lambda body:self._change(previous.with_fixture(body)))

    def remove_fixture(self):
        if not self.job and not self.draft and self.doc and self.doc.fixture:
            self._change(self.doc.without_fixture())

    @property
    def receipt_path(self):
        return bool(self.path and self.path.suffix.lower()==".qbrief")

    @property
    def uses_receipt(self):
        return bool(self.stock or self.pin or self.receipt_path or self.local_copy
                    or self.recovery_issue or (self.doc and self.doc.inspection))

    def _protect_edit(self):
        """Checkpoint only applied review changes. Never publish a destination here."""
        if not self.recovery or not self.doc or self.restoring or self.publication:
            return
        if not self.review_session and not self.uses_receipt:
            return
        try:
            self.recovery.edit(self.review_document(),self.stock,self.pin)
        except (OSError,ValueError,RuntimeError,TypeError,OverflowError):
            self.recovery_issue=True
            self._cleanup_status()
            self.message("Cannot update the private draft. Keep this window open and check local storage.")
        else:
            if self.recovery_issue:
                self._cleanup_status()
            self.recovery_issue=False

    def resume_interrupted(self,entry=None,*,requested=False):
        """Recover a sole draft or let the user choose among independent reviews."""
        if not self.recovery or self.doc or self.job or not self.reader or self.mode!="setup":
            return False
        try:
            if self.shelf:
                if entry is None:
                    entries,unavailable=self.shelf.scan()
                    if requested and not unavailable and not any(e.status=="pending" for e in entries):
                        return False
                    if unavailable or len(entries)>1:
                        return True
                    if not entries:
                        return False
                    entry=entries[0]
                self.recovery,raw=self.shelf.open(entry)
            else:
                raw=self.recovery.claim()
        except core.SetupError as exc:
            self.home.refresh_drafts()
            self.message(str(exc) if self.shelf else "A local draft is busy or unreadable. No files changed.")
            return True
        except (OSError,ValueError,RuntimeError):
            self.home.refresh_drafts()
            self.message("A local draft is busy or unreadable. No files changed. Check the recovery folder.")
            return True
        if raw is None:
            return False

        record=self.recovery
        def read(cancel):
            return record.decode(raw,self.reader,cancel)

        def accept(result):
            doc,stock,pin,pending=result
            self.recovery.bind(doc,stock,pin)
            self._accept_project(doc,None,None,"Recovery draft",stock=stock,pin=pin,
                                 pending=pending,overview=True)

        self.restoring=self._start("Restoring interrupted review…",read,accept)
        if not self.restoring:
            self._release_record()
        return self.restoring

    def _cleanup_status(self):
        try:
            slots=set(self.shelf.retained()) if self.shelf else set()
            count=len(slots | self.retained_saves.keys())
        except (OSError,ValueError,RuntimeError):
            count=None
        self.cleanup_button.setVisible(count!=0)
        self.cleanup_button.setText("Check local drafts" if count is None else
                                    f"Local copies retained ({count}) · Retry cleanup")
        tip="Retry removal of these private copies only. Saved files stay intact."
        self.cleanup_button.setToolTip(tip)
        self.cleanup_button.setAccessibleName(self.cleanup_button.text())

    def retry_cleanup(self):
        if self.job or not self.shelf:
            return
        try:
            slots=set(self.shelf.retained()) | self.retained_saves.keys()
        except (OSError,ValueError,RuntimeError):
            self.message("Cannot read the local drafts folder. Check its permissions.")
            return
        failed=False
        for slot in slots:
            try:
                if slot in self.retained_saves:
                    record=self.shelf._record(slot)
                    try:
                        if record.has_marker():
                            self.shelf.retry(slot)
                        else:
                            core.require(record.claim() and record.identity==self.retained_saves[slot])
                            record.clear()
                    finally:
                        record.release()
                    del self.retained_saves[slot]
                elif self.local_copy and slot==self.recovery.slot:
                    self.recovery.finish_cleanup()
                    if not self.publication:
                        self._protect_edit()
                    failed=failed or self.recovery_issue
                else:
                    self.shelf.retry(slot)
            except (OSError,ValueError,RuntimeError):
                failed=True
        self._cleanup_status()
        if not self.doc:
            self.home.refresh_drafts()
        self.message("Some local copies remain. Check permissions and retry." if failed else "")
        self._state()

    def _clear_checkpoint(self, *, published=False):
        if (self.shelf and self.recovery and self.recovery.identity is None
                and self.recovery_issue):
            try:
                self.recovery.reconcile_first_write()
                if self.recovery.identity is None:
                    self.recovery = self.shelf.new()
            except (OSError,ValueError,RuntimeError):
                self._cleanup_status()
                self.message("Draft retained. Check storage and try Discard again.")
                return False
            self._cleanup_status()
        if self.recovery and self.recovery.identity is not None:
            record=self.recovery
            try:
                record.clear()
                if self.shelf:
                    self.recovery=self.shelf.new()
                    self._cleanup_status()
            except (OSError,ValueError,RuntimeError):
                retired=False
                try:
                    retired=bool(record._intent()[0]["journal"])
                except (OSError,ValueError,RuntimeError):
                    pass
                if published or retired:
                    if published and not retired and self.shelf:
                        self.retained_saves[record.slot]=record.identity
                    self._release_record()
                    if not published:
                        self._return_home()
                self._cleanup_status()
                if not published and not retired:
                    self.message("Draft retained. Check local storage and choose Discard draft again.")
                else:
                    self.message("Local copy retained. Retry cleanup to finish removing this draft.")
                return False
        self.recovery_issue=False
        return True

    def _hold_save(self,pending,note):
        self.publication=pending
        if not self.brief_active:
            self.show_brief(True)
        self.message(note)
        self._state()
        self.verify_button.setFocus()

    def check_destination(self):
        pending=self.publication
        if not pending or self.job:
            return False
        # An imported recovery file must never cause an automatic read of an arbitrary path.
        source=self._setup_source
        if source and source.suffix.lower()==".qdraft" and source.parent!=pending.path.parent:
            chosen=W.QFileDialog.getExistingDirectory(self,"Select the original destination folder",
                            self._picker_directory(),W.QFileDialog.DontResolveSymlinks)
            if not chosen:
                return False
            if Path(chosen)!=pending.path.parent or self.publication!=pending:
                self.message("Choose the original folder shown above the model. No file was checked.")
                return False
        try:
            if core.digest(brief.encode(self.review_document(),self.stock,self.pin))!=pending.digest:
                self.message("This revision changed. The original save is still unresolved.")
                return False
        except (ValueError,TypeError,OverflowError):
            self.message("Cannot verify the revision. The save is still unresolved.")
            return False
        outcome=brief.reconcile(pending.path,pending.digest)
        if outcome=="published":
            self._clear_checkpoint(published=True)
            self._saved(pending.path,pending.digest)
            self.message("Confirmed the exact review on disk. No new copy was written.")
        elif outcome in ("absent","conflict"):
            if self.recovery:
                try:
                    self.recovery.retain(outcome,pending,self.review_document(),self.stock,self.pin)
                except (OSError,ValueError,RuntimeError,TypeError,OverflowError):
                    self.message("Could not retain the draft. Check local storage and check the destination again.")
                    return False
            self.publication=None
            self.saved=None
            self._state()
            self.message("The destination is empty. Choose Save review to try again." if outcome=="absent"
                         else "A different file occupies that name. Choose a new name to keep this review.")
        else:
            self.message("Cannot verify the destination. Keep a local draft or check again.")
            return False
        return True

    def keep_recovery(self):
        if self.job or not self.doc or self.publication is None:
            return
        revision=self.review_epoch
        path,_=W.QFileDialog.getSaveFileName(self,"Keep unsaved review draft",
                picker.suggestion(self.doc.title,".qdraft",self._setup_source),
                "Recovery draft (*.qdraft)",options=W.QFileDialog.DontConfirmOverwrite)
        if not path:
            return
        dest=Path(path if Path(path).suffix else path+".qdraft").absolute()
        try:
            core.require(self.publication and self.review_epoch==revision and not self.job,
                         "Review changed. Check the current draft.")
            core.require(not dest.resolve().is_relative_to(BASE),"Save outside the application folder.")
            core.require(not self.shelf or not self.shelf.contains(dest),"Save outside the drafts folder.")
            brief.checkpoint(dest,self.review_document(),self.stock,self.pin,pending=self.publication)
        except core.SetupError as exc:
            self.message(str(exc))
        except (OSError,RuntimeError,ValueError):
            self.message("Could not confirm recovery draft. Edits retained.")
        else:
            self.message("Local draft includes the destination path. Review still unconfirmed.")

    def save_receipt_as(self):
        if self.tools.pair.active:
            self.message("Pin the measurement or cancel it before saving.")
            pair = self.tools.pair
            (pair.pin if pair.pin.isEnabled() else pair.a).setFocus()
            return False
        if self.publication:
            self.verify_button.setFocus()
            return False
        if not self.doc or self.job or not self.apply():
            return False
        self.message()
        try:
            doc=self.review_document()
            digest=core.digest(brief.encode(doc,self.stock,self.pin))
        except (ValueError, TypeError, OverflowError):
            self.message("Cannot prepare this review. Check the document and inventory.")
            return False
        identity=(self.generation,self.review_epoch,self.doc,self.stock,self.pin)
        dialog=Preview(self,doc,self.stock,self.pin,digest)
        accepted=dialog.exec()==W.QDialog.Accepted
        dialog.deleteLater()
        def current():
            return not self.job and not self.draft and identity==(
                self.generation,self.review_epoch,self.doc,self.stock,self.pin)
        if not accepted:
            return False
        if not current():
            self.message("Review changed. Preview the current revision again.")
            return False
        suggested=picker.suggestion(self.doc.title,".qbrief",self._setup_source)
        path,_=W.QFileDialog.getSaveFileName(self,"Save review receipt",suggested,
                "Create Mill review receipt (*.qbrief)",options=W.QFileDialog.DontConfirmOverwrite)
        if not path:
            return False
        if not Path(path).suffix:
            path+=".qbrief"
        if Path(path).suffix.lower()!=".qbrief":
            self.message("Use the .qbrief extension.")
            return False
        if not current():
            self.message("Review changed. Preview the current revision again.")
            return False
        return self.save_to(path,new=True,preview=digest)

    def save_as(self):
        if self.publication:
            self.verify_button.setFocus()
            return False
        if self.uses_receipt:
            return self.save_receipt_as()
        if not self.doc or self.job or not self.apply():
            return False
        # Applying the first field edit after leaving Inspect may create a
        # recovery draft. Choose the format using the applied document.
        if self.uses_receipt:
            return self.save_receipt_as()
        suggested=picker.suggestion(self.doc.title,".qsetup",self._setup_source)
        path,_=W.QFileDialog.getSaveFileName(self,"Save a new setup",suggested,
                "Create Mill setup (*.qsetup)",options=W.QFileDialog.DontConfirmOverwrite)
        if not path:
            return False
        if not Path(path).suffix:
            path+=".qsetup"
        return self.save_to(path,new=True)

    def save(self):
        if self.publication:
            self.verify_button.setFocus()
            return False
        if self.job or not self.doc:
            return False
        if self.uses_receipt or self.brief_active or not self.path:
            return self.save_receipt_as() if self.brief_active else self.save_as()
        if not self.apply():
            return False
        if self.uses_receipt:
            return self.save_receipt_as()
        return self.save_to(self.path)

    def _write_review(self,path,expected,preview):
        doc=self.review_document()
        core.require(expected is None,"Use a new name for this review.")
        digest=core.digest(brief.encode(doc,self.stock,self.pin))
        core.require(preview==digest,"The review changed. Preview the current revision again.")
        pending=brief.Pending(path,digest)
        if self.recovery:
            try:
                self.recovery.stage(pending,doc,self.stock,self.pin)
                self.recovery_issue=False
            except (OSError,RuntimeError):
                if self.recovery.status=="pending" and self.recovery.attempt==pending:
                    self.doc=doc
                    self._hold_save(pending,"Draft storage was interrupted. Check the destination before continuing.")
                    return False
                self.recovery_issue=True
                self._cleanup_status()
                self._state()
                raise core.SetupError("Cannot keep a private recovery draft. Check local storage. "
                                      "No review was written.") from None
        try:
            stamp=brief.save(path,doc,self.stock,pin=self.pin,preview=preview)
        except brief.PublicationError as exc:
            self.doc=doc
            self._hold_save(exc.pending,str(exc))
            return False
        except (ValueError,OSError,RuntimeError):
            if not self.recovery:
                raise
            self.doc=doc
            self._hold_save(pending,"Save interrupted. Check the destination before continuing.")
            return False
        self.doc=doc
        self._clear_checkpoint(published=True)
        return self._saved(path,stamp)

    def save_to(self,path,*,new=False,preview=None):
        if self.publication:
            self.verify_button.setFocus()
            return False
        if not self.apply():
            return False
        path=Path(path).absolute()
        try:
            core.require(not path.resolve().is_relative_to(BASE),"Save outside the application folder.")
            core.require(not self.shelf or not self.shelf.contains(path),"Save outside the drafts folder.")
            expected=self.file_digest if not new and self.path==path else None
            if path.suffix.lower()==".qbrief":
                return self._write_review(path,expected,preview)
            core.require(not self.uses_receipt,"Save a review to preserve the current inspection.")
            stamp=core.save(path,self.doc,expected)
        except core.SetupError as exc:
            self.message(str(exc))
            return False
        except (ValueError,OSError,RuntimeError):
            self.message("Could not save. Choose a writable folder with Save As. Edits retained.")
            return False
        return self._saved(path,stamp)

    def _saved(self,path,stamp):
        self.publication=None
        self.recovery_issue=False
        self.saved=self.origin_doc=self.doc
        self.saved_stock=self.stock
        self.saved_pin=self.pin
        self.origin_label="Review receipt" if path.suffix.lower()==".qbrief" else "Saved setup"
        self.file_digest=stamp
        self.path=self._setup_source=path
        self.message()
        self._state()
        return True

    def pair_request(self):
        d=self.doc
        return solid_overlap.request(d.primary.index,d.pose(),0,d.fixture.mesh["bounds"])

    def assess(self):
        d=self.doc
        if self.job or self.draft or not d or not d.fixture:
            return False
        request=self.pair_request()
        reader=self.reader
        self.result=None
        def accept(result):
            if self.doc is d and result.request_id==sha256(self.pair_request()).hexdigest():
                self.result=result
        return self._start("Checking the static pair…",
            lambda c:solid_overlap.assess(request,d.primary.raw,d.fixture.raw,reader,c),accept)

    def _verdict(self):
        result=self.result
        if not self.doc or not self.doc.fixture:
            return
        if self.draft or not result:
            value="Static pair · Unassessed"
        elif result.kind=="separated":
            value=f"{core.display(result.gap_mm,self.doc.units)} {self.doc.units} minimum gap"
        elif result.kind=="overlap":
            v=result.shared_mm3/float(core.FACTORS[self.doc.units])**3
            value=f"{v:.6g} {self.doc.units}³ shared volume"
        elif result.kind=="uncertain":
            value="Near contact · Uncertain"
        else:
            value="Unassessed · "+result.reason
        self.verdict.setText(value)
        self.verdict.setToolTip("Selected pose only. Results are recomputed on request.")

    def _drop_path(self,event):
        if self.job or self.publication or self.desk.busy:
            return None
        urls=event.mimeData().urls()
        if len(urls)==1 and urls[0].isLocalFile() and not urls[0].host():
            path=urls[0].toLocalFile()
            if Path(path).is_absolute():
                return path
        return None

    def dragEnterEvent(self,event):
        if self._drop_path(event):
            event.acceptProposedAction()
            if self.home.isVisible() and self.reader:
                self.home.dragging(True)

    def dragLeaveEvent(self,event):
        if self.reader:
            self.home.dragging(False)
        super().dragLeaveEvent(event)

    def dropEvent(self,event):
        if self.reader:
            self.home.dragging(False)
        path=self._drop_path(event)
        if path and self.open_path(path,preview=True):
            event.acceptProposedAction()

    def closeEvent(self,event):
        desk=self.desk
        if desk.folders.busy or not self.tools.pair.confirm_transition():
            event.ignore()
            return
        if self.job:
            self.cancel()
        desk.pause()
        if self.catalog.dirty:
            self._activate("catalog")
            if not self.catalog.confirm_close():
                event.ignore()
                return
        if self.dirty:
            self._activate("setup")
            # Closing keeps an owned working copy. Unapplied edits or a storage
            # failure still require the normal explicit save/discard decision.
            protected=self.local_copy and not self.recovery_issue and not self.draft
            if protected and not self._check_current():
                event.ignore()
                return
            if not protected and not self.confirm_leave():
                event.ignore()
                return
        if not desk.confirm_reference() or not desk.part_panel.confirm_review():
            event.ignore()
            return
        if self.parked_mill:
            if not self.parked_mill.confirm_close():
                event.ignore()
                return
            self.parked_mill.deleteLater()
            self.parked_mill=None
        if self.recovery:
            self.recovery.release()
        self.simulation.fixture.cancel()
        self.simulation.motion.cancel()
        desk.part_requests.cancel()
        desk.suspend()
        event.accept()

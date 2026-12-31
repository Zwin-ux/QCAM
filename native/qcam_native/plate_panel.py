"""Design on a verified through plate, with a separate replayable timeline."""
from pathlib import Path
from threading import Event, Thread

from qcam_core import part, plate_edit, plate_faces, plate_history, plate_project, plate_slots
from qcam_core import setup_project as core
from .plate_canvas import PlateCanvas, _number
from .stock_balance import StockBalance, cubic
from .stock_view import StockView
from .navigation import brand, CommandDialog, key
from .instruments import leader
from .picker import outside_app
from .design import PLATE_BREAK
from .qt_compat import Qt, QtCore as C, QtGui as G, QtWidgets as W, Signal, QShortcut
from .setup_widgets import action, box, geometry_icon, label, rule, ContextLabel, WorkspaceDialog
from .studio import decorate, icon


_PROJECT_TIP = "Save the original STEP, edit history, current step and retained redo steps."


class Dimension(W.QDoubleSpinBox):
    def textFromValue(self, value):
        return self.locale().toString(value, "f", 6).rstrip("0").rstrip(self.locale().decimalPoint())


class RevisionStock(StockView):
    """Display the result without allowing stock clicks to change the edit target."""
    selected=None

    def _draw(self,p):
        super()._draw(p)
        self.callout=None
        i=self.selected
        if i is None or not 0<=i<len(self._hits):
            return
        rim=self._hits[i]
        area=C.QRectF(self.rect()).adjusted(8,42,-8,-57)
        side=1 if rim.boundingRect().center().x()<self.width()*.62 else -1
        points=[rim.pointAtPercent(k/80) for k in range(80)]
        anchor=max((pt for pt in points if area.contains(pt)),key=lambda pt:side*pt.x(),default=None)
        if anchor is not None:
            c=self.study.choices[i]
            text=("W " if c.slot else "Ø")+_number(c.hole.diameter)+" mm"
            p.strokePath(rim,G.QPen(G.QColor("#103cf2"),2))
            self.callout=leader(p,anchor,text,area,ink="#103cf2",side=side,
                                obstacles=self.avoid_labels(),
                                rim=[pt for pt in points if area.contains(pt)])


def _elastic(widget):
    widget.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Preferred)
    return widget


class PlateDialog(WorkspaceDialog):
    """The active review stays on its imported STEP. Save only to new destinations."""
    ready = Signal(object, object, str)

    def __init__(self, sim, history=None, *,
                 slot_offer: tuple[plate_slots.Target, float] | None = None):
        if slot_offer is not None and history is not None:
            raise ValueError("Review a terminal proposal on a new plate history.")
        super().__init__(sim.host)
        self.sim, self.source, self.study = sim, sim.source, sim.study
        self.document = sim.host.doc
        self.generation = sim.host.generation
        if history is None:
            history = plate_history.History.begin(sim.source, sim.study)
        if (not self._current() or history.original.body is not self.source
                or history.original.study != self.study):
            raise ValueError("Reopen this plate with its original study.")
        target = None
        if slot_offer is not None:
            if type(slot_offer) is not tuple or len(slot_offer) != 2:
                raise ValueError("Review a terminal proposal for one through slot.")
            signature, length_mm = slot_offer
            if type(length_mm) not in (int, float) or not 0 < length_mm <= 100000:
                raise ValueError("Enter a finite overall length in mm.")
            target = plate_slots.locate(history.original.study, signature)
        elif history.cursor and history.current.change.kind == "slot":
            # Reopen the verified slot at the saved cursor. A replay can
            # reorder the occurrences, so never reuse an opening number.
            try:
                target = history.current.change.locate_opening(history.current.study)
            except ValueError:
                target = None
        self.history = history
        self.saved = (history.states, history.cursor)
        self.job = self.step = self.target = None
        self._rebuild_input = None
        self._incomplete_length = False
        self.exiting = False
        self.ready.connect(self._receive, Qt.QueuedConnection)
        self.setWindowTitle("Plate design")
        self.resize(min(1380, max(900,sim.host.width()-24)), min(890,max(605,sim.host.height()-32)))
        col = box(self, spacing=0)
        self._header(col)
        self._toolbar(col)
        row = box(horizontal=True, spacing=0)
        self._model(row)
        self.canvas = PlateCanvas()
        self.canvas.setObjectName("canvas")
        self.canvas._fit.setAutoDefault(False)
        self.canvas.sidePicked.connect(self.select)
        self.canvas.picked.connect(self.select)
        self.canvas.offsetDragged.connect(self._drag)
        self.preview=RevisionStock()
        self.preview.add_cameras()
        self.preview.setAccessibleName("Read-only final stock for this history step")
        self.preview._fit.setAutoDefault(False)
        self.views=W.QStackedWidget()
        self.views.addWidget(self.canvas)
        self.views.addWidget(self.preview)
        row.addWidget(self.views,1)
        self._inspector(row)
        col.addLayout(row,1)
        footer = W.QWidget()
        footer.setObjectName("statusBar")
        foot = box(footer,True,(14,6,14,6),12)
        self.status = ContextLabel("", "muted", Qt.ElideRight)
        self.summary = label("", "muted")
        foot.addWidget(self.status,1)
        foot.addWidget(self.summary)
        col.addWidget(footer)
        self._layout_widths()
        self._show(target, initial=True)
        if slot_offer is not None:
            if self.slot_outline is None:
                raise ValueError(self.slot_issue or "Reopen the plate before previewing the slot.")
            with C.QSignalBlocker(self.amount), C.QSignalBlocker(self.amount.lineEdit()):
                self.amount.setValue(length_mm)
            value = self.amount.value()
            if value <= self.initial:
                raise ValueError("Enter a larger overall length in mm.")
            self._proposal_length = value
            self._preview()
        if len(history.states) > 1:
            self._notice(f"Restored {self._history_position()}. All steps verified.")
        self.amount.setFocus()
        self.amount.selectAll()

    def _header(self, col):
        top = W.QWidget()
        top.setObjectName("workBar")
        bar = box(top,True,(16,9,12,9),9)
        brand(bar)
        bar.addWidget(label("Design    /    Plate","heading"))
        bar.addWidget(label("›","separator"))
        self.filename = ContextLabel("", "")
        self.filename.setToolTip(self.source.name)
        bar.addWidget(self.filename,1)
        self.commands = action("", self.search, "commands", "Find a plate command   " + key("Ctrl+K"))
        bar.addWidget(decorate(self.commands, "search"))
        self.command_key = QShortcut(G.QKeySequence("Ctrl+K"), self)
        self.command_key.activated.connect(self.search)
        self.save_step = action("Save STEP copy…", lambda:self._choose(False), "line")
        self.save_step.setToolTip("Save the current verified solid as a separate STEP")
        self.save_step.setAccessibleDescription(self.save_step.toolTip())
        self.save_project = action("Save plate project…", lambda:self._choose(True), "main")
        self.save_project.setShortcut("Ctrl+S")
        bar.addWidget(self.save_step)
        bar.addWidget(decorate(self.save_project, "save", "#ffffff"))
        self.close_button = action("", self.reject, tip="Close plate design")
        bar.addWidget(decorate(self.close_button, "close", "#303847",18))
        col.addWidget(top)

    def _toolbar(self, col):
        tools = W.QWidget()
        tools.setObjectName("viewBar")
        bar = box(tools, True, (9,5,9,5), 4)
        self.tree_toggle = action("Model", self._panels, tip="Show model and edit history")
        self.inspect_toggle = action("Inspector", self._panels, tip="Show edit controls")
        for toggle in (self.tree_toggle,self.inspect_toggle):
            toggle.setCheckable(True)
            toggle.setChecked(True)
        self.tree_toggle.setShortcut("Ctrl+Alt+M")
        self.inspect_toggle.setShortcut("Ctrl+Alt+I")
        bar.addWidget(decorate(self.tree_toggle,"tree"))
        bar.addWidget(rule(True))
        self.undo = action("Undo", lambda:self.seek(self.history.cursor-1))
        self.redo = action("Redo", lambda:self.seek(self.history.cursor+1))
        self.undo.setShortcut("Ctrl+Z")
        self.redo.setShortcut("Ctrl+Shift+Z")
        bar.addWidget(decorate(self.undo, "undo"))
        bar.addWidget(decorate(self.redo, "redo"))
        bar.addWidget(rule(True))
        self.mode = _elastic(label("", "muted"))
        bar.addSpacing(8)
        bar.addWidget(self.mode,1)
        self._edit_request = None
        self.compare_button = action("Compare edits…", self._compare_edits)
        self.compare_button.setToolTip("See where verified edits added and removed material")
        self.compare_button.setAccessibleDescription(self.compare_button.toolTip())
        self.compare_button.pressed.connect(self._capture_edits)
        bar.addWidget(decorate(self.compare_button, "compare"))
        self.preview_button=action("Final stock",self._toggle_stock,tip="Show modeled stock at this history step")
        self.preview_button.setCheckable(True)
        bar.addWidget(decorate(self.preview_button,"layers"))
        self.cam = action("CAM features", self._features, tip="Review cutter coverage on this plate")
        bar.addWidget(decorate(self.cam,"bore"))
        bar.addWidget(rule(True))
        bar.addWidget(decorate(self.inspect_toggle,"inspector"))
        col.addWidget(tools)

    def _model(self, row):
        self.sidebar = W.QWidget()
        col = box(self.sidebar,margins=(9,16,8,11),spacing=8)
        col.addWidget(label("  MODEL", "eyebrow"))
        self.tree = W.QTreeWidget()
        self.tree.setAccessibleName("Plate sides and openings")
        self.tree.setHeaderHidden(True)
        self.tree.setIndentation(14)
        self.tree.setUniformRowHeights(True)
        self.tree.currentItemChanged.connect(self._pick_item)
        col.addWidget(self.tree,3)
        col.addWidget(rule())
        col.addSpacing(3)
        self.edits = label("  HISTORY", "eyebrow")
        col.addWidget(self.edits)
        self.timeline = W.QListWidget()
        self.timeline.setIconSize(C.QSize(16,16))
        self.timeline.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.timeline.setTextElideMode(Qt.ElideMiddle)
        self.timeline.setAccessibleName("Edit history")
        self.timeline.setToolTip("Choose a state to view it. Double-click an edit to revise and replay.")
        self.timeline.currentRowChanged.connect(self.seek)
        self.timeline.itemDoubleClicked.connect(lambda _:self.revise())
        col.addWidget(self.timeline,2)
        self.revise_button = action("Revise step…", self.revise, "line")
        col.addWidget(decorate(self.revise_button,"sketch"))
        row.addWidget(self.sidebar)
        self.left_rule = rule(True)
        row.addWidget(self.left_rule)

    def _inspector(self,row):
        self.right_rule = rule(True)
        row.addWidget(self.right_rule)
        self.inspector = W.QScrollArea()
        self.inspector.setWidgetResizable(True)
        self.inspector.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.inspectors=W.QStackedWidget()
        self.inspector.setWidget(self.inspectors)
        content = W.QWidget()
        self.inspectors.addWidget(content)
        col = box(content,margins=(16,17,16,15),spacing=9)
        self.step_label = label("", "eyebrow")
        self.heading = label("", "big")
        self.detail = label("", "muted", True)
        col.addWidget(self.step_label)
        col.addWidget(self.heading)
        col.addWidget(self.detail)
        col.addSpacing(5)
        col.addWidget(rule())
        col.addSpacing(4)
        self.field_label = label("", "heading")
        col.addWidget(self.field_label)
        line = box(horizontal=True)
        self.amount = Dimension()
        self.amount.setDecimals(6)
        self.amount.setSingleStep(.1)
        self.amount.setSuffix(" mm")
        self.amount.setMinimumHeight(36)
        self.amount.setSizePolicy(W.QSizePolicy.Ignored,W.QSizePolicy.Fixed)
        self.field_label.setBuddy(self.amount)
        self.amount.valueChanged.connect(self._preview)
        self.amount.lineEdit().textChanged.connect(self._length_text_changed)
        self.reverse = action("", self._reverse,"line","Reverse the offset")
        self.reverse.setFixedSize(36,36)
        line.addWidget(self.amount,1)
        line.addWidget(decorate(self.reverse,"compare",size=17))
        col.addLayout(line)
        self.hint = label("", "muted", True)
        col.addWidget(self.hint)
        self.numbers = []
        for title in ("Size","Volume","Coverage"):
            pair = box(horizontal=True)
            name = label(title,"muted")
            data = label("", "selected")
            data.setAlignment(Qt.AlignRight|Qt.AlignVCenter)
            pair.addWidget(name)
            pair.addWidget(_elastic(data),1)
            self.numbers.append((name,data))
            col.addLayout(pair)
        col.addSpacing(3)
        self.message = label("", "muted", True)
        col.addWidget(self.message)
        col.addStretch()
        self.apply_button = action("Rebuild plate", self.rebuild, "main")
        self.apply_button.setMinimumHeight(36)
        self.apply_button.setDefault(True)
        self.cancel_button = action("Cancel", self.cancel, "line")
        col.addWidget(self.apply_button)
        col.addWidget(self.cancel_button)
        result=W.QWidget()
        self.inspectors.addWidget(result)
        detail=box(result,margins=(14,16,14,14),spacing=9)
        self.revision=label("","eyebrow",True)
        self.coverage=label("","heading",True)
        self.balance=StockBalance()
        self.difference=label("","muted",True)
        self.library=label("","muted",True)
        for widget in (self.revision,self.coverage,self.library,rule(),self.balance,rule(),
                       self.difference):
            detail.addWidget(widget)
        detail.addStretch()
        detail.addWidget(label("Nominal geometry only. No toolpath or machine clearance check.","muted",True))
        detail.addWidget(decorate(action("Back to plate",self.preview_button.click,"line"),"plate"))
        row.addWidget(self.inspector)

    def _panels(self):
        self.sidebar.setVisible(self.tree_toggle.isChecked())
        self.left_rule.setVisible(self.tree_toggle.isChecked())
        self.inspector.setVisible(self.inspect_toggle.isChecked())
        self.right_rule.setVisible(self.inspect_toggle.isChecked())
        if self.preview_button.isChecked():
            self.preview.setFocus()
        elif self.inspect_toggle.isChecked():
            self.amount.setFocus()
        else:
            self.canvas.setFocus()

    def _layout_widths(self):
        self.sidebar.setFixedWidth(193 if self.width()<PLATE_BREAK else 222)
        self.inspector.setFixedWidth(254 if self.width()<PLATE_BREAK else 278)

    def resizeEvent(self,event):
        super().resizeEvent(event)
        self._layout_widths()
        self._caption()

    def _current(self):
        host = self.sim.host
        return (host.simulation is self.sim and self.sim.active
                and self.sim.study is self.study and self.sim.source is self.source
                and self.sim.library is self.study.library and host.doc is self.document
                and self.document is not None and self.document.primary is self.source
                and host.generation == self.generation and not host.job and not host.publication)

    def _caption(self):
        dirty = self.dirty()
        self.filename.setText(("•   " if dirty else "") + self.source.name)

    def dirty(self):
        states, cursor = self.saved
        return self.history.states is not states or self.history.cursor != cursor

    def _notice(self,text,warning=False):
        self.status.setText(text)
        self.status.setAccessibleName(text)
        self.status.setToolTip(text)
        self.status.setStyleSheet("color:#a43e21" if warning else "")

    def _history_position(self):
        cursor, count = self.history.cursor, len(self.history.states)-1
        redo = count - cursor
        return f"step {cursor} of {count} · {redo} redo {'step' if redo == 1 else 'steps'}"

    def _show(self, target=None, *, initial=False):
        hist = self.history
        self.state = hist.states[self.step-1] if self.step else hist.current
        self.canvas.show_state(self.state)
        with C.QSignalBlocker(self.timeline):
            self.timeline.clear()
            for i,s in enumerate(hist.states):
                caption = f"{i:02d}   "+" ".join(s.change.label.split()) if i else "Original STEP"
                glyph = "setup" if not i else "plate" if s.change.kind == "move" else "bore"
                if i and s.change.kind == "slot":
                    # Retain the leading digits even in the compact Model column.
                    item = W.QListWidgetItem(geometry_icon("Slot"), f"{i:02d}   Slot\n{_number(s.change.value)} mm")
                else:
                    item = W.QListWidgetItem(icon(glyph),caption)
                item.setData(Qt.AccessibleTextRole,caption)
                item.setToolTip(caption)
                if i>hist.cursor:
                    item.setForeground(G.QColor("#73839b"))
                self.timeline.addItem(item)
            self.timeline.setCurrentRow(hist.cursor)
        self.edits.setText(f"  HISTORY    {hist.cursor} / {len(hist.states)-1}")
        study = self.state.study
        with C.QSignalBlocker(self.tree):
            expanded = any(i.isExpanded() for i in getattr(self,"groups",())[1:])
            self.tree.clear()
            self.items = {}
            self.groups = []
            def group(text):
                node = W.QTreeWidgetItem(self.tree, [text])
                node.setFlags(Qt.ItemIsEnabled)
                node.setExpanded(True)
                self.groups.append(node)
                return node
            def add(parent, text, glyph, key, description=None):
                item = W.QTreeWidgetItem(parent,[text])
                item.setData(0,Qt.UserRole,key)
                item.setToolTip(0,description or text)
                if description:
                    item.setData(0,Qt.AccessibleDescriptionRole,description)
                item.setIcon(0,geometry_icon(glyph))
                self.items[key] = item
            sides = group("Side faces   ·   4")
            surfaces = self.state.surfaces
            for side in surfaces:
                add(sides, "Face   "+side.name, "face", side.name)
            for slot,name in ((False,"Bores"),(True,"Slots")):
                members = [(i,c) for i,c in enumerate(study.choices) if bool(c.slot)==slot]
                if not members:
                    continue
                node = group(f"{name}   ·   {len(members)}")
                for i,c in members:
                    h = c.hole
                    width = _number(h.diameter)
                    description = (f"Slot {i+1}, width {width} mm, overall length "
                                   f"{_number(h.diameter+h.span)} mm") if slot else None
                    add(node,f"{i+1:02d}    "+("W " if slot else "Ø")+width,
                        "Slot" if slot else "Bore segment", i, description)
                node.setExpanded(expanded)
        self._caption()
        sizes = " × ".join(_number(d) for d in self.state.body.mesh["size"])
        self.summary.setText(f"{sizes} mm     ·     {len(study.choices)} openings")
        if initial and target is None:
            target = surfaces[0].name
        self._set_target(target if target in self.items else None)
        if self.preview_button.isChecked():
            self._toggle_stock(refresh=True)

    def _toggle_stock(self,refresh=False):
        state=self.state
        s=state.study
        enabled=self.preview_button.isChecked()
        error=""
        if enabled:
            try:
                if (self.job or self._pending() or not self._current() or self.history.current is not state
                        or self.canvas.study is not s or s.library is not self.study.library
                        or state.stock!=plate_faces.validated(state.body,s)):
                    raise ValueError
                v=self.preview
                source=v if v.study is not None else self.canvas
                pose=source.camera_pose()
                if not v.bind(s,state.stock,state.body):
                    raise ValueError
                # Follow the same STEP axes across near-square rebuilds and
                # reversible changes to the order in which rims were read.
                v._normal,v._u,v._v=self.canvas._orientation
                v._width,v._height,v._depth=self.canvas._width,self.canvas._height,self.canvas._depth
                v._allowance=0.
                v.restore_camera(pose)
                v.selected=self.target if type(self.target) is int else None
                v.set_frame(len(s.choices)-1,1.)
            except ValueError:
                enabled=False
                error="Stock unavailable for this revision. Check the source, library and pending edits."
                self.preview_button.setChecked(False)
        self.views.setCurrentWidget(self.preview if enabled else self.canvas)
        self.inspectors.setCurrentIndex(int(enabled))
        if enabled:
            self.revision.setText(f"STEP {self.history.cursor:02d}    ·    {state.body.key[5:17]}")
            self.coverage.setText(f"{s.simulated} of {len(s.choices)} covered")
            self.library.setText(self.library.fontMetrics().elidedText(s.library.name,Qt.ElideMiddle,190))
            self.library.setToolTip(s.library.name)
            self.balance.bind(state.stock)
            initial=self.history.original.stock
            lines=[]
            for title,value in (("Solid",state.stock.target-initial.target),
                                ("Excess",state.stock.unresolved-initial.unresolved)):
                # Different summation orders can differ by a few ulps after
                # reimport. Suppress sub-resolution noise in this delta only.
                if abs(value)<1e-7:
                    value=0.
                sign="+" if value>0 else ""
                lines.append(f"{title}    {sign}{cubic(value)} mm³")
            self.difference.setText("Change from original\n"+"\n".join(lines))
            if not refresh:
                self.inspect_toggle.setChecked(True)
                self._panels()
            self._notice("Read-only result. Choose a history step to compare.")
        else:
            self.preview.clear()
            self.canvas.setFocus()
            self._notice(error or "Choose a plate edge or an opening.",bool(error))
        self._enable()

    def _pick_item(self, item, previous):
        if item and item.data(0,Qt.UserRole) is not None:
            self.select(item.data(0,Qt.UserRole))

    def select(self, target):
        if self.preview_button.isChecked() and not self.job:
            self.preview_button.setChecked(False)
            self._toggle_stock()
        if self.job or self._pending():
            with C.QSignalBlocker(self.tree):
                self.tree.setCurrentItem(self.items.get(self.target))
            if not self.job and target!=self.target:
                self._notice("Finish the revision before changing selection." if self.step else
                             "Rebuild or discard the preview to change selection.",True)
                if not self.inspect_toggle.isChecked():
                    self.inspect_toggle.setChecked(True)
                    self._panels()
            return
        if target in self.items:
            self._set_target(target)

    def _set_target(self,target):
        change = None
        if self.step:
            change = self.history.states[self.step].change
        self.target = target
        with C.QSignalBlocker(self.tree):
            item = self.items.get(target)
            if item is not None:
                item.parent().setExpanded(True)
            self.tree.setCurrentItem(item)
            if item is not None:
                self.tree.scrollToItem(item)
        side = isinstance(target,str)
        self.side = plate_faces.select(self.state.surfaces,target) if side else None
        self.choice = self.state.study.choices[target] if type(target) is int else None
        self.slot = self.choice.hole if self.choice and self.choice.slot else None
        self.slot_issue = ""
        self.slot_outline = None
        self._slot_origin = None
        self._proposal_length = None
        if side:
            heading, name, measured = "Move face", "Offset", 0.
            detail = f"Face {target}    ·    {_number(self.side.area)} mm²\nOutward along {target}"
            hint = f"Trim less than {_number(self.side.clearance)} mm to keep the nearest opening."
        elif self.slot is not None:
            h = self.slot
            heading, name, measured = "Lengthen slot", "Overall length", h.diameter+h.span
            detail = f"Opening {target+1}    ·    {_number(h.depth)} mm deep\nWidth    {_number(h.diameter)} mm"
            hint = "Width and center stay fixed."
            try:
                signature = plate_slots.target(self.choice)
                if plate_slots.locate(self.state.study, signature) != target:
                    raise ValueError("Select the slot again.")
                self.slot_outline = plate_slots.Outline.from_history(self.state)
            except ValueError as exc:
                self.slot_issue = str(exc)
            # A new row number is meaningful only if the saved slot frame
            # resolves uniquely on both sides of this exact history step.
            if not self.step and self.history.cursor and self.state.change.kind == "slot":
                change = self.state.change
                try:
                    if change.locate_opening(self.state.study) == target:
                        prior = self.history.states[self.history.cursor - 1]
                        self._slot_origin = change.locate_opening(prior.study)
                except ValueError:
                    pass
        elif self.choice is not None:
            h = self.choice.hole
            heading, name, measured = "Enlarge bore", "Diameter", h.diameter
            detail = f"Opening {target+1}    ·    {_number(h.depth)} mm deep\nDiameter    Ø{_number(h.diameter)} mm"
            hint = f"Increase the diameter above {_number(h.diameter)} mm."
        else:
            heading, name, measured = "Select an opening", "", 0.
            detail = "Choose an opening in the model list or on the plate."
            hint = ""
        self.heading.setText(heading)
        self.detail.setText(detail)
        self.hint.setText(hint)
        self.field_label.setText(name)
        self.field_label.setVisible(bool(name))
        self.amount.setVisible(bool(name))
        self.amount.setAccessibleName(name+" in millimeters" if name else "")
        self.reverse.setVisible(side)
        with C.QSignalBlocker(self.amount), C.QSignalBlocker(self.amount.lineEdit()):
            self.amount.setRange(-100000 if side else 0,100000)
            self.amount.setValue(change.value if change else measured)
            # Compare in the editor's precision, even for imported fractions.
            self.initial = self.amount.value()
        self._preview()
        if side:
            self._notice("Drag the blue arrow or enter an offset. Hold Shift for 0.01 mm.")
        elif self.slot_issue:
            self._notice(self.slot_issue,True)
        elif self.slot is None:
            self._notice("Select a side, bore or slot in the view or model list.")

    def _pending(self):
        return bool(self.step or self._incomplete_length or self.amount.value()!=self.initial)

    def _enable(self):
        busy = self.job is not None
        changing = bool(self.step)
        pending = self._pending()
        navigate = not busy and not pending
        current = self._current()
        editor = self.target is not None and not self.slot_issue
        result=self.preview_button.isChecked()
        self.amount.setEnabled(editor and current and not busy and not result)
        self.reverse.setEnabled(current and not busy and not result)
        self.preview_button.setEnabled(navigate and current and self.canvas.study is self.state.study)
        self.inspect_toggle.setEnabled(not pending and not busy)
        if (pending or busy) and not self.inspect_toggle.isChecked():
            self.inspect_toggle.setChecked(True)
            self._panels()
        for w in (self.timeline,self.tree,self.canvas):
            w.setEnabled(not busy if w is self.canvas else navigate)
        count = len(self.history.states)-1
        self.undo.setEnabled(navigate and self.history.cursor>0)
        self.redo.setEnabled(navigate and self.history.cursor<count)
        self.revise_button.setEnabled(self.undo.isEnabled())
        self.cancel_button.setVisible(busy or pending)
        self.cancel_button.setText("Cancel rebuild" if busy else "Leave revision" if changing else "Discard preview")
        self.cancel_button.setEnabled(not busy or not self.job.is_set())
        self.apply_button.setText("Rebuilding…" if busy else "Rebuild history" if changing else "Rebuild plate")
        self.apply_button.setAccessibleName(self.apply_button.text())
        self.apply_button.setEnabled(False)
        can_save = navigate and current and self.canvas.study is self.state.study
        explanation = ("Wait for the rebuild to finish." if busy else
                       "Rebuild or discard the preview before saving." if pending else
                       "Reopen the plate with its original Fusion library." if not current else
                       "Verify an edit before saving a plate project." if not count else "")
        project_tip = f"{_PROJECT_TIP} {explanation}".rstrip()
        self.save_project.setToolTip(project_tip)
        self.save_project.setAccessibleDescription(project_tip)
        self.save_project.setEnabled(can_save and count>0)
        self.save_step.setEnabled(can_save and not result and self.history.cursor>0)
        self.cam.setEnabled(navigate and current)
        self.compare_button.setEnabled(self._compare_ready())
        self.mode.setText(f"Stock    /    Step {self.history.cursor} of {count}" if result else
                          f"Revise step {self.step}    /    Later steps replay" if changing else
                          "Preview    /    Rebuild or discard" if pending else
                          "Original STEP    /    Select side or opening" if not count else
                          f"Original STEP    /    Step 0 of {count}" if not self.history.cursor else
                          f"Rebuilt STEP    /    Step {self.history.cursor} of {count}")
        guidance = ("Rebuild or discard the preview to change selection." if pending and not changing
                    else self.mode.text())
        self.mode.setToolTip(guidance)
        self.mode.setAccessibleDescription(guidance)

    def _reverse(self):
        self.amount.setValue(-self.amount.value())

    def _compare_ready(self):
        return (not self.exiting and not self.job and not self._pending()
                and self._current() and self.history.cursor > 0
                and self.history.current is self.state and self.canvas.study is self.state.study
                and self.state.study.library is self.study.library
                and (not self.preview_button.isChecked() or self.preview.study is self.state.study)
                and self.sim.host.reader is not None)

    def _capture_edits(self):
        self._edit_request = self.history if self._compare_ready() else None

    def _compare_edits(self):
        from .plate_difference import PlateDifferenceDialog
        requested, self._edit_request = self._edit_request, None
        button = self.compare_button
        if (requested is not self.history or not self._compare_ready()
                or not button.isVisible() or not button.isEnabled()
                or W.QApplication.activeModalWidget() not in (None, self)):
            return
        dialog = PlateDifferenceDialog(self)
        try:
            dialog.exec()
        finally:
            dialog.deleteLater()
            if (button.isVisible() and button.isEnabled() and self._current()
                    and W.QApplication.activeWindow() in (None, self)):
                button.setFocus(Qt.OtherFocusReason)

    def actions_here(self):
        items = (
            ("Compare edits…  ·  Material changes", self.compare_button),
            ("Final stock", self.preview_button),
            ("CAM features", self.cam),
            ("Revise step…", self.revise_button),
            ("Undo", self.undo), ("Redo", self.redo),
            ("Save plate project…", self.save_project),
            ("Save STEP copy…", self.save_step),
            (self.apply_button.text(), self.apply_button),
            (self.cancel_button.text(), self.cancel_button),
            ("Model and history", self.tree_toggle),
            ("Inspector", self.inspect_toggle),
        )
        for title, button in items:
            if (button.isVisibleTo(self) and button.isEnabled()
                    and (button is not self.compare_button or self._compare_ready())):
                yield title, button, "Plate"

    def search(self):
        if (not self.isVisible() or self.exiting or not self._current()
                or W.QApplication.activeModalWidget() not in (None, self)):
            return
        history, state, reader = self.history, self.state, self.sim.host.reader
        pending = (self.job, self.target, self.step, self.amount.text(), self.preview_button.isChecked())
        dialog = CommandDialog(self, list(self.actions_here()))
        try:
            if (dialog.exec() and dialog.selected in self.actions_here()
                    and self.isVisible() and not self.exiting and self._current()
                    and history is self.history and state is self.state and reader is self.sim.host.reader
                    and pending == (self.job, self.target, self.step, self.amount.text(), self.preview_button.isChecked())):
                dialog.selected[1].click()
        finally:
            dialog.deleteLater()

    def _features(self):
        if self.job or self.step or not self.cam.isEnabled() or not self._current():
            return
        from .feature_browser import FeatureBrowser
        study = self.history.current.study
        dialog = FeatureBrowser(self, study=study, body=self.history.current.body,
                                initial=self.target if type(self.target) is int else 0)
        try:
            if (dialog.exec() and self._current() and not self.step and not self.job
                    and self.history.current.study is study and type(dialog.selection) is int):
                self.select(dialog.selection)
        finally:
            dialog.deleteLater()

    def _drag(self, value):
        if not self.job and self.side and not self.preview_button.isChecked():
            self.amount.setValue(value)

    def _length_text_changed(self):
        # Clearing a spin box can leave its previous numeric value in place
        # without a valueChanged signal.
        incomplete = self.slot is not None and not self.amount.hasAcceptableInput()
        if self._incomplete_length != incomplete:
            self._preview()

    def _preview(self):
        if self.job:
            return
        value = self.amount.value()
        s, side = self.state, self.side
        choice, slot = self.choice, self.slot
        self._incomplete_length = slot is not None and not self.amount.hasAcceptableInput()
        if self._incomplete_length or value != self._proposal_length:
            self._proposal_length = None
        self.step_label.setText(
            "Terminal proposal" if self._proposal_length is not None else
            f"REVISE STEP   {self.step:02d}" if self.step else "PLATE DESIGN"
        )
        delta = None
        ready = False
        repeated = self.step and abs(value-self.initial)<1e-7
        info = ""
        if side:
            name = "Span "+side.name[-1]
            old, new = side.span, side.span+value
        elif slot is not None:
            name = "Length"
            old, new = slot.diameter+slot.span,value
        elif choice is not None:
            name = "Bore"
            old, new = choice.hole.diameter,value
        else:
            name, old, new = "Size", None, None
        try:
            if self.target is None:
                info = "Choose the opening you want to edit."
            elif self.slot_issue:
                raise ValueError(self.slot_issue)
            elif self._incomplete_length:
                raise ValueError("Enter a larger overall length in mm.")
            elif side and not value:
                info = "Enter a signed offset or drag the arrow."
            elif slot is not None:
                if not self.step and value == self.initial:
                    info = ("Verified. Compare edits or save." if self._slot_origin is not None
                            else "Enter a longer overall length.")
                else:
                    anchor = self.history.states[self.step-1] if self.step else self.history.current
                    if s is not anchor or self.slot_outline is None or s.study.choices[self.target] is not choice:
                        raise ValueError("The plate changed. Select the slot again.")
                    plan = self.slot_outline.preview(s,self.target,value)
                    delta = -plan.removed_mm3
                    ready = not repeated
            elif not side and abs(new-old)<1e-5:
                info = ("Cutter row "+str(choice.tool.row)+"    ·    Ø"+_number(choice.tool.diameter)+" mm"
                        if choice.tool else choice.reason)
            elif repeated:
                info = "Change the value to replay this step."
            else:
                if side:
                    side.span_after(value)
                    delta = side.area*value
                else:
                    _, removed = plate_edit.preview(s.body,s.study,s.stock,self.target,value)
                    delta = -removed
                ready = True
            if ready and not self.step and self.history.cursor>=plate_history.MAX_EDITS:
                raise ValueError("History is full. Save the STEP copy to start another plate.")
        except ValueError as exc:
            issue = str(exc)
        else:
            issue = ""
        size = "—"
        if old is not None:
            size = _number(old)
            if (not self._incomplete_length and abs(old-new)>1e-7
                    and not (slot is not None and not self.step and value == self.initial)):
                size += " → "+_number(new)
            size += "\u00a0mm" if slot is not None else " mm"
        qty = f"{s.study.simulated} / {len(s.study.choices)}"
        volume = ("—" if delta is None else f"{delta:+.4g} mm³" if 0<abs(delta)<.0005
                  else f"{delta:+,.3f} mm³")
        values = ((name,size),("Proposed Δ" if slot is not None and delta is not None else "Volume Δ",volume),
                  ("Current coverage",qty))
        self.numbers[0][1].setWordWrap(slot is not None)
        for (title,text),(l,r) in zip(values,self.numbers):
            l.setText(title)
            r.setText(text)
            r.setToolTip(text)
        if repeated and not issue:
            info = "Change the value to replay this step."
        elif ready and not issue:
            if self.step:
                info = f"Rebuild from step {self.step}. Keep the current history if any step fails."
            elif self.history.cursor+1<len(self.history.states):
                info = "A successful rebuild will replace the redo steps."
            else:
                info = "Rebuild and recheck the solid and cutter coverage."
        if slot is not None:
            prior = self._slot_origin
            remapped = prior is not None and prior != self.target and not issue and not self._pending()
            self.hint.setText("The dashed outline shows the proposed length." if delta is not None else
                              f"Same slot   ·   Opening {prior+1} → {self.target+1}" if remapped else
                              "Width and center stay fixed.")
            if self._pending():
                self._notice("Check the overall length before rebuilding." if issue else
                             "Proposed slot length. Rebuild to verify the solid.", bool(issue))
            elif prior is not None and not issue:
                self._notice(f"Verified step {self.history.cursor}. Compare the change or save a copy.")
            else:
                self._notice("Enter a larger overall length. The width and center stay fixed.")
        elif self._pending():
            self._notice("Check the proposed dimension." if issue else
                         "Proposed change. Rebuild to verify the solid.", bool(issue))
        self._message(issue or info, bool(issue))
        self.canvas.propose(self.target,value,not issue)
        self._enable()
        self.apply_button.setEnabled(ready and not issue and self._current())

    def _message(self,text,warning=False):
        self.message.setText(text)
        self.message.setStyleSheet("color:#ac361f" if warning else "")

    def _remap(self, study):
        if self.choice is None:
            return self.target
        if self.slot is not None:
            return plate_slots.locate(study,plate_slots.target(self.choice))
        return plate_edit.locate_opening(study,self.choice.hole)

    def _focus_edit(self):
        if self.amount.isEnabled() and self.inspect_toggle.isChecked():
            self.amount.setFocus()
            self.amount.selectAll()
        else:
            self.canvas.setFocus()

    def seek(self, position):
        if self.job or self._pending() or not 0<=position<len(self.history.states):
            with C.QSignalBlocker(self.timeline):
                self.timeline.setCurrentRow(self.history.cursor)
            return
        updated=self.history.seek(position)
        try:
            target = self._remap(updated.current.study)
        except ValueError:
            target = None
        self.history=updated
        self._show(target)
        if target is None:
            self._notice("Opening identity was ambiguous. Select it again in the model.",True)

    def revise(self):
        if self.job or self._pending() or not self.history.cursor or not self._current():
            return
        step = self.history.cursor
        change = self.history.current.change
        anchor = self.history.states[step-1]
        try:
            target = change.target if change.kind=="move" else change.locate_opening(anchor.study)
        except ValueError as exc:
            self._notice(str(exc),True)
            return
        if self.preview_button.isChecked():
            self.preview_button.click()
        self.step = step
        self._show(target)
        self.inspect_toggle.setChecked(True)
        self._panels()
        self._focus_edit()

    def cancel(self):
        if self.job:
            self.job.set()
            self.cancel_button.setEnabled(False)
            self._notice("Canceling rebuild…")
        elif self.step:
            try:
                target = self._remap(self.history.current.study)
            except ValueError:
                target = None
            self.step = None
            self._show(target)
            self._notice("Revision discarded. The plate is unchanged." if target is not None else
                         "Opening identity was ambiguous. Select it again in the model.",target is None)
            self._focus_edit()
        elif self._pending():
            with C.QSignalBlocker(self.amount), C.QSignalBlocker(self.amount.lineEdit()):
                self.amount.setValue(self.initial)
                if self._incomplete_length:
                    self.amount.lineEdit().setText(self.amount.textFromValue(self.initial)+self.amount.suffix())
            self._preview()
            self._notice("Preview discarded. The plate is unchanged.")
            self._focus_edit()

    def rebuild(self):
        if (self.job or not self._current() or not self.apply_button.isEnabled()
                or (self.slot is not None and not self.amount.hasAcceptableInput())):
            return
        hist, step, value = self.history, self.step, self.amount.value()
        try:
            if step:
                change = hist.states[step].change
            elif self.side:
                change = plate_history.Change("move",self.target,value)
            elif self.slot is not None:
                change = plate_history.Change.slot(self.choice,value)
                if change.locate_opening(self.state.study) != self.target:
                    raise ValueError("The selected slot changed. Select it again.")
            else:
                change = plate_history.Change.bore(self.choice,value)
        except ValueError as exc:
            self._message(str(exc),True)
            return
        reader = self.sim.host.reader
        self._rebuild_input = hist,self.state,step,self.target,value
        self.job = cancel = Event()
        self._enable()
        self._notice("Rebuilding the solid and checking cutter coverage…")
        self._message("Verifying STEP geometry…")

        def work():
            try:
                nxt = hist.revise(step,value,reader,cancel) if step else hist.apply(change,reader,cancel)
                try:
                    key = change.target if change.kind=="move" else change.locate_opening(nxt.current.study)
                except ValueError:
                    key = None
                result, text = (nxt,key), ""
            except (ValueError,part.PartError) as exc:
                result, text = None, str(exc)
            except Exception:
                result, text = None, "Cannot verify this edit. The previous history is unchanged."
            try:
                self.ready.emit(cancel,result,text)
            except RuntimeError:
                pass  # Window was closed. The worker has no publication path.
        Thread(target=work,daemon=True).start()

    def _receive(self, token, result, error):
        if token is not self.job or self.exiting:
            return
        hist, state, step, target, value = self._rebuild_input
        self.job = None
        self._rebuild_input = None
        current = (self._current() and self.history is hist and self.state is state
                   and self.step == step and self.target == target and self.amount.value() == value)
        if result is not None:
            nxt, _ = result
            current = (current and nxt.original is hist.original
                       and nxt.current.study.library is self.study.library
                       and nxt.current.study.source_key == nxt.current.body.key
                       and nxt.current.study.geometry == nxt.current.body.index.geometry_digest)
        if token.is_set() or not current or result is None:
            self._preview()
            reason = ("Rebuild canceled." if token.is_set() else
                      "The plate, edit or library changed. Reopen the plate." if not current else error)
            self._notice("History unchanged.",True)
            self._message(reason,True)
            self._focus_edit()
            return
        before = self.history.current.study
        self.history, key = result
        self.step = None
        self._show(key)
        now = self.history.current.study
        self._notice("Step verified. Select the opening again in the model." if key not in self.items else
                     f"Verified step {self.history.cursor}.   Cutter coverage   {before.simulated} → "
                     f"{now.simulated} of {len(now.choices)}.",key not in self.items)
        self._focus_edit()

    def _choose(self,project):
        hist, state = self.history, self.state
        if not self._can_publish(hist,state,project):
            return False
        name, _ = W.QFileDialog.getSaveFileName(
            self, "Save plate project" if project else "Save STEP copy",
            "Plate project.qplate" if project else "Edited plate.step",
            "Create Mill plate with original STEP (*.qplate)" if project else "STEP (*.step *.stp)",
            options=W.QFileDialog.DontConfirmOverwrite)
        if name:
            path = Path(name)
            if not path.suffix:
                path = path.with_suffix(".qplate" if project else ".step")
            return self.publish(path,project,expected=(hist,state))
        return False

    def _can_publish(self, hist, state, project):
        button = self.save_project if project else self.save_step
        return (not self.job and not self._pending() and not self.exiting and button.isEnabled()
                and self._current() and self.history is hist and self.state is state
                and hist.current is state and self.canvas.study is state.study
                and state.study.library is self.study.library
                and (not self.preview_button.isChecked() or (project and self.preview.study is state.study))
                and (len(hist.states) > 1 if project else hist.cursor > 0))

    def publish(self, path, project, *, expected=None):
        hist, state = expected if expected is not None else (self.history,self.state)
        if not self._can_publish(hist,state,project):
            self._notice("The plate or selection changed. Choose Save again." if expected is not None else
                         "Save is unavailable for this plate state.",True)
            return False
        shelf = self.sim.host.shelf
        suffixes = (".qplate",) if project else (".step",".stp")
        if (not path.is_absolute() or path.suffix.lower() not in suffixes or not outside_app(path)
                or (shelf and shelf.contains(path))):
            self._notice("Choose a fresh local name with the correct extension outside the app and drafts.",True)
            return False
        try:
            if not project:
                core.require(plate_faces.validated(state.body,state.study) == state.stock,
                             "The selected solid changed. Reopen or rebuild the plate before saving.")
            payload = plate_history.pack(hist) if project else state.body.raw
        except ValueError as exc:
            self._notice(str(exc),True)
            return False
        limit = plate_project.MAX_BYTES if project else core.STEP_LIMIT
        if not self._can_publish(hist,state,project):
            self._notice("The plate or selection changed. Choose Save again.",True)
            return False
        try:
            core._write_snapshot(path,payload,None,limit)
        except core.SetupError as exc:
            self._notice(str(exc),True)
            return False
        except OSError:
            # A cleanup error may arrive after the exclusive destination was linked.
            self._notice("Save unconfirmed. Check the destination and retry with a fresh name.",True)
            return False
        try:
            confirmed = core.read_bounded(path,limit) == payload
        except (core.SetupError,OSError):
            confirmed = False
        if not confirmed:
            self._notice("Save unconfirmed. Choose a fresh name to retry.",True)
            return False
        if not self._can_publish(hist,state,project):
            self._notice("The plate or selection changed. Choose a fresh name and save again.",True)
            return False
        if project:
            self.saved = hist.states,hist.cursor
            self._caption()
            self._notice(f"Saved {self._history_position()}. Reopen with the same Fusion library.")
        else:
            self._notice("Verified a separate STEP. Save the plate project to keep its edit history."
                         if self.dirty() else "Verified a separate STEP.")
        return True

    def keyPressEvent(self,event):
        if event.key()==Qt.Key_Escape and not event.modifiers() and (self.job or self._pending()):
            self.cancel()
            event.accept()
            return
        super().keyPressEvent(event)

    def done(self, code):
        if not self.exiting:
            pending = self._pending() or self.job is not None
            if pending or self.dirty():
                options = W.QMessageBox.Discard | W.QMessageBox.Cancel
                if not pending and self._can_publish(self.history,self.state,True):
                    options |= W.QMessageBox.Save
                message = ("Discard this preview and any unsaved plate history?" if pending else
                           "Save the plate history before closing?" if options & W.QMessageBox.Save else
                           "Discard the unsaved plate history and close Plate?")
                answer = W.QMessageBox.question(self,"Plate design",message,options,W.QMessageBox.Cancel)
                if answer==W.QMessageBox.Save:
                    if not self._choose(True):
                        return
                elif answer!=W.QMessageBox.Discard:
                    return
            self.exiting = True
            if self.job:
                self.job.set()
        super().done(code)

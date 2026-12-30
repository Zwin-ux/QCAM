"""Temporary measurements using analytical planes in the active STEP."""
from dataclasses import dataclass
from html import escape

from qcam_core import plane_measure
from qcam_core.setup_project import Body
from . import instruments
from .camera_controls import camera_strip, sync_projection
from .design import PLATE, PLATE_BREAK, PROJECTIONS
from .offset_panel import OffsetPanel
from .orbit_view import OrbitView, VIEWS, _entry_angles
from .qt_compat import Qt, QtCore as C, QtGui as G, QtWidgets as W, QShortcut, Signal
from .setup_widgets import WorkspaceDialog, action, box, label, rule
from .studio import decorate, icon


_CAPTION = "Measure planes…"
_OPEN_TIP = "Measure spacing and angle between flat faces, or inspect opening offsets"
_STALE = "The selection changed. Open Measure planes again."
_REOPEN = "The model or its references changed. Reopen the original STEP to measure again."
_MISSING = "Analytical planes unavailable. Reopen the original STEP."
_TOO_FEW = "This model has fewer than two planar faces."
_BUSY = "Finish the current edit or check to measure planes."
_PROJECTION = dict(zip(PROJECTIONS, ("Isometric", "Top", "Front", "Right")))
_ANGLES = {name: VIEWS[orientation] for name, orientation in _PROJECTION.items()}
_ACTIVATION_KEYS = (Qt.Key_Return, Qt.Key_Enter)


def _model(host):
    doc = host.doc
    if (doc is None or host.mode != "setup" or not host.brief_active
            or host.simulation.active or host.pages.currentWidget() is not host.editor
            or doc.view != "model" or doc.fixture is not None or doc.components):
        return None
    body = doc.primary
    if body.key.startswith("step:") and not body.assembly_v2 and "components" not in body.mesh:
        return body
    return None


def _availability(host, body):
    if (host.job or host.draft or host.restoring or host.publication is not None
            or host.desk.busy or host.tools.pair.active):
        return _BUSY
    # The display can report the number of plane records. Only a Session
    # verifies the actual receipt and makes these records selectable.
    if type(body.planes) is not bytes or not body.planes or not body.plane_stamp:
        return _MISSING
    count = 0
    for face in body.mesh["faces"]:
        if face["kind"] == "Plane":
            count += 1
            if count == 2:
                break
    if count < 2:
        return _TOO_FEW
    view = host.viewport
    if view._mesh is None or view.generation != host.generation or view._mode != "model":
        return _REOPEN
    return ""


def _control(panel):
    if panel.page == "summary" and panel.content.currentWidget() is panel.scroll:
        return panel.rows.get("planes")
    if panel.page == "faces" and panel.content.currentWidget() is panel.detail:
        return panel.measure_planes
    return None


def _selected(panel):
    if panel.page != "faces":
        return None, None
    row = panel.items.currentRow()
    item = panel.items.currentItem()
    if (panel.entries and 0 <= row < len(panel.entries)
            and item is not None and not item.isHidden()):
        return panel.entries[row], item
    return None, None


def _seed(host, body, row):
    if row is not None and row["kind"] == "Plane" and row["key"] == host.doc.selection:
        face_id = row["number"] - 1
        item = body.index.items.get(f"face:{face_id}")
        if (row["key"] == f"face:{face_id}" and item and item.face_ids == (face_id,)
                and tuple(row["face_ids"]) == (face_id,) and 0 <= face_id < len(body.mesh["faces"])
                and body.mesh["faces"][face_id]["kind"] == "Plane"
                and host.viewport._faces == frozenset((face_id,))):
            return face_id
    return None


def bind_button(host, button=None):
    """Capture the actual button and its context before mouse or key release."""
    request = None

    def press():
        nonlocal request
        request = offer(host, button)

    def follow():
        nonlocal request
        selected, request = request, None
        if selected is not None:
            activate(host, selected)

    if button is None:
        button = action(_CAPTION, follow, "line")
    else:
        button.clicked.connect(follow)
    button.pressed.connect(press)
    button.hide()
    button.setEnabled(False)
    return button


def sync(host):
    """Reflect eligibility and selection without opening a measurement session."""
    if not hasattr(host, "brief"):
        return
    panel = host.brief
    body = _model(host)
    control = _control(panel)
    reason = _availability(host, body) if body is not None and control is not None else ""
    visible = body is not None and control is not None
    context = (visible, not reason, host.inspector_button.isChecked(), panel.isVisibleTo(host))
    if panel._plane_context != context:
        panel._plane_context = context
        panel._plane_revision += 1
    summary = panel.rows.get("planes")
    detail = panel.measure_planes
    for button in (summary, detail):
        if button is not None:
            button.setVisible(visible and button is control)
            button.setEnabled(visible and button is control and not reason)
    show_reason = visible and bool(reason)
    panel.planes_reason.setVisible(show_reason and control is detail)
    panel.planes_reason.setText(reason if control is detail else "")
    if panel.planes_summary_reason is not None:
        panel.planes_summary_reason.setVisible(show_reason and control is summary)
        panel.planes_summary_reason.setText(reason if control is summary else "")
    dialog = panel._plane_dialog
    if dialog is not None and dialog.isVisible() and not _current(host, dialog._request):
        dialog.invalidate()
    if not visible:
        return
    if control is detail:
        row, _ = _selected(panel)
        face_id = _seed(host, body, row)
        caption = _CAPTION if face_id is None else f"Measure from F{face_id + 1}"
        control.setText(caption)
        control.setAccessibleName(caption)
    control.setToolTip(reason or _OPEN_TIP)
    control.setAccessibleDescription(reason or _OPEN_TIP)


def command(host):
    """Return the single enabled Measure planes button in this inspector."""
    panel = host.brief
    control = _control(panel)
    body = _model(host)
    if (control is not None and body is not None and host.inspector_button.isChecked()
            and control.isVisibleTo(host) and control.isEnabled() and not _availability(host, body)):
        return control
    return None


@dataclass(frozen=True, slots=True, eq=False)
class Request:
    window: W.QWidget
    button: W.QPushButton
    body: Body
    face: int | None
    objects: tuple
    revision: tuple

    def matches(self, current):
        return (self.face == current.face and self.revision == current.revision
                and len(self.objects) == len(current.objects)
                and all(a is b for a, b in zip(self.objects, current.objects)))


def offer(host, button):
    """Snapshot the exact active editor, view, model, and any visible face seed."""
    if button is None or button is not command(host):
        return None
    panel = host.brief
    doc = host.doc
    body = doc.primary
    viewport = host.viewport
    row, item = _selected(panel)
    objects = (host, button, host.editor, host.pages.currentWidget(), panel,
               panel.content.currentWidget(), doc, body, body.raw, body.mesh, body.index,
               body.planes, body.regions, viewport, viewport._mesh, row, item)
    revision = (panel.page, panel._plane_revision, doc.selection, host.review_epoch,
                host.generation, viewport.generation, host.scene_revision, viewport._mode,
                body.key, body.index.geometry_digest, body.plane_stamp)
    return Request(host, button, body, _seed(host, body, row), objects, revision)


def _current(host, request):
    if not isinstance(request, Request) or request.window is not host:
        return False
    current = offer(host, request.button)
    return current is not None and request.matches(current)


def activate(host, request, *, invoking=None):
    """Run the same guarded measurement from its button or Commands."""
    if W.QApplication.activeModalWidget() is not None:
        return False
    if not host.isVisible() or not _current(host, request):
        host.message(_STALE)
        return False
    initiating_control = host.commands if invoking is host.commands else request.button
    session = None
    dialog = None
    try:
        session = plane_measure.Session(request.body)
        if len(session.faces) < 2:
            raise ValueError(_TOO_FEW)
        dialog = PlaneDialog(host, request, session)
        host.brief._plane_dialog = dialog
        dialog.exec()
    except ValueError as error:
        host.message(str(error))
        return False
    finally:
        if session is not None:
            session.close()
        if dialog is not None:
            if host.brief._plane_dialog is dialog:
                host.brief._plane_dialog = None
            dialog.deleteLater()
        if (W.QApplication.activeModalWidget() is None
                and W.QApplication.activeWindow() in (None, host)
                and host.isVisible() and _current(host, request)
                and initiating_control.isVisibleTo(host) and initiating_control.isEnabled()):
            initiating_control.setFocus(Qt.OtherFocusReason)
    return True


class _PlaneView(OrbitView):
    blankPicked = Signal(int)

    def __init__(self, orient):
        super().__init__()
        self._projection = orient
        self.setObjectName("view")

    def _click(self, event):
        # OrbitView calls this only after a left click without pan or orbit.
        if event.button() != Qt.LeftButton:
            return
        face_id = self.face_at(event.position())
        if face_id is None:
            self.blankPicked.emit(self.generation)
        else:
            self.facePicked.emit(self.generation, face_id)
        event.accept()

    def keyPressEvent(self, event):
        if name := instruments.projection_key(event):
            if not event.isAutoRepeat():
                self._projection(name)
            event.accept()
            return
        super().keyPressEvent(event)


def _face_name(ref):
    return f"F{ref.face + 1}"


def _value(number, unit):
    return f"{number:.10g}{unit}"


def _reading_label(style=""):
    field = label("", style)
    field.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
    return field


class PlaneDialog(WorkspaceDialog):
    """Inspect plane spacing or opening offsets in one independent local view."""

    def __init__(self, window, request, session):
        super().__init__(window)
        self._window = window
        self._request = request
        self._session = session
        self._local_generation = window.generation
        self._blocked = False
        self.a = session.face(request.face) if request.face is not None else None
        self.b = None
        self.reading = None
        self._armed = 1 if self.a is not None else 0
        self._highlight = self.a
        self.setWindowTitle("Measure planes")
        self.setMinimumSize(660, 550)

        root = box(self, spacing=0)
        self._header(root)
        model = box(horizontal=True, spacing=0)
        root.addLayout(model, 1)
        stage = W.QWidget()
        stage.setObjectName("canvas")
        model.addWidget(stage, 1)
        stage_layout = box(stage, spacing=0)
        self._camera_bar(stage_layout)
        self.view = _PlaneView(self._orient)
        if not self.view.set_part(request.body.mesh, self._local_generation):
            raise ValueError(_REOPEN)
        self._local_mesh = self.view._mesh
        self.view.setAccessibleName("Whole part · Pick a planar face")
        self.view.setToolTip("Click a face · Drag to orbit · Shift-drag to pan · Wheel to zoom")
        self.view.cameraChanged.connect(self._sync_camera)
        self.view.facePicked.connect(self._pick)
        self.view.blankPicked.connect(lambda generation: self._pick(generation, None))
        stage_layout.addWidget(self.view, 1)
        model.addWidget(rule(True))
        self._inspector(model)

        self.filename.installEventFilter(self)
        self.query.installEventFilter(self)
        self.faces.installEventFilter(self)
        self._find_key = QShortcut(G.QKeySequence("Ctrl+F"), self)
        self._find_key.activated.connect(self._find)
        offsets = self.offsets
        order = [self.view, self.query, self.faces, self.slot_a, self.look_a, self.slot_b,
                 self.look_b, self.swap, self.clear, offsets.query, offsets.table,
                 offsets.datum_faces, offsets.change_datum, offsets.change_second,
                 offsets.remove_second, offsets.clear, offsets.details,
                 *self.cameras.values(), self.spacing, self.plane_angle, self.normal_angle,
                 self.residual, self.close_button, self.pair_button, self.offsets_button]
        for first, second in zip(order, order[1:]):
            self.setTabOrder(first, second)

        self.resize(min(1320, window.width() - 32), min(840, window.height() - 44))
        self._adapt()
        self._filter()
        self._sync_camera()
        self._present()
        self.view.setFocus(Qt.OtherFocusReason)

    def _header(self, root):
        header = W.QWidget()
        header.setObjectName("workBar")
        row = box(header, True, (14, 7, 14, 7))
        row.addWidget(label("Measure planes", "heading"))
        row.addWidget(rule(True))
        self.filename = label()
        self.filename.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Preferred)
        self.filename.setAccessibleName(self._request.body.name)
        self.filename.setToolTip(escape(self._request.body.name))
        row.addWidget(self.filename, 1)
        row.addWidget(label("Whole part · model mm", "muted"))
        self.close_button = decorate(action("Close", self.reject, tip="Close Measure planes"),
                                     "close", PLATE.indicator)
        row.addWidget(self.close_button)
        root.addWidget(header)

    def _camera_bar(self, root):
        bar = W.QWidget()
        bar.setObjectName("viewBar")
        row = box(bar, True, (9, 5, 9, 5))
        self.cameras = camera_strip(row, self._orient, fit_text="Fit", fit_tip="Fit whole part   Home")
        row.addStretch()
        row.addWidget(label("Drag to orbit · Shift-drag to pan", "muted"))
        root.addWidget(bar)

    def _inspector(self, row):
        self.inspector = W.QWidget()
        self.inspector.setObjectName("paper")
        inspector = box(self.inspector, margins=(14, 15, 14, 13))
        row.addWidget(self.inspector)
        modes = box(horizontal=True)
        self.pair_button = action("Plane pair", lambda: self._show_mode(False), "line")
        self.offsets_button = action("Opening offsets", lambda: self._show_mode(True), "line")
        modes.addWidget(self.pair_button, 1)
        modes.addWidget(self.offsets_button, 1)
        # Both modes are actions in the Tab chain. An exclusive button group
        # would leave only the currently active mode reachable by Tab.
        self.pair_button.setCheckable(True)
        self.offsets_button.setCheckable(True)
        self.pair_button.setChecked(True)
        inspector.addLayout(modes)
        self._modes = W.QStackedWidget()
        inspector.addWidget(self._modes, 1)
        pair = W.QWidget()
        self._modes.addWidget(pair)
        self._pair_inspector(box(pair))
        self.offsets = OffsetPanel(self._session, self._validate_offset,
                                   self._offset_overlay, self.invalidate)
        self._modes.addWidget(self.offsets)

    def _pair_inspector(self, col):
        self.prompt = label("", "heading")
        col.addWidget(self.prompt)
        self.slot_a, self.look_a = self._slot(col, "A", 0)
        self.slot_b, self.look_b = self._slot(col, "B", 1)

        actions = box(horizontal=True)
        self.swap = action("Swap", self._swap, tip="Swap face A and face B")
        self.clear = action("Clear", self._clear, tip="Clear both faces")
        actions.addWidget(self.swap)
        actions.addWidget(self.clear)
        actions.addStretch()
        col.addLayout(actions)
        self._result_card(col)

        self.feedback = label("", "muted", True)
        self.feedback.setMinimumHeight(36)
        self.feedback.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        col.addWidget(self.feedback)
        col.addWidget(rule())
        self.query = W.QLineEdit()
        self.query.addAction(icon("search"), W.QLineEdit.LeadingPosition)
        self.query.setPlaceholderText("Find an F-number")
        self.query.setAccessibleName("Find a planar face by exact F-number")
        self.query.setToolTip("Enter an exact face number such as F2. Press Return to pick.")
        self.query.setClearButtonEnabled(True)
        self.query.setMaxLength(12)
        self.query.textChanged.connect(self._filter)
        col.addWidget(self.query)
        self.faces = W.QListWidget()
        self.faces.setObjectName("planeFaces")
        self.faces.setAccessibleName("Planar faces")
        self.faces.setAccessibleDescription("Click a face or press Return to choose the current row.")
        self.faces.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.faces.setUniformItemSizes(True)
        self.faces.setMinimumHeight(69)
        self.faces.setStyleSheet(PLATE.style("""
            QListWidget#planeFaces { border:1px solid #d8dde5; border-radius:$radius }
            QListWidget#planeFaces:focus { border-color:$focus }
            QListWidget#planeFaces::item { height:25px; padding-left:6px }
        """))
        self.faces.itemClicked.connect(self._list_pick)
        col.addWidget(self.faces, 1)

    def _in_offsets(self):
        return self._modes.currentWidget() is self.offsets

    def _show_mode(self, offsets):
        same = offsets == self._in_offsets()
        if not same and not self._validate(self.view.generation):
            offsets = self._in_offsets()
            same = True
        self.pair_button.setChecked(not offsets)
        self.offsets_button.setChecked(offsets)
        if same:
            return
        self._modes.setCurrentIndex(int(offsets))
        if offsets:
            self.view.setAccessibleName("Whole part · Opening offsets")
            self.offsets.open(self.a)
        else:
            self.view.setAccessibleName("Whole part · Pick a planar face")
            self._pair_overlay()

    def _validate_offset(self):
        return self._in_offsets() and self._validate(self.view.generation)

    def _set_overlay(self, faces, caption, description):
        self.view.component_caption = caption
        if self.view._mesh is self._local_mesh and self.view.generation == self._local_generation:
            self.view.set_overlay(self._local_generation, faces, (), None)
        self.view.setAccessibleDescription(description)

    def _offset_overlay(self, faces, caption, description):
        if self._in_offsets():
            if self.view._faces != frozenset(faces) or self.view.component_caption != caption:
                self._set_overlay(faces, caption, description)
            elif self.view.accessibleDescription() != description:
                self.view.setAccessibleDescription(description)

    def _pair_overlay(self):
        faces, caption = (), ""
        description = f"{self.prompt.text()}. Arrows rotate. 1 to 4 change view. Home fits the whole part."
        if self._highlight is not None:
            name = _face_name(self._highlight)
            faces, caption = (self._highlight.face,), f"Selected · {name}"
            description += f" Selected {name}. F frames this face."
        self._set_overlay(faces, caption, description)

    def _slot(self, col, name, slot):
        row = box(horizontal=True)
        button = action("", lambda: self._arm(slot), "line")
        button.setCheckable(True)
        look = action("Look along", lambda: self._look(slot), "line", f"Look along face {name}'s outward normal")
        row.addWidget(button, 1)
        row.addWidget(look)
        col.addLayout(row)
        return button, look

    def _result_card(self, col):
        card = W.QWidget()
        card.setObjectName("planeReading")
        card.setStyleSheet("""
            QWidget#planeReading { background:#f5f7fb; border:1px solid #dfe5ef; border-radius:6px }
        """)
        metrics = box(card, margins=(10, 7, 10, 8), spacing=3)
        self.result_kind = label("Perpendicular spacing", "muted")
        metrics.addWidget(self.result_kind)
        self.spacing = _reading_label("big")
        metrics.addWidget(self.spacing)
        self.plane_angle = _reading_label()
        metrics.addWidget(self.plane_angle)
        self.normal_angle = _reading_label()
        metrics.addWidget(self.normal_angle)
        self.residual = _reading_label("muted")
        metrics.addWidget(self.residual)
        metrics.addSpacing(2)
        metrics.addWidget(label("Infinite planes · face boundaries ignored", "muted", True))
        col.addWidget(card)

    def _adapt(self):
        self.inspector.setFixedWidth(292 if self.width() < PLATE_BREAK else 316)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "inspector"):
            self._adapt()

    def _orient(self, name):
        if name == "Fit":
            self.view.fit()
        else:
            self.view.look(_PROJECTION[name])
        self._sync_camera()

    def _sync_camera(self, *_):
        sync_projection(self.cameras, _ANGLES, *self.view._rotation)

    def _find(self):
        if self._in_offsets():
            self.offsets.focus_filter()
            return
        self.query.setFocus(Qt.ShortcutFocusReason)
        self.query.selectAll()

    def _filter(self, *_):
        query = self.query.text().strip().casefold()
        previous = self.faces.currentItem()
        previous_id = previous.data(Qt.UserRole) if previous is not None else None
        self.faces.clear()
        current = None
        for ref in self._session.faces:
            name = _face_name(ref)
            if not query or query in (name.casefold(), str(ref.face + 1)):
                item = W.QListWidgetItem(name, self.faces)
                item.setData(Qt.UserRole, ref.face)
                if ref.face == previous_id:
                    current = item
        if self.faces.count():
            self.faces.setCurrentItem(current if current is not None else self.faces.item(0))
        else:
            empty = W.QListWidgetItem("No matching planar faces", self.faces)
            empty.setFlags(Qt.NoItemFlags)

    def _list_pick(self, item):
        if not self._in_offsets() and item is not None and self.faces.row(item) >= 0 and not item.isHidden():
            face_id = item.data(Qt.UserRole)
            if type(face_id) is int:
                self._pick(self.view.generation, face_id)

    def _escape(self):
        if self._in_offsets():
            if not self.offsets.escape():
                self.reject()
        elif self.query.text():
            self.query.clear()
            self.query.setFocus(Qt.ShortcutFocusReason)
        else:
            self.reject()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape and not event.modifiers():
            if not event.isAutoRepeat():
                self._escape()
            event.accept()
            return
        super().keyPressEvent(event)

    def eventFilter(self, obj, event):
        if obj is self.filename and event.type() == C.QEvent.Resize:
            filename = self._request.body.name
            self.filename.setText(self.filename.fontMetrics().elidedText(
                filename, Qt.ElideMiddle, event.size().width()))
        if (obj in (self.query, self.faces) and event.type() == C.QEvent.KeyPress
                and event.modifiers() in (Qt.NoModifier, Qt.KeypadModifier)):
            if event.key() in _ACTIVATION_KEYS:
                if not event.isAutoRepeat():
                    self._list_pick(self.faces.currentItem())
                return True
            if obj is self.query and event.key() in (Qt.Key_Up, Qt.Key_Down) and self.faces.currentItem():
                step = 1 if event.key() == Qt.Key_Down else -1
                row = max(0, min(self.faces.currentRow() + step, self.faces.count() - 1))
                self.faces.setCurrentRow(row)
                return True
        return super().eventFilter(obj, event)

    def _validate(self, generation):
        if self._blocked:
            return False
        window = self._window
        try:
            if (self.parentWidget() is not window or W.QApplication.activeModalWidget() is not self
                    or not self.isVisible() or not window.isVisible() or not _current(window, self._request)
                    or window.viewport.window() is not window
                    or self.view.window() is not self or self.view._mode != "model"
                    or self.view._mesh is not self._local_mesh or self.view.generation != self._local_generation
                    or generation != self._local_generation):
                raise ValueError(_REOPEN)
            self._session.validate()
            if any(ref is not None and self._session.face(ref.face) is not ref for ref in (self.a, self.b)):
                raise ValueError(_REOPEN)
        except ValueError:
            self.invalidate()
            return False
        return True

    def invalidate(self):
        """Clear a live reading when the owner replaces its model or selection."""
        if self._blocked:
            return
        self._blocked = True
        self._session.close()
        self.a = self.b = self.reading = self._highlight = self._armed = None
        self.view.setAccessibleName("Whole part")
        self.pair_button.setEnabled(False)
        self.offsets_button.setEnabled(False)
        self.query.clear()
        self.faces.clear()
        self._present(_REOPEN)
        self.offsets.invalidate(_REOPEN)
        if W.QApplication.activeModalWidget() is self:
            self.close_button.setFocus(Qt.OtherFocusReason)

    def _pick(self, generation, face_id):
        if not self._validate(generation):
            return
        if self._in_offsets():
            self.offsets.pick(face_id)
            return
        if face_id is None:
            self._present("Pick a visible flat face or choose its F-number in the list.")
            return
        try:
            ref = self._session.face(face_id)
        except ValueError:
            self._present("Choose a flat face. Curved faces have no supporting plane.")
            return
        if ref is self.a or ref is self.b:
            self._present(f"{_face_name(ref)} is already picked. Choose a different flat face.")
            return
        if self._armed is None:
            self._present("Select A or B to replace a face.")
            return
        a, b = (ref, self.b) if self._armed == 0 else (self.a, ref)
        try:
            reading = self._session.measure(a, b) if a is not None and b is not None else None
        except ValueError as error:
            self._present(str(error))
            return
        self.a, self.b, self.reading, self._highlight = a, b, reading, ref
        self._armed = 1 if b is None else None
        self._present()

    def _arm(self, slot):
        if not self._validate(self.view.generation):
            return
        self._armed = slot
        selected = self.a if slot == 0 else self.b
        if selected is not None:
            self._highlight = selected
        self._present()

    def _swap(self):
        if not self._validate(self.view.generation) or self.reading is None:
            return
        try:
            reading = self._session.measure(self.b, self.a)
        except ValueError as error:
            self._present(str(error))
            return
        self.a, self.b, self.reading = self.b, self.a, reading
        self._armed = None
        self._present()

    def _clear(self):
        if self._validate(self.view.generation):
            self.a = self.b = self.reading = self._highlight = None
            self._armed = 0
            self._present()

    def _look(self, slot):
        if not self._validate(self.view.generation):
            return
        ref = self.a if slot == 0 else self.b
        if ref is not None:
            self._highlight = ref
            self.view.fit()
            self.view._orient(_entry_angles(ref.normal), f"Normal to {_face_name(ref)}")
            self._present()

    def _present(self, feedback=""):
        active = not self._blocked
        for slot, name, ref, control, look in ((0, "A", self.a, self.slot_a, self.look_a),
                                               (1, "B", self.b, self.slot_b, self.look_b)):
            face = _face_name(ref) if ref is not None else "—"
            control.setText(f"{name}   ·   {face}")
            control.setAccessibleName(f"Face {name} · {face}")
            control.setToolTip(f"Pick face {name}" if ref is None else f"Replace face {name} · {face}")
            control.setEnabled(active and (slot == 0 or self.a is not None))
            control.setChecked(self._armed == slot)
            look.setEnabled(active and ref is not None)
        self.swap.setEnabled(active and self.reading is not None)
        self.clear.setEnabled(active and self.a is not None)
        self.query.setEnabled(active)
        self.faces.setEnabled(active)
        if self._highlight is not None and not self.query.text():
            # Keep the keyboard list aligned with a graphical pick without
            # changing focus or committing an additional selection.
            matches = self.faces.findItems(_face_name(self._highlight), Qt.MatchExactly)
            if matches and self.faces.currentItem() is not matches[0]:
                self.faces.setCurrentItem(matches[0])
        if not active:
            prompt = "Measurement unavailable"
        elif self._armed == 0:
            prompt = "Replace face A" if self.a is not None else "Pick face A"
        elif self._armed == 1:
            prompt = "Replace face B" if self.b is not None else "Pick face B"
        else:
            prompt = "Plane pair"
        self.prompt.setText(prompt)
        self.feedback.setText(feedback or ("Select A or B to replace a face." if self._armed is None
                                           else "Click a flat face or choose its F-number below."))
        if not self._in_offsets():
            self._pair_overlay()
        self._present_reading()

    def _present_reading(self):
        reading = self.reading
        residual = ""
        spacing = plane_angle = normal_angle = "—"
        title = "Perpendicular spacing"
        large = True
        if reading is not None:
            plane_angle = _value(reading.plane_angle_deg, "°")
            normal_angle = _value(reading.normal_angle_deg, "°")
            if reading.kind == "coincident":
                spacing = "Coincident within 0.00001 mm"
                residual = f"Residual · {_value(reading.spacing_mm, ' mm')}"
                large = False
            elif reading.spacing_mm is None:
                title = "Plane relationship"
                spacing = "Planes intersect · angle only"
                large = False
            else:
                spacing = _value(reading.spacing_mm, " mm")
        self.result_kind.setText(title)
        self.spacing.setStyleSheet("" if large else "font-size:15px;font-weight:600")
        self.spacing.setText(spacing)
        self.spacing.setAccessibleName(f"{title} · {spacing}")
        self.plane_angle.setText(f"Plane angle   {plane_angle}")
        self.normal_angle.setText(f"Outward-normal angle   {normal_angle}")
        self.residual.setText(residual)
        self.residual.setVisible(bool(residual))

    def done(self, result):
        self._session.close()
        super().done(result)
        self.invalidate()

"""Follow a verified opening between Design and a paused CAM study."""
from dataclasses import dataclass, replace
from html import escape

from qcam_core.cutter_library import Cutter, CutterLibrary
from qcam_core import slot_coordinates
from qcam_core.obrounds import Slot
from qcam_core.openings import Opening, Recess
from qcam_core.setup_project import Body, Setup
from qcam_core.simulation import Choice, Study
from qcam_core.study_report import status_of
from . import hole_table
from .orbit_view import _basis, _dot
from .qt_compat import Qt, QtWidgets as W
from .simulation import STEPS


_HOLES = ("Through hole", "Blind hole")
_SLOTS = ("Through slot", "Blind slot")
_STALE = "Opening changed. Select it again."
_SLOT_STALE = "Slot evidence changed. Reopen the Hole table for the current STEP."
_NO_SLOT_MATCH = "No exact CAM occurrence for this slot."
_NO_CURRENT_STUDY = "No current CAM study for this STEP."
_PAUSE = "Pause playback to follow this opening."
_INVALID = (ArithmeticError, AttributeError, IndexError, KeyError, RuntimeError, TypeError,
            ValueError)


@dataclass(frozen=True, slots=True, eq=False)
class _Request:
    window: W.QMainWindow
    destination: str
    page: W.QWidget
    document: Setup
    epoch: int
    body: Body
    viewport: W.QWidget
    generation: int
    source_key: str
    geometry: str
    study: Study
    library: CutterLibrary
    library_digest: str
    cam_view: W.QWidget
    cam_generation: int
    record: dict | None
    tree_item: W.QTreeWidgetItem | None
    index: int
    choice: Choice
    opening: Opening
    evidence: Opening
    disk: Cutter | None
    row: int | None
    status: str
    scene: int | None
    position: int | None
    design_mesh: object = None
    display_mesh: object = None
    plot: W.QWidget | None = None

    def matches(self, current):
        return (self.window is current.window and self.destination == current.destination
                and self.page is current.page and self.document is current.document
                and self.epoch == current.epoch and self.body is current.body
                and self.viewport is current.viewport and self.generation == current.generation
                and self.source_key == current.source_key and self.geometry == current.geometry
                and self.study is current.study and self.library is current.library
                and self.library_digest == current.library_digest
                and self.cam_view is current.cam_view and self.cam_generation == current.cam_generation
                and self.record is current.record and self.tree_item is current.tree_item
                and self.index == current.index and self.choice is current.choice
                and self.opening is current.opening and self.evidence == current.evidence
                and self.disk is current.disk and self.row == current.row and self.status == current.status
                and self.scene == current.scene and self.position == current.position
                and self.design_mesh is current.design_mesh and self.display_mesh is current.display_mesh
                and self.plot is current.plot)


@dataclass(frozen=True, slots=True, eq=False)
class _SlotRequest:
    owner: hole_table.HoleTable
    table: slot_coordinates.Table
    entry: slot_coordinates.Entry
    viewport_mesh: object
    cam_mesh: object
    scene: W.QWidget
    link: _Request

    def matches(self, current):
        return (self.owner is current.owner and self.table is current.table and self.entry is current.entry
                and self.viewport_mesh is current.viewport_mesh and self.cam_mesh is current.cam_mesh
                and self.scene is current.scene and self.link.matches(current.link))


def _unavailable(destination):
    if destination == "cam":
        return "No CAM match. Select a supported hole in Geometry."
    return "No Design hole. Select a supported opening in the study."


def describe(destination, request, reason):
    """Describe the current action without exposing the request to its controls."""
    caption = "Show in CAM" if destination == "cam" else "Show in Design"
    if request is not None:
        faces = ", ".join(f"F{i + 1}" for i in request.evidence.faces)
        task = " · Slot coordinates" if request.evidence.kind in _SLOTS else ""
        return caption, f"{caption}{task} · Opening #{request.index + 1} · {faces}"
    label, _, detail = reason.partition(". ")
    if label in ("No CAM library", "Run Simulate first", "No CAM match", "No Design hole"):
        return label, detail
    return caption, reason


def _tree_item(window, key):
    item = window.items.get(key)
    if item is not None and item.treeWidget() is window.tree and item.data(0, Qt.UserRole) == key:
        return item
    return None


def _selected_record(brief):
    index = brief.items.currentRow()
    if (brief.page == "geometry" and brief.content.currentWidget() is brief.detail
            and brief.entries and 0 <= index < len(brief.entries)):
        return brief.entries[index]
    return None


def _timeline(sim):
    return sim.slider.minimum() == 0 and sim.slider.maximum() == len(sim.study.choices) * STEPS


def _displayed(sim, index, position):
    return (_timeline(sim) and 0 <= position <= sim.slider.maximum() and sim.slider.value() == position
            and sim.current() == index
            and sim.view.index == index and sim.view.fraction == (position - index * STEPS) / STEPS)


def _blocked(window, sim):
    if sim.fixture.body is not None:
        name = escape(sim.fixture.body.name)
        return f"Fixture attached. Remove {name} in the CAM Fixture panel to follow this opening."
    if (window.job or window.publication is not None or window.restoring or window.desk.busy
            or window.draft or window.tools.pair.active
            or sim.offer is not None or sim.pending_fixture is not None
            or sim.fixture.busy or sim.motion.active or sim.motion.busy):
        return "Finish the current edit or check to follow this opening."
    return _PAUSE if sim.timer.isActive() else ""


def _study_bound(window, body):
    sim, viewport = window.simulation, window.viewport
    study, library = sim.study, sim.library
    return (sim.source is body and sim.view.study is study and library is study.library
            and study.source_key == body.key and study.geometry == body.index.geometry_digest
            and sim.stock is not None and sim.view._mesh is not None and viewport._mesh is not None
            and viewport.generation == window.generation and viewport._mode == "model" and _timeline(sim))


def _offer(window, destination, *, returning=False):
    doc = window.doc
    page = window.pages.currentWidget()
    sim = window.simulation
    brief = window.brief
    if (doc is None or window.mode != "setup" or not window.brief_active or doc.view != "model"
            or doc.fixture is not None or doc.components):
        return None, ""
    body = doc.primary
    if not body.key.startswith("step:") or body.assembly_v2 or "components" in body.mesh:
        return None, ""
    if destination == "cam":
        if page is not window.editor or brief.page != "geometry" or not window.inspector_button.isChecked():
            return None, ""
    else:
        scene = sim.scenes.currentWidget()
        expected = window.editor if returning else sim
        if page is not expected or scene not in (sim.stock_view, sim.view, sim.machine, sim.recess):
            return None, ""
        if scene is sim.stock_view and sim.slider.value() == sim.slider.maximum():
            return None, ""

    blocked = _blocked(window, sim)
    if blocked:
        return None, blocked

    reason = _unavailable(destination)
    scene = position = None
    viewport = window.viewport
    if destination == "cam":
        selected = _selected_record(brief)
        if (selected is None or selected.get("key") != doc.selection
                or selected.get("kind") not in _HOLES):
            return None, reason
        if not sim.library:
            return None, "No CAM library. Use Simulate to choose a Fusion library."
        if not sim.study:
            return None, "Run Simulate first. Build a study with the connected Fusion library."
    elif not sim.study or not sim.study.choices:
        return None, reason

    study, library = sim.study, sim.library
    if not _study_bound(window, body):
        return None, reason

    if destination == "cam":
        key = doc.selection
        prefix, _, number = key.partition(":")
        if prefix != "feature" or not number.isdecimal():
            return None, reason
        # scan_openings and the brief each emit one entry per indexed feature in
        # source order. simulate appends the separate through slots afterward.
        index = int(number)
        if not 0 <= index < len(study.choices):
            return None, reason
    else:
        scene = sim.scenes.currentIndex()
        position = sim.slider.value()
        index = sim.current()
        if not _displayed(sim, index, position):
            return None, reason
        key = study.choices[index].hole.key

    choice = study.choices[index]
    hole = choice.hole
    if destination == "design" and hole.kind in _SLOTS:
        # Only use the indexed occurrence for this frequent playback check.
        # Verify its full geometric ownership on explicit activation.
        through = hole.kind == "Through slot"
        faces = hole.faces
        if (type(hole) is not (Slot if through else Recess) or hole.reason != ""
                or type(faces) is not tuple or len(faces) != (4 if through else 5)
                or not all(type(i) is int and i >= 0 for i in faces) or len(set(faces)) != len(faces)
                or key != (f"slot:{faces[0]}" if through else f"feature:{index}")
                or any(body.index.items[f"face:{i}"].face_ids != (i,) for i in faces)
                or (not through and body.index.items[key].face_ids != faces)):
            return None, reason
        disk = choice.disk
        row = disk.row if disk else None
        if disk and (not 1 <= row <= len(library.rows) or library.rows[row - 1] is not disk):
            return None, reason
        evidence = replace(hole, center=tuple(hole.center), axis=tuple(hole.axis),
                           direction=tuple(hole.direction))
        return _Request(window, destination, page, doc, window.review_epoch, body,
                        viewport, window.generation, body.key, study.geometry, study, library,
                        library.sha256, sim.view, sim.view.generation, None, None,
                        index, choice, hole, evidence, disk, row, status_of(choice), scene, position,
                        viewport._mesh, sim.view._mesh, sim.scenes.currentWidget()), ""
    if (type(hole) is not Opening or hole.kind not in _HOLES or hole.reason != ""
            or hole.key != key or key != f"feature:{index}"):
        return None, reason
    native = body.index.items.get(key)
    tree_item = _tree_item(window, key)
    record = brief.features[index]
    faces = hole.faces
    if (native is None or tree_item is None or native.face_ids != faces
            or len(faces) != (2 if hole.kind == "Blind hole" else 1)
            or not all(type(face) is int for face in faces) or len(set(faces)) != len(faces)
            or record.get("key") != key
            or record.get("kind") != hole.kind or tuple(record.get("face_ids", ())) != faces):
        return None, reason
    if destination == "cam" and (selected is not record or viewport._faces != frozenset(faces)):
        return None, reason

    disk = choice.disk
    row = disk.row if disk else None
    if disk and (not 1 <= row <= len(library.rows) or library.rows[row - 1] is not disk):
        return None, reason
    evidence = replace(hole, center=tuple(hole.center), axis=tuple(hole.axis), faces=tuple(faces))
    request = _Request(window, destination, page, doc, window.review_epoch, body,
                       viewport, window.generation, body.key, study.geometry, study, library,
                       library.sha256, sim.view, sim.view.generation, record, tree_item,
                       index, choice, hole, evidence, disk, row, status_of(choice), scene, position)
    return request, ""


def offer(window, destination):
    """Offer one current occurrence without reindexing or scanning either list."""
    if destination not in ("cam", "design"):
        return None, ""
    try:
        return _offer(window, destination)
    except _INVALID:
        return None, _unavailable(destination)


def _slot_index(study, entry):
    """The slot must own each of its walls, including the floor where present."""
    evidence = entry.opening
    faces = frozenset(evidence.faces)
    index = None
    for candidate, choice in enumerate(study.choices):
        opening = choice.hole
        if opening.key == entry.key:
            if index is not None or type(opening) is not type(evidence) or opening != evidence:
                return None
            index = candidate
        elif not faces.isdisjoint(opening.faces):
            return None
    return index if type(evidence) in (Slot, Recess) else None


def _offer_slot(window, owner, table, entry):
    if (owner.parentWidget() is not window or not owner._owner_current()
            or type(table) is not slot_coordinates.Table or table.body is not window.doc.primary
            or type(entry) is not slot_coordinates.Entry or entry.kind not in _SLOTS
            or not owner._slot_selection(table, entry)):
        return None, _SLOT_STALE
    if table.entry(entry.key) is not entry:
        return None, _SLOT_STALE

    sim, body = window.simulation, table.body
    blocked = _blocked(window, sim)
    if blocked:
        return None, blocked
    if not sim.library:
        return None, "No CAM library connected."
    if not sim.study or not _study_bound(window, body):
        return None, _NO_CURRENT_STUDY

    study, library = sim.study, sim.library
    evidence = entry.opening
    index = _slot_index(study, entry)
    if index is None:
        return None, _NO_SLOT_MATCH

    choice = study.choices[index]
    disk = choice.disk
    row = disk.row if disk else None
    if disk and (not 1 <= row <= len(library.rows) or library.rows[row - 1] is not disk):
        return None, _NO_SLOT_MATCH
    if not _cam_destination_ready(sim, index):
        return None, "The current CAM study cannot display this slot."

    opening = choice.hole
    evidence = replace(evidence, center=tuple(evidence.center), axis=tuple(evidence.axis),
                       faces=tuple(evidence.faces), direction=tuple(evidence.direction))
    viewport = window.viewport
    link = _Request(window, "cam", window.editor, window.doc, window.review_epoch, body,
                    viewport, window.generation, body.key, study.geometry, study, library,
                    library.sha256, sim.view, sim.view.generation, None, None,
                    index, choice, opening, evidence, disk, row, status_of(choice),
                    sim.scenes.currentIndex(), sim.slider.value())
    return _SlotRequest(owner, table, entry, viewport._mesh, sim.view._mesh,
                        sim.scenes.currentWidget(), link), ""


def offer_slot(window, table, entry):
    """Offer the exact issued slot selected by the current live Hole table."""
    owner = W.QApplication.activeModalWidget()
    if not isinstance(owner, hole_table.HoleTable) or not owner.isVisible():
        return None, _SLOT_STALE
    try:
        return _offer_slot(window, owner, table, entry)
    except _INVALID:
        return None, _SLOT_STALE


def _verified_link(window, request):
    geometry, rows = hole_table._verified(request.body)
    key = request.evidence.key
    row = rows.get(key)
    if (geometry != request.geometry or geometry != request.study.geometry
            or request.body.key != request.study.source_key or row is None or not row.supported
            or row.opening != request.evidence or row.opening != request.choice.hole
            or not hole_table._linked(window, row)):
        return False

    # A second claim is ambiguous even if its key differs or only its floor
    # overlaps the verified hole's ordered wall and floor references.
    faces = frozenset(row.opening.faces)
    for index, choice in enumerate(request.study.choices):
        if index != request.index and (choice.hole.key == key or not faces.isdisjoint(choice.hole.faces)):
            return False
    return all(record is request.record or faces.isdisjoint(record["face_ids"])
               for record in window.brief.features)


def _cam_destination_ready(sim, index):
    button = sim.buttons[1]
    if (sim.scenes.widget(1) is not sim.view or not button.isVisibleTo(sim) or not button.isEnabled()
            or not _displayed(sim, sim.current(), sim.slider.value())):
        return False
    row = sim.row_at.get(index)
    return (type(row) is int and 0 <= row < min(len(sim.rows), sim.groups.count())
            and index in sim.rows[row])


def _near_entry(view, opening):
    facing = _dot(opening.axis, _basis(*view._rotation)[2])
    through = opening.kind in ("Through hole", "Through slot")
    if (abs(facing) if through else facing) < .1:
        return None
    if through and facing < 0:
        # The near lip can be visible from the reverse view even when the wall
        # obscures the center at the original entry.
        return tuple(center - axis * opening.depth
                     for center, axis in zip(opening.center, opening.axis))
    return opening.center


def _arrived(sim, request, position):
    view, choice, index = sim.view, request.choice, request.index
    return (sim.active and sim.scenes.currentWidget() is view and view.study is request.study
            and sim.study is request.study and sim.study.choices[index] is choice
            and view._selected() is request.opening and _displayed(sim, index, position)
            and status_of(choice) == request.status and choice.disk is request.disk
            and sim.last == (index, False) and sim.groups.currentRow() == sim.row_at.get(index)
            and sim.section.closed_floor == choice.blind
            and (sim.section._cut is not None) == bool(request.disk))


def _show_cam(window, request):
    sim = window.simulation
    if not sim.start():
        return False
    index = request.index
    position = sim.slider.value() if sim.current() == index else index * STEPS
    sim.pause()
    sim.show_scene(1)
    if sim.current() != index:
        sim.jump(index)
    if not _arrived(sim, request, position):
        return False
    view = sim.view
    sim.layout().activate()
    if _near_entry(view, request.evidence) is not None:
        view.reveal_selection()
    else:
        view.cameras["Entry"].click()
    view.setFocus(Qt.OtherFocusReason)
    return True


def _show_design(window, request):
    sim = window.simulation
    viewport = window.viewport
    opening = request.evidence
    same = window.doc.selection == opening.key and viewport._faces == frozenset(opening.faces)
    sim.leave()
    if not window.inspector_button.isChecked():
        window.inspector_button.setChecked(True)
        window.toggle_inspector()
    window.editor.layout().activate()
    window.brief.open_detail("geometry", picked=opening.key)
    if (window.doc.selection != opening.key or _selected_record(window.brief) is not request.record
            or viewport._faces != frozenset(opening.faces)):
        return False
    if viewport._free and not viewport.selection_hidden():
        near = _near_entry(viewport, opening) if same else None
        if near is None or not viewport._center_visible(near, viewport._model_point(near)):
            viewport.frame_opening(opening)
    viewport.setFocus(Qt.OtherFocusReason)
    return True


def _inspect_slot(window, request):
    """Verify the issued row before leaving CAM, then inspect it in Design."""
    table = slot_coordinates.Table(request.body)
    entry = table.entry(request.evidence.key)
    if (entry.opening != request.evidence or _slot_index(request.study, entry) != request.index
            or not _cam_destination_ready(window.simulation, request.index)):
        window.message(_STALE)
        return False
    # Table() has already rebuilt and checked the current review index.
    # The dialog derives its bore list once, independent of the slot rows.
    sim = window.simulation
    inspector = window.inspector_button.isChecked()
    sim.leave()
    try:
        result = hole_table.show_table(window, initial_slot=(table, entry))
    except _INVALID:
        result = hole_table.TableResult.FAILED
        window.message(_SLOT_STALE)
    if result is hole_table.TableResult.APPLIED:
        return True
    issue = (window.alert.text() or _SLOT_STALE) if result is hole_table.TableResult.FAILED else ""
    # Restore the paused projection and fraction after cancellation or failure.
    # Never revive a retired study or another review.
    current, _ = _offer(window, "design", returning=True)
    if current is None or not replace(request, page=window.editor).matches(current):
        window.message(_STALE)
        return False
    table.validate()
    if not sim.start():
        return False
    if not inspector:
        window.inspector_button.setChecked(False)
        window.toggle_inspector()
    sim.show_design.setFocus(Qt.OtherFocusReason)
    if issue:
        window.message(issue)
        return False
    return True


def activate(window, request):
    """Verify the captured occurrence before changing position, page or camera."""
    if W.QApplication.activeModalWidget():
        return False
    valid = False
    try:
        if isinstance(request, _SlotRequest):
            return _activate_slot(window, request)
        if isinstance(request, _Request) and request.window is window:
            current, _ = offer(window, request.destination)
            if (request.destination == "design" and request.evidence.kind in _SLOTS
                    and current is not None and request.matches(current)):
                return _inspect_slot(window, request)
            valid = (current is not None and request.matches(current)
                     and (request.destination != "cam"
                          or _cam_destination_ready(window.simulation, request.index))
                     and _verified_link(window, request))
    except _INVALID:
        pass
    if not valid:
        window.message(_STALE)
        return False
    # No event loop or modal can intervene between evidence and transfer.
    follow = _show_cam if request.destination == "cam" else _show_design
    if follow(window, request):
        return True
    window.message("Could not show the verified opening.")
    return False


def _activate_slot(window, request):
    owner = request.owner
    if owner._cam_request is not request or request.link.window is not window:
        return False
    if owner.isVisible() or owner.result() != W.QDialog.Accepted:
        return False
    owner._cam_request = None
    try:
        current, _ = _offer_slot(window, owner, request.table, request.entry)
        if current is None or not request.matches(current):
            raise ValueError(_SLOT_STALE)
        request.table.validate()
    except _INVALID:
        window.message(_SLOT_STALE)
        return False
    # The accepted modal has finished. Reusing the bound study cannot start a new read or ask for a tool.
    inspector = window.inspector_button.isChecked()
    link, sim = request.link, window.simulation
    if _show_cam(window, link):
        return True
    # A rejected presentation can follow a synchronous scene or slider change.
    # Undo just those changes, and only if this is still the exact old review.
    if (sim.active and window.doc is link.document and window.review_epoch == link.epoch
            and window.doc.primary is link.body and window.generation == link.generation
            and sim.study is link.study and sim.library is link.library
            and sim.view.generation == link.cam_generation and sim.view._mesh is request.cam_mesh
            and window.viewport._mesh is request.viewport_mesh and not _blocked(window, sim)
            and sim.scenes.widget(link.scene) is request.scene and _study_bound(window, link.body)):
        request.table.validate()
        sim.slider.setValue(link.position)
        sim.show_scene(link.scene)
        window.inspector_button.setChecked(inspector)
        sim.leave()
    window.message("Could not show the verified slot.")
    return False

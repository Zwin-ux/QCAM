"""A temporary STEP stock comparison and its local registration actions."""
from dataclasses import dataclass, replace
from functools import partial
from html import escape
from os.path import abspath
from pathlib import Path
from stat import S_ISDIR
from threading import Event, Thread

from shiboken6 import isValid

from qcam_core import part, setup_project, solid_difference, stock_comparison, stock_registration
from qcam_core.study_report import volume_text

from . import navigation, picker
from .difference_view import DifferenceView
from .qt_compat import Qt, QtCore as C, QtGui as G, QtWidgets as W, QShortcut
from .setup_widgets import ContextLabel, WorkspaceDialog, action, box, edit, label
from .studio import decorate


_OPEN_REGISTRATION = "Open stock registration…"
_SAVE_REGISTRATION = "Save stock registration…"
_REGISTRATION_FILTER = "Stock registration (*.qstock *.QSTOCK)"
_STEP_FILTER = "STEP (*.step *.stp *.STEP *.STP)"
_UNCONFIRMED = "Save could not be confirmed. Check the destination or choose a new name."
_APP_ROOT = next((folder for folder in picker.ROOT.parents if folder.suffix.casefold() == ".app"), picker.ROOT)


class _OwnerGeneration(C.QObject):
    changed = C.Signal()

    def __init__(self, simulation):
        super().__init__(simulation)
        self.value = 0
        simulation.host.pages.currentChanged.connect(self.advance)
        simulation.scenes.currentChanged.connect(self.advance)
        simulation.slider.valueChanged.connect(self.advance)
        simulation.stock_compare.installEventFilter(self)

    @C.Slot()
    def advance(self):
        self.value += 1
        self.changed.emit()

    def eventFilter(self, obj, event):
        if event.type() in (C.QEvent.Show, C.QEvent.Hide, C.QEvent.EnabledChange):
            self.advance()
        return super().eventFilter(obj, event)


@dataclass(frozen=True, eq=False)
class Request:
    simulation: object
    host: object
    document: setup_project.Setup
    ticket: int
    review_epoch: int
    generation: int
    owner_epoch: int
    source: setup_project.Body
    index: object
    source_key: str
    geometry: str
    study: object
    library: object
    library_digest: str
    reader: object
    page: int
    scene: int
    position: int


def _single_solid(body):
    return (type(body) is setup_project.Body and body.assembly_v2 is False
            and type(body.mesh) is dict and "components" not in body.mesh
            and type(body.raw) is bytes and bool(body.raw) and body.key.startswith("step:"))


def _eligible(simulation):
    if not isValid(simulation) or not isValid(simulation.host):
        return False
    host = simulation.host
    source, study, library = simulation.source, simulation.study, simulation.library
    button = simulation.stock_compare
    return (host.simulation is simulation and simulation.active and host.mode == "setup"
            and host.brief_active and host.reader is not None
            and not (host.job or host.publication or host.desk.busy or host.tools.pair.active)
            and button.isVisible() and button.isEnabled()
            and simulation.scenes.currentIndex() in (0, 1, 2, 3)
            and host.doc is not None and not (host.doc.components or host.doc.fixture)
            and _single_solid(source) and source is host.doc.primary
            and study is not None and study is simulation.view.study
            and library is not None and library is study.library
            and study.source_key == source.key and study.geometry == source.index.geometry_digest)


def offer(simulation) -> Request | None:
    """Capture what the actual launcher currently refers to without reader work."""
    if (not _eligible(simulation) or W.QApplication.activeModalWidget()
            or getattr(simulation, "_stock_comparison_active", False)):
        return None
    pending = getattr(simulation, "_stock_comparison_pending", None)
    if pending is not None and not pending.is_set():
        return None
    if not hasattr(simulation, "_stock_comparison_generation"):
        simulation._stock_comparison_generation = _OwnerGeneration(simulation)
    host = simulation.host
    source, study, library = simulation.source, simulation.study, simulation.library
    return Request(simulation, host, host.doc, host.ticket, host.review_epoch, host.generation,
                   simulation._stock_comparison_generation.value, source, source.index,
                   source.key, source.index.geometry_digest, study, library, library.sha256,
                   host.reader, host.pages.currentIndex(), simulation.scenes.currentIndex(),
                   simulation.slider.value())


def _current(simulation, request):
    if type(request) is not Request or request.simulation is not simulation or not _eligible(simulation):
        return False
    host = simulation.host
    epoch = getattr(simulation, "_stock_comparison_generation", None)
    return (epoch is not None and request.owner_epoch == epoch.value and request.host is host
            and request.document is host.doc and request.ticket == host.ticket
            and request.review_epoch == host.review_epoch and request.generation == host.generation
            and request.source is simulation.source and request.index is request.source.index
            and request.source_key == request.source.key
            and request.geometry == request.index.geometry_digest
            and request.study is simulation.study and request.library is simulation.library
            and request.library_digest == request.library.sha256 and request.reader is host.reader
            and request.page == host.pages.currentIndex() and request.scene == simulation.scenes.currentIndex()
            and request.position == simulation.slider.value())


def activate(simulation, request) -> bool:
    """Open the captured comparison and return focus to CAM while it still owns the launch."""
    if (not _current(simulation, request) or W.QApplication.activeModalWidget()
            or getattr(simulation, "_stock_comparison_active", False)):
        return False
    pending = getattr(simulation, "_stock_comparison_pending", None)
    if pending is not None and not pending.is_set():
        return False
    host = request.host
    dialog = None
    simulation._stock_comparison_active = True
    try:
        simulation.pause()
        simulation.link.stop()
        if not _current(simulation, request):
            return False
        dialog = StockComparisonDialog(simulation, request)
        dialog.exec()
        return True
    finally:
        if dialog is not None and isValid(dialog):
            dialog.deleteLater()
        if isValid(simulation):
            simulation._stock_comparison_active = False
        if (dialog is not None and _current(simulation, request)
                and W.QApplication.applicationState() == Qt.ApplicationActive
                and W.QApplication.activeWindow() in (None, host)
                and W.QApplication.activeModalWidget() is None):
            simulation.stock_compare.setFocus(Qt.OtherFocusReason)


class _StockRejected(ValueError):
    pass


def _read_stock(path, reader, shelf, part_key, cancel):
    if shelf is not None and shelf.contains(path):
        raise _StockRejected("Choose a STEP file outside the drafts folder.")
    stock = setup_project.import_step(path, reader, cancel)
    if not _single_solid(stock):
        raise _StockRejected("Choose a self-contained single-solid STEP file.")
    if stock.key == part_key:
        raise _StockRejected("Choose a STEP file with different source bytes from the part.")
    return stock


def _inside(path, root):
    if path.is_relative_to(root):
        return True
    # Path comparison remains case-sensitive on a case-insensitive Mac volume.
    try:
        folder = root.stat()
    except FileNotFoundError:
        return False
    for parent in path.parents:
        try:
            candidate = parent.stat()
            if (candidate.st_dev, candidate.st_ino) == (folder.st_dev, folder.st_ino):
                return True
        except FileNotFoundError:
            continue
    return False


def _local_target(path, shelf_root, *, record):
    description = "registration file" if record else "Stock STEP"
    suffixes = (stock_registration.EXTENSION,) if record else (".step", ".stp")
    if not path.is_absolute() or path.suffix.lower() not in suffixes:
        raise ValueError(f"Choose an absolute local {description} path.")
    try:
        # Check the chosen spelling and its resolved destination. Keep the leaf
        # intact for the bounded reader and exclusive writer's own link checks.
        lexical = Path(abspath(path))
        resolved = path.resolve()
        target = path.parent.resolve(strict=True) / path.name
    except (OSError, RuntimeError, ValueError):
        raise ValueError(f"Could not access the {description} folder.") from None
    try:
        choices = lexical, resolved, target
        if shelf_root is not None and any(_inside(choice, shelf_root) for choice in choices):
            raise ValueError(f"Choose a {description} outside the drafts folder.")
        if record and any(_inside(choice, _APP_ROOT) for choice in choices):
            raise ValueError("Choose a registration file outside the application folder.")
        folder = target.parent.stat()
    except (OSError, RuntimeError):
        raise ValueError(f"Could not access the {description} folder.") from None
    if not S_ISDIR(folder.st_mode):
        raise ValueError(f"Choose a {description} in a local folder.")
    return target, (folder.st_dev, folder.st_ino)


@dataclass(frozen=True)
class _LocalFile:
    selected: Path
    target: Path
    folder: tuple[int, int]
    shelf_root: Path | None
    record: bool
    stamp: tuple[int, ...] | None

    @classmethod
    def capture(cls, path, shelf, *, record, reading):
        root = None if shelf is None else Path(shelf.root)
        target, folder = _local_target(path, root, record=record)
        stamp = part._stamp(target.lstat()) if reading else None
        return cls(path, target, folder, root, record, stamp)

    def check(self):
        target, folder = _local_target(self.selected, self.shelf_root, record=self.record)
        if (target, folder) != (self.target, self.folder) or (
                self.stamp is not None and part._stamp(target.lstat()) != self.stamp):
            label = "Registration file" if self.record else "Stock STEP"
            raise ValueError(f"{label} changed during the operation. Choose the file again.")


@dataclass(frozen=True)
class _RegistrationOpen:
    sidecar: _LocalFile
    raw: bytes
    record: stock_registration.Registration
    stock_file: _LocalFile

    def check_files(self):
        self.sidecar.check()
        self.stock_file.check()

    def verify_files(self, stock):
        self.check_files()
        if stock_registration.read(self.sidecar.target) != self.raw:
            raise ValueError("Registration file changed during comparison. Open it again.")
        if setup_project.read_bounded(self.stock_file.target, setup_project.STEP_LIMIT) != stock.raw:
            raise ValueError("Stock STEP changed during comparison. Choose the original file.")
        self.check_files()


def _reopen_registration(opening, source, reader, cancel):
    opening.check_files()
    result = stock_registration.remeasure(opening.record, source, opening.stock_file.target, reader, cancel)
    if not cancel.is_set():
        opening.verify_files(result.stock)
    return result


class _Reply:
    """The reader publishes once. The GUI consumes only its own current task."""

    def __init__(self):
        self.cancel = Event()
        self.done = Event()
        self.payload = (None, "")


@dataclass(frozen=True, eq=False)
class _Task:
    serial: int
    reply: _Reply
    stock: setup_project.Body | None
    comparison: stock_comparison.Comparison | None
    texts: tuple[str, ...]
    offset: tuple[float, ...] | None
    opening: _RegistrationOpen | None = None


@dataclass(frozen=True, eq=False)
class _PickerRequest:
    serial: int
    stock: setup_project.Body | None
    comparison: stock_comparison.Comparison | None
    inputs: tuple


def _run(work, task):
    result, error = None, ""
    reply = task.reply
    try:
        if not reply.cancel.is_set():
            result = work(reply.cancel)
    except solid_difference.DifferenceError as exc:
        error = str(exc)
        if exc.code == "unresolved":
            error = ("Contact could not be resolved. Review the translation." if task.opening is not None
                     else "The volume could not be resolved. Check XYZ and both STEP solids.")
    except (_StockRejected, part.PartError) as exc:
        error = str(exc)
    except ValueError as exc:
        if task.opening is not None:
            error = str(exc)
        else:
            error = ("Choose a readable, regular STEP file up to 16 MiB."
                     if task.offset is None else "Could not complete the stock comparison.")
    except Exception:
        error = ("Could not reopen the selected registration and Stock STEP." if task.opening is not None
                 else "Choose a readable, regular STEP file up to 16 MiB." if task.offset is None
                 else "Could not complete the stock comparison.")
    finally:
        # No Qt objects cross the worker boundary. Publish before signaling
        # completion so closing the window cannot discard a pending delivery.
        reply.payload = result, error
        reply.done.set()


def _describe(field, role, body):
    if body is None:
        text = f"{role} snapshot · Choose a STEP file"
        identity = text
    else:
        text = f"{role} snapshot · {body.name} · {body.key[5:17]}"
        identity = f"{role} snapshot · {body.name}\nSource {body.key}\nGeometry {body.index.geometry_digest}"
    field.setText(text)
    field.setAccessibleName(identity)
    field.setToolTip("<qt>" + escape(identity).replace("\n", "<br>") + "</qt>")


class StockComparisonDialog(WorkspaceDialog):
    def __init__(self, simulation, request):
        super().__init__(simulation)
        self.simulation, self.request = simulation, request
        self.stock = self.comparison = None
        self._task = None
        self._picking = None
        self._cancel_focus = None
        self._serial = 0
        self._stale = self._closed = False
        self.setWindowTitle("Compare stock")
        self.setObjectName("paper")
        layout = box(self, margins=(16, 12, 16, 12))

        sources = box(horizontal=True)
        self._part_label = ContextLabel("", "muted")
        self._stock_label = ContextLabel("", "muted")
        _describe(self._part_label, "Part", request.source)
        _describe(self._stock_label, "Stock", None)
        sources.addWidget(self._part_label, 1)
        sources.addWidget(self._stock_label, 1)
        self.choose_button = decorate(action("Choose stock…", self._choose, "line"), "open")
        sources.addWidget(self.choose_button)
        layout.addLayout(sources)

        registration = box(horizontal=True)
        self.open_registration_button = action(_OPEN_REGISTRATION, self.open_registration, "line")
        self.save_registration_button = action(_SAVE_REGISTRATION, self.save_registration, "line")
        self.save_registration_button.setToolTip("Save the two STEP fingerprints and XYZ for a fresh comparison")
        registration.addWidget(self.open_registration_button)
        registration.addWidget(self.save_registration_button)
        registration.addWidget(label("Registration stores fingerprints and XYZ. Keep both STEP files.",
                                     "muted", True), 1)
        self.commands_button = decorate(action("Commands", self.search, "line"), "search")
        self.commands_button.setToolTip("Find an available command  " + navigation.key("Ctrl+K"))
        registration.addWidget(self.commands_button)
        self.command_key = QShortcut(G.QKeySequence("Ctrl+K"), self)
        self.command_key.activated.connect(self.search)

        placement = box(horizontal=True)
        placement.addWidget(label("Stock translation"))
        self.axes = tuple(edit(f"{axis} stock translation in mm") for axis in "XYZ")
        for axis, field in zip("XYZ", self.axes):
            caption = label(f"{axis} · mm", "muted")
            caption.setBuddy(field)
            placement.addWidget(caption)
            placement.addWidget(field, 1)
            field.setText("0")
            field.textChanged.connect(self._edited)
        self.compare_button = action("Compare", self._compare, "main")
        placement.addWidget(self.compare_button)
        layout.addLayout(placement)
        layout.addLayout(registration)
        self.scope = label(
            "Temporary geometric comparison. Registration and physical blank unverified.\n"
            "XYZ in mm moves Stock from its exported position along the Part’s model axes. Orientation is fixed.",
            "muted", True)
        layout.addWidget(self.scope)

        self.view = self._difference_view()
        layout.addWidget(self.view, 1)

        footer = box(horizontal=True)
        self.status = label("Choose a different local STEP solid to compare.", "muted", True)
        footer.addWidget(self.status, 1)
        estimate = box(spacing=0)
        self._shared = label("", "heading")
        self._estimate = label("Geometric estimate at this translation", "muted")
        self._estimate.hide()
        estimate.addWidget(self._shared)
        estimate.addWidget(self._estimate)
        footer.addLayout(estimate)
        self.cancel_button = action("Cancel", self._cancel, "line")
        self.close_button = action("Close", lambda: self.done(W.QDialog.Rejected), "line")
        footer.addWidget(self.cancel_button)
        footer.addWidget(self.close_button)
        layout.addLayout(footer)

        self._tab_order()
        window = request.host
        screen = window.screen().availableGeometry()
        self.resize(min(1120, window.width()-32, screen.width()-28),
                    min(830, window.height()-44, screen.height()-56))
        self._registration_captions()
        self._watch = C.QTimer(self)
        self._watch.timeout.connect(self._poll)
        simulation._stock_comparison_generation.changed.connect(self._check_owner)
        self._watch.start(50)
        self._sync_controls()
        self.choose_button.setFocus(Qt.OtherFocusReason)

    def _difference_view(self):
        return DifferenceView(self, added_label="Excess", removed_label="Shortfall",
                              before_label="Part", after_label="Stock")

    def _tab_order(self):
        view = self.view
        controls = (self.choose_button, *self.axes, self.compare_button, view.regions, view.canvas,
                    *view.cameras.values(), view.frame_button, *view.layers.values(), view.faces,
                    self.open_registration_button,
                    self.save_registration_button, self.commands_button, self.cancel_button, self.close_button)
        for first, second in zip(controls, controls[1:]):
            self.setTabOrder(first, second)

    def _registration_captions(self):
        margins = self.layout().contentsMargins()
        wide = self.width() - margins.left() - margins.right() >= 1030
        self.open_registration_button.setText(_OPEN_REGISTRATION if wide else "Open registration…")
        self.save_registration_button.setText(_SAVE_REGISTRATION if wide else "Save registration…")

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._registration_captions()

    @property
    def busy(self):
        return self._task is not None and not self._task.reply.cancel.is_set()

    def _inputs(self):
        texts = tuple(field.text() for field in self.axes)
        try:
            return texts, tuple(setup_project.from_field(text, "mm") for text in texts)
        except ValueError:
            return texts, None

    def _sync_controls(self):
        available = not (self._stale or self._closed)
        ready = available and self._task is None and self._picking is None
        offset = self._inputs()[1]
        self.choose_button.setEnabled(ready)
        self.open_registration_button.setEnabled(ready)
        self.save_registration_button.setEnabled(ready and self.comparison is not None
                                                 and self.stock is not None and offset == self.comparison.offset
                                                 and self.view.result is self.comparison.difference)
        self.compare_button.setEnabled(ready and self.stock is not None and offset is not None)
        frozen = self._picking is not None or (self._task is not None and self._task.opening is not None)
        for field in self.axes:
            field.setEnabled(available and self.stock is not None and not frozen)
        self.cancel_button.setVisible(available and self.busy)

    def _clear_result(self):
        self.comparison = None
        self._shared.clear()
        self._shared.setAccessibleName("")
        self._shared.setToolTip("")
        self._estimate.hide()
        self.view.clear()

    def _retire(self):
        self._serial += 1
        if self._task is not None:
            self._task.reply.cancel.set()

    @C.Slot()
    def _check_owner(self):
        if not self._closed and not self._stale and (
                not _current(self.simulation, self.request) or self.simulation.timer.isActive()):
            self._stale = True
            self._retire()
            self._clear_result()
            self.status.setText("The active CAM study changed. Close and open Compare stock again.")
            self._watch.stop()
            self._sync_controls()
        return not (self._stale or self._closed)

    def actions_here(self):
        for title, button in (
                ("Choose stock…", self.choose_button), ("Compare", self.compare_button),
                (_OPEN_REGISTRATION, self.open_registration_button),
                (_SAVE_REGISTRATION, self.save_registration_button),
                ("Cancel", self.cancel_button), ("Close", self.close_button)):
            if button.isVisibleTo(self) and button.isEnabled():
                yield title, button, "Compare stock"
        if self.comparison is not None and self._task is None and self._picking is None:
            for button in self.view.layers.values():
                if button.isVisibleTo(self) and button.isEnabled() and not button.isChecked():
                    # A shared “stock” category would match “Show Stock alone” against Part too.
                    yield button.accessibleName(), button, "Layers"

    def _restore_focus(self, button):
        self.restore_after_popup()
        if (button is not None and isValid(button) and button.isVisibleTo(self) and button.isEnabled()
                and W.QApplication.activeWindow() in (None, self)
                and W.QApplication.activeModalWidget() is self
                and W.QApplication.applicationState() == Qt.ApplicationActive):
            button.setFocus(Qt.OtherFocusReason)

    def search(self):
        if (not self._check_owner() or self._picking is not None
                or W.QApplication.activeModalWidget() not in (None, self)):
            return
        serial = self._serial
        focused = self.focusWidget()
        entries = list(self.actions_here())
        dialog = navigation.CommandDialog(self, entries)
        try:
            chosen = dialog.selected if dialog.exec() else None
        finally:
            dialog.deleteLater()
        if not isValid(self) or not self._check_owner():
            return
        if serial == self._serial and chosen in entries and chosen in self.actions_here():
            button = chosen[1]
            self._restore_focus(button)
            button.click()
        else:
            self._restore_focus(focused)

    def _begin_picker(self, button):
        if (not self._check_owner() or not button.isEnabled() or self._picking is not None
                or self._task is not None or W.QApplication.activeModalWidget() not in (None, self)):
            return None
        self._serial += 1
        capture = self._picking = _PickerRequest(self._serial, self.stock, self.comparison, self._inputs())
        self._sync_controls()
        return capture

    def _picker_current(self, capture):
        return (isValid(self) and self._check_owner() and self._picking is capture
                and capture.serial == self._serial and self._task is None
                and capture.stock is self.stock and capture.comparison is self.comparison
                and capture.inputs == self._inputs())

    def _end_picker(self, capture, button):
        if isValid(self) and self._picking is capture:
            self._picking = None
            if self._check_owner():
                self._sync_controls()
                if self._task is not None:
                    self._restore_focus(self.cancel_button)
                elif self._serial == capture.serial:
                    self._restore_focus(button)

    def _open_status(self, message):
        if self.comparison is not None:
            message += " Earlier comparison shown."
        self.status.setText(message)

    def open_registration(self):
        button = self.open_registration_button
        capture = self._begin_picker(button)
        if capture is None:
            return False
        host = self.request.host
        try:
            name, _ = W.QFileDialog.getOpenFileName(
                self, "Open stock registration", host._picker_directory(), _REGISTRATION_FILTER)
            if not self._picker_current(capture) or not name:
                return False
            try:
                sidecar = _LocalFile.capture(Path(name), host.shelf, record=True, reading=True)
                raw = stock_registration.read(sidecar.target)
                sidecar.check()
                record = stock_registration.parse(raw)
                stock_registration.require_part(record, self.request.source)
            except ValueError as error:
                if self._picker_current(capture):
                    self._open_status(str(error))
                return False
            except OSError:
                if self._picker_current(capture):
                    self._open_status("Could not read the stock registration. Choose a readable .qstock file.")
                return False
            if not self._picker_current(capture):
                return False

            fields = ", ".join(f"{axis} {stock_registration.axis_text(value)}"
                               for axis, value in zip("XYZ", record.offset_mm))
            prompt = f"Choose the matching stock STEP · {record.stock.step_sha256[:12]} · {fields} mm"
            self._open_status(prompt + ".")
            name, _ = W.QFileDialog.getOpenFileName(self, prompt, host._picker_directory(), _STEP_FILTER)
            if not self._picker_current(capture):
                return False
            if not name:
                self._open_status("Opening cancelled.")
                return False
            try:
                sidecar.check()
                stock_file = _LocalFile.capture(Path(name), host.shelf, record=False, reading=True)
            except ValueError as error:
                self._open_status(str(error))
                return False
            except OSError:
                self._open_status("Could not read the registration or Stock STEP. Choose the original files.")
                return False
            if not self._picker_current(capture):
                return False
            opening = _RegistrationOpen(sidecar, raw, record, stock_file)
            work = partial(_reopen_registration, opening, self.request.source, self.request.reader)
            progress = "Opening registration…"
            if capture.comparison is not None:
                progress += " Earlier comparison shown."
            self._start(work, progress, texts=capture.inputs[0], offset=capture.inputs[1], opening=opening)
            return self._task is not None
        finally:
            self._end_picker(capture, button)

    def save_registration(self):
        button = self.save_registration_button
        capture = self._begin_picker(button)
        if capture is None:
            return False
        host = self.request.host
        try:
            extension = stock_registration.EXTENSION
            name, _ = W.QFileDialog.getSaveFileName(
                self, "Save a new stock registration",
                picker.suggestion("Stock registration", extension, host._setup_source),
                _REGISTRATION_FILTER, options=W.QFileDialog.DontConfirmOverwrite)
            if not self._picker_current(capture) or not name:
                return False
            try:
                path = Path(name)
                if not path.suffix:
                    path = path.with_suffix(extension)
                destination = _LocalFile.capture(path, host.shelf, record=True, reading=False)
                payload = stock_registration.pack(self.request.source, capture.stock, capture.comparison,
                                                  offset_mm=capture.inputs[1])
                destination.check()
            except ValueError as error:
                if self._picker_current(capture):
                    self.status.setText(str(error))
                return False
            except OSError:
                if self._picker_current(capture):
                    self.status.setText("Could not access the save destination. Choose a new name.")
                return False
            if not self._picker_current(capture):
                return False
            try:
                stamp = stock_registration.write(destination.target, payload)
                destination = replace(destination, stamp=stamp)
            except (OSError, stock_registration.SaveUnconfirmedError):
                if self._picker_current(capture):
                    self.status.setText(_UNCONFIRMED)
                return False
            except ValueError as error:
                if self._picker_current(capture):
                    self.status.setText(str(error))
                return False
            try:
                destination.check()
                confirmed = stock_registration.read(destination.target) == payload
                destination.check()
            except (OSError, ValueError):
                confirmed = False
            if not self._picker_current(capture):
                return False
            self.status.setText("Registration saved. Keep both STEP files." if confirmed else _UNCONFIRMED)
            return confirmed
        finally:
            self._end_picker(capture, button)

    def _choose(self):
        if not self._check_owner() or not self.choose_button.isEnabled():
            return
        host = self.request.host
        serial, stock = self._serial, self.stock
        name, _ = W.QFileDialog.getOpenFileName(
            self, "Choose a stock STEP model", host._picker_directory(), _STEP_FILTER)
        if not isValid(self) or not self._check_owner():
            return
        self.restore_after_popup()
        # A native picker can process other events. Even an edit restored to
        # its initial text or another completed read retires this request.
        if (serial != self._serial or stock is not self.stock
                or self._task is not None or self._picking is not None):
            return
        if name:
            work = partial(_read_stock, Path(name), self.request.reader, host.shelf, self.request.source_key)
            self._start(work, "Reading stock STEP…")

    def _edited(self):
        if not self._check_owner():
            return
        self._retire()
        self._clear_result()
        valid = self._inputs()[1] is not None
        self.status.setText("Choose Compare to measure this translation." if valid else
                            "Enter a decimal from −100,000 to 100,000 mm for each axis.")
        self._sync_controls()

    def _compare(self):
        if not self._check_owner() or not self.compare_button.isEnabled():
            return
        texts, offset = self._inputs()
        if offset is None:
            return
        self._clear_result()
        work = partial(stock_comparison.assess, self.request.source, self.stock,
                       self.request.reader, offset=offset)
        self._start(work, "Measuring both directions…", texts=texts, offset=offset)

    def _start(self, work, message, *, texts=(), offset=None, opening=None):
        self._serial += 1
        reply = _Reply()
        task = self._task = _Task(self._serial, reply, self.stock, self.comparison, texts, offset, opening)
        self.simulation._stock_comparison_pending = reply.done
        self._abort = self.destroyed.connect(reply.cancel.set)
        self.status.setText(message)
        self._sync_controls()
        try:
            # Reader cleanup must finish on normal application exit, even after
            # its dialog has already retired the result.
            Thread(target=_run, args=(work, task), name="QCAM stock comparison", daemon=False).start()
        except (OSError, RuntimeError):
            self._task = None
            reply.done.set()
            C.QObject.disconnect(self._abort)
            self.status.setText("Could not start the stock comparison. Try again.")
            self._sync_controls()

    @C.Slot()
    def _poll(self):
        if not self._check_owner():
            return
        task = self._task
        if task is None or not task.reply.done.is_set():
            return
        C.QObject.disconnect(self._abort)
        result, error = task.reply.payload
        if task.opening is not None:
            self._watch.stop()
            try:
                if self._registration_current(task):
                    if error or result is None:
                        self._open_status(error or "No verified registration result was returned. Open it again.")
                    else:
                        self._show_registration(task, result)
            finally:
                if isValid(self):
                    self._task = None
                    # Hiding a focused Cancel would otherwise move focus to
                    # Close. Do not override a deliberate move during loading.
                    focused = self.focusWidget()
                    restore = (focused is self.cancel_button or
                               (self._cancel_focus is not None and focused is self._cancel_focus))
                    opened = self.comparison is not None and self.comparison is not task.comparison
                    self._cancel_focus = None
                    if self._check_owner():
                        self._watch.start()
                    self._sync_controls()
                    if restore and not self._stale:
                        self._restore_focus(self.view.regions if opened else self.open_registration_button)
            return
        self._task = None
        if task.serial != self._serial or task.reply.cancel.is_set():
            self._sync_controls()
            return
        if error or result is None:
            self.status.setText((error or "No verified stock result was returned.") + " Try again.")
        elif task.offset is None and not _single_solid(result):
            self.status.setText("Choose a self-contained single-solid STEP file.")
        elif task.offset is None and result.key == self.request.source_key:
            self.status.setText("Choose a STEP file with different source bytes from the part.")
        elif task.offset is None:
            self.stock = result
            _describe(self._stock_label, "Stock", result)
            for field in self.axes:
                with C.QSignalBlocker(field):
                    field.setText("0")
            self._clear_result()
            self.status.setText("Stock snapshot loaded. Check XYZ and choose Compare.")
        else:
            self._show_comparison(task, result)
        self._sync_controls()

    def _show_comparison(self, task, comparison):
        try:
            if (type(comparison) is not stock_comparison.Comparison or task.stock is not self.stock
                    or (task.texts, task.offset) != self._inputs() or comparison.offset != task.offset):
                raise ValueError
            self.view.set_result(self.request.source, task.stock, comparison.difference)
        except (AttributeError, ValueError):
            self._clear_result()
            self.status.setText("The result did not match the current STEP snapshots and translation. Try again.")
            return
        self._show_quantities(comparison)
        self.status.setText("Comparison ready. Select a region to inspect it.")

    def _registration_current(self, task):
        return (isValid(self) and self._check_owner() and self._task is task
                and task.serial == self._serial and not task.reply.cancel.is_set()
                and task.stock is self.stock and task.comparison is self.comparison
                and (task.texts, task.offset) == self._inputs())

    def _show_registration(self, task, result):
        opening = task.opening
        source = self.request.source
        replacement = None
        try:
            if (type(result) is not stock_registration.Restored or result.part is source
                    or not _single_solid(result.part) or result.part.raw != source.raw
                    or result.stock is task.stock or not _single_solid(result.stock)
                    or result.stock.key != "step:" + opening.record.stock.step_sha256
                    or result.stock.index.geometry_digest != opening.record.stock.geometry_sha256
                    or type(result.comparison) is not stock_comparison.Comparison
                    or result.comparison.offset != opening.record.offset_mm):
                raise ValueError("The new measurement does not match this stock registration.")
            stock_registration.require_part(opening.record, result.part)
            fields = tuple(stock_registration.axis_text(value) for value in opening.record.offset_mm)
            if (tuple(setup_project.from_field(text, "mm") for text in fields) != opening.record.offset_mm
                    or any(len(text) > field.maxLength() for field, text in zip(self.axes, fields))):
                raise ValueError("The saved XYZ cannot be applied exactly in Compare stock.")
            replacement = self._difference_view()
            replacement.set_result(source, result.stock, result.comparison.difference)
            if replacement.result is not result.comparison.difference:
                raise ValueError("The new view could not verify the stock measurement.")
            # The worker checked the bytes and stamps after measurement.
            # Only recheck the file identities here to avoid a STEP read in Qt.
            opening.check_files()
            if not self._registration_current(task):
                return
            old = self.view
            if self.layout().replaceWidget(old, replacement) is None:
                raise ValueError("The new measurement could not be shown. Open the registration again.")
            self.view = replacement
            replacement = None
            old.hide()
            old.deleteLater()
            self.stock = result.stock
            _describe(self._stock_label, "Stock", result.stock)
            for field, text in zip(self.axes, fields):
                with C.QSignalBlocker(field):
                    field.setText(text)
            self._tab_order()
            self.view.show()
            self._show_quantities(result.comparison)
            self.status.setText("Registration opened. Comparison remeasured.")
        except ValueError as error:
            if self._registration_current(task):
                self._open_status(str(error))
        except OSError:
            if self._registration_current(task):
                self._open_status("Could not confirm the registration or Stock STEP after measurement.")
        except (AttributeError, TypeError):
            if self._registration_current(task):
                self._open_status("The new measurement does not match this stock registration.")
        finally:
            if replacement is not None and isValid(replacement):
                replacement.deleteLater()

    def _show_quantities(self, comparison):
        self.comparison = comparison
        shared = comparison.shared_mm3
        self._shared.setText(f"Shared volume · {volume_text(shared)} mm³")
        detail = f"Shared volume {shared!r} mm³"
        self._shared.setAccessibleName(detail)
        self._shared.setToolTip(detail)
        self._estimate.show()

    def _cancel(self):
        if self.busy:
            opening = self._task.opening
            self._retire()
            if opening is not None:
                self._open_status("Opening cancelled.")
            else:
                self.status.setText("Cancelled. Choose stock or compare again.")
            self._sync_controls()
            if opening is not None:
                # Do not take focus back if the reviewer moves while the job drains.
                self._cancel_focus = self.focusWidget()

    def reject(self):
        if self.busy:
            self._cancel()
        else:
            super().reject()

    def done(self, result):
        if not self._closed:
            self._closed = True
            self._watch.stop()
            self._retire()
        super().done(result)

    def closeEvent(self, event):
        self.done(W.QDialog.Rejected)
        event.accept()

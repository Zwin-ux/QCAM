"""Review a proposed change against an immutable plate study."""
from pathlib import Path
from threading import Event, Thread

from qcam_core import bore_revision, plate_edit, setup_project
from .cut_view import CutView
from .studio import decorate
from .picker import outside_app
from .qt_compat import Qt, QtCore as C, QtWidgets as W, Signal
from .setup_widgets import action, box, label, rule


def assignment(choice):
    if choice.tool:
        return f"Covered    ·    Ø{choice.tool.diameter:g} mm disk, row {choice.tool.row}"
    return "Unresolved    ·    " + choice.reason


class VariantDialog(W.QDialog):
    """A separate document is published only by an explicit Save STEP copy."""
    ready = Signal(object, object, str)

    def __init__(self, sim, index, proposed=None, *, sketch=None):
        super().__init__(sketch or sim.host)
        self.setWindowTitle("Review hole diameter")
        self.resize(900, 580)
        self.sim, self.source, self.study = sim, sim.source, sim.study
        self.index = index
        self.choice = self.study.choices[index]
        h = self.choice.hole
        self.job = self.result = self.record = None
        self.ready.connect(self._receive, Qt.QueuedConnection)
        self.finished.connect(self._closed)
        col = box(self, margins=(20, 17, 20, 15), spacing=10)
        header = box(horizontal=True)
        header.addWidget(label("DESIGN   /", "eyebrow"))
        header.addWidget(label(f"Through hole {index + 1}", "big"), 1)
        self.original = action("Original", lambda: self._show(False), "line")
        self.changed = action("Variant", lambda: self._show(True), "line")
        for button in (self.original, self.changed):
            button.setCheckable(True)
            header.addWidget(button)
        self.original.setShortcut("Ctrl+Z")
        self.original.setToolTip("Undo this enlargement in the preview")
        self.changed.setShortcut("Ctrl+Shift+Z")
        self.changed.setToolTip("Redo the verified enlargement")
        col.addLayout(header)
        row = box(horizontal=True, spacing=18)
        self.view = CutView()
        self.view.final_coverage = True
        self.view.setObjectName("canvas")
        self.view.setMinimumSize(310, 280)
        row.addWidget(self.view, 1)
        side = W.QWidget()
        side.setFixedWidth(292)
        self.detail = detail = box(side, margins=(0, 8, 0, 0), spacing=9)
        row.addWidget(side)
        detail.addWidget(label(f"Original    ·    Ø{h.diameter:g} mm", "heading"))
        detail.addWidget(label(f"Rim center in mm    ·    {', '.join(f'{v:g}' for v in h.center)}\n"
                               f"Depth    {h.depth:g} mm\n{assignment(self.choice)}", "muted", True))
        detail.addWidget(rule())
        title = "From plate sketch" if sketch else "Proposed by terminal" if proposed is not None else "New diameter"
        detail.addWidget(label(title, "heading"))
        self.size_field = W.QDoubleSpinBox()
        self.size_field.setDecimals(6)
        self.size_field.setRange(0, 100000)
        self.size_field.setSingleStep(0.1)
        self.size_field.setSuffix(" mm")
        self.size_field.setMinimumHeight(34)
        self.size_field.setAccessibleName("New diameter in millimeters")
        self.size_field.setValue(proposed if proposed is not None else h.diameter)
        self.size_field.valueChanged.connect(self._reset)
        detail.addWidget(self.size_field)
        self.preview = action("Rebuild and analyze", self.rebuild, "main")
        self.preview.setDefault(True)
        detail.addWidget(self.preview)
        self.status = label("", "result", True)
        detail.addWidget(self.status)
        self.inspect = action("Inspect cutters and holders…", self.inspect_choice, "line")
        detail.addWidget(self.inspect)
        detail.addStretch()
        detail.addWidget(label("This changes a copy of the solid. The active review, fixture and "
                               "motion still describe the original. Recheck placement on the new part.",
                               "muted", True))
        col.addLayout(row, 1)
        col.addWidget(rule())
        foot = box(horizontal=True)
        self.open_record = action("Open revision…", self.choose_revision, "line",
                                  "Rebuild a saved edit on this same bore, plate and library")
        self.save_record = action("Save revision…", self.choose_record, "line",
                                  "Save a reversible bore edit separately from the original solid")
        foot.addWidget(self.open_record)
        foot.addWidget(self.save_record)
        self.save_project = action("Save plate project…", self.choose_project, "line",
                                   "Include the original STEP and this edit. Requires the same library to reopen.")
        foot.addWidget(self.save_project)
        foot.addStretch()
        self.close_button = action("Close", self.reject, "line")
        self.save = action("Save STEP copy…", self.choose_destination, "main")
        foot.addWidget(self.close_button)
        foot.addWidget(decorate(self.save, "save", "#ffffff"))
        col.addLayout(foot)
        self._reset()
        self.size_field.setFocus()
        self.size_field.selectAll()

    def _enable_records(self, enabled):
        self.save_project.setEnabled(enabled)
        self.save_record.setEnabled(enabled)

    def _current(self):
        return (self.sim.active and self.sim.study is self.study and self.sim.source is self.source
                and not self.sim.host.job and not self.sim.host.publication)

    def inspect_choice(self):
        if not self._current() or self.job or not self.view.study:
            return
        from .cutter_panel import CutterDialog
        dialog = CutterDialog(self.view.study, self.view.index, self)
        dialog.exec()
        dialog.deleteLater()

    def _closed(self):
        if self.job is not None:
            self.job.set()
            self.job = None
        self.result = self.record = None
        self._enable_records(False)

    def _show(self, variant):
        if variant and not self.result:
            return
        body, study, index = self.result if variant else (self.source, self.study, self.index)
        if not self.view.set_part(body.mesh, self.view.generation + 1):
            self.status.setText("Cannot display this solid.")
            self.save.setEnabled(False)
            return
        if self.record and variant != (self.record["active"] == "child"):
            self.record = (bore_revision.redo if variant else bore_revision.undo)(self.record)
        self.view.study, self.view.index = study, index
        self.view.fraction = 1.
        self.view.setAccessibleName("Variant hole" if variant else "Original hole")
        self.original.setChecked(not variant)
        self.changed.setChecked(variant)
        self.save.setEnabled(variant and not self.published and not self.job)
        self._enable_records(bool(self.record) and not self.job)
        self.view.update()

    def _reset(self):
        self._closed()
        self.inspect.setEnabled(True)
        self.open_record.setEnabled(True)
        self.published = False
        self.changed.setEnabled(False)
        self.save.setEnabled(False)
        self.preview.setEnabled(self.size_field.value() > self.choice.hole.diameter + 1e-5)
        self.status.setText("Enter a larger diameter. The center and plate thickness stay fixed."
                            if not self.preview.isEnabled() else "Rebuild to check edges and nearby openings.")
        if self.view.study is not self.study:
            self._show(False)

    def rebuild(self):
        if self.job or not self._current() or not self.preview.isEnabled():
            return
        self._reset()
        self._start(self.size_field.value())

    def _start(self, diameter, saved=None):
        self.preview.setEnabled(False)
        self.save.setEnabled(False)
        self._enable_records(False)
        self.inspect.setEnabled(False)
        self.open_record.setEnabled(False)
        self.status.setText("Checking the revised solid and recalculating coverage…")
        self.job = cancel = Event()
        source, study, index = self.source, self.study, self.index
        reader = self.sim.host.reader

        def run():
            error, result = "", None
            try:
                body, after, j, receipt = plate_edit.rebuild(source, study, index, diameter, reader, cancel)
                if saved is not None:
                    record = bore_revision.reopen(saved, receipt, study, after)
                else:
                    try:
                        record = bore_revision.create(bore_revision.archive_receipt(receipt, study, after))
                    except ValueError:
                        # An independently verified STEP can still be inspected without a revision record.
                        record = None
                result = (body, after, j), record, saved is not None
            except ValueError as exc:
                error = str(exc)
            except Exception:
                error = "Rebuild failed. Check the reader and try again."
            if not cancel.is_set():
                try:
                    self.ready.emit(cancel, result, error)
                except RuntimeError:
                    # A project dialog may have closed between cancellation and delivery.
                    pass

        Thread(target=run, name="QCAM plate variant", daemon=False).start()

    def _receive(self, cancel, result, error):
        if cancel is not self.job or cancel.is_set():
            return
        self.job = None
        self.inspect.setEnabled(True)
        self.open_record.setEnabled(True)
        self.preview.setEnabled(self.size_field.value() > self.choice.hole.diameter + 1e-5)
        if not self._current():
            self.status.setText("The active study changed. Close this preview.")
            return
        if result is None:
            self.status.setText(error or "Cannot verify that change.")
            self._enable_records(bool(self.record))
            self.save.setEnabled(bool(self.result) and self.changed.isChecked() and not self.published)
            return
        self.present(*result)

    def present(self, variant, record, restored):
        """Display an independently rebuilt result belonging to the current study."""
        self.result, self.record = variant, record
        if restored:
            with C.QSignalBlocker(self.size_field):
                self.size_field.setValue(self.record["after_mm"])
            self.preview.setEnabled(True)
            self.published = False
        body, study, index = self.result
        choice = study.choices[index]
        delta = self.source.mesh["volume"] - body.mesh["volume"]
        self.status.setText(f"Variant    ·    Ø{choice.hole.diameter:g} mm\n"
                            f"{delta:,.4f} mm³ less material\n{assignment(choice)}\n"
                            f"Coverage    {self.study.simulated} → {study.simulated} of {len(study.choices)}")
        self.changed.setEnabled(True)
        self._show(not self.record or self.record["active"] == "child")
        if not self.record:
            self.status.setText(self.status.text() + "\nRevision evidence unavailable.")

    def choose_revision(self):
        name, _ = W.QFileDialog.getOpenFileName(self, "Open a saved bore revision", "",
                                                "Create Mill bore revision (*.qrev)")
        if name:
            self.restore_revision(Path(name))

    def _valid_path(self, path):
        shelf = self.sim.host.shelf
        return (path.is_absolute() and path.suffix.lower() == ".qrev"
                and not (shelf and shelf.contains(path)))

    def restore_revision(self, path):
        """Recompute first. Never expose geometry or coverage from an unverified file."""
        if not self._current() or self.job:
            return False
        try:
            if not self._valid_path(path):
                raise ValueError
            text = setup_project.read_bounded(path, 8192).decode("ascii")
            index, diameter = bore_revision.target(text, self.study)
            if index != self.index:
                raise ValueError
        except (OSError, ValueError, TypeError, OverflowError, RecursionError):
            self.status.setText("Check the revision file, original bore, plate and Fusion library.")
            return False
        self._start(diameter, text)
        return True

    def choose_record(self):
        name, _ = W.QFileDialog.getSaveFileName(
            self, "Save a separate revision", "Bore revision.qrev", "Create Mill bore revision (*.qrev)",
            options=W.QFileDialog.DontConfirmOverwrite)
        if name:
            path = Path(name)
            self.publish_revision(path if path.suffix else path.with_suffix(".qrev"))

    def publish_revision(self, path):
        if not self.record or self.job or not self._current() or not self.save_record.isEnabled():
            return False
        try:
            if not self._valid_path(path) or not outside_app(path):
                raise ValueError
            raw = bore_revision.dumps(self.record).encode("ascii")
            setup_project._write_snapshot(path, raw, None, 8192)
            if setup_project.read_bounded(path, 8192) != raw:
                raise ValueError
        except (OSError, ValueError):
            self.status.setText("Revision unconfirmed. Check the destination and use a new .qrev name.")
            return False
        self.status.setText("Saved a verified edit. Reopen it with this plate, bore and library.")
        return True

    def choose_project(self):
        name, _ = W.QFileDialog.getSaveFileName(
            self, "Save project including the original STEP", "Plate project.qplate",
            "Create Mill plate with original STEP (*.qplate)", options=W.QFileDialog.DontConfirmOverwrite)
        if name:
            path = Path(name)
            self.publish_project(path if path.suffix else path.with_suffix(".qplate"))

    def publish_project(self, path):
        from qcam_core import plate_project
        if not self.record or self.job or not self._current() or not self.save_project.isEnabled():
            return False
        shelf = self.sim.host.shelf
        try:
            if (not outside_app(path) or path.suffix.lower() != ".qplate"
                    or (shelf and shelf.contains(path))):
                raise ValueError
            payload = plate_project.pack(self.source, self.record)
            setup_project._write_snapshot(path, payload, None, plate_project.MAX_BYTES)
            if setup_project.read_bounded(path, plate_project.MAX_BYTES) != payload:
                raise ValueError
        except (OSError, ValueError):
            self.status.setText("Project unconfirmed. Choose a fresh .qplate name outside the drafts folder.")
            return False
        self.status.setText("Saved the original STEP and edit. Connect the same Fusion library before reopening.")
        return True

    def choose_destination(self):
        if not self.result or not self._current() or not self.changed.isChecked():
            return
        name, _ = W.QFileDialog.getSaveFileName(
            self, "Save a separate STEP solid", "Plate variant.step", "STEP (*.step *.stp)",
            options=W.QFileDialog.DontConfirmOverwrite)
        if name:
            path = Path(name)
            self.publish(path if path.suffix else path.with_suffix(".step"))

    def publish(self, path):
        if (not self.result or not self._current() or not self.save.isEnabled()
                or self.view.study is not self.result[1] or not self.changed.isChecked() or self.published):
            return False
        shelf = self.sim.host.shelf
        if (path.suffix.lower() not in (".stp", ".step") or not outside_app(path)
                or (shelf and shelf.contains(path))):
            self.status.setText("Use a new STEP filename outside the recovery folder.")
            return False
        body = self.result[0]
        try:
            setup_project._write_snapshot(path, body.raw, None, setup_project.STEP_LIMIT)
            if setup_project.read_bounded(path, setup_project.STEP_LIMIT) != body.raw:
                raise ValueError
        except (ValueError, OSError):
            self.status.setText("Copy unconfirmed. Check the destination and use a fresh name. "
                                "Existing files cannot be replaced.")
            return False
        self.published = True
        self.status.setText("Saved and verified a separate STEP. Open it to start a new study.")
        self.save.setEnabled(False)
        return True

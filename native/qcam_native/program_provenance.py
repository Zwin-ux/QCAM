"""Inspect or declare the producer of the open Virtual Mill original."""
from pathlib import Path

from qcam_core import program_provenance as metadata, setup_project
from . import picker
from .studio import decorate
from .qt_compat import Qt, QtGui as G, QtWidgets as W


class ProducerDialog(W.QDialog):
    """One draft bound to the exact original that was on screen when opened."""

    def __init__(self, panel):
        super().__init__(panel)
        self.panel = panel
        self.original = panel.session.original
        self.baseline = panel.declaration
        self.stored = panel.declaration_saved
        self.setWindowTitle("Producer record")
        self.resize(646, 530)
        layout = W.QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(10)
        head = W.QHBoxLayout()
        title = W.QLabel("Producer record")
        title.setObjectName("big")
        head.addWidget(title)
        head.addStretch()
        self.open_button = self._button("Open record…", self._choose_record)
        decorate(self.open_button, "open")
        head.addWidget(self.open_button)
        layout.addLayout(head)

        scope = "Working copy differs" if panel.text_changed() else "Working copy matches"
        self.scope = W.QLabel(f"Original SHA-256   ·   {len(self.original.data):,} bytes   ·   {scope}")
        self.scope.setObjectName("heading")
        layout.addWidget(self.scope)
        self.identity = W.QLineEdit(self.original.digest)
        self.identity.setAccessibleName("Original SHA-256")
        self.identity.setToolTip("Original SHA-256")
        self.identity.setReadOnly(True)
        self.identity.setFont(G.QFontDatabase.systemFont(G.QFontDatabase.SystemFont.FixedFont))
        self.identity.setCursorPosition(0)
        layout.addWidget(self.identity)
        note = W.QLabel("All entries are unverified. Blank fields stay unknown. "
                        "Save stores these labels and the original fingerprint in a new file.")
        note.setWordWrap(True)
        note.setObjectName("muted")
        layout.addWidget(note)
        form = W.QFormLayout()
        form.setFieldGrowthPolicy(W.QFormLayout.AllNonFixedFieldsGrow)
        form.setVerticalSpacing(7)
        form.setHorizontalSpacing(16)
        self.fields = {}
        for name, caption, hint in (
            ("producer", "Producer", "Required · software or organization"),
            ("release", "Release or build", "Unknown"),
            ("post", "Postprocessor", "Unknown"),
            ("revision", "Post revision", "Unknown"),
            ("settings", "Post settings", "Unknown"),
            ("evidence", "Evidence reference", "Required · public document ID or description"),
        ):
            label = W.QLabel(caption)
            field = W.QLineEdit()
            field.setAccessibleName(caption)
            field.setPlaceholderText(hint)
            label.setBuddy(field)
            self.fields[name] = field
            form.addRow(label, field)
        layout.addLayout(form)
        self.status = W.QLabel()
        self.status.setWordWrap(True)
        self.status.setObjectName("message")
        self.status.setTextFormat(Qt.PlainText)
        self.status.setMinimumHeight(self.status.fontMetrics().height() * 2)
        layout.addWidget(self.status)
        layout.addStretch()
        actions = W.QHBoxLayout()
        self.detach_button = self._button("Detach", self._detach)
        self.detach_button.setEnabled(panel.declaration is not None)
        actions.addWidget(self.detach_button)
        actions.addStretch()
        self.cancel_button = self._button("Cancel", self.reject)
        self.save_button = self._button("Save and attach…", self._choose_destination)
        decorate(self.save_button, "save")
        self.apply_button = self._button("Apply", self.apply, "main")
        for button in (self.cancel_button, self.save_button, self.apply_button):
            actions.addWidget(button)
        layout.addLayout(actions)
        self._populate()
        for field in self.fields.values():
            field.textChanged.connect(self._update)
        self.fields["producer"].setFocus()

    def _button(self, text, slot, role="line"):
        button = W.QPushButton(text)
        button.setObjectName(role)
        button.setAutoDefault(False)
        button.clicked.connect(slot)
        return button

    def _populate(self):
        self.initial = {name: getattr(self.baseline, name, "") for name in self.fields}
        for name, field in self.fields.items():
            field.setText(self.initial[name])
            field.setCursorPosition(0)
        self._update()

    def _changed(self):
        return any(field.text() != self.initial[name] for name, field in self.fields.items())

    def _update(self):
        saved = self.stored and not self._changed()
        self.apply_button.setText("Attach record" if saved else "Use for session")
        self.open_button.setEnabled(not self._changed())
        self.open_button.setToolTip(
            "Cancel these edits before loading a different record." if self._changed() else "")
        self.status.setText("Matching original. Producer remains unverified." if saved
                            else "Enter single-line labels without file paths. Use only public details.")

    def _current(self):
        if self.panel.session.original is not self.original:
            raise ValueError("The open document changed. Close this record and reopen Producer.")

    def _record(self):
        self._current()
        return metadata.declare(self.original, **{k: f.text() for k, f in self.fields.items()})

    def _path(self, path):
        path = Path(path)
        if path.suffix.lower() != ".qproducer" or not picker.outside_app(path):
            raise ValueError("Choose a .qproducer file outside the application folder.")
        if self.panel.in_drafts(path):
            raise ValueError("Choose a record outside the drafts folder.")
        return path

    def _choose_record(self):
        name, _ = W.QFileDialog.getOpenFileName(
            self, "Open producer record", "", "Producer record (*.qproducer *.QPRODUCER)")
        if name:
            self.load_path(Path(name))

    def load_path(self, path):
        if self._changed():
            self.status.setText("Cancel pending edits before loading another record.")
            return False
        try:
            self._current()
            raw = setup_project.read_bounded(self._path(path), metadata.MAX_BYTES)
            record = metadata.unpack(raw, self.original)
        except OSError:
            self.status.setText("Cannot read this producer record.")
            return False
        except ValueError as exc:
            self.status.setText(str(exc))
            return False
        self.baseline = record
        self.stored = True
        self._populate()
        return True

    def _choose_destination(self):
        try:
            self._record()
        except ValueError as exc:
            self.status.setText(str(exc))
            return
        name, _ = W.QFileDialog.getSaveFileName(
            self, "Save a new producer record", picker.suggestion("Producer", ".qproducer"),
            "Producer record (*.qproducer)", options=W.QFileDialog.DontConfirmOverwrite)
        if name:
            path = Path(name)
            self.save_path(path if path.suffix else path.with_suffix(".qproducer"))

    def save_path(self, path):
        try:
            record = self._record()
            path = self._path(path)
            data = metadata.pack(record, self.original)
            if not self._replacement_allowed(record):
                return False
            self._current()
            setup_project._write_snapshot(path, data, None, metadata.MAX_BYTES)
            if setup_project.read_bounded(path, metadata.MAX_BYTES) != data:
                raise ValueError("Save unconfirmed. Check the destination.")
        except OSError:
            self.status.setText("Save unconfirmed. Check the destination and choose a fresh name.")
            return False
        except ValueError as exc:
            self.status.setText(str(exc))
            return False
        return self._attach(record, True)

    def apply(self):
        try:
            record = self._record()
        except ValueError as exc:
            self.status.setText(str(exc))
            return False
        if not self._replacement_allowed(record):
            return False
        return self._attach(record, self.stored and record == self.baseline)

    def _replacement_allowed(self, record):
        # An opened record can supersede a different session-only declaration.
        # Ask before writing, then recheck identity after the nested event loop.
        return (not self.panel.unsaved_declaration() or record == self.panel.declaration
                or self.baseline == self.panel.declaration or self._allow_discard())

    def _detach(self):
        if self._changed() or self.panel.unsaved_declaration():
            if not self._allow_discard():
                return
        self._attach(None, False)

    def _attach(self, record, saved):
        try:
            self._current()
        except ValueError as exc:
            self.status.setText(str(exc))
            return False
        self.panel.declaration = record
        self.panel.declaration_saved = saved
        self.panel.refresh_declaration()
        if record is None:
            self.panel.status.setText("Record detached. Saved files are unchanged.")
        elif saved:
            self.panel.status.setText("Producer record attached to original bytes. Labels are unverified.")
        else:
            self.panel.status.setText("Producer declared for this session only. Save in Producer to keep it.")
        self.accept()
        return True

    def _allow_discard(self):
        return W.QMessageBox.question(
            self, "Discard producer details?", "Discard unsaved producer details?",
            W.QMessageBox.Discard | W.QMessageBox.Cancel, W.QMessageBox.Cancel) == W.QMessageBox.Discard

    def reject(self):
        if not self._changed() or self._allow_discard():
            super().reject()

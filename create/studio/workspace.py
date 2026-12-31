"""Workspace actions for deliberate local save and reopen. No live model requests."""

import json
from PySide6 import QtCore as C, QtWidgets as W
from studio import conversation, documents, measure, transport
from studio.controls import icon, label, row, Selector


def speaker(kind, style):
    who = transport.NAMES[kind]
    if style == "summary":
        return "Create · Checked " + who + " model"
    if style == "advice":
        return who + " · Reply only"
    return who


class SessionActions:
    def setup_sessions(self):
        self.turns = []
        self.notes = {}
        self.unsaved_note = False
        self.opening = None
        self.stop_opening = False
        self.new_menu.addSeparator()
        self.open_part = self.new_menu.addAction(icon("folder"), "Open part…", self.import_part)
        self.open_project_action = self.new_menu.addAction(
            icon("folder"), "Open project…", self.open_project_file
        )
        self.save_project_action = self.new_menu.addAction(
            icon("export"), "Save project as…", self.save_project_file
        )
        self.compare_action = self.new_menu.addAction(
            icon("export"), "Save browser comparison…", self.export_comparison
        )
        self.mill_action = self.new_menu.addAction(
            icon("export"), "Export for Create Mill…", self.export_mill
        )
        self.restore_action = self.new_menu.addAction("Restore as new revision", self.restore_revision)
        self.new_menu.addSeparator()
        self.open_saved = self.new_menu.addAction(icon("folder"), "Open conversation…", self.open_session)
        self.save_saved = self.new_menu.addAction(icon("export"), "Save conversation…", self.save_session)
        self.note_action = self.new_menu.addAction("Review note…", self.edit_note)
        self.example = self.root / "examples" / "Flange.qcamchat"
        self.demo = None
        if self.example.is_file() and not self.example.is_symlink():
            self.demo = self.new_menu.addAction("Open recorded flange", self.recorded_session)
        self.new_menu.addSeparator()

    def safe_to_replace(self):
        if not self.chat.messages and not self.chat.prompt.toPlainText().strip():
            return True
        if self.unsaved_note:
            return self.confirm_note_exit()
        return (
            W.QMessageBox.question(
                self,
                "Open conversation",
                "Replace this conversation? Unsaved messages and draft text will close. Your models stay on disk.",
                W.QMessageBox.Yes | W.QMessageBox.Cancel,
                W.QMessageBox.Cancel,
            )
            == W.QMessageBox.Yes
        )

    def project_ready(self):
        return (
            not self.opening
            and self._pending is None
            and not self._closing
            and self.pages.currentIndex() == 0
            and not self.stock.plan
            and not self.project_key
        )

    def save_project_file(self):
        if not self.project_ready() or self.index < 0:
            return
        snapshot = tuple(self.revisions)
        active = self.index + 1
        parents = [self.parent_number(n) for n in range(1, len(snapshot) + 1)]

        def recheck():
            if not self.project_ready() or active != self.index + 1 or tuple(self.revisions) != snapshot:
                raise ValueError("The selected project changed. Save again.")
            for item in snapshot:
                documents.checked_set(self.output, item)

        try:
            raw = conversation.encode_project(
                snapshot,
                parents,
                active,
                lambda item: documents.checked_file(self.output, item, "part.zip")[1],
            )
            name = f"{snapshot[active - 1]['spec']['kind']}-r{active:02d}.createproject"
            if documents.new_document(self, "Save project as", name, raw, before_write=recheck):
                self.notify_status(
                    "Project saved with all revisions. Chat, notes and pin checks stay separate."
                )
        except ValueError as exc:
            self.warn(str(exc))
        except (OSError, transport.Unavailable):
            self.warn("Couldn’t verify or save the project. Use a fresh name on a local disk.")

    def open_project_file(self):
        if not self.project_ready():
            return
        try:
            raw = documents.pick_document(self, "Open project", ".createproject", conversation.PROJECT_LIMIT)
            if raw and self.project_ready() and self.safe_to_replace() and self.project_ready():
                self.load_session(raw, project_file=True)
        except (ValueError, OSError):
            self.warn("Couldn’t read this Create project. Choose a file up to 32 MiB.")

    def restore_revision(self):
        if not self.project_ready() or not 0 <= self.index < len(self.revisions) - 1:
            return
        if self.chat.prompt.toPlainText().strip():
            self.warn("Send or clear the draft before restoring a revision.")
            return
        try:
            item = self.revisions[self.index]
            documents.checked_set(self.output, item)
        except (ValueError, OSError, transport.Unavailable):
            self.warn("The revision files changed. Reopen the saved project.")
            return
        self.chat.choose("local")
        self.submit(
            "local",
            json.dumps(item["spec"], allow_nan=False),
            caption=f"Restore revision {self.index + 1:02d} as a new revision",
        )

    def session_bytes(self):
        return conversation.encode(
            self.revisions,
            self.turns,
            self.index + 1,
            list(self.notes.values()),
            pins=[self.reviewer.pins[key] for key in sorted(self.reviewer.pins)],
        )

    def save_session(self):
        if self.index < 0 or self._pending is not None or self.opening or self._closing:
            return
        try:
            data = self.session_bytes()

            def recheck():
                if self._closing or self._pending is not None or self.opening or self.session_bytes() != data:
                    raise ValueError("The conversation changed. Save it again.")
                for item in self.revisions:
                    documents.checked_set(self.output, item)

            if documents.new_document(
                self,
                "Save conversation · Includes messages and local references",
                f"create-r{self.index + 1:02d}.qcamchat",
                data,
                before_write=recheck,
            ):
                self.unsaved_note = False
                self.notify_status("Saved the conversation, review details and local model references.")
        except ValueError as exc:
            self.warn(str(exc))
        except (OSError, transport.Unavailable):
            self.warn("Couldn’t check the model files or write the conversation.")

    def open_session(self):
        if self.opening or self._pending is not None:
            return
        try:
            data = documents.pick_document(self, "Open conversation", ".qcamchat", conversation.LIMIT)
            if data and self.safe_to_replace():
                self.load_session(data)
        except (ValueError, OSError):
            self.warn("Couldn’t open that Create conversation.")

    def recorded_session(self):
        if self.opening or self._pending is not None or not self.demo:
            return
        try:
            raw = documents.read_document(self.example, conversation.LIMIT)
            if self.safe_to_replace():
                self.load_session(raw)
        except (ValueError, OSError):
            self.warn("The original recording file is unavailable.")

    def load_session(self, raw, *, project_file=False):
        if self._pending is not None or self.opening:
            return
        try:
            request = conversation.parse_project(raw) if project_file else conversation.parse(raw)
        except ValueError:
            self.warn("Couldn’t verify this Create project." if project_file else conversation.INVALID)
            return
        proc = C.QProcess(self)
        self.opening = proc
        self.stop_opening = False
        count = len(request["models"])
        self.chat.waiting(True, notice=f"Rechecking {count} saved model{'s' if count != 1 else ''} locally…")
        self.controls()
        proc.setProcessEnvironment(self.private_environment())
        proc.setWorkingDirectory(str(self.root))
        proc.finished.connect(
            lambda code, status: self.reopened(proc, code == 0 and status == C.QProcess.NormalExit)
        )
        proc.errorOccurred.connect(
            lambda e: self.reopened(proc, False) if e == C.QProcess.FailedToStart else None
        )
        proc.setProperty("projectFile", project_file)
        args = ["-IB", str(self.root / "studio/conversation.py")]
        proc.start(str(self.worker_python), args + ["--project"] if project_file else args)
        proc.write(raw)
        proc.closeWriteChannel()

    def cancel_open(self):
        if self.opening and not self.stop_opening:
            self.stop_opening = True
            proc = self.opening
            proc.terminate()
            C.QTimer.singleShot(2300, lambda: proc.kill() if self.opening is proc else None)

    def reopened(self, proc, ok):
        if self.opening is not proc:
            return
        proc.deleteLater()
        self.opening = None
        if self._closing:
            return
        self.chat.waiting(False)
        project_file = proc.property("projectFile")
        try:
            if self.stop_opening:
                self.warn("Reopen cancelled. The current conversation is unchanged.")
                return
            if not ok:
                raise ValueError()
            data = json.loads(bytes(proc.readAllStandardOutput()))
            if "error" in data:
                raise ValueError()
            for item in data["revisions"]:
                self.check_revision(item)
            # Swap only after every model is present and verified. Display saved
            # text as history, never as instructions for this session.
            self.reset_workspace()
            self.turns = data["turns"]
            self.notes = {note["revision"]: note for note in data.get("notes", [])}
            self.reviewer.pins = {(p["base"], p["revision"]): p for p in data.get("pins", [])}
            self.revisions = data["revisions"]
            self.show_revision(data["active"])
            if project_file:
                self.chat.choose("local")
            self.chat.append(
                "Create",
                ("Project reopened" if project_file else "Saved conversation")
                + " · Models checked locally. No requests sent.",
                status=True,
            )
            for turn in self.turns:
                self.chat.append("You", turn["request"])
                self.present_turn(turn, saved=True)
            self.focus_prompt()
        except (ValueError, KeyError, AttributeError, OSError, TypeError, transport.Unavailable):
            self.warn(
                "Couldn’t rebuild the saved project exactly. Check your Create version and STEP support."
                if project_file
                else "Couldn’t reopen this conversation. Check that the matching files are still in QCAM Models."
            )
        finally:
            self.controls()
            self.settled.emit()

    def present_turn(self, turn, saved=False):
        ident = turn["revision"]
        base = turn["base"]
        revision = distance = None
        if ident:
            revision = (ident, self.revision_label(ident))
        measured = ident or base
        if measured and turn["provider"] == "local":
            part = self.revisions[measured - 1]["spec"]
            question = measure.drawable_question(
                turn["request"], part, combined_reply=turn["reply"] if ident else None
            )
            if question:
                distance = (measured, question)
        who = speaker(turn["provider"], turn["style"])
        self.chat.append(who, turn["reply"], revision=revision, distance=distance, saved=saved)

    def parent_number(self, n):
        for item in self.turns:
            if item["revision"] == n:
                return item["base"]
        return 0

    def edit_note(self):
        if self._pending or self.opening or self.index < 0:
            return
        n = self.index + 1
        revision = self.revisions[self.index]
        previous = self.notes.get(n)
        dialog = W.QDialog(self)
        dialog.setWindowTitle(f"Review note · Revision {n:02d}")
        dialog.setMinimumWidth(435)
        col = row(dialog, (19, 17, 19, 16), 9, True)
        col.addWidget(label(self.revision_label(n) + f"   ·   Rev {n:02d}", "lead"))
        kind = Selector()
        kind.setAccessibleName("Review note type")
        kind.addItems(conversation.NOTE_KINDS)
        col.addWidget(kind)
        entry = W.QLineEdit()
        entry.setMaxLength(180)
        entry.setAccessibleName("Review summary")
        entry.setPlaceholderText("Summarize the change or question")
        entry.setMinimumHeight(36)
        col.addWidget(entry)
        col.addWidget(label("Reason or next check", "muted"))
        why = W.QPlainTextEdit()
        why.setAccessibleName("Reason or next check")
        why.setPlaceholderText("What should the next reviewer know?")
        why.setFixedHeight(110)
        why.setTabChangesFocus(True)
        col.addWidget(why)
        hint = label(
            "Saved with the conversation only. Excluded from chat requests and supplier packages.",
            "muted",
            True,
        )
        col.addWidget(hint)
        if previous:
            kind.setCurrentText(previous["type"])
            entry.setText(previous["text"])
            why.setPlainText(previous["reason"])
        buttons = W.QDialogButtonBox(W.QDialogButtonBox.Save | W.QDialogButtonBox.Cancel)
        clear = buttons.addButton("Remove note", W.QDialogButtonBox.DestructiveRole)
        clear.setVisible(bool(previous))
        clear.clicked.connect(lambda: dialog.done(8))
        confirm = buttons.button(W.QDialogButtonBox.Save)
        confirm.setText("Keep note")
        confirm.setProperty("role", "primary")

        def validate():
            short = entry.text().strip()
            long = why.toPlainText().strip()
            valid = conversation.plain(short, 180) and (not long or conversation.plain(long, 1000))
            confirm.setEnabled(bool(valid))
            hint.setText(
                "Use plain text and a reason up to 1,000 characters."
                if short and not valid
                else "Saved with the conversation only. Excluded from chat requests and supplier packages."
            )

        entry.textChanged.connect(validate)
        why.textChanged.connect(validate)
        validate()
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        col.addWidget(buttons)
        entry.setFocus()
        result = dialog.exec()
        dialog.deleteLater()
        if (
            result not in (8, W.QDialog.Accepted)
            or self.index + 1 != n
            or self.revisions[self.index] is not revision
        ):
            return
        if result == 8:
            self.notes.pop(n, None)
        else:
            self.notes[n] = dict(
                type=kind.currentText(),
                text=entry.text().strip(),
                reason=why.toPlainText().strip(),
                revision=n,
                bundle=revision["sha256"]["part.zip"],
            )
        if previous == self.notes.get(n):
            return
        self.unsaved_note = True
        self.panel.setChecked(True)
        self.toggle_panel()
        self.tab(2)
        self.reviewer.display(n, self.reviewer.base)
        self.reviewer.ensureWidgetVisible(self.reviewer.edit_note, 10, 20)
        self.notify_status("Review note changed. Save the conversation to keep it.")

    def confirm_note_exit(self):
        if not self.unsaved_note:
            return True
        answer = W.QMessageBox.question(
            self,
            "Unsaved review details",
            "Save the conversation to keep your review notes and attached pin checks?",
            W.QMessageBox.Save | W.QMessageBox.Discard | W.QMessageBox.Cancel,
            W.QMessageBox.Save,
        )
        if answer == W.QMessageBox.Save:
            self.save_session()
            return not self.unsaved_note
        return answer == W.QMessageBox.Discard

"""Qt views for the local Virtual Mill program document."""

from bisect import bisect_left, bisect_right
import os
from pathlib import Path

from qcam_core.mill_source import Session, Refused, MAX_BYTES, MAX_LINES

from .program_diff import changes
from .studio import decorate
from .program_search import DISPLAY_ESCAPES, PREVIEW_BYTES, NumberedPreview, find_match
from .mill_syntax import Preview, counts
from .qt_compat import Qt, QtCore as C, QtGui as G, QtWidgets as W


_MAX_ALL_MARKS = 256


class ProgramPanel(W.QWidget):
    content_changed = C.Signal()
    line_shown = C.Signal(int)
    loaded = C.Signal()
    open_review = C.Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.session = Session()
        self.saved_digest = None
        self.source_path = None
        self.declaration = None
        self.declaration_saved = False
        self._line_text = ""
        self._editable_line = False

        title = W.QLabel("Program document")
        title.setObjectName("big")
        self.filename = W.QLabel("No file open")
        self.filename.setTextFormat(Qt.TextFormat.PlainText)
        self.filename.setSizePolicy(W.QSizePolicy.Policy.Ignored, W.QSizePolicy.Policy.Preferred)
        self.filename.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.open_button = self._button("Open program…", self._pick_file)
        self.find_button = self._button("Find…", self._open_search)
        self.producer_button = self._button("Producer…", self._open_producer)
        self.producer_button.setAccessibleName("Inspect producer record for original document")

        self.open_button.setObjectName("main")
        decorate(self.open_button, "open", "#ffffff")
        decorate(self.find_button, "search")
        decorate(self.producer_button, "review")
        file_row = W.QHBoxLayout()
        file_row.addWidget(title)
        file_row.addSpacing(6)
        file_row.addWidget(self.filename, 1)
        file_row.addWidget(self.producer_button)
        file_row.addWidget(self.find_button)
        file_row.addWidget(self.open_button)

        self.limits = W.QLabel()
        self.limits.setWordWrap(True)
        self.limits.setObjectName("muted")
        self.producer_scope = W.QLabel()
        self.producer_scope.setObjectName("muted")
        self.simulation = W.QLabel("Simulation unassessed")
        self.simulation.setObjectName("message")
        intake_row = W.QHBoxLayout()
        intake_row.addWidget(self.limits, 1)
        intake_row.addWidget(self.producer_scope)
        intake_row.addSpacing(6)
        intake_row.addWidget(self.simulation)

        self.original = self._preview("Original")
        self.working = self._preview("Working copy")
        self._build_revision()
        self._build_search()
        previews = W.QHBoxLayout()
        previews.setSpacing(12)
        for name, view in (("Original", self.original), ("Working copy", self.working)):
            column = W.QVBoxLayout()
            caption = W.QLabel(name)
            caption.setObjectName("heading")
            if view is self.working:
                self.working_caption = caption
            column.setSpacing(5)
            row = W.QHBoxLayout()
            row.addWidget(caption)
            view.cues = W.QLabel()
            view.cues.setObjectName("muted")
            view.cues.setAlignment(Qt.AlignVCenter | Qt.AlignRight)
            view.cues.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Preferred)
            row.addWidget(view.cues,1)
            column.addLayout(row)
            column.addWidget(view, 1)
            previews.addLayout(column, 1)
            view.cursorPositionChanged.connect(lambda view=view: self._preview_line(view))

        line_label = W.QLabel("&Line")
        self.line = W.QSpinBox()
        self.line.setAccessibleName("Physical line")
        self.line.setRange(1, 1)
        self.line.setKeyboardTracking(False)
        line_label.setBuddy(self.line)
        self.line.valueChanged.connect(self._choose_line)

        self.editor = W.QLineEdit()
        self.editor.setAccessibleName("Selected line text")
        self.editor.setPlaceholderText("Select a line to edit")
        self.editor.setFont(G.QFontDatabase.systemFont(G.QFontDatabase.SystemFont.FixedFont))
        self.editor.setMaxLength(MAX_BYTES + 2)
        self.editor.textChanged.connect(self._update_controls)
        self.editor.returnPressed.connect(self._apply)

        self.apply_button = self._button("Apply line", self._apply)
        self.apply_button.setObjectName("main")
        self.revert_button = self._button("Revert typing", self._revert)
        self.undo_button = self._button("Undo edit", self._undo)
        self.redo_button = self._button("Redo edit", self._redo)
        decorate(self.undo_button, "undo")
        decorate(self.redo_button, "redo")
        controls = W.QHBoxLayout()
        for widget in (line_label, self.line, self.editor, self.apply_button,
                       self.revert_button, self.undo_button, self.redo_button):
            controls.addWidget(widget, int(widget is self.editor))

        self.detail = W.QLabel("Select a line to edit. Changes last until you close this review.")
        self.detail.setObjectName("muted")
        self.detail.setWordWrap(True)
        self.detail.setTextFormat(Qt.TextFormat.PlainText)
        self.status = W.QLabel()
        self.status.setObjectName("warning")
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        self.status.setMinimumHeight(self.status.fontMetrics().height())

        layout = W.QVBoxLayout(self)
        layout.setSpacing(8)
        layout.addLayout(file_row)
        layout.addLayout(intake_row)
        layout.addWidget(self.revision_bar)
        layout.addWidget(self.digest_details)
        layout.addWidget(self.search_bar)
        layout.addLayout(previews, 1)
        layout.addLayout(controls)
        layout.addWidget(self.detail)
        layout.addWidget(self.status)
        self._update_controls()
        self._update_intake()

    def _button(self, label, action):
        button = W.QPushButton(label)
        button.setObjectName("line")
        button.setAutoDefault(False)
        button.setDefault(False)
        button.clicked.connect(action)
        return button

    def _preview(self, name):
        view = NumberedPreview()
        view.setAccessibleName(name)
        view.setPlaceholderText("Open a UTF-8 text file to compare its original and working copies.")
        palette = view.palette()
        for role, color in (
            (G.QPalette.ColorRole.Text, "#18273D"), (G.QPalette.ColorRole.Base, "#FFFFFF"),
            (G.QPalette.ColorRole.AlternateBase, "#EDF2F8"), (G.QPalette.ColorRole.Mid, "#D1DBE8"),
            (G.QPalette.ColorRole.Highlight, "#215CD6"), (G.QPalette.ColorRole.HighlightedText, "#FFFFFF"),
        ):
            palette.setColor(role, G.QColor(color))
        view.setPalette(palette)
        view.setReadOnly(True)
        view.setUndoRedoEnabled(False)
        view.setLineWrapMode(W.QPlainTextEdit.LineWrapMode.NoWrap)
        view.setFont(G.QFontDatabase.systemFont(G.QFontDatabase.SystemFont.FixedFont))
        return view

    def _render(self, view, snapshot):
        limit = PREVIEW_BYTES
        rows = []
        for span in snapshot.lines:
            end = min(span.end, span.start + limit)
            text = snapshot.data[span.start:end].decode("utf-8", errors="ignore")
            suffix = " …" if end < span.end else ""
            rows.append(text.translate(DISPLAY_ESCAPES) + suffix)
        with C.QSignalBlocker(view):
            view.syntax = None
            view.setPlainText("\n".join(rows))
            view.syntax = Preview(snapshot, self.session.revision, limit)
        view.update_gutter()

    def _build_revision(self):
        self.changes = ()
        self._changed_lines = []
        self.revision_bar = W.QWidget()
        row = W.QHBoxLayout(self.revision_bar)
        row.setContentsMargins(0, 0, 0, 0)
        self.revision_label = W.QLabel()
        self.revision_label.setWordWrap(True)
        self.revision_label.setObjectName("muted")
        self.digest_details = W.QLabel()
        self.digest_details.setTextFormat(Qt.PlainText)
        self.digest_details.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        self.digest_details.setFont(G.QFontDatabase.systemFont(G.QFontDatabase.SystemFont.FixedFont))
        self.digest_details.setObjectName("muted")
        self.digest_details.hide()
        self.digest_button = self._button("SHA-256",
                                          lambda: self.digest_details.setVisible(self.digest_button.isChecked()))
        self.digest_button.setCheckable(True)
        self.previous_change = self._button("Previous change", lambda: self._jump_change(True))
        self.next_change = self._button("Next change", lambda: self._jump_change(False))
        row.addWidget(self.revision_label, 1)
        for button in (self.digest_button, self.previous_change, self.next_change):
            row.addWidget(button)
        self.revision_bar.hide()

    def _compare(self):
        original, working = self.session.original, self.session.working
        self.changes = changes(original, working)
        self._by_line = {}
        for change in self.changes:
            self._by_line.setdefault(change.line, []).append(change)
        self._changed_lines = list(self._by_line)
        count = len(self._changed_lines)
        summary = f"{count} changed line" + ("" if count == 1 else "s")
        if any(change.grouped for change in self.changes):
            summary += " (includes grouped ranges)"
        if len(self.changes) > _MAX_ALL_MARKS:
            summary += " · Only the selected line is marked"
        self.revision_label.setText(
            f"Revision {self.session.revision}  ·  {summary}  ·  "
            f"Original {original.digest[:10]}  ·  Working {working.digest[:10]}"
        )
        self.digest_details.setText(f"Original  {original.digest}\nWorking   {working.digest}")
        self.revision_bar.show()

    def _jump_change(self, backwards):
        lines = self._changed_lines
        if not lines or self._pending():
            return
        number = self.session.selection
        index = bisect_left(lines, number) - 1 if backwards else bisect_right(lines, number)
        target = lines[index % len(lines)]
        self._show_line(target)
        change = self._by_line[target][0]
        for view, span in ((self.original, change.original), (self.working, change.working)):
            cursor = view.textCursor()
            column = span.columns[0] if span.columns is not None else 0
            cursor.setPosition(cursor.block().position() + column)
            with C.QSignalBlocker(view):
                view.setTextCursor(cursor)
                view.ensureCursorVisible()
            view.gutter.update()
        self._reset_find()

    def _change_marks(self, view, number):
        original = view is self.original
        entries = self.changes
        if len(entries) > _MAX_ALL_MARKS:
            entries = self._by_line.get(number, ())
        for change in entries:
            span = change.original if original else change.working
            # A zero-length anchor or hidden range has no corresponding glyph to paint.
            if span.columns is None or span.start == span.end:
                continue
            start, end = span.columns
            block = view.document().findBlockByNumber(change.line - 1)
            cursor = G.QTextCursor(block)
            cursor.setPosition(block.position() + start)
            cursor.setPosition(block.position() + end, G.QTextCursor.KeepAnchor)
            mark = W.QTextEdit.ExtraSelection()
            mark.cursor = cursor
            mark.format.setBackground(G.QColor("#FFDFBE" if original else "#BDECE2"))
            mark.format.setFontUnderline(True)
            yield mark

    def _build_search(self):
        self._last_pane = self.working
        self._return_focus = self.working
        self._match_start = None
        self.search_bar = W.QWidget()
        row = W.QHBoxLayout(self.search_bar)
        row.setContentsMargins(0, 0, 0, 0)
        self.scope = W.QComboBox()
        self.scope.setAccessibleName("Search in")
        self.scope.addItems(["Original", "Working copy"])
        self.query = W.QLineEdit()
        self.query.setAccessibleName("Find literal text")
        self.query.setPlaceholderText("Find exact text · case sensitive")
        # Keep an over-limit sentinel, so a long paste never searches a truncated query.
        self.query.setMaxLength(514)
        self.query.setClearButtonEnabled(True)
        self.query.textChanged.connect(self._reset_find)
        self.scope.currentIndexChanged.connect(self._reset_find)
        self.previous_button = self._button("Previous", lambda: self._find(True))
        self.next_button = self._button("Next", lambda: self._find(False))
        close = self._button("Done", self._close_search)
        for widget in (self.scope, self.query, self.previous_button, self.next_button, close):
            row.addWidget(widget, int(widget is self.query))
            widget.installEventFilter(self)
        for view in (self.original, self.working):
            view.installEventFilter(self)
        self.find_shortcut = G.QShortcut(G.QKeySequence("Ctrl+F"), self)
        self.find_shortcut.setContext(Qt.WidgetWithChildrenShortcut)
        self.find_shortcut.activated.connect(self._open_search)
        self.find_button.setToolTip(self.find_shortcut.key().toString(G.QKeySequence.NativeText))
        self.search_bar.hide()

    def _open_search(self):
        if self.session.working is None:
            return
        focus = W.QApplication.focusWidget()
        if focus is not None and not self.search_bar.isAncestorOf(focus):
            self._return_focus = focus if focus is not self.find_button else self._last_pane
            self.scope.setCurrentIndex(0 if self._last_pane is self.original and focus is not self.editor else 1)
        self.search_bar.show()
        self.query.setFocus()
        self.query.selectAll()

    def _close_search(self):
        self.search_bar.hide()
        self.status.clear()
        self._return_focus.setFocus()

    def eventFilter(self, obj, event):
        if event.type() == C.QEvent.FocusIn and obj in (self.original, self.working):
            self._last_pane = obj
        if event.type() in (C.QEvent.ShortcutOverride, C.QEvent.KeyPress):
            # Keep Find local even when an ancestor or a text control binds the same shortcut.
            if event.key() == Qt.Key_F and event.modifiers() == Qt.ControlModifier:
                event.accept()
                if event.type() == C.QEvent.KeyPress:
                    self._open_search()
                return True
        if event.type() == C.QEvent.KeyPress and self.search_bar.isVisible():
            if event.key() == Qt.Key_Escape:
                self._close_search()
                return True
            if obj is self.query and event.key() in (Qt.Key_Return, Qt.Key_Enter):
                self._find(bool(event.modifiers() & Qt.ShiftModifier))
                return True
        return super().eventFilter(obj, event)

    def _reset_find(self):
        self._match_start = None
        self.status.clear()

    def _find(self, backwards):
        if self._pending():
            self.status.setText("Apply the line or revert your typing before finding text.")
            return
        text = self.query.text()
        if not text or len(text) > 256 or "\r" in text or "\n" in text:
            self.status.setText("Enter 1 to 256 characters on one line.")
            return
        if self.scope.currentIndex() == 0:
            view, snapshot = self.original, self.session.original
        else:
            view, snapshot = self.working, self.session.working
        match = find_match(snapshot, text, self._match_start, backwards)
        if match is None:
            self.status.setText("No match in this copy.")
            return
        self._match_start = match.start
        self._show_line(match.line)
        message = (
            f"{self.scope.currentText()}  ·  Line {match.line:,}  ·  "
            f"Byte offset {match.start}  ·  {match.end - match.start} bytes"
        )
        for pane in (self.original, self.working):
            cursor = pane.textCursor()
            if cursor.hasSelection():
                cursor.clearSelection()
                with C.QSignalBlocker(pane):
                    pane.setTextCursor(cursor)
        if match.columns is None:
            message += "  ·  Match outside the visible text of this clipped line."
        else:
            first, last = match.columns
            cursor = view.textCursor()
            origin = cursor.block().position()
            cursor.setPosition(origin + first)
            cursor.setPosition(origin + last, G.QTextCursor.KeepAnchor)
            with C.QSignalBlocker(view):
                view.setTextCursor(cursor)
                view.ensureCursorVisible()
            view.gutter.update()
        self.status.setText(message)

    def _pending(self):
        return self._editable_line and self.editor.text() != self._line_text

    def in_drafts(self, path):
        owner = self.parentWidget()
        while owner is not None:
            shelf = getattr(owner, "shelf", None)
            if shelf is not None and shelf.contains(path):
                return True
            owner = owner.parentWidget()
        return False

    def _open_producer(self):
        if self.session.original is None:
            return
        from .program_provenance import ProducerDialog
        dialog = ProducerDialog(self)
        dialog.exec()
        dialog.deleteLater()

    def unsaved_declaration(self):
        return self.declaration is not None and not self.declaration_saved

    def refresh_declaration(self):
        self.producer_button.setEnabled(self.session.original is not None)
        if self.declaration is None:
            label = "Producer unknown"
        elif self.text_changed():
            label = "Original only · Unverified"
        else:
            label = "Producer declared · Unverified"
        if self.unsaved_declaration():
            label += " · Unsaved"
        self.producer_scope.setText(label)

    def dirty(self) -> bool:
        return self._pending() or self.unsaved_declaration() or bool(
            self.session.working and self.session.working.digest != self.saved_digest)

    def mark_saved(self):
        self.saved_digest = self.session.working.digest
        self._update_controls()

    def text_changed(self) -> bool:
        return self._pending() or (
            self.session.working is not None
            and self.session.working.data != self.session.original.data
        )

    def _update_controls(self):
        loaded = self.session.working is not None
        self.refresh_declaration()
        self.find_button.setEnabled(loaded)
        self.line.setEnabled(loaded)
        self.editor.setEnabled(self._editable_line)
        pending = self._pending()
        if pending:
            self.working_caption.setText("Working copy   ·   Pending edit")
        elif loaded and self.session.working.digest != self.saved_digest:
            self.working_caption.setText("Working copy   ·   Edited in memory")
        elif self.text_changed():
            self.working_caption.setText("Working copy   ·   Saved review")
        else:
            self.working_caption.setText("Working copy")
        self.apply_button.setEnabled(pending)
        self.revert_button.setEnabled(pending)
        self.previous_change.setEnabled(bool(self._changed_lines) and not pending)
        self.next_change.setEnabled(bool(self._changed_lines) and not pending)
        self.undo_button.setEnabled(loaded)
        self.redo_button.setEnabled(loaded)
        self.content_changed.emit()

    def _update_intake(self):
        original = self.session.original
        working = self.session.working
        limits = f"UTF-8  ·  Limit {MAX_BYTES / (1 << 20):g} MiB / {MAX_LINES:,} lines"
        if original is not None:
            limits = (
                f"{limits}  ·  Original {len(original.data):,} B"
                f"  ·  Working {len(working.data):,} B / {len(working.lines):,} lines"
            )
        self.limits.setText(limits)

    def _refuse_replacement(self):
        if self.unsaved_declaration():
            self.status.setText("Save or detach the session record in Producer before opening another file.")
            return True
        if self.dirty():
            self.status.setText("Revert typing and undo edits first, save a review, or close to discard changes.")
            return True
        return False

    def _pick_file(self):
        self.pick_file(self)

    def pick_file(self, parent):
        """Request replacement without navigating away before the choice is known."""
        if self._refuse_replacement():
            return False
        path, _ = W.QFileDialog.getOpenFileName(parent, "Open program document")
        if not path:
            return None
        if path.endswith((".millreview", ".millproject")):
            self.open_review.emit(path)
            return True
        return self.open_path(path)

    def open_path(self, path) -> bool:
        if self._refuse_replacement():
            return False
        try:
            if self.in_drafts(Path(os.fsdecode(path))):
                raise Refused("Choose a document outside the drafts folder.")
            session = Session()
            session.open(path)
        except Refused as exc:
            self.status.setText(str(exc))
            return False
        except TypeError:
            self.status.setText("Choose a local document.")
            return False
        self.adopt(session, Path(os.fsdecode(path)).absolute())
        return True

    def adopt(self, session, path, *, embedded=False):
        """Install only a complete, validated session with compatible physical lines."""
        self.session = session
        self.saved_digest = session.working.digest
        self.source_path = None if embedded else path
        self.declaration = None
        self.declaration_saved = False
        self.filename.setText(path.name)
        self._reset_find()
        self._render(self.original, self.session.original)
        self._render(self.working, self.session.working)
        self._compare()
        self._show_line(session.selection or 1)
        self._update_intake()
        self.status.clear()
        self.loaded.emit()

    def _mark_line(self, view, number):
        if view.syntax:
            summary = counts(view.syntax.annotation(number))
            view.cues.setText(summary)
            view.cues.setToolTip(summary + ". Syntax only. Dotted underline means unresolved.")
            view.setAccessibleDescription(f"Line {number}. {summary}. Syntax only.")
        block = view.document().findBlockByNumber(number - 1)
        if not block.isValid():
            view.setExtraSelections([])
            return
        with C.QSignalBlocker(view):
            cursor = G.QTextCursor(block)
            if view.textCursor().blockNumber() != block.blockNumber():
                view.setTextCursor(cursor)
            view.ensureCursorVisible()
            selection = W.QTextEdit.ExtraSelection()
            selection.cursor = cursor
            selection.format.setProperty(G.QTextFormat.Property.FullWidthSelection, True)
            selection.format.setBackground(G.QColor("#DFEAFF"))
            view.setExtraSelections([selection, *self._change_marks(view, number)])
        view.gutter.update()

    def _show_line(self, number):
        snapshot = self.session.working
        number = min(number, len(snapshot.lines))
        self.session.select(self.session.revision, number)
        with C.QSignalBlocker(self.line):
            self.line.setRange(1, len(snapshot.lines))
            self.line.setValue(number)
        self._mark_line(self.original, number)
        self._mark_line(self.working, number)

        span = snapshot.lines[number - 1]
        length = span.end - span.start
        self._editable_line = length <= PREVIEW_BYTES
        self._line_text = snapshot.data[span.start:span.end].decode("utf-8") if self._editable_line else ""
        self.editor.setText(self._line_text)
        ending = {b"\n": "LF", b"\r": "CR", b"\r\n": "CRLF", b"": "no line ending"}[span.ending]
        detail = f"Line {number:,}  ·  Offset {span.start:,}  ·  {length:,} bytes  ·  {ending}"
        line_changes = self._by_line.get(number, ())
        if line_changes:
            change = line_changes[0]
            before, after = change.original, change.working
            detail += (
                f"  ·  Original bytes [{before.start}, {before.end})"
                f" → Working [{after.start}, {after.end})"
            )
            if len(line_changes) > 1:
                detail += f"  ·  {len(line_changes) - 1} more"
            if change.grouped:
                detail += "  ·  Grouped range"
        original_span = self.session.original.lines[number - 1]
        if not self._editable_line:
            detail += f"  ·  Preview clipped at {PREVIEW_BYTES:,} bytes. Editing unavailable for this line."
        elif original_span.end - original_span.start > PREVIEW_BYTES:
            detail += f"  ·  Original preview clipped at {PREVIEW_BYTES:,} bytes."
        self.detail.setText(detail)
        self._update_controls()
        self.line_shown.emit(number)

    def _preview_line(self, view):
        if self.session.working is not None:
            self._choose_line(view.textCursor().blockNumber() + 1)

    def _choose_line(self, number):
        previous = self.session.selection
        if previous is None or number == previous:
            return
        if self._pending():
            self.status.setText("Apply the line or revert your typing before selecting another line.")
            with C.QSignalBlocker(self.line):
                self.line.setValue(previous)
            self._mark_line(self.original, previous)
            self._mark_line(self.working, previous)
            return
        self._show_line(number)
        self._reset_find()

    def _apply(self):
        if not self._pending():
            return
        number = self.session.selection
        span = self.session.working.lines[number - 1]
        text = self.editor.text()
        if "\r" in text or "\n" in text:
            self.status.setText("Replacement must stay on one line.")
            return
        if not text and (
            not span.ending
            or (span.ending == b"\n" and number > 1
                and self.session.working.lines[number - 2].ending == b"\r")
        ):
            self.status.setText("An empty replacement would remove a physical line.")
            return
        try:
            self.session.replace(self.session.revision, span.start, span.end, text)
        except Refused as exc:
            self.status.setText(str(exc))
            return
        self._refresh_working(number)

    def _revert(self):
        self.editor.setText(self._line_text)
        self.status.clear()

    def _undo(self):
        self._history(self.session.undo)

    def _redo(self):
        self._history(self.session.redo)

    def _history(self, action):
        if self._pending():
            self.status.setText("Apply the line or revert your typing before using edit history.")
            return
        number = self.session.selection
        try:
            action(self.session.revision)
        except Refused as exc:
            self.status.setText(str(exc))
            return
        self._refresh_working(number)

    def _refresh_working(self, number):
        self._reset_find()
        self.original.syntax = Preview(self.session.original, self.session.revision, PREVIEW_BYTES)
        self._render(self.working, self.session.working)
        self._compare()
        self._show_line(number)
        self._update_intake()
        self.status.clear()

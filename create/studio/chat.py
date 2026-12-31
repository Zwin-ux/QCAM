"""The Create inspector. The prompt, provider and active revision are explicit."""

import math

from PySide6 import QtCore as C, QtGui as G, QtWidgets as W
from PySide6.QtCore import Qt

from studio.controls import BLUE, icon, label, row, button
from studio.transport import NAMES
from studio.picker import ProviderPicker


class Prompt(W.QPlainTextEdit):
    submit = C.Signal()
    stop = C.Signal()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter) and not (event.modifiers() & Qt.ShiftModifier):
            if not event.isAutoRepeat():
                self.submit.emit()
            return
        if event.key() == Qt.Key_Escape:
            self.stop.emit()
            return
        super().keyPressEvent(event)

    def style_focus(self, active):
        frame = self.parentWidget()
        frame.setProperty("active", active)
        frame.style().unpolish(frame)
        frame.style().polish(frame)
        frame.update()

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.style_focus(True)

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.style_focus(False)


class LongText(W.QTextEdit):
    """Wrap even an unbroken parameter value without changing copied text."""

    def __init__(self, text, role):
        super().__init__()
        self.setReadOnly(True)
        self.setAcceptRichText(False)
        self.setTabChangesFocus(True)
        self.setWindowFlags(Qt.Widget)
        self.document().setDocumentMargin(0)
        self.setProperty("role", role)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setWordWrapMode(G.QTextOption.WrapAtWordBoundaryOrAnywhere)
        self.setPlainText(text)
        self.setMinimumWidth(1)
        self.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Fixed)
        self.document().documentLayout().documentSizeChanged.connect(self.fit)

    def fit(self, *_):
        extra = self.height() - self.viewport().height()
        height = math.ceil(self.document().size().height()) + max(0, extra)
        if height > 0 and self.height() != height:
            self.setFixedHeight(height)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit()

    def wheelEvent(self, event):
        event.ignore()


class Chat(W.QWidget):
    send = C.Signal(str, str)
    cancel = C.Signal()
    restore = C.Signal(int)
    measure = C.Signal(int, str)
    switch = C.Signal(str)
    EXAMPLES = [
        ("Mounting plate", "Make a 120 × 72 × 8 mm plate with R6 corners and a 52 × 14 mm slot."),
        (
            "Circular flange",
            "Make a flange Ø120 mm, 8 mm thick, with a Ø48 mm bore and 8 holes Ø6 mm on a Ø94 mm bolt circle.",
        ),
        ("Angle bracket", "Make an 80 × 40 × 50 mm L-bracket, 6 mm thick."),
    ]

    def __init__(self):
        super().__init__()
        self.setObjectName("paper")
        self.busy = False
        self.locked = False
        self.font_step = 0
        self.messages = []
        self.provider = "local"
        self.clarification = None
        self.clarification_options = []
        self.clarification_preview = None
        self.clarification_command = None
        self._clarification_context = None
        self.tips = []
        self.setMinimumWidth(305)
        self.column = col = row(self, gap=0, vertical=True)
        self.scroll = W.QScrollArea()
        self.scroll.setAccessibleName("Design conversation")
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.sheet = W.QWidget()
        self.sheet.setObjectName("sheet")
        self.flow = row(self.sheet, (17, 20, 17, 16), 16, True)
        self.scroll.setWidget(self.sheet)
        col.addWidget(self.scroll, 1)
        self.start = W.QWidget()
        empty = row(self.start, gap=9, vertical=True)
        empty.addWidget(label("What are you making?", "lead", True))
        empty.addWidget(
            label("Describe a plate, flange or bracket. Include dimensions and units.", "reply", True)
        )
        empty.addSpacing(10)
        for name, request in self.EXAMPLES:
            w = button(
                name,
                lambda checked=False, s=request: self.prefill(s),
                role="choice",
                symbol="cube",
                tip="Use " + name.lower() + " dimensions",
            )
            self.tips.append(w)
            empty.addWidget(w)
        self.flow.addWidget(self.start)
        self.flow.addStretch()
        self.bottom = W.QWidget()
        compose = row(self.bottom, (14, 8, 14, 13), 9, True)
        self.impact = W.QFrame()
        self.impact.setObjectName("changeAlert")
        impact_row = row(self.impact, (12, 5, 5, 5), 5)
        self.overlap = label("", "old", True)
        self.overlap.setMinimumWidth(1)
        self.inspect = button("Inspect", None, role="link", tip="Inspect mounting changes")
        impact_row.addWidget(self.overlap, 1)
        impact_row.addWidget(self.inspect)
        self.impact.hide()
        compose.addWidget(self.impact)
        self.picker = ProviderPicker(self)
        self.picker.selected.connect(self.choose)
        self.providers = self.picker.options
        self.composer = W.QFrame()
        self.composer.setObjectName("composer")
        edit = row(self.composer, (12, 8, 9, 9), 4, True)
        self.prompt = Prompt()
        self.prompt.setObjectName("prompt")
        self.prompt.setFixedHeight(71)
        self.prompt.setPlaceholderText("Describe a part or a change…")
        self.prompt.setAccessibleName("Part request")
        self.prompt.setTabChangesFocus(True)
        self.prompt.setToolTip("Return sends. Shift+Return adds a line.")
        self.prompt.submit.connect(self.submit)
        self.prompt.stop.connect(self.cancel.emit)
        self.prompt.textChanged.connect(self.prompt_changed)
        edit.addWidget(self.prompt)
        sendrow = row(gap=7)
        sendrow.addWidget(self.picker.trigger)
        self.scope = label("", "small", True)
        sendrow.addWidget(self.scope, 1)
        self.scope.setMinimumHeight(32)
        self.submit_button = button(
            "Send", self.submit, role="primary", symbol="send", tip="Send request", only=True
        )
        self.submit_button.setFixedHeight(35)
        sendrow.addWidget(self.submit_button)
        edit.addLayout(sendrow)
        compose.addWidget(self.composer)
        col.addWidget(self.bottom)
        self._waiting = None
        self.choose("local")
        self.refresh()

    def prefill(self, text):
        if self.busy:
            return
        self.prompt.setPlainText(text)
        self.prompt.setFocus()
        self.prompt.moveCursor(G.QTextCursor.End)
        self.prompt.ensureCursorVisible()

    def local_only(self, locked):
        if self.busy:
            return
        self.locked = locked
        for key, control in self.providers.items():
            control.setEnabled(not locked or key == "local")
        self.picker.trigger.setEnabled(not locked)
        self.choose("local")

    def zoom_text(self, steps):
        self.font_step = max(0, min(3, steps))
        pt = 15 + 2 * self.font_step
        rules = (
            'QLabel[role="you"],QLabel[role="reply"],QLabel[role="warning"],QTextEdit,QPlainTextEdit#prompt'
        )
        header = 'QLabel[role="speaker"]'
        self.setStyleSheet(rules + "{font-size:%dpx;}" % pt + header + "{font-size:%dpx;}" % (pt - 1))
        self.follow()
        self.prompt.ensureCursorVisible()

    def choose(self, key):
        if key not in self.providers or self.busy or (self.locked and key != "local"):
            return
        if key != self.provider:
            self.clear_clarification()
        self.picker.set_key(key)
        self.provider = key
        self.scope.setText(
            "External off" if self.locked else "" if key == "local" else "Sends prompt + dimensions"
        )
        self.switch.emit(key)
        self.prompt.setFocus(Qt.OtherFocusReason)

    def show_clarification(self, request, revision, report):
        self.clear_clarification()
        self._clarification_context = (request, revision, dict(revision["spec"]))
        card = self.clarification = W.QFrame()
        card.setObjectName("clarification")
        card.setAccessibleName("Clarify your change")
        card.setStyleSheet(
            "QFrame#clarification {background:#f6f8ff;border:1px solid #d1dcf4;border-radius:10px}"
        )
        layout = row(card, (12, 10, 12, 10), 6, True)
        message = label(report["message"], "body", True)
        message.setMinimumWidth(1)
        layout.addWidget(message)
        for index, option in enumerate(report["options"]):
            title = option["title"]
            text = {
                "Apply the supplied dimensions and keep omitted features": "Keep omitted features",
                "Replace the design and remove omitted features": "Replace and remove omitted features",
            }.get(title, title)
            if len(text) > 34:
                text = text.replace(" to ", "\nto ", 1)
            choose = button(
                text,
                lambda _checked=False, i=index, item=option: self.select_clarification(card, i, item),
                role="choice",
                tip=title,
            )
            choose.setObjectName("clarificationOption")
            choose.setCheckable(True)
            choose.setMinimumWidth(1)
            choose.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Preferred)
            choose.installEventFilter(self)
            self.clarification_options.append(choose)
            layout.addWidget(choose)
        self.clarification_preview = LongText("", "accent")
        self.clarification_preview.setAccessibleName("Command to send")
        self.clarification_preview.hide()
        layout.addWidget(self.clarification_preview)
        self.clarification_hint = label("Review the command, then use Send to apply it.", "small", True)
        self.clarification_hint.setMinimumWidth(1)
        self.clarification_hint.hide()
        layout.addWidget(self.clarification_hint)
        actions = row()
        cancel = button("Cancel change", self.dismiss_clarification, role="link")
        cancel.setObjectName("cancelClarification")
        cancel.installEventFilter(self)
        actions.addWidget(cancel)
        actions.addStretch()
        layout.addLayout(actions)
        self.flow.insertWidget(self.flow.count() - 1, card)
        self.refresh()
        (self.clarification_options[0] if self.clarification_options else cancel).setFocus()
        self.follow()

    def clarification_matches(self, request, revision):
        if self._clarification_context is None:
            return False
        text, active, spec = self._clarification_context
        return request == text and revision is active and revision["spec"] == spec

    def select_clarification(self, card, selected, option):
        if self.clarification is not card:
            return
        self.clarification_command = option["command"]
        for index, choice in enumerate(self.clarification_options):
            choice.setChecked(index == selected)
        self.clarification_preview.setPlainText(self.clarification_command)
        self.clarification_preview.show()
        self.clarification_preview.fit()
        self.clarification_hint.show()
        self.submit_button.setAccessibleName("Send selected change")
        self.submit_button.setToolTip("Send selected change")
        self.refresh()
        self.prompt.setFocus()
        self.follow()

    def clear_clarification(self):
        if self.clarification is None:
            return
        card = self.clarification
        self.clarification = self.clarification_preview = self.clarification_command = None
        self.clarification_options = []
        self._clarification_context = None
        self.submit_button.setAccessibleName("Send request")
        self.submit_button.setToolTip("Send request")
        self.flow.removeWidget(card)
        card.hide()
        card.deleteLater()
        self.refresh()

    def dismiss_clarification(self):
        if self.clarification is None:
            return False
        self.clear_clarification()
        self.prompt.setFocus()
        return True

    def eventFilter(self, target, event):
        if event.type() == C.QEvent.KeyPress:
            if event.key() == Qt.Key_Escape:
                return self.dismiss_clarification()
            if event.key() in (Qt.Key_Return, Qt.Key_Enter):
                if not event.isAutoRepeat():
                    target.click()
                return True
        return super().eventFilter(target, event)

    def prompt_changed(self):
        self.clear_clarification()
        self.refresh()

    def refresh(self):
        ready = self.clarification is None or self.clarification_command is not None
        self.submit_button.setEnabled(self.busy or (ready and bool(self.prompt.toPlainText().strip())))

    def submit(self):
        if self.busy:
            self.cancel.emit()
            return
        if self.clarification is not None and self.clarification_command is None:
            return
        text = self.prompt.toPlainText().strip()
        if text:
            self.send.emit(self.provider, text)

    def scroll_end(self):
        scrollbar = self.scroll.verticalScrollBar()
        # A queued follow can fire after a reset, once the greeting is visible again.
        scrollbar.setValue(scrollbar.maximum() if self.messages else scrollbar.minimum())

    def follow(self):
        # Let Qt recompute wrapped message heights before scrolling.
        C.QTimer.singleShot(0, self.scroll_end)
        C.QTimer.singleShot(60, self.scroll_end)

    def waiting(self, active, notice=None):
        self.busy = active
        if active:
            self.clear_clarification()
        self.picker.dismiss()
        self.picker.trigger.setEnabled(not active and not self.locked)
        self.prompt.setReadOnly(active)
        self.inspect.setEnabled(not active)
        self.submit_button.setIcon(icon("stop" if active else "send", "#ffffff"))
        title = "Cancel this request" if active else "Send request"
        self.submit_button.setAccessibleName(title)
        self.submit_button.setToolTip(title)
        for kind, control in self.providers.items():
            control.setEnabled(not active and (not self.locked or kind == "local"))
        for control in self.tips:
            control.setEnabled(not active)
        for control in self.sheet.findChildren(W.QPushButton, "revision"):
            control.setEnabled(not active)
        if active:
            state = notice or (
                "Checking dimensions…"
                if self.provider == "local"
                else "Waiting for " + NAMES[self.provider] + "…"
            )
            self._waiting = self.append("Create" if notice else NAMES[self.provider], state, status=True)
            self.submit_button.setFocus()
        else:
            if self._waiting is not None:
                self.remove(self._waiting)
                self._waiting = None
            self.prompt.setFocus()
        self.refresh()

    def remove(self, w):
        self.flow.removeWidget(w)
        self.messages.remove(w)
        w.hide()
        w.deleteLater()

    def clear(self):
        self.clear_clarification()
        for block in list(self.messages):
            self.remove(block)
        self.start.show()
        self.scroll.verticalScrollBar().setValue(self.scroll.verticalScrollBar().minimum())
        self.impact.hide()
        self.prompt.clear()
        self.choose("local")

    def append(self, who, text, *, error=False, revision=None, status=False, distance=None, saved=False):
        self.start.hide()
        wrap = W.QWidget()
        wrap.setSizePolicy(W.QSizePolicy.Expanding, W.QSizePolicy.Preferred)
        block = row(wrap, gap=6, vertical=True)
        mine = who == "You"
        if mine:
            block.setContentsMargins(26, 0, 0, 0)
        else:
            header = row(gap=7)
            pic = label()
            pic.setPixmap(
                icon("cube" if who.startswith(("Create", "QCAM", "LOCAL")) else "chat", BLUE).pixmap(18, 18)
            )
            header.addWidget(pic)
            header.addWidget(label(who, "speaker"))
            header.addStretch()
            if saved:
                header.addWidget(label("Saved", "small"))
            block.addLayout(header)
        text_role = "you" if mine else "warning" if error else "muted" if status else "reply"
        if any(len(token) > 15 for token in text.split()):
            words = LongText(text, text_role)
        else:
            words = label(text, text_role, True)
            words.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
            words.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Preferred)
            words.setWordWrap(True)
        words.setAccessibleName(who + " · " + text)
        block.addWidget(words)
        if revision is not None or distance is not None:
            actions = row(gap=7)
            if revision:
                n, identity = revision
                recall = button(
                    f"Revision {n:02d}",
                    lambda checked=False, i=n: self.restore.emit(i),
                    role="link",
                    symbol="history",
                    tip=f"Show revision {n} · {identity}",
                )
                recall.setObjectName("revision")
                actions.addWidget(recall)
            if distance:
                n, question = distance
                show = button(
                    "Show on model",
                    lambda checked=False, i=n, q=question: self.measure.emit(i, q),
                    role="link",
                    symbol="ruler",
                    tip=f"Show measurement on revision {n}",
                )
                show.setObjectName("revision")
                actions.addWidget(show)
            actions.addStretch()
            block.addLayout(actions)
        self.flow.insertWidget(self.flow.count() - 1, wrap)
        self.messages.append(wrap)
        self.follow()
        return wrap

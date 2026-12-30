"""Independent static reviews hosted by the same workspace."""
from copy import deepcopy

from .studio import decorate, icon
from .part_panel import PartPanel, PartRequests
from .qt_compat import QtWidgets as W, Qt, Signal

STYLE = """
QWidget#base {background:#dce5f1}
QWidget#paper, QStackedWidget, QScrollArea {background:white;border:0}
QLabel#brand {font-weight:700;font-size:18px}
QComboBox::drop-down {border:0;width:20px}
QToolButton::menu-indicator {image:none}
"""


def label(text="", name=""):
    widget = W.QLabel()
    widget.setTextFormat(Qt.PlainText)
    widget.setObjectName(name)
    widget.setText(text)
    return widget


def button(text, callback, tip=""):
    widget = W.QPushButton(text)
    widget.setCursor(Qt.PointingHandCursor)
    widget.setToolTip(tip)
    widget.clicked.connect(lambda _checked=False: callback())
    return widget


def panel(vertical=False, name="paper", margins=(12, 8, 12, 8), gap=5):
    box = W.QWidget()
    box.setObjectName(name)
    layout = W.QVBoxLayout(box) if vertical else W.QHBoxLayout(box)
    layout.setContentsMargins(*margins)
    layout.setSpacing(gap)
    return box, layout


class ReviewDesk(W.QWidget):
    updated = Signal()

    def __init__(self, reader_python, open_file, use_part):
        super().__init__()
        self._bindings = {True: None}
        self.context_generation = self.generation = 0
        self.context_dialog = None
        self.setStyleSheet(STYLE)
        layout = W.QVBoxLayout(self)
        layout.setContentsMargins(0,0,0,0)
        layout.setSpacing(0)
        self.part_requests = PartRequests(reader_python)
        self.part_requests.completed.connect(self._finish_part, Qt.QueuedConnection)
        self.tools, row = panel(name="reviewTools", margins=(0,0,0,0),gap=3)
        self.open_button = button("Open…", open_file)
        self.folder_button = W.QPushButton("Folder")
        self.folder_button.setAccessibleName("Review folder")
        from .interchange_panel import FolderActions
        self.folders = FolderActions(self, self.folder_button)
        self.context_button = button("Context", self.open_context, "STEP source declaration")
        self.transfer = button("Use in setup", use_part, "Copy the primary solid and selection into Setup")
        self.transfer.setObjectName("main")
        for item in (self.open_button, self.folder_button, self.context_button, self.transfer):
            row.addWidget(item)
        self.feedback, line = panel(name="strip", margins=(18, 4, 14, 4))
        self.part_status = label("", "warning")
        self.part_status.setWordWrap(True)
        line.addWidget(self.part_status, 1)
        self.cancel_button = button("Cancel", self.cancel_part)
        self.dismiss_button = button("Dismiss", self.feedback.hide)
        line.addWidget(self.cancel_button)
        line.addWidget(self.dismiss_button)
        self.feedback.hide()
        layout.addWidget(self.feedback)
        self.pages = W.QStackedWidget()
        layout.addWidget(self.pages, 1)
        self.part_panel = PartPanel(reader_python=reader_python)
        self.pages.addWidget(self.part_panel)
        self.empty_review = self.blank("Review a part", "Open STEP…", open_file,
                                      "Open folder…", self.folders.choose_open)
        self._set_page()

    def blank(self,title,first,action,second,other):
        pane, col = panel(True,name="canvas",gap=14)
        col.addStretch()
        symbol=label()
        symbol.setPixmap(icon("review","#215cd6").pixmap(44,44))
        col.addWidget(symbol,0,Qt.AlignCenter)
        col.addWidget(label(title,"hero"),0,Qt.AlignCenter)
        col.addWidget(label("Inspect geometry, measurements and source records.","muted"),0,Qt.AlignCenter)
        buttons, row = panel(name="canvas",margins=(0,0,0,0))
        self.empty_open = one = button(first,action)
        self.empty_folder = button(second,other)
        one.setObjectName("main")
        row.addWidget(decorate(one,"open","#ffffff"))
        row.addWidget(self.empty_folder)
        col.addWidget(buttons,0,Qt.AlignCenter)
        col.addStretch()
        self.pages.addWidget(pane)
        return pane

    @property
    def context_manifest(self):
        item = self._bindings[True]
        return deepcopy(item[0]) if item else None

    @property
    def context_stale(self):
        return False

    def context_token(self):
        return self.context_generation, self.reviewing_part, self.part_requests.serial

    def context_artifact(self):
        return dict(kind="step", raw_sha256=self.part_panel.part["step_id"],
                    revision_sha256=None, setup_sha256=None)

    def bind_context(self, data, digest):
        self._bindings[True] = (data,digest)
        self.context_generation += 1
        self.context_button.setText("Context ✓")

    def open_context(self):
        if not self.reviewing_part or self.part_busy:
            return
        if self.context_dialog and self.context_dialog.isVisible():
            return
        from .provenance_panel import ContextDialog
        self.pause()
        if self.context_dialog:
            self.context_dialog.deleteLater()
        self.context_dialog = ContextDialog(self)
        self.context_dialog.open()

    @property
    def reviewing_part(self):
        return self.pages.currentWidget() is self.part_panel

    @property
    def part_busy(self):
        return self.part_requests.cancel_event is not None

    def _feedback(self, message):
        self.part_status.setText(message)
        self.cancel_button.setVisible(self.part_busy)
        self.dismiss_button.setVisible(not self.part_busy)
        self.feedback.show()

    def _start_part(self, path):
        self.pause()
        self.part_panel.cancel_fixture()
        self.part_requests.start(path)
        self.updated.emit()
        self._feedback("Reading STEP…")
        self.cancel_button.setFocus()
        return True

    def cancel_part(self):
        self.part_requests.cancel()
        self.updated.emit()
        self._feedback("Import canceled. Previous view retained.")
        self.open_button.setFocus()

    def _finish_part(self, serial, content):
        if serial != self.part_requests.serial or not self.part_busy:
            return
        self.part_requests.cancel_event = None
        self.updated.emit()
        if isinstance(content, str):
            self._feedback(content)
            self.open_button.setFocus()
            return
        try:
            if not self.confirm_reference() or not self.part_panel.commit(content, serial, lambda: serial == self.part_requests.serial):
                if serial == self.part_requests.serial:
                    self._feedback("Review retained. Replacement canceled.")
                return
        except Exception:
            self._feedback("Part display unavailable. Previous view retained.")
            return
        self.pause()
        self._bindings[True] = None
        self._set_page()
        self.part_panel.copy_button.setFocus()

    def same_primary(self, doc):
        review = self.part_panel.review
        return bool(review and doc and review.index.source_key == doc.primary.key
                    and review.index.geometry_digest == doc.primary.index.geometry_digest)

    def review_setup(self, doc):
        """Share the primary STEP identity. Preserve the existing plan on matching geometry."""
        from .part_panel import from_setup
        if self.busy:
            return False
        body = doc.primary
        same = self.same_primary(doc)
        if not same:
            content = from_setup(body)
            if not self.confirm_reference():
                return False
            self.part_requests.cancel()
            if not self.part_panel.commit(content, self.part_requests.serial):
                return False
            self._bindings[True] = None
        self._set_page()
        review = self.part_panel.review
        if not same:
            review.units.setCurrentText(doc.units)
            review.set_view(doc.view)
        if doc.selection in review.index.items and not review.anchor and not review.draft:
            review.show_inspect()
            review.select(doc.selection)
        return True

    def _set_page(self):
        self.context_generation += 1
        self.feedback.hide()
        self.pages.setCurrentWidget(self.part_panel if self.part_panel.review else self.empty_review)
        self.context_button.setVisible(self.reviewing_part)
        self.context_button.setText("Context ✓" if self._bindings[True] else "Context")
        self.transfer.setVisible(self.reviewing_part)
        self.open_button.setVisible(self.reviewing_part)
        if self.part_panel.review:
            self.part_panel.review.active = True
        self.updated.emit()

    def pause(self):
        self.part_panel.pause_review()

    def suspend(self):
        self.pause()
        if self.part_panel.review:
            self.part_panel.review.suspend()
        self.context_generation += 1

    @property
    def busy(self):
        review = self.part_panel.review
        a = review.assembly if review else None
        return bool(self.folders.busy or self.part_busy or (a and (a.pending or a.solids.job)))

    def confirm_reference(self):
        review = self.part_panel.review
        if not review or not review.reference.dirty:
            return True
        return W.QMessageBox.question(self, "Drawing reference",
            "Discard the reference or unit changes outside a saved review folder?",
            W.QMessageBox.Discard | W.QMessageBox.Cancel, W.QMessageBox.Cancel)==W.QMessageBox.Discard

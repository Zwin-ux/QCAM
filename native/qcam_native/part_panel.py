"""Read-only STEP presentation. The core owns file validation and child lifetime."""
from hashlib import sha256
import math
from pathlib import Path
import re
from threading import Event, Thread

from .qt_compat import QtCore as C, QtWidgets as W, Qt, Signal


def _reader(path, **options):
    from qcam_core.part import read_part
    return read_part(path, **options)


def _safe_error(exc):
    # Never propagate worker stderr, temporary names or exception text into the UI.
    code = str(getattr(exc, "code", "")).lower()
    if isinstance(exc, TimeoutError) or "timeout" in code:
        return "STEP reader timed out."
    if isinstance(exc, ImportError) or any(k in code for k in ("unavailable", "dependency", "python", "missing", "ocp")):
        return "STEP reader unavailable. Check the configured CAD Python."
    if "cancel" in code:
        return "Import canceled."
    if "size" in code or "large" in code:
        return "STEP file exceeds the reader limit."
    if "hash" in code or "changed" in code or "digest" in code:
        return "STEP content changed. Reopen the original file."
    return "Part unavailable. Choose a valid single-solid STEP file."


def _properties(part, path, blob=None):
    if part["schema"] != "qcam.part/1" or "error" in part:
        raise ValueError
    unit = part["units"]
    if unit not in ("millimetre", "millimeter", "inch", "metre", "centimetre"):
        raise ValueError
    size, volume = part["size"], part["volume"]
    if (len(size) != 3 or any(type(v) not in (int, float) or not math.isfinite(v)
                              or v <= 0 for v in [*size, volume])):
        raise ValueError
    if not part["faces"] or not part["vertices"] or not part["triangles"]:
        raise ValueError
    fields = [
        ("Source unit", unit),
        ("XYZ · mm", " × ".join(f"{v:.6f}".rstrip("0").rstrip(".") for v in size)),
        ("Volume · mm³", f"{volume:.6f}".rstrip("0").rstrip(".") or "<0.000001"),
        ("Faces", str(len(part["faces"]))),
        ("Recognized features", str(len(part["features"]))),
    ]
    name = re.split(r"[/\\]", str(path))[-1]
    name = "".join(ch if ch.isprintable() else "�" for ch in name)
    fingerprint = part["step_id"]
    if not re.fullmatch("[0-9a-f]{64}", fingerprint):
        raise ValueError
    # Confirm the source for the displayed receipt even for an injected transport.
    if blob is None:
        with path.open("rb") as stream:
            blob = stream.read(16 * 1024 * 1024 + 1)
    if len(blob) > 16 * 1024 * 1024 or sha256(blob).hexdigest() != fingerprint:
        raise ValueError
    return name, [("STEP file", name), *fields, ("SHA-256", fingerprint)], blob


class ImportContent(tuple):
    """Keep the three display fields compatible with injected views and readers."""
    def __new__(cls, part, name, fields, source):
        self = super().__new__(cls, (part, name, fields))
        self.source = source
        return self


def from_setup(body):
    """Import only the verified primary snapshot, never a fixture or a verdict."""
    name, fields, raw = _properties(body.mesh, Path(body.name), body.raw)
    if body.index.source_key != "step:"+sha256(raw).hexdigest():
        raise ValueError
    return ImportContent(body.mesh, name, fields, raw)


class PartRequests(C.QObject):
    """One logical request at a time. Replaced jobs may finish out of order."""
    completed = Signal(int, object)

    def __init__(self, reader_python=None, read_part=None):
        super().__init__()
        self.reader_python = reader_python
        self.reader = read_part or _reader
        self.serial = 0
        self.cancel_event = None

    def cancel(self):
        self.serial += 1
        if self.cancel_event is not None:
            self.cancel_event.set()
            self.cancel_event = None

    def start(self, path):
        self.cancel()
        self.cancel_event = Event()
        # Non-daemon so a canceled child is reaped before Python exits.
        Thread(target=self._read, args=(self.serial, path, self.cancel_event),
               name="QCAM STEP review", daemon=False).start()

    def _read(self, serial, path, cancel):
        try:
            part = self.reader(path, reader_python=self.reader_python, cancel=cancel)
            if cancel.is_set():
                return
            name, fields, raw = _properties(part, path)
            # Only the trusted reader can bind a solid to this display geometry.
            source = raw if self.reader is _reader else None
            content = ImportContent(part, name, fields, source)
        except Exception as exc:
            content = _safe_error(exc)
        if not cancel.is_set():
            self.completed.emit(serial, content)


def _label(text="", style=""):
    item = W.QLabel()
    item.setObjectName(style)
    item.setTextFormat(Qt.PlainText)
    item.setText(text)
    return item


class PartPanel(W.QWidget):
    def __init__(self, viewport_factory=None, reader_python=None, read_part=None):
        super().__init__()
        self.fixture_reader = (reader_python, read_part)
        self.viewport_factory = viewport_factory
        self.review = None
        self.viewport = None
        self.part = None
        self.title = self.summary = ""
        self.row = W.QHBoxLayout(self)
        self.row.setContentsMargins(0, 0, 0, 0)
        self.row.setSpacing(1)
        panel = W.QWidget()
        panel.setObjectName("paper")
        self.project_page = panel
        panel.setFixedWidth(298)
        self.row.addWidget(panel)
        col = W.QVBoxLayout(panel)
        col.setContentsMargins(19, 20, 19, 18)
        col.setSpacing(6)
        col.addWidget(_label("Project", "title"))
        self.kind = _label("", "muted")
        self.name = _label("", "title")
        col.addWidget(self.kind)
        col.addWidget(self.name)
        self.info = []
        for _ in range(5):
            key, value = _label("", "muted"), _label()
            value.setWordWrap(True)
            value.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
            col.addWidget(key)
            col.addWidget(value)
            self.info.append((key, value))
        self.hash_label = _label("SHA-256", "muted")
        self.digest = _label("", "muted")
        self.digest.setWordWrap(True)
        self.digest.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        col.addWidget(self.hash_label)
        col.addWidget(self.digest)
        col.addStretch()
        self.copy_button = W.QPushButton("Copy details")
        self.copy_button.setObjectName("primary")
        self.copy_button.clicked.connect(self.copy_details)
        col.addWidget(self.copy_button)
        self.note = _label("Original geometry · Read only", "muted")
        self.note.setWordWrap(True)
        col.addWidget(self.note)

    def cancel_fixture(self):
        if self.review and self.review.assembly:
            self.review.assembly.cancel()

    def pause_review(self):
        if self.review:
            self.review.pause()

    def confirm_review(self):
        return self.review is None or self.review.confirm_discard()

    def commit(self, content, generation, still_current=lambda: True):
        part, name, fields = content
        factory = self.viewport_factory
        if factory is None:
            from .part_viewport import PartViewport
            factory = PartViewport
        # Validate the new view off-layout. A failed replacement keeps the last view.
        replacement = factory()
        if replacement.set_part(part, generation) is False:
            replacement.deleteLater()
            raise ValueError("Invalid geometry.")
        # Legacy injected viewports remain usable without picking support.
        review = None
        if hasattr(replacement, "facePicked"):
            from .review_panel import ReviewPanel, core
            source = "step:"+part["step_id"]
            try:
                index = core.index_part(part, source)
                review = ReviewPanel(part, index, generation, replacement, *self.fixture_reader)
                if review.assembly:
                    review.assembly.solids.bind({source: getattr(content, "source", None)})
            except Exception:
                replacement.deleteLater()
                raise
        if not self.confirm_review() or not still_current():
            (review or replacement).deleteLater()
            return False
        if self.review:
            self.review.suspend()
            self.review.tabs.removeTab(0)
            self.project_page.setParent(self)
        old = self.review or self.viewport
        if old is not None:
            self.row.removeWidget(old)
            old.hide()
            old.deleteLater()
        self.review = review
        if review:
            self.row.removeWidget(self.project_page)
            review.tabs.insertTab(0, self.project_page, "Project")
            review.tabs.setCurrentIndex(0)
            review.active = True
            self.row.addWidget(review, 1)
        else:
            self.row.addWidget(self.project_page)
            self.row.addWidget(replacement, 1)
        self.project_page.show()
        self.viewport, self.part, self.title = replacement, part, name
        self.summary = "\n".join(f"{key}: {value}" for key, value in fields)
        self.kind.setText(fields[0][0])
        self.name.setText(self.name.fontMetrics().elidedText(name, Qt.ElideMiddle, 254))
        self.name.setToolTip(name)
        for (key, value), (title, text) in zip(self.info, fields[1:6]):
            key.setText(title)
            value.setText(text)
        digest = fields[-1][1] if fields[-1][0] == "SHA-256" else ""
        self.digest.setText("\n".join(digest[i:i+28] for i in range(0, len(digest), 28)))
        self.hash_label.setVisible(bool(digest))
        self.digest.setVisible(bool(digest))
        self.copy_button.setText("Copy details")
        return True

    def setup_primary(self):
        """Return the reviewed snapshot even if the original was moved or unlinked."""
        from qcam_core import setup_project as setup
        review = self.review
        key = review.index.source_key
        raw = review.assembly.solids.sources.get(key)
        setup.require(raw and key == "step:"+sha256(raw).hexdigest(),
                      "Open the original STEP to use this part in Setup.")
        name = setup.label(self.title,255)
        setup.require(Path(name).suffix.lower() in (".step",".stp"))
        return setup.Body(name, raw, self.part, review.index)

    def copy_details(self):
        if self.summary:
            W.QApplication.clipboard().setText(self.summary)
            self.copy_button.setText("Copied")

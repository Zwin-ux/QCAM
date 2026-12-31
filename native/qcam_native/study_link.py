"""Opt-in access to one visible opening study for processes on the same account."""
from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import re
import secrets
import stat
import time

from qcam_core import plate_slots
from qcam_core.study_report import report

MAX_REQUEST = 128
MAX_REPLY = 1024 * 1024
SESSION_SECONDS = 600
# One atomic line per request, with a random reply pipe identifier. No file arguments.
REQUEST = re.compile(
    rb"status|(?:(?:show|seek) [0-9]{1,10}|next-issue|play|pause|"
    rb"propose-(?:hole|slot) [0-9]{1,6} [0-9]{1,6}(?:\.[0-9]{1,6})?) --revision [0-9a-f]{32}"
)


def endpoint(*, create=False):
    """Never use a global temporary pipe or follow an endpoint symlink."""
    home = Path.home()
    info = home.lstat()
    if (not home.is_absolute() or not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.geteuid() or info.st_mode & 0o022):
        raise OSError
    folder = home / ".qcam-link"
    if create:
        folder.mkdir(mode=0o700, exist_ok=True)
    info = folder.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid()
            or stat.S_IMODE(info.st_mode) != 0o700):
        raise OSError
    return folder / "study"


def access_present(*, summary):
    """Only inspect a fixed sibling in a trusted folder. Never follow or retire it."""
    try:
        path = endpoint()
    except (OSError, RuntimeError):
        # The existing create/open checks separately reject an untrusted parent.
        return False
    if summary:
        path = path.with_name("review.sock")
    try:
        path.lstat()
    except FileNotFoundError:
        return False
    except OSError:
        return True  # An unreadable entry cannot be assumed vacant.
    return True


def pipe_identity(path):
    info = path.lstat()
    if not stat.S_ISFIFO(info.st_mode) or info.st_uid != os.geteuid() or info.st_nlink != 1 or info.st_mode & 0o077:
        raise OSError
    return info


def open_pipe(path, mode):
    original = pipe_identity(path)
    fd = os.open(path, mode | os.O_NONBLOCK | os.O_NOFOLLOW)
    try:
        if not os.path.samestat(original, os.fstat(fd)):
            raise OSError
        return fd
    except OSError:
        os.close(fd)
        raise


def encode(payload):
    data = json.dumps(payload, allow_nan=False, separators=(",", ":")).encode("ascii")
    if len(data) > MAX_REPLY:
        raise ValueError
    return data


@dataclass(frozen=True, slots=True, eq=False)
class SlotOffer:
    """One proposed dimension bound to the active source and Link session."""

    revision: str
    document: object
    generation: int
    review_epoch: int
    reader: object
    study: object
    stock: object
    library: object
    library_sha: str
    source: object
    source_key: str
    index: object
    geometry: str
    choice: object
    faces: tuple
    position: int
    target: plate_slots.Target
    length_mm: float

    @classmethod
    def capture(cls, sim, position, length_mm):
        host, study, source, link = sim.host, sim.study, sim.source, sim.link
        if (host.mode != "setup" or host.publication or host.draft or host.desk.busy
                or host.reader is None or not link._visible() or study is not link.study
                or link.server is None or not sim.stock.available or source.index is None
                or source.key != study.source_key or source.index.geometry_digest != study.geometry
                or type(position) is not int or not 0 <= position < len(study.choices)):
            raise ValueError("Choose a verified slot in the linked plate.")
        choice = study.choices[position]
        target = plate_slots.target(choice)
        original = choice.hole.span + target.width_mm
        if (type(length_mm) not in (float, int) or not original + 1e-5 < length_mm <= 100000
                or round(length_mm, 6) != length_mm or plate_slots.locate(study, target) != position):
            raise ValueError("Use a longer overall through-slot length in mm.")
        return cls(link.revision, host.doc, host.generation, host.review_epoch, host.reader,
                   study, sim.stock, sim.library, sim.library.sha256, source, source.key, source.index,
                   study.geometry, choice, choice.hole.faces, position, target, float(length_mm))

    def current(self, sim):
        link = sim.link
        link._check()
        if sim.offer is not self or link.server is None or link.revision != self.revision:
            return False
        try:
            if not link._owned():
                return False
            new = type(self).capture(sim, self.position, self.length_mm)
        except (OSError, ValueError, AttributeError, TypeError, IndexError, OverflowError):
            return False
        return (self.document is new.document and self.generation == new.generation
                and self.review_epoch == new.review_epoch and self.reader is new.reader
                and self.study is new.study and self.stock is new.stock
                and self.library is new.library and self.library_sha == new.library_sha
                and self.source is new.source and self.source_key == new.source_key
                and self.index is new.index and self.geometry == new.geometry
                and self.choice is new.choice and self.faces == new.faces and self.target == new.target)


class StudyLink:
    """Service one small request at a time on the Qt thread, without blocking it."""
    def __init__(self, simulation):
        from .qt_compat import QtCore as C, QtWidgets as W
        from .setup_widgets import action
        self.sim = simulation
        self.server = self.peer = self.study = None
        self.button = action("Link…", self.toggle, "line")
        self._label(False)
        self.timer = C.QTimer(simulation)
        self.timer.setInterval(25)
        self.timer.timeout.connect(self._poll)
        simulation.host.pages.currentChanged.connect(self._check)
        simulation.scenes.currentChanged.connect(self._check)
        W.QApplication.instance().aboutToQuit.connect(self.stop)

    def _label(self, active):
        tip = ("Stop local terminal access to this study" if active
               else "Allow a local terminal to read and navigate this study")
        self.button.setText("Stop link" if active else "Link…")
        self.button.setAccessibleName(tip)
        self.button.setToolTip(tip)
        self.button.setStyleSheet("color:#92400e;background:#ffefce" if active else "")

    def _visible(self):
        s = self.sim
        return (s.active and s.isVisible() and s.isEnabled() and s.study and s.study.choices
                and s.scenes.currentWidget() not in (s.motion.scene, s.fixture.view)
                and s.source is getattr(s.host.doc, "primary", None)
                and s.library is s.study.library and not s.host.job)

    def _check(self):
        if self.server is not None and (not self._visible() or self.study is not self.sim.study
                            or self._sharing_counts() or time.monotonic() >= self.deadline
                            or time.time() >= self.expires):
            self.stop()

    def _sharing_counts(self):
        return self.sim.host.review_access.server is not None or access_present(summary=True)

    def _summary_active(self):
        if self._sharing_counts():
            self.sim.host.message("A review share is in use or its connection remains. "
                                  "Choose Stop sharing counts in the sharing window before using Link.")
            return True
        return False

    def toggle(self):
        from .qt_compat import QtWidgets as W
        if self.server is not None:
            self.stop()
            return
        if not hasattr(os, "mkfifo") or os.name != "posix":
            self.sim.host.message("Local study control requires local named pipes.")
            return
        if not self._visible() or self._summary_active():
            return
        self.sim.pause()
        study = self.sim.study
        answer = W.QMessageBox.question(self.sim, "Link this study?",
            "For 10 minutes any process using your Mac account can read this study’s feature "
            "and tool results, navigate playback and propose a hole diameter or slot length for your review. "
            "A terminal assistant may send results to its provider. Use public files only.\n\n"
            "Create Mill shares no model files or paths. The link cannot save or apply changes. "
            "Select Stop link or leave this study to end access.",
            W.QMessageBox.Yes | W.QMessageBox.Cancel, W.QMessageBox.Cancel)
        if (answer != W.QMessageBox.Yes or not self._visible() or self.sim.study is not study
                or self._summary_active()):
            return
        try:
            # Reserve space for the status envelope before accepting any clients.
            self.summary = report(study)
            if len(encode(self.summary)) > MAX_REPLY - 1024:
                raise ValueError
            path = endpoint(create=True)
            os.mkfifo(path, 0o600)
            self.identity = pipe_identity(path)
            self.path = path
            self.server = open_pipe(path, os.O_RDONLY)
            if self._sharing_counts():
                self.stop()
                return
            self.study = study
            self.inbox = b""
            self.revision = secrets.token_hex(16)
            self.deadline = time.monotonic() + SESSION_SECONDS
            self.expires = time.time() + SESSION_SECONDS
            self._label(True)
            self.timer.start()
        except (ValueError, OSError):
            self.stop()
            self.sim.host.message("Cannot link this study. Check for an existing link, "
                                  "private folder permissions or an oversized study.")

    def _owned(self):
        return (endpoint() == self.path
                and os.path.samestat(self.identity, pipe_identity(self.path)))

    def _disconnect(self):
        if self.peer is not None:
            os.close(self.peer)
            self.peer = None

    def stop(self):
        self.summary = None
        if self.server is None:
            return
        self.timer.stop()
        self._disconnect()
        os.close(self.server)
        self.server = self.study = None
        try:
            if self._owned():
                self.path.unlink()
        except OSError:
            pass  # A replaced or unverifiable directory or pipe is never cleaned up.
        self._label(False)
        self.sim.clear_offer()

    def _poll(self):
        self._check()
        if self.server is None:
            return
        try:
            if not self._owned():
                self.stop()
                return
            if self.peer is None:
                if b"\n" not in self.inbox:
                    chunk = os.read(self.server, 4096)
                    if not chunk:
                        self.inbox = b""
                        return
                    self.inbox += chunk
                line, sep, tail = self.inbox.partition(b"\n")
                if not sep:
                    if len(line) > MAX_REQUEST + 33:
                        self.stop()
                    return
                self.inbox = tail
                tag, _, raw = line.partition(b" ")
                if not re.fullmatch(rb"[0-9a-f]{32}", tag) or len(raw) > MAX_REQUEST:
                    return
                reply_path = self.path.with_name(tag.decode("ascii"))
                # An abandoned or forged request cannot navigate the UI without a reader.
                try:
                    self.peer = open_pipe(reply_path, os.O_WRONLY)
                except OSError:
                    return
                self.timeout = time.monotonic() + 4
                self.reply = encode(self._command(raw)) + b"\n"
            if time.monotonic() >= self.timeout:
                self._disconnect()
                return
            if self._sharing_counts():
                self.stop()
                return
            sent = os.write(self.peer, self.reply)
            self.reply = self.reply[sent:]
            if not self.reply:
                self._disconnect()
        except BlockingIOError:
            pass  # Empty command pipe or backpressure. Retry on the next Qt tick.
        except (OSError, ValueError):
            if self.peer is not None:
                self._disconnect()
            else:
                self.stop()

    def _command(self, raw):
        from .qt_compat import QtWidgets as W
        if not REQUEST.fullmatch(raw):
            return {"error": "Invalid study command."}
        if W.QApplication.activeModalWidget() or W.QApplication.activePopupWidget():
            return {"error": "Finish the current interaction first."}
        s = self.sim
        command, *args = raw.decode("ascii").split()
        if command != "status" and args[-1] != self.revision:
            return {"error": "Study link changed. Read status again."}
        capabilities = ["status", "show", "pause", "seek"]
        if s.stock.available and s.offer is None:
            if any(c.hole.kind == "Through hole" for c in self.study.choices):
                capabilities.append("propose-hole")
            if any(c.hole.kind == "Through slot" and not c.hole.reason for c in self.study.choices):
                capabilities.append("propose-slot")
        if s.play.isEnabled():
            capabilities.append("play")
        if s.missing:
            capabilities.append("next-issue")
        if command not in capabilities:
            return {"error": "Action unavailable in this study."}
        extra = {}
        if command == "status":
            extra["study"] = self.summary
        elif command in ("show", "propose-hole", "propose-slot"):
            index = int(args[0]) - 1
            if not 0 <= index < len(self.study.choices):
                return {"error": "Feature outside this study."}
            if command == "show":
                s.jump(index)
            else:
                try:
                    value = float(args[1])
                    if command == "propose-slot":
                        s.offer_slot(index, value)
                        dimension = "length_mm"
                    else:
                        s.offer_hole(index, value)
                        dimension = "diameter_mm"
                except ValueError:
                    if command == "propose-slot":
                        return {"error": "Cannot propose this length for this slot."}
                    return {"error": "Cannot propose this diameter for this opening."}
                capabilities = [name for name in capabilities if not name.startswith("propose-")]
                extra["proposal"] = {"feature": index + 1, dimension: value,
                                     "status": "pending_user_review"}
        elif command == "seek":
            step = int(args[0])
            if step > s.slider.maximum():
                return {"error": "Step outside this study."}
            s.pause()
            s.slider.setValue(step)
        elif command == "next-issue":
            s.next_issue()
        elif command == "pause":
            s.pause()
        elif command == "play" and not s.timer.isActive():
            s.toggle()
        return dict(revision=self.revision, feature=s.current() + 1, step=s.slider.value(),
                    max_step=s.slider.maximum(), playing=s.timer.isActive(),
                    capabilities=capabilities, expires_in_s=math.ceil(min(
                        self.deadline - time.monotonic(), self.expires - time.time())), **extra)

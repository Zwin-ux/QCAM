"""One optional, read-only, time-limited review. Never share the study control pipe."""
import json
import math
import os
import socket
import stat
import time

from qcam_core import review_counts
from .qt_compat import QtCore as C, QtWidgets as W
from .study_link import access_present, endpoint, SESSION_SECONDS


def source(owner):
    """Bind the visible page to its actual immutable model or study, never a title."""
    if not owner.isVisible() or not owner.code_button.isVisible() or not owner.code_button.isEnabled():
        return None
    mill = getattr(owner, "mill", None)
    if mill is not None:
        if (mill.pages.currentWidget() in (mill.entry, mill.player, mill.passes)
                and not mill.job and not mill.files.drafts.pending and mill._current(mill.study)):
            return mill.study
        return None
    if (owner.mode != "setup" or owner.job or owner.publication or not owner.doc
            or owner.doc.components or owner.doc.fixture or owner.draft):
        return None
    sim = owner.simulation
    if sim.active:
        if (sim.study is not None and sim.library is sim.study.library
                and sim.source is owner.doc.primary and sim.isEnabled()
                and sim.scenes.currentWidget() not in (sim.motion.scene, sim.fixture.view)):
            return sim.study
        return None
    if owner.editor.isVisible() and owner.brief_active:
        return owner.doc.primary
    return None


def counts(owner, current):
    if current is None or current is not source(owner):
        raise ValueError("Return to the current part or study.")
    if getattr(owner, "mill", None) is not None:
        return review_counts.mill(current, owner.mill.editor.session)
    if owner.simulation.active:
        return review_counts.cam(current)
    return review_counts.design(current)


def encode(summary):
    data = json.dumps(summary, allow_nan=False, separators=(",", ":")).encode("ascii")+b"\n"
    if len(data)>4096:
        raise ValueError("Summary too large.")
    return data


def supported():
    return os.name == "posix" and hasattr(socket, "AF_UNIX") and hasattr(os, "geteuid")


def identity(path, *, serving=True):
    info = path.lstat()
    if (not stat.S_ISSOCK(info.st_mode) or info.st_nlink != 1
            or info.st_uid != os.geteuid() or (serving and stat.S_IMODE(info.st_mode) != 0o600)):
        raise OSError("Untrusted review endpoint.")
    return info


class ReviewAccess(C.QObject):
    """The single server sends only a frozen JSON line. No receive or command path."""
    stopped = C.Signal()

    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self.server = self.current = self.data = None
        self.timer = C.QTimer(self)
        self.timer.setInterval(80)
        self.timer.timeout.connect(self.poll)
        W.QApplication.instance().aboutToQuit.connect(self.stop)
        owner.installEventFilter(self)

    def eventFilter(self, obj, event):
        if event.type() in (C.QEvent.Hide, C.QEvent.Close):
            self.stop()
        return False

    def linked(self):
        sim = getattr(self.owner, "simulation", None)
        return (sim is not None and sim.link.server is not None) or access_present(summary=False)

    def start(self, current, preview):
        if self.server or not supported() or self.linked():
            return False
        try:
            if counts(self.owner, current) != preview:
                return False
            data = encode(preview)
            path = endpoint(create=True).with_name("review.sock")
            # Never take over a socket, symlink or file already present.
            server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                server.setblocking(False)
                server.bind(str(path))
            except OSError:
                server.close()
                raise
            self.server = server
            self.path = path
            self.entry = None
            # Remember the socket before setting its mode. A failed chmod must
            # leave a retry possible without removing a replacement entry.
            self.entry = identity(path, serving=False)
            path.chmod(0o600, follow_symlinks=False)
            if not self._owned() or self.linked():
                raise OSError("Review endpoint changed during setup.")
            self.server.listen(3)
            self.deadline = time.monotonic() + SESSION_SECONDS
            self.expires = time.time() + SESSION_SECONDS
            self.current, self.data = current, data
            self.title = {"design":"Design","cam":"CAM","mill":"Virtual Mill"}[preview["kind"]]
            self._display()
            self.owner.sharing_band.show()
            self.timer.start()
            return True
        except (OSError, ValueError, RuntimeError, NotImplementedError):
            self.stop()
            return False

    def _owned(self, *, serving=True):
        return (self.entry is not None and endpoint().with_name("review.sock") == self.path
                and os.path.samestat(self.entry, identity(self.path, serving=serving)))

    def stop(self):
        if self.server is None:
            return
        self.timer.stop()
        self.server.close()
        self.server = self.current = self.data = None
        try:
            if self._owned(serving=False):
                self.path.unlink()
        except (OSError,RuntimeError):
            pass
        self.owner.sharing_band.hide()
        self.stopped.emit()

    def _display(self):
        left = max(0,math.ceil(min(self.deadline-time.monotonic(),self.expires-time.time())))
        minutes,seconds = divmod(left,60)
        message = f"Sharing {self.title} counts with local apps    ·    {minutes}:{seconds:02d} left"
        if self.owner.share_status.text()!=message:
            self.owner.share_status.setText(message)

    def check(self):
        if self.server and (self.current is not source(self.owner) or self.linked()
                or time.monotonic()>=self.deadline or time.time()>=self.expires):
            self.stop()

    def poll(self):
        self.check()
        if not self.server:
            return
        self._display()
        try:
            if not self._owned():
                self.stop()
                return
            peer,_ = self.server.accept()
        except BlockingIOError:
            return
        except (OSError,RuntimeError):
            self.stop()
            return
        with peer:
            self.check()
            if self.server:
                try:
                    peer.setblocking(False)
                    peer.sendall(self.data)
                except OSError:
                    pass  # A client must reject an incomplete line.

"""Interactive assembly renderer. Only local packaged models and trusted helpers."""

import base64
import json
import math
import sys
from pathlib import Path

from PySide6 import QtCore as C, QtWidgets as W, QtGui as G
from PySide6.QtCore import Qt

from studio import assembly_data as data
from studio.project_camera import ProjectCamera


class AssemblyView(W.QWidget):
    picked = C.Signal(int)
    frame = C.Signal(int)
    built = C.Signal(bool)
    failed = C.Signal()
    moved = C.Signal()
    pending_frame = C.Signal()

    def __init__(self, owner, renderer, *, single_part=False):
        super().__init__()
        self.owner = owner
        self.software = single_part and renderer is None
        self.display = Path(__file__).with_name("part_display.py") if self.software else renderer
        self.setObjectName("assemblyView")
        self.setMinimumSize(420, 300)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName("Assembly viewport")
        self.setAccessibleDescription(
            "Drag to orbit. Click a part to highlight its group. Arrow keys orbit. Home fits."
        )
        self.setCursor(Qt.OpenHandCursor)
        self.worker = self.proc = self.camera = None
        self.image = None
        self.drag = None
        self.ready = False
        self.edges = False
        self.problem = False
        self.serial = 0
        self.sending = self.desired = None
        self.packet = bytearray()
        self.buffer = bytearray()
        self.settle = C.QTimer(self)
        self.settle.setSingleShot(True)
        self.settle.timeout.connect(self.redraw)
        self.deadline = C.QTimer(self)
        self.deadline.setSingleShot(True)
        self.deadline.timeout.connect(self.failure)
        self.limit = C.QTimer(self)
        self.limit.setSingleShot(True)
        self.limit.timeout.connect(self.abort)
        self.proof = None
        self.count = 0
        self.finished = False

    def replace_mesh(self, path, *, mesh_sha256=None):
        pose = self.camera
        self.start(self.name, replacement=path, mesh_sha256=mesh_sha256)
        if not self.problem:
            self.camera = pose
            self.serial += 1
            self.redraw()

    def start(self, name, live=False, *, replacement=None, mesh_sha256=None):
        self.shutdown()
        self.name = name
        self.ready = self.problem = False
        self.image = self.drag = None
        self.update()
        try:
            self.meta, _, mesh = data.read(name)
            self.expected = data.proof(self.meta, mesh)
        except (OSError, ValueError, KeyError, TypeError, IndexError):
            self.failure()
            return
        expected = mesh_sha256 if replacement is not None else self.meta["sha256"]
        self._open(name, live, replacement, mesh_sha256=expected)

    def part(self, path, bounds, keep_pose=True, *, mesh_sha256):
        """Show the verified single-body mesh from the manual sketch workspace."""
        pose = self.camera if keep_pose else None
        self.shutdown()
        self.ready = self.problem = False
        self.image = self.drag = None
        self.name = None
        self.meta = dict(
            view=(-54, 34),
            bodies=[dict(box=bounds, group=0, explode=(0, 0, 0))],
            groups=["Part"],
            editable=dict(id=0),
        )
        self._open(None, False, path, pose, mesh_sha256=mesh_sha256)
        self.update()

    def _open(self, name, live, replacement, pose=None, *, mesh_sha256=None):
        self.camera = ProjectCamera(self.meta)
        if pose:
            self.camera.az, self.camera.el = pose.az, pose.el
            self.camera.pan, self.camera.zoom = pose.pan, pose.zoom
            self.camera.region = pose.region
        self.count = 0 if live else len(self.meta["bodies"])
        self.finished = not live
        self.proof = None
        self.serial += 1
        shader = Path(__file__).with_name("Assembly.metal")
        self.proc = p = C.QProcess(self)
        p.setProcessEnvironment(C.QProcessEnvironment())
        p.readyReadStandardOutput.connect(lambda: self.received(p))
        p.errorOccurred.connect(lambda *_: self.failure() if p is self.proc else None)
        p.finished.connect(lambda *_: self.failure() if p is self.proc else None)
        if self.software:
            if name is not None or live or not replacement or not mesh_sha256:
                self.failure()
                return
            p.setProcessEnvironment(self.owner.private_environment())
            p.start(sys.executable, ["-IB", str(self.display), str(replacement), mesh_sha256])
        elif live:
            p.start(str(self.display), [str(shader), "--build"])
        elif mesh_sha256:
            path = replacement or data.FOLDER / (name + ".mesh")
            p.start(str(self.display), [str(shader), str(path), mesh_sha256])
        else:
            self.failure()
            return
        self.redraw()
        if live:
            self.worker = w = C.QProcess(self)
            w.setProcessEnvironment(self.owner.private_environment())
            w.readyReadStandardOutput.connect(lambda: self.stream(w))
            w.finished.connect(lambda code, status: self.end_build(w, code, status))
            w.errorOccurred.connect(lambda *_: self.abort() if w is self.worker else None)
            self.limit.start(120000)
            w.start(str(self.owner.worker_python), ["-IB", str(Path(__file__).with_name("rebuild.py")), name])

    @staticmethod
    def dispose(p):
        if p:
            p.closeWriteChannel()
            if p.state() != C.QProcess.NotRunning:
                p.kill()
                p.waitForFinished(950)
            p.deleteLater()

    def shutdown(self):
        self.settle.stop()
        self.deadline.stop()
        self.limit.stop()
        self.serial += 1
        worker, render = self.worker, self.proc
        self.worker = self.proc = None
        self.dispose(worker)
        self.dispose(render)
        self.sending = self.desired = None
        self.packet.clear()
        self.buffer.clear()
        self.ready = False

    def failure(self):
        self.shutdown()
        self.problem = True
        self.image = None
        self.update()
        self.failed.emit()

    def abort(self):
        self.start(self.name)
        self.built.emit(False)

    def stream(self, process):
        if self.worker is not process:
            return
        self.packet.extend(process.readAllStandardOutput().data())
        try:
            while True:
                n = self.packet.find(b"\n")
                if n < 0:
                    data.check(len(self.packet) < 18 * 1024 * 1024)
                    return
                line = self.packet[: n + 1]
                del self.packet[: n + 1]
                data.check(1 < n < 18 * 1024 * 1024 and self.proof is None)
                if line.startswith(b"="):
                    self.proof = json.loads(line[1:])
                    data.check(self.proof == self.expected)
                    continue
                data.check(line.startswith(b"+") and self.count < len(self.meta["bodies"]))
                raw = base64.b64decode(line[1:-1], validate=True)
                data.check(len(raw) >= 128 and (len(raw) - 32) % 96 == 0)
                self.count += 1
                data.check(self.proc.write(bytes(line)) == len(line))
                self.redraw(True)
        except (ValueError, KeyError, RuntimeError, TypeError):
            self.abort()

    def end_build(self, process, code, status):
        if self.worker is not process:
            return
        self.stream(process)
        if self.worker is not process:
            return
        self.limit.stop()
        if (
            code
            or status != C.QProcess.NormalExit
            or self.packet
            or self.proof != self.expected
            or self.count != len(self.meta["bodies"])
        ):
            self.abort()
            return
        self.worker = None
        process.deleteLater()
        self.redraw()

    def redraw(self, fast=False):
        if not self.proc or self.width() < 1 or self.height() < 1:
            return
        if fast:
            self.settle.start(120)
        else:
            self.settle.stop()
        if self.ready:
            self.ready = False
            self.pending_frame.emit()
        ratio = self.devicePixelRatioF()
        if not self.name and not fast:
            ratio = max(ratio, 2 / 1.24)
        lens = self.camera.pack(self.width(), self.height(), ratio, not fast)
        if self.software:
            # Keep the same projection. Cap work on the first frame and while dragging.
            w, h = lens[:2]
            scale = min(1.0, 2650 / max(w, h), math.sqrt((104_000 if fast else 540_000) / (w * h)))
            lens[:2] = [max(1, round(w * scale)), max(1, round(h * scale))]
        if self.edges:
            lens[21] |= 2
        self.desired = (self.serial, lens, self.count)
        self.send()

    def send(self):
        if self.proc and self.desired and not self.sending:
            self.sending, self.desired = self.desired, None
            encoded = json.dumps(self.sending[1], allow_nan=False).encode("ascii") + b"\n"
            self.deadline.start(14000)
            if self.proc.write(encoded) != len(encoded):
                self.failure()

    def received(self, p):
        if p is not self.proc or not self.sending:
            return
        serial, lens, n = self.sending
        width, height = lens[:2]
        self.buffer.extend(p.readAllStandardOutput().data())
        if len(self.buffer) < width * height * 4:
            return
        if len(self.buffer) != width * height * 4:
            self.failure()
            return
        self.deadline.stop()
        self.sending = None
        if serial == self.serial:
            self.ids = bytes(self.buffer[3::4])
            self.buffer[3::4] = b"\xff" * (width * height)
            self.image = G.QImage(self.buffer, width, height, width * 4, G.QImage.Format_RGBA8888).copy()
            self.ready = self.desired is None and not self.settle.isActive()
            self.update()
            self.frame.emit(n)
            if self.ready and self.worker is None and not self.finished and n == len(self.meta["bodies"]):
                self.finished = True
                self.built.emit(True)
        self.buffer.clear()
        self.send()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.redraw(True)

    def paintEvent(self, _):
        p = G.QPainter(self)
        try:
            if self.image:
                p.setRenderHint(G.QPainter.SmoothPixmapTransform)
                p.drawImage(self.rect(), self.image)
            else:
                p.fillRect(self.rect(), G.QColor("#f2f6fc"))
                p.setPen(G.QColor("#405272"))
                p.drawText(
                    self.rect(),
                    Qt.AlignCenter,
                    ("Assembly unavailable" if self.problem else "Opening assembly…")
                    if getattr(self, "name", None)
                    else ("Part view unavailable" if self.problem else "Opening the solid…"),
                )
        finally:
            p.end()

    def mousePressEvent(self, event):
        if self.image and event.button() in (Qt.LeftButton, Qt.RightButton, Qt.MiddleButton):
            self.setFocus()
            self.drag = (event.position(), event.position(), event.button())
            self.setCursor(Qt.ClosedHandCursor)

    def mouseMoveEvent(self, event):
        if self.drag is None:
            return
        first, last, button = self.drag
        delta = event.position() - last
        if last == first and (event.position() - first).manhattanLength() < 4:
            return
        self.drag = (first, event.position(), button)
        if button == Qt.LeftButton:
            self.camera.orbit(-delta.x() * 0.39, delta.y() * 0.42)
        else:
            self.camera.slide(delta.x(), delta.y(), self.width(), self.height())
        self.moved.emit()
        self.redraw(True)

    def mouseReleaseEvent(self, event):
        if not self.drag:
            return
        first, last, button = self.drag
        self.drag = None
        self.setCursor(Qt.OpenHandCursor)
        if self.image and first == last and button == Qt.LeftButton and self.ready and self.finished:
            x = int(event.position().x() * self.image.width() / self.width())
            y = int(event.position().y() * self.image.height() / self.height())
            if 0 <= x < self.image.width() and 0 <= y < self.image.height():
                self.picked.emit(self.ids[y * self.image.width() + x])
        else:
            self.redraw()

    def wheelEvent(self, event):
        if self.camera and self.image:
            self.camera.magnify(math.pow(1.00135, max(-1000, min(1000, event.angleDelta().y()))))
            self.redraw(True)
            event.accept()

    def keyPressEvent(self, event):
        key = event.key()
        camera = self.camera
        if not camera or event.modifiers() & (Qt.MetaModifier | Qt.ControlModifier | Qt.AltModifier):
            super().keyPressEvent(event)
            return
        moves = {Qt.Key_Left: (-10, 0), Qt.Key_Right: (10, 0), Qt.Key_Up: (0, 10), Qt.Key_Down: (0, -10)}
        if key in moves:
            camera.orbit(*moves[key])
        elif key == Qt.Key_Home:
            camera.home()
        elif key in (Qt.Key_Plus, Qt.Key_Equal, Qt.Key_Minus):
            camera.magnify(1 / 1.15 if key == Qt.Key_Minus else 1.15)
        else:
            super().keyPressEvent(event)
            return
        self.moved.emit()
        self.redraw(True)

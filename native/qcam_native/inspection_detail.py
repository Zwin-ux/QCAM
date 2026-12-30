"""Refine a settled Design view from its original triangles within a bounded crop."""
from dataclasses import dataclass
from math import sqrt
from threading import Event, Thread

from .part_viewport import _surface, _outlines, _finish, _face_tint
from .qt_compat import Qt, QtCore as C, QtGui as G

_MAX_SAMPLES = 1_600_000
_MARGIN = 8  # Geometry beyond the paint clip keeps mask borders out of view.


@dataclass
class Frame:
    image: G.QImage
    outlines: G.QPainterPath
    depths: object
    ids: object
    target: C.QRectF
    scale: float
    density: float
    palette: bytes | None
    faces: frozenset = frozenset()
    mask: G.QImage | None = None

    def sample(self, pos):
        x = int((pos.x()-self.target.x()) * self.density)
        y = int((pos.y()-self.target.y()) * self.density)
        if self.target.contains(pos) and x < self.image.width() and y < self.image.height():
            return y*self.image.width()+x
        return None

    def paint(self, painter, faces):
        painter.drawImage(self.target, self.image)
        if faces:
            if faces != self.faces:
                if self.palette is not None:
                    table = bytearray(256)
                    for face in faces:
                        table[face+1] = 1
                    pixels = self.palette.translate(table)
                else:
                    pixels = bytes(value in faces for value in self.ids)
                self.mask = _face_tint(pixels, self.image.width(), self.image.height(),
                                       max(1, round(2*self.density)))
                self.faces = faces
            painter.drawImage(self.target, self.mask)
        painter.save()
        painter.translate(self.target.topLeft())
        painter.scale(1/self.density, 1/self.density)
        pen = G.QPen(G.QColor("#52545a"), 1.)
        pen.setCosmetic(True)
        painter.strokePath(self.outlines, pen)
        painter.restore()


def _render(token, pose, mesh, projected, scale):
    """Do not access any widget from this worker. All projection inputs are snapshots."""
    def check():
        if token.is_set():
            raise InterruptedError

    _, _, (x, y, w, h), ratio, width, height, density = pose
    left, top = -_MARGIN, 42-_MARGIN
    x, y = (x-left)*density, (y-top)*density
    factor = ratio*density
    pts = []
    for i, (px, py, pz) in enumerate(projected):
        if not i % 512:
            check()
        pts.append((x + factor*px, y + factor*py, factor*pz))
    image, depths, ids = _surface(pts, mesh.triangles, width, height, mesh.owners,
                                  paints=[(207, 207, 211)], check=check)
    check()
    _finish(image, (x, y, w*density, h*density))
    outline = _outlines(pts, mesh.edges, depths, width, height, check=check)
    target = C.QRectF(left, top, width/density, height/density)
    check()
    palette = bytes(i+1 for i in ids) if len(mesh.spans) <= 255 else None
    return Frame(image, outline, depths, ids, target, scale*factor, density, palette)


class Refinement(C.QObject):
    """Keep the immediate projection available while one settled pose renders."""
    finished = C.Signal(object, object)

    def __init__(self, view):
        super().__init__(view)
        self.pose = self.job = self.front = self.ready = None
        self.timer = C.QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._start)
        self.finished.connect(self._receive, Qt.QueuedConnection)

    def _pose(self):
        v = self.parent()
        if (not v._free or not v._cache or v._preview or not v.isVisible() or v._mode != "model"
                or v.plane or v._scene or v._ghost or v._coverage or v.isolated or v.hidden):
            return None
        image = v._cache[0]
        target = v._target(image)
        ratio = target.width()/image.width()
        w, h = v.width()+2*_MARGIN, v.height()-84+2*_MARGIN
        if w < 32 or h < 32:
            return None
        density = min(max(1.5, v.devicePixelRatioF()), sqrt(_MAX_SAMPLES/(w*h)))
        # Leave at least three spare samples on every side after rounding.
        if density < .5 or ratio*density <= 1.3:
            return None
        return (v.generation, v._rotation, target.getRect(), ratio, int(w*density), int(h*density), density)

    def reset(self):
        self.timer.stop()
        if self.job is not None:
            self.job.set()
        self.pose = self.front = self.ready = None

    def visible_frame(self):
        return self.front if self.front and self.pose == self._pose() else None

    def for_paint(self):
        pose = self._pose()
        if pose != self.pose:
            self.reset()
            self.pose = pose
            if pose is not None:
                self.timer.start(100)
        if self.ready is not None and not self.parent()._drag:
            # Switch display, picking, selection and depth on the same paint.
            self.front, self.ready = self.ready, None
        return self.front

    def _start(self):
        if self.pose is None or self.pose != self._pose():
            self.reset()
            return
        if self.job is not None or self.parent()._drag:
            self.timer.start(75)
            return
        token = self.job = Event()
        send = self.finished
        v = self.parent()
        request = self.pose, v._mesh, v._projected, v._scale

        def work():
            frame = None
            try:
                frame = _render(token, *request)
            except (InterruptedError, MemoryError):
                pass
            finally:
                try:
                    send.emit(token, frame)
                except RuntimeError:
                    pass  # The owner closed before the reply.

        try:
            Thread(target=work, name="QCAM inspection detail", daemon=True).start()
        except RuntimeError:
            self.job = None

    def _receive(self, token, frame):
        if token is not self.job:
            return
        self.job = None
        if token.is_set():
            return
        if self.pose != self._pose():
            self.reset()
        elif frame is not None:
            self.ready = frame
            self.parent().update()

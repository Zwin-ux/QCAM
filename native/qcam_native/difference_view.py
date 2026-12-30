"""Read-only local inspection of verified directional STEP differences."""
from itertools import product
from math import floor, log10

from qcam_core import solid_difference

from .camera_controls import camera_strip, sync_projection
from .design import MUTED, PLATE, PROJECTIONS
from .instruments import axis_triad, projection_key
from .orbit_view import VIEWS, _basis, _dot
from .part_viewport import _outlines, _project, _surface
from .qt_compat import Qt, QtCore as C, QtGui as G, QtWidgets as W
from .setup_widgets import ContextLabel, action, box, label, rule
from .studio import drafting_surface

Point, Rect, Color = C.QPointF, C.QRectF, G.QColor
_ANGLES = dict(zip(PROJECTIONS, (VIEWS[key] for key in ("Isometric", "Top", "Front", "Right"))))
_DIRECTIONS = ("#006d64", "#a24824")
_MODELS = ("#677487", "#526c91")
_CHANGE_PAINTS = ((23, 167, 151), (224, 116, 61))
_MODEL_PAINTS = ((164, 173, 184), (140, 163, 192))
_ZERO = (0., 0., 0.)


def _quantity(value, *, signed=False):
    if value == 0.:
        return "0 mm³"
    sign = "+" if signed else ""
    spec = f"{sign},.3f" if 0.01 <= abs(value) < 1e6 else f"{sign}.5g"
    return f"{value:{spec}} mm³".replace("-", "−")


def _bounds_corners(bounds):
    return tuple(product(*zip(bounds[:3], bounds[3:])))


def _move(points, offset):
    if offset == _ZERO:
        return points
    dx, dy, dz = offset
    return tuple((x + dx, y + dy, z + dz) for x, y, z in points)


def _caption(field, text, full=None):
    field.setText(text)
    field.setAccessibleName(full or text)
    field.setToolTip(full or text)


def _raster_checkpoint():
    # Opt in to offscreen segment cropping in the shared depth-tested outline raster.
    pass


def _hatch(painter, area, step):
    path = G.QPainterPath()
    for x in range(-int(area.height()), int(area.width()) + 1, step):
        path.moveTo(area.x() + x, area.bottom())
        path.lineTo(area.x() + x + area.height(), area.top())
    painter.strokePath(path, G.QPen(Color(119, 48, 29, 159), 1.))


class _Swatch(W.QWidget):
    def __init__(self, ink, *, hatched=False):
        super().__init__()
        self.ink, self.hatched = Color(ink), hatched
        self.setFixedSize(12, 12)

    def paintEvent(self, event):
        painter = G.QPainter(self)
        try:
            painter.setRenderHint(G.QPainter.Antialiasing)
            painter.setPen(Qt.NoPen)
            painter.setBrush(self.ink)
            area = Rect(self.rect()).adjusted(.5, .5, -.5, -.5)
            painter.drawRoundedRect(area, 2, 2)
            if self.hatched:
                painter.setClipRect(area.adjusted(1, 1, -1, -1))
                painter.fillRect(area, Color("#f4bb92"))
                _hatch(painter, area, 5)
        finally:
            painter.end()


class _DifferenceCanvas(W.QWidget):
    """Depth-test change surfaces together, above the translucent STEP context."""
    changed = C.Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("canvas")
        self.setMinimumSize(300, 240)
        self.setSizePolicy(W.QSizePolicy.Expanding, W.QSizePolicy.Expanding)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName("STEP material changes in 3D")
        self.setAccessibleDescription(
            "Drag or use arrow keys to orbit. Shift-drag or Shift-arrow to pan. "
            "Scroll or use plus and minus to zoom. 1–4 select the projection. "
            "F frames the selected region. Home fits both models.")
        self.setToolTip(self.accessibleDescription())
        self.clear()

    def clear(self):
        self.layer = "changes"
        self._models = self._corners = self._changes = ()
        self._drag = self._selected = None
        self.angles = _ANGLES["Iso"]
        self.unsetCursor()
        self.fit_all()

    def bind(self, before, after, result):
        views = (_project(before.mesh), _project(after.mesh))
        self._models = tuple((_move(mesh.xyz, shift), mesh.triangles, mesh.edges)
                             for mesh, shift in zip(views, (_ZERO, result.offset)))
        self._corners = tuple(_move(_bounds_corners(mesh.bounds), shift)
                              for mesh, shift in zip(views, (_ZERO, result.offset)))
        self._changes = tuple(
            (i, region.bounds_mm, tuple(zip(*[iter(region.vertices)]*3)), region.triangles)
            for i, regions in enumerate((result.added, result.removed)) for region in regions)
        self.setCursor(Qt.OpenHandCursor)
        self.fit_all()

    def _invalidate(self):
        self._cache = None
        self.update()

    def show_layer(self, layer):
        if layer != self.layer:
            self.layer = layer
            self._invalidate()

    def select(self, index):
        self._selected = index
        if self._frame is not None:
            if index is None:
                self.fit_all()
            else:
                self.frame_region()
        else:
            self._invalidate()

    def fit_all(self):
        self._frame = None
        self._pan, self._zoom = Point(), 1.
        self._invalidate()

    def frame_region(self):
        if self._selected is not None:
            self._frame = _bounds_corners(self._changes[self._selected][1])
            self._pan, self._zoom = Point(), 1.
            self._invalidate()

    def orient(self, name):
        if not self._models:
            return
        if name == "Fit":
            self.fit_all()
            return
        self.angles = _ANGLES[name]
        self._invalidate()
        self.changed.emit()

    def _rotate(self, delta_x, delta_y):
        yaw, pitch = self.angles
        self.angles = ((yaw + delta_x) % 360., max(-90., min(90., pitch + delta_y)))
        self._invalidate()
        self.changed.emit()

    def _zoom_at(self, steps, position):
        previous = self._zoom
        self._zoom = max(.25, min(16., previous * 1.16**max(-8., min(8., steps))))
        anchor = position - Rect(self.rect()).center()
        self._pan = anchor + (self._pan - anchor) * (self._zoom / previous)
        self._invalidate()

    def resizeEvent(self, event):
        self._invalidate()
        return super().resizeEvent(event)

    def focusInEvent(self, event):
        self.update()
        return super().focusInEvent(event)

    def focusOutEvent(self, event):
        self.update()
        return super().focusOutEvent(event)

    def keyPressEvent(self, event):
        key, mods = event.key(), event.modifiers()
        name = projection_key(event)
        if not self._models:
            return super().keyPressEvent(event)
        if name is not None:
            self.orient(name)
        elif mods == Qt.NoModifier and key == Qt.Key_Home:
            self.fit_all()
        elif mods == Qt.NoModifier and key == Qt.Key_F:
            self.frame_region()
        elif mods in (Qt.NoModifier, Qt.ShiftModifier) and key in (
                Qt.Key_Left, Qt.Key_Right, Qt.Key_Up, Qt.Key_Down):
            dx = (key == Qt.Key_Right) - (key == Qt.Key_Left)
            dy = (key == Qt.Key_Down) - (key == Qt.Key_Up)
            if mods == Qt.ShiftModifier:
                self._pan += Point(dx*20, dy*20)
                self._invalidate()
            else:
                self._rotate(-dx*12, dy*12)
        elif mods in (Qt.NoModifier, Qt.KeypadModifier, Qt.ShiftModifier) and key in (
                Qt.Key_Plus, Qt.Key_Equal, Qt.Key_Minus):
            self._zoom_at(-1 if key == Qt.Key_Minus else 1, Rect(self.rect()).center())
        else:
            return super().keyPressEvent(event)
        event.accept()

    def wheelEvent(self, event):
        if not self._models:
            return super().wheelEvent(event)
        steps = event.pixelDelta().y()/40 if event.pixelDelta().y() else event.angleDelta().y()/120
        self._zoom_at(steps, event.position())
        event.accept()

    def mousePressEvent(self, event):
        if (not self._models
                or event.button() not in (Qt.LeftButton, Qt.MiddleButton, Qt.RightButton)):
            return super().mousePressEvent(event)
        pan = event.button() != Qt.LeftButton or bool(event.modifiers() & Qt.ShiftModifier)
        self.setFocus(Qt.MouseFocusReason)
        self.setCursor(Qt.ClosedHandCursor)
        self._drag = event.position(), pan
        event.accept()

    def mouseMoveEvent(self, event):
        if self._drag is None:
            return super().mouseMoveEvent(event)
        position, pan = self._drag
        delta = event.position() - position
        self._drag = event.position(), pan
        if pan:
            self._pan += delta
            self._invalidate()
        else:
            self._rotate(-delta.x()*.47, delta.y()*.47)
        event.accept()

    def mouseReleaseEvent(self, event):
        if self._drag is None:
            return super().mouseReleaseEvent(event)
        self._drag = None
        self.setCursor(Qt.OpenHandCursor)
        self._invalidate()
        event.accept()

    def _projection(self, area, ratio):
        right, down, eye = _basis(*self.angles)
        bounds = self._frame or self._corners[0] + self._corners[1]
        origin = tuple((min(axis) + max(axis))/2 for axis in zip(*bounds))
        corners = [tuple(a-b for a, b in zip(pt, origin)) for pt in bounds]
        u, v = (tuple(_dot(axis, pt) for pt in corners) for axis in (right, down))
        fill = .70 if self._frame is not None else .84
        scale = self._zoom * min(area.width()*fill / max(max(u)-min(u), 1e-9),
                                 (area.height()-36.)*fill / max(max(v)-min(v), 1e-9))
        center = (area.center() - area.topLeft() + self._pan) * ratio
        factor = scale * ratio
        x_mid = center.x() - (min(u)+max(u))*factor/2
        y_mid = center.y() - (min(v)+max(v))*factor/2

        def project(points):
            return [
                (x_mid + _dot(right, pt)*factor, y_mid + _dot(down, pt)*factor, _dot(eye, pt)*factor)
                for pt in ((x-origin[0], y-origin[1], z-origin[2]) for x, y, z in points)
            ]

        return project, scale

    def _render(self, area):
        # Keep work bounded on Retina displays and use a smaller raster while dragging.
        limit = 480 if self._drag is not None else 1050
        ratio = min(1.3, limit / max(area.width(), area.height()))
        width, height = round(area.width()*ratio), round(area.height()*ratio)
        project, scale = self._projection(area, ratio)
        image = G.QImage(width, height, G.QImage.Format_ARGB32_Premultiplied)
        image.fill(Qt.transparent)
        painter = G.QPainter(image)
        try:
            painter.setRenderHint(G.QPainter.Antialiasing)
            solo = {"before": 0, "after": 1}.get(self.layer)
            for i, (vertices, triangles, edges) in enumerate(self._models):
                if solo is not None and solo != i:
                    continue
                xyz = project(vertices)
                context, depths, _ = _surface(xyz, triangles, width, height, (),
                                                paints=[_MODEL_PAINTS[i]], check=_raster_checkpoint)
                painter.setOpacity(1. if solo is not None else (.36, .48)[i])
                painter.drawImage(0, 0, context)
                painter.setOpacity(.9 if solo is not None else (.53, .68)[i])
                lines = _outlines(xyz, edges, depths, width, height, check=_raster_checkpoint)
                pen = G.QPen(Color(_MODELS[i]), 1.*ratio)
                if i == 0 and solo is None:
                    pen.setStyle(Qt.DashLine)
                painter.strokePath(lines, pen)
            if self.layer != "changes":
                return image, scale
            painter.setOpacity(1.)
            changes = self._changes if self._selected is None else (self._changes[self._selected],)
            points, triangles, owners = [], [], []
            for direction, _, vertices, indices in changes:
                start = len(points)
                points.extend(project(vertices))
                triangles.extend(idx + start for idx in indices)
                owners.extend([-2-direction]*(len(indices)//3))
            if triangles:
                identities = bytearray(width*height)
                rendered, _, _ = _surface(points, triangles, width, height, owners, identities,
                                           paints=_CHANGE_PAINTS, check=_raster_checkpoint)
                painter.drawImage(0, 0, rendered)
                if 2 in identities:
                    self._pattern(painter, identities, width, height, ratio)
        finally:
            painter.end()
        return image, scale

    @staticmethod
    def _pattern(painter, identities, width, height, ratio):
        mask = G.QImage(bytes(identities), width, height, width, G.QImage.Format_Indexed8)
        mask.setColorTable([0, 0, 0xffffffff])
        hatch = G.QImage(width, height, G.QImage.Format_ARGB32_Premultiplied)
        hatch.fill(Qt.transparent)
        stripe = G.QPainter(hatch)
        try:
            stripe.setRenderHint(G.QPainter.Antialiasing)
            _hatch(stripe, Rect(hatch.rect()), max(4, round(8*ratio)))
            stripe.setCompositionMode(G.QPainter.CompositionMode_DestinationIn)
            stripe.drawImage(0, 0, mask)
        finally:
            stripe.end()
        painter.drawImage(0, 0, hatch)

    def _scale_bar(self, painter, area, scale):
        step = 86./scale
        decade = 10**floor(log10(step))
        length = max(n*decade for n in (.5, 1., 2., 5.) if n*decade <= step)
        bar = length*scale
        x, y = area.right()-20., area.bottom()-21.
        painter.setPen(G.QPen(Color(MUTED), 1.))
        painter.drawLine(Point(x-bar, y), Point(x, y))
        for edge in (x-bar, x):
            painter.drawLine(Point(edge, y-3), Point(edge, y+3))
        painter.drawText(Rect(x-bar/2-56, y-21, 112, 17), Qt.AlignCenter, f"{length:.5g} mm")

    def paintEvent(self, event):
        painter = G.QPainter(self)
        try:
            area = Rect(self.rect())
            drafting_surface(painter, area)
            painter.setRenderHints(G.QPainter.Antialiasing | G.QPainter.SmoothPixmapTransform)
            if self._models:
                if self._cache is None:
                    self._cache = self._render(area)
                image, scale = self._cache
                painter.drawImage(area, image)
                right, down, _ = _basis(*self.angles)
                axis_triad(painter, Point(40., area.bottom()-34.), right, down, length=22)
                self._scale_bar(painter, area, scale)
            else:
                painter.setPen(Color(MUTED))
                painter.drawText(area, Qt.AlignCenter, "Verified comparison appears here")
            if self.hasFocus():
                painter.setPen(G.QPen(Color(PLATE.focus), 2.))
                painter.setBrush(Qt.NoBrush)
                painter.drawRect(area.adjusted(1, 1, -1, -1))
        finally:
            painter.end()


class DifferenceView(W.QWidget):
    """A before/after pair in before coordinates, independent of either workspace."""
    def __init__(self, parent=None, *, added_label="Added", removed_label="Removed",
                 before_label="Before", after_label="After"):
        super().__init__(parent)
        self.setMinimumSize(620, 345)
        self._direction_labels = added_label, removed_label
        self._body_labels = before_label, after_label
        self._entries = ()
        self.result = None
        row = box(self, horizontal=True, spacing=10)
        stage = W.QWidget()
        stage_layout = box(stage, spacing=6)
        camera_row = box(horizontal=True)
        self.canvas = _DifferenceCanvas(self)
        self.cameras = camera_strip(camera_row, self.canvas.orient,
                                    fit_tip="Fit both STEP models (Home)", style="line")
        self.frame_button = action("Frame", self.canvas.frame_region, "line",
                                   "Frame the selected region’s measured bounds (F)")
        camera_row.addWidget(self.frame_button)
        camera_row.addStretch()
        stage_layout.addLayout(camera_row)
        stage_layout.addWidget(self.canvas, 1)
        legend = box(horizontal=True, spacing=5)
        self.layers = {}
        first, second = self._body_labels
        for mode, caption, title in (
                ("changes", "Changes", "Show change regions"),
                ("before", first, f"Show {first} alone"),
                ("after", second, f"Show {second} alone"),
                ("overlay", "Overlay", f"Overlay {first} and {second}")):
            button = self.layers[mode] = action(caption, lambda key=mode: self._show_layer(key), "line", title)
            button.setCheckable(True)
            legend.addWidget(button)
        self.legend = ContextLabel("", "muted", Qt.ElideRight)
        self.legend.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        legend.addWidget(self.legend, 1)
        stage_layout.addLayout(legend)
        row.addWidget(stage, 1)
        row.addWidget(self._inspector())
        self.canvas.changed.connect(self._sync_camera)
        controls = (self.regions, self.canvas, *self.cameras.values(),
                    self.frame_button, *self.layers.values(), self.faces)
        for first, second in zip(controls, controls[1:]):
            self.setTabOrder(first, second)
        self.clear()

    def _inspector(self):
        panel = self.detail = W.QFrame()
        panel.setObjectName("differenceDetail")
        panel.setStyleSheet("QFrame#differenceDetail{background:#f7f8fa;border:1px solid #d8dde5;"
                            "border-radius:5px}")
        panel.setFixedWidth(244)
        col = box(panel, margins=(12, 9, 12, 9), spacing=4)
        self._totals = []
        for i, (title, color) in enumerate(zip(self._direction_labels, _DIRECTIONS)):
            metric = box(spacing=1)
            line = box(horizontal=True, spacing=7)
            line.addWidget(_Swatch(color, hatched=i == 1))
            line.addWidget(label(title, "heading"))
            line.addStretch()
            metric.addLayout(line)
            amount = ContextLabel("", "big", Qt.ElideRight)
            amount.setMinimumHeight(25)
            metric.addWidget(amount)
            col.addLayout(metric)
            self._totals.append(amount)
        col.addWidget(rule())
        title = label("Change region", "heading")
        self.regions = W.QComboBox()
        self.regions.setSizeAdjustPolicy(W.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.regions.setMinimumContentsLength(10)
        self.regions.setAccessibleName("Change region")
        self.regions.currentIndexChanged.connect(self._select)
        title.setBuddy(self.regions)
        col.addWidget(title)
        col.addWidget(self.regions)
        self._summary = label("", "muted", True)
        col.addWidget(self._summary)
        self._bounds = W.QWidget()
        bounds = box(self._bounds, spacing=3)
        bounds.addWidget(label("Bounds in model axes · mm", "muted"))
        self._limits = tuple(ContextLabel("", "", Qt.ElideRight) for _ in "XYZ")
        for field in self._limits:
            field.setMinimumHeight(17)
            bounds.addWidget(field)
        col.addWidget(self._bounds)
        self._face_label = label(" / ".join(self._body_labels) + " faces", "muted")
        col.addWidget(self._face_label)
        self.faces = W.QPlainTextEdit()
        self.faces.setReadOnly(True)
        self.faces.setTabChangesFocus(True)
        self.faces.setAccessibleName("Local face IDs by source model")
        self.faces.setMinimumHeight(48)
        col.addWidget(self.faces, 1)
        self._spare = W.QWidget()
        col.addWidget(self._spare, 1)
        return panel

    def resizeEvent(self, event):
        self.detail.setFixedWidth(286 if self.width() >= 1030 else 244)
        return super().resizeEvent(event)

    def clear(self):
        self.result, self._entries = None, ()
        self.canvas.clear()
        with C.QSignalBlocker(self.regions):
            self.regions.clear()
            self.regions.addItem("All")
        self.regions.setEnabled(False)
        for amount in self._totals:
            _caption(amount, "—")
        for button in self.cameras.values():
            button.setEnabled(False)
        self._sync_camera()
        self._select(0)

    def set_result(self, before, after, result):
        self.clear()
        if (type(result) is not solid_difference.Result
                or not solid_difference.matches(before, after, result, offset=result.offset)):
            raise ValueError("The measurement does not match these STEP models.")
        self.canvas.bind(before, after, result)
        self.result = result
        self._entries = tuple(
            (f"{direction} {number}", component)
            for direction, group in zip(self._direction_labels, (result.added, result.removed))
            for number, component in enumerate(group, 1))
        with C.QSignalBlocker(self.regions):
            for caption, _ in self._entries:
                self.regions.addItem(caption)
            self.regions.setCurrentIndex(0)
        for direction, amount, value in zip(self._direction_labels, self._totals,
                                             (result.added_mm3, result.removed_mm3)):
            _caption(amount, _quantity(value), f"{direction} {value!r} mm³")
        for button in self.cameras.values():
            button.setEnabled(True)
        self.regions.setEnabled(bool(self._entries))
        self._select(0)

    def _show_layer(self, key):
        """Only change the drawing. Keep the measured placement, selection and camera."""
        ready = self.result is not None
        current = key if ready else "changes"
        for name, control in self.layers.items():
            control.setEnabled(ready)
            control.setChecked(name == current)
        first, second = self._body_labels
        note = {
            "changes": f"Context    ╍  {first}     ━  {second}",
            "overlay": f"Translucent    ╍  {first}     ━  {second}",
            "before": f"{first} only  ·  Regions hidden",
            "after": f"{second} only  ·  Regions hidden",
        }[current]
        _caption(self.legend, note if ready else "")
        self.canvas.setAccessibleName(self.layers[current].accessibleName() if ready else "STEP comparison")
        self.canvas.show_layer(current)

    def _sync_camera(self):
        sync_projection(self.cameras, _ANGLES, *self.canvas.angles)

    def _select(self, index):
        self._show_layer("changes")
        selected = 0 < index <= len(self._entries)
        self.canvas.select(index-1 if selected else None)
        self.frame_button.setEnabled(selected)
        self._bounds.setVisible(selected)
        self._face_label.setVisible(selected)
        self.faces.setVisible(selected)
        self._spare.setVisible(not selected)
        if selected:
            caption, region = self._entries[index-1]
            summary = f"{caption} · {_quantity(region.volume_mm3)}"
            exact = f"{caption} · {region.volume_mm3!r} mm³"
            if not region.vertices:
                summary += "\nHighlight unavailable"
                exact += ". Highlight unavailable."
            _caption(self._summary, summary, exact)
            for i, (axis, field) in enumerate(zip("XYZ", self._limits)):
                low, high = region.bounds_mm[i], region.bounds_mm[i+3]
                _caption(field, f"{axis}     {low:.7g}  to  {high:.7g}", f"{axis} {low!r} to {high!r} mm")
            self.faces.setPlainText("\n".join(
                f"{name} · " + (", ".join(f"F{i+1}" for i in faces) if faces else "Unavailable")
                for name, faces in zip(self._body_labels, (region.before_faces, region.after_faces))))
        else:
            self.faces.clear()
            for field in self._limits:
                _caption(field, "")
            count = len(self._entries)
            if count:
                missing = sum(not piece.vertices for _, piece in self._entries)
                summary = f"{count} separate region{'s' if count != 1 else ''}."
                summary += f"\nHighlight unavailable for {missing}." if missing else ""
            else:
                summary = "No material difference." if self.result is not None else ""
            _caption(self._summary, summary)

"""A source-frame inspection of the measured vise assembly."""
from .fixture_view import (_display_mesh, _corners, _extent,
                           Point, Color, PART, FIXTURE, SHARED, MUTED)
from .mill_scene import AssemblyView
from .qt_compat import Qt, QtCore as C, QtGui as G


class ViseView(AssemblyView):

    def __init__(self):
        super().__init__()
        self.geometry_key = None
        self._fit.setToolTip("Fit visible solids (Home)")
        self._fit.setAccessibleName(self._fit.toolTip())
        self._xray.setToolTip("Reveal the measured pair through the assembly (X)")
        self._xray.setAccessibleName(self._xray.toolTip())
        self.setAccessibleName("Carvera Air vise in STEP coordinates")
        self.setMinimumSize(290, 200)
        self._isolate = False

    def bind_pose(self, state):
        if self.geometry_key == state.offsets:
            return
        self.bodies = tuple(_display_mesh(m.data()) for m in state.display[0])
        self.part = self.bodies[0]
        self.geometry_key = state.offsets
        self.box_by_number = {i: _corners(body.bounds) for i, body in enumerate(self.bodies, 1)}
        self._fit.show()
        self._xray.show()
        self.setCursor(Qt.OpenHandCursor)
        self.fit()

    def select(self, active, numbers, row, detail, isolate):
        self.active = active
        self.result = row
        self.numbers = numbers
        self._closest = detail.points if detail else ()
        self.common = _display_mesh(detail.common.data()) if detail and detail.common else None
        self._shared = self.common.xyz if self.common else ()
        self._focus.setVisible(bool(self._shared or self._closest))
        recenter = self._pivot or self._isolate or isolate
        self._isolate = isolate
        self.visible = (numbers or active) if isolate else tuple(self.box_by_number)
        self.boxes = tuple(self.box_by_number[n] for n in self.visible)
        self.scene = _extent(pt for box in self.boxes for pt in box)
        if recenter:
            self._pivot = None
            self._pan, self._zoom = Point(), 1.
        self.setAccessibleDescription("Solids " + " and ".join(map(str, numbers or active))
                                      + (", " + row.kind if row else "") + ". Drag to orbit.")
        self._refresh()

    def _raster(self):
        project, width, height = self._projection()
        palette = [0]
        for number in self.box_by_number:
            if number in self.active:
                tint = Color(26, 163, 144, 163)
            elif number in self.numbers:
                tint = Color(66, 121, 216, 167)
            elif number == 1:
                tint = Color(135, 156, 181, 85)
            elif number in (8, 9, 16, 17):
                tint = Color(159, 126, 73, 104)
            else:
                tint = Color(101, 127, 164, 101)
            palette.append(tint.rgba())
        return self.render_pose(project,width,height,palette)

    def _wire(self, p):
        for number, box in zip(self.visible, self.boxes):
            ink = PART if number in self.active else FIXTURE if number in self.numbers else "#8f9db2"
            self._draw_box(p, box, ink)

    def _markers(self, p):
        if self._closest:
            super()._markers(p)
        elif self._shared and self._xray.isChecked():
            shape = G.QPolygonF([self._point(pt) for pt in self._shared]).boundingRect()
            if max(shape.width(), shape.height()) < 24:
                p.setPen(G.QPen(Color(SHARED), 1.5))
                p.drawEllipse(shape.center(), 15., 15.)

    def _labels(self, p):
        text = "  ×  ".join(f"#{n}" for n in self.numbers) or "Leaf selected"
        p.setPen(Color("#173659"))
        p.drawText(C.QRectF(13, 4, max(1, self.width()-204), 36),
                   Qt.AlignVCenter | Qt.AlignLeft, text)
        if self._press is not None and self._cache is None:
            detail = "Orbit preview   ·   solid bounds"
        elif self._shared and self._xray.isChecked():
            detail = "Red   ·   measured shared region"
        elif self._closest:
            detail = "Closest points   ·   source frame"
        else:
            detail = "Drag to orbit   ·   scroll to zoom"
        p.setPen(Color(MUTED))
        p.drawText(C.QRectF(13, self.height()-39, self.width()-26, 30),
                   Qt.AlignVCenter | Qt.AlignLeft, detail)

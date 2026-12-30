"""Read-only sections from the same STEP solids used by the comparison."""

import math

from PySide6 import QtCore as C, QtGui as G, QtWidgets as W
from PySide6.QtCore import Qt

from studio import design_inspection, seat_readings as readings
from studio.seat_control import StationBar
from studio.controls import BLUE, BORDER, INK, MUTED, Selector, button, label, row, rule


Rect = C.QRectF
Point = C.QPointF
_LIGHT = "#f7f9fd"
_AMBER = "#995113"


def _ticks(low, high, count):
    raw = (high - low) / max(1, count)
    exp = 10 ** math.floor(math.log10(raw))
    step = next(m * exp for m in (1, 2, 5, 10) if m * exp >= raw)
    for k in range(math.ceil(low / step), math.floor(high / step) + 1):
        yield k * step


def _ink(p, color, size=1, style=Qt.SolidLine):
    p.setPen(G.QPen(G.QColor(color), size, style))


def _path(data, pt, box):
    # Clip in model space before Qt receives coordinates. A close-up can
    # otherwise project remote features beyond the raster engine's limits.
    path = G.QPainterPath()
    path.setFillRule(Qt.WindingFill)
    left, low, right, high = box
    for z0, z1, xs in data["bands"]:
        a, b = max(low, z0), min(high, z1)
        if b <= a:
            continue
        for x, y in zip(xs[::2], xs[1::2]):
            lo, hi = max(x, left), min(y, right)
            if hi > lo:
                path.addRect(Rect(pt(lo, b), pt(hi, a)))
    return path.simplified()


class Section(W.QWidget):
    resized = C.Signal()
    picked = C.Signal(float)

    def __init__(self, side):
        super().__init__()
        self.side = side
        self.pair = self.peer = self.station = None
        self.can_pick = False
        self.setObjectName("seatSection" + side.capitalize())
        self.setMinimumHeight(172)
        self.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Expanding)
        self.setAccessibleName(readings.TITLES[side] + " seat section")

    def display(self, pair, cuts, bounds):
        self.pair, self.cuts, self.bounds = pair, cuts, bounds
        self.setAccessibleDescription(
            readings.details(self.side, getattr(pair, self.side), cuts[self.side], pair)
        )
        self.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.peer is not None:
            self.peer.update()
        self.resized.emit()

    def plot(self):
        """Use the smaller drawable rectangle on both sides, including after wrapping."""
        width, height = self.width(), self.height()
        if self.peer is not None and self.cuts.get(self.peer.side):
            width = min(width, self.peer.width())
            height = min(height, self.peer.height())
        box = Rect(
            65 + (self.width() - width) / 2, 22 + (self.height() - height) / 2, width - 83, height - 53
        )
        u0, z0, u1, z1 = self.bounds
        scale = min(box.width() / (u1 - u0), box.height() / (z1 - z0))
        return box, scale

    def guide_x(self, u):
        """Map a signed model coordinate to the visible graph, without clamping."""
        if u is None or self.pair is None or not self.cuts.get(self.side):
            return None
        box, scale = self.plot()
        x = box.center().x() + (u - (self.bounds[0] + self.bounds[2]) / 2) * scale
        if scale > 0 and box.left() <= x <= box.right():
            return x
        return None

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self.can_pick and self.pair and self.cuts[self.side]:
            box, scale = self.plot()
            if scale > 0 and box.contains(event.position()):
                u = (self.bounds[0] + self.bounds[2]) / 2 + (event.position().x() - box.center().x()) / scale
                self.picked.emit(u)
                event.accept()
                return
        super().mousePressEvent(event)

    def markers(self):
        if not self.pair or self.whole or not self.cuts.get(self.side):
            return None
        sample = readings.witness(getattr(self.pair, self.side), self.pair.center, self.pair.direction)
        if sample and (sample[2] - sample[1]) * self.plot()[1] >= 11:
            return sample
        return None

    def paintEvent(self, event):
        if not self.pair:
            return
        p = G.QPainter(self)
        try:
            p.setRenderHint(G.QPainter.Antialiasing)
            p.fillRect(self.rect(), G.QColor(_LIGHT))
            if not self.cuts[self.side]:
                _ink(p, MUTED)
                p.drawText(self.rect(), Qt.AlignCenter, "Section unavailable")
                return
            self.draw(p)
        finally:
            p.end()

    def draw(self, p):
        font = p.font()
        font.setPixelSize(12)
        font.setWeight(G.QFont.Medium)
        p.setFont(font)
        metrics = p.fontMetrics()
        u0, z0, u1, z1 = self.bounds
        width, height = self.width(), self.height()
        box, scale = self.plot()
        if box.width() < 24 or box.height() < 24:
            return
        midu, midz = (u0 + u1) / 2, (z0 + z1) / 2
        cx, cy = box.center().x(), box.center().y()

        def pt(u, z):
            return Point(cx + (u - midu) * scale, cy - (z - midz) * scale)

        du, dz = box.width() / (2 * scale), box.height() / (2 * scale)
        left, right, low, high = midu - du, midu + du, midz - dz, midz + dz
        p.fillRect(box, G.QColor("white"))
        # Keep the same model scale and zero on A and B. Reserve the left
        # margin for Z and the lower margin for signed distance U.
        _ink(p, MUTED)
        p.drawText(Rect(6, 1, 53, 18), Qt.AlignRight | Qt.AlignVCenter, "Z   mm")
        p.drawText(Rect(0, box.bottom() + 7, 59, 18), Qt.AlignRight | Qt.AlignVCenter, "U   mm")
        for u in _ticks(left, right, int(box.width() / 78)):
            x = pt(u, low).x()
            _ink(p, "#e9edf5")
            p.drawLine(Point(x, box.top()), Point(x, box.bottom()))
            t = readings.number(u)
            span = metrics.horizontalAdvance(t) + 3
            _ink(p, MUTED)
            p.drawText(
                Rect(min(width - span - 2, max(61, x - span / 2)), box.bottom() + 7, span, 18),
                Qt.AlignCenter,
                t,
            )
        entry = getattr(self.pair, self.side)
        nominal = entry["nominal"]
        levels = [nominal["floor_z_mm"], nominal["mouth_z_mm"]]
        shown = []
        for z in levels + list(_ticks(low, high, int(box.height() / 39))):
            y = pt(left, z).y()
            if any(abs(y - v) < 19 for v in shown):
                continue
            shown.append(y)
            _ink(p, "#d8e2ff" if z in levels else "#e9edf5")
            p.drawLine(Point(box.left(), y), Point(box.right(), y))
            _ink(p, BLUE if z in levels else MUTED)
            t = readings.number(z)
            if metrics.horizontalAdvance(t) > 53:
                t = format(z, ".5g")
            p.drawText(Rect(1, y - 9, 57, 18), Qt.AlignRight | Qt.AlignVCenter, t)
        p.save()
        p.setClipRect(box)
        pad = 5 / scale
        model_box = (left - pad, low - pad, right + pad, high + pad)
        shape = _path(self.cuts[self.side], pt, model_box)
        p.fillPath(shape, G.QColor("#e1e8f3"))
        p.save()
        p.setClipPath(shape, Qt.IntersectClip)
        _ink(p, "#b5c2d6", 0.85)
        for x in range(-height, width, 10):
            p.drawLine(Point(x, height), Point(x + height, 0))
        p.restore()
        other = self.cuts.get("after" if self.side == "before" else "before")
        if other:
            delta = shape.subtracted(_path(other, pt, model_box))
            old = self.side == "before"
            p.fillPath(delta, G.QColor("#ffd596" if old else "#a9c5ff"))
            _ink(p, _AMBER if old else BLUE, 1.5)
            p.drawPath(delta)
        _ink(p, INK, 1.45)
        p.drawPath(shape)
        if left <= 0 <= right:
            _ink(p, MUTED, 1.2, Qt.DashDotLine)
            p.drawLine(pt(0, low), pt(0, high))
        x = self.guide_x(self.station)
        if x is not None:
            top, foot = Point(x, box.top()), Point(x, box.bottom())
            _ink(p, "white", 3.6)
            p.drawLine(top, foot)
            _ink(p, INK, 1.3, Qt.DashLine)
            p.drawLine(top, foot)
            p.setPen(Qt.NoPen)
            p.setBrush(G.QColor(INK))
            p.drawPolygon(G.QPolygonF([Point(x - 5, box.top()), Point(x + 5, box.top()), top + Point(0, 7)]))
            p.setBrush(Qt.NoBrush)
        # These marks identify the two measured points. They are not a ray
        # cast, a tool, or a projection of a witness from some other plane.
        evidence = self.markers()
        if evidence:
            u, air, material = evidence
            below, above = pt(u, air), pt(u, material)
            _ink(p, _AMBER, 1.25, Qt.DashLine)
            p.drawLine(below, above)
            for center, color in ((below, "white"), (above, _AMBER)):
                _ink(p, "white", 4.6)
                p.drawEllipse(center, 4.4, 4.4)
                p.setBrush(G.QColor(color))
                _ink(p, _AMBER, 1.8)
                p.drawEllipse(center, 4.4, 4.4)
        p.restore()
        _ink(p, BORDER)
        p.drawRect(box)


class Pane(W.QWidget):
    def __init__(self, side):
        super().__init__()
        self.side = side
        self.setMinimumWidth(1)
        self.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Expanding)
        self.body = row(self, gap=6, vertical=True)
        self.caption = W.QWidget()
        text = row(self.caption, vertical=True, gap=6)
        self.title = label("", "name")
        self.result = label(wrap=True)
        self.info = label("", "muted", True)
        for item in (self.title, self.result, self.info):
            item.setMinimumWidth(1)
            text.addWidget(item)
        self.graph = Section(side)
        self.body.addWidget(self.caption)
        self.body.addWidget(self.graph, 1)

    def arrange(self, stacked):
        self.body.setDirection(W.QBoxLayout.LeftToRight if stacked else W.QBoxLayout.TopToBottom)
        self.body.setSpacing(12 if stacked else 6)
        self.caption.setMinimumWidth(220 if stacked else 0)
        self.caption.setMaximumWidth(220 if stacked else 16777215)
        self.body.setAlignment(self.caption, Qt.AlignVCenter if stacked else Qt.AlignmentFlag(0))
        self.graph.setMinimumHeight(120 if stacked else 172)

    def show_pair(self, pair, cuts, bounds, stacked, whole):
        entry = getattr(pair, self.side)
        self.setVisible(entry is not None)
        if entry is None:
            return
        self.arrange(stacked)
        self.graph.whole = whole
        status = entry["status"]
        self.title.setText(f"{readings.TITLES[self.side]}    ·    {readings.step(entry)}")
        desc = readings.STATUS[status]
        if entry["overhead"] is not None:
            v = entry["overhead"]["volume_mm3"]
            desc += ("\n" if stacked else "    ·    ") + f"{v:.6g} mm³"
        if entry["witness"] and readings.witness(entry, pair.center, pair.direction) is None:
            desc += "\n3D sample outside this plane"
        self.result.setText(desc)
        self.result.setProperty("role", "accent" if status == "open" else "warning")
        self.result.style().unpolish(self.result)
        self.result.style().polish(self.result)
        self.result.setAccessibleDescription(readings.REASONS[entry["reason"]])
        self.result.setToolTip(readings.REASONS[entry["reason"]])
        n = entry["nominal"]
        floor = readings.number(n["floor_z_mm"])
        mouth = readings.number(n["mouth_z_mm"])
        self.info.setText(
            f"Nominal floor Z {floor} mm\nOpening Z {mouth} mm"
            if stacked
            else f"Nominal   ·   Floor Z {floor}   /   Opening Z {mouth} mm"
        )
        self.graph.display(pair, cuts, bounds)


class Inspection(W.QDialog):
    def __init__(self, parent, pairs, sections, index, scope):
        super().__init__(parent)
        self.pairs, self.sections = pairs, sections
        self.setWindowTitle("Inspect seat section")
        self.setObjectName("seatInspection")
        self.setStyleSheet("QDialog#seatInspection,QWidget#sectionPage {background:white}")
        self.resize(min(1200, parent.width() - 54), min(784, parent.height() - 66))
        body = row(self, (19, 16, 19, 15), 10, True)
        top = row(gap=12)
        top.addWidget(label("Seat section", "lead"))
        self.chooser = Selector()
        self.chooser.setAccessibleName("Seat steps")
        for i, pair in enumerate(pairs, 1):
            self.chooser.addItem(f"{i} / {len(pairs)}    ·    " + readings.summary(pair))
        self.chooser.setVisible(len(pairs) > 1)
        self.chooser.setCurrentIndex(index)
        top.addWidget(self.chooser)
        top.addStretch()
        self.views = {}
        for i, name in enumerate(("Seat", "Full section", "Readings")):
            control = button(name, lambda checked=False, j=i: self.switch(j), role="tab")
            control.setCheckable(True)
            top.addWidget(control)
            self.views[name] = control
        self.views["Seat"].setChecked(True)
        body.addLayout(top)
        planes = row(gap=10)
        self.direction = Selector()
        self.direction.setAccessibleName("Section plane")
        self.direction.setSizeAdjustPolicy(W.QComboBox.AdjustToContents)
        self.direction.setMinimumWidth(121)
        caption = label("Plane", "name")
        caption.setBuddy(self.direction)
        self.plane = label("", "muted", True)
        self.plane.setMinimumWidth(1)
        planes.addWidget(caption)
        planes.addWidget(self.direction)
        planes.addWidget(self.plane, 1)
        body.addLayout(planes)
        if scope:
            body.addWidget(label(scope, "muted", True))
        body.addWidget(rule())
        self.pages = W.QStackedWidget()
        body.addWidget(self.pages, 1)
        page = W.QWidget()
        page.setObjectName("sectionPage")
        self.pages.addWidget(page)
        sketch = row(page, gap=12, vertical=True)
        self.panes = {side: Pane(side) for side in readings.TITLES}
        a, b = (item.graph for item in self.panes.values())
        a.peer, b.peer = b, a
        self.panels = panels = row(gap=17)
        for pane in self.panes.values():
            panels.addWidget(pane, 1)
        sketch.addLayout(panels, 1)
        legend = row(gap=24)
        self.key = label("", "muted")
        self.old = label("Removed from A", "old")
        self.new = label("Added in B", "accent")
        self.points = label("○  Air    ●  Material", "old")
        for item in (self.key, self.old, self.new, self.points):
            legend.addWidget(item)
        legend.addStretch()
        self.measure = button("Measure along Z", None, role="tab")
        legend.addWidget(self.measure)
        sketch.addLayout(legend)
        self.station = StationBar(self.measure)
        sketch.addWidget(self.station)
        self.text = W.QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setAccessibleName("Seat readings and full section material intervals")
        self.pages.addWidget(self.text)
        body.addWidget(rule())
        bottom = row(gap=18)
        self.caution = label("", "small", True)
        self.caution.setMinimumWidth(1)
        bottom.addWidget(self.caution, 1)
        self.done_button = button("Done", self.accept, role="primary")
        bottom.addWidget(self.done_button)
        body.addLayout(bottom)
        for pane in self.panes.values():
            pane.graph.resized.connect(self.update_points)
            pane.graph.picked.connect(self.station.pick)
        self.station.moved.connect(self.measure_at)
        self.chooser.currentIndexChanged.connect(self.select)
        self.direction.currentIndexChanged.connect(self.orient)
        self.select(index)
        (self.chooser if len(pairs) > 1 else self.views["Seat"]).setFocus()

    def select(self, index):
        if index < 0:
            return
        self.options = design_inspection.planes(self.pairs[index])
        with C.QSignalBlocker(self.direction):
            self.direction.clear()
            self.direction.addItems([name for name, _ in self.options])
            self.direction.setCurrentIndex(0)
        self.orient(0)

    def orient(self, position):
        if position < 0:
            return
        index = self.chooser.currentIndex()
        self.current = pair = self.pairs[index]._replace(direction=self.options[position][1])
        self.cuts = cuts = self.sections[index][position]
        self.station.load(pair, cuts)
        self.text.setPlainText(readings.notes(pair, cuts))
        axis = readings.coords(pair.direction)
        center = readings.coords(pair.center)
        origin = f"U = 0 at XY ({center}) mm    ·    +U along ({axis})    ·    Z up"
        if pair.after and pair.before:
            origin += "    ·    Paired by XY center    ·    Same scale"
        else:
            origin += "    ·    No unique paired seat in this check"
        self.plane.setText(origin)
        self.update_drawing()

    def switch(self, index):
        for i, control in enumerate(self.views.values()):
            control.setChecked(i == index)
        self.pages.setCurrentIndex(int(index == 2))
        if index != 2:
            self.update_drawing()
        else:
            text = self.station.notes()
            self.text.setPlainText((text + "\n\n" if text else "") + readings.notes(self.current, self.cuts))
            self.text.setFocus()

    def update_drawing(self):
        pair, cuts = self.current, self.cuts
        whole = self.views["Full section"].isChecked()
        bounds = readings.frame(pair, cuts, whole)
        stacked = whole and len(cuts) == 2 and bounds[2] - bounds[0] > 2.1 * (bounds[3] - bounds[1])
        self.panels.setDirection(W.QBoxLayout.TopToBottom if stacked else W.QBoxLayout.LeftToRight)
        for pane in self.panes.values():
            pane.show_pair(pair, cuts, bounds, stacked, whole)
            graph = pane.graph
            graph.can_pick = self.measure.isEnabled() and bool(cuts.get(pane.side))
            graph.setCursor(Qt.CrossCursor if graph.can_pick else Qt.ArrowCursor)
        both = len(cuts) == 2 and all(cuts.values())
        self.old.setVisible(both)
        self.new.setVisible(both)
        areas = readings.differences(cuts.get("before"), cuts.get("after")) if whole else None
        self.old.setText(f"Removed    {readings.area(areas[0])}" if areas else "Removed from A")
        self.new.setText(f"Added    {readings.area(areas[1])}" if areas else "Added in B")
        self.key.setText(
            "Hatching   ·   STEP material" if all(cuts.values()) else "Only resolved sections are drawn"
        )
        self.update_points()

    def measure_at(self, u):
        for pane in self.panes.values():
            pane.graph.station = u if self.station.cuts.get(pane.side) else None
            pane.graph.update()
        self.update_points()

    def update_points(self):
        row = self.current
        markers = [pane.graph.markers() for pane in self.panes.values() if getattr(row, pane.side)]
        self.points.setVisible(any(markers))
        whole = self.views["Full section"].isChecked()
        part = "Area across the full section plane." if whole else "Detail at the pocket wall."
        if not self.measure.isEnabled():
            part = "A section with a verified edge guard is needed to measure."
        elif self.station.u is not None:
            if not any(
                p.graph.guide_x(self.station.u) is not None
                for p in self.panes.values()
                if getattr(row, p.side)
            ):
                part = "U outside this view." if whole else "U outside this view. Try Full section."
            elif any(r.status == "edge" for r in self.station.results.values()):
                part = "Near a section edge or wall. Choose another U."
            else:
                part = "Z spans cover the full line. See Readings for details."
        self.caution.setText(part + " The 3D check uses a guarded band. Fit and tool access are unchecked.")

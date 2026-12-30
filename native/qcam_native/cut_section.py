"""Axial and center sections in an opening's local X plane."""
from math import cos, isfinite, pi, sin, sqrt, tau

from qcam_core.simulation import slot_section
from qcam_core.study_report import volume_text
from .qt_compat import Qt, QtCore as C, QtGui as G, QtWidgets as W


def _section(target, depth, cutter, fraction, sweep):
    """Return the tip depth, current chord and union already swept along the section."""
    if isinstance(sweep, tuple):
        if sweep[0] == "pocket":
            return sweep[1]*fraction, None, None, -target/2, target/2
        if sweep[0] == "offset slot":
            return sweep[1]
    r = cutter / 2
    if sweep == "slot":
        x = -target/2 + (target-cutter)*max(0., (fraction-.35)/.65)
        return depth * min(1., fraction/.35), x, x+cutter, -target/2, x+cutter
    if not sweep or target == cutter:
        return depth * fraction, -r, r, -r, r

    radius = target / 2
    offset = radius - r
    angle = tau * max(0., (fraction - .35) / .65)
    tip = depth * min(1., fraction / .35)
    x, y = offset * cos(angle), offset * sin(angle)
    half = sqrt(max(0., (r - abs(y)) * (r + abs(y))))
    # For r >= offset every chord contains the origin. The left edge advances
    # monotonically to -radius on the first half turn. The return removes no
    # more of this *section*, although other planes still change.
    return tip, x - half, x + half, x - half if angle < pi else -radius, radius


class CutSection(W.QWidget):
    """Show one local slice. Playback and feature selection belong to the parent."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._cut = None
        self._residual = None
        self.closed_floor = False
        self.setSizePolicy(W.QSizePolicy.Expanding, W.QSizePolicy.Preferred)
        self.setAccessibleName("Virtual opening section")

    def sizeHint(self):
        return C.QSize(236, 108)

    def clear(self):
        self._cut = None
        self._residual = None
        self.setAccessibleDescription("")
        self.setToolTip("")
        self.update()

    def set_cut(self, target_diameter, depth, cutter_diameter, fraction):
        self._set(target_diameter, depth, cutter_diameter, fraction, False)

    def set_sweep(self, target_diameter, depth, cutter_diameter, fraction):
        self._set(target_diameter, depth, cutter_diameter, fraction, True)

    def set_slot(self, width, span, depth, fraction):
        self._set(width + span, depth, width, fraction, "slot")

    def set_offset_slot(self, choice, state, fraction):
        """Show the measured spine section of the same envelope as the stock view."""
        h = choice.hole
        section = slot_section(choice, state)
        self._cut = h.diameter + h.span, h.depth, choice.size, fraction, ("offset slot", section)
        self._residual = None
        explanation = (
            f"Offset sweep. Slot width {h.diameter:g} mm. Cutter diameter {choice.size:g} mm. "
            f"Envelope width {2 * state.slot_radius_mm:g} mm at {state.depth:g} mm depth. "
            f"Normalized progress {fraction:.1%}. Hatching shows material left in this slice."
        )
        if section[1] is None:
            explanation += " The widening envelope has no unique cutter position."
        self.setAccessibleDescription(explanation)
        self.setToolTip(explanation)
        self.update()

    def set_pocket(self, length, depth, limit_depth, fraction):
        """A longitudinal center slice. No disk position is implied by a layer."""
        if (not all(type(v) in (int,float) and isfinite(v)
                    for v in (length,depth,limit_depth,fraction))
                or length <= 0 or not 0 < limit_depth <= depth or not 0 <= fraction <= 1):
            self.clear()
            return
        self._residual = None
        self.setToolTip("")
        self._cut = length,depth,None,fraction,("pocket",limit_depth)
        self.setAccessibleDescription(
            f"Pocket center section. Current layer {limit_depth*fraction:g} mm deep. "
            f"Limit {limit_depth:g} mm. Floor at {depth:g} mm. Corners outside this section.")
        self.update()

    def set_pocket_result(self, choice, fraction):
        """Bind dimensions and final material to the very same study choice."""
        split = choice.pocket_residual
        if split is None:
            self.clear()
            return
        self.set_pocket(choice.hole.length, choice.hole.depth, split.reach_mm, fraction)
        if self._cut is not None:
            self._residual = split
            explanation = (f"Final material below the reachable layers: {volume_text(split.depth_mm3)} mm³. "
                           f"Four corners above that plane: {volume_text(split.corners_mm3)} mm³.")
            self.setAccessibleDescription(self.accessibleDescription() + " " + explanation)
            self.setToolTip(explanation + " The center section shows only the depth limit.")

    def _pocket_section(self, front, limit):
        length,depth = self._cut[:2]
        legend = self._residual is not None and self.height() >= 74 and self.width() >= 218
        canvas = self.height() - (22 if legend else 0)
        scale = min(max(15,self.width()-172)/length,(canvas-20)/depth)
        width, height = length*scale, depth*scale
        box = C.QRectF((self.width()-width)/2,(canvas-height)/2,width,height)
        at = box.top()+front*scale
        stop = box.top()+limit*scale
        p = G.QPainter(self)
        try:
            p.setRenderHint(G.QPainter.Antialiasing)
            p.fillRect(box,G.QColor("#e6e8e9"))
            p.fillRect(C.QRectF(box.x(),box.top(),width,front*scale),G.QColor("#bce8de"))
            if limit < depth:
                base = C.QRectF(box.x(),stop,width,box.bottom()-stop)
                p.fillRect(base,G.QColor("#f9dfb9"))
                p.fillRect(base,G.QBrush(G.QColor("#b78242"),Qt.BDiagPattern))
                p.setPen(G.QPen(G.QColor("#975519"),1))
                p.drawLine(C.QLineF(box.left(),stop,box.right(),stop))
            p.setPen(G.QPen(G.QColor("#737f88"),1,Qt.DashLine))
            p.drawRect(box)
            p.setPen(G.QPen(G.QColor("#34404c"),2))
            p.drawLine(box.bottomLeft(),box.bottomRight())
            p.setPen(G.QPen(G.QColor("#00715e"),2))
            p.drawLine(C.QLineF(box.left(),at,box.right(),at))
            font = self.font()
            font.setPixelSize(11)
            p.setFont(font)
            current = f"{front:.4g} mm"
            gap = f"{depth-limit:.4g} mm left"
            if box.left() > p.fontMetrics().horizontalAdvance(current)+6:
                p.drawText(C.QRectF(0,at-9,box.left()-6,18),Qt.AlignRight|Qt.AlignVCenter,current)
            if limit < depth and box.left() > p.fontMetrics().horizontalAdvance(gap)+6:
                p.setPen(G.QColor("#975519"))
                p.drawText(C.QRectF(box.right()+6,base.center().y()-9,box.left()-6,18),
                           Qt.AlignLeft|Qt.AlignVCenter,gap)
            if legend:
                font.setBold(True)
                p.setFont(font)
                split = self._residual
                half = self.width()/2
                for x, name, amount in ((0, "Depth", split.depth_mm3),
                                        (half, "Corners", split.corners_mm3)):
                    text = f"{name}  {volume_text(amount)} mm³"
                    if p.fontMetrics().horizontalAdvance(text) > half-6:
                        text = f"{name}  {amount:.3g} mm³"
                    p.setPen(G.QColor("#8a460a" if amount else "#007C75"))
                    p.drawText(C.QRectF(x,canvas,half,22),Qt.AlignCenter,text)
        finally:
            p.end()

    def _set(self, target, depth, cutter, fraction, sweep):
        if (not all(type(v) in (int, float) and isfinite(v)
                    for v in (target, depth, cutter, fraction))
                or min(target, depth, cutter) <= 0 or not 0 <= fraction <= 1
                or (sweep is True and not target / 2 <= cutter <= target)):
            self.clear()
            return
        self._residual = None
        self.setToolTip("")
        self._cut = target, depth, cutter, fraction, sweep
        self.setAccessibleDescription(
            f"Opening {target:g} mm wide and {depth:g} mm deep. "
            f"Cutter {cutter:g} mm wide. Virtual progress {fraction:.0%}. "
            "Hatching shows material left in this slice.")
        self.update()

    def paintEvent(self, event):
        if self._cut is None or self.width() < 36 or self.height() < 40:
            return
        target, depth, cutter, _, sweep = self._cut
        tip, left, right, start, end = _section(*self._cut)
        if isinstance(sweep, tuple) and sweep[0] == "pocket":
            self._pocket_section(tip,sweep[1])
            return
        scale = min((self.width() - 32) / max(target, cutter), (self.height() - 36) / depth)
        width, height = target * scale, depth * scale
        top = (self.height() - height) / 2 + 6
        stock = C.QRectF(-width / 2, top, width, height)
        swept = C.QRectF(start * scale, top, (end - start) * scale, tip * scale)
        front = top + tip * scale
        p = G.QPainter(self)
        try:
            p.setRenderHint(G.QPainter.Antialiasing)
            p.translate(self.width() / 2, 0)
            p.fillRect(stock, G.QColor("#e6e8e9"))
            p.save()
            p.setClipRect(stock)
            p.setPen(G.QPen(G.QColor("#aeb5ba"), .9))
            for i in range(int(stock.left() - height) - 1, int(stock.right()) + 1, 6):
                p.drawLine(C.QLineF(i, stock.bottom(), i + height, top))
            p.restore()

            p.fillRect(swept.intersected(stock), G.QColor("#e1f2ed"))
            p.setPen(G.QPen(G.QColor("#68747b"), 1, Qt.DashLine))
            p.drawRect(stock)
            if self.closed_floor:
                # A line marks the observed floor. Material below it is unknown.
                p.setPen(G.QPen(G.QColor("#28383d"), 2))
                p.drawLine(stock.bottomLeft(), stock.bottomRight())

            has_tip = left is not None and right is not None
            if has_tip:
                a, b = left * scale, right * scale
                shade = G.QLinearGradient(0, 4, 0, front)
                shade.setColorAt(0, G.QColor(0, 129, 108, 0))
                shade.setColorAt(1, G.QColor(0, 129, 108, 76))
                p.fillRect(C.QRectF(a, 4, b - a, front - 4), shade)
                # Mark only the excess envelope. Material outside the target is unknown.
                if cutter > target:
                    for edge in (a, stock.right()):
                        p.fillRect(C.QRectF(edge, top, b - stock.right(), front - top),
                                   G.QColor("#f6dcc1"))
                p.setPen(G.QPen(G.QColor("#42947f"), 1))
                for edge in (a, b):
                    p.drawLine(C.QLineF(edge, 7, edge, front))
            p.setPen(G.QPen(G.QColor("#69787a"), .8, Qt.DashDotLine))
            p.drawLine(C.QLineF(0, 3, 0, self.height() - 3))
            if has_tip:
                p.setPen(G.QPen(G.QColor("#00654f"), 2, Qt.SolidLine, Qt.FlatCap))
                p.drawLine(C.QLineF(a, front, b, front))
        finally:
            p.end()

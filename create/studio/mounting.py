"""Inspect mating positions and nominal pin differences without assuming a tolerance."""

from decimal import Decimal
import json
import re

from PySide6 import QtCore as C, QtGui as G, QtWidgets as W
from PySide6.QtCore import Qt

from studio import documents, interface, pin_check, transport
from studio.controls import BLUE, INK, MUTED, button, label, row, rule

GREEN = "#00674f"
PRIOR = "#a35614"
P = C.QPointF
R = C.QRectF


def number(value):
    """Presentation only. Full coordinates are available in the saved comparison."""
    if value is None:
        return "—"
    if value and abs(value) < 1e-6:
        return f"{value:.4g}"
    return f"{value:.6f}".rstrip("0").rstrip(".")


def diameter(value):
    return "—" if value is None else "Ø" + number(value)


def mounts(report):
    # A listing row holds its own left and right identifiers, as their ordinal
    # numbers may differ even when the physical centers remain identical.
    result = [("Shared", item["left"], item["right"]) for item in report["shared"]]
    result.extend(("Prior", item, None) for item in report["left_only"])
    result.extend(("Current", None, item) for item in report["right_only"])
    return result


class MountPlot(W.QWidget):
    def __init__(self, left, right, report):
        super().__init__()
        self.rows = mounts(report)
        self.left = left
        self.right = right
        self.active = -1
        self.setAccessibleName("Nominal centers, top view, +X right and +Y up")
        self.setMinimumSize(299, 278)

    def highlight(self, idx):
        self.active = idx
        self.update()

    def paintEvent(self, event):
        p = G.QPainter(self)
        p.setRenderHint(G.QPainter.Antialiasing)
        try:
            self.render_geometry(p)
        finally:
            p.end()

    def render_geometry(self, p):
        p.fillRect(self.rect(), G.QColor("#f6f8fc"))
        center = P(self.width() * 0.5, self.height() * 0.5)

        def size(s):
            if s["kind"] == "flange":
                return s["diameter"], s["diameter"]
            return s["length"], s["width"]

        dx, dy = map(max, zip(size(self.left), size(self.right)))
        scale = min((self.width() - 56) / dx, (self.height() - 58) / dy)

        def at(xy):
            return center + P(xy[0] * scale, -xy[1] * scale)

        axis = G.QPen(G.QColor("#b4c3db"), 1, Qt.DashDotLine)
        p.setPen(axis)
        p.drawLine(P(12, center.y()), P(self.width() - 24, center.y()))
        p.drawLine(P(center.x(), 24), P(center.x(), self.height() - 12))
        p.setPen(G.QColor(MUTED))
        p.drawText(R(self.width() - 32, center.y() - 19, 31, 22), Qt.AlignCenter, "+X")
        p.drawText(R(center.x() - 14, 2, 28, 21), Qt.AlignCenter, "+Y")

        def outline(s, color, style):
            p.setPen(G.QPen(G.QColor(color), 1.5, style))
            if s["kind"] == "flange":
                for field in ("diameter", "bore_diameter"):
                    radius = s[field] * 0.5 * scale
                    if radius:
                        p.drawEllipse(center, radius, radius)
            else:
                w, h = size(s)
                x, y = w * scale / 2, h * scale / 2
                radius = s["corner_radius"] * scale
                box = R(center.x() - x, center.y() - y, 2 * x, 2 * y)
                p.drawRoundedRect(box, radius, radius)

        outline(self.right, "#91a9ee", Qt.SolidLine)
        outline(self.left, "#bc916b", Qt.DashLine)
        for idx, (kind, left, right) in enumerate(self.rows):
            point = at((right or left)["xy_mm"])
            both = kind == "Shared"
            if idx == self.active:
                radius = max(
                    8.0, max(hole["diameter_mm"] for hole in (left, right) if hole) * scale * 0.5 + 5
                )
                p.setPen(G.QPen(G.QColor(INK), 1.4))
                p.drawEllipse(point, radius, radius)
            for hole, ink, style in ((right, BLUE, Qt.SolidLine), (left, PRIOR, Qt.DashLine)):
                if hole:
                    if both and hole is left and left["diameter_mm"] == right["diameter_mm"]:
                        continue
                    radius = hole["diameter_mm"] * 0.5 * scale
                    if both and left["diameter_mm"] == right["diameter_mm"]:
                        ink = GREEN
                    p.setPen(G.QPen(G.QColor(ink), 1.9, style))
                    p.drawEllipse(point, radius, radius)
            if both:
                p.setPen(G.QPen(G.QColor(GREEN), 1.6))
                p.drawLine(point + P(-3, 0), point + P(3, 0))
                p.drawLine(point + P(0, -3), point + P(0, 3))


class MountDialog(W.QDialog):
    def __init__(self, reviewer):
        super().__init__(reviewer.owner)
        self.review = reviewer
        self.n = reviewer.n
        self.base = reviewer.base
        self.prior = reviewer.prior()
        self.now = reviewer.current()
        self.changed = False
        self.attached = reviewer.attached_pin()
        self.left = self.prior["spec"]
        self.right = self.now["spec"]
        self.report = interface.compare(self.left, self.right)
        self.setWindowTitle("Mounting pattern")
        self.resize(896, 573)
        main = row(self, (21, 18, 21, 16), 12, True)
        top = row()
        top.addWidget(label("Mounting pattern", "lead"))
        top.addStretch()
        top.addWidget(label(f"Rev {self.base:02d}   →   Rev {self.n:02d}    ·    mm", "body"))
        main.addLayout(top)
        main.addWidget(
            label(
                "Both parts centered on XY. +X is to the right. No rotation or allowance for position error.",
                "muted",
                True,
            )
        )
        main.addWidget(rule())
        details = row(gap=20)
        main.addLayout(details, 1)
        left = row(gap=9, vertical=True)
        right = row(gap=8, vertical=True)
        details.addLayout(left, 9)
        details.addLayout(right, 11)
        self.plot = MountPlot(self.left, self.right, self.report)
        left.addWidget(self.plot, 1)
        legend = row(gap=12)
        legend.addWidget(label("⊕  Shared", "green"))
        legend.addWidget(label("– –  Prior", "old"))
        legend.addWidget(label("━━  Current", "accent"))
        legend.addStretch()
        left.addLayout(legend)
        shared = len(self.report["shared"])
        prev = len(self.report["left_only"])
        curr = len(self.report["right_only"])
        right.addWidget(label(f"{shared} shared mounting centers", "name"))
        right.addWidget(
            label(
                f"{prev} prior only    ·    {curr} current only    ·    {sum(e['diameter_changed'] for e in self.report['shared'])} diameter changes",
                "muted",
                True,
            )
        )
        self.table = W.QTableWidget(len(self.plot.rows), 5)
        self.table.setAccessibleName("Mounting centers in millimetres")
        self.table.setHorizontalHeaderLabels(["Center", "X", "Y", f"R{self.base:02d}", f"R{self.n:02d}"])
        self.table.horizontalHeader().setSectionResizeMode(W.QHeaderView.Stretch)
        self.table.setSelectionBehavior(W.QAbstractItemView.SelectRows)
        self.table.setSelectionMode(W.QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(29)
        self.table.setStyleSheet("""
            QTableWidget{background:white;alternate-background-color:#f7f9fc;border:1px solid #d6dfed;
                        border-radius:6px;selection-color:#143069;selection-background-color:#dfebff;font-size:13px}
            QHeaderView::section{border:0;border-bottom:1px solid #d6dfed;padding:6px 1px;color:#566780;background:white;font-size:13px}
            QTableWidget:focus{border-color:#2755f2}
        """)
        for i, (name, a, b) in enumerate(self.plot.rows):
            xy = (a or b)["xy_mm"]
            dia_a = diameter(a["diameter_mm"] if a else None)
            dia_b = diameter(b["diameter_mm"] if b else None)
            for j, value in enumerate([name, number(xy[0]), number(xy[1]), dia_a, dia_b]):
                item = W.QTableWidgetItem(value)
                item.setTextAlignment(Qt.AlignCenter)
                if not j:
                    item.setForeground(G.QColor({"Shared": GREEN, "Prior": PRIOR, "Current": BLUE}[name]))
                self.table.setItem(i, j, item)
        self.table.currentCellChanged.connect(lambda i, *_: self.plot.highlight(i))
        if self.plot.rows:
            self.table.setCurrentCell(0, 0)
        right.addWidget(self.table, 1)
        self.explain = label("", "muted", True)
        self.explain.setMinimumHeight(32)
        self.table.currentCellChanged.connect(self.identify)
        self.identify()
        right.addWidget(self.explain)
        bore = self.report["center_bore"]
        if bore["status"] != "absent":
            line = (
                "Center bore    "
                + diameter(bore["left_diameter_mm"])
                + "  →  "
                + diameter(bore["right_diameter_mm"])
                + " mm"
            )
            right.addWidget(label(line, "body", True))
        self.pin = W.QLineEdit()
        self.pin.setAccessibleName("Nominal pin diameter in millimetres")
        self.pin.setPlaceholderText("Optional")
        self.pin.setFixedWidth(124)
        self.pin.setEnabled(bool(shared))
        self.pin.setMinimumHeight(30)
        pin_line = row()
        pin_line.addWidget(label("Pin diameter", "body"))
        pin_line.addStretch()
        pin_line.addWidget(self.pin)
        pin_line.addWidget(label("mm", "muted"))
        right.addLayout(pin_line)
        self.result = label("", "muted", True)
        self.result.setProperty("notice", True)
        self.result.setMargin(9)
        self.result.setMinimumHeight(58)
        right.addWidget(self.result)
        end = row(gap=8)
        self.disclaimer = label(
            "Rounded XY values. Verify Z, tolerance and fit separately.",
            "muted",
            True,
        )
        left.addWidget(self.disclaimer)
        end.addStretch()
        self.save = button("Save check…", self.export, role="line", symbol="export")
        end.addWidget(self.save)
        self.attach = button("Include in ZIP", self.include, role="primary")
        self.attach.setToolTip("Add this pin check to the supplier review for these two revisions")
        self.attach.setVisible(bool(shared))
        end.addWidget(self.attach)
        self.done_button = button("Done", self.accept, role="line" if shared else "primary")
        end.addWidget(self.done_button)
        right.addLayout(end)
        for ctl in (self.save, self.attach, self.done_button):
            ctl.setAutoDefault(False)
        if self.attached is not None:
            self.pin.setText(pin_check.mm(self.attached))
        self.pin.textChanged.connect(self.evaluate)
        self.evaluate()
        self.table.setFocus()

    def identify(self):
        i = self.table.currentRow()
        if i < 0:
            self.explain.setText("Neither revision has a mounting pattern.")
            return
        _, a, b = self.plot.rows[i]
        fields = [f"R{n:02d}   {hole['label']}" for hole, n in ((a, self.base), (b, self.n)) if hole]
        self.explain.setText("    ·    ".join(fields))

    def show_hint(self, text, role="muted"):
        self.result.setText(text)
        self.result.setProperty("role", role)
        self.result.style().unpolish(self.result)
        self.result.style().polish(self.result)

    def include(self):
        if not self.report or not self.attach.isEnabled():
            return
        value = self.report["pin_diameter_mm"]
        try:
            self.review.set_pin(self, None if value == self.attached else value)
        except (ValueError, KeyError, OSError, transport.Unavailable):
            self.show_hint("Couldn’t update the check. Verify both original model folders.", "warning")
            return
        self.changed = True
        self.accept()

    def evaluate(self):
        self.attach.setEnabled(False)
        raw = self.pin.text().strip()
        self.save.setEnabled(False)
        self.report = None
        value = None
        if raw:
            if not re.fullmatch(r"(?:[0-9]{1,4}(?:\.[0-9]{1,9})?|\.[0-9]{1,9})", raw) or Decimal(raw) <= 0:
                self.show_hint(
                    "Enter a positive pin diameter in mm, up to 4 whole digits and 9 decimal places.",
                    "warning",
                )
                return
            value = float(raw)
        self.report = interface.compare(self.left, self.right, pin_diameter_mm=value)
        self.save.setEnabled(True)
        shared = self.report["shared"]
        remove = self.attached is not None and value in (None, self.attached)
        action = (
            "Remove from ZIP"
            if remove
            else ("Update ZIP check" if self.attached is not None else "Include in ZIP")
        )
        self.attach.setText(action)
        self.attach.setAccessibleName(action)
        self.attach.setToolTip(action + " for this comparison. Existing files stay unchanged.")
        self.attach.setEnabled(bool(shared) and (value is not None or remove))
        if not shared:
            self.show_hint("No common mounting center for a pin check.", "warning")
        elif value is None:
            self.show_hint("Enter a pin diameter to check the narrowest shared hole across both revisions.")
        else:
            gap = min(hole["pin"]["limiting_diametral_mm"] for hole in shared)
            if gap < 0:
                self.show_hint(
                    f"Pin exceeds the smallest hole by {pin_check.mm(-gap)} mm.\n{len(shared)} shared centers checked. Fit unverified.",
                    "warning",
                )
            elif gap == 0:
                self.show_hint(
                    "Line to line at the smallest shared hole. Nominal diametral clearance is zero.",
                    "warning",
                )
            else:
                self.show_hint(
                    f"+{pin_check.mm(gap)} mm   ·   Nominal diametral clearance\nMinimum over {len(shared)} shared centers. Fit unverified.",
                    "green",
                )

    def export(self):
        if not self.report:
            return
        items = []
        try:
            for n, revision in ((self.base, self.prior), (self.n, self.now)):
                documents.checked_set(self.review.owner.output, revision)
                key = "model.step" if revision["step"] else "model.stl"
                items.append(
                    dict(
                        revision=n,
                        model=key,
                        sha256=revision["sha256"][key],
                        bundle_sha256=revision["sha256"]["part.zip"],
                        spec=revision["spec"],
                    )
                )
            payload = dict(
                format="qcam.create.mounting/1",
                prior=items[0],
                current=items[1],
                comparison=self.report,
                scope="Nominal mounting centers in a common XY frame. No rotation, Z, slots, tolerance or fit assessment.",
            )
            raw = (
                json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n"
            ).encode("utf-8")
            if documents.new_document(
                self, "Save mounting comparison", f"mounting-r{self.base:02d}-r{self.n:02d}.json", raw
            ):
                self.show_hint("Saved the nominal comparison with both model fingerprints.", "green")
        except (ValueError, OSError, transport.Unavailable):
            self.show_hint("Couldn’t save. Check both original models and choose a new file name.", "warning")

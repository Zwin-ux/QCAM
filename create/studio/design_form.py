"""Editable dimensions for a single planar profile and its solid operation."""

from decimal import Decimal, localcontext
import math
import re

from PySide6 import QtCore as C, QtWidgets as W
from PySide6.QtCore import Qt

from studio import design_changes
from studio.controls import button, label, row, rule

SHAPES = {"rectangle": "Rectangle", "circle": "Circle", "slot": "Slot", "polygon": "Polygon"}
OPS = {"pad": "Extrude", "pocket": "Pocket", "through": "Through cut"}
PATTERNS = {"single": "Single", "grid": "Grid", "radial": "Circular"}
FIELDS = {
    "rectangle": ("width", "height", "radius", "angle", "x", "y"),
    "circle": ("diameter", "x", "y"),
    "slot": ("length", "width", "angle", "x", "y"),
    "polygon": (),
}
LABELS = {
    "width": "Width",
    "height": "Height",
    "diameter": "Diameter",
    "length": "Overall length",
    "x": "Center X",
    "y": "Center Y",
    "angle": "Angle (°)",
    "radius": "Corner radius",
    "z": "Start Z",
    "depth": "Depth",
    "count": "Instances",
    "columns": "Columns",
    "rows": "Rows",
    "dx": "Pitch X",
    "dy": "Pitch Y",
}
INTEGERS = {"count", "columns", "rows"}


def number(x):
    if not x:
        return "0"
    short = f"{x:.9f}".rstrip("0").rstrip(".")
    if float(short) == x:
        return short
    # Preserve all significant digits on a no-op edit.
    return str(x)


def modes(items, choose):
    strip = row(gap=2)
    buttons = {}
    for key, title in items.items():
        w = button(title, lambda checked=False, k=key: choose(k), role="tab")
        w.setCheckable(True)
        w.setStyleSheet("QPushButton{padding:0 5px;font-size:13px}")
        buttons[key] = w
        strip.addWidget(w, 1)
    return strip, buttons


def fields():
    g = W.QGridLayout()
    g.setContentsMargins(0, 0, 0, 0)
    g.setHorizontalSpacing(10)
    g.setVerticalSpacing(6)
    g.setColumnStretch(0, 1)
    g.setColumnStretch(1, 1)
    return g


class FeatureForm(W.QWidget):
    changed = C.Signal()
    confirmed = C.Signal()

    def __init__(self, feature, first, start_z):
        super().__init__()
        self.setObjectName("profileEditor")
        self.shape = feature["shape"]
        self.first = first
        self.pattern_editable = not first or "pattern" in feature
        self.inputs = {}
        self.cells = {}
        self.vertices = []
        self.operation = feature["op"]
        self.pocket_levels = None
        self.height_buttons = []
        self.height_box = None
        self.layout_name = feature.get("pattern", {}).get("kind", "single")
        col = row(self, gap=9, vertical=True)
        self.operation_title = label("Operation", "small", True)
        col.addWidget(self.operation_title)
        options, self.ops = modes(OPS, self.choose_op)
        col.addLayout(options)
        section = fields()
        z = feature.get("z", start_z)
        self.add(section, 0, "depth", feature.get("depth", 8 if first else 4))
        self.add(section, 1, "z", z)
        self.inputs["z"].setReadOnly(first)
        if first:
            self.inputs["z"].setToolTip("The first sketch is on the XY plane.")
            self.inputs["z"].setEnabled(False)
        col.addLayout(section)
        self.direction = label("", "small", True)
        col.addWidget(self.direction)
        col.addWidget(rule())
        col.addWidget(label(SHAPES[self.shape] + "   ·   mm", "name"))
        profile = fields()
        for i, key in enumerate(FIELDS[self.shape]):
            self.add(profile, i, key, feature[key])
        if self.shape == "polygon":
            for i, (x, y) in enumerate(feature["points"], 1):
                a, b = f"x{i}", f"y{i}"
                self.add(profile, 2 * i - 2, a, x, f"X{i}")
                self.add(profile, 2 * i - 1, b, y, f"Y{i}")
                self.vertices.append((a, b))
        col.addLayout(profile)
        if self.pattern_editable:
            col.addWidget(rule())
            col.addWidget(label("Pattern", "small"))
            options, self.patterns = modes(PATTERNS, self.choose_pattern)
            col.addLayout(options)
            details = fields()
            layout = feature.get("pattern", {})

            def pitch(axis):
                return -2 * feature.get(axis, 0) or 20

            for i, (key, default) in enumerate(
                (("columns", 2), ("rows", 2), ("dx", pitch("x")), ("dy", pitch("y")))
            ):
                self.add(details, i, key, layout.get(key, default))
            # Use a separate row for radial count, so keyboard focus matches the visible fields.
            self.add(details, 4, "count", layout.get("count", 6))
            col.addLayout(details)
            self.about = label("", "small", True)
            col.addWidget(self.about)
        self.changes = W.QWidget()
        details = row(self.changes, gap=10, vertical=True)
        details.addWidget(rule())
        details.addWidget(label("Changes", "name"))
        self.change_grid = W.QGridLayout()
        self.change_grid.setColumnStretch(1, 1)
        details.addLayout(self.change_grid)
        self.rebuild = label("", "muted", True)
        details.addWidget(self.rebuild)
        self.changes.hide()
        col.addWidget(self.changes)
        col.addStretch(1)
        self.sync()

    def show_changes(self, before, after, later=0):
        grid = self.change_grid
        while grid.count():
            widget = grid.takeAt(0).widget()
            widget.hide()
            widget.deleteLater()
        rows = list(design_changes.draft_rows(before, after)) if after is not None else []
        for i, (name, change) in enumerate(rows):
            if name:
                grid.addWidget(label(name), i, 0)
            value = label(change, "speaker" if name else "body", True)
            if name:
                value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            value.setMinimumWidth(1)
            grid.addWidget(value, i, int(bool(name)), 1, 1 if name else 2)
        noun = "feature" if later == 1 else "features"
        self.rebuild.setText(f"{later} later {noun} will rebuild." if rows and later else "")
        self.rebuild.setVisible(bool(self.rebuild.text()))
        self.changes.setVisible(bool(rows))

    def add(self, grid, index, key, value, title=None):
        name = title or LABELS[key]
        cell = W.QWidget()
        col = row(cell, gap=2, vertical=True)
        edit = W.QLineEdit(number(value))
        edit.setMinimumWidth(12)
        edit.setMaximumHeight(31)
        # Keep overlong pastes invalid instead of accepting a truncated prefix.
        edit.setMaxLength(256)
        edit.setAccessibleName(name if key in INTEGERS or key == "angle" else name + " in mm")
        edit.setObjectName("dimension_" + key)
        edit.setAlignment(C.Qt.AlignRight | C.Qt.AlignVCenter)
        edit.textChanged.connect(lambda *_: self.changed.emit())
        edit.returnPressed.connect(self.confirmed.emit)
        caption = label(name, "small")
        caption.setBuddy(edit)
        col.addWidget(caption)
        col.addWidget(edit)
        self.inputs[key] = edit
        self.cells[key] = cell
        grid.addWidget(cell, *divmod(index, 2))

    def choose_op(self, name):
        self.operation = name
        self.sync()
        self.changed.emit()

    def choose_pattern(self, name):
        self.layout_name = name
        self.sync()
        self.changed.emit()

    def sync(self):
        for key, w in self.ops.items():
            w.setChecked(key == self.operation)
            w.setEnabled(not self.first or key == "pad")
        for k in ("depth", "z"):
            self.cells[k].setVisible(self.operation != "through")
        self.direction.setText(
            {
                "pad": "Add above the start plane (+Z).",
                "pocket": "Cut down from the start plane (−Z).",
                "through": "Cut through the part along Z.",
            }[self.operation]
        )
        if not self.pattern_editable:
            return
        for k, w in self.patterns.items():
            w.setChecked(k == self.layout_name)
        for k in ("columns", "rows", "dx", "dy"):
            self.cells[k].setVisible(self.layout_name == "grid")
        self.cells["count"].setVisible(self.layout_name == "radial")
        self.about.setText(
            {
                "grid": "Signed pitch from the drawn profile in X and Y.",
                "radial": "Equal steps around the sketch origin, including this profile.",
                "single": "",
            }[self.layout_name]
        )
        self.about.setVisible(self.layout_name != "single")

    def read(self, key):
        text = self.inputs[key].text().strip()
        valid = (
            r"[0-9]{1,2}"
            if key in INTEGERS
            else r"[+\-−]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[Ee][+-]?[0-9]{1,3})?"
        )
        if len(text) > 30 or not re.fullmatch(valid, text):
            raise ValueError(f"Enter a number for {LABELS.get(key, key)}.")
        if key in INTEGERS:
            return int(text)
        exact = Decimal(text.replace("−", "-"))
        v = float(exact)
        if not math.isfinite(v) or (v == 0 and exact):
            raise ValueError("Use a finite number within the supported range.")
        # Reduce complete turns before conversion to binary64 loses the units
        # of a long angle. At most 309 integer digits fit a finite float.
        if key == "angle" and abs(v) >= 360:
            with localcontext() as context:
                context.prec = 310
                return float(exact % 360)
        return v

    def profile(self):
        result = dict(shape=self.shape, op=self.operation)
        if self.operation != "through":
            result.update(depth=self.read("depth"), z=self.read("z"))
        for key in FIELDS[self.shape]:
            result[key] = self.read(key)
        if self.shape == "polygon":
            result["points"] = [[self.read(x), self.read(y)] for x, y in self.vertices]
        if self.layout_name != "single":
            keys = ("count",) if self.layout_name == "radial" else ("columns", "rows", "dx", "dy")
            result["pattern"] = {"kind": self.layout_name, **{k: self.read(k) for k in keys}}
        return result

    @staticmethod
    def footprint(profile):
        return {k: v for k, v in profile.items() if k not in ("z", "depth")}

    @staticmethod
    def floor_z(profile):
        with localcontext() as context:
            context.prec = 50
            floor = Decimal(str(profile["z"])) - Decimal(str(profile["depth"]))
            return format(floor.normalize(), "f") if floor else "0"

    def review_pocket(self, levels):
        """Open an unchanged draft from a checked comparison. Z remains an absolute coordinate."""
        if not levels or self.operation != "pocket" or self.pocket_levels:
            return
        self.pocket_levels = levels
        original = self.profile()
        self.pocket_profile = self.footprint(original)
        self.original_floor = self.floor_z(original)
        self.operation_title.setText(f"Step {levels.after + 1:02d}   ·   {levels.feature}")
        start = self.inputs["z"]
        if levels.manual_note:
            box = self.height_box = W.QFrame()
            layout = row(box, (0, 0, 0, 0), 6, True)
            key, heights = levels.rows[0]
            layout.addWidget(label(f"{key}    {heights}", "speaker", True))
            layout.addWidget(label(levels.manual_note, "muted", True))
            self.layout().insertWidget(self.layout().indexOf(self.direction) + 1, box)
        elif levels.choices:
            box = self.height_box = W.QFrame()
            box.setObjectName("pocketChoices")
            layout = row(box, (0, 0, 0, 0), 6, True)
            target = f"Set Start Z to the boss top at {number(levels.choices[0].start)} mm"
            layout.addWidget(label(target, "speaker", True))
            grid = W.QGridLayout()
            grid.setContentsMargins(0, 0, 0, 0)
            grid.setHorizontalSpacing(10)
            grid.setVerticalSpacing(5)
            for i, choice in enumerate(levels.choices):
                result = f"{number(choice.depth)} mm deep   ·   Floor Z {number(choice.floor)} mm"
                action = button(
                    choice.name,
                    lambda checked=False, index=i: self.fill_heights(index),
                    role="line",
                    tip=f"{choice.name}   ·   {target}   ·   {result}",
                )
                action.setCheckable(True)
                self.height_buttons.append(action)
                grid.addWidget(action, i, 0)
                # Keep each unit attached to its value in the narrow inspector.
                summary = f"{number(choice.depth)}\u00a0mm deep · Floor Z\u00a0{number(choice.floor)}\u00a0mm"
                caption = label(summary, "muted", True)
                caption.setObjectName("pocketOutcome")
                grid.addWidget(caption, i, 1)
            grid.setColumnStretch(1, 1)
            layout.addLayout(grid)
            self.layout().insertWidget(self.layout().indexOf(self.direction) + 1, box)
            # All three controls must share the same window before Qt can
            # place the two alternatives directly after the Start Z field.
            previous = start
            for action in self.height_buttons:
                W.QWidget.setTabOrder(previous, action)
                previous = action
            box.show()
        self.show_heights(original)
        start.setFocus()
        start.selectAll()

    def show_heights(self, profile):
        """Show nominal heights only for a complete, validated draft."""
        pocket = self.operation == "pocket"
        if pocket:
            message = "Pocket floor unavailable"
            if profile is not None:
                floor = self.floor_z(profile)
                if self.pocket_levels and self.original_floor != floor:
                    floor = f"{self.original_floor} → {floor}"
                message = f"Pocket floor   Z {floor} mm"
            self.direction.setText(message)
        if not self.pocket_levels:
            return
        matches = pocket and profile is not None and self.footprint(profile) == self.pocket_profile
        if not matches:
            self.operation_title.setText("Operation")
        else:
            levels = self.pocket_levels
            self.operation_title.setText(f"Step {levels.after + 1:02d}   ·   {levels.feature}")
        if self.height_box is not None:
            self.height_box.setVisible(matches)
            for action, choice in zip(self.height_buttons, self.pocket_levels.choices):
                action.setEnabled(matches)
                action.setChecked(
                    matches and profile["z"] == choice.start and profile["depth"] == choice.depth
                )

    def fill_heights(self, index):
        """Apply both proposed values to the draft in one change. Update feature still commits."""
        action = self.height_buttons[index]
        if not action.isVisible() or not action.isEnabled():
            return
        try:
            if self.footprint(self.profile()) != self.pocket_profile:
                return
        except ValueError:
            return
        choice = self.pocket_levels.choices[index]
        start, depth = self.inputs["z"], self.inputs["depth"]
        with C.QSignalBlocker(start), C.QSignalBlocker(depth):
            start.setText(number(choice.start))
            depth.setText(number(choice.depth))
        self.changed.emit()

    def reposition(self, shape):
        """Keep the operation and pattern while dragging the draft."""
        if shape["shape"] != self.shape:
            return
        previous = {k: w.blockSignals(True) for k, w in self.inputs.items()}
        try:
            # A drag translates the numerical draft. Leave exact typed sizes
            # and angles untouched, including precision beyond the mouse grid.
            for key in ("x", "y"):
                if key in shape:
                    self.inputs[key].setText(number(shape[key]))
            if self.vertices and len(shape["points"]) == len(self.vertices):
                for xy, values in zip(self.vertices, shape["points"]):
                    for k, v in zip(xy, values):
                        self.inputs[k].setText(number(v))
        finally:
            for k, w in self.inputs.items():
                w.blockSignals(previous[k])
        self.changed.emit()

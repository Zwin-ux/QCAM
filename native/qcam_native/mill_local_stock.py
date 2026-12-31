"""Enter dimensions for a temporary vertical flat-cutter stock study."""
from math import hypot

from qcam_core.mill_local_stock import Setup

from .design import MATERIAL
from .qt_compat import Qt, QtWidgets as W
from .setup_widgets import WorkspaceDialog, action, box, label, rule


class StockDialog(WorkspaceDialog):
    def __init__(self, owner, setup=None, *, arcs=False, varying=False):
        super().__init__(owner)
        self.setWindowTitle("Set temporary stock")
        self.setObjectName("temporaryStock")
        self.setStyleSheet(MATERIAL.style("""
            QDialog#temporaryStock QPushButton#main {background:$primary;color:white}
            QDialog#temporaryStock QPushButton#main:focus {border:1px solid $focus}
        """))
        self.resize(506 if arcs else 480, 508 if arcs else 420)
        self.setup = None
        self.clear_requested = False
        col = box(self, margins=(20, 16, 20, 14), spacing=10)
        col.addWidget(label("Set temporary stock", "big"))
        col.addWidget(label("Enter the blank in program XYZ. The estimate follows assessed feeds "
                            "with one vertical flat cutter.", "muted", True))

        grid = W.QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(6)
        for i, axis in enumerate("XYZ", 1):
            grid.addWidget(label(f"{axis} (mm)", "muted"), 0, i)
            grid.setColumnStretch(i, 1)
        self.minimum = self._bound(grid, 1, "Min", setup.lo if setup else (None,) * 3)
        self.maximum = self._bound(grid, 2, "Max", setup.hi if setup else (None,) * 3)
        col.addLayout(grid)

        tools = W.QGridLayout()
        tools.setContentsMargins(0, 0, 0, 0)
        tools.setSpacing(6)
        self.diameter = self._field("Vertical flat cutter diameter in mm", setup.diameter if setup else None)
        tools.addWidget(label("Cutter diameter (mm)"), 0, 0)
        tools.addWidget(self.diameter, 0, 1)
        self.spacing = W.QComboBox()
        self.spacing.setAccessibleName("Maximum sample spacing in mm")
        for number in (125, 250, 500, 1000):
            self.spacing.addItem(f"{number / 1000:g} mm", number)
        self.spacing.setCurrentIndex(self.spacing.findData(setup.pitch if setup else 250))
        tools.addWidget(label("Max sample spacing"), 1, 0)
        tools.addWidget(self.spacing, 1, 1)
        tools.setColumnStretch(1, 1)
        col.addLayout(tools)

        self.interpolate = None
        if arcs:
            self.interpolate = W.QCheckBox("Include interpolated XY arcs")
            self.interpolate.setChecked(bool(setup and setup.interpolate_xy))
            description = ("Some radii change between endpoints. " if varying else "")
            description += "This estimate follows Create Mill’s drawn curve. Actual motion is unknown."
            self.interpolate.setAccessibleDescription(description)
            col.addWidget(self.interpolate)
            col.addWidget(label(description, "muted", True))
            self.interpolate.toggled.connect(self._refresh)

        self.grid_summary = label("", "", True)
        self.grid_summary.setAccessibleName("Estimated sample grid")
        col.addWidget(self.grid_summary)
        self.issue = label("", "warning", True)
        self.issue.hide()
        col.addWidget(self.issue)
        col.addWidget(label("This preview stays in this session. Saved reviews and receipts omit the entered "
                            "setup and its estimates.", "muted", True))
        col.addStretch(1)
        col.addWidget(rule())
        buttons = box(horizontal=True)
        self.clear = action("Clear stock", self._clear, "line")
        self.clear.setEnabled(setup is not None)
        self.cancel = action("Cancel", self.reject, "line")
        self.preview = action("Preview stock", self._submit, "main")
        self.preview.setDefault(True)
        buttons.addWidget(self.clear)
        buttons.addStretch(1)
        buttons.addWidget(self.cancel)
        buttons.addWidget(self.preview)
        col.addLayout(buttons)
        fields = (*self.minimum, *self.maximum, self.diameter, self.spacing)
        if self.interpolate is not None:
            fields += (self.interpolate,)
        fields += (self.clear, self.cancel, self.preview)
        for before, after in zip(fields, fields[1:]):
            self.setTabOrder(before, after)
        for field in (*self.minimum, *self.maximum, self.diameter):
            field.textChanged.connect(self._refresh)
        self.spacing.currentIndexChanged.connect(self._refresh)
        self._refresh()
        self.minimum[0].setFocus()

    @staticmethod
    def _field(name, value):
        field = W.QLineEdit()
        field.setAccessibleName(name)
        field.setMaxLength(32)
        field.setAlignment(Qt.AlignRight)
        if value is not None:
            field.setText(repr(value))
        return field

    def _bound(self, grid, row, name, values):
        grid.addWidget(label(name), row, 0)
        fields = []
        for col, (axis, value) in enumerate(zip("XYZ", values), 1):
            field = self._field(f"{name} {axis} in mm", value)
            grid.addWidget(field, row, col)
            fields.append(field)
        return tuple(fields)

    @staticmethod
    def _number(field, focus):
        try:
            return float(field.text())
        except ValueError:
            if focus:
                field.setFocus()
            raise ValueError(f"Enter a number for {field.accessibleName()}.") from None

    def _read(self, *, submit=False):
        self.issue.hide()
        self.grid_summary.clear()
        fields = (*self.minimum, *self.maximum, self.diameter)
        if not submit and any(not field.text().strip() for field in fields):
            self.grid_summary.setText("Enter all seven dimensions to see the sample grid.")
            return None
        try:
            proposal = Setup(tuple(self._number(field, submit) for field in self.minimum),
                             tuple(self._number(field, submit) for field in self.maximum),
                             self._number(self.diameter, submit), self.spacing.currentData(),
                             interpolate_xy=bool(self.interpolate and self.interpolate.isChecked()))
        except ValueError as exc:
            self.issue.setText(str(exc))
            self.issue.show()
            return None
        if submit and self.interpolate is not None and not proposal.interpolate_xy:
            self.interpolate.setFocus()
            return None
        return proposal

    def _refresh(self):
        proposal = self._read()
        self.preview.setEnabled(proposal is not None and
                                (self.interpolate is None or proposal.interpolate_xy))
        if proposal is None:
            return
        cols, rows = proposal.grid
        width, length, _ = proposal.spans
        dx, dy = width / cols, length / rows
        self.grid_summary.setText(f"{cols:,} × {rows:,} samples   ·   XY step ≈ {dx:.5g} × {dy:.5g} mm")
        if proposal.diameter < hypot(dx, dy):
            self.issue.setText("The cutter can pass between samples. A finer grid may show more detail.")
            self.issue.show()

    def _submit(self):
        self.setup = self._read(submit=True)
        if self.setup is not None:
            self.accept()

    def _clear(self):
        self.clear_requested = True
        self.accept()

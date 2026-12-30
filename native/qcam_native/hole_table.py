"""Compare indexed bores, stepped openings and verified slots in one STEP solid."""
from dataclasses import dataclass
from enum import Enum, auto
from math import dist
from html import escape

from qcam_core import openings, part_review, slot_coordinates, stepped_profiles
from .design import PLATE, RAIL_BREAK, WARNING
from .qt_compat import Qt, QtCore as C, QtGui as G, QtWidgets as W, QShortcut
from .region_canvas import ProfileSection
from .region_panel import RegionDialog
from .setup_widgets import WorkspaceDialog, action, box, group, label
from .studio import decorate, icon


_HOLE_KINDS = ("Through hole", "Blind hole")
_ORIGIN = (0., 0., 0.)
_MISSING = "—"
_REOPEN = "The part or its feature references changed. Reopen the Hole table for the current STEP."
_REINDEX = "The loaded STEP and its feature index could not be verified. Reopen the STEP and try again."
_PROFILE_REOPEN = "Stepped profile evidence could not be verified. Reopen the original STEP and try again."
_SLOT_REOPEN = "Slot evidence changed. Reopen the Hole table for the current STEP."
_BORE_WIDTHS = (51, 168, 77, 87, 103, 103, 103)
_PROFILE_WIDTHS = (142, 84, 84, 102, 94, 94, 94)
_SLOT_WIDTHS = (118, 84, 120, 96, 96, 96, 96)
_BORES, _PROFILES, _SLOTS = "bores", "profiles", "slots"


@dataclass(frozen=True)
class _Row:
    number: int
    label: str
    opening: openings.Opening

    @property
    def key(self):
        return self.opening.key

    @property
    def marker(self):
        return f"#{self.number}"

    @property
    def supported(self):
        return self.opening.kind in _HOLE_KINDS and not self.opening.reason

    @property
    def faces(self):
        return tuple(f"F{i + 1}" for i in self.opening.faces)


@dataclass(frozen=True)
class _ModeState:
    selected: str | None = None
    query: str = ""
    datum: str | None = None
    precision: bool = False


def _model(window):
    doc = window.doc
    if (doc is None or window.mode != "setup" or not window.brief_active
            or window.simulation.active or window.pages.currentWidget() is not window.editor
            or doc.view != "model" or doc.fixture is not None):
        return None
    body = doc.primary
    if body.key.startswith("step:") and not body.assembly_v2 and "components" not in body.mesh:
        return body
    return None


def _can_browse(window):
    return not (window.job or window.publication is not None or window.draft or window.tools.pair.active)


def button(window):
    control = action("Holes && slots", lambda: show_table(window),
                     tip="Hole table · Bore coordinates and slot coordinates in model millimetres")
    control.setAccessibleName("Hole table")
    control.hide()
    return decorate(control, "bore", PLATE.indicator, 18)


def sync(window):
    body = _model(window)
    control = window.tools.holes
    control.setVisible(body is not None)
    control.setEnabled(body is not None and _can_browse(window))
    window.brief.slot_summary.sync()
    compact = (window.width() < RAIL_BREAK and window.inspector_button.isChecked()
               and not window.tools.annotations.isHidden())
    window.tools.adapt_measurements(compact and body is not None)
    dialog = W.QApplication.activeModalWidget()
    if isinstance(dialog, HoleTable) and dialog.parentWidget() is window:
        dialog._sync_slot_owner()


def _verified(body):
    """Rebuild the existing review index and derive evidence from this exact STEP."""
    try:
        loaded = body.index
        current = part_review.index_part(body.mesh, body.key)
        if (loaded.source_key != body.key or current.source_key != body.key
                or current.geometry_digest != loaded.geometry_digest or current.items != loaded.items):
            raise ValueError
        rows = {}
        for number, opening in enumerate(openings.scan_openings(body), 1):
            if opening.kind not in (*_HOLE_KINDS, "Bore segment"):
                continue
            item = current.items[opening.key]
            if item.face_ids != opening.faces:
                raise ValueError
            rows[opening.key] = _Row(number, item.label, opening)
        return current.geometry_digest, rows
    except (ArithmeticError, IndexError, KeyError, TypeError, ValueError):
        raise ValueError(_REINDEX) from None


def _linked(window, row):
    """Require one exact Geometry record before using the inspector's selection path."""
    opening = row.opening
    features = window.brief.features
    if not isinstance(features, (list, tuple)) or any(not isinstance(record, dict) for record in features):
        return False
    records = [record for record in features if record.get("key") == opening.key]
    if len(records) != 1 or opening.key not in window.items:
        return False
    record = records[0]
    faces = record.get("face_ids")
    sizes = record.get("dimensions_mm")
    return (record.get("label") == row.label and record.get("kind") == opening.kind
            and isinstance(faces, (tuple, list)) and all(type(i) is int for i in faces)
            and tuple(faces) == opening.faces and isinstance(sizes, dict)
            and sizes.get("diameter") == opening.diameter and sizes.get("depth") == opening.depth)


def _number(value, *, signed=False):
    text = f"{value:.5f}".rstrip("0").rstrip(".")
    if text in ("0", "-0"):
        return "0"
    return "+" + text if signed and value > 0 else text


def _full(value, *, signed=False):
    if value == 0:
        return "0"
    return f"+{value}" if signed and value > 0 else str(value)


def _vector(values, fmt):
    return "(" + ", ".join(map(fmt, values)) + ")"


def _matches(terms, row, values):
    search = " ".join((*values, f"Ø{values[2]}", row.opening.reason,
                       "" if row.supported else "unresolved")).casefold()
    identifiers = {row.marker, *(face.casefold() for face in row.faces)}
    for term in terms:
        exact = term.startswith("#") or (term.startswith("f") and term[1:].isdecimal())
        if term not in (identifiers if exact else search):
            return False
    return True


def _profile_matches(terms, profile, values):
    if not terms:
        return True
    search = " ".join((*values, f"Ø{values[1]}", f"Ø{values[2]}",
                       *(_number(stage.depth_mm) for stage in profile.stages))).casefold()
    if profile.included_angle_deg is not None:
        search += f" {_number(profile.included_angle_deg)}°"
    faces = {f"f{face + 1}" for face in profile.faces}
    return all(term in (faces if term.startswith("f") and term[1:].isdecimal() else search)
               for term in terms)


def _face_labels(entry):
    return tuple(f"F{face + 1}" for face in entry.faces)


def _slot_matches(terms, entry, values):
    search = " ".join(values).casefold()
    faces = {face.casefold() for face in _face_labels(entry)}
    return all(term in (faces if term.startswith("f") and term[1:].isdecimal() else search)
               for term in terms)


def _slot_columns(reading):
    entry = reading.entry
    relative = reading.datum is not None
    return (entry.kind, _number(entry.width_mm), _number(entry.length_mm),
            *(_number(value, signed=relative) for value in reading.delta_mm),
            _number(reading.distance_mm) if relative else _MISSING, ", ".join(_face_labels(entry)))


class HoleTable(WorkspaceDialog):
    """A read-only presentation of a single indexed STEP body."""

    def __init__(self, window):
        body = _model(window)
        if body is None or not _can_browse(window):
            raise ValueError("Open one STEP in Design model view to inspect its bores.")
        super().__init__(window)
        self.selection = None
        self._window = window
        self._body = body
        self._document = window.doc
        self._epoch = window.review_epoch
        self._viewport = window.viewport
        self._viewport_mesh = window.viewport._mesh
        self._generation = window.generation
        self._source_key = body.key
        self._geometry, self._rows = _verified(body)
        self._preferred = window.doc.selection
        self._visible = []
        self._blocked = ""
        self._mode = _BORES
        self._mode_state = {}
        self._profile_error = ""
        self._profile_blocked = False
        self._profiles = None
        self._datums = {}
        self.slot_table = None
        self.slot_reading = None
        self._slot_readings = {}
        self._slot_error = ""
        self._cam_request = None
        try:
            profiles = stepped_profiles.verified(body)
            if profiles:
                self._datums = {datum.key: datum for datum in stepped_profiles.datums(body, profiles)}
            self._profiles = profiles
        except ValueError:
            self._profile_error = _PROFILE_REOPEN

        self.setWindowTitle("Hole table")
        self.resize(min(window.width() - 64, 940), min(window.height() - 64, 660))
        layout = box(self, margins=(16, 14, 16, 14))
        heading = box(horizontal=True)
        layout.addLayout(heading)
        heading.addWidget(label("Hole table", "big"))
        self.bores = action("Indexed bores", lambda: self._switch_mode(_BORES), "line")
        self.stepped = action(f"Stepped profiles ({len(self._profiles or ())})",
                              lambda: self._switch_mode(_PROFILES), "line")
        self.stepped.setAccessibleName("Stepped profiles")
        self.slots = action("Slots", lambda: self._switch_mode(_SLOTS), "line")
        heading.addWidget(self.bores)
        heading.addWidget(self.stepped)
        heading.addWidget(self.slots)
        self._modes = group([self.bores, self.stepped, self.slots])
        self.bores.setChecked(True)
        self.stepped.setVisible(bool(self._profiles))
        heading.addStretch()
        supported = sum(row.supported for row in self._rows.values())
        self._supported = label(f"{supported} supported", "result" if supported else "muted")
        heading.addWidget(self._supported)
        unresolved = len(self._rows) - supported
        self._unresolved = label(f"{unresolved} unresolved" if unresolved else "", "warning")
        heading.addWidget(self._unresolved)
        self._unresolved.setVisible(bool(unresolved))

        self._source = label("", "muted")
        self._source.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Preferred)
        self._source.setToolTip(escape(f"{body.name}\nSTEP SHA-256 {body.key[5:]}\n"
                                       f"Indexed geometry SHA-256 {self._geometry}"))
        layout.addWidget(self._source)
        self._show_source()
        layout.addWidget(label("Entry centers in model axes · All lengths in mm", "muted", True))

        controls = box(horizontal=True)
        self.query = W.QLineEdit()
        self.query.setClearButtonEnabled(True)
        self.query.addAction(icon("search"), W.QLineEdit.LeadingPosition)
        controls.addWidget(self.query, 1)
        datum_label = label("Datum", "muted")
        self.datum = W.QComboBox()
        self.datum.setAccessibleName("Coordinate datum")
        self.datum.setSizeAdjustPolicy(W.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.datum.setMinimumContentsLength(19)
        self.datum.setMaximumWidth(270)
        datum_label.setBuddy(self.datum)
        controls.addWidget(datum_label)
        controls.addWidget(self.datum)
        layout.addLayout(controls)

        table = self.table = W.QTableWidget(0, 8)
        table.setSelectionBehavior(W.QAbstractItemView.SelectRows)
        table.setSelectionMode(W.QAbstractItemView.SingleSelection)
        table.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
        table.setTabKeyNavigation(False)
        table.setWordWrap(False)
        table.setShowGrid(False)
        table.setAlternatingRowColors(True)
        table.setStyleSheet(PLATE.style(
            "QTableWidget{selection-background-color:$checked;selection-color:$indicator}"
            "QTableWidget::item{padding:0 5px}"
            "QTableWidget:focus{border:1px solid $focus}"))
        table.verticalHeader().hide()
        table.verticalHeader().setDefaultSectionSize(27)
        table.horizontalHeader().setSectionResizeMode(7, W.QHeaderView.Stretch)
        layout.addWidget(table, 1)

        self._status = label("", "muted", True)
        self._status.hide()
        layout.addWidget(self._status)
        evidence = box(horizontal=True)
        evidence.addWidget(label("Selected entry", "heading"), 1)
        self.precision = W.QCheckBox("Full precision")
        self.precision.setToolTip("Show unrounded reader values in the selected record")
        self.precision.setFocusPolicy(Qt.StrongFocus)
        self.precision.toggled.connect(self._show_detail)
        evidence.addWidget(self.precision)
        layout.addLayout(evidence)
        self.detail = W.QPlainTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setTabChangesFocus(True)
        self.detail.setStyleSheet("QPlainTextEdit{background:#f5f8fc;padding:5px 8px}")
        self.detail.setMinimumHeight(126)
        self.detail.setMaximumHeight(155)
        detail = box(horizontal=True, spacing=8)
        self.profile_section = ProfileSection()
        detail.addWidget(self.profile_section)
        detail.addWidget(self.detail, 1)
        layout.addLayout(detail)

        footer = box(horizontal=True)
        self._scope = label("", "muted", True)
        footer.addWidget(self._scope, 1)
        cancel = action("Cancel", self.reject, "line")
        self.show_feature = action("Show feature", self.accept, "main")
        self.show_cam = action("Show in CAM", self.accept, "main")
        self.show_cam.setEnabled(False)
        if self._profiles:
            # Keep both captions legible on the first frame of a mode switch.
            self.show_feature.setMinimumWidth(max(140, self.show_feature.fontMetrics().horizontalAdvance(
                "Inspect profile") + 36))
        footer.addWidget(cancel)
        footer.addWidget(self.show_feature)
        footer.addWidget(self.show_cam)
        layout.addLayout(footer)
        tab_order = (self.bores, self.stepped, self.slots, self.query, self.datum, table,
                     self.precision, self.detail, cancel, self.show_feature, self.show_cam)
        for first, second in zip(tab_order, tab_order[1:]):
            self.setTabOrder(first, second)

        self._find_shortcut = QShortcut(G.QKeySequence("Ctrl+F"), self)
        self._find_shortcut.activated.connect(self._find)
        self.query.installEventFilter(self)
        table.installEventFilter(self)
        self._mode_controls()
        self.query.textChanged.connect(self._refresh)
        self.datum.currentIndexChanged.connect(self._datum_changed)
        self.datum.activated.connect(self._datum_accepted)
        table.currentCellChanged.connect(self._remember)
        table.cellClicked.connect(self._remember)
        table.cellDoubleClicked.connect(self._double_click)
        self._refresh()
        (table if self._visible else self.query).setFocus(Qt.TabFocusReason)

    def _mode_controls(self):
        self.datum.clear()
        self.datum.addItem("Model origin", None)
        if self._mode == _SLOTS:
            self.query.setAccessibleName("Search slot coordinates")
            self.query.setPlaceholderText("Find type, size, coordinate or F28")
            self.table.setAccessibleName("Verified slots in model millimetres")
            self.detail.setAccessibleName("Selected slot rim, axis, depth and owned faces")
            self._scope.setText("Reference rim centers. The datum applies only to this table.")
            widths = _SLOT_WIDTHS
            if self.slot_table is not None:
                for entry in self.slot_table.datums:
                    face = _face_labels(entry)[0]
                    if entry.width_mm is None:
                        caption = f"Bore entry {face} · {entry.kind}"
                    else:
                        caption = f"{entry.kind} · {face}"
                    self.datum.addItem(caption, entry.key)
        elif self._mode == _PROFILES:
            self.query.setAccessibleName("Search stepped profiles")
            self.query.setPlaceholderText("Find type, diameter, coordinate or F32")
            self.table.setAccessibleName("Verified stepped profiles in model millimetres")
            self.detail.setAccessibleName("Selected profile stages, axis and datum")
            self._scope.setText("Geometry of the original STEP. The datum applies only to this table.")
            self.show_feature.setText("Inspect profile")
            widths = _PROFILE_WIDTHS
            for profile in self._profiles:
                self.datum.addItem(f"F{profile.faces[0] + 1} · Wide entry · {profile.kind}", profile.key)
        else:
            self.query.setAccessibleName("Search bore coordinates")
            self.query.setPlaceholderText("Find #12, F32, diameter, coordinate or reason")
            self.table.setAccessibleName("Bores and unresolved bore candidates in model millimetres")
            self.detail.setAccessibleName("Selected bore entry, axis and indexed faces")
            self._scope.setText("Recognized bores only. Slots and pockets are omitted. "
                                "The datum applies only to this table.")
            self.show_feature.setText("Show feature")
            widths = _BORE_WIDTHS
        if self._mode != _SLOTS:
            for key, row in self._rows.items():
                if row.supported and (self._mode == _BORES or key in self._datums):
                    caption = (f"{row.marker} · Bore entry · {row.faces[0]}" if self._mode == _PROFILES
                               else f"{row.marker} {row.label}")
                    self.datum.addItem(caption, key)
        self._datum_keys = tuple(self.datum.itemData(i) for i in range(self.datum.count()))
        for i in range(self.datum.count()):
            self.datum.setItemData(i, escape(self.datum.itemText(i)), Qt.ToolTipRole)
        minimum, maximum = {_BORES: (126, 155), _PROFILES: (166, 176), _SLOTS: (144, 168)}[self._mode]
        self.detail.setMinimumHeight(minimum)
        self.detail.setMaximumHeight(maximum)
        self.show_feature.setAccessibleName(self.show_feature.text())
        self.show_feature.setVisible(self._mode != _SLOTS)
        self.show_cam.setVisible(self._mode == _SLOTS)
        self.show_cam.setEnabled(False)
        self._supported.setVisible(self._mode == _BORES)
        self._unresolved.setVisible(self._mode == _BORES and bool(self._unresolved.text()))
        for column, width in enumerate(widths):
            self.table.setColumnWidth(column, width)

    def _switch_mode(self, mode):
        if self._mode == mode or (mode == _PROFILES and not self._profiles):
            return
        row = self._selected()
        self._mode_state[self._mode] = _ModeState(
            row.key if row is not None else self._preferred, self.query.text(),
            self.datum.currentData(), self.precision.isChecked())
        if mode == _SLOTS and not self._slot_error:
            if not self._owner_current():
                self._discard_slots()
            elif self.slot_table is None:
                try:
                    self.slot_table = slot_coordinates.Table(self._body)
                except ValueError:
                    self._discard_slots()
        state = self._mode_state.get(mode)
        if state is None:
            state = _ModeState()
            if mode == _PROFILES:
                link = stepped_profiles.member(self._profiles, row.opening.faces) if row else None
                state = _ModeState((link[0] if link else self._profiles[0]).key)
            elif mode == _SLOTS and self.slot_table and self.slot_table.entries:
                state = _ModeState(self.slot_table.entries[0].key)
        self._mode = mode
        self.slot_reading = None
        self._preferred = state.selected
        self._visible = []
        with C.QSignalBlocker(self.query), C.QSignalBlocker(self.datum), C.QSignalBlocker(self.precision):
            self._mode_controls()
            self.query.setText(state.query)
            self.datum.setCurrentIndex(0 if state.datum is None else self.datum.findData(state.datum))
            self.precision.setChecked(state.precision)
        self._datum_changed()

    def _datum_accepted(self, *_):
        C.QTimer.singleShot(0, self, lambda: self.restore_after_popup(self.datum))

    def _datum_changed(self, *_):
        if self._mode == _SLOTS and self.slot_table is not None and not self._slot_error:
            try:
                if not self._owner_current():
                    raise ValueError(_SLOT_REOPEN)
                key = self.datum.currentData()
                datum = self.slot_table.entry(key) if key is not None else None
                readings = self.slot_table.rows(datum)
                self._slot_readings = {reading.entry.key: reading for reading in readings}
            except ValueError:
                self._discard_slots()
        self._refresh()

    def _show_source(self):
        identity = f"    ·    STEP {self._source_key[5:17]}    ·    Geometry {self._geometry[:12]}"
        metrics = self._source.fontMetrics()
        available = max(60, self.width() - 32 - metrics.horizontalAdvance(identity))
        name = metrics.elidedText(self._body.name, Qt.ElideMiddle, available)
        self._source.setText(name + identity)
        self._source.setAccessibleName(self._body.name + identity)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "_source"):
            self._show_source()

    def _selected(self):
        position = self.table.currentRow()
        item = self.table.item(position, 0) if position >= 0 else None
        if item is not None and position < len(self._visible):
            row = self._visible[position]
            if item.data(Qt.UserRole) == row.key:
                return row
        return None

    def _origin(self):
        datum = self._rows.get(self.datum.currentData())
        return datum.opening.center if datum else _ORIGIN

    def _columns(self, row, origin, relative):
        opening = row.opening
        if row.supported:
            sizes = (_number(opening.diameter), _number(opening.depth))
            coordinates = tuple(_number(value - base, signed=relative)
                                for value, base in zip(opening.center, origin))
        else:
            sizes = (_MISSING,) * 2
            coordinates = (_MISSING,) * 3
        return (str(row.number), row.label, *sizes, *coordinates, ", ".join(row.faces))

    def _profile_datum(self):
        index = self.datum.currentIndex()
        if not 0 <= index < len(self._datum_keys):
            raise ValueError(_PROFILE_REOPEN)
        key = self._datum_keys[index]
        return self._datums[key] if key is not None else None

    def _profile_columns(self, profile, datum):
        entry, pilot = profile.stages
        xyz, _ = stepped_profiles.coordinates(profile, datum)
        return (profile.kind.capitalize(), _number(entry.start_diameter_mm), _number(pilot.start_diameter_mm),
                _number(profile.depth_mm), *(_number(value, signed=datum is not None) for value in xyz),
                ", ".join(f"F{face + 1}" for face in profile.faces))

    def _refresh(self, *_):
        terms = self.query.text().casefold().split()
        relative = self.datum.currentIndex() != 0
        axes = ("ΔX", "ΔY", "ΔZ") if relative else ("X", "Y", "Z")
        selected = self._selected()
        visible = []
        matches = []
        numbers = (0, 2, 3, 4, 5, 6) if self._mode == _BORES else range(1, 7)
        if self._mode == _SLOTS:
            headers = ("Type", "Width", "Overall length", *axes, "3D mm", "Faces")
            for reading in self._slot_readings.values():
                entry = reading.entry
                values = _slot_columns(reading)
                if _slot_matches(terms, entry, values):
                    visible.append(entry)
                    matches.append(values)
        elif self._mode == _PROFILES:
            headers = ("Type", "Entry Ø", "Pilot Ø", "Total depth", *axes, "Faces")
            try:
                datum = self._profile_datum()
                for profile in self._profiles:
                    values = self._profile_columns(profile, datum)
                    if _profile_matches(terms, profile, values):
                        visible.append(profile)
                        matches.append(values)
            except ValueError:
                self._profile_blocked = True
                visible.clear()
                matches.clear()
        else:
            headers = ("#", "Feature", "Ø", "Depth", *axes, "Faces")
            origin = self._origin()
            for row in self._rows.values():
                values = self._columns(row, origin, relative)
                if _matches(terms, row, values):
                    visible.append(row)
                    matches.append(values)
        caption = self.datum.currentText()
        self.datum.setAccessibleDescription(caption)
        self.datum.setToolTip(escape(caption + "\nCompare centers using the same model axes"))
        self.table.setUpdatesEnabled(False)
        try:
            with C.QSignalBlocker(self.table):
                self.table.setHorizontalHeaderLabels(headers)
                if self._mode == _SLOTS:
                    self.table.setCurrentCell(-1, -1)
                self.table.clearContents()
                self.table.setRowCount(len(visible))
                for i, (row, values) in enumerate(zip(visible, matches)):
                    for column, text in enumerate(values):
                        item = W.QTableWidgetItem(text)
                        item.setToolTip(escape(text))
                        if column == 0:
                            item.setData(Qt.UserRole, row.key)
                        if column in numbers:
                            item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                        if self._mode == _BORES and column == 1 and not row.supported:
                            reason = f"Unresolved · {row.opening.reason}"
                            item.setForeground(G.QColor(WARNING))
                            item.setToolTip(escape(reason))
                            item.setData(Qt.AccessibleDescriptionRole, reason)
                        self.table.setItem(i, column, item)
                self._visible = visible
                if visible:
                    self._restore_row(selected)
        finally:
            self.table.setUpdatesEnabled(True)
        self._show_detail()

    def _restore_row(self, previous):
        indices = {row.key: index for index, row in enumerate(self._visible)}
        target = indices.get(self._preferred)
        if self._mode == _SLOTS:
            if target is not None:
                self.table.setCurrentCell(target, 0)
            return
        if target is None and previous is not None:
            target = indices.get(previous.key)
        if target is None:
            target = 0 if self._mode == _PROFILES else next(
                (i for i, row in enumerate(self._visible) if row.supported), 0)
        self.table.setCurrentCell(target, 0)

    def _remember(self, *_):
        row = self._selected()
        if row is not None:
            self._preferred = row.key
        self._show_detail()

    def _show_detail(self):
        if self._mode == _SLOTS:
            self._show_slot_detail()
            return
        if self._mode == _PROFILES:
            self._show_profile_detail()
            return
        self.profile_section.present()
        row = self._selected()
        self.show_feature.setEnabled(row is not None and row.supported and not self._blocked)
        feedback = self._blocked or self._profile_error
        if not (self._blocked or self._profile_error):
            if not self._rows:
                feedback = "No supported holes or unresolved bore candidates were found."
            elif row is None:
                feedback = "No matching entries. Clear the search to see the bore records."
        self._feedback(feedback)
        self.precision.setEnabled(row is not None and row.supported)
        if row is None:
            self.detail.clear()
            return
        opening = row.opening
        fmt = _full if self.precision.isChecked() else _number
        origin = f"Datum origin · {self.datum.currentText()} · {_vector(self._origin(), fmt)} mm"
        lines = [f"{row.marker} {row.label}"]
        if row.supported:
            wall = f"Wall {row.faces[0]}"
            evidence = ("Two closed rims" if opening.kind == "Through hole"
                        else f"Closed entry rim · Verified flat floor {row.faces[1]}")
            lines += [
                f"{evidence} · {wall}",
                f"Ø{fmt(opening.diameter)} mm · Depth {fmt(opening.depth)} mm",
                f"Absolute entry XYZ · {_vector(opening.center, fmt)} mm",
                f"Outward axis XYZ · {_vector(opening.axis, fmt)}",
                origin,
            ]
            if self.datum.currentData() is not None:
                spacing = dist(self._origin(), opening.center)
                lines.append(f"Entry spacing from datum · {fmt(spacing)} mm (3D)")
        else:
            lines += [f"Unresolved · {opening.reason}", f"Indexed faces · {', '.join(row.faces)}",
                      f"Entry, outward axis, diameter and depth · {_MISSING}", origin]
        self.detail.setPlainText("\n".join(lines))

    def _owner_current(self):
        window = self._window
        viewport = window.viewport
        return (self.parentWidget() is window and window.isVisible()
                and window.doc is self._document and window.review_epoch == self._epoch
                and window.generation == self._generation and viewport.generation == self._generation
                and viewport is self._viewport and viewport.window() is window
                and viewport._mesh is not None and viewport._mesh is self._viewport_mesh
                and viewport._mode == "model" and _model(window) is self._body
                and self._body.key == self._source_key)

    def _discard_slots(self):
        # The old Body can still validate in isolation after document
        # replacement. Drop its handles and measurements even in another mode.
        self._slot_error = _SLOT_REOPEN
        self.slot_table = self.slot_reading = self._cam_request = None
        self._slot_readings.clear()
        self._mode_state.pop(_SLOTS, None)
        self.show_cam.setEnabled(False)
        if self._mode == _SLOTS:
            with C.QSignalBlocker(self.datum):
                self.datum.clear()
                self.datum.addItem("Model origin", None)
            self._datum_keys = (None,)

    def _sync_slot_owner(self):
        if self.slot_table is not None and not self._owner_current():
            self._discard_slots()
            if self._mode == _SLOTS:
                self._refresh()

    def _slot_selection(self, table, entry):
        return (self._mode == _SLOTS and not self._slot_error and self.slot_table is table
                and self.slot_reading is not None and self.slot_reading.entry is entry
                and self._selected() is entry)

    def _start_slot(self, table, entry):
        if (table.body is not self._body or table.entry(entry.key) is not entry
                or not self._owner_current()):
            raise ValueError(_SLOT_REOPEN)
        self.slot_table = table
        self._mode_state[_SLOTS] = _ModeState(entry.key)
        self.slots.setChecked(True)
        self._switch_mode(_SLOTS)
        if not self._slot_selection(table, entry):
            raise ValueError(_SLOT_REOPEN)
        self.table.setFocus(Qt.TabFocusReason)

    def showEvent(self, event):
        super().showEvent(event)
        if self._mode == _SLOTS:
            # showEvent can precede registration as the live modal. Keep the
            # action disabled until the dialog owns the slot request.
            C.QTimer.singleShot(0, self, self._refresh_slot_offer)
            item = self.table.currentItem()
            if item is not None:
                self.table.scrollToItem(item, W.QAbstractItemView.PositionAtCenter)

    def _refresh_slot_offer(self):
        if (self._mode == _SLOTS and self.isVisible()
                and W.QApplication.activeModalWidget() is self):
            self._show_slot_detail()

    def _slot_offer(self):
        from . import opening_navigation

        return opening_navigation.offer_slot(self._window, self.slot_table, self.slot_reading.entry)

    def _slot_feedback(self, request, reason):
        self.show_cam.setEnabled(request is not None)
        tip = reason if request is None else f"Open CAM opening #{request.link.index + 1}"
        self.show_cam.setToolTip(escape(tip))
        self.show_cam.setAccessibleDescription(tip)
        self._feedback(reason)

    def _show_slot_detail(self):
        self.profile_section.present()
        if not self._slot_error and not self._owner_current():
            self._discard_slots()
            self._refresh()
            return
        entry = self._selected()
        reading = self.slot_reading = (self._slot_readings.get(entry.key)
                                       if entry is not None and not self._slot_error else None)
        self.precision.setEnabled(reading is not None)
        if reading is None:
            self.detail.clear()
            if self._slot_error:
                reason = self._slot_error
            elif not self.slot_table.entries:
                reason = "No verified slots were found in this STEP."
            elif not self._visible:
                reason = "No matching slots. Clear the search to see the slot records."
            else:
                reason = "Select a matching slot to inspect its coordinates."
            self._slot_feedback(None, reason)
            return
        fmt = _full if self.precision.isChecked() else _number
        faces = _face_labels(entry)
        side = (f"Open side · Verified floor {faces[0]}" if entry.kind == "Blind slot"
                else "Recorded rim on this axis side")
        lines = [
            f"{entry.kind} · Width {fmt(entry.width_mm)} mm · Overall length {fmt(entry.length_mm)} mm"
            f" · Depth {fmt(entry.depth_mm)} mm",
            f"Reference rim center XYZ · {_vector(entry.center_mm, fmt)} mm",
            f"Outward axis XYZ · {_vector(entry.axis, fmt)} · {side}",
            f"Owned faces · {', '.join(faces)}",
        ]
        if reading.datum is not None:
            lines.append(f"Datum · {self.datum.currentText()}")
            delta = _vector(reading.delta_mm, lambda value: fmt(value, signed=True))
            lines.append(f"ΔXYZ · {delta} mm · 3D center distance {fmt(reading.distance_mm)} mm")
        self.detail.setPlainText("\n".join(lines))
        self._slot_feedback(*self._slot_offer())

    def _show_profile_detail(self):
        profile = self._selected()
        self.profile_section.present(profile if not self._profile_blocked else None)
        self.show_feature.setEnabled(profile is not None and not self._profile_blocked)
        self.precision.setEnabled(profile is not None)
        feedback = _PROFILE_REOPEN if self._profile_blocked else ""
        if profile is None or self._profile_blocked:
            self.detail.clear()
            self._feedback(feedback or "No matching profiles. Clear the search to see the stepped openings.")
            return
        self._feedback(feedback)
        fmt = _full if self.precision.isChecked() else _number
        entry, pilot = profile.stages
        entry_sizes = f"Ø{fmt(entry.start_diameter_mm)}"
        if entry.kind == "cone":
            entry_sizes += f" → Ø{fmt(entry.end_diameter_mm)}"
            transition = f"Included angle {fmt(profile.included_angle_deg)}°"
        else:
            transition = f"Shoulder F{profile.shoulder_face + 1}"
        datum = self._profile_datum()
        xyz, spacing = stepped_profiles.coordinates(profile, datum)
        lines = [
            f"{profile.kind.capitalize()} · Total depth {fmt(profile.depth_mm)} mm · {transition}",
            f"Entry wall F{entry.face + 1} · {entry_sizes} mm × {fmt(entry.depth_mm)} mm deep",
            f"Pilot wall F{pilot.face + 1} · Ø{fmt(pilot.start_diameter_mm)} mm × {fmt(pilot.depth_mm)} mm deep",
            f"Absolute entry XYZ · {_vector(profile.entry_mm, fmt)} mm",
            f"Outward axis XYZ · {_vector(profile.axis, fmt)}   ·   Entry plane F{profile.entry_face + 1}"
            f"   ·   Exit plane F{profile.exit_face + 1}",
            f"Datum origin · {self.datum.currentText()} · {_vector(datum.center if datum else _ORIGIN, fmt)} mm",
        ]
        if datum is not None:
            lines[1:1] = [f"Entry spacing from datum · {fmt(spacing)} mm (3D)",
                          f"Entry ΔXYZ · {_vector(xyz, fmt)} mm"]
        self.detail.setPlainText("\n".join(lines))

    def _feedback(self, text):
        self._status.setText(text)
        self._status.setVisible(bool(text))

    def _find(self):
        self.query.setFocus(Qt.ShortcutFocusReason)
        self.query.selectAll()

    def _escape(self):
        if self.query.text():
            self.query.clear()
            self.query.setFocus(Qt.ShortcutFocusReason)
        else:
            self.reject()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape and event.modifiers() == Qt.NoModifier:
            if not event.isAutoRepeat():
                self._escape()
            event.accept()
            return
        super().keyPressEvent(event)

    def _double_click(self, row, column):
        self.table.setCurrentCell(row, column)
        self.accept()

    def eventFilter(self, obj, event):
        if event.type() == C.QEvent.KeyPress and event.modifiers() in (Qt.NoModifier, Qt.KeypadModifier):
            if event.key() in (Qt.Key_Return, Qt.Key_Enter):
                if not event.isAutoRepeat():
                    self.accept()
                return True
            if obj is self.query and event.key() in (Qt.Key_Up, Qt.Key_Down):
                if self._visible:
                    step = 1 if event.key() == Qt.Key_Down else -1
                    row = min(max(0, self.table.currentRow() + step), len(self._visible) - 1)
                    self.table.setCurrentCell(row, 0)
                return True
        return super().eventFilter(obj, event)

    def _validate(self, key):
        window = self._window
        if (window.generation != self._generation or window.viewport.generation != self._generation
                or _model(window) is not self._body or self._body.key != self._source_key
                or not _can_browse(window)):
            raise ValueError(_REOPEN)
        geometry, rows = _verified(self._body)
        row = rows.get(key)
        if (geometry != self._geometry or row is None or not row.supported
                or row != self._rows.get(key) or not _linked(window, row)):
            raise ValueError(_REOPEN)
        return row

    def _validate_profile(self, profile):
        window = self._window
        if (W.QApplication.activeModalWidget() is not self or not self.isVisible() or not self._owner_current()
                or window.restoring or window.desk.busy or not _can_browse(window)):
            raise ValueError(_PROFILE_REOPEN)
        datum = self._profile_datum()
        if self.datum.currentData() != (datum.key if datum else None):
            raise ValueError(_PROFILE_REOPEN)
        current = stepped_profiles.verified(self._body)
        if current != self._profiles or profile not in current:
            raise ValueError(_PROFILE_REOPEN)
        if datum is not None:
            datums = stepped_profiles.datums(self._body, current)
            if datum not in datums:
                raise ValueError(_PROFILE_REOPEN)
            if datum.key.startswith("feature:"):
                row = self._rows.get(datum.key)
                if (row is None or not row.supported or row.opening.center != datum.center
                        or not _linked(window, row)):
                    raise ValueError(_PROFILE_REOPEN)
        stepped_profiles.coordinates(profile, datum)

    def _inspect_profile(self, profile):
        if self._profile_blocked:
            return
        dialog = None
        try:
            self._validate_profile(profile)
            dialog = RegionDialog(self, self._body, design=True)
            if not dialog.locate_profile(profile):
                raise ValueError(_PROFILE_REOPEN)
            dialog.exec()
        except ValueError:
            self._profile_blocked = True
            self._show_detail()
        finally:
            if dialog is not None:
                dialog.deleteLater()
                if W.QApplication.activeModalWidget() is self:
                    self.table.setFocus(Qt.OtherFocusReason)

    def accept(self):
        if self._mode == _SLOTS:
            self._sync_slot_owner()
            if self.slot_reading is not None:
                self._cam_request, reason = self._slot_offer()
                self._slot_feedback(self._cam_request, reason)
                if self._cam_request is not None:
                    super().accept()
            return
        row = self._selected()
        if row is None:
            if self._mode == _PROFILES and self._visible:
                self._profile_blocked = True
                self._show_detail()
            return
        if self._mode == _PROFILES:
            self._inspect_profile(row)
            return
        if self._blocked or not row.supported:
            return
        key = row.opening.key
        try:
            self._validate(key)
        except ValueError as error:
            self._blocked = str(error)
            self._show_detail()
            return
        self.selection = key
        super().accept()


def _restore_focus(window, invoking):
    if _model(window) is None or W.QApplication.activeModalWidget():
        return
    if (invoking is not None and (invoking is window.tools.holes or invoking is window.commands
            or invoking is window.brief.rows.get("through_slots"))
            and invoking.isVisibleTo(window) and invoking.isEnabled()):
        invoking.setFocus(Qt.OtherFocusReason)
    else:
        window.viewport.setFocus(Qt.OtherFocusReason)


class TableResult(Enum):
    APPLIED = auto()
    CANCELLED = auto()
    FAILED = auto()


def show_table(window, *, initial_slot=None, slot_query=""):
    if _model(window) is None or not _can_browse(window) or W.QApplication.activeModalWidget():
        return TableResult.FAILED
    invoking = window.focusWidget()
    try:
        dialog = HoleTable(window)
    except ValueError as error:
        window.message(str(error))
        return TableResult.FAILED
    try:
        if initial_slot is not None:
            dialog._start_slot(*initial_slot)
            if slot_query:
                dialog.query.setText(slot_query)
        if dialog.exec() != W.QDialog.Accepted:
            _restore_focus(window, invoking)
            return TableResult.CANCELLED
        if dialog._cam_request is not None:
            from . import opening_navigation

            opened = opening_navigation.activate(window, dialog._cam_request)
            if not opened:
                _restore_focus(window, invoking)
            return TableResult.APPLIED if opened else TableResult.FAILED
        key = dialog.selection
        try:
            row = dialog._validate(key)
        except ValueError as error:
            window.message(str(error))
            _restore_focus(window, invoking)
            return TableResult.FAILED

        viewport = window.viewport
        window.brief.open_detail("geometry", picked=key)
        if (window.doc.selection != key or viewport._faces != frozenset(row.opening.faces)):
            window.message(_REOPEN)
            _restore_focus(window, invoking)
            return TableResult.FAILED
        if not window.inspector_button.isChecked():
            window.inspector_button.setChecked(True)
            window.toggle_inspector()
            window.editor.layout().activate()
        viewport.frame_opening(row.opening)
        viewport.setFocus(Qt.OtherFocusReason)
        return TableResult.APPLIED
    finally:
        dialog.deleteLater()

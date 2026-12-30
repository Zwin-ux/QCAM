"""Temporary offsets inspector for one live Measure planes dialog."""

from collections import defaultdict
import re

from qcam_core import opening_offsets
from .design import PLATE
from .qt_compat import Qt, QtCore as C, QtWidgets as W
from .setup_widgets import action, box, label
from .studio import icon


_ON_PLANE = 0.00001
_FACE_TOKEN = re.compile(r"f[1-9][0-9]*")
_SINGLE_HEADERS = ("Opening", "Face", "Signed mm")
_TABLE_STYLE = PLATE.style("QTableWidget#openingOffsets:focus {border-color:$focus}")


def _face(face_id):
    return f"F{face_id + 1}"


def _number(value):
    return f"{value:.10g}" if value else "0"


def _xyz(vector):
    return ", ".join(map(_number, vector))


def _signed(value):
    return f"{value:+.10g}"


def _matches(entry, terms):
    return all(any(term == _face(face).casefold() for face in entry.faces)
               if _FACE_TOKEN.fullmatch(term) else term in entry.kind.casefold()
               for term in terms)


class OffsetPanel(W.QWidget):
    """Compare verified entry centers against one or two independently picked datums."""

    def __init__(self, session, validate, overlay, invalidate):
        super().__init__()
        self._session = session
        self._validate = validate
        self._overlay = overlay
        self._invalidate_dialog = invalidate
        self._loaded = False
        self._evidence = None
        self._message = ""
        self._pending_datum = None
        self._opening_query = ""
        self._has_matching_openings = False
        self._by_face = defaultdict(list)
        self._row_by_key = {}
        self.datum = self.second_datum = self.reading = self.second_reading = None

        col = box(self, spacing=6)
        actions = box(horizontal=True)
        self.datum_label = label("Datum · —", "heading")
        actions.addWidget(self.datum_label, 1)
        self.change_datum = action("Change datum", lambda: self._change(0), "line")
        self.clear = action("Clear", self._clear, "line")
        actions.addWidget(self.change_datum)
        actions.addWidget(self.clear)
        col.addLayout(actions)
        second_actions = box(horizontal=True)
        self.change_second = action("Add second datum", lambda: self._change(1), "line")
        self.remove_second = action("Remove second", self._remove_second, "line", "Remove second datum")
        second_actions.addWidget(self.change_second)
        second_actions.addWidget(self.remove_second)
        second_actions.addStretch()
        col.addLayout(second_actions)
        self.change_second.hide()
        self.remove_second.hide()

        card = W.QWidget()
        card.setObjectName("offsetReading")
        card.setSizePolicy(W.QSizePolicy.Preferred, W.QSizePolicy.Minimum)
        card.setStyleSheet("""
            QWidget#offsetReading { background:#f5f7fb; border:1px solid #dfe5ef; border-radius:6px }
        """)
        facts = box(card, margins=(10, 7, 10, 8), spacing=3)
        self._selected = label("Opening · —", "heading")
        self._signed = label("Signed offset · —")
        self._distance = label("Absolute distance · —", wrap=True)
        for field in (self._selected, self._signed, self._distance):
            field.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
            facts.addWidget(field)
        self._paired_card = W.QWidget()
        matrix = W.QGridLayout(self._paired_card)
        matrix.setContentsMargins(0, 0, 0, 0)
        matrix.setHorizontalSpacing(6)
        matrix.setVerticalSpacing(3)
        matrix.setColumnStretch(1, 1)
        matrix.setColumnStretch(2, 1)
        for column, title in enumerate(("Face", "Signed mm", "Absolute mm")):
            matrix.addWidget(label(title, "muted"), 0, column)
        self._paired_fields = []
        for row in (1, 2):
            fields = tuple(label() for _ in range(3))
            for column, field in enumerate(fields):
                field.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
                matrix.addWidget(field, row, column)
            self._paired_fields.append(fields)
        facts.addWidget(self._paired_card)
        self._paired_card.hide()
        facts.addWidget(label("Entry center to infinite plane", "muted"))
        self._sign_rule = label("+ Along the outward normal\n− Opposite the outward normal", "muted")
        facts.addWidget(self._sign_rule)
        self._threshold = label("On-plane threshold · 0.00001 mm", "muted")
        self._threshold.hide()
        facts.addWidget(self._threshold)
        col.addWidget(card)

        self._status = label("", "muted", True)
        self._status.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        col.addWidget(self._status)
        self._compound = label("Compound opening information unavailable.", "muted", True)
        self._compound.hide()
        col.addWidget(self._compound)

        self.query = W.QLineEdit()
        self.query.addAction(icon("search"), W.QLineEdit.LeadingPosition)
        self.query.setClearButtonEnabled(True)
        self.query.setMaxLength(80)
        self.query.textChanged.connect(self._filter)
        col.addWidget(self.query)

        self._lists = W.QStackedWidget()
        col.addWidget(self._lists, 1)
        self.table = self._table()
        self._lists.addWidget(self.table)
        self.datum_faces = W.QListWidget()
        self.datum_faces.setAccessibleName("Datum plane faces")
        self.datum_faces.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.datum_faces.setUniformItemSizes(True)
        self.datum_faces.setMinimumHeight(82)
        self.datum_faces.itemClicked.connect(lambda item: self._activate_row(self.datum_faces, item))
        self._lists.addWidget(self.datum_faces)

        self.details = W.QPlainTextEdit()
        self.details.setAccessibleName("Selected opening and datum details")
        self.details.setReadOnly(True)
        self.details.setTabChangesFocus(True)
        self.details.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.details.setFixedHeight(96)
        self.details.hide()
        col.addWidget(self.details)
        for control in (self.query, self.table, self.datum_faces):
            control.installEventFilter(self)

    def _table(self):
        table = W.QTableWidget(0, 3)
        table.setObjectName("openingOffsets")
        table.setAccessibleName("Opening offsets")
        table.setSelectionMode(W.QAbstractItemView.SingleSelection)
        table.setSelectionBehavior(W.QAbstractItemView.SelectRows)
        table.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
        table.setTabKeyNavigation(False)
        table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        table.setHorizontalHeaderLabels(_SINGLE_HEADERS)
        table.setMinimumHeight(82)
        table.setShowGrid(False)
        table.verticalHeader().hide()
        table.verticalHeader().setDefaultSectionSize(25)
        header = table.horizontalHeader()
        header.setSectionResizeMode(W.QHeaderView.Fixed)
        table.setColumnWidth(0, 106)
        table.setColumnWidth(1, 49)
        # Fit the final column to the remaining width, including after
        # filtering adds or removes a vertical scrollbar.
        header.setSectionResizeMode(2, W.QHeaderView.Stretch)
        table.setStyleSheet(_TABLE_STYLE)
        table.currentCellChanged.connect(self._browse)
        table.itemClicked.connect(lambda item: self._activate_row(table, item))
        return table

    def open(self, seed):
        """Scan only on first entry into this mode."""
        if self._loaded:
            self._present_overlay()
            return
        self._loaded = True
        try:
            self._evidence = opening_offsets.Table(self._session)
        except ValueError as error:
            self._message = str(error)
        else:
            self._populate()
            if self._evidence.entries:
                if seed is None:
                    self._pending_datum = 0
                else:
                    self._choose_datum(seed.face)
        self._show_list()
        self._present()

    def _populate(self):
        entries = self._evidence.entries
        self._message = self._evidence.reason
        self._compound.setVisible(not self._evidence.compound_available)
        self.table.setRowCount(len(entries))
        for row, entry in enumerate(entries):
            self._row_by_key[entry.key] = row
            for face in entry.faces:
                self._by_face[face].append(entry.key)
            item = W.QTableWidgetItem(entry.kind)
            item.setData(Qt.UserRole, entry.key)
            self.table.setItem(row, 0, item)
            faces = W.QTableWidgetItem(_face(entry.faces[0]))
            faces.setToolTip(", ".join(map(_face, entry.faces)))
            self.table.setItem(row, 1, faces)
            offset = W.QTableWidgetItem()
            offset.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            self.table.setItem(row, 2, offset)

    def _resize_columns(self):
        paired = self.second_datum is not None
        table = self.table
        header = table.horizontalHeader()
        header.setSectionResizeMode(W.QHeaderView.Fixed)
        # Leave both projections room for signs and digits in the compact inspector.
        table.setStyleSheet(_TABLE_STYLE +
                            ("QTableWidget#openingOffsets {font-size:12px}" if paired else ""))
        table.setColumnWidth(0, 96 if paired else 106)
        table.setColumnWidth(1, 49)
        if paired:
            header.setSectionResizeMode(1, W.QHeaderView.Stretch)
        header.setSectionResizeMode(2, W.QHeaderView.Stretch)
        metrics = table.fontMetrics()
        table.verticalHeader().setDefaultSectionSize(2 * metrics.lineSpacing() + 8 if paired else 25)
        if self._evidence is not None:
            for row, entry in enumerate(self._evidence.entries):
                item = table.item(row, 0)
                name = _face(entry.faces[0])
                item.setText(f"{entry.kind}\n{name}" if paired else entry.kind)
                if paired:
                    bounds = C.QRect(0, 0, table.columnWidth(0) - 8, 1000)
                    extent = metrics.boundingRect(bounds, Qt.TextWordWrap, item.text())
                    table.setRowHeight(row, max(2 * metrics.lineSpacing(), extent.height()) + 8)
                else:
                    table.setRowHeight(row, 25)
                item.setToolTip(f"{entry.kind} · {', '.join(map(_face, entry.faces))}" if paired else "")
                item.setData(Qt.AccessibleTextRole, f"{entry.kind} · {name}" if paired else None)
                table.item(row, 1).setTextAlignment((Qt.AlignRight if paired else Qt.AlignLeft) | Qt.AlignVCenter)

    def _show_readings(self, rows):
        paired = self.second_datum is not None
        if paired:
            first = _face(self.datum.face)
            second = _face(self.second_datum.face)
            self.table.setHorizontalHeaderLabels(("Opening", f"{first} mm", f"{second} mm"))
            for col, face in enumerate((first, second), 1):
                self.table.horizontalHeaderItem(col).setData(Qt.AccessibleTextRole, f"{face} signed offset in mm")
        else:
            self._single_headers()
        metrics = self.table.fontMetrics()
        for row, reading in enumerate(rows):
            values = (reading.first, reading.second) if paired else (reading,)
            if not paired:
                face = self.table.item(row, 1)
                face.setText(_face(reading.entry.faces[0]))
                face.setToolTip(", ".join(map(_face, reading.entry.faces)))
                face.setData(Qt.AccessibleTextRole, None)
            for col, result in enumerate(values, 1 if paired else 2):
                item = self.table.item(row, col)
                on_plane = result.distance_mm <= _ON_PLANE
                shown = "On plane" if on_plane else _signed(result.signed_mm)
                if paired and not on_plane:
                    # Allow for a scrollbar at the smallest supported width. The
                    # card and accessible value keep the original precision.
                    for precision in range(9, 2, -1):
                        if metrics.horizontalAdvance(shown) <= 66:
                            break
                        shown = f"{result.signed_mm:+.{precision}g}"
                item.setText(shown)
                if paired:
                    exact = repr(result.signed_mm) if result.signed_mm else "0"
                    full = f"{_face(result.datum.face)} signed offset · {exact} mm"
                    if on_plane:
                        full = f"On plane within 0.00001 mm. {full}"
                    item.setToolTip(full)
                    item.setData(Qt.AccessibleTextRole, full)
                else:
                    item.setToolTip("On plane within 0.00001 mm" if on_plane else f"{shown} mm")
                    item.setData(Qt.AccessibleTextRole, None)

    def _single_headers(self):
        self.table.setHorizontalHeaderLabels(_SINGLE_HEADERS)
        for col in (1, 2):
            self.table.horizontalHeaderItem(col).setData(Qt.AccessibleTextRole, None)

    def _clear_readings(self):
        self._single_headers()
        for row, entry in enumerate(self._evidence.entries):
            face = self.table.item(row, 1)
            face.setText(_face(entry.faces[0]))
            face.setToolTip(", ".join(map(_face, entry.faces)))
            face.setData(Qt.AccessibleTextRole, None)
            offset = self.table.item(row, 2)
            offset.setText("")
            offset.setToolTip("")
            offset.setData(Qt.AccessibleTextRole, None)

    def _show_list(self):
        choosing = self._pending_datum is not None
        self._lists.setCurrentWidget(self.datum_faces if choosing else self.table)
        name = "Find a datum F-number" if choosing else "Find an opening kind or F-number"
        self.query.setPlaceholderText(name)
        self.query.setAccessibleName(name)
        self._filter()

    def _filter(self, *_):
        if self._evidence is None:
            return
        query = self.query.text().strip().casefold()
        if self._pending_datum is not None:
            self._filter_planes(query)
        else:
            self._filter_openings(query)
        self._present_status()

    def _filter_planes(self, query):
        previous = self.datum_faces.currentItem()
        old = previous.data(Qt.UserRole) if previous is not None else None
        self.datum_faces.clear()
        current = None
        for ref in self._session.faces:
            name = _face(ref.face)
            if not query or query in (name.casefold(), str(ref.face + 1)):
                item = W.QListWidgetItem(name, self.datum_faces)
                item.setData(Qt.UserRole, ref.face)
                if ref.face == old:
                    current = item
        self.datum_faces.setCurrentItem(current or self.datum_faces.item(0))

    def _filter_openings(self, query):
        current = self.table.currentRow()
        first = -1
        terms = query.split()
        for row, entry in enumerate(self._evidence.entries):
            match = _matches(entry, terms)
            self.table.setRowHidden(row, not match)
            if match and first < 0:
                first = row
        self._has_matching_openings = first >= 0
        # A narrower search can hide the committed opening. When it is
        # visible again, put keyboard navigation back on its reading.
        active = self._row_by_key[self.reading.entry.key] if self.reading is not None else -1
        if active >= 0 and not self.table.isRowHidden(active):
            self.table.setCurrentCell(active, 0)
            self.table.scrollToItem(self.table.item(active, 0))
        elif current < 0 or self.table.isRowHidden(current):
            self.table.setCurrentCell(first, 0)

    def _browse(self, row, _column, previous, _old_column):
        if (row != previous and self.reading is not None and self._evidence is not None
                and self.table.isVisible() and not (self._pending_datum is not None)):
            self._present_status()

    def _present_status(self, feedback=""):
        has_matches = False
        if self._message:
            status = self._message
        elif self._pending_datum is not None:
            has_matches = bool(self.datum_faces.count())
            fixed = self.datum if self._pending_datum == 1 else self.second_datum
            if fixed is not None:
                position = "second" if self._pending_datum == 1 else "first"
                prompt = f"Pick the {position} datum perpendicular to {_face(fixed.face)}."
                status = f"{feedback} {prompt}" if feedback else prompt
                if not has_matches:
                    status += " No matching F-number."
            elif has_matches:
                status = feedback or "Choose a datum face by clicking the model or using its F-number."
            else:
                status = "No matching datum faces. Try another F-number or click a flat face."
        elif self.datum is None:
            status = "Choose a datum face to see the signed offsets."
        elif not self._has_matching_openings:
            status = f"{feedback} Clear the filter." if feedback else "No matching openings. Clear the filter."
        else:
            has_matches = True
            status = feedback or "Choose an opening by face or in the list."
            current = self.table.currentRow()
            if (not feedback and self.reading is not None and current >= 0
                    and current != self._row_by_key[self.reading.entry.key]):
                face = _face(self._evidence.entries[current].faces[0])
                status = f"Browsing {face} · Return to measure."

        if self._pending_datum is None and self.reading is not None:
            row = self._row_by_key[self.reading.entry.key]
            if self.table.isRowHidden(row):
                status = f"{status}\nSelected opening is filtered out."
        list_view = self.datum_faces if self._pending_datum is not None else self.table
        list_view.setAccessibleDescription(
            f"{status} Click or press Return to choose the current row." if has_matches else status)
        self.query.setToolTip(
            f"{self.query.accessibleName()}. Press Return to choose the current row." if has_matches else status)
        self._status.setText(status)
        self._present_overlay()

    def _present(self, feedback=""):
        available = self._evidence is not None and bool(self._evidence.entries)
        datum = self.datum
        second = self.second_datum
        first_name = _face(datum.face) if datum is not None else "—"
        paired = second is not None
        if paired:
            second_name = _face(second.face)
            self.datum_label.setText(f"{first_name} / {second_name}")
            self.datum_label.setAccessibleName(f"First datum {first_name}, second datum {second_name}")
        else:
            self.datum_label.setText(f"Datum · {first_name}")
            self.datum_label.setAccessibleName(self.datum_label.text())
        self.change_datum.setText("Choose datum" if datum is None else "Change datum")
        self.change_datum.setAccessibleName(self.change_datum.text())
        self.change_datum.setEnabled(available)
        second_caption = "Change second datum" if paired else "Add second datum"
        self.change_second.setText("Change second" if paired else second_caption)
        self.change_second.setAccessibleName(second_caption)
        self.change_second.setToolTip(second_caption)
        self.change_second.setVisible(available and datum is not None)
        self.change_second.setEnabled(available and datum is not None)
        self.remove_second.setVisible(paired)
        self.remove_second.setEnabled(available and paired)
        self.clear.setEnabled(available and datum is not None)
        self.query.setEnabled(available and (datum is not None or self._pending_datum is not None))
        self.table.setEnabled(available and datum is not None)
        self.datum_faces.setEnabled(available and self._pending_datum is not None)

        reading = self.reading
        selected = signed = distance = "—"
        on_plane = reading is not None and reading.distance_mm <= _ON_PLANE
        if reading is not None:
            entry = reading.entry
            selected = f"{entry.kind} · {_face(entry.faces[0])}"
            signed = "On plane within 0.00001 mm" if on_plane else f"{_signed(reading.signed_mm)} mm"
            distance = f"{_number(reading.distance_mm)} mm"
        self._selected.setText(selected)
        separator = "\n" if on_plane else " · "
        self._signed.setText(f"Signed offset{separator}{signed}")
        self._signed.setMinimumHeight(self._signed.sizeHint().height())
        self._distance.setText(f"Absolute distance · {distance}")
        self._signed.setVisible(not paired)
        self._distance.setVisible(not paired)
        self._paired_card.setVisible(paired)
        self._sign_rule.setText("Outward normal (+) · Opposite (−)" if paired else
                                "+ Along the outward normal\n− Opposite the outward normal")
        near_plane = False
        for fields, ref, item in zip(self._paired_fields, (datum, second), (reading, self.second_reading)):
            face, signed_field, absolute_field = fields
            near = item is not None and item.distance_mm <= _ON_PLANE
            near_plane |= near
            face.setText(_face(ref.face) if ref is not None else "")
            signed_field.setText("—" if item is None else "On plane" if near else _signed(item.signed_mm))
            absolute_field.setText("—" if item is None else _number(item.distance_mm))
            signed_field.setAccessibleName(f"{face.text()} signed offset {signed_field.text()} mm")
            absolute_field.setAccessibleName(f"{face.text()} absolute distance {absolute_field.text()} mm")
        self._threshold.setVisible(paired and near_plane)
        self._present_status(feedback)

    def _present_overlay(self):
        faces, caption = (), ""
        description = self._status.text().replace("\n", " ")
        if self.reading is not None:
            faces, caption = self.reading.entry.faces, f"Selected · {self._selected.text()}"
            description += f" {caption}."
            if self.second_reading is not None:
                for _, signed, absolute in self._paired_fields:
                    description += f" {signed.accessibleName()}. {absolute.accessibleName()}."
            else:
                description += f" {self._signed.text()}. {self._distance.text()}."
        elif self.datum is not None:
            faces, caption = (self.datum.face,), f"Datum · {_face(self.datum.face)}"
            if self.second_datum is not None:
                faces += (self.second_datum.face,)
                caption = f"Datums · {_face(self.datum.face)} / {_face(self.second_datum.face)}"
            description += f" {caption}."
        self._overlay(faces, caption, description + " Arrows rotate. 1 to 4 change view. Home fits the whole part.")

    def _present_details(self):
        reading = self.reading
        if reading is None:
            self.details.clear()
            self.details.hide()
            return
        entry = reading.entry
        size = "Width" if entry.length_mm is not None else "Diameter"
        lines = [f"Owned faces · {', '.join(map(_face, entry.faces))}",
                 f"Center XYZ (mm) · {_xyz(entry.center_mm)}"]
        if self.second_reading is None:
            lines.append(f"Datum outward normal · {_xyz(reading.datum.normal)}")
        else:
            for item in (reading, self.second_reading):
                face = _face(item.datum.face)
                lines.append(f"{face} outward normal · {_xyz(item.datum.normal)}")
                signed = repr(item.signed_mm) if item.signed_mm else "0"
                title = "Signed residual" if item.distance_mm <= _ON_PLANE else "Signed offset"
                lines.append(f"{face} {title} · {signed} mm")
                lines.append(f"{face} Absolute distance · {item.distance_mm!r} mm")
        lines.extend((f"Reference axis · {_xyz(entry.axis)}", f"{size} · {_number(entry.size_mm)} mm"))
        if entry.length_mm is not None:
            lines.append(f"Overall slot length · {_number(entry.length_mm)} mm")
        lines.append("Entry is the recorded reference end.")
        if entry.kind == "Through slot":
            lines.append("Center uses opposite boundary corners at that end.")
        self.details.setPlainText("\n".join(lines))
        self.details.show()

    def focus_filter(self):
        if self.query.isEnabled():
            self.query.setFocus(Qt.ShortcutFocusReason)
            self.query.selectAll()

    def escape(self):
        if self.query.text():
            self.query.clear()
            self.focus_filter()
            return True
        if self._pending_datum is not None:
            control = self.change_second if self._pending_datum == 1 else self.change_datum
            self._finish_datum()
            self._present()
            control.setFocus(Qt.ShortcutFocusReason)
            return True
        return False

    def eventFilter(self, obj, event):
        if (obj in (self.query, self.table, self.datum_faces) and event.type() == C.QEvent.KeyPress
                and event.modifiers() in (Qt.NoModifier, Qt.KeypadModifier)):
            choosing = self._pending_datum is not None
            view = self.datum_faces if choosing else self.table
            if event.key() in (Qt.Key_Return, Qt.Key_Enter):
                if not event.isAutoRepeat():
                    self._activate_row(view, view.currentItem())
                return True
            if obj is self.query and event.key() in (Qt.Key_Up, Qt.Key_Down):
                step = 1 if event.key() == Qt.Key_Down else -1
                row = view.currentRow()
                count = view.count() if choosing else self.table.rowCount()
                for candidate in range(row + step, count if step > 0 else -1, step):
                    if choosing:
                        self.datum_faces.setCurrentRow(candidate)
                    elif not self.table.isRowHidden(candidate):
                        self.table.setCurrentCell(candidate, 0)
                    else:
                        continue
                    break
                return True
        return super().eventFilter(obj, event)

    def _activate_row(self, view, item):
        if item is None or not view.isEnabled() or not self._validate():
            return
        if view is self.datum_faces:
            self._choose_datum(item.data(Qt.UserRole))
        elif not self.table.isRowHidden(item.row()):
            self._choose_opening(self.table.item(item.row(), 0).data(Qt.UserRole))

    def pick(self, face_id):
        if self._evidence is None or not self._evidence.entries:
            return
        if self._pending_datum is not None:
            self._choose_datum(face_id)
        elif self.datum is not None:
            keys = self._by_face.get(face_id, ())
            if len(keys) == 1:
                self._choose_opening(keys[0])
            elif keys:
                self._present_status("This face is shared. Choose an opening in the list.")
            else:
                self._present_status("Choose a visible opening face or use the list.")

    def _start_datum(self, slot):
        if self._pending_datum is None:
            self._opening_query = self.query.text()
        if self._pending_datum != slot:
            self._pending_datum = slot
            self.query.clear()
        self._show_list()
        self._present()
        self.focus_filter()

    def _finish_datum(self):
        self._pending_datum = None
        self.query.setText(self._opening_query)
        self._show_list()

    def _change(self, slot):
        if self._validate():
            self._start_datum(slot)

    def _choose_datum(self, face_id):
        try:
            datum = self._session.face(face_id)
        except ValueError:
            self._present_status("Choose a visible flat face or enter its exact F-number.")
            return
        if self._pending_datum == 1:
            first, second = self.datum, datum
        else:
            first, second = datum, self.second_datum
        if first is not self.datum or second is not self.second_datum:
            try:
                rows = self._evidence.rows(first) if second is None else self._evidence.paired_rows(first, second)
            except ValueError as error:
                self._measurement_error(error, "Try a different face." if second is not None else "")
                return
            mode_changed = (self.second_datum is None) != (second is None)
            self.datum, self.second_datum = first, second
            if mode_changed:
                self._resize_columns()
            self._show_readings(rows)
            if self.reading is not None:
                selected = rows[self._row_by_key[self.reading.entry.key]]
                if second is None:
                    self.reading = selected
                else:
                    self.reading, self.second_reading = selected.first, selected.second
                self._present_details()
        list_focused = self.datum_faces.hasFocus()
        if self._pending_datum is not None:
            self._finish_datum()
        self._present()
        if list_focused:
            self.focus_filter()

    def _choose_opening(self, key):
        try:
            entry = self._evidence.entry(key)
            if self.second_datum is None:
                self.reading = self._evidence.measure(self.datum, entry)
            else:
                pair = self._evidence.measure_pair(self.datum, self.second_datum, entry)
                self.reading, self.second_reading = pair.first, pair.second
        except ValueError as error:
            self._measurement_error(error)
            return
        row = self._row_by_key[key]
        if not self.table.isRowHidden(row):
            self.table.setCurrentCell(row, 0)
        self._present_details()
        self._present()

    def _measurement_error(self, error, feedback=""):
        try:
            self._evidence.validate()
        except ValueError:
            self._invalidate_dialog()
        else:
            self._present_status(feedback or str(error))

    def _remove_second(self):
        if self.second_datum is None or not self._validate():
            return
        try:
            rows = self._evidence.rows(self.datum)
        except ValueError as error:
            self._measurement_error(error)
            return
        self.second_datum = self.second_reading = None
        self._resize_columns()
        self._show_readings(rows)
        if self._pending_datum is not None:
            self._finish_datum()
        self._present_details()
        self._present()
        self.change_second.setFocus(Qt.OtherFocusReason)

    def _clear(self):
        if not self._validate():
            return
        paired = self.second_datum is not None
        self.datum = self.second_datum = self.reading = self.second_reading = None
        if paired:
            self._resize_columns()
        self._clear_readings()
        self._present_details()
        self._start_datum(0)

    def invalidate(self, message):
        self._evidence = self.datum = self.second_datum = self.reading = self.second_reading = None
        self._pending_datum = None
        self._opening_query = ""
        self._has_matching_openings = False
        self._message = message
        self._by_face.clear()
        self._row_by_key.clear()
        self._compound.hide()
        self.query.clear()
        self.table.setRowCount(0)
        self._single_headers()
        self._resize_columns()
        self.datum_faces.clear()
        self._present_details()
        self._show_list()
        self._present()

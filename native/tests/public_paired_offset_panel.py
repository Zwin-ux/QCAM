"""Check the native two-datum inspector on the pinned original STEP solids."""

import argparse
from math import isclose
import os
from pathlib import Path
import re
import runpy
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT / "launch.py"))["verify"]()
sys.path.insert(0, str(ROOT))

from PySide6.QtTest import QTest
from qcam_core import review_brief
from qcam_native.qt_compat import Qt, QtCore as C, QtWidgets as W
from qcam_native.recovery import DraftShelf
from qcam_native.workspace import MainWindow
from tests.public_offset_panel import (
    CASE_LABELS, DISPLAY_PILOT, DISPLAY_SHOULDER, DISPLAY_WIDE, FACE_TOKEN, NEGATIVE_ZERO,
    NUMBERS, Check as OffsetCheck, check_display_entry, check_fit, choose_item,
    choose_opening, depth_point, filter_text, focus_key,
    label_texts, result as single_result, rows, switch,
)
from tests.public_opening_navigation import cam_record, last_good, verify_inputs
from tests.public_opening_offsets import (
    BASE, BOTTOM, DISPLAY, DOOR, LONG, ORIGINALS, REV, SHORT, near, original_paths,
)
from tests.public_plane_panel import (
    COPENHAGEN, SIZES, drag, exact, key, pixel,
    reading as pair_reading, skin_pixel, tab_to, visible,
)
from tests.public_rim import click
from tests.public_workbench import wait

# Fixed original evidence from the N46 CAD contract, before inspecting the change.
# Faces are one-based. Each entry's signed model-mm projections are in datum order.
SHORT_DATUMS = (27, 25)
SHORT_HOLE = ("feature:1", (10,), (-16., -8.))
SHORT_SLOT_0 = ("slot:0", (1, 28, 29, 30), (-24., -37.656854249492))
SHORT_SLOT_2 = ("slot:2", (3, 21, 50, 51), (-8.242640687119, -15.757359312881))
LONG_SLOT = ("slot:0", (1, 63, 160, 161), (-8.242640687119, -32.242640687119))
REV_DATUMS = (48, 2)
REV_HOLE = (None, (11,), (0., 8.340525223633))
REV_SLOT = ("slot:0", (1, 2, 3, 4), (-3., 1.6))
BOTTOM_DATUMS = (64, 8)
BOTTOM_WIDE = ("profile:62", (63, 69, 64), (3., 2.332118980975))
BOTTOM_PILOT = ("feature:1", (69,), (-4.5, 2.332118980975))
TILTED_DATUMS = (46, 32)
TILTED_HOLE = ("feature:2", (67, 68), (0., -85.178499627232))
ON_PLANE = 0.00001
SCALAR = re.compile(r"(?<!\w)([+\-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+\-]?\d+)?)\s*(?:mm)?$",
                    re.IGNORECASE)


def available(button):
    return button.isVisible() and button.isEnabled()


def accessible_action(button, caption):
    assert available(button) and button.accessibleName() == caption, button.accessibleName()
    visible(button)
    assert button.fontMetrics().horizontalAdvance(button.text()) + 8 <= button.contentsRect().width()


def opening_state(panel):
    return panel.datum, panel.second_datum, panel.reading, panel.second_reading


def grid(table):
    model = table.model()
    headers = tuple(model.headerData(col, Qt.Horizontal, Qt.DisplayRole)
                    for col in range(model.columnCount()))
    cells = tuple(tuple(model.index(row, col).data(Qt.DisplayRole) for col in range(model.columnCount()))
                  for row in range(model.rowCount()))
    return headers, cells


def committed(dialog):
    panel = dialog.offsets
    return (opening_state(panel), grid(panel.table), panel.details.toPlainText(),
            dialog.view._faces, dialog.view._mesh)


def unchanged(dialog, before):
    after = committed(dialog)
    assert all(old is new for old, new in zip(before[0], after[0]))
    assert before[1:] == after[1:]


def pose(dialog):
    view = dialog.view
    return view._rotation, view._zoom, C.QPointF(view._pan)


def panel_text(panel):
    return "\n".join(label.text() for label in label_texts(panel)).casefold()


def prompt(panel, slot, fixed, *, rejected=False):
    assert available(panel.datum_faces) and not panel.table.isVisible()
    text = panel_text(panel) + "\n" + panel.datum_faces.accessibleDescription().casefold()
    assert slot in text and f"f{fixed}" in text, text
    if rejected:
        assert "perpendicular" in text, text


def datum_query(dialog, number):
    panel = dialog.offsets
    prior = committed(dialog)
    query = filter_text(dialog, f"F{number}")
    assert query is panel.query and panel.datum_faces.count() == 1
    row = panel.datum_faces.item(0)
    assert row.text() == f"F{number}" and row.data(Qt.UserRole) == number - 1
    key(query, Qt.Key_Down)
    unchanged(dialog, prior)
    return query, row


def choose_datum(dialog, number, *, mouse=False):
    query, row = datum_query(dialog, number)
    if mouse:
        faces = dialog.offsets.datum_faces
        faces.scrollToItem(row)
        point = faces.visualItemRect(row).center()
        click(faces.viewport(), point)
    else:
        key(query, Qt.Key_Return)


def check_cells(panel, datums, expected):
    table = panel.table
    headers, cells = grid(table)
    header = table.horizontalHeader()
    assert len(headers) == 3 and "opening" in headers[0].casefold(), headers
    for col, face in enumerate(datums, 1):
        label = headers[col]
        assert tuple(map(int, FACE_TOKEN.findall(label))) == (face,) and "mm" in label.casefold(), headers
        assert header.fontMetrics().horizontalAdvance(label) + 6 <= header.sectionSize(col), headers
    visible(table)
    assert table.horizontalScrollBar().maximum() == 0
    entry = panel.reading.entry
    (row_index, (name, *values)), = (
        (index, row) for index, row in enumerate(cells)
        if entry.kind.casefold() in row[0].casefold() and str(entry.faces[0] + 1) in FACE_TOKEN.findall(row[0])
    )
    if not table.isRowHidden(row_index):
        area = C.QRect(0, 0, header.sectionSize(0) - 8, table.rowHeight(row_index))
        measured = table.fontMetrics().boundingRect(area, Qt.TextWordWrap, name)
        assert measured.width() <= area.width() and measured.height() <= area.height(), (
            name, area, measured, table.fontMetrics().lineSpacing())
    for col, (value, target) in enumerate(zip(values, expected), 1):
        text = value.strip().replace("−", "-")
        item = table.item(row_index, col)
        accessible = item.data(Qt.AccessibleTextRole)
        assert accessible and accessible == item.toolTip() and f"F{datums[col-1]} " in accessible
        numeric = accessible.rsplit(" · ", 1)[-1].removesuffix(" mm")
        near(float(numeric), target, 1e-8, ("full offset", headers[col], name))
        if abs(target) <= ON_PLANE:
            assert text.casefold() == "on plane", (headers, name, values)
        else:
            assert text.startswith("-" if target < 0 else "+"), (headers, name, values)
            # The table rounds only to fit. Check the rendered string against
            # the original number at each permissible precision, independently
            # of the full-precision card, tooltip and accessible value.
            assert text in {f"{float(numeric):+.{p}g}" for p in range(7, 11)}, (text, numeric)
            near(float(text), target, 0.00001, (headers[col], name))
        assert table.fontMetrics().horizontalAdvance(value) + 8 <= header.sectionSize(col), value


def numbers(text):
    return tuple(map(float, NUMBERS.findall(FACE_TOKEN.sub("", text).replace("−", "-"))))


def card(dialog, datums, entry, expected):
    panel = dialog.offsets
    widget = panel.findChild(W.QWidget, "offsetReading")
    assert widget is not None
    labels = label_texts(widget)
    text = "\n".join(label.text() for label in labels).replace("−", "-")
    lower = text.casefold()
    assert entry.kind.casefold() in lower and str(entry.faces[0] + 1) in FACE_TOKEN.findall(text), text
    assert "signed" in lower and "absolute" in lower and "mm" in lower, text
    assert "outward normal" in lower and "entry center" in lower and "infinite plane" in lower, text
    found = tuple(dict.fromkeys(int(value) for value in FACE_TOKEN.findall(text)
                                if int(value) in datums))
    assert found == datums, text
    assert not NEGATIVE_ZERO.search(text), text
    for label in labels:
        check_fit(label)
    signed, absolute, on_plane = [], [], 0
    for label in labels:
        value = label.text().strip().replace("−", "-")
        if re.search(r"^(?:.*signed offset\s*[·:]\s*)?on plane\b", value, re.IGNORECASE):
            on_plane += 1
        elif match := SCALAR.fullmatch(value):
            scalar = match[1]
            if value == scalar or value.endswith(f"{scalar} mm"):
                if scalar.startswith(("-", "+")):
                    signed.append(float(scalar))
                else:
                    absolute.append(float(scalar))
    nonzero = [value for value in expected if abs(value) > ON_PLANE]
    assert on_plane == len(expected) - len(nonzero), text
    assert len(signed) == len(nonzero) and len(absolute) == 2, text
    for shown, target in zip(signed, nonzero):
        near(shown, target, 1e-8, "card signed offset")
    for shown, target in zip(absolute, expected):
        near(shown, abs(target), 1e-8, "card absolute distance")
    if on_plane:
        assert "0.00001 mm" in panel_text(panel) or "0.00001 mm" in panel.details.toPlainText(), text


def details(panel, readings, datums):
    detail = panel.details
    visible(detail)
    assert detail.isReadOnly() and detail.horizontalScrollBar().maximum() == 0
    lines = detail.toPlainText().casefold().splitlines()
    owned, = [line for line in lines if "owned faces" in line]
    entry = readings[0].entry
    assert tuple(map(int, FACE_TOKEN.findall(owned))) == tuple(face + 1 for face in entry.faces)
    assert any("recorded reference end" in line for line in lines), lines
    for title, expected in (("center xyz", entry.center_mm), ("reference axis", entry.axis)):
        line, = [line for line in lines if title in line]
        vector = numbers(line)
        assert len(vector) == 3, (title, lines)
        for shown, actual in zip(vector, expected):
            near(shown, actual, 1e-7, title)
    for face, reading in zip(datums, readings):
        face_lines = [line for line in lines if str(face) in FACE_TOKEN.findall(line)]
        normal, = [line for line in face_lines if "outward normal" in line]
        vector = numbers(normal)
        assert len(vector) == 3, normal
        for shown, actual in zip(vector, reading.datum.normal):
            near(shown, actual, 1e-7, (face, "outward normal"))
        if reading.distance_mm <= ON_PLANE:
            line, = [line for line in face_lines if "residual" in line]
            value, = numbers(line)
            assert isclose(value, reading.signed_mm, rel_tol=1e-8, abs_tol=1e-16), line


def paired_result(dialog, datums, case):
    QTest.qWait(20)  # Settle any additional rows for threshold labels.
    expected_key, faces, expected = case
    panel = dialog.offsets
    refs = (panel.datum, panel.second_datum)
    readings = (panel.reading, panel.second_reading)
    assert all(ref is not None for ref in refs) and tuple(ref.face + 1 for ref in refs) == datums
    assert all(reading is not None for reading in readings) and readings[0].entry is readings[1].entry
    entry = readings[0].entry
    assert expected_key is None or entry.key == expected_key, entry
    stamped = {face - 1 for face in faces}
    assert tuple(face + 1 for face in entry.faces) == faces
    assert stamped <= dialog.view._faces <= stamped | {ref.face for ref in refs}
    for reading, ref, target in zip(readings, refs, expected):
        assert reading.datum is ref
        near(reading.signed_mm, target, 1e-8, (datums, faces))
        near(reading.distance_mm, abs(target), 1e-8, (datums, faces, "absolute"))
    check_cells(panel, datums, expected)
    card(dialog, datums, entry, expected)
    details(panel, readings, datums)
    return entry


class Check(OffsetCheck):
    def add(self, dialog, number, *, keyboard=False):
        panel = dialog.offsets
        accessible_action(panel.change_second, "Add second datum")
        assert not available(panel.remove_second)
        if keyboard:
            tab_to(panel.change_second)
            key(panel.change_second, Qt.Key_Space)
        else:
            click(panel.change_second)
        prompt(panel, "second", panel.datum.face + 1)
        choose_datum(dialog, number, mouse=not keyboard)
        assert panel.second_datum.face == number - 1

    def seams(self, dialog):
        panel = dialog.offsets
        previous = committed(dialog)
        camera, size, entered = pose(dialog), dialog.size(), panel.query.text()
        for width, inspector in ((1099, 292), (1100, 316)):
            dialog.resize(width, size.height())
            W.QApplication.processEvents()
            assert dialog.width() == width and dialog.inspector.width() == inspector
            unchanged(dialog, previous)
            assert pose(dialog) == camera and panel.query.text() == entered
            assert panel.datum_faces.currentItem().text() == entered
            visible(panel.query)
            visible(panel.datum_faces)
            self.capture(dialog, f"pending-seam-{width}")
        dialog.resize(size)
        W.QApplication.processEvents()

    def short_walk(self, dialog):
        exact(dialog, 27)
        exact(dialog, 25)
        pair_reading(dialog, (27, 25, None, 90., 90.))
        saved_pair = dialog.reading
        click(dialog.slot_b)
        exact(dialog, 24, commit=False)
        assert dialog.slot_b.isChecked() and dialog.query.text() == "F24"
        panel = switch(dialog, True, keyboard=True)
        assert panel.datum is dialog.a and panel.second_datum is panel.reading is panel.second_reading is None
        assert dialog.inspector.width() == (292 if self.width == 1024 else 316)
        self.add(dialog, 25, keyboard=True)
        assert panel.reading is panel.second_reading is None and len(rows(panel.table)) == 21
        click(panel.remove_second)
        assert panel.datum is dialog.a and panel.second_datum is None

        click(dialog.cameras["Iso"])
        dialog.view.setFocus()
        key(dialog.view, Qt.Key_Home)
        choose_opening(dialog, 10, mouse=True)
        first = single_result(dialog, 27, SHORT_HOLE[1], -16.)
        self.capture(dialog, "single-F27-F10")

        # Only a visible planar sample may complete this pointer pick. Empty and curved hits
        # leave the selected opening, its single reading, all cells and the overlay intact.
        click(panel.change_second)
        prompt(panel, "second", 27)
        single = committed(dialog)
        click(dialog.cameras["YZ"])
        blank = pixel(dialog.view, (-21.5, 24., -21.5), None)
        click(dialog.view, blank)
        unchanged(dialog, single)
        click(dialog.cameras["Iso"])
        point = dialog.view._model_point((-21.5, 28., -25.5)).toPoint()
        curved = dialog.view.face_at(C.QPointF(point))
        assert curved is not None and self.w.doc.primary.mesh["faces"][curved]["kind"] == "Cylinder"
        click(dialog.view, point)
        unchanged(dialog, single)
        click(dialog.cameras["YZ"])
        click(dialog.view, skin_pixel(dialog.view, 1))
        zero = (SHORT_HOLE[0], SHORT_HOLE[1], (-16., 0.))
        assert paired_result(dialog, (27, 2), zero) is first.entry
        self.capture(dialog, "second-on-plane")

        accessible_action(panel.change_second, "Change second datum")
        accessible_action(panel.remove_second, "Remove second datum")
        click(panel.change_second)
        choose_datum(dialog, 25, mouse=True)
        click(dialog.cameras["Iso"])
        assert paired_result(dialog, SHORT_DATUMS, SHORT_HOLE) is first.entry
        self.capture(dialog, "paired-F27-F25-F10")

        # Exact searches and arrows browse. An incompatible Return leaves both readings and
        # every signed cell intact, including when the selected opening sits outside the query.
        filter_text(dialog, "F3")
        selected = committed(dialog)
        assert "filtered out" in panel_text(panel)
        click(panel.change_second)
        choose_datum(dialog, 26)
        prompt(panel, "second", 27, rejected=True)
        assert "filtered out" not in panel_text(panel)
        assert "filtered out" not in panel.datum_faces.accessibleDescription()
        unchanged(dialog, selected)
        self.capture(dialog, "rejected-second")
        choose_datum(dialog, 24)
        assert paired_result(dialog, (27, 24), (SHORT_HOLE[0], SHORT_HOLE[1], (-16., -40.))) is first.entry
        assert panel.query.text() == "F3" and "filtered out" in panel_text(panel)

        click(panel.change_second)
        datum_query(dialog, 25)
        assert "filtered out" not in panel_text(panel)
        drag(dialog.view, C.QPoint(25, -9), Qt.ShiftModifier)
        pending, camera = committed(dialog), pose(dialog)
        if self.width == 1440:
            self.seams(dialog)
        switch(dialog, False, keyboard=True)
        assert dialog.reading is saved_pair and dialog.query.text() == "F24" and dialog.slot_b.isChecked()
        assert dialog.view._faces == frozenset({24}) and pose(dialog) == camera
        switch(dialog, True, keyboard=True)
        assert panel.query.text() == "F25" and pose(dialog) == camera
        unchanged(dialog, pending)
        choose_datum(dialog, 25)
        assert paired_result(dialog, SHORT_DATUMS, SHORT_HOLE) is first.entry
        assert panel.query.text() == "F3"

        selected = committed(dialog)
        click(panel.change_second)
        datum_query(dialog, 24)
        focus_key(Qt.Key_Escape)
        assert panel.query.hasFocus() and not panel.query.text()
        focus_key(Qt.Key_Escape)
        assert dialog.isVisible() and panel.change_second.hasFocus() and panel.query.text() == "F3"
        unchanged(dialog, selected)

        # Replace the first datum while keeping the second fixed. Verify two-stage Escape
        # and that focus returns to the initiating button with the previous query restored.
        selected = committed(dialog)
        tab_to(panel.change_datum)
        key(panel.change_datum, Qt.Key_Space)
        choose_datum(dialog, 25)
        prompt(panel, "first", 25, rejected=True)
        unchanged(dialog, selected)
        self.capture(dialog, "rejected-first")
        focus_key(Qt.Key_Escape)
        assert dialog.isVisible() and panel.query.hasFocus() and not panel.query.text()
        prompt(panel, "first", 25)
        unchanged(dialog, selected)
        focus_key(Qt.Key_Escape)
        assert dialog.isVisible() and panel.change_datum.hasFocus() and panel.query.text() == "F3"
        unchanged(dialog, selected)
        self.capture(dialog, "cancelled-first")
        click(panel.change_datum)
        choose_datum(dialog, 26)
        assert paired_result(dialog, (26, 25), (SHORT_HOLE[0], SHORT_HOLE[1], (-32., -8.))) is first.entry
        click(panel.change_datum)
        choose_datum(dialog, 27)

        # A model hit may select an owned opening wall. A filter only affects rows.
        click(dialog.view, depth_point(dialog, tuple(face - 1 for face in SHORT_SLOT_2[1])))
        slot = paired_result(dialog, SHORT_DATUMS, SHORT_SLOT_2)
        assert panel.query.text() == "F3"
        saved = committed(dialog)
        key(dialog.view, Qt.Key_Plus)
        winding = pose(dialog)
        key(dialog.view, Qt.Key_Home)
        assert pose(dialog) != winding
        unchanged(dialog, saved)
        self.capture(dialog, "paired-slot")
        choose_opening(dialog, 1)
        paired_result(dialog, SHORT_DATUMS, SHORT_SLOT_0)
        choose_opening(dialog, 3)
        assert paired_result(dialog, SHORT_DATUMS, SHORT_SLOT_2) is slot

        click(panel.remove_second)
        assert panel.second_datum is panel.second_reading is None and panel.query.text() == "f3"
        assert single_result(dialog, 27, SHORT_SLOT_2[1], SHORT_SLOT_2[2][0]).entry is slot
        self.capture(dialog, "removed-second")
        click(panel.change_datum)
        choose_datum(dialog, 25)
        self.add(dialog, 27, keyboard=True)
        swapped = (SHORT_SLOT_2[0], SHORT_SLOT_2[1], SHORT_SLOT_2[2][::-1])
        assert paired_result(dialog, (25, 27), swapped) is slot
        click(panel.clear)
        assert opening_state(panel) == (None, None, None, None) and not dialog.view._faces
        assert not panel.details.toPlainText() and not available(panel.change_second)
        switch(dialog, False)
        assert dialog.slot_b.isChecked() and dialog.reading is saved_pair and dialog.query.text() == "F24"
        pair_reading(dialog, (27, 25, None, 90., 90.))

    def short_plate(self, short, library):
        w, sim = self.w, self.w.simulation
        self.open(short, ORIGINALS[SHORT][0])
        assert sim.library is sim.study is None
        self.setup_parent()
        button = w.brief.rows["planes"]
        saved = last_good(w)
        receipt = review_brief.encode(w.review_document(), w.stock, w.pin)
        draft = w.recovery.path.read_bytes()
        self.open_modal(button, "short", self.short_walk, keyboard=True)
        assert last_good(w) == saved and w.recovery.path.read_bytes() == draft
        assert review_brief.encode(w.review_document(), w.stock, w.pin) == receipt
        self.capture(w, "restored-parent")

        click(w.inspector_button)
        assert not w.brief.isVisible()
        self.opening_offset_command(None)
        click(w.inspector_button)
        click(w.tools.measure)
        assert w.tools.pair.active and not button.isEnabled()
        self.opening_offset_command(None)
        click(w.tools.pair.cancel)

        assert sim.connect_file(library, expected_sha256=COPENHAGEN) and sim.active
        click(sim.play)
        wait(lambda: sim.slider.value() > 0)
        click(sim.play)
        sim.slider.setValue(4375)
        parked = cam_record(sim)
        click(w.sim_button)
        w.brief.summary()
        saved = last_good(w)
        draft = w.recovery.path.read_bytes()

        def inspect(dialog):
            panel = switch(dialog, True)
            assert opening_state(panel) == (None, None, None, None)
            assert not available(panel.change_second)
            choose_datum(dialog, 27)
            self.add(dialog, 25)
            choose_opening(dialog, 10)
            paired_result(dialog, SHORT_DATUMS, SHORT_HOLE)
            click(dialog.close_button)

        self.opening_offset_command(w.brief.rows["planes"], inspect)
        assert last_good(w) == saved and w.recovery.path.read_bytes() == draft
        click(w.sim_button)
        assert sim.active and cam_record(sim) == parked and sim.slider.value() == 4375
        click(sim.play)
        wait(lambda: sim.slider.value() > 4375)
        click(sim.play)

    def replace_source(self, long):
        w = self.w
        w.simulation.leave()
        w.brief.summary()
        original, generation = w.doc.primary, w.generation

        def replace(dialog):
            exact(dialog, 27)
            exact(dialog, 25)
            panel = switch(dialog, True)
            self.add(dialog, 25)
            choose_opening(dialog, 10)
            paired_result(dialog, SHORT_DATUMS, SHORT_HOLE)
            click(panel.change_second)
            datum_query(dialog, 24)
            switch(dialog, False)
            assert not panel.isVisible() and panel.query.text() == "F24"
            assert panel.datum is not None and panel.second_reading is not None
            self.open(long, ORIGINALS[LONG][0])
            assert w.doc.primary is not original and w.generation > generation
            assert dialog.isVisible() and dialog.a is dialog.b is dialog.reading is None
            assert opening_state(panel) == (None, None, None, None)
            assert panel.table.rowCount() == panel.datum_faces.count() == 0
            headers = [panel.table.horizontalHeaderItem(i) for i in range(3)]
            assert tuple(field.text() for field in headers) == ("Opening", "Face", "Signed mm")
            assert not any(FACE_TOKEN.search(field.data(Qt.AccessibleTextRole) or "") for field in headers)
            assert not FACE_TOKEN.search(panel.datum_label.accessibleName())
            assert not panel.details.toPlainText() and not panel.query.text()
            assert not panel.change_second.isEnabled() and not panel.remove_second.isEnabled()
            assert not dialog.offsets_button.isEnabled() and not dialog.view._faces
            self.capture(dialog, "source-replaced-with-mode-hidden")
            click(dialog.close_button)

        self.open_modal(w.brief.rows["planes"], "short", replace, restore=False)
        w.simulation.leave()
        w.brief.summary()

        def reopened(dialog):
            panel = switch(dialog, True)
            assert opening_state(panel) == (None, None, None, None)
            choose_datum(dialog, 61)
            self.add(dialog, 60)
            choose_opening(dialog, 1, mouse=True)
            paired_result(dialog, (61, 60), LONG_SLOT)

        self.open_modal(w.brief.rows["planes"], CASE_LABELS[LONG], reopened)

    def shared_wall(self, dialog):
        panel = switch(dialog, True)
        choose_datum(dialog, 64)
        self.add(dialog, 8)
        choose_opening(dialog, 69, mouse=True, kind="counterbore", total=2)
        wide = paired_result(dialog, BOTTOM_DATUMS, BOTTOM_WIDE)
        point = depth_point(dialog, (68,))
        filter_text(dialog, "F69 pilot")
        (index, text), = rows(panel.table)
        assert "pilot hole" in text.casefold(), text
        prior = committed(dialog)
        click(dialog.view, point)
        unchanged(dialog, prior)
        text = panel_text(panel)
        assert "shared" in text and "filtered out" in text, text
        assert paired_result(dialog, BOTTOM_DATUMS, BOTTOM_WIDE) is wide
        self.capture(dialog, "shared-face-filtered")
        choose_item(panel.table, index, True)
        pilot = paired_result(dialog, BOTTOM_DATUMS, BOTTOM_PILOT)
        assert pilot.axis[2] > 0 > wide.axis[2]

    def display_box(self, dialog):
        panel = switch(dialog, True)
        datums = DISPLAY_SHOULDER, 1
        choose_datum(dialog, datums[0])
        self.add(dialog, datums[1])
        assert len(rows(panel.table)) == 3
        for kind, (entry_key, faces, signed) in (("counterbore", DISPLAY_WIDE), ("pilot", DISPLAY_PILOT)):
            choose_opening(dialog, 163, mouse=True, kind=kind, total=2)
            entry = paired_result(dialog, datums, (entry_key, faces, (signed, -16.07)))
            check_display_entry(entry, pilot=kind == "pilot")

    def rev(self, dialog):
        switch(dialog, True)
        choose_datum(dialog, 48)
        self.add(dialog, 2)
        choose_opening(dialog, 11)
        hole = paired_result(dialog, REV_DATUMS, REV_HOLE)
        self.capture(dialog, "rev-zero-positive")
        choose_opening(dialog, 1)
        slot = paired_result(dialog, REV_DATUMS, REV_SLOT)
        assert hole.axis[0] < 0 < slot.axis[0]

    def tilted(self, dialog):
        panel = switch(dialog, True)
        choose_datum(dialog, 46)
        self.add(dialog, 32)
        choose_opening(dialog, 67)
        paired_result(dialog, TILTED_DATUMS, TILTED_HOLE)
        assert -1e-11 < panel.reading.signed_mm < -1e-12
        self.capture(dialog, "tilted-residual")

    def empty(self, dialog):
        exact(dialog, 4)
        exact(dialog, 11)
        panel = switch(dialog, True)
        assert opening_state(panel)[1:] == (None, None, None)
        assert not rows(panel.table) and not panel.details.toPlainText()
        assert not available(panel.change_second) and not available(panel.remove_second)
        assert not panel.change_second.isVisible()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("SHORT_STEP", "LONG_STEP", "RECESSES", "REV_STEP", "LIBRARIES"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--extra", metavar="WORKBENCH", type=Path)
    parser.add_argument("--views", metavar="DIR", type=Path)
    args = parser.parse_args()
    assert __debug__ and os.environ.get("QT_QPA_PLATFORM") == "offscreen"
    files = original_paths(args.SHORT_STEP, args.LONG_STEP, args.RECESSES, args.REV_STEP, args.extra)
    library = args.LIBRARIES.absolute() / "Copenhagen.tools"
    pins = {path: ORIGINALS[name][0] for name, path in files.items()}
    pins[library] = COPENHAGEN
    verify_inputs(pins)
    views = args.views.resolve() if args.views else None
    if views:
        assert not any(views.is_relative_to(path) for path in (ROOT, *(p.parent.resolve() for p in pins)))
        views.mkdir(mode=0o700)

    app = W.QApplication([])
    assert app.platformName() == "offscreen"
    try:
        for width, height in SIZES:
            with TemporaryDirectory(prefix="qcam-paired-offsets-") as directory:
                window = MainWindow(reader_python=Path(os.environ["QCAM_READER_PYTHON"]),
                                    recovery=DraftShelf(Path(directory) / "Drafts").new())
                check = Check(window, views, width)
                try:
                    window.resize(width, height)
                    window.show()
                    window.activateWindow()
                    app.processEvents()
                    assert window.size() == C.QSize(width, height)
                    assert (window.rail.width() < 60) == (width < 1150)
                    check.short_plate(files[SHORT], library)
                    check.replace_source(files[LONG])
                    check.original(BOTTOM, files[BOTTOM], check.shared_wall)
                    if width == 1440:
                        check.original(REV, files[REV], check.rev)
                        check.original(BASE, files[BASE], check.tilted)
                        if DOOR in files:
                            check.original(DOOR, files[DOOR], check.empty)
                        if DISPLAY in files:
                            check.original(DISPLAY, files[DISPLAY], check.display_box)
                finally:
                    with patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Discard):
                        window.close()
                    app.processEvents()
        for width, _ in SIZES:
            print(f"PASS offscreen paired opening offsets {width}", flush=True)
    finally:
        verify_inputs(pins)


if __name__ == "__main__":
    main()

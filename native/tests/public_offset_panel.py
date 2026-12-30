"""Exercise temporary Design opening offsets on unchanged STEP files in offscreen Qt."""

import argparse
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
from tests.public_opening_navigation import cam_record, last_good, verify_inputs
from tests.public_opening_offsets import (
    BASE, BOTTOM, DISPLAY, DOOR, LONG, ORIGINALS, PLATFORM, REV, SENSOR_BOX,
    SENSOR_COVER, SHORT, TOP, near, original_paths,
)
from tests.public_plane_panel import (
    COPENHAGEN, PLATE_SKINS, SIZES, Check as PlaneCheck, drag, exact, key, pair,
    pixel, reading as pair_reading, skin_pixel, tab_to, visible,
)
from tests.public_rim import click
from tests.public_workbench import modal, wait

# Independent expectations from the frozen N45 CAD brief. These are one-based F numbers.
CASE_LABELS = {
    LONG: "long", REV: "rev", BOTTOM: "COVERCHECK_BOTTOM", PLATFORM: "MAGNETIC_PLATFORM",
    SENSOR_BOX: "MINI-fsenzor-box", BASE: "Ko-Base", DOOR: "MINI-inspection-door",
    DISPLAY: "MINI-display-box", SENSOR_COVER: "MINI-fsenzor-cover", TOP: "COVERCHECK_TOP",
}
FACE_TOKEN = re.compile(r"\bF([1-9][0-9]*)\b", re.IGNORECASE)
NUMBERS = re.compile(r"(?<![\w.])[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?", re.IGNORECASE)
NEGATIVE_ZERO = re.compile(r"(?<![\d.])-0(?:\.0+)?(?=\s*(?:mm\b|$))", re.IGNORECASE)
DISPLAY_SHOULDER = 164
DISPLAY_WIDE = ("profile:168", (169, 163, 164), 1.52)
DISPLAY_PILOT = ("feature:1", (163,), -7.75)


def focus_key(code, modifier=Qt.NoModifier):
    focused = W.QApplication.focusWidget()
    assert focused is not None
    key(focused, code, modifier)


def filter_text(dialog, text):
    focus_key(Qt.Key_F, Qt.ControlModifier)
    query = W.QApplication.focusWidget()
    assert query in (dialog.query, dialog.offsets.query) and query.isVisible(), query
    key(query, Qt.Key_A, Qt.ControlModifier)
    if text:
        QTest.keyClicks(query, text)
    else:
        key(query, Qt.Key_Backspace)
    W.QApplication.processEvents()
    assert query.text() == text
    return query


def rows(table):
    model, root = table.model(), table.rootIndex()
    result = []
    for row in range(model.rowCount(root)):
        if isinstance(table, W.QTreeView):
            hidden = table.isRowHidden(row, root)
        else:
            hidden = table.isRowHidden(row)
        if not hidden:
            # The built-in QListWidget model exposes a single column.
            count = 1 if isinstance(table, W.QListView) else model.columnCount(root)
            indexes = [model.index(row, col, root) for col in range(count)]
            texts = [str(index.data(Qt.DisplayRole) or "") for index in indexes]
            result.append((indexes[0], " ".join(texts)))
    return result


def choose_item(table, index, mouse):
    if mouse:
        table.scrollTo(index)
        rect = table.visualRect(index)
        assert rect.isValid() and table.viewport().rect().contains(rect.center()), rect
        click(table.viewport(), rect.center())
    else:
        tab_to(table)
        # Keyboard tests only take a unique filtered row. Arrow navigation does
        # not commit the temporary reading.
        key(table, Qt.Key_Down)
        assert table.currentIndex().row() == index.row()
        key(table, Qt.Key_Return)


def find_datum(dialog, number, *, mouse=False):
    offset = dialog.offsets
    before = offset.datum, offset.reading
    query = filter_text(dialog, f"F{number}")
    assert (offset.datum, offset.reading) == before
    if not mouse:
        key(query, Qt.Key_Return)
    if mouse or offset.datum is before[0]:
        candidates = [(table, index) for table in dialog.findChildren(W.QAbstractItemView)
                      if table.isVisible()
                      for index, label in rows(table) if label.strip().upper() == f"F{number}"]
        assert len(candidates) == 1, (number, candidates)
        choose_item(*candidates[0], mouse)
    assert offset.datum is not None and offset.datum.face == number - 1, number


def row_query(dialog, face, *, total=1):
    offset = dialog.offsets
    active = offset.reading
    query = filter_text(dialog, f"f{face}")
    assert query is offset.query and offset.reading is active
    result = rows(offset.table)
    assert len(result) == total, (face, [label for _, label in result])
    return result


def choose_opening(dialog, face, *, mouse=False, kind=None, total=1):
    offset = dialog.offsets
    active = offset.reading
    options = row_query(dialog, face, total=total)
    matches = [index for index, label in options if kind is None or kind.casefold() in label.casefold()]
    assert len(matches) == 1, (face, kind, options)
    if not mouse:
        tab_to(offset.table)
        key(offset.table, Qt.Key_Down)
        assert offset.reading is active, "Arrow navigation committed an opening."
    choose_item(offset.table, matches[0], mouse)


def label_texts(root):
    return [label for label in root.findChildren(W.QLabel) if label.isVisible() and label.text()]


def check_fit(label):
    visible(label)
    area, text = label.contentsRect(), label.text()
    if label.wordWrap():
        assert label.heightForWidth(label.width()) <= label.height() + 1, text
    elif label.textFormat() not in (Qt.RichText, Qt.MarkdownText):
        assert all(label.fontMetrics().horizontalAdvance(line) <= area.width() + 1
                   for line in text.splitlines()), text
        assert label.sizeHint().height() <= label.height() + 1, (text, label.height(), label.sizeHint())


def check_table_reading(table, entry, expected):
    model = table.model()
    columns = {str(model.headerData(col, Qt.Horizontal, Qt.DisplayRole)).casefold(): col
               for col in range(model.columnCount())}
    kind_col, face_col, signed_col = (columns[title] for title in ("opening", "face", "signed mm"))
    # The active reading can be retained even when this row is hidden by a filter.
    displayed, = [model.index(row, signed_col).data(Qt.DisplayRole)
                  for row in range(model.rowCount())
                  if model.index(row, kind_col).data(Qt.DisplayRole) == entry.kind
                  and model.index(row, face_col).data(Qt.DisplayRole) == f"F{entry.faces[0] + 1}"]
    if abs(expected) <= .00001:
        assert displayed.casefold() == "on plane", displayed
    else:
        near(float(displayed.replace("−", "-")), expected, 1e-8, "table signed offset")


def check_detail_reading(panel, reading, faces):
    detail, = [widget for widget in panel.findChildren(W.QPlainTextEdit) if widget.isVisible()]
    visible(detail)
    assert detail.isReadOnly()
    lines = detail.toPlainText().replace("−", "-").splitlines()

    def line(title):
        match, = [text for text in lines if text.casefold().startswith(title.casefold())]
        return match

    assert tuple(map(int, FACE_TOKEN.findall(line("Owned faces")))) == faces
    entry = reading.entry
    for title, expected in (("Center XYZ", entry.center_mm),
                            ("Datum outward normal", reading.datum.normal),
                            ("Reference axis", entry.axis)):
        values = tuple(map(float, NUMBERS.findall(line(title))))
        assert len(values) == 3, (title, lines)
        for value, component in zip(values, expected):
            near(value, component, 1e-7, title)
    size = "Diameter" if entry.length_mm is None else "Width"
    value, = map(float, NUMBERS.findall(line(size)))
    near(value, entry.size_mm, 1e-7, size)
    if entry.length_mm is not None:
        length, = map(float, NUMBERS.findall(line("Overall slot length")))
        near(length, entry.length_mm, 1e-7, "slot length")
    assert "recorded reference end" in " ".join(lines).casefold(), lines


def check_display_entry(entry, *, pilot=False):
    key, faces, _ = DISPLAY_PILOT if pilot else DISPLAY_WIDE
    kind, x, outward_x, diameter = ("Pilot hole", -34.93, -1., 3.5) if pilot else (
        "Counterbore", -25.66, 1., 6.5,
    )
    assert (entry.key, entry.kind, tuple(face + 1 for face in entry.faces)) == (key, kind, faces)
    for actual, expected in zip(entry.center_mm, (x, 48.96, 18.5), strict=True):
        near(actual, expected, 1e-8, (key, "reference center"))
    for actual, expected in zip(entry.axis, (outward_x, 0., 0.), strict=True):
        near(actual, expected, 1e-8, (key, "direction"))
    near(entry.size_mm, diameter, 1e-8, (key, "diameter"))


def result(dialog, datum, faces, expected):
    # The reading can add a line. Let nested card and inspector layout
    # requests finish before checking the rendered bounds.
    QTest.qWait(20)
    offset = dialog.offsets
    actual = offset.reading
    stamped = tuple(face - 1 for face in faces)
    assert actual is not None and actual.datum is offset.datum
    assert actual.datum.face == datum - 1 and actual.entry.faces == stamped, (datum, faces, actual)
    near(actual.signed_mm, expected, 1e-8, (datum, faces))
    near(actual.distance_mm, abs(expected), 1e-8, (datum, faces, "absolute"))
    assert set(stamped) <= dialog.view._faces <= set(stamped) | {datum - 1}
    visible(offset.table)
    assert offset.table.horizontalScrollBar().maximum() == 0, (
        offset.table.viewport().size(), offset.table.horizontalHeader().length(),
        [offset.table.columnWidth(i) for i in range(offset.table.columnCount())])

    notes = [(label, label.text().replace("−", "-")) for label in label_texts(offset)]
    rendered = "\n".join(text for _, text in notes)
    datum_label, = [label for label, text in notes if text.casefold().startswith("datum")]
    assert FACE_TOKEN.findall(datum_label.text()) == [str(datum)], rendered
    opening_label, = [label for label, text in notes if text.startswith(actual.entry.kind)]
    assert FACE_TOKEN.findall(opening_label.text()) == [str(faces[0])], rendered
    scope, = [label for label, text in notes if "entry center to infinite plane" in text.casefold()]
    sign_rule, = [label for label, text in notes if "outward normal" in text.casefold()]
    assert "along" in sign_rule.text().casefold() and "opposite" in sign_rule.text().casefold(), rendered
    assert not NEGATIVE_ZERO.search(rendered), rendered
    (signed, signed_text), = [(label, text) for label, text in notes if text.casefold().startswith("signed offset")]
    (absolute, absolute_text), = [(label, text) for label, text in notes
                                  if text.casefold().startswith("absolute distance")]
    assert signed is not absolute and absolute_text.casefold().endswith(" mm"), rendered
    distance, = map(float, NUMBERS.findall(absolute_text))
    near(distance, abs(expected), 1e-8, "absolute distance label")
    if abs(expected) <= .00001:
        assert "on plane within 0.00001 mm" in signed_text.casefold(), rendered
    else:
        assert signed_text.casefold().endswith(" mm"), rendered
        signed_value, = map(float, NUMBERS.findall(signed_text))
        near(signed_value, expected, 1e-8, "signed offset label")
    for label in (datum_label, opening_label, scope, sign_rule, signed, absolute):
        check_fit(label)
    check_table_reading(offset.table, actual.entry, expected)
    check_detail_reading(offset, actual, faces)
    return actual


def depth_point(dialog, face_ids):
    """Pick an interior depth-buffer sample from the rendered original."""
    view = dialog.view
    for projection in ("Iso", "XY", "XZ", "YZ"):
        click(dialog.cameras[projection])
        rect = view.rect().adjusted(8, 48, -8, -48)
        for y in range(rect.top(), rect.bottom(), 2):
            for x in range(rect.left(), rect.right(), 2):
                point = C.QPointF(x, y)
                face = view.face_at(point)
                if face in face_ids and all(view.face_at(point + C.QPointF(dx, dy)) == face
                                            for dx, dy in ((1, 0), (0, 1), (-1, 0), (0, -1))):
                    return point.toPoint()
    raise AssertionError(f"No visible original rim-wall sample for {tuple(i + 1 for i in face_ids)}")


def clear_mode(dialog):
    button, = [control for control in dialog.findChildren(W.QPushButton)
               if control.isVisible() and control.text().strip("&").casefold() == "clear"]
    click(button)


def switch(dialog, offsets, *, keyboard=False):
    button = dialog.offsets_button if offsets else dialog.pair_button
    assert button.isCheckable() and button.accessibleName() == button.text()
    if keyboard:
        tab_to(button)
        key(button, Qt.Key_Space)
    else:
        click(button)
    assert dialog.offsets_button.isChecked() is offsets
    assert dialog.pair_button.isChecked() is not offsets
    if offsets:
        assert dialog.offsets.table.accessibleName() == "Opening offsets"
        assert dialog.view.width() > 350 and dialog.view.height() > 300
    return dialog.offsets


def dismiss(dialog):
    for _ in range(3):
        if not dialog.isVisible():
            break
        focus_key(Qt.Key_Escape)
    assert dialog.result() == W.QDialog.Rejected


class Check(PlaneCheck):
    def opening_offset_command(self, button, inspect=None):
        w = self.w
        seen, errors = [], []
        follow = C.QTimer(w)
        follow.setSingleShot(True)

        def opened():
            dialog = W.QApplication.activeModalWidget()
            if dialog is None:
                return
            seen.append(dialog.windowTitle())
            try:
                wait(dialog.isActiveWindow)
                self.dialog(dialog, "short")
                assert dialog.pair_button.isChecked()
                inspect(dialog)
            except Exception as exc:
                errors.append(exc)
            finally:
                if dialog.isVisible():
                    dialog.reject()

        def search(dialog):
            assert dialog.windowTitle() == "Find a command" and dialog.query.hasFocus()
            QTest.keyClicks(dialog.query, "opening offsets")
            if button is None:
                assert dialog.results.count() == 0
                key(dialog.query, Qt.Key_Escape)
                assert dialog.result() == W.QDialog.Rejected
                return
            assert dialog.results.count() == 1
            assert "measure planes" in dialog.results.currentItem().text().casefold()
            follow.start(120)
            key(dialog.query, Qt.Key_Return)
            assert dialog.result() == W.QDialog.Accepted and dialog.selected[1] is button

        follow.timeout.connect(opened)
        try:
            w.activateWindow()
            w.viewport.setFocus()
            wait(lambda: w.viewport.hasFocus())
            modal(lambda: key(w.viewport, Qt.Key_K, Qt.ControlModifier), search)
        finally:
            follow.stop()
            follow.deleteLater()
        if errors:
            raise errors[0]
        assert seen == (["Measure planes"] if button is not None else []), seen
        if button is not None:
            self.focus_return(w.commands)

    def open_modal(self, button, model, inspect, *, keyboard=False, restore=True):
        self.control(button)

        def exercise(dialog):
            self.dialog(dialog, model)
            assert dialog.pair_button.text() == "Plane pair" and dialog.pair_button.isChecked()
            assert dialog.offsets_button.text() == "Opening offsets"
            inspect(dialog)
            if dialog.isVisible():
                dismiss(dialog)

        if keyboard:
            self.w.activateWindow()
            self.w.viewport.setFocus()
            wait(lambda: self.w.viewport.hasFocus())
            tab_to(button)
            modal(lambda: key(button, Qt.Key_Space), exercise)
        else:
            modal(lambda: click(button), exercise)
        if restore:
            self.focus_return(button)

    def empty_datum(self, d):
        offsets = switch(d, True)
        assert offsets.datum is offsets.reading is None
        click(d.cameras["YZ"])
        aperture = pixel(d.view, (-21.5, 24., -21.5), None)
        click(d.view, aperture)
        assert offsets.datum is offsets.reading is None
        click(d.view, skin_pixel(d.view, 1))
        assert offsets.datum.face == 1 and offsets.reading is None
        choose_opening(d, 10, mouse=True)
        result(d, 2, (10,), 0.)
        clear_mode(d)
        assert offsets.datum is offsets.reading is None
        switch(d, False)
        pair(d, None, None)

    def short_roundtrip(self, d):
        exact(d, 2)
        exact(d, 23)
        pair_reading(d, PLATE_SKINS)
        drag(d.view, C.QPoint(28, -12))
        focus_view = d.view._rotation, d.view._zoom, C.QPointF(d.view._pan)
        saved_pair, plane_filter = d.reading, d.query.text()
        self.capture(d, "pair")
        offsets = switch(d, True, keyboard=True)
        assert (d.view._rotation, d.view._zoom, d.view._pan) == focus_view
        assert offsets.datum is d.a and offsets.reading is None

        click(offsets.change_datum)
        self.capture(d, "datum-change")
        find_datum(d, 27, mouse=True)
        choose_opening(d, 10)
        first = result(d, 27, (10,), -16.)
        self.capture(d, "signed")
        other_rows = row_query(d, 1)
        assert all(10 not in map(int, FACE_TOKEN.findall(label)) for _, label in other_rows)
        assert offsets.reading is first
        rendered = " ".join(label.text().casefold() for label in label_texts(d))
        assert "filtered out" in rendered, rendered
        assert "f10" in rendered and "-16" in rendered.replace("−", "-"), rendered
        assert "browsing f1" in offsets.table.accessibleDescription().casefold()
        query = filter_text(d, "")
        table = offsets.table
        assert table.item(table.currentRow(), 1).text() == "F10"
        assert offsets.reading is first and "browsing" not in table.accessibleDescription().casefold()
        # Arrow navigation has a visible, separate browse status and never commits.
        key(query, Qt.Key_Up)
        browsing = table.item(table.currentRow(), 1).text()
        assert browsing != "F10" and offsets.reading is first
        assert f"browsing {browsing}".casefold() in offsets._status.text().casefold()
        key(query, Qt.Key_Down)
        assert table.item(table.currentRow(), 1).text() == "F10" and offsets.reading is first
        assert "browsing" not in offsets._status.text().casefold()
        filter_text(d, "sLoT")
        assert rows(offsets.table) and all("slot" in label.casefold() for _, label in rows(offsets.table))
        assert offsets.reading is first
        query = filter_text(d, "F9999")
        assert not rows(offsets.table)
        key(query, Qt.Key_Return)
        assert offsets.reading is first
        rendered = " ".join(label.text().casefold() for label in label_texts(offsets))
        assert "no matching openings" in rendered and "filtered out" in rendered, rendered
        assert result(d, 27, (10,), -16.) is first
        focus_key(Qt.Key_Escape)
        assert d.isVisible() and offsets.query.hasFocus() and not offsets.query.text()
        assert offsets.reading is first

        # Empty apertures, the exterior skin, hover, orbit and pan keep the reading.
        click(d.cameras["YZ"])
        click(d.view, pixel(d.view, (-21.5, 24., -21.5), None))
        click(d.view, skin_pixel(d.view, 1))
        assert offsets.reading is first and offsets.datum.face == 26
        QTest.mouseMove(d.view, d.view.rect().center())
        drag(d.view, C.QPoint(20, -12))
        drag(d.view, C.QPoint(20, 12), Qt.ShiftModifier)
        assert offsets.reading is first and offsets.datum.face == 26
        rotated_wall = depth_point(d, (2, 20, 49, 50))
        click(d.view, rotated_wall)
        slot = result(d, 27, (3, 21, 50, 51), -8.242640687)
        assert slot.entry.key == "slot:2"

        # A cancelled replacement retains both the datum and the row.
        click(offsets.change_datum)
        filter_text(d, "F26")
        focus_key(Qt.Key_Escape)
        assert d.isVisible() and offsets.reading is slot
        focus_key(Qt.Key_Escape)
        assert d.isVisible() and offsets.reading is slot and offsets.datum.face == 26

        click(offsets.change_datum)
        find_datum(d, 26)
        assert offsets.reading.entry is slot.entry
        assert offsets.reading.datum is offsets.datum and offsets.datum.face == 25
        click(offsets.change_datum)
        find_datum(d, 27)
        slot = result(d, 27, (3, 21, 50, 51), -8.242640687)
        assert offsets.reading.entry.key == "slot:2"
        row_query(d, 3)
        saved_query = offsets.query.text()
        switch(d, False, keyboard=True)
        assert d.reading is saved_pair and d.query.text() == plane_filter
        pair_reading(d, PLATE_SKINS)
        assert d.view._faces == frozenset({22})
        self.capture(d, "restored-pair")
        switch(d, True, keyboard=True)
        assert offsets.reading is slot and offsets.query.text() == saved_query
        result(d, 27, (3, 21, 50, 51), -8.242640687)

        if self.width == 1440:
            current, pose = d.size(), (d.view._rotation, d.view._zoom, C.QPointF(d.view._pan))
            for width in (1099, 1100):
                d.resize(width, d.height())
                W.QApplication.processEvents()
                assert d.width() == width
                assert (d.inspector.width() < 300) == (width < 1100)
                assert d.offsets.reading is slot and d.offsets.query.text() == saved_query
                assert (d.view._rotation, d.view._zoom, d.view._pan) == pose
                assert d.offsets.table.horizontalScrollBar().maximum() == 0
                result(d, 27, (3, 21, 50, 51), -8.242640687)
            d.resize(current)
        clear_mode(d)
        assert offsets.datum is offsets.reading is None
        switch(d, False)
        assert d.reading is saved_pair and d.query.text() == plane_filter
        pair_reading(d, PLATE_SKINS)

    def seeded(self, d):
        pair(d, 2, None)
        offset = switch(d, True, keyboard=True)
        assert offset.datum is d.a and offset.datum.face == 1
        choose_opening(d, 10)
        result(d, 2, (10,), 0.)

    def short_plate(self, short, library):
        w, sim = self.w, self.w.simulation
        self.open(short, ORIGINALS[SHORT][0])
        assert sim.library is sim.study is None
        self.setup_parent()
        button = w.brief.rows["planes"]
        saved = last_good(w)
        receipt = review_brief.encode(w.review_document(), w.stock, w.pin)
        draft = w.recovery.path.read_bytes()
        self.open_modal(button, "short", self.empty_datum)
        self.open_modal(button, "short", self.short_roundtrip, keyboard=True)
        assert last_good(w) == saved
        assert w.recovery.path.read_bytes() == draft
        assert review_brief.encode(w.review_document(), w.stock, w.pin) == receipt

        click(w.inspector_button)
        self.commands(None)
        self.opening_offset_command(None)
        click(w.inspector_button)
        self.commands(button)
        w.brief.open_detail("faces", picked="face:1")
        assert w.brief.measure_planes.text() == "Measure from F2"
        self.open_modal(w.brief.measure_planes, "short", self.seeded)
        w.brief.summary()

        assert sim.connect_file(library, expected_sha256=COPENHAGEN) and sim.active
        assert sim.source is w.doc.primary and sim.study.library is sim.library
        click(sim.play)
        wait(lambda: sim.slider.value() > 0)
        click(sim.play)
        sim.slider.setValue(4375)
        parked = cam_record(sim)
        click(w.sim_button)
        w.brief.summary()

        def pause_check(d):
            switch(d, True)
            find_datum(d, 28)
            choose_opening(d, 1, mouse=True)
            result(d, 28, (1, 28, 29, 30), 2.)
            dismiss(d)

        self.opening_offset_command(w.brief.rows["planes"], pause_check)
        click(w.sim_button)
        assert sim.active and cam_record(sim) == parked
        assert sim.slider.value() == 4375 and not sim.timer.isActive()
        click(sim.play)
        wait(lambda: sim.slider.value() > 4375)
        click(sim.play)

    def replace_source(self, long):
        w = self.w
        w.simulation.leave()
        w.brief.summary()
        source, epoch = w.doc.primary, w.generation

        def replace_open(d):
            exact(d, 2)
            exact(d, 23)
            pair_reading(d, PLATE_SKINS)
            offsets = switch(d, True)
            choose_opening(d, 10)
            result(d, 2, (10,), 0.)
            if self.width == 1024:
                switch(d, False)
                pair_reading(d, PLATE_SKINS)
                assert not offsets.isVisible() and offsets.reading is not None
            self.open(long, ORIGINALS[LONG][0])
            assert w.doc.primary is not source and w.generation > epoch
            assert d.isVisible() and d.a is d.b is d.reading is None
            assert offsets.datum is offsets.reading is None and not rows(offsets.table)
            assert not d.offsets_button.isEnabled()
            assert not d.view._faces
            self.capture(d, "source-changed")
            click(d.close_button)

        self.open_modal(w.brief.rows["planes"], "short", replace_open, restore=False)
        w.simulation.leave()
        w.brief.summary()

        def long_check(d):
            switch(d, True)
            find_datum(d, 61)
            choose_opening(d, 1)
            row = result(d, 61, (1, 63, 160, 161), -8.242640687)
            assert row.entry.key == "slot:0"

        self.open_modal(w.brief.rows["planes"], "long", long_check)

    def original(self, name, path, inspect):
        self.open(path, ORIGINALS[name][0])
        self.w.simulation.leave()
        self.w.brief.summary()
        self.open_modal(self.w.brief.rows["planes"], CASE_LABELS[name], inspect)

    def shared_wall(self, d):
        offsets = switch(d, True)
        find_datum(d, 64)
        choose_opening(d, 69, mouse=True, kind="counterbore", total=2)
        wide = result(d, 64, (63, 69, 64), 3.)
        assert wide.entry.key == "profile:62"
        point = depth_point(d, (68,))
        click(d.view, point)
        assert offsets.reading is wide
        self.capture(d, "ambiguous")
        filter_text(d, "F9999")
        assert not rows(offsets.table)
        click(d.view, point)
        assert offsets.reading is wide and not rows(offsets.table)
        warning = offsets._status.text().casefold()
        assert "shared" in warning and "clear the filter" in warning and "filtered out" in warning, warning
        filter_text(d, "F69 pilot")
        (pilot_index, pilot_row), = rows(offsets.table)
        assert "pilot hole" in pilot_row.casefold(), pilot_row
        click(d.view, point)
        assert offsets.reading is wide
        text = " ".join(label.text().casefold() for label in label_texts(offsets))
        assert "shared" in text and "filtered out" in text, text
        assert result(d, 64, (63, 69, 64), 3.) is wide
        choose_item(offsets.table, pilot_index, True)
        pilot = result(d, 64, (69,), -4.5)
        assert pilot.entry.key == "feature:1" and pilot.entry.axis[2] > 0 > wide.entry.axis[2]

    def display_box(self, d):
        offsets = switch(d, True)
        find_datum(d, DISPLAY_SHOULDER)
        assert len(rows(offsets.table)) == 3 and offsets.reading is None
        choose_opening(d, 163, mouse=True, kind="counterbore", total=2)
        wide = result(d, DISPLAY_SHOULDER, *DISPLAY_WIDE[1:])
        check_display_entry(wide.entry)
        filter_text(d, "F163 through hole")
        assert not rows(offsets.table) and offsets.reading is wide
        query = filter_text(d, "F163 pilot")
        (_, label), = rows(offsets.table)
        assert "Pilot hole" in label and offsets.reading is wide
        key(query, Qt.Key_Return)
        pilot = result(d, DISPLAY_SHOULDER, *DISPLAY_PILOT[1:])
        check_display_entry(pilot.entry, pilot=True)

    def other_originals(self, files):
        def rev(d):
            offset = switch(d, True)
            find_datum(d, 48)
            choose_opening(d, 11)
            hole = result(d, 48, (11,), 0.)
            choose_opening(d, 1)
            slot = result(d, 48, (1, 2, 3, 4), -3.)
            assert hole.entry.axis[0] < 0 < slot.entry.axis[0]
            click(offset.change_datum)
            find_datum(d, 5)
            result(d, 5, (1, 2, 3, 4), 0.)
            choose_opening(d, 11)
            result(d, 5, (11,), -3.)

        def sample(d, datum, pick, faces, signed):
            switch(d, True)
            find_datum(d, datum)
            choose_opening(d, pick)
            return result(d, datum, faces, signed)

        def blind_slot(d):
            reading = sample(d, 81, 81, (81, 28, 29, 30, 31), 2.2)
            near(reading.entry.size_mm, 6.35, 1e-8, "blind slot width")
            near(reading.entry.length_mm, 26.5, 1e-8, "blind slot overall length")

        def empty(d):
            offsets = switch(d, True)
            assert not rows(offsets.table) and offsets.reading is None
            text = " ".join(label.text().casefold() for label in label_texts(d))
            assert "no " in text and any(word in text for word in ("entries", "openings", "centers")), text
            switch(d, False)
            exact(d, 4)
            exact(d, 22)
            pair_reading(d, (4, 22, 9.45, 0., None))

        def one_wide(d):
            actual = sample(d, 2, 1, (1, 3), 0.)
            assert actual.entry.key == "profile:0" and actual.entry.kind == "Countersink"
            filter_text(d, "")
            assert len(rows(d.offsets.table)) == 1

        self.original(REV, files[REV], rev)
        self.original(PLATFORM, files[PLATFORM], blind_slot)
        self.original(BASE, files[BASE], lambda d: sample(d, 95, 65, (65, 66), -4.234))
        self.original(SENSOR_BOX, files[SENSOR_BOX], lambda d: sample(d, 137, 94, (94, 95), -6.25))
        if DOOR in files:
            self.original(DOOR, files[DOOR], empty)
            self.original(SENSOR_COVER, files[SENSOR_COVER], one_wide)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("SHORT_STEP", "LONG_STEP", "RECESSES", "REV_STEP", "LIBRARIES"):
        parser.add_argument(arg, type=Path)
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
            with TemporaryDirectory(prefix="qcam-offsets-") as directory:
                window = MainWindow(reader_python=Path(os.environ["QCAM_READER_PYTHON"]),
                                    recovery=DraftShelf(Path(directory) / "Drafts").new())
                check = Check(window, views, width)
                try:
                    window.resize(width, height)
                    window.show()
                    window.activateWindow()
                    app.processEvents()
                    if width == 1440:
                        for edge in (1149, 1150):
                            window.resize(edge, height)
                            app.processEvents()
                            assert (window.rail.width() < 60) == (edge < 1150)
                        window.resize(width, height)
                    assert window.size() == C.QSize(width, height)
                    check.short_plate(files[SHORT], library)
                    check.replace_source(files[LONG])
                    if width == 1440:
                        check.other_originals(files)
                    check.original(BOTTOM, files[BOTTOM], check.shared_wall)
                    if DISPLAY in files:
                        check.original(DISPLAY, files[DISPLAY], check.display_box)
                finally:
                    with patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Discard):
                        window.close()
                    app.processEvents()
                print(f"PASS offscreen opening offsets {width}", flush=True)
    finally:
        verify_inputs(pins)


if __name__ == "__main__":
    main()

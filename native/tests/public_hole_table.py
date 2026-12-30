"""Check Design's hole table on five unchanged public STEP files, offscreen."""
import argparse
from collections import Counter
from dataclasses import replace
from hashlib import sha256
from math import cos, dist, hypot, radians, sin, tau
import os
from pathlib import Path
import re
import runpy
from statistics import median
import sys
from time import monotonic
from threading import Event
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT / "launch.py"))["verify"]()
sys.path.insert(0, str(ROOT))

from PySide6.QtTest import QTest
from qcam_core import part_review
from qcam_core.openings import scan_openings
from qcam_native import inspection_detail
from qcam_native.hole_table import HoleTable
from qcam_native.navigation import CommandDialog, enabled
from qcam_native.qt_compat import Qt, QtCore as C, QtWidgets as W
from qcam_native.setup_widgets import WorkspaceDialog
from qcam_native.workspace import MainWindow
from tests.public_rim import click
from tests.public_workbench import modal, wait
from tests.test_code_panel import modals


ORIGINALS = {
    "1123-0048-0048.STEP": "a028b681e9aa899326a5f32d244c432665659507f1b53c208d6fd3dba28c684f",
    "1123-0048-0144.STEP": "7d339d45bc1b8324045a3fe8a59feb29a4a74ea79a6fd9fe31d2c618ea7a1911",
    "COVERCHECK_BOTTOM.STEP": "2b9b78c100c49496123c06c7da94850c7630f883134e8533d4165c1f7f530c39",
    "MAGNETIC_PLATFORM.STEP": "013d70cf2cbebd0c58b35a6908193a5608f8e8195156de37cc795ee91bc13f7f",
    "Ko-Base.STEP": "c52b54ae04da6d690318fe286540d6ee3036293ca82053d4bc976f185aafebf3",
}
SIZES = ((1024, 680), (1440, 900))
TERMS = ("hole table", "bore coordinates", "holes")
CENTER, A, B = (-21.5, 24., -21.5), (-21.5, 8., -5.5), (-21.5, 40., -5.5)
ORIGIN = (0., 0., 0.)
NUMBER = re.compile(r"[+−-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?")


def verify_inputs(paths):
    assert set(ORIGINALS) == {p.name for p in paths}
    for path in paths:
        assert not path.is_symlink()
        assert sha256(path.read_bytes()).hexdigest() == ORIGINALS[path.name], path.name


def number(text):
    return float(text.strip().replace("−", "-"))


def displayed(text, expected):
    """Allow only the rounding indicated by the number actually displayed."""
    assert NUMBER.fullmatch(text), text
    value = number(text)
    assert value or not text.startswith(("-", "−")), text
    mantissa, _, exponent = text.lower().partition("e")
    places = len(mantissa.partition(".")[2])
    tolerance = .5 * 10. ** (int(exponent or 0) - places) + 1e-8
    assert abs(value - expected) <= min(tolerance, .00051), (text, expected)
    return value


def detail_vector(detail, names, expected):
    for line in detail.casefold().splitlines():
        if all(name in line for name in names):
            values = NUMBER.findall(line)
            for i in range(len(values) - 2):
                if dist(tuple(map(number, values[i:i+3])), expected) <= 1e-5:
                    return
    raise AssertionError((names, expected, detail))


def row_keys(d):
    return [d.table.item(i, 0).data(Qt.UserRole) for i in range(d.table.rowCount())
            if not d.table.isRowHidden(i)]


def row_number(d, key):
    rows = [i for i in range(d.table.rowCount()) if not d.table.isRowHidden(i)
            and d.table.item(i, 0).data(Qt.UserRole) == key]
    assert len(rows) == 1, (key, row_keys(d))
    return rows[0]


def row_text(d, key):
    return [d.table.item(row_number(d, key), i).text().strip() for i in range(8)]


def selected(d):
    item = d.table.item(d.table.currentRow(), 0)
    return item.data(Qt.UserRole) if item else None


def select(d, key, *, double=False):
    item = d.table.item(row_number(d, key), 0)
    d.table.scrollToItem(item)
    point = d.table.visualItemRect(item).center()
    target = d.table.viewport()
    if double:
        assert target.visibleRegion().contains(point)
        # Establish the cell's current row before the double-click.
        click(target, point)
        QTest.mouseDClick(target, Qt.LeftButton, pos=point)
    else:
        click(target, point)
        assert selected(d) == key


def find(d, text, *, shortcut=False):
    if shortcut:
        wait(lambda: d.table.hasFocus())
        QTest.keyClick(d.table, Qt.Key_F, Qt.ControlModifier)
        assert d.query.hasFocus(), (d.focusWidget(), W.QApplication.focusWidget(), W.QApplication.activeWindow())
    else:
        d.query.setFocus()
    d.query.selectAll()
    if text:
        QTest.keyClicks(d.query, text)
    else:
        QTest.keyClick(d.query, Qt.Key_Backspace)


def coords(d, key, expected):
    return tuple(displayed(text, value) for text, value in zip(row_text(d, key)[4:7], expected))


def pixel(image, point):
    """Sample the screenshot at a logical viewport position, including HiDPI."""
    scale = image.devicePixelRatio()
    x, y = (round(coord * scale) for coord in (point.x(), point.y()))
    assert image.rect().contains(x, y), (point, image.size(), scale)
    return image.pixelColor(x, y)


def rim_blue(color):
    r, g, b, _ = color.getRgb()
    return b > 170 and b - r > 85 and b - g > 60


def screen_bore(view, opening, tangent):
    center = view._model_point(opening.center)
    radial_point = tuple(x + .5 * opening.diameter * dx
                         for x, dx in zip(opening.center, tangent))
    offset = view._model_point(radial_point) - center
    return center, hypot(offset.x(), offset.y())


def radial_rim(view, image, center, radius, faces, floor=None):
    """Match the rendered rim to hit testing on each side of the analytical radius."""
    widths, aligned = [], 0
    assert radius > 20
    for i in range(16):
        theta = (i + .2) * tau / 16
        direction = C.QPointF(cos(theta), sin(theta))
        inside = center + direction * (.66 * radius)
        outside = center + direction * (radius + 8)
        assert view.face_at(inside) == floor, (i, inside, view.face_at(inside))
        outer_face = view.face_at(outside)
        assert outer_face is not None and outer_face not in faces, (i, outer_face)
        assert not rim_blue(pixel(image, inside)) and not rim_blue(pixel(image, outside)), i
        if floor is None:
            color = pixel(image, inside)
            assert min(color.red(), color.green(), color.blue()) > 220, (i, color.name())
        blue = [j for j in range(-16, 17)
                if rim_blue(pixel(image, center + direction * (radius + j / 2)))]
        if blue:
            widths.append((max(blue) - min(blue) + 1) / 2)
            inner_hit = view.face_at(center + direction * (radius + min(blue) / 2 - 3))
            outer_hit = view.face_at(center + direction * (radius + max(blue) / 2 + 3))
            aligned += inner_hit == floor and outer_hit == outer_face
    assert len(widths) >= 12 and aligned >= 12, ("visible rim rays", widths, aligned)
    return median(widths)


def snapshot(w):
    """Include the live camera and bookkeeping that aren't in a review document."""
    v, sim = w.viewport, w.simulation
    return (w.doc, w.review_document(), w.generation, w.review_epoch,
            w.dirty, w.draft, tuple(w.history), tuple(w.redo_history), w.publication,
            w.stock, w.pin, w.brief.page, w.brief.isVisible(), w.inspector_button.isChecked(),
            w.path, w.file_digest, v._view_name, v._rotation, C.QPointF(v._pan), v._zoom,
            v._framed, tuple(v._faces), v.plane, v.measurement,
            sim.active, sim.source, sim.study, sim.slider.value())


def check_geometry(w, d, holes):
    """Compare presentation to the current reader index and the analytical scan."""
    assert isinstance(d, HoleTable) and isinstance(d, WorkspaceDialog)
    assert isinstance(d.table, W.QTableWidget)
    assert isinstance(d.query, W.QLineEdit) and isinstance(d.datum, W.QComboBox)
    assert isinstance(d.detail, W.QPlainTextEdit) and d.detail.isReadOnly()
    assert d.table.editTriggers() == W.QAbstractItemView.NoEditTriggers
    assert d.table.selectionMode() == W.QAbstractItemView.SingleSelection
    assert d.table.selectionBehavior() == W.QAbstractItemView.SelectRows
    assert d.selection is None
    assert d.table.columnCount() == 8
    headers = [d.table.horizontalHeaderItem(i).text() for i in range(8)]
    assert tuple(h.split()[0] for h in headers) == ("#", "Feature", "Ø", "Depth", "X", "Y", "Z", "Faces")
    assert d.datum.itemText(0) == "Model origin" and d.datum.itemData(0) is None
    assert d.datum.currentIndex() == 0
    body = w.doc.primary
    fresh = part_review.index_part(body.mesh, body.key)
    assert fresh == body.index and body.key == "step:" + ORIGINALS[body.name]
    words = "\n".join([d.windowTitle(), d.table.accessibleName(), d.table.toolTip(),
                        *headers, *(label.text() for label in d.findChildren(W.QLabel))])
    assert body.name in words and body.index.geometry_digest[:8] in words
    assert "mm" in words
    assert len(row_keys(d)) == len(holes) and set(row_keys(d)) == set(holes)
    supported = {key for key, hole in holes.items() if not hole.reason}
    brief_features = {feature["key"]: feature for feature in w.brief.features}
    assert d.datum.count() == len(supported) + 1
    assert {d.datum.itemData(i) for i in range(1, d.datum.count())} == supported
    for key, hole in holes.items():
        idx = int(key.split(":")[1])
        row = row_text(d, key)
        item = body.index.items[key]
        assert row[:2] == [str(idx + 1), item.label]
        for i in (0, 2, 3, 4, 5, 6):
            alignment = Qt.AlignmentFlag(d.table.item(row_number(d, key), i).textAlignment())
            assert alignment & Qt.AlignRight, (key, i)
        assert tuple(map(int, re.findall(r"F(\d+)\b", row[7]))) == tuple(i+1 for i in hole.faces)
        if hole.reason:
            assert row[2:7] == ["—"] * 5, row
            continue
        assert hole.faces == item.face_ids == tuple(brief_features[key]["face_ids"])
        assert dist(item.center_mm, hole.center) <= 1e-5
        displayed(row[2], hole.diameter)
        displayed(row[3], hole.depth)
        coords(d, key, hole.center)
        caption = d.datum.itemText(d.datum.findData(key))
        assert f"#{idx + 1}" in caption and item.label in caption
    if w.doc.selection in holes:
        assert selected(d) == w.doc.selection
    elif supported:
        assert selected(d) == next(key for key in row_keys(d) if key in supported)
    else:
        assert selected(d) == row_keys(d)[0]


class Check:
    def __init__(self, app, window, views):
        self.app, self.w, self.views = app, window, views
        self.holes = window.tools.holes
        self.focus_events = []

    def focus(self, widget):
        w = self.w
        # Start keyboard scenarios with an active offscreen owner. This is
        # separate from the focus observed immediately after a modal returns.
        w.activateWindow()
        widget.setFocus()
        wait(lambda: w.isActiveWindow() and widget.hasFocus())

    def focus_return(self, *targets):
        logical = self.w.focusWidget()
        assert logical in targets, (logical, targets)
        self.focus_events.append(self.app.focusWidget() in targets)

    def capture(self, widget, name):
        w = self.w
        assert widget.isVisible() and widget.width() <= w.width() and widget.height() <= w.height()
        if self.views:
            assert widget.grab().save(str(self.views / f"{name}-{w.width()}.png"))

    def settled(self, point, name, *, superseded=None):
        """Observe the delayed result and confirm it uses the existing camera."""
        w, v = self.w, self.w.viewport
        center, before = v._model_point(point), snapshot(w)
        v.grab()
        deadline = monotonic() + 8
        while v._refinement is None or v._refinement is superseded:
            assert monotonic() < deadline, (name, "refinement did not settle")
            QTest.qWait(15)
        frame = v._refinement
        assert 0 < frame.image.width() * frame.image.height() <= 1_600_000
        image = v.grab().toImage()
        self.capture(w, name)
        assert v._refinement is frame, (name, "repaint discarded a valid raster")
        assert before == snapshot(w) and (v._model_point(point) - center).manhattanLength() < .01
        return image, frame

    def through_rim(self, hole):
        w, v = self.w, self.w.viewport
        pins = w.review_document().inspection.pins
        assert hole.faces == (13,), "expected published wall F14"
        assert pins and v.measurement is not None and v.bore.key == hole.key
        previous, hosts = None, []
        for name, direction in (("entry", 1), ("reverse", -1)):
            if direction < 0:
                v.look("Left")
                v.frame_opening(hole)
            assert v.cube.front[0] * direction > .999
            image, previous = self.settled(hole.center, f"pinned-rim-{name}", superseded=previous)
            center, radius = screen_bore(v, hole, (0., 1., 0.))
            assert v.face_at(center) is None
            hosts.append(v.face_at(center + C.QPointF(0., radius + 8)))
            width = radial_rim(v, image, center, radius, hole.faces)
            assert .75 <= width <= 4.25, (name, width)
            assert w.review_document().inspection.pins == pins and w.doc.selection == hole.key
        assert None not in hosts and len(set(hosts)) == 2, ("near and far lip hosts", hosts)

    def size(self, width, height):
        self.w.resize(width, height)
        QTest.qWait(40)
        assert (self.w.width(), self.w.height()) == (width, height)
        assert (self.w.rail.width() < 60) == (width < 1150)

    def read(self, path):
        w = self.w
        with patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Discard):
            assert w.open_path(path, preview=True), w.alert.text()
            assert w.job and self.holes not in [button for _, button, _ in enabled(w)]
            wait(lambda: not w.job)
        assert w.doc.primary.name == path.name and w.brief_active and w.mode == "setup"
        assert w.doc.primary.key == "step:" + ORIGINALS[path.name]
        assert not w.simulation.library and not w.simulation.active

    def rows(self):
        return {row.key: row for row in scan_openings(self.w.doc.primary)
                if row.kind in ("Through hole", "Blind hole", "Bore segment")}

    def commands(self, callback):
        self.focus(self.w.commands)
        modal(lambda: QTest.keyClick(self.w.commands, Qt.Key_K, Qt.ControlModifier), callback)

    def check_action(self, d, term, target=None):
        assert d.windowTitle() == "Find a command" and d.query.hasFocus()
        d.query.clear()
        QTest.keyClicks(d.query, term)
        if target is None:
            assert d.results.count() == 0, (term, d.results.count())
        else:
            assert d.results.count() == 1, (term, d.results.count())
            item = d.results.currentItem()
            assert d.entries[item.data(Qt.UserRole)][1] is target, term

    def unavailable(self):
        assert not (self.holes.isVisibleTo(self.w) and self.holes.isEnabled())
        assert self.holes not in [button for _, button, _ in enabled(self.w)]

        def inspect(d):
            for query in TERMS:
                self.check_action(d, query)
            QTest.keyClick(d.query, Qt.Key_Escape)

        self.commands(inspect)

    def open_button(self, callback):
        self.focus(self.holes)
        modal(lambda: click(self.holes), callback)

    def open_command(self, term, callback):
        def open_holes(d):
            self.check_action(d, term, self.holes)
            QTest.keyClick(d.query, Qt.Key_Return)

        # The chooser closes before the action starts its own event loop.
        self.focus(self.w.commands)
        modals(lambda: QTest.keyClick(self.w.commands, Qt.Key_K, Qt.ControlModifier),
               (CommandDialog, open_holes), (HoleTable, callback))

    def measure_and_pin(self, a, b):
        w = self.w
        pair = w.tools.pair
        click(w.tools.measure)
        assert pair.active
        pair.a.setCurrentIndex(pair.a.findData(a))
        pair.b.setCurrentIndex(pair.b.findData(b))
        assert "32.000 mm" in pair.reading.text() and "28.000 mm" in pair.reading.text()
        pair.name.setText("Independent center check")
        before = snapshot(w)
        self.unavailable()
        assert before == snapshot(w) and pair.active
        assert (pair.a.currentData(), pair.b.currentData(), pair.name.text()) == (
            a, b, "Independent center check")
        click(pair.pin)
        pin, = w.review_document().inspection.pins
        assert (pin.start, pin.end, pin.name) == (a, b, "Independent center check")
        for query in ("DI", "DIST"):
            def inspect(d):
                self.check_action(d, query, w.tools.measure)
                QTest.keyClick(d.query, Qt.Key_Escape)
            self.commands(inspect)
        self.focus(w.viewport)
        QTest.keyClick(w.viewport, Qt.Key_M)
        assert pair.active
        QTest.keyClick(self.app.focusWidget(), Qt.Key_Escape)
        assert not pair.active and w.review_document().inspection.pins == (pin,)

    def fit(self, d, name):
        for widget in (d.query, d.datum, d.detail, d.show_feature, d.table):
            assert widget.isVisible() and not widget.visibleRegion().isEmpty()
        assert d.table.horizontalScrollBar().maximum() == 0, "All eight columns must fit"
        self.capture(d, name)

    def accepted(self, before, key, faces, *, through, frame=True):
        w = self.w
        assert w.doc == replace(before[0], selection=key) and w.doc.primary is before[0].primary
        assert w.generation == before[2] and w.review_epoch == before[3] + 1
        assert tuple(w.history) == before[6] and tuple(w.redo_history) == before[7]
        assert (w.stock, w.pin) == before[9:11]
        assert w.doc.datum == before[0].datum and w.review_document().inspection == before[1].inspection
        assert w.brief.isVisible() and w.brief.page == "geometry"
        row = w.brief.entries[w.brief.items.currentRow()]
        assert (row["key"], tuple(row["face_ids"])) == (key, faces)
        assert set(w.viewport._faces) == set(faces)
        assert w.brief.section.isVisible() == through
        assert w.viewport.plane == before[22] and w.viewport.measurement == before[23]
        assert w.viewport.review_zoom() == before[1].inspection.zoom
        if frame:
            assert w.viewport._framed and set(w.viewport._framed[0]) == set(faces)
        self.focus_return(w.viewport)
        assert (w.simulation.active, w.simulation.source, w.simulation.study,
                w.simulation.slider.value()) == before[24:]

    def short_plate(self, path):
        w = self.w
        self.read(path)
        holes = self.rows()
        assert len(holes) == 9 and Counter(round(h.diameter, 5) for h in holes.values()) == {4.: 8, 14.: 1}
        for h in holes.values():
            assert h.kind == "Through hole" and not h.reason and abs(h.depth - 2.5) < 1e-5
            assert dist(h.axis, (1, 0, 0)) < 1e-5 and abs(h.center[0] + 21.5) < 1e-5

        def locate(point):
            key, = [h.key for h in holes.values() if dist(h.center, point) < 1e-5]
            wall, = w.doc.primary.index.items[key].face_ids
            assert w.doc.primary.mesh["faces"][wall]["kind"] == "Cylinder"
            return key

        center, a, b = map(locate, (CENTER, A, B))
        assert w.brief.quick_note.isVisible()
        w.brief.quick_note.setText("Keep this review note")
        self.measure_and_pin(a, b)
        for width, height in SIZES:
            self.size(width, height)
            if not w.brief.isVisible():
                click(w.inspector_button)
            w.brief.open_detail("geometry", picked=center)
            w.viewport.look("Isometric")
            click(w.tools.fit)
            assert w.brief.section.isVisible()
            self.capture(w, "baseline-section")
            for widget in (w.tools.measure, self.holes, w.tools.section, w.tools.annotations,
                           w.tools.fit, w.tools.reset):
                assert widget.isVisible() and widget.isEnabled()
                assert widget.visibleRegion().contains(widget.rect().center()), widget.accessibleName()
            controls = (w.tools.select, w.tools.measure, self.holes, w.tools.section,
                        w.tools.annotations, w.tools.fit, w.tools.reset)
            assert all(left.geometry().right() < right.geometry().left()
                       for left, right in zip(controls, controls[1:])), [c.geometry() for c in controls]
            assert w.tools.reset.text() or (not w.tools.reset.icon().isNull() and w.tools.reset.accessibleName())
            assert self.holes.accessibleName() == "Hole table" and not self.holes.isCheckable()
            assert "Bore coordinates" in self.holes.toolTip()
            assert self.holes.text() == "Holes" or not self.holes.icon().isNull()
            self.holes.setEnabled(False)
            self.unavailable()
            self.holes.setEnabled(True)
            self.holes.hide()
            self.unavailable()
            self.holes.show()
            if width == 1440:
                click(w.inspector_button)
                assert not w.brief.isVisible() and self.holes.isVisible()
                w.viewport.look("Top")
                w.viewport._magnify(2)
                assert w.viewport.review_zoom() > 1
            before = snapshot(w)

            def browse(d):
                check_geometry(w, d, holes)
                assert selected(d) == center
                coords(d, center, CENTER)
                assert abs(number(row_text(d, center)[2]) - 14.) < 1e-5
                detail = d.detail.toPlainText()
                assert "rim" in detail.casefold()
                detail_vector(detail, ("axis",), (1., 0., 0.))
                detail_vector(detail, ("entry",), CENTER)
                d.datum.setCurrentIndex(d.datum.findData(center))
                coords(d, a, (0., -16., 16.))
                coords(d, b, (0., 16., 16.))
                assert all("Δ" in d.table.horizontalHeaderItem(i).text() for i in (4, 5, 6))
                select(d, a)
                wall = row_text(d, a)[7]
                with patch.object(part_review, "index_part", wraps=part_review.index_part) as reindex:
                    find(d, f"4 tHrOuGh {wall.lower()}", shortcut=True)
                    assert row_keys(d) == [a] and selected(d) == a
                    find(d, "-16")
                    assert a in row_keys(d) and selected(d) == a
                    find(d, f"#{int(a.split(':')[1]) + 1}")
                    assert row_keys(d) == [a] and selected(d) == a
                    reindex.assert_not_called()
                assert d.datum.currentData() == center
                detail_vector(d.detail.toPlainText(), ("datum",), CENTER)
                detail_vector(d.detail.toPlainText(), ("entry",), A)
                assert "Ø4 mm · Depth 2.5 mm" in d.detail.toPlainText()
                assert "22.62742 mm (3D)" in d.detail.toPlainText()
                self.fit(d, "center-datum")
                assert not d.precision.isChecked()
                d.precision.setFocus()
                QTest.keyClick(d.precision, Qt.Key_Space)
                assert d.precision.isChecked() and selected(d) == a
                assert str(holes[a].depth) in d.detail.toPlainText()
                assert str(dist(holes[a].center, holes[center].center)) in d.detail.toPlainText()
                QTest.keyClick(d.precision, Qt.Key_Space)
                assert "22.62742 mm (3D)" in d.detail.toPlainText()
                d.datum.setCurrentIndex(d.datum.findData(a))
                find(d, "")
                coords(d, a, ORIGIN)
                coords(d, center, (0., 16., -16.))
                coords(d, b, (0., 32., 0.))
                find(d, "no-such-bore")
                assert not row_keys(d) and not d.show_feature.isEnabled()
                assert not d.detail.toPlainText().strip() and not d.precision.isEnabled()
                QTest.keyClick(d.query, Qt.Key_Return)
                assert d.isVisible() and d.selection is None
                QTest.keyClick(d.query, Qt.Key_Escape)
                assert d.isVisible() and not d.query.text() and len(row_keys(d)) == 9
                QTest.keyClick(d.query, Qt.Key_Escape)
                assert not d.isVisible() and d.result() == W.QDialog.Rejected

            self.open_button(browse)
            self.focus_return(self.holes, w.viewport)
            assert snapshot(w) == before

            def dismiss(d):
                assert d.datum.currentData() is None and selected(d) == center
                find(d, "through")
                button, = [button for button in d.findChildren(W.QPushButton)
                           if button.isVisible() and button.text().casefold() == "cancel"]
                click(button)
                assert d.result() == W.QDialog.Rejected and d.selection is None

            for term in ("hole table", "holes"):
                self.open_command(term, dismiss)
                assert snapshot(w) == before

            def activate(d):
                assert d.datum.currentData() is None
                find(d, "through", shortcut=True)
                old = selected(d)
                QTest.keyClick(d.query, Qt.Key_Down)
                assert selected(d) in row_keys(d) and selected(d) != old
                active = self.app.focusWidget()
                QTest.keyClick(active, Qt.Key_Up)
                assert selected(d) == old
                find(d, row_text(d, b)[7])
                assert selected(d) == b and d.show_feature.isEnabled()
                if width == 1024:
                    QTest.keyClick(d.query, Qt.Key_Return)
                else:
                    select(d, b, double=True)
                assert d.selection == b and d.result() == W.QDialog.Accepted

            self.open_command(TERMS[1], activate)
            self.accepted(before, b, holes[b].faces, through=True)
            if width == 1440:
                assert w.viewport._view_name == "Entry", "the bore is still seen edge-on"
            else:
                assert w.viewport._view_name == "Isometric", "a useful orientation was lost"
            self.settled(holes[b].center, "returned-through")
            if width == 1440:
                self.through_rim(holes[b])
        return center, a, b

    def layout_transition(self, key):
        w = self.w
        self.size(1149, 730)
        before = snapshot(w)

        def inspect(d):
            d.datum.setCurrentIndex(d.datum.findData(key))
            find(d, row_text(d, key)[7])
            assert selected(d) == key
            text = d.query.text()
            for width in (1150, 1149):
                self.size(width, 730)
                assert d.datum.currentData() == key and d.query.text() == text
                assert selected(d) == key and row_keys(d) == [key]
                self.fit(d, "rail-transition")
            QTest.keyClick(d.query, Qt.Key_Escape)
            QTest.keyClick(d.query, Qt.Key_Escape)

        self.open_button(inspect)
        assert snapshot(w) == before

    def clipped_selection(self, a):
        w = self.w
        w.tools.section.setCurrentIndex(w.tools.section.findData("Z"))
        before = snapshot(w)

        def inspect(d):
            find(d, row_text(d, a)[7])
            assert selected(d) == a
            click(d.show_feature)
            assert d.selection == a

        with patch.object(w.viewport, "frame_selection", wraps=w.viewport.frame_selection) as frame:
            self.open_button(inspect)
        self.accepted(before, a, self.rows()[a].faces, through=True, frame=False)
        assert w.viewport.selection_hidden() and "hidden by section" in w.tools.visibility.text()
        assert (w.viewport._view_name, w.viewport._rotation, w.viewport._pan,
                w.viewport._zoom, w.viewport._framed) == before[16:21]
        frame.assert_not_called()
        self.capture(w, "returned-clipped")
        w.tools.section.setCurrentIndex(w.tools.section.findData(None))

    def stale(self, short, long, key):
        w = self.w
        self.size(1440, 900)

        def refused(d, before):
            QTest.keyClick(d.query, Qt.Key_Return)
            assert d.isVisible() and d.selection is None and not d.show_feature.isEnabled()
            visible_text = " ".join(label.text() for label in d.findChildren(W.QLabel)
                                    if label.isVisible())
            assert "reopen" in visible_text.casefold()
            assert snapshot(w) == before
            QTest.keyClick(d.query, Qt.Key_Escape)
            QTest.keyClick(d.query, Qt.Key_Escape)
            assert d.result() == W.QDialog.Rejected and snapshot(w) == before

        def replace_while_open(d, same_file):
            first_body, generation = w.doc.primary, w.generation
            find(d, f"#{int(key.split(':')[1]) + 1}")
            assert selected(d) == key
            self.read(long)
            if same_file:
                self.read(short)
                assert w.doc.primary.key == first_body.key
                assert w.doc.primary.index == first_body.index
            else:
                assert w.doc.primary.key != first_body.key
            assert w.doc.primary is not first_body and w.generation > generation
            assert key in self.rows(), "Use a replacement with repeating occurrence keys"
            refused(d, snapshot(w))

        self.open_button(lambda d: replace_while_open(d, False))
        rows = self.rows()
        assert len(rows) == 29 and Counter(round(h.diameter, 5) for h in rows.values()) == {4.: 24, 14.: 5}
        before = snapshot(w)

        def long_plate(d):
            check_geometry(w, d, rows)
            for query, expected in (("#1", "feature:0"), ("#10", "feature:9")):
                find(d, query)
                assert row_keys(d) == [expected] and selected(d) == expected
            for key in rows:
                faces = row_text(d, "feature:9")[7]
                if any(faces != f"F{face+1}" and f"F{face+1}".startswith(faces) for face in rows[key].faces):
                    find(d, faces.lower())
                    assert row_keys(d) == ["feature:9"]
                    break
            QTest.keyClick(d.query, Qt.Key_Escape)
            QTest.keyClick(d.query, Qt.Key_Escape)

        self.open_button(long_plate)
        assert snapshot(w) == before
        self.read(short)
        self.open_button(lambda d: replace_while_open(d, True))

        def wrong_faces(d):
            find(d, f"#{int(key.split(':')[1]) + 1}")
            assert selected(d) == key
            feature_rows = [dict(row, face_ids=[row["face_ids"][0] + 1]) if row["key"] == key
                            else row for row in w.brief.features]
            with patch.object(w.brief, "features", feature_rows):
                refused(d, snapshot(w))

        self.open_button(wrong_faces)
        before = snapshot(w)
        feature_rows = [row for row in w.brief.features if row["key"] != key]

        def stale_on_return(d):
            find(d, f"#{int(key.split(':')[1]) + 1}")
            assert selected(d) == key
            # The dialog has initially validated and accepted. Change the
            # native link in the finished signal before exec() returns.
            d.finished.connect(lambda _: setattr(w.brief, "features", feature_rows))
            QTest.keyClick(d.query, Qt.Key_Return)
            assert d.selection == key and d.result() == W.QDialog.Accepted

        with patch.object(w.brief, "features", w.brief.features):
            with patch.object(w.viewport, "frame_selection", wraps=w.viewport.frame_selection) as frame:
                self.open_button(stale_on_return)
            frame.assert_not_called()
            assert "reopen" in w.alert.text().casefold()
        assert snapshot(w) == before

        mesh = w.doc.primary.mesh
        features = mesh["features"]
        changed = [dict(row, depth=row["depth"] + 1.) if i == int(key.split(":")[1]) else row
                   for i, row in enumerate(features)]
        with patch.dict(mesh, features=changed):
            self.focus(self.holes)
            click(self.holes)
            assert self.app.activeModalWidget() is None
            assert "reopen" in w.alert.text().casefold()
            assert snapshot(w) == before
        w.message()

    def mixed_cover(self, path):
        w = self.w
        self.read(path)
        rows = self.rows()
        blind, through, segment = (rows[f"feature:{i}"] for i in range(3))
        assert len(rows) == 3
        assert (blind.kind, blind.faces, blind.reason) == ("Blind hole", (42, 43), "")
        assert (through.kind, through.faces, through.reason) == ("Through hole", (68,), "")
        assert (segment.kind, segment.faces) == ("Bore segment", (62,)) and segment.reason
        for h, diameter, depth in ((blind, 4.9, 3.5), (through, 4.8, 4.5)):
            assert abs(h.diameter - diameter) < 1e-5 and abs(h.depth - depth) < 1e-5
        assert w.doc.selection != blind.key
        if w.brief.isVisible():
            click(w.inspector_button)
        before = snapshot(w)

        def choose(d):
            check_geometry(w, d, rows)
            assert d.datum.count() == 3
            find(d, "F63")
            assert selected(d) == segment.key and row_keys(d) == [segment.key]
            assert "unresolved" in d.detail.toPlainText().casefold()
            assert segment.reason in d.detail.toPlainText()
            assert not d.show_feature.isEnabled()
            self.fit(d, "unresolved")
            QTest.keyClick(d.query, Qt.Key_Return)
            assert d.isVisible() and d.selection is None
            select(d, segment.key, double=True)
            assert d.isVisible() and d.selection is None
            find(d, "complete rim f63")
            assert row_keys(d) == [segment.key]
            find(d, "f43")
            assert row_keys(d) == [blind.key] and selected(d) == blind.key
            detail = d.detail.toPlainText()
            assert "F43" in detail and "F44" in detail
            assert all(word in detail.casefold() for word in ("closed", "rim", "flat", "floor"))
            displayed(row_text(d, blind.key)[2], 4.9)
            displayed(row_text(d, blind.key)[3], 3.5)
            click(d.show_feature)
            assert d.selection == blind.key

        self.open_button(choose)
        self.accepted(before, blind.key, (42, 43), through=False)
        self.settled(blind.center, "returned-blind")

    def unresolved_only(self, path):
        self.read(path)
        rows = self.rows()
        assert len(rows) == 3 and all(row.kind == "Bore segment" and row.reason for row in rows.values())
        assert Counter(row.kind for row in scan_openings(self.w.doc.primary)) == {
            "Blind slot": 6, "Bore segment": 3}
        before = snapshot(self.w)

        def inspect(d):
            check_geometry(self.w, d, rows)
            assert not d.show_feature.isEnabled()
            words = " ".join(label.text().casefold() for label in d.findChildren(W.QLabel)
                             if label.isVisible())
            assert "0 supported" in words or "0 holes" in words
            assert "3 unresolved" in words and "slots" in words and "pockets" in words
            assert d.datum.count() == 1
            self.fit(d, "no-supported-bores")
            QTest.keyClick(d.table, Qt.Key_Return)
            assert d.isVisible() and d.selection is None
            QTest.keyClick(d.table, Qt.Key_Escape)

        self.open_button(inspect)
        assert snapshot(self.w) == before

    def pan_tilted_floor(self, opening, previous):
        w, v = self.w, self.w.viewport
        floor = opening.faces[1]

        def pan_to(y, *, pause=False):
            start = v._model_point(opening.center).toPoint()
            finish = C.QPoint(start.x(), y)
            QTest.mousePress(v, Qt.LeftButton, Qt.ShiftModifier, start)
            QTest.mouseMove(v, finish)
            if pause:
                v.grab()
                QTest.qWait(225)
                assert v._drag and v._detail.job is None and v._refinement is None
            QTest.mouseRelease(v, Qt.LeftButton, Qt.ShiftModifier, finish)
            assert abs(v._model_point(opening.center).y() - y) <= 1

        pose_zoom = v._zoom
        start = v._model_point(opening.center)
        pan_to(49, pause=True)
        assert v.face_at(start) != floor, "old centered hit survived the pan"
        image, cropped = self.settled(opening.center, "tilted-crop-edge", superseded=previous)
        center, radius = screen_bore(v, opening, (1., 0., 0.))
        for fraction in (-.3, 0., .3):
            x = center.x() + fraction * radius
            assert v.face_at(C.QPointF(x, 39)) is None
            for y in (43, 45, 47):
                within_floor = C.QPointF(x, y)
                assert v.face_at(within_floor) == floor
                assert not rim_blue(pixel(image, within_floor)), "crop drew an artificial selection edge"

        # Let a real render finish but hold its reply while the camera turns.
        rendered, release = Event(), Event()
        original_render = inspection_detail._render

        def delay_reply(*args):
            result = original_render(*args)
            rendered.set()
            assert release.wait(8)
            return result

        with patch.object(inspection_detail, "_render", delay_reply):
            try:
                pan_to(v.height() // 2)
                wait(rendered.is_set)
                old_job = v._detail.job
                rotation = v._rotation
                QTest.keyClick(v, Qt.Key_Up)
                v.grab()
                assert old_job.is_set() and v._refinement is None
                assert v._rotation != rotation and v._zoom == pose_zoom
            finally:
                release.set()
        floor_center = tuple(x - opening.depth * axis for x, axis in zip(opening.center, opening.axis))
        assert v.face_at(v._model_point(floor_center)) == floor
        assert v.face_at(center) != floor
        _, final = self.settled(floor_center, "tilted-after-rapid-view-change", superseded=cropped)
        assert final is not previous
        assert v.face_at(v._model_point(floor_center)) == floor
        assert (w.doc.selection, v._zoom) == (opening.key, pose_zoom)

    def tilted(self, path):
        self.read(path)
        rows = self.rows()
        assert tuple(row.faces for row in rows.values()) == ((64, 65), (68, 69), (66, 67), (62, 63))
        a, b, c, _ = rows.values()
        expected_axis = (0., -sin(radians(5)), -cos(radians(5)))
        assert abs(dist(a.center, b.center) - 99.90122810214) < 1e-5
        assert abs(dist(b.center, c.center) - 343.) < 1e-5
        for h in rows.values():
            assert h.kind == "Blind hole" and not h.reason and dist(h.axis, expected_axis) < 1e-5
            assert abs(h.diameter - 6.1) < 1e-5 and abs(h.depth - .5) < 1e-5
        before = snapshot(self.w)

        def inspect(d):
            check_geometry(self.w, d, rows)
            select(d, b.key)
            detail_vector(d.detail.toPlainText(), ("axis",), expected_axis)
            d.datum.setCurrentIndex(d.datum.findData(b.key))
            vectors = [coords(d, h.key, tuple(x-y for x, y in zip(h.center, b.center))) for h in (a, c)]
            for vector, distance in zip(vectors, (99.90122810214, 343.)):
                assert abs(dist(vector, ORIGIN) - distance) < .001
            assert any(vector[2] != 0 for vector in vectors)
            detail_vector(d.detail.toPlainText(), ("datum",), b.center)
            select(d, a.key)
            assert "99.90123 mm (3D)" in d.detail.toPlainText()
            self.fit(d, "tilted-blind")
            QTest.keyClick(d.table, Qt.Key_Escape)

        self.open_button(inspect)
        assert snapshot(self.w) == before

        def show_entry(d):
            d.datum.setCurrentIndex(d.datum.findData(b.key))
            select(d, a.key)
            click(d.show_feature)

        w, v = self.w, self.w.viewport
        for width, height in SIZES:
            self.size(width, height)
            if w.doc.selection == a.key:
                w.brief.open_detail("geometry", picked=b.key)
            v.look("Isometric")
            before = snapshot(w)
            self.open_button(show_entry)
            self.accepted(before, a.key, a.faces, through=False)
            assert v._view_name == "Entry"
            assert v.face_at(v._model_point(a.center)) == a.faces[1], "expected F66 at the entry center"
            image, frame = self.settled(a.center, "tilted-return")
            center, radius = screen_bore(v, a, (1., 0., 0.))
            assert v.face_at(center) == a.faces[1]
            width_px = radial_rim(v, image, center, radius, a.faces, floor=a.faces[1])
            full_image = v._cache[0]
            old_width = 2 * v._target(full_image).width() / full_image.width()
            assert 1 <= width_px <= 4.25 and width_px + 1 < old_width, (width, width_px, old_width)
            print(f"Offscreen F66 selection edge at {width} px: median {width_px:g} logical px "
                  f"(two preview samples span {old_width:.2f} px).")
            if width == 1440:
                self.pan_tilted_floor(a, frame)

    def outside_design(self):
        w = self.w
        click(w.nav["catalog"])
        self.unavailable()
        click(w.nav["setup"])
        click(w.edit_setup)
        self.unavailable()
        click(w.drawing)
        assert w.doc.view == "drawing"
        click(w.brief_button)
        assert w.brief_active and w.doc.view == "drawing"
        self.unavailable()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("short_plate", type=Path)
    parser.add_argument("long_plate", type=Path)
    parser.add_argument("floor_inputs", type=Path)
    parser.add_argument("--views", type=Path)
    args = parser.parse_args()
    assert os.environ["QT_QPA_PLATFORM"] == "offscreen", "Use tools/quiet_check.py"
    assert Path.home().name.startswith("qcam-check-"), "Use the isolated quiet-check profile"
    if args.views:
        assert not args.views.resolve().is_relative_to(ROOT)
        args.views.mkdir(mode=0o700)
    short, long = args.short_plate.absolute(), args.long_plate.absolute()
    cover, slots, tilted = (args.floor_inputs.absolute() / name for name in
                            ("COVERCHECK_BOTTOM.STEP", "MAGNETIC_PLATFORM.STEP", "Ko-Base.STEP"))
    paths = (short, long, cover, slots, tilted)
    verify_inputs(paths)

    app = W.QApplication([])
    assert app.platformName() == "offscreen"
    print("Offscreen display scale", app.primaryScreen().devicePixelRatio(), flush=True)
    w = MainWindow(reader_python=Path(os.environ["QCAM_READER_PYTHON"]))
    check = Check(app, w, args.views)
    try:
        w.show()
        for width, height in SIZES:
            check.size(width, height)
            assert w.home.isVisible()
            check.unavailable()
        check.size(*SIZES[0])
        center, a, _ = check.short_plate(short)
        check.layout_transition(center)
        check.clipped_selection(a)
        check.outside_design()
        check.read(short)
        check.stale(short, long, center)
        check.mixed_cover(cover)
        check.unresolved_only(slots)
        check.tilted(tilted)
        print("PASS offscreen hole table, exact STEP evidence, datums, filtering, navigation and stale refusal")
        print(f"Offscreen focus target observed globally after {sum(check.focus_events)} of "
              f"{len(check.focus_events)} dismissals. Owner focus checked for all.")
    finally:
        with patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Discard):
            w.close()
        app.processEvents()
        verify_inputs(paths)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions")
    main()

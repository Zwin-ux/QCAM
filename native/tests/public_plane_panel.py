"""Check the N44 Design inspector on original STEP files in offscreen Qt.

Expectations come from the N44 acceptance brief and pre-N44 public checks.
The analytical reader and receipt checks live in public_plane_measure.py.
"""
import argparse
from hashlib import sha256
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
from qcam_core import inspection, review_brief, setup_project
from qcam_native.navigation import CommandDialog, enabled
from qcam_native.plane_panel import PlaneDialog
from qcam_native.qt_compat import Qt, QtCore as C, QtWidgets as W
from qcam_native.recovery import DraftShelf
from qcam_native.workspace import MainWindow
from tests.public_opening_navigation import cam_record, last_good, verify_inputs
from tests.public_rim import click
from tests.public_workbench import modal, wait

SHORT = "a028b681e9aa899326a5f32d244c432665659507f1b53c208d6fd3dba28c684f"
LONG = "7d339d45bc1b8324045a3fe8a59feb29a4a74ea79a6fd9fe31d2c618ea7a1911"
REV = "6cb0558f0fa0e3baa04ea75446422660dce1b5aa831cbd8addccf7b14f2af298"
COPENHAGEN = "dd4aa45bdd576dd5026334f9a27d2fd197107aadc14aaea92fb8551e8d8aa473"
RECESS_PINS = {
    "COVERCHECK_BOTTOM": "2b9b78c100c49496123c06c7da94850c7630f883134e8533d4165c1f7f530c39",
    "MAGNETIC_PLATFORM": "013d70cf2cbebd0c58b35a6908193a5608f8e8195156de37cc795ee91bc13f7f",
    "MINI-fsenzor-box": "c8b06ef5271166c367d27be13e9c8f93a7ae07707033e4d23bd1ed5997285cb6",
    "Ko-Base": "c52b54ae04da6d690318fe286540d6ee3036293ca82053d4bc976f185aafebf3",
}
EXTRA_PINS = {
    "MINI-inspection-door": "fae711f6b62a2fd163d7db5607017f51038f1951b9969606643ead0b99b61d62",
    "MINI-display-box": "0cbce7139089d4feb493b02a0f27a429514f3251af5969f166aed4c6ce705855",
    "MINI-fsenzor-cover": "e6391172f932b141483f7b8b1a0b560c4260ba1116e588873916ba0ecacb2bd5",
    "COVERCHECK_TOP": "1e9aae402d3923ba53df33b8c43e07148d1f5ba919bc6d510179d4a10ba56a0d",
}
PLANE_COUNTS = {"short": 30, "long": 86, "rev": 26, "COVERCHECK_BOTTOM": 48,
                "MAGNETIC_PLATFORM": 51, "MINI-fsenzor-box": 93, "Ko-Base": 30,
                "MINI-inspection-door": 26, "MINI-display-box": 123,
                "MINI-fsenzor-cover": 48, "COVERCHECK_TOP": 57}
SIZES = ((1024, 680), (1440, 900))
QUERIES = ("measure planes", "spacing", "angle")
PLATE_SKINS = (2, 23, 2.5, 0., 180.)
PLATE_CORNER = (2, 25, None, 90., 90.)
REV_ANGLE = (2, 49, None, 62.587953774, 117.412046226)
KO_DEPTH = (46, 66, .5, 0., None)
TINY_ANGLE = 0.000004153894
COINCIDENT_RESIDUAL = 0.000001856324


def key(widget, code, modifier=Qt.NoModifier):
    assert widget.hasFocus(), widget.accessibleName()
    QTest.keyClick(widget, code, modifier)
    W.QApplication.processEvents()


def tab_to(widget):
    for _ in range(100):
        current = W.QApplication.focusWidget()
        if current is widget:
            return
        assert current is not None and current.window() is widget.window(), current
        key(current, Qt.Key_Tab)
    raise AssertionError(f"Tab never reached {widget.accessibleName()}")


def visible(widget):
    assert widget.isVisible(), widget.objectName()
    assert widget.visibleRegion().boundingRect() == widget.rect(), widget.objectName()


def scalar(label, unit, expected, tolerance=1e-8):
    visible(label)
    match = re.search(r"([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?)\s*" + unit + r"$",
                      label.text(), re.IGNORECASE)
    assert match, label.text()
    number = float(match[1])
    if expected is not None:
        assert isclose(number, expected, rel_tol=0., abs_tol=tolerance), (label.text(), expected)
    return number


def pair(dialog, first, second):
    for caption, slot, number in (("A", dialog.slot_a, first), ("B", dialog.slot_b, second)):
        name = f"F{number}" if number is not None else "—"
        assert slot.accessibleName() == f"Face {caption} · {name}"
        assert slot.text().endswith(name)


def reading(dialog, expected, *, residual=None, tolerance=1e-8):
    first, second, spacing, angle, outward = expected
    pair(dialog, first, second)
    if residual is not None:
        assert dialog.spacing.text() == "Coincident within 0.00001 mm"
        assert scalar(dialog.residual, "mm", residual, 1e-10) >= 0.
    elif spacing is None:
        assert "angle only" in dialog.spacing.text().casefold()
    else:
        scalar(dialog.spacing, "mm", spacing)
    measured = scalar(dialog.plane_angle, "°", angle, tolerance)
    scalar(dialog.normal_angle, "°", outward, 5e-8)
    if outward is not None:
        assert isclose(dialog.reading.normal_angle_deg, outward, rel_tol=0., abs_tol=1e-8)
    if angle and angle < 1e-4:
        assert measured > 0.
    for field in (dialog.spacing, dialog.plane_angle, dialog.normal_angle):
        visible(field)
        assert field.fontMetrics().horizontalAdvance(field.text()) <= field.contentsRect().width(), field.text()
        assert field.textInteractionFlags() & Qt.TextSelectableByKeyboard


def exact(dialog, face, *, mouse=False, commit=True):
    old = dialog.a, dialog.b, dialog.reading
    focused = W.QApplication.focusWidget()
    key(focused, Qt.Key_F, Qt.ControlModifier)
    assert dialog.query.hasFocus()
    QTest.keyClicks(dialog.query, f"F{face}")
    assert dialog.faces.count() == 1
    row = dialog.faces.item(0)
    assert row.text() == f"F{face}" and row.data(Qt.UserRole) == face - 1
    assert (dialog.a, dialog.b, dialog.reading) == old
    tab_to(dialog.faces)
    key(dialog.faces, Qt.Key_Down)
    assert (dialog.a, dialog.b, dialog.reading) == old
    if commit:
        if mouse:
            click(dialog.faces.viewport(), dialog.faces.visualItemRect(row).center())
        else:
            key(dialog.faces, Qt.Key_Return)


def escape(dialog):
    if dialog.query.text():
        key(W.QApplication.focusWidget(), Qt.Key_Escape)
        assert dialog.isVisible() and dialog.query.hasFocus() and not dialog.query.text()
    key(W.QApplication.focusWidget(), Qt.Key_Escape)
    assert dialog.result() == W.QDialog.Rejected


def drag(view, shift, modifiers=Qt.NoModifier):
    start = view.rect().center() - C.QPoint(shift.x() // 2, shift.y() // 2)
    end = start + shift
    assert view.rect().contains(start) and view.rect().contains(end)
    QTest.mousePress(view, Qt.LeftButton, modifiers, start)
    QTest.mouseMove(view, end)
    QTest.mouseRelease(view, Qt.LeftButton, modifiers, end)
    W.QApplication.processEvents()


def pixel(view, model, face):
    center = view._model_point(model).toPoint()
    for dx, dy in ((0, 0), (1, 0), (-1, 0), (0, 1), (0, -1)):
        assert view.face_at(C.QPointF(center + C.QPoint(dx, dy))) == face, (model, center, face)
    return center


def skin_pixel(view, face):
    # Fit the opposing skins around the real Ø14 hole, at the same Y/Z on both sides.
    # This probes the rendered model, then the mouse event must acquire that exact raw face.
    for y in (22., 24., 26., 20., 28.):
        for z in (-13.5, -29.5, -11.5, -31.5, -9.5, -33.5):
            try:
                return pixel(view, (-21.5, y, z), face)
            except AssertionError:
                continue
    raise AssertionError(f"No interior raster point on F{face + 1}")


class Check:
    def __init__(self, window, views, width):
        self.w, self.views, self.width = window, views, width

    def capture(self, widget, name):
        if self.views:
            target = self.views / f"{name}-{self.width}.png"
            assert not target.exists()
            assert widget.grab().save(str(target)), target.name

    def open(self, path, digest):
        w = self.w
        with patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Discard):
            assert w.open_path(path, preview=True), w.alert.text()
            wait(lambda: not w.job)
        assert w.brief_active and w.doc.primary.key == "step:" + digest, w.alert.text()

    def control(self, button):
        if button is self.w.brief.rows.get("planes"):
            self.w.brief.scroll.ensureWidgetVisible(button)
            W.QApplication.processEvents()
        assert button.isEnabled(), button.toolTip()
        visible(button)
        assert sum(control is button for _, control, _ in enabled(self.w)) == 1

    def focus_return(self, control):
        # Inspect Qt's focus after Escape and before any explicit activation of the owner.
        assert self.w.focusWidget() is control, self.w.focusWidget()
        if self.w.isActiveWindow():
            assert W.QApplication.focusWidget() is control

    def dialog(self, d, model):
        w = self.w
        assert isinstance(d, PlaneDialog) and d.windowTitle() == "Measure planes"
        assert d.parentWidget() is w and d.view is not w.viewport
        assert d.view.objectName() == "view" and d.view.hasFocus()
        assert d.view._mesh is not w.viewport._mesh and not d.view._centers
        assert d.filename.accessibleName() == w.doc.primary.name
        labels = {label.text(): label for label in d.findChildren(W.QLabel)}
        visible(labels["Whole part · model mm"])
        note = labels["Infinite planes · face boundaries ignored"]
        visible(note)
        assert note.heightForWidth(note.width()) <= note.height()
        assert d.width() < w.width() and d.height() < w.height()
        assert d.faces.count() == PLANE_COUNTS[model]
        assert d.view.width() > 400 and d.view.height() > 320 and d.faces.height() >= 65
        assert d.faces.horizontalScrollBar().maximum() == 0
        for widget in (d.prompt, d.slot_a, d.slot_b, d.query, d.faces, d.close_button, *d.cameras.values()):
            visible(widget)

    def from_control(self, button, model, inspect, *, keyboard=False, restore=True):
        self.control(button)

        def exercise(d):
            self.dialog(d, model)
            inspect(d)
            if d.isVisible():
                escape(d)

        if keyboard:
            self.w.activateWindow()
            self.w.viewport.setFocus()
            wait(lambda: self.w.viewport.hasFocus())
            tab_to(button)
            trigger = lambda: key(button, Qt.Key_Space)
        else:
            trigger = lambda: click(button)
        modal(trigger, exercise)
        if restore:
            self.focus_return(button)

    def commands(self, button, *, inspect=None, change=None, keyboard=False):
        w = self.w
        seen, errors = [], []
        follow = C.QTimer(w)
        follow.setSingleShot(True)

        def second_modal():
            d = W.QApplication.activeModalWidget()
            if d is None:
                return
            seen.append(d.windowTitle())
            try:
                assert inspect is not None, "A stale command opened Measure planes"
                assert isinstance(d, PlaneDialog)
                wait(d.isActiveWindow)
                inspect(d)
                if d.isVisible():
                    escape(d)
            except Exception as exc:
                errors.append(exc)
            finally:
                if d.isVisible():
                    d.reject()

        follow.timeout.connect(second_modal)

        def search(d):
            assert isinstance(d, CommandDialog) and d.query.hasFocus()
            seed_queries = ("measure from F2", "from F2") if (
                button is not None and button.text() == "Measure from F2") else ()
            for query in (*seed_queries, *QUERIES[1:], QUERIES[0]):
                d.query.clear()
                QTest.keyClicks(d.query, query)
                results = [d.entries[d.results.item(i).data(Qt.UserRole)][1]
                           for i in range(d.results.count())]
                # Other workspaces can have camera actions matching "angle".
                # Only the exact plane action can be offered by this inspector.
                controls = (w.brief.rows.get("planes"), w.brief.measure_planes)
                planes = [result for result in results if result in controls]
                assert planes == ([button] if button is not None else []), (query, results)
                if query == QUERIES[0] or query in seed_queries:
                    assert results == planes, results
            if inspect is not None or change is not None:
                if change is not None:
                    change()
                follow.start(120)
                key(d.query, Qt.Key_Return)
                assert d.result() == W.QDialog.Accepted
            else:
                key(d.query, Qt.Key_Escape)
                assert d.result() == W.QDialog.Rejected

        try:
            if keyboard:
                w.activateWindow()
                w.viewport.setFocus()
                wait(lambda: w.viewport.hasFocus())
                modal(lambda: key(w.viewport, Qt.Key_K, Qt.ControlModifier), search)
            else:
                modal(lambda: click(w.commands), search)
        finally:
            follow.stop()
            follow.deleteLater()
        if errors:
            raise errors[0]
        assert seen == (["Measure planes"] if inspect is not None else []), seen
        if inspect is not None:
            self.focus_return(w.commands)

    def plate_pointer(self, d):
        pair(d, None, None)
        assert d.prompt.text() == "Pick face A" and d.slot_a.isChecked()
        self.capture(d, "pick")
        view = d.view
        key(view, Qt.Key_4)
        assert d.cameras["YZ"].isChecked()
        blank = pixel(view, (-21.5, 24., -21.5), None)
        click(view, blank)
        pair(d, None, None)
        assert "visible flat face" in d.feedback.text()
        front = skin_pixel(view, 1)
        click(view, front)
        pair(d, 2, None)
        assert d.prompt.text() == "Pick face B" and view._faces == frozenset({1})
        click(view, front)
        assert "already picked" in d.feedback.text() and d.reading is None
        click(d.cameras["Iso"])
        curved = view._model_point((-21.5, 28., -25.5)).toPoint()
        curved_id = view.face_at(C.QPointF(curved))
        assert curved_id is not None and self.w.doc.primary.mesh["faces"][curved_id]["kind"] == "Cylinder"
        click(view, curved)
        pair(d, 2, None)
        assert "curved faces" in d.feedback.text().casefold()
        self.capture(d, "curved-refused")

        click(d.cameras["YZ"])
        drag(view, C.QPoint(383, 0))
        assert not any(button.isChecked() for button in d.cameras.values())
        pair(d, 2, None)
        click(view, skin_pixel(view, 22))
        reading(d, PLATE_SKINS)
        assert view._faces == frozenset({22})
        assert d.faces.currentItem().text() == "F23"
        self.capture(d, "spacing")

        drag(view, C.QPoint(22, -11), Qt.ShiftModifier)
        reading(d, PLATE_SKINS)
        key(view, Qt.Key_Plus)
        key(view, Qt.Key_Home)
        reading(d, PLATE_SKINS)
        exact(d, 25)
        reading(d, PLATE_SKINS)
        assert "replace a face" in d.feedback.text().casefold()
        click(d.slot_b)
        reading(d, PLATE_SKINS)
        exact(d, 25, mouse=True)
        reading(d, PLATE_CORNER)
        self.capture(d, "angle")
        click(d.swap)
        reading(d, (25, 2, None, 90., 90.))
        click(d.look_b)
        assert d.cameras["YZ"].isChecked() and view._faces == frozenset({1})
        reading(d, (25, 2, None, 90., 90.))
        click(d.clear)
        pair(d, None, None)
        assert d.reading is None and not view._faces and d.slot_a.isChecked()

    def setup_parent(self):
        w = self.w
        w.brief.summary()
        click(w.brief.rows["group0"])
        assert w.brief.section.isVisible() and abs(w.viewport.bore.diameter - 14.) < 1e-5
        w.tools.section.setCurrentIndex(w.tools.section.findData("Z"))
        click(w.tools.measure)
        draft = w.tools.pair
        for slot, name in ((draft.a, "feature:0"), (draft.b, "feature:1")):
            assert slot.findData(name) >= 0
            slot.setCurrentIndex(slot.findData(name))
        draft.name.setText("Datum check")
        click(draft.pin)
        assert w.doc.inspection.section == "Z" and w.viewport.plane is not None
        pin, = w.doc.inspection.pins
        assert pin.name == "Datum check" and w.viewport.measurement is not None
        assert isclose(pin.resolve(w.doc.primary)["value"], 17.88854382, rel_tol=0., abs_tol=1e-8)
        assert w.tools.annotations.isChecked() and w.dirty and not draft.active
        w.brief.summary()
        pin_row = w.brief.rows["pin0"]
        assert pin_row.accessibleName().startswith("Datum check")
        assert any(item.text() == "Datum check" for item in pin_row.findChildren(W.QLabel))

    def plate(self, short, library, scratch):
        w, sim = self.w, self.w.simulation
        self.commands(None)
        self.open(short, SHORT)
        assert sim.library is None and sim.study is None
        self.setup_parent()
        button = w.brief.rows["planes"]
        self.control(button)
        self.commands(button)
        saved = last_good(w)
        receipt = review_brief.encode(w.review_document(), w.stock, w.pin)
        draft = w.recovery.path.read_bytes()
        self.from_control(button, "short", self.plate_pointer, keyboard=True)
        assert last_good(w) == saved and w.recovery.path.read_bytes() == draft
        assert review_brief.encode(w.review_document(), w.stock, w.pin) == receipt
        w.brief.scroll.ensureWidgetVisible(w.brief.rows["pin0"])
        self.capture(w, "restored-parent")

        click(w.inspector_button)
        assert not button.isVisible() and not w.brief.isVisible()
        self.commands(None)
        click(w.inspector_button)
        self.control(button)
        click(w.tools.measure)
        assert w.tools.pair.active and not button.isEnabled()
        self.commands(None)
        click(w.tools.pair.cancel)
        self.control(button)

        # Interrupt a real review publication before its isolated destination is written.
        pending = scratch / "Interrupted.qbrief"
        snapshot = setup_project._write_snapshot

        def interrupt(path, *args, **kwargs):
            if path == pending:
                raise OSError("Interrupted destination write")
            return snapshot(path, *args, **kwargs)

        with patch.object(setup_project, "_write_snapshot", side_effect=interrupt):
            assert not w.save_to(pending, new=True, preview=sha256(receipt).hexdigest())
        assert w.publication and not pending.exists() and not button.isEnabled(), w.alert.text()
        self.commands(None)
        click(w.verify_button)
        assert not w.publication and not pending.exists()
        self.control(button)

        self.faces_flow()
        assert sim.connect_file(library, expected_sha256=COPENHAGEN) and sim.active
        assert sim.source is w.doc.primary and sim.study.library is sim.library
        assert sim.library.sha256 == COPENHAGEN and len(sim.study.choices) == 21
        self.commands(None)
        click(sim.play)
        wait(lambda: sim.slider.value() > 0)
        click(sim.play)
        assert not sim.timer.isActive()
        sim.slider.setValue(4375)
        parked = cam_record(sim)
        click(w.sim_button)
        w.brief.summary()
        button = w.brief.rows["planes"]

        def listed(d):
            self.dialog(d, "short")
            pair(d, None, None)
            key(d.view, Qt.Key_4)
            exact(d, 2)
            assert d.view.face_at(C.QPointF(skin_pixel(d.view, 1))) == 1
            # The same exterior ray reaches F23 only after the view reverses.
            exact(d, 23)
            reading(d, PLATE_SKINS)
            assert d.view._faces == frozenset({22}) and d.cameras["YZ"].isChecked()
            if self.width == 1440:
                self.transitions(d)

        self.control(button)
        saved = last_good(w)
        self.commands(button, inspect=listed, keyboard=True)
        assert last_good(w) == saved
        click(w.sim_button)
        assert sim.active and cam_record(sim) == parked and sim.slider.value() == 4375
        click(sim.play)
        wait(lambda: sim.slider.value() > 4375)
        click(sim.play)

    def transitions(self, d):
        current = d.size()
        for width in (1099, 1100):
            d.resize(width, d.height())
            W.QApplication.processEvents()
            assert d.width() == width
            assert (d.inspector.width() < 300) == (width < 1100)
            reading(d, PLATE_SKINS)
            assert d.cameras["YZ"].isChecked() and d.view._faces == frozenset({22})
        d.resize(current)

    def faces_flow(self):
        w, panel = self.w, self.w.brief
        panel.open_detail("faces", picked="face:1")
        button = panel.measure_planes
        assert button.text() == "Measure from F2" and panel.detail_action.text() == "Inspect in setup"
        generation = w.generation

        def select_away_and_back():
            selection = w.doc.selection
            panel.items.setCurrentRow(22)
            assert w.doc.selection == "face:22" and button.text() == "Measure from F23"
            panel.items.setCurrentRow(1)
            assert w.doc.selection == selection == "face:1" and w.generation == generation
            assert button.text() == "Measure from F2"

        self.commands(button, change=select_away_and_back)
        assert "changed" in w.alert.text().casefold(), w.alert.text()

        def seed(d):
            pair(d, 2, None)
            assert d.slot_b.isChecked() and d.view._faces == frozenset({1})
            key(d.view, Qt.Key_F, Qt.ControlModifier)
            assert d.query.hasFocus()
            QTest.keyClicks(d.query, "F23")
            assert d.faces.count() == 1 and d.b is None
            key(d.query, Qt.Key_Return)
            assert d.isVisible() and d.query.hasFocus()
            reading(d, PLATE_SKINS)

        self.from_control(button, "short", seed)
        panel.filter_faces("No matching original face")
        assert panel.items.currentItem() is None and button.text() == "Measure planes…"
        self.from_control(button, "short", lambda d: pair(d, None, None))
        panel.filter_faces("")
        curved = next(i for i, row in enumerate(panel.entries) if row["kind"] == "Cylinder")
        panel.items.setCurrentRow(curved)
        assert button.text() == "Measure planes…"
        self.from_control(button, "short", lambda d: pair(d, None, None))
        panel.summary()

    def replace_while_open(self, long):
        w = self.w
        w.simulation.leave()
        w.brief.summary()
        original, generation = w.doc.primary, w.generation

        def replace(d):
            exact(d, 2)
            exact(d, 23)
            reading(d, PLATE_SKINS)
            self.open(long, LONG)
            assert w.doc.primary is not original and w.generation > generation
            # No new click should be needed to remove the previous model's reading.
            assert d.isVisible() and not d.slot_b.isEnabled() and not d.faces.count()
            pair(d, None, None)
            assert d.reading is None and "reopen" in d.feedback.text().casefold()
            assert not d.query.isEnabled() and not d.swap.isEnabled() and not d.faces.isEnabled()
            assert d.spacing.text() == "—" and not d.query.text()
            self.capture(d, "model-changed")
            click(d.close_button)

        self.from_control(w.brief.rows["planes"], "short", replace, restore=False)
        w.simulation.leave()
        w.brief.summary()
        self.from_control(w.brief.rows["planes"], "long", lambda d: pair(d, None, None))

    def original(self, path, checksum, model, inspect):
        self.open(path, checksum)
        self.w.simulation.leave()
        self.w.brief.summary()
        self.from_control(self.w.brief.rows["planes"], model, inspect)

    def other_originals(self, rev, recesses, extra):
        def sample(d, expected, **kwargs):
            pair(d, None, None)
            exact(d, expected[0])
            exact(d, expected[1])
            reading(d, expected, **kwargs)
            if kwargs.get("residual"):
                field = d.residual
                assert field.fontMetrics().horizontalAdvance(field.text()) <= field.contentsRect().width()
                self.capture(d, "coincident")
            if expected[3] == TINY_ANGLE:
                self.capture(d, "tiny-angle")

        def floor(d):
            sample(d, KO_DEPTH)
            click(d.look_b)
            center = self.w.doc.primary.index.items["feature:0"].center_mm
            point = pixel(d.view, center, 65)
            click(d.view, point)
            assert "already picked" in d.feedback.text()
            reading(d, KO_DEPTH)
            click(d.clear)
            sample(d, (66, 70, 0., 0., 0.), residual=0.)

        self.original(rev, REV, "rev", lambda d: sample(d, REV_ANGLE))
        cases = {
            "COVERCHECK_BOTTOM": lambda d: sample(d, (54, 59, None, 0., None), residual=COINCIDENT_RESIDUAL),
            "MAGNETIC_PLATFORM": lambda d: sample(d, (2, 81, 2.2, 0., None)),
            "MINI-fsenzor-box": lambda d: sample(d, (111, 129, None, TINY_ANGLE, None), tolerance=1e-10),
            "Ko-Base": floor,
        }
        for name, check in cases.items():
            self.original(recesses / (name + ".STEP"), RECESS_PINS[name], name, check)

        def no_centers(d, expected, count):
            assert len(tuple(inspection.anchors(self.w.doc.primary))) == count
            assert "measure" not in self.w.brief.rows
            sample(d, expected)

        def display_box(d):
            exact(d, 32)
            pair(d, 32, None)
            assert d.view._faces == frozenset({31})
            click(d.clear)
            sample(d, (46, 164, 1.52, 0., 0.))

        extra_cases = {
            "MINI-inspection-door": lambda d: no_centers(d, (4, 22, 9.45, 0., None), 0),
            "MINI-display-box": display_box,
            "MINI-fsenzor-cover": lambda d: no_centers(d, (2, 47, 4., 0., None), 0),
            "COVERCHECK_TOP": lambda d: no_centers(d, (38, 53, 6., 0., None), 1),
        }
        for name, path in extra.items():
            self.original(path, EXTRA_PINS[name], name, extra_cases[name])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("short_step", metavar="SHORT_STEP", type=Path)
    parser.add_argument("long_step", metavar="LONG_STEP", type=Path)
    parser.add_argument("recesses", metavar="RECESSES", type=Path)
    parser.add_argument("rev_step", metavar="REV_STEP", type=Path)
    parser.add_argument("libraries", metavar="LIBRARIES", type=Path)
    parser.add_argument("--extra", metavar="WORKBENCH", type=Path)
    parser.add_argument("--views", metavar="DIR", type=Path)
    args = parser.parse_args()
    assert __debug__ and os.environ.get("QT_QPA_PLATFORM") == "offscreen"
    short, long, recesses, rev, libraries = (
        path.absolute() for path in (args.short_step, args.long_step, args.recesses, args.rev_step, args.libraries)
    )
    library = libraries / "Copenhagen.tools"
    pins = {short: SHORT, long: LONG, rev: REV, library: COPENHAGEN}
    pins.update({recesses / (name + ".STEP"): digest for name, digest in RECESS_PINS.items()})
    extras = {}
    if args.extra:
        workbench = args.extra.absolute()
        assert workbench.is_dir(), workbench
        # The full loop puts the four workbench STEP inputs under RECESSES and
        # uses WORKBENCH for the related drawings. Also accept a separate STEP folder.
        for name, digest in EXTRA_PINS.items():
            path = workbench / (name + ".STEP")
            if not path.is_file():
                path = recesses / path.name
            extras[name] = path
            pins[path] = digest
    verify_inputs(pins)
    views = args.views.resolve() if args.views else None
    if views:
        source_folders = {ROOT, recesses, libraries, *(path.parent for path in extras.values())}
        assert not any(views.is_relative_to(path.resolve()) for path in source_folders)
        views.mkdir(mode=0o700)

    app = W.QApplication([])
    assert app.platformName() == "offscreen"
    try:
        for width, height in SIZES:
            with TemporaryDirectory(prefix="qcam-planes-") as temp:
                scratch = Path(temp).resolve()
                shelf = DraftShelf(scratch / "Drafts")
                w = MainWindow(reader_python=Path(os.environ["QCAM_READER_PYTHON"]), recovery=shelf.new())
                check = Check(w, views, width)
                try:
                    w.resize(width, height)
                    w.show()
                    w.activateWindow()
                    app.processEvents()
                    if width == 1440:
                        for edge in (1149, 1150):
                            w.resize(edge, height)
                            app.processEvents()
                            assert (w.rail.width() < 60) == (edge < 1150)
                        w.resize(width, height)
                    assert w.size() == C.QSize(width, height)
                    check.plate(short, library, scratch)
                    check.replace_while_open(long)
                    check.other_originals(rev, recesses, extras)
                finally:
                    with patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Discard):
                        w.close()
                    app.processEvents()
                print(f"PASS offscreen plane inspector {width}", flush=True)
    finally:
        verify_inputs(pins)


if __name__ == "__main__":
    main()

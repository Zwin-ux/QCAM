"""Follow exact openings between Design and CAM on byte-pinned public inputs."""
import argparse
from collections import Counter
from hashlib import sha256
from math import cos, dist, radians, sin
import os
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT / "launch.py"))["verify"]()
sys.path.insert(0, str(ROOT))

from PySide6.QtTest import QTest
from qcam_native.feature_browser import FeatureBrowser
from qcam_native.hole_table import HoleTable
from qcam_native.navigation import CommandDialog, enabled
from qcam_native.qt_compat import Qt, QtCore as C, QtWidgets as W
from qcam_native.recovery import DraftShelf
from qcam_native.workspace import MainWindow
from tests.public_rim import click, endpoints
from tests.public_workbench import modal, wait


SHORT = "a028b681e9aa899326a5f32d244c432665659507f1b53c208d6fd3dba28c684f"
LONG = "7d339d45bc1b8324045a3fe8a59feb29a4a74ea79a6fd9fe31d2c618ea7a1911"
COVER = "2b9b78c100c49496123c06c7da94850c7630f883134e8533d4165c1f7f530c39"
KO = "c52b54ae04da6d690318fe286540d6ee3036293ca82053d4bc976f185aafebf3"
COPENHAGEN = "dd4aa45bdd576dd5026334f9a27d2fd197107aadc14aaea92fb8551e8d8aa473"
CARBIDE = "fa2c6aec2d7214a212b0a53800e133640a229f97aea6bc014d1b118abc8cc3ac"
SIZES = ((1024, 680), (1440, 900))
A, B = "feature:4", "feature:3"
A_POINT, B_POINT = (-21.5, 8., -5.5), (-21.5, 40., -5.5)
CAM, DESIGN = "Show in CAM", "Show in Design"
STALE = "Opening changed. Select it again."


def verify_inputs(pins):
    for path, checksum in pins.items():
        assert path.is_file() and not path.is_symlink(), path
        assert sha256(path.read_bytes()).hexdigest() == checksum, path.name


def camera(view):
    return (view._view_name, view._rotation, C.QPointF(view._pan), view._zoom, view._framed)


def edit_record(w):
    """Record applied review state separately from the transient cameras."""
    return (w.review_document(), w.review_epoch, w.pin, w.stock, w.recovery,
            w.local_copy, tuple(w.history), tuple(w.redo_history), w.path,
            w.file_digest, w.publication, w.parked_mill)


def cam_record(sim):
    return (id(sim.source), id(sim.study), id(sim.library), id(sim.view.study),
            sim.view.generation, sim.scenes.currentIndex(), sim.slider.value(),
            sim.view.camera_pose(), sim.timer.isActive())


def last_good(w):
    v = w.viewport
    return (w.pages.currentWidget(), w.generation, id(w.doc.primary), edit_record(w),
            w.brief.page, w.brief.items.currentRow(), w.inspector_button.isChecked(),
            tuple(v._faces), v.plane, v.measurement, camera(v), cam_record(w.simulation))


class Check:
    def __init__(self, app, window, views):
        self.app, self.w, self.views = app, window, views
        self.sim = window.simulation

    def size(self, width, height):
        self.w.resize(width, height)
        self.app.processEvents()
        assert self.w.size() == C.QSize(width, height)
        assert (self.w.rail.width() < 60) == (width < 1150)

    def capture(self, name):
        if self.views:
            assert self.w.grab().save(str(self.views / f"{name}-{self.w.width()}.png"))

    def focus(self, widget):
        # Offscreen Qt may need explicit activation after a modal. Transfer
        # focus is asserted separately, before this helper restores anything.
        self.w.activateWindow()
        widget.setFocus()
        wait(lambda: self.w.isActiveWindow() and widget.hasFocus())

    def press_return(self, button, source):
        self.focus(source)
        for _ in range(100):
            if self.w.focusWidget() is button:
                break
            QTest.keyClick(self.w.focusWidget(), Qt.Key_Tab)
        assert button.hasFocus(), button.accessibleName()
        QTest.keyClick(button, Qt.Key_Return)
        self.app.processEvents()

    def read(self, path, checksum):
        w, sim = self.w, self.sim
        with patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Discard):
            assert w.open_path(path, preview=True), w.alert.text()
            wait(lambda: not w.job)
        assert w.brief_active and w.doc.primary.key == "step:" + checksum
        if sim.library:
            assert sim.active and sim.source is w.doc.primary and sim.view.study is sim.study
            assert sim.study.source_key == w.doc.primary.key and sim.study.library is sim.library

    def lookup(self, name, button, *, run=False, keyboard=False, before_accept=None):
        w = self.w
        previous = self.sim.view if self.sim.view.isVisible() else w.viewport

        def inspect(dialog):
            assert isinstance(dialog, CommandDialog)
            QTest.keyClicks(dialog.query, name)
            results = [dialog.entries[dialog.results.item(i).data(Qt.UserRole)][1]
                       for i in range(dialog.results.count())]
            assert results == ([button] if button is not None else []), (name, results)
            if run:
                assert button is not None
                if before_accept:
                    before_accept()
                QTest.keyClick(dialog.query, Qt.Key_Return)
                assert dialog.result() == W.QDialog.Accepted
            else:
                QTest.keyClick(dialog.query, Qt.Key_Escape)
                assert dialog.result() == W.QDialog.Rejected

        if keyboard:
            self.focus(previous)
            modal(lambda: QTest.keyClick(previous, Qt.Key_K, Qt.ControlModifier), inspect)
        else:
            modal(lambda: click(w.commands), inspect)

    def absent(self, name, button):
        assert not (button.isVisibleTo(self.w) and button.isEnabled()), name
        assert button not in [control for _, control, _ in enabled(self.w)], name
        self.lookup(name, None)

    def action(self, name, button):
        assert button.isVisible() and button.isEnabled(), (name, button.toolTip())
        assert button.accessibleName() == name
        assert button.visibleRegion().contains(button.rect().center()), name
        assert sum(control is button for _, control, _ in enabled(self.w)) == 1

    def design(self, key, faces, *, focused=False):
        w, v = self.w, self.w.viewport
        assert w.editor.isVisible() and not self.sim.active and w.brief.page == "geometry"
        assert w.doc.selection == key and w.brief.isVisible()
        entry = w.brief.entries[w.brief.items.currentRow()]
        assert entry["key"] == key and tuple(entry["face_ids"]) == faces
        assert w.doc.primary.index.items[key].face_ids == faces
        assert set(v._faces) == set(faces)
        if focused:
            assert w.focusWidget() is v, w.focusWidget()

    def geometry(self, key):
        """Enter the existing Geometry page with the specified indexed row."""
        self.w.brief.open_detail("geometry", picked=key)
        self.app.processEvents()
        assert self.w.doc.selection == key

    def hole_table(self, face, key, *, pointer=False):
        w = self.w

        def inspect(dialog):
            assert isinstance(dialog, HoleTable)
            dialog.query.setFocus()
            QTest.keyClicks(dialog.query, face)
            rows = [i for i in range(dialog.table.rowCount()) if not dialog.table.isRowHidden(i)]
            assert len(rows) == 1 and dialog.table.currentRow() == rows[0], face
            assert dialog.table.item(rows[0], 0).data(Qt.UserRole) == key
            if pointer:
                click(dialog.show_feature)
            else:
                QTest.keyClick(dialog.query, Qt.Key_Return)
            assert dialog.selection == key and dialog.result() == W.QDialog.Accepted

        modal(lambda: click(w.tools.holes), inspect)

    def feature_browser(self, face, index):
        def inspect(dialog):
            assert isinstance(dialog, FeatureBrowser)
            QTest.keyClick(dialog.table, Qt.Key_F, Qt.ControlModifier)
            assert dialog.query.hasFocus()
            QTest.keyClicks(dialog.query, face)
            assert dialog.table.rowCount() == 1
            assert dialog.table.item(0, 0).data(Qt.UserRole) == index
            assert dialog.table.item(0, 4).text() == "Full"
            QTest.keyClick(dialog.query, Qt.Key_Return)
            assert dialog.selection == index and dialog.result() == W.QDialog.Accepted

        modal(lambda: click(self.w.cam_button), inspect)

    def occurrence(self, index, position, key, faces, *, row=None, status="Full", focused=False):
        sim = self.sim
        assert sim.active and sim.current() == index
        assert sim.slider.value() == position and not sim.timer.isActive()
        assert sim.number.text() == f"{index + 1} of {len(sim.study.choices)}"
        assert sim.view.index == index and sim.view.fraction == (position - index * 1000) / 1000
        choice = sim.study.choices[index]
        assert (choice.hole.key, choice.hole.faces) == (key, faces)
        if status == "Full":
            assert choice.tool is not None and choice.disk.row == row
            assert f"Row {row} " in sim.detail.text()
            diameter, depth, _, fraction, _ = sim.section._cut
            assert abs(diameter - choice.hole.diameter) < 1e-5
            assert abs(depth - choice.hole.depth) < 1e-5 and fraction == sim.view.fraction
            assert sim.section.closed_floor == (choice.hole.kind == "Blind hole")
        else:
            assert choice.disk is None and sim.profile.text() == status and sim.section._cut is None
        if focused:
            assert sim.scenes.currentWidget() is sim.view and sim.view.isVisible()
            assert self.w.focusWidget() is sim.view, self.w.focusWidget()
        return choice.hole

    def note_and_pair(self):
        w, v, pair = self.w, self.w.viewport, self.w.tools.pair
        w.brief.summary()
        w.brief.quick_note.setText("Same wall and measured centers")
        assert w.local_copy and w.doc.inspection.note == "Same wall and measured centers"
        v.look("Right")
        click(w.tools.measure)
        click(v, v._model_point(A_POINT).toPoint())
        click(v, v._model_point(B_POINT).toPoint())
        assert (pair.a.currentData(), pair.b.currentData()) == (A, B)
        endpoints(v.preview, A_POINT, B_POINT)
        pair.name.setText("A to B")
        click(pair.pin)
        pin, = w.doc.inspection.pins
        assert (pin.start, pin.end, pin.name) == (A, B, "A to B")
        endpoints(v.measurement, A_POINT, B_POINT)
        assert abs(v.measurement["value"] - 32.) < 1e-5

    def ordinary_navigation(self):
        """Generic workspace actions keep intentionally different selections."""
        w, sim = self.w, self.sim
        self.geometry(B)
        before = edit_record(w), camera(w.viewport), cam_record(sim)
        for go_back in ("inspect", "design", "shortcut", "escape"):
            click(w.sim_button)
            self.occurrence(4, 4375, A, (10,), row=1)
            if go_back in ("inspect", "design"):
                click(w.sim_button if go_back == "inspect" else w.nav["setup"])
            else:
                self.focus(sim.view)
                key = Qt.Key_1 if go_back == "shortcut" else Qt.Key_Escape
                mod = Qt.ControlModifier if go_back == "shortcut" else Qt.NoModifier
                QTest.keyClick(sim.view, key, mod)
                self.app.processEvents()
            self.design(B, (13,))
            assert (edit_record(w), camera(w.viewport), cam_record(sim)) == before

    def short_plate(self, short, library):
        w, sim = self.w, self.sim
        show_cam, show_design = w.brief.show_cam, sim.show_design
        self.absent(CAM, show_cam)
        self.absent(DESIGN, show_design)
        self.read(short, SHORT)
        view = w.viewport
        self.hole_table("F14", B)
        self.design(B, (13,))
        assert show_cam.isVisible() and "no cam library" in show_cam.text().casefold()
        self.absent(CAM, show_cam)
        assert w.open_path(library) and sim.active
        assert sim.library.sha256 == COPENHAGEN
        assert Counter(c.hole.kind for c in sim.study.choices) == {"Through hole": 9, "Through slot": 12}
        study = sim.study
        assert study.simulated == 21
        first_key = "feature:0"
        first_faces = w.doc.primary.index.items[first_key].face_ids
        first = self.occurrence(0, 0, first_key, first_faces, row=6)
        assert abs(first.diameter - 14.) < 1e-5 and dist(first.center, (-21.5, 24., -21.5)) < 1e-5
        click(w.sim_button)
        self.note_and_pair()
        if w.width() == 1024:
            view.look("Isometric")
        else:
            view.look("Top")
            click(w.inspector_button)
            assert not w.brief.isVisible()
        self.hole_table("F14", B, pointer=w.width() == 1024)
        self.design(B, (13,))
        assert view._view_name == ("Isometric" if w.width() == 1024 else "Entry")
        self.action(CAM, show_cam)
        before = last_good(w)
        self.lookup(CAM, show_cam, keyboard=True)
        assert last_good(w) == before
        self.absent(DESIGN, show_design)
        before = edit_record(w), camera(view)
        self.capture("plate-f14-design")
        if w.width() == 1024:
            click(show_cam)
        else:
            self.press_return(show_cam, view)
        b = self.occurrence(3, 3000, B, (13,), row=1, focused=True)
        assert sim.study is study and sim.source is w.doc.primary
        assert (edit_record(w), camera(view)) == before
        assert dist(b.center, B_POINT) < 1e-5 and dist(b.axis, (1., 0., 0.)) < 1e-5
        assert abs(b.diameter - 4.) < 1e-5 and abs(b.depth - 2.5) < 1e-5
        self.capture("plate-f14-cam")
        self.feature_browser("F11", 4)
        sim.slider.setValue(4375)
        a = self.occurrence(4, 4375, A, (10,), row=1)
        assert dist(a.center, A_POINT) < 1e-5 and dist(a.axis, b.axis) < 1e-5
        assert abs(a.diameter - b.diameter) < 1e-5 and abs(a.depth - b.depth) < 1e-5
        if w.width() == 1440:
            click(w.inspector_button)
            assert not sim.panel.isVisible()
        self.action(DESIGN, show_design)
        self.absent(CAM, show_cam)
        before = last_good(w)
        self.lookup(DESIGN, show_design, keyboard=True)
        assert last_good(w) == before
        old_review, old_cam = edit_record(w), cam_record(sim)
        if w.width() == 1024:
            self.press_return(show_design, sim.view)
        else:
            click(show_design)
        self.design(A, (10,), focused=True)
        assert cam_record(sim) == old_cam
        after_review = edit_record(w)
        assert after_review[0].selection == A and after_review[1] == old_review[1] + 1
        assert after_review[0].inspection == old_review[0].inspection
        assert after_review[2:] == old_review[2:]
        endpoints(view.measurement, A_POINT, B_POINT)
        self.capture("plate-f11-returned-design")
        self.hole_table("F11", A)
        epoch = w.review_epoch
        self.lookup(CAM, show_cam, run=True, keyboard=True)
        self.occurrence(4, 4375, A, (10,), row=1, focused=True)
        w_before = camera(view)
        self.lookup(DESIGN, show_design, run=True, keyboard=True)
        self.design(A, (10,), focused=True)
        assert w.review_epoch == epoch and camera(view) == w_before

        click(show_cam)
        for position, index, key, faces in ((3999, 3, B, (13,)), (4000, 4, A, (10,))):
            sim.slider.setValue(position)
            self.occurrence(index, position, key, faces, row=1)
            old_cam = cam_record(sim)
            click(show_design)
            self.design(key, faces)
            assert cam_record(sim) == old_cam
            click(show_cam)
            self.occurrence(index, position, key, faces, row=1)
        sim.slider.setValue(4375)
        click(w.sim_button)
        self.ordinary_navigation()

    def guarded_design(self):
        w, sim, v = self.w, self.sim, self.w.viewport
        pair = w.tools.pair
        click(w.tools.measure)
        pair.a.setCurrentIndex(pair.a.findData(A))
        pair.b.setCurrentIndex(pair.b.findData(B))
        pair.name.setText("Unfinished centers")
        # The second pick reveals the name and pin row. Let its viewport resize
        # settle before comparing the camera across the Commands dialog.
        QTest.qWait(35)
        assert pair.controls.isVisible()
        preview = tuple(map(tuple, v.preview["endpoints"]))
        before = last_good(w)
        self.absent(CAM, w.brief.show_cam)
        after = last_good(w)
        assert after == before, [(i, str(a)[:100], str(b)[:100])
                                 for i, (a, b) in enumerate(zip(before, after, strict=True)) if a != b]
        assert pair.active and pair.name.text() == "Unfinished centers", (pair.active, pair.name.text())
        assert tuple(map(tuple, v.preview["endpoints"])) == preview
        click(pair.cancel)
        self.geometry(B)
        w.tools.section.setCurrentIndex(w.tools.section.findData("Z"))
        assert w.doc.inspection.section and v.selection_hidden()
        self.action(CAM, w.brief.show_cam)
        before = edit_record(w), v.plane, camera(v)
        click(w.brief.show_cam)
        self.occurrence(3, 3000, B, (13,), row=1)
        sim.slider.setValue(4375)
        from_cam = cam_record(sim)
        click(sim.show_design)
        self.design(A, (10,), focused=True)
        assert before[0][0].inspection == w.doc.inspection
        assert (v.plane, camera(v)) == before[1:]
        assert v.selection_hidden() and "hidden by section" in w.tools.visibility.text()
        assert cam_record(sim) == from_cam and w.local_copy
        self.capture("plate-f11-clipped")
        w.tools.section.setCurrentIndex(w.tools.section.findData(None))
        self.size(1149, 730)
        self.action(CAM, w.brief.show_cam)
        self.size(1150, 730)
        self.action(CAM, w.brief.show_cam)
        self.design(A, (10,))
        self.size(*SIZES[1])

    def refused(self, name, button, change):
        """Select a result captured earlier and compare the actual post-change view."""
        w = self.w
        after_change = []

        def mutate():
            change()
            after_change.append(last_good(w))

        self.lookup(name, button, run=True, before_accept=mutate)
        assert after_change and last_good(w) == after_change[0], name
        assert STALE in w.alert.text(), w.alert.text()

    def refused_live_controls(self):
        """A command selected after its control changes must leave both views alone."""
        w, sim = self.w, self.sim
        show_cam, show_design = w.brief.show_cam, sim.show_design
        self.geometry(B)
        before = last_good(w)
        self.lookup(CAM, show_cam, run=True, before_accept=show_cam.hide)
        assert last_good(w) == before
        show_cam.show()

        click(show_cam)
        self.occurrence(3, 3000, B, (13,), row=1, focused=True)
        before = last_good(w)
        self.lookup(DESIGN, show_design, run=True, before_accept=lambda: show_design.setEnabled(False))
        assert last_good(w) == before
        show_design.setEnabled(True)
        click(w.sim_button)

    def refused_range(self):
        """Inject a shorter range while the F14 command is open at occurrence #1."""
        w, sim = self.w, self.sim
        self.design(B, (13,))
        slider, pages = sim.slider, w.pages
        slider.setValue(0)
        self.action(CAM, w.brief.show_cam)
        maximum = slider.maximum()
        assert maximum == 21000 and sim.current() == 0
        seeks, transitions = [], []
        on_seek, on_transition = seeks.append, transitions.append
        slider.valueChanged.connect(on_seek)
        pages.currentChanged.connect(on_transition)
        try:
            self.refused(CAM, w.brief.show_cam, lambda: slider.setMaximum(2000))
            assert slider.maximum() == 2000 and slider.value() == 0
            assert seeks == [] and transitions == [], (seeks, transitions)
        finally:
            slider.valueChanged.disconnect(on_seek)
            pages.currentChanged.disconnect(on_transition)
            slider.setMaximum(maximum)
        self.design(B, (13,))
        w.message()
        sim.slider.setValue(4375)

    def reverse_oblique(self):
        w, sim, v = self.w, self.sim, self.w.viewport
        self.geometry(B)
        v.look("Left")
        self.focus(v)
        QTest.keyClick(v, Qt.Key_F)
        for _ in range(4):
            QTest.keyClick(v, Qt.Key_Left)
        assert v._rotation == (120., 0.) and v._framed
        framed_zoom = v._zoom
        QTest.keyClick(v, Qt.Key_Minus)
        assert 1.0 < v._zoom < framed_zoom

        # F14 spans X = -21.5 to -24 mm. Sixty degrees off the reverse
        # axis shifts a ray 4.33 mm through its 2.5 mm depth.
        near = (-24., 40., -5.5)
        start = v._model_point(near).toPoint()
        stop = start + C.QPoint(27, 15)
        pan = C.QPointF(v._pan)
        assert all(v._safe_area().contains(C.QPointF(point)) for point in (start, stop))
        QTest.mousePress(v, Qt.LeftButton, Qt.ShiftModifier, start)
        QTest.mouseMove(v, stop)
        QTest.mouseRelease(v, Qt.LeftButton, Qt.ShiftModifier, stop)
        assert v._pan - pan == C.QPointF(stop - start)
        v.grab()
        front, back = v._model_point(near), v._model_point(B_POINT)
        assert all(v._safe_area().contains(point) for point in (front, back))
        assert v._center_visible(near, front) and not v._center_visible(B_POINT, back)
        before = camera(v), v._anchor, edit_record(w)

        click(w.brief.show_cam)
        self.occurrence(3, 3000, B, (13,), row=1, focused=True)
        click(sim.show_design)
        self.design(B, (13,), focused=True)
        v.grab()
        assert (camera(v), v._anchor, edit_record(w)) == before
        self.capture("plate-f14-reverse-oblique")
        sim.slider.setValue(4375)

    def fixture_removed(self, source):
        w, sim, fixture = self.w, self.sim, self.sim.fixture
        self.geometry(B)
        click(w.brief.show_cam)
        sim.slider.setValue(3333)
        self.occurrence(3, 3333, B, (13,), row=1)
        study, review = sim.study, edit_record(w)
        assert fixture.load(source)
        wait(lambda: not w.job and not fixture.busy)
        assert fixture.view.isVisible() and fixture.body.key == "step:" + COVER
        fallback = 1 if sim.buttons[2].isHidden() else 2
        click(sim.buttons[fallback])
        assert sim.show_design.isVisible() and not sim.show_design.isEnabled()
        assert "fixture" in sim.show_design.toolTip().casefold()
        self.absent(DESIGN, sim.show_design)
        click(sim.buttons[4])
        remove, = [button for button in fixture.findChildren(W.QPushButton)
                   if button.text() == "Remove"]
        assert remove.isEnabled() and remove.visibleRegion().contains(remove.rect().center())
        QTest.mouseClick(remove, Qt.LeftButton)
        # Inspect before opening Commands, moving the slider or waiting for a refresh.
        assert fixture.body is None and sim.scenes.currentIndex() == fallback
        assert sim.show_design.isVisible() and sim.show_design.isEnabled()
        assert sim.study is study and edit_record(w) == review
        self.occurrence(3, 3333, B, (13,), row=1)
        click(sim.show_design)
        self.design(B, (13,), focused=True)
        sim.slider.setValue(4375)

    def compact_proposal(self):
        w, sim = self.w, self.sim
        self.geometry(B)
        click(w.brief.show_cam)
        self.occurrence(3, 3000, B, (13,), row=1)

        def row(*widgets):
            bounds = []
            for widget in widgets:
                assert widget.isVisible() and widget.visibleRegion().boundingRect() == widget.rect()
                rect = C.QRect(widget.mapTo(sim.dock, C.QPoint()), widget.size())
                assert sim.dock.rect().contains(rect)
                bounds.append(rect)
            assert all(left.right() < right.left() for left, right in zip(bounds, bounds[1:]))

        for inspector in (True, False):
            assert sim.panel.isVisible() == inspector
            row(sim.stage, sim.number, sim.show_design, sim.edit_hole, sim.link.button)
            row(sim.prev, sim.play, sim.next, sim.slider, sim.speed, sim.result)
            slider = sim.slider.geometry()
            stage, count = sim.stage.text(), sim.number.text()
            study_and_position = cam_record(sim)
            sim.offer_hole(3, 5.)
            try:
                self.app.processEvents()
                assert sim.review_offer.isVisible() and sim.dismiss_offer.isVisible()
                assert not sim.edit_hole.isVisible() and sim.link.button.isEnabled()
                row(sim.stage, sim.number, sim.review_offer, sim.dismiss_offer, sim.link.button)
                assert sim.stage.width() >= sim.stage.fontMetrics().horizontalAdvance(stage.split("·")[0].strip())
                assert sim.number.width() >= sim.number.fontMetrics().horizontalAdvance(count)
                assert sim.slider.geometry() == slider and cam_record(sim) == study_and_position
                assert (sim.stage.text(), sim.number.text()) == (stage, count)
                self.absent(DESIGN, sim.show_design)
                self.capture("plate-proposal-" + ("open" if inspector else "closed"))
            finally:
                click(sim.dismiss_offer)
            self.action(DESIGN, sim.show_design)
            assert cam_record(sim) == study_and_position
            click(w.inspector_button)

    def stale_and_replacement(self, short, long, copenhagen, carbide):
        w, sim = self.w, self.sim
        show_cam, show_design = w.brief.show_cam, sim.show_design
        self.geometry(B)
        self.refused(CAM, show_cam, lambda: self.geometry(A))
        click(show_cam)
        self.occurrence(4, 4375, A, (10,), row=1, focused=True)
        self.refused(DESIGN, show_design, lambda: sim.slider.setValue(4376))
        self.refused(DESIGN, show_design, lambda: sim.slider.setValue(3999))
        self.occurrence(3, 3999, B, (13,), row=1)

        def library_swap(path, checksum):
            old_study, old_library = sim.study, sim.library
            assert sim.connect_file(path)
            assert sim.study is not old_study and sim.library is not old_library
            assert sim.study.source_key == old_study.source_key
            assert sim.library.sha256 == checksum
            assert sim.slider.value() == 3999 and sim.current() == 3

        self.refused(DESIGN, show_design, lambda: library_swap(copenhagen, COPENHAGEN))
        self.refused(DESIGN, show_design, lambda: library_swap(carbide, CARBIDE))
        self.occurrence(3, 3999, B, (13,), row=5)
        sim.slider.setValue(4375)
        self.occurrence(4, 4375, A, (10,), row=5)
        sim.slider.setValue(0)
        first_key = "feature:0"
        first_faces = w.doc.primary.index.items[first_key].face_ids
        unresolved = self.occurrence(0, 0, first_key, first_faces, status="Unresolved")
        assert abs(unresolved.diameter - 14.) < 1e-5 and not unresolved.reason
        click(show_design)
        self.design(first_key, first_faces, focused=True)
        click(show_cam)
        self.occurrence(0, 0, first_key, first_faces, status="Unresolved", focused=True)
        click(w.sim_button)
        self.geometry(B)

        def replacement(path, checksum):
            old_body, old_study, generation = w.doc.primary, sim.study, w.generation
            self.read(path, checksum)
            assert w.doc.primary is not old_body and w.generation > generation
            assert sim.study is not old_study
            assert (old_body.key == w.doc.primary.key) == (path == short)
            sim.leave()
            assert B in w.doc.primary.index.items, "Replacement must reuse the selected key"
            self.geometry(B)

        protected = w.recovery.path
        saved_draft = protected.read_bytes()
        self.refused(CAM, show_cam, lambda: replacement(short, SHORT))
        assert protected.read_bytes() == saved_draft
        self.refused(CAM, show_cam, lambda: replacement(long, LONG))
        assert protected.read_bytes() == saved_draft
        self.read(short, SHORT)

    def exclusions(self):
        w, sim = self.w, self.sim
        click(sim.buttons[0])
        click(sim.result)
        assert sim.stage.text() == "Final stock" and sim.slider.value() == sim.slider.maximum()
        self.absent(DESIGN, sim.show_design)
        click(sim.result)
        click(sim.buttons[1])
        sim.slider.setValue(3000)
        click(sim.play)
        assert sim.timer.isActive()
        assert sim.show_design not in [control for _, control, _ in enabled(w)]
        # Commands pauses playback before it snapshots the current occurrence.
        self.lookup(DESIGN, sim.show_design)
        assert not sim.timer.isActive() and sim.current() == 3

        slot_index = next(i for i, choice in enumerate(sim.study.choices) if choice.slot)
        sim.slider.setValue(slot_index * 1000)
        slot = sim.study.choices[slot_index]
        self.action(DESIGN, sim.show_design)
        self.lookup("Slot coordinates", sim.show_design)
        self.refused(DESIGN, sim.show_design, lambda: sim.slider.setValue(slot_index * 1000 + 1))
        click(w.sim_button)
        slot_face = f"face:{slot.hole.faces[0]}"
        w.brief.open_detail("faces", picked=slot_face)
        assert w.doc.selection == slot_face
        self.absent(CAM, w.brief.show_cam)
        self.geometry(B)
        w.brief.summary()
        self.absent(CAM, w.brief.show_cam)
        self.geometry(B)
        click(w.inspector_button)
        self.absent(CAM, w.brief.show_cam)
        click(w.inspector_button)
        # A recognized model pick uses the same exact record as a Holes row.
        view = w.viewport
        view.look("Right")
        click(view, view._model_point(A_POINT).toPoint())
        self.design(A, (10,), focused=True)
        click(w.brief.show_cam)
        self.occurrence(4, 4000, A, (10,), row=5, focused=True)
        click(w.sim_button)

    def collisions(self):
        w, sim = self.w, self.sim
        self.geometry(B)
        target = next(c for c in sim.study.choices if c.hole.key == B)
        neighbor = next(c for c in sim.study.choices if c.hole.key == A)
        hole = target.hole
        assert hole.faces == (13,) and neighbor.hole.faces == (10,)

        def substituted(record, field, value):
            # Keep the disagreement active until Commands has tried its
            # captured request, then restore the untouched baseline objects.
            old = getattr(record, field)
            write = setattr if isinstance(record, C.QObject) else object.__setattr__
            try:
                self.refused(CAM, w.brief.show_cam, lambda: write(record, field, value))
            finally:
                write(record, field, old)
                w.message()

        substituted(neighbor.hole, "key", B)
        substituted(neighbor.hole, "faces", neighbor.hole.faces + hole.faces)
        substituted(hole, "faces", neighbor.hole.faces)
        substituted(hole, "axis", tuple(-coordinate for coordinate in hole.axis))
        # Keep the same axis, cutter dimensions and wall key. This shifts
        # both ends, leaving only a partial intersection with the real bore.
        shifted = tuple(x + .4 * direction for x, direction in zip(hole.center, hole.axis))
        substituted(hole, "center", shifted)
        row = next(row for row in w.brief.features if row["key"] == B)
        substituted(w.brief, "features", [*w.brief.features, dict(row)])
        self.action(CAM, w.brief.show_cam)
        click(w.brief.show_cam)
        self.occurrence(3, 3000, B, (13,), row=5, focused=True)

    def cover(self, cover):
        w, sim = self.w, self.sim
        self.read(cover, COVER)
        assert len(sim.study.choices) == 3 and sim.recess.isVisible()
        blind_choice = sim.study.choices[0]
        assert blind_choice.tool is not None
        row = blind_choice.disk.row

        sim.slider.setValue(375)
        old_cam = cam_record(sim)
        click(sim.show_design)
        self.design("feature:0", (42, 43), focused=True)
        assert cam_record(sim) == old_cam
        click(w.brief.show_cam)
        blind = self.occurrence(0, 375, "feature:0", (42, 43), row=row, focused=True)
        assert blind.kind == "Blind hole"
        assert abs(blind.diameter - 4.9) < 1e-5 and abs(blind.depth - 3.5) < 1e-5
        click(sim.show_design)
        self.design("feature:0", (42, 43), focused=True)
        self.hole_table("F69", "feature:1")
        self.design("feature:1", (68,))
        click(w.brief.show_cam)
        through = sim.study.choices[1]
        assert through.hole.kind == "Through hole" and not through.hole.reason
        assert abs(through.hole.diameter - 4.8) < 1e-5 and abs(through.hole.depth - 4.5) < 1e-5
        through_status = "Full" if through.tool else "Unresolved"
        self.occurrence(1, 1000, "feature:1", (68,), row=through.disk.row if through.disk else None,
                        status=through_status, focused=True)

        sim.slider.setValue(2050)
        self.occurrence(2, 2050, "feature:2", (62,), status="Unsupported")
        self.absent(DESIGN, sim.show_design)
        assert sim.study.choices[2].hole.reason
        click(w.sim_button)
        self.geometry("feature:2")
        self.absent(CAM, w.brief.show_cam)
        self.geometry("feature:0")
        before = last_good(w)
        changed = (42, 68)
        try:
            self.refused(CAM, w.brief.show_cam,
                         lambda: object.__setattr__(blind, "faces", changed))
        finally:
            object.__setattr__(blind, "faces", (42, 43))
            w.message()
        assert last_good(w) == before

    def floor(self, hole):
        v = self.w.viewport
        floor = hole.faces[-1]
        v.grab()
        assert v.face_at(v._model_point(hole.center)) == floor, hole.key
        before = camera(v)
        wait(lambda: v._refinement is not None)
        assert v.face_at(v._model_point(hole.center)) == floor, hole.key
        assert camera(v) == before

    def tilted(self, ko, library):
        w, sim = self.w, self.sim
        assert sim.connect_file(library)
        self.read(ko, KO)
        v = w.viewport
        assert len(sim.study.choices) == sim.study.simulated == 4
        indexed = [("feature:0", (64, 65)), ("feature:1", (68, 69)),
                   ("feature:2", (66, 67)), ("feature:3", (62, 63))]
        axis = (0., -sin(radians(5)), -cos(radians(5)))
        away = tuple(-coordinate for coordinate in axis)
        for choice, (key, faces) in zip(sim.study.choices, indexed, strict=True):
            h = choice.hole
            assert (h.key, h.faces, h.kind) == (key, faces, "Blind hole")
            assert dist(h.axis, axis) < 1e-5
            assert abs(h.diameter - 6.1) < 1e-5 and abs(h.depth - .5) < 1e-5
        assert abs(dist(sim.study.choices[0].hole.center, sim.study.choices[1].hole.center)
                   - 99.90122810214) < 1e-5
        # Exercise a second CAM scene without changing occurrence identity.
        click(sim.buttons[2])
        assert sim.machine.isVisible()
        click(sim.show_design)
        self.design(*indexed[0], focused=True)
        first = sim.study.choices[0].hole
        self.floor(first)
        self.capture("ko-f66-entry")

        sim.view.look("Entry", away)
        sim.view.frame_selection()
        back_view = sim.view.camera_pose()
        v.look("Entry", away)
        click(w.brief.show_cam)
        self.occurrence(0, 0, *indexed[0], row=sim.study.choices[0].disk.row, focused=True)
        assert sim.view.camera_pose()[0] != back_view[0], "A back-facing blind opening needs Entry"
        assert sim.view._view_name == "Entry"
        self.feature_browser("F69", 1)
        sim.slider.setValue(1210)
        old_cam = cam_record(sim)
        click(sim.show_design)
        self.design(*indexed[1], focused=True)
        assert cam_record(sim) == old_cam
        self.floor(sim.study.choices[1].hole)
        self.capture("ko-f70-entry")

        click(w.brief.show_cam)
        endpoint = sim.slider.maximum()
        assert endpoint == 4000
        sim.slider.setValue(endpoint)
        self.occurrence(3, endpoint, *indexed[3], row=sim.study.choices[3].disk.row)
        click(sim.show_design)
        self.design(*indexed[3], focused=True)
        click(w.brief.show_cam)
        self.occurrence(3, endpoint, *indexed[3], row=sim.study.choices[3].disk.row, focused=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("short_plate", type=Path)
    parser.add_argument("long_plate", type=Path)
    parser.add_argument("floor_inputs", type=Path)
    parser.add_argument("libraries", type=Path)
    parser.add_argument("--views", type=Path, help="New private capture directory outside source and inputs")
    args = parser.parse_args()
    assert __debug__ and os.environ.get("QT_QPA_PLATFORM") == "offscreen"
    short, long, floors, libraries = (
        path.absolute() for path in (args.short_plate, args.long_plate, args.floor_inputs, args.libraries)
    )
    cover, ko = floors / "COVERCHECK_BOTTOM.STEP", floors / "Ko-Base.STEP"
    copenhagen, carbide = libraries / "Copenhagen.tools", libraries / "Carbide3D.json"
    pins = {short: SHORT, long: LONG, cover: COVER, ko: KO, copenhagen: COPENHAGEN, carbide: CARBIDE}
    verify_inputs(pins)
    views = args.views.resolve() if args.views else None
    if views:
        assert not any(views.is_relative_to(path.resolve()) for path in (ROOT, floors, libraries))
        views.mkdir(mode=0o700)

    app = W.QApplication([])
    assert app.platformName() == "offscreen"
    for width, height in SIZES:
        with TemporaryDirectory(prefix="qcam-opening-navigation-") as folder:
            shelf = DraftShelf(Path(folder).resolve() / "Drafts")
            w = MainWindow(reader_python=Path(os.environ["QCAM_READER_PYTHON"]), recovery=shelf.new())
            check = Check(app, w, views)
            try:
                w.resize(width, height)
                w.show()
                w.activateWindow()
                check.size(width, height)
                check.short_plate(short, copenhagen)
                if width == 1024:
                    check.compact_proposal()
                else:
                    check.refused_live_controls()
                    check.refused_range()
                    check.reverse_oblique()
                    check.fixture_removed(cover)
                    check.guarded_design()
                    check.stale_and_replacement(short, long, copenhagen, carbide)
                    check.exclusions()
                    check.collisions()
                    check.cover(cover)
                    check.tilted(ko, copenhagen)
                print(f"PASS offscreen exact opening continuity at {width} × {height}", flush=True)
            finally:
                with patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Discard):
                    w.close()
                app.processEvents()
    verify_inputs(pins)


if __name__ == "__main__":
    main()

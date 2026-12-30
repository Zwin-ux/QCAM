"""Exercise the scope of CAM results on pinned, measured compound openings."""
import argparse
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from hashlib import sha256
import json
from math import dist, isclose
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
from qcam_core import part, regions, setup_project, stepped_profiles
from qcam_core.cutter_library import load_cutters
from qcam_core.library_delta import compare
from qcam_core.simulation import simulate
from qcam_core.study_report import status_of, volume_text
from qcam_native import cam_profile_evidence, feature_browser, library_delta, simulation
from qcam_native.cam_profile_evidence import index_compounds
from qcam_native.cutter_panel import CutterDialog
from qcam_native.feature_browser import FeatureBrowser
from qcam_native.library_delta import Comparison, LibraryOverview
from qcam_native.navigation import CommandDialog
from qcam_native.qt_compat import Qt, QtWidgets as W
from qcam_native.region_panel import RegionDialog
from qcam_native.simulation import STEPS
from tests.public_cutters import FILES
from tests.public_feature_browser import indices
from tests.public_floors import click, wait
from tests.public_library_set import (
    WorkspaceCheck, escape_dialog, filter_rows, modal_run, track_worker,
)
from tests.public_regions import PINS
from tests.public_workbench import modal

A, B, THIRD = "Copenhagen.tools", "Carbide3D.json", "Langmuir.json"
BOTTOM, PLATFORM, BOX, SENSOR, DOOR, TOP = (
    "COVERCHECK_BOTTOM", "MAGNETIC_PLATFORM", "MINI-fsenzor-box",
    "MINI-fsenzor-cover", "MINI-inspection-door", "COVERCHECK_TOP",
)
PARTS = (PLATFORM, BOX, SENSOR, DOOR, TOP, BOTTOM)
PLUS_Z, MINUS_Z, PLUS_Y = (0, 0, 1), (0, 0, -1), (0, 1, 0)
BOTTOM_ENTRY = (29.20800050664, 15.19091167406, -11.7)

# CAM07-01 radial sections, the pinned N42 CAD measurements and the original
# N42 automatic study. Values here are independent of the N43 profile verifier.
# Each record is keyed by the displayed occurrence and lists its selected wall,
# both ordered walls, compound entry and outward axis (model coordinates).
EXPECTED = {
    BOTTOM: {
        2: (69, (63, 69), BOTTOM_ENTRY, MINUS_Z),
        3: (63, (63, 69), BOTTOM_ENTRY, MINUS_Z),
    },
    PLATFORM: {
        9: (3, (1, 3), (9.004497904, 15.585859537, 7), PLUS_Z),
        8: (5, (4, 5), (8.995501346, -15.591053702, 7), PLUS_Z),
        7: (7, (6, 7), (-17.999999251, 0.005194165, 7), PLUS_Z),
    },
    BOX: {
        7: (57, (56, 57), (15, -10, 4), PLUS_Z),
        6: (58, (59, 58), (-16, -13.5, -4), PLUS_Z),
        5: (62, (61, 62), (-35, -9, 4), PLUS_Z),
        8: (95, (94, 95), (0, -3.75, 0), PLUS_Y),
    },
    SENSOR: {1: (3, (1, 3), (-16, 8, 13.5), PLUS_Y)},
    DOOR: {},
    TOP: {},
}
# Independent checks on the decoy occurrences, including the split-rim rows.
CONTROLS = {
    PLATFORM: {1: "full"},
    BOX: {1: "unresolved"},
    SENSOR: {2: "unsupported", 3: "unsupported"},
    DOOR: {1: "unsupported"},
    TOP: {1: "full"},
    BOTTOM: {1: "full"},
}
BOTTOM_ROWS = {A: (1, 4), B: (5, 3.175)}
STAGES = {
    BOTTOM: {63: (6, 6, 3), 69: (4.8, 4.8, 4.5)},
    PLATFORM: {wall: ((5.5, 2.5, 1.5) if wall in (1, 4, 6) else (2.5, 2.5, 3.5))
               for wall in (1, 3, 4, 5, 6, 7)},
    SENSOR: {1: (7.5, 6.5, 0.866025404), 3: (6.5, 6.5, 2.133974596)},
    BOX: {
        56: (3.359414496, 2.8, 4), 57: (2.8, 2.8, 9),
        59: (3.362163339, 2.8, 2), 58: (2.8, 2.8, 3),
        61: (3.359414496, 2.8, 4), 62: (2.8, 2.8, 9),
        94: (2.362163220, 1.8, 2), 95: (1.8, 1.8, 4.25),
    },
}


def check_index(name, body, study):
    expected = EXPECTED[name]
    actual = index_compounds(body, study)
    assert set(actual) == {n - 1 for n in expected}, (name, actual)
    for number, (wall, walls, entry, axis) in expected.items():
        index = number - 1
        profile, stage = actual[index]
        assert study.choices[index].hole.faces == (wall - 1,)
        assert stage == walls.index(wall), (name, number, stage)
        assert tuple(item.face + 1 for item in profile.stages) == walls
        for item in profile.stages:
            values = item.start_diameter_mm, item.end_diameter_mm, item.depth_mm
            assert dist(values, STAGES[name][item.face + 1]) < 1e-5
        assert profile.faces == tuple(i - 1 for i in walls + ((64,) if name == BOTTOM else ()))
        assert dist(profile.entry_mm, entry) < 1e-5 and dist(profile.axis, axis) < 1e-10
        assert profile.source_key == study.source_key and profile.geometry == study.geometry
        assert profile.receipt_sha256 == sha256(body.regions).hexdigest()

    if name == PLATFORM:
        # These are real faces from the copied receipt. Neither an exterior
        # plane nor a tuple partially overlapping one wall identifies a row.
        original = study.choices[8]
        for faces in ((1,), (78,), (2, 1), (2, 2), (2, 4), ()):
            copied = replace(original, hole=replace(original.hole, faces=faces))
            changed = replace(study, choices=study.choices[:8] + (copied,))
            assert set(index_compounds(body, changed)) == {6, 7}, faces


def swapped_platform(body):
    report = regions.inspect(body)
    a, b = report["staged"]["openings"][:2]
    assert [p["stages"][0]["face"] for p in (a, b)] == [0, 3]
    assert isclose(dist(a["entry_mm"], b["entry_mm"]), 31.17691453624, abs_tol=1e-8)
    a["entry_mm"], b["entry_mm"] = b["entry_mm"], a["entry_mm"]
    copied = replace(body, regions=json.dumps(report).encode())
    assert regions.inspect(copied) == report, "The old decoder must still accept the copied receipt"
    return copied


def no_compound(dialog):
    assert not dialog.compound.isVisible() and dialog.compound.text() == ""
    panel = dialog.profile_panel
    assert not panel.isVisible() and panel.scope.text() == ""
    assert not panel.section.isVisible() and panel.section.target is panel.section.selected is None
    assert not panel.section.accessibleDescription() and not dialog.compound.accessibleDescription()


def numbers(text):
    return [float(value) for value in re.findall(
        r"(?<![\w.])[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[-+]?\d+)?(?![\w.])",
        text.replace("−", "-").replace("Ø", " "), re.I)]


def vector_in(text, expected, tolerance):
    values = numbers(text)
    return any(dist(values[i:i + 3], expected) <= tolerance for i in range(len(values) - 2))


def stage_in(text, face, dimensions):
    start, end, length = dimensions
    expect = (start, length) if start == end else dimensions
    for match in re.finditer(rf"\bF{face}\b([^\n]*)", text):
        following = re.split(r"\bF\d+\b", match[1], maxsplit=1)[0]
        observed = numbers(following)
        if start == end and len(observed) >= 3 and isclose(observed[0], observed[1], abs_tol=1e-7):
            observed.pop(0)
        if len(observed) >= len(expect) and dist(observed[:len(expect)], expect) <= 0.002:
            return match.start()
    raise AssertionError((face, dimensions, text))


def check_assessed_bottom(dialog, label, panel, wall, entry, axis, *, overview):
    # The directed geometry and local/whole scope are still independent. The
    # original bottom cover now has assessed stage data beside that local row.
    text = label.text()
    description = label.accessibleDescription()
    comparison = isinstance(dialog, (Comparison, LibraryOverview))
    assert panel.scope.text() == ("Counterbore · Whole opening" if comparison else "Counterbore · Full nominal")
    assert text in description and panel.scope.text() in description
    assert f"Selected wall F{wall}" in text and "Shoulder F64 at 3 mm" in text
    assert "Wide entry F63 · Ø6 mm · 0–3 mm · LCF ≥ 3 mm" in text
    assert "Pilot F69 · Ø4.8 mm · 3–7.5 mm · LCF ≥ 7.5 mm" in text
    assert "Nominal disk envelope only" in text and "166.253 mm³" in description
    assert "Wide mouth F29" in description and "Pilot exit F42" in description
    assert vector_in(description, entry, 0.002)
    assert vector_in(description.split("Outward axis", 1)[1], axis, 1e-7)
    if comparison:
        assert "Local result above" in text
        assert len(re.findall(r"^[AB]\s+·\s+Full nominal", text, re.M)) == 2
    else:
        assert dialog.detail.toPlainText().startswith("Local result only\n")
    if overview:
        assert not panel.section.isVisible() and panel.section.target is panel.section.selected is None
    else:
        section = panel.section
        assert section.isVisible() and section.selected == wall - 1
        assert tuple(stage["face"] + 1 for stage in section.target["stages"]) == (63, 69)
        assert section.coverage == (None if comparison else (True, True))
        assert f"Selected wall F{wall}." in section.accessibleDescription()


def check_label(dialog, name, number, *, overview=False):
    if number not in EXPECTED[name]:
        no_compound(dialog)
        return
    wall, walls, entry, axis = EXPECTED[name][number]
    label = dialog.compound
    text = label.text()
    role = "wider" if wall == walls[0] else "lower"
    assert isinstance(label, W.QLabel) and label.isVisible()
    assert label.accessibleName() == "Compound opening evidence"
    assert label.wordWrap() and label.textFormat() == Qt.PlainText
    assert label.focusPolicy() == Qt.NoFocus and not label.hasFocus()
    panel = dialog.profile_panel
    assert panel.scope.isVisible() and panel.scope.objectName() == "warning"
    assert panel.section.focusPolicy() == Qt.NoFocus
    if name == BOTTOM:
        check_assessed_bottom(dialog, label, panel, wall, entry, axis, overview=overview)
        return
    assert panel.scope.text() == "Compound coverage unassessed"
    assert text in label.accessibleDescription() and panel.scope.text() in label.accessibleDescription()
    assert "Measured countersink" in text and "Local result only" in text
    if overview:
        assert not panel.section.isVisible() and panel.section.target is panel.section.selected is None
    else:
        assert panel.section.isVisible() and panel.section.selected == wall - 1
        assert tuple(stage["face"] + 1 for stage in panel.section.target["stages"]) == walls
        assert f"Selected wall F{wall}." in panel.section.accessibleDescription()
    assert any(re.search(rf"\bF{wall}\b", line) and role in line.casefold()
               for line in text.splitlines()), text
    assert "mm³" not in text, "Geometric volume belongs in Geometry"
    if overview:
        return
    first, second = [stage_in(text, face, STAGES[name][face]) for face in walls]
    assert first < second, text
    assert all(token in text.casefold() for token in ("entry", "axis", "compound", "mm")), text
    assert vector_in(text, entry, 0.002), (entry, text)
    direction = {MINUS_Z: "-Z", PLUS_Z: "+Z", PLUS_Y: "+Y"}[axis]
    assert direction in text.replace("−", "-") or vector_in(
        text[text.casefold().index("axis"):], axis, 1e-7), text


def browser_row(dialog, study, number):
    row = dialog.table.currentRow()
    choice = study.choices[number - 1]
    assert dialog.study is study and dialog._index() == number - 1
    assert dialog.count.text().endswith(" shown")
    assert choice.hole.key in dialog.caption.toolTip()
    assert not dialog.detail.toPlainText().startswith(choice.hole.key)
    assert indices(dialog.table)[row] == number - 1
    assert dialog.table.item(row, 4).text() == status_of(choice).capitalize()
    assert dialog.table.item(row, 6).text() == volume_text(choice.residual)
    if choice.disk:
        assert dialog.table.item(row, 5).text().split()[0] == str(choice.disk.row)
    else:
        assert dialog.table.item(row, 5).text() == "—"
    assert all(re.search(rf"\bF{f+1}\b", dialog.caption.toolTip()) for f in choice.hole.faces)
    if choice.hole.reason:
        assert choice.hole.reason in dialog.detail.toPlainText()


def pointer_table(dialog, number):
    row = indices(dialog.table).index(number - 1)
    item = dialog.table.item(row, 0)
    dialog.table.scrollToItem(item)
    point = dialog.table.visualItemRect(item).center()
    assert dialog.table.viewport().rect().contains(point)
    QTest.mouseClick(dialog.table.viewport(), Qt.LeftButton, pos=point)


def pointer_tree(tree, item):
    tree.scrollToItem(item)
    point = tree.visualItemRect(item).center()
    assert tree.viewport().rect().contains(point)
    QTest.mouseClick(tree.viewport(), Qt.LeftButton, pos=point)


def pair_row(dialog, expected, number):
    index = number - 1
    row = expected["features"][index]
    assert dialog.selected_index() == index and dialog.tree.currentItem() is dialog.items[index]
    item = dialog.items[index]
    delta = row["remaining_delta_mm3"]
    display = "Unknown" if delta is None else f"{delta:+,.3f}" if delta else "0"
    assert item.text(0) == str(number) and item.text(4) == display
    for column, side, detail in zip((2, 3), ("library", "against"), dialog.details, strict=True):
        local = row[side]
        assert item.text(column) == local["status"].capitalize()
        text = detail.text()
        assert detail.isVisible() and local["status"].capitalize() in text
        if local["row"] is not None:
            assert f'Row {local["row"]}' in text and f'Ø{local["diameter_mm"]:g} mm' in text
            assert local["tool_guid"] in text
        if local["remaining_mm3"] is None:
            assert "Remaining volume unknown" in text
        else:
            assert f'{volume_text(local["remaining_mm3"])} mm³ left' in text
        if local["status"] == "unsupported":
            assert local["reason"] in text


@contextmanager
def passive_only(*, allow_locate=False):
    # Count calls across navigation and rendering without substituting success.
    # Patch the shared function and the direct import form when it is used.
    with ExitStack() as stack:
        verifier = stepped_profiles.verified
        scans = [stack.enter_context(patch.object(stepped_profiles, "verified", wraps=verifier))]
        for module in (cam_profile_evidence, feature_browser):
            if getattr(module, "verified", None) is verifier:
                scans.append(stack.enter_context(patch.object(module, "verified", wraps=verifier)))
        imports = stack.enter_context(patch.object(part, "read_part", wraps=part.read_part))
        rereads = stack.enter_context(patch.object(simulation, "load_cutters", wraps=load_cutters))
        rank = stack.enter_context(patch.object(simulation, "simulate", wraps=simulation.simulate))
        alternative = stack.enter_context(patch.object(
            library_delta, "simulate_against", wraps=library_delta.simulate_against))
        yield
        assert sum(spy.call_count for spy in scans) == int(allow_locate)
        imports.assert_not_called()
        rereads.assert_not_called()
        rank.assert_not_called()
        alternative.assert_not_called()


def focus_name(widget):
    return (widget.accessibleName() or type(widget).__name__) if widget else "(none)"


class ProfileCheck(WorkspaceCheck):
    def __init__(self, reader, paths, private, views):
        super().__init__(reader, paths, private, views)
        self.libraries = {name: load_cutters(paths[name]) for name in FILES}

    def snapshot(self):
        snap = super().snapshot()
        snap["receipt"] = self.sim.source.regions
        snap["review_path"] = self.window.path
        snap["opening_frame"] = (self.sim.view.index, self.sim.view.fraction)
        return snap

    def fit_dialog(self, dialog, table):
        assert dialog.isVisible() and table.isVisible()
        assert dialog.width() <= self.window.width() and dialog.height() <= self.window.height()
        assert not table.horizontalScrollBar().isVisible()

    def command(self):
        QTest.keyClick(self.window, Qt.Key_K, Qt.ControlModifier)

    def command_row(self, query, button, *, activate=False, present=True):
        def check(dialog):
            assert dialog.query.hasFocus(), focus_name(W.QApplication.focusWidget())
            QTest.keyClicks(dialog.query, query)
            assert dialog.results.count() == int(present), query
            if present:
                row = dialog.results.currentItem()
                assert dialog.entries[row.data(Qt.UserRole)][1] is button
            if activate:
                QTest.keyClick(dialog.query, Qt.Key_Return)
            else:
                escape_dialog(dialog)
        return CommandDialog, check

    def matched_opening(self, number):
        self.sim.pause()
        self.sim.show_scene(1)
        self.sim.slider.setValue((number - 1) * STEPS + 720)
        QTest.keyClick(self.sim.view, Qt.Key_1)
        assert self.sim.current() == number - 1 and self.sim.view.cameras["Iso"].isChecked()

    def assert_pair(self, dialog, result, active, candidate):
        self.fit_dialog(dialog, dialog.tree)
        assert dialog.rows == result["features"] and not self.sim.timer.isActive()
        assert not dialog.compound.hasFocus()
        for library in (active.library, candidate.library):
            assert any(library.name in field.accessibleName() and library.sha256 in field.accessibleName()
                       for field in dialog.findChildren(W.QLabel) if field.isVisible())
        assert len(dialog.items) == result["counts"]["total"]

    def locate(self, browser, number, by_key):
        sim = self.sim
        before = self.snapshot()
        wall = EXPECTED[BOTTOM][number][0]
        assert browser.locate.text() == f"Locate F{wall}" and browser.locate.isEnabled()
        target = regions.inspect(sim.source)["staged"]["openings"][0]

        def geometry(dialog):
            assert isinstance(dialog, RegionDialog)
            entry = dialog.entries[dialog.current]
            assert entry.faces == (62, 68, 63) and entry.target == target
            assert dialog.selected == wall - 1 and dialog.face.currentData() == wall - 1
            assert dialog.canvas.selected == wall - 1 and dialog.part._faces == {wall - 1}
            assert dialog.title.text() == "Counterbore"
            assert any("166.253" in field.text() for field in dialog.inspector.findChildren(W.QLabel)
                       if field.isVisible()), entry.detail
            escape_dialog(dialog)

        if by_key:
            assert browser.table.hasFocus()
            for _ in range(len(browser.findChildren(W.QWidget))):
                if browser.locate.hasFocus():
                    break
                QTest.keyClick(W.QApplication.focusWidget(), Qt.Key_Tab)
            assert browser.locate.hasFocus(), focus_name(W.QApplication.focusWidget())
            trigger = lambda: QTest.keyClick(browser.locate, Qt.Key_Space)
        else:
            trigger = lambda: click(browser.locate)
        with passive_only(allow_locate=True):
            modal(trigger, geometry)
        assert browser.isVisible() and browser._index() == number - 1
        assert browser.locate.hasFocus(), focus_name(W.QApplication.focusWidget())
        assert self.snapshot() == before

    def browser_matches(self, dialog, name, reference, number):
        self.fit_dialog(dialog, dialog.table)
        assert dialog.table.hasFocus(), focus_name(W.QApplication.focusWidget())
        assert dialog._index() == number - 1
        with passive_only():
            for occurrence in (*EXPECTED[name], *CONTROLS[name]):
                wall = EXPECTED[name].get(occurrence, (None,))[0]
                dialog.query.setText(f"#{occurrence}" + (f" F{wall}" if wall else ""))
                assert indices(dialog.table) == [occurrence - 1]
                browser_row(dialog, reference, occurrence)
                check_label(dialog, name, occurrence)
                if name == PLATFORM and occurrence == 9:
                    self.app.processEvents()
                    self.capture(dialog, "platform-browser-f3")
            dialog.query.setText("no-such-opening")
            assert not indices(dialog.table) and not dialog.show_feature.isEnabled()
            assert dialog.count.text().startswith("0 of ") and not dialog.caption.toolTip()
            no_compound(dialog)
        escape_dialog(dialog)

    def other_parts(self):
        sim = self.sim
        for name in PARTS[:-1]:
            self.load(name, A)
            body, study = sim.source, sim.study
            assert body.raw == self.paths[name].read_bytes() and study.source_key == body.key
            assert study == simulate(body, self.libraries[A])
            check_index(name, body, study)
            for number, status in CONTROLS[name].items():
                assert status_of(study.choices[number - 1]) == status
            if name == SENSOR:
                assert [c.hole.faces for c in study.choices] == [(2,), (50,), (49,)]
                assert all(c.residual is None for c in study.choices)
            if name == DOOR:
                report = regions.inspect(body)
                assert "opposed" in report["staged"]["excluded"][0]["reason"]
            initial = next(iter(EXPECTED[name]), 1)
            self.matched_opening(initial)
            before = self.snapshot()
            modal_run(lambda: click(sim.explore),
                      (FeatureBrowser, lambda d: self.browser_matches(d, name, study, initial)))
            self.unchanged(before)
            candidate = simulate(body, self.libraries[B])
            result = compare(study, candidate)

            def pair(dialog):
                self.assert_pair(dialog, result, study, candidate)
                assert dialog.selected_index() == initial - 1
                with passive_only():
                    dialog.tree.sortItems(0, Qt.DescendingOrder)
                    for number in (*EXPECTED[name], *CONTROLS[name]):
                        pointer_tree(dialog.tree, dialog.items[number - 1])
                        pair_row(dialog, result, number)
                        check_label(dialog, name, number)
                    if name == BOX:
                        row = result["features"][0]
                        assert row["library"]["status"] == "unresolved"
                        assert row["against"]["status"] == "partial" and row["against"]["row"] == 9
                        assert isclose(row["library"]["remaining_mm3"], 140.625, abs_tol=1e-7)
                        assert isclose(row["against"]["remaining_mm3"], 54.76239651457, abs_tol=1e-7)
                escape_dialog(dialog)

            with track_worker() as trace:
                self.chooser([self.paths[B]], self.compare_click, (Comparison, pair))
                assert trace.counts() == (1, 1, 1)
            self.unchanged(before)
            if name == PLATFORM:
                self.refusals(body, study, candidate, result)

    def refusals(self, body, study, candidate, result):
        sim, w = self.sim, self.window
        exchanged = swapped_platform(body)
        missing = replace(body, regions=None)
        with_stale_study = replace(study, geometry="0" * 64)
        with_stale_source = replace(study, source_key="step:" + "0" * 64)
        assert not index_compounds(None, study)
        assert not index_compounds(body, with_stale_source)
        for bad_body, reference in ((exchanged, study), (missing, study), (body, with_stale_study)):
            assert not index_compounds(bad_body, reference)
            with patch.object(w, "doc", replace(w.doc, primary=bad_body)), \
                    patch.object(sim, "source", bad_body), patch.object(sim, "study", reference):
                before = self.snapshot()

                def retained_geometry(dialog):
                    assert isinstance(dialog, RegionDialog) and dialog.profiles is None
                    staged = dialog.report["staged"]
                    assert staged["unavailable"] and not staged["openings"]
                    assert all(entry.group != "Openings" for entry in dialog.entries)
                    assert sum(entry.group == "Floors" for entry in dialog.entries) == 6
                    assert {face for entry in dialog.entries for face in entry.faces} == set(range(90))
                    assert any("Profiles unavailable" in label.text() and "6 floors" in label.text()
                               for label in dialog.findChildren(W.QLabel) if label.isVisible())
                    escape_dialog(dialog)

                def refused_browser(dialog):
                    if reference is with_stale_study:
                        # A geometry mismatch invalidates the entire study. A
                        # missing region receipt below only retires its detail.
                        assert dialog.study is reference and dialog._stale
                        assert dialog.caption.text() == "Study changed"
                        assert dialog._index() is None and dialog.table.rowCount() == 0
                        assert all(not button.isEnabled() for button in (
                            dialog.table, dialog.group_by_cutter, dialog.locate, dialog.show_feature))
                        no_compound(dialog)
                        dialog.accept()
                        assert dialog.isVisible() and dialog.selection is None
                        escape_dialog(dialog)
                        return
                    browser_row(dialog, reference, 9)
                    no_compound(dialog)
                    assert not dialog.locate.isEnabled() or not dialog.locate.isVisible()
                    assert dialog.show_feature.isEnabled()
                    if bad_body is exchanged:
                        modal(lambda: click(dialog.geometry_button), retained_geometry)
                        assert dialog.isVisible() and dialog._index() == 8
                        no_compound(dialog)
                    escape_dialog(dialog)

                def refused_pair(dialog):
                    self.assert_pair(dialog, result, study, candidate)
                    pair_row(dialog, result, 9)
                    no_compound(dialog)
                    escape_dialog(dialog)

                modal_run(lambda: click(sim.explore), (FeatureBrowser, refused_browser))
                self.unchanged(before)
                if bad_body is exchanged:
                    modal(lambda: click(sim.geometry_button), retained_geometry)
                    self.unchanged(before)
                if reference is study:
                    self.chooser([self.paths[B]], self.compare_click, (Comparison, refused_pair))
                else:
                    self.chooser([self.paths[B]], self.compare_click, running=True)
                    assert "previous library retained" in w.alert.text().casefold()
                    self.unchanged(before)

                    # Exercise the compatible direct constructor with the prior
                    # local pair as well as the normal preparation refusal.
                    def direct():
                        dialog = Comparison(sim, candidate.library, result, candidate, 8,
                                            lambda: sim.study is reference)
                        try:
                            dialog.exec()
                        finally:
                            dialog.deleteLater()

                    modal_run(direct, (Comparison, refused_pair))
                self.unchanged(before)

        # Invalidate receipt bytes after the browser took its snapshot, with
        # the same temporary Body still current in both entry predicates.
        transient = replace(body)
        with patch.object(w, "doc", replace(w.doc, primary=transient)), patch.object(sim, "source", transient):
            before = self.snapshot()

            def stale_browser(dialog):
                check_label(dialog, PLATFORM, 9)
                assert dialog.locate.isEnabled()
                with patch.object(RegionDialog, "exec", return_value=W.QDialog.Rejected) as opened:
                    object.__setattr__(transient, "regions", exchanged.regions)
                    try:
                        click(dialog.locate)
                        opened.assert_not_called()
                        no_compound(dialog)
                        assert not dialog.locate.isEnabled() or not dialog.locate.isVisible()
                        browser_row(dialog, study, 9)
                    finally:
                        object.__setattr__(transient, "regions", body.regions)
                escape_dialog(dialog)

            modal_run(lambda: click(sim.explore), (FeatureBrowser, stale_browser))
            self.unchanged(before)

    def bottom_setup(self):
        sim, w = self.sim, self.window
        self.load(BOTTOM, A)
        body = sim.source
        assert body.raw == self.paths[BOTTOM].read_bytes()
        studies = {name: simulate(body, library) for name, library in self.libraries.items()}
        assert sim.study == studies[A]
        for name, study in studies.items():
            assert study.simulated == 2 and len(study.choices) == 3
            assert [c.hole.faces for c in study.choices] == [(42, 43), (68,), (62,)]
            assert [status_of(c) for c in study.choices] == ["full", "full", "unsupported"]
            assert [c.residual for c in study.choices] == [0, 0, None]
            assert study.choices[2].disk is None
            try:
                study.choices[2].volume
            except ValueError as error:
                assert "volume is unknown" in str(error)
            else:
                raise AssertionError("Unsupported wall acquired a local volume")
            local = study.choices[1].hole
            assert isclose(local.center[2], -4.2, abs_tol=1e-8) and dist(local.axis, PLUS_Z) < 1e-8
            assert isclose(dist(BOTTOM_ENTRY, local.center), 7.5, abs_tol=1e-8)
            if name in BOTTOM_ROWS:
                disk = study.choices[1].disk
                assert (disk.row, disk.diameter) == BOTTOM_ROWS[name]
        check_index(BOTTOM, body, sim.study)
        assert w.adjust_inspection(w.generation, note="Pinned bottom cover CAM profile review")
        assert w.doc.inspection.note and self.snapshot()["drafts"]
        self.matched_opening(2)
        return studies

    def bottom_browser(self, dialog, before):
        sim = self.sim
        study = sim.study
        self.fit_dialog(dialog, dialog.table)
        initial = W.QApplication.focusWidget()
        assert initial is dialog.table, focus_name(initial)
        browser_row(dialog, study, 2)
        check_label(dialog, BOTTOM, 2)
        local = dialog.detail.toPlainText()
        assert re.search(r"\bAxis\b", local) and "−11.7" not in local and "-11.7" not in local
        assert vector_in(local, (29.20800050664, 15.19091167406, -4.2), 0.002), local
        assert vector_in(local.split("Axis", 1)[1], PLUS_Z, 1e-8), local
        self.capture(dialog, "bottom-browser-f69")
        self.locate(dialog, 2, by_key=False)

        with passive_only():
            pointer_table(dialog, 2)
            assert dialog.table.hasFocus()
            QTest.keyClick(dialog.table, Qt.Key_Down)
            browser_row(dialog, study, 3)
            check_label(dialog, BOTTOM, 3)
            text = dialog.detail.toPlainText().casefold()
            assert "local" in text and "unassessed" in text and "no cutter" in text, text
            self.capture(dialog, "bottom-browser-f63")
        self.locate(dialog, 3, by_key=True)

        with passive_only():
            pointer_table(dialog, 1)
            browser_row(dialog, study, 1)
            no_compound(dialog)
            QTest.keyClick(dialog.table, Qt.Key_F, Qt.ControlModifier)
            assert dialog.query.hasFocus()
            QTest.keyClicks(dialog.query, "F69")
            assert indices(dialog.table) == [1]
            browser_row(dialog, study, 2)
            check_label(dialog, BOTTOM, 2)
            dialog.coverage.setCurrentText("Unsupported")
            assert not dialog.table.rowCount() and not dialog.show_feature.isEnabled()
            no_compound(dialog)
            QTest.keyClick(dialog.query, Qt.Key_Return)
            assert dialog.isVisible()
            dialog.coverage.setCurrentText("All coverage")
            assert indices(dialog.table) == [1]
            check_label(dialog, BOTTOM, 2)
            size = dialog.size()
            dialog.resize(min(size.width() + 24, self.window.width()), size.height())
            assert indices(dialog.table) == [1] and dialog.query.text() == "F69"
            check_label(dialog, BOTTOM, 2)
            dialog.resize(size)
            assert self.snapshot() == before
        escape_dialog(dialog)

    def inspect_cutter(self, pair, side, candidate):
        button = pair.inspect_a if side == "A" else pair.inspect_b
        disk = candidate.choices[1].disk

        def check(dialog):
            assert isinstance(dialog, CutterDialog)
            assert dialog.cutters == candidate.library.rows and dialog.selected == disk
            assert disk.guid in dialog.summary.text()
            escape_dialog(dialog)

        modal(lambda: click(button), check)
        assert pair.isVisible() and pair.selected_index() == 1 and button.hasFocus()

    def bottom_pair(self, dialog, active, candidate, before, *, full_walk=True):
        result = compare(active, candidate)
        self.assert_pair(dialog, result, active, candidate)
        assert result["counts"]["library"] == result["counts"]["against"] == {
            "full": 2, "partial": 0, "unresolved": 0, "unsupported": 1,
        }
        assert [row["remaining_delta_mm3"] for row in result["features"]] == [0, 0, None]
        assert dialog.tree.hasFocus(), focus_name(W.QApplication.focusWidget())
        with passive_only():
            pair_row(dialog, result, 2)
            check_label(dialog, BOTTOM, 2)
            if full_walk:
                if active.library.name == A:
                    self.capture(dialog, f"bottom-pair-f69-{candidate.library.name.split('.')[0]}")
                assert dialog.tree.currentItem() is dialog.items[1]
                self.inspect_cutter(dialog, "A", active)
                self.inspect_cutter(dialog, "B", candidate)
                dialog.tree.sortItems(0, Qt.DescendingOrder)
                assert dialog.tree.topLevelItem(0) is dialog.items[2]
                pointer_tree(dialog.tree, dialog.items[1])
                QTest.keyClick(dialog.tree, Qt.Key_Up)
                pair_row(dialog, result, 3)
                check_label(dialog, BOTTOM, 3)
                if active.library.name == A:
                    self.capture(dialog, f"bottom-pair-f63-{candidate.library.name.split('.')[0]}")
                pointer_tree(dialog.tree, dialog.items[0])
                pair_row(dialog, result, 1)
                no_compound(dialog)
                assert not filter_rows(dialog, "Lost full coverage")
                assert dialog.selected_index() is None and not dialog.focus.isEnabled()
                no_compound(dialog)
                assert filter_rows(dialog, "All features") == {1, 2, 3}
                pointer_tree(dialog.tree, dialog.items[1])
                check_label(dialog, BOTTOM, 2)
                size = dialog.size()
                dialog.resize(min(size.width() + 24, self.window.width()), size.height())
                pair_row(dialog, result, 2)
                check_label(dialog, BOTTOM, 2)
                dialog.resize(size)
            assert self.snapshot() == before
        escape_dialog(dialog)

    def bottom_overview(self, dialog, studies, before):
        self.fit_dialog(dialog, dialog.tree)
        assert dialog.tree.hasFocus(), focus_name(W.QApplication.focusWidget())
        assert [dialog.tree.topLevelItem(i).data(0, Qt.UserRole) for i in range(2)] == [0, 1]
        assert dialog.tree.topLevelItemCount() == 2
        active = studies[A]

        def check_selected(index, library):
            item = dialog.tree.currentItem()
            assert item.data(0, Qt.UserRole) == index
            assert library.name in item.data(0, Qt.AccessibleTextRole)
            assert library.sha256 in item.data(0, Qt.AccessibleTextRole)
            assert [item.data(i, Qt.DisplayRole) for i in range(1, 5)] == [2, 0, 0, 1]
            d = dialog.summary.text()
            assert dialog.summary.isVisible() and "Opening 2 of 3" in d
            assert f"B   Selection {index + 1}" in d and d.count("Full") == 2
            assert f"Row {studies[library.name].choices[1].disk.row}" in d
            check_label(dialog, BOTTOM, 2, overview=True)

        with passive_only():
            check_selected(0, studies[B].library)
            QTest.keyClick(dialog.tree, Qt.Key_Down)
            check_selected(1, studies[THIRD].library)
            size = dialog.size()
            dialog.resize(min(size.width() + 32, self.window.width()), size.height())
            self.fit_dialog(dialog, dialog.tree)
            check_selected(1, studies[THIRD].library)
            dialog.resize(size)
            self.capture(dialog, "bottom-overview")
        modal_run(lambda: QTest.keyClick(dialog.tree, Qt.Key_Return),
                  (Comparison, lambda d: self.bottom_pair(d, active, studies[THIRD],
                                                            before, full_walk=False)))
        assert dialog.tree.hasFocus(), focus_name(W.QApplication.focusWidget())
        check_selected(1, studies[THIRD].library)
        assert self.snapshot() == before
        escape_dialog(dialog)

    def switch_to_b(self, studies):
        sim = self.sim
        before = self.snapshot()
        candidate = studies[B]
        result = compare(sim.study, candidate)

        def switch(dialog):
            self.assert_pair(dialog, result, studies[A], candidate)
            check_label(dialog, BOTTOM, 2)
            click(dialog.change)

        # Return different pinned bytes only for the post-review reread. The
        # production loader performs its own digest check on the exact B path.
        other = self.paths[THIRD].read_bytes()
        reads = []
        with ExitStack() as stack:
            rebuilt = stack.enter_context(patch.object(simulation, "simulate", wraps=simulate))

            def changed(dialog):
                reads.append(stack.enter_context(patch.object(setup_project, "read_bounded", return_value=other)))
                switch(dialog)

            self.chooser([self.paths[B]], self.compare_click, (Comparison, changed))
            read, = reads
            read.assert_called_once()
            assert read.call_args.args[0] == self.paths[B]
            rebuilt.assert_not_called()
        assert "library changed" in self.window.alert.text().casefold()
        self.unchanged(before)

        with patch.object(simulation, "load_cutters", wraps=load_cutters) as opened, \
                patch.object(simulation, "simulate", wraps=simulate) as rebuilt:
            self.chooser([self.paths[B]], self.compare_click, (Comparison, switch))
            opened.assert_called_once_with(self.paths[B], expected_sha256=FILES[B][0])
            rebuilt.assert_called_once_with(sim.source, sim.library)
        assert sim.library_path == self.paths[B] and sim.library.sha256 == FILES[B][0]
        assert sim.study == candidate and id(sim.study) != before["study"]
        assert sim.current() == 1 and sim.study.choices[1].hole.faces == (68,)
        after = self.snapshot()
        for field in ("source", "receipt", "review_path", "review", "drafts", "dirty", "fixture", "motion"):
            assert after[field] == before[field], field

    def selected_browse(self, studies):
        sim = self.sim
        before = self.snapshot()

        def show(dialog):
            pointer_table(dialog, 3)
            check_label(dialog, BOTTOM, 3)
            click(dialog.show_feature)

        modal_run(lambda: click(sim.explore), (FeatureBrowser, show))
        assert sim.study == studies[B] and sim.current() == sim.view.index == 2
        assert sim.slider.value() == 2 * STEPS and sim.view.isVisible()
        after = self.snapshot()
        for field in ("study", "source", "library", "active_path", "review", "drafts", "dirty"):
            assert after[field] == before[field], field

        def show_pair(dialog):
            dialog.tree.sortItems(0, Qt.DescendingOrder)
            pointer_tree(dialog.tree, dialog.items[1])
            check_label(dialog, BOTTOM, 2)
            click(dialog.focus)

        self.chooser([self.paths[A]], self.compare_click, (Comparison, show_pair))
        assert sim.current() == sim.view.index == 1 and sim.slider.value() == STEPS
        after = self.snapshot()
        for field in ("study", "source", "library", "active_path", "review", "drafts", "dirty"):
            assert after[field] == before[field], field

    def layout_transition(self):
        w = self.window
        for width, rail_width in ((1149, 52), (1150, 72)):
            w.resize(width, 780)
            QTest.qWait(45)
            assert w.width() == width and w.rail.width() == rail_width
            self.hidden_inspector()

    def hidden_inspector(self):
        sim, w = self.sim, self.window
        visible = self.snapshot()
        click(w.inspector_button)
        assert not sim.panel.isVisible() and not sim.delta.isVisible()
        hidden = self.snapshot()
        modal_run(self.command, self.command_row("compare libraries", sim.delta, present=False))
        modal_run(self.command, self.command_row("browse features and tools", w.cam_button))
        self.unchanged(hidden)
        click(w.inspector_button)
        assert sim.panel.isVisible()
        self.unchanged(visible)

    def bottom(self):
        sim, w = self.sim, self.window
        studies = self.bottom_setup()
        self.layout_transition()
        for width, height in ((1024, 680), (1440, 900)):
            w.resize(width, height)
            QTest.qWait(60)
            assert (w.width(), w.height()) == (width, height)
            assert sim.panel.isVisible()
            before = self.snapshot()
            assert before["opening"] == 1 and before["opening_frame"] == (1, 0.72)
            self.capture(w, "bottom-openings-before")
            browse = (FeatureBrowser, lambda d: self.bottom_browser(d, before))
            if width == 1024:
                modal_run(lambda: click(sim.explore), browse)
            else:
                modal_run(self.command,
                          self.command_row("browse features and tools", w.cam_button, activate=True), browse)
            origin = focus_name(W.QApplication.focusWidget())
            self.unchanged(before)

            pair = (Comparison, lambda d: self.bottom_pair(d, studies[A], studies[B], before))
            with track_worker() as trace:
                self.chooser([self.paths[B]], self.command,
                             self.command_row("compare libraries", sim.delta, activate=True), pair)
                assert trace.counts() == (1, 1, 1)
            assert sim.delta.hasFocus(), focus_name(W.QApplication.focusWidget())
            comparison_origin = focus_name(W.QApplication.focusWidget())
            self.unchanged(before)

            with track_worker() as trace:
                self.chooser([self.paths[B], self.paths[THIRD]], self.compare_click,
                             (LibraryOverview, lambda d: self.bottom_overview(d, studies, before)))
                assert trace.reads == [self.paths[B], self.paths[THIRD]]
                assert trace.counts() == (2, 2, 2)
            self.unchanged(before)
            self.capture(w, "bottom-openings-after")

            for query, control in (("compare libraries", sim.delta),
                                   ("browse features and tools", w.cam_button)):
                assert control.isEnabled()
                control.setEnabled(False)
                try:
                    modal_run(self.command, self.command_row(query, control, present=False))
                finally:
                    control.setEnabled(True)
            self.hidden_inspector()
            self.unchanged(before)
            print(f"CAM offscreen {width} × {height}, browser return focus {origin}, "
                  f"comparison return focus {comparison_origin}", flush=True)

        self.switch_to_b(studies)
        self.matched_opening(2)
        before = self.snapshot()
        self.chooser([self.paths[A]], self.compare_click,
                     (Comparison, lambda d: self.bottom_pair(d, studies[B], studies[A], before)))
        self.unchanged(before)
        self.selected_browse(studies)

    def run(self):
        self.window.resize(1024, 680)
        self.window.show()
        self.window.activateWindow()
        wait(self.window.isActiveWindow)
        self.sim.memory.read()
        self.sim.memory.remember(self.paths[A], FILES[A][0])
        try:
            self.other_parts()
            self.bottom()
        finally:
            self.window.hide()
            self.window.recovery.release()
            self.app.processEvents()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("parts", type=Path)
    parser.add_argument("libraries", type=Path)
    parser.add_argument("--views", type=Path)
    args = parser.parse_args()
    paths = {name: (args.parts / f"{name}.STEP").resolve(strict=True) for name in PARTS}
    paths.update({name: (args.libraries / name).resolve(strict=True) for name in FILES})
    pins = {name: PINS[name][0] for name in PARTS}
    pins.update({name: FILES[name][0] for name in FILES})

    def originals():
        for name, path in paths.items():
            assert not path.is_relative_to(ROOT), path
            assert sha256(path.read_bytes()).hexdigest() == pins[name], path.name

    originals()
    if args.views:
        assert not args.views.resolve().is_relative_to(ROOT)
        args.views.mkdir(mode=0o700)
    try:
        with TemporaryDirectory(prefix="qcam-cam-profiles-") as private:
            ProfileCheck(Path(os.environ["QCAM_READER_PYTHON"]), paths,
                         Path(private).resolve(), args.views).run()
    finally:
        originals()
    print("PASS CAM compound scope", flush=True)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions")
    main()

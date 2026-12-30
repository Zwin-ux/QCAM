"""Check pocket comparisons and partial ties on pinned STEP and Fusion originals."""
import argparse
from contextlib import ExitStack
from dataclasses import FrozenInstanceError, replace
from hashlib import sha256
import json
from math import isclose, nextafter, pi
import os
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from qcam_core.cutter_library import load_cutters
from qcam_core.library_delta import PocketBreakdown, compare, compare_many, pocket_breakdown
from qcam_core.setup_project import import_step
from qcam_core.simulation import simulate
from qcam_core.tool_evidence import explain, preview_tie_guids
from tests.public_cutters import FILES


SENSOR, DRAWER, COVER = "MINI-fsenzor-box.STEP", "Voltavox.step", "COVERCHECK_BOTTOM.STEP"
CARBIDE, CATALYST, COPENHAGEN, DENHAC, LANGMUIR, VERK = (
    "Carbide3D.json", "Catalyst.json", "Copenhagen.tools", "Denhac.json", "Langmuir.json", "Verkstaden5.tools")
PINS = {
    SENSOR: "c8b06ef5271166c367d27be13e9c8f93a7ae07707033e4d23bd1ed5997285cb6",
    DRAWER: "eb2ca0dc954416e628931b09fa0285e4f8809c49c0dbc8bc5962b475bee597bf",
    COVER: "2b9b78c100c49496123c06c7da94850c7630f883134e8533d4165c1f7f530c39",
    VERK: "1153ecb12fc4f3fcae837eb7948582a2f760be287fcdcc0060a4fa9af8a3cdbf",
    **{name: fields[0] for name, fields in FILES.items()},
}
SIZES = ((1024, 680), (1440, 900))
# Rectangular sections measured on the original models, both with sharp corners.
FOOTPRINT = {SENSOR: (6.25, 2.25, 10.0), DRAWER: (99.25, 96.5, 15.5)}
ROWS = {
    SENSOR: {CARBIDE: (9, 1.5875, 6.35), DENHAC: (25, 1.5875, 6.35), VERK: (105, 2.0, 15.0),
             COPENHAGEN: None, CATALYST: None},
    DRAWER: {COPENHAGEN: (1, 4.0, 17.0), LANGMUIR: (3, 6.35, 19.05), VERK: (35, 3.175, 17.0)},
}
DELTA_PINS = {
    (SENSOR, CARBIDE, VERK): (-51.328125, 5.149801950, -46.178323050),
    (SENSOR, VERK, CARBIDE): (51.328125, -5.149801950, 46.178323050),
    (SENSOR, COPENHAGEN, CARBIDE): (None, None, -85.862603485),
    (SENSOR, COPENHAGEN, CATALYST): (None, None, 0),
    (SENSOR, CARBIDE, DENHAC): (0, 0, 0),
    (DRAWER, COPENHAGEN, LANGMUIR): (0, 80.904624147, 80.904624147),
    (DRAWER, COPENHAGEN, VERK): (0, -19.689785571, -19.689785571),
}
BREAKDOWN_FIELDS = ("depth_mm3", "corners_mm3", "reach_mm", "depth_gap_mm", "radius_mm")
CAPTIONS = ("Below modeled depth", "Corners in modeled layers", "Modeled depth",
            "Depth gap", "Modeled corner radius")
SENSOR_PARTIAL_TIES = (65, 71, 77, 91, 97, 105)
COVER_FULL_TIES = (1, 3, 4, 8, 12)
SHORTER_DISK = 104  # Same diameter as 105, but distinctly less modeled volume.
CORNER_EXCLUSION = "Sharp corners remain"
SHORT_EXCLUSION = CORNER_EXCLUSION + " · Flute limits depth to 6 mm"


def original_paths(floors, fixtures, folder):
    paths = {SENSOR: floors / SENSOR, COVER: floors / COVER,
             DRAWER: fixtures / DRAWER, VERK: fixtures / VERK}
    paths.update({name: folder / name for name in FILES})
    return {name: path.resolve(strict=True) for name, path in paths.items()}


def verify_originals(paths):
    for name, path in paths.items():
        assert not path.is_relative_to(ROOT), name
        assert sha256(path.read_bytes()).hexdigest() == PINS[name], name


def near(observed, expected):
    if expected is None:
        assert observed is None, observed
    else:
        assert type(observed) in (int, float), (observed, expected)
        assert isclose(observed, expected, abs_tol=1e-7, rel_tol=0), (observed, expected)


def section(model, dimensions):
    length, width, depth = FOOTPRINT[model]
    if dimensions is None:
        return None, length * width * depth
    _, diameter, flute = dimensions
    radius = diameter / 2
    reached = min(flute, depth)
    gap = depth - reached
    slab = length * width * gap
    wedge = radius**2 - pi * radius**2 / 4
    corners = 4 * wedge * reached
    return (slab, corners, reached, gap, radius), slab + corners


def from_export(path):
    if path.name == COPENHAGEN:
        with ZipFile(path) as archive:
            blob = archive.read("tools.json")
    else:
        blob = path.read_bytes()
    return json.loads(blob)["data"]


def raw_dimensions(record):
    assert record["type"] == "flat end mill"
    scale = {"millimeters": 1, "inches": 25.4}[record["unit"]]
    geometry = record["geometry"]
    return geometry["DC"] * scale, geometry["LCF"] * scale


def expected_pair(model, a, b):
    sides = [section(model, ROWS[model][name]) for name in (a, b)]
    ((first, a_total), (second, b_total)) = sides
    deltas = (None, None) if first is None or second is None else tuple(
        second[i] - first[i] for i in range(2))
    return (first, second), (a_total, b_total), deltas


def check_schema(result):
    assert set(result) == {"sources_sha256", "length_unit", "volume_unit", "unclassified_faces",
                           "counts", "features", "scope"}
    assert set(result["sources_sha256"]) == {"part", "geometry", "library", "against"}
    assert (result["length_unit"], result["volume_unit"]) == ("mm", "mm3")
    for row in result["features"]:
        assert set(row) == {"feature", "feature_key", "kind", "nominal_mm3", "library", "against",
                            "changes", "remaining_delta_mm3"}
        for side in ("library", "against"):
            assert set(row[side]) == {"status", "remaining_mm3", "reason", "tool_guid", "row",
                                     "diameter_mm", "flute_mm", "ties", "holder_available", "holder_issue"}


def check_preview_bindings(paths, studies):
    from qcam_core import tool_evidence

    # Substitute only the in-memory reference. Copenhagen row 3 has the same
    # volume as the winner. Langmuir row 1 has less reach and a different holder name.
    for name, alternate in ((COPENHAGEN, 3), (LANGMUIR, 1)):
        study = studies[DRAWER, name]
        choice, = study.choices
        rows = study.library.rows
        other = rows[alternate - 1]
        wrong = replace(choice, preview=other)
        if name == COPENHAGEN:
            assert wrong.residual == choice.residual and other.guid > choice.preview.guid
        else:
            assert wrong.residual > choice.residual and other.holder_name != choice.preview.holder_name
        fresh = load_cutters(paths[name], expected_sha256=PINS[name])
        again = fresh.rows[choice.preview.row - 1]
        assert again == choice.preview and again is not choice.preview
        for stale in (wrong, replace(choice, preview=again),
                      replace(choice, preview=None, preview_ties=0, preview_candidates=0),
                      replace(choice, preview_ties=True), replace(choice, preview_candidates=False)):
            for check in (lambda: preview_tie_guids(stale, rows),
                          lambda: explain(replace(study, choices=(stale,)))):
                try:
                    check()
                except ValueError:
                    continue
                raise AssertionError(f"Accepted stale preview for {name} row {stale.preview.row}")
        with patch.object(tool_evidence, "_preview", wraps=tool_evidence._preview) as rank:
            proof, = explain(study)["features"]
            assert rank.call_count == 1
        assert proof["preview_guid"] == proof["holder"]["guid"] == choice.preview.guid
        assert proof["holder"]["segments_mm"] == [list(segment) for segment in choice.preview.segments]


def check_pure(paths, reader):
    studies = {}
    exports = {name: from_export(paths[name]) for name in (*FILES, VERK)}
    libraries = {name: load_cutters(paths[name]) for name in exports}
    for model in (SENSOR, DRAWER, COVER):
        body = import_step(paths[model], reader, Event())
        assert body.key == "step:" + PINS[model] and body.raw == paths[model].read_bytes()
        names = ROWS[model] if model in ROWS else (CARBIDE, COPENHAGEN)
        for name in names:
            studies[model, name] = study = simulate(body, libraries[name])
            assert study.library.sha256 == PINS[name] and study.geometry == body.index.geometry_digest
            if model == COVER:
                continue
            choice = study.choices[0]
            assert choice.pocket and choice.hole.key == "feature:0"
            assert choice.hole.faces[0] == {SENSOR: 132, DRAWER: 4}[model]
            for observed, expected in zip((choice.hole.length, choice.hole.width, choice.hole.depth),
                                          FOOTPRINT[model], strict=True):
                near(observed, expected)
            near(choice.hole.radius, 0)
            dimensions = ROWS[model][name]
            assert choice.tool is None and choice.partial == (dimensions is not None)
            if dimensions is None:
                assert choice.disk is None
            else:
                number, diameter, flute = dimensions
                record = exports[name][number - 1]
                assert choice.disk.row == number and choice.disk.guid == record["guid"].lower()
                for observed, expected in zip(raw_dimensions(record), (diameter, flute), strict=True):
                    near(observed, expected)

    for (model, a_name, b_name), literals in DELTA_PINS.items():
        a, b = (studies[model, name] for name in (a_name, b_name))
        before = compare(a, b)
        check_schema(before)
        assert compare_many(a, (b, a)) == (before, compare(a, a))
        split = pocket_breakdown(a, b, 0)
        (first, second), totals, deltas = expected_pair(model, a_name, b_name)
        assert isinstance(split, PocketBreakdown)
        row = before["features"][0]
        assert (row["feature"], row["feature_key"], row["kind"]) == (1, "feature:0", "Pocket")
        for envelope, expected, total, pinned, choice, side in zip(
                (split.a, split.b), (first, second), (split.a_remaining_mm3, split.b_remaining_mm3),
                totals, (a.choices[0], b.choices[0]), ("library", "against"), strict=True):
            assert envelope == choice.pocket_residual and total == choice.residual
            assert row[side]["status"] == ("unresolved" if expected is None else "partial")
            assert total == row[side]["remaining_mm3"]
            near(total, pinned)
            if expected is None:
                assert envelope is None
            else:
                for field, value in zip(BREAKDOWN_FIELDS, expected, strict=True):
                    near(getattr(envelope, field), value)
                assert envelope.depth_mm3 >= 0 and envelope.corners_mm3 >= 0
                near(envelope.depth_mm3 + envelope.corners_mm3, total)
        values = split.depth_delta_mm3, split.corners_delta_mm3, row["remaining_delta_mm3"]
        for actual, calculated, pinned in zip(values, (*deltas, totals[1] - totals[0]), literals, strict=True):
            near(actual, calculated)
            near(actual, pinned)
            if pinned == 0:
                assert actual == 0
        if all(delta is not None for delta in deltas):
            near(values[0] + values[1], values[2])
        assert compare(a, b) == before

    a, b = studies[SENSOR, CARBIDE], studies[SENSOR, VERK]
    split = pocket_breakdown(a, b, 0)
    try:
        split.depth_delta_mm3 = 0
    except FrozenInstanceError:
        pass
    else:
        raise AssertionError("Pocket comparison must be frozen")
    assert compare(a, b)["counts"]["library"] == dict(full=2, partial=1, unresolved=1, unsupported=4)
    assert compare(a, b)["counts"]["against"] == dict(full=3, partial=1, unresolved=0, unsupported=4)
    # Rank the eligible original flat rows using the independent section arithmetic.
    # Read the raw Fusion DC/LCF values to verify each modeled input to the rank.
    contenders = []
    for tool in b.library.eligible:
        record = exports[VERK][tool.row - 1]
        diameter, flute = raw_dimensions(record)
        guid = record["guid"].lower()
        near(tool.diameter, diameter)
        near(tool.flute, flute)
        assert tool.guid == guid
        if diameter <= FOOTPRINT[SENSOR][1]:
            _, remainder = section(SENSOR, (tool.row, diameter, flute))
            contenders.append((remainder, guid, tool.row))
    smallest_remainder = min(entry[0] for entry in contenders)
    winners = sorted(entry for entry in contenders if entry[0] == smallest_remainder)
    assert tuple(sorted(row for _, _, row in winners)) == SENSOR_PARTIAL_TIES
    assert next(value for value, _, row in contenders if row == SHORTER_DISK) > smallest_remainder
    b_choice = b.choices[0]
    assert (b_choice.disk.row, b_choice.preview_ties, b_choice.preview_candidates) == (
        winners[0][2], len(winners), len(contenders)) == (105, 6, 17)
    assert b_choice.disk.guid == winners[0][1]
    assert preview_tie_guids(b_choice, b.library.rows) == tuple(guid for _, guid, _ in winners)
    assert preview_tie_guids(b_choice, b.library.rows[::-1]) == tuple(guid for _, guid, _ in winners)
    assert preview_tie_guids(a.choices[0], a.library.rows) == (exports[CARBIDE][8]["guid"].lower(),)
    assert compare(a, b)["features"][0]["against"]["ties"] == 6
    proof = explain(b)["features"][0]
    assert (proof["status"], proof["row"], proof["ties"], proof["preview_guid"]) == (
        "partial", 105, 6, winners[0][1])
    assert proof["selected_guid"] is None and proof["tie_guids"] == []
    assert "preview_tie_guids" not in proof
    for row in SENSOR_PARTIAL_TIES:
        record = proof["rows"][row - 1]
        assert (record["row"], record["reason"], record["eligible"]) == (row, CORNER_EXCLUSION, False)
    assert proof["rows"][SHORTER_DISK - 1]["reason"] == SHORT_EXCLUSION

    unknown = studies[SENSOR, COPENHAGEN]
    assert unknown.choices[0].disk is None
    assert preview_tie_guids(unknown.choices[0], unknown.library.rows) == ()

    cover_a, cover_b = (studies[COVER, name] for name in (CARBIDE, COPENHAGEN))
    full = cover_b.choices[0]
    full_guids = sorted(exports[COPENHAGEN][row - 1]["guid"].lower() for row in COVER_FULL_TIES)
    assert (full.tool.row, full.tool.guid, full.ties) == (1, full_guids[0], len(full_guids))
    assert preview_tie_guids(full, cover_b.library.rows) == ()
    assert preview_tie_guids(cover_b.choices[2], cover_b.library.rows) == ()
    assert explain(cover_b)["features"][0]["tie_guids"] == full_guids
    for index, kind in enumerate(("Blind hole", "Through hole", "Bore segment")):
        assert cover_a.choices[index].hole.kind == kind and pocket_breakdown(cover_a, cover_b, index) is None
    assert pocket_breakdown(a, b, 2) is None
    assert compare(cover_a, cover_b)["features"][2]["remaining_delta_mm3"] is None

    check_preview_bindings(paths, studies)
    b_first = b.choices[0]
    x, y, z = b_first.hole.center
    bad_holes = (replace(b_first.hole, key=b.choices[1].hole.key),
                 replace(b_first.hole, faces=b_first.hole.faces[::-1]),
                 replace(b_first.hole, center=(nextafter(x, float("inf")), y, z)))
    bad_studies = (cover_b, replace(b, geometry=cover_b.geometry),
                   replace(b, other_faces=b.other_faces + 1),
                   replace(b, choices=b.choices[:-1]), replace(b, choices=b.choices[::-1]),
                   *(replace(b, choices=(replace(b_first, hole=hole), *b.choices[1:]))
                     for hole in bad_holes))
    invalid = [(b, index) for index in (-1, len(b.choices), True, False, 0.0, "0")]
    invalid.extend((bad, 0) for bad in bad_studies)
    for candidate, index in invalid:
        try:
            pocket_breakdown(a, candidate, index)
        except ValueError:
            pass
        else:
            raise AssertionError(f"Accepted invalid index or study for opening {index!r}")
    return studies


def check_native(reader, paths, studies, private, views):
    from PySide6.QtTest import QTest
    from qcam_core import part, setup_project
    from qcam_native import library_delta as ui, simulation as native_simulation
    from qcam_native.cutter_panel import CutterDialog
    from qcam_native.qt_compat import Qt, QtCore as C, QtWidgets as W
    from tests.public_cam_profiles import BOTTOM, check_label, no_compound, pair_row, pointer_tree
    from tests.public_first_use import connect_library, resize, send_drop, visible
    from tests.public_floors import click, wait
    from tests.public_library_set import WorkspaceCheck, escape_dialog, filter_rows, modal_run, track_worker

    def text_of(delta):
        return f"{delta:+.3f} mm³" if delta else "0 mm³"

    def inert(widget):
        assert widget.focusPolicy() == Qt.NoFocus and not widget.hasFocus()

    def check_value(field, expected, unit, *, delta=False):
        visible(field)
        inert(field)
        assert field.textFormat() == Qt.PlainText
        text = field.text().replace("−", "-")
        if expected is None:
            assert text == "Unassessed", text
            return
        assert text.endswith(" " + unit), text
        number = text.removesuffix(" " + unit).replace(",", "")
        if not expected:
            assert number == "0", text
        elif delta:
            assert number[0] == ("+" if expected > 0 else "-"), text
        assert isclose(float(number), expected, abs_tol=0.000500001, rel_tol=0), (text, expected)
        assert field.fontMetrics().horizontalAdvance(field.text()) <= field.contentsRect().width(), text

    def hidden_panel(dialog):
        panel = dialog.pocket
        assert not panel.isVisible() and not panel.accessibleDescription()
        assert all(not field.text() and not field.accessibleDescription()
                   for field in panel.findChildren(W.QLabel) if ", " in field.accessibleName())

    def pocket_panel(dialog, model, a_name, b_name):
        (a, b), _, (depth, corners) = expected_pair(model, a_name, b_name)
        panel = dialog.pocket
        assert panel.accessibleName() == "Pocket material remaining"
        inert(panel)
        if a is b is None:
            hidden_panel(dialog)
            return
        visible(panel)
        assert "nominal" in panel.accessibleDescription().casefold()
        labels = panel.findChildren(W.QLabel)
        for caption in ("Pocket material remaining", *CAPTIONS, "A", "B", "B minus A"):
            fields = [label for label in labels if label.text() == caption]
            assert len(fields) == 1, caption
            visible(fields[0])
            inert(fields[0])
        for i, caption in enumerate(CAPTIONS):
            values = {"A": None if a is None else a[i], "B": None if b is None else b[i]}
            if i < 2:
                values["B minus A"] = (depth, corners)[i]
            for side, value in values.items():
                field, = [label for label in labels if label.accessibleName() == f"{caption}, {side}"]
                check_value(field, value, "mm³" if i < 2 else "mm", delta=side == "B minus A")

    def overview_label(dialog, model, a_name, b_name, *, stale=False):
        field = dialog.pocket_summary
        assert field.accessibleName() == "Selected pocket tradeoff"
        assert isinstance(field, W.QLabel) and field.textFormat() == Qt.PlainText
        inert(field)
        _, _, (depth, corners) = expected_pair(model, a_name, b_name)
        if stale or not (depth and corners) or depth * corners >= 0:
            assert not field.isVisible() and not field.text() and not field.accessibleDescription()
            return
        visible(field)
        text = field.text().replace("−", "-")
        assert ("B minus A" in text and f"{CAPTIONS[0]} {text_of(depth)}" in text
                and f"{CAPTIONS[1]} {text_of(corners)}" in text), text

    def tab_to(dialog, target):
        for _ in dialog.findChildren(W.QWidget):
            if target.hasFocus():
                break
            focused = dialog.focusWidget()
            assert focused is not None
            QTest.keyClick(focused, Qt.Key_Tab)
        assert target.hasFocus(), target.accessibleName()

    def preview_rows(dialog):
        return tuple(row + 1 for row in range(dialog.table.rowCount())
                     if dialog.table.item(row, 3).text().startswith("Partial tie ·"))

    def browsed_record(dialog, row, reason):
        table = dialog.table
        tool = dialog.cutters[row - 1]
        entry = table.item(row - 1, 0)
        status = table.item(row - 1, 3)
        assert tool.row == row and table.currentRow() == row - 1
        assert table.viewport().rect().contains(table.visualItemRect(entry).center())
        assert entry.data(Qt.UserRole) == tool.guid and tool.guid in entry.toolTip()
        assert reason in status.text() and reason in status.toolTip()
        visible(dialog.detail)
        detail = dialog.detail.toPlainText()
        assert dialog.detail.isReadOnly() and detail.startswith(f"Row {row} · {tool.label}\n")
        assert f"Fusion ID   {tool.guid}\n" in detail and status.text() in detail
        assert "Embedded holder   Unavailable" in detail and "No holder declared." in detail
        assert not dialog.profile.isVisible()

    for value, sign, direction in ((nextafter(.0005, 0), "+", "more"), (-1e-12, "-", "less")):
        rendered = ui._component_delta(value).replace("−", "-")
        assert "<0.001 mm³" in rendered and (sign in rendered or direction in rendered), rendered
    assert ui._component_delta(0.0) == "0 mm³" and ui._component_delta(None) == "Unassessed"

    class PocketCheck(WorkspaceCheck):
        def snapshot(self):
            snapshot = super().snapshot()
            recess = self.sim.recess
            snapshot["recess"] = recess.camera_pose(), recess.index, recess.fraction
            snapshot["source_receipt"] = self.sim.source.regions
            snapshot["review_path"] = self.window.path
            return snapshot

        def compare_set(self, names, handler, *, keyboard=False, overview=False):
            # Activate the top-level offscreen window before entry. Each
            # return assertion observes focus before the next activation.
            self.window.activateWindow()
            QTest.qWait(40)
            before = self.snapshot()
            trigger = self.command if keyboard else self.compare_click
            steps = (self.search(activate=True),) if keyboard else ()
            expected = ((ui.LibraryOverview, handler) if overview else self.pair(handler))
            selections = [self.paths[name] for name in names]
            with ExitStack() as stack:
                trace = stack.enter_context(track_worker())
                imports = stack.enter_context(patch.object(part, "read_part", wraps=part.read_part))
                opens = stack.enter_context(patch.object(setup_project, "load", wraps=setup_project.load))
                step_reads = stack.enter_context(patch.object(
                    setup_project, "import_step", wraps=setup_project.import_step))
                active_rank = stack.enter_context(patch.object(
                    native_simulation, "simulate", wraps=native_simulation.simulate))
                active_read = stack.enter_context(patch.object(
                    native_simulation, "load_cutters", wraps=load_cutters))

                def prepared(dialog):
                    assert trace.reads == selections
                    assert [library.sha256 for _, _, library in trace.ranks] == [PINS[n] for n in names]
                    assert len(trace.comparisons) == len(names)
                    calls = trace.counts()
                    expected[1](dialog)
                    assert trace.counts() == calls, "Interacting with prepared studies started new work"

                self.chooser(selections, trigger, *steps, (expected[0], prepared))
                for spy in (imports, opens, step_reads, active_rank, active_read):
                    spy.assert_not_called()
            assert self.sim.delta.hasFocus(), "Comparison dismissal did not restore the initiating control"
            self.unchanged(before)

        def first_use(self):
            w, sim = self.window, self.sim
            resize(w, *SIZES[0])
            assert sim.library is sim.study is None
            connect_library(w, self.paths[CARBIDE])
            send_drop(w, [C.QUrl.fromLocalFile(str(self.paths[SENSOR]))], accepted=True)
            wait(lambda: not w.job)
            assert self.window.cam_button.isChecked() and sim.active
            assert sim.source is w.doc.primary and sim.study == studies[SENSOR, CARBIDE]
            assert sim.recess.isVisible() and sim.current() == 0
            assert sim.slider.value() == 0 and not sim.timer.isActive()
            sim.memory.remember(self.paths[CARBIDE], PINS[CARBIDE])

        def select_pocket(self):
            sim = self.sim
            sim.pause()
            sim.jump(0)
            sim.show_scene(3)
            assert sim.recess.isVisible()
            sim.slider.setValue(720)
            assert sim.current() == sim.recess.index == 0 and sim.slider.value() == 720
            near(sim.recess.fraction, .72)

        def check_pair(self, dialog, model, a_name, b_name, number=1):
            result = compare(studies[model, a_name], studies[model, b_name])
            assert dialog.rows == result["features"]
            assert dialog.width() <= self.window.width() and dialog.height() <= self.window.height()
            assert not dialog.tree.horizontalScrollBar().isVisible()
            if number:
                pair_row(dialog, result, number)
                visible(dialog.inspect_a)
                visible(dialog.inspect_b)
                visible(dialog.focus)
                assert dialog.tree.viewport().rect().intersects(dialog.tree.visualItemRect(dialog.tree.currentItem()))
            if model == COVER:
                check_label(dialog, BOTTOM, number)
            else:
                no_compound(dialog)
            if model != COVER and number == 1:
                pocket_panel(dialog, model, a_name, b_name)
            else:
                hidden_panel(dialog)

        def inspect_cutter(self, pair, button, check, *, keyboard=False):
            current = pair.tree.currentItem()
            before = pair.selected_index(), pair.filter.currentIndex(), tuple(d.text() for d in pair.details)
            destroyed = []

            def examine(dialog):
                dialog.destroyed.connect(lambda: destroyed.append(True))
                assert dialog.parentWidget() is pair and dialog.table.hasFocus()
                visible(dialog.table)
                visible(dialog.summary)
                check(dialog)

            if keyboard:
                tab_to(pair, button)
                trigger = lambda: QTest.keyClick(button, Qt.Key_Space)
            else:
                trigger = lambda: click(button)
            modal_run(trigger, (CutterDialog, examine))
            C.QCoreApplication.sendPostedEvents(None, C.QEvent.DeferredDelete)
            assert destroyed == [True], "The cutter comparison child was retained"
            assert W.QApplication.activeModalWidget() is pair and pair.isActiveWindow()
            assert button.hasFocus() and pair.tree.currentItem() is current
            assert (pair.selected_index(), pair.filter.currentIndex(), tuple(d.text() for d in pair.details)) == before

        def inspect_cutters(self, pair, names):
            first, second = (studies[SENSOR, name].library for name in names)

            def unique(dialog):
                assert dialog.selected is None and dialog.preview == first.rows[8]
                assert "Partial coverage" in dialog.summary.text()
                assert "tied for preview volume" not in dialog.summary.text() and not preview_rows(dialog)
                escape_dialog(dialog)

            def check_tie(dialog):
                assigned = second.rows[104]
                assert dialog.selected is None and dialog.preview == assigned
                summary = dialog.summary.text()
                assert "Partial coverage" in summary and "6 tied for preview volume" in summary
                assert assigned.guid in summary
                assert "Assigned row 105 · Also tied rows 65, 71, 77, 91, 97" in summary
                rank, = [field for field in dialog.findChildren(W.QLabel)
                         if "modeled local volume" in field.text().casefold()]
                visible(rank)
                assert "largest" in rank.text().casefold() and "lowest" in rank.text().casefold()
                assert "Fusion ID" in rank.text()
                assert dialog.table.accessibleName() == "Fusion library comparison"
                assert preview_rows(dialog) == SENSOR_PARTIAL_TIES[:-1]
                assert dialog.table.item(104, 3).text().startswith("Partial · Assigned ·")
                for row in SENSOR_PARTIAL_TIES:
                    assert CORNER_EXCLUSION in dialog.table.item(row - 1, 3).text()
                browsed_record(dialog, 105, CORNER_EXCLUSION)
                return summary

            def browse(dialog):
                summary = check_tie(dialog)
                self.capture(dialog, "sensor-partial-tie-assigned-row-105")

                table = dialog.table
                item = table.item(64, 0)
                table.scrollToItem(item, W.QAbstractItemView.PositionAtCenter)
                point = table.visualItemRect(item).center()
                assert table.viewport().rect().contains(point)
                QTest.mouseClick(table.viewport(), Qt.LeftButton, pos=point)
                browsed_record(dialog, 65, CORNER_EXCLUSION)
                assert dialog.summary.text() == summary and dialog.preview.row == 105
                self.capture(dialog, "sensor-partial-tie-browsed-row-65")

                QTest.keyClick(table, Qt.Key_Up)
                assert table.currentRow() == 63 and 64 not in preview_rows(dialog)
                assert dialog.summary.text() == summary
                escape_dialog(dialog)

            def reopen(dialog):
                check_tie(dialog)
                done, = [button for button in dialog.findChildren(W.QPushButton) if button.text() == "Done"]
                visible(done)
                click(done)

            self.inspect_cutter(pair, pair.inspect_a, unique)
            self.inspect_cutter(pair, pair.inspect_b, browse, keyboard=True)
            self.inspect_cutter(pair, pair.inspect_b, reopen)
            pocket_panel(pair, SENSOR, *names)

        def inspect_unknown(self, dialog, summary):
            assert dialog.selected is dialog.preview is None
            assert summary in dialog.summary.text() and not preview_rows(dialog)
            assert "tied for preview volume" not in dialog.summary.text()
            escape_dialog(dialog)

        def inspect_full(self, dialog):
            assert dialog.selected.row == 1 and dialog.preview is None and dialog.table.currentRow() == 0
            assert "Full coverage" in dialog.summary.text() and "5 tied for top diameter" in dialog.summary.text()
            assert not preview_rows(dialog)
            assert dialog.table.item(0, 3).text() == "Selected"
            assert tuple(row + 1 for row in range(dialog.table.rowCount())
                         if dialog.table.item(row, 3).text().startswith("Tied ·")) == COVER_FULL_TIES[1:]
            escape_dialog(dialog)

        def sensor_pair(self, dialog, detailed):
            model, a_name, b_name = SENSOR, CARBIDE, VERK
            assert dialog.tree.hasFocus()
            self.check_pair(dialog, model, a_name, b_name)
            if detailed:
                self.capture(dialog, "sensor-opposing-pair")
                self.inspect_cutters(dialog, (a_name, b_name))

            # Sorting must keep the selected occurrence. Select the ordinary
            # through hole by its visible row and the pocket with the keyboard.
            tree = dialog.tree
            tree.sortItems(0, Qt.DescendingOrder)
            assert dialog.selected_index() == 0
            pointer_tree(tree, dialog.items[2])
            assert tree.hasFocus()
            self.check_pair(dialog, model, a_name, b_name, 3)
            QTest.keyClick(tree, Qt.Key_End)
            self.check_pair(dialog, model, a_name, b_name)
            assert filter_rows(dialog, "Gained full coverage") == {2}
            self.check_pair(dialog, model, a_name, b_name, 2)
            assert not filter_rows(dialog, "Lost full coverage")
            assert dialog.selected_index() is None
            assert not any(b.isEnabled() for b in (dialog.focus, dialog.inspect_a, dialog.inspect_b))
            assert all(field.text() == "—" for field in dialog.details)
            self.check_pair(dialog, model, a_name, b_name, None)
            filter_rows(dialog, "All features")
            pointer_tree(tree, dialog.items[0])
            self.check_pair(dialog, model, a_name, b_name)

            # Alter only the candidate snapshot delivered to the optional
            # readout. The already prepared comparisons must remain visible.
            valid = ui.pocket_breakdown
            with patch.object(ui, "pocket_breakdown", side_effect=lambda a, b, n: valid(
                    a, replace(b, geometry=studies[COVER, CARBIDE].geometry), n)):
                tree.sortItems(0, Qt.AscendingOrder)
                assert dialog.selected_index() == 0 and dialog.rows[0]["against"]["row"] == 105
                assert "Row 105" in dialog.details[1].text()
                hidden_panel(dialog)
            tree.sortItems(0, Qt.DescendingOrder)
            self.check_pair(dialog, model, a_name, b_name)
            escape_dialog(dialog)

        def sensor_overview(self, dialog):
            w = self.window
            tree = dialog.tree
            assert tree.hasFocus() and dialog.inspect.text() == "Inspect changes"
            assert tree.topLevelItemCount() == 2 and not tree.horizontalScrollBar().isVisible()
            a_name = CARBIDE
            first, second = (tree.topLevelItem(i) for i in (0, 1))
            assert tree.currentItem() is first
            assert first.data(1, Qt.DisplayRole) == 2 and second.data(1, Qt.DisplayRole) == 3
            assert "Opening 1" in dialog.summary.text() and "Row 25" in dialog.summary.text()
            overview_label(dialog, SENSOR, a_name, DENHAC)

            def zero(pair):
                self.check_pair(pair, SENSOR, a_name, DENHAC)
                escape_dialog(pair)

            tab_to(dialog, dialog.inspect)
            modal_run(lambda: QTest.keyClick(dialog.inspect, Qt.Key_Space), self.pair(zero))
            assert tree.hasFocus() and tree.currentItem() is first
            QTest.keyClick(tree, Qt.Key_Down)
            assert tree.currentItem() is second
            assert "Opening 1" in dialog.summary.text() and "Row 105" in dialog.summary.text()
            overview_label(dialog, SENSOR, a_name, VERK)
            self.capture(dialog, "sensor-opposing-overview")
            origin = w.width(), w.height()
            baseline = self.snapshot()
            for width in (1149, 1150, origin[0]):
                resize(w, width, origin[1])
                assert tree.currentItem() is second and self.snapshot() == baseline
                overview_label(dialog, SENSOR, a_name, VERK)
            modal_run(lambda: QTest.keyClick(tree, Qt.Key_Return), self.pair(
                lambda pair: self.sensor_pair(pair, detailed=False)))
            assert tree.hasFocus() and tree.currentItem() is second
            pointer_tree(tree, first)
            overview_label(dialog, SENSOR, a_name, DENHAC)
            pointer_tree(tree, second)
            overview_label(dialog, SENSOR, a_name, VERK)
            escape_dialog(dialog)

        def command_availability(self):
            w, sim = self.window, self.sim
            try:
                sim.delta.setEnabled(False)
                modal_run(self.command, self.search(present=False))
            finally:
                sim.delta.setEnabled(True)
            before = self.snapshot()
            click(w.inspector_button)
            assert not sim.panel.isVisible() and not sim.delta.isVisible()
            original = w.width(), w.height()
            for width in (1149, 1150, original[0]):
                resize(w, width, original[1])
                assert not sim.panel.isVisible() and sim.current() == before["opening"]
                assert sim.slider.value() == before["slider"]
            modal_run(self.command, self.search(present=False))
            click(w.inspector_button)
            self.unchanged(before)

        def simple_pair(self, dialog, model, a_name, b_name, capture=None):
            self.check_pair(dialog, model, a_name, b_name)
            if capture:
                self.capture(dialog, capture)
            if model == SENSOR and a_name == COPENHAGEN and b_name == CARBIDE:
                self.inspect_cutter(dialog, dialog.inspect_a, lambda cutter: self.inspect_unknown(cutter, "No coverage"))
            escape_dialog(dialog)

        def no_tradeoff(self, dialog, model, a_name, names):
            for row, b_name in enumerate(names):
                item = dialog.tree.topLevelItem(row)
                pointer_tree(dialog.tree, item)
                assert dialog.tree.currentItem() is item
                overview_label(dialog, model, a_name, b_name)
                modal_run(lambda: click(dialog.inspect), self.pair(
                    lambda pair: self.simple_pair(pair, model, a_name, b_name,
                                                  "sensor-unassessed-side" if b_name == CARBIDE else None)))
                assert dialog.tree.hasFocus() and dialog.tree.currentItem() is item
            escape_dialog(dialog)

        def stale(self, *, overview=False, switch=False):
            w, sim = self.window, self.sim
            w.activateWindow()
            QTest.qWait(40)
            before = self.snapshot()
            with ExitStack() as scope:
                def stale_detail(dialog):
                    if overview:
                        pointer_tree(dialog.tree, dialog.tree.topLevelItem(1))
                        overview_label(dialog, SENSOR, CARBIDE, VERK)
                    else:
                        self.check_pair(dialog, SENSOR, CARBIDE, VERK)
                    scope.enter_context(patch.object(w, "ticket", w.ticket + 1))
                    if overview:
                        pointer_tree(dialog.tree, dialog.tree.topLevelItem(0))
                        pointer_tree(dialog.tree, dialog.tree.topLevelItem(1))
                        overview_label(dialog, SENSOR, CARBIDE, VERK, stale=True)
                        modal_run(lambda: click(dialog.inspect))
                    else:
                        dialog.tree.sortItems(0, Qt.DescendingOrder)
                        hidden_panel(dialog)
                        filter_rows(dialog, "Less material left")
                        hidden_panel(dialog)
                        modal_run(lambda: click(dialog.inspect_a))
                        modal_run(lambda: click(dialog.inspect_b))
                        click(dialog.change if switch else dialog.focus)

                names = (DENHAC, VERK) if overview else (VERK,)
                kind = ui.LibraryOverview if overview else ui.Comparison
                self.chooser([self.paths[name] for name in names], self.compare_click, (kind, stale_detail))
                assert sim.study is not None and id(sim.study) == before["study"]
            self.unchanged(before)

        def run(self):
            w = self.window
            w.show()
            w.activateWindow()
            try:
                self.first_use()
                self.select_pocket()
                for width, height in SIZES:
                    resize(w, width, height)
                    before = self.snapshot()
                    self.capture(w, "sensor-before")
                    self.compare_set((VERK,), lambda d: self.sensor_pair(d, detailed=True))
                    self.compare_set((DENHAC, VERK), self.sensor_overview, keyboard=True, overview=True)
                    self.capture(w, "sensor-after")
                    self.command_availability()
                    self.unchanged(before)
                self.stale()
                self.stale(switch=True)
                self.stale(overview=True)

                self.load(SENSOR, VERK)
                self.select_pocket()
                for width, height in SIZES:
                    resize(w, width, height)
                    self.compare_set((CARBIDE,), lambda pair: self.simple_pair(
                        pair, SENSOR, VERK, CARBIDE, "sensor-reversed-pair"), keyboard=True)

                for model, names in ((SENSOR, (CARBIDE, CATALYST)), (DRAWER, (LANGMUIR, VERK))):
                    self.load(model, COPENHAGEN)
                    self.select_pocket()
                    for width, height in SIZES:
                        resize(w, width, height)
                        self.compare_set(names, lambda dialog: self.no_tradeoff(
                            dialog, model, COPENHAGEN, names), overview=True)

                self.load(COVER, CARBIDE)

                def check_cover(pair):
                    for number in (1, 3):
                        pointer_tree(pair.tree, pair.items[number - 1])
                        self.check_pair(pair, COVER, CARBIDE, COPENHAGEN, number)
                        check = self.inspect_full if number == 1 else (
                            lambda cutter: self.inspect_unknown(cutter, "Unassessed geometry"))
                        self.inspect_cutter(pair, pair.inspect_b, check)
                    escape_dialog(pair)

                for width, height in SIZES:
                    resize(w, width, height)
                    self.compare_set((COPENHAGEN,), check_cover)
            finally:
                w.hide()
                w.recovery.release()
                self.app.processEvents()

    PocketCheck(reader, paths, private, views).run()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("floors", "fixtures", "libraries"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--views", type=Path)
    args = parser.parse_args()
    runpy.run_path(str(ROOT / "launch.py"))["verify"]()
    assert os.environ.get("QT_QPA_PLATFORM") == "offscreen", "Use tools/quiet_check.py"
    paths = original_paths(args.floors, args.fixtures, args.libraries)
    verify_originals(paths)
    reader = Path(os.environ["QCAM_READER_PYTHON"])
    if args.views:
        assert not args.views.resolve().is_relative_to(ROOT)
        args.views.mkdir(mode=0o700)
    try:
        studies = check_pure(paths, reader)
        with TemporaryDirectory() as folder:
            check_native(reader, paths, studies, Path(folder).resolve(), args.views)
    finally:
        verify_originals(paths)
    print("PASS CAM pocket comparison", flush=True)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions")
    main()

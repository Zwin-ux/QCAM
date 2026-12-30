"""Verify native plate edits and portable history on two original goBILDA STEP files."""
import argparse
from copy import deepcopy
from dataclasses import replace
import json
import math
import os
from pathlib import Path
import runpy
import sys
from threading import Event
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT / "launch.py"))["verify"]()
sys.path.insert(0, str(ROOT))

from qcam_core import part, plate_edit, plate_faces, plate_history, plate_project, setup_project
from qcam_core.cutter_library import load_cutters
from qcam_core.plate_stock import analyze_stock
from qcam_core.simulation import simulate
from tests.public_cutters import FILES
from tests.public_plate_edit import footprint
from tests.public_stock import PLATES, SPANS


LIBRARY = "Copenhagen.tools"
THICKNESS = 2.5
TOLERANCE = 1e-6
# STEP model coordinates. The long plate extends along Y.
SIDES = {
    "+Y": (1, 1, 4), "-Y": (1, -1, 1),
    "+Z": (2, 1, 5), "-Z": (2, -1, 2),
}


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")


def project_with_header(header, original):
    header = {key: value for key, value in header.items() if key != "header_sha256"}
    header["header_sha256"] = setup_project.digest(canonical(header))
    return canonical(header) + b"\n" + original


def openings(choices):
    return {footprint(c): round(c.hole.diameter, 6) for c in choices}


def bore_removed(diameter):
    return THICKNESS * math.pi * (diameter**2 - 14**2) / 4


class PublicPlateHistory(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.reader = Path(os.environ["QCAM_READER_PYTHON"]).absolute()
        cls.library = cls.load_pinned_library(LIBRARY)
        cls.other = cls.load_pinned_library("Carbide3D.json")
        cls.cases = {}
        for path, pin in zip((args.plate48, args.plate144), reversed(PLATES), strict=True):
            key, length, *_ = pin
            if "step:" + setup_project.digest(path.read_bytes()) != key:
                raise ValueError(f"Use the original {length} mm goBILDA STEP file.")
            body = setup_project.import_step(path, cls.reader, Event())
            study = simulate(body, cls.library)
            beginning = plate_history.History.begin(body, study)
            # Both originals have a 14 mm hole at Y=24 and Z=-21.5.
            large_bore = next(c for c in study.choices
                              if c.hole.kind == "Through hole"
                              and math.isclose(c.hole.diameter, 14, abs_tol=TOLERANCE)
                              and math.isclose(c.hole.center[1], 24, abs_tol=TOLERANCE))
            changes = (
                plate_history.Change("move", "+Y", 2),
                plate_history.Change.bore(large_bore, 15),
                plate_history.Change("move", "+Y", -3),
            )
            timeline = beginning
            for change in changes:
                timeline = timeline.apply(change, cls.reader, Event())
            cls.cases[length] = (path, pin, beginning, timeline)

    @staticmethod
    def load_pinned_library(name):
        path = args.libraries / name
        expected = FILES[name][0]
        if setup_project.digest(path.read_bytes()) != expected:
            raise ValueError(f"Use the original {name} library.")
        library = load_cutters(path)
        if library.sha256 != expected:
            raise ValueError(f"The {name} library changed while reading it.")
        return library

    def assert_measure(self, actual, expected):
        self.assertTrue(math.isclose(actual, expected, rel_tol=0, abs_tol=TOLERANCE),
                        f"Expected {expected}, got {actual}")

    def assert_bounds(self, actual, expected):
        self.assertLessEqual(math.dist(actual, expected), TOLERANCE)

    def assert_study(self, body, study, stock, bounds, volume, count):
        self.assertEqual(body.key, "step:" + setup_project.digest(body.raw))
        self.assertEqual(study.source_key, body.key)
        self.assertEqual(study.geometry, body.index.geometry_digest)
        self.assertEqual(study.library.sha256, FILES[LIBRARY][0])
        self.assertEqual(study, simulate(body, self.library))
        self.assertTrue(stock.available, stock.reason)
        self.assertEqual(stock.axis, 0)
        self.assertEqual(len(study.choices), count)
        self.assert_bounds(body.mesh["bounds"], bounds)
        self.assert_measure(body.mesh["volume"], volume)
        self.assert_measure(stock.target, volume)
        blank = math.prod(bounds[i+3] - bounds[i] for i in range(3))
        self.assert_measure(stock.initial, blank)
        self.assert_measure(stock.initial - stock.covered - stock.unresolved, volume)

    def test_move_each_world_side_on_both_plates(self):
        for length, (path, pin, initial, _) in self.cases.items():
            key, _, small, large, slots = pin
            before = initial.current
            body, study = before.body, before.study
            bounds = (-24, 0, -45.5, -21.5, length, 2.5)
            volume = THICKNESS * (
                length * 48 - math.pi * (small * 2**2 + large * 7**2)
                - sum(n * (4 * math.pi + 4 * span) for n, span in zip(slots, SPANS, strict=True))
            )
            count = small + large + sum(slots)
            self.assertEqual(body.key, key)
            self.assertEqual(study.simulated, count)
            self.assert_measure(before.stock.unresolved, 0)
            self.assert_study(body, study, before.stock, bounds, volume, count)
            surfaces = {side.name: side for side in before.surfaces}
            self.assertEqual(set(surfaces), set(SIDES))
            self.assertEqual(len(before.surfaces), len(SIDES))
            expected_openings = openings(study.choices)
            original_faces = body.mesh["faces"]
            for name, (axis, sign, bound) in SIDES.items():
                with self.subTest(plate=length, side=name):
                    side = surfaces[name]
                    normal = tuple(sign if i == axis else 0 for i in range(3))
                    area = THICKNESS * (48 if axis == 1 else length)
                    face_bounds = list(bounds)
                    face_bounds[axis] = face_bounds[axis+3] = bounds[bound]
                    self.assertEqual((side.axis, side.sign, side.normal), (axis, sign, normal))
                    self.assert_bounds(side.bounds, face_bounds)
                    self.assert_bounds(original_faces[side.index]["bounds"], face_bounds)
                    self.assert_measure(side.area, area)
                    self.assert_measure(side.span, bounds[axis+3] - bounds[axis])
                    self.assert_measure(side.clearance, 6)

                    # Exercise both extending and trimming. Only the selected
                    # plane moves, regardless of its orientation in STEP axes.
                    offset = 2 if sign > 0 else -0.125
                    expected_bounds = list(bounds)
                    expected_bounds[bound] += sign * offset
                    result = plate_faces.move(body, study, name, offset, self.reader, Event())
                    self.assertEqual(result.side, side)
                    self.assertNotEqual(result.child.key, body.key)
                    self.assertNotEqual(result.study.geometry, study.geometry)
                    self.assertFalse(analyze_stock(result.child, study).available)
                    self.assert_study(result.child, result.study,
                                      analyze_stock(result.child, result.study),
                                      expected_bounds, volume + offset * area, count)
                    self.assert_measure(result.delta_mm3, offset * area)
                    self.assert_measure(side.span_after(offset), side.span + offset)
                    self.assertEqual(result.study.simulated, count)
                    self.assertEqual(openings(result.study.choices), expected_openings)
                    self.assertEqual(sorted(result.opening_map), list(range(count)))
                    for original, mapped in zip(study.choices, result.opening_map, strict=True):
                        actual = result.study.choices[mapped]
                        self.assertEqual(footprint(actual), footprint(original))
                        self.assert_measure(actual.hole.depth, THICKNESS)
                        self.assert_measure(actual.hole.diameter, original.hole.diameter)
                    self.assertEqual(len(set(result.affected)), 5)
                    self.assertIn(side.index, result.affected)
                    for face_id in result.affected:
                        affected = original_faces[face_id]
                        self.assertEqual(affected["kind"], "Plane")
                        self.assert_measure(affected["bounds"][bound], bounds[bound])
            self.assertEqual(path.read_bytes(), body.raw)

    def test_touching_preflight_rejects_without_rebuild(self):
        with patch.object(plate_edit, "_rebuild") as rebuild:
            for length, (_, _, history, _) in self.cases.items():
                state = history.current
                for side in state.surfaces:
                    with self.subTest(plate=length, side=side.name):
                        self.assert_measure(side.span_after(-5.75), side.span - 5.75)
                        for trim in (-6, -6.125):
                            with self.assertRaisesRegex(ValueError, "opening"):
                                plate_faces.move(state.body, state.study, side.name,
                                                 trim, self.reader, Event())
                for side, offset in (("+X", 1), ("-X", 1), ("+Y", 0),
                                     ("+Y", True), ("+Y", math.nan), ("+Y", 100_000)):
                    with self.subTest(plate=length, side=side, offset=offset):
                        with self.assertRaises(ValueError):
                            plate_faces.move(state.body, state.study, side, offset,
                                             self.reader, Event())
                stale = self.cases[144 if length == 48 else 48][2].current.study
                with self.assertRaises(ValueError):
                    plate_faces.move(state.body, stale, "+Y", 1, self.reader, Event())
                cancel = Event()
                cancel.set()
                with self.assertRaisesRegex(ValueError, "cancelled"):
                    plate_faces.move(state.body, state.study, "+Y", 1, self.reader, cancel)
            rebuild.assert_not_called()

    def test_timeline_seek_revision_and_branch(self):
        for length, (path, _, initial, timeline) in self.cases.items():
            with self.subTest(plate=length):
                states = timeline.states
                self.assertEqual(timeline.cursor, 3)
                self.assertIs(states[0], initial.current)
                self.assertIs(timeline.current, states[3])
                model_keys = {state.body.key for state in states}
                self.assertEqual(len(model_keys), len(states))
                self.assertEqual(len({state.study.geometry for state in states}), len(states))
                original = states[0].body.mesh["volume"]
                count = len(states[0].study.choices)
                large_bore = ("Through hole", (24., -21.5), (24., -21.5))
                expected_bores = openings(states[0].study.choices)
                self.assertEqual(expected_bores[large_bore], 14)
                for index, (edge, diameter) in enumerate(((0, 14), (2, 14), (2, 15), (-1, 15))):
                    current = states[index]
                    self.assert_study(current.body, current.study, current.stock,
                                      (-24, 0, -45.5, -21.5, length + edge, 2.5),
                                      original + edge * 120 - bore_removed(diameter), count)
                    expected_bores[large_bore] = diameter
                    self.assertEqual(openings(current.study.choices), expected_bores)
                for index in (2, 1, 0, 1, 2, 3, 0, 3):
                    playback = timeline.seek(index)
                    self.assertIs(playback.states, states)
                    self.assertIs(playback.current, states[index])
                for invalid in (-1, 4, False, 1.0, None):
                    with self.assertRaises(ValueError):
                        timeline.seek(invalid)

                undone = timeline.seek(1)
                saved = plate_history.pack(undone)
                revised = undone.revise(2, 15.5, self.reader, Event())
                self.assertEqual(revised.cursor, 2)
                self.assertIs(revised.states[1], states[1])
                self.assertEqual(revised.states[3].change, states[3].change)
                for index, edge in ((2, 2), (3, -1)):
                    current = revised.states[index]
                    self.assertNotIn(current.body.key, model_keys)
                    self.assert_study(current.body, current.study, current.stock,
                                      (-24, 0, -45.5, -21.5, length + edge, 2.5),
                                      original + edge * 120 - bore_removed(15.5), count)
                    self.assertEqual(openings(current.study.choices)[large_bore], 15.5)

                # A -4 mm first move succeeds, but the retained -3 mm
                # third move would now trim past the nearest opening.
                with patch.object(plate_edit, "_rebuild", wraps=plate_edit._rebuild) as rebuild:
                    with self.assertRaisesRegex(ValueError, r"Step 3 .* opening"):
                        undone.revise(1, -4, self.reader, Event())
                    self.assertEqual(rebuild.call_count, 2)
                self.assertIs(undone.current, states[1])
                self.assertIs(undone.seek(3).current, states[3])
                self.assertEqual(plate_history.pack(undone), saved)

                branch = undone.apply(plate_history.Change("move", "-Z", 1), self.reader, Event())
                self.assertEqual((branch.cursor, len(branch.states)), (2, 3))
                self.assertIs(branch.states[1], states[1])
                self.assertNotIn(branch.current.body.key, model_keys)
                self.assert_study(branch.current.body, branch.current.study, branch.current.stock,
                                  (-24, 0, -46.5, -21.5, length + 2, 2.5),
                                  original + 240 + (length + 2) * THICKNESS, count)
                self.assertEqual(openings(branch.current.study.choices),
                                 openings(states[1].study.choices))
                with self.assertRaises(ValueError):
                    branch.seek(3)
                self.assertEqual(plate_history.pack(undone), saved)
                self.assertEqual(path.read_bytes(), initial.original.body.raw)

    def test_project_rebuilds_original_and_redo_states(self):
        for length, (path, _, initial, timeline) in self.cases.items():
            with self.subTest(plate=length):
                with self.assertRaises(ValueError):
                    plate_history.pack(initial)
                undone = timeline.seek(1)
                packed = plate_history.pack(undone)
                encoded, embedded = packed.split(b"\n", 1)
                header = json.loads(encoded)
                self.assertTrue(plate_history.is_history(packed))
                self.assertEqual(embedded, path.read_bytes())
                self.assertEqual(project_with_header(header, embedded), packed)
                self.assertEqual(set(header), {"schema", "rebuild", "source", "original",
                                               "library", "cursor", "steps", "header_sha256"})
                self.assertEqual(header["schema"], "qcam.plate/2")
                self.assertEqual(header["cursor"], 1)
                self.assertEqual(header["library"], FILES[LIBRARY][0])
                self.assertEqual(header["original"], initial.current.receipt())
                self.assertEqual(len(header["steps"]), len(timeline.states) - 1)
                for recipe, state in zip(header["steps"], timeline.states[1:], strict=True):
                    target = state.change.target
                    if isinstance(target, tuple):
                        target = list(target)
                    self.assertEqual(recipe, {"kind": state.change.kind, "target": target,
                                              "value": state.change.value, "result": state.receipt()})

                reopened = plate_history.restore(packed, self.library, self.reader, Event())
                self.assertIsNot(reopened.original.body, initial.original.body)
                self.assertEqual(reopened.cursor, undone.cursor)
                for index in (1, 0, 1, 2, 3, 2, 3):
                    actual = reopened.seek(index).current
                    expected = timeline.states[index]
                    self.assertEqual(actual.body.raw, expected.body.raw)
                    self.assertEqual(actual.receipt(), expected.receipt())
                    self.assertEqual(actual.change, expected.change)
                    self.assertEqual(actual.stock, expected.stock)
                self.assertEqual(plate_history.pack(reopened), packed)

    def test_rejected_projects_stop_before_import(self):
        timeline = self.cases[48][3].seek(1)
        packed = plate_history.pack(timeline)
        encoded, original = packed.split(b"\n", 1)
        header = json.loads(encoded)
        # A changed library identity cannot pass by retaining the same name.
        changed_library = replace(self.other, name=self.library.name)
        cancel = Event()
        cancel.set()
        wrong_change = deepcopy(header)
        wrong_change["steps"][1]["target"] = ["24", -21.5, 0]
        wrong_recipe = deepcopy(header)
        wrong_recipe["steps"][0]["kind"] = "unknown"
        many_steps = {"steps": [header["steps"][0]] * (plate_history.MAX_EDITS + 1)}
        rejects = {
            "changed STEP": encoded + b"\n" + b"?" + original[1:],
            "truncated STEP": packed[:-1],
            "bad checksum": canonical({**header, "header_sha256": "0" * 64}) + b"\n" + original,
            "noncanonical header": b" " + packed,
            "invalid cursor": project_with_header({**header, "cursor": True}, original),
            "invalid bore target": project_with_header(wrong_change, original),
            "unknown operation": project_with_header(wrong_recipe, original),
            "edit limit": project_with_header({**header, **many_steps}, original),
            "oversize project": b"x" * (plate_project.MAX_BYTES + 1),
        }
        with patch.object(part, "read_part") as read_part:
            for name, data in rejects.items():
                with self.subTest(case=name), self.assertRaises(ValueError):
                    plate_history.restore(data, self.library, self.reader, Event())
            for library in (self.other, changed_library):
                with self.assertRaisesRegex(ValueError, "same Fusion library"):
                    plate_history.restore(packed, library, self.reader, Event())
            with self.assertRaisesRegex(ValueError, "cancelled"):
                plate_history.restore(packed, self.library, self.reader, cancel)
            read_part.assert_not_called()
        self.assertEqual(plate_history.pack(timeline), packed)

    def test_resealed_wrong_result_rejects_real_replay(self):
        timeline = self.cases[48][3].seek(1)
        packed = plate_history.pack(timeline)
        encoded, original = packed.split(b"\n", 1)
        header = json.loads(encoded)
        header["steps"][1]["result"]["volume_mm3"] += 1
        tampered = project_with_header(header, original)
        with patch.object(plate_edit, "_rebuild", wraps=plate_edit._rebuild) as rebuild:
            with self.assertRaisesRegex(ValueError, "Rebuilt plate differs at step 2"):
                plate_history.restore(tampered, self.library, self.reader, Event())
            self.assertEqual(rebuild.call_count, 2)
        self.assertEqual(plate_history.pack(timeline), packed)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("plate48", "plate144", "libraries"):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    unittest.main(argv=[sys.argv[0]], verbosity=2)

"""Check mounted placements and exact common volumes without a display or STEP load."""

from importlib import import_module
import json
import math
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import project
from studio import component_fit as fit


_ROBOT = dict(
    kind="flange",
    diameter=120,
    thickness=8,
    bore_diameter=60,
    bolt_circle=94,
    bolt_count=12,
    hole_diameter=6,
)
_PLATE = dict(kind="plate", length=20, width=20, thickness=4)


class FitRequestTests(unittest.TestCase):
    def test_strict_bounded_request_accepts_only_bundled_project_and_spec(self):
        raw = json.dumps({"project": "robot", "spec": _ROBOT}).encode()
        name, admitted = fit.decode(raw)
        self.assertEqual(name, "robot")
        self.assertEqual(admitted, _ROBOT)
        invalid = (
            b"",
            b"[]",
            b"{}",
            b"\xff",
            b" " * (fit.MAX_REQUEST + 1),
            raw + b"{}",
            raw.replace(b'"project": "robot"', b'"project": "../robot"'),
            raw.replace(b'"project": "robot"', b'"project": []'),
            raw.replace(b'"project": "robot"', b'"project": "robot", "project": "field"'),
            raw.replace(b'"thickness": 8', b'"thickness": NaN'),
            raw.replace(b'"thickness": 8', b'"thickness": 1e999'),
            raw.replace(b'"thickness": 8', b'"thickness": 8, "thickness": 4'),
            json.dumps({"project": "robot", "spec": _ROBOT, "path": "model.step"}).encode(),
        )
        for sample in invalid:
            with self.subTest(sample=sample[:100]), self.assertRaises(ValueError):
                fit.decode(sample)

    def test_cli_rejections_return_one_pathless_json_and_leave_profile_empty(self):
        with TemporaryDirectory(prefix="qcam-fit-cli-test-") as scratch:
            for arguments, request in ([], b'{"project":"/example/model.step"}'), (["/example"], b"{}"):
                proc = subprocess.run(
                    [sys.executable, "-IB", fit.__file__, *arguments],
                    cwd=scratch,
                    env={"HOME": scratch, "TMPDIR": scratch},
                    input=request,
                    capture_output=True,
                    timeout=15,
                )
                self.assertEqual(proc.returncode, 1)
                self.assertEqual(proc.stderr, b"")
                self.assertEqual(len(proc.stdout.splitlines()), 1)
                self.assertEqual(set(json.loads(proc.stdout)), {"error"})
                self.assertNotIn(b"/example", proc.stdout)
                self.assertEqual(list(Path(scratch).iterdir()), [])


@unittest.skipUnless(project.has_step(), "The pinned STEP kernel is unavailable")
class FitGeometryTests(unittest.TestCase):
    def assert_vector(self, vector, expected):
        self.assertEqual(len(vector), len(expected))
        for found, wanted in zip(vector, expected):
            self.assertAlmostEqual(found, wanted, places=7)

    def assert_neighbors(self, report, selected, body_count):
        self.assertEqual(report["component"]["solid_number"], selected)
        self.assertEqual(report["component"]["id"], selected - 1)
        records = report["neighbors"]
        self.assertEqual(
            [row["solid_number"] for row in records], [i for i in range(1, body_count + 1) if i != selected]
        )
        for row in records:
            self.assertEqual(row["id"] + 1, row["solid_number"])
            self.assertTrue(math.isfinite(row["original_mm3"]) and row["original_mm3"] >= 0)
            self.assertTrue(math.isfinite(row["replacement_mm3"]) and row["replacement_mm3"] >= 0)
            self.assertEqual(row["delta_mm3"], row["replacement_mm3"] - row["original_mm3"])
        self.assertLess(report["boolean_tests"], min(100, 2 * len(records)))

    def test_robot_flange_increases_bearing_overlap_by_analytic_ring_volume(self):
        report = fit.compare("robot", dict(_ROBOT, thickness=10))
        self.assert_neighbors(report, 1, 152)
        self.assert_vector(report["datum"]["point_mm"], (0, 0, 0))
        self.assert_vector(report["datum"]["normal"], (0, 0, -1))
        self.assert_vector(report["replacement"]["bounds_mm"], (-60, -60, 0, 60, 60, 10))
        self.assert_vector(report["original"]["bounds_mm"], (-60, -60, 0, 60, 60, 8))
        self.assertAlmostEqual(
            report["replacement"]["volume_mm3"], 10 * math.pi * (60**2 - 30**2 - 12 * 3**2), places=6
        )
        (bearing,) = [row for row in report["neighbors"] if row["status"] != "clear"]
        self.assertEqual(
            (bearing["solid_number"], bearing["name"], bearing["status"], bearing["original_mm3"]),
            (2, "Keyed bearing seat", "new", 0.0),
        )
        self.assertAlmostEqual(bearing["replacement_mm3"], 2 * math.pi * (37**2 - 30**2), places=6)

    def test_same_family_outside_diameter_change_keeps_robot_datum(self):
        report = fit.compare("robot", dict(_ROBOT, diameter=122))
        self.assert_vector(report["datum"]["point_mm"], (0, 0, 0))
        self.assert_vector(report["replacement"]["bounds_mm"], (-61, -61, 0, 61, 61, 8))
        self.assertTrue(all(row["status"] == "clear" for row in report["neighbors"]))

    def test_plate_datum_orientation_and_stable_ordinals_in_each_remaining_assembly(self):
        angle = math.radians(110)
        cases = (
            ("inspection", 157, 203, (0, 7.5, 30), (0, 0, 1), (0, 7.5, 24)),
            ("field", 39, 149, (0, -64.15, 35), (0, 1, 0), (0, -64.15, 35)),
            ("orbital", 228, 243, (0, -61.5, 48.5), (0, math.sin(angle), -math.cos(angle)), (0, -61.5, 48.5)),
        )
        for name, ordinal, body_count, point, normal, origin in cases:
            with self.subTest(name=name):
                spec = import_module("studio.assemblies." + name).EDITABLE["spec"]
                candidate = dict(spec, thickness=spec["thickness"] + 2, length=spec["length"] + 4)
                report = fit.compare(name, candidate)
                self.assert_neighbors(report, ordinal, body_count)
                self.assert_vector(report["datum"]["point_mm"], point)
                self.assert_vector(report["datum"]["normal"], normal)
                self.assert_vector(report["datum"]["candidate_model_origin_mm"], origin)
                self.assertEqual(report["replacement"]["spec"], candidate)
                self.assertGreater(report["replacement"]["volume_mm3"], report["original"]["volume_mm3"])
                seating = {
                    "inspection": {"Lower graphite pan"},
                    "field": {"Front perimeter seal", "Smoked central window"},
                    "orbital": {"Canted instrument housing"},
                }[name]
                seats = [row for row in report["neighbors"] if row["name"] in seating]
                self.assertEqual({row["name"] for row in seats}, seating)
                for row in seats:
                    self.assertEqual((row["original_mm3"], row["replacement_mm3"]), (0.0, 0.0))

    def fixture(self):
        def build(scene):
            scene.add("Selected", "Plate", "silver", scene.slab((20, 20, 4)))
            scene.add("Peers", "New", "blue", scene.box((2, 2, 1)), (0, 0, 2.75))
            scene.add("Peers", "Resolved", "blue", scene.box((1, 1, 2)), (0, 9.2, 0))
            scene.add("Peers", "Increased", "blue", scene.box((2, 2, 2)), (-6, 0, 2))
            scene.add("Peers", "Reduced", "blue", scene.box((2, 2, 2)), (0, 8, 0))
            scene.add("Peers", "Unchanged", "blue", scene.box((2, 2, 2)), (6, 0, 0))
            scene.add("Peers", "Touching", "blue", scene.box((2, 2, 2)), (0, 0, 5))
            scene.add("Peers", "Distant", "blue", scene.box((2, 2, 2)), (50, 0, 0))

        return SimpleNamespace(build=build, EDITABLE={"group": "Selected", "name": "Plate", "spec": _PLATE})

    def test_distinguishes_new_resolved_increased_reduced_touching_and_disjoint(self):
        target = dict(_PLATE, width=16, thickness=6)
        with patch.object(fit, "import_module", return_value=self.fixture()):
            report = fit.compare("field", target)
        expected = [
            ("New", "new", 0, 4),
            ("Resolved", "resolved", 2, 0),
            ("Increased", "increased", 4, 8),
            ("Reduced", "reduced", 8, 4),
            ("Unchanged", "unchanged", 8, 8),
            ("Touching", "clear", 0, 0),
            ("Distant", "clear", 0, 0),
        ]
        for row, (name, status, original, replacement) in zip(report["neighbors"], expected):
            self.assertEqual((row["name"], row["status"]), (name, status))
            self.assertAlmostEqual(row["original_mm3"], original, places=7)
            self.assertAlmostEqual(row["replacement_mm3"], replacement, places=7)
        self.assertEqual(len(report["neighbors"]), len(expected))
        self.assertEqual(report["boolean_tests"], 9)

    def test_brep_errors_nonfinite_common_and_family_changes_fail_closed(self):
        fixture = self.fixture()
        with patch.object(fit, "import_module", return_value=fixture):
            with self.assertRaisesRegex(fit.FitError, "family"):
                fit.compare("field", _ROBOT)
            for fault in (float("nan"), float("inf"), -4.0, 10000.0, RuntimeError("/hidden/path")):
                opts = {"side_effect": fault} if isinstance(fault, Exception) else {"return_value": fault}
                with (
                    self.subTest(fault=fault),
                    patch.object(fit, "_common", **opts),
                    self.assertRaisesRegex(fit.FitError, "^Could not verify the solids"),
                ):
                    fit.compare("field", _PLATE)
        with patch.object(fit.project, "has_step", return_value=False):
            with self.assertRaisesRegex(fit.FitError, "pinned local STEP"):
                fit.compare("robot", _ROBOT)


if __name__ == "__main__":
    unittest.main()

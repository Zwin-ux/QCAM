"""Seat-section landmarks, scale and limit disclosure without a graphical toolkit."""

from copy import deepcopy
import unittest

from studio import design_inspection as inspections, seat_readings as text
from test_design_inspection import example, readings


class ReadingTests(unittest.TestCase):
    def setUp(self):
        self.plan = example()
        self.a, self.b = readings(self.plan)
        self.pair = inspections.Row([0, 0], [1, 0], self.a, deepcopy(self.a))
        self.sections = {
            "before": dict(
                bands=[[0, 17, [-50, -7, 7, 50]]], area_mm2=1462, center_xy_mm=[0, 0], unit_xy=[1, 0]
            ),
            "after": dict(
                bands=[[0, 17, [-51, -7, 7, 50]]], area_mm2=1479, center_xy_mm=[0, 0], unit_xy=[1, 0]
            ),
        }

    def test_baseline_blockage_is_not_a_revision_warning(self):
        blocked = {"status": "overhead"}
        self.assertEqual(text.opening("before", blocked), ("Material above pocket", "muted"))
        self.assertEqual(text.opening("after", blocked), ("Material above pocket", "warning"))
        self.assertEqual(text.opening("after", {"status": "open"}), ("Clear in checked area", "accent"))
        self.assertEqual(text.opening("after", {"status": "unknown"}), ("Could not verify", "warning"))
        for key in ("before", "after"):
            self.assertEqual(text.opening(key, None), ("No matching seat", "muted"))

    def test_same_scale_can_include_all_material_or_resolve_positive_wall(self):
        frame = text.frame(self.pair, self.sections, whole=True)
        self.assertLess(frame[0], -51)
        self.assertGreater(frame[2], 50)
        self.assertLess(frame[1], 0)
        self.assertGreater(frame[3], 17)
        x0, z0, x1, z1 = text.frame(self.pair, self.sections, whole=False)
        self.assertLess(0, x0)
        self.assertLess(x0, 7)
        self.assertLess(12, x1)
        self.assertLess(x1, 50)
        self.assertLess(z0, 13)
        self.assertGreater(z1, 16)

    def test_no_cross_plane_witness_and_no_assumed_positive_direction(self):
        self.a["witness"] = {"cavity_xyz_mm": [0, 8, 14.5], "material_xyz_mm": [0, 8, 17]}
        self.assertIsNone(text.witness(self.a, [0, 0], [1.0, 0]))
        self.assertEqual(text.witness(self.a, [0, 0], [0.0, -1.0]), (-8, 14.5, 17))
        self.assertIn("outside the displayed plane", text.notes(self.pair, self.sections))
        flipped = self.pair._replace(direction=[0.0, -1.0])
        focused = text.frame(flipped, self.sections, False)
        self.assertLess(focused[0], -8)
        self.assertGreater(focused[2], 12)
        self.assertGreater(focused[3], 17)

    def test_opening_label_keeps_step_numbers_with_the_correct_revision(self):
        self.assertEqual(text.opening_label(self.pair), "Step 03")
        later = self.pair._replace(after=dict(self.pair.after, pocket_index=6))
        self.assertEqual(" ".join(text.opening_label(later).split()), "A Step 03 · B Step 07")
        self.assertEqual(" ".join(text.opening_label(later._replace(before=None)).split()), "B Step 07")
        self.assertEqual(" ".join(text.opening_label(later._replace(after=None)).split()), "A Step 03")

    def test_missing_and_ambiguous_state_does_not_claim_a_measurement(self):
        pair = self.pair._replace(before=None)
        message = text.notes(pair, {"after": None})
        self.assertIn("Seat unresolved", message)
        self.assertIn("unavailable", message)
        self.assertNotIn("Guarded band clear", message)
        self.assertNotIn("Overhead material in band", message)
        self.assertNotIn("A   Baseline", message)
        self.assertIn("B  Step 03", text.summary(pair))
        self.assertEqual(text.primary([pair])[2], "unknown")
        self.assertEqual(text.scope({"after": self.plan}), "")
        self.plan["features"].extend(dict(self.plan["features"][2], diameter=i) for i in (20, 21, 22))
        self.assertIn("A first 4 of 5", text.scope({"before": self.plan}))

    def test_first_obstruction_and_precise_measurements(self):
        self.a["status"] = "open"
        self.pair.after["status"] = "open"
        self.b["status"] = "overhead"
        rows = [self.pair, inspections.Row([-25, 9], [1, 0], self.b, None)]
        index, title, status = text.primary(rows)
        self.assertEqual((index, status), (1, "overhead"))
        self.assertIn("A   Step 05", title)
        self.assertEqual(text.number(0.000002), "2e-06")
        self.assertEqual(text.number(-0.0), "0")
        self.assertEqual(text.area(0), "0 mm²")
        self.assertEqual(text.area(2e-11), "< 0.000001 mm²")
        self.assertEqual(text.area(1.234567891), "1.23457 mm²")
        self.assertEqual(text.number(123.000002), "123.000002")

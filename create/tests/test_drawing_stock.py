"""Check drawing-only stock playback and its shared frame contract."""

from copy import deepcopy
import json
import math
import unittest

from studio import drawing_stock


FLANGE = {
    "kind": "flange",
    "diameter": 80,
    "thickness": 8,
    "bore_diameter": 32,
    "bolt_circle": 60,
    "bolt_count": 5,
    "hole_diameter": 6,
}
PLATE = {
    "kind": "plate",
    "length": 100,
    "width": 60,
    "thickness": 8,
    "corner_radius": 6,
    "hole_diameter": 5,
    "inset_x": 10,
    "inset_y": 10,
}
FRAME_KEYS = {
    "progress",
    "completed",
    "mask",
    "active_bit",
    "fraction",
    "active_depth_mm",
    "remaining_stock_mm3",
    "removed_mm3",
    "excess_mm3",
}


class DrawingStockTests(unittest.TestCase):
    def assert_balance(self, plan, state):
        self.assertEqual(set(state), FRAME_KEYS)
        self.assertAlmostEqual(
            plan["blank_mm3"], state["removed_mm3"] + state["remaining_stock_mm3"], places=8
        )
        self.assertAlmostEqual(
            plan["finished_mm3"], state["remaining_stock_mm3"] - state["excess_mm3"], places=8
        )

    def test_flange_visits_center_then_counterclockwise_bolts(self):
        plan = drawing_stock.plan(FLANGE)
        self.assertIs(type(plan), drawing_stock.DrawingPlan)
        self.assertEqual(plan["mode"], "drawing")
        self.assertEqual(plan["omitted"], [])
        self.assertEqual(plan["omitted_mm3"], 0)
        self.assertEqual([row["feature"] for row in plan["steps"]], list(range(1, 7)))
        self.assertEqual([row["bit"] for row in plan["steps"]], list(range(6)))
        self.assertEqual(plan["steps"][0]["opening_id"], "center_bore")
        self.assertEqual(plan["steps"][0]["center_mm"], [0, 0, 8])
        self.assertEqual(plan["steps"][1]["center_mm"], [30, 0, 8])
        self.assertAlmostEqual(plan["steps"][2]["center_mm"][0], 30 * math.cos(2 * math.pi / 5))
        self.assertAlmostEqual(plan["steps"][2]["center_mm"][1], 30 * math.sin(2 * math.pi / 5))
        self.assertAlmostEqual(plan["blank_mm3"], 12800 * math.pi)
        self.assertAlmostEqual(plan["drawn_mm3"], (2048 + 5 * 72) * math.pi)
        self.assertAlmostEqual(plan["finished_mm3"], (12800 - 2048 - 5 * 72) * math.pi)

        initial = drawing_stock.frame(plan, 0)
        self.assertEqual((initial["mask"], initial["active_bit"], initial["removed_mm3"]), (0, None, 0))
        self.assertEqual(initial["remaining_stock_mm3"], plan["blank_mm3"])
        half = drawing_stock.frame(plan, 0.5)
        self.assertEqual((half["completed"], half["active_bit"], half["mask"]), (0, 0, 0))
        self.assertEqual((half["fraction"], half["active_depth_mm"]), (0.5, 4))
        self.assertAlmostEqual(half["removed_mm3"], 1024 * math.pi)
        one = drawing_stock.frame(plan, 1)
        self.assertEqual((one["mask"], one["active_bit"], one["fraction"]), (1, None, 0))
        later = drawing_stock.frame(plan, 1.25)
        self.assertEqual((later["mask"], later["active_bit"], later["active_depth_mm"]), (1, 1, 2))
        self.assertAlmostEqual(later["removed_mm3"], (2048 + 18) * math.pi)
        end = drawing_stock.frame(plan, 6)
        self.assertEqual((end["mask"], end["active_bit"], end["excess_mm3"]), (0b111111, None, 0))
        self.assertEqual(end["remaining_stock_mm3"], plan["finished_mm3"])
        for state in (initial, half, one, later, end):
            self.assert_balance(plan, state)
        self.assertEqual(drawing_stock.frame(plan, 0.5), half)

    def test_rounded_plate_preserves_drawing_order_and_filled_outline(self):
        plan = drawing_stock.plan(PLATE)
        self.assertEqual([r["bit"] for r in plan["steps"]], [1, 2, 3, 4])
        self.assertEqual(
            [r["center_mm"] for r in plan["steps"]], [[-40, -20, 8], [-40, 20, 8], [40, -20, 8], [40, 20, 8]]
        )
        self.assertAlmostEqual(plan["blank_mm3"], 8 * (6000 - 36 * (4 - math.pi)))
        self.assertAlmostEqual(plan["drawn_mm3"], 200 * math.pi)
        self.assertAlmostEqual(plan["finished_mm3"], plan["blank_mm3"] - 200 * math.pi)
        end = drawing_stock.frame(plan, 4)
        self.assertEqual(end["mask"], 0b11110)
        self.assertAlmostEqual(end["removed_mm3"], 200 * math.pi)
        self.assert_balance(plan, end)

    def test_bit_zero_is_reserved_when_there_is_no_center_bore(self):
        plan = drawing_stock.plan(dict(FLANGE, bore_diameter=0, bolt_count=16))
        self.assertEqual([r["bit"] for r in plan["steps"]], list(range(1, 17)))
        self.assertEqual(drawing_stock.frame(plan, 0.5)["active_bit"], 1)
        self.assertEqual(drawing_stock.frame(plan, 16)["mask"], 0x1FFFE)

    def test_inch_dimensions_produce_a_millimetre_drawing_plan(self):
        spec = {
            key: value / 25.4 if key not in ("kind", "bolt_count") else value for key, value in FLANGE.items()
        }
        self.assertEqual(drawing_stock.plan(dict(spec, units="in")), drawing_stock.plan(FLANGE))

    def test_serialized_data_has_no_cutter_or_coverage_fields(self):
        plan = drawing_stock.plan(FLANGE)
        plain = json.loads(json.dumps(plan, allow_nan=False))
        self.assertEqual(plain["mode"], "drawing")
        self.assertTrue(
            {
                "library_sha256",
                "step_sha256",
                "geometry_sha256",
                "unclassified_faces",
                "covered_mm3",
            }.isdisjoint(plain)
        )
        self.assertTrue(
            all(
                {"row", "tool_guid", "status", "feature_key", "holder_available"}.isdisjoint(row)
                for row in plain["steps"]
            )
        )
        with self.assertRaises(ValueError):
            drawing_stock.frame(plain, 0)

    def test_refuses_unsupported_shapes_and_empty_drawings(self):
        cases = (
            dict(PLATE, hole_diameter=0, inset_x=0, inset_y=0),
            dict(FLANGE, bore_diameter=0, bolt_count=0, bolt_circle=0, hole_diameter=0),
            dict(kind="angle", length=100, width=60, height=50, thickness=8, hole_diameter=5, inset_x=10),
            dict(FLANGE, thickness=float("nan")),
        )
        for spec in cases:
            with self.subTest(kind=spec["kind"]), self.assertRaises(ValueError):
                drawing_stock.plan(spec)

    def test_refuses_bad_progress_and_corrupted_drawn_bits(self):
        plan = drawing_stock.plan(FLANGE)
        for progress in (True, "1", None, -1, 6.001, float("nan"), float("inf"), 10**500):
            with self.subTest(progress=progress), self.assertRaises(ValueError):
                drawing_stock.frame(plan, progress)
        changed = deepcopy(plan)
        changed["steps"][1]["bit"] = 0
        with self.assertRaises(ValueError):
            drawing_stock.frame(changed, 0)
        changed = deepcopy(plan)
        changed["steps"][1]["volume_mm3"] *= 2
        with self.assertRaises(ValueError):
            drawing_stock.frame(changed, 0)


if __name__ == "__main__":
    unittest.main()

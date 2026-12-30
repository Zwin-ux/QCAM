"""Verify the local bore ledger against independent nominal geometry."""

from copy import deepcopy
import math
import unittest

from studio import removal


STEP = "1" * 64
LIBRARY = "2" * 64
GEOMETRY = "3" * 64
TOOL = "a1234567-1234-1234-1234-123456789abc"
FLANGE = {
    "kind": "flange",
    "diameter": 80,
    "thickness": 8,
    "bore_diameter": 32,
    "bolt_circle": 60,
    "bolt_count": 6,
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
BOLT_VOLUME = 72 * math.pi
BORE_VOLUME = 2048 * math.pi
HOLE_VOLUME = 50 * math.pi


def flange_rows(spec=FLANGE):
    depth = spec["thickness"]
    pitch = spec["bolt_circle"] / 2
    count = spec["bolt_count"]
    rows = [(0, [0.0, 0.0, depth], spec["bore_diameter"], depth)] if spec["bore_diameter"] else []
    for index in range(count):
        angle = index * 2 * math.pi / count
        rows.append(
            (
                index + 1,
                [pitch * math.cos(angle), pitch * math.sin(angle), depth],
                spec["hole_diameter"],
                depth,
            )
        )
    return rows


def plate_rows():
    return [
        (1, [-40.0, -20.0, 8.0], 5.0, 8.0),
        (2, [-40.0, 20.0, 8.0], 5.0, 8.0),
        (3, [40.0, -20.0, 8.0], 5.0, 8.0),
        (4, [40.0, 20.0, 8.0], 5.0, 8.0),
    ]


def report(rows, *, omitted=()):
    features = []
    for feature, (bit, center, diameter, depth) in enumerate(rows, 1):
        full = bit not in omitted
        nominal = math.pi * diameter**2 * depth / 4
        features.append(
            {
                "feature": feature,
                "feature_key": f"feature:{feature - 1}",
                "kind": "Through hole",
                "status": "full" if full else "unresolved",
                "nominal_mm3": nominal,
                "remaining_mm3": 0.0 if full else nominal,
                "reason": None if full else "The library has no supported flat cutter geometry.",
                "tool_guid": TOOL if full else None,
                "row": 10 if full else None,
                "ties": 1 if full else 0,
                "holder_available": False if full else None,
                "holder_issue": "No holder declared." if full else None,
                "center_mm": list(center),
                "axis": [0.0, 0.0, 1.0],
                "depth_mm": depth,
                "diameter_mm": diameter,
            }
        )
    return {
        "command": "analyze",
        "length_unit": "mm",
        "volume_unit": "mm3",
        "unclassified_faces": 3,
        "scope": "Local nominal volumes assume each opening starts filled. Other faces are unassessed.",
        "sources_sha256": {"part": STEP, "geometry": GEOMETRY, "library": LIBRARY},
        "features": features,
    }


def checked(spec, data):
    return removal.plan(spec, data, step_sha256=STEP, library_sha256=LIBRARY)


class RemovalTests(unittest.TestCase):
    def assert_balance(self, plan, frame):
        self.assertAlmostEqual(
            frame["removed_mm3"] + frame["remaining_stock_mm3"], plan["blank_mm3"], places=8
        )
        self.assertAlmostEqual(
            frame["remaining_stock_mm3"] - frame["excess_mm3"], plan["finished_mm3"], places=8
        )

    def test_flange_keeps_n48_order_and_per_opening_drawing_bits(self):
        rows = flange_rows()
        order = [4, 0, 1, 6, 3, 2, 5]
        ledger = checked(FLANGE, report([rows[index] for index in order], omitted=(0, 6)))
        self.assertEqual(
            (ledger["step_sha256"], ledger["library_sha256"], ledger["geometry_sha256"]),
            (STEP, LIBRARY, GEOMETRY),
        )
        self.assertEqual(ledger["unclassified_faces"], 3)
        self.assertEqual(
            [(r["feature"], r["bit"]) for r in ledger["steps"]], [(1, 4), (3, 1), (5, 3), (6, 2), (7, 5)]
        )
        self.assertEqual([(r["feature"], r["bit"]) for r in ledger["omitted"]], [(2, 0), (4, 6)])
        self.assertEqual(ledger["steps"][1]["center_mm"], [30.0, 0.0, 8.0])
        self.assertEqual(ledger["steps"][1]["feature_key"], "feature:2")
        self.assertEqual(ledger["steps"][1]["row"], 10)
        self.assertEqual(ledger["omitted"][0]["label"], "Center bore")
        self.assertTrue(all(row["reason"] for row in ledger["omitted"]))
        self.assertAlmostEqual(ledger["blank_mm3"], 12800 * math.pi)
        self.assertAlmostEqual(ledger["finished_mm3"], math.pi * (12800 - 2048 - 6 * 72))
        self.assertAlmostEqual(ledger["covered_mm3"], 5 * BOLT_VOLUME)
        self.assertAlmostEqual(ledger["omitted_mm3"], BORE_VOLUME + BOLT_VOLUME)

        zero = removal.frame(ledger, 0)
        self.assertEqual(
            (zero["mask"], zero["active_bit"], zero["fraction"], zero["removed_mm3"]), (0, None, 0, 0)
        )
        self.assertEqual(zero["remaining_stock_mm3"], ledger["blank_mm3"])
        first = removal.frame(ledger, 1)
        self.assertEqual((first["mask"], first["active_bit"], first["fraction"]), (1 << 4, None, 0))
        middle = removal.frame(ledger, 1.25)
        self.assertEqual((middle["completed"], middle["mask"], middle["active_bit"]), (1, 1 << 4, 1))
        self.assertEqual((middle["fraction"], middle["active_depth_mm"]), (0.25, 2))
        self.assertAlmostEqual(middle["removed_mm3"], 1.25 * BOLT_VOLUME)
        self.assertAlmostEqual(middle["excess_mm3"], BORE_VOLUME + 4.75 * BOLT_VOLUME)
        end = removal.frame(ledger, 5)
        self.assertEqual(end["mask"], sum(1 << bit for bit in (1, 2, 3, 4, 5)))
        self.assertIsNone(end["active_bit"])
        self.assertEqual(end["excess_mm3"], ledger["omitted_mm3"])
        for frame in (zero, first, middle, end):
            self.assert_balance(ledger, frame)
        self.assertEqual(removal.frame(ledger, 1.25), middle)

    def test_plate_rounded_outline_and_four_ordered_bits(self):
        rows = plate_rows()[::-1]
        ledger = checked(PLATE, report(rows))
        self.assertEqual([row["bit"] for row in ledger["steps"]], [4, 3, 2, 1])
        area = 6000 - 36 * (4 - math.pi)
        self.assertAlmostEqual(ledger["blank_mm3"], 8 * area)
        self.assertAlmostEqual(ledger["finished_mm3"], 8 * area - 4 * HOLE_VOLUME)
        end = removal.frame(ledger, 4)
        self.assertEqual(end["mask"], 0b11110)
        self.assertAlmostEqual(end["removed_mm3"], 4 * HOLE_VOLUME)
        self.assertEqual(end["excess_mm3"], 0)
        self.assertEqual(end["remaining_stock_mm3"], ledger["finished_mm3"])
        self.assert_balance(ledger, end)

    def test_center_only_bit_zero_and_bolts_only_bit_sixteen(self):
        center = dict(FLANGE, bolt_count=0, bolt_circle=0, hole_diameter=0)
        ledger = checked(center, report(flange_rows(center)))
        half = removal.frame(ledger, 0.5)
        self.assertEqual(half["active_bit"], 0)
        self.assertEqual(half["mask"], 0)
        self.assertAlmostEqual(half["removed_mm3"], BORE_VOLUME / 2)
        self.assertEqual(removal.frame(ledger, 1)["mask"], 1)

        ring = dict(FLANGE, bore_diameter=0, bolt_count=16)
        steps = checked(ring, report(flange_rows(ring)))
        self.assertEqual([row["bit"] for row in steps["steps"]], list(range(1, 17)))
        self.assertEqual(removal.frame(steps, 16)["mask"], 0x1FFFE)

    def test_all_unresolved_keeps_a_complete_omission_ledger_and_zero_frame(self):
        ledger = checked(FLANGE, report(flange_rows(), omitted=range(7)))
        self.assertEqual(len(ledger["omitted"]), 7)
        self.assertEqual(ledger["steps"], [])
        initial = removal.frame(ledger, 0)
        self.assertEqual((initial["removed_mm3"], initial["mask"], initial["active_bit"]), (0, 0, None))
        self.assertAlmostEqual(initial["excess_mm3"], BORE_VOLUME + 6 * BOLT_VOLUME)
        self.assertEqual(initial["remaining_stock_mm3"], ledger["blank_mm3"])
        with self.assertRaises(ValueError):
            removal.frame(ledger, 0.01)

    def test_rejects_wrong_families_empty_reports_and_stale_sources(self):
        data = report(flange_rows())
        for spec in (
            dict(PLATE, slot_length=20, slot_width=5),
            dict(kind="angle", length=100, width=60, height=40, thickness=8, hole_diameter=5, inset_x=10),
            dict(FLANGE, bore_diameter=0, bolt_count=0, bolt_circle=0, hole_diameter=0),
            dict(FLANGE, thickness=float("nan")),
        ):
            with self.subTest(spec=spec), self.assertRaises(ValueError):
                checked(spec, data)
        for rows in ([], flange_rows()[:-1], flange_rows() + flange_rows()[:1]):
            with self.subTest(count=len(rows)), self.assertRaises(ValueError):
                checked(FLANGE, report(rows))
        for step, library in (("9" * 64, LIBRARY), (STEP, "9" * 64)):
            with self.assertRaises(ValueError):
                removal.plan(FLANGE, data, step_sha256=step, library_sha256=library)

    def test_rejects_equal_volume_wrong_center_and_other_missing_geometry(self):
        data = report(flange_rows())
        changes = (
            {"center_mm": [1.0, 0.0, 8.0]},
            {"center_mm": [0.0, 0.0, 0.0], "axis": [0.0, 0.0, -1.0]},
            {"diameter_mm": 34.0},
            {"depth_mm": 9.0},
            {"nominal_mm3": BORE_VOLUME + 0.1},
            {"kind": "Blind hole"},
        )
        for fields in changes:
            altered = deepcopy(data)
            altered["features"][0].update(fields)
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                checked(FLANGE, altered)

        # Both N48 feature numbers are distinct, but the measured drawing bore is repeated.
        rows = flange_rows()
        duplicate = report([rows[0], rows[0], *rows[2:]])
        with self.assertRaises(ValueError):
            checked(FLANGE, duplicate)

        unsupported = report(rows, omitted=(0,))
        first = unsupported["features"][0]
        for key in ("center_mm", "axis", "depth_mm", "diameter_mm"):
            del first[key]
        first.update(status="unsupported", nominal_mm3=None, remaining_mm3=None)
        with self.assertRaises(ValueError):
            checked(FLANGE, unsupported)

    def test_frame_rejects_out_of_range_values_and_damaged_arithmetic(self):
        ledger = checked(FLANGE, report(flange_rows()))
        for progress in (-1, 7.001, float("nan"), float("inf"), True, "2", 10**500):
            with self.subTest(progress=progress), self.assertRaises(ValueError):
                removal.frame(ledger, progress)
        damaged = deepcopy(ledger)
        damaged["steps"][1]["bit"] = damaged["steps"][0]["bit"]
        for invalid in (None, {}, damaged, dict(ledger, blank_mm3=1)):
            with self.subTest(invalid_type=type(invalid)), self.assertRaises(ValueError):
                removal.frame(invalid, 0)


if __name__ == "__main__":
    unittest.main()

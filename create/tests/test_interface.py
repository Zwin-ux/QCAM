"""Tests for nominal mounting layout, central bores and hypothetical pins."""

import json
import math
import unittest

import schema
from studio import interface, revisions


FLANGE = {
    "kind": "flange",
    "diameter": 120,
    "thickness": 8,
    "bore_diameter": 48,
    "bolt_circle": 94,
    "bolt_count": 8,
    "hole_diameter": 6,
}
PLATE = {
    "kind": "plate",
    "length": 100,
    "width": 60,
    "thickness": 8,
    "hole_diameter": 5,
    "inset_x": 10,
    "inset_y": 10,
}


class InterfaceTests(unittest.TestCase):
    def test_eight_and_twelve_share_only_four_cardinal_positions(self):
        current = dict(FLANGE, bolt_count=12, thickness=10)
        result = interface.compare(FLANGE, current)
        self.assertEqual(
            (result["frame"], result["units"], result["pin_diameter_mm"]), ("center_xy", "mm", None)
        )
        self.assertEqual([row["xy_mm"] for row in result["shared"]], [[47, 0], [0, 47], [-47, 0], [0, -47]])
        self.assertEqual(
            [row["left"]["id"] for row in result["shared"]], ["bolt_0_1", "bolt_1_4", "bolt_1_2", "bolt_3_4"]
        )
        self.assertEqual(
            [row["id"] for row in result["left_only"]], ["bolt_1_8", "bolt_3_8", "bolt_5_8", "bolt_7_8"]
        )
        self.assertEqual(len(result["right_only"]), 8)
        self.assertTrue(all(row["pin"] is None and not row["diameter_changed"] for row in result["shared"]))
        self.assertEqual(
            result["center_bore"], {"left_diameter_mm": 48.0, "right_diameter_mm": 48.0, "status": "same"}
        )
        self.assertEqual(json.loads(json.dumps(result, allow_nan=False)), result)

    def test_four_hole_pattern_is_a_subset_of_both_eight_and_twelve(self):
        four = dict(FLANGE, bolt_count=4)
        for count in (8, 12):
            with self.subTest(count=count):
                dense = dict(FLANGE, bolt_count=count)
                left, right = interface.compare(four, dense), interface.compare(dense, four)
                self.assertEqual(len(left["shared"]), 4)
                self.assertEqual(len(right["shared"]), 4)
                self.assertEqual(left["left_only"], [])
                self.assertEqual(right["right_only"], [])
                self.assertEqual(left["right_only"], right["left_only"])
                self.assertEqual(len(left["right_only"]), count - 4)

    def test_non_cardinal_common_flange_phases_and_changed_pitch(self):
        six = dict(FLANGE, bolt_count=6)
        twelve = dict(FLANGE, bolt_count=12)
        same_pitch = interface.compare(six, twelve)
        self.assertEqual(
            [row["left"]["id"] for row in same_pitch["shared"]],
            ["bolt_0_1", "bolt_1_6", "bolt_1_3", "bolt_1_2", "bolt_2_3", "bolt_5_6"],
        )
        self.assertEqual(same_pitch["left_only"], [])
        self.assertEqual(len(same_pitch["right_only"]), 6)
        changed_pitch = interface.compare(six, dict(twelve, bolt_circle=94.000000001))
        self.assertEqual(changed_pitch["shared"], [])
        self.assertEqual((len(changed_pitch["left_only"]), len(changed_pitch["right_only"])), (6, 12))
        self.assertEqual(changed_pitch["center_bore"]["status"], "same")

    def test_retains_plate_matches_despite_arithmetic_noise_in_float_coordinates(self):
        left = dict(PLATE, length=101.3, inset_x=11.2)
        right = dict(PLATE, length=102.1, inset_x=11.6, thickness=6, width=62, inset_y=11)
        self.assertNotEqual(
            revisions.openings(schema.validate(left))[0]["center"][0],
            revisions.openings(schema.validate(right))[0]["center"][0],
        )
        result = interface.compare(left, right)
        self.assertEqual(
            [row["xy_mm"] for row in result["shared"]],
            [[-39.45, -20], [-39.45, 20], [39.45, -20], [39.45, 20]],
        )
        for row in result["shared"]:
            self.assertEqual(row["left"]["xy_mm"], row["right"]["xy_mm"])
        self.assertEqual(result["left_only"] + result["right_only"], [])

    def test_independent_inset_changes_and_rotated_layout_remain_unmatched(self):
        for changes in (
            {"inset_x": 13},
            {"inset_y": 13},
            {"inset_x": 10.000000001},
            {"length": 60, "width": 100},
        ):
            with self.subTest(changes=changes):
                result = interface.compare(PLATE, dict(PLATE, **changes))
                self.assertEqual(result["shared"], [])
                self.assertEqual((len(result["left_only"]), len(result["right_only"])), (4, 4))
        rotated = interface.compare(PLATE, dict(PLATE, length=60, width=100))
        self.assertEqual(
            {tuple(row["xy_mm"]) for row in rotated["left_only"]},
            {(-y, x) for x, y in (row["xy_mm"] for row in rotated["right_only"])},
        )

    def test_mixed_near_diagonal_centers_never_round_into_a_match(self):
        diagonal = 47 / math.sqrt(2)
        inset = round(50 - diagonal, 9)
        plate = dict(PLATE, width=100, inset_x=inset, inset_y=inset, hole_diameter=6)
        result = interface.compare(plate, FLANGE, pin_diameter_mm=5)
        self.assertEqual(result["shared"], [])
        self.assertEqual((len(result["left_only"]), len(result["right_only"])), (4, 8))
        for mount in result["left_only"]:
            nearest = min(math.dist(mount["xy_mm"], row["xy_mm"]) for row in result["right_only"])
            self.assertGreater(nearest, 0)
            self.assertLess(nearest, 1e-9)
        self.assertEqual(
            result["center_bore"],
            {"left_diameter_mm": None, "right_diameter_mm": 48.0, "status": "right_only"},
        )

    def test_diameter_change_at_shared_centers_and_separate_bore_mismatch(self):
        right = dict(FLANGE, hole_diameter=8, bore_diameter=60)
        result = interface.compare(FLANGE, right)
        self.assertEqual(len(result["shared"]), 8)
        self.assertEqual(result["left_only"] + result["right_only"], [])
        for row in result["shared"]:
            self.assertTrue(row["diameter_changed"])
            self.assertEqual((row["left"]["diameter_mm"], row["right"]["diameter_mm"]), (6, 8))
        self.assertEqual(
            result["center_bore"],
            {"left_diameter_mm": 48.0, "right_diameter_mm": 60.0, "status": "different"},
        )

    def test_pin_reports_signed_clearances_with_the_smaller_hole_limiting(self):
        right = dict(FLANGE, hole_diameter=8)
        for pin, left_gap, right_gap, status in (
            (5.5, 0.5, 2.5, "clearance"),
            (6, 0, 2, "line_to_line"),
            (7, -1, 1, "interference"),
            (9, -3, -1, "interference"),
        ):
            with self.subTest(pin=pin):
                result = interface.compare(FLANGE, right, pin_diameter_mm=pin)
                self.assertEqual(result["pin_diameter_mm"], pin)
                for row in result["shared"]:
                    self.assertEqual(
                        row["pin"],
                        {
                            "left_diametral_mm": left_gap,
                            "right_diametral_mm": right_gap,
                            "limiting_diametral_mm": left_gap,
                            "status": status,
                        },
                    )
        near = interface.compare(FLANGE, right, pin_diameter_mm=6.000000000001)
        self.assertEqual(near["shared"][0]["pin"]["limiting_diametral_mm"], -1e-12)
        self.assertEqual(near["shared"][0]["pin"]["status"], "interference")

    def test_blank_patterns_and_slots_never_imply_shared_mounting_or_pin_results(self):
        blank = dict(kind="plate", length=100, width=60, thickness=8, slot_length=36, slot_width=10)
        ring = dict(FLANGE, bolt_circle=0, bolt_count=0, hole_diameter=0)
        void = interface.compare(blank, ring, pin_diameter_mm=6)
        self.assertEqual(void["shared"] + void["left_only"] + void["right_only"], [])
        self.assertEqual(void["center_bore"]["status"], "right_only")
        absent = interface.compare(blank, blank)
        self.assertEqual(
            absent["center_bore"], {"left_diameter_mm": None, "right_diameter_mm": None, "status": "absent"}
        )
        bore_only = interface.compare(ring, blank)
        self.assertEqual(bore_only["center_bore"]["status"], "left_only")

    def test_exact_inch_conversion_does_not_scale_or_shift_models_to_align(self):
        inch = dict(
            kind="plate",
            units="in",
            length=4,
            width=3,
            thickness=0.5,
            hole_diameter=0.25,
            inset_x=0.5,
            inset_y=0.5,
        )
        mm = dict(
            kind="plate",
            units="mm",
            length=101.6,
            width=76.2,
            thickness=12.7,
            hole_diameter=6.35,
            inset_x=12.7,
            inset_y=12.7,
        )
        match = interface.compare(inch, mm)
        self.assertEqual(len(match["shared"]), 4)
        self.assertEqual(match["shared"][0]["xy_mm"], [-38.1, -25.4])
        result = interface.compare(inch, dict(mm, length=203.2, width=152.4, inset_x=25.4, inset_y=25.4))
        self.assertEqual(
            (len(result["shared"]), len(result["left_only"]), len(result["right_only"])), (0, 4, 4)
        )

    def test_unsupported_invalid_incomplete_and_precision_losing_specs_fail_closed(self):
        for candidate in (
            None,
            [],
            dict(kind="plate", length=100, thickness=8),
            dict(PLATE, width=0),
            dict(PLATE, inset_y=0),
            dict(PLATE, length=float("nan")),
            dict(PLATE, units="inch"),
            dict(kind="angle", width=40, height=50, length=80, thickness=6),
            dict(FLANGE, bolt_circle=0),
            dict(FLANGE, pattern_angle=45),
            dict(PLATE, origin=[10, 10]),
            dict(FLANGE, bolt_circle=94.0000000001),
            dict(PLATE, inset_x=10.0000000001),
        ):
            with self.subTest(candidate=candidate):
                with self.assertRaises(schema.Invalid):
                    interface.compare(PLATE, candidate)
                with self.assertRaises(schema.Invalid):
                    interface.compare(candidate, PLATE)

    def test_pin_requires_an_explicit_positive_finite_number_in_mm(self):
        for pin in (True, "6", 0, -1, float("inf"), float("nan"), 10**1000):
            with self.subTest(pin_type=type(pin)):
                with self.assertRaisesRegex(schema.Invalid, "pin diameter"):
                    interface.compare(FLANGE, FLANGE, pin_diameter_mm=pin)


if __name__ == "__main__":
    unittest.main()

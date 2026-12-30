"""Exercise nominal revision comparison without an exporter or UI."""

from fractions import Fraction
import math
import unittest

import schema
from studio import revisions


PLATE = {
    "kind": "plate",
    "length": 100,
    "width": 60,
    "thickness": 8,
    "corner_radius": 6,
    "hole_diameter": 5,
    "inset_x": 10,
    "inset_y": 10,
    "slot_length": 36,
    "slot_width": 10,
}
FLANGE = {
    "kind": "flange",
    "diameter": 120,
    "thickness": 8,
    "bore_diameter": 48,
    "bolt_circle": 94,
    "bolt_count": 8,
    "hole_diameter": 6,
}
ANGLE = {
    "kind": "angle",
    "length": 80,
    "width": 40,
    "height": 50,
    "thickness": 6,
    "hole_diameter": 6,
    "inset_x": 12,
}


def _spec(data, **changes):
    return schema.validate(dict(data, **changes))


def _by_key(rows):
    return {row["key"]: row for row in rows}


class OpeningsTests(unittest.TestCase):
    def test_plate_lists_only_round_holes_and_uses_entry_face_centers(self):
        rows = revisions.openings(_spec(PLATE))
        self.assertEqual(
            [row["id"] for row in rows],
            [
                "mount_neg_x_neg_y",
                "mount_neg_x_pos_y",
                "mount_pos_x_neg_y",
                "mount_pos_x_pos_y",
            ],
        )
        self.assertEqual(
            [row["center"] for row in rows],
            [
                [-40.0, -20.0, 8.0],
                [-40.0, 20.0, 8.0],
                [40.0, -20.0, 8.0],
                [40.0, 20.0, 8.0],
            ],
        )
        for row in rows:
            self.assertEqual(set(row), {"id", "label", "center", "axis", "diameter", "depth"})
            self.assertRegex(row["id"], r"^[a-z][a-z0-9_]{0,30}$")
            self.assertTrue(row["label"])
            self.assertEqual(row["axis"], [0.0, 0.0, 1.0])
            self.assertEqual((row["diameter"], row["depth"]), (5.0, 8.0))
            self.assertTrue(all(type(value) is float for value in row["center"] + row["axis"]))

    def test_angle_uses_the_two_entry_faces_and_common_thickness(self):
        rows = revisions.openings(_spec(ANGLE))
        self.assertEqual(
            [row["id"] for row in rows],
            [
                "base_neg_x",
                "base_pos_x",
                "upright_neg_x",
                "upright_pos_x",
            ],
        )
        self.assertEqual(
            [row["center"] for row in rows],
            [
                [-28.0, 23.0, 6.0],
                [28.0, 23.0, 6.0],
                [-28.0, 0.0, 28.0],
                [28.0, 0.0, 28.0],
            ],
        )
        self.assertEqual([row["axis"] for row in rows], [[0.0, 0.0, 1.0]] * 2 + [[0.0, -1.0, 0.0]] * 2)
        self.assertTrue(all(row["depth"] == row["diameter"] == 6.0 for row in rows))

    def test_odd_bolt_pattern_starts_at_positive_x_and_turns_counterclockwise(self):
        rows = revisions.openings(_spec(FLANGE, bolt_count=5, bore_diameter=0))
        self.assertEqual([row["id"] for row in rows], ["bolt_0_1"] + [f"bolt_{i}_5" for i in range(1, 5)])
        self.assertEqual(rows[0]["center"], [47.0, 0.0, 8.0])
        self.assertGreater(rows[1]["center"][1], 0)
        self.assertLess(rows[-1]["center"][1], 0)
        self.assertAlmostEqual(math.dist(rows[0]["center"], rows[1]["center"]), 94 * math.sin(math.pi / 5))
        for row in rows:
            self.assertAlmostEqual(math.hypot(*row["center"][:2]), 47)
            self.assertEqual(row["axis"], [0.0, 0.0, 1.0])

    def test_absent_holes_have_no_pseudo_features(self):
        self.assertEqual(revisions.openings(_spec(PLATE, hole_diameter=0, inset_x=0, inset_y=0)), [])
        self.assertEqual(revisions.openings(_spec(ANGLE, hole_diameter=0, inset_x=0)), [])
        ring = _spec(FLANGE, bolt_circle=0, bolt_count=0, hole_diameter=0)
        self.assertEqual(
            revisions.openings(ring),
            [
                {
                    "id": "center_bore",
                    "label": "Center bore",
                    "center": [0.0, 0.0, 8.0],
                    "axis": [0.0, 0.0, 1.0],
                    "diameter": 48.0,
                    "depth": 8.0,
                }
            ],
        )
        self.assertEqual(revisions.openings(_spec(ring, bore_diameter=0)), [])


class CompareTests(unittest.TestCase):
    def test_flange_bore_revision_then_bolt_count_revision(self):
        baseline = _spec(FLANGE)
        larger_bore = _spec(FLANGE, bore_diameter=60)
        original = revisions.compare(baseline, larger_bore)
        self.assertEqual(original["changed"], ["center_bore"])
        self.assertEqual(len(original["unchanged"]), 8)
        self.assertAlmostEqual(original["volume_delta_mm3"], -2592 * math.pi)
        self.assertEqual(
            original["fields"],
            [
                {
                    "key": "bore_diameter",
                    "label": "Bore diameter",
                    "before": 48.0,
                    "after": 60.0,
                    "unit": "mm",
                }
            ],
        )
        inside = _by_key(original["checks"])["bore_web"]
        self.assertEqual((inside["before"], inside["after"], inside["unit"]), (20.0, 14.0, "mm"))

        new_pattern = _spec(larger_bore, bolt_count=12)
        count_edit = revisions.compare(larger_bore, new_pattern)
        self.assertEqual(count_edit["changed"], [])
        self.assertEqual(
            count_edit["unchanged"], ["center_bore", "bolt_0_1", "bolt_1_4", "bolt_1_2", "bolt_3_4"]
        )
        self.assertEqual(count_edit["removed"], ["bolt_1_8", "bolt_3_8", "bolt_5_8", "bolt_7_8"])
        self.assertEqual(
            count_edit["added"],
            [
                "bolt_1_12",
                "bolt_1_6",
                "bolt_1_3",
                "bolt_5_12",
                "bolt_7_12",
                "bolt_2_3",
                "bolt_5_6",
                "bolt_11_12",
            ],
        )
        self.assertEqual(
            count_edit["fields"],
            [
                {
                    "key": "bolt_count",
                    "label": "Holes on circle",
                    "before": 8,
                    "after": 12,
                    "unit": "",
                }
            ],
        )
        self.assertAlmostEqual(count_edit["volume_delta_mm3"], -288 * math.pi)
        self.assertAlmostEqual(revisions.compare(baseline, new_pattern)["volume_delta_mm3"], -2880 * math.pi)
        metrics = _by_key(count_edit["checks"])
        self.assertEqual(set(metrics), {"bolt_spacing", "adjacent_web"})
        self.assertAlmostEqual(metrics["bolt_spacing"]["before"], 94 * math.sin(math.pi / 8))
        self.assertAlmostEqual(metrics["bolt_spacing"]["after"], 94 * math.sin(math.pi / 12))
        self.assertAlmostEqual(metrics["adjacent_web"]["after"], 94 * math.sin(math.pi / 12) - 6)

    def test_every_supported_count_preserves_common_phases_at_unchanged_pitch(self):
        counts = range(3, 17)
        for old_count in counts:
            old_model = _spec(FLANGE, bolt_count=old_count)
            for new_count in counts:
                with self.subTest(old=old_count, new=new_count):
                    new_model = _spec(FLANGE, bolt_count=new_count)
                    delta = revisions.compare(old_model, new_model)
                    unchanged = 1 + len(
                        {Fraction(i, old_count) for i in range(old_count)}
                        & {Fraction(i, new_count) for i in range(new_count)}
                    )
                    self.assertEqual(delta["changed"], [])
                    self.assertEqual(len(delta["unchanged"]), unchanged)
                    self.assertEqual(len(delta["added"]), new_count + 1 - unchanged)
                    self.assertEqual(len(delta["removed"]), old_count + 1 - unchanged)

    def test_flange_pitch_change_moves_bolts_without_reassigning_ids(self):
        baseline = _spec(FLANGE)
        delta = revisions.compare(baseline, _spec(FLANGE, bolt_circle=96))
        self.assertEqual(delta["unchanged"], ["center_bore"])
        self.assertEqual(delta["changed"], [row["id"] for row in revisions.openings(baseline)[1:]])
        self.assertEqual(delta["added"] + delta["removed"], [])
        self.assertEqual(delta["volume_delta_mm3"], 0)

    def test_same_volume_plate_detects_moved_holes(self):
        before, after = _spec(PLATE), _spec(PLATE, inset_x=13)
        delta = revisions.compare(before, after)
        self.assertEqual(delta["volume_delta_mm3"], 0)
        self.assertEqual(delta["changed"], [row["id"] for row in revisions.openings(before)])
        self.assertEqual(delta["removed"], [])
        self.assertEqual(delta["added"], [])
        self.assertEqual(delta["unchanged"], [])
        self.assertEqual(
            delta["fields"],
            [
                {
                    "key": "inset_x",
                    "label": "X inset",
                    "before": 10.0,
                    "after": 13.0,
                    "unit": "mm",
                }
            ],
        )
        metrics = _by_key(delta["checks"])
        self.assertEqual(metrics["hole_end_gap"]["after"], 10.5)
        self.assertEqual(metrics["hole_spacing_x"]["after"], 74.0)
        self.assertAlmostEqual(metrics["slot_hole_gap"]["after"], math.hypot(37 - 13, 20) - 7.5)

    def test_slots_change_fields_and_applicable_metrics_but_are_never_hole_ids(self):
        before = _spec(PLATE)
        after = _spec(PLATE, slot_length=0, slot_width=0)
        delta = revisions.compare(before, after)
        self.assertEqual(delta["unchanged"], [row["id"] for row in revisions.openings(before)])
        self.assertEqual(delta["added"] + delta["removed"] + delta["changed"], [])
        self.assertEqual([row["key"] for row in delta["fields"]], ["slot_length", "slot_width"])
        self.assertEqual(
            [row["key"] for row in delta["checks"]], ["slot_end_gap", "slot_side_gap", "slot_hole_gap"]
        )
        self.assertTrue(all(row["before"] > 0 and row["after"] is None for row in delta["checks"]))
        addition = revisions.compare(after, before)
        self.assertTrue(all(row["before"] is None and row["after"] > 0 for row in addition["checks"]))

    def test_bracket_height_only_moves_upright_openings(self):
        before, after = _spec(ANGLE), _spec(ANGLE, height=56)
        delta = revisions.compare(before, after)
        self.assertEqual(delta["changed"], ["upright_neg_x", "upright_pos_x"])
        self.assertEqual(delta["unchanged"], ["base_neg_x", "base_pos_x"])
        metrics = _by_key(delta["checks"])
        self.assertEqual(set(metrics), {"upright_flat", "upright_hole_web"})
        self.assertEqual(metrics["upright_hole_web"]["before"], 19.0)
        self.assertEqual(metrics["upright_hole_web"]["after"], 22.0)
        self.assertEqual(delta["volume_delta_mm3"], 80 * 6 * 6)

    def test_thickness_change_marks_holes_with_new_depth(self):
        for template in (PLATE, FLANGE, ANGLE):
            with self.subTest(kind=template["kind"]):
                before, after = _spec(template), _spec(template, thickness=9)
                delta = revisions.compare(before, after)
                self.assertEqual(delta["changed"], [row["id"] for row in revisions.openings(before)])
                self.assertEqual(delta["added"] + delta["removed"] + delta["unchanged"], [])
                self.assertEqual({row["depth"] for row in revisions.openings(after)}, {9.0})

    def test_flange_rim_and_missing_opening_endpoints(self):
        full = _spec(FLANGE)
        larger = _spec(FLANGE, diameter=124)
        rim = _by_key(revisions.compare(full, larger)["checks"])["rim_web"]
        self.assertEqual((rim["before"], rim["after"]), (10.0, 12.0))
        solid = _spec(FLANGE, bore_diameter=0, bolt_count=0, bolt_circle=0, hole_diameter=0)
        result = revisions.compare(solid, full)
        self.assertEqual(result["added"], [row["id"] for row in revisions.openings(full)])
        self.assertEqual(result["removed"] + result["changed"] + result["unchanged"], [])
        self.assertEqual(len(result["checks"]), 5)
        self.assertTrue(all(row["before"] is None and row["after"] > 0 for row in result["checks"]))
        reverse = revisions.compare(full, solid)
        self.assertEqual(reverse["removed"], result["added"])
        self.assertEqual(reverse["volume_delta_mm3"], -result["volume_delta_mm3"])

    def test_same_revision_and_cross_family_replacement(self):
        plate, angle = _spec(PLATE), _spec(ANGLE)
        unchanged = revisions.compare(plate, dict(plate, units="mm"))
        all_keys = {
            "same_kind",
            "fields",
            "checks",
            "volume_delta_mm3",
            "added",
            "removed",
            "changed",
            "unchanged",
        }
        self.assertEqual(set(unchanged), all_keys)
        self.assertTrue(unchanged["same_kind"])
        self.assertEqual(unchanged["volume_delta_mm3"], 0)
        self.assertEqual(unchanged["unchanged"], [row["id"] for row in revisions.openings(plate)])
        self.assertEqual(unchanged["fields"] + unchanged["checks"] + unchanged["changed"], [])
        replaced = revisions.compare(plate, angle)
        self.assertEqual(set(replaced), all_keys)
        self.assertFalse(replaced["same_kind"])
        self.assertEqual(
            replaced["fields"] + replaced["checks"] + replaced["changed"] + replaced["unchanged"], []
        )
        self.assertEqual(replaced["added"], [row["id"] for row in revisions.openings(angle)])
        self.assertEqual(replaced["removed"], unchanged["unchanged"])
        self.assertAlmostEqual(
            replaced["volume_delta_mm3"], -revisions.compare(angle, plate)["volume_delta_mm3"]
        )


if __name__ == "__main__":
    unittest.main()

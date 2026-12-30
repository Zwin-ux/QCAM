"""Exercise exact nominal comparisons across the two angle planes."""

import json
import unittest

import schema
from studio import angle_review


ANGLE = {
    "kind": "angle",
    "length": 80,
    "width": 40,
    "height": 50,
    "thickness": 6,
    "hole_diameter": 6,
    "inset_x": 12,
}


class AngleReviewTests(unittest.TestCase):
    def test_faces_have_separate_outside_datums_and_3d_entry_centers(self):
        result = angle_review.compare(ANGLE, ANGLE)
        self.assertEqual(json.loads(json.dumps(result)), result)
        base, upright = result["faces"].values()
        self.assertEqual(result["units"], "mm")
        self.assertEqual((base["axis"], base["datum"], base["normal"]), ("Y", "Y=0", [0, 0, 1]))
        self.assertEqual((upright["axis"], upright["datum"], upright["normal"]), ("Z", "Z=0", [0, -1, 0]))
        self.assertEqual([item["after"]["center_mm"] for item in base["rows"]], [[-28, 23], [28, 23]])
        self.assertEqual([item["after"]["entry_mm"] for item in base["rows"]], [[-28, 23, 6], [28, 23, 6]])
        self.assertEqual([item["after"]["center_mm"] for item in upright["rows"]], [[-28, 28], [28, 28]])
        self.assertEqual([item["after"]["entry_mm"] for item in upright["rows"]], [[-28, 0, 28], [28, 0, 28]])
        for face in (base, upright):
            self.assertEqual(face["counts"]["shared"], 2)
            self.assertEqual(face["counts"]["unchanged"], 2)
            self.assertTrue(all(not item["outline_changed"] for item in face["rows"]))

    def test_labels_and_cross_face_center_matches_do_not_follow_swapped_leg_lengths(self):
        after = dict(ANGLE, width=50, height=40)
        base, upright = angle_review.compare(ANGLE, after)["faces"].values()
        for face, label, start in ((base, "Base XY", "base_"), (upright, "Upright XZ", "upright_")):
            self.assertEqual(face["label"], label)
            self.assertEqual(face["counts"]["shared"], 0)
            self.assertEqual(face["counts"]["moved"], 2)
            self.assertTrue(all(item["id"].startswith(start) for item in face["rows"]))
        self.assertEqual(base["rows"][0]["shift_mm"], [0, 5])
        self.assertEqual(upright["rows"][0]["shift_mm"], [0, -5])

    def test_one_leg_moves_separately_and_signed_insets_move_both_legs(self):
        base, upright = angle_review.compare(ANGLE, dict(ANGLE, width=42))["faces"].values()
        self.assertEqual(base["counts"]["moved"], 2)
        self.assertEqual(upright["counts"]["shared"], 2)
        faces = angle_review.compare(ANGLE, dict(ANGLE, inset_x=14, hole_diameter=7))["faces"]
        for info in faces.values():
            self.assertEqual([row["shift_mm"] for row in info["rows"]], [[2, 0], [-2, 0]])
            self.assertEqual({row["state"] for row in info["rows"]}, {"moved"})
            self.assertTrue(all(row["diameter_changed"] for row in info["rows"]))

    def test_diameter_only_at_shared_centers_and_compensated_depth_edit(self):
        for face in angle_review.compare(ANGLE, dict(ANGLE, hole_diameter=8))["faces"].values():
            self.assertEqual(face["counts"]["shared"], 2)
            self.assertEqual(face["counts"]["changed"], 2)
            self.assertTrue(all(row["diameter_changed"] and row["outline_changed"] for row in face["rows"]))

        compensated = dict(ANGLE, thickness=8, width=38, height=48)
        base, upright = angle_review.compare(ANGLE, compensated)["faces"].values()
        self.assertEqual(base["counts"]["shared"], 2)
        self.assertEqual(upright["counts"]["shared"], 2)
        self.assertTrue(all(row["depth_changed"] for face in (base, upright) for row in face["rows"]))
        self.assertTrue(all(row["outline_changed"] for row in base["rows"]))
        self.assertTrue(all(not row["outline_changed"] for row in upright["rows"]))

    def test_omitting_or_restoring_pattern_keeps_signed_identity_and_face(self):
        blank = {key: val for key, val in ANGLE.items() if key not in {"hole_diameter", "inset_x"}}
        left = angle_review.compare(ANGLE, blank)
        right = angle_review.compare(blank, ANGLE)
        for face in ("base", "upright"):
            self.assertEqual(left["faces"][face]["counts"]["removed"], 2)
            self.assertEqual(right["faces"][face]["counts"]["added"], 2)
            for removed, added in zip(left["faces"][face]["rows"], right["faces"][face]["rows"]):
                self.assertEqual(removed["id"], added["id"])
                self.assertIsNone(removed["after"])
                self.assertIsNone(added["before"])
                self.assertIsNone(added["shift_mm"])
        self.assertTrue(
            all(not face["rows"] for face in angle_review.compare(blank, blank)["faces"].values())
        )

    def test_no_silent_rounding_or_cross_family_coercion(self):
        with self.assertRaisesRegex(schema.Invalid, "nine decimal"):
            angle_review.compare(ANGLE, dict(ANGLE, width=40.0000000001))
        for data in (
            None,
            {"kind": "plate", "length": 80, "width": 40, "thickness": 6},
            dict(ANGLE, width=float("inf")),
            dict(ANGLE, thickness=39),
            dict(ANGLE, hole_diameter=True),
            dict(ANGLE, rotate=90),
        ):
            with self.subTest(data=data), self.assertRaises(schema.Invalid):
                angle_review.compare(ANGLE, data)
        moved = angle_review.compare(ANGLE, dict(ANGLE, width=40.000000001))["faces"]["base"]
        self.assertEqual(moved["counts"]["shared"], 0)
        self.assertEqual(moved["rows"][0]["shift_mm"], [0, 0.0000000005])

    def test_exact_inch_conversion_compares_to_same_mm_geometry(self):
        inches = dict(length=4, width=2, height=2.5, thickness=0.25, hole_diameter=0.25, inset_x=0.5)
        mm = {key: round(value * 25.4, 9) for key, value in inches.items()}
        report = angle_review.compare(dict(inches, kind="angle", units="in"), dict(mm, kind="angle"))
        self.assertEqual([face["counts"]["shared"] for face in report["faces"].values()], [2, 2])


if __name__ == "__main__":
    unittest.main()

"""Exercise side-by-side cutter coverage for one fixed STEP snapshot."""

from copy import deepcopy
import unittest

from studio import coverage_delta


STEP = "1" * 64
GEOMETRY = "2" * 64
LEFT = "a" * 64
RIGHT = "b" * 64
TOOL_A = "a1234567-1234-1234-1234-123456789abc"
TOOL_B = "b1234567-1234-1234-1234-123456789abc"


def opening(number=1, **fields):
    row = {
        "feature": number,
        "feature_key": f"feature:{number - 1}",
        "kind": "Through hole",
        "status": "full",
        "nominal_mm3": 37.7,
        "remaining_mm3": 0.0,
        "reason": None,
        "tool_guid": TOOL_A,
        "row": 4,
        "ties": 1,
        "holder_available": False,
        "holder_issue": "No holder declared.",
        "center_mm": [10.0, 5.0, 3.0],
        "axis": [0.0, 0.0, 1.0],
        "depth_mm": 3.0,
        "diameter_mm": 4.0,
    }
    row.update(fields)
    return row


def unresolved(row):
    return dict(
        row,
        status="unresolved",
        remaining_mm3=row["nominal_mm3"],
        reason="The library has no supported flat cutter geometry.",
        row=None,
        ties=0,
        tool_guid=None,
        holder_issue=None,
        holder_available=None,
    )


def unsupported(number):
    row = unresolved(opening(number))
    for key in ("diameter_mm", "center_mm", "axis", "depth_mm"):
        del row[key]
    return dict(
        row,
        kind="Bore segment",
        status="unsupported",
        nominal_mm3=None,
        remaining_mm3=None,
        reason="The bore ends do not establish an opening and a complete rim or floor.",
    )


def study(library, *features):
    return {
        "command": "analyze",
        "length_unit": "mm",
        "volume_unit": "mm3",
        "unclassified_faces": 6,
        "scope": "Local nominal volumes assume each opening starts filled. Other faces are unassessed.",
        "sources_sha256": {"part": STEP, "geometry": GEOMETRY, "library": library},
        "features": list(features),
    }


class CoverageDeltaTests(unittest.TestCase):
    def test_coverage_changes_are_directional_and_unsupported_is_unassessed(self):
        first, second, third = opening(), opening(2), opening(3)
        left = study(LEFT, unresolved(first), second, unresolved(third), unsupported(4))
        right = study(RIGHT, first, unresolved(second), unresolved(third), unsupported(4))
        result = coverage_delta.compare(left, right, step_sha256=STEP)
        self.assertEqual(result["step_sha256"], STEP)
        self.assertEqual(result["geometry_sha256"], GEOMETRY)
        self.assertEqual(result["unclassified_faces"], 6)
        self.assertEqual([row["feature"] for row in result["rows"]], [1, 2, 3, 4])
        self.assertEqual(
            [row["coverage"] for row in result["rows"]], ["gained", "lost", "unchanged", "unassessed"]
        )
        self.assertEqual([row["choice_changed"] for row in result["rows"]], [True, True, False, False])
        unsupported_row = result["rows"][-1]
        self.assertIsNone(unsupported_row["right"]["remaining_mm3"])
        self.assertEqual(result["left_library_sha256"], LEFT)
        self.assertEqual(result["right_library_sha256"], RIGHT)

    def test_row_numbers_belong_to_libraries_and_do_not_define_choice_changes(self):
        left = study(LEFT, opening(), opening(2))
        right = study(RIGHT, opening(tool_guid=TOOL_B), opening(2, row=11, ties=2))
        first, second = coverage_delta.compare(left, right)["rows"]
        self.assertEqual((first["left"]["row"], first["right"]["row"]), (4, 4))
        self.assertEqual((first["left"]["library_sha256"], first["right"]["library_sha256"]), (LEFT, RIGHT))
        self.assertTrue(first["choice_changed"])
        self.assertEqual((second["left"]["row"], second["right"]["row"]), (4, 11))
        self.assertFalse(second["choice_changed"])
        self.assertEqual(first["coverage"], second["coverage"])
        self.assertEqual(first["coverage"], "unchanged")
        first["left"]["center_mm"][0] = 999
        self.assertEqual(left["features"][0]["center_mm"][0], 10)

    def test_slot_coverage_gain_and_loss_are_not_sweep_changes(self):
        slot = opening(
            kind="Through slot",
            feature_key="slot:0",
            nominal_mm3=229.7,
            width_mm=4.0,
            length_mm=20.0,
            slot_sweep={"mode": "straight", "center_offset_mm": 0.0},
        )
        slot.pop("diameter_mm")
        missed = unresolved(slot)
        missed.pop("slot_sweep")
        left, right = study(LEFT, slot), study(RIGHT, missed)
        pair = coverage_delta.compare(left, right, step_sha256=STEP)
        swapped = coverage_delta.swap(
            left, right, step_sha256=STEP, left_library_sha256=LEFT, right_library_sha256=RIGHT, pair=pair
        )
        for direction, comparison, remaining in (("lost", pair, 229.7), ("gained", swapped, -229.7)):
            with self.subTest(direction=direction):
                (row,) = comparison["rows"]
                difference = coverage_delta.row_differences(row)
                self.assertEqual(difference["coverage"], direction)
                self.assertAlmostEqual(difference["remaining_delta_mm3"], remaining)
                self.assertIsNone(difference["sweep_change"])
                self.assertFalse(difference["sweep_changed"])
                counts = coverage_delta.summary(comparison)
                self.assertEqual(counts[direction], 1)
                self.assertEqual(counts["sweep_changed"], 0)

    def test_slot_sweep_change_keeps_full_coverage_in_both_directions(self):
        slot = opening(
            kind="Through slot",
            feature_key="slot:0",
            nominal_mm3=229.7,
            width_mm=4.0,
            length_mm=20.0,
        )
        slot.pop("diameter_mm")
        straight = {"mode": "straight", "center_offset_mm": 0.0}
        offset = {"mode": "offset", "center_offset_mm": 0.5}
        wider_offset = {"mode": "offset", "center_offset_mm": 1.0}
        for sweep_a, sweep_b, delta in (
            (straight, offset, ("straight", "offset")),
            (offset, wider_offset, ("offset", "offset")),
            (offset, offset, None),
        ):
            with self.subTest(sweep_a=sweep_a, sweep_b=sweep_b):
                left = study(LEFT, dict(slot, slot_sweep=sweep_a))
                right = study(RIGHT, dict(slot, slot_sweep=sweep_b))
                pair = coverage_delta.compare(left, right, step_sha256=STEP)
                swapped = coverage_delta.swap(
                    left,
                    right,
                    step_sha256=STEP,
                    left_library_sha256=LEFT,
                    right_library_sha256=RIGHT,
                    pair=pair,
                )
                reverse = (delta[1], delta[0]) if delta else None
                for comparison, expected in ((pair, delta), (swapped, reverse)):
                    (row,) = comparison["rows"]
                    self.assertEqual(row["coverage"], "unchanged")
                    self.assertEqual(row["choice_changed"], expected is not None)
                    difference = coverage_delta.row_differences(row)
                    self.assertEqual(difference["sweep_change"], expected)
                    self.assertEqual(difference["sweep_changed"], expected is not None)
                    self.assertEqual(
                        coverage_delta.summary(comparison)["sweep_changed"], int(expected is not None)
                    )

    def test_partial_pocket_remainder_is_coverage_evidence_within_same_status(self):
        left = opening(
            kind="Pocket",
            status="partial",
            reason="Corner radius too large",
            nominal_mm3=230.0,
            remaining_mm3=12.0,
            width_mm=4.0,
            length_mm=20.0,
            radius_mm=0.5,
            pocket_residual={
                "reach_mm": 3.0,
                "depth_gap_mm": 0.0,
                "radius_mm": 2.0,
                "depth_mm3": 0.0,
                "corners_mm3": 12.0,
            },
        )
        left.pop("diameter_mm")
        right = dict(
            left,
            remaining_mm3=10.0,
            pocket_residual=dict(left["pocket_residual"], radius_mm=1.7, corners_mm3=10.0),
        )
        (row,) = coverage_delta.compare(study(LEFT, left), study(RIGHT, right))["rows"]
        self.assertEqual(row["coverage"], "gained")
        self.assertTrue(row["choice_changed"])
        (reverse,) = coverage_delta.compare(study(RIGHT, right), study(LEFT, left))["rows"]
        self.assertEqual(reverse["coverage"], "lost")

    def test_empty_or_equal_pinned_reports_are_valid(self):
        self.assertEqual(coverage_delta.compare(study(LEFT), study(RIGHT))["rows"], [])
        before = study(LEFT, opening())
        (row,) = coverage_delta.compare(before, deepcopy(before))["rows"]
        self.assertFalse(row["choice_changed"])
        self.assertEqual(row["coverage"], "unchanged")

    def test_fails_closed_on_stale_digests_or_changed_openings(self):
        original = study(LEFT, opening(), opening(2, center_mm=[12, 5, 3]))
        baseline = study(RIGHT, *deepcopy(original["features"]))
        cases = {
            "stale STEP": dict(baseline, sources_sha256=dict(baseline["sources_sha256"], part="3" * 64)),
            "stale geometry": dict(
                baseline, sources_sha256=dict(baseline["sources_sha256"], geometry="4" * 64)
            ),
            "unclassified faces": dict(baseline, unclassified_faces=7),
            "missing opening": study(RIGHT, opening()),
            "forged same-library selection": study(LEFT, opening(tool_guid=TOOL_B), original["features"][1]),
            "changed depth": study(RIGHT, opening(depth_mm=4), original["features"][1]),
            "changed center": study(RIGHT, opening(center_mm=[11, 5, 3]), original["features"][1]),
            "changed axis": study(RIGHT, opening(axis=[0, -1, 0]), original["features"][1]),
            "changed nominal volume": study(RIGHT, opening(nominal_mm3=33.7), original["features"][1]),
            "changed order": study(
                RIGHT, dict(original["features"][1], feature=1), dict(original["features"][0], feature=2)
            ),
        }
        for label, altered in cases.items():
            with self.subTest(label=label), self.assertRaises(ValueError):
                coverage_delta.compare(original, altered)
        with self.assertRaises(ValueError):
            coverage_delta.compare(original, baseline, step_sha256="5" * 64)

    def test_invalid_reports_fail_without_leaking_details(self):
        good = study(LEFT, opening())
        malformed = (
            None,
            {"error": "/tmp/machine.json"},
            dict(good, sources_sha256=None),
            study(RIGHT, opening(depth_mm=float("nan"))),
            study(RIGHT, opening(holder_issue="/tmp/machine.json")),
        )
        for bad in malformed:
            for pair in ((good, bad), (bad, good)):
                with self.subTest(bad=bad), self.assertRaises(ValueError) as failure:
                    coverage_delta.compare(*pair)
                self.assertNotIn("/tmp", str(failure.exception))

    def test_swap_promotes_b_to_a_and_reverses_back_to_prior_a(self):
        first, second, third = opening(1), opening(2), opening(3)
        slot_left = opening(
            5,
            kind="Through slot",
            feature_key="slot:4",
            nominal_mm3=229.7,
            width_mm=4.0,
            length_mm=20.0,
            row=2,
            slot_sweep={"mode": "straight", "center_offset_mm": 0.0},
        )
        slot_left.pop("diameter_mm")
        slot_right = dict(
            slot_left,
            row=9,
            tool_guid=TOOL_B,
            slot_sweep={"mode": "offset", "center_offset_mm": 0.5},
        )
        pocket_left = opening(
            6,
            kind="Pocket",
            status="partial",
            reason="Corner radius too large",
            nominal_mm3=230.0,
            remaining_mm3=12.0,
            width_mm=4.0,
            length_mm=20.0,
            radius_mm=0.5,
            row=3,
            pocket_residual={
                "reach_mm": 3.0,
                "depth_gap_mm": 0.0,
                "radius_mm": 2.0,
                "depth_mm3": 0.0,
                "corners_mm3": 12.0,
            },
        )
        pocket_left.pop("diameter_mm")
        pocket_right = dict(
            pocket_left,
            row=8,
            remaining_mm3=10.0,
            pocket_residual=dict(pocket_left["pocket_residual"], radius_mm=1.7, corners_mm3=10.0),
        )
        left = study(
            LEFT, unresolved(first), second, unresolved(third), unsupported(4), slot_left, pocket_left
        )
        right = study(
            RIGHT,
            dict(first, row=11, tool_guid=TOOL_B),
            unresolved(second),
            unresolved(third),
            unsupported(4),
            slot_right,
            pocket_right,
        )

        initial = coverage_delta.compare(left, right, step_sha256=STEP)
        promoted = coverage_delta.swap(
            left,
            right,
            step_sha256=STEP,
            left_library_sha256=LEFT,
            right_library_sha256=RIGHT,
            pair=initial,
        )
        self.assertEqual(promoted["step_sha256"], STEP)
        self.assertEqual(promoted["geometry_sha256"], GEOMETRY)
        self.assertEqual(promoted["left_library_sha256"], RIGHT)
        self.assertEqual(promoted["right_library_sha256"], LEFT)
        self.assertEqual(
            [row["coverage"] for row in promoted["rows"]],
            ["lost", "gained", "unchanged", "unassessed", "unchanged", "lost"],
        )
        self.assertEqual(
            [row["choice_changed"] for row in promoted["rows"]],
            [row["choice_changed"] for row in initial["rows"]],
        )
        self.assertEqual(
            (promoted["rows"][0]["left"]["row"], promoted["rows"][0]["right"]["row"]), (11, None)
        )
        self.assertEqual(
            (promoted["rows"][0]["left"]["library_sha256"], promoted["rows"][0]["right"]["library_sha256"]),
            (RIGHT, LEFT),
        )
        self.assertEqual(promoted["rows"][4]["left"]["slot_sweep"]["mode"], "offset")
        self.assertEqual(promoted["rows"][4]["right"]["slot_sweep"]["mode"], "straight")

        restored = coverage_delta.swap(
            right,
            left,
            step_sha256=STEP,
            left_library_sha256=RIGHT,
            right_library_sha256=LEFT,
            pair=promoted,
        )
        self.assertEqual(restored, initial)

        promoted["rows"][0]["left"]["center_mm"][0] = 999
        self.assertEqual(right["features"][0]["center_mm"][0], 10.0)

    def test_swap_rejects_stale_tampered_untrusted_and_same_library_inputs(self):
        left = study(LEFT, opening(1))
        right = study(RIGHT, opening(1, row=9, tool_guid=TOOL_B))
        valid_pair = coverage_delta.compare(left, right, step_sha256=STEP)

        tampered_coverage = deepcopy(valid_pair)
        tampered_coverage["rows"][0]["coverage"] = "gained"
        tampered_order = deepcopy(valid_pair)
        tampered_order["left_library_sha256"], tampered_order["right_library_sha256"] = RIGHT, LEFT

        cases = (
            ("wrong step", dict(step_sha256="9" * 64)),
            ("non-string step", dict(step_sha256=None)),
            ("stale left sha", dict(step_sha256=STEP, left_library_sha256="9" * 64)),
            ("stale right sha", dict(step_sha256=STEP, right_library_sha256="9" * 64)),
            ("non-string left sha", dict(step_sha256=STEP, left_library_sha256=123)),
            ("tampered pair coverage", dict(step_sha256=STEP, pair=tampered_coverage)),
            ("tampered pair provenance", dict(step_sha256=STEP, pair=tampered_order)),
            ("non-dict pair", dict(step_sha256=STEP, pair=[])),
        )
        for label, kwargs in cases:
            with self.subTest(label=label), self.assertRaises(ValueError):
                coverage_delta.swap(left, right, **kwargs)

        with self.assertRaises(ValueError):
            coverage_delta.swap(left, deepcopy(left), step_sha256=STEP)

        untrusted = study(RIGHT, opening(1, holder_issue="/tmp/secret.tools"))
        with self.assertRaises(ValueError) as failure:
            coverage_delta.swap(left, untrusted, step_sha256=STEP)
        self.assertNotIn("/tmp", str(failure.exception))

    def test_find_feature_preserves_matching_opening_and_clears_stale_or_unoffered(self):
        before = unresolved(opening(1))
        promoted_row = opening(1, row=10, tool_guid=TOOL_B, holder_available=True, holder_issue=None)
        other_row = opening(2, center_mm=[20.0, 5.0, 3.0])

        matched = coverage_delta.find_feature([other_row, promoted_row], before)
        self.assertIs(matched, promoted_row)
        self.assertEqual(matched["status"], "full")

        self.assertIsNone(coverage_delta.find_feature([other_row], before))
        self.assertIsNone(coverage_delta.find_feature([unsupported(1)], before))
        self.assertIsNone(coverage_delta.find_feature([dict(promoted_row, diameter_mm=6.0)], before))
        self.assertIsNone(coverage_delta.find_feature([promoted_row, dict(promoted_row)], before))
        for invalid in (None, "feature:0", {}, {"feature_key": "feature:0", "feature": True}):
            with self.subTest(invalid=invalid):
                self.assertIsNone(coverage_delta.find_feature([promoted_row], invalid))

    def test_row_differences_and_summary_surface_slot_sweep_pocket_and_holder_deltas(self):
        slot_left = opening(
            1,
            kind="Through slot",
            feature_key="slot:0",
            nominal_mm3=229.7,
            width_mm=4.0,
            length_mm=20.0,
            holder_available=False,
            holder_issue="No holder declared.",
            slot_sweep={"mode": "straight", "center_offset_mm": 0.0},
        )
        slot_left.pop("diameter_mm")
        slot_right = dict(
            slot_left,
            tool_guid=TOOL_B,
            holder_available=True,
            holder_issue=None,
            slot_sweep={"mode": "offset", "center_offset_mm": 0.5},
        )
        pocket_left = opening(
            2,
            kind="Pocket",
            status="partial",
            reason="Flute limits depth and corner radius",
            nominal_mm3=230.0,
            remaining_mm3=15.0,
            width_mm=4.0,
            length_mm=20.0,
            radius_mm=0.5,
            pocket_residual={
                "reach_mm": 2.0,
                "depth_gap_mm": 1.0,
                "radius_mm": 1.5,
                "depth_mm3": 10.0,
                "corners_mm3": 5.0,
            },
        )
        pocket_left.pop("diameter_mm")
        pocket_right = dict(
            pocket_left,
            tool_guid=TOOL_B,
            remaining_mm3=13.0,
            pocket_residual={
                "reach_mm": 2.5,
                "depth_gap_mm": 0.5,
                "radius_mm": 2.0,
                "depth_mm3": 5.0,
                "corners_mm3": 8.0,
            },
        )
        left = study(LEFT, slot_left, pocket_left, unsupported(3))
        right = study(RIGHT, slot_right, pocket_right, unsupported(3))
        pair = coverage_delta.compare(left, right, step_sha256=STEP)

        slot_diff = coverage_delta.row_differences(pair["rows"][0])
        self.assertEqual(slot_diff["coverage"], "unchanged")
        self.assertIsNone(slot_diff["remaining_delta_mm3"])
        self.assertTrue(slot_diff["tool_changed"])
        self.assertTrue(slot_diff["sweep_changed"])
        self.assertEqual(slot_diff["sweep_change"], ("straight", "offset"))
        self.assertEqual(slot_diff["holder_change"], "gained")

        pocket_diff = coverage_delta.row_differences(pair["rows"][1])
        self.assertEqual(pocket_diff["coverage"], "gained")
        self.assertAlmostEqual(pocket_diff["remaining_delta_mm3"], -2.0)
        self.assertEqual(pocket_diff["residual_delta"], {"depth_mm3": -5.0, "corners_mm3": 3.0})
        self.assertIsNone(pocket_diff["holder_change"])

        unsupported_diff = coverage_delta.row_differences(pair["rows"][2])
        self.assertEqual(unsupported_diff["coverage"], "unassessed")
        self.assertIsNone(unsupported_diff["remaining_delta_mm3"])
        self.assertFalse(unsupported_diff["sweep_changed"])
        self.assertIsNone(unsupported_diff["residual_delta"])
        self.assertIsNone(unsupported_diff["holder_change"])

        counts = coverage_delta.summary(pair)
        self.assertEqual(
            counts,
            {
                "total": 3,
                "left_full": 1,
                "right_full": 1,
                "gained": 1,
                "lost": 0,
                "choice_changed": 2,
                "sweep_changed": 1,
                "both_incomplete": 2,
            },
        )

        swapped = coverage_delta.swap(
            left, right, step_sha256=STEP, left_library_sha256=LEFT, right_library_sha256=RIGHT, pair=pair
        )
        swapped_slot = coverage_delta.row_differences(swapped["rows"][0])
        self.assertEqual(swapped_slot["sweep_change"], ("offset", "straight"))
        self.assertEqual(swapped_slot["holder_change"], "lost")
        swapped_pocket = coverage_delta.row_differences(swapped["rows"][1])
        self.assertEqual(swapped_pocket["coverage"], "lost")
        self.assertAlmostEqual(swapped_pocket["remaining_delta_mm3"], 2.0)
        self.assertEqual(swapped_pocket["residual_delta"], {"depth_mm3": 5.0, "corners_mm3": -3.0})
        self.assertEqual(coverage_delta.summary(swapped)["lost"], 1)
        self.assertEqual(coverage_delta.summary(swapped)["gained"], 0)


if __name__ == "__main__":
    unittest.main()

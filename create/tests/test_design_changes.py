"""Exercise plan-only revision summaries on realistic manual CAD designs."""

from copy import deepcopy
from decimal import localcontext
import unittest

import design_plan
from studio import design_changes


def plan(*features):
    return design_plan.validate(dict(format="qcam.design/1", units="mm", features=list(features)))


def circle(*, op="through", diameter=6, x=0, y=0, **extras):
    return dict(op=op, shape="circle", x=x, y=y, diameter=diameter, **extras)


def blank(**extras):
    feature = dict(
        op="pad", shape="rectangle", x=0, y=0, width=144, height=96, radius=12, angle=0, z=0, depth=10
    )
    return dict(feature, **extras)


def slot(**extras):
    return dict(dict(op="through", shape="slot", x=0, y=0, length=36, width=10, angle=0), **extras)


def carrier(boss_depth=12, seat_start=22, diameter=40):
    return plan(
        blank(),
        circle(op="pad", diameter=76, z=10, depth=boss_depth),
        circle(diameter=diameter),
        circle(op="pocket", diameter=50, z=seat_start, depth=5),
        circle(x=31, diameter=5, pattern=dict(kind="radial", count=8)),
        slot(x=-54, y=-30, length=22, width=8, pattern=dict(kind="grid", columns=2, rows=2, dx=108, dy=60)),
        blank(
            op="pocket",
            x=-54,
            width=16,
            height=38,
            radius=6,
            z=10,
            depth=6,
            pattern=dict(kind="grid", columns=2, rows=1, dx=108, dy=0),
        ),
    )


def stacked_carrier(boss_depth, *, lug_x=27, lug_z=21, lug_depth=1, seat_start=22, seat_depth=5):
    return plan(
        blank(),
        circle(op="pad", diameter=76, z=10, depth=boss_depth),
        circle(op="pad", diameter=30, x=lug_x, z=lug_z, depth=lug_depth),
        circle(diameter=40),
        circle(op="pocket", diameter=50, z=seat_start, depth=seat_depth),
    )


class DesignChangesTests(unittest.TestCase):
    def test_draft_changes_keep_the_unit_and_pattern_context(self):
        def rows(a, b):
            return list(design_changes.draft_rows(a, b))

        a, b = circle(diameter=36), circle(diameter=40)
        self.assertEqual(rows(a, a), [])
        self.assertEqual(rows(a, b), [("Diameter", "36 → 40 mm")])
        self.assertEqual(rows(b, a), [("Diameter", "40 → 36 mm")])
        self.assertIn(("Diameter", "36 → 36.000000001 mm"), rows(a, circle(diameter=36.000000001)))
        self.assertEqual(
            rows(circle(pattern=dict(kind="radial", count=8)), circle()),
            [("Pattern", "Circular → Single"), ("Instances", "8 → —")],
        )
        self.assertEqual(
            rows(circle(op="pocket", z=10, depth=4), circle()),
            [("Operation", "Pocket → Through cut"), ("Start Z", "10 mm → —"), ("Depth", "4 mm → —")],
        )

    def test_export_identifies_the_selected_dimension_in_either_direction(self):
        a, b = plan(blank(), slot()), plan(blank(), slot(length=44))
        self.assertEqual(design_changes.export_dimension(a, b), "Slot length 36 mm · Step 02")
        self.assertEqual(design_changes.export_dimension(b, a), "Slot length 44 mm · Step 02")
        shifted = plan(blank(), slot(x=-1.25))
        self.assertEqual(design_changes.export_dimension(shifted, a), "Slot X position −1.25 mm · Step 02")

    def test_export_omits_uncertain_or_partial_dimension_labels(self):
        a = plan(blank(), slot())
        for other in (
            a,
            plan(blank()),
            plan(blank(), circle()),
            plan(blank(), slot(length=40, width=8)),
            plan(blank(width=150), slot(length=41)),
            plan(blank(), slot(pattern=dict(kind="radial", count=3))),
        ):
            with self.subTest(other=other):
                self.assertIsNone(design_changes.export_dimension(a, other))
                self.assertIsNone(design_changes.export_dimension(other, a))

    def test_all_rows_are_immutable_and_inputs_unchanged(self):
        old, new = carrier(diameter=36), carrier()
        snapshots = deepcopy((old, new))
        output = design_changes.summarize(old, new)
        self.assertIsInstance(output, tuple)
        self.assertEqual((old, new), snapshots)
        self.assertEqual(len(output), 1)
        self.assertIsInstance(output[0], design_changes.Change)
        self.assertEqual(output[0].kind, "change")
        self.assertIn("Step 03", output[0].heading)
        self.assertEqual(output[0].detail, "Diameter 36 mm → 40 mm")
        with self.assertRaises(AttributeError):
            output[0].heading = "another title"
        self.assertEqual(design_changes.summarize(new, deepcopy(new)), ())

    def test_carrier_pocket_candidate_uses_prior_top_and_stays_a_check(self):
        old, new = carrier(), carrier(boss_depth=13)
        changes = design_changes.summarize(old, new)
        self.assertEqual([item.kind for item in changes], ["change", "check"])
        self.assertIn("Depth 12 mm → 13 mm", changes[0].detail)
        self.assertIn("Step 04", changes[1].heading)
        self.assertIn("Step 02 top 22 mm → 23 mm", changes[1].detail)
        self.assertIn("Pocket start stays at 22 mm", changes[1].detail)
        self.assertIn("Nominal offset 1 mm below pad top", changes[1].detail)
        self.assertIn("Check the intended start plane", changes[1].detail)
        with localcontext() as decimal_context:
            decimal_context.prec = 1
            self.assertEqual(design_changes.summarize(old, new), changes)
        for excluded in ("safe", "buried", "verified", "detected"):
            self.assertNotIn(excluded, changes[1].detail.lower())
        corrected = design_changes.summarize(old, carrier(boss_depth=13, seat_start=23))
        self.assertEqual([item.kind for item in corrected], ["change", "change", "level"])
        self.assertIn("Start Z 22 mm → 23 mm", corrected[1].detail)
        self.assertIn("Pocket start 22 mm → 23 mm", corrected[2].detail)
        self.assertIn("Nominal levels match", corrected[2].heading)
        self.assertIsNone(corrected[2].edit_step)

        seat_only = design_changes.summarize(new, carrier(boss_depth=13, seat_start=23))
        self.assertEqual([item.kind for item in seat_only], ["change", "level"])
        self.assertIn("Step 02 top 23 mm", seat_only[1].detail)
        self.assertIn("Nominal levels match", seat_only[1].heading)
        self.assertNotIn("Check the intended start plane", seat_only[1].detail)
        self.assertIsNone(seat_only[1].edit_step)

    def test_pocket_review_explains_the_dimension_that_will_change(self):
        base, high = carrier(), carrier(boss_depth=13)
        snapshot = deepcopy(high)
        levels = design_changes.summarize(base, high)[-1].levels
        self.assertEqual((levels.before, levels.after), (3, 3))
        self.assertEqual(levels.feature, "Ø50 mm pocket")
        self.assertEqual(levels.headline, "Starts 1 mm below the boss top")
        self.assertEqual(
            levels.rows,
            (("Boss top", "Z 22 → 23 mm"), ("Pocket start", "Z 22 mm"), ("Pocket floor", "Z 17 mm")),
        )
        self.assertEqual(
            [(pick.name, pick.start, pick.depth, pick.floor) for pick in levels.choices],
            [("Keep depth", 23, 5, 18), ("Keep floor", 23, 6, 17)],
        )
        for pick in levels.choices:
            edited = deepcopy(high)
            edited["features"][3].update(z=pick.start, depth=pick.depth)
            checked = design_plan.validate(edited)
            review = design_changes.summarize(high, checked)[-1]
            self.assertIsNone(review.edit_step)
            self.assertEqual(review.levels.choices, ())
            self.assertEqual(review.levels.headline, "Starts at the boss top")
            self.assertEqual(
                review.levels.rows[:2], (("Boss top", "Z 23 mm"), ("Pocket start", "Z 22 → 23 mm"))
            )
            floor = "Z 17 mm" if pick.name == "Keep floor" else "Z 17 → 18 mm"
            self.assertEqual(review.levels.rows[2], ("Pocket floor", floor))
        self.assertEqual(high, snapshot)

    def test_partial_manual_start_and_depth_edits_keep_the_pocket_return_path(self):
        original, raised = carrier(), carrier(boss_depth=13)
        for start, depth, headline, floor_text in (
            (22.5, 5, "Starts 0.5 mm below the boss top", "Z 17 → 17.5 mm"),
            (22, 6, "Starts 1 mm below the boss top", "Z 17 → 16 mm"),
            (23.5, 5, "Starts 0.5 mm above the boss top", "Z 17 → 18.5 mm"),
        ):
            revised = deepcopy(raised)
            revised["features"][3].update(z=start, depth=depth)
            revised = design_plan.validate(revised)
            for baseline in (raised, original):
                with self.subTest(start=start, depth=depth, baseline=baseline["features"][1]["depth"]):
                    checks = [
                        row for row in design_changes.summarize(baseline, revised) if row.kind == "check"
                    ]
                    self.assertEqual(len(checks), 1, checks)
                    (check,) = checks
                    self.assertEqual(check.edit_step, 3)
                    self.assertEqual(check.levels.headline, headline)
                    self.assertEqual(check.levels.rows[-1], ("Pocket floor", floor_text))
                    keep_depth, keep_floor = check.levels.choices
                    self.assertEqual((keep_depth.start, keep_depth.depth), (23, depth))
                    self.assertEqual((keep_floor.start, keep_floor.floor), (23, start - depth))

    def test_manual_pocket_warning_does_not_guess_another_profile_or_boss(self):
        raised = carrier(boss_depth=13)
        open_seat = carrier(boss_depth=13, seat_start=23)
        deeper = deepcopy(open_seat)
        deeper["features"][3]["depth"] = 6
        self.assertEqual([row.kind for row in design_changes.summarize(open_seat, deeper)], ["change"])
        revised_bore = carrier(boss_depth=13, diameter=38)
        self.assertFalse(any(row.kind == "check" for row in design_changes.summarize(raised, revised_bore)))
        resized = deepcopy(raised)
        resized["features"][3].update(z=22.5, diameter=51)
        self.assertFalse(any(row.kind == "check" for row in design_changes.summarize(raised, resized)))

        plans = []
        for start in (22, 22.5):
            features = carrier(boss_depth=13, seat_start=start)["features"]
            features.insert(2, circle(op="pad", diameter=60, z=23, depth=1))
            plans.append(plan(*features))
        self.assertFalse(any(row.kind == "check" for row in design_changes.summarize(*plans)))

    def test_shortcuts_do_not_guess_support_or_offer_a_negative_depth(self):
        lowered = design_changes.summarize(carrier(), carrier(boss_depth=6))[-1].levels
        self.assertEqual(lowered.headline, "Starts 6 mm above the boss top")
        self.assertEqual([pick.name for pick in lowered.choices], ["Keep depth"])
        shifted = carrier(boss_depth=13)
        shifted["features"][3]["x"] = 2
        checks = [row for row in design_changes.summarize(carrier(), shifted) if row.kind == "check"]
        self.assertEqual(len(checks), 1)
        self.assertNotIn("boss", checks[0].levels.headline)
        self.assertNotIn("face", checks[0].levels.headline)
        self.assertFalse(checks[0].levels.choices)

    def test_pad_reaching_over_pocket_withholds_the_start_presets(self):
        # In B the lug joins the lowered boss at Z21, then rises to Z22.
        # At X22.5 Y0 it overlaps the Ø50 pocket and lies outside the Ø40 bore.
        for lug_x in (27, 40):
            with self.subTest(lug_x=lug_x):
                earlier, revised = (stacked_carrier(depth, lug_x=lug_x) for depth in (12, 11))
                check = design_changes.summarize(earlier, revised)[-1]
                self.assertEqual(check.edit_step, 4)
                self.assertEqual(check.levels.rows[0], ("Extrusion 02 top", "Z 22 → 21 mm"))
                self.assertEqual(check.levels.headline, "Starts 1 mm above the top of extrusion 02")
                self.assertFalse(check.levels.choices)

    def test_round_pad_tangent_diagonal_and_later_addition(self):
        def reference(*, y, later=False):
            histories = []
            for depth in (12, 11):
                features = stacked_carrier(depth, lug_x=32)["features"]
                features[2]["y"] = y
                if later:
                    lug = features.pop(2)
                    features.append(dict(lug, z=17, depth=3))
                histories.append(plan(*features))
            return design_changes.summarize(*histories)[-1].levels

        # R15 and R25 touch at a center separation of 40. The boxes
        # still overlap when the round profiles are actually separate.
        touched = reference(y=24)
        self.assertFalse(touched.choices)
        self.assertIn("Another extrusion", touched.manual_note)
        clear = reference(y=24.001)
        self.assertEqual(len(clear.choices), 2)
        self.assertFalse(clear.manual_note)
        self.assertFalse(reference(y=0, later=True).choices)

    def test_pad_clear_of_pocket_or_with_no_height_above_reference_preserves_presets(self):
        for position in (dict(lug_x=41), dict(lug_z=19, lug_depth=2)):
            with self.subTest(position=position):
                earlier, revised = (stacked_carrier(depth, **position) for depth in (12, 11))
                check = design_changes.summarize(earlier, revised)[-1]
                self.assertEqual(check.edit_step, 4)
                self.assertEqual(check.levels.rows[0], ("Boss top", "Z 22 → 21 mm"))
                self.assertEqual(
                    check.levels.choices,
                    (
                        design_changes.HeightChoice("Keep depth", 21, 5, 16),
                        design_changes.HeightChoice("Keep floor", 21, 4, 17),
                    ),
                )

    def test_no_height_choice_for_changed_or_shared_pocket_profiles(self):
        for mode in ("shifted pair", "resized seat", "concentric cut", "pattern sharing center"):
            base = carrier()
            changed = carrier(boss_depth=13)
            if mode == "shifted pair":
                for i in (1, 3):
                    changed["features"][i]["x"] = 2.0
            elif mode == "resized seat":
                changed["features"][3]["diameter"] = 46.0
            else:
                for candidate in (base, changed):
                    cut = circle(op="pocket", diameter=42, depth=2, z=17)
                    if mode == "pattern sharing center":
                        cut.update(x=-40, pattern=dict(kind="grid", columns=2, rows=1, dx=40, dy=20))
                    candidate["features"].append(cut)
            with self.subTest(mode):
                reviews = design_changes.summarize(design_plan.validate(base), design_plan.validate(changed))
                alerts = [item for item in reviews if item.kind == "check" and item.edit_step == 3]
                self.assertEqual(len(alerts), 1)
                self.assertFalse(alerts[0].levels.choices)

    def test_presets_preserve_decimal_elevations_and_refuse_unrepresentable_ones(self):
        base = blank(depth=0.1)
        pad = circle(op="pad", diameter=76, z=0.1, depth=0.2)
        pocket = circle(op="pocket", diameter=50, z=0.3, depth=0.2)
        before = plan(base, pad, pocket)
        with localcontext() as context:
            context.prec = 1
            levels = design_changes.summarize(before, plan(base, dict(pad, depth=0.3), pocket))[-1].levels
        self.assertEqual(levels.headline, "Starts 0.1 mm below the boss top")
        self.assertEqual(levels.rows[2], ("Pocket floor", "Z 0.1 mm"))
        self.assertEqual([(row.depth, row.floor) for row in levels.choices], [(0.2, 0.2), (0.3, 0.1)])
        high = plan(base, dict(pad, depth=23.000000000000004, z=0.09911111111111111), pocket)
        self.assertFalse(design_changes.summarize(before, high)[-1].levels.choices)

    def test_multiple_pockets_have_distinct_correction_targets(self):
        pad = circle(op="pad", diameter=76, z=10, depth=12)
        cuts = [circle(op="pocket", x=x, diameter=12, z=22, depth=5) for x in (-16, 16)]
        original = plan(blank(), pad, *cuts)
        revised = plan(blank(), dict(pad, depth=13), *cuts)
        checks = [item for item in design_changes.summarize(original, revised) if item.kind == "check"]
        self.assertEqual([item.edit_step for item in checks], [2, 3])
        self.assertTrue(all("1 mm below pad top" in row.detail for row in checks))

    def test_plate_slot_revision_and_unchanged_nominal_mounting_centers(self):
        plate = blank(width=100, height=60, depth=8, radius=0)
        holes = circle(x=-40, y=-20, pattern=dict(kind="grid", columns=2, rows=2, dx=80, dy=40))
        old = plan(plate, holes, slot())
        new = plan(plate, holes, slot(length=44))
        edit, retained = design_changes.summarize(old, new)
        self.assertIn("Overall length 36 mm → 44 mm", edit.detail)
        self.assertEqual(retained.kind, "retained")
        self.assertIn("Step 02", retained.heading)
        self.assertIn("Diameter 6 mm", retained.detail)
        self.assertIn("Nominal XY", retained.detail)
        for center in ("(-40, -20) mm", "(-40, 20) mm", "(40, -20) mm", "(40, 20) mm"):
            self.assertIn(center, retained.detail)

        changed_holes = plan(plate, dict(holes, diameter=8), slot(length=44))
        rows = design_changes.summarize(old, changed_holes)
        self.assertNotIn("retained", [row.kind for row in rows])

    def test_larger_slot_can_intersect_retained_hole_inputs(self):
        base = blank(width=100, height=60, depth=8, radius=0)
        holes = circle(x=-40, y=-20, pattern=dict(kind="grid", columns=2, rows=2, dx=80, dy=40))
        earlier = plan(base, holes, slot())
        later = plan(base, holes, slot(length=96, width=52))
        # The near cap center is at X=22. The Ø6 hole center is 26.9 mm away.
        self.assertLess((40 - 22) ** 2 + 20**2, (26 + 3) ** 2)
        self.assertGreater((40 - 22) ** 2 + 20**2, (26 - 3) ** 2)
        _, retained = design_changes.summarize(earlier, later)
        self.assertIn("hole dimensions", retained.heading)
        self.assertIn("Other cuts can alter the openings", retained.detail)

    def test_step_history_includes_pattern_dimensions_and_polygon_vertices(self):
        outline = dict(op="through", shape="polygon", points=[[0, 0], [4, 0], [4, 6]])
        hole = circle(x=-20, y=0, pattern=dict(kind="radial", count=4))
        history = design_changes.history(plan(blank(), outline, hole))
        for field in ("Step 01", "Width 144 mm", "Vertex 3 (4, 6) mm", "Circular pattern", "Instances 4"):
            self.assertIn(field, history)

    def test_check_requires_prior_top_and_old_and_new_xy_overlap(self):
        pad = circle(op="pad", diameter=28, x=20, z=10, depth=12)
        unrelated = circle(op="pocket", diameter=8, x=-20, z=22, depth=3)
        for before_pocket, after_pocket in (
            (unrelated, unrelated),  # both XY footprints separate
            (dict(unrelated, x=20, z=21), dict(unrelated, x=20, z=21)),  # starts below prior pad top
            (dict(unrelated, x=35), dict(unrelated, x=-20)),  # leaves XY overlap
            (dict(unrelated, x=38), dict(unrelated, x=38)),  # touches only an edge
        ):
            with self.subTest(before=before_pocket, after=after_pocket):
                old = plan(blank(), pad, before_pocket)
                new = plan(blank(), dict(pad, depth=13), after_pocket)
                self.assertFalse(any(row.kind == "check" for row in design_changes.summarize(old, new)))

    def test_checks_use_copy_footprints_and_signed_grid_pitch(self):
        pads = circle(
            op="pad",
            x=30,
            diameter=10,
            z=10,
            depth=12,
            pattern=dict(kind="grid", columns=2, rows=1, dx=-60, dy=0),
        )
        changed = dict(pads, depth=13)
        for x, expected in ((-30, True), (0, False)):
            with self.subTest(x=x):
                pocket = circle(op="pocket", diameter=4, x=x, z=22, depth=2)
                old = plan(blank(), pads, pocket)
                new = plan(blank(), changed, pocket)
                result = design_changes.summarize(old, new)
                self.assertEqual(any(item.kind == "check" for item in result), expected)

    def test_radial_copy_rotation_and_decimal_start_plane(self):
        ring = circle(op="pad", x=20, diameter=8, z=0.1, depth=0.2, pattern=dict(kind="radial", count=4))
        pocket = circle(op="pocket", x=0, y=20, diameter=2, z=0.3, depth=0.1)
        old = plan(blank(depth=0.1), ring, pocket)
        new = plan(blank(depth=0.1), dict(ring, depth=0.3), pocket)
        load = design_changes.summarize(old, new)
        self.assertIn("top 0.3 mm → 0.4 mm", load[-1].detail)

    def test_slot_length_width_and_angle_have_units(self):
        old = plan(blank(), slot())
        new = plan(blank(), slot(length=44, width=12, angle=30))
        (change,) = design_changes.summarize(old, new)
        self.assertEqual(change.kind, "change")
        self.assertIn("Overall length 36 mm → 44 mm", change.detail)
        self.assertIn("Width 10 mm → 12 mm", change.detail)
        self.assertIn("Angle 0° → 30°", change.detail)

    def test_operation_and_profile_name_switch_are_distinct(self):
        old = plan(blank(), circle())
        new = plan(blank(), slot(op="pocket", z=10, depth=4))
        (switch,) = design_changes.summarize(old, new)
        self.assertEqual(switch.heading, "Step 02")
        self.assertIn("Operation Through cut → Pocket", switch.detail)
        self.assertIn("Profile Circle → Slot", switch.detail)
        self.assertIn("Diameter 6 mm → —", switch.detail)
        self.assertIn("Overall length — → 36 mm", switch.detail)

    def test_pattern_switch_and_pitch_edits_have_named_before_and_after(self):
        grid = dict(kind="grid", columns=2, rows=2, dx=17, dy=18)
        hole = circle(x=18, y=10, pattern=grid)
        before = plan(blank(), hole)
        changed = plan(blank(), dict(hole, pattern=dict(grid, columns=3, dx=-10)))
        (row,) = design_changes.summarize(before, changed)
        self.assertIn("Pitch X 17 mm → -10 mm", row.detail)
        self.assertIn("Columns 2 → 3", row.detail)
        circular = plan(blank(), dict(hole, pattern=dict(kind="radial", count=8)))
        (row,) = design_changes.summarize(changed, circular)
        self.assertIn("Pattern Grid → Circular", row.detail)
        self.assertIn("Instances — → 8", row.detail)

    def test_insert_and_delete_keep_surviving_steps_out_of_diff(self):
        short = plan(blank(), circle(x=-20), slot())
        long = plan(blank(), circle(x=15, y=12), circle(x=-20), slot())
        self.assertEqual(
            design_changes.summarize(short, long),
            (design_changes.Change("insert", "Added at step 02", "Through cut · Circle"),),
        )
        self.assertEqual(
            design_changes.summarize(long, short),
            (design_changes.Change("delete", "Removed from step 02", "Through cut · Circle"),),
        )

    def test_reordered_repeated_features_do_not_become_false_position_edits(self):
        a, b = circle(x=-15), circle(x=15)
        old, new = plan(blank(), a, b, slot()), plan(blank(), b, a, slot())
        (row,) = design_changes.summarize(old, new)
        self.assertEqual(row.kind, "ambiguous")
        self.assertEqual(row.heading, "Baseline steps 02–03 → current 02–03")
        self.assertIn("different order", row.detail)
        self.assertNotIn("X position", row.detail)
        duplicate_old, duplicate_new = plan(blank(), a, b, a, slot()), plan(blank(), a, a, b, slot())
        rows = design_changes.summarize(duplicate_old, duplicate_new)
        self.assertEqual([item.kind for item in rows], ["ambiguous"])

    def test_insertion_alongside_ambiguous_repeated_edits_does_not_guess(self):
        old, new = (
            plan(blank(), circle(x=-20), circle(x=20), slot()),
            plan(blank(), circle(x=-18), circle(x=18), circle(x=21), slot()),
        )
        (row,) = design_changes.summarize(old, new)
        self.assertEqual(row.kind, "ambiguous")
        self.assertEqual(row.heading, "Baseline steps 02–03 → current 02–04")

    def test_polygon_vertex_position_and_cyclic_outline(self):
        points = [[-10, -10], [10, -10], [10, 10], [-10, 10]]
        polygon = dict(op="through", shape="polygon", points=points)
        before = plan(blank(), polygon)
        moved = plan(blank(), dict(polygon, points=[*points[:2], [11, 10], points[3]]))
        (changed,) = design_changes.summarize(before, moved)
        self.assertEqual(changed.detail, "Vertex position 3 (10, 10) mm → (11, 10) mm")

        rotated = plan(blank(), dict(polygon, points=points[1:] + points[:1]))
        (rotated_row,) = design_changes.summarize(before, rotated)
        self.assertIn("with the same cyclic outline", rotated_row.detail)
        inset = plan(blank(), dict(polygon, points=[*points[:2], [12, 0], *points[2:]]))
        (inserted,) = design_changes.summarize(before, inset)
        self.assertIn("Vertices 4 → 5", inserted.detail)
        self.assertIn("Added vertex (12, 0) mm at position 3", inserted.detail)

    def test_detail_limit_preserves_all_fields_on_an_unusually_long_edit(self):
        old = plan(blank(), slot(x=-0.12345678901234567, y=10.123456789012345, angle=13.123456789012345))
        new = plan(
            blank(),
            slot(
                x=0.12345678901234567,
                y=-10.123456789012345,
                angle=3.123456789012345,
                length=44.123456789012345,
                width=8.123456789012345,
                op="pocket",
                z=9.123456789012345,
                depth=2.123456789012345,
                pattern=dict(kind="radial", count=4),
            ),
        )
        written = design_changes.summarize(old, new)
        self.assertGreater(len(written), 1)
        self.assertTrue(all(0 < len(row.heading) <= 72 and 0 < len(row.detail) <= 240 for row in written))
        details = " ".join(row.detail for row in written)
        for field in (
            "Operation",
            "Overall length",
            "Width",
            "X position",
            "Y position",
            "Angle",
            "Start Z",
            "Depth",
            "Pattern",
            "Instances",
        ):
            self.assertIn(field, details)

"""Check directional exact material against independent manual CAD geometry."""

from copy import deepcopy
from hashlib import sha256
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import design_plan
import project

if not project.has_step():
    raise unittest.SkipTest("The pinned optional STEP kernel is unavailable")

import design_delta
import design_solid


def plan(*features):
    return dict(format="qcam.design/1", units="mm", features=list(features))


def rectangle(*, op="pad", x=0, y=0, width=100, height=60, radius=0, z=0, depth=8, **extras):
    return dict(
        op=op,
        shape="rectangle",
        x=x,
        y=y,
        width=width,
        height=height,
        radius=radius,
        angle=0,
        z=z,
        depth=depth,
        **extras,
    )


def carrier(diameter=40, boss_depth=12, seat_start=22):
    return plan(
        rectangle(width=144, height=96, radius=12, depth=10),
        dict(op="pad", shape="circle", x=0, y=0, diameter=76, z=10, depth=boss_depth),
        dict(op="through", shape="circle", x=0, y=0, diameter=diameter),
        dict(op="pocket", shape="circle", x=0, y=0, diameter=50, z=seat_start, depth=5),
        dict(op="through", shape="circle", x=31, y=0, diameter=5, pattern=dict(kind="radial", count=8)),
        dict(
            op="through",
            shape="slot",
            x=-54,
            y=-30,
            length=22,
            width=8,
            angle=0,
            pattern=dict(kind="grid", columns=2, rows=2, dx=108, dy=60),
        ),
        rectangle(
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


def mounting_plate(length):
    return plan(
        rectangle(),
        dict(op="through", shape="slot", x=0, y=0, length=length, width=10, angle=0),
        dict(
            op="through",
            shape="circle",
            x=-40,
            y=-20,
            diameter=6,
            pattern=dict(kind="grid", columns=2, rows=2, dx=80, dy=40),
        ),
    )


class DesignDeltaTests(unittest.TestCase):
    def region(self, outcome, direction, volume, bounds, places=7):
        measured = outcome[direction]
        self.assertAlmostEqual(measured["volume_mm3"], volume, places=places)
        if bounds is None:
            self.assertIsNone(measured["bounds_mm"])
            self.assertEqual(measured["volume_mm3"], 0.0)
            return
        self.assertIsInstance(measured["bounds_mm"], list)
        self.assertEqual(len(measured["bounds_mm"]), 6)
        for actual, expected in zip(measured["bounds_mm"], bounds):
            self.assertAlmostEqual(actual, expected, places=places)

    def test_slot_shows_two_disconnected_end_changes_with_tight_bounds(self):
        old = mounting_plate(36)
        new = mounting_plate(44)
        result = design_delta.compare(old, new)
        self.region(result, "added", 0, None)
        self.region(result, "removed", 8 * 10 * 8, [-22, -5, 0, 22, 5, 8])
        self.assertAlmostEqual(result["net_volume_mm3"], -640)
        # No whole-model envelope around the two slot-end changes.
        self.assertNotEqual(result["removed"]["bounds_mm"], [-50, -30, 0, 50, 30, 8])
        reverse = design_delta.compare(new, old)
        self.assertEqual(reverse["before"], result["after"])
        self.assertEqual(reverse["after"], result["before"])
        self.assertEqual(reverse["added"], result["removed"])
        self.assertEqual(reverse["removed"], result["added"])
        self.assertEqual(reverse["net_volume_mm3"], -result["net_volume_mm3"])

    def test_rotated_slot_bounds_follow_model_coordinates(self):
        old = mounting_plate(36)
        new = mounting_plate(44)
        angle = math.radians(30)
        for design in (old, new):
            design["features"][1]["angle"] = 30
        # Each coordinate extremum occurs at a new cap and lies outside the
        # matching old cap because both axis projections are nonzero.
        reach_x = 17 * math.cos(angle) + 5
        reach_y = 17 * math.sin(angle) + 5
        result = design_delta.compare(old, new)
        self.region(result, "removed", 640, [-reach_x, -reach_y, 0, reach_x, reach_y, 8])
        self.region(result, "added", 0, None)

    def test_carrier_bore_delta_ends_at_the_seat_floor(self):
        before = carrier(diameter=36)
        after = carrier(diameter=40)
        result = design_delta.compare(before, after)
        self.region(result, "added", 0, None)
        self.region(result, "removed", math.pi * (20**2 - 18**2) * 17, [-20, -20, 0, 20, 20, 17])
        self.assertAlmostEqual(result["net_volume_mm3"], -1292 * math.pi, places=7)

    def test_same_volume_buried_and_open_carrier_have_distinct_z_bands(self):
        buried = carrier(boss_depth=13, seat_start=22)
        opened = carrier(boss_depth=13, seat_start=23)
        result = design_delta.compare(buried, opened)
        area = math.pi * (25**2 - 20**2)
        self.region(result, "added", area, [-25, -25, 17, 25, 25, 18])
        self.region(result, "removed", area, [-25, -25, 22, 25, 25, 23])
        self.assertAlmostEqual(result["net_volume_mm3"], 0, places=7)
        self.assertNotEqual(result["before"], result["after"])

    def test_binds_step_bytes_and_canonical_plans_from_independent_builds(self):
        before = mounting_plate(36)
        after = mounting_plate(44)
        previous_before, previous_after = deepcopy((before, after))
        receipt = design_delta.compare(before, after)
        self.assertEqual((before, after), (previous_before, previous_after))
        self.assertEqual(json.loads(json.dumps(receipt, allow_nan=False)), receipt)
        for entry, design in (("before", before), ("after", after)):
            with TemporaryDirectory() as tmp:
                design_solid.build(design, Path(tmp))
                identity = receipt[entry]
                self.assertEqual(identity["plan_sha256"], sha256(design_plan.dumps(design)).hexdigest())
                self.assertEqual(
                    identity["step_sha256"], sha256((Path(tmp) / "model.step").read_bytes()).hexdigest()
                )

    def test_identical_and_independently_defined_same_geometry(self):
        old = plan(rectangle())
        polygon = dict(
            op="pad", shape="polygon", points=[[50, 30], [-50, 30], [-50, -30], [50, -30]], z=0, depth=8
        )
        same = plan(polygon)
        for design, strong_identity in ((old, True), (same, False)):
            with self.subTest(identical_input=strong_identity):
                result = design_delta.compare(old, design)
                self.region(result, "added", 0, None)
                self.region(result, "removed", 0, None)
                self.assertEqual(result["net_volume_mm3"], 0)
                self.assertEqual(result["before"] == result["after"], strong_identity)

    def test_touching_and_disjoint_parts_use_full_separate_bounds(self):
        left = plan(rectangle(x=0, width=10, height=16, depth=7))
        for x in (10, 21):
            with self.subTest(center=x):
                right = plan(rectangle(x=x, width=10, height=16, depth=7))
                result = design_delta.compare(left, right)
                self.region(result, "removed", 1120, [-5, -8, 0, 5, 8, 7])
                self.region(result, "added", 1120, [x - 5, -8, 0, x + 5, 8, 7])
                self.assertAlmostEqual(result["net_volume_mm3"], 0)

    def test_tiny_local_move_in_large_stock_keeps_both_directions(self):
        blank = rectangle(width=500, height=500, depth=500)
        cut = rectangle(op="pocket", width=0.2, height=0.4, z=500, depth=0.5)
        movement = 0.00003
        result = design_delta.compare(plan(blank, cut), plan(blank, dict(cut, x=movement)))
        volume = movement * 0.4 * 0.5
        self.region(result, "added", volume, [-0.1, -0.2, 499.5, -0.1 + movement, 0.2, 500], places=9)
        self.region(result, "removed", volume, [0.1, -0.2, 499.5, 0.1 + movement, 0.2, 500], places=9)
        self.assertAlmostEqual(result["net_volume_mm3"], 0, places=10)

    def test_subtolerance_moved_support_does_not_report_identical_geometry(self):
        blank = rectangle()
        hole = dict(op="through", shape="circle", x=0, y=0, diameter=6)
        with self.assertRaisesRegex(ValueError, "difference"):
            design_delta.compare(plan(blank, hole), plan(blank, dict(hole, x=3e-8)))

    def test_exactly_tangent_bore_revisions_require_a_separate_union_check(self):
        pad = rectangle(width=120, height=100)
        bore = dict(op="through", shape="circle", x=2, y=-11, diameter=18)
        left, right = plan(pad, bore), plan(pad, dict(bore, x=20))
        entered = []
        operation = design_solid._boolean

        def observe(kind, *args, **kw):
            if kind is design_delta.BRepAlgoAPI_Fuse:
                entered.append(True)
            return operation(kind, *args, **kw)

        with patch.object(design_solid, "_boolean", side_effect=observe):
            result = design_delta.compare(left, right)
        self.assertEqual(entered, [True])
        self.region(result, "added", math.pi * 81 * 8, [-7, -20, 0, 11, -2, 8])
        self.region(result, "removed", math.pi * 81 * 8, [11, -20, 0, 29, -2, 8])
        self.assertAlmostEqual(result["net_volume_mm3"], 0)

        def wrong_union(kind, a, b, **kw):
            if kind is design_delta.BRepAlgoAPI_Fuse:
                return a  # Same outer bounds, missing the fill in one bore.
            return operation(kind, a, b, **kw)

        with patch.object(design_solid, "_boolean", side_effect=wrong_union):
            with self.assertRaisesRegex(ValueError, "difference"):
                design_delta.compare(right, left)

    def test_direct_cut_with_nonmanifold_topology_never_uses_the_fallback(self):
        before, after = plan(rectangle()), plan(rectangle(width=110))
        original = design_delta._region

        def invalid_output(*args):
            raise design_solid._IncompleteTopology("nonmanifold")

        with patch.object(design_delta, "_region", side_effect=invalid_output) as reader:
            with self.assertRaises(ValueError):
                design_delta.compare(before, after)
        self.assertIs(design_delta._region, original)
        reader.assert_called_once()

    def test_no_empty_or_invalid_plan_reaches_kernel(self):
        valid = plan(rectangle())
        for invalid in (None, plan(), dict(valid, units="inch"), dict(valid, path="fake.step")):
            with self.subTest(plan=invalid), patch.object(design_solid, "build") as build:
                with self.assertRaises(ValueError):
                    design_delta.compare(valid, invalid)
                build.assert_not_called()

    def test_kernel_cut_failure_refuses_and_temporary_folders_are_cleaned(self):
        valid = plan(rectangle())
        build = design_solid.build
        folders = []

        def checked_build(design, folder):
            folders.append(folder)
            return build(design, folder)

        with patch.object(design_solid, "build", side_effect=checked_build):
            with patch.object(design_solid, "_boolean", wraps=design_solid._boolean) as boolean:
                action = design_delta._partition

                def fail_partition(*args):
                    boolean.side_effect = RuntimeError("must stay private")
                    return action(*args)

                with patch.object(design_delta, "_partition", side_effect=fail_partition):
                    with self.assertRaisesRegex(ValueError, "difference"):
                        design_delta.compare(valid, valid)
        self.assertEqual(len(folders), 2)
        self.assertFalse(any(folder.exists() for folder in folders))

    def test_missing_direction_fails_the_independent_common_partition(self):
        valid = plan(rectangle())
        modified = plan(rectangle(width=110))
        op = design_solid._boolean
        partition = design_delta._partition

        def swap_volume(before, after, old, new):
            def substitute(kind, left, right):
                if kind == design_delta.BRepAlgoAPI_Cut:
                    # A completed OCCT operation with the wrong inputs returns
                    # an empty shape. That plausible output cannot prove a delta.
                    return op(kind, left, left)
                return op(kind, left, right)

            with patch.object(design_solid, "_boolean", side_effect=substitute):
                return partition(before, after, old, new)

        with patch.object(design_delta, "_partition", side_effect=swap_volume):
            with self.assertRaisesRegex(ValueError, "difference"):
                design_delta.compare(valid, modified)

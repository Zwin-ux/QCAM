"""Check the reopened material over a seat using analytic and STEP witnesses."""

from copy import deepcopy
from hashlib import sha256
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import design_plan
import project

if not project.has_step():
    raise unittest.SkipTest("The optional pinned STEP kernel is unavailable")

from OCP.BRepClass3d import BRepClass3d_SolidClassifier
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_Reader
from OCP.TopAbs import TopAbs_IN, TopAbs_OUT
from OCP.gp import gp_Pnt

import design_seat
import design_solid
from test_design_delta import carrier, plan, rectangle


def circle(op, diameter, *, x=0, y=0, **extent):
    return dict(op=op, shape="circle", x=x, y=y, diameter=diameter, **extent)


def bench(*extras, pilot=14, seat=24):
    return plan(
        rectangle(),
        circle("pad", 40, z=8, depth=8),
        circle("through", pilot),
        circle("pocket", seat, z=16, depth=3),
        *extras,
    )


class DesignSeatTests(unittest.TestCase):
    def checked(self, design, expected, *, index=3, reason=None):
        result = design_seat.assess(design, index)
        self.assertEqual(result["status"], expected, result)
        self.assertEqual(result["pocket_index"], index)
        if reason is not None:
            self.assertEqual(result["reason"], reason)
        if expected != "overhead":
            self.assertIsNone(result["witness"])
        if expected == "unknown":
            self.assertIsNone(result["overhead"])
        elif expected == "open":
            self.assertEqual(result["overhead"], dict(volume_mm3=0, bounds_mm=None))
        return result

    def readback(self, design, result, states):
        self.assertEqual(result["identity"]["plan_sha256"], sha256(design_plan.dumps(design)).hexdigest())
        with TemporaryDirectory() as folder:
            folder = Path(folder)
            _, receipt = design_solid.build(design, folder)
            step = folder / "model.step"
            self.assertEqual(result["identity"]["step_sha256"], sha256(step.read_bytes()).hexdigest())
            reader = STEPControl_Reader()
            self.assertEqual(reader.ReadFile(str(step)), IFSelect_RetDone)
            self.assertEqual(reader.TransferRoots(), 1)
            classifier = BRepClass3d_SolidClassifier(reader.OneShape())
            for xyz, wanted in states:
                classifier.Perform(gp_Pnt(*xyz), 1e-7)
                self.assertEqual(classifier.State(), wanted, xyz)
            return receipt

    def test_carrier_reads_open_buried_and_restored_with_equal_revision_volume(self):
        self.checked(carrier(), "open")
        before = carrier(boss_depth=13, seat_start=22)
        after = carrier(boss_depth=13, seat_start=23)
        buried = self.checked(before, "overhead")
        opened = self.checked(after, "open")
        guard = buried["guard_mm"]
        self.assertEqual(
            buried["nominal"],
            dict(
                center_xy_mm=[0, 0],
                inner_radius_mm=20,
                outer_radius_mm=25,
                floor_z_mm=17,
                mouth_z_mm=22,
            ),
        )
        self.assertEqual(opened["nominal"]["floor_z_mm"], 18)
        want = math.pi * ((25 - guard) ** 2 - (20 + guard) ** 2)
        self.assertAlmostEqual(buried["overhead"]["volume_mm3"], want, places=6)
        self.assertEqual(buried["overhead"]["bounds_mm"][2::3], [22, 23])
        witness = buried["witness"]
        self.assertEqual(witness["cavity_xyz_mm"][:2], witness["material_xyz_mm"][:2])
        first = self.readback(
            before,
            buried,
            [
                ((22, 0, 22.5), TopAbs_IN),
                ((22, 0, 17.5), TopAbs_OUT),
                (witness["cavity_xyz_mm"], TopAbs_OUT),
                (witness["material_xyz_mm"], TopAbs_IN),
            ],
        )
        second = self.readback(after, opened, [((22, 0, 22.5), TopAbs_OUT), ((22, 0, 17.5), TopAbs_IN)])
        self.assertAlmostEqual(first["volume_mm3"], second["volume_mm3"], places=7)
        self.assertEqual(first["bounds_mm"], second["bounds_mm"])

    def test_local_cover_in_shifted_frame_uses_intersection_of_circle_and_strip(self):
        design = bench(rectangle(x=14, width=8, height=4, z=16, depth=1))
        for feature in design["features"]:
            feature["x"] += 14.5
            feature["y"] -= 7.25
        result = self.checked(design, "overhead")
        self.assertEqual(result["nominal"]["center_xy_mm"], [14.5, -7.25])
        r, a = 12 - result["guard_mm"], 2
        # Integrate sqrt(r² - y²) - 10 from y = -2 to 2 at one mm depth.
        want = a * math.sqrt(r * r - a * a) + r * r * math.asin(a / r) - 40
        self.assertAlmostEqual(result["overhead"]["volume_mm3"], want, places=6)
        self.assertEqual(result["overhead"]["bounds_mm"][2::3], [16, 17])
        self.assertTrue(24.5 < result["witness"]["material_xyz_mm"][0] < 26.5)

    def test_remote_higher_material_leaves_seat_open(self):
        design = bench(rectangle(x=33, width=8, height=4, z=8, depth=11))
        result = self.checked(design, "open")
        receipt = self.readback(design, result, [((33, 0, 18), TopAbs_IN), ((10, 0, 18), TopAbs_OUT)])
        self.assertEqual(receipt["bounds_mm"][5], 19)

    def test_narrow_covers_between_the_standard_radial_probes(self):
        tilt = 11.25
        x = 14.5 * math.cos(math.radians(tilt))
        y = 14.5 * math.sin(math.radians(tilt))
        design = bench(
            dict(rectangle(x=x, y=y, width=8.6, height=1.8, z=16, depth=1), angle=tilt),
            dict(rectangle(x=-x, y=-y, width=8.6, height=1.8, z=16, depth=1), angle=tilt + 180),
        )
        result = self.checked(design, "overhead")
        r, w = 12 - result["guard_mm"], 0.9
        area = w * math.sqrt(r * r - w * w) + r * r * math.asin(w / r) - 2 * 10.2 * w
        self.assertAlmostEqual(result["overhead"]["volume_mm3"], 2 * area, places=6)
        self.readback(
            design,
            result,
            [
                (result["witness"]["cavity_xyz_mm"], TopAbs_OUT),
                (result["witness"]["material_xyz_mm"], TopAbs_IN),
            ],
        )
        with patch.object(design_seat, "_witness", return_value=None):
            self.checked(design, "unknown", reason="obstruction_unconfirmed")

    def test_disjoint_overhead_regions_with_pilot_cut_last(self):
        design = bench(
            rectangle(x=-14, width=8, height=4, z=16, depth=1),
            rectangle(x=14, width=8, height=4, z=16, depth=1),
        )
        features = design["features"]
        features.append(features.pop(2))
        result = self.checked(design, "overhead", index=2)
        radius = 12 - result["guard_mm"]
        one_cover = 2 * math.sqrt(radius**2 - 4) + radius**2 * math.asin(2 / radius) - 40
        self.assertAlmostEqual(result["overhead"]["volume_mm3"], 2 * one_cover, places=6)
        self.readback(
            design, result, [((-11, 0, 16.5), TopAbs_IN), ((11, 0, 16.5), TopAbs_IN), ((0, 0, 6), TopAbs_OUT)]
        )

    def test_altered_cavity_floor_or_pilot_cannot_confirm_nominal_seat(self):
        modifications = (
            rectangle(x=14, width=8, height=4, z=13, depth=2),
            circle("pocket", 24, z=16, depth=4),
            circle("pad", 17, z=6, depth=0.5),
            circle("through", 2, x=-10),
        )
        for modification in modifications:
            with self.subTest(modification=modification):
                self.checked(bench(modification), "unknown", reason="seat_unconfirmed")

    def test_later_wider_cut_does_not_certify_the_erased_wall(self):
        design = bench(circle("pocket", 32, z=16, depth=3))
        earlier = self.checked(design, "unknown", reason="seat_unconfirmed")
        later = self.checked(design, "open", index=4)
        self.assertEqual(earlier["identity"], later["identity"])
        self.readback(design, later, [((12.1, 0, 14), TopAbs_OUT), ((16.1, 0, 14), TopAbs_IN)])

    def test_facing_off_the_whole_boss_erases_the_historic_wall(self):
        design = bench(circle("pocket", 42, z=16, depth=3))
        earlier = self.checked(design, "unknown", reason="seat_unconfirmed")
        self.readback(design, earlier, [((15, 0, 14), TopAbs_OUT), ((15, 0, 12), TopAbs_IN)])

    def test_local_breakout_can_leave_the_original_floor_intact(self):
        design = bench(rectangle(op="pocket", x=-13, y=0, width=4, height=2, z=16, depth=3))
        earlier = self.checked(design, "unknown", reason="seat_unconfirmed")
        self.readback(design, earlier, [((-12.5, 0, 14), TopAbs_OUT), ((12.5, 0, 14), TopAbs_IN)])

    def test_off_axis_residual_roof_cannot_be_called_clear(self):
        for thickness in (1e-6, 2e-6, 1e-4):
            design = bench(
                rectangle(x=14, y=4, width=8, height=2, z=16 - thickness, depth=1),
                circle("pocket", 42, z=18, depth=2),
            )
            with self.subTest(thickness=thickness):
                result = design_seat.assess(design, 3)
                self.assertIn(result["status"], ("overhead", "unknown"))
                self.readback(
                    design,
                    result,
                    [
                        ((11, 4, 14.5), TopAbs_OUT),
                        ((11, 4, 16 - thickness / 2), TopAbs_IN),
                        ((11, 0, 16 - thickness / 2), TopAbs_OUT),
                    ],
                )

    def test_finished_probe_with_kernel_warning_is_inconclusive(self):
        from studio.design_build import build_model

        design = bench()
        with TemporaryDirectory() as folder:
            model = build_model(design, Path(folder))
        with patch("OCP.BOPAlgo.BOPAlgo_BOP") as factory:
            op = factory.return_value
            op.HasErrors.return_value = False
            op.HasWarnings.return_value = True
            (result,) = design_seat.assess_verified(design, model, [3])
            self.assertEqual(result["status"], "unknown")
            self.assertIsNone(result["overhead"])
            self.assertIsNone(result["witness"])
            op.HasWarnings.assert_called_once()
            op.Shape.assert_not_called()

    def test_near_rim_proxy_with_real_thin_overlap_stays_unknown(self):
        radius = 12 - 1e-6
        design = bench(circle("pad", 40, z=16, depth=1), circle("pocket", radius * 2, z=17, depth=1))
        result = self.checked(design, "unknown", reason="material_near_seat_rim")
        # Material actually extends one nanometre into the nominal seat.
        self.readback(design, result, [((radius + 0.5e-6, 0, 16.5), TopAbs_IN), ((10, 0, 16.5), TopAbs_OUT)])

    def test_higher_wall_only_in_padded_exterior_stays_unknown(self):
        radius = 12 + 1e-6
        design = bench(circle("pad", 40, z=16, depth=1), circle("pocket", radius * 2, z=17, depth=1))
        result = self.checked(design, "unknown", reason="material_near_seat_rim")
        self.readback(design, result, [((12 - 0.5e-6, 0, 16.5), TopAbs_OUT), ((13, 0, 16.5), TopAbs_IN)])

    def test_warned_nanometre_roof_stays_unknown_despite_confirmed_point_sample(self):
        thickness = 1e-6
        design = bench(
            rectangle(x=14, width=8, height=4, z=16 - thickness, depth=1),
            circle("pocket", 42, z=18, depth=2),
        )
        # The STEP reopens with material below the mouth. On the pinned
        # kernel the volume intersection warns about two unsplittable
        # edges. Neither zero nor a definite volume follows from that probe.
        result = self.checked(design, "unknown", reason="unresolved_geometry")
        self.readback(design, result, [((11, 0, 16 - thickness / 2), TopAbs_IN), ((11, 0, 16.5), TopAbs_OUT)])

    def test_measurable_cover_starts_below_the_mouth(self):
        thickness = 1e-6
        design = bench(rectangle(x=14, width=8, height=4, z=16 - thickness, depth=1))
        result = self.checked(design, "overhead")
        lower, upper = result["overhead"]["bounds_mm"][2::3]
        self.assertAlmostEqual(lower, 16 - thickness, delta=1.1e-7)
        self.assertAlmostEqual(upper, 17 - thickness, delta=1.1e-7)
        self.readback(design, result, [((11, 0, 16 - thickness / 2), TopAbs_IN), ((11, 0, 16.5), TopAbs_IN)])

    def test_unsupported_or_unresolved_seat_has_no_overhead_measurement(self):
        self.checked(bench(), "unknown", index=2, reason="unsupported_seat")
        self.checked(bench(pilot=24 - 2e-6), "unknown", reason="insufficient_resolution")
        design = bench()
        design["features"][2]["x"] = 1
        self.checked(design, "unknown", reason="unsupported_seat")
        design = bench()
        design["features"][2:2] = [circle("through", 10)]
        self.checked(design, "unknown", index=4, reason="unsupported_seat")
        design = bench()
        design["features"][2]["pattern"] = dict(kind="grid", columns=2, rows=1, dx=30, dy=0)
        self.checked(design, "unknown", reason="unsupported_seat")
        with patch.object(design_seat, "_clip", side_effect=ValueError("Unresolved probe")):
            self.checked(bench(), "unknown", reason="unresolved_geometry")

    def test_invalid_plan_index_and_build_error_propagate(self):
        design = bench()
        untouched = deepcopy(design)
        for index in (True, -1, 4, "3"):
            with self.assertRaisesRegex(ValueError, "feature index"):
                design_seat.assess(design, index)
        with self.assertRaises(design_plan.Invalid):
            design_seat.assess({"dimension": "not a plan"}, 3)
        with patch.object(design_solid, "build", side_effect=RuntimeError("STEP failed")):
            with self.assertRaisesRegex(RuntimeError, "STEP failed"):
                design_seat.assess(design, 3)
        self.assertEqual(design, untouched)


if __name__ == "__main__":
    unittest.main()

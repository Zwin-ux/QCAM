"""Exercise exact manual feature history through the public STEP builder."""

import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import project

if not project.has_step():
    raise unittest.SkipTest("The pinned optional STEP kernel is unavailable")

from OCP.Bnd import Bnd_Box
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepClass3d import BRepClass3d_SolidClassifier
from OCP.BRepGProp import BRepGProp
from OCP.gp import gp_Pnt
from OCP.GProp import GProp_GProps
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_Reader
from OCP.TopAbs import TopAbs_IN, TopAbs_OUT, TopAbs_SHELL, TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer

import design_solid
import exact


def _plan(*features):
    return {"format": "qcam.design/1", "units": "mm", "features": list(features)}


def _rectangle(*, width=40, height=30, radius=0, angle=0, x=0, y=0, z=0, depth=6):
    return dict(
        op="pad",
        shape="rectangle",
        width=width,
        height=height,
        radius=radius,
        angle=angle,
        x=x,
        y=y,
        z=z,
        depth=depth,
    )


def _circle(op, diameter, *, x=0, y=0, **fields):
    return dict(op=op, shape="circle", x=x, y=y, diameter=diameter, **fields)


def _slot(op, length, width, *, x=0, y=0, angle=0, **fields):
    return dict(op=op, shape="slot", x=x, y=y, length=length, width=width, angle=angle, **fields)


def _explore(shape, kind):
    explorer = TopExp_Explorer(shape, kind)
    while explorer.More():
        yield explorer.Current()
        explorer.Next()


class DesignSolidTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(prefix="qcam-design-solid-test-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def _directory(self, name):
        destination = self.root / name
        destination.mkdir()
        return destination

    def _bounds(self, shape):
        bounds = Bnd_Box()
        BRepBndLib.AddOptimal_s(shape, bounds, False, False)
        return bounds.Get()

    def _volume(self, shape):
        properties = GProp_GProps()
        BRepGProp.VolumeProperties_s(shape, properties, True, True, False)
        return properties.Mass()

    def _read(self, path):
        with exact._step_session():
            reader = STEPControl_Reader()
            self.assertEqual(reader.ReadFile(str(path)), IFSelect_RetDone)
            self.assertEqual(reader.NbRootsForTransfer(), 1)
            self.assertEqual(reader.TransferRoots(), 1)
            shape = reader.OneShape()
        solids = list(_explore(shape, TopAbs_SOLID))
        self.assertEqual(len(solids), 1)
        return solids[0]

    def _check_points(self, solid, *, material=(), empty=()):
        for points, expected in ((material, TopAbs_IN), (empty, TopAbs_OUT)):
            for point in points:
                with self.subTest(point=point):
                    check = BRepClass3d_SolidClassifier(solid, gp_Pnt(*point), 1e-7)
                    self.assertEqual(check.State(), expected)

    def _check_build(self, name, plan, volumes, bounds):
        destination = self._directory(name)
        returned, report = design_solid.build(plan, destination)
        path = destination / "model.step"
        self.assertEqual(list(destination.iterdir()), [path])
        self.assertEqual(set(report), {"volume_mm3", "bounds_mm", "solids", "stages"})
        self.assertEqual(report["solids"], 1)
        self.assertEqual(len(report["stages"]), len(volumes))
        for stage, expected in zip(report["stages"], volumes):
            self.assertEqual(set(stage), {"volume_mm3", "bounds_mm"})
            self.assertAlmostEqual(stage["volume_mm3"], expected, delta=1e-6)
        self.assertAlmostEqual(report["volume_mm3"], volumes[-1], delta=1e-6)
        for actual, expected in zip(report["bounds_mm"], bounds):
            self.assertAlmostEqual(actual, expected, delta=1e-7)
        reopened = self._read(path)
        for solid in (returned, reopened):
            self.assertEqual(solid.ShapeType(), TopAbs_SOLID)
            self.assertTrue(BRepCheck_Analyzer(solid).IsValid())
            self.assertEqual(len(list(_explore(solid, TopAbs_SHELL))), 1)
            self.assertAlmostEqual(self._volume(solid), volumes[-1], delta=1e-6)
            for actual, expected in zip(self._bounds(solid), bounds):
                self.assertAlmostEqual(actual, expected, delta=1e-7)
        return returned, reopened, report, path

    def test_pocket_presets_could_cover_an_open_seat_on_one_side(self):
        from test_design_changes import stacked_carrier
        from studio import design_changes

        raised, lowered = stacked_carrier(12), stacked_carrier(11)
        levels = design_changes.summarize(raised, lowered)[-1].levels
        self.assertFalse(levels.choices)
        self.assertIn("Another extrusion", levels.manual_note)
        left, right = (-22.5, 0, 21.5), (22.5, 0, 21.5)
        for name, plan, changes in (
            ("original", raised, False),
            ("revised", lowered, False),
            ("depth", stacked_carrier(11, seat_start=21), True),
            ("floor", stacked_carrier(11, seat_start=21, seat_depth=4), True),
        ):
            with self.subTest(plan=name):
                folder = self._directory(name)
                design_solid.build(plan, folder)
                reopened = self._read(folder / "model.step")
                self._check_points(reopened, empty=(left,), material=(right,) if changes else ())
                if not changes:
                    self._check_points(reopened, empty=(right,))

    def test_concave_polygon_boss_rotated_slot_pocket_and_grid(self):
        # A skewed six-edge plate with a concave top-right shoulder.
        points = [[-38, -23], [33, -24], [39, 12], [21, 12], [21, 24], [-35, 21]]
        plan = _plan(
            dict(op="pad", shape="polygon", points=list(reversed(points)), z=0, depth=6),
            _circle("pad", 14, x=-10, z=6, depth=4),
            _slot("pocket", 14, 4, x=12, y=-3, angle=30, z=6, depth=2),
            _circle("through", 4, x=-24, y=-13, pattern=dict(kind="grid", columns=2, rows=2, dx=48, dy=20)),
        )
        base = 3177.5 * 6
        with_boss = base + math.pi * 7**2 * 4
        with_pocket = with_boss - ((14 - 4) * 4 + math.pi * 2**2) * 2
        with_grid = with_pocket - 4 * math.pi * 2**2 * 6
        returned, reopened, report, path = self._check_build(
            "compound", plan, [base, with_boss, with_pocket, with_grid], [-38, -24, 0, 39, 24, 10]
        )
        self.assertEqual([stage["bounds_mm"][5] for stage in report["stages"]], [6, 10, 10, 10])
        for solid in (returned, reopened):
            self._check_points(
                solid,
                material=((-10, 0, 8), (12, -3, 3), (27, -13, 3), (20, 18, 3)),
                empty=(
                    (-1, 0, 8),
                    (12, -3, 5),
                    (30, 18, 3),
                    (-24, -13, 3),
                    (24, -13, 3),
                    (-24, 7, 3),
                    (24, 7, 3),
                    # This witness is inside the rotated pocket and outside a horizontal alternative.
                    (16, -0.5, 5),
                ),
            )
        repeat = self._directory("repeat")
        design_solid.build(plan, repeat)
        self.assertEqual(path.read_bytes(), (repeat / "model.step").read_bytes())
        self.assertNotIn(bytes(self.root), path.read_bytes())

    def test_radial_pattern_rotates_slot_profiles_and_their_centers(self):
        plan = _plan(
            _circle("pad", 90, z=0, depth=6),
            _slot("through", 12, 4, x=22, pattern=dict(kind="radial", count=4)),
        )
        base = math.pi * 45**2 * 6
        final = base - 4 * ((12 - 4) * 4 + math.pi * 2**2) * 6
        returned, reopened, _, _ = self._check_build("radial", plan, [base, final], [-45, -45, 0, 45, 45, 6])
        for solid in (returned, reopened):
            self._check_points(
                solid, material=((4.5, 22, 3), (0, 0, 3)), empty=((0, 27, 3), (27, 0, 3), (0, -27, 3))
            )

    def test_maximal_rectangle_radius_and_equal_slot_dimensions(self):
        plan = _plan(
            _rectangle(width=4, height=8, radius=2, angle=90, depth=2),
            _slot("through", 1.2, 1.2),
        )
        base = ((8 - 4) * 4 + math.pi * 2**2) * 2
        final = base - math.pi * 0.6**2 * 2
        solid, _, _, _ = self._check_build("capsule", plan, [base, final], [-4, -2, 0, 4, 2, 2])
        self._check_points(solid, material=((2, 0, 1), (0.65, 0, 1)), empty=((0, 0, 1), (3.8, 1.6, 1)))

    def test_overlapping_pad_grid_can_grow_backwards_from_the_attached_copy(self):
        for x, pitch in ((24, 10), (44, -10)):
            rib = _rectangle(width=12, height=10, x=x, z=6, depth=3)
            rib["pattern"] = dict(kind="grid", columns=3, rows=1, dx=pitch, dy=0)
            plan = _plan(_rectangle(), rib)
            _, solid, _, _ = self._check_build(
                "rib-" + str(x), plan, [7200, 7200 + 32 * 10 * 3], [-20, -15, 0, 50, 15, 9]
            )
            self._check_points(
                solid,
                material=((19, 0, 5), (19, 0, 7), (30, 0, 7), (49, 0, 7)),
                empty=((49, 0, 5), (49, 6, 7), (17, 0, 7)),
            )
        # A gap between copies must still fail with the original sketch index.
        rib["pattern"]["dx"] = -13
        destination = self._directory("gap")
        with self.assertRaisesRegex(ValueError, "Feature 2, instance 1.*one solid"):
            design_solid.build(_plan(_rectangle(), rib), destination)
        self.assertEqual(list(destination.iterdir()), [])

    def test_radial_pads_can_attach_via_another_sector(self):
        # Only the third disc contacts the base. Neighbouring discs overlap.
        base = _rectangle(x=-11, width=8, height=8)
        ring = _circle("pad", 18, x=11, z=6, depth=3, pattern=dict(kind="radial", count=4))
        d = 11 * math.sqrt(2)
        lens = 2 * 81 * math.acos(d / 18) - d * math.sqrt(324 - d * d) / 2
        _, solid, _, _ = self._check_build(
            "ring", _plan(base, ring), [384, 384 + 12 * (math.pi * 81 - lens)], [-20, -20, 0, 20, 20, 9]
        )
        self._check_points(
            solid,
            material=((-11, 0, 3), (11, 0, 7), (0, 11, 7), (0, -11, 7)),
            empty=((11, 0, 3), (15, 14, 7)),
        )

    def test_cut_grid_can_trim_material_that_would_split_off(self):
        pad = _rectangle(width=20, height=10, depth=2)
        for op in ("through", "pocket"):
            for seed, pitch in ((-7, 7), (0, -7)):
                with self.subTest(operation=op, seed=seed):
                    cut = _rectangle(width=8, height=12, x=seed, z=2, depth=2)
                    cut["op"] = op
                    if op == "through":
                        cut.pop("z")
                        cut.pop("depth")
                    cut["pattern"] = dict(kind="grid", columns=2, rows=1, dx=pitch, dy=0)
                    _, solid, _, _ = self._check_build(
                        f"trim-{op}-{seed}", _plan(pad, cut), [400, 120], [4, -5, 0, 10, 5, 2]
                    )
                    self._check_points(
                        solid, material=((4.05, 0, 0.1), (4.05, 0, 1.9)), empty=((3.95, 0, 0.1), (-9, 0, 1.9))
                    )

    def test_pad_pattern_can_close_an_intermediate_pinched_contact(self):
        base = _rectangle(width=24, height=24, depth=1)
        corner = _rectangle(x=4, y=4, width=2, height=2, z=1, depth=1)
        for seed, pitch in ((0, 6), (6, -6)):
            with self.subTest(seed=seed):
                pad = _rectangle(x=seed, y=seed, width=6, height=6, z=1, depth=1)
                pad["pattern"] = dict(kind="grid", columns=2, rows=2, dx=pitch, dy=pitch)
                _, solid, _, _ = self._check_build(
                    f"corner-{seed}", _plan(base, corner, pad), [576, 580, 720], [-12, -12, 0, 12, 12, 2]
                )
                self._check_points(
                    solid,
                    material=((3, 3, 1.5), (8.9, 8.9, 1.5), (9.1, 0, 0.5)),
                    empty=((9.1, 0, 1.5), (-3.1, 0, 1.5)),
                )

    def test_pocket_pattern_can_open_an_intermediate_internal_void(self):
        radius = 4.6
        overlap = 2 * radius**2 * math.acos(4 / (2 * radius)) - 2 * math.sqrt(4 * radius**2 - 16)
        exterior = radius**2 * math.acos(4 / radius) - 4 * math.sqrt(radius**2 - 16)
        area = 2 * math.pi * radius**2 - overlap - exterior
        base = _rectangle(width=20, height=10, depth=2)
        for seed, pitch in ((2, 4), (6, -4)):
            with self.subTest(seed=seed):
                cut = _circle("pocket", 9.2, x=seed, z=1.5, depth=1)
                cut["pattern"] = dict(kind="grid", columns=2, rows=1, dx=pitch, dy=0)
                _, solid, _, _ = self._check_build(
                    f"side-pocket-{seed}", _plan(base, cut), [400, 400 - area], [-10, -5, 0, 10, 5, 2]
                )
                self._check_points(
                    solid,
                    material=((2, 0, 0.45), (9.95, 0, 1.55), (9.95, 3, 1)),
                    empty=((2, 0, 0.55), (6, 0, 1), (9.95, 0, 1), (10.05, 0, 1)),
                )

    def test_pattern_stops_at_unclassified_kernel_failure(self):
        base = _rectangle(width=24, height=24, depth=1)
        pad = _rectangle(width=4, height=4, z=1, depth=1)
        pad["pattern"] = dict(kind="grid", columns=2, rows=1, dx=6, dy=0)
        destination = self._directory("failed-boolean")
        with patch.object(design_solid, "_boolean", side_effect=RuntimeError) as operation:
            with self.assertRaisesRegex(ValueError, "Feature 2, instance 1"):
                design_solid.build(_plan(base, pad), destination)
        self.assertEqual(operation.call_count, 1)
        self.assertEqual(list(destination.iterdir()), [])

    def test_retry_refuses_unresolved_splits_and_postponed_missed_copies(self):
        base = _rectangle(width=20, height=10, depth=2)
        for name, seed, pitch, reason in (
            ("two-splits", -3, 6, "instance 1.*one solid"),
            ("split-and-miss", 0, 30, "instance 2.*does not change"),
        ):
            with self.subTest(case=name):
                cut = _rectangle(x=seed, width=2, height=12)
                cut.update(op="through", pattern=dict(kind="grid", columns=2, rows=1, dx=pitch, dy=0))
                cut.pop("z")
                cut.pop("depth")
                destination = self._directory(name)
                with self.assertRaisesRegex(ValueError, reason):
                    design_solid.build(_plan(base, cut), destination)
                self.assertEqual(list(destination.iterdir()), [])

    def test_refuses_disconnected_no_effect_cavity_and_failed_pattern_items(self):
        cases = {
            "detached pad": (_plan(_rectangle(), _circle("pad", 4, x=30, z=6, depth=2)), "one solid"),
            "tangent pad": (_plan(_rectangle(), _circle("pad", 4, x=22, z=0, depth=6)), "one solid"),
            "buried pad": (_plan(_rectangle(), _circle("pad", 4, z=1, depth=2)), "does not change"),
            "sealed cavity": (_plan(_rectangle(), _circle("pocket", 4, z=3, depth=1)), "enclosed void"),
            "used twice": (
                _plan(_rectangle(), _circle("through", 4), _circle("through", 4)),
                "does not change",
            ),
            "all stock cut": (_plan(_rectangle(), _circle("through", 60)), "one solid"),
            "grid miss": (
                _plan(
                    _rectangle(),
                    _circle("through", 4, pattern=dict(kind="grid", columns=2, rows=1, dx=30, dy=0)),
                ),
                "instance 2",
            ),
        }
        for index, (label, (plan, reason)) in enumerate(cases.items()):
            with self.subTest(case=label):
                destination = self._directory(f"refused-{index}")
                with self.assertRaisesRegex(ValueError, reason):
                    design_solid.build(plan, destination)
                self.assertEqual(list(destination.iterdir()), [])

    def test_refuses_tangent_through_cut_with_nonmanifold_edge(self):
        cases = {
            "wall": _plan(_rectangle(), _circle("through", 4, x=18)),
            "neighbour": _plan(_rectangle(), _circle("through", 4, x=-4), _circle("through", 4)),
        }
        for name, plan in cases.items():
            with self.subTest(case=name):
                destination = self._directory("tangent-" + name)
                with self.assertRaisesRegex(ValueError, "nonmanifold edge"):
                    design_solid.build(plan, destination)
                self.assertEqual(list(destination.iterdir()), [])

    def test_accepts_through_cut_with_small_web_or_open_notch(self):
        base = 40 * 30 * 6
        bounds = [-20, -15, 0, 20, 15, 6]
        for label, offset in (("web", -0.01), ("notch", 0.01)):
            with self.subTest(case=label):
                center = 18 + offset
                plan = _plan(_rectangle(), _circle("through", 4, x=center))
                if offset < 0:
                    area_outside = 0.0
                else:
                    distance = 20 - center
                    area_outside = 4 * math.acos(distance / 2) - distance * math.sqrt(4 - distance**2)
                solid, _, _, _ = self._check_build(
                    label, plan, [base, base - (4 * math.pi - area_outside) * 6], bounds
                )
                if offset < 0:
                    self._check_points(solid, material=((19.995, 0, 3),), empty=((19.985, 0, 3),))
                else:
                    self._check_points(solid, material=((19.995, 1, 3),), empty=((19.995, 0, 3),))

    def test_refuses_opposed_bores_that_touch_at_one_vertex(self):
        pad = _rectangle(width=144, height=96, radius=12, depth=10)
        low_bore = _circle("through", 6, x=-3)
        boss = _circle("pad", 76, z=10, depth=12)
        destination = self._directory("touching-bore-ends")
        plan = _plan(pad, low_bore, boss, _circle("pocket", 6, x=3, z=22, depth=12))
        with self.assertRaisesRegex(ValueError, "nonmanifold vertex"):
            design_solid.build(plan, destination)
        self.assertEqual(list(destination.iterdir()), [])

        base = (144 * 96 - (4 - math.pi) * 12**2) * 10
        bored = base - math.pi * 3**2 * 10
        raised = bored + math.pi * 38**2 * 12
        final = raised - math.pi * 3**2 * 12
        bounds = [-72, -48, 0, 72, 48, 22]
        for label, x in (("open-between-ends", 2.95), ("space-between-ends", 3.05)):
            with self.subTest(case=label):
                valid = _plan(pad, low_bore, boss, _circle("pocket", 6, x=x, z=22, depth=12))
                solid, _, _, _ = self._check_build(label, valid, [base, bored, raised, final], bounds)
                point = (-0.025, 0, 10)
                if x < 3:
                    self._check_points(solid, empty=(point,))
                else:
                    self._check_points(solid, material=((0.025, 0, 10),))

    def test_valid_step_with_same_bounds_and_volume_cannot_substitute_a_moved_bore(self):
        left = _plan(_rectangle(), _circle("through", 4, x=-8))
        right = _plan(_rectangle(), _circle("through", 4, x=8))
        base = 40 * 30 * 6
        volumes = [base, base - math.pi * 2**2 * 6]
        bounds = [-20, -15, 0, 20, 15, 6]
        _, expected, _, _ = self._check_build("left-bore", left, volumes, bounds)
        _, alternate, _, foreign_step = self._check_build("right-bore", right, volumes, bounds)
        self._check_points(expected, material=((8, 0, 3),), empty=((-8, 0, 3),))
        self._check_points(alternate, material=((-8, 0, 3),), empty=((8, 0, 3),))

        destination = self._directory("substitution")
        with patch.object(
            exact, "_write_step", side_effect=lambda _shape, path: path.write_bytes(foreign_step.read_bytes())
        ):
            with self.assertRaisesRegex(RuntimeError, "material differs"):
                design_solid.build(left, destination)
        self.assertEqual(list(destination.iterdir()), [])

    def test_readback_refuses_a_small_shifted_pocket_on_large_stock(self):
        pad = _rectangle(width=500, height=500, depth=100)
        intended = _plan(pad, _circle("pocket", 0.2, x=0, z=100, depth=0.1))
        substituted = _plan(pad, _circle("pocket", 0.2, x=0.1, z=100, depth=0.1))
        expected = [25_000_000, 25_000_000 - math.pi * 0.1**2 * 0.1]
        bounds = [-250, -250, 0, 250, 250, 100]
        _, correct, _, _ = self._check_build("tiny-pocket", intended, expected, bounds)
        _, moved, _, foreign_step = self._check_build("moved-tiny-pocket", substituted, expected, bounds)
        point = (-0.05, 0, 99.95)
        self._check_points(correct, empty=(point,))
        self._check_points(moved, material=(point,))

        destination = self._directory("tiny-substitution")
        with patch.object(
            exact, "_write_step", side_effect=lambda _shape, path: path.write_bytes(foreign_step.read_bytes())
        ):
            with self.assertRaisesRegex(RuntimeError, "material differs"):
                design_solid.build(intended, destination)
        self.assertEqual(list(destination.iterdir()), [])

    def test_validates_before_modeling_and_keeps_occupied_destinations(self):
        destination = self._directory("invalid")
        with patch.object(exact, "_xy_prism", side_effect=AssertionError("Invalid plan reached OCCT")):
            with self.assertRaises(ValueError):
                design_solid.build(_plan(_rectangle(radius=100)), destination)
        self.assertEqual(list(destination.iterdir()), [])

        occupied = self._directory("occupied")
        existing = occupied / "model.step"
        existing.write_bytes(b"existing output")
        with self.assertRaisesRegex(ValueError, "empty directory"):
            design_solid.build(_plan(_rectangle()), occupied)
        self.assertEqual(list(occupied.iterdir()), [existing])
        self.assertEqual(existing.read_bytes(), b"existing output")

        physical = self._directory("physical")
        alias = self.root / "alias"
        alias.symlink_to(physical, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "empty directory"):
            design_solid.build(_plan(_rectangle()), alias)
        self.assertEqual(list(physical.iterdir()), [])


if __name__ == "__main__":
    unittest.main()

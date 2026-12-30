"""Compare radial cuts with direct areas, separated bands and independent material probes."""

from copy import deepcopy
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import design_section
import project


def material(section, u, z):
    for start, end, points in section["bands"]:
        if start < z < end:
            return any(a < u < b for a, b in zip(points[::2], points[1::2]))
    return False


class BandTests(unittest.TestCase):
    def test_cross_check_against_discrete_occupancy_on_128_lattice_pairs(self):
        from random import Random

        rng = Random(260429)

        def generate():
            cells = set()
            bands = []
            for z in range(-4, 8):
                row = [rng.randrange(3) != 0 for _ in range(21)]
                cells.update((i - 10, z) for i, full in enumerate(row) if full)
                edges = [k - 10 for k, (a, b) in enumerate(zip([False] + row, row + [False])) if a != b]
                if not edges:
                    continue
                if bands and bands[-1][2] == edges and bands[-1][1] == z:
                    bands[-1][1] = z + 1
                else:
                    bands.append([z, z + 1, edges])
            return dict(bands=bands, center_xy_mm=[0, 0], unit_xy=[1, 0]), cells

        for _ in range(128):
            a, left = generate()
            b, right = generate()
            self.assertEqual(design_section.differences(a, b), (len(left - right), len(right - left)))

    def test_single_plane_differences_preserve_overlapping_and_separate_bands(self):
        def cut(bands, unit=(1, 0)):
            return dict(bands=bands, center_xy_mm=[0, 0], unit_xy=list(unit))

        a = cut([[0, 2, [-5, -2, 0, 2, 4, 5]], [2, 5, [0, 4]]])
        b = cut([[1, 2, [-4, 4]], [2, 3, [1, 2, 3, 4]], [4, 6, [0, 4]]])
        # Removed by Z interval: 6,2,2,4,0,0. Added: 0,4,0,0,0,4.
        self.assertEqual(design_section.differences(a, b), (14, 8))
        self.assertEqual(design_section.differences(b, a), (8, 14))
        self.assertEqual(design_section.differences(a, a), (0, 0))
        self.assertIsNone(design_section.differences(a, None))
        with self.assertRaises(ValueError):
            design_section.differences(a, cut(b["bands"], (0, 1)))

    def test_steps_inner_void_island_and_shared_faces(self):
        # A 10 by 10 frame surrounds a 6 by 6 gap and a small island.
        edges = [
            ((u, low), (u, high))
            for u, low, high in [
                (0, 0, 10),
                (10, 0, 10),
                (2, 2, 8),
                (8, 2, 8),
                (4, 4, 6),
                (6, 4, 6),
                (5, 4, 6),
                (5, 4, 6),
            ]
        ]
        bands = design_section._bands(edges)
        self.assertEqual(design_section._area(bands, (0, 0, 10, 10)), 68)
        self.assertEqual(bands[2], [4, 6, [0, 2, 4, 6, 8, 10]])
        for invalid in ([((1, 1), (2, 2))], [], edges[:-1]):
            with self.assertRaises(ValueError):
                design_section._bands(invalid)

    def test_nearby_levels_do_not_fill_a_gap_with_material(self):
        edges = [((x, z0), (x, z1)) for x in (0, 10) for z0, z1 in ((0, 1), (1 + 5e-9, 2))]
        with self.assertRaises(ValueError):
            design_section._bands(edges)
        with self.assertRaises(ValueError):
            design_section._area([[0, 1, [0, 10]], [1 + 5e-9, 2, [0, 10]]], (0, 0, 10, 2))
        # Repeated coordinates can still cancel at a true common face.
        shared = [((x, z0), (x, z1)) for x in (0, 10) for z0, z1 in ((0, 1), (1, 2))]
        self.assertEqual(design_section._bands(shared), [[0, 2, [0, 10]]])

    def test_refuses_malformed_or_detached_evidence(self):
        receipt = dict(plan="a" * 64, step="b" * 64, geometry={"bounds_mm": [0, 0, 0, 10, 9, 8]})
        section = dict(
            format=design_section.FORMAT,
            plan=receipt["plan"],
            step=receipt["step"],
            center_xy_mm=[0, 0],
            unit_xy=[1, 0],
            area_mm2=32,
            contacts_mm=[1.0],
            walls_mm=[[0.999998, 1.000002]],
            guard_mm=2e-6,
            bands=[[0, 4, [0, 2, 4, 10]]],
        )

        def check(s):
            return design_section.validate(s, receipt, [0, 0], [1, 0])

        self.assertEqual(check(section), section)
        for bad in (
            dict(step="c" * 64),
            dict(plan="e" * 64),
            dict(unit_xy=[True, 0]),
            dict(center_xy_mm=[1, 0]),
            dict(area_mm2=math.inf),
            dict(area_mm2=31),
            dict(guard_mm=0),
            dict(guard_mm=True),
            dict(walls_mm=[[0, 2], [1, 2]]),
            dict(walls_mm=[[-1, -1]]),
            dict(walls_mm=[[1, 2], [2, 3]]),
            dict(walls_mm=[[1, 0]]),
            dict(walls_mm=[[0, float("nan")]]),
            dict(walls_mm=["1"]),
            dict(walls_mm=[[1, 2, 3]]),
            dict(contacts_mm=[False]),
            dict(contacts_mm=[1, 1]),
            dict(contacts_mm=[4]),
            dict(contacts_mm=[1, -1e-5]),
            dict(contacts_mm=[11]),
            dict(contacts_mm=[2, 3]),
            dict(contacts_mm="bad"),
            dict(format="untrusted"),
            dict(path="local"),
            dict(bands=[[0, 4, [0, 8, 5]]]),
            dict(bands=[[0, 4, [0, 6, 5, 7]]]),
            dict(bands=[[0, 4, [-1, 7]]]),
            dict(bands=[[5, 9, [0, 8]]]),
            dict(bands=[[1, 5, [0, 4]], [3, 7, [0, 4]]]),
            dict(bands=[[0, 4, [0, float("nan")]]]),
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                check(dict(section, **bad))


@unittest.skipUnless(project.has_step(), "The optional pinned STEP kernel is unavailable")
class SolidSectionTests(unittest.TestCase):
    def model(self, plan):
        from studio.design_build import build_model

        with TemporaryDirectory() as work:
            return build_model(plan, Path(work))

    def test_same_area_different_floor_and_roof_at_four_angles(self):
        from test_design_delta import carrier

        models = [self.model(carrier(40, 13, start)) for start in (22, 23)]
        for angle, area in [(0, 1036), (22.5, 1576.644768421), (45, 1145.645019878), (90, 748)]:
            u = math.radians(angle)
            direction = [math.cos(u), math.sin(u)]
            for repaired, model in enumerate(models):
                with self.subTest(angle=angle, repaired=repaired):
                    data = design_section.cut(model, [0, 0], direction)
                    self.assertIsNotNone(data)
                    self.assertEqual(data["step"], model[1]["step"])
                    self.assertAlmostEqual(data["area_mm2"], area, places=6)
                    for sign in (-1, 1):
                        for z, expected in [
                            (16.5, True),
                            (17.5, bool(repaired)),
                            (18.5, False),
                            (22.5, not repaired),
                        ]:
                            self.assertIs(material(data, sign * 22.5, z), expected)
                        self.assertIs(material(data, sign * 31, 12), angle == 22.5)
                        self.assertIs(material(data, sign * 10, 8), False)
                        self.assertIs(material(data, sign * 40, 7), True)
                        if angle != 90:
                            self.assertIs(material(data, sign * 54, 7), angle != 0)

    def test_half_chord_and_tangent_at_an_offset_bore(self):
        from test_design_delta import plan, rectangle

        model = self.model(plan(rectangle(), dict(op="through", shape="circle", x=18, y=2, diameter=4)))
        for y in (-0.5, -0.01, 0, 0.01, 0.5, 2):
            with self.subTest(y=y):
                cut = design_section.cut(model, [0, y], [1, 0])
                half = math.sqrt(max(0, 4 - (2 - y) ** 2))
                if y == 0 and cut is None:
                    # Contact with no resolvable planar region is inconclusive.
                    continue
                self.assertIsNotNone(cut)
                self.assertAlmostEqual(cut["area_mm2"], (100 - 2 * half) * 8, places=6)
                if y:
                    self.assertEqual(material(cut, 18, 4), y < 0)
                self.assertTrue(material(cut, 18 + half + 0.01, 4))

    def test_round_contact_stays_guarded_when_the_drawing_edges_cancel(self):
        from OCP.BRepClass3d import BRepClass3d_SolidClassifier
        from OCP.TopAbs import TopAbs_IN, TopAbs_ON
        from OCP.gp import gp_Pnt
        from studio import seat_probe
        from test_design_seat import bench, circle

        model = self.model(bench(circle("through", 4, x=27, y=2)))
        classifier = BRepClass3d_SolidClassifier(model[0])
        for sign in (1, -1):
            data = design_section.cut(model, [0, 0], [sign, 0])
            self.assertIsNotNone(data)
            for x in (26.99, 27.0, 27.01):
                classifier.Perform(gp_Pnt(x, 0, 5), 1e-7)
                self.assertEqual(classifier.State(), TopAbs_ON if x == 27 else TopAbs_IN)
                reading = seat_probe.sample(data, sign * x, 2e-6)
                if x == 27:
                    self.assertEqual(reading, seat_probe.Sample("edge", ()))
                else:
                    self.assertEqual(reading.spans, ((0, 8),))
            for offset in (-1e-6, 1e-6):
                self.assertEqual(seat_probe.sample(data, sign * 27 + offset, 2e-6).status, "edge")

    def test_coincident_pocket_wall_is_neither_a_cut_nor_a_solid_plate(self):
        from OCP.BRepClass3d import BRepClass3d_SolidClassifier
        from OCP.TopAbs import TopAbs_IN, TopAbs_ON, TopAbs_OUT
        from OCP.gp import gp_Pnt
        from studio import seat_probe
        from test_design_seat import bench, rectangle

        model = self.model(bench(rectangle(op="pocket", width=8, height=4, x=30, y=2, z=8, depth=4)))
        classifier = BRepClass3d_SolidClassifier(model[0])
        for y, state, height in ((0, TopAbs_ON, None), (-0.01, TopAbs_IN, 8), (0.01, TopAbs_OUT, 4)):
            classifier.Perform(gp_Pnt(30, y, 5), 1e-7)
            self.assertEqual(classifier.State(), state)
            section = design_section.cut(model, [0, y], [1, 0])
            if height is None:
                self.assertIsNone(section)
            else:
                self.assertEqual(seat_probe.sample(section, 30, 2e-6).spans, ((0, height),))
        self.assertIsNotNone(design_section.cut(model, [0, 0], [0, 1]))

    def test_warned_kernel_and_unattached_contact_edges_hide_the_section(self):
        from OCP.BRep import BRep_Builder
        from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakeEdge
        from OCP.gp import gp_Pln, gp_Pnt, gp_Ax3, gp_Dir
        from OCP.TopoDS import TopoDS_Compound
        from test_design_delta import plan, rectangle
        import design_solid

        model = self.model(plan(rectangle()))
        axes = gp_Ax3(gp_Pnt(0, 0, 0), gp_Dir(0, -1, 0), gp_Dir(1, 0, 0))
        face = BRepBuilderAPI_MakeFace(gp_Pln(axes), 0, 10, 0, 8).Face()
        compound = TopoDS_Compound()
        builder = BRep_Builder()
        builder.MakeCompound(compound)
        builder.Add(compound, face)
        # Parity over all edges would falsely move one 2 × 8 strip and
        # still agree with the face area. Only the face bounds material.
        for x in (2, 4, 12, 14):
            builder.Add(compound, BRepBuilderAPI_MakeEdge(gp_Pnt(x, 0, 0), gp_Pnt(x, 0, 8)).Edge())
        with patch.object(design_solid, "_probe_boolean", return_value=compound):
            self.assertIsNone(design_section.cut(model, [0, 0], [1, 0]))
        with patch("OCP.BOPAlgo.BOPAlgo_BOP") as factory:
            op = factory.return_value
            op.HasErrors.return_value = False
            op.HasWarnings.return_value = True
            op.Shape.return_value = face
            self.assertIsNone(design_section.cut(model, [0, 0], [1, 0]))
            op.HasWarnings.assert_called_once()
            op.Shape.assert_not_called()

    def test_reversing_plane_changes_which_side_contains_a_hole(self):
        from test_design_delta import plan, rectangle

        shape = plan(rectangle(x=6, y=-7), dict(op="through", shape="circle", x=18, y=-7, diameter=4))
        original = deepcopy(shape)
        model = self.model(shape)
        for direction in (1, -1):
            cut = design_section.cut(model, [6, -7], [direction, 0])
            self.assertAlmostEqual(cut["area_mm2"], 96 * 8, places=7)
            self.assertFalse(material(cut, 12 * direction, 4))
            self.assertTrue(material(cut, -12 * direction, 4))
        self.assertEqual(original, shape)
        self.assertIsNone(design_section.cut(model, [6, -7], [0, 0]))
        with patch.object(design_section, "_intersect", side_effect=ValueError):
            self.assertIsNone(design_section.cut(model, [6, -7], [1, 0]))

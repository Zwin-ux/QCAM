import math
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import project

if not project.has_step():
    raise unittest.SkipTest("The pinned optional STEP kernel is unavailable")

from OCP.Bnd import Bnd_Box
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepClass3d import BRepClass3d_SolidClassifier
from OCP.BRepGProp import BRepGProp
from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
from OCP.GeomAbs import GeomAbs_Cylinder, GeomAbs_Plane
from OCP.gp import gp_Ax1, gp_Ax2, gp_Dir, gp_Pnt, gp_Trsf
from OCP.GProp import GProp_GProps
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_Reader
from OCP.TopAbs import (
    TopAbs_EDGE,
    TopAbs_FACE,
    TopAbs_FORWARD,
    TopAbs_IN,
    TopAbs_OUT,
    TopAbs_REVERSED,
    TopAbs_SHELL,
    TopAbs_SOLID,
)
from OCP.TopExp import TopExp, TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS
from OCP.TopTools import TopTools_IndexedMapOfShape

import exact


PLATE = {
    "kind": "plate",
    "length": 100.0,
    "width": 60.0,
    "thickness": 8.0,
    "corner_radius": 6.0,
    "hole_diameter": 5.0,
    "inset_x": 10.0,
    "inset_y": 10.0,
    "slot_length": 36.0,
    "slot_width": 10.0,
}
FLANGE = {
    "kind": "flange",
    "diameter": 80.0,
    "thickness": 8.0,
    "bore_diameter": 32.0,
    "bolt_circle": 60.0,
    "bolt_count": 6,
    "hole_diameter": 6.0,
}
ANGLE = {
    "kind": "angle",
    "length": 80.0,
    "width": 40.0,
    "height": 50.0,
    "thickness": 6.0,
    "hole_diameter": 6.0,
    "inset_x": 12.0,
}


def _explore(shape, kind):
    explorer = TopExp_Explorer(shape, kind)
    while explorer.More():
        yield explorer.Current()
        explorer.Next()


class ExactTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def _build(self, spec, label="output"):
        destination = self.root / label
        destination.mkdir()
        result = exact.build(spec, destination)
        path = destination / "model.step"
        self.assertEqual(list(destination.iterdir()), [path])

        reader = STEPControl_Reader()
        self.assertEqual(reader.ReadFile(str(path)), IFSelect_RetDone)
        self.assertEqual(reader.NbRootsForTransfer(), 1)
        self.assertEqual(reader.TransferRoots(), 1)
        shape = reader.OneShape()
        self.assertEqual(shape.ShapeType(), TopAbs_SOLID)
        self.assertEqual(len(list(_explore(shape, TopAbs_SHELL))), 1)
        self.assertTrue(BRepCheck_Analyzer(shape).IsValid())
        self.assertEqual(result["solids"], 1)

        edges = TopTools_IndexedMapOfShape()
        TopExp.MapShapes_s(shape, TopAbs_EDGE, edges)
        uses = [[] for _ in range(edges.Extent())]
        for face in _explore(shape, TopAbs_FACE):
            for edge in _explore(face, TopAbs_EDGE):
                uses[edges.FindIndex(edge) - 1].append(edge.Orientation())
        for pair in uses:
            self.assertCountEqual(pair, [TopAbs_FORWARD, TopAbs_REVERSED])

        box = Bnd_Box()
        BRepBndLib.AddOptimal_s(shape, box, False, False)
        volume = GProp_GProps()
        BRepGProp.VolumeProperties_s(shape, volume, 1e-8, False, False)
        self.assertAlmostEqual(result["volume_mm3"], volume.Mass(), delta=1e-6)
        self.assertEqual(result["bounds_mm"], list(box.Get()))
        return shape, result, path

    def _surfaces(self, shape, expected_planes):
        cylinders = []
        planes = 0
        for face in _explore(shape, TopAbs_FACE):
            surface = BRepAdaptor_Surface(TopoDS.Face_s(face))
            if surface.GetType() == GeomAbs_Plane:
                planes += 1
            else:
                self.assertEqual(surface.GetType(), GeomAbs_Cylinder)
                cylinder = surface.Cylinder()
                axis = cylinder.Axis()
                direction = tuple(abs(value) for value in axis.Direction().Coord())
                position = axis.Location().Coord()
                sweep = surface.LastUParameter() - surface.FirstUParameter()
                cylinders.append((position, direction, cylinder.Radius(), sweep))
        self.assertEqual(planes, expected_planes)
        return cylinders

    def _assert_material(self, shape, *, inside, outside):
        classifier = BRepClass3d_SolidClassifier(shape)
        for points, expected in ((inside, TopAbs_IN), (outside, TopAbs_OUT)):
            for point in points:
                with self.subTest(point=point):
                    classifier.Perform(gp_Pnt(*point), 1e-7)
                    self.assertEqual(classifier.State(), expected)

    def _assert_unpublished(self, spec, substituted_step, label):
        destination = self.root / label
        destination.mkdir()

        def substitute(shape, staged):
            staged.write_bytes(substituted_step)

        with patch.object(exact, "_write_step", side_effect=substitute):
            with self.assertRaisesRegex(RuntimeError, "analytic surfaces"):
                exact.build(spec, destination)
        self.assertEqual(list(destination.iterdir()), [])

    def _step_with_same_bounds_and_volume(self, shape, reference, filename):
        self.assertTrue(BRepCheck_Analyzer(shape).IsValid())
        box = Bnd_Box()
        BRepBndLib.AddOptimal_s(shape, box, False, False)
        self.assertEqual(list(box.Get()), reference["bounds_mm"])
        props = GProp_GProps()
        BRepGProp.VolumeProperties_s(shape, props, 1e-10, True, False)
        self.assertAlmostEqual(props.Mass(), reference["volume_mm3"], delta=1e-8)
        path = self.root / filename
        with exact._step_session():
            exact._write_step(shape, path)
        return path.read_bytes()

    def test_plate_analytic_arcs_slot_and_mounts(self):
        shape, result, _ = self._build(PLATE)
        self.assertEqual(result["bounds_mm"], [-50, -30, 0, 50, 30, 8])
        expected_area = 100 * 60 - (4 * 36 - math.pi * 36) - 25 * math.pi - (260 + 25 * math.pi)
        self.assertAlmostEqual(result["volume_mm3"], 8 * expected_area)

        actual = []
        for (x, y, _), direction, radius, sweep in self._surfaces(shape, expected_planes=8):
            self.assertEqual(direction, (0, 0, 1))
            actual.append((round(x, 6), round(y, 6), radius, round(sweep / math.pi, 6)))
        corners = [(x, y, 6, 0.5) for x in (-44, 44) for y in (-24, 24)]
        mounts = [(x, y, 2.5, 2) for x in (-40, 40) for y in (-20, 20)]
        self.assertCountEqual(actual, corners + mounts + [(-13, 0, 5, 1), (13, 0, 5, 1)])
        self._assert_material(
            shape,
            inside=[(19, 0, 4), (0, 6, 4), (40, 23, 4), (48, 26, 4)],
            outside=[(0, 0, 1), (17.9, 0, 7), (40, 20, 7), (49, 29, 4)],
        )

    def test_flange_analytic_disk_bore_and_bolt_pattern(self):
        shape, result, _ = self._build(FLANGE)
        self.assertEqual(result["bounds_mm"], [-40, -40, 0, 40, 40, 8])
        self.assertAlmostEqual(result["volume_mm3"], math.pi * 8 * (1600 - 256 - 54))

        actual = []
        for (x, y, _), direction, radius, sweep in self._surfaces(shape, expected_planes=2):
            self.assertEqual(direction, (0, 0, 1))
            self.assertAlmostEqual(sweep, math.tau)
            actual.append((round(x, 6), round(y, 6), radius))
        bolt_y = round(15 * math.sqrt(3), 6)
        bolts = [(30, 0, 3), (-30, 0, 3)]
        bolts.extend((x, y, 3) for x in (-15, 15) for y in (-bolt_y, bolt_y))
        self.assertCountEqual(actual, [(0, 0, 40), (0, 0, 16)] + bolts)
        self._assert_material(
            shape,
            inside=[(16.1, 0, 4), (34, 0, 4), (0, 39.9, 4)],
            outside=[(0, 0, 7), (30, 0, 1), (15, bolt_y, 7), (0, 40.1, 4)],
        )

    def test_angle_holes_and_continuous_l_section(self):
        shape, result, _ = self._build(ANGLE)
        self.assertEqual(result["bounds_mm"], [-40, 0, 0, 40, 40, 50])
        gross = 80 * 40 * 6 + 80 * 6 * 44
        self.assertAlmostEqual(result["volume_mm3"], gross - 4 * 6 * math.pi * 9)
        actual = []
        for (x, y, z), direction, radius, sweep in self._surfaces(shape, expected_planes=8):
            self.assertAlmostEqual(sweep, math.tau)
            transverse = y if direction == (0, 0, 1) else z
            actual.append((x, transverse, direction, radius))
        bases = [(x, 23, (0, 0, 1), 3) for x in (-28, 28)]
        uprights = [(x, 28, (0, 1, 0), 3) for x in (-28, 28)]
        self.assertCountEqual(actual, bases + uprights)
        self._assert_material(
            shape,
            inside=[(0, 3, 3), (0, 3, 49), (0, 39, 3), (28, 19.9, 3)],
            outside=[(0, 6.1, 6.1), (28, 23, 1), (-28, 23, 5), (28, 1, 28), (-28, 5, 28)],
        )

    def test_same_volume_bore_locations_and_slot_dimensions_are_refused(self):
        slot_area = 26 * 10 + math.pi * 5**2
        altered_width = 8
        altered_length = altered_width + (slot_area - math.pi * 4**2) / altered_width
        cases = [
            ("moved-mounts", PLATE, dict(PLATE, inset_x=13.0)),
            ("wrong-pitch", FLANGE, dict(FLANGE, bolt_circle=62.0)),
            ("moved-bracket-holes", ANGLE, dict(ANGLE, inset_x=15.0)),
            ("different-slot", PLATE, dict(PLATE, slot_length=altered_length, slot_width=altered_width)),
        ]
        for label, requested, substitute in cases:
            with self.subTest(case=label):
                _, expected, _ = self._build(requested, label + "-reference")
                _, other, path = self._build(substitute, label + "-substitute")
                self.assertEqual(other["bounds_mm"], expected["bounds_mm"])
                self.assertAlmostEqual(other["volume_mm3"], expected["volume_mm3"], delta=1e-8)
                self._assert_unpublished(requested, path.read_bytes(), label + "-refused")

    def test_same_volume_transverse_slot_is_refused(self):
        spec = dict(PLATE, hole_diameter=0, inset_x=0, inset_y=0)
        _, requested, _ = self._build(spec)
        rotation = gp_Trsf()
        rotation.SetRotation(gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), math.pi / 2)
        slot = exact._capsule(spec["slot_length"], spec["slot_width"])
        rotated = TopoDS.Wire_s(slot.Moved(TopLoc_Location(rotation)))
        outline = exact._plate_outline(spec["length"] / 2, spec["width"] / 2, spec["corner_radius"])
        other = exact._xy_prism(outline, [rotated], spec["thickness"])
        substitute = self._step_with_same_bounds_and_volume(other, requested, "rotated.step")
        self._assert_unpublished(spec, substitute, "rotated-slot-refused")

    def test_same_volume_bracket_with_bores_along_the_wrong_axis_is_refused(self):
        _, requested, _ = self._build(ANGLE)
        other = exact._angle(dict(ANGLE, hole_diameter=0, inset_x=0))
        for x in (-28, 28):
            for y in (14, 23):
                axis = gp_Ax2(gp_Pnt(x, y, -1), gp_Dir(0, 0, 1))
                bore = BRepPrimAPI_MakeCylinder(axis, 3, 8).Shape()
                cut = BRepAlgoAPI_Cut(other, bore)
                self.assertTrue(cut.IsDone())
                other = cut.Shape()
        substitute = self._step_with_same_bounds_and_volume(other, requested, "base-only.step")
        self._assert_unpublished(ANGLE, substitute, "base-only-refused")

    def test_same_volume_blank_bracket_with_mirrored_upright_is_refused(self):
        spec = dict(ANGLE, hole_diameter=0, inset_x=0)
        reference, requested, _ = self._build(spec)
        correct_leg, reflected_leg = (0, 3, 45), (0, 37, 45)
        self._assert_material(reference, inside=[correct_leg], outside=[reflected_leg])

        mirror = gp_Trsf()
        mirror.SetMirror(gp_Ax2(gp_Pnt(0, spec["width"] / 2, 0), gp_Dir(0, 1, 0)))
        reflected = BRepBuilderAPI_Transform(reference, mirror, True).Shape()
        self._assert_material(reflected, inside=[reflected_leg], outside=[correct_leg])
        self.assertEqual(self._surfaces(reflected, expected_planes=8), [])
        substitute = self._step_with_same_bounds_and_volume(reflected, requested, "mirrored.step")
        self._assert_unpublished(spec, substitute, "mirrored-refused")

    def test_optional_features_and_dimension_limits(self):
        plate_plain = dict(
            PLATE,
            corner_radius=0.0,
            hole_diameter=0.0,
            inset_x=0.0,
            inset_y=0.0,
            slot_length=0.0,
            slot_width=0.0,
        )
        flange_plain = dict(FLANGE, bore_diameter=0.0, bolt_count=0, bolt_circle=0.0, hole_diameter=0.0)
        cases = [
            (plate_plain, 6, 0),
            (dict(plate_plain, corner_radius=0.5, slot_length=1.5, slot_width=1.0), 8, 6),
            (
                dict(
                    PLATE,
                    length=500.0,
                    width=500.0,
                    thickness=500.0,
                    corner_radius=249.5,
                    hole_diameter=0.0,
                    inset_x=0.0,
                    inset_y=0.0,
                ),
                8,
                6,
            ),
            (flange_plain, 2, 1),
            (dict(flange_plain, bore_diameter=79.0, thickness=1.0), 2, 2),
            (dict(FLANGE, bore_diameter=0.0, bolt_count=16), 2, 17),
            (
                dict(
                    FLANGE,
                    diameter=5.0,
                    thickness=1.0,
                    bore_diameter=1.0,
                    bolt_circle=3.0,
                    bolt_count=3,
                    hole_diameter=1.0,
                ),
                2,
                5,
            ),
            (dict(ANGLE, hole_diameter=0.0, inset_x=0.0, width=7.0, height=7.0), 8, 0),
            (
                dict(ANGLE, length=3.5, width=3.0, height=3.0, thickness=1.0, hole_diameter=1.0, inset_x=1.0),
                8,
                4,
            ),
        ]
        for index, (spec, planes, cylinder_count) in enumerate(cases):
            with self.subTest(spec=spec):
                shape, result, _ = self._build(spec, label=str(index))
                self.assertGreater(result["volume_mm3"], 0)
                self.assertEqual(len(self._surfaces(shape, planes)), cylinder_count)

    def test_deterministic_private_step_and_quiet_subprocess(self):
        for spec in (PLATE, FLANGE, ANGLE):
            kind = spec["kind"]
            with self.subTest(kind=kind):
                left = self._build(spec, kind + "-private-left")[2]
                right = self._build(spec, kind + "-private-right")[2]
                data = left.read_bytes()
                self.assertEqual(data, right.read_bytes())
                self.assertNotIn(b"-private-", data)
                self.assertNotIn(os.fsencode(self.root), data)
                self.assertIn(b"MANIFOLD_SOLID_BREP", data)
                self.assertIn(b"SI_UNIT(.MILLI.,.METRE.)", data)
                self.assertEqual(stat.S_IMODE(left.stat().st_mode), 0o600)

        python = (
            "import sys; from pathlib import Path; "
            f"sys.path.insert(0, {str(Path(exact.__file__).parent)!r}); "
            "from exact import build; "
            f"build({PLATE!r}, Path('quiet'))"
        )
        destination = self.root / "quiet"
        destination.mkdir()
        result = subprocess.run(
            [sys.executable, "-IB", "-c", python],
            cwd=self.root,
            capture_output=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
        self.assertEqual((result.stdout, result.stderr), (b"", b""))
        self.assertEqual(
            (destination / "model.step").read_bytes(),
            (self.root / "plate-private-left" / "model.step").read_bytes(),
        )

    def test_existing_output_and_failed_verification_leave_files_intact(self):
        _, _, existing = self._build(FLANGE)
        original = existing.read_bytes()
        with self.assertRaises(ValueError):
            exact.build(ANGLE, existing.parent)
        self.assertEqual(existing.read_bytes(), original)

        destination = self.root / "failed"
        destination.mkdir()

        def write_wrong_model(shape, path):
            path.write_bytes(original)

        with patch.object(exact, "_write_step", side_effect=write_wrong_model):
            with self.assertRaisesRegex(RuntimeError, "extents or origin"):
                exact.build(ANGLE, destination)
        self.assertEqual(list(destination.iterdir()), [])


if __name__ == "__main__":
    unittest.main()

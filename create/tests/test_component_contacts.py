"""Check exact seating and editable-body overlap in the display assemblies."""

import math
from typing import NamedTuple
import unittest

import project
import schema

if not project.has_step():
    raise unittest.SkipTest("The pinned STEP kernel is unavailable")

from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepGProp import BRepGProp
from OCP.Bnd import Bnd_Box
from OCP.GeomAbs import GeomAbs_Plane
from OCP.GProp import GProp_GProps
from OCP.TopAbs import TopAbs_FACE
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS
from OCP.TopTools import TopTools_ListOfShape

import exact
from studio.assemblies import field, inspection, orbital, robot
from studio.assemblies.scene import Scene


_COORD_EPS = 1e-7
_VOLUME_EPS = 1e-6


def _properties(shape, surface=False):
    result = GProp_GProps()
    if surface:
        BRepGProp.SurfaceProperties_s(shape, result, True, False)
    else:
        BRepGProp.VolumeProperties_s(shape, result, True, True, False)
    return result.Mass()


def _common(first, second):
    arguments, tools = TopTools_ListOfShape(), TopTools_ListOfShape()
    arguments.Append(first)
    tools.Append(second)
    op = BRepAlgoAPI_Common()
    op.SetArguments(arguments)
    op.SetTools(tools)
    op.SetNonDestructive(True)
    op.SetRunParallel(False)
    op.Build()
    if not op.IsDone() or op.Shape().IsNull() or not BRepCheck_Analyzer(op.Shape()).IsValid():
        raise ValueError("Unresolved solid or face intersection")
    return op.Shape()


def _bounds(shape):
    box = Bnd_Box()
    BRepBndLib.Add_s(shape, box, False)
    result = box.Get()
    if not all(map(math.isfinite, result)):
        raise ValueError("Unbounded scene body")
    return result


def _possible_volume(a, b):
    return all(min(a[i + 3], b[i + 3]) - max(a[i], b[i]) > _COORD_EPS for i in range(3))


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def _faces_at_plane(shape, axis, level):
    faces = TopExp_Explorer(shape, TopAbs_FACE)
    while faces.More():
        face = TopoDS.Face_s(faces.Current())
        faces.Next()
        surface = BRepAdaptor_Surface(face)
        if surface.GetType() == GeomAbs_Plane:
            plane = surface.Plane()
            direction = plane.Axis().Direction().Coord()
            if (
                abs(abs(_dot(direction, axis)) - 1.0) <= _COORD_EPS
                and abs(_dot(plane.Location().Coord(), axis) - level) <= _COORD_EPS
            ):
                yield face


def _seat_area(a, b, axis, level):
    return math.fsum(
        _properties(_common(first, second), surface=True)
        for first in _faces_at_plane(a, axis, level)
        for second in _faces_at_plane(b, axis, level)
    )


class _Assembly(NamedTuple):
    bodies: tuple
    solids: tuple
    bounds: tuple
    editable: int
    spec: dict

    def part(self, name):
        (index,) = (i for i, body in enumerate(self.bodies) if body.name == name)
        return self.solids[index]


class ComponentContactsTests(unittest.TestCase):
    def assembly(self, module):
        scene = Scene()
        module.build(scene)
        editable = module.EDITABLE
        (target,) = (
            i
            for i, body in enumerate(scene.bodies)
            if (body.group, body.name) == (editable["group"], editable["name"])
        )
        solids = tuple(body.located() for body in scene.bodies)
        for body, solid in zip(scene.bodies, solids):
            with self.subTest(assembly=module.TITLE, body=body.name, position=body.pos):
                self.assertTrue(BRepCheck_Analyzer(solid).IsValid())
                volume = _properties(solid)
                self.assertTrue(math.isfinite(volume) and volume > 0)
        spec = schema.validate(editable["spec"])
        exact._verify(Scene.move(scene.bodies[target].shape, (0, 0, spec["thickness"] / 2)), spec)
        return _Assembly(tuple(scene.bodies), solids, tuple(map(_bounds, solids)), target, spec)

    def assert_clearance(self, assembly, target):
        box = _bounds(target)
        for i, (body, neighbor) in enumerate(zip(assembly.bodies, assembly.solids)):
            if i != assembly.editable and _possible_volume(box, assembly.bounds[i]):
                with self.subTest(neighbor=body.name, position=body.pos):
                    amount = _properties(_common(target, neighbor))
                    self.assertAlmostEqual(amount, 0.0, delta=_VOLUME_EPS)

    def test_inspection_plate_seats_under_the_shell(self):
        assembly = self.assembly(inspection)
        plate = assembly.solids[assembly.editable]
        pan = assembly.part("Lower graphite pan")
        self.assert_clearance(assembly, plate)
        self.assertGreater(_seat_area(plate, pan, (0, 0, 1), 30), 1000)

    def test_orbital_plate_seats_against_trimmed_instrument_housing(self):
        assembly = self.assembly(orbital)
        plate = assembly.solids[assembly.editable]
        housing = assembly.part("Canted instrument housing")
        self.assert_clearance(assembly, plate)
        for exterior in ("Folded amber wrap", "Underside titanium cradle", "Lower foil seam"):
            with self.subTest(exterior=exterior):
                self.assertAlmostEqual(
                    _properties(_common(housing, assembly.part(exterior))), 0, delta=_VOLUME_EPS
                )
        theta = math.radians(110)
        normal = (0, -math.sin(theta), math.cos(theta))
        origin = assembly.bodies[assembly.editable].pos
        depth = _dot(origin, normal) - assembly.spec["thickness"] / 2
        self.assertGreater(_seat_area(plate, housing, normal, depth), 1800)

    def test_field_window_lip_seats_on_plate_behind_the_slot(self):
        assembly = self.assembly(field)
        plate = assembly.solids[assembly.editable]
        shell = assembly.part("Ported slate midframe")
        seal = assembly.part("Front perimeter seal")
        window = assembly.part("Smoked central window")
        normal = (0, -1, 0)
        self.assert_clearance(assembly, plate)
        self.assertAlmostEqual(_properties(_common(shell, seal)), 0, delta=_VOLUME_EPS)
        self.assertGreater(_seat_area(shell, seal, normal, 63), 1500)
        self.assertGreater(_seat_area(plate, seal, normal, 64.15), 1200)
        self.assertGreater(_seat_area(plate, window, normal, 64.15), 100)

    def test_robot_flange_remains_seated_after_twelve_to_eight_hole_edit(self):
        assembly = self.assembly(robot)
        original = assembly.solids[assembly.editable]
        body = assembly.bodies[assembly.editable]
        spec = schema.validate(dict(assembly.spec, bolt_count=8))
        edited = exact._flange(spec)
        exact._verify(edited, spec)
        centered = Scene.move(edited, (0, 0, -spec["thickness"] / 2))
        installed = Scene.move(centered, body.pos, body.rot)
        bearing = assembly.part("Keyed bearing seat")
        expected_seat = math.pi * (37**2 - 30**2)
        for flange in (original, installed):
            self.assert_clearance(assembly, flange)
            self.assertAlmostEqual(_seat_area(flange, bearing, (0, 0, 1), 8), expected_seat, places=6)
        added = 4 * math.pi * (spec["hole_diameter"] / 2) ** 2 * spec["thickness"]
        self.assertAlmostEqual(_properties(installed) - _properties(original), added, places=6)


if __name__ == "__main__":
    unittest.main()

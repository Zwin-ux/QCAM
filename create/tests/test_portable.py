"""Geometry checks for the standard-library mesher and its STL precision."""

import math
import struct
import unittest
from collections import defaultdict
from unittest.mock import patch

from exchange import check_stl, stl
import portable
from portable import Point2, Point3, Triangle, triangles
from schema import validate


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


def subtract(a: tuple[float, ...], b: tuple[float, ...]) -> tuple[float, ...]:
    return tuple(x - y for x, y in zip(a, b))


def cross(a: tuple[float, ...], b: tuple[float, ...]) -> Point3:
    return a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]


def dot(a: tuple[float, ...], b: tuple[float, ...]) -> float:
    return sum(x * y for x, y in zip(a, b))


def normal(face: Triangle) -> Point3:
    a, b, c = face
    return cross(subtract(b, a), subtract(c, a))


def stl_precision(mesh: list[Triangle]) -> list[Triangle]:
    vertex = struct.Struct("<fff")
    return [
        (vertex.unpack(vertex.pack(*a)), vertex.unpack(vertex.pack(*b)), vertex.unpack(vertex.pack(*c)))
        for a, b, c in mesh
    ]


def on_face(mesh: list[Triangle], axis: int, plane: float, point: Point2) -> bool:
    """Check whether a sample lies on a triangle of a planar face."""
    fixed = [index for index in range(3) if index != axis]
    for face in mesh:
        if any(vertex[axis] != plane for vertex in face):
            continue
        projected = [tuple(vertex[index] for index in fixed) for vertex in face]
        signs = []
        for a, b in zip(projected, projected[1:] + projected[:1]):
            ab = subtract(b, a)
            ap = subtract(point, a)
            signs.append(ab[0] * ap[1] - ab[1] * ap[0])
        if min(signs) >= 0 or max(signs) <= 0:
            return True
    return False


class PortableMeshTests(unittest.TestCase):
    def check_mesh(
        self,
        spec: dict,
        bounds: list[float],
        ideal_volume: float,
        volume_delta: float,
        holes: int,
    ) -> list[Triangle]:
        mesh = stl_precision(triangles(spec))
        self.assertTrue(mesh)
        incidence = defaultdict(list)
        links = defaultdict(dict)
        unique_faces = set()
        for a, b, c in mesh:
            triangle = frozenset((a, b, c))
            self.assertEqual(len(triangle), 3)
            self.assertNotIn(triangle, unique_faces)
            unique_faces.add(triangle)
            self.assertNotEqual(normal((a, b, c)), (0.0, 0.0, 0.0))
            for u, v, w in ((a, b, c), (b, c, a), (c, a, b)):
                self.assertTrue(all(math.isfinite(value) for value in u))
                incidence[tuple(sorted((u, v)))].append((u, v))
                self.assertNotIn(v, links[u])
                links[u][v] = w
        for incident in incidence.values():
            self.assertEqual(len(incident), 2)
            self.assertEqual(incident[0], incident[1][::-1])
        for link in links.values():
            first = next(iter(link))
            vertex = first
            cycle = set()
            while vertex not in cycle:
                cycle.add(vertex)
                vertex = link[vertex]
            self.assertEqual(vertex, first)
            self.assertEqual(len(cycle), len(link))
            self.assertGreaterEqual(len(cycle), 3)
        first = next(iter(links))
        connected = {first}
        frontier = [first]
        while frontier:
            unseen = links[frontier.pop()].keys() - connected
            connected.update(unseen)
            frontier.extend(unseen)
        self.assertEqual(len(connected), len(links))
        self.assertEqual(len(links) - len(incidence) + len(mesh), 2 - 2 * holes)
        measured = [measure(v[axis] for v in links) for measure in (min, max) for axis in range(3)]
        for got, want in zip(measured, bounds):
            self.assertAlmostEqual(got, want, delta=0.00002)
        signed_volume = math.fsum(dot(a, cross(b, c)) for a, b, c in mesh) / 6
        self.assertGreater(signed_volume, 0.0)
        self.assertAlmostEqual(signed_volume, ideal_volume, delta=volume_delta)
        return mesh

    def check_plane_normals(self, mesh: list[Triangle], axis: int, plane: float, sign: int) -> None:
        faces = [face for face in mesh if all(point[axis] == plane for point in face)]
        self.assertTrue(faces)
        for face in faces:
            self.assertGreater(sign * normal(face)[axis], 0)

    def check_cylinder(
        self,
        mesh: list[Triangle],
        axis: int,
        center: Point2,
        radius: float,
        sign: int,
    ) -> None:
        fixed = [index for index in range(3) if index != axis]
        count = 0
        for face in mesh:
            if len({point[axis] for point in face}) == 1:
                continue
            projected = {(vertex[fixed[0]], vertex[fixed[1]]) for vertex in face}
            if not all(abs(math.dist(point, center) - radius) <= 0.025 for point in projected):
                continue
            count += 1
            n = normal(face)
            self.assertEqual(len(projected), 2)
            a, b = projected
            midpoint = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
            radial = subtract(midpoint, center)
            self.assertGreater(sign * dot(radial, (n[fixed[0]], n[fixed[1]])), 0.0)
            self.assertLessEqual(radius - math.dist(midpoint, center), 0.025)
        self.assertGreater(count, 0)

    def test_rounded_plate_with_four_bores_and_capsule(self) -> None:
        volume = (100 * 60 - (4 - math.pi) * 6**2 - math.pi * 5**2 - (26 * 10 + math.pi * 5**2)) * 8
        mesh = self.check_mesh(PLATE, [-50, -30, 0, 50, 30, 8], volume, 86, holes=5)
        for plane, sign in ((0.0, -1), (8.0, 1)):
            self.check_plane_normals(mesh, 2, plane, sign)
            for x in (-40, 40):
                for y in (-20, 20):
                    self.assertFalse(on_face(mesh, 2, plane, (x, y)))
            for point in ((0, 0), (-17.9, 0), (17.9, 0), (0, -4.9), (0, 4.9), (49, 29)):
                self.assertFalse(on_face(mesh, 2, plane, point))
            for point in ((0, 5.1), (18.1, 0), (47, 27)):
                self.assertTrue(on_face(mesh, 2, plane, point))
        self.check_cylinder(mesh, 2, (40, 20), 2.5, -1)

    def test_plain_plate_and_narrow_clearances(self) -> None:
        plain = dict(
            PLATE, corner_radius=0.0000001, hole_diameter=0, inset_x=0, inset_y=0, slot_length=0, slot_width=0
        )
        self.check_mesh(plain, [-50, -30, 0, 50, 30, 8], 48000, 0.001, holes=0)
        narrow = dict(
            PLATE,
            length=26,
            width=13,
            thickness=1,
            corner_radius=0,
            hole_diameter=4,
            inset_x=2.5,
            inset_y=2.5,
            slot_length=24,
            slot_width=3,
        )
        volume = 26 * 13 - 4 * math.pi * 2**2 - 21 * 3 - math.pi * 1.5**2
        mesh = self.check_mesh(narrow, [-13, -6.5, 0, 13, 6.5, 1], volume, 5, holes=5)
        self.assertTrue(on_face(mesh, 2, 1, (10.5, 1.75)))
        self.assertTrue(on_face(mesh, 2, 1, (10.5, 6.25)))

    def test_even_and_odd_bolt_patterns(self) -> None:
        for count, bore in ((6, 32), (5, 32), (7, 0)):
            with self.subTest(count=count, bore=bore):
                spec = dict(FLANGE, bolt_count=count, bore_diameter=bore)
                volume = math.pi * (40**2 - (bore / 2) ** 2 - count * 3**2) * 8
                mesh = self.check_mesh(spec, [-40, -40, 0, 40, 40, 8], volume, 95, holes=count + bool(bore))
                self.assertEqual(on_face(mesh, 2, 8, (0, 0)), bore == 0)
                self.check_cylinder(mesh, 2, (0, 0), 40, 1)
                if bore:
                    self.check_cylinder(mesh, 2, (0, 0), bore / 2, -1)
                for index in range(count):
                    angle = math.tau * index / count
                    center = (30 * math.cos(angle), 30 * math.sin(angle))
                    self.assertFalse(on_face(mesh, 2, 8, center))
                    self.check_cylinder(mesh, 2, center, 3, -1)

    def test_flange_without_bolts_and_with_narrow_walls(self) -> None:
        plain = dict(FLANGE, bolt_circle=0, bolt_count=0, hole_diameter=0, bore_diameter=0)
        self.check_mesh(plain, [-40, -40, 0, 40, 40, 8], math.pi * 40**2 * 8, 51, holes=0)
        narrow = dict(
            FLANGE, diameter=40, thickness=1, bore_diameter=36, bolt_circle=38, bolt_count=16, hole_diameter=1
        )
        volume = math.pi * (20**2 - 18**2 - 16 * 0.5**2)
        mesh = self.check_mesh(narrow, [-20, -20, 0, 20, 20, 1], volume, 7.5, holes=17)
        self.assertTrue(on_face(mesh, 2, 1, (19.75, 0)))
        self.assertTrue(on_face(mesh, 2, 1, (18.25, 0)))

    def test_angle_bores_across_both_faces(self) -> None:
        volume = 80 * 6 * (40 + 50 - 6) - math.pi * 3**2 * 6 * 4
        mesh = self.check_mesh(ANGLE, [-40, 0, 0, 40, 40, 50], volume, 12, holes=4)
        for axis, plane, sign, center in ((2, 0, -1, 23), (2, 6, 1, 23), (1, 0, -1, 28), (1, 6, 1, 28)):
            self.check_plane_normals(mesh, axis, plane, sign)
            self.assertTrue(on_face(mesh, axis, plane, (0, center)))
            for x in (-28, 28):
                self.assertFalse(on_face(mesh, axis, plane, (x, center)))
                self.check_cylinder(mesh, axis, (x, center), 3, -1)
        self.check_plane_normals(mesh, 0, -40, -1)
        self.check_plane_normals(mesh, 0, 40, 1)
        self.assertFalse(on_face(mesh, 0, 40, (7, 7)))
        self.assertTrue(on_face(mesh, 0, 40, (5, 7)))
        self.assertTrue(on_face(mesh, 0, 40, (7, 5)))

    def test_blank_angle_and_narrow_clearances(self) -> None:
        plain = dict(ANGLE, hole_diameter=0, inset_x=0)
        self.check_mesh(plain, [-40, 0, 0, 40, 40, 50], 80 * 6 * 84, 0.001, holes=0)
        narrow = dict(ANGLE, length=3.5, width=4, height=4, thickness=2, hole_diameter=1, inset_x=1)
        volume = 3.5 * 2 * 6 - math.pi * 0.5**2 * 2 * 4
        mesh = self.check_mesh(narrow, [-1.75, 0, 0, 1.75, 4, 4], volume, 0.65, holes=4)
        self.assertTrue(on_face(mesh, 1, 2, (0, 3)))
        self.assertTrue(on_face(mesh, 2, 2, (0, 3)))

    def test_stl_rejects_local_curvature_loss_hidden_by_the_volume_allowance(self) -> None:
        large = dict(kind="plate", length=300, width=300, thickness=1)
        cases = (
            ("plate holes", dict(large, hole_diameter=2.5, inset_x=20, inset_y=20), 1.25),
            ("external corners", dict(large, corner_radius=0.5), 0.5),
            ("capsule ends", dict(large, slot_length=36, slot_width=2.5), 1.25),
            ("flange bore", dict(kind="flange", diameter=300, thickness=1, bore_diameter=2.5), 1.25),
        )
        quadrant = portable._quadrant
        for feature, payload, radius in cases:
            with self.subTest(feature=feature):
                spec = validate(payload)
                good = stl(triangles(spec))
                self.assertTrue(check_stl(good, spec)["closed_edges"])

                def coarse(r):
                    return [(r, 0.0), (0.0, r)] if r == radius else quadrant(r)

                with patch.object(portable, "_quadrant", side_effect=coarse):
                    bad = stl(triangles(spec))
                # Tangent vertices and loop counts survive the coarse sampler.
                self.assertGreater(radius * (1 - 1 / math.sqrt(2)), 0.025)
                with self.assertRaisesRegex(ValueError, "curved feature exceeds"):
                    check_stl(bad, spec)

    def test_stl_checks_each_angle_leg_independently(self) -> None:
        spec = validate(
            dict(kind="angle", length=300, width=300, height=200, thickness=1, hole_diameter=2.5, inset_x=20)
        )
        self.assertEqual(check_stl(stl(triangles(spec)), spec)["through_features"], 4)
        circle = portable._circle
        for center in ((spec["width"] + spec["thickness"]) / 2, (spec["height"] + spec["thickness"]) / 2):
            with self.subTest(center=center):

                def coarse(x, y, r):
                    return (
                        circle(x, y, r)
                        if y != center
                        else [
                            (x + r, y),
                            (x, y + r),
                            (x - r, y),
                            (x, y - r),
                        ]
                    )

                with patch.object(portable, "_circle", side_effect=coarse):
                    bad = stl(triangles(spec))
                with self.assertRaisesRegex(ValueError, "curved feature exceeds"):
                    check_stl(bad, spec)


if __name__ == "__main__":
    unittest.main()

"""Check display stock geometry, material volume and winding without a viewport."""

from collections import defaultdict
import math
import unittest

import portable
import schema
from studio import stockmesh


PLATE = dict(
    kind="plate", length=100, width=60, thickness=8, corner_radius=6, hole_diameter=5, inset_x=10, inset_y=10
)
FLANGE = dict(
    kind="flange", diameter=120, thickness=8, bore_diameter=60, bolt_circle=94, bolt_count=12, hole_diameter=6
)


def _cross(a, b):
    return a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]


def _normal(face):
    a, b, c = face
    return _cross(tuple(v - u for u, v in zip(a, b)), tuple(v - u for u, v in zip(a, c)))


def _at_level(mesh, z):
    return [face for face in mesh if all(point[2] == z for point in face)]


def _cap_contains(mesh, plane, point):
    x, y = point
    for face in _at_level(mesh, plane):
        a = face[-1]
        values = []
        for b in face:
            values.append((b[0] - a[0]) * (y - a[1]) - (b[1] - a[1]) * (x - a[0]))
            a = b
        if min(values) >= 0 or max(values) <= 0:
            return True
    return False


class StockMeshTests(unittest.TestCase):
    def _check_shell(self, mesh, through):
        links = defaultdict(dict)
        edges = set()
        signed = []
        for a, b, c in mesh:
            self.assertNotEqual(_normal((a, b, c)), (0.0, 0.0, 0.0))
            signed.append(math.fsum(u * v for u, v in zip(a, _cross(b, c))))
            for u, v, w in ((a, b, c), (b, c, a), (c, a, b)):
                self.assertTrue(all(map(math.isfinite, u)))
                self.assertNotIn((u, v), edges)
                edges.add((u, v))
                links[u][v] = w
        self.assertEqual({(b, a) for a, b in edges}, edges)
        for link in links.values():
            first = next(iter(link))
            vertex, cycle = first, set()
            while vertex not in cycle:
                cycle.add(vertex)
                vertex = link[vertex]
            self.assertEqual(vertex, first)
            self.assertEqual(len(cycle), len(link))
        first = next(iter(links))
        connected, pending = {first}, [first]
        while pending:
            unseen = links[pending.pop()].keys() - connected
            connected.update(unseen)
            pending.extend(unseen)
        self.assertEqual(len(connected), len(links))
        self.assertEqual(len(links) - len(edges) // 2 + len(mesh), 2 - 2 * through)
        volume = math.fsum(signed) / 6
        self.assertGreater(volume, 0)
        return volume

    def test_filled_and_completed_mesh_match_the_portable_profiles(self):
        for source, mask, holes, blank in (
            (PLATE, 0b11110, 4, dict(PLATE, hole_diameter=0, inset_x=0, inset_y=0)),
            (
                FLANGE,
                (1 << 13) - 1,
                13,
                dict(FLANGE, bore_diameter=0, bolt_circle=0, bolt_count=0, hole_diameter=0),
            ),
        ):
            with self.subTest(kind=source["kind"]):
                stock, complete = stockmesh.triangles(source, 0), stockmesh.triangles(source, mask)
                self.assertEqual(stock, portable.triangles(schema.validate(blank)))
                self.assertEqual(complete, portable.triangles(schema.validate(source)))
                stock_volume = self._check_shell(stock, 0)
                complete_volume = self._check_shell(complete, holes)
                nominal_stock = schema.expected(schema.validate(blank))["volume_mm3"]
                nominal_final = schema.expected(schema.validate(source))["volume_mm3"]
                self.assertAlmostEqual(
                    stock_volume - complete_volume,
                    nominal_stock - nominal_final,
                    delta=(nominal_stock - nominal_final) * 0.04,
                )
                self.assertTrue(_cap_contains(stock, source["thickness"], (0, 0)))

    def test_plate_bits_remove_the_correct_opening_from_both_faces(self):
        centers = [(-40, -20), (-40, 20), (40, -20), (40, 20)]
        for index, center in enumerate(centers, start=1):
            with self.subTest(index=index):
                mesh = stockmesh.triangles(PLATE, 1 << index)
                self._check_shell(mesh, 1)
                for candidate in centers:
                    for plane in (0, 8):
                        self.assertEqual(_cap_contains(mesh, plane, candidate), candidate != center)

    def test_flat_bottom_partial_cut_has_outward_winding_and_expected_removed_volume(self):
        blank = stockmesh.triangles(PLATE, 0)
        through = stockmesh.triangles(PLATE, 1 << 2)
        cut = stockmesh.triangles(PLATE, 1 << 2, active_bit=3, fraction=0.375)
        blank_volume = self._check_shell(blank, 0)
        through_volume = self._check_shell(through, 1)
        cut_volume = self._check_shell(cut, 1)
        nominal_area = math.pi * 2.5**2
        self.assertAlmostEqual(blank_volume - through_volume, nominal_area * 8, delta=3.9)
        self.assertAlmostEqual(through_volume - cut_volume, nominal_area * 3, delta=1.2)

        self.assertTrue(_cap_contains(cut, 0, (40, -20)))
        self.assertTrue(_cap_contains(cut, 5, (40, -20)))
        self.assertFalse(_cap_contains(cut, 8, (40, -20)))
        self.assertTrue(_cap_contains(cut, 8, (40, 20)))
        self.assertFalse(_cap_contains(cut, 0, (-40, 20)))
        for z, sign in ((0, -1), (5, 1), (8, 1)):
            cap = _at_level(cut, z)
            self.assertTrue(cap)
            self.assertTrue(all(sign * _normal(face)[2] > 0 for face in cap))

        wall = [face for face in cut if {point[2] for point in face} == {5, 8}]
        self.assertTrue(wall)
        for face in wall:
            xy = list({(point[0], point[1]) for point in face})
            self.assertEqual(len(xy), 2)
            x, y = ((a + b) / 2 for a, b in zip(*xy))
            nx, ny, _ = _normal(face)
            self.assertLess(nx * (x - 40) + ny * (y + 20), 0)
            self.assertLessEqual(2.5 - math.dist((x, y), (40, -20)), 0.025)

    def test_twelve_bolts_start_at_positive_x_and_bore_is_independent(self):
        mask = sum(1 << bit for bit in range(1, 12))
        top_z, floor_z = 8, 6
        partial_bolt = stockmesh.triangles(FLANGE, mask, active_bit=12, fraction=0.25)
        self._check_shell(partial_bolt, 11)
        self.assertTrue(_cap_contains(partial_bolt, top_z, (0, 0)))
        for index in range(12):
            center = (47 * math.cos(index * math.tau / 12), 47 * math.sin(index * math.tau / 12))
            self.assertFalse(_cap_contains(partial_bolt, top_z, center))
            self.assertEqual(_cap_contains(partial_bolt, 0, center), index == 11)
            self.assertEqual(_cap_contains(partial_bolt, floor_z, center), index == 11)

        completed_bolts = mask | (1 << 12)
        bolt_volume = self._check_shell(stockmesh.triangles(FLANGE, completed_bolts), 12)
        partial_bore = stockmesh.triangles(FLANGE, completed_bolts, active_bit=0, fraction=0.25)
        bore_volume = self._check_shell(partial_bore, 12)
        self.assertAlmostEqual(bolt_volume - bore_volume, math.pi * 30**2 * 2, delta=9.5)
        self.assertTrue(_cap_contains(partial_bore, 0, (0, 0)))
        self.assertTrue(_cap_contains(partial_bore, floor_z, (0, 0)))
        self.assertFalse(_cap_contains(partial_bore, top_z, (0, 0)))

    def test_minimum_clearance_and_near_endpoint_depths_are_nondegenerate(self):
        narrow = dict(
            kind="flange",
            diameter=5,
            thickness=1,
            bore_diameter=1,
            bolt_circle=3,
            bolt_count=3,
            hole_diameter=1,
        )
        for fraction in (1e-20, 0.5, math.nextafter(1.0, 0.0)):
            with self.subTest(fraction=fraction):
                mesh = stockmesh.triangles(narrow, 0b1101, active_bit=1, fraction=fraction)
                self._check_shell(mesh, 3)
                levels = {z for face in mesh for _, _, z in face}
                self.assertEqual(len(levels), 3)
                lower, floor, upper = sorted(levels)
                self.assertEqual((lower, upper), (0, 1))
                self.assertGreater(floor, lower)
                self.assertLess(floor, upper)
                self.assertAlmostEqual(floor, 1 - fraction)

    def test_bit_sixteen_is_the_last_bolt_on_a_full_pattern(self):
        spec = dict(FLANGE, bolt_count=16)
        mesh = stockmesh.triangles(spec, 1 << 16)
        self._check_shell(mesh, 1)
        phase = 15 * math.tau / 16
        last = (47 * math.cos(phase), 47 * math.sin(phase))
        self.assertFalse(_cap_contains(mesh, 0, last))
        self.assertFalse(_cap_contains(mesh, 8, last))
        self.assertTrue(_cap_contains(mesh, 8, (47, 0)))
        self.assertTrue(_cap_contains(mesh, 8, (0, 0)))

    def test_cache_reuses_geometry_without_making_the_returned_list_shared(self):
        first = stockmesh.triangles(PLATE, 0, active_bit=1, fraction=0.25)
        template = list(first)
        first.clear()
        other_depth = stockmesh.triangles(PLATE, 0, active_bit=1, fraction=0.5)
        repeated = stockmesh.triangles(PLATE, 0, active_bit=1, fraction=0.25)
        self.assertNotEqual(other_depth, template)
        self.assertEqual(repeated, template)
        self.assertTrue(_cap_contains(other_depth, 4, (-40, -20)))
        self.assertTrue(_cap_contains(repeated, 6, (-40, -20)))

    def test_rejects_invalid_parts_masks_and_active_states(self):
        angle = dict(kind="angle", length=80, width=40, height=50, thickness=6)
        ring = dict(FLANGE, bolt_count=0, bolt_circle=0, hole_diameter=0)
        disk = dict(ring, bore_diameter=0)
        for spec, mask, bit, fraction in (
            (angle, 0, None, 0),
            (dict(PLATE, inset_y=0), 0, None, 0),
            (FLANGE, -1, None, 0),
            (FLANGE, 1 << 13, None, 0),
            (FLANGE, 1.0, None, 0),
            (FLANGE, True, None, 0),
            (PLATE, 1, None, 0),
            (PLATE, 1 << 5, None, 0),
            (PLATE, 0, 0, 0.5),
            (disk, 1, None, 0),
            (ring, 2, None, 0),
            (ring, 1, 0, 0.5),
            (FLANGE, 0, 1, 0),
            (FLANGE, 0, 1, 1),
            (FLANGE, 0, 1, float("nan")),
            (FLANGE, 0, 1, float("inf")),
            (FLANGE, 0, 1, "0.5"),
            (FLANGE, 0, 1, True),
            (FLANGE, 0, -1, 0.5),
            (FLANGE, 0, 1.0, 0.5),
            (FLANGE, 0, True, 0.5),
            (FLANGE, 0, None, 0.5),
        ):
            with self.subTest(spec=spec["kind"], mask=mask, bit=bit, fraction=fraction):
                with self.assertRaises(ValueError):
                    stockmesh.triangles(spec, mask, bit, fraction)


if __name__ == "__main__":
    unittest.main()

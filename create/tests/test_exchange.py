"""Read-back verification for binary STL and corrupted or mismatched meshes."""

import math
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import unittest

from exchange import check_stl, stl
from portable import Triangle, triangles
from schema import expected, validate


PLATE = dict(
    kind="plate",
    length=100,
    width=60,
    thickness=8,
    corner_radius=6,
    hole_diameter=5,
    inset_x=10,
    inset_y=10,
    slot_length=36,
    slot_width=10,
)
FLANGE = dict(
    kind="flange", diameter=80, thickness=8, bore_diameter=32, bolt_circle=60, bolt_count=5, hole_diameter=6
)
ANGLE = dict(kind="angle", length=80, width=40, height=50, thickness=6, hole_diameter=6, inset_x=12)


class ExchangeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.box = validate(dict(kind="plate", length=8, width=6, thickness=2))
        self.box_faces = triangles(self.box)
        self.box_stl = stl(self.box_faces)

    def test_binary_file_round_trip_for_each_kind(self) -> None:
        cases = (
            (
                PLATE,
                [-50, -30, 0, 50, 30, 8],
                5,
                8 * (6000 - 36 * (4 - math.pi) - 25 * math.pi - 260 - 25 * math.pi),
                85,
            ),
            (FLANGE, [-40, -40, 0, 40, 40, 8], 6, 8 * math.pi * (40**2 - 16**2 - 5 * 3**2), 95),
            (ANGLE, [-40, 0, 0, 40, 40, 50], 4, 80 * (40 * 6 + 44 * 6) - 4 * 6 * math.pi * 3**2, 12),
        )
        with TemporaryDirectory() as directory:
            for payload, bounds, features, volume, delta in cases:
                with self.subTest(kind=payload["kind"]):
                    spec = validate(payload)
                    faces = triangles(spec)
                    path = Path(directory, spec["kind"] + ".stl")
                    path.write_bytes(stl(faces))
                    raw = path.read_bytes()
                    self.assertIn(b"units mm", raw[:80])
                    self.assertEqual(struct.unpack_from("<I", raw, 80), (len(faces),))
                    self.assertEqual(len(raw), 84 + 50 * len(faces))
                    facets = list(struct.iter_unpack("<12fH", raw[84:]))
                    self.assertTrue(all(facet[-1] == 0 for facet in facets))
                    self.assertTrue(
                        all(math.isclose(math.hypot(*facet[:3]), 1, abs_tol=1e-6) for facet in facets)
                    )
                    result = check_stl(raw, spec)
                    self.assertEqual(result["triangles"], len(faces))
                    self.assertEqual(result["shells"], 1)
                    self.assertEqual(result["through_features"], features)
                    self.assertTrue(result["closed_edges"])
                    self.assertTrue(result["outward"])
                    self.assertEqual(result["bounds_mm"], bounds)
                    self.assertAlmostEqual(result["volume_mm3"], volume, delta=delta)

    def test_measured_bounds_use_float32_values_from_the_file(self) -> None:
        spec = validate(dict(kind="plate", length=2.1, width=3.3, thickness=1.1))
        result = check_stl(stl(triangles(spec)), spec)
        exact_bounds = [-1.05, -1.65, 0, 1.05, 1.65, 1.1]
        encoded_bounds = list(struct.unpack("<6f", struct.pack("<6f", *exact_bounds)))
        self.assertNotEqual(exact_bounds, encoded_bounds)
        self.assertEqual(result["bounds_mm"], encoded_bounds)
        self.assertAlmostEqual(result["volume_mm3"], 2.1 * 3.3 * 1.1, delta=1e-6)

    def test_inconsistent_facet_counts_and_binary_lengths_are_refused(self) -> None:
        bad_sizes = (
            self.box_stl[:83],
            self.box_stl[:-1],
            self.box_stl + b"\x00",
            self.box_stl[:80] + struct.pack("<I", 3) + self.box_stl[84:],
            self.box_stl[:80] + struct.pack("<I", 100001) + self.box_stl[84:],
        )
        for raw in bad_sizes:
            with self.subTest(length=len(raw), count=raw[80:84]):
                with self.assertRaises(ValueError):
                    check_stl(raw, self.box)

    def test_nonfinite_normals_and_vertices_are_refused(self) -> None:
        for offset in (84, 96):
            for bad_value in (math.nan, math.inf, -math.inf):
                with self.subTest(offset=offset, bad_value=bad_value):
                    raw = bytearray(self.box_stl)
                    struct.pack_into("<f", raw, offset, bad_value)
                    with self.assertRaises(ValueError):
                        check_stl(raw, self.box)

    def test_bad_stored_normal_attribute_and_degenerate_vertices_are_refused(self) -> None:
        stored_normal = struct.unpack_from("<fff", self.box_stl, 84)
        opposite_normal = bytearray(self.box_stl)
        struct.pack_into("<fff", opposite_normal, 84, *(-x for x in stored_normal))
        attribute = bytearray(self.box_stl)
        struct.pack_into("<H", attribute, 84 + 48, 1)
        degenerate = bytearray(self.box_stl)
        degenerate[96:108] = self.box_stl[108:120]
        for raw in (opposite_normal, attribute, degenerate):
            with self.subTest(first_facet=raw[84:134]):
                with self.assertRaises(ValueError):
                    check_stl(raw, self.box)
        with self.assertRaises(ValueError):
            stl([((0, 0, 0), (1, 0, 0), (2, 0, 0))])

    def test_open_duplicate_reversed_and_disconnected_shells_are_refused(self) -> None:
        a, b, c = self.box_faces[0]
        shifted = [
            ((a[0] + 20, *a[1:]), (b[0] + 20, *b[1:]), (c[0] + 20, *c[1:])) for a, b, c in self.box_faces
        ]
        variants = {
            "open edge": self.box_faces[1:],
            "duplicate face": [*self.box_faces, self.box_faces[0]],
            "reversed face": [(a, c, b), *self.box_faces[1:]],
            "inward shell": [(a, c, b) for a, b, c in self.box_faces],
            "disconnected shells": self.box_faces + shifted,
        }
        for defect, faces in variants.items():
            with self.subTest(defect=defect):
                with self.assertRaises(ValueError):
                    check_stl(stl(faces), self.box)

    def test_wrong_dimensions_and_missing_openings_are_refused(self) -> None:
        wider = validate(dict(self.box, width=7))
        drilled = validate(dict(self.box, hole_diameter=1, inset_x=1, inset_y=1))
        for spec in (wider, drilled):
            with self.subTest(spec=spec):
                with self.assertRaises(ValueError):
                    check_stl(self.box_stl, spec)

    def test_wrong_volume_with_intact_bounds_and_corners_is_refused(self) -> None:
        sides_and_bottom = [face for face in self.box_faces if any(p[2] != 2 for p in face)]
        rim = [(-4, -3, 2), (4, -3, 2), (4, 3, 2), (-4, 3, 2)]
        recessed = [(a, b, (0, 0, 1)) for a, b in zip(rim, rim[1:] + rim[:1])]
        with self.assertRaisesRegex(ValueError, "volume"):
            check_stl(stl(sides_and_bottom + recessed), self.box)

    def test_shifted_holes_with_the_same_analytic_volume_are_refused(self) -> None:
        examples = (
            (PLATE, {"inset_x": 20}),
            (FLANGE, {"bolt_circle": 64}),
            (ANGLE, {"inset_x": 16}),
        )
        for payload, changes in examples:
            with self.subTest(kind=payload["kind"]):
                original, shifted = validate(payload), validate(dict(payload, **changes))
                self.assertEqual(expected(original), expected(shifted))
                raw = stl(triangles(shifted))
                self.assertTrue(check_stl(raw, shifted)["closed_edges"])
                with self.assertRaises(ValueError):
                    check_stl(raw, original)

    def test_hole_landmarks_are_checked_on_both_mouths(self) -> None:
        spec = validate(dict(PLATE, corner_radius=0))
        faces: list[Triangle] = []
        for triangle in triangles(spec):
            a, b, c = [
                (struct.unpack("<f", struct.pack("<f", x + 2 * (1 - abs(x) / 50)))[0], y, z)
                if z == 8
                else (x, y, z)
                for x, y, z in triangle
            ]
            faces.append((a, b, c))
        # The bottom mouth positions and outer corners are all intact.
        with self.assertRaisesRegex(ValueError, "feature locations"):
            check_stl(stl(faces), spec)


if __name__ == "__main__":
    unittest.main()

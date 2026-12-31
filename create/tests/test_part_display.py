"""Headless observable tests for the manual single-solid display boundary."""

from dataclasses import replace
from hashlib import sha256
import json
import math
from pathlib import Path
from struct import pack
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from studio import part_display as software


UP = (0, 0, 1)
SILVER = (0.74, 0.78, 0.83, 0.31)
EDGE_BITS = 2


def lens_values(*, w=64, h=64, span=8, radius=10, flags=0, quality=1, focus=(0, 0, 0)):
    return [
        w,
        h,
        span,
        0,
        *focus,
        radius,
        1,
        0,
        0,
        0,
        0,
        1,
        0,
        0,
        0,
        0,
        1,
        0,
        quality,
        flags,
        0,
        0,
    ]


def triangle(a, b, c, normal=UP):
    return tuple((p, normal) for p in (a, b, c))


def quad(left, right, bottom, top, height=0, *, normal=UP, slopes=None):
    zl, zr = (height, height) if slopes is None else slopes
    a = (left, bottom, zl)
    b = (right, bottom, zr)
    c = (right, top, zr)
    d = (left, top, zl)
    return [triangle(a, b, c, normal), triangle(a, c, d, normal)]


def mesh_bytes(faces, finish=SILVER):
    mesh = bytearray(pack("<4s3I", b"QCM1", 1, len(faces) * 3, 1))
    mesh.extend(pack("<8f", 0, 0, 0, 1, *finish))
    for f in faces:
        for point, normal in f:
            mesh.extend(pack("<8f", *point, 0, *normal, 0))
    return bytes(mesh)


def image(faces, values=None, finish=SILVER):
    return software.render(
        software.decode_mesh(mesh_bytes(faces, finish)),
        software.parse_lens(lens_values() if values is None else values),
    )


def rgba(raw, col, row, width=64):
    start = 4 * (row * width + col)
    return tuple(raw[start : start + 4])


class SoftwarePartTests(unittest.TestCase):
    def test_solid_square_has_contiguous_pick_pixels_across_triangle_seam(self):
        raw = image(quad(-2, 2, -2, 2))
        self.assertEqual(len(raw), 64 * 64 * 4)
        alpha = raw[3::4]
        self.assertEqual(sum(alpha), 32 * 32)
        self.assertTrue(all(rgba(raw, x, y)[3] == 1 for y in range(16, 48) for x in range(16, 48)))
        self.assertEqual(rgba(raw, 15, 20)[3], 0)
        self.assertEqual(rgba(raw, 48, 20)[3], 0)

    def test_projected_aperture_keeps_background_and_reveals_a_surface_behind_it(self):
        frame = [
            *quad(-3, 3, 1, 3, 1),
            *quad(-3, 3, -3, -1, 1),
            *quad(-3, -1, -1, 1, 1),
            *quad(1, 3, -1, 1, 1),
        ]
        clean = image(frame)
        ring = image(frame, lens_values(flags=EDGE_BITS))
        ledge = quad(-0.5, 0.5, -0.5, 0.5, -1, normal=(0, 1, 0))
        below = image(frame + ledge)
        self.assertEqual(rgba(clean, 32, 32)[3], 0)
        self.assertEqual(rgba(ring, 32, 32)[3], 0)
        self.assertEqual(rgba(below, 32, 32), rgba(image(ledge), 32, 32))
        self.assertEqual(rgba(below, 39, 32)[3], 0)
        self.assertEqual(rgba(below, 42, 32), rgba(clean, 42, 32))

    def test_crossing_depth_planes_choose_per_pixel_not_face_order(self):
        rising = quad(-2, 2, -2, 2, slopes=(-1, 1), normal=(0, 0, 1))
        falling = quad(-2, 2, -2, 2, slopes=(1, -1), normal=(0, 1, 0))
        isolated_near = image(rising)
        isolated_far = image(falling)
        forward = image(rising + falling)
        reverse = image(falling + rising)
        self.assertNotEqual(rgba(isolated_near, 22, 33), rgba(isolated_far, 22, 33))
        self.assertEqual(forward, reverse)
        self.assertEqual(rgba(forward, 22, 33), rgba(isolated_far, 22, 33))
        self.assertEqual(rgba(forward, 41, 33), rgba(isolated_near, 41, 33))

    def test_near_and_far_clipping_and_partial_span(self):
        values = lens_values(radius=0.9)
        near, far = quad(-2, 2, -2, 2, 1.2), quad(-2, 2, -2, 2, -1.2)
        self.assertEqual(sum(image(near + far, values)[3::4]), 0)
        sloping = quad(-2, 2, -2, 2, slopes=(-2, 2))
        clip = image(sloping, values)
        self.assertEqual(rgba(clip, 20, 33)[3], 0)
        self.assertEqual(rgba(clip, 31, 33)[3], 1)
        self.assertEqual(rgba(clip, 43, 33)[3], 0)

    def test_nondefault_camera_axes_places_a_vertical_face(self):
        values = lens_values(focus=(0, 0, 2))
        values[12:15] = [0, 0, 1]
        values[16:19] = [0, -1, 0]
        a, b, c, d = (-1, 0, 1), (1, 0, 1), (1, 0, 3), (-1, 0, 3)
        face = [triangle(a, b, c, (0, -1, 0)), triangle(a, c, d, (0, -1, 0))]
        result = image(face, values)
        self.assertEqual(sum(result[3::4]), 16 * 16)
        self.assertEqual(rgba(result, 32, 32)[3], 1)
        self.assertEqual(rgba(result, 23, 32)[3], 0)

    def test_closed_outward_culling_matches_double_sided_render_and_preserves_clipping(self):
        a, b, c, d = (-1, -1, -1), (1, -1, -1), (1, 1, -1), (-1, 1, -1)
        e, f, g, h = (-1, -1, 1), (1, -1, 1), (1, 1, 1), (-1, 1, 1)
        faces = []
        for (p, q, r, s), normal in (
            ((d, c, b, a), (0, 0, -1)),
            ((e, f, g, h), (0, 0, 1)),
            ((a, b, f, e), (0, -1, 0)),
            ((b, c, g, f), (1, 0, 0)),
            ((c, d, h, g), (0, 1, 0)),
            ((d, a, e, h), (-1, 0, 0)),
        ):
            faces.extend((triangle(p, q, r, normal), triangle(p, r, s, normal)))
        body = software.decode_mesh(mesh_bytes(faces))
        self.assertTrue(body.closed_outward)
        double_sided = replace(body, closed_outward=False)
        for lens in (
            software.parse_lens(lens_values(flags=EDGE_BITS)),
            software.parse_lens(lens_values(flags=EDGE_BITS, focus=(0, 0, -1), radius=0.9)),
        ):
            drawn = software.render(body, lens)
            self.assertEqual(drawn, software.render(double_sided, lens))
            self.assertEqual(rgba(drawn, 32, 32)[3], 1)

    def test_edge_treatment_preserves_alpha_and_hides_rear_contours(self):
        front = quad(-2, 2, -2, 2, 1)
        rear = quad(-1, 1, -1, 1, -1)
        with_edges = lens_values(flags=EDGE_BITS)
        silhouette = image(front, with_edges)
        flat = image(front)
        self.assertEqual(flat[3::4], silhouette[3::4])
        self.assertEqual(rgba(flat, 31, 32), rgba(silhouette, 31, 32))
        self.assertNotEqual(rgba(flat, 16, 31), rgba(silhouette, 16, 31))
        self.assertEqual(silhouette, image(rear + front, with_edges))

    def test_finish_channels_and_interpolated_shading(self):
        faces = [triangle((-2, -2, 0), (2, -2, 0), (0, 2, 0))]
        finish = (0.06, 0.14, 0.53, 0.31)
        material = image(faces, finish=finish)
        red, green, blue, alpha = rgba(material, 32, 34)
        self.assertEqual(alpha, 1)
        self.assertLess(red, green)
        self.assertLess(green, blue)
        self.assertLess(blue, 235)

        c = math.sqrt(0.5)
        slopes = [(((-2, -2, 0), (-c, 0, c)), ((2, -2, 0), (c, 0, c)), ((0, 2, 0), UP))]
        quality = image(slopes)
        fast = image(slopes, lens_values(quality=0))
        self.assertEqual(quality[3::4], fast[3::4])
        self.assertGreater(len({rgba(quality, x, 40) for x in range(22, 43)}), 4)
        self.assertEqual(len({rgba(fast, x, 40) for x in range(22, 43)}), 1)

    def test_oblique_finish_preserves_selection_and_emphasizes_rims(self):
        values = lens_values()
        c = math.sqrt(0.5)
        values[12:15] = [0, c, c]
        values[16:19] = [0, -c, c]
        faces = quad(-2, 2, -2, 2)
        finish = (0.09, 0.29, 0.8, 0.33)
        clean = image(faces, values, finish)
        values[21] = EDGE_BITS
        rim = image(faces, values, finish)
        self.assertEqual(rim[3::4], clean[3::4])
        self.assertGreater(rgba(rim, 16, 31)[1], rgba(clean, 16, 31)[1])
        self.assertEqual(rgba(rim, 31, 31), rgba(clean, 31, 31))
        # Render the same vertical wall with two triangulations.
        a, b, c0, d = (-2, 0, -2), (2, 0, -2), (2, 0, 2), (-2, 0, 2)
        normal = (0, -1, 0)
        values[21] = 0
        wall = image([triangle(a, b, c0, normal), triangle(a, c0, d, normal)], values, finish)
        self.assertGreater(rgba(wall, 32, 24)[2], rgba(wall, 32, 39)[2])
        self.assertEqual(wall, image([triangle(a, b, d, normal), triangle(b, c0, d, normal)], values, finish))

    def test_rejects_mesh_inventory_positions_normals_and_material(self):
        payload = mesh_bytes(quad(-2, 2, -2, 2))
        variants = [
            payload[:-1],
            payload + b"\x00",
            payload[:4] + pack("<I", 2) + payload[8:],
            mesh_bytes(quad(-2, 2, -2, 2), (0.0, 0.0, 1.01, 0.2)),
            mesh_bytes([triangle((0, 0, 0), (1, 0, 0), (2, 0, 0))]),
            mesh_bytes([triangle((0, 0, 0), (1, 0, 0), (1, 0, 0))]),
            mesh_bytes([triangle((0, 0, 0), (1, 0, 0), (0, 1, 0), (1, 1, 1))]),
            mesh_bytes([triangle((0, 0, 0), (float("nan"), 0, 0), (0, 1, 0))]),
            mesh_bytes([triangle((0, 0, 0), (1, 0, 0), (0, 700, 0))]),
        ]
        for i, raw in enumerate(variants):
            with self.subTest(i=i):
                with self.assertRaisesRegex(ValueError, "mesh"):
                    software.decode_mesh(raw)

    def test_load_requires_absolute_regular_digest_bound_file(self):
        payload = mesh_bytes(quad(-2, 2, -2, 2))
        digest = sha256(payload).hexdigest()
        with TemporaryDirectory() as temp:
            path = Path(temp) / "model.mesh"
            path.write_bytes(payload)
            self.assertEqual(len(software.load_mesh(path, digest).triangles), 2)
            alias = path.with_name("alias.mesh")
            alias.symlink_to(path)
            for invalid, key in (
                (path.name, digest),
                (path, "a" * 64),
                (alias, digest),
                (path.parent, digest),
            ):
                with self.subTest(invalid=invalid):
                    with self.assertRaisesRegex(ValueError, "mesh"):
                        software.load_mesh(invalid, key)

    def test_rejects_nonfinite_invalid_camera_and_work_limits(self):
        for index, value in (
            (0, True),
            (0, 3073),
            (1, 10000),
            (2, 0),
            (2, float("nan")),
            (3, 1),
            (4, 2**400),
            (7, -1),
            (8, 0.97),
            (12, 1),
            (16, 1),
            (20, 2),
            (21, 4),
            (23, 2),
        ):
            values = lens_values()
            values[index] = value
            with self.subTest(index=index, value=value):
                with self.assertRaisesRegex(ValueError, "lens"):
                    software.parse_lens(values)
        with self.assertRaisesRegex(ValueError, "lens"):
            software.parse_lens(lens_values(w=800, h=800))
        with patch.object(software, "MAX_SAMPLES", 20):
            with self.assertRaisesRegex(ValueError, "work limit"):
                image(quad(-2, 2, -2, 2))

    def test_cli_protocol_emits_exactly_one_frame_per_valid_lens(self):
        payload = mesh_bytes(quad(-2, 2, -2, 2))
        with TemporaryDirectory() as temp:
            path = Path(temp) / "model.mesh"
            path.write_bytes(payload)
            argv = [sys.executable, "-IB", software.__file__, str(path), sha256(payload).hexdigest()]
            small = lens_values(w=24, h=16)
            large = lens_values(w=48, h=34, flags=EDGE_BITS)
            requests = (json.dumps(small) + "\n" + json.dumps(large) + "\n").encode()
            result = subprocess.run(argv, input=requests, capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, b"")
            faces = quad(-2, 2, -2, 2)
            self.assertEqual(result.stdout, image(faces, small) + image(faces, large))
            prefix = (json.dumps(small) + "\n").encode()
            wrong = subprocess.run(
                argv, input=prefix + b"[]" + b" " * 3000 + b"\n", capture_output=True, timeout=10
            )
            self.assertNotEqual(wrong.returncode, 0)
            self.assertEqual(wrong.stdout, image(faces, small))
            self.assertNotIn(str(path).encode(), wrong.stderr)


if __name__ == "__main__":
    unittest.main()

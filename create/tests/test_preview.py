"""Check the preview's PNG framing, geometry coverage and depth ordering."""

import math
import struct
import unittest
import zlib
from array import array

from portable import triangles
from preview import _draw_triangle, png


ANGLE = {
    "kind": "angle",
    "length": 80.0,
    "width": 40.0,
    "height": 50.0,
    "thickness": 6.0,
    "hole_diameter": 6.0,
    "inset_x": 12.0,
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


class PreviewTests(unittest.TestCase):
    def decode(self, image: bytes, width: int, height: int) -> list[bytes]:
        self.assertEqual(image[:8], b"\x89PNG\r\n\x1a\n")
        offset = 8
        idat = bytearray()
        kinds = []
        while offset < len(image):
            size, kind = struct.unpack_from(">I4s", image, offset)
            data = image[offset + 8 : offset + 8 + size]
            (checksum,) = struct.unpack_from(">I", image, offset + 8 + size)
            self.assertEqual(checksum, zlib.crc32(kind + data))
            kinds.append(kind)
            if kind == b"IHDR":
                self.assertEqual(struct.unpack(">IIBBBBB", data), (width, height, 8, 2, 0, 0, 0))
            elif kind == b"IDAT":
                idat.extend(data)
            offset += 12 + size
        self.assertEqual(kinds[0], b"IHDR")
        self.assertEqual(kinds[-1], b"IEND")
        scanlines = zlib.decompress(idat)
        stride = 3 * width + 1
        self.assertEqual(len(scanlines), stride * height)
        self.assertEqual(set(scanlines[::stride]), {0})
        return [scanlines[start + 1 : start + stride] for start in range(0, len(scanlines), stride)]

    def test_angle_fits_portrait_and_landscape(self):
        mesh = triangles(ANGLE)
        for width, height in ((95, 156), (160, 93)):
            with self.subTest(width=width, height=height):
                pixels = self.decode(png(ANGLE, mesh, width, height), width, height)
                self.assertEqual(pixels[0], pixels[0][:3] * width)
                self.assertEqual(pixels[-1], pixels[-1][:3] * width)
                self.assertTrue(all(row[:3] == row[-3:] for row in pixels))
                self.assertGreater(sum(red < 180 for row in pixels for red in row[::3]), width * height // 10)

    def test_through_bore_reveals_the_ground(self):
        width, height = 156, 150
        opened = self.decode(png(FLANGE, triangles(FLANGE), width, height), width, height)
        closed_spec = dict(FLANGE, bore_diameter=0.0)
        closed = self.decode(png(closed_spec, triangles(closed_spec), width, height), width, height)
        center_x = 3 * (width // 2)
        center_y = height // 2
        self.assertGreater(opened[center_y][center_x], closed[center_y][center_x] + 20)
        self.assertLess(opened[height * 2 // 5][center_x], closed[height * 2 // 5][center_x] - 20)

    def test_intersecting_projections_follow_per_sample_depth(self):
        ramp = [(0.0, 0.0, 0.0), (4.0, 0.0, 8.0), (0.0, 4.0, 0.0)]
        level = [(0.0, 0.0, 2.5), (4.0, 0.0, 2.5), (0.0, 4.0, 2.5)]
        first = [(ramp, 60, 1), (level, 160, 2)]
        buffers = []
        for ordered in (first, list(reversed(first))):
            depth = array("f", [-math.inf] * 16)
            surface = bytearray(16)
            faces = array("H", [0] * 16)
            for points, shade, face in ordered:
                _draw_triangle(points, [shade] * 3, face, 4, depth, faces, surface)
            self.assertEqual((depth[0], surface[0], faces[0]), (2.5, 160, 2))
            self.assertEqual((depth[2], surface[2], faces[2]), (5.0, 60, 1))
            buffers.append(surface)
        self.assertEqual(buffers[0], buffers[1])

    def test_slender_geometry_and_a_one_pixel_canvas(self):
        spec = {
            "kind": "plate",
            "length": 500.0,
            "width": 1.0,
            "thickness": 1.0,
            "corner_radius": 0.0,
            "hole_diameter": 0.0,
            "inset_x": 0.0,
            "inset_y": 0.0,
            "slot_length": 0.0,
            "slot_width": 0.0,
        }
        mesh = triangles(spec)
        self.decode(png(spec, mesh, 1, 1), 1, 1)
        pixels = self.decode(png(spec, mesh, 181, 100), 181, 100)
        colored = sum(red < 237 for row in pixels for red in row[::3])
        self.assertGreater(colored, 15)
        self.assertLess(colored, 800)

    def test_requires_a_mesh_and_positive_dimensions(self):
        with self.assertRaises(ValueError):
            png(ANGLE, [])
        with self.assertRaises(ValueError):
            png(ANGLE, triangles(ANGLE), width=0)

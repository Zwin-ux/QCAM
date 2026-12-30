"""Headless checks for the Python viewport and its shared camera framing."""

import math
import unittest
from unittest.mock import patch

from studio import projection


PLATE = dict(kind="plate", length=100, width=60, thickness=8)
ANGLE = dict(kind="angle", length=80, width=40, height=50, thickness=6, hole_diameter=6, inset_x=12)
FLANGE = dict(
    kind="flange", diameter=80, thickness=8, bore_diameter=32, bolt_circle=60, bolt_count=5, hole_diameter=6
)


def _extents(draws: list[projection.Fill]) -> tuple[float, float, float, float]:
    x, y = zip(*(point for _, triangle in draws for point in triangle))
    return min(x), min(y), max(x), max(y)


def _inside(point: projection.Point2, triangle: projection.ScreenTriangle) -> bool:
    ax, ay = triangle[-1]
    signs = []
    for bx, by in triangle:
        signs.append((bx - ax) * (point[1] - ay) - (by - ay) * (point[0] - ax))
        ax, ay = bx, by
    return min(signs) >= -1e-8 or max(signs) <= 1e-8


class ProjectionTests(unittest.TestCase):
    def assertVectorAlmostEqual(self, actual: tuple, expected: tuple) -> None:
        self.assertEqual(len(actual), len(expected))
        for got, want in zip(actual, expected):
            self.assertAlmostEqual(got, want, places=8)

    def test_named_axis_views_and_backface_culling(self) -> None:
        width, height = 500, 400
        for az, el, horizontal, vertical in ((-90, 90, 100, 60), (-90, 0, 100, 8), (0, 0, 60, 8)):
            with self.subTest(azimuth=az, elevation=el):
                target, span = projection.frame(PLATE, width, height, az, el)
                self.assertVectorAlmostEqual(target, (0, 0, 4))
                self.assertAlmostEqual(span, horizontal / 0.8)
                draws = projection.project(PLATE, width, height, az, el)
                self.assertEqual(len(draws), 2)
                half_y = vertical * width / span / 2
                self.assertVectorAlmostEqual(_extents(draws), (50, 200 - half_y, 450, 200 + half_y))

    def test_angle_fit_uses_its_projected_outline_in_both_aspects(self) -> None:
        azimuth, elevation = -55, 33
        az, el = math.radians(azimuth), math.radians(elevation)
        # The missing upper-front corner of the L distinguishes its outline
        # from the enclosing cuboid when both Y and Z contribute to screen up.
        ends = [(x, y, z) for x in (-40, 40) for y, z in ((0, 0), (40, 0), (40, 6), (6, 6), (6, 50), (0, 50))]
        projected = [
            (
                -x * math.sin(az) + y * math.cos(az),
                z * math.cos(el) - (x * math.cos(az) + y * math.sin(az)) * math.sin(el),
                z * math.sin(el) + (x * math.cos(az) + y * math.sin(az)) * math.cos(el),
            )
            for x, y, z in ends
        ]
        xs, ys, zs = zip(*projected)
        horizontal, vertical = max(xs) - min(xs), max(ys) - min(ys)
        for width, height in ((700, 280), (311, 640)):
            with self.subTest(width=width, height=height):
                target, span = projection.frame(ANGLE, width, height, azimuth, elevation)
                self.assertAlmostEqual(span, max(horizontal, vertical * width / height) / 0.8)
                x, y, z = target
                along = x * math.cos(az) + y * math.sin(az)
                self.assertVectorAlmostEqual(
                    (
                        -x * math.sin(az) + y * math.cos(az),
                        z * math.cos(el) - along * math.sin(el),
                        z * math.sin(el) + along * math.cos(el),
                    ),
                    ((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2, (min(zs) + max(zs)) / 2),
                )
                draws = projection.project(ANGLE, width, height, azimuth, elevation)
                lo_x, lo_y, hi_x, hi_y = _extents(draws)
                self.assertVectorAlmostEqual((lo_x + hi_x, lo_y + hi_y), (width, height))
                self.assertAlmostEqual(max((hi_x - lo_x) / width, (hi_y - lo_y) / height), 0.8)

    def test_pan_and_zoom_keep_the_model_target_in_sync(self) -> None:
        width, height = 640, 360
        camera = width, height, -90, 0
        base_target, base_span = projection.frame(PLATE, *camera)
        actual_target, span = projection.frame(PLATE, *camera, zoom=1.5, pan=(21, -16))
        self.assertAlmostEqual(span, base_span / 1.5)
        scale = width / span
        self.assertVectorAlmostEqual(actual_target, (base_target[0] - 21 / scale, 0, 4 - 16 / scale))
        initial = projection.project(PLATE, *camera)
        moved = projection.project(PLATE, *camera, zoom=1.5, pan=(21, -16))
        self.assertEqual(len(initial), len(moved))
        for (color, original), (moved_color, shifted) in zip(initial, moved):
            self.assertEqual(color, moved_color)
            for (x, y), output in zip(original, shifted):
                self.assertVectorAlmostEqual(output, ((x - 320) * 1.5 + 341, (y - 180) * 1.5 + 164))

    def test_depth_sort_and_invalid_triangle_culling(self) -> None:
        near = ((0.0, 0.0, 2.0), (4.0, 0.0, 2.0), (0.0, 4.0, 2.0))
        far = ((1.0, 1.0, 1.0), (4.0, 1.0, 1.0), (1.0, 4.0, 1.0))
        edge_on = ((0.0, 0.0, 0.0), (0.0, 2.0, 0.0), (0.0, 0.0, 2.0))
        degenerate = (near[0], near[0], near[1])
        facing_away = (far[0], far[2], far[1])
        self.addCleanup(projection._mesh.cache_clear)
        with patch.object(
            projection.portable, "triangles", return_value=[near, edge_on, degenerate, facing_away, far]
        ):
            draws = projection.project(dict(PLATE, thickness=7), 320, 240, -90, 90)
        self.assertEqual(len(draws), 2)
        self.assertGreater(min(x for x, _ in draws[0][1]), min(x for x, _ in draws[1][1]))

    def test_top_view_preserves_the_bore_and_iso_has_wall_highlights(self) -> None:
        width, height = 400, 400
        spec = dict(FLANGE, units="mm")
        top = projection.project(spec, width, height, -90, 90)
        self.assertFalse(any(_inside((200.0, 200.0), face) for _, face in top))
        self.assertTrue(any(_inside((300.0, 200.0), face) for _, face in top))
        oblique = projection.project(spec, width, height, -55, 33)
        self.assertEqual(oblique, projection.project(FLANGE, width, height, -55, 33))
        colors = {color for color, _ in oblique}
        self.assertGreater(len(colors), 5)
        self.assertTrue(all(0 <= r <= g <= b <= 255 and b - r <= 10 for r, g, b in colors))

    def test_invalid_viewport_parameters_are_refused(self) -> None:
        defaults = dict(width=400, height=300, azimuth=-55, elevation=33, zoom=1.0, pan=(0.0, 0.0))
        for update in (
            dict(width=0),
            dict(height=-1),
            dict(zoom=0),
            dict(zoom=math.inf),
            dict(azimuth=math.nan),
            dict(elevation=math.inf),
            dict(pan=(0, math.inf)),
        ):
            with self.subTest(update=update):
                with self.assertRaises(ValueError):
                    projection.frame(PLATE, **dict(defaults, **update))
        with self.assertRaises(ValueError):
            projection.project(dict(PLATE, units="in"), **defaults)


if __name__ == "__main__":
    unittest.main()

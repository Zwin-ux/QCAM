"""Independent checks on station readings close to shallow wall intersections."""

import math
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import design_section
import project
from studio import seat_probe


class WallRangeTests(unittest.TestCase):
    def test_rotated_wall_windows_match_direct_distance(self):
        import random
        import design_wall as wall

        rng = random.Random(72519)
        checks = hits = 0
        for _ in range(360):
            angle = rng.uniform(-math.pi, math.pi)
            dx, dy = math.cos(angle), math.sin(angle)
            foot = rng.uniform(-240, 240)
            radius = rng.uniform(0.05, 95)
            guard = rng.choice([2.0e-6, 1.0e-5, 0.001])
            offset = radius + rng.uniform(-2, 2) * guard
            x, y = foot * dx - offset * dy, foot * dy + offset * dx
            window = sorted((rng.uniform(-220, foot), rng.uniform(foot, 220)))
            intervals = wall._ring(window, x, y, (dx, dy), radius, guard)
            for i in range(37):
                u = foot + math.sqrt(radius * guard) * rng.uniform(-3, 3)
                expected = (
                    window[0] <= u <= window[1] and abs(math.hypot(dx * u - x, dy * u - y) - radius) <= guard
                )
                actual = any(a <= u <= b for a, b in intervals)
                self.assertEqual(actual, expected, (radius, guard, u, intervals))
                checks += 1
                hits += int(actual)
        self.assertEqual(checks, 13320)
        self.assertGreater(hits, 1000)
        self.assertLess(hits, 10000)

    def test_mismatched_guard_suppresses_a_reading(self):
        section = dict(guard_mm=1e-5, walls_mm=[[0, 0.1]], bands=[[0, 1, [-1, 1]]])
        self.assertEqual(seat_probe.sample(section, 0.5, 2e-6).status, "unavailable")
        for u in (0, 0.05, 0.1):
            self.assertEqual(seat_probe.sample(section, u, 1e-5).status, "edge")
        self.assertEqual(seat_probe.sample(section, 0.10001, 1e-5).spans, ((0, 1),))


@unittest.skipUnless(project.has_step(), "The optional pinned STEP kernel is unavailable")
class WallStationTests(unittest.TestCase):
    @staticmethod
    def model(plan):
        from studio.design_build import build_model

        with TemporaryDirectory() as work:
            return build_model(plan, Path(work))

    def test_nearly_tangent_bore_in_both_directions(self):
        from OCP.BRepClass3d import BRepClass3d_SolidClassifier
        from OCP.TopAbs import TopAbs_IN, TopAbs_ON, TopAbs_OUT
        from OCP.gp import gp_Pnt
        from test_design_seat import bench, circle

        model = self.model(bench(circle("through", 4, x=27, y=2)))
        check = BRepClass3d_SolidClassifier(model[0])
        guard = 2e-6
        counts = {"edge": 0, "clear": 0, "material": 0}
        for y in (-1e-5, -1e-6, 0, 1e-6, 1e-5, 1e-4, 0.01):
            for sign in (1, -1):
                with self.subTest(y=y, sign=sign):
                    cut = design_section.cut(model, [0, y], [sign, 0])
                    self.assertIsNotNone(cut)
                    half = math.sqrt(max(0, 4 - (2 - y) ** 2))
                    for dx in (
                        -0.01,
                        -0.001,
                        -6e-4,
                        -5e-5,
                        -1e-5,
                        -3e-6,
                        0,
                        3e-6,
                        1e-5,
                        5e-5,
                        6e-4,
                        0.001,
                        0.003,
                        0.01,
                    ):
                        for side in (-1, 1):
                            x = 27 + side * (half + dx)
                            check.Perform(gp_Pnt(x, y, 5), 1e-7)
                            reading = seat_probe.sample(cut, sign * x, guard)
                            counts[reading.status] += 1
                            dist = math.hypot(x - 27, y - 2) - 2
                            if abs(dist) < guard or check.State() == TopAbs_ON:
                                self.assertEqual(reading.status, "edge", (x, y, dist, check.State()))
                            elif abs(dist) > guard + 1e-8:
                                if dist < 0:
                                    self.assertEqual(check.State(), TopAbs_OUT)
                                    self.assertEqual(reading.status, "clear")
                                else:
                                    self.assertEqual(check.State(), TopAbs_IN)
                                    self.assertEqual(reading.spans, ((0, 8),))
        self.assertGreater(min(counts.values()), 0)

    def test_shallow_and_parallel_flat_walls_are_limited_to_the_trimmed_face(self):
        from test_design_seat import bench, rectangle

        model = self.model(bench(rectangle(op="pocket", width=8, height=4, x=30, y=2, z=8, depth=4)))
        guard = 2e-6
        for sign in (1, -1):
            for slope in (0, 0.001, -0.001):
                offset = 1e-6 if slope == 0 else 0
                direction = [sign * math.cos(slope), sign * math.sin(slope)]
                center = [30, offset]
                cut = design_section.cut(model, center, direction)
                self.assertIsNotNone(cut)
                for delta in (0.0005, 0.001, 0.01, 2, 5, -0.0005, -0.001, -0.01, -2, -5):
                    point = seat_probe.sample(cut, delta, guard)
                    y = offset + direction[1] * delta
                    if abs(delta) < 4 and abs(y) <= guard:
                        self.assertEqual(point.status, "edge", (slope, delta))
                    else:
                        height = 4 if abs(delta) < 4 and y > 0 else 8
                        self.assertEqual(point.spans, ((0, height),), (slope, delta))

"""Check focus, shared scale and full-scene depth on large and small changes."""

from itertools import product
import math
import unittest

from studio.project_camera import ProjectCamera, dot


def camera():
    blank = [-250, -150, 0, 250, 150, 12]
    return ProjectCamera(
        dict(
            view=(-54, 34),
            bodies=[dict(box=blank, group=0, explode=(0, 0, 0))],
            groups=["Part"],
            editable=dict(id=0),
        )
    )


def projected(p, lens, width, height):
    delta = tuple(a - b for a, b in zip(p, lens[4:7]))
    return (
        width / 2 + width * dot(delta, lens[8:11]) / lens[2],
        height / 2 - width * dot(delta, lens[12:15]) / lens[2],
    )


class CameraTests(unittest.TestCase):
    def test_focus_on_small_change_keeps_both_regions_and_full_stock_depth(self):
        c = camera()
        added = [219.9, 93.9, 10, 220.1, 94.1, 11]
        removed = [219.9, 93.9, 11, 220.1, 94.1, 12]
        for w, h in ((652, 512), (997, 707)):
            for preset in ("Top", "Iso", "Right", "Front"):
                c.fit()
                c.reset(preset)
                full = c.pack(w, h)
                c.frame_region([added, removed])
                crop = c.pack(w, h)
                self.assertLess(crop[2], full[2] / 50)
                for point in c.region:
                    x, y = projected(point, crop, w, h)
                    self.assertTrue(0 < x < w and 0 < y < h)
                for vertex in c.corners():
                    self.assertLess(math.dist(vertex, crop[4:7]), crop[7])
                self.assertEqual(crop[-2], 0)
                c.fit()
                self.assertEqual(full, c.pack(w, h))

    def test_focus_follows_orbit_and_home_returns_to_union(self):
        c = camera()
        original = c.pack(680, 480)
        c.frame_region([None, [219.9, -100, 5, 220.1, -99, 7]])
        saved = c.region
        c.orbit(30, 0)
        self.assertEqual(c.region, saved)
        x, y = projected((220, -99.5, 6), c.pack(680, 480), 680, 480)
        self.assertAlmostEqual(x, 340)
        self.assertAlmostEqual(y, 240)
        c.magnify(3)
        c.home()
        self.assertEqual(original, c.pack(680, 480))

    def test_bad_bounds_do_not_reset_an_active_focus(self):
        c = camera()
        c.frame_region([[4.99, 1, 0.001, 5, 1.01, 0.01]])
        crop = c.region
        for bad in ([1] * 6, [0, 0, 0, 1, 2, math.nan], [False, 0, 0, 1, 2, 3], [0, 0, 1]):
            with self.assertRaises(ValueError):
                c.frame_region([bad])
            self.assertEqual(c.region, crop)
        c.magnify(20)
        self.assertGreater(c.pack(720, 480)[2], 0.01)
        self.assertEqual(set(c.region), set(product((4.99, 5), (1, 1.01), (0.001, 0.01))))
        c.frame_region([None, None])
        self.assertFalse(c.region)

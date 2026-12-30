"""Verify stock display through camera serialization and CPU projection."""

import math
import struct
import unittest

from studio import camera, projection


FLANGE = dict(
    kind="flange", diameter=120, thickness=8, bore_diameter=60, bolt_circle=94, bolt_count=12, hole_diameter=6
)
PLATE = dict(
    kind="plate", length=100, width=60, thickness=8, corner_radius=6, hole_diameter=5, inset_x=10, inset_y=10
)
ANGLE = dict(kind="angle", length=80, width=40, height=50, thickness=6)
SIZES = ((1024, 680), (1440, 900))
_STOCK_FIELDS = (3, 11, 14, 15)  # Enabled, fraction, active bit plus one, completed mask.


def _bounds(fills):
    x, y = zip(*(point for _, face in fills for point in face))
    return min(x), min(y), max(x), max(y)


def _covers(fills, point):
    x, y = point
    for _, face in fills:
        a = face[-1]
        signs = []
        for b in face:
            signs.append((b[0] - a[0]) * (y - a[1]) - (b[1] - a[1]) * (x - a[0]))
            a = b
        if min(signs) >= -1e-8 or max(signs) <= 1e-8:
            return True
    return False


def _paint_at(fills, point):
    return next((fill[0] for fill in reversed(fills) if _covers([fill], point)), None)


class StockDisplayTests(unittest.TestCase):
    def test_lens_packs_float32_mask_depth_and_distinct_bore_zero(self):
        spec = dict(FLANGE, bolt_count=16)
        view = camera.Camera(zoom=1.2, pan=(19, -11))
        all_holes = (1 << 17) - 1
        states = (
            (None, (0, 0.0, 0, 0)),
            ((0, None, 0.0), (1, 0.0, 0, 0)),
            ((1 << 3, 0, 0.25), (1, 0.25, 1, 8)),
            ((all_holes ^ (1 << 16), 16, 0.75), (1, 0.75, 17, all_holes ^ (1 << 16))),
            ((all_holes, None, 0.0), (1, 0.0, 0, all_holes)),
        )
        for w, h in SIZES:
            with self.subTest(width=w, height=h):
                baseline = view.lens(spec, w, h, quality=False, grid=False, cobalt=True)
                self.assertEqual(baseline[:3], [round(w * 0.82), round(h * 0.82), 1])
                for stock, expect in states:
                    lens = view.lens(spec, w, h, quality=False, grid=False, cobalt=True, stock=stock)
                    self.assertEqual(len(lens), 40)
                    self.assertTrue(all(map(math.isfinite, lens)))
                    packet = struct.unpack("<40f", struct.pack("<40f", *lens))
                    self.assertEqual(tuple(packet[index] for index in _STOCK_FIELDS), expect)
                    self.assertEqual(
                        [lens[i] for i in range(40) if i not in _STOCK_FIELDS],
                        [baseline[i] for i in range(40) if i not in _STOCK_FIELDS],
                    )
                self.assertEqual(
                    view.lens(spec, w, h, quality=False, grid=False, cobalt=True, stock=None), baseline
                )

    def test_top_projection_distinguishes_filled_through_and_partial_plate_openings(self):
        view = camera.Camera(az=-90, el=90, zoom=1.15, pan=(13, -9))
        centers = [(-40, -20), (-40, 20), (40, -20), (40, 20)]
        states = (
            (None, (False, False, False, False)),
            ((0, None, 0.0), (True, True, True, True)),
            ((1 << 2, 3, 0.5), (True, False, True, True)),
            ((1 << 2 | 1 << 3, None, 0.0), (True, False, False, True)),
            (None, (False, False, False, False)),
        )
        for w, h in SIZES:
            with self.subTest(width=w, height=h):
                _, span = view.span(PLATE, w, h)
                scale = w / span
                samples = [(w / 2 + scale * x + 13, h / 2 - scale * y - 9) for x, y in centers]
                for stock, expected in states:
                    fills = projection.project(
                        PLATE, w, h, view.az, view.el, view.zoom, view.pan, stock=stock
                    )
                    self.assertEqual(tuple(_covers(fills, sample) for sample in samples), expected)

    def test_oblique_projection_moves_bore_floor_but_keeps_entry_at_the_drawing_plane(self):
        view = camera.Camera(az=-90, el=60, pan=(9, 11))
        w, h = SIZES[0]
        _, span = view.span(FLANGE, w, h)
        scale = w / span
        x = w / 2 + 9 + scale * (FLANGE["bore_diameter"] / 2)

        def rim_screen(z):
            return x, h / 2 + 11 - scale * math.cos(math.radians(60)) * (z - 4)

        def has_vertex(fills, point):
            return any(math.dist(vertex, point) < 1e-7 for _, face in fills for vertex in face)

        for fraction in (0.25, 0.75):
            with self.subTest(fraction=fraction):
                stock = (0, 0, fraction)
                lens = view.lens(FLANGE, w, h, stock=stock)
                fraction_on_wire = lens[11]
                fills = projection.project(FLANGE, w, h, view.az, view.el, view.zoom, view.pan, stock=stock)
                self.assertTrue(has_vertex(fills, rim_screen(8)))
                self.assertTrue(has_vertex(fills, rim_screen(8 * (1 - fraction_on_wire))))
                self.assertFalse(has_vertex(fills, rim_screen(8 * fraction_on_wire)))

    def test_same_silhouette_and_fit_at_every_stock_stage(self):
        for spec, first_mask in ((FLANGE, 1 << 11), (PLATE, 1 << 4)):
            for w, h in SIZES:
                for preset in ("Top", "Iso"):
                    with self.subTest(kind=spec["kind"], width=w, preset=preset):
                        view = camera.Camera(*camera.ANGLES[preset])
                        target, span = view.span(spec, w, h)
                        design = projection.project(spec, w, h, view.az, view.el)
                        bounds = _bounds(design)
                        self.assertAlmostEqual(
                            max((bounds[2] - bounds[0]) / w, (bounds[3] - bounds[1]) / h), 0.8, delta=0.001
                        )
                        for state in ((0, None, 0.0), (first_mask, 1, 0.87), (first_mask | 2, None, 0.0)):
                            lens = view.lens(spec, w, h, stock=state)
                            self.assertEqual(lens[7], span)
                            self.assertEqual(tuple(lens[8:11]), target)
                            fills = projection.project(spec, w, h, view.az, view.el, stock=state)
                            for actual, expected in zip(_bounds(fills), bounds):
                                self.assertAlmostEqual(actual, expected, delta=0.002)

    def test_opening_walls_cannot_paint_over_the_nearer_cap(self):
        w, h = SIZES[0]
        for elevation, stock, solid_pixel in (
            (33, (0, 1, 0.8), (784.123, 434.902)),  # Partial pocket, top of stock.
            (-33, (2, None, 0.0), (757.29, 222.57)),  # Through hole, bottom of stock.
            (33, None, (268.29, 225.57)),  # Through hole, ordinary design.
        ):
            with self.subTest(elevation=elevation, stock=stock):
                blank = projection.project(FLANGE, w, h, -55, elevation, stock=(0, None, 0.0))
                cut = projection.project(FLANGE, w, h, -55, elevation, stock=stock)
                cap = _paint_at(blank, solid_pixel)
                self.assertIsNotNone(cap)
                self.assertEqual(_paint_at(cut, solid_pixel), cap)

    def test_switching_parts_and_clearing_stock_return_to_the_ordinary_design(self):
        view = camera.Camera()
        w, h = SIZES[0]

        def show(spec, stock=None):
            return projection.project(spec, w, h, view.az, view.el, stock=stock)

        revised = dict(FLANGE, bore_diameter=48)
        slotted = dict(PLATE, slot_length=36, slot_width=10)
        originals = {spec["kind"]: show(spec) for spec in (FLANGE, slotted, ANGLE)}
        original_revision = show(revised)
        self.assertNotEqual(original_revision, originals["flange"])
        stock_state = (0, 0, 0.5)
        self.assertNotEqual(show(revised, stock_state), show(FLANGE, stock_state))
        self.assertNotEqual(show(FLANGE, stock_state), originals["flange"])
        for spec in (ANGLE, slotted, FLANGE):
            self.assertEqual(show(spec), originals[spec["kind"]])
            lens = view.lens(spec, w, h)
            self.assertEqual(tuple(lens[index] for index in _STOCK_FIELDS), (0, 0, 0, 0))
        self.assertEqual(show(revised, None), original_revision)

    def test_invalid_stock_projection_does_not_reuse_a_cached_valid_frame(self):
        w, h = SIZES[0]
        valid = projection.project(PLATE, w, h, -90, 90, stock=(0, 1, 0.5))
        for stock in ((1, None, 0.0), (0, 1, 1.0), (2, 1, 0.5), (0, None, 0.5)):
            with self.subTest(stock=stock):
                with self.assertRaises(ValueError):
                    projection.project(PLATE, w, h, -90, 90, stock=stock)
        self.assertEqual(projection.project(PLATE, w, h, -90, 90, stock=(0, 1, 0.5)), valid)


if __name__ == "__main__":
    unittest.main()

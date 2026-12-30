"""Verify nominal slot stock playback, obround meshes, CPU display and N48 slot coverage."""

from collections import defaultdict
from copy import deepcopy
import json
import math
import struct
import unittest

import portable
import schema
from studio import camera, coverage_delta, drawing_stock, projection, removal, revisions, stockmesh


STEP = "1" * 64
LIBRARY_A = "a" * 64
LIBRARY_B = "b" * 64
GEOMETRY = "3" * 64
TOOL_A = "a1234567-1234-1234-1234-123456789abc"
TOOL_B = "b1234567-1234-1234-1234-123456789abc"
SCOPE = "Local nominal volumes assume each opening starts filled. Other faces are unassessed."

SLOT_ONLY = {
    "kind": "plate",
    "length": 120,
    "width": 72,
    "thickness": 8,
    "corner_radius": 6,
    "slot_length": 52,
    "slot_width": 14,
}
SLOT_AND_HOLES = {
    "kind": "plate",
    "length": 100,
    "width": 60,
    "thickness": 8,
    "corner_radius": 6,
    "hole_diameter": 5,
    "inset_x": 10,
    "inset_y": 10,
    "slot_length": 36,
    "slot_width": 10,
}
MIN_SLOT = {
    "kind": "plate",
    "length": 3.5,
    "width": 2.0,
    "thickness": 1.0,
    "slot_length": 1.5,
    "slot_width": 1.0,
}
UNSLOTTED = {
    "kind": "plate",
    "length": 100,
    "width": 60,
    "thickness": 8,
    "corner_radius": 6,
    "hole_diameter": 5,
    "inset_x": 10,
    "inset_y": 10,
}
SIZES = ((1024, 680), (1440, 900))
_STOCK_FIELDS = (3, 11, 14, 15)


def _slot_volume(spec):
    length, width, depth = spec["slot_length"], spec["slot_width"], spec["thickness"]
    return ((length - width) * width + math.pi * (width / 2) ** 2) * depth


def _hole_volume(spec):
    return math.pi * (spec["hole_diameter"] / 2) ** 2 * spec["thickness"]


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


def _bounds(fills):
    x, y = zip(*(point for _, face in fills for point in face))
    return min(x), min(y), max(x), max(y)


def _slot_row(
    spec,
    feature=1,
    *,
    status="full",
    sweep_mode="straight",
    center_offset=0.0,
    row=4,
    tool_guid=TOOL_A,
    reason="No eligible flat end mill spans the slot depth.",
):
    nominal = _slot_volume(spec)
    full = status == "full"
    record = {
        "feature": feature,
        "feature_key": f"slot:{feature - 1}",
        "kind": "Through slot",
        "status": status,
        "nominal_mm3": nominal,
        "remaining_mm3": 0.0 if full else nominal,
        "reason": None if full else reason,
        "tool_guid": tool_guid if full else None,
        "row": row if full else None,
        "ties": 1 if full else 0,
        "holder_available": False if full else None,
        "holder_issue": "No holder declared." if full else None,
        "center_mm": [0.0, 0.0, float(spec["thickness"])],
        "axis": [0.0, 0.0, 1.0],
        "depth_mm": float(spec["thickness"]),
        "width_mm": float(spec["slot_width"]),
        "length_mm": float(spec["slot_length"]),
    }
    if full:
        record["slot_sweep"] = {"mode": sweep_mode, "center_offset_mm": center_offset}
    return record


def _hole_rows(spec, start_feature=1, *, omitted_bits=(), row=10, tool_guid=TOOL_A):
    x = spec["length"] / 2 - spec["inset_x"]
    y = spec["width"] / 2 - spec["inset_y"]
    depth = float(spec["thickness"])
    diameter = float(spec["hole_diameter"])
    nominal = _hole_volume(spec)
    centers = [(-x, -y), (-x, y), (x, -y), (x, y)]
    rows = []
    for offset, (cx, cy) in enumerate(centers):
        bit = offset + 1
        feature = start_feature + offset
        full = bit not in omitted_bits
        rows.append(
            {
                "feature": feature,
                "feature_key": f"feature:{feature - 1}",
                "kind": "Through hole",
                "status": "full" if full else "unresolved",
                "nominal_mm3": nominal,
                "remaining_mm3": 0.0 if full else nominal,
                "reason": None if full else "The library has no supported flat cutter geometry.",
                "tool_guid": tool_guid if full else None,
                "row": row if full else None,
                "ties": 1 if full else 0,
                "holder_available": False if full else None,
                "holder_issue": "No holder declared." if full else None,
                "center_mm": [float(cx), float(cy), depth],
                "axis": [0.0, 0.0, 1.0],
                "depth_mm": depth,
                "diameter_mm": diameter,
            }
        )
    return rows


def _report(features, *, library=LIBRARY_A, step=STEP):
    return {
        "command": "analyze",
        "length_unit": "mm",
        "volume_unit": "mm3",
        "unclassified_faces": 6,
        "scope": SCOPE,
        "sources_sha256": {"part": step, "geometry": GEOMETRY, "library": library},
        "features": features,
    }


class SlotDrawingStockTests(unittest.TestCase):
    def assert_balance(self, plan, state):
        self.assertAlmostEqual(
            plan["blank_mm3"], state["removed_mm3"] + state["remaining_stock_mm3"], places=8
        )
        self.assertAlmostEqual(
            plan["finished_mm3"], state["remaining_stock_mm3"] - state["excess_mm3"], places=8
        )

    def test_slot_only_plate_progresses_blank_to_partial_to_through(self):
        plan = drawing_stock.plan(SLOT_ONLY)
        self.assertIs(type(plan), drawing_stock.DrawingPlan)
        self.assertEqual(plan["mode"], "drawing")
        self.assertEqual(plan["kind"], "plate")
        self.assertEqual(plan["omitted"], [])
        self.assertEqual(plan["omitted_mm3"], 0.0)
        self.assertEqual(len(plan["steps"]), 1)

        step = plan["steps"][0]
        self.assertEqual(step["feature"], 1)
        self.assertEqual(step["opening_id"], "center_slot")
        self.assertEqual(step["label"], "Center slot")
        self.assertEqual(step["bit"], 0)
        self.assertEqual(step["center_mm"], [0.0, 0.0, 8.0])
        self.assertEqual((step["length_mm"], step["width_mm"], step["depth_mm"]), (52.0, 14.0, 8.0))
        self.assertNotIn("diameter_mm", step)
        expected_slot = _slot_volume(SLOT_ONLY)
        self.assertAlmostEqual(step["volume_mm3"], expected_slot)
        self.assertAlmostEqual(plan["drawn_mm3"], expected_slot)
        self.assertAlmostEqual(plan["blank_mm3"], 8 * (120 * 72 - 36 * (4 - math.pi)))
        self.assertAlmostEqual(plan["finished_mm3"], plan["blank_mm3"] - expected_slot)

        blank = drawing_stock.frame(plan, 0)
        self.assertEqual((blank["mask"], blank["active_bit"], blank["fraction"]), (0, None, 0.0))
        self.assertEqual(blank["remaining_stock_mm3"], plan["blank_mm3"])

        partial = drawing_stock.frame(plan, 0.375)
        self.assertEqual((partial["completed"], partial["mask"], partial["active_bit"]), (0, 0, 0))
        self.assertEqual((partial["fraction"], partial["active_depth_mm"]), (0.375, 3.0))
        self.assertAlmostEqual(partial["removed_mm3"], 0.375 * expected_slot)

        end = drawing_stock.frame(plan, 1)
        self.assertEqual((end["completed"], end["mask"], end["active_bit"]), (1, 1, None))
        self.assertEqual(end["excess_mm3"], 0.0)
        self.assertEqual(end["remaining_stock_mm3"], plan["finished_mm3"])
        for state in (blank, partial, end):
            self.assert_balance(plan, state)

    def test_slotted_plate_with_four_holes_orders_slot_then_mounting_holes(self):
        plan = drawing_stock.plan(SLOT_AND_HOLES)
        self.assertEqual([s["bit"] for s in plan["steps"]], [0, 1, 2, 3, 4])
        self.assertEqual([s["feature"] for s in plan["steps"]], [1, 2, 3, 4, 5])
        self.assertEqual(plan["steps"][0]["opening_id"], "center_slot")
        self.assertEqual(
            [s["center_mm"] for s in plan["steps"][1:]],
            [[-40, -20, 8], [-40, 20, 8], [40, -20, 8], [40, 20, 8]],
        )
        slot_vol = _slot_volume(SLOT_AND_HOLES)
        hole_vol = _hole_volume(SLOT_AND_HOLES)
        self.assertAlmostEqual(plan["drawn_mm3"], slot_vol + 4 * hole_vol)

        mid_slot = drawing_stock.frame(plan, 0.5)
        self.assertEqual((mid_slot["mask"], mid_slot["active_bit"], mid_slot["active_depth_mm"]), (0, 0, 4.0))
        self.assertAlmostEqual(mid_slot["removed_mm3"], 0.5 * slot_vol)

        after_slot = drawing_stock.frame(plan, 1)
        self.assertEqual((after_slot["mask"], after_slot["active_bit"]), (1, None))
        self.assertAlmostEqual(after_slot["removed_mm3"], slot_vol)

        mid_hole = drawing_stock.frame(plan, 2.25)
        self.assertEqual(
            (mid_hole["mask"], mid_hole["active_bit"], mid_hole["active_depth_mm"]), (0b11, 2, 2.0)
        )
        self.assertAlmostEqual(mid_hole["removed_mm3"], slot_vol + 1.25 * hole_vol)

        finish = drawing_stock.frame(plan, 5)
        self.assertEqual((finish["mask"], finish["active_bit"], finish["excess_mm3"]), (0b11111, None, 0.0))
        for state in (mid_slot, after_slot, mid_hole, finish):
            self.assert_balance(plan, state)

    def test_inch_slotted_plate_and_serialization_have_no_cutter_fields(self):
        inch_spec = {k: v / 25.4 if k != "kind" else v for k, v in SLOT_AND_HOLES.items()}
        plan = drawing_stock.plan(dict(inch_spec, units="in"))
        self.assertEqual(plan, drawing_stock.plan(SLOT_AND_HOLES))
        plain = json.loads(json.dumps(plan, allow_nan=False))
        self.assertTrue({"library_sha256", "step_sha256", "geometry_sha256", "covered_mm3"}.isdisjoint(plain))
        self.assertTrue(
            all(
                {"row", "tool_guid", "status", "feature_key", "slot_sweep"}.isdisjoint(step)
                for step in plain["steps"]
            )
        )

    def test_rejects_corrupted_slot_plans_and_invalid_slot_specs(self):
        plan = drawing_stock.plan(SLOT_AND_HOLES)
        for mutation in (
            lambda p: p["steps"][0].update(width_mm=36.0),
            lambda p: p["steps"][0].update(bit=5),
            lambda p: p["steps"][0].update(diameter_mm=10.0),
            lambda p: p["steps"][0].pop("width_mm"),
        ):
            damaged = deepcopy(plan)
            mutation(damaged)
            with self.assertRaises(ValueError):
                drawing_stock.frame(damaged, 0)

        for bad_spec in (
            dict(SLOT_ONLY, slot_length=14, slot_width=14),
            dict(SLOT_ONLY, slot_width=0.5),
            dict(SLOT_ONLY, slot_length=119.5),
            dict(kind="plate", length=100, width=60, thickness=8),
            dict(kind="angle", length=80, width=40, height=50, thickness=6, hole_diameter=6, inset_x=12),
        ):
            with self.subTest(bad_spec=bad_spec), self.assertRaises(ValueError):
                drawing_stock.plan(bad_spec)


class SlotStockMeshTests(unittest.TestCase):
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

    def test_blank_and_completed_slotted_meshes_match_portable_triangles(self):
        for spec, full_mask, through_count in (
            (SLOT_ONLY, 0b1, 1),
            (SLOT_AND_HOLES, 0b11111, 5),
        ):
            with self.subTest(through=through_count):
                blank_spec = dict(spec, hole_diameter=0, inset_x=0, inset_y=0, slot_length=0, slot_width=0)
                blank = stockmesh.triangles(spec, 0)
                finished = stockmesh.triangles(spec, full_mask)
                self.assertEqual(blank, portable.triangles(schema.validate(blank_spec)))
                self.assertEqual(finished, portable.triangles(schema.validate(spec)))
                v_blank = self._check_shell(blank, 0)
                v_finished = self._check_shell(finished, through_count)
                nominal_removed = (
                    schema.expected(schema.validate(blank_spec))["volume_mm3"]
                    - schema.expected(schema.validate(spec))["volume_mm3"]
                )
                self.assertAlmostEqual(v_blank - v_finished, nominal_removed, delta=nominal_removed * 0.02)

    def test_partial_slot_obround_has_true_half_circles_flat_floor_and_outward_normals(self):
        blank = stockmesh.triangles(SLOT_ONLY, 0)
        cut = stockmesh.triangles(SLOT_ONLY, 0, active_bit=0, fraction=0.375)
        through = stockmesh.triangles(SLOT_ONLY, 1)
        v_blank = self._check_shell(blank, 0)
        v_cut = self._check_shell(cut, 0)
        v_through = self._check_shell(through, 1)
        nominal_slot = _slot_volume(SLOT_ONLY)
        self.assertAlmostEqual(v_blank - v_through, nominal_slot, delta=nominal_slot * 0.01)
        self.assertAlmostEqual(v_blank - v_cut, nominal_slot * 0.375, delta=nominal_slot * 0.005)

        # Interior straight and half-circle points are cut on top, solid on floor (z=5) and bottom (z=0).
        for pt in ((0, 0), (-18, 5), (18, -5), (-25, 0), (25, 0)):
            self.assertFalse(_cap_contains(cut, 8, pt))
            self.assertTrue(_cap_contains(cut, 5, pt))
            self.assertTrue(_cap_contains(cut, 0, pt))
            self.assertFalse(_cap_contains(through, 8, pt))
            self.assertFalse(_cap_contains(through, 0, pt))
            self.assertTrue(_cap_contains(blank, 8, pt))

        # Bounding-box corner outside the R7 half-circle at x=±19 remains solid on the top face.
        for corner in ((-25, 6), (25, -6), (-25, -6), (25, 6)):
            self.assertTrue(_cap_contains(cut, 8, corner))
            self.assertTrue(_cap_contains(through, 8, corner))

        for z, sign in ((0, -1), (5, 1), (8, 1)):
            cap = _at_level(cut, z)
            self.assertTrue(cap)
            self.assertTrue(all(sign * _normal(face)[2] > 0 for face in cap))

        wall = [face for face in cut if {point[2] for point in face} == {5, 8}]
        self.assertTrue(wall)
        for face in wall:
            xy = list({(point[0], point[1]) for point in face})
            self.assertEqual(len(xy), 2)
            mx, my = ((a + b) / 2 for a, b in zip(*xy))
            nx, ny, _ = _normal(face)
            cx = min(max(mx, -19.0), 19.0)
            self.assertLess(nx * (mx - cx) + ny * my, 0)
            self.assertLessEqual(abs(7.0 - math.dist((mx, my), (cx, 0.0))), 0.025)

    def test_completed_slot_with_partial_hole_and_completed_holes_with_partial_slot(self):
        hole_cut = stockmesh.triangles(SLOT_AND_HOLES, 1 | (1 << 1), active_bit=2, fraction=0.25)
        self._check_shell(hole_cut, 2)
        self.assertFalse(_cap_contains(hole_cut, 8, (0, 0)))
        self.assertFalse(_cap_contains(hole_cut, 0, (0, 0)))
        self.assertFalse(_cap_contains(hole_cut, 8, (-40, 20)))
        self.assertTrue(_cap_contains(hole_cut, 6, (-40, 20)))
        self.assertTrue(_cap_contains(hole_cut, 0, (-40, 20)))

        slot_cut = stockmesh.triangles(SLOT_AND_HOLES, 0b11110, active_bit=0, fraction=0.5)
        self._check_shell(slot_cut, 4)
        self.assertFalse(_cap_contains(slot_cut, 8, (0, 0)))
        self.assertTrue(_cap_contains(slot_cut, 4, (0, 0)))
        self.assertTrue(_cap_contains(slot_cut, 0, (0, 0)))
        for pt in ((-40, -20), (-40, 20), (40, -20), (40, 20)):
            self.assertFalse(_cap_contains(slot_cut, 8, pt))
            self.assertFalse(_cap_contains(slot_cut, 0, pt))

    def test_minimum_clearance_slot_and_near_endpoint_fractions_are_nondegenerate(self):
        for fraction in (1e-20, 0.5, math.nextafter(1.0, 0.0)):
            with self.subTest(fraction=fraction):
                mesh = stockmesh.triangles(MIN_SLOT, 0, active_bit=0, fraction=fraction)
                self._check_shell(mesh, 0)
                levels = sorted({z for face in mesh for _, _, z in face})
                self.assertEqual(len(levels), 3)
                self.assertEqual((levels[0], levels[2]), (0, 1))
                self.assertGreater(levels[1], 0)
                self.assertLess(levels[1], 1)

    def test_rejects_disallowed_bits_on_slot_only_and_unslotted_plates(self):
        for spec, mask, bit, fraction in (
            (SLOT_ONLY, 1 << 1, None, 0),
            (SLOT_ONLY, 0, 1, 0.5),
            (SLOT_ONLY, 1, 0, 0.5),
            (SLOT_AND_HOLES, 1 << 5, None, 0),
            (SLOT_AND_HOLES, 0, 5, 0.5),
            (UNSLOTTED, 1, None, 0),
            (UNSLOTTED, 0, 0, 0.5),
        ):
            with self.subTest(mask=mask, bit=bit), self.assertRaises(ValueError):
                stockmesh.triangles(spec, mask, bit, fraction)


class SlotDisplayProjectionTests(unittest.TestCase):
    def test_lens_wire_protocol_packs_slot_states_without_moving_camera(self):
        view = camera.Camera(zoom=1.15, pan=(17, -13))
        states = (
            (None, (0, 0.0, 0, 0)),
            ((0, None, 0.0), (1, 0.0, 0, 0)),
            ((0, 0, 0.25), (1, 0.25, 1, 0)),
            ((1, 2, 0.75), (1, 0.75, 3, 1)),
            ((0b11111, None, 0.0), (1, 0.0, 0, 31)),
        )
        for w, h in SIZES:
            with self.subTest(width=w, height=h):
                baseline = view.lens(SLOT_AND_HOLES, w, h, quality=False, grid=False)
                for stock, expected in states:
                    lens = view.lens(SLOT_AND_HOLES, w, h, quality=False, grid=False, stock=stock)
                    self.assertEqual(len(lens), 40)
                    packet = struct.unpack("<40f", struct.pack("<40f", *lens))
                    self.assertEqual(tuple(packet[i] for i in _STOCK_FIELDS), expected)
                    self.assertEqual(
                        [lens[i] for i in range(40) if i not in _STOCK_FIELDS],
                        [baseline[i] for i in range(40) if i not in _STOCK_FIELDS],
                    )

    def test_top_oblique_and_silhouette_cpu_projection_for_slotted_plates(self):
        view = camera.Camera(az=-90, el=90, zoom=1.1, pan=(11, -7))
        w, h = SIZES[0]
        _, span = view.span(SLOT_AND_HOLES, w, h)
        scale = w / span

        def to_screen(x, y):
            return w / 2 + scale * x + 11, h / 2 - scale * y - 7

        # Center, half-circle interior, outside-half-circle corner, hole 1, hole 2.
        probes = [to_screen(*p) for p in ((0, 0), (-16, 0), (-17.5, 4.5), (-40, -20), (-40, 20))]
        for stock, expected in (
            ((0, None, 0.0), (True, True, True, True, True)),
            ((0, 0, 0.5), (True, True, True, True, True)),
            ((1, None, 0.0), (False, False, True, True, True)),
            ((1 | (1 << 1), 2, 0.5), (False, False, True, False, True)),
            ((0b11111, None, 0.0), (False, False, True, False, False)),
        ):
            fills = projection.project(
                SLOT_AND_HOLES, w, h, view.az, view.el, view.zoom, view.pan, stock=stock
            )
            self.assertEqual(tuple(_covers(fills, pt) for pt in probes), expected)

        # Oblique projection moves the slot floor while keeping top entry rim fixed.
        oblique = camera.Camera(az=-90, el=60, pan=(9, 11))
        _, ospan = oblique.span(SLOT_ONLY, w, h)
        oscale = w / ospan
        rx = w / 2 + 9 + oscale * 19.0

        def rim(z):
            offset_y = math.cos(math.radians(60)) * (z - 4) + math.sin(math.radians(60)) * 7
            return rx, h / 2 + 11 - oscale * offset_y

        def has_vertex(fills, pt):
            return any(math.dist(v, pt) < 1e-6 for _, face in fills for v in face)

        for fraction in (0.25, 0.75):
            fills = projection.project(
                SLOT_ONLY, w, h, oblique.az, oblique.el, oblique.zoom, oblique.pan, stock=(0, 0, fraction)
            )
            self.assertTrue(has_vertex(fills, rim(8.0)))
            self.assertTrue(has_vertex(fills, rim(8.0 * (1 - fraction))))
            self.assertFalse(has_vertex(fills, rim(8.0 * fraction)))

        # Silhouette bounds remain identical across all stock stages at both widths.
        for spec, states in (
            (SLOT_ONLY, ((0, None, 0.0), (0, 0, 0.6), (1, None, 0.0))),
            (SLOT_AND_HOLES, ((0, None, 0.0), (0, 0, 0.4), (1, 2, 0.8), (0b11111, None, 0.0))),
        ):
            for width, height in SIZES:
                for preset in ("Top", "Iso"):
                    cam = camera.Camera(*camera.ANGLES[preset])
                    design = projection.project(spec, width, height, cam.az, cam.el)
                    expected_bounds = _bounds(design)
                    for state in states:
                        fills = projection.project(spec, width, height, cam.az, cam.el, stock=state)
                        for actual, target in zip(_bounds(fills), expected_bounds):
                            self.assertAlmostEqual(actual, target, delta=0.002)

        # Nearer cap covers occluded front-facing recessed far slot wall.
        deep_slot = dict(SLOT_ONLY, thickness=16, slot_width=10)
        iso = camera.Camera(-55, 33)
        blank = projection.project(deep_slot, w, h, iso.az, iso.el, stock=(0, None, 0.0))
        cut = projection.project(deep_slot, w, h, iso.az, iso.el, stock=(0, 0, 0.8))
        target_pt, ispan = iso.span(deep_slot, w, h)
        iscale = w / ispan
        right, up, _ = iso.axes()
        solid = (11.0, -10.8, 16.0)
        delta = [a - b for a, b in zip(solid, target_pt)]
        pixel = (
            w * 0.5 + iscale * sum(a * b for a, b in zip(delta, right)),
            h * 0.5 - iscale * sum(a * b for a, b in zip(delta, up)),
        )
        cap_color = _paint_at(blank, pixel)
        self.assertIsNotNone(cap_color)
        self.assertEqual(_paint_at(cut, pixel), cap_color)


class SlotCoverageRemovalTests(unittest.TestCase):
    def assert_balance(self, plan, frame):
        self.assertAlmostEqual(
            frame["removed_mm3"] + frame["remaining_stock_mm3"], plan["blank_mm3"], places=8
        )
        self.assertAlmostEqual(
            frame["remaining_stock_mm3"] - frame["excess_mm3"], plan["finished_mm3"], places=8
        )

    def test_manual_opening_names_follow_geometry_in_both_orders(self):
        spec = dict(SLOT_AND_HOLES, corner_radius=0, hole_diameter=6, slot_length=44)
        drawn = drawing_stock.plan(spec)
        rows = [*_hole_rows(spec), _slot_row(spec, feature=5, row=15)]
        checked = removal.plan(spec, _report(rows), step_sha256=STEP, library_sha256=LIBRARY_A)
        self.assertEqual([step["bit"] for step in drawn["steps"]], [0, 1, 2, 3, 4])
        self.assertEqual([step["bit"] for step in checked["steps"]], [1, 2, 3, 4, 0])

        checked_by_id = {step["opening_id"]: step for step in checked["steps"]}
        for step in drawn["steps"]:
            counterpart = checked_by_id[step["opening_id"]]
            self.assertNotEqual(step["feature"], counterpart["feature"])
            self.assertEqual(step["center_mm"], counterpart["center_mm"])
            drawn_title, size = revisions.stock_opening_text(step, drawn=True)
            checked_title, details = revisions.stock_opening_text(counterpart, drawn=False)
            self.assertEqual(drawn_title, checked_title)
            self.assertEqual(details, f"{size}    ·    Cutter row {counterpart['row']}")

        bore, slot = drawn["steps"][-1], checked["steps"][-1]
        self.assertEqual(bore["feature"], slot["feature"])
        self.assertEqual(
            revisions.stock_opening_text(bore, drawn=True),
            ("Mounting hole +X +Y", "Ø6 mm"),
        )
        self.assertEqual(
            revisions.stock_opening_text(slot, drawn=False),
            ("Center slot", "44 × 10 mm slot    ·    Cutter row 15"),
        )
        self.assertEqual(drawing_stock.frame(drawn, 0.5)["active_bit"], 0)
        self.assertEqual(removal.frame(checked, 4.5)["active_bit"], 0)
        self.assertEqual(drawing_stock.frame(drawn, 5)["mask"], removal.frame(checked, 5)["mask"])

    def test_manual_opening_identity_never_fills_an_omission_or_falls_back_to_order(self):
        spec = dict(SLOT_AND_HOLES, corner_radius=0, hole_diameter=6, slot_length=44)
        rows = [*_hole_rows(spec, omitted_bits=(1,)), _slot_row(spec, feature=5, status="unresolved")]
        report = _report(rows)
        checked = removal.plan(spec, report, step_sha256=STEP, library_sha256=LIBRARY_A)
        self.assertEqual(
            [step["opening_id"] for step in checked["omitted"]], ["mount_neg_x_neg_y", "center_slot"]
        )

        first = checked["steps"][0]
        self.assertEqual(first["feature"], 2)
        self.assertEqual(
            revisions.stock_opening_text(first, drawn=False),
            ("Mounting hole −X +Y", "Ø6 mm    ·    Cutter row 10"),
        )
        self.assertEqual(removal.frame(checked, 0.5)["active_bit"], 2)

        # Duplicating a same-size witness would silently swap identity if position were used.
        rows[1]["center_mm"] = rows[0]["center_mm"]
        with self.assertRaises(ValueError):
            removal.plan(spec, report, step_sha256=STEP, library_sha256=LIBRARY_A)

    def test_matched_slot_full_and_omitted_preserve_n48_order_and_library_swap(self):
        holes_a = _hole_rows(SLOT_AND_HOLES, start_feature=1, omitted_bits=(3,), row=10, tool_guid=TOOL_A)
        slot_a = _slot_row(
            SLOT_AND_HOLES, feature=5, status="full", sweep_mode="straight", row=4, tool_guid=TOOL_A
        )
        report_a = _report([*holes_a, slot_a], library=LIBRARY_A)

        holes_b = _hole_rows(SLOT_AND_HOLES, start_feature=1, omitted_bits=(), row=12, tool_guid=TOOL_B)
        slot_b = _slot_row(SLOT_AND_HOLES, feature=5, status="unresolved")
        report_b = _report([*holes_b, slot_b], library=LIBRARY_B)

        plan_a = removal.plan(SLOT_AND_HOLES, report_a, step_sha256=STEP, library_sha256=LIBRARY_A)
        self.assertEqual(
            [(s["feature"], s["bit"]) for s in plan_a["steps"]], [(1, 1), (2, 2), (4, 4), (5, 0)]
        )
        self.assertEqual([(s["feature"], s["bit"]) for s in plan_a["omitted"]], [(3, 3)])
        self.assertEqual(plan_a["steps"][-1]["slot_sweep"], {"mode": "straight", "center_offset_mm": 0.0})
        mid_slot = removal.frame(plan_a, 3.5)
        self.assertEqual(
            (mid_slot["mask"], mid_slot["active_bit"], mid_slot["active_depth_mm"]), (0b10110, 0, 4.0)
        )
        end_a = removal.frame(plan_a, 4)
        self.assertEqual(end_a["mask"], 0b10111)
        self.assertAlmostEqual(end_a["excess_mm3"], _hole_volume(SLOT_AND_HOLES))
        self.assert_balance(plan_a, mid_slot)
        self.assert_balance(plan_a, end_a)

        plan_b = removal.plan(SLOT_AND_HOLES, report_b, step_sha256=STEP, library_sha256=LIBRARY_B)
        self.assertEqual(
            [(s["feature"], s["bit"]) for s in plan_b["steps"]], [(1, 1), (2, 2), (3, 3), (4, 4)]
        )
        self.assertEqual([(s["feature"], s["bit"]) for s in plan_b["omitted"]], [(5, 0)])
        self.assertEqual((plan_b["omitted"][0]["length_mm"], plan_b["omitted"][0]["width_mm"]), (36.0, 10.0))
        end_b = removal.frame(plan_b, 4)
        self.assertEqual(end_b["mask"], 0b11110)
        self.assertAlmostEqual(end_b["excess_mm3"], _slot_volume(SLOT_AND_HOLES))
        self.assert_balance(plan_b, end_b)

        # Verified bidirectional A/B swap stays consistent with both removal plans.
        pair = coverage_delta.compare(report_a, report_b, step_sha256=STEP)
        swapped = coverage_delta.swap(
            report_a,
            report_b,
            step_sha256=STEP,
            left_library_sha256=LIBRARY_A,
            right_library_sha256=LIBRARY_B,
            pair=pair,
        )
        self.assertEqual(swapped["left_library_sha256"], LIBRARY_B)
        self.assertEqual(swapped["right_library_sha256"], LIBRARY_A)
        self.assertEqual(
            removal.plan(
                SLOT_AND_HOLES,
                report_b,
                step_sha256=STEP,
                library_sha256=swapped["left_library_sha256"],
            ),
            plan_b,
        )

    def test_slot_only_offset_full_and_unresolved_omitted(self):
        full_report = _report(
            [_slot_row(SLOT_ONLY, sweep_mode="offset", center_offset=0.5, row=7, tool_guid=TOOL_B)],
            library=LIBRARY_B,
        )
        plan = removal.plan(SLOT_ONLY, full_report, step_sha256=STEP, library_sha256=LIBRARY_B)
        self.assertEqual(len(plan["steps"]), 1)
        self.assertEqual(plan["steps"][0]["bit"], 0)
        self.assertEqual(plan["steps"][0]["slot_sweep"], {"mode": "offset", "center_offset_mm": 0.5})
        self.assertEqual(removal.frame(plan, 1)["mask"], 1)

        omitted_report = _report([_slot_row(SLOT_ONLY, status="unresolved")], library=LIBRARY_A)
        omitted_plan = removal.plan(SLOT_ONLY, omitted_report, step_sha256=STEP, library_sha256=LIBRARY_A)
        self.assertEqual(omitted_plan["steps"], [])
        self.assertEqual(len(omitted_plan["omitted"]), 1)
        zero = removal.frame(omitted_plan, 0)
        self.assertEqual((zero["mask"], zero["active_bit"]), (0, None))
        self.assertAlmostEqual(zero["excess_mm3"], _slot_volume(SLOT_ONLY))
        with self.assertRaises(ValueError):
            removal.frame(omitted_plan, 0.1)

    def test_out_of_range_offset_cannot_become_a_full_stock_step(self):
        spec = dict(SLOT_AND_HOLES, slot_length=44)
        slot = _slot_row(spec, sweep_mode="offset", center_offset=2.5)
        result = _report([slot, *_hole_rows(spec, start_feature=2)], library=LIBRARY_A)
        plan = removal.plan(spec, result, step_sha256=STEP, library_sha256=LIBRARY_A)
        state = removal.frame(plan, 1)
        self.assertEqual((state["mask"], state["active_bit"]), (1, None))
        self.assertAlmostEqual(state["removed_mm3"], _slot_volume(spec))

        # A claimed 4 mm offset implies a 2 mm disk in a 10 mm wide slot.
        altered = deepcopy(result)
        altered["features"][0]["slot_sweep"]["center_offset_mm"] = 4.0
        with self.assertRaises(ValueError):
            removal.plan(spec, altered, step_sha256=STEP, library_sha256=LIBRARY_A)

    def test_removal_fails_closed_on_mismatched_or_unrecognized_slot_reports(self):
        base = _report([_slot_row(SLOT_ONLY)], library=LIBRARY_A)
        mutations = (
            {"center_mm": [1.0, 0.0, 8.0]},
            {"center_mm": [0.0, 0.0, 0.0], "axis": [0.0, 0.0, -1.0]},
            {"width_mm": 12.0},
            {"length_mm": 50.0},
            {"depth_mm": 7.0},
            {"nominal_mm3": _slot_volume(SLOT_ONLY) + 0.5},
            {"kind": "Blind slot"},
        )
        for fields in mutations:
            altered = deepcopy(base)
            altered["features"][0].update(fields)
            if fields.get("kind") == "Blind slot":
                altered["features"][0].pop("slot_sweep", None)
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                removal.plan(SLOT_ONLY, altered, step_sha256=STEP, library_sha256=LIBRARY_A)

        # Unsupported slot row cannot align.
        unsupported = _report([_slot_row(SLOT_ONLY, status="unresolved")], library=LIBRARY_A)
        row = unsupported["features"][0]
        for key in ("center_mm", "axis", "depth_mm", "width_mm", "length_mm"):
            del row[key]
        row.update(status="unsupported", nominal_mm3=None, remaining_mm3=None)
        with self.assertRaises(ValueError):
            removal.plan(SLOT_ONLY, unsupported, step_sha256=STEP, library_sha256=LIBRARY_A)

        # Pocket row cannot align even with matching bounding box and volume.
        pocket = _report([_slot_row(SLOT_ONLY, status="unresolved")], library=LIBRARY_A)
        pocket["features"][0].update(kind="Pocket", radius_mm=7.0, pocket_residual=None)
        with self.assertRaises(ValueError):
            removal.plan(SLOT_ONLY, pocket, step_sha256=STEP, library_sha256=LIBRARY_A)

        # Round hole with same volume cannot substitute for a slot.
        eq_diameter = math.sqrt(4 * _slot_volume(SLOT_ONLY) / (math.pi * 8))
        fake_hole = {
            "feature": 1,
            "feature_key": "feature:0",
            "kind": "Through hole",
            "status": "full",
            "nominal_mm3": _slot_volume(SLOT_ONLY),
            "remaining_mm3": 0.0,
            "reason": None,
            "tool_guid": TOOL_A,
            "row": 4,
            "ties": 1,
            "holder_available": False,
            "holder_issue": "No holder declared.",
            "center_mm": [0.0, 0.0, 8.0],
            "axis": [0.0, 0.0, 1.0],
            "depth_mm": 8.0,
            "diameter_mm": eq_diameter,
        }
        with self.assertRaises(ValueError):
            removal.plan(SLOT_ONLY, _report([fake_hole]), step_sha256=STEP, library_sha256=LIBRARY_A)

        # Tampered slot bit in frame() fails closed.
        valid_plan = removal.plan(SLOT_ONLY, base, step_sha256=STEP, library_sha256=LIBRARY_A)
        tampered = deepcopy(valid_plan)
        tampered["steps"][0]["bit"] = 2
        with self.assertRaises(ValueError):
            removal.frame(tampered, 0)


if __name__ == "__main__":
    unittest.main()

"""Check the pure local design grammar and exact pattern placement."""

import json
import math
import unittest

import design_plan


def document(*features):
    return {"format": "qcam.design/1", "units": "mm", "features": list(features)}


def circle(**changes):
    return dict(op="pad", shape="circle", x=0, y=0, diameter=20, z=0, depth=8) | changes


def rectangle(**changes):
    return (
        dict(op="pad", shape="rectangle", x=0, y=0, width=30, height=20, radius=0, angle=0, z=0, depth=8)
        | changes
    )


def slot(**changes):
    return dict(op="through", shape="slot", x=0, y=0, length=14, width=4, angle=0) | changes


def polygon(points, **changes):
    return dict(op="through", shape="polygon", points=points) | changes


class DesignPlanTests(unittest.TestCase):
    def test_individual_bounds_follow_rotations_and_placements(self):
        boxes = design_plan.instance_boxes
        self.assertEqual(boxes(rectangle(angle=90, radius=3)), ((-10, -15, 10, 15),))
        self.assertEqual(
            boxes(slot(x=15, pattern=dict(kind="radial", count=4))),
            ((8, -2, 22, 2), (-2, 8, 2, 22), (-22, -2, -8, 2), (-2, -22, 2, -8)),
        )
        self.assertEqual(
            boxes(
                polygon([[0, 0], [5, 0], [0, 2]], pattern=dict(kind="grid", rows=2, columns=1, dx=0, dy=13))
            ),
            ((0, 0, 5, 2), (0, 13, 5, 15)),
        )
        self.assertEqual(boxes(circle(x=4, y=8, diameter=6)), ((1, 5, 7, 11),))
        lo, bottom, hi, top = boxes(rectangle(angle=45, radius=2))[0]
        for extent in (-lo, -bottom, hi, top):
            self.assertAlmostEqual(extent, 21 / math.sqrt(2) + 2)
        with self.assertRaises(ValueError):
            boxes(rectangle(x=500))

    def test_canonical_round_trip_and_copying(self):
        plan = document(
            rectangle(angle=-90, radius=2),
            circle(op="pocket", z=8, depth=1),
            polygon([[4, 2], [4, 0], [0, 0], [0, 2]]),
        )
        normalized = design_plan.validate(plan)
        self.assertEqual(normalized["features"][0]["angle"], 270.0)
        self.assertEqual(normalized["features"][2]["points"], [[4, 2], [0, 2], [0, 0], [4, 0]])
        self.assertIsInstance(normalized["features"][0]["width"], float)
        encoded = design_plan.dumps(plan)
        self.assertIsInstance(encoded, bytes)
        self.assertTrue(encoded.endswith(b"\n"))
        self.assertEqual(design_plan.loads(encoded.decode()), normalized)
        self.assertEqual(design_plan.dumps(design_plan.loads(encoded.decode())), encoded)
        reversed_keys = dict(reversed(tuple(plan.items())))
        reversed_keys["features"] = [dict(reversed(tuple(feature.items()))) for feature in plan["features"]]
        self.assertEqual(design_plan.dumps(reversed_keys), encoded)
        normalized["features"][2]["points"][0][0] = 99
        self.assertEqual(plan["features"][2]["points"][0], [4, 2])

    def test_radial_features_rotate_about_global_origin(self):
        seed = slot(x=20, y=-10, angle=15, pattern={"kind": "radial", "count": 4})
        items = design_plan.instances(seed)
        self.assertIsInstance(items, tuple)
        self.assertEqual(
            [(item["x"], item["y"]) for item in items], [(20, -10), (10, 20), (-20, 10), (-10, -20)]
        )
        self.assertEqual([item["angle"] for item in items], [15, 105, 195, 285])
        self.assertTrue(all(item["op"] == "through" and "pattern" not in item for item in items))
        self.assertTrue(all(item["length"] == 14 and item["width"] == 4 for item in items))
        p = polygon([[1, 2], [3, 2], [3, 4]], pattern={"kind": "radial", "count": 4})
        self.assertEqual(design_plan.instances(p)[1]["points"], [[-2, 1], [-2, 3], [-4, 3]])

    def test_grid_uses_row_major_order_and_preserves_profile_orientation(self):
        grid = {"kind": "grid", "columns": 2, "rows": 2, "dx": -4, "dy": 10}
        feature = rectangle(x=20, y=10, angle=37, pattern=grid)
        rows = design_plan.instances(feature)
        self.assertEqual([(row["x"], row["y"]) for row in rows], [(20, 10), (16, 10), (20, 20), (16, 20)])
        self.assertTrue(all(row["angle"] == 37 and row["z"] == 0 and row["depth"] == 8 for row in rows))
        pattern = polygon([[0, 0], [2, 0], [2, 2]], pattern=grid)
        items = design_plan.instances(pattern)
        items[0]["points"][0][0] = 99
        self.assertEqual(pattern["points"][0][0], 0)
        self.assertEqual(items[1]["points"][0], [-4, 0])
        self.assertEqual(items[2]["points"][0], [0, 10])

    def test_checks_the_actual_placed_profile_extents(self):
        # A rotated thin shape may fit even when the unrotated width does not.
        design_plan.validate(document(rectangle(x=493, width=16, height=4, angle=90)))
        design_plan.validate(document(rectangle(x=497.5, width=4, height=4, radius=2, angle=45)))
        design_plan.validate(document(circle(), slot(x=496, length=20, width=4, angle=90)))
        for invalid in (
            rectangle(x=493, width=16, height=4),
            rectangle(x=497.5, width=4, height=4, angle=45),
            circle(x=496, diameter=4, pattern={"kind": "grid", "columns": 2, "rows": 1, "dx": 5, "dy": 0}),
            circle(x=400, y=400, diameter=10, pattern={"kind": "radial", "count": 8}),
        ):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, "within ±500"):
                design_plan.validate(document(invalid))
        with self.assertRaisesRegex(ValueError, "within ±500"):
            design_plan.instances(slot(x=496, length=20, width=4))
        with self.assertRaisesRegex(ValueError, "within ±500"):
            design_plan.instances(circle(z=495, depth=5.001))
        with self.assertRaisesRegex(ValueError, "within ±500"):
            design_plan.instances(circle(op="pocket", z=-499, depth=1.001))
        design_plan.instances(circle(z=495, depth=5))
        design_plan.instances(circle(op="pocket", z=-499, depth=1))

    def test_rejects_extra_missing_and_dimensionally_inappropriate_fields(self):
        bad = [
            dict(circle(), spindle="untrusted"),
            circle(diameter=True),
            circle(diameter=float("nan")),
            circle(depth=float("inf")),
            circle(depth=0.099),
            circle(x=500.000001),
            circle(angle=0),
            circle(pattern=None),
            rectangle(radius=0.05),
            rectangle(radius=11),
            rectangle(width=10, height=15, radius=4.99),
            slot(length=3, width=4),
            slot(length=4.01, width=4),
            slot(depth=8),
            slot(z=0),
            slot(angle=float("inf")),
            {key: value for key, value in rectangle().items() if key != "angle"},
            {key: value for key, value in circle().items() if key != "z"},
        ]
        for feature in bad:
            with self.subTest(feature=feature), self.assertRaisesRegex(ValueError, "Feature 2"):
                design_plan.validate(document(circle(), feature))
        for bad_root in (
            document(),
            dict(document(circle()), units="in"),
            dict(document(circle()), format="qcam.design/2"),
            dict(document(circle()), filepath="private"),
            document(circle(z=0.1)),
            document(circle(op="pocket", z=0)),
            document(slot()),
        ):
            with self.subTest(bad_root=bad_root), self.assertRaises(ValueError):
                design_plan.validate(bad_root)

    def test_full_rounds_and_equal_slots_are_admitted(self):
        features = design_plan.validate(
            document(
                rectangle(width=10, height=10, radius=5),
                rectangle(width=10, height=20, radius=5),
                slot(length=4, width=4),
            )
        )["features"]
        self.assertEqual(features[0]["radius"], 5.0)
        self.assertEqual(features[1]["radius"], 5.0)
        self.assertEqual(features[2]["length"], features[2]["width"])
        self.assertEqual(design_plan.instances(rectangle(angle=1440 + 37))[0]["angle"], 37.0)
        self.assertEqual(design_plan.instances(rectangle(angle=10**32 + 1))[0]["angle"], (10**32 + 1) % 360)

    def test_polygon_validation_refuses_repeated_vertices_and_nonadjacent_contact(self):
        invalids = (
            [[0, 0], [4, 0], [4, 4], [0, 0]],
            [[0, 0], [4, 4], [0, 4], [4, 0]],
            [[0, 0], [4, 0], [4, 4], [2, 0], [0, 4]],
            [[0, 0], [2, 0], [4, 0], [4, 4], [0, 4]],
            [[0, 0], [0.05, 0], [0, 4]],
            [[0, 0], [0, True], [3, 4]],
            [[0, 0], [0, 3]],
            [[0, 0]] * 65,
        )
        for points in invalids:
            with self.subTest(points=points), self.assertRaises(ValueError):
                design_plan.instances(polygon(points))
        concave = [[-4, -4], [4, -4], [4, 4], [0, 1], [-4, 4]]
        self.assertEqual(design_plan.instances(polygon(concave))[0]["points"], concave)

    def test_feature_and_pattern_limits(self):
        for pattern in (
            {"kind": "radial", "count": True},
            {"kind": "radial", "count": 33},
            {"kind": "radial", "count": 5, "origin": [1, 2]},
            {"kind": "grid", "columns": 6, "rows": 6, "dx": 10, "dy": 10},
            {"kind": "grid", "columns": 2, "rows": 1, "dx": 0, "dy": 0},
            {"kind": "grid", "columns": 1, "rows": 3, "dx": 0, "dy": 0.099},
            {"kind": "grid", "columns": 1.0, "rows": 2, "dx": 0, "dy": 10},
        ):
            with self.subTest(pattern=pattern), self.assertRaises(ValueError):
                design_plan.instances(circle(x=30, pattern=pattern))
        plan = document(*(circle() for _ in range(32)))
        self.assertEqual(len(design_plan.validate(plan)["features"]), 32)
        plan["features"].append(circle())
        with self.assertRaisesRegex(ValueError, "1 to 32 features"):
            design_plan.validate(plan)
        full = circle(x=35, pattern={"kind": "radial", "count": 32})
        self.assertEqual(len(design_plan.instances(full)), 32)
        design_plan.validate(document(full, full, full))
        with self.assertRaisesRegex(ValueError, "at most 96"):
            design_plan.validate(document(full, full, full, circle()))

    def test_json_rejects_duplicate_keys_nonfinite_numbers_and_unsupported_input_types(self):
        base = design_plan.dumps(document(circle())).decode()
        strings = (
            base.replace('"diameter": 20.0', '"diameter": 20.0, "diameter": 21.0'),
            base.replace('"diameter": 20.0', '"diameter": NaN'),
            base.replace('"diameter": 20.0', '"diameter": 1e1000'),
            base.replace('"diameter": 20.0', '"diameter": ' + "9" * 400),
            "[" * 2_000,
            " " * (design_plan.MAX_TEXT + 1),
            base.encode(),
            json.dumps([document(circle())]),
        )
        for text in strings:
            with self.subTest(text_length=len(text)), self.assertRaises(ValueError):
                design_plan.loads(text)

    def test_largest_valid_polygon_inventory_can_round_trip(self):
        vertices = [[math.sin(i * math.tau / 64) * 7, math.cos(i * math.tau / 64) * 7] for i in range(64)]
        raw = document(
            dict(polygon(vertices), op="pad", z=0, depth=8),
            *(polygon(vertices) for _ in range(31)),
        )
        encoded = design_plan.dumps(raw)
        self.assertLessEqual(len(encoded), design_plan.MAX_TEXT)
        self.assertEqual(design_plan.dumps(design_plan.loads(encoded.decode())), encoded)


if __name__ == "__main__":
    unittest.main()

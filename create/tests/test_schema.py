"""Contract and analytic regression tests for normalized model dimensions."""

import json
import math
import unittest

import schema


class SchemaTests(unittest.TestCase):
    def test_inch_input_normalizes_dimensions_and_preserves_counts(self) -> None:
        source = dict(
            kind="flange",
            units="in",
            diameter=4,
            thickness=0.25,
            bore_diameter=1.5,
            bolt_circle=3,
            bolt_count=5,
            hole_diameter=0.125,
        )
        serialized = json.dumps(source).encode("utf-8")
        model = schema.parse(serialized)
        self.assertEqual(
            model,
            dict(
                kind="flange",
                diameter=101.6,
                thickness=6.35,
                bore_diameter=38.1,
                bolt_circle=76.2,
                bolt_count=5,
                hole_diameter=3.175,
            ),
        )
        self.assertIs(type(model["bolt_count"]), int)
        self.assertTrue(
            all(type(model[name]) is float for name in source.keys() - {"kind", "units", "bolt_count"})
        )
        self.assertEqual(schema.validate(source), model)
        self.assertEqual(source, json.loads(serialized))
        self.assertIsNot(model, source)

    def test_defaults_and_minimum_blank_envelopes(self) -> None:
        cases = (
            (
                dict(kind="plate", length=1, width=1, thickness=1),
                ["corner_radius", "hole_diameter", "inset_x", "inset_y", "slot_length", "slot_width"],
            ),
            (
                dict(kind="flange", diameter=1, thickness=1),
                ["bore_diameter", "bolt_circle", "bolt_count", "hole_diameter"],
            ),
            (dict(kind="angle", length=1, width=2, height=2, thickness=1), ["hole_diameter", "inset_x"]),
        )
        for payload, optional in cases:
            with self.subTest(kind=payload["kind"]):
                model = schema.validate(payload)
                self.assertEqual(set(model), payload.keys() | set(optional))
                self.assertTrue(all(model[field] == 0 for field in optional))
                self.assertNotIn("units", model)
                self.assertEqual(payload["thickness"], model["thickness"])

    def test_request_byte_limit_and_malformed_json(self) -> None:
        minimal = b'{"kind":"flange","diameter":10,"thickness":1}'
        self.assertEqual(schema.parse(minimal.ljust(8192))["diameter"], 10)
        malformed = (
            b"",
            minimal.ljust(8193),
            b"\xff",
            minimal + b"{}",
            b"null",
            b"[]",
            b'{"kind":"flange","diameter":10,"thickness":1,"thickness":2}',
            b'{"kind":"flange","diameter":1e999,"thickness":1}',
            b'{"kind":"flange","diameter":NaN,"thickness":1}',
            b"[" * 1500 + b"null" + b"]" * 1500,
        )
        for raw in malformed:
            with self.subTest(length=len(raw), prefix=raw[:24]):
                with self.assertRaises(schema.Invalid):
                    schema.parse(raw)

    def test_untrusted_and_non_numeric_fields_are_refused_without_echo(self) -> None:
        baseline = dict(kind="flange", diameter=10, thickness=2)
        sentinel = "private-probe-value"
        cases = (
            dict(kind=sentinel),
            dict(units=sentinel),
            dict(path=sentinel),
            dict(code=sentinel),
            dict(length=10),
            dict(thickness="2"),
            dict(thickness=True),
            dict(bore_diameter=-1),
            dict(thickness=float("inf")),
            dict(diameter=float("nan")),
            dict(diameter=float("-inf")),
            dict(diameter={"value": 10}),
            dict(diameter=None),
            dict(bolt_count=3.0),
            dict(bolt_count=True),
            dict(thickness=0.9999),
        )
        for changes in cases:
            with self.subTest(changes=changes):
                with self.assertRaises(schema.Invalid) as error:
                    schema.validate(dict(baseline, **changes))
                self.assertNotIn(sentinel, str(error.exception))
        with self.assertRaises(schema.Invalid):
            schema.validate({"kind": "flange", "thickness": 1})

    def test_normalized_envelope_limit_applies_after_inch_conversion(self) -> None:
        model = {"kind": "flange", "diameter": 500, "thickness": 1}
        self.assertEqual(schema.validate(model)["diameter"], 500)
        inches = dict(model, units="in", diameter=500 / 25.4, thickness=1 / 25.4)
        self.assertEqual(schema.validate(inches), schema.validate(model))
        for payload in (dict(model, diameter=500.000001), dict(inches, diameter=19.686)):
            with self.subTest(payload=payload):
                with self.assertRaises(schema.Invalid):
                    schema.validate(payload)

    def test_plate_corner_slot_and_mounting_clearances(self) -> None:
        rounded = dict(kind="plate", length=21, width=11, thickness=1, corner_radius=5)
        slots = dict(kind="plate", length=2.5, width=2, thickness=1, slot_length=1.5, slot_width=1)
        close_holes = dict(
            kind="plate", length=3.5, width=3.5, thickness=1, hole_diameter=1, inset_x=1, inset_y=1
        )
        together = dict(
            kind="plate",
            length=26,
            width=13,
            thickness=1,
            hole_diameter=4,
            inset_x=2.5,
            inset_y=2.5,
            slot_length=24,
            slot_width=3,
        )
        for payload in (rounded, slots, close_holes, together):
            with self.subTest(payload=payload):
                self.assertEqual(schema.validate(payload)["kind"], "plate")
        invalid = (
            dict(rounded, corner_radius=5.01),
            dict(rounded, corner_radius=0.49),
            dict(slots, slot_length=1.49),
            dict(slots, slot_length=1.51),
            dict(slots, slot_width=0),
            dict(slots, slot_width=0.99),
            dict(close_holes, length=3.49),
            dict(close_holes, inset_y=0),
            dict(close_holes, hole_diameter=0),
            dict(together, inset_x=2.49),
            dict(together, slot_width=3.002),
        )
        for payload in invalid:
            with self.subTest(payload=payload):
                with self.assertRaises(schema.Invalid):
                    schema.validate(payload)

    def test_flange_radial_ligaments_and_neighbor_chord(self) -> None:
        narrow = dict(
            kind="flange",
            diameter=40,
            thickness=1,
            bore_diameter=36,
            bolt_circle=38,
            bolt_count=16,
            hole_diameter=1,
        )
        adjacent = dict(
            kind="flange",
            diameter=20,
            thickness=1,
            bolt_circle=8,
            bolt_count=3,
            hole_diameter=8 * math.sin(math.pi / 3) - 0.5,
        )
        self.assertEqual(schema.validate(narrow)["bolt_count"], 16)
        self.assertEqual(schema.validate(adjacent)["bolt_count"], 3)
        invalid = (
            dict(narrow, bore_diameter=36.001),
            dict(narrow, diameter=39.999),
            dict(narrow, bolt_count=2),
            dict(narrow, bolt_count=17),
            dict(narrow, bolt_count=0),
            dict(narrow, bolt_circle=0),
            dict(narrow, hole_diameter=0),
            dict(adjacent, hole_diameter=adjacent["hole_diameter"] + 0.001),
        )
        for payload in invalid:
            with self.subTest(payload=payload):
                with self.assertRaises(schema.Invalid):
                    schema.validate(payload)

    def test_angle_through_clearances_for_both_legs(self) -> None:
        narrow = dict(kind="angle", length=3.5, width=4, height=4, thickness=2, hole_diameter=1, inset_x=1)
        self.assertEqual(schema.validate(narrow)["hole_diameter"], 1)
        invalid = (
            dict(narrow, width=3.99),
            dict(narrow, height=3.99),
            dict(narrow, length=3.49),
            dict(narrow, inset_x=0.99),
            dict(narrow, hole_diameter=0),
            dict(narrow, inset_x=0),
            dict(narrow, hole_diameter=0, inset_x=0, width=2.99),
        )
        for payload in invalid:
            with self.subTest(payload=payload):
                with self.assertRaises(schema.Invalid):
                    schema.validate(payload)

    def test_analytic_bounds_and_material_volume(self) -> None:
        cases = (
            (
                dict(kind="plate", length=12, width=10, thickness=2, corner_radius=2),
                [-6, -5, 0, 6, 5, 2],
                2 * (120 - 16 + 4 * math.pi),
            ),
            (
                dict(
                    kind="plate",
                    length=26,
                    width=13,
                    thickness=1,
                    hole_diameter=4,
                    inset_x=2.5,
                    inset_y=2.5,
                    slot_length=24,
                    slot_width=3,
                ),
                [-13, -6.5, 0, 13, 6.5, 1],
                26 * 13 - 4 * math.pi * 2**2 - 21 * 3 - math.pi * 1.5**2,
            ),
            (
                dict(
                    kind="flange",
                    diameter=18,
                    thickness=2,
                    bore_diameter=6,
                    bolt_circle=12,
                    bolt_count=3,
                    hole_diameter=2,
                ),
                [-9, -9, 0, 9, 9, 2],
                2 * math.pi * (9**2 - 3**2 - 3),
            ),
            (
                dict(kind="angle", length=3.5, width=4, height=4, thickness=2, hole_diameter=1, inset_x=1),
                [-1.75, 0, 0, 1.75, 4, 4],
                42 - 2 * math.pi,
            ),
        )
        for payload, bounds, volume in cases:
            with self.subTest(kind=payload["kind"], bounds=bounds):
                measured = schema.expected(schema.validate(payload))
                self.assertEqual(measured["bounds_mm"], bounds)
                self.assertAlmostEqual(measured["volume_mm3"], volume, places=10)

    def test_advertised_schema_excludes_execution_and_extra_arguments(self) -> None:
        contract = schema.input_schema()
        self.assertIs(contract["additionalProperties"], False)
        self.assertEqual(contract["properties"]["kind"]["enum"], ["plate", "flange", "angle"])
        self.assertEqual(contract["properties"]["units"]["enum"], ["mm", "in"])
        self.assertEqual(contract["properties"]["bolt_count"]["type"], "integer")
        self.assertTrue({"path", "code", "destination"}.isdisjoint(contract["properties"]))


if __name__ == "__main__":
    unittest.main()

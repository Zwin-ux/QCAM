"""Exercise combined LOCAL edits and measurements without writing a model."""

from contextlib import ExitStack
import math
from pathlib import Path
import unittest
from unittest.mock import patch

import schema
from studio import language, measure, worker


class CompoundMeasurementTests(unittest.TestCase):
    def setUp(self):
        self.plate = language.parse("Build P08")
        self.flange = language.parse(
            "Make a flange Ø120 mm, 8 mm thick, with a Ø48 mm bore and 8 holes Ø6 mm on a Ø94 mm bolt circle."
        )
        mocks = ExitStack()
        self.addCleanup(mocks.close)
        self.generate = mocks.enter_context(
            patch.object(worker.project, "generate", return_value=(Path("mock-part"), {}))
        )
        mocks.enter_context(
            patch.object(
                worker.project,
                "summary",
                return_value=dict(
                    size_mm="fixture",
                    through_features=0,
                    nominal_volume_mm3=0,
                    step_reopened=False,
                    stl_closed=True,
                    files=(),
                ),
            )
        )
        mocks.enter_context(
            patch.object(worker.transport, "call", side_effect=AssertionError("LOCAL contacted a client"))
        )

    def accepted(self, prompt, prior, **changes):
        self.generate.reset_mock()
        result = worker.result("local", prompt, prior)
        expected = dict(prior, **changes)
        self.assertEqual(result["spec"], expected)
        self.generate.assert_called_once_with(expected)
        return result

    def refused(self, prompt, prior):
        self.generate.reset_mock()
        with self.assertRaisesRegex(schema.Invalid, "No revision was added"):
            worker.result("local", prompt, prior)
        self.generate.assert_not_called()

    def span(self, prompt, result):
        spec = result["spec"]
        question = measure.drawable_question(prompt, spec, combined_reply=result["reply"])
        self.assertIsNotNone(question)
        return measure.model_span(question, spec)

    def test_missing_bore_pin_cannot_be_retargeted_to_a_mounting_hole(self):
        command = "Set the slot length to 66 mm, would a 4 mm pin fit the "
        for target in ("center bore", "bore"):
            with self.subTest(target=target):
                self.refused(command + target + "?", self.plate)
        mounted = self.accepted(command + "mounting hole?", self.plate, slot_length=66)
        self.assertIn("4.5 mm mounting hole has 0.25 mm nominal radial clearance", mounted["reply"])
        bored = self.accepted(
            "Set the bore to 50 mm, would a 1 inch pin fit the center bore?", self.flange, bore_diameter=50
        )
        self.assertIn("25.4 mm", bored["reply"])
        self.assertIn("50 mm center bore has 12.3 mm nominal radial clearance", bored["reply"])

    def test_plate_web_axis_agrees_with_the_new_geometry_and_overlay(self):
        command = "Set the X inset to 18 mm, what is the web between the mounting holes"
        for axis, gap in (("X", 126 - 2 * 18 - 4.5), ("Y", 70 - 2 * 14 - 4.5)):
            with self.subTest(axis=axis):
                prompt = f"{command} along {axis}?"
                result = self.accepted(prompt, self.plate, inset_x=18)
                self.assertIn(f"along {axis} is {gap} mm", result["reply"])
                tag, a, b = self.span(prompt, result)
                self.assertEqual(tag, f"Hole gap {axis}")
                self.assertAlmostEqual(math.dist(a, b), gap)
                coordinate = 0 if axis == "X" else 1
                self.assertAlmostEqual(abs(a[coordinate] - b[coordinate]), gap)
        general = self.accepted(command + "?", self.plate, inset_x=18)
        self.assertIn("minimum web between mounting holes is 37.5 mm", general["reply"])
        for axis in ("X and Y", "Z"):
            with self.subTest(axis=axis):
                self.refused(f"{command} along {axis}?", self.plate)

    def test_slot_to_mounting_hole_rim_stays_on_that_opening(self):
        command = "Set the slot length to 66 mm, what is the gap from the slot to "
        prompt = command + "the rim of a mounting hole?"
        result = self.accepted(prompt, self.plate, slot_length=66)
        center = (126 / 2 - 12, 70 / 2 - 14)
        cap = ((66 - 15) / 2, 0)
        expected = math.dist(center, cap) - (15 + 4.5) / 2
        self.assertIn(f"to a mounting hole is {expected:.6f} mm", result["reply"])
        tag, a, b = self.span(prompt, result)
        self.assertEqual(tag, "Slot to hole")
        self.assertAlmostEqual(math.dist(a, b), expected)
        outline = self.accepted(command + "the outer edge?", self.plate, slot_length=66)
        self.assertIn("outer outline is 27.5 mm", outline["reply"])

    def test_unsupported_opposite_bolt_spacing_does_not_substitute_adjacent(self):
        self.refused("Use 12 holes, how far apart are the opposite bolt holes?", self.flange)
        adjacent = self.accepted(
            "Use 12 holes, how far apart are adjacent bolt holes?", self.flange, bolt_count=12
        )
        self.assertIn(f"{94 * math.sin(math.pi / 12):.5f} mm center to center", adjacent["reply"])

    def test_competing_edit_in_measurement_cannot_generate_a_partial_revision(self):
        for prompt in (
            "Set the pitch circle to 92 mm, then tell me the minimum web between adjacent bolt holes "
            "and double the bolt count.",
            "Use 12 holes, what is the web between adjacent bolt holes with their diameter halved?",
            "Use 12 holes, what is the web between adjacent bolt holes with the bore removed?",
        ):
            with self.subTest(prompt=prompt):
                self.refused(prompt, self.flange)

    def test_a_revision_cannot_turn_a_broken_span_into_a_web(self):
        prompt = "Set the slot length to 110 mm, what is the web between the mounting holes along Y?"
        self.refused(prompt, self.plate)
        result = self.accepted(prompt.replace("web", "spacing"), self.plate, slot_length=110)
        self.assertIn("42 mm in Y", result["reply"])
        self.assertEqual(self.span(prompt.replace("web", "spacing"), result)[0], "Centers Y")
        self.refused("Use 3 holes, what is the minimum wall between adjacent holes?", self.flange)

    def test_shop_units_and_slot_wall_language(self):
        command = "Set the slot length to 66 mm, what is the minimum wall from the slot to a mounting hole"
        for unit in ("in", "inch", "inches"):
            with self.subTest(unit=unit):
                inquiry = f"{command} in {unit}?"
                result = self.accepted(inquiry, self.plate, slot_length=66)
                self.assertIn("23.284073 mm (0.916696 in)", result["reply"])
                self.assertEqual(self.span(inquiry, result)[0], "Slot to hole")
        for unit in ("in³", "in^3", "in3", "mm²", "meters", "mil"):
            with self.subTest(unit=unit):
                self.refused(f"{command} in {unit}?", self.plate)
        for unit in ("in³", "in^3", "in3"):
            with self.subTest(unit=unit):
                check = f"Make it 10 mm thick, what is the volume in {unit}?"
                self.assertIn(" in³)", self.accepted(check, self.flange, thickness=10)["reply"])

    def test_explicit_units_must_match_supported_dimension(self):
        command = "Use 12 holes, what is the web between adjacent bolt holes in "
        for unit in ("cubic inches", "cm", "square millimeters", "mm²"):
            with self.subTest(unit=unit):
                self.refused(command + unit + "?", self.flange)
        length = self.accepted(command + "inches?", self.flange, bolt_count=12)
        self.assertIn(f"({(94 * math.sin(math.pi / 12) - 6) / 25.4:.6f} in)", length["reply"])
        self.refused("Make it 10 mm thick, what is the volume in square millimeters?", self.flange)
        volume = self.accepted(
            "Make it 10 mm thick, what is the volume in cubic inches?", self.flange, thickness=10
        )
        expected = (60**2 - 24**2 - 8 * 3**2) * math.pi * 10
        self.assertIn(f"({expected / 25.4**3:.6f} in³)", volume["reply"])

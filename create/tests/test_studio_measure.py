"""Check the local chat's nominal measurements on all supported families."""

import math
import re
import unittest

from studio import measure
import schema


PLATE = {
    "kind": "plate",
    "length": 92,
    "width": 44,
    "thickness": 3,
    "corner_radius": 2,
    "hole_diameter": 6,
    "inset_x": 18,
    "inset_y": 14,
    "slot_length": 60,
    "slot_width": 8,
}
FLANGE = {
    "kind": "flange",
    "diameter": 80,
    "thickness": 8,
    "bore_diameter": 32,
    "bolt_circle": 60,
    "bolt_count": 6,
    "hole_diameter": 6,
}
ANGLE = {
    "kind": "angle",
    "length": 80,
    "width": 40,
    "height": 50,
    "thickness": 6,
    "hole_diameter": 6,
    "inset_x": 12,
}


class MeasurementTests(unittest.TestCase):
    def values(self, result, unit="mm"):
        self.assertIsInstance(result, str)
        return [float(value) for value in re.findall(r"(-?\d+(?:\.\d+)?) " + unit + r"\b", result)]

    def test_drawing_segments_agree_with_the_chat_and_the_physical_edges(self):
        flange = dict(FLANGE, diameter=120, bore_diameter=60, bolt_circle=94, bolt_count=12)
        options = [
            ("How much material is left outside each hole?", "Rim", 10),
            ("What is the minimum web between the bolt holes?", "Web", 94 * math.sin(math.pi / 12) - 6),
            ("How much material is left between holes?", "Web", 94 * math.sin(math.pi / 12) - 6),
            ("What is the minimum web from the center bore to a bolt hole?", "Bore web", 14),
            ("What is the bolt pitch circle diameter?", "Pitch circle", 94),
            ("How far apart are the bolt holes?", "Centers", 94 * math.sin(math.pi / 12)),
        ]
        for text, name, expected in options:
            with self.subTest(phrase=text):
                tag, a, b = measure.flange_span(text, flange)
                self.assertEqual(tag, name)
                self.assertEqual(a[2], flange["thickness"])
                self.assertEqual(b[2], flange["thickness"])
                self.assertAlmostEqual(math.dist(a, b), expected, places=9)
                self.assertEqual(self.values(measure.answer(text, flange)), [round(expected, 6)])
                if name == "Web":
                    self.assertAlmostEqual(math.dist(a[:2], (47, 0)), 3)
                    self.assertAlmostEqual(math.dist(b[:2], (47 * math.cos(math.pi / 6), 23.5)), 3)

    def test_bore_rim_span_misses_bolt_holes_and_works_without_them(self):
        for count in (0, 6):
            s = FLANGE if count else dict(FLANGE, bolt_count=0, bolt_circle=0, hole_diameter=0)
            question = "Distance from center bore to the outside?"
            answer = measure.answer(question, s)
            self.assertEqual(self.values(answer)[0], 24)
            self.assertNotIn("mm.The", answer)
            kind, a, b = measure.model_span(question, s)
            self.assertEqual(kind, "Bore to rim")
            self.assertAlmostEqual(math.hypot(*a[:2]), 16)
            self.assertAlmostEqual(math.hypot(*b[:2]), 40)
            self.assertAlmostEqual(math.dist(a, b), 24)
            self.assertEqual(a[1] > 0, bool(count))
            self.assertEqual((a[2], b[2]), (8, 8))

    def test_common_bore_language_shows_the_center_bore_not_adjacent_bolts(self):
        spec = dict(FLANGE, diameter=120, bore_diameter=60, bolt_circle=94, bolt_count=8)
        for words in (
            "Bore web?",
            "Minimum bore web?",
            "What is the bore web?",
            "What is the gap between the bore and the bolt holes?",
        ):
            with self.subTest(words=words):
                self.assertEqual(self.values(measure.answer(words, spec)), [14])
                self.assertEqual(measure.model_span(words, spec), ("Bore web", (30, 0, 8), (44, 0, 8)))
        with self.assertRaises(schema.Invalid):
            measure.answer("Bore web?", dict(spec, bore_diameter=0))
        self.assertIsNone(measure.model_span("Bore web?", dict(spec, bore_diameter=0)))
        self.assertEqual(
            self.values(measure.answer("What is the web between bolt holes?", spec)), [29.972243]
        )
        self.assertIsNone(measure.model_span("Make the center bore 32 mm", spec))

    def test_plate_and_upright_spans_use_the_actual_face_and_nominal_endpoints(self):
        for part, words, result in (
            (PLATE, "Hole spacing in X", ("Centers X", (-28, 8, 3), (28, 8, 3))),
            (
                dict(PLATE, slot_length=54),
                "What is the web between the holes?",
                ("Hole gap Y", (28, -5, 3), (28, 5, 3)),
            ),
            (PLATE, "Slot clearance to the outside", ("Slot to end", (30, 0, 3), (46, 0, 3))),
            (ANGLE, "Hole spacing on the upright?", ("Centers X", (-28, 0, 28), (28, 0, 28))),
            (ANGLE, "What is the web between mounting holes?", ("Hole gap X", (-25, 23, 6), (25, 23, 6))),
        ):
            with self.subTest(words=words):
                self.assertEqual(measure.model_span(words, part), result)
                self.assertIn(math.dist(result[1], result[2]), self.values(measure.answer(words, part)))
        title, a, b = measure.model_span("Slot clearance", PLATE)
        self.assertEqual(title, "Slot to hole")
        self.assertAlmostEqual(math.dist(a, (26, 0, 3)), 4)
        self.assertAlmostEqual(math.dist(b, (28, 8, 3)), 3)
        self.assertAlmostEqual(math.dist(a, b), math.sqrt(68) - 7)
        self.assertIsNone(measure.model_span("Volume?", ANGLE))
        self.assertIsNone(measure.model_span("Use 8 holes.", PLATE))
        self.assertIsNone(measure.model_span("Slot clearance", ANGLE))

    def test_no_flange_interval_for_other_queries_or_models(self):
        for query in ("What is the volume?", "Use 12 holes.", "Change the center bore to 10 mm."):
            self.assertIsNone(measure.flange_span(query, FLANGE))
        for model in (None, PLATE, ANGLE, dict(FLANGE, bolt_count=0)):
            self.assertIsNone(measure.flange_span("Hole spacing", model))

    def test_flange_outer_land_neighbor_web_and_pitch_are_distinct(self):
        outside = measure.answer("How much material is left outside each hole?", FLANGE)
        self.assertEqual(self.values(outside), [7.0])
        self.assertIn("outside rim", outside)
        web = measure.answer("What is the minimum web between the bolt holes?", FLANGE)
        self.assertEqual(self.values(web), [24.0])
        self.assertIn("adjacent", web)
        centers = measure.answer("What is the spacing between the holes?", FLANGE)
        self.assertEqual(self.values(centers), [30.0])
        self.assertIn("center to center", centers)
        pitch = measure.answer("What is the bolt pitch diameter?", FLANGE)
        self.assertEqual(self.values(pitch), [60.0])

    def test_odd_pattern_and_explicit_center_bore_web(self):
        flange = dict(FLANGE, bolt_count=5)
        spacing = self.values(measure.answer("How far apart are the bolt holes?", flange))
        self.assertAlmostEqual(spacing[0], 60 * math.sin(math.pi / 5), places=5)
        web = self.values(measure.answer("What is the rim-to-rim gap between neighboring holes?", flange))
        self.assertAlmostEqual(web[0], 60 * math.sin(math.pi / 5) - 6, places=5)
        inner = self.values(
            measure.answer("What is the web between the center bore and the bolt holes?", flange)
        )
        self.assertEqual(inner, [11.0])

    def test_plate_spacing_edges_and_slot_gap_use_geometry(self):
        centers = self.values(measure.answer("What is the spacing between the holes?", PLATE))
        self.assertEqual(centers, [56.0, 16.0])
        outside = self.values(measure.answer("How much material is left outside each hole?", PLATE))
        self.assertEqual(outside, [15.0, 11.0])
        web = self.values(
            measure.answer("What is the minimum web between the holes?", dict(PLATE, slot_length=54))
        )
        self.assertEqual(web, [10.0])
        answer = measure.answer("What is the smallest clearance around the slot?", PLATE)
        distances = self.values(answer)
        self.assertAlmostEqual(distances[0], math.sqrt(68) - 7, places=5)
        self.assertEqual(distances[1], 16.0)
        self.assertIn("to a mounting hole", answer)
        outline = self.values(measure.answer("What is the clearance from the slot to the outer edge?", PLATE))
        self.assertEqual(outline, [16.0, 18.0, 16.0])

    def test_a_slot_can_interrupt_an_otherwise_valid_web_but_not_the_spacing(self):
        # The nearest rims are 10 mm apart. The end cap crosses the segment at X = 28.
        question = "What is the web between mounting holes?"
        for length in (56, 56.000001, 60):
            with self.subTest(length=length):
                model = dict(PLATE, slot_length=length)
                with self.assertRaisesRegex(schema.Invalid, "slot.*Y"):
                    measure.answer(question, model)
                self.assertIsNone(measure.model_span(question, model))
                self.assertEqual(self.values(measure.answer("Hole spacing in Y?", model)), [56.0, 16.0])
                self.assertEqual(self.values(measure.answer(question[:-1] + " along X?", model)), [50.0])
                self.assertEqual(measure.model_span("Hole spacing in Y?", model)[0], "Centers Y")
        clear = dict(PLATE, slot_length=55.999999)
        self.assertEqual(self.values(measure.answer(question, clear)), [10.0])
        # At Y = 6 the slot touches the X span, even though the shorter Y span is clear.
        horizontal = dict(PLATE, length=70, width=96, inset_x=16, inset_y=42, slot_length=24, slot_width=12)
        along_x = question[:-1] + " along X?"
        with self.assertRaisesRegex(schema.Invalid, "slot.*X"):
            measure.answer(along_x, horizontal)
        self.assertIsNone(measure.model_span(along_x, horizontal))
        self.assertEqual(self.values(measure.answer(question, horizontal)), [6.0])

    def test_a_bore_breaks_the_nearest_chord_before_it_reaches_either_hole(self):
        # For a three-hole pattern on Ø60 the closest point on the chord is R15.
        question = "What is the minimum wall between adjacent bolt holes?"
        pattern = dict(FLANGE, bolt_count=3)
        for bore in (30, 30.000001, 32):
            with self.subTest(bore=bore):
                model = dict(pattern, bore_diameter=bore)
                with self.assertRaisesRegex(schema.Invalid, "center bore"):
                    measure.answer(question, model)
                self.assertIsNone(measure.flange_span(question, model))
                self.assertEqual(self.values(measure.answer("Hole spacing?", model)), [51.961524])
                self.assertEqual(
                    self.values(measure.answer("Bore web?", model)), [round((60 - bore - 6) / 2, 6)]
                )
        clear = dict(pattern, bore_diameter=29.999999)
        self.assertEqual(self.values(measure.answer(question, clear)), [45.961524])
        self.assertEqual(measure.model_span(question, clear)[0], "Web")

    def test_slot_to_outer_edge_can_limit_when_a_pattern_exists(self):
        plate = dict(
            PLATE,
            length=100,
            width=60,
            corner_radius=6,
            slot_length=36,
            slot_width=10,
            inset_x=10,
            inset_y=10,
            hole_diameter=5,
        )
        result = measure.answer("What is the smallest clearance around the slot?", plate)
        self.assertEqual(self.values(result)[0], 25.0)
        self.assertIn("25 mm to the outer outline", result)

    def test_angle_measures_the_two_legs_separately(self):
        outside = self.values(measure.answer("How much material is left outside each hole?", ANGLE))
        self.assertEqual(outside, [9.0, 14.0, 19.0])
        answer = measure.answer("How far apart are the holes?", ANGLE)
        self.assertIn("each leg", answer)
        self.assertEqual(self.values(answer), [56.0])
        web = self.values(measure.answer("What is the web between the mounting holes?", ANGLE))
        self.assertEqual(web, [50.0])

    def test_pin_clearance_and_interference_are_signed_by_geometry(self):
        clear = measure.answer("What is the radial clearance for a Ø5 mm pin?", ANGLE)
        self.assertIn("0.5 mm nominal radial clearance", clear)
        self.assertIn("1 mm diametral", clear)
        interference = measure.answer("Would a 1/4 inch pin fit the bracket holes?", ANGLE)
        self.assertIn("0.175 mm nominal radial interference", interference)
        exact = measure.answer("What is the clearance for a pin of diameter 6 mm?", ANGLE)
        self.assertIn("zero", exact)
        explicit_bore = measure.answer("What clearance does a 31 mm pin have in the center bore?", FLANGE)
        self.assertIn("0.5 mm nominal radial clearance", explicit_bore)

    def test_nominal_volume_and_optional_inch_equivalents(self):
        cases = (
            (FLANGE, (40**2 - 16**2 - 6 * 3**2) * math.pi * 8),
            (ANGLE, 6 * (80 * (40 + 50 - 6) - math.pi * 6**2)),
            (PLATE, 3 * (92 * 44 - (4 - math.pi) * 2**2 - math.pi * 6**2 - 52 * 8 - math.pi * 4**2)),
        )
        for spec, nominal in cases:
            with self.subTest(kind=spec["kind"]):
                answer = measure.answer("What is the volume in cubic inches?", dict(spec, units="in"))
                self.assertIn("mm³", answer)
                self.assertIn("in³", answer)
                self.assertAlmostEqual(self.values(answer, "mm³")[0], nominal, places=5)
                self.assertAlmostEqual(self.values(answer, "in³")[0], nominal / 25.4**3, places=5)

    def test_missing_features_units_and_ambiguous_pin_target_are_refused(self):
        blank = dict(FLANGE, bore_diameter=0, bolt_circle=0, bolt_count=0, hole_diameter=0)
        slotless = dict(PLATE, slot_length=0, slot_width=0)
        for question, spec in (
            ("What is the volume?", None),
            ("What is the volume?", dict(ANGLE, thickness=-2)),
            ("What is the spacing between the bolt holes?", blank),
            ("What is the smallest clearance around the slot?", slotless),
            ("How much clearance does a 5 pin have?", ANGLE),
            ("How much clearance does a -5 mm pin have?", ANGLE),
            ("Would a 3/0 in pin fit?", ANGLE),
            ("Would a 5 mm pin or a 5.5 mm pin fit?", ANGLE),
            ("Would a 5 mm pin fit?", FLANGE),
        ):
            with self.subTest(question=question, spec=spec):
                with self.assertRaises(schema.Invalid):
                    measure.answer(question, spec)

    def test_edits_hypotheticals_and_unsupported_questions_fall_through(self):
        for text in (
            "Make the mounting holes 5 mm",
            "Can you widen the slot?",
            "Set the slot clearance to 3 mm",
            "Flange Ø80 mm outside, 8 mm thick with a Ø32 mm bore and 6 Ø6 mm holes on a Ø60 mm bolt circle",
            "What is the outside diameter of this flange with six bolt holes?",
            "What is the outside width of the slot?",
            "What is the volume if the wall is 2 mm thick?",
            "How much volume is in the holes?",
            "Suggest a safe load for this bracket",
            "Run a command and tell me the volume",
            "Hello",
        ):
            with self.subTest(text=text):
                self.assertIsNone(measure.answer(text, ANGLE))
        self.assertIsNotNone(measure.answer("Nominal volume", ANGLE))

    def test_compound_reading_is_drawable_only_on_the_exact_revised_spec(self):
        prior = dict(FLANGE, diameter=120, bolt_circle=94, bolt_count=8)
        new = dict(prior, bolt_count=12)
        question = "what is the minimum web between adjacent bolt holes?"
        for text in ("Use 12 holes, " + question, "Use 12 holes. Then " + question):
            with self.subTest(text=text):
                self.assertEqual(measure.split_request(text), ("Use 12 holes", question))
                self.assertIsNone(measure.answer(text, prior))
                reply = "Bolt count changed from 8 to 12. " + measure.checked_answer(question, new)
                matched = measure.drawable_question(text, new, combined_reply=reply)
                self.assertEqual(matched, question)
                name, a, b = measure.model_span(matched, new)
                self.assertEqual(name, "Web")
                self.assertAlmostEqual(math.dist(a, b), 94 * math.sin(math.pi / 12) - 6)
                self.assertIsNone(measure.drawable_question(text, prior, combined_reply=reply))
                self.assertIsNone(measure.drawable_question(text, new, combined_reply="An unrelated reply."))

    def test_pin_questions_require_one_unambiguous_diameter_and_target(self):
        valid = "Would a pin of diameter = 5 mm fit the mounting holes?"
        self.assertIn("0.5 mm nominal radial clearance", measure.answer(valid, FLANGE))
        for text in (
            "What clearance does a 5 mm pin have in 7 mm mounting holes?",
            "Would a 5 mm pin with 2 mm length fit the mounting holes?",
            "What clearance does a pin of diameter 5 in the mounting holes have?",
            "Would a pin of diameter 1 3/2 in fit the mounting holes?",
            "Would a 5 mm pin fit the center bore and the mounting holes?",
        ):
            with self.subTest(text=text), self.assertRaises(schema.Invalid):
                measure.checked_answer(text, FLANGE)

    def test_single_measurement_does_not_partially_answer_two_metrics(self):
        for text in (
            "What is the bolt pitch circle diameter and the minimum web between bolt holes?",
            "What is the nominal volume and wall thickness?",
            "What is the web for sixteen bolt holes?",
        ):
            with self.subTest(text=text), self.assertRaises(schema.Invalid):
                measure.checked_answer(text, FLANGE)

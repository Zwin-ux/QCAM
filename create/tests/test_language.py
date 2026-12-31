"""Check local requests against the same dimensions used by the CAD engine."""

import json
import unittest

import library
import schema
from studio import language


FLANGE_PROMPT = (
    "Make a flange Ø120 mm, 8 mm thick, with a Ø48 mm bore and 8 holes Ø6 mm on a Ø94 mm bolt circle."
)
PLATE_PROMPT = "Make a 120 × 72 × 8 mm plate with R6 corners and a 52 × 14 mm slot."
FLANGE = {
    "kind": "flange",
    "diameter": 120,
    "thickness": 8,
    "bore_diameter": 48,
    "bolt_count": 8,
    "hole_diameter": 6,
    "bolt_circle": 94,
}
PLATE = {
    "kind": "plate",
    "length": 120,
    "width": 72,
    "thickness": 8,
    "corner_radius": 6,
    "slot_length": 52,
    "slot_width": 14,
}


def expected(spec):
    return dict(schema.validate(spec), units="mm")


class LanguageTests(unittest.TestCase):
    def test_part_file_matches_every_example_and_rejects_partial_or_ambiguous_data(self):
        for record in library.examples():
            spec = expected(record["spec"])
            self.assertEqual(language.part_file(json.dumps(spec).encode()), spec)
        part = expected(PLATE)
        raw = json.dumps(part)
        for invalid in (
            json.dumps(dict(PLATE, units="mm")),
            json.dumps(dict(part, units="in")),
            json.dumps(dict(part, slot_length=501)),
            json.dumps(dict(part, path="model.step")),
            json.dumps(dict(part, provider="external")),
            json.dumps({k: v for k, v in part.items() if k != "units"}),
            raw[:-1] + ', "width": 50}',
            raw + " " * 8192,
            b"\xff",
            "Build P08.",
            "[]",
        ):
            with self.subTest(invalid=str(invalid)[:50]), self.assertRaises(schema.Invalid):
                language.part_file(invalid)

    def assert_invalid(self, text, prior=None):
        with self.assertRaises(schema.Invalid) as result:
            language.parse(text, prior)
        message = str(result.exception)
        self.assertTrue(message.strip())
        self.assertNotIn("\n", message)
        self.assertNotIn("hidden-marker", message)
        self.assertLessEqual(len(message), 125)

    def test_every_canonical_library_request(self):
        records = library.examples()
        self.assertEqual(len(records), 100)
        for record in records:
            with self.subTest(example=record["id"]):
                prompt = library.model_prompt(record["spec"])
                self.assertTrue(prompt.startswith("In Create, build "))
                self.assertEqual(language.parse(prompt), expected(record["spec"]))
                beta = prompt.replace("In Create, build ", "Use QCAM Create. Create ", 1)
                self.assertEqual(language.parse(beta), expected(record["spec"]))

    def test_example_ids_and_wrapped_copyable_prompt(self):
        for phrase, code in (
            ("Build F07", "F07"),
            ("Make P08.", "P08"),
            ("Please create example a17", "A17"),
        ):
            with self.subTest(phrase=phrase):
                spec = library.find(code)["example"]["spec"]
                parsed = language.parse(phrase)
                self.assertEqual(parsed, expected(spec))
                wrapped = library.model_prompt(spec).replace(". ", ".\n")
                self.assertEqual(language.parse(wrapped), parsed)
        self.assert_invalid("Build P99")
        self.assert_invalid("Build F07 and P08")
        self.assert_invalid(library.model_prompt(spec) + " Make a second part.")

    def test_new_dimensions_for_all_three_families(self):
        self.assertEqual(language.parse(FLANGE_PROMPT), expected(FLANGE))
        self.assertEqual(language.parse(PLATE_PROMPT), expected(PLATE))
        bracket = {"kind": "angle", "length": 80, "width": 40, "height": 50, "thickness": 6}
        self.assertEqual(language.parse("Make an 80 x 40 x 50 mm L-bracket, 6 mm thick."), expected(bracket))
        text = "Make an L-bracket 80 x 40 x 50 mm, 6 mm thick with two Ø6 mm holes per leg inset 12 mm on X."
        self.assertEqual(language.parse(text), expected(dict(bracket, hole_diameter=6, inset_x=12)))

    def test_complete_optional_plate_and_flange_patterns(self):
        plate = (
            "Build a rectangular plate 120 × 72 mm, 8 mm thick with R6 corners, "
            "four Ø5 mm through holes inset 10 mm on X and 12 mm on Y, and a centered 52 × 14 mm slot."
        )
        self.assertEqual(
            language.parse(plate), expected(dict(PLATE, hole_diameter=5, inset_x=10, inset_y=12))
        )
        flange = (
            "Create a Ø120 mm flange, 8 mm thick with no bore and 8 evenly spaced Ø6 mm holes "
            "on a Ø94 mm bolt circle starting at +X."
        )
        self.assertEqual(language.parse(flange), expected(dict(FLANGE, bore_diameter=0)))

    def test_structured_inputs_require_a_family_and_unit(self):
        spec = {"kind": "plate", "units": "in", "length": 4, "width": 3, "thickness": 0.25}
        phrases = (
            json.dumps(spec),
            "plate units=in length=4 width=3 thickness=.25",
            "Make a Plate length = 4, width = 3, thickness = .25, units = inches.",
            "kind=plate units=in length=4 width=3 thickness=0.25",
            "Make a 4 x 3 x .25 in plate with square corners.",
        )
        for phrase in phrases:
            with self.subTest(phrase=phrase):
                self.assertEqual(language.parse(phrase), expected(spec))
        self.assert_invalid("length=4 width=3 thickness=.25 units=in")
        self.assert_invalid("plate length=4 width=3 thickness=.25")
        self.assert_invalid(json.dumps({k: v for k, v in spec.items() if k != "units"}))

    def test_followups_change_only_requested_dimensions(self):
        original_flange = language.parse(FLANGE_PROMPT)
        original_plate = language.parse(PLATE_PROMPT)
        edits = (
            ("Make the bore 52 mm.", original_flange, "bore_diameter", 52),
            ("Use 12 holes.", original_flange, "bolt_count", 12),
            ("Set the bolt count to 10.", original_flange, "bolt_count", 10),
            ("Set the slot length to 68 mm.", original_plate, "slot_length", 68),
            ("Make it 10 mm thick.", original_plate, "thickness", 10),
        )
        for text, prior, key, value in edits:
            with self.subTest(edit=text):
                before = dict(prior)
                after = language.parse(text, prior)
                self.assertEqual(after, dict(before, **{key: value}))
                self.assertEqual(prior, before)
                self.assertIsNot(after, prior)

    def test_demo_flange_edits_keep_the_latest_bore_and_all_other_dimensions(self):
        flange = language.parse(FLANGE_PROMPT)
        bored = language.parse("Make the bore 60 mm.", flange)
        final = language.parse("Use 12 holes.", bored)
        self.assertEqual(flange, expected(FLANGE))
        self.assertEqual(bored, expected(dict(FLANGE, bore_diameter=60)))
        self.assertEqual(final, expected(dict(FLANGE, bore_diameter=60, bolt_count=12)))

    def test_edit_aliases_and_diameter_notation(self):
        flange_phrases = (
            "Set the bore to Ø60 mm.",
            "Please make the bore ⌀60 mm.",
            "Make the bore 60 mm in diameter.",
        )
        for phrase in flange_phrases:
            with self.subTest(phrase=phrase):
                self.assertEqual(language.parse(phrase, FLANGE), expected(dict(FLANGE, bore_diameter=60)))
        self.assertEqual(
            language.parse("Set the corner radius to R7 mm.", PLATE), expected(dict(PLATE, corner_radius=7))
        )
        plate = language.parse("Build P08")
        x_adjusted = language.parse("Set the X inset to 9 mm.", plate)
        self.assertEqual(x_adjusted, dict(plate, inset_x=9))
        y_adjusted = language.parse("Set the Y inset to 9 mm.", x_adjusted)
        self.assertEqual(y_adjusted, dict(plate, inset_x=9, inset_y=9))
        self.assertEqual(language.parse("Set the inset x to 9 mm.", plate), x_adjusted)
        self.assertEqual(language.parse("Set the inset y to 9 mm.", x_adjusted), y_adjusted)

    def test_explicit_fractional_inch_and_metric_followups(self):
        for phrase, thickness in (
            ("Make it 3/8 inch thick.", 9.525),
            ('Set it to 1/2" thick.', 12.7),
            ("Set the thickness to 21/2 mm.", 10.5),
        ):
            with self.subTest(phrase=phrase):
                self.assertEqual(language.parse(phrase, FLANGE), expected(dict(FLANGE, thickness=thickness)))
        for phrase in ("Make the bore 2.25″.", "Set the bore to Ø2 1/4 inches in diameter."):
            with self.subTest(phrase=phrase):
                self.assertEqual(language.parse(phrase, FLANGE), expected(dict(FLANGE, bore_diameter=57.15)))
        self.assert_invalid("Make it 3/8 thick.", FLANGE)
        self.assert_invalid("Make it 3/0 inch thick.", FLANGE)
        self.assert_invalid("Make it 1 3/2 in thick.", FLANGE)
        self.assert_invalid("Make the bore 2 in diameter.", FLANGE)

    def test_inch_edit_converts_only_the_new_values(self):
        old = {"kind": "plate", "units": "in", "length": 4, "width": 3, "thickness": 0.25}
        self.assertEqual(language.parse("Make it .5 inches thick.", old), expected(dict(old, thickness=0.5)))
        request = "set slot_length=2 slot_width=.5 units=in"
        self.assertEqual(language.parse(request, old), expected(dict(old, slot_length=2, slot_width=0.5)))

    def test_stock_sets_the_unit_and_accepts_common_layout_terms(self):
        expected_flange = expected(FLANGE)
        self.assertEqual(
            language.parse(
                "Make a flange 120 mm OD, 8 mm thick with a Ø48 bore and 8 Ø6 holes on a 94 mm PCD."
            ),
            expected_flange,
        )
        self.assertEqual(
            language.parse(
                "Make a 120 mm diameter flange, 8 mm thick with a Ø48 bore and 8 Ø6 holes on a 94 pitch circle."
            ),
            expected_flange,
        )
        self.assertEqual(
            language.parse('Make a 4 × 3 × 1/4" plate with a 2 × 1/2" slot.'),
            expected(
                {
                    "kind": "plate",
                    "units": "in",
                    "length": 4,
                    "width": 3,
                    "thickness": 0.25,
                    "slot_length": 2,
                    "slot_width": 0.5,
                }
            ),
        )
        self.assert_invalid("Make a 100 × 70 × 8 plate with a 30 × 10 mm slot.")
        self.assert_invalid("Make a 4 × 3 × 1/4 in plate with a 30 × 10 mm slot.")

    def test_unsupported_or_extra_text_is_never_partially_parsed(self):
        for text in (
            "Make a plate",
            "Make a 120 × 72 × 8 plate",
            "Make it bigger.",
            PLATE_PROMPT + " Save it to hidden-marker.",
            "Make a 120 × 72 × 8 mm plate with a blind 52 × 14 mm slot.",
            "Make a 120 × 72 × 8 mm plate with a 52 × 14 mm slot along Y.",
            "Make a 120 × 72 × 8 mm plate with four Ø5 mm holes.",
            "Make a 120 × 72 × 8 mm plate with a 2 × .5 in slot.",
            "Make a 120 × 72 × 8 mm plate with R6 corners and R7 corners.",
            "Make a 120 × 72 × 8 mm plate with R6 corners,",
            "plate units=mm length=120 width=72 thickness=8 length=130",
            "plate units=mm length=120 width=72 thickness=8 output=hidden-marker",
            '{"kind":"plate","units":"mm","length":120,"length":130,"width":72,"thickness":8}',
            "",
            None,
            "x" * 8193,
        ):
            with self.subTest(text=text):
                self.assert_invalid(text)

    def test_invalid_geometry_and_followups_request_correction(self):
        self.assert_invalid("Make a 120 × 72 × 8 mm plate with a 52 × 72 mm slot.")
        self.assert_invalid("Make a flange Ø120 mm, 8 mm thick, with a Ø48 mm bore and 8 holes.")
        self.assert_invalid("Make it 10 mm thick.")
        self.assert_invalid("Set the slot length to 68.", PLATE)
        self.assert_invalid("Set the slot length to 68 mm, then move it.", PLATE)
        self.assert_invalid("Set the slot length to 68 mm.", FLANGE)
        self.assert_invalid("Use 12 holes.", PLATE)
        self.assert_invalid("Use 12.5 holes.", FLANGE)
        self.assert_invalid("Set the bolt count to 12 mm.", FLANGE)
        self.assert_invalid("Make the bore 124 mm.", FLANGE)
        self.assert_invalid("Make a set thickness=10 units=mm", FLANGE)
        self.assert_invalid("Please build set thickness=10 units=mm", FLANGE)
        self.assert_invalid("Make the bore Ø60 mm and use 12 holes.", FLANGE)
        self.assert_invalid("Set the slot width to Ø10 mm.", PLATE)
        self.assert_invalid("Make it R10 mm thick.", PLATE)
        self.assert_invalid("Set the bore to R30 mm.", FLANGE)
        self.assert_invalid("What is the nominal volume?", FLANGE)

    def test_common_engineering_aliases_for_single_field_edits(self):
        flange = expected(FLANGE)
        for phrase, key, value in (
            ("Set center bore to 64 mm.", "bore_diameter", 64),
            ("Make the central bore diameter Ø56 mm.", "bore_diameter", 56),
            ("Change the PCD to 90 mm.", "bolt_circle", 90),
            ("Set pitch circle diameter to 92 mm.", "bolt_circle", 92),
            ("Set the OD to 130 mm.", "diameter", 130),
            ("Change outside diameter to 128 mm.", "diameter", 128),
            ("Set bolt hole diameter to 8 mm.", "hole_diameter", 8),
            ("Make the bolt holes Ø7 mm.", "hole_diameter", 7),
            ("Set holes on circle to 12.", "bolt_count", 12),
            ("Change the hole count to 6.", "bolt_count", 6),
        ):
            with self.subTest(phrase=phrase):
                self.assertEqual(language.parse(phrase, flange), expected(dict(FLANGE, **{key: value})))
        bracket = {
            "kind": "angle",
            "length": 80,
            "width": 40,
            "height": 50,
            "thickness": 6,
            "hole_diameter": 6,
            "inset_x": 12,
        }
        self.assertEqual(
            language.parse("Make the mounting holes 5 mm", bracket),
            expected(dict(bracket, hole_diameter=5)),
        )
        self.assertEqual(
            language.parse("Set outer corner radius to R8 mm.", PLATE),
            expected(dict(PLATE, corner_radius=8)),
        )
        self.assert_invalid("Set the bolt holes to 8.", flange)
        self.assert_invalid("Set the mounting holes to 5.", bracket)

    def test_atomic_removal_of_optional_features(self):
        bored_plate = dict(PLATE, hole_diameter=5, inset_x=10, inset_y=12)
        bracket = {
            "kind": "angle",
            "length": 80,
            "width": 40,
            "height": 50,
            "thickness": 6,
            "hole_diameter": 6,
            "inset_x": 12,
        }
        for phrase, prior, changes in (
            ("Remove the center bore.", FLANGE, {"bore_diameter": 0}),
            ("Omit the bore.", FLANGE, {"bore_diameter": 0}),
            ("Remove the bolt holes.", FLANGE, {"bolt_count": 0, "bolt_circle": 0, "hole_diameter": 0}),
            ("Remove the bolt pattern.", FLANGE, {"bolt_count": 0, "bolt_circle": 0, "hole_diameter": 0}),
            ("Use 0 holes.", FLANGE, {"bolt_count": 0, "bolt_circle": 0, "hole_diameter": 0}),
            ("Use no bolt holes.", FLANGE, {"bolt_count": 0, "bolt_circle": 0, "hole_diameter": 0}),
            ("Remove the slot.", bored_plate, {"slot_length": 0, "slot_width": 0}),
            ("Delete the centered through slot.", bored_plate, {"slot_length": 0, "slot_width": 0}),
            ("Remove the mounting holes.", bored_plate, {"hole_diameter": 0, "inset_x": 0, "inset_y": 0}),
            ("Use no mounting holes.", bored_plate, {"hole_diameter": 0, "inset_x": 0, "inset_y": 0}),
            ("Remove the corner radius.", bored_plate, {"corner_radius": 0}),
            ("Make the corners square.", bored_plate, {"corner_radius": 0}),
            ("Use square corners.", bored_plate, {"corner_radius": 0}),
            ("Remove the mounting holes.", bracket, {"hole_diameter": 0, "inset_x": 0}),
            ("Remove the holes.", bracket, {"hole_diameter": 0, "inset_x": 0}),
        ):
            with self.subTest(phrase=phrase, kind=prior["kind"]):
                self.assertEqual(language.parse(phrase, prior), expected(dict(prior, **changes)))

        spacer = dict(FLANGE, bolt_count=0, bolt_circle=0, hole_diameter=0)
        for phrase, prior in (
            ("Remove the bore.", None),
            ("Remove the bore.", bored_plate),
            ("Remove the slot.", FLANGE),
            ("Remove the slot.", bracket),
            ("Remove the corner radius.", FLANGE),
            ("Make the corners square.", bracket),
            ("Remove the bolt holes.", bored_plate),
            ("Remove the bolt pattern.", bracket),
            ("Use 0 holes.", bored_plate),
            ("Remove the holes.", spacer),
            ("Remove the bolt pattern.", spacer),
            ("Use no holes.", FLANGE),
            ("Remove the holes.", FLANGE),
            ("Clear the bolt holes.", FLANGE),
            ("Remove the center bore.", dict(FLANGE, bore_diameter=0)),
            ("Delete the slot.", dict(PLATE, slot_length=0, slot_width=0)),
        ):
            with self.subTest(rejected=phrase, kind=prior["kind"] if prior else None):
                self.assert_invalid(phrase, prior)

    def test_relative_single_dimension_adjustments_are_exact_and_bounded(self):
        flange = expected(FLANGE)
        plate = expected(dict(PLATE, hole_diameter=5, inset_x=10, inset_y=12))
        for phrase, prior, key, value in (
            ("Increase the center bore by 4 mm.", flange, "bore_diameter", 52),
            ("Enlarge the bore by 1/8 in.", flange, "bore_diameter", 51.175),
            ("Reduce the thickness by 0.1 mm.", flange, "thickness", 7.9),
            ("Decrease the bolt count by 4.", dict(FLANGE, bolt_count=12), "bolt_count", 8),
            ("Increase the holes on circle by 4.", flange, "bolt_count", 12),
            ("Extend the slot length by 8 mm.", plate, "slot_length", 60),
            ("Shorten the slot length by 4 mm.", plate, "slot_length", 48),
            ("Narrow the slot width by 2 mm.", plate, "slot_width", 12),
            ("Shrink the mounting hole diameter by 1 mm.", plate, "hole_diameter", 4),
            ("Increase the X inset by 2 mm.", plate, "inset_x", 12),
        ):
            with self.subTest(phrase=phrase):
                self.assertEqual(language.parse(phrase, prior), expected(dict(prior, **{key: value})))

        inch_plate = {"kind": "plate", "units": "in", "length": 4, "width": 3, "thickness": 0.25}
        self.assertEqual(
            language.parse("Increase the thickness by 1/8 in.", inch_plate),
            expected(dict(inch_plate, thickness=0.375)),
        )

        solid_disk = dict(FLANGE, bore_diameter=0, bolt_count=0, bolt_circle=0, hole_diameter=0)
        slotless = dict(PLATE, corner_radius=0, slot_length=0, slot_width=0)
        for phrase, prior in (
            ("Increase the bore by 4 mm.", None),
            ("Increase the bore by 4.", flange),
            ("Increase the bore by 0 mm.", flange),
            ("Increase the bore by Ø4 mm.", flange),
            ("Increase the bore by -4 mm.", flange),
            ("Increase the bore by 4 mm.", solid_disk),
            ("Increase the slot length by 4 mm.", slotless),
            ("Increase the corner radius by 2 mm.", slotless),
            ("Increase the bolt count by 2.", solid_disk),
            ("Increase the bolt count by 2 mm.", flange),
            ("Increase the bolt count by 1/2.", flange),
            ("Decrease the bolt count by 6.", flange),
            ("Reduce the thickness by 8 mm.", flange),
            ("Reduce the thickness by 7.5 mm.", flange),
            ("Increase the bore by 100 mm.", flange),
            ("Increase the slot length by 4 mm.", flange),
            ("Widen the slot by 2 mm.", plate),
        ):
            with self.subTest(rejected=phrase):
                self.assert_invalid(phrase, prior)


if __name__ == "__main__":
    unittest.main()

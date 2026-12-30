"""Exercise desktop preflight with the literal field and robot edit recipes."""

import ast
import json
from pathlib import Path
import unittest

import library
import schema
from studio import clarify, language


_SOURCE = Path(__file__).resolve().parents[1] / "studio" / "assemblies"


def _assignment(name, target):
    module = ast.parse((_SOURCE / (name + ".py")).read_text(encoding="utf-8"))
    return next(
        node.value
        for node in module.body
        if isinstance(node, ast.Assign)
        and any(isinstance(item, ast.Name) and item.id == target for item in node.targets)
    )


def _field():
    recipe = _assignment("field", "INTERFACE_SPEC")
    return dict({key.arg: ast.literal_eval(key.value) for key in recipe.keywords}, units="mm")


def _robot():
    recipe = _assignment("robot", "EDITABLE")
    return ast.literal_eval(
        next(value for key, value in zip(recipe.keys, recipe.values) if key.value == "spec")
    )


def _mm(recipe, **edits):
    return dict(schema.validate(dict(recipe, **edits)), units="mm")


class ClarifyTests(unittest.TestCase):
    def check_choices(self, prompt, prior, reason, expected):
        report = clarify.preflight(prompt, prior)
        self.assertEqual(report["reason"], reason)
        self.assertTrue(report["message"])
        self.assertEqual(report, clarify.preflight(prompt, prior))
        self.assertEqual([language.parse(option["command"], prior) for option in report["options"]], expected)
        self.assertTrue(
            all(option["title"] and option["command"].startswith("set ") for option in report["options"])
        )
        for option in report["options"]:
            self.assertIsNone(clarify.preflight(option["command"], prior))
        return report

    def test_spoken_and_structured_replacements_offer_the_same_valid_revisions(self):
        prior = language.parse("Build P08")
        prompt = "Plate 126 × 70 × 8 mm with a centered 66 × 15 mm through slot."
        structured = "plate length=126 width=70 thickness=8 slot_length=66 slot_width=15 units=mm"
        expected = [_mm(prior, slot_length=66), language.parse(prompt, prior)]
        result = self.check_choices(prompt, prior, "feature_omission", expected)
        self.assertIn("rounded corners", result["message"])
        self.assertIn("mounting holes", result["message"])
        self.assertEqual(result, clarify.preflight(structured, prior))
        self.assertIsNone(clarify.preflight(prompt, None))
        self.assertIsNone(clarify.preflight(prompt, expected[-1]))
        self.assertEqual(expected[0]["corner_radius"], 6)
        self.assertEqual(expected[0]["hole_diameter"], 4.5)

    def test_explicit_square_corners_and_no_bore_survive_a_keep_choice(self):
        prior = language.parse("Build P08")
        prompt = "Please make a 126 × 70 × 8 mm plate with square corners."
        self.check_choices(
            prompt, prior, "feature_omission", [_mm(prior, corner_radius=0), language.parse(prompt)]
        )
        prior = _robot()
        prompt = "Make a flange Ø120 mm, 8 mm thick, with no bore."
        choice = self.check_choices(
            prompt, prior, "feature_omission", [_mm(prior, bore_diameter=0), language.parse(prompt)]
        )
        self.assertNotIn("center bore", choice["message"])
        self.assertIn("bolt pattern", choice["message"])

    def test_impossible_retained_mounts_are_never_offered(self):
        prior = language.parse("Build P08")
        text = "Make a 20 × 12 × 8 mm plate."
        result = self.check_choices(text, prior, "feature_omission", [language.parse(text)])
        self.assertIn("cannot keep", result["message"])

    def test_ambiguity_before_a_measurement_preserves_the_question(self):
        prior = _robot()
        q = "what is the minimum web between bolt holes?"
        options = clarify.preflight("Increase the diameter by 4 mm, " + q, prior)
        self.assertEqual(options["reason"], "flange_diameter")
        self.assertGreater(len(options["options"]), 1)
        for item in options["options"]:
            self.assertTrue(item["command"].endswith(", " + q))
            self.assertIsNone(clarify.preflight(item["command"], prior))

    def test_an_omission_choice_must_also_support_the_measurement(self):
        from studio import measure

        prior = language.parse("Build P08")
        prompt = "Plate 126 × 70 × 8 mm with a centered 66 × 15 mm through slot"
        check = "what is the minimum clearance from the slot to a mounting hole?"
        report = clarify.preflight(prompt + ", " + check, prior)
        self.assertEqual(report["reason"], "feature_omission")
        self.assertIn("can answer the measurement", report["message"])
        (keep,) = report["options"]
        self.assertTrue(keep["title"].startswith("Apply the supplied"))
        edit, question = measure.split_request(keep["command"])
        self.assertEqual(question, check)
        self.assertEqual(language.parse(edit, prior), _mm(prior, slot_length=66))
        self.assertIsNone(clarify.preflight(keep["command"], prior))
        report = clarify.preflight(prompt + ", what is the bolt pitch circle diameter?", prior)
        self.assertFalse(report["options"])
        self.assertIn("measurement is unavailable", report["message"])

    def test_bare_robot_flange_diameter_choices_reproduce_job_17(self):
        prior = _robot()
        prompt = "Increase the diameter by 4 mm."
        self.assertEqual(language.parse(prompt, prior), _mm(prior, diameter=124))
        options = self.check_choices(
            prompt,
            prior,
            "flange_diameter",
            [
                _mm(prior, diameter=124),
                _mm(prior, bore_diameter=64),
                _mm(prior, hole_diameter=10),
                _mm(prior, bolt_circle=98),
            ],
        )["options"]
        self.assertEqual(
            [option["title"] for option in options],
            [
                "Outside diameter to 124 mm",
                "Center bore diameter to 64 mm",
                "Bolt hole diameter to 10 mm",
                "Pitch circle diameter to 98 mm",
            ],
        )

    def test_robot_related_edited_recipe_preserves_the_same_four_meanings(self):
        start = _robot()
        prior = language.parse("set bolt_count=8 hole_diameter=6.6 bolt_circle=96 units=mm", start)
        prior = language.parse("Enlarge the center bore by 4 mm.", prior)
        self.check_choices(
            "Increase the diameter by 4 mm.",
            prior,
            "flange_diameter",
            [
                _mm(prior, diameter=124),
                _mm(prior, bore_diameter=68),
                _mm(prior, hole_diameter=10.6),
                _mm(prior, bolt_circle=100),
            ],
        )

    def test_field_length_and_width_choices_reproduce_job_8_and_preserve_mounts(self):
        prior = _field()
        prompt = "Increase the length by 6 mm."
        self.assertEqual(language.parse(prompt, prior), _mm(prior, length=166))
        self.check_choices(
            prompt, prior, "plate_length", [_mm(prior, length=166), _mm(prior, slot_length=72)]
        )
        self.check_choices(
            "Please increase width by 1/8 in.",
            prior,
            "plate_width",
            [
                _mm(prior, width=37.175),
                _mm(prior, slot_width=16.175),
            ],
        )
        self.check_choices("Set the width to 18 mm.", prior, "plate_width", [_mm(prior, slot_width=18)])

    def test_field_full_model_vs_merge_reproduces_job_9_and_never_loops(self):
        prior = _field()
        prompt = "plate length=160 width=34 thickness=4 slot_length=54 slot_width=16 units=mm"
        candidate = language.parse(prompt, prior)
        self.assertEqual(candidate["hole_diameter"], 0)
        self.assertEqual(candidate["corner_radius"], 0)
        result = self.check_choices(
            prompt,
            prior,
            "feature_omission",
            [
                _mm(prior, slot_length=54, slot_width=16),
                candidate,
            ],
        )
        self.assertIn("mounting holes", result["message"])
        self.assertIn("rounded corners", result["message"])
        self.assertIn("hole_diameter=0", result["options"][1]["command"])
        self.assertIn("corner_radius=0", result["options"][1]["command"])

    def test_infeasible_and_missing_dimensions_are_never_auto_selected(self):
        prior = _robot()
        self.check_choices(
            "Increase diameter by 29 mm.", prior, "flange_diameter", [_mm(prior, diameter=149)]
        )
        self.check_choices("Reduce the width by 100 mm.", _field(), "plate_width", [])
        bore_only = _mm(prior, bolt_count=0, bolt_circle=0, hole_diameter=0)
        self.check_choices(
            "Set the diameter to 124 mm.",
            bore_only,
            "flange_diameter",
            [
                _mm(bore_only, diameter=124),
            ],
        )
        solid = _mm(bore_only, bore_diameter=0)
        self.assertIsNone(clarify.preflight("Increase the diameter by 4 mm.", solid))
        field = _field()
        replacement = "plate length=160 width=18 thickness=4 slot_length=54 slot_width=10 units=mm"
        self.check_choices(replacement, field, "feature_omission", [language.parse(replacement, field)])
        blank = _mm(field, slot_length=0, slot_width=0)
        self.assertIsNone(clarify.preflight("Increase the length by 6 mm.", blank))

    def test_structured_json_and_explicit_removals_are_distinguished(self):
        prior = _robot()
        prompt = json.dumps(dict(kind="flange", diameter=124, thickness=8, units="mm"))
        self.check_choices(
            prompt,
            prior,
            "feature_omission",
            [
                _mm(prior, diameter=124),
                language.parse(prompt, prior),
            ],
        )
        explicit = "flange diameter=124 thickness=8 bolt_circle=94 bolt_count=12 hole_diameter=6 bore_diameter=0 units=mm"
        self.assertIsNone(clarify.preflight(explicit, prior))
        prompt = "flange diameter=124 thickness=8 bore_diameter=0 units=mm"
        self.check_choices(
            prompt,
            prior,
            "feature_omission",
            [
                _mm(prior, diameter=124, bore_diameter=0),
                language.parse(prompt, prior),
            ],
        )

    def test_preflight_does_not_rewrite_explicit_panel_or_measurement_requests(self):
        fixture = _field()
        for prompt in (
            "Set X inset to 9 mm.",
            "Set the slot length to 60 mm.",
            "Set, slot_length=54 slot_width=16 units=mm",
            "set slot_width=16 units=mm",
            "What is the spacing between the mounting holes?",
            "Build F07",
            "Increase the width by 6.",
            "Increase the width by 6 mm. Then save an untrusted path.",
            "plate length=160 width=34 thickness=4 slot_length=54 slot_width=16 units=mm junk",
            '{"kind":"plate","units":"mm","length":120,"length":130,"width":74,"thickness":8}',
        ):
            with self.subTest(prompt=prompt):
                self.assertIsNone(clarify.preflight(prompt, fixture))
        self.assertIsNone(clarify.preflight("Increase the width by 6 mm.", None))
        self.assertIsNone(clarify.preflight(None, fixture))

    def test_fully_spoken_replacement_protects_an_active_field_plate(self):
        current = _field()
        prompt = "Make a 120 × 72 × 8 mm plate with a 52 × 14 mm slot."
        self.check_choices(
            prompt,
            current,
            "feature_omission",
            [
                _mm(current, length=120, width=72, thickness=8, slot_length=52, slot_width=14),
                language.parse(prompt),
            ],
        )

    def test_all_canonical_library_requests_keep_their_normal_route(self):
        prior = _field()
        for example in library.examples():
            with self.subTest(id=example["id"]):
                self.assertIsNone(clarify.preflight(example["build"], prior))

    def test_safe_compound_slot_preserves_geometry_without_accepting_another_cutout_shape(self):
        prior = _field()
        for prompt in (
            "Change the slot to 54 × 16 mm and keep the four mounting holes.",
            "Set the slot length to 54 mm and its width to 16 mm, keeping the mounting holes.",
        ):
            self.assertEqual(language.parse(prompt, prior), _mm(prior, slot_length=54, slot_width=16))
            self.assertIsNone(clarify.preflight(prompt, prior))
        self.assertEqual(
            language.parse("Set the slot to 2 × 5/8 in.", prior),
            _mm(prior, slot_length=50.8, slot_width=15.875),
        )
        for prompt, spec in (
            (
                "Change the slot to a 54 x 16 mm rectangular cutout with R1 corners and keep the four mounting holes.",
                prior,
            ),
            ("Set the slot to 54 × 16 and keep the mounting holes.", prior),
            ("Set the slot to 54 mm × 5/8 in.", prior),
            ("Set the slot to 54 × 16 mm and remove the holes.", prior),
            ("Set the slot to 54 × 16 mm and keep the holes.", prior),
            (
                "Set the slot to 54 × 16 mm and keep the mounting holes.",
                _mm(prior, hole_diameter=0, inset_x=0, inset_y=0),
            ),
            ("Set the slot to 54 × 16 mm.", _robot()),
        ):
            with self.subTest(prompt=prompt), self.assertRaises(schema.Invalid):
                language.parse(prompt, spec)


if __name__ == "__main__":
    unittest.main()

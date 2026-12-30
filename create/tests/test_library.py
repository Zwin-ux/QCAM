"""Check the authored offline catalog and its public lookup behavior."""

from collections import Counter
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import library
import schema


class LibraryTests(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory(prefix="qcam-catalog-")
        self.addCleanup(sandbox.cleanup)
        self.home = Path(sandbox.name)
        environment = patch.dict(
            os.environ, {"HOME": str(self.home), "USERPROFILE": str(self.home)}, clear=True
        )
        environment.start()
        self.addCleanup(environment.stop)

    def tearDown(self):
        self.assertEqual(list(self.home.iterdir()), [])

    def test_catalog_preserves_all_authored_records_and_specs(self):
        docs = Path(library.__file__).resolve().parent.parent / "docs"
        records = library.examples()
        by_id = {record["id"]: record for record in records}
        self.assertEqual((len(records), len(by_id)), (100, 100))
        self.assertEqual(len({record["title"].casefold() for record in records}), 100)
        seen_specs = set()
        stages = {"Discovery", "Interface", "Trade study", "Prototype", "Verification", "Change", "Handoff"}
        for kind, prefix, count in (("plate", "P", 40), ("flange", "F", 30), ("angle", "A", 30)):
            authored = json.loads((docs / (kind + ".json")).read_text(encoding="utf-8"))
            self.assertEqual(
                [record["id"] for record in authored], [f"{prefix}{i:02d}" for i in range(1, count + 1)]
            )
            distribution = Counter(record["stage"] for record in authored)
            self.assertEqual(set(distribution), stages)
            self.assertGreaterEqual(min(distribution.values()), 3)
            for record in authored:
                with self.subTest(id=record["id"]):
                    example = by_id[record["id"]]
                    self.assertEqual({k: v for k, v in example.items() if k != "build"}, record)
                    self.assertEqual(library.find(record["id"]), {"example": example})
                    self.assertEqual(record["spec"]["kind"], kind)
                    self.assertEqual(record["spec"]["units"], "mm")
                    spec = schema.validate(record["spec"])
                    identity = tuple(sorted(spec.items()))
                    self.assertNotIn(identity, seen_specs)
                    seen_specs.add(identity)
                    self.assertTrue(example["build"].strip())

    def test_title_search_returns_compact_summaries_and_exact_lookup_returns_the_record(self):
        results = library.find("  SuBpLaTe, DaTuM  ")
        self.assertGreater(results["total"], 0)
        self.assertEqual(results["matches"][0]["id"], "P10")
        first = results["matches"][0]
        self.assertEqual(set(first), {"id", "title", "role", "stage", "need"})
        exact = library.find("  p10  ")["example"]
        self.assertEqual({key: exact[key] for key in first}, first)
        for key in ("prompt", "decision", "alternative", "check", "spec", "build"):
            self.assertIn(key, exact)

    def test_search_uses_all_terms_and_limits_result_count(self):
        stage = library.find("Trade-Study")
        self.assertGreater(stage["total"], len(stage["matches"]))
        self.assertEqual(len(stage["matches"]), 6)
        self.assertEqual(len({entry["id"] for entry in stage["matches"]}), 6)
        self.assertTrue(all(entry["stage"] == "Trade study" for entry in stage["matches"]))
        absent = library.find("trade qcamtestnonexistenttoken")
        self.assertEqual(absent["total"], 0)
        self.assertEqual(absent["matches"], [])

    def test_empty_nonprintable_and_raw_oversized_queries_are_refused(self):
        for query in (None, 8, [], "", "  ", "__ --", "P08\n", "x" * 101, " " * 100 + "P08"):
            with self.subTest(query=query):
                with self.assertRaises(schema.Invalid):
                    library.find(query)
        query_at_limit = " " * 97 + "P08"
        self.assertEqual(library.find(query_at_limit)["example"]["id"], "P08")

    def test_family_filters_use_the_model_kind_across_all_pages(self):
        for terms, prefix, count in (
            ("plate plates", "P", 40),
            ("flange flanges", "F", 30),
            ("bracket brackets angle angles L-bracket", "A", 30),
            ("all", "", 100),
        ):
            for query in terms.split():
                with self.subTest(query=query):
                    cases = []
                    page = 1
                    while page is not None:
                        found = library.find(query, page)
                        self.assertEqual(found["total"], count)
                        self.assertEqual(found["page"], page)
                        cases.extend(item["id"] for item in found["matches"])
                        page = found["next_page"]
                        self.assertTrue(page is None or page == found["page"] + 1)
                    self.assertEqual(len(cases), len(set(cases)))
                    self.assertEqual(len(cases), count)
                    self.assertTrue(all(key.startswith(prefix) for key in cases))
        self.assertEqual(library.find("brackets discovery")["total"], 5)
        slotted = [r["id"] for r in library.examples() if r["spec"].get("slot_width")]
        self.assertIn("P08", slotted)
        self.assertEqual(library.find("slotted plates")["total"], len(slotted))
        self.assertEqual(library.find("brackets slotted")["total"], 0)

    def test_refuse_invalid_pages_and_noninitial_exact_lookups(self):
        for page in (0, -1, 1.0, True, None, "1", {}, [], 18):
            with self.subTest(page=page), self.assertRaises(schema.Invalid):
                library.find("all", page)
        for query in ("P08", "nothingmatches123456"):
            with self.subTest(query=query), self.assertRaises(schema.Invalid):
                library.find(query, 2)

    def test_build_prompt_uses_normalized_millimetres(self):
        request = {
            "kind": "angle",
            "units": "in",
            "length": 2,
            "width": 1,
            "height": 1.5,
            "thickness": 0.125,
            "hole_diameter": 0.2,
            "inset_x": 0.25,
        }
        prompt = library.model_prompt(request)
        for value in ("50.8", "25.4", "38.1", "3.175", "5.08", "6.35"):
            with self.subTest(mm=value):
                self.assertIn(value + " mm", prompt)

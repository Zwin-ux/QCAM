"""Synthetic evidence is confined to temporary directories."""
import csv
import json
from pathlib import Path
import tempfile
import unittest

from desktop.geometry import impact, reference
from scripts import study

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT/"examples/repeat-job.json"


class AssemblyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.data = json.loads(SAMPLE.read_text())
        self.facts = dict(job="Example", revision="C", assembly="A17", holder="H1",
                          reviewer="Reviewer", row=1, method="Manual", observed="18",
                          limit="0.1", uncertainty="0.02", confirmed=True)

    def review(self, path=None, **changes):
        path = path or self.folder/"document.json"
        path.write_text(json.dumps(self.data))
        facts = dict(self.facts, digest=reference.read(path)["digest"])
        facts.update(changes)
        return reference.read(path, facts)

    def test_links(self):
        self.assertEqual(SAMPLE.read_bytes(), (ROOT/"desktop/geometry/repeat-job.json").read_bytes())
        self.data["operations"].reverse()
        result = self.review()
        self.assertEqual(result["affected"], [10, 30])
        self.assertEqual(result["delta_mm"], "-6")
        self.assertTrue(result["practice"])
        self.assertEqual(self.review(row=2, observed="24")["affected"], [50])
        self.data["operations"][-1]["row"] = None
        self.assertEqual(self.review()["unlinked"], [10])

    def test_interval_and_inch_conversion(self):
        for observed, state in [("23.92","within"), ("23.90","unresolved"),
                                ("23.88","unresolved"), ("23.8799","changed")]:
            self.assertEqual(self.review(observed=observed)["state"], state)
        self.assertEqual(self.review(confirmed=False)["state"], "unresolved")
        self.data["data"][0]["unit"] = "inches"
        self.data["data"][0]["geometry"]["LB"] = 1
        self.assertEqual(self.review()["planned_mm"], "25.4")
        del self.data["data"][0]["unit"]
        self.assertIsNone(self.review()["delta_mm"])

    def test_bad_facts(self):
        for changes in [dict(digest="0"*64),dict(uncertainty="0"),dict(row=True),
                        dict(observed="nan"),dict(confirmed="yes"),dict(job="../")]:
            with self.assertRaises(impact.InvalidReview):
                self.review(**changes)
        self.data["operations"].append(self.data["operations"][0])
        with self.assertRaises(reference.Invalid):
            self.review()

    def test_consent_and_practice_exclusion(self):
        study.init(self.folder)
        self.assertEqual(study.decision(study.score(self.folder))[0], "Discovery")
        with (self.folder/"shops.csv").open("a") as stream:
            stream.write("X,1,no,no,no\n")
        study.init(self.folder)
        with self.assertRaises(study.BadEvidence):
            study.score(self.folder)
        with self.assertRaises(study.BadEvidence):
            study.ids("10 10")

    def test_scoring_replay(self):
        study.init(self.folder)
        with (self.folder/"shops.csv").open("a") as stream:
            for shop in "ABC":
                stream.write(f"{shop},2,yes,yes,yes\n")
        self.data["practice"] = False
        with (self.folder/"jobs.csv").open("a", newline="") as stream:
            writer = csv.writer(stream)
            for i in range(10):
                shop, code = "ABC"[i%3], "Test"+str(i)
                case=self.folder/shop/code
                case.mkdir(parents=True)
                result=self.review(case/"document.json", job=code, observed="18" if i%2 else "24")
                result["saved"]="2026-12-22 12:00:00"
                record=case/"review.qimpact"
                record.write_text(json.dumps(result))
                writer.writerow([shop,code,"C","2026-12-21 12:00:00",result["state"],
                                 "10 30" if i%2 else "-",120,100,60,"yes"])
        metrics=study.score(self.folder)
        self.assertEqual(metrics["savings"],40)
        self.assertEqual(study.decision(metrics)[0],"Pilot review")
        self.assertEqual(study.decision(dict(metrics, usable=7))[0],"Evidence gap")
        self.assertEqual(study.decision(dict(metrics, errors=1))[0],"Investigate")
        record.write_text(json.dumps(dict(result, practice=True)))
        with self.assertRaises(study.BadEvidence):
            study.score(self.folder)
        record.write_text(json.dumps(result))
        (case/"document.json").write_text("{}")
        with self.assertRaises(study.BadEvidence):
            study.score(self.folder)

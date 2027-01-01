"""Run the pull request checker against real commits in an isolated repository."""

import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import library
from tools import part_review as review


class PartReviewTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        sandbox = patch.dict(os.environ, env, clear=True)
        sandbox.start()
        self.addCleanup(sandbox.stop)
        self.git("init", "-q", "--template=")
        self.path = self.root / "prototype.qpart"
        self.plate = library.find("P08")["example"]["spec"]
        self.path.write_text(json.dumps(self.plate))
        self.base = self.commit()

    def git(self, *args):
        return review.git(self.root, *args).strip().decode()

    def commit(self):
        self.git("add", "-A")
        self.git(
            "-c", "user.name=Create", "-c", "user.email=review@example.invalid", "commit", "-qm", "Test part"
        )
        return self.git("rev-parse", "HEAD")

    def run_cli(self, head, *args):
        return subprocess.run(
            [sys.executable, "-IB", review.__file__, self.base, head, *args],
            cwd=self.root,
            capture_output=True,
            text=True,
            timeout=15,
        )

    def test_saved_plate_edit_matches_the_shared_recipe_and_ignores_unsaved_changes(self):
        self.path.write_text(json.dumps(dict(self.plate, slot_length=66)))
        head = self.commit()
        self.path.write_text("invalid unsaved changes")
        result = self.run_cli(head, "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        (item,) = json.loads(result.stdout)["parts"]
        self.assertEqual(item["before"]["qpart"], self.plate)
        self.assertNotEqual(item["before"]["sha256"], item["after"]["sha256"])
        self.assertEqual(item["after"]["qpart"]["slot_width"], 15)
        self.assertEqual(item["fields"], [{"name": "slot_length", "from": 62, "to": 66, "unit": "mm"}])
        self.assertEqual(item["delta_mm3"], -480)
        output = self.run_cli(head)
        self.assertIn("Slot length 62 → 66 mm", output.stdout)
        self.assertIn("(-480)", output.stdout)
        self.assertEqual(self.path.read_text(), "invalid unsaved changes")

    def test_reformatted_replaced_new_and_removed_files(self):
        self.path.write_text(json.dumps(self.plate, indent=4, sort_keys=True))
        nested = self.root / "parts"
        nested.mkdir()
        new = nested / "new flange.QPART"
        flange = library.find("F08")["example"]["spec"]
        new.write_text(json.dumps(flange))
        mid = self.commit()
        first = review.compare(self.root, self.base, mid)
        self.assertEqual({p["status"] for p in first["parts"]}, {"Same geometry", "Added"})
        same = next(p for p in first["parts"] if p["status"] == "Same geometry")
        self.assertEqual(same["before"]["sha256"], same["after"]["sha256"])
        self.path.write_text(json.dumps(flange))
        new.unlink()
        second = review.compare(self.root, mid, self.commit())
        self.assertEqual({p["status"] for p in second["parts"]}, {"Replaced", "Removed"})
        self.assertIn("Plate → Flange", review.summary(second))

    def test_fail_closed_and_render_only_bounded_diagnostics(self):
        self.path.unlink()
        self.path.symlink_to("not-a-part")
        (self.root / "bad\n|<x>`@a.qpart").write_text('{"kind":"plate","kind":"flange"}')
        (self.root / "huge.qpart").write_bytes(b"x" * 8193)
        (self.root / "empty.qpart").write_bytes(b"\xff")
        (self.root / "wrong.qpart").write_text(json.dumps(dict(self.plate, units="in")))
        (self.root / "other.py").write_text("raise RuntimeError")
        head = self.commit()
        result = self.run_cli(head)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout.count("| Invalid"), 5)
        self.assertNotIn("<x>", result.stdout)
        self.assertNotIn("@a", result.stdout)
        self.assertNotIn("not-a-part", result.stdout)
        self.assertNotIn("other.py", result.stdout)
        self.assertEqual(self.run_cli("--helpful").returncode, 2)
        self.assertEqual(self.run_cli("0" * 40).returncode, 2)
        self.assertIn("Repaired", review.summary(review.compare(self.root, head, self.base)))

    def test_count_is_unitless_and_identical_commits_have_no_changes(self):
        flange = library.find("F08")["example"]["spec"]
        self.path.write_text(json.dumps(flange))
        start = self.commit()
        self.assertFalse(review.compare(self.root, start, start)["parts"])
        self.path.write_text(json.dumps(dict(flange, bolt_count=4 if flange["bolt_count"] != 4 else 3)))
        report = review.compare(self.root, start, self.commit())
        self.assertEqual(report["parts"][0]["fields"][0]["unit"], "")
        self.assertNotRegex(review.summary(report), r"Bolt count \d+ → \d+ mm")

    def test_large_batches_fail_instead_of_silently_skipping_files(self):
        for n in range(review.LIMIT + 1):
            (self.root / f"{n}.qpart").write_text("{}")
        with self.assertRaises(review.ReviewError):
            review.compare(self.root, self.base, self.commit())

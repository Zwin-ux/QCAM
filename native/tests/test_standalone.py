"""Native starter, portable review and no-retry invariants with synthetic data only."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
import os
from pathlib import Path, PureWindowsPath
import runpy
from tempfile import TemporaryDirectory
from threading import Barrier, Event
import unittest
from unittest.mock import patch

from tests import legacy_example as starter
from qcam_core import review_brief as brief, setup_project as core
from qcam_native.qt_compat import QtWidgets as W
from qcam_native.workspace import MainWindow

ROOT = Path(__file__).resolve().parents[1]
READER = os.environ.get("QCAM_READER_PYTHON")


class ResourceTests(unittest.TestCase):
    def test_all_runtime_keys_are_posix_and_complete(self):
        app = runpy.run_path(str(ROOT / "launch.py"))
        manifest = json.loads((ROOT / "resources.json").read_bytes())
        self.assertEqual(app["runtime_files"](), manifest["files"])
        self.assertTrue(manifest["files"])
        self.assertEqual({PureWindowsPath(p).as_posix() for p in manifest["files"]},
                         set(manifest["files"]))

    def test_absent_is_distinct_from_unavailable(self):
        with TemporaryDirectory() as tmp:
            target = Path(tmp) / "Review.qbrief"
            self.assertEqual(brief.reconcile(target, "a"*64), "absent")
            self.assertEqual(brief.reconcile(target / "Review.qbrief", "a"*64), "uncertain")
            target.write_bytes(b"")
            self.assertEqual(brief.reconcile(target, "a"*64), "conflict")
            target.write_bytes(b"x")
            with patch.object(core, "read_bounded", side_effect=PermissionError):
                self.assertEqual(brief.reconcile(target, "a"*64), "uncertain")
            with patch.object(core, "read_bounded", side_effect=(b"x", b"y")):
                self.assertEqual(brief.reconcile(target, core.digest(b"x")), "uncertain")


@unittest.skipUnless(READER, "Set the local CAD reader")
class LocalReview(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.reader = Path(READER)
        cls.app = W.QApplication.instance() or W.QApplication([])
        cls.doc = starter.create(cls.reader, Event())
        cls.raw = brief.encode(cls.doc, None)
        cls.digest = core.digest(cls.raw)

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.target = self.root / "First.qbrief"
        self.draft = self.root / "Resume.qdraft"
        self.second = self.root / "Second.qbrief"

    def window(self):
        window = MainWindow(reader_python=self.reader)
        self.addCleanup(window.deleteLater)
        return window

    def test_example_is_reproducible_and_receipt_moves_alone(self):
        step, receipt = starter.write_example(self.root/"Desk review", self.reader, Event())
        self.assertEqual(self.doc.primary.raw, step.read_bytes())
        self.assertEqual(receipt.read_bytes(), self.raw)
        self.assertNotIn(os.fsencode(str(self.root)), self.raw)
        with self.assertRaises(core.SetupError):
            starter.write_example(step.parent, self.reader, Event())
        receipt.rename(self.target)
        step.unlink()
        reopened, stamp, stock, pin = brief.load_complete(self.target, self.reader, Event())
        self.assertEqual(brief.encode(reopened, stock, pin), self.raw)
        self.assertEqual(stamp, self.digest)
        self.assertEqual(reopened.primary.key, self.doc.primary.key)
        self.assertEqual(reopened.inspection, self.doc.inspection)

    def test_geometry_detail_preserves_the_saved_feature(self):
        doc = replace(self.doc, selection="feature:2")
        window = self.window()
        window._accept_project(doc, core.digest(brief.encode(doc, None)), self.target,
                               "Review receipt", overview=True)
        window.brief.open_detail("geometry")
        self.assertEqual(window.brief.items.currentRow(), 2)
        self.assertEqual(window.doc.selection, "feature:2")
        self.assertFalse(window.dirty)

    def interrupt(self, window, outcome):
        window._accept_project(self.doc, None, None, overview=True)
        write = core._write_snapshot

        def lost(*args):
            if outcome == "published":
                write(*args)
            elif outcome == "conflict":
                self.target.write_bytes(b"other")
            raise OSError("simulated lost acknowledgement")

        with patch.object(core, "_write_snapshot", side_effect=lost) as writer:
            self.assertFalse(window.save_to(self.target, new=True, preview=self.digest))
            self.assertEqual(writer.call_count, 1)
            self.assertTrue(window.dirty)
            self.assertFalse(window.save_to(self.second, new=True, preview=self.digest))
            self.assertFalse(window.save_active())
            self.assertFalse(window.save_receipt_as())
            self.assertFalse(self.second.exists())
            self.assertEqual(writer.call_count, 1)
        self.assertEqual(window.publication, brief.Pending(self.target, self.digest))
        self.assertFalse(window.editor.isEnabled())
        self.assertFalse(window.switch("review"))

    def test_lost_acknowledgement_checkpoint_and_explicit_confirmation(self):
        window = self.window()
        self.interrupt(window, "published")
        brief.checkpoint(self.draft, window.doc, None, None, pending=window.publication)
        with self.assertRaises(core.SetupError):
            brief.load_complete(self.draft, self.reader, Event())
        fresh = self.window()
        with patch.object(brief, "reconcile", side_effect=AssertionError("implicit access")):
            doc, stamp, stock, pin, pending = brief.load_complete(
                self.draft, self.reader, Event(), with_pending=True)
            self.assertIsNone(stamp)
            fresh._accept_project(doc, stamp, self.draft, "Recovery draft", stock=stock,
                                  pin=pin, pending=pending, overview=True)
            self.assertEqual(fresh.publication, window.publication)
            self.assertTrue(fresh.dirty)
            self.assertFalse(fresh.save_to(self.second, new=True, preview=self.digest))
        with patch.object(core, "_write_snapshot", side_effect=AssertionError("retry")):
            self.assertTrue(fresh.check_destination())
            self.assertEqual(fresh.path, self.target)
            self.assertEqual(fresh.file_digest, self.digest)
            self.assertFalse(fresh.dirty)
            self.assertTrue(fresh.editor.isEnabled())
            self.assertIsNone(fresh.publication)
        self.assertFalse(self.second.exists())
        self.assertEqual(self.target.read_bytes(), self.raw)

    def test_absence_unlocks_only_after_check_and_conflict_preserves_winner(self):
        for result in ("absent", "conflict"):
            with self.subTest(result=result):
                window = self.window()
                self.interrupt(window, result)
                with patch.object(core, "read_bounded", side_effect=PermissionError):
                    if result == "conflict":
                        self.assertFalse(window.check_destination())
                        self.assertTrue(window.publication)
                        self.assertFalse(window.save())
                self.assertTrue(window.check_destination())
                self.assertIsNone(window.publication)
                self.assertTrue(window.dirty)
                self.assertFalse(self.second.exists())
        self.assertTrue(window.save_to(self.second, new=True, preview=self.digest))
        self.assertEqual(self.target.read_bytes(), b"other")
        self.assertEqual(self.second.read_bytes(), self.raw)

    def test_draft_cannot_rebind_to_another_revision(self):
        with self.assertRaises(core.SetupError):
            brief.checkpoint(self.draft, self.doc, None, None,
                             pending=brief.Pending(self.target, "a"*64))
        for bad in (Path("relative.qbrief"), self.target.with_suffix(".qdraft"),
                    self.root / ".." / "other.qbrief"):
            with self.assertRaises(core.SetupError):
                brief.Pending(bad, self.digest)
        self.assertFalse(self.draft.exists())

    def test_simultaneous_different_revisions_one_conflict_no_debris(self):
        gate = Barrier(2)
        write = core._write_snapshot

        def both_ready(*args):
            gate.wait(timeout=10)
            return write(*args)

        def attempt(doc):
            digest = core.digest(brief.encode(doc, None))
            try:
                return brief.save(self.target, doc, None, preview=digest)
            except brief.PublicationError as exc:
                return exc.status

        other = replace(self.doc, inspection=replace(self.doc.inspection, note="Second editor"))
        with patch.object(core, "_write_snapshot", side_effect=both_ready):
            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(attempt, [self.doc, other]))
        self.assertCountEqual(results, [core.digest(self.target.read_bytes()), "conflict"])
        self.assertIn(self.target.read_bytes(), (self.raw, brief.encode(other, None)))
        self.assertEqual(list(self.root.iterdir()), [self.target])

"""Private checkpoint ownership and safe failure under concurrent desktop review."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

from tests import legacy_example as starter
from qcam_core import review_brief as brief, setup_project as core
from qcam_native.qt_compat import QtWidgets as W
from qcam_native.recovery import Recovery
from qcam_native.workspace import MainWindow

READER = os.environ.get("QCAM_READER_PYTHON")


@unittest.skipUnless(READER, "Set the local CAD reader")
class RecoveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = W.QApplication.instance() or W.QApplication([])
        cls.doc = starter.create(Path(READER), Event())
        cls.digest = core.digest(brief.encode(cls.doc, None))

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.tmp = Path(directory.name)
        self.dest = self.tmp / "Example.qbrief"
        self.pending = brief.Pending(self.dest, self.digest)
        self.store = Recovery(self.tmp / "recovery")
        self.addCleanup(self.store.release)

    def window(self):
        w = MainWindow(reader_python=Path(READER), recovery=self.store)
        self.addCleanup(w.deleteLater)
        w._accept_project(self.doc, None, None, overview=True)
        return w

    def test_two_windows_cannot_consume_or_replace_an_unresolved_save(self):
        other = Recovery(self.store.root)
        self.addCleanup(other.release)
        self.assertIsNone(self.store.claim())
        self.assertFalse(self.store.root.exists())
        self.store.stage(self.pending, self.doc, None, None)
        before = self.store.path.read_bytes()
        with self.assertRaises(core.SetupError):
            other.claim()
        self.store.release()
        with self.assertRaises(core.SetupError):
            other.stage(self.pending, self.doc, None, None)
        self.assertEqual(other.claim(), before)
        other.clear()
        self.assertEqual(list(self.store.root.iterdir()), [])

    def test_draft_mutated_on_disk_cannot_be_removed_by_the_old_owner(self):
        self.store.stage(self.pending, self.doc, None, None)
        self.store.path.write_bytes(b"changed")
        with self.assertRaises(core.SetupError):
            self.store.clear()
        self.assertEqual(self.store.path.read_bytes(), b"changed")

    def test_unwritable_checkpoint_stops_before_the_review_writer(self):
        w = self.window()
        with patch.object(self.store, "stage", side_effect=PermissionError), \
                patch.object(brief, "save") as writer:
            self.assertFalse(w.save_to(self.dest, new=True, preview=self.digest))
            writer.assert_not_called()
        self.assertIn("private recovery draft", w.alert.text())
        self.assertFalse(self.dest.exists())
        self.assertTrue(w.dirty)
        self.assertEqual(w.doc.inspection, self.doc.inspection)
        self.assertIsNone(w.publication)

    def test_unresolved_read_preserves_both_files_then_conflict_unlocks(self):
        w = self.window()
        self.dest.write_bytes(b"another editor")
        self.assertFalse(w.save_to(self.dest, new=True, preview=self.digest))
        self.assertTrue(w.publication)
        checkpoint = self.store.path.read_bytes()
        with patch.object(brief, "reconcile", return_value="uncertain"):
            self.assertFalse(w.check_destination())
            self.assertEqual(checkpoint, self.store.path.read_bytes())
            self.assertFalse(w.save_active())
        self.assertTrue(w.check_destination())
        self.assertTrue(w.dirty)
        self.assertTrue(self.store.path.exists())
        self.assertEqual(self.store.status, "conflict")
        self.assertEqual(self.store.attempt, self.pending)
        self.assertEqual(self.dest.read_bytes(), b"another editor")

    def test_normal_close_releases_lock_but_preserves_unresolved_draft(self):
        w = self.window()
        self.dest.write_bytes(b"previous file")
        self.assertFalse(w.save_to(self.dest, new=True, preview=self.digest))
        raw = self.store.path.read_bytes()
        with patch.object(W.QMessageBox, "question", side_effect=AssertionError("Unexpected prompt")):
            self.assertTrue(w.close())
        self.assertIsNone(self.store.lock)
        self.assertEqual(self.dest.read_bytes(), b"previous file")
        reopened = Recovery(self.store.root)
        self.addCleanup(reopened.release)
        self.assertEqual(reopened.claim(), raw)
        reopened.clear()

    def test_discard_is_explicit_and_never_removes_a_published_file(self):
        w = self.window()
        self.dest.write_bytes(b"other")
        self.assertFalse(w.save_to(self.dest, new=True, preview=self.digest))
        with patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Cancel):
            w.new()
        self.assertTrue(self.store.path.exists())
        self.assertTrue(w.publication)
        with patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Discard):
            w.new()
        self.assertFalse(self.store.path.exists())
        self.assertIsNone(w.doc)
        self.assertEqual(self.dest.read_bytes(), b"other")

    @unittest.skipUnless(os.name == "posix", "POSIX filesystem semantics")
    def test_exposed_directory_and_linked_draft_are_refused(self):
        self.store.root.mkdir()
        self.store.root.chmod(0o755)
        with self.assertRaises(core.SetupError):
            self.store.stage(self.pending, self.doc, None, None)
        self.store.root.chmod(0o700)
        self.dest.write_bytes(b"other")
        self.store.path.symlink_to(self.dest)
        with self.assertRaises(core.SetupError):
            self.store.claim()
        self.assertEqual(self.dest.read_bytes(), b"other")

    def test_local_edit_writes_only_changes_and_does_not_touch_receipt(self):
        w = self.window()
        self.assertFalse(self.store.path.exists())
        w.inspect_selection("feature:2")
        self.assertTrue(self.store.path.is_file())
        source, snapshot = self.store.inputs
        before = source.read_bytes()
        with patch.object(brief, "encode", side_effect=AssertionError("Repeated input encoding")), \
                patch.object(brief, "save", side_effect=AssertionError("Unexpected publication")):
            for text in ("A", "AB", "ABC"):
                self.assertTrue(w.adjust_inspection(w.generation, note=text))
                self.assertEqual(self.store.inputs, (source, snapshot))
                self.assertEqual(core.part._stamp(source.stat()), snapshot[0])
                self.assertLess(self.store.path.stat().st_size, 4096)
        self.assertEqual(source.read_bytes(), before)
        self.assertIn("Local draft", w.status.text())
        self.assertTrue(w.dirty and w.local_copy)
        self.assertFalse(self.dest.exists())

    def test_failed_first_write_preserves_edits_and_never_claims_saved(self):
        w = self.window()
        write = core._write_snapshot
        def interrupted(path, *args):
            if path == self.store.path:
                raise OSError("Storage unavailable")
            return write(path, *args)
        with patch.object(core, "_write_snapshot", side_effect=interrupted):
            self.assertTrue(w.adjust_inspection(w.generation, note="Latest note"))
            self.assertTrue(w.recovery_issue and w.dirty)
            self.assertFalse(w.local_copy)
            self.assertIn("unprotected", w.status.text())
            self.assertFalse(list(self.store.root.iterdir()))
            with patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Cancel):
                self.assertFalse(w.close())
            self.assertEqual(w.doc.inspection.note, "Latest note")
            self.assertFalse(w.save_to(self.dest, new=True, preview=core.digest(brief.encode(w.doc, None))))
        self.assertFalse(self.dest.exists())
        self.assertTrue(w.adjust_inspection(w.generation, note="Next note"))
        self.assertTrue(w.local_copy and not w.recovery_issue)

    def test_interrupted_edit_replacement_keeps_prior_journal_and_warns(self):
        w = self.window()
        self.assertTrue(w.adjust_inspection(w.generation, note="Initial"))
        before = self.store.path.read_bytes()
        with patch.object(core, "_write_snapshot", side_effect=OSError):
            self.assertTrue(w.adjust_inspection(w.generation, note="In memory"))
        self.assertEqual(w.doc.inspection.note, "In memory")
        self.assertEqual(self.store.path.read_bytes(), before)
        self.assertTrue(w.recovery_issue)
        self.assertNotIn("Saved", w.status.text())
        with patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Cancel):
            self.assertFalse(w.close())
        self.assertTrue(self.store.path.exists())

    def test_editable_close_keeps_applied_fields_and_attached_inventory(self):
        w = self.window()
        inventory = self.tmp / "Organizer.json"
        raw = core._json(dict(schema=brief.library.SCHEMA, library_id="DESK", revision="1",
            units="mm", tools=[dict(id="a", number=1, label="Slot label", kind="slot",
                                   nominal_diameter=10)]))
        inventory.write_bytes(raw)
        w.inspect_selection("feature:1")
        self.assertTrue(w.attach_inventory(inventory))
        inventory.unlink()
        self.assertEqual(len(list(self.store.root.glob("*.qdraft"))), 1)
        self.assertTrue(w.adjust_inspection(w.generation, note="Double check", product="Fusion"))
        w.show_brief(False)
        w.material.setText("Synthetic label")
        self.assertTrue(w.draft)
        self.assertTrue(w.apply())
        self.assertTrue(w.close())
        self.assertIsNone(self.store.lock)
        data = self.store.claim()
        with patch.object(brief,"reconcile",side_effect=AssertionError("Implicit check")):
            doc, stock, pin, pending = self.store.decode(data, Path(READER), Event())
        self.assertEqual(doc.selection, "feature:1")
        self.assertEqual(doc.material, "Synthetic label")
        self.assertEqual(doc.inspection.note, "Double check")
        self.assertEqual(doc.inspection.product, "Fusion")
        self.assertEqual(stock.raw, raw)
        self.assertIsNone(pending)
        self.assertIsNone(pin)
        self.store.clear()
        self.assertEqual(list(self.store.root.iterdir()), [])

    def test_cancel_or_discard_recovered_edits_without_touching_original(self):
        w = self.window()
        source = brief.encode(w.doc, None)
        self.dest.write_bytes(source)
        w._accept_project(w.doc, self.digest, self.dest, overview=True)
        self.assertFalse(w.dirty)
        self.assertFalse(self.store.path.exists())
        self.assertTrue(w.adjust_inspection(w.generation, note="Unsaved"))
        with patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Cancel):
            w.new()
        self.assertTrue(w.local_copy)
        with patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Discard):
            w.new()
        self.assertFalse(w.doc or self.store.path.exists())
        self.assertEqual(list(self.store.root.iterdir()), [])
        self.assertEqual(self.dest.read_bytes(), source)

    def test_altered_inputs_cannot_be_consumed_or_deleted_on_close(self):
        w = self.window()
        w.inspect_selection("feature:1")
        path, _ = self.store.inputs
        original = self.store.path.read_bytes()
        path.write_bytes(b"changed")
        self.assertFalse(w.close())
        self.assertTrue(w.recovery_issue)
        with self.assertRaises(core.SetupError):
            self.store.clear()
        self.assertEqual(self.store.path.read_bytes(), original)
        self.store.release()
        raw = self.store.claim()
        with self.assertRaises(core.SetupError):
            self.store.decode(raw, Path(READER), Event())
        self.assertEqual(path.read_bytes(), b"changed")

    def test_bad_journal_stays_private_and_blocks_overwrite(self):
        self.store.edit(self.doc, None, None)
        self.store.release()
        self.store.path.write_bytes(b"truncated")
        w = MainWindow(reader_python=Path(READER), recovery=self.store)
        self.addCleanup(w.deleteLater)
        self.assertTrue(w.resume_interrupted())
        self.assertIsNone(w.job)
        self.assertIsNone(w.doc)
        self.assertIn("unreadable", w.alert.text())
        with self.assertRaises(core.SetupError):
            self.store.edit(self.doc, None, None)
        self.assertEqual(self.store.path.read_bytes(), b"truncated")

    def test_retry_not_unlocked_when_retaining_conflict_fails(self):
        w = self.window()
        self.dest.write_bytes(b"another editor")
        self.assertFalse(w.save_to(self.dest, new=True, preview=self.digest))
        first = self.store.path.read_bytes()
        with patch.object(core, "_write_snapshot", side_effect=PermissionError):
            self.assertFalse(w.check_destination())
        self.assertTrue(w.publication)
        self.assertEqual(self.store.path.read_bytes(), first)
        self.assertFalse(w.save_active())
        self.assertTrue(w.check_destination())
        self.assertFalse(w.publication)
        self.assertTrue(w.dirty and w.local_copy)
        self.assertEqual(self.dest.read_bytes(), b"another editor")

"""Document isolation, active ownership and failure boundaries for private drafts."""
from dataclasses import replace
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic
import unittest
from unittest.mock import patch

from PySide6.QtTest import QTest
from tests import legacy_example as starter
from qcam_core import catalog, review_brief as brief, setup_project as core
from qcam_native.qt_compat import QtWidgets as W, Qt
from qcam_native.workspace import MainWindow
from qcam_native.recovery import DraftShelf, Recovery

READER = os.environ.get("QCAM_READER_PYTHON")


@unittest.skipUnless(READER, "Set the local CAD reader")
class DraftTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = W.QApplication.instance() or W.QApplication([])
        cls.doc = starter.create(Path(READER), Event())

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.tmp = Path(directory.name)
        self.shelf = DraftShelf(self.tmp / "Drafts")

    def fresh(self):
        rec = self.shelf.new()
        self.addCleanup(rec.release)
        return rec

    def store(self, doc=None, pin=None):
        rec = self.fresh()
        rec.edit(doc or self.doc, None, pin)
        rec.release()
        return rec

    def claim(self, row):
        rec, raw = self.shelf.open(row)
        self.addCleanup(rec.release)
        return rec, raw

    def window(self):
        w = MainWindow(reader_python=Path(READER), recovery=self.fresh())
        self.addCleanup(w.deleteLater)
        self.addCleanup(lambda: w.recovery.release())
        w._accept_project(self.doc, None, None, "Example", overview=True)
        return w

    def test_identical_inputs_are_not_a_shared_record(self):
        a, b = self.store(), self.store()
        entries, errors = self.shelf.scan()
        self.assertEqual((len(entries),errors), (2,0))
        self.assertEqual(entries[0].title,entries[1].title)
        self.assertNotEqual(a.slot,b.slot)
        self.assertEqual({e.slot for e in entries}, {a.slot, b.slot})
        first,_ = self.claim(entries[0])
        second,_ = self.claim(entries[1])
        self.assertEqual(first.inputs[0].name,second.inputs[0].name)
        self.assertFalse(first.inputs[0].samefile(second.inputs[0]))
        before = second.path.read_bytes()
        first.clear()
        self.assertEqual(second.path.read_bytes(),before)
        second.verify()
        self.assertEqual(self.shelf.scan(),([entries[1]],0))

    def test_changed_revision_and_second_owner_fail_closed(self):
        self.store()
        entry, = self.shelf.scan()[0]
        current,_ = self.claim(entry)
        with self.assertRaises(core.SetupError):
            self.shelf.open(entry)
        current.edit(replace(self.doc,title="Later revision"),None,None)
        current.release()
        with self.assertRaisesRegex(core.SetupError,"changed"):
            self.shelf.open(entry)
        latest, = self.shelf.scan()[0]
        self.assertEqual(latest.title,"Later revision")
        self.claim(latest)[0].verify()

    def test_single_bad_draft_cannot_hide_neighbor_or_be_swapped(self):
        a = self.store()
        b = self.store(replace(self.doc,title="Other"))
        original = b.path.read_bytes()
        b.path.write_bytes(a.path.read_bytes())
        rows, errors = self.shelf.scan()
        self.assertEqual(([row.slot for row in rows],errors),([a.slot],1))
        with self.assertRaises(core.SetupError):
            b.claim()
        b.path.write_bytes(original[:50])
        self.assertEqual(self.shelf.scan(), (rows,1))
        self.claim(rows[0])[0].verify()
        self.assertEqual(b.path.read_bytes(),original[:50])

    @unittest.skipUnless(os.name=="posix","POSIX permissions")
    def test_private_storage_and_rejected_links(self):
        self.assertEqual(self.shelf.scan(),([],0))
        self.assertFalse(self.shelf.root.exists())
        a = self.store()
        for path in (self.shelf.root, a.root, *a.root.iterdir()):
            self.assertFalse(path.lstat().st_mode & 0o077)
        (self.shelf.root/("a"*32)).symlink_to(a.root)
        self.assertEqual(self.shelf.scan()[1],1)
        self.shelf.root.chmod(0o755)
        with self.assertRaises(core.SetupError):
            self.shelf.scan()
        with self.assertRaises(core.SetupError):
            self.store()

    def test_cannot_open_or_publish_inside_another_private_slot(self):
        other = self.store()
        w = self.window()
        w.inspect_selection("feature:1")
        before = other.path.read_bytes()
        self.assertFalse(w.open_path(next(other.root.glob("*.qdraft"))))
        path = other.root / "Foreign.qbrief"
        self.assertFalse(w.save_to(path,new=True,preview=core.digest(brief.encode(w.doc,None))))
        self.assertFalse(path.exists())
        self.assertEqual(other.path.read_bytes(),before)
        self.assertFalse(w.publication)

    def test_unapplied_or_unprotected_changes_cannot_be_set_aside(self):
        w = self.window()
        w.inspect_selection("feature:1")
        w.show_brief(False)
        w.material.setText("Keep me")
        w.new()
        self.assertTrue(w.draft and w.local_copy)
        self.assertIn("Apply",w.alert.text())
        with patch.object(core, "_write_snapshot", side_effect=OSError):
            self.assertTrue(w.apply())
        w.new()
        self.assertTrue(w.doc and w.recovery_issue and w.local_copy)
        self.assertEqual(w.doc.material,"Keep me")
        w.recovery.verify()

    def test_discard_and_cancel_only_touch_the_active_record(self):
        left = self.store()
        old = left.path.read_bytes()
        w = self.window()
        w.inspect_selection("feature:2")
        with patch.object(W.QMessageBox,"question",return_value=W.QMessageBox.Cancel):
            w.discard_draft()
        self.assertTrue(w.local_copy)
        self.assertEqual(len(self.shelf.scan()[0]),2)
        with patch.object(W.QMessageBox,"question",return_value=W.QMessageBox.Discard):
            w.discard_draft()
        self.assertFalse(w.doc)
        self.assertEqual(left.path.read_bytes(),old)
        self.assertEqual([r.slot for r in self.shelf.scan()[0]],[left.slot])

    def test_failed_open_then_successful_switch_preserves_original_lock_and_pin(self):
        w = self.window()
        pin = catalog.Snapshot("1"*32, "2"*32, 2,
            catalog.Details("Insert", "I1", "Organizer", "", "0", "pieces"))
        self.assertTrue(w.switch("catalog") and w.pin_item(pin))
        original = w.recovery
        before = original.path.read_bytes()
        path = self.tmp / "Bad.qbrief"
        path.write_bytes(b"bad")
        self.assertTrue(w.open_path(path))
        end=monotonic()+8
        while w.job and monotonic()<end:
            QTest.qWait(25)
        self.assertIsNone(w.job)
        self.assertIs(original,w.recovery)
        original.verify()
        self.assertEqual(w.pin,pin)
        w._accept_project(replace(self.doc,title="Other"),None,None,"Example",overview=True)
        self.assertFalse(w.pin or w.local_copy or original.lock)
        self.assertNotEqual(original.slot,w.recovery.slot)
        w.inspect_selection("feature:1")
        self.assertEqual(original.path.read_bytes(),before)
        self.assertEqual(len(self.shelf.scan()[0]),2)

    def test_cancel_restoration_releases_only_that_lock_and_ignores_late_result(self):
        first = self.store()
        second = self.store()
        entries, _ = self.shelf.scan()
        w = MainWindow(reader_python=Path(READER), recovery=self.fresh())
        self.addCleanup(w.deleteLater)
        done=Event()
        with patch.object(Recovery,"decode",side_effect=lambda raw,r,c: (c.wait(2),done.set())):
            self.assertTrue(w.resume_interrupted(entries[0]))
            previous=w.ticket
            w.cancel()
            self.assertTrue(done.wait(3))
        w._finish(previous,(self.doc,None,None,None))
        self.assertFalse(w.doc or w.job or w.local_copy)
        self.assertTrue(first.path.exists() and second.path.exists())
        self.claim(entries[0])[0].verify()
        self.claim(entries[1])[0].verify()

    def test_list_reads_journals_without_loading_models_or_destinations(self):
        self.store()
        w = self.window()
        w.inspect_selection("feature:1")
        path = self.tmp/"Unavailable.qbrief"
        path.write_bytes(b"occupied")
        self.assertFalse(w.save_to(path,new=True,preview=core.digest(brief.encode(w.doc,None))))
        w.new()
        self.assertFalse(w.doc or w.publication)
        with patch.object(brief,"reconcile",side_effect=AssertionError("Implicit check")), \
                patch.object(brief,"decode_complete",side_effect=AssertionError("Unexpected model read")):
            rows, errors = self.shelf.scan()
            self.assertEqual(errors,0)
            self.assertEqual([e.status for e in rows],["pending","editing"])
            self.assertTrue(w.resume_interrupted())
            self.assertIsNone(w.job)
            self.assertTrue(w.resume_interrupted(requested=True))
            self.assertEqual(path.read_bytes(),b"occupied")

    def test_same_long_titles_have_independent_keyboard_rows_and_stale_click_refreshes(self):
        doc = replace(self.doc,title="Letter tray "+"W"*60+" east")
        self.store(doc)
        self.store(doc)
        w = MainWindow(reader_python=Path(READER), recovery=self.fresh())
        self.addCleanup(w.deleteLater)
        self.addCleanup(w.hide)
        self.addCleanup(lambda: w.recovery.release())
        self.assertFalse(w.resume_interrupted(requested=True))
        self.assertTrue(w.resume_interrupted())
        w.resize(1024,680)
        w.show()
        QTest.qWait(60)
        a,b=w.home.rows
        for row in (a,b):
            self.assertIn(row.entry.slot[:6],row.accessibleName())
            self.assertIn(doc.title,row.toolTip())
            title=row.lines[0][0]
            self.assertLess(len(title.text()),len(doc.title))
            self.assertTrue(title.text().endswith("east"))
        self.assertNotEqual(a.accessibleName(),b.accessibleName())
        self.claim(a.entry)[0].clear()
        QTest.keyClick(a,Qt.Key_Return)
        QTest.qWait(10)
        self.assertFalse(w.doc or w.job or w.local_copy)
        self.assertIn("changed",w.alert.text())
        self.assertEqual([row.entry.slot for row in w.home.rows],[b.entry.slot])

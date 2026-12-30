"""Run directly with the trusted reader and a public STEP path outside this checkout."""
import argparse
import math
import json
from dataclasses import replace
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Event
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from qcam_core import inspection, setup_project as core, review_brief as brief
from qcam_native.qt_compat import QtWidgets as W, QtCore as C, Qt
from qcam_native.recovery import DraftShelf
from qcam_native.workspace import MainWindow


def app():
    global gui
    gui = W.QApplication.instance() or W.QApplication([])
    gui.setApplicationName("QCAM")
    return gui


def wait(window):
    deadline = time.monotonic()+65
    while window.job:
        gui.processEvents()
        if time.monotonic() > deadline:
            raise RuntimeError("Reader timed out")
        time.sleep(.01)
    gui.processEvents()
    if not window.doc:
        raise AssertionError(window.alert.text())


class Retention(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        app()
        cls.model = core.load(source, reader, Event())[0]

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.shelf = DraftShelf(self.root/"Drafts")
        self.w = MainWindow(reader_python=reader, recovery=self.shelf.new())
        self.addCleanup(lambda: self.w.recovery.release())
        self.record = self.w.recovery
        self.w._accept_project(self.model, None, source, overview=True)

    def edit(self):
        self.assertTrue(self.w.adjust_inspection(self.w.generation, note=source.name))

    def test_accessible_note_updates_review_and_recovery(self):
        # Accessibility writes the field's value without a keyboard edit event.
        field = self.w.brief.quick_note
        field.setText(source.name)
        payload = json.loads(brief.encode(self.w.review_document(), None))["payload"]
        self.assertEqual(payload["inspection"]["note"], source.name)
        self.assertTrue(self.w._check_current())
        self.w.brief.summary()
        field.clear()
        self.assertEqual(self.w.review_document().inspection.note, source.name)
        with patch.object(self.w, "adjust_inspection", return_value=False) as denied:
            self.w.brief.quick_note.clear()
        denied.assert_called_once()
        self.assertEqual(self.w.brief.quick_note.text(), source.name)

    def discard(self):
        with patch.object(W.QMessageBox,"question",return_value=W.QMessageBox.Discard):
            self.w.discard_draft()

    def public_pin(self):
        from qcam_core import catalog
        book,_=catalog.load(Path(os.environ["QCAM_CHECK_CATALOG"]))
        return next(e.current for e in book.entries().values() if not e.archived)

    def replace_interrupted(self, fail):
        """Use an actual catalog revision so the input snapshot changes."""
        self.edit()
        sibling=self.shelf.new()
        sibling.edit(self.w.doc,None,None)
        target=self.root/'Review.qbrief'
        target.write_bytes(brief.encode(self.w.doc,None))
        watched=[sibling.path,sibling.inputs[0],target]
        sibling.release()
        before=[(core.part._stamp(p.stat()),core.digest(p.read_bytes())) for p in watched]
        pin=self.public_pin()
        with patch.object(core, "_write_snapshot",side_effect=fail):
            self.assertTrue(self.w.switch("catalog") and self.w.pin_item(pin))
        self.assertTrue(self.w.recovery_issue)
        self.discard()
        if self.shelf.retained():
            self.w.cleanup_button.click()
        self.assertFalse(list(self.record.root.glob("*.qdraft")))
        self.assertFalse(self.record.path.exists())
        self.assertFalse(self.shelf.retained())
        self.assertFalse(self.w.doc)
        self.assertEqual([e.slot for e in self.shelf.scan()[0]],[sibling.slot])
        self.assertEqual(before,[(core.part._stamp(p.stat()),core.digest(p.read_bytes())) for p in watched])
        self.w._accept_project(self.model,None,source,overview=True)
        self.edit()
        self.assertTrue(self.w._check_current())

    def test_replacement_cleanup_record_unwritable(self):
        write=core._write_snapshot
        def fail(path,*args):
            if path==self.record.marker:
                raise OSError("Cannot create a cleanup record")
            return write(path,*args)
        self.replace_interrupted(fail)

    def test_replacement_lost_input_acknowledgement(self):
        write=core._write_snapshot
        def fail(path,*args):
            result=write(path,*args)
            if path.suffix==".qdraft":
                raise OSError("Input acknowledgement lost")
            return result
        self.replace_interrupted(fail)

    def test_lost_first_input_acknowledgement(self):
        write=core._write_snapshot
        def fail(path,*args):
            result=write(path,*args)
            if path.suffix==".qdraft":
                raise OSError("Input acknowledgement lost")
            return result
        with patch.object(core,"_write_snapshot",side_effect=fail):
            self.edit()
        self.assertTrue(self.w.recovery_issue)
        self.assertEqual(list(self.record.root.glob("*.qdraft")),[])
        self.assertEqual(self.shelf.scan(),([],0))
        self.assertTrue(self.w.adjust_inspection(self.w.generation,note=self.model.primary.key))
        self.assertTrue(self.w._check_current())
        self.discard()

    def test_explicit_discard_requires_a_durable_decision(self):
        self.edit()
        original=self.record.path.read_bytes()
        with patch.object(core,"_write_snapshot",side_effect=OSError("No marker")):
            self.discard()
        self.assertTrue(self.w.doc and self.w.local_copy)
        self.assertEqual(self.record.path.read_bytes(),original)
        self.assertTrue(self.w._check_current())
        self.assertIn("discard",self.w.alert.text().lower())
        self.discard()
        self.assertFalse(self.w.doc)
        self.assertEqual(self.shelf.scan(),([],0))

    def test_exact_save_when_cleanup_record_cannot_be_created(self):
        self.edit()
        target=self.root/"Review.qbrief"
        expected=core.digest(brief.encode(self.w.review_document(),None))
        with patch.object(self.record,"_retire",side_effect=OSError("No cleanup record")):
            self.assertTrue(self.w.save_to(target,new=True,preview=expected))
        self.assertFalse(self.w.dirty or self.w.publication)
        self.assertEqual(self.shelf.scan()[0][0].status,"pending")
        self.assertFalse(self.w.cleanup_button.isHidden())
        stamp=core.part._stamp(target.stat())
        with patch.object(brief,"save",side_effect=AssertionError("Repeat write")):
            self.w.cleanup_button.click()
        self.assertTrue(self.w.cleanup_button.isHidden())
        self.assertEqual(stamp,core.part._stamp(target.stat()))
        self.assertEqual(expected,core.digest(target.read_bytes()))
        self.assertEqual(self.shelf.scan(),([],0))

    def test_switch_retry_preserves_replaced_file(self):
        self.edit()
        old=self.record.inputs[0]
        pin=self.public_pin()
        with patch.object(self.record,"_remove_input",side_effect=OSError("Busy")):
            self.assertTrue(self.w.switch("catalog") and self.w.pin_item(pin))
        self.assertEqual(self.shelf.retained(),[self.record.slot])
        original=old.with_suffix(".original")
        old.rename(original)
        old.write_bytes(original.read_bytes())
        old.chmod(0o600)
        self.w.cleanup_button.click()
        self.assertEqual(self.shelf.retained(),[self.record.slot])
        self.assertTrue(old.exists() and original.exists() and self.w.local_copy)
        self.assertTrue(self.w.alert.text())
        self.discard()
        self.assertTrue(self.w.doc and self.w.local_copy)
        self.assertEqual(old.read_bytes(),original.read_bytes())

    def test_first_journal_lost_sync(self):
        record = self.record
        sync = record._sync
        def after_write():
            if record.path.exists():
                raise OSError("Lost journal acknowledgement")
            sync()
        with patch.object(record, "_sync", after_write):
            self.edit()
        self.assertTrue(self.w.local_copy)
        self.discard()
        self.assertIsNone(self.w.doc)
        self.assertFalse(record.path.exists())
        self.assertNotEqual(self.w.recovery.slot, record.slot)
        self.w._accept_project(self.model, None, source, overview=True)
        self.edit()
        self.assertTrue(self.w._check_current())

    def test_confirmed_save_survives_unlink_failure(self):
        self.edit()
        target = self.root/"Review.qbrief"
        expected = core.digest(brief.encode(self.w.doc, None))
        with patch.object(self.record, "_remove_input", side_effect=OSError("Busy")):
            saved = self.w.save_to(target, new=True, preview=expected)
        self.assertEqual(brief.reconcile(target, expected), "published")
        self.assertTrue(saved)
        self.assertFalse(self.w.dirty)
        self.assertFalse(self.w.publication)
        self.assertTrue(self.w.close())
        shelf = DraftShelf(self.shelf.root)
        self.assertEqual(shelf.scan(), ([],0))
        self.assertEqual(shelf.retained(), [self.record.slot])
        with patch.object(brief, "save", side_effect=AssertionError("No repeat publication")):
            shelf.retry(self.record.slot)
        self.assertEqual(shelf.retained(), [])
        self.assertEqual(core.digest(target.read_bytes()), expected)

    def test_save_confirmation_after_recheck_and_cleanup_failure(self):
        self.edit()
        target=self.root/"Review.qbrief"
        expected=core.digest(brief.encode(self.w.doc,None))
        write=core._write_snapshot
        def interrupt(path,*args):
            result=write(path,*args)
            if path==target:
                raise OSError("Lost acknowledgement")
            return result
        with patch.object(core,"_write_snapshot",side_effect=interrupt):
            self.assertFalse(self.w.save_to(target,new=True,preview=expected))
        self.assertTrue(self.w.publication)
        before=core.part._stamp(target.stat())
        with patch.object(self.record,"_remove_input",side_effect=OSError("Busy")):
            self.assertTrue(self.w.check_destination())
        self.assertFalse(self.w.publication or self.w.dirty)
        self.assertFalse(self.w.cleanup_button.isHidden())
        self.w.cleanup_button.click()
        self.assertTrue(self.w.cleanup_button.isHidden())
        self.assertEqual(core.part._stamp(target.stat()),before)

    def test_pin_replacement_after_failed_sync(self):
        if not os.environ.get("QCAM_CHECK_CATALOG"):
            self.fail("Set QCAM_CHECK_CATALOG to an existing public inventory.")
        from qcam_core import catalog
        book,_=catalog.load(Path(os.environ["QCAM_CHECK_CATALOG"]))
        pin=next(e.current for e in book.entries().values() if not e.archived)
        self.edit()
        before=self.record.path.read_bytes()
        with patch.object(self.record,"_sync",side_effect=OSError("Input sync failed")):
            self.assertTrue(self.w.switch("catalog") and self.w.pin_item(pin))
        self.assertEqual(self.record.path.read_bytes(),before)
        self.assertTrue(self.w.recovery_issue)
        self.assertTrue(self.w.adjust_inspection(self.w.generation,note=self.model.primary.key))
        self.assertTrue(self.w._check_current())
        self.discard()
        self.assertFalse(list(self.record.root.glob("*.qdraft")))
        self.assertFalse(self.w.doc)

    def test_failed_input_sync_leaves_no_snapshot(self):
        with patch.object(self.record, "_sync", side_effect=OSError("Input sync failed")):
            self.edit()
        self.assertTrue(self.w.recovery_issue)
        self.assertFalse(list(self.record.root.glob("*.qdraft")))
        self.assertTrue(self.w.adjust_inspection(self.w.generation, note=self.model.primary.key))
        self.discard()
        self.assertFalse(list(self.record.root.glob("*.qdraft")))

    def test_interrupted_discard_is_visible_and_retryable(self):
        self.edit()
        sibling = self.shelf.new()
        sibling.edit(self.w.doc, None, None)
        before = sibling.path.read_bytes()
        sibling.release()
        path = self.record.inputs[0]
        with patch.object(self.record, "_remove_input", side_effect=OSError("Busy")):
            self.discard()
        self.assertTrue(path.exists())
        self.assertFalse(self.w.cleanup_button.isHidden())
        self.assertTrue(self.w.alert.text())
        self.w.cleanup_button.click()
        self.assertFalse(path.exists())
        self.assertEqual(sibling.path.read_bytes(),before)
        self.assertFalse(self.w.doc)
        self.assertNotEqual(self.w.recovery.slot,self.record.slot)

    def test_unrelated_replacement_survives_retry(self):
        self.edit()
        target = self.record.inputs[0]
        with patch.object(self.record, "_remove_input", side_effect=OSError("Busy")):
            self.discard()
        target.rename(target.with_suffix(".original"))
        target.symlink_to(source)
        with self.assertRaises((ValueError,OSError)):
            self.shelf.retry(self.record.slot)
        self.assertTrue(target.is_symlink())
        self.assertTrue(source.is_file())


    def test_private_record_never_replaces_a_competing_file(self):
        src=self.root/"source"
        dst=self.root/"Review.json"
        value=core._json(self.model.settings())
        src.write_bytes(value)
        dst.write_bytes(value)
        before=core.part._stamp(dst.stat())
        with self.assertRaises(FileExistsError):
            core._install_private_record(src,dst)
        self.assertEqual((src.read_bytes(),dst.read_bytes()),(value,value))
        self.assertEqual(core.part._stamp(dst.stat()),before)

    def check_retry_io_error(self, path):
        import errno
        original = os.lstat
        hit = []
        def fail_once(name, *args, **kwargs):
            if not hit and os.fspath(name) == str(path):
                hit.append(name)
                raise OSError(errno.EIO, "Cannot read draft metadata")
            return original(name, *args, **kwargs)

        record = self.record
        before = {p: (core.part._stamp(p.stat()), p.read_bytes())
                  for p in record.root.iterdir() if p.is_file()}
        self.assertIn(path, before)
        self.assertIn(record.marker, before)
        # lexists calls os.lstat, while Path.lstat normally uses os.stat.
        with patch.object(os, "lstat", fail_once), patch.object(Path, "lstat", fail_once):
            with self.assertRaises((OSError, ValueError)):
                self.shelf.retry(record.slot)
        self.assertEqual(len(hit), 1)
        self.assertEqual(before, {p: (core.part._stamp(p.stat()), p.read_bytes())
                                  for p in record.root.iterdir() if p.is_file()})
        self.assertEqual(self.shelf.retained(), [record.slot])
        self.shelf.retry(record.slot)
        self.assertFalse(self.shelf.retained())

    def test_unreadable_journal_keeps_live_input(self):
        r = self.record
        with patch.object(r, "finish_cleanup", side_effect=OSError("Interrupted")):
            self.edit()
        self.assertTrue(self.w.recovery_issue)
        identity, inputs = r.identity, r.inputs
        r.release()
        self.check_retry_io_error(r.path)
        entries, failed = self.shelf.scan()
        self.assertEqual((len(entries), failed), (1, 0))
        restored, _ = self.shelf.open(entries[0])
        try:
            restored.verify()
            self.assertEqual((restored.identity, restored.inputs), (identity, inputs))
        finally:
            restored.release()

    def test_unreadable_retired_input_keeps_cleanup_marker(self):
        self.edit()
        r = self.record
        path = r.inputs[0]
        target = self.root / "Review.qbrief"
        expected = brief.encode(self.w.doc, None)
        with patch.object(r, "_remove_input", side_effect=OSError("Busy")):
            self.assertTrue(self.w.save_to(target, new=True, preview=core.digest(expected)))
        self.check_retry_io_error(path)
        self.assertFalse(path.exists() or r.path.exists())
        self.assertEqual(target.read_bytes(), expected)

    def test_discard_after_two_failed_journal_readbacks(self):
        r = self.record
        read = type(r)._read
        failures = []
        def unreadable(record, path, limit):
            if path == r.path:
                failures.append(path)
                raise OSError("Journal unavailable")
            return read(record, path, limit)

        with patch.object(type(r), "_read", unreadable):
            self.edit()
            self.assertEqual(len(failures), 2)
            self.assertTrue(self.w.recovery_issue and r.path.is_file())
        sibling = self.shelf.new()
        sibling.edit(self.w.doc, None, None)
        paths = (sibling.path, sibling.inputs[0])
        sibling.release()
        before = [(core.part._stamp(p.stat()), p.read_bytes()) for p in paths]
        with patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Discard):
            with patch.object(type(r), "_read", unreadable):
                self.w.new()
            self.assertTrue(self.w.doc and r.path.exists())
            self.assertEqual(len(list(r.root.glob("*.qdraft"))), 1)
            self.w.new()
        self.assertIsNone(self.w.doc)
        self.assertNotEqual(self.w.recovery.slot, r.slot)
        self.assertFalse(r.path.exists() or r.marker.exists() or list(r.root.glob("*.qdraft")))
        self.assertEqual(before, [(core.part._stamp(p.stat()), p.read_bytes()) for p in paths])
        self.assertEqual([e.slot for e in self.shelf.scan()[0]], [sibling.slot])


PLATE = "step:7d339d45bc1b8324045a3fe8a59feb29a4a74ea79a6fd9fe31d2c618ea7a1911"


class MeasureReview(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        app()
        cls.model = core.load(source,reader,Event())[0]
        cls.body = cls.model.primary
        cls.keys = tuple(inspection.anchors(cls.body))
        if len(cls.keys)<2:
            raise AssertionError("Choose a public STEP with at least two recognized centers.")

    def test_measurement_axes_and_reverse(self):
        body = self.body
        a,b = self.keys[0],self.keys[-1]
        pin = inspection.Spacing.make(body,a,b)
        x,y = (body.index.items[k].center_mm for k in (a,b))
        for mode in inspection.PLANES:
            axes = range(3) if mode=="3D" else ["XYZ".index(c) for c in mode]
            result = replace(pin,plane=mode).resolve(body)
            self.assertAlmostEqual(result["value"],sum((x[n]-y[n])**2 for n in axes)**.5)
            reverse = replace(pin,plane=mode,start=b,end=a).resolve(body)
            self.assertEqual(result["value"],reverse["value"])
            self.assertEqual(result["delta_mm"],[-v for v in reverse["delta_mm"]])
        if body.key == PLATE:
            self.assertEqual(len(self.keys),29)
            self.assertAlmostEqual(inspection.Spacing.make(body,"feature:0","feature:4").resolve(body)["value"],96)
            pairs=[(a,b) for i,a in enumerate(self.keys) for b in self.keys[i+1:]
                   if math.dist(body.index.items[a].center_mm[:2],body.index.items[b].center_mm[:2])<1e-8]
            self.assertTrue(pairs)
            zero = inspection.Spacing.make(body,*pairs[0],plane="XY")
            self.assertAlmostEqual(zero.resolve(body)["value"],0)
            self.assertGreater(replace(zero,plane="3D").resolve(body)["value"],1)
            # Preserve a valid zero alongside 23 different directed measurements.
            pins=(replace(zero,name="Same XY"),)+tuple(
                inspection.Spacing.make(body,self.keys[0],key) for key in self.keys[1:24])
            full=inspection.Inspection(pins=pins,explicit_measurements=True)
            restored=inspection.Inspection.restore(full.record())
            self.assertEqual(restored.pins,pins)
            self.assertAlmostEqual(restored.pins[0].resolve(body)["value"],0)
            extra=inspection.Spacing.make(body,self.keys[0],self.keys[24])
            with self.assertRaises(core.SetupError):
                replace(restored,pins=pins+(extra,))

    def test_reject_different_identity_and_invalid_records(self):
        state = inspection.Inspection()
        self.assertNotIn("pins",state.record())
        self.assertEqual(inspection.Inspection.restore(state.record()),state)
        pin = inspection.Spacing.make(self.body,*self.keys[:2])
        current=replace(state,pins=(pin,))
        self.assertEqual(inspection.Inspection.restore(current.record()),current)
        for value in (None,[],[None],[dict(current.record()["pins"][0],value=0)]):
            with self.assertRaises(core.SetupError):
                inspection.Inspection.restore(dict(state.record(),pins=value))
        with self.assertRaises(core.SetupError):
            replace(pin,end=pin.start)
        with self.assertRaises(core.SetupError):
            replace(current,pins=(pin,pin))
        for altered in (replace(pin,geometry=self.body.key[5:]),replace(pin,end="feature:999999")):
            with self.assertRaises(core.SetupError):
                replace(self.model,inspection=replace(state,pins=(altered,)))
        if other:
            with self.assertRaises(core.SetupError):
                replace(pin,source="step:"+core.digest(other.read_bytes())).resolve(self.body)

    def test_rederive_values_in_receipt(self):
        pin=inspection.Spacing.make(self.body,*self.keys[:2])
        doc=replace(self.model,inspection=inspection.Inspection(pins=(pin,)))
        obj=json.loads(brief.encode(doc,None))
        obj["payload"]["evidence"]["inspection"]["view"]["measurements"][0]["value"]+=1
        obj["sha256"]=core.digest(core._json(obj["payload"]))
        with self.assertRaises(core.SetupError):
            brief.decode_complete(core._json(obj)+b"\n",reader,Event())

    def test_measure_with_mouse_keyboard_and_reopen(self):
        from PySide6.QtTest import QTest
        with TemporaryDirectory() as temp:
            root=Path(temp)
            shelf=DraftShelf(root/"Drafts")
            def window():
                win=MainWindow(reader_python=reader,recovery=shelf.new())
                self.addCleanup(lambda:win.recovery.release())
                win.resize(1024,680)
                win.show()
                win.activateWindow()
                QTest.qWait(50)
                return win
            def shot(name):
                QTest.qWait(45)
                self.assertLessEqual(w.width(),1440)
                if views:
                    self.assertTrue(w.grab().save(str(views/(name+".png"))))
            def press(widget):
                self.assertTrue(widget.isVisible(),widget.accessibleName())
                self.assertTrue(widget.isEnabled(),widget.accessibleName())
                QTest.mouseClick(widget,Qt.LeftButton)
                gui.processEvents()
            def check_sections():
                view=w.viewport
                original=view._display_mesh()
                volume=self.body.mesh["volume"]
                bounds=self.body.mesh["bounds"]
                for axis,name in enumerate("XYZ"):
                    if name=="Z":
                        press(w.inspector_button)
                        self.assertFalse(w.brief.isVisible())
                    field=w.tools.section
                    self.assertTrue(field.isVisible() and field.isEnabled())
                    QTest.keyClick(field,Qt.Key_Down)
                    gui.processEvents()
                    self.assertEqual(w.doc.inspection.section,name)
                    self.assertTrue(w.tools.visibility.isVisible())
                    self.assertIn("Open section    "+name,w.tools.visibility.text())
                    middle=(bounds[axis]+bounds[axis+3])/2
                    side=-1 if name=="Y" else 1
                    self.assertEqual(view.plane,(axis,middle,side))
                    cut=view._display_mesh()
                    offsets=[side*(cut.xyz[i][axis]-middle) for i in cut.triangles]
                    self.assertLess(min(offsets),0)
                    self.assertAlmostEqual(max(offsets),0)
                    self.assertEqual(w.doc.primary.mesh["volume"],volume)
                    self.assertEqual(w.brief.data["geometry"]["volume_mm3"],volume)
                    self.assertEqual(w.doc.inspection.pins,(pin,))
                    self.assertTrue(w.doc.primary.raw==self.body.raw==source.read_bytes())
                    if name=="Y" and w.width()==1024:
                        shot("07-section")
                # A failed replacement must leave even the hidden, edited review intact.
                broken=root/"Incomplete.stp"
                broken.write_bytes(self.body.raw[:64])
                before,record=w.doc,w.recovery
                draft=record.path.read_bytes()
                self.assertTrue(w.open_path(broken,preview=True))
                wait(w)
                self.assertTrue(w.alert.isVisible())
                self.assertIn("complete",w.alert.text())
                self.assertIs(w.doc,before)
                self.assertIs(w.recovery,record)
                self.assertTrue(record.path.read_bytes()==draft and w._check_current())
                self.assertFalse(w.brief.isVisible())
                self.assertEqual(view.plane,(axis,middle,side))
                press(w.tools.reset)
                self.assertIsNone(w.doc.inspection.section)
                self.assertIsNone(view.plane)
                self.assertIs(view._display_mesh(),original)
                self.assertFalse(w.tools.visibility.isVisible())
                self.assertEqual(view.measurement,pin.resolve(self.body))
                self.assertTrue(w.doc.primary.raw==self.body.raw==source.read_bytes())
                self.assertEqual(w.doc.primary.mesh["volume"],volume)
                press(w.inspector_button)
                self.assertTrue(w.brief.isVisible())
            w=window()
            self.assertTrue(w.home_open.isVisible())
            shot("01-home")
            self.assertTrue(w.open_path(source,preview=True))
            wait(w)
            self.assertTrue(w.brief_active)
            self.assertFalse(w.dirty)
            self.assertEqual(w.doc.primary.key,self.body.key)
            self.assertEqual(w.brief.data["inspection"]["view"]["measurements"],[])
            shot("02-brief")
            self.assertEqual(w.size(),C.QSize(1024,680))
            if self.body.key==PLATE:
                summary=w.brief.rows["geometry"].accessibleName()
                self.assertIn("12,629.461 mm³",summary)
                self.assertIn(f'{len(self.body.mesh["faces"])} faces',summary)
                self.assertEqual(sorted(round(n,6) for n in w.brief.data["geometry"]["size_mm"]),[2.5,48,144])
            press(w.brief.rows["reference"])
            self.assertIn("Opened file\n"+source.name,w.brief.explanation.toPlainText())
            if self.body.key==PLATE:
                self.assertTrue(w.brief.different)
                self.assertIn("1104-0005-0144 rev1.STEP",w.brief.explanation.toPlainText())
            renamed=root/"Renamed.stp"
            renamed.write_bytes(self.body.raw)
            checks=[(source,"Exact byte match"),(renamed,"Exact byte match")]
            if other:
                same_name=root/source.name
                same_name.write_bytes(other.read_bytes())
                checks.extend((p,"Different file contents") for p in (other,same_name))
            before=w.doc
            for path,outcome in checks:
                with patch.object(W.QFileDialog,"getOpenFileName",return_value=(str(path),"")):
                    press(w.brief.compare)
                self.assertIn(outcome,w.brief.verification.text())
                self.assertTrue(w.brief.verification.isVisible())
                self.assertIs(w.doc,before)
                self.assertFalse(w.dirty)
            shot("03-source")
            QTest.keyClick(w.brief.compare, Qt.Key_Escape)
            self.assertEqual(w.brief.page,"summary")
            if self.body.key==PLATE:
                press(w.brief.rows["group0"])
                hole=w.brief.trace()["feature"]
                self.assertEqual(hole["kind"],"Through hole")
                self.assertEqual(w.doc.selection,hole["key"])
                self.assertEqual(w.viewport._faces,set(hole["face_ids"]))
                QTest.keyClick(w.brief.items,Qt.Key_Escape)
            press(w.brief.rows["faces"])
            self.assertEqual(w.brief.items.count(),len(self.body.mesh["faces"]))
            w.brief.search.setText("no matching face")
            self.assertFalse(w.brief.trace_button.isEnabled())
            self.assertFalse(w.viewport._faces)
            self.assertIsNone(w.viewport.bore)
            self.assertNotIn("surface",w.brief.trace())
            before=w.doc
            w.brief.on_action()
            self.assertIs(w.doc,before)
            self.assertEqual(w.brief.page,"faces")
            if self.body.key==PLATE:
                wall=hole["face_ids"][0]
                w.brief.search.setText(f"Face {wall+1}")
                self.assertEqual(w.brief.trace()["surface"]["number"],wall+1)
                self.assertEqual(w.doc.selection,f"face:{wall}")
                self.assertEqual(w.viewport._faces,{wall})
                self.assertIn(hole["label"],w.brief.explanation.toPlainText())
            w.brief.search.setText("plane")
            self.assertTrue(w.brief.trace_button.isEnabled())
            self.assertEqual(w.brief.trace()["surface"]["kind"],"Plane")
            self.assertTrue(w.doc.selection.startswith("face:"))
            if self.body.key==PLATE:
                self.assertIn("No recognized feature on this face",w.brief.explanation.toPlainText())
                self.assertIsNone(w.doc.primary.index.items[w.doc.selection].center_mm)
                self.assertFalse(w.brief.from_here.isVisible())
            shot("03b-surfaces")
            QTest.keyClick(w.brief.search, Qt.Key_Escape)
            self.assertEqual(w.brief.page,"summary")
            press(w.brief.rows["group0"])
            QTest.keyClick(w.brief.items,Qt.Key_Down)
            shot("04-feature")
            press(w.brief.from_here)
            tool=w.tools.pair
            self.assertEqual(tool.a.currentData(),w.doc.selection)
            QTest.keyClick(tool.b, Qt.Key_Escape)
            self.assertFalse(tool.active)
            self.assertFalse(w.doc.inspection and w.doc.inspection.pins)
            w.brief.summary()
            press(w.inspector_button)
            self.assertFalse(w.brief.isVisible())
            w.viewport.setFocus()
            QTest.keyClick(w.viewport,Qt.Key_M)
            QTest.qWait(35)
            self.assertTrue(tool.active)
            ends=(self.keys[0], self.keys[4] if len(self.keys)>4 else self.keys[1])
            def hit(key):
                QTest.qWait(45)
                pos=w.viewport._model_point(w.doc.primary.index.items[key].center_mm)
                QTest.mouseClick(w.viewport,Qt.LeftButton,pos=pos.toPoint())
                gui.processEvents()
            hit(ends[0])
            self.assertEqual(tool.a.currentData(),ends[0])
            hit(ends[0])
            self.assertIsNone(tool.b.currentData())
            hit(ends[1])
            self.assertEqual(tool.b.currentData(),ends[1])
            self.assertTrue(tool.pin.isEnabled())
            self.assertFalse(tool.cancel.geometry().intersects(tool.plane.geometry()))
            press(tool.swap)
            self.assertEqual(tool.a.currentData(),ends[1])
            press(tool.swap)
            tool.plane.setFocus()
            QTest.keyClick(tool.plane,Qt.Key_End)
            if tool.plane.currentData()!="YZ":
                tool.plane.setCurrentIndex(tool.plane.findData("YZ"))
            self.assertEqual(tool.plane.currentData(),"YZ")
            self.assertFalse(w.save_receipt_as())
            self.assertIn("Pin",w.alert.text())
            w.message()
            tool.name.setFocus()
            QTest.keyClicks(tool.name,"Outer centers")
            shot("05-measure")
            QTest.keyClick(tool.name,Qt.Key_Return)
            gui.processEvents()
            self.assertFalse(tool.active)
            expected=w.doc.inspection.pins[0]
            self.assertEqual((expected.start,expected.end),ends)
            self.assertEqual(expected.name,"Outer centers")
            self.assertEqual(expected.plane,"YZ")
            self.assertTrue(w.local_copy)
            press(w.inspector_button)
            self.assertTrue(w.brief.isVisible())
            shot("06-pinned")
            press(w.brief.rows["pin0"])
            tool.name.setText("Outer hole centers")
            press(tool.pin)
            pin=w.doc.inspection.pins[0]
            self.assertEqual(pin.name,"Outer hole centers")
            press(w.tools.measure)
            tool.a.setFocus()
            QTest.keyClick(tool.a,Qt.Key_Down)
            QTest.keyClick(tool.b,Qt.Key_Down)
            QTest.keyClick(tool.b,Qt.Key_Down)
            self.assertEqual(tool.a.currentData(),self.keys[0])
            self.assertEqual(tool.b.currentData(),self.keys[1])
            press(tool.pin)
            self.assertEqual(len(w.doc.inspection.pins),2)
            press(w.brief.rows["pin0"])
            press(tool.remove)
            self.assertEqual(w.doc.inspection.pins,(pin,))
            press(w.tools.annotations)
            self.assertIsNone(w.viewport.measurement)
            press(w.tools.annotations)
            check_sections()
            w.brief.quick_note.setFocus()
            QTest.keyClicks(w.brief.quick_note,"Model "+source.stem)
            self.assertEqual(w.doc.inspection.note,"Model "+source.stem)
            self.assertFalse(tool.active)
            self.assertTrue(w._check_current())
            w.new()
            self.assertIsNone(w.doc)
            if other:
                self.assertTrue(w.open_path(other,preview=True))
                wait(w)
                self.assertTrue(w.adjust_inspection(w.generation,note=other.name))
                self.assertFalse(w.doc.inspection.pins)
                w.new()
                self.assertEqual(len(w.home.rows),2)
                shot("08-drafts")
            self.assertTrue(w.close())
            w=window()
            row=next(r for r in w.home.rows if r.entry.source==self.body.key)
            QTest.keyClick(row, Qt.Key_Return)
            wait(w)
            self.assertEqual(w.doc.inspection.pins,(pin,))
            self.assertTrue(w._check_current())
            self.assertFalse(w.recovery_issue)
            w.resize(1440,900)
            gui.processEvents()
            self.assertEqual(w.size(),C.QSize(1440,900))
            tool=w.tools.pair
            press(w.brief.rows["pin0"])
            self.assertTrue(tool.active)
            self.assertFalse(tool.cancel.geometry().intersects(tool.plane.geometry()))
            QTest.keyClick(tool.cancel,Qt.Key_Escape)
            self.assertFalse(tool.active)
            check_sections()
            shot("09-resume")
            digest=core.digest(brief.encode(w.doc,w.stock,w.pin))
            dest=root/"Review.qbrief"
            self.assertTrue(w.save_to(dest,new=True,preview=digest),w.alert.text())
            self.assertEqual(digest,core.digest(dest.read_bytes()))
            self.assertFalse(w.dirty)
            self.assertEqual(len(shelf.scan()[0]),int(bool(other)))
            self.assertTrue(w.close())
            moved=root/"Reopened.qbrief"
            dest.rename(moved)
            w=window()
            self.assertTrue(w.open_path(moved,preview=True))
            wait(w)
            self.assertEqual(w.doc.inspection.pins,(pin,))
            self.assertEqual(digest,core.digest(brief.encode(w.doc,w.stock,w.pin)))
            self.assertEqual(w.viewport.measurement,pin.resolve(self.body))
            self.assertFalse(w.dirty)
            shot("10-reopen")
            self.assertTrue(w.close())
            if views:
                with (views/"Review.qbrief").open("xb") as out:
                    out.write(moved.read_bytes())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("step", type=Path)
    parser.add_argument("--second",type=Path)
    parser.add_argument("--views",type=Path)
    args = parser.parse_args()
    other = args.second
    views = args.views
    if views:
        if views.resolve().is_relative_to(ROOT):
            parser.error("Use an empty location outside this checkout.")
        views.mkdir(mode=0o700)
    source = args.step.absolute()
    reader = Path(os.environ["QCAM_READER_PYTHON"])
    program=unittest.main(argv=[sys.argv[0]], verbosity=2, exit=False)
    result=program.result
    if not result.wasSuccessful() or result.skipped or result.testsRun<12:
        raise SystemExit(1)
    print("PASS",result.testsRun,"real-file tests")

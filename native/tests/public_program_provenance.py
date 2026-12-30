"""Original-byte producer evidence. The public license exercises inert text handling only."""
import argparse
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from qcam_core import program_provenance as metadata
from qcam_core.mill_source import Session

LICENSE = ROOT / "LICENSE"
LICENSE_SHA256 = "5ec746069737e5fa2fff6d3e7cab84c1bd220ebdc1b0c8e54559f6d022cf9baa"
LABELS = dict(producer="QCAM", evidence="Public license notice")
VIEWS = None


class DeclarationTests(unittest.TestCase):
    def setUp(self):
        self.session = Session()
        self.session.open(LICENSE)
        self.original = self.session.original
        self.assertEqual(self.original.digest, LICENSE_SHA256)
        self.record = metadata.declare(self.original, **LABELS)
        self.data = metadata.pack(self.record, self.original)

    def test_open_bytes_only_and_reversible_working_applicability(self):
        self.assertEqual(metadata.unpack(self.data, self.original), self.record)
        self.assertFalse(self.record.release or self.record.post or self.record.revision or self.record.settings)
        self.assertNotIn(self.original.data[:11], self.data)
        self.assertNotIn(str(ROOT).encode(), self.data)
        self.assertEqual(json.loads(self.data)["source_sha256"], LICENSE_SHA256)
        self.session.replace(self.session.revision, 0, 0, " ")
        self.assertFalse(self.record.matches(self.session.working))
        self.assertTrue(self.record.matches(self.original))
        with self.assertRaises(ValueError):
            metadata.unpack(self.data, self.session.working)
        with self.assertRaises(ValueError):
            metadata.pack(self.record, replace(self.original, data=self.session.working.data))
        self.session.undo(self.session.revision)
        self.assertTrue(self.record.matches(self.session.working))
        self.session.redo(self.session.revision)
        self.assertFalse(self.record.matches(self.session.working))

    def test_required_optional_labels_and_bounds(self):
        fields = {k: "a" * v for k, v in metadata.LIMITS.items()}
        fields["producer"] = "Café"
        record = metadata.declare(self.original, **fields)
        self.assertEqual(metadata.unpack(metadata.pack(record, self.original), self.original), record)
        for field, value in (("producer", ""), ("evidence", ""), ("evidence", "\n"),
                             ("release", " prefixed"), ("revision", 0), ("post", "/local/path"),
                             ("evidence", "bad\u202ename"), ("settings", "two\u2028lines"),
                             ("settings", "x" * (metadata.LIMITS["settings"] + 1))):
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                metadata.declare(self.original, **{**LABELS, field: value})

    def test_rejects_stale_unsupported_and_noncanonical_labels(self):
        raw = self.data
        changed = raw.replace(b"QCAM", b"qcam")
        for invalid in (b"", raw + b" ", raw[:-1], b"\xff", b"0" * (metadata.MAX_BYTES + 1),
                        b'{"producer":"QCAM",' + raw[1:], b'{"verified":true,' + raw[1:], changed,
                        raw.replace(b"producer/1", b"producer/2"),
                        raw.replace(b'"release":""', b'"release":null'), b"[" * 1500 + b"]" * 1500):
            with self.subTest(size=len(invalid)), self.assertRaises(ValueError):
                metadata.unpack(invalid, self.original)


class ProducerPanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtTest import QTest
        from qcam_native.program_panel import ProgramPanel
        from qcam_native.program_provenance import ProducerDialog
        from qcam_native.qt_compat import Qt, QtCore, QtWidgets
        from qcam_native.studio import STYLE
        cls.QTest, cls.Qt, cls.C, cls.W = QTest, Qt, QtCore, QtWidgets
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        cls.Panel, cls.Dialog, cls.style = ProgramPanel, ProducerDialog, STYLE

    def setUp(self):
        self.raw = LICENSE.read_bytes()
        self.assertEqual(sha256(self.raw).hexdigest(), LICENSE_SHA256)
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "QCAM.txt"
        self.source.write_bytes(self.raw)
        self.path = self.root / "Public record.qproducer"

    def panel(self, width=940, height=560, parent=None):
        panel = self.Panel(parent)
        self.addCleanup(panel.deleteLater)
        self.addCleanup(panel.close)
        panel.setObjectName("paper")
        panel.setStyleSheet(self.style)
        panel.resize(width, height)
        panel.show()
        self.app.processEvents()
        self.assertFalse(panel.producer_button.isEnabled())
        self.assertTrue(panel.open_path(self.source))
        self.assertLessEqual(panel.width(), width)
        self.assertLessEqual(panel.height(), height)
        self.assertIsNone(panel.declaration)
        self.assertIn("unknown", panel.producer_scope.text().lower())
        return panel

    def enter(self, dialog):
        for name, value in LABELS.items():
            field = dialog.fields[name]
            field.setFocus()
            self.QTest.keyClicks(field, value)

    def capture(self, widget, name):
        self.QTest.qWait(30)
        if VIEWS:
            self.assertTrue(widget.grab().save(str(VIEWS / (name + ".png"))))

    def test_original_only_pending_edits_undo_and_saved_reopen(self):
        for width, height in ((940, 560), (1320, 800)):
            panel = self.panel(width, height)
            errors, seen = [], []

            def inspect():
                dlg = self.app.activeModalWidget()
                try:
                    self.assertIsInstance(dlg, self.Dialog)
                    self.assertEqual(dlg.identity.text(), LICENSE_SHA256)
                    self.assertLessEqual(dlg.width(), width)
                    self.assertLessEqual(dlg.height(), height)
                    self.enter(dlg)
                    self.capture(dlg, f"declaration-{width}")
                    self.QTest.mouseClick(dlg.apply_button, self.Qt.LeftButton)
                    seen.append(True)
                except Exception as error:
                    errors.append(error)
                finally:
                    if dlg and dlg.isVisible():
                        with patch.object(self.W.QMessageBox, "question", return_value=self.W.QMessageBox.Discard):
                            dlg.reject()

            self.C.QTimer.singleShot(60, inspect)
            self.QTest.mouseClick(panel.producer_button, self.Qt.LeftButton)
            if errors:
                raise errors[0]
            self.assertEqual(seen, [True])
            self.assertTrue(panel.dirty())
            self.assertFalse(panel.text_changed())
            self.assertFalse(panel.open_path(LICENSE))
            self.assertIn("Unverified", panel.producer_scope.text())
            self.assertIn("Unsaved", panel.producer_scope.text())
            path = self.root / f"{width}.qproducer"
            dlg = self.Dialog(panel)
            with patch.object(self.W.QFileDialog, "getSaveFileName", return_value=(str(path.with_suffix("")), "")):
                dlg.save_button.click()
            self.assertTrue(panel.declaration_saved)
            self.assertFalse(panel.dirty())
            self.assertNotIn(self.raw[:11], path.read_bytes())
            self.assertEqual(panel.declaration, metadata.unpack(path.read_bytes(), panel.session.original))
            panel.editor.end(False)
            self.QTest.keyClicks(panel.editor, " ")
            self.assertIn("Original only", panel.producer_scope.text())
            self.QTest.keyClick(panel.editor, self.Qt.Key_Return)
            self.assertIn("Original only", panel.producer_scope.text())
            self.assertFalse(panel.declaration.matches(panel.session.working))
            self.capture(panel, f"working-{width}")
            panel.undo_button.click()
            self.assertFalse(panel.dirty())
            self.assertTrue(panel.declaration.matches(panel.session.working))
            prior = panel.declaration
            self.assertTrue(panel.open_path(self.source))
            self.assertIsNone(panel.declaration)
            dlg = self.Dialog(panel)
            with patch.object(self.W.QFileDialog, "getOpenFileName", return_value=(str(path), "")):
                dlg.open_button.click()
            self.assertIsNone(panel.declaration)
            self.assertTrue(dlg.apply())
            self.assertEqual(panel.declaration, prior)
            self.assertFalse(panel.dirty())
            self.assertEqual(self.source.read_bytes(), self.raw)
            panel.close()

    def test_changed_same_name_stale_dialog_and_invalid_load(self):
        panel = self.panel()
        dialog = self.Dialog(panel)
        self.enter(dialog)
        self.assertTrue(dialog.save_path(self.path))
        old = self.Dialog(panel)
        self.source.write_bytes(b" " + self.raw)
        self.assertTrue(panel.open_path(self.source))
        self.assertIsNone(panel.declaration)
        self.assertFalse(old.apply())
        late = self.root / "late.qproducer"
        self.assertFalse(old.save_path(late))
        self.assertFalse(late.exists())
        current = self.Dialog(panel)
        self.assertFalse(current.load_path(self.path))
        self.assertIn("different", current.status.text())
        self.assertFalse(current.apply())
        self.assertIsNone(panel.declaration)
        self.assertFalse(panel.dirty())
        self.assertEqual(panel.session.original.data, b" " + self.raw)
        self.assertIn("unknown", panel.producer_scope.text().lower())

    def test_cancel_replacing_a_session_record_precedes_publication(self):
        panel = self.panel()
        dialog = self.Dialog(panel)
        self.enter(dialog)
        self.assertTrue(dialog.apply())
        prior = panel.declaration
        other = replace(prior, evidence="MIT license notice")
        self.path.write_bytes(metadata.pack(other, panel.session.original))
        dialog = self.Dialog(panel)
        self.assertTrue(dialog.load_path(self.path))
        target = self.root / "New.qproducer"
        with patch.object(self.W.QMessageBox, "question", return_value=self.W.QMessageBox.Cancel) as ask:
            self.assertFalse(dialog.save_path(target))
            self.assertEqual(ask.call_count, 1)
        self.assertFalse(target.exists())
        self.assertEqual(panel.declaration, prior)
        self.assertTrue(panel.unsaved_declaration())
        with patch.object(self.W.QMessageBox, "question", return_value=self.W.QMessageBox.Discard) as ask:
            self.assertTrue(dialog.save_path(target))
            self.assertEqual(ask.call_count, 1)
        self.assertEqual(target.read_bytes(), self.path.read_bytes())
        self.assertFalse(panel.dirty())
        self.assertEqual(panel.declaration, other)

    def test_cancel_save_competition_and_shelf_boundaries(self):
        from qcam_native.recovery import DraftShelf
        owner = self.W.QWidget()
        self.addCleanup(owner.deleteLater)
        drafts = self.root / "Drafts"
        drafts.mkdir()
        owner.shelf = DraftShelf(drafts)
        panel = self.panel(parent=owner)
        dlg = self.Dialog(panel)
        self.enter(dlg)
        dlg.show()
        with patch.object(self.W.QFileDialog, "getSaveFileName", return_value=("", "")):
            dlg.save_button.click()
        self.assertIsNone(panel.declaration)
        with patch.object(self.W.QMessageBox, "question", return_value=self.W.QMessageBox.Cancel):
            self.QTest.keyClick(dlg.fields["producer"], self.Qt.Key_Escape)
            self.assertTrue(dlg.isVisible())
        self.path.write_bytes(self.raw)
        self.assertFalse(dlg.save_path(self.path))
        self.assertEqual(self.path.read_bytes(), self.raw)
        alias = self.root / "Link.qproducer"
        alias.symlink_to(self.path)
        reserved = self.root / "Reserved.qproducer"
        with patch("qcam_native.picker.ROOT", self.root.resolve()):
            self.assertFalse(dlg.save_path(reserved))
            self.assertFalse(reserved.exists())
        for blocked in (alias, self.root / "bad.txt", drafts / self.path.name):
            with self.subTest(path=blocked):
                self.assertFalse(dlg.save_path(blocked))
                self.assertIsNone(panel.declaration)
        self.assertEqual(self.path.read_bytes(), self.raw)
        self.assertFalse(list(drafts.iterdir()))
        self.assertTrue(dlg.apply())
        attached = panel.declaration
        dlg = self.Dialog(panel)
        self.assertFalse(dlg.load_path(alias))
        self.assertEqual(attached, panel.declaration)
        with patch.object(self.W.QMessageBox, "question", return_value=self.W.QMessageBox.Cancel):
            dlg.detach_button.click()
            self.assertTrue(panel.dirty())
        with patch.object(self.W.QMessageBox, "question", return_value=self.W.QMessageBox.Discard):
            dlg.detach_button.click()
        self.assertFalse(panel.dirty())
        self.assertIsNone(panel.declaration)


if __name__ == "__main__":
    runpy.run_path(str(ROOT / "launch.py"))["verify"]()
    parser = argparse.ArgumentParser()
    parser.add_argument("--views", type=Path)
    VIEWS = parser.parse_args().views
    if VIEWS:
        if VIEWS.resolve().is_relative_to(ROOT):
            parser.error("Keep captures outside the source.")
        VIEWS.mkdir(mode=0o700)
    unittest.main(argv=[sys.argv[0]], verbosity=2)

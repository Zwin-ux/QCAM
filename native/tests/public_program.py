"""Native Program panel acceptance using the repository's inert public license."""
from hashlib import sha256
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT / "launch.py"))["verify"]()
sys.path.insert(0, str(ROOT))

from PySide6.QtTest import QTest
from qcam_core.mill_source import MAX_BYTES, MAX_LINES
from qcam_native.program_panel import ProgramPanel
from qcam_native.qt_compat import Qt, QtWidgets as W

LICENSE = ROOT / "LICENSE"
LICENSE_SHA256 = "5ec746069737e5fa2fff6d3e7cab84c1bd220ebdc1b0c8e54559f6d022cf9baa"


class ProgramPanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = W.QApplication.instance() or W.QApplication([])

    def setUp(self):
        self.raw = LICENSE.read_bytes()
        self.assertEqual(sha256(self.raw).hexdigest(), LICENSE_SHA256)
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)

    def source(self, name, data):
        path = self.directory / name
        path.write_bytes(data)
        return path

    def panel(self, width, height):
        panel = ProgramPanel()
        self.addCleanup(panel.deleteLater)
        self.addCleanup(panel.close)
        panel.resize(width, height)
        panel.show()
        self.app.processEvents()
        self.assertLessEqual(panel.width(), width)
        self.assertLessEqual(panel.height(), height)
        return panel

    def assert_selected(self, panel, line):
        self.assertEqual(panel.line.value(), line)
        self.assertEqual(panel.session.selection, line)
        for preview in (panel.original, panel.working):
            self.assertEqual(preview.textCursor().blockNumber(), line - 1)

    def test_pointer_keyboard_and_reversible_edits_at_both_sizes(self):
        first, second, rest = self.raw.split(b"\n", 2)
        mixed = first + b"\r\n" + second + b"\r" + rest
        path = self.source("license-edit.txt", mixed)
        for width, height in ((940, 560), (1320, 800)):
            with self.subTest(size=(width, height)):
                panel = self.panel(width, height)
                with patch.object(W.QFileDialog, "getOpenFileName", return_value=(str(path), "")):
                    QTest.mouseClick(panel.open_button, Qt.LeftButton)
                self.assert_selected(panel, 1)
                self.assertFalse(panel.dirty())
                self.assertTrue(panel.original.isReadOnly())
                self.assertTrue(panel.working.isReadOnly())
                labels = " ".join(label.text() for label in panel.findChildren(W.QLabel)
                                  if label.isVisible()).lower().replace(",", "")
                self.assertRegex(labels, r"1048576|1\s*mib")
                self.assertIn("50000", labels)
                self.assertIn("utf-8", labels)
                self.assertIn("unassessed", labels)
                self.assertIn("simulation", labels)

                cursor = panel.original.textCursor()
                cursor.setPosition(panel.original.document().findBlockByNumber(2).position())
                QTest.mouseClick(panel.original.viewport(), Qt.LeftButton,
                                 pos=panel.original.cursorRect(cursor).center())
                self.assert_selected(panel, 3)

                with patch.object(W.QFileDialog, "getOpenFileName", return_value=("", "")):
                    revision = panel.session.revision
                    QTest.mouseClick(panel.open_button, Qt.LeftButton)
                    self.assertEqual(panel.session.revision, revision)
                    self.assert_selected(panel, 3)

                panel.line.setFocus()
                QTest.keyClick(panel.line, Qt.Key_Down)
                QTest.keyClick(panel.line, Qt.Key_Down)
                self.assert_selected(panel, 1)

                editor = panel.editor
                editor.setFocus()
                editor.end(False)
                QTest.keyClicks(editor, " ")
                editor.insert("é")
                edited_line = first.decode("utf-8") + " é"
                changed = edited_line.encode("utf-8") + mixed[len(first):]
                self.assertTrue(panel.dirty())
                panel.line.setValue(3)
                self.assert_selected(panel, 1)
                self.assertFalse(panel.open_path(LICENSE))
                self.assertEqual(editor.text(), edited_line)
                self.assertEqual(panel.session.working.data, mixed)
                self.assert_selected(panel, 1)

                if width == 940:
                    QTest.keyClick(editor, Qt.Key_Return)
                else:
                    QTest.mouseClick(panel.apply_button, Qt.LeftButton)
                self.assertEqual(panel.session.working.data, changed)
                self.assertEqual(panel.session.original.data, mixed)
                self.assertEqual(panel.working.document().firstBlock().text(), editor.text())
                self.assertEqual(panel.original.document().firstBlock().text(), first.decode("utf-8"))
                self.assertTrue(panel.dirty())
                self.assertFalse(panel.open_path(LICENSE))
                QTest.mouseClick(panel.undo_button, Qt.LeftButton)
                self.assertFalse(panel.dirty())
                self.assertEqual(panel.session.working.data, mixed)
                QTest.mouseClick(panel.redo_button, Qt.LeftButton)
                self.assertTrue(panel.dirty())
                self.assertEqual(panel.session.working.data, changed)
                QTest.mouseClick(panel.undo_button, Qt.LeftButton)
                self.assertTrue(panel.open_path(LICENSE))
                self.assert_selected(panel, 1)
                self.assertEqual(panel.session.working.data, self.raw)
                self.assertEqual(path.read_bytes(), mixed)
                panel.close()

    def test_long_line_and_line_merging_are_guarded(self):
        title = self.raw.splitlines()[0]
        payload = title * 300 + b"\r" + title + b"\n" + title
        panel = self.panel(940, 560)
        self.assertTrue(panel.open_path(self.source("license-long.txt", payload)))
        self.assertFalse(panel.editor.isEnabled())
        self.assertIn("clipped", panel.detail.text().lower())
        for number in (2, 3):
            panel.line.setValue(number)
            self.assert_selected(panel, number)
            panel.editor.clear()
            QTest.mouseClick(panel.apply_button, Qt.LeftButton)
            self.assertEqual(panel.session.working.data, payload)
            self.assertTrue(panel.dirty())
            QTest.mouseClick(panel.revert_button, Qt.LeftButton)
            self.assertFalse(panel.dirty())

    def test_exact_limits_and_failed_open_preserve_active_document(self):
        self.assertEqual((MAX_BYTES, MAX_LINES), (1 << 20, 50_000))
        copies, extra = divmod(MAX_BYTES, len(self.raw))
        byte_limit = self.raw * copies + self.raw[:extra]
        line = self.raw.split(b"\n", 1)[0] + b"\n"
        line_limit = line * MAX_LINES
        panel = self.panel(940, 560)
        exact_bytes = self.source("exact-bytes.txt", byte_limit)
        self.assertTrue(panel.open_path(exact_bytes))
        self.assertEqual(panel.session.working.data, byte_limit)
        self.assert_selected(panel, 1)
        exact_lines = self.source("exact-lines.txt", line_limit)
        self.assertTrue(panel.open_path(exact_lines))
        self.assertEqual(panel.line.maximum(), MAX_LINES)
        self.assert_selected(panel, 1)
        panel.line.setValue(MAX_LINES)
        self.assert_selected(panel, MAX_LINES)
        before = panel.session.working
        revision = panel.session.revision

        for name, data, reason in (
            ("excess-bytes.txt", byte_limit + b" ", r"byte|size"),
            ("excess-lines.txt", line_limit + line, r"line"),
            ("bad-encoding.txt", b"\xff" + self.raw[1:], r"utf-8|encoding"),
        ):
            with self.subTest(name=name):
                self.assertFalse(panel.open_path(self.source(name, data)))
                self.assertTrue(panel.status.isVisible())
                self.assertRegex(panel.status.text().lower(), reason)
                self.assertIs(panel.session.working, before)
                self.assertEqual(panel.session.revision, revision)
                self.assert_selected(panel, MAX_LINES)
                self.assertFalse(panel.dirty())


if __name__ == "__main__":
    unittest.main(verbosity=2)

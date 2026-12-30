"""Native Program search acceptance using the repository's inert public license."""

from hashlib import sha256
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT / "launch.py"))["verify"]()
sys.path.insert(0, str(ROOT))

from PySide6.QtTest import QTest
from qcam_native.program_panel import ProgramPanel
from qcam_native.qt_compat import Qt, QtWidgets as W

LICENSE_SHA256 = "5ec746069737e5fa2fff6d3e7cab84c1bd220ebdc1b0c8e54559f6d022cf9baa"


class ProgramSearchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = W.QApplication.instance() or W.QApplication([])

    def setUp(self):
        self.raw = (ROOT / "LICENSE").read_bytes()
        self.assertEqual(sha256(self.raw).hexdigest(), LICENSE_SHA256)
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "license.txt"

    def panel(self, size, data):
        self.path.write_bytes(data)
        panel = ProgramPanel()
        self.addCleanup(panel.deleteLater)
        self.addCleanup(panel.close)
        panel.resize(*size)
        panel.show()
        panel.activateWindow()
        self.app.processEvents()
        self.assertTrue(panel.open_path(self.path))
        return panel

    def assert_match(self, panel, view, line, column, match):
        cursor = view.textCursor()
        self.assertEqual(panel.line.value(), line)
        self.assertEqual(panel.session.selection, line)
        self.assertEqual(cursor.blockNumber(), line - 1)
        self.assertEqual(cursor.selectionStart() - cursor.block().position(), column)
        self.assertEqual(cursor.selectedText(), match)

    def test_numbered_previews_and_literal_navigation(self):
        title, rest = self.raw.split(b"\n", 1)
        first = "é🟩 " + title.decode() + " License"
        data = first.encode() + b"\r\n" + title + b"\r" + rest
        for size in ((940, 560), (1320, 800)):
            with self.subTest(size=size):
                panel = self.panel(size, data)
                self.assertFalse(panel.search_bar.isVisible())
                for view in (panel.original, panel.working):
                    self.assertTrue(view.isReadOnly())
                    self.assertTrue(view.gutter.isVisible())
                    self.assertGreater(view.gutter.width(), 0)
                    self.assertEqual(view.document().firstBlock().text(), first)
                    self.assertEqual(view.document().blockCount(), len(data.splitlines()))

                QTest.mouseClick(panel.find_button, Qt.LeftButton)
                self.app.processEvents()
                self.assertTrue(panel.search_bar.isVisible())
                self.assertTrue(panel.query.hasFocus())
                self.assertLessEqual(panel.width(), size[0])
                self.assertLessEqual(panel.height(), size[1])
                panel.scope.setCurrentIndex(0)
                QTest.keyClicks(panel.query, "License")
                QTest.keyClick(panel.query, Qt.Key_Return)
                self.assert_match(panel, panel.original, 1, 8, "License")
                QTest.mouseClick(panel.next_button, Qt.LeftButton)
                self.assert_match(panel, panel.original, 1, 16, "License")
                QTest.keyClick(panel.query, Qt.Key_Return)
                self.assert_match(panel, panel.original, 2, 4, "License")
                QTest.keyClick(panel.query, Qt.Key_Return)
                self.assert_match(panel, panel.original, 1, 8, "License")
                QTest.keyClick(panel.query, Qt.Key_Return, Qt.ShiftModifier)
                self.assert_match(panel, panel.original, 2, 4, "License")
                QTest.mouseClick(panel.previous_button, Qt.LeftButton)
                self.assert_match(panel, panel.original, 1, 16, "License")

                for absent in ("lIcEnSe", "Licens."):
                    panel.query.setText(absent)
                    QTest.keyClick(panel.query, Qt.Key_Return)
                    self.assert_match(panel, panel.original, 1, 16, "License")
                    self.assertRegex(panel.status.text().lower(), r"no match|not found")
                self.assertEqual(panel.session.working.data, data)
                self.assertEqual(self.path.read_bytes(), data)
                panel.close()

    def test_focused_scope_and_pending_edit(self):
        panel = self.panel((940, 560), self.raw)
        for index, view in enumerate((panel.original, panel.working)):
            view.setFocus()
            QTest.keyClick(view, Qt.Key_F, Qt.ControlModifier)
            self.assertTrue(panel.search_bar.isVisible())
            self.assertEqual(panel.scope.currentIndex(), index)
            self.assertTrue(panel.query.hasFocus())
            QTest.keyClick(panel.query, Qt.Key_Escape)
            self.assertFalse(panel.search_bar.isVisible())
            self.assertTrue(view.hasFocus())

        changed_title = "é🟩 " + panel.editor.text()
        panel.editor.setText(changed_title)
        panel.working.setFocus()
        QTest.keyClick(panel.working, Qt.Key_F, Qt.ControlModifier)
        panel.query.setText("Copyright")
        QTest.keyClick(panel.query, Qt.Key_Return)
        self.assertEqual(panel.line.value(), 1)
        self.assertEqual(panel.session.selection, 1)
        self.assertEqual(panel.editor.text(), changed_title)
        self.assertEqual(panel.session.working.data, self.raw)

        QTest.mouseClick(panel.apply_button, Qt.LeftButton)
        panel.query.setText("🟩 MIT")
        QTest.keyClick(panel.query, Qt.Key_Return)
        self.assert_match(panel, panel.working, 1, 1, "🟩 MIT")
        panel.scope.setCurrentIndex(0)
        QTest.keyClick(panel.query, Qt.Key_Return)
        self.assertRegex(panel.status.text().lower(), r"no match|not found")
        self.assertEqual(panel.original.document().firstBlock().text(), "MIT License")
        self.assertEqual(panel.working.document().firstBlock().text(), changed_title)
        self.assertEqual(panel.session.original.data, self.raw)
        self.assertEqual(self.path.read_bytes(), self.raw)

    def test_hidden_match_reports_absolute_byte_offset(self):
        title, blank, copyright_line, rest = self.raw.split(b"\n", 3)
        lead = title + b"\r\n" + blank + b"\r\n"
        padding = "é".encode() * 1100
        data = lead + padding + copyright_line + b"\n" + rest
        panel = self.panel((940, 560), data)
        panel.original.setFocus()
        QTest.keyClick(panel.original, Qt.Key_F, Qt.ControlModifier)
        panel.query.setText(copyright_line.decode())
        QTest.keyClick(panel.query, Qt.Key_Return, Qt.ShiftModifier)
        self.assertEqual(panel.session.selection, 3)
        self.assertEqual(panel.line.value(), 3)
        self.assertEqual(panel.original.textCursor().blockNumber(), 2)
        self.assertFalse(panel.original.textCursor().hasSelection())
        self.assertFalse(panel.editor.isEnabled())
        status = panel.status.text().lower().replace(",", "")
        self.assertIn("clipped", status)
        self.assertRegex(status, rf"\b{len(lead) + len(padding)}\b")
        self.assertEqual(panel.session.working.data, data)

    def test_escaped_separator_and_query_limit(self):
        title = self.raw.splitlines()[0]
        data = title + "\u2029".encode() + self.raw
        panel = self.panel((940, 560), data)
        panel.working.setFocus()
        QTest.keyClick(panel.working, Qt.Key_F, Qt.ControlModifier)
        panel.query.setText("MIT")
        QTest.keyClick(panel.query, Qt.Key_Return)
        self.assert_match(panel, panel.working, 1, 0, "MIT")
        QTest.keyClick(panel.query, Qt.Key_Return)
        self.assert_match(panel, panel.working, 1, len(title) + len(r"\u2029"), "MIT")
        panel.query.setText(title.decode() * 30)
        QTest.keyClick(panel.query, Qt.Key_Return)
        self.assertIn("256", panel.status.text())
        self.assert_match(panel, panel.working, 1, len(title) + len(r"\u2029"), "MIT")


if __name__ == "__main__":
    unittest.main(verbosity=2)

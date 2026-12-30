"""Program revision acceptance using only the repository's inert public license."""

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

LICENSE = ROOT / "LICENSE"
LICENSE_SHA256 = "5ec746069737e5fa2fff6d3e7cab84c1bd220ebdc1b0c8e54559f6d022cf9baa"


class ProgramRevisionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = W.QApplication.instance() or W.QApplication([])

    def setUp(self):
        self.raw = LICENSE.read_bytes()
        self.assertEqual(sha256(self.raw).hexdigest(), LICENSE_SHA256)
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "license-review.txt"

    def open_panel(self, data, width, height):
        self.path.write_bytes(data)
        panel = ProgramPanel()
        self.addCleanup(panel.deleteLater)
        self.addCleanup(panel.close)
        panel.resize(width, height)
        panel.show()
        self.app.processEvents()
        self.assertTrue(panel.open_path(self.path))
        self.app.processEvents()
        self.assertEqual((panel.width(), panel.height()), (width, height))
        return panel

    def assert_revision(self, panel, original, working, count):
        original_hash = sha256(original).hexdigest()
        working_hash = sha256(working).hexdigest()
        self.assertEqual(panel.session.original.data, original)
        self.assertEqual(panel.session.working.data, working)
        self.assertEqual(panel.session.original.digest, original_hash)
        self.assertEqual(panel.session.working.digest, working_hash)
        self.assertEqual(self.path.read_bytes(), original)
        self.assertTrue(panel.revision_label.isVisible())
        summary = panel.revision_label.text()
        self.assertRegex(summary, rf"\bRevision\s+{panel.session.revision}\b")
        self.assertRegex(summary, rf"\b{count}\s+changed lines?\b")
        self.assertIn(original_hash[:10], summary)
        self.assertIn(working_hash[:10], summary)
        self.assertNotIn(working_hash, summary)
        if not panel.digest_details.isVisible():
            QTest.mouseClick(panel.digest_button, Qt.LeftButton)
        self.assertTrue(panel.digest_details.isVisible())
        details = panel.digest_details.text()
        self.assertIn(original_hash, details)
        self.assertIn(working_hash, details)
        if original_hash == working_hash:
            self.assertEqual(details.count(original_hash), 2)

    def assert_line(self, panel, line):
        self.assertEqual(panel.line.value(), line)
        self.assertEqual(panel.session.selection, line)
        for view in (panel.original, panel.working):
            self.assertEqual(view.textCursor().blockNumber(), line - 1)

    def assert_spans(self, span, start, end, columns):
        self.assertEqual((span.start, span.end, span.columns), (start, end, columns))

    def assert_highlight(self, view, line, columns, text):
        origin = view.document().findBlockByNumber(line - 1).position()
        candidates = [
            selection for selection in view.extraSelections()
            if selection.cursor.hasSelection()
            and selection.cursor.blockNumber() == line - 1
        ]
        self.assertTrue(any(
            (selection.cursor.selectionStart() - origin, selection.cursor.selectionEnd() - origin) == columns
            and selection.cursor.selectedText() == text
            and selection.format.background().color().isValid()
            and selection.format.background().style() != Qt.BrushStyle.NoBrush
            for selection in candidates
        ))

    def test_history_revision_identity_and_navigation_at_both_sizes(self):
        title, blank, notice, remainder = self.raw.split(b"\n", 3)
        self.assertEqual(blank, b"")
        prefix = "🙂\u2028\u2029".encode()
        first = title + b"\r\n" + blank + b"\r"
        original = first + prefix + "©".encode() + notice + b"\n" + remainder
        title_edit = title + b" review"
        expanded = title_edit + first[len(title):]
        revision_one = expanded + original[len(first):]
        revision_two = expanded + prefix + "®".encode() + notice + b"\n" + remainder
        alternate = expanded + prefix + "§".encode() + notice + b"\n" + remainder

        for width, height in ((940, 560), (1320, 800)):
            with self.subTest(size=(width, height)):
                panel = self.open_panel(original, width, height)
                self.assert_revision(panel, original, original, 0)
                self.assertEqual(panel.changes, ())
                self.assertFalse(panel.next_change.isEnabled())
                self.assertFalse(panel.previous_change.isEnabled())
                opened = panel.session.revision

                panel.editor.setText(title_edit.decode())
                QTest.keyClick(panel.editor, Qt.Key_Return)
                self.assertNotEqual(panel.session.revision, opened)
                self.assert_revision(panel, original, revision_one, 1)
                panel.line.setValue(3)
                panel.editor.setText((prefix + "®".encode() + notice).decode())
                QTest.mouseClick(panel.apply_button, Qt.LeftButton)
                self.assert_revision(panel, original, revision_two, 2)
                self.assertEqual(tuple(change.line for change in panel.changes), (1, 3))
                second_change = panel.changes[1]
                self.assertFalse(second_change.grouped)
                old_start = len(first) + len(prefix)
                new_start = len(expanded) + len(prefix)
                self.assert_spans(second_change.original, old_start, old_start + 2, (14, 15))
                self.assert_spans(second_change.working, new_start, new_start + 2, (14, 15))
                self.assert_highlight(panel.original, 3, (14, 15), "©")
                self.assert_highlight(panel.working, 3, (14, 15), "®")
                self.assert_highlight(panel.working, 1, (len(title), len(title_edit)), " review")

                panel.line.setValue(3)
                QTest.mouseClick(panel.next_change, Qt.LeftButton)
                self.assert_line(panel, 1)
                panel.previous_change.setFocus()
                QTest.keyClick(panel.previous_change, Qt.Key_Space)
                self.assert_line(panel, 3)
                panel.editor.insert(" pending")
                self.assertFalse(panel.next_change.isEnabled())
                self.assertFalse(panel.previous_change.isEnabled())
                QTest.mouseClick(panel.next_change, Qt.LeftButton)
                self.assert_line(panel, 3)
                self.assert_revision(panel, original, revision_two, 2)
                self.assertTrue(panel.editor.text().endswith(" pending"))
                QTest.mouseClick(panel.revert_button, Qt.LeftButton)
                self.assertTrue(panel.next_change.isEnabled())
                self.assertTrue(panel.previous_change.isEnabled())

                QTest.mouseClick(panel.undo_button, Qt.LeftButton)
                self.assert_revision(panel, original, revision_one, 1)
                self.assertEqual(tuple(change.line for change in panel.changes), (1,))
                QTest.mouseClick(panel.redo_button, Qt.LeftButton)
                self.assert_revision(panel, original, revision_two, 2)
                self.assertEqual(panel.changes[1], second_change)
                QTest.mouseClick(panel.undo_button, Qt.LeftButton)

                panel.line.setValue(3)
                panel.editor.setText((prefix + "§".encode() + notice).decode())
                QTest.mouseClick(panel.apply_button, Qt.LeftButton)
                self.assert_revision(panel, original, alternate, 2)
                alternate_revision = panel.session.revision
                QTest.mouseClick(panel.redo_button, Qt.LeftButton)
                self.assertEqual(panel.session.revision, alternate_revision)
                self.assert_revision(panel, original, alternate, 2)
                QTest.mouseClick(panel.undo_button, Qt.LeftButton)
                self.assert_revision(panel, original, revision_one, 1)
                QTest.mouseClick(panel.undo_button, Qt.LeftButton)
                self.assert_revision(panel, original, original, 0)
                self.assertEqual(panel.changes, ())
                QTest.mouseClick(panel.redo_button, Qt.LeftButton)
                self.assert_revision(panel, original, revision_one, 1)
                QTest.mouseClick(panel.redo_button, Qt.LeftButton)
                self.assert_revision(panel, original, alternate, 2)
                panel.close()

    def test_clipped_preview_retains_complete_changed_byte_range(self):
        title, remainder = self.raw.split(b"\n", 1)
        appended = "é" * 1024
        replacement = title + appended.encode()
        panel = self.open_panel(self.raw, 940, 560)
        panel.editor.setText(replacement.decode())
        QTest.mouseClick(panel.apply_button, Qt.LeftButton)
        self.assert_revision(panel, self.raw, replacement + b"\n" + remainder, 1)
        change, = panel.changes
        self.assertEqual(change.line, 1)
        self.assert_spans(change.working, len(title), len(replacement), None)
        self.assertEqual((change.original.start, change.original.end), (len(title), len(title)))
        visible = replacement[:2048].decode("utf-8", errors="ignore") + " …"
        self.assertEqual(panel.working.document().firstBlock().text(), visible)
        self.assertFalse(any(selection.cursor.hasSelection() for selection in panel.working.extraSelections()))
        panel.line.setValue(3)
        QTest.mouseClick(panel.next_change, Qt.LeftButton)
        self.assert_line(panel, 1)
        self.assertIn("clipped", panel.detail.text().lower())
        self.assertFalse(panel.editor.isEnabled())
        QTest.mouseClick(panel.undo_button, Qt.LeftButton)
        self.assert_revision(panel, self.raw, self.raw, 0)
        self.assertEqual(panel.changes, ())
        self.assertEqual(panel.editor.text(), title.decode())
        QTest.mouseClick(panel.redo_button, Qt.LeftButton)
        self.assertEqual(panel.changes, (change,))
        self.assertEqual(panel.working.document().firstBlock().text(), visible)

    def test_separated_edits_and_explicit_grouping(self):
        title = self.raw.splitlines()[0]
        panel = self.open_panel(title, 940, 560)
        panel.editor.setText("mIT LicensE")
        QTest.mouseClick(panel.apply_button, Qt.LeftButton)
        self.assertEqual([(c.original.start, c.original.end) for c in panel.changes],
                         [(0, 1), (len(title) - 1, len(title))])
        QTest.mouseClick(panel.undo_button, Qt.LeftButton)
        long_title = title * 24
        self.path.write_bytes(long_title)
        self.assertTrue(panel.open_path(self.path))
        panel.editor.setText(long_title.decode().swapcase())
        QTest.mouseClick(panel.apply_button, Qt.LeftButton)
        grouped, = panel.changes
        self.assertTrue(grouped.grouped)
        self.assertIn("grouped", panel.revision_label.text().lower())
        self.assertEqual((grouped.original.start, grouped.original.end), (0, len(long_title)))


if __name__ == "__main__":
    unittest.main(verbosity=2)

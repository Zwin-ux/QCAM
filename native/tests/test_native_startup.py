"""Native launch boundary. No dependency installation or real project files."""
from importlib import metadata
import os
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PySide6.QtTest import QTest
from qcam_core import catalog
from qcam_native.qt_compat import Qt, QtWidgets as W
from qcam_native.workspace import MainWindow

ROOT = Path(__file__).resolve().parents[1]
start = runpy.run_path(str(ROOT / "launch.py"))


class EnvironmentTests(unittest.TestCase):
    def test_runtime_covers_both_dependency_manifests(self):
        files = start["runtime_files"]()
        self.assertIn("requirements.txt", files)
        self.assertIn("requirements-reader.txt", files)
        self.assertEqual(set(start["pins"]()), {"PySide6-Essentials", "shiboken6", "cadquery-ocp"})
        start["gui_check"](start["pins"]())

    def test_missing_and_mismatched_ui_dependencies_stop_before_launch(self):
        with patch.object(metadata, "version", side_effect=metadata.PackageNotFoundError):
            with self.assertRaisesRegex(SystemExit, "requirements.txt"):
                start["gui_check"](start["pins"]())
        with patch.object(metadata, "version", return_value="0.1"):
            with self.assertRaisesRegex(SystemExit, "PySide6-Essentials"):
                start["gui_check"](start["pins"]())

    def test_missing_and_relative_readers_are_never_run(self):
        with patch("subprocess.run") as run:
            for path in (None, Path("python"), ROOT/"missing"):
                with self.assertRaises(start["ReaderError"]):
                    start["reader_check"](path, full=False)
            run.assert_not_called()

    def test_reader_refuses_incompatible_or_unexpected_output(self):
        import sys
        for value in ('["3.9.6","0.0"]', '["anything","7.7.2"]', '{}', 'error'):
            with patch("subprocess.run", return_value=SimpleNamespace(stdout=value)):
                with self.assertRaises(start["ReaderError"]):
                    start["reader_check"](Path(sys.executable), full=True)


class NoReaderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = W.QApplication.instance() or W.QApplication([])

    def test_fallback_supports_inventory_and_blocks_geometry(self):
        with TemporaryDirectory() as tmp:
            book = catalog.Catalog.new().change("create", details=catalog.Details(
                "Desk divider", "D1", "Organizer", "", "0", "pieces"))
            path = Path(tmp) / "Local.qcatalog"
            catalog.save(path, book)
            window = MainWindow(reader_python=None, reader_issue="Reader missing")
            self.addCleanup(window.deleteLater)
            window.resize(1024, 680)
            window.show()
            try:
                QTest.qWait(50)
                self.assertTrue(window.home_open.isVisible())
                self.assertTrue(window.home.reason.isVisible())
                self.assertFalse(window.alert.isVisible())
                self.assertFalse(window.nav["review"].isVisible())
                self.assertFalse(window.switch("review"))
                self.assertFalse(hasattr(window,"open_starter"))
                self.assertFalse(window.open_path(tmp))
                self.assertFalse(window.job)
                window.home_open.setFocus()
                QTest.keyClick(window.home_open, Qt.Key_Space)
                self.assertEqual(window.mode, "catalog")
                self.assertTrue(window.open_path(path))
                self.assertEqual(len(window.catalog.entries), 1)
                QTest.mouseClick(window.nav["setup"], Qt.LeftButton)
                self.assertTrue(window.home.isVisible())
                self.assertFalse(window.alert.isVisible())
                self.assertEqual(window.catalog.path, path)
                self.assertIsNone(window.doc)
            finally:
                window.hide()

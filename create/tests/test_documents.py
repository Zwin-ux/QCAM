"""Exercise the save boundary without a display or any real user documents."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

try:
    from studio import documents
except ModuleNotFoundError as exc:
    if exc.name != "PySide6":
        raise
    documents = None


@unittest.skipIf(documents is None, "requires PySide6")
class SaveTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dest = Path(temp.name) / "part.zip"

    def save(self, check=None, cancel=False):
        name = "" if cancel else str(self.dest.with_suffix(""))
        with patch.object(documents.W.QFileDialog, "getSaveFileName", return_value=(name, "")):
            return documents.new_document(None, "Export", "part.zip", b"whole", before_write=check)

    def test_sync_failure_never_publishes(self):
        with patch.object(documents.os, "fsync", side_effect=OSError), self.assertRaises(ValueError):
            self.save()
        self.assertEqual(list(self.dest.parent.iterdir()), [])

    def test_concurrent_writer_wins(self):
        with self.assertRaisesRegex(ValueError, "already"):
            self.save(lambda: self.dest.write_bytes(b"other"))
        self.assertEqual(self.dest.read_bytes(), b"other")
        self.assertEqual(list(self.dest.parent.iterdir()), [self.dest])

    def test_cancel_and_stale_check(self):
        check = Mock(side_effect=ValueError("stale"))
        self.assertFalse(self.save(check, cancel=True))
        check.assert_not_called()
        with self.assertRaisesRegex(ValueError, "stale"):
            self.save(check)
        self.assertEqual(list(self.dest.parent.iterdir()), [])
        self.assertTrue(self.save())
        self.assertEqual(self.dest.read_bytes(), b"whole")

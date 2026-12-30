"""Check private Fusion library settings using two unmodified public exports."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from qcam_core.cutter_library import load_cutters
from qcam_native.library_memory import LibraryMemory
from tests.public_cutters import FILES

ARCHIVE, PLAIN = "Copenhagen.tools", "Langmuir.json"


class PublicLibraryMemory(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.directory = self.root / "Settings"
        self.record = self.directory / "library.json"
        for name in (ARCHIVE, PLAIN):
            raw = (libraries / name).read_bytes()
            self.assertEqual(sha256(raw).hexdigest(), FILES[name][0])
            (self.root / name).write_bytes(raw)
        self.archive, self.plain = self.root / ARCHIVE, self.root / PLAIN
        self.memory = LibraryMemory(self.directory)
        self.assertIsNone(self.memory.read())
        self.assertIsNone(self.memory.resolve())
        self.assertFalse(self.directory.exists())

    def test_reopen_replace_and_forget(self):
        for path in (self.archive, self.plain):
            digest, rows, eligible = FILES[path.name]
            pin = self.memory.remember(path, digest)
            self.assertEqual((pin.path, pin.sha256), (path, digest))
            if os.name == "posix":
                for item in (self.directory, self.record):
                    self.assertFalse(item.stat().st_mode & 0o077)
            self.memory = LibraryMemory(self.directory)
            self.assertEqual(self.memory.read(), pin)
            restored, cutters = self.memory.resolve()
            self.assertEqual(restored, pin)
            self.assertEqual((cutters.name, cutters.sha256), (path.name, digest))
            self.assertEqual((len(cutters.rows), len(cutters.eligible)), (rows, eligible))
            self.assertEqual(cutters, load_cutters(path, expected_sha256=digest))
        self.assertIsNone(self.memory.forget())
        self.assertFalse(self.record.exists())
        self.assertIsNone(LibraryMemory(self.directory).resolve())
        for path in (self.archive, self.plain):
            self.assertEqual(sha256(path.read_bytes()).hexdigest(), FILES[path.name][0])

    def test_wrong_digest_rejected_before_json_decode(self):
        with patch("json.loads", side_effect=AssertionError("Parsed stale bytes")) as decoded:
            self.assertRaises(ValueError, load_cutters, self.plain, expected_sha256=FILES[ARCHIVE][0])
            decoded.assert_not_called()

    def test_changed_archive_rejected_before_unpack_and_missing_source(self):
        # Fusion also permits plain JSON in a .tools file. Switch intact exports at one path.
        path = self.root / "Selected.tools"
        path.write_bytes(self.plain.read_bytes())
        pin = self.memory.remember(path, FILES[PLAIN][0])
        before = self.record.read_bytes()
        path.write_bytes(self.archive.read_bytes())
        self.assertEqual(load_cutters(path).sha256, FILES[ARCHIVE][0])
        with patch("zipfile.ZipFile", side_effect=AssertionError("Unpacked stale bytes")) as opened:
            self.assertRaises(ValueError, load_cutters, path, expected_sha256=pin.sha256)
            self.assertRaises(ValueError, self.memory.resolve)
            self.assertRaises(ValueError, self.memory.remember, path, pin.sha256)
            self.assertRaises(ValueError, LibraryMemory(self.directory).resolve)
            opened.assert_not_called()
        self.assertEqual(self.record.read_bytes(), before)
        path.unlink()
        fresh = LibraryMemory(self.directory)
        self.assertEqual(fresh.read(), pin)
        self.assertRaises(ValueError, fresh.resolve)
        self.assertEqual(self.record.read_bytes(), before)
        fresh.forget()
        self.assertIsNone(LibraryMemory(self.directory).read())

    def test_malformed_record_cannot_be_silently_replaced(self):
        pin = self.memory.remember(self.plain, FILES[PLAIN][0])
        good = self.record.read_bytes()
        data = json.dumps(json.loads(good)).encode()
        cases = {
            "truncated": data[:8],
            "empty": b"{}",
            "duplicate keys": data[:-1] + b"," + data[1:],
            "invalid digest": data.replace(pin.sha256.encode(), b"g" * 64),
            "relative path": data.replace(str(pin.path).encode(), pin.path.name.encode()),
        }
        for issue, bad in cases.items():
            with self.subTest(issue=issue):
                self.assertNotEqual(bad, data)
                self.record.write_bytes(bad)
                fresh = LibraryMemory(self.directory)
                self.assertRaises(ValueError, fresh.read)
                self.assertRaises(ValueError, LibraryMemory(self.directory).resolve)
                self.assertRaises(ValueError, fresh.remember, self.archive, FILES[ARCHIVE][0])
                self.assertRaises(ValueError, fresh.forget)
                self.assertEqual(self.record.read_bytes(), bad)

    def test_links_to_unchanged_library_record_or_directory_are_rejected(self):
        pin = self.memory.remember(self.archive, FILES[ARCHIVE][0])
        before = self.record.read_bytes()
        for item in (self.archive, self.record, self.directory):
            with self.subTest(link=item.name):
                target = item.rename(item.with_name("original-" + item.name))
                item.symlink_to(target, target_is_directory=target.is_dir())
                try:
                    with self.assertRaises(ValueError):
                        LibraryMemory(self.directory).resolve()
                    if item == self.archive:
                        self.assertRaises(ValueError, self.memory.remember, item, pin.sha256)
                    else:
                        with self.assertRaises(ValueError):
                            LibraryMemory(self.directory).read()
                        self.assertRaises(ValueError, self.memory.remember, self.plain, FILES[PLAIN][0])
                        self.assertRaises(ValueError, self.memory.forget)
                    self.assertTrue(item.is_symlink())
                    self.assertEqual(self.record.read_bytes(), before)
                finally:
                    item.unlink()
                    target.rename(item)

    def test_stale_writer_cannot_replace_or_forget_another_choice(self):
        for winner, other in ((self.archive, self.plain), (self.plain, self.archive)):
            with self.subTest(winner=winner.name):
                prior = self.memory.read()
                replace = LibraryMemory(self.directory)
                forget = LibraryMemory(self.directory)
                self.assertEqual(replace.read(), prior)
                self.assertEqual(forget.read(), prior)
                chosen = self.memory.remember(winner, FILES[winner.name][0])
                before = self.record.read_bytes()
                self.assertRaises(ValueError, replace.remember, other, FILES[other.name][0])
                self.assertRaises(ValueError, forget.forget)
                self.assertEqual(self.record.read_bytes(), before)
                self.assertEqual(LibraryMemory(self.directory).read(), chosen)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("libraries", type=Path)
    libraries = parser.parse_args().libraries
    unittest.main(argv=[sys.argv[0]], verbosity=2)

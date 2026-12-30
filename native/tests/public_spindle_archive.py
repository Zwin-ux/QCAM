"""Check in-memory ZIP selection using the original goBILDA bearing download."""
import argparse
from hashlib import sha256
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from qcam_core.spindle_archive import entries, read_member

ARCHIVE = "b7503ee2d080a80e4dbac7ea10fe28c89c9e48f02c619061a847adad07c4902c"
STEP = "70faa90eef9e3fd4d406feb96d88938d5df16a6388f5d7435ec2b3b9669ef38a"
NAME = "1613-0516-0008.STEP"


class ArchiveChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = source.read_bytes()
        if sha256(cls.raw).hexdigest() != ARCHIVE:
            raise ValueError("Supply the original goBILDA 1613-0516-0008 ZIP.")

    def test_original(self):
        self.assertEqual(entries(self.raw), (NAME,))
        member = read_member(self.raw, NAME)
        self.assertIs(type(member), bytes)
        self.assertEqual(sha256(member).hexdigest(), STEP)
        self.assertEqual(sha256(source.read_bytes()).hexdigest(), ARCHIVE)

    def test_require_exact_selection(self):
        for name in ("", None, NAME.lower(), NAME + " ", "./" + NAME, "../" + NAME,
                     "/" + NAME, "C:\\" + NAME, NAME + "\x00", NAME + ".zip"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                read_member(self.raw, name)

    def test_incomplete_archive(self):
        for remaining in (0, 1, 22, 30, len(self.raw) // 2, len(self.raw) - 22, len(self.raw) - 1):
            partial = self.raw[:remaining]
            with self.subTest(length=remaining):
                with self.assertRaises(ValueError):
                    entries(partial)
                with self.assertRaises(ValueError):
                    read_member(partial, NAME)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("zip", type=Path)
    source = parser.parse_args().zip
    unittest.main(argv=[sys.argv[0]], verbosity=2)

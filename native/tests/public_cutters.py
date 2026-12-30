"""Run with the directory containing the five unmodified public Fusion libraries."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from qcam_core.cutter_library import _cutter, _rows, load_cutters

# SHA-256 over source files, including the container for .tools.
FILES = {
    "Carbide3D.json": ("fa2c6aec2d7214a212b0a53800e133640a229f97aea6bc014d1b118abc8cc3ac", 10, 4),
    "Catalyst.json": ("bb1339c1f01cd3ed997553223eb10385ab360ee0d29b9002c67fa3001b9f3646", 28, 4),
    "Copenhagen.tools": ("dd4aa45bdd576dd5026334f9a27d2fd197107aadc14aaea92fb8551e8d8aa473", 15, 11),
    "Denhac.json": ("2bffc78c02e28dd581cc141cf3337fce87a36f20fd639fcf8d6eb8096644853f", 31, 13),
    "Langmuir.json": ("e274c7d1fac0a85a24e32aea6fab750747299b5451f578f478c2f5133a6f8b4c", 5, 4),
}


class PublicCutters(unittest.TestCase):
    def test_originals(self):
        for name, (digest, total, count) in FILES.items():
            with self.subTest(source=name):
                path = folder / name
                self.assertEqual(sha256(path.read_bytes()).hexdigest(), digest)
                library = load_cutters(path)
                self.assertEqual((library.name, library.sha256), (name, digest))
                self.assertEqual((len(library.rows), len(library.eligible)), (total, count))
                if path.suffix == ".tools":
                    with zipfile.ZipFile(path) as archive:
                        data = json.loads(archive.read("tools.json"))["data"]
                else:
                    data = json.loads(path.read_bytes())["data"]
                for n, (row, original) in enumerate(zip(library.rows, data, strict=True), 1):
                    self.assertEqual((row.row, row.guid), (n, original["guid"].lower()))
                    self.assertEqual((row.kind, row.unit), (original["type"], original["unit"]))
                    self.assertTrue(row.label)
                    if original["type"] != "flat end mill":
                        self.assertTrue(row.reason)
                        self.assertNotIn(row, library.eligible)
                        continue
                    self.assertEqual(row.reason, "")
                    scale = {"millimeters": 1, "inches": 25.4}[original["unit"]]
                    self.assertAlmostEqual(row.diameter, original["geometry"]["DC"] * scale)
                    self.assertAlmostEqual(row.flute, original["geometry"]["LCF"] * scale)
                self.assertEqual(sha256(path.read_bytes()).hexdigest(), digest)

    def test_mixed_units_and_distinct_ids(self):
        path = folder / "Copenhagen.tools"
        library = load_cutters(path)
        self.assertEqual(library, load_cutters(path))
        four = [r for r in library.eligible if r.diameter == 4]
        self.assertEqual([r.row for r in four], [1, 3, 4, 8, 12])
        self.assertEqual(len({r.guid for r in four}), 5)
        self.assertEqual([r.flute for r in four], [17, 20, 17, 17, 19])
        inch = library.rows[1]
        self.assertEqual(inch.unit, "inches")
        self.assertAlmostEqual(inch.diameter, 6.35)
        self.assertAlmostEqual(inch.flute, 22.225)
        self.assertAlmostEqual(load_cutters(folder / "Carbide3D.json").rows[0].flute, 1.5875)
        # Row 10 says 22 in the name, but its nominal LCF field is 21.
        self.assertEqual(library.rows[9].flute, 21)

    def test_conflicting_units_and_tip_geometry(self):
        path = folder / "Copenhagen.tools"
        pin = FILES[path.name][0]
        original = load_cutters(path, expected_sha256=pin)
        inch = original.rows[1]
        self.assertIn(inch, original.eligible)
        self.assertEqual((inch.unit, inch.diameter), ("inches", 6.35))

        # Inject one field conflict at the decoded row boundary. All fault
        # values come from this same export and the archive stays unchanged.
        for field, source, reason in (
            ("unit", lambda rows: rows[0]["unit"], "Conflicting geometry units."),
            ("RE", lambda rows: rows[4]["geometry"]["RE"], "Unsupported flat profile (RE)."),
            ("tip-offset", lambda rows: rows[4]["geometry"]["RE"], "Unsupported flat profile (tip-offset)."),
            ("tip-diameter", lambda rows: rows[4]["geometry"]["DC"], "Conflicting tip diameter."),
        ):
            def fault(rows):
                with patch.dict(rows[1]["geometry"], {field: source(rows)}):
                    return _rows(rows)

            with self.subTest(field=field), patch("qcam_core.cutter_library._rows", side_effect=fault):
                result = load_cutters(path, expected_sha256=pin)
                excluded = result.rows[1]
                self.assertEqual((excluded.row, excluded.guid, excluded.reason), (2, inch.guid, reason))
                self.assertEqual(result.rows[:1] + result.rows[2:], original.rows[:1] + original.rows[2:])
                self.assertEqual(result.eligible, tuple(row for row in original.eligible if row != inch))
        self.assertEqual(load_cutters(path, expected_sha256=pin), original)

    def test_ambiguous_ids(self):
        data = json.loads((folder / "Carbide3D.json").read_bytes())["data"]
        first, other = data[0], data[4]
        duplicate = dict(first, guid=first["guid"].upper())
        a, b, c = _rows([first, other, duplicate])
        self.assertEqual(a.reason, "Duplicate Fusion ID.")
        self.assertEqual(c.reason, a.reason)
        self.assertEqual(c.guid, a.guid)
        self.assertFalse(b.reason)

    def test_dimension_failures(self):
        # Isolate field failures in memory. Never generate or edit a library file.
        record = json.loads((folder / "Carbide3D.json").read_bytes())["data"][0]
        self.assertFalse(_cutter(1, record).reason)
        for field in ("DC", "LCF"):
            geometry = record["geometry"].copy()
            del geometry[field]
            self.assertEqual(_cutter(1, dict(record, geometry=geometry)).reason, f"Missing {field}.")
            for value in (None, 0, -1, True, "1", [], 1e50):
                with self.subTest(field=field, value=value):
                    geometry[field] = value
                    row = _cutter(1, dict(record, geometry=geometry))
                    issue = "Unknown" if value is None else "Invalid"
                    self.assertEqual(row.reason, f"{issue} {field}.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    folder = parser.parse_args().folder
    unittest.main(argv=[sys.argv[0]], verbosity=2)

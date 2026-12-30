"""One-hole design variants of both original goBILDA plates, without publication."""
import argparse
from dataclasses import replace
import math
import os
from pathlib import Path
import sys
from threading import Event
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from qcam_core import plate_edit
from qcam_core.cutter_library import load_cutters
from qcam_core.plate_stock import analyze_stock
from qcam_core.setup_project import digest, import_step
from qcam_core.simulation import simulate
from tests.public_cutters import FILES
from tests.public_stock import PLATES


def footprint(choice):
    # These two plates have the same X thickness. Compare the two projected
    # endpoints of each opening independently of STEP order and axis polarity.
    h = choice.hole
    ends = []
    for sign in (-1, 1):
        ends.append(tuple(round(h.center[j] + (sign * h.direction[j] * h.span/2
                                               if choice.slot else 0), 6) for j in (1, 2)))
    return h.kind, *sorted(ends)


class EditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.reader = Path(os.environ["QCAM_READER_PYTHON"])
        path = args.folder / "Langmuir.json"
        if digest(path.read_bytes()) != FILES[path.name][0]:
            raise ValueError("Expected the original Langmuir library")
        cls.library = load_cutters(path)
        cls.cases = []
        for source, (key, *_) in zip((args.long_plate, args.short_plate), PLATES, strict=True):
            if "step:" + digest(source.read_bytes()) != key:
                raise ValueError("Expected the original manufacturer STEP")
            body = import_step(source, cls.reader, Event())
            cls.cases.append((source, body, simulate(body, cls.library)))

    def test_new_solid_and_reordered_openings(self):
        for source, body, study in self.cases:
            with self.subTest(plate=source.name):
                i = max(i for i, c in enumerate(study.choices)
                        if not c.slot and math.isclose(c.hole.diameter, 4.))
                old = study.choices[i].hole
                after = plate_edit.enlarge(body, study, i, 5., self.reader, Event())
                self.assertNotEqual(body.key, after.key)
                self.assertEqual(after.key, "step:" + digest(after.raw))
                self.assertTrue(after.raw.startswith(b"ISO-10303-21;"))
                self.assertIn(b"FILE_NAME('QCAM variant.step'", after.raw)
                self.assertEqual(body.raw, source.read_bytes())
                self.assertEqual(study, simulate(body, self.library))
                self.assertFalse(analyze_stock(after, study).available)
                updated = simulate(after, self.library)
                stock = analyze_stock(after, updated)
                self.assertTrue(stock.available, stock.reason)
                self.assertAlmostEqual(body.mesh["volume"] - stock.target, 2.5 * math.pi * (25 - 16)/4)
                j = plate_edit.locate(updated, old)
                self.assertNotEqual(i, j)
                self.assertAlmostEqual(updated.choices[j].hole.diameter, 5.)
                expected = {footprint(c): round(c.hole.diameter, 6) for c in study.choices}
                expected[footprint(study.choices[i])] = 5.
                self.assertEqual(len(expected), len(updated.choices))
                self.assertEqual({footprint(c): round(c.hole.diameter, 6)
                                  for c in updated.choices}, expected)
                print(f"PASS {source.name} feature {i+1} → {j+1}, 4 to 5 mm, {after.key}")

    def test_reproducible_large_bore(self):
        _, body, study = self.cases[1]
        self.assertAlmostEqual(study.choices[0].hole.diameter, 14.)
        first = plate_edit.enlarge(body, study, 0, 15, self.reader, Event())
        again = plate_edit.enlarge(body, study, 0, 15., self.reader, Event())
        self.assertEqual(first.key, again.key)
        self.assertEqual(first.index.geometry_digest, again.index.geometry_digest)
        self.assertAlmostEqual(body.mesh["volume"] - first.mesh["volume"], 2.5 * math.pi * 29/4)
        print(f"PASS short plate feature 1, 14 to 15 mm, {first.key}")

    def test_rejections(self):
        _, body, study = self.cases[1]
        bad = [(-1, 15), (len(study.choices), 15), (False, 15), (None, 15), (0., 15)]
        bad += [(0, d) for d in (None, True, "15", math.nan, math.inf, -1, 13, 14, 14.000001)]
        slot = next(i for i, c in enumerate(study.choices) if c.slot)
        with patch.object(plate_edit, "_cut") as cut:
            for i, d in bad:
                with self.subTest(index=i, diameter=d), self.assertRaises(ValueError):
                    plate_edit.enlarge(body, study, i, d, self.reader, Event())
            for i, d, reason in [(slot, 5., "Slots"), (0, 30., "overlap"), (0, 48., "edge")]:
                with self.assertRaisesRegex(ValueError, reason):
                    plate_edit.enlarge(body, study, i, d, self.reader, Event())
            for b, s in [(None, study), (body, None), (body, self.cases[0][2]),
                         (replace(body, raw=self.cases[0][1].raw), study),
                         (body, replace(study, choices=study.choices[:-1]))]:
                with self.assertRaises(ValueError):
                    plate_edit.enlarge(b, s, 0, 15., self.reader, Event())
            cancel = Event()
            cancel.set()
            with self.assertRaisesRegex(ValueError, "cancelled"):
                plate_edit.enlarge(body, study, 0, 15., self.reader, cancel)
            cut.assert_not_called()
        with self.assertRaisesRegex(ValueError, "reader"):
            plate_edit.enlarge(body, study, 0, 15., None, Event())
        with patch.object(plate_edit, "_cut", return_value=body):
            with self.assertRaisesRegex(ValueError, "volume"):
                plate_edit.enlarge(body, study, 0, 15., self.reader, Event())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("long_plate", "short_plate", "folder"):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    unittest.main(argv=[sys.argv[0]], verbosity=2)

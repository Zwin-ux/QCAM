"""Nominal pocket envelopes on the unchanged Prusa sensor box and five Fusion exports."""
import argparse
from dataclasses import replace
import math
import os
from pathlib import Path
import sys
from threading import Event
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from qcam_core.cutter_library import load_cutters
from qcam_core.plate_stock import analyze_stock
from qcam_core.setup_project import digest, import_step
from qcam_core.simulation import _preview, contour, excluded, frame, simulate
from qcam_core.study_report import report, volume_text
from tests.public_cutters import FILES


MODEL = "MINI-fsenzor-box.STEP"
SHA = "c8b06ef5271166c367d27be13e9c8f93a7ae07707033e4d23bd1ed5997285cb6"
# All eligible profiles narrower than the pocket in the original exports.
# Expected covered mm³ from the measured floor, nominal diameter and flute.
VOLUMES = {
    "Carbide3D.json": {1: 22.10957678033913, 9: 85.86260348542618},
    "Denhac.json": {19: 82.42809934600912, 25: 85.86260348542618, 27: 22.10957678033913},
}
LENGTH, WIDTH, DEPTH = 6.25, 2.25, 10.


def section_area(radius):
    # One full-width central strip, two side strips and four quarter circles.
    return (LENGTH - 2*radius) * WIDTH + 2*radius*(WIDTH - 2*radius) + math.pi*radius**2


class PocketReadouts(unittest.TestCase):
    def test_residual_precision(self):
        # Unknown, cleared and positive are separate states even when the
        # remaining volume is much smaller than one display unit.
        for value, text in (
                (None, "Unknown"), (0., "0"), (1e-14, "<0.001"),
                (math.nextafter(.0005, 0.), "<0.001"), (.0005, "0.001"),
                (.001, "0.001"), (54.762397, "54.762"), (1458.6012, "1,458.601")):
            with self.subTest(value=value):
                self.assertEqual(volume_text(value), text)


class PublicPockets(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = args.model / MODEL if args.model.is_dir() else args.model
        if digest(path.read_bytes()) != SHA:
            raise ValueError("Expected the original Prusa sensor box STEP.")
        cls.body = import_step(path, Path(os.environ["QCAM_READER_PYTHON"]), Event())
        cls.runs = {name: simulate(cls.body, load_cutters(args.folder / name)) for name in FILES}

    def test_partial_is_not_complete(self):
        for name, run in self.runs.items():
            with self.subTest(library=name):
                self.assertEqual((run.source_key, run.library.sha256), ("step:" + SHA, FILES[name][0]))
                c = run.choices[0]
                self.assertTrue(c.pocket and c.blind)
                self.assertEqual((c.hole.key, c.hole.faces[0], c.hole.radius), ("feature:0", 132, 0.))
                self.assertAlmostEqual(c.volume, 140.625)
                self.assertIsNone(c.tool)
                self.assertEqual((c.ties, c.candidates), (0, 0))
                self.assertEqual(run.simulated, sum(t.tool is not None for t in run.choices[1:]))
                self.assertTrue(c.reason)
                self.assertFalse(c.sweep or c.slot)
                self.assertTrue(all(excluded(c.hole, t) for t in run.library.rows))
                self.assertFalse(analyze_stock(self.body, run).available)
                if name not in VOLUMES:
                    self.assertIsNone(c.disk)
                    self.assertFalse(c.partial)
                    self.assertEqual((c.preview_candidates, c.preview_ties), (0, 0))
                    self.assertEqual((c.limit_depth, c.limit_radius), (None, None))
                    self.assertEqual(c.residual, c.volume)
                    with self.assertRaises(ValueError):
                        frame(c, .5)
                    continue
                values = VOLUMES[name]
                self.assertTrue(c.partial)
                self.assertEqual(c.preview, c.disk)
                self.assertEqual(c.disk.row, max(values, key=values.get))
                self.assertEqual((c.preview_candidates, c.preview_ties), (len(values), 1))
                self.assertEqual(excluded(c.hole, c.disk), c.reason)
                self.assertIn("sharp", c.reason.lower())
                self.assertIn("6.35", c.reason)
                self.assertAlmostEqual(c.size, 1.5875)
                self.assertAlmostEqual(c.limit_depth, 6.35)
                self.assertAlmostEqual(c.limit_radius, .79375)
                self.assertAlmostEqual(c.residual, 54.76239651457377)
                self.assertAlmostEqual(frame(c, 1).removed + c.residual, c.volume)
                corners = 4*(.79375**2 - math.pi*.79375**2/4)*6.35
                self.assertAlmostEqual(c.residual, WIDTH*LENGTH*(DEPTH-6.35) + corners)

    def test_alternatives_and_ties(self):
        winners = []
        for name, values in VOLUMES.items():
            run = self.runs[name]
            c = run.choices[0]
            winners.append(c.disk)
            for t in run.library.rows:
                candidate, ties, count = _preview(c.hole, (t,))
                if t.row not in values:
                    self.assertEqual((candidate, ties, count), (None, 0, 0))
                    continue
                self.assertEqual((candidate, ties, count), (t, 1, 1))
                self.assertAlmostEqual(section_area(t.diameter/2) * t.flute, values[t.row])
            reversed_rows = replace(run.library, rows=run.library.rows[::-1])
            self.assertEqual(simulate(self.body, reversed_rows).choices, run.choices)
        # Real rows from different exports have the same nominal envelope.
        # Exercise only the ranker, without fabricating a new library identity.
        for rows in (winners, winners[::-1]):
            self.assertEqual(_preview(c.hole, rows), (min(winners, key=lambda t: t.guid), 2, 2))

    def test_optional_progress_and_cancellation(self):
        for run in self.runs.values():
            choice = run.choices[0]
            rows = run.library.rows
            self.assertGreater(len(rows), 1)
            visits = []
            expected = _preview(choice.hole, rows)
            self.assertEqual(_preview(choice.hole, rows, lambda: visits.append(True)), expected)
            self.assertEqual(len(visits), len(rows))

            def stop():
                visits.append(False)
                if len(visits) == 2:
                    raise InterruptedError

            visits.clear()
            with self.assertRaises(InterruptedError):
                _preview(choice.hole, rows, stop)
            self.assertEqual(visits, [False, False])
            self.assertEqual(_preview(choice.hole, rows), expected)

    def test_distinct_slab_and_corner_regions(self):
        for name, run in self.runs.items():
            c = run.choices[0]
            row = report(run)["features"][0]
            with self.subTest(library=name):
                if name not in VOLUMES:
                    self.assertIsNone(c.pocket_residual)
                    self.assertIsNone(row["pocket_residual"])
                    self.assertEqual(row["remaining_mm3"], c.volume)
                    continue
                split = c.pocket_residual
                self.assertEqual(row["status"], "partial")
                self.assertEqual(split.radius_mm, .79375)
                self.assertEqual(split.reach_mm, 6.35)
                self.assertAlmostEqual(split.depth_gap_mm, 3.65)
                # Bottom slab spans the entire pocket. Each corner wedge spans
                # only the measured 6.35 mm of flute above it.
                self.assertAlmostEqual(split.depth_mm3, 51.328125)
                self.assertAlmostEqual(split.corners_mm3, 3.43427151457377)
                self.assertAlmostEqual(split.total_mm3, 54.76239651457377)
                self.assertEqual(split.total_mm3, row["remaining_mm3"])
                self.assertEqual(row["pocket_residual"]["corners_mm3"], split.corners_mm3)
                self.assertEqual(row["pocket_residual"]["depth_mm3"], split.depth_mm3)
                for t in (1., .35, 0., .92, .35):
                    state = frame(c, t)
                    pending = section_area(.79375) * (6.35 - state.depth)
                    self.assertAlmostEqual(c.volume - state.removed, split.total_mm3 + pending)
                    self.assertEqual(c.pocket_residual, split)
                for disk in (replace(c.disk, diameter=None), replace(c.disk, flute=math.nan),
                             replace(c.disk, unit=""), replace(c.disk, reason="Missing profile")):
                    invalid = replace(c, preview=disk)
                    self.assertIsNone(invalid.pocket_residual)
                    self.assertIsNone(invalid.residual)

    def test_layer_depth_and_seek(self):
        for name in VOLUMES:
            c = self.runs[name].choices[0]
            states = [frame(c, i/100) for i in range(101)]
            for i, state in enumerate(states):
                self.assertEqual((state.angle, state.offset), (None, None))
                self.assertAlmostEqual(state.depth, i/100 * 6.35)
                self.assertLess(state.depth, DEPTH)
                self.assertAlmostEqual(state.removed, section_area(.79375)*state.depth)
            for i in (100, 0, 92, 35, 17, 55, 100):
                self.assertEqual(frame(c, i/100), states[i])
            for invalid in (-.01, 1.001, True, None, math.nan, math.inf):
                with self.assertRaises(ValueError):
                    frame(c, invalid)

    def test_contour_matches_volume(self):
        c = self.runs["Denhac.json"].choices[0]
        state = frame(c, .77)
        points = list(contour(c, state, samples=1024))
        for x, y in points:
            dx = max(0., abs(x) - (LENGTH/2 - .79375))
            dy = max(0., abs(y) - (WIDTH/2 - .79375))
            self.assertAlmostEqual(math.hypot(dx, dy), .79375)
        for axis, length in zip(zip(*points), (LENGTH, WIDTH), strict=True):
            self.assertAlmostEqual(min(axis), -length/2)
            self.assertAlmostEqual(max(axis), length/2)
        area = math.fsum(x*b - y*a for (x, y), (a, b) in zip(points, points[1:]+points[:1])) / 2
        self.assertAlmostEqual(area*state.depth, state.removed, delta=.0001)

    def test_unknowns_and_library_switch(self):
        for name in ("Carbide3D.json", "Copenhagen.tools", "Denhac.json", "Carbide3D.json"):
            run = self.runs[name]
            self.assertEqual(simulate(self.body, run.library), run)
            for c in run.choices[1:]:
                self.assertFalse(c.pocket or c.partial)
                self.assertIsNone(c.pocket_residual)
                self.assertEqual(c.disk, c.tool)
                if c.hole.reason:
                    self.assertIsNone(c.residual)
                    with self.assertRaises(ValueError):
                        _ = c.volume
                else:
                    self.assertEqual(c.residual, 0 if c.tool else c.volume)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", type=Path, help="Original MINI-fsenzor-box.STEP or its directory")
    parser.add_argument("folder", type=Path, help="Directory containing the five public Fusion libraries")
    args = parser.parse_args()
    unittest.main(argv=[sys.argv[0]], verbosity=2)

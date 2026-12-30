"""Automatic nominal coverage of two original STEP plates with five public libraries."""
import argparse
from collections import Counter
from dataclasses import replace
import math
import os
from pathlib import Path
import sys
from threading import Event
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from qcam_core.bore_revision import archived_coverage
from qcam_core.cutter_library import load_cutters
from qcam_core.library_delta import compare
from qcam_core.setup_project import import_step
from qcam_core.simulation import contour, excluded, frame, simulate
from tests.public_cutters import FILES
from tests.public_stock import SPANS

# Independently inspected candidate row numbers, ordered by disk diameter then GUID.
CANDIDATES = {
    "Copenhagen.tools": {14: [6, 15], 4: [1, 3, 4, 8, 12]},
    "Denhac.json": {14: [29], 4: [15, 18, 10]},
    "Langmuir.json": {14: [5, 4], 4: [1]},
    "Catalyst.json": {14: [], 4: [24, 26]},
    "Carbide3D.json": {14: [], 4: [5]},
}


def round_holes(study):
    return [c for c in study.choices if c.hole.kind == "Through hole"]


def raster_disks(centers, radius, pitch, depth):
    """Independent disk union by scanline masks, 384 rows with variable width."""
    lines = [0] * 384
    for x, y in centers:
        for i in range(len(lines)):
            side = radius ** 2 - (i - y) ** 2
            if side > 0:
                half = math.sqrt(side)
                lo, hi = math.ceil(x - half), math.floor(x + half)
                lines[i] |= ((1 << (hi - lo + 1)) - 1) << lo
    return sum(row.bit_count() for row in lines) * pitch ** 2 * depth


def raster_volume(choice, progress):
    pitch = choice.hole.diameter / 384
    radius = choice.tool.diameter / (2 * pitch)
    offset = 192 - radius
    angle = math.tau * max(0., (progress - .35) / .65) if choice.sweep else 0.
    depth = choice.hole.depth * (min(progress / .35, 1.) if choice.sweep else progress)
    steps = max(1, math.ceil(128 * angle / math.tau))
    angles = (angle * j / steps for j in range(steps + 1))
    centers = ((191.5 + offset * math.cos(t), 191.5 + offset * math.sin(t)) for t in angles)
    return raster_disks(centers, radius, pitch, depth)


class PublicSimulation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        reader = Path(os.environ["QCAM_READER_PYTHON"])
        cls.plates = [import_step(path, reader, Event()) for path in (args.long_plate, args.short_plate)]
        assert [plate.key for plate in cls.plates] == [
            "step:7d339d45bc1b8324045a3fe8a59feb29a4a74ea79a6fd9fe31d2c618ea7a1911",
            "step:a028b681e9aa899326a5f32d244c432665659507f1b53c208d6fd3dba28c684f",
        ]
        cls.libs = {name: load_cutters(args.folder / name) for name in CANDIDATES}

    def test_automatic_assignment(self):
        for body, counts in zip(self.plates, ({14: 5, 4: 24}, {14: 1, 4: 8})):
            for name, library in self.libs.items():
                with self.subTest(plate=body.name, library=name):
                    self.assertEqual(library.sha256, FILES[name][0])
                    run = simulate(body, library)
                    self.assertEqual(run.source_key, body.key)
                    self.assertEqual(run.geometry, body.index.geometry_digest)
                    self.assertEqual(run.library, library)
                    holes = round_holes(run)
                    self.assertEqual(Counter(round(c.hole.diameter) for c in holes), counts)
                    expected = sum(n for d, n in counts.items() if CANDIDATES[name][d])
                    self.assertEqual(sum(c.tool is not None for c in holes), expected)
                    reversed_lib = replace(library, rows=library.rows[::-1])
                    self.assertEqual(holes, round_holes(simulate(body, reversed_lib)))
                    for i, choice in enumerate(holes):
                        self.assertEqual(choice.hole.key, f"feature:{i}")
                        rows = CANDIDATES[name][round(choice.hole.diameter)]
                        self.assertEqual(choice.candidates, len(rows))
                        self.assertCountEqual([t.row for t in library.rows if not excluded(choice.hole, t)], rows)
                        if not rows:
                            self.assertIsNone(choice.tool)
                            self.assertTrue(choice.reason)
                            with self.assertRaises(ValueError):
                                frame(choice, .5)
                            continue
                        self.assertEqual(choice.tool, library.rows[rows[0] - 1])
                        self.assertFalse(choice.reason)
                        ties = [t.guid for t in library.eligible if t.diameter == choice.tool.diameter]
                        self.assertEqual(choice.ties, len(ties))
                        self.assertEqual(choice.tool.guid, min(ties))
                        self.assertEqual(choice.sweep, not math.isclose(choice.hole.diameter, choice.tool.diameter))

    def test_straight_slot_disk_union(self):
        study = simulate(self.plates[0], self.libs["Copenhagen.tools"])
        pitch = 4 / 384
        for span in SPANS:
            choice = next(c for c in study.choices if c.slot and math.isclose(c.hole.span, span))
            self.assertEqual(choice.tool.diameter, 4.)
            self.assertIsNone(choice.slot_offset_mm)
            # Measured end-center spans, half-depth plunge, then straight travel.
            # Sample the union at intervals no larger than one pixel.
            for progress, depth, travel in ((.175, 1.25, 0.), (1., 2.5, span), (.35, 2.5, 0.),
                                            (.675, 2.5, span / 2), (0., 0., 0.)):
                with self.subTest(span=span, progress=progress):
                    steps = max(1, math.ceil(travel / pitch))
                    centers = ((191.5 + travel * i / (pitch * steps), 191.5) for i in range(steps + 1))
                    volume = raster_disks(centers, choice.tool.diameter / (2 * pitch), pitch, depth)
                    state = frame(choice, progress)
                    self.assertAlmostEqual(state.depth, depth)
                    self.assertAlmostEqual(state.offset, travel - span / 2)
                    self.assertAlmostEqual(state.removed, volume, delta=.002 * volume)

    def test_archived_and_live_library_losses(self):
        # The exact-width archive projection predates the offset envelope.
        # Every recovered result must be a through slot on this same part.
        for body, old_full, recovered, lost in zip(self.plates, (24, 8), (40, 12), (5, 1), strict=True):
            with self.subTest(plate=body.name):
                active = simulate(body, self.libs["Copenhagen.tools"])
                other = simulate(body, self.libs["Carbide3D.json"])
                result = compare(active, other)
                self.assertEqual(archived_coverage(active), len(active.choices))
                self.assertEqual(archived_coverage(other), old_full)
                self.assertEqual(archived_coverage(active) - archived_coverage(other), lost + recovered)
                self.assertEqual(result["counts"]["lost_full"], lost)
                self.assertEqual(result["counts"]["against"]["full"], old_full + recovered)
                slots = [row for row in result["features"] if row["kind"] == "Through slot"]
                self.assertEqual(len(slots), recovered)
                for row in slots:
                    self.assertEqual(row["library"]["slot_sweep"]["mode"], "straight")
                    self.assertEqual(row["against"]["slot_sweep"]["mode"], "offset")
                    self.assertEqual(row["against"]["status"], "full")
                    self.assertEqual(row["remaining_delta_mm3"], 0.)
                self.assertEqual(compare(other, active)["counts"]["gained_full"], lost)

    def test_seek_and_volume(self):
        # One centered disk and both distinct automatic sweep geometries.
        cases = {}
        for library in self.libs.values():
            for choice in round_holes(simulate(self.plates[0], library)):
                if choice.tool:
                    cases[round(choice.hole.diameter), choice.tool.diameter] = choice
        self.assertEqual(len(cases), 3)
        for key, choice in cases.items():
            with self.subTest(geometry=key):
                expected = math.pi * (key[0] / 2) ** 2 * 2.5
                self.assertEqual(frame(choice, 0).removed, 0)
                self.assertAlmostEqual(frame(choice, 1).removed, expected)
                states = [frame(choice, n/200) for n in range(201)]
                values = [s.removed for s in states]
                self.assertEqual(values, sorted(values))
                for p in (.675, .2, 1., .35, .82, .43, 0.):
                    state = frame(choice, p)
                    self.assertEqual(state, states[round(p*200)])
                    volume = raster_volume(choice, p)
                    self.assertAlmostEqual(state.removed, volume, delta=.002 * expected)
                    points = list(contour(choice, state))
                    area = abs(sum(x*v - y*u for (x, y), (u, v) in zip(points, points[1:] + points[:1]))) / 2
                    self.assertAlmostEqual(area * state.depth, volume, delta=.003 * expected)
                for invalid in (-.1, 1.1, math.nan, math.inf):
                    with self.assertRaises(ValueError):
                        frame(choice, invalid)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("long_plate", "short_plate", "folder"):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    unittest.main(argv=[sys.argv[0]], verbosity=2)

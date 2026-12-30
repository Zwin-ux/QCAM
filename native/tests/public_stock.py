"""Whole-plate volume and random access on two manufacturer STEP files and five libraries."""
import argparse
from dataclasses import replace
from hashlib import sha256
import math
import os
from pathlib import Path
import sys
from threading import Event
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from qcam_core.cutter_library import load_cutters
from qcam_core.part_review import index_part
from qcam_core.plate_stock import analyze_stock, _disjoint
from qcam_core.setup_project import import_step
from qcam_core.simulation import simulate
from tests.public_cutters import FILES


# Reference geometry from the unmodified goBILDA plates. Slot spans are
# measured between cap centers, grouped as short, double and 4 mm longer.
PLATES = (
    ("step:7d339d45bc1b8324045a3fe8a59feb29a4a74ea79a6fd9fe31d2c618ea7a1911",
     144, 24, 5, (24, 6, 10)),
    ("step:a028b681e9aa899326a5f32d244c432665659507f1b53c208d6fd3dba28c684f",
     48, 8, 1, (8, 2, 2)),
)
SPANS = (12 - 8*math.sqrt(2), 24 - 16*math.sqrt(2), 16 - 8*math.sqrt(2))


class PublicStock(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        reader = Path(os.environ["QCAM_READER_PYTHON"])
        plate_paths = (args.long_plate, args.short_plate)
        cls.pins = {path: pin.removeprefix("step:") for path, (pin, *_) in
                    zip(plate_paths, PLATES, strict=True)}
        cls.pins.update({args.folder / name: info[0] for name, info in FILES.items()})
        cls.verify_originals()
        cls.addClassCleanup(cls.verify_originals)
        cls.bodies = [import_step(path, reader, Event()) for path in plate_paths]
        cls.cases = {}
        for name in FILES:
            path = args.folder / name
            library = load_cutters(path, expected_sha256=cls.pins[path])
            for body in cls.bodies:
                study = simulate(body, library)
                cls.cases[body.key, name] = (study, analyze_stock(body, study))

    @classmethod
    def verify_originals(cls):
        for path, pin in cls.pins.items():
            if sha256(path.read_bytes()).hexdigest() != pin:
                raise AssertionError(f"Expected the original {path.name}.")

    def test_independent_balance(self):
        for body, (key, length, small, large, slots) in zip(self.bodies, PLATES, strict=True):
            self.assertEqual(body.key, key)
            initial = 2.5 * length * 48
            small_volume = small * 2.5 * math.pi * 2**2
            large_volume = large * 2.5 * math.pi * 7**2
            slot_volume = sum(n * 2.5 * (4*math.pi + 4*span) for n, span in zip(slots, SPANS))
            target = initial - small_volume - large_volume - slot_volume
            for name in FILES:
                with self.subTest(plate=body.name, library=name):
                    study, stock = self.cases[key, name]
                    self.assertEqual(study.library.sha256, FILES[name][0])
                    self.assertTrue(stock.available, stock.reason)
                    self.assertEqual(stock.reason, "")
                    self.assertEqual((stock.axis, stock.normal), (0, (1., 0., 0.)))
                    self.assertAlmostEqual(stock.initial, initial)
                    self.assertEqual(stock.target, body.mesh["volume"])
                    self.assertAlmostEqual(stock.target, target)
                    self.assertEqual(len(study.choices), small + large + sum(slots))
                    expected = small_volume + slot_volume
                    if name in ("Copenhagen.tools", "Denhac.json", "Langmuir.json"):
                        expected += large_volume
                    self.assertEqual(sum(c.slot and c.tool is not None for c in study.choices), sum(slots))
                    self.assertAlmostEqual(stock.covered, expected)
                    self.assertAlmostEqual(stock.unresolved, initial - target - expected)
                    self.assertAlmostEqual(stock.initial - stock.covered - stock.unresolved, stock.target)

    def test_scrub_and_unresolved(self):
        for (key, name), (study, stock) in self.cases.items():
            with self.subTest(plate=key, library=name):
                completed = 0.
                states = []
                for i, c in enumerate(study.choices):
                    self.assertAlmostEqual(stock.at(i, 0), completed)
                    values = [stock.at(i, n/20) for n in range(21)]
                    self.assertEqual(values, sorted(values))
                    if c.tool is None:
                        self.assertEqual(values, [values[0]] * len(values))
                    else:
                        # Independently check the partially filled disk before
                        # any lateral sweep and the entire footprint at its end.
                        h = c.hole
                        partial = .5 if c.slot or c.sweep else .175
                        added = math.pi * (c.tool.diameter/2)**2 * 2.5 * partial
                        self.assertAlmostEqual(stock.at(i, .175), completed + added)
                        span = min(SPANS, key=lambda v: abs(h.span - v)) if c.slot else 0.
                        completed += 2.5 * (math.pi*(round(h.diameter)/2)**2 + 4*span)
                    self.assertAlmostEqual(values[-1], completed)
                    states.append(values)
                self.assertEqual(stock.at(len(states)-1, 1), stock.covered)
                for i in reversed(range(len(states))):
                    for n in (19, 0, 20, 7, 3, 13):
                        self.assertEqual(stock.at(i, n/20), states[i][n])

    def test_invalid_seek(self):
        study, stock = self.cases[self.bodies[1].key, "Copenhagen.tools"]
        for i in (-1, len(study.choices), .5, False):
            with self.assertRaises(ValueError):
                stock.at(i, 0)
        for t in (-.001, 1.001, math.inf, math.nan, True, None):
            with self.assertRaises(ValueError):
                stock.at(0, t)

    def assertUnavailable(self, body, study):
        stock = analyze_stock(body, study)
        self.assertFalse(stock.available)
        self.assertTrue(stock.reason)
        self.assertEqual((stock.initial, stock.target, stock.covered, stock.unresolved,
                          stock.axis, stock.normal), (None,)*6)
        with self.assertRaises(ValueError):
            stock.at(0, 0)

    def test_stale_or_partial_input(self):
        long, body = self.bodies
        study, _ = self.cases[body.key, "Copenhagen.tools"]
        partial, _ = self.cases[body.key, "Carbide3D.json"]
        other, _ = self.cases[long.key, "Copenhagen.tools"]
        self.assertUnavailable(long, study)
        self.assertUnavailable(replace(body, raw=long.raw), study)
        self.assertUnavailable(body, replace(study, geometry=other.geometry))
        self.assertUnavailable(body, replace(study, library=partial.library))
        self.assertUnavailable(body, replace(study, choices=study.choices[:-1]))
        self.assertUnavailable(body, replace(study, choices=study.choices*2))
        self.assertUnavailable(body, replace(study, other_faces=5))
        self.assertUnavailable(replace(body, mesh=dict(body.mesh, volume=math.nan)), study)
        self.assertUnavailable(replace(body, mesh=dict(body.mesh, volume=body.mesh["volume"]+1)), study)

    def test_library_switch_rejects_stale_hit_miss_or_reason(self):
        body = self.bodies[1]
        full, _ = self.cases[body.key, "Copenhagen.tools"]
        partial, _ = self.cases[body.key, "Carbide3D.json"]
        i = next(i for i, c in enumerate(partial.choices) if c.tool is None)
        hit, miss = full.choices[i], partial.choices[i]
        self.assertEqual(hit.hole, miss.hole)
        self.assertIsNotNone(hit.tool)
        self.assertTrue(miss.reason)
        for study, stale in ((full, miss), (partial, hit), (partial, replace(miss, reason=""))):
            with self.subTest(library=study.library.name, stale_reason=stale.reason):
                mixed = study.choices[:i] + (stale,) + study.choices[i+1:]
                self.assertUnavailable(body, replace(study, choices=mixed))
        # Retain the same slot identity while rejecting a stale assignment in
        # either direction, even when both cutters cover the complete opening.
        i = next(i for i, c in enumerate(full.choices) if c.slot)
        straight, offset = full.choices[i], partial.choices[i]
        self.assertEqual(straight.hole, offset.hole)
        self.assertIsNone(straight.slot_offset_mm)
        self.assertAlmostEqual(offset.slot_offset_mm, .4125)
        for study, stale in ((full, offset), (partial, straight)):
            mixed = study.choices[:i] + (stale,) + study.choices[i + 1:]
            self.assertUnavailable(body, replace(study, choices=mixed))

    def test_exterior_and_overlap_guards(self):
        body = self.bodies[1]
        study, _ = self.cases[body.key, "Copenhagen.tools"]
        mesh = body.mesh
        # Exercise the footprint test directly with repeated real footprints.
        # The independent identity check would reject duplicate events first.
        for c in (study.choices[0], study.choices[-1]):
            with self.assertRaisesRegex(ValueError, "overlap"):
                _disjoint((c, c), mesh["bounds"], mesh["size"], 0)
        # Drop the exact bounds guarantee on one exterior face in memory.
        claimed = {i for c in study.choices for i in c.hole.faces}
        faces = mesh["faces"].copy()
        n = next(i for i in range(len(faces)) if i not in claimed)
        faces[n] = dict(faces[n], extent="envelope")
        altered = dict(mesh, faces=faces)
        index = index_part(altered, body.key)
        self.assertUnavailable(replace(body, mesh=altered, index=index),
                               replace(study, geometry=index.geometry_digest))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("long_plate", "short_plate", "folder"):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    unittest.main(argv=[sys.argv[0]], verbosity=2)

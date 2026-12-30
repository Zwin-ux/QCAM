"""Check automatic blind features against unmodified public STEP and Fusion files."""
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
from qcam_core.openings import scan_openings
from qcam_core.plate_stock import analyze_stock
from qcam_core.setup_project import digest, import_step
from qcam_core.simulation import frame, simulate
from tests.public_cutters import FILES


ORIGINALS = {
    "MINI-fsenzor-box.STEP": "c8b06ef5271166c367d27be13e9c8f93a7ae07707033e4d23bd1ed5997285cb6",
    "MAGNETIC_PLATFORM.STEP": "013d70cf2cbebd0c58b35a6908193a5608f8e8195156de37cc795ee91bc13f7f",
    "Ko-Base.STEP": "c52b54ae04da6d690318fe286540d6ee3036293ca82053d4bc976f185aafebf3",
    "COVERCHECK_BOTTOM.STEP": "2b9b78c100c49496123c06c7da94850c7630f883134e8533d4165c1f7f530c39",
}


def changed(body, table, i, **fields):
    """Disturb a reader measurement in memory. Never write the model."""
    rows = body.mesh[table].copy()
    rows[i] = dict(rows[i], **fields)
    return replace(body, mesh={**body.mesh, table: rows})


class PublicRecesses(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        reader = Path(os.environ["QCAM_READER_PYTHON"])
        cls.models = {}
        for name, sha in ORIGINALS.items():
            path = args.inputs / name
            if digest(path.read_bytes()) != sha:
                raise ValueError(f"Expected the original {name}.")
            cls.models[name] = import_step(path, reader, Event())
        cls.base = cls.models["Ko-Base.STEP"]
        cls.cover = cls.models["COVERCHECK_BOTTOM.STEP"]
        cls.box = cls.models["MINI-fsenzor-box.STEP"]
        cls.platform = cls.models["MAGNETIC_PLATFORM.STEP"]
        cls.libraries = {name: load_cutters(args.folder/name) for name in FILES}

    def test_persistent_identity(self):
        for name, body in self.models.items():
            self.assertEqual(body.key, "step:" + ORIGINALS[name])
            openings = scan_openings(body)
            self.assertEqual(openings, scan_openings(body))
            self.assertEqual(len(openings), len(body.mesh["features"]))
            for i, row in enumerate(openings):
                self.assertEqual(row.key, f"feature:{i}")
                self.assertEqual(row.faces, body.index.items[row.key].face_ids)
                if not row.reason:
                    self.assertEqual(row.center, body.index.items[row.key].center_mm)

    def test_tilted_blind_floors(self):
        rows = scan_openings(self.base)
        self.assertEqual([r.faces for r in rows], [(64, 65), (68, 69), (66, 67), (62, 63)])
        self.assertAlmostEqual(math.dist(rows[0].center, rows[1].center), 99.90122810214)
        self.assertAlmostEqual(math.dist(rows[1].center, rows[2].center), 343.)
        angle = math.radians(5)
        for row in rows:
            self.assertEqual((row.kind, row.reason), ("Blind hole", ""))
            self.assertLess(math.dist(row.axis, (0, -math.sin(angle), -math.cos(angle))), 1e-8)
            self.assertAlmostEqual(row.diameter, 6.1)
            self.assertAlmostEqual(row.depth, .5)
            floor = self.base.mesh["faces"][row.faces[1]]
            self.assertAlmostEqual(floor["area"], math.pi*3.05**2)
            center = tuple((a+b)/2 for a, b in zip(floor["bounds"][:3], floor["bounds"][3:]))
            predicted = tuple(x - .5*d for x, d in zip(row.center, row.axis))
            self.assertLess(math.dist(center, predicted), 1e-7)

    def test_cover_excludes_open_step_and_segment(self):
        blind, through, segment = scan_openings(self.cover)
        self.assertEqual((blind.kind, blind.faces, blind.reason), ("Blind hole", (42, 43), ""))
        self.assertAlmostEqual(blind.diameter, 4.9)
        self.assertAlmostEqual(blind.depth, 3.5)
        self.assertAlmostEqual(blind.center[2] - blind.depth*blind.axis[2], -7.7)
        self.assertEqual((through.kind, through.faces, through.reason), ("Through hole", (68,), ""))
        self.assertAlmostEqual(through.diameter, 4.8)
        self.assertAlmostEqual(through.depth, 4.5)
        self.assertEqual((segment.kind, segment.faces), ("Bore segment", (62,)))
        self.assertTrue(segment.reason)
        # The apparent rectangle at floor 71 has a side stopping below the
        # surrounding rim. It cannot be counted as a closed, full-depth pocket.
        self.assertAlmostEqual(self.cover.mesh["faces"][70]["bounds"][5], -6.2)
        self.assertFalse(any(71 in row.faces for row in (blind, through, segment)))

    def test_sharp_rectangle_and_side_bore(self):
        pocket, blind, *others = scan_openings(self.box)
        self.assertEqual((pocket.kind, pocket.reason, pocket.radius), ("Pocket", "", 0.))
        self.assertEqual(pocket.faces, (132, 128, 129, 130, 131))
        self.assertAlmostEqual(pocket.width, 2.25)
        self.assertAlmostEqual(pocket.length, 6.25)
        self.assertAlmostEqual(pocket.depth, 10.)
        self.assertEqual(pocket.diameter, pocket.width)
        self.assertEqual(pocket.axis, (0, 0, 1))
        self.assertAlmostEqual(abs(pocket.direction[0]), 1.)
        self.assertAlmostEqual(self.box.mesh["faces"][132]["area"], 14.0625)
        self.assertEqual((blind.kind, blind.faces, blind.reason), ("Blind hole", (28, 37), ""))
        self.assertEqual(blind.axis, (0, -1, 0))
        self.assertAlmostEqual(blind.diameter, 2.8)
        self.assertAlmostEqual(blind.depth, 11.6)
        self.assertEqual([c.kind for c in others], ["Through hole"]*2 + ["Bore segment"]*4)
        self.assertTrue(all(c.reason for c in others[2:]))
        for library in self.libraries.values():
            study = simulate(self.box, library)
            choice = study.choices[0]
            self.assertEqual(choice.hole, pocket)
            self.assertAlmostEqual(choice.volume, 140.625)
            self.assertIsNone(choice.tool)
            self.assertTrue(choice.reason)
            if choice.disk is None:
                with self.assertRaises(ValueError):
                    frame(choice, .5)
            else:
                # A partial disk can preview only its own bounded envelope.
                self.assertTrue(choice.partial)
                state = frame(choice, .5)
                self.assertLessEqual(state.depth, min(choice.disk.flute, pocket.depth))
                self.assertGreater(state.removed, 0.)
                self.assertLess(state.removed, choice.volume)
                self.assertGreater(choice.residual, 0.)
            self.assertFalse(analyze_stock(self.box, study).available)

    def test_rotated_slots(self):
        rows = scan_openings(self.platform)
        self.assertEqual([r.kind for r in rows], ["Blind slot"]*6 + ["Bore segment"]*3)
        self.assertEqual([r.faces[0] for r in rows[:6]], [79, 82, 81, 83, 84, 80])
        expected_area = math.pi * 3.175**2 + 6.35 * 20.15
        for row, angle in zip(rows[:6], (-30, 30, 90, 90, 30, -30), strict=True):
            self.assertFalse(row.reason)
            self.assertEqual(row.axis, (0, 0, 1))
            self.assertAlmostEqual(row.width, 6.35)
            self.assertAlmostEqual(row.span, 20.15)
            self.assertAlmostEqual(row.length, 26.5)
            self.assertAlmostEqual(row.depth, 2.2)
            self.assertAlmostEqual(row.radius, 3.175)
            self.assertAlmostEqual(row.center[2], 7.)
            self.assertAlmostEqual(math.degrees(math.atan2(row.direction[1], row.direction[0])), angle)
            floor = self.platform.mesh["faces"][row.faces[0]]
            self.assertAlmostEqual(floor["area"], expected_area)
            self.assertAlmostEqual(floor["bounds"][2], 4.8, delta=1e-5)
        winners = {"Copenhagen.tools": (2, 3), "Carbide3D.json": (7, 1), "Catalyst.json": (2, 2),
                   "Denhac.json": (4, 6), "Langmuir.json": (3, 1)}
        for name, library in self.libraries.items():
            study = simulate(self.platform, library)
            self.assertEqual(study.simulated, 6)
            for c in study.choices[:6]:
                self.assertTrue(c.slot and c.blind)
                self.assertEqual((c.tool.row, c.candidates), winners[name])
                self.assertEqual(c.ties, c.candidates)
                self.assertAlmostEqual(frame(c, 1).removed, expected_area*2.2)
                self.assertAlmostEqual(frame(c, .35).removed, math.pi*3.175**2*2.2)
            for c in study.choices[6:]:
                self.assertTrue(c.reason)
                with self.assertRaises(ValueError):
                    _ = c.volume
            self.assertFalse(analyze_stock(self.platform, study).available)

    def test_missing_or_conflicting_recess_evidence(self):
        cases = (changed(self.platform, "features", 0, ends_xy=[]),
                 changed(self.platform, "features", 0, corner_radius=0.),
                 changed(self.platform, "features", 0, length=26.4),
                 changed(self.platform, "features", 0, span=[26.5, 6.35]),
                 changed(self.platform, "faces", 20, radius=3.),
                 changed(self.platform, "faces", 19, normal=[1., 0., 0.]),
                 changed(self.platform, "faces", 79, area=160.),
                 changed(self.box, "faces", 128, area=60.),
                 changed(self.box, "faces", 129, normal=[-1., 0., 0.]),
                 changed(self.box, "faces", 132, normal=[0., 0., -1.]),
                 changed(self.box, "features", 0, depth=9.))
        for body in cases:
            rows = scan_openings(body)
            self.assertTrue(rows[0].reason)
            self.assertEqual(rows[0].key, "feature:0")
            self.assertEqual(rows[1:], scan_openings(self.models[body.name])[1:])

    def test_inconsistent_floor_or_wall(self):
        body = self.base
        wall, floor = body.mesh["faces"][64:66]
        feature = body.mesh["features"][0]
        for bad in (changed(body, "faces", 65, normal=[-n for n in floor["normal"]]),
                    changed(body, "faces", 65, area=floor["area"]*.99),
                    changed(body, "faces", 65, bounds=wall["bounds"]),
                    changed(body, "faces", 65, extent="envelope"),
                    changed(body, "faces", 64, radius=wall["radius"]*.99),
                    changed(body, "features", 0, axis=[-x for x in feature["axis"]]),
                    changed(body, "features", 0, depth=math.nan),
                    changed(body, "features", 0, faces=[64])):
            first, *others = scan_openings(bad)
            self.assertTrue(first.reason)
            self.assertEqual((first.key, first.kind), ("feature:0", "Blind hole"))
            self.assertTrue(all(not c.reason for c in others))
        duplicate = scan_openings(changed(body, "features", 0, faces=[64, 69]))
        self.assertEqual([bool(r.reason) for r in duplicate], [True, True, False, False])

    def test_automatic_blind_results(self):
        for name, library in self.libraries.items():
            self.assertEqual(library.sha256, FILES[name][0])
            for body, diameter, depth, count in ((self.base, 6.1, .5, 4), (self.cover, 4.9, 3.5, 1)):
                with self.subTest(model=body.name, library=name):
                    study = simulate(body, library)
                    circles = [c for c in study.choices if c.hole.kind == "Blind hole"]
                    self.assertEqual(len(circles), count)
                    for c in circles:
                        self.assertIsNotNone(c.tool)
                        if name == "Copenhagen.tools":
                            self.assertEqual(c.tool.row, 10 if body is self.base else 1)
                        self.assertAlmostEqual(frame(c, 1).removed, math.pi*(diameter/2)**2*depth)
                    for c in study.choices:
                        if c.hole.reason:
                            self.assertIsNone(c.tool)
                            self.assertEqual(c.reason, c.hole.reason)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", type=Path)
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    unittest.main(argv=[sys.argv[0]], verbosity=2)

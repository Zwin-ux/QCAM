"""Reader-only translation checks on original STEP files, with no GUI imports."""
import argparse
from hashlib import sha256
import io
import json
import math
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_Reader
from OCP.TopAbs import TopAbs_SOLID
from qcam_geometry.overlap_worker import volume
from qcam_geometry.step_engine import box, objects, read_solid
from qcam_geometry.sweep import check_sweep

JAW = "eb9be8a39cf72832955cb3899035810aaf8491feb5671f48cb34437e62cec9e2"
DRAWER = "eb2ca0dc954416e628931b09fa0285e4f8809c49c0dbc8bc5962b475bee597bf"
BEARING = "70faa90eef9e3fd4d406feb96d88938d5df16a6388f5d7435ec2b3b9669ef38a"


def original(path, digest):
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != digest:
        raise ValueError("Expected the original public STEP file.")
    return raw


def at(x=0, y=0, z=0):
    # Offsets relative to alignment of the two original bounding-box centres.
    return (6.25 + x, 39.125 + y, -35.1 + z)


class RealSweep(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.jaw, _ = read_solid(original(args.fixtures / "straight-jaw.step", JAW))
        cls.drawer, _ = read_solid(original(args.fixtures / "Voltavox.step", DRAWER))

    def check(self, expected, start, end, *, pair=None, **kwargs):
        result = check_sweep(*(pair or (self.jaw, self.drawer)), start, end, **kwargs)
        json.dumps(result, allow_nan=False)
        self.assertEqual(result["status"], expected, result)
        self.assertLessEqual(result["evaluations"], kwargs.get("max_evaluations", 65))
        if expected != "unassessed":
            self.assertTrue(0 <= result["fraction"] <= 1 and result["gap"] >= 0)
        if expected == "separated":
            self.assertTrue(0 < result["lower_bound"] <= result["gap"])
            self.assertAlmostEqual(math.dist(*result["points"]), result["gap"], delta=1e-5)
        else:
            self.assertIsNone(result["lower_bound"])
        if expected != "overlap":
            self.assertIsNone(result["volume"])
        return result

    def test_clear_endpoints_and_midpoint_hide_overlap(self):
        a, b = at(-120), at(120)
        for p, gap in ((a, 25.5), (at(), 2.25), (b, 25.5)):
            sample = self.check("separated", p, p)
            self.assertAlmostEqual(sample["gap"], gap)
            self.assertEqual(sample["evaluations"], 1)
        limited = self.check("uncertain", a, b, max_evaluations=3)
        self.assertEqual(limited["evaluations"], 3)
        common = []
        found = self.check("overlap", a, b, on_overlap=common.append)
        self.assertEqual(found["fraction"], .25)
        self.assertEqual(found["gap"], 0)
        self.assertAlmostEqual(found["volume"], 240.)
        self.assertEqual(len(common), 1)
        self.assertAlmostEqual(volume(common[0]), found["volume"])
        self.assertEqual(self.check("overlap", a, b), found)

    def test_distance_lower_bound_across_intervals(self):
        # The outer vertical drawer wall stays 25.5 mm away.
        a, b = at(120, -30), at(120, 30)
        for p, q in ((a, b), (b, a)):
            result = self.check("separated", p, q)
            self.assertAlmostEqual(result["gap"], 25.5)
            self.assertLess(result["lower_bound"], 25.5)
            self.assertGreater(result["evaluations"], 2)

    def test_contact_and_thin_sliver(self):
        for height in (-2.25, -2.24999, -2.25001):
            p = at(z=height)
            result = self.check("uncertain", p, p)
            self.assertLessEqual(result["gap"], result["band_mm"])
        self.check("overlap", at(z=-2.25), at(6))

    def test_invalid_and_failed_query(self):
        for point in ((1, 2), (0, math.nan, 1), (False, 0, 1)):
            self.check("unassessed", point, at())
        self.check("unassessed", at(), at(), pair=(None, self.drawer))
        with patch("qcam_geometry.sweep.BRepExtrema_DistShapeShape", side_effect=RuntimeError):
            self.check("unassessed", at(), at())

    def test_public_ball_and_cylindrical_bore(self):
        if not args.bearing:
            self.skipTest("Supply --bearing 1613-0516-0008.STEP")
        reader = STEPControl_Reader()
        raw = original(args.bearing, BEARING)
        self.assertEqual(reader.ReadStream("bearing.step", io.BytesIO(raw)), IFSelect_RetDone)
        self.assertTrue(reader.TransferRoots())
        ball = objects(reader.OneShape(), TopAbs_SOLID).FindKey(2)
        bounds = box(ball)
        center = [(bounds[i] + bounds[i + 3]) / 2 for i in range(3)]
        self.assertAlmostEqual(volume(ball), 4 * math.pi * 1.5**3 / 3)

        def position(x, z=-6.5):
            return (x - center[0], 7.5 - center[1], z - center[2])

        pair = ball, self.jaw
        result = self.check("separated", position(8, -12), position(8, 1), pair=pair)
        self.assertAlmostEqual(result["gap"], 2.117 - 1.5, delta=1e-5)
        self.assertLessEqual(result["lower_bound"], 2.117 - 1.5)
        tangent = position(8.617)
        self.check("uncertain", tangent, tangent, pair=pair)
        partial = self.check("overlap", position(8), position(8.7), pair=pair)
        self.assertTrue(0 < partial["volume"] < volume(ball))
        inside = self.check("overlap", position(14), position(14), pair=pair)
        self.assertAlmostEqual(inside["volume"], volume(ball))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixtures", type=Path)
    parser.add_argument("--bearing", type=Path)
    args = parser.parse_args()
    unittest.main(argv=[sys.argv[0]], verbosity=2)

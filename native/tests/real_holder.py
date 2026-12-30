"""Check the five original public Fusion exports and the isolated holder reader."""
import argparse
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def check_reader():
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    from OCP.TopAbs import TopAbs_SOLID
    from qcam_geometry.holder import holder_solid

    profiles = json.load(sys.stdin)
    assert len(profiles) == 4
    radius = 1.328 * 25.4 / 2
    height = 1.5 * 25.4
    expected = (-radius, -radius, 0, radius, radius, height)
    for segments in profiles:
        shape = holder_solid(segments)
        assert shape.ShapeType() == TopAbs_SOLID
        box = Bnd_Box()
        BRepBndLib.AddOptimal_s(shape, box, False, False)
        assert math.dist(box.Get(), expected) < 1e-7
        props = GProp_GProps()
        BRepGProp.VolumeProperties_s(shape, props)
        assert math.isclose(props.Mass(), math.pi * radius**2 * height)
        assert math.dist(props.CentreOfMass().Coord(), (0, 0, height / 2)) < 1e-7
    for bad in ([], profiles[0] * 65, [profiles[0][0][:2]],
                [[True, radius, radius]], [[height, math.nan, radius]]):
        with unittest.TestCase().assertRaises(ValueError):
            holder_solid(bad)
    assert "PySide6" not in sys.modules


class PublicHolder(unittest.TestCase):
    def test_originals(self):
        from qcam_core.cutter_library import load_cutters
        from tests.public_cutters import FILES

        for name, (digest, _, count) in FILES.items():
            source = folder / name
            library = load_cutters(source)
            self.assertEqual(library.sha256, digest)
            self.assertEqual(len(library.eligible), count)
            for row in library.rows:
                self.assertIsNone(row.stickout)
                if name != "Langmuir.json" or row.row == 2:
                    self.assertEqual(row.segments, ())
                    self.assertTrue(row.holder_issue)
                    continue
                self.assertFalse(row.holder_issue)
                self.assertEqual(row.holder_name, "Langmuir Collet" if row.row == 1
                                 else "Langmuir ER20 Collet Holder")
                self.assertEqual(row.segments, ((1.5 * 25.4, 1.328 * 25.4, 1.328 * 25.4),))
            self.assertEqual(sha256(source.read_bytes()).hexdigest(), digest)
        self.assertNotIn("OCP", sys.modules)

    def test_incomplete_holder_does_not_change_cutter(self):
        from qcam_core.cutter_library import _cutter
        from tests.public_cutters import FILES

        raw = (folder / "Langmuir.json").read_bytes()
        self.assertEqual(sha256(raw).hexdigest(), FILES["Langmuir.json"][0])
        item = json.loads(raw)["data"][0]
        holder = item["holder"]
        original = _cutter(1, item)
        # Isolate metadata failures in memory only. Never edit a source library.
        segment, = holder["segments"]
        bad = [None, dict(holder, unit=None), dict(holder, segments=[]),
               dict(holder, segments=[segment] * 65), dict(holder, type=item["type"]),
               dict(holder, segments=[dict(segment, unit="millimeters")])]
        for field in ("height", "lower-diameter", "upper-diameter"):
            for value in (0, -1, None, False, "1", 1e30, math.inf, math.nan):
                bad.append(dict(holder, segments=[segment, {**segment, field: value}]))
        for value in bad:
            row = _cutter(1, dict(item, holder=value))
            self.assertTrue(row.holder_issue)
            self.assertEqual(row.segments, ())
            self.assertIsNone(row.stickout)
            self.assertEqual((row.reason, row.diameter, row.flute),
                             ("", original.diameter, original.flute))

    def test_isolated_solid(self):
        from qcam_core.cutter_library import load_cutters
        from tests.public_cutters import FILES

        library = load_cutters(folder / "Langmuir.json")
        self.assertEqual(library.sha256, FILES[library.name][0])
        profiles = [row.segments for row in library.eligible]
        subprocess.run([os.environ["QCAM_READER_PYTHON"], "-IB", __file__, "--reader"],
                       input=json.dumps(profiles, allow_nan=False), text=True, check=True, timeout=20)
        self.assertNotIn("OCP", sys.modules)


if __name__ == "__main__":
    if sys.argv[1:] == ["--reader"]:
        check_reader()
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("folder", type=Path)
        folder = parser.parse_args().folder
        unittest.main(argv=[sys.argv[0]], verbosity=2)

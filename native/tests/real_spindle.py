"""OCP-only checks on the pinned HTNC kit and the optional public wheel assembly."""
import argparse
from hashlib import sha256
import io
import json
import math
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from OCP.TCollection import TCollection_AsciiString
from OCP.TopAbs import TopAbs_VERTEX
from qcam_geometry import spindle_import as spindle
from qcam_geometry import step_engine as step

HTNC = "643509f1d7cf1586aef86280c003ba1c892ffc302355c1ed0710394095599c1d"
WHEEL = "2d00aabe5586487599c1b83375ec162e122141a924092d7be27b3e3667a3d0da"
HEIGHT = 38.1


def vertices(shape):
    points = step.objects(shape, TopAbs_VERTEX)
    return [step.BRep_Tool.Pnt_s(step.TopoDS.Vertex_s(points.FindKey(i+1))).Coord()
            for i in range(points.Extent())]


class RealSpindle(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = args.spindle.read_bytes()
        if sha256(cls.raw).hexdigest() != HTNC:
            raise ValueError("Supply the original HTNC kit.")
        cls.original = spindle.read_solids(cls.raw, HTNC)

    def align(self, indices, datum=(0, 0, 0), axis="+Y", height=HEIGHT):
        return spindle.spindle_solids(self.raw, HTNC, height, indices, datum, axis)

    def test_source_order_and_n27_alignment(self):
        info = spindle.list_solids(self.raw, HTNC)
        self.assertEqual(json.loads(json.dumps(info, allow_nan=False)),
                         spindle.describe_solids(self.original))
        self.assertEqual([s["index"] for s in info], [1, 2, 3, 4, 5])
        self.assertAlmostEqual(info[4]["bounds"][0], 67.5, delta=1e-5)
        placed = spindle.describe_solids(self.align([1, 2, 3]))
        expected = [(32.5, .5, 194., 575044.9733006), (9.5, 0., 10., 1281.8944627),
                    (33.5, 194., 216., 77564.3518208)]
        self.assertEqual(len(placed), len(expected))
        for source, moved, (r, a, b, volume) in zip(info, placed, expected):
            self.assertLess(math.dist(source["bounds"], (-r, a, -r, r, b, r)), 1e-5)
            self.assertLess(math.dist(moved["bounds"], (-r, -r, HEIGHT+a, r, r, HEIGHT+b)), 1e-5)
            self.assertAlmostEqual(moved["volume"], volume, delta=1e-5)

    def test_all_signed_axes_preserve_group(self):
        # Verify every vertex, including an off-axis member, in reverse selection order.
        datum = (3.5, -4., 7.25)
        rotations = {"+X": lambda x, y, z: (-z, y, x), "-X": lambda x, y, z: (z, y, -x),
                     "+Y": lambda x, y, z: (x, -z, y), "-Y": lambda x, y, z: (x, z, -y),
                     "+Z": lambda x, y, z: (x, y, z), "-Z": lambda x, y, z: (x, -y, -z)}
        for axis, rotate in rotations.items():
            with self.subTest(axis=axis):
                placed = self.align((5, 2), datum, axis)
                self.assertEqual(len(placed), 2)
                for index, solid in zip((5, 2), placed):
                    before, after = vertices(self.original[index-1]), vertices(solid)
                    self.assertEqual(len(before), len(after))
                    for pt, actual in zip(before, after):
                        x, y, z = rotate(*(v-d for v, d in zip(pt, datum)))
                        self.assertLess(math.dist(actual, (x, y, z+HEIGHT)), 1e-6)

    def test_invalid_request_cannot_return_partial_group(self):
        with self.assertRaises(ValueError):
            spindle.read_solids(self.raw, "0"*64)
        for indices in ((), [1, 1], [0], [True], [1.], [1, 6], list(range(1, 18))):
            with self.assertRaises(ValueError):
                self.align(indices)
        for opts in (dict(axis="Y"), dict(axis="+A"), dict(height=-1), dict(height=math.inf),
                     dict(height=True), dict(datum=(0, 0)), dict(datum=[0, 0, math.nan])):
            with self.assertRaises(ValueError):
                self.align([1], **opts)

    def test_missing_labels_on_public_wheel(self):
        if not args.wheel:
            self.skipTest("Supply the public wheel STEP to check missing labels.")
        raw = args.wheel.read_bytes()
        self.assertEqual(sha256(raw).hexdigest(), WHEEL)
        reader = step.STEPControl_Reader()
        self.assertEqual(reader.ReadStream("wheel.step", io.BytesIO(raw)), step.IFSelect_RetDone)
        checks = reader.WS().ModelCheckList(False)
        checks.Start()
        counts = {}
        while checks.More():
            check = checks.Value()
            if check.HasFailed():
                self.assertTrue(spindle._missing_label(check))
                entity = type(check.Entity()).__name__
                counts[entity] = counts.get(entity, 0) + 1
                for message in ("Parameter n0.2 (name) not a quoted String", "Failed to read location"):
                    bad = Mock(wraps=check)
                    bad.CFail.return_value = message
                    self.assertFalse(spindle._missing_label(bad))
                two = Mock(wraps=check)
                two.NbFails.return_value = 2
                self.assertFalse(spindle._missing_label(two))
            checks.Next()
        self.assertEqual(counts, {k:32 for k in spindle._NAME_FIELDS})

    def test_wheel_59_occurrences_match_flat_transfer(self):
        if not args.wheel:
            self.skipTest("Supply the public wheel STEP to compare placed solids.")
        from OCP.TopExp import TopExp_Explorer
        from qcam_geometry import assembly_engine

        raw = args.wheel.read_bytes()
        self.assertEqual(sha256(raw).hexdigest(), WHEEL)
        assembly = assembly_engine.analyze(args.wheel)
        self.assertEqual(assembly["step_id"], WHEEL)
        leaves = [node for node in assembly["components"] if not node["children"]]
        # Pin the one-based paths, including each nested copy, in source order.
        paths = [tuple(node["path"]) for node in leaves]
        self.assertEqual(len(set(paths)), 59)
        self.assertEqual(paths, [(1,), (2,), *((3, i, j) for i in range(1, 17) for j in range(1, 4)),
                                 *((4, i) for i in range(1, 9)), (5,)])
        records = spindle.list_solids(raw, WHEEL)
        self.assertEqual([row["index"] for row in records], list(range(1, 60)))

        # A fresh plain transfer and a flat OCP explorer independently check
        # both the XDE hierarchy and the spindle reader's recursive numbering.
        reader = step.STEPControl_Reader()
        self.assertEqual(reader.ReadStream("wheel.step", io.BytesIO(raw)), step.IFSelect_RetDone)
        reader.SetSystemLengthUnit(1.)
        self.assertEqual(reader.NbRootsForTransfer(), 1)
        self.assertEqual(reader.TransferRoots(), 1)
        self.assertEqual(reader.NbShapes(), 1)
        flat = TopExp_Explorer(reader.OneShape(), step.TopAbs_SOLID)
        definitions = {}
        for path, node, row in zip(paths, leaves, records):
            self.assertTrue(flat.More(), path)
            solid = flat.Current()
            flat.Next()
            with self.subTest(path=path, index=row["index"]):
                self.assertEqual(node["solids"], 1)
                first = definitions.setdefault(node["definition"], solid)
                self.assertTrue(solid.IsPartner(first))
                matrix = solid.Location().Transformation()
                pose = [matrix.Value(i, j) for i in range(1, 4) for j in range(1, 5)]
                self.assertLess(math.dist(node["transform"], pose), 1e-7)
                bounds = step.Bnd_Box()
                step.BRepBndLib.AddOptimal_s(solid, bounds, False, False)
                props = step.GProp_GProps()
                step.BRepGProp.VolumeProperties_s(solid, props)
                self.assertGreater(props.Mass(), 0)
                for measured in (node, row):
                    self.assertLess(math.dist(measured["bounds"], bounds.Get()), 1e-6)
                    self.assertAlmostEqual(measured["volume"], props.Mass(), delta=1e-5)
        self.assertFalse(flat.More())
        self.assertEqual(len(definitions), 6)

        # Select the same member of all sixteen groups in reverse order. An
        # extra valid occurrence must be rejected before moving any of them.
        indices = [i for i, path in enumerate(paths, 1) if path[0] == 3 and path[-1] == 1][::-1]
        self.assertEqual(len(indices), 16)
        group = spindle.spindle_solids(raw, WHEEL, HEIGHT, indices, (0., 0., 0.), "+Z")
        self.assertEqual(len(group), 16)
        for index, moved in zip(indices, spindle.describe_solids(group)):
            source = records[index-1]
            expected = [v + HEIGHT if i in (2, 5) else v for i, v in enumerate(source["bounds"])]
            self.assertLess(math.dist(moved["bounds"], expected), 1e-6, index)
            self.assertAlmostEqual(moved["volume"], source["volume"], delta=1e-5, msg=index)
        with self.assertRaisesRegex(ValueError, "distinct numbered STEP solids"):
            spindle.spindle_solids(raw, WHEEL, HEIGHT, indices + [1], (0., 0., 0.), "+Z")
        self.assertEqual(args.wheel.read_bytes(), raw)

    def test_reader_rejects_incomplete_or_ambiguous_transfer(self):
        # Inject faults at the kernel boundary without editing or generating CAD.
        with patch.object(spindle, "STEPConstruct_ExternRefs") as refs:
            refs.return_value.NbExternRefs.return_value = 1
            with self.assertRaisesRegex(ValueError, "External"):
                self.align([1])
        reader = Mock(wraps=step.STEPControl_Reader())
        reader.OneShape.return_value = self.original[0]
        with patch.object(step, "STEPControl_Reader", return_value=reader):
            with self.assertRaisesRegex(ValueError, "Missing"):
                self.align([1])
        for units in ((), ("unknown",), ("millimetre", "inch")):
            def file_units(lengths, *_):
                for unit in units:
                    lengths.Append(TCollection_AsciiString(unit))
            reader = Mock(wraps=step.STEPControl_Reader())
            reader.FileUnits.side_effect = file_units
            with patch.object(step, "STEPControl_Reader", return_value=reader):
                with self.assertRaisesRegex(ValueError, "units"):
                    self.align([1])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("spindle", type=Path)
    parser.add_argument("--wheel", type=Path)
    args = parser.parse_args()
    unittest.main(argv=[sys.argv[0]], verbosity=2)

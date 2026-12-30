"""Keep manual comparisons reproducible, bounded and independent of original file paths."""

from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

import design_plan
import project
from studio import design_pair as compare


def plate(length):
    pad = dict(op="pad", shape="rectangle", width=100, height=60, angle=0, radius=0, x=0, y=0, z=0, depth=8)
    slot = dict(op="through", shape="slot", length=length, width=10, angle=0, x=0, y=0)
    return design_plan.dumps(dict(format="qcam.design/1", units="mm", features=[pad, slot]))


def pair():
    return compare.Pair(compare.Snapshot("Plate A", plate(36)), compare.Snapshot("Plate B", plate(44)))


def stub():
    before = dict(plan=sha256(plate(36)).hexdigest(), step="1" * 64, geometry=dict(volume_mm3=45_000))
    after = dict(plan=sha256(plate(44)).hexdigest(), step="2" * 64, geometry=dict(volume_mm3=44_360))
    for side in (before, after):
        side["geometry"]["bounds_mm"] = [-50, -30, 0, 50, 30, 8]
    return dict(
        before=before,
        after=after,
        material=dict(
            added=dict(volume_mm3=0, bounds_mm=None),
            removed=dict(volume_mm3=640, bounds_mm=[-22, -5, 0, 22, 5, 8]),
            net_volume_mm3=-640,
        ),
    )


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def rehash(value):
    # Integrity is a consistency check. Anyone can re-hash a file.
    body = {k: v for k, v in value.items() if k != "record_sha256"}
    return encode(dict(body, record_sha256=sha256(encode(body)).hexdigest()))


class DocumentTests(unittest.TestCase):
    def test_snapshot_and_round_trip(self):
        first = pair()
        raw = compare.dumps(first, stub())
        restored = compare.loads(raw)
        self.assertEqual(restored.payload(), first.payload())
        self.assertNotIn(b"Plate A", first.payload())
        self.assertEqual(restored.before.step, "1" * 64)
        self.assertEqual(restored.after.step, "2" * 64)
        self.assertEqual(restored.after.name, "Plate B")
        self.assertEqual(compare.dumps(restored, stub()), raw)
        restored.before.design()["features"].clear()
        self.assertEqual(restored.payload(), first.payload())

    def test_invalid_json_and_bounded_input(self):
        raw = compare.dumps(pair(), stub())
        for data in (
            b"",
            b"[",
            b"\xff",
            raw + raw,
            raw + b" " * compare.LIMIT,
            b"[" * 3000 + b"]" * 3000,
            raw.replace(b'"units":"mm"', b'"units":"mm","units":"mm"', 1),
            raw.replace(b'"volume_mm3":0', b'"volume_mm3":NaN'),
            raw.replace(b'"volume_mm3":0', b'"volume_mm3":1e999'),
            raw.replace(b'"Plate B"', b'"Plate C"'),
        ):
            with self.subTest(data=data[:60]), self.assertRaises(ValueError):
                compare.loads(data)

    def test_resigned_invalid_data_cannot_supply_paths_or_override_geometry(self):
        original = json.loads(compare.dumps(pair(), stub()))
        for path, value in (
            ("units", "inches"),
            ("format", "qcam.design/1"),
            ("filename", "sample.step"),
            ("before.design.units", "cm"),
            ("before.design.path", "input.step"),
            ("after.step_sha256", "abc"),
            ("after.design_sha256", "a" * 64),
            ("before.step_sha256", None),
            ("before.design", None),
            ("after.name", "../part"),
            ("after.name", "file:x"),
            ("after.name", "a\\b"),
            ("after.name", "foo\nbar"),
            ("before.name", "a\u202ebolted"),
            ("before.name", ""),
            ("after.name", "."),
            ("after.name", "a" * 181),
            ("material.added.volume_mm3", False),
            ("material.removed.volume_mm3", -640),
            ("material.net_volume_mm3", -1),
            ("material.added.bounds_mm", [0] * 6),
            ("material.removed.bounds_mm", [-22, -5, 0, 22, 5, False]),
            ("material.removed.bounds_mm", [-22, -5, 0, 22, 5, 0.1]),
            ("material.removed.bounds_mm", None),
            ("material.removed.bounds_mm", "unknown"),
        ):
            record = deepcopy(original)
            target = record
            *prefix, field = path.split(".")
            for name in prefix:
                target = target[name]
            target[field] = value
            with self.subTest(path=path), self.assertRaises(ValueError):
                compare.loads(rehash(record))

    def test_replay_validates_names_and_both_directions(self):
        data = json.loads(compare.dumps(pair(), stub()))
        data["after"]["name"] = "Révision B"
        for key in ("added", "removed"):
            region = data["material"][key]
            region["volume_mm3"] += 1
            region["bounds_mm"] = [-22, -5, 0, 22, 5, 8]
        restored = compare.loads(rehash(data))
        self.assertEqual(restored.after.name, "Révision B")
        with self.assertRaises(ValueError):
            compare.dumps(restored, stub())
        del data["material"]["added"]
        with self.assertRaises(ValueError):
            compare.loads(rehash(data))

    def test_refuses_invalid_in_memory_snapshots(self):
        for value in (b"", b"{}\n", bytearray(plate(36)), plate(36) + b"\n"):
            with self.assertRaises(ValueError):
                compare.Snapshot("Plate", value)
        with self.assertRaises(ValueError):
            compare.Snapshot("Plate", plate(36), step="A" * 64)


@unittest.skipUnless(project.has_step(), "Requires optional verified STEP support")
class PairWorkerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = TemporaryDirectory(prefix="qcam-design-")
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.root = Path(cls.tmp.name)
        cls.request = pair()
        cls.raw = encode(compare.build(cls.request.payload(), cls.root))
        cls.report = compare.verify(cls.raw, cls.request, cls.root)

    def test_reopen_in_fresh_worker(self):
        report = self.report
        self.assertAlmostEqual(report["material"]["net_volume_mm3"], -640, places=8)
        self.assertEqual(report["material"]["added"], dict(volume_mm3=0, bounds_mm=None))
        self.assertIsNone(report["meshes"]["added"])
        self.assertEqual(report["material"]["removed"]["bounds_mm"], [-22, -5, 0, 22, 5, 8])
        with self.assertRaises(ValueError):
            compare.mesh_file(self.root, report, "../../model")
        original = compare.dumps(self.request, report)
        reopened = compare.loads(original)
        with TemporaryDirectory(prefix="qcam-design-") as work:
            process = subprocess.run(
                [
                    sys.executable,
                    "-IB",
                    str(Path(compare.__file__).with_name("design_build.py")),
                    "--compare",
                ],
                cwd=work,
                env={"HOME": work, "TMPDIR": work, "PATH": os.defpath},
                input=reopened.payload(),
                capture_output=True,
                timeout=60,
                check=True,
            )
            fresh = compare.verify(process.stdout, reopened, Path(work))
            self.assertEqual(original, compare.dumps(reopened, fresh))
            self.assertEqual(sorted(os.listdir(work)), ["after", "before", "removed.mesh"])

    def test_reversed_order_uses_the_other_direction(self):
        swapped = compare.Pair(self.request.after, self.request.before)
        with TemporaryDirectory(prefix="qcam-design-") as work:
            report = compare.verify(encode(compare.build(swapped.payload(), Path(work))), swapped, Path(work))
            self.assertIsNone(report["meshes"]["removed"])
            self.assertAlmostEqual(report["material"]["added"]["volume_mm3"], 640)
            self.assertAlmostEqual(report["material"]["net_volume_mm3"], 640)
            self.assertEqual(report["material"]["added"]["bounds_mm"], [-22, -5, 0, 22, 5, 8])
            self.assertNotEqual(report["meshes"]["added"], self.report["meshes"]["removed"])

    def test_changed_receipts_and_rehashed_records_refused(self):
        for path, value in (
            ("after.plan", "5" * 64),
            ("before.step", "3" * 64),
            ("after.mesh", "bad"),
            ("before.stages", []),
            ("material.net_volume_mm3", 640),
            ("material.removed.bounds_mm", [-52, -5, 0, 22, 5, 8]),
            ("meshes.added", "0" * 64),
            ("meshes.removed", None),
            ("meshes.path", "before/part.mesh"),
        ):
            changed = deepcopy(self.report)
            target = changed
            *prefix, field = path.split(".")
            for k in prefix:
                target = target[k]
            target[field] = value
            with self.subTest(path=path), self.assertRaises(ValueError):
                compare.verify(encode(changed), self.request, self.root)
        for side in ("before", "after"):
            record = json.loads(compare.dumps(self.request, self.report))
            record[side]["step_sha256"] = "f" * 64
            restored = compare.loads(rehash(record))
            with self.assertRaises(ValueError):
                compare.verify(self.raw, restored, self.root)
        with self.assertRaises(ValueError):
            compare.verify(self.raw, compare.Pair(self.request.after, self.request.before), self.root)

    def test_changed_preview_or_step_refused(self):
        for name in (
            "before/part.mesh",
            "after/part.mesh",
            "before/model.step",
            "after/model.step",
            "removed.mesh",
        ):
            path = self.root / name
            raw = path.read_bytes()
            try:
                path.write_bytes(raw + b"x")
                with self.subTest(changed=name), self.assertRaises(ValueError):
                    compare.verify(self.raw, self.request, self.root)
            finally:
                path.write_bytes(raw)

    def test_rejects_worker_input_before_writes(self):
        with TemporaryDirectory(prefix="qcam-design-") as work:
            folder = Path(work)
            for data in (
                b"[]",
                b"{}",
                encode(dict(before={}, after={})),
                self.request.payload() + b" " * compare.LIMIT,
            ):
                with self.assertRaises(ValueError):
                    compare.build(data, folder)
            self.assertEqual(list(folder.iterdir()), [])
            (folder / "keep").write_bytes(b"untouched")
            with self.assertRaises(ValueError):
                compare.build(self.request.payload(), folder)
            self.assertEqual((folder / "keep").read_bytes(), b"untouched")

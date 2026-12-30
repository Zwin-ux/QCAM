"""Verify portable plate-project replay on the original short goBILDA plate."""
import argparse
from copy import deepcopy
import json
import math
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
from threading import Event
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT / "launch.py"))["verify"]()
sys.path.insert(0, str(ROOT))

from qcam_core import bore_revision, plate_edit, plate_project, setup_project
from qcam_core.cutter_library import load_cutters
from qcam_core.simulation import simulate
from tests.public_cutters import FILES
from tests.public_stock import PLATES


HEADER_LIMIT = 16384
LIBRARY = "Copenhagen.tools"


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")


def seal(obj, key):
    obj.pop(key, None)
    obj[key] = setup_project.digest(canonical(obj))


def pack_header(header, step):
    seal(header, "header_sha256")
    return canonical(header) + b"\n" + step


def pinned_library(path):
    library = load_cutters(path)
    assert library.sha256 == FILES[path.name][0] == setup_project.digest(path.read_bytes())
    return library


def check_bore(reopened, diameter):
    child, revised, index = reopened.result
    assert reopened.source.key == PLATES[1][0] == reopened.study.source_key
    assert reopened.source.index.geometry_digest == reopened.study.geometry
    assert reopened.record["library"] == reopened.study.library.sha256
    assert reopened.record["geometry"] == reopened.study.geometry
    assert child.key == revised.source_key == "step:" + reopened.record["child"]
    assert child.key == "step:" + setup_project.digest(child.raw)
    assert math.isclose(reopened.study.choices[reopened.index].hole.diameter, 14, abs_tol=1e-6)
    assert math.isclose(revised.choices[index].hole.diameter, diameter, abs_tol=1e-6)
    removed = math.pi * (diameter**2 - 14**2) * 2.5 / 4
    assert math.isclose(reopened.source.mesh["volume"] - child.mesh["volume"], removed,
                        abs_tol=1e-6)


def cold_reader(project, library_path, reader):
    assert {path.name for path in Path.cwd().iterdir()} == {project.name, library_path.name}
    packed = project.read_bytes()
    library = pinned_library(library_path)
    reopened = plate_project.restore(packed, library, reader, Event())
    check_bore(reopened, 15)
    prior = reopened.record
    assert prior["active"] == "original"
    assert plate_project.pack(reopened.source, prior) == packed

    child, study, index, receipt = plate_edit.rebuild(
        reopened.source, reopened.study, reopened.index, 15.5, reader, Event())
    second = bore_revision.create(receipt)
    assert second["active"] == "child"
    assert math.isclose(second["before_mm"], 14, abs_tol=1e-6)
    assert math.isclose(second["after_mm"], 15.5, abs_tol=1e-6)
    assert second["source"] == prior["source"] and second["child"] != prior["child"]
    assert math.isclose(study.choices[index].hole.diameter, 15.5, abs_tol=1e-6)
    updated = plate_project.restore(plate_project.pack(reopened.source, second),
                                    library, reader, Event())
    check_bore(updated, 15.5)
    assert updated.record == second and updated.result[0].raw == child.raw
    assert reopened.record == prior and project.read_bytes() == packed
    print(canonical(prior).decode("ascii"))


class PortablePlate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.reader = Path(os.environ["QCAM_READER_PYTHON"]).absolute()
        cls.library_path = args.libraries / LIBRARY
        cls.library = pinned_library(cls.library_path)
        cls.other = pinned_library(args.libraries / "Carbide3D.json")
        cls.source = setup_project.import_step(args.plate, cls.reader, Event())
        assert cls.source.key == PLATES[1][0]
        cls.study = simulate(cls.source, cls.library)
        cls.child, _, _, receipt = plate_edit.rebuild(
            cls.source, cls.study, 0, 15, cls.reader, Event())
        cls.record = bore_revision.create(receipt)
        cls.packed = plate_project.pack(cls.source, cls.record)
        cls.header_bytes, cls.step = cls.packed.split(b"\n", 1)
        cls.header = json.loads(cls.header_bytes)

    def test_format_and_active_state(self):
        self.assertEqual(self.step, self.source.raw)
        self.assertLessEqual(len(self.header_bytes), HEADER_LIMIT)
        self.assertEqual(plate_project.MAX_BYTES, HEADER_LIMIT + 1 + setup_project.STEP_LIMIT)
        self.assertEqual(self.header, {
            "schema": "qcam.plate/1",
            "rebuild": "plate_edit/1",
            "configuration": "default",
            "source": {"name": self.source.name, "unit": self.source.mesh["units"],
                       "size": len(self.source.raw)},
            "revision": self.record,
            "header_sha256": self.header["header_sha256"],
        })
        self.assertEqual(pack_header(deepcopy(self.header), self.step), self.packed)
        self.assertEqual(plate_project.pack(self.source, self.record), self.packed)

        restored = plate_project.restore(self.packed, self.library, self.reader, Event())
        check_bore(restored, 15)
        self.assertIsNot(restored.source, self.source)
        self.assertIsNot(restored.study, self.study)
        self.assertEqual(restored.source.raw, self.source.raw)
        self.assertEqual(restored.result[0].raw, self.child.raw)
        self.assertEqual(restored.record, self.record)
        incoming = restored.record
        incoming["axis"][0] = 9
        incoming["active"] = "original"
        self.assertEqual(restored.record, self.record)
        original = bore_revision.undo(restored.record)
        self.assertEqual(original["active"], "original")
        self.assertEqual(bore_revision.redo(original), self.record)

    def test_relocated_project_cold_reopen_and_second_edit(self):
        original = bore_revision.undo(self.record)
        with tempfile.TemporaryDirectory(prefix="qcam-portable-test-") as folder:
            folder = Path(folder)
            saved = folder / "Plate.qplate"
            packed = plate_project.pack(self.source, original)
            saved.write_bytes(packed)
            relocated = folder / "relocated"
            relocated.mkdir()
            project = saved.rename(relocated / "Renamed.qplate")
            (relocated / self.library_path.name).write_bytes(self.library_path.read_bytes())
            proc = subprocess.run(
                [sys.executable, "-IB", Path(__file__).resolve(), "--cold", project.name,
                 self.library_path.name],
                cwd=relocated, capture_output=True, text=True, timeout=90,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertEqual(json.loads(proc.stdout.splitlines()[-1]), original)
            self.assertEqual(project.read_bytes(), packed)

    def test_rejections_before_geometry_import(self):
        def changed(field, value):
            header = deepcopy(self.header)
            header[field] = value
            return pack_header(header, self.step)

        source = self.header["source"]
        revision = deepcopy(self.record)
        del revision["after_mm"]
        seal(revision, "record_sha256")
        bad_checksum = {**self.header, "header_sha256": "0" * 64}
        changed_step = deepcopy(self.header)
        changed_step["source"]["size"] = len(self.child.raw)
        oversized = b"x" * (plate_project.MAX_BYTES + 1)
        rejected = {
            "future schema": changed("schema", "qcam.plate/2"),
            "future rebuild": changed("rebuild", "plate_edit/2"),
            "unknown configuration": changed("configuration", "other"),
            "extra field": changed("extra", 1),
            "path as basename": changed("source", {**source, "name": "../" + source["name"]}),
            "unknown unit": changed("source", {**source, "unit": "unknown"}),
            "boolean size": changed("source", {**source, "size": True}),
            "missing edit metadata": changed("revision", revision),
            "noncanonical header": b" " + self.packed,
            "non-ASCII header": b"\xff" + self.packed,
            "invalid JSON": b"{\n" + self.step,
            "duplicate field": b'{"schema":"qcam.plate/1",' + self.packed[1:],
            "bad header checksum": canonical(bad_checksum) + b"\n" + self.step,
            "empty STEP": self.header_bytes + b"\n",
            "truncated STEP": self.packed[:-1],
            "different STEP": pack_header(changed_step, self.child.raw),
            "excessive header": b" " * HEADER_LIMIT + self.packed,
            "excessive project size": oversized,
        }
        with patch.object(setup_project.part, "read_part") as read_part:
            for name, data in rejected.items():
                with self.subTest(case=name), self.assertRaises(ValueError):
                    plate_project.restore(data, self.library, self.reader, Event())
            with self.assertRaises(ValueError):
                plate_project.restore(self.packed, self.other, self.reader, Event())
            cancel = Event()
            cancel.set()
            with self.assertRaises(ValueError):
                plate_project.restore(self.packed, self.library, self.reader, cancel)
            read_part.assert_not_called()

    def test_resealed_receipt_requires_fresh_replay(self):
        forged = deepcopy(self.header)
        revision = forged["revision"]
        revision["receipt_sha256"] = revision["source"]
        self.assertNotEqual(revision["receipt_sha256"], self.record["receipt_sha256"])
        seal(revision, "record_sha256")
        self.assertEqual(bore_revision.inspect_record(canonical(revision).decode("ascii")), revision)
        forged_bytes = pack_header(forged, self.step)
        with tempfile.TemporaryDirectory(prefix="qcam-portable-tamper-") as folder:
            project = Path(folder) / "Original.qplate"
            project.write_bytes(self.packed)
            restored = plate_project.restore(project.read_bytes(), self.library, self.reader, Event())
            with patch.object(plate_edit, "rebuild", wraps=plate_edit.rebuild) as rebuild:
                with self.assertRaises(ValueError):
                    plate_project.restore(forged_bytes, self.library, self.reader, Event())
                rebuild.assert_called_once()
            self.assertEqual(restored.record, self.record)
            self.assertEqual(restored.result[0].raw, self.child.raw)
            self.assertEqual(project.read_bytes(), self.packed)
            self.assertEqual(args.plate.read_bytes(), self.source.raw)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cold", action="store_true")
    parser.add_argument("plate", type=Path)
    parser.add_argument("libraries", type=Path)
    args = parser.parse_args()
    if args.cold:
        cold_reader(args.plate, args.libraries, Path(os.environ["QCAM_READER_PYTHON"]).absolute())
    else:
        unittest.main(argv=[sys.argv[0]], verbosity=2)

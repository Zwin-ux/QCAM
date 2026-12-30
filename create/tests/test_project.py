"""Check the files and publication boundaries of a generated model project."""

import base64
import hashlib
from html.parser import HTMLParser
import json
import math
import os
from pathlib import Path
import stat
import struct
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import project
import schema


RECTANGLE = {"kind": "plate", "length": 24, "width": 16, "thickness": 3}
PLATE_IN = {
    "kind": "plate",
    "units": "in",
    "length": 4,
    "width": 2,
    "thickness": 0.25,
    "corner_radius": 0.125,
    "hole_diameter": 0.125,
    "inset_x": 0.375,
    "inset_y": 0.375,
    "slot_length": 1.5,
    "slot_width": 0.375,
}
FLANGE = {
    "kind": "flange",
    "diameter": 40,
    "thickness": 4,
    "bore_diameter": 16,
    "bolt_circle": 30,
    "bolt_count": 4,
    "hole_diameter": 3,
}
PORTABLE_FILES = {"model.html", "model.stl", "model.scad", "parameters.json", "preview.png", "report.json"}


class Downloads(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = {}

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        if tag == "a" and "download" in attrs:
            self.links[attrs["download"]] = attrs["href"]


class ProjectTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def _bundle(self, folder, report, names):
        self.assertEqual({p.name for p in folder.iterdir()}, names | {"part.zip"})
        self.assertEqual(json.loads((folder / "report.json").read_bytes()), report)
        publish = names - {"report.json", "model.html"}
        expected_hashes = {name: hashlib.sha256((folder / name).read_bytes()).hexdigest() for name in publish}
        self.assertEqual(report["sha256"], expected_hashes)

        with zipfile.ZipFile(folder / "part.zip") as archive:
            self.assertEqual(archive.namelist(), sorted(names))
            self.assertIsNone(archive.testzip())
            for entry in archive.infolist():
                self.assertFalse(entry.is_dir())
                self.assertEqual(entry.external_attr >> 16, stat.S_IFREG | 0o600)
                self.assertEqual(archive.read(entry), (folder / entry.filename).read_bytes())

        viewer = Downloads()
        viewer.feed((folder / "model.html").read_text(encoding="utf-8"))
        self.assertEqual(set(viewer.links), names - {"model.html"})
        for filename, uri in viewer.links.items():
            prefix, _, data = uri.partition(",")
            self.assertEqual(prefix, "data:application/octet-stream;base64")
            self.assertEqual(base64.b64decode(data, validate=True), (folder / filename).read_bytes())

    def test_portable_report_and_archive_match_generated_artifacts(self):
        parent = self.root / "portable"
        with patch.object(project, "has_step", side_effect=AssertionError("Portable mode queried STEP")):
            folder, report = project.generate(PLATE_IN, parent, mode="portable")
        self.assertEqual(folder.parent, parent)
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(parent.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(folder.stat().st_mode), 0o700)
        self._bundle(folder, report, PORTABLE_FILES)

        params = json.loads((folder / "parameters.json").read_bytes())
        self.assertEqual(
            params,
            {
                "kind": "plate",
                "units": "mm",
                "length": 101.6,
                "width": 50.8,
                "thickness": 6.35,
                "corner_radius": 3.175,
                "hole_diameter": 3.175,
                "inset_x": 9.525,
                "inset_y": 9.525,
                "slot_length": 38.1,
                "slot_width": 9.525,
            },
        )
        self.assertEqual((report["kind"], report["units"]), ("plate", "mm"))
        self.assertIsNone(report["step"])
        self.assertIsNone(report["step_kernel"])
        bounds = [-50.8, -25.4, 0.0, 50.8, 25.4, 6.35]
        self.assertEqual(report["nominal"]["bounds_mm"], bounds)
        square_corner_trim = (4 - math.pi) * 3.175**2
        circular_bores = 4 * math.pi * (3.175 / 2) ** 2
        slot = (38.1 - 9.525) * 9.525 + math.pi * (9.525 / 2) ** 2
        volume = (101.6 * 50.8 - square_corner_trim - circular_bores - slot) * 6.35
        self.assertAlmostEqual(report["nominal"]["volume_mm3"], volume)

        mesh = report["stl"]
        self.assertTrue(mesh["closed_edges"] and mesh["outward"])
        self.assertEqual((mesh["shells"], mesh["through_features"]), (1, 5))
        for actual, expected in zip(mesh["bounds_mm"], bounds):
            self.assertAlmostEqual(actual, expected, delta=3.2e-5)
        self.assertGreater(mesh["volume_mm3"], 0)
        self.assertLessEqual(abs(mesh["volume_mm3"] - volume), mesh["volume_error_limit_mm3"])
        stl = (folder / "model.stl").read_bytes()
        self.assertEqual(struct.unpack_from("<I", stl, 80)[0], mesh["triangles"])
        self.assertEqual(len(stl), 84 + 50 * mesh["triangles"])
        self.assertTrue((folder / "preview.png").read_bytes().startswith(b"\x89PNG\r\n\x1a\n"))

    @unittest.skipUnless(project.has_step(), "The pinned optional STEP kernel is unavailable")
    def test_exact_project_includes_step_and_keeps_the_portable_geometry(self):
        portable_folder, portable_report = project.generate(FLANGE, self.root, mode="portable", bundle=False)
        exact_folder, exact_report = project.generate(FLANGE, self.root, mode="step")
        self.assertEqual({p.name for p in portable_folder.iterdir()}, PORTABLE_FILES)
        self._bundle(exact_folder, exact_report, PORTABLE_FILES | {"model.step"})
        self.assertTrue((exact_folder / "model.step").read_bytes().startswith(b"ISO-10303-21;"))
        self.assertEqual(exact_report["step_kernel"], "cadquery-ocp 7.7.2")
        self.assertEqual(exact_report["step"]["solids"], 1)
        self.assertEqual(exact_report["step"]["bounds_mm"], [-20, -20, 0, 20, 20, 4])
        self.assertAlmostEqual(exact_report["step"]["volume_mm3"], 4 * math.pi * (400 - 64 - 9))
        self.assertEqual(exact_report["stl"], portable_report["stl"])
        self.assertEqual(
            (exact_folder / "model.stl").read_bytes(), (portable_folder / "model.stl").read_bytes()
        )

    def test_default_home_isolated_and_repeated_generation_preserves_first_result(self):
        with (
            patch.dict(os.environ, {"HOME": str(self.root), "USERPROFILE": str(self.root)}),
            patch.object(project, "has_step", return_value=False),
        ):
            first, report = project.generate(RECTANGLE, bundle=False)
            first_files = {p.name: p.read_bytes() for p in first.iterdir()}
            second, _ = project.generate(dict(RECTANGLE, length=26), bundle=False)
        self.assertNotEqual(first, second)
        self.assertEqual(first.parent, self.root / "QCAM Models")
        self.assertEqual({p.name for p in first.parent.iterdir()}, {first.name, second.name})
        self.assertEqual(first_files, {p.name: p.read_bytes() for p in first.iterdir()})
        summary = project.summary(first, report, desktop=True)
        self.assertEqual(summary["folder"], f"~/QCAM Models/{first.name}")
        self.assertEqual(set(summary["files"]), PORTABLE_FILES)
        self.assertEqual(summary["size_mm"], "24 × 16 × 3 mm")
        self.assertEqual(summary["nominal_volume_mm3"], 1152)
        self.assertFalse(summary["step_reopened"])

    def test_rejected_requests_do_not_create_the_output_parent(self):
        parent = self.root / "missing"
        with self.assertRaises(schema.Invalid):
            project.generate(dict(RECTANGLE, output=str(self.root / "chosen")), parent)
        with self.assertRaisesRegex(ValueError, "Invalid output mode"):
            project.generate(RECTANGLE, parent, mode="unknown")
        with patch.object(project, "has_step", return_value=False):
            with self.assertRaisesRegex(RuntimeError, "exact geometry environment is unavailable"):
                project.generate(RECTANGLE, parent, mode="step")
        self.assertEqual(list(self.root.iterdir()), [])

    def test_late_bundle_failure_removes_only_the_new_part(self):
        previous = self.root / "previous"
        previous.mkdir()
        marker = previous / "model.stl"
        marker.write_bytes(b"previous output")
        write_bundle = project._bundle

        def fail_after_writing(path, files):
            write_bundle(path, files)
            self.assertTrue(path.is_file())
            self.assertTrue((path.parent / "report.json").is_file())
            raise OSError("injected archive failure")

        with patch.object(project, "_bundle", side_effect=fail_after_writing):
            with self.assertRaisesRegex(OSError, "injected archive failure"):
                project.generate(RECTANGLE, self.root, mode="portable")
        self.assertEqual(list(self.root.iterdir()), [previous])
        self.assertEqual(marker.read_bytes(), b"previous output")

    @unittest.skipUnless(os.name == "posix", "POSIX symlink and private-directory checks")
    def test_output_parent_and_exclusive_file_reject_symlinks(self):
        target = self.root / "target"
        target.mkdir()
        existing = target / "model.stl"
        existing.write_bytes(b"keep original")
        linked_parent = self.root / "linked-parent"
        linked_parent.symlink_to(target, target_is_directory=True)
        linked_file = self.root / "linked-file"
        linked_file.symlink_to(existing)
        with self.assertRaises(PermissionError):
            project.generate(RECTANGLE, linked_parent, mode="portable")
        for occupied in (existing, linked_file):
            with self.subTest(occupied=occupied):
                with self.assertRaises(FileExistsError):
                    project._write(occupied, b"new output")
                self.assertEqual(existing.read_bytes(), b"keep original")
        self.assertTrue(linked_parent.is_symlink() and linked_file.is_symlink())
        self.assertEqual(list(target.iterdir()), [existing])


if __name__ == "__main__":
    unittest.main()

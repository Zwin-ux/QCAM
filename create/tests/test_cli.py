"""Exercise the stdin entry point in disposable working and home directories."""

import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
import zipfile

import project


ANGLE = {
    "kind": "angle",
    "length": 30,
    "width": 18,
    "height": 22,
    "thickness": 3,
    "hole_diameter": 4,
    "inset_x": 6,
}


class CreateCLITests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.cwd = self.root / "work"
        self.home = self.root / "home"
        self.tmp = self.root / "tmp"
        for directory in (self.cwd, self.home, self.tmp):
            directory.mkdir(mode=0o700)
        self.env = dict(
            os.environ,
            HOME=str(self.home),
            USERPROFILE=str(self.home),
            TMPDIR=str(self.tmp),
            TMP=str(self.tmp),
            TEMP=str(self.tmp),
        )

    def _invoke(self, *options, request=ANGLE):
        data = request if isinstance(request, bytes) else json.dumps(request).encode("utf-8")
        return subprocess.run(
            [sys.executable, "-IB", str(Path(project.__file__).with_name("create.py")), *options],
            input=data,
            cwd=self.cwd,
            env=self.env,
            capture_output=True,
            timeout=45,
        )

    def _success(self, output):
        self.assertEqual(output.returncode, 0, output.stderr.decode(errors="replace"))
        self.assertEqual(output.stderr, b"")
        self.assertEqual(len(output.stdout.splitlines()), 1)
        payload = json.loads(output.stdout)
        folder = Path(payload["folder"])
        self.assertEqual(set(payload["files"]), {p.name for p in folder.iterdir()})
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(folder.stat().st_mode), 0o700)
            for artifact in folder.iterdir():
                self.assertEqual(stat.S_IMODE(artifact.stat().st_mode), 0o600)
        return payload, folder

    def _error(self, output, code):
        self.assertEqual(output.returncode, code, output.stderr.decode(errors="replace"))
        self.assertEqual(output.stdout, b"")
        self.assertEqual(len(output.stderr.splitlines()), 1)
        error = json.loads(output.stderr)
        self.assertEqual(set(error), {"error"})
        self.assertTrue(error["error"])
        self.assertNotIn(os.fsencode(self.root), output.stderr)
        return error["error"]

    def test_first_example_is_editable_without_stdin_or_step(self):
        import library

        payload, _ = self._success(
            self._invoke("--example", "P08", "--chat", "--portable", "--export", "all", request=b"")
        )
        folder = Path(payload["exports"]["folder"])
        self.assertEqual(
            json.loads((folder / "model.qpart").read_bytes()),
            dict(library.find("P08")["example"]["spec"], units="mm"),
        )
        self.assertEqual((folder / "model.glb").read_bytes()[:4], b"glTF")
        self.assertTrue((folder / "model.html").is_file())
        self.assertFalse((folder / "model.step").exists())

    def test_example_does_not_guess_or_fall_back_to_stdin(self):
        for query in ["P99", "plate", "P08 extra", ""]:
            self._error(self._invoke("--example", query, "--chat"), 2)
        self.assertEqual(list(self.cwd.iterdir()), [])

    def test_comparison_requires_exactly_two_matching_parts_before_writing(self):
        part = json.dumps(ANGLE).encode()
        other = b'{"kind":"plate","length":20,"width":20,"thickness":2}'
        for lines in ([part], [part, part, part], [part, other], [part, b"null"], [b" " * 8193, part]):
            self._error(self._invoke("--compare", "--chat", request=b"\n".join(lines)), 2)
        self._error(self._invoke("--compare", "--example", "P08", "--chat"), 2)
        self.assertEqual(list(self.cwd.iterdir()), [])

    def test_chat_portable_writes_one_private_project_under_working_directory(self):
        payload, folder = self._success(self._invoke("--chat", "--portable"))
        self.assertEqual(folder.parent.resolve(), (self.cwd / "Create Models").resolve())
        self.assertEqual(list(folder.parent.iterdir()), [folder])
        self.assertEqual(list(self.home.iterdir()), [])
        self.assertEqual(payload["size_mm"], "30 × 18 × 22 mm")
        self.assertEqual(payload["through_features"], 4)
        self.assertTrue(payload["stl_closed"])
        self.assertFalse(payload["step_reopened"])
        self.assertNotIn("model.step", payload["files"])
        report = json.loads((folder / "report.json").read_bytes())
        self.assertEqual(payload["nominal_volume_mm3"], round(report["nominal"]["volume_mm3"], 6))
        with zipfile.ZipFile(folder / "part.zip") as bundle:
            self.assertEqual(set(bundle.namelist()), set(payload["files"]) - {"part.zip"})
            self.assertEqual(bundle.read("report.json"), (folder / "report.json").read_bytes())

    def test_chat_exports_are_checked_and_separate(self):
        payload, folder = self._success(self._invoke("--chat", "--portable", "--export", "all"))
        exports = Path(payload["exports"]["folder"])
        self.assertEqual(exports.parent, folder.parent)
        self.assertNotEqual(exports, folder)
        self.assertEqual(set(payload["exports"]["files"]), {item.name for item in exports.iterdir()})
        with zipfile.ZipFile(exports / "exports.zip") as archive:
            self.assertEqual(len(archive.namelist()), 12)  # 11 portable formats plus the guide
            self.assertNotIn("model.step", archive.namelist())
            self.assertEqual(archive.read("model.qpart"), (folder / "parameters.json").read_bytes())
            self.assertEqual(archive.read("model.glb")[:4], b"glTF")
            for key in ("model.html", "model.stl", "model.scad"):
                self.assertNotIn(b"QCAM Create", archive.read(key))
                self.assertEqual(archive.read(key), (folder / key).read_bytes())

    def test_invalid_or_unavailable_export_leaves_no_model(self):
        for target in ("step", "solidworks", "../model", "file:///tmp/part", ""):
            self._error(self._invoke("--chat", "--portable", "--export", target), 2)
            self.assertEqual(list(self.cwd.iterdir()), [])

    def test_explicit_step_reports_availability_and_uses_only_temporary_home(self):
        output = self._invoke("--step")
        if project.has_step():
            payload, folder = self._success(output)
            self.assertEqual(folder.parent.resolve(), (self.home / "QCAM Models").resolve())
            self.assertTrue(payload["step_reopened"])
            self.assertIn("model.step", payload["files"])
            record = json.loads((folder / "report.json").read_bytes())
            self.assertEqual(record["step"]["solids"], 1)
            self.assertEqual(record["step"]["bounds_mm"], [-15, 0, 0, 15, 18, 22])
        else:
            self.assertEqual(self._error(output, 1), "The exact STEP environment is unavailable.")
            self.assertEqual(list(self.home.iterdir()), [])
        self.assertEqual(list(self.cwd.iterdir()), [])
        self.assertEqual(list(self.tmp.iterdir()), [])

    def test_invalid_stdin_never_creates_an_output_folder(self):
        valid = json.dumps(ANGLE).encode("utf-8")
        invalid = {
            "invalid UTF-8": b"\xff",
            "extra object": valid + valid,
            "duplicate field": valid[:-1] + b', "length": 28}',
            "oversize payload": valid.ljust(8193, b" "),
            "invalid dimensions": dict(ANGLE, width=3),
            "untrusted output field": dict(ANGLE, output=str(self.root / "outside")),
        }
        for description, request in invalid.items():
            with self.subTest(description=description):
                self._error(self._invoke("--chat", "--portable", request=request), 2)
                self.assertEqual(list(self.cwd.iterdir()), [])
                self.assertEqual(list(self.home.iterdir()), [])
        self.assertFalse((self.root / "outside").exists())

    @unittest.skipUnless(os.name == "posix", "POSIX symlink check")
    def test_cli_rejects_linked_model_root_without_touching_target(self):
        target = self.root / "target"
        target.mkdir()
        marker = target / "untouched.txt"
        marker.write_bytes(b"original bytes")
        link = self.cwd / "Create Models"
        link.symlink_to(target, target_is_directory=True)
        self._error(self._invoke("--chat", "--portable"), 1)
        self.assertTrue(link.is_symlink())
        self.assertEqual(list(target.iterdir()), [marker])
        self.assertEqual(marker.read_bytes(), b"original bytes")
        self.assertEqual(list(self.home.iterdir()), [])


if __name__ == "__main__":
    unittest.main()

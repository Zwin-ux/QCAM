"""Exercise the sealed cutter worker's local transport and validation boundaries."""

from copy import deepcopy
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
import unittest
from unittest.mock import patch
import zipfile

from studio import cutter


PART = "1" * 64
LIBRARY = "2" * 64
GEOMETRY = "3" * 64

BASE_ROW = {
    "feature": 1,
    "feature_key": "feature:0",
    "kind": "Through hole",
    "status": "full",
    "nominal_mm3": 42.5,
    "remaining_mm3": 0.0,
    "reason": None,
    "tool_guid": "b2d48525-353e-4fc6-9bf2-0f226df16205",
    "row": 7,
    "ties": 1,
    "holder_available": False,
    "holder_issue": "No holder declared.",
    "center_mm": [6.5, 8.5, 3.0],
    "axis": [0.0, 0.0, 1.0],
    "depth_mm": 3.0,
    "diameter_mm": 4.0,
}


def report(*features):
    return {
        "command": "analyze",
        "length_unit": "mm",
        "volume_unit": "mm3",
        "unclassified_faces": 6,
        "scope": "Local nominal volumes assume each opening starts filled. Other faces are unassessed.",
        "sources_sha256": {"part": PART, "geometry": GEOMETRY, "library": LIBRARY},
        "features": list(features),
    }


def private_environment(root):
    return {"HOME": str(root), "TMPDIR": str(root), "PATH": os.defpath}


class RequestTests(unittest.TestCase):
    def test_binary_envelope_round_trips_both_local_formats(self):
        step = b"ISO-10303-21;\x00\xff"
        library = b'{"version": 1}'
        for suffix in (".tools", ".json"):
            with self.subTest(suffix=suffix):
                raw = cutter.request(step, library, suffix)
                self.assertEqual(cutter._unpack(raw), (step, library, suffix))
                for changed in (raw[:-1], raw + b"extra", b"BAD!" + raw[4:], raw[:4] + b"\xff" + raw[5:]):
                    with self.assertRaises(ValueError):
                        cutter._unpack(changed)

    def test_size_and_file_type_limits_are_checked_at_both_ends(self):
        with patch.multiple(cutter, MAX_STEP=3, MAX_LIBRARY=4):
            valid = cutter.request(b"abc", b"abcd", ".tools")
            self.assertEqual(cutter._unpack(valid), (b"abc", b"abcd", ".tools"))
            for invalid in (
                (b"", b"x", ".tools"),
                (b"x", b"", ".json"),
                (b"a" * 4, b"x", ".json"),
                (b"a", b"x" * 5, ".tools"),
                (b"a", b"x", ".step"),
                (b"a", b"x", "../.tools"),
                (b"x", bytearray(b"abc"), ".json"),
            ):
                with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                    cutter.request(*invalid)
            with patch.object(cutter, "MAX_LIBRARY", 3):
                with self.assertRaises(ValueError):
                    cutter._unpack(valid)

    def test_worker_rejects_bad_stdin_with_path_free_json(self):
        worker = cutter.ROOT / "studio" / "cutter.py"
        with TemporaryDirectory(prefix="cutter-test-") as folder:
            root = Path(folder)
            proc = subprocess.run(
                [sys.executable, "-IB", str(worker)],
                input=b"/tmp/user-private commands\n",
                timeout=5,
                cwd=root,
                env=private_environment(root),
                capture_output=True,
            )
            self.assertEqual((proc.returncode, proc.stderr), (0, b""))
            response = json.loads(proc.stdout)
            self.assertEqual(set(response), {"error"})
            self.assertNotIn(b"/tmp", proc.stdout)
            self.assertIn("STEP", response["error"])
            self.assertEqual(list(root.iterdir()), [])


class ValidationTests(unittest.TestCase):
    def test_accepts_full_unresolved_unsupported_and_empty_reports(self):
        unresolved = dict(
            BASE_ROW,
            feature=2,
            feature_key="feature:1",
            status="unresolved",
            reason="No eligible cutter covers the hole in a single centered or circular sweep.",
            remaining_mm3=42.5,
            row=None,
            ties=0,
            tool_guid=None,
            holder_available=None,
            holder_issue=None,
        )
        unsupported = {
            key: value
            for key, value in unresolved.items()
            if key not in {"diameter_mm", "axis", "center_mm", "depth_mm"}
        }
        unsupported.update(
            feature=3,
            feature_key="feature:2",
            kind="Bore segment",
            status="unsupported",
            nominal_mm3=None,
            remaining_mm3=None,
            reason="The bore ends do not establish an opening and a complete rim or floor.",
        )
        cutter.validate_report(report(BASE_ROW, unresolved, unsupported), PART, LIBRARY)
        cutter.validate_report(report(), PART, LIBRARY)

    def test_checks_the_nominal_shape_for_slots_and_partial_pockets(self):
        slot = dict(
            BASE_ROW,
            kind="Through slot",
            feature_key="slot:4",
            width_mm=4.0,
            length_mm=16.0,
            slot_sweep={"mode": "offset", "center_offset_mm": 0.5},
        )
        slot.pop("diameter_mm")
        cutter.validate_report(report(slot), PART, LIBRARY)
        bad_slot = dict(slot, slot_sweep={"mode": "straight", "center_offset_mm": 0.5})
        with self.assertRaises(ValueError):
            cutter.validate_report(report(bad_slot), PART, LIBRARY)
        with self.assertRaises(ValueError):
            cutter.validate_report(report(dict(slot, width_mm=slot["length_mm"])), PART, LIBRARY)

        pocket = dict(
            BASE_ROW,
            kind="Pocket",
            status="partial",
            remaining_mm3=7.0,
            reason="Sharp corners remain · Flute limits depth to 2e-05 mm",
            width_mm=4.0,
            length_mm=10.0,
            radius_mm=0.0,
            pocket_residual={
                "reach_mm": 2.0,
                "depth_gap_mm": 1.0,
                "radius_mm": 1.0,
                "depth_mm3": 5.0,
                "corners_mm3": 2.0,
            },
        )
        pocket.pop("diameter_mm")
        cutter.validate_report(report(pocket), PART, LIBRARY)
        with self.assertRaises(ValueError):
            cutter.validate_report(report(dict(pocket, remaining_mm3=6.9)), PART, LIBRARY)

    def test_full_slot_sweep_requires_at_least_a_half_width_cutter(self):
        slot = dict(BASE_ROW, kind="Through slot", feature_key="slot:0", width_mm=4.0, length_mm=16.0)
        slot.pop("diameter_mm")
        limit = slot["width_mm"] / 4
        for mode, offset in (("straight", 0), ("offset", math.nextafter(limit, 0)), ("offset", limit)):
            with self.subTest(mode=mode, offset=offset):
                sweep = {"mode": mode, "center_offset_mm": offset}
                cutter.validate_report(report(dict(slot, slot_sweep=sweep)), PART, LIBRARY)

        for sweep in (
            {"mode": "offset", "center_offset_mm": 0},
            {"mode": "offset", "center_offset_mm": math.nextafter(limit, math.inf)},
            {"mode": "offset", "center_offset_mm": slot["width_mm"] / 2},
            {"mode": "arc", "center_offset_mm": limit},
            {"mode": "offset", "center_offset_mm": limit, "path_mm": [[0, 0], [1, 1]]},
        ):
            with self.subTest(sweep=sweep), self.assertRaises(ValueError):
                cutter.validate_report(report(dict(slot, slot_sweep=sweep)), PART, LIBRARY)

    def test_rejects_stale_source_pins_unexpected_keys_paths_and_nonfinite_values(self):
        data = report(BASE_ROW)
        for part, lib in ((LIBRARY, LIBRARY), (PART, PART), (PART.upper() + "a", LIBRARY)):
            with self.subTest(part=part, library=lib), self.assertRaises(ValueError):
                cutter.validate_report(data, part, lib)
        for key, value in (
            ("feature", True),
            ("feature_key", "../report"),
            ("status", "approved"),
            ("nominal_mm3", float("nan")),
            ("remaining_mm3", float("inf")),
            ("remaining_mm3", 1),
            ("axis", [0.0, 1.0]),
            ("axis", [1.0, 0.0, 1.0]),
            ("axis", [0, True, 0]),
            ("center_mm", [-1.0, float("-inf"), 3.0]),
            ("depth_mm", 0),
            ("row", 0),
            ("ties", True),
            ("holder_issue", "/private/tmp/holder"),
            ("holder_issue", "C:\\private\\holder"),
            ("tool_guid", "foo"),
            ("setup_verified", True),
        ):
            changed = deepcopy(data)
            changed["features"][0][key] = value
            with self.subTest(field=key, value=value), self.assertRaises(ValueError):
                cutter.validate_report(changed, PART, LIBRARY)
        with self.assertRaises(ValueError):
            cutter.validate_report(report(BASE_ROW, dict(BASE_ROW, feature=2)), PART, LIBRARY)
        for change in (
            {"command": "simulate"},
            {"unclassified_faces": -1},
            {"scope": "Machine and movements approved."},
            {"unexpected": "path"},
        ):
            with self.subTest(data=change), self.assertRaises(ValueError):
                cutter.validate_report(dict(data, **change), PART, LIBRARY)


class SourceAndProcessTests(unittest.TestCase):
    def test_archive_must_match_pin_and_extracts_only_the_runtime_inventory(self):
        with TemporaryDirectory(prefix="cutter-test-") as folder:
            root = Path(folder)
            package, extract = root / "fixture.zip", root / "extract"
            extract.mkdir()
            files = {"ALLOWLIST.txt": b"", "notes.txt": b"ignored", "tools/spindle.py": b"# fixture"}
            files["ALLOWLIST.txt"] = ("\n".join(sorted(files)) + "\n").encode("utf-8")
            with zipfile.ZipFile(package, "w") as archive:
                for name, data in sorted(files.items()):
                    archive.writestr(name, data)
            with patch.object(cutter, "archive_path", return_value=package):
                with self.assertRaisesRegex(cutter._Unavailable, "verified local N48"):
                    cutter._extract_source(extract)
                self.assertEqual(list(extract.iterdir()), [])
                verified = sha256(package.read_bytes()).hexdigest()
                with patch.object(cutter, "SOURCE_SHA256", verified):
                    cutter._extract_source(extract)
                self.assertEqual((extract / "tools" / "spindle.py").read_bytes(), b"# fixture")
                self.assertFalse((extract / "notes.txt").exists())

    def test_reader_validates_absolute_entry_point_and_unsafe_permissions(self):
        with TemporaryDirectory(prefix="cutter-test-") as folder:
            root = Path(folder)
            exe = root / "python"
            exe.symlink_to(Path(sys.executable).resolve())
            with patch.dict(os.environ, {"QCAM_READER_PYTHON": str(exe)}):
                self.assertEqual(cutter._verified_reader(), str(exe))
            with patch.dict(os.environ, {"QCAM_READER_PYTHON": "relative/python"}):
                with self.assertRaises(cutter._Unavailable):
                    cutter._verified_reader()
            root.chmod(0o777)
            try:
                with patch.dict(os.environ, {"QCAM_READER_PYTHON": str(exe)}):
                    with self.assertRaises(cutter._Unavailable):
                        cutter._verified_reader()
            finally:
                root.chmod(0o700)

    def test_subprocess_deadline_and_output_limit(self):
        with TemporaryDirectory(prefix="cutter-test-") as folder:
            root = Path(folder)
            env = private_environment(root)
            command = [sys.executable, "-IB", "-c", "import time; time.sleep(30)"]
            start = monotonic()
            with patch.object(cutter, "_ANALYSIS_TIMEOUT", 0.15), self.assertRaises(cutter._TimedOut):
                cutter._run_cli(command, root, env)
            self.assertLess(monotonic() - start, 4)
            command = [sys.executable, "-IB", "-c", "print('x' * 20, flush=True)"]
            with patch.object(cutter, "_MAX_REPORT", 8), self.assertRaises(ValueError):
                cutter._run_cli(command, root, env)

    def test_sigterm_stops_the_analyzer_and_its_reader(self):
        reader = (
            "from pathlib import Path\n"
            "import time\n"
            'with Path("heartbeat").open("wb", buffering=0) as marker:\n'
            "    while True:\n"
            '        marker.write(b".")\n'
            "        time.sleep(0.02)\n"
        )
        analyzer = (
            "import os, subprocess, sys, time\n"
            "from pathlib import Path\n"
            f'reader = subprocess.Popen([sys.executable, "-IB", "-c", {reader!r}])\n'
            'Path("processes.tmp").write_text(f"{os.getpid()} {reader.pid}")\n'
            'os.replace("processes.tmp", "processes")\n'
            "time.sleep(30)\n"
        )
        worker = (
            "import os, signal, sys\n"
            f"sys.path.insert(0, {str(cutter.ROOT)!r})\n"
            "from studio import cutter\n"
            "signal.signal(signal.SIGTERM, cutter._cancel)\n"
            "try:\n"
            f'    cutter._run_cli([sys.executable, "-IB", "-c", {analyzer!r}], os.getcwd(), os.environ.copy())\n'
            "except cutter._Cancelled:\n"
            "    raise SystemExit(130)\n"
        )
        with TemporaryDirectory(prefix="cutter-test-") as folder:
            root = Path(folder)
            marker, pids = root / "heartbeat", root / "processes"
            with subprocess.Popen(
                [sys.executable, "-IB", "-c", worker],
                cwd=root,
                env=private_environment(root),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            ) as process:
                analyzer_pid = None
                try:
                    deadline = monotonic() + 5
                    while not marker.exists() or not pids.exists() or not marker.stat().st_size:
                        self.assertIsNone(process.poll())
                        self.assertLess(monotonic(), deadline)
                        sleep(0.02)
                    analyzer_pid, reader_pid = map(int, pids.read_text().split())
                    self.assertEqual(os.getpgid(reader_pid), analyzer_pid)
                    process.terminate()
                    self.assertEqual(process.wait(5), 130)
                    count = marker.stat().st_size
                    sleep(0.15)
                    self.assertEqual(marker.stat().st_size, count)
                finally:
                    if process.poll() is None:
                        process.terminate()
                        try:
                            process.wait(2)
                        except subprocess.TimeoutExpired:
                            process.kill()
                    if analyzer_pid is not None:
                        try:
                            os.killpg(analyzer_pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass


if __name__ == "__main__":
    unittest.main()

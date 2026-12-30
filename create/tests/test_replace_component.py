"""Exercise the isolated component worker and independently check edited solids."""

from base64 import b64decode
from contextlib import redirect_stdout
from io import StringIO
import json
import math
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import project
import schema
from studio import assembly_data as data, replace_component as worker


_PLATE = {"kind": "plate", "units": "mm", "length": 30, "width": 20, "thickness": 3}
_REAL_PACKS = os.environ.get("QCAM_CREATE_TEST_PROJECTS")
_MESH_KEYS = {"id", "spec", "volume_mm3", "triangles", "vertices", "report", "witnesses", "assembly_sha256"}


def _pack_body(meta, packed, index):
    start = data.HEADER.size + len(meta["bodies"]) * data.PART.size
    size = data.VERTEX.size * 3
    return b"".join(
        packed[i : i + size]
        for i in range(start, len(packed), size)
        if data.VERTEX.unpack_from(packed, i)[3] == index
    )


def _vertices(result):
    return list(data.VERTEX.iter_unpack(b64decode(result["vertices"], validate=True)))


def _on_cap(rows, axis, plane, sample):
    fixed = [i for i in range(3) if i != axis]
    for start in range(0, len(rows), 3):
        tri = rows[start : start + 3]
        if any(abs(row[axis] - plane) > 1e-5 for row in tri):
            continue
        a, b, c = [tuple(row[i] for i in fixed) for row in tri]
        x, y = sample
        tests = [(v[0] - u[0]) * (y - u[1]) - (v[1] - u[1]) * (x - u[0]) for u, v in ((a, b), (b, c), (c, a))]
        if max(tests) <= 1e-8 or min(tests) >= -1e-8:
            return True
    return False


class ReplaceRequestTests(unittest.TestCase):
    def test_admits_only_one_bounded_specification(self):
        request = json.dumps({"spec": _PLATE}).encode("utf-8")
        self.assertEqual(worker.decode(request), schema.validate(_PLATE))
        invalid = (
            b"",
            b"[]",
            b"{}",
            b"\xff",
            b" " * (worker.MAX_REQUEST + 1),
            request + b"{}",
            request.replace(b'"width": 20', b'"width": 21, "width": 20'),
            request.replace(b'"length": 30', b'"length": NaN'),
            json.dumps({"spec": _PLATE, "path": "model.step"}).encode(),
            json.dumps({"spec": dict(_PLATE, asset="untrusted.py")}).encode(),
        )
        for i, example in enumerate(invalid):
            with self.subTest(i=i):
                with self.assertRaises(ValueError):
                    worker.decode(example)

    def test_cli_has_no_path_argument_and_errors_are_pathless_single_json(self):
        with TemporaryDirectory(prefix="qcam-replacement-cli-test-") as tmp:
            for args, request in (
                (["/some/project/library"], b"{}"),
                (["robot", "/some/project/library"], b"{}"),
                (["robot"], b'{"spec":{},"path":"/some/project/library"}'),
            ):
                with self.subTest(args=args):
                    result = subprocess.run(
                        [sys.executable, "-IB", worker.__file__, *args],
                        cwd=tmp,
                        env={"HOME": tmp, "TMPDIR": tmp},
                        input=request,
                        capture_output=True,
                        timeout=15,
                    )
                    self.assertEqual(result.returncode, 1)
                    self.assertEqual(result.stderr, b"")
                    self.assertEqual(len(result.stdout.splitlines()), 1)
                    self.assertEqual(set(json.loads(result.stdout)), {"error"})
                    self.assertNotIn(b"/some/", result.stdout)
                    self.assertEqual(list(Path(tmp).iterdir()), [])


@unittest.skipUnless(project.has_step(), "The pinned STEP kernel is unavailable")
class ReplaceFixtureTests(unittest.TestCase):
    def setUp(self):
        from tools import build_projects

        work = TemporaryDirectory(prefix="qcam-replace-component-test-")
        self.addCleanup(work.cleanup)
        self.folder = Path(work.name)

        def build(scene):
            scene.add("Case", "Other body", "slate", scene.box((10, 10, 10)), (40, 30, 3))
            scene.add("Editable", "Test plate", "silver", scene.slab((30, 20, 3)), (4, 5, 23), (90, 0, 0))

        self.source = SimpleNamespace(
            TITLE="Fixture",
            SUMMARY="Test assembly",
            VIEW=(-55, 33),
            build=build,
            EDITABLE={"group": "Editable", "name": "Test plate", "spec": _PLATE},
        )
        with (
            patch.object(build_projects.importlib, "import_module", return_value=self.source),
            redirect_stdout(StringIO()),
        ):
            build_projects.pack("field", self.folder)

    def _replace(self, spec):
        with patch.object(worker, "import_module", return_value=self.source):
            return worker.replace("field", spec, folder=self.folder)

    def test_reproduces_target_body_and_preserves_placed_envelope_for_internal_edit(self):
        meta, _, packed = data.read("field", self.folder)
        original = self._replace(_PLATE)
        self.assertEqual(original["id"], 1)
        self.assertEqual(set(original), _MESH_KEYS)
        self.assertEqual(b64decode(original["vertices"], validate=True), _pack_body(meta, packed, 1))
        edit = dict(_PLATE, slot_length=18, slot_width=4)
        result = self._replace(edit)
        self.assertNotEqual(result["vertices"], original["vertices"])
        rows = _vertices(result)
        self.assertEqual(len(rows), result["triangles"] * 3)
        self.assertTrue(
            all(row[3] == 1 and math.isclose(math.hypot(*row[4:7]), 1, abs_tol=2e-6) for row in rows)
        )
        self.assertTrue(_on_cap(_vertices(original), 1, 3.5, (4, 23)))
        self.assertFalse(_on_cap(rows, 1, 3.5, (4, 23)))
        bounds = [fn(row[axis] for row in rows) for fn in (min, max) for axis in range(3)]
        self.assertEqual(bounds, [-11, 3.5, 13, 19, 6.5, 33])

    def test_resize_uses_original_mounting_face_and_preserves_neighbor_identities(self):
        from studio import context_mesh

        meta, _, pack = data.read("field", self.folder)
        for edits in (dict(length=31), dict(width=18), dict(thickness=4), dict(corner_radius=1)):
            result = self._replace(dict(_PLATE, **edits))
            report = result["report"]
            self.assertEqual(report["component"]["id"], 1)
            self.assertEqual(report["neighbors"][0]["name"], "Other body")
            self.assertEqual(result["witnesses"], [])
            bounds = report["replacement"]["bounds_mm"]
            self.assertAlmostEqual(bounds[4], 6.5, places=5)
            self.assertAlmostEqual(bounds[1], 6.5 - edits.get("thickness", 3), places=5)
            changed, _, w = context_mesh.substitute(
                meta,
                pack,
                json.dumps(result).encode(),
                dict(spec=result["spec"], step=True, volume=result["volume_mm3"]),
            )
            self.assertEqual(w, {})
            self.assertEqual(_pack_body(meta, pack, 0), _pack_body(meta, changed, 0))
            self.assertNotEqual(_pack_body(meta, pack, 1), _pack_body(meta, changed, 1))

    def test_rejects_wrong_family_and_bundle_identity_drift(self):
        with self.assertRaisesRegex(worker.ReplacementError, "family"):
            self._replace({"kind": "flange", "diameter": 30, "thickness": 3})

        manifest = self.folder / "field.json"
        original = manifest.read_bytes()
        meta = json.loads(original)
        meta["bodies"][1]["name"] = "Different body"
        manifest.write_bytes(json.dumps(meta).encode("utf-8"))
        with self.assertRaisesRegex(worker.ReplacementError, "original assembly component"):
            self._replace(_PLATE)
        manifest.write_bytes(original)
        with patch.object(worker, "MAX_VERTEX_BYTES", data.VERTEX.size * 3):
            with self.assertRaisesRegex(worker.ReplacementError, "display mesh limit"):
                self._replace(_PLATE)


@unittest.skipUnless(
    project.has_step() and _REAL_PACKS, "Set QCAM_CREATE_TEST_PROJECTS for actual bundled projects"
)
class RealReplacementTests(unittest.TestCase):
    def _step(self, spec, dimension_check):
        from OCP.BRepClass3d import BRepClass3d_SolidClassifier
        from OCP.IFSelect import IFSelect_RetDone
        from OCP.STEPControl import STEPControl_Reader
        from OCP.TopAbs import TopAbs_IN
        from OCP.gp import gp_Pnt
        import exact

        spec = schema.validate(spec)
        with TemporaryDirectory(prefix="qcam-replaced-step-test-") as tmp:
            folder = Path(tmp)
            verified = exact.build(spec, folder)
            with exact._step_session():
                reader = STEPControl_Reader()
                self.assertEqual(reader.ReadFile(str(folder / "model.step")), IFSelect_RetDone)
                self.assertEqual(reader.TransferRoots(), 1)
                classifier = BRepClass3d_SolidClassifier(reader.OneShape())
                for point, inside in dimension_check:
                    classifier.Perform(gp_Pnt(*point), 1e-7)
                    self.assertEqual(classifier.State() == TopAbs_IN, inside)
        return verified

    def _compare(self, name, edits):
        folder = Path(_REAL_PACKS)
        manifest, _, packed = data.read(name, folder)
        spec = manifest["editable"]["spec"]
        original = worker.replace(name, spec, folder=folder)
        edited = worker.replace(name, dict(spec, **edits), folder=folder)
        self.assertEqual(edited["id"], original["id"])
        self.assertEqual(
            b64decode(original["vertices"], validate=True), _pack_body(manifest, packed, original["id"])
        )
        self.assertNotEqual(edited["vertices"], original["vertices"])
        return original, edited

    def test_real_robot_eight_holes_match_the_edited_step_and_world_mesh(self):
        original, edited = self._compare("robot", {"bolt_count": 8})
        self.assertEqual(edited["spec"]["bolt_count"], 8)
        old = 47 * math.cos(math.pi / 6), 47 * math.sin(math.pi / 6)
        new = (47 / math.sqrt(2),) * 2
        self.assertFalse(_on_cap(_vertices(original), 2, 8, old))
        self.assertTrue(_on_cap(_vertices(edited), 2, 8, old))
        self.assertFalse(_on_cap(_vertices(edited), 2, 8, new))
        step = self._step(edited["spec"], [((*old, 4), True), ((*new, 4), False), ((0, 0, 4), False)])
        self.assertAlmostEqual(edited["volume_mm3"], step["volume_mm3"], delta=1e-7)

    def test_larger_flange_contains_measured_bearing_intersection_and_rejects_stale_ui_data(self):
        from studio import context_mesh
        import copy

        folder = Path(_REAL_PACKS)
        meta, _, packed = data.read("robot", folder)
        spec = dict(meta["editable"]["spec"], thickness=10)
        result = worker.replace("robot", spec, folder=folder)
        rev = dict(spec=spec, step=True, volume=result["volume_mm3"])

        def inspect(item):
            return context_mesh.substitute(meta, packed, json.dumps(item).encode(), rev)

        mesh, report, witness = inspect(result)
        overlaps = [r for r in report["neighbors"] if r["replacement_mm3"]]
        self.assertEqual(len(overlaps), 1)
        self.assertEqual(overlaps[0]["name"], "Keyed bearing seat")
        self.assertAlmostEqual(overlaps[0]["replacement_mm3"], 2 * math.pi * (37**2 - 30**2), places=5)
        self.assertEqual(result["witnesses"][0]["peer"], 1)
        self.assertEqual(_pack_body(meta, mesh, 1), _pack_body(meta, packed, 1))
        self.assertEqual(set(witness), {1})
        self.assertLess(len(witness[1]), len(mesh))
        ring = list(data.VERTEX.iter_unpack(_pack_body(meta, witness[1], 0)))
        self.assertTrue(_on_cap(ring, 2, 10, (32, 0)))
        self.assertFalse(_on_cap(ring, 2, 10, (28, 0)))
        self.assertFalse(_on_cap(ring, 2, 10, (38, 0)))
        for field, bad in (
            (("witnesses", 0, "peer"), 2),
            (("witnesses",), result["witnesses"] * 2),
            (("assembly_sha256",), "0" * 64),
            (("report", "neighbors", 0, "replacement_mm3"), 0),
            (("report", "neighbors", 0, "status"), "clear"),
            (("report", "neighbors", 1, "id"), 1),
            (("report", "datum", "normal"), [0, 0, 1]),
            (("report", "original", "bounds_mm"), [-60, -60, 0, 60, 60, 9]),
            (("report", "replacement", "bounds_mm"), [-60, -60, 0, 60, 60, 8]),
            (("report", "replacement", "volume_mm3"), False),
            (("vertices",), result["witnesses"][0]["vertices"]),
        ):
            changed = copy.deepcopy(result)
            node = changed
            for key in field[:-1]:
                node = node[key]
            node[field[-1]] = bad
            with self.subTest(path=field), self.assertRaises(ValueError):
                inspect(changed)

    def test_real_field_slot_edit_matches_the_edited_step_and_face_pose(self):
        original, edited = self._compare("field", {"slot_length": 0, "slot_width": 0})
        # The plate seats against the gasket. Check both faces in the assembly frame.
        for y in (-68.15, -64.15):
            self.assertFalse(_on_cap(_vertices(original), 1, y, (0, 35)))
            self.assertTrue(_on_cap(_vertices(edited), 1, y, (0, 35)))
            self.assertFalse(_on_cap(_vertices(edited), 1, y, (70, 43)))
        step = self._step(edited["spec"], [((0, 0, 2), True), ((70, 8, 2), False)])
        self.assertAlmostEqual(edited["volume_mm3"], step["volume_mm3"], delta=1e-7)


if __name__ == "__main__":
    unittest.main()

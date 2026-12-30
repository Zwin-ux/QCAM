"""Exercise packed project verification with isolated data and known CAD fixtures."""

from contextlib import redirect_stdout
from hashlib import sha256
from io import StringIO
import json
import math
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import project
import schema
from studio import assembly_data as data
from tools import verify_projects as verify


_NAME = "robot"
_SPEC = dict(kind="plate", length=30, width=20, thickness=3, units="mm")


def _tetrahedron():
    a, b, c, d = (0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1)
    faces = ((a, c, b), (a, b, d), (a, d, c), (b, c, d))
    p = 1 / math.sqrt(3)
    normals = ((0, 0, -1), (0, -1, 0), (-1, 0, 0), (p, p, p))
    return b"".join(
        data.VERTEX.pack(*point, 0, *normal, 0) for face, normal in zip(faces, normals) for point in face
    )


class AssemblyDataTests(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory(prefix="qcam-assembly-data-test-")
        self.addCleanup(work.cleanup)
        self.folder = Path(work.name)
        self.vertices = data.HEADER.size + data.PART.size
        self.meta = {
            "format": "qcam.assembly/1",
            "id": _NAME,
            "title": "Fixture",
            "summary": "Test fixture",
            "view": [-55, 33],
            "groups": ["Fixture"],
            "triangles": 4,
            "editable": {"id": 0, "spec": dict(schema.validate(_SPEC), units="mm"), "volume_mm3": 1800},
            "bodies": [
                {
                    "name": "Fixture body",
                    "group": 0,
                    "material": "ink",
                    "explode": [0, 0, 0],
                    "box": [0, 0, 0, 1, 1, 1],
                }
            ],
        }
        self.mesh = (
            data.HEADER.pack(b"QCM1", 1, 12, 1) + data.PART.pack(0, 0, 0, 1, 0, 0, 0, 0.43) + _tetrahedron()
        )

    def _write(self, mesh, **updates):
        manifest = self.folder / (_NAME + ".json")
        meta = dict(self.meta, sha256=sha256(mesh).hexdigest())
        meta.update(updates)
        manifest.write_text(json.dumps(meta), encoding="utf-8")
        (self.folder / (_NAME + ".mesh")).write_bytes(mesh)
        return manifest

    def test_inspects_every_position_normal_and_triangle_in_an_ordinary_pack(self):
        self._write(self.mesh)
        meta, _, payload = verify.read_pack(_NAME, self.folder)
        (block,) = verify.scan_mesh(meta, payload)
        self.assertEqual(block.bounds, (0, 0, 0, 1, 1, 1))
        self.assertEqual(block.triangles, 4)
        self.assertAlmostEqual(block.signed_volume, 1 / 6)
        self.assertEqual((block.start, block.end), (self.vertices, len(self.mesh)))

    def test_rejects_rehashed_truncation_and_duplicate_or_missing_manifest_fields(self):
        self._write(self.mesh[:-1])
        with self.assertRaisesRegex(ValueError, "Invalid assembly manifest or mesh"):
            verify.read_pack(_NAME, self.folder)
        manifest = self._write(self.mesh)
        raw = manifest.read_text(encoding="utf-8")
        variants = (
            raw.replace('"triangles": 4', '"triangles": 4, "triangles": 4'),
            raw.replace('"volume_mm3": 1800', '"volume_mm3": NaN'),
            raw.replace('"volume_mm3": 1800', '"other": 1800'),
            raw.replace('"triangles": 4', '"triangles": 4.0'),
        )
        for document in variants:
            with self.subTest(document=document[:80]):
                self.assertNotEqual(raw, document)
                manifest.write_text(document, encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "Invalid assembly manifest or mesh"):
                    verify.read_pack(_NAME, self.folder)

    def test_rejects_stale_digest_and_symlinked_input_even_when_content_is_valid(self):
        self._write(self.mesh, sha256="0" * 64)
        with self.assertRaisesRegex(ValueError, "Invalid assembly manifest or mesh"):
            verify.read_pack(_NAME, self.folder)
        self._write(self.mesh)
        real_mesh = self.folder / "alternate.mesh"
        original = self.folder / (_NAME + ".mesh")
        original.rename(real_mesh)
        original.symlink_to(real_mesh)
        with self.assertRaisesRegex(ValueError, "Invalid assembly manifest or mesh"):
            verify.read_pack(_NAME, self.folder)

    def test_rejects_nonfinite_coordinates_damaged_normals_and_invalid_indices(self):
        last = self.vertices + 11 * data.VERTEX.size
        for offset, value, reason in (
            (last, float("nan"), "Non-finite"),
            (last + 4 * 5, float("inf"), "Non-finite"),
            (last + 4 * 5, 0, "Non-unit"),
            (self.vertices + 4 * 3, 0.5, "body index"),
            (self.vertices + 4 * 3, 1, "body index"),
            (last + 4 * 3, 1, "body or padding"),
            (last + 4 * 7, 1, "body or padding"),
        ):
            with self.subTest(offset=offset, value=value):
                changed = bytearray(self.mesh)
                struct.pack_into("<f", changed, offset, value)
                self._write(changed)  # An up-to-date checksum cannot hide malformed geometry.
                meta, _, payload = verify.read_pack(_NAME, self.folder)
                with self.assertRaisesRegex(ValueError, reason):
                    verify.scan_mesh(meta, payload)

    def test_rejects_degenerate_triangles_and_truncated_direct_scan(self):
        changed = bytearray(self.mesh)
        changed[self.vertices + 32 : self.vertices + 64] = self.mesh[self.vertices : self.vertices + 32]
        with self.assertRaisesRegex(ValueError, "Degenerate"):
            verify.scan_mesh(self.meta, changed)
        with self.assertRaisesRegex(ValueError, "Truncated"):
            verify.scan_mesh(self.meta, self.mesh[:-1])

    @unittest.skipUnless(project.has_step(), "The pinned STEP kernel is unavailable")
    def test_rebuild_binds_real_geometry_metadata_and_editable_step(self):
        from dataclasses import replace
        from tools import build_projects
        from studio import rebuild

        def build(scene):
            scene.add("Fixture", "Editable plate", "silver", scene.slab((30, 20, 3)), (0, 0, 1.5))
            scene.add("Details", "Fixture cylinder", "orange", scene.cyl(5, 5), (30, 0, 2.5))
            # Like a late seat cut, this changes a body after its first insertion.
            scene.bodies[-1] = replace(scene.bodies[-1], shape=scene.cyl(4, 5))

        fixture = SimpleNamespace(
            TITLE="Small assembly",
            SUMMARY="Two CAD solids",
            VIEW=(-55, 29),
            build=build,
            EDITABLE=dict(group="Fixture", name="Editable plate", spec=_SPEC),
        )
        with (
            patch.object(build_projects.importlib, "import_module", return_value=fixture),
            redirect_stdout(StringIO()),
        ):
            build_projects.pack(_NAME, self.folder)
        manifest_path = self.folder / (_NAME + ".json")
        mesh_path = self.folder / (_NAME + ".mesh")
        canonical = manifest_path.read_bytes()
        packed = mesh_path.read_bytes()
        packets = []
        meta = json.loads(canonical)
        with patch.object(rebuild.importlib, "import_module", return_value=fixture):
            proof = rebuild.compile_live(meta, lambda i, packet, count: packets.append((i, packet, count)))
        self.assertEqual(proof, data.proof(meta, packed))
        self.assertEqual([row[0] for row in packets], [0, 1])
        self.assertEqual(packets[-1][2], meta["triangles"])
        with patch.object(verify, "import_module", return_value=fixture):
            result = verify.verify_project(_NAME, self.folder, self.folder)
            self.assertEqual(result["groups"], ["Fixture", "Details"])
            self.assertEqual(
                [item["name"] for item in result["bodies"]], ["Editable plate", "Fixture cylinder"]
            )
            self.assertEqual(result["editable"]["step_reopened"]["bounds_mm"], [-15, -10, 0, 15, 10, 3])
            self.assertAlmostEqual(result["total_body_volume_mm3"], 1800 + math.pi * 4**2 * 5)
            self.assertEqual(result["mesh_sha256"], sha256(packed).hexdigest())
            self.assertEqual(result["manifest_sha256"], sha256(canonical).hexdigest())
            self.assertNotIn(str(self.folder), json.dumps(result))

            meta = json.loads(canonical)
            mesh = bytearray(packed)
            start = data.HEADER.size + 2 * data.PART.size
            packed_normal = data.VERTEX.unpack_from(mesh, start)[4:7]
            struct.pack_into("<3f", mesh, start + 16, *(-value for value in packed_normal))
            meta["sha256"] = sha256(mesh).hexdigest()
            manifest_path.write_text(json.dumps(meta), encoding="utf-8")
            mesh_path.write_bytes(mesh)
            with self.assertRaisesRegex(ValueError, "normal disagrees"):
                verify.verify_project(_NAME, self.folder, self.folder)

            meta = json.loads(canonical)
            meta["bodies"][0]["name"] = "A different body"
            manifest_path.write_text(json.dumps(meta), encoding="utf-8")
            mesh_path.write_bytes(packed)
            with self.assertRaisesRegex(ValueError, "body identity differs"):
                verify.verify_project(_NAME, self.folder, self.folder)

        self.assertEqual({file.name for file in self.folder.iterdir()}, {_NAME + ".json", _NAME + ".mesh"})


if __name__ == "__main__":
    unittest.main()

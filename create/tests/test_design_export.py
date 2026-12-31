"""Hand-modeled parts must export the same checked solid and editable history."""

import base64
from hashlib import sha256
import io
import json
from pathlib import Path
import struct
import tempfile
import unittest
from zipfile import ZipFile

import delivery_formats
import design_plan
import project
from studio import design_build
from test_design_pair import plate


class MeshChecks(unittest.TestCase):
    def test_printing_exports_reject_open_repeated_and_collapsed_edges(self):
        face = ((0, 0, 0), (1, 0, 0), (0, 1, 0))
        for kind in ("stl", "3mf", "zip"):
            for triangles in ([face], [face, face], [(face[0], face[0], face[2])]):
                with self.assertRaises(delivery_formats.DesignMeshError):
                    delivery_formats.design_export(kind, b"", b"", triangles, None)


@unittest.skipUnless(project.has_step(), "requires the pinned STEP kernel")
class ManualExportTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.plan = design_plan.loads(plate(36).decode())
        self.plan["features"].append(
            dict(op="pocket", shape="circle", x=-31, y=12, diameter=12, z=8, depth=3)
        )
        self.receipt = design_build.build(self.plan, self.folder)

    def export(self, kind, finish="blue"):
        return design_build.export_file(kind, self.plan, self.folder, self.receipt, finish)

    def test_design_bundle_keeps_history_step_units_and_display_finish(self):
        output = self.export("zip")
        self.assertEqual(output, self.export("zip"))
        with ZipFile(io.BytesIO(output)) as bundle:
            self.assertEqual(
                set(bundle.namelist()),
                {
                    "part.qdesign",
                    "model.step",
                    "model.glb",
                    "model.obj",
                    "model.3mf",
                    "model.stl",
                    "SHA256SUMS.txt",
                    "README.txt",
                },
            )
            self.assertEqual(bundle.read("part.qdesign"), design_plan.dumps(self.plan))
            self.assertEqual(bundle.read("model.step"), (self.folder / "model.step").read_bytes())
            for line in bundle.read("SHA256SUMS.txt").decode().splitlines():
                digest, name = line.split("  ")
                self.assertEqual(sha256(bundle.read(name)).hexdigest(), digest)
            for fmt in ("step", "glb", "obj", "3mf", "stl"):
                self.assertEqual(bundle.read("model." + fmt), self.export(fmt))
        binary = self.export("glb")
        magic, version, total, size, tag = struct.unpack_from("<4sIII4s", binary)
        self.assertEqual((magic, version, total, tag), (b"glTF", 2, len(binary), b"JSON"))
        doc = json.loads(binary[20 : 20 + size])
        self.assertEqual(doc["materials"][0]["pbrMetallicRoughness"]["roughnessFactor"], 0.33)
        self.assertNotEqual(self.export("glb", "silver"), binary)
        self.assertEqual(self.export("step", "amber"), self.export("step"))
        coords = doc["accessors"][0]
        for x, y in zip(coords["min"] + coords["max"], [-0.05, 0, -0.03, 0.05, 0.008, 0.03]):
            self.assertAlmostEqual(x, y, places=7)
        gltf = json.loads(self.export("gltf"))
        self.assertEqual(base64.b64decode(gltf["buffers"][0]["uri"].split(",")[1]), binary[28 + size :])
        self.assertTrue(self.export("ply").startswith(b"ply"))
        self.assertIn(b"3DFACE", self.export("dxf"))
        self.assertEqual(
            struct.unpack_from("<I", self.export("stl"), 80)[0] * 3, doc["accessors"][1]["count"]
        )

    def test_changed_files_refuse_mesh_but_preserve_editable_recovery(self):
        for key in ("part.mesh", "model.step"):
            file = self.folder / key
            old = file.read_bytes()
            file.write_bytes(old + b"!")
            for fmt in ("glb", "zip", "3mf"):
                with self.assertRaises(ValueError):
                    self.export(fmt)
            self.assertEqual(self.export("qdesign"), design_plan.dumps(self.plan))
            file.write_bytes(old)
        with self.assertRaises(ValueError):
            self.export("qpart")
        self.plan["features"][0]["width"] = 110
        for fmt in ("glb", "step", "qdesign", "zip"):
            with self.assertRaises(ValueError):
                self.export(fmt)

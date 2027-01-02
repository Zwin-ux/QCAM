"""Read the extra export files independently of their writers."""

import base64
from io import BytesIO
import json
from hashlib import sha256
import re
from pathlib import Path
import tempfile
import struct
import unittest
import xml.etree.ElementTree as ET
import zipfile
from unittest.mock import patch

import delivery_formats as delivery
import exchange
import portable
import project
import schema
from studio import language


class DeliveryTests(unittest.TestCase):
    def test_portable_comparison_is_self_contained_and_binds_the_mesh(self):
        with tempfile.TemporaryDirectory() as root:
            paths = {}
            for i, length in [(1, 66), (3, 70)]:
                spec = dict(language.parse("P08"), slot_length=length)
                paths[i], _ = project.generate(spec, Path(root), mode="portable")

            def read(i, key):
                return (paths[i] / key).read_bytes()

            page = delivery.comparison_page(1, 3, read)
            self.assertNotIn(str(root).encode(), page)
            self.assertNotIn(b"rev-02", page)
            self.assertNotIn(b"__PAIR__", page)
            script = page.split(b"<script>")[1].split(b"</script>")[0]
            self.assertIn(b"sha256-" + base64.b64encode(sha256(script).digest()), page)
            payload = json.loads(re.search(rb"const pair = (.+);", script).group(1))
            self.assertEqual(payload["delta"], -480)
            self.assertEqual(len(payload["changes"]), 1)
            self.assertEqual(set(payload["downloads"]), {"rev-01.qpart", "rev-03.qpart"})
            for which, i in enumerate((1, 3)):
                raw = base64.b64decode(payload["downloads"][f"rev-{i:02d}.qpart"], validate=True)
                self.assertEqual(raw, read(i, "parameters.json"))
                points, faces = delivery._mesh(read(i, "model.stl"))
                self.assertEqual(payload["meshes"][which]["points"], list(map(list, points)))
                self.assertEqual(payload["meshes"][which]["faces"], list(map(list, faces)))
            with self.assertRaisesRegex(ValueError, "checked STEP"):
                delivery.mill_pair(1, 3, read)
            with self.assertRaisesRegex(ValueError, "checked revision"):
                delivery.comparison_page(1, 3, lambda i, key: read(1 if key == "model.stl" else i, key))

    @unittest.skipUnless(project.has_step(), "requires STEP")
    def test_mill_pair_rejects_mismatched_inputs(self):
        with tempfile.TemporaryDirectory() as root:
            paths = {}
            for number, code in enumerate(("P08", "F07"), 1):
                paths[number], _ = project.generate(language.parse(code), Path(root), mode="step")

            def read(i, key):
                return (paths[i] / key).read_bytes()

            with self.assertRaisesRegex(ValueError, "same part family"):
                delivery.mill_pair(1, 2, read)
            with self.assertRaisesRegex(ValueError, "earlier parent"):
                delivery.mill_pair(2, 2, read)
            for changed in ("model.step", "parameters.json", "report.json"):
                with self.assertRaisesRegex(ValueError, "checked revision"):
                    delivery.mill_pair(1, 2, lambda i, key: read(1 if key == changed else i, key))

    def test_mesh_transports_preserve_scale_origin_and_face_order(self):
        for name in ("P08", "A17", "F07"):
            spec = schema.validate(language.parse(name))
            source = exchange.stl(portable.triangles(spec))
            exchange.check_stl(source, spec)
            outputs = delivery.exports(delivery.MESH, {"model.stl": source}.__getitem__)
            self.assertEqual(set(outputs), {"model." + extension for extension in delivery.MESH})
            faces = [f[3:12] for f in struct.iter_unpack("<12fH", source[84:])]
            data = outputs["model.glb"]
            magic, version, length, size, tag = struct.unpack_from("<4sIII4s", data)
            self.assertEqual((magic, version, length, tag), (b"glTF", 2, len(data), b"JSON"))
            self.assertEqual(size % 4, 0)
            scene = json.loads(data[20 : 20 + size])
            binary = data[28 + size :]
            self.assertEqual(struct.unpack_from("<I4s", data, 20 + size), (len(binary), b"BIN\0"))
            self.assertEqual(scene["buffers"][0]["byteLength"], len(binary))
            external = json.loads(outputs["model.gltf"])
            uri = external["buffers"][0].pop("uri")
            self.assertEqual(scene, external)
            self.assertEqual(base64.b64decode(uri.split(",")[1], validate=True), binary)
            offset = scene["bufferViews"][1]["byteOffset"]
            positions = list(struct.iter_unpack("<3f", binary[:offset]))
            indices = list(struct.iter_unpack("<3I", binary[offset:]))
            self.assertEqual(len(indices), len(faces))
            self.assertEqual(len(positions), scene["accessors"][0]["count"])
            for i, tri in enumerate(indices):
                actual = [
                    v for j in tri for x, y, z in (positions[j],) for v in (1000 * x, -1000 * z, 1000 * y)
                ]
                self.assertLess(max(abs(a - b) for a, b in zip(actual, faces[i])), 0.00005)
            with zipfile.ZipFile(BytesIO(outputs["model.3mf"])) as package:
                self.assertIsNone(package.testzip())
                model = ET.fromstring(package.read("3D/3dmodel.model"))
                self.assertEqual(model.attrib["unit"], "millimeter")
                vertices = model.findall(".//{*}vertex")
                triangles = model.findall(".//{*}triangle")
                self.assertEqual(len(vertices), len(positions))
                self.assertEqual(
                    [tuple(int(t.attrib[k]) for k in ("v1", "v2", "v3")) for t in triangles], indices
                )
                self.assertEqual(
                    model.find(".//{*}item").attrib["objectid"], model.find(".//{*}object").attrib["id"]
                )
            self.assertEqual(outputs["model.obj"].count(b"\nf "), len(faces))
            self.assertIn(f"element face {len(faces)}\n".encode(), outputs["model.ply"])
            self.assertEqual(outputs["model.dxf"].count(b"\r\n3DFACE\r\n"), len(faces))
            self.assertEqual(delivery.bundle(outputs), delivery.bundle(outputs))

    def test_blender_names_follow_the_selected_revision_without_changing_geometry(self):
        for number, length in ((2, 66), (1, 62)):
            spec = dict(language.parse("P08"), slot_length=length)
            files = {
                "model.stl": exchange.stl(portable.triangles(spec)),
                "parameters.json": json.dumps(spec).encode(),
            }
            original = delivery.exports(["glb"], files.__getitem__)["model.glb"]
            result = delivery.exports(["glb", "gltf", "qpart"], files.__getitem__, revision=number)
            glb = result["model.glb"]
            size = struct.unpack_from("<I", glb, 12)[0]
            scene = json.loads(glb[20 : 20 + size])
            expected = f"R{number:02d} · Plate · {length} × 15 mm slot"
            self.assertEqual(scene["nodes"][0]["name"], expected)
            self.assertEqual(scene["meshes"][0]["name"], expected)
            gltf = json.loads(result["model.gltf"])
            uri = gltf["buffers"][0].pop("uri")
            self.assertEqual(gltf, scene)
            self.assertEqual(base64.b64decode(uri.split(",")[1]), glb[28 + size :])
            old_size = struct.unpack_from("<I", original, 12)[0]
            self.assertEqual(original[28 + old_size :], glb[28 + size :])
            self.assertEqual(result["model.qpart"], files["parameters.json"])
            self.assertEqual(delivery.exports(["glb"], files.__getitem__, revision=number)["model.glb"], glb)

    def test_blender_labels_for_other_families_and_unchanged_standalone_export(self):
        plate = dict(language.parse("P08"), slot_length=0, slot_width=0)
        for spec, label in (
            (plate, "Plate · 126 × 70 × 8 mm"),
            (language.parse("F07"), "Flange · Ø104 × 6 mm"),
            (language.parse("A17"), "L-bracket · 154 × 56 × 58 mm"),
        ):
            files = {"model.stl": exchange.stl(portable.triangles(spec)), "parameters.json": json.dumps(spec)}
            original = delivery.exports(["gltf", "obj"], files.__getitem__)
            scene = json.loads(original["model.gltf"])
            self.assertEqual(scene["nodes"][0]["name"], "Create part")
            self.assertNotIn("name", scene["meshes"][0])
            named = delivery.exports(["obj", "gltf"], files.__getitem__, revision=12)
            self.assertEqual(named["model.obj"], original["model.obj"])
            scene["nodes"][0]["name"] = scene["meshes"][0]["name"] = "R12 · " + label
            self.assertEqual(scene, json.loads(named["model.gltf"]))

    def test_blender_refuses_mismatched_dimensions_and_invalid_revision_names(self):
        spec = language.parse("P08")
        files = {"model.stl": exchange.stl(portable.triangles(spec)), "parameters.json": json.dumps(spec)}
        for bad in (0, -1, True, "private project"):
            with self.assertRaises(ValueError):
                delivery.exports(["glb"], files.__getitem__, revision=bad)
        files["parameters.json"] = json.dumps(dict(spec, slot_length=66))
        with self.assertRaises(ValueError):
            delivery.exports(["gltf"], files.__getitem__, revision=1)
        files["parameters.json"] = json.dumps(dict(spec, note="private project"))
        with self.assertRaises(ValueError):
            delivery.exports(["glb"], files.__getitem__, revision=1)

    def test_standalone_viewer_retains_geometry_and_original_inventory(self):
        source = b"<title>Plate - QCAM Create</title><strong>QCAM Create</strong><canvas></canvas>"
        files = {"model.html": source}
        exported = delivery.exports(["html"], files.__getitem__)
        self.assertEqual(exported["model.html"], source.replace(b"QCAM Create", b"Create"))
        self.assertEqual(files["model.html"], source)

    def test_prompt_and_portable_limits(self):
        with patch.object(delivery.project, "has_step", return_value=False):
            self.assertNotIn("step", delivery.select(["all"]))
            with self.assertRaisesRegex(schema.Invalid, "cadquery"):
                delivery.select(["solidworks"])
        self.assertEqual(delivery.select(["Blender", "glb", "obj"]), ["glb", "obj"])
        for raw in (b"", b"\0" * 84, b"\0" * 80 + struct.pack("<I", 4)):
            with self.assertRaises(ValueError):
                delivery.exports(["glb"], lambda k: raw)
        with self.assertRaises(ValueError):
            delivery.exports(["../out"], self.fail)

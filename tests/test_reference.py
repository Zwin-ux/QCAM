"""Local intake regression tests. Never read private jobs or invoke Fusion."""
import io
import importlib.util
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace as Obj
import unittest
import zipfile

from desktop.geometry import reference as ref
from fusion.QCAMExport.QCAMExport import document_snapshot

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def zipped(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, value in files.items():
            archive.writestr(name, value)
    return buf.getvalue()


class FileTests(unittest.TestCase):
    def test_library_and_archive(self):
        data = (EXAMPLES/"motion-library.json").read_bytes()
        self.assertEqual(ref.archive(zipped({"library.json": data}), ".tools"), ref.library(data))
        for raw in (zipped({"one.json": data, "two.json": data}),
                    zipped({"library.json": b"x"*(ref.LIMIT+1)})):
            with self.assertRaises(ref.Invalid):
                ref.archive(raw, ".tools")
        with self.assertRaises(ref.Invalid):
            ref.library(b'{"data":[],"data":[{}]}')
        for ext in (".f3d", ".f3z"):
            result = ref.archive(zipped({"../private.f3d": b"unopened"}), ext)
            self.assertIn("inventory only", result["scope"])
            self.assertNotIn("private", result["body"])
            self.assertNotIn("library", result)

    def test_holder_and_operations(self):
        rows = json.loads((EXAMPLES/"motion-library.json").read_text())["data"][:3]
        ops = [Obj(operationId=i, parentSetup=Obj(operationId=9), isSuppressed=i == 1,
                   hasToolpath=i != 2, isToolpathValid=i != 3) for i in range(1, 6)]
        for row, diameter in zip(rows, (16, 18, 24)):
            row["holder"] = {"unit": "millimeters", "vendor": "secret", "segments": [
                {"height": 26, "lower-diameter": diameter, "upper-diameter": diameter, "notes": "secret"}]}
        tools = [Obj(toJson=lambda row=row: json.dumps(row)) for row in rows]
        lib = Obj(count=3, item=lambda i: tools[i],
                  operationsByTool=lambda t: [ops[tools.index(t)], ops[3]])
        cam = Obj(documentToolLibrary=lib, allOperations=ops)
        exported = document_snapshot(cam)
        self.assertNotIn("secret", exported)
        data = ref.library(exported.encode())
        self.assertEqual([op["row"] for op in data["library"]["operations"]], [1, 2, 3, None, None])
        for term in ("Ø16 max", "Ø18 max", "Ø24 max", "missing path", "invalid path", "suppressed",
                     "Op 5    ·    Unresolved tool", "Setup 9"):
            self.assertIn(term, data["body"])
        ops.append(ops[0])
        with self.assertRaises(ValueError):
            document_snapshot(cam)
        self.assertIn("Ø25.4", ref.holder_info({"unit": "inches", "segments": [
            {"height": 1, "lower-diameter": 1, "upper-diameter": 0.8}]}))
        self.assertIn("unresolved", ref.holder_info({"segments": [{}]}))

    def test_mesh(self):
        result = ref.read(EXAMPLES/"openpocket/openpocket-shell.stl")
        self.assertEqual(len(result["mesh"]["triangles"]), 43688*3)
        self.assertIn("80 × 48 × 12.6", result["summary"])
        text = (b"solid a\nfacet normal 0 0 1\nouter loop\nvertex 0 0 0\nvertex 1 0 0\n"
                b"vertex 0 1 0\nendloop\nendfacet\nendsolid a\n")
        self.assertEqual(ref.mesh(text)["mesh"]["bounds"], [0, 0, 0, 1, 1, 0])
        for invalid in (b"bad", text[:50], text.replace(b"1", b"nan"), text+text):
            with self.assertRaises(ValueError):
                ref.mesh(invalid)

    def test_drawing(self):
        data = (EXAMPLES/"camera-nest-mm.dxf").read_bytes()
        drawing = ref.drawing(data)
        self.assertIn("8 lines", drawing["summary"])
        self.assertIn("4 arcs", drawing["summary"])
        self.assertIn("unspecified", drawing["summary"])
        self.assertEqual(max(drawing["lines"][::2]), 100)
        self.assertIn("1 unsupported", ref.drawing(data.replace(b"LINE\n", b"INSERT\n", 1))["scope"])
        with self.assertRaises(ValueError):
            ref.drawing(data[:50])

    def test_nc_read_only(self):
        with tempfile.TemporaryDirectory() as d:
            for suffix in (".NC", ".gcode"):
                f = Path(d)/("program"+suffix)
                f.write_bytes(b"(setup note)\r\nT12\r\n")
                info = ref.read(f)
                self.assertIn("2    T12", info["body"])
                self.assertNotIn("moves", info)
                self.assertEqual(f.read_bytes(), b"(setup note)\r\nT12\r\n")
        with self.assertRaises(ValueError):
            ref.program(b"\x00binary")

    @unittest.skipUnless(importlib.util.find_spec("pypdf"), "optional pypdf")
    def test_pdf(self):
        from pypdf import PdfWriter
        writer = PdfWriter()
        writer.add_blank_page(width=100, height=100)
        out = io.BytesIO()
        writer.write(out)
        self.assertIn("No extractable text", ref.sheet(out.getvalue())["body"])
        writer.encrypt("test fixture")
        out = io.BytesIO()
        writer.write(out)
        with self.assertRaises(ref.Invalid):
            ref.sheet(out.getvalue())

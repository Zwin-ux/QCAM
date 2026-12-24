import json
import math
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from fusion.QCAMExport import QCAMExport as exporter

ROOT = Path(__file__).resolve().parents[1]
RAW = (ROOT / "examples/library.json").read_text()


class ExportTests(TestCase):
    def test_minimize(self):
        blob = json.loads(RAW)
        blob["data"][0].update({"vendor": "private", "note": "private"})
        result = exporter.snapshot(json.dumps(blob))
        self.assertNotIn("private", result)
        self.assertNotIn("description", result)
        rows = json.loads(result)["data"]
        self.assertEqual(rows[0]["geometry"]["LB"], 32)
        self.assertEqual(rows[1]["unit"], "inches")
        self.assertEqual(rows[2]["type"], "unsupported")

    def test_unresolved_and_unsupported_geometry(self):
        raw = json.loads(RAW)
        row = raw["data"][0]
        row["geometry"].pop("TA")
        row["geometry"]["shoulder-diameter"] = 10
        raw["data"][-1]["post-process"] = {"number": 4.0}
        saved = json.loads(exporter.snapshot(json.dumps(raw)))["data"]
        self.assertNotIn("TA", saved[0]["geometry"])
        self.assertEqual(saved[0]["geometry"]["shoulder-diameter"], 10)
        self.assertEqual(saved[-1]["post-process"]["number"], 4)
        row["geometry"]["TA"] = "0"
        self.assertEqual(json.loads(exporter.snapshot(json.dumps(raw)))["data"][0]["type"], "unsupported")
        row["geometry"]["TA"] = 0
        for shaft in (None, False, {"segments": None}, {"segments": [{}]}):
            row["shaft"] = shaft
            result = json.loads(exporter.snapshot(json.dumps(raw)))
            self.assertEqual(result["data"][0]["type"], "unsupported")

    def test_invalid(self):
        for raw in ("[]", "{}", '{"data":[]}', '{"data":[1]}', '{"data":[{"geometry":{"DC": NaN}}]}'):
            with self.assertRaises(ValueError):
                exporter.snapshot(raw)

    def test_export_never_replaces_a_file(self):
        with TemporaryDirectory() as tmp:
            dest = exporter.save_new(Path(tmp) / "local", RAW)
            with self.assertRaises(FileExistsError):
                exporter.save_new(dest, "replaced")
            self.assertEqual(dest.read_text(), RAW)

    def test_host_cancel_and_export(self):
        app = Mock()
        cam = app.activeDocument.products.itemByProductType.return_value
        cam.allOperations = []
        library = cam.documentToolLibrary
        library.count = 1
        library.item.return_value.toJson.return_value = json.dumps(json.loads(RAW)["data"][0])
        library.operationsByTool.return_value = []
        dialog = app.userInterface.createFileDialog.return_value
        core = SimpleNamespace(Application=SimpleNamespace(get=lambda: app),
                               DialogResults=SimpleNamespace(DialogOK=1))
        adsk = SimpleNamespace(cam=Mock(), core=core)
        with patch.dict(sys.modules, {"adsk": adsk, "adsk.cam": adsk.cam, "adsk.core": core}), TemporaryDirectory() as tmp:
            target = Path(tmp) / "test.json"
            dialog.filename = str(target)
            dialog.showSave.return_value = 0
            exporter.run(None)
            self.assertFalse(target.exists())
            dialog.showSave.return_value = 1
            exporter.run(None)
            self.assertEqual(target.read_text(), exporter.document_snapshot(cam))
            app.activeDocument = None
            exporter.run(None)
            self.assertEqual(dialog.showSave.call_count, 2)


class SketchTests(TestCase):
    def test_both_loops_close_and_fit_drawing(self):
        tokens = (ROOT / "examples/camera-nest-mm.dxf").read_text().splitlines()
        loops = {"PLATE": [], "POCKET": []}
        row = {}
        for code, value in zip(tokens[::2], tokens[1::2]):
            if code == "0":
                if row.get("0") in ("LINE", "ARC"):
                    start = (float(row["10"]), float(row["20"]))
                    if row["0"] == "ARC":
                        self.assertEqual(float(row["40"]), 6)
                        cx, cy = start
                        def point(angle):
                            a = math.radians(float(angle))
                            return round(cx+6*math.cos(a), 8), round(cy+6*math.sin(a), 8)
                        start, end = point(row["50"]), point(row["51"])
                    else:
                        end = (float(row["11"]), float(row["21"]))
                    loops[row["8"]].append((start, end))
                row = {}
            row[code] = value
        for layer, edges in loops.items():
            self.assertEqual(len(edges), 4 if layer == "PLATE" else 8)
            for i, (start, end) in enumerate(edges):
                self.assertEqual(start, edges[i-1][1])
            x, y = zip(*(a for a, _ in edges))
            self.assertEqual((min(x), min(y), max(x), max(y)),
                             (0, 0, 100, 60) if layer == "PLATE" else (51, 18, 93, 42))

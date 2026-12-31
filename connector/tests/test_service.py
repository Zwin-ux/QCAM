"""Exercise the application in process. No account, network, native CAD or machine."""

import base64
import hashlib
import io
import json
from pathlib import Path
import sys
from threading import Event, Thread
import unittest
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import app
import delivery
import parts
import rpc

ORIGIN = "https://qcam.example.org"
P08 = {"example_id": "P08"}


def message(method="tools/list", **params):
    return {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}


def create(**args):
    return message("tools/call", name=parts.MODEL, arguments=args)


class ApplicationTest(unittest.TestCase):
    def setUp(self):
        self.app = app.Application(ORIGIN)

    def request(self, path="/mcp", data=b"", method="POST", **values):
        if isinstance(data, dict):
            data = app.json_data(data)
        env = {
            "PATH_INFO": path,
            "REQUEST_METHOD": method,
            "HTTP_HOST": "qcam.example.org",
            "CONTENT_TYPE": app.JSON,
            "CONTENT_LENGTH": str(len(data)),
            "wsgi.input": io.BytesIO(data),
            **values,
        }
        headers = []
        result = b"".join(self.app(env, lambda s, h: headers.extend([int(s[:3]), dict(h)])))
        status, fields = headers
        self.assertEqual(fields["Cache-Control"], "private, no-store")
        if method != "HEAD":
            self.assertEqual(int(fields["Content-Length"]), len(result))
        return status, fields, result

    def send(self, data, status=200, **env):
        code, _, body = self.request(data=data, **env)
        self.assertEqual(code, status)
        return json.loads(body) if body else None

    def test_public_routes(self):
        for route in ["/", "/privacy", "/terms", "/support", "/assets/icon.png", "/healthz"]:
            status, fields, body = self.request(route, method="GET")
            self.assertEqual(status, 200)
            self.assertNotIn(b"__ORIGIN__", body)
            self.assertEqual(fields["X-Frame-Options"], "DENY")
            self.assertEqual(fields["Referrer-Policy"], "no-referrer")
            self.assertEqual(self.request(route, method="HEAD"), (status, fields, b""))
        self.assertEqual(self.request(method="GET")[0:1], (405,))
        self.assertEqual(self.request("/model", method="GET")[0], 404)
        self.assertEqual(self.request("/support")[0], 405)
        for route in ("/part", "/source/SHA256SUMS", "/docs", "/site", "/private", "/unknown"):
            self.assertEqual(self.request(route, method="GET")[0], 404)
        self.assertEqual(
            self.request("/healthz", method="GET", HTTP_HOST="healthcheck.railway.app")[0], 200
        )

    def test_validation_challenge_scoped_and_optional(self):
        route = "/.well-known/openai-apps-challenge"
        self.assertNotIn(route, self.app.public)
        self.assertEqual(app.Application(ORIGIN, "sample").public[route], ("text/plain", b"sample"))
        for invalid in ("x\ny", "å", "x" * 2049):
            with self.assertRaises(ValueError):
                app.Application(ORIGIN, invalid)

    def test_origin_and_host(self):
        for origin in ("http://qcam.example.org", "https://invalid.org/", "null", "https://x:443"):
            with self.assertRaises(ValueError):
                app.Application(origin)
        for invalid in ("null", "", "http://qcam.example.org", "https://other.invalid"):
            self.assertEqual(self.request(data=message(), HTTP_ORIGIN=invalid)[0], 403)
        self.assertEqual(self.request(data=message(), HTTP_HOST="other.invalid")[0], 421)
        for valid in app.WEB_CLIENTS | {ORIGIN}:
            self.assertIn("result", self.send(message(), HTTP_ORIGIN=valid))
        self.assertEqual(self.request("/model", HTTP_ORIGIN="https://chatgpt.com")[0], 403)
        self.assertEqual(self.request("/model", HTTP_ORIGIN="null")[0], 403)

    def test_boundary(self):
        for status, opts in [
            (415, {"CONTENT_TYPE": "text/html"}),
            (415, {"HTTP_CONTENT_ENCODING": "gzip"}),
            (411, {"CONTENT_LENGTH": ""}),
            (411, {"CONTENT_LENGTH": "-1"}),
            (413, {"CONTENT_LENGTH": str(app.MAX_BODY + 1)}),
            (400, {"CONTENT_LENGTH": "1200"}),
        ]:
            self.assertEqual(self.request(data=b"{}", **opts)[0], status)
        for data in (
            b'{"jsonrpc":"2.0","id":4,"id":5}',
            b'{"x":NaN}',
            b'{"x":1e999}',
            b'{"x":Infinity}',
            b"\xff",
            b"[" * 2000,
        ):
            self.assertEqual(self.send(data, 400)["error"]["code"], -32700)
        for data in [b"[]", b"null", {"id": 4}, dict(message(), id=True), dict(message(), id=2**60)]:
            self.assertEqual(self.send(data, 400)["error"]["code"], -32600)
        self.assertEqual(self.send(message("unknown"))["error"]["code"], -32601)
        self.assertEqual(self.send(message("tools/call", name="missing"), 400)["error"]["code"], -32602)

    def test_notification_cannot_dispatch(self):
        for msg in (message("notifications/initialized"), create(**P08)):
            del msg["id"]
            self.assertIsNone(self.send(msg, 202))

        self.assertEqual(self.app.parts.model_budget.credit, 12)

    def test_legacy_discovery(self):
        for version in rpc.PRIOR:
            init = message(
                "initialize",
                protocolVersion=version,
                capabilities={},
                clientInfo={"name": "qa", "version": "1"},
            )
            result = self.send(init)["result"]
            self.assertEqual(result["protocolVersion"], version)
            self.assertEqual(result["capabilities"], {"tools": {}, "resources": {}})
            self.assertEqual(self.send(message("ping"), HTTP_MCP_PROTOCOL_VERSION=version)["result"], {})
        result = self.send(message())["result"]
        self.assertEqual([t["name"] for t in result["tools"]], [parts.MODEL, parts.BRIEF])
        self.assertEqual([t["annotations"]["readOnlyHint"] for t in result["tools"]], [True, True])
        self.assertTrue(all(not t["inputSchema"]["additionalProperties"] for t in result["tools"]))

    def test_modern_headers(self):
        meta = {rpc.NS + "protocolVersion": rpc.CURRENT, rpc.NS + "clientCapabilities": {}}
        req = message("server/discover", _meta=meta)
        headers = {"HTTP_MCP_PROTOCOL_VERSION": rpc.CURRENT, "HTTP_MCP_METHOD": req["method"]}
        result = self.send(req, **headers)["result"]
        self.assertEqual(result["supportedVersions"], [rpc.CURRENT, *rpc.PRIOR])
        self.assertEqual(result["resultType"], "complete")
        self.assertEqual(self.send(req, 400, **headers, HTTP_MCP_NAME="x")["error"]["code"], -32020)
        req = message("tools/call", _meta=meta, name=parts.BRIEF, arguments={"query": "P08"})
        headers["HTTP_MCP_METHOD"] = req["method"]
        headers["HTTP_MCP_NAME"] = parts.BRIEF
        for field in headers:
            mod = {k: v for k, v in headers.items() if k != field}
            self.assertEqual(self.send(req, 400, **mod)["error"]["code"], -32020)
        for bad in ["", parts.MODEL, "=?base64?bad?=", " a", "a\n", "å"]:
            self.assertEqual(
                self.send(req, 400, **dict(headers, HTTP_MCP_NAME=bad))["error"]["code"], -32020
            )
        plain = self.send(req, **headers)
        headers["HTTP_MCP_NAME"] = "=?base64?" + base64.b64encode(parts.BRIEF.encode()).decode() + "?="
        self.assertEqual(plain, self.send(req, **headers))
        meta[rpc.NS + "protocolVersion"] = headers["HTTP_MCP_PROTOCOL_VERSION"] = "2027-01-01"
        self.assertEqual(self.send(req, 400, **headers)["error"]["code"], -32022)

    def test_catalog(self):
        def find(query, **kw):
            return self.send(message("tools/call", name=parts.BRIEF, arguments=dict(query=query, **kw)))[
                "result"
            ]

        all_parts = find("all")["structuredContent"]
        self.assertEqual(all_parts["total"], 100)
        self.assertEqual(all_parts["next_page"], 2)
        for entry in parts.library.examples():
            result = find(entry["id"])["structuredContent"]["example"]
            self.assertEqual(result["spec"], entry["spec"])
            self.assertTrue(result["build"].startswith("In Create, build "))
            self.assertNotIn("STEP", result["build"])
            self.assertIn("STEP", entry["build"])
            parts._request({"example_id": entry["id"]})
        for invalid in (find("", page=2), find("P08", page=2), find("all", page=True), find("x" * 101)):
            self.assertTrue(invalid["isError"])

    def test_rejected_edit_does_not_block_corrected_part(self):
        self.app.parts.model_budget = delivery.Budget(1, 0)
        for invalid in [
            {"units": "in"},
            {"slot_length": 15.499},
            {"slot_length": True},
            {"slot_length": 127},
            {"length": 0},
            {"slot_length": "7 in"},
            {"kind": "flange"},
            {"filename": "PRIVATE"},
            {"script": "PRIVATE"},
            {"example_id": "P41"},
            {"example_id": "F31"},
            {"example_id": []},
        ]:
            error = self.send(create(**(P08 | invalid)))["result"]
            self.assertTrue(error["isError"])
            self.assertNotIn("PRIVATE", str(error))

            self.assertEqual(self.app.parts.model_budget.credit, 1)
        corrected = self.send(create(**P08, slot_length=15.5))["result"]
        self.assertFalse(corrected["isError"])
        self.assertIn("qcam/part", corrected["_meta"])
        self.assertEqual(self.app.parts.model_budget.credit, 0)
        refused = self.send(create(**P08))["result"]
        self.assertIn("capacity", refused["content"][0]["text"])
        bad = self.send(create(**P08, slot_length=1))["result"]
        self.assertIn("0.5 mm", bad["content"][0]["text"])

    def test_resource(self):
        tools = self.send(message())["result"]["tools"]
        meta = tools[0]["_meta"]
        uri = meta["ui"]["resourceUri"]
        self.assertTrue(uri.startswith("ui://qcam/"))
        self.assertEqual(uri, meta["openai/outputTemplate"])
        self.assertEqual(meta["ui"]["visibility"], ["model", "app"])
        self.assertNotIn("ui", tools[1]["_meta"])
        listed = self.send(message("resources/list"))["result"]["resources"]
        self.assertEqual([v["uri"] for v in listed], [uri])
        self.assertEqual(self.send(message("resources/templates/list"))["result"]["resourceTemplates"], [])
        res = self.send(message("resources/read", uri=uri))["result"]["contents"][0]
        self.assertEqual(res["mimeType"], "text/html;profile=mcp-app")
        self.assertEqual(res["_meta"]["ui"]["domain"], ORIGIN)
        self.assertEqual(res["_meta"]["ui"]["csp"], {"connectDomains": [], "resourceDomains": []})
        for included in [
            "<canvas",
            "ui/initialize",
            "ui/notifications/tool-result",
            "tools/call",
            "createViewport",
        ]:
            self.assertIn(included, res["text"])
        for excluded in [
            "<iframe",
            "<script src",
            "XMLHttpRequest",
            "fetch(",
            "viewer_url",
            "localStorage",
            "document.cookie",
        ]:
            self.assertNotIn(excluded, res["text"])
        bad = self.send(message("resources/read", uri="file:///private"))["error"]
        self.assertEqual(bad["code"], -32002)
        self.assertNotIn("private", str(bad))
        self.assertEqual(self.send(message("resources/read"), 400)["error"]["code"], -32602)

    def test_volume_and_inline_result(self):
        receipts = []
        for edit in [False, True]:
            args = {"slot_length": 66} if edit else {}
            reply = self.send(create(**P08, **args), HTTP_X_FORWARDED_HOST="example.invalid")["result"]
            fields = reply["structuredContent"]
            self.assertEqual(fields, json.loads(reply["content"][0]["text"]))
            self.assertEqual(fields["edits"], {"slot_length": {"from": 62, "to": 66}} if edit else {})
            self.assertEqual(fields["volume_change_from_example_mm3"], -480 if edit else 0)
            self.assertEqual(len(reply["content"]), 1)
            self.assertNotIn("download", fields)
            self.assertNotIn("http", str(fields))
            file = reply["_meta"]["qcam/part"]
            data = base64.b64decode(file["zip"], validate=True)
            self.assertEqual(file["version"], 1)
            self.assertEqual(hashlib.sha256(data).hexdigest(), file["sha256"])
            receipts.append(file["sha256"])
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                self.assertEqual(
                    archive.namelist(),
                    ["model.stl", "model.scad", "parameters.json", "report.json", "preview.png"],
                )
                mesh = archive.read("model.stl")
                self.assertTrue(mesh.startswith(b"Create   /   units mm"))
                self.assertTrue(archive.read("model.scad").startswith(b"// Create "))
                self.assertEqual(file["stl"]["bytes"], len(mesh))
                self.assertEqual(file["stl"]["compressed"], archive.getinfo("model.stl").compress_size)
                self.assertEqual(file["stl"]["sha256"], hashlib.sha256(mesh).hexdigest())
                self.assertEqual(json.loads(archive.read("parameters.json")), fields["parameters"])
                report = json.loads(archive.read("report.json"))
                self.assertTrue(report["stl"]["closed_edges"])
                self.assertEqual(report["stl"]["through_features"], 5)
                self.assertIsNone(report["step"])
                for name, digest in report["sha256"].items():
                    self.assertEqual(digest, hashlib.sha256(archive.read(name)).hexdigest())
        self.assertNotEqual(*receipts)
        self.assertFalse(hasattr(self.app, "downloads"))

    def test_output_budget(self):
        self.app.bytes = delivery.Budget(0, 0)
        self.assertEqual(self.request(data=create(**P08))[0], 429)
        self.assertEqual(self.app.parts.model_budget.credit, 12)
        self.app.bytes = delivery.Budget(1025, 0)
        self.assertEqual(self.request(data=create(**P08))[0], 429)
        self.assertEqual(self.request("/healthz", method="GET")[0], 200)

    def test_limits(self):
        now = [0]
        budget = delivery.Budget(12, 4, clock=lambda: now[0])
        for _ in range(12):
            self.assertTrue(budget.take())
        self.assertFalse(budget.take())
        now[0] += 15
        self.assertTrue(budget.take())
        self.assertFalse(budget.take())

    def test_concurrency(self):
        # Hold the real worker slot with a controlled stub. Fill two queue slots without sleeps.
        service = self.app.parts
        service.model_budget = delivery.Budget(3, 0)
        entered, finish = Event(), Event()

        def compute(*_):
            entered.set()
            finish.wait(5)
            raise RuntimeError("PRIVATE")

        results = []
        with patch.object(parts, "_model", side_effect=compute):
            worker = Thread(target=lambda: results.append(service.call(parts.MODEL, P08)))
            worker.start()
            try:
                self.assertTrue(entered.wait(3))
                self.assertFalse(service.worker.acquire(blocking=False))
                with service.queue, service.queue:
                    blocked = service.call(parts.MODEL, P08)
                    self.assertIn("capacity", blocked["content"][0]["text"])
                self.assertEqual(service.model_budget.credit, 2)
            finally:
                finish.set()
                worker.join(3)
        self.assertFalse(worker.is_alive())
        self.assertTrue(results[0]["isError"])
        self.assertNotIn("PRIVATE", str(results))

        for lock, count in ((service.worker, 1), (service.queue, 3)):
            for _ in range(count):
                self.assertTrue(lock.acquire(blocking=False))
            for _ in range(count):
                lock.release()


if __name__ == "__main__":
    unittest.main()

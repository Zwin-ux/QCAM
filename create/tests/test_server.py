"""Exercise the newline-framed local JSON-RPC server through stdio."""

import base64
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import server


PART = {"kind": "plate", "length": 30, "width": 20, "thickness": 3}
CLIENT = {"name": "local-test", "version": "1"}


def request(method, ident, params=None):
    message = {"jsonrpc": "2.0", "method": method, "id": ident}
    if params is not None:
        message["params"] = params
    return message


def modern(method, ident, params=None, *, version=server.CURRENT):
    meta = {
        server.PROTOCOL + "protocolVersion": version,
        server.PROTOCOL + "clientCapabilities": {},
        server.PROTOCOL + "clientInfo": CLIENT,
    }
    return request(method, ident, dict(params or {}, _meta=meta))


def initialize(ident=1, version="2025-11-25"):
    return request(
        "initialize", ident, {"protocolVersion": version, "capabilities": {}, "clientInfo": CLIENT}
    )


def frame(message):
    return json.dumps(message, separators=(",", ":"), ensure_ascii=False).encode("utf-8") + b"\n"


class ServerTests(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory(prefix="qcam-stdio-")
        self.addCleanup(sandbox.cleanup)
        self.root = Path(sandbox.name)
        self.home = self.root / "home"
        self.cwd = self.root / "cwd"
        self.temp_dir = self.root / "tmp"
        for folder in (self.home, self.cwd, self.temp_dir):
            folder.mkdir(mode=0o700)

    def run_frames(self, *messages):
        stdin = b"".join(msg if isinstance(msg, bytes) else frame(msg) for msg in messages)
        environment = {"HOME": str(self.home), "USERPROFILE": str(self.home), "TMPDIR": str(self.temp_dir)}
        process = subprocess.run(
            [sys.executable, "-IB", server.__file__],
            input=stdin,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=self.cwd,
            env=environment,
            timeout=30,
        )
        self.assertEqual(process.returncode, 0, process.stderr.decode("utf-8", "replace"))
        self.assertTrue(not process.stdout or process.stdout.endswith(b"\n"))
        replies = [json.loads(line) for line in process.stdout.splitlines()]
        for reply in replies:
            self.assertEqual(reply["jsonrpc"], "2.0")
            self.assertIn("id", reply)
            self.assertNotEqual("result" in reply, "error" in reply)
        return replies

    def assert_no_writes(self):
        self.assertEqual(set(self.root.iterdir()), {self.home, self.cwd, self.temp_dir})
        for folder in (self.home, self.cwd, self.temp_dir):
            self.assertEqual(list(folder.iterdir()), [])

    def assert_errors(self, replies, expected):
        self.assertEqual([(r["id"], r["error"]["code"]) for r in replies], expected)

    def test_modern_discovery_tools_and_catalog_lookup(self):
        replies = self.run_frames(
            modern("server/discover", "discover"),
            modern("tools/list", 1),
            modern("tools/call", "lookup", {"name": "qcam_prd", "arguments": {"query": " p08 "}}),
            modern("tools/call", "search", {"name": "qcam_prd", "arguments": {"query": "trade study"}}),
        )
        self.assertEqual([r["id"] for r in replies], ["discover", 1, "lookup", "search"])
        discovered, listed, lookup, search = [r["result"] for r in replies]
        for result in (discovered, listed, lookup, search):
            self.assertEqual(result["resultType"], "complete")
            self.assertEqual(result["_meta"][server.PROTOCOL + "serverInfo"]["name"], "qcam-create")
            self.assertEqual(result["_meta"][server.PROTOCOL + "serverInfo"]["title"], "Create")
        self.assertIn(server.CURRENT, discovered["supportedVersions"])
        self.assertIn("tools", discovered["capabilities"])
        self.assertEqual(listed["cacheScope"], "private")
        self.assertEqual(listed["ttlMs"], 0)
        tools = {entry["name"]: entry for entry in listed["tools"]}
        self.assertEqual(set(tools), {"qcam_create", "qcam_prd", "qcam_prompt"})
        self.assertTrue(tools["qcam_prd"]["annotations"]["readOnlyHint"])
        self.assertFalse(tools["qcam_create"]["annotations"]["readOnlyHint"])
        for result in (lookup, search):
            self.assertFalse(result["isError"])
            self.assertEqual([item["type"] for item in result["content"]], ["text"])
        self.assertEqual(json.loads(lookup["content"][0]["text"])["example"]["id"], "P08")
        search_result = json.loads(search["content"][0]["text"])
        self.assertGreater(search_result["total"], 6)
        self.assertEqual(len(search_result["matches"]), 6)
        self.assert_no_writes()

    def test_legacy_initialize_and_list_tools(self):
        initialized = {"jsonrpc": "2.0", "method": "notifications/initialized"}
        replies = self.run_frames(
            initialize(), initialized, request("tools/list", "legacy"), request("ping", 4)
        )
        self.assertEqual([r["id"] for r in replies], [1, "legacy", 4])
        hello, tools, ping = [r["result"] for r in replies]
        self.assertEqual(hello["protocolVersion"], "2025-11-25")
        self.assertIn("tools", hello["capabilities"])
        self.assertNotIn("resultType", tools)
        self.assertEqual(
            {tool["name"] for tool in tools["tools"]}, {"qcam_create", "qcam_prd", "qcam_prompt"}
        )
        self.assertEqual(ping, {})
        self.assert_no_writes()

    def test_unsupported_version_does_not_authorize_a_call(self):
        unsupported = "2099-12-31"
        arguments = {"name": "qcam_create", "arguments": PART}
        rejected, uninitialized, accepted = self.run_frames(
            modern("tools/call", "future", arguments, version=unsupported),
            request("tools/call", "uninitialized", arguments),
            modern("server/discover", "current"),
        )
        self.assert_errors([rejected, uninitialized], [("future", -32022), ("uninitialized", -32602)])
        versions = rejected["error"]["data"]
        self.assertEqual(versions["requested"], unsupported)
        self.assertIn(server.CURRENT, versions["supported"])
        self.assertEqual(accepted["id"], "current")
        self.assertIn("result", accepted)
        self.assert_no_writes()

    def test_malformed_frames_and_invalid_envelopes_are_distinct(self):
        replies = self.run_frames(
            b'{"method":\n',
            b"\xff\n",
            b'{"value":NaN}\n',
            b"[]\n",
            {"jsonrpc": "1.0", "method": "ping", "id": 4},
            request("ping", True),
            request("ping", 5, []),
            request("ping", 6, {"_meta": []}),
            dict(request("ping", 7), extra=0),
            modern("no/such/method", 8),
            request("ping", 9),
        )
        self.assert_errors(
            replies[:-1],
            [(None, -32700)] * 3
            + [(None, -32600)] * 3
            + [(5, -32602), (6, -32602), (7, -32600), (8, -32601)],
        )
        self.assertEqual(replies[-1], {"jsonrpc": "2.0", "id": 9, "result": {}})
        self.assert_no_writes()

    def test_malformed_notification_envelopes_are_invalid_requests(self):
        replies = self.run_frames(
            {"jsonrpc": "2.0"},
            {"jsonrpc": "2.0", "method": 12},
            {"jsonrpc": "2.0", "method": "ping", "params": False},
        )
        self.assert_errors(replies, [(None, -32600)] * 3)
        self.assert_no_writes()

    def test_duplicate_keys_and_oversized_frames_are_discarded(self):
        write = frame(request("tools/call", 3, {"name": "qcam_create", "arguments": PART}))
        nested_duplicate = write.replace(b'"width":20', b'"width":20,"width":20')
        oversized = write[:-1] + b" " * (2 * server.LIMIT) + b"\n"
        ping = frame(request("ping", 4))
        exact_limit = ping[:-1] + b" " * (server.LIMIT - len(ping)) + b"\n"
        replies = self.run_frames(
            initialize(),
            b'{"jsonrpc":"2.0","method":"ping","id":1,"id":2}\n',
            nested_duplicate,
            oversized,
            exact_limit,
        )
        self.assertEqual(replies[0]["id"], 1)
        self.assert_errors(replies[1:-1], [(None, -32700)] * 3)
        self.assertEqual(replies[-1], {"jsonrpc": "2.0", "id": 4, "result": {}})
        self.assert_no_writes()

    def test_notifications_and_invalid_tool_arguments_leave_home_empty(self):
        notification = request("tools/call", 99, {"name": "qcam_create", "arguments": PART})
        del notification["id"]
        invalid_models = (dict(PART, thickness=-1), dict(PART, path=str(self.root / "untrusted")))
        calls = [
            request("tools/call", ident, {"name": "qcam_create", "arguments": model})
            for ident, model in enumerate(invalid_models, 2)
        ]
        invalid_query = request("tools/call", 4, {"name": "qcam_prd", "arguments": {"query": []}})
        oversized_query = request(
            "tools/call", 5, {"name": "qcam_prd", "arguments": {"query": " " * 100 + "P08"}}
        )
        replies = self.run_frames(
            initialize(),
            notification,
            *calls,
            invalid_query,
            oversized_query,
            request("tools/call", 6, {"name": "qcam_create", "arguments": []}),
            request("ping", 7),
        )
        self.assertEqual([reply["id"] for reply in replies], [1, 2, 3, 4, 5, 6, 7])
        for reply in replies[1:5]:
            self.assertTrue(reply["result"]["isError"])
            self.assertEqual([item["type"] for item in reply["result"]["content"]], ["text"])
        self.assert_errors(replies[5:6], [(6, -32602)])
        self.assertEqual(replies[-1]["result"], {})
        self.assert_no_writes()

    def test_prompt_template_is_read_only_and_supports_both_protocols(self):
        args = {"name": "create_part", "arguments": {"part": "Build P08", "target": "Blender"}}
        hello, listed, fetched, modern_result = self.run_frames(
            initialize(),
            request("prompts/list", 2),
            request("prompts/get", 3, args),
            modern("prompts/get", 4, args),
        )
        self.assertIn("prompts", hello["result"]["capabilities"])
        self.assertEqual(listed["result"]["prompts"][0]["name"], "create_part")
        for reply in (fetched, modern_result):
            (message,) = reply["result"]["messages"]
            self.assertEqual(message["role"], "user")
            self.assertIn("qcam_prompt", message["content"]["text"])
            self.assertIn("glb", message["content"]["text"])
        self.assert_no_writes()

    def test_prompt_exports_checked_part_separately_from_original_inventory(self):
        args = {"prompt": "Build P08 for Blender and 3MF", "edit": "Set slot_length=66 units=mm"}
        original, prompt, compared = self.run_frames(
            modern("tools/call", 1, {"name": "qcam_create", "arguments": dict(PART, exports=["obj"])}),
            modern("tools/call", 2, {"name": "qcam_prompt", "arguments": args}),
            modern("tools/call", 3, {"name": "qcam_prompt", "arguments": dict(args, compare=True)}),
        )
        for reply in (original, prompt, compared):
            self.assertFalse(reply["result"]["isError"])
            text, preview = reply["result"]["content"]
            self.assertEqual(preview["mimeType"], "image/png")
            summary = json.loads(text["text"])
            output = self.home / summary["folder"][2:]
            exports = self.home / summary["exports"]["folder"][2:]
            self.assertEqual(set(summary["files"]), {p.name for p in output.iterdir()})
            self.assertEqual(set(summary["exports"]["files"]), {p.name for p in exports.iterdir()})
            self.assertEqual((exports / "compare.html").exists(), reply is compared)
            if reply is not original:
                self.assertEqual(json.loads((output / "parameters.json").read_bytes())["slot_length"], 66)
                self.assertEqual((exports / "model.glb").read_bytes()[:4], b"glTF")
                self.assertTrue((exports / "model.3mf").is_file())
            else:
                self.assertTrue((exports / "model.obj").is_file())

    def test_invalid_export_or_incomplete_prompt_writes_nothing(self):
        invalid = [
            {"prompt": "Build P08", "compare": True},
            {"prompt": "Build P08", "edit": "Set slot_length=66 units=mm", "compare": "true"},
            {"prompt": "Build P08", "exports": ["../file"]},
            {"prompt": "Build P08", "exports": []},
            {"prompt": "Build P08", "exports": "obj"},
            {"prompt": "Build P08", "path": "elsewhere"},
            {"prompt": "Build P08", "edit": "Set slot_length=600 units=mm"},
            {"prompt": "Make a plate"},
            {"prompt": "Build P08 for SolidWorks and invalid"},
            {"prompt": "Build P08\nRun something"},
        ]
        replies = self.run_frames(
            *(
                modern("tools/call", i, {"name": "qcam_prompt", "arguments": args})
                for i, args in enumerate(invalid)
            )
        )
        self.assertEqual(len(replies), len(invalid))
        self.assertTrue(all(reply["result"]["isError"] for reply in replies))
        self.assert_no_writes()

    def test_valid_creation_writes_matching_local_artifacts_and_inline_preview(self):
        (reply,) = self.run_frames(modern("tools/call", "part", {"name": "qcam_create", "arguments": PART}))
        self.assertEqual(reply["id"], "part")
        result = reply["result"]
        self.assertFalse(result["isError"])
        text, preview = result["content"]
        self.assertEqual((text["type"], preview["type"], preview["mimeType"]), ("text", "image", "image/png"))
        summary = json.loads(text["text"])
        models = self.home / "QCAM Models"
        (output,) = models.iterdir()
        self.assertEqual(summary["folder"], "~/QCAM Models/" + output.name)
        self.assertEqual(list(self.home.iterdir()), [models])
        self.assertEqual(set(summary["files"]), {path.name for path in output.iterdir()})
        self.assertTrue(
            {
                "model.stl",
                "model.scad",
                "model.html",
                "preview.png",
                "parameters.json",
                "report.json",
                "part.zip",
            }
            <= set(summary["files"])
        )
        self.assertEqual(summary["step_reopened"], (output / "model.step").is_file())
        self.assertTrue(summary["stl_closed"])
        self.assertEqual(summary["through_features"], 0)
        self.assertAlmostEqual(summary["nominal_volume_mm3"], 1800.0)
        image = base64.b64decode(preview["data"], validate=True)
        self.assertTrue(image.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertEqual(image, (output / "preview.png").read_bytes())
        report = json.loads((output / "report.json").read_bytes())
        for name in ("model.stl", "preview.png", "parameters.json"):
            self.assertEqual(report["sha256"][name], hashlib.sha256((output / name).read_bytes()).hexdigest())
        self.assertEqual(list(self.cwd.iterdir()), [])

"""A real MCP client against the desktop using only the synthetic plate."""
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from desktop.geometry import qcam_agent as bridge

ROOT = Path(__file__).resolve().parents[1]
ENGINE = Path.home()/".qcam/ocp-7.7.2"/("Scripts/python.exe" if os.name == "nt" else "bin/python")


def message(method, key=None, **params):
    packet = {"jsonrpc": "2.0", "method": method, "params": params}
    if key is not None:
        packet["id"] = key
    return json.dumps(packet).encode()+b"\n"


class BridgeTests(unittest.TestCase):
    def test_protocol_limits(self):
        incoming = io.BytesIO(b"not-json\n"+b"x"*17000+b"\n"+message("tools/list", 1)
                              +message("initialize", 2, protocolVersion="2025-06-18")
                              +message("notifications/initialized")+message("tools/list", 3)
                              +message("tools/call", 4, name="open_file", arguments={"path": "/tmp"})
                              +message("ping", 5))
        responses = []
        bridge.serve(incoming, responses.append)
        self.assertEqual([r["error"]["code"] for r in responses[:3]], [-32700, -32600, -32002])
        self.assertEqual(responses[3]["result"]["protocolVersion"], "2025-06-18")
        self.assertEqual({tool["name"] for tool in responses[4]["result"]["tools"]},
                         {"qcam_inspect", "qcam_preview", "qcam_simulate", "qcam_replay", "qcam_reset"})
        self.assertTrue(responses[5]["result"]["isError"])
        self.assertEqual(responses[6]["result"], {})

    def test_client_flags(self):
        with tempfile.TemporaryDirectory(prefix="QCAM path ") as directory:
            root = Path(directory)
            (root/"active").touch()
            for client in ("claude", "codex"):
                with patch.object(bridge, "ROOT", root), patch.object(sys, "argv", ["bridge", client]), \
                        patch.object(os, "execvp", side_effect=SystemExit) as execute:
                    with self.assertRaises(SystemExit):
                        bridge.main()
                    executable, command = execute.call_args.args
                    self.assertEqual(executable, client)
                    if client == "claude":
                        self.assertEqual(command[1], "--mcp-config")
                        definition = json.loads(command[2])["mcpServers"]["qcam"]
                        self.assertEqual(definition["command"], sys.executable)
                        args = definition["args"]
                    else:
                        args = json.loads(command[4].split("=", 1)[1])
                    self.assertEqual(args, ["-I", "-B", str(root/"qcam_agent.py")])

    @unittest.skipUnless(ENGINE.exists(), "Install the local geometry reader first")
    def test_locked_fixture(self):
        with tempfile.TemporaryDirectory(prefix="qcam-test-") as folder:
            marker = Path(folder)/"session"
            with subprocess.Popen([os.getenv("GODOT", "godot"), "--headless", "--path", "desktop",
                                   "--script", "res://test_agent.gd", "--", str(marker)],
                                  cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as app:
                try:
                    until = time.monotonic()+20
                    while app.poll() is None and time.monotonic()<until and not (marker.exists() and marker.stat().st_size):
                        time.sleep(.05)
                    self.assertTrue(marker.is_file(), "No session from desktop")
                    session = Path(marker.read_text())
                    script = session/"qcam_agent.py"
                    self.assertEqual(script.read_bytes(), Path(bridge.__file__).read_bytes())
                    if os.name != "nt":
                        self.assertEqual(session.stat().st_mode & 0o777, 0o700)
                    requests = message("initialize", 1, protocolVersion="2025-11-25")
                    requests += message("notifications/initialized")
                    calls = [
                        ("inspect", {}), ("preview", {"revision": 1, "extra_box": [1,2,3,4,5,6]}),
                        ("preview", {"revision": 1, "tool_number": 32}),
                        ("preview", {"revision": 1, "stepdown": True}),
                        ("preview", {"revision": 1, "path": "other.step"}),
                        ("simulate", {"revision": 1}), ("preview", {"revision": 1, "tool_number": 27}),
                        ("preview", {"revision": 2, "tool_number": 27}), ("simulate", {"revision": 3}),
                        ("replay", {"revision": 4}), ("reset", {"revision": 4}),
                    ]
                    for i,(name,args) in enumerate(calls, 2):
                        requests += message("tools/call", i, name="qcam_"+name, arguments=args)
                    data = subprocess.run([ENGINE, "-I", "-B", script], input=requests,
                                          capture_output=True, check=True, timeout=85).stdout
                    self.assertNotIn(b"motion-library.json", data)
                    self.assertNotIn(str(Path.home()).encode(), data)
                    replies = [json.loads(line)["result"] for line in data.splitlines()][1:]
                    self.assertEqual([i for i,r in enumerate(replies) if r["isError"]], [1,2,3,4,6])
                    values = [json.loads(r["content"][0]["text"]) for r in replies]
                    self.assertEqual(values[0]["selected"], 23)
                    hit = values[5]["result"]
                    self.assertEqual(hit["state"], "contact")
                    self.assertTrue(hit["unchecked_remainder"])
                    self.assertEqual(hit["contact"]["component"], "Holder")
                    self.assertEqual(hit["contact"]["witness_mm"], [-43,-1,32])
                    self.assertEqual(values[7]["selected"], 27)
                    self.assertIsNone(values[7]["result"])
                    self.assertEqual(values[8]["fixture_bounds"], values[0]["fixture_bounds"])
                    self.assertEqual(values[8]["result"]["completed_moves"], 7)
                    self.assertEqual(values[9]["playing"], "checked motion only")
                    self.assertEqual(values[10]["selected"], 23)
                    self.assertIsNone(values[10]["result"])
                finally:
                    marker.with_suffix(".stop").touch()
                    try:
                        log = app.communicate(timeout=6)[0]
                    except subprocess.TimeoutExpired:
                        app.kill()
                        app.wait()
                        raise
                    self.assertNotIn(b"SCRIPT ERROR", log, log.decode(errors="replace")[-1600:])
                    self.assertEqual(app.returncode, 0, log.decode(errors="replace")[-1600:])
                self.assertFalse(session.exists())

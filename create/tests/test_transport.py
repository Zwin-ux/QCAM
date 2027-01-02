"""Test provider boundaries with inert local processes and generated fixtures."""

import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, call, patch
import zipfile

import project
import schema
from studio import transport


PART = {"kind": "plate", "length": 28, "width": 18, "thickness": 3, "units": "mm"}


def encoded(document):
    return json.dumps(document, ensure_ascii=False).encode("utf-8")


def codex_events(*items):
    return b"\n".join(encoded({"type": "item.completed", "item": item}) for item in items) + b"\n"


class TransportTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="qcam-transport-test-")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.home = self.root / "home"
        self.scratch = self.root / "tmp"
        self.home.mkdir(mode=0o700)
        self.scratch.mkdir(mode=0o700)
        self.base = self.home / project.FOLDER
        self.environment = {
            "HOME": str(self.home),
            "USERPROFILE": str(self.home),
            "TMPDIR": str(self.scratch),
        }
        for stub in (
            patch.dict(os.environ, self.environment, clear=True),
            patch.object(tempfile, "tempdir", str(self.scratch)),
        ):
            stub.start()
            self.addCleanup(stub.stop)

    def install_inert_path(self, name):
        path = self.home / ".local" / "bin" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("#!/bin/sh\nexit 73\n", encoding="utf-8")
        path.chmod(0o700)
        return path

    def install_fixture_manifest(self, version, name="qcam-create"):
        folder = self.home / ".codex" / "plugins" / "cache" / (name + "-local") / name / version
        engine = folder / "engine"
        engine.mkdir(parents=True)
        (folder / "plugin.json").write_bytes(encoded({"name": name, "version": version}))
        entry = engine / "desktop.py"
        entry.write_text("raise SystemExit(73)\n", encoding="utf-8")
        return entry

    def test_browser_login_only_uses_the_selected_client_and_fixed_arguments(self):
        for key in ("local", "../codex", "github", "codex", "grok"):
            with self.assertRaises(transport.Unavailable):
                transport.login_command(key, self.home)
        for key in ("codex", "grok"):
            path = self.install_inert_path(key)
            with patch.dict(os.environ, {"BROWSER": "other", "UNRELATED": "untrusted"}):
                cmd, env = transport.login_command(key, self.home)
            self.assertEqual(cmd, [str(path), "login"] + (["--oauth"] if key == "grok" else []))
            allowed = {"HOME", "LANG", "PATH"} | ({"CODEX_HOME"} if key == "codex" else set())
            self.assertEqual(set(env), allowed)
            self.assertEqual(env["HOME"], str(self.home))
            path.chmod(0o777)
            with self.assertRaises(transport.Unavailable):
                transport.login_command(key, self.home)

    def test_command_configuration_carries_prompt_outside_argv(self):
        codex = self.install_inert_path("codex")
        grok = self.install_inert_path("grok")
        self.install_fixture_manifest("0.9.9")
        selected = self.install_fixture_manifest("0.11.2")
        work = self.scratch / "work"
        work.mkdir(mode=0o700)
        user = "Make this 7 mm thick · private-marker"
        prompt = transport.request_text(user, PART)
        self.assertEqual(json.loads(prompt.splitlines()[-1]), {"request": user, "current_part": PART})

        cmd, env, stdin = transport.build_command("codex", self.home, work, prompt)
        self.assertEqual((cmd[0], cmd[-1]), (str(codex), "-"))
        self.assertIn("read-only", cmd)
        self.assertIn("--ignore-user-config", cmd)
        self.assertIn('mcp_servers.qcam-create.enabled_tools=["qcam_prd","qcam_create"]', cmd)
        self.assertIn("mcp_servers.qcam-create.args=" + json.dumps(["-IB", str(selected)]), cmd)
        self.assertNotIn(user, " ".join(cmd))
        self.assertEqual(stdin.decode("utf-8"), prompt)
        self.assertEqual(env["HOME"], str(self.home))
        self.assertEqual(env["CODEX_HOME"], str(self.home / ".codex"))
        self.assertEqual(list(work.iterdir()), [])

        cmd, env, stdin = transport.build_command("grok", self.home, work, prompt)
        request_path = Path(cmd[cmd.index("--prompt-file") + 1])
        self.assertEqual(cmd[0], str(grok))
        self.assertIn("dontAsk", cmd)
        self.assertIn("MCPTool(qcam-create__qcam_create)", cmd)
        self.assertNotIn(user, " ".join(cmd))
        self.assertEqual(request_path.parent, work)
        self.assertEqual(request_path.read_text(encoding="utf-8"), prompt)
        self.assertEqual(stdin, b"")
        self.assertNotIn("CODEX_HOME", env)
        with self.assertRaises(FileExistsError):
            transport.build_command("grok", self.home, work, prompt)
        self.assertEqual(request_path.read_text(encoding="utf-8"), prompt)

    def test_create_install_takes_precedence_over_the_beta(self):
        beta = self.install_fixture_manifest("0.1.2")
        self.assertEqual(transport.codex_plugin(self.home), beta)
        current = self.install_fixture_manifest("0.1.3", "create")
        self.assertEqual(transport.codex_plugin(self.home), current)

    def test_missing_client_and_plugin_refuse_before_any_process(self):
        with patch.object(transport.subprocess, "Popen", side_effect=AssertionError("Client starting")):
            with self.assertRaisesRegex(transport.Unavailable, "unavailable"):
                transport.call("grok", "Build P08", None)
            self.install_inert_path("codex")
            with self.assertRaisesRegex(transport.Unavailable, "Install the Create plugin in Codex"):
                transport.call("codex", "Build P08", None)
        self.assertFalse(self.base.exists())
        self.assertEqual(list(self.scratch.iterdir()), [])

    def test_client_envelopes_extract_only_usable_replies(self):
        message = "The plate is 28 mm long."
        events = codex_events(
            {"type": "agent_message", "text": "Earlier"},
            {"type": "mcp_tool_call", "text": "Tool trace"},
            {"type": "agent_message", "text": message},
        )
        self.assertEqual(transport.parse_response("codex", events), message)
        self.assertEqual(
            transport.parse_response("grok", encoded({"result": message, "is_error": False})), message
        )
        for name, data in (
            ("codex", b"bad json\n"),
            ("codex", codex_events({"type": "mcp_tool_call", "text": "Tool trace"})),
            ("codex", codex_events({"type": "agent_message", "text": True})),
            ("grok", encoded({"result": message, "is_error": True})),
            ("grok", encoded({"result": " "})),
            ("grok", b"[]"),
        ):
            with self.subTest(client=name, data=data):
                with self.assertRaises(transport.Unavailable):
                    transport.parse_response(name, data)
        self.assertEqual(
            transport.simple_text("The model has a 12 mm bore.\nMODEL flange-abcdefghijkl"),
            "The model has a 12 mm bore.",
        )
        self.assertEqual(
            transport.simple_text(
                "**Plate ready.**\n/private/location\nmail@example.com\nMODEL plate-abcdefgh\n`28 mm long.`"
            ),
            "Plate ready. 28 mm long.",
        )

    def test_result_folder_requires_one_new_real_directory(self):
        self.base.mkdir(mode=0o700)
        old = self.base / "plate-abcdefgh"
        new = self.base / "plate-hgfedcba"
        old.mkdir(mode=0o700)
        before = transport.listed(self.base)
        new.mkdir(mode=0o700)
        self.assertEqual(transport.output_path(f"Ready.\n  MODEL {new.name}  \n", self.base, before), new)
        self.assertIsNone(transport.output_path("A nominal response.", self.base, before))
        for reply in (
            f"MODEL {old.name}",
            f"MODEL {old.name}\nMODEL {new.name}",
            "MODEL plate-zzzzzzzz",
            f"I made {new.name}",
            f"MODEL {new.name}\nHere is the part.",
            f"I made {new.name}\nMODEL {new.name}",
            f"MODEL {new.name} extra",
        ):
            with self.subTest(reply=reply):
                with self.assertRaises(transport.Unavailable):
                    transport.output_path(reply, self.base, before)
        linked = self.base / "plate-ijklmnop"
        linked.symlink_to(new, target_is_directory=True)
        with self.assertRaises(transport.Unavailable):
            transport.output_path(f"MODEL {linked.name}", self.base, before)

    def test_inert_process_roundtrip_verifies_the_generated_bundle(self):
        expected = dict(schema.validate(PART), units="mm")

        def start(prov, home, work, request):
            self.assertEqual((prov, home), ("codex", self.home))
            self.assertEqual(list(work.iterdir()), [])
            folder, _ = project.generate(expected, mode="portable")
            reply = codex_events({"type": "agent_message", "text": f"Created a plate.\nMODEL {folder.name}"})
            program = "import sys; sys.stdin.buffer.read(); sys.stdout.buffer.write(" + repr(reply) + ")"
            return [sys.executable, "-IB", "-c", program], self.environment, request.encode("utf-8")

        with patch.object(transport, "build_command", side_effect=start):
            folder, reply = transport.call("codex", "Make a 28 × 18 × 3 mm plate.", None)
        self.assertEqual(reply, "Created a plate.")
        spec, report = transport.verify(folder, expected)
        self.assertEqual(spec, expected)
        self.assertEqual(report, json.loads((folder / "report.json").read_bytes()))
        self.assertTrue(report["stl"]["closed_edges"])
        with zipfile.ZipFile(folder / "part.zip") as archive:
            self.assertEqual(archive.read("parameters.json"), (folder / "parameters.json").read_bytes())
            self.assertEqual(archive.read("model.stl"), (folder / "model.stl").read_bytes())
        self.assertEqual(list(self.scratch.iterdir()), [])

    def test_parameter_mismatch_and_tampered_archive_are_refused(self):
        folder, _ = project.generate(PART, mode="portable")
        requested = dict(schema.validate(dict(PART, thickness=4)), units="mm")
        with patch.object(project, "generate", side_effect=AssertionError("Unexpected rebuild")):
            with self.assertRaisesRegex(transport.Unavailable, "dimensions differ"):
                transport.verify(folder, requested)
        expected = dict(schema.validate(PART), units="mm")
        with zipfile.ZipFile(folder / "part.zip", "a") as archive:
            archive.writestr("unverified.txt", b"changed archive")
        with self.assertRaisesRegex(transport.Unavailable, "independent checks"):
            transport.verify(folder, expected)
        self.assertEqual(list(self.scratch.iterdir()), [])

    @unittest.skipUnless(project.has_step(), "The pinned STEP kernel is unavailable")
    def test_exact_bundle_roundtrip_reopens_the_step(self):
        folder, written = project.generate(PART, mode="step")
        spec, checked = transport.verify(folder, dict(schema.validate(PART), units="mm"))
        self.assertEqual(spec, dict(schema.validate(PART), units="mm"))
        self.assertEqual(checked, written)
        self.assertEqual(checked["step"]["solids"], 1)
        with zipfile.ZipFile(folder / "part.zip") as archive:
            self.assertEqual(archive.read("model.step"), (folder / "model.step").read_bytes())
        self.assertEqual(list(self.scratch.iterdir()), [])

    def test_timeout_escalates_and_removes_disposable_work_folder(self):
        process = Mock(pid=8123)
        process.communicate.side_effect = subprocess.TimeoutExpired("inert", 1)
        process.poll.return_value = None
        process.wait.side_effect = [subprocess.TimeoutExpired("inert", 1.5), 0]
        process_context = Mock()
        process_context.__enter__ = Mock(return_value=process)
        process_context.__exit__ = Mock(return_value=False)
        with (
            patch.object(transport, "build_command", return_value=(["inert"], self.environment, b"")),
            patch.object(transport.subprocess, "Popen", return_value=process_context) as start,
            patch.object(transport.os, "killpg") as terminate,
        ):
            with self.assertRaisesRegex(transport.Unavailable, "took too long"):
                transport.call("grok", "Build P08", None)
        self.assertEqual(terminate.call_args_list, [call(8123, signal.SIGTERM), call(8123, signal.SIGKILL)])
        self.assertEqual(process.wait.call_args_list, [call(timeout=1.5), call()])
        self.assertTrue(start.call_args.kwargs["start_new_session"])
        self.assertEqual(list(self.scratch.iterdir()), [])
        self.assertFalse(self.base.exists())

    def test_cancelled_caller_signals_the_inert_child_group(self):
        process = Mock(pid=8124)
        process.poll.return_value = None
        process.communicate.side_effect = SystemExit(130)
        process_context = Mock()
        process_context.__enter__ = Mock(return_value=process)
        process_context.__exit__ = Mock(return_value=False)
        with (
            patch.object(transport, "build_command", return_value=(["inert"], self.environment, b"")),
            patch.object(transport.subprocess, "Popen", return_value=process_context),
            patch.object(transport.os, "killpg") as terminate,
        ):
            with self.assertRaises(SystemExit) as cancelled:
                transport.call("codex", "Build P08", None)
        self.assertEqual(cancelled.exception.code, 130)
        terminate.assert_called_once_with(8124, signal.SIGTERM)
        process.wait.assert_called_once_with(timeout=1.5)
        self.assertEqual(list(self.scratch.iterdir()), [])
        self.assertFalse(self.base.exists())


if __name__ == "__main__":
    unittest.main()

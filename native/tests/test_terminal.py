"""Exercise Terminal transport using temporary files and a mocked launcher."""
from functools import wraps
import math
import os
from pathlib import Path
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from qcam_native import terminal


COMMANDS = {
    ("codex", "login"): "codex login",
    ("claude", "login"): "claude auth login",
    ("codex", "open"): "codex",
    ("claude", "open"): "claude",
}
FILENAMES = {f"{client}-{intent}.command" for client, intent in COMMANDS}
OPEN_TERMINAL = ["/usr/bin/open", "-a", "/System/Applications/Utilities/Terminal.app"]


class TerminalTests(unittest.TestCase):
    def setUp(self):
        scratch = self.enterContext(TemporaryDirectory())
        self.root = Path(scratch).resolve()
        self.home = self.root / "Synthetic home $notes & spaces"
        self.cwd = self.root / "Unrelated work (copy)"
        self.home.mkdir()
        self.cwd.mkdir()
        self.path_bin = self.root / "Inherited PATH bin"
        self.path_bin.mkdir()
        self.system_bins = {
            Path("/opt/homebrew/bin"): self.root / "Temporary Homebrew bin",
            Path("/usr/local/bin"): self.root / "Temporary usr local bin",
        }
        for directory in self.system_bins.values():
            directory.mkdir()
        self.enterContext(patch.dict(os.environ, {"HOME": str(self.home),
                                                 "PATH": str(self.path_bin)}, clear=True))
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(self.cwd)

        # Only the two system CLI locations are redirected. Bundle validation
        # and the synthetic home use real files inside the temporary directory.
        for operation in ("stat", "lstat", "access"):
            self.enterContext(patch.object(os, operation, self.redirect(getattr(os, operation))))
        self.launch = self.enterContext(
            patch("subprocess.run", return_value=subprocess.CompletedProcess([], 0))
        )
        self.enterContext(
            patch("subprocess.Popen", side_effect=AssertionError("Unexpected launch"))
        )
        self.enterContext(patch("os.system", side_effect=AssertionError("Unexpected shell")))

        self.resources = self.root / "QCAM N51 'copy' & $draft.app/Contents/Resources"
        self.module_file = self.resources / "App/qcam_native/terminal.py"
        self.module_file.parent.mkdir(parents=True)
        self.module_file.touch()
        self.launchers = self.resources / "Terminal"
        self.enterContext(patch.object(terminal, "__file__", str(self.module_file)))

    def redirect(self, operation):
        @wraps(operation)
        def redirected(path, *args, **kwargs):
            if not isinstance(path, int):
                candidate = Path(os.fsdecode(path))
                for actual, fake in self.system_bins.items():
                    if candidate.is_relative_to(actual):
                        path = fake / candidate.relative_to(actual)
                        break
            return operation(path, *args, **kwargs)
        return redirected

    @staticmethod
    def stub(path, mode=0o700):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
        path.chmod(mode)
        return path

    def installed(self):
        terminal.install(self.resources)
        self.stub(self.home / ".local/bin/codex")
        self.stub(self.home / ".local/bin/claude")

    def script_bytes(self, directory):
        self.assertTrue(stat.S_ISDIR(directory.lstat().st_mode))
        self.assertEqual({file.name for file in directory.iterdir()}, FILENAMES)
        scripts = {}
        for file in directory.iterdir():
            metadata = file.lstat()
            self.assertTrue(stat.S_ISREG(metadata.st_mode), file.name)
            self.assertEqual(stat.S_IMODE(metadata.st_mode), 0o700, file.name)
            scripts[file.name] = file.read_bytes()
            self.assertTrue(scripts[file.name], file.name)
            self.assertNotIn(os.fsencode(self.root), scripts[file.name])
        return scripts

    def assert_rejected(self, client="codex", intent="open", platform="cocoa"):
        self.assertIs(terminal.request(client, intent, platform), False)
        self.launch.assert_not_called()

    def test_exact_command_previews(self):
        self.assertEqual(terminal.COMMANDS, COMMANDS)

    def test_discovery_uses_only_the_three_fixed_bin_locations_in_order(self):
        for client in ("codex", "claude"):
            with self.subTest(client=client):
                self.stub(self.path_bin / client)
                self.stub(self.cwd / client)
                self.assertIsNone(terminal.executable(client))

                local = self.stub(self.home / ".local/bin" / client, mode=0o600)
                homebrew = Path("/opt/homebrew/bin")
                usr_local = Path("/usr/local/bin")
                brew_executable = self.stub(self.system_bins[homebrew] / client)
                self.stub(self.system_bins[usr_local] / client)
                self.assertEqual(terminal.executable(client), homebrew / client)
                local.chmod(0o700)
                self.assertEqual(terminal.executable(client), local)
                local.unlink()
                brew_executable.unlink()
                self.assertEqual(terminal.executable(client), usr_local / client)

        self.stub(self.home / ".local/bin/other")
        self.assertIsNone(terminal.executable("other"))
        self.assertIsNone(terminal.executable("../codex"))

    def test_install_creates_only_four_deterministic_executables(self):
        other = self.root / "Second build.app/Contents/Resources"
        other.mkdir(parents=True)
        other_home = self.root / "Another synthetic home"
        other_home.mkdir()
        before = set(self.root.rglob("*"))
        terminal.install(self.resources)
        scripts = self.script_bytes(self.launchers)
        self.assertEqual(set(self.root.rglob("*")) - before,
                         {self.launchers} | {self.launchers / name for name in FILENAMES})

        with patch.dict(os.environ, {"HOME": str(other_home)}):
            terminal.install(other)
        self.assertEqual(scripts, self.script_bytes(other / "Terminal"))

    def test_install_leaves_an_existing_directory_and_its_contents_alone(self):
        self.launchers.mkdir()
        existing = self.launchers / "codex-open.command"
        existing.write_bytes(b"existing fixture")
        with self.assertRaises((OSError, ValueError)):
            terminal.install(self.resources)
        self.assertEqual(list(self.launchers.iterdir()), [existing])
        self.assertEqual(existing.read_bytes(), b"existing fixture")

    def test_each_request_launches_only_its_absolute_bundle_script(self):
        self.installed()
        before = self.script_bytes(self.launchers)
        for client, intent in COMMANDS:
            with self.subTest(client=client, intent=intent):
                filename = f"{client}-{intent}.command"
                decoy = self.cwd / filename
                decoy.write_bytes(b"cwd fixture")
                self.stub(self.path_bin / client)
                self.assertIs(terminal.request(client, intent, "cocoa"), True)
                self.launch.assert_called_once()
                argv, = self.launch.call_args.args
                self.assertIsInstance(argv, (list, tuple))
                self.assertEqual(list(map(os.fspath, argv)), OPEN_TERMINAL + [
                    str(self.launchers / filename),
                ])
                options = self.launch.call_args.kwargs
                self.assertFalse(options.get("shell", False))
                timeout = options.get("timeout", math.inf)
                self.assertTrue(math.isfinite(timeout) and timeout > 0)
                self.assertEqual(decoy.read_bytes(), b"cwd fixture")
                self.assertEqual(Path.cwd(), self.cwd)
                self.launch.reset_mock()
        self.assertEqual(self.script_bytes(self.launchers), before)

    def test_unknown_intents_clients_and_non_cocoa_platforms_are_rejected(self):
        self.installed()
        for client, intent, platform in (
            ("other", "open", "cocoa"),
            ("codex", "help", "cocoa"),
            ("codex; echo x", "login", "cocoa"),
            ("claude", "../open", "cocoa"),
            ("claude", "open", "offscreen"),
            ("codex", "login", "xcb"),
        ):
            with self.subTest(client=client, intent=intent, platform=platform):
                self.assert_rejected(client, intent, platform)

    def test_path_only_cli_does_not_enable_a_request(self):
        terminal.install(self.resources)
        self.stub(self.path_bin / "codex")
        self.stub(self.cwd / "codex")
        self.assert_rejected()

    def test_unbundled_module_does_not_launch_even_with_generated_scripts(self):
        self.installed()
        outside = self.root / "Source/Contents/Resources"
        module = outside / "App/qcam_native/terminal.py"
        module.parent.mkdir(parents=True)
        module.touch()
        terminal.install(outside)
        with patch.object(terminal, "__file__", str(module)):
            self.assert_rejected()

    def test_changed_or_unsafe_script_does_not_launch(self):
        self.installed()
        script = self.launchers / "codex-open.command"
        original = script.read_bytes()
        self.assertTrue(original.startswith(b"#!"))
        changed = b"!" + original[1:]
        script.write_bytes(changed)
        self.assert_rejected()
        self.assertEqual(script.read_bytes(), changed)

        script.write_bytes(original)
        for mode in (0o600, 0o722):
            with self.subTest(mode=oct(mode)):
                script.chmod(mode)
                self.assert_rejected()
                self.assertEqual(stat.S_IMODE(script.stat().st_mode), mode)

        script.unlink()
        self.assert_rejected()
        script.mkdir()
        self.assert_rejected()
        script.rmdir()

        outside = self.root / "Unbundled duplicate.command"
        outside.write_bytes(original)
        outside.chmod(0o700)
        script.symlink_to(outside)
        self.assert_rejected()
        script.unlink()
        os.link(outside, script)
        self.assert_rejected()
        self.assertEqual(outside.read_bytes(), original)

    def test_unsafe_launcher_directory_does_not_launch(self):
        self.installed()
        before = self.script_bytes(self.launchers)
        original_mode = stat.S_IMODE(self.launchers.stat().st_mode)
        self.launchers.chmod(original_mode | 0o022)
        self.assert_rejected()
        self.launchers.chmod(original_mode)
        outside = self.root / "Moved launchers"
        self.launchers.rename(outside)
        self.launchers.symlink_to(outside, target_is_directory=True)
        self.assert_rejected()
        self.assertEqual(self.script_bytes(outside), before)

    def test_launch_failures_return_false_without_retries(self):
        self.installed()
        before = self.script_bytes(self.launchers)

        def nonzero(argv, **options):
            if options.get("check"):
                raise subprocess.CalledProcessError(1, argv)
            return subprocess.CompletedProcess(argv, 1)

        for failure in (nonzero, PermissionError("fixture"),
                        subprocess.TimeoutExpired(OPEN_TERMINAL, 1)):
            with self.subTest(failure=failure):
                self.launch.side_effect = failure
                self.assertIs(terminal.request("claude", "login", "cocoa"), False)
                self.launch.assert_called_once()
                self.launch.reset_mock()
        self.assertEqual(self.script_bytes(self.launchers), before)


if __name__ == "__main__":
    unittest.main(verbosity=2)

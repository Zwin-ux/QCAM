"""Test launch and bundle mode selection without Qt, a compiler or a real environment."""

from contextlib import ExitStack
import os
from pathlib import Path
import plistlib
import runpy
import sysconfig
import stat
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from studio import launch
from tools import desktop_macos, install_macos


class BundleTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.home = Path(scratch.name).resolve()
        self.runtime = self.home / "Custom Build" / ".venv"
        self.python = self.runtime / "bin/python"
        self.python.parent.mkdir(parents=True)
        self.python.write_bytes(b"test executable")
        self.python.chmod(0o700)
        self.config = self.runtime / "pyvenv.cfg"
        self.config.write_text("include-system-site-packages = false\n")
        self.packages = self.runtime / "lib/python3.12/site-packages"
        self.packages.mkdir(parents=True)

    def test_mac_without_graphics_device_uses_software_for_both_views(self):
        with patch.object(sys, "platform", "darwin"), patch.object(launch, "HERE", self.home):
            for name in ("Display", "Assembly"):
                binary = self.home / name
                binary.touch(mode=0o700)
                with patch.dict(os.environ, CREATE_NO_METAL="1"):
                    self.assertIsNone(launch.safe_renderer(name))
                with patch.dict(os.environ, CREATE_NO_METAL="0"):
                    self.assertEqual(launch.safe_renderer(name), binary)

    def test_packaged_diagnostic_never_enters_finder_when_argv_is_empty(self):
        studio = self.home / "Contents/Resources/project/studio"
        with (
            patch.object(launch, "HERE", studio),
            patch.object(sys, "argv", ["launch.py"]),
            patch.dict(os.environ, CREATE_BUNDLE_ENTRY="single-smoke", QT_QPA_PLATFORM="offscreen"),
            patch.object(launch, "runtime_worker") as worker,
            patch.object(launch, "single_runtime_python") as check,
            patch.object(launch, "smoke") as smoke,
        ):
            launch.main()
            smoke.assert_called_once_with()
            check.assert_called_once_with()
            worker.assert_not_called()
            self.assertNotIn("CREATE_BUNDLE_ENTRY", os.environ)
            with self.assertRaisesRegex(SystemExit, "Missing"):
                launch.main()
            os.environ["CREATE_BUNDLE_ENTRY"] = "other"
            with self.assertRaisesRegex(SystemExit, "Unexpected"):
                launch.main()
            for kind in ("legacy", "single"):
                os.environ["CREATE_BUNDLE_ENTRY"] = kind + "-window"
                self.assertEqual(launch._entry([]), (kind == "single", False))

    def test_opted_in_smoke_must_check_the_same_venv_as_finder(self):
        with (
            patch.object(sys, "argv", ["launch.py", "--single-runtime", "--smoke"]),
            patch.object(launch, "smoke") as smoke,
            patch.object(launch, "single_runtime_python", side_effect=ValueError("bad venv")) as check,
        ):
            with self.assertRaisesRegex(SystemExit, "bad venv"):
                launch.main()
            check.assert_called_once_with()
            smoke.assert_not_called()
            check.side_effect = None
            launch.main()
            self.assertEqual(check.call_count, 2)
            smoke.assert_called_once_with()
            sys.argv = ["launch.py", "--smoke"]
            launch.main()
            self.assertEqual(smoke.call_count, 2)
            self.assertEqual(check.call_count, 2)
            for invalid in (["--smoke", "--single-runtime"], ["--single-runtime"] * 2, ["--unknown"]):
                sys.argv = ["launch.py", *invalid]
                with self.assertRaisesRegex(SystemExit, "Unexpected launch"):
                    launch.main()
            self.assertEqual(smoke.call_count, 2)

    def test_runtime_pins_match_desktop_requirements(self):
        requirements = Path(__file__).resolve().parents[1] / "requirements-desktop.txt"
        declared = dict(line.split("==") for line in requirements.read_text().splitlines() if line)
        self.assertEqual(launch._DESKTOP_PINS, declared)

    def test_install_requires_matching_create_and_mill_pins_and_shared_library(self):
        for relative in install_macos.INSTALL_INPUTS:
            file = self.home / relative
            file.parent.mkdir(parents=True, exist_ok=True)
            file.touch()
        requirements = self.home / "create/requirements-desktop.txt"
        mill_pins = launch._DESKTOP_PINS.copy()
        library = runpy.run_path(str(install_macos.ROOT / "native/macos/build.py"))["python_library"]
        mill = {"verify": lambda: None, "pins": lambda: mill_pins, "python_library": library}
        config = {"LIBDIR": str(self.home), "LDLIBRARY": "libpython.dylib"}
        with (
            patch.object(install_macos, "ROOT", self.home),
            patch.object(install_macos.runpy, "run_path", return_value=mill),
            patch.object(sysconfig, "get_config_var", side_effect=config.get),
        ):
            with self.assertRaisesRegex(ValueError, "pinned"):
                install_macos.check_inputs()
            requirements.write_text("".join(f"{name}=={version}\n" for name, version in mill_pins.items()))
            with self.assertRaisesRegex(ValueError, "shared library"):
                install_macos.check_inputs()
            (self.home / config["LDLIBRARY"]).touch()
            install_macos.check_inputs()
            config.update(LDLIBRARY="Python.framework/Versions/3.12/Python", PYTHONFRAMEWORK="Python")
            with patch.object(sys, "base_prefix", str(self.home)):
                with self.assertRaisesRegex(ValueError, "shared library"):
                    install_macos.check_inputs()
                (self.home / "Python").touch()
                self.assertEqual(library(), self.home / "Python")
                install_macos.check_inputs()
                config.update(LDLIBRARY="libpython.a", PYTHONFRAMEWORK="")
                (self.home / "libpython.a").touch()
                with self.assertRaisesRegex(ValueError, "shared library"):
                    install_macos.check_inputs()
            mill_pins["shiboken6"] = "0.0"
            with self.assertRaisesRegex(ValueError, "pinned"):
                install_macos.check_inputs()

    def test_new_binding_is_home_relative_and_uses_both_existing_trust_checks(self):
        # The fixtures reside under the OS temporary directory. Mock chain
        # validation here and exercise the real ownership rules separately.
        with (
            patch.object(sys, "executable", str(self.python)),
            patch.object(desktop_macos, "_trusted_chain", return_value=True) as trust,
            patch.object(launch, "single_runtime_python", return_value=str(self.python)) as pins,
        ):
            binding = desktop_macos._single_runtime(self.home)
        self.assertEqual(binding, {"Mode": "single-venv-1", "Venv": "Custom Build/.venv"})
        self.assertEqual([args.args[0] for args in trust.call_args_list], [self.python, self.config])
        self.assertTrue(all(args.args[2] == self.runtime for args in trust.call_args_list))
        pins.assert_called_once_with()

    def test_new_binding_refuses_untrusted_and_outside_environment(self):
        with patch.object(sys, "executable", str(self.python)):
            with patch.object(desktop_macos, "_trusted_chain", return_value=False):
                with self.assertRaisesRegex(ValueError, "trusted"):
                    desktop_macos._single_runtime(self.home)
            with self.assertRaisesRegex(ValueError, "canonical account home"):
                desktop_macos._single_runtime(self.home / "different")
            with patch.object(desktop_macos.os, "getuid", return_value=-1):
                with self.assertRaisesRegex(ValueError, "user-owned"):
                    desktop_macos._single_runtime(self.home)
            outside = self.home / "outside"
            outside.write_bytes(b"test executable")
            outside.chmod(0o700)
            self.python.unlink()
            self.python.symlink_to(outside)
            with self.assertRaisesRegex(ValueError, "trusted"):
                desktop_macos._single_runtime(self.home)

    def test_missing_account_never_trusts_home_from_environment(self):
        with (
            patch.object(desktop_macos.pwd, "getpwuid", side_effect=KeyError(501)),
            patch.dict(os.environ, {"HOME": str(self.home)}),
            patch.object(desktop_macos, "_single_runtime") as bind,
        ):
            for single in (False, True):
                with self.assertRaisesRegex(ValueError, "verify your account home"):
                    desktop_macos.check_runtime(single)
            bind.assert_not_called()

    def test_legacy_binding_does_not_require_the_single_runtime_dependencies(self):
        root = self.home / desktop_macos.RUNTIME
        python = root / ".venv/bin/python"
        python.parent.mkdir(parents=True)
        python.touch()
        python.chmod(0o700)
        with (
            patch.object(sys, "executable", str(python)),
            patch.object(desktop_macos.pwd, "getpwuid", return_value=SimpleNamespace(pw_dir=str(self.home))),
            patch.object(desktop_macos, "_trusted_chain", return_value=True),
            patch.object(desktop_macos, "version", return_value=desktop_macos.QT_VERSION) as qt_version,
            patch.object(launch, "single_runtime_python", side_effect=AssertionError("Selected new mode")),
        ):
            self.assertIsNone(desktop_macos.check_runtime())
        qt_version.assert_called_once_with("PySide6-Essentials")

    def test_trust_chain_requires_owners_modes_and_contained_symlinks(self):
        root = Path("/safe/home/runtime")
        binary = root / "bin/python"
        target = root / "bin/python3.12"
        owner = os.getuid()
        metadata = {
            path: SimpleNamespace(st_uid=owner, st_mode=stat.S_IFDIR | 0o755) for path in binary.parents
        }
        metadata[target] = SimpleNamespace(st_uid=owner, st_mode=stat.S_IFREG | 0o755)
        metadata[binary] = SimpleNamespace(st_uid=owner, st_mode=stat.S_IFLNK | 0o777)
        with (
            patch.object(Path, "lstat", lambda path: metadata[path]),
            patch.object(os, "readlink", return_value="python3.12") as readlink,
        ):
            self.assertTrue(desktop_macos._trusted_chain(binary, stat.S_ISREG, root))
            readlink.return_value = "../bin/python3.12"
            self.assertFalse(desktop_macos._trusted_chain(binary, stat.S_ISREG, root))
            readlink.return_value = "/safe/home/outside/python"
            self.assertFalse(desktop_macos._trusted_chain(binary, stat.S_ISREG, root))
            readlink.return_value = "python3.12"
            metadata[root.parent].st_mode = stat.S_IFDIR | 0o775
            self.assertFalse(desktop_macos._trusted_chain(binary, stat.S_ISREG, root))
            metadata[root.parent].st_mode = stat.S_IFDIR | 0o755
            metadata[root.parent].st_uid = owner + 1
            self.assertFalse(desktop_macos._trusted_chain(binary, stat.S_ISREG, root))

    def test_assemble_records_binding_and_builds_metal_without_gallery_only_for_new_mode(self):
        repository = self.home / "source"
        for file in ("studio/Display.swift", "tools/desktop_main.swift", "studio/Assembly.swift"):
            path = repository / file
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        binding = {"Mode": "single-venv-1", "Venv": "Custom Build/.venv"}
        for single in (False, True):
            target = self.home / f"Mode{single}.app"
            with (
                patch.object(sys, "platform", "darwin"),
                patch.object(sys, "path", list(sys.path)),
                patch.object(desktop_macos, "ROOT", repository),
                patch.object(desktop_macos, "INVENTORY", ()),
                patch.object(desktop_macos, "check_runtime", return_value=binding if single else None),
                patch.object(desktop_macos, "_icon"),
                patch.object(desktop_macos, "_native") as native,
                patch.object(desktop_macos, "_rename_new", os.rename),
            ):
                desktop_macos.assemble(target, single_runtime=single)
            metadata = plistlib.loads((target / "Contents/Info.plist").read_bytes())
            self.assertEqual(metadata.get(desktop_macos.RUNTIME_KEY), binding if single else None)
            self.assertNotIn(str(self.home).encode(), (target / "Contents/Info.plist").read_bytes())
            compiled = [
                Path(call.args[-1]).name for call in native.call_args_list if call.args[0] == "swiftc"
            ]
            types = ["Display", "Create", "Assembly"] if single else ["Display", "Create"]
            self.assertEqual(compiled, types)

    def mock_single_venv(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.object(sys, "executable", str(self.python)))
        stack.enter_context(patch.object(sys, "prefix", str(self.runtime)))
        stack.enter_context(patch.object(sys, "base_prefix", str(self.home / "base")))
        stack.enter_context(patch.object(sys, "version_info", (3, 12, 16)))
        versions = {"cadquery-ocp": "7.7.2", "PySide6-Essentials": "6.12.1", "shiboken6": "6.12.1"}

        def metadata(name):
            return SimpleNamespace(version=versions[name], locate_file=lambda *_: self.packages)

        installed = stack.enter_context(patch.object(launch, "distribution", side_effect=metadata))
        return versions, installed

    def test_worker_prefers_the_declared_venv_only_in_single_runtime_mode(self):
        _, installed = self.mock_single_venv()
        with patch("desktop.local_python", return_value="/legacy/bin/python") as legacy:
            self.assertEqual(launch.runtime_worker(True), str(self.python))
            legacy.assert_not_called()
            self.assertEqual(launch.runtime_worker(False), "/legacy/bin/python")
            legacy.return_value = None
            self.assertEqual(launch.runtime_worker(False), str(self.python))
        self.assertEqual(
            {call.args[0] for call in installed.call_args_list},
            {"cadquery-ocp", "PySide6-Essentials", "shiboken6"},
        )

    def test_worker_refuses_wrong_pin_global_distribution_or_open_site_packages(self):
        versions, installed = self.mock_single_venv()
        versions["cadquery-ocp"] = "0.0"
        with self.assertRaisesRegex(ValueError, "cadquery-ocp 7.7.2"):
            launch.runtime_worker(True)
        outside = self.home / "system-site"
        outside.mkdir()
        installed.side_effect = None
        installed.return_value = SimpleNamespace(version="7.7.2", locate_file=lambda path: outside)
        with self.assertRaisesRegex(ValueError, "inside"):
            launch.runtime_worker(True)
        self.config.write_text("include-system-site-packages = false\ninclude-system-site-packages = true\n")
        with self.assertRaisesRegex(ValueError, "own pinned packages"):
            launch.runtime_worker(True)
        with patch.object(sys, "version_info", (3, 11)):
            with self.assertRaisesRegex(ValueError, "3.12"):
                launch.runtime_worker(True)


class InstallerTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.home = Path(stack.enter_context(TemporaryDirectory())).resolve()
        self.target = self.home / "Applications" / "Create"
        stack.enter_context(patch.object(Path, "home", return_value=self.home))
        stack.enter_context(patch.object(sys, "platform", "darwin"))
        stack.enter_context(patch.object(sys, "version_info", (3, 12)))
        stack.enter_context(patch.object(sys, "path", sys.path.copy()))
        stack.enter_context(patch.dict(sys.modules, desktop_macos=desktop_macos))
        self.account = stack.enter_context(
            patch.object(desktop_macos.pwd, "getpwuid", return_value=SimpleNamespace(pw_dir=str(self.home)))
        )
        self.inputs = stack.enter_context(patch.object(install_macos, "check_inputs"))
        self.binding = stack.enter_context(patch.object(desktop_macos, "_single_runtime"))
        self.run_tool = stack.enter_context(patch.object(install_macos, "run"))
        self.promote = stack.enter_context(patch.object(desktop_macos, "_rename_new"))

    def test_missing_account_stops_before_creating_folders_or_downloading(self):
        self.account.side_effect = KeyError(os.getuid())
        for check in (False, True):
            with patch.object(sys, "prefix", sys.base_prefix), self.assertRaisesRegex(ValueError, "account"):
                install_macos.install(self.target, check_only=check)
        self.run_tool.assert_not_called()
        self.inputs.assert_not_called()
        self.assertEqual(list(self.home.iterdir()), [])

    def test_unrelated_home_cannot_redirect_installs(self):
        account = self.home / "account"
        account.mkdir()
        self.account.return_value = SimpleNamespace(pw_dir=str(account))
        with self.assertRaisesRegex(ValueError, "signed-in"):
            install_macos.install(self.target)
        self.run_tool.assert_not_called()
        self.assertEqual(list(self.home.iterdir()), [account])

    def test_linked_support_or_shared_destination_stops_before_compilation(self):
        library = self.home / "Library"
        library.symlink_to(self.home, target_is_directory=True)
        with patch.object(sys, "prefix", sys.base_prefix), self.assertRaisesRegex(ValueError, "unlinked"):
            install_macos.install(self.target, check_only=True)
        self.target.parent.mkdir()
        self.target.parent.chmod(0o770)
        with self.assertRaisesRegex(ValueError, "private"):
            install_macos.install(self.target)
        self.run_tool.assert_not_called()
        self.assertFalse(self.target.exists())

    def test_check_only_verifies_inputs_and_runtime_without_installing(self):
        for prefix in (sys.base_prefix, str(self.home / "environment")):
            with patch.object(sys, "prefix", prefix):
                install_macos.install(self.target, check_only=True)
            self.assertEqual(list(self.home.iterdir()), [])
            self.assertEqual(
                [entry.args for entry in self.run_tool.call_args_list],
                [("/usr/bin/xcrun", "--find", tool) for tool in ("swiftc", "clang")],
            )
            self.run_tool.reset_mock()
        self.assertEqual(self.inputs.call_count, 2)
        self.binding.assert_called_once_with(self.home)
        self.promote.assert_not_called()

    def test_failed_source_or_runtime_check_stops_before_staging(self):
        self.inputs.side_effect = ValueError("missing source")
        with patch.object(sys, "prefix", sys.base_prefix), self.assertRaisesRegex(ValueError, "missing"):
            install_macos.install(self.target)
        self.inputs.side_effect = None
        self.binding.side_effect = ValueError("untrusted runtime")
        with (
            patch.object(sys, "prefix", str(self.home / "env")),
            self.assertRaisesRegex(ValueError, "runtime"),
        ):
            install_macos.install(self.target)
        self.run_tool.assert_not_called()
        self.assertEqual(list(self.home.iterdir()), [])

    def test_existing_or_linked_destination_stops_before_compilation(self):
        self.target.mkdir(parents=True)
        previous = self.target / "Create.app"
        previous.write_bytes(b"previous")
        alias = self.home / "alias"
        alias.symlink_to(self.target, target_is_directory=True)
        for dest in (self.target, alias / "new", self.home.parent / "other"):
            with self.assertRaises(ValueError):
                install_macos.install(dest)
        self.run_tool.assert_not_called()
        self.promote.assert_not_called()
        self.assertEqual(previous.read_bytes(), b"previous")

    def test_second_build_failure_removes_only_new_environment_and_staging(self):
        support = self.home / "Library" / "Application Support" / "Create"
        old = support / "runtime-previous"
        old.mkdir(parents=True)

        def simulate(*args):
            if "--single-runtime" in args:
                args[-2].mkdir()
            if "--app-only" in args:
                raise OSError("Mill unavailable")

        self.run_tool.side_effect = simulate
        with patch.object(sys, "prefix", sys.base_prefix), self.assertRaisesRegex(OSError, "Mill"):
            install_macos.install(self.target)
        self.promote.assert_not_called()
        self.assertEqual(list(support.iterdir()), [old])
        self.assertEqual(list(self.target.parent.iterdir()), [])

    def mock_build(self, *args):
        if "--single-runtime" in args or "--app-only" in args:
            app = args[-2] if "--single-runtime" in args else args[-1]
            (app / "Contents").mkdir(parents=True)
            (app / "Contents/Info.plist").write_bytes(
                plistlib.dumps(
                    {"CFBundleShortVersionString": install_macos.provenance(desktop_macos)["create_version"]}
                )
            )

    def test_verify_install_matches_both_bundles_and_rejects_a_changed_file(self):
        self.run_tool.side_effect = self.mock_build
        self.promote.side_effect = os.rename
        with patch.object(sys, "prefix", str(self.home / "environment")):
            install_macos.install(self.target)
        install_macos.verify_install(self.target)
        for name in install_macos.BUNDLES:
            extra = self.target / name / "extra"
            extra.write_bytes(b"unexpected")
            with self.assertRaisesRegex(ValueError, "mismatch"):
                install_macos.verify_install(self.target)
            extra.unlink()
        (self.target / install_macos.RECEIPT).unlink()
        with self.assertRaisesRegex(ValueError, "No regular"):
            install_macos.verify_install(self.target)

    def test_existing_venv_and_both_checks_precede_publication(self):
        self.run_tool.side_effect = self.mock_build
        with patch.object(sys, "prefix", str(self.home / "environment")):
            install_macos.install(self.target)
        self.binding.assert_called_once_with(self.home)
        calls = [entry.args for entry in self.run_tool.call_args_list]
        self.assertFalse(any("pip" in call for call in calls))
        stage, final = self.promote.call_args.args
        self.assertEqual(final, self.target)
        self.assertEqual(stage.parent, final.parent)
        for call, name in zip(calls[-2:], ("Create.app", "Create Mill.app")):
            self.assertEqual(call, ("/usr/bin/codesign", "--verify", "--deep", "--strict", stage / name))


if __name__ == "__main__":
    unittest.main()

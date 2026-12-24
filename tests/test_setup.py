"""Exercise installation recovery without network access or user environments."""
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import setup_geometry as setup


class SetupTests(unittest.TestCase):
    def test_check_without_install(self):
        with patch.object(setup, "works", return_value=False), patch.object(subprocess, "run") as run:
            with self.assertRaisesRegex(SystemExit, "without --check"):
                setup.ensure(setup.PACKAGE, check_only=True)
            run.assert_not_called()

    def test_retry_after_failed_download(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            (home / "pyvenv.cfg").touch()
            python = home / "python"
            python.touch()
            with patch.object(setup, "HOME", home), patch.object(setup, "PYTHON", python), \
                    patch.object(setup, "works", side_effect=[False, True]), \
                    patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0)) as run:
                setup.install_geometry()
                command = run.call_args.args[0]
                self.assertIn(setup.PACKAGE, command)
                self.assertIn("--only-binary=:all:", command)
                self.assertIn("--no-deps", command)

    def test_unrecognized_directory_is_not_repaired(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(setup, "HOME", Path(directory)), \
                patch.object(setup, "works", return_value=False), patch.object(subprocess, "run") as run:
            with self.assertRaisesRegex(SystemExit, "No packages changed"):
                setup.ensure(setup.PACKAGE)
            run.assert_not_called()

    def test_installed_reader_does_not_need_pip(self):
        with patch.object(setup, "works", return_value=True), patch.object(subprocess, "run") as run:
            setup.ensure(setup.PACKAGE)
            run.assert_not_called()

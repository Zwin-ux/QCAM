#!/usr/bin/env python3
"""Run engine and chat tests under a temporary home. Does not start an installed client."""

from pathlib import Path
import os
import sys
import tempfile
import unittest


def main():
    root = Path(__file__).resolve().parents[1]
    sys.path[:0] = [str(root), str(root / "engine")]
    old = Path.cwd()
    os.umask(0o077)
    with tempfile.TemporaryDirectory(prefix="qcam-suite-") as home:
        os.environ.update(HOME=home, USERPROFILE=home)
        os.chdir(home)
        try:
            suite = unittest.defaultTestLoader.discover(str(root / "tests"))
            result = unittest.TextTestRunner().run(suite)
            if any(Path(home).iterdir()):
                raise SystemExit("A test left data behind in the isolated profile.")
            return int(not result.wasSuccessful())
        finally:
            os.chdir(old)


if __name__ == "__main__":
    sys.exit(main())

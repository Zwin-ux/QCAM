#!/usr/bin/env python3
"""Local plugin entry point. Uses Create's optional, private OCP environment on macOS."""

import os
from pathlib import Path
import stat
import sys


def local_python():
    if sys.platform != "darwin" or not hasattr(os, "getuid"):
        return None
    directory = Path.home()
    try:
        for name in (".qcam", "ocp-7.7.2", "bin"):
            directory /= name
            info = directory.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
                return None
        candidate = directory / "python"
        destination = candidate.resolve(strict=True)
        details = destination.stat()
        if (
            not stat.S_ISREG(details.st_mode)
            or details.st_uid not in (0, os.getuid())
            or details.st_mode & 0o022
            or not os.access(candidate, os.X_OK)
        ):
            return None
        return str(candidate)
    except (OSError, RuntimeError):
        return None


if __name__ == "__main__":
    binary = local_python() or sys.executable
    server = str(Path(__file__).resolve().with_name("server.py"))
    env = {k: os.environ[k] for k in ("HOME", "LANG", "TMPDIR", "SYSTEMROOT") if k in os.environ}
    env["PATH"] = os.defpath
    os.execve(binary, [binary, "-IB", server], env)

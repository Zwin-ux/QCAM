"""Install Create and Create Mill together in a fresh private Mac folder."""

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def run(*args):
    subprocess.run(args, check=True, stdin=subprocess.DEVNULL)


def install(target):
    if sys.platform != "darwin" or sys.version_info[:2] != (3, 12):
        raise ValueError("Use Python 3.12 on macOS.")
    home = Path.home().resolve(strict=True)
    target = target.expanduser().absolute()
    if os.path.lexists(target):
        raise ValueError("This destination already exists. Keep it or choose a new folder.")
    if (
        home not in target.parents
        or ROOT in target.parents
        or target != target.resolve()
        or ".." in target.parts
    ):
        raise ValueError("Choose an unlinked folder inside your home and outside the source.")
    for tool in ("swiftc", "clang"):
        run("/usr/bin/xcrun", "--find", tool)
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if target.parent.stat().st_uid != os.getuid() or target.parent.stat().st_mode & 0o022:
        raise ValueError("Choose a private installation folder.")
    sys.path.insert(0, str(HERE))
    import desktop_macos

    runtime = None
    published = False
    try:
        python = Path(sys.executable)
        if sys.prefix == sys.base_prefix:
            print("Preparing an isolated Python environment for Create…", flush=True)
            support = home / "Library" / "Application Support" / "Create"
            if support != support.resolve():
                raise ValueError("Choose an unlinked Application Support folder.")
            support.mkdir(parents=True, mode=0o700, exist_ok=True)
            if support.stat().st_uid != os.getuid() or support.stat().st_mode & 0o022:
                raise ValueError("Create needs a private Application Support folder.")
            runtime = Path(tempfile.mkdtemp(prefix="runtime-", dir=support))
            run(python, "-IB", "-m", "venv", "--copies", runtime)
            python = runtime / "bin" / "python"
            run(
                python,
                "-IB",
                "-m",
                "pip",
                "--isolated",
                "install",
                "--only-binary=:all:",
                "--no-cache-dir",
                "--disable-pip-version-check",
                "-r",
                ROOT / "create/requirements-desktop.txt",
            )
        with tempfile.TemporaryDirectory(prefix=".create-install-", dir=target.parent) as folder:
            stage = Path(folder)
            print("Building Create…", flush=True)
            run(python, "-IB", HERE / "desktop_macos.py", stage / "Create.app", "--single-runtime")
            print("Building Create Mill…", flush=True)
            run(
                python,
                "-IB",
                ROOT / "native/macos/build.py",
                "--reader-python",
                python,
                "--app-only",
                stage / "Create Mill.app",
            )
            for bundle in ("Create.app", "Create Mill.app"):
                run("/usr/bin/codesign", "--verify", "--deep", "--strict", stage / bundle)
            desktop_macos._rename_new(stage, target)
            published = True
        print("Ready. Open Create.app or Create Mill.app in", target)
    finally:
        if runtime is not None and not published:
            shutil.rmtree(runtime, ignore_errors=True)


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--destination", type=Path, default=Path.home() / "Applications" / "Create")
    try:
        install(parser.parse_args().destination)
    except subprocess.CalledProcessError:
        parser.exit(1, "Create installer stopped. Check the build message above.\n")
    except (OSError, ValueError) as exc:
        parser.exit(1, f"Create installer stopped. {exc}\n")

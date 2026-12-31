"""Install Create and Create Mill together in a fresh private Mac folder."""

import argparse
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import sysconfig
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
INSTALL_INPUTS = (
    "create/requirements-desktop.txt",
    "native/launch.py",
    "native/macos/build.py",
    "native/macos/host.m",
    "native/tools/build_plugins.py",
)


def run(*args):
    subprocess.run(args, check=True, stdin=subprocess.DEVNULL)


def check_folder(path):
    """Check the nearest existing directory before creating any descendants."""
    if path.resolve() != path:
        raise ValueError("Choose an unlinked folder.")
    while not path.exists():
        path = path.parent
    info = path.stat()
    if (
        not path.is_dir()
        or info.st_uid != os.getuid()
        or info.st_mode & 0o022
        or not os.access(path, os.W_OK | os.X_OK)
    ):
        raise ValueError("Choose a writable private folder.")


def check_inputs():
    for relative in INSTALL_INPUTS:
        path = ROOT / relative
        if not path.is_file() or path.resolve() != path:
            raise ValueError(f"Missing regular source file {relative}.")
    mill = runpy.run_path(str(ROOT / "native/launch.py"))
    mill["verify"]()
    from studio.launch import _DESKTOP_PINS

    requirements = (ROOT / "create/requirements-desktop.txt").read_text(encoding="utf-8").splitlines()
    if mill["pins"]() != _DESKTOP_PINS or sorted(requirements) != sorted(
        f"{name}=={version}" for name, version in _DESKTOP_PINS.items()
    ):
        raise ValueError("Restore the matching pinned requirements for Create and Create Mill.")
    libdir = sysconfig.get_config_var("LIBDIR")
    library = sysconfig.get_config_var("LDLIBRARY")
    if not libdir or not library or not (Path(libdir) / library).is_file():
        raise ValueError("Use CPython 3.12 with a shared library for Create Mill.")


def install(target, *, check_only=False):
    if sys.platform != "darwin" or sys.implementation.name != "cpython" or sys.version_info[:2] != (3, 12):
        raise ValueError("Use CPython 3.12 on macOS.")
    sys.path[:0] = [str(HERE), str(ROOT / "create")]
    import desktop_macos

    account = desktop_macos.account_home()
    home = Path.home().resolve(strict=True)
    if home != account and account not in home.parents:
        raise ValueError("Use a home folder inside your signed-in Mac account.")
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
    check_folder(target.parent)
    support = home / "Library" / "Application Support" / "Create"
    new_runtime = sys.prefix == sys.base_prefix
    if new_runtime:
        check_folder(support)
    desktop_macos.check_sources()
    check_inputs()
    if not new_runtime:
        desktop_macos.check_runtime(single_runtime=True)
    for tool in ("swiftc", "clang"):
        run("/usr/bin/xcrun", "--find", tool)
    if check_only:
        plan = "download pinned packages into a new venv" if new_runtime else "reuse the verified venv"
        print(f"Checks passed. Installation will {plan}.")
        return
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    check_folder(target.parent)

    runtime = None
    published = False
    try:
        python = Path(sys.executable)
        if new_runtime:
            print("Preparing an isolated Python environment for Create…", flush=True)
            support.mkdir(parents=True, mode=0o700, exist_ok=True)
            check_folder(support)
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
    parser.add_argument("--check", action="store_true", help="Check prerequisites without installing.")
    args = parser.parse_args()
    try:
        install(args.destination, check_only=args.check)
    except subprocess.CalledProcessError:
        parser.exit(1, "Create installer stopped. Check the build message above.\n")
    except (OSError, ValueError) as exc:
        parser.exit(1, f"Create installer stopped. {exc}\n")

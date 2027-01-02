"""Install Create and Create Mill together in a fresh private Mac folder."""

import argparse
from hashlib import sha256
import json
import platform
import plistlib
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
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


BUNDLES = ("Create.app", "Create Mill.app")
RECEIPT = "Create-install.json"


def fingerprint(paths, root):
    digest = sha256()
    for path in sorted(paths):
        if path.is_symlink():
            raise ValueError(f"Unexpected link in release inventory: {path.name}")
        if path.is_dir():
            continue
        if not path.is_file():
            raise ValueError(f"Expected a regular release file: {path.name}")
        digest.update(path.relative_to(root).as_posix().encode() + b"\\0")
        content = sha256()
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                content.update(block)
            digest.update(content.digest())
    return digest.hexdigest()


def provenance(desktop):
    from studio import VERSION

    inventory = set(INSTALL_INPUTS) | {
        "Install Create.command",
        "native/resources.json",
        "create/tools/install_macos.py",
        "create/tools/desktop_macos.py",
        *(
            desktop.source_path(name).relative_to(ROOT).as_posix()
            for name in (*desktop.INVENTORY, *desktop.COMPILER_INPUTS)
        ),
    }
    return {
        "schema": 1,
        "create_version": VERSION,
        "installer_inputs_sha256": fingerprint((ROOT / name for name in inventory), ROOT),
        "desktop_pins": sorted((ROOT / INSTALL_INPUTS[0]).read_text(encoding="utf-8").splitlines()),
        "python": platform.python_version(),
        "architecture": platform.machine(),
        "macos": platform.mac_ver()[0],
    }


def bundle_record(folder):
    result = {}
    for name in BUNDLES:
        app = folder / name
        if app.is_symlink() or not app.is_dir():
            raise ValueError(f"Missing or linked {name}. Keep this folder and install a fresh copy.")
        run("/usr/bin/codesign", "--verify", "--deep", "--strict", app)
        digest = fingerprint(app.rglob("*"), app)
        with (app / "Contents/Info.plist").open("rb") as stream:
            info = plistlib.load(stream)
        result[name] = {"sha256": digest, "version": info.get("CFBundleShortVersionString")}
    return result


def verify_install(target):
    if sys.platform != "darwin":
        raise ValueError("Verify installed apps on macOS.")
    if target.resolve() != target or not target.is_dir():
        raise ValueError("Choose an existing unlinked Create installation.")
    receipt = target / RECEIPT
    if receipt.is_symlink() or not receipt.is_file() or receipt.stat().st_size > 65536:
        raise ValueError("No regular Create-install.json here. Check --destination or keep the older build.")
    data = json.loads(receipt.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("schema") != 1 or data.get("bundles") != bundle_record(target):
        raise ValueError("Receipt mismatch. Keep the existing folder and rebuild at a new destination.")
    print("Both signatures and bundle files match the local receipt.")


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
    runpy.run_path(str(ROOT / "native/macos/build.py"))["python_library"]()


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
    record = provenance(desktop_macos)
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
            if provenance(desktop_macos) != record:
                raise ValueError("Build inputs changed. Retry from a stable source copy.")
            record["bundles"] = bundle_record(stage)
            if record["bundles"]["Create.app"]["version"] != record["create_version"]:
                raise ValueError("Create version mismatch. Restore a consistent source copy.")
            with (stage / RECEIPT).open("x", encoding="utf-8") as stream:
                json.dump(record, stream, indent=2, sort_keys=True)
                stream.write("\n")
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
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--verify", action="store_true", help="Check both apps against the local receipt.")
    actions.add_argument("--check", action="store_true", help="Check prerequisites without installing.")
    args = parser.parse_args()
    try:
        if args.verify:
            verify_install(args.destination.expanduser().absolute())
        else:
            install(args.destination, check_only=args.check)
    except subprocess.CalledProcessError:
        parser.exit(1, "Create installer stopped. Check the build message above.\n")
    except (OSError, ValueError, ImportError, plistlib.InvalidFileException) as exc:
        parser.exit(1, f"Create installer stopped. {exc}\n")

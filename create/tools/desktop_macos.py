#!/usr/bin/env python3
"""Assemble and ad-hoc sign a new local Create.app on this Mac."""

import argparse
import ctypes
import json
from hashlib import sha256
from importlib.metadata import PackageNotFoundError, version
import os
from pathlib import Path
import plistlib
import pwd
import shutil
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parents[1]
RUNTIME = Path("Developer/Neo/QCAM-Native-Run")
RUNTIME_KEY = "QCAMCreateRuntime"
QT_VERSION = "6.12.1"
NAME = "Create"
ENGINE = (
    "create.py",
    "desktop.py",
    "delivery_formats.py",
    "design_plan.py",
    "design_delta.py",
    "design_seat.py",
    "design_section.py",
    "design_wall.py",
    "design_solid.py",
    "exact.py",
    "exchange.py",
    "library.py",
    "starter_recipes.py",
    "portable.py",
    "preview.py",
    "project.py",
    "scad.py",
    "schema.py",
    "server.py",
    "viewer.html",
    "viewer.js",
    "viewport.js",
    "compare.html",
    "compare.js",
    "viewer.py",
)
STUDIO = (
    "__init__.py",
    "brandmarks.py",
    "projects.py",
    "assembly_data.py",
    "context_panel.py",
    "component_fit.py",
    "angle_review.py",
    "context_mesh.py",
    "replace_component.py",
    "assembly_view.py",
    "part_display.py",
    "project_camera.py",
    "Assembly.metal",
    "rebuild.py",
    "assemblies/__init__.py",
    "assemblies/scene.py",
    "assemblies/robot.py",
    "assemblies/inspection.py",
    "assemblies/field.py",
    "assemblies/orbital.py",
    "camera.py",
    "drawing_stock.py",
    "design_build.py",
    "design_pair.py",
    "design_inspection.py",
    "seat_readings.py",
    "seat_probe.py",
    "seat_station.py",
    "seat_control.py",
    "seat_view.py",
    "design_comparison.py",
    "design_changes.py",
    "design_review.py",
    "design_stock.py",
    "design_page.py",
    "design_form.py",
    "sketch_plane.py",
    "picker.py",
    "pin_check.py",
    "canvas.py",
    "welcome.py",
    "chat.py",
    "controls.py",
    "continuity.py",
    "project_catalog.py",
    "design_receipt.py",
    "conversation.py",
    "cam_panel.py",
    "coverage_delta.py",
    "interface.py",
    "cutter.py",
    "documents.py",
    "handoff.py",
    "inspection.py",
    "inspection_results.py",
    "returned.py",
    "language.py",
    "clarify.py",
    "launch.py",
    "marks.py",
    "measure.py",
    "mounting.py",
    "projection.py",
    "review.py",
    "removal.py",
    "stock_panel.py",
    "stockmesh.py",
    "revisions.py",
    "transport.py",
    "worker.py",
    "workspace.py",
    "window.py",
    "Viewport.metal",
)
COMPILER_INPUTS = ("studio/Display.swift", "tools/desktop_main.swift", "studio/Assembly.swift")
INVENTORY = (
    "LICENSE",
    "assets/icon.png",
    "tools/build_projects.py",
    "docs/angle.json",
    "docs/flange.json",
    "docs/plate.json",
    *(f"engine/{name}" for name in ENGINE),
    *(f"studio/{name}" for name in STUDIO),
)


def _trusted(path, kind):
    info = path.lstat()
    return kind(info.st_mode) and info.st_uid in (0, os.getuid()) and not info.st_mode & 0o022


def _trusted_chain(path, kind, runtime, hops=0):
    info = path.lstat()
    if info.st_uid not in (0, os.getuid()):
        return False
    if stat.S_ISLNK(info.st_mode):
        target = path.parent / os.readlink(path)
        if (
            hops >= 8
            or runtime not in path.parents
            or runtime not in target.parents
            or ".." in target.parts
            or not _trusted_chain(target, kind, runtime, hops + 1)
        ):
            return False
    elif not kind(info.st_mode) or info.st_mode & 0o022:
        return False
    return path == path.parent or _trusted_chain(path.parent, stat.S_ISDIR, runtime, hops)


def _single_runtime(home):
    from studio.launch import single_runtime_python

    interpreter = Path(sys.executable)
    root = interpreter.parent.parent
    if home not in root.parents:
        raise ValueError("Use a desktop venv inside the canonical account home.")
    relative = root.relative_to(home)
    location = relative.as_posix()
    if (
        interpreter != root / "bin/python"
        or ".." in relative.parts
        or len(location.encode("utf-8")) > 4096
        or not location.isprintable()
        or root.lstat().st_uid != os.getuid()
        or root not in interpreter.resolve(strict=True).parents
        or not os.access(interpreter, os.X_OK)
        or not _trusted_chain(interpreter, stat.S_ISREG, root)
        or not _trusted_chain(root / "pyvenv.cfg", stat.S_ISREG, root)
    ):
        raise ValueError("Use a trusted user-owned venv under the account home, created with --copies.")
    single_runtime_python()
    return {"Mode": "single-venv-1", "Venv": location}


def account_home():
    """Finder resolves the runtime from the signed-in account, independent of HOME."""
    try:
        return Path(pwd.getpwuid(os.getuid()).pw_dir).resolve(strict=True)
    except (KeyError, OSError):
        raise ValueError(
            "macOS couldn’t verify your account home. Run Install Create from your signed-in Mac account."
        ) from None


def check_runtime(single_runtime=False):
    home = account_home()
    if single_runtime:
        return _single_runtime(home)
    root = home / RUNTIME
    interpreter = root / ".venv/bin/python"
    if Path(sys.executable) != interpreter:
        raise ValueError("Run the builder with QCAM Native Run’s .venv/bin/python.")
    binary = interpreter.resolve(strict=True)
    if (
        root not in binary.parents
        or not os.access(binary, os.X_OK)
        or not _trusted_chain(interpreter, stat.S_ISREG, root)
        or not _trusted_chain(interpreter.parent.parent / "pyvenv.cfg", stat.S_ISREG, root)
    ):
        raise ValueError("The QCAM GUI Python needs a trusted private runtime.")
    try:
        installed = version("PySide6-Essentials")
    except PackageNotFoundError:
        installed = None
    if installed != QT_VERSION:
        raise ValueError(f"The QCAM GUI runtime needs PySide6-Essentials {QT_VERSION}.")


def _native(tool, *arguments):
    subprocess.run(
        ["/usr/bin/nice", "-n", "10", f"/usr/bin/{tool}", *(os.fspath(arg) for arg in arguments)],
        check=True,
    )


def _icon(source, resources):
    _native("sips", "-s", "format", "icns", source, "--out", resources / "QCAMCreate.icns")


def _rename_new(source, destination):
    # Darwin's exclusive rename publishes the finished bundle without replacing any entry.
    rename = ctypes.CDLL(None, use_errno=True).renamex_np
    rename.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
    rename.restype = ctypes.c_int
    rename_excl = 0x00000004
    if rename(os.fsencode(source), os.fsencode(destination), rename_excl):
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), destination)


def _example_bytes(example):
    from studio import conversation

    if example.suffix != ".qcamchat" or not stat.S_ISREG(example.lstat().st_mode):
        raise ValueError("Choose a verified .qcamchat file.")
    with example.open("rb") as handle:
        data = handle.read(conversation.LIMIT + 1)
    conversation.parse(data)
    return data


def _analyzer_bytes(archive):
    from studio import cutter

    if not stat.S_ISREG(archive.lstat().st_mode):
        raise ValueError("Choose a regular QCAM source archive.")
    with archive.open("rb") as handle:
        data = handle.read(32 * 1024 * 1024 + 1)
    if sha256(data).hexdigest() != cutter.SOURCE_SHA256:
        raise ValueError("The local QCAM archive differs from the reviewed build.")
    return data


def _projects(source, bundled, display):
    from studio import assembly_data
    from studio.project_camera import ProjectCamera

    folder = bundled / "assets/projects"
    folder.mkdir()
    for name in assembly_data.NAMES:
        meta, raw, mesh = assembly_data.read(name, source)
        assembly_data.component_request(meta["editable"]["spec"])
        (folder / (name + ".json")).write_bytes(raw)
        file = folder / (name + ".mesh")
        file.write_bytes(mesh)
        camera = ProjectCamera(meta)
        camera.grid = False
        camera.spread = {"inspection": 0.16, "field": 0.30, "robot": 0, "orbital": 0.18}[name]
        w, h = 640, 394
        lens = camera.pack(w, h)
        lens[:2] = [w, h]
        thumb = subprocess.run(
            [display, bundled / "studio/Assembly.metal", file, meta["sha256"]],
            input=json.dumps(lens, allow_nan=False).encode() + b"\n",
            check=True,
            capture_output=True,
            timeout=35,
        )
        frame = bytearray(thumb.stdout)
        if len(frame) != 4 * w * h or not any(frame[3::4]):
            raise ValueError("Assembly preview failed.")
        frame[3::4] = b"\xff" * (w * h)
        (folder / (name + ".thumb")).write_bytes(frame)


def source_path(relative):
    if relative == "engine/starter_recipes.py":
        return ROOT.parent / "connector" / "shared" / "starter_recipes.py"
    return ROOT / relative


def check_sources():
    for relative in (*INVENTORY, *COMPILER_INPUTS):
        path = source_path(relative)
        if not path.is_file() or path.resolve() != path:
            raise ValueError(f"Missing regular source file {relative}.")


def assemble(
    target, module_cache=None, example=None, analyzer=None, marks=None, projects=None, *, single_runtime=False
):
    if sys.platform != "darwin":
        raise ValueError("The desktop bundle builder runs on macOS.")
    if target.suffix != ".app" or os.path.lexists(target):
        raise ValueError("Choose a new .app path in an existing folder.")
    check_sources()
    sys.path[:0] = [str(ROOT), str(ROOT / "engine")]
    runtime = check_runtime(single_runtime)
    from studio import VERSION, brandmarks

    artwork = (
        {name: brandmarks.read(key, marks) for key, (name, _) in brandmarks.FILES.items()}
        if marks is not None
        else {}
    )
    engine = _analyzer_bytes(analyzer) if analyzer is not None else None
    recording = _example_bytes(example) if example is not None else None
    if module_cache is not None:
        module_cache = module_cache.resolve(strict=True)
        if not _trusted(module_cache, stat.S_ISDIR):
            raise ValueError("Use a private Swift module cache directory.")
    with TemporaryDirectory(prefix=".qcam-build-", dir=target.parent) as workspace:
        staging = Path(workspace)
        app = staging / target.name
        contents = app / "Contents"
        macos = contents / "MacOS"
        resources = contents / "Resources"
        bundled = resources / "project"
        macos.mkdir(parents=True)
        bundled.mkdir(parents=True)
        for relative in INVENTORY:
            destination = bundled / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source_path(relative), destination)
        if artwork:
            (bundled / "assets/providers").mkdir()
            for filename, data in artwork.items():
                (bundled / "assets/providers" / filename).write_bytes(data)
        if engine is not None:
            (bundled / "analysis").mkdir()
            (bundled / "analysis/QCAM-N48-Source.zip").write_bytes(engine)
        if recording is not None:
            (bundled / "examples").mkdir()
            (bundled / "examples/Flange.qcamchat").write_bytes(recording)
        with (contents / "Info.plist").open("xb") as handle:
            plistlib.dump(
                {
                    "CFBundleDevelopmentRegion": "en",
                    "CFBundleDisplayName": NAME,
                    "CFBundleExecutable": NAME,
                    "CFBundleIconFile": "QCAMCreate.icns",
                    "CFBundleIdentifier": "org.qcam.create.local",
                    "CFBundleInfoDictionaryVersion": "6.0",
                    "CFBundleName": NAME,
                    "CFBundlePackageType": "APPL",
                    "CFBundleShortVersionString": VERSION,
                    "CFBundleVersion": VERSION,
                    "NSHighResolutionCapable": True,
                    **({RUNTIME_KEY: runtime} if runtime else {}),
                },
                handle,
            )
        _icon(bundled / "assets/icon.png", resources)
        cache = module_cache if module_cache is not None else staging / "ModuleCache"
        for source, binary in zip(COMPILER_INPUTS, (macos / "Display", macos / NAME, macos / "Assembly")):
            if projects is None and not single_runtime and binary.name == "Assembly":
                continue
            _native("swiftc", "-O", "-module-cache-path", cache, ROOT / source, "-o", binary)
            if binary.name != NAME:
                _native("codesign", "--sign", "-", "--timestamp=none", binary)
        if projects is not None:
            _projects(projects, bundled, macos / "Assembly")
        _native("codesign", "--sign", "-", "--timestamp=none", app)
        _native("codesign", "--verify", "--strict", "--deep", app)
        _rename_new(app, target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", type=Path, help="New .app path")
    parser.add_argument("--module-cache", type=Path, help="Existing private Swift module cache")
    parser.add_argument("--example", type=Path, help="Verified local .qcamchat recording")
    parser.add_argument("--analyzer", type=Path, help="Private N48 archive for optional local CAM")
    parser.add_argument("--marks", type=Path, help="Private folder of reviewed provider artwork")
    parser.add_argument("--projects", type=Path, help="Four local example packs from build_projects.py")
    parser.add_argument(
        "--single-runtime",
        action="store_true",
        help="Use this pinned Python 3.12 venv for desktop and workers",
    )
    args = parser.parse_args()
    os.umask(0o077)
    try:
        assemble(
            args.target.absolute(),
            args.module_cache,
            args.example,
            args.analyzer,
            args.marks,
            args.projects,
            single_runtime=args.single_runtime,
        )
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Create build failed. {error}\n")
    print(args.target)


if __name__ == "__main__":
    main()

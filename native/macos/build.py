"""Build a local, ad-hoc signed Finder launcher. No Python or Qt distribution."""
import argparse
import os
from pathlib import Path
import plistlib
import re
import runpy
import subprocess
import sys
import sysconfig
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NAME = "Create Mill"


def bundle_identity(build):
    """Bind all macOS identity fields to one verified runtime release."""
    match = re.fullmatch(r"(N[1-9][0-9]{0,3})-[a-z][a-z0-9-]*\.([1-9][0-9]?)", build)
    if not match or match[1] != "N51":
        raise ValueError("The launcher does not match this Create Mill build.")
    version = match[1][1:] + "." + match[2]
    return dict(CFBundleIdentifier="dev.qcam.local." + match[1].lower(), CFBundleName=NAME,
                CFBundleDisplayName=NAME, CFBundleExecutable=NAME, CFBundleIconFile="QCAM.icns",
                CFBundleShortVersionString=version, CFBundleVersion=version, CFBundlePackageType="APPL",
                NSHighResolutionCapable=True)


def make_icon(target):
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    sys.path.insert(0, str(ROOT))
    from PySide6.QtGui import QGuiApplication
    from qcam_native.identity import symbol
    app = QGuiApplication([])
    with TemporaryDirectory() as folder:
        icons = Path(folder) / "QCAM.iconset"
        icons.mkdir()
        for size in (16, 32, 128, 256, 512):
            for scale, suffix in ((1, ""), (2, "@2x")):
                path = icons / f"icon_{size}x{size}{suffix}.png"
                if not symbol(size * scale, tile=True).save(str(path)):
                    raise SystemExit("Could not draw the application icon.")
        try:
            subprocess.run(["/usr/bin/iconutil", "-c", "icns", icons, "-o", target], check=True)
        except subprocess.CalledProcessError:
            # Some build environments cannot use the iconset converter.
            subprocess.run(["/usr/bin/sips", "-s", "format", "icns",
                            icons / "icon_512x512.png", "--out", target], check=True)
    app.quit()


def python_library():
    """Locate the active interpreter's shared image for the embedded Mill launcher."""
    framework = sysconfig.get_config_var("PYTHONFRAMEWORK")
    if framework and Path(framework).name == framework:
        # Framework builds can report a link-time path relative to the build tree.
        image = Path(sys.base_prefix) / framework
        if image.is_file():
            return image
    directory = sysconfig.get_config_var("LIBDIR")
    name = sysconfig.get_config_var("LDLIBRARY")
    if directory and name and name.endswith(".dylib"):
        image = Path(directory) / name
        if image.is_absolute() and image.is_file():
            return image
    raise ValueError("Use CPython 3.12 with a shared library for Create Mill.")


def main():
    if sys.platform != "darwin" or not sys.flags.isolated or not sys.dont_write_bytecode:
        raise SystemExit("Use macOS and the UI Python with -I -B.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reader-python", type=Path, required=True)
    parser.add_argument("--app-only", action="store_true", help="Build at a new .app path directly")
    parser.add_argument("--mill-library", type=Path, help="Optional external public Mill inputs folder")
    parser.add_argument("destination", type=Path, help="A new folder outside the source")
    args = parser.parse_args()
    dest = args.destination.absolute()
    if args.mill_library and (args.mill_library.is_symlink() or not args.mill_library.is_dir()):
        parser.error("Choose an existing, unlinked public Mill inputs folder.")
    if (dest.is_symlink() or dest.exists() or not dest.parent.is_dir()
            or dest.resolve().is_relative_to(ROOT)):
        parser.error("Choose a new folder outside the checkout with an existing parent.")
    launch = runpy.run_path(str(ROOT / "launch.py"))
    launch["verify"]()
    info = bundle_identity(launch["BUILD"])
    launch["gui_check"](launch["pins"]())
    launch["probe"](args.reader_python)
    try:
        library = python_library()
    except ValueError as exc:
        raise SystemExit(str(exc)) from None
    paths = dict(python=sys.executable, reader=args.reader_python, library=library)
    if args.mill_library:
        paths["examples"] = args.mill_library.resolve()
    if args.app_only:
        if dest.name != NAME + ".app":
            parser.error("Choose a new Create Mill.app path.")
        bundle, dest = dest, dest.parent
        bundle.mkdir(mode=0o700)
    else:
        dest.mkdir(mode=0o700)
        bundle = dest / (NAME + ".app")
    contents = bundle / "Contents"
    resources = contents / "Resources"
    binary = contents / "MacOS" / NAME
    binary.parent.mkdir(parents=True)
    resources.mkdir()
    (contents / "Info.plist").write_bytes(plistlib.dumps(info))
    relative = {k: os.path.relpath(v, dest) for k, v in paths.items()}
    (resources / "runtimes.plist").write_bytes(plistlib.dumps(relative))
    for name in [*launch["runtime_files"](), "resources.json"]:
        target = resources / "App" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((ROOT / name).read_bytes())
    runpy.run_path(str(resources / "App" / "launch.py"))["verify"]()
    make_icon(resources / "QCAM.icns")
    from qcam_native import terminal
    terminal.install(resources)
    runpy.run_path(str(ROOT / "tools/build_plugins.py"))["build"](resources / "Plugins")
    subprocess.run(["/usr/bin/xcrun", "clang", "-Os", "-fobjc-arc", "-framework", "Cocoa",
                    "-Wall", "-Wextra", "-Werror", ROOT / "macos/host.m", "-o", binary], check=True)
    subprocess.run(["/usr/bin/codesign", "--sign", "-", "--timestamp=none", bundle], check=True)
    subprocess.run(["/usr/bin/codesign", "--verify", "--strict", bundle], check=True)
    subprocess.run([binary, "--check"], check=True)
    print("Local Finder app ready:", bundle.name)


if __name__ == "__main__":
    os.umask(0o077)
    main()

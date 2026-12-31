#!/usr/bin/env python3
"""Start the Create desktop, with no client session until the first explicit Send."""

from importlib.metadata import PackageNotFoundError, distribution
import os
from pathlib import Path
import stat
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parent / "engine")]
_DESKTOP_PINS = {"cadquery-ocp": "7.7.2", "PySide6-Essentials": "6.12.1", "shiboken6": "6.12.1"}


def safe_renderer(name="Display"):
    if name not in ("Display", "Assembly"):
        return None
    packaged = HERE.parent.parent.name == "Resources" and HERE.parents[2].name == "Contents"
    candidate = HERE.parents[2] / "MacOS" / name if packaged else HERE / name
    if sys.platform != "darwin" or os.environ.get("CREATE_NO_METAL") == "1":
        return None
    try:
        mode = candidate.lstat()
        if (
            stat.S_ISREG(mode.st_mode)
            and mode.st_uid in (0, os.getuid())
            and not mode.st_mode & 0o022
            and os.access(candidate, os.X_OK)
        ):
            return candidate
    except OSError:
        pass
    return None


def single_runtime_python():
    """Return this exact venv entry point after a non-Qt dependency check."""
    root = Path(sys.prefix)
    entry = Path(sys.executable)
    if (
        sys.implementation.name != "cpython"
        or sys.version_info[:2] != (3, 12)
        or sys.prefix == sys.base_prefix
        or entry != root / "bin/python"
        or not root.is_absolute()
    ):
        raise ValueError("Use the pinned CPython 3.12 venv’s bin/python.")
    try:
        config = root / "pyvenv.cfg"
        with config.open(encoding="utf-8") as file:
            raw = file.read(4097)
        inherited = [
            value.strip().lower()
            for key, sep, value in (line.partition("=") for line in raw.splitlines())
            if sep and key.strip().lower() == "include-system-site-packages"
        ]
        if len(raw) > 4096 or inherited != ["false"]:
            raise ValueError("The desktop venv needs its own pinned packages.")
        canonical = root.resolve(strict=True)
        for name, expected in _DESKTOP_PINS.items():
            package = distribution(name)
            location = Path(package.locate_file("")).resolve(strict=True)
            if package.version != expected or canonical not in location.parents:
                raise ValueError(f"Install {name} {expected} inside the desktop venv.")
    except (OSError, PackageNotFoundError, UnicodeError):
        raise ValueError("Install the pinned desktop requirements in the selected venv.") from None
    return str(entry)


def runtime_worker(single_runtime):
    if single_runtime:
        return single_runtime_python()
    import desktop

    return desktop.local_python() or sys.executable


def setup():
    from PySide6 import QtCore as C, QtWidgets as W, QtGui as G

    os.umask(0o077)
    app = W.QApplication(["Create"])
    app.setApplicationName("Create")
    app.setApplicationDisplayName("Create")
    app.setStyle("Fusion")
    if sys.platform == "darwin":
        app.setFont(G.QFontDatabase.systemFont(G.QFontDatabase.GeneralFont))
    app.styleHints().setColorScheme(C.Qt.ColorScheme.Light)
    return app


def quiet_guard():
    """Use QCAM's per-user offscreen lock for tests across both desktops."""
    import fcntl
    import subprocess
    import tempfile

    if os.environ.get("QT_QPA_PLATFORM") != "offscreen":
        raise SystemExit("Desktop tests require an offscreen Qt surface.")
    if sys.platform == "darwin":
        folder = Path(
            subprocess.check_output(["/usr/bin/getconf", "DARWIN_USER_TEMP_DIR"], text=True).strip()
        )
    else:
        folder = Path(tempfile.gettempdir())
    lock = folder / (".qcam-quiet-%d.lock" % os.geteuid())
    handle = os.open(lock, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    info = os.fstat(handle)
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.geteuid()
        or info.st_nlink != 1
        or stat.S_IMODE(info.st_mode) != 0o600
    ):
        raise SystemExit("Invalid offscreen test lock.")
    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    if not os.path.samestat(lock.lstat(), info):
        raise SystemExit("Changed offscreen test lock.")
    return handle


def smoke():
    import pwd
    import project

    home = Path.home()
    if (
        home.resolve() == Path(pwd.getpwuid(os.getuid()).pw_dir).resolve()
        or (home / project.FOLDER).exists()
        or home.stat().st_mode & 0o077
    ):
        raise SystemExit("Provide a private test home.")
    import faulthandler

    lock = quiet_guard()
    try:
        # A blocked native event loop cannot run a Qt timer. Bound only the
        # isolated diagnostic, never a Finder session or an open document.
        faulthandler.dump_traceback_later(90, exit=True)
        _smoke_window()
    finally:
        faulthandler.cancel_dump_traceback_later()
        os.close(lock)


def _smoke_window():
    import time

    print("Smoke. Starting Qt…", flush=True)
    app = setup()
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from studio.window import Window

    display = safe_renderer()
    print("Smoke. Building the workspace…", flush=True)
    ui = Window(sys.executable, display)
    try:
        print("Smoke. Showing the window…", flush=True)
        ui.resize(1024, 680)
        ui.show()
        ui.activateWindow()
        QTest.qWait(80)
        if not ui.chat.prompt.hasFocus() or ui.chat.provider != "local":
            raise RuntimeError("Opening focus failed.")
        print("Smoke. Creating a local flange…", flush=True)
        QTest.mouseClick(ui.chat.tips[1], Qt.LeftButton)
        QTest.keyClick(ui.chat.prompt, Qt.Key_Return)
        end = time.monotonic() + 35
        while (ui._pending or not ui.canvas.ready) and time.monotonic() < end:
            QTest.qWait(14)
        if ui.index != 0 or ui.revisions[0]["spec"]["bolt_count"] != 8 or not ui.canvas.ready:
            raise RuntimeError("Local generation failed.")
        if display is not None and (ui.canvas._proc is None or not ui.canvas.last_frame):
            raise RuntimeError("Bundled renderer failed.")
        print("Smoke. Opening review…", flush=True)
        QTest.mouseClick(ui.review, Qt.LeftButton)
        QTest.qWait(70)
        if not ui.reviewer.isVisible() or not ui.reviewer.package() or ui.grab().isNull():
            raise RuntimeError("Model review failed.")
        print(
            "Smoke passed. Local chat, 3D viewport, model and supplier review opened.",
            "Metal" if ui.canvas._proc else "CPU",
            flush=True,
        )
    finally:
        ui.close()
        app.processEvents()


def _entry(args):
    if HERE.parent.parent.name == "Resources" and HERE.parents[2].name == "Contents":
        mode = os.environ.pop("CREATE_BUNDLE_ENTRY", None)
        if mode is not None:
            if args or mode not in {"single-window", "legacy-window", "single-smoke", "legacy-smoke"}:
                raise SystemExit("Unexpected bundle entry.")
            single, diagnostic = mode.startswith("single-"), mode.endswith("-smoke")
            if diagnostic:
                print("Create. Running the packaged diagnostic.", flush=True)
            return single, diagnostic
        if not args and os.environ.get("QT_QPA_PLATFORM") == "offscreen":
            raise SystemExit("Missing the isolated diagnostic entry.")
    single_runtime = args[:1] == ["--single-runtime"]
    options = args[1:] if single_runtime else args
    if options not in ([], ["--smoke"]):
        raise SystemExit("Unexpected launch options.")
    return single_runtime, bool(options)


def main():
    single_runtime, diagnostic = _entry(sys.argv[1:])
    try:
        if diagnostic:
            if single_runtime:
                single_runtime_python()
            return smoke()
        worker = runtime_worker(single_runtime)
    except ValueError as error:
        raise SystemExit(str(error)) from None
    from studio.window import Window

    app = setup()
    ui = Window(worker, safe_renderer())
    area = app.primaryScreen().availableGeometry()
    ui.resize(min(area.width() - 48, 1480), min(area.height() - 55, 935))
    ui.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()

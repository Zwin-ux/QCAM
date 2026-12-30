"""Drive one real Qt study from separate CLI processes in a disposable home."""
import argparse
import json
import os
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory
import time

ROOT = Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT / "launch.py"))["verify"]()
sys.path.insert(0, str(ROOT))
from PySide6.QtTest import QTest
from qcam_core.study_report import report
from qcam_native.qt_compat import Qt, QtCore as C, QtWidgets as W
from qcam_native.workspace import MainWindow


def wait(predicate, timeout=8):
    end = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() >= end:
            raise RuntimeError("Study link check timed out")
        QTest.qWait(15)


def cli(*args, ok=True):
    child = C.QProcess()
    child.start(sys.executable, ["-IB", str(ROOT / "tools/live.py"), *args])
    assert child.waitForStarted(3000)
    wait(lambda: child.state() == C.QProcess.NotRunning)
    output = bytes(child.readAllStandardOutput())
    assert child.exitCode() == (0 if ok else 2), (args, output[:100], child.readAllStandardError())
    assert str(Path.home()).encode() not in output
    result = json.loads(output)
    assert ("error" in result) != ok
    return result


def check(window, args):
    sim = window.simulation
    link = sim.link
    folder = Path.home() / ".qcam-link"
    path = folder / "study"

    def activate(allow=True, available=True):
        defaults = []
        def answer():
            dialog = W.QApplication.activeModalWidget()
            if isinstance(dialog, W.QMessageBox):
                defaults.append(dialog.defaultButton() == dialog.button(W.QMessageBox.Cancel))
                dialog.button(W.QMessageBox.Yes if allow else W.QMessageBox.Cancel).click()
            elif dialog:
                dialog.reject()
        C.QTimer.singleShot(50, answer)
        QTest.mouseClick(link.button, Qt.LeftButton)
        assert defaults == [True]
        assert bool(link.server) == available
        assert link.button.text() == ("Stop link" if available else "Link…")

    window.resize(1024, 680)
    window.show()
    assert window.open_path((args.folder / "Copenhagen.tools").absolute())
    assert window.open_path(args.plate.absolute(), preview=True)
    wait(lambda: not window.job, 55)
    assert sim.active and len(sim.study.choices) == 69 and sim.stock.available
    assert sim.study.source_key == "step:7d339d45bc1b8324045a3fe8a59feb29a4a74ea79a6fd9fe31d2c618ea7a1911"
    original = window.doc
    cli("status", ok=False)
    activate(allow=False, available=False)
    assert not folder.exists()
    folder.symlink_to(Path.home(), target_is_directory=True)
    activate(available=False)
    assert not (Path.home() / "study").exists()
    folder.unlink()
    folder.mkdir(mode=0o700)
    marker = Path.home() / "keep"
    marker.write_bytes(b"preserve")
    path.symlink_to(marker)
    activate(available=False)
    cli("status", ok=False)
    assert path.is_symlink() and marker.read_bytes() == b"preserve"
    path.unlink()
    window.message()
    activate()
    assert path.is_fifo() and folder.stat().st_mode & 0o777 == 0o700
    state = cli("status")
    assert state["study"] == json.loads(json.dumps(report(sim.study)))
    assert 0 < state["expires_in_s"] <= 600
    assert state["feature"] == 1 and state["step"] == 0 and state["max_step"] == 69000
    assert "next-issue" not in state["capabilities"]
    rev = ("--revision", state["revision"])
    cli("show", "2", ok=False)
    cli("show", "2", "--revision", "0"*32, ok=False)
    for command in (("show", "0"), ("show", "70"), ("seek", "69001"), ("next-issue",),
                    ("propose-hole", "1", "NaN"), ("propose-hole", "1", "5.0000001")):
        cli(*command, *rev, ok=False)
    # Bypass CLI validation. The server must enforce its own complete command grammar.
    from qcam_native.study_link import open_pipe
    tag = "1" * 32
    response = folder / tag
    os.mkfifo(response, 0o600)
    fd = open_pipe(response, os.O_RDONLY)
    try:
        with path.open("wb", buffering=0) as peer:
            peer.write((tag + " show 2 " + " ".join(rev) + " play\n").encode())
        QTest.qWait(200)
        assert "error" in json.loads(os.read(fd, 2048))
    finally:
        os.close(fd)
        response.unlink()
    assert sim.slider.value() == 0 and not sim.timer.isActive()
    assert cli("show", "2", *rev)["feature"] == 2 and sim.current() == 1
    assert cli("seek", "2500", *rev)["step"] == 2500 and sim.view.fraction == .5
    assert cli("play", *rev)["playing"]
    wait(lambda: sim.slider.value() > 2500)
    frozen = cli("pause", *rev)
    QTest.qWait(80)
    assert not frozen["playing"] and frozen["step"] == sim.slider.value() > 2500
    assert cli("seek", "69000", *rev)["feature"] == 69 and sim.view.fraction == 1
    chosen = next(i for i, c in enumerate(sim.study.choices) if c.hole.kind == "Through hole")
    slot = next(i for i, c in enumerate(sim.study.choices) if c.slot)
    d = round(sim.study.choices[chosen].hole.diameter + .2, 6)
    proposal = ("propose-hole", str(chosen + 1), str(d))
    cli("propose-hole", str(slot + 1), str(d), *rev, ok=False)
    cli("propose-hole", str(chosen + 1), "0", *rev, ok=False)
    pending = cli(*proposal, *rev)
    assert pending["proposal"]["status"] == "pending_user_review"
    assert "propose-hole" not in pending["capabilities"]
    assert sim.review_offer.isVisible() and sim.offer == (chosen, d)
    assert sim.slider.value() == 69000 and window.doc is original and not window.dirty
    cli(*proposal, *rev, ok=False)
    QTest.mouseClick(link.button, Qt.LeftButton)
    assert sim.offer is None and not path.exists()
    cli("status", ok=False)
    print("PASS explicit permission, local navigation, refusal and proposal without edits")

    window.resize(1440, 900)
    QTest.mouseClick(window.inspector_button, Qt.LeftButton)
    assert not sim.panel.isVisible() and link.button.isVisible()
    activate()
    cli("seek", "0", *rev, ok=False)
    assert sim.slider.value() == 69000
    link.deadline = 0
    wait(lambda: not link.server)
    cli("status", ok=False)
    activate()
    assert sim.connect_file(args.folder / "Carbide3D.json")
    assert not link.server and not path.exists() and sim.active
    cli("status", ok=False)
    activate()
    partial = cli("status")
    assert partial["revision"] != state["revision"] and "next-issue" in partial["capabilities"]
    rev = ("--revision", partial["revision"])
    cli("show", "5", *rev)
    assert cli("next-issue", *rev)["feature"] == 1 and sim.current() == 0
    assert partial["study"] == json.loads(json.dumps(report(sim.study)))
    assert sim.study.simulated == 64 and sim.missing == tuple(range(5))
    # Escape still leaves CAM and revokes Link with a legacy hole proposal.
    assert cli(*proposal, *rev)["proposal"]["status"] == "pending_user_review"
    assert sim.offer == (chosen, d)
    window.activateWindow()
    sim.slider.setFocus()
    wait(lambda: window.isActiveWindow() and sim.slider.hasFocus())
    QTest.keyClick(sim.slider, Qt.Key_Escape)
    assert not sim.active and not link.server and not path.exists() and sim.offer is None
    cli("status", ok=False)
    assert sim.start()
    activate()
    path.unlink()
    path.write_bytes(b"new owner")
    wait(lambda: not link.server)
    assert path.read_bytes() == b"new owner"
    assert window.doc is original and not window.dirty
    print("PASS expiry, stale revision, library replacement, next issue, exit and pipe ownership")


if __name__ == "__main__":
    if not __debug__ or os.environ.get("QT_QPA_PLATFORM") != "offscreen":
        raise SystemExit("Use the offscreen quiet runner with assertions enabled.")
    parser = argparse.ArgumentParser()
    parser.add_argument("plate", type=Path)
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    # Isolate both ends of the link from the developer account.
    with TemporaryDirectory(dir="/private/tmp" if sys.platform == "darwin" else "/tmp") as home:
        os.environ.update(HOME=home, XDG_DATA_HOME=home, XDG_CONFIG_HOME=home, XDG_CACHE_HOME=home)
        app = W.QApplication([])
        window = MainWindow(reader_python=Path(os.environ["QCAM_READER_PYTHON"]))
        try:
            check(window, args)
        finally:
            window.hide()

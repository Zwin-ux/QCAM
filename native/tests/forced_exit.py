"""Drive the real entry point through abrupt exits using only disposable storage."""
import os
from pathlib import Path
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic
import traceback
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
NOTE = "Latest review edit before saving"
MORE = "Updated after conflict"
OTHER = Path(os.environ["QCAM_CHECK_RECEIPT"]).read_bytes()
CASES = {
    "editing": (("stop-editing", 80), ("restore-editing", 0)),
    "absent": (("stop-before", 81), ("restore-before", 83), ("restore-absent", 0)),
    "published": (("stop-after", 82), ("restore-after", 0)),
    "conflict": (("stop-conflict", 84), ("restore-conflict", 85), ("restore-updated", 0)),
}


def require(value, why):
    if not value:
        raise AssertionError(why)


def exercise(folder, phase):
    launch = runpy.run_path(str(ROOT / "launch.py"))
    launch["verify"]()
    sys.path.insert(0, str(ROOT))
    from PySide6.QtTest import QTest
    from qcam_core import review_brief as brief, setup_project as core, inspection, catalog
    from qcam_native.qt_compat import QtWidgets as W, Qt, QtCore as C
    from qcam_native import workspace
    from qcam_native.recovery import Recovery

    target = folder / "Review.qbrief"
    record = Recovery(folder / "private")
    original_write = core._write_snapshot

    def interrupt(path, *args):
        if path != target:
            return original_write(path, *args)
        require(record.path.is_file() and record.status == "pending", "Pending journal missing")
        if phase == "stop-after":
            original_write(path, *args)
            os._exit(82)
        os._exit(81)

    class CheckWindow(workspace.MainWindow):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            C.QTimer.singleShot(10, self.exercise)

        def digest(self):
            return core.digest(brief.encode(self.doc, self.stock, self.pin))

        def log(self):
            print("PASS", W.QApplication.platformName(), phase, self.digest(), flush=True)

        def stop(self):
            require(not record.path.exists(), "Opening STEP wrote a draft")
            self.inspect_selection("feature:2")
            book,_ = catalog.load(Path(os.environ["QCAM_CHECK_CATALOG"]))
            pin = next(item.current for item in book.entries().values() if not item.archived)
            require(self.switch("catalog") and self.pin_item(pin), "Could not pin a revision")
            require(self.adjust_inspection(self.generation, count=inspection.Count("present", 0),
                                           section="Y"), "Could not set view")
            self.brief.summary()
            keys=tuple(inspection.anchors(self.doc.primary))
            spacing=inspection.Spacing.make(self.doc.primary,keys[0],keys[1])
            require(self.adjust_inspection(self.generation,pins=(spacing,)), "Cannot pin centers")
            self.brief.quick_note.setFocus()
            self.brief.quick_note.selectAll()
            QTest.keyClicks(self.brief.quick_note, NOTE)
            require(self.doc.inspection.note == NOTE and record.path.is_file(), "Last edit missing")
            if phase == "stop-editing":
                # No preview, file picker, close event, debounce or event-loop flush.
                os._exit(80)
            if phase == "stop-conflict":
                target.write_bytes(OTHER)
                require(not self.save_to(target, new=True, preview=self.digest()), "Replaced a file")
                require(self.publication and self.check_destination(), "Cannot check conflict")
                require(record.status == "conflict" and target.read_bytes() == OTHER, "Bad conflict")
                os._exit(84)
            with patch.object(core, "_write_snapshot", side_effect=interrupt):
                self.save_to(target, new=True, preview=self.digest())
            raise AssertionError("Did not reach the injected exit")

        def restore(self):
            state = self.doc.inspection
            require(state.note == (MORE if phase == "restore-updated" else NOTE)
                    and self.doc.selection == "feature:2" and state.section == "Y"
                    and state.count.value == 0, "Applied edits missing")
            require(self.pin and len(state.pins)==1, "Pinned snapshot missing")
            require(self.dirty and self.local_copy and self.path is None, "Draft reported saved")
            require(len(list(record.root.glob("*.qdraft"))) == 1, "Duplicate input snapshot")
            if phase != "restore-editing":
                require(record.attempt and record.attempt.path == target, "Destination lost")
                require((record.attempt.digest == self.digest()) == (phase != "restore-updated"),
                        "The old destination was attached to the wrong revision")
            if phase in ("restore-before", "restore-after"):
                published = phase == "restore-after"
                require(self.publication and self.recovery_bar.isVisible(), "Save was not locked")
                require(not self.save_active() and not self.save_to(folder/"Repeat.qbrief",
                        new=True, preview=self.digest()), "Duplicate save allowed")
                require(target.is_file() == published, "Startup changed the destination")
                def guard(path, *args):
                    require(path.parent != folder, "Automatic retry")
                    return original_write(path, *args)
                with patch.object(core, "_write_snapshot", side_effect=guard):
                    QTest.mouseClick(self.verify_button, Qt.LeftButton)
                require(not self.publication and self.dirty != published, "Wrong save status")
                if not published:
                    require(record.status == "absent" and not target.exists(), "Unexpected write")
                    self.log()
                    os._exit(83)
                require(self.path == target and core.digest(target.read_bytes()) == self.digest(),
                        "Exact receipt not restored")
            else:
                require(not self.publication and not self.recovery_bar.isVisible(), "Draft still locked")
                if phase in ("restore-conflict", "restore-updated"):
                    require(record.status == "conflict" and target.read_bytes() == OTHER, "Conflict lost")
                    if phase == "restore-conflict":
                        self.log()
                        require(self.adjust_inspection(self.generation, note=MORE), "Cannot edit again")
                        os._exit(85)
                    destination = folder / "Revised.qbrief"
                else:
                    require(record.status == phase[8:] and not target.exists(), "Unexpected save")
                    destination = target
                require(self.save_to(destination, new=True, preview=self.digest()), "Explicit save failed")
                require(core.digest(destination.read_bytes()) == self.digest(), "Wrong saved bytes")
            require(not self.dirty and not record.path.exists(), "Confirmed save left a draft")
            self.log()

        def exercise(self):
            try:
                deadline = monotonic()+70
                while self.job and monotonic() < deadline:
                    QTest.qWait(30)
                require(self.doc and not self.job, "No review after start")
                if phase.startswith("stop-"):
                    self.stop()
                self.restore()
                self.hide()
                W.QApplication.exit(0)
            except BaseException:
                traceback.print_exc()
                os._exit(1)

    with patch.object(Recovery, "local", return_value=record), \
            patch.object(workspace, "MainWindow", CheckWindow), \
            patch.object(sys, "argv", ["launch.py", os.environ["QCAM_CHECK_STEP"]]):
        return launch["run"]()


def main():
    if len(sys.argv) == 2:
        require(sys.argv[1] in {p for steps in CASES.values() for p, _ in steps}, "Bad test phase")
        require(Path(".disposable").is_file(), "Missing test folder")
        return exercise(Path.cwd(), sys.argv[1])
    require(len(sys.argv) == 1, "Run without arguments")
    for case, steps in CASES.items():
        with TemporaryDirectory(prefix="qcam-restart-") as directory:
            folder = Path(directory)
            (folder / ".disposable").touch()
            target = folder / "Review.qbrief"
            checkpoint = folder / "private" / "Review.json"
            first = None
            for phase, code in steps:
                args = [sys.executable, "-IB", str(Path(__file__).resolve()), phase]
                result = subprocess.run(args, cwd=folder, timeout=110)
                require(result.returncode == code, f"{phase} returned {result.returncode}")
                if code:
                    require(checkpoint.is_file(), "Missing restart journal")
                    if os.name == "posix":
                        require(all(not p.stat().st_mode & 0o077 for p in
                                    (checkpoint, *checkpoint.parent.glob("*.qdraft"))), "Exposed draft")
                    require(target.exists() == (case in ("published", "conflict")), "Wrong disk state")
                    if target.exists() and first is None:
                        first = core_stamp(target)
                if first:
                    require(first == core_stamp(target), "Existing file changed")
            expected = {"Review.qbrief"}
            if case == "conflict":
                expected.add("Revised.qbrief")
                require(target.read_bytes() == OTHER, "Overwrite")
            require({f.name for f in folder.glob("*.qbrief")} == expected, "Duplicate or missing review")
            require(not list(checkpoint.parent.iterdir()), "Stale draft or lock")
    print("PASS ten processes, six forced exits, no automatic destination writes")
    return 0


def core_stamp(path):
    info = path.stat()
    return info.st_ino, info.st_mtime_ns, path.read_bytes()


if __name__ == "__main__":
    os.umask(0o077)
    sys.exit(main())

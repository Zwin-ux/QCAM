"""Drive the native Workspace in three cold processes using two supplied public STEP files."""
import argparse
from hashlib import sha256
import os
from pathlib import Path
import shutil
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic
import traceback
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
NOTES = ("Center spacing in the first solid.", "Second solid, independent review.")
OTHER = Path(os.environ["QCAM_CHECK_RECEIPT"]).read_bytes()
FIRST = Path("first") / Path(os.environ["QCAM_CHECK_STEP"]).name
SECOND = Path("second") / Path(os.environ["QCAM_CHECK_SECOND"]).name


def require(value, message):
    if not value:
        raise AssertionError(message)


def exercise(folder, phase, captures):
    launch = runpy.run_path(str(ROOT / "launch.py"))
    sys.path.insert(0, str(ROOT))
    from PySide6.QtTest import QTest
    from qcam_core import review_brief as brief, setup_project as core, catalog, inspection
    from qcam_native.qt_compat import QtWidgets as W, Qt, QtCore as C
    from qcam_native import workspace

    conflict = folder / "Occupied.qbrief"
    exact = folder / "Second.qbrief"
    other = folder / "First.qbrief"

    book,_ = catalog.load(Path(os.environ["QCAM_CHECK_CATALOG"]))
    entries = [e.current for e in book.entries().values() if not e.archived]

    def pin(i):
        return entries[i]

    def wait(check):
        deadline = monotonic()+70
        while not check() and monotonic()<deadline:
            QTest.qWait(20)
        require(check(), "Missing desktop state")

    def click(widget):
        require(widget.isVisible() and widget.isEnabled(), "Action unavailable")
        QTest.mouseClick(widget, Qt.LeftButton)

    class CheckWindow(workspace.MainWindow):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            self.resize(1024, 680)
            C.QTimer.singleShot(25, self.exercise)

        def capture(self, name):
            QTest.qWait(125)
            image = self.grab()
            require(self.isVisible() and not image.isNull(), "Window missing")
            if captures:
                require(image.save(str(captures / (name+".png"))), "Cannot capture window")
            print("PASS", W.QApplication.platformName(), name, self.width(), self.height(), flush=True)

        def digest(self):
            return core.digest(brief.encode(self.doc, self.stock, self.pin))

        def edit(self, i):
            self.inspect_selection(("feature:2", "feature:0")[i])
            require(self.switch("catalog") and self.pin_item(pin(i)), "Cannot pin item")
            require(self.adjust_inspection(self.generation, section=("Y", "X")[i]), "Section lost")
            require(self.brief.page != "summary" and not self.job, "Catalog detail missing")
            self.activateWindow()
            wait(self.isActiveWindow)
            QTest.keyClick(self, Qt.Key_Escape)
            require(self.brief.page=="summary", "Cannot return from catalog detail")
            keys=tuple(inspection.anchors(self.doc.primary))
            spacing=inspection.Spacing.make(self.doc.primary,keys[0],keys[-1],"YZ")
            require(self.adjust_inspection(self.generation,pins=(spacing,)), "Cannot pin centers")
            self.brief.quick_note.setFocus()
            self.brief.quick_note.selectAll()
            QTest.keyClicks(self.brief.quick_note, NOTES[i])
            require(self.doc.inspection.note == NOTES[i] and self.local_copy, "Note lost")
            (folder / str(i)).write_text(self.digest(), encoding="ascii")

        def resume(self, i, keyboard=False):
            rows = self.home.rows
            row = next(x for x in rows if x.entry.note == NOTES[i])
            if keyboard:
                self.activateWindow()
                rows[0].setFocus()
                wait(lambda: self.isActiveWindow() and rows[0].hasFocus())
                if rows[0] != row:
                    QTest.keyClick(rows[0], Qt.Key_Down)
                require(row.hasFocus(), "Cannot select with arrows")
                QTest.keyClick(row, Qt.Key_Return)
            else:
                click(row)
            wait(lambda: not self.job)
            require(self.doc and self.local_copy and self.dirty and self.brief_active,
                    "Cannot resume "+self.alert.text())
            require(self.pin == pin(i) and self.doc.inspection.note == NOTES[i]
                    and self.doc.selection == ("feature:2", "feature:0")[i]
                    and self.doc.inspection.section == ("Y", "X")[i], "Review crossed documents")
            require(self.digest() == (folder / str(i)).read_text(), "Review bytes changed")
            require(self.recovery.slot == row.entry.slot and self.doc.primary.key == row.entry.source,
                    "Wrong slot or model")
            print("PASS", W.QApplication.platformName(), self.doc.title, self.pin.revision,
                  self.digest(), flush=True)

        def first(self):
            wait(lambda: not self.job)
            require(self.doc and not self.local_copy, "Unexpected original draft")
            self.edit(0)
            QTest.keyClick(self, Qt.Key_N, Qt.ControlModifier)
            require(not self.doc and len(self.home.rows)==1, "Cannot set first review aside")
            require(self.open_path(folder/SECOND, preview=True), "Cannot open second model")
            wait(lambda: not self.job)
            require(self.doc and self.doc.primary.name == SECOND.name, "Wrong second model")
            self.edit(1)
            os._exit(91)

        def second(self):
            self.capture("drafts")
            self.resume(0, keyboard=True)
            click(self.inspector_button)
            require(not self.brief.isVisible() and self.viewport.isVisible(), "Inspector still open")
            require(not self.save_to(conflict, new=True, preview=self.digest()), "Overwrote a file")
            require(self.publication and not self.save_active(), "Unconfirmed write unlocked")
            click(self.verify_button)
            require(not self.publication and self.recovery.status=="conflict", "Lost conflict")
            self.capture("name-in-use")
            click(self.new_button)
            require(len(self.home.rows)==2, "Lost other draft")
            self.resume(1)
            require(not self.recovery.attempt and not self.publication, "Inherited destination")
            self.capture("second")
            original = core._write_snapshot
            def stop_after_write(path, *args):
                saved = original(path, *args)
                if path == exact:
                    os._exit(92)
                return saved
            with patch.object(core, "_write_snapshot", side_effect=stop_after_write):
                self.save_to(exact, new=True, preview=self.digest())
            raise AssertionError("Save did not reach publication")

        def third(self):
            require([r.entry.status for r in self.home.rows] == ["pending","conflict"],
                    "Save statuses mixed up")
            height=900
            if W.QApplication.platformName()=="cocoa":
                frame=self.frameGeometry().height()-self.height()
                height=min(height,self.screen().availableGeometry().height()-frame)
            self.resize(1440,height)
            self.capture("checks")
            self.resume(1)
            require(self.publication and self.publication.path==exact, "Lost destination")
            click(self.new_button)
            require(len(self.home.rows)==2 and self.home.rows[0].entry.status=="pending",
                    "Set aside lost a pending save")
            self.resume(1)
            require(not self.save_active(), "Check required before another save")
            with patch.object(brief, "save", side_effect=AssertionError("Unexpected retry")):
                click(self.verify_button)
            require(not self.dirty and self.path==exact and not self.local_copy, "Not confirmed")
            click(self.new_button)
            require(len(self.home.rows)==1, "Wrong remaining review")
            self.resume(0)
            require(self.recovery.attempt.path==conflict and not self.publication, "Wrong conflict")
            require(self.save_to(other, new=True, preview=self.digest()), "New name failed")
            require(not self.dirty and self.shelf.scan()==([],0), "Working copies remain")
            click(self.new_button)
            require(not self.home.drafts.isVisible() and self.home_open.isVisible(), "Stale list")
            print("PASS independent reviews, conflict, exact confirmation, empty Home", flush=True)
            self.close()

        def exercise(self):
            try:
                self.activateWindow()
                require(self.shelf.root == folder/"private/N51/Drafts", "Wrong profile")
                if phase=="first":
                    self.first()
                wait(lambda: self.home_open.isVisible())
                rows=self.home.rows
                require(len(rows)==2 and rows[0].entry.source!=rows[1].entry.source
                        and self.doc is None and self.home.isVisible(), "Two distinct drafts required")
                require(all(r.isVisible() and len(r.lines)==3 and
                            all(line.text() and line.height()>=line.fontMetrics().height()-1
                                for line,_ in r.lines) for r in rows), "Clipped draft text")
                if phase=="second":
                    self.second()
                self.third()
                W.QApplication.exit(0)
            except BaseException:
                traceback.print_exc()
                os._exit(1)

    args = ["launch.py", str(folder/FIRST)] if phase=="first" else ["launch.py"]
    with patch.object(C.QStandardPaths, "writableLocation", return_value=str(folder / "private")), \
            patch.object(workspace, "MainWindow", CheckWindow), patch.object(sys, "argv", args):
        return launch["run"]()


def stamp(path):
    info = path.stat()
    return info.st_ino, info.st_mtime_ns, sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--captures", type=Path)
    parser.add_argument("--phase", choices=("first", "second", "third"))
    args = parser.parse_args()
    if args.phase:
        require(Path(".disposable").is_file(), "Missing disposable workspace")
        return exercise(Path.cwd(), args.phase, args.captures)
    options = []
    if args.captures:
        out = args.captures.resolve()
        require(not out.is_relative_to(ROOT), "Use a new external capture directory")
        out.mkdir(mode=0o700)
        options = ["--captures", str(out)]
    with TemporaryDirectory(prefix="two-reviews-") as tmp:
        folder = Path(tmp)
        (folder/".disposable").touch()
        for name,key in ((FIRST,"STEP"),(SECOND,"SECOND")):
            (folder/name).parent.mkdir(mode=0o700)
            shutil.copyfile(os.environ["QCAM_CHECK_"+key],folder/name)
        protected = folder/"Occupied.qbrief"
        protected.write_bytes(OTHER)
        original = stamp(protected)
        exact = folder/"Second.qbrief"
        other = folder/"First.qbrief"
        for phase, code in (("first",91),("second",92),("third",0)):
            exe = sys.executable
            cmd = [exe, "-IB", str(Path(__file__).resolve()), "--phase", phase, *options]
            child = subprocess.run(cmd, cwd=folder, timeout=125)
            require(child.returncode==code, f"{phase} returned {child.returncode}")
            require(stamp(protected)==original, "Occupied file was changed")
            if phase=="first":
                print("PASS second STEP",stamp(folder/SECOND)[-1],flush=True)
                (folder/SECOND).unlink()
                (folder/FIRST).unlink()
                require(not exact.exists() and not other.exists(), "Implicit publication")
            if phase=="second":
                published = stamp(exact)
                require(not other.exists(), "Unexpected review file")
        require(stamp(exact)==published and published[-1]==(folder/"1").read_text(), "Rewritten second")
        require(stamp(other)[-1]==(folder/"0").read_text(), "Incorrect first")
        require(set(folder.glob("*.qbrief"))=={protected,exact,other}, "Duplicate file")
    print("PASS three cold processes and two forced exits with distinct STEP sources")


if __name__=="__main__":
    os.umask(0o077)
    sys.exit(main())

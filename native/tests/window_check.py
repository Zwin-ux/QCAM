"""Exercise the actual window with a supplied public STEP. No native panel substitutes."""
import argparse
import os
from pathlib import Path
import runpy
import sys
import time
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT / "launch.py"))["verify"]()
sys.path.insert(0, str(ROOT))
from PySide6.QtTest import QTest
from qcam_core import review_brief as brief, setup_project as core
from qcam_native.qt_compat import Qt, QtCore as C, QtWidgets as W
from qcam_native.workspace import MainWindow


def wait_for(test):
    deadline = time.monotonic() + 65
    while not test():
        if time.monotonic() >= deadline:
            raise RuntimeError("Window did not reach the requested state")
        QTest.qWait(30)


def run():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--captures", type=Path, help="New directory outside the source tree")
    args = parser.parse_args()
    if args.captures:
        if args.captures.resolve().is_relative_to(ROOT):
            parser.error("Store captures outside this checkout.")
        args.captures.mkdir(mode=0o700)
    if not __debug__:
        raise SystemExit("Checks require assertions enabled.")
    app = W.QApplication([])
    reader = Path(os.environ["QCAM_READER_PYTHON"])
    window = MainWindow(reader_python=reader)
    window.resize(1024, 680)
    window.show()
    window.activateWindow()

    def focus_list():
        window.activateWindow()
        window.brief.items.setFocus()
        wait_for(lambda: window.isActiveWindow() and window.brief.items.hasFocus())

    def capture(name, width=1024, height=680):
        QTest.qWait(100)
        assert window.size() == C.QSize(width, height), window.size()
        image = window.grab()
        assert not image.isNull()
        if args.captures:
            assert image.save(str(args.captures / (name + ".png")))
        print("PASS", app.platformName(), name, width, height, flush=True)

    try:
        assert window.home_open.isVisible()
        capture("home")
        assert window.open_path(Path(os.environ["QCAM_CHECK_STEP"]),preview=True)
        wait_for(lambda: not window.job)
        assert window.doc and window.brief_active
        QTest.mouseClick(window.brief.rows["geometry"], Qt.LeftButton)
        window.brief.items.setCurrentRow(4)
        assert window.doc.selection == "feature:4"
        window.tools.section.setCurrentIndex(1)
        assert window.doc.inspection.section=="X"
        capture("section")
        window.tools.section.setCurrentIndex(0)
        assert window.brief.page != "summary" and not window.job
        focus_list()
        QTest.keyClick(window.brief.items, Qt.Key_Escape)
        assert window.brief.page == "summary"
        QTest.mouseClick(window.inspector_button, Qt.LeftButton)
        assert not window.brief.isVisible() and window.viewport.isVisible()
        capture("canvas")
        QTest.mouseClick(window.inspector_button, Qt.LeftButton)
        # Cocoa limits normal windows to the available display. Test 1440 × 900
        # separately on the offscreen plugin when the desktop is shorter.
        height = 900
        if app.platformName() == "cocoa":
            frame = window.frameGeometry().height() - window.height()
            height = min(height, window.screen().availableGeometry().height() - frame)
        window.resize(1440, height)
        QTest.mouseClick(window.brief.rows["geometry"], Qt.LeftButton)
        assert window.brief.items.currentRow() == 4
        focus_list()
        QTest.keyClick(window.brief.items, Qt.Key_Up)
        QTest.keyClick(window.brief.items, Qt.Key_Up)
        assert window.doc.selection == "feature:2"
        capture("geometry", 1440, height)
        for name in ("review", "catalog", "setup"):
            QTest.mouseClick(window.nav[name], Qt.LeftButton)
            QTest.qWait(30)
            assert window.mode == name, name
            assert window.doc.selection == "feature:2"
        assert window.desk.same_primary(window.doc)
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            raw = brief.encode(window.review_document(), None)
            digest = core.digest(raw)
            saved = folder / ("Review " + "long name " * 14 + "A.qbrief")
            assert window.save_to(saved, new=True, preview=digest)
            assert not window.dirty
            broken = folder / "Unreadable.qbrief"
            broken.symlink_to(saved)
            assert not window.open_path(broken)
            wait_for(lambda: not window.job)
            assert window.alert.isVisible() and window.path == saved and not window.dirty
            assert window.doc.selection == "feature:2"
            window.resize(1024, 680)
            capture("retained")
            assert window.open_path(saved)
            wait_for(lambda: not window.job)
            assert not window.dirty and window.doc.selection == "feature:2"
            assert window.file_digest == digest
            assert window.adjust_inspection(window.generation, note="Review the selected center")
            revision = core.digest(brief.encode(window.doc, None))
            target = folder / "Second.qbrief"
            write = core._write_snapshot

            def lost(*params):
                write(*params)
                raise OSError("Injected acknowledgement loss")

            with patch.object(core, "_write_snapshot", side_effect=lost):
                assert not window.save_to(target, new=True, preview=revision)
            assert window.recovery_bar.isVisible() and window.dirty
            assert window.publication.path == target
            assert not window.save_active()
            QTest.mouseClick(window.verify_button, Qt.LeftButton)
            assert not window.dirty and window.path == target
            assert not window.publication and not window.recovery_bar.isVisible()
            assert saved.read_bytes() == raw and window.file_digest == revision
            print("PASS navigation, long filename, linked input, save and explicit confirmation")
        window.new()
        assert window.home.isVisible() and not window.doc
        assert window.home_open.isVisible()
    finally:
        window.hide()


if __name__ == "__main__":
    run()

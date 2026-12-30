"""Check that setup history preserves later inspection edits and their recovery copy."""
import argparse
from hashlib import sha256
import os
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory

os.environ["QT_QPA_PLATFORM"] = "offscreen"
ROOT = Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT / "launch.py"))["verify"]()
sys.path.insert(0, str(ROOT))

from PySide6.QtTest import QTest
from qcam_native.qt_compat import Qt, QtWidgets as W
from qcam_native.recovery import DraftShelf
from qcam_native.workspace import MainWindow
from tests.public_stock import PLATES
from tests.public_variant import wait


def click(button):
    assert button.isVisible() and button.isEnabled(), button.accessibleName()
    QTest.mouseClick(button, Qt.LeftButton)
    QTest.qWait(35)


def exercise(plate, shelf, width, height, views):
    w = MainWindow(reader_python=Path(os.environ["QCAM_READER_PYTHON"]), recovery=shelf.new())
    w.resize(width, height)
    w.show()
    w.activateWindow()
    assert w.open_path(plate, preview=True)
    wait(lambda: not w.job)
    assert w.doc and w.doc.primary.key == PLATES[1][0] and w.brief_active
    original = w.doc.material
    changed = "Al 6061"
    assert changed != original

    def check(material, note):
        assert w.doc.material == material
        assert w.doc.inspection and w.doc.inspection.note == note
        assert w.local_copy and not w.recovery_issue and w._check_current()
        entries, unavailable = shelf.scan()
        assert not unavailable and len(entries) == 1
        assert entries[0].source == PLATES[1][0] and entries[0].note == note

    def edit_note(note):
        click(w.brief_button)
        field = w.brief.quick_note
        field.setFocus()
        field.selectAll()
        QTest.keyClicks(field, note)
        assert w.doc.inspection.note == note
        click(w.edit_setup)

    click(w.edit_setup)
    w.material.setFocus()
    w.material.selectAll()
    QTest.keyClicks(w.material, changed)
    assert w.draft
    assert not w.review_primary.isEnabled()
    click(w.apply_button)
    assert not w.draft and w.doc.material == changed
    edit_note("Check top face")
    click(w.history_button)
    check(original, "Check top face")
    edit_note("Check both faces")
    click(w.redo_button)
    check(changed, "Check both faces")

    click(w.new_button)
    assert w.doc is None and len(w.home.rows) == 1
    click(w.nav["catalog"])
    click(w.nav["setup"])
    assert w.home.rows[0].hasFocus()
    click(w.home.rows[0])
    wait(lambda: not w.job)
    assert w.doc and w.brief_active and w.doc.primary.key == PLATES[1][0]
    check(changed, "Check both faces")
    assert w.brief.quick_note.text() == "Check both faces"
    if views:
        QTest.qWait(50)
        assert w.grab().save(str(views / f"inspection-resumed-{width}.png"))
    assert w.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plate", type=Path)
    parser.add_argument("--views", type=Path)
    args = parser.parse_args()
    if args.views:
        assert not args.views.resolve().is_relative_to(ROOT)
        args.views.mkdir(mode=0o700, exist_ok=True)
    assert "step:" + sha256(args.plate.read_bytes()).hexdigest() == PLATES[1][0]
    app = W.QApplication([])
    for width, height in ((1024, 680), (1440, 900)):
        with TemporaryDirectory() as temp:
            shelf = DraftShelf(Path(temp).resolve() / "Drafts")
            exercise(args.plate, shelf, width, height, args.views)
    print("Setup Undo and Redo preserved later notes and recovered the latest edit at both widths.")


if __name__ == "__main__":
    main()

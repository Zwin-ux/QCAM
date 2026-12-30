"""Verify that filtered CAM rows navigate the original public plate study."""
import argparse
from hashlib import sha256
import os
from pathlib import Path
import runpy
import sys

ROOT = Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT / "launch.py"))["verify"]()
sys.path.insert(0, str(ROOT))

from PySide6.QtTest import QTest
from qcam_native.feature_browser import FeatureBrowser
from qcam_native.qt_compat import Qt, QtWidgets as W
from qcam_native.workspace import MainWindow
from tests.public_cutters import FILES
from tests.public_stock import PLATES
from tests.public_variant import wait
from tests.public_workbench import modal


def indices(table):
    """Check the displayed occurrence number and the internal navigation target."""
    rows = []
    for row in range(table.rowCount()):
        item = table.item(row, 0)
        index = item.data(Qt.UserRole)
        assert type(index) is int and int(item.text()) == index + 1
        rows.append(index)
    assert len(rows) == len(set(rows))
    return rows


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("plate", type=Path)
    parser.add_argument("libraries", type=Path)
    parser.add_argument("--views", type=Path)
    args = parser.parse_args()
    if args.views:
        assert not args.views.resolve().is_relative_to(ROOT)
        args.views.mkdir(mode=0o700)
    source = args.plate.absolute()
    library = args.libraries.absolute() / "Copenhagen.tools"
    raw = source.read_bytes()
    assert "step:" + sha256(raw).hexdigest() == PLATES[1][0]
    assert sha256(library.read_bytes()).hexdigest() == FILES[library.name][0]

    app = W.QApplication([])
    w = MainWindow(reader_python=Path(os.environ["QCAM_READER_PYTHON"]))
    sim = w.simulation

    def capture(widget, name):
        QTest.qWait(50)
        assert widget.isVisible()
        assert widget.width() <= w.width() and widget.height() <= w.height()
        if args.views:
            assert widget.grab().save(str(args.views / f"{name}-{w.width()}.png"))

    def search(dialog, text):
        dialog.table.setFocus()
        QTest.keyClick(dialog.table, Qt.Key_F, Qt.ControlModifier)
        assert dialog.query.hasFocus()
        dialog.query.selectAll()
        QTest.keyClicks(dialog.query, text)

    def cancel(dialog):
        assert isinstance(dialog, FeatureBrowser)
        all_rows = indices(dialog.table)
        assert sorted(all_rows) == list(range(21))
        assert dialog.table.currentRow() >= 0 and all_rows[dialog.table.currentRow()] == 0
        capture(dialog, "features")
        # Digits from an occurrence, coordinate or tool GUID cannot satisfy a library row.
        assert study.choices[0].disk.row == 6
        row_one = [i for i, c in enumerate(study.choices) if c.disk.row == 1]
        assert row_one and 0 not in row_one
        for text, expected in (("row 1", row_one), ("ROW 06 #1", [0]), ("row 6 row 1", []),
                               ("row 0", []), ("row 1 slot", sorted(set(row_one) & set(slots)))):
            search(dialog, text)
            assert sorted(indices(dialog.table)) == expected, (text, indices(dialog.table), expected)
        search(dialog, "no-such-feature")
        assert dialog.table.rowCount() == 0 and not dialog.show_feature.isEnabled()
        QTest.keyClick(dialog.query, Qt.Key_Return)
        assert dialog.isVisible() and dialog.selection is None
        capture(dialog, "unmatched")
        search(dialog, f"#{target + 1}")
        assert indices(dialog.table) == [target]
        QTest.keyClick(dialog.query, Qt.Key_Escape)
        assert not dialog.isVisible() and dialog.result() == W.QDialog.Rejected

    def choose_slot(dialog):
        search(dialog, "sLoT")
        assert sorted(indices(dialog.table)) == slots
        unresolved = dialog.coverage.findText("Unresolved")
        assert unresolved > 0
        dialog.coverage.setCurrentIndex(unresolved)
        assert not dialog.table.rowCount() and not dialog.show_feature.isEnabled()
        dialog.coverage.setCurrentIndex(0)
        filtered = indices(dialog.table)
        assert sorted(filtered) == slots
        assert all("slot" in dialog.table.item(i, 1).text().lower() for i in range(len(slots)))
        row = filtered.index(target)
        assert row != target
        QTest.keyClick(dialog.query, Qt.Key_Down)
        assert dialog.table.hasFocus()
        item = dialog.table.item(row, 0)
        dialog.table.scrollToItem(item)
        position = dialog.table.visualItemRect(item).center()
        assert dialog.table.viewport().rect().contains(position)
        QTest.mouseClick(dialog.table.viewport(), Qt.LeftButton, pos=position)
        assert dialog.table.currentRow() == row and dialog.show_feature.isEnabled()
        capture(dialog, "slots")
        if w.width() == 1024:
            QTest.mouseClick(dialog.show_feature, Qt.LeftButton)
        else:
            QTest.keyClick(dialog.table, Qt.Key_Return)
        assert not dialog.isVisible() and dialog.result() == W.QDialog.Accepted
        assert dialog.selection == target

    def return_to_center(dialog):
        original_rows = indices(dialog.table)
        assert dialog.table.currentRow() >= 0 and original_rows[dialog.table.currentRow()] == target
        search(dialog, "#1")
        assert indices(dialog.table) == [0]  # Exclude numbers 10 to 19.
        QTest.keyClick(dialog.query, Qt.Key_Return)
        assert not dialog.isVisible() and dialog.selection == 0

    def unchanged(index):
        assert sim.active and sim.source is body and sim.study is study
        assert sim.current() == sim.view.index == index
        assert sim.view.study is study
        assert sim.number.text() == f"{index + 1} of 21"
        assert not w.dirty and not w.job

    try:
        w.resize(1024, 680)
        w.show()
        w.activateWindow()
        QTest.qWait(100)
        assert w.open_path(library) and w.open_path(source, preview=True)
        wait(lambda: not w.job)
        body, study = sim.source, sim.study
        assert body.raw == raw and study.source_key == PLATES[1][0]
        assert len(study.choices) == study.simulated == 21 and sim.current() == 0
        slots = [i for i, choice in enumerate(study.choices) if choice.slot]
        assert len(slots) == sum(PLATES[1][4]) == 12 and not study.choices[0].slot
        target = max(slots)
        for width, height in ((1024, 680), (1440, 900)):
            w.resize(width, height)
            w.activateWindow()
            QTest.qWait(100)
            assert (w.width(), w.height()) == (width, height)
            if width == 1440:
                QTest.mouseClick(w.inspector_button, Qt.LeftButton)
                assert not sim.panel.isVisible()
            assert w.cam_button.isEnabled() and w.cam_button.isVisible()
            before = sim.scenes.currentWidget(), sim.slider.value()
            modal(lambda: QTest.mouseClick(w.cam_button, Qt.LeftButton), cancel)
            assert before == (sim.scenes.currentWidget(), sim.slider.value())
            unchanged(0)
            if width == 1024:
                modal(w.browse_features, choose_slot)
            else:
                w.activateWindow()
                w.cam_button.setFocus()
                wait(w.cam_button.hasFocus)
                modal(lambda: QTest.keyClick(w.cam_button, Qt.Key_6, Qt.ControlModifier), choose_slot)
            unchanged(target)
            assert sim.view.isVisible() and sim.study.choices[sim.current()].slot
            capture(w, "selected-slot")
            modal(lambda: QTest.mouseClick(w.cam_button, Qt.LeftButton), return_to_center)
            unchanged(0)
        assert source.read_bytes() == body.raw == raw
        assert sha256(library.read_bytes()).hexdigest() == FILES[library.name][0]
        print("PASS 21 public features, 12 filtered slots, no matches, cancel and exact occurrence navigation")
    finally:
        w.close()
        app.processEvents()


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions")
    main()

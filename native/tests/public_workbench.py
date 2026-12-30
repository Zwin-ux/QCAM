"""Follow the public study through the native header, modal reviews and back."""
import argparse
from hashlib import sha256
import os
from pathlib import Path
import runpy
import sys
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT / "launch.py"))["verify"]()
sys.path.insert(0, str(ROOT))

from PySide6.QtTest import QTest
from qcam_native.navigation import CommandDialog
from qcam_native.qt_compat import Qt, QtCore as C, QtWidgets as W
from qcam_native.workspace import MainWindow
from tests.test_code_panel import require_command_focus
from tests.public_variant import wait
from tests.public_stock import PLATES
from tests.public_cutters import FILES
from tests.public_program import LICENSE, LICENSE_SHA256


def modal(trigger, inspect):
    errors, seen = [], []

    def check():
        dialog = W.QApplication.activeModalWidget()
        if not dialog:
            return
        seen.append(dialog.windowTitle())
        try:
            # Construction can outlast the timer. The modal is already visible
            # while Qt still routes shortcuts to the previous window.
            wait(dialog.isActiveWindow)
            if isinstance(dialog, CommandDialog):
                require_command_focus(dialog)
            inspect(dialog)
        except Exception as error:
            errors.append(error)
        finally:
            if dialog.isVisible():
                with patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Discard):
                    dialog.reject()

    C.QTimer.singleShot(80, check)
    trigger()
    assert len(seen) == 1, seen
    if errors:
        raise errors[0]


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
    original = source.read_bytes()
    assert "step:" + sha256(original).hexdigest() == PLATES[1][0]
    assert sha256(library.read_bytes()).hexdigest() == FILES[library.name][0]
    assert sha256(LICENSE.read_bytes()).hexdigest() == LICENSE_SHA256

    app = W.QApplication([])
    w = MainWindow(reader_python=Path(os.environ["QCAM_READER_PYTHON"]))
    sim = w.simulation

    def capture(widget, name):
        QTest.qWait(60)
        assert widget.width() <= w.width() and widget.height() <= w.height()
        if args.views:
            assert widget.grab().save(str(args.views / f"{name}-{w.width()}.png"))

    def program(dialog):
        panel = dialog.panel
        assert panel.open_path(LICENSE)
        panel.editor.end(False)
        panel.editor.insert(" · review")
        QTest.keyClick(panel.editor, Qt.Key_Return)
        assert panel.dirty() and panel.session.original.data != panel.session.working.data
        assert panel.next_change.isEnabled() and panel.changes[0].line == 1
        panel.original.setFocus()
        assert panel.original.hasFocus()
        QTest.keyClick(panel.original, Qt.Key_F, Qt.ControlModifier)
        assert panel.query.hasFocus() and panel.scope.currentIndex() == 0
        panel.query.setText("Software")
        QTest.keyClick(panel.query, Qt.Key_Return)
        assert panel.original.textCursor().selectedText() == "Software"
        capture(dialog, "mill")
        QTest.keyClick(panel.query, Qt.Key_Escape)
        assert dialog.isVisible() and not panel.search_bar.isVisible() and panel.original.hasFocus()
        QTest.mouseClick(panel.next_change, Qt.LeftButton)
        assert panel.session.selection == 1
        QTest.mouseClick(panel.digest_button, Qt.LeftButton)
        assert panel.digest_details.isVisible()
        capture(dialog, "changes")
        with patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Cancel) as ask:
            QTest.keyClick(panel.editor, Qt.Key_Escape)
            assert dialog.isVisible() and panel.dirty()
            assert ask.call_count == 1 and ask.call_args.args[-1] == W.QMessageBox.Cancel
        with patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Discard):
            QTest.mouseClick(dialog.close_button, Qt.LeftButton)
        assert not dialog.isVisible()

    def sketch(dialog):
        panel = dialog.panel
        assert panel.sketch.original == panel.sketch.entities and not panel.dirty()
        capture(dialog, "sketch")
        pixel = panel.canvas.to_screen((24, 31)).toPoint()
        QTest.mouseClick(panel.canvas, Qt.LeftButton, pos=pixel)
        assert panel.diameter.isVisible() and panel.diameter.value() == 14
        panel.diameter.setFocus()
        panel.diameter.selectAll()
        QTest.keyClicks(panel.diameter, "15")
        assert panel.dirty() and not panel.sketch.dirty and not panel.review.isEnabled()
        with patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Cancel) as ask:
            dialog.close()
            assert dialog.isVisible() and ask.call_count == 1 and panel.dirty()
        QTest.mouseClick(panel.canvas, Qt.LeftButton, pos=panel.canvas.to_screen((24, 0)).toPoint())
        assert panel.diameter.value() == 15 and panel.diameter.isVisible()
        QTest.mouseClick(panel.apply_diameter_button, Qt.LeftButton)
        assert panel.review.isEnabled() and panel.dirty()
        panel.diameter.setValue(16)
        assert not panel.review.isEnabled() and not panel.undo_button.isEnabled()
        QTest.mouseClick(panel.delete_button, Qt.LeftButton)
        assert panel.diameter.value() == 15 and panel.review.isEnabled()
        capture(dialog, "diameter")

        def variant(edit):
            wait(lambda: not edit.job)
            assert edit.result and edit.record["after_mm"] == 15
            assert edit.view.study is edit.result[1] and edit.view.study is not sim.study
            assert edit.view.study.library is sim.study.library
            capture(edit, "enlargement")

            def inspect_cutters(choices):
                assert "15 mm" in " ".join(label.text() for label in choices.findChildren(W.QLabel))
                assert edit.result[0].key[5:17] in " ".join(label.text() for label in choices.findChildren(W.QLabel))

            modal(lambda: QTest.mouseClick(edit.inspect, Qt.LeftButton), inspect_cutters)

        modal(lambda: QTest.mouseClick(panel.review, Qt.LeftButton), variant)
        assert panel.dirty() and panel.sketch.enlargement() == (0, 15) and dialog.isVisible()
        assert panel.dirty()
        with patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Cancel):
            dialog.close()
            assert dialog.isVisible() and panel.dirty()
        panel.sketch.undo()
        assert not panel.dirty()
        dialog.reject()

    def choices(dialog):
        assert dialog.table.rowCount() == len(sim.library.rows)
        assert sim.study.choices[0].disk.guid in dialog.detail.toPlainText()
        capture(dialog, "cutters")
        QTest.keyClick(dialog.table, Qt.Key_Escape)

    try:
        w.resize(1024, 680)
        w.show()
        w.activateWindow()
        QTest.qWait(100)
        assert w.mill_button.isVisible() and not w.sketch_button.isVisible()
        assert w.open_path(library) and w.open_path(source, preview=True)
        wait(lambda: not w.job)
        study, body = sim.study, sim.source
        assert len(study.choices) == 21 and sim.current() == 0 and sim.stock.available
        for width, height in ((1024, 680), (1440, 900)):
            w.resize(width, height)
            w.activateWindow()
            QTest.qWait(100)
            assert w.width() == width and w.height() == height
            assert w.sketch_button.isVisible() and w.mill_button.isVisible()
            assert w.inspector_button.isChecked()
            capture(w, "workspace")
            modal(lambda: QTest.mouseClick(sim.why, Qt.LeftButton), choices)
            QTest.mouseClick(w.inspector_button, Qt.LeftButton)
            assert not sim.panel.isVisible()
            capture(w, "canvas")
            for key, button, check in ((Qt.Key_4, w.mill_button, program),
                                       (Qt.Key_5, w.sketch_button, sketch)):
                w.activateWindow()
                button.setFocus()
                wait(lambda: button.hasFocus())
                if width == 1024:
                    modal(lambda: QTest.mouseClick(button, Qt.LeftButton), check)
                else:
                    modal(lambda: QTest.keyClick(button, key, Qt.ControlModifier), check)
                assert sim.study is study and sim.source is body and sim.current() == 0
                assert not w.dirty and not sim.panel.isVisible()
            QTest.mouseClick(w.inspector_button, Qt.LeftButton)
        other = args.libraries.absolute() / "Langmuir.json"
        assert sha256(other.read_bytes()).hexdigest() == FILES[other.name][0]
        assert w.open_path(other)
        wait(lambda: not w.job)

        def profile(dialog):
            assert dialog.profile.isVisible()
            assert dialog.profile.segments == sim.study.choices[sim.current()].disk.segments
            capture(dialog, "holder")

        sim.jump(next(i for i, c in enumerate(sim.study.choices) if c.disk and c.disk.segments))
        modal(lambda: QTest.mouseClick(sim.why, Qt.LeftButton), profile)
        assert source.read_bytes() == body.raw == original
        assert sha256(LICENSE.read_bytes()).hexdigest() == LICENSE_SHA256
        print("PASS native header, inspector, linked views, cancel and deliberate discard at both sizes")
    finally:
        w.close()
        app.processEvents()


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions")
    main()

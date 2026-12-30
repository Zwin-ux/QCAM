"""Offscreen pointer and keyboard checks for the real Plate comparison dialog."""
import argparse
import os
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    assert os.environ.get("QT_QPA_PLATFORM") == "offscreen"
    runpy.run_path(str(ROOT / "launch.py"))["verify"]()
sys.path.insert(0, str(ROOT))

from PySide6.QtTest import QTest
from qcam_core import plate_difference, plate_history
from qcam_native.navigation import CommandDialog
from qcam_native.plate_difference import PlateDifferenceDialog
from qcam_native.plate_panel import PlateDialog
from qcam_native.qt_compat import Qt, QtCore as C, QtWidgets as W
from qcam_native.recovery import DraftShelf
from qcam_native.workspace import MainWindow
from tests.test_code_panel import modals
from tests.public_plate_difference import ANNULUS, STRIP, bore, check_result, verify_files


WIDTHS = {1024: 680, 1440: 900}
QUERIES = ("compare edits", "material changes")


def wait(predicate, message="Qt state did not settle", seconds=25):
    end = monotonic() + seconds
    while not predicate():
        assert monotonic() < end, message
        QTest.qWait(12)


def click(control, point=None):
    assert control.isEnabled() and control.isVisible(), control.accessibleName()
    QTest.mouseClick(control, Qt.LeftButton, pos=control.rect().center() if point is None else point)


def key(control, code, modifiers=Qt.NoModifier):
    QTest.keyClick(control, code, modifiers)


def active_dialog(kind):
    active = W.QApplication.activeModalWidget()
    return active if isinstance(active, kind) else None


def modal(trigger, kind, inspect):
    """Run a bounded callback inside the event loop entered by an actual action."""
    errors, seen = [], []

    def check():
        dialog = active_dialog(kind)
        if dialog is None:
            return
        seen.append(dialog)
        try:
            wait(dialog.isActiveWindow, f"{kind.__name__} did not activate")
            inspect(dialog)
        except Exception as error:
            errors.append(error)
        finally:
            if dialog.isVisible():
                with patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Discard):
                    dialog.reject()

    timer = C.QTimer()
    timer.setSingleShot(True)
    timer.timeout.connect(check)
    timer.start(75)
    try:
        trigger()
    finally:
        timer.stop()
    if errors:
        raise errors[0]
    assert len(seen) == 1, (kind.__name__, seen)


class Check:
    def __init__(self, folder):
        self.folder = folder
        self.focus_restores = 0

    def focus(self, owner, control):
        if not owner.isActiveWindow():
            # Offscreen owners occasionally need explicit reactivation after a modal.
            self.focus_restores += 1
            owner.activateWindow()
        if not control.hasFocus():
            control.setFocus()
        wait(lambda: owner.isActiveWindow() and control.hasFocus(),
             f"Could not focus {control.accessibleName()}", 3)

    def capture(self, widget, stem, width):
        QTest.qWait(30)
        assert widget.width() <= width and widget.height() <= WIDTHS[width], widget.size()
        if self.folder is not None:
            path = self.folder / f"{stem}-{width}.png"
            assert not path.exists()
            assert widget.grab().save(str(path)) and path.stat().st_size > 0

    def query(self, palette, plate, phrase, *, expected):
        # Allow a newly opened modal to acquire focus. Never assign focus to its editor.
        assert W.QApplication.activeModalWidget() is palette
        if not palette.isActiveWindow():
            self.focus_restores += 1
            palette.activateWindow()
        wait(palette.query.hasFocus, "Command input did not receive focus", 3)
        assert all(button.isVisible() and button.isEnabled() for _, button, _ in palette.entries)
        palette.query.clear()
        QTest.keyClicks(palette.query, phrase)
        rows = [palette.entries[palette.results.item(i).data(Qt.UserRole)]
                for i in range(palette.results.count())]
        if expected:
            assert len(rows) == 1 and rows[0][1:] == (plate.compare_button, "Plate"), rows
            assert palette.results.currentRow() == 0
        else:
            assert not rows and all(button is not plate.compare_button for _, button, _ in palette.entries)

    def search(self, plate, inspect, *following):
        focusable = plate.preview if plate.preview_button.isChecked() else plate.canvas
        if not focusable.isEnabled():
            focusable = plate.compare_button if plate.compare_button.isEnabled() else plate.cancel_button
        self.focus(plate, focusable)
        # Plate opens a comparison after CommandDialog.exec() has returned.
        # Watch the whole key action, including any unexpected additional modal.
        modals(lambda: key(focusable, Qt.Key_K, Qt.ControlModifier), (CommandDialog, inspect), *following)

    def unavailable(self, plate):
        def inspect(palette):
            for phrase in QUERIES:
                self.query(palette, plate, phrase, expected=False)
            key(palette.query, Qt.Key_Escape)

        self.search(plate, inspect)

    def keyboard(self, plate, phrase, inspect):
        def run(palette):
            for query in QUERIES:
                self.query(palette, plate, query, expected=True)
            self.query(palette, plate, phrase, expected=True)
            key(palette.query, Qt.Key_Return)

        self.search(plate, run, (PlateDifferenceDialog, inspect))

    def stale_command(self, plate):
        def inspect(palette):
            self.query(palette, plate, QUERIES[0], expected=True)
            # The children reached by a captured Commands row belong to the old cursor visit.
            prior = plate.history
            plate.seek(1)
            plate.seek(2)
            assert plate.history is not prior and plate.history.current is prior.current

            key(palette.query, Qt.Key_Return)

        self.search(plate, inspect)
        assert active_dialog(PlateDialog) is plate
        assert plate.compare_button.isEnabled() and plate.history.cursor == 2

    def type_edit(self, plate, value):
        self.focus(plate, plate.amount)
        plate.amount.selectAll()
        QTest.keyClicks(plate.amount, value)
        assert plate.amount.hasAcceptableInput() and plate.apply_button.isEnabled()
        assert plate._pending()

    def build(self, plate):
        target = plate.state.study.choices.index(bore(plate.state.study))
        select(plate, target)
        self.type_edit(plate, "15")
        click(plate.apply_button)
        wait(lambda: not plate.job, "Bore rebuild did not finish")
        assert plate.history.cursor == 1, plate.message.text()
        select(plate, "+Y")
        self.type_edit(plate, "2")
        assert not plate.compare_button.isEnabled()
        self.unavailable(plate)
        assert plate._pending() and plate.amount.value() == 2.
        begun, release, finished = Event(), Event(), Event()
        apply = plate_history.History.apply

        def held(history, *args, **kwargs):
            begun.set()
            try:
                assert release.wait(10), "Rebuild gate was not released"
                return apply(history, *args, **kwargs)
            finally:
                finished.set()

        with patch.object(plate_history.History, "apply", new=held):
            click(plate.apply_button)
            try:
                wait(begun.is_set, "Side rebuild did not start")
                assert plate.job is not None and not plate.compare_button.isEnabled()
                self.unavailable(plate)
            finally:
                release.set()
                wait(finished.is_set, "Gated rebuild did not finish")
            wait(lambda: not plate.job)
        assert plate.history.cursor == 2 and plate.state is plate.history.current, plate.message.text()
        assert plate.canvas.study is plate.state.study and plate.target == "+Y"

    def return_focus(self, owner):
        wait(owner.isVisible)
        assert W.QApplication.activeModalWidget() is owner
        if not owner.isActiveWindow():
            self.focus(owner, owner.compare_button)
        assert owner.compare_button.hasFocus(), W.QApplication.focusWidget()

    def exercise(self, plate, width):
        host = plate.sim.host
        original = host_state(host)
        assert plate.history.cursor == 0 and not plate.compare_button.isEnabled()
        self.unavailable(plate)
        self.build(plate)
        assert plate.compare_button.isVisible() and plate.compare_button.isEnabled()
        assert plate.compare_button.text() == "Compare edits…"
        assert plate.compare_button.focusPolicy() != Qt.NoFocus
        click(plate.undo)
        click(plate.undo)
        assert plate.history.cursor == 0 and plate.redo.isEnabled()
        self.unavailable(plate)
        click(plate.redo)
        click(plate.redo)
        self.stale_command(plate)
        plate.compare_button.hide()
        try:
            self.unavailable(plate)
        finally:
            plate.compare_button.show()
        click(plate.canvas.cameras["Plan"])
        self.focus(plate, plate.canvas)
        key(plate.canvas, Qt.Key_Home)
        click(plate.canvas.cameras["Plan"])
        select(plate, "+Y")

        if width == 1440:
            size = plate.size()
            for edge, inspector_width in ((1099, 254), (1100, 278)):
                before = plate_state(plate)
                plate.resize(edge, size.height())
                QTest.qWait(30)
                assert plate.width() == edge and plate.inspector.width() == inspector_width
                assert plate.compare_button.isVisible() and plate_state(plate) == before
            plate.resize(size)

        saved = plate_state(plate)
        self.capture(plate, "plate-before", width)
        modal(lambda: click(plate.compare_button), PlateDifferenceDialog,
              lambda dialog: self.inspect(dialog, plate, width))
        self.return_focus(plate)
        assert plate_state(plate) == saved
        self.capture(plate, "plate-return", width)

        click(plate.preview_button)
        assert plate.preview_button.isChecked() and plate.views.currentWidget() is plate.preview
        assert plate.inspector.isVisible()
        click(plate.inspect_toggle)
        assert not plate.inspector.isVisible() and plate.compare_button.isEnabled()
        saved_stock = plate_state(plate)
        self.keyboard(plate, QUERIES[width == 1440],
                      lambda dialog: self.stock_context(dialog, plate, width))
        self.return_focus(plate)
        assert plate_state(plate) == saved_stock
        click(plate.preview_button)
        click(plate.inspect_toggle)
        assert plate_state(plate) == saved

        self.cancel_or_invalidate(plate, width, stale=False)
        assert plate_state(plate) == saved
        self.cancel_or_invalidate(plate, width, stale=True)
        assert plate_state(plate) == saved
        if width == 1440:
            self.close_and_reopen(plate)
            assert plate_state(plate) == saved

        self.keyboard(plate, QUERIES[width == 1024],
                      lambda dialog: self.retry(dialog, plate))
        self.return_focus(plate)
        assert plate_state(plate) == saved and host_state(host) == original
        print(f"PASS offscreen Plate compare {width}×{WIDTHS[width]} with owner unchanged",
              flush=True)

    def long_plate(self, plate):
        self.build(plate)
        assert plate.state.study.simulated == 69
        before = plate_state(plate)

        def inspect(dialog):
            ready(dialog, plate, 0)
            summary = " ".join(visible_labels(dialog))
            assert "69" in summary and dialog.view.regions.count() == 3
            self.capture(dialog, "long-mixed", 1440)
            click(dialog.close_button)

        modal(lambda: click(plate.compare_button), PlateDifferenceDialog, inspect)
        self.return_focus(plate)
        assert plate_state(plate) == before
        print("PASS offscreen long Plate mixed result with 69 covered openings", flush=True)

    def inspect(self, dialog, plate, width):
        result = ready(dialog, plate, 0)
        view = dialog.view
        assert dialog.baseline.count() == 2 and view.regions.count() == 3
        assert "original" in dialog.baseline.currentText().lower()
        summary = " ".join(visible_labels(dialog)).lower()
        for name in ("copenhagen", "21", "added", "removed", "net", "mm³"):
            assert name in summary, (name, summary)
        assert result is view.result
        assert callable(dialog.result) and isinstance(dialog.result(), int)
        assert all(control.isVisible() for control in
                   (dialog.baseline, view.regions, view.canvas, view.detail, dialog.close_button))
        assert view.width() >= 650 and view.height() >= 345, view.size()
        self.capture(dialog, "mixed", width)
        assert [b.text() for b in view.layers.values()] == ["Changes", "Before", "After", "Overlay"]
        self.focus(dialog, view.layers["before"])
        key(view.layers["before"], Qt.Key_Return)
        assert view.canvas.layer == "before" and view.layers["before"].isChecked()
        self.capture(dialog, "before-body", width)
        click(view.layers["after"])
        assert view.canvas.layer == "after" and view.layers["after"].isChecked()
        self.capture(dialog, "after-body", width)
        click(view.layers["overlay"])
        assert view.canvas.layer == "overlay" and view.result is result and dialog.measurement is result
        self.capture(dialog, "body-overlay", width)

        self.focus(dialog, view.regions)
        key(view.regions, Qt.Key_Down)
        assert view.canvas.layer == "changes" and view.layers["changes"].isChecked()
        assert view.regions.currentIndex() == 1 and "added" in view.regions.currentText().lower()
        self.focus(dialog, view.canvas)
        key(view.canvas, Qt.Key_4)
        assert view.cameras["YZ"].isChecked()
        key(view.canvas, Qt.Key_F)
        self.capture(dialog, "added-strip", width)

        click(view.regions)
        wait(view.regions.view().isVisible)
        key(view.regions.view(), Qt.Key_Down)
        key(view.regions.view(), Qt.Key_Return)
        wait(lambda: W.QApplication.activePopupWidget() is None)
        assert view.regions.currentIndex() == 2 and "removed" in view.regions.currentText().lower()
        self.focus(dialog, view.canvas)
        key(view.canvas, Qt.Key_4)
        key(view.canvas, Qt.Key_F)
        assert view.cameras["YZ"].isChecked()
        detail = " ".join(visible_labels(view)).lower()
        for name in ("before", "after", "x", "y", "z"):
            assert name in detail, (name, detail)
        self.capture(dialog, "removed-ring", width)
        click(view.cameras["Iso"])
        assert view.cameras["Iso"].isChecked()
        middle = view.canvas.rect().center()
        QTest.mousePress(view.canvas, Qt.LeftButton, pos=middle)
        QTest.mouseMove(view.canvas, middle + C.QPoint(41, 24), 25)
        QTest.mouseRelease(view.canvas, Qt.LeftButton, pos=middle + C.QPoint(41, 24))
        assert not any(button.isChecked() for name, button in view.cameras.items()
                       if name in ("Iso", "XY", "XZ", "YZ"))
        key(view.canvas, Qt.Key_4)
        assert view.cameras["YZ"].isChecked()
        key(view.canvas, Qt.Key_Home)
        assert view.regions.currentIndex() == 2 and view.result is result

        size = dialog.size()
        dialog.resize(size.width() - 35, size.height() - 20)
        QTest.qWait(30)
        assert view.regions.currentIndex() == 2 and view.result is result
        dialog.resize(size)

        self.focus(dialog, dialog.baseline)
        click(dialog.baseline)
        assert W.QApplication.activePopupWidget() is not None
        key(dialog.baseline.view(), Qt.Key_Escape)
        wait(lambda: W.QApplication.activePopupWidget() is None)
        assert dialog.isVisible() and dialog.baseline.currentData() == 0 and dialog.measurement is result
        self.focus(dialog, dialog.baseline)
        key(dialog.baseline, Qt.Key_Down)
        assert dialog.baseline.currentData() == 1
        assert not dialog.measurement and not view.result
        previous = ready(dialog, plate, 1)
        assert previous is not result and view.regions.count() == 2
        assert "previous" in dialog.baseline.currentText().lower()
        self.capture(dialog, "previous", width)
        self.focus(dialog, dialog.baseline)
        seen = set()
        for _ in range(40):
            control = W.QApplication.focusWidget()
            seen.add(control)
            key(control, Qt.Key_Tab)
            if W.QApplication.focusWidget() is dialog.baseline:
                break
        assert {dialog.baseline, view.regions, view.canvas, dialog.close_button} <= seen
        if width == 1024:
            click(dialog.close_button)
        else:
            key(W.QApplication.focusWidget(), Qt.Key_Escape)
        assert not dialog.isVisible()

    def stock_context(self, dialog, plate, width):
        ready(dialog, plate, 0)
        assert plate.preview_button.isChecked() and not plate.inspector.isVisible()
        assert plate.preview.study is plate.state.study and plate.preview.fraction == 1.
        self.capture(dialog, "final-stock-context", width)
        click(dialog.close_button)

    def cancel_or_invalidate(self, plate, width, *, stale):
        completed, release, returned = Event(), Event(), Event()
        compare = plate_difference.compare

        def delayed(*args, **kwargs):
            try:
                answer = compare(*args, **kwargs)
                completed.set()
                assert release.wait(10), "Reader result gate was not released"
                return answer
            finally:
                returned.set()

        def inspect(dialog):
            try:
                wait(completed.is_set, "The real Boolean did not complete")
                assert dialog.job is not None and dialog.measurement is None and dialog.view.result is None
                assert dialog.cancel_button.isEnabled() and dialog.cancel_button.isVisible()
                if stale:
                    # Keep the exact result and ticket but invalidate its review generation.
                    host = plate.sim.host
                    with patch.object(host, "generation", host.generation + 1):
                        release.set()
                        wait(lambda: dialog.job is None)
                        assert dialog.measurement is None and dialog.view.result is None
                else:
                    if width == 1024:
                        click(dialog.cancel_button)
                    else:
                        key(dialog, Qt.Key_Escape)
                    assert dialog.isVisible()
                    release.set()
                    wait(lambda: dialog.job is None)
                    assert dialog.measurement is None and dialog.view.result is None
                    assert "cancel" in " ".join(visible_labels(dialog)).casefold()
                    assert dialog.retry_button.isVisible() and dialog.retry_button.isEnabled()
                    click(dialog.retry_button)
                    ready(dialog, plate, 0)
                    assert dialog.measurement is not None and dialog.view.result is dialog.measurement
            finally:
                release.set()
                wait(returned.is_set, "Gated comparison did not return")
            click(dialog.close_button)

        with patch.object(plate_difference, "compare", side_effect=delayed) as invoked:
            modal(lambda: click(plate.compare_button), PlateDifferenceDialog, inspect)
            assert invoked.call_count == (1 if stale else 2)
        self.return_focus(plate)

    def retry(self, dialog, plate):
        ready(dialog, plate, 0)
        key(dialog, Qt.Key_Escape)
        assert not dialog.isVisible()

    def close_and_reopen(self, plate):
        completed, release, returned = Event(), Event(), Event()
        compare = plate_difference.compare
        first = True

        def delayed(*args, **kwargs):
            nonlocal first
            if not first:
                return compare(*args, **kwargs)
            first = False
            try:
                result = compare(*args, **kwargs)
                completed.set()
                assert release.wait(10), "Closed comparison did not release its reply"
                return result
            finally:
                returned.set()

        def close_busy(dialog):
            wait(completed.is_set, "Real comparison did not produce a late reply")
            assert dialog.job is not None and dialog.measurement is None
            dialog.close()
            assert not dialog.isVisible()

        def reopened(dialog):
            release.set()
            wait(returned.is_set, "Closed comparison reply did not return")
            self.retry(dialog, plate)

        with patch.object(plate_difference, "compare", side_effect=delayed) as invoked:
            try:
                modal(lambda: click(plate.compare_button), PlateDifferenceDialog, close_busy)
                self.return_focus(plate)
                modal(lambda: click(plate.compare_button), PlateDifferenceDialog, reopened)
                assert invoked.call_count == 2
            finally:
                release.set()
                wait(returned.is_set)
        self.return_focus(plate)


def select(plate, value):
    item = plate.items[value]
    plate.tree.scrollToItem(item)
    click(plate.tree.viewport(), plate.tree.visualItemRect(item).center())
    assert plate.target == value and plate.tree.currentItem() is item


def visible_labels(widget):
    return (text for label in widget.findChildren(W.QLabel) if label.isVisible()
            for text in (label.text(), label.accessibleName()) if text)


def ready(dialog, plate, baseline):
    wait(lambda: dialog.job is None,
         f"Comparison for baseline {baseline} did not finish")
    assert dialog.baseline.currentData() == baseline
    assert dialog.measurement is not None, dialog.status.accessibleName() or dialog.status.text()
    result = dialog.measurement
    assert dialog.view.result is result
    check_result(result, plate.history.states[baseline], plate.state,
                 STRIP, ANNULUS if baseline == 0 else 0.)
    return result


def host_state(host):
    sim = host.simulation
    assert sim.active and not sim.timer.isActive()
    return (host.doc, host.generation, host.review_epoch, sim.source, sim.study,
            sim.library, sim.current(), sim.slider.value(), host.dirty)


def plate_state(plate):
    return (id(plate.history), id(plate.state), id(plate.saved), plate_history.pack(plate.history),
            plate.dirty(), plate.target, plate.timeline.currentRow(), plate.amount.value(),
            plate._pending(), plate.canvas.camera_pose(), id(plate.canvas.study),
            plate.inspector.isVisible(), plate.views.currentWidget(),
            plate.preview.camera_pose() if plate.preview_button.isChecked() else None)


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("long", type=Path)
    parser.add_argument("short", type=Path)
    parser.add_argument("library_folder", type=Path)
    parser.add_argument("--views", type=Path)
    args = parser.parse_args()
    paths = (args.long.resolve(), args.short.resolve(), args.library_folder.resolve() / "Copenhagen.tools")
    verify_files(paths)
    if args.views is not None:
        args.views = args.views.resolve()
        assert not args.views.is_relative_to(ROOT)
        args.views.mkdir(mode=0o700)
    started = monotonic()
    app = W.QApplication([])
    check = Check(args.views)
    try:
        with TemporaryDirectory(prefix="qcam-plate-difference-profile-") as profile:
            shelf = DraftShelf(Path(profile).resolve() / "Drafts")
            window = MainWindow(reader_python=Path(os.environ["QCAM_READER_PYTHON"]).absolute(),
                                recovery=shelf.new())
            try:
                for width, height in WIDTHS.items():
                    window.resize(width, height)
                    window.show()
                    check.focus(window, window.commands)
                    assert window.size() == C.QSize(width, height)
                    assert window.open_path(paths[2]) and window.open_path(paths[1], preview=True)
                    wait(lambda: window.job is None, "Original automatic study did not finish")
                    sim = window.simulation
                    assert sim.active and not sim.timer.isActive() and sim.study.simulated == 21
                    original = host_state(window)
                    if width == 1440:
                        for edge, rail in ((1149, 52), (1150, 72)):
                            window.resize(edge, height)
                            QTest.qWait(25)
                            assert window.width() == edge and window.rail.width() == rail
                            assert host_state(window) == original
                        window.resize(width, height)
                    modal(lambda: click(window.plate_button), PlateDialog,
                          lambda plate: check.exercise(plate, width))
                    assert W.QApplication.activeModalWidget() is None and host_state(window) == original
                assert window.open_path(paths[0], preview=True)
                wait(lambda: window.job is None, "Long plate automatic study did not finish")
                original = host_state(window)
                modal(lambda: click(window.plate_button), PlateDialog, check.long_plate)
                assert W.QApplication.activeModalWidget() is None and host_state(window) == original
            finally:
                with patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Discard):
                    window.close()
                app.processEvents()
    finally:
        verify_files(paths)
    print(f"PASS offscreen Plate difference ({monotonic() - started:.1f} s), "
          f"explicit owner reactivations {check.focus_restores}", flush=True)


if __name__ == "__main__":
    main()

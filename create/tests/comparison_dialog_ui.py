"""Offscreen comparison details lifetime check with no CAD worker or renderer."""

import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch


def run(adjacent=False):
    from PySide6 import QtCore as C, QtWidgets as W
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from shiboken6 import isValid

    import design_plan
    from studio.design_comparison import Comparison, seat_view
    from studio.design_pair import Pair, Snapshot
    from test_design_changes import blank, plan, slot

    plate = blank(width=100, height=60, depth=8, radius=0)
    snapshots = [
        Snapshot(name, design_plan.dumps(plan(plate, slot(length=length))))
        for name, length in (("Plate 36", 36), ("Plate 44", 44))
    ]
    pair = Pair(*snapshots)
    pages = W.QStackedWidget()
    page = W.QWidget()
    page.owner = SimpleNamespace(assembly_display=None, pages=pages)
    page.asset = page.review = None
    page.open_button = W.QPushButton("Open design", page)
    pages.addWidget(page)

    def ready_review(width, height):
        review = Comparison(page, pair, saved=True)
        page.review = review
        review.report = {
            "material": {
                "added": {"bounds_mm": None, "volume_mm3": 0},
                "removed": {"bounds_mm": [-22, -5, 0, 22, 5, 8], "volume_mm3": 640},
            },
            "before": {"plan": "a" * 64, "step": "b" * 64},
            "after": {"plan": "c" * 64, "step": "d" * 64},
        }
        pages.addWidget(review)
        pages.setCurrentWidget(review)
        pages.resize(width, height)
        pages.show()
        pages.activateWindow()
        QTest.qWait(15)
        assert pages.currentWidget() is review
        return review

    if adjacent:
        adjacent_dialogs(ready_review, page, seat_view)
        return

    for width, height in ((1024, 680), (1440, 900)):
        review = ready_review(width, height)
        seen = []

        def interact(action):
            dialog = W.QApplication.activeModalWidget()
            try:
                assert dialog is not None and dialog.parentWidget() is review
                assert dialog.windowTitle() == "Comparison details"
                tabs = dialog.findChild(W.QTabWidget)
                assert tabs.count() == 3
                assert "640 mm³" in tabs.widget(0).toPlainText()
                assert "36 mm" in tabs.widget(1).toPlainText()
                assert "44 mm" in tabs.widget(2).toPlainText()
                seen.append(dialog)
                if action == "done":
                    (done,) = dialog.findChildren(W.QPushButton)
                    assert done.accessibleName() == "Done"
                    QTest.mouseClick(done, Qt.LeftButton)
                elif action == "escape":
                    QTest.keyClick(dialog, Qt.Key_Escape)
                else:
                    # Delete the parent while the nested modal loop is still running.
                    review.deleteLater()
            except Exception as exc:
                seen.append(exc)
                if dialog is not None and isValid(dialog):
                    dialog.reject()

        def timeout():
            dialog = W.QApplication.activeModalWidget()
            if dialog is not None:
                seen.append(AssertionError("Comparison details did not close"))
                dialog.reject()

        guard = C.QTimer()
        guard.setSingleShot(True)
        guard.timeout.connect(timeout)
        for action in ("done", "escape", "owner"):
            seen.clear()
            guard.start(1500)
            C.QTimer.singleShot(0, lambda action=action: interact(action))
            review.show_details()
            guard.stop()
            C.QCoreApplication.sendPostedEvents(None, C.QEvent.DeferredDelete)
            for result in seen:
                if isinstance(result, Exception):
                    raise result
            assert len(seen) == 1 and not isValid(seen[0]), (width, action)
            assert W.QApplication.activeModalWidget() is None
            assert isValid(review) == (action != "owner"), (width, action)
            assert pages.currentWidget() is (page if action == "owner" else review), (width, action)
        page.review = None
        print(f"{width} comparison details closed with Done, Escape, and owner teardown")


def adjacent_dialogs(ready_review, page, seat_view):
    from PySide6 import QtCore as C, QtWidgets as W
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from shiboken6 import isValid

    class SeatDialog(W.QDialog):
        # Use a real disposable Qt dialog. The renderer and seat data are irrelevant here.
        def __init__(self, parent, *_):
            super().__init__(parent)
            self.chooser = W.QComboBox(self)
            self.chooser.addItems(["Opening 1", "Opening 2"])

    for kind in ("seat", "step"):
        for owner_teardown in (False, True):
            review = ready_review(1440, 900)
            page.review = review
            called = []
            seen = []

            def interact():
                dialog = W.QApplication.activeModalWidget()
                try:
                    assert dialog is not None and dialog.parentWidget() is review
                    seen.append(dialog)
                    if owner_teardown:
                        review.deleteLater()
                    elif kind == "seat":
                        dialog.chooser.setCurrentIndex(1)
                        dialog.accept()
                    else:
                        (choose,) = [
                            button for button in dialog.buttons() if button.text() == "Choose location…"
                        ]
                        QTest.mouseClick(choose, Qt.LeftButton)
                except Exception as exc:
                    seen.append(exc)
                    if dialog is not None and isValid(dialog):
                        dialog.reject()

            def timeout():
                dialog = W.QApplication.activeModalWidget()
                seen.append(AssertionError(f"{kind} dialog did not close"))
                if dialog is not None:
                    dialog.reject()

            timer = C.QTimer()
            timer.setSingleShot(True)
            timer.timeout.connect(timeout)
            timer.start(1500)
            C.QTimer.singleShot(0, interact)
            if kind == "seat":
                review.seats = [object()]
                review.seat_index = 0
                review.seat_scope = ""
                review.seat_button = W.QPushButton(review.scroll.viewport())
                review.report["inspection"] = {"sections": {}}
                review.ensure = lambda _request: None
                review.update_seat_readout = lambda: called.append(review.seat_index)
                with patch.object(seat_view, "Inspection", SeatDialog):
                    review.inspect_seat()
                assert called == ([] if owner_teardown else [1])
            else:
                accepted = review._confirm_step_export("A Baseline", "Plate 36", "b" * 64, None, 100)
                assert accepted is not owner_teardown
            timer.stop()
            C.QCoreApplication.sendPostedEvents(None, C.QEvent.DeferredDelete)
            for result in seen:
                if isinstance(result, Exception):
                    raise result
            assert len(seen) == 1 and not isValid(seen[0]), (kind, owner_teardown)
            assert isValid(review) is not owner_teardown
            assert W.QApplication.activeModalWidget() is None
            if isValid(review):
                review.close()
                review.deleteLater()
                C.QCoreApplication.sendPostedEvents(None, C.QEvent.DeferredDelete)
            page.review = None
        print(f"1440 {kind} handled acceptance and owner teardown")


def main():
    if not __debug__:
        raise SystemExit("Run with assertions enabled.")
    if sys.argv[1:] not in ([], ["--adjacent"]):
        raise SystemExit("Usage: comparison_dialog_ui.py [--adjacent]")
    root = Path(__file__).resolve().parents[1]
    sys.path[:0] = [str(root), str(root / "engine"), str(root / "tests")]
    from studio import launch

    os.umask(0o077)
    with TemporaryDirectory(prefix="qcam-dialog-check-") as scratch:
        os.environ.clear()
        os.environ.update(
            HOME=scratch,
            TMPDIR=scratch,
            PATH=os.defpath,
            LANG="en_US.UTF-8",
            QT_QPA_PLATFORM="offscreen",
            XDG_CONFIG_HOME=scratch,
            XDG_CACHE_HOME=scratch,
        )
        guard = launch.quiet_guard()
        try:
            application = launch.setup()
            run(adjacent="--adjacent" in sys.argv)
            application.quit()
        finally:
            os.close(guard)


if __name__ == "__main__":
    main()

"""Check Machine projections and command search with the pinned public references."""
import argparse
from math import isclose, pi
import os
from pathlib import Path
import runpy
import sys
from time import monotonic

ROOT = Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT / "launch.py"))["verify"]()
sys.path.insert(0, str(ROOT))

from PySide6.QtTest import QTest
from qcam_native.navigation import CommandDialog
from qcam_native.qt_compat import Qt, QtCore as C, QtGui as G, QtWidgets as W
from qcam_native.review_window import ReviewWindow
from qcam_native.workspace import MainWindow


PROJECTIONS = ("Iso", "XY", "XZ", "YZ")


def wait_for(predicate):
    deadline = monotonic() + 2
    while not predicate():
        assert monotonic() < deadline, "Timed out waiting for the offscreen window to take focus."
        QTest.qWait(15)


def commands(host, focus, inspect):
    # Offscreen Qt may leave the parent inactive after a palette closes.
    host.activateWindow()
    focus.setFocus()
    wait_for(lambda: host.isActiveWindow() and focus.hasFocus())
    observed, errors = [], []

    def check():
        dialogs = [dialog for dialog in host.findChildren(CommandDialog) if dialog.isVisible()]
        if not dialogs:
            return
        observed.extend(dialogs)
        try:
            assert len(dialogs) == 1
            dialog = dialogs[0]
            wait_for(lambda: dialog.isActiveWindow() and dialog.query.hasFocus())
            inspect(dialog)
        except Exception as error:
            errors.append(error)
        finally:
            for dialog in dialogs:
                if dialog.isVisible():
                    dialog.reject()

    timer = C.QTimer()
    timer.setSingleShot(True)
    timer.timeout.connect(check)
    timer.start(80)
    watchdog = C.QTimer()
    watchdog.setSingleShot(True)

    def expire():
        dialog = W.QApplication.activeModalWidget()
        if dialog is not None and dialog.parentWidget() is host:
            errors.append(AssertionError("Machine command dialog timed out."))
            dialog.reject()

    watchdog.timeout.connect(expire)
    watchdog.start(4000)
    try:
        QTest.keyClick(focus, Qt.Key_K, Qt.ControlModifier)
    finally:
        timer.stop()
        watchdog.stop()
    if errors:
        raise errors[0]
    assert len(observed) == 1, "The Machine keyboard shortcut did not open one command dialog."


def hits(dialog, query):
    dialog.query.clear()
    QTest.keyClicks(dialog.query, query)
    buttons = [dialog.entries[dialog.results.item(i).data(Qt.UserRole)][1]
               for i in range(dialog.results.count())]
    assert all(button.isVisible() and button.isEnabled() for button in buttons)
    return buttons


def checked(cameras):
    return tuple(button.text() for button in cameras.values() if button.isChecked())


def exercise(win, width, height, views):
    win.resize(width, height)
    win.show()
    host = ReviewWindow(win)
    host.setModal(True)
    host.show()
    mill = host.mill
    panel = mill.machines
    diagram = panel.diagram
    rig = mill.rigs.view

    def capture(widget, name):
        assert widget.width() <= width and widget.height() <= height
        if views:
            assert widget.grab().save(str(views / f"machine-{name}-{width}.png"))

    def selection():
        return (panel.list.currentRow(), panel.axis_name.currentData(), panel.value.value(),
                panel.positions.text())

    def absent(dialog):
        for query in ("camera", "XY", "Fit"):
            assert not set(hits(dialog, query)).intersection(panel.cameras.values())

    try:
        QTest.qWait(55)
        QTest.mouseClick(mill.machine_button, Qt.LeftButton)
        assert panel.isVisible() and len(panel.local) == 25 and not panel.issues
        assert panel.select_file("haas vf-2 tr.mch") and panel.definition
        panel.value.setValue(37.)
        before = selection()
        assert before[1:3] == ("A", 37.)
        QTest.qWait(45)
        cameras = panel.cameras
        buttons = sorted(cameras.values(), key=lambda button: button.mapTo(panel, C.QPoint()).x())
        assert tuple(button.text() for button in buttons) == (*PROJECTIONS, "Fit")
        assert all(button.isVisible() and button.isEnabled() for button in buttons)
        assert checked(cameras) == ("Iso",) and not cameras["Fit"].isCheckable()
        capture(host, "diagram-before")

        def xy(dialog):
            results = hits(dialog, "camera")
            assert len(results) == len(buttons) and set(results) == set(buttons)
            capture(dialog, "diagram-commands")
            assert hits(dialog, "XY") == [cameras["XY"]]
            QTest.keyClick(dialog.query, Qt.Key_Return)

        commands(host, panel.search, xy)
        assert isclose(diagram.pitch, 90.) and checked(cameras) == ("XY",)
        fitted_zoom = diagram.zoom
        center = diagram.rect().center()
        wheel = G.QWheelEvent(C.QPointF(center), C.QPointF(diagram.mapToGlobal(center)),
                             C.QPoint(), C.QPoint(0, 120), Qt.NoButton, Qt.NoModifier,
                             Qt.ScrollUpdate, False)
        W.QApplication.sendEvent(diagram, wheel)
        assert diagram.zoom > fitted_zoom
        orientation = diagram.yaw, diagram.pitch

        def fit(dialog):
            assert hits(dialog, "Fit") == [cameras["Fit"]]
            QTest.keyClick(dialog.query, Qt.Key_Return)

        commands(host, panel.search, fit)
        assert (diagram.yaw, diagram.pitch) == orientation and diagram.zoom == fitted_zoom
        assert selection() == before and checked(cameras) == ("XY",)
        capture(host, "diagram-after")

        host.activateWindow()
        diagram.setFocus()
        wait_for(lambda: host.isActiveWindow() and diagram.hasFocus())
        for key, projection in zip((Qt.Key_1, Qt.Key_2, Qt.Key_3, Qt.Key_4), PROJECTIONS):
            QTest.keyClick(diagram, key)
            assert checked(cameras) == (projection,)
        QTest.keyClick(diagram, Qt.Key_2, Qt.KeypadModifier)
        assert checked(cameras) == ("XY",), "numeric keypad should select XY"
        QTest.keyClick(diagram, Qt.Key_1, Qt.ShiftModifier)
        assert checked(cameras) == ("XY",), "reserved modifiers should not select Iso"
        assert panel.select_file("haas vf-2ssyt.mch")
        assert checked(cameras) == ("Iso",)
        assert panel.select_file("haas vf-2 tr.mch")
        assert checked(cameras) == ("XY",) and selection() == before
        orientation = diagram.yaw, diagram.pitch
        endpoint = center + C.QPoint(42, 24)
        QTest.mousePress(diagram, Qt.LeftButton, pos=center)
        QTest.mouseMove(diagram, endpoint)
        QTest.mouseRelease(diagram, Qt.LeftButton, pos=endpoint)
        assert (diagram.yaw, diagram.pitch) != orientation and not checked(cameras)
        assert selection() == before

        cameras["XY"].setEnabled(False)

        def disabled(dialog):
            assert not hits(dialog, "XY")
            assert set(hits(dialog, "camera")) == set(buttons) - {cameras["XY"]}

        try:
            commands(host, panel.search, disabled)
        finally:
            cameras["XY"].setEnabled(True)

        QTest.mouseClick(panel.only, Qt.LeftButton)
        row = next(i for i, entry in enumerate(panel.filtered) if entry.digest not in panel.local)
        panel.list.setCurrentRow(row)
        assert panel.list.currentItem() and not panel.definition
        assert not any(button.isVisible() for button in buttons)
        commands(host, panel.search, absent)
        panel.search.setText("no matching machine definition")
        assert not panel.list.count() and panel.list.currentRow() == -1
        commands(host, panel.search, absent)

        panel.search.clear()
        assert panel.select_file("haas vf-2 tr.mch") and all(button.isVisible() for button in buttons)
        assert not checked(cameras) and (diagram.yaw, diagram.pitch) != orientation
        QTest.mouseClick(panel.models, Qt.LeftButton)
        assert rig.isVisible() and mill.rigs.model.key == "vmc"
        assert not any(button.isVisible() for button in buttons)

        def assembly(dialog):
            results = hits(dialog, "camera")
            assert set(rig.cameras.values()).issubset(results)
            assert not set(results).intersection(buttons)
            capture(dialog, "assembly-commands")
            for _ in range(results.index(rig.cameras["XY"])):
                QTest.keyClick(dialog.query, Qt.Key_Down)
            QTest.keyClick(dialog.query, Qt.Key_Return)

        commands(host, rig, assembly)
        rig.grab()
        assert checked(rig.cameras) == ("XY",) and isclose(rig._tilt, pi / 2)
        print(f"PASS {width}×{height} Machine cameras, keyboard and scoped command search", flush=True)
    finally:
        host.reject()
        host.deleteLater()
        QTest.qWait(55)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("inputs", type=Path, help="N35-Study public inputs folder")
    parser.add_argument("--views", type=Path)
    args = parser.parse_args()
    base = args.inputs.resolve()
    if args.views:
        args.views = args.views.resolve()
        assert not args.views.is_relative_to(ROOT) and not args.views.is_relative_to(base)
        args.views.mkdir(mode=0o700, parents=True, exist_ok=True)
    app = W.QApplication([])
    win = MainWindow(reader_python=Path(os.environ["QCAM_READER_PYTHON"]))
    win.mill_library = base
    try:
        for width, height in ((1024, 680), (1440, 900)):
            exercise(win, width, height, args.views)
    finally:
        win.close()
        app.processEvents()


if __name__ == "__main__":
    main()

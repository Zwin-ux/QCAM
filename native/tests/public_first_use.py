"""Follow first use from empty Home to CAM and back to Design offscreen."""
import argparse
from hashlib import sha256
import os
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT / "launch.py"))["verify"]()
sys.path.insert(0, str(ROOT))

from PySide6.QtTest import QTest
from qcam_core import setup_project
from qcam_native import terminal
from qcam_native.navigation import CommandDialog
from qcam_native.qt_compat import Qt, QtCore as C, QtGui as G, QtWidgets as W
from qcam_native.recovery import DraftShelf
from qcam_native.setup_widgets import WorkspaceDialog
from qcam_native.workspace import MainWindow
from tests.public_cutters import FILES
from tests.public_stock import PLATES
from tests.public_workbench import modal, wait


SIZES = ((1024, 680), (1440, 900))
CODE_QUERIES = ("Claude", "Codex", "Terminal")


def visible(widget):
    assert widget.isVisible() and widget.visibleRegion().contains(widget.rect().center()), widget


def resize(window, width, height):
    window.resize(width, height)
    QTest.qWait(40)
    assert (window.width(), window.height()) == (width, height)
    compact = width < 1150
    assert window.rail.width() == (52 if compact else 72)
    for button in window.rail_items:
        if button.isVisible():
            visible(button)
            assert button.accessibleName().strip() and not button.icon().isNull()
            assert button.toolButtonStyle() == (
                Qt.ToolButtonIconOnly if compact else Qt.ToolButtonTextUnderIcon)
    visible(window.code_button)
    visible(window.commands)


def capture(window, views, state):
    if views is not None:
        assert window.grab().save(str(views / f"{state}-{window.width()}.png"))


def focused(widget):
    # A window can lose activation on offscreen after a modal closes.
    widget.window().activateWindow()
    widget.setFocus(Qt.OtherFocusReason)
    wait(widget.hasFocus)
    return widget


def commands(window, expected, *, excluded=()):
    def inspect(dialog):
        assert isinstance(dialog, CommandDialog) and dialog.query.hasFocus()
        controls = [button for _, button, _ in dialog.entries]
        assert all(button.isVisible() and button.isEnabled() for button in controls)
        for button in excluded:
            assert button not in controls, button.accessibleName()
        for query, target in expected:
            dialog.query.clear()
            QTest.keyClicks(dialog.query, query)
            hits = [dialog.entries[dialog.results.item(row).data(Qt.UserRole)][1]
                    for row in range(dialog.results.count())]
            if target is None:
                assert not hits, query
            else:
                assert len(hits) == 1 and hits[0] is target, (query, hits)
        QTest.keyClick(dialog.query, Qt.Key_Escape)

    widget = focused(window.commands)
    modal(lambda: QTest.keyClick(widget, Qt.Key_K, Qt.ControlModifier), inspect)


def send_drop(window, urls, *, accepted):
    mime = C.QMimeData()
    mime.setUrls(urls)
    point = window.pages.mapTo(window, window.pages.rect().center())
    enter = G.QDragEnterEvent(point, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
    enter.ignore()
    W.QApplication.sendEvent(window, enter)
    assert enter.isAccepted() == accepted
    drop = G.QDropEvent(C.QPointF(point), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
    drop.ignore()
    if accepted:
        W.QApplication.sendEvent(window, drop)
    else:
        # Qt won't deliver a drop after a refused drag-enter. Check the
        # handler's own validation independently at the same location.
        window.dropEvent(drop)
    assert drop.isAccepted() == accepted


def assert_empty(window):
    assert window.pages.currentWidget() is window.home
    assert window.doc is window.simulation.study is None
    assert not window.local_copy and not window.dirty


def cancel_file_choices(window):
    button = window.home_open
    openers = (
        lambda: QTest.mouseClick(button, Qt.LeftButton),
        lambda: QTest.keyClick(focused(button), Qt.Key_Return),
        lambda: QTest.keyClick(focused(button), Qt.Key_Space),
        lambda: QTest.keyClick(focused(button), Qt.Key_O, Qt.ControlModifier),
    )
    # The static picker returns this empty result when dismissed with Escape.
    with patch.object(W.QFileDialog, "getOpenFileName", return_value=("", "")) as chooser:
        for open_file in openers:
            open_file()
            chooser.assert_called_once()
            assert chooser.call_args.args[0] is window
            chooser.reset_mock()
            assert_empty(window)
            assert window.simulation.library is None and not window.job


def connect_library(window, library):
    home = window.home
    assert not home.library.isVisible() and not home.startup.isVisible()
    QTest.mouseClick(home.setup, Qt.LeftButton)
    QTest.qWait(20)
    visible(home.library)
    visible(home.startup)
    with patch.object(W.QFileDialog, "getOpenFileName",
                      return_value=(str(library), "Fusion library")) as chooser:
        QTest.mouseClick(home.library, Qt.LeftButton)
    chooser.assert_called_once()
    assert window.simulation.library.sha256 == FILES[library.name][0]
    assert_empty(window)


def open_plate(window, local_url):
    started, proceed = Event(), Event()
    load = setup_project.load

    def gated_load(*args, **kwargs):
        started.set()
        if not proceed.wait(15):
            raise RuntimeError("First-use busy check timed out")
        return load(*args, **kwargs)

    with patch.object(setup_project, "load", side_effect=gated_load):
        try:
            send_drop(window, [local_url], accepted=True)
            wait(started.is_set)
            busy = window.job
            assert busy and window.home.isVisible() and not window.home_open.isEnabled()
            visible(window.code_button)
            assert not window.code_button.isEnabled()
            commands(window, tuple((query, None) for query in (*CODE_QUERIES, "open file")),
                     excluded=(window.home_open, window.code_button, window.reference))
            with patch.object(W.QFileDialog, "getOpenFileName") as chooser:
                QTest.keyClick(focused(window.commands), Qt.Key_O, Qt.ControlModifier)
                chooser.assert_not_called()
            send_drop(window, [local_url], accepted=False)
            assert window.job is busy
            assert_empty(window)
        finally:
            proceed.set()
            wait(lambda: not window.job)


def check_code_cancel(window):
    current = window.pages.currentWidget()

    def inspect(dialog):
        assert isinstance(dialog, WorkspaceDialog)
        assert dialog.parentWidget() is window
        assert window.pages.currentWidget() is current
        assert window.simulation.link.server is None
        assert not window.simulation.timer.isActive()
        QTest.keyClick(dialog, Qt.Key_Escape)
        assert not dialog.isVisible()

    modal(lambda: QTest.mouseClick(window.code_button, Qt.LeftButton), inspect)
    assert window.pages.currentWidget() is current
    assert window.simulation.link.server is None


def check_cam_layout(window, views, width, height):
    sim = window.simulation
    study, model = sim.study, window.doc

    def check():
        assert sim.study is study and window.doc is model and sim.stock_view.isVisible()
        assert sim.current() == 0 and sim.slider.value() == 0 and not sim.timer.isActive()
        assert sim.buttons[0].isChecked() and sim.number.text() == "1 of 21"
        wide = sim.view_bar.width() >= 820
        for button in sim.buttons:
            if not button.isVisible():
                continue
            visible(button)
            option = W.QStyleOptionButton()
            button.initStyleOption(option)
            area = button.style().subElementRect(W.QStyle.SE_PushButtonContents, option, button)
            label_font = G.QFont(button.font())
            label_font.setWeight(G.QFont.DemiBold)
            glyph = button.iconSize().width()
            assert glyph == (16 if wide else 0)
            extent = G.QFontMetrics(label_font).horizontalAdvance(button.text())
            assert area.width() >= extent + (glyph + 4 if glyph else 0), (
                button.text(), area.width(), extent, glyph, sim.view_bar.width())
        for action in (sim.edit_hole, sim.link.button):
            visible(action)
            assert action.icon().isNull() == (not wide) and action.text()
        for caption in (sim.stage, sim.volume, window.reference):
            visible(caption)
            needed = caption.fontMetrics().horizontalAdvance(caption.text())
            assert caption.contentsRect().width() >= needed, (
                caption.text(), caption.contentsRect().width(), needed, sim.view_bar.width())
        assert sim.stage.visible_text() == sim.stage.text() == "Ø14 mm hole · Circular sweep"
        assert sim.stage.text() in sim.stage.toolTip()
        assert sim.volume.visible_text() == sim.volume.text() == "0.0 mm³ removed"

    check()
    for rail in (1149, 1150):
        resize(window, rail, height)
        check()
    for inner in (819, 820, 819):
        for _ in range(3):
            resize(window, window.width() + inner - sim.view_bar.width(), height)
            if sim.view_bar.width() == inner:
                break
        assert sim.view_bar.width() == inner
        check()
    resize(window, width, height)
    QTest.keyClick(focused(window.inspector_button), Qt.Key_I, Qt.ControlModifier | Qt.AltModifier)
    wait(lambda: not sim.panel.isVisible())
    QTest.qWait(40)
    check()
    capture(window, views, "cam-wide-canvas")
    QTest.mouseClick(window.inspector_button, Qt.LeftButton)
    wait(sim.panel.isVisible)
    QTest.qWait(40)
    check()
    print("PASS CAM mode names and playback caption", width, flush=True)


def first_use(window, plate, library, views, width, height):
    window.resize(width, height)
    window.show()
    window.activateWindow()
    resize(window, width, height)
    assert_empty(window)
    visible(window.home_open)
    visible(window.home_folder)
    visible(window.home.setup)
    assert window.home_open.text().startswith("Open file")
    assert window.home_open.isEnabled() and window.code_button.isEnabled()
    assert not window.reference.isVisible() and not window.cam_button.isVisible()
    assert not window.home.rows and window.simulation.library is None
    wait(window.home_open.hasFocus)
    capture(window, views, "home")
    QTest.keyClick(window.home_open, Qt.Key_Tab)
    next_control = W.QApplication.focusWidget()
    assert next_control is not None and next_control is not window.home_open
    visible(next_control)
    QTest.keyClick(next_control, Qt.Key_Backtab, Qt.ShiftModifier)
    assert window.home_open.hasFocus()

    if width == 1024:
        for boundary in (1149, 1150, width):
            resize(window, boundary, height)
            visible(window.home_open)
            assert_empty(window)
    cancel_file_choices(window)
    commands(window, (("open file", window.home_open),
                      *((query, window.code_button) for query in CODE_QUERIES),
                      ("startup library", None), ("compatibility", None)),
             excluded=(window.open_button, window.home.library, window.home.startup, window.reference))
    connect_library(window, library)
    local = C.QUrl.fromLocalFile(str(plate))
    other_local = C.QUrl.fromLocalFile(str(library))
    remote = C.QUrl("https://example.invalid/part.step")
    send_drop(window, [local, other_local], accepted=False)
    send_drop(window, [remote], accepted=False)
    assert_empty(window)
    open_plate(window, local)

    sim = window.simulation
    doc, study = window.doc, sim.study
    assert doc is not None and study is not None, window.alert.text()
    assert doc.primary.key == PLATES[1][0] and sim.source is doc.primary
    assert study.source_key == doc.primary.key
    assert study.library is sim.library and study.library.sha256 == FILES[library.name][0]
    assert sim.active and window.cam_button.isChecked() and window.inspector_button.isChecked()
    assert sim.panel.isVisible()
    visible(sim.stock_view)
    assert sim.stock_view.cameras["3D"].isChecked()
    assert study.simulated == len(study.choices) == sim.progress.value() == 21
    assert sim.current() == 0 and sim.slider.value() == 0 and not sim.timer.isActive()
    assert not window.local_copy and not window.dirty
    # The warning must remain legible when the document switches from Design to CAM.
    badge = window.reference
    assert badge.text() == badge.accessibleName() == "Haas VF-2SS reference   ·   Unverified"
    wait(lambda: badge.width() >= badge.sizeHint().width())
    visible(badge)
    assert badge.width() > badge.fontMetrics().horizontalAdvance(badge.text())
    for control in (sim.summary, sim.machine_scope, sim.lib):
        visible(control)
    assert sim.machine_scope.text() == "Machine reference unverified"
    assert sim.summary.accessibleName() == "Modeled coverage. 21 of 21 features covered. Machine reference unverified"
    assert sim.summary.y() < sim.machine_scope.y() < sim.lib.y() < sim.groups.y()
    assert library.name in sim.lib.accessibleName()
    check_cam_layout(window, views, width, height)
    capture(window, views, "cam")

    send_drop(window, [local, other_local], accepted=False)
    send_drop(window, [remote], accepted=False)
    sim.play.click()
    assert sim.timer.isActive() and sim.slider.value() == 0
    check_code_cancel(window)
    assert sim.active and window.cam_button.isChecked() and not sim.timer.isActive()
    assert sim.slider.value() == 0
    assert sim.study is study and window.doc is doc
    assert not window.job and not window.local_copy and not window.dirty

    window.nav["setup"].click()
    QTest.qWait(30)
    assert window.nav["setup"].isChecked() and not sim.active and window.can_resume()
    visible(window.viewport)
    assert window.brief.isVisible()
    visible(window.code_button)
    assert window.doc is doc and sim.study is study and sim.slider.value() == 0
    assert not window.local_copy and not window.dirty
    assert window.shelf.scan() == ([], 0)
    assert badge.text() == badge.accessibleName() == "Source unverified   ·   E0"
    assert badge.width() >= badge.sizeHint().width()
    capture(window, views, "design")


def reader_unavailable(window, views):
    window.resize(*SIZES[0])
    window.show()
    for width, height in SIZES:
        resize(window, width, height)
        assert_empty(window)
        visible(window.home.reason)
        visible(window.home.details)
        text = window.home.details.text()
        module = sys.modules[type(window.home).__module__]
        bundled = Path(module.__file__).parts[-5:] == ("Contents", "Resources", "App", "qcam_native", "home.py")
        assert ("launch.py --check" in text) == ("QCAM_READER_PYTHON" in text) == (not bundled)
        assert ("configured for this app" in text) == bundled
        assert "reopen Create Mill" in text and window.home.details.wordWrap()
        assert window.home.details.textInteractionFlags() & Qt.TextSelectableByKeyboard
        capture(window, views, "reader-unavailable")
        assert "reader" in window.home.reason.text().casefold()
        assert not window.nav["review"].isVisible()
        commands(window, (("inventory", window.nav["catalog"]),
                          ("open file", None), ("compatibility", None)),
                 excluded=(window.open_button, window.nav["review"], window.reference))
        QTest.mouseClick(window.home_open, Qt.LeftButton)
        assert window.catalog.isVisible() and window.doc is None
        QTest.mouseClick(window.nav["setup"], Qt.LeftButton)
        assert_empty(window)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("plate", type=Path)
    parser.add_argument("libraries", type=Path)
    parser.add_argument("--views", type=Path)
    args = parser.parse_args()
    plate = args.plate.absolute()
    library = args.libraries.absolute() / "Copenhagen.tools"
    originals = {plate: PLATES[1][0].removeprefix("step:"), library: FILES[library.name][0]}
    for path, digest in originals.items():
        assert sha256(path.read_bytes()).hexdigest() == digest, path.name
    views = args.views.resolve() if args.views is not None else None
    if views is not None:
        assert not views.is_relative_to(ROOT)
        views.mkdir(mode=0o700)

    app = W.QApplication([])
    app.setQuitOnLastWindowClosed(False)
    unexpected_client = AssertionError("First use must not invoke a terminal client")
    with TemporaryDirectory(prefix="qcam-first-use-") as temp, \
            patch.object(terminal, "request", side_effect=unexpected_client) as request, \
            patch.object(terminal, "executable", return_value=None), \
            patch.object(G.QDesktopServices, "openUrl", side_effect=unexpected_client) as open_url:
        reader = Path(os.environ["QCAM_READER_PYTHON"])
        for width, height in SIZES:
            recovery = DraftShelf(Path(temp) / str(width) / "Drafts").new()
            window = MainWindow(reader_python=reader, recovery=recovery)
            try:
                first_use(window, plate, library, views, width, height)
            finally:
                with patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Cancel):
                    window.close()
                window.deleteLater()
                app.processEvents()
        recovery = DraftShelf(Path(temp) / "no-reader" / "Drafts").new()
        window = MainWindow(reader_issue="Reader unavailable for this check", recovery=recovery)
        try:
            reader_unavailable(window, views)
        finally:
            window.close()
            app.processEvents()
        request.assert_not_called()
        open_url.assert_not_called()

    for path, digest in originals.items():
        assert sha256(path.read_bytes()).hexdigest() == digest, path.name
    print("PASS offscreen first use, file actions, Code cancellation, drop and automatic CAM at both widths")


if __name__ == "__main__":
    main()

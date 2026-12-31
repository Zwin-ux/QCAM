"""Save and cold-reopen the verified public Plate timeline through native controls."""
import argparse
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
WIDTHS = {1024: 680, 1440: 900}

if __name__ == "__main__":
    assert os.environ.get("QT_QPA_PLATFORM") == "offscreen"
    runpy.run_path(str(ROOT / "launch.py"))["verify"]()
sys.path.insert(0, str(ROOT))

from PySide6.QtTest import QTest
from qcam_core import plate_history, review_brief, setup_project
from qcam_native.inspection_controls import Preview
from qcam_native.feature_browser import FeatureBrowser
from qcam_native.navigation import CommandDialog
from qcam_native.plate_panel import PlateDialog
from qcam_native.qt_compat import Qt, QtCore as C, QtWidgets as W
from qcam_native.workspace import MainWindow
from qcam_native.recovery import DraftShelf
from tests.public_plate_replay import (
    LIBRARIES, SHORT, SHORT_KINDS, SHORT_LENGTHS, SHORT_REVISIONS, center_bore,
    check_short, close, digest, short_slot,
)
from tests.public_workbench import modal, wait


def click(widget, pos=None):
    assert widget.isVisible() and widget.isEnabled(), widget.accessibleName()
    QTest.mouseClick(widget, Qt.LeftButton, pos=widget.rect().center() if pos is None else pos)


def key(widget, code, modifiers=Qt.NoModifier):
    QTest.keyClick(widget, code, modifiers)


def focus(window, widget):
    # Offscreen modal dismissal does not consistently reactivate the owner.
    window.activateWindow()
    widget.setFocus()
    wait(lambda: window.isActiveWindow() and widget.hasFocus())


def find(dialog, query, expected):
    assert isinstance(dialog, CommandDialog) and dialog.query.hasFocus()
    dialog.query.clear()
    QTest.keyClicks(dialog.query, query)
    hits = [dialog.entries[dialog.results.item(i).data(Qt.UserRole)][1]
            for i in range(dialog.results.count())]
    assert all(button.isVisible() and button.isEnabled() for button in hits)
    if expected is None:
        assert hits == [], query
    else:
        assert hits.count(expected) == 1, query
        dialog.results.setCurrentRow(hits.index(expected))


def commands(window, inspect):
    focus(window, window.commands)
    modal(lambda: key(window.commands, Qt.Key_K, Qt.ControlModifier), inspect)


def command_open(window, query, button, path):
    def select(dialog):
        find(dialog, query, button)
        key(dialog.query, Qt.Key_Return)

    with patch.object(W.QFileDialog, "getOpenFileName", return_value=(str(path), "")) as picker:
        commands(window, select)
    assert picker.call_count == 1 and "*.qplate" in picker.call_args.args[3]


def save(dialog, path, *, keyboard=False, project=True):
    button = dialog.save_project if project else dialog.save_step
    assert button.isVisible() and button.isEnabled()
    with patch.object(W.QFileDialog, "getSaveFileName", return_value=(str(path) if path else "", "")) as picker:
        if keyboard:
            focus(dialog, dialog.canvas)
            key(dialog.canvas, Qt.Key_S, Qt.ControlModifier)
            wait(lambda: picker.called)
        else:
            click(button)
    assert picker.call_count == 1


def place(window, width):
    window.resize(width, WIDTHS[width])
    window.show()
    focus(window, window.commands)
    assert window.size() == C.QSize(width, WIDTHS[width])
    assert (window.rail.width() < 60) == (width == 1024)


def capture(widget, views, stem, width):
    QTest.qWait(30)
    assert widget.width() <= width and widget.height() <= WIDTHS[width]
    if views:
        assert widget.grab().save(str(views / f"{stem}-{width}.png"))


def select(dialog, target):
    item = dialog.items[target]
    dialog.tree.scrollToItem(item)
    click(dialog.tree.viewport(), dialog.tree.visualItemRect(item).center())
    assert dialog.target == target and dialog.tree.currentItem() is item


def select_slot(dialog):
    target = dialog.state.study.choices.index(short_slot(dialog.state))
    select(dialog, target)
    assert dialog.heading.text() == "Lengthen slot"
    assert dialog.amount.accessibleName() == "Overall length in millimeters"
    return target


def apply(dialog, text, cursor):
    focus(dialog, dialog.amount)
    dialog.amount.selectAll()
    QTest.keyClicks(dialog.amount, text)
    assert dialog.amount.hasAcceptableInput() and dialog.apply_button.isEnabled()
    assert not dialog.save_project.isEnabled() and not dialog.save_step.isEnabled()
    click(dialog.apply_button)
    assert dialog.job is not None and dialog.cancel_button.isVisible()
    assert not dialog.save_project.isEnabled() and not dialog.redo.isEnabled()
    wait(lambda: dialog.job is None)
    assert dialog.history.cursor == cursor, (dialog.message.text(), dialog.status.text())
    assert dialog.canvas.study is dialog.history.current.study


def matched(dialog, views, stem, width):
    click(dialog.canvas.cameras["Plan"])
    focus(dialog, dialog.canvas)
    key(dialog.canvas, Qt.Key_Home)
    click(dialog.canvas.cameras["Plan"])
    target = select_slot(dialog)
    assert dialog.amount.value() == SHORT_LENGTHS[2]
    assert dialog.timeline.currentRow() == 2
    assert dialog.timeline.count() == 5 and dialog.redo.isEnabled()
    assert "Step 2 of 4" in dialog.mode.text()
    assert dialog.canvas.width() >= 300
    assert dialog.inspector.horizontalScrollBar().maximum() == 0
    for button, name in ((dialog.save_project, "Save plate project…"), (dialog.save_step, "Save STEP copy…")):
        assert button.text() == name and button.focusPolicy() != Qt.NoFocus
        assert dialog.rect().contains(button.mapTo(dialog, button.rect().bottomRight()))
    assert dialog.save_project.accessibleName() == "Save plate project…"
    assert dialog.save_step.accessibleName() == dialog.save_step.text()
    assert "separate STEP" in dialog.save_step.accessibleDescription() == dialog.save_step.toolTip()
    assert "retained redo" in dialog.save_project.accessibleDescription()
    history, pose = dialog.history, dialog.canvas.camera_pose()
    click(dialog.inspect_toggle)
    assert not dialog.inspector.isVisible() and dialog.timeline.isVisible()
    assert dialog.redo.isEnabled() and dialog.save_project.isEnabled() and dialog.canvas.width() >= 300
    click(dialog.inspect_toggle)
    if width == 1440:
        size = dialog.size()
        for edge, expected in ((1099, 254), (1100, 278)):
            dialog.resize(edge, size.height())
            QTest.qWait(25)
            assert dialog.width() == edge and dialog.inspector.width() == expected
            assert dialog.history is history and dialog.target == target
        dialog.resize(size)
    assert dialog.history is history and dialog.target == target
    assert dialog.canvas.camera_pose() == pose and dialog.canvas.cameras["Plan"].isChecked()
    capture(dialog, views, stem, width)


def check_file(path, cursor, original):
    headline, embedded = path.read_bytes().split(b"\n", 1)
    header = json.loads(headline)
    assert header["schema"] == "qcam.plate/3" and header["cursor"] == cursor
    assert header["source"]["name"] == original.name and embedded == original.raw
    assert header["library"] == LIBRARIES["Copenhagen.tools"]
    assert tuple(step["kind"] for step in header["steps"]) == SHORT_KINDS
    assert tuple((step["result"]["source"], step["result"]["geometry"])
                 for step in header["steps"]) == SHORT_REVISIONS[1:]


def create(dialog, folder, plate, archive, views, width):
    assert isinstance(dialog, PlateDialog)
    assert dialog.target == "+Y" and dialog.history.cursor == 0
    assert not dialog.dirty() and not dialog.save_project.isEnabled()
    start = dialog.history.current
    index = select_slot(dialog)
    assert tuple(sorted(face + 1 for face in start.study.choices[index].hole.faces)) == SHORT.faces
    apply(dialog, "10.686292", 1)
    select(dialog, "+Y")
    apply(dialog, "1", 2)
    select(dialog, dialog.state.study.choices.index(center_bore(dialog.state)))
    apply(dialog, "14.5", 3)
    select_slot(dialog)
    apply(dialog, "11.686292", 4)
    click(dialog.undo)
    click(dialog.undo)
    history = dialog.history
    original = history.original.body
    check_short(history, history.original.study.library, 2)
    assert dialog.dirty() and dialog.sim.source is original
    matched(dialog, views, "ready-to-save", width)

    marker = dialog.saved
    save(dialog, None)
    assert dialog.history is history and dialog.saved is marker and dialog.dirty()
    with patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Cancel) as prompt:
        click(dialog.close_button)
    assert dialog.isVisible() and prompt.call_args.args[3] & W.QMessageBox.Save

    raced = folder / "stale-save.qplate"

    def picker_after_undo(*_args, **_kwargs):
        click(dialog.undo)
        return str(raced), ""

    with patch.object(W.QFileDialog, "getSaveFileName", side_effect=picker_after_undo):
        click(dialog.save_project)
    assert not raced.exists() and "changed" in dialog.status.accessibleName().lower()
    assert dialog.history.states is history.states and dialog.history.cursor == 1
    click(dialog.redo)

    # Allow the real exclusive write and fail only destination acknowledgement.
    unconfirmed = folder / "unconfirmed.qplate"
    read = setup_project.read_bounded

    def omit_readback(path, limit):
        if path == unconfirmed:
            raise OSError("Test destination readback unavailable")
        return read(path, limit)

    with patch.object(setup_project, "read_bounded", side_effect=omit_readback):
        save(dialog, unconfirmed)
    assert dialog.saved is marker and dialog.dirty() and dialog.redo.isEnabled()
    assert "unconfirmed" in dialog.status.accessibleName().lower()
    check_file(unconfirmed, 2, original)

    # A failure cleaning up after the exclusive link must not claim no file was written.
    linked = folder / "linked.qplate"
    write = setup_project._write_snapshot

    def cleanup_error(*args, **kwargs):
        write(*args, **kwargs)
        raise OSError("Post-link cleanup failed")

    with patch.object(setup_project, "_write_snapshot", side_effect=cleanup_error):
        save(dialog, linked)
    assert dialog.saved is marker and dialog.dirty() and dialog.redo.isEnabled()
    assert "unconfirmed" in dialog.status.accessibleName().lower()
    assert linked.read_bytes() == unconfirmed.read_bytes()

    save(dialog, archive, keyboard=width == 1440)
    assert not dialog.dirty()
    assert "step 2 of 4" in dialog.status.accessibleName().lower()
    assert "2 redo steps" in dialog.status.accessibleName()
    assert "same Fusion library" in dialog.status.accessibleName()
    assert archive.read_bytes() == unconfirmed.read_bytes()
    check_file(archive, 2, original)
    capture(dialog, views, "saved", width)

    # A project collision and a STEP collision must preserve the competing bytes.
    inode, raw = archive.stat().st_ino, archive.read_bytes()
    save(dialog, archive)
    assert "exists" in dialog.status.accessibleName() and not dialog.dirty()
    assert archive.stat().st_ino == inode and archive.read_bytes() == raw
    save(dialog, plate, project=False)
    assert digest(plate.read_bytes()) == SHORT.sha

    click(dialog.undo)
    click(dialog.undo)
    assert dialog.history.cursor == 0 and dialog.dirty()
    assert dialog.save_project.isEnabled() and not dialog.save_step.isEnabled()
    zero = folder / "original-with-redo.qplate"
    with patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Save) as prompt:
        with patch.object(W.QFileDialog, "getSaveFileName", return_value=(str(zero), "")) as picker:
            click(dialog.close_button)
    assert not dialog.isVisible() and picker.call_count == prompt.call_count == 1
    check_file(zero, 0, original)


def open_editor(window, inspect, width):
    if width == 1440:
        modal(lambda: click(window.plate_button), inspect)
        return
    errors, seen = [], []

    def check_editor():
        dialog = W.QApplication.activeModalWidget()
        if not isinstance(dialog, PlateDialog):
            return
        seen.append(dialog)
        try:
            wait(dialog.isActiveWindow)
            inspect(dialog)
        except Exception as exc:
            errors.append(exc)
        finally:
            if dialog.isVisible():
                with patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Discard):
                    dialog.reject()

    def select_editor(dialog):
        find(dialog, "edit plate", window.plate_button)
        # Activation opens a second modal after Commands has closed.
        C.QTimer.singleShot(100, check_editor)
        key(dialog.query, Qt.Key_Return)

    commands(window, select_editor)
    assert len(seen) == 1
    if errors:
        raise errors[0]


def failed_opens(window, archive, alternate, views, width):
    sim = window.simulation
    original_archive = archive.read_bytes()
    if width == 1024:
        from tests.public_opening_navigation import Check
        click(window.sim_button)
        Check(W.QApplication.instance(), window, None).note_and_pair()
        click(window.sim_button)
        assert sim.active and window.local_copy

    def snapshot():
        checkpoint = None
        if width == 1024:
            record = window.recovery
            record.verify_edit(window.review_document(), window.stock, window.pin, window.publication)
            assert record.lock.isLocked() and window.local_copy
            assert window.doc.inspection.pins[0].name == "A to B"
            checkpoint = record, record.lock, record.path.read_bytes(), record.inputs[0].read_bytes()
        return window.doc, window.review_epoch, window.path, sim.source, sim.study, sim.current(), checkpoint

    def retained(prior, text):
        assert W.QApplication.activeModalWidget() is None
        assert snapshot() == prior and not window.job and sim.active and not sim.timer.isActive()
        assert text in window.alert.text().lower(), window.alert.text()
        assert archive.read_bytes() == original_archive

    def pointer_open():
        with patch.object(W.QFileDialog, "getOpenFileName", return_value=(str(archive), "")):
            click(window.open_button)
        assert window.job

    # Pause the replay after one real reconstructed edit, so Cancel is exercised
    # while real replay work owns the transaction even on a fast machine.
    applied, release, finished = Event(), Event(), Event()
    restore = plate_history.restore
    rebuild = plate_history.History.apply

    def pause_after_apply(history, *args, **kwargs):
        result = rebuild(history, *args, **kwargs)
        if not applied.is_set():
            applied.set()
            assert release.wait(30), "Timed out releasing the canceled replay"
        return result

    def observe_restore(*args, **kwargs):
        try:
            return restore(*args, **kwargs)
        finally:
            finished.set()

    prior = snapshot()
    with patch.object(plate_history.History, "apply", new=pause_after_apply):
        with patch.object(plate_history, "restore", side_effect=observe_restore):
            pointer_open()
            try:
                wait(applied.is_set)
                assert window.cancel_button.isVisible() and window.cancel_button.isEnabled()
                assert not window.open_button.isVisible() and not window.plate_button.isVisible()
                capture(window, views, "replay-busy", width)
                click(window.cancel_button)
            finally:
                release.set()
                wait(finished.is_set)
    retained(prior, "canceled")

    pointer_open()
    with patch.object(window, "generation", window.generation + 1):
        wait(lambda: not window.job)
        retained(prior, "workspace changed")

    assert window.open_path(alternate)
    wait(lambda: not window.job and sim.active)
    assert sim.library.sha256 == LIBRARIES[alternate.name]
    prior = snapshot()
    command_open(window, "open", window.open_button, archive)
    wait(lambda: not window.job)
    retained(prior, "same fusion library")
    assert "Plate not opened" in window.alert.text() and "unchanged" in window.alert.text()
    assert alternate.name in sim.lib.accessibleName()
    capture(window, views, "library-refusal", width)


def saved_transition(window, archive, library, folder):
    """Keep the requested project open after saving pending setup fields."""
    assert window.open_path(library)
    wait(lambda: window.simulation.active and not window.job)
    window.simulation.leave()
    window.show_brief(False)
    assert not window.brief_active and not window.uses_receipt and window.doc.inspection is None
    title = "Mounting plate before replay"
    window.title_edit.setText(title)
    assert window.dirty and window.draft and window.doc.title != title
    # This document has an active review session, even after leaving Inspect.
    # Applying the first pending edit creates a recoverable review.
    assert window.review_session
    output = folder / "earlier.qbrief"
    original = window.doc

    # The pending field must survive refusal while the replacement is verified.
    with patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Cancel) as consent:
        assert window.open_path(archive)
        wait(lambda: not window.job)
    assert consent.call_count == 1 and window.doc is original
    assert window.dirty and window.draft and window.title_edit.text() == title
    assert not W.QApplication.activeModalWidget() and not output.exists()

    # Change the selected file while the consent dialog is active. Both
    # archives are genuine, but only the one just reviewed was authorized.
    changed = folder / "replaced.qplate"
    changed.write_bytes(archive.read_bytes())

    def replace_while_open(*args):
        changed.write_bytes((folder / "original-with-redo.qplate").read_bytes())
        return W.QMessageBox.Discard

    with patch.object(W.QMessageBox, "question", side_effect=replace_while_open) as consent:
        assert window.open_path(changed)
        wait(lambda: not window.job)
    assert consent.call_count == 1 and window.doc is original and window.dirty and window.draft
    assert "plate project changed" in window.alert.text().lower() and window.title_edit.text() == title
    assert not W.QApplication.activeModalWidget() and not output.exists()

    previews = []
    timer = C.QTimer()

    def accept_preview():
        view = W.QApplication.activeModalWidget()
        if isinstance(view, Preview):
            timer.stop()
            previews.append((window.doc.title, window.local_copy, view.confirm.isEnabled()))
            view.confirm.click()

    timer.timeout.connect(accept_preview)
    timer.start(30)
    try:
        with patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Save) as consent:
            with patch.object(W.QFileDialog, "getSaveFileName", return_value=(str(output), "")) as picker:
                assert window.open_path(archive)
                wait(lambda: not window.job)
    finally:
        timer.stop()
    assert previews == [(title, True, True)], (previews, window.alert.text())
    assert consent.call_count == picker.call_count == 1
    assert picker.call_args.args[2].endswith(".qbrief")
    dialog = W.QApplication.activeModalWidget()
    assert isinstance(dialog, PlateDialog), window.alert.text()
    try:
        saved, stamp, stock = review_brief.load(output, window.reader, Event())
        assert saved.inspection is not None and stock is None and not window.local_copy
        assert saved.title == title and saved.primary.raw == original.primary.raw
        assert digest(output.read_bytes()) == stamp
        assert dialog.history.cursor == 2 and len(dialog.history.states) == 5
        assert window.doc is not original and window.simulation.active
        assert not dialog.dirty()
    finally:
        dialog.reject()
    print("PASS saved prior review and opened verified plate with redo", flush=True)


def plain_setup(window, plate, folder):
    # Outside an inspection session, the same operation stays a setup save.
    assert window.open_path(plate, preview=False)
    wait(lambda: not window.job)
    assert not window.review_session and not window.uses_receipt
    output = folder / "plain.qsetup"
    title = "Mounting plate setup"
    window.title_edit.setText(title)
    with patch.object(W.QFileDialog, "getSaveFileName", return_value=(str(output), "")) as picker:
        assert window.save_as(), window.alert.text()
    assert picker.call_count == 1 and picker.call_args.args[2].endswith(".qsetup")
    saved, stamp = setup_project.load(output, window.reader, Event())
    assert saved.title == title and saved.inspection is None
    assert saved.primary.raw == plate.read_bytes() and stamp == digest(output.read_bytes())
    assert not window.dirty and not window.local_copy


def test_commands(window, *, at_home):
    button = window.home_open if at_home else window.open_button
    unavailable = window.open_button if at_home else window.home_open
    query = "open file" if at_home else "open"

    def escape(dialog):
        find(dialog, query, button)
        assert unavailable not in [item[1] for item in dialog.entries]
        if at_home:
            find(dialog, "edit plate", None)
        key(dialog.query, Qt.Key_Escape)

    commands(window, escape)
    assert W.QApplication.activeModalWidget() is None
    before = window.doc, window.review_epoch, window.simulation.study
    with patch.object(W.QFileDialog, "getOpenFileName", return_value=("", "")) as dismissed:
        click(button)
    assert dismissed.call_count == 1 and not window.job
    assert (window.doc, window.review_epoch, window.simulation.study) == before

    def stale(dialog):
        find(dialog, query, button)
        button.setEnabled(False)
        key(dialog.query, Qt.Key_Return)

    try:
        with patch.object(W.QFileDialog, "getOpenFileName", return_value=("", "")) as picker:
            commands(window, stale)
        assert not picker.called and not window.job

        def disabled(dialog):
            assert button not in [item[1] for item in dialog.entries]
            if at_home:
                find(dialog, query, None)
            key(dialog.query, Qt.Key_Escape)

        commands(window, disabled)
    finally:
        button.setEnabled(True)


def cold(window, archive, library, views, width):
    sim = window.simulation
    assert not window.doc and not sim.library
    assert window.open_path(library) and window.home.isVisible()
    test_commands(window, at_home=True)
    command_open(window, "open file", window.home_open, archive)
    wait(lambda: not window.job)
    dialog = W.QApplication.activeModalWidget()
    assert isinstance(dialog, PlateDialog), window.alert.text()
    try:
        wait(dialog.isActiveWindow)
        history = dialog.history
        check_short(history, sim.library, 2)
        assert sim.source is window.doc.primary is history.original.body
        assert sim.study is history.original.study and not sim.timer.isActive()
        assert dialog.state is history.current and dialog.canvas.study is dialog.state.study
        assert not dialog.dirty() and "restored step 2 of 4" in dialog.status.accessibleName().lower()
        matched(dialog, views, "cold-reopen", width)
        target = dialog.target
        click(dialog.preview_button)
        assert dialog.views.currentWidget() is dialog.preview and dialog.preview.study is history.current.study
        assert dialog.preview.fraction == 1. and dialog.preview.selected == target
        assert dialog.coverage.text() == "21 of 21 covered" and history.current.body.key[5:17] in dialog.revision.text()
        assert not dialog.save_step.isEnabled()
        capture(dialog, views, "final-stock", width)
        click(dialog.preview_button)

        def inspect(browser):
            assert isinstance(browser, FeatureBrowser)
            assert browser.body is history.current.body and browser.study is history.current.study
            assert browser._index() == target
            browser.reject()

        modal(lambda: click(dialog.cam), inspect)
        focus(dialog, dialog.canvas)
        key(dialog.canvas, Qt.Key_Z, Qt.ControlModifier)
        wait(lambda: dialog.history.cursor == 1)
        assert dialog.state is history.states[1] and dialog.dirty()
        key(dialog.canvas, Qt.Key_Z, Qt.ControlModifier | Qt.ShiftModifier)
        wait(lambda: dialog.history.cursor == 2)
        assert not dialog.dirty() and dialog.state is history.current

        for cursor in (3, 4):
            click(dialog.redo)
            assert dialog.state is history.states[cursor]
            assert dialog.canvas.study is history.states[cursor].study and dialog.dirty()
        assert not dialog.redo.isEnabled()
        assert dialog.target == dialog.state.study.choices.index(short_slot(dialog.state))
        assert dialog.amount.value() == SHORT_LENGTHS[4]
        capture(dialog, views, "redo-tip", width)
        step = archive.with_name("separate.step")
        save(dialog, step, project=False)
        assert dialog.dirty() and step.read_bytes() == history.states[4].body.raw

        for _ in range(3):
            click(dialog.undo)
        click(dialog.revise_button)
        assert dialog.step == 1 and dialog.state is history.original
        assert dialog.canvas.study is history.original.study and not dialog.save_project.isEnabled()
        apply(dialog, "10.186292", 1)
        assert dialog.history.states is not history.states and dialog.history.original is history.original
        assert dialog.history.cursor == 1 and dialog.redo.isEnabled() and dialog.dirty()
        assert dialog.amount.value() == 10.186292
        for cursor in (2, 3, 4):
            click(dialog.redo)
            assert dialog.history.cursor == cursor and dialog.canvas.study is dialog.state.study
            length = 10.186292 if cursor < 4 else SHORT_LENGTHS[4]
            close(short_slot(dialog.state).hole.span + SHORT.width, length)
            if cursor < 4:
                assert dialog.state.body.raw != history.states[cursor].body.raw
        close(center_bore(dialog.state).hole.diameter, 14.5)
        revised = archive.with_name("revised.qplate")
        save(dialog, revised)
        header = json.loads(revised.read_bytes().split(b"\n", 1)[0])
        assert header["cursor"] == 4 and header["steps"][0]["value"] == 10.186292
        assert not dialog.dirty()
        with patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Discard) as prompt:
            click(dialog.close_button)
        assert not prompt.called
    finally:
        active = W.QApplication.activeModalWidget()
        if isinstance(active, PlateDialog):
            with patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Discard):
                active.reject()
    wait(lambda: W.QApplication.activeModalWidget() is None)
    assert sim.source is history.original.body and sim.study is history.original.study
    command_open(window, "open", window.open_button, step)
    wait(lambda: not window.job)
    assert W.QApplication.activeModalWidget() is None and sim.active
    assert sim.source is window.doc.primary and sim.source.raw == history.states[4].body.raw
    assert sim.study.source_key == "step:" + SHORT_REVISIONS[4][0]
    assert sim.study.geometry == SHORT_REVISIONS[4][1] and sim.study.simulated == 21


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("plate", type=Path)
    parser.add_argument("libraries", type=Path)
    parser.add_argument("--views", type=Path)
    parser.add_argument("--cold", type=int, choices=WIDTHS, help=argparse.SUPPRESS)
    args = parser.parse_args()
    plate = args.plate.resolve()
    library = args.libraries.resolve() / "Copenhagen.tools"
    alternate = library.with_name("Carbide3D.json")
    # Preserve the interpreter's venv even when bin/python is a symlink.
    reader = Path(os.environ["QCAM_READER_PYTHON"]).absolute()
    views = args.views.resolve() if args.views else None
    pins = {library: LIBRARIES[library.name], alternate: LIBRARIES[alternate.name]}
    if not args.cold:
        pins[plate] = SHORT.sha
        if views:
            assert not views.is_relative_to(ROOT)
            views.mkdir(mode=0o700)
    for path, expected in pins.items():
        assert digest(path.read_bytes()) == expected, path.name

    app = W.QApplication([])
    profile = TemporaryDirectory(prefix="plate-replay-profile-")
    shelf = DraftShelf(Path(profile.name).resolve() / "Drafts")
    window = MainWindow(reader_python=reader, recovery=shelf.new())
    try:
        if args.cold:
            place(window, args.cold)
            cold(window, plate, library, views, args.cold)
        else:
            assert window.open_path(library)
            for width in WIDTHS:
                place(window, width)
                assert window.open_path(library) and window.open_path(plate, preview=True)
                wait(lambda: not window.job)
                assert window.simulation.active and not window.simulation.timer.isActive(), window.alert.text()
                test_commands(window, at_home=False)
                with TemporaryDirectory(prefix="plate-replay-native-") as path:
                    folder = Path(path)
                    archive = folder / "edited.qplate"
                    open_editor(window, lambda d: create(d, folder, plate, archive, views, width), width)
                    failed_opens(window, archive, alternate, views, width)
                    if width == 1440:
                        saved_transition(window, archive, library, folder)
                    else:
                        plain_setup(window, plate, folder)
                    relocated = folder / "relocated"
                    relocated.mkdir(mode=0o700)
                    destination = archive.rename(relocated / "portable.qplate")
                    assert not archive.exists()
                    payload = destination.read_bytes()
                    cmd = [sys.executable, "-IB", str(Path(__file__).resolve()), str(destination),
                           str(library.parent), "--cold", str(width)]
                    if views:
                        cmd.extend(("--views", str(views)))
                    result = subprocess.run(cmd, cwd=relocated, capture_output=True, text=True, timeout=150)
                    assert result.returncode == 0, result.stdout + result.stderr
                    assert destination.read_bytes() == payload
                print(f"PASS offscreen plate replay {width}", flush=True)
    finally:
        with patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Discard):
            window.close()
        app.processEvents()
        profile.cleanup()
    for path, expected in pins.items():
        assert digest(path.read_bytes()) == expected, path.name


if __name__ == "__main__":
    main()

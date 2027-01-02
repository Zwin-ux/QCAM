"""Offscreen desktop regression. Fresh private home, no installed clients or accounts."""

import argparse
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import patch

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--reader", type=Path, help="Python environment for the optional STEP kernel")
parser.add_argument("--display", type=Path, help="Trusted compiled Display for development")
parser.add_argument("--assemblies-only", action="store_true")
parser.add_argument("--part-sample", type=Path, help="Check a local P08 sample edited to a 66 mm slot")
parser.add_argument("--software", action="store_true", help="Exercise the CPU fallback")
parser.add_argument("--captures", type=Path, help="New directory for screenshots")
parser.add_argument("--bundle", type=Path, help="Use the staged macOS application resources")
parser.add_argument("--width", type=int, choices=(1024, 1440), action="append")
parser.add_argument(
    "--libraries", type=Path, help="Public Denhac/Copenhagen fixture directory for a bundle test"
)
args = parser.parse_args()
if args.part_sample:
    args.part_sample = args.part_sample.absolute()
if args.libraries:
    args.libraries = args.libraries.absolute()
if not __debug__:
    raise SystemExit("Run with assertions enabled.")
os.umask(0o077)
root = Path(__file__).resolve().parents[1]
if args.bundle:
    root = args.bundle.absolute() / "Contents/Resources/project"
if args.captures:
    args.captures = args.captures.absolute()
    args.captures.mkdir(mode=0o700)
reader = args.reader.absolute() if args.reader else Path(sys.executable)
sys.path[:0] = [str(root), str(root / "engine"), str(Path(__file__).resolve().parent)]

from studio import launch

temp = tempfile.TemporaryDirectory(prefix="create-studio-check-")
scratch = Path(temp.name)
os.environ.clear()
os.environ.update(
    HOME=str(scratch),
    TMPDIR=str(scratch),
    PATH=os.defpath,
    LANG="en_US.UTF-8",
    QT_QPA_PLATFORM="offscreen",
    XDG_CONFIG_HOME=str(scratch),
    XDG_CACHE_HOME=str(scratch),
)
guard = launch.quiet_guard()

from PySide6 import QtCore as C, QtWidgets as W
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
import project
from studio import conversation, inspection, handoff, language, transport
from studio.window import Window
from studio.review import fingerprint

application = launch.setup()
expects_step = bool(args.reader) or project.has_step()
renderer = None if args.software else args.display.absolute() if args.display else launch.safe_renderer()
exceptions = []


def catch_error(kind, exc, tb):
    sys.__excepthook__(kind, exc, tb)
    exceptions.append(kind)


sys.excepthook = catch_error


def wait(condition, seconds=45):
    start = time.monotonic()
    while not condition() and time.monotonic() < start + seconds:
        QTest.qWait(14)
    assert condition(), "Timed out waiting for desktop"
    QTest.qWait(90)
    assert not exceptions


def press(widget):
    assert widget.isEnabled() and widget.isVisible(), widget.accessibleName()
    QTest.mouseClick(widget, Qt.LeftButton)
    QTest.qWait(65)


def capture(widget, tag):
    assert not exceptions
    view = widget.grab()
    assert not view.isNull()
    if args.captures:
        path = args.captures / f"{widget.width()}-{tag}.png"
        assert not path.exists() and view.save(str(path))


def loaded(ui):
    return ui._pending is None and ui.opening is None and ui.canvas.ready


def send(ui, text, by_button=False):
    ui.chat.prefill(text)
    assert ui.chat.prompt.hasFocus()
    if by_button:
        press(ui.chat.submit_button)
    else:
        QTest.keyClick(ui.chat.prompt, Qt.Key_Return)
    wait(lambda: loaded(ui))


def drag(canvas, button, delta):
    start = canvas.rect().center()
    end = start + delta
    QTest.mousePress(canvas, button, Qt.NoModifier, start)
    QTest.mouseMove(canvas, end, 14)
    QTest.mouseRelease(canvas, button, Qt.NoModifier, end)
    wait(lambda: canvas.ready)


def ensure_last_reply(ui):
    box = ui.chat.scroll.viewport()
    block = ui.chat.messages[-1]
    bottom = block.mapTo(box, block.rect().bottomRight())
    assert 12 < bottom.y() <= box.height(), (bottom.y(), box.height())
    assert block.height() > 20 and block.isVisible()


def command(ui, query, expected, invoke=False):
    seen = []

    def search():
        dialog = W.QApplication.activeModalWidget()
        if not dialog:
            return
        try:
            field = dialog.findChild(W.QLineEdit)
            matches = dialog.findChild(W.QListWidget)
            QTest.keyClicks(field, query)
            seen.extend(matches.item(i).text() for i in range(matches.count()))
            if invoke and matches.count():
                QTest.keyClick(field, Qt.Key_Return)
                return
        finally:
            if dialog.isVisible():
                dialog.reject()

    C.QTimer.singleShot(80, search)
    QTest.keyClick(ui.focusWidget() or ui, Qt.Key_K, Qt.ControlModifier)
    QTest.qWait(130)
    assert not exceptions and seen == expected, (query, seen)
    ui.activateWindow()
    QTest.qWait(30)


def enter_note(ui, action="add"):
    completed = []

    def fill():
        dialog = W.QApplication.activeModalWidget()
        if not dialog:
            return
        try:
            entry = dialog.findChild(W.QLineEdit)
            why = dialog.findChild(W.QPlainTextEdit)
            kind = dialog.findChild(W.QComboBox)
            box = dialog.findChild(W.QDialogButtonBox)
            save = box.button(W.QDialogButtonBox.Save)
            if action == "add":
                assert not save.isEnabled() and not entry.text()
                kind.setCurrentText("Open question")
                QTest.keyClicks(entry, "Confirm the mating pattern")
                why.setPlainText("x" * 1001)
                assert not save.isEnabled()
                why.setPlainText("Only four bolt positions carry over.\nCheck the other half.")
                assert save.isEnabled()
                capture(dialog, str(ui.width()) + "-note")
                press(save)
            elif action == "edit":
                assert entry.text() == "Confirm the mating pattern"
                entry.setText("Verify mating plate")
                kind.setCurrentText("Decision")
                press(save)
            elif action == "cancel":
                entry.setText("Draft")
                dialog.reject()
            else:
                remove = next(
                    b for b in box.buttons() if box.buttonRole(b) == W.QDialogButtonBox.DestructiveRole
                )
                press(remove)
            completed.append(True)
        finally:
            if dialog.isVisible():
                dialog.reject()

    C.QTimer.singleShot(70, fill)
    press(ui.reviewer.edit_note)
    assert completed and not exceptions
    ui.activateWindow()
    QTest.qWait(65)


def review_notes(ui):
    rev = ui.reviewer
    assert rev.n == 3 and not ui.notes and not ui.unsaved_note
    original = rev.package()
    enter_note(ui)
    assert ui.unsaved_note and ui.notes[3]["type"] == "Open question"
    assert rev.package() == original
    capture(ui, "noted")
    enter_note(ui, "cancel")
    assert ui.notes[3]["text"] == "Confirm the mating pattern"
    enter_note(ui, "edit")
    assert ui.notes[3]["text"] == "Verify mating plate"
    assert ui.notes[3]["type"] == "Decision"
    ui.show_revision(2)
    assert rev.edit_note.text().startswith("Add")
    ui.show_revision(3)
    assert rev.edit_note.text().startswith("Edit")
    with patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Cancel):
        ui.new_project()
        assert not ui.safe_to_replace()
        assert not ui.close() and ui.isVisible()
    with (
        patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Save),
        patch.object(W.QFileDialog, "getSaveFileName", return_value=("", "")),
    ):
        assert not ui.confirm_note_exit()
    assert ui.index == 2 and ui.unsaved_note and not ui._closing
    assert rev.package() == original


def verify_mounting(ui, work):
    output = work / "mounting.json"
    completed = []

    def exercise():
        dialog = W.QApplication.activeModalWidget()
        if not dialog:
            return
        try:
            assert len(dialog.report["shared"]) == 4 and len(dialog.report["left_only"]) == 4
            assert len(dialog.report["right_only"]) == 8
            assert dialog.report["center_bore"]["status"] == "same"
            assert dialog.table.rowCount() == 16 and dialog.plot.active == 0
            assert dialog.width() <= ui.width() and dialog.height() <= ui.height()
            QTest.keyClick(dialog.table, Qt.Key_Down)
            assert dialog.plot.active == 1
            assert "Bolt hole 3" in dialog.explain.text() and "Bolt hole 4" in dialog.explain.text()
            for bad in ("1.2.5", "0", "5 mm", "1e9", ".0000000001"):
                dialog.pin.setText(bad)
                assert not dialog.save.isEnabled() and dialog.report is None
            dialog.pin.setText("6.1")
            assert "exceeds" in dialog.result.text()
            dialog.pin.setText("6")
            assert "Line to line" in dialog.result.text()
            dialog.pin.clear()
            QTest.keyClicks(dialog.pin, "5.95")
            assert "+0.05 mm" in dialog.result.text() and dialog.save.isEnabled()
            capture(dialog, str(ui.width()) + "-mounts")
            with patch.object(W.QFileDialog, "getSaveFileName", return_value=(str(output), "")):
                press(dialog.save)
            doc = json.loads(output.read_bytes())
            assert doc["comparison"] == dialog.report
            for n, key in [(2, "prior"), (3, "current")]:
                assert doc[key]["revision"] == n and doc[key]["sha256"] == fingerprint(ui.revisions[n - 1])
            completed.append(True)
            press(dialog.done_button)
        finally:
            if dialog.isVisible():
                dialog.reject()

    C.QTimer.singleShot(90, exercise)
    press(ui.reviewer.mounts)
    assert completed and not exceptions
    ui.activateWindow()
    QTest.qWait(60)


def verify_proposal(ui):
    for accept in (False, True):
        finished = []

        def answer():
            dialog = W.QApplication.activeModalWidget()
            if not dialog:
                return
            try:
                assert dialog.findChild(W.QPlainTextEdit).toPlainText() == "A longer plate. <b>100</b> mm"
                bounds = {field.text(): field for field in dialog.findChildren(W.QLabel)}
                for value in ("Thickness", "6 mm", "Width", "32 mm", "Length", "100 mm"):
                    field = bounds[value]
                    assert (
                        not field.visibleRegion().isEmpty() and field.height() >= field.fontMetrics().height()
                    )
                    assert field.mapTo(dialog, field.rect().bottomRight()).y() < dialog.height()
                box = dialog.findChild(W.QDialogButtonBox)
                reject = next(b for b in box.buttons() if box.buttonRole(b) == W.QDialogButtonBox.RejectRole)
                assert reject.isDefault()
                if accept:
                    capture(dialog, str(ui.width()) + "-proposal")
                    press(
                        next(b for b in box.buttons() if box.buttonRole(b) == W.QDialogButtonBox.AcceptRole)
                    )
                else:
                    QTest.keyClick(dialog, Qt.Key_Escape)
                finished.append(True)
            finally:
                if dialog.isVisible():
                    dialog.reject()

        C.QTimer.singleShot(80, answer)
        choice = ui.review_proposal(
            "codex", "A longer plate. <b>100</b> mm", language.parse("Make a 100 x 32 x 6 mm plate.")
        )
        assert finished and choice == accept and not exceptions
    ui.activateWindow()
    QTest.qWait(60)


def run_stock(ui, work):
    from studio.stock_panel import UNITS
    import math

    pane = ui.cutters
    player = ui.stock
    canvas = ui.canvas
    assert len(pane.simulations) == 2
    planned = ["Preview stock removal · Library A", "Preview stock removal · Library B"]
    assert [name for name, _ in ui.action_list() if name.startswith("Preview stock")] == planned
    old_spec = ui.revisions[2]["spec"].copy()
    before = ui.reviewer.package()
    command(ui, "preview stock removal", planned, invoke=True)
    wait(lambda: canvas.ready)
    assert ui.width() in (1024, 1440) and ui.height() in (680, 900)
    assert player.isVisible() and player.plan and player.state["progress"] == 0
    assert not ui.dimensions.isEnabled() and not ui.export.isEnabled() and not canvas.cam_focus
    assert player.plan["steps"][0]["row"] == 15 and player.plan["omitted"][0]["bit"] == 0
    assert player.plan["library_sha256"] == pane.pair["left_library_sha256"]
    assert not any(title.startswith("Preview stock") for title, _ in ui.action_list())
    assert math.isclose(player.plan["blank_mm3"], math.pi * 60**2 * 8)
    assert player.slider.maximum() == UNITS * 12
    capture(ui, "stock-blank")
    player.slider.setFocus()
    QTest.keyClick(player.slider, Qt.Key_Right)
    assert math.isclose(player.state["progress"], 1 / UNITS)
    player.slider.setValue(UNITS * 3 + UNITS // 2)
    wait(lambda: canvas.ready)
    assert player.state["active_depth_mm"] == 4 and "4 of 8 mm" in player.description.text()
    assert math.isclose(player.state["removed_mm3"], math.pi * 9 * 8 * 3.5)
    assert not player.state["mask"] & 1
    press(ui.view_buttons["Iso"])
    wait(lambda: canvas.ready)
    capture(ui, "stock-partial")
    saved = work / "stock.json"
    with patch.object(W.QFileDialog, "getSaveFileName", return_value=(str(saved), "")):
        press(player.save)
    evidence = json.loads(saved.read_bytes())
    assert evidence["frame"] == player.state and evidence["plan"] == player.plan
    assert evidence["bundle_sha256"] == ui.revisions[2]["sha256"]["part.zip"]
    assert bytes(str(Path.home()), "utf8") not in saved.read_bytes()
    protected = saved.read_bytes()
    # A source mismatch invalidates a save even when the display still has a valid snapshot.
    model = ui.output / ui.revisions[2]["folder"] / "model.step"
    original = model.read_bytes()
    interrupted = work / "interrupted.json"

    def invalidate_at_destination(*args, **kwargs):
        model.write_bytes(b"Changed in save picker")
        return str(interrupted), ""

    try:
        with patch.object(W.QFileDialog, "getSaveFileName", side_effect=invalidate_at_destination) as picker:
            press(player.save)
        picker.assert_called_once()
        assert not interrupted.exists() and "recheck" in ui.statusBar().currentMessage().casefold()
    finally:
        model.write_bytes(original)
    with patch.object(W.QFileDialog, "getSaveFileName", side_effect=AssertionError("Unverified save")):
        try:
            model.write_bytes(b"Invalid scratch fixture")
            press(player.save)
            assert "recheck" in ui.statusBar().currentMessage().casefold()
        finally:
            model.write_bytes(original)
    assert saved.read_bytes() == protected
    press(player.back)
    assert player.state["progress"] == 3
    press(player.forward)
    assert player.state["progress"] == 4
    player.slider.setFocus()
    QTest.keyClick(player.slider, Qt.Key_End)
    wait(lambda: canvas.ready)
    assert player.state["completed"] == 12 and player.state["mask"] == 8190
    assert math.isclose(player.state["excess_mm3"], math.pi * 30**2 * 8)
    assert "22,619.467" in player.excess.text()
    assert not player.end.isEnabled() and not player.forward.isEnabled()
    capture(ui, "stock-finish")
    QTest.keyClick(player.slider, Qt.Key_Space)
    wait(lambda: player.state["progress"] > 0)
    assert player.timer.isActive()
    QTest.keyClick(player.slider, Qt.Key_Escape)
    assert not player.timer.isActive() and player.plan
    press(player.end)
    press(player.start)
    assert not player.state["mask"] and not player.state["removed_mm3"]
    player.slider.setValue(UNITS * 12 - 4)
    press(player.play)
    wait(lambda: not player.timer.isActive() and canvas.ready)
    assert player.state["completed"] == 12
    press(player.exit)
    wait(lambda: canvas.ready)
    assert not player.plan and canvas.stock_plan is None and ui.deck.currentIndex() == 3
    assert ui.export.isEnabled() and ui.dimensions.isEnabled() and not pane.task
    assert ui.reviewer.package() == before and ui.revisions[2]["spec"] == old_spec
    press(pane.simulations[1])
    assert (
        player.plan["steps"][0]["row"] == 10
        and player.plan["library_sha256"] == pane.pair["right_library_sha256"]
    )
    press(player.play)
    wait(lambda: player.state["progress"] > 0)
    press(ui.panel)
    assert not player.timer.isActive()
    press(ui.panel)
    press(player.play)
    assert player.timer.isActive()
    # Return to the caller while animating. The next revision must close this study.
    print(
        ui.width(),
        "Stock blank, partial and final depth, keyboard, A/B, content binding and cancellation passed",
        flush=True,
    )


def run_cam(ui, work):
    if not args.libraries:
        return
    assert args.bundle and args.reader
    root = args.libraries
    lib1 = root / "Denhac.json"
    lib2 = root / "Copenhagen.tools"
    assert (
        hashlib.sha256(lib1.read_bytes()).hexdigest()
        == "2bffc78c02e28dd581cc141cf3337fce87a36f20fd639fcf8d6eb8096644853f"
    )
    assert (
        hashlib.sha256(lib2.read_bytes()).hexdigest()
        == "dd4aa45bdd576dd5026334f9a27d2fd197107aadc14aaea92fb8551e8d8aa473"
    )
    pane = ui.cutters
    assert pane.available and ui.cam.isVisible() and ui.cam.isEnabled()
    press(ui.cam)
    assert pane.isVisible() and pane.library is None
    with patch.object(W.QFileDialog, "getOpenFileName", return_value=(str(lib1), "")):
        press(pane.load)
    wait(lambda: not pane.task, 67)
    assert pane.report and not pane.failure, pane.failure
    findings = pane.report["features"]
    assert len(findings) == 13 and sum(f["status"] == "full" for f in findings) == 12
    assert pane.report["unclassified_faces"] == 3
    item, button = pane.picks[0]
    assert item["status"] == "unresolved" and item["diameter_mm"] == 60
    press(button)
    wait(lambda: ui.canvas.ready)
    assert ui.canvas.view == "Top" and ui.canvas.cam_focus == item
    capture(ui, "cam-bore")
    second, button = pane.picks[1]
    press(button)
    assert ui.canvas.cam_focus == second and second["row"] == 15
    out = work / "check.json"
    with patch.object(W.QFileDialog, "getSaveFileName", return_value=(str(out), "")):
        press(pane.save)
    assert (
        json.loads(out.read_bytes()) == pane.report
        and bytes(str(Path.home()), "utf8") not in out.read_bytes()
    )
    press(ui.dimensions)
    assert not button.isChecked() and not ui.canvas.cam_focus and ui.canvas.show_dimensions
    capture(ui, "cam-measure")
    press(ui.dimensions)
    with patch.object(W.QFileDialog, "getOpenFileName", return_value=(str(lib1), "")):
        press(pane.compare)
        assert not pane.task and not pane.pair and "match byte" in pane.failure
    with patch.object(W.QFileDialog, "getOpenFileName", return_value=(str(lib2), "")):
        press(pane.compare)
    wait(lambda: not pane.task, 70)
    assert pane.pair and pane.report and not pane.failure, pane.failure
    pair = pane.pair
    assert pair["step_sha256"] == fingerprint(ui.revisions[2])
    assert len(pair["rows"]) == 13
    common = [r for r in pair["rows"] if r["left"]["status"] == "full"]
    assert len(common) == 12 and all(r["left"]["row"] == 15 and r["right"]["row"] == 10 for r in common)
    assert all(r["choice_changed"] and r["coverage"] == "unchanged" for r in common)
    press(pane.picks[0][1])
    assert ui.canvas.cam_focus == item
    capture(ui, "cam-pair")
    pair_file = work / "paired.json"
    with patch.object(W.QFileDialog, "getSaveFileName", return_value=(str(pair_file), "")):
        press(pane.save)
    pair_data = json.loads(pair_file.read_bytes())
    assert pair_data["rows"] == pair["rows"] and pair_data["revision"] == 3
    assert b"Denhac.json" not in pair_file.read_bytes() and b"Copenhagen.tools" not in pair_file.read_bytes()
    run_stock(ui, work)
    press(ui.back)
    assert not ui.stock.plan and not ui.stock.timer.isActive() and not ui.canvas.stock_plan
    assert not pane.pair and not pane.other
    assert ui.index == 1 and pane.task and pane.report is None
    press(ui.back)
    assert ui.index == 0 and pane.report is None
    wait(lambda: not pane.task, 70)
    assert pane.report and pane.report["sources_sha256"]["part"] == fingerprint(ui.revisions[0])
    assert pane.picks[0][0]["diameter_mm"] == 48
    with patch.object(W.QFileDialog, "getOpenFileName", return_value=(str(lib2), "")):
        press(pane.load)
    wait(lambda: not pane.task, 65)
    assert pane.report and pane.picks[1][0]["row"] == 10
    capture(ui, "cam-changed")
    press(ui.next)
    press(pane.stop_button)
    wait(lambda: not pane.task)
    assert pane.report is None and "cancel" in pane.failure
    press(pane.forget)
    assert pane.library is None and not pane.report
    press(ui.next)
    wait(lambda: ui.canvas.ready)
    assert ui.index == 2 and pane.task is None
    press(ui.talk)
    assert ui.canvas.cam_focus is None
    print(ui.width(), "CAM revision and library changes, pinned results and cancellation passed", flush=True)


def check_continuity(ui):
    folder = ui.output / "Project recovery"
    earlier = {f: f.read_bytes() for f in folder.glob("*.createproject")}
    assert ui.index == 1
    original = [item["sha256"] for item in ui.revisions]

    def choose(action, query, tag, cancel=False):
        seen = []

        def pick():
            dialog = application.activeModalWidget()
            try:
                search = dialog.findChild(W.QLineEdit)
                tree = dialog.findChild(W.QTreeWidget)
                if action is ui.timeline_action:
                    first = tree.topLevelItem(1)
                    assert first.text(2) == "Slotted plate · " + ui.revisions[0]["size"]
                    assert ui.history_menu.actions()[-1].text().endswith(first.text(2))
                    assert "Slot width 15 mm" in first.toolTip(2)
                    QTest.keyClicks(search, "slot width 15")
                    assert tree.topLevelItemCount() == 1
                    assert tree.currentItem().text(0).startswith("R01")
                    search.clear()
                QTest.keyClicks(search, "no results here")
                assert tree.topLevelItemCount() == 0
                search.clear()
                QTest.keyClicks(search, query)
                assert tree.currentItem() is not None
                capture(dialog, f"{ui.width()}-{tag}")
                seen.append(tree.currentItem().text(0))
                QTest.keyClick(search, Qt.Key_Escape if cancel else Qt.Key_Return)
            finally:
                if dialog.isVisible():
                    dialog.reject()

        C.QTimer.singleShot(90, pick)
        action.trigger()
        assert not exceptions and seen
        ui.activateWindow()
        wait(lambda: loaded(ui))

    command(ui, "revision timeline", ["View revision history…"])
    command(ui, "version history", ["View revision history…"])
    command(ui, "project catalog", ["Organize projects…"])
    command(ui, "project library", ["Browse backups…"])
    command(ui, "save recovery copy", ["Back up project"])
    command(ui, "back up project", ["Back up project", "Browse backups…"])
    ui.focus_prompt()
    ui.props.setChecked(True)
    assert ui.deck.currentIndex() == 1 and ui.props.isChecked() and not ui.talk.isChecked()
    ui.talk.setChecked(True)
    assert ui.deck.currentIndex() == 0 and ui.talk.isChecked() and not ui.props.isChecked()
    ui.focus_prompt()
    ui.rebuild_history()
    assert ui.history_menu.actions()[0] is ui.timeline_action
    assert ui.new_menu.actions().count(ui.timeline_action) == 1
    assert ui.save_saved in ui.chat_menu.actions() and ui.open_saved in ui.chat_menu.actions()
    assert ui.new_menu.sizeHint().height() < ui.height()
    choose(ui.timeline_action, "R01", "timeline-cancel", True)
    assert ui.index == 1 and set(folder.glob("*.createproject")) == set(earlier)
    ui.recover_action.trigger()
    (first,) = set(folder.glob("*.createproject")) - earlier.keys()
    raw = first.read_bytes()
    assert conversation.parse_project(raw)["active"] == 2
    assert not (first.stat().st_mode & 0o077 or folder.stat().st_mode & 0o077)
    choose(ui.timeline_action, "plate", "timeline")
    assert ui.index == 0 and ui.export.accessibleName() == "Export revision 01"
    ui.recover_action.trigger()
    (second,) = set(folder.glob("*.createproject")) - earlier.keys() - {first}
    assert first.read_bytes() == raw and conversation.parse_project(second.read_bytes())["active"] == 1
    press(ui.next)
    wait(lambda: loaded(ui))
    old = ui.revisions[0]["folder"]
    with patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Yes):
        choose(ui.library_action, second.stem.split("-")[-1], "library")
    assert ui.index == 0 and ui.revisions[0]["folder"] != old
    assert original == [item["sha256"] for item in ui.revisions]
    assert not ui.statusBar().currentMessage()
    invalid = f"invalid-{ui.width()}.createproject"
    (folder / invalid).write_bytes(b"{}")
    choose(ui.library_action, invalid, "invalid")
    assert ui.index == 0 and original == [item["sha256"] for item in ui.revisions]
    with patch("studio.continuity.documents.publish", side_effect=OSError):
        ui.recover_action.trigger()
    assert first.read_bytes() == raw and len(list(folder.glob("*.createproject"))) == len(earlier) + 3
    assert all(f.read_bytes() == data for f, data in earlier.items())


def check_part(ui, work):
    part = work / "model.qpart"
    expected = dict(language.parse("Build P08."), slot_length=66)
    raw = (args.part_sample / part.name).read_bytes() if args.part_sample else json.dumps(expected).encode()
    part.write_bytes(raw)
    c = ui.chat
    c.choose("codex")
    with patch.object(W.QFileDialog, "getOpenFileName", return_value=("", "")):
        ui.open_part.trigger()
    assert c.provider == "codex" and not c.messages
    with patch.object(W.QFileDialog, "getOpenFileName", return_value=(str(part), "")):
        command(ui, "open part", ["Open part…"], invoke=True)
    assert c.provider == "local" and not ui.open_part.isEnabled()
    wait(lambda: loaded(ui))
    assert ui.index == 0 and ui.revisions[0]["spec"] == expected
    assert ui.turns[0]["provider"] == "local" and ui.turns[0]["request"].startswith("Open part ·")
    assert ui.revisions[0]["step"] == expects_step
    if args.part_sample:
        mesh = (args.part_sample / "model.stl").read_bytes()
        assert ui.revisions[0]["sha256"]["model.stl"] == hashlib.sha256(mesh).hexdigest()
    capture(ui, "imported-part")
    ui.focus_prompt()
    send(ui, "Set slot_length=70 units=mm")
    assert ui.index == 1 and ui.revisions[1]["spec"] == dict(expected, slot_length=70)
    assert ui.revisions[0]["spec"] == expected and part.read_bytes() == raw

    def dimension_order():
        return [
            w.accessibleName().split(" · ")[0]
            for w in ui.inspect.widget().findChildren(W.QPushButton)
            if w.property("role") == "property"
        ]

    order = dimension_order()
    assert order[:3] == ["Edit length", "Edit width", "Edit thickness"]
    assert order[-2:] == ["Edit slot length", "Edit slot width"]
    capture(ui, "edited-part")
    saved = work / "Plate.createproject"
    with patch.object(W.QFileDialog, "getSaveFileName", return_value=(str(saved), "")):
        command(ui, "save project as", ["Save project as…"], invoke=True)
        frozen = saved.read_bytes()
        assert b"Set slot_length" not in frozen
        ui.save_project_action.trigger()
        assert saved.read_bytes() == frozen
    previous = list(ui.revisions)
    with patch.object(W.QFileDialog, "getOpenFileName", return_value=(str(saved), "")):
        with patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Cancel):
            ui.open_project_action.trigger()
        assert ui.revisions == previous and not ui.opening
        with patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Yes):
            command(ui, "open project", ["Open project…"], invoke=True)
            wait(lambda: loaded(ui))
    assert ui.index == 1 and ui.revisions[0]["folder"] != previous[0]["folder"]
    assert not ui.statusBar().currentMessage()
    assert [r["sha256"] for r in ui.revisions] == [r["sha256"] for r in previous]
    assert not ui.restore_action.isEnabled()
    check_exports(ui, work)
    check_repeated_menus(ui)
    check_continuity(ui)
    selected = work / "Earlier.createproject"
    with patch.object(W.QFileDialog, "getSaveFileName", return_value=(str(selected), "")):
        ui.save_project_action.trigger()
    assert conversation.parse_project(selected.read_bytes())["active"] == 1
    press(ui.next)
    wait(lambda: loaded(ui))
    assert ui.index == 1
    with (
        patch.object(W.QFileDialog, "getOpenFileName", return_value=(str(selected), "")),
        patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Yes),
    ):
        ui.open_project_action.trigger()
        wait(lambda: loaded(ui))
    assert ui.index == 0 and [r["sha256"] for r in ui.revisions] == [r["sha256"] for r in previous]
    assert ui.export.accessibleName() == "Export revision 01"
    assert dimension_order() == order
    ui.notify_status("Exported a checked copy.")
    press(ui.next)
    wait(lambda: loaded(ui))
    assert ui.index == 1 and dimension_order() == order
    assert not ui.statusBar().currentMessage() and not ui.statusBar().isVisible()
    press(ui.back)
    wait(lambda: loaded(ui))
    retained = list(ui.revisions)
    broken = work / "Damaged.createproject"
    broken.write_bytes(b"{}")
    ui.notify_status("Exported a checked copy.")
    with patch.object(W.QFileDialog, "getOpenFileName", return_value=("", "")):
        ui.open_project_action.trigger()
    assert ui.statusBar().currentMessage() == "Exported a checked copy."
    with (
        patch.object(W.QFileDialog, "getOpenFileName", return_value=(str(broken), "")),
        patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Yes),
    ):
        ui.open_project_action.trigger()
    assert ui.index == 0 and ui.revisions == retained and not ui.opening
    assert not ui.statusBar().currentMessage() and not ui.statusBar().isVisible()
    assert c.prompt.hasFocus() and c.provider == "local"
    assert any("another copy" in label.text() for label in c.messages[-1].findChildren(W.QLabel))
    QTest.qWait(100)
    ensure_last_reply(ui)
    capture(ui, "damaged-project")
    broken.write_bytes(b"")
    ui.notify_status("Exported a checked copy.")
    with patch.object(W.QFileDialog, "getOpenFileName", return_value=(str(broken), "")):
        ui.open_project_action.trigger()
    assert ui.index == 0 and ui.revisions == retained and not ui.opening
    assert not ui.statusBar().currentMessage() and not ui.statusBar().isVisible()
    assert any("nonempty" in label.text() for label in c.messages[-1].findChildren(W.QLabel))
    c.prefill("Keep my draft")
    ui.restore_action.trigger()
    assert c.prompt.toPlainText() == "Keep my draft" and ui._pending is None and len(ui.revisions) == 2
    c.prompt.clear()
    command(ui, "restore as new", ["Duplicate revision"], invoke=True)
    wait(lambda: loaded(ui))
    assert ui.index == 2 and ui.revisions[2]["spec"] == expected and ui.parent_number(3) == 1
    assert ui.revisions[1]["spec"]["slot_length"] == 70 and saved.read_bytes() == frozen
    assert not ui.statusBar().currentMessage()
    capture(ui, "project-restored")
    if expects_step:
        check_mill_pair(ui, work, 3, 0)
    else:
        files_match_page(ui, work, 3)
    with (
        patch.object(W.QFileDialog, "getOpenFileName", return_value=(str(saved), "")),
        patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Yes),
    ):
        ui.open_project_action.trigger()
        wait(lambda: loaded(ui))
    assert ui.index == 1 and len(ui.revisions) == 2
    print(ui.width(), "Create project save, verification, cancel, reopen and restore passed", flush=True)
    c.prefill("Keep my draft")
    with patch.object(W.QFileDialog, "getOpenFileName") as picker:
        ui.open_part.trigger()
        picker.assert_not_called()
    assert c.prompt.toPlainText() == "Keep my draft"
    c.prompt.clear()
    with patch.object(W.QFileDialog, "getOpenFileName", return_value=(str(part), "")):
        for bad in (b"{}", b"x" * 8193):
            part.write_bytes(bad)
            ui.open_part.trigger()
            assert ui.index == 1 and len(ui.revisions) == 2 and ui._pending is None
    part.write_bytes(raw)

    def change_revision(*_):
        ui.show_revision(1)
        return str(part), ""

    with patch.object(W.QFileDialog, "getOpenFileName", side_effect=change_revision):
        ui.open_part.trigger()
    assert ui.index == 0 and ui._pending is None and len(ui.revisions) == 2
    with patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Yes):
        press(ui.new)
    assert ui.index == -1 and not c.messages
    print(
        ui.width(), "Local part import, slot edit, draft, cancellation and stale selection passed", flush=True
    )


def files_match_page(ui, work, current):
    assert ui.revision_pair() == (1, current) and ui.compare_action.isEnabled()
    path = work / f"compare-r01-r{current:02d}.html"
    with patch.object(W.QFileDialog, "getSaveFileName", return_value=(str(path), "")) as picker:
        ui.compare_action.trigger()
        assert Path(picker.call_args.args[2]).name == path.name
    page = path.read_bytes()
    assert b"__PAIR__" not in page and b"Set slot_length" not in page
    assert f"rev-{current:02d}.qpart".encode() in page
    assert (b"rev-01.step" in page) == expects_step
    return page


def check_mill_pair(ui, work, current, delta):
    import zipfile

    assert ui.revision_pair(mill=True) == (1, current)
    name = f"create-mill-r01-r{current:02d}.zip"
    target = work / name
    with patch.object(W.QFileDialog, "getSaveFileName", return_value=(str(target), "")) as picker:
        ui.mill_action.trigger()
        assert Path(picker.call_args.args[2]).name == name
    with zipfile.ZipFile(target) as source:
        changes = json.loads(source.read("changes.json"))
        assert changes["nominal_volume_delta_mm3"] == delta
        assert changes["changes"] == (
            {"slot_length": {"before": 66, "after": 70, "unit": "mm"}} if delta else {}
        )
        inventory = {"README.txt", "changes.json", "compare.html"}
        assert files_match_page(ui, work, current) == source.read("compare.html")
        for key, number in (("parent", 1), ("selected", current)):
            info = changes[key]
            assert info["revision"] == number
            revision = ui.revisions[number - 1]
            for field, suffix, original in (
                ("step", "step", "model.step"),
                ("part", "qpart", "parameters.json"),
            ):
                path = f"rev-{number:02d}.{suffix}"
                assert info[field] == path
                assert (
                    hashlib.sha256(source.read(path)).hexdigest()
                    == info[field + "_sha256"]
                    == revision["sha256"][original]
                )
                inventory.add(path)
            assert language.part_file(source.read(info["part"])) == revision["spec"]
        assert sorted(source.namelist()) == sorted(inventory)


def check_repeated_menus(ui):
    # Dismissing either popup must leave the shared File actions usable.
    for _ in range(2):
        for control, menu in ((ui.export, ui.file_menu), (ui.history, ui.history_menu)):
            menu.popup(control.mapToGlobal(C.QPoint(0, control.height())))
            wait(menu.isVisible)
            QTest.keyClick(menu, Qt.Key_Escape)
            wait(lambda: not menu.isVisible())
    ui.activateWindow()
    ui.focus_prompt()
    wait(lambda: ui.isActiveWindow() and ui.chat.prompt.hasFocus(), 4)
    assert ui.history_menu.actions().count(ui.timeline_action) == 1
    assert ui.file_menu.actions().count(ui.save_project_action) == 1
    assert ui.file_menu.actions().count(ui.save_saved) == 1
    for control, index in ((ui.back, 0), (ui.next, 1)):
        press(control)
        wait(lambda: loaded(ui))
        number = f"{index + 1:02d}"
        assert ui.index == index and ui.history.text() == f"Rev {number}"
        assert ui.export.text() == f"Export · {number}"
        assert ui.export.accessibleName() == f"Export revision {number}"
        assert ui.next.isEnabled() == (index == 0) and ui.back.isEnabled() == (index == 1)
        command(ui, "open project", ["Open project…"])


def check_exports(ui, work):
    import zipfile

    menu = ui.file_menu
    menu.popup(ui.export.mapToGlobal(C.QPoint(0, ui.export.height())))
    wait(menu.isVisible)
    assert menu.height() < ui.height() and menu.width() < ui.width()
    entries = {action.text(): action for action in ui.file_menu.actions()}
    assert ("STEP for SolidWorks or Fusion…" in entries) == expects_step
    assert ui.export.accessibleName() == "Export revision 02"
    assert ui.mill_action.isEnabled() == expects_step
    assert ("Export pair for Create Mill · R01 → R02…" in entries) == expects_step
    glb = work / "model.glb"
    for _ in menu.actions():
        if menu.activeAction() == entries["GLB for Blender…"]:
            break
        QTest.keyClick(menu, Qt.Key_Down)
    assert menu.activeAction() == entries["GLB for Blender…"]
    capture(menu, f"export-menu-{ui.width()}")
    with patch.object(W.QFileDialog, "getSaveFileName", return_value=(str(glb), "")):
        QTest.keyClick(menu, Qt.Key_Return)
        wait(lambda: not menu.isVisible())
    ui.activateWindow()
    ui.focus_prompt()
    wait(lambda: ui.isActiveWindow() and ui.chat.prompt.hasFocus(), 4)
    raw = glb.read_bytes()
    assert raw[:4] == b"glTF"
    scene = json.loads(raw[20 : 20 + int.from_bytes(raw[12:16], "little")])
    assert scene["nodes"][0]["name"] == scene["meshes"][0]["name"] == "R02 · Plate · 70 × 15 mm slot"
    package = work / "exports.zip"
    with patch.object(W.QFileDialog, "getSaveFileName", return_value=(str(package), "")):
        entries["All available formats (.zip)…"].trigger()
    with zipfile.ZipFile(package) as files:
        assert files.read("model.glb") == glb.read_bytes()
        assert json.loads(files.read("model.qpart")) == ui.revisions[ui.index]["spec"]
        assert ("model.step" in files.namelist()) == expects_step
        assert files.read("model.3mf").startswith(b"PK")

    if expects_step:
        check_mill_pair(ui, work, 2, -480)
    else:
        files_match_page(ui, work, 2)
    target = work / "stale"

    def stale(*_args, **_options):
        ui.show_revision(1)
        return str(target), ""

    saves = [
        entries["3MF for 3D printing…"].trigger,
        ui.save_session,
        ui.reviewer.export_zip,
        entries["Save comparison as HTML · R01 → R02…"].trigger,
    ]
    if expects_step:
        saves.append(ui.mill_action.trigger)
    for save in saves:
        with patch.object(W.QFileDialog, "getSaveFileName", side_effect=stale) as picker:
            save()
            picker.assert_called_once()
        assert not list(work.glob("stale*"))
        assert ui.index == 0 and not ui.mill_action.isEnabled() and not ui.compare_action.isEnabled()
        ui.show_revision(2)
        with patch.object(W.QFileDialog, "getSaveFileName", return_value=("", "")) as picker:
            save()
            picker.assert_called_once()
        assert ui.index == 1
    with patch.object(W.QFileDialog, "getSaveFileName", return_value=("", "")):
        entries["Editable part for Create (.qpart)…"].trigger()
    wait(lambda: ui.restore_action.isEnabled() == (ui.index < len(ui.revisions) - 1), 4)
    print(
        ui.width(),
        "Mesh and solid export bundle, stale revision and cancellation passed",
        "Metal" if ui.canvas._proc else "CPU",
        flush=True,
    )


def run(width):
    height = 680 if width == 1024 else 900
    ui = Window(reader, renderer)
    ui.resize(width, height)
    ui.show()
    ui.activateWindow()
    wait(lambda: ui.chat.prompt.hasFocus())
    try:
        work = scratch / str(width)
        work.mkdir()
        c = ui.chat
        v = ui.canvas
        assert ui.width() == width and ui.height() == height
        assert c.provider == "local" and not ui.review.isEnabled() and not ui.export.isEnabled()
        assert not transport.available("grok", scratch) and not transport.available("codex", scratch)
        if args.assemblies_only:
            from projects_ui import run as check_projects

            check_projects(ui, press, wait, capture, drag, command, work)
            return
        check_part(ui, work)
        if args.part_sample:
            return
        from clarify_ui import run as check_clarifications

        check_clarifications(ui, send, press, wait, capture)
        QTest.qWait(100)
        assert not c.messages and c.start.isVisible()
        assert c.scroll.verticalScrollBar().value() == c.scroll.verticalScrollBar().minimum()
        capture(ui, "new")
        assert c.agent.isVisible() and c.welcome_title.text() == "Bring your own agent"
        c.prompt.setPlainText("Keep this draft")
        press(c.agent)
        assert c.picker.isVisible() and c.providers["codex"].hasFocus()
        assert c.provider == "local" and not ui._pending
        QTest.keyClick(c.providers["codex"], Qt.Key_Escape)
        assert c.agent.hasFocus() and not c.picker.isVisible()
        assert c.prompt.toPlainText() == "Keep this draft" and not v.welcome.timer.isActive()
        press(c.agent)
        c.providers["codex"].setChecked(True)
        assert c.provider == "codex" and not c.picker.isVisible()
        assert not c.providers["local"].isChecked() and c.picker.trigger.text() == "Codex"
        assert c.prompt.toPlainText() == "Keep this draft" and not ui._pending
        c.prompt.clear()
        c.local_only(True)
        assert not c.agent.isVisible() and c.welcome_title.text() == "Work offline"
        c.local_only(False)
        for tip, (_, request) in zip(c.tips, c.EXAMPLES):
            tip.setFocus(Qt.TabFocusReason)
            assert v.welcome.preview == request
        c.prompt.setFocus()
        command(ui, "review note", [])
        command(ui, "open conversation", ["Open chat…"])
        assert c.picker.trigger.text() == "Offline" and not c.picker.isVisible()
        command(ui, "use codex", [])
        assert c.welcome_hint.text() == "Design parts with Codex or Grok Build."
        command(ui, "choose an agent", ["Choose an agent…"])
        command(ui, "change provider", ["Choose an agent…"], invoke=True)
        assert c.picker.isVisible()
        QTest.keyClick(c.providers["local"], Qt.Key_Up)
        assert c.providers["grok"].hasFocus()
        QTest.keyClick(c.providers["grok"], Qt.Key_Escape)
        assert not c.picker.isVisible() and c.provider == "local"
        assert c.picker.trigger.hasFocus()
        press(c.picker.trigger)
        capture(ui, "providers")
        assert c.picker.geometry().bottom() < c.picker.trigger.mapTo(c, C.QPoint()).y()
        if (root / "assets/providers").is_dir():
            assert all(c.providers[k].mark and not c.providers[k].mark.isNull() for k in ("codex", "grok"))
        QTest.keyClick(c.providers["local"], Qt.Key_Home)
        assert c.providers["codex"].hasFocus()
        QTest.keyClick(c.providers["codex"], Qt.Key_Return)
        assert c.provider == "codex" and c.prompt.hasFocus() and not c.picker.isVisible()
        for key in ("grok", "codex", "local"):
            press(c.picker.trigger)
            assert c.picker.isVisible()
            press(c.providers[key])
            assert c.provider == key and not ui._pending and c.prompt.hasFocus()
        assert not ui.revisions and not c.messages
        press(c.tips[1])
        assert c.prompt.toPlainText() == c.EXAMPLES[1][1]
        assert v.welcome.preview == c.EXAMPLES[1][1] and not v.welcome.timer.isActive()
        QTest.keyClick(c.prompt, Qt.Key_Return, Qt.ShiftModifier)
        assert "\n" in c.prompt.toPlainText() and not ui._pending
        QTest.keyClick(c.prompt, Qt.Key_Return)
        assert c.busy and not ui.keep_local.isEnabled()
        assert all(not b.isEnabled() for b in c.providers.values())
        wait(lambda: loaded(ui))
        assert ui.index == 0 and ui.turns[-1]["base"] == 0
        assert ui.revisions[0]["spec"]["bore_diameter"] == 48
        assert not v.welcome.timer.isActive()
        assert bool(ui.revisions[0]["step"]) == expects_step
        if renderer is not None:
            assert v._proc and v.last_frame
        ensure_last_reply(ui)
        capture(ui, "flange")
        original_revision = ui.revisions[0]
        refused = work / "stale.zip"

        def replace_in_picker(*args, **kwargs):
            ui.revisions[0] = dict(original_revision)
            return str(refused), ""

        try:
            with (
                patch.object(W.QFileDialog, "getSaveFileName", side_effect=replace_in_picker) as picker,
                patch.object(ui, "warn") as warning,
            ):
                ui.save_as("part.zip")
            picker.assert_called_once()
            warning.assert_called_once()
            assert "changed" in warning.call_args.args[0] and not refused.exists()
        finally:
            ui.revisions[0] = original_revision
        forbidden = "Make the bore 160 mm."
        send(ui, forbidden)
        assert c.prompt.toPlainText() == forbidden and ui.index == 0 and len(ui.turns) == 1
        ensure_last_reply(ui)
        press(c.picker.trigger)
        press(c.providers["codex"])
        assert c.prompt.toPlainText() == forbidden
        send(ui, "Make the bore 61 mm.", True)
        assert c.prompt.toPlainText() == "Make the bore 61 mm." and ui.index == 0 and len(ui.turns) == 1
        ui.keep_local.trigger()
        assert c.locked and not c.providers["grok"].isEnabled() and c.provider == "local"
        assert not any(k == "Use Codex" for k, _ in ui.action_list())
        ui.submit("codex", "Make the bore 68 mm.")
        assert not ui._pending
        c.prefill("Use 7 holes.")
        QTest.keyClick(c.prompt, Qt.Key_Return)
        assert ui._pending
        QTest.keyClick(c.submit_button, Qt.Key_Escape)
        wait(lambda: loaded(ui))
        assert ui.index == 0 and c.prompt.toPlainText() == "Use 7 holes." and len(ui.turns) == 1
        capture(ui, "preserved")
        c.prompt.clear()
        press(ui.props)
        matches = [w for w in ui.inspect.findChildren(W.QPushButton) if w.text() == "48 mm"]
        assert len(matches) == 1
        press(matches[0])
        assert c.prompt.textCursor().selectedText() == "48"
        QTest.keyClicks(c.prompt, "60")
        assert language.parse(c.prompt.toPlainText(), ui.revisions[0]["spec"])["bore_diameter"] == 60
        QTest.keyClick(c.prompt, Qt.Key_Return)
        wait(lambda: loaded(ui))
        assert ui.index == 1 and ui.revisions[-1]["spec"]["bore_diameter"] == 60
        send(ui, "Use 12 holes.", True)
        assert ui.index == 2 and ui.turns[-1]["base"] == 2 and ui.revisions[2]["features"] == 13
        assert not c.providers["grok"].isEnabled()
        assert not c.picker.trigger.isEnabled() and not c.picker.isVisible()
        assert c.impact.isVisible() and c.overlap.text() == "4 of 8 mounting centers match Rev 02"
        for i in range(3):
            QTest.keyClick(c.prompt, Qt.Key_Equal, Qt.ControlModifier)
            QTest.qWait(90)
            assert c.font_step == i + 1
        ensure_last_reply(ui)
        capture(ui, "zoom")
        QTest.keyClick(c.prompt, Qt.Key_0, Qt.ControlModifier)
        assert c.font_step == 0
        ui.keep_local.trigger()
        assert not c.locked and c.providers["grok"].isEnabled()
        send(ui, "What is the minimum web between the bolt holes?")
        assert len(ui.turns) == 4 and len(ui.revisions) == 3 and "18.32899" in ui.turns[-1]["reply"]
        link = c.messages[-1].findChild(W.QPushButton, "revision")
        press(ui.back)
        assert ui.index == 1
        press(link)
        wait(lambda: loaded(ui))
        assert ui.index == 2 and v.interval[0] == "Web" and v.view == "Top"
        capture(ui, "measured")
        press(ui.dimensions)
        drag(v, Qt.LeftButton, C.QPoint(80, -42))
        assert v.view == "" and v.camera.el < 90
        drag(v, Qt.RightButton, C.QPoint(-17, 23))
        assert v.camera.pan != (0.0, 0.0)
        QTest.keyClick(v, Qt.Key_Plus)
        wait(lambda: v.ready)
        assert v.camera.zoom > 1
        QTest.keyClick(v, Qt.Key_Home)
        wait(lambda: v.ready)
        assert v.camera.zoom == 1 and v.camera.pan == (0.0, 0.0)
        QTest.keyClick(v, Qt.Key_2)
        wait(lambda: v.ready)
        assert v.view == "Top"
        from drawing_ui import run as run_drawing

        run_drawing(ui, work, press, wait, capture)
        run_cam(ui, work)
        command(ui, "review revision", ["Review revision"], invoke=True)
        assert ui.review.isChecked()
        command(ui, "review note", ["Edit revision note…"])
        rev = ui.reviewer
        assert rev.base == 2 and rev.n == 3 and rev.overlay
        press(rev.overlay)
        assert v.comparison == ui.revisions[1]["spec"]
        capture(ui, "review")
        verify_mounting(ui, work)
        verify_proposal(ui)
        press(ui.panel)
        assert v.comparison is None and not any(name.startswith("Use ") for name, _ in ui.action_list())
        wait(lambda: v.ready)
        assert v.width() == ui.width()
        capture(ui, "full")
        press(ui.panel)
        wait(lambda: v.ready)
        assert v.comparison == ui.revisions[1]["spec"]
        rev.earlier.setCurrentIndex(rev.earlier.findData(1))
        QTest.qWait(100)
        assert rev.base == 1 and not v.comparison
        revision = ui.revisions[2]
        digest = fingerprint(revision)
        first_pack = rev.package()
        assert handoff.verify(first_pack, 3, digest)["prior"]["revision"] == 1
        rev.earlier.setCurrentIndex(rev.earlier.findData(2))
        QTest.qWait(100)
        assert rev.base == 2
        path = work / "review.zip"
        with patch.object(W.QFileDialog, "getSaveFileName", return_value=(str(path), "")):
            press(rev.save_zip)
        assert path.read_bytes() == rev.package()
        with patch.object(W.QFileDialog, "getOpenFileName", return_value=(str(path), "")):
            press(rev.inspect_zip)
            assert "All files match" in rev.zip_result.text()
            path.write_bytes(first_pack)
            press(rev.inspect_zip)
            assert "comparison revision differs" in rev.zip_result.text()
            path.write_bytes(b"wrong data")
            press(rev.inspect_zip)
            assert rev.zip_result.property("role") == "warning"
        sheet = work / "diameters.csv"
        with patch.object(W.QFileDialog, "getSaveFileName", return_value=(str(sheet), "")):
            press(rev.save_sheet)
        assert sheet.read_bytes() == inspection.template(revision["spec"], 3, digest)
        with patch.object(W.QFileDialog, "getOpenFileName", return_value=(str(sheet), "")):
            press(rev.read_sheet)
            assert "13 incomplete" in rev.results.text()
            rows = list(csv.reader(io.StringIO(sheet.read_text())))
            rows[1][-3:] = ["60.02", "59.97", "60.03"]
            rows[2][-3:] = ["5.90", "5.95", "6.05"]
            output = io.StringIO(newline="")
            csv.writer(output).writerows(rows[:-1])
            sheet.write_text(output.getvalue())
            press(rev.read_sheet)
            assert "1 inside" in rev.results.text() and "1 outside" in rev.results.text()
            assert "1 missing" in rev.results.text()
            QTest.qWait(100)
            capture(ui, "inspection")
            from inspection_ui import check_return, more_families, open_with

            saved_results = check_return(ui, work, sheet, first_pack, press, wait, capture)
            sheet.write_bytes(inspection.template(ui.revisions[1]["spec"], 2, fingerprint(ui.revisions[1])))
            press(rev.read_sheet)
            assert rev.results.property("role") == "warning" and not rev.observations
        review_notes(ui)
        press(ui.talk)
        assert ui.canvas.comparison is None
        note = work / "chat.qcamchat"
        with patch.object(W.QFileDialog, "getSaveFileName", return_value=(str(note), "")):
            QTest.keyClick(ui.focusWidget() or ui, Qt.Key_S, Qt.ControlModifier)
        assert not ui.unsaved_note
        saved = note.read_bytes()
        assert len(conversation.parse(saved)["models"]) == 3
        with patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Yes):
            press(ui.new)
        assert ui.index == -1 and not ui.revisions and not ui.turns and not ui.notes
        with patch.object(W.QFileDialog, "getOpenFileName", return_value=(str(note), "")):
            ui.open_session()
        assert ui.opening and not ui.keep_local.isEnabled()
        wait(lambda: loaded(ui), 90)
        assert len(ui.revisions) == 3 and ui.index == 2 and c.provider == "local" and len(ui.turns) == 4
        assert conversation.encode(ui.revisions, ui.turns, 3, list(ui.notes.values())) == saved
        assert ui.notes[3]["text"] == "Verify mating plate" and not ui.unsaved_note
        capture(ui, "reopened")
        press(ui.review)
        assert not ui.reviewer.observations
        open_with(saved_results, ui.reviewer.open_report, press)
        assert "1 outside" in ui.reviewer.results.text()
        press(ui.talk)
        v = ui.canvas
        ui.load_session(saved)
        assert ui.opening
        press(c.submit_button)
        wait(lambda: loaded(ui))
        assert ui.index == 2 and len(ui.turns) == 4 and not c.busy
        before = list(ui.turns)
        ui.load_session(b'{"format":"something else"}')
        assert ui.turns == before
        original = ui.output / ui.revisions[1]["folder"] / "model.stl"
        original.write_bytes(b"Changed test input")
        ui.load_session(saved)
        wait(lambda: loaded(ui), 90)
        assert ui.index == 2 and ui.turns == before and not c.busy
        assert any("reopen" in word.text() for word in c.messages[-1].findChildren(W.QLabel))
        press(ui.review)
        enter_note(ui, "remove")
        assert not ui.notes and ui.unsaved_note
        assert "notes" not in conversation.parse(conversation.encode(ui.revisions, ui.turns, 3, []))
        press(ui.talk)
        ui.show_revision(1)
        send(ui, "Make the bore 52 mm.")
        assert ui.index == 3 and ui.reviewer.base == 1
        assert ui.turns[-1]["base"] == 1 and ui.turns[-1]["revision"] == 4
        assert ui.revisions[-1]["spec"]["bolt_count"] == 8
        # Keep a long unbroken model label selectable without changing any characters.
        text = "A" * 320
        message = c.append("You", text)
        QTest.qWait(130)
        long = message.findChild(W.QTextEdit)
        assert long.toPlainText() == text and long.height() > 100
        assert not long.verticalScrollBar().maximum()
        ensure_last_reply(ui)
        capture(ui, "long")
        more_families(ui, work, send, press, wait, capture)
        assert not exceptions
        print(
            "Desktop passed",
            width,
            height,
            "Metal" if v._proc else "CPU",
            "STEP" if expects_step else "portable",
            "with isolated offscreen input",
            flush=True,
        )
    finally:
        ui.unsaved_note = False
        ui.close()
        QTest.qWait(45)


try:
    os.chdir(scratch)
    for size in args.width or [1024, 1440]:
        run(size)
finally:
    os.chdir(root)
    temp.cleanup()
    os.close(guard)

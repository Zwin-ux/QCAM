"""Exercise clarification and confirmation from the two desktop size harnesses."""

from math import dist, pi, sin
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PySide6 import QtWidgets as W
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest


_ROBOT = "Make a flange Ø120 mm, 8 mm thick, with a Ø60 mm bore and 12 holes Ø6 mm on a Ø94 mm bolt circle."
_FIELD = (
    "Make a 160 × 34 × 4 mm plate with R5 corners, four Ø5 mm holes inset 10 mm on X "
    "and 9 mm on Y, and a centered 66 × 13 mm slot."
)
_DIAMETER = "Increase the diameter by 4 mm."
_LENGTH = "Increase the length by 6 mm."
_REPLACEMENT = "plate length=160 width=34 thickness=4 slot_length=54 slot_width=16 units=mm"


def _offer(ui, text, wait):
    chat = ui.chat
    saved = (len(ui.turns), len(ui.revisions), ui.index)
    chat.prefill(text)
    QTest.keyClick(chat.prompt, Qt.Key_Return)
    wait(lambda: chat.clarification is not None and chat.clarification.isVisible())
    assert (len(ui.turns), len(ui.revisions), ui.index) == saved and ui._pending is None
    assert chat.prompt.toPlainText() == text and not chat.submit_button.isEnabled()
    assert chat.clarification_command is None
    assert chat.scroll.horizontalScrollBar().maximum() == 0
    return saved


def _pick(chat, caption, command, wait, *, press=None):
    choice = next(w for w in chat.clarification_options if w.accessibleName().startswith(caption))
    if press is None:
        choice.setFocus()
        QTest.keyClick(choice, Qt.Key_Return)
    else:
        press(choice)
    wait(lambda: chat.clarification_preview.isVisible())
    assert chat.clarification_command == chat.clarification_preview.toPlainText() == command
    assert chat.prompt.hasFocus() and chat.submit_button.isEnabled() and choice.isChecked()
    return choice


def _combined(ui, send, press, wait, capture):
    chat = ui.chat
    send(ui, _ROBOT.replace("12 holes", "8 holes"))
    check = "what is the minimum web between adjacent bolt holes?"
    send(ui, "Use 12 holes, " + check, by_button=True)
    assert ui.index == 1 and len(ui.revisions) == len(ui.turns) == 2
    assert ui.revisions[0]["spec"]["bolt_count"] == 8
    assert ui.revisions[1]["spec"]["bolt_count"] == 12
    assert "18.32899 mm" in ui.turns[-1]["reply"] and "29.972243" not in ui.turns[-1]["reply"]

    def links():
        actions = chat.messages[-1].findChildren(W.QPushButton, "revision")
        assert [action.text() for action in actions] == ["Revision 02", "Show on model"]
        assert all(action.isVisible() and action.isEnabled() for action in actions)
        assert chat.scroll.horizontalScrollBar().maximum() == 0
        return actions

    def check_web():
        wait(lambda: ui.index == 1 and ui.canvas.ready and ui.canvas.interval is not None)
        name, a, b = ui.canvas.interval
        assert name == "Web" and ui.canvas.view == "Top"
        assert abs(dist(a, b) - (94 * sin(pi / 12) - 6)) < 1e-8

    recall, show = links()
    assert chat.prompt.hasFocus()
    press(ui.back)
    assert ui.index == 0
    press(recall)
    wait(lambda: ui.index == 1 and ui.canvas.ready)
    press(ui.back)
    assert ui.index == 0
    show.setFocus()
    QTest.keyClick(show, Qt.Key_Space)
    check_web()
    capture(ui, "combined-revised-web")

    with TemporaryDirectory(dir=ui.output.parent) as folder:
        destination = Path(folder) / "combined.qcamchat"
        with patch.object(W.QFileDialog, "getSaveFileName", return_value=(str(destination), "")):
            QTest.keyClick(ui.focusWidget() or ui, Qt.Key_S, Qt.ControlModifier)
        saved = destination.read_bytes()
        folders = set(ui.output.iterdir())
        ui.reset_workspace()
        with patch.object(W.QFileDialog, "getOpenFileName", return_value=(str(destination), "")):
            ui.open_saved.trigger()
        wait(lambda: ui.opening is None and ui.index == 1 and ui.canvas.ready, 90)
        assert destination.read_bytes() == saved and set(ui.output.iterdir()) == folders
        assert len(ui.turns) == len(ui.revisions) == 2
        _, show = links()
        press(ui.back)
        assert ui.index == 0
        press(show)
        check_web()
        capture(ui, "combined-reopened-web")

    send(ui, "Use 0 bolt holes, " + check)
    assert ui.index == 1 and len(ui.revisions) == len(ui.turns) == 2
    assert set(ui.output.iterdir()) == folders
    ui.reset_workspace()

    send(ui, "Build P08")
    question = "what is the minimum clearance from the slot to a mounting hole?"
    _offer(ui, "Plate 126 × 70 × 8 mm with a centered 66 × 15 mm through slot, " + question, wait)
    assert len(chat.clarification_options) == 1
    _pick(
        chat,
        "Apply the supplied",
        "set length=126 width=70 thickness=8 slot_length=66 slot_width=15 units=mm, " + question,
        wait,
        press=press,
    )
    QTest.keyClick(chat.prompt, Qt.Key_Return)
    wait(lambda: ui._pending is None and ui.index == 1 and ui.canvas.ready)
    built = ui.revisions[-1]["spec"]
    assert (built["slot_length"], built["hole_diameter"], built["corner_radius"]) == (66, 4.5, 6)
    assert "minimum clearance" in ui.turns[-1]["reply"]
    links()
    ui.reset_workspace()


def run(ui, send, press, wait, capture):
    """Use a fresh Window at the size under test, with the existing inert local fixture."""
    chat = ui.chat
    assert not ui.revisions and not ui.turns and chat.provider == "local"
    send(ui, _ROBOT)
    saved = _offer(ui, _DIAMETER, wait)
    assert len(chat.clarification_options) == 4
    QTest.keyClick(chat.prompt, Qt.Key_Return)
    assert not ui._pending and (len(ui.turns), len(ui.revisions), ui.index) == saved
    QTest.keyClick(chat.clarification_options[0], Qt.Key_Escape)
    wait(lambda: chat.clarification is None)
    assert chat.prompt.hasFocus() and chat.prompt.toPlainText() == _DIAMETER

    saved = _offer(ui, _DIAMETER, wait)
    _pick(chat, "Center bore diameter", "set bore_diameter=64 units=mm", wait)
    capture(ui, "clarification-diameter")
    QTest.keyClicks(chat.prompt, " ")
    assert chat.clarification is None and not ui._pending
    assert len(ui.turns) == saved[0] and len(ui.revisions) == saved[1]

    _offer(ui, _DIAMETER, wait)
    _pick(chat, "Outside diameter", "set diameter=124 units=mm", wait)
    chat.choose("codex")
    assert chat.provider == "codex" and chat.clarification is None
    assert chat.prompt.toPlainText() == _DIAMETER and not ui._pending
    chat.choose("local")

    _offer(ui, _DIAMETER, wait)
    _pick(chat, "Center bore diameter", "set bore_diameter=64 units=mm", wait)
    press(chat.submit_button)
    wait(lambda: ui._pending is None and ui.canvas.ready)
    assert len(ui.revisions) == 2 and ui.index == 1 and chat.clarification is None
    assert ui.revisions[-1]["spec"]["bore_diameter"] == 64
    assert ui.revisions[-1]["spec"]["diameter"] == 120
    assert ui.turns[-1]["request"] == "set bore_diameter=64 units=mm" and ui.turns[-1]["base"] == 1

    _offer(ui, _DIAMETER, wait)
    _pick(chat, "Center bore diameter", "set bore_diameter=68 units=mm", wait)
    ui.show_revision(1)
    wait(lambda: ui.index == 0 and ui.canvas.ready)
    assert chat.clarification is None and chat.prompt.toPlainText() == _DIAMETER
    QTest.keyClick(chat.prompt, Qt.Key_Return)
    wait(lambda: chat.clarification is not None)
    _pick(chat, "Center bore diameter", "set bore_diameter=64 units=mm", wait)
    press(chat.clarification.findChild(W.QPushButton, "cancelClarification"))
    assert chat.clarification is None and not ui._pending and len(ui.revisions) == 2
    ui.show_revision(2)
    _offer(ui, "Reduce the diameter by 200 mm.", wait)
    assert not chat.clarification_options and not chat.submit_button.isEnabled()
    QTest.keyClick(chat.clarification.findChild(W.QPushButton, "cancelClarification"), Qt.Key_Escape)
    wait(lambda: chat.clarification is None)

    # A dimension picked in Properties already identifies which diameter to change.
    ui.edit_dimension("diameter")
    assert chat.prompt.textCursor().selectedText() == "120"
    QTest.keyClicks(chat.prompt, "122")
    QTest.keyClick(chat.prompt, Qt.Key_Return)
    wait(lambda: ui._pending is None and ui.canvas.ready)
    assert chat.clarification is None and len(ui.revisions) == 3
    assert ui.revisions[-1]["spec"]["diameter"] == 122 and ui.revisions[-1]["spec"]["bore_diameter"] == 64

    send(ui, _FIELD)
    _offer(ui, _LENGTH, wait)
    assert len(chat.clarification_options) == 2
    _pick(chat, "Slot length", "set slot_length=72 units=mm", wait)
    capture(ui, "clarification-slot-length")
    ui.edit_dimension("length")
    assert chat.clarification is None and chat.prompt.textCursor().selectedText() == "160"
    QTest.keyClicks(chat.prompt, "162")
    QTest.keyClick(chat.prompt, Qt.Key_Return)
    wait(lambda: ui._pending is None and ui.canvas.ready)
    assert chat.clarification is None
    assert ui.revisions[-1]["spec"]["length"] == 162 and ui.revisions[-1]["spec"]["slot_length"] == 66

    _offer(ui, _REPLACEMENT, wait)
    _pick(
        chat,
        "Apply the supplied",
        "set length=160 width=34 thickness=4 slot_length=54 slot_width=16 units=mm",
        wait,
    )
    capture(ui, "clarification-keep-features")
    press(chat.submit_button)
    wait(lambda: ui._pending is None and ui.canvas.ready)
    model = ui.revisions[-1]["spec"]
    assert model["length"] == 160 and model["slot_length"] == 54 and model["slot_width"] == 16
    assert (model["hole_diameter"], model["inset_x"], model["inset_y"], model["corner_radius"]) == (
        5,
        10,
        9,
        5,
    )

    replacement = "plate length=160 width=34 thickness=4 slot_length=50 slot_width=16 units=mm"
    _offer(ui, replacement, wait)
    _pick(
        chat,
        "Replace the design",
        "set length=160 width=34 thickness=4 corner_radius=0 hole_diameter=0 inset_x=0 inset_y=0 "
        "slot_length=50 slot_width=16 units=mm",
        wait,
    )
    press(chat.submit_button)
    wait(lambda: ui._pending is None and ui.canvas.ready)
    model = ui.revisions[-1]["spec"]
    assert (model["slot_length"], model["hole_diameter"], model["corner_radius"]) == (50, 0, 0)
    assert chat.clarification is None

    _offer(ui, _LENGTH, wait)
    _pick(chat, "Slot length", "set slot_length=56 units=mm", wait)
    ui.reset_workspace()
    assert chat.clarification is None and chat.clarification_command is None
    assert chat.prompt.toPlainText() == "" and not ui.revisions and not ui.turns
    _combined(ui, send, press, wait, capture)

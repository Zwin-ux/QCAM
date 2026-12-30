"""Offscreen drawing-stock flow, called by the desktop harness."""

from hashlib import sha256
import json
import math
from unittest.mock import patch


def run(ui, work, press, wait, capture):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QFileDialog

    from studio.stock_panel import UNITS

    pane, player, canvas = ui.cutters, ui.stock, ui.canvas
    revision = ui.revisions[ui.index]
    spec = revision["spec"]
    assert spec["kind"] == "flange" and spec["bore_diameter"] == 60 and spec["bolt_count"] == 12
    assert pane.library is None and not pane.task
    press(ui.cam)
    assert pane.isVisible() and pane.drawing is not None and not pane.simulations
    assert (pane.drawing.accessibleName(), pane.drawing) in ui.action_list()
    capture(ui, "drawing-stock-entry")

    parameters = ui.output / revision["folder"] / "parameters.json"
    original = parameters.read_bytes()
    try:
        parameters.write_bytes(b"Changed isolated drawing")
        press(pane.drawing)
        assert player.plan is None and "recheck" in pane.failure.casefold()
    finally:
        parameters.write_bytes(original)

    press(pane.drawing)
    wait(lambda: canvas.ready)
    assert player.isVisible() and player.accessibleName() == "Drawing stock preview"
    assert pane.library is None and not pane.task
    assert player.plan["mode"] == "drawing" and not player.plan["omitted"]
    assert len(player.plan["steps"]) == 13 and player.plan["steps"][0]["bit"] == 0
    assert canvas.stock_plan is player.plan and player.state["mask"] == 0
    assert player.slider.maximum() == 13 * UNITS
    assert not ui.dimensions.isEnabled() and not ui.export.isEnabled()
    assert not any(title == "Preview drawn bores" for title, _ in ui.action_list())
    capture(ui, "drawing-stock-blank")

    player.slider.setFocus()
    QTest.keyClick(player.slider, Qt.Key_Right)
    assert player.state["progress"] == 1 / UNITS and player.state["active_bit"] == 0
    player.slider.setValue(UNITS // 2)
    wait(lambda: canvas.ready and "4 of 8 mm" in player.description.text())
    assert player.state["mask"] == 0 and player.state["active_bit"] == 0
    assert player.current.text() == "Center bore" and "Cutter row" not in player.description.text()
    assert math.isclose(player.state["removed_mm3"], math.pi * 30**2 * 4)
    capture(ui, "drawing-stock-partial")

    saved = work / "drawing-stock.json"
    with patch.object(QFileDialog, "getSaveFileName", return_value=(str(saved), "")):
        press(player.save)
    raw = saved.read_bytes()
    payload = json.loads(raw)
    assert payload["mode"] == "drawing" and payload["format"] == "qcam.create.drawing-stock/1"
    assert payload["revision"] == ui.index + 1 and payload["bundle_sha256"] == revision["sha256"]["part.zip"]
    assert payload["parameters_sha256"] == sha256(original).hexdigest()
    assert payload["plan"] == player.plan and payload["frame"] == player.state
    assert b"library_sha256" not in raw and b"tool_guid" not in raw and b"step_sha256" not in raw
    with patch.object(QFileDialog, "getSaveFileName", side_effect=AssertionError("Saved a changed drawing")):
        try:
            parameters.write_bytes(b"Changed isolated drawing")
            press(player.save)
            assert "recheck" in ui.statusBar().currentMessage().casefold()
        finally:
            parameters.write_bytes(original)
    assert saved.read_bytes() == raw

    press(player.forward)
    assert player.state["progress"] == 1 and player.state["mask"] == 1
    player.slider.setFocus()
    QTest.keyClick(player.slider, Qt.Key_End)
    wait(lambda: canvas.ready)
    assert player.state["completed"] == 13 and player.state["mask"] == 8191
    assert player.state["active_bit"] is None and player.state["excess_mm3"] == 0
    assert math.isclose(player.state["removed_mm3"], math.pi * 8 * (30**2 + 12 * 3**2))
    capture(ui, "drawing-stock-finish")

    press(player.exit)
    wait(lambda: canvas.ready)
    assert not player.plan and canvas.stock_plan is None and pane.isVisible()
    assert ui.revisions[ui.index] is revision and pane.library is None and not pane.task
    assert pane.drawing is not None and pane.drawing.hasFocus()
    assert ui.dimensions.isEnabled() and ui.export.isEnabled()
    print(
        ui.width(),
        "Drawing stock preview, playback states, revision checks and tagged export passed",
        flush=True,
    )

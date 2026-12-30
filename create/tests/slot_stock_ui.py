"""Offscreen Qt verification for slotted plate drawing stock preview and CAM slot coverage.

Run standalone in an isolated temporary home:
    python3 Create/tests/slot_stock_ui.py --software
    python3 Create/tests/slot_stock_ui.py --display /path/to/Display
"""

import argparse
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import patch


TOOL_A = "a1234567-1234-1234-1234-123456789abc"
TOOL_B = "b1234567-1234-1234-1234-123456789abc"
GEOMETRY_SHA = "4" * 64
SCOPE = "Local nominal volumes assume each opening starts filled. Other faces are unassessed."


def _slot_volume(spec):
    length, width, depth = spec["slot_length"], spec["slot_width"], spec["thickness"]
    return ((length - width) * width + math.pi * (width / 2) ** 2) * depth


def _hole_volume(spec):
    return math.pi * (spec["hole_diameter"] / 2) ** 2 * spec["thickness"]


def _ensure_step(ui, revision):
    step_path = ui.output / revision["folder"] / "model.step"
    if revision["step"] and step_path.is_file():
        return step_path, sha256(step_path.read_bytes()).hexdigest()
    synthetic = b"ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n"
    step_path.write_bytes(synthetic)
    revision["step"] = True
    revision["sha256"]["model.step"] = sha256(synthetic).hexdigest()
    return step_path, revision["sha256"]["model.step"]


def _slotted_report(
    spec,
    step_sha,
    library_sha,
    *,
    slot_full,
    sweep_mode="straight",
    center_offset=0.0,
    omit_hole_indices=(),
    slot_row=4,
    hole_row=10,
    tool_guid=TOOL_A,
):
    from studio import revisions

    features = []
    depth = float(spec["thickness"])
    slot_nominal = _slot_volume(spec)
    slot_entry = {
        "feature": 1,
        "feature_key": "slot:0",
        "kind": "Through slot",
        "status": "full" if slot_full else "unresolved",
        "nominal_mm3": slot_nominal,
        "remaining_mm3": 0.0 if slot_full else slot_nominal,
        "reason": None if slot_full else "No eligible flat end mill spans the slot depth.",
        "tool_guid": tool_guid if slot_full else None,
        "row": slot_row if slot_full else None,
        "ties": 1 if slot_full else 0,
        "holder_available": False if slot_full else None,
        "holder_issue": "No holder declared." if slot_full else None,
        "center_mm": [0.0, 0.0, depth],
        "axis": [0.0, 0.0, 1.0],
        "depth_mm": depth,
        "width_mm": float(spec["slot_width"]),
        "length_mm": float(spec["slot_length"]),
    }
    if slot_full:
        slot_entry["slot_sweep"] = {"mode": sweep_mode, "center_offset_mm": center_offset}
    features.append(slot_entry)
    for index, opening in enumerate(revisions.openings(spec), start=2):
        unresolved = (index - 1) in omit_hole_indices
        nominal = _hole_volume(spec)
        features.append(
            {
                "feature": index,
                "feature_key": f"feature:{index - 1}",
                "kind": "Through hole",
                "status": "unresolved" if unresolved else "full",
                "nominal_mm3": nominal,
                "remaining_mm3": nominal if unresolved else 0.0,
                "reason": ("The library has no supported flat cutter geometry." if unresolved else None),
                "tool_guid": None if unresolved else tool_guid,
                "row": None if unresolved else hole_row,
                "ties": 0 if unresolved else 1,
                "holder_available": None if unresolved else False,
                "holder_issue": None if unresolved else "No holder declared.",
                "center_mm": list(opening["center"]),
                "axis": list(opening["axis"]),
                "depth_mm": opening["depth"],
                "diameter_mm": opening["diameter"],
            }
        )
    return {
        "command": "analyze",
        "length_unit": "mm",
        "volume_unit": "mm3",
        "unclassified_faces": 6,
        "scope": SCOPE,
        "sources_sha256": {"part": step_sha, "geometry": GEOMETRY_SHA, "library": library_sha},
        "features": features,
    }


def _labels(widget):
    from PySide6 import QtWidgets as W

    return [item.text() for item in widget.findChildren(W.QLabel)]


def _send(ui, text, wait):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    ui.chat.prefill(text)
    QTest.keyClick(ui.chat.prompt, Qt.Key_Return)
    wait(lambda: ui._pending is None and ui.opening is None and ui.canvas.ready)


def run_slot_flows(ui, work, press, wait, capture):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QFileDialog
    from studio import coverage_delta
    from studio.stock_panel import UNITS

    pane, player, canvas = ui.cutters, ui.stock, ui.canvas

    # 1. Open-build drawing-only flow on a slot-only plate (built-in Example 1).
    pane.available = False
    _send(ui, ui.chat.EXAMPLES[0][1], wait)
    slot_only_rev = ui.revisions[ui.index]
    slot_only_spec = slot_only_rev["spec"]
    assert slot_only_spec["kind"] == "plate" and slot_only_spec["slot_width"] == 14
    assert slot_only_spec["hole_diameter"] == 0

    press(ui.cam)
    assert pane.drawing is not None and pane.drawing.text() == "Preview drawn openings"
    assert not pane.simulations
    canvas.rotate(18, -12)
    canvas.zoom(1.15)
    wait(lambda: canvas.ready)
    saved_camera = replace(canvas.camera)
    saved_view = canvas.view

    press(pane.drawing)
    wait(lambda: canvas.ready)
    assert player.isVisible() and player.plan["mode"] == "drawing"
    assert len(player.plan["steps"]) == 1 and player.plan["steps"][0]["bit"] == 0
    assert player.slider.maximum() == UNITS
    assert canvas.camera == saved_camera and canvas.view == saved_view
    assert player.state["mask"] == 0 and player.state["active_bit"] is None
    capture(ui, "slot-only-blank")

    player.slider.setValue(UNITS // 2)
    wait(lambda: canvas.ready and "4 of 8 mm" in player.description.text())
    assert player.state["mask"] == 0 and player.state["active_bit"] == 0
    assert "52 × 14 mm slot" in player.description.text()
    assert player.current.text() == "Center slot" and "Cutter row" not in player.description.text()
    assert math.isclose(player.state["removed_mm3"], 0.5 * _slot_volume(slot_only_spec))
    capture(ui, "slot-only-partial")

    saved = work / "slot-only-drawing.json"
    with patch.object(QFileDialog, "getSaveFileName", return_value=(str(saved), "")):
        press(player.save)
    raw = saved.read_bytes()
    payload = json.loads(raw)
    assert payload["mode"] == "drawing" and payload["format"] == "qcam.create.drawing-stock/1"
    assert payload["plan"] == player.plan and payload["frame"] == player.state
    assert b"library_sha256" not in raw and b"tool_guid" not in raw and b"slot_sweep" not in raw

    player.slider.setFocus()
    QTest.keyClick(player.slider, Qt.Key_End)
    wait(lambda: canvas.ready)
    assert player.state["completed"] == 1 and player.state["mask"] == 1
    assert player.state["active_bit"] is None and player.state["excess_mm3"] == 0
    capture(ui, "slot-only-through")

    press(player.exit)
    wait(lambda: canvas.ready)
    assert player.plan is None and canvas.stock_plan is None
    assert canvas.camera == saved_camera and canvas.view == saved_view
    assert pane.drawing is not None and pane.drawing.hasFocus()

    # 2. Drawing-only flow on a horizontal slotted plate WITH four round mounting holes.
    press(ui.talk)
    _send(ui, "Set hole_diameter=5, inset_x=10, inset_y=10, units=mm", wait)
    combo_rev = ui.revisions[ui.index]
    combo_spec = combo_rev["spec"]
    assert (
        combo_spec["kind"] == "plate" and combo_spec["slot_width"] == 14 and combo_spec["hole_diameter"] == 5
    )

    press(ui.cam)
    assert pane.drawing is not None and pane.drawing.text() == "Preview drawn openings"
    press(pane.drawing)
    wait(lambda: canvas.ready)
    assert [step["bit"] for step in player.plan["steps"]] == [0, 1, 2, 3, 4]
    assert player.slider.maximum() == 5 * UNITS

    player.slider.setValue(UNITS // 2)
    wait(lambda: canvas.ready and "4 of 8 mm" in player.description.text())
    assert player.state["mask"] == 0 and player.state["active_bit"] == 0
    capture(ui, "slot-holes-partial-slot")

    player.slider.setValue(UNITS + UNITS // 2)
    wait(lambda: canvas.ready and "Ø5 mm" in player.description.text())
    assert player.state["mask"] == 1 and player.state["active_bit"] == 1
    capture(ui, "slot-holes-partial-hole")

    press(player.end)
    wait(lambda: canvas.ready)
    assert player.state["completed"] == 5 and player.state["mask"] == 0b11111
    assert player.state["excess_mm3"] == 0
    press(player.exit)
    wait(lambda: canvas.ready)

    # 3. Optional coverage path on the slotted plate with full vs omitted slot and library B swap.
    _, step_sha = _ensure_step(ui, combo_rev)
    pane.available = True
    lib_a = b'{"data":[{"guid":"' + TOOL_A.encode() + b'"}]}'
    lib_b = b'{"data":[{"guid":"' + TOOL_B.encode() + b'"}]}'
    sha_a = sha256(lib_a).hexdigest()
    sha_b = sha256(lib_b).hexdigest()
    report_a = _slotted_report(
        combo_spec,
        step_sha,
        sha_a,
        slot_full=True,
        sweep_mode="straight",
        omit_hole_indices=(3,),
        tool_guid=TOOL_A,
    )
    report_b = _slotted_report(
        combo_spec, step_sha, sha_b, slot_full=False, omit_hole_indices=(), tool_guid=TOOL_B
    )
    pair = coverage_delta.compare(report_a, report_b, step_sha256=step_sha)
    pane.n = ui.index + 1
    pane.library = (lib_a, ".json", "LibraryA.json")
    pane.other = (lib_b, ".tools", "LibraryB.tools")
    pane.report = deepcopy(report_a)
    pane.secondary = deepcopy(report_b)
    pane.pair = deepcopy(pair)
    pane.swapped = False
    pane.failure = ""
    pane.redraw()
    QTest.qWait(40)
    assert len(pane.simulations) == 2 and pane.swap is not None

    # Stock A: slot covered, hole 3 omitted.
    press(pane.simulations[0])
    wait(lambda: canvas.ready)
    assert player.plan["library_sha256"] == sha_a
    assert [step["bit"] for step in player.plan["steps"]] == [0, 1, 2, 4]
    assert [row["bit"] for row in player.plan["omitted"]] == [3]
    player.slider.setValue(UNITS // 2)
    wait(lambda: canvas.ready and "Cutter row 4" in player.description.text())
    assert player.current.text() == "Center slot"
    assert "52 × 14 mm slot" in player.description.text()
    press(player.exit)
    wait(lambda: canvas.ready)

    # Promote Library B -> A, preserving camera; Stock A must now omit the slot with dashed mark.
    cam_before_swap = replace(canvas.camera)
    press(pane.swap)
    wait(lambda: canvas.ready)
    assert pane.swapped and canvas.camera == cam_before_swap
    press(pane.simulations[0])
    wait(lambda: canvas.ready)
    assert player.plan["library_sha256"] == sha_b
    assert [step["bit"] for step in player.plan["steps"]] == [1, 2, 3, 4]
    assert [row["bit"] for row in player.plan["omitted"]] == [0]
    assert any("52 × 14 mm slot" in text for text in _labels(player))
    press(player.end)
    wait(lambda: canvas.ready)
    assert player.state["mask"] == 0b11110
    assert math.isclose(player.state["excess_mm3"], _slot_volume(combo_spec))
    capture(ui, "slot-coverage-omitted")
    press(player.exit)
    wait(lambda: canvas.ready)

    # Disconnect and verify angle bracket remains out of scope.
    press(pane.forget)
    press(ui.talk)
    _send(ui, ui.chat.EXAMPLES[2][1], wait)
    assert ui.revisions[ui.index]["spec"]["kind"] == "angle"
    press(ui.cam)
    assert pane.drawing is None and not pane.simulations
    print(
        ui.width(),
        "Slotted plate drawing-only, coverage full/omitted, swap and angle guard passed",
        flush=True,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reader", type=Path, help="Python environment for the optional STEP kernel")
    parser.add_argument("--display", type=Path, help="Trusted compiled Display for development")
    parser.add_argument("--software", action="store_true", help="Exercise the CPU fallback")
    parser.add_argument("--captures", type=Path, help="New directory for screenshots")
    parser.add_argument("--bundle", type=Path, help="Use the staged macOS application resources")
    parser.add_argument("--width", type=int, choices=(1024, 1440), action="append")
    args = parser.parse_args()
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

    temp = tempfile.TemporaryDirectory(prefix="create-slot-stock-")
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

    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from studio.window import Window

    application = launch.setup()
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

    try:
        os.chdir(scratch)
        for width in args.width or [1024, 1440]:
            height = 680 if width == 1024 else 900
            ui = Window(reader, renderer)
            ui.resize(width, height)
            ui.show()
            ui.activateWindow()
            wait(lambda: ui.chat.prompt.hasFocus())
            try:
                work = scratch / str(width)
                work.mkdir()
                run_slot_flows(ui, work, press, wait, capture)
                assert not exceptions
            finally:
                ui.unsaved_note = False
                ui.close()
                QTest.qWait(45)
        del application
    finally:
        os.chdir(root)
        temp.cleanup()
        os.close(guard)


if __name__ == "__main__":
    main()

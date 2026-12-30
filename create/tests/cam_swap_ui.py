"""Offscreen Qt verification for bidirectional CAM library A/B swap.

Run standalone in an isolated temporary home:
    python3 Create/tests/cam_swap_ui.py --software
    python3 Create/tests/cam_swap_ui.py --reader /path/to/ocp-python --bundle /path/to/App.app \
        --libraries /path/to/libraries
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


def _flange_report(spec, step_sha, library_sha, *, row, tool_guid, omit_bore, holder_available):
    from studio import revisions

    features = []
    for index, opening in enumerate(revisions.openings(spec), 1):
        unresolved = omit_bore and index == 1
        diameter = opening["diameter"]
        depth = opening["depth"]
        nominal = math.pi * (diameter / 2) ** 2 * depth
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
                "row": None if unresolved else row,
                "ties": 0 if unresolved else 1,
                "holder_available": None if unresolved else holder_available,
                "holder_issue": (None if unresolved or holder_available else "No holder declared."),
                "center_mm": list(opening["center"]),
                "axis": list(opening["axis"]),
                "depth_mm": depth,
                "diameter_mm": diameter,
            }
        )
    return {
        "command": "analyze",
        "length_unit": "mm",
        "volume_unit": "mm3",
        "unclassified_faces": 3,
        "scope": SCOPE,
        "sources_sha256": {"part": step_sha, "geometry": GEOMETRY_SHA, "library": library_sha},
        "features": features,
    }


def _slotted_plate_report(spec, step_sha, library_sha, *, row, tool_guid, sweep_mode, center_offset):
    width = spec["slot_width"]
    length = spec["slot_length"]
    depth = spec["thickness"]
    radius = width * 0.5
    nominal = (math.pi * radius * radius + width * (length - width)) * depth
    return {
        "command": "analyze",
        "length_unit": "mm",
        "volume_unit": "mm3",
        "unclassified_faces": 6,
        "scope": SCOPE,
        "sources_sha256": {"part": step_sha, "geometry": GEOMETRY_SHA, "library": library_sha},
        "features": [
            {
                "feature": 1,
                "feature_key": "slot:0",
                "kind": "Through slot",
                "status": "full",
                "nominal_mm3": nominal,
                "remaining_mm3": 0.0,
                "reason": None,
                "tool_guid": tool_guid,
                "row": row,
                "ties": 1,
                "holder_available": False,
                "holder_issue": "No holder declared.",
                "center_mm": [0.0, 0.0, depth],
                "axis": [0.0, 0.0, 1.0],
                "depth_mm": depth,
                "width_mm": width,
                "length_mm": length,
                "slot_sweep": {"mode": sweep_mode, "center_offset_mm": center_offset},
            }
        ],
    }


def _ensure_step(ui, revision):
    step_path = ui.output / revision["folder"] / "model.step"
    if revision["step"] and step_path.is_file():
        return step_path, sha256(step_path.read_bytes()).hexdigest()
    synthetic = b"ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n"
    step_path.write_bytes(synthetic)
    revision["step"] = True
    revision["sha256"]["model.step"] = sha256(synthetic).hexdigest()
    return step_path, revision["sha256"]["model.step"]


def _labels(widget):
    from PySide6 import QtWidgets as W

    return [item.text() for item in widget.findChildren(W.QLabel)]


def _assert_swap_button_fits(pane, expected_text):
    assert pane.swap is not None and pane.swap.isVisible() and pane.swap.isEnabled()
    assert pane.swap.text() == expected_text, pane.swap.text()
    needed = pane.swap.fontMetrics().horizontalAdvance(expected_text) + 16
    assert pane.swap.width() >= needed, (pane.swap.width(), needed)
    assert not pane.swap.visibleRegion().isEmpty()


def run_synthetic(ui, work, press, wait, capture):
    """Exercise swap, rollback, focus preservation, stock A/B, pending and tamper guards."""
    from PySide6 import QtCore as C, QtWidgets as W
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from studio import coverage_delta

    pane = ui.cutters
    player = ui.stock
    canvas = ui.canvas

    revision = ui.revisions[ui.index]
    spec = revision["spec"]
    assert spec["kind"] == "flange" and spec["bore_diameter"] > 0 and spec["bolt_count"] > 0
    step_path, step_sha = _ensure_step(ui, revision)
    pane.available = True

    lib_a_bytes = b'{"data":[{"guid":"' + TOOL_A.encode() + b'"}]}'
    lib_b_bytes = b'{"data":[{"guid":"' + TOOL_B.encode() + b'"}]}'
    sha_a = sha256(lib_a_bytes).hexdigest()
    sha_b = sha256(lib_b_bytes).hexdigest()
    report_a = _flange_report(
        spec, step_sha, sha_a, row=15, tool_guid=TOOL_A, omit_bore=True, holder_available=False
    )
    report_b = _flange_report(
        spec, step_sha, sha_b, row=10, tool_guid=TOOL_B, omit_bore=False, holder_available=True
    )
    initial_pair = coverage_delta.compare(report_a, report_b, step_sha256=step_sha)

    press(ui.cam)
    pane.n = ui.index + 1
    pane.library = (lib_a_bytes, ".json", "LibraryA.json")
    pane.other = (lib_b_bytes, ".tools", "LibraryB.tools")
    pane.report = deepcopy(report_a)
    pane.secondary = deepcopy(report_b)
    pane.pair = deepcopy(initial_pair)
    pane.swapped = False
    pane.failure = ""
    pane.redraw()
    QTest.qWait(40)

    _assert_swap_button_fits(pane, "Use library B")
    assert pane.pair["left_library_sha256"] == sha_a and pane.pair["right_library_sha256"] == sha_b
    assert pane.pair["rows"][0]["coverage"] == "gained"

    bore_item, bore_button = next((f, w) for f, w in pane.picks if f["feature_key"] == "feature:0")
    press(bore_button)
    wait(lambda: canvas.ready)
    assert canvas.cam_focus is bore_item and canvas.cam_focus["status"] == "unresolved"

    # Orbit and zoom to an arbitrary non-preset camera pose; swap must not move it.
    canvas.rotate(23, -17)
    canvas.zoom(1.22)
    wait(lambda: canvas.ready)
    saved_camera = replace(canvas.camera)
    saved_view = canvas.view
    saved_spec = deepcopy(revision["spec"])
    assert saved_view == ""
    capture(ui, "swap-before")

    # Promote library B to A via keyboard Space on the focused swap control.
    pane.swap.setFocus()
    QTest.keyClick(pane.swap, Qt.Key_Space)
    QTest.qWait(65)
    wait(lambda: canvas.ready)

    _assert_swap_button_fits(pane, "Return to prior A")
    assert pane.swap.hasFocus()
    assert revision["spec"] == saved_spec
    assert canvas.camera == saved_camera and canvas.view == saved_view
    assert pane.library == (lib_b_bytes, ".tools", "LibraryB.tools")
    assert pane.other == (lib_a_bytes, ".json", "LibraryA.json")
    assert pane.pair["left_library_sha256"] == sha_b and pane.pair["right_library_sha256"] == sha_a
    assert pane.pair["rows"][0]["coverage"] == "lost"
    assert pane.selected is not None and pane.selected["feature_key"] == "feature:0"
    assert pane.selected["status"] == "full" and canvas.cam_focus is pane.selected
    assert any(w.isChecked() for record, w in pane.picks if record is pane.selected)
    assert any("Holder declared in A only" in line for line in _labels(pane))
    capture(ui, "swap-after")

    # Pending workspace state blocks swap.
    ui._pending = (object(), "local", 999)
    try:
        pane.swap_libraries()
        assert pane.library[2] == "LibraryB.tools" and pane.swapped
    finally:
        ui._pending = None
    ui.opening = object()
    try:
        pane.swap_libraries()
        assert pane.library[2] == "LibraryB.tools" and pane.swapped
    finally:
        ui.opening = None

    # Untrusted / stale reports and changed STEP fail closed without swapping.
    original_step = step_path.read_bytes()
    try:
        step_path.write_bytes(b"Tampered STEP bytes")
        press(pane.swap)
        assert pane.library[2] == "LibraryB.tools" and pane.swapped
        assert pane.failure and str(Path.home()) not in pane.failure
    finally:
        step_path.write_bytes(original_step)

    stale_secondary = deepcopy(pane.secondary)
    pane.secondary["sources_sha256"]["part"] = "9" * 64
    press(pane.swap)
    assert pane.library[2] == "LibraryB.tools" and pane.swapped and pane.failure
    pane.secondary = stale_secondary

    bad_pair = deepcopy(pane.pair)
    pane.pair["rows"][0]["coverage"] = "gained"
    press(pane.swap)
    assert pane.library[2] == "LibraryB.tools" and pane.swapped and pane.failure
    pane.pair = bad_pair

    # Return to prior A restores original order, camera, and unresolved bore highlight.
    press(pane.swap)
    wait(lambda: canvas.ready)
    _assert_swap_button_fits(pane, "Use library B")
    assert not pane.swapped and not pane.failure
    assert pane.library == (lib_a_bytes, ".json", "LibraryA.json")
    assert pane.other == (lib_b_bytes, ".tools", "LibraryB.tools")
    assert pane.pair == initial_pair
    assert canvas.camera == saved_camera and canvas.view == saved_view
    assert pane.selected is not None and pane.selected["feature_key"] == "feature:0"
    assert pane.selected["status"] == "unresolved" and canvas.cam_focus is pane.selected

    # Stale highlight is cleared when preserved feature is no longer offered.
    pane.selected = dict(pane.selected, feature_key="feature:99", feature=99)
    canvas.cam_focus = pane.selected
    press(pane.swap)
    assert pane.selected is None and canvas.cam_focus is None
    assert pane.library[2] == "LibraryB.tools" and pane.swapped

    # Stock A must now use promoted B (all openings covered), Stock B must use prior A (bore omitted).
    press(pane.simulations[0])
    wait(lambda: canvas.ready)
    assert player.plan is not None and player.plan["library_sha256"] == sha_b
    assert len(player.plan["steps"]) == len(report_b["features"]) and not player.plan["omitted"]
    # Swapping is blocked while stock preview is active.
    pane.swap_libraries()
    assert pane.library[2] == "LibraryB.tools"
    press(player.exit)
    wait(lambda: canvas.ready)

    press(pane.simulations[1])
    wait(lambda: canvas.ready)
    assert player.plan is not None and player.plan["library_sha256"] == sha_a
    assert len(player.plan["omitted"]) == 1 and player.plan["omitted"][0]["bit"] == 0
    press(player.exit)
    wait(lambda: canvas.ready)

    # Save pair reflects promoted B as left and prior A as right without leaking filenames/paths.
    swapped_file = work / "swapped-pair.json"
    with patch.object(W.QFileDialog, "getSaveFileName", return_value=(str(swapped_file), "")):
        press(pane.save)
    saved_pair = json.loads(swapped_file.read_bytes())
    assert saved_pair["left_library_sha256"] == sha_b and saved_pair["right_library_sha256"] == sha_a
    assert saved_pair["rows"][0]["coverage"] == "lost"
    assert b"LibraryA.json" not in swapped_file.read_bytes()
    assert bytes(str(Path.home()), "utf8") not in swapped_file.read_bytes()

    # Cancellation during an in-flight comparison leaves no swap control and preserves active A.
    class DummyProcess:
        def terminate(self):
            pass

        def kill(self):
            pass

        def deleteLater(self):
            pass

    proc = DummyProcess()
    pane.pair = pane.secondary = None
    pane.other = (lib_a_bytes, ".json", "LibraryA.json")
    pane.task = (proc, pane.n, step_sha, sha_a)
    pane.cancel()
    assert pane.swap is None and pane.pair is None and "cancelled" in pane.failure.casefold()
    pane.finish(proc, False)
    assert pane.task is None and pane.other is None and pane.pair is None and pane.swap is None
    assert pane.library[2] == "LibraryB.tools"

    # Clear B after promoting B keeps promoted B as sole active library and updates stock action.
    pane.other = (lib_a_bytes, ".json", "LibraryA.json")
    pane.secondary = deepcopy(report_a)
    pane.pair = coverage_delta.compare(pane.report, pane.secondary, step_sha256=step_sha)
    pane.swapped = True
    pane.failure = ""
    pane.redraw()
    press(pane.compare)
    assert pane.other is None and pane.pair is None and pane.swap is None and not pane.swapped
    assert pane.library == (lib_b_bytes, ".tools", "LibraryB.tools")
    assert len(pane.simulations) == 1
    press(pane.simulations[0])
    wait(lambda: canvas.ready)
    assert player.plan is not None and player.plan["library_sha256"] == sha_b
    press(player.exit)
    wait(lambda: canvas.ready)

    # Disconnect synthetic library before creating a new revision so no worker starts automatically.
    press(pane.forget)
    assert pane.library is None and pane.task is None

    # Slotted plate: verify straight <-> offset sweep differences render and flip on swap.
    press(ui.talk)
    ui.chat.prefill(ui.chat.EXAMPLES[0][1])
    QTest.keyClick(ui.chat.prompt, Qt.Key_Return)
    wait(lambda: ui._pending is None and ui.opening is None and canvas.ready)
    plate_rev = ui.revisions[ui.index]
    plate_spec = plate_rev["spec"]
    assert plate_spec["kind"] == "plate" and plate_spec["slot_width"] > 0
    _, plate_step_sha = _ensure_step(ui, plate_rev)
    press(ui.cam)
    slot_a = _slotted_plate_report(
        plate_spec,
        plate_step_sha,
        sha_a,
        row=4,
        tool_guid=TOOL_A,
        sweep_mode="straight",
        center_offset=0.0,
    )
    slot_b = _slotted_plate_report(
        plate_spec,
        plate_step_sha,
        sha_b,
        row=7,
        tool_guid=TOOL_B,
        sweep_mode="offset",
        center_offset=0.5,
    )
    pane.n = ui.index + 1
    pane.library = (lib_a_bytes, ".json", "LibraryA.json")
    pane.other = (lib_b_bytes, ".tools", "LibraryB.tools")
    pane.report = slot_a
    pane.secondary = slot_b
    pane.pair = coverage_delta.compare(slot_a, slot_b, step_sha256=plate_step_sha)
    pane.swapped = False
    pane.failure = ""
    pane.redraw()
    text_before = "\n".join(_labels(pane))
    assert "Straight sweep" in text_before and "Offset sweep" in text_before
    assert "Slot sweep Straight → Offset" in text_before
    press(pane.picks[0][1])
    wait(lambda: canvas.ready)
    canvas.rotate(19, -11)
    wait(lambda: canvas.ready)
    slot_camera = replace(canvas.camera)
    press(pane.swap)
    text_after = "\n".join(_labels(pane))
    assert "Slot sweep Offset → Straight" in text_after
    assert canvas.camera == slot_camera and pane.selected is not None
    assert pane.selected["feature_key"] == "slot:0"
    assert pane.selected["slot_sweep"]["mode"] == "offset"
    capture(ui, "swap-slot")
    C.QCoreApplication.processEvents()
    print(ui.width(), "Synthetic CAM library A/B swap, rollback, guards and slot sweep passed", flush=True)


def run_real(ui, work, libraries, press, wait, capture):
    """Exercise bidirectional swap against real sealed N48 analyzer and public libraries."""
    from PySide6 import QtWidgets as W

    pane, player, canvas = ui.cutters, ui.stock, ui.canvas
    lib1 = libraries / "Denhac.json"
    lib2 = libraries / "Copenhagen.tools"
    assert pane.available and ui.cam.isVisible() and ui.cam.isEnabled()

    press(ui.cam)
    with patch.object(W.QFileDialog, "getOpenFileName", return_value=(str(lib1), "")):
        press(pane.load)
    wait(lambda: not pane.task, 67)
    assert pane.report and not pane.failure, pane.failure

    with patch.object(W.QFileDialog, "getOpenFileName", return_value=(str(lib2), "")):
        press(pane.compare)
    wait(lambda: not pane.task, 70)
    assert pane.pair and pane.secondary and not pane.failure, pane.failure

    sha_a = pane.pair["left_library_sha256"]
    sha_b = pane.pair["right_library_sha256"]
    first_item, first_button = pane.picks[0]
    press(first_button)
    wait(lambda: canvas.ready)
    canvas.rotate(18, -12)
    wait(lambda: canvas.ready)
    saved_camera = replace(canvas.camera)

    _assert_swap_button_fits(pane, "Use library B")
    capture(ui, "real-swap-before")
    press(pane.swap)
    wait(lambda: canvas.ready)
    _assert_swap_button_fits(pane, "Return to prior A")
    assert pane.pair["left_library_sha256"] == sha_b and pane.pair["right_library_sha256"] == sha_a
    assert canvas.camera == saved_camera
    assert pane.selected is not None and pane.selected["feature_key"] == first_item["feature_key"]
    assert canvas.cam_focus is pane.selected
    capture(ui, "real-swap-after")

    real_file = work / "real-swapped-pair.json"
    with patch.object(W.QFileDialog, "getSaveFileName", return_value=(str(real_file), "")):
        press(pane.save)
    real_saved = json.loads(real_file.read_bytes())
    assert real_saved["left_library_sha256"] == sha_b and real_saved["right_library_sha256"] == sha_a

    press(pane.simulations[0])
    wait(lambda: canvas.ready)
    assert player.plan["library_sha256"] == sha_b and player.plan["steps"][0]["row"] == 10
    press(player.exit)
    wait(lambda: canvas.ready)

    press(pane.simulations[1])
    wait(lambda: canvas.ready)
    assert player.plan["library_sha256"] == sha_a and player.plan["steps"][0]["row"] == 15
    press(player.exit)
    wait(lambda: canvas.ready)

    press(pane.swap)
    assert pane.pair["left_library_sha256"] == sha_a and pane.pair["right_library_sha256"] == sha_b
    assert not pane.swapped and canvas.camera == saved_camera

    press(pane.swap)
    press(pane.compare)
    assert pane.pair is None and pane.other is None and pane.library[2] == "Copenhagen.tools"
    press(pane.forget)
    assert pane.library is None and pane.task is None
    print(ui.width(), "Real N48 library A/B swap, stock provenance and rollback passed", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reader", type=Path, help="Python environment for the optional STEP kernel")
    parser.add_argument("--display", type=Path, help="Trusted compiled Display for development")
    parser.add_argument("--software", action="store_true", help="Exercise the CPU fallback")
    parser.add_argument("--captures", type=Path, help="New directory for screenshots")
    parser.add_argument("--bundle", type=Path, help="Use the staged macOS application resources")
    parser.add_argument("--width", type=int, choices=(1024, 1440), action="append")
    parser.add_argument(
        "--libraries", type=Path, help="Public Denhac/Copenhagen fixture directory for a bundle test"
    )
    args = parser.parse_args()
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

    temp = tempfile.TemporaryDirectory(prefix="create-cam-swap-")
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
                ui.chat.prefill(ui.chat.EXAMPLES[1][1])
                QTest.keyClick(ui.chat.prompt, Qt.Key_Return)
                wait(lambda: ui._pending is None and ui.opening is None and ui.canvas.ready)
                if args.libraries:
                    run_real(ui, work, args.libraries, press, wait, capture)
                    ui.show_revision(1)
                run_synthetic(ui, work, press, wait, capture)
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

"""Exercise the editable projection of the unmodified public goBILDA short plate."""
import argparse
from dataclasses import replace
from hashlib import sha256
import math
import os
from pathlib import Path
import runpy
import sys
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT / "launch.py"))["verify"]()
sys.path.insert(0, str(ROOT))

from PySide6.QtTest import QTest
from qcam_core import bore_revision
from qcam_core.sketch import Sketch
from qcam_native.qt_compat import Qt, QtWidgets as W
from qcam_native.sketch_panel import SketchPanel
from qcam_native.workspace import MainWindow
from tests.public_cutters import FILES
from tests.public_stock import PLATES, SPANS
from tests.public_variant import wait
from tests.public_workbench import modal


def rejects(action):
    try:
        action()
    except ValueError:
        return
    raise AssertionError("Expected a rejected sketch input")


def state(sketch):
    return sketch.entities, sketch.dirty, sketch.can_undo, sketch.can_redo, sketch.issue()


def point_near(actual, expected):
    assert math.dist(actual, expected) < 1e-6, (actual, expected)


def check_core(sim):
    body, study, stock = sim.source, sim.study, sim.stock
    assert stock.available, stock.reason
    sketch = Sketch(body, study, stock)
    baseline = sketch.original
    assert isinstance(baseline, tuple)
    assert state(sketch) == (baseline, False, False, False, "")

    # Manufacturer STEP corner vertices on its positive X skin and the
    # central CYLINDRICAL_SURFACE axis. Dimensions are in millimeters.
    assert sketch.plane == "YZ"
    point_near(sketch.origin, (-21.5, 0, -45.5))
    point_near((sketch.width, sketch.height), (48, 48))
    corners = ((0, 0), (48, 0), (48, 48), (0, 48))
    expected_edges = {frozenset((a, b)) for a, b in zip(corners, corners[1:] + corners[:1])}
    edges = [e for e in baseline if e.kind == "line"]
    circles = [e for e in baseline if e.kind == "circle"]
    assert len(baseline) == 13 and len(edges) == 4 and len(circles) == 9
    assert all(not e.construction for e in baseline)
    assert all(e.silhouette and not e.link for e in edges)
    assert all(e.link.source_key == body.key and not e.detached for e in circles)
    assert {frozenset(tuple(round(v, 6) for v in p) for p in (e.a, e.b))
            for e in edges} == expected_edges
    assert sorted(round(e.radius, 6) for e in circles) == [2] * 8 + [7]
    center_bore, = (e for e in circles if e.radius > 6)
    point_near(center_bore.a, (24, 24))
    assert all(e.b is None for e in circles)
    assert sketch.omitted == len(sketch.slots) == 12
    expected_spans = [round(v, 6) for v, count in zip(SPANS, (8, 2, 2)) for _ in range(count)]
    assert sorted(round(math.dist(a, b), 6) for a, b, _ in sketch.slots) == sorted(expected_spans)
    assert all(math.isclose(r, 2, abs_tol=1e-6) for _, _, r in sketch.slots)

    point_near(sketch.snap((.08, .04), .1), (0, 0))
    point_near(sketch.snap((24.04, 24.03), .1), (24, 24))
    point_near(sketch.snap((.08, .04), .01), (.08, .04))
    assert sketch.hit((24, 31), .1) == baseline.index(center_bore)
    assert sketch.hit((2, 2), .1) is None
    cap = sketch.slots[0][0]
    point_near(sketch.snap((cap[0] + .02, cap[1]), .05), cap)

    bore_index = baseline.index(center_bore)
    assert center_bore.link.index == center_bore.link.original_index == 0
    rejects(lambda: sketch.copy_reference(0))
    sketch.copy_reference(bore_index)
    copy = sketch.entities[-1]
    assert copy.detached and copy.construction and copy.link is None
    assert copy.radius == center_bore.radius and copy.a == center_bore.a
    assert not sketch.issue() and not sketch.enlargement()
    rejects(lambda: sketch.copy_reference(len(sketch.entities)-1))
    sketch.set_radius(bore_index, 7.5)
    assert sketch.enlargement() == (0, 15) and sketch.entities[-1] == copy
    sketch.undo()
    sketch.undo()
    sketch.set_radius(bore_index, 7.5)
    revised = sketch.entities[bore_index]
    assert revised.a == center_bore.a and revised.radius == 7.5
    assert sketch.enlargement() == (0, 15)
    sketch.set_radius(bore_index, 6)
    assert sketch.enlargement() is None
    sketch.undo()
    assert len(sketch.entities) == len(baseline) and sketch.dirty and not sketch.issue()
    sketch.undo()
    assert sketch.entities == baseline and sketch.can_redo
    bore_undo = state(sketch)
    for index, radius in ((bore_index, 0), (bore_index, math.inf), (0, 7.5), (-1, 7.5)):
        rejects(lambda: sketch.set_radius(index, radius))
        assert state(sketch) == bore_undo
    sketch.redo()
    assert sketch.entities[bore_index] == revised
    sketch.undo()

    lower, = (e for e in edges if max(abs(e.a[1]), abs(e.b[1])) < 1e-6)
    sketch.delete(baseline.index(lower))
    opened = sketch.entities
    assert sketch.dirty and sketch.can_undo and not sketch.can_redo
    assert "open" in sketch.issue().lower(), sketch.issue()
    sketch.undo()
    assert state(sketch) == (baseline, False, False, True, "")
    initial_undo = state(sketch)

    for action in (
        lambda: sketch.line((1, 1), (1, 1)),
        lambda: sketch.line((math.nan, 1), (2, 2)),
        lambda: sketch.circle((2, 2), 0),
        lambda: sketch.circle((2, 2), -1),
        lambda: sketch.circle((2, 2), math.inf),
        lambda: sketch.rectangle((1, 1), (1, 3)),
        lambda: sketch.delete(-1),
        lambda: sketch.delete(len(baseline)),
    ):
        rejects(action)
        assert state(sketch) == initial_undo

    sketch.redo()
    assert sketch.entities == opened and "open" in sketch.issue().lower()
    sketch.line(lower.a, lower.b)
    assert not sketch.issue(), sketch.issue()
    sketch.line(lower.b, lower.a)
    assert "duplicate" in sketch.issue().lower(), sketch.issue()
    sketch.undo()
    assert not sketch.issue() and sketch.can_redo

    # A two-corner rectangle is one edit. These contours cross the central
    # bore, which remains selectable, so crossing checks must include circles.
    repaired = sketch.entities
    sketch.rectangle((16, 23), (19, 25))
    assert len(sketch.entities) == len(repaired) + 4
    assert "crossing" in sketch.issue().lower(), sketch.issue()
    assert not sketch.can_redo
    sketch.undo()
    assert sketch.entities == repaired and sketch.can_redo

    # A duplicate, a segment crossing the profile, and an open endpoint
    # are permitted as construction geometry and excluded from its profile.
    sketch.line(lower.b, lower.a, construction=True)
    sketch.line((24, 21), (24, 48), construction=True)
    assert all(e.construction for e in sketch.entities[-2:])
    assert not sketch.issue() and not sketch.can_redo

    sketch.reset()
    assert sketch.entities == baseline and sketch.original == baseline
    assert not sketch.dirty and not sketch.issue()
    sketch.line((3, 46), (11, 46))
    sketch.line((6, 44), (6, 47))
    assert "crossing" in sketch.issue().lower(), sketch.issue()

    sketch.reset()
    sketch.circle(center_bore.a, center_bore.radius)
    assert "duplicate" in sketch.issue().lower(), sketch.issue()
    sketch.undo()
    sketch.circle((32, 24), 1)
    assert "crossing" in sketch.issue().lower(), sketch.issue()

    remaining = Sketch(body, study, stock)
    while remaining.entities:
        remaining.delete(len(remaining.entities) - 1)
    assert "empty" in remaining.issue().lower(), remaining.issue()
    remaining.line((2, 2), (3, 3), construction=True)
    assert "empty" in remaining.issue().lower(), remaining.issue()
    bow_tie = (corners[0], corners[2], corners[1], corners[3], corners[0])
    for a, b in zip(bow_tie, bow_tie[1:]):
        remaining.line(a, b)
    assert "crossing" in remaining.issue().lower(), remaining.issue()

    rejects(lambda: Sketch(replace(body, raw=body.raw[:-1]), study, stock))
    rejects(lambda: Sketch(body, replace(study, choices=study.choices[:-1]), stock))
    rejects(lambda: Sketch(body, study, replace(stock, axis=1)))


def opening_target(action):
    """Observe the constructor boundary without ever opening a modal."""
    class Opening(Exception):
        pass

    with patch("qcam_native.variant.VariantDialog", side_effect=Opening) as constructor:
        try:
            action()
        except Opening:
            return constructor.call_args.args[1]
        constructor.assert_not_called()
        return None


def check_projection(panel, click, capture, width):
    sketch = panel.sketch
    click((24, 31))
    original = panel.selection
    assert panel.link_actions.isVisible() and "Linked bore" in panel.selection_label.text()
    assert sketch.study.source_key[5:17] in panel.parent_label.text()
    QTest.mouseClick(panel.copy_button, Qt.LeftButton)
    assert panel.selection == original and "Detached copy" in panel.source_label.text()
    detached = sketch.entities[-1]
    assert detached.detached and detached.construction
    # Cycle coincident circles without changing selection radius or zoom.
    click((24, 31))
    assert sketch.entities[panel.selection] == detached
    assert panel.link_actions.isHidden() and "Detached" in panel.selection_label.text()
    click((24, 31))
    assert panel.selection == original and panel.link_actions.isVisible()
    panel.diameter.setValue(15)
    assert not panel.edit_button.isEnabled() and not panel.copy_button.isEnabled()
    QTest.mouseClick(panel.delete_button, Qt.LeftButton)
    before = state(sketch)
    result = []

    def inspect(dialog):
        assert dialog.project.isVisible() and not dialog.project.isEnabled()
        assert dialog.index == 0 and dialog.source is sketch.source
        dialog.size_field.setValue(15)
        QTest.mouseClick(dialog.preview, Qt.LeftButton)
        wait(lambda: not dialog.job)
        child, study, selected = dialog.result
        record = dialog.record
        assert dialog.project.isEnabled() and record["active"] == "child"
        assert child.key == "step:" + record["child"]
        assert math.dist(study.choices[selected].hole.axis, sketch.study.choices[0].hole.axis) > 1.99
        result.append((child, study, record))
        QTest.mouseClick(dialog.original, Qt.LeftButton)
        assert not dialog.project.isEnabled()
        rejects(lambda: sketch.project_variant(0, child, study, bore_revision.undo(record)))
        QTest.mouseClick(dialog.changed, Qt.LeftButton)
        assert dialog.project.isEnabled()
        # The existing through-hole enters the transferred solid from the
        # opposite skin. Repeating it at another ordinal must be ambiguous.
        other = next(i for i, c in enumerate(study.choices) if i != selected and not c.slot)
        choices = list(study.choices)
        choices[other] = choices[selected]
        ambiguous = replace(study, choices=tuple(choices))
        try:
            sketch.project_variant(0, child, ambiguous, record)
        except ValueError as error:
            assert "ambiguous" in str(error)
        else:
            raise AssertionError("Duplicate bore bound by display order")
        rejects(lambda: sketch.project_variant(0, child, replace(study, choices=study.choices[:-1]), record))
        rejects(lambda: sketch.project_variant(0, replace(child, raw=child.raw[:-1]), study, record))
        rejects(lambda: sketch.project_variant(1, child, study, record))
        rejects(lambda: sketch.project_variant(0, child, study, dict(record, child=record["source"])))
        assert state(sketch) == before
        capture(dialog, f"source-{width}")
        QTest.mouseClick(dialog.project, Qt.LeftButton)
        assert not dialog.isVisible(), dialog.status.text()

    modal(lambda: QTest.mouseClick(panel.edit_button, Qt.LeftButton), inspect)
    # Here the test panel and MainWindow are separate top-level windows.
    # Restore the test panel as the active shortcut target after the modal.
    panel.activateWindow()
    panel.canvas.setFocus()
    wait(lambda: panel.isActiveWindow() and panel.canvas.hasFocus())
    child, study, record = result[0]
    projected = sketch.entities[original]
    assert panel.diameter.value() == 15 and math.isclose(projected.radius, 7.5, abs_tol=1e-6)
    assert projected.link.source_key == child.key and child.key[5:17] in panel.parent_label.text()
    assert sketch.entities[-1] == detached and math.isclose(detached.radius, 7., abs_tol=1e-6)
    assert all(e.link.source_key == child.key for e in sketch.entities if e.link)
    assert sketch.enlargement() == (0, 15) and not sketch.issue()
    assert panel.sim.source is sketch.source and panel.sim.study is sketch.study
    capture(panel, f"linked-{width}")
    # Save actions live inside the dialog. Block the competing edit before
    # construction, while preserving access to the same bore.
    assert opening_target(panel._edit_bore) == opening_target(panel._review) == 0
    after = state(sketch)
    another = next(i for i, e in enumerate(sketch.entities) if i != original and e.link)
    other = sketch.entities[another]
    rim = (other.a[0], other.a[1] + other.radius)
    click(rim)
    assert panel.selection == another
    assert opening_target(panel._edit_bore) is None
    assert "Undo" in panel.error_text.text() and "Reset" in panel.error_text.text()
    assert state(sketch) == after
    panel.diameter.setValue(4.2)
    assert opening_target(panel._review) is None
    assert opening_target(lambda: panel._variant(0, 15)) is None
    assert panel.diameter.value() == 4.2 and panel._pending()
    panel.canvas.setFocus()
    QTest.keyClick(panel.canvas,Qt.Key_Escape)
    assert not panel._pending() and panel.selection==another and state(sketch)==after
    panel.diameter.setValue(4.2)
    assert panel._pending()
    QTest.mouseClick(panel.delete_button, Qt.LeftButton)
    QTest.mouseClick(panel.undo_button, Qt.LeftButton)
    assert sketch.entities == before[0] and sketch.study.source_key[5:17] in panel.parent_label.text()
    click(rim)
    assert opening_target(panel._edit_bore) == other.link.original_index
    QTest.mouseClick(panel.redo_button, Qt.LeftButton)
    assert sketch.entities[original] == projected and sketch.entities[-1] == detached
    # Never discard an unrelated dimension when projecting a new parent.
    sketch.set_radius(another, sketch.entities[another].radius - .1)
    state_with_local_edit = state(sketch)
    click((24, 31.5))
    assert panel.selection == original and opening_target(panel._edit_bore) is None
    rejects(lambda: sketch.project_variant(0, child, study, record))
    assert state(sketch) == state_with_local_edit
    # A local edit back to the original radius cannot change the identity
    # of the projected parent, even if just B appears enlarged.
    sketch.set_radius(original, sketch.original[original].radius)
    sketch.set_radius(another, 2.1)
    assert not sketch.issue() and sketch.enlargement() is None
    assert opening_target(panel._review) is None
    assert opening_target(lambda: panel._variant(other.link.original_index, 4.2)) is None
    sketch.delete(original)
    assert sketch.variant_conflict(other.link.original_index)
    QTest.mouseClick(panel.reset_button, Qt.LeftButton)
    assert sketch.entities == sketch.original and not panel.dirty()


def check_panel(sim, capture):
    for width, height in ((920, 550), (1120, 760)):
        panel = SketchPanel(sim)
        try:
            panel.resize(width, height)
            panel.show()
            panel.activateWindow()
            canvas = panel.canvas
            canvas.setFocus()
            QTest.qWait(60)
            assert panel.width() == width and panel.height() == height
            assert canvas.isVisible() and canvas.hasFocus()

            def click(point):
                pixel = canvas.to_screen(point).toPoint()
                assert canvas.rect().contains(pixel), (point, pixel, canvas.rect())
                QTest.mouseMove(canvas, pixel)
                QTest.mouseClick(canvas, Qt.LeftButton, pos=pixel)

            sketch = panel.sketch
            baseline = sketch.entities
            assert not panel.dirty() and not sketch.issue()
            capture(panel, f"sketch-{width}")
            check_projection(panel, click, capture, width)

            # Pointer selection and keyboard deletion must expose the open
            # outline. Undo uses a real button and redo is available after it.
            click((24, 0))
            assert panel.selection is not None
            assert sketch.entities[panel.selection].kind == "line"
            QTest.keyClick(canvas, Qt.Key_Delete)
            assert panel.dirty() and len(sketch.entities) == len(baseline) - 1
            assert "open" in sketch.issue().lower()
            assert "blocked" in panel.status_title.text().lower()
            assert "open" in panel.status_detail.text().lower()
            capture(panel, f"open-{width}")
            QTest.mouseClick(panel.undo_button, Qt.LeftButton)
            assert sketch.entities == baseline and panel.redo_button.isEnabled()

            # Cancel a pending line before clicking again. The first point
            # after Escape must not complete the canceled line.
            canvas.setFocus()
            QTest.keyClick(canvas, Qt.Key_L)
            assert panel.tool_buttons["line"].isChecked()
            click((0, 0))
            QTest.keyClick(canvas, Qt.Key_Escape)
            assert sketch.entities == baseline and not panel.dirty()
            click((2, 5))
            assert sketch.entities == baseline

            QTest.mouseClick(panel.construction, Qt.LeftButton)
            assert panel.construction.isChecked()
            QTest.mouseClick(panel.tool_buttons["circle"], Qt.LeftButton)
            click((24, 24))
            click((27.5, 24))
            circle = sketch.entities[-1]
            assert len(sketch.entities) == len(baseline) + 1
            assert circle.kind == "circle" and circle.construction
            point_near(circle.a, (24, 24))
            assert math.isclose(circle.radius, 3.5, abs_tol=.4), circle
            assert panel.dirty() and not sketch.issue()
            assert not panel.redo_button.isEnabled()
            capture(panel, f"construction-{width}")
            QTest.mouseClick(panel.reset_button, Qt.LeftButton)
            assert sketch.entities == baseline and not panel.dirty()

            canvas.setFocus()
            QTest.keyClick(canvas, Qt.Key_L)
            assert canvas.raw_cursor is None
            QTest.keyClick(canvas, Qt.Key_Home)
            point_near(canvas.pointer, (24, 24))
            assert not canvas._set_pointer((100001, 0), Qt.AltModifier)
            assert not canvas._set_pointer((-100001, 0))
            point_near(canvas.raw_cursor, (24, 24))
            QTest.keyClick(canvas, Qt.Key_Return)
            QTest.keyClick(canvas, Qt.Key_Right)
            QTest.keyClick(canvas, Qt.Key_Right)
            QTest.keyClick(canvas, Qt.Key_Return)
            line = sketch.entities[-1]
            assert len(sketch.entities) == len(baseline) + 1
            assert line.kind == "line" and line.construction
            point_near(line.a, (24, 24))
            assert math.dist(line.b, (28, 24)) < .4, line
        finally:
            panel.close()
            W.QApplication.processEvents()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plate", type=Path)
    parser.add_argument("libraries", type=Path)
    parser.add_argument("--views", type=Path)
    args = parser.parse_args()
    if args.views:
        assert not args.views.resolve().is_relative_to(ROOT)
        args.views.mkdir(mode=0o700)
    source = args.plate.absolute()
    library = args.libraries.absolute() / "Copenhagen.tools"
    raw, library_bytes = source.read_bytes(), library.read_bytes()
    assert "step:" + sha256(raw).hexdigest() == PLATES[1][0]
    assert sha256(library_bytes).hexdigest() == FILES[library.name][0]

    app = W.QApplication([])
    window = MainWindow(reader_python=Path(os.environ["QCAM_READER_PYTHON"]))
    sim = window.simulation

    def capture(widget, name):
        if args.views:
            QTest.qWait(60)
            assert widget.grab().save(str(args.views / (name + ".png")))

    try:
        window.resize(1024, 680)
        window.show()
        assert window.open_path(library)
        assert window.open_path(source, preview=True)
        deadline = time.monotonic() + 60
        while window.job:
            assert time.monotonic() < deadline, "Public plate import timed out"
            QTest.qWait(15)
        body, study, stock = sim.source, sim.study, sim.stock
        assert body is window.doc.primary and study and stock
        assert body.key == study.source_key == PLATES[1][0] and body.raw == raw
        assert study.library.sha256 == FILES[library.name][0]
        check_core(sim)
        check_panel(sim, capture)
        assert sim.source is window.doc.primary is body
        assert sim.study is study and sim.stock is stock and not window.dirty
        assert source.read_bytes() == body.raw == raw and library.read_bytes() == library_bytes
        print("PASS public plate projection, sketch validity, history, stale inputs and offscreen editing")
        print("PASS linked revision, fixed detached circle, ambiguous parent refusal, undo and redo")
    finally:
        window.close()
        app.processEvents()


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions")
    main()

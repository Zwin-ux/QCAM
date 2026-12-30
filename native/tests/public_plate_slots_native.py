"""Verify the public short plate's native slot edit, history and STEP publication."""
import argparse
from contextlib import redirect_stdout
from hashlib import sha256
import json
from math import dist, isclose
import os
from pathlib import Path
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
# The cold child's stdout is exactly one JSON receipt.
with redirect_stdout(sys.stderr if "--cold" in sys.argv else sys.stdout):
    runpy.run_path(str(ROOT / "launch.py"))["verify"]()
sys.path.insert(0, str(ROOT))

from qcam_core import setup_project
from qcam_core.cutter_library import load_cutters
from qcam_core.simulation import simulate
from tests.public_cutters import FILES

SHORT_SHA = "a028b681e9aa899326a5f32d244c432665659507f1b53c208d6fd3dba28c684f"
FACES = (1, 28, 29, 30)
LENGTH = 8.686292
NEW_LENGTH = 10.686292
# Measured from the two cap centers on the original STEP, midway between skins.
MIDPOINT = (-22.75, 24., (-37.5 - 32.813708498985) / 2)


def slot_index(study, length):
    matches = []
    for index, choice in enumerate(study.choices):
        opening = choice.hole
        if opening.kind != "Through slot":
            continue
        midpoint = tuple(origin - axis * opening.depth / 2
                         for origin, axis in zip(opening.center, opening.axis))
        if dist(midpoint, MIDPOINT) < 1e-5:
            matches.append(index)
    assert len(matches) == 1, matches
    index, = matches
    opening = study.choices[index].hole
    assert isclose(opening.diameter, 4., abs_tol=1e-6)
    assert isclose(opening.depth, 2.5, abs_tol=1e-6)
    assert abs(opening.axis[0]) > .999999 and abs(opening.direction[2]) > .999999
    assert isclose(opening.diameter + opening.span, length, abs_tol=1e-6)
    assert study.simulated == len(study.choices) == 21
    assert study.choices[index].tool.row == 1
    return index


def receipt(body, study):
    index = slot_index(study, NEW_LENGTH)
    assert body.key == study.source_key == "step:" + sha256(body.raw).hexdigest()
    assert body.index.geometry_digest == study.geometry
    return {
        "source": body.key,
        "geometry": study.geometry,
        "library": study.library.sha256,
        "slot_faces": list(study.choices[index].hole.faces),
        "rows": [choice.tool.row for choice in study.choices],
    }


def cold_read(path, library, reader):
    project, stamp = setup_project.load(path, reader, Event())
    assert stamp is None
    body = project.primary
    assert body.raw == path.read_bytes()
    print(json.dumps(receipt(body, simulate(body, load_cutters(library)))))


def native(plate, library, reader, views):
    from PySide6.QtTest import QTest
    from qcam_native.feature_browser import FeatureBrowser
    from qcam_native.navigation import CommandDialog
    from qcam_native.plate_panel import PlateDialog
    from qcam_native.qt_compat import Qt, QtCore as C, QtWidgets as W
    from qcam_native.workspace import MainWindow
    from tests.public_workbench import modal, wait

    app = W.QApplication([])
    window = MainWindow(reader_python=reader)
    sim = window.simulation
    window.show()

    def click(widget, point=None):
        assert widget.isVisible() and widget.isEnabled(), widget
        if point is None:
            QTest.mouseClick(widget, Qt.LeftButton)
        else:
            QTest.mouseClick(widget, Qt.LeftButton, pos=point)

    def key(key, mods=Qt.NoModifier):
        active = app.focusWidget()
        assert active is not None
        QTest.keyClick(active, key, mods)

    def tab_to(widget):
        for _ in range(40):
            if widget.hasFocus():
                return
            key(Qt.Key_Tab)
        raise AssertionError(f"Tab did not reach {widget.accessibleName()}")

    def type_length(dialog, value):
        assert dialog.amount.hasFocus()
        dialog.amount.selectAll()
        QTest.keyClicks(app.focusWidget(), value)
        assert dialog.amount.hasAcceptableInput(), dialog.amount.text()

    def from_commands(exercise):
        errors, seen = [], []

        def choose(dialog):
            assert isinstance(dialog, CommandDialog)
            assert dialog.query.hasFocus()
            QTest.keyClicks(dialog.query, "Edit plate")
            assert dialog.results.count() == 1
            index = dialog.results.currentItem().data(Qt.UserRole)
            assert dialog.entries[index][1] is window.plate_button
            # Commands returns to the shell before the chosen action opens Plate.
            C.QTimer.singleShot(100, inspect)
            key(Qt.Key_Return)

        def inspect():
            dialog = app.activeModalWidget()
            if not isinstance(dialog, PlateDialog):
                return
            seen.append(dialog)
            try:
                wait(dialog.isActiveWindow)
                exercise(dialog)
            except Exception as exc:
                errors.append(exc)
            finally:
                if dialog.isVisible():
                    with patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Discard):
                        dialog.reject()

        modal(lambda: QTest.keyClick(window, Qt.Key_K, Qt.ControlModifier), choose)
        assert len(seen) == 1, "The Commands result did not open Plate"
        if errors:
            raise errors[0]

    def capture(dialog, name, width, height):
        QTest.qWait(25)
        assert window.size() == C.QSize(width, height)
        assert dialog.width() <= width and dialog.height() <= height
        assert dialog.canvas.width() >= 300
        assert dialog.inspector.horizontalScrollBar().maximum() == 0
        assert dialog.field_label.isVisible() and dialog.amount.isVisible()
        assert dialog.numbers[0][1].width() > 0 and dialog.numbers[1][1].width() > 0
        if views:
            assert dialog.grab().save(str(views / f"slot-{name}-{width}.png"))

    def exercise(dialog, width, height, saved_path):
        assert isinstance(dialog, PlateDialog)
        before = dialog.history
        original = before.current
        assert dialog.state is original and dialog.canvas.study is original.study
        initial_index = slot_index(original.study, LENGTH)
        choice = original.study.choices[initial_index]
        assert choice.hole.key == "slot:0"
        assert tuple(sorted(face + 1 for face in choice.hole.faces)) == FACES
        assert not dialog.apply_button.isEnabled() and not dialog.save_step.isEnabled()
        assert not dialog.undo.isEnabled() and not dialog.save_project.isEnabled()

        canvas = dialog.canvas
        click(canvas.cameras["Plan"])
        key(Qt.Key_Home)
        click(canvas.cameras["Plan"])
        click(dialog.inspect_toggle)
        assert not dialog.inspector.isVisible()
        canvas.repaint()
        hit = canvas._hits[initial_index].boundingRect().center().toPoint()
        assert sum(path.contains(C.QPointF(hit)) for path in canvas._hits) == 1
        click(canvas, hit)
        assert dialog.target == initial_index and not dialog.inspector.isVisible()
        click(dialog.inspect_toggle)

        # Enter from another row and use the model list's normal keyboard navigation.
        item = dialog.items[initial_index]
        group = item.parent()
        row = group.indexOfChild(item)
        neighbor = group.child(row - 1 if row else 1)
        dialog.tree.scrollToItem(neighbor)
        click(dialog.tree.viewport(), dialog.tree.visualItemRect(neighbor).center())
        assert dialog.tree.currentItem() is neighbor and dialog.tree.hasFocus()
        key(Qt.Key_Down if row else Qt.Key_Up)
        assert dialog.target == initial_index and dialog.tree.currentItem() is item
        assert "width 4 mm" in item.data(0, Qt.AccessibleDescriptionRole)
        assert "overall length 8.686292 mm" in item.data(0, Qt.AccessibleDescriptionRole)
        tab_to(dialog.amount)
        assert dialog.heading.text() == "Lengthen slot"
        assert dialog.amount.accessibleName() == "Overall length in millimeters"
        assert "2.5 mm deep" in dialog.detail.text()
        assert dialog.amount.value() == LENGTH and not dialog.apply_button.isEnabled()
        capture(dialog, "original", width, height)

        dialog.amount.selectAll()
        key(Qt.Key_Backspace)
        assert not dialog.amount.hasAcceptableInput()
        assert not dialog.apply_button.isEnabled() and dialog.cancel_button.isVisible()
        assert not canvas.allowed and "overall length" in dialog.message.text().lower()
        key(Qt.Key_Escape)
        assert dialog.amount.hasFocus() and dialog.amount.value() == LENGTH
        assert dialog.amount.hasAcceptableInput() and dialog.tree.isEnabled()

        for invalid in ("8", "16.686292", "56.686292"):
            type_length(dialog, invalid)
            assert not dialog.apply_button.isEnabled() and not canvas.allowed
            assert dialog.message.text() and dialog.numbers[1][1].text() == "—"
            assert dialog.history is before and canvas.study is original.study
            key(Qt.Key_Escape)
            assert dialog.amount.hasFocus() and dialog.amount.value() == LENGTH

        with patch("qcam_core.plate_slots._verified_body") as revalidate:
            type_length(dialog, str(NEW_LENGTH))
            revalidate.assert_not_called()
        assert dialog.numbers[0][1].text() == "8.686292 → 10.686292\u00a0mm"
        assert "Proposed slot length" in dialog.status.text() and "dashed" in dialog.hint.text()
        assert dialog.numbers[1][0].text() == "Proposed Δ"
        assert dialog.numbers[1][1].text() == "-20.000 mm³"
        assert dialog.history is before and dialog.state is original and not dialog.job
        assert canvas.target == initial_index and canvas.allowed and canvas.amount == NEW_LENGTH
        assert dialog.apply_button.isEnabled() and not dialog.cam.isEnabled()
        assert not dialog.preview_button.isEnabled() and not dialog.timeline.isEnabled()
        assert not dialog.inspect_toggle.isEnabled()
        capture(dialog, "pending", width, height)
        for new_width, expected_inspector in ((1099, 254), (1100, 278)):
            dialog.resize(new_width, dialog.height())
            QTest.qWait(20)
            assert dialog.width() == new_width and dialog.inspector.width() == expected_inspector
            assert dialog.amount.value() == NEW_LENGTH and dialog.target == initial_index
            assert dialog.history is before and dialog.apply_button.isEnabled()
        dialog.resize(min(1380, width - 24), dialog.height())
        click(canvas.cameras["3D"])
        assert dialog.history is before and dialog.amount.value() == NEW_LENGTH
        capture(dialog, "pending-iso", width, height)
        pose = canvas.camera_pose()

        # Preserve the uncommitted value through the camera click and use Tab/Return.
        tab_to(dialog.apply_button)
        key(Qt.Key_Return)
        assert dialog.job and dialog.cancel_button.text() == "Cancel rebuild"
        assert not any(control.isEnabled() for control in (
            dialog.amount, dialog.timeline, dialog.save_step, dialog.save_project, dialog.cam
        ))
        wait(lambda: dialog.job is None)
        assert dialog.history.cursor == 1, (dialog.message.text(), dialog.status.text())
        child = dialog.history.current
        new_index = slot_index(child.study, NEW_LENGTH)
        assert tuple(child.study.choices[new_index].hole.faces) != tuple(choice.hole.faces)
        assert dialog.target == new_index and dialog.tree.currentItem() is dialog.items[new_index]
        assert dialog.amount.hasFocus() and dialog.amount.value() == NEW_LENGTH
        assert dialog.state is child and canvas.study is child.study and canvas.camera_pose() == pose
        assert dialog.status.text().startswith("Verified step 1")
        assert "dashed" not in dialog.hint.text() and dialog.filename.text().endswith(original.body.name)
        row = dialog.timeline.item(1)
        assert "10.686292 mm" in row.text() and "Slot" in row.data(Qt.AccessibleTextRole)
        assert dialog.timeline.visualItemRect(row).height() >= 2 * dialog.timeline.fontMetrics().height()
        assert child.body.raw != original.body.raw and child.study.library is original.study.library
        assert isclose(original.body.mesh["volume"] - child.body.mesh["volume"], 20., abs_tol=1e-5)
        assert child.study == simulate(child.body, original.study.library)
        assert sim.source is original.body and sim.study is original.study
        assert window.doc is dialog.document and window.doc.primary is original.body
        assert dialog.save_step.isEnabled() and dialog.save_project.isEnabled()
        assert "session-only" not in dialog.save_project.accessibleDescription()
        capture(dialog, "rebuilt-iso", width, height)
        click(canvas.cameras["Plan"])
        capture(dialog, "rebuilt", width, height)

        click(dialog.preview_button)
        assert dialog.views.currentWidget() is dialog.preview and dialog.preview.study is child.study
        assert dialog.preview.selected == new_index and dialog.preview.fraction == 1.
        assert child.body.key[5:17] in dialog.revision.text()
        assert dialog.coverage.text() == "21 of 21 covered"
        assert "Solid" in dialog.difference.text() and "-20" in dialog.difference.text()
        assert not dialog.save_step.isEnabled()
        click(dialog.preview_button)

        def inspect_cam(browser):
            assert isinstance(browser, FeatureBrowser)
            assert browser.body is child.body and browser.study is child.study
            assert browser._index() == new_index
            browser.reject()

        modal(lambda: click(dialog.cam), inspect_cam)
        dialog.activateWindow()
        QTest.qWait(35)
        canvas.setFocus()  # Reactivate the offscreen shortcut target after the nested modal.
        key(Qt.Key_Z, Qt.ControlModifier)
        wait(lambda: dialog.history.cursor == 0)
        assert dialog.state is original and canvas.study is original.study
        assert dialog.target == initial_index and dialog.redo.isEnabled()
        assert dialog.save_project.isEnabled()
        assert "session-only" not in dialog.save_project.accessibleDescription()
        assert not dialog.save_step.isEnabled()
        click(dialog.inspect_toggle)  # Focus the canvas, then return to the field.
        click(dialog.inspect_toggle)
        type_length(dialog, str(NEW_LENGTH))
        redo_history = dialog.history
        click(dialog.apply_button)
        assert dialog.job
        QTest.keyClick(dialog, Qt.Key_Escape)
        wait(lambda: dialog.job is None)
        assert "cancel" in dialog.message.text().lower()
        assert dialog.history is redo_history and dialog.state is original
        assert not dialog.redo.isEnabled() and dialog.apply_button.isEnabled()

        # A real verified result queued after host ownership changed must be refused.
        click(dialog.apply_button)
        assert dialog.job
        with patch.object(window, "generation", window.generation + 1):
            wait(lambda: dialog.job is None)
            assert "changed" in dialog.message.text().lower() and not dialog.apply_button.isEnabled()
            assert dialog.history is redo_history and dialog.state is original
        QTest.keyClick(dialog, Qt.Key_Escape)
        assert dialog.redo.isEnabled() and dialog.amount.value() == LENGTH
        canvas.setFocus()
        key(Qt.Key_Z, Qt.ControlModifier | Qt.ShiftModifier)
        wait(lambda: dialog.history.cursor == 1)
        assert dialog.state is child and canvas.study is child.study and dialog.target == new_index

        click(dialog.revise_button)
        assert dialog.amount.hasFocus() and dialog.apply_button.text() == "Rebuild history"
        assert canvas.study is original.study and dialog.target == initial_index
        type_length(dialog, "11.186292")
        assert dialog.apply_button.isEnabled()
        key(Qt.Key_Escape)
        assert dialog.amount.hasFocus() and dialog.amount.value() == NEW_LENGTH
        assert dialog.state is child and dialog.target == new_index

        # A picker can outlive the active revision. Deliver a real path after Undo.
        raced = saved_path.with_name("raced-" + saved_path.name)

        def picker_after_undo(*_args, **_kwargs):
            click(dialog.undo)
            return str(raced), ""

        with patch.object(W.QFileDialog, "getSaveFileName", side_effect=picker_after_undo):
            click(dialog.save_step)
        assert not raced.exists() and "changed" in dialog.status.text().lower()
        click(dialog.redo)
        assert dialog.history.current is child

        # Exercise exclusive publication against the real original and against a
        # second save to the new destination. Supply the picker result offscreen.
        with patch.object(W.QFileDialog, "getSaveFileName", return_value=(str(plate), "")):
            click(dialog.save_step)
        assert sha256(plate.read_bytes()).hexdigest() == SHORT_SHA
        assert "verified a separate step" not in dialog.status.text().lower()
        with patch.object(W.QFileDialog, "getSaveFileName", return_value=(str(saved_path), "")) as picker:
            click(dialog.save_step)
            assert picker.call_count == 1 and "Verified a separate STEP" in dialog.status.text()
            assert saved_path.read_bytes() == child.body.raw
            published_file = saved_path.stat()
            click(dialog.save_step)
            assert "Verified a separate STEP" not in dialog.status.text()
            assert saved_path.stat().st_ino == published_file.st_ino
            assert saved_path.read_bytes() == child.body.raw

        with patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Cancel) as prompt:
            QTest.keyClick(dialog, Qt.Key_Escape)
        assert dialog.isVisible() and prompt.call_count == 1
        assert "session-only" not in prompt.call_args.args[2]
        assert prompt.call_args.args[3] & W.QMessageBox.Save
        with patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Discard):
            click(dialog.close_button)
        assert not dialog.isVisible()
        return receipt(child.body, child.study)

    with TemporaryDirectory(prefix="plate-slot-native-") as folder:
        for width, height in ((1024, 680), (1440, 900)):
            window.resize(width, height)
            window.activateWindow()
            QTest.qWait(40)
            if not sim.library:
                assert window.open_path(library)
            assert window.open_path(plate, preview=True)
            wait(lambda: not window.job)
            assert sim.active and not sim.timer.isActive()
            assert window.plate_button.isVisible() and window.plate_button.isEnabled()
            original = sim.source
            original_study = sim.study
            saved = Path(folder) / f"slot-{width}.step"
            receipts = []
            inspect = lambda dialog: receipts.append(exercise(dialog, width, height, saved))
            if width == 1024:
                from_commands(inspect)
            else:
                modal(lambda: click(window.plate_button), inspect)
            assert sim.source is original and sim.study is original_study
            assert sha256(original.raw).hexdigest() == SHORT_SHA
            expected, = receipts

            assert window.open_path(saved, preview=True)
            wait(lambda: not window.job)
            assert sim.active and sim.source is window.doc.primary and sim.source is not original
            assert receipt(sim.source, sim.study) == expected
            assert not sim.timer.isActive()
            cold = subprocess.run(
                [sys.executable, "-IB", str(Path(__file__).resolve()), str(saved),
                 str(library.parent), "--cold"],
                cwd=folder, check=True, capture_output=True, text=True, timeout=90,
            )
            assert json.loads(cold.stdout) == expected
            assert sha256(plate.read_bytes()).hexdigest() == SHORT_SHA
            print(f"PASS offscreen plate slots {width}", flush=True)
    window.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("plate", type=Path)
    parser.add_argument("libraries", type=Path)
    parser.add_argument("--views", type=Path)
    parser.add_argument("--cold", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    plate = args.plate.absolute()
    library = args.libraries.absolute() / "Copenhagen.tools"
    reader = Path(os.environ["QCAM_READER_PYTHON"]).absolute()
    pin = FILES[library.name][0]
    assert sha256(library.read_bytes()).hexdigest() == pin
    if args.cold:
        cold_read(plate, library, reader)
        return
    assert os.environ.get("QT_QPA_PLATFORM") == "offscreen"
    assert sha256(plate.read_bytes()).hexdigest() == SHORT_SHA
    if args.views:
        assert not args.views.resolve().is_relative_to(ROOT)
        args.views.mkdir(mode=0o700)
    native(plate, library, reader, args.views)
    assert sha256(plate.read_bytes()).hexdigest() == SHORT_SHA
    assert sha256(library.read_bytes()).hexdigest() == pin
    print("PASS verified STEP copies, both widths and original pins")


if __name__ == "__main__":
    main()

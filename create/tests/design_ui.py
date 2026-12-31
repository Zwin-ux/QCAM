"""Offscreen desktop regression. Fresh private home, no installed clients or accounts."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import patch
from zipfile import ZipFile

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--reader", type=Path, help="Python environment for the optional STEP kernel")
parser.add_argument("--captures", type=Path, help="New directory for screenshots")
parser.add_argument(
    "--retain-exports",
    type=Path,
    help="New directory for the checked plate and seat comparisons and their STEP exports",
)
install = parser.add_mutually_exclusive_group(required=True)
install.add_argument("--source", action="store_true", help="Exercise a checkout without optional renderers")
install.add_argument("--bundle", type=Path, help="Use the staged macOS application resources")
parser.add_argument("--width", type=int, choices=(1024, 1440), action="append")
parser.add_argument("--library", type=Path, help="Public Copenhagen.tools coverage fixture")
flow = parser.add_mutually_exclusive_group()
flow.add_argument("--editing-only", action="store_true")
flow.add_argument("--plate-only", action="store_true")
flow.add_argument("--comparison-only", action="store_true", help="Compare saved and current revisions")
flow.add_argument("--seat-only", action="store_true", help="Rebuild and measure two orthogonal sections")
flow.add_argument("--retry-only", action="store_true", help="Check recovery after renderer exit")
flow.add_argument("--setup-only", action="store_true", help="Check a Qt-only source environment")
args = parser.parse_args()
if args.setup_only and (args.reader or not args.source):
    parser.error("Run --setup-only with --source in a Qt-only environment.")
if args.bundle and not args.reader:
    parser.error("Use --reader to specify the prepared STEP environment for the bundle.")
if args.source and args.library:
    parser.error("Library coverage needs the separately verified analyzer in a bundle.")
if args.library:
    args.library = args.library.absolute()
if args.retain_exports and not args.comparison_only:
    parser.error("Use --retain-exports only with --comparison-only.")
if not __debug__:
    raise SystemExit("Run with assertions enabled.")
os.umask(0o077)
root = Path(__file__).resolve().parents[1]
if args.bundle:
    root = args.bundle.absolute() / "Contents/Resources/project"
if args.captures:
    args.captures = args.captures.absolute()
    args.captures.mkdir(mode=0o700)
if args.retain_exports:
    args.retain_exports = args.retain_exports.absolute()
    args.retain_exports.mkdir(mode=0o700)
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
import design_plan
from studio.window import Window


application = launch.setup()
renderer = None if args.source else launch.safe_renderer()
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


def run(width):
    height = 680 if width == 1024 else 900
    ui = Window(reader, renderer)
    ui.resize(width, height)
    ui.show()
    ui.activateWindow()
    wait(lambda: ui.chat.prompt.hasFocus())
    folder = scratch / str(width)
    folder.mkdir()
    try:
        capture(ui, "launch")
        if args.setup_only:
            assert not ui.can_sketch and ui.gallery is None
            assert ui.manual.isVisible() and ui.manual.isEnabled()
            assert ui.manual.text() == "Set up sketching…"
            assert [entry for text, entry in ui.action_list() if "sketch" in text.lower()] == [
                ui.design_action
            ]
            assert ui.manual.visibleRegion().boundingRect() == ui.manual.rect()
            answered = []

            def setup_help():
                dialog = application.activeModalWidget()
                try:
                    assert isinstance(dialog, W.QMessageBox) and dialog.parent() is ui
                    assert dialog.text() == "Sketching needs the local STEP engine."
                    assert "requirements-desktop.txt" in dialog.detailedText()
                    assert "Python 3.12" in dialog.informativeText()
                    assert dialog.standardButtons() == W.QMessageBox.Ok
                    capture(dialog, "requirements-" + str(width))
                    answered.append(True)
                except Exception as problem:
                    answered.append(problem)
                finally:
                    if dialog:
                        QTest.keyClick(dialog, Qt.Key_Escape)

            C.QTimer.singleShot(70, setup_help)
            if width == 1024:
                press(ui.manual)
            else:
                ui.manual.setFocus()
                QTest.keyClick(ui.manual, Qt.Key_Space)
            wait(lambda: answered and not application.activeModalWidget())
            if answered[0] is not True:
                raise answered[0]
            assert ui.design_page is None and not ui.revisions and ui.chat.provider == "local"
            assert not ui.output.exists() and ui.chat.prompt.isEnabled()
            print(width, "Local setup help, unchanged chat and no implicit install passed", flush=True)
            return

        ui.notify_status("Saved the conversation.")
        status = ui.statusBar()
        assert status.isVisible() and status.currentMessage()
        if args.source:
            assert ui.gallery is None and ui.design_action is not None, "Missing source Sketch workflow."
            assert ui.manual.isVisible() and ui.manual.isEnabled()
            assert ui.manual.visibleRegion().boundingRect() == ui.manual.rect()
            assert ui.manual.text() == "Sketch a part"
            actions = [(text, target) for text, target in ui.action_list() if text == "Sketch a part"]
            assert actions == [("Sketch a part", ui.design_action)], actions
            if width == 1440:
                ui.manual.setFocus()
                QTest.keyClick(ui.manual, Qt.Key_Space)
                wait(lambda: ui.design_page is not None)
            else:
                press(ui.manual)
        else:
            press(ui.manual)
        assert not status.isVisible() and not status.currentMessage()
        d = ui.design_page
        assert ui.pages.currentWidget() is d and d.plane.hasFocus()
        assert not d.features and not d.export_button.isEnabled() and not d.save_button.isEnabled()
        assert not d.more_exports.isEnabled()
        assert not any(action in d.formats.values() for _, action in d.action_list())
        capture(ui, "blank")
        assert (ui.width(), ui.height()) == (width, height), ui.size()

        def draw(tool, a, b):
            press(d.tools[tool])
            canvas = d.plane
            start, end = canvas.point(*a), canvas.point(*b)
            assert canvas.visibleRegion().contains(start) and canvas.visibleRegion().contains(end)
            QTest.mouseMove(canvas, start, 10)
            QTest.mousePress(canvas, Qt.LeftButton, Qt.NoModifier, start)
            QTest.mouseMove(canvas, end, 15)
            QTest.qWait(25)
            if not d.features and not d.future:
                capture(ui, "stroke")
            QTest.mouseRelease(canvas, Qt.LeftButton, Qt.NoModifier, end)
            QTest.qWait(60)
            assert d.form and d.form.shape == tool

        def fill(name, value):
            w = d.form.inputs[name]
            d.scroll.ensureWidgetVisible(w)
            QTest.qWait(18)
            press(w)
            QTest.keyClick(w, Qt.Key_A, Qt.ControlModifier)
            QTest.keyClicks(w, str(value))
            QTest.qWait(25)
            assert w.text() == str(value), w.text()

        def ready(n):
            wait(lambda: d.job is None)
            assert d.form is None and len(d.features) == n, d.problem.text()
            assert d.solid.isVisible() and d.tree.count() == n
            wait(lambda: d.solid.ready or d.solid.problem)
            assert d.solid.image and not d.solid.problem
            assert bool(d.solid.software) == args.source and set(d.solid.ids) == {0, 1}
            assert min(d.solid.image.width(), d.solid.image.height()) >= 180
            assert d.export_button.isEnabled()
            assert (ui.width(), ui.height()) == (width, height), ui.size()

        def add(n):
            assert d.apply.isEnabled(), d.problem.text()
            press(d.apply)
            ready(n)
            capture(ui, "stage" + str(n))
            print(width, n, d.features[-1], d.receipt["geometry"], flush=True)

        def plate_review():
            draw("rectangle", (-50, -30), (50, 30))
            press(d.apply)
            ready(1)
            assert not d.review_button.isEnabled()
            draw("slot", (-13, 0), (13, 0))
            fill("length", 36)
            fill("width", 10)
            press(d.apply)
            ready(2)
            assert d.review_button.isEnabled()
            draw("circle", (-40, -20), (-37, -20))
            press(d.form.patterns["grid"])
            press(d.apply)
            ready(3)
            assert d.review_button.isEnabled()
            original = d.receipt

            def inspect():
                press(d.review_button)
                r = d.review
                assert r and r.isVisible(), d.problem.text()
                s = r.stock
                wait(lambda: r.canvas.ready)
                assert (r.canvas._proc is None) == args.source and s.slider.hasFocus()
                assert (ui.width(), ui.height()) == (width, height), ui.size()
                assert s.slider.maximum() == 100 and s.state["removed_mm3"] == 0
                assert (
                    not r.coverage.isEnabled() and s.plan["steps"][0]["length_mm"] == d.features[1]["length"]
                )
                return r, s

            r, s = inspect()
            capture(ui, "review-blank")
            QTest.keyClick(s.slider, Qt.Key_Space)
            wait(lambda: s.slider.value() >= 4)
            QTest.keyClick(s.slider, Qt.Key_Space)
            wait(lambda: r.canvas.ready)
            assert 0 < s.state["active_depth_mm"] < 8 and not s.timer.isActive()
            assert s.current.text() == "Center slot"
            assert "36 × 10 mm slot" in s.description.text() and "Cutter row" not in s.description.text()
            capture(ui, "review-slot")
            assert s.save.isEnabled()
            QTest.mouseClick(s.end, Qt.LeftButton)
            assert s.state["completed"] == 5 and not s.save.isEnabled()
            assert r.canvas.painted_stock is not s.state
            with patch.object(
                W.QFileDialog, "getSaveFileName", side_effect=AssertionError("Saved an undisplayed frame")
            ):
                s.save_report()
                QTest.keyClick(s.slider, Qt.Key_S, Qt.ControlModifier)
            wait(lambda: r.canvas.ready and r.canvas.painted_stock is s.state)
            assert s.save.isEnabled()
            first = s.state["removed_mm3"]
            assert abs(first - 3613.09721495) < 1e-5
            press(s.exit)
            assert d.isVisible() and d.review is None and d.receipt == original
            assert d.review_button.hasFocus()
            QTest.mouseClick(
                d.tree.viewport(),
                Qt.LeftButton,
                Qt.NoModifier,
                d.tree.visualItemRect(d.tree.item(1)).center(),
            )
            press(d.edit)
            fill("length", 44)
            press(d.apply)
            ready(3)
            assert d.features[1]["length"] == 44 and d.receipt["step"] != original["step"]
            assert d.before.isVisible() and "36 → 44" in d.change.text() and "−640 mm³" in d.change.text()
            after = d.solid.image.copy()
            after_info = d.receipt
            capture(ui, "after-edit")
            press(d.before)
            wait(lambda: d.solid.ready)
            assert d.before.isChecked() and d.solid.image != after
            assert not d.export_button.isEnabled() and not d.save_button.isEnabled()
            assert not d.edit.isEnabled() and not d.review_button.isEnabled() and not d.flat.isEnabled()
            assert not d.remove.isEnabled() and not d.undo.isEnabled()
            with patch.object(
                W.QFileDialog, "getSaveFileName", side_effect=AssertionError("Previous view was exported")
            ):
                QTest.keyClick(d.before, Qt.Key_S, Qt.ControlModifier)
                QTest.qWait(35)
            capture(ui, "before-edit")
            QTest.keyClick(d.before, Qt.Key_Escape)
            wait(lambda: d.solid.ready and not d.before.isChecked())
            assert d.receipt is after_info and d.solid.image == after
            assert d.edit.isEnabled() and d.review_button.isEnabled()
            r, s = inspect()
            QTest.keyClick(s.slider, Qt.Key_End)
            wait(lambda: r.canvas.ready)
            assert abs(s.state["removed_mm3"] - first - 640) < 1e-5
            assert abs(s.state["excess_mm3"]) < 1e-6
            assert s.current.text() == "Mounting hole +X +Y"
            assert "Ø6 mm" in s.description.text() and "Cutter row" not in s.description.text()
            capture(ui, "review-final")
            if args.library:
                with patch.object(W.QFileDialog, "getOpenFileName", return_value=(str(args.library), "")):
                    press(r.choose)
                assert r.job and not s.save.isEnabled()
                press(r.stop)
                assert not r.job and s.save.isEnabled() and not r.coverage.isEnabled()
                with patch.object(W.QFileDialog, "getOpenFileName", return_value=(str(args.library), "")):
                    press(r.choose)
                wait(lambda: not r.job, 75)
                assert r.checked and r.coverage.isChecked(), r.note.text()
                assert r.checked["step_sha256"] == d.receipt["step"] and len(r.checked["steps"]) == 5
                assert s.state["removed_mm3"] == 0
                press(s.end)
                wait(lambda: r.canvas.ready)
                assert abs(s.state["excess_mm3"]) < 1e-6
                assert s.current.text() == "Center slot"
                assert "44 × 10 mm slot" in s.description.text() and "Cutter row 15" in s.description.text()
                capture(ui, "coverage-final")
                press(r.drawn)
                assert s.state["removed_mm3"] == 0
                press(r.coverage)
                press(s.forward)
                wait(lambda: r.canvas.ready)
                bad = folder / "bad.tools"
                bad.write_bytes(b"{}")
                with patch.object(W.QFileDialog, "getOpenFileName", return_value=(str(bad), "")):
                    press(r.choose)
                wait(lambda: not r.job, 75)
                assert "unchanged" in r.note.text() and s.state["completed"] == 1
            path = folder / "plate.json"
            with patch.object(W.QFileDialog, "getSaveFileName", return_value=(str(path), "")):
                press(s.save)
            result = json.loads(path.read_bytes())
            assert (
                result["step_sha256"] == d.receipt["step"]
                and result["frame"]["progress"] == s.state["progress"]
            )
            assert result["plan_sha256"] == d.receipt["plan"]
            if args.library:
                assert result["library_sha256"] == hashlib.sha256(args.library.read_bytes()).hexdigest()
            model = Path(d.asset.name) / "model.step"
            contents = model.read_bytes()
            model.write_bytes(contents + b"x")
            denied = folder / "stale.json"
            with patch.object(W.QFileDialog, "getSaveFileName", return_value=(str(denied), "")):
                press(s.save)
            assert not denied.exists() and "Couldn’t save" in r.note.text()
            model.write_bytes(contents)

            def change_during_stock_save(*args, **kwargs):
                model.write_bytes(contents + b"changed")
                return str(denied), ""

            try:
                with patch.object(
                    W.QFileDialog, "getSaveFileName", side_effect=change_during_stock_save
                ) as picker:
                    press(s.save)
                picker.assert_called_once()
                assert not denied.exists() and "Couldn’t save" in r.note.text()
            finally:
                model.write_bytes(contents)
            press(s.exit)
            denied_step = folder / "replaced.step"
            pinned = d.receipt

            def swap_receipt(*args, **kwargs):
                d.receipt = dict(pinned)
                return str(denied_step), ""

            try:
                with patch.object(W.QFileDialog, "getSaveFileName", side_effect=swap_receipt) as picker:
                    press(d.export_button)
                picker.assert_called_once()
                assert not denied_step.exists() and "Couldn’t verify and save" in d.problem.text()
            finally:
                d.receipt = pinned
            press(d.undo)
            ready(3)
            assert d.receipt["step"] == original["step"]
            r, s = inspect()
            assert r.checked is None
            QTest.keyClick(s.slider, Qt.Key_Escape)
            wait(lambda: d.review is None)
            print(
                width,
                "Manual plate, 640 mm3 revision, playback and stale refusal passed"
                + (". Cutter matching and cancellation passed" if args.library else ""),
                flush=True,
            )

        def editing():
            draw("rectangle", (-28, -15), (28, 15))
            press(d.apply)
            ready(1)
            press(d.edit)
            fill("angle", "9007199254740993")
            assert d.candidate()["features"][0]["angle"] == 9007199254740993 % 360, (
                "Angle was rounded before reduction"
            )
            fill("angle", "-360.25")
            assert d.candidate()["features"][0]["angle"] == 359.75
            fill("angle", 0)
            fill("x", "1e-999")
            assert not d.apply.isEnabled() and d.problem.text()
            fill("x", "0000000000000000000000000000001")
            assert not d.apply.isEnabled() and d.problem.text()
            fill("x", 0)
            fill("width", 64)
            canvas = d.plane

            def shift(a, b):
                p = canvas.point(*a)
                q = canvas.point(*b)
                QTest.mousePress(canvas, Qt.LeftButton, Qt.NoModifier, p)
                QTest.mouseMove(canvas, q, 21)
                QTest.mouseRelease(canvas, Qt.LeftButton, Qt.NoModifier, q)
                QTest.qWait(80)

            shift((0, 0), (5, 2))
            assert d.form.inputs["width"].text() == "64", "Dragging lost typed width"
            assert d.form.inputs["x"].text() == "5" and d.form.inputs["y"].text() == "2"
            fill("width", 0)
            shift((0, 0), (5, 2))
            assert not d.apply.isEnabled() and d.form.inputs["width"].text() == "0"
            fill("width", 70)
            shift((39, 2), (44, 2))
            assert d.form.inputs["x"].text() == "10", "New extension did not take part in hit testing"
            capture(ui, "moved")
            press(d.apply)
            ready(1)
            assert d.receipt["geometry"]["bounds_mm"] == [-25, -13, 0, 45, 17, 8]
            press(d.undo)
            ready(1)
            press(d.undo)
            wait(lambda: d.job is None)
            assert not d.features
            draw("rectangle", (-10, -10), (10, 10))
            press(d.apply)
            ready(1)
            draw("rectangle", (-30, -15), (10, 15))
            labels = [title for title, widget in d.action_list()]
            assert len(labels) == len(set(labels)), labels
            assert (d.apply.text(), d.apply) in d.action_list()
            assert not any(widget is d.form.ops[d.form.operation] for _, widget in d.action_list())
            assert not any(widget is d.form.patterns["single"] for _, widget in d.action_list())
            press(d.form.ops["pad"])
            fill("depth", 12)
            fill("z", 0)
            press(d.form.patterns["grid"])
            fill("rows", 1)
            fill("dy", 0)
            press(d.apply)
            ready(2)
            QTest.mouseClick(
                d.tree.viewport(),
                Qt.LeftButton,
                Qt.NoModifier,
                d.tree.visualItemRect(d.tree.item(0)).center(),
            )
            press(d.remove)
            ready(1)
            assert d.features[0]["pattern"]["columns"] == 2
            assert abs(d.receipt["geometry"]["volume_mm3"] - 21600) < 0.00001
            press(d.edit)
            assert d.form.profile() == d.features[0] and not d.apply.isEnabled()
            assert d.form.patterns["grid"].isChecked()
            fill("depth", 14)
            assert d.form.profile()["pattern"] == d.features[0]["pattern"]
            capture(ui, "first-pattern")
            press(d.apply)
            ready(1)
            assert abs(d.receipt["geometry"]["volume_mm3"] - 25200) < 0.00001
            draw("circle", (0, 0), (3, 0))
            fill("diameter", 8)
            shift((0, 0), (-7, 1))
            assert d.form.inputs["x"].text() == "-7" and d.form.inputs["diameter"].text() == "8"
            press(d.apply)
            ready(2)
            assert d.features[1]["x"] == -7
            print(
                width,
                "Draft move preserves width, blocked draft, edited hit testing, first pattern and new seed passed",
                flush=True,
            )

        def renderer_retry():
            view = d.solid
            retry = d.retry_button

            def available():
                return any(button is retry for _, button in d.action_list())

            def fail():
                assert view.proc is not None
                view.proc.kill()
                wait(lambda: view.problem and view.proc is None)
                assert view.image is None

            def pose():
                camera = view.camera
                return camera.az, camera.el, camera.pan, camera.zoom

            def recovered():
                wait(lambda: view.ready and view.image and not view.problem)
                assert not retry.isVisible() and not available()
                assert (ui.width(), ui.height()) == (width, height), ui.size()

            assert not retry.isVisible() and not available()
            draw("rectangle", (-35, -22), (35, 22))
            fill("depth", 8)
            press(d.apply)
            ready(1)
            original = d.receipt
            press(d.edit)
            fill("depth", 10)
            press(d.apply)
            ready(1)
            asset, metadata, plan_features = d.asset, d.receipt, d.features
            assert d.baseline[1] is original and original["step"] != metadata["step"]
            baseline = d.baseline
            history = json.dumps((d.past, d.future))
            selected = d.tree.currentRow()
            plan = design_plan.dumps(d.plan())

            def same_design():
                assert d.asset is asset and d.receipt is metadata and d.features is plan_features
                assert d.baseline is baseline and d.tree.currentRow() == selected
                assert history == json.dumps((d.past, d.future))
                assert plan == design_plan.dumps(d.plan())

            def refused_retry():
                with patch.object(view, "part", wraps=view.part) as render:
                    press(retry)
                    render.assert_not_called()
                assert retry.isVisible() and view.problem and view.proc is None
                same_design()

            press(d.tints["blue"])
            ready(1)
            QTest.keyClick(view, Qt.Key_Right)
            QTest.keyClick(view, Qt.Key_Plus)
            recovered()
            current_pose = pose()
            assert current_pose != (-54, 34, (0.0, 0.0), 1.0)
            current_image = view.image.copy()
            press(d.before)
            recovered()
            old_pose, old_image = pose(), view.image.copy()
            assert d.before.isChecked() and old_image != current_image

            fail()
            assert retry.isVisible() and retry.isEnabled() and available()
            assert not d.save_button.isEnabled() and not d.export_button.isEnabled()
            assert retry.visibleRegion().boundingRect() == retry.rect()
            baseline_mesh = Path(baseline[0].name) / "part.mesh"
            data = baseline_mesh.read_bytes()
            try:
                baseline_mesh.write_bytes(data + b"!")
                refused_retry()
                assert d.before.isChecked() and not d.export_button.isEnabled()
            finally:
                baseline_mesh.write_bytes(data)

            press(retry)
            recovered()
            assert view.hasFocus()
            assert d.before.isChecked() and view.image == old_image and pose() == old_pose
            assert not d.save_button.isEnabled() and not d.export_button.isEnabled()
            with patch.object(W.QFileDialog, "getSaveFileName", side_effect=AssertionError("Before export")):
                d.export()
            same_design()
            QTest.keyClick(view, Qt.Key_Escape)
            recovered()
            assert not d.before.isChecked() and view.image == current_image and pose() == current_pose

            press(d.back)
            assert ui.manual.isVisible() and ui.manual.text() == "Resume design"
            fail()
            assert not retry.isVisible()
            ui.notify_status("Saved the conversation.")
            assert status.isVisible() and status.currentMessage()
            press(ui.manual)
            assert not status.isVisible() and not status.currentMessage()
            assert d.isVisible() and retry.isVisible() and available()
            press(d.flat)
            assert not retry.isVisible() and not available()
            press(d.volume)
            assert retry.isVisible() and view.proc is None

            current_step = Path(asset.name) / "model.step"
            data = current_step.read_bytes()
            try:
                current_step.write_bytes(data + b"!")
                refused_retry()
            finally:
                current_step.write_bytes(data)
            with patch.dict(metadata, plan="0" * 64):
                refused_retry()

            def choose_retry():
                dialog = W.QApplication.activeModalWidget()
                assert isinstance(dialog, W.QDialog)
                try:
                    field = dialog.findChild(W.QLineEdit)
                    matches = dialog.findChild(W.QListWidget)
                    QTest.keyClicks(field, "retry 3d")
                    assert matches.count() == 1 and matches.item(0).text() == retry.text()
                    QTest.keyClick(field, Qt.Key_Return)
                finally:
                    if dialog.isVisible():
                        dialog.reject()

            C.QTimer.singleShot(80, choose_retry)
            QTest.keyClick(ui.focusWidget() or view, Qt.Key_K, Qt.ControlModifier)
            recovered()
            assert not d.before.isChecked() and pose() == current_pose and view.image == current_image
            assert d.tints["blue"].isChecked() and d.edges.isChecked()
            same_design()

            target = folder / "recovered.step"
            with patch.object(W.QFileDialog, "getSaveFileName", return_value=(str(target), "")):
                press(d.export_button)
            assert hashlib.sha256(target.read_bytes()).hexdigest() == metadata["step"]
            assert metadata["step"] != original["step"]
            capture(ui, "retry-recovered")
            print(width, "Renderer recovery, stale refusal, camera, history and verified export passed")

        if args.comparison_only or args.seat_only:
            import comparison_ui

            comparison_ui.run(ui, d, folder, wait, press, capture, ready, fill, seat_only=args.seat_only)
            if args.retain_exports:
                comparison_ui.retain_exports(folder, args.retain_exports / str(width))
            return

        if args.retry_only:
            renderer_retry()
            return

        if args.editing_only:
            editing()
            return

        if args.plate_only:
            plate_review()
            return
        QTest.keyClick(d.plane, Qt.Key_P)
        QTest.qWait(45)
        assert d.tools["polygon"].isChecked()
        # A distinct snap point two mm from the start must not close early.
        vertices = [(1, 0), (40, 0), (40, 20), (0, 20), (0, 1)]
        for pt in vertices:
            QTest.mouseClick(d.plane, Qt.LeftButton, Qt.NoModifier, d.plane.point(*pt))
            QTest.qWait(25)
        assert d.form is None, "Distinct polygon vertex was silently dropped"
        QTest.keyClick(d.plane, Qt.Key_Return)
        QTest.qWait(55)
        assert d.form and len(d.form.vertices) == len(vertices)
        capture(ui, "polygon")
        press(d.abort_button)
        assert not d.features

        draw("rectangle", (-72, -48), (72, 48))
        assert not d.form.ops["through"].isEnabled()
        fill("depth", 10)
        fill("radius", 65)
        assert not d.apply.isEnabled()
        fill("radius", 12)
        capture(ui, "pad")
        add(1)
        draw("circle", (0, 0), (38, 0))
        press(d.form.ops["pad"])
        fill("depth", 12)
        add(2)
        draw("circle", (0, 0), (18, 0))
        add(3)
        draw("circle", (0, 0), (25, 0))
        press(d.form.ops["pocket"])
        fill("depth", 5)
        add(4)
        draw("circle", (31, 0), (34, 0))
        fill("diameter", 5)
        press(d.form.patterns["radial"])
        fill("count", 8)
        capture(ui, "circle-pattern")
        add(5)
        draw("slot", (-61, -30), (-47, -30))
        press(d.form.patterns["grid"])
        capture(ui, "grid")
        add(6)
        draw("rectangle", (-62, -19), (-46, 19))
        press(d.form.ops["pocket"])
        fill("radius", 6)
        fill("depth", 6)
        fill("z", 10)
        press(d.form.patterns["grid"])
        fill("rows", 1)
        fill("dy", 0)
        add(7)
        reference = d.receipt
        assert abs(reference["geometry"]["volume_mm3"] - 147448.50230) < 0.001
        last = d.tree.visualItemRect(d.tree.item(6))
        assert d.tree.viewport().rect().contains(last), last
        before = d.solid.image.copy()
        press(d.edges)
        ready(7)
        assert not d.edges.isChecked() and before != d.solid.image
        press(d.edges)
        ready(7)
        assert d.edges.isChecked() and before == d.solid.image
        press(d.tints["blue"])
        ready(7)
        assert not d.tints["blue"].icon().isNull()
        assert all(w.icon().isNull() for key, w in d.tints.items() if key != "blue")
        assert d.verified.isVisible()
        assert d.solid.frame_lens[18] > 0 and set(d.solid.ids) == {0, 1}
        capture(ui, "finish")
        tree = d.tree
        point = tree.visualItemRect(tree.item(2)).center()
        QTest.mouseClick(tree.viewport(), Qt.LeftButton, Qt.NoModifier, point)
        QTest.qWait(50)
        assert tree.currentRow() == 2
        press(d.edit)
        assert not d.form.changes.isVisible()
        fill("diameter", 40)
        assert d.form.changes.isVisible()
        assert d.form.change_grid.itemAtPosition(0, 1).widget().text() == "36 → 40 mm"
        assert d.form.rebuild.text() == "4 later features will rebuild."
        fill("diameter", 0)
        assert not d.form.changes.isVisible() and not d.apply.isEnabled()
        fill("diameter", 36)
        assert not d.form.changes.isVisible() and not d.apply.isEnabled()
        assert not d.problem.text()
        fill("diameter", 40)
        assert d.features[2]["diameter"] == 36
        capture(ui, "edit")
        press(d.apply)
        ready(7)
        assert d.features[2]["diameter"] == 40 and d.receipt["geometry"] != reference["geometry"]
        changed = d.receipt
        press(d.undo)
        ready(7)
        assert d.receipt["geometry"] == reference["geometry"] and d.features[2]["diameter"] == 36
        press(d.redo)
        ready(7)
        assert d.receipt["geometry"] == changed["geometry"] and d.features[2]["diameter"] == 40
        design = folder / "Carrier.qdesign"
        step = folder / "Carrier.step"
        with patch.object(W.QFileDialog, "getSaveFileName", return_value=(str(design), "")):
            press(d.save_button)
        assert design_plan.loads(design.read_text(encoding="utf8"))["features"] == d.features
        with patch.object(W.QFileDialog, "getSaveFileName", return_value=(str(step), "")):
            press(d.export_button)
        assert hashlib.sha256(step.read_bytes()).hexdigest() == changed["step"]
        assert d.more_exports.isEnabled() and d.more_exports.isVisible()
        assert d.more_exports.mapTo(ui, d.more_exports.rect().topRight()).x() < width
        assert all(action in dict(d.action_list()).values() for action in d.formats.values())
        scope = d.document_scope()
        glb = folder / "Carrier.glb"
        menu = d.more_exports.menu()

        def choose_blender():
            if menu.isVisible():
                if menu.activeAction() is None:
                    QTest.keyClick(menu, Qt.Key_Down)
                QTest.keyClick(menu, Qt.Key_Return)

        with patch.object(W.QFileDialog, "getSaveFileName", return_value=(str(glb.with_suffix("")), "")):
            d.more_exports.setFocus()
            C.QTimer.singleShot(80, choose_blender)
            C.QTimer.singleShot(1200, lambda: menu.isVisible() and menu.close())
            QTest.keyClick(d.more_exports, Qt.Key_Space)
            QTest.qWait(125)
        # The offscreen platform has no window manager to reactivate the parent after a popup.
        assert not menu.isVisible()
        ui.activateWindow()
        QTest.qWait(70)
        assert glb.is_file(), d.problem.text()
        assert glb.read_bytes().startswith(b"glTF") and d.current_document(scope)
        package = folder / "Carrier.zip"
        with patch.object(W.QFileDialog, "getSaveFileName", return_value=("", "")):
            d.formats["zip"].trigger()
        assert not package.exists() and d.current_document(scope)
        with patch.object(W.QFileDialog, "getSaveFileName", return_value=(str(package), "")):
            d.formats["zip"].trigger()
        assert package.is_file(), d.problem.text()
        with ZipFile(package) as bundle:
            assert bundle.read("model.glb") == glb.read_bytes()
            assert bundle.read("model.step") == step.read_bytes()
            assert bundle.read("part.qdesign") == design.read_bytes()
        existing = folder / "Existing.glb"
        existing.write_bytes(b"keep")
        with patch.object(W.QFileDialog, "getSaveFileName", return_value=(str(existing), "")):
            d.formats["glb"].trigger()
        assert existing.read_bytes() == b"keep" and "already exists" in d.problem.text()
        stale = folder / "Stale.glb"
        finish = d.tint
        try:
            with (
                patch.object(W.QFileDialog, "getSaveFileName", return_value=(str(stale), "")),
                patch("studio.documents.os.fsync", side_effect=lambda _: setattr(d, "tint", "amber")),
            ):
                d.formats["glb"].trigger()
            assert not stale.exists() and "Couldn’t verify and save" in d.problem.text()
        finally:
            d.tint = finish
        assert d.current_document(scope)
        d.issue("")
        press(d.new_button)
        assert not d.features and not d.past and not d.future
        with patch.object(W.QFileDialog, "getOpenFileName", return_value=(str(design), "")):
            press(d.open_button)
        ready(7)
        assert d.receipt["geometry"] == changed["geometry"]
        capture(ui, "open")
        press(d.back)
        assert ui.manual.isVisible() and ui.manual.text() == "Resume design"
        press(ui.manual)
        assert ui.design_page is d and d.receipt["plan"] == changed["plan"]
        press(d.flat)
        QTest.keyClick(d.plane, Qt.Key_C)
        QTest.qWait(35)
        assert d.tools["circle"].isChecked()
        QTest.keyClick(d.plane, Qt.Key_Escape)
        QTest.qWait(35)
        assert d.tools["select"].isChecked()
        press(d.volume)
        v = d.solid
        at = v.rect().center()
        before = v.image.copy()
        QTest.mousePress(v, Qt.LeftButton, Qt.NoModifier, at)
        QTest.mouseMove(v, at + C.QPoint(84, -15), 15)
        QTest.mouseRelease(v, Qt.LeftButton, Qt.NoModifier, at + C.QPoint(84, -15))
        ready(7)
        assert v.image != before
        capture(ui, "orbit")
        print(
            width, "Manual drawing, editing, verified STEP, undo, redo and editable reopen passed", flush=True
        )
    except BaseException:
        if args.captures:
            ui.grab().save(str(args.captures / f"{width}-failed.png"))
        raise
    finally:
        with patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Discard):
            if ui.design_page:
                ui.design_page.saved = ui.design_page.features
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

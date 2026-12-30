"""Review a terminal slot proposal and cold-reopen an explicitly saved edit."""
import argparse
import json
from math import dist, isclose
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tests.public_live import QTest, Qt, C, W, MainWindow, wait
from tests.public_plate_replay_native import WIDTHS, capture, click, commands, find, focus, key, place, save, select
from tests.public_slot_terminal import PART, LIBRARY, digest
from tests.public_cutters import FILES
from qcam_core import plate_history
from qcam_native.navigation import CommandDialog
from qcam_native.plate_difference import PlateDifferenceDialog
from qcam_native.plate_panel import PlateDialog
from qcam_native.recovery import DraftShelf

SLOT = 10
ORIGINAL = 8.686291501015
LENGTH = "10.686292"
UNSAFE = "16.686292"
MIDPOINT = (-22.75, 24., -35.1568542494925)
FACES = {1, 28, 29, 30}
REMOVED = 4. * 2.5 * (float(LENGTH) - ORIGINAL)
REVIEW = "Review slot proposal"
DISMISS = "Dismiss terminal proposal"
PROPOSALS = {"propose-slot", "propose-hole"}
CLIENT = (sys.executable, "-IB", str(ROOT / "tools/live.py"))


def cli(*args, ok=True):
    client = C.QProcess()
    client.start(CLIENT[0], [*CLIENT[1:], *args])
    assert client.waitForStarted(3000)
    try:
        wait(lambda: client.state() == C.QProcess.NotRunning)
    finally:
        if client.state() != C.QProcess.NotRunning:
            client.kill()
            client.waitForFinished(3000)
    output = bytes(client.readAllStandardOutput()).decode("ascii")
    assert client.exitStatus() == C.QProcess.NormalExit
    assert client.exitCode() == (0 if ok else 2), (args, output[:150])
    assert not bytes(client.readAllStandardError())
    for private in (Path.home(), ROOT, "ISO-10303-21", "Carbide3D.json", "1123-0048-0048.STEP"):
        assert str(private) not in output
    assert len(output.splitlines()) == 1
    reply = json.loads(output)
    assert isinstance(reply, dict)
    if not ok:
        assert set(reply) == {"error"} and reply["error"]
    return reply


def dialog_flow(trigger, *steps):
    """Inspect modal widgets entered by real controls, including chained dialogs."""
    pending = list(steps)
    errors, seen = [], []

    def inspect():
        dialog = W.QApplication.activeModalWidget()
        if dialog is None or any(dialog is prior for prior in seen):
            return
        seen.append(dialog)
        timer.stop()
        try:
            assert pending, f"Unexpected modal {dialog.windowTitle()}"
            kind, check = pending.pop(0)
            assert isinstance(dialog, kind), (kind, dialog.windowTitle())
            wait(dialog.isActiveWindow)
            check(dialog)
        except Exception as exc:
            errors.append(exc)
        finally:
            if dialog.isVisible():
                with patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Discard):
                    dialog.reject()
            timer.start()

    timer = C.QTimer()
    timer.timeout.connect(inspect)
    timer.start(65)
    try:
        trigger()
    finally:
        timer.stop()
    if errors:
        raise errors[0]
    assert not pending, [kind.__name__ for kind, _ in pending]


def midpoint(hole):
    return tuple(c - a * hole.depth / 2 for c, a in zip(hole.center, hole.axis))


def near(actual, expected, tolerance=1e-6):
    assert isclose(actual, expected, rel_tol=0., abs_tol=tolerance), (actual, expected)


def slot_in(study, length):
    i, = (i for i, choice in enumerate(study.choices)
          if choice.hole.kind == "Through slot" and dist(midpoint(choice.hole), MIDPOINT) < 1e-5)
    choice = study.choices[i]
    h = choice.hole
    near(h.depth, 2.5)
    near(h.diameter, 4.)
    near(h.diameter + h.span, length)
    assert abs(h.axis[0]) > .999999 and abs(h.direction[2]) > .999999
    assert choice.tool.row == 5 and not choice.partial and not h.reason
    near(choice.slot_offset_mm, .4125)
    assert len(study.choices) == 21 and study.simulated == 20 and study.library.sha256 == LIBRARY
    return i


def verified(dialog):
    history = dialog.history
    assert history.cursor == 1 and len(history.states) == 2
    original, current = history.states
    old = slot_in(original.study, ORIGINAL)
    new = slot_in(current.study, float(LENGTH))
    assert old + 1 == SLOT and {face + 1 for face in original.study.choices[old].hole.faces} == FACES
    assert original.body.key == "step:" + PART
    assert current.body.key != original.body.key and current.study.geometry != original.study.geometry
    assert current.body.key == current.study.source_key
    assert current.body.index.geometry_digest == current.study.geometry
    assert dist(original.body.mesh["bounds"], current.body.mesh["bounds"]) < 1e-5
    near(original.body.mesh["volume"] - current.body.mesh["volume"], REMOVED, 1e-5)
    assert current.change.kind == "slot" and current.change.value == float(LENGTH)
    assert current.study.library is original.study.library is dialog.sim.library
    assert dialog.state is current and dialog.canvas.study is current.study
    return new


def compare(dialog, views, stem, width):
    history = dialog.history
    before, after = history.states
    old_faces = set(before.study.choices[slot_in(before.study, ORIGINAL)].hole.faces)
    new_faces = set(after.study.choices[slot_in(after.study, float(LENGTH))].hole.faces)

    def inspect(comp):
        wait(lambda: comp.job is None, 60)
        result = comp.measurement
        assert result is not None, comp.status.text()
        assert comp.baseline.currentData() == 0 and "original" in comp.baseline.currentText().lower()
        assert (result.before_key, result.before_geometry) == (before.body.key, before.study.geometry)
        assert (result.after_key, result.after_geometry) == (after.body.key, after.study.geometry)
        assert result is comp.view.result and result.offset == (0., 0., 0.)
        assert not result.added and result.added_mm3 == 0.
        near(result.removed_mm3, REMOVED, 1e-5)
        near(result.net_mm3, -REMOVED, 1e-5)
        near(result.shared_mm3, after.body.mesh["volume"], 1e-5)
        left, right = sorted(result.removed, key=lambda region: region.bounds_mm[2])
        for region in (left, right):
            near(region.volume_mm3, REMOVED / 2, 1e-5)
            assert old_faces.intersection(region.before_faces)
            assert new_faces.intersection(region.after_faces)
        assert left.bounds_mm[5] < MIDPOINT[2] < right.bounds_mm[2]
        near(left.bounds_mm[2], MIDPOINT[2] - float(LENGTH) / 2)
        near(right.bounds_mm[5], MIDPOINT[2] + float(LENGTH) / 2)
        capture(comp, views, stem, width)
        click(comp.close_button)

    dialog_flow(lambda: click(dialog.compare_button), (PlateDifferenceDialog, inspect))
    assert dialog.history is history and dialog.state is after


def snapshot(window):
    sim = window.simulation
    assert sim.active and not sim.timer.isActive()
    return (window.doc, window.dirty, window.generation, window.review_epoch,
            sim.source, sim.study, sim.library, sim.scenes.currentWidget(),
            sim.current(), sim.slider.value(), sim.view.camera_pose())


class Session:
    def __init__(self, window, width, views, folder):
        self.window, self.sim = window, window.simulation
        self.width, self.views, self.folder = width, views, folder
        self.endpoint = Path.home() / ".qcam-link" / "study"
        self.link = self.sim.link
        self.revision = None

    def consent(self, *, allow=True):
        def answer(box):
            assert box.defaultButton() == box.button(W.QMessageBox.Cancel)
            notice = box.text().lower()
            assert all(term in notice for term in ("10 minutes", "account", "slot", "provider", "stop link"))
            click(box.button(W.QMessageBox.Yes if allow else W.QMessageBox.Cancel))

        dialog_flow(lambda: click(self.link.button), (W.QMessageBox, answer))
        assert (self.link.server is not None) == allow
        if allow:
            assert self.endpoint.is_fifo() and self.endpoint.parent.stat().st_mode & 0o777 == 0o700
            state = cli("status")
            assert 0 < state["expires_in_s"] <= 600
            assert PROPOSALS <= set(state["capabilities"])
            self.revision = state["revision"]
            return state
        assert not self.endpoint.exists()

    def send(self, length=LENGTH, *, feature=SLOT, revision=None, ok=True):
        return cli("propose-slot", str(feature), length, "--revision", revision or self.revision, ok=ok)

    def pending(self, length=LENGTH, *, feature=SLOT, stable_focus=True):
        before = snapshot(self.window)
        focused = W.QApplication.focusWidget()
        reply = self.send(length, feature=feature)
        assert reply["proposal"] == {"feature": feature, "length_mm": float(length),
                                     "status": "pending_user_review"}
        assert set(reply) == {"proposal", "revision", "feature", "step", "max_step",
                              "playing", "capabilities", "expires_in_s"}
        assert reply["revision"] == self.revision and reply["step"] == self.sim.slider.value()
        assert PROPOSALS.isdisjoint(reply["capabilities"])
        assert self.sim.offer is not None
        for button in (self.sim.review_offer, self.sim.dismiss_offer):
            assert button.isVisible() and button.isEnabled() and button.focusPolicy() != Qt.NoFocus
            assert self.sim.dock.rect().contains(button.mapTo(self.sim.dock, button.rect().bottomRight()))
        review = self.sim.review_offer.accessibleName().lower()
        assert all(term in review for term in ("slot", str(feature), length, "overall", "mm")), review
        assert snapshot(self.window) == before
        if stable_focus:
            assert W.QApplication.focusWidget() is focused
        assert not tuple(self.folder.glob("*.qplate")) and W.QApplication.activeModalWidget() is None
        return self.sim.offer

    def idle(self):
        assert self.sim.offer is None
        assert not self.sim.review_offer.isVisible() and not self.sim.dismiss_offer.isVisible()

    def action_search(self, review, dismiss):
        def inspect(palette):
            find(palette, REVIEW, review)
            find(palette, DISMISS, dismiss)
            key(palette.query, Qt.Key_Escape)

        commands(self.window, inspect)

    def stale(self, query, button, feature):
        prior = self.sim.offer
        replacement, errors = [], []

        def replace(_):
            # Submit with the real client after the palette closes and before
            # control returns to its already captured action.
            try:
                assert W.QApplication.activeModalWidget() is None
                click(self.sim.dismiss_offer)
                replacement.append(self.pending(feature=feature, stable_focus=False))
            except Exception as exc:
                errors.append(exc)

        def select_action(palette):
            find(palette, query, button)
            palette.finished.connect(replace)
            key(palette.query, Qt.Key_Return)

        focus(self.window, self.window.commands)
        dialog_flow(lambda: key(self.window.commands, Qt.Key_K, Qt.ControlModifier),
                    (CommandDialog, select_action))
        if errors:
            raise errors[0]
        assert len(replacement) == 1 and replacement[0] is not prior
        assert self.sim.offer is replacement[0], query
        assert self.endpoint.is_fifo() and not tuple(self.folder.glob("*.qplate"))
        assert "proposal changed" in self.window.alert.text().lower(), self.window.alert.text()
        self.action_search(self.sim.review_offer, self.sim.dismiss_offer)

    def open_review(self, check, *, keyboard=False):
        before = snapshot(self.window)

        def inspect(dialog):
            assert not self.endpoint.exists() and self.link.server is None
            self.idle()
            assert snapshot(self.window) == before
            check(dialog)

        if keyboard:
            def select_action(palette):
                find(palette, REVIEW, self.sim.review_offer)
                key(palette.query, Qt.Key_Return)

            focus(self.window, self.window.commands)
            dialog_flow(lambda: key(self.window.commands, Qt.Key_K, Qt.ControlModifier),
                        (CommandDialog, select_action), (PlateDialog, inspect))
        else:
            dialog_flow(lambda: click(self.sim.review_offer), (PlateDialog, inspect))
        assert W.QApplication.activeModalWidget() is None and snapshot(self.window) == before

    def preview(self, dialog, length, *, safe):
        sim = self.sim
        assert dialog.history.cursor == 0 and len(dialog.history.states) == 1
        assert dialog.state is dialog.history.original and dialog.state.body is sim.source
        assert dialog.state.study is sim.study and dialog.timeline.count() == 1
        assert dialog.step_label.text() == "Terminal proposal"
        assert dialog.target == slot_in(dialog.state.study, ORIGINAL)
        assert {face + 1 for face in dialog.choice.hole.faces} == FACES
        assert dialog.amount.value() == float(length) and not dialog.amount.isReadOnly()
        assert dialog.amount.hasFocus() and dialog.amount.lineEdit().selectedText()
        assert dialog.amount.accessibleName() == "Overall length in millimeters"
        assert dialog.canvas.study is sim.study and dialog.canvas.target == dialog.target
        assert dialog.canvas.amount == float(length) and dialog.canvas.allowed == safe
        assert dialog.cancel_button.text() == "Discard preview" and not dialog.job
        assert dialog.mode.text().startswith("Preview") and "change selection" in dialog.mode.toolTip()
        assert dialog.mode.fontMetrics().horizontalAdvance(dialog.mode.text()) <= dialog.mode.contentsRect().width()
        assert "Same slot" not in dialog.hint.text()
        assert dialog.apply_button.isEnabled() == safe
        assert not dialog.compare_button.isEnabled() and not dialog.save_project.isEnabled()
        if safe:
            assert "dashed outline" in dialog.hint.text().lower()
        else:
            assert "overlap" in dialog.message.text().lower(), dialog.message.text()
        click(dialog.canvas.cameras["Plan"])
        capture(dialog, self.views, "preview" if safe else "clearance-refused", self.width)

    def discard(self, dialog, *, safe):
        self.preview(dialog, LENGTH if safe else UNSAFE, safe=safe)
        if safe:
            focus(dialog, dialog.amount)
            key(dialog.amount, Qt.Key_Escape)
        else:
            click(dialog.cancel_button)
        assert not dialog.cancel_button.isVisible() and dialog.history.cursor == 0
        assert dialog.amount.value() == round(ORIGINAL, 6)
        assert not dialog.save_project.isEnabled() and not tuple(self.folder.glob("*.qplate"))
        click(dialog.close_button)

    def rebuild_save(self, dialog, destination):
        self.preview(dialog, LENGTH, safe=True)
        for value in ("10.186292", LENGTH):
            focus(dialog, dialog.amount)
            dialog.amount.selectAll()
            QTest.keyClicks(dialog.amount, value)
            assert dialog.amount.value() == float(value) and dialog.apply_button.isEnabled()
            assert dialog.step_label.text() != "Terminal proposal"
        self.cancel_rebuild(dialog)
        click(dialog.apply_button)
        wait(lambda: dialog.job is None, 60)
        assert dialog.target == verified(dialog) and dialog.dirty()
        assert not destination.exists()
        check_remap(dialog)
        capture(dialog, self.views, "verified", self.width)
        compare(dialog, self.views, "comparison", self.width)
        history = dialog.history
        save(dialog, None)
        assert not destination.exists() and dialog.history is history and dialog.dirty()
        competing = destination.with_name("occupied.qplate")
        competing.write_bytes(history.original.body.raw)
        save(dialog, competing)
        assert digest(competing) == PART and dialog.history is history and dialog.dirty()
        competing.unlink()
        save(dialog, destination)
        assert not dialog.dirty()
        check_archive(destination, history)
        click(dialog.close_button)

    @staticmethod
    def cancel_rebuild(dialog):
        original = dialog.history
        applied, release = Event(), Event()
        apply = plate_history.History.apply

        def hold_result(history, *args, **kwargs):
            result = apply(history, *args, **kwargs)
            applied.set()
            assert release.wait(20), "Cancel rebuild did not release the worker"
            return result

        with patch.object(plate_history.History, "apply", new=hold_result):
            click(dialog.apply_button)
            try:
                wait(applied.is_set, 60)
                assert dialog.job is not None and not dialog.save_project.isEnabled()
                assert dialog.cancel_button.text() == "Cancel rebuild"
                click(dialog.cancel_button)
            finally:
                release.set()
                wait(lambda: dialog.job is None, 60)
        assert dialog.history is original and dialog.history.cursor == 0
        assert "canceled" in dialog.message.text().lower() and dialog.apply_button.isEnabled()

    def exercise(self, destination, alternate):
        window, sim = self.window, self.sim
        click(sim.buttons[1])
        cli("status", ok=False)
        self.consent(allow=False)
        status = self.consent()
        study = status["study"]
        assert study["sources_sha256"]["part"] == PART and study["sources_sha256"]["library"] == LIBRARY
        slot, = (row for row in study["features"] if row["feature_key"] == "slot:0")
        assert (slot["feature"], slot["kind"], slot["status"], slot["row"]) == (SLOT, "Through slot", "full", 5)
        near(slot["length_mm"], ORIGINAL)
        assert slot_in(sim.study, ORIGINAL) == SLOT - 1
        assert cli("seek", "2500", "--revision", self.revision)["step"] == 2500
        click(sim.view.cameras["YZ"])
        assert sim.current() != SLOT - 1 and sim.view.cameras["YZ"].isChecked()
        prior = snapshot(window)
        capture(window, self.views, "cam-before", self.width)
        self.action_search(None, None)
        self.send(revision="0" * 32, ok=False)
        for feature, length in ((1, LENGTH), (22, LENGTH), (0, LENGTH), (SLOT, "0"),
                                (SLOT, "8.686292"), (SLOT, "7"), (SLOT, "100001"),
                                (SLOT, "10.6862921"), (SLOT, "NaN"), (SLOT, "10.686292 save")):
            self.send(length, feature=feature, ok=False)
        assert snapshot(window) == prior
        self.idle()

        self.pending()
        capture(window, self.views, "cam-pending", self.width)
        focus(window, self.link.button)
        key(self.link.button, Qt.Key_Backtab)
        assert sim.dismiss_offer.hasFocus()
        key(sim.dismiss_offer, Qt.Key_Backtab)
        assert sim.review_offer.hasFocus()
        key(sim.review_offer, Qt.Key_Tab)
        assert sim.dismiss_offer.hasFocus()
        self.send(ok=False)
        hole = next(row for row in study["features"] if row["kind"] == "Through hole")
        diameter = str(round(hole["diameter_mm"] + .2, 6))
        cli("propose-hole", str(hole["feature"]), diameter, "--revision", self.revision, ok=False)
        self.action_search(sim.review_offer, sim.dismiss_offer)
        sim.review_offer.setEnabled(False)
        sim.dismiss_offer.hide()
        try:
            self.action_search(None, None)
        finally:
            sim.review_offer.setEnabled(True)
            sim.dismiss_offer.show()
        click(sim.dismiss_offer)
        self.idle()
        assert self.link.button.hasFocus()
        assert snapshot(window) == prior and self.endpoint.is_fifo()
        self.action_search(None, None)

        another = next(row["feature"] for row in study["features"]
                       if row["kind"] == "Through slot" and row["feature"] != SLOT
                       and row["length_mm"] + 1e-5 < float(LENGTH))
        for query, button, replacement in ((REVIEW, sim.review_offer, another),
                                           (DISMISS, sim.dismiss_offer, SLOT)):
            self.pending()
            self.stale(query, button, replacement)
            assert snapshot(window) == prior
            click(sim.dismiss_offer)

        click(window.inspector_button)
        assert not sim.panel.isVisible()
        self.pending()
        self.action_search(sim.review_offer, sim.dismiss_offer)

        def dismiss(palette):
            find(palette, DISMISS, sim.dismiss_offer)
            key(palette.query, Qt.Key_Return)

        commands(window, dismiss)
        self.idle()
        self.pending()
        focus(window, sim.slider)
        key(sim.slider, Qt.Key_Escape)
        assert sim.active and self.endpoint.is_fifo()
        self.idle()
        self.pending()
        click(self.link.button)
        self.idle()
        assert not self.endpoint.exists()
        old_revision = self.revision
        self.consent()
        assert self.revision != old_revision
        self.send(revision=old_revision, ok=False)
        self.pending()
        self.link.deadline = 0
        wait(lambda: self.link.server is None)
        self.idle()
        self.action_search(None, None)

        self.consent()
        self.pending()
        self.open_review(lambda dialog: self.discard(dialog, safe=True))
        self.consent()
        self.pending(UNSAFE)
        self.open_review(lambda dialog: self.discard(dialog, safe=False), keyboard=True)
        self.consent()
        self.pending()
        self.open_review(lambda dialog: self.rebuild_save(dialog, destination), keyboard=True)
        cli("status", ok=False)
        saved = destination.read_bytes()
        self.consent()
        assert self.send()["proposal"]["status"] == "pending_user_review"
        if self.width == 1024:
            sim.leave()
            assert not sim.active
        else:
            assert sim.connect_file(alternate)
            assert sim.active and sim.library.sha256 != LIBRARY
        self.idle()
        assert self.link.server is None and not self.endpoint.exists()
        self.send(ok=False)
        assert destination.read_bytes() == saved


def check_remap(dialog):
    assert dialog.target == 10 and dialog.amount.value() == float(LENGTH)
    assert "Opening 10 → 11" in dialog.hint.text() and "Same slot" in dialog.hint.text()
    assert "Verified" in dialog.message.text() and "Compare edits" in dialog.message.text()
    assert not dialog.apply_button.isEnabled() and dialog.compare_button.isEnabled()


def check_archive(archive, history=None):
    header_bytes, original = archive.read_bytes().split(b"\n", 1)
    header = json.loads(header_bytes)
    assert set(header) == {"schema", "rebuild", "source", "original", "library",
                           "cursor", "steps", "header_sha256"}
    assert header["schema"] == "qcam.plate/3" and header["cursor"] == 1
    assert header["library"] == LIBRARY and header["original"]["source"] == PART
    assert header["source"]["size"] == len(original)
    edit, = header["steps"]
    assert set(edit) == {"kind", "target", "value", "result"}
    assert edit["kind"] == "slot" and edit["value"] == float(LENGTH)
    # STEP import preserves sub-picometre residuals. Compare with nominal
    # dimensions here and separately check the exact imported frame on save.
    target = edit["target"]
    near(target["width_mm"], 4., 1e-10)
    near(target["depth_mm"], 2.5, 1e-10)
    assert dist(target["midpoint_mm"], MIDPOINT) < 1e-10
    assert dist(target["axis"], (1., 0., 0.)) < 1e-10
    assert dist(target["direction"], (0., 0., 1.)) < 1e-10
    assert len(edit["result"]["geometry"]) == 64 and edit["result"]["openings"] == 21
    if history is not None:
        frame = history.current.change.target
        assert target == dict(midpoint_mm=list(frame.midpoint_mm), axis=list(frame.axis),
                              direction=list(frame.direction), width_mm=frame.width_mm, depth_mm=frame.depth_mm)
        assert original == history.original.body.raw
        assert edit["result"]["source"] == history.current.body.key[5:]
        assert edit["result"]["geometry"] == history.current.study.geometry
    return original


def choose(window, path):
    control = window.home_open if window.home.isVisible() else window.open_button
    with patch.object(W.QFileDialog, "getOpenFileName", return_value=(str(path) if path else "", "")) as picker:
        click(control)
    assert picker.call_count == 1 and "*.qplate" in picker.call_args.args[3]


def cold(window, archive, library, alternate, views, width):
    before = archive.read_bytes()
    original = check_archive(archive)
    assert not window.doc and not window.simulation.library
    assert window.open_path(library) and window.home.isVisible()
    choose(window, None)
    assert not window.job and not window.doc and window.home.isVisible()
    choose(window, archive)
    wait(lambda: not window.job, 80)
    dialog = W.QApplication.activeModalWidget()
    assert isinstance(dialog, PlateDialog), window.alert.text()
    wait(dialog.isActiveWindow)
    try:
        revised = verified(dialog)
        assert dialog.timeline.currentRow() == 1 and not dialog.dirty()
        assert dialog.history.original.body.raw == original
        assert dialog.sim.source is window.doc.primary is dialog.history.original.body
        assert "restored step 1 of 1" in dialog.status.accessibleName().lower()
        check_remap(dialog)
        capture(dialog, views, "cold-reopen", width)
        click(dialog.undo)
        assert dialog.history.cursor == 0 and dialog.state is dialog.history.original
        assert dialog.redo.isEnabled() and dialog.dirty()
        select(dialog, slot_in(dialog.state.study, ORIGINAL))
        assert dialog.amount.value() == round(ORIGINAL, 6)
        assert "Same slot" not in dialog.hint.text() and "Verified" not in dialog.message.text()
        click(dialog.redo)
        check_remap(dialog)
        assert dialog.history.cursor == 1 and not dialog.dirty()
        select(dialog, revised)
        assert dialog.amount.value() == float(LENGTH) and dialog.amount.isEnabled()
        compare(dialog, views, "cold-comparison", width)
        assert archive.read_bytes() == before
    finally:
        with patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Discard):
            click(dialog.close_button)
    sim = window.simulation
    assert sim.active and sim.library.sha256 == LIBRARY
    assert window.open_path(alternate)
    wait(lambda: not window.job and sim.active, 55)
    assert sim.library.sha256 == FILES[alternate.name][0]
    prior = snapshot(window)
    choose(window, archive)
    wait(lambda: not window.job, 60)
    assert W.QApplication.activeModalWidget() is None
    assert "same fusion library" in window.alert.text().lower(), window.alert.text()
    assert snapshot(window) == prior and archive.read_bytes() == before
    print(f"PASS cold live slot {width}", flush=True)


def run_window(app, width, operation):
    with TemporaryDirectory(prefix="qls-", dir="/tmp") as home:
        env = {name: home for name in ("HOME", "XDG_DATA_HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME")}
        with patch.dict(os.environ, env):
            shelf = DraftShelf(Path(home).resolve() / "Drafts")
            reader = Path(os.environ["QCAM_READER_PYTHON"]).absolute()
            window = MainWindow(reader_python=reader, recovery=shelf.new())
            try:
                place(window, width)
                operation(window)
            finally:
                window.simulation.link.stop()
                with patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Discard):
                    window.close()
                app.processEvents()


def main():
    if not __debug__ or os.environ.get("QT_QPA_PLATFORM") != "offscreen":
        raise SystemExit("Use the offscreen quiet runner with assertions enabled.")
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("plate", type=Path)
    parser.add_argument("libraries", type=Path)
    parser.add_argument("--views", type=Path)
    parser.add_argument("--cold", type=int, choices=WIDTHS, help=argparse.SUPPRESS)
    args = parser.parse_args()
    plate = args.plate.resolve(strict=True)
    library = args.libraries.resolve(strict=True) / "Carbide3D.json"
    alternate = library.with_name("Copenhagen.tools")
    views = args.views.resolve() if args.views else None
    assert views is None or not views.is_relative_to(ROOT)
    for path, expected in ((library, LIBRARY), (alternate, FILES[alternate.name][0])):
        assert digest(path) == expected, path.name

    with TemporaryDirectory(prefix="qls-qt-", dir="/tmp") as profile:
        env = {name: profile for name in ("HOME", "XDG_DATA_HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME")}
        with patch.dict(os.environ, env):
            app = W.QApplication([])
            if args.cold:
                run_window(app, args.cold, lambda window: cold(window, plate, library, alternate, views, args.cold))
                return
            assert digest(plate) == PART
            if views:
                views.mkdir(mode=0o700)
            for width in WIDTHS:
                with TemporaryDirectory(prefix="qls-work-") as temp:
                    folder = Path(temp).resolve()
                    source = folder / plate.name
                    source.write_bytes(plate.read_bytes())
                    archive = folder / "Live slot.qplate"

                    def review(window):
                        assert window.open_path(library) and window.open_path(source, preview=True)
                        wait(lambda: not window.job, 55)
                        sim = window.simulation
                        assert sim.active and sim.stock.available and not sim.timer.isActive()
                        Session(window, width, views, folder).exercise(archive, alternate)

                    run_window(app, width, review)
                    assert digest(source) == digest(plate) == PART and digest(library) == LIBRARY
                    assert check_archive(archive) == source.read_bytes()
                    source.unlink()
                    payload = archive.read_bytes()
                    cmd = [sys.executable, "-IB", str(Path(__file__).resolve()), str(archive),
                           str(library.parent), "--cold", str(width)]
                    if views:
                        cmd.extend(("--views", str(views)))
                    result = subprocess.run(cmd, cwd=folder, capture_output=True, text=True, timeout=150)
                    assert result.returncode == 0, result.stdout + result.stderr
                    assert f"PASS cold live slot {width}" in result.stdout.splitlines()
                    assert archive.read_bytes() == payload and not source.exists()
                    print(f"PASS offscreen live slot {width}", flush=True)
            assert digest(alternate) == FILES[alternate.name][0]


if __name__ == "__main__":
    main()

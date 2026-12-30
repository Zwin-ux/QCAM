"""Exercise the signed example packs through native input, in a private home."""

import json
import math
from unittest.mock import patch
from PySide6 import QtCore as C, QtWidgets as W
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from studio import assembly_data as data


def verify_fit(ui, page, press, wait, capture, work):
    view = page.view
    comp = page.variant
    ui.focus_prompt()
    ui.chat.prefill("Make it 10 mm thick.")
    QTest.keyClick(ui.chat.prompt, Qt.Key_Return)
    wait(lambda: ui._pending is None and ui.canvas.ready)
    n = ui.index + 1
    revision = ui.revisions[ui.index]
    assert revision["spec"]["thickness"] == 10
    assert revision["spec"]["bolt_count"] == 12
    press(ui.in_context)
    wait(lambda: comp.task is None and view.ready, 145)
    assert comp.active and comp.report, comp.message.text()
    assert len(comp.peers) == 1
    assert comp.peers[0]["name"] == "Keyed bearing seat"
    assert abs(comp.peers[0]["replacement_mm3"] - 2 * math.pi * (37**2 - 30**2)) < 1e-5
    assert comp.peers[0]["original_mm3"] == 0
    assert "2,946.814" in comp.change.text() and "1 overlap" in comp.message.text()
    assert "8 → 10 mm" in comp.message.text()
    assert comp.volume_only.isEnabled() and comp.restore.isVisible()
    capture(ui, "fit-conflict")
    if not ui.isActiveWindow():
        assert W.QApplication.activeModalWidget() is None
        print(
            ui.width(),
            "Restoring offscreen owner after modal pin checks before overlap keyboard test",
            flush=True,
        )
        ui.activateWindow()
        wait(ui.isActiveWindow)
    comp.details.setFocus()
    assert comp.details.hasFocus()
    QTest.keyClick(comp.details, Qt.Key_Space)
    wait(comp.pair.hasFocus)
    QTest.keyClick(comp.pair, Qt.Key_Space)
    wait(lambda: view.ready)
    assert view.camera.peer == 2 and not view.camera.witness and not page.explode.isEnabled()
    assert view.camera.spread == 0 and comp.pair.isChecked()
    QTest.keyClick(view, Qt.Key_E)
    assert page.motion.state() == C.QAbstractAnimation.Stopped
    capture(ui, "fit-pair")
    pose = (view.camera.az, view.camera.el, view.camera.zoom, view.camera.pan)
    image = view.image.copy()
    press(comp.volume_only)
    wait(lambda: view.ready)
    assert view.camera.witness and image != view.image and page.count.text() == "Shared volume"
    capture(ui, "fit-solid")
    press(comp.base)
    wait(lambda: view.ready)
    assert not view.camera.witness and view.camera.peer == 2 and not comp.volume_only.isEnabled()
    assert "No overlap" in comp.message.text()
    assert (view.camera.az, view.camera.el, view.camera.zoom, view.camera.pan) == pose
    capture(ui, "fit-pair-before")
    press(comp.edited)
    wait(lambda: view.ready)
    assert view.image == image, "Revision comparison lost its framing"
    press(comp.volume_only)
    wait(lambda: view.ready)
    QTest.keyClick(view, Qt.Key_Escape)
    wait(lambda: view.ready)
    assert not view.camera.peer and not view.camera.witness and page.explode.isEnabled()
    assert not comp.pair.isChecked() and not comp.volume_only.isChecked()
    assert comp.active and comp.displayed == comp.path
    path = work / "overlap.json"
    with patch.object(W.QFileDialog, "getSaveFileName", return_value=(str(path), "")):
        press(comp.save)
        raw = path.read_bytes()
        report = json.loads(raw)
        assert report["step_sha256"] == revision["sha256"]["model.step"]
        assert report["assembly_mesh_sha256"] == view.meta["sha256"]
        assert report["revision"] == n and report["study"] == comp.report
        assert b"/Users/" not in raw and b"/tmp/" not in raw
        press(comp.save)
        assert raw == path.read_bytes() and "new file" in comp.feedback.text()
    press(comp.restore)
    wait(lambda: ui.chat.isVisible() and ui.chat.prompt.hasFocus())
    assert ui.chat.prompt.toPlainText() == "Set thickness to 8 mm." and ui._pending is None
    assert ui.index + 1 == n
    QTest.keyClick(ui.chat.prompt, Qt.Key_Return)
    wait(lambda: ui._pending is None and ui.canvas.ready)
    assert ui.index == n and ui.revisions[n]["spec"] == ui.revisions[0]["spec"]
    press(ui.in_context)
    wait(lambda: comp.task is None and view.ready, 145)
    assert comp.active and not comp.peers and "No overlap" in comp.badge.text(), comp.message.text()
    assert not comp.restore.isVisible() and not comp.pair.isVisible()
    capture(ui, "fit-resolved")
    press(page.back)
    ui.show_revision(1)
    wait(lambda: ui.canvas.ready)


def verify_pin(ui, press, wait, capture, folder):
    review = ui.reviewer
    assert review.n == 2 and review.base == 1 and not review.pins
    original = review.package()
    chat = folder / "selected.qcamchat"
    path = folder / "selected.zip"
    done = []

    def interact(number, replace, confirm=True):
        dialog = W.QApplication.activeModalWidget()
        assert dialog
        try:
            assert dialog.width() <= ui.width() and dialog.height() <= ui.height()
            if replace:
                assert dialog.pin.text() == replace and dialog.attach.text() == "Remove from ZIP"
            else:
                assert not dialog.pin.text() and not dialog.attach.isEnabled()
            if number:
                dialog.pin.clear()
                QTest.keyClicks(dialog.pin, number)
                assert dialog.attach.isEnabled()
                if not replace:
                    assert "+0.2 mm" in dialog.result.text()
                    capture(dialog, f"{ui.width()}-pin-map")
            done.append(True)
            if confirm:
                dialog.attach.setFocus()
                QTest.keyClick(dialog.attach, Qt.Key_Space)
            else:
                QTest.keyClick(dialog.pin, Qt.Key_Escape)
        finally:
            if dialog.isVisible():
                dialog.reject()

    C.QTimer.singleShot(90, lambda: interact("5.8", None))
    press(ui.chat.inspect)
    wait(lambda: ui.canvas.ready)
    assert done and ui.unsaved_note and review.attached_pin() == 5.8 and review.pin_badge
    assert review.pin_badge.text().startswith("+0.2 mm")
    attached = review.package()
    assert attached != original
    with patch.object(W.QFileDialog, "getSaveFileName", return_value=(str(path), "")):
        press(review.save_zip)
    assert path.read_bytes() == attached
    with patch.object(W.QFileDialog, "getOpenFileName", return_value=(str(path), "")):
        press(review.inspect_zip)
    assert "All files match" in review.zip_result.text()
    capture(ui, "pin-in-zip")
    with patch.object(W.QFileDialog, "getSaveFileName", return_value=(str(chat), "")):
        ui.save_session()
    assert chat.is_file() and not ui.unsaved_note
    ui.reset_workspace()
    assert not review.pins
    ui.load_session(chat.read_bytes())
    wait(lambda: ui.opening is None and ui.canvas.ready, 90)
    assert review.attached_pin() == 5.8 and review.package() == attached and not ui.unsaved_note
    assert ui.chat.provider == "local" and ui.chat.impact.isVisible()
    press(ui.review)
    C.QTimer.singleShot(90, lambda: interact("6.1", "5.8", False))
    press(review.edit_pin)
    assert not ui.unsaved_note and review.package() == attached
    C.QTimer.singleShot(90, lambda: interact("6.1", "5.8"))
    press(review.edit_pin)
    assert "interference" in review.pin_badge.text() and review.package() != attached
    with patch.object(W.QFileDialog, "getOpenFileName", return_value=(str(path), "")):
        press(review.inspect_zip)
    assert "pin check differs" in review.zip_result.text() and review.zip_result.property("role") == "warning"
    C.QTimer.singleShot(90, lambda: interact(None, "6.1"))
    press(review.edit_pin)
    assert not review.pins and review.package() == original and len(done) == 4
    with patch.object(W.QFileDialog, "getSaveFileName", return_value=(str(folder / "plain.qcamchat"), "")):
        ui.save_session()
    assert not ui.unsaved_note
    press(ui.talk)
    print(ui.width(), "Pin attachment, saved chat, stale comparison, Escape and removal passed", flush=True)


def run(ui, press, wait, capture, drag, command, work):
    landing = ui.gallery
    assert landing and landing.isVisible() and ui.index == -1
    assert list(landing.tiles) == ["inspection", "robot", "field", "orbital"]
    size = ui.rect().size()
    capture(ui, "assemblies")
    ui.chat.prefill("Draft must survive browsing")
    tile = landing.tiles["inspection"]
    ui.notify_status("Saved the conversation.")
    status = ui.statusBar()
    assert status.isVisible() and status.currentMessage()
    tile.setFocus()
    QTest.keyClick(tile, Qt.Key_Space)
    wait(lambda: ui.project_page and ui.project_page.view.ready)
    page = ui.project_page
    view = page.view
    assert page.isVisible() and page.key == "inspection" and ui.rect().size() == size
    assert not status.isVisible() and not status.currentMessage()
    assert view.image and not view.problem and not ui._pending
    capture(ui, "drone")
    assert page.rebuild.isVisible()
    press(page.rebuild)
    assert page.live
    wait(lambda: view.count > 0 or not page.live, 130)
    assert page.live and not view.problem, page.status.text()
    press(page.rebuild)
    wait(lambda: view.ready)
    assert not page.live and view.worker is None and view.count == len(view.meta["bodies"])
    before = view.camera.az
    drag(view, Qt.LeftButton, C.QPoint(82, -16))
    assert before != view.camera.az
    QTest.keyClick(view, Qt.Key_Home)
    wait(lambda: view.ready)
    assert before == view.camera.az
    press(page.explode)
    wait(lambda: page.spread.value() == 100 and view.ready)
    assert view.camera.spread == 1
    capture(ui, "drone-exploded")
    # Resolve an actual visible component, without guessing at a screen coordinate.
    w, h = view.image.width(), view.image.height()
    chosen = None
    for y in range(h // 4, 3 * h // 4, 4):
        for x in range(w // 4, 3 * w // 4, 4):
            g = view.ids[y * w + x]
            if g and all(view.ids[y * w + x + dx + dy * w] == g for dx in (-3, 0, 3) for dy in (-3, 0, 3)):
                chosen = (g, C.QPoint(round(x * view.width() / w), round(y * view.height() / h)))
                break
        if chosen:
            break
    assert chosen
    QTest.mouseClick(view, Qt.LeftButton, Qt.NoModifier, chosen[1])
    wait(lambda: view.ready)
    assert view.camera.selected == chosen[0]
    press(page.solo)
    wait(lambda: view.ready)
    assert set(view.ids) == {0, chosen[0]}
    press(page.only)
    wait(lambda: view.ready)
    assert view.camera.focus_part and not page.explode.isEnabled()
    with patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Cancel):
        press(page.edit)
    assert page.isVisible() and not ui._pending
    press(page.back)
    assert ui.chat.prompt.toPlainText() == "Draft must survive browsing" and not ui.revisions
    assert view.proc is None and all(w.isEnabled() for w in ui.shortcuts)
    ui.chat.prompt.clear()
    for key in ("field", "orbital", "inspection", "robot"):
        press(landing.tiles[key])
        wait(lambda: view.ready)
        meta = view.meta
        assert page.key == key and not view.problem and ui.rect().size() == size
        assert view.camera.spread == 0 and page.explode.isEnabled() and not page.only.isChecked()
        capture(ui, key)
        if key == "robot":
            press(page.tabs["field"])
            wait(lambda: view.ready)
            press(page.tabs["robot"])
            wait(lambda: view.ready)
            counts = []
            view.frame.connect(counts.append)
            press(page.rebuild)
            wait(lambda: not page.live and view.ready, 90)
            assert "matches" in page.status.text(), page.status.text()
            assert view.proof == view.expected and view.finished
            assert counts == sorted(counts) and counts[-1] == len(meta["bodies"]) and len(set(counts)) >= 3
            capture(ui, "robot-regenerated")
            press(page.explode)
            wait(lambda: page.spread.value() == 100 and view.ready)
            capture(ui, "robot-exploded")
        press(page.only)
        wait(lambda: view.ready)
        assert view.camera.focus_part and len(set(view.ids)) == 2
        assert view.camera.selected == meta["bodies"][meta["editable"]["id"]]["group"] + 1
        capture(ui, key + "-component")
        press(page.edit)
        wait(lambda: ui._pending is None and ui.canvas.ready)
        assert (
            ui.index == 0 and ui.revisions[0]["spec"] == meta["editable"]["spec"] and ui.revisions[0]["step"]
        )
        assert ui.chat.provider == "local" and len(ui.turns) == 1 and ui.turns[0]["provider"] == "local"
        assert data.component_request(ui.revisions[0]["spec"]) == ui.turns[0]["request"]
        capture(ui, key + "-chat")
        assert ui.in_context.isVisible() and ui.in_context.isEnabled()
        if key == "robot":
            ui.chat.prefill("Use 8 holes.")
            QTest.keyClick(ui.chat.prompt, Qt.Key_Return)
            wait(lambda: ui._pending is None and ui.canvas.ready)
            assert ui.index == 1 and ui.chat.overlap.text() == "4 of 12 mounting centers match Rev 01"
            press(ui.chat.picker.trigger)
            assert not ui.chat.impact.isVisible()
            capture(ui, "picker-impact")
            QTest.keyClick(ui.chat.providers["local"], Qt.Key_Escape)
            assert ui.chat.impact.isVisible()
            press(ui.chat.picker.trigger)
            ui.show_revision(1)
            assert not ui.chat.picker.isVisible() and not ui.chat.impact.isVisible()
            ui.show_revision(2)
            wait(lambda: ui.canvas.ready)
            verify_pin(ui, press, wait, capture, work)
            ui.notify_status("Saved the conversation.")
            assert status.isVisible() and status.currentMessage()
            press(ui.in_context)
            assert not status.isVisible() and not status.currentMessage()
            comp = page.variant
            wait(lambda: comp.task is None and view.ready, 145)
            assert comp.active and comp.edited.isChecked(), comp.message.text()
            assert ui.rect().size() == size and view.camera.spread == 0
            capture(ui, "robot-preview")
            changed = view.image.copy()
            viewport = view.size()
            name = comp.path
            assert name.exists()
            press(comp.base)
            wait(lambda: view.ready)
            assert not comp.active and comp.base.isChecked() and view.image != changed
            capture(ui, "robot-original")
            press(comp.edited)
            wait(lambda: view.ready)
            assert comp.active and comp.edited.isChecked() and comp.displayed == name, comp.message.text()
            assert view.size() == viewport and view.image.size() == changed.size(), (
                viewport,
                view.size(),
                changed.size(),
                view.image.size(),
                status.isVisible(),
            )
            assert view.image == changed, "Restored revision differs at the same viewport size"
            press(page.only)
            wait(lambda: view.ready)
            assert view.camera.focus_part
            press(comp.base)
            wait(lambda: view.ready)
            assert view.camera.focus_part and not comp.active
            field = ui.output / ui.revisions[1]["folder"] / "parameters.json"
            keep = field.read_bytes()
            try:
                field.write_bytes(b"{}")
                press(comp.edited)
                assert not comp.active and not comp.edited.isEnabled() and "verify" in comp.message.text()
            finally:
                field.write_bytes(keep)
            press(page.edit)
            assert not name.exists() and ui.index == 1 and ui.chat.isVisible()
            ui.show_revision(1)
            wait(lambda: ui.canvas.ready)
            assert not ui.chat.impact.isVisible()
            verify_fit(ui, page, press, wait, capture, work)
        elif key == "field" and ui.width() == 1024:
            ui.chat.prefill("Set length=172 units=mm")
            QTest.keyClick(ui.chat.prompt, Qt.Key_Return)
            wait(lambda: ui._pending is None and ui.canvas.ready)
            assert ui.index == 1
            press(ui.in_context)
            comp = page.variant
            wait(lambda: comp.task is None and view.ready, 145)
            assert comp.active and comp.report and comp.edited.isEnabled(), comp.message.text()
            assert comp.report["replacement"]["spec"]["length"] == 172
            assert len(comp.report["neighbors"]) == 148
            capture(ui, "fit-field")
            assert len(comp.peers) == 2 and len(comp.witnesses) == 2
            press(comp.volume_only)
            wait(lambda: view.ready)
            first = view.image.copy()
            assert view.camera.witness
            comp.item.setCurrentIndex(1)
            wait(lambda: view.ready)
            assert view.camera.peer == comp.peers[1]["solid_number"] and not view.camera.witness
            press(comp.volume_only)
            wait(lambda: view.ready)
            assert view.camera.witness and view.image != first
            capture(ui, "fit-second-volume")
            QTest.keyClick(view, Qt.Key_Escape)
            wait(lambda: view.ready)
            assert not view.camera.peer
            press(page.back)
            ui.show_revision(1)
            wait(lambda: ui.canvas.ready)
        assert ("Explore assemblies", ui.browse_action) in ui.action_list()
        assert all(action.isEnabled() for action in ui.shortcuts)
        if not ui.isActiveWindow():
            assert W.QApplication.activeModalWidget() is None
            print(ui.width(), key, "Restoring offscreen owner after modal pin checks", flush=True)
            ui.activateWindow()
            wait(ui.isActiveWindow)
        command(ui, "explore assemblies", ["Explore assemblies"], invoke=True)
        wait(lambda: view.ready)
        QTest.keyClick(view, Qt.Key_Escape)
        wait(lambda: ui.chat.isVisible())
        assert view.proc is None and not ui._pending and ui.index == 0
        ui.reset_workspace()
        wait(lambda: landing.isVisible())
    print(
        ui.width(),
        "All components opened in local chat. Rebuild, cancellation, draft, isolation, orbit, picking, explode, keyboard passed",
        flush=True,
    )

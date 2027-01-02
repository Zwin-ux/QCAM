"""Exercise the real manual comparison workspace under design_ui's isolated Qt lock."""

from hashlib import sha256
import json
from zipfile import ZipFile
from pathlib import Path
from unittest.mock import patch

from PySide6 import QtCore as C, QtWidgets as W
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

import design_plan
from studio import design_pair
from test_design_changes import blank, carrier, circle, plan, slot, stacked_carrier


def _open(path):
    return patch.object(W.QFileDialog, "getOpenFileName", return_value=(str(path), ""))


def _save(path):
    return patch.object(W.QFileDialog, "getSaveFileName", return_value=(str(path), ""))


def _pose(canvas):
    camera = canvas.camera
    return camera.az, camera.el, camera.pan, camera.zoom


def _check(widget):
    assert widget.isVisible() and widget.visibleRegion().boundingRect() == widget.rect(), (
        widget.accessibleName(),
        widget.rect(),
        widget.visibleRegion().boundingRect(),
    )


def _dialog(check):
    # Run assertions inside a native dialog and propagate any failure after it closes.
    answered = []

    def review():
        dialog = W.QApplication.activeModalWidget()
        try:
            assert dialog is not None
            check(dialog)
            answered.append(True)
        except Exception as exc:
            answered.append(exc)
        finally:
            if dialog and dialog.isVisible():
                QTest.keyClick(dialog, Qt.Key_Escape)

    def verified():
        assert answered
        if answered[0] is not True:
            raise answered[0]

    C.QTimer.singleShot(80, review)
    return verified


def retain_exports(folder, destination):
    """Retain only checked, synthetic exports made through the comparison UI."""

    def copy_pair(where, out, name, *, depth=None):
        raw = (where / (name + ".qcompare")).read_bytes()
        pair = design_pair.loads(raw)
        assert str(folder).encode() not in raw and pair.before.step != pair.after.step
        catalog = {}
        for key, side, length in (("before", "A", 36), ("after", "B", 44)):
            snapshot = getattr(pair, key)
            features = snapshot.design()["features"]
            if depth is None:
                assert features[1]["length"] == length
            else:
                assert features[1]["z"] + features[1]["depth"] == 23
                pocket = features[3]
                assert pocket["op"] == "pocket" and pocket["diameter"] == 50
                assert (pocket["z"], pocket["depth"]) == ((22, 5) if side == "A" else (23, depth))
            data = (where / "live-" / (key + ".step")).read_bytes()
            assert sha256(data).hexdigest() == snapshot.step
            if depth is None and key == "before":
                assert (folder / "saved-" / "before.step").read_bytes() == data
            catalog[side] = data
        out.mkdir(mode=0o700)
        with (out / (name + ".qcompare")).open("xb") as stream:
            stream.write(raw)
        for side, data in catalog.items():
            parent = out / side
            parent.mkdir(mode=0o700)
            # Same filename in different folders. The comparison records the roles.
            with (parent / (name + ".step")).open("xb") as stream:
                stream.write(data)
            label = "comparison" if depth is None else where.name
            print("Verified", label, "STEP", side, sha256(data).hexdigest(), flush=True)
        return pair

    copy_pair(folder, destination, "Plate")
    seat = [
        copy_pair(folder / key, destination / key, "Bearing", depth=depth)
        for key, depth in (("keep-depth", 5), ("keep-floor", 6))
    ]
    assert seat[0].before.step == seat[1].before.step and seat[0].after.step != seat[1].after.step


def step_exports(review, folder, wait, press, capture, after_dialog, *, checks=True):
    """Exercise byte-exact, read-only export with the actual checked comparison."""

    def controls():
        return [widget for _, widget in review.action_list()]

    action = review.step_export
    owner, active, report = review.request, review.page.receipt, review.report
    pose, shown = _pose(review.canvas), review.current
    wide = review.host.width() == 1440

    def select(key):
        if review.current != key:
            press(review.views[key])
        wait(lambda: review.canvas.ready)
        assert review.current == key and _pose(review.canvas) == pose
        mark = {"before": "A", "after": "B"}.get(key)
        label = f"Export STEP ({mark})…" if mark else "Export STEP…"
        assert action.text() == action.accessibleName() == label

    def inspect(dialog, key, *, accept, record):
        assert isinstance(dialog, W.QMessageBox) and dialog.objectName() == "comparisonStepConfirmation"
        side = "A Baseline" if key == "before" else "B Revision"
        digest = report[key]["step"]
        assert side in dialog.text()
        if checks:
            length = 36 if key == "before" else 44
            assert f"Slot length {length} mm · Step 02" in dialog.text(), dialog.text()
        assert "mm³" in dialog.informativeText()
        assert dialog.width() <= review.window().width() and dialog.height() <= review.window().height()
        assert getattr(owner, key).name in dialog.informativeText()
        assert digest in dialog.informativeText()
        assert dialog.defaultButton() is dialog.button(W.QMessageBox.Cancel)
        if record:
            # The modal can be the same size in both owner windows.
            capture(dialog, f"comparison-step-confirmation-{key}-{review.window().width()}")
        if accept:
            choose = next(b for b in dialog.buttons() if b.text() == "Choose location…")
            QTest.mouseClick(choose, Qt.LeftButton)

    def invoke(key, *, accept=True, via_commands=False, record=False):
        confirmations = []

        def next_dialog():
            confirmations.append(_dialog(lambda dialog: inspect(dialog, key, accept=accept, record=record)))

        if via_commands:

            def command(dialog):
                field = dialog.findChild(W.QLineEdit)
                assert field and field.hasFocus()
                QTest.keyClicks(field, "export step")
                rows = dialog.findChild(W.QListWidget)
                assert rows.count() == 1 and rows.item(0).text() == action.accessibleName()
                next_dialog()
                QTest.keyClick(field, Qt.Key_Return)

            command_check = _dialog(command)
            press(review.search)
            command_check()
        else:
            next_dialog()
            press(action)
        assert len(confirmations) == 1
        confirmations[0]()
        after_dialog("Comparison STEP export")

    select("removed")
    _check(action)
    assert not action.isEnabled() and action not in controls()
    assert "Select A Baseline or B Revision" in action.toolTip()
    with patch.object(W.QFileDialog, "getSaveFileName") as picker:
        review.export_step()
        picker.assert_not_called()

    if checks:
        for key, side in (("before", "A"), ("after", "B")):
            review.views[key].setChecked(True)
            wait(lambda: review.canvas.ready)
            assert review.current == key and _pose(review.canvas) == pose
            assert [k for k, button in review.views.items() if button.isChecked()] == [key]
            assert action.text() == f"Export STEP ({side})…"
            assert review.bundle.text() == f"Save design {side} with receipt…"

    for key in ("before",) if review.saved else design_pair.SIDES:
        select(key)
        assert action.isEnabled() and action in controls()
        target = folder / ("saved-" if review.saved else "live-") / key
        target.parent.mkdir(exist_ok=True)
        with _save(target) as picker:
            invoke(
                key,
                via_commands=checks and wide and key == "before" and not review.saved,
                record=checks and not review.saved,
            )
        picker.assert_called_once()
        digest = report[key]["step"]
        assert digest[:12] in picker.call_args.args[2]
        exported = target.with_suffix(".step")
        source = Path(review.asset.name) / key / "model.step"
        assert exported.read_bytes() == source.read_bytes()
        assert sha256(exported.read_bytes()).hexdigest() == digest
        assert digest != report["after" if key == "before" else "before"]["step"]
        if checks:
            archive = target.with_suffix(".zip")
            expected = getattr(owner, key).plan
            assert review.bundle.isEnabled() and review.bundle in controls()
            with patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Cancel):
                with _save(archive) as declined:
                    review.bundle.click()
                declined.assert_not_called()
            with patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Yes):
                with _save(archive) as destination:
                    review.bundle.click()
                destination.assert_called_once()
                frozen = archive.read_bytes()
                with ZipFile(archive) as files:
                    receipt = json.loads(files.read("receipt.json"))
                    assert len(files.namelist()) == 2
                    assert receipt["side"] == ("A" if key == "before" else "B")
                    assert receipt["role"] == key and receipt["units"] == "mm"
                    assert receipt["design_sha256"] == sha256(expected).hexdigest()
                    assert files.read(receipt["file"]) == expected
                with _save(archive):
                    review.bundle.click()
                assert archive.read_bytes() == frozen and "Couldn’t save" in review.note.text()
                blocked = target.with_suffix(".stale.zip")

                def switch(*args, **kwargs):
                    review.current = "after" if key == "before" else "before"
                    return str(blocked), ""

                try:
                    with patch.object(W.QFileDialog, "getSaveFileName", side_effect=switch):
                        review.bundle.click()
                finally:
                    review.current = key
                assert not blocked.exists() and "Couldn’t save" in review.note.text()
                print(f"Selected {key} .qdesign and receipt match {sha256(expected).hexdigest()}")

        if checks and not review.saved and key == "before":
            with _save(exported) as again:
                invoke(key)
            again.assert_called_once()
            assert sha256(exported.read_bytes()).hexdigest() == digest
            assert "Couldn’t export" in review.note.text()

    if checks and not review.saved:
        select("before")
        with patch.object(W.QFileDialog, "getSaveFileName") as picker:
            invoke("before", accept=False)
            picker.assert_not_called()

        with patch.object(W.QFileDialog, "getSaveFileName", return_value=("", "")) as picker:
            invoke("before")
        picker.assert_called_once()

        blocked = folder / "unverified-comparison.step"
        source = Path(review.asset.name) / "before" / "model.step"
        checked = source.read_bytes()

        def tamper(*_args, **_kwargs):
            source.write_bytes(checked + b"changed")
            return str(blocked), ""

        try:
            with patch.object(W.QFileDialog, "getSaveFileName", side_effect=tamper) as picker:
                invoke("before")
            picker.assert_called_once()
            assert not blocked.exists() and "Couldn’t export" in review.note.text()
        finally:
            source.write_bytes(checked)

        def switch(*_args, **_kwargs):
            review.show_view("after")
            return str(blocked), ""

        with patch.object(W.QFileDialog, "getSaveFileName", side_effect=switch) as picker:
            invoke("before")
        picker.assert_called_once()
        assert not blocked.exists() and "Couldn’t export" in review.note.text()

        if not wide:
            select("before")

            def old_command(dialog):
                field = dialog.findChild(W.QLineEdit)
                assert field and field.hasFocus()
                QTest.keyClicks(field, "export step")
                assert dialog.findChild(W.QListWidget).count() == 1
                review.show_view("after")
                wait(lambda: review.canvas.ready)
                QTest.keyClick(field, Qt.Key_Return)

            error = AssertionError("Old STEP command opened the confirmation")
            with patch.object(review, "_confirm_step_export", side_effect=error) as ask:
                command_check = _dialog(old_command)
                press(review.search)
                command_check()
                after_dialog("Stale STEP command")
            ask.assert_not_called()

    select(shown)
    assert review.request is owner and review.report is report and review.page.receipt is active


def measure_carrier(dialog, press, capture):
    """Both STEP sections have 18 mm of solid at U 22.5. Its location changes."""
    probe = dialog.station
    a, b = (pane.graph for pane in dialog.panes.values())
    edit = probe.field
    assert not dialog.measure.isChecked() and not probe.isVisible()
    assert dialog.views["Seat"].hasFocus()
    for source, target in (
        (dialog.views["Seat"], dialog.views["Full section"]),
        (dialog.views["Full section"], dialog.views["Readings"]),
        (dialog.views["Readings"], dialog.direction),
        (dialog.direction, dialog.measure),
    ):
        QTest.keyClick(source, Qt.Key_Tab)
        assert target.hasFocus(), (dialog.focusWidget(), target.accessibleName())
    QTest.keyClick(dialog.measure, Qt.Key_Space)
    QTest.qWait(50)
    assert edit.hasFocus() and probe.isVisible()

    def type_u(text):
        assert edit.hasFocus()
        QTest.keyClick(edit, Qt.Key_A, Qt.ControlModifier)
        QTest.keyClicks(edit, text)
        QTest.keyClick(edit, Qt.Key_Return)
        QTest.qWait(25)
        assert edit.hasFocus()

    def read(expected):
        assert probe.u == a.station == b.station == expected
        assert probe.results["before"].spans == ((0, 17), (22, 23)), probe.results
        assert probe.results["after"].spans == ((0, 18),)
        assert probe.removed.text() == "Removed 1 mm" and probe.added.text() == "Added 1 mm"
        for item in (probe, edit, *probe.reports.values(), probe.removed, probe.added, dialog.measure):
            _check(item)
        for item in (*probe.reports.values(), probe.removed, probe.added):
            assert item.fontMetrics().horizontalAdvance(item.text()) <= item.width(), item.text()
        assert a.plot()[1] == b.plot()[1]
        assert (
            a.guide_x(expected) == b.guide_x(expected)
            or abs(a.guide_x(expected) - b.guide_x(expected)) <= 0.51
        )

    type_u("+22.5")
    read(22.5)
    capture(dialog, "seat-line")
    QTest.keyClick(edit, Qt.Key_Up)
    assert edit.text() == "22.6"
    QTest.keyClick(edit, Qt.Key_Down)
    assert edit.text() == "22.5"
    type_u("1500.000001")
    assert not probe.results and probe.u is None and probe.notice.isVisible()
    assert a.station is b.station is None
    assert not probe.removed.isVisible() and not probe.added.isVisible()
    assert all(not v.isVisible() and not v.text() for v in probe.reports.values())
    QTest.keyClick(edit, Qt.Key_Escape)
    assert edit.text() == "22.5" and dialog.isVisible()
    type_u("20")
    assert all(v.status == "edge" for v in probe.results.values())
    assert not probe.removed.isVisible() and "Near a section edge" in dialog.caution.text()
    capture(dialog, "seat-line-edge")
    type_u("19.99")
    assert all(v.status == "clear" for v in probe.results.values())
    type_u("20.01")
    read(20.01)
    type_u("40")
    assert all(v.status == "material" for v in probe.results.values())
    assert a.guide_x(40) is None and "outside this view" in dialog.caution.text()
    type_u("120")
    assert all(v.status == "clear" for v in probe.results.values())
    assert probe.removed.text() == "Removed 0 mm" and "No solid" in probe.reports["before"].text()
    type_u("-22.5")
    assert a.guide_x(-22.5) is None
    press(dialog.views["Full section"])
    read(-22.5)
    assert a.guide_x(-22.5) < a.plot()[0].center().x()
    assert "10 mm²" in dialog.old.text() and "10 mm²" in dialog.new.text()
    capture(dialog, "seat-line-full")
    size = dialog.size()
    dialog.resize(size.width() - 15, size.height() - 4)
    QTest.qWait(42)
    read(-22.5)
    dialog.resize(size)
    QTest.qWait(42)
    press(dialog.views["Readings"])
    assert dialog.text.hasFocus()
    text = dialog.text.toPlainText()
    assert "U -22.5 mm" in text and "XY (-22.5, 0) mm" in text
    assert text.count("Total 18 mm") == 2 and "Z 22 to 23 mm" in text
    assert "Removed 1 mm" in text and "Added 1 mm" in text
    capture(dialog, "seat-line-readings")

    press(dialog.views["Seat"])
    assert probe.u == -22.5
    for plot, fraction in ((a, 0.25), (b, 0.75)):
        box, scale = plot.plot()
        target = plot.guide_x(22.5)
        point = C.QPoint(round(target), round(box.top() + fraction * box.height()))
        expected = round((plot.bounds[0] + plot.bounds[2]) / 2 + (point.x() - box.center().x()) / scale, 6)
        QTest.mouseClick(plot, Qt.LeftButton, pos=point)
        QTest.qWait(35)
        read(expected)
        assert abs(plot.guide_x(probe.u) - point.x()) < 0.001
        QTest.mouseClick(plot, Qt.LeftButton, pos=C.QPoint(15, point.y()))
        assert probe.u == expected
    press(dialog.measure)
    assert not probe.isVisible() and not probe.results and a.station is b.station is None
    x = a.guide_x(22.5)
    QTest.mouseClick(a, Qt.LeftButton, pos=C.QPoint(round(x), round(a.plot()[0].center().y())))
    QTest.qWait(50)
    assert edit.hasFocus() and probe.isVisible()
    assert abs(probe.u - 22.5) * a.plot()[1] <= 0.51
    QTest.keyClick(edit, Qt.Key_Escape)
    assert dialog.measure.hasFocus() and not probe.isVisible() and dialog.isVisible()
    press(dialog.views["Seat"])


def localized_cover(axis):
    return plan(
        blank(width=100, height=60, radius=0, depth=8),
        circle(op="pad", diameter=40, z=8, depth=8),
        circle(diameter=14),
        circle(op="pocket", diameter=24, z=16, depth=3),
        blank(
            x=14 if axis == "x" else 0,
            y=14 if axis == "y" else 0,
            width=8 if axis == "x" else 4,
            height=4 if axis == "x" else 8,
            radius=0,
            z=16,
            depth=1,
        ),
    )


def run(ui, d, folder, wait, press, capture, ready, fill, *, seat_only=False):
    width, height = ui.width(), ui.height()
    original = folder / "Plate36.qdesign"
    earlier = plan(
        blank(width=100, height=60, depth=8, radius=0),
        slot(),
        circle(x=-40, y=-20, pattern=dict(kind="grid", columns=2, rows=2, dx=80, dy=40)),
    )
    original.write_bytes(design_plan.dumps(earlier))
    blank_before = original.read_bytes()
    model = folder / "Carrier.qdesign"
    model.write_bytes(design_plan.dumps(carrier()))
    invalid = folder / "Bad.qdesign"
    invalid.write_bytes(b'{"format":"broken"}')
    blocked = folder / "denied.qcompare"
    pair = folder / "Plate.qcompare"

    def after_dialog(name):
        # The offscreen platform may clear the active window on modal dismissal.
        # Restore only this test's inactive top-level, never a child or the user's foreground.
        assert not W.QApplication.activeModalWidget()
        if W.QApplication.activeWindow() is None:
            assert W.QApplication.platformName() == "offscreen"
            print(width, "Offscreen owner reactivated after", name, flush=True)
            ui.activateWindow()
        wait(lambda: ui.isActiveWindow() and W.QApplication.focusWidget() is not None)

    def export_seat(review, name):
        target = folder / name
        target.mkdir(mode=0o700)
        step_exports(review, target, wait, press, capture, after_dialog, checks=False)
        path = target / "Bearing.qcompare"
        with _save(path):
            press(review.save)
        pair = design_pair.loads(path.read_bytes())
        assert pair.before.step == review.report["before"]["step"]
        assert pair.after.step == review.report["after"]["step"]

    def loaded(review):
        assert review is not None and ui.pages.currentWidget() is review
        wait(lambda: review.job is None, 95)
        assert review.report, review.note.text()
        wait(lambda: review.canvas.ready or review.canvas.problem, 35)
        assert review.canvas.image and not review.canvas.problem, review.note.text()
        assert review.save.isEnabled() and set(review.canvas.ids) == {0, 1}
        assert (ui.width(), ui.height()) == (width, height), ui.size()
        assert review.canvas.width() > review.scroll.width()
        for control in (review.back, review.save, *review.views.values(), review.fit):
            _check(control)
        assert review.scroll.horizontalScrollBar().maximum() == 0
        return review

    def verify_design_info(dlg):
        tabs = dlg.findChild(W.QTabWidget)
        assert tabs and tabs.count() == 3
        evidence = tabs.widget(0).toPlainText()
        assert "640 mm³" in evidence and "X   -22 to 22 mm" in evidence
        for side in design_pair.SIDES:
            report = d.review.report[side]
            assert report["plan"] in evidence and report["step"] in evidence
        assert "36 mm" in tabs.widget(1).toPlainText() and "44 mm" in tabs.widget(2).toPlainText()
        capture(dlg, "pair-details-" + str(width))

    def toggle(r, key):
        press(r.views[key])
        loaded(r)
        assert r.current == key and r.views[key].isChecked()
        assert [k for k, b in r.views.items() if b.isChecked()] == [key]

    def choose(r, file):
        with _open(file):
            press(r.choose)

    def edit(index, key, value):
        rect = d.tree.visualItemRect(d.tree.item(index))
        assert d.tree.viewport().rect().contains(rect.center())
        QTest.mouseClick(d.tree.viewport(), Qt.LeftButton, Qt.NoModifier, rect.center())
        press(d.edit)
        assert d.edit_index == index and not d.compare_button.isEnabled()
        assert d.compare_button not in [control for _, control in d.action_list()]
        fill(key, value)
        press(d.apply)
        ready(len(d.features))

    def inspect(review, tag, before, after, *, via_commands=False, keyboard=False):
        action = review.seat_button
        assert action and action in [w for _, w in review.action_list()]
        assert action.accessibleName() == "Inspect seat section…"
        assert not review.seat_scope and len(review.seats) == 1
        review.scroll.ensureWidgetVisible(action)
        _check(action)
        old_pose, old_view = _pose(review.canvas), review.current
        if via_commands:
            review.scroll.verticalScrollBar().setValue(0)
        old_scroll = review.scroll.verticalScrollBar().value()
        stamp = review.report

        def same_scale(dialog):
            a, b = (pane.graph for pane in dialog.panes.values())
            left, right = a.plot(), b.plot()
            assert left[0].size() == right[0].size() and 0 < left[1] == right[1], (left, right)
            assert left[0].width() > 90 and left[0].height() > 48
            for pane in dialog.panes.values():
                assert pane.graph.rect().contains(pane.graph.plot()[0].toAlignedRect())

        def read(dialog):
            assert dialog.objectName() == "seatInspection"
            assert dialog.width() <= width and dialog.height() <= height
            assert not dialog.chooser.isVisible() and dialog.views["Seat"].isChecked()
            for widget in (*dialog.views.values(), dialog.done_button, dialog.plane):
                _check(widget)
            assert "Paired by XY center" in dialog.plane.text() and "Same scale" in dialog.plane.text()
            assert "mm²" not in dialog.old.text() and "mm²" not in dialog.new.text()
            same_scale(dialog)
            pair = dialog.pairs[0]
            assert (pair.before["status"], pair.after["status"]) == (before, after)
            for side, entry in (("before", pair.before), ("after", pair.after)):
                pane = dialog.panes[side]
                for item in (pane.title, pane.result, pane.info, pane.graph):
                    _check(item)
                assert "Step 04" in pane.title.text()
                assert (
                    "Material above" if entry["status"] == "overhead" else "Guarded band clear"
                ) in pane.result.text()
                if entry["status"] == "open":
                    assert "0 mm³" in pane.result.text()
                assert stamp[side]["step"] in pane.graph.accessibleDescription()
                assert pane.graph.height() >= 172
                assert pane.graph.bounds == dialog.panes["before"].graph.bounds
            assert dialog.points.isVisible() == ("overhead" in (before, after))
            assert "tool access" in dialog.caution.text()
            assert dialog.old.isVisible() and dialog.new.isVisible()
            assert dialog.panes["before"].graph.bounds[0] > 0
            capture(dialog, "seat-" + tag)
            # Stress one side after the real capture, then restore the exact caption and size.
            if tag == "corrected":
                pane = dialog.panes["before"]
                caption, size = pane.info.text(), dialog.size()
                pane.info.setText(caption + "\n" + caption)
                dialog.resize(size.width() - 11, size.height() - 3)
                QTest.qWait(55)
                same_scale(dialog)
                pane.info.setText(caption)
                dialog.resize(size)
                QTest.qWait(55)
                same_scale(dialog)
            assert dialog.views["Seat"].hasFocus()
            QTest.keyClick(dialog.views["Seat"], Qt.Key_Tab)
            assert dialog.views["Full section"].hasFocus()
            QTest.keyClick(dialog.views["Full section"], Qt.Key_Space)
            QTest.qWait(60)
            assert dialog.views["Full section"].isChecked()
            assert dialog.panes["before"].graph.bounds[0] < -70
            assert not dialog.points.isVisible()
            same_scale(dialog)
            assert dialog.panes["before"].graph.width() > 500
            assert dialog.panes["before"].y() < dialog.panes["after"].y()
            assert "mm²" in dialog.old.text() and "mm²" in dialog.new.text()
            if tag == "corrected":
                assert "10 mm²" in dialog.old.text() and "10 mm²" in dialog.new.text()
            for pane in dialog.panes.values():
                for control in (pane.title, pane.result, pane.info, pane.graph):
                    _check(control)
            assert dialog.width() <= width and dialog.height() <= height
            capture(dialog, "seat-" + tag + "-full")
            if keyboard:
                QTest.keyClick(dialog.views["Full section"], Qt.Key_Tab)
                assert dialog.views["Readings"].hasFocus()
                QTest.keyClick(dialog.views["Readings"], Qt.Key_Space)
            else:
                press(dialog.views["Readings"])
            assert dialog.text.hasFocus() and dialog.text.isReadOnly()
            data = dialog.text.toPlainText()
            assert "Full section material intervals" in data
            assert stamp["before"]["step"] in data and stamp["after"]["step"] in data
            assert "Air XYZ" in data and "Material XYZ" in data
            scroll = dialog.text.verticalScrollBar()
            assert scroll.maximum() > 0, (scroll.maximum(), dialog.text.blockCount(), dialog.height())
            QTest.keyClick(dialog.text, Qt.Key_PageDown)
            QTest.qWait(45)
            assert scroll.value() > 0, (scroll.maximum(), dialog.text.hasFocus())
            QTest.keyClick(dialog.text, Qt.Key_PageUp)
            QTest.qWait(45)
            assert scroll.value() == 0
            capture(dialog, "seat-" + tag + "-readings")
            if keyboard:
                QTest.keyClick(dialog.text, Qt.Key_Tab)
                assert dialog.done_button.hasFocus()
                QTest.keyClick(dialog.done_button, Qt.Key_Space)
                return
            press(dialog.views["Seat"])
            if tag == "corrected":
                measure_carrier(dialog, press, capture)
            if tag == "offset":
                press(dialog.done_button)
            else:
                QTest.keyClick(dialog.views["Seat"], Qt.Key_Escape)

        if via_commands:
            follow = []

            def search(dialog):
                field = dialog.findChild(W.QLineEdit)
                assert field and field.hasFocus()
                QTest.keyClicks(field, "seat section")
                rows = dialog.findChild(W.QListWidget)
                assert rows.count() == 1 and rows.currentItem().text() == action.accessibleName()
                follow.append(_dialog(read))
                QTest.keyClick(field, Qt.Key_Return)

            done = _dialog(search)
            QTest.keyClick(review.views[review.current], Qt.Key_K, Qt.ControlModifier)
            done()
            assert len(follow) == 1
            follow[0]()
        else:
            done = _dialog(read)
            if keyboard:
                action.setFocus()
                assert action.hasFocus()
                QTest.keyClick(action, Qt.Key_Space)
            else:
                press(action)
            done()
        after_dialog("Inspect seat section")
        assert review.seat_button.hasFocus()
        assert ui.pages.currentWidget() is review and review.report is stamp
        assert review.current == old_view and old_pose == _pose(review.canvas)
        if not via_commands:
            assert review.scroll.verticalScrollBar().value() == old_scroll
        _check(action)
        assert review.scroll.horizontalScrollBar().maximum() == 0

    def run_command(dialog):
        field = dialog.findChild(W.QLineEdit)
        assert field and field.hasFocus()
        QTest.keyClicks(field, "compare designs")
        rows = dialog.findChild(W.QListWidget)
        assert rows.count() == 1 and rows.item(0).text() == "Compare designs…"
        QTest.keyClick(field, Qt.Key_Return)

    assert not d.compare_button.isEnabled() and d.compare_button not in [w for _, w in d.action_list()]

    def axes_and_position(dialog):
        direction = dialog.direction
        assert direction.count() == 2 and direction.currentText() == "Y axis"
        assert dialog.views["Seat"].hasFocus()

        def verify_side(active, other):
            assert dialog.current.before["status"] == dialog.current.after["status"] == "overhead"
            assert "outside this plane" in dialog.panes[other].result.text()
            assert "outside this plane" not in dialog.panes[active].result.text()
            assert dialog.panes[active].graph.markers() and not dialog.panes[other].graph.markers()
            assert not dialog.station.results and not dialog.measure.isChecked()
            assert dialog.station.u is None
            press(dialog.measure)
            field = dialog.station.field
            assert field.hasFocus()
            QTest.keyClick(field, Qt.Key_A, Qt.ControlModifier)
            QTest.keyClicks(field, "11")
            QTest.keyClick(field, Qt.Key_Return)
            QTest.qWait(45)
            samples = dialog.station.results
            assert samples[active].spans == ((0, 13), (16, 17))
            assert samples[other].spans == ((0, 13),)
            assert dialog.station.removed.text() == ("Removed 1 mm" if active == "before" else "Removed 0 mm")
            assert dialog.station.added.text() == ("Added 1 mm" if active == "after" else "Added 0 mm")
            for widget in (field, direction, dialog.measure, *dialog.station.reports.values()):
                _check(widget)
            capture(dialog, "seat-cover-" + active)

        verify_side("after", "before")
        for target in (dialog.measure, direction):
            QTest.keyClick(dialog.focusWidget(), Qt.Key_Tab, Qt.ShiftModifier)
            assert target.hasFocus(), dialog.focusWidget()
        QTest.keyClick(direction, Qt.Key_Down)
        QTest.qWait(60)
        assert direction.currentText() == "X axis"
        verify_side("before", "after")
        press(dialog.views["Readings"])
        assert "XY (11, 0) mm" in dialog.text.toPlainText()
        assert "outside the displayed plane" in dialog.text.toPlainText()
        press(dialog.views["Full section"])
        assert "8 mm²" in dialog.old.text() and "0 mm²" in dialog.new.text()
        assert dialog.station.u == 11
        capture(dialog, "seat-cover-full")
        press(dialog.done_button)

    if seat_only:

        def open_pair(a, b, tag):
            left, right = folder / f"{tag}-a.qdesign", folder / f"{tag}-b.qdesign"
            left.write_bytes(design_plan.dumps(a))
            right.write_bytes(design_plan.dumps(b))
            with _open(right):
                press(d.open_button)
            ready(len(b["features"]))
            with _open(left):
                press(d.compare_button)
            review = loaded(d.review)
            assert review.request.before.design() == design_plan.validate(a)
            assert review.request.after.design() == design_plan.validate(b)
            return review

        review = open_pair(carrier(), carrier(13, 22), "offset")
        inspect(review, "offset", "open", "overhead", keyboard=True)
        press(review.back)

        review = open_pair(carrier(13, 22), carrier(13, 23), "bearing")
        inspect(review, "corrected", "overhead", "open", via_commands=True)
        press(review.back)

        review = open_pair(localized_cover("x"), localized_cover("y"), "cover")
        review.scroll.ensureWidgetVisible(review.seat_button)
        owner, saved = review.report, _pose(review.canvas)
        checked = _dialog(axes_and_position)
        press(review.seat_button)
        checked()
        after_dialog("Section plane")
        assert review.seat_button.hasFocus() and review.report is owner and _pose(review.canvas) == saved
        press(review.back)
        print(
            width, "Seat measurement, positions, guarded edges and both section directions passed", flush=True
        )
        return

    # Inject a second accepted Open while the first native chooser is still outstanding.
    def supersede_open(*args, **kwargs):
        with _open(original):
            press(d.open_button)
        ready(3)
        return str(model), ""

    with patch.object(W.QFileDialog, "getOpenFileName", side_effect=supersede_open) as picker:
        press(d.open_button)
    picker.assert_called_once()
    assert not d.job and d.document_name == original.name and len(d.features) == 3
    _check(d.compare_button)
    assert d.compare_button in [w for _, w in d.action_list()]
    before_step = d.receipt["step"]
    with _open(invalid):
        press(d.compare_button)
    assert not d.review and d.receipt["step"] == before_step and "valid" in d.problem.text()
    with _open(original):
        press(d.compare_button)
    r = d.review
    assert r.job and not r.save.isEnabled() and not r.step_export.isEnabled()
    assert r.step_export not in [widget for _, widget in r.action_list()]
    pending = Path(r.pending[1].name)
    QTest.keyClick(r.stop, Qt.Key_Escape)
    wait(lambda: d.review is None)
    assert not pending.exists() and d.compare_button.hasFocus()
    edit(1, "length", 44)
    active = d.receipt
    tree_row = d.tree.currentRow()
    assert d.features[1]["length"] == 44
    QTest.keyClick(d.solid, Qt.Key_Right)
    wait(lambda: d.solid.ready)
    initial_pose = _pose(d.solid)
    press(d.before)
    assert not d.compare_button.isEnabled() and d.compare_button not in [w for _, w in d.action_list()]
    press(d.before)
    wait(lambda: d.solid.ready)
    if width == 1024:
        press(d.compare_button)
    else:
        check = _dialog(run_command)
        QTest.keyClick(d.solid, Qt.Key_K, Qt.ControlModifier)
        check()
        after_dialog("Design Commands")
        wait(lambda: d.review is not None)
    r = loaded(d.review)
    assert r.views["after"].hasFocus()
    assert not r.saved and r.current == "after"
    assert not r.seat_button and not any("seat section" in name for name, _ in r.action_list())
    assert r.report["before"]["step"] == before_step and r.report["after"]["step"] == active["step"]
    material = r.report["material"]
    assert abs(material["removed"]["volume_mm3"] - 640) < 1e-6 and material["added"]["bounds_mm"] is None
    assert not r.views["added"].isEnabled() and r.views["added"] not in [w for _, w in r.action_list()]
    assert r.views["removed"] in [w for _, w in r.action_list()]
    assert r.changes[0].detail == "Overall length 36 mm → 44 mm" and r.changes[1].kind == "retained"
    capture(ui, "pair-plate")
    step_exports(r, folder, wait, press, capture, after_dialog)
    QTest.keyClick(r.canvas, Qt.Key_Right)
    wait(lambda: r.canvas.ready)
    saved_pose = _pose(r.canvas)
    after_image = r.canvas.image.copy()
    toggle(r, "before")
    assert r.canvas.image != after_image and _pose(r.canvas) == saved_pose
    toggle(r, "removed")
    assert _pose(r.canvas) == saved_pose and r.canvas.image != after_image
    press(r.cameras["Top"])
    loaded(r)
    capture(ui, "pair-ends")
    assert r.focus_change.isEnabled()
    _check(r.focus_change)
    full_span = r.canvas.camera.pack(r.canvas.width(), r.canvas.height())[2]
    press(r.focus_change)
    assert r.focus_change.isChecked()
    loaded(r)
    crop = r.canvas.camera.region
    near_span = r.canvas.camera.pack(r.canvas.width(), r.canvas.height())[2]
    assert crop and near_span < 0.55 * full_span
    capture(ui, "pair-focus")
    toggle(r, "after")
    assert r.canvas.camera.region == crop and r.focus_change.isChecked()
    toggle(r, "removed")
    assert r.canvas.camera.region == crop and r.focus_change.isChecked()
    QTest.keyClick(r.canvas, Qt.Key_Home)
    assert not r.canvas.camera.region and not r.save.isEnabled()
    assert r.save not in [w for _, w in r.action_list()]
    loaded(r)
    assert not r.focus_change.isChecked()
    r.scroll.ensureWidgetVisible(r.details)
    check = _dialog(verify_design_info)
    press(r.details)
    check()
    after_dialog("Comparison details")

    # A bad file or stopped recheck cannot replace a good comparison.
    committed = r.asset
    choose(r, invalid)
    assert r.asset is committed and not r.job and r.report["after"]["step"] == active["step"]
    choose(r, original)
    assert r.job and not r.choose.isVisible() and not r.save.isEnabled()
    assert not any(w in (r.save, r.choose, r.views["before"]) for _, w in r.action_list())
    pending = Path(r.pending[1].name)
    press(r.stop)
    assert not pending.exists() and r.asset is committed and not r.job and r.current == "removed"
    assert r.canvas.ready and r.save.isEnabled() and "unchanged" in r.note.text()
    # An admissible plan with no physical cut is refused inside the worker.
    no_cut = folder / "No-cut.qdesign"
    no_cut.write_bytes(design_plan.dumps(plan(blank(), circle(x=200))))
    choose(r, no_cut)
    wait(lambda: not r.job, 55)
    assert r.asset is committed and r.canvas.ready and r.current == "removed"
    assert "Couldn’t" in r.note.text() and r.report["before"]["step"] == before_step

    # Complete a different baseline check under an earlier, still open chooser.
    def newer_baseline(*args, **kwargs):
        choose(r, original)
        loaded(r)
        return str(model), ""

    with patch.object(W.QFileDialog, "getOpenFileName", side_effect=newer_baseline) as picker:
        press(r.choose)
    picker.assert_called_once()
    assert r.asset is not committed and not Path(committed.name).exists() and not r.job
    assert r.request.before.name == "Plate36.qdesign" and "comparison changed" in r.note.text()

    # A reused Save button is still visible after a new review. An older command must expire.
    if width == 1024:

        def replace_during_commands(dialog):
            field = dialog.findChild(W.QLineEdit)
            QTest.keyClicks(field, "save comparison")
            assert dialog.findChild(W.QListWidget).count() == 1
            prior = r.asset
            choose(r, original)
            loaded(r)
            assert r.asset is not prior
            QTest.keyClick(field, Qt.Key_Return)

        with _save(blocked) as save:
            check = _dialog(replace_during_commands)
            press(r.search)
            check()
            after_dialog("Compare Commands")
        save.assert_not_called()
        assert not blocked.exists()

    # Corrupt a non-displayed mesh after the save chooser opens.
    path = Path(r.asset.name) / "removed.mesh"
    data = path.read_bytes()

    def corrupt(*args, **kwargs):
        path.write_bytes(data + b"changed")
        return str(blocked), ""

    try:
        with patch.object(W.QFileDialog, "getSaveFileName", side_effect=corrupt) as picker:
            press(r.save)
        picker.assert_called_once()
        assert not blocked.exists() and "Couldn’t save" in r.note.text()
        press(r.views["removed"])
        wait(lambda: r.canvas.problem)
        assert r.retry.isVisible() and not r.save.isEnabled() and r.canvas.image is None
    finally:
        path.write_bytes(data)
    press(r.retry)
    loaded(r)
    assert r.current == "removed"
    assert r.views["removed"].hasFocus()
    with _save(pair.with_suffix("")) as picker:
        QTest.keyClick(r.views["removed"], Qt.Key_S, Qt.ControlModifier)
        assert picker.call_count == 1, (
            ui.isActiveWindow(),
            ui.focusWidget(),
            W.QApplication.activeWindow(),
            W.QApplication.focusWidget(),
            r.save.isEnabled(),
            [s.key().toString() for s in r.shortcuts if s.isEnabled()],
            r.note.text(),
        )
    assert pair.is_file(), r.note.text()
    raw = pair.read_bytes()
    assert design_pair.loads(raw).before.name == original.name and str(folder).encode() not in raw
    with _save(pair):
        press(r.save)
    assert pair.read_bytes() == raw and "Couldn’t save" in r.note.text()
    checked_folder = Path(r.asset.name)
    QTest.keyClick(r.views["removed"], Qt.Key_Escape)
    wait(lambda: d.review is None)
    assert not checked_folder.exists() and d.receipt is active
    assert d.tree.currentRow() == tree_row and _pose(d.solid) == initial_pose and d.compare_button.hasFocus()
    assert original.read_bytes() == blank_before

    def open_saved():
        with (
            _open(pair),
            patch.object(W.QMessageBox, "question", side_effect=AssertionError("Replaced design")),
        ):
            QTest.keyClick(d.open_button, Qt.Key_O, Qt.ControlModifier)
        review = loaded(d.review)
        assert review.saved and not review.choose.isVisible() and not review.editors
        assert (
            review.report["before"]["step"] == before_step
            and review.report["after"]["step"] == active["step"]
        )
        assert review.choose not in [w for _, w in review.action_list()]
        return review

    # Load against a different, unsaved working copy, then from a blank sketch.
    edit(1, "length", 48)
    unrelated = d.receipt
    assert active is not unrelated
    original.unlink()
    r = open_saved()
    capture(ui, "pair-reopened")
    step_exports(r, folder, wait, press, capture, after_dialog)
    press(r.back)
    assert d.open_button.hasFocus() and d.features[1]["length"] == 48 and d.receipt is unrelated
    malformed = folder / "Malformed.qcompare"
    malformed.write_bytes(raw.replace(b"Plate36", b"PlateXX"))
    with _open(malformed):
        press(d.open_button)
    assert d.receipt is unrelated and not d.review and "valid .qcompare" in d.problem.text()

    # An accepted action during a pending discard supersedes the older Open or New.
    def save_during_question(*args, **kwargs):
        with _save(folder / "protected.qdesign"):
            press(d.save_button)
        return W.QMessageBox.Discard

    with (
        patch.object(W.QMessageBox, "question", side_effect=save_during_question) as question,
        _open(model),
    ):
        press(d.new_button if width == 1024 else d.open_button)
    question.assert_called_once()
    assert d.receipt is unrelated and not d.job and d.document_name == "protected.qdesign"
    assert d.features == d.saved and d.features[1]["length"] == 48
    press(d.new_button)
    assert not d.features
    r = open_saved()
    press(r.back)
    assert d.open_button.hasFocus() and not d.features

    def open_during_pair_picker(*args, **kwargs):
        with _open(model):
            press(d.open_button)
        ready(7)
        return str(pair), ""

    with patch.object(W.QFileDialog, "getOpenFileName", side_effect=open_during_pair_picker) as picker:
        press(d.open_button)
    picker.assert_called_once()
    assert not d.review and not d.job and d.document_name == model.name

    def discard_during_compare(*args, **kwargs):
        press(d.new_button)
        return str(model), ""

    with patch.object(W.QFileDialog, "getOpenFileName", side_effect=discard_during_compare) as picker:
        press(d.compare_button)
    picker.assert_called_once()
    assert not d.review and not d.features and not d.job

    # Test equal geometry and a 1 mm offset between the nominal pocket and pad top.
    with _open(model):
        press(d.open_button)
    ready(7)
    edit(1, "depth", 13)
    press(d.compare_button)
    r = loaded(d.review)
    (editor,) = r.editors
    assert editor.isEnabled() and any("1 mm below pad top" in row.detail for row in r.changes)
    assert editor.text() == "Edit pocket start…"
    assert editor.accessibleName() == "Edit pocket start in revision B · Step 04"
    assert editor in [w for _, w in r.action_list()]
    warning = r.scroll.findChild(W.QFrame, "levelCheck")
    lines = [field.text() for field in warning.findChildren(W.QLabel)]
    assert lines == [
        "Ø50 mm pocket    ·    Step 04",
        "Starts 1 mm below the boss top",
        "Boss top",
        "Z 22 → 23 mm",
        "Pocket start",
        "Z 22 mm",
        "Pocket floor",
        "Z 17 mm",
    ], lines
    assert r.seat_title.text() == "Seat opening"
    assert r.seat_states["before"].text() == "Clear in checked area"
    assert r.seat_states["after"].text() == "Material above pocket"
    assert r.seat_states["after"].property("role") == "warning"
    for widget in (warning, editor, r.seat_button, *r.seat_states.values()):
        _check(widget)
    capture(ui, "pair-offset")
    raised_pair = folder / "Boss-raised.qcompare"
    with _save(raised_pair):
        press(r.save)
    inspect(r, "offset", "open", "overhead")
    press(editor)
    assert d.review is None and d.edit_index == 3 and d.form.inputs["z"].text() == "22"
    z = d.form.inputs["z"]
    wait(z.hasFocus)
    assert z.selectedText() == "22"
    form = d.form
    assert not d.apply.isEnabled() and form.operation_title.text() == "Step 04   ·   Ø50 mm pocket"
    assert form.direction.text() == "Pocket floor   Z 17 mm"
    depth, floor = form.height_buttons
    assert (depth.text(), floor.text()) == ("Keep depth", "Keep floor")
    assert "5 mm deep   ·   Floor Z 18 mm" in depth.accessibleName()
    assert "6 mm deep   ·   Floor Z 17 mm" in floor.accessibleName()
    for widget in (form.direction, z, depth, floor, d.apply):
        _check(widget)
    assert d.scroll.horizontalScrollBar().maximum() == 0
    assert d.filename.toolTip() == "Carrier.qdesign" and "Carrier" in d.filename.text()
    assert d.filename.accessibleName() == "Carrier.qdesign, modified"
    assert d.filename.text() == ("•   Carrier" if width == 1024 else "•   Carrier.qdesign")
    outcomes = form.height_box.findChildren(W.QLabel, "pocketOutcome")
    assert [" ".join(w.text().split()) for w in outcomes] == [
        "5 mm deep · Floor Z 18 mm",
        "6 mm deep · Floor Z 17 mm",
    ]
    for outcome in outcomes:
        _check(outcome)
        assert outcome.fontMetrics().horizontalAdvance(outcome.text()) <= outcome.contentsRect().width()
    assert all(w in [b for _, b in d.action_list()] for w in form.height_buttons)
    capture(ui, "pair-height")
    QTest.keyClick(z, Qt.Key_Tab)
    assert depth.hasFocus()
    QTest.keyClick(depth, Qt.Key_Tab)
    assert floor.hasFocus()
    changes = []
    form.changed.connect(lambda: changes.append(True))
    QTest.keyClick(floor, Qt.Key_Space)
    QTest.qWait(35)
    assert len(changes) == 1 and floor.isChecked() and not depth.isChecked()
    assert z.text() == "23" and form.inputs["depth"].text() == "6"
    assert d.apply.isEnabled() and form.direction.text() == "Pocket floor   Z 17 mm"
    assert d.features[3]["z"] == 22 and d.features[3]["depth"] == 5
    capture(ui, "pair-keep-floor")
    fill("depth", "bad")
    assert not d.apply.isEnabled() and "unavailable" in form.direction.text()
    assert not any(w in form.height_buttons for _, w in d.action_list())
    form.fill_heights(0)
    assert form.inputs["depth"].text() == "bad"
    fill("depth", 6)
    fill("x", 1)
    assert not depth.isVisible() and not floor.isVisible()
    form.fill_heights(0)
    assert form.inputs["depth"].text() == "6"
    fill("x", 0)
    press(form.ops["through"])
    assert not depth.isVisible() and not form.inputs["z"].isVisible()
    press(form.ops["pocket"])
    assert depth.isVisible() and floor.isChecked()
    fill("z", 23.5)
    assert not depth.isChecked() and not floor.isChecked()
    assert form.direction.text() == "Pocket floor   Z 17 → 17.5 mm"
    press(depth)
    assert depth.isChecked() and not floor.isChecked()
    assert form.inputs["depth"].text() == "5" and z.text() == "23"
    assert form.direction.text() == "Pocket floor   Z 17 → 18 mm"
    assert d.apply.isEnabled() and d.features[3]["z"] == 22
    capture(ui, "pair-keep-depth")
    press(d.apply)
    ready(7)
    press(d.compare_button)
    r = loaded(d.review)
    assert all(r.views[key].isEnabled() for key in design_pair.FINISH)
    assert any(row.kind == "level" and "Nominal levels match" in row.heading for row in r.changes)
    assert not r.editors and r.scroll.findChild(W.QFrame, "levelNote").isVisible()
    assert r.scroll.findChild(W.QFrame, "levelCheck") is None
    assert not any(text.startswith(("Edit pocket", "Edit step")) for text, _ in r.action_list())
    assert r.seat_states["before"].text() == "Material above pocket"
    assert r.seat_states["before"].property("role") == "muted"
    assert r.seat_states["after"].text() == "Clear in checked area"
    assert r.seat_states["after"].property("role") == "accent"
    assert any(item.levels and item.levels.rows[-1] == ("Pocket floor", "Z 17 → 18 mm") for item in r.changes)
    material = r.report["material"]
    assert abs(material["net_volume_mm3"]) < 1e-8
    assert abs(material["added"]["volume_mm3"] - 706.858347) < 1e-5
    assert material["added"]["bounds_mm"][2::3] == [17, 18]
    assert material["removed"]["bounds_mm"][2::3] == [22, 23]
    capture(ui, "pair-equal-volume")
    inspect(r, "corrected", "overhead", "open", via_commands=True)
    for key in ("added", "removed"):
        toggle(r, key)
        capture(ui, "pair-" + key)
    export_seat(r, "keep-depth")
    press(r.back)
    revised = folder / "Réseau.qdesign"
    with _save(revised):
        press(d.save_button)
    press(d.new_button)
    with _open(revised):
        press(d.open_button)
    ready(7)
    with _open(revised):
        press(d.compare_button)
    r = loaded(d.review)
    assert r.request.before.name == r.request.after.name == revised.name and not r.changes
    assert all(not r.views[key].isEnabled() for key in design_pair.FINISH)
    assert not r.focus_change.isEnabled() and r.focus_change not in [w for _, w in r.action_list()]
    assert r.seat_title.text() == "Seat opening · Step 04"
    assert r.seat_title.fontMetrics().horizontalAdvance(r.seat_title.text()) <= r.seat_title.width()
    capture(ui, "pair-equivalent")
    press(r.back)
    assert d.compare_button.hasFocus() and not d.review

    # Open the saved warning against an unrelated active part. There is no live edit target.
    with _open(raised_pair):
        press(d.open_button)
    r = loaded(d.review)
    assert r.saved and r.scroll.findChild(W.QFrame, "levelCheck")
    assert not r.editors and not any("Edit pocket" in name for name, _ in r.action_list())
    assert r.seat_states["after"].text() == "Material above pocket"
    capture(ui, "pair-offset-saved")
    press(r.back)

    # Exercise cancellation and the alternate design intent on a fresh edit of the same part.
    with _open(model):
        press(d.open_button)
    ready(7)
    edit(1, "depth", 13)
    press(d.compare_button)
    r = loaded(d.review)
    press(r.editors[0])
    press(d.form.height_buttons[1])
    QTest.keyClick(d.form.height_buttons[1], Qt.Key_Escape)
    wait(lambda: d.form is None)
    assert d.features[3]["depth"] == 5 and d.features[3]["z"] == 22
    assert d.features[1]["depth"] == 13 and not d.job
    press(d.compare_button)
    r = loaded(d.review)
    press(r.editors[0])
    press(d.form.height_buttons[1])
    press(d.apply)
    ready(7)
    assert d.features[3]["depth"] == 6 and d.features[3]["z"] == 23
    press(d.compare_button)
    r = loaded(d.review)
    assert not r.editors
    assert any(item.levels and item.levels.rows[-1] == ("Pocket floor", "Z 17 mm") for item in r.changes)
    assert r.seat_states["before"].text() == "Material above pocket"
    assert r.seat_states["after"].text() == "Clear in checked area"
    material = r.report["material"]
    assert abs(material["net_volume_mm3"] + 706.858347) < 1e-5
    assert not material["added"]["volume_mm3"] and material["removed"]["bounds_mm"][2::3] == [22, 23]
    capture(ui, "pair-fixed-floor")
    export_seat(r, "keep-floor")
    press(r.back)
    fixed = folder / "Floor-held.qdesign"
    with _save(fixed):
        press(d.save_button)
    assert design_plan.loads(fixed.read_text(encoding="utf-8"))["features"][3] == d.features[3]

    # A manual edit can move the start part way, leaving material above
    # the seat. Compare must keep the route back to this exact pocket.
    with _open(model):
        press(d.open_button)
    ready(7)
    edit(1, "depth", 13)
    press(d.compare_button)
    r = loaded(d.review)
    press(r.editors[0])
    fill("z", 22.5)
    assert d.apply.isEnabled() and not any(b.isChecked() for b in d.form.height_buttons)
    assert d.form.direction.text() == "Pocket floor   Z 17 → 17.5 mm"
    press(d.apply)
    ready(7)
    press(d.compare_button)
    r = loaded(d.review)
    assert r.seat_states["after"].text() == "Material above pocket"
    material = r.report["material"]
    assert abs(material["added"]["volume_mm3"] - 353.429174) < 1e-5
    assert material["added"]["bounds_mm"][2::3] == [17, 17.5]
    assert material["removed"]["bounds_mm"][2::3] == [22, 22.5]
    capture(ui, "pair-partway")
    (editor,) = r.editors
    levels = next(item.levels for item in r.changes if item.levels)
    assert levels.after == 3 and levels.headline == "Starts 0.5 mm below the boss top"
    assert levels.rows == (
        ("Boss top", "Z 23 mm"),
        ("Pocket start", "Z 22 → 22.5 mm"),
        ("Pocket floor", "Z 17 → 17.5 mm"),
    )
    _check(editor)
    press(editor)
    z = d.form.inputs["z"]
    wait(z.hasFocus)
    assert z.selectedText() == "22.5"
    QTest.keyClick(z, Qt.Key_Tab)
    QTest.keyClick(d.form.height_buttons[0], Qt.Key_Tab)
    assert d.form.height_buttons[1].hasFocus()
    QTest.keyClick(d.form.height_buttons[1], Qt.Key_Space)
    wait(lambda: d.form.inputs["depth"].text() == "5.5")
    assert z.text() == "23" and d.form.direction.text() == "Pocket floor   Z 17.5 mm"
    QTest.keyClick(d.form.height_buttons[1], Qt.Key_Escape)
    wait(lambda: d.form is None)
    assert d.features[3]["z"] == 22.5 and d.features[3]["depth"] == 5
    partway = folder / "Partial start.qdesign"
    with _save(partway):
        press(d.save_button)
    assert design_plan.loads(partway.read_text(encoding="utf-8"))["features"][3] == d.features[3]

    # A higher lug covers only part of the rim. The revised pocket is
    # already open there, but lowering Start Z would leave a roof.
    stacked = folder / "Stepped boss.qdesign"
    stacked.write_bytes(design_plan.dumps(stacked_carrier(12)))
    with _open(stacked):
        press(d.open_button)
    ready(5)
    edit(1, "depth", 11)
    press(d.compare_button)
    r = loaded(d.review)
    (editor,) = r.editors
    levels = next(item.levels for item in r.changes if item.levels)
    assert levels.after == 4 and "Another extrusion" in levels.manual_note and not levels.choices
    warning = r.scroll.findChild(W.QFrame, "levelCheck")
    assert levels.manual_note in [w.text() for w in warning.findChildren(W.QLabel)]
    r.scroll.ensureWidgetVisible(editor)
    wait(lambda: editor.visibleRegion().boundingRect() == editor.rect())
    capture(ui, "pair-overlap")
    press(editor)
    z = d.form.inputs["z"]
    wait(z.hasFocus)
    assert z.selectedText() == "22" and not d.form.height_buttons
    assert levels.manual_note in [w.text() for w in d.form.findChildren(W.QLabel) if w.isVisible()]
    _check(d.form.height_box)
    capture(ui, "pair-overlap-manual")
    QTest.keyClick(z, Qt.Key_Escape)
    wait(lambda: d.form is None)
    assert d.features[4]["z"] == 22 and d.features[4]["depth"] == 5

    # Five physical seats per design. Inspect only the first four per side.
    # A shifted fourth seat must remain two independent readings.
    def plate(x4):
        features = [blank(width=180, height=38, radius=3)]
        for i, x in enumerate((-64, -32, 0, x4, 64)):
            features.extend(
                (circle(x=x, diameter=10), circle(x=x, op="pocket", diameter=18, z=10 if i else 9, depth=3))
            )
        return design_plan.dumps(plan(*features))

    first, last = folder / "Seats-A.qdesign", folder / "Seats-B.qdesign"
    first.write_bytes(plate(32))
    last.write_bytes(plate(34))
    # The boss height changed but the pocket edit was cancelled. Refuse a
    # discard first to verify that the unsaved boss is still protected.
    with _open(last), patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Cancel) as cancel:
        press(d.open_button)
    cancel.assert_called_once()
    assert d.document_name == stacked.name and d.features[1]["depth"] == 11 and not d.job
    with _open(last), patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Discard) as discard:
        press(d.open_button)
    discard.assert_called_once()
    ready(11)
    with _open(first):
        press(d.compare_button)
    r = loaded(d.review)
    stamp = r.report["inspection"]
    saved_pair = folder / "Seats.qcompare"
    with _save(saved_pair):
        press(r.save)
    assert saved_pair.is_file() and b'"inspection"' not in saved_pair.read_bytes()
    press(r.back)
    with _open(saved_pair):
        press(d.open_button)
    r = loaded(d.review)
    assert r.saved and r.report["inspection"] == stamp and len(r.seats) == 5
    assert "A first 4 of 5" in r.seat_scope and "B first 4 of 5" in r.seat_scope
    assert r.seats[3].before is None and r.seats[4].after is None
    assert not r.editors

    def switch_seat(dialog):
        _check(dialog.chooser)
        assert dialog.chooser.hasFocus()
        assert dialog.chooser.count() == 5 and dialog.chooser.currentIndex() == 0
        assert dialog.panes["before"].isVisible() and dialog.panes["after"].isVisible()
        capture(dialog, "seat-five")
        press(dialog.measure)
        assert set(dialog.station.results) == {"before", "after"}
        assert dialog.station.field.hasFocus()
        QTest.keyClick(dialog.station.field, Qt.Key_Tab, Qt.ShiftModifier)
        assert dialog.measure.hasFocus()
        QTest.keyClick(dialog.measure, Qt.Key_Tab, Qt.ShiftModifier)
        assert dialog.direction.hasFocus()
        for previous in ("Readings", "Full section", "Seat"):
            QTest.keyClick(dialog.focusWidget(), Qt.Key_Tab, Qt.ShiftModifier)
            assert dialog.views[previous].hasFocus()
        QTest.keyClick(dialog.views["Seat"], Qt.Key_Tab, Qt.ShiftModifier)
        assert dialog.chooser.hasFocus()
        QTest.keyClick(dialog.chooser, Qt.Key_End)
        QTest.qWait(40)
        assert dialog.chooser.currentIndex() == 4
        assert not dialog.measure.isChecked() and not dialog.station.results and dialog.station.u is None
        assert all(pane.graph.station is None for pane in dialog.panes.values())
        assert dialog.panes["before"].isVisible() and not dialog.panes["after"].isVisible()
        assert "No unique paired" in dialog.plane.text() and not dialog.old.isVisible()
        assert "(32, 0)" in dialog.plane.text()
        QTest.keyClick(dialog.chooser, Qt.Key_Up)
        QTest.qWait(40)
        assert dialog.chooser.currentIndex() == 3
        assert not dialog.panes["before"].isVisible() and dialog.panes["after"].isVisible()
        assert "(34, 0)" in dialog.plane.text() and not dialog.new.isVisible()
        assert r.report["after"]["step"] in dialog.text.toPlainText()
        assert r.report["before"]["step"] not in dialog.text.toPlainText()
        _check(dialog.panes["after"].graph)
        capture(dialog, "seat-single")
        press(dialog.measure)
        assert set(dialog.station.results) == {"after"}
        assert not dialog.station.reports["before"].isVisible()
        assert not dialog.station.removed.isVisible() and not dialog.station.added.isVisible()
        capture(dialog, "seat-single-line")
        press(dialog.done_button)

    r.scroll.ensureWidgetVisible(r.seat_button)
    checked = _dialog(switch_seat)
    press(r.seat_button)
    checked()
    after_dialog("Seat list")
    assert r.seat_index == 3 and r.seat_button.hasFocus()
    assert "B Step 09" in " ".join(r.seat_title.text().split()), r.seat_title.text()

    def reopen_seat(dialog):
        assert dialog.chooser.currentIndex() == 3 and dialog.chooser.hasFocus()
        assert not dialog.station.isVisible() and dialog.station.u is None
        assert "(34, 0)" in dialog.plane.text()
        QTest.keyClick(dialog.chooser, Qt.Key_End)
        assert dialog.chooser.currentIndex() == 4 and "(32, 0)" in dialog.plane.text()
        QTest.keyClick(dialog.chooser, Qt.Key_Tab)
        assert dialog.views["Seat"].hasFocus()
        QTest.keyClick(dialog.views["Seat"], Qt.Key_Tab)
        assert dialog.views["Full section"].hasFocus()
        QTest.keyClick(dialog.views["Full section"], Qt.Key_Tab)
        assert dialog.views["Readings"].hasFocus()
        QTest.keyClick(dialog.views["Readings"], Qt.Key_Space)
        assert dialog.text.hasFocus() and r.report["before"]["step"] in dialog.text.toPlainText()
        QTest.keyClick(dialog.text, Qt.Key_Escape)

    checked = _dialog(reopen_seat)
    QTest.keyClick(r.seat_button, Qt.Key_Space)
    checked()
    after_dialog("Seat list keyboard")
    assert r.seat_index == 4 and r.seat_button.hasFocus()
    assert "A Step 09" in " ".join(r.seat_title.text().split()), r.seat_title.text()
    press(r.back)
    assert d.document_name == last.name and d.open_button.hasFocus()
    print(
        width,
        "Seat sections, equal-volume edit, Commands, capped list and saved comparison passed",
        flush=True,
    )
    print(
        width,
        "Manual comparison, named STEP pair, material, interruption, stale save and level edits passed",
        flush=True,
    )

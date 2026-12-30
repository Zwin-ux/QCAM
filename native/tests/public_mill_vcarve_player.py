"""Exercise the pinned V-carve path and paired relief in the offscreen native player."""
import argparse
from collections import Counter
from dataclasses import replace
from hashlib import sha256
import json
from math import isclose
import os
from pathlib import Path
import runpy
from shutil import copyfile
from statistics import median
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event
from time import perf_counter
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tests.public_mill_vcarve import (COMPANION, COMPANION_SHA, HIGH, LEGACY, LOW, MODE,
                                      PINNED_GRIDS, PROGRAM, SOURCE_SHA, pinned)

SIZES = ((1024, 680), (1440, 900))
LABEL = "Nominal XYZ endpoints"
ASSUMPTION = "G64 blending unmodeled"
PIN = 476
FIRST_Z, SLOPED_Z, LATER_Z = .226178797250, .128427039630, .063332493840


def close(actual, expected, tolerance=2e-9):
    assert isclose(actual, expected, rel_tol=0., abs_tol=tolerance), (actual, expected)


def require(text, *phrases):
    actual = " ".join(text.casefold().split())
    for phrase in phrases:
        assert " ".join(phrase.casefold().split()) in actual, (phrase, text)


def exercise(app, folder, width, height, *, originals=None, views=None):
    from PySide6.QtTest import QTest
    from shiboken6 import isValid
    from qcam_core import mill_material, mill_project, mill_study
    from qcam_native import mill_workspace
    from qcam_native.navigation import CommandDialog
    from qcam_native.qt_compat import Qt, QtCore as C, QtGui as G, QtWidgets as W
    from qcam_native.recovery import DraftShelf
    from qcam_native.review_window import ReviewWindow
    from qcam_native.workspace import MainWindow

    recovery = folder if originals else Path.home() / str(width)
    main = MainWindow(reader_python=Path(os.environ["QCAM_READER_PYTHON"]),
                      recovery=DraftShelf(recovery / "Drafts").new())
    main.resize(width, height)
    main.show()
    owner = ReviewWindow(main)
    owner.setModal(True)
    owner.resize(width, height)
    owner.show()
    owner.activateWindow()
    m = owner.mill
    p, files = m.player, m.files
    v = p.view
    source = folder / PROGRAM.name
    companion = source.with_suffix(COMPANION.suffix)

    def wait(condition, reason, ms=18000):
        deadline = perf_counter() + ms / 1000
        while not condition():
            assert perf_counter() < deadline, reason
            QTest.qWait(10)

    def focus(widget):
        # Offscreen setup and recovery after dialog transitions, without a Cocoa focus claim.
        owner.activateWindow()
        widget.setFocus(Qt.OtherFocusReason)
        wait(widget.hasFocus, "offscreen focus", 1500)

    def fits(widget):
        assert widget.isVisible(), widget.accessibleName()
        assert owner.rect().contains(C.QRect(widget.mapTo(owner, C.QPoint()), widget.size()))
        assert widget.visibleRegion().boundingRect() == widget.rect(), (
            widget.accessibleName(), widget.visibleRegion().boundingRect(), widget.rect()
        )

    def click(widget):
        assert widget.isVisible() and widget.isEnabled(), widget.accessibleName()
        assert widget.visibleRegion().contains(widget.rect().center()), widget.accessibleName()
        QTest.mouseClick(widget, Qt.LeftButton)
        QTest.qWait(12)

    def toggle_panes(opened):
        for toggle, panel in ((p.left_button, p.left_side), (p.side_button, p.info)):
            if toggle.isChecked() != opened:
                click(toggle)
            assert panel.isVisible() == opened

    def capture(name, widget=owner):
        QTest.qWait(20)
        assert widget.isVisible() and widget.width() <= width and widget.height() <= height
        if views:
            output = views / f"{name}-{width}.png"
            assert widget.grab().save(str(output)), output.name
            output.chmod(0o600)

    def modal(action, kind, examine):
        observed, errors = [], []

        def probe():
            dialog = app.activeModalWidget()
            observed.append(dialog)
            try:
                assert isinstance(dialog, kind), (kind.__name__, type(dialog).__name__)
                wait(dialog.isActiveWindow, "active offscreen dialog", 1500)
                examine(dialog)
            except BaseException as exc:
                errors.append(exc)
            finally:
                if isinstance(dialog, W.QDialog) and dialog is not owner and isValid(dialog) and dialog.isVisible():
                    dialog.reject()

        timer = C.QTimer(owner)
        timer.setSingleShot(True)
        timer.timeout.connect(probe)
        timer.start(75)
        try:
            action()
            wait(lambda: bool(observed), f"{kind.__name__} shown", 1500)
            if errors:
                raise errors[0]
        finally:
            timer.stop()
            timer.deleteLater()

    def entries(query):
        return [button for title, button, area in owner.actions_here()
                if all(word in (f"{area} {title}").casefold() for word in query.split())]

    def commands(queries, *, activate=None, keyboard=True, stale=None):
        origin = owner.focusWidget() or owner

        def inspect(dialog):
            assert dialog.query.hasFocus()
            for query, expected in queries.items():
                dialog.query.clear()
                QTest.keyClicks(dialog.query, query)
                rows = [dialog.entries[dialog.results.item(i).data(Qt.UserRole)][1]
                        for i in range(dialog.results.count())]
                assert rows == expected, (query, [b.text() for b in rows], [b.text() for b in expected])
                assert all(button.isEnabled() and button.isVisibleTo(owner) for button in rows)
            if stale:
                stale()
            if activate == "pointer":
                current = dialog.results.currentItem()
                assert current is not None
                QTest.mouseClick(dialog.results.viewport(), Qt.LeftButton,
                                 pos=dialog.results.visualItemRect(current).center())
            else:
                QTest.keyClick(dialog.query, Qt.Key_Return if activate else Qt.Key_Escape)
            assert not dialog.isVisible()

        trigger = (lambda: QTest.keyClick(origin, Qt.Key_K, Qt.ControlModifier)) if keyboard else (
            lambda: click(owner.commands))
        modal(trigger, CommandDialog, inspect)

    def ready():
        wait(lambda: m.job is None, "offline Mill work")
        assert p.isVisible() and m.study is p.study and m._current(m.study), m.editor.status.text()
        assert not p.timer.isActive()

    def pick_program(path):
        if m.pages.currentWidget() is not m.entry:
            click(m.program)
        with patch.object(W.QFileDialog, "getOpenFileName", return_value=(str(path), "")) as picker:
            click(m.editor.open_button)
            assert picker.call_count == 1

    def open_review(path):
        with patch.object(W.QFileDialog, "getOpenFileName", return_value=(str(path), "")) as picker:
            focus(v if p.isVisible() else m.editor.open_button)
            QTest.keyClick(owner.focusWidget(), Qt.Key_O, Qt.ControlModifier | Qt.ShiftModifier)
            assert picker.call_count == 1

    def save(name, *, receipt=False):
        path = folder / (name + (".json" if receipt else ".millreview"))
        selection = files.capture()

        def approve(dialog):
            require(dialog.informativeText(), f"{selection.page} line {selection.line:,}")
            if selection.event >= 0:
                require(dialog.informativeText(), f"Event {selection.event+1:,}")
            click(dialog.button(W.QMessageBox.Save))

        with patch.object(W.QFileDialog, "getSaveFileName", return_value=(str(path), "")) as picker:
            if receipt:
                action = lambda: files.save_dialog(receipt=True)
            else:
                focus(v)
                action = lambda: QTest.keyClick(v, Qt.Key_S, Qt.ControlModifier)
            modal(action, W.QMessageBox, approve)
            assert picker.call_count == 1 and path.is_file(), p.context.text()
        if not receipt:
            assert mill_project.load(path) == selection
        return path

    def combo(widget, value):
        index = widget.findData(value)
        assert index >= 0
        widget.setCurrentIndex(index)
        assert widget.currentData() == value

    def display(name, *, keyboard=False):
        button = p.display.buttons[name]
        if keyboard:
            focus(button)
            QTest.keyClick(button, Qt.Key_Space)
        else:
            click(button)
        assert button.isChecked() and p.display.currentData() == name

    def line(n, kind=None):
        p.go_line.setValue(n)
        return selected(n, kind)

    def selected(n, kind=None):
        index = n - 5
        event = p.events[index]
        assert (p.index, p.line, p.track.value(), p.go_line.value()) == (index, n, index, n)
        assert (event.line, event.occurrence, event.leg) == (n, 1, 1)
        if kind:
            assert event.kind == kind
        if event.kind == "feed":
            close(event.feed_mm_min, 152.4)
        require(p.position.text(), f"Event {index+1:,} / 4,156")
        require(p.info.tag.text(), f"line {n:,}")
        if p.left_side.isVisible():
            assert p.lines.currentIndex().row() == n - 1
            row = p.lines.visualRect(p.lines.currentIndex())
            assert row.isValid() and p.lines.viewport().rect().contains(row.center()), row
        return event

    def camera():
        return v.yaw, v.pitch, v.zoom, v.pan.x(), v.pan.y()

    def state(*, panes=None):
        s = v.surface
        material = (id(s), id(s.result), s.cursor.index, s.cursor.volume,
                    sha256(s.cursor.heights.tobytes()).digest()) if s else None
        session = m.editor.session
        if panes is None:
            panes = p.left_button.isChecked(), p.side_button.isChecked()
        return (id(m.study), id(p.run), id(session), session.original.digest, session.working.digest,
                session.revision, p.index, p.line, p.track.value(), v.point, v.pin,
                p.mode.currentData(), p.display.currentData(), p.this_feed.isChecked(),
                *panes, camera(), material)

    def no_flat():
        active = [button for _, button, _ in owner.actions_here()]
        for button in (p.local_stock, p.compare_rapid, p.rapids.button):
            assert not button.isVisible() and button not in active, button.accessibleName()
        assert p.display.findData("coverage") < 0 and p.local_preview is None
        assert not m.study.coverage

    def path_only():
        assert p.display.currentData() == "path" and v.surface is None
        assert not p.display.isVisible() and not p.this_feed.isVisible()
        assert not p.material_basis.isVisible()
        no_flat()

    def grid(pitch):
        removal = m.study.removal
        assert m.study.material and removal is v.surface.result and p.run is m.study.original
        assert m.study.pitch == m.pitch.currentData() == round(pitch * 1000)
        columns, rows, _, _ = PINNED_GRIDS[pitch]
        assert (removal.columns, removal.rows) == (columns, rows)
        close(removal.pitch_x, (HIGH[0] - LOW[0]) / columns)
        close(removal.pitch_y, (HIGH[1] - LOW[1]) / rows)
        require(p.material_basis.text(), "Paired V-carve project", "Conical cutter",
                "Ø2 mm nominal envelope", "2 mm modeled axial height", ASSUMPTION)
        require(p.scope.text(), f"L{p.line:,}", "Feed-only sampled estimate", "Actual XY steps",
                f"{removal.pitch_x:.6g} × {removal.pitch_y:.6g} mm")
        assert p.material_basis.isVisible() and p.scope.isVisible()
        fits(p.material_basis)
        fits(p.scope)
        if p.info.isVisible():
            require(p.info.tool.text(), "Conical cutter", "Ø2 mm nominal envelope", "2 mm modeled axial height")
            require(p.info.material.text(), "Paired V-carve project", f"{columns} × {rows} samples",
                    f"Actual XY steps {removal.pitch_x:.6g} × {removal.pitch_y:.6g} mm")
            require(p.info.limit.text(), "Feed-only sampled estimate")
            assert p.info.horizontalScrollBar().maximum() == 0
            require(p.info.source.text(), "Actual rapid travel and contact are unknown")
        no_flat()
        return removal

    def lowering(n, count, cumulative=None, *, kind="feed", select=True):
        if select:
            line(n, kind)
        else:
            selected(n, kind)
        s = v.surface
        assert s.cursor.index == n - 5
        offsets = s.result.offsets
        assert offsets[n-4] - offsets[n-5] == count
        if cumulative is not None:
            close(s.cursor.volume, cumulative, 2e-7)
        if kind == "rapid":
            require(p.info.change.text(), "0 sampled change", "Rapid excluded")
        elif kind == "feed":
            if count:
                require(p.info.change.text(), f"{count} {'center' if count == 1 else 'centers'} lowered")
            else:
                require(p.info.change.text(), "No sampled lowering")
            require(p.info.distances.text(), "Tip to floor", "Edge to side")
            require(p.info.distances.toolTip(), "nominal envelope radius", "Contact and clearance are unknown")
            if p.this_feed.isChecked():
                frame = v.feed_frame
                assert frame is not None and frame.result is s.result
                assert frame.index == v.feed_segment.index == p.index and frame.count == count
                if count == 0:
                    assert frame.sample(PIN) is None
        return s

    def pin_point(key):
        s = v.surface
        point = v._map(s.probe(key)[:3]).toPoint()
        assert s.cell(v, C.QPointF(point)) == key, (key, point)
        return point

    def pin_at(n, before, after, verdict):
        assert v.pin == PIN and p.line == n
        close(v.surface.cursor.heights[PIN], after)
        if n == 13:
            assert v.feed_frame.sample(PIN) is None
        else:
            old, new = v.feed_frame.sample(PIN)
            close(old, before)
            close(new, after)
        require(p.probe.text.text(), verdict, "Depth", "History")

    def details(captions, *, screenshot=None):
        before = state()
        focus(p.evidence_button)

        def inspect(dialog):
            report, = dialog.findChildren(W.QPlainTextEdit)
            assert report.isReadOnly()
            require(report.toPlainText(), *captions)
            if screenshot:
                capture(screenshot, dialog)
            QTest.keyClick(report, Qt.Key_Escape)
            assert not dialog.isVisible()

        # A pointer opens Details after setting an unambiguous offscreen focus owner.
        modal(lambda: click(p.evidence_button), mill_workspace.StudyDetails, inspect)
        wait(p.evidence_button.hasFocus, "Details returns focus to its active owner", 1500)
        assert state() == before

    def fit_captions():
        # Material remembers both choices in the current layout. A new
        # layout opens with Event only. Every other field must be identical.
        before, alternate = state(), state(panes=(False, True))
        assert not p.left_button.isChecked() and not p.side_button.isChecked()
        for w in (1079, 1080, 1189, 1190, 1189, 1190, width):
            owner.resize(w, height)
            QTest.qWait(25)
            assert (owner.width(), owner.height()) == (w, height)
            assert m.review.text() == ("Path review" if w >= 1080 else "Path")
            assert owner.commands.text().startswith("Commands") == (w >= 1190)
            assert owner.close_button.text() == ("Close" if w >= 1190 else "")
            for widget in (m.review, owner.commands, owner.close_button, p.play_button, p.track, p.material_basis):
                fits(widget)
            assert p.material_basis.heightForWidth(p.material_basis.width()) <= p.material_basis.height()
            other = (w < 1190) != (width < 1190)
            assert not p.left_side.isVisible() and p.info.isVisible() == other
            assert state() == (alternate if other else before)
        assert state() == before

    def deferred(export, target, change, *, release_after_compute=False):
        """Let a real worker run with deterministic cancellation or a changed pair."""
        entered, computed, release, exited = Event(), Event(), Event(), Event()
        original = getattr(mill_workspace, export)
        calls = []

        def held(*args, **kwargs):
            calls.append(kwargs)
            entered.set()
            try:
                if release_after_compute:
                    value = original(*args, **kwargs)
                    computed.set()
                    assert release.wait(15)
                    return value
                assert release.wait(15)
                return original(*args, **kwargs)
            finally:
                exited.set()

        try:
            with patch.object(mill_workspace, export, held):
                click(target)
                assert entered.wait(4) and m.job is not None
                token = m.job
                if release_after_compute:
                    wait(computed.is_set, f"{export} completed before releasing a stale reply")
                change(token)
                release.set()
                wait(exited.is_set, f"{export} worker exit")
                wait(lambda: m.job is None, f"{export} worker finished")
                QTest.qWait(25)
        finally:
            release.set()
        assert calls
        return calls

    def paint_median():
        assert not p.timer.isActive()
        with patch.object(v.surface, "legend", wraps=v.surface.legend) as legend:
            image = v.grab().toImage()
            assert not image.isNull() and legend.call_count == 1
            # The shared Stock and Depth legend each has the visible stock swatch.
            color = image.pixelColor(round(16 * image.devicePixelRatio()), round(16 * image.devicePixelRatio()))
            assert color == G.QColor("#96adbf"), color.name()
        samples = []
        for _ in range(9):
            started = perf_counter()
            assert not v.grab().isNull()
            samples.append((perf_counter() - started) * 1000)
        return median(samples)

    def cold_open():
        assert not source.exists() and not companion.exists()
        for name, mode, selection, display_name, pitch in (
            ("paired", MODE, 2923, "depth", 125),
            ("path-only", MODE, 12, "path", 250),
            ("legacy", "xy", 6, "path", 250),
        ):
            path = folder / (name + ".millreview")
            open_review(path)
            ready()
            project = mill_project.load(path)
            assert files.capture() == project
            assert m.editor.source_path is None and m.embedded == project
            assert sha256(project.original).hexdigest() == sha256(project.working).hexdigest() == SOURCE_SHA
            assert m.study.mode == m.profile.currentData() == mode and p.line == selection
            assert p.mode.currentData() == project.page == "working"
            assert p.display.currentData() == display_name and m.study.pitch == pitch
            if name == "paired":
                assert sha256(project.material).hexdigest() == COMPANION_SHA
                grid(.125)
                selected(2923, "feed")
                close(v.surface.cursor.volume, 3.753610597433, 2e-7)
            elif name == "path-only":
                path_only()
                selected(12, "feed")
                assert m.study.removal is project.material is None and not p.retry.isVisible()
                require(p.reason.text(), "no embedded project stock")
            else:
                path_only()
                assert m.study.key == LEGACY["xy"][1] and m.profile.currentText() == LEGACY["xy"][0]
                assert p.problem.line == 6 and p.index == 0 and not p.retry.isVisible()
                assert "Stock unavailable" not in p.reason.text()
            capture(f"cold-{name}")

    try:
        wait(owner.isActiveWindow, "offscreen Mill owner", 1500)
        if originals is None:
            cold_open()
            return

        assert m.editor.session.original is None and not m.review.isEnabled()
        commands({"path review": []})
        copyfile(originals / PROGRAM, source)
        copyfile(originals / COMPANION, companion)
        pick_program(source)
        raw, metadata = source.read_bytes(), companion.read_bytes()
        assert sha256(raw).hexdigest() == SOURCE_SHA and sha256(metadata).hexdigest() == COMPANION_SHA
        assert m.profile.currentData() == MODE and m.profile.currentText() == LABEL
        assert m.pitch.isVisible() and m.pitch.currentData() == 250
        require(m.note.text(), "Programmed endpoints", ASSUMPTION)
        fits(m.note)
        capture("program-fresh")
        focus(m.run_button)
        started = perf_counter()
        commands({"path review": [m.review]}, activate="keyboard", keyboard=width == 1024)
        ready()
        default_seconds = perf_counter() - started

        assert m.study.original is m.study.working and m.study.material == metadata
        assert p.problem is None and p.run.review.state.ended
        selected(5, "state")
        assert Counter(e.kind for e in p.events) == {"state": 2, "rapid": 119, "feed": 4034, "end": 1}
        assert sum(e.kind == "feed" and e.start_mm == e.end_mm for e in p.events) == 418
        toggle_panes(True)
        if p.display.currentData() != "path":
            display("path")
        line(6, "state")
        declaration = p.events[1]
        assert declaration.start_mm is declaration.end_mm is v.point is None
        require(p.scope.text(), "L6", LABEL, ASSUMPTION)
        require(p.info.link.text(), "No position yet")
        capture("path-g64")
        first = line(7, "rapid")
        assert first.start_mm is None and first.end_mm == (0., 0., 0.)
        require(p.info.alert.text(), "approach is unknown")
        line(4160, "end")
        require(p.scope.text(), "4,153 / 4,153 moves")
        capture("path-complete")
        assert p.path_metrics.isVisible() and p.path_metrics.isEnabled()
        line(12, "feed")
        pose = camera()
        display("stock", keyboard=True)
        selected(12, "feed")
        assert camera() == pose
        removal = grid(.25)
        assert removal.stock.lo == LOW and removal.stock.hi == HIGH
        toggle_panes(True)
        wide_paint = paint_median()
        for n in (7, 10):
            lowering(n, 0, 0., kind="rapid")
            assert v.point[2] < HIGH[2]
        capture("stock-rapid-excluded")
        lowering(11, 1, .001435234075)
        lowering(12, 2, .010147570213)
        require(p.info.distances.text(), "+0.4207 mm", "+0.8552 mm")
        click(p.cameras["XY"])
        click(p.cameras["Fit"])
        pose = camera()
        no_commands = {"compare rapid": [], "review rapids": [], "compare spacing": [],
                       "set stock": [], "coverage": [], "details": [p.evidence_button]}
        focus(v)
        before = state()
        commands(no_commands, keyboard=width == 1024)
        assert state() == before
        # Main window activation is restored explicitly for the next offscreen shortcut.
        focus(v)
        commands({"this feed": [p.this_feed]}, activate="keyboard" if width == 1024 else "pointer",
                 keyboard=width == 1024)
        assert p.this_feed.isChecked() and p.feed_legend.isVisible() and v.feed_active
        assert camera() == pose and not p.timer.isActive()
        capture("stock-l12-this-feed")
        QTest.mouseClick(v, Qt.LeftButton, pos=pin_point(PIN))
        pin_at(12, FIRST_Z, SLOPED_Z, "Deeper this feed")
        close(v.feed_frame.sample(542)[1], .203149334148)
        require(p.info.change.accessibleDescription(), "Event 8, line 12, visit 1, leg 1", "Source units inches")
        capture("stock-l12-pinned")
        focus(v)
        QTest.keyClick(v, Qt.Key_Right)
        lowering(13, 0, .010147570213, select=False)
        pin_at(13, SLOPED_Z, SLOPED_Z, "Unchanged this feed")
        capture("stock-l13-zero")
        QTest.keyClick(v, Qt.Key_Right)
        selected(14, "feed")
        pin_at(14, SLOPED_Z, LATER_Z, "Deeper this feed")
        capture("stock-l14-pinned")
        QTest.keyClick(v, Qt.Key_Left)
        QTest.keyClick(v, Qt.Key_Left)
        lowering(12, 2, .010147570213, select=False)
        pin_at(12, FIRST_Z, SLOPED_Z, "Deeper this feed")
        capture("stock-l12-repeated")
        QTest.keyClick(v, Qt.Key_Left)
        lowering(11, 1, .001435234075, select=False)
        pin_at(11, .25, FIRST_Z, "First lowering")
        QTest.keyClick(v, Qt.Key_Right)
        QTest.keyClick(v, Qt.Key_Right, Qt.ShiftModifier)
        assert v.pin == PIN + 1 and p.line == 12
        QTest.keyClick(v, Qt.Key_Left, Qt.ShiftModifier)
        assert v.pin == PIN and p.line == 12
        QTest.keyClick(v, Qt.Key_Backspace)
        assert v.pin is None
        handle = owner.windowHandle()
        QTest.mouseMove(handle, v.mapTo(owner, v.rect().center()))
        QTest.mouseMove(handle, v.mapTo(owner, pin_point(PIN)))
        wait(lambda: v.surface.cell(v, v.probe_pos) == PIN, "offscreen sample hover", 1500)
        QTest.keyClick(v, Qt.Key_P)
        pin_at(12, FIRST_Z, SLOPED_Z, "Deeper this feed")

        toggle_panes(False)
        assert v.width() >= 640
        grid(.25)
        selected(12, "feed")
        fits(p.feed_legend)
        assert v.pin == PIN and v.feed_frame.count == 2
        capture("stock-l12-panes-closed")
        fit_captions()
        toggle_panes(True)
        click(p.cameras["XZ"])
        selected(12, "feed")
        assert v.pin == PIN and p.cameras["XZ"].isChecked() and v.is_section()
        assert not p.this_feed.isChecked()
        capture("stock-l12-section")
        require(v.surface.section_info, "Y ", "mm")
        click(p.cameras["XY"])
        click(p.this_feed)
        assert p.this_feed.isChecked()
        display("depth")
        selected(12, "feed")
        assert v.pin == PIN
        for n, count in ((2921, 6), (2922, 0), (2923, 4)):
            lowering(n, count, 3.790354598319 if n == 2923 else None)
        capture("depth-l2923")
        details((LABEL, ASSUMPTION, SOURCE_SHA, COMPANION_SHA, COMPANION.name,
                 "Conical cutter", "upright", "2 mm modeled axial height", "66 × 21 cell centers",
                 "Feed-only sampled estimate", "rapid endpoints are below the blank top",
                 "holder and reach remain unassessed", str(LOW), str(HIGH)), screenshot="details")
        display("stock")
        click(p.cameras["Iso"])
        lowering(4160, 0, PINNED_GRIDS[.25][3], kind="end")
        assert sum(z < HIGH[2] for z in v.surface.cursor.heights) == PINNED_GRIDS[.25][2]
        capture("stock-final-iso")
        end_paint = paint_median()

        click(p.cameras["XY"])
        lowering(12, 2, .010147570213)
        click(p.this_feed)
        assert p.this_feed.isChecked()
        QTest.mouseClick(v, Qt.LeftButton, pos=pin_point(PIN))
        before = state()
        assert p.finer.isEnabled()

        def cancel_refine(token):
            assert p.finer.text() == "Cancel refinement" and p.refining
            assert v.surface.result is removal
            click(p.finer)
            assert token.is_set() and m.job is None

        deferred("refine", p.finer, cancel_refine, release_after_compute=True)
        assert state() == before
        require(p.context.text(), "Refinement cancelled", "Previous grid retained")
        capture("refine-cancelled")

        def refuse_refine(*args, **kwargs):
            raise ValueError("Test-only stock calculation refusal")

        with patch.object(mill_workspace, "refine", refuse_refine):
            click(p.finer)
            ready()
        assert state() == before
        require(p.context.text(), "Test-only stock calculation refusal", "Previous result retained")
        capture("refine-refused")

        started = perf_counter()
        click(p.finer)
        ready()
        refine_seconds = perf_counter() - started
        fine = grid(.125)
        assert fine is not removal and not p.this_feed.isChecked() and v.feed_frame is None
        selected(12, "feed")
        # Center (14, 7) falls in fine cell (29, 14) on the 132 × 41 grid.
        assert v.pin == 14 * 132 + 29 and camera() == before[-2]
        assert not p.finer.isEnabled() and p.finer.isVisible() and p.finer.text() == "Finest grid"
        click(p.this_feed)
        old, new = v.feed_frame.sample(2008)
        close(old, .163116613098)
        close(new, -.002365383407)
        capture("refined-l12")
        focus(v)
        QTest.keyClick(v, Qt.Key_Right)
        selected(13, "feed")
        assert v.feed_frame.sample(2008) is None
        close(v.surface.cursor.heights[2008], new)
        commands({"finest grid": [], "set stock": []}, keyboard=False)
        display("depth")
        line(2923, "feed")
        paired_review = save("paired")
        project = mill_project.load(paired_review)
        assert project.material == metadata and project.pitch == 125 and project.event == 2918

        receipt_path = save("paired-receipt", receipt=True)
        receipt = receipt_path.read_bytes()
        assert len(receipt) < 16384 and b"G64 P" not in receipt and metadata not in receipt
        selection = json.loads(receipt)["selection"]
        assert selection == {"page": "working", "line": 2923, "ordinal": 2919,
                             "occurrence": 1, "leg": 1, "kind": "feed"}, selection

        # Leave Stock while the Commands dialog still holds a row from that state.
        click(p.cameras["XY"])
        if p.this_feed.isChecked():
            click(p.this_feed)
        click(p.play_button)
        assert p.timer.isActive()

        def stale_feed():
            assert not p.timer.isActive()
            p.display.setCurrentIndex(p.display.findData("path"))
            assert not p.this_feed.isVisible()

        focus(v)
        commands({"this feed": [p.this_feed]}, activate="keyboard", stale=stale_feed)
        assert p.display.currentData() == "path" and not p.this_feed.isChecked() and v.feed_frame is None
        display("depth")
        capture("commands-stale-feed-cleared")

        # A syntactically valid review with changed companion bytes still fails pairing.
        altered = metadata + b"\n"
        key = mill_study.content_key(SOURCE_SHA, SOURCE_SHA, MODE, material=altered, pitch=125)
        rejected = folder / "wrong-embedded.millreview"
        rejected.write_bytes(mill_project.encode(replace(project, material=altered, study_key=key)))
        before = state()
        open_review(rejected)
        ready()
        assert state() == before
        require(p.context.text(), "no verified association")
        capture("reopen-refused")

        # The normal editor changes only inert trailing space; published Original still owns the cone.
        line(12, "feed")
        click(p.edit_button)
        editor = m.editor
        span = editor.session.original.lines[11]
        editor.editor.setText(editor.editor.text() + " ")
        click(editor.apply_button)
        assert editor.session.working.data == raw[:span.end] + b" " + raw[span.end:]
        click(m.run_button)
        ready()
        assert m.study.original is not m.study.working and m.study.material == metadata
        path_only()
        require(p.info.source.text(), "Stock is bound to the original program", ASSUMPTION)
        capture("edited-working-path")
        combo(p.mode, "original")
        display("stock")
        assert p.run is m.study.original and v.surface.result.stock.shape == "conical"
        line(12, "feed")
        capture("edited-original-stock")
        click(m.program)
        click(editor.undo_button)
        assert editor.session.original is editor.session.working and not editor.dirty()

        # Open exact program with missing sibling, then cancel/retry and refuse a stale sibling.
        assert companion.read_bytes() == metadata
        companion.unlink()
        pick_program(source)
        assert m.profile.currentData() == MODE
        click(m.run_button)
        ready()
        path_only()
        assert m.study.removal is None and len(p.events) == 4156
        require(p.reason.text(), "Stock unavailable", "next to its published project")
        selected(5, "state")
        line(7, "rapid")
        line(12, "feed")
        assert p.retry.isVisible() and entries("recheck files") == [p.retry]
        capture("missing-companion")
        save("path-only")
        copyfile(originals / COMPANION, companion)
        before = state()

        def stop_build(token):
            assert not p.retry.isEnabled() and not m.review.isEnabled()
            m.cancel()
            assert token.is_set()

        calls = deferred("build", p.retry, stop_build)
        assert len(calls) == 1 and calls[0]["material"] == metadata
        assert state() == before, "Cancelled pair must not adopt a fallback"

        def swap_pair(_token):
            # Replace only this test copy with the same pinned bytes in a different inode.
            replacement = companion.with_name("same-companion-bytes")
            copyfile(originals / COMPANION, replacement)
            replacement.replace(companion)

        calls = deferred("build", p.retry, swap_pair, release_after_compute=True)
        assert len(calls) == 1 and calls[0]["material"] == metadata
        assert state() == before, "Stale pair must not adopt a fallback"
        require(p.reason.text(), "changed during assessment", "Previous path retained")
        capture("pair-stale")

        build = mill_workspace.build
        attempts = []

        def refuse_pair(*args, **kwargs):
            attempts.append(kwargs.get("material"))
            if kwargs.get("material"):
                raise mill_study.PairedStockRefused("Test-only paired calculation refusal.")
            return build(*args, **kwargs)

        with patch.object(mill_workspace, "build", refuse_pair):
            click(p.retry)
            ready()
        assert attempts == [metadata, None] and m.study.removal is None
        path_only()
        selected(12, "feed")
        require(p.reason.text(), "Paired tapered stock refused", "Test-only paired calculation refusal")
        capture("pair-refused-fallback")

        # Simulate a changed companion read in memory. The proper bytes on disk stay pinned.
        read = mill_material.read_bounded

        def changed_companion(path, limit):
            content = read(path, limit)
            return content + b"\n" if path == companion else content

        with patch.object(mill_material, "read_bounded", changed_companion):
            click(p.retry)
            ready()
        require(p.reason.text(), "published stock definition changed")
        path_only()
        selected(12, "feed")
        capture("changed-companion")
        click(m.program)
        require(m.note.text(), ASSUMPTION, "published stock definition changed")
        assert m.run_button.text() == "Recheck files"
        click(m.run_button)
        ready()
        assert m.study.removal is not None
        selected(12, "feed")

        # Save the historic mode through the same native commands, with its known key and blocker.
        click(m.program)
        combo(m.profile, "xy")
        click(m.run_button)
        ready()
        assert m.study.key == LEGACY["xy"][1] and m.profile.currentText() == LEGACY["xy"][0]
        assert p.problem.line == 6 and p.line == 6 and p.index == 0
        path_only()
        assert not p.retry.isVisible()
        capture("legacy-blocked")
        save("legacy")
        assert source.read_bytes() == raw and companion.read_bytes() == metadata
        source.unlink()
        companion.unlink()

        print(f"Offscreen V-carve {width} × {height}, default {default_seconds:.3f} s, "
              f"refine {refine_seconds:.3f} s, paused grab median {wide_paint:.2f} ms early Stock "
              f"and {end_paint:.2f} ms final Iso, {len(removal.ids)//4:,} default and "
              f"{len(fine.ids)//4:,} refined ledger writes", flush=True)
    finally:
        m.cancel()
        for widget in (owner, main):
            widget.hide()
            widget.deleteLater()
        C.QCoreApplication.sendPostedEvents(None, C.QEvent.Type.DeferredDelete)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("inputs", type=Path)
    parser.add_argument("--views", type=Path)
    parser.add_argument("--cold-root", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    assert os.environ.get("QT_QPA_PLATFORM") == "offscreen", "Use tools/quiet_check.py"
    inputs = args.inputs.resolve(strict=True)
    views = args.views.resolve() if args.views else None
    cold = args.cold_root
    if cold is None:
        assert Path.home().name.startswith("qcam-check-")
        pins = pinned(inputs)
        if views:
            assert not any(views.is_relative_to(root) for root in (ROOT, inputs.parent))
            views.mkdir(mode=0o700)
    else:
        assert cold == cold.resolve(strict=True) and cold.name.startswith("qcam-vcarve-")
        assert Path.home().resolve() == cold / "cold-home"
        if views:
            assert views.is_dir() and not views.is_relative_to(ROOT) and not views.is_relative_to(inputs.parent)

    runpy.run_path(str(ROOT / "launch.py"))["verify"]()
    from qcam_native.qt_compat import QtWidgets as W

    app = W.QApplication([])
    assert app.platformName() == "offscreen"
    try:
        if cold is not None:
            for width, height in SIZES:
                exercise(app, cold / str(width), width, height, views=views)
            return
        with TemporaryDirectory(prefix="qcam-vcarve-") as temporary:
            scratch = Path(temporary).resolve()
            for width, height in SIZES:
                folder = scratch / str(width)
                folder.mkdir(mode=0o700)
                exercise(app, folder, width, height, originals=inputs, views=views)
            home = scratch / "cold-home"
            home.mkdir(mode=0o700)
            env = dict(os.environ, HOME=str(home), TMPDIR=str(home), XDG_DATA_HOME=str(home),
                       XDG_CACHE_HOME=str(home), XDG_CONFIG_HOME=str(home))
            command = [sys.executable, "-IB", str(Path(__file__).resolve()), str(inputs),
                       "--cold-root", str(scratch)]
            if views:
                command += ["--views", str(views)]
            subprocess.run(command, cwd=ROOT, env=env, check=True, stdin=subprocess.DEVNULL, timeout=90)
    finally:
        app.quit()
        if cold is None:
            assert pinned(inputs) == pins
    for width, _ in SIZES:
        print(f"PASS offscreen V-carve {width}", flush=True)


if __name__ == "__main__":
    main()

"""Exercise the opt-in XY interpretation and temporary stock on pinned public paths."""
import argparse
from dataclasses import replace
from math import isclose
import os
from pathlib import Path
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory, gettempdir
from threading import Event
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT / "launch.py"))["verify"]()
sys.path.insert(0, str(ROOT))

from PySide6.QtTest import QTest
from qcam_core import mill_local_stock as local, mill_project
from qcam_native.mill_local_stock import StockDialog
from qcam_native.mill_workspace import _unequal_radii
from qcam_native.qt_compat import Qt, QtCore as C, QtWidgets as W
from qcam_native.recovery import DraftShelf
from qcam_native.review_window import ReviewWindow
from qcam_native.workspace import MainWindow
from tests.public_mill_arc_stock import CANDIDATES, GOOD, MIXED_BOUNDS, STUDY_KEYS, pinned
from tests.public_workbench import modal, wait
from tests.public_workspace_design import click


def exercise(width, height, inputs, candidates, folder, views):
    window = MainWindow(reader_python=Path(os.environ["QCAM_READER_PYTHON"]),
                        recovery=DraftShelf(folder / "Drafts").new())
    window.resize(width, height)
    window.show()

    def open_window():
        dialog = ReviewWindow(window)
        dialog.setModal(True)
        dialog.resize(width, height)
        dialog.show()
        dialog.activateWindow()
        wait(dialog.isActiveWindow)
        return dialog

    owner = open_window()
    m = owner.mill
    player, files = m.player, m.files

    def present():
        wait(lambda: m.job is None)
        QTest.qWait(30)
        assert player.isVisible() and m.study is player.study and m._current(m.study), m.editor.status.text()
        assert not player.timer.isActive()

    def review(mode, name=None):
        m.show_editor()
        if name:
            assert m.editor.open_path(candidates / CANDIDATES[name][0])
            assert m.profile.currentData() == "explicit"
        index = m.profile.findData(mode)
        assert index >= 0
        m.profile.setCurrentIndex(index)
        assert m.profile.currentData() == mode
        assert m.profile.currentText() == {"xy_end": "Absolute · XY · M30",
                                           "xy": "Absolute · XY", "explicit": "From program"}[mode]
        click(m.run_button)
        present()
        assert m.study.mode == mode

    def capture(name, widget=owner):
        QTest.qWait(45)
        assert widget.isVisible() and widget.width() <= width and widget.height() <= height
        if views:
            file = views / f"{name}-{width}.png"
            assert widget.grab().save(str(file))
            file.chmod(0o600)

    def controls():
        return [b for _, b, _ in owner.actions_here()]

    def visible(widget):
        assert widget.isVisible() and not widget.visibleRegion().isEmpty(), widget.accessibleName()
        origin = widget.mapTo(owner, C.QPoint(0, 0))
        assert owner.rect().contains(C.QRect(origin, widget.size())), widget.accessibleName()

    def details(*phrases):
        def check(dialog):
            report, = dialog.findChildren(W.QPlainTextEdit)
            text = report.toPlainText().casefold()
            assert all(t.casefold() in text for t in phrases), (phrases, text[:640])
            QTest.keyClick(report, Qt.Key_Escape)
        modal(lambda: click(player.evidence_button), check)

    def submit(dialog):
        assert isinstance(dialog, StockDialog)
        box = dialog.interpolate
        assert box.isVisible() and not box.isChecked() and not dialog.preview.isEnabled()
        assert box.text() == "Include interpolated XY arcs"
        assert "radii change" in box.accessibleDescription()
        lo, hi, diameter = MIXED_BOUNDS
        for field, value in zip((*dialog.minimum, *dialog.maximum, dialog.diameter), (*lo, *hi, diameter),
                                strict=True):
            assert field.hasFocus(), field.accessibleName()
            QTest.keyClicks(field, str(value))
            QTest.keyClick(field, Qt.Key_Tab)
        assert dialog.spacing.hasFocus() and dialog.spacing.currentData() == 250
        assert "48 × 48" in dialog.grid_summary.text()
        assert not dialog.preview.isEnabled()
        QTest.keyClick(dialog.spacing, Qt.Key_Tab)
        assert box.hasFocus()
        QTest.keyClick(box, Qt.Key_Return)
        assert dialog.isVisible() and not dialog.preview.isEnabled()
        QTest.keyClick(box, Qt.Key_Space)
        assert dialog.preview.isEnabled() and box.isChecked()
        QTest.keyClick(box, Qt.Key_Space)
        assert not box.isChecked() and not dialog.preview.isEnabled()
        QTest.keyClick(box, Qt.Key_Space)
        capture("interpolation", dialog)
        QTest.keyClick(box, Qt.Key_Return)
        assert not dialog.isVisible()

    def at(line, expected=None):
        player.seek(line - 1)
        QTest.qWait(15)
        assert player.index == line - 1 and player.line == line
        assert player.temporary.isVisible() and player.temporary.text() == "Temporary · Interpolated XY"
        assert player.view.surface.result is player.local_preview.removal and player.local_visible
        if expected is not None:
            assert isclose(player.view.surface.cursor.volume, expected, abs_tol=1e-8)
        if line in (5, 6, 7, 17, 18):
            assert player.info.title.text() == "Arc feed"
            expected_direction = "Clockwise" if line >= 17 else "Counterclockwise"
            text = player.info.arc.text()
            assert expected_direction in player.info.link.text() and "°" in player.info.link.text()
            assert expected_direction in player.track.accessibleDescription()
            assert "Radius" in text and "→" in text, text
            assert player.view.feed_marker and player.view.point == player.events[line-1].end_mm
            assert player.info.axis_caption.text() == "ENDPOINT"
            assert "Interpolated XY" in player.track.accessibleDescription()
        if player.left_button.isChecked():
            row = player.lines.visualRect(player.lines.currentIndex())
            assert row.isValid() and 0 <= row.top() <= row.bottom() < player.lines.viewport().height()

    def reopen(destination, project):
        fresh = open_window()
        try:
            mill = fresh.mill
            assert mill.files.open_path(destination)
            wait(lambda: mill.job is None)
            recovered = mill.player
            assert mill.study.mode == mill.profile.currentData() == "xy_end"
            assert recovered.isVisible() and recovered.index == 5 and recovered.line == 6
            assert mill.files.capture() == project and recovered.display.currentData() == "path"
            assert not recovered.timer.isActive() and not recovered.temporary.isVisible()
            assert recovered.local_preview is None and recovered.view.surface is None
            assert recovered.local_stock.isVisible()
            capture("reopened", fresh)
        finally:
            fresh.hide()
            fresh.deleteLater()
            owner.activateWindow()

    try:
        review("explicit", "H")
        assert m.study.key == STUDY_KEYS["explicit"] and player.problem.line == 2
        assert player.local_stock not in controls()
        review("xy")
        assert m.study.key == STUDY_KEYS["xy"] and player.problem.line == 20
        assert player.local_stock not in controls()
        details("Stopped at line 20", "Temporary stock unavailable")
        capture("previous-profile")
        review("xy_end")
        assert m.study.key == STUDY_KEYS["xy_end"] and not player.problem
        assert len(player.events) == 20 and player.events[-1].kind == "end"
        assert _unequal_radii(m.study.working) and _unequal_radii(replace(m.study.working, plot=None))
        assert controls().count(player.local_stock) == 1
        for button in (player.left_button, player.side_button):
            if not button.isChecked():
                click(button)
        player.seek(5)
        player.pace.setCurrentIndex(player.pace.findData(1))
        click(player.cameras["XY"])
        assert player.cameras["XY"].isChecked() and player.pace.currentData() == 1
        assert player.left_side.isVisible() and player.info.isVisible()
        capture("path")
        assert not m.preview_stock(local.Setup(*MIXED_BOUNDS))
        assert m.job is None and player.local_preview is None
        modal(lambda: click(player.local_stock), submit)
        present()
        old = player.local_preview
        assert old and old.setup == local.Setup(*MIXED_BOUNDS, interpolate_xy=True)
        assert player.index == 5 and player.line == 6 and player.cameras["XY"].isChecked()
        assert player.pace.currentData() == 1 and not player.timer.isActive()
        if not player.left_button.isChecked():
            click(player.left_button)
        at(6, 25.625)
        assert player.info.axis_caption.isVisible()
        assert player.info.link.visibleRegion().boundingRect() == player.info.link.rect()
        capture("stock-xy")
        at(17, 80.3446924102)
        capture("later-xy")
        at(6, 25.625)
        click(player.left_button)
        click(player.cameras["Iso"])
        assert "4 centers lowered" in player.info.change.text()
        capture("short-arc")
        details("Temporary · Interpolated XY", "Radius varies linearly", "Standalone M30", "unknown",
                "Grid 48 × 48 centers", "Working arcs 5")
        for line, volume in ((5, 25.375), (7, 34.6875), (17, 80.3446924102), (18, 84.2778174102),
                             (20, 85.9634424102), (6, 25.625)):
            at(line, volume)
            if line in (5, 17, 20):
                capture(f"line-{line}")

        click(player.display.buttons["depth"])
        click(player.cameras["XY"])
        for button in (player.side_button, player.left_button):
            if button.isChecked():
                click(button)
        at(6, 25.625)
        capture("depth")
        assert not player.info.isVisible() and not player.left_side.isVisible()
        at(17, 80.3446924102)
        capture("later-depth")
        at(6, 25.625)
        for w in (1079, 1080, 1109, 1110, 1189, 1190, width):
            owner.resize(w, height)
            QTest.qWait(35)
            assert owner.width() == w and owner.height() == height
            for item in (player.temporary, player.local_stock, player.track, player.play_button):
                visible(item)
            assert player.temporary.fontMetrics().horizontalAdvance(player.temporary.text()) <= player.temporary.width()
            assert player.view.width() >= 450
            at(6, 25.625)

        # Hide the active estimate on the original path, then recover the same paused view.
        player.mode.setCurrentIndex(player.mode.findData("original"))
        QTest.qWait(25)
        assert not player.temporary.isVisible() and player.view.surface is None
        assert player.local_stock not in controls()
        player.mode.setCurrentIndex(player.mode.findData("working"))
        QTest.qWait(25)
        assert player.display.currentData() == "depth" and player.local_preview is old
        at(6, 25.625)
        click(player.display.buttons["stock"])

        # Pin a center first lowered at the short arc and step to its cut from either side.
        removal = old.removal
        cells = memoryview(removal.ids).cast("I")
        cell = cells[removal.offsets[5]]
        history = removal.history(cell)
        assert history[0] == (5, 1., 0.)
        view = player.view
        view.pin_cell(cell)
        at(6, 25.625)
        assert player.probe.isVisible() and "L6" in player.probe.text.text()
        assert player.info.axis_caption.isVisible() and view.pin == cell
        at(5, 25.375)
        assert player.probe.text.text().splitlines()[-1].startswith("0 of ")
        click(player.probe.buttons["next"])
        assert player.index == 5 and player.line == 6 and "L6" in player.probe.text.text()
        assert player.info.axis_caption.isVisible() and view.pin == cell
        capture("pinned")

        # A completed job may already have sent the result when cancellation wins.
        queued = Event()
        replies = []

        def emitted(token, value, error):
            replies.append((token, value, error))
            queued.set()

        other = local.Setup(*MIXED_BOUNDS, 1000, interpolate_xy=True)
        saved_pose = view.yaw, view.pitch, view.zoom, C.QPointF(view.pan)
        m.stock_finished.connect(emitted, Qt.DirectConnection)
        try:
            assert m.preview_stock(other)
            token = m.job
            assert queued.wait(8) and m.job is token
            assert len(replies) == 1 and replies[0][0] is token and replies[0][2] == ""
            assert replies[0][1].setup == other and replies[0][1].key != old.key
            # No processEvents between the worker-side barrier and the Escape action.
            QTest.keyClick(owner, Qt.Key_Escape)
            assert token.is_set() and not m.previewing_stock and owner.isVisible()
            QTest.qWait(80)
        finally:
            m.stock_finished.disconnect(emitted)
        assert player.local_preview is old and view.surface.result is old.removal
        assert player.index == 5 and player.line == 6 and view.pin == cell
        assert (view.yaw, view.pitch, view.zoom, view.pan) == saved_pose
        click(player.dismiss_stock)
        click(player.probe.clear)
        assert view.pin is None and player.info.axis_caption.isVisible()

        # A genuine result arriving after cancellation cannot replace the accepted estimate.
        delivered, release, ready = Event(), Event(), Event()
        solve = local.solve

        def deferred(*args, **kwargs):
            result = solve(*args, **kwargs)
            ready.set()
            assert release.wait(8)
            delivered.set()
            return result

        try:
            with patch.object(local, "solve", deferred):
                other = local.Setup(*MIXED_BOUNDS, 1000, interpolate_xy=True)
                assert m.preview_stock(other) and ready.wait(6)
                assert player.local_stock not in controls() and player.cancel_preview in controls()
                click(player.cancel_preview)
                assert m.job is None and not m.previewing_stock
                release.set()
                assert delivered.wait(3)
        finally:
            release.set()
        QTest.qWait(80)
        assert player.local_preview is old and player.view.surface.result is old.removal
        at(6, 25.625)
        click(player.dismiss_stock)

        # Saving a review records the new profile and path position only.
        saved = files.capture()
        dest, receipt = folder / "mixed.millreview", folder / "receipt.json"
        assert files.save_path(dest, files.disclosure().pin)
        assert files.save_path(receipt, files.disclosure(receipt=True).pin, receipt=True)
        assert files.verify_path(receipt)
        assert mill_project.load(dest) == saved
        assert saved.line == 6 and saved.event == 5 and saved.mode == "xy_end"
        assert saved.display == "path" and saved.material is None
        for path in (dest, receipt):
            data = path.read_bytes()
            assert all(x not in data for x in (old.key.encode("ascii"), b"interpolate_xy", b"25.625", b"48 x 48"))
        reopen(dest, saved)
        assert player.local_preview is old

        def clear(dialog):
            assert dialog.interpolate.isChecked() and dialog.preview.isEnabled()
            click(dialog.clear)

        modal(lambda: click(player.local_stock), clear)
        assert player.local_preview is None and not player.temporary.isVisible()

        def cleared(dialog):
            assert not dialog.interpolate.isChecked() and not dialog.preview.isEnabled()
            QTest.keyClick(dialog, Qt.Key_Escape)

        modal(lambda: click(player.local_stock), cleared)
        assert player.line == 6 and player.index == 5
        review("xy_end", "J")
        assert not m.study.working.review.state.ended
        assert player.local_stock not in controls() and not player.local_stock.isVisible()
        assert not m.preview_stock(old.setup)
        details("No supported end marker", "Temporary stock unavailable")
        capture("missing-end")

        # The unedited public file has a separate, digest-paired endpoint record.
        def paired_arc(variant):
            path = inputs / GOOD / f"good-arc.{variant}.center-format.ngc"
            m.show_editor()
            assert m.editor.open_path(path) and m.profile.currentData() == "xy"
            click(m.run_button)
            present()
            assert m.study.alignment.complete and m.record == path.with_suffix(".ngc.expected").read_bytes()
            assert player.local_preview is None and player.local_stock in controls()
            player.seek(3)
            assert player.line == 4 and player.events[3].kind == "arc"

        paired_arc("small.metric")
        setup = local.Setup((-2, -2, -1), (52, 28, 1), 2, 125, interpolate_xy=True)
        assert m.preview_stock(setup)
        present()
        active = player.local_preview
        assert player.view.surface.result is active.removal
        assert player.view.surface.cursor.volume == 160.328125
        assert "10,261 centers lowered" in player.info.change.text()
        details("Grid 432 × 240 centers", "Working arcs 1", "Published LinuxCNC")
        capture("semicircle")
        player.mode.setCurrentIndex(player.mode.findData("record"))
        player.seek(1)
        QTest.qWait(35)
        assert player.ref_mode and player.events[1].record == 10 and player.line == 2
        assert player.local_preview is active and player.view.surface is None
        assert not player.temporary.isVisible() and not player.info.removed.isVisible()
        assert player.local_stock not in controls() and not m.preview_stock(setup)
        capture("record")
        player.mode.setCurrentIndex(player.mode.findData("working"))
        QTest.qWait(35)
        assert player.index == 3 and player.line == 4 and not player.ref_mode
        assert player.local_preview is active and player.view.surface.result is active.removal
        assert player.view.surface.cursor.volume == 160.328125 and player.temporary.isVisible()

        tiny = local.Setup((0, 0, 0), (.01, .01, .01), .01, 125, interpolate_xy=True)
        for positive in (False, True):
            if positive:
                paired_arc("big.metric")
            assert m.preview_stock(tiny)
            present()
            assert player.view.surface.result.columns == player.view.surface.result.rows == 1
            assert player.index == 3 and player.line == 4
            if positive:
                assert isclose(player.view.surface.cursor.volume, .000001, abs_tol=1e-14)
                assert "1 center lowered" in player.info.change.text()
                for output in (player.info.removed.text(), player.info.change.text(), player.scope.text()):
                    assert "< 0.0001" in output, output
            else:
                assert player.view.surface.cursor.volume == 0.
                assert player.info.change.text() == "No sampled lowering"
                assert "≈ 0.00" in player.info.removed.text() and "<" not in player.info.removed.text()
            capture("tiny-positive" if positive else "tiny-zero")
    finally:
        m.cancel_stock_preview()
        for target in (owner, window):
            target.hide()
            target.deleteLater()
        W.QApplication.processEvents()
    print("PASS offscreen arc stock", width, height, "consent, event history, stop, reopen and layout", flush=True)


def cold_reopen(folder, candidates):
    # This entry is solely for the private child the offscreen driver starts below.
    assert folder.is_absolute() and folder.resolve(strict=True) == folder
    assert folder.name.startswith("qcam-arc-controls-") and not folder.is_relative_to(ROOT)
    assert Path.home().resolve() == Path(gettempdir()).resolve() == folder / "cold-home"
    saved = folder / "1024" / "mixed.millreview"
    for path in (folder, folder / "cold-home", saved.parent, saved):
        info = path.lstat()
        assert info.st_uid == os.geteuid() and not path.is_symlink()
        if path == saved:
            assert path.is_file() and info.st_mode & 0o777 == 0o600 and info.st_nlink == 1
        else:
            assert path.is_dir() and info.st_mode & 0o777 == 0o700
    project = mill_project.load(saved)
    assert project.original == project.working == (candidates / CANDIDATES["H"][0]).read_bytes()
    assert project.mode == "xy_end" and project.page == "working" and project.material is None
    assert (project.event, project.line, project.display) == (5, 6, "path")
    window = MainWindow(reader_python=Path(os.environ["QCAM_READER_PYTHON"]),
                        recovery=DraftShelf(Path.home() / "Drafts").new())
    window.resize(1024, 680)
    window.show()
    owner = ReviewWindow(window)
    owner.setModal(True)
    owner.resize(1024, 680)
    owner.show()
    owner.activateWindow()
    wait(owner.isActiveWindow)
    m = owner.mill
    p = m.player
    try:
        assert m.files.open_path(saved)
        wait(lambda: m.job is None)
        assert p.isVisible() and p.mode.currentData() == "working" and p.display.currentData() == "path"
        assert (p.index, p.line, p.track.value(), p.events[p.index].kind) == (5, 6, 5, "arc")
        assert p.local_preview is p.surface is p.view.surface is None
        assert not p.temporary.isVisible() and not p.timer.isActive() and not p.info.removed.isVisible()
        assert m.files.capture() == project and not m.editor.dirty() and p.local_stock.isVisible()

        def unconfirmed(dialog):
            assert isinstance(dialog, StockDialog) and not dialog.interpolate.isChecked()
            assert not dialog.preview.isEnabled() and not dialog.clear.isEnabled()
            assert all(not field.text() for field in (*dialog.minimum, *dialog.maximum, dialog.diameter))
            QTest.keyClick(dialog, Qt.Key_Escape)

        modal(lambda: click(p.local_stock), unconfirmed)
        assert p.local_preview is None and m.files.capture() == mill_project.load(saved) == project
    finally:
        m.cancel_stock_preview()
        for widget in (owner, window):
            widget.hide()
            widget.deleteLater()
        W.QApplication.processEvents()
    print("PASS cold mixed path restored event 6 with no temporary stock and unchecked consent", flush=True)


def cold_process(inputs, candidates, folder):
    home = folder / "cold-home"
    home.mkdir(mode=0o700)
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", QCAM_PYTHON=sys.executable,
               HOME=str(home), TMPDIR=str(home), XDG_DATA_HOME=str(home),
               XDG_CACHE_HOME=str(home), XDG_CONFIG_HOME=str(home))
    subprocess.run([sys.executable, "-IB", str(Path(__file__).resolve()), inputs, candidates,
                    "--cold-root", folder], cwd=ROOT, env=env, check=True,
                   stdin=subprocess.DEVNULL, timeout=40)


def main():
    assert os.environ.get("QT_QPA_PLATFORM") == "offscreen"
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("public_mill", type=Path)
    parser.add_argument("arc_candidates", type=Path)
    parser.add_argument("--cold-root", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--views", type=Path)
    args = parser.parse_args()
    inputs = args.public_mill.resolve(strict=True)
    candidates = args.arc_candidates.resolve(strict=True)
    if args.cold_root:
        assert args.views is None
    else:
        assert Path.home().name.startswith("qcam-check-")
    views = args.views.resolve() if args.views else None
    if views:
        assert not any(views.is_relative_to(path) for path in (ROOT, inputs, candidates))
        views.mkdir(mode=0o700)

    pins = pinned(inputs, candidates)
    app = W.QApplication([])
    assert app.platformName() == "offscreen"
    try:
        if args.cold_root:
            cold_reopen(args.cold_root, candidates)
            return
        with TemporaryDirectory(prefix="qcam-arc-controls-") as folder:
            for width, height in ((1024, 680), (1440, 900)):
                run = Path(folder).resolve() / str(width)
                run.mkdir(mode=0o700)
                exercise(width, height, inputs, candidates, run, views)
            cold_process(inputs, candidates, Path(folder).resolve())
    finally:
        C.QCoreApplication.sendPostedEvents(None, C.QEvent.Type.DeferredDelete)
        app.quit()
        assert pinned(inputs, candidates) == pins


if __name__ == "__main__":
    main()

"""Exercise the sealed, temporary CAM stock comparison with pinned originals."""
import argparse
from hashlib import sha256
import os
from pathlib import Path
import re
import runpy
import sys
from tempfile import TemporaryDirectory
from threading import Event, get_ident
from time import monotonic
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT / "launch.py"))["verify"]()
sys.path.insert(0, str(ROOT))

from PySide6.QtTest import QTest
from qcam_core import part, setup_project, stock_comparison as measure_stock
from qcam_core.review_brief import encode
from qcam_native import stock_comparison
from qcam_native.navigation import CommandDialog, enabled
from qcam_native.qt_compat import Qt, QtCore as C, QtWidgets as W
from qcam_native.recovery import DraftShelf
from qcam_native.workspace import MainWindow
from tests.public_cutters import FILES
from tests.public_library_set import modal_run
from tests.public_stock import PLATES
from tests.public_stock_comparison import (
    GEOMETRIES, PARTIAL_VOLUMES, REVERSE, REVERSE_VOLUMES, SHIFT, near, verify_plates,
)

SIZES = ((1024, 680), (1440, 900))
QUERIES = ("compare stock", "STEP excess", "shortfall")
COPENHAGEN = "Copenhagen.tools"
ALTERNATE = "Carbide3D.json"
CAVEAT = "Registration and physical blank unverified"
DIALOG = stock_comparison.StockComparisonDialog


def wait(predicate, description):
    deadline = monotonic() + 25
    while not predicate():
        assert monotonic() < deadline, description
        QTest.qWait(20)


def click(control):
    assert control.isVisible() and control.isEnabled(), control.accessibleName()
    QTest.mouseClick(control, Qt.LeftButton)
    QTest.qWait(30)


def texts(widget, attribute="text"):
    return tuple(getattr(label, attribute)() for label in widget.findChildren(W.QLabel)
                 if label.isVisible())


def displayed(text, expected):
    match = re.search(r"([0-9][\d,]*(?:\.\d+)?)\s*mm³", text)
    assert match, text
    digits = len(match[1].partition(".")[2])
    assert abs(float(match[1].replace(",", "")) - expected) <= .5 * 10**-digits, text


class Check:
    def __init__(self, window, shelf, plates, libraries, views):
        self.w, self.sim = window, window.simulation
        self.shelf, self.plates, self.libraries, self.views = shelf, plates, libraries, views

    def capture(self, widget, name):
        QTest.qWait(35)
        if self.views:
            assert widget.grab().save(str(self.views / f"{name}-{self.w.width()}.png"))

    def focus(self, widget):
        self.w.activateWindow()
        widget.setFocus()
        wait(lambda: widget.hasFocus(), "Offscreen test focus did not settle")

    def focus_return(self, path):
        w, control = self.w, self.sim.stock_compare
        QTest.qWait(35)
        focused = W.QApplication.focusWidget()
        actual = focused.accessibleName() if focused else "none"
        active = W.QApplication.activeWindow() is w
        print(f"Offscreen focus {w.width()} {path}: {actual} (workspace active: {active})",
              flush=True)
        if active:
            assert focused is control, actual
        # Future independent input may arrange offscreen focus after recording it.

    def load(self, index):
        w, sim = self.w, self.sim
        assert w.open_path(self.plates[index], preview=True), w.alert.text()
        wait(lambda: not w.job, "Public STEP could not be loaded")
        assert w.doc.primary.key == PLATES[index][0]
        assert w.doc.primary.index.geometry_digest == GEOMETRIES[index]
        assert sim.active and sim.source is w.doc.primary and sim.view.study is sim.study
        assert sim.study.library is sim.library and sim.library.sha256 == FILES[COPENHAGEN][0]
        count = (69, 21)[index]
        assert len(sim.study.choices) == count
        assert sim.progress.value() == count and sim.progress.maximum() == count
        assert all(choice.tool is not None and not choice.partial for choice in sim.study.choices)
        sim.pause()
        sim.slider.setValue(375)
        click(sim.buttons[0])
        click(sim.stock_view.cameras["Plan"])
        assert sim.stock_view.plan == "YZ" and sim.stock_view.cameras["Plan"].isChecked()
        assert sim.slider.value() == 375 and sim.current() == 0
        assert sim.number.text() == f"1 of {count}"
        assert sim.panel.isVisible() and w.inspector_button.isChecked()

    def snapshot(self):
        w, sim = self.w, self.sim
        assert not sim.timer.isActive() and not sim.motion.timer.isActive() and not w.job
        drafts = tuple((file.relative_to(self.shelf.root), sha256(file.read_bytes()).hexdigest())
                       for file in sorted(self.shelf.root.rglob("*")) if file.is_file())
        return (
            id(w.doc), id(w.doc.primary), w.ticket, w.review_epoch, w.generation,
            encode(w.review_document(), w.stock, w.pin), w.dirty, w.draft, w.path, w.file_digest,
            tuple(w.history), tuple(w.redo_history), w.publication, w.local_copy, drafts,
            id(sim.source), id(sim.study), id(sim.view.study), id(sim.library), sim.library.sha256,
            sim.study.choices, tuple((choice.ties, choice.tool.holder_name, choice.tool.holder_issue,
                                      choice.tool.segments, choice.tool.stickout)
                                     for choice in sim.study.choices),
            id(sim.stock), sim.stock, sim.fixture.body, sim.fixture.index,
            sim.motion.spindle, sim.motion.slider.value(), sim.motion.axis.currentIndex(),
            sim.scenes.currentIndex(), sim.current(), sim.slider.value(), sim.number.text(),
            sim.stock_view.camera_pose(), sim.view.camera_pose(),
            w.inspector_button.isChecked(), sim.panel.isVisible(),
            w.pages.currentWidget(), w.mode, sim.link.server, w.review_access.server,
            sim.panel.findChild(W.QScrollArea).verticalScrollBar().value(),
        )

    def entry(self, commands, query, present):
        assert isinstance(commands, CommandDialog)
        commands.query.clear()
        QTest.keyClicks(commands.query, query)
        entries = [commands.entries[commands.results.item(i).data(Qt.UserRole)]
                   for i in range(commands.results.count())]
        if present:
            assert len(entries) == 1, (query, entries)
            title, control, group = entries[0]
            assert "Compare stock…" in title and control is self.sim.stock_compare and group == "CAM"
        else:
            assert not entries, (query, entries)

    def commands(self, *, open_stock=None, present=True, invalidate=None, keyboard=True):
        w, sim = self.w, self.sim

        def inspect(commands):
            assert commands.query.hasFocus()
            for query in QUERIES:
                self.entry(commands, query, present)
            if open_stock or invalidate:
                if invalidate:
                    invalidate()
                QTest.keyClick(commands.query, Qt.Key_Return)
                assert commands.result() == W.QDialog.Accepted
            else:
                QTest.keyClick(commands.query, Qt.Key_Escape)
                assert commands.result() == W.QDialog.Rejected

        def trigger():
            if keyboard:
                focus = sim.stock_view if sim.stock_view.isVisible() else w.commands
                self.focus(focus)
                QTest.keyClick(focus, Qt.Key_K, Qt.ControlModifier)
            else:
                click(w.commands)

        steps = [(CommandDialog, inspect)]
        if open_stock:
            steps.append((DIALOG, open_stock))
        modal_run(trigger, *steps)

    def absent(self):
        assert self.sim.stock_compare not in [control for _, control, _ in enabled(self.w)]
        assert stock_comparison.offer(self.sim) is None
        self.commands(present=False, keyboard=False)

    def layout_transition(self):
        w, sim = self.w, self.sim
        size = w.size()
        for width in (1149, 1150):
            w.resize(width, size.height())
            QTest.qWait(30)
            assert w.width() == width
            assert (w.rail.width() < 60) == (width == 1149)
            self.viewbar()
        w.resize(size)
        QTest.qWait(30)
        assert w.size() == size and sim.slider.value() == 375

    def viewbar(self):
        sim = self.sim
        icons = 16 if sim.view_bar.width() >= 820 else 0
        assert all(button.iconSize() == C.QSize(icons, icons) for button in sim.buttons)
        return icons

    def command_states(self):
        w, sim = self.w, self.sim
        button = sim.stock_compare
        click(w.inspector_button)
        assert not button.isVisible()
        hidden_icons = self.viewbar()
        self.absent()
        click(w.inspector_button)
        visible_icons = self.viewbar()
        if w.width() == 1024:
            assert hidden_icons == 16 and visible_icons == 0
        button.setEnabled(False)
        try:
            assert button.isVisible()
            self.absent()
        finally:
            button.setEnabled(True)
        # Exercise real stacked inspector pages without loading the other
        # plate as a physical fixture or spindle.
        scene = sim.scenes.currentIndex()
        panel = sim.panels.currentIndex()
        for mode, inspector in ((4, sim.fixture), (5, sim.motion)):
            sim.scenes.setCurrentIndex(mode)
            sim.panels.setCurrentWidget(inspector)
            assert not button.isVisible()
            self.absent()
        sim.scenes.setCurrentIndex(scene)
        sim.panels.setCurrentIndex(panel)
        click(w.nav["catalog"])
        self.absent()
        click(w.nav["setup"])
        assert sim.start()
        click(sim.buttons[0])
        assert sim.slider.value() == 375

    def choose(self, dialog, path, *, keyboard=False, ready=True):
        expected = self.w._picker_directory()

        def selection(parent, caption, directory, pattern):
            assert parent is dialog and "stock" in caption.lower() and directory == expected
            assert all(suffix in pattern for suffix in ("*.step", "*.stp", "*.STEP", "*.STP"))
            return (str(path) if path else "", "")

        with patch.object(W.QFileDialog, "getOpenFileName", side_effect=selection) as picker:
            if keyboard:
                assert dialog.choose_button.hasFocus()
                QTest.keyClick(dialog.choose_button, Qt.Key_Return)
            else:
                click(dialog.choose_button)
            picker.assert_called_once()
        if ready:
            try:
                wait(lambda: dialog.choose_button.isEnabled() and not dialog.busy, "STEP read did not settle")
            except AssertionError as error:
                task, request = dialog._task, dialog.request
                progress = None if task is None else (
                    task.serial, task.reply.done.is_set(), task.reply.cancel.is_set())
                raise AssertionError((
                    "Stock STEP did not settle", dialog.status.text(), dialog._closed, dialog._stale,
                    dialog._serial, progress, request.position, self.sim.slider.value(),
                    request.owner_epoch, self.sim._stock_comparison_generation.value,
                )) from error

    def identity(self, dialog, part_index, stock_index=None):
        indices = (("Part", part_index),) if stock_index is None else (
            ("Part", part_index), ("Stock", stock_index),
        )
        visible = texts(dialog)
        accessible = texts(dialog, "accessibleName")
        for role, index in indices:
            key = PLATES[index][0]
            name = self.plates[index].name
            assert any(role in text and name in text and key[5:17] in text for text in visible), visible
            match = [text for text in accessible if role in text and key in text and GEOMETRIES[index] in text]
            assert len(match) == 1 and str(self.plates[index].parent) not in match[0], accessible

    def empty(self, dialog, part_index):
        assert dialog.stock is None and not dialog.busy
        assert dialog.comparison is None and dialog.view.result is None
        assert not dialog.compare_button.isEnabled() and not dialog.cancel_button.isVisible()
        assert tuple(field.text() for field in dialog.axes) == ("0", "0", "0")
        assert dialog.view.regions.count() == 1 and dialog.view.regions.itemText(0) == "All"
        assert not any("mm³" in text for text in texts(dialog))
        self.identity(dialog, part_index)
        assert dialog.choose_button.hasFocus()
        self.scope(dialog)

    def scope(self, dialog):
        scope = dialog.scope.text()
        assert dialog.scope.isVisible() and CAVEAT in scope
        assert all(word in scope.casefold() for word in ("temporary", "xyz", "mm", "exported", "axes"))
        for widget in (dialog.scope, dialog.choose_button, *dialog.axes, dialog.compare_button,
                       dialog.view.regions, dialog.close_button):
            bounds = C.QRect(widget.mapTo(dialog, C.QPoint(0, 0)), widget.size())
            assert dialog.rect().contains(bounds), (widget.accessibleName(), bounds, dialog.rect())
        assert dialog.view.width() >= 620 and dialog.view.height() >= 345
        assert dialog.width() < self.w.width() and dialog.height() < self.w.height()

    def measured(self, dialog, expected):
        comparison = dialog.comparison
        assert comparison is not None and dialog.view.result is comparison.difference
        for actual, amount in zip((comparison.shared_mm3, comparison.excess_mm3,
                                   comparison.shortfall_mm3), expected):
            near(actual, amount)
        assert comparison.short
        assert all(label in texts(dialog.view.detail) for label in ("Excess", "Shortfall"))
        totals = [text for text in texts(dialog.view.detail) if "mm³" in text]
        assert len(totals) == 2, totals
        for total, amount in zip(totals, expected[1:]):
            displayed(total, amount)
        shared = [text for text in texts(dialog) if "Shared volume" in text]
        assert len(shared) == 1, shared
        displayed(shared[0], expected[0])
        regions = dialog.view.regions
        added = len(comparison.difference.added)
        removed = len(comparison.difference.removed)
        assert regions.currentIndex() == 0 and added and removed
        assert regions.count() == 1 + added + removed
        assert all(regions.itemText(i).startswith("Excess") for i in range(1, added + 1))
        assert all(regions.itemText(i).startswith("Shortfall") for i in range(added + 1, regions.count()))
        return comparison

    def write_pose(self, dialog, pose):
        for axis, field, coordinate in zip("XYZ", dialog.axes, pose):
            focus = dialog.focusWidget()
            assert focus is not None
            QTest.keyClick(focus, Qt.Key_Tab)
            assert field.hasFocus(), (axis, dialog.focusWidget())
            name = field.accessibleName()
            assert axis in name and "mm" in name
            QTest.keyClick(field, Qt.Key_A, Qt.ControlModifier)
            QTest.keyClicks(field, str(coordinate))
        assert tuple(float(field.text()) for field in dialog.axes) == pose
        assert dialog.comparison is None and not dialog.busy

    def compare(self, dialog, *, keyboard=False):
        if keyboard:
            QTest.keyClick(dialog.focusWidget(), Qt.Key_Tab)
            assert dialog.compare_button.hasFocus()
            QTest.keyClick(dialog.compare_button, Qt.Key_Return)
        else:
            click(dialog.compare_button)
        wait(lambda: not dialog.busy and dialog.compare_button.isEnabled(), "Comparison did not settle")

    def region_views(self, dialog, comparison, name):
        view = dialog.view
        regions = view.regions
        pose = self.snapshot()
        if not dialog.compare_button.hasFocus():
            dialog.compare_button.setFocus()
        QTest.keyClick(dialog.compare_button, Qt.Key_Tab)
        assert regions.hasFocus()
        QTest.keyClick(regions, Qt.Key_Down)
        assert regions.currentIndex() == 1
        self.region_details(view, comparison.difference.added[0], "Excess")
        self.capture(dialog, name + "-excess")
        for _ in comparison.difference.added:
            QTest.keyClick(regions, Qt.Key_Down)
        selected = len(comparison.difference.added) + 1
        assert regions.currentIndex() == selected
        self.region_details(view, comparison.difference.removed[0], "Shortfall")
        QTest.keyClick(regions, Qt.Key_Tab)
        assert view.canvas.hasFocus()
        QTest.keyClick(view.canvas, Qt.Key_4)
        assert view.cameras["YZ"].isChecked()
        QTest.keyClick(view.canvas, Qt.Key_F)
        size = dialog.size()
        dialog.resize(size.width() - 25, size.height() - 20)
        QTest.qWait(55)
        assert regions.currentIndex() == selected and view.cameras["YZ"].isChecked()
        dialog.resize(size)
        self.capture(dialog, name + "-shortfall")
        assert self.snapshot() == pose
        for _ in range(25):
            if dialog.close_button.hasFocus():
                break
            QTest.keyClick(dialog.focusWidget(), Qt.Key_Tab)
        assert dialog.close_button.hasFocus()
        self.scope(dialog)

    @staticmethod
    def region_details(view, component, direction):
        lines = view.faces.toPlainText().splitlines()
        for body, faces, line in zip(("Part", "Stock"),
                                     (component.before_faces, component.after_faces), lines, strict=True):
            assert body in line
            assert re.findall(r"F\d+", line) == [f"F{face + 1}" for face in faces]
        assert any(direction in line and "mm³" in line for line in texts(view.detail))
        assert any("Bounds in model axes" in line for line in texts(view.detail))

    def reject_replacements(self, dialog, comparison, part_index):
        accepted = dialog.stock
        fields = tuple(field.text() for field in dialog.axes)

        def preserved():
            assert dialog.stock is accepted and dialog.comparison is comparison
            assert dialog.view.result is comparison.difference
            assert tuple(field.text() for field in dialog.axes) == fields

        self.choose(dialog, None)
        preserved()
        self.choose(dialog, self.plates[part_index])
        assert "different" in dialog.status.text().casefold()
        preserved()

        def failed_read(path, reader, cancel):
            assert get_ident() != gui_thread and path == self.plates[1 - part_index]
            raise part.PartError("rejected")

        gui_thread = get_ident()
        with patch.object(setup_project, "import_step", side_effect=failed_read) as read:
            self.choose(dialog, self.plates[1 - part_index])
            read.assert_called_once()
        assert "reader" in dialog.status.text().casefold()
        assert "again" in dialog.status.text().casefold()
        preserved()

        field = dialog.axes[0]
        text = field.text()
        field.clear()
        assert dialog.comparison is None and dialog.view.result is None
        assert not dialog.compare_button.isEnabled()
        QTest.keyClicks(field, text)
        assert dialog.compare_button.isEnabled()
        assert dialog.comparison is None and dialog.view.result is None
        assert not dialog.busy
        self.compare(dialog)
        assert dialog.comparison is not None and dialog.comparison.offset == comparison.offset

    def hold_delivery(self, dialog, *, close):
        actual = measure_stock.assess
        started, measured, release, returned = (Event() for _ in range(4))
        cancellation = []
        gui_thread = get_ident()

        def deliver_late(before, after, reader, cancel, *, offset):
            assert get_ident() != gui_thread
            cancellation.append(cancel)
            started.set()
            result = actual(before, after, reader, Event(), offset=offset)
            measured.set()
            assert release.wait(18), "Offscreen test did not release the result"
            returned.set()
            return result

        with patch.object(measure_stock, "assess", side_effect=deliver_late) as worker:
            try:
                click(dialog.compare_button)
                wait(started.is_set, "Stock comparison did not start")
                assert dialog.busy and dialog.cancel_button.isVisible()
                assert not dialog.compare_button.isEnabled() and not dialog.choose_button.isEnabled()
                wait(measured.is_set, "No verified result available for delayed delivery")
                if close:
                    click(dialog.close_button)
                    assert not dialog.isVisible()
                else:
                    QTest.keyClick(dialog, Qt.Key_Escape)
                    assert dialog.isVisible() and not dialog.busy
                    assert "cancel" in dialog.status.text().casefold()
                    assert not dialog.compare_button.isEnabled() and not dialog.choose_button.isEnabled()
                assert cancellation[0].is_set()
                assert stock_comparison.offer(self.sim) is None
                assert not stock_comparison.activate(self.sim, dialog.request)
                dialog.compare_button.click()
                worker.assert_called_once()
            except BaseException:
                release.set()
                raise
            if close:
                return release, returned
            release.set()
            wait(returned.is_set, "Delayed result did not drain")
            wait(dialog.compare_button.isEnabled, "Retry did not become available")
            assert dialog.comparison is None and dialog.view.result is None
            assert dialog.view.regions.count() == 1
        self.compare(dialog)
        assert dialog.comparison is not None

    def stale_command(self, short_part):
        w, sim = self.w, self.sim
        original = stock_comparison.offer(sim)
        assert original is not None

        def switch_and_return():
            if short_part:
                original_study = sim.study
                assert sim.connect_file(self.libraries[ALTERNATE], expected_sha256=FILES[ALTERNATE][0])
                assert sim.library.sha256 == FILES[ALTERNATE][0]
                assert sim.connect_file(self.libraries[COPENHAGEN], expected_sha256=FILES[COPENHAGEN][0])
                assert sim.library.sha256 == FILES[COPENHAGEN][0] and sim.study is not original_study
            else:
                old = sim.slider.value()
                sim.slider.setValue(old + 1)
                sim.slider.setValue(old)

        self.commands(invalidate=switch_and_return)
        assert not stock_comparison.activate(sim, original)
        assert W.QApplication.activeModalWidget() is None
        assert stock_comparison.offer(sim) is not None
        assert w.doc.primary is sim.source

    def scroll_to_action(self):
        button = self.sim.stock_compare
        scroll = self.sim.panel.findChild(W.QScrollArea)
        assert scroll is not None
        scroll.ensureWidgetVisible(button)
        QTest.qWait(30)
        assert button.visibleRegion().contains(button.rect().center())
        assert button.text() == "Compare stock…"

    def open_pointer(self, interaction):
        def trigger():
            sim = self.sim
            sim.toggle()
            assert sim.timer.isActive() and sim.slider.value() == 375
            QTest.mousePress(sim.stock_compare, Qt.LeftButton)
            QTest.qWait(max(100, 3 * sim.timer.interval()))
            assert not sim.timer.isActive() and sim.slider.value() == 375
            QTest.mouseRelease(sim.stock_compare, Qt.LeftButton)

        modal_run(trigger, (DIALOG, interaction))
        self.focus_return("pointer")

    def short_layout(self):
        self.load(1)
        self.layout_transition()
        self.command_states()
        self.scroll_to_action()
        self.capture(self.w, "short-cam-before")
        before = self.snapshot()

        def review(dialog):
            assert not self.sim.timer.isActive() and self.sim.slider.value() == 375
            self.empty(dialog, 1)
            self.choose(dialog, self.plates[0], keyboard=True)
            assert dialog.stock.key == PLATES[0][0] and dialog.stock.raw == self.plates[0].read_bytes()
            assert dialog.comparison is None and not dialog.busy
            assert tuple(field.text() for field in dialog.axes) == ("0", "0", "0")
            self.identity(dialog, 1, 0)
            dialog.choose_button.setFocus()
            self.write_pose(dialog, REVERSE)
            self.compare(dialog, keyboard=True)
            comparison = self.measured(dialog, REVERSE_VOLUMES)
            self.capture(dialog, "short-compare-all")
            self.region_views(dialog, comparison, "short-compare")
            self.reject_replacements(dialog, comparison, 1)
            self.hold_delivery(dialog, close=False)
            previous_stock = dialog.stock
            fields = tuple(field.text() for field in dialog.axes)

            def while_choosing(*args):
                dialog.axes[0].setText(fields[0] + "0")
                dialog.axes[0].setText(fields[0])
                return str(self.plates[0]), ""

            with patch.object(W.QFileDialog, "getOpenFileName", side_effect=while_choosing) as picker:
                click(dialog.choose_button)
            assert picker.call_count == 1 and not dialog.busy and dialog.stock is previous_stock
            assert tuple(field.text() for field in dialog.axes) == fields
            self.choose(dialog, self.plates[0])
            assert dialog.stock is not previous_stock and dialog.stock.key == previous_stock.key
            assert tuple(field.text() for field in dialog.axes) == ("0", "0", "0")
            assert dialog.comparison is None and dialog.view.result is None and not dialog.busy
            QTest.keyClick(dialog, Qt.Key_Escape)

        self.open_pointer(review)
        assert self.snapshot() == before
        self.capture(self.w, "short-cam-return")
        self.stale_command(short_part=True)

        def reopen(dialog):
            self.empty(dialog, 1)
            QTest.keyClick(dialog, Qt.Key_Escape)

        self.commands(open_stock=reopen)
        self.focus_return("Commands")

    def long_layout(self):
        self.load(0)
        self.stale_command(short_part=False)
        self.scroll_to_action()
        baseline = self.snapshot()
        request = stock_comparison.offer(self.sim)
        assert request is not None
        delayed = []

        def review(dialog):
            self.empty(dialog, 0)
            self.choose(dialog, self.plates[1])
            assert dialog.stock.key == PLATES[1][0]
            self.identity(dialog, 0, 1)
            dialog.choose_button.setFocus()
            self.write_pose(dialog, SHIFT)
            self.compare(dialog, keyboard=True)
            comparison = self.measured(dialog, PARTIAL_VOLUMES)
            self.capture(dialog, "long-compare-all")
            assert comparison.part_mm3 > comparison.stock_mm3
            # A touching pair has no resolved volume evidence. Clear both
            # quantities and the old highlighted region, then recover in place.
            dialog.choose_button.setFocus()
            self.write_pose(dialog, (2.5, 0, 0))
            self.compare(dialog)
            assert dialog.comparison is None and dialog.view.result is None
            assert not dialog.view.regions.isEnabled() and dialog.view.regions.count() == 1
            assert not dialog.view.frame_button.isEnabled()
            assert not any("mm³" in text for text in texts(dialog))
            assert "could not be resolved" in dialog.status.text().lower()
            assert "Check XYZ" in dialog.status.text() and "STEP" in dialog.status.text()
            self.capture(dialog, "contact-unresolved")
            dialog.choose_button.setFocus()
            self.write_pose(dialog, SHIFT)
            self.compare(dialog, keyboard=True)
            self.measured(dialog, PARTIAL_VOLUMES)
            delayed.append(self.hold_delivery(dialog, close=True))

        try:
            self.commands(open_stock=review)
            self.focus_return("Commands after closing a busy comparison")
            assert self.snapshot() == baseline
            assert stock_comparison.offer(self.sim) is None

            def reject_reentry():
                assert not stock_comparison.activate(self.sim, request)

            modal_run(reject_reentry)
            self.commands(present=False)
        finally:
            if delayed:
                release, returned = delayed[0]
                release.set()
                wait(returned.is_set, "Closed stock comparison did not drain")
        wait(lambda: stock_comparison.offer(self.sim) is not None, "New stock request remains blocked")

        def reopen(dialog):
            self.empty(dialog, 0)
            QTest.keyClick(dialog, Qt.Key_Escape)

        self.commands(open_stock=reopen)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("long", "short", "libraries"):
        parser.add_argument(field, type=Path)
    parser.add_argument("--views", type=Path)
    args = parser.parse_args()
    assert os.environ.get("QT_QPA_PLATFORM") == "offscreen"
    assert Path.home() == Path(os.environ["XDG_CONFIG_HOME"])
    plates = (args.long.absolute(), args.short.absolute())
    libraries = {name: args.libraries.absolute() / name for name in (COPENHAGEN, ALTERNATE)}

    def verify():
        verify_plates(plates)
        for name, path in libraries.items():
            assert sha256(path.read_bytes()).hexdigest() == FILES[name][0], name

    verify()
    if args.views:
        assert not args.views.resolve().is_relative_to(ROOT)
        args.views.mkdir(mode=0o700)
    app = W.QApplication([])
    assert app.platformName() == "offscreen"
    reader = Path(os.environ["QCAM_READER_PYTHON"])
    try:
        with TemporaryDirectory(prefix="qcam-stock-native-") as private:
            shelf = DraftShelf(Path(private).resolve() / "Drafts")
            window = MainWindow(reader_python=reader, recovery=shelf.new())
            check = Check(window, shelf, plates, libraries, args.views)
            try:
                window.show()
                assert window.simulation.connect_file(libraries[COPENHAGEN],
                                                      expected_sha256=FILES[COPENHAGEN][0])
                for width, height in SIZES:
                    window.resize(width, height)
                    window.activateWindow()
                    QTest.qWait(45)
                    assert window.size() == C.QSize(width, height)
                    assert (window.rail.width() < 60) == (width < 1150)
                    check.short_layout()
                    check.long_layout()
                    print(f"PASS offscreen stock comparison {width}", flush=True)
            finally:
                window.close()
                app.processEvents()
    finally:
        verify()


if __name__ == "__main__":
    main()

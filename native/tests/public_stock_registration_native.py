"""Check sealed stock registration in CAM at two sizes with public originals."""
import argparse
from hashlib import sha256
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
from threading import Event, get_ident
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# The N50 native harness verifies launch.py before importing Qt and supplies the
# pinned CAM setup, independent prior volumes and existing view assertions.
from tests.public_stock_comparison_view import (
    COPENHAGEN, DIALOG, SIZES, Check, click, texts, wait,
)
from PySide6.QtTest import QTest
from qcam_core import part, stock_comparison as measurement
from qcam_native import stock_comparison as ui
from qcam_native.navigation import CommandDialog
from qcam_native.qt_compat import Qt, QtCore as C, QtWidgets as W
from qcam_native.recovery import DraftShelf
from qcam_native.workspace import MainWindow
from tests.public_cutters import FILES
from tests.public_library_set import modal_run
from tests.public_stock import PLATES
from tests.public_stock_comparison import GEOMETRIES, PARTIAL_VOLUMES, SHIFT, near, verify_plates
from tests.public_stock_registration import canonical

OPEN = "Open stock registration…"
SAVE = "Save stock registration…"
XYZ = ("1", "50", "3")
RECORD = canonical(0, 1, XYZ)


def fields(dialog):
    return tuple(axis.text() for axis in dialog.axes)


def results(commands, query):
    commands.query.clear()
    QTest.keyClicks(commands.query, query)
    return [commands.entries[commands.results.item(row).data(Qt.UserRole)]
            for row in range(commands.results.count())]


def close_keys(dialog):
    QTest.keyClick(dialog.focusWidget() or dialog, Qt.Key_Escape)
    assert not dialog.isVisible()


def camera(view):
    canvas = view.canvas
    return canvas.angles, canvas._frame, C.QPointF(canvas._pan), canvas._zoom


def inspected(dialog):
    view = dialog.view
    identity_and_values = tuple(
        (label.text(), label.accessibleName(), label.toolTip())
        for label in dialog.findChildren(W.QLabel)
        if label.isVisible() and (" snapshot" in label.text() or "mm³" in label.text()))
    return (
        id(dialog.stock), id(dialog.comparison), id(view), id(view.result), fields(dialog),
        identity_and_values, view.regions.currentIndex(), view.regions.currentText(),
        view.faces.toPlainText(), camera(view),
    )


def focus_report(owner, expected, stage):
    focused = W.QApplication.focusWidget()
    active = W.QApplication.activeWindow() is owner
    name = focused.accessibleName() if focused else "none"
    print(f"Offscreen focus {stage}: {name or 'unnamed'} (owner active: {active})", flush=True)
    if active:
        assert focused is expected, (stage, name, expected.accessibleName())


class RegistrationCheck(Check):
    def arrange(self, dialog):
        # The offscreen screen can cap both dialogs at 772 px. Inspect the
        # default first, then apply the desktop limits for this host size.
        self.empty(dialog, 0)
        self.stock_controls(dialog)
        size = C.QSize(min(1120, self.w.width()-32), min(830, self.w.height()-44))
        dialog.resize(size)
        QTest.qWait(30)
        assert dialog.size() == size
        self.empty(dialog, 0)
        self.stock_controls(dialog)

    def stock_controls(self, dialog):
        requested = (dialog.open_registration_button, dialog.save_registration_button)
        assert tuple(button.accessibleName() for button in requested) == (OPEN, SAVE)
        captions = (OPEN, SAVE) if dialog.view.width() >= 1030 else (
            "Open registration…", "Save registration…")
        assert tuple(button.text() for button in requested) == captions
        assert "fingerprints" in requested[1].toolTip() and "XYZ" in requested[1].toolTip()
        commands = self.commands_button(dialog)
        for control in (*requested, commands, dialog.status):
            bounds = C.QRect(control.mapTo(dialog, C.QPoint()), control.size())
            assert control.isVisible() and dialog.rect().contains(bounds), (control, bounds)
        disclosure = " ".join(texts(dialog)).casefold()
        assert "registration stores fingerprints and xyz" in disclosure
        assert "keep both step files" in disclosure
        self.scope(dialog)

    @staticmethod
    def commands_button(dialog):
        matches = [button for button in dialog.findChildren(W.QAbstractButton)
                   if "commands" in button.accessibleName().casefold()]
        assert len(matches) == 1, matches
        return matches[0]

    def search(self, dialog, *, activate=None, hide=None, invalidate=None, pointer=False):
        opened, saved = dialog.open_registration_button, dialog.save_registration_button
        expected = {button for button in (opened, saved) if button.isVisible() and button.isEnabled()}
        previous = dialog.focusWidget()

        def inspect(commands):
            assert commands.query.hasFocus()
            assert all(button is not self.sim.stock_compare for _, button, _ in commands.entries)
            for query, choices in (
                ("registration", expected),
                ("open stock registration", expected & {opened}),
                ("save stock registration", expected & {saved}),
                ("cancel", set()),
                ("open a local file", set()),
            ):
                matches = results(commands, query)
                assert {button for _, button, _ in matches} == choices, (query, matches)
                assert len(matches) == len(choices), (query, matches)
                for name, button, _ in matches:
                    assert name == button.accessibleName(), (query, name)
            if activate is None:
                close_keys(commands)
                return
            entries = results(commands, activate.accessibleName().rstrip("…"))
            assert len(entries) == 1 and entries[0][1] is activate, [
                (title, category) for title, _, category in entries]
            if invalidate is not None:
                invalidate()
            QTest.keyClick(commands.query, Qt.Key_Return)
            assert commands.result() == W.QDialog.Accepted

        def trigger():
            if pointer:
                click(self.commands_button(dialog))
            else:
                QTest.keyClick(dialog.focusWidget() or dialog, Qt.Key_K, Qt.ControlModifier)

        if hide is not None:
            assert hide.isVisible() and hide.isEnabled()
            hide.hide()
            expected.remove(hide)
        try:
            modal_run(trigger, (CommandDialog, inspect))
            if activate is None and not pointer and previous in (opened, saved, dialog.choose_button):
                focus_report(dialog, previous, f"{self.w.width()} Commands Escape")
        finally:
            if hide is not None:
                hide.show()

    def shell_search(self, *, interaction=None, compare_visible=True):
        w, button = self.w, self.sim.stock_compare

        def inspect(commands):
            assert commands.query.hasFocus()
            for query in ("registration", "open stock registration", "save stock registration"):
                assert not results(commands, query)
            matches = results(commands, "compare stock")
            assert [action for _, action, _ in matches] == ([button] if compare_visible else [])
            if interaction is None:
                close_keys(commands)
            else:
                QTest.keyClick(commands.query, Qt.Key_Return)
                assert commands.result() == W.QDialog.Accepted

        def trigger():
            self.focus(w.commands)
            QTest.keyClick(w.commands, Qt.Key_K, Qt.ControlModifier)

        steps = [(CommandDialog, inspect)]
        if interaction is not None:
            steps.append((DIALOG, interaction))
        modal_run(trigger, *steps)

    def save(self, dialog, output, *, command=False, invalidate=None):
        control = dialog.save_registration_button

        def select(parent, caption, suggested, pattern, *args, **kwargs):
            assert parent is dialog and "registration" in caption.casefold()
            assert "*.qstock" in pattern.casefold()
            folder = ui.picker.directory(self.w._setup_source, writing=True)
            assert Path(suggested).parent == folder
            options = [folder / f"Stock registration{suffix}.qstock"
                       for suffix in ("", " copy", " copy 2", " copy 3")]
            assert Path(suggested) == next((p for p in options if not os.path.lexists(p)), options[-1])
            if invalidate is not None:
                invalidate()
            return str(output) if output else "", ""

        with patch.object(ui.W.QFileDialog, "getSaveFileName", side_effect=select) as picker:
            if command:
                self.search(dialog, activate=control)
            else:
                click(control)
            picker.assert_called_once()
        if not output and not command:
            focus_report(dialog, control, f"{self.w.width()} canceled Save")

    def reopen(self, dialog, record, stock=None, *, expect_stock=False, command=False, settle=True):
        control = dialog.open_registration_button
        chosen = []

        def select(parent, caption, directory, pattern):
            assert parent is dialog and Path(directory).is_absolute()
            chosen.append(pattern)
            if len(chosen) == 1:
                assert "registration" in caption.casefold() and "*.qstock" in pattern.casefold()
                return str(record) if record else "", ""
            assert len(chosen) == 2 and expect_stock
            assert "stock" in caption.casefold() and "registration" not in pattern.casefold()
            assert all(suffix in pattern for suffix in ("*.step", "*.stp", "*.STEP", "*.STP"))
            prompt = f"{caption}\n{dialog.status.text()}".casefold()
            assert "matching" in prompt and PLATES[1][0][5:17] in prompt, prompt
            assert "x 1, y 50, z 3 mm" in prompt, prompt
            return str(stock) if stock else "", ""

        with patch.object(ui.W.QFileDialog, "getOpenFileName", side_effect=select) as picker:
            if command:
                self.search(dialog, activate=control)
            else:
                click(control)
            if expect_stock:
                wait(lambda: len(chosen) == 2, "Matching Stock picker did not open")
            if settle:
                wait(lambda: control.isEnabled() and not dialog.busy,
                     "Registration did not settle")
            assert picker.call_count == 1 + expect_stock, chosen
        if stock is None and not command:
            focus_report(dialog, control, f"{self.w.width()} canceled Open")

    def measure_pose(self, dialog):
        # Exercise actual focus traversal with the new actions present. Arrange
        # starting focus after the offscreen stock picker if Qt did not retain it.
        if not dialog.choose_button.hasFocus():
            dialog.choose_button.setFocus()
        self.write_pose(dialog, SHIFT)
        self.compare(dialog, keyboard=True)
        return self.measurement(dialog)

    def measurement(self, dialog):
        comparison = self.measured(dialog, PARTIAL_VOLUMES)
        assert comparison.offset == SHIFT and fields(dialog) == XYZ
        near(comparison.part_mm3, comparison.shared_mm3 + comparison.shortfall_mm3)
        near(comparison.stock_mm3, comparison.shared_mm3 + comparison.excess_mm3)
        assert dialog.save_registration_button.isEnabled()
        assert "geometric estimate at this translation" in " ".join(texts(dialog)).casefold()
        exact = "\n".join(texts(dialog, "accessibleName"))
        for amount in (comparison.excess_mm3, comparison.shortfall_mm3, comparison.shared_mm3):
            assert f"{amount!r} mm³" in exact, exact
        return comparison

    def source_evidence(self, dialog, names):
        labels = [label for label in dialog.findChildren(W.QLabel) if label.isVisible()]
        for index, (role, name) in enumerate(zip(("Part", "Stock"), names, strict=True)):
            digest = PLATES[index][0].removeprefix("step:")
            candidates = [label for label in labels if role in label.accessibleName()
                          and name in label.accessibleName() and digest in label.accessibleName()]
            assert len(candidates) == 1, (role, name)
            source = candidates[0]
            assert role in source.text() and digest[:12] in source.text()
            assert all(pin in source.accessibleName() and pin in source.toolTip()
                       for pin in (digest, GEOMETRIES[index]))
            assert not any(str(path.parent) in source.accessibleName() for path in self.plates)

    def capture_regions(self, dialog, comparison, name, *, custom):
        view = dialog.view
        assert view.regions.currentIndex() == 0 and view.cameras["Iso"].isChecked()
        assert camera(view)[1:] == (None, C.QPointF(), 1.)
        if name == "after-registration":
            focus_report(dialog, view.regions, f"{self.w.width()} remeasured")
            assert view.regions.hasFocus()
        self.capture(dialog, name + "-all")
        if name == "before-registration":
            if not dialog.compare_button.hasFocus():
                dialog.compare_button.setFocus()
            QTest.keyClick(dialog.compare_button, Qt.Key_Tab)
        assert view.regions.hasFocus()
        selection = len(comparison.difference.added) + 1
        for _ in range(selection):
            QTest.keyClick(view.regions, Qt.Key_Down)
        assert view.regions.currentText() == "Shortfall 1"
        self.region_details(view, comparison.difference.removed[0], "Shortfall")
        QTest.keyClick(view.regions, Qt.Key_Tab)
        assert view.canvas.hasFocus()
        QTest.keyClick(view.canvas, Qt.Key_4)
        assert view.cameras["YZ"].isChecked()
        QTest.keyClick(view.canvas, Qt.Key_F)
        assert camera(view)[1] is not None
        self.capture(dialog, name + "-shortfall")
        if custom:
            QTest.keyClick(view.canvas, Qt.Key_Right)
            QTest.keyClick(view.canvas, Qt.Key_Plus)
            assert camera(view)[-1] > 1. and not view.cameras["YZ"].isChecked()

    def dialog_width_transition(self, dialog):
        initial = dialog.size()
        chrome = dialog.width() - dialog.view.width()
        before = inspected(dialog)
        focus = dialog.focusWidget()
        for width in (1029, 1030):
            dialog.resize(width + chrome, initial.height())
            QTest.qWait(30)
            assert dialog.view.width() == width
            assert dialog.view.detail.width() == (244 if width == 1029 else 286)
            self.stock_controls(dialog)
            assert inspected(dialog) == before and dialog.focusWidget() is focus
        dialog.resize(initial)
        QTest.qWait(30)
        assert inspected(dialog) == before

    def canceled_delivery(self, dialog, record, stock, *, retire_owner=False):
        actual = ui._reopen_registration
        measured, release = Event(), Event()
        cancellation = []
        before = inspected(dialog)
        gui = get_ident()

        def deliver_late(*args):
            assert get_ident() != gui
            cancellation.append(args[-1])
            verified = actual(*args)
            measured.set()
            assert release.wait(30), "Offscreen check did not release the verified result"
            return verified

        with patch.object(ui, "_reopen_registration", side_effect=deliver_late) as worker:
            try:
                self.reopen(dialog, record, stock, expect_stock=True, settle=False)
                wait(measured.is_set, "No verified registration to deliver late")
                assert dialog.busy and dialog.cancel_button.isVisible()
                assert "opening registration" in dialog.status.text().casefold()
                assert "earlier comparison shown" in dialog.status.text().casefold()
                assert inspected(dialog) == before
                assert not any(button.isEnabled() for button in (
                    dialog.choose_button, dialog.compare_button,
                    dialog.open_registration_button, dialog.save_registration_button, *dialog.axes))
                if retire_owner:
                    self.invalidate_owner()
                    assert dialog.comparison is None and dialog.view.result is None
                else:
                    QTest.keyClick(dialog, Qt.Key_Escape)
                    assert dialog.isVisible() and not dialog.busy
                    assert "cancel" in dialog.status.text().casefold()
                    assert inspected(dialog) == before and not dialog.save_registration_button.isEnabled()
                assert len(cancellation) == 1 and cancellation[0].is_set()
                assert ui.offer(self.sim) is None
            finally:
                release.set()
            pending = self.sim._stock_comparison_pending
            wait(pending.is_set, "Delayed real worker did not drain")
            worker.assert_called_once()
            if retire_owner:
                self.assert_stale(dialog)
            else:
                wait(dialog.save_registration_button.isEnabled, "Save did not recover after cancellation")
                focus_report(dialog, dialog.open_registration_button, "Open after cancellation")
                assert inspected(dialog) == before

    def checked_reopen(self, dialog, record, stock, *, command):
        source = self.w.doc.primary
        old_comparison, old_stock, old_view = dialog.comparison, dialog.stock, dialog.view
        real_read, real_measure = part.read_part, measurement.assess
        reads, measured = [], []
        gui = get_ident()
        bounded = ui.setup_project.read_bounded

        def check_thread(path, limit, *args, **kwargs):
            if limit == ui.setup_project.STEP_LIMIT:
                assert get_ident() != gui, "Reopening STEP must not read the entire file on the UI thread"
            return bounded(path, limit, *args, **kwargs)

        def read(path, *args, **kwargs):
            assert get_ident() != gui and Path(kwargs["reader_python"]) == Path(self.w.reader)
            reads.append(sha256(Path(path).read_bytes()).hexdigest())
            return real_read(path, *args, **kwargs)

        def assess(before, after, reader, cancel, *, offset):
            assert get_ident() != gui and Path(reader) == Path(self.w.reader)
            assert before is not source and before.raw == source.raw
            assert after is not old_stock and after.raw == self.plates[1].read_bytes()
            assert before.index.geometry_digest == GEOMETRIES[0]
            assert after.index.geometry_digest == GEOMETRIES[1] and offset == SHIFT
            comparison = real_measure(before, after, reader, cancel, offset=offset)
            measured.append((after, comparison))
            return comparison

        with patch.object(ui.setup_project, "read_bounded", side_effect=check_thread), \
                patch.object(part, "read_part", side_effect=read), \
                patch.object(measurement, "assess", side_effect=assess):
            self.reopen(dialog, record, stock, expect_stock=True, command=command)
        assert reads == [plate[0].removeprefix("step:") for plate in PLATES], reads
        assert len(measured) == 1
        assert dialog.stock is measured[0][0] and dialog.comparison is measured[0][1]
        assert dialog.comparison is not old_comparison and dialog.view is not old_view
        assert self.w.doc.primary is source
        assert "registration opened. comparison remeasured." in dialog.status.text().casefold()
        self.source_evidence(dialog, (self.plates[0].name, stock.name))
        self.stock_controls(dialog)
        return self.measurement(dialog)

    def invalidate_owner(self):
        position = self.sim.slider.value()
        self.sim.slider.setValue(position + 1)
        self.sim.slider.setValue(position)
        assert self.sim.slider.value() == position

    @staticmethod
    def assert_stale(dialog):
        assert "active cam study changed" in dialog.status.text().casefold()
        assert not any(button.isEnabled() for button in (dialog.choose_button, dialog.compare_button,
                   dialog.open_registration_button, dialog.save_registration_button))
        assert dialog.comparison is None and dialog.view.result is None

    def exercise(self, directory, stock, wrong_stock):
        self.load(0)
        self.layout_transition()
        click(self.w.inspector_button)
        assert not self.sim.stock_compare.isVisible() and ui.offer(self.sim) is None
        self.shell_search(compare_visible=False)
        self.capture(self.w, "cam-inspector-closed")
        click(self.w.inspector_button)
        self.scroll_to_action()
        self.capture(self.w, "cam-before")
        preserved_cam = self.snapshot()
        record = directory / "Registration.qstock"
        another = directory / "Registration copy.qstock"
        wide = self.w.width() == 1440

        def prepare(dialog):
            self.arrange(dialog)
            assert dialog.open_registration_button.isEnabled()
            assert not dialog.save_registration_button.isEnabled()
            self.stock_controls(dialog)
            self.capture(dialog, "registration-empty")
            self.search(dialog)
            self.choose(dialog, self.plates[1])
            assert dialog.compare_button.isEnabled() and not dialog.save_registration_button.isEnabled()
            comparison = self.measure_pose(dialog)
            self.source_evidence(dialog, tuple(path.name for path in self.plates))
            self.capture_regions(dialog, comparison, "before-registration", custom=True)
            if wide:
                self.dialog_width_transition(dialog)
            prior = inspected(dialog)
            self.search(dialog, hide=dialog.open_registration_button, pointer=True)
            self.save(dialog, None)
            assert inspected(dialog) == prior and not record.exists()
            self.save(dialog, record)
            assert "registration saved" in dialog.status.text().casefold()
            assert record.read_bytes() == RECORD and inspected(dialog) == prior
            original_stat = record.stat()
            self.save(dialog, record, command=True)
            assert record.read_bytes() == RECORD and inspected(dialog) == prior
            assert os.path.samestat(record.stat(), original_stat)
            assert "registration saved" not in dialog.status.text().casefold()
            self.reopen(dialog, None)
            assert inspected(dialog) == prior
            self.reopen(dialog, record, expect_stock=True, command=True)
            assert inspected(dialog) == prior
            if wide:
                self.reopen(dialog, record, wrong_stock, expect_stock=True)
                focus_report(dialog, dialog.open_registration_button, "Wrong stock")
                assert "stock step differs" in dialog.status.text().casefold()
                assert wrong_stock.name not in dialog.status.text() and inspected(dialog) == prior
                close_keys(dialog)
            else:
                self.canceled_delivery(dialog, record, stock)
                restored = self.checked_reopen(dialog, record, stock, command=False)
                self.capture_regions(dialog, restored, "after-registration", custom=False)
                self.save(dialog, another, command=True)
                assert another.read_bytes() == RECORD
                self.canceled_delivery(dialog, record, stock, retire_owner=True)
                close_keys(dialog)

        modal_run(lambda: click(self.sim.stock_compare), (DIALOG, prepare))
        assert self.snapshot() == preserved_cam
        if wide:
            def cold_dialog(dialog):
                self.arrange(dialog)
                assert dialog.open_registration_button.isEnabled()
                assert not dialog.save_registration_button.isEnabled()
                comparison = self.checked_reopen(dialog, record, stock, command=True)
                self.capture_regions(dialog, comparison, "after-registration", custom=False)
                self.save(dialog, another)
                assert another.read_bytes() == RECORD
                axis = dialog.axes[0]

                def edit_and_restore():
                    initial = axis.text()
                    axis.setText("2")
                    axis.setText(initial)

                obsolete = directory / "Retired save.qstock"
                self.save(dialog, obsolete, invalidate=edit_and_restore)
                assert not obsolete.exists() and fields(dialog) == XYZ
                assert dialog.comparison is None and dialog.view.result is None
                assert not dialog.save_registration_button.isEnabled()
                self.search(dialog)
                with patch.object(ui.W.QFileDialog, "getOpenFileName") as picker:
                    self.search(dialog, activate=dialog.open_registration_button,
                                invalidate=self.invalidate_owner)
                    picker.assert_not_called()
                self.assert_stale(dialog)
                close_keys(dialog)

            self.shell_search(interaction=cold_dialog)
            assert self.snapshot() == preserved_cam
        assert record.read_bytes() == another.read_bytes() == RECORD
        print(f"PASS offscreen stock registration {self.w.width()}", flush=True)
        return record

    def reject_part(self, record):
        self.load(1)
        self.scroll_to_action()
        prior = self.snapshot()

        def wrong_part(dialog):
            self.empty(dialog, 1)
            self.reopen(dialog, record)
            assert "part does not match" in dialog.status.text().casefold()
            assert dialog.stock is None and dialog.comparison is None and dialog.view.result is None
            assert not dialog.save_registration_button.isEnabled()
            close_keys(dialog)

        self.shell_search(interaction=wrong_part)
        assert self.snapshot() == prior
        print("PASS offscreen stock registration wrong Part before Stock picker", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for argument in ("long", "short", "libraries"):
        parser.add_argument(argument, type=Path)
    parser.add_argument("--views", type=Path)
    args = parser.parse_args()
    assert os.environ.get("QT_QPA_PLATFORM") == "offscreen"
    assert Path.home() == Path(os.environ["XDG_CONFIG_HOME"])
    plates = (args.long.absolute(), args.short.absolute())
    libraries = {COPENHAGEN: args.libraries.absolute() / COPENHAGEN}

    def verify():
        verify_plates(plates)
        assert sha256(libraries[COPENHAGEN].read_bytes()).hexdigest() == FILES[COPENHAGEN][0]

    verify()
    if args.views:
        assert not args.views.resolve().is_relative_to(ROOT)
        args.views.mkdir(mode=0o700)
    app = W.QApplication([])
    assert app.platformName() == "offscreen"
    reader = Path(os.environ["QCAM_READER_PYTHON"])
    try:
        with TemporaryDirectory(prefix="qcam-stock-registration-native-") as temp:
            private = Path(temp).resolve()
            relocated = private / "Moved" / "Relocated stock.STEP"
            wrong = private / "Wrong" / relocated.name
            for path, original in ((relocated, plates[1]), (wrong, plates[0])):
                path.parent.mkdir()
                shutil.copyfile(original, path)
            shelf = DraftShelf(private / "Drafts")
            window = MainWindow(reader_python=reader, recovery=shelf.new())
            check = RegistrationCheck(window, shelf, plates, libraries, args.views)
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
                    directory = private / str(width)
                    directory.mkdir()
                    record = check.exercise(directory, relocated, wrong)
                check.reject_part(record)
            finally:
                window.close()
                app.processEvents()
            assert relocated.read_bytes() == plates[1].read_bytes()
            assert wrong.read_bytes() == plates[0].read_bytes()
    finally:
        verify()


if __name__ == "__main__":
    main()

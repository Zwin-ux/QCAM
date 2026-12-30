"""Follow the measured through-slot summary with and without a CAM library."""
import argparse
from hashlib import sha256
import os
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    assert os.environ.get("QT_QPA_PLATFORM") == "offscreen"
    runpy.run_path(str(ROOT / "launch.py"))["verify"]()
sys.path.insert(0, str(ROOT))

from PySide6.QtTest import QTest
from qcam_core import slot_coordinates
from qcam_native import hole_table
from qcam_native.navigation import CommandDialog, enabled
from qcam_native.qt_compat import Qt, QtWidgets as W
from qcam_native.recovery import DraftShelf
from qcam_native.workspace import MainWindow
from tests.public_cutters import FILES
from tests.public_hole_table import row_keys, select, selected
from tests.public_opening_navigation import Check, last_good
from tests.public_plane_measure import LONG, ORIGINALS, PLATFORM, REV, SHORT, verify_inputs
from tests.public_rim import click
from tests.public_workbench import modal, wait
from tests.test_code_panel import modals

COUNTS = {SHORT: (12, "4"), LONG: (40, "4"), REV: (10, "3.2")}


def exercise(app, w, models, library, views, width, height):
    w.resize(width, height)
    w.show()
    w.activateWindow()
    wait(w.isActiveWindow)
    brief, sim = w.brief, w.simulation
    summary = brief.slot_summary

    def capture(widget, name):
        QTest.qWait(40)
        assert (w.width(), w.height()) == (width, height)
        if views:
            output = views / f"{name}-{width}.png"
            assert not output.exists() and widget.grab().save(str(output))

    def read(name):
        assert w.open_path(models[name], preview=True)
        wait(lambda: not w.job)
        assert w.brief_active and w.doc.primary.key == "step:" + ORIGINALS[name][0]
        if sim.library:
            assert sim.active
            click(w.sim_button)
        assert not sim.active

    def ready(name):
        wait(lambda: summary._body is w.doc.primary and summary._checked)
        row = brief.rows["through_slots"]
        if name == PLATFORM:
            assert not row.isVisible() and not row.isEnabled()
            assert len(summary._table.entries) == 6
            assert all(e.kind == "Blind slot" for e in summary._table.entries)
            return
        count, size = COUNTS[name]
        wait(lambda: row.isVisible() and row.isEnabled())
        expected = f"{count} through slots · {size} mm wide"
        assert " ".join(row.accessibleName().split()) == expected
        assert " ".join(row.title_label.text().split()) == expected
        assert row.visibleRegion().contains(row.rect().center())
        assert row.accessibleDescription() and not brief.scroll.horizontalScrollBar().maximum()
        assert [b for title, b, _ in enabled(w) if "through slots" in title.casefold()] == [row]
        return row

    def inspect(d, name, *, picture=False, follow=False):
        assert isinstance(d, hole_table.HoleTable)
        assert d.slots.isChecked() and d.query.text().casefold() == "through slot"
        assert len(row_keys(d)) == COUNTS[name][0] and selected(d) == "slot:0"
        assert d.slot_table.body is w.doc.primary and d.slot_reading.entry.width_mm > 0
        assert all(table_item.kind == "Through slot" for table_item in d._visible)
        assert d.show_cam.isVisible() and d.show_cam.isEnabled() == bool(sim.library)
        if name == SHORT:
            d.query.setText("F3")
            assert row_keys(d) == ["slot:2"] and d.slot_reading is None
            select(d, "slot:2")
            assert selected(d) == "slot:2"
            assert d.slot_reading.entry.faces == (2, 20, 49, 50)
        if picture:
            capture(d, "through-wall-f3")
        if follow:
            click(d.show_cam)
        else:
            QTest.keyClick(d.query, Qt.Key_Escape)
            assert not d.query.text() and d.isVisible()
            QTest.keyClick(d.query, Qt.Key_Escape)
        assert not d.isVisible()

    def commands(row=None, *, show=None, replace_row=False):
        # Activating the test window here is specific to Qt offscreen.
        if not w.isActiveWindow():
            w.activateWindow()
        w.commands.setFocus()
        wait(lambda: w.isActiveWindow() and w.commands.hasFocus())

        def check(d):
            deadline = monotonic() + 2
            while not d.query.hasFocus() and monotonic() < deadline:
                QTest.qWait(15)
            assert W.QApplication.focusWidget() is d.query, W.QApplication.focusWidget()
            QTest.keyClicks(d.query, "through slots")
            hits = [d.entries[d.results.item(i).data(Qt.UserRole)][1] for i in range(d.results.count())]
            assert hits == ([row] if row else [])
            if replace_row:
                brief.summary()
                assert brief.rows["through_slots"] is not row
            QTest.keyClick(d.query, Qt.Key_Return if show or replace_row else Qt.Key_Escape)

        steps = [(CommandDialog, check)]
        if show:
            steps.append((hole_table.HoleTable, show))
        modals(lambda: QTest.keyClick(w.commands, Qt.Key_K, Qt.ControlModifier), *steps)

    if width == 1440:
        # Allow an old real measurement to arrive after changing sources.
        original = slot_coordinates.Table.__init__
        assembled, release = Event(), Event()

        def hold(table, body):
            original(table, body)
            if body.key.endswith(ORIGINALS[LONG][0]):
                assembled.set()
                if not release.wait(45):
                    raise RuntimeError("Second open did not finish")

        with patch.object(slot_coordinates.Table, "__init__", new=hold):
            try:
                read(LONG)
                wait(assembled.is_set)
                read(REV)
                assert not brief.rows["through_slots"].isVisible()
                commands()
            finally:
                release.set()
            ready(REV)
    read(SHORT)
    row = ready(SHORT)
    assert not sim.library and sim.study is None
    capture(w, "through-summary")
    before = last_good(w)
    modal(lambda: click(row), lambda d: inspect(d, SHORT, picture=True))
    assert w.focusWidget() is row and last_good(w) == before
    w.activateWindow()
    row.setFocus()
    wait(row.hasFocus)
    modal(lambda: QTest.keyClick(row, Qt.Key_Return), lambda d: inspect(d, SHORT))
    assert last_good(w) == before
    row.setEnabled(False)
    commands()
    row.setEnabled(True)
    click(w.inspector_button)
    commands()
    assert not brief.isVisible()
    click(w.inspector_button)
    row = ready(SHORT)
    commands(row, show=lambda d: inspect(d, SHORT))
    assert w.focusWidget() is w.commands and last_good(w) == before
    with patch.object(hole_table, "show_table", side_effect=AssertionError("Used old row")) as stale:
        commands(row, replace_row=True)
        assert not stale.called
    row = ready(SHORT)
    click(w.tools.measure)
    assert w.tools.pair.active and row not in [button for _, button, _ in enabled(w)]
    w.tools.pair.stop()
    if width == 1440:
        for edge in (1149, 1150, 1440):
            w.resize(edge, height)
            QTest.qWait(50)
            assert w.width() == edge and (w.rail.width() < 60) == (edge < 1150)
            assert ready(SHORT) is row
            for b in (w.tools.select, w.tools.measure, w.tools.holes, w.tools.section, w.tools.fit, w.tools.reset):
                assert b.isVisible() and b.visibleRegion().contains(b.rect().center()), b.accessibleName()
    for name in (LONG, REV, PLATFORM):
        read(name)
        current = ready(name)
        if current is not None:
            commands(current, show=lambda d: inspect(d, name))
        else:
            commands()
    read(SHORT)
    ready(SHORT)
    assert w.open_path(library) and sim.active and sim.study.simulated == 21
    study = sim.study
    click(w.sim_button)
    Check(app, w, None).note_and_pair()
    brief.summary()
    current = ready(SHORT)
    assert w.local_copy and len(w.doc.inspection.pins) == 1
    saved = w.recovery.path.read_bytes()
    commands(current, show=lambda d: inspect(d, SHORT, follow=True))
    assert sim.active and sim.study is study and sim.current() == 10 and not sim.timer.isActive()
    assert sim.study.choices[10].hole.faces == (2, 20, 49, 50)
    assert saved == w.recovery.path.read_bytes() and len(w.doc.inspection.pins) == 1
    capture(w, "cam-from-summary")
    print(f"PASS offscreen Design slots {width}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for name in ("short", "long", "floors", "rev", "libraries"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--views", type=Path)
    args = parser.parse_args()
    assert os.environ["QT_QPA_PLATFORM"] == "offscreen" and Path.home().name.startswith("qcam-check-")
    models = {SHORT: args.short, LONG: args.long, PLATFORM: args.floors / PLATFORM, REV: args.rev}
    library = args.libraries / "Copenhagen.tools"
    views = args.views.resolve() if args.views else None
    if views:
        assert not any(views.is_relative_to(p.resolve()) for p in (ROOT, *(p.parent for p in models.values()), library.parent))
        views.mkdir(mode=0o700)
    app = W.QApplication([])
    for width, height in ((1024, 680), (1440, 900)):
        verify_inputs(models)
        assert not library.is_symlink() and sha256(library.read_bytes()).hexdigest() == FILES[library.name][0]
        with TemporaryDirectory(prefix="qcam-design-slots-") as folder:
            shelf = DraftShelf(Path(folder).resolve() / "Drafts")
            w = MainWindow(reader_python=Path(os.environ["QCAM_READER_PYTHON"]), recovery=shelf.new())
            try:
                exercise(app, w, models, library.absolute(), views, width, height)
            finally:
                with patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Discard):
                    w.close()
                app.processEvents()
    verify_inputs(models)
    assert sha256(library.read_bytes()).hexdigest() == FILES[library.name][0]


if __name__ == "__main__":
    main()

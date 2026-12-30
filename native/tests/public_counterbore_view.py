"""Check automatic counterbore evidence in the native offscreen CAM workspace."""
import argparse
from contextlib import contextmanager
from dataclasses import replace
from hashlib import sha256
from html import escape, unescape
import os
from pathlib import Path
import re
import runpy
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtTest import QTest
from qcam_core.cutter_library import load_cutters
from qcam_core.library_delta import compare
from qcam_core.plate_stock import analyze_stock
from qcam_core.review_counts import cam
from qcam_core.simulation import simulate
from qcam_core.study_report import report
from qcam_native.cam_profile_evidence import CompoundPanel
from qcam_native.feature_browser import FeatureBrowser
from qcam_native.library_delta import Comparison, LibraryOverview
from qcam_native.navigation import CommandDialog
from qcam_native.qt_compat import Qt, QtCore as C, QtWidgets as W
from qcam_native.region_panel import RegionDialog
from qcam_native.simulation import STEPS
from tests.public_counterbores import (
    BOTTOM, CARBIDE, COPENHAGEN, EXPECTED_ROWS, LANGMUIR, LIBRARIES, MODELS, PLATFORM,
    native_dimensions, pinned, raw_library,
)
from tests.public_feature_browser import indices
from tests.public_floors import click, wait
from tests.public_library_set import WorkspaceCheck, escape_dialog, filter_rows, modal_run

SIZES = (1024, 680), (1440, 900)
WALL = {2: 69, 3: 63}
RESUME = 1375
BROWSE = "browse features and tools"
COMPARE = "compare libraries"
DENHAC = "Denhac.json"
ROLES = "Wide entry", "Pilot"
STAGE_GEOMETRY = (
    "Wide entry F63 · Ø6 mm · 0–3 mm · LCF ≥ 3 mm",
    "Pilot F69 · Ø4.8 mm · 3–7.5 mm · LCF ≥ 7.5 mm",
)
TALLY = {"full": 2, "partial": 0, "unresolved": 0, "unsupported": 1}


def focus_name(widget):
    return (widget.accessibleName() or type(widget).__name__) if widget else "(none)"


def tab_to(dialog, control):
    initial = W.QApplication.focusWidget()
    assert initial is not None and dialog.isAncestorOf(initial), focus_name(initial)
    for _ in range(len(dialog.findChildren(W.QWidget))):
        if control.hasFocus():
            return
        QTest.keyClick(W.QApplication.focusWidget(), Qt.Key_Tab)
    raise AssertionError((focus_name(control), focus_name(W.QApplication.focusWidget())))


def pointer_row(view, item):
    view.scrollToItem(item)
    rect = view.visualItemRect(item)
    assert rect.isValid() and view.viewport().rect().contains(rect.center())
    QTest.mouseClick(view.viewport(), Qt.LeftButton, pos=rect.center())


def fit(widget, container):
    assert widget.isVisible() and widget.width() > 0 and widget.height() > 0, focus_name(widget)
    parent = widget.parentWidget()
    while parent is not None:
        bounds = C.QRect(widget.mapTo(parent, C.QPoint()), widget.size())
        assert parent.rect().contains(bounds), (focus_name(widget), bounds, parent.rect())
        if parent is container:
            break
        parent = parent.parentWidget()
    assert parent is container
    if isinstance(widget, W.QLabel):
        needed = widget.heightForWidth(widget.width()) if widget.wordWrap() else widget.sizeHint().height()
        assert needed <= widget.height(), (widget.text(), needed, widget.height())


def no_compound(dialog):
    panel = dialog.profile_panel
    assert not panel.isVisible() and not panel.section.isVisible()
    assert panel.section.target is panel.section.selected is panel.section.coverage is None
    assert not dialog.compound.text() and not dialog.compound.toolTip()
    assert not dialog.compound.accessibleDescription()


class CounterboreCheck(WorkspaceCheck):
    def __init__(self, reader, paths, private, views):
        super().__init__(reader, paths, private, views)
        self.records = {
            name: raw_library(name, pinned(paths[name], LIBRARIES[name]))
            for name in (COPENHAGEN, CARBIDE, LANGMUIR, DENHAC)
        }

    def snapshot(self):
        result = super().snapshot()
        source, study = self.sim.source, self.sim.study
        result.update(
            receipt=sha256(source.regions).hexdigest(), index=id(source.index),
            stock=id(self.sim.stock), terminal=report(study), counts=cam(study),
            opening_frame=(self.sim.view.index, self.sim.view.fraction),
        )
        return result

    def resize(self, width, height):
        self.window.resize(width, height)
        QTest.qWait(60)
        assert (self.window.width(), self.window.height()) == (width, height)

    def open_model(self, name):
        w, sim = self.window, self.sim
        with patch.object(W.QFileDialog, "getOpenFileName", return_value=(str(self.paths[name]), "STEP")) as picker:
            click(w.open_button if w.open_button.isVisible() else w.home_open)
        picker.assert_called_once()
        assert picker.call_args.args[0] is w
        wait(lambda: not w.job)
        assert sim.active and sim.source is w.doc.primary and sim.study.library is sim.library
        assert sim.source.raw == pinned(self.paths[name], MODELS[name])
        assert sim.source.key == "step:" + MODELS[name]

    def matched_opening(self, number=2):
        sim = self.sim
        sim.pause()
        click(sim.buttons[1])
        sim.slider.setValue((number - 1) * STEPS + RESUME - STEPS)
        click(sim.view.cameras["YZ"])
        assert sim.current() == sim.view.index == number - 1
        assert sim.view.cameras["YZ"].isChecked() and not sim.timer.isActive()

    def assert_automatic(self, name):
        sim, w = self.sim, self.window
        assert sim.library.name == name and sim.library.sha256 == LIBRARIES[name]
        assert sim.counterbores.accessibleName() == "Counterbores"
        assert re.fullmatch(r"Counterbores\s*·\s*1 full nominal", sim.counterbores.text(), re.I)
        fit(sim.counterbores, w)
        fit(sim.explore, w)
        fit(sim.slider, w)
        assert sim.summary.text().startswith("2 of 3 features covered")
        assert [choice.hole.faces for choice in sim.study.choices] == [(42, 43), (68,), (62,)]
        assert {key: cam(sim.study)[key] for key in TALLY} == TALLY
        local = replace(sim.study, counterbores=())
        assert report(sim.study) == report(local) and cam(sim.study) == cam(local)
        assert sim.stock == analyze_stock(sim.source, local)
        assert not sim.stock.available, "The cover must not acquire cumulative stock"

    def long_record_details(self):
        library = load_cutters(self.paths[DENHAC], expected_sha256=LIBRARIES[DENHAC])
        row = library.rows[9]
        # Isolate the real row in memory so its long description appears in both stage roles.
        subset = replace(library, rows=(row,))
        assessment, = simulate(self.sim.source, subset).counterbores
        assert all(stage.tool is row for stage in assessment.stages)
        description = self.records[DENHAC][9]["description"].strip()
        assert len(description) == 136 and escape(description) != description
        panel = CompoundPanel()
        container = W.QWidget(self.window)
        panel.setParent(container)
        try:
            panel.present((assessment.profile, 1), assessment=assessment)
            for role in ROLES:
                name = f"{role}: Row 10 · {description}"
                assert name in panel.detail.accessibleDescription()
                assert escape(name) in panel.detail.toolTip()
                assert name not in panel.detail.toolTip()
            assert description not in panel.detail.text()
        finally:
            container.deleteLater()

    def command(self, query, button, *, activate=False, present=True):
        def verify(dialog):
            assert dialog.query.hasFocus(), focus_name(W.QApplication.focusWidget())
            QTest.keyClicks(dialog.query, query)
            assert dialog.results.count() == int(present), query
            if present:
                entry = dialog.entries[dialog.results.currentItem().data(Qt.UserRole)]
                assert entry[1] is button, entry
            if activate:
                QTest.keyClick(dialog.query, Qt.Key_Return)
            else:
                escape_dialog(dialog)
        return CommandDialog, verify

    def fit_dialog(self, dialog, table, *controls, section=True):
        assert dialog.width() <= self.window.width() and dialog.height() <= self.window.height()
        assert table.viewport().height() >= 28 and not table.horizontalScrollBar().isVisible()
        targets = (table, dialog.profile_panel.scope, dialog.compound, *controls)
        if section:
            targets += (dialog.profile_panel.section,)
        for widget in targets:
            fit(widget, dialog)

    def assignments(self, dialog, name, text, *, prefix=""):
        exact = dialog.compound.accessibleDescription()
        tip = unescape(dialog.compound.toolTip())
        assert re.search("Full nominal", text)
        for role, (eligible, ties) in zip(ROLES, EXPECTED_ROWS[name], strict=True):
            winner, *other = ties
            record = self.records[name][winner - 1]
            diameter, flute = native_dimensions(record)
            guid = record["guid"].strip("{}").lower()
            assert re.search(rf"{role}[^\n]*Row {winner}\b[^\n]*Ø{diameter:g} mm[^\n]*\({len(ties)} tied\)", text), text
            assert f"{prefix}{role}: Row {winner} · {record['description']}" in exact, exact
            assert f"Fusion ID {guid} · LCF {flute:.12g} mm · {len(eligible)} eligible" in exact
            tied = ", ".join(f"Row {row} ({self.records[name][row - 1]['guid'].strip('{}').lower()})" for row in ties)
            assert f"Tied records: {tied}" in exact and f"Tied records: {tied}" in tip
            assert guid in tip
        if name in (CARBIDE, LANGMUIR):
            # A single genuine record may be shown twice with independent stage roles.
            winner = EXPECTED_ROWS[name][0][1][0]
            assert len(re.findall(rf"Row {winner}\b", text)) == 2, text

    def whole_result(self, dialog, number, library, *, against=None, concise=False):
        panel = dialog.profile_panel
        section = panel.section
        wall = WALL[number]
        text, exact = dialog.compound.text(), dialog.compound.accessibleDescription()
        assert panel.isVisible() and "Counterbore" in panel.scope.text()
        assert all(stage in text for stage in STAGE_GEOMETRY)
        assert f"Selected wall F{wall}" in text and "Shoulder F64 at 3 mm" in text
        assert "wide mouth F29" in text and "Pilot exit F42" in exact
        assert re.search(r"29\.208, 15\.1909, -11\.7.*Outward axis 0, 0, -1", exact)
        assert section.isVisible() is (not concise)
        if not concise:
            assert section.selected == wall - 1 and section.target["shoulder_face"] == 63
            assert tuple(stage["face"] for stage in section.target["stages"]) == (62, 68)
            assert f"Selected wall F{wall}." in section.accessibleDescription()
        text_limits = ("Nominal disk envelope only", "approach", "shoulder transition", "shafts and holders",
                       "registration", "fixture", "machine clearance", "real stock")
        assert all(limit in text for limit in text_limits), text
        totals = r"Nominal 166\.253 mm³\s*·\s*Covered 166\.253 mm³\s*·\s*Remaining 0(?:\.000)? mm³"
        if against is None:
            assert re.search(totals, text) and section.coverage == (True, True)
            self.assignments(dialog, library, panel.scope.text() + "\n" + text)
        else:
            assert len(re.findall(totals, exact)) == 2
            for letter, name in (("A", library), ("B", against)):
                line, = (line for line in text.splitlines() if re.match(rf"{letter}\s*·", line))
                self.assignments(dialog, name, line, prefix=letter + " ")
            assert "Local result above" in text

    def locate(self, browser, number, keyboard):
        before = self.snapshot()
        wall = WALL[number]
        assert browser.locate.text() == f"Locate F{wall}"
        if keyboard:
            tab_to(browser, browser.locate)
            start = lambda: QTest.keyClick(browser.locate, Qt.Key_Space)
        else:
            start = lambda: click(browser.locate)

        def inspect(dialog):
            assert dialog.title.text() == "Counterbore"
            entry = dialog.entries[dialog.current]
            assert entry.faces == (62, 68, 63) and entry.target["shoulder_face"] == 63
            assert dialog.selected == dialog.face.currentData() == dialog.canvas.selected == wall - 1
            assert dialog.part._faces == {wall - 1}
            assert self.snapshot() == before
            if number == 2:
                self.capture(dialog, "locate-pilot")
            escape_dialog(dialog)

        modal_run(start, (RegionDialog, inspect))
        assert browser.locate.hasFocus(), focus_name(W.QApplication.focusWidget())
        assert browser._index() == number - 1 and self.snapshot() == before

    def browser(self, dialog, library, before, *, keyboard, full_walk=True):
        assert dialog.table.hasFocus() and dialog._index() == 1
        assert dialog.table.item(dialog.table.currentRow(), 4).text() == "Full"
        assert dialog.detail.toPlainText().startswith("Local result only\n")
        self.whole_result(dialog, 2, library)
        self.fit_dialog(dialog, dialog.table, dialog.locate, dialog.show_feature)
        if not full_walk:
            self.capture(dialog, "switched-pilot")
            escape_dialog(dialog)
            return
        if not keyboard:
            self.capture(dialog, "browser-pilot")
            self.locate(dialog, 2, False)
        item = dialog.table.item(indices(dialog.table).index(1 if keyboard else 2), 0)
        pointer_row(dialog.table, item)
        assert dialog.table.hasFocus()
        if keyboard:
            QTest.keyClick(dialog.table, Qt.Key_Down)
        assert dialog._index() == 2 and dialog.table.item(dialog.table.currentRow(), 4).text() == "Unsupported"
        assert dialog.detail.toPlainText().startswith("Local result only\n")
        assert "No cutter assigned" in dialog.detail.toPlainText()
        self.whole_result(dialog, 3, library)
        self.fit_dialog(dialog, dialog.table, dialog.locate, dialog.show_feature)
        if not keyboard:
            self.capture(dialog, "browser-wide-entry")
        else:
            self.locate(dialog, 3, True)
        pointer_row(dialog.table, dialog.table.item(indices(dialog.table).index(0), 0))
        assert dialog._index() == 0
        no_compound(dialog)
        QTest.keyClick(dialog.table, Qt.Key_F, Qt.ControlModifier)
        assert dialog.query.hasFocus()
        QTest.keyClicks(dialog.query, "F69")
        assert indices(dialog.table) == [1]
        self.whole_result(dialog, 2, library)
        dialog.coverage.setCurrentText("Unsupported")
        assert not indices(dialog.table) and not dialog.show_feature.isEnabled()
        no_compound(dialog)
        dialog.coverage.setCurrentText("All coverage")
        size = dialog.size()
        dialog.resize(size.width() + 12, size.height())
        self.whole_result(dialog, 2, library)
        assert dialog.query.text() == "F69" and self.snapshot() == before
        dialog.resize(size)
        escape_dialog(dialog)

    def inspect_pair(self, dialog, before, *, switch=False):
        sim = self.sim
        reference = simulate(sim.source, sim.library)
        candidate = dialog._studies[1]
        local = compare(replace(reference, counterbores=()), replace(candidate, counterbores=()))
        assert dialog.rows == local["features"]
        assert local["counts"]["library"] == local["counts"]["against"] == TALLY
        assert [row["remaining_delta_mm3"] for row in dialog.rows] == [0, 0, None]
        assert dialog.tree.hasFocus() and dialog.selected_index() == 1
        self.whole_result(dialog, 2, sim.library.name, against=candidate.library.name)
        self.fit_dialog(dialog, dialog.tree, dialog.change, dialog.focus, *dialog.details)
        if switch:
            click(dialog.change)
            return
        self.capture(dialog, "comparison-pilot")
        QTest.keyClick(dialog.tree, Qt.Key_Down)
        assert dialog.selected_index() == 2
        self.whole_result(dialog, 3, sim.library.name, against=candidate.library.name)
        pointer_row(dialog.tree, dialog.items[0])
        assert dialog.selected_index() == 0
        no_compound(dialog)
        assert not filter_rows(dialog, "Lost full coverage")
        assert dialog.selected_index() is None and not dialog.focus.isEnabled()
        no_compound(dialog)
        assert filter_rows(dialog, "All features") == {1, 2, 3}
        assert self.snapshot() == before
        escape_dialog(dialog)

    def inspect_set(self, dialog, before):
        tree = dialog.tree
        assert tree.hasFocus() and tree.topLevelItemCount() == 2
        live = self.sim.library.name
        self.whole_result(dialog, 2, live, against=CARBIDE, concise=True)
        QTest.keyClick(tree, Qt.Key_Down)
        chosen = tree.topLevelItem(1)
        assert tree.currentItem() is chosen and LANGMUIR in chosen.data(0, Qt.AccessibleTextRole)
        self.whole_result(dialog, 2, live, against=LANGMUIR, concise=True)
        self.fit_dialog(dialog, tree, dialog.inspect, dialog.summary, section=False)
        self.capture(dialog, "library-set-langmuir")

        def inspect(pair):
            assert pair.selected_index() == 1
            self.whole_result(pair, 2, live, against=LANGMUIR)
            escape_dialog(pair)

        modal_run(lambda: QTest.keyClick(tree, Qt.Key_Return), (Comparison, inspect))
        assert tree.hasFocus() and tree.currentItem() is chosen
        assert self.snapshot() == before
        with self.stale_body_evidence("regions"):
            dialog.resize(dialog.width(), dialog.height() + 12)
            no_compound(dialog)
            assert tree.currentItem() is chosen and dialog.summary.text()
        escape_dialog(dialog)

    def command_availability(self, before):
        w, sim = self.window, self.sim
        for query, button in ((BROWSE, w.cam_button), (COMPARE, sim.delta)):
            for visible in (True, False):
                (button.setEnabled if visible else button.setVisible)(False)
                try:
                    modal_run(self.command_shortcut, self.command(query, button, present=False))
                finally:
                    (button.setEnabled if visible else button.setVisible)(True)
        click(w.inspector_button)
        assert not sim.panel.isVisible() and not sim.delta.isVisible() and not sim.explore.isVisible()
        modal_run(self.command_shortcut, self.command(COMPARE, sim.delta, present=False))
        modal_run(self.command_shortcut, self.command(BROWSE, w.cam_button))
        click(w.inspector_button)
        self.unchanged(before)

    def command_shortcut(self):
        QTest.keyClick(self.window, Qt.Key_K, Qt.ControlModifier)

    @contextmanager
    def stale_body_evidence(self, field):
        body = self.sim.source
        initial = getattr(body, field)
        stale = None if field == "regions" else replace(initial)
        object.__setattr__(body, field, stale)
        try:
            yield
        finally:
            object.__setattr__(body, field, initial)

    def stale_browser(self, field, before):
        def inspect(dialog):
            self.whole_result(dialog, 2, COPENHAGEN)
            with (patch.object(RegionDialog, "exec", side_effect=AssertionError("Opened stale geometry")),
                  self.stale_body_evidence(field)):
                click(dialog.locate)
                no_compound(dialog)
                assert not dialog.locate.isEnabled()
                assert dialog.detail.toPlainText() and dialog._index() == 1
            escape_dialog(dialog)

        modal_run(lambda: click(self.sim.explore), (FeatureBrowser, inspect))
        self.unchanged(before)

    def stale_comparison(self, before):
        def inspect(dialog):
            self.whole_result(dialog, 2, COPENHAGEN, against=CARBIDE)
            with self.stale_body_evidence("regions"):
                dialog.tree.sortItems(0, Qt.DescendingOrder)
                no_compound(dialog)
                assert dialog.details[0].text() and dialog.selected_index() == 1
                pointer_row(dialog.tree, dialog.items[2])
                no_compound(dialog)
                assert dialog.details[0].text() and dialog.selected_index() == 2
            pointer_row(dialog.tree, dialog.items[1])
            self.whole_result(dialog, 2, COPENHAGEN, against=CARBIDE)
            with self.stale_body_evidence("index"):
                dialog.resize(dialog.width(), dialog.height() + 12)
                no_compound(dialog)
                assert dialog.details[0].text() and dialog.selected_index() == 1
            escape_dialog(dialog)

        self.chooser([self.paths[CARBIDE]], self.compare_click, (Comparison, inspect))
        self.unchanged(before)

    def replacement(self):
        sim = self.sim
        self.open_model(PLATFORM)
        assert not sim.counterbores.isVisible() and not sim.counterbores.text()
        assert not sim.study.counterbores
        self.matched_opening(9)
        before = self.snapshot()

        def inspect(dialog):
            assert dialog._index() == 8 and dialog.profile_panel.section.selected == 2
            assert dialog.profile_panel.scope.text() == "Compound coverage unassessed"
            assert "Measured countersink" in dialog.compound.text()
            assert "Local result only" in dialog.detail.toPlainText()
            self.fit_dialog(dialog, dialog.table, dialog.locate, dialog.show_feature)
            self.capture(dialog, "countersink-unassessed")
            escape_dialog(dialog)

        modal_run(lambda: click(sim.explore), (FeatureBrowser, inspect))
        self.unchanged(before)

    def width_case(self, width, height):
        w, sim = self.window, self.sim
        self.resize(width, height)
        assert sim.connect_file(self.paths[COPENHAGEN])
        self.open_model(BOTTOM)
        self.matched_opening()
        self.assert_automatic(COPENHAGEN)
        self.long_record_details()
        before = self.snapshot()
        assert before["slider"] == RESUME
        self.capture(w, "automatic-copenhagen")

        modal_run(lambda: click(sim.explore),
                  (FeatureBrowser, lambda dialog: self.browser(dialog, COPENHAGEN, before, keyboard=False)))
        pointer_focus = W.QApplication.focusWidget()
        assert pointer_focus is sim.explore, focus_name(pointer_focus)
        self.unchanged(before)

        origin = W.QApplication.focusWidget()
        modal_run(self.command_shortcut, self.command(BROWSE, w.cam_button, activate=True),
                  (FeatureBrowser, lambda dialog: self.browser(dialog, COPENHAGEN, before, keyboard=True)))
        keyboard_focus = W.QApplication.focusWidget()
        assert keyboard_focus is origin, (focus_name(origin), focus_name(keyboard_focus))
        self.unchanged(before)
        print(f"CAM offscreen {width} browser focus returned to {focus_name(keyboard_focus)}", flush=True)

        self.chooser([], self.compare_click)
        self.unchanged(before)
        self.chooser([self.paths[CARBIDE]], self.command_shortcut,
                     self.command(COMPARE, sim.delta, activate=True),
                     (Comparison, lambda dialog: self.inspect_pair(dialog, before)))
        assert sim.delta.hasFocus(), focus_name(W.QApplication.focusWidget())
        self.unchanged(before)
        self.chooser([self.paths[CARBIDE], self.paths[LANGMUIR]], self.compare_click,
                     (LibraryOverview, lambda dialog: self.inspect_set(dialog, before)))
        self.unchanged(before)
        self.command_availability(before)
        for field in ("regions", "index"):
            self.stale_browser(field, before)
        self.stale_comparison(before)

        if width == 1024:
            for edge, rail in ((1149, 52), (1150, 72), (width, 52)):
                self.resize(edge, height)
                assert w.rail.width() == rail
                self.unchanged(before)
        self.chooser([self.paths[LANGMUIR]], self.compare_click,
                     (Comparison, lambda dialog: self.inspect_pair(dialog, before, switch=True)))
        self.assert_automatic(LANGMUIR)
        bar = sim.analysis_scroll.verticalScrollBar()
        assert bar.value() == bar.minimum(), (bar.value(), bar.minimum(), bar.maximum())
        self.capture(w, "automatic-after-switch")
        assert sim.current() == 1 and sim.slider.value() == STEPS
        assert sim.study == simulate(sim.source, sim.library)
        after = self.snapshot()
        assert after["study"] != before["study"] and after["library"] != before["library"]
        for key in ("source", "index", "receipt", "review", "drafts", "camera", "opening", "preference"):
            assert after[key] == before[key], key
        modal_run(lambda: click(sim.explore),
                  (FeatureBrowser, lambda dialog: self.browser(dialog, LANGMUIR, after,
                                                              keyboard=False, full_walk=False)))
        self.unchanged(after)

        def show(dialog):
            QTest.keyClick(dialog.table, Qt.Key_Down)
            self.whole_result(dialog, 3, LANGMUIR)
            QTest.keyClick(dialog.table, Qt.Key_Return)

        modal_run(self.command_shortcut, self.command(BROWSE, w.cam_button, activate=True), (FeatureBrowser, show))
        assert sim.current() == 2 and sim.slider.value() == 2 * STEPS and sim.view.hasFocus()
        assert sim.study.choices[2].hole.faces == (62,) and not sim.timer.isActive()
        self.replacement()
        print(f"PASS offscreen counterbore {width}", flush=True)

    def run(self):
        w = self.window
        w.resize(*SIZES[0])
        w.show()
        w.activateWindow()
        wait(w.isActiveWindow)
        try:
            # The shared snapshot verifies that a session comparison leaves startup settings intact.
            memory = self.sim.memory
            assert memory.record.is_relative_to(self.private) and memory.read() is None
            memory.remember(self.paths[COPENHAGEN], LIBRARIES[COPENHAGEN])
            for size in SIZES:
                self.width_case(*size)
        finally:
            w.hide()
            w.recovery.release()
            self.app.processEvents()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("steps", type=Path, metavar="STEP_FOLDER")
    parser.add_argument("libraries", type=Path, metavar="LIBRARY_FOLDER")
    parser.add_argument("--views", type=Path, metavar="NEW_DIR")
    args = parser.parse_args()
    runpy.run_path(str(ROOT / "launch.py"))["verify"]()
    assert os.environ.get("QT_QPA_PLATFORM") == "offscreen", "Use tools/quiet_check.py"
    names = {name: (args.steps, MODELS[name]) for name in (BOTTOM, PLATFORM)}
    names.update({name: (args.libraries, LIBRARIES[name]) for name in (COPENHAGEN, CARBIDE, LANGMUIR, DENHAC)})
    paths = {name: (folder / name).resolve(strict=True) for name, (folder, _) in names.items()}

    def originals():
        for name, path in paths.items():
            assert not path.is_relative_to(ROOT), path
            pinned(path, names[name][1])

    originals()
    if args.views:
        assert not args.views.resolve().is_relative_to(ROOT)
        args.views.mkdir(mode=0o700)
    try:
        with TemporaryDirectory(prefix="qcam-counterbore-view-") as private:
            CounterboreCheck(Path(os.environ["QCAM_READER_PYTHON"]), paths,
                             Path(private).resolve(), args.views).run()
    finally:
        originals()


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions")
    main()

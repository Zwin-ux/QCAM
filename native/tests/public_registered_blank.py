"""Exercise the NIST spacer and stock comparison and remeasurement in offscreen CAM."""
import argparse
from hashlib import sha256
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# This harness verifies the sealed tree before importing Qt.
from tests.public_stock_registration_native import RegistrationCheck, close_keys, fields
from tests.public_stock_comparison_view import DIALOG, SIZES, click, displayed, texts, wait
from tests.public_blank import PART_SHA, STOCK_SHA, PART_GEOMETRY, STOCK_GEOMETRY, EXPECTED
from tests.public_cutters import FILES
from tests.public_library_set import modal_run
from tests.public_stock_comparison import near
from tests.public_stock_registration import envelope
from PySide6.QtTest import QTest
from qcam_core import stock_comparison
from qcam_core.review_brief import encode
from qcam_core.study_report import report
from qcam_native.qt_compat import Qt, QtCore as C, QtWidgets as W
from qcam_native.recovery import DraftShelf
from qcam_native.workspace import MainWindow

LIBRARY = "Denhac.json"
PINS = ((PART_SHA, PART_GEOMETRY), (STOCK_SHA, STOCK_GEOMETRY))
RECORD = envelope({
    "schema": "qcam.stock-registration/1", "frame": "part-model/exported-stock-translation",
    "units": "mm", "offset": ["1", "0", "0"],
    "part": {"step_sha256": PART_SHA, "geometry_sha256": PART_GEOMETRY},
    "stock": {"step_sha256": STOCK_SHA, "geometry_sha256": STOCK_GEOMETRY},
})


class BlankCheck(RegistrationCheck):
    def mount(self):
        w, sim = self.w, self.sim
        previous = sim.source
        assert w.open_path(self.plates[0], preview=True), w.alert.text()
        wait(lambda: not w.job, "Spacer import did not finish")
        assert sim.active and sim.source is w.doc.primary and sim.source is not previous
        assert sim.study is sim.view.study and sim.study.library is sim.library
        assert sim.library.sha256 == FILES[LIBRARY][0] and not sim.stock.available
        assert sim.summary.text() == "2 of 7 features covered" and sim.study.other_faces == 20
        assert "1 unresolved" in sim.issue.accessibleName() and "4 unsupported" in sim.issue.accessibleName()
        covered = [i for i, choice in enumerate(sim.study.choices) if choice.tool is not None]
        assert [sim.study.choices[i].tool.row for i in covered] == [3, 3]
        sim.pause()
        sim.slider.setValue(covered[0] * 1000 + 375)
        assert sim.current() == covered[0] and sim.play.isEnabled()
        self.scroll_to_action()

    def snapshot(self):
        # The spacer has unsupported and unresolved features with no assigned tool.
        w, sim = self.w, self.sim
        assert not sim.timer.isActive() and not w.job and not sim.stock.available
        return (id(w.doc), w.ticket, w.review_epoch, w.generation, w.dirty, w.draft,
                encode(w.review_document(), w.stock, w.pin), tuple(w.history), tuple(w.redo_history),
                id(sim.source), id(sim.study), id(sim.view.study), id(sim.library), report(sim.study),
                id(sim.stock), sim.current(), sim.slider.value(), sim.scenes.currentIndex(),
                sim.view.camera_pose(), w.pages.currentWidget(), w.mode)

    def identity(self, dialog, part_index, stock_index=None):
        assert part_index == 0
        for i, (role, body) in enumerate((("Part", dialog.request.source), ("Stock", dialog.stock))):
            if i == 1 and stock_index is None:
                continue
            digest, geometry = PINS[i]
            assert body.unit == "mm" and body.key == "step:" + digest
            assert body.index.geometry_digest == geometry and body.name == self.plates[i].name
            assert any(role in t and body.name in t and digest[:12] in t for t in texts(dialog))
            assert any(role in t and body.key in t and geometry in t
                       for t in texts(dialog, "accessibleName"))

    def check_result(self, dialog, dx):
        self.stock_controls(dialog)
        self.identity(dialog, 0, 1)
        assert "Orientation is fixed" in dialog.scope.text()
        assert "Geometric estimate at this translation" in texts(dialog)
        result = dialog.comparison
        assert result is not None and dialog.view.result is result.difference, dialog.status.text()
        assert fields(dialog) == (str(dx), "0", "0") and result.offset == (dx, 0, 0)
        assert dialog.save_registration_button.isEnabled()
        expected = EXPECTED[dx]
        assert result.short == (dx == 1) and len(result.difference.removed) == int(dx == 1)
        assert result.difference.added and dialog.view.regions.currentIndex() == 0
        totals = [t for t in texts(dialog) if "Shared volume" in t]
        totals.extend(t for t in texts(dialog.view.detail) if "mm³" in t)
        values = result.shared_mm3, result.excess_mm3, result.shortfall_mm3
        for amount, actual, shown in zip(expected, values, totals, strict=True):
            near(actual, amount)
            displayed(shown, amount)
            assert any(f"{actual!r} mm³" in t for t in texts(dialog, "accessibleName"))
        assert sum(dialog.view.regions.itemText(i).startswith("Shortfall")
                   for i in range(dialog.view.regions.count())) == int(dx == 1)

    def layers(self, dialog):
        view = dialog.view
        canvas, controls = view.canvas, view.layers
        result = dialog.comparison
        assert [b.text() for b in controls.values()] == ["Changes", "Part", "Stock", "Overlay"]
        assert all(b.isVisible() and b.isEnabled() and b.visibleRegion().boundingRect() == b.rect()
                   and b.fontMetrics().horizontalAdvance(b.text()) <= b.contentsRect().width()
                   for b in controls.values())

        def check():
            assert dialog.comparison is result and view.result is result.difference
            assert view.regions.currentIndex() == 0 and dialog.save_registration_button.isEnabled()
            return canvas.angles, canvas._frame, canvas._zoom, canvas._pan.x(), canvas._pan.y()

        def pixels(mode):
            canvas.grab()
            assert mode == canvas.layer
            assert [k for k, b in controls.items() if b.isChecked()] == [mode]
            assert canvas.accessibleName() == controls[mode].accessibleName()
            return sha256(canvas._cache[0].constBits()).digest()

        pose = check()
        drawn = {pixels("changes")}
        self.search(dialog, activate=controls["before"])
        drawn.add(pixels("before"))
        self.capture(dialog, "blank-part")
        assert check() == pose
        click(controls["after"])
        drawn.add(pixels("after"))
        self.capture(dialog, "blank-stock")
        assert check() == pose
        controls["after"].setFocus()
        QTest.keyClick(controls["after"], Qt.Key_Tab)
        assert controls["overlay"].hasFocus()
        QTest.keyClick(controls["overlay"], Qt.Key_Space)
        drawn.add(pixels("overlay"))
        assert len(drawn) == 4 and check() == pose
        self.capture(dialog, "blank-overlay")
        assert not any(button is controls["overlay"] for _, button, _ in dialog.actions_here())
        for flag in ("setVisible", "setEnabled"):
            getattr(controls["before"], flag)(False)
            assert not any(button is controls["before"] for _, button, _ in dialog.actions_here())
            getattr(controls["before"], flag)(True)
        view.regions.setCurrentIndex(1)
        assert canvas.layer == "changes"
        view.regions.setCurrentIndex(0)
        self.search(dialog, activate=controls["after"], invalidate=lambda: dialog.axes[0].setText("1"))
        assert dialog.comparison is None and view.result is None and canvas.layer == "changes"
        assert not any(b.isEnabled() for b in controls.values())
        assert not any(button in controls.values() for _, button, _ in dialog.actions_here())

    def exercise(self, record):
        def measure(dialog):
            self.arrange(dialog)
            self.choose(dialog, self.plates[1])
            for dx in (0, 1, -1):
                # Arrange starting focus in offscreen Qt before traversing XYZ.
                dialog.choose_button.setFocus()
                self.write_pose(dialog, (dx, 0, 0))
                assert dialog.view.result is None and not dialog.save_registration_button.isEnabled()
                self.compare(dialog, keyboard=True)
                self.check_result(dialog, dx)
                if dx == 0:
                    self.capture(dialog, "blank-registered")
                    self.layers(dialog)
                if dx == 1:
                    view = dialog.view
                    view.regions.setFocus()
                    QTest.keyClick(view.regions, Qt.Key_End)
                    assert view.regions.currentText() == "Shortfall 1"
                    self.region_details(view, dialog.comparison.difference.removed[0], "Shortfall")
                    click(view.cameras["YZ"])
                    click(view.frame_button)
                    self.capture(dialog, "blank-shortfall")
                    self.save(dialog, record)
                    assert record.read_bytes() == RECORD
            close_keys(dialog)

        def restore(dialog):
            self.arrange(dialog)
            assert dialog.stock is None and not dialog.save_registration_button.isEnabled()

            def select(parent, caption, directory, pattern):
                assert parent is dialog and Path(directory).is_absolute()
                if picker.call_count == 1:
                    assert "*.qstock" in pattern and "registration" in caption.casefold()
                    return str(record), ""
                assert picker.call_count == 2 and "*.stp" in pattern
                assert STOCK_SHA[:12] in caption and "X 1, Y 0, Z 0 mm" in caption
                return str(self.plates[1]), ""

            with patch.object(W.QFileDialog, "getOpenFileName", side_effect=select) as picker, \
                    patch.object(stock_comparison, "assess", wraps=stock_comparison.assess) as measured:
                click(dialog.open_registration_button)
                wait(lambda: not dialog.busy and dialog.open_registration_button.isEnabled(),
                     "Registration did not settle")
                assert picker.call_count == 2 and "Comparison remeasured" in dialog.status.text()
                measured.assert_called_once()
                part, stock = measured.call_args.args[:2]
                assert part is not self.sim.source and part.raw == self.sim.source.raw
                assert stock is dialog.stock and measured.call_args.kwargs["offset"] == (1, 0, 0)
            self.check_result(dialog, 1)
            self.capture(dialog, "blank-reopened")
            close_keys(dialog)

        for interaction in (measure, restore):
            self.mount()
            before = self.snapshot()
            modal_run(lambda: click(self.sim.stock_compare), (DIALOG, interaction))
            assert self.snapshot() == before and record.read_bytes() == RECORD
        print(f"PASS offscreen registered blank {self.w.width()}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("part", "stock", "libraries"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--views", type=Path)
    args = parser.parse_args()
    assert os.environ.get("QT_QPA_PLATFORM") == "offscreen"
    assert Path.home() == Path(os.environ["XDG_CONFIG_HOME"])
    models = args.part.absolute(), args.stock.absolute()
    library = args.libraries.absolute() / LIBRARY

    def verify():
        for path, digest in zip((*models, library), (PART_SHA, STOCK_SHA, FILES[LIBRARY][0]), strict=True):
            assert sha256(path.read_bytes()).hexdigest() == digest, path.name

    verify()
    if args.views:
        assert not args.views.resolve().is_relative_to(ROOT)
        args.views.mkdir(mode=0o700)
    app = W.QApplication([])
    assert app.platformName() == "offscreen"
    try:
        with TemporaryDirectory(prefix="qcam-registered-blank-") as temp:
            directory = Path(temp).resolve()
            shelf = DraftShelf(directory / "Drafts")
            w = MainWindow(reader_python=Path(os.environ["QCAM_READER_PYTHON"]), recovery=shelf.new())
            check = BlankCheck(w, shelf, models, {LIBRARY: library}, args.views)
            try:
                w.show()
                assert w.simulation.connect_file(library, expected_sha256=FILES[LIBRARY][0])
                for width, height in SIZES:
                    w.resize(width, height)
                    w.activateWindow()
                    QTest.qWait(45)
                    assert w.size() == C.QSize(width, height)
                    check.exercise(directory / f"Translation-{width}.qstock")
            finally:
                w.close()
                app.processEvents()
    finally:
        verify()


if __name__ == "__main__":
    main()

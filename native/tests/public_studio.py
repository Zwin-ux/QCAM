"""Exercise the common navigation with and without an open source model."""
import argparse
import os
from pathlib import Path
import runpy
import sys

ROOT = Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT / "launch.py"))["verify"]()
sys.path.insert(0, str(ROOT))

from PySide6.QtTest import QTest
from qcam_native.qt_compat import Qt, QtWidgets as W
from qcam_native.navigation import enabled
from qcam_native.workspace import MainWindow
from tests.public_workbench import modal, wait
from tests.public_stock import PLATES
from tests.public_cutters import FILES
from hashlib import sha256


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("plate", type=Path)
    parser.add_argument("libraries", type=Path)
    parser.add_argument("--views", type=Path)
    args = parser.parse_args()
    if args.views:
        assert not args.views.resolve().is_relative_to(ROOT)
        args.views.mkdir(mode=0o700)
    plate = args.plate.absolute()
    tools = args.libraries.absolute() / "Copenhagen.tools"
    assert "step:" + sha256(plate.read_bytes()).hexdigest() == PLATES[1][0]
    assert sha256(tools.read_bytes()).hexdigest() == FILES[tools.name][0]
    app = W.QApplication([])
    w = MainWindow(reader_python=Path(os.environ["QCAM_READER_PYTHON"]))
    sim = w.simulation

    def capture(widget, name):
        QTest.qWait(50)
        assert widget.width() <= w.width() and widget.height() <= w.height()
        if args.views:
            assert widget.grab().save(str(args.views / f"{name}-{w.width()}.png"))

    def commands(check):
        w.activateWindow()
        QTest.qWait(50)
        modal(lambda: QTest.keyClick(w, Qt.Key_K, Qt.ControlModifier), check)

    def inventory(dialog):
        assert dialog.query.hasFocus()
        dialog.query.setText("unavailable action")
        assert dialog.results.count() == 0
        QTest.keyClick(dialog.query, Qt.Key_Return)
        assert dialog.isVisible()
        dialog.query.clear()
        QTest.keyClick(dialog.query, Qt.Key_Down)
        assert dialog.results.currentRow() == 1
        QTest.keyClick(dialog.query, Qt.Key_Up)
        assert dialog.results.currentRow() == 0
        dialog.query.setText("inventory")
        assert dialog.results.count() == 1
        QTest.keyClick(dialog.query, Qt.Key_Return)

    def catalog_search(dialog):
        catalog = w.catalog
        controls = [button for _,button,_ in dialog.entries]
        assert catalog.open_button in controls and catalog.empty_button in controls
        assert not catalog.edit.isVisible() and catalog.edit not in controls
        assert not catalog.export_button.isEnabled() and catalog.export_button not in controls
        for query, target in (("open catalog", catalog.open_button),
                              ("new catalog", catalog.empty_button)):
            dialog.query.setText(query)
            assert dialog.results.count() == 1
            item = dialog.results.currentItem()
            assert dialog.entries[item.data(Qt.UserRole)][1] is target
        capture(dialog, "catalog-command")
        QTest.keyClick(dialog.query, Qt.Key_Escape)

    def disabled_catalog(dialog):
        assert not w.catalog.shelf.isEnabled()
        for query in ("open catalog", "new catalog", "import", "duplicate"):
            dialog.query.setText(query)
            assert dialog.results.count() == 0
        QTest.keyClick(dialog.query, Qt.Key_Escape)

    def show_plan(dialog):
        dialog.query.setText("camera")
        assert dialog.results.count() == 5
        capture(dialog, "commands")
        dialog.query.setText("Plan")
        assert dialog.results.count() == 1
        QTest.keyClick(dialog.query, Qt.Key_Return)

    def escape(dialog):
        QTest.keyClick(dialog.query, Qt.Key_Escape)

    def locate(dialog, pairs):
        for query, target in pairs:
            assert target.isVisible() and target.isEnabled()
            dialog.query.setText(query)
            hits=[dialog.entries[dialog.results.item(i).data(Qt.UserRole)][1]
                  for i in range(dialog.results.count())]
            assert hits.count(target)==1 and all(b.isVisible() and b.isEnabled() for b in hits)
        escape(dialog)

    try:
        w.show()
        for width, height in ((1024,680),(1440,900)):
            w.resize(width, height)
            w.activateWindow()
            QTest.qWait(100)
            assert w.size().width() == width and w.size().height() == height
            assert w.home.isVisible() and (w.rail.width() < 60) == (width < 1150)
            assert not w.cam_button.isVisible()
            capture(w, "home")
            commands(inventory)
            assert w.catalog.isVisible()
            capture(w, "catalog")
            commands(catalog_search)
            QTest.mouseClick(w.catalog.add, Qt.LeftButton)
            assert w.catalog.operation == "create"
            commands(disabled_catalog)
            capture(w, "new-item")
            QTest.mouseClick(w.catalog.cancel, Qt.LeftButton)
            assert not w.catalog.operation and w.catalog.shelf.isEnabled()
            QTest.mouseClick(w.nav["review"], Qt.LeftButton)
            assert w.desk.isVisible()
            capture(w, "reviews")
            commands(lambda d:locate(d,(("open step",w.desk.empty_open),
                                        ("open folder",w.desk.empty_folder))))
            assert not w.desk.open_button.isVisible()
            assert w.desk.open_button not in [button for _,button,_ in enabled(w)]
            QTest.mouseClick(w.nav["setup"], Qt.LeftButton)
            assert w.home.isVisible()
        assert w.open_path(tools) and w.open_path(plate, preview=True)
        wait(lambda: not w.job)
        assert sim.active and w.cam_button.isVisible() and sim.progress.value() == 21
        for width, height in ((1024,680),(1440,900)):
            w.resize(width, height)
            QTest.qWait(70)
            study = sim.study
            assert w.size().width() == width and w.size().height() == height
            camera = sim.stock_view
            assert camera.isVisible()
            assert camera.cameras["3D"].isChecked()
            commands(show_plan)
            assert camera.cameras["Plan"].isChecked()
            assert camera.cameras["Plan"].text()=="YZ"
            camera.grab()
            assert set(camera.cube.faces)=={0}
            assert sim.study is study and sim.current() == 0
            capture(w,"plan")
            QTest.mouseClick(camera.cameras["Low"], Qt.LeftButton)
            assert camera.cameras["Low"].isChecked()
            QTest.keyClick(camera, Qt.Key_Right)
            assert not any(b.isChecked() for b in camera.cameras.values())
            QTest.keyClick(camera, Qt.Key_Home)
            assert camera.cameras["3D"].isChecked()
            for key,axis in ((Qt.Key_2,2),(Qt.Key_3,1),(Qt.Key_4,0)):
                QTest.keyClick(camera,key)
                camera.grab()
                assert set(camera.cube.faces)=={axis} and bool(camera._hits)==(axis==0)
            QTest.keyClick(camera,Qt.Key_1)
            camera.grab()
            assert len(camera.cube.faces)==3
            capture(w,"stock")
            QTest.mouseClick(sim.buttons[1], Qt.LeftButton)
            commands(escape)
            assert not any(b in camera.cameras.values() for _, b, _ in enabled(w))
            assert sim.view.isVisible()
            capture(w,"openings")
            QTest.mouseClick(sim.buttons[0], Qt.LeftButton)
            assert w.cam_button.isChecked()
            if width == 1024:
                QTest.mouseClick(w.nav["setup"], Qt.LeftButton)
            else:
                # The offscreen plugin does not always reactivate the parent
                # after dismissing a modal search. Dispatch to the focused view.
                w.activateWindow()
                camera.setFocus()
                wait(lambda: w.isActiveWindow() and camera.hasFocus())
                QTest.keyClick(camera, Qt.Key_1, Qt.ControlModifier)
            assert w.nav["setup"].isChecked()
            assert not sim.active and w.cam_button.isVisible() and not w.cam_button.isChecked()
            assert w.plate_button.isVisible() and w.sketch_button.isVisible()
            assert w.can_resume() and w.nav["setup"].isChecked()
            capture(w, "inspect")
            commands(lambda d:locate(d,(("save review",w.brief.save),)))
            QTest.mouseClick(w.sim_button, Qt.LeftButton)
            assert sim.active
        assert not w.dirty
        print("PASS workspace, reviews, inventory, command filtering, camera controls and keyboard at two widths")
    finally:
        w.close()
        app.processEvents()


if __name__ == "__main__":
    main()

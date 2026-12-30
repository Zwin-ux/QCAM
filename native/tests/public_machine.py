"""Verify the native VF-2SS scale illustration on original public STEP plates."""
import argparse
from dataclasses import replace
import math
import os
from pathlib import Path
import sys
from threading import Event

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtTest import QTest
from qcam_core.cutter_library import load_cutters
from qcam_core.machine_reference import DRAWN, LISTED, TRAVEL_MM, illustrate
from qcam_core.plate_stock import analyze_stock
from qcam_core.setup_project import digest, import_step
from qcam_core.simulation import simulate
from qcam_native.machine_view import MachineView
from qcam_native.qt_compat import Qt, QtCore as C, QtWidgets as W
from qcam_native.setup_widgets import STYLE
from tests.public_cutters import FILES


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("long_plate", "short_plate", "folder"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--views", type=Path, help="New external screenshot folder")
    parser.add_argument("--rev", type=Path, help="Optional original REV-41-1793.STEP")
    parser.add_argument("--blind", type=Path, help="Original Ko-Base.STEP with four tilted blind holes")
    args = parser.parse_args()
    if args.views:
        if args.views.resolve().is_relative_to(ROOT):
            raise ValueError("Keep test captures outside the source tree.")
        args.views.mkdir(mode=0o700)
    assert TRAVEL_MM == (762, 406, 508)
    assert (DRAWN.length, DRAWN.width, DRAWN.pitch, DRAWN.slot) == (914, 368, 125, (16,16))
    assert (LISTED.length, LISTED.width, LISTED.pitch, LISTED.slot) == (914, 356, 125, (15.9,16))
    app = W.QApplication([])
    reader = Path(os.environ["QCAM_READER_PYTHON"])
    view = MachineView()
    view.setStyleSheet(STYLE)
    events = []
    view.picked.connect(events.append)
    view.picked.connect(lambda i: view.set_frame(i, 0.))
    records = [
        (args.long_plate, "7d339d45bc1b8324045a3fe8a59feb29a4a74ea79a6fd9fe31d2c618ea7a1911",
         (2.5,144,48), 69),
        (args.short_plate, "a028b681e9aa899326a5f32d244c432665659507f1b53c208d6fd3dba28c684f",
         (2.5,48,48), 21),
    ]
    if args.rev:
        records.append((args.rev, "6cb0558f0fa0e3baa04ea75446422660dce1b5aa831cbd8addccf7b14f2af298",
                        (3,45,24), 13))
    if args.blind:
        records.append((args.blind, "c52b54ae04da6d690318fe286540d6ee3036293ca82053d4bc976f185aafebf3",
                        (355.6000002,138.97253374,16.34412494), 4))

    def grab(label):
        view.clearFocus()
        app.processEvents()
        image = view.grab()
        assert not image.isNull()
        if args.views:
            assert image.save(str(args.views / f"{path.stem}-{Path(name).stem}-{label}.png"))
        return image.toImage()

    for path, checksum, size, count in records:
        assert digest(path.read_bytes()) == checksum
        body = import_step(path, reader, Event())
        for name, dimensions in (("Copenhagen.tools", (686, 470)), ("Carbide3D.json", (1102, 690))):
            library = load_cutters(args.folder / name)
            assert library.sha256 == FILES[name][0]
            study = simulate(body, library)
            stock = analyze_stock(body, study)
            plate = illustrate(study, stock, body)
            assert math.dist(plate.size, size) < 1e-7
            assert len(plate.rims) == count
            if path == args.blind:
                assert not stock.available
                assert all(c.hole.kind == "Blind hole" and abs(c.hole.depth-.5) < 1e-7
                           and abs(c.hole.diameter-6.1) < 1e-7 and c.hole.axis[2] < -.99
                           and abs(c.hole.axis[1]) > .08 for c in study.choices)
                assert plate.rims == tuple(c.hole.center for c in study.choices)
            else:
                assert stock.axis == 0
                assert all(abs(p[0]-body.mesh["bounds"][3]) < 1e-7 for p in plate.rims)
            for i in range(3):
                assert abs(plate.center[i] - body.mesh["bounds"][i] - size[i]/2) < 1e-7
            view.projection.setCurrentIndex(0)
            view.resize(*dimensions)
            view.bind(study, stock, body)
            view.show()
            view.clearFocus()
            app.processEvents()
            assert view.index == view.fraction == 0
            assert len(view.hits) == count and not view.issue
            # Independently project the near rim in the native isometric frame.
            for i, hit in view.hits:
                x,y,z = (a-b for a,b in zip(plate.rims[i], plate.center))
                screen = C.QPointF((x+y)/math.sqrt(2), (x-y-2*z)/math.sqrt(6))
                point = view.detail.center() + screen*view.detail_scale
                assert hit.contains(point) and view.detail.contains(point)
                events.clear()
                QTest.mouseClick(view, Qt.LeftButton, pos=point.toPoint())
                assert events == [i] and view.index == i
            view.set_frame(0, .55)
            image = grab("travel")
            fit_scale = view.detail_scale
            for _ in range(6):
                QTest.keyClick(view, Qt.Key_Plus)
            app.processEvents()
            assert view.detail_scale > 2*fit_scale
            assert view.detail.contains(view.hits[0][1].boundingRect().center())
            assert all(view._hit(path.boundingRect().center()) is None for _, path in view.hits
                       if not view.detail.contains(path.boundingRect().center()))
            QTest.keyClick(view, Qt.Key_Right)
            assert view.index == 1
            QTest.keyClick(view, Qt.Key_Left)
            assert view.index == 0
            QTest.keyClick(view, Qt.Key_Home)
            app.processEvents()
            assert view.detail_scale == fit_scale
            view.set_frame(count-1, 1.)
            view.set_frame(0, .55)
            view.clearFocus()
            assert image == view.grab().toImage()
            view.projection.setCurrentIndex(1)
            first = grab("drawing")
            scale = view.reference_scale
            assert view.table == DRAWN and view.reference_scale > 0 and not view._top_view().isEmpty()
            extent = view._top_view().boundingRect()
            assert abs(extent.width() - size[0]) < .01 and abs(extent.height() - size[1]) < .01
            view.projection.setCurrentIndex(2)
            second = grab("specification")
            assert first != second and view.table == LISTED and view.reference_scale == scale
            assert view.index == 0 and view.fraction == .55 and len(view.hits) == count
            QTest.mouseClick(view.section, Qt.LeftButton)
            section_image = grab("section")
            assert not view.hits and view.slice.lines and view.index == 0 and view.fraction == .55
            if path == args.blind:
                for i, floor in enumerate((65,69,67,63)):
                    view.set_frame(i, .55)
                    app.processEvents()
                    assert view.slice.floor == floor and body.mesh["faces"][floor]["kind"] == "Plane"
                    assert any(owner == floor and abs(a[1]-.5) < 1e-6 and abs(b[1]-.5) < 1e-6
                               for owner, a, b in view.slice.lines)
            else:
                view.set_frame(count-1, 1.)
                app.processEvents()
                assert view.slice.lines and view.slice.floor is None
            view.set_frame(0, .55)
            assert section_image == view.grab().toImage()
            QTest.mouseClick(view.section, Qt.LeftButton)
            view.clearFocus()
            app.processEvents()
            # The native button keeps its hover/focus state after the click.
            canvas = second.rect().adjusted(0,round(60*second.devicePixelRatio()),0,0)
            assert second.copy(canvas) == view.grab().toImage().copy(canvas)
            view.bind(replace(study, geometry=""), stock, body)
            assert view.issue and not view.study and not view.hits
            failed = replace(stock, reason="Plate unavailable")
            view.bind(study, failed, body)
            app.processEvents()
            assert not view.issue and view.triangle_count and len(view.hits) == count
            # Invalidate one observed metadata row, retaining the same solid and event order.
            first = study.choices[0]
            rejected = replace(first, hole=replace(first.hole, reason="Rim unavailable"), tool=None)
            view.bind(replace(study, choices=(rejected, *study.choices[1:])), failed, body)
            app.processEvents()
            assert view.rim is None and view.triangle_count and not view.issue
            assert [i for i,_ in view.hits] == list(range(1,count))
            view.clear()
            assert not view.study and not view.plate and not view.triangle_count
            print(f"PASS {app.platformName()} {path.name} {name}, {count} picks, zoom, seek, both tables, mesh section and missing stock")
        assert digest(path.read_bytes()) == checksum
    view.close()


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions")
    main()

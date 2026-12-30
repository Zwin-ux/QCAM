"""Exercise the local cutaway with unmodified public STEP files and Fusion libraries."""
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
from qcam_core.plate_stock import analyze_stock
from qcam_core.setup_project import digest, import_step
from qcam_core.simulation import simulate
from qcam_native.qt_compat import Qt, QtCore as C, QtGui as G, QtWidgets as W
from qcam_native.part_viewport import PAPER
from qcam_native.recess_view import RecessView
from qcam_native.setup_widgets import STYLE
from tests.public_cutters import FILES


CASES = (
    ("Ko-Base.STEP", "c52b54ae04da6d690318fe286540d6ee3036293ca82053d4bc976f185aafebf3",
     "Copenhagen.tools", 4, "Blind hole", True),
    ("Ko-Case.STEP", "69c16677e4724d0f77e4776ce7933743950b4091b5879d0ad2da028c52ec9115",
     "Copenhagen.tools", 10, "Blind hole", False),
    ("COVERCHECK_BOTTOM.STEP", "2b9b78c100c49496123c06c7da94850c7630f883134e8533d4165c1f7f530c39",
     "Carbide3D.json", 1, "Blind hole", True),
    ("MINI-fsenzor-box.STEP", "c8b06ef5271166c367d27be13e9c8f93a7ae07707033e4d23bd1ed5997285cb6",
     "Catalyst.json", 2, "Pocket", False),
    ("MAGNETIC_PLATFORM.STEP", "013d70cf2cbebd0c58b35a6908193a5608f8e8195156de37cc795ee91bc13f7f",
     "Catalyst.json", 6, "Blind slot", True),
)


def floor_check(view, body, image):
    """Compare projected vertices with the independently indexed planar STEP face."""
    choice = view.study.choices[view.index]
    h = choice.hole
    floor = body.mesh["faces"][h.faces[-1 if h.kind == "Blind hole" else 0]]
    center = view._origin - view._vector(h.axis)*h.depth
    assert (view._floor.boundingRect().center()-center).manhattanLength() < 1e-6
    assert view._floor.contains(center)
    assert image.pixelColor((center*image.devicePixelRatio()).toPoint()) != G.QColor(PAPER)
    assert view.rect().contains(view._section.boundingRect().toAlignedRect())
    if h.kind != "Blind hole":
        assert (view._vector(h.direction)-view._u).manhattanLength() < 1e-6
    vertices = list(view._floor.toFillPolygon())
    projected = abs(sum(a.x()*b.y()-a.y()*b.x() for a,b in zip(vertices,vertices[1:]))) / 2
    expected = floor["area"]*math.sin(view._tilt)*view._scale**2
    assert math.isclose(projected, expected, rel_tol=.0003)
    assert math.isclose(choice.volume, floor["area"]*h.depth, rel_tol=1e-6)


def controls(view, events):
    index = view.index
    if len(view.indices) > 1:
        QTest.keyClick(view, Qt.Key_Right)
        assert events[-1] == view.indices[1]
        QTest.keyClick(view, Qt.Key_Left)
        assert events[-1] == index
    view.grab()
    events.clear()
    QTest.mouseClick(view, Qt.LeftButton, pos=view._floor.boundingRect().center().toPoint())
    assert events == [index]
    before = view.grab().toImage()
    for button, modifiers in ((Qt.LeftButton, Qt.NoModifier), (Qt.LeftButton, Qt.ShiftModifier)):
        QTest.mousePress(view, button, modifiers, pos=C.QPoint(100,120))
        QTest.mouseMove(view, C.QPoint(180,160))
        QTest.mouseRelease(view, button, modifiers, pos=C.QPoint(180,160))
        assert before != view.grab().toImage()
        QTest.keyClick(view, Qt.Key_Home)
        assert before == view.grab().toImage()
    pos = C.QPointF(220,200)
    wheel = G.QWheelEvent(pos,pos,C.QPoint(),C.QPoint(0,120),Qt.NoButton,Qt.NoModifier,Qt.ScrollUpdate,False)
    W.QApplication.sendEvent(view,wheel)
    assert view._zoom > 1
    QTest.mouseClick(view._fit,Qt.LeftButton)
    assert view._zoom == 1
    QTest.keyClick(view,Qt.Key_Plus)
    assert view._zoom > 1
    QTest.keyClick(view,Qt.Key_Home)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", type=Path)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--views", type=Path, help="New external capture directory")
    args = parser.parse_args()
    if args.views:
        if args.views.resolve().is_relative_to(ROOT):
            raise ValueError("Keep captures outside the source tree.")
        args.views.mkdir(mode=0o700)
    app = W.QApplication([])
    view = RecessView()
    view.setStyleSheet(STYLE)
    view.show()
    events = []
    view.picked.connect(events.append)
    view.picked.connect(lambda i: view.set_frame(i, .62))
    for name, checksum, lib, count, first, covered in CASES:
        path = args.inputs/name
        assert digest(path.read_bytes()) == checksum
        body = import_step(path,Path(os.environ["QCAM_READER_PYTHON"]),Event())
        library = load_cutters(args.folder/lib)
        assert library.sha256 == FILES[lib][0]
        study = simulate(body,library)
        stock = analyze_stock(body,study)
        assert not stock.available
        assert view.bind(study,stock,body)
        assert len(view.indices) == count
        first_choice = study.choices[view.indices[0]]
        assert first_choice.hole.kind == first and bool(first_choice.tool) == covered
        assert all(bool(c.tool) == covered for c in study.choices if c.hole.kind == first)
        for label,size in (("compact",(640,390)), ("wide",(1100,690))):
            view.resize(*size)
            view.clearFocus()
            app.processEvents()
            for i,c in enumerate(study.choices):
                view.set_frame(i,.62)
                image = view.grab().toImage()
                if i not in view.indices:
                    assert view.issue and view._floor.isEmpty() and view._section.isEmpty()
                    continue
                floor_check(view,body,image)
                if args.views and i == view.indices[0]:
                    assert image.save(str(args.views/f"{path.stem}-{label}.png"))
                for t in (0., 1.):
                    view.set_frame(i,t)
                    other = view.grab().toImage()
                    floor_check(view,body,other)
                    assert (other == image) == (c.tool is None)
                view.set_frame(i,.62)
                assert image == view.grab().toImage()
            view.set_frame(view.indices[0],.62)
            events.clear()
            controls(view,events)
        assert not view.bind(replace(study,geometry=""),stock,body)
        assert view.issue and not view.study and view._floor.isEmpty()
        view.clear()
        assert not view.indices and view._section.isEmpty()
        assert digest(path.read_bytes()) == checksum
        print(f"PASS {app.platformName()} {name}, {lib}, {count} floors, compact and wide")
    view.close()


if __name__ == "__main__":
    main()

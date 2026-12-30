"""Inspect pocket layers, residual geometry and centered sections on the public sensor box."""
import argparse
from dataclasses import replace
import math
import os
from pathlib import Path
import sys
from threading import Event

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))

from PySide6.QtTest import QTest
from qcam_core.cutter_library import load_cutters
from qcam_core.plate_stock import analyze_stock
from qcam_core.setup_project import digest, import_step
from qcam_core.simulation import simulate
from qcam_native.cut_section import CutSection, _section
from qcam_native.cut_view import CutView, _corner_profiles
from qcam_native.qt_compat import Qt, QtWidgets as W
from qcam_native.recess_view import RecessView
from qcam_native.setup_widgets import STYLE
from tests.public_cutters import FILES
from tests.public_pockets import MODEL, SHA


def color_at(image, point):
    return image.pixelColor((point*image.devicePixelRatio()).toPoint())


def check_plan(view, choice):
    # The sampled edge of each rounded envelope must leave an independent
    # corner patch. No strip of material should connect the tangent edges.
    image = view.grab().toImage()
    polygons = list(_corner_profiles(choice.hole,choice.limit_radius,view._origin,view._u,view._v))
    assert len(polygons) == 4
    for points in polygons:
        area = abs(sum(a.x()*b.y()-a.y()*b.x() for a,b in zip(points,points[1:]+points[:1]))) / 2
        expected = (1-math.pi/4)*.79375**2*view._scale**2
        assert math.isclose(area,expected,rel_tol=.001)
    for x in (-1,1):
        for y in (-1,1):
            point = view._origin+view._u*(x*(6.25/2-.11))+view._v*(y*(2.25/2-.11))
            corner = color_at(image,point)
            assert corner.red() > corner.green()+30
        middle = color_at(image,view._origin+view._v*(x*(2.25/2-.11)))
        assert middle.green() > middle.red()+20
    assert view._section.contains(view._origin)
    return image


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model",type=Path)
    parser.add_argument("folder",type=Path)
    parser.add_argument("--views",type=Path,help="Create an external capture directory")
    args = parser.parse_args()
    if args.views:
        if args.views.resolve().is_relative_to(ROOT):
            raise ValueError("Keep captures outside the source tree.")
        args.views.mkdir(mode=0o700)
    path = args.model / MODEL if args.model.is_dir() else args.model
    assert digest(path.read_bytes()) == SHA
    body = import_step(path,Path(os.environ["QCAM_READER_PYTHON"]),Event())
    app = W.QApplication([])
    view, model, section = RecessView(),CutView(),CutSection()
    for widget in (view,model,section):
        widget.setStyleSheet(STYLE)
        widget.show()
    assert model.set_part(body.mesh,model.generation+1)
    events = []
    model.picked.connect(events.append)
    section.resize(297,94)
    for name in FILES:
        library = load_cutters(args.folder/name)
        assert library.sha256 == FILES[name][0]
        study = simulate(body,library)
        choice = study.choices[0]
        partial = name in ("Carbide3D.json","Denhac.json")
        assert choice.pocket and choice.partial == partial and choice.tool is None
        stock = analyze_stock(body,study)
        model.study = study
        assert view.bind(study,stock,body)
        assert not view.plan.isChecked() and not view.plan.isHidden()
        for layout,size in (("compact",(640,390)),("wide",(1100,690))):
            view.resize(*size)
            model.resize(*size)
            app.processEvents()
            view.clearFocus()
            model.clearFocus()

            def capture(t):
                view.set_frame(0,t)
                model.index,model.fraction = 0,t
                section.set_pocket_result(choice,t)
                return tuple(w.grab().toImage() for w in (view,model,section))

            first = capture(0.)
            half = capture(.5)
            last = capture(1.)
            for start,mid,end in zip(first,half,last):
                assert (mid != start) == partial and (end != mid) == partial
            assert half == capture(.5)
            assert last == capture(1.)
            events.clear()
            QTest.mouseClick(model,Qt.LeftButton,pos=dict(model.hits)[0].boundingRect().center().toPoint())
            assert events == [0]
            if not partial:
                assert not choice.disk and section._cut is None
                assert section._residual is None and not section.toolTip()
                assert view.depth_result.isHidden() and view.corner_result.isHidden()
                assert not view.depth_result.text() and not view.corner_result.text()
                assert "unknown" in view.accessibleDescription()
                continue

            assert view._split == section._residual == choice.pocket_residual
            assert "51.328" in view.depth_result.text() and "3.434" in view.corner_result.text()
            assert "51.328" in view.accessibleDescription() and "3.434" in view.accessibleDescription()
            assert view.depth_result.isChecked() and not view.corner_result.isChecked()
            assert "51.328" in section.accessibleDescription() and "3.434" in section.toolTip()
            for button in (view.depth_result, view.corner_result):
                assert button.isVisible() and view.rect().contains(button.geometry())
                assert button.fontMetrics().horizontalAdvance(button.text()) <= button.width()-20
            assert not view.depth_result.geometry().intersects(view.corner_result.geometry())
            assert section._cut[-1] == ("pocket",6.35)
            depth, left, right, start, end = _section(*section._cut)
            assert (left,right) == (None,None)
            assert math.isclose(depth,6.35) and math.isclose(end-start,6.25)
            # A former projection drew an amber bridge across the entire
            # wall between the cutout's disjoint upper corner strips.
            wall = color_at(last[0],view._origin+view._drop*.3)
            slab = color_at(last[0],view._origin+view._drop*.84)
            if args.views and not (wall.green() > wall.red() and slab.red() > slab.blue()):
                assert last[0].save(str(args.views/f"{Path(name).stem}-{layout}-slab.png"))
            assert wall.green() > wall.red() and slab.red() > slab.blue(), (
                layout, wall.name(), slab.name(), view._scale, view._origin, view._drop)
            QTest.keyClick(view,Qt.Key_P)
            assert view.plan.isChecked()
            assert view.corner_result.isChecked()
            plan = check_plan(view,choice)
            if args.views:
                for label,image in zip(("cutaway","model","section","plan"),(*last,plan)):
                    assert image.save(str(args.views/f"{Path(name).stem}-{layout}-{label}.png"))
            QTest.keyClick(view,Qt.Key_Plus)
            assert view._zoom > 1
            QTest.keyClick(view,Qt.Key_P)
            assert not view.plan.isChecked() and view._zoom == 1
            assert view.grab().toImage() == last[0]
            QTest.mouseClick(view.plan,Qt.LeftButton)
            assert view.plan.isChecked() and view._zoom > 1
            QTest.keyClick(view,Qt.Key_Home)
            view.set_frame(0,.41)
            QTest.mouseClick(view.depth_result,Qt.LeftButton)
            assert not view.plan.isChecked() and view.depth_result.isChecked()
            QTest.mouseClick(view.corner_result,Qt.LeftButton)
            assert view.plan.isChecked() and view.corner_result.isChecked()
            QTest.keyClick(view,Qt.Key_D)
            assert not view.plan.isChecked() and view.depth_result.isChecked()
            QTest.keyClick(view,Qt.Key_C)
            assert view.plan.isChecked() and view.corner_result.isChecked()
            assert view.index == 0 and view.fraction == .41
            assert view._split == section._residual == choice.pocket_residual
            view.set_frame(1,.5)
            assert view.plan.isHidden() and not view.plan.isChecked()
            assert view._split is None and view.depth_result.isHidden() and view.corner_result.isHidden()
            view.set_frame(0,1.)
        assert not view.bind(replace(study,source_key=""),stock,body)
        assert view._section.isEmpty() and view.plan.isHidden()
        assert view._split is None and view.depth_result.isHidden() and view.corner_result.isHidden()
        print(f"PASS {app.platformName()} {name}, compact and wide, {'partial' if partial else 'blocked'}")
    for invalid in (None,0.,-1.,math.nan,10.1,True):
        section.set_pocket(6.25,10.,invalid,.2)
        assert section._cut is None
    assert digest(path.read_bytes()) == SHA
    for widget in (view,model,section):
        widget.close()


if __name__ == "__main__":
    main()

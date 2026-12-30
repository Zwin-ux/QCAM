"""Native static inspection on the unmodified goBILDA plate and public jaw."""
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
from qcam_core import fixture_check, solid_overlap
from qcam_core.setup_project import digest, import_step
from qcam_native.fixture_view import FixtureView
from qcam_native.qt_compat import Qt, QtCore as C, QtWidgets as W
from qcam_native.setup_widgets import STYLE

PLATE = "7d339d45bc1b8324045a3fe8a59feb29a4a74ea79a6fd9fe31d2c618ea7a1911"
JAW = "eb9be8a39cf72832955cb3899035810aaf8491feb5671f48cb34437e62cec9e2"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plate", type=Path)
    parser.add_argument("jaw", type=Path)
    parser.add_argument("--views", type=Path)
    args = parser.parse_args()
    if args.views:
        if args.views.resolve().is_relative_to(ROOT):
            raise ValueError("Keep captures outside the source tree.")
        args.views.mkdir(mode=0o700)
    original = (args.plate, args.jaw)
    assert tuple(digest(p.read_bytes()) for p in original) == (PLATE, JAW)
    reader = Path(os.environ["QCAM_READER_PYTHON"])
    part, jaw = (import_step(p, reader, Event()) for p in original)
    assert (part.key, jaw.key) == ("step:"+PLATE, "step:"+JAW)
    app = W.QApplication([])
    view = FixtureView()
    view.setStyleSheet(STYLE)
    view.resize(686,470)

    def capture(name):
        view.clearFocus()
        app.processEvents()
        image = view.grab()
        assert not image.isNull()
        if args.views:
            assert image.save(str(args.views / (name+".png")))
        return image.toImage()

    def check(offset, kind):
        view.set_offset(offset)
        assert not view._shared and not view._closest and view.result is None
        # Independently observed input centers and native jaw extents.
        center = tuple(x+d for x,d in zip((-22.75,72,-21.5),offset))
        low = tuple(x-r for x,r in zip(center,(44,7.5,5)))
        high = tuple(x+r for x,r in zip(center,(44,7.5,5)))
        assert math.dist(view.placed, low+high) < 1e-7
        request = fixture_check.query(part, jaw, offset)
        result = solid_overlap.assess(request, part.raw, jaw.raw, reader, Event())
        assert result.kind == kind, result.reason
        assert fixture_check.matches(request, result)
        view.set_result(result)
        return result

    # These placements exercise geometry transitions only.
    origin = (21.,12.,3.)
    view.bind(part, jaw, origin)
    view.show()
    assert view.part.triangles == tuple(part.mesh["triangles"])
    assert view.fixture.triangles == tuple(jaw.mesh["triangles"])
    raw = capture("bounds")
    shared = check(origin, "overlap")
    assert math.isclose(shared.shared_mm3,169.86381737,abs_tol=1e-5)
    assert view._shared and view._xray.isChecked()
    assert all(-24.00001 <= pt[0] <= -21.49999 for pt in view._shared)
    assert len(view._shared) == len(shared.vertices)//3 and shared.triangles
    combined = capture("common")
    assert raw != combined
    QTest.keyClick(view, Qt.Key_F)
    detail = capture("focus")
    view.set_result(shared)  # A sibling result arriving must preserve focus.
    assert detail != combined and view._zoom > 2 and view.area.contains(view._point(view._pivot))
    QTest.keyClick(view, Qt.Key_Right)
    app.processEvents()
    assert (view._point(view._pivot)-view.area.center()).manhattanLength() < 1e-6
    assert view.result == shared and view.offset == origin
    QTest.keyClick(view, Qt.Key_Home)
    center = view.rect().center()
    for modifier in (Qt.NoModifier, Qt.ShiftModifier):
        QTest.mousePress(view, Qt.LeftButton, modifier, center)
        QTest.mouseMove(view, center+C.QPoint(32,21))
        QTest.mouseRelease(view, Qt.LeftButton, modifier, center+C.QPoint(32,21))
    assert view._pan.manhattanLength() > 0 and view.result == shared
    QTest.keyClick(view, Qt.Key_Plus)
    assert view._zoom > 1.
    QTest.keyClick(view, Qt.Key_Home)
    view.clearFocus()
    app.processEvents()
    # A focus ring can move between native controls. Verify all rendered geometry.
    canvas = combined.rect().adjusted(4,round(44*combined.devicePixelRatio()),-4,-4)
    assert combined.copy(canvas) == view.grab().toImage().copy(canvas)
    QTest.keyClick(view, Qt.Key_X)
    assert not view._xray.isChecked()
    view.set_result(replace(shared, vertices=(), triangles=()))
    assert not view._shared and not view._focus.isVisible()
    # Positive measured volume alone never produces a red box or witness.
    assert not view._closest
    near = check((45.25,12.,3.), "uncertain")
    assert view._closest and math.dist(*near.closest) <= near.band_mm
    capture("near")
    view.resize(1102,690)
    apart = check((55.,12.,3.), "separated")
    assert not view._shared and math.isclose(math.dist(*view._closest), 9.75, abs_tol=1e-7)
    assert math.isclose(apart.gap_mm, 9.75, abs_tol=1e-7)
    capture("separated")
    QTest.mouseClick(view._focus, Qt.LeftButton)
    capture("nearest")
    assert all(view.area.contains(view._point(pt)) for pt in apart.closest)
    view.set_subject("Final pocket")
    assert view.result is None and not view._shared and not view._closest
    view.clear()
    assert view.part is None and view.fixture is None and view._cache is None
    assert tuple(digest(p.read_bytes()) for p in original) == (PLATE, JAW)
    print("PASS", app.platformName(), "real STEP pair, bounds, shared mesh, focus, orbit, pan, "
          "near, separated, missing localization, pose and subject invalidation")
    view.close()


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions")
    main()

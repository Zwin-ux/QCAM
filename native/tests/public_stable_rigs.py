"""Offscreen projection checks for two independent Vismach reference assemblies."""
import argparse
from hashlib import sha256
from math import dist, isclose
import os
from pathlib import Path
import runpy
import sys

ROOT = Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT / "launch.py"))["verify"]()
sys.path.insert(0, str(ROOT))
from PySide6.QtTest import QTest
from qcam_core import mill_rig
from qcam_core.setup_project import read_bounded
from qcam_native.qt_compat import Qt, QtCore as C, QtWidgets as W
from qcam_native.review_window import ReviewWindow
from qcam_native.workspace import MainWindow


def fingerprints(root):
    assert mill_rig.COMMIT == "86cdca76fa2a36274c432caa21952b23c267989a"
    result = {}
    for key in ("vmc", "router"):
        _, folder, ext = mill_rig.MODELS[key]
        for stem, _, _ in mill_rig.PARTS[key]:
            name = stem + "." + ext
            path = root / folder / name
            assert path.resolve() == path
            result[name] = sha256(read_bounded(path, 1_500_000)).hexdigest()
    assert len(result) == 12 and result == mill_rig.PIN
    return result


def signed_face(v, axis, sign):
    v.grab()
    cube = v.cube
    assert cube.isVisible() and len(cube.faces) == 3
    assert sign * v._basis[2][axis] > .3 and sign * cube.front[axis] > .3
    pos = cube.faces[axis].boundingRect().center().toPoint()
    QTest.mouseClick(cube, Qt.LeftButton, pos=pos)
    v.grab()
    expected = tuple(sign if i == axis else 0 for i in range(3))
    assert dist(v._basis[2], expected) < 1e-9, (expected, v._basis[2])
    assert dist(cube.front, expected) < 1e-9 and set(cube.faces) == {axis}
    QTest.mouseClick(v._fit, Qt.LeftButton)
    v.grab()
    assert v.cameras["Iso"].isChecked() and len(cube.faces) == 3


def translate(panel, axis, amount, body, delta):
    """Check individual source vertices, never infer a clearance or a machine pose."""
    v = panel.view
    field = panel.controls[axis].value
    assert field.isVisible() and field.value() == 0
    assert field.suffix().strip() == ("mm" if panel.model.key == "vmc" else "model units")
    v.grab()
    initial = {b.filename: b for b in v.bodies}
    fixed = "base.stl" if panel.model.key == "vmc" else "rangka.obj"
    anchor = initial[fixed].xyz[0]
    origin = v._point(anchor)
    basis, scale = v._basis, v._scale
    shift = C.QPointF(*(scale * sum(a*b for a, b in zip(row, delta)) for row in basis[:2]))
    assert shift.manhattanLength() > 10
    # Choose a real moving vertex that stays within the original projection.
    index = next(i for i, xyz in enumerate(initial[body].xyz)
                 if v.area.contains(v._point(xyz)) and v.area.contains(v._point(xyz)+shift))
    witness = initial[body].xyz[index]
    expected = tuple(x+d for x, d in zip(witness, delta))
    target = v._point(witness) + shift

    QTest.mouseClick(field, Qt.LeftButton, pos=field.rect().center())
    focus = W.QApplication.focusWidget()
    assert focus is field or (focus and field.isAncestorOf(focus)), focus
    field.selectAll()
    QTest.keyClicks(focus, str(amount))
    QTest.keyClick(focus, Qt.Key_Return)
    assert panel.positions[axis] == amount and panel.reset.isEnabled()
    for delay in (0, 220):
        if delay:
            QTest.qWait(delay)
        assert not v.grab().isNull()
        moved = {b.filename: b for b in v.bodies}
        assert moved[fixed].xyz[0] == anchor and v._basis == basis
        assert isclose(v._scale, scale, rel_tol=1e-9), (axis, delay, scale, v._scale)
        assert (v._point(anchor)-origin).manhattanLength() < 1e-5, (axis, delay)
        actual = moved[body].xyz[index]
        assert dist(actual, expected) < 1e-8, (body, actual, expected)
        assert (v._point(actual)-target).manhattanLength() < 1e-5, (body, delay)
    QTest.mouseClick(panel.reset, Qt.LeftButton)
    v.grab()
    assert not any(panel.positions.values()) and field.value() == 0
    restored = next(b for b in v.bodies if b.filename == body)
    assert restored.xyz[index] == witness


def exercise(win, width, height):
    win.resize(width, height)
    win.show()
    dialog = ReviewWindow(win)
    dialog.setModal(True)
    dialog.show()
    dialog.activateWindow()
    QTest.qWait(50)
    m = dialog.mill
    panel = m.rigs
    v = panel.view
    try:
        for key in ("vmc", "router"):
            assert m.show_models(key)
            QTest.qWait(60)
            assert panel.isVisible() and panel.model.key == key and panel.parts.count() == 6
            assert dialog.width() <= width and dialog.height() <= height
            assert W.QApplication.focusWidget() is v
            assert "no clearance check" in panel.status.text().lower()
            assert m.study is None and m.editor.session.working is None
            if key == "vmc":
                signed_face(v, 1, 1)
                QTest.mouseClick(v.cameras["XY"], Qt.LeftButton)
                v.grab()
                assert v.cameras["XY"].isChecked()
                # VMC simulation displays mm at 0.1 model unit per mm.
                translate(panel, "X", 240, "table.stl", (24., 0., 0.))
            else:
                signed_face(v, 0, -1)
                # The router has no verified physical scale.
                assert "illustrative" in panel.scope.text().lower()
                translate(panel, "Y", -1280, "gantri.obj", (0., -1280., 0.))
            QTest.mouseClick(v, Qt.LeftButton, pos=C.QPoint(12, v.height()-15))
            assert W.QApplication.focusWidget() is v
            QTest.keyClick(W.QApplication.focusWidget(), Qt.Key_Home)
            v.grab()
            assert v.cameras["Iso"].isChecked() and not any(panel.positions.values())
    finally:
        dialog.hide()
        dialog.deleteLater()
        QTest.qWait(40)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("inputs", type=Path)
    args = parser.parse_args()
    if os.environ.get("QT_QPA_PLATFORM") != "offscreen":
        raise SystemExit("Use the offscreen quiet runner.")
    base = args.inputs.resolve()
    original = fingerprints(base)
    app = W.QApplication([])
    win = MainWindow(reader_python=Path(os.environ["QCAM_READER_PYTHON"]))
    win.mill_library = base
    try:
        for size in ((1024, 680), (1440, 900)):
            exercise(win, *size)
    finally:
        win.hide()
        app.processEvents()
        assert fingerprints(base) == original
    print("PASS two reference rigs, signed faces and fixed and moving point projections at both sizes")


if __name__ == "__main__":
    main()

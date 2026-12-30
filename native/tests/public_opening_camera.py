"""Exercise native Openings cameras on two original STEP models with isolated offscreen Qt."""
import argparse
from hashlib import sha256
from math import dist, isclose, sqrt
import os
from pathlib import Path
import runpy
import sys
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT / "launch.py"))["verify"]()
sys.path.insert(0, str(ROOT))

from PySide6.QtTest import QTest
from qcam_native.library_delta import Comparison
from qcam_native.qt_compat import Qt, QtCore as C, QtWidgets as W
from qcam_native.workspace import MainWindow
from tests.public_cutters import FILES
from tests.public_stock import PLATES
from tests.public_workbench import modal, wait
from tests.public_workspace_design import capture, click, key, visible

SIZES = ((1024, 680), (1440, 900))
COVER = "2b9b78c100c49496123c06c7da94850c7630f883134e8533d4165c1f7f530c39"
F63 = (62,)
AXES = {
    "Iso": ((1/sqrt(2), 1/sqrt(2), 0), (1/sqrt(6), -1/sqrt(6), -2/sqrt(6))),
    "XY": ((1, 0, 0), (0, -1, 0)),
    "XZ": ((1, 0, 0), (0, 0, -1)),
    "YZ": ((0, 1, 0), (0, 0, -1)),
}
FRAME = "frame selected feature"
ENTRY = "look along the opening axis"
FIT = "fit openings"


def vertices(mesh, faces=None):
    xyz, triangles = mesh["vertices"], mesh["triangles"]
    if faces is None:
        indices = range(len(xyz)//3)
    else:
        indices = set()
        for face in faces:
            row = mesh["faces"][face]
            indices.update(triangles[row["start"]:row["start"]+row["count"]])
    return [tuple(xyz[3*i:3*i+3]) for i in indices]


def extent(points):
    return tuple((min(column), max(column)) for column in zip(*points))


def midpoint(points):
    return tuple((lo+hi)/2 for lo, hi in extent(points))


def product(a, b):
    return sum(x*y for x, y in zip(a, b, strict=True))


def projection(view, points, name, *, target=None):
    """Build an orthographic expectation from model coordinates and the observed scale."""
    right, down = AXES[name]
    basis = (right, down)
    pixel = view._model_point((0, 0, 0))
    east = view._model_point(right) - pixel
    scale = east.x()
    assert scale > 0 and abs(east.y()) < 1e-6

    def project(point):
        return pixel + C.QPointF(product(right, point), product(down, point))*scale

    for point in ((1, 0, 0), (0, 1, 0), (0, 0, 1)):
        assert (project(point)-view._model_point(point)).manhattanLength() < 1e-6, name
    center = C.QPointF(view.width()/2, view.height()/2)
    if target is None:
        spans = extent(tuple(product(axis, v) for axis in basis) for v in points)
        fitted = pixel + C.QPointF(*((lo+hi)*scale/2 for lo, hi in spans))
        assert (fitted-center).manhattanLength() < .25, (name, fitted, center)
        expected = min((view.width()-38)/(spans[0][1]-spans[0][0]),
                       (view.height()-98)/(spans[1][1]-spans[1][0]))
        assert isclose(scale, expected, rel_tol=.025), (name, scale, expected)
    else:
        assert (project(midpoint(target))-center).manhattanLength() < .25, name
    assert [label for label in AXES if view.cameras[label].isChecked()] == [name]
    return project


def timeline(sim):
    return sim.scenes.currentWidget(), sim.current(), sim.slider.value(), sim.view.fraction


def study_state(win):
    sim = win.simulation
    return (win.review_document(), id(win.doc), id(sim.source), id(sim.study),
            id(sim.library), win.dirty, timeline(sim))


def inspector(win, shown):
    if win.inspector_button.isChecked() != shown:
        click(win.inspector_button)
    assert win.simulation.panel.isVisible() == shown


def camera_bar(view):
    buttons = tuple(view.cameras.values())
    assert tuple(view.cameras) == (*AXES, "Frame", "Entry", "Fit")
    for i, button in enumerate(buttons):
        visible(button)
        assert button.accessibleName() and button.focusPolicy() != Qt.NoFocus
        assert view.rect().contains(button.geometry())
        assert all(not button.geometry().intersects(other.geometry()) for other in buttons[:i])


def search(win, queries, *, choose=False):
    def inspect(dialog):
        assert dialog.windowTitle() == "Find a command" and dialog.query.hasFocus()
        for query, expected in queries:
            dialog.query.clear()
            QTest.keyClicks(dialog.query, query)
            items = [dialog.results.item(i) for i in range(dialog.results.count())]
            buttons = [dialog.entries[item.data(Qt.UserRole)][1] for item in items]
            assert buttons == ([expected] if expected is not None else []), (query, [i.text() for i in items])
            if expected is not None:
                assert expected.isEnabled() and expected.isVisibleTo(win)
        QTest.keyClick(dialog.query, Qt.Key_Return if choose else Qt.Key_Escape)

    # Restore focus explicitly when the offscreen platform does not route the shortcut.
    win.activateWindow()
    win.commands.setFocus()
    wait(win.commands.hasFocus)
    modal(lambda: QTest.keyClick(win.commands, Qt.Key_K, Qt.ControlModifier), inspect)
    QTest.qWait(20)


def drag(view, start, shift, modifier=Qt.NoModifier):
    stop = start + shift
    assert view.rect().adjusted(0, 42, 0, -42).contains(start)
    assert view.rect().adjusted(0, 42, 0, -42).contains(stop)
    QTest.mousePress(view, Qt.LeftButton, modifier, start)
    QTest.mouseMove(view, stop)
    QTest.mouseRelease(view, Qt.LeftButton, modifier, stop)
    QTest.qWait(20)


def scroll_to(button):
    parent = button.parentWidget()
    while not isinstance(parent, W.QScrollArea):
        parent = parent.parentWidget()
    parent.ensureWidgetVisible(button, 0, 6)
    QTest.qWait(20)


def change_library(win, other):
    sim = win.simulation
    scroll_to(sim.delta)
    before, pose = study_state(win), sim.view.camera_pose()

    def close_comparison(dialog):
        assert isinstance(dialog, Comparison) and not sim.timer.isActive()
        assert dialog.selected_index() == sim.current() and sim.view.camera_pose() == pose
        QTest.keyClick(dialog, Qt.Key_Escape)

    with patch.object(W.QFileDialog, "getOpenFileNames", return_value=([str(other)], "")) as picker:
        modal(lambda: click(sim.delta), close_comparison)
        picker.assert_called_once()
    assert study_state(win) == before and sim.view.camera_pose() == pose

    scroll_to(sim.lib)
    doc, body, study = win.doc, sim.source, sim.study
    position = timeline(sim)
    opening = study.choices[sim.current()].hole
    with patch.object(W.QFileDialog, "getOpenFileName", return_value=(str(other), "")) as picker:
        click(sim.lib)
        picker.assert_called_once()
    assert win.doc is doc and sim.source is body and sim.study is not study and not win.dirty
    assert sim.view.study is sim.study and sim.study.library.sha256 == FILES[other.name][0]
    assert sim.library_path == other and sim.study.choices[sim.current()].hole == opening
    assert timeline(sim) == position and sim.view.camera_pose() == pose and not sim.timer.isActive()


def plate_cameras(win, alternative, views, width, height):
    sim = win.simulation
    view, cameras = sim.view, sim.view.cameras
    mesh = sim.source.mesh
    body = vertices(mesh)
    first, second = mesh["features"][:2]
    assert first["kind"] == second["kind"] == "Through hole"
    assert all(dist(tuple(row["axis"]), (1, 0, 0)) < 1e-8 for row in (first, second))
    inspector(win, True)
    if not sim.stock_view.isVisible():
        click(sim.buttons[0])
    search(win, ((FRAME, None), (ENTRY, None), (FIT, None)))
    click(sim.buttons[1])
    key(sim.slider, Qt.Key_Home)
    click(cameras["Iso"])
    assert timeline(sim) == (view, 0, 0, 0.)
    for shown in (True, False):
        inspector(win, shown)
        camera_bar(view)
        capture(win, views, f"plate-iso-{'open' if shown else 'closed'}", width, height)
        state = study_state(win)
        search(win, ((FRAME, cameras["Frame"]), (ENTRY, cameras["Entry"]), (FIT, cameras["Fit"]),
                     ("camera xy", cameras["XY"])), choose=True)
        projection(view, body, "XY")
        for number, label in zip((Qt.Key_1, Qt.Key_2, Qt.Key_3, Qt.Key_4), AXES, strict=True):
            key(view, number)
            projection(view, body, label)
        for label in AXES:
            click(cameras[label])
            projection(view, body, label)
        assert study_state(win) == state
        click(cameras["Iso"])
    inspector(win, True)

    key(sim.slider, Qt.Key_Right)
    state = study_state(win)
    key(view, Qt.Key_4, Qt.KeypadModifier)
    project = projection(view, body, "YZ")
    other = project(second["center"]).toPoint()
    baseline = view.camera_pose()
    drag(view, other, C.QPoint(27, 17))
    assert view.camera_pose()[0] != baseline[0] and not any(cameras[n].isChecked() for n in AXES)
    assert study_state(win) == state
    key(view, Qt.Key_4)
    original = view._model_point(second["center"])
    shift = C.QPoint(23, 14)
    drag(view, other, shift, Qt.ShiftModifier)
    assert view.camera_pose()[0] == baseline[0]
    assert (view._model_point(second["center"])-original-C.QPointF(shift)).manhattanLength() < .25
    assert study_state(win) == state
    click(cameras["Fit"])
    projection(view, body, "YZ")

    QTest.mouseClick(view, Qt.LeftButton, Qt.NoModifier, other)
    assert timeline(sim) == (view, 1, 1000, 0.)
    key(sim.slider, Qt.Key_Right)
    key(sim.slider, Qt.Key_Right)
    assert timeline(sim) == (view, 1, 1100, .1)
    selected = sim.study.choices[1].hole
    assert selected.faces == tuple(second["faces"]) and dist(selected.axis, (1, 0, 0)) < 1e-8
    target = vertices(mesh, second["faces"])
    state = study_state(win)
    key(view, Qt.Key_1)
    key(view, Qt.Key_F)
    projection(view, body, "Iso", target=target)
    assert view.camera_pose()[2] > 1
    key(view, Qt.Key_Home)
    projection(view, body, "Iso")
    assert view.camera_pose()[2] == 1 and study_state(win) == state

    visible(sim.play)
    QTest.mouseClick(sim.play, Qt.LeftButton)
    assert sim.timer.isActive()
    QTest.mouseClick(cameras["Entry"], Qt.LeftButton)
    assert not sim.timer.isActive() and study_state(win) == state
    looking = projection(view, body, "YZ", target=target)
    assert (looking(second["center"])-view._model_point(second["center"])).manhattanLength() < .1
    # Looking along +X puts a source point from the outward rim nearer the viewer.
    view._ensure_model()
    face = mesh["faces"][second["faces"][0]]
    ids = mesh["triangles"][face["start"]:face["start"]+face["count"]]
    near = max(ids, key=lambda i: mesh["vertices"][3*i])
    far = min(ids, key=lambda i: mesh["vertices"][3*i])
    assert view._projected[near][2] > view._projected[far][2]
    capture(win, views, "plate-entry", width, height)

    key(sim.slider, Qt.Key_End)
    end = study_state(win)
    assert sim.slider.value() == sim.slider.maximum() and view.fraction == 1
    key(view, Qt.Key_Home)
    projection(view, body, "YZ")
    click(cameras["Frame"])
    projection(view, body, "YZ", target=vertices(mesh, sim.study.choices[-1].hole.faces))
    assert study_state(win) == end and not sim.timer.isActive()

    key(sim.slider, Qt.Key_Home)
    click(sim.next)
    key(sim.slider, Qt.Key_Right)
    click(cameras["Entry"])
    key(view, Qt.Key_Right)
    assert not any(cameras[n].isChecked() for n in AXES) and view.camera_pose()[2] > 1
    change_library(win, alternative)


class PaintTrace:
    def __init__(self, painter):
        self.painter = painter
        self.boxes = []
        self.labels = []

    def __getattr__(self, name):
        return getattr(self.painter, name)

    def drawRect(self, bounds):
        self.boxes.append((bounds, self.pen().style(), self.brush().style()))
        self.painter.drawRect(bounds)

    def drawText(self, bounds, flags, text):
        self.labels.append(text)
        self.painter.drawText(bounds, flags, text)


def locator(view, project, face):
    """Trace the real painted marker, using the raw F63 triangles as its oracle."""
    expected = extent((p.x(), p.y()) for p in map(project, face))
    (left, right), (top, bottom) = expected
    boxes = []
    original = view._mark_faces

    def record(painter):
        trace = PaintTrace(painter)
        original(trace)
        assert len(trace.labels) == 1 and "F63" in trace.labels[0] and "Projected bounds" in trace.labels[0]
        boxes.extend(trace.boxes)

    with patch.object(view, "_mark_faces", record):
        assert not view.grab().isNull()
    assert [style for _, style, _ in boxes] == [Qt.SolidLine, Qt.DashLine]
    for rect, _, brush in boxes:
        assert brush == Qt.NoBrush
        observed = rect.left(), rect.right(), rect.top(), rect.bottom()
        assert dist(observed, (left-4, right+4, top-4, bottom+4)) < .15, observed
    assert set(i for i, _ in view.hits) == {0, 1}
    return boxes[-1][0]


def cover_cameras(win, views, width, height):
    sim = win.simulation
    view, cameras = sim.view, sim.view.cameras
    mesh = sim.source.mesh
    body, face = vertices(mesh), vertices(mesh, F63)
    assert len(sim.study.choices) == 3
    inspector(win, True)
    if not view.isVisible():
        click(sim.buttons[1])
        assert cameras["Iso"].isChecked() and view.camera_pose()[2] == 1
    key(sim.slider, Qt.Key_Home)
    click(cameras["Iso"])
    click(sim.next)
    click(sim.next)
    assert timeline(sim) == (view, 2, 2000, 0.)
    choice = sim.study.choices[2]
    assert choice.hole.kind == "Bore segment" and choice.hole.faces == F63 and choice.hole.reason
    assert choice.tool is None and choice.disk is None and "Unsupported" in sim.profile.text()
    state = study_state(win)
    for shown in (True, False):
        inspector(win, shown)
        camera_bar(view)
        click(cameras["Iso"])
        assert F63[0] not in view._ids, "Expected the selected F63 surface to be occluded in Iso"
        before = locator(view, projection(view, body, "Iso"), face)
        capture(win, views, f"cover-f63-{'open' if shown else 'closed'}", width, height)
        assert cameras["Entry"].isVisible() and not cameras["Entry"].isEnabled()
        search(win, ((ENTRY, None), (FRAME, cameras["Frame"]), (FIT, cameras["Fit"])))
        key(view, Qt.Key_2)
        after = locator(view, projection(view, body, "XY"), face)
        assert abs(before.width()-after.width()) + abs(before.height()-after.height()) > 1
        key(view, Qt.Key_F)
        locator(view, projection(view, body, "XY", target=face), face)
        assert view._faces == frozenset(F63) and view.camera_pose()[2] > 1
        capture(win, views, f"cover-f63-framed-{'open' if shown else 'closed'}", width, height)
        key(view, Qt.Key_Home)
        projection(view, body, "XY")
        assert study_state(win) == state and not sim.timer.isActive()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plate", type=Path)
    parser.add_argument("libraries", type=Path)
    parser.add_argument("inputs", type=Path)
    parser.add_argument("--views", type=Path)
    args = parser.parse_args()
    plate, libraries, inputs = (path.absolute() for path in (args.plate, args.libraries, args.inputs))
    cover = inputs / "COVERCHECK_BOTTOM.STEP"
    a, b = (libraries / name for name in ("Copenhagen.tools", "Carbide3D.json"))
    originals = {plate: PLATES[1][0].removeprefix("step:"), cover: COVER,
                 a: FILES[a.name][0], b: FILES[b.name][0]}
    assert all(sha256(path.read_bytes()).hexdigest() == digest for path, digest in originals.items())
    views = args.views.resolve() if args.views else None
    if views:
        assert not any(views.is_relative_to(folder.resolve()) for folder in (ROOT, inputs, libraries))
        views.mkdir(mode=0o700)
    assert __debug__ and os.environ.get("QT_QPA_PLATFORM") == "offscreen"
    app = W.QApplication([])
    win = MainWindow(reader_python=Path(os.environ["QCAM_READER_PYTHON"]))
    sim = win.simulation
    try:
        win.resize(*SIZES[0])
        win.show()
        assert not sim.view.cameras["Frame"].isEnabled() and not sim.view.cameras["Entry"].isEnabled()
        assert not sim.view.isVisible() and sim.study is None
        search(win, ((FRAME, None), (ENTRY, None), (FIT, None)))
        assert win.open_path(a) and win.open_path(plate, preview=True)
        wait(lambda: not win.job)
        assert sim.active and sim.source is win.doc.primary and sim.study.source_key == PLATES[1][0]
        for (width, height), alternative in zip(SIZES, (b, a), strict=True):
            win.resize(width, height)
            QTest.qWait(30)
            assert win.size() == C.QSize(width, height)
            plate_cameras(win, alternative, views, width, height)
        source = sim.source
        with patch.object(W.QFileDialog, "getOpenFileName", return_value=(str(cover), "")) as picker:
            click(win.open_button)
            picker.assert_called_once()
        wait(lambda: not win.job)
        assert sim.active and sim.source is not source and sim.source is win.doc.primary
        assert sim.study.source_key == "step:" + COVER and sim.library_path == a
        for width, height in SIZES:
            win.resize(width, height)
            QTest.qWait(30)
            assert win.size() == C.QSize(width, height)
            cover_cameras(win, views, width, height)
    finally:
        win.close()
        app.processEvents()
    assert all(sha256(path.read_bytes()).hexdigest() == digest for path, digest in originals.items())
    print("PASS Openings presets, frame, entry, pan, pick, F63 bounds and camera lifetime at both sizes")


if __name__ == "__main__":
    main()

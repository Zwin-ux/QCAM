"""Compare the paper, graphite and teal workspaces on original public inputs."""
import argparse
from hashlib import sha256
import os
from pathlib import Path
import runpy
from statistics import median
import sys

ROOT = Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT / "launch.py"))["verify"]()
sys.path.insert(0, str(ROOT))

from PySide6.QtTest import QTest
from qcam_core import mill_reference, mill_rig
from qcam_native.mill_examples import CASES
from qcam_native.qt_compat import Qt, QtCore as C, QtGui as G, QtWidgets as W
from qcam_native.review_window import ReviewWindow
from qcam_native.workspace import MainWindow
from tests.public_cutters import FILES
from tests.public_stock import PLATES
from tests.public_workbench import modal, wait


SIZES = ((1024, 680), (1184, 800), (1440, 900))
PROJECTIONS = ("Iso", "XY", "XZ", "YZ")
KEYS = (Qt.Key_1, Qt.Key_2, Qt.Key_3, Qt.Key_4)
CYCLE = "G17 · G98 cycle"


def visible(widget):
    assert widget.isVisible() and widget.visibleRegion().contains(widget.rect().center()), widget


def click(button):
    visible(button)
    assert button.isEnabled(), button.accessibleName()
    QTest.mouseClick(button, Qt.LeftButton)
    QTest.qWait(20)


def key(view, code, modifiers=Qt.NoModifier):
    # Explicit focus is needed after some offscreen modal transitions.
    assert view.isVisible() and not view.visibleRegion().isEmpty(), view
    view.window().activateWindow()
    view.setFocus()
    wait(view.hasFocus)
    QTest.keyClick(view, code, modifiers)
    QTest.qWait(20)


def named(button, meaning):
    visible(button)
    assert meaning in button.accessibleName().casefold(), button.accessibleName()
    if not button.text():
        assert not button.icon().isNull(), button.accessibleName()
        assert button.focusPolicy() != Qt.NoFocus, button.accessibleName()


def fit_button(view):
    matches = [b for b in view.findChildren(W.QAbstractButton)
               if b.isVisible() and b.accessibleName().casefold().startswith("fit ")]
    assert len(matches) == 1, [b.accessibleName() for b in matches]
    return matches[0]


def finish(widget, tone):
    # Sample open background near the top edge. Use broad color families so
    # platform scaling, drawing details and small palette changes can vary.
    image = widget.grab().toImage()
    assert not image.isNull()
    samples = [image.pixelColor(int(image.width() * x / 20), int(image.height() * y))
               for x in range(1, 20) for y in (.07, .12, .17)]
    r, g, b = (median(getattr(p, channel)() for p in samples)
               for channel in ("red", "green", "blue"))
    if tone == "paper":
        assert min(r, g, b) > 190, (tone, r, g, b)
    elif tone == "graphite":
        assert max(r, g, b) < 120 and max(r, g, b) - min(r, g, b) < 42, (tone, r, g, b)
    else:
        assert g - r > 15 and b - r > 12, (tone, r, g, b)


def selected_surface(button, neighbor):
    """Move over a tab without losing the page's selected background."""
    def sample(target, over):
        # Send both events directly. The modal may extend past the edge of
        # the offscreen display. An Enter alone can leave the style unchanged.
        center = C.QPointF(target.rect().center())
        global_point = target.mapToGlobal(center)
        enter = G.QEnterEvent(center, target.mapTo(target.window(), center), global_point)
        W.QApplication.sendEvent(target, enter if over else C.QEvent(C.QEvent.Leave))
        where = center if over else C.QPointF(-2, -2)
        move = G.QMouseEvent(C.QEvent.MouseMove, where, target.mapToGlobal(where),
                             Qt.NoButton, Qt.NoButton, Qt.NoModifier)
        W.QApplication.sendEvent(target, move)
        option = W.QStyleOptionToolButton() if isinstance(target, W.QToolButton) else W.QStyleOptionButton()
        target.initStyleOption(option)
        assert bool(option.state & W.QStyle.State_MouseOver) == over, target.text()
        image = target.grab().toImage()
        return image.pixelColor(round(5 * image.devicePixelRatio()), image.height() // 2)

    assert button.isChecked() and button.isEnabled()
    assert not neighbor.isChecked() and neighbor.isEnabled()
    rest = sample(neighbor, False)
    assert sample(neighbor, True) != rest, "The neighboring action should show hover feedback"
    sample(neighbor, False)
    selected = sample(button, False)
    assert sample(button, True) == selected, f"{button.text()} lost its selected background"
    assert sample(button, False) == selected and button.isChecked()


def brand(host, tone):
    bar = host.crumb.parentWidget()
    assert bar.isVisible()
    labels = bar.findChildren(W.QLabel)
    words = [label for label in labels if label.text() == "Create"]
    assert len(words) == 1
    visible(words[0])
    marks = [label for label in labels if label.pixmap() and not label.pixmap().isNull()]
    assert len(marks) == 1
    visible(marks[0])
    named(host.crumb, "switch workspace")
    named(host.commands, "find a command")
    finish(bar, tone)
    if tone == "paper":
        active, = (b for b in host.rail_items if b.isVisible() and b.isChecked())
        selected_surface(active, host.mill_button)
    else:
        selected_surface(host.mill.machine_button if tone == "graphite" else host.mill.review, host.mill.program)


def capture(widget, views, name, width, height):
    assert widget.width() <= width and widget.height() <= height
    if views:
        assert widget.grab().save(str(views / f"{name}-{width}.png"))


def search(host, queries, *, select=False):
    def inspect(dialog):
        assert dialog.windowTitle() == "Find a command" and dialog.query.hasFocus()
        for query, expected in queries:
            dialog.query.clear()
            QTest.keyClicks(dialog.query, query)
            labels = [dialog.results.item(row).text() for row in range(dialog.results.count())]
            if expected:
                assert len(labels) == 1 and expected in labels[0], (query, labels)
            else:
                assert not labels, (query, labels)
        QTest.keyClick(dialog.query, Qt.Key_Return if select else Qt.Key_Escape)

    host.activateWindow()
    host.commands.setFocus()
    wait(host.commands.hasFocus)
    modal(lambda: QTest.keyClick(host.commands, Qt.Key_K, Qt.ControlModifier), inspect)


def projection_controls(view, buttons):
    assert tuple(button.text() for button in buttons) == PROJECTIONS
    left = [button.mapTo(view.window(), button.rect().center()).x() for button in buttons]
    assert left == sorted(set(left)), left
    for button in buttons:
        visible(button)
        assert button.accessibleName().strip(), button.text()


def choose_projections(view, buttons):
    projection_controls(view, buttons)
    # Start away from Iso so the first pointer action must also update the view.
    key(view, Qt.Key_4)
    assert buttons[-1].isChecked()
    for button in buttons:
        click(button)
        assert [b.text() for b in buttons if b.isChecked()] == [button.text()]
    key(view, Qt.Key_2, Qt.KeypadModifier)
    assert buttons[1].isChecked()
    for shortcut, expected in zip(KEYS, PROJECTIONS, strict=True):
        key(view, shortcut)
        assert [b.text() for b in buttons if b.isChecked()] == [expected]


def design_state(win):
    sim = win.simulation
    return win.review_document(), win.dirty, sim.active, sim.study, sim.current(), sim.progress.value()


def design(win, views):
    sim = win.simulation
    stock = sim.stock_view
    assert sim.active and sim.progress.value() == len(sim.study.choices) == 21
    assert sim.stock.available and sim.stock.normal == (1., 0., 0.)
    state = design_state(win)
    for width, height in SIZES:
        win.resize(width, height)
        QTest.qWait(45)
        assert (win.width(), win.height()) == (width, height)
        compact = width == 1024
        brand(win, "paper")
        if compact:
            assert not win.commands.text()
        else:
            assert "Commands" in win.commands.text()
        named(win.inspector_button, "inspector")
        assert bool(win.inspector_button.text()) != compact
        rail = [b for b in win.rail.findChildren(W.QToolButton) if b.isVisible()]
        assert [b.text() for b in rail] == ["Design", "Plate", "Sketch", "CAM", "Mill", "Reviews", "Inventory"]
        meanings = ("design", "plate", "sketch", "cam", "mill", "reviews", "inventory")
        for button, meaning in zip(rail, meanings, strict=True):
            named(button, meaning)
            assert not button.icon().isNull() and button.focusPolicy() != Qt.NoFocus
            assert button.toolButtonStyle() == (Qt.ToolButtonIconOnly if compact else Qt.ToolButtonTextUnderIcon)
        cameras = {button.text(): button for button in stock.cameras.values()}
        buttons = tuple(cameras[name] for name in PROJECTIONS)
        if width != 1184:
            search(win, (("opening axis", "YZ"),), select=True)
            assert buttons[-1].isChecked()
            named(buttons[-1], "opening axis")
            assert not stock.grab().isNull() and set(stock.cube.faces) == {0}
            finish(stock, "paper")
            capture(win, views, "design-paper-yz-plan", width, height)
            key(stock, Qt.Key_Up)
            assert buttons[-1].isChecked(), "Plan should remain selected at the tilt limit"
            key(stock, Qt.Key_1)
            key(stock, Qt.Key_Right)
            assert not any(button.isChecked() for button in stock.cameras.values())
            key(stock, Qt.Key_Left)
            assert buttons[0].isChecked(), "returning to the Iso angle should restore its check"
            choose_projections(stock, buttons)
            click(fit_button(stock))
            assert buttons[0].isChecked()
            key(stock, Qt.Key_4)
            key(stock, Qt.Key_Home)
            assert buttons[0].isChecked()
        assert design_state(win) == state
    return state


def mill(win, dialog, example, views):
    assert isinstance(dialog, ReviewWindow) and W.QApplication.activeModalWidget() is dialog
    m = dialog.mill
    rig, player = m.rigs, m.player
    click(m.machine_button)
    click(m.machines.models)
    assert rig.view.isVisible() and "Vertical mill" in rig.choose.currentText()
    assert rig.parts.count() and rig.parts.currentItem()
    x_axis = rig.controls["X"].value
    key(x_axis, Qt.Key_Up)
    assert x_axis.value() != 0

    def pose():
        return (rig.parts.currentItem().text(), rig.isolate.isChecked(),
                tuple(field.value.value() for field in rig.controls.values()))

    placed = pose()
    reviewed = None
    shared_names = tuple(b.accessibleName() for b in (dialog.crumb, dialog.commands, dialog.close_button))
    for width, height in SIZES:
        win.resize(width, height)
        dialog.resize(width - 24, height - 24)
        QTest.qWait(35)
        assert m.machine_button.isChecked() and rig.view.isVisible() and not player.isVisible()
        visible(m.title)
        assert "Independent study" in m.title.text()
        assert "Mill" in dialog.crumb.text()
        assert m.review.text() == ("Path" if width == 1024 else "Path review")
        assert bool(dialog.commands.text()) == bool(dialog.close_button.text()) == (width == 1440)
        brand(dialog, "graphite")
        named(dialog.close_button, "close")
        named(rig.reset, "reset")
        if width != 1184:
            unavailable = [("focus motion", None)]
            if reviewed is None:
                assert not m.review.isEnabled()
                unavailable.append(("path", None))
            search(dialog, unavailable)
            named(fit_button(rig.view), "fit")
            choose_projections(rig.view, tuple(rig.view.cameras[name] for name in PROJECTIONS))
            click(fit_button(rig.view))
            assert rig.view.cameras["Iso"].isChecked()
            key(rig.view, Qt.Key_3)
            key(rig.view, Qt.Key_Home)
            assert rig.view.cameras["Iso"].isChecked()
            finish(rig.view, "graphite")
            capture(dialog, views, "mill-graphite-vertical-assembly", width, height)
        assert pose() == placed
        if reviewed is not None:
            assert m.files.capture() == reviewed
        if reviewed is None:
            assert m.examples.open(example)
            wait(lambda: not m.job)
            assert player.isVisible(), m.editor.status.text()
            # Select the assessed retract after the first drilling feed.
            index = next(i for i, event in enumerate(player.events)
                         if event.line == 18 and event.kind == "rapid"
                         and event.start_mm[2] == -25.4
                         and event.end_mm == (25.4, 25.4, 50.8))
            player.seek(index)
            reviewed = m.files.capture()
            assert sha256(reviewed.original).hexdigest() == example.digest
            assert reviewed.working == reviewed.original and (reviewed.line, reviewed.event) == (18, index)
        else:
            click(m.review)
        assert m.review.isChecked() and player.view.isVisible() and not rig.isVisible()
        visible(m.title)
        assert CYCLE in m.title.text() and "Mill" in dialog.crumb.text()
        brand(dialog, "teal")
        named(dialog.close_button, "close")
        assert tuple(b.accessibleName() for b in (dialog.crumb, dialog.commands, dialog.close_button)) == shared_names
        if width != 1184:
            search(dialog, (("isolate selection", None), ("focus motion", "Focus motion")))
            choose_projections(player.view, tuple(player.cameras[name] for name in PROJECTIONS))
            baseline = player.view.zoom
            for trigger in (lambda: click(player.cameras["Fit"]), lambda: key(player.view, Qt.Key_Home)):
                key(player.view, Qt.Key_Equal)
                assert player.view.zoom > baseline
                named(player.cameras["Fit"], "fit")
                trigger()
                assert player.view.zoom == baseline and player.cameras["YZ"].isChecked()
            key(player.view, Qt.Key_1)
            capture(dialog, views, "mill-teal-cycle-path", width, height)
        assert m.files.capture() == reviewed
        click(m.machine_button)
        click(m.machines.models)
        assert rig.view.isVisible() and pose() == placed
        brand(dialog, "graphite")
    click(dialog.close_button)
    assert not dialog.isVisible()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("plate", type=Path)
    parser.add_argument("libraries", type=Path)
    parser.add_argument("inputs", type=Path)
    parser.add_argument("--views", type=Path)
    args = parser.parse_args()
    plate, libraries, inputs = (path.absolute() for path in (args.plate, args.libraries, args.inputs))
    library = libraries / "Copenhagen.tools"
    example = next(case for case in CASES if case.title == CYCLE)
    pair = next(pair for pair in mill_reference.LINUX if pair.name == CYCLE)
    program = inputs / example.path
    mesh_folder = inputs / mill_rig.MODELS["vmc"][1]
    originals = {plate: PLATES[1][0].removeprefix("step:"), library: FILES[library.name][0],
                 program: example.digest, program.with_name(pair.sidecar): pair.record}
    originals.update({mesh_folder / f"{name}.stl": mill_rig.PIN[f"{name}.stl"]
                      for name, _, _ in mill_rig.PARTS["vmc"]})
    for path, digest in originals.items():
        assert sha256(path.read_bytes()).hexdigest() == digest, path.name
    if args.views:
        views = args.views.resolve()
        assert not any(views.is_relative_to(folder.resolve()) for folder in (ROOT, inputs, libraries))
        views.mkdir(mode=0o700)
    else:
        views = None

    app = W.QApplication([])
    win = MainWindow(reader_python=Path(os.environ["QCAM_READER_PYTHON"]))
    win.mill_library = inputs
    try:
        win.show()
        assert win.open_path(library) and win.open_path(plate, preview=True)
        wait(lambda: not win.job)
        before = design(win, views)
        modal(lambda: click(win.mill_button), lambda dialog: mill(win, dialog, example, views))
        assert design_state(win) == before and not win.dirty
        for path, digest in originals.items():
            assert sha256(path.read_bytes()).hexdigest() == digest, path.name
        print("PASS paper CAD, graphite vertical mill and teal path, compact and wide with breakpoint checks")
    finally:
        win.close()
        app.processEvents()


if __name__ == "__main__":
    main()

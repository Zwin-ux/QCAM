"""Offscreen material probes on the four original CAMotics projects."""
import argparse
import os
from pathlib import Path
import re
import runpy
import sys

ROOT = Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT / "launch.py"))["verify"]()
sys.path.insert(0, str(ROOT))
from PySide6.QtTest import QTest
from qcam_core import mill_material, mill_source, mill_study
from qcam_native.mill_player import Player
from qcam_native.qt_compat import Qt, QtWidgets as W


def center(r, key):
    row, col = divmod(key, r.columns)
    return (r.stock.lo[0] + (col + .5) * r.pitch_x,
            r.stock.lo[1] + (row + .5) * r.pitch_y, r.stock.hi[2])


def changes(r, key):
    """Read the event log directly, independently of cursor seeks and the probe."""
    ids = memoryview(r.ids).cast("I")
    before, after = memoryview(r.before).cast("d"), memoryview(r.after).cast("d")
    return tuple((event, before[i], after[i])
                 for event, (a, b) in enumerate(zip(r.offsets, r.offsets[1:]))
                 for i in range(a, b) if ids[i] == key)


def witnesses(r, v):
    # Pick a visible sample whose nearest whole mouse pixel is strictly in its cell.
    lo, hi = v._map(r.stock.lo), v._map(r.stock.hi)
    dx, dy = (hi.x()-lo.x()) / r.columns, (lo.y()-hi.y()) / r.rows
    inside = v.rect().adjusted(40, 60, -68, -74)
    seen = bytearray(r.columns * r.rows)
    click = repeat = None
    for key in memoryview(r.ids).cast("I"):
        if seen[key]:
            repeat = key
        seen[key] = 1
        if click is None:
            pt = v._map(center(r, key))
            px = pt.toPoint()
            if (inside.contains(px) and abs(px.x()-pt.x()) < .49*dx
                    and abs(px.y()-pt.y()) < .49*dy):
                click = key, px
        if click and repeat is not None:
            break
    assert click, r.stock.source.name
    return click, repeat


def section(v, mode, point, depth):
    def chart():
        image = v.grab().toImage()
        w, h = image.width(), image.height()
        return image.copy(w//4, h//5, w//2, 3*h//5)

    key = v.pin
    v.view(mode)
    before = chart()
    text = v.surface.section_info
    numbers = [float(n) for n in re.findall(r"[-+]?\d+(?:\.\d+)?", text)]
    for expected in (*point[:2], depth):
        assert any(abs(n-expected) <= .00051 for n in numbers), (mode, expected, text)
    QTest.keyClick(v, Qt.Key_Plus)
    assert v.zoom > 1 and chart() != before, mode
    QTest.keyClick(v, Qt.Key_Home)
    assert v.zoom == 1 and chart() == before and v.pin == key, mode


def check(player, study):
    v, r = player.view, study.removal
    end = len(player.events)-1
    player.display.setCurrentIndex(player.display.findData("stock"))
    player.seek(end)
    middle = (r.rows//2)*r.columns + r.columns//3
    v.view("Iso")
    W.QApplication.processEvents()
    v.grab()
    assert v.surface.cell(v, v._map(center(r, middle))) is None
    v.view("XY")
    v.grab()
    x, y, z = r.stock.lo
    assert v.surface.cell(v, v._map((x-r.pitch_x, y+r.pitch_y, z))) is None
    (key, px), repeated = witnesses(r, v)
    QTest.mouseClick(v, Qt.LeftButton, pos=px)
    assert v.pin == key and player.index == changes(r, key)[0][0]
    v.clear_pin()
    assert v.pin is None
    key = repeated if repeated is not None else key
    log = changes(r, key)
    assert log == v.surface.history(key)
    assert all(a > b and player.events[i].kind == "feed" for i, a, b in log)
    v.pin_cell(key)
    player.seek(end)
    v.visit("first")
    assert player.index == log[0][0]
    v.visit("previous")
    assert player.index == log[0][0]
    if len(log) > 1:
        v.visit("next")
        assert player.index == log[1][0]
        v.visit("previous")
        assert player.index == log[0][0]
    point = center(r, key)
    for mode in ("XZ", "YZ"):
        section(v, mode, point, r.stock.hi[2] - log[0][2])
    v.view("XY")
    v.yaw = 31.
    v.redraw()
    v.grab()
    assert v.surface.cell(v, v._map(center(r, middle))) == middle
    assert v.pin == key and player.index == log[0][0]
    if study.coverage:
        grid = study.coverage
        player.display.setCurrentIndex(player.display.findData("coverage"))
        player.seek(end)
        mask = grid.frame(end).mask
        # Prefer a cell where the earliest possible touch and full proof differ.
        certain = mask.index(2)
        for cell, kind in enumerate(mask):
            if kind == 2 and len(set(grid.visits(cell % grid.columns, cell // grid.columns))) == 2:
                certain = cell
                break
        for cell in (mask.index(0), mask.index(1), certain):
            possible, full = grid.visits(cell % grid.columns, cell // grid.columns)
            v.pin_cell(cell)
            player.seek(end)
            v.visit("first")
            assert player.index == (end if possible is None else possible)
            player.seek(0)
            v.visit("full")
            assert player.index == (0 if full is None else full)
    assert v.pin is not None
    return len(log) > 1


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("inputs", type=Path)
    args = parser.parse_args()
    if os.environ.get("QT_QPA_PLATFORM") != "offscreen":
        raise SystemExit("Use the offscreen quiet runner.")
    app = W.QApplication([])
    player = Player()
    repeated = False
    try:
        for i, (digest, source) in enumerate(mill_material.SOURCES.items()):
            path = args.inputs.resolve() / "camotics" / source.path
            session = mill_source.Session()
            session.open(path)
            assert session.original.digest == digest
            raw = session.original.data
            study = mill_study.build(raw, raw, session.revision, mill_study.suggested(digest),
                                     material=mill_material.document(path, digest))
            player.resize(*((1024, 680), (1440, 900))[i % 2])
            player.show()
            player.bind(study, session)
            app.processEvents()
            assert player.view.pin is None
            repeated |= check(player, study)
        assert repeated, "No repeated lowering was exercised."
        player.release()
        assert player.view.pin is None
        print("PASS", len(mill_material.SOURCES), "pinned projects, probe history, sections and visits")
    finally:
        player.close()


if __name__ == "__main__":
    main()

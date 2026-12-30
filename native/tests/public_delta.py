"""Compare two original exports on the exact same part in JSON and the Qt workspace."""
import argparse
from dataclasses import replace
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT / "launch.py"))["verify"]()
sys.path.insert(0, str(ROOT))
from PySide6.QtTest import QTest
from qcam_core.library_delta import compare
from qcam_native.library_delta import Comparison
from qcam_native.qt_compat import Qt, QtCore as C, QtWidgets as W
from qcam_native.workspace import MainWindow
from tests.public_cutters import FILES
from tests.public_floors import click, wait
from tests.public_spindle_cli import command, PART

PLATE = "7d339d45bc1b8324045a3fe8a59feb29a4a74ea79a6fd9fe31d2c618ea7a1911"


def terminal(folder, plate, drawer, a, b, lang, cover):
    pair = ("compare", "--part", plate, "--library", a, "--against", b)
    result = command(folder, *pair)
    assert result == command(folder, *pair, "--part-sha256", PLATE, "--library-sha256", FILES[a.name][0],
                             "--against-sha256", FILES[b.name][0])
    assert not any(p.name in json.dumps(result) or str(p.parent) in json.dumps(result) for p in (plate,a,b))
    for option in ("--part-sha256", "--library-sha256", "--against-sha256"):
        failure = command(folder, *pair, option, "0"*64, error=True)
        if option == "--against-sha256":
            assert failure == {"error": "The second library differs from the compared Fusion library."}
    command(folder, *pair, "--against", a, error=True)
    counts = result["counts"]
    assert (counts["total"], counts["changed"], counts["gained_full"], counts["lost_full"]) == (69,69,0,5)
    assert len({row["feature_key"] for row in result["features"]}) == len(result["features"]) == counts["total"]
    assert counts["library"]["full"] == 69 and counts["against"]["full"] == 64
    assert counts["against"]["unresolved"] == 5 and result["unclassified_faces"] == 6
    for i, row in enumerate(result["features"]):
        assert row["feature"] == i+1 and row["feature_key"] and row["library"]["status"] == "full"
        if 5 <= i:
            assert row["against"]["status"] == "full" and row["remaining_delta_mm3"] == 0
            assert "tool_guid" in row["changes"] and "status" not in row["changes"]
            if 29 <= i:
                before, after = row["library"]["slot_sweep"], row["against"]["slot_sweep"]
                assert before == {"mode": "straight", "center_offset_mm": 0.}
                assert after["mode"] == "offset" and math.isclose(after["center_offset_mm"], .4125)
                assert "slot_sweep" in row["changes"]
        else:
            assert row["against"]["status"] == "unresolved" and "status" in row["changes"]
            assert row["against"]["reason"] and row["against"]["tool_guid"] is None
            assert row["remaining_delta_mm3"] == row["nominal_mm3"] > 0
    # The earlier width rule's 45 losses include all 40 offset slots. Live comparison
    # leaves those slots full in both directions. Only five holes change status.
    reverse = command(folder, "compare", "--part", plate, "--library", b, "--against", a,
                      "--part-sha256", PLATE, "--library-sha256", FILES[b.name][0],
                      "--against-sha256", FILES[a.name][0])
    sources = result["sources_sha256"]
    assert sources["part"] == PLATE and sources["library"] == FILES[a.name][0]
    assert sources["against"] == FILES[b.name][0]
    assert reverse["sources_sha256"] == dict(sources, library=sources["against"], against=sources["library"])
    assert reverse["counts"]["gained_full"] == 5 and reverse["counts"]["lost_full"] == 0
    assert reverse["counts"]["library"] == counts["against"]
    assert reverse["counts"]["against"] == counts["library"]
    for r, s in zip(result["features"], reverse["features"], strict=True):
        assert all(r[k] == s[k] for k in ("feature", "feature_key", "kind", "nominal_mm3"))
        assert r["library"] == s["against"] and r["against"] == s["library"]
        assert set(r["changes"]) == set(s["changes"])
        delta = r["against"]["remaining_mm3"] - r["library"]["remaining_mm3"]
        assert r["remaining_delta_mm3"] == delta == -s["remaining_delta_mm3"]
    pocket = command(folder, "compare", "--part", drawer, "--library", lang, "--against", a)
    row, = pocket["features"]
    assert row["library"]["status"] == row["against"]["status"] == "partial"
    assert row["library"]["holder_available"] and not row["against"]["holder_available"]
    assert row["against"]["ties"] == 5 and "holder_available" in row["changes"]
    assert math.isclose(row["remaining_delta_mm3"], (4-math.pi) * (2**2 - 3.175**2) * 15.5)
    if cover:
        data = command(folder, "compare", "--part", cover, "--library", b, "--against", a)
        segment, = [r for r in data["features"] if r["kind"] == "Bore segment"]
        assert segment["library"]["status"] == segment["against"]["status"] == "unsupported"
        assert segment["nominal_mm3"] is segment["remaining_delta_mm3"] is None
        assert segment["against"]["remaining_mm3"] is None and not segment["changes"]
    print("PASS deterministic comparison, digest pins, coverage loss, ties and independent corner volume")
    return result


def workspace(folder, plate, drawer, a, b, lang, expected, views):
    app = W.QApplication([])
    window = MainWindow(reader_python=Path(os.environ["QCAM_READER_PYTHON"]))
    sim = window.simulation
    window.resize(1024,680)
    window.show()
    window.activateWindow()

    def inspect(path, check=None):
        # Only substitute the native picker. Run the real modal interaction and button callbacks.
        failures, seen = [], []

        def run(dialog):
            def interact():
                try:
                    assert dialog.isVisible() and not sim.timer.isActive()
                    assert dialog.width() <= window.width() and dialog.height() <= window.height()
                    assert not dialog.tree.horizontalScrollBar().isVisible()
                    seen.append(dialog)
                    check(dialog)
                    assert not dialog.isVisible()
                except Exception as exc:
                    failures.append(exc)
                    dialog.reject()
            C.QTimer.singleShot(70, interact)
            return W.QDialog.exec(dialog)

        with patch.object(W.QFileDialog, "getOpenFileNames", return_value=([str(path)] if path else [], "")), \
                patch.object(Comparison, "exec", run):
            click(sim.delta)
        if failures:
            raise failures[0]
        assert bool(seen) == bool(check)
        window.activateWindow()
        wait(window.isActiveWindow)
        assert not window.dirty

    def capture(dialog, name):
        QTest.qWait(40)
        image = dialog.grab()
        assert not image.isNull()
        if views:
            assert image.save(str(views / (name + ".png")))
        print("PASS", app.platformName(), name, window.width(), window.height(), flush=True)

    def cancel_empty_filter():
        def state():
            return (sim.current(), sim.slider.value(), sim.scenes.currentIndex(),
                    sim.stock_view.camera_pose(), sim.view.camera_pose(),
                    sim.panel.isVisible(), window.ticket, window.dirty)

        def empty(dialog):
            tree = dialog.tree
            assert tree.hasFocus() and dialog.selected_index() == before[0]
            text = " ".join(" ".join(field.text().split()) for field in dialog.findChildren(W.QLabel)
                            if field.isVisible())
            assert "Lost full coverage 5" in text and "64 full · 0 partial · 5 unresolved" in text
            tree.sortItems(4, Qt.DescendingOrder)
            dialog.filter.setCurrentText("Lost full coverage")
            assert {i.index for i in dialog.items if not i.isHidden()} == set(range(5))
            QTest.keyClick(tree, Qt.Key_Home)
            loss = tree.currentItem()
            assert loss.isSelected() and loss.index == 4 != before[0] and loss.delta > 0
            # An empty filter must clear Qt's selection too. A hidden current
            # row can look empty to selected_index() while retaining a target.
            dialog.filter.setCurrentText("Gained full coverage")
            assert dialog.summary.text() == "No matching features"
            assert tree.currentItem() is None and not tree.selectionModel().hasSelection()
            assert dialog.selected_index() is None and all(field.text() == "—" for field in dialog.details)
            assert not any(button.isEnabled() for button in (dialog.focus, dialog.inspect_a, dialog.inspect_b))
            assert dialog.change.isEnabled() and not dialog.switch
            assert tree.hasFocus()
            QTest.keyClick(tree, Qt.Key_Return)
            assert dialog.isVisible() and state() == before
            capture(dialog, f"empty-cancel-{window.width()}")
            QTest.keyClick(tree, Qt.Key_Escape)

        before = state()
        sim.toggle()
        assert sim.timer.isActive()
        inspect(b, empty)
        assert not sim.timer.isActive() and state() == before
        assert sim.source is source and sim.study is study and sim.library is study.library and sim.library_path == a

    def review(dialog):
        assert dialog.rows == expected["features"]
        dialog.tree.sortItems(4, Qt.DescendingOrder)
        assert dialog.tree.topLevelItem(0).delta == max(i.delta for i in dialog.items)
        dialog.tree.sortItems(0, Qt.AscendingOrder)
        dialog.filter.setCurrentIndex(2)
        assert not dialog.focus.isEnabled() and all(i.isHidden() for i in dialog.items)
        dialog.filter.setCurrentIndex(5)
        assert sum(not i.isHidden() for i in dialog.items) == 5
        dialog.filter.setCurrentIndex(3)
        assert sum(not i.isHidden() for i in dialog.items) == 5
        dialog.tree.setFocus()
        QTest.keyClick(dialog.tree, Qt.Key_Home)
        QTest.keyClick(dialog.tree, Qt.Key_Down)
        assert dialog.tree.currentItem().index == 1 and "Unresolved" in dialog.details[1].text()
        capture(dialog, "losses")
        QTest.keyClick(dialog.focus, Qt.Key_Space)

    def stale(dialog):
        # Replace only a disposable copy with another complete, original public export.
        temp.write_bytes(lang.read_bytes())
        click(dialog.change)

    def switch(dialog):
        dialog.tree.setCurrentItem(dialog.items[43])
        capture(dialog, "switch")
        click(dialog.change)

    def same(dialog):
        assert not dialog.change.isEnabled() and not any(r["changes"] for r in dialog.rows)
        QTest.keyClick(dialog, Qt.Key_Escape)

    def changed_session(dialog):
        assert sim.connect_file(lang)
        replacement = sim.study
        click(dialog.change)
        assert not dialog.switch and dialog.result() == W.QDialog.Rejected
        assert not dialog.isVisible() and sim.library_path == lang and sim.study is replacement

    def pocket(dialog):
        assert "Sharp corners" in dialog.details[0].text()
        capture(dialog, "pocket")
        QTest.keyClick(dialog, Qt.Key_Escape)

    try:
        assert sim.connect_file(a) and window.open_path(plate, preview=True)
        wait(lambda: not window.job)
        study, source = sim.study, sim.source
        assert sim.active and study.simulated == 69
        for changed in (replace(study, geometry=""), replace(study, choices=study.choices[::-1])):
            try:
                compare(study, changed)
            except ValueError:
                pass
            else:
                raise AssertionError("Accepted mismatched geometry or feature order")
        sim.slider.setValue(720)
        sim.toggle()
        inspect("", None)
        assert not sim.timer.isActive()
        old = sim.slider.value()
        inspect(drawer, None)
        assert window.alert.isVisible() and sim.study is study and sim.slider.value() == old
        inspect(a, same)
        assert sim.slider.value() == old and sim.study is study
        cancel_empty_filter()
        inspect(b, review)
        assert sim.study is study and sim.current() == 1 and sim.view.isVisible()
        temp = folder / b.name
        temp.write_bytes(b.read_bytes())
        inspect(temp, stale)
        assert "changed" in window.alert.text() and sim.study is study and sim.current() == 1
        window.resize(1440,900)
        QTest.qWait(60)
        cancel_empty_filter()
        inspect(b, switch)
        assert sim.source is source and sim.library_path == b and sim.current() == 43
        assert sim.study.simulated == 64
        selected = sim.study.choices[43]
        assert selected.hole == study.choices[43].hole and selected.tool.row == 5
        assert math.isclose(selected.slot_offset_mm, .4125)
        inspect(a, changed_session)
        assert sim.source is source and sim.library_path == lang
        assert window.open_path(drawer, preview=True)
        wait(lambda: not window.job)
        inspect(a, pocket)
        assert sim.library_path == lang and sim.study.source_key == "step:" + PART
        print("PASS library comparison, keyboard focus, deliberate switch, cancellation and stale input rejection")
    finally:
        window.hide()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("plate", "fixtures", "libraries"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--recesses", type=Path)
    parser.add_argument("--views", type=Path)
    args = parser.parse_args()
    if args.views:
        assert not args.views.resolve().is_relative_to(ROOT)
        args.views.mkdir(mode=0o700)
    plate = args.plate.absolute()
    drawer = args.fixtures.absolute() / "Voltavox.step"
    libraries = [args.libraries.absolute() / name for name in ("Copenhagen.tools", "Carbide3D.json", "Langmuir.json")]
    originals = {plate: PLATE, drawer: PART, **{p: FILES[p.name][0] for p in libraries}}
    cover = args.recesses.absolute() / "COVERCHECK_BOTTOM.STEP" if args.recesses else None
    if cover:
        originals[cover] = "2b9b78c100c49496123c06c7da94850c7630f883134e8533d4165c1f7f530c39"
    assert all(sha256(p.read_bytes()).hexdigest() == digest for p, digest in originals.items())
    with TemporaryDirectory() as temp:
        inputs = (Path(temp), plate, drawer, *libraries)
        expected = terminal(*inputs, cover)
        workspace(*inputs, expected, args.views)
    assert all(sha256(p.read_bytes()).hexdigest() == digest for p, digest in originals.items())


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions")
    main()

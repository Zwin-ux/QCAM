"""Switch pinned Fusion libraries on one unchanged part with a measured spindle pose."""
import argparse
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import runpy
import sys
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT / "launch.py"))["verify"]()
sys.path.insert(0, str(ROOT))
from PySide6.QtTest import QTest
from qcam_core import fixture_check, motion
from qcam_native.qt_compat import Qt, QtWidgets as W
from qcam_native.workspace import MainWindow
from tests.public_cutters import FILES
from tests.public_fixture_workflow import PART, JAW, original
from tests.public_floors import click, wait
from tests.public_stock import PLATES

PAIR = "spindle-fixture"
POSE = (0., 0., 65.)
SIZES = ((1024, 680), (1440, 900))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixtures", type=Path)
    parser.add_argument("libraries", type=Path)
    parser.add_argument("spindle", type=Path)
    parser.add_argument("--plate", type=Path, help="Also check a non-first opening on either public goBILDA plate")
    parser.add_argument("--views", type=Path)
    args = parser.parse_args()
    drawer = original(args.fixtures / "Voltavox.step", PART)
    jaw = original(args.fixtures / "straight-jaw.step", JAW)
    spindle = original(args.spindle, motion.HTNC)
    lang, cop = (original(args.libraries / name, FILES[name][0])
                 for name in ("Langmuir.json", "Copenhagen.tools"))
    if args.plate:
        plate_key = "step:" + sha256(args.plate.read_bytes()).hexdigest()
        assert plate_key in {p[0] for p in PLATES}
    if args.views:
        assert not args.views.resolve().is_relative_to(ROOT)
        args.views.mkdir(mode=0o700)
    app = W.QApplication([])
    assert app.platformName()=="offscreen"
    w = MainWindow(reader_python=Path(os.environ["QCAM_READER_PYTHON"]))
    s = w.simulation
    f, m = s.fixture, s.motion
    w.resize(*SIZES[0])
    w.show()
    w.activateWindow()

    def capture(label, size):
        QTest.qWait(60)
        assert (w.width(), w.height()) == size and not w.dirty
        if args.views:
            assert w.grab().save(str(args.views / f"{label}-{size[0]}.png"))

    def settle():
        wait(lambda: not w.job and not f.busy and not m.busy)
        assert not w.dirty and not w.alert.isVisible(), w.alert.text()
        assert f.queries.keys() == f.results.keys()
        assert all(fixture_check.matches(f.queries[k], r) for k, r in f.results.items())

    def retained(path, body, fixture, position, index, opening):
        assert s.active and s.source is w.doc.primary is body
        assert s.library_path == path and s.study.library.sha256 == s.library.sha256 == FILES[path.name][0]
        assert f.body is fixture and f.offset == position
        assert s.current() == f.index == index and s.study.choices[index].hole == opening

    def cleared():
        assert m.data is m.selected is m.view.witness is None
        assert not m.view.moving and not m.view._shared and not m.view._closest
        assert not m.timer.isActive() and not m.transport.isVisible() and not m.save_setup.isEnabled()
        assert not any(row.isVisible() for row in m.rows.values())

    def cycle(size, axis, offsets):
        w.resize(*size)
        m.axis.setCurrentIndex(axis)
        for field, value in zip(m.offsets, offsets):
            field.setValue(value)
        settle()
        body, fixture, study = s.source, f.body, s.study
        choice, = study.choices
        assert body.key == "step:" + PART and fixture.key == "step:" + JAW

        def context(path):
            retained(path, body, fixture, POSE, 0, choice.hole)
            assert s.slider.value()==660
            assert m.active and m.spindle == group and m.axis.currentIndex() == axis
            assert tuple(field.value() for field in m.offsets) == offsets
            envelope = json.loads(f.queries[1])["envelope"]
            assert envelope["library"] == FILES[path.name][0]
            assert envelope["source"] == choice.hole.key and envelope["disk"] == s.study.choices[0].disk.guid

        def witness():
            assert m.data and m.data["request_id"] == sha256(m.request).hexdigest(), m.detail.text()
            assert m.data["diameter"] == 67. and m.transport.isVisible() and m.save_setup.isEnabled()
            click(m.rows[PAIR])
            r, seen = m.data["results"][PAIR], m.view.witness
            assert r["status"] == "overlap" and r["volume"] > 0
            assert m.selected == PAIR and (seen.component, seen.target, seen.kind) == ("spindle", "fixture", "overlap")
            assert m.view.fraction == seen.fraction == r["fraction"] and bool(m.view._shared) == bool(r["common"])
            assert not m.timer.isActive() and m.data["request_id"] in m.detail.toolTip()
            return r

        context(lang)
        measured = witness()
        old, serial, request = m.data, m.serial, m.request
        doc = json.loads(request)
        assert doc["primary"] == body.key and doc["geometry"] == body.index.geometry_digest
        assert doc["fixture"] == fixture.key and doc["library"] == FILES[lang.name][0]
        center = fixture_check.center(body)
        assert doc["center_mm"] == [a+b for a, b in zip(center, POSE)]
        assert doc["feature"] == choice.hole.key and doc["tool"] == choice.disk.guid
        assert doc["spindle"] == motion.HTNC and doc["group"] == dict(indices=[1, 2, 3], axis="+Y", datum=[0., 0., 0.])
        assert doc["axis"] == ("X", "Z")[axis] and doc["offset"] == list(offsets)
        assert all(math.isclose(a, b+d, rel_tol=0., abs_tol=1e-5)
                   for a, b, d in zip(old["end"][1:], center[1:], offsets))
        if axis:
            assert old["start"][2] > old["end"][2]
        else:
            assert old["start"][0] < old["end"][0]
            assert math.isclose(measured["volume"], 3387.452591, rel_tol=0., abs_tol=1e-5)
        capture("before", size)

        # A real second file under the wrong pin must stop playback without replacing its valid result.
        pose = m.view.witness
        m.slider.setValue(1337)
        QTest.mouseClick(m.play, Qt.LeftButton)
        assert m.timer.isActive()
        frame = m.slider.value()
        assert not s.connect_file(cop, expected_sha256=FILES[lang.name][0])
        assert w.alert.isVisible() and "retained" in w.alert.text().lower()
        context(lang)
        assert s.study is study and m.data is old and m.request == request and m.selected == PAIR
        assert m.view.witness is pose and m.slider.value() == frame and not m.timer.isActive()
        assert m.transport.isVisible() and m.save_setup.isEnabled()
        click(m.jump)
        assert m.view.fraction == pose.fraction and m.view.witness is pose
        capture("refused", size)

        assert w.open_path(cop)
        cleared()
        m._receive(serial, old)
        settle()
        context(cop)
        cleared()
        assert m.request is None and m.library.isVisible() and "holder" in m.detail.text().lower()
        assert old["request_id"] not in m.detail.toolTip()
        capture("no-holder", size)

        assert w.open_path(lang)
        assert m.request == request and m.serial != serial
        # Even though the bytes match again, the previous worker cannot satisfy this request.
        m._receive(serial, old)
        cleared()
        settle()
        context(lang)
        assert m.data is not old and m.request == request
        fresh = witness()
        assert fresh["fraction"] == measured["fraction"] and fresh["component"] == measured["component"]
        assert math.isclose(fresh["volume"], measured["volume"], rel_tol=0., abs_tol=1e-5)
        capture("recomputed", size)
        def edit_setup():
            click(w.sim_button)
            click(w.edit_setup)
            assert not s.active and not w.brief_active and w.doc.primary is body

        def resume(path):
            assert not s.active and not w.brief_active and w.doc.primary is body
            click(w.brief_button)
            click(w.sim_button)
            settle()
            context(path)

        result, pose, frame = m.data, m.view.witness, m.slider.value()
        edit_setup()
        original_name = w.title_edit.text()
        w.title_edit.setText("Renamed drawer")
        click(w.apply_button)
        assert w.doc.title == "Renamed drawer" and w.doc.primary is body
        assert f.body is fixture and m.spindle == group
        w.undo()
        assert w.title_edit.text() == original_name
        resume(lang)
        assert m.data is result and m.view.witness is pose and m.request == request
        assert m.slider.value() == frame and not m.timer.isActive()
        for path in (lang, cop, lang):
            edit_setup()
            before = w.doc
            w.title_edit.setText("Pending name")
            assert w.draft and not w.brief_button.isEnabled()
            assert w.open_path(path, preview=True)
            assert w.doc is before and not s.active and not w.brief_active
            assert w.draft and not w.brief_button.isEnabled() and w.title_edit.text() == "Pending name"
            w.revert()
            resume(path)
            if path == cop:
                cleared()
                assert m.request is None and m.library.isVisible()
            else:
                assert m.request == request
                restored = witness()
                assert math.isclose(restored["volume"], measured["volume"], rel_tol=0., abs_tol=1e-5)
        assert m.data is not result
        print("PASS Edit setup and library changes",size,flush=True)
        print("PASS", size, doc["axis"], offsets, old["request_id"], m.data["request_id"],
              PAIR, fresh["fraction"], fresh["volume"], flush=True)

    try:
        assert s.connect_file(lang) and w.open_path(drawer, preview=True)
        wait(lambda: not w.job and s.active)
        s.slider.setValue(660)
        assert f.load(jaw)
        settle()
        f.set_offset(POSE)
        group = motion.read_spindle(spindle).bind([1, 2, 3], "+Y", [0., 0., 0.])
        m.attach(group)
        click(s.buttons[5])
        cycle(SIZES[0], 0, (0., 12.))
        cycle(SIZES[1], 1, (.125, -48.))

        if args.plate:
            assert w.open_path(args.plate, preview=True)
            wait(lambda: not w.job and s.active)
            assert s.source.key == plate_key and not f.body and not m.spindle
            cleared()
            s.slider.setValue(8437)
            body, opening = s.source, s.study.choices[8].hole
            assert s.current() == 8 and opening != s.study.choices[0].hole
            assert f.load(jaw)
            settle()
            fixture, position = f.body, (21., 12., 3.)
            f.set_offset(position)
            settle()
            for size in SIZES:
                w.resize(*size)
                for path in (cop, lang):
                    assert w.open_path(path)
                    settle()
                    retained(path, body, fixture, position, 8, opening)
                    assert s.slider.value()==8437
                    assert f.view.isVisible() and s.buttons[4].isChecked()
                    capture("ninth-" + path.stem, size)
                print("PASS", size, "same ninth opening", opening.key, flush=True)
    finally:
        with patch.object(W.QMessageBox,"question",return_value=W.QMessageBox.Discard):
            w.close()
        app.processEvents()


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions")
    main()

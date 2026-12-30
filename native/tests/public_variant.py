"""Exercise a proposed CAD change on the small public goBILDA plate in isolation."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT/"launch.py"))["verify"]()
sys.path.insert(0, str(ROOT))
from PySide6.QtTest import QTest
from qcam_native.qt_compat import Qt, QtCore as C, QtWidgets as W
from qcam_native.workspace import MainWindow
from qcam_native.variant import VariantDialog
from qcam_core import bore_revision
from tests.public_stock import PLATES
from tests.public_cutters import FILES


def wait(predicate):
    deadline = time.monotonic() + 60
    while not predicate():
        if time.monotonic() > deadline:
            raise RuntimeError("Preview timed out")
        QTest.qWait(15)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("plate", type=Path)
    p.add_argument("libraries", type=Path)
    p.add_argument("--views", type=Path)
    args = p.parse_args()
    if args.views:
        assert not args.views.resolve().is_relative_to(ROOT)
        args.views.mkdir(mode=0o700)
    source = args.plate.absolute()
    library = args.libraries.absolute() / "Copenhagen.tools"
    raw = source.read_bytes()
    assert "step:"+hashlib.sha256(raw).hexdigest() == PLATES[1][0]
    assert hashlib.sha256(library.read_bytes()).hexdigest() == FILES[library.name][0]

    def cli(diameter, success):
        proc = subprocess.run([sys.executable, "-IB", ROOT/"tools/spindle.py", "variant",
                               "--part", source, "--library", library, "--feature", "1",
                               "--diameter", diameter, "--part-sha256", PLATES[1][0][5:]],
                              capture_output=True, text=True, timeout=90)
        assert proc.returncode == (0 if success else 2), proc.stdout
        assert not proc.stderr and str(source.parent) not in proc.stdout
        return json.loads(proc.stdout)

    def replay(path, success):
        proc = subprocess.run([sys.executable, "-IB", ROOT/"tools/spindle.py", "replay",
                               "--part", source, "--library", library, "--revision", path],
                              capture_output=True, text=True, timeout=90)
        assert proc.returncode == (0 if success else 2), proc.stdout
        assert not proc.stderr and str(path.parent) not in proc.stdout
        return json.loads(proc.stdout)

    assert "error" in cli("30", False)
    expected = cli("15", True)
    assert abs(expected["original"]["diameter_mm"] - 14) < 1e-6
    assert abs(expected["revised"]["diameter_mm"] - 15) < 1e-6
    assert math.isclose(expected["volume_reduction_mm3"], math.pi * 29 * 2.5 / 4)
    app = W.QApplication([])
    w = MainWindow(reader_python=Path(os.environ["QCAM_READER_PYTHON"]))
    sim = w.simulation

    def capture(widget, name):
        QTest.qWait(80)
        if args.views:
            assert widget.grab().save(str(args.views / (name+".png")))

    try:
        w.resize(1024,680)
        w.show()
        assert w.open_path(library)
        assert w.open_path(source, preview=True)
        wait(lambda: not w.job)
        before = sim.study
        assert sim.edit_hole.isVisible() and sim.current() == 0
        capture(w, "study")
        opened = []
        with patch.object(VariantDialog, "exec", lambda d: opened.append(d.size_field.value())):
            QTest.mouseClick(sim.edit_hole, Qt.LeftButton)
            assert len(opened) == 1
            sim.offer_hole(0, 15)
            assert sim.review_offer.isVisible()
            QTest.mouseClick(sim.dismiss_offer, Qt.LeftButton)
            assert not sim.offer
            sim.offer_hole(0, 15)
            capture(w, "proposal")
            QTest.mouseClick(sim.review_offer, Qt.LeftButton)
            assert len(opened) == 2 and sim.offer is None
            assert opened[-1] == 15
        d = VariantDialog(sim, 0, 15)
        d.setModal(True)
        d.show()
        d.activateWindow()
        d.preview.setFocus()
        wait(lambda: d.preview.hasFocus())
        assert d._current() and d.preview.isEnabled(), (d._current(), d.preview.isEnabled(), d.size_field.value(), d.status.text(), w.job, w.publication)
        QTest.keyClick(d.preview, Qt.Key_Space)
        QTest.qWait(200)
        assert d.job or d.result, (d.status.text(), d._current(), d.preview.hasFocus())
        wait(lambda: d.job is None)
        assert d.result and d.save.isEnabled(), d.status.text()
        after = d.result[0]
        assert after.key == "step:" + expected["variant_sha256"]
        assert d.view.study is d.result[1] and d.view.index + 1 == expected["revised"]["feature"]
        capture(d,"variant")
        QTest.mouseClick(d.original, Qt.LeftButton)
        assert d.view.study is before and d.view.final_coverage and not d.save.isEnabled()
        QTest.mouseClick(d.changed, Qt.LeftButton)
        assert d.view.study is d.result[1]
        with tempfile.TemporaryDirectory() as folder:
            assert d.record == bore_revision.create(expected), d.status.text()
            with patch("qcam_native.picker.ROOT", Path(folder).resolve()):
                assert not d.publish_revision(Path(folder)/"Reserved.qrev")
                assert not d.publish_project(Path(folder)/"Reserved.qplate")
                assert not d.publish(Path(folder)/"Reserved.step")
                assert not list(Path(folder).iterdir())
            record = Path(folder)/"Bore.qrev"
            assert d.publish_revision(record)
            project = Path(folder)/"Portable.qplate"
            with patch.object(W.QFileDialog, "getSaveFileName", return_value=(str(project.with_suffix("")),"")):
                QTest.mouseClick(d.save_project, Qt.LeftButton)
            packed = project.read_bytes()
            assert packed.endswith(raw) and str(source.parent).encode() not in packed[:-len(raw)]
            assert not d.publish_project(project) and project.read_bytes() == packed
            assert not d.publish_project(project.with_suffix(".qbrief"))
            raw_record = record.read_bytes()
            assert not d.publish_revision(record) and record.read_bytes() == raw_record
            assert not d.publish_revision(record.with_suffix(".step"))
            QTest.keyClick(d.preview, Qt.Key_Z, Qt.ControlModifier)
            wait(lambda: d.record["active"] == "original")
            assert d.view.study is before and not d.save.isEnabled()
            original = Path(folder)/"Original.qrev"
            assert d.publish_revision(original)
            verified = replay(original, True)
            assert verified["variant"] == expected and verified["active"] == "original"
            assert verified["record_sha256"] == d.record["record_sha256"]
            d.reject()
            d = VariantDialog(sim, 0)
            d.setModal(True)
            d.show()
            d.activateWindow()
            assert d.restore_revision(original)
            assert not d.restore_revision(record) and not d.save_record.isEnabled()
            wait(lambda: not d.job)
            assert d.result and d.record["active"] == "original", d.status.text()
            assert d.view.study is before and d.size_field.value() == 15
            QTest.keyClick(d.preview, Qt.Key_Z, Qt.ControlModifier | Qt.ShiftModifier)
            wait(lambda: d.record["active"] == "child")
            assert d.result[0].raw == after.raw and d.view.study is d.result[1]
            restored = d.result
            stale = Path(folder)/"Stale.qrev"
            stale.write_bytes(raw_record[:28])
            assert not d.restore_revision(stale)
            other = next(value[0] for value in FILES.values() if value[0] != before.library.sha256)
            hashes = dict(expected["sources_sha256"], library=other)
            stale.write_text(bore_revision.dumps(bore_revision.create(dict(expected, sources_sha256=hashes))))
            assert not d.restore_revision(stale) and d.result is restored
            assert "error" in replay(stale, False)
            mismatch = dict(expected, variant_sha256=PLATES[0][0][5:])
            stale.write_text(bore_revision.dumps(bore_revision.create(mismatch)))
            assert d.restore_revision(stale)
            wait(lambda: not d.job)
            assert d.result is restored and d.save.isEnabled() and d.record == bore_revision.create(expected)
            assert d.restore_revision(record)
            wait(lambda: not d.job)
            assert d.result is not restored and d.result[0].raw == after.raw
            capture(d, "revision")
            copy = Path(folder)/"Copy.step"
            copy.write_bytes(b"occupied")
            assert not d.publish(copy) and copy.read_bytes() == b"occupied"
            assert not d.publish(copy.with_suffix(".qbrief"))
            fresh = Path(folder)/"Revised.step"
            assert d.publish(fresh) and fresh.read_bytes() == after.raw
            QTest.mouseClick(d.original, Qt.LeftButton)
            QTest.mouseClick(d.changed, Qt.LeftButton)
            assert not d.save.isEnabled() and not d.publish(fresh)
            d.size_field.setValue(30)
            assert not d.result and not d.save.isEnabled()
            d.rebuild()
            wait(lambda: not d.job)
            assert d.result is None and not d.save.isEnabled()
            d.size_field.setValue(15)
            d.rebuild()
            QTest.keyClick(d, Qt.Key_Escape)
            assert not d.isVisible() and not d.job
            assert sim.study is before and not w.dirty and w.doc.primary.raw == raw
            sim.jump(1)
            checked = []

            def check_open():
                dialog = W.QApplication.activeModalWidget()
                if not dialog:
                    return
                try:
                    wait(lambda: not dialog.job)
                    checked.append((dialog.index, dialog.record, dialog.result[0].key))
                finally:
                    dialog.reject()

            C.QTimer.singleShot(100, check_open)
            assert w.open_path(record)
            assert checked == [(0, bore_revision.create(expected), after.key)]
            assert sim.current() == 1 and sim.study is before
            w.resize(1440,900)
            assert w.open_path(fresh, preview=True)
            wait(lambda: not w.job)
            assert sim.source.key == after.key and sim.study is not before
            assert sim.study.simulated == expected["revised_covered"]
            capture(w, "reopen")
            assert not w.open_path(record) and sim.source.key == after.key
            cold = MainWindow(reader_python=w.reader)
            cold.resize(1024,680)
            cold.show()
            try:
                assert not cold.open_path(project) and not cold.doc
                assert cold.open_path(library)
                assert cold.open_path(project)
                cold.cancel()
                assert not cold.doc and not cold.job
                assert cold.open_path(project)
                wait(lambda: not cold.job)
                loaded = W.QApplication.activeModalWidget()
                assert isinstance(loaded, VariantDialog), cold.alert.text()
                assert loaded.result[0].raw == after.raw and loaded.record == bore_revision.create(expected)
                assert cold.doc.primary.raw == raw and not cold.dirty
                capture(loaded, "portable")
                loaded.size_field.setValue(15.25)
                loaded.rebuild()
                wait(lambda: not loaded.job)
                assert loaded.record["after_mm"] == 15.25 and loaded.result[0].key != after.key
                loaded.reject()
                broken = project.with_name("Interrupted.qplate")
                broken.write_bytes(packed[:-1])
                current = cold.doc
                assert cold.open_path(broken)
                wait(lambda: not cold.job)
                assert cold.doc is current and cold.alert.text() and not cold.dirty
                assert project.read_bytes() == packed
            finally:
                cold.close()
        assert source.read_bytes() == raw
        print("PASS proposed edit, keyboard, stale result, comparison, copy, reopen and CLI parity")
    finally:
        w.close()
        app.processEvents()


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions")
    main()

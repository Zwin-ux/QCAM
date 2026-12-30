"""Local reviews cross a process boundary. Never open a customer's draft or machine."""
import argparse
from dataclasses import replace
from hashlib import sha256
import json
import os
from pathlib import Path
import runpy
import stat
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT / "launch.py"))["verify"]()
sys.path.insert(0, str(ROOT))

from PySide6.QtTest import QTest
from qcam_core import mill_project as files, mill_reference as refs, mill_material, mill_replay
from qcam_core import mill_source, mill_study
from qcam_native.mill_workspace import evidence
from qcam_native.qt_compat import Qt, QtWidgets as W
from qcam_native.review_window import ReviewWindow
from qcam_native.workspace import MainWindow


def verify_input(path, digest):
    assert sha256(path.read_bytes()).hexdigest() == digest
    return path


def verify_comparison(linux):
    # Each copy is an intact public file with the same physical line layout.
    def report(a, b, mode):
        path = linux(a)
        original, working = path.read_bytes(), linux(b).read_bytes()
        record = refs.record_bytes(path, refs.LINUX[a].source)
        session = mill_source.Session.restore(original, working)
        study = mill_study.build(original, working, session.revision, mode, record=record)
        review = study.working.review
        project = mill_replay.capture(session, study, record, "working", len(review.events)-1,
                                      review.blocker.line, "path")
        _, restored, _ = mill_replay.resume(files.decode(files.encode(project)))
        assert evidence(study) == evidence(restored)
        return evidence(restored)

    empty = report(2, 4, "project")
    assert "No paired states" in empty and "No paired motions" in empty
    assert "agrees in the paired range" not in empty and "Original unpaired states" in empty
    partial = report(13, 12, "explicit")
    assert "State 1 differs" in partial and "No paired motions" in partial
    prefix = report(13, 12, "project")
    assert "State 1 differs" in prefix and "Motion agrees in the paired range" in prefix


def exercise(base, root, phase, width, views):
    def linux(i):
        pair = refs.LINUX[i]
        return verify_input(base/"linuxcnc/tests/interp"/pair.path, pair.source)

    def done(*, success=True):
        limit = time.monotonic()+20
        while mill.job and time.monotonic()<limit:
            W.QApplication.processEvents()
            time.sleep(.01)
        QTest.qWait(35)
        assert not mill.job
        assert dialog.width() <= width and dialog.height() <= height
        if success:
            assert player.isVisible() and mill._current(mill.study), editor.status.text()
            assert not player.timer.isActive()
        else:
            assert player.isVisible() and player.isEnabled() and editor.status.text()
            assert mill._current(mill.study) and not player.timer.isActive()
            assert player.context.text() == editor.status.text()
            assert "Replaying" not in player.context.text()
            assert actions.button.isVisible() and actions.button.isEnabled()
            assert not actions.cancel_open.isVisible() and not actions.keeping_page

    def opened(path):
        mill.show_editor()
        assert editor.open_path(path)
        mill.request()
        done()

    def save(stem):
        review = root/(stem+".millreview")
        receipt = root/(stem+".json")
        pre = actions.disclosure()
        assert "unencrypted" in pre.summary and "Producer" in pre.summary
        before = actions.capture()
        assert actions.save_path(review, pre.pin), editor.status.text()
        assert not editor.dirty()
        assert not actions.save_path(review, pre.pin)
        assert files.load(review) == before
        rec = actions.disclosure(receipt=True)
        assert actions.save_path(receipt, rec.pin, receipt=True), editor.status.text()
        assert actions.verify_path(receipt)
        for file in (review,receipt):
            assert stat.S_IMODE(file.stat().st_mode)==0o600
        data = receipt.read_bytes()
        assert bytes(base) not in data and bytes(root) not in data and before.original not in data
        assert before.working not in data and b"end_mm" not in data and b"feed_mm" not in data
        doc = json.loads(data)
        assert doc["project_pin"]==pre.pin and doc["study_key"]==mill.study.key
        assert "stock" in doc["exclusions"] and "physical_setup" in doc["exclusions"]
        return doc

    def restore(stem):
        path = root/(stem+".millreview")
        assert actions.open_path(path)
        done()
        assert editor.source_path is None and not editor.dirty()
        assert actions.capture()==files.load(path)
        assert actions.verify_path(root/(stem+".json"))
        assert not player.timer.isActive()

    def capture(name):
        if views:
            QTest.qWait(80)
            assert dialog.grab().save(str(views / f"{name}-{width}.png"))

    height = 680 if width==1024 else 900
    win = MainWindow(reader_python=Path(os.environ["QCAM_READER_PYTHON"]))
    win.resize(width,height)
    win.show()
    dialog = ReviewWindow(win)
    dialog.setModal(True)
    dialog.show()
    QTest.qWait(30)
    mill = dialog.mill
    actions, player, editor = mill.files, mill.player, mill.editor
    try:
        if phase == "write":
            verify_comparison(linux)
            opened(linux(2))
            assert player.index == 0 and player.events[0].kind == "state"
            player.seek(23)
            assert player.line==33 and player.events[23].occurrence==2
            record_line = mill.study.alignment.rows[23]
            assert record_line==44
            mill.program.click()
            assert editor.session.selection==33 and editor.isVisible()
            assert actions.capture().event==23
            editor._choose_line(3)
            assert actions.capture().line==3 and actions.capture().event==-1
            with tempfile.TemporaryDirectory() as temp:
                selected=Path(temp).resolve()/"selected.millreview"
                assert actions.save_path(selected,actions.disclosure().pin)
                assert actions.open_path(selected)
                done()
                assert player.line==3 and player.info.title.text()=="No event"
            player.seek(23)
            mill.program.click()
            assert editor.session.selection==33
            mill.review.click()
            assert player.index==23 and player.line==33 and player.isVisible()
            doc = save("visit")
            assert doc["selection"] == dict(page="working",line=33,ordinal=24,occurrence=2,
                                             leg=1,kind=player.events[23].kind)
            player.mode.setCurrentIndex(player.mode.findData("record"))
            assert player.events[player.index].record==record_line
            assert save("reference")["selection"]["line"]==record_line
            player.seek(player.index+1)
            player.mode.setCurrentIndex(0)
            assert player.index==24
            old = actions.disclosure()
            player._line(2)
            assert player.line==3 and player.info.title.text()=="No event"
            assert not actions.save_path(root/"stale.millreview",old.pin)
            assert not (root/"stale.millreview").exists()
            assert save("comment")["selection"]["ordinal"] is None

            player.edit_button.click()
            editor._choose_line(2)
            prior = editor.session.revision
            # Use only an existing line in the published companion return-mode case.
            editor.editor.setText(linux(3).read_bytes().splitlines()[1].decode("ascii"))
            assert editor._pending() and mill.study is None
            assert not actions.open_path(root/"visit.millreview") and editor._pending()
            editor.apply_button.click()
            assert editor.dirty() and editor.session.revision!=prior
            assert not actions.open_path(root/"visit.millreview")
            mill.request()
            done()
            player.delta.click()
            assert (player.line, player.index) == (2, 1)
            assert "retract" in player.context.text()
            player.other_difference.click()
            assert (player.line, mill.study.comparison.first_motion.index)==(18,5)
            assert mill.study.comparison.first_state.right.line==2
            player.overlay.click()
            QTest.qWait(55)
            assert player.view.overlay is mill.study.original.plot
            scale = player.view.scale
            capture("mill-comparison")
            doc = save("edit")
            assert doc["reference"]["working"]["first_difference"]==5
            player.mode.setCurrentIndex(player.mode.findData("original"))
            QTest.qWait(60)
            assert player.view.scale==scale
            mill.show_editor()
            editor.undo_button.click()
            assert editor.dirty() and not mill.study
            editor.redo_button.click()
            assert not editor.dirty()
            opened(linux(0))
            assert player.problem and player.index==-1
            assert save("stopped")["original"]["blocker"]["line"]==1
            player.mode.setCurrentIndex(player.mode.findData("record"))
            player.seek(128)
            save("unlinked")
            opened(linux(12))
            player.seek(3)
            doc = save("arc")
            assert doc["selection"]["kind"]=="arc" and doc["reference"]["original"]["matched_prefix"]==2
            # Filtering a published arc must not blank the next standalone path.
            player.mode.setCurrentIndex(player.mode.findData("record"))
            assert player.ref_mode and player.events[player.index].kind == "arc"
            view = player.view
            view.show_kind("rapid", False)
            view.show_kind("feed", False)
            player.history(True)
            assert view.visible_kinds == {"arc"} and view.history_only
            square = verify_input(base/"camotics/tests/tplTests/SquareTest/expect/stdout",
                                  "bdc846019d398f837cc8875c67d785d2631885a91aa5a297be94379df216bc58")
            opened(square)
            assert player.index == 0 and player.events[0].kind == "state"
            assert not player.ref_mode and player.mode.findData("record") == -1 and mill.record is None
            assert view.visible_kinds == {"feed", "rapid", "arc"} and not view.history_only
            assert len(view.plot.segments) == 8 and view.overlay is None
            start = actions.capture()
            for history in (True, False):
                player.history(history)
                view.show_kind("rapid", history)
                view.show_kind("feed", history)
                view.grab()
                assert not view._hits and "Layers hide all moves" in view.accessibleDescription()
                assert actions.capture() == start
            view.show_kind("feed", True)
            view.grab()
            assert view._hits and "Layers hide all moves" not in view.accessibleDescription()
            star = mill_material.SOURCES[mill_material.STAR]
            mill.show_editor()
            assert editor.open_path(verify_input(base/"camotics"/star.path,mill_material.STAR))
            mill.pitch.setCurrentIndex(mill.pitch.findData(500))
            mill.request()
            done()
            assert editor.filename.text() == square.name == "stdout"
            assert editor.session.original.digest == mill_material.STAR
            assert view.visible_kinds == {"rapid", "feed", "arc"} and not view.history_only
            player.seek(136)
            player.display.setCurrentIndex(2)
            assert player.view.surface and player.surface.cursor.volume>0
            save("stock")
            initial = actions.capture()
            meta = replace(initial, pitch=250)
            try:
                mill_replay.resume(meta)
            except ValueError:
                pass
            else:
                raise AssertionError("Stale stock sampling key accepted")
        else:
            restore("visit")
            assert player.index==23 and player.line==33 and "Visit 2" in player.info.link.text()
            before = editor.session
            view = player.view
            view.show_kind("rapid", False)
            player.history(True)
            original = actions.capture()
            content = files.encode(original)
            invalid = (content[:-1], content[:-40]+b"0"*40,
                       files.encode(replace(original,event=0)),
                       files.encode(replace(original,line=2)),
                       files.encode(replace(original,study_key="a"*64)),
                       files.encode(replace(original,working=linux(3).read_bytes())),
                       files.encode(replace(original,record=refs.record_bytes(linux(3),refs.LINUX[3].source))))
            accepted = mill.study
            for i,raw in enumerate(invalid):
                path = root/f"bad{i}.millreview"
                path.write_bytes(raw)
                assert actions.open_path(path)
                assert player.isVisible() and not player.isEnabled() and actions.keeping_page
                assert not actions.button.isVisible() and actions.cancel_open.isVisible()
                buttons = [button for _,button,_ in dialog.actions_here()]
                assert actions.cancel_open in buttons and actions.button not in buttons
                assert mill.review not in buttons and mill.program not in buttons
                mill.show_editor()  # A queued shortcut cannot switch pages during the replay.
                assert player.isVisible()
                done(success=False)
                assert before is editor.session and editor.session.working.data==original.working
                assert actions.capture() == original and mill.study is accepted
                assert view.visible_kinds == {"arc", "feed"} and view.history_only
                assert actions.cancel_open not in [button for _,button,_ in dialog.actions_here()]
            assert actions.open_path(root/"stock.millreview")
            assert actions.cancel_open.isEnabled()
            actions.cancel_open.click()
            QTest.qWait(60)
            assert before is editor.session and not mill.job and mill.study is accepted
            assert player.isVisible() and player.isEnabled() and actions.capture() == original
            assert "cancelled" in player.context.text() and not actions.keeping_page
            assert view.visible_kinds == {"arc", "feed"} and view.history_only
            restore("reference")
            assert player.ref_mode and player.events[player.index].record==44
            assert view.visible_kinds == {"arc", "feed"} and view.history_only
            restore("comment")
            assert player.line==3 and player.info.title.text()=="No event"
            restore("edit")
            assert player.line==18 and not editor.dirty() and editor.text_changed()
            assert not editor.open_path(root/"absent.ngc")
            assert not editor.dirty() and player.study
            mill.show_editor()
            editor._choose_line(2)
            span = editor.session.original.lines[1]
            editor.editor.setText(editor.session.original.data[span.start:span.end].decode())
            editor.apply_button.click()
            assert editor.dirty()
            mill.request()
            done()
            assert mill.study.alignment.complete and not mill.study.comparison
            assert view.visible_kinds == {"arc", "feed"} and view.history_only
            mill.show_editor()
            editor.undo_button.click()
            assert not editor.dirty()
            restore("stopped")
            assert player.problem and player.line==1
            assert view.visible_kinds == {"feed", "rapid", "arc"} and not view.history_only
            restore("unlinked")
            assert player.ref_mode and player.index==128
            player.mode.setCurrentIndex(0)
            assert player.index==-1 and player.line==1
            restore("arc")
            assert player.events[player.index].kind=="arc"
            restore("stock")
            assert player.display.currentData()=="depth" and player.index==136 and mill.study.pitch==500
            assert player.view.surface and player.surface.cursor.volume>0
            capture("mill-reopened")
            previous, surface = actions.capture(), player.surface
            initial = surface.cursor.volume
            # Ctrl+O from an accepted cut may show an ordinary document
            # picker. Cancel and read refusal must leave the player intact.
            player.view.setFocus()
            with patch.object(W.QFileDialog, "getOpenFileName", return_value=("", "")) as picker:
                QTest.keyClick(player.view, Qt.Key_O, Qt.ControlModifier)
                QTest.qWait(30)
                picker.assert_called_once()
            assert player.isVisible() and player.view.surface is surface
            assert actions.capture() == previous and not player.timer.isActive()
            with patch.object(W.QFileDialog, "getOpenFileName",
                              return_value=(str(root/"absent.ngc"), "")) as picker:
                mill._open()
                picker.assert_called_once()
            assert player.isVisible() and actions.capture() == previous
            assert editor.status.text() and player.context.text() == editor.status.text()
            assert player.view.surface is surface and surface.cursor.volume == initial
            assert actions.open_path(root/"bad0.millreview")
            done(success=False)
            assert player.surface is surface and surface.cursor.volume == initial
            assert player.view.surface is surface and actions.capture() == previous
            assert actions.open_path(root/"visit.millreview")
            mill.cancel()
            QTest.qWait(25)
            assert player.view.surface is surface and actions.capture() == previous
            mill.show_editor()
            mill.pitch.setCurrentIndex(mill.pitch.findData(250))
            mill.request()
            done()
            assert mill.study.removal and mill.study.pitch==250 and mill.study.material
            with patch.object(W.QMessageBox,"exec",return_value=W.QMessageBox.Cancel), \
                 patch.object(W.QFileDialog,"getSaveFileName",side_effect=AssertionError("cancel ignored")):
                actions.save_dialog()
            changed = root/"tampered.json"
            changed.write_bytes((root/"visit.json").read_bytes()+b" ")
            try:
                actions.verify_path(changed)
            except ValueError:
                pass
            else:
                raise AssertionError("Different receipt accepted")
    finally:
        mill.cancel()
        if not editor.dirty():
            dialog.reject()
        else:
            dialog.hide()
        dialog.deleteLater()
        win.close()
        W.QApplication.processEvents()
    print(f"{phase} {width} passed", flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("inputs",type=Path)
    parser.add_argument("--views",type=Path)
    parser.add_argument("--phase",choices=("write","read"))
    parser.add_argument("--root",type=Path)
    args = parser.parse_args()
    base = args.inputs.resolve()
    if args.views:
        assert not args.views.resolve().is_relative_to(ROOT)
        assert not args.views.resolve().is_relative_to(base)
        args.views.mkdir(parents=True, exist_ok=True, mode=0o700)
    if args.phase:
        assert args.root and args.root.resolve().is_relative_to(Path(tempfile.gettempdir()).resolve())
        app = W.QApplication([])
        for width in (1024,1440):
            folder = args.root/str(width)
            if args.phase=="write":
                folder.mkdir(mode=0o700)
            exercise(base, folder, args.phase, width, args.views)
        return
    with tempfile.TemporaryDirectory() as tmp:
        for phase in ("write","read"):
            command=[sys.executable,"-IB",str(Path(__file__).resolve()),str(base),
                     "--phase",phase,"--root",str(Path(tmp).resolve())]
            if args.views:
                command.extend(("--views",str(args.views.resolve())))
            subprocess.run(command,check=True,timeout=100)
    print("PASS eight saved studies and private receipts per size, cancellation and invalid reopens.")


if __name__=="__main__":
    main()

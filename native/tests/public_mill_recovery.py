"""Recover real working documents in a second process and reconcile explicit saves."""
import argparse
from hashlib import sha256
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
from qcam_core import mill_material, mill_project, mill_reference, mill_recovery
from qcam_native.qt_compat import Qt,QtWidgets as W
from qcam_native.review_window import ReviewWindow
from qcam_native.workspace import MainWindow
from qcam_native.recovery import DraftShelf


def wait(m):
    limit = time.monotonic()+20
    while m.job and time.monotonic()<limit:
        QTest.qWait(10)
    QTest.qWait(25)
    assert not m.job and m.study and m._current(m.study), m.editor.status.text()


def capture(views,dialog,label):
    QTest.qWait(50)
    assert dialog.width()<=1024 and dialog.height()<=720
    if views:
        assert dialog.grab().save(str(views/f"mill-draft-{label}-1024.png"))


def check_invalidation(dialog, original, alternate, views):
    m = dialog.mill
    e, p = m.editor, m.player
    fresh, stale = "Simulation unassessed", "Review invalidated"

    def status(text, *, ready=True):
        W.QApplication.processEvents()
        assert e.simulation.isVisible() and e.simulation.text() == text, e.simulation.text()
        assert e.simulation.width() >= e.simulation.fontMetrics().horizontalAdvance(text)
        assert e.simulation.accessibleDescription() == e.simulation.toolTip()
        if text.startswith(stale):
            assert "Review path" in e.simulation.accessibleDescription()
        assert m.run_button.isEnabled() == m.review.isEnabled() == ready
        assert any(button is m.review for _, button, _ in dialog.actions_here()) == ready
        assert m.study is p.study is p.view.plot is None
        assert p.index == -1 and not p.events and not p.track.events and not p.timer.isActive()

    def queued_reply():
        # Hold a real worker result at the delivery boundary. The UI remains
        # busy until cancellation or a queued dependency change takes effect.
        replies = []
        def hold(token, payload, issue):
            replies.append((token, payload, issue))
        m.finished.disconnect(m._receive)
        m.finished.connect(hold, Qt.ConnectionType.QueuedConnection)
        try:
            QTest.mouseClick(m.run_button, Qt.LeftButton)
            until = time.monotonic() + 15
            while not replies and time.monotonic() < until:
                W.QApplication.processEvents()
                time.sleep(.005)
        finally:
            m.finished.disconnect(hold)
            m.finished.connect(m._receive)
        reply, = replies
        assert reply[0] is m.job and reply[1][0] is not None and not reply[2]
        assert m.stop.isVisible() and not m.profile.isEnabled() and not e.isEnabled()
        status("Assessing…", ready=False)
        return reply

    def assess(*obsolete):
        QTest.mouseClick(m.run_button, Qt.LeftButton)
        wait(m)
        p.seek(23)
        assert (p.line, p.events[23].occurrence, p.events[23].leg) == (33, 2, 1)
        current, cursor = m.study, m.files.capture()
        for reply in obsolete:
            assert reply[0].is_set()
            m.finished.emit(*reply)
            W.QApplication.processEvents()
            assert m.study is current and p.study is current and m.files.capture() == cursor
            assert p.index == 23 and p.line == 33 and p.isVisible()
        QTest.mouseClick(m.program, Qt.LeftButton)
        assert e.session.selection == 33 and "events" in e.simulation.text()

    assert e.open_path(original)
    status(fresh)
    cancelled = queued_reply()
    QTest.mouseClick(m.stop, Qt.LeftButton)
    status(fresh)
    m.profile.setCurrentIndex(m.profile.findData("xy"))
    status(fresh)
    assess(cancelled)
    assert m.study.mode == "xy"
    m.profile.setCurrentIndex(m.profile.findData("explicit"))
    status(stale)
    if views:
        assert dialog.grab().save(str(views / f"mill-invalidated-{dialog.width()}.png"))
    pending_profile = queued_reply()
    # Simulate queued changes even though the controls lock during a run.
    m.profile.setCurrentIndex(m.profile.findData("xy"))
    m.profile.setCurrentIndex(m.profile.findData("explicit"))
    status(stale)
    assess(pending_profile)
    assert m.study.mode == "explicit"

    e._choose_line(2)
    before = e.editor.text()
    e.editor.setText(alternate.read_bytes().splitlines()[1].decode("ascii"))
    status(stale + " · Apply or revert", ready=False)
    QTest.keyClick(e.editor, Qt.Key_Return)
    status(stale)
    assert e.dirty() and e.session.original.data == original.read_bytes()
    pending_edit = queued_reply()
    e.editor.setText(before)
    e.revert_button.click()
    status(stale)
    assess(pending_edit)
    assert m.study.comparison.first_state.right.line == 2
    e.undo_button.click()
    status(stale)
    assert not e.dirty()

    replaced = queued_reply()
    assert e.open_path(alternate)
    status(fresh)
    assess(replaced)
    assert e.session.original.data == alternate.read_bytes() and not e.dirty()
    print("PASS fresh, invalidated and superseded Mill reviews", dialog.width(), flush=True)


def run(args):
    folder = args.home
    assert folder.is_absolute() and folder.is_relative_to(Path(tempfile.gettempdir()).resolve())
    app = W.QApplication([])
    shelf = DraftShelf(folder/"Drafts")
    win = MainWindow(reader_python=Path(os.environ["QCAM_READER_PYTHON"]),recovery=shelf.new())
    win.resize(1024,720)
    win.show()
    root = shelf.root/"Mill"
    assert shelf.contains(root)
    def new():
        nonlocal dialog
        if dialog:
            dialog.hide()
            dialog.deleteLater()
        dialog = ReviewWindow(win)
        dialog.show()
        QTest.qWait(30)
        m = dialog.mill
        return m, m.editor, m.files.drafts

    def linux(index):
        item = mill_reference.LINUX[index]
        path = args.inputs/"linuxcnc/tests/interp"/item.path
        assert sha256(path.read_bytes()).hexdigest()==item.source
        return path

    dialog = None
    if args.phase=="faults":
        for size in ((1024, 680), (1440, 900)):
            new()
            dialog.resize(*size)
            check_invalidation(dialog, linux(2), linux(3), args.views)

        def directory_failure(n):
            real=os.fsync
            count=0
            def fault(fd):
                nonlocal count
                if stat.S_ISDIR(os.fstat(fd).st_mode):
                    count+=1
                    if count==n:
                        raise OSError("private sync failure")
                return real(fd)
            return patch.object(mill_recovery.os,"fsync",fault)

        m,editor,d = new()
        assert editor.open_path(linux(2))
        m.request()
        wait(m)
        m.player.seek(23)
        assert d.protect()
        entry=d.entry
        saved=mill_project.decode(entry.data)
        assert saved.line==33 and saved.event==23 and saved.page=="working", "Wrong protected visit"
        m,editor,d = new()
        assert d.restore(entry.slot,entry.token)
        wait(m)
        assert m.player.isVisible() and m.player.index==23
        # Another session explicitly removed the same protected draft.
        mill_recovery.discard(root,entry)
        assert editor.dirty() and not d.retained()
        with patch.object(W.QMessageBox,"question",return_value=W.QMessageBox.Cancel) as asked:
            dialog.reject()
        assert dialog.isVisible() and asked.called
        # A user can retain a separate, fresh slot after a stale update.
        assert d.fork() and d.entry.slot!=entry.slot and d.retained()
        assert d.remove()

        m,editor,d = new()
        assert editor.open_path(linux(2))
        editor._choose_line(2)
        # Insert an invisible character to test the distinction between intake
        # and stricter assessment. No executable file is produced or opened.
        editor.editor.setText(editor.editor.text()+"\ufeff")
        editor.apply_button.click()
        assert editor.dirty() and d.protect()
        before,entry=editor.session.working.data,d.entry
        m,editor,d = new()
        assert d.restore(entry.slot,entry.token)
        until=time.monotonic()+15
        while m.job and time.monotonic()<until:
            QTest.qWait(10)
        assert editor.isVisible() and not m.job and not m.study and editor.session.working.data==before
        assert editor.session.selection==2 and d.retained() and d.remove()

        for after in (1,2,3):
            m,editor,d = new()
            assert editor.open_path(linux(2)) and d.protect()
            m.request()
            wait(m)
            target=folder/f"interrupted-{after}.millreview"
            with directory_failure(after):
                result=m.files.save_path(target,m.files.disclosure().pin)
            if after==3:
                assert target.exists() and not d.entry and not d.pending and not editor.dirty()
                assert editor.isEnabled() and "cleanup" in m.player.context.text().lower()
                assert d.available()==((),0)
            else:
                assert not result and not target.exists()
                assert d.entry==mill_recovery.recover(root,d.entry.slot)
                if after==2:
                    assert d.pending and not editor.isEnabled()
                    assert not d.check(target) and d.entry.status=="absent"
                else:
                    assert not d.pending and not d.retained()
                assert editor.isEnabled() and d.remove()
        print("PASS selected visit, deleted sibling notice, editor-only restore and three directory sync faults.")
        return
    if args.phase=="write":
        m,editor,d = new()
        assert d.root==root and d.available()==((),0) and not root.exists()
        assert editor.open_path(linux(2))
        with patch.object(d,"_agree",return_value=False):
            d.protect_dialog()
        assert not root.exists()
        assert d.protect()
        initial = d.entry
        editor._choose_line(2)
        editor.editor.setText(linux(3).read_bytes().splitlines()[1].decode())
        assert editor._pending() and d.entry == initial
        editor.apply_button.click()
        assert d.entry!=initial and d.retained()
        current = mill_project.decode(d.entry.data)
        assert current.page=="editor" and current.line==2
        assert current.working==editor.session.working.data and current.record
        with patch.object(mill_recovery.os,"fsync",side_effect=OSError("private-test")):
            editor.undo_button.click()
        assert not d.retained() and d.issue and d.entry.data==mill_project.encode(current)
        editor.redo_button.click()
        assert d.retained() and not d.issue and editor.dirty()
        with patch.object(W.QMessageBox,"question",side_effect=AssertionError("protected close")):
            dialog.reject()
        assert not dialog.isVisible()
        for case in ("absent","exact","conflict","uncertain"):
            m,editor,d = new()
            assert editor.open_path(linux(2)) and d.protect()
            m.request()
            wait(m)
            m.player.seek(23)
            path = folder/(case+".millreview")
            doc = m.files.capture()
            d.queue(doc,path)
            assert d.pending and not editor.isEnabled() and not m.profile.isEnabled()
            if case=="exact":
                mill_project.publish(path,doc,approved_pin=mill_project.preflight(doc).pin)
            elif case=="conflict":
                path.write_bytes(mill_project.encode(current))
            elif case=="uncertain":
                path.symlink_to(folder/"absent.millreview")
        m,editor,d = new()
        star = mill_material.SOURCES[mill_material.STAR]
        assert editor.open_path(args.inputs/"camotics"/star.path)
        assert d.protect()
        m.pitch.setCurrentIndex(m.pitch.findData(500))
        project = mill_project.decode(d.entry.data)
        assert project.pitch==500 and project.material
        assert len(d.available()[0])==6
        print("Applied edits, sampling, queued and interrupted saves retained",flush=True)
        # A disposable child terminates here without running window close handlers.
        os._exit(75)
    m,editor,d = new()
    slots,unavailable=d.available()
    assert len(slots)==6 and not unavailable
    saved = [mill_recovery.recover(root,s) for s in slots]
    def label(item):
        if item.destination:
            return item.destination.stem
        return "stock" if mill_project.decode(item.data).material else "edit"
    by_case={label(item):item for item in saved}
    published=(folder/"exact.millreview").read_bytes()
    conflict=(folder/"conflict.millreview").read_bytes()
    for case in ("exact","absent","conflict","uncertain","edit","stock"):
        m,editor,d = new()
        entry=by_case[case]
        with patch.object(mill_recovery,"_probe",side_effect=AssertionError("unrequested destination read")), \
             patch.object(mill_project,"load",side_effect=AssertionError("external dependency read")):
            assert d.restore(entry.slot, entry.token)
            wait(m)
        assert d.retained() and not editor.source_path
        if case=="edit":
            assert editor.isVisible() and editor.session.selection==2 and editor.dirty()
            assert m.study.comparison.first_motion.index==5
            capture(args.views,dialog,"recovered")
            m.request()
            wait(m)
            dest=folder/"retained.millreview"
            assert not m.files.save_path(dest,"f"*64)
            assert not d.pending
            assert m.files.save_path(dest,m.files.disclosure().pin)
            assert d.entry is None and not editor.dirty()
        elif case=="stock":
            assert m.study.material and m.study.removal and m.study.pitch==500
            assert editor.isVisible() and d.remove() and editor.dirty()
        else:
            assert d.pending and not editor.isEnabled() and m.player.index==23
            assert not d.check(folder/"other.millreview") and d.pending
            with patch.object(d,"_agree",return_value=False):
                d.check_dialog()
            assert d.pending and d.entry==entry
            if case=="exact":
                capture(args.views,dialog,"pending")
            assert d.check(entry.destination)==(case=="exact")
            if case=="exact":
                assert d.entry is None and not editor.dirty() and editor.isEnabled()
            elif case=="uncertain":
                assert d.pending and d.entry==entry and not editor.isEnabled()
                assert d.remove() and editor.isEnabled()
            else:
                assert d.entry.status==case and not d.pending and editor.isEnabled() and d.retained()
                assert not d.issue and m.files.button.text()=="Local draft"
                assert d.remove()
        assert (folder/"exact.millreview").read_bytes()==published
        assert (folder/"conflict.millreview").read_bytes()==conflict
        assert not (folder/"absent.millreview").exists()
    assert d.available()==((),0)
    dialog.hide()
    dialog.deleteLater()
    win.hide()
    app.processEvents()
    print("PASS six independent slots, explicit checks, local restore, pending locks and exact retirement.")


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("inputs",type=Path)
    parser.add_argument("--views",type=Path)
    parser.add_argument("--phase",choices=("write","read","faults"))
    parser.add_argument("--home",type=Path)
    args=parser.parse_args()
    if args.views:
        assert not args.views.resolve().is_relative_to(ROOT)
        assert not args.views.resolve().is_relative_to(args.inputs.resolve())
        args.views.mkdir(parents=True,mode=0o700,exist_ok=True)
    if args.phase:
        run(args)
        return
    with tempfile.TemporaryDirectory() as tmp:
        for phase in ("write","read","faults"):
            cmd=[sys.executable,"-IB",str(Path(__file__).resolve()),str(args.inputs.resolve()),
                 "--phase",phase,"--home",str(Path(tmp).resolve())]
            if args.views:
                cmd.extend(("--views",str(args.views.resolve())))
            assert subprocess.run(cmd,timeout=90).returncode==(75 if phase=="write" else 0)


if __name__=="__main__":
    main()

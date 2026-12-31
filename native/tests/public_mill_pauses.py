"""Syntax cues, source breakpoints and evidence-preserving replay filters."""
import argparse
import os
from pathlib import Path
import runpy
import sys
import tempfile
import json
import time
from hashlib import sha256

ROOT = Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT / "launch.py"))["verify"]()
sys.path.insert(0,str(ROOT))
from PySide6.QtTest import QTest
from qcam_core import mill_material, mill_stops, mill_reference
from qcam_native.mill_pauses import PauseDialog
from qcam_native.navigation import CommandDialog
from qcam_native.qt_compat import Qt,QtCore as C,QtGui as G,QtWidgets as W
from qcam_native.review_window import ReviewWindow
from qcam_native.workspace import MainWindow


def exercise(win,base,width,height,views,*,font_probe=None):
    win.resize(width,height)
    win.show()
    dialog=ReviewWindow(win)
    dialog.setModal(True)
    dialog.resize(width,height)
    dialog.show()
    QTest.qWait(60)
    m=dialog.mill
    e,p=dialog.panel,m.player
    nav=p.stops

    def capture(name,widget=dialog):
        QTest.qWait(55)
        print(name,widget.width(),widget.height(),flush=True)
        assert widget.width()<=width and widget.height()<=height
        if views:
            output=views/f"review-{name}-{width}.png"
            assert widget.grab().save(str(output))
            output.chmod(0o600)

    def open_review(path,digest,assume):
        m.show_editor()
        assert e.open_path(path) and e.session.original.digest==digest
        if assume:
            m.profile.setCurrentIndex(m.profile.findData(assume))
            assert m.profile.currentData()==assume
        m.request()
        deadline=time.monotonic()+15
        while m.job and time.monotonic()<deadline:
            QTest.qWait(25)
        QTest.qWait(60)
        assert p.isVisible() and m._current(p.study) and not p.timer.isActive(),e.status.text()

    def assess(i,*,assume=None):
        entry=mill_reference.LINUX[i]
        open_review(base/"linuxcnc/tests/interp"/entry.path,entry.source,assume)

    def advance():
        p.pace.setCurrentIndex(4)
        p.play()
        deadline=time.monotonic()+2
        while p.timer.isActive() and time.monotonic()<deadline:
            QTest.qWait(12)
        assert not p.timer.isActive()

    def tab_to(target):
        assert target.isVisible() and target.isEnabled(),target.accessibleName()
        for _ in range(80):
            focus=W.QApplication.focusWidget()
            assert focus and focus.window() is dialog, (
                focus, W.QApplication.activeWindow(), W.QApplication.activeModalWidget())
            if focus is target:
                return
            QTest.keyClick(focus,Qt.Key_Tab)
        raise AssertionError("Tab never reached "+target.accessibleName())

    def tab_to_track():
        assert p.track.accessibleName()=="Event position"
        tab_to(p.track)

    def press(button,code=Qt.Key_Space):
        tab_to(button)
        QTest.keyClick(button,code)
        QTest.qWait(45)
        assert p.view.hasFocus() and not p.timer.isActive(),button.accessibleName()

    def key(code,modifier=Qt.NoModifier):
        assert p.track.hasFocus()
        QTest.keyClick(p.track,code,modifier)

    def command_search(query,button,*,activate=False):
        # No activation or focus repair in the test after the modal closes.
        before=p.study,p.index,p.line
        checked,errors=[],[]

        def inspect():
            popup=W.QApplication.activeModalWidget()
            try:
                assert isinstance(popup,CommandDialog)
                if not popup.query.hasFocus():
                    QTest.qWait(50)
                assert popup.query.hasFocus()
                assert not p.timer.isActive()
                QTest.keyClicks(popup.query,query)
                hits=[popup.entries[popup.results.item(i).data(Qt.UserRole)][1]
                      for i in range(popup.results.count())]
                assert hits==([button] if button else []),(query,hits)
                QTest.keyClick(popup.query,Qt.Key_Return if activate else Qt.Key_Escape)
                assert not popup.isVisible()
                checked.append(True)
            except Exception as exc:
                errors.append(exc)
            finally:
                if isinstance(popup,CommandDialog) and popup.isVisible():
                    popup.reject()

        timer=C.QTimer(dialog)
        timer.setSingleShot(True)
        timer.timeout.connect(inspect)
        timer.start(70)
        try:
            key(Qt.Key_K,Qt.ControlModifier)
            QTest.qWait(80)
            if errors:
                raise errors[0]
            assert checked and dialog.isVisible() and (p.view if activate else p.track).hasFocus()
            assert not p.timer.isActive() and p.study is before[0] and (p.index,p.line)==before[1:]
        finally:
            timer.stop()
            timer.deleteLater()

    def readable():
        for w in (p.track,p.play_button,p.position,p.scope,nav.options,p.issue,p.last_valid):
            if w in (p.issue,p.last_valid) and not p.problem:
                continue
            rect=C.QRect(w.mapTo(dialog,C.QPoint()),w.size())
            assert w.isVisible() and dialog.rect().contains(rect), (w.accessibleName(),rect)
            assert w.visibleRegion().boundingRect()==w.rect(), (w.accessibleName(),rect)
        assert p.position.fontMetrics().horizontalAdvance(p.position.text())<=p.position.contentsRect().width()
        assert nav.options.fontMetrics().horizontalAdvance(nav.options.text())+20<=nav.options.width()
        assert p.position.text() in p.track.accessibleDescription()
        assert f"L{p.line}" in p.scope.visible_text() and f"L{p.line}" in p.track.accessibleDescription()
        assert p.track.hasFocus() and p.track.value()==p.index and p.lines.currentIndex().row()==p.line-1
        if p.left_side.isVisible():
            assert p.lines.viewport().rect().contains(p.lines.visualRect(p.lines.currentIndex()).center())

    def panes(source,inspector):
        assert p.left_side.isVisible()==p.left_button.isChecked()==source
        assert p.info.isVisible()==p.side_button.isChecked()==inspector
        single=dialog.width()<1190 and source!=inspector
        assert p.pane_tabs.isVisible()==single
        available=p.event_tab if source else p.source_tab
        switches=[(title,b,area) for title,b,area in dialog.actions_here()
                  if b in (p.event_tab,p.source_tab)]
        expected=[(available.accessibleName(),available,"Path")] if single and available.isEnabled() else []
        assert switches==expected,(dialog.width(),switches)
        if single:
            assert p.event_tab.isChecked()==inspector and p.source_tab.isChecked()==source
            for button in (p.event_tab,p.source_tab):
                assert button.isVisible() and min(button.width(),button.height())>=32
                assert button.visibleRegion().boundingRect()==button.rect()
                assert button.fontMetrics().horizontalAdvance(button.text())+20<=button.width()
        if not source and not inspector:
            assert p.view.width()==p.width(),(p.view.width(),p.width())

    def change_size(wide):
        size=C.QSize(1440,900) if wide else C.QSize(1024,680)
        dialog.resize(size)
        QTest.qWait(55)
        assert dialog.size()==size and p.track.hasFocus()

    def path_panels():
        compact=width==1024
        panes(not compact,True)
        if compact:
            command_search("switch to event",None)
            p.source_tab.setEnabled(False)
            try:
                panes(False,True)
                command_search("switch to source",None)
            finally:
                p.source_tab.setEnabled(True)
            command_search("switch to source",p.source_tab,activate=True)
            panes(True,False)
            tab_to_track()
            command_search("switch to event",p.event_tab,activate=True)
            panes(False,True)
            press(p.source_tab,Qt.Key_Return)
        else:
            command_search("switch to source",None)
            press(p.side_button)
        panes(True,False)
        tab_to_track()
        readable()
        capture("keys-source")
        change_size(compact)
        panes(compact,True)
        change_size(not compact)
        panes(True,False)
        readable()
        press(p.side_button)
        panes(True,True)
        press(p.left_button)
        panes(False,True)
        press(p.side_button)
        panes(False,False)
        tab_to_track()
        command_search("switch to event",None)
        assert (p.index,p.line,p.view.index)==(25,33,25)
        capture("keys-plot")
        press(p.left_button)
        press(p.event_tab if compact else p.side_button)
        panes(not compact,True)
        tab_to_track()
        assert (p.index,p.line,p.view.index)==(25,33,25)
        assert "Visit 2" in p.info.link.text() and "Leg 3" in p.info.link.text()
        readable()

    def stock_panels():
        paired=mill_material.SOURCES[mill_material.STAR]
        open_review(base/"camotics"/paired.path,mill_material.STAR,"tplang")
        assert p.study.removal and sha256(p.study.material).hexdigest()==paired.metadata
        p.seek(70)
        if p.display.currentData()!="path":
            press(p.display.buttons["path"])
        for button in (p.left_button,p.side_button):
            if not button.isChecked():
                press(button)
        panes(True,True)
        press(p.display.buttons["stock"])
        panes(False,True)
        press(p.side_button)
        panes(False,False)
        tab_to_track()
        change_size(width==1024)
        panes(False,True)
        change_size(width==1440)
        panes(False,False)
        press(p.display.buttons["path"])
        panes(True,True)
        press(p.display.buttons["stock"])
        panes(False,False)
        assert p.view.surface.result is p.study.removal and p.view.surface.cursor.index==70
        assert (p.index,p.line,p.view.index)==(70,71,70)
        tab_to_track()
        capture("keys-stock")

    def timeline():
        tab_to_track()
        key(Qt.Key_Home)
        assert p.index==0
        key(Qt.Key_PageUp)
        assert p.index==p.track.pageStep()
        key(Qt.Key_PageDown)
        assert p.index==0
        key(Qt.Key_End)
        assert p.index==len(p.events)-1
        p.seek(21)
        assert p.line==33 and p.events[p.index].occurrence==1
        prior=p.pace.currentIndex()
        p.pace.setCurrentIndex(p.pace.findData(1))
        key(Qt.Key_Space,Qt.ShiftModifier)
        assert not p.timer.isActive()
        key(Qt.Key_Space)
        assert p.timer.isActive()
        repeat=G.QKeyEvent(C.QEvent.KeyPress,Qt.Key_Space,Qt.NoModifier," ",True,1)
        W.QApplication.sendEvent(p.track,repeat)
        assert repeat.isAccepted() and p.timer.isActive()
        key(Qt.Key_Space)
        assert not p.timer.isActive() and p.index==21
        p.pace.setCurrentIndex(p.pace.findData(20))
        key(Qt.Key_Space)
        assert p.timer.isActive()
        deadline=time.monotonic()+2
        while p.timer.isActive() and time.monotonic()<deadline:
            QTest.qWait(12)
        assert not p.timer.isActive() and p.index==23 and "Breakpoint" in p.scope.text()
        key(Qt.Key_Right)
        key(Qt.Key_Right)
        p.pace.setCurrentIndex(p.pace.findData(1))
        key(Qt.Key_Space)
        assert p.timer.isActive()
        command_search("path metrics",p.path_metrics)
        p.pace.setCurrentIndex(prior)
        study,plot,playback=p.study,p.view.plot,nav.playback
        for target in ((1024,680),(1080,680),(1190,780),(1279,800),(1280,800),(1440,900),(1024,680),(width,height)):
            dialog.resize(*target)
            QTest.qWait(45)
            assert dialog.size()==C.QSize(*target)
            assert p.study is study and p.view.plot is plot and nav.playback is playback
            assert not p.timer.isActive() and (p.index,p.line,p.view.index)==(25,33,25)
            assert (p.events[25].occurrence,p.events[25].leg)==(2,3)
            assert "Visit 2" in p.info.link.text() and "Leg 3" in p.info.link.text()
            assert p.position.text()=="Event 26 / 44"
            readable()
        capture("keys-visit-2")
        path_panels()
        key(Qt.Key_Left)
        key(Qt.Key_Left)
        assert p.index==23 and "Breakpoint" in p.scope.text()

    def timeline_blocker(name,last,index):
        # The final event and the blocked line share the same slider value.
        tab_to_track()
        assert p.line==p.problem.line==last+1 and p.index==p.track.maximum()==index
        key(Qt.Key_Left)
        assert p.line==last and p.index==index
        key(Qt.Key_Right)
        key(Qt.Key_Right)
        assert p.line==last+1 and p.index==index and p.info.title.text()=="Stopped"
        command_search("last frame",p.last_valid)
        key(Qt.Key_Left)
        assert p.line==last and p.index==index
        key(Qt.Key_Space)
        assert not p.timer.isActive() and p.line==last+1 and p.index==index
        QTest.qWait(45)
        assert dialog.size()==C.QSize(width,height)
        assert f"Assessed through L{last}" in p.scope.visible_text()
        readable()
        capture(name)

    def measure_text():
        # Exercise the existing window stylesheet with a new application font.
        # Record the actual source delegate font and the inspector's local styles.
        target,failures=font_probe
        assess(2)
        for button in (p.left_button,p.side_button):
            if not button.isChecked():
                QTest.mouseClick(button,Qt.LeftButton)
        QTest.qWait(45)
        assert p.left_side.isVisible() and p.info.isVisible()
        p.seek(25)
        tab_to_track()
        QTest.qWait(55)
        fonts={"event":p.position.font(),"status":p.scope.font(),"play":p.play_button.font(),
               "source":p.lines.records.fixed,"coordinates":p.info.axes[0].font(),
               "comparison":p.info.scope.font()}
        sizes={name:G.QFontInfo(font).pixelSize() for name,font in fonts.items()}
        print("Font pixels",width,"application height",G.QFontMetrics(W.QApplication.font()).height(),
              sizes,"source row height",p.lines.visualRect(p.lines.currentIndex()).height(),flush=True)
        for state in ("visit-2","blocker"):
            if state=="blocker":
                assess(12,assume="explicit")
                tab_to_track()
            QTest.qWait(55)
            name=f"font-{target}-{state}-{width}"
            print(name,"actual",dialog.width(),dialog.height(),"line",p.line,
                  "status",p.scope.visible_text(),flush=True)
            if views:
                output=views/f"review-{name}.png"
                assert dialog.grab().save(str(output))
                output.chmod(0o600)
            try:
                assert dialog.size()==C.QSize(width,height),dialog.size()
                readable()
                for field in p.info.axes:
                    assert field.fontMetrics().horizontalAdvance(field.text()) <= field.contentsRect().width()
                if state=="blocker":
                    assert p.line==3 and "Assessed through L2" in p.scope.visible_text()
                else:
                    assert (p.index,p.line,p.view.index)==(25,33,25)
                    assert "Visit 2" in p.info.link.text() and "Leg 3" in p.info.link.text()
                    assert p.lines.visualRect(p.lines.currentIndex()).height()>=G.QFontMetrics(fonts["source"]).height()
            except AssertionError as exc:
                failures.append((name,"size, visibility or selection",str(exc)))
        return sizes

    try:
        if font_probe:
            return measure_text()
        cameo=base/"camotics/examples/cameo/cameo.nc"
        assert sha256(cameo.read_bytes()).hexdigest()=="67e040d02d725d8f8d40f230046c92d66ec504f5171a10d1671cd2d332d6e7be"
        start=time.monotonic()
        assert e.open_path(cameo)
        assert e.original.blockCount()==35288
        for number in (17644,35288,1,17644):
            e._choose_line(number)
            QTest.qWait(40)
            assert e.original.textCursor().blockNumber()==number-1
            for view in (e.original,e.working):
                assert number in view.syntax.formatted and len(view.syntax.formatted)<145
                block=view.document().findBlockByNumber(number-1)
                spans=view.syntax.annotation(number).spans
                if any(s.kind=="word" for s in spans):
                    assert len(block.layout().formats())>0
                assert all(r.start+r.length<=block.length()-1 for r in block.layout().formats())
        print("35,288 rows and four UI seeks including waits",round(time.monotonic()-start,3),"s",flush=True)
        capture("long")
        assert e.session.original.data==cameo.read_bytes()
        assess(2)
        p.seek(19)
        active=nav.playback
        p.view.setFocus()
        QTest.keyClick(p.view,Qt.Key_F9)
        assert active is nav.playback and 33 in p.lines.records.breakpoints
        assert active.at(19).reasons==active.at(23).reasons==("breakpoint",)
        assert 19 in p.track.pauses and 23 in p.track.pauses
        assert "breakpoint" in p.lines.records.index(32,0).data(Qt.AccessibleTextRole)
        p.seek(18)
        advance()
        assert p.index==19 and p.events[19].leg==1 and p.events[19].occurrence==1
        advance()
        assert p.index==23 and p.events[23].occurrence==2
        p.view.setFocus()
        QTest.keyClick(p.view,Qt.Key_F8,Qt.ShiftModifier)
        assert p.index==19
        nav.next.click()
        assert p.index==23 and "Breakpoint" in p.scope.text()
        timeline()
        capture("repeat")
        before=m.files.disclosure(receipt=True)
        results=[]
        def inspect_settings():
            settings=W.QApplication.activeModalWidget()
            try:
                assert isinstance(settings,PauseDialog) and settings.choice is nav.choice
                assert settings.selectors["unknown_start"].isChecked()
                settings.selectors["unknown_start"].click()
                settings.selectors["retract"].click()
                settings.at_line.setValue(3)
                settings.marker.click()
                assert active.unavailable==(3,) and "L3" in settings.marked.text()
                settings.tabs.setCurrentIndex(1)
                assert settings.listing.rowCount()==1 and active.issues[0].index==5 and not active.at(5).reasons
                capture("issues",settings)
                settings.tabs.setCurrentIndex(0)
                capture("breaks",settings)
                settings.done_button.click()
                results.append(True)
            except Exception as exc:
                results.append(exc)
                if isinstance(settings,PauseDialog):
                    settings.reject()

        # Open the modal through the actual Stops control, including the
        # production focus return and playback refresh after Done.
        C.QTimer.singleShot(75,inspect_settings)
        QTest.mouseClick(nav.options,Qt.LeftButton)
        QTest.qWait(50)
        assert results
        if isinstance(results[0],Exception):
            raise results[0]
        assert W.QApplication.activeModalWidget() is dialog and dialog.isActiveWindow()
        assert m.files.disclosure(receipt=True).pin==before.pin
        with tempfile.TemporaryDirectory() as tmp:
            dest=Path(tmp).resolve()/"review.json"
            assert m.files.save_path(dest,before.pin,receipt=True),e.status.text()
            receipt=json.loads(dest.read_bytes())
            assert receipt["working"]["warnings"]["code_line_event"]==[["unknown_start",10,6]]
            assert m.files.verify_path(dest)
        p.mode.setCurrentIndex(p.mode.findData("record"))
        assert nav.choice is None and not nav.mark.isVisible() and not p.track.pauses
        QTest.qWait(45)
        panes(width==1440,True)
        assert (p.source_tab.text(),p.event_tab.text())==("Records","Motion")
        p.mode.setCurrentIndex(0)
        assert nav.playback is active and nav.mark.isChecked()
        if not p.left_side.isVisible():
            QTest.mouseClick(p.left_button,Qt.LeftButton)
            QTest.qWait(45)
        assert p.left_side.isVisible()
        number=p.lines.records.index(32,0)
        y=p.lines.visualRect(number).center().y()
        QTest.mouseClick(p.lines.viewport(),Qt.LeftButton,pos=C.QPoint(7,y))
        assert 33 not in p.lines.records.breakpoints
        p.edit_button.click()
        e._choose_line(33)
        assert e.working.cues.text()=="7 words"
        e.editor.setText(e.editor.text()+" ")
        assert not m.study and not p.study and nav.playback is None
        try:
            active.opening()
        except mill_stops.PlaybackExpired:
            pass
        else:
            raise AssertionError("Playback survived an edit")
        e.revert_button.click()
        assess(12,assume="explicit")
        assert p.problem and p.line==3 and p.index==1 and p.last_valid.isVisible()
        assert nav.playback.coverage.unknown==(3,5)
        timeline_blocker("keys-blocker",2,1)
        p.last_valid.click()
        assert p.line==2 and p.index==1
        nav.next.click()
        assert p.line==3 and p.index==1 and p.info.title.text()=="Stopped"
        p.last_valid.click()
        p.play_button.click()
        assert p.line==3 and p.index==1 and not p.timer.isActive()
        assert p.prev.isEnabled() and not p.next.isEnabled()
        p.prev.click()
        assert p.line==2 and p.index==1 and p.next.isEnabled()
        p.next.click()
        assert p.line==3 and p.index==1 and p.info.title.text()=="Stopped"
        QTest.keyClick(p.view,Qt.Key_Right)
        assert p.line==3 and p.index==1
        QTest.keyClick(p.view,Qt.Key_Left)
        assert p.line==2 and p.index==1
        QTest.keyClick(p.view,Qt.Key_Right)
        assert p.line==3 and p.index==1
        p.view.repaint()
        assert "Stopped at L3" in p.view.accessibleDescription()
        assert "Assessed through L2" in p.view.accessibleDescription()
        assert p.problem.reason in p.view.accessibleDescription()
        capture("blocker")
        m.program.click()
        assert "Stopped at L3" in e.simulation.text() and "2 events" in e.simulation.text()
        assess(next(i for i,entry in enumerate(mill_reference.LINUX) if entry.name=="Door latch cam"))
        assert p.problem and p.problem.line==1 and not p.events
        assert p.issue.isVisible() and not p.last_valid.isVisible()
        assert not p.track.isEnabled() and not p.play_button.isEnabled()
        m.program.click()
        assert "Stopped at L1" in e.simulation.text() and "No assessed events" in e.simulation.text()
        capture("empty-path")
        open_review(base/"camotics/examples/vcarve/vcarve.ngc",mill_material.VCARVE,"explicit")
        assert len(p.events)==1 and p.events[0].line==5 and p.study.removal is None
        timeline_blocker("keys-one-event",5,0)
        assess(12,assume="xy")
        assert [i.index for i in nav.playback.issues]==[2,3]
        p.seek(1)
        advance()
        assert p.index==2
        advance()
        assert p.index==3
        p.edit_button.click()
        e._choose_line(4)
        assert "unresolved" in e.working.cues.text()
        assert e.working.syntax.annotation(4).spans[-1].kind=="unresolved"
        capture("expression")
        stock_panels()
        print("PASS timeline and panels",width,flush=True)
        print("PASS",width,"lexical formatting, pointer and keyboard, repeated pauses, blocker, receipt and expiry")
    finally:
        p.pause()
        dialog.hide()
        dialog.deleteLater()
        QTest.qWait(50)


def font_proof(app,base,views):
    original=app.font()
    results,failures={},[]
    try:
        for target in (15,18):
            options=[]
            for px in range(9,24):
                candidate=G.QFont(original)
                candidate.setPixelSize(px)
                options.append((abs(G.QFontMetrics(candidate).height()-target),candidate))
            app.setFont(min(options,key=lambda pair:pair[0])[1])
            win=MainWindow(reader_python=Path(os.environ["QCAM_READER_PYTHON"]))
            win.mill_library=base
            try:
                for width,height in ((1024,680),(1440,900)):
                    results[target,width]=exercise(win,base,width,height,views,font_probe=(target,failures))
            finally:
                win.hide()
                win.deleteLater()
                C.QCoreApplication.sendPostedEvents(None,C.QEvent.DeferredDelete)
    finally:
        app.setFont(original)
    for width in (1024,1440):
        for field,normal in results[15,width].items():
            larger=results[18,width][field]
            if larger<=normal:
                failures.append((width,field,"did not enlarge",normal,larger))
    assert not failures,failures
    print("PASS enlarged timeline and source at both sizes",flush=True)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("inputs",type=Path)
    parser.add_argument("--views",type=Path)
    parser.add_argument("--font-proof",action="store_true")
    args=parser.parse_args()
    base=args.inputs.resolve()
    if args.views:
        assert not args.views.resolve().is_relative_to(ROOT) and not args.views.resolve().is_relative_to(base)
        args.views.mkdir(mode=0o700,parents=True,exist_ok=True)
    app=W.QApplication([])
    font_proof(app,base,args.views)
    if args.font_proof:
        return
    win=MainWindow(reader_python=Path(os.environ["QCAM_READER_PYTHON"]))
    win.mill_library=base
    for width,height in ((1024,680),(1440,900)):
        exercise(win,base,width,height,args.views)
    win.hide()
    app.processEvents()


if __name__=="__main__":
    main()

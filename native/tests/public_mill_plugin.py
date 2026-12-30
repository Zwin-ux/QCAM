"""Check the Mill Code flow and its local review grant on pinned public input."""
import argparse
import errno
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import runpy
import socket
import stat
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT / "launch.py"))["verify"]()
sys.path.insert(0, str(ROOT))

from PySide6.QtTest import QTest
from qcam_native import terminal
from qcam_native.code_panel import CodeDialog
from qcam_native.navigation import CommandDialog
from qcam_native.qt_compat import Qt, QtCore as C, QtGui as G, QtWidgets as W
from qcam_native.review_window import ReviewWindow
from qcam_native.workspace import MainWindow


def pinned(path, digest):
    data = path.read_bytes()
    assert sha256(data).hexdigest() == digest, path.name
    return data


def public_program(folder):
    interp = folder / "linuxcnc/tests/interp"
    path = interp / "g81/g17/g98/g17-g98-g81.ngc"
    raw = pinned(path, "d17f3733f49379b4273924c9186876b0ed444109e911cfa6461e4c785da64f20")
    canonical = pinned(path.with_name("expected"),
                       "d5817727fc68f385b1645d62dea4b5e03fa56b44ea1ccb09a96302e6e061a0b6")
    donor = pinned(interp / "crazy-paths/test.ngc",
                   "995da5381bcffdae4b18597a2c0dcd53ca6e8e1187e2f9533b9b5732248f5d6d")
    motions = re.findall(rb"N\.{5} (?:STRAIGHT_TRAVERSE|STRAIGHT_FEED|ARC_FEED)\(", canonical)
    rows = raw.splitlines(keepends=True)
    assert len(rows) == 44 and len(motions) == 38 and b"PROGRAM_END()" in canonical
    assert rows[17].strip() == b"g81 x1 y1 z-1 r1" and rows[-1].strip() == b"m2"
    replacement = donor.splitlines()[4]
    assert replacement == b"G41.1 D#1"
    # Five modal/feed blocks and the end marker supplement the 38 motions.
    # The edit blocks the first cycle, after those five blocks and one rapid.
    # The first rapid has an unknown start in both copies.
    original = dict(lines=len(rows), last_line=44, events=len(motions) + 6,
                    motions=len(motions), ended=True, blocker=None, warnings=1, unassessed_lines=0)
    working = dict(lines=len(rows), last_line=17, events=6, motions=1, ended=False,
                   blocker=dict(line=18, code="unsupported"), warnings=1, unassessed_lines=27)
    ending = rows[17][len(rows[17].rstrip(b"\r\n")):]
    rows[17] = replacement + ending
    return path, raw, replacement.decode("ascii"), b"".join(rows), original, working


def wait(predicate, message):
    deadline = monotonic() + 15
    while not predicate() and monotonic() < deadline:
        W.QApplication.processEvents()
        sleep(.01)
    assert predicate(), message


def visible(widget):
    assert widget.isVisible(), widget
    assert widget.visibleRegion().contains(widget.rect().center()), widget


def click(button):
    visible(button)
    assert button.isEnabled(), button.accessibleName()
    QTest.mouseClick(button, Qt.LeftButton)


def focus(widget):
    # The offscreen platform may leave the previous modal marked active.
    widget.window().activateWindow()
    widget.setFocus()
    wait(widget.hasFocus, "Offscreen keyboard focus did not reach the control")


def watch_dialog(dialog_type, inspect):
    """Schedule an assertion inside a real modal event loop, including nested dialogs."""
    seen, errors = [], []

    def check():
        dialog = W.QApplication.activeModalWidget()
        seen.append(type(dialog).__name__)
        if not isinstance(dialog, dialog_type):
            return
        try:
            wait(dialog.isActiveWindow, f"Inactive {dialog_type.__name__}")
            inspect(dialog)
        except Exception as error:
            errors.append(error)
        finally:
            if dialog.isVisible():
                dialog.reject()

    def finish():
        if errors:
            raise errors[0]
        assert seen == [dialog_type.__name__], seen

    C.QTimer.singleShot(80, check)
    return finish


def search(owner, queries, *, select=False, next_code=None):
    follow = []

    def inspect(dialog):
        assert dialog.query.hasFocus()
        for query, control in queries:
            dialog.query.clear()
            QTest.keyClicks(dialog.query, query)
            matches = [dialog.results.item(i) for i in range(dialog.results.count())]
            if control is None:
                assert not matches, (query, [row.text() for row in matches])
            else:
                assert len(matches) == 1, (query, [row.text() for row in matches])
                assert dialog.entries[matches[0].data(Qt.UserRole)][1] is control, query
        if next_code:
            follow.append(watch_dialog(CodeDialog, next_code))
        QTest.keyClick(dialog.query, Qt.Key_Return if select else Qt.Key_Escape)

    focus(owner.commands)
    finish = watch_dialog(CommandDialog, inspect)
    QTest.keyClick(owner.commands, Qt.Key_K, Qt.ControlModifier)
    finish()
    for check in follow:
        check()
    assert owner.isVisible()


def share_tab(dialog):
    assert dialog.tabs.tabText(dialog.tabs.currentIndex()) == "Terminal"
    assert dialog.tabs.hasFocus()
    QTest.keyClick(dialog.tabs, Qt.Key_Right)
    assert dialog.tabs.tabText(dialog.tabs.currentIndex()) == "Share review"


def unavailable(dialog):
    share_tab(dialog)
    assert dialog.review_title.text() == "No review to share"
    assert not dialog.copy.isEnabled() and not dialog.share.isEnabled()
    assert not dialog.raw.isVisible() and not dialog.stop.isVisible()
    assert not dialog.locate.isVisible()
    QTest.keyClick(dialog.tabs, Qt.Key_Escape)
    assert not dialog.isVisible()


def activate_code(owner, inspect, *, key=None):
    button = owner.code_button
    if key is not None:
        focus(owner.commands)
        QTest.keyClick(owner.commands, Qt.Key_Tab, Qt.ShiftModifier)
        assert button.hasFocus(), "Code is missing from the header tab order"
    finish = watch_dialog(CodeDialog, inspect)
    if key is None:
        click(button)
    else:
        QTest.keyClick(button, key)
    finish()
    assert owner.isVisible()


def summary(dialog, expected):
    share_tab(dialog)
    assert dialog.review_title.text() == "Virtual Mill review"
    assert "Original and working copy" in dialog.details.text()
    assert "10 minutes" in dialog.scope.text() and "Mac account" in dialog.scope.text()
    visible(dialog.grid)
    visible(dialog.scope)
    assert dialog.locate.isVisible() == bool(expected["working"]["blocker"])
    if dialog.locate.isVisible():
        visible(dialog.locate)
        assert dialog.locate.text() == "Show line 18" and dialog.locate.isEnabled()
    assert dialog.scope.height() >= dialog.scope.heightForWidth(dialog.scope.width())
    assert not dialog.raw.isVisible()
    fields = {row[0].text(): [item.text() for item in row[1:]] for row in dialog.grid.rows}
    for i, side in enumerate(("original", "working")):
        value = expected[side]
        assert fields[""][i] == side.capitalize()
        assert fields["Last line / total"][i] == f'{value["last_line"]} / {value["lines"]}'
        assert fields["End marker"][i] == ("Seen" if value["ended"] else "Unassessed")
        assert fields["Blocker"][i] == ("18 · unsupported" if value["blocker"] else "None")
        for key in ("events", "motions", "warnings", "unassessed_lines"):
            assert fields[key.replace("_", " ").capitalize()][i] == str(value[key])
    for row in dialog.grid.rows:
        for cell in row:
            visible(cell)
            assert cell.fontMetrics().horizontalAdvance(cell.text()) <= cell.width(), cell.text()
    QTest.keyClick(dialog.tabs, Qt.Key_Tab)
    assert dialog.toggle.hasFocus()
    QTest.keyClick(dialog.toggle, Qt.Key_Return)
    visible(dialog.raw)
    assert dialog.copy.isEnabled() and dialog.share.isEnabled()
    actual = json.loads(dialog.raw.toPlainText())
    assert json.dumps(actual, sort_keys=True) == json.dumps(expected, sort_keys=True), actual
    QTest.keyClick(dialog.toggle, Qt.Key_Space)
    visible(dialog.grid)
    assert not dialog.raw.isVisible()


def header(owner, size, *, sharing):
    m = owner.mill
    assert (owner.width(), owner.height()) == size, owner.size()
    assert owner.sharing_band.isVisible() == owner.stop_sharing.isVisible() == sharing
    assert owner.code_button.text() == ("Code" if size[0] >= 1190 else "")
    assert bool(owner.commands.text()) == bool(owner.close_button.text()) == (size[0] >= 1190)
    assert m.review.text() == ("Path review" if size[0] >= 1080 else "Path")
    assert owner.code_button.accessibleName().startswith("Code")
    assert not owner.code_button.icon().isNull()
    assert owner.code_button.focusPolicy() != Qt.NoFocus
    controls = [owner.logo, owner.bar.findChild(W.QLabel, "wordmark"), owner.crumb, m.title,
                m.files.button, m.examples.button, m.program, m.review, m.machine_button,
                m.fixture_button, owner.code_button, owner.commands, owner.close_button]
    rects = [control.geometry() for control in controls]
    for control, rect in zip(controls, rects, strict=True):
        visible(control)
        assert control.parentWidget() is owner.bar and owner.bar.rect().contains(rect), rect
    assert all(left.right() < right.left() for left, right in zip(rects, rects[1:])), rects
    title = m.title.fontMetrics().elidedText(m.title.text(), m.title.elide, m.title.contentsRect().width())
    assert len(title.strip(" …")) >= 4, (size, title, m.title.geometry())
    if size[0] == 1416:
        assert title == m.title.text(), title
    assert m.title.text().startswith("G17 · G98 cycle")
    if sharing:
        visible(owner.share_status)
        visible(owner.stop_sharing)
        band = owner.sharing_band
        caption, stop = owner.share_status.geometry(), owner.stop_sharing.geometry()
        assert owner.rect().contains(band.geometry())
        assert owner.bar.geometry().bottom() < band.geometry().top()
        assert band.geometry().bottom() < m.geometry().top()
        assert band.rect().contains(caption) and band.rect().contains(stop) and caption.right() < stop.left()
        status = owner.share_status.text()
        assert re.fullmatch(r"Sharing Virtual Mill counts with local apps\s+·\s+\d+:\d\d left", status)
        assert owner.share_status.fontMetrics().horizontalAdvance(status) <= caption.width()


def denied(endpoint):
    assert not endpoint.exists() and not endpoint.is_symlink()
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(.5)
        assert client.connect_ex(str(endpoint)) in (errno.ENOENT, errno.ECONNREFUSED)


def read_grant(endpoint, expected):
    assert stat.S_IMODE(endpoint.parent.lstat().st_mode) == 0o700
    info = endpoint.lstat()
    assert stat.S_ISSOCK(info.st_mode) and info.st_uid == os.geteuid()
    assert stat.S_IMODE(info.st_mode) == 0o600 and info.st_nlink == 1
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(.5)
        client.connect(str(endpoint))
        client.setblocking(False)
        data = bytearray()
        deadline = monotonic() + 2
        while monotonic() < deadline:
            try:
                chunk = client.recv(4097 - len(data))
            except BlockingIOError:
                QTest.qWait(10)
                continue
            if not chunk:
                break
            data.extend(chunk)
            assert len(data) <= 4096
        else:
            raise AssertionError("Review socket did not send a bounded line and close")
    assert data.endswith(b"\n") and data.count(b"\n") == 1
    actual = json.loads(data.decode("ascii"))
    assert json.dumps(actual, sort_keys=True) == json.dumps(expected, sort_keys=True), actual
    return bytes(data)


def program_state(m):
    p, e = m.player, m.editor
    return (m.pages.currentWidget(), m.study, e.session, e.session.revision, e.session.selection,
            e.session.original.data, e.session.working.data, e.dirty(), p.index, p.line,
            p.mode.currentData(), p.view.yaw, p.view.pitch, p.view.zoom, p.view.pan)


def exercise(win, screen, program, home, views):
    path, raw, replacement, edited, original, working = program
    initial = dict(schema="qcam.review/1", kind="mill", original=original, working=original)
    changed = dict(initial, working=working)
    endpoint = home / ".qcam-link/review.sock"
    size = screen[0] - 24, screen[1] - 24
    win.resize(*screen)
    QTest.qWait(30)
    assert (win.width(), win.height()) == screen
    bookmark = []

    def check(owner):
        m, e = owner.mill, owner.panel
        owner.resize(*size)
        QTest.qWait(30)
        denied(endpoint)
        activate_code(owner, unavailable)
        assert e.open_path(path), e.status.text()
        header(owner, size, sharing=False)
        activate_code(owner, unavailable, key=Qt.Key_Return)
        click(m.run_button)
        assert m.job is not None and not owner.code_button.isEnabled()
        assert all(button is not owner.code_button for _, button, _ in owner.actions_here())
        wait(lambda: m.job is None and m.player.isVisible(), "Mill assessment did not finish")

        def grant(expected, name):
            def inspect(dialog):
                summary(dialog, expected)
                if name in ("program", "edited") and views:
                    tag = "mill-code" if name == "program" else "mill-change"
                    assert dialog.grab().save(str(views / f"{tag}-{screen[0]}.png"))
                click(dialog.copy)
                copied = W.QApplication.clipboard().text()
                assert json.loads(copied) == expected
                denied(endpoint)
                click(dialog.share)
                assert not dialog.isVisible(), dialog.notice.text()
            return inspect

        m.player.seek(7)
        click(m.player.cameras["YZ"])
        state = program_state(m)
        search(owner, (("stop sharing", None), ("code", owner.code_button),
                       ("terminal", owner.code_button)), select=True, next_code=grant(initial, "path"))
        assert program_state(m) == state and not m.player.timer.isActive()
        assert read_grant(endpoint, initial).decode("ascii").strip() == W.QApplication.clipboard().text()
        header(owner, size, sharing=True)
        if views:
            assert owner.grab().save(str(views / f"mill-path-sharing-{screen[0]}.png"))
        if screen[0] == 1440:
            for width in (1000, 1079, 1080, 1189, 1190, size[0]):
                owner.resize(width, size[1])
                QTest.qWait(35)
                header(owner, (width, size[1]), sharing=True)
                assert program_state(m) == state
        search(owner, (("stop sharing", owner.stop_sharing),), select=True)
        denied(endpoint)
        assert program_state(m) == state

        click(m.program)
        assert m.study is state[1] and e.isVisible()
        program_state_before_share = program_state(m)
        activate_code(owner, grant(initial, "program"), key=Qt.Key_Space)
        header(owner, size, sharing=True)
        assert read_grant(endpoint, initial)
        assert program_state(m) == program_state_before_share
        if views:
            assert owner.grab().save(str(views / f"mill-program-sharing-{screen[0]}.png"))
        click(m.machine_button)
        assert m.machines.isVisible() and m.study is state[1]
        denied(endpoint)
        activate_code(owner, unavailable)
        click(m.fixture_button)
        assert m.holding.isVisible()
        activate_code(owner, unavailable)

        click(m.program)
        activate_code(owner, grant(initial, "before-edit"))
        assert read_grant(endpoint, initial)
        e.line.setValue(18)
        e.editor.setText(replacement)
        assert e.dirty() and e.apply_button.isEnabled()
        assert e.session.original.data == e.session.working.data == raw
        denied(endpoint)
        activate_code(owner, unavailable)
        assert e.editor.text() == replacement and e.apply_button.isEnabled()
        denied(endpoint)
        click(e.apply_button)
        assert e.dirty() and e.session.working.data == edited
        activate_code(owner, unavailable)
        click(m.run_button)
        wait(lambda: m.job is None and m.player.isVisible(), "Edited Mill assessment did not finish")

        def reject_untrusted_home(dialog):
            summary(dialog, changed)
            home.chmod(0o770)
            try:
                click(dialog.share)
                assert dialog.isVisible() and "Could not share" in dialog.notice.text()
            finally:
                home.chmod(0o700)
            denied(endpoint)
            QTest.keyClick(dialog.tabs, Qt.Key_Escape)

        activate_code(owner, reject_untrusted_home)

        def inspect_line(dialog):
            summary(dialog, changed)
            click(dialog.locate)
            assert not dialog.isVisible()

        p = m.player
        start_mode = "working" if screen[0] == 1024 else "original"
        p.mode.setCurrentIndex(p.mode.findData(start_mode))
        p.go_line.setValue(16)
        assert p.mode.currentData() == start_mode and p.line == p.go_line.value() == 16
        session, revision = e.session, e.session.revision
        assert e.line.value() == session.selection == 18
        study = m.study
        old_clipboard = W.QApplication.clipboard().text()
        activate_code(owner, inspect_line)
        assert W.QApplication.clipboard().text() == old_clipboard
        assert m.study is study and m.entry.isVisible()
        visible(e.editor)
        assert e.session is session and session.revision == revision
        assert e.line.value() == session.selection == 18 and e.editor.text() == replacement
        assert p.mode.currentData() == "working" and p.line == p.go_line.value() == 18
        assert p.index == working["events"] - 1 and p.lines.currentIndex().row() == 17
        assert not p.timer.isActive()
        project = m.files.capture()
        assert (project.page, project.line, project.event) == ("working", 18, -1)
        assert e.session.working.data == edited and e.session.original.data == raw
        assert e.dirty() and not e._pending()
        assert not owner.sharing_band.isVisible()
        denied(endpoint)
        activate_code(owner, grant(changed, "edited"))
        assert read_grant(endpoint, changed)
        click(owner.stop_sharing)
        denied(endpoint)
        activate_code(owner, grant(changed, "edited"))
        assert read_grant(endpoint, changed)
        bookmark.extend((owner, program_state(m)))
        owner.park("setup")

    enter = watch_dialog(ReviewWindow, check)
    click(win.mill_button)
    enter()
    owner, state = bookmark
    assert win.parked_mill is owner
    denied(endpoint)

    def resume(dialog):
        assert dialog is owner and win.parked_mill is None
        assert program_state(dialog.mill) == state and dialog.panel.dirty()
        assert dialog.panel.session.original.data == raw and dialog.panel.session.working.data == edited
        search(dialog, (("stop sharing", None), ("codex", dialog.code_button)))
        denied(endpoint)

    restored = watch_dialog(ReviewWindow, resume)
    click(win.mill_button)
    restored()
    denied(endpoint)
    assert not endpoint.with_name("study").exists()
    assert path.read_bytes() == raw
    print(f"PASS Mill Code, review counts, layout, grant and session at {screen[0]} × {screen[1]}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--views", type=Path)
    args = parser.parse_args()
    base = args.folder.resolve()
    views = args.views.resolve() if args.views else None
    if views:
        assert not views.is_relative_to(ROOT) and not views.is_relative_to(base)
        views.mkdir(mode=0o700)
    program = public_program(base)
    assert os.environ.get("QT_QPA_PLATFORM") == "offscreen", "Use tools/quiet_check.py"
    short_tmp = "/private/tmp" if sys.platform == "darwin" else "/tmp"
    with TemporaryDirectory(dir=short_tmp, prefix="qcam-mill-") as isolated:
        home = Path(isolated)
        keys = ("HOME", "TMPDIR", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_CONFIG_HOME")
        with (patch.dict(os.environ, dict.fromkeys(keys, isolated)),
              patch.object(terminal, "executable", return_value=None),
              patch.object(terminal, "request", side_effect=AssertionError("Unexpected client launch")),
              patch.object(G.QDesktopServices, "openUrl", side_effect=AssertionError("Unexpected external URL")),
              patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Discard)):
            app = W.QApplication([])
            assert app.platformName() == "offscreen"
            reader = Path(os.environ["QCAM_READER_PYTHON"])
            win = MainWindow(reader_python=reader)
            win.show()
            try:
                for size in ((1024, 680), (1440, 900)):
                    exercise(win, size, program, home, views)
            finally:
                win.close()
                app.processEvents()


if __name__ == "__main__":
    main()

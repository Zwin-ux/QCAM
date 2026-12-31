"""Exercise the Code dialog in the sealed workspace with an offscreen Qt backend."""
import argparse
from contextlib import ExitStack
import os
from pathlib import Path
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT / "launch.py"))["verify"]()
sys.path.insert(0, str(ROOT))

from PySide6.QtTest import QTest

from qcam_native import code_panel, review_access, terminal
from qcam_native.navigation import CommandDialog
from qcam_native.qt_compat import Qt, QtCore as C, QtGui as G, QtWidgets as W
from qcam_native.recovery import DraftShelf
from qcam_native.study_link import StudyLink
from qcam_native.workspace import MainWindow


SIZES = ((1024, 680), (1440, 900))
PROVIDERS = {
    "codex": ("Codex", "codex login", "codex", "https://developers.openai.com/codex/cli/"),
    "claude": ("Claude Code", "claude auth login", "claude", "https://code.claude.com/docs/en/quickstart"),
}
PLUGINS = (
    ("Claude Desktop", "Create-Mill.mcpb", "Review the permissions"),
    ("ChatGPT Desktop", "Create-Mill-Desktop.zip", "Where plugin uploads are enabled"),
    ("Claude Code", "Create-Mill-Marketplace", "qcam@qcam-local"),
    ("Codex", "Create-Mill-Marketplace", "/plugins"),
    ("Browser chat", "Create-Mill-Chat.zip", "Web chats cannot read this Mac"),
)
CLIPBOARD_SENTINEL = "Synthetic clipboard text — keep until Copy is activated"


def require_command_focus(dialog):
    """Observe the active modal's focus handoff, never move focus on its behalf."""
    assert isinstance(dialog, CommandDialog)
    deadline = monotonic() + 1
    while True:
        assert dialog.isVisible() and W.QApplication.activeModalWidget() is dialog, "Commands lost its modal owner"
        focused = W.QApplication.focusWidget()
        if dialog.isActiveWindow() and focused is dialog.query and dialog.query.hasFocus():
            return
        # The owner may still hold focus during activation. A different child
        # receiving focus is a failure, even if the next event would fix it.
        assert focused is None or focused in (dialog, dialog.query) or not dialog.isAncestorOf(focused), (
            "Commands focused the wrong control", type(focused).__name__,
        )
        assert monotonic() < deadline, (
            "Commands query did not receive focus within 1 s",
            type(focused).__name__, type(dialog.focusWidget()).__name__, dialog.isActiveWindow(),
        )
        QTest.qWait(5)


def modals(trigger, *steps):
    """Drive consecutive real exec() calls and surface assertions from inside Qt."""
    pending = iter(steps)
    errors = []
    seen = []
    timer = C.QTimer()
    timer.setInterval(25)

    def inspect():
        dialog = W.QApplication.activeModalWidget()
        if dialog is None:
            return
        timer.stop()
        try:
            assert QTest.qWaitForWindowActive(dialog, 2000), dialog.windowTitle()
            expected, check = next(pending)
            assert isinstance(dialog, expected), dialog.windowTitle()
            seen.append(expected)
            if isinstance(dialog, CommandDialog):
                require_command_focus(dialog)
            check(dialog)
        except Exception as error:
            errors.append(error)
        finally:
            if dialog.isVisible():
                dialog.reject()
            timer.start()

    timer.timeout.connect(inspect)
    timer.start()
    try:
        trigger()
    finally:
        timer.stop()
    if errors:
        raise errors[0]
    assert len(seen) == len(steps), [kind.__name__ for kind in seen]


def visible(widget, within):
    assert widget.isVisible() and widget.visibleRegion().contains(widget.rect().center()), widget
    assert within.rect().contains(C.QRect(widget.mapTo(within, C.QPoint()), widget.size())), widget


def click(widget):
    assert widget.isVisible() and widget.isEnabled(), widget
    QTest.mouseClick(widget, Qt.LeftButton, pos=widget.rect().center())


def tab_to(target):
    seen = set()
    while (focused := W.QApplication.focusWidget()) is not target:
        assert focused is not None and focused not in seen, target.accessibleName()
        seen.add(focused)
        QTest.keyClick(focused, Qt.Key_Tab)
    assert target.hasFocus(), target.accessibleName()


def tab_index(dialog, name):
    return next(index for index in range(dialog.tabs.count()) if dialog.tabs.tabText(index) == name)


def click_tab(dialog, name):
    index = tab_index(dialog, name)
    QTest.mouseClick(dialog.tabs, Qt.LeftButton, pos=dialog.tabs.tabRect(index).center())
    assert dialog.tabs.currentIndex() == dialog.pages.currentIndex() == index


def press_escape(dialog):
    focused = W.QApplication.focusWidget()
    assert focused is dialog or dialog.isAncestorOf(focused)
    QTest.keyClick(focused, Qt.Key_Escape)
    assert not dialog.isVisible()


def capture(widget, views, name, width):
    if views is not None:
        image = widget.grab()
        assert not image.isNull() and image.save(str(views / f"{name}-{width}.png")), name


def no_account_claim(dialog):
    text = " ".join(widget.text() for widget in dialog.findChildren(W.QLabel) if widget.isVisible()).casefold()
    assert all(claim not in text for claim in ("signed in", "logged in", "authenticated", "account connected")), text
    assert not any(field.isVisible() for field in dialog.findChildren(W.QLineEdit))


def terminal_rows(dialog, installed, *, direct):
    assert dialog.tabs.tabText(dialog.tabs.currentIndex()) == "Terminal"
    QTest.qWait(20)
    for key, (name, login_command, open_command, _) in PROVIDERS.items():
        hint, login, start, guide = dialog.rows[key]
        visible(hint, dialog)
        assert hint.text() == ("Command available   ·   " + open_command if key in installed
                               else "Command not found in standard folders")
        assert login_command not in hint.text()
        assert start.isVisible() == (key in installed)
        assert guide.isVisible() == (key not in installed)
        if guide.isVisible():
            visible(guide, dialog)
            assert name in guide.accessibleName() and guide.isEnabled()
        for button, title, copy_title, command in (
            (login, "Sign in", "Copy sign-in", login_command),
            (start, "Open", "Copy command", open_command),
        ):
            if button.isVisible():
                visible(button, dialog)
                caption = title if direct and key in installed else copy_title
                assert button.text() == caption and button.isEnabled()
                assert caption in button.accessibleName() and name in button.accessibleName()
                assert button.toolTip().endswith(command)
                assert not button.autoDefault() and not button.isDefault()
    for control in (dialog.tabs, dialog.retry, dialog.close_button, dialog.notice):
        visible(control, dialog)
    visible(dialog.client_help, dialog)
    assert dialog.client_help.height() >= dialog.client_help.heightForWidth(dialog.client_help.width())
    expected = "Choose Open" if direct and installed else "Copy command" if installed else "Check again"
    assert expected in dialog.client_help.text(), dialog.client_help.text()
    notices = [label for label in dialog.findChildren(W.QLabel) if label.isVisible()
               and "current Terminal folder" in label.text()]
    assert len(notices) == 1, "The pasted command needs a visible working folder warning"
    working = notices[0]
    visible(working, dialog)
    assert ("separate folder" in working.text()) == bool(direct and installed)
    assert working.height() >= working.heightForWidth(working.width())
    no_account_claim(dialog)


def no_launch_on_return(dialog, request, open_url, clipboard):
    # Activation and focus delivery may arrive in separate offscreen event turns.
    # Never redirect focus, or wait through focus on an actionable control.
    for _ in range(100):
        focused = W.QApplication.focusWidget()
        if dialog.tabs.hasFocus():
            break
        assert focused is None or focused is dialog or not dialog.isAncestorOf(focused), focused
        QTest.qWait(10)
    assert dialog.tabs.hasFocus()
    QTest.keyClick(dialog.tabs, Qt.Key_Return)
    assert dialog.isVisible() and dialog.tabs.currentIndex() == 0
    request.assert_not_called()
    open_url.assert_not_called()
    assert clipboard.text() == CLIPBOARD_SENTINEL


def key_or_click(button, key):
    if key is None:
        click(button)
    else:
        tab_to(button)
        QTest.keyClick(button, key)


def check_plugins(dialog, views, request, open_url, clipboard, plugin_folder):
    # Arrow keys switch tabs and change the closed combo without installing anything.
    tab_to(dialog.tabs)
    for _ in range(tab_index(dialog, "Plugins") - dialog.tabs.currentIndex()):
        QTest.keyClick(dialog.tabs, Qt.Key_Right)
    assert dialog.tabs.currentIndex() == dialog.pages.currentIndex() == tab_index(dialog, "Plugins")
    for widget in (dialog.client, dialog.instructions, dialog.reveal):
        visible(widget, dialog)
        assert widget.accessibleName() or widget is dialog.instructions
    assert dialog.client.count() == len(PLUGINS)
    for index, (provider, artifact, instruction) in enumerate(PLUGINS):
        if index:
            tab_to(dialog.client)
            QTest.keyClick(dialog.client, Qt.Key_Down)
        assert dialog.client.currentText() == provider
        assert artifact in dialog.instructions.text() and instruction in dialog.instructions.text()
        QTest.qWait(10)
        assert clipboard.text() == CLIPBOARD_SENTINEL
        if provider in ("Codex", "Claude Code"):
            command, operation = ("codex", "add") if provider == "Codex" else ("claude", "install")
            expected = (f"{command} plugin marketplace add ./Create-Mill-Marketplace",
                        f"{command} plugin {operation} qcam@qcam-local")
            assert "permanent folder" in dialog.instructions.text() and "Node.js" in dialog.instructions.text()
            visible(dialog.steps, dialog)
            for i, (text, copy) in enumerate(dialog.commands):
                visible(text, dialog)
                visible(copy, dialog)
                assert text.textInteractionFlags() & Qt.TextSelectableByKeyboard
                assert text.text() == expected[i] and provider in copy.accessibleName()
                assert text.fontMetrics().horizontalAdvance(text.text()) <= text.width() - 16
                key_or_click(copy, Qt.Key_Return if i else None)
                assert clipboard.text() == expected[i]
                assert f"Command {i+1} copied" in dialog.notice.text()
                clipboard.setText(CLIPBOARD_SENTINEL)
            tab_to(dialog.client)
        else:
            assert not dialog.steps.isVisible()
            for text, copy in dialog.commands:
                assert not text.text() and not copy.isVisible()
                copy.click()
                assert clipboard.text() == CLIPBOARD_SENTINEL
        visible(dialog.instructions, dialog)
        assert dialog.instructions.height() >= dialog.instructions.heightForWidth(dialog.instructions.width())
        slug = ("code-plugins", "plugin-chatgpt", "plugin-claude", "plugin-codex", "plugin-chat")[index]
        capture(dialog, views, slug, dialog.owner.width())
    request.assert_not_called()
    open_url.assert_not_called()
    assert clipboard.text() == CLIPBOARD_SENTINEL

    assert "copied summary" in dialog.example.text()
    key_or_click(dialog.try_prompt, Qt.Key_Return)
    assert clipboard.text() == "What should I check first in this Create Mill review?"
    request.assert_not_called()
    open_url.assert_not_called()
    clipboard.setText(CLIPBOARD_SENTINEL)
    if plugin_folder is not None:
        # Only the fixture for the last choice exists. Reveal opens that folder, never a file.
        open_url.return_value = True
        click(dialog.reveal)
        open_url.assert_called_once_with(C.QUrl.fromLocalFile(str(plugin_folder)))
        assert "Choose Create-Mill-Chat.zip" in dialog.notice.text()
        open_url.reset_mock()
        tab_to(dialog.client)
        QTest.keyClick(dialog.client, Qt.Key_Up)
        assert dialog.client.currentText() == "Codex"
        artifact = "Create-Mill-Marketplace"
    else:
        artifact = "Create-Mill-Chat.zip"
    key_or_click(dialog.reveal, Qt.Key_Space)
    open_url.assert_not_called()
    assert artifact in dialog.notice.text() and "README" in dialog.notice.text()
    request.assert_not_called()
    assert clipboard.text() == CLIPBOARD_SENTINEL

    click_tab(dialog, "Share review")
    assert dialog.review_title.text() == "No review to share"
    assert not dialog.share.isEnabled() and not dialog.copy.isEnabled()
    assert not dialog.stop.isVisible() and not dialog.raw.isVisible()


def direct_actions(dialog, views, installed, mocks, plugin_folder, clipboard):
    request, open_url = mocks
    terminal_rows(dialog, set(PROVIDERS), direct=True)
    no_launch_on_return(dialog, request, open_url, clipboard)
    capture(dialog, views, "code-terminal-direct", dialog.owner.width())
    check_plugins(dialog, views, request, open_url, clipboard, plugin_folder)
    click_tab(dialog, "Terminal")

    for client, (_, login_command, open_command, _) in PROVIDERS.items():
        _, login, start, _ = dialog.rows[client]
        for intent, button, key, command in (
            ("login", login, Qt.Key_Return, login_command), ("open", start, None, open_command),
        ):
            for accepted in (True, False):
                request.return_value = accepted
                key_or_click(button, key)
                request.assert_called_once_with(client, intent, "cocoa")
                request.reset_mock()
                notice = dialog.notice.text()
                if accepted:
                    assert "Continue in Terminal" in notice, notice
                else:
                    assert "Terminal did not open" in notice and command in notice, notice
                    assert dialog.notice.textInteractionFlags() & Qt.TextSelectableByMouse
                assert clipboard.text() == CLIPBOARD_SENTINEL
                open_url.assert_not_called()
                no_account_claim(dialog)
    capture(dialog, views, "code-terminal-error", dialog.owner.width())

    # Check again reflects a changed install state without an account check or launch.
    del installed["claude"]
    key_or_click(dialog.retry, Qt.Key_Space)
    terminal_rows(dialog, {"codex"}, direct=True)
    capture(dialog, views, "code-terminal-one-missing", dialog.owner.width())
    installed.clear()
    click(dialog.retry)
    terminal_rows(dialog, set(), direct=True)
    capture(dialog, views, "code-terminal-both-missing", dialog.owner.width())

    for client, (_, command, _, url) in PROVIDERS.items():
        _, login, _, guide = dialog.rows[client]
        clipboard.setText(CLIPBOARD_SENTINEL)
        open_url.return_value = False
        click(guide)
        open_url.assert_called_once_with(C.QUrl(url))
        open_url.reset_mock()
        assert dialog.notice.text() == url
        assert dialog.notice.textInteractionFlags() & Qt.TextSelectableByMouse
        assert clipboard.text() == CLIPBOARD_SENTINEL
        key_or_click(login, Qt.Key_Space)
        assert clipboard.text() == command
        open_url.assert_not_called()
        request.assert_not_called()
    press_escape(dialog)


def copy_actions(dialog, views, request, open_url, clipboard):
    terminal_rows(dialog, set(PROVIDERS), direct=False)
    no_launch_on_return(dialog, request, open_url, clipboard)
    capture(dialog, views, "code-terminal-copy", dialog.owner.width())
    for client, (_, login_command, open_command, _) in PROVIDERS.items():
        _, login, start, _ = dialog.rows[client]
        for button, key, command in ((login, None, login_command), (start, Qt.Key_Space, open_command)):
            clipboard.setText(CLIPBOARD_SENTINEL)
            key_or_click(button, key)
            assert clipboard.text() == command
            assert command in dialog.notice.text() and "current folder" in dialog.notice.text()
            request.assert_not_called()
            open_url.assert_not_called()
    clipboard.setText(CLIPBOARD_SENTINEL)
    check_plugins(dialog, None, request, open_url, clipboard, None)
    key_or_click(dialog.close_button, Qt.Key_Return)
    assert not dialog.isVisible() and clipboard.text() == CLIPBOARD_SENTINEL


def command_results(dialog, window, *, activate=False, available=True):
    assert dialog.query.hasFocus() and W.QApplication.focusWidget() is dialog.query
    assert all(button.isVisibleTo(window) and button.isEnabled() for _, button, _ in dialog.entries)
    for phrase, expected in (("Stop sharing", None), *((name, window.code_button if available else None)
                              for name in ("Claude", "Codex", "Terminal", "ChatGPT plugins"))):
        dialog.query.clear()
        QTest.keyClicks(dialog.query, phrase)
        matches = [dialog.entries[dialog.results.item(row).data(Qt.UserRole)][1]
                   for row in range(dialog.results.count())]
        assert matches == ([expected] if expected else []), phrase
    if activate:
        QTest.keyClick(dialog.query, Qt.Key_Return)
        assert not dialog.isVisible()
    else:
        press_escape(dialog)


def inspect_home(window):
    assert window.mode == "setup" and window.pages.currentWidget() is window.home
    assert window.doc is window.path is window.simulation.study is window.simulation.library is None
    assert not window.dirty and not window.job and not window.home.rows
    assert window.shelf.scan() == ([], 0)
    assert window.review_access.server is window.simulation.link.server is None
    assert not window.stop_sharing.isVisible()


def at_size(window, size, fixture, views, executable, request, open_url, clipboard):
    window.resize(*size)
    window.show()
    window.activateWindow()
    assert QTest.qWaitForWindowActive(window, 2000)
    assert (window.width(), window.height()) == size
    inspect_home(window)
    assert not window.home.library.isVisible()
    visible(window.code_button, window)
    assert "Code" in window.code_button.accessibleName() and not window.code_button.icon().isNull()
    installed = {client: fixture / client for client in PROVIDERS}
    executable.side_effect = installed.get
    clipboard.setText(CLIPBOARD_SENTINEL)

    def cancel(dialog):
        assert dialog.parentWidget() is window and dialog.width() <= size[0] and dialog.height() <= size[1]
        visible(dialog.tabs, dialog)
        no_launch_on_return(dialog, request, open_url, clipboard)
        press_escape(dialog)

    window.home_open.setFocus()
    tab_to(window.code_button)
    modals(lambda: QTest.keyClick(window.code_button, Qt.Key_Space), (code_panel.CodeDialog, cancel))
    assert QTest.qWaitForWindowActive(window, 2000) and window.code_button.hasFocus()
    inspect_home(window)

    # Qt continues to run offscreen. Only the platform string and bundle path read by Python are simulated.
    plugin_folder = fixture / "Plugins"
    with patch.object(W.QApplication, "platformName", return_value="cocoa"), \
            patch.object(code_panel, "_package_folder", return_value=plugin_folder):
        modals(lambda: click(window.code_button), (code_panel.CodeDialog, lambda dialog: direct_actions(
            dialog, views, installed, (request, open_url), plugin_folder, clipboard)))
    inspect_home(window)

    click(window.home.setup)
    assert window.home.setup.isChecked()
    visible(window.home.library, window)
    visible(window.home.startup, window)
    capture(window, views, "home-cam-setup", size[0])
    installed.update({client: fixture / client for client in PROVIDERS})
    clipboard.setText(CLIPBOARD_SENTINEL)
    window.home_open.setFocus()
    assert window.home_open.hasFocus()

    def shortcut():
        focused = W.QApplication.focusWidget()
        assert focused is not None and window.isAncestorOf(focused)
        QTest.keyClick(focused, Qt.Key_K, Qt.ControlModifier)

    modals(shortcut, (CommandDialog, lambda dialog: command_results(dialog, window, activate=True)),
           (code_panel.CodeDialog, lambda dialog: copy_actions(dialog, views, request, open_url, clipboard)))
    assert QTest.qWaitForWindowActive(window, 2000) and window.home_open.hasFocus()
    assert window.home.setup.isChecked() and window.home.library.isVisible()
    inspect_home(window)

    for change, restore in ((window.code_button.hide, window.code_button.show),
                            (lambda: window.code_button.setEnabled(False), lambda: window.code_button.setEnabled(True))):
        change()
        try:
            modals(shortcut, (CommandDialog, lambda dialog: command_results(dialog, window, available=False)))
        finally:
            restore()
    assert all(call.args in (("codex",), ("claude",)) and not call.kwargs for call in executable.call_args_list)
    request.assert_not_called()
    open_url.assert_not_called()
    inspect_home(window)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--views", type=Path, metavar="NEW_DIR")
    args = parser.parse_args()
    if os.environ.get("QT_QPA_PLATFORM") != "offscreen":
        parser.error("Run through tools/quiet_check.py with the trusted GUI Python.")
    views = args.views.resolve() if args.views else None
    if views is not None:
        assert not views.is_relative_to(ROOT), "Keep captures outside the source tree"
        views.mkdir(mode=0o700)

    app = W.QApplication([])
    app.setQuitOnLastWindowClosed(False)
    assert app.platformName() == "offscreen"
    clipboard = app.clipboard()
    blocked = AssertionError("The offscreen test attempted an external process, dialog, or permission grant")
    with TemporaryDirectory(prefix="qcam-code-panel-") as temp, ExitStack() as guards:
        fixture = Path(temp)
        plugins = fixture / "Plugins"
        plugins.mkdir(mode=0o700)
        (plugins / "Create-Mill-Chat.zip").touch()  # Presence metadata only, never opened or installed.
        executable = guards.enter_context(patch.object(terminal, "executable"))
        request = guards.enter_context(patch.object(terminal, "request", return_value=False))
        open_url = guards.enter_context(patch.object(G.QDesktopServices, "openUrl", return_value=False))
        forbidden = [(subprocess, "Popen"), (os, "system"), (C.QProcess, "start"),
                     (C.QProcess, "startDetached"), (C.QProcess, "execute"), (W.QFileDialog, "getOpenFileName"),
                     (W.QFileDialog, "getExistingDirectory"), (review_access.ReviewAccess, "start"),
                     (StudyLink, "toggle")]
        denied = [guards.enter_context(patch.object(obj, name, side_effect=blocked)) for obj, name in forbidden]
        for size in SIZES:
            recovery = DraftShelf(fixture / str(size[0]) / "Drafts").new()
            window = MainWindow(reader_python=fixture / "unused-reader", recovery=recovery)
            try:
                at_size(window, size, fixture, views, executable, request, open_url, clipboard)
            finally:
                window.close()
                window.deleteLater()
                app.processEvents()
        for action in denied:
            action.assert_not_called()
        clipboard.clear()
    print("PASS offscreen Code and Plugins at 1024 × 680 and 1440 × 900; direct handoff and URL opens mocked")


if __name__ == "__main__":
    main()

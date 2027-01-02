"""Test browser handoff without a window, network, provider, or account."""

from importlib.util import find_spec
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch


@unittest.skipUnless(find_spec("PySide6"), "Desktop login requires Qt")
class AgentLoginTests(unittest.TestCase):
    def setUp(self):
        from PySide6 import QtCore as C
        from studio.picker import AgentLogin

        self.qt = C
        self.app = C.QCoreApplication.instance() or C.QCoreApplication([])
        home = TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.home = Path(home.name)
        self.bin = self.home / ".local/bin"
        self.bin.mkdir(parents=True)
        env = patch.dict(os.environ, {"HOME": home.name, "UNRELATED": "exclude"})
        env.start()
        self.addCleanup(env.stop)
        self.login = AgentLogin(None)
        self.addCleanup(self.login.stop)
        self.responses = []
        self.login.done.connect(self.responses.append)

    def fixture(self, key, body):
        path = self.bin / key
        path.write_text("#!/bin/sh\nset -eu\n" + body + "\n")
        path.chmod(0o700)

    def wait(self):
        proc = self.login.process
        if proc is not None:
            proc.waitForFinished(3000)
        self.app.processEvents()
        self.assertIsNone(self.login.process)
        self.assertIsNone(self.login.directory)

    def test_isolated_browser_handoff_and_missing_or_failed_client(self):
        for key in ("codex", "grok"):
            self.login.start(key)
            self.wait()
            self.assertEqual(self.responses.pop(), False)
            self.fixture(
                key,
                """
test -z "${UNRELATED-}"
test -z "$(ls -A)"
test "$1" = login
if [ "${0##*/}" = codex ]; then
  test "$#" = 1 && test "$CODEX_HOME" = "$HOME/.codex" || exit 4
else
  test "$#" = 2 && test "$2" = --oauth || exit 5
fi
if read -r line; then exit 6; fi
echo ignored
echo ignored >&2
""",
            )
            self.login.start(key)
            self.wait()
            self.assertEqual(self.responses.pop(), True)
            self.fixture(key, "exit 2")
            self.login.start(key)
            self.wait()
            self.assertEqual(self.responses.pop(), False)
        self.assertFalse(self.responses)

    def test_cancel_and_stale_completion_cannot_supersede_a_new_attempt(self):
        self.fixture("codex", "exec /bin/sleep 10")
        self.fixture("grok", "exit 0")
        self.login.start("codex")
        previous = self.login.process
        self.assertTrue(previous.waitForStarted(2000))
        self.login.start("grok")
        self.assertIs(self.login.process, previous)
        self.login.stop()
        self.assertEqual(previous.state(), self.qt.QProcess.NotRunning)
        self.assertFalse(self.responses)
        self.login.start("grok")
        self.login.finish(previous, True)
        self.assertFalse(self.responses)
        self.wait()
        self.assertEqual(self.responses, [True])

    def test_timeout_has_one_result_and_cleans_its_working_folder(self):
        self.fixture("codex", "exec /bin/sleep 10")
        self.login.start("codex")
        proc = self.login.process
        self.assertTrue(proc.waitForStarted(2000))
        folder = Path(proc.workingDirectory())
        self.assertTrue(folder.is_dir())
        proc.findChild(self.qt.QTimer).timeout.emit()
        self.wait()
        self.assertEqual(self.responses, [False])
        self.assertFalse(folder.exists())

    def test_no_send_while_signing_in_and_no_automatic_send_on_return(self):
        from studio.chat import Chat

        chat = Mock(busy=False, locked=False, provider="codex", clarification=None)
        chat.prompt.toPlainText.return_value = "A mounting plate"
        Chat.submit(chat)
        chat.send.emit.assert_not_called()
        chat.login.process = None
        Chat.login_finished(chat, False)
        Chat.login_finished(chat, True)
        chat.send.emit.assert_not_called()
        chat.prompt.clear.assert_not_called()
        Chat.submit(chat)
        chat.send.emit.assert_called_once_with("codex", "A mounting plate")

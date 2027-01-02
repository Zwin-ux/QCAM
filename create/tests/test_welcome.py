"""Exercise the actual vector drawing with no display, application, credentials or network."""

from importlib.util import find_spec
from types import SimpleNamespace
import unittest
from unittest.mock import Mock


@unittest.skipUnless(find_spec("PySide6"), "Desktop illustrations require Qt")
class WelcomeTests(unittest.TestCase):
    def test_catalog_and_buttons_draw_their_own_shapes(self):
        from PySide6 import QtGui as G, QtCore as C
        from studio import language, welcome
        from studio.chat import Chat

        def render(ms, prompt):
            image = G.QImage(220, 210, G.QImage.Format_ARGB32_Premultiplied)
            image.fill(C.Qt.transparent)
            p = G.QPainter(image)
            try:
                p.setRenderHint(G.QPainter.Antialiasing)
                p.translate(110, 105)
                welcome.draw_preview(p, ms, prompt)
            finally:
                p.end()
            raw = bytes(image.constBits())
            self.assertTrue(any(raw))
            # Dirty rectangle excludes New part, the sketch button and the grid beyond the art.
            for x, y, w, h in ((0, 0, 220, 25), (0, 183, 220, 27), (0, 0, 22, 210), (198, 0, 22, 210)):
                border = image.copy(x, y, w, h)
                self.assertFalse(any(bytes(border.constBits())))
            return raw

        seen = set()
        for i, _ in enumerate(welcome.SAMPLES):
            t = i * welcome.PERIOD
            still = render(t, None)
            self.assertNotEqual(still, render(t + welcome.PERIOD // 4, None))
            self.assertNotEqual(still, render(t + welcome.PERIOD // 2, None))
            render(t + welcome.PERIOD - 320, None)
            seen.add(still)
        self.assertEqual(len(seen), len(welcome.SAMPLES))
        self.assertEqual(render(0, None), render(len(seen) * welcome.PERIOD, None))
        for _, prompt in Chat.EXAMPLES:
            self.assertEqual(welcome.illustration(prompt)[0], language.parse(prompt))
            self.assertEqual(render(0, prompt), render(welcome.PERIOD, prompt))

    def test_only_foreground_empty_workspaces_move(self):
        from PySide6.QtCore import Qt
        from studio import welcome
        from studio.chat import Chat

        window = Mock()
        window.isActiveWindow.return_value = True
        window.isMinimized.return_value = False
        state = SimpleNamespace(
            canvas=Mock(),
            chat=Mock(),
            timer=Mock(),
            hints=Mock(),
            enabled=True,
            elapsed=7777,
            clock=Mock(),
            refresh=Mock(),
            target=None,
        )
        state.canvas.spec = None
        state.canvas.window.return_value = window
        state.canvas.isVisible.return_value = True
        state.chat.EXAMPLES = Chat.EXAMPLES
        state.chat.tips = [object() for _ in Chat.EXAMPLES]
        state.chat.prompt.toPlainText.return_value = ""
        state.chat.picker.isVisible.return_value = False
        state.timer.isActive.return_value = False
        state.hints.motionPreference.return_value = Qt.MotionPreference.NoPreference
        welcome.Welcome.sync(state)
        state.timer.start.assert_called_once()
        state.timer.reset_mock()
        for guard, value in [
            (window.isActiveWindow, False),
            (window.isMinimized, True),
            (state.canvas.isVisible, False),
            (state.chat.picker.isVisible, True),
        ]:
            guard.return_value = value
            welcome.Welcome.sync(state)
            state.timer.stop.assert_called_once()
            state.timer.start.assert_not_called()
            state.timer.reset_mock()
            guard.return_value = not value
        state.hints.motionPreference.return_value = Qt.MotionPreference.ReducedMotion
        state.target = state.chat.tips[2]
        welcome.Welcome.sync(state)
        self.assertEqual(state.elapsed, 0)
        self.assertEqual(state.preview, Chat.EXAMPLES[2][1])
        state.hints.motionPreference.return_value = Qt.MotionPreference.NoPreference
        state.target = None
        state.chat.prompt.toPlainText.return_value = Chat.EXAMPLES[0][1]
        welcome.Welcome.sync(state)
        self.assertEqual(state.preview, Chat.EXAMPLES[0][1])
        state.chat.prompt.toPlainText.return_value = "uncommitted draft"
        welcome.Welcome.sync(state)
        self.assertIsNone(state.preview)
        state.canvas.spec = {"kind": "angle"}
        state.chat.prompt.toPlainText.return_value = ""
        welcome.Welcome.sync(state)
        state.timer.start.assert_not_called()
        self.assertEqual(state.timer.stop.call_count, 4)

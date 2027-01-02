"""An in-panel chooser. Opening it never contacts or launches a provider."""

from pathlib import Path

from PySide6 import QtCore as C, QtGui as G, QtWidgets as W
from PySide6.QtCore import Qt

from studio import brandmarks, transport
from studio.controls import BLUE, INK, MUTED, icon, label, row, rule
from studio.transport import NAMES


def artwork(key):
    if key not in brandmarks.FILES:
        return None
    try:
        data = brandmarks.read(key)
    except (OSError, ValueError):
        return None
    if key == "codex":
        original = G.QImage.fromData(data, "PNG")
        if original.isNull():
            return None
        image = original.convertToFormat(G.QImage.Format_ARGB32_Premultiplied)
        return G.QPixmap.fromImage(image.scaledToWidth(321, Qt.SmoothTransformation))
    from PySide6.QtSvg import QSvgRenderer

    source = QSvgRenderer(C.QByteArray(data))
    if not source.isValid():
        return None
    pix = G.QPixmap(136, 128)
    pix.fill(Qt.transparent)
    p = G.QPainter(pix)
    try:
        source.render(p)
    finally:
        p.end()
    return pix


class AgentLogin(C.QObject):
    """Login runs separately from the design worker. Never parse or log provider output."""

    done = C.Signal(bool)

    def __init__(self, parent):
        super().__init__(parent)
        self.process = None
        self.directory = None

    def start(self, key):
        if self.process is not None:
            return
        try:
            cmd, env = transport.login_command(key, Path.home())
        except (OSError, transport.Unavailable):
            self.done.emit(False)
            return
        work = C.QTemporaryDir()
        if not work.isValid():
            self.done.emit(False)
            return
        self.directory = work
        self.process = proc = C.QProcess(self)
        values = C.QProcessEnvironment()
        for name, value in env.items():
            values.insert(name, value)
        proc.setProcessEnvironment(values)
        proc.setWorkingDirectory(work.path())
        proc.setStandardInputFile(C.QProcess.nullDevice())
        proc.setStandardOutputFile(C.QProcess.nullDevice())
        proc.setStandardErrorFile(C.QProcess.nullDevice())
        proc.finished.connect(
            lambda code, status: self.finish(proc, code == 0 and status == C.QProcess.NormalExit)
        )
        proc.errorOccurred.connect(lambda _error: self.finish(proc, False))
        limit = C.QTimer(proc)
        limit.setSingleShot(True)
        limit.timeout.connect(lambda: self.finish(proc, False))
        limit.start(180_000)
        proc.start(cmd[0], cmd[1:])

    def finish(self, proc, success):
        if proc is self.process:
            self.stop()
            self.done.emit(success)

    def stop(self):
        proc, self.process = self.process, None
        if proc is None:
            return
        if proc.state() != C.QProcess.NotRunning:
            proc.kill()
            proc.waitForFinished(500)
        proc.deleteLater()
        self.directory = None


class ProviderChoice(W.QPushButton):
    def __init__(self, key):
        super().__init__()
        self.key = key
        self.mark = artwork(key)
        self.setProperty("role", "provider")
        self.setAccessibleName("Work offline" if key == "local" else "Use " + NAMES[key])
        hint = (
            "Keep your requests on this Mac."
            if key == "local"
            else f"When you send, {NAMES[key]} receives your prompt and dimensions."
        )
        self.setAccessibleDescription(hint)
        self.setCheckable(True)
        self.setAutoDefault(False)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(44)
        self.setSizePolicy(W.QSizePolicy.Expanding, W.QSizePolicy.Fixed)

    def paintEvent(self, event):
        super().paintEvent(event)
        p = G.QPainter(self)
        try:
            p.setRenderHint(G.QPainter.SmoothPixmapTransform)
            mid = self.height() // 2
            if self.mark and self.key == "codex":
                # Place the whole lockup, including the supplied clear space.
                p.drawPixmap(C.QRect(2, mid - 20, 107, 40), self.mark)
            else:
                if self.mark:
                    p.drawPixmap(C.QRect(14, mid - 10, 22, 21), self.mark)
                else:
                    icon("cube" if self.key == "local" else "chat", INK).paint(p, 15, mid - 10, 20, 20)
                p.setPen(G.QColor(INK))
                font = self.font()
                font.setPixelSize(13 if self.key == "local" else 15)
                font.setWeight(G.QFont.DemiBold)
                p.setFont(font)
                p.drawText(
                    C.QRect(44, 0, self.width() - 84, self.height()),
                    Qt.AlignVCenter | Qt.AlignLeft,
                    "Work offline" if self.key == "local" else NAMES[self.key],
                )
            if self.isChecked():
                icon("check", BLUE).paint(p, self.width() - 33, mid - 10, 20, 20)
        finally:
            p.end()


class Trigger(W.QPushButton):
    def paintEvent(self, event):
        super().paintEvent(event)
        p = G.QPainter(self)
        try:
            icon("down", MUTED).paint(p, self.width() - 23, (self.height() - 16) // 2, 16, 16)
        finally:
            p.end()


class ProviderPicker(W.QFrame):
    """Anchor the same chooser to either entry point, preserving the draft."""

    selected = C.Signal(str)

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("providers")
        self.setAccessibleName("Agent options")
        self.trigger = Trigger()
        self.trigger.setProperty("role", "picker")
        self.trigger.setFocusPolicy(Qt.StrongFocus)
        self.trigger.setCursor(Qt.PointingHandCursor)
        self.trigger.setAutoDefault(False)
        self.trigger.setFixedHeight(34)
        self.trigger.clicked.connect(lambda: self.toggle())
        self.opener = self.trigger
        layout = row(self, (6, 7, 6, 6), 2, True)
        self.options = {}
        title = label("Design with", "small")
        title.setContentsMargins(12, 3, 0, 3)
        layout.addWidget(title)
        for key in [k for k in NAMES if k != "local"] + ["local"]:
            if key == "local":
                layout.addWidget(rule())
            opt = ProviderChoice(key)
            opt.toggled.connect(lambda _checked, k=key: self.select(k))
            self.options[key] = opt
            layout.addWidget(opt)
        self.hide()
        self.set_key("local")

    def set_key(self, key):
        self.dismiss()
        self.key = key
        for k, w in self.options.items():
            # Reflect one destination without triggering a second selection.
            with C.QSignalBlocker(w):
                w.setChecked(k == key)
        text = NAMES[key]
        self.trigger.setText(text)
        self.trigger.setAccessibleName("Chat · " + text)
        self.trigger.setToolTip("Choose an agent or work offline")
        self.trigger.setFixedWidth(max(88, self.trigger.fontMetrics().horizontalAdvance(text) + 44))

    def select(self, key):
        if self.isVisible() and self.trigger.isEnabled() and self.options[key].isEnabled():
            self.selected.emit(key)

    def toggle(self, opener=None):
        if self.isVisible():
            self.dismiss(True)
            return
        if not self.trigger.isEnabled() or not self.trigger.isVisible():
            return
        # Keep the composer in place without leaving part of a warning
        # visible through the edge of the open menu.
        impact = self.parentWidget().impact
        self.restore_impact = impact.isVisible()
        if self.restore_impact:
            policy = impact.sizePolicy()
            policy.setRetainSizeWhenHidden(True)
            impact.setSizePolicy(policy)
            impact.hide()
        self.opener = opener or self.trigger
        self.position()
        self.show()
        self.raise_()
        initial = "codex" if opener and self.key == "local" else self.key
        self.options[initial].setFocus(Qt.OtherFocusReason)

    def position(self):
        p = self.opener.mapTo(self.parentWidget(), C.QPoint(0, 0))
        w = min(216, self.parentWidget().width() - 16)
        h = max(181, self.sizeHint().height())
        top = p.y() - h - 7
        below = p.y() + self.opener.height() + 7
        if self.opener is not self.trigger and below + h <= self.parentWidget().height():
            top = below
        self.setGeometry(max(8, min(p.x(), self.parentWidget().width() - 8 - w)), max(4, top), w, h)

    def dismiss(self, focus=False):
        if not self.isHidden():
            self.hide()
            if focus and self.opener.isVisible() and self.opener.isEnabled():
                self.opener.setFocus(Qt.OtherFocusReason)

    def showEvent(self, event):
        super().showEvent(event)
        W.QApplication.instance().installEventFilter(self)

    def hideEvent(self, event):
        W.QApplication.instance().removeEventFilter(self)
        if getattr(self, "restore_impact", False):
            self.restore_impact = False
            impact = self.parentWidget().impact
            policy = impact.sizePolicy()
            policy.setRetainSizeWhenHidden(False)
            impact.setSizePolicy(policy)
            impact.show()
        if not self.isHidden():
            self.hide()
        super().hideEvent(event)

    def eventFilter(self, watched, event):
        if not self.isVisible():
            return False
        kind = event.type()
        if kind == C.QEvent.Resize and watched is self.parentWidget():
            C.QTimer.singleShot(0, self.position)
        if kind == C.QEvent.Hide and watched is self.opener:
            self.dismiss()
        if kind in (C.QEvent.MouseButtonPress, C.QEvent.FocusIn):
            if (
                isinstance(watched, W.QWidget)
                and watched is not self
                and watched is not self.opener
                and not self.isAncestorOf(watched)
            ):
                self.dismiss()
            return False
        if kind == C.QEvent.WindowDeactivate and watched is self.window():
            self.dismiss()
        if kind not in (C.QEvent.KeyPress, C.QEvent.ShortcutOverride) or watched not in self.options.values():
            return False
        key = event.key()
        if key not in (
            Qt.Key_Up,
            Qt.Key_Down,
            Qt.Key_Home,
            Qt.Key_End,
            Qt.Key_Escape,
            Qt.Key_Enter,
            Qt.Key_Return,
            Qt.Key_Tab,
            Qt.Key_Backtab,
        ):
            return False
        event.accept()
        if kind == C.QEvent.ShortcutOverride:
            return True
        if key in (Qt.Key_Escape, Qt.Key_Tab, Qt.Key_Backtab):
            self.dismiss(True)
        elif key in (Qt.Key_Enter, Qt.Key_Return):
            if not event.isAutoRepeat():
                watched.click()
        else:
            candidates = [w for w in self.options.values() if w.isEnabled()]
            index = candidates.index(watched) if watched in candidates else 0
            if key == Qt.Key_Home:
                index = 0
            elif key == Qt.Key_End:
                index = -1
            else:
                index = (index + (1 if key == Qt.Key_Down else -1)) % len(candidates)
            candidates[index].setFocus(Qt.OtherFocusReason)
        return True

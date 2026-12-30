"""An in-panel chooser. Opening it never contacts or launches a provider."""

from PySide6 import QtCore as C, QtGui as G, QtWidgets as W
from PySide6.QtCore import Qt

from studio import brandmarks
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


class ProviderChoice(W.QPushButton):
    def __init__(self, key):
        super().__init__()
        self.key = key
        self.mark = artwork(key)
        self.setProperty("role", "provider")
        self.setAccessibleName("Use " + NAMES[key])
        hint = (
            "Work offline with dimensions and checks."
            if key == "local"
            else "Send shares this request and the current dimensions with " + NAMES[key] + "."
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
                    NAMES[self.key],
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
    """Anchor an upward-opening list to the prompt, preserving its draft."""

    selected = C.Signal(str)

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("providers")
        self.setAccessibleName("Request destination")
        self.trigger = Trigger()
        self.trigger.setProperty("role", "picker")
        self.trigger.setFocusPolicy(Qt.StrongFocus)
        self.trigger.setCursor(Qt.PointingHandCursor)
        self.trigger.setAutoDefault(False)
        self.trigger.setFixedHeight(34)
        self.trigger.clicked.connect(self.toggle)
        layout = row(self, (6, 7, 6, 6), 2, True)
        self.options = {}
        title = label("Send to", "small")
        title.setContentsMargins(12, 3, 0, 3)
        layout.addWidget(title)
        for key in [k for k in NAMES if k != "local"] + ["local"]:
            if key == "local":
                layout.addWidget(rule())
            opt = ProviderChoice(key)
            opt.clicked.connect(lambda checked=False, k=key: self.select(k))
            self.options[key] = opt
            layout.addWidget(opt)
        self.hide()
        self.set_key("local")

    def set_key(self, key):
        self.dismiss()
        self.key = key
        for k, w in self.options.items():
            w.setChecked(k == key)
        text = NAMES[key]
        self.trigger.setText(text)
        self.trigger.setAccessibleName("Change provider · " + text)
        self.trigger.setToolTip("Choose where to send this request")
        self.trigger.setFixedWidth(max(88, self.trigger.fontMetrics().horizontalAdvance(text) + 44))

    def select(self, key):
        if self.isVisible() and self.trigger.isEnabled() and self.options[key].isEnabled():
            self.selected.emit(key)

    def toggle(self):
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
        self.position()
        self.show()
        self.raise_()
        self.options[self.key].setFocus(Qt.OtherFocusReason)

    def position(self):
        p = self.trigger.mapTo(self.parentWidget(), C.QPoint(0, 0))
        w = min(216, self.parentWidget().width() - 16)
        h = max(181, self.sizeHint().height())
        self.setGeometry(max(8, min(p.x(), self.parentWidget().width() - 8 - w)), max(4, p.y() - h - 7), w, h)

    def dismiss(self, focus=False):
        if not self.isHidden():
            self.hide()
            if focus and self.trigger.isVisible() and self.trigger.isEnabled():
                self.trigger.setFocus(Qt.OtherFocusReason)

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
        if kind in (C.QEvent.MouseButtonPress, C.QEvent.FocusIn):
            if (
                isinstance(watched, W.QWidget)
                and watched is not self
                and watched is not self.trigger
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

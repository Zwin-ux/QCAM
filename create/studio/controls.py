"""Controls for the desktop Plate workspace. No Qt dependency in the engine."""

from functools import lru_cache

from PySide6 import QtCore as C, QtGui as G, QtWidgets as W
from PySide6.QtCore import Qt

BLUE = "#153ff2"
INK = "#152238"
MUTED = "#52617a"
BORDER = "#d8dfeb"
PATHS = {
    "play": "M7 4l12 8-12 8z",
    "pause": "M8 5v14 M16 5v14",
    "start": "M6 5v14 M18 5l-8 7 8 7",
    "end": "M18 5v14 M6 5l8 7-8 7",
    "fit": "M3 9V3h6 M15 3h6v6 M21 15v6h-6 M9 21H3v-6 M8 8h8v8H8z",
    "subtract": "M5 12h14",
    "add": "M12 5v14 M5 12h14",
    "left": "m15 5-7 7 7 7",
    "right": "m9 5 7 7-7 7",
    "chat": "M3 5h18v12H9l-5 4v-4H3z M7 9h10 M7 13h6",
    "panel": "M3 4h18v16H3z M15 4v16",
    "send": "M12 20V4 M5 11l7-7 7 7",
    "export": "M12 3v12 M6 10l6 6 6-6 M3 15v6h18v-6",
    "cube": "m12 2 9 5v10l-9 5-9-5V7z M3 7l9 5 9-5 M12 12v10",
    "ruler": "M3 7h18v10H3z M7 7v5 M11 7v3 M15 7v5 M19 7v3",
    "folder": "M2 6a2 2 0 0 1 2-2h5l3 3h8a2 2 0 0 1 2 2v10H2z",
    "check": "M4 12l5 5L20 6",
    "target": "M20 12a8 8 0 1 1-16 0 8 8 0 0 1 16 0z M2 12h5 M17 12h5 M12 2v5 M12 17v5",
    "note": "M5 3h14v13l-5 5H5z M14 21v-5h5 M8 8h8 M8 12h6",
    "circle": "M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0z M7.5 12l3 3 6-6",
    "close": "M6 6l12 12 M6 18 18 6",
    "down": "M5 9l7 7 7-7",
    "open": "M12 4H4v16h16v-8 M10 14 20 4 M13 4h7v7",
    "color": "M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0z M12 3v18 M12 7l3-3 M12 12l6-6 M12 17l8-8 M13 21l8-8",
    "copy": "M8 8h12v13H8z M4 16V3h11",
    "search": "M17 10a7 7 0 1 1-14 0 7 7 0 0 1 14 0z M15 15l6 6",
    "history": "M4 12a8 8 0 1 0 2-5 M4 4v5h5 M12 7v5l3 2",
    "stop": "M6 6h12v12H6z",
    "list": "M8 6h13 M8 12h13 M8 18h13 M3 6h1 M3 12h1 M3 18h1",
    "geometry": "M2 6h20 M2 18h20 M12 6v12 M9 9l3-3 3 3 M9 15l3 3 3-3",
    "rectangle": "M3 5h18v14H3z M3 3v4 M21 17v4",
    "disc": "M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0z M12 12l6-6",
    "slot": "M7 7h10a5 5 0 0 1 0 10H7a5 5 0 0 1 0-10z M6 12h2 M16 12h2",
    "polygon": "M4 5l8-2 9 6-3 10-13 2z M4 5l1 1 M18 19l1 1",
    "draw": "M4 17L17 4l3 3L7 20l-4 1z M14 7l3 3 M12 20h9",
    "undo": "M3 9h11a6 6 0 1 1 0 12h-2 M9 3L3 9l6 6",
    "redo": "M21 9H10a6 6 0 1 0 0 12h2 M15 3l6 6-6 6",
    "select": "M5 3l14 10-7 1-4 6z",
}


@lru_cache(maxsize=100)
def icon(name, color=INK):
    data = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">'
        f'<path d="{PATHS[name]}" stroke="{color}" stroke-width="1.85" fill="none" '
        'stroke-linecap="round" stroke-linejoin="round"/></svg>'
    )
    pix = G.QPixmap()
    if not pix.loadFromData(
        data.replace('width="24" height="24"', 'width="72" height="72"').encode("ascii"), "SVG"
    ):
        raise RuntimeError("Qt SVG support unavailable")
    pix.setDevicePixelRatio(3)
    return G.QIcon(pix)


def button(name, slot, *, role="plain", symbol="", tip="", only=False, key=None):
    w = W.QPushButton("" if only else name)
    w.setProperty("role", role)
    w.setAccessibleName(tip or name)
    w.setToolTip(tip or name)
    w.setCursor(Qt.PointingHandCursor)
    w.setAutoDefault(False)
    w.setFocusPolicy(Qt.StrongFocus)
    if symbol:
        w.setIcon(icon(symbol, "#ffffff" if role == "primary" else INK))
        w.setIconSize(C.QSize(19, 19))
    if only:
        w.setProperty("compact", True)
        w.setFixedWidth(34)
    if slot is not None:
        w.clicked.connect(slot)
    if key:
        w.setShortcut(G.QKeySequence(key))
    return w


class Selector(W.QComboBox):
    def paintEvent(self, event):
        super().paintEvent(event)
        painter = G.QPainter(self)
        try:
            icon("down", MUTED).paint(painter, self.width() - 23, (self.height() - 16) // 2, 16, 16)
        finally:
            painter.end()


def label(value="", role="body", wrap=False):
    w = W.QLabel()
    w.setTextFormat(Qt.PlainText)
    w.setText(value)
    w.setWordWrap(wrap)
    w.setProperty("role", role)
    return w


def row(parent=None, margins=(0, 0, 0, 0), gap=6, vertical=False):
    lay = (W.QVBoxLayout if vertical else W.QHBoxLayout)(parent)
    lay.setContentsMargins(*margins)
    lay.setSpacing(gap)
    return lay


def rule(vertical=False):
    w = W.QFrame()
    if vertical:
        w.setFixedWidth(1)
    else:
        w.setFixedHeight(1)
    w.setStyleSheet("background:" + BORDER + ";border:none;")
    return w


def spacer(height=20):
    w = rule(True)
    w.setFixedHeight(height)
    return w


def css(scale=1):
    import re

    return re.sub(r"font-size:\s*(\d+)px", lambda m: f"font-size:{round(int(m[1]) * scale)}px", STYLE)


STYLE = """
QWidget{color:#16233b;font-size:14px}
QMainWindow,QScrollArea,QWidget#sheet,QWidget#paper,QFrame#chatPane,QFrame#toolbar,QFrame#foot,QWidget#rows{background:white;border:0}
QLabel,QTextEdit{background:transparent;border:0}
QLabel[role="mark"]{font-size:21px;font-weight:750;color:#101a2b;letter-spacing:-.55px}
QLabel[role="name"]{font-size:16px;font-weight:600}
QLabel[role="lead"]{font-size:21px;font-weight:650;letter-spacing:-.25px}
QLabel[role="muted"],QTextEdit[role="muted"]{font-size:13px;color:#52617a}
QLabel[role="small"]{font-size:12px;color:#516077;font-weight:500}
QLabel[role="green"]{font-size:13px;font-weight:550;color:#00684b}
QLabel[role="accent"]{font-size:13px;font-weight:600;color:#153ff2}
QLabel[role="warning"],QTextEdit[role="warning"]{font-size:14px;color:#8a4510}
QLabel[notice="true"][role="warning"]{background:#fff1dc;color:#793700;border:1px solid #e9bc82;border-radius:8px;font-size:14px;font-weight:600;padding:0}
QLabel[notice="true"][role="green"]{background:#ddf6ed;color:#005338;border:1px solid #9ad4bf;border-radius:8px;font-size:14px;font-weight:600;padding:0}
QLabel[notice="true"][role="accent"]{background:#eaf0ff;color:#173cb0;border:1px solid #bed0ff;border-radius:8px;font-size:14px;font-weight:600;padding:0}
QLabel[role="speaker"]{font-size:14px;font-weight:650}
QLabel[role="reply"],QTextEdit[role="reply"]{font-size:15px;color:#192740}
QLabel[role="you"],QTextEdit[role="you"]{background:#ebf0ff;border-radius:13px;padding:11px 14px;font-size:15px;color:#142956}
QLabel[role="thin"]{color:#8693aa;font-weight:450}
QLineEdit,QPlainTextEdit{background:white;padding:5px;border:1px solid #bac8da;border-radius:8px;color:#101e37}
QPlainTextEdit#prompt{border:none;background:transparent;padding:0;font-size:15px;selection-background-color:#bdd2ff;selection-color:#111b30}
QFrame#composer{background:white;border:1px solid #b1bfd6;border-radius:14px}
QFrame#composer[active="true"]{border:2px solid #3759f6}
QFrame#composer[error="true"]{border:2px solid #bb6c29}
QFrame#changeAlert{background:#fffaef;border:1px solid #efdcba;border-radius:9px}
QFrame#changeAlert QPushButton{background:transparent}
QFrame#changeAlert QPushButton:hover{background:#f4eee5}
QFrame#providers{background:white;border-radius:12px;border:1px solid #b7c4da}
QPushButton[role="picker"]{background:#f0f3f9;color:#1c2a44;padding:0 24px 0 8px;font-size:13px;font-weight:600;border-radius:8px}
QPushButton[role="picker"]:hover{background:#e6ecfa}
QPushButton[role="picker"]:disabled{color:#69768b}
QPushButton[role="picker"]:focus,QPushButton[role="provider"]:focus{border:2px solid #3359f3}
QLabel[role="old"]{font-size:13px;color:#965715;font-weight:600}
QComboBox{border:1px solid #c3cee0;border-radius:7px;min-height:31px;padding-left:8px;padding-right:4px;min-width:72px;background:white}
QComboBox::drop-down{border:none;width:23px}
QComboBox::down-arrow{image:none;width:0;height:0}
QComboBox:focus{border:2px solid #2755f2}
QComboBox QAbstractItemView{background:white;color:#142956;selection-background-color:#e7eeff;selection-color:#123ee9}
QPushButton{background:white;color:#19253a;padding:0px 10px;min-height:31px;border-radius:7px;border:1px solid transparent;font-size:14px;font-weight:500}
QPushButton[compact="true"]{padding:0;}
QPushButton[role="line"]{border-color:#c4cedf}
QPushButton[role="link"]{color:#153ff2}
QPushButton[role="provider"]{background:transparent;padding:0px 6px;min-height:42px;font-size:13px}
QPushButton[role="choice"]{border-color:#dce3ed;text-align:left;padding:8px 12px}
QPushButton[role="choice"]:hover{border-color:#a8bffa}
QPushButton[role="tab"]{padding:0 10px}
QPushButton[role="layer"]{padding-left:11px;padding-right:38px;text-align:left;font-size:14px}
QPushButton[role="layer"]:hover{background:#f0f4fa}
QPushButton[role="layer"]:checked{background:#e9efff;color:#113dde;font-weight:600}
QPushButton[role="property"]{text-align:right;background:#f4f6fa;padding:0 10px}
QPushButton::menu-indicator{image:none;width:0}
QPushButton:hover{background:#eef2fa}
QPushButton:pressed{background:#e4eaf6}
QPushButton:checked{background:#e7eeff;border-color:#c4d2ff;color:#123ee9}
QPushButton[role="provider"]:checked{background:#f3f6ff}
QPushButton[role="provider"]:hover{background:#edf2ff}
QPushButton[role="primary"]{background:#143ef2;color:white;font-weight:600;border-color:#143ef2}
QPushButton[role="primary"]:hover{background:#1035d8}
QPushButton[role="primary"]:pressed{background:#1431ab}
QPushButton:focus,QLineEdit:focus{border:2px solid #2755f2}
QPushButton[role="primary"]:focus{border:2px solid #081a68;background:#2449ff}
QPushButton:disabled{color:#8694ae;background:#f8f9fc;border-color:transparent}
QPushButton[role="primary"]:disabled{background:#b3c2e4;color:white}
QMenu{padding:6px;background:white;color:#19253c;border:1px solid #bac8dc}
QMenu::item{padding:7px 18px;border-radius:4px}
QMenu::item:selected{background:#1943e8;color:white}
QMenu::item:disabled{color:#8692a4}
QMenu::separator{height:1px;background:#e0e6f0;margin:6px}
QToolTip{border:1px solid #bdcce1;background:white;color:#18223a;padding:6px}
QScrollArea{border:0}
QScrollBar:vertical{background:transparent;width:8px}
QScrollBar::handle:vertical{background:#bac5d4;border-radius:4px;min-height:28px}
QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical{height:0}
QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical{background:none}
QDialog{background:#fff}
"""

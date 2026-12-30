"""Shared native surfaces, controls and vector glyphs. No external icon files."""
import re
from .design import INK, PLATE
from .qt_compat import Qt, QtCore as C, QtGui as G, QtWidgets as W

PAPER = "#eff0f3"
BLUE = PLATE.primary
STYLE = PLATE.style("""
QMainWindow,QDialog,QWidget#paper,QScrollArea,QScrollArea>QWidget>QWidget{background:#ffffff}
QWidget#sidebar,QWidget#sidebar QTreeWidget,QWidget#strip{background:#f7f8fa}
QWidget#canvas{background:#eff0f3}
QLabel,QPushButton,QToolButton,QLineEdit,QTreeWidget,QHeaderView,QTableWidget,QComboBox,
QTabBar,QAbstractSpinBox,QListWidget,QCheckBox,QRadioButton,QPlainTextEdit,QTextEdit {
 color:$ink;font-size:13px;selection-background-color:#dbe3ff;selection-color:#123775}
QLabel,QPushButton,QToolButton{background:transparent}
QLabel#muted{color:$muted;font-size:12px}
QLabel#heading,QLabel#title{font-size:15px;font-weight:600}
QLabel#big{font-size:21px;font-weight:650;letter-spacing:-.4px}
QLabel#eyebrow{color:$muted;font-size:11px;font-weight:650;letter-spacing:1.1px}
QLabel#message{color:$warning;background:#fff3df;padding:6px 12px}
QLabel#warning{color:$warning;font-weight:600}
QLabel#fault{color:$fault;font-weight:600}
QLabel#result,QLabel#selected{font-weight:600;color:$result}
QPushButton,QToolButton{padding:0 9px;min-height:${height}px;border-radius:${radius}px;border:1px solid transparent}
QPushButton#openingStep{font-size:21px;padding:0}
QPushButton:hover,QToolButton:hover{background:#e9eff8;color:#153e87}
QPushButton:pressed,QToolButton:pressed{background:#ccddff}
QPushButton:checked,QToolButton:checked,QPushButton#line:checked{background:$checked;color:#1337c2;border-color:#c2d6ff}
QPushButton#main,QPushButton#primary{background:$primary;color:white;font-weight:600;padding:0 12px}
QPushButton#main:hover,QPushButton#primary:hover{background:#0a2dbb}
QPushButton#line{border:1px solid #cbd0d7;background:white}
QPushButton#line:hover{background:#eff4ff;border-color:#9bb7ed}
QPushButton:disabled,QToolButton:disabled,QPushButton#main:disabled,
QPushButton#primary:disabled,QPushButton#line:disabled{color:#778498;background:#f0f3f7}
QLineEdit,QAbstractSpinBox,QComboBox{background:white;border:1px solid #cbd0d7;min-height:${height}px;
 padding:0 6px;border-radius:${radius}px}
QAbstractSpinBox{padding:0 2px}
QPlainTextEdit,QTextEdit{background:white;border:1px solid #cbd0d7;border-radius:5px;padding:4px}
QLineEdit:focus,QAbstractSpinBox:focus,QComboBox:focus,QPlainTextEdit:focus,QTextEdit:focus,
QTreeWidget:focus,QPushButton:focus,QPushButton#line:focus,QToolButton:focus,QListWidget:focus{border:1px solid $focus}
QPushButton#main:focus,QPushButton#primary:focus{border:2px solid #112e70}
QTreeWidget,QListWidget{border:1px solid transparent;outline:0;selection-background-color:#dfe7ff;selection-color:#133e96}
QTreeWidget::item,QListWidget::item{height:32px;padding:0 4px;border-radius:4px}
QTreeWidget::item:selected,QListWidget::item:selected{background:#dfe7ff;color:#143f97}
QTreeWidget::item:hover:!selected,QListWidget::item:hover:!selected{background:#edf2fa}
QFrame#rule{background:#d8dde5;border:0}
QTableWidget,QTableView{border:1px solid #dae3ef;background:#fff;gridline-color:#e7edf5;alternate-background-color:#f6f7fa}
QHeaderView::section{background:#eef0f3;color:#354a65;border:0;padding:5px;font-weight:600}
QScrollArea{border:none}
QScrollBar:vertical{background:transparent;width:10px;margin:0}
QScrollBar:horizontal{background:transparent;height:10px;margin:0}
QScrollBar::handle{background:#b2bfd0;border:2px solid transparent;border-radius:4px}
QScrollBar::handle:vertical{min-height:24px}
QScrollBar::handle:horizontal{min-width:24px}
QScrollBar::handle:hover{background:#788da7}
QScrollBar::add-line,QScrollBar::sub-line{width:0;height:0}
QScrollBar::add-page,QScrollBar::sub-page{background:transparent}
QTabBar::tab{padding:7px 8px;color:#555f6f;border-bottom:2px solid transparent}
QTabBar::tab:selected{color:#1337c2;border-bottom:2px solid #103cf2}
QTabBar::tab:hover:!selected{background:#f0f4fa}
QSlider::groove:horizontal{height:5px;border-radius:2px;background:#dce4ef}
QSlider::sub-page:horizontal{background:#103cf2;border-radius:2px}
QSlider::handle:horizontal{width:13px;margin:-5px 0;background:white;border:2px solid #103cf2;border-radius:7px}
QSlider::handle:horizontal:focus{background:#a6c9ff;border-color:#163e80}
QSplitter::handle{background:#dae3ef}
QSplitter::handle:hover{background:#103cf2}
QToolTip{color:#18202b;background:white;padding:4px;border:1px solid #d5e0ef}
QWidget#topBar{background:#101e33}
QWidget#topBar QLabel{color:#f2f7ff;font-size:14px;font-weight:550}
QWidget#topBar QLabel#wordmark{font-size:17px;font-weight:750;letter-spacing:1px}
QWidget#topBar QLabel#breadcrumb{font-size:13px;color:#acc1dc}
QWidget#topBar QPushButton,QWidget#topBar QToolButton{padding:0 9px;background:transparent;color:#e3ebfa;border:1px solid transparent}
QWidget#topBar QPushButton#commands,QWidget#topBar QPushButton#line{background:#1e304b;border-color:#364a66}
QWidget#topBar QPushButton:checked{background:#284771;color:white;border-color:#426493}
QWidget#topBar QPushButton#main{background:#2667ed;color:white}
QWidget#topBar QPushButton:hover,QWidget#topBar QToolButton:hover{background:#354f73;color:white}
QWidget#topBar QPushButton:disabled,QWidget#topBar QPushButton#main:disabled,
QWidget#topBar QPushButton#line:disabled{background:#1a2a43;border-color:#324665;color:#94a7bf}
QWidget#topBar QPushButton:focus,QWidget#topBar QToolButton:focus{border-color:#a5caff}
QWidget#workBar{background:$header;border-bottom:1px solid #c8ccd2}
QWidget#workBar QLabel{font-size:15px;font-weight:550;color:#151820}
QWidget#workBar QLabel#wordmark{font-size:20px;font-weight:750;letter-spacing:.7px;color:#101418}
QWidget#workBar QLabel#separator{font-size:22px;font-weight:400;color:#616774}
QWidget#workBar QPushButton,QWidget#workBar QToolButton{min-height:32px;padding:0 8px;border-radius:6px}
QWidget#workBar QPushButton#commands{color:#222730;background:#fbfaf9;border:1px solid #bfc5cc;padding:0 11px}
QWidget#workBar QPushButton#commands:hover{background:#edf1ff;border-color:#8aa3eb}
QWidget#workBar QPushButton#commands:focus{border:1px solid #103ff5}
QWidget#workBar QPushButton#main{min-height:33px;padding:0 13px;font-size:14px}
QWidget#workBar QPushButton#line{color:#28313f;border-color:#c6cbd2}
QWidget#workBar QPushButton#line:hover{background:#edf1ff}
QWidget#rail{background:#fbfaf9;border-right:1px solid #c8ccd2}
QWidget#rail QToolButton{color:#333b4b;font-weight:550;font-size:11px;padding:0;border-radius:7px}
QWidget#rail QToolButton:checked{background:$headerActive;color:$indicator;border:1px solid #d2dcff}
QWidget#rail QToolButton:hover:!checked{background:#e8edf5;color:#0f3eea}
QWidget#rail QToolButton:focus{border:1px solid #143ff1}
QWidget#rail QToolButton:disabled{color:#787f89}
QWidget#rail QFrame#rule{background:#d2d5db}
QMenu{background:#fff;color:#232936;border:1px solid #c3cbd4;padding:4px;selection-background-color:#e5ebff}
QMenu::item{color:#232936;padding:7px 19px 7px 25px;border-radius:5px}
QMenu::item:selected{color:#143ac8;background:#e5ebff}
QMenu::item:disabled{color:#757c86}
QMenu::separator{height:1px;background:#d5dae2;margin:4px 9px}
QWidget#statusBar{background:#fcfbfa;border-top:1px solid #c8ccd2}
QWidget#statusBar QPushButton{font-size:12px;min-height:23px}
QWidget#statusBar QPushButton#evidence{color:#85460c;background:#fff1db;font-weight:550}
QWidget#statusBar QPushButton#evidence:hover{background:#ffe4b8}
QWidget#viewBar{background:#fff;border-bottom:1px solid #d4deeb}
QWidget#designTools{background:$header;border-bottom:1px solid #c8ccd2}
QWidget#designTools QPushButton{padding:0 7px;font-size:13px}
QWidget#designTools QPushButton:checked{background:#dfe6ff;color:#103cf2;font-weight:550}
QWidget#designTools QComboBox{border:1px solid #d4d9df;border-radius:4px}
QWidget#viewBar QPushButton{padding:0 9px;min-height:30px;font-size:12px;color:#323d4b}
QWidget#viewBar QPushButton:checked{background:#dce5ff;color:#1646a1;border-color:transparent;font-weight:600}
QWidget#viewBar QPushButton:focus{border-color:#103cf2}
QWidget#playback{background:white;border-top:1px solid #d4deeb}
QLabel#badge{color:#195393;background:#eaf1ff;padding:4px 8px;border-radius:4px;font-size:12px;font-weight:600}
QWidget#level{background:#f0f5fd;border-bottom:1px solid #d5e2f7}
QWidget#intro{background:#ffffff;border:1px solid #d3dfed;border-radius:12px}
QLabel#hero{font-size:30px;font-weight:650;letter-spacing:-.8px}
QPushButton#resetView{background:white;border:1px solid #c8d6e7;border-radius:6px;padding:0;color:#234579}
QPushButton#resetView:hover{background:#e6f0ff}
QPushButton#resetView:checked{background:#d9e8ff;color:#153f94;border-color:#94b9f6;font-weight:600}
QPushButton#resetView:focus{border-color:#103cf2}
QPushButton#resetView:disabled{color:#697687;background:#f1f3f6;border-color:#dde2e8}
""")

def type_scale():
    """Keep explicit fonts and Qt styles in step at window creation."""
    height = G.QFontMetrics(W.QApplication.font()).height()
    return min(1.4, max(1., height / 15.))


def scaled_type(style):
    factor = type_scale()
    if factor == 1.:
        return style
    return re.sub(r"font-size:(\d+)px",lambda m:f"font-size:{round(int(m[1])*factor)}px",style)


def workspace_style():
    return scaled_type(STYLE)


# Twenty-four unit engineering glyphs, painted at display resolution.
_STROKES = {
    "terminal": ("3 4 21 4 21 20 3 20 3 4", "7 9 10 12 7 15", "13 15 17 15"),
    "reset": ("4 3 4 9 10 9", "4 9 7 5 12 3 17 4 21 8 21 15 18 19 12 21 7 19 4 16"),
    "rewind": ("4 5 4 19","19 5 8 12 19 19 19 5"),
    "previous": ("6 5 6 19","18 6 10 12 18 18"),
    "next": ("18 5 18 19","6 6 14 12 6 18"),
    "cube": ("3 7 12 2 21 7 21 17 12 22 3 17 3 7 12 12 21 7","12 12 12 22"),
    "layers": ("3 7 12 2 21 7 12 12 3 7", "3 12 12 17 21 12","3 17 12 22 21 17"),
    "spindle": ("8 2 16 2 16 12 8 12 8 2","5 12 19 12 19 15 5 15 5 12",
                 "10 15 10 19 14 21 14 15","10 16 14 18","12 20 12 22"),
    "cross": ("12 1 12 7","12 17 12 23","1 12 7 12","17 12 23 12"),
    "select": ("4 3 20 12 13 14 10 21 4 3",),
    "section": ("8 3 21 3 16 10 3 10 8 3","3 14 3 21 16 21 21 16 21 9 16 14 3 14","16 14 16 21"),
    "dimension": ("2 3 2 17","22 3 22 17","2 11 22 11","6 8 2 11 6 14","18 8 22 11 18 14"),
    "inspect": ("3 20 7 20 7 4 3 4 3 20","7 4 21 4 21 20 7 20","11 9 17 9","11 13 15 13"),
    "setup": ("12 2 22 7.5 22 16.5 12 22 2 16.5 2 7.5 12 2", "2 7.5 12 13 22 7.5", "12 13 12 22"),
    "review": ("14 4 4 4 4 20 13 20", "8 8 13 8", "8 12 10 12", "18 17 22 21"),
    "catalog": ("3 3 10 3 10 10 3 10 3 3", "14 3 21 3 21 10 14 10 14 3",
                "3 14 10 14 10 21 3 21 3 14", "14 14 21 14 21 21 14 21 14 14"),
    "mill": ("7 5 2 12 7 19", "17 5 22 12 17 19", "14 3 10 21"),
    "sketch": ("4 7 4 20 17 20", "8 16 9 12 18 3 21 6 12 15 8 16", "16 5 19 8"),
    "plate": ("2 13 12 8 22 13 12 18 2 13 2 16 12 21 22 16 22 13", "12 18 12 21",
              "12 11 12 2", "8 6 12 2 16 6"),
    "tree": ("3 4 9 4 9 9 3 9 3 4", "6 9 6 19 12 19", "6 13 12 13", "15 13 21 13", "15 19 21 19"),
    "open": ("2 18 2 5 9 5 11 8 20 8 20 11", "2 19 6 11 22 11 18 19 2 19"),
    "search": ("16 16 22 22",),
    "new": ("4 12 20 12", "12 4 12 20"),
    "inspector": ("2 4 22 4 22 20 2 20 2 4", "15 4 15 20", "18 8 19 8", "18 12 19 12"),
    "fit": ("3 9 3 3 9 3", "15 3 21 3 21 9", "3 15 3 21 9 21", "15 21 21 21 21 15"),
    "fixture": ("3 5 7 5 7 13 17 13 17 5 21 5 21 18 3 18 3 5", "6 21 18 21"),
    "motion": ("2 12 21 12", "15 6 21 12 15 18", "3 5 9 5", "3 19 9 19"),
    "machine": ("3 18 3 5 21 5 21 18 3 18", "9 5 9 18", "6 21 18 21", "13 9 17 9"),
    "cut": ("2 6 8 6 8 13 16 13 16 6 22 6 22 19 2 19 2 6", "5 15 3 17", "10 15 7 18", "16 15 13 18"),
    "library": ("3 18 21 18", "5 5 5 14", "10 3 10 14", "15 7 15 14", "20 4 20 14"),
    "save": ("4 3 17 3 21 7 21 21 3 21 3 3 4 3", "8 3 8 9 16 9 16 3", "7 21 7 14 17 14 17 21"),
    "pause": ("8 5 8 19", "16 5 16 19"),
    "play": ("6 4 20 12 6 20 6 4",),
    "compare": ("3 8 20 8 16 4", "21 16 4 16 8 20"),
    "link": ("9 15 15 9", "7 12 4 15 4 18 6 20 9 20 12 17", "12 7 15 4 18 4 20 6 20 9 17 12"),
    "close": ("5 5 19 19", "5 19 19 5"),
    "undo": ("8 5 3 10 8 15", "3 10 15 10 20 15 20 19"),
    "redo": ("16 5 21 10 16 15", "21 10 9 10 4 15 4 19"),
}
_CIRCLES = {"search": ((10, 10, 7),), "review": ((16, 14, 5),),
            "cross": ((12,12,8),(12,12,2.5)),
            "bore": ((12, 12, 9), (12, 12, 4)), "link": (), "sketch": ((4, 5, 2),)}


def icon(name, color="#465f80"):
    if name not in _STROKES and name not in _CIRCLES:
        raise ValueError("Missing glyph")
    pix = G.QPixmap(72, 72)
    pix.fill(Qt.transparent)
    painter = G.QPainter(pix)
    try:
        painter.scale(3, 3)
        painter.setRenderHint(G.QPainter.Antialiasing)
        painter.setPen(G.QPen(G.QColor(color), 1.75, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        if name == "play":
            painter.setBrush(G.QColor(color))
        for line in _STROKES.get(name, ()):
            numbers = iter(map(float, line.split()))
            points = G.QPolygonF([C.QPointF(x, y) for x, y in zip(numbers, numbers)])
            if name == "play":
                painter.drawPolygon(points)
            else:
                painter.drawPolyline(points)
        for x, y, r in _CIRCLES.get(name, ()):
            painter.drawEllipse(C.QPointF(x, y), r, r)
    finally:
        painter.end()
    pix.setDevicePixelRatio(3)
    return G.QIcon(pix)


def decorate(button, name, color="#465f80", size=16):
    button.setIcon(icon(name, color))
    button.setIconSize(C.QSize(size, size))
    return button


def drafting_surface(painter, rect):
    """Decorative screen-space stipple. Model coordinates are provided by the scale bar."""
    painter.save()
    try:
        gradient = G.QLinearGradient(rect.topLeft(), rect.bottomRight())
        gradient.setColorAt(0, G.QColor("#f4f7fc"))
        gradient.setColorAt(.65, G.QColor(PAPER))
        gradient.setColorAt(1, G.QColor("#dfe7f2"))
        painter.fillRect(rect, gradient)
        tile = G.QPixmapCache.find("qcam-draft-dot")
        if tile is None:
            tile = G.QPixmap(22, 22)
            tile.fill(Qt.transparent)
            dot = G.QPainter(tile)
            dot.fillRect(0, 0, 1, 1, G.QColor("#aabdd5"))
            dot.end()
            G.QPixmapCache.insert("qcam-draft-dot", tile)
        painter.drawTiledPixmap(rect, tile)
    finally:
        painter.restore()

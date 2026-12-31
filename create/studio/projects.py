"""Interactive examples in the desktop workspace. Edits open a separate local part."""

import sys
from pathlib import Path

from PySide6 import QtCore as C, QtGui as G, QtWidgets as W
from PySide6.QtCore import Qt

from studio import assembly_data as data
from studio.assembly_view import AssemblyView
from studio.context_panel import InContext
from studio.controls import button, icon, label, row, rule, INK, MUTED, BLUE

TITLES = {
    "inspection": "Inspection drone",
    "robot": "Handling arm",
    "field": "Field recorder",
    "orbital": "Weather satellite",
}
THUMB = (640, 394)


def font(px, bold=False):
    f = G.QFont()
    f.setPixelSize(px)
    if bold:
        f.setWeight(G.QFont.DemiBold)
    return f


class Tile(W.QPushButton):
    def __init__(self, key):
        super().__init__()
        self.name = TITLES[key]
        self.setAccessibleName("Explore " + self.name.lower())
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumSize(184, 144)
        self.setSizePolicy(W.QSizePolicy.Expanding, W.QSizePolicy.Expanding)
        w, h = THUMB
        raw = data._read(data.FOLDER, key + ".thumb", w * h * 4)
        data.check(len(raw) == w * h * 4)
        self.im = G.QImage(raw, w, h, 4 * w, G.QImage.Format_RGBA8888).copy()

    def paintEvent(self, _):
        p = G.QPainter(self)
        try:
            p.setRenderHint(G.QPainter.Antialiasing)
            p.setRenderHint(G.QPainter.SmoothPixmapTransform)
            w, h = self.width(), self.height()
            radius = 12
            area = C.QRectF(1.5, 1.5, w - 3, h - 3)
            path = G.QPainterPath()
            path.addRoundedRect(area, radius, radius)
            p.setClipPath(path)
            active = (self.underMouse() or self.hasFocus()) and self.isEnabled()
            p.fillRect(self.rect(), G.QColor("#f3f6fb"))
            view = C.QRectF(0, 0, w, h - 44)
            size = C.QSizeF(*THUMB).scaled(view.size(), Qt.KeepAspectRatio)
            box = C.QRectF(C.QPointF(), size)
            box.moveCenter(view.center())
            p.drawImage(box, self.im)
            p.fillRect(0, h - 45, w, 45, G.QColor("#ffffff"))
            p.setFont(font(15, True))
            p.setPen(G.QColor(BLUE if active else INK))
            p.drawText(C.QRect(17, h - 45, w - 55, 44), Qt.AlignLeft | Qt.AlignVCenter, self.name)
            icon("right", BLUE if active else MUTED).paint(p, w - 34, h - 31, 17, 17)
            p.setClipping(False)
            p.setPen(G.QPen(G.QColor(BLUE if active else "#d4ddeb"), 2 if active else 1))
            p.setBrush(Qt.NoBrush)
            p.drawPath(path)
        finally:
            p.end()


class Gallery(W.QWidget):
    def __init__(self, owner):
        super().__init__()
        self.setObjectName("gallery")
        self.setStyleSheet("QWidget#gallery{background:#f6f8fc;}")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.layout_main = main = row(self, (38, 30, 38, 34), 9, True)
        main.addStretch(1)
        title = row(gap=10)
        title.addWidget(label("Explore assemblies", "lead"))
        title.addStretch()
        caption = "Sketch a part" if owner.can_sketch else "Set up sketching…"
        self.manual = button(caption, owner.design, role="primary", symbol="draw")
        title.addWidget(self.manual)
        main.addLayout(title)
        main.addWidget(
            label("Orbit a concept, separate its groups or open a component in chat.", "muted", True)
        )
        main.addSpacing(8)
        box = W.QWidget()
        box.setMaximumHeight(620)
        grid = W.QGridLayout(box)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(15)
        self.tiles = {}
        for i, key in enumerate(TITLES):
            item = Tile(key)
            self.tiles[key] = item
            item.clicked.connect(lambda checked=False, k=key: owner.browse(k))
            grid.addWidget(item, *divmod(i, 2))
        main.addWidget(box, 30)
        main.addStretch(1)


class Projects(W.QWidget):
    def __init__(self, owner, renderer):
        super().__init__()
        self.owner = owner
        self.key = None
        self.live = False
        self.setObjectName("sheet")
        self.view = AssemblyView(owner, renderer)
        self.view.picked.connect(self.pick)
        self.view.frame.connect(self.show_frame)
        self.view.failed.connect(self.failed)
        self.view.built.connect(self.finish)
        self.view.moved.connect(self.clear_orientation)
        main = row(self, gap=0, vertical=True)
        head = W.QFrame()
        head.setObjectName("toolbar")
        head.setFixedHeight(58)
        band = row(head, (14, 0, 15, 0), 8)
        mark = label()
        mark.setPixmap(owner.windowIcon().pixmap(30, 30))
        band.addWidget(mark)
        band.addWidget(label("Create", "mark"))
        band.addSpacing(12)
        self.tabs = {}
        for k, title in TITLES.items():
            w = button(
                title, lambda checked=False, n=k: self.select(n), role="tab", tip="View " + title.lower()
            )
            w.setCheckable(True)
            band.addWidget(w)
            self.tabs[k] = w
        band.addStretch()
        self.back = button("Back", owner.exit_projects, symbol="chat", role="line", tip="Return to design")
        band.addWidget(self.back)
        main.addWidget(head)
        main.addWidget(rule())
        body = row(gap=0)
        main.addLayout(body, 1)
        stage = row(gap=0, vertical=True)
        body.addLayout(stage, 1)
        toolbar = W.QWidget()
        toolbar.setFixedHeight(48)
        actions = row(toolbar, (12, 0, 14, 0), 5)
        self.hero = button("Iso", self.home, symbol="cube", tip="Reset orientation and fit")
        self.top = button("Top", self.top_view)
        self.hero.setCheckable(True)
        self.top.setCheckable(True)
        self.explode = button("Explode", self.separate, tip="Animate an exploded view")
        self.explode.setCheckable(True)
        self.spread = W.QSlider(Qt.Horizontal)
        self.spread.setRange(0, 100)
        self.spread.setMinimumWidth(90)
        self.spread.setMaximumWidth(200)
        self.spread.setAccessibleName("Exploded view amount")
        self.spread.setStyleSheet("""
            QSlider{background:white;border:1px solid white;border-radius:5px;padding:0 7px}
            QSlider:focus{border-color:#335af2}
            QSlider::groove:horizontal{height:4px;background:#d7deec;border-radius:2px}
            QSlider::sub-page:horizontal{background:#2146ea;border-radius:2px}
            QSlider::handle:horizontal{background:#163fef;width:13px;margin:-5px 0;border:1px solid white;border-radius:7px}
        """)
        self.spread.valueChanged.connect(self.spreading)
        self.motion = C.QPropertyAnimation(self.spread, b"value", self)
        self.motion.setDuration(960)
        self.motion.setEasingCurve(C.QEasingCurve.InOutCubic)
        self.spread.sliderPressed.connect(self.motion.stop)
        self.percent = label("0%", "small")
        self.percent.setFixedWidth(40)
        self.fit = button("Fit", self.fit_view, symbol="fit")
        self.plus = button("Zoom in", lambda: self.zoom(1.2), symbol="add", only=True)
        self.minus = button("Zoom out", lambda: self.zoom(1 / 1.2), symbol="subtract", only=True)
        for w in (self.hero, self.top, self.explode, self.spread, self.percent):
            actions.addWidget(w)
        actions.addStretch(1)
        for w in (self.minus, self.plus, self.fit):
            actions.addWidget(w)
        stage.addWidget(toolbar)
        stage.addWidget(rule())
        self.variant = InContext(self)
        stage.addWidget(self.variant)
        stage.addWidget(self.view, 1)
        stage.addWidget(rule())
        foot = W.QFrame()
        foot.setFixedHeight(47)
        bar = row(foot, (15, 0, 15, 0), 8)
        self.count = label("", "name")
        self.status = label("", "muted")
        self.status.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Preferred)
        self.rebuild = button(
            "Rebuild",
            self.rebuild_clicked,
            role="line",
            symbol="play",
            tip="Rebuild this assembly from the local CAD source",
        )
        bar.addWidget(self.count)
        bar.addSpacing(8)
        bar.addWidget(self.status, 1)
        bar.addWidget(self.rebuild)
        stage.addWidget(foot)
        body.addWidget(rule(True))
        self.side = W.QFrame()
        self.side.setObjectName("chatPane")
        self.side.setFixedWidth(334)
        layout = row(self.side, gap=0, vertical=True)
        self.scroll = W.QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setAccessibleName("Assembly groups")
        layout.addWidget(self.scroll, 1)
        layout.addWidget(rule())
        bottom = W.QWidget()
        options = row(bottom, (17, 14, 17, 16), 9, True)
        options.addWidget(label("Editable component", "small"))
        self.part = label("", "name", True)
        options.addWidget(self.part)
        buttons = row(gap=8)
        self.only = button(
            "Isolate",
            self.show_component,
            role="line",
            symbol="target",
            tip="Show the editable component alone",
        )
        self.only.setCheckable(True)
        self.edit = button(
            "Open in chat",
            self.edit_component,
            role="primary",
            symbol="right",
            tip="Create an editable local copy in design chat",
        )
        buttons.addWidget(self.only)
        buttons.addWidget(self.edit, 1)
        options.addLayout(buttons)
        options.addWidget(label("Edits create a separate part. The concept stays unchanged.", "small", True))
        layout.addWidget(bottom)
        body.addWidget(self.side)
        self.bindings = []
        for key, slot in [
            ("Escape", self.escape),
            ("1", self.home),
            ("2", self.top_view),
            ("E", self.separate),
        ]:
            binding = G.QShortcut(G.QKeySequence(key), self)
            binding.setContext(Qt.WidgetWithChildrenShortcut)
            binding.activated.connect(slot)
            self.bindings.append(binding)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.side.setFixedWidth(max(320, min(383, round(self.width() * 0.26))))

    def select(self, key, rebuild=False):
        self.motion.stop()
        self.variant.clear()
        self.edit.setText("Open in chat")
        self.edit.setAccessibleName("Open in chat")
        self.edit.setToolTip("Create an editable local copy in design chat")
        self.key = key
        self.live = rebuild
        self.spread.setValue(0)
        self.side.setEnabled(True)
        self.rebuild.setEnabled(True)
        self.spread.setEnabled(True)
        self.explode.setEnabled(True)
        self.only.setText("Isolate")
        self.view.start(key, rebuild)
        if self.view.problem:
            return
        for k, tab in self.tabs.items():
            tab.setChecked(key == k)
        self.hero.setChecked(True)
        self.top.setChecked(False)
        self.explode.setChecked(False)
        self.only.setChecked(False)
        meta = self.view.meta
        index = meta["editable"]["id"]
        self.part.setText(meta["bodies"][index]["name"])
        self.request = data.component_request(meta["editable"]["spec"])
        self.groups = []
        page = W.QWidget()
        page.setObjectName("rows")
        col = row(page, (17, 13, 17, 10), 3, True)
        col.addWidget(self.variant.summary())
        col.addWidget(label(TITLES[key], "lead"))
        col.addWidget(label("Concept assembly   ·   " + str(len(meta["groups"])) + " groups", "muted"))
        col.addSpacing(6)
        col.addWidget(rule())
        col.addSpacing(4)
        self.solo = button("Isolate group", self.isolate, role="line", tip="Isolate selected group")
        self.solo.setCheckable(True)
        for j, g in enumerate(["All groups", *meta["groups"]]):
            count = sum(1 for b in meta["bodies"] if j == 0 or b["group"] + 1 == j)
            w = button(g, lambda checked=False, i=j: self.pick(i), role="layer", tip=f"{g}, {count} solids")
            w.setCheckable(True)
            w.setChecked(not j)
            content = row(w, (11, 0, 11, 0), 6)
            content.addStretch()
            number = label(str(count), "small")
            number.setAttribute(Qt.WA_TransparentForMouseEvents, True)
            content.addWidget(number)
            col.addWidget(w)
            self.groups.append(w)
        col.addWidget(self.solo)
        self.solo.setEnabled(False)
        col.addStretch(1)
        self.scroll.setWidget(page)
        self.scroll.verticalScrollBar().setValue(0)
        self.set_state(rebuild)
        self.show_frame(0 if rebuild else len(meta["bodies"]))
        self.view.setFocus(Qt.OtherFocusReason)

    def set_state(self, live):
        self.live = live
        self.scroll.setEnabled(not live)
        self.only.setEnabled(not live)
        self.edit.setEnabled(not live)
        self.rebuild.setText("Cancel" if live else "Rebuild")
        self.rebuild.setAccessibleName("Cancel rebuild" if live else "Rebuild assembly")
        self.rebuild.setIcon(icon("stop" if live else "play"))
        self.rebuild.setToolTip(
            "Stop and restore the packaged assembly" if live else "Rebuild each solid from local source"
        )
        self.rebuild.setVisible(self.owner.worker_python != Path(sys.executable))
        self.status.setText("Building from local source…" if live else "Drag to orbit   ·   Select a group")

    def show_frame(self, n):
        if self.live:
            self.count.setText(f"{n} / {len(self.view.meta['bodies'])} solids")
            if n:
                record = self.view.meta["bodies"][n - 1]
                self.status.setText(record["name"])
        elif self.view.camera and self.view.camera.peer:
            self.count.setText("Shared volume" if self.view.camera.witness else "2 solids")
        else:
            self.count.setText(f"{n} solids")

    def failed(self):
        self.set_state(False)
        self.status.setText("Couldn’t open this concept.")
        self.count.clear()
        self.side.setEnabled(False)
        self.rebuild.setEnabled(False)

    def finish(self, ok):
        self.set_state(False)
        if ok:
            self.show_frame(self.view.count)
        self.status.setText(
            "Rebuilt   ·   Geometry matches" if ok else "Rebuild stopped   ·   Showing saved assembly"
        )

    def rebuild_clicked(self):
        if self.live:
            self.select(self.key)
            self.status.setText("Cancelled   ·   Showing saved assembly")
        else:
            self.select(self.key, True)

    def pick(self, k):
        if self.live or self.view.problem:
            return
        self.variant.unpair()
        self.view.camera.pick(k)
        for i, w in enumerate(self.groups):
            w.setChecked(i == k)
        self.solo.setChecked(False)
        self.solo.setEnabled(k > 0)
        self.only.setText("Isolate")
        self.only.setChecked(False)
        self.spread.setEnabled(True)
        self.explode.setEnabled(True)
        self.scroll.ensureWidgetVisible(self.groups[k])
        self.view.redraw()

    def isolate(self):
        camera = self.view.camera
        camera.solo(self.solo.isChecked())
        self.only.setChecked(False)
        self.view.redraw()

    def show_component(self):
        self.variant.unpair()
        if self.only.isChecked():
            self.motion.stop()
            self.view.camera.detail()
            self.solo.setChecked(False)
            self.solo.setEnabled(False)
            self.spread.setEnabled(False)
            self.explode.setEnabled(False)
            for i, w in enumerate(self.groups):
                w.setChecked(i == self.view.camera.selected)
            self.only.setText("Show all")
            self.home()
        else:
            self.pick(0)
            self.home()

    def edit_component(self):
        if self.variant.isVisible():
            self.owner.exit_projects()
        elif not self.live and not self.view.problem:
            self.owner.edit_component(self.request)

    def escape(self):
        if self.live:
            self.rebuild_clicked()
        elif self.view.camera and (self.view.camera.focus_part or self.view.camera.isolated):
            self.pick(0)
            self.home()
        else:
            self.owner.exit_projects()

    def home(self):
        if self.view.camera:
            self.view.camera.home()
            self.hero.setChecked(True)
            self.top.setChecked(False)
            self.view.redraw()

    def top_view(self):
        if self.view.camera:
            self.view.camera.reset("Top")
            self.hero.setChecked(False)
            self.top.setChecked(True)
            self.view.redraw()

    def clear_orientation(self):
        self.hero.setChecked(False)
        self.top.setChecked(False)

    def fit_view(self):
        if self.view.camera:
            self.view.camera.fit()
            self.view.redraw()

    def zoom(self, factor):
        if self.view.camera:
            self.view.camera.magnify(factor)
            self.view.redraw(True)

    def separate(self):
        if not self.explode.isEnabled():
            return
        self.motion.stop()
        current = self.spread.value()
        self.motion.setStartValue(current)
        self.motion.setEndValue(0 if current >= 50 else 100)
        self.motion.start()

    def spreading(self, n):
        self.percent.setText(f"{n}%")
        self.explode.setChecked(n > 0)
        if self.variant.report:
            self.variant.present()
        if self.view.camera:
            self.view.camera.spread = n / 100.0
            self.view.redraw(n not in (0, 100))

    def shutdown(self):
        self.motion.stop()
        self.view.shutdown()
        self.variant.clear()

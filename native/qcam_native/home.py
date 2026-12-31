"""Open a local document or resume an independent draft."""
from collections import Counter
from html import escape
from pathlib import Path
from .qt_compat import Qt, QtCore as C, QtWidgets as W
from .setup_widgets import action, box, geometry_icon, label, rule
from .studio import decorate, drafting_surface
from .design import PLATE
from .qt_compat import QtGui as G


def reader_guidance():
    """The app host supplies its configured reader path explicitly."""
    if Path(__file__).parts[-5:] == ("Contents", "Resources", "App", "qcam_native", "home.py"):
        return ("Restore the separate STEP reader at the location configured for this app, "
                "then reopen Create Mill. If the reader moved, rebuild the app with its new location.")
    return ("Set QCAM_READER_PYTHON to the absolute path of your reader Python. "
            "Use the version in requirements-reader.txt, run launch.py --check and reopen Create Mill.")


class DraftRow(W.QPushButton):
    """A single focusable review, including its own pin and pending-save status."""

    def __init__(self, entry, window, duplicate):
        super().__init__()
        self.entry=entry
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(W.QSizePolicy.Ignored,W.QSizePolicy.Fixed)
        self.setStyleSheet("QPushButton {min-height:84px;max-height:84px;padding:0}"
                           "QPushButton:hover {background:#f4f5f6}")
        row=box(self,True,(12,8,14,8),14)
        icon=label()
        icon.setPixmap(geometry_icon("part").pixmap(22,22))
        row.addWidget(icon)
        text=box(spacing=3)
        row.addLayout(text,1)
        self.lines=[]
        for value,style in [(entry.title,"heading"),(entry.note,""),(entry.item,"muted")]:
            if value:
                line=label("",style)
                line.setSizePolicy(W.QSizePolicy.Ignored,W.QSizePolicy.Preferred)
                text.addWidget(line)
                self.lines.append((line,value))
        when=C.QDateTime.fromMSecsSinceEpoch(entry.identity[0][3]//1000000)
        status={"pending":"Check save","absent":"No file saved","conflict":"Name in use"}.get(entry.status)
        stamp=when.toString("MMM d, HH:mm")
        details=box(spacing=4)
        row.addLayout(details)
        for hint in (status,stamp,entry.slot[:6].upper() if duplicate else None):
            if hint:
                meta=label(hint,"muted")
                meta.setAlignment(Qt.AlignRight)
                if hint==status:
                    meta.setStyleSheet("color:#96530e;font-weight:500")
                details.addWidget(meta)
        arrow=label("›","muted")
        arrow.setStyleSheet("font-size:19px")
        row.addWidget(arrow)
        for field in self.findChildren(W.QLabel):
            field.setAttribute(Qt.WA_TransparentForMouseEvents)
        name="   ".join(s for s in (entry.title,entry.note,entry.item,status,stamp,entry.slot[:6]) if s)
        self.setAccessibleName("Resume "+name)
        self.setToolTip("<qt>"+escape(name)+"<br>STEP "+entry.source[5:17]+"</qt>")
        self.clicked.connect(lambda:window.resume_interrupted(entry))

    def resizeEvent(self,event):
        super().resizeEvent(event)
        self.layout().activate()
        for line,value in self.lines:
            elide=Qt.ElideMiddle if line.objectName()=="heading" else Qt.ElideRight
            line.setText(line.fontMetrics().elidedText(value,elide,line.width()))

    def keyPressEvent(self,event):
        if event.key() in (Qt.Key_Return,Qt.Key_Enter):
            self.click()
        elif event.key() in (Qt.Key_Up,Qt.Key_Down):
            rows=self.parentWidget().findChildren(DraftRow)
            index=rows.index(self)+(1 if event.key()==Qt.Key_Down else -1)
            if 0<=index<len(rows):
                rows[index].setFocus(Qt.TabFocusReason)
        else:
            super().keyPressEvent(event)


def part_mark():
    """An open drawing glyph, independent of any file or model geometry."""
    pix = G.QPixmap(152 * 3, 104 * 3)
    pix.setDevicePixelRatio(3)
    pix.fill(Qt.transparent)
    p = G.QPainter(pix)
    try:
        p.setRenderHint(G.QPainter.Antialiasing)
        p.setPen(G.QPen(G.QColor("#9db3df"), 1, Qt.DashLine))
        for a,b,x,y in ((10,39,99,85),(53,6,141,52),(10,50,96,7),(55,88,141,43)):
            p.drawLine(a,b,x,y)
        # The two drafting axes use the same foreshortening.
        transform = G.QTransform(1,.5,-1,.5,62,12)
        outline = G.QPainterPath()
        outline.addRoundedRect(C.QRectF(0,0,74,46),7,7)
        for x,y in ((11,11),(63,11),(11,35),(63,35)):
            outline.addEllipse(C.QPointF(x,y),4,4)
        outline.addRoundedRect(C.QRectF(22,15,30,16),8,8)
        top = transform.map(outline)
        for depth in range(12,0,-1):
            p.setBrush(G.QColor("#c1d1fa"))
            p.setPen(G.QPen(G.QColor("#496aca" if depth==12 else "#c1d1fa"),1.25))
            p.drawPath(top.translated(0,depth))
        p.setPen(G.QPen(G.QColor(PLATE.primary),1.45))
        p.setBrush(G.QColor("#f9fbff"))
        p.drawPath(top)
        for x,y in ((11,11),(63,35)):
            center = transform.map(C.QPointF(x,y))
            p.setPen(G.QPen(G.QColor("#6a8ce2"),.9))
            p.drawLine(center-C.QPointF(7,0),center+C.QPointF(7,0))
            p.drawLine(center-C.QPointF(0,5),center+C.QPointF(0,5))
    finally:
        p.end()
    return pix


class Home(W.QWidget):

    def __init__(self, window):
        super().__init__()
        self.host = window
        self.setObjectName("paper")
        if not window.reader:
            self.reader_help(window)
            return
        self.split=split=box(self,True,spacing=0)
        split.addStretch(1)
        from .navigation import key
        menu=W.QWidget()
        menu.setFixedWidth(464)
        self.menu=col=box(menu,margins=(20,16,20,16),spacing=8)
        col.addStretch(9)
        mark=label()
        mark.setPixmap(part_mark())
        col.addWidget(mark,0,Qt.AlignHCenter)
        col.addWidget(label("Open a part","hero"),0,Qt.AlignHCenter)
        self.drop_hint="Drop a STEP file, DXF drawing or Create Mill project here."
        self.hint=label(self.drop_hint)
        col.addWidget(self.hint,0,Qt.AlignHCenter)
        col.addSpacing(12)
        shortcut=key("Ctrl+O")
        window.home_open=decorate(action("Open file…     "+shortcut,window.choose_open,"main",
                                        "Open a local file   "+shortcut), "open", "#ffffff",18)
        window.home_open.setStyleSheet("min-height:38px")
        window.home_open.setMinimumWidth(198)
        col.addWidget(window.home_open,0,Qt.AlignHCenter)
        options=box(horizontal=True,spacing=3)
        window.home_folder=decorate(action("Review folder…",window.open_folder_dialog,
                                           tip="Open a review folder"),"review")
        options.addWidget(window.home_folder)
        self.setup=decorate(action("CAM setup",self.toggle_setup,
                                  tip="Connect a Fusion library for automatic CAM"),"library")
        self.setup.setCheckable(True)
        options.addWidget(self.setup)
        col.addLayout(options)
        options.setAlignment(Qt.AlignHCenter)
        self.optional=W.QWidget()
        self.optional.hide()
        group=box(self.optional,margins=(12,4,12,0),spacing=6)
        group.addWidget(rule())
        note=label("Connect a Fusion tool library to simulate supported features when you open a part.","muted",True)
        note.setAlignment(Qt.AlignCenter)
        group.addWidget(note)
        self.library=decorate(action("Connect Fusion library…",window.simulation.choose,"line"),"library")
        group.addWidget(self.library)
        self.startup=action("Startup library…",window.simulation.manage_startup,
                            tip="Choose whether to reconnect a verified library on launch")
        self.startup.setVisible(window.simulation.memory is not None)
        group.addWidget(self.startup)
        col.addWidget(self.optional)
        col.addStretch(11)
        split.addWidget(menu)
        self.divider=rule(True)
        split.addWidget(self.divider)
        self.rows=[]
        self.drafts=W.QWidget()
        self.drafts.setObjectName("paper")
        self.drafts.hide()
        self.divider.hide()
        split.addWidget(self.drafts,1)
        panel=box(self.drafts,margins=(32,32,32,24),spacing=12)
        heading=box(horizontal=True)
        heading.addWidget(label("Local drafts","big"),1)
        heading.addWidget(action("Refresh",self.refresh_drafts,tip="Refresh the local draft list"))
        panel.addLayout(heading)
        self.warning=label("","message",True)
        panel.addWidget(self.warning)
        self.listing=W.QScrollArea()
        self.listing.setWidgetResizable(True)
        self.listing.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.listing.setAccessibleName("Unfinished reviews")
        panel.addWidget(self.listing,1)
        split.addStretch(1)

    def dragging(self, active):
        self.hint.setText("Release to open this file" if active else self.drop_hint)
        self.hint.setStyleSheet(PLATE.style("color:$primary;font-weight:600") if active else "")
        self.update()

    def toggle_setup(self):
        self.optional.setVisible(self.setup.isChecked())

    def reveal_setup(self):
        self.setup.setChecked(True)
        self.toggle_setup()

    def paintEvent(self, event):
        painter = G.QPainter(self)
        try:
            drafting_surface(painter, self.rect())
            if self.host.reader and self.hint.text()!=self.drop_hint:
                painter.setPen(G.QPen(G.QColor(PLATE.indicator), 2, Qt.DashLine))
                painter.drawRoundedRect(self.rect().adjusted(12,12,-12,-12),8,8)
        finally:
            painter.end()

    def refresh_drafts(self):
        if not self.host.shelf or not self.host.reader:
            return
        try:
            entries,unavailable=self.host.shelf.scan()
            warning="Some drafts could not be read. Their files were kept." if unavailable else ""
        except (ValueError,OSError,RuntimeError):
            entries=[]
            warning="Cannot read local drafts. Check the folder and its permissions."
        show=bool(warning or entries)
        self.split.setStretch(0,0 if show else 1)
        self.split.setStretch(4,0 if show else 1)
        self.divider.setVisible(show)
        self.drafts.setVisible(show)
        self.warning.setText(warning)
        self.warning.setVisible(bool(warning))
        self.rows=[]
        content=W.QWidget()
        layout=box(content,spacing=4)
        titles=Counter(entry.title for entry in entries)
        for entry in entries:
            row=DraftRow(entry,self.host,titles[entry.title]>1)
            layout.addWidget(rule())
            layout.addWidget(row)
            self.rows.append(row)
        layout.addStretch()
        old=self.listing.takeWidget()
        if old:
            old.deleteLater()
        self.listing.setWidget(content)

    def focus_start(self):
        if self.host.reader and self.rows:
            self.rows[0].setFocus(Qt.TabFocusReason)
        else:
            self.host.home_open.setFocus()

    def reader_help(self, window):
        layout = box(self, True)
        layout.addStretch()
        pane = W.QWidget()
        pane.setFixedWidth(460)
        layout.addWidget(pane)
        layout.addStretch()
        column = box(pane, spacing=12)
        column.addStretch(4)
        column.addWidget(label("Connect the CAD reader", "big"))
        self.reason = label(window.reader_issue or "The local CAD reader is unavailable.", "muted", True)
        column.addWidget(self.reason)
        column.addSpacing(6)
        self.details = label(reader_guidance(), "", True)
        self.details.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        column.addWidget(self.details)
        column.addSpacing(12)
        column.addWidget(rule())
        column.addSpacing(8)
        column.addWidget(label("You can still open and edit local inventory.", "muted", True))
        window.home_open = action("Open inventory", lambda: window.switch("catalog"), "main")
        column.addWidget(window.home_open, 0, Qt.AlignLeft)
        column.addStretch(5)

    def showEvent(self,event):
        super().showEvent(event)
        self.refresh_drafts()
        self.focus_start()

"""Jump among exact comment-delimited ranges in two published records."""
from dataclasses import replace

from qcam_core.mill_landmarks import landmarks
from .qt_compat import Qt, QtCore as C, QtGui as G, QtWidgets as W, QShortcut
from .setup_widgets import action, box, label
from .mill_controls import ContextLabel, toggle


class Landmarks(W.QWidget):
    def __init__(self, player):
        super().__init__()
        self.player=player
        self.setObjectName("strip")
        row=box(self,True,(10,5,10,5),7)
        row.addWidget(label("JUMP TO","eyebrow"))
        self.kind=W.QComboBox()
        self.kind.setAccessibleName("Published marker type")
        self.kind.setMinimumWidth(106)
        self.previous=action("‹",lambda:self.jump(-1),"line","Previous marker   Shift+F8")
        self.next=action("›",lambda:self.jump(1),"line","Next marker   F8")
        self.target=W.QComboBox()
        self.target.setAccessibleName("Published pass or operation")
        self.target.setSizeAdjustPolicy(W.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.target.setMinimumWidth(322)
        self.target.setMaximumWidth(480)
        self.kind.currentIndexChanged.connect(self._choose_kind)
        self.target.currentIndexChanged.connect(self._choose)
        # Activation of the already selected item returns to its start.
        self.target.activated.connect(self._choose)
        for button in (self.previous,self.next):
            button.setFixedWidth(34)
        row.addWidget(self.kind)
        row.addWidget(self.previous)
        row.addWidget(self.target,3)
        row.addWidget(self.next)
        self.position=ContextLabel("","muted",Qt.ElideRight)
        row.addWidget(self.position,2)
        self.isolate=toggle("Isolate",self._toggle,False,
                            "Fit just this range. Moving outside marked ranges restores all paths.")
        row.addWidget(self.isolate)
        self.partner=action("Other plane",self.counterpart,"line",
                            "Same local motion in the other published plane")
        row.addWidget(self.partner)
        self.shortcuts=[]
        for key,step in (("F8",1),("Shift+F8",-1)):
            shortcut=QShortcut(G.QKeySequence(key),player)
            shortcut.setContext(Qt.WidgetWithChildrenShortcut)
            shortcut.activated.connect(lambda s=step:self.jump(s))
            self.shortcuts.append(shortcut)
        self.release()

    def release(self):
        self.hide()
        self.all=self.items=()
        self.other=None
        self.framed=None
        self.isolate.setChecked(False)
        self._active(False)
        with C.QSignalBlocker(self.kind), C.QSignalBlocker(self.target):
            self.kind.clear()
            self.target.clear()

    def _active(self,active):
        for shortcut in self.shortcuts:
            shortcut.setEnabled(active)
        self.setVisible(active)

    def load(self,study,raw):
        ref=study.reference
        if (study.working is not study.original or not ref or raw is None or
                ref.pair.path not in ("cam-nisley/cam.ngc","inside-corners/test.ngc")):
            return
        self.all=landmarks(study.original.review.sha256,raw)
        corners=self.all[0].kind=="contour"
        with C.QSignalBlocker(self.kind):
            for k in (("contour",) if corners else ("operation","level","radius")):
                self.kind.addItem(k.title(),k)
            self.kind.setCurrentIndex(0 if corners else 1)
        self.kind.setEnabled(not corners)
        self.target.setMinimumWidth(164 if corners else 322)
        self.target.setMaximumWidth(240 if corners else 480)
        self.partner.setVisible(corners)
        self._choose_kind()

    def show_record(self,active):
        self.framed=None
        if not active:
            self.isolate.setChecked(False)
        self._active(bool(active and self.all))

    def _toggle(self):
        self.player.pause()
        self.player._refresh()
        self.player.view.setFocus()

    def _frame(self,active):
        # Preserve original row indices. This only changes the drawing. Playback
        # and timeline positions always belong to the entire published record.
        self.isolate.setEnabled(active is not None)
        if active is None:
            self.isolate.setChecked(False)
        chosen=active if self.isolate.isChecked() else None
        if chosen==self.framed:
            return
        self.framed=chosen
        view=self.player.view
        plot=self.player.study.reference_plot
        if chosen:
            selected=tuple(s for s in plot.segments if chosen.first<=s.index<chosen.stop)
            points=[p for segment in selected for p in segment.points]
            bounds=tuple(tuple(op(x) for x in zip(*points)) for op in (min,max))
            plot=replace(plot,segments=selected,bounds=bounds,endpoint_count=len(selected))
        view.bind(plot,keep_view=True)
        view.view("Fit")

    def _choose_kind(self):
        self.player.pause()
        kind=self.kind.currentData()
        self.items=tuple(r for r in self.all if r.kind==kind)
        with C.QSignalBlocker(self.target):
            self.target.clear()
            self.target.setPlaceholderText("Outside a marked range")
            for i,mark in enumerate(self.items):
                self.target.addItem(f"{i+1}   {mark.label}",mark.first)
                self.target.setItemData(i,f"Comment row {mark.marker} · {mark.stop-mark.first} motions",
                                        Qt.ToolTipRole)
        if self.player.ref_mode and self.player.events:
            self.player._refresh()

    def _choose(self,i):
        if self.player.ref_mode and 0<=i<len(self.items):
            self.player.seek(self.items[i].first)

    def follow(self,index):
        if not self.items:
            return
        current=next((i for i,r in enumerate(self.items) if r.first<=index<r.stop),-1)
        with C.QSignalBlocker(self.target):
            self.target.setCurrentIndex(current)
        self.previous.setEnabled(index>self.items[0].first)
        self.next.setEnabled(index<self.items[-1].first)
        self._frame(self.items[current] if current>=0 else None)
        self.other=None
        if current<0:
            text="No marker assigned to this motion"
            tip="Entry, exit and transition moves keep their own record rows."
        else:
            r=self.items[current]
            offset=index-r.first
            text=f"Comment {r.marker}   ·   Motion {offset+1} of {r.stop-r.first}"
            tip="Published comment row and position within its range. No source line inferred."
            if r.kind=="radius":
                tip+=" Includes moves after the marked arc until the next radius or level end."
            if r.partner is not None:
                self.other=r.partner+offset
                motion=self.player.events[self.other]
                plane="XY" if motion.plane=="G17" else "ZX"
                self.partner.setText(f"Match {plane}   ·   Row {motion.record}")
                tip+=" The paired plane agrees in local coordinates, arc centers and turns."
        self.partner.setEnabled(self.other is not None)
        self.position.setText(text)
        self.position.setToolTip(text+"\n"+tip)
        self.position.setAccessibleDescription(tip)
        self.target.setToolTip(self.target.currentText() or text)

    def jump(self,step):
        if not self.player.ref_mode or self.isHidden():
            return
        items=self.items if step>0 else reversed(self.items)
        for r in items:
            if (r.first-self.player.index)*step>0:
                self.player.seek(r.first)
                self.player.view.setFocus()
                return

    def counterpart(self):
        if self.other is not None and self.player.ref_mode and not self.isHidden():
            align=any(self.player.cameras[k].isChecked() for k in ("XY","XZ"))
            self.player.seek(self.other)
            if align:
                move=self.player.events[self.player.index]
                self.player.view.view("XY" if move.plane=="G17" else "XZ")
            self.player.view.setFocus()

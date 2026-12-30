"""Playback policy is private to a view. Evidence survives every filter change."""
from qcam_core.mill_stops import Playback
from .qt_compat import Qt, QtCore as C, QtGui as G, QtWidgets as W, QShortcut
from .setup_widgets import action, box, label, rule, WorkspaceDialog
from .mill_controls import toggle


GROUPS = (
    ("warnings","Warnings",(("unknown_start","Unknown approach"),("radius_mismatch","Unequal radii"))),
    ("changes","State changes",(("units","Units"),("plane","Plane"),("distance","Distance mode"),
                              ("retract","Retract mode"),("motion","Motion mode"),("feed_mm_min","Feed"),
                              ("tool","Tool"),("spindle","Spindle"))),
    ("kinds","Event types",(("rapid","Rapid"),("feed","Linear feed"),("arc","Arc feed"),
                            ("state","State"),("end","End marker"))),
)
REASON = {"blocker":"First unassessed line","breakpoint":"Breakpoint"}
for group,_,options in GROUPS:
    for key,title in options:
        REASON[group[:-1]+"."+key] = title+(" changed" if group=="changes" else "")


def describe(stop):
    return "   ·   ".join(REASON[r] for r in stop.reasons)


class Choice:
    def __init__(self,review,snapshot):
        self.playback = Playback(review,snapshot.data,revision=review.revision)
        self.filters = dict(kinds=(), changes=(), breakpoints=(),
                            warnings=("unknown_start","radius_mismatch"))

    def set(self, key, options):
        fresh = {**self.filters,key:tuple(sorted(options))}
        self.playback.configure(**fresh)
        self.filters = fresh

    def toggle(self,key,option):
        self.set(key,set(self.filters[key])^{option})


class Stops:
    def __init__(self,p):
        self.p = p
        self.by_view = {}
        self.choice = None
        self.options = action("Stops",self.dialog,"line","Breakpoints, warning settings and issue list")
        self.mark = toggle("Mark",self.toggle,False,"Pause at every visit to this line (F9)")
        self.previous = action("‹",lambda:self.jump(-1),"line","Previous stop (Shift+F8)")
        self.next = action("›",lambda:self.jump(1),"line","Next stop (F8)")
        for button in (self.previous, self.next):
            button.setMinimumWidth(32)
        self.shortcuts = []
        for name,run in (("F9",self.toggle),("F8",lambda:self.jump(1)),("Shift+F8",lambda:self.jump(-1))):
            key=QShortcut(G.QKeySequence(name),p)
            key.setContext(Qt.WidgetWithChildrenShortcut)
            key.activated.connect(run)
            self.shortcuts.append(key)
        self.widgets = self.mark,self.previous,self.options,self.next
        p.lines.mark_requested.connect(self.toggle)

    def release(self):
        for choice in self.by_view.values():
            choice.playback.close()
        self.choice = None
        self.by_view.clear()

    @property
    def playback(self):
        return self.choice.playback if self.choice else None

    def bind(self,name,review,snapshot):
        if name=="record":
            self.choice = None
        else:
            if name not in self.by_view:
                self.by_view[name] = Choice(review,snapshot)
            self.choice = self.by_view[name]
        for button in self.widgets:
            button.setVisible(bool(self.choice))
        for shortcut in self.shortcuts:
            shortcut.setEnabled(bool(self.choice))
        self.update()

    def update(self):
        if not self.choice:
            return
        b = self.playback
        lines = self.p.lines
        lines.records.breakpoints = frozenset(self.choice.filters["breakpoints"])
        lines.viewport().update()
        caption = f"Stops  {len(b.stops):,}"
        self.options.setText(caption)
        # A filter can expand a single stop into thousands without a resize.
        # Reserve the line button's side insets before the next frame.
        self.options.setMinimumWidth(self.options.fontMetrics().horizontalAdvance(caption) + 24)
        self.options.setToolTip(f"{len(b.issues)} issues retained. {len(b.unavailable)} lines have no stop.")
        self.p.track.set_pauses(tuple(s.index for s in b.stops if s.index is not None))

    def toggle(self, number=None):
        if not self.choice:
            return
        self.p.pause()
        self.choice.toggle("breakpoints",self.p.line if number is None else number)
        self.update()
        self.p._refresh()

    def cursor(self):
        if self.p.problem and self.p.line>=self.p.problem.line:
            return len(self.p.events)
        return self.p.index

    def describe_selection(self):
        if not self.choice:
            return ""
        cursor = self.cursor()
        b = self.playback
        self.previous.setEnabled(b.jump(cursor,-1) is not None)
        self.next.setEnabled(b.jump(cursor) is not None)
        self.mark.setChecked(self.p.line in self.p.lines.records.breakpoints)
        if self.p.line in b.unavailable:
            return "This marked line has no assessed visit."
        if not 0<=cursor<len(self.p.events):
            return ""
        stop = b.at(cursor)
        if stop.line==self.p.line and stop.reasons:
            return describe(stop)
        return ""

    def jump(self,direction):
        if self.choice:
            self.p.pause()
            self.go(self.playback.jump(self.cursor(),direction))

    def go(self,stop):
        if not stop:
            return
        if stop.index is None:
            self.p.blocker()
        else:
            self.p.seek(stop.index)
        self.p.view.setFocus()

    def dialog(self):
        if not self.choice:
            return
        self.p.pause()
        dialog=PauseDialog(self.p,self.choice)
        dialog.exec()
        self.update()
        self.p._refresh()
        self.go(dialog.destination)
        dialog.deleteLater()


class Matches(C.QAbstractListModel):
    def __init__(self,parent):
        super().__init__(parent)
        self.rows = ()

    def bind(self,items):
        self.beginResetModel()
        self.rows = items
        self.endResetModel()

    def rowCount(self,parent=C.QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def data(self,index,role=Qt.DisplayRole):
        if not index.isValid() or not 0<=index.row()<len(self.rows):
            return None
        item = self.rows[index.row()]
        if role==Qt.SizeHintRole:
            return C.QSize(70,33)
        if role==Qt.ForegroundRole and item.index is None:
            return G.QColor("#a13b1d")
        if role in (Qt.DisplayRole,Qt.AccessibleTextRole,Qt.ToolTipRole):
            if item.index is None:
                return f"L{item.line:,}    ·    First unassessed line"
            if hasattr(item,"code"):
                text=REASON["warning."+item.code]
            else:
                text=describe(item)
                if "breakpoint" in item.reasons:
                    text = f"Visit {item.occurrence}   ·   "+text
            return f"L{item.line:,}    ·    Event {item.index+1:,}    /    {text}"


class PauseDialog(WorkspaceDialog):
    def __init__(self,player,choice):
        owner=player.window()
        super().__init__(owner)
        self.setWindowTitle("Playback stops")
        self.resize(min(868,owner.width()-40),min(677,owner.height()-38))
        self.choice = choice
        self.destination = None
        col=box(self,margins=(19,15,19,14),spacing=9)
        top=box(horizontal=True)
        top.addWidget(label("Playback stops","big"))
        top.addStretch()
        self.done_button=action("Done",self.accept,"line")
        top.addWidget(self.done_button)
        col.addLayout(top)
        self.summary=label("","muted",True)
        col.addWidget(self.summary)
        col.addWidget(rule())
        row=box(horizontal=True,spacing=15)
        filters=box(spacing=9)
        grid=W.QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(8)
        self.selectors={}
        at=0
        for key,title,items in GROUPS:
            grid.addWidget(label(title.upper(),"eyebrow"),at,0,1,2)
            at+=1
            for i,(value,text) in enumerate(items):
                option=W.QCheckBox(text)
                option.setChecked(value in choice.filters[key])
                option.clicked.connect(lambda _,k=key,v=value:self.check(k,v))
                grid.addWidget(option,at+i//2,i%2)
                self.selectors[value]=option
            at+=(len(items)+1)//2
        filters.addLayout(grid)
        filters.addStretch()
        self.marked=label("","muted",True)
        filters.addWidget(self.marked)
        buttons=box(horizontal=True,spacing=6)
        self.at_line=W.QSpinBox()
        self.at_line.setAccessibleName("Source line to mark")
        self.at_line.setRange(1,choice.playback.coverage.total_lines)
        self.at_line.setValue(player.line)
        self.at_line.setPrefix("L ")
        self.at_line.valueChanged.connect(self.rename)
        buttons.addWidget(self.at_line,1)
        self.marker=action("Mark",self.mark,"line")
        buttons.addWidget(self.marker)
        self.clear=action("Clear",self.remove,"line","Clear all line breakpoints")
        buttons.addWidget(self.clear)
        filters.addLayout(buttons)
        row.addLayout(filters,2)
        row.addWidget(rule(True))
        right=box(spacing=8)
        self.tabs=W.QTabBar()
        self.tabs.setAccessibleName("Playback stops or all issues")
        self.tabs.addTab("Stops")
        self.tabs.addTab("All issues")
        self.tabs.currentChanged.connect(self.refresh)
        right.addWidget(self.tabs)
        self.items=W.QListView()
        self.items.setAccessibleName("Ordered source stops")
        self.items.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
        self.items.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.items.setUniformItemSizes(True)
        self.listing=Matches(self)
        self.items.setModel(self.listing)
        self.items.activated.connect(self.go)
        right.addWidget(self.items,1)
        self.note=label("","muted",True)
        right.addWidget(self.note)
        self.jump=action("Go to selection",self.go,"main")
        right.addWidget(self.jump)
        row.addLayout(right,3)
        col.addLayout(row,1)
        col.addWidget(rule())
        col.addWidget(label("Changes apply to this view until reassessment. F9 marks a line. "
                            "F8 finds the next stop. Shift-F8 goes back.","muted",True))
        self.refresh()

    def rename(self):
        on=self.at_line.value() in self.choice.filters["breakpoints"]
        self.marker.setText("Unmark" if on else "Mark")
        self.marker.setAccessibleName(self.marker.text()+" the indicated source line")

    def mark(self):
        self.check("breakpoints",self.at_line.value())

    def remove(self):
        self.choice.set("breakpoints",())
        self.refresh()

    def check(self,key,value):
        self.choice.toggle(key,value)
        self.refresh()

    def refresh(self):
        b=self.choice.playback
        self.rename()
        self.tabs.setTabText(0,f"Stops   {len(b.stops):,}")
        self.tabs.setTabText(1,f"All issues   {len(b.issues):,}")
        unknown = b.coverage.unknown
        if unknown:
            self.summary.setText(f"Unassessed   L{unknown[0]:,}–{unknown[1]:,}. Playback always stops at "
                                 f"L{unknown[0]:,}. The last assessed frame is separate.")
        else:
            self.summary.setText("Choose what pauses playback. Issue history and the review receipt are unchanged.")
        marks=self.choice.filters["breakpoints"]
        self.clear.setEnabled(bool(marks))
        text = f"Marked lines   {len(marks):,}"
        if b.unavailable:
            text += "\nNo assessed visit   " + ", ".join(f"L{n}" for n in b.unavailable[:3])
            if len(b.unavailable)>3:
                text+=f"  +{len(b.unavailable)-3}"
        self.marked.setText(text)
        self.listing.bind(b.stops if self.tabs.currentIndex()==0 else b.issues)
        count=self.listing.rowCount()
        self.jump.setEnabled(count>0)
        if count:
            self.items.setCurrentIndex(self.listing.index(0,0))
            self.note.setText("Each breakpoint pauses at the first leg of every visit.")
        else:
            self.note.setText("No matching stops." if self.tabs.currentIndex()==0 else
                              "No path warnings or interpretation blocker in this view.")

    def go(self):
        index=self.items.currentIndex()
        if index.isValid():
            self.destination=self.listing.rows[index.row()]
            self.accept()

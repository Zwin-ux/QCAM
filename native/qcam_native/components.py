"""Search and inspect the occurrence tree in Workspace's existing brief."""
from collections import Counter, defaultdict
from html import escape
from pathlib import Path

from qcam_core import structure
from .qt_compat import Qt, QtCore as C, QtGui as G, QtWidgets as W
from .setup_widgets import action, box, edit, geometry_icon, label, rule


def mm(values):
    return " × ".join(f"{value:.5g}" for value in values)+" mm"


def size(node):
    b=node["bounds"]
    return mm(b[i+3]-b[i] for i in range(3))


def address(node):
    return ".".join(map(str,node["path"])) or "Root"


class Components(W.QWidget):
    def __init__(self,window,doc):
        super().__init__()
        self.w=window
        self.generation=window.generation
        self.body=doc.primary
        self.nodes={structure.key(n):n for n in doc.components}
        self.rows={}
        self.related=defaultdict(list)
        self.search_terms={}
        col=box(self,margins=(4,0,4,0),spacing=6)
        count=structure.summary(doc.components)
        self.count=label(f'{count["instances"]} instances   ·   {count["definitions"]} unique parts'
                         +f'   ·   {count["solids"]} solids',"muted")
        col.addWidget(self.count)
        self.query=edit("Find a component or instance number",160)
        self.query.setPlaceholderText("Find a component")
        self.query.setToolTip("Search part names, STEP labels and instance numbers")
        self.query.setClearButtonEnabled(True)
        col.addWidget(self.query)
        tree=self.tree=W.QTreeWidget()
        tree.setAccessibleName("STEP component instances")
        tree.setHeaderHidden(True)
        tree.setColumnCount(2)
        tree.header().setStretchLastSection(False)
        tree.header().setSectionResizeMode(0,W.QHeaderView.Stretch)
        tree.header().setSectionResizeMode(1,W.QHeaderView.Fixed)
        tree.setColumnWidth(1,65)
        tree.setTextElideMode(Qt.ElideMiddle)
        tree.setUniformRowHeights(True)
        tree.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        tree.setIndentation(15)
        tree.setStyleSheet("""
            QTreeWidget::item {height:27px;padding:0 3px}
            QScrollBar:vertical {width:7px;margin:0;background:transparent}
            QScrollBar::handle:vertical {background:#c7cbcf;border-radius:3px;min-height:20px}
            QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {height:0}
            QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical {background:none}
        """)
        tree.setExpandsOnDoubleClick(False)
        tree.setFixedHeight(173)
        tree.setVerticalScrollMode(W.QAbstractItemView.ScrollPerPixel)
        col.addWidget(tree)
        self.none=label("No matching components","muted")
        self.none.setAlignment(Qt.AlignCenter)
        self.none.hide()
        col.addWidget(self.none)
        col.addWidget(rule())
        self.caption=label()
        self.caption.setSizePolicy(W.QSizePolicy.Ignored,W.QSizePolicy.Fixed)
        self.caption.setStyleSheet("font-size:14px;font-weight:600")
        self.metric=label("","muted")
        self.metric.setSizePolicy(W.QSizePolicy.Ignored,W.QSizePolicy.Fixed)
        col.addWidget(self.caption)
        col.addWidget(self.metric)
        actions=box(horizontal=True,spacing=2)
        self.inspect=action("Properties…",self.properties,"line")
        self.next=action("Next copy",self.next_instance)
        self.all=action("Deselect",lambda:self.choose("part"))
        actions.addWidget(self.inspect)
        actions.addWidget(self.next)
        actions.addStretch()
        actions.addWidget(self.all)
        col.addLayout(actions)
        totals=Counter(n["definition"] for n in doc.components)
        icon=geometry_icon("part")
        prefix=Path(self.body.name).stem+" "
        for node in doc.components[1:]:
            key=structure.key(node)
            parent=self.rows.get(key.rpartition(".")[0],tree)
            text=structure.name(node).removeprefix(prefix) or structure.name(node)
            ident=node["definition"]
            copies=self.related[ident]
            copies.append(key)
            suffix=f"{len(copies)} of {totals[ident]}" if totals[ident]>1 else ""
            row=W.QTreeWidgetItem(parent,[text,suffix])
            row.setData(0,Qt.UserRole,key)
            row.setForeground(1,G.QBrush(G.QColor("#71777d")))
            row.setTextAlignment(1,Qt.AlignRight|Qt.AlignVCenter)
            path=address(node)
            row.setToolTip(0,"<qt>"+escape(f'{path}   {structure.name(node)}   {node["instance"]}')+"</qt>")
            row.setData(0,Qt.AccessibleTextRole,f"{text} {suffix}   Instance {path}")
            if not node["children"]:
                row.setIcon(0,icon)
            self.rows[key]=row
            self.search_terms[key]=" ".join([path,structure.name(node),node["instance"],suffix]).casefold()
        tree.expandToDepth(0)
        tree.currentItemChanged.connect(self.changed)
        tree.itemActivated.connect(self.activate)
        self.query.textChanged.connect(self.filter)
        self.query.returnPressed.connect(self.first_match)
        self.sync(doc,reveal=True)

    def current(self):
        return (self.w.generation==self.generation and self.w.doc and self.w.doc.primary is self.body
                and self.w.brief.browser is self and self.w.brief.page=="summary"
                and self.w.brief_active and not self.w.job and not self.w.publication)

    def filter(self,text):
        term=text.strip().casefold()
        visible=set()
        for key in self.rows:
            if term in self.search_terms[key]:
                while key:
                    visible.add(key)
                    key=key.rpartition(".")[0]
        with C.QSignalBlocker(self.tree):
            for key,row in self.rows.items():
                row.setHidden(key not in visible)
                if term and key in visible:
                    row.setExpanded(True)
        self.none.setVisible(not visible)
        self.tree.setVisible(bool(visible))
        if not term:
            self.tree.collapseAll()
            self.tree.expandToDepth(0)
            if self.tree.currentItem():
                self.tree.scrollToItem(self.tree.currentItem())

    def first_match(self):
        term=self.query.text().strip().casefold()
        key=next((k for k,v in self.search_terms.items() if term in v),None)
        if key:
            self.choose(key)
            self.tree.setFocus(Qt.TabFocusReason)

    def changed(self,row,old):
        if row:
            self.choose(row.data(0,Qt.UserRole))

    def activate(self,row,column):
        if self.current() and row is self.tree.currentItem():
            self.w.tools.toggle_isolate()

    def choose(self,key):
        if self.current():
            self.w.inspect_selection(key)

    def next_instance(self):
        if not self.current():
            return
        key=self.w.doc.selection
        copies=self.related[self.nodes[key]["definition"]]
        self.choose(copies[(copies.index(key)+1)%len(copies)])

    def sync(self,doc,*,reveal=False):
        key=doc.selection
        node=self.nodes[key]
        row=self.rows.get(key)
        if row is not self.tree.currentItem() or reveal:
            if row and row.isHidden():
                self.query.clear()
            with C.QSignalBlocker(self.tree):
                self.tree.setCurrentItem(row)
                if row:
                    self.tree.scrollToItem(row)
        copies=self.related[node["definition"]]
        self.next.setVisible(len(copies)>1)
        self.all.setVisible(row is not None)
        title=self.body.name if not row else doc.primary.index.items[key].label
        self.caption.setText(self.caption.fontMetrics().elidedText(
            title.removeprefix(Path(self.body.name).stem+" "),Qt.ElideMiddle,286))
        self.caption.setToolTip("<qt>"+escape(title)+"</qt>")
        solids=node["solids"]
        value=f'Bounds   {size(node)}   ·   {solids} solid'+("s" if solids!=1 else "")
        self.metric.setText(self.metric.fontMetrics().elidedText(value,Qt.ElideRight,300))
        self.metric.setToolTip(value)
        self.visibility(doc)

    def visibility(self,doc):
        hidden=() if doc.inspection.isolate else doc.inspection.hidden
        if getattr(self,"_hidden",None)==hidden:
            return
        self._hidden=hidden
        for key,row in self.rows.items():
            off=bool(hidden) and structure.leaves(doc.components,key)<=set(hidden)
            font=row.font(0)
            font.setStrikeOut(off)
            row.setFont(0,font)
            row.setData(0,Qt.AccessibleTextRole,
                        f"{row.text(0)} {row.text(1)}   Instance {address(self.nodes[key])}"+
                        ("   Hidden" if off else ""))

    def properties(self):
        if not self.current():
            return
        doc=self.w.doc
        node=self.nodes[doc.selection]
        path=node["path"]
        names=[structure.name(n) for n in self.nodes.values()
               if n["path"]==path[:len(n["path"])]]
        bounds=node["bounds"]
        lines=["Source hierarchy",*("    "*i+n for i,n in enumerate(names)),"",
               "Instance    "+address(node),"STEP label    "+(node["instance"] or "Unnamed"),
               f'Definition    {node["definition"]}    ·    Solids    {node["solids"]}    ·    Faces    {node["faces"]}',
               "","World bounds in mm",size(node)]
        for i,axis in enumerate("XYZ"):
            lines.append(f"{axis}    {bounds[i]:.6f}   to   {bounds[i+3]:.6f}")
        lines.extend([f'Summed solid volume    {node["volume"]:.6g} mm³',
                      "Overlapping volumes count separately.","",
                      "Placement in assembly coordinates","Rotation matrix with translation in mm in column four"])
        matrix=node["transform"]
        lines.extend("    ".join(f"{x:.6f}" for x in matrix[i:i+4]) for i in (0,4,8))
        lines.extend(["","Source    "+self.body.name,"SHA-256    "+self.body.key[5:]])
        dialog=W.QDialog(self.w)
        dialog.setWindowTitle("Component properties")
        dialog.resize(510,480)
        col=box(dialog,margins=(16,15,16,15),spacing=12)
        info=W.QPlainTextEdit()
        info.setAccessibleName("Assembly source and placement")
        info.setReadOnly(True)
        info.setPlainText("\n".join(lines))
        col.addWidget(info)
        col.addWidget(action("Done",dialog.accept,"main"),0,Qt.AlignRight)
        dialog.exec()
        dialog.deleteLater()

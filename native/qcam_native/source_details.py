"""Present STEP identities and applied edits, scoped to the current in-memory setup."""
from html import escape

from .qt_compat import Qt, QtWidgets as W
from .setup_widgets import box, action, label, rule
from qcam_core import setup_project as core


def source_rows(doc, baseline, origin):
    """Compare canonical values before formatting. This is not a file history."""
    initial = baseline or doc
    for name, attr in (("Primary STEP", "primary"), ("Fixture STEP", "fixture")):
        body, previous = getattr(doc, attr), getattr(initial, attr)
        if not body and not previous:
            continue
        if not body:
            yield name, "Removed", "Edited here", ""
            continue
        same = previous and (body.key, body.name) == (previous.key, previous.name)
        alias = body.name == f"Review-{body.key[5:17]}.step"
        src = "Review alias" if alias else origin if same else "Added here"
        yield name, f"{body.name}   ·   {body.unit}", src, body.key[5:]
    for name, attr in (("Project", "title"), ("Material", "material"), ("View units", "units"),
                       ("Datum", "datum"), ("Fixture center", "center"), ("Z rotation", "angle"),
                       ("Selection", "selection")):
        if attr in ("angle", "center") and not doc.fixture:
            continue
        value = getattr(doc, attr)
        same = value == getattr(initial, attr)
        if attr in ("angle", "center"):
            same = same and initial.fixture and doc.fixture.key == initial.fixture.key
        if attr in ("datum", "center"):
            text = ", ".join(core.display(x, "mm", 9) for x in value) + " mm"
        elif attr == "angle":
            text = core.display(value,"mm",9) + "°"
        elif attr == "selection":
            item = doc.primary.index.items.get(value)
            text = item.label if item else value.capitalize()
        else:
            text = value or "Unspecified"
        yield name, text, origin if same else "Edited here", ""


class SourcesDialog(W.QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.setWindowTitle("Setup sources")
        self.resize(670, 500)
        self.setMinimumSize(580, 430)
        col = box(self, False, (20,16,20,16), 10)
        col.addWidget(label("Setup sources", "heading"))
        self.rows = list(source_rows(window.doc, window.origin_doc, window.origin_label))
        description = ("Applied values only. The draft is still open." if window.draft else
                       "STEP units belong to each source. Setup coordinates are stored in millimeters.")
        col.addWidget(label(description,"muted",True))
        self.table = W.QTableWidget(len(self.rows), 3)
        table = self.table
        table.setAccessibleName("Applied setup values and their source")
        table.setHorizontalHeaderLabels(["Field","Applied value","Source"])
        table.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
        table.setSelectionMode(W.QAbstractItemView.SingleSelection)
        table.setSelectionBehavior(W.QAbstractItemView.SelectRows)
        table.verticalHeader().hide()
        table.verticalHeader().setDefaultSectionSize(30)
        table.setShowGrid(False)
        table.setAlternatingRowColors(True)
        table.setStyleSheet("QTableWidget{alternate-background-color:#f7f8f9;selection-background-color:#e4edff;selection-color:#163f92}")
        table.horizontalHeader().setSectionResizeMode(1,W.QHeaderView.Stretch)
        table.setColumnWidth(0,135)
        table.setColumnWidth(2,133)
        table.setTextElideMode(Qt.ElideMiddle)
        for i, row in enumerate(self.rows):
            for j, text in enumerate(row[:3]):
                item = W.QTableWidgetItem(text)
                item.setToolTip("<span>"+escape(text)+"</span>")
                table.setItem(i,j,item)
        col.addWidget(table,1)
        col.addWidget(rule())
        self.detail = label("","muted")
        self.detail.setTextInteractionFlags(Qt.TextSelectableByMouse|Qt.TextSelectableByKeyboard)
        self.detail.setSizePolicy(W.QSizePolicy.Ignored,W.QSizePolicy.Fixed)
        self.detail.setFixedHeight(39)
        col.addWidget(self.detail)
        line = box(horizontal=True)
        self.copy = action("Copy details",self.copy_details,"line")
        line.addWidget(self.copy)
        line.addStretch()
        done = action("Done",self.accept,"main")
        done.setDefault(True)
        line.addWidget(done)
        col.addLayout(line)
        table.currentCellChanged.connect(self.explain)
        table.setCurrentCell(0,0)
        table.setFocus()

    def explain(self, row, *_):
        if row < 0:
            return
        name,value,origin,digest = self.rows[row]
        if digest:
            tag = "Folder label assigned by Create Mill" if origin=="Review alias" else "Source SHA-256"
            self.detail.setText(tag+"\n"+digest)
        else:
            self.detail.setText(name+"   ·   "+origin+"\n"+
                self.detail.fontMetrics().elidedText(value,Qt.ElideMiddle,max(430,self.width()-60)))

    def copy_details(self):
        text = "\n".join(f"{name}   {value}   ({source})" +
            (f"\nSHA-256   {digest}" if digest else "")
            for name,value,source,digest in self.rows)
        W.QApplication.clipboard().setText(text)
        self.copy.setText("Copied")

"""Review a single batch before changing the local catalog."""
from collections import Counter
from qcam_core import catalog as cat, catalog_csv as inventory, catalog_library
from .qt_compat import Qt, QtCore as C, QtGui as G, QtWidgets as W
from .setup_widgets import action, box, label, rule

STYLE = """
QTableView {background:white; border:1px solid #e3e5e3; border-radius:7px;
            font-size:13px; color:#232727; selection-background-color:#e3efeb;
            selection-color:#154f42; outline:0}
QTableView:focus {border:1px solid #a9bcb6}
QTableView::item {padding:0 4px}
QHeaderView::section {background:#f5f6f5; border:none; padding:6px; color:#5b6261}
QPlainTextEdit {background:#f6f7f6; border:none; color:#383f3d; font-size:13px; padding:6px}
QCheckBox {font-size:13px; color:#242827}
"""
TITLES = dict(name="Name", reference="Reference", category="Category",
              description="Description", quantity="Quantity", units="Units")
ISSUES = ("Conflict", "Invalid", "Excluded")


def select(title):
    widget = W.QComboBox()
    widget.setAccessibleName(title)
    widget.setFocusPolicy(Qt.StrongFocus)
    widget.setMinimumWidth(80)
    widget.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Fixed)
    return widget


class Preview(C.QAbstractTableModel):
    headers = ("Row", "Action", "Name", "Reference", "Quantity")

    def __init__(self, parent, library=None):
        super().__init__(parent)
        self.rows = ()
        self.library = library
        if library:
            self.headers = self.headers[:3] + (("Short ID", "Library unit") if library.fusion
                                               else ("Slot", "Quantity"))

    def show_rows(self, rows):
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()

    def rowCount(self, parent=C.QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=C.QModelIndex()):
        return 0 if parent.isValid() else len(self.headers)

    def headerData(self, section, orientation, role):
        if role == Qt.DisplayRole and orientation == Qt.Horizontal:
            return self.headers[section]

    def data(self, index, role):
        if not index.isValid():
            return
        row = self.rows[index.row()]
        if role == Qt.DisplayRole:
            if self.library:
                r = self.library.rows[row.number - (1 if self.library.fusion else 2)]
                last = r.unit if self.library.fusion else (r.details.amount if r.details else "")
                return (str(row.number), row.action, row.name or "—", r.label[:8] if self.library.fusion
                        else r.label, last or "—")[index.column()]
            return (str(row.number), row.action, row.name or "—", row.reference or "—",
                    row.details.amount if row.details else row.raw_quantity or "—")[index.column()]
        if role == Qt.ForegroundRole:
            if index.column() == 0 or row.action in ("Excluded", "Unchanged"):
                return G.QColor("#69716e")
            if index.column() == 1:
                return G.QColor("#985a14" if row.action in ISSUES else "#195f50")


class ImportDialog(W.QDialog):
    def __init__(self, parent, source, book):
        super().__init__(parent)
        self.library = source if isinstance(source, catalog_library.Library) else None
        title = "Import library" if self.library else "Import inventory"
        self.setWindowTitle(title)
        self.resize(940, 592)
        self.setMinimumSize(816, 524)
        self.setStyleSheet(STYLE)
        self.source, self.book, self.plan = source, book, None
        layout = box(self, margins=(22, 18, 22, 16), spacing=13)
        top = box(horizontal=True, spacing=12)
        top.addWidget(label(title, "big"))
        filename = label("", "muted")
        filename.setAccessibleName(source.path.name)
        filename.setText(filename.fontMetrics().elidedText(source.path.name, Qt.ElideMiddle, 225))
        top.addWidget(filename)
        top.addStretch()
        if self.library:
            format_name = source.title
        else:
            format_name = {",": "Comma", ";": "Semicolon", "\t": "Tab"}[source.delimiter] + "   ·   UTF-8"
        top.addWidget(label(f"{len(source.rows):,} rows   ·   {format_name}", "muted"))
        layout.addLayout(top)
        layout.addWidget(rule())
        main = box(horizontal=True, spacing=19)
        layout.addLayout(main, 1)
        left = W.QWidget()
        left.setFixedWidth(207)
        main.addWidget(left)
        fields = box(left, spacing=4)
        self.fields = {}
        if self.library:
            self.library_summary(fields)
        else:
            self.csv_columns(fields, source)
        fields.addStretch()
        self.mapping_note = label("", "muted", True)
        fields.addWidget(self.mapping_note)
        main.addWidget(rule(True))
        pane = box(spacing=10)
        main.addLayout(pane, 1)
        head = box(horizontal=True, spacing=9)
        self.summary = label("", "heading", True)
        head.addWidget(self.summary, 1)
        self.filter = select("Show rows by action")
        self.filter.setSizePolicy(W.QSizePolicy.Fixed, W.QSizePolicy.Fixed)
        self.filter.setFixedWidth(158)
        self.filter.currentIndexChanged.connect(self.populate)
        head.addWidget(self.filter)
        pane.addLayout(head)
        self.policy = select("How to match catalog references")
        self.policy.addItem("Match exact references", "review")
        self.policy.addItem("Update quantities only", "stock")
        self.policy.addItem("Keep prefixed references separate", "distinct")
        self.policy.currentIndexChanged.connect(self.rebuild)
        pane.addWidget(self.policy)
        self.table = W.QTableView()
        self.table.setAccessibleName("Inventory preview")
        self.model = Preview(self.table, self.library)
        self.table.setModel(self.model)
        self.table.setSelectionMode(W.QAbstractItemView.SingleSelection)
        self.table.setSelectionBehavior(W.QAbstractItemView.SelectRows)
        self.table.setShowGrid(False)
        self.table.setTabKeyNavigation(False)
        self.table.setWordWrap(False)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(32)
        header = self.table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        header.setSectionResizeMode(2, W.QHeaderView.Stretch)
        for col, width in ((0, 56), (1, 96), (3, 112), (4, 134)):
            self.table.setColumnWidth(col, width)
        self.table.selectionModel().currentRowChanged.connect(self.describe)
        pane.addWidget(self.table, 1)
        self.detail = W.QPlainTextEdit()
        self.detail.setAccessibleName("Selected row details and original values")
        self.detail.setReadOnly(True)
        self.detail.setTabChangesFocus(True)
        self.detail.setFixedHeight(148 if self.library else 98)
        pane.addWidget(self.detail)
        self.keep_one = W.QCheckBox()
        self.keep_one.toggled.connect(lambda *_: self.rebuild(preserve_choice=True))
        pane.addWidget(self.keep_one)
        self.updates = W.QCheckBox()
        self.skip = W.QCheckBox()
        for widget in (self.updates, self.skip):
            widget.toggled.connect(self.buttons)
            pane.addWidget(widget)
        layout.addWidget(rule())
        actions = box(horizontal=True, spacing=10)
        self.notice = label("", "muted", True)
        actions.addWidget(self.notice, 1)
        cancel = action("Cancel", self.reject)
        self.apply = action("Import", self.accept, "main")
        for button in (cancel, self.apply):
            button.setFocusPolicy(Qt.StrongFocus)
            actions.addWidget(button)
        layout.addLayout(actions)
        self.rebuild()
        self.table.setFocus()

    def library_summary(self, fields):
        source = self.library
        records = [r for r in source.rows if r.details]
        counts = Counter(r.unit for r in records)
        unknown = sum(r.details.quantity is None for r in records)
        zeros = sum(r.details.quantity == "0" for r in records)
        def section(title, body):
            fields.addWidget(label(title, "heading"))
            fields.addWidget(label(body, "muted", True))
            fields.addSpacing(16)
        section("Source", "Fusion tool library" if source.fusion else "G-Wizard tool crib")
        units = {"in": "Inches", "mm": "Millimeters", "Unknown": "Unknown"}
        section("Library units", "\n".join(f"{units[k]}  ·  {n:,} " + ("entry" if n == 1 else "entries")
                                         for k, n in sorted(counts.items())) or "—")
        if source.fusion:
            section("Quantity", "Unknown for all entries")
        else:
            section("Quantity", f"{len(records) - unknown:,} reported   ·   {zeros:,} zero\n{unknown:,} unknown")
        section("Reference", "Fusion GUID" if source.fusion else "Crib filename and slot")
        if source.fusion and (n := sum(bool(r.note) for r in records)):
            section("Display names", "1 uses type and short ID" if n == 1 else f"{n:,} use type and short ID")

    def csv_columns(self, fields, source):
        fields.addWidget(label("Columns", "heading"))
        fields.addSpacing(2)
        mapping = inventory.suggest(source)
        for key in ("name", "reference", "description", "category", "quantity", "units"):
            widget = select(TITLES[key])
            self.fields[key] = widget
            title = label(TITLES[key], "muted")
            title.setBuddy(widget)
            fields.addWidget(title)
            fields.addWidget(widget)
            if source.native:
                widget.addItem(key, key)
                widget.setEnabled(False)
                continue
            widget.addItem("Unmapped", None)
            options = {"category": cat.CATEGORIES, "units": cat.UNITS}.get(key, ())
            for value in options:
                widget.addItem("Use " + value, ("fixed", value))
            if options:
                widget.insertSeparator(widget.count())
            for h in source.headers:
                if h not in source.flags:
                    widget.addItem(h, h)
            if getattr(mapping, key):
                widget.setCurrentIndex(widget.findData(getattr(mapping, key)))
            widget.currentIndexChanged.connect(self.rebuild)

    def remap(self, *_, preserve_choice=False):
        if not preserve_choice:
            with C.QSignalBlocker(self.keep_one):
                self.keep_one.setChecked(False)
            if self.sender() is self.fields["reference"]:
                with C.QSignalBlocker(self.policy):
                    self.policy.setCurrentIndex(0)
        self.updates.setChecked(False)
        self.skip.setChecked(False)
        data = {}
        for key, combo in self.fields.items():
            value = combo.currentData()
            if isinstance(value, (tuple, list)):
                data["fixed_" + key] = value[1]
            else:
                data[key] = value
        have_catalog = bool(self.book.changes and not self.source.native and data.get("reference"))
        mode = self.policy.currentData() if have_catalog else "review"
        stock = mode == "stock"
        for key in ("category", "description"):
            if not self.source.native:
                self.fields[key].setEnabled(not stock)
            if stock:
                data.pop(key, None)
                data.pop("fixed_" + key, None)
        mapping = inventory.Mapping(**data)
        flags = self.source.flags
        ignored = set(self.source.headers) - set(mapping.columns().values()) - set(flags)
        if self.source.native:
            note = "Create Mill export. New items start at revision A."
        else:
            note = f"{len(ignored)} unmapped columns." if ignored else "All columns mapped."
            if flags:
                note += " Checked " + ", ".join(flags) + "."
        if stock:
            note = "Only quantity can change. Names and units must match exactly."
        self.mapping_note.setText(note)
        try:
            self.plan = inventory.review(self.source, mapping, self.book,
                                         keep_one=self.keep_one.isChecked(), reference_mode=mode)
        except ValueError as exc:
            self.plan = None
            self.detail.setPlainText(str(exc))
        return have_catalog

    def rebuild(self, *_, preserve_choice=False):
        if self.library:
            self.plan = self.library.review(self.book)
            self.mapping_note.setText("Category   ·   Other")
            have_catalog = False
        else:
            have_catalog = self.remap(preserve_choice=preserve_choice)
        matches = self.plan.possible_matches if self.plan else 0
        self.policy.setVisible(have_catalog)
        with C.QSignalBlocker(self.policy):
            if matches:
                noun = "match" if matches == 1 else "matches"
                self.policy.setItemText(0, f"Review {matches:,} possible prefix {noun}…")
                self.policy.setItemText(1, "Match prefixed references and update quantities only")
                if self.policy.count() < 3:
                    self.policy.addItem("Keep prefixed references separate", "distinct")
            elif self.plan:
                self.policy.setItemText(0, "Match exact references")
                self.policy.setItemText(1, "Update existing quantities only")
                if self.policy.count() == 3:
                    if self.policy.currentIndex() == 2:
                        self.policy.setCurrentIndex(0)
                    self.policy.removeItem(2)
        counts = self.plan.counts if self.plan else {}
        groups = self.plan.identical_groups if self.plan else 0
        self.keep_one.setVisible(groups > 0)
        self.keep_one.setText("Keep one copy of the identical rows" if groups == 1 else
                              f"Keep one copy per group of identical rows ({groups:,} groups)")
        issues = sum(counts.get(k, 0) for k in ISSUES)
        parts = []
        for k, title in (("Add", "new"), ("Update", "changed"), ("Unchanged", "unchanged")):
            if counts.get(k):
                parts.append(f"{counts[k]:,} {title}")
        if issues:
            parts.append(f"{issues:,} flagged")
        self.summary.setText("   ·   ".join(parts) if self.plan else "Check columns")
        self.skip.setText(f"Leave {issues:,} flagged " + ("row" if issues == 1 else "rows") + " out of this import")
        self.skip.setVisible(bool(issues and (counts.get("Add") or counts.get("Update"))))
        self.updates.setText("Save 1 update as a new revision" if counts.get("Update") == 1 else
                             f"Save {counts.get('Update', 0):,} updates as new revisions")
        self.updates.setVisible(bool(counts.get("Update")))
        with C.QSignalBlocker(self.filter):
            self.filter.clear()
            self.filter.addItem("All rows", None)
            for kind in inventory.ACTIONS:
                if counts.get(kind):
                    self.filter.addItem(f"{kind} ({counts[kind]:,})", kind)
        self.populate()
        self.buttons()

    def populate(self, *_):
        kind = self.filter.currentData()
        rows = self.plan.rows if self.plan else ()
        self.model.show_rows(tuple(r for r in rows if not kind or r.action == kind))
        if self.model.rows:
            self.table.setCurrentIndex(self.model.index(0, 0))
            self.table.scrollToTop()

    def describe(self, current, *_):
        if not current.isValid():
            return
        row = self.model.rows[current.row()]
        lines = [f"Row {row.number}    {row.reason}"]
        if self.library:
            if row.details:
                lines.append(row.details.name)
                lines.append(row.details.description)
            if row.previous and row.action == "Conflict":
                lines.append("Existing item    " + row.previous.details.name)
            self.detail.setPlainText("\n".join(lines))
            return
        if row.action == "Update":
            for key, title in TITLES.items():
                before, after = getattr(row.previous.details, key), getattr(row.details, key)
                if before != after:
                    empty = "Unknown" if key in ("quantity", "units") else "Empty"
                    lines.append(f"{title}    {before or empty}  →  {after or empty}")
        elif row.details:
            lines.append(f"{row.details.name}   ·   {row.details.category}   ·   {row.details.amount}")
            if row.details.description:
                lines.append(row.details.description)
        lines.append("\nOriginal values")
        raw = self.source.rows[row.number - 2]
        for i, text in enumerate(raw):
            key = self.source.headers[i] if i < len(self.source.headers) else "Extra column"
            lines.append(key + "    " + (text[:1024] + "…" if len(text) > 1024 else text or "—"))
        self.detail.setPlainText("\n".join(lines))

    def buttons(self, *_):
        counts = self.plan.counts if self.plan else {}
        n = counts.get("Add", 0) + (counts.get("Update", 0) if self.updates.isChecked() else 0)
        ready = n and (self.skip.isHidden() or self.skip.isChecked())
        waiting = bool(self.plan and self.plan.possible_matches and self.plan.reference_mode == "review")
        self.apply.setEnabled(bool(ready and not waiting))
        self.apply.setText(f"Import {n:,}" if n else "Import")
        self.apply.setAccessibleName(self.apply.text())
        if self.library:
            note = ("Select a flagged entry to see why it will be skipped." if any(counts.get(k) for k in ISSUES)
                    else "Only descriptive records are added. Existing items stay unchanged.")
        elif waiting:
            note = "Some references differ by a prefix. Choose how to match them above the table."
        elif self.plan and self.plan.reference_mode == "stock" and not (
                self.plan.mapping.units or self.plan.mapping.fixed_units):
            note = "Choose source units. Only matching items can receive stock updates."
        elif self.plan and self.plan.reference_mode == "stock":
            note = "New references stay out. Select a row to check the original reference and count."
        elif counts.get("Conflict") and self.plan:
            note = "Select a conflict to compare the source columns. Resolve differences in the CSV."
        elif counts.get("Invalid") and self.plan:
            first = next(r for r in self.plan.rows if r.action == "Invalid")
            note = f"Row {first.number}    {first.reason}"
            if "category" in first.reason:
                note = "Choose a category for these items or map a column with catalog categories."
            if "unit" in first.reason:
                note = "Choose units for these quantities or map a column with catalog units."
        elif self.source.native:
            note = "Current revisions only. Archived rows stay excluded."
        else:
            note = "Blank quantities mean unknown. Unmapped fields keep existing values."
        self.notice.setText(note)

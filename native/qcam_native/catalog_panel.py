"""A file-backed catalog, independent of a model and of imported comparison libraries."""
from pathlib import Path

from qcam_core import catalog as cat, setup_project as core
from qcam_core import catalog_csv as inventory, catalog_library
from .catalog_csv_panel import ImportDialog
from . import picker
from .studio import decorate, icon as studio_icon
from .qt_compat import Qt, QtCore as C, QtGui as G, QtWidgets as W
from .setup_widgets import action, box, label, rule, geometry_icon

FILTER = "All categories"
STATUS = ("Active", "Archived", "All items")
ICONS = dict(Assembly="fixture", Organizer="Pocket", Material="face", Accessory="Slot")
STYLE = """
QWidget#shelf {background:#f3f7fc}
QWidget#shelf QLineEdit {background:white;border:1px solid #cbd6e4;min-height:31px}
QWidget#shelf QLineEdit:focus {border:1px solid #215cd6}
QListWidget {border:1px solid transparent;background:transparent;outline:none}
QListWidget:focus {border:1px solid #215cd6;border-radius:9px}
QComboBox {font-size:13px;min-height:29px}
QPlainTextEdit {border:1px solid transparent;background:#f1f5fb;color:#18273d;
                font-size:14px;border-radius:7px;padding:6px}
QLineEdit {background:#f1f5fb;min-height:33px;font-size:14px;padding:0 10px}
QPlainTextEdit:focus,QLineEdit:focus {border:1px solid #215cd6}
QPushButton#main {min-height:31px}
QLabel#unknown {color:#955e10;font-size:14px}
"""


def combo(name, values):
    result = W.QComboBox()
    result.setAccessibleName(name)
    result.setMinimumWidth(65)
    result.addItems(values)
    result.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Fixed)
    result.setFocusPolicy(Qt.StrongFocus)
    return result


def selectable(value, role=""):
    txt = label(value, role, True)
    txt.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
    return txt


class ItemDelegate(W.QStyledItemDelegate):
    """Two lines per item. Text also lives in the accessible list item."""
    def sizeHint(self, option, index):
        return C.QSize(180, 61)

    def paint(self, p, option, index):
        selected = bool(option.state & W.QStyle.State_Selected)
        hover = bool(option.state & W.QStyle.State_MouseOver)
        area = option.rect.adjusted(1, 2, -1, -2)
        p.save()
        p.setRenderHint(G.QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        if selected or hover:
            p.setBrush(G.QColor("#dce9ff" if selected else "#edf2f8"))
            p.drawRoundedRect(area, 8, 8)
        index.data(Qt.DecorationRole).paint(p, area.x()+11, area.center().y()-10, 20, 20)
        x, width = area.x()+43, area.width()-54
        for i, text in enumerate(index.data(Qt.DisplayRole).split("\n", 1)):
            font = G.QFont(option.font)
            font.setPixelSize(12 if i else 14)
            font.setWeight(G.QFont.Normal if i else G.QFont.Medium)
            p.setFont(font)
            p.setPen(G.QColor(("#174cac" if selected else "#52647a") if i else
                              ("#153e88" if selected else "#18273d")))
            p.drawText(C.QRect(x, area.y()+7+21*i, width, 21), Qt.AlignVCenter|Qt.AlignLeft,
                       p.fontMetrics().elidedText(text,Qt.ElideRight,width))
        p.restore()


class CatalogPanel(W.QWidget):
    changed = C.Signal()

    def __init__(self, workspace):
        super().__init__()
        self.w = workspace
        self.book = cat.Catalog.new()
        self.path = self.stamp = self.key = self.operation = self.shown = None
        self.entries = {}
        self.icons = {kind: geometry_icon(kind) for kind in {*ICONS.values(), 'part'}}
        self.setObjectName("paper")
        self.setStyleSheet(STYLE)
        split = box(self, True, spacing=0)
        self.shelf = W.QWidget()
        self.shelf.setObjectName("shelf")
        self.shelf.setFixedWidth(334)
        split.addWidget(self.shelf)
        split.addWidget(rule(True))
        left = box(self.shelf, margins=(17,21,17,15), spacing=10)
        row = box(horizontal=True)
        row.addWidget(label("Catalog", "big"))
        row.addStretch()
        self.add = action("New item", self.begin_new, "main", "New item   ⌘N")
        row.addWidget(decorate(self.add, "new", "#ffffff"))
        left.addLayout(row)
        left.addSpacing(4)
        self.search = W.QLineEdit()
        self.search.setPlaceholderText("Search name, ID or library details")
        self.search.setAccessibleName("Search catalog")
        self.search.addAction(studio_icon("search"), W.QLineEdit.LeadingPosition)
        self.search.setClearButtonEnabled(True)
        left.addWidget(self.search)
        filters = box(horizontal=True, spacing=6)
        self.category = combo("Filter by category", (FILTER,) + cat.CATEGORIES)
        self.status = combo("Filter by status", STATUS)
        filters.addWidget(self.category, 3)
        filters.addWidget(self.status, 2)
        left.addLayout(filters)
        self.items = W.QListWidget()
        self.items.setAccessibleName("Catalog items")
        self.items.setItemDelegate(ItemDelegate(self.items))
        self.items.setMouseTracking(True)
        self.items.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.items.setVerticalScrollMode(W.QAbstractItemView.ScrollPerPixel)
        self.items.setUniformItemSizes(True)
        left.addWidget(self.items, 1)
        self.count = label("", "muted")
        left.addWidget(self.count)
        left.addWidget(rule())
        transfer = box(horizontal=True)
        self.import_button = action("Import…", self.choose_import, "line",
                                    "Import inventory CSV, TSV or a Fusion JSON or .tools library")
        self.export_button = action("Export CSV…", self.choose_export, "line")
        transfer.addWidget(self.import_button, 1)
        transfer.addWidget(self.export_button, 1)
        left.addLayout(transfer)
        files = box(horizontal=True)
        self.open_button = action("Open catalog…", self.choose_open)
        self.empty_button = action("New catalog", self.new_book)
        files.addWidget(self.open_button)
        files.addStretch()
        files.addWidget(self.empty_button)
        left.addLayout(files)
        surface = box(horizontal=True, margins=(26,20,26,22))
        split.addLayout(surface,1)
        surface.addStretch(1)
        center = W.QWidget()
        center.setMaximumWidth(690)
        surface.addWidget(center, 500)
        surface.addStretch(1)
        col = box(center, spacing=10)
        self.error = label("", "message", True)
        self.error.hide()
        col.addWidget(self.error)
        self.pages = W.QStackedWidget()
        col.addWidget(self.pages, 1)
        self.blank = W.QWidget()
        empty = box(self.blank, spacing=10)
        empty.addStretch(4)
        icon = label()
        icon.setPixmap(geometry_icon("Pocket").pixmap(42,42))
        empty.addWidget(icon, 0, Qt.AlignHCenter)
        self.blank_title = label("", "big")
        self.blank_note = label("", "muted", True)
        for text in (self.blank_title, self.blank_note):
            text.setAlignment(Qt.AlignCenter)
            empty.addWidget(text)
        self.clear_filters = action("Clear filters", self.reset_filters, "line")
        empty.addWidget(self.clear_filters, 0, Qt.AlignHCenter)
        empty.addStretch(5)
        self.pages.addWidget(self.blank)
        self._details()
        self._form()
        self.category.currentIndexChanged.connect(self.filter)
        self.status.currentIndexChanged.connect(self.filter)
        self.search.textChanged.connect(self.filter)
        self.search.returnPressed.connect(self.items.setFocus)
        self.items.currentItemChanged.connect(self._selected)
        self.items.itemActivated.connect(lambda *_: self.begin_edit())
        self.refresh()

    def _details(self):
        self.detail = W.QWidget()
        self.pages.addWidget(self.detail)
        col = box(self.detail, spacing=13)
        top = box(horizontal=True)
        self.category_label = label("", "muted", True)
        top.addWidget(self.category_label,1)
        self.versions = combo("Revision history", ())
        self.versions.setSizePolicy(W.QSizePolicy.Fixed,W.QSizePolicy.Fixed)
        self.versions.setFixedWidth(148)
        self.versions.currentIndexChanged.connect(self._revision)
        top.addWidget(self.versions)
        col.addLayout(top)
        title = box(horizontal=True)
        self.title = selectable("", "big")
        self.title.setStyleSheet("font-size:25px;font-weight:600")
        title.addWidget(self.title, 1)
        self.edit = action("Edit", self.begin_edit, "line", "Edit item   ⌘E")
        title.addWidget(self.edit,0,Qt.AlignTop)
        col.addLayout(title)
        col.addWidget(rule())
        self.body = W.QScrollArea()
        self.body.setWidgetResizable(True)
        self.body.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        col.addWidget(self.body,1)
        tools = box(horizontal=True, spacing=8)
        self.duplicate = action("Duplicate", self.begin_duplicate, tip="Duplicate item   ⌘D")
        self.archive = action("Archive…", self.toggle_status)
        tools.addWidget(self.duplicate)
        tools.addWidget(self.archive)
        tools.addStretch()
        col.addLayout(tools)
        col.addWidget(rule())
        footer = box(horizontal=True)
        self.context = label("", "muted", True)
        self.link = action("", self.attach, "main")
        footer.addWidget(self.context, 1)
        footer.addWidget(self.link)
        col.addLayout(footer)

    def _form(self):
        self.form = W.QWidget()
        self.pages.addWidget(self.form)
        col = box(self.form, spacing=11)
        self.form_heading = label("", "big")
        col.addWidget(self.form_heading)
        self.form_sub = label("", "muted", True)
        col.addWidget(self.form_sub)
        col.addSpacing(4)
        def field(layout, name, widget, placeholder=None):
            group = box(spacing=4)
            widget.setAccessibleName(name)
            caption = label(name, "muted")
            caption.setBuddy(widget)
            group.addWidget(caption)
            if placeholder:
                widget.setPlaceholderText(placeholder)
            group.addWidget(widget)
            layout.addLayout(group,1 if layout.direction()==W.QBoxLayout.LeftToRight else 0)
            return widget
        self.name = field(col, "Name", W.QLineEdit(), "Desk organizer")
        row = box(horizontal=True, spacing=18)
        self.ref = field(row,"Item reference",W.QLineEdit(),"Optional")
        self.kind = field(row,"Category",combo("Category",("Choose category",)+cat.CATEGORIES))
        col.addLayout(row)
        qty = box(horizontal=True,spacing=18)
        self.quantity = field(qty,"Quantity",W.QLineEdit(),"Unknown")
        self.units = field(qty,"Units",combo("Units",("Unknown",)+cat.UNITS))
        col.addLayout(qty)
        self.hint = label("Leave quantity blank if unknown. Enter 0 for none.","muted",True)
        col.addWidget(self.hint)
        self.description = field(col,"Description",W.QPlainTextEdit(),"Optional notes about this item")
        self.description.setTabChangesFocus(True)
        self.description.setMinimumHeight(58)
        self.description.setMaximumHeight(140)
        col.addStretch(1)
        self.buttons = box(horizontal=True)
        self.copy = action("Save a copy…", lambda: self.commit(copy=True), "line")
        self.cancel = action("Cancel", self.cancel_edit)
        self.submit = action("Save item", self.commit, "main")
        self.buttons.addWidget(self.copy)
        self.buttons.addStretch()
        self.buttons.addWidget(self.cancel)
        self.buttons.addWidget(self.submit)
        col.addLayout(self.buttons)
        self.fields = dict(name=self.name, reference=self.ref, category=self.kind,
                           description=self.description, quantity=self.quantity, units=self.units)
        for w in (self.name,self.ref,self.quantity):
            w.returnPressed.connect(self.commit)
        for w in self.fields.values():
            signal = w.currentIndexChanged if isinstance(w, W.QComboBox) else w.textChanged
            signal.connect(self._changed)

    def _values(self):
        return (self.name.text(), self.ref.text(),
                (self.kind.currentText() if self.kind.currentIndex() > 0 else ""),
                self.description.toPlainText(), self.quantity.text() or None,
                self.units.currentText() if self.units.currentIndex() > 0 else None)

    @property
    def dirty(self):
        return bool(self.operation and (self.operation == "duplicate" or self.baseline != self._values()))

    def _changed(self):
        if self.operation:
            self.submit.setEnabled(self.dirty)
            self.changed.emit()

    def fail(self, text="", field=None):
        self.error.setText(text)
        self.error.setVisible(bool(text))
        if field in self.fields:
            self.fields[field].setFocus()
        return False

    def focus_here(self):
        return self.name if self.operation else self.items if self.key else self.add

    def find(self):
        if not self.operation:
            self.search.setFocus()
            self.search.selectAll()

    def escape(self):
        if self.operation:
            self.cancel_edit()
        elif self.search.text() or self.category.currentIndex() or self.status.currentIndex():
            self.reset_filters()
        else:
            self.fail()
            self.focus_here().setFocus()

    def reset_filters(self, select=None):
        with C.QSignalBlocker(self.search), C.QSignalBlocker(self.category), C.QSignalBlocker(self.status):
            self.search.clear()
            self.category.setCurrentIndex(0)
            self.status.setCurrentIndex(1 if select and self.entries[select].archived else 0)
        self.key = select
        self.filter()

    def refresh(self, select=None):
        self.entries = self.book.entries()
        self.fail()
        self.reset_filters(select)

    def filter(self, *_):
        text = self.search.text().casefold()
        category, status = self.category.currentText(), self.status.currentIndex()
        keep = self.key
        with C.QSignalBlocker(self.items):
            self.items.clear()
            current = None
            for key, entry in sorted(self.entries.items(), key=lambda v: v[1].current.details.name.casefold()):
                snap, archived = entry.current, entry.archived
                d = snap.details
                if status != 2 and bool(status) != archived:
                    continue
                if category != FILTER and category != d.category:
                    continue
                if not any(text in value.casefold() for value in (d.name, d.reference, key)):
                    note, source_hash = catalog_library.display_note(d)
                    if not source_hash or text not in note.casefold():
                        continue
                note = ("Archived   ·   " if archived else "") + (d.reference or d.category) + "   ·   Rev " + snap.revision
                item = W.QListWidgetItem(self.icons[ICONS.get(d.category,"part")], d.name+"\n"+note)
                item.setData(Qt.UserRole, key)
                self.items.addItem(item)
                if key == keep:
                    current = item
            if self.items.count():
                self.items.setCurrentItem(current or self.items.item(0))
        n = self.items.count()
        total = len(self.entries)
        self.export_button.setEnabled(bool(n))
        self.export_button.setText(f"Export CSV ({n:,})…" if n else "Export CSV…")
        self.export_button.setAccessibleName(f"Export CSV, {n:,} visible items")
        self.export_button.setToolTip(f"Export the latest revisions of the {n:,} visible items")
        self.count.setText(f"{n} of {total} " + ("items" if total != 1 else "item") if total else "No items yet")
        self._selected(self.items.currentItem())

    def _selected(self, item, *_):
        self.key = item.data(Qt.UserRole) if item else None
        self.shown = None
        if self.key is None:
            self.pages.setCurrentWidget(self.blank)
            filtered = bool(self.entries or self.category.currentIndex() or self.status.currentIndex() or self.search.text())
            archived_only = bool(self.entries and all(i.archived for i in self.entries.values())
                                 and not self.status.currentIndex() and not self.search.text())
            self.blank_title.setText("All items archived" if archived_only else
                                     "No matching items" if filtered else "Your catalog is empty")
            self.blank_note.setText("Choose Archived to view or restore an item." if archived_only else
                                    "Try another name or filter." if filtered else
                                    "Create an item or open a saved catalog. You can start without a model.")
            self.clear_filters.setVisible(filtered and not archived_only)
            return
        self.pages.setCurrentWidget(self.detail)
        history = self.entries[self.key].history
        with C.QSignalBlocker(self.versions):
            self.versions.clear()
            for rev in reversed(history):
                self.versions.addItem("Revision "+rev.revision, rev.version)
            self.versions.setCurrentIndex(0)
        self._revision()

    def _revision(self,*_):
        entry = self.entries[self.key]
        self.shown = snap = entry.history[self.versions.currentData()-1]
        prior = snap != entry.current
        d = snap.details
        status = "Archived" if entry.archived else "Earlier revision" if prior else "Active"
        self.category_label.setText(d.category+"   ·   "+status)
        self.title.setText(d.name)
        self.edit.setVisible(not entry.archived and not prior)
        self.archive.setVisible(not prior)
        self.archive.setText("Restore…" if entry.archived else "Archive…")
        self.archive.setAccessibleName(self.archive.text())
        pane = W.QWidget()
        info = box(pane,margins=(0,8,14,8),spacing=19)
        def fact(layout, key, value, *, unknown=False, small=False):
            line = box(spacing=5)
            line.addWidget(label(key, "muted"))
            display = selectable(value, "unknown" if unknown else "")
            display.setStyleSheet("font-size:12px;color:#626865" if small else
                                  "font-size:15px;color:#955e10" if unknown else "font-size:15px")
            line.addWidget(display)
            layout.addLayout(line,1 if layout.direction()==W.QBoxLayout.LeftToRight else 0)
        line = box(horizontal=True,spacing=12)
        fact(line,"Item reference",d.reference or "Unspecified")
        fact(line,"Quantity",d.amount,unknown=d.quantity is None)
        info.addLayout(line)
        note, source_hash = catalog_library.display_note(d)
        fact(info,"Library details" if source_hash else "Description",note or "No description")
        info.addWidget(rule())
        if snap.version > 1:
            prev = entry.history[snap.version-2]
            before = prev.details
            changes=[]
            for key, title in (("name","Name"), ("reference","Item reference"),
                               ("category","Category"), ("amount","Quantity")):
                a,b = getattr(before,key),getattr(d,key)
                if a!=b:
                    changes.append(title+"    "+(a or "Unspecified")+"  →  "+(b or "Unspecified"))
            if before.description!=d.description:
                changes.append("Description updated")
            fact(info,"Changes since revision "+prev.revision,"\n".join(changes))
        fact(info,"Item ID",snap.item_id,small=True)
        disclosure=action("Show revision details",lambda: toggle())
        disclosure.setStyleSheet("text-align:left;padding:0 4px;color:#4b5853")
        info.addWidget(disclosure,0,Qt.AlignLeft)
        extra=W.QWidget()
        additional=box(extra,spacing=10)
        if source_hash:
            fact(additional,"Recorded file SHA-256",source_hash[:32]+"\n"+source_hash[32:],small=True)
        fact(additional,"Catalog ID",snap.catalog_id,small=True)
        fact(additional,"Revision SHA-256",snap.sha256[:32]+"\n"+snap.sha256[32:],small=True)
        extra.hide()
        info.addWidget(extra)
        def toggle():
            expanded=extra.isHidden()
            extra.setVisible(expanded)
            disclosure.setText("Hide revision details" if expanded else "Show revision details")
            disclosure.setAccessibleName(disclosure.text())
            if expanded:
                C.QTimer.singleShot(0,extra,lambda: self.body.ensureWidgetVisible(extra))
        info.addStretch()
        self.body.setWidget(pane)
        self.body.verticalScrollBar().setValue(0)
        self.update_link()

    def update_link(self):
        snap = self.shown
        if not snap:
            return
        w = self.w
        item = self.entries[self.key]
        self.link.hide()
        if item.archived:
            note = "Archived. Existing receipts keep their snapshots."
        elif item.current != snap:
            note = "Earlier revision. Select the latest revision to pin it."
        elif not w.doc:
            note = "Open a part in Setup to pin this revision to a review."
        elif w.draft:
            note = "Apply or revert your setup changes before pinning."
        elif w.pin == snap:
            note = "Pinned to "+w.doc.title+"   ·   Revision "+snap.revision
        else:
            note = "Review   ·   "+w.doc.title
            if w.pin:
                note += "\nChanges require a new receipt."
            self.link.setText("Pin revision "+snap.revision)
            self.link.setAccessibleName(self.link.text())
            self.link.show()
        self.context.setText(note)

    def attach(self):
        if not self.shown or self.operation or not self.path or not self.w.doc or self.w.draft:
            return False
        try:
            cat.current(self.path,self.stamp)
            pin = self.book.snapshot(self.key,self.shown.version)
        except (OSError, ValueError) as exc:
            return self.fail(str(exc))
        if self.w.pin and self.w.pin != pin:
            answer = W.QMessageBox.question(self,"Pin to a new review",
                "Use this item in a new receipt? The saved review stays unchanged.",
                W.QMessageBox.Yes|W.QMessageBox.Cancel,W.QMessageBox.Cancel)
            if answer != W.QMessageBox.Yes:
                return False
            # The file may have changed while the modal question was open.
            try:
                cat.current(self.path,self.stamp)
            except cat.Conflict as exc:
                return self.fail(str(exc))
        return self.w.pin_item(pin)

    def begin_new(self):
        if not self.operation:
            self._start("create")

    def begin_duplicate(self):
        if self.shown and not self.operation:
            self._start("duplicate")

    def begin_edit(self):
        if self.operation or not self.shown:
            return
        entry = self.entries[self.key]
        if not entry.archived and entry.current == self.shown:
            self._start("edit")

    def _start(self, operation):
        self.fail()
        self.copy.hide()
        self.shelf.setEnabled(False)
        self.pages.setCurrentWidget(self.form)
        d = self.shown.details if operation != "create" else None
        self.name.setText(d.name if d else "")
        self.ref.setText(d.reference if operation == "edit" else "")
        self.kind.setCurrentIndex(self.kind.findText(d.category) if d else 0)
        self.quantity.setText(d.quantity if d and d.quantity is not None else "")
        self.units.setCurrentIndex(self.units.findText(d.units) if d and d.units else 0)
        self.description.setPlainText(d.description if d else "")
        self.form_heading.setText({"edit":"Edit item","create":"New item",
                                   "duplicate":"Duplicate item"}[operation])
        if operation == "edit":
            note = "Revision "+self.shown.revision+" → "+cat.letter(self.shown.version+1)+". Saved reviews keep their original revision."
        elif operation == "duplicate":
            note = "A new item ID will be created. Enter a different reference or leave it blank."
        else:
            note = "Revision A   ·   Choose where to save this catalog." if not self.path else "Revision A"
        self.form_sub.setText(note)
        self.submit.setText("Save item…" if not self.path else "Save revision" if operation=="edit" else "Save item")
        self.submit.setAccessibleName(self.submit.text())
        self.operation = operation
        self.baseline = self._values()
        self._changed()
        self.name.setFocus()
        self.name.selectAll()

    def _end(self):
        self.operation = None
        self.shelf.setEnabled(True)
        self.fail()
        self.copy.hide()

    def cancel_edit(self):
        if not self.operation:
            return
        self._end()
        self._selected(self.items.currentItem())
        self.focus_here().setFocus()
        self.changed.emit()

    def toggle_status(self):
        if self.operation or not self.key:
            return False
        entry = self.entries[self.key]
        if self.shown != entry.current:
            return False
        op = "restore" if entry.archived else "archive"
        prompt = ("Restore this item for new reviews?" if entry.archived else
                  "Archive this item? You can restore it later. Existing review receipts stay unchanged.")
        if W.QMessageBox.question(self, op.capitalize()+" item",prompt,
                W.QMessageBox.Yes|W.QMessageBox.Cancel,W.QMessageBox.Cancel) != W.QMessageBox.Yes:
            self.archive.setFocus()
            return False
        return self._publish(self.book.change(op, self.key), self.path, self.stamp)

    def _publish(self, candidate, path, expected):
        try:
            stamp = cat.save(path, candidate, expected)
        except core.SetupError as exc:
            self.copy.setVisible(bool(self.operation and self.path))
            return self.fail(str(exc))
        except (OSError, RuntimeError):
            self.copy.setVisible(bool(self.operation and self.path))
            return self.fail("Could not save this catalog. Check the folder and try again.")
        self.book, self.path, self.stamp = candidate, path, stamp
        self._end()
        self.refresh(candidate.changes[-1].item_id)
        self.items.setFocus()
        self.changed.emit()
        return True

    def choose_save(self, copy=False):
        if self.operation:
            return self.commit(copy=copy)
        if copy and self.path:
            target = self.destination()
            if target:
                return self._publish(self.book,target,None)
        return False

    def destination(self):
        suggested = picker.suggestion(self.path.stem if self.path else "Inventory", ".qcatalog", self.path)
        name,_ = W.QFileDialog.getSaveFileName(self, "Save catalog", suggested,
            "Create Mill catalog (*.qcatalog)", options=W.QFileDialog.DontConfirmOverwrite)
        if not name:
            return None
        path = Path(name)
        return path if path.suffix else path.with_suffix(".qcatalog")

    def commit(self, *, copy=False):
        if not self.operation or not self.dirty:
            return False
        try:
            details = cat.Details(*self._values())
            if self.operation == "edit":
                candidate = self.book.change("edit", self.key, details)
            else:
                candidate = self.book.change("create", details=details)
        except cat.CatalogError as exc:
            return self.fail(str(exc), exc.field)
        fresh = copy or not self.path
        target = self.destination() if fresh else self.path
        if not target:
            return False
        return self._publish(candidate, target, None if fresh else self.stamp)

    def choose_import(self):
        if self.operation:
            return self.fail("Save or cancel the draft before importing.")
        name, _ = W.QFileDialog.getOpenFileName(self, "Import inventory", str(picker.directory(self.path)),
                                                "Inventory and libraries (*.csv *.CSV *.tsv *.TSV *.json *.JSON *.tools *.TOOLS)")
        return self.import_path(Path(name)) if name else False

    def import_path(self, path):
        if self.operation:
            return self.fail("Save or cancel the draft before importing.")
        self.fail()
        try:
            if self.path:
                cat.current(self.path, self.stamp)
            source = catalog_library.read(path)
            dialog = ImportDialog(self, source, self.book)
            try:
                if dialog.exec() != W.QDialog.Accepted or not dialog.apply.isEnabled():
                    self.import_button.setFocus(Qt.OtherFocusReason)
                    return False
                plan = dialog.plan
                updates, skip = dialog.updates.isChecked(), dialog.skip.isChecked()
            finally:
                dialog.deleteLater()
            target = self.path
            if not target:
                suggested = picker.suggestion(source.path.stem, ".qcatalog", source.path)
                name, _ = W.QFileDialog.getSaveFileName(self, "Save imported catalog", suggested,
                    "Create Mill catalog (*.qcatalog)", options=W.QFileDialog.DontConfirmOverwrite)
                if not name:
                    return False
                target = Path(name)
                if not target.suffix:
                    target = target.with_suffix(".qcatalog")
            if plan.book is not self.book:
                return self.fail("The open catalog changed. Review the file again.")
            candidate, stamp = plan.apply(target, self.stamp, updates=updates, skip_issues=skip)
        except ValueError as exc:
            return self.fail(str(exc))
        except (OSError, RuntimeError):
            return self.fail("Cannot read or save these files. Check the folder and try again.")
        count = len(candidate.changes) - len(self.book.changes)
        self.book, self.path, self.stamp = candidate, target, stamp
        self.refresh(candidate.changes[-count].item_id)
        self.count.setText(f"Imported {count:,}    ·    {len(source.rows) - count:,} skipped")
        self.items.setFocus()
        self.changed.emit()
        return True

    def choose_export(self):
        if self.operation or not self.path or not self.items.count():
            return False
        keys = tuple(self.items.item(i).data(Qt.UserRole) for i in range(self.items.count()))
        path, stamp = self.path, self.stamp
        suggested = picker.suggestion(path.stem, ".csv", path)
        name, _ = W.QFileDialog.getSaveFileName(self,
            f"Export {len(keys):,} visible items · latest revisions", suggested,
            "Inventory (*.csv)", options=W.QFileDialog.DontConfirmOverwrite)
        if not name:
            return False
        target = Path(name)
        if not target.suffix:
            target = target.with_suffix(".csv")
        try:
            inventory.export(target, path, stamp, keys)
        except ValueError as exc:
            return self.fail(str(exc))
        except (OSError, RuntimeError):
            return self.fail("Cannot export here. Choose another folder.")
        self.fail()
        self.count.setText(f"Exported {len(keys):,} of {len(self.entries):,} items")
        return True

    def choose_open(self):
        if self.operation:
            return self.fail("Save or cancel the draft before opening another catalog.")
        name,_ = W.QFileDialog.getOpenFileName(self, "Open catalog", str(picker.directory(self.path)),
                                                "Create Mill catalog (*.qcatalog *.QCATALOG)")
        if name:
            return self.open_path(Path(name))
        return False

    def open_path(self, path):
        if self.operation:
            return self.fail("Save or cancel the draft before opening another catalog.")
        try:
            path = Path(path).absolute()
            cat.check(path.suffix.lower()==".qcatalog", "Choose a .qcatalog file.")
            candidate, stamp = cat.load(path)
        except (ValueError, OSError, RuntimeError):
            return self.fail("Cannot open this catalog. Check the file and its checksum. Current items retained.")
        self.book, self.path, self.stamp = candidate, path, stamp
        self.refresh()
        if not self.key and self.entries:
            self.status.setCurrentIndex(1)
        self.focus_here().setFocus()
        self.changed.emit()
        return True

    def new_book(self):
        if not self.operation:
            self.book = cat.Catalog.new()
            self.path = self.stamp = None
            self.refresh()
            self.add.setFocus()
            self.changed.emit()

    def confirm_close(self):
        if not self.dirty:
            return True
        result = W.QMessageBox.question(self,"Unsaved catalog item","Save this item before closing?",
            W.QMessageBox.Save|W.QMessageBox.Discard|W.QMessageBox.Cancel, W.QMessageBox.Cancel)
        if result == W.QMessageBox.Save:
            return self.commit()
        return result == W.QMessageBox.Discard

"""Local inventory keyed by complete, checked Create project bytes."""

from hashlib import sha256
import json
import re

from PySide6 import QtCore as C, QtWidgets as W

from studio import continuity, conversation, documents, transport
from studio.controls import button, label

FIELDS = ("Title", "Tags", "Material", "Fixture")
KEY = re.compile(r"([0-9a-f]{64})-([0-9]{6})\.json")
ERRORS = (OSError, ValueError, TypeError, KeyError, RecursionError, transport.Unavailable)


def encode(data):
    return (json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")


def describe(raw):
    project = conversation.parse_project(raw)
    models = project["models"]
    active = project["active"]
    spec = models[active - 1]["spec"]
    return dict(
        project_sha256=sha256(raw).hexdigest(),
        active=active,
        units=spec["units"],
        part=spec["kind"],
        parents=[m["base"] for m in models],
    )


def fields(title, tags, material, fixture):
    values = [title, tags, material, fixture]
    if any(type(v) is not str or len(v) > 96 or (v and not v.isprintable()) for v in values):
        raise ValueError
    title, tags, material, fixture = [v.strip() for v in values]
    parts = [s.strip() for s in tags.split(",")] if tags else []
    if not title or len(parts) > 10 or any(not s or len(s) > 32 for s in parts):
        raise ValueError
    if len(set(s.casefold() for s in parts)) != len(parts):
        raise ValueError
    return dict(title=title, tags=parts, material=material, fixture=fixture)


def folder(owner, create=False):
    root = owner.output / "Project catalog"
    if create and transport.check_private(owner.output):
        root.mkdir(mode=0o700, exist_ok=True)
    if root.is_symlink():
        raise ValueError
    if not root.exists() and not create:
        return None
    if (
        not transport.check_private(owner.output)
        or not transport.check_private(root)
        or root.lstat().st_mode & 0o077
    ):
        raise ValueError
    return root


def versions(root):
    current = {}
    if root:
        for path in root.iterdir():
            match = KEY.fullmatch(path.name)
            if match:
                current[match[1]] = max(int(match[2]), current.get(match[1], 0))
    return current


def record_path(root, key, version):
    return root / f"{key}-{version:06d}.json"


def read_record(root, key, version):
    raw = documents.read_document(record_path(root, key, version), 8192)
    data = json.loads(raw.decode("utf-8"))
    if not isinstance(data, dict) or not isinstance(data["tags"], list) or version < 1:
        raise ValueError
    labels = fields(data["title"], ",".join(data["tags"]), data["material"], data["fixture"])
    active, parents = data["active"], data["parents"]
    if (
        type(active) is not int
        or type(parents) is not list
        or not 1 <= active <= len(parents) <= conversation.MAX_MODELS
        or any(type(p) is not int or not (1 if i else 0) <= p <= i for i, p in enumerate(parents))
        or data["part"] not in ("plate", "angle", "flange")
    ):
        raise ValueError
    result = dict(
        labels,
        project_sha256=key,
        active=active,
        parents=parents,
        units="mm",
        part=data["part"],
        edition=version,
    )
    if raw != encode(result):
        raise ValueError
    return result


def checked(owner, row, current=None):
    root = folder(owner)
    key, edition = row["project_sha256"], row["edition"]
    if current is None:
        current = versions(root)
    if not root or current.get(key) != edition or read_record(root, key, edition) != row:
        raise ValueError
    raw = documents.read_document(root / (key + ".createproject"), conversation.PROJECT_LIMIT)
    if any(row[k] != v for k, v in describe(raw).items()):
        raise ValueError
    return raw


def edit(parent, owner, existing=None):
    selected = parent.table.currentItem()
    if existing is None:
        raw, recheck = continuity.snapshot(owner)
        recheck()
        identity = describe(raw)
        root = folder(owner)
        version = versions(root).get(identity["project_sha256"], 0)
        if key_in_catalog := parent.rows.get(identity["project_sha256"]):
            if version != key_in_catalog["edition"]:
                raise ValueError
        if version:
            existing = read_record(root, identity["project_sha256"], version)
            if raw != checked(owner, existing):
                raise ValueError
    else:
        raw = checked(owner, existing)
        identity = describe(raw)
        version = existing["edition"]

        def recheck():
            if parent.table.currentItem() is not selected:
                raise ValueError
            checked(owner, existing)

    key = identity["project_sha256"]
    panel = W.QDialog(parent)
    panel.setWindowTitle("Edit project details" if existing else "Save a local copy")
    form = W.QFormLayout(panel)
    form.setSpacing(12)
    form.addRow(
        label(
            f"{identity['part'].title()}    ·    R{identity['active']:02d}    ·    mm    ·    {key[:16]}",
            "name",
        )
    )
    inputs = []
    for name in FIELDS:
        field = W.QLineEdit()
        field.setAccessibleName(name)
        if existing:
            value = existing[name.lower()]
            field.setText(",".join(value) if name == "Tags" else value)
        field.setPlaceholderText({"Title": "Required", "Tags": "Comma separated"}.get(name, "Optional label"))
        form.addRow(name, field)
        inputs.append(field)
    form.addRow(
        label(
            "This copy includes every revision. The name and tags stay on this Mac unless you export the list.",
            "muted",
            True,
        )
    )
    status = label("", "warning", True)
    form.addRow(status)

    def validate():
        try:
            fields(*(f.text() for f in inputs))
        except ValueError:
            status.setText(
                "Use a title, up to 96 characters per field and up to 10 distinct tags of 1–32 characters."
            )
            return
        panel.accept()

    form.addRow(
        button("Cancel", panel.reject),
        button("Save details" if existing else "Save copy", validate, role="primary"),
    )
    inputs[0].setFocus()
    try:
        if not panel.exec():
            return None
        values = fields(*(f.text() for f in inputs))
    finally:
        panel.deleteLater()
    if not owner.project_ready() or version >= 999999 or versions(folder(owner)).get(key, 0) != version:
        raise ValueError
    recheck()
    root = folder(owner, create=True)
    path = root / (key + ".createproject")
    if path.exists():
        if documents.read_document(path, conversation.PROJECT_LIMIT) != raw:
            raise ValueError
    else:
        documents.publish(path, raw, before_write=recheck)
    result = dict(identity, **values, edition=version + 1)
    documents.publish(record_path(root, key, version + 1), encode(result), before_write=recheck)
    return key


class Catalog(W.QDialog):
    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self.resize(844, 488)
        self.setWindowTitle("Organize projects")
        box = W.QVBoxLayout(self)
        box.setContentsMargins(22, 18, 22, 18)
        box.setSpacing(12)
        box.addWidget(label("Saved project copies", "lead"))
        bar = W.QHBoxLayout()
        self.search = W.QLineEdit()
        self.search.setPlaceholderText("Search by title, tag, material, fixture or revision")
        self.search.setAccessibleName("Search saved projects")
        bar.addWidget(self.search, 1)
        self.add = button("Save a local copy…", lambda: self.perform("add"), role="primary")
        self.add.setEnabled(owner.index >= 0)
        self.add.setToolTip(
            "Create or open a part before saving a copy."
            if owner.index < 0
            else "Save all revisions with a title and optional tags."
        )
        bar.addWidget(self.add)
        box.addLayout(bar)
        self.table = W.QTreeWidget()
        self.table.setAccessibleName("Saved projects on this Mac")
        self.table.setRootIsDecorated(False)
        self.table.setAlternatingRowColors(True)
        self.table.setStyleSheet(
            "QTreeWidget{background:white;border:1px solid #d8dfeb;alternate-background-color:#f5f8fc} QTreeWidget::item{padding:8px} QTreeWidget::item:selected{background:#153ff2;color:white}"
        )
        self.table.setHeaderLabels(["Title", "Revision", "Part", "Material", "Fixture", "Tags"])
        for i, width in enumerate((180, 100, 92, 112, 112)):
            self.table.setColumnWidth(i, width)
        self.table.setSortingEnabled(True)
        self.table.sortItems(0, C.Qt.AscendingOrder)
        box.addWidget(self.table, 1)
        self.detail = label("", "muted", True)
        self.detail.setMinimumWidth(0)
        self.detail.setTextFormat(C.Qt.PlainText)
        box.addWidget(self.detail)
        actions = W.QHBoxLayout()
        self.update_labels = button("Edit details…", lambda: self.perform("edit"), role="line")
        self.export = button("Export list as JSON…", lambda: self.perform("export"), role="line")
        self.open_project = button("Open project", lambda: self.perform("open"), role="primary")
        actions.addWidget(button("Close", self.reject))
        actions.addStretch()
        for control in (self.update_labels, self.export, self.open_project):
            actions.addWidget(control)
        box.addLayout(actions)
        self.table.currentItemChanged.connect(self.selected)
        self.table.itemActivated.connect(lambda *_: self.perform("open"))
        self.search.textChanged.connect(self.filter)
        self.reload()
        self.search.setFocus()

    def reload(self, focus=None):
        self.rows = {}
        self.skipped = 0
        try:
            root = folder(self.owner)
            for key, version in versions(root).items():
                try:
                    self.rows[key] = read_record(root, key, version)
                except ERRORS:
                    self.skipped += 1
        except ERRORS:
            self.skipped += 1
        self.search.clear()
        self.filter()
        if focus:
            for i in range(self.table.topLevelItemCount()):
                item = self.table.topLevelItem(i)
                if item.data(0, C.Qt.UserRole) == focus:
                    self.table.setCurrentItem(item)
                    break

    def filter(self):
        self.table.clear()
        terms = self.search.text().casefold().split()
        for key, row in self.rows.items():
            cells = [
                row["title"],
                f"R{row['active']:02d} · mm",
                row["part"].title(),
                row["material"],
                row["fixture"],
                ", ".join(row["tags"]),
            ]
            searchable = " ".join(cells + [key, f"revision {row['active']}"]).casefold()
            if all(term in searchable for term in terms):
                item = W.QTreeWidgetItem(cells)
                item.setData(0, C.Qt.UserRole, key)
                self.table.addTopLevelItem(item)
        if self.table.topLevelItemCount():
            self.table.setCurrentItem(self.table.topLevelItem(0))
        self.selected()

    def selected(self, *_):
        item = self.table.currentItem()
        self.open_project.setEnabled(bool(item))
        self.update_labels.setEnabled(bool(item))
        self.export.setEnabled(bool(self.table.topLevelItemCount()))
        if item:
            key = item.data(0, C.Qt.UserRole)
            row = self.rows[key]
            count = len(row["parents"])
            revisions = "1 revision" if count == 1 else f"{count} revisions"
            msg = f"{row['title']}   ·   {revisions}   ·   Opens at R{row['active']:02d}"
            self.detail.setToolTip(f"Project SHA-256 {key} · Details version {row['edition']}")
        else:
            self.detail.setToolTip("")
            msg = (
                "No projects match. Try another search."
                if self.rows
                else "Create or open a part, then choose Save a local copy… to keep it here."
            )
        if self.skipped:
            msg += "   Some copies couldn’t be verified. Check the Project catalog folder."
        self.detail.setText(msg)

    def results(self):
        return [
            self.rows[self.table.topLevelItem(i).data(0, C.Qt.UserRole)]
            for i in range(self.table.topLevelItemCount())
        ]

    def perform(self, action):
        if not self.owner.project_ready():
            return
        item = self.table.currentItem()
        row = self.rows[item.data(0, C.Qt.UserRole)] if item else None
        try:
            if action in ("add", "edit"):
                if (action == "edit" and not row) or (action == "add" and self.owner.index < 0):
                    return
                key = edit(self, self.owner, row if action == "edit" else None)
                if key:
                    self.reload(key)
            elif action == "open" and row:
                if (
                    self.owner.safe_to_replace()
                    and self.owner.project_ready()
                    and item is self.table.currentItem()
                ):
                    raw = checked(self.owner, row)
                    self.accept()
                    self.owner.clear_status()
                    self.owner.load_session(raw, project_file=True)
            elif action == "export" and row:
                self.export_index()
        except ERRORS:
            self.detail.setText(
                "Couldn’t verify or save this copy. Reopen Organize projects and try a new file name."
            )

    def export_index(self):
        rows = self.results()
        answer = W.QMessageBox.question(
            self,
            "Export project list?",
            f"Include all {len(rows)} visible entries? The JSON includes titles, tags, materials, fixtures, "
            "units, project hashes and revision links. Project files, geometry, chat and paths stay local.",
            W.QMessageBox.Yes | W.QMessageBox.Cancel,
            W.QMessageBox.Cancel,
        )
        if answer != W.QMessageBox.Yes:
            return

        def verify():
            if not self.owner.project_ready() or self.results() != rows:
                raise ValueError
            current = versions(folder(self.owner))
            for record in rows:
                checked(self.owner, record, current)

        verify()
        data = encode(dict(format="create.catalog/1", entries=rows))
        if documents.new_document(self, "Save project list", "Catalog.json", data, before_write=verify):
            self.detail.setText(f"Exported {len(rows)} entries to a JSON file.")


def show(owner):
    if owner.project_ready():
        dialog = Catalog(owner)
        try:
            dialog.exec()
        finally:
            dialog.deleteLater()

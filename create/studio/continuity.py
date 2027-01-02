"""Local project browser and revision selection. No change to create.project/1."""

from datetime import datetime, timezone
import os
from pathlib import Path
from uuid import uuid4

from PySide6 import QtCore as C, QtWidgets as W
from studio import conversation, documents, transport
from viewer import number


def recovery_folder(owner):
    return owner.output / "Project recovery"


def snapshot(owner):
    revisions = tuple(owner.revisions)
    active = owner.index + 1
    parents = [owner.parent_number(i + 1) for i in range(len(revisions))]

    def recheck():
        if not owner.project_ready() or active != owner.index + 1 or tuple(owner.revisions) != revisions:
            raise ValueError("The selected project changed. Save again.")
        for item in revisions:
            documents.checked_set(owner.output, item)

    raw = conversation.encode_project(
        revisions, parents, active, lambda item: documents.checked_file(owner.output, item, "part.zip")[1]
    )
    return raw, recheck


def checkpoint(owner):
    """Write a distinct, verified, private copy on each explicit request."""
    if not owner.project_ready() or owner.index < 0:
        return
    owner.clear_status()
    try:
        raw, check = snapshot(owner)
        if not transport.check_private(owner.output):
            raise ValueError
        folder = recovery_folder(owner)
        folder.mkdir(mode=0o700, exist_ok=True)
        if not transport.check_private(folder) or folder.lstat().st_mode & 0o077:
            raise ValueError
        kind = owner.revisions[0]["spec"]["kind"]
        date = datetime.now(timezone.utc).strftime("%Y-%m-%d-%H%M%S")
        name = f"{kind}-R{owner.index + 1:02d}-{date}-{uuid4().hex[:10]}.createproject"
        documents.publish(folder / name, raw, before_write=check)
        owner.notify_status(
            f"Project backed up with R{owner.index + 1:02d} selected. Find it in File → Browse backups…"
        )
    except (OSError, ValueError, transport.Unavailable):
        owner.warn("Couldn’t back up this project. Check disk space or use File → Save project as…")


def dimension(key):
    names = {
        "inset_x": "Horizontal inset",
        "inset_y": "Vertical inset",
        "bolt_circle": "Bolt circle diameter",
    }
    return names.get(key, key.replace("_", " ").capitalize())


def unit(key):
    return "" if key == "bolt_count" else " mm"


def summary(spec):
    return " · ".join(
        f"{dimension(key)} {number(value)}{unit(key)}"
        for key, value in spec.items()
        if key not in ("kind", "units") and value
    )


def revision_text(model, previous, name):
    """Use the same short row in both pickers and keep full measurements searchable."""
    spec = model["spec"]
    if not previous or previous["kind"] != spec["kind"]:
        return f"{name} · {model['size']}", summary(spec)
    changes = [
        f"{dimension(key)} {number(previous.get(key, 0))} → {number(value)}{unit(key)}"
        for key, value in spec.items()
        if key not in ("kind", "units") and previous.get(key) != value
    ]
    detail = "   ·   ".join(changes) or "No dimension changes"
    if len(changes) < 2:
        return detail, detail
    return f"{len(changes)} dimensions changed", detail


def browser(owner, *, library=False):
    if not owner.project_ready() or (not library and owner.index < 0):
        return
    dialog = W.QDialog(owner)
    dialog.setWindowTitle("Browse backups" if library else "Revision history")
    dialog.resize(790, 465)
    layout = W.QVBoxLayout(dialog)
    layout.setContentsMargins(24, 22, 24, 20)
    layout.setSpacing(13)
    title = W.QLabel("Project backups" if library else f"Revision history   ·   Using R{owner.index + 1:02d}")
    title.setStyleSheet("font-size:20px;font-weight:600;color:#152238")
    layout.addWidget(title)
    hint = W.QLabel(
        "Open a backup from this Mac or choose a folder with saved projects."
        if library
        else "Choose a revision to edit or export. Later revisions stay in the project."
    )
    hint.setWordWrap(True)
    layout.addWidget(hint)
    tools = W.QHBoxLayout()
    layout.addLayout(tools)
    search = W.QLineEdit()
    search.setPlaceholderText("Search by file name" if library else "Search by revision, dimension or change")
    search.setAccessibleName(search.placeholderText())
    tools.addWidget(search, 1)
    sort = W.QComboBox()
    sort.addItems(
        ["Recently modified", "Name A–Z", "Oldest first"] if library else ["Newest first", "Oldest first"]
    )
    sort.setAccessibleName("Sort projects" if library else "Sort revisions")
    tools.addWidget(sort)
    folder = recovery_folder(owner)
    rows = []
    if library:
        choose = W.QPushButton("Choose folder…")
        recover = W.QPushButton("Show backups")
        tools.addWidget(choose)
        tools.addWidget(recover)
    table = W.QTreeWidget()
    table.setAccessibleName(dialog.windowTitle())
    table.setRootIsDecorated(False)
    table.setAlternatingRowColors(True)
    table.setStyleSheet(
        "QTreeWidget{border:1px solid #d8dfeb;background:white;alternate-background-color:#f5f8fc;color:#152238} QTreeWidget::item{padding:8px 4px} QTreeWidget::item:selected{background:#153ff2;color:white}"
    )
    table.setHeaderLabels(
        ["Modified (UTC)", "Project file"] if library else ["Revision", "Based on", "What changed"]
    )
    table.setColumnWidth(0, 172 if library else 150)
    if not library:
        table.setColumnWidth(1, 100)
    layout.addWidget(table, 1)
    info = W.QLabel()
    info.setTextFormat(C.Qt.PlainText)
    info.setWordWrap(True)
    layout.addWidget(info)
    bottom = W.QHBoxLayout()
    layout.addLayout(bottom)
    cancel = W.QPushButton("Cancel")
    cancel.clicked.connect(dialog.reject)
    bottom.addWidget(cancel)
    bottom.addStretch()
    accept = W.QPushButton("Open project" if library else "Use this revision")
    accept.setProperty("role", "primary")
    bottom.addWidget(accept)
    accept.setDefault(True)
    accept.clicked.connect(dialog.accept)
    table.itemActivated.connect(lambda *_: dialog.accept())
    history = tuple(owner.revisions)
    empty = "Create or open a part to see its revisions."

    def selected():
        item = table.currentItem()
        accept.setEnabled(item is not None)
        if item:
            info.setText(item.data(0, C.Qt.UserRole + 1))

    def refresh():
        table.clear()
        visible = [
            r
            for r in rows
            if all(
                term in (r[1][-1] if library else " ".join(r[1]) + " " + r[2]).casefold()
                for term in search.text().casefold().split()
            )
        ]
        order = sort.currentIndex()
        visible.sort(
            key=lambda r: r[1][-1].casefold() if library and order == 1 else r[0], reverse=order == 0
        )
        for _, labels, detail, key in visible:
            item = W.QTreeWidgetItem(table, labels)
            item.setToolTip(len(labels) - 1, detail if not library else "")
            item.setData(0, C.Qt.UserRole, key)
            item.setData(0, C.Qt.UserRole + 1, detail)
        if visible:
            pos = next((i for i, r in enumerate(visible) if r[3] == owner.index + 1), 0)
            table.setCurrentItem(table.topLevelItem(pos))
        else:
            info.setText("No matches. Try a different search." if rows else empty)
        selected()

    def scan(path):
        nonlocal folder, empty
        folder = path
        rows.clear()
        if path == recovery_folder(owner) and path.is_symlink():
            empty = "Recovery folder unavailable. Choose a local folder."
            refresh()
            return
        title.setText("Project backups" if path == recovery_folder(owner) else "Saved projects")
        empty = "No projects here. Choose a folder or save a project first."
        try:
            with os.scandir(path) as entries:
                for entry in entries:
                    if entry.name.lower().endswith(".createproject") and entry.is_file(follow_symlinks=False):
                        stamp = entry.stat(follow_symlinks=False).st_mtime_ns
                        date = datetime.fromtimestamp(stamp / 1e9, timezone.utc).strftime("%Y-%m-%d  %H:%M")
                        rows.append((stamp, [date, entry.name], entry.path, entry.path))
        except FileNotFoundError:
            empty = "No backups yet. Choose File → Back up project to save one."
        except (OSError, ValueError, OverflowError):
            empty = "Couldn’t read this folder. Choose another local folder."
        search.clear()
        refresh()

    def browse():
        path = W.QFileDialog.getExistingDirectory(dialog, "Choose a project folder", str(folder))
        if path:
            scan(Path(path))

    if library:
        choose.clicked.connect(browse)
        recover.clicked.connect(lambda: scan(recovery_folder(owner)))
        scan(folder)
    else:
        for n, model in enumerate(history, 1):
            base = owner.parent_number(n)
            previous = history[base - 1]["spec"] if base else None
            change, measurements = revision_text(model, previous, owner.revision_label(n))
            label = f"R{n:02d}" + ("  ·  Current" if n == owner.index + 1 else "")
            labels = [label, f"R{base:02d}" if base else "—", change]
            detail = f"R{n:02d}   ·   Based on R{base:02d}" if base else f"R{n:02d}   ·   First revision"
            detail += "\n" + measurements
            rows.append((n, labels, detail, n))
        refresh()
    search.textChanged.connect(refresh)
    sort.currentIndexChanged.connect(refresh)
    table.itemSelectionChanged.connect(selected)
    try:
        search.setFocus()
        if not dialog.exec() or not table.currentItem() or not owner.project_ready():
            return
        key = table.currentItem().data(0, C.Qt.UserRole)
        if library:
            raw = documents.read_document(key, conversation.PROJECT_LIMIT)
            conversation.parse_project(raw)
            if owner.safe_to_replace() and owner.project_ready():
                owner.clear_status()
                owner.load_session(raw, project_file=True)
        elif history == tuple(owner.revisions):
            documents.checked_set(owner.output, history[key - 1])
            owner.show_revision(key)
    except (OSError, ValueError, transport.Unavailable):
        owner.clear_status()
        owner.warn("Couldn’t verify that selection. Your active revision is unchanged.")
    finally:
        dialog.deleteLater()

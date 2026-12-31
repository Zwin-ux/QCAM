"""Offline review metadata. Never pass a declaration to the interpreter."""
from pathlib import Path

from qcam_core import provenance as core
from . import project
from . import picker
from .qt_compat import QtWidgets as W, Qt

PRODUCTS = (("Fusion", "FUS"), ("Mastercam", "MC"),
            ("SOLIDWORKS CAM", "SWC"), ("HSMWorks", "HSM"), ("FreeCAD CAM", "FC"))
# Keep the established context keys on disk and use current captions in Qt.
CONTROLS = (("NGC", "NGC"), ("Classic", "CHC"))
SOURCE = ("product", "build", "edition", "host", "post_id", "post_revision",
          "post_family", "post_sha256", "settings_sha256")
TARGET = ("model", "family", "release", "configuration_sha256", "options_sha256",
          "initial_state_sha256")
EXT = ".qcontext.json"


def label(text, style=""):
    item = W.QLabel()
    item.setObjectName(style)
    item.setTextFormat(Qt.PlainText)
    item.setText(text)
    item.setWordWrap(True)
    return item


class ContextDialog(W.QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.token = window.context_token()
        self.artifact = window.context_artifact()
        self.setWindowTitle("Create · Review context")
        self.setObjectName("review")
        self.setStyleSheet("""
            QDialog#review {background:white;}
            QTabWidget::pane {border:0;border-top:1px solid #e3e5e6;}
            QTabBar::tab:selected {background:#edf5f2;color:#006951;}
            QTabBar::tab:focus {border-bottom:2px solid #00795d;}
        """)
        self.resize(706, 558)
        layout = W.QVBoxLayout(self)
        layout.setContentsMargins(24, 18, 24, 18)
        layout.setSpacing(10)
        layout.addWidget(label("Review context", "title"))
        layout.addWidget(label("These declarations describe the original STEP file.", "muted"))
        self.previous = window.context_manifest
        self.fields = {}
        self.tabs = W.QTabWidget()
        layout.addWidget(self.tabs, 1)
        self._page("Declaration", [
            ("product", "CAM source", PRODUCTS), ("model", "Intended model", (("Haas VF-2SS", "VF-2SS"),)),
            ("family", "Intended control", CONTROLS), ("release", "Control release", None)])
        hint = label("These labels record your intended comparison. "
                     "Classic control applicability to this model is unknown.", "muted")
        self.tabs.widget(0).layout().addWidget(hint, 4, 0, 1, 2)
        self._page("Source and post", [
            ("build", "Application build", None), ("edition", "Edition", None),
            ("host", "Host build", None), ("post_id", "Post ID", None),
            ("post_revision", "Post revision", None), ("post_family", "Post family", CONTROLS)])
        self._page("Fingerprints", [(k, title+" · SHA-256", None) for k, title in (
            ("post_sha256", "Post"), ("settings_sha256", "Post settings"),
            ("configuration_sha256", "Configuration"), ("options_sha256", "Options"),
            ("initial_state_sha256", "Initial state"))])
        evidence = W.QWidget()
        col = W.QVBoxLayout(evidence)
        self.missing = label("")
        col.addWidget(self.missing)
        self.identity = W.QPlainTextEdit()
        self.identity.setReadOnly(True)
        self.identity.setStyleSheet("font-size:13px;background:#f5f6f7;padding:8px;")
        self.identity.setTabChangesFocus(True)
        self.identity.setAccessibleName("Artifact identity")
        self.identity.setPlainText("\n".join(k.replace("_", " ").capitalize().replace("sha256", "SHA-256")+"   "+str(v or "—")
                                              for k, v in self.artifact.items()))
        col.addWidget(self.identity)
        self.tabs.addTab(evidence, "Evidence")
        self.status = label("", "warning")
        self.message = label("", "muted")
        layout.addWidget(self.status)
        layout.addWidget(self.message)
        row = W.QHBoxLayout()
        layout.addLayout(row)

        def action(title, callback):
            item = W.QPushButton(title)
            item.setAutoDefault(False)
            item.clicked.connect(lambda checked=False: callback())
            row.addWidget(item)
            return item

        self.load_button = action("&Load context…", self._load)
        self.save_button = action("&Save context as…", self._save)
        row.addStretch()
        self.cancel_button = action("Cancel", self.reject)
        self.apply_button = action("Rebind" if window.context_stale else "Apply", self.apply_context)
        self.apply_button.setDefault(True)
        self.apply_button.setObjectName("primary")
        self.ready = bool(self.artifact["kind"] == "step" or self.artifact["setup_sha256"])
        self.load_button.setEnabled(self.ready)
        self.save_button.setEnabled(self.ready and not window.context_stale)
        self.apply_button.setEnabled(self.ready)
        self.refresh()
        self.fields["product"].setFocus()

    def _page(self, title, specs):
        page = W.QWidget()
        grid = W.QGridLayout(page)
        grid.setContentsMargins(4, 14, 4, 4)
        grid.setColumnStretch(1, 1)
        grid.setHorizontalSpacing(24)
        for i, (key, caption, choices) in enumerate(specs):
            old = self.previous
            value = old["source" if key in SOURCE else "target"][key] if old else None
            if choices:
                field = W.QComboBox()
                field.addItem("Unknown", None)
                for name, code in choices:
                    field.addItem(name, code)
                field.setCurrentIndex(field.findData(value) if value else 0)
                field.currentIndexChanged.connect(self.refresh)
            else:
                field = W.QLineEdit(value or "")
                field.setPlaceholderText("Unknown")
                field.textChanged.connect(self.refresh)
            field.setAccessibleName(caption)
            field.setObjectName(key)
            self.fields[key] = field
            name = label(caption)
            name.setWordWrap(False)
            name.setBuddy(field)
            grid.addWidget(name, i, 0)
            grid.addWidget(field, i, 1)
        grid.setRowStretch(len(specs), 1)
        self.tabs.addTab(page, title)

    def _candidate(self):
        def get(key):
            widget = self.fields[key]
            return widget.currentData() if isinstance(widget, W.QComboBox) else widget.text() or None

        source = {key: get(key) for key in SOURCE}
        source["origin"] = "declared" if any(source.values()) else "unknown"
        if self.previous and all(self.previous["source"][key] == source[key] for key in SOURCE):
            source["origin"] = self.previous["source"]["origin"]
        source["schema"] = "qcam.cam-source/1"
        target = {key: get(key) for key in TARGET}
        target.update(schema="qcam.control-profile/1", revision=1)
        record = dict(schema="qcam.review-context/1", artifact=self.artifact,
                      source=source, target=target)
        return core.validate_manifest(project.encoded(record), self.artifact["raw_sha256"])

    def refresh(self, *_):
        self.missing.setText("Incomplete or conflicting declaration.")
        if not self.ready:
            self.status.setText(("Context stale" if self.window.context_stale else "Setup unknown") + " · E0 · Unverified")
            self.message.setText("Apply any pending offsets and run this revision before binding context.")
            return
        try:
            data = self._candidate()
            missing = core.evidence_status(data)["missing"]
            groups = []
            for group, title in (("source", "Missing source fields"), ("target", "Missing control fields")):
                names = [name.split(".")[-1].replace("_", " ").replace("sha256", "SHA-256")
                         for name in missing if name.startswith(group+".")]
                groups.append(title+" · "+(", ".join(names) or "None"))
            self.missing.setText("\n".join(groups)+"\nNo independent observations.")
            row = core.row_id(data) or "Unassigned"
            self.status.setText(row+"   ·   Producer E0   ·   Reference E0   ·   Applicability unknown   ·   Unverified")
            self.message.setText("Context stale · Rebind to the current revision and setup."
                                 if self.window.context_stale else
                                 f"{len(missing)} missing fields in Evidence. Use labels only. Omit paths, serials and program text.")
        except (ValueError, TypeError):
            self.status.setText("Unverified · Check the declaration")
            self.message.setText("Check post and control families, plain labels and lowercase SHA-256 values.")

    def _commit(self, operation, path=None):
        if self.result() or not self.isVisible() or not self.ready or self.token != self.window.context_token():
            self.message.setText("Review changed or unavailable. Close and reopen Context.")
            return False
        try:
            if path is not None:
                path = Path(path)
                if not path.is_absolute() or not path.name.lower().endswith(EXT):
                    raise ValueError
            if operation == "load":
                if not path.is_file():
                    raise ValueError
                with path.open("rb") as stream:
                    data = core.validate_manifest(stream.read(65537), self.artifact["raw_sha256"])
                if data["artifact"] != self.artifact:
                    raise ValueError
            else:
                data = self._candidate()
            digest = core.review_digest(data)
            if operation == "save":
                if self.window.context_stale:
                    raise ValueError
                project._publish(path, project.encoded(data))
        except FileExistsError:
            self.message.setText("Choose a new name. Existing files are never replaced.")
            return False
        except (OSError, ValueError, TypeError, RecursionError):
            self.message.setText("Context unchanged. Check the .qcontext.json file, declaration and active setup.")
            return False
        self.window.bind_context(data, digest)
        self.accept()
        return True

    def apply_context(self):
        return self._commit("apply")

    def save_context(self, path):
        return self._commit("save", path)

    def load_context(self, path):
        return self._commit("load", path)

    def _load(self):
        path, _ = W.QFileDialog.getOpenFileName(self, "Load context", "", "Review context (*.qcontext.json)")
        if path:
            self.load_context(path)

    def _save(self):
        path, _ = W.QFileDialog.getSaveFileName(self, "Save new context", picker.suggestion("Review", EXT),
                                                "Review context (*.qcontext.json)")
        if path:
            self.save_context(path)

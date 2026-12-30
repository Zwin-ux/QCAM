"""Reversible component changes and measured static overlap in the installed pose."""

from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6 import QtCore as C, QtWidgets as W

from studio import assembly_data, context_mesh, documents, transport
from studio.controls import label, button, row, rule, Selector

_FAILURES = (
    ValueError,
    OSError,
    KeyError,
    TypeError,
    IndexError,
    OverflowError,
    RecursionError,
    transport.Unavailable,
)


def _amount(volume):
    if not volume:
        return "0"
    if volume < 0.001:
        return f"{volume:.4g}"
    return f"{volume:,.3f}".rstrip("0").rstrip(".")


def _tone(widget, role):
    widget.setProperty("role", role)
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.updateGeometry()


class InContext(W.QFrame):
    def __init__(self, page):
        super().__init__()
        self.page = page
        self.owner = page.owner
        self.task = self.temp = self.revision = self.version = self.report = None
        self.path = self.displayed = None
        self.witnesses = {}
        self.active = False
        self.timer = C.QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.fallback)
        self.setFixedHeight(50)
        layout = row(self, (16, 3, 15, 3), 8)
        self.base = button("Original", lambda: self.preview(False), role="tab")
        self.edited = button("Revision", lambda: self.preview(True), role="tab")
        for action in (self.base, self.edited):
            action.setCheckable(True)
            layout.addWidget(action)
        self.message = label("", "muted", True)
        self.message.setMinimumWidth(1)
        layout.addWidget(self.message, 1)
        self.details = button("Check", self.reveal, role="line", tip="Show the static overlap check")
        self.details.hide()
        layout.addWidget(self.details)
        self.hide()

    def summary(self):
        """Place the check above the assembly groups in their scrolling column."""
        self.box = box = W.QWidget()
        col = row(box, (0, 1, 0, 8), 8, True)
        self.badge = label("", "warning", True)
        self.badge.setProperty("notice", True)
        self.badge.setMargin(11)
        self.badge.setMinimumWidth(1)
        self.datum = label("", "muted", True)
        self.datum.setMinimumWidth(1)
        self.item = Selector()
        self.item.setAccessibleName("Overlapping neighbor")
        self.item.setSizeAdjustPolicy(W.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.item.setMinimumContentsLength(8)
        self.item.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Fixed)
        self.item.currentIndexChanged.connect(self.select_neighbor)
        self.peer_name = label("", "name", True)
        self.peer_name.setMinimumWidth(1)
        self.change = label("", "lead", True)
        self.change.setMinimumWidth(1)
        for w in (self.badge, self.datum, self.item, self.peer_name, self.change):
            col.addWidget(w)
        choices = row(gap=5)
        self.pair = button("Isolate pair", self.toggle_pair, role="line", tip="Show just the two solids")
        self.volume_only = button("Overlap only", self.toggle_volume, role="line")
        for action in (self.pair, self.volume_only):
            action.setCheckable(True)
            choices.addWidget(action)
        col.addLayout(choices)
        self.legend = label("", "muted", True)
        self.legend.setMinimumWidth(1)
        self.scope = label("", "small", True)
        self.scope.setMinimumWidth(1)
        col.addWidget(self.legend)
        col.addWidget(self.scope)
        self.restore = button("", self.suggest, role="line")
        self.save = button(
            "Save check…", self.export, role="line", tip="Save revision and static overlap evidence as JSON"
        )
        col.addWidget(self.restore)
        col.addWidget(self.save)
        self.feedback = label("", "muted", True)
        self.feedback.setMinimumWidth(1)
        col.addWidget(self.feedback)
        col.addSpacing(4)
        col.addWidget(rule())
        box.hide()
        return box

    def reveal(self):
        self.page.scroll.verticalScrollBar().setValue(0)
        (self.pair if self.pair.isVisible() else self.save).setFocus(C.Qt.OtherFocusReason)

    def clear(self):
        self.timer.stop()
        process, self.task = self.task, None
        self.page.view.dispose(process)
        if self.temp:
            self.temp.cleanup()
            self.temp = None
        self.revision = self.version = self.report = self.displayed = None
        self.path = None
        self.witnesses = {}
        self.active = False
        self.details.hide()
        self.hide()

    def valid(self):
        revision = self.revision
        assembly_data.check(
            self.page.key == self.owner.project_key
            and self.owner.index == self.version - 1
            and self.owner.revisions[self.version - 1] is revision
        )
        files = documents.checked_set(self.owner.output, revision)
        assembly_data.check(json.loads(files["parameters.json"]) == revision["spec"] and revision["step"])
        return files

    def compare(self, revision, n):
        self.revision = revision
        self.version = n
        _tone(self.message, "muted")
        self.message.setText("Checking installed position against neighboring solids…")
        self.base.setEnabled(False)
        self.base.setChecked(True)
        self.edited.setEnabled(False)
        self.edited.setChecked(False)
        self.edited.setText(f"Rev {n:02d}")
        self.edited.setAccessibleName(f"Preview revision {n:02d}")
        self.show()
        self.page.rebuild.hide()
        self.page.edit.setText("Back to chat")
        self.page.edit.setAccessibleName("Back to design chat")
        self.page.edit.setToolTip("Return to the active revision")
        try:
            self.valid()
            assembly_data.check(self.page.view.meta["editable"]["spec"]["kind"] == revision["spec"]["kind"])
            self.task = p = C.QProcess(self)
            p.setProcessEnvironment(self.owner.private_environment())
            p.finished.connect(lambda code, status: self.finished(p, code, status))
            p.errorOccurred.connect(lambda *_: self.fallback() if p is self.task else None)
            p.readyReadStandardOutput.connect(lambda: self.limit(p))
            self.timer.start(120000)
            p.start(
                str(self.owner.worker_python),
                ["-IB", str(Path(__file__).with_name("replace_component.py")), self.page.key],
            )
            p.write(json.dumps({"spec": revision["spec"]}, allow_nan=False).encode("ascii"))
            p.closeWriteChannel()
        except _FAILURES:
            self.fallback()

    def limit(self, p):
        if p is self.task and p.bytesAvailable() > context_mesh.LIMIT:
            self.fallback()

    def _mesh(self, name, data):
        path = Path(self.temp.name) / name
        with path.open("xb") as file:
            file.write(data)
        self.hashes[path] = sha256(data).digest()
        return path

    def finished(self, p, code, status):
        if p is not self.task:
            return
        self.task = None
        self.timer.stop()
        reply = p.readAllStandardOutput().data()
        p.deleteLater()
        try:
            assembly_data.check(code == 0 and status == C.QProcess.NormalExit)
            self.valid()
            meta, _, packed = assembly_data.read(self.page.key)
            assembly_data.check(meta == self.page.view.meta and not self.page.view.problem)
            swap, self.report, volume = context_mesh.substitute(meta, packed, reply, self.revision)
            self.temp = TemporaryDirectory(prefix="qcam-component-")
            self.hashes = {}
            self.path = self._mesh("variant.mesh", swap)
            self.witnesses = {peer: self._mesh(f"common-{peer}.mesh", mesh) for peer, mesh in volume.items()}
            self.page.view.camera.compare(self.report["replacement"]["bounds_mm"])
            self.prepare()
            self.base.setEnabled(True)
            self.edited.setEnabled(True)
            self.preview(True)
        except _FAILURES:
            self.fallback()

    def fallback(self):
        self.timer.stop()
        p, self.task = self.task, None
        self.page.view.dispose(p)
        self.report = None
        self.box.hide()
        self.details.hide()
        self.edited.setEnabled(False)
        self.base.setEnabled(False)
        self.edited.setChecked(False)
        self.base.setChecked(True)
        view = self.page.view
        self.active = False
        if view.camera and not view.problem:
            view.camera.compare()
            if view.camera.peer:
                self.page.pick(0)
            if self.displayed:
                self.displayed = None
                view.replace_mesh(None)
        _tone(self.message, "warning")
        self.message.setText("Couldn’t verify this revision. Showing the original.")

    def prepare(self):
        report = self.report
        self.peers = sorted(
            (p for p in report["neighbors"] if p["replacement_mm3"] or p["original_mm3"]),
            key=lambda p: -p["replacement_mm3"],
        )
        self.item.blockSignals(True)
        self.item.clear()
        for p in self.peers:
            self.item.addItem(f"#{p['solid_number']:03d}  {p['name']}")
        self.item.setCurrentIndex(0 if self.peers else -1)
        self.item.blockSignals(False)
        self.item.setVisible(len(self.peers) > 1)
        for w in self.pair, self.volume_only, self.change:
            w.setVisible(bool(self.peers))
        self.peer_name.setVisible(len(self.peers) == 1)
        self.details.show()
        self.box.show()
        self.feedback.hide()
        self.datum.setText(f"{report['datum']['label']} fixed  ·  {len(report['neighbors'])} checked")
        self.scope.setText(
            "Assembled pose only. Face contact and volumes up to 0.000001 mm³ count as zero. "
            "Motion, gaps and tolerances are unchecked."
        )
        before = report["original"]["spec"]["thickness"]
        after = report["replacement"]["spec"]["thickness"]
        self.restore.setVisible(before != after)
        title = f"Restore {before:g} mm thickness…"
        self.restore.setText(title)
        self.restore.setAccessibleName(title)
        draft = self.owner.chat.prompt.toPlainText().strip()
        self.restore.setEnabled(not draft)
        self.restore.setToolTip(
            "Finish your current draft first" if draft else "Prepare a LOCAL edit for your confirmation"
        )
        self.page.scroll.verticalScrollBar().setValue(0)

    def present(self):
        n = self.version
        side = f"Rev {n:02d}" if self.active else "Original"
        column = "replacement_mm3" if self.active else "original_mm3"
        affected = [p for p in self.peers if p[column]]
        count = len(affected)
        if count:
            noun = "overlap" if count == 1 else "overlaps"
            title = f"{count} {noun}"
        else:
            title = "No overlap above threshold"
        self.badge.setText(f"{side}   ·   {title}" if count else title)
        old = self.report["original"]["spec"]
        new = self.report["replacement"]["spec"]
        fields = [key for key in old if old[key] != new[key]]
        if self.page.spread.value():
            note = "Assembled pose"
        elif len(fields) == 1:
            key = fields[0]
            unit = "" if key == "bolt_count" else " mm"
            name = key.replace("_", " ").capitalize()
            note = f"{name}   {old[key]:g} → {new[key]:g}{unit}"
        else:
            note = "Static check"
        self.message.setText(f"{note}   ·   {title}")
        _tone(self.badge, "warning" if count else "accent")
        _tone(self.message, "warning" if count else "muted")
        camera = self.page.view.camera
        self.pair.setChecked(bool(camera.peer))
        self.pair.setText("Show all" if camera.peer else "Isolate pair")
        self.pair.setAccessibleName("Show all solids" if camera.peer else "Isolate pair")
        self.volume_only.setChecked(camera.witness)
        self.legend.setVisible(bool(camera.peer))
        self.legend.setText(
            "Amber shows the volume shared by both solids."
            if camera.witness
            else "Blue is the component. Amber is its neighbor."
        )
        if self.peers:
            i = self.item.currentIndex()
            peer = self.peers[i]
            self.peer_name.setText(f"#{peer['solid_number']:03d}   {peer['name']}")
            self.change.setText(f"{_amount(peer['original_mm3'])} → {_amount(peer['replacement_mm3'])} mm³")
            self.change.setToolTip(f"Original → Rev {n:02d} shared volume")
            show = self.active and peer["id"] in self.witnesses
            self.volume_only.setEnabled(show)
            self.volume_only.setToolTip(
                "Show the common solid"
                if show
                else f"Select Rev {n:02d} to see the shared volume"
                if not self.active
                else "No display mesh available for this pair"
            )
        if camera.peer:
            self.page.count.setText("Shared volume" if camera.witness else "2 solids")
            self.page.status.setText(f"{side}   ·   Esc to show all")
        else:
            self.page.show_frame(len(self.page.view.meta["bodies"]))
            self.page.status.setText("Drag to orbit   ·   Select a group")

    def render(self):
        view = self.page.view
        path = (
            self.witnesses[view.camera.peer - 1]
            if view.camera.witness
            else (self.path if self.active else None)
        )
        if path != self.displayed:
            if path is not None:
                raw = assembly_data._read(path.parent, path.name, assembly_data.MAX_MESH)
                assembly_data.check(sha256(raw).digest() == self.hashes[path])
            view.replace_mesh(path, mesh_sha256=self.hashes[path].hex() if path is not None else None)
            assembly_data.check(not view.problem)
            self.displayed = path
        else:
            view.redraw()
        self.present()

    def preview(self, edited):
        if not self.report or not self.edited.isEnabled():
            return
        try:
            self.valid()
            if not edited:
                self.page.view.camera.witness = False
            self.active = edited
            self.base.setChecked(not edited)
            self.edited.setChecked(edited)
            self.render()
        except _FAILURES:
            self.fallback()

    def select_neighbor(self, index):
        if self.report and index >= 0:
            if self.page.view.camera.peer:
                self.inspect(False)
            else:
                self.present()

    def toggle_pair(self):
        if self.pair.isChecked():
            self.inspect(False)
        else:
            self.page.pick(0)
            self.page.home()

    def toggle_volume(self):
        self.inspect(self.volume_only.isChecked())

    def inspect(self, volume):
        if not self.report or not self.peers:
            return
        try:
            self.valid()
            i = self.item.currentIndex()
            assembly_data.check(0 <= i < len(self.peers))
            if volume:
                assembly_data.check(self.active and self.peers[i]["id"] in self.witnesses)
            page = self.page
            page.motion.stop()
            page.spread.setValue(0)
            page.spread.setEnabled(False)
            page.explode.setEnabled(False)
            page.solo.setChecked(False)
            page.solo.setEnabled(False)
            page.only.setChecked(False)
            page.only.setText("Isolate")
            for w in page.groups:
                w.setChecked(False)
            peer = self.peers[i]["solid_number"]
            if peer != page.view.camera.peer:
                page.hero.setChecked(True)
                page.top.setChecked(False)
            page.view.camera.study(peer, volume)
            self.render()
        except _FAILURES:
            self.fallback()

    def unpair(self):
        if self.report and self.page.view.camera.peer:
            try:
                self.valid()
                self.page.view.camera.pick(0)
                self.render()
            except _FAILURES:
                self.fallback()

    def suggest(self):
        try:
            self.valid()
            if self.owner.chat.prompt.toPlainText().strip():
                return
            t = self.report["original"]["spec"]["thickness"]
            self.owner.exit_projects()
            self.owner.chat.choose("local")
            self.owner.focus_prompt()
            self.owner.chat.prefill(f"Set thickness to {t:g} mm.")
        except _FAILURES:
            self.fallback()

    def export(self):
        try:
            files = self.valid()
            meta, _, _ = assembly_data.read(self.page.key)
            assembly_data.check(meta == self.page.view.meta)
            context_mesh.verify_study(self.report, meta, self.revision)
            packet = dict(
                format="qcam.static-overlap/1",
                revision=self.version,
                step_sha256=sha256(files["model.step"]).hexdigest(),
                assembly_mesh_sha256=meta["sha256"],
                limits=self.scope.text(),
                study=self.report,
            )
            raw = (json.dumps(packet, sort_keys=True, indent=2, allow_nan=False) + "\n").encode()
        except _FAILURES:
            self.fallback()
            return
        try:
            if documents.new_document(
                self.page,
                "Save static overlap check",
                f"{self.page.key}-r{self.version:02d}-overlap.json",
                raw,
            ):
                self.feedback.setText(f"Saved check for Rev {self.version:02d}.")
                _tone(self.feedback, "accent")
                self.feedback.show()
        except (ValueError, OSError):
            _tone(self.feedback, "warning")
            self.feedback.setText("Couldn’t save. Choose a new file in a writable folder.")
            self.feedback.show()

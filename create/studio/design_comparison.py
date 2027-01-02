"""A read-only Plate workspace for two checked design revisions and their material changes."""

from hashlib import sha256
from html import escape
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6 import QtCore as C, QtGui as G, QtWidgets as W
from PySide6.QtCore import Qt
from shiboken6 import isValid

import design_plan
from studio import design_build, design_changes, design_inspection, documents, seat_readings, seat_view
from studio import design_pair as comparison
from studio import design_receipt
from studio.assembly_view import AssemblyView
from studio.controls import button, label, row, rule, spacer


_ERRORS = (
    ValueError,
    OSError,
    KeyError,
    AttributeError,
    IndexError,
    OverflowError,
    RecursionError,
    TypeError,
)
_EXPORT_SIDES = {"before": "A Baseline", "after": "B Revision"}
_VIEWS = {key: title.replace(" ", "   ") for key, title in _EXPORT_SIDES.items()}
_VIEWS.update(added="Added", removed="Removed")
_BAD_FILE = "Choose a valid .qdesign as the baseline. The current design is unchanged."
_STALE = "The part changed during review. Return to the design and compare again."
_MESH = "Couldn’t verify the 3D view. Retry or return to the design."


def _name(text):
    name = "".join(c if c.isprintable() and c not in "/\\:" else " " for c in text)
    name = name.strip(" .")
    if len(name) > 155:
        name = name[:95] + "…" + name[-56:]
    return name or "Untitled part"


def _snapshot(name, plan, asset, receipt):
    design_build.verify(json.dumps(receipt, allow_nan=False).encode(), plan, Path(asset.name))
    return comparison.Snapshot(name, design_plan.dumps(plan), receipt["step"])


def _live(page):
    name = _name(page.document_name)
    if page.features != page.saved:
        name += " (edited)"
    return _snapshot(name, page.plan(), page.asset, page.receipt)


def _choose(widget):
    path, _ = W.QFileDialog.getOpenFileName(
        widget, "Choose baseline design", "", "Editable Create design (*.qdesign)"
    )
    if not path:
        return None
    raw = documents.read_document(path, design_build.PLAN_LIMIT)
    plan = design_plan.loads(raw.decode("utf-8"))
    return comparison.Snapshot(_name(Path(path).name), design_plan.dumps(plan))


def enter(page, saved_path):
    """A saved comparison never replaces the editable part, even in a blank workspace."""
    scope = page.document_scope()
    try:
        if saved_path:
            pair = comparison.loads(documents.read_document(saved_path, comparison.LIMIT))
        else:
            if not page.compare_button.isEnabled():
                return
            active = _live(page)
            if page.baseline:
                asset, receipt, features = page.baseline
                plan = dict(page.plan(), features=features)
                name = _name(page.document_name) if features == page.saved else "Before last edit"
                original = _snapshot(name, plan, asset, receipt)
            else:
                original = _choose(page)
                if original is None:
                    return
            pair = comparison.Pair(original, active)
        if not page.can_replace_design() or not page.current_document(scope):
            return
        item = Comparison(page, pair, saved=bool(saved_path))
    except _ERRORS:
        page.issue(
            "Open a valid .qcompare file. The current design is unchanged."
            if saved_path
            else _BAD_FILE
            if not page.baseline
            else "Couldn’t verify the last edit. Save and reopen your design."
        )
        return
    page.issue("")
    page.review = item
    page.owner.pages.addWidget(item)
    page.owner.pages.setCurrentWidget(item)
    item.start(pair)


def _amount(value):
    if value == 0:
        return "0"
    # Retain small directional results even when a net figure is rounded.
    if abs(value) < 0.001:
        return f"{value:.4g}"
    return f"{value:,.3f}".rstrip("0").rstrip(".")


def _net(value):
    if abs(value) < 1e-9:
        return "≈ 0" if value else "0"
    return ("+" if value > 0 else "−") + _amount(abs(value))


def _limits(box, axis):
    lo, hi = box[axis], box[axis + 3]
    left, right = _amount(lo), _amount(hi)
    if left == right and lo != hi:
        left, right = str(lo), str(hi)
    return f"{'XYZ'[axis]}   {left} to {right} mm"


def _text(value, role="body"):
    item = label(value, role, True)
    item.setMinimumWidth(1)
    item.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Preferred)
    return item


def _brief(text):
    item = label("", "muted")
    item.setMinimumWidth(1)
    item.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Preferred)
    item.setAccessibleName(text)
    return item


class Comparison(W.QWidget):
    def __init__(self, page, pair, *, saved):
        super().__init__()
        self.page = page
        self.host = page.owner
        self.active = page.asset
        self.saved = saved
        self.request = pair
        self.job = self.pending = self.asset = self.raw = self.report = None
        self.current = "after"
        self.timer = C.QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(lambda: self.cancel("Comparison timed out. Try simpler designs."))
        self.setObjectName("designComparison")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet("""
            QWidget#designComparison, QWidget#changeNotes, QScrollArea#changeList {background: white}
            QScrollArea#changeList {border:0}
            QFrame#changeSummary {background:#f6f8fd;border:1px solid #dce3ef;border-radius:8px}
            QFrame#levelNote {background:#f6f8fd;border:1px solid #dce3ef;border-radius:8px}
            QFrame#levelCheck {background:#fff6ea;border:1px solid #efd3ac;border-radius:8px}
        """)
        self.editors = []
        self.canvas = AssemblyView(self.host, self.host.assembly_display, single_part=True)
        self.canvas.setAccessibleDescription("Drag or use arrows to orbit. Right drag to pan. Home fits.")
        self.canvas.edges = True
        self.canvas.failed.connect(self.failed)
        self.canvas.frame.connect(self.frame)
        self.canvas.pending_frame.connect(self.frame)
        self.canvas.moved.connect(lambda: self.mark_camera(None))
        main = row(self, gap=0, vertical=True)
        self.header(main)
        self.toolbar(main)
        self.area = W.QStackedWidget()
        main.addWidget(self.area, 1)
        splash = W.QWidget()
        intro = row(splash, (40, 18, 40, 18), 10, True)
        intro.addStretch()
        self.progress = _text("", "lead")
        self.explanation = _text("", "muted")
        for widget in (self.progress, self.explanation):
            widget.setAlignment(Qt.AlignCenter)
            intro.addWidget(widget)
        intro.addStretch()
        self.area.addWidget(splash)
        body = W.QWidget()
        inside = row(body, gap=0)
        inside.addWidget(self.canvas, 1)
        inside.addWidget(rule(True))
        self.scroll = W.QScrollArea()
        self.scroll.setObjectName("changeList")
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setWidgetResizable(True)
        self.scroll.setAccessibleName("Material and feature changes")
        self.scroll.setFocusPolicy(Qt.StrongFocus)
        rail = row(vertical=True)
        self.bundle = button("Export design and receipt…", lambda: design_receipt.export(self), role="line")
        rail.addWidget(self.bundle)
        rail.addWidget(self.scroll, 1)
        inside.addLayout(rail)
        self.area.addWidget(body)
        main.addWidget(rule())
        foot = row(margins=(16, 8, 16, 8), gap=9)
        self.note = _text("", "muted")
        self.note.setMinimumHeight(26)
        self.signature = label("", "small")
        foot.addWidget(self.note, 1)
        foot.addWidget(self.signature)
        main.addLayout(foot)
        self.shortcuts = []
        for key, fn in (
            ("Escape", self.escape),
            ("Ctrl+S", self.save.click),
            ("Ctrl+K", self.commands),
            ("Ctrl+O", self.choose_key),
        ):
            shortcut = G.QShortcut(G.QKeySequence(key), self)
            shortcut.setContext(Qt.WidgetWithChildrenShortcut)
            shortcut.activated.connect(fn)
            self.shortcuts.append(shortcut)

    def header(self, main):
        bar = W.QWidget()
        bar.setFixedHeight(56)
        top = row(bar, (15, 0, 14, 0), 8)
        main.addWidget(bar)
        top.addWidget(label("Create", "mark"))
        self.back = button("Back to design", self.leave, role="line", symbol="left")
        top.addWidget(self.back)
        top.addSpacing(4)
        top.addWidget(label("Saved comparison" if self.saved else "Compare", "name"))
        self.names = _brief("Compared designs")
        top.addWidget(self.names, 1)
        self.search = button("Commands", self.commands, only=True, symbol="search")
        self.choose = button("Change baseline…", self.choose_file, role="line", symbol="folder")
        self.stop = button("Cancel check", self.cancel_click, role="line")
        self.retry = button("Retry", self.retry_click, role="line")
        self.save = button("Save comparison…", self.export, role="primary")
        for widget in (self.search, self.choose, self.retry, self.stop, self.save):
            top.addWidget(widget)
        main.addWidget(rule())

    def toolbar(self, main):
        band = W.QWidget()
        band.setFixedHeight(51)
        main.addWidget(band)
        line = row(band, (14, 0, 13, 0), 5)
        self.views = {}
        for key, title in _VIEWS.items():
            if key == "added":
                line.addWidget(spacer())
            b = button(title, None, role="tab")
            b.setCheckable(True)
            b.toggled.connect(lambda _checked, k=key: self.show_view(k))
            self.views[key] = b
            line.addWidget(b)
        self.focus_change = button("Focus change", self.focus_region, role="tab")
        self.focus_change.setCheckable(True)
        line.addWidget(self.focus_change)
        line.addStretch()
        self.cameras = {}
        for name in ("Iso", "Top", "Front", "Right"):
            b = button(name, lambda checked=False, k=name: self.orient(k), role="tab")
            b.setCheckable(True)
            self.cameras[name] = b
            line.addWidget(b)
        self.fit = button("Fit", self.fit_view, symbol="fit")
        line.addWidget(self.fit)
        self.step_export = button("Export STEP…", self.export_step, role="line", symbol="export")
        self.step_export.setObjectName("comparisonExportStep")
        line.addWidget(self.step_export)
        main.addWidget(rule())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.scroll.setFixedWidth(max(333, min(398, round(self.width() * 0.29))))
        self.title()

    def title(self):
        pair = self.request
        metric = self.names.fontMetrics()
        width = max(69, (self.width() - (572 if self.saved else 695)) // 2)
        self.names.setText(
            "   →   ".join(
                metric.elidedText(item.name, Qt.ElideMiddle, width) for item in (pair.before, pair.after)
            )
        )
        self.names.setToolTip(f"<qt>A   {escape(pair.before.name)}<br>B   {escape(pair.after.name)}</qt>")

    def controls(self):
        free = self.job is None
        ready = self.report is not None
        loaded = ready and free
        self.choose.setVisible(free and not self.saved)
        self.stop.setVisible(not free)
        self.retry.setVisible(free and (not ready or self.canvas.problem))
        self.retry.setText("Retry 3D" if ready else "Retry check")
        self.retry.setAccessibleName(self.retry.text())
        self.save.setVisible(free)
        self.frame()
        for key, b in self.views.items():
            available = ready and (key in comparison.SIDES or self.report["meshes"][key] is not None)
            b.setEnabled(free and available)
            # Keep the selected solid and export actions aligned even when an
            # accessibility client toggles the button without a click.
            with C.QSignalBlocker(b):
                b.setChecked(ready and self.current == key)
            if key in comparison.FINISH:
                text = (
                    f"Show only material {key} in B"
                    if available
                    else (f"No material {key}" if ready else "Wait for the material check.")
                )
                b.setToolTip(text)
                b.setAccessibleDescription(text)
        for b in (*self.cameras.values(), self.fit):
            b.setEnabled(loaded and not self.canvas.problem)
        self.canvas.setEnabled(loaded)
        can_focus = loaded and not self.canvas.problem and any(self.report["meshes"].values())
        self.focus_change.setEnabled(can_focus)
        self.focus_change.setToolTip(
            "Fit added and removed regions at a common scale"
            if can_focus
            else "Requires a verified nonempty material change."
        )
        if ready:
            self.details.setEnabled(loaded)
            if self.seat_button:
                self.seat_button.setEnabled(loaded)
        for editor in self.editors:
            editor.setEnabled(loaded)
        self.title()

    def message(self, text, warn=False):
        self.note.setStyleSheet("color:#904309" if warn else "")
        self.note.setText(text)

    def ensure(self, pair):
        if (
            self.host._closing
            or self.page.review is not self
            or self.host.pages.currentWidget() is not self
            or self.page.asset is not self.active
            or self.page.job
            or self.page.form
            or self.page.before.isChecked()
            or (not self.saved and _live(self.page) != pair.after)
        ):
            raise ValueError(_STALE)

    def choose_key(self):
        if self.choose.isVisible():
            self.choose.click()

    def choose_file(self):
        if self.job or self.saved:
            return
        request, asset = self.request, self.asset
        try:
            earlier = _choose(self)
            if earlier is None:
                return
            if self.job or self.request is not request or self.asset is not asset:
                self.message("The comparison changed. Choose the baseline again.", True)
                return
            self.start(comparison.Pair(earlier, request.after))
        except _ERRORS:
            self.message(_BAD_FILE, True)

    def start(self, pair):
        if self.job:
            return
        try:
            self.ensure(pair)
            payload = pair.payload()
            tmp = TemporaryDirectory(prefix="qcam-design-pair-")
        except _ERRORS:
            self.error(_STALE)
            return
        self.pending = (pair, tmp)
        self.job = job = C.QProcess(self)
        job.setWorkingDirectory(tmp.name)
        job.setProcessEnvironment(self.host.private_environment())
        job.readyReadStandardOutput.connect(lambda: self.limit(job))
        job.errorOccurred.connect(
            lambda *_: self.cancel("Couldn’t start the comparison.") if self.job is job else None
        )
        job.finished.connect(lambda code, status: self.complete(job, code, status))
        if not self.report:
            self.area.setCurrentIndex(0)
            self.progress.setText("Comparing both designs")
            self.explanation.setText(
                "Rebuilding each part and reopening both STEP solids to measure the difference."
            )
        self.controls()
        self.stop.setFocus()
        self.message(
            "Checking a new baseline. The previous result is still shown."
            if self.report
            else "Checking geometry locally. Your editable part stays open."
        )
        self.timer.start(180000)
        job.start(
            str(self.host.worker_python),
            ["-IB", str(Path(__file__).with_name("design_build.py")), "--compare"],
        )
        if job is self.job:
            job.write(payload)
            job.closeWriteChannel()

    def limit(self, job):
        if self.job is job and job.bytesAvailable() > comparison.REPLY_LIMIT:
            self.cancel(comparison.ERROR)

    def complete(self, job, code, status):
        if self.job is not job:
            return
        self.timer.stop()
        pair, tmp = self.pending
        raw = job.readAllStandardOutput().data()
        if code or status != C.QProcess.NormalExit:
            self.cancel(comparison.ERROR + " Check the feature history in each design.")
            return
        try:
            self.ensure(pair)
            report = comparison.verify(raw, pair, Path(tmp.name))
            changes = design_changes.summarize(pair.before.design(), pair.after.design())
        except _ERRORS as exc:
            self.cancel(
                _STALE
                if str(exc) == _STALE
                else "The saved comparison didn’t match both rebuilt designs."
                if self.saved
                else comparison.ERROR
            )
            return
        self.pending = self.job = None
        job.deleteLater()
        previous = self.asset
        self.request, self.asset, self.report, self.raw = pair, tmp, report, raw
        self.changes = changes
        self.area.setCurrentIndex(1)
        self.inspector()
        self.show_view("after", reset=True)
        if previous:
            previous.cleanup()
        self.views["after"].setFocus()

    def error(self, message):
        if not self.report:
            self.progress.setText("Comparison unavailable")
            self.explanation.setText("The editable design is unchanged.")
        self.controls()
        self.message(message, True)
        if self.report:
            self.views[self.current].setFocus()
        elif self.choose.isVisible():
            self.choose.setFocus()
        else:
            self.back.setFocus()

    def cancel(self, message=""):
        if not self.job:
            return
        self.timer.stop()
        proc, self.job = self.job, None
        self.canvas.dispose(proc)
        self.pending[1].cleanup()
        self.pending = None
        if message:
            self.error(message)

    def cancel_click(self):
        if self.report:
            self.cancel("Stopped. The earlier comparison is unchanged.")
        else:
            self.leave()

    def retry_click(self):
        if self.job:
            return
        if self.report:
            self.show_view(self.current)
            self.views[self.current].setFocus()
        else:
            self.start(self.request)

    def show_view(self, key, *, reset=False):
        if not self.report or self.job or key not in _VIEWS:
            return
        if key in comparison.FINISH and self.report["meshes"][key] is None:
            return
        self.current = key
        self.canvas.setAccessibleName(_VIEWS[key] + " in the comparison")
        self.signature.clear()
        try:
            self.ensure(self.request)
            path, token, _ = comparison.mesh_file(Path(self.asset.name), self.report, key)
            limits = [self.report[side]["geometry"]["bounds_mm"] for side in comparison.SIDES]
            bounds = [(min if i < 3 else max)(a, b) for i, (a, b) in enumerate(zip(*limits))]
            self.canvas.part(path, bounds, not reset, mesh_sha256=token)
            if reset:
                self.mark_camera("Iso")
            if not self.canvas.problem:
                if key in comparison.SIDES:
                    info = self.report[key]
                    step = info["step"]
                    self.signature.setText(f"STEP   {step[:12]}…")
                    self.signature.setToolTip(step)
                    self.message(
                        f"{_VIEWS[key]}     ·     {_amount(info['geometry']['volume_mm3'])} mm³     ·     STEP reopened"
                    )
                else:
                    info = self.report["material"][key]
                    self.signature.setText("Revision only" if key == "added" else "Baseline only")
                    self.signature.setToolTip("The region shown lies in just one of the two solids.")
                    self.message(
                        f"{_VIEWS[key]} material     ·     {_amount(info['volume_mm3'])} mm³     ·     {_limits(info['bounds_mm'], 2)}"
                    )
        except _ERRORS:
            self.canvas.failure()
        self.controls()

    def failed(self):
        self.signature.clear()
        self.message(_MESH, True)
        self.controls()

    def frame(self, *_):
        self.focus_change.setChecked(bool(self.canvas.camera and self.canvas.camera.region))
        enabled = bool(self.report and not self.job and self.canvas.ready and not self.canvas.problem)
        self.save.setEnabled(enabled)
        self.save.setToolTip(
            "Save both designs and their checked difference"
            if enabled
            else "Wait for the checked 3D view before saving."
        )
        solid = self.current in comparison.SIDES
        self.step_export.setEnabled(enabled and solid)
        side = _EXPORT_SIDES.get(self.current)
        label = f"Export STEP ({side[0]})…" if side else "Export STEP…"
        self.bundle.setEnabled(enabled and solid)
        title = f"Save design {side[0]} with receipt…" if side else "Select A or B to save a design"
        self.bundle.setText(title)
        self.bundle.setAccessibleName(title)
        self.bundle.setToolTip(title if enabled else "Wait for a checked view.")
        self.step_export.setText(label)
        self.step_export.setAccessibleName(label)
        hint = "Wait for the checked 3D view before exporting."
        if not solid:
            hint = "Select A Baseline or B Revision to export a STEP solid."
        elif enabled:
            hint = f"Export the checked STEP solid for {side}."
        self.step_export.setToolTip(hint)
        self.step_export.setAccessibleDescription(hint)

    def focus_region(self, checked):
        if self.canvas.camera and self.report and not self.job:
            limits = [self.report["material"][key]["bounds_mm"] for key in comparison.FINISH]
            self.canvas.camera.frame_region(limits if checked else ())
            self.canvas.redraw()
            self.frame()

    def mark_camera(self, name):
        for key, b in self.cameras.items():
            b.setChecked(key == name)

    def orient(self, key):
        if self.canvas.camera:
            self.canvas.camera.reset(key)
            self.canvas.redraw()
            self.mark_camera(key)
            self.frame()

    def _confirm_step_export(self, side, name, digest, dimension, volume):
        confirm = W.QMessageBox(self)
        confirm.setObjectName("comparisonStepConfirmation")
        confirm.setWindowTitle("Export verified STEP")
        confirm.setTextFormat(Qt.PlainText)
        title = f"Export {side} as STEP?"
        confirm.setText(f"{title}\n{dimension}" if dimension else title)
        confirm.setInformativeText(f"{name}\nSolid volume  {_amount(volume)} mm³\n\nSTEP SHA-256\n{digest}")
        confirm.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        choose = confirm.addButton("Choose location…", W.QMessageBox.AcceptRole)
        cancel = confirm.addButton(W.QMessageBox.Cancel)
        confirm.setDefaultButton(cancel)
        confirm.exec()
        if not isValid(confirm):
            return False
        accepted = confirm.clickedButton() is choose
        confirm.deleteLater()
        return accepted

    def export_step(self):
        key, requested, binding, report = self.current, self.request, self.asset, self.report
        if key not in comparison.SIDES or report is None or not self.step_export.isEnabled():
            return
        displayed = self.canvas.meta
        entry = getattr(requested, key)
        side = _EXPORT_SIDES[key]
        mark = side[0]

        def current():
            if (
                self.job
                or self.current != key
                or self.request is not requested
                or self.report is not report
                or self.asset is not binding
                or self.canvas.meta is not displayed
                or not self.canvas.ready
                or self.canvas.problem
                or report[key]["step"] != digest
            ):
                raise ValueError(_STALE)
            self.ensure(requested)

        def checked():
            current()
            data = documents.read_document(Path(binding.name) / key / "model.step", design_build.STEP_LIMIT)
            if sha256(data).hexdigest() != digest:
                raise ValueError
            return data

        def recheck():
            if checked() != raw:
                raise ValueError

        try:
            receipt = report[key]
            digest = receipt["step"]
            if receipt["plan"] != sha256(entry.plan).hexdigest() or (
                entry.step is not None and entry.step != digest
            ):
                raise ValueError
            raw = checked()
            other = requested.after if key == "before" else requested.before
            dimension = design_changes.export_dimension(entry.design(), other.design())
            volume = receipt["geometry"]["volume_mm3"]
            if not self._confirm_step_export(side, entry.name, digest, dimension, volume):
                return
            current()
            filename = f"Comparison-{mark}-{digest[:12]}.step"
            if documents.new_document(self, f"Export {side} STEP", filename, raw, before_write=recheck):
                self.message(f"Exported {side} STEP   ·   {digest[:12]}…")
        except (*_ERRORS, RuntimeError):
            if not self.host._closing and self.page.review is self:
                self.message(
                    "Couldn’t export the checked STEP. Check the selected side and choose a new filename.",
                    True,
                )

    def fit_view(self):
        if self.canvas.camera:
            self.canvas.camera.fit()
            self.canvas.redraw()
            self.frame()

    def export(self):
        if not self.report or self.job or not self.canvas.ready:
            return
        binding = self.asset
        requested = self.request
        key = self.current

        def checked():
            self.ensure(requested)
            if (
                self.job
                or self.asset is not binding
                or self.request is not requested
                or self.current != key
                or not self.canvas.ready
                or self.canvas.problem
            ):
                raise ValueError
            report = comparison.verify(self.raw, requested, Path(binding.name))
            if report != self.report:
                raise ValueError
            return comparison.dumps(requested, report)

        def recheck():
            if checked() != raw:
                raise ValueError

        try:
            raw = checked()
            if documents.new_document(
                self, "Save design comparison", "Change.qcompare", raw, before_write=recheck
            ):
                self.message("Saved the comparison with both designs and their STEP fingerprints.")
        except _ERRORS:
            self.message("Couldn’t save this comparison. Check both designs and choose a new filename.", True)

    def pocket_card(self, item):
        levels = item.levels
        warning = item.kind == "check"
        box = W.QFrame()
        box.setObjectName("levelCheck" if warning else "levelNote")
        layout = row(box, (12, 10, 12, 10), 6, True)
        step = f"Step {levels.after + 1:02d}"
        if levels.before != levels.after:
            step = f"Step {levels.before + 1:02d} → {levels.after + 1:02d}"
        layout.addWidget(_text(f"{levels.feature}    ·    {step}", "small"))
        title = _text(levels.headline, "name")
        if warning:
            title.setStyleSheet("color:#81420e")
        layout.addWidget(title)
        for key, value in levels.rows:
            fields = row(gap=8)
            fields.addWidget(label(key, "small"))
            height = _text(value)
            height.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            height.setAccessibleName(f"{key}    {value}")
            fields.addWidget(height, 1)
            layout.addLayout(fields)
        if levels.manual_note:
            layout.addWidget(_text(levels.manual_note))
        if not self.saved and item.edit_step is not None:
            editor = button(
                "Edit pocket start…",
                lambda checked=False, target=item: self.edit_step(target),
                role="line",
                symbol="draw",
                tip=f"Edit pocket start in revision B · Step {item.edit_step + 1:02d}",
            )
            self.editors.append(editor)
            layout.addWidget(editor)
        return box

    def update_seat_readout(self):
        pair = self.seats[self.seat_index]
        tracked = any(
            item.levels
            and pair.before
            and pair.after
            and item.levels.before == pair.before["pocket_index"]
            and item.levels.after == pair.after["pocket_index"]
            for item in self.changes
        )
        caption = "Seat opening"
        if len(self.seats) > 1 or not tracked:
            caption += " · " + seat_readings.opening_label(pair)
        self.seat_title.setText(caption)
        for side, field in self.seat_states.items():
            entry = getattr(pair, side)
            text, role = seat_readings.opening(side, entry)
            field.setText(text)
            field.setAccessibleName(f"{seat_readings.TITLES[side]}    {text}")
            field.setProperty("role", role)
            field.style().unpolish(field)
            field.style().polish(field)

    def inspector(self):
        pane = W.QWidget()
        pane.setObjectName("changeNotes")
        info = row(pane, (16, 17, 16, 16), 10, True)
        material = self.report["material"]
        info.addWidget(label("Material change", "lead"))
        summary = W.QFrame()
        summary.setObjectName("changeSummary")
        totals = row(summary, (12, 10, 12, 10), 6, True)
        for key, role in (("added", "accent"), ("removed", "old"), ("net", "name")):
            if key == "net":
                totals.addWidget(rule())
                value = _net(material["net_volume_mm3"])
            else:
                value = _amount(material[key]["volume_mm3"])
            cells = row(gap=7)
            cells.addWidget(label(key.capitalize(), role))
            cells.addStretch()
            cells.addWidget(label(f"{value} mm³", role))
            totals.addLayout(cells)
            if key != "net" and material[key]["bounds_mm"] is not None:
                totals.addWidget(_text(_limits(material[key]["bounds_mm"], 2), "small"))
        info.addWidget(summary)
        if not any(self.report["meshes"].values()):
            info.addWidget(_text("No material difference resolved between these solids.", "muted"))
        elif abs(material["net_volume_mm3"]) < 1e-9:
            info.addWidget(
                _text("The volume is unchanged at this precision. The shape has changed.", "muted")
            )
        self.editors = []
        for item in self.changes:
            if item.levels:
                info.addWidget(self.pocket_card(item))
        self.seat_button = None
        inspection = self.report["inspection"]
        plans = {side: getattr(self.request, side).design() for side in comparison.SIDES}
        self.seats = design_inspection.rows(plans, inspection["readings"])
        if self.seats:
            self.seat_index = seat_readings.primary(self.seats)[0]
            self.seat_scope = seat_readings.scope(plans)
            self.seat_title = _text("", "name")
            info.addWidget(self.seat_title)
            self.seat_states = {}
            states_box = row(gap=4, vertical=True)
            for side in comparison.SIDES:
                summary_row = row(gap=7)
                summary_row.addWidget(label(seat_readings.TITLES[side], "small"))
                field = self.seat_states[side] = _text("")
                field.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
                summary_row.addWidget(field, 1)
                states_box.addLayout(summary_row)
            info.addLayout(states_box)
            self.update_seat_readout()
            if len(self.seats) > 1:
                states = [
                    entry["status"] for side in comparison.SIDES for entry in inspection["readings"][side]
                ]
                info.addWidget(
                    _text(
                        f"Both designs    ·    {states.count('overhead')} with material above    ·    "
                        f"{states.count('unknown')} unresolved",
                        "small",
                    )
                )
            if self.seat_scope:
                info.addWidget(_text(self.seat_scope, "small"))
            self.seat_button = button("Inspect seat section…", self.inspect_seat, role="line")
            info.addWidget(self.seat_button)
        info.addWidget(label("Feature history", "name"))
        if not self.changes:
            info.addWidget(_text("The two feature lists are identical.", "muted"))
        for item in self.changes:
            if item.kind in ("check", "level"):
                continue
            role = {"ambiguous": "warning", "retained": "muted"}.get(item.kind, "accent")
            info.addWidget(_text(item.heading, role))
            info.addWidget(_text(item.detail))
        self.details = button("Comparison details…", self.show_details, role="line")
        info.addWidget(self.details)
        info.addWidget(rule())
        for side, mark in zip(comparison.SIDES, ("A", "B")):
            entry = getattr(self.request, side)
            stamp = self.report[side]["plan"]
            info.addWidget(_text(f"{mark}    {entry.name}", "body"))
            info.addWidget(_text(f"Design   {stamp[:14]}…", "small"))
        if self.saved:
            context = _name(self.page.document_name) if self.page.features else "Blank sketch"
            info.addWidget(_text("Saved pair. Back returns to " + context + ".", "muted"))
        info.addWidget(
            _text("Nominal CAD in a shared XYZ frame. Tool access and stock removal are unchecked.", "small")
        )
        info.addStretch()
        self.scroll.setWidget(pane)
        self.scroll.verticalScrollBar().setValue(0)

    def inspect_seat(self):
        if self.job or not self.report or not self.seats:
            return
        try:
            self.ensure(self.request)
        except _ERRORS:
            self.message(_STALE, True)
            return
        old, bar = self.report, self.scroll.verticalScrollBar()
        position = bar.value()
        dialog = seat_view.Inspection(
            self, self.seats, old["inspection"]["sections"], self.seat_index, self.seat_scope
        )
        dialog.exec()
        if not isValid(dialog):
            return
        if self.report is old and self.page.review is self and not self.job:
            self.seat_index = dialog.chooser.currentIndex()
            self.update_seat_readout()
            self.seat_button.setFocus()
            bar.setValue(position)
            self.scroll.ensureWidgetVisible(self.seat_button, 0, 4)
        dialog.deleteLater()

    def show_details(self):
        if not self.report or self.job:
            return
        dialog = W.QDialog(self)
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.setWindowTitle("Comparison details")
        dialog.resize(min(self.width() - 90, 824), min(self.height() - 94, 675))
        body = row(dialog, (16, 14, 16, 14), 10, True)
        tabs = W.QTabWidget()
        body.addWidget(tabs, 1)

        def section(title, lines):
            text = W.QPlainTextEdit()
            text.setReadOnly(True)
            text.setAccessibleName(title)
            text.setPlainText("\n".join(lines))
            tabs.addTab(text, title)

        lines = [
            "Both STEP solids were rebuilt and reopened in the same XYZ frame.",
            "Bounds enclose the whole region, including gaps between separate pieces.",
            "",
        ]
        for kind in comparison.FINISH:
            region = self.report["material"][kind]
            lines.append(f"{kind.capitalize()}    {_amount(region['volume_mm3'])} mm³")
            box = region["bounds_mm"]
            if box:
                lines.extend(_limits(box, i) for i in range(3))
            lines.append("")
        for side, mark in zip(comparison.SIDES, ("A", "B")):
            entry = getattr(self.request, side)
            info = self.report[side]
            lines.extend(
                [
                    f"{mark}    {entry.name}",
                    f"Design SHA-256    {info['plan']}",
                    f"STEP SHA-256    {info['step']}",
                    "",
                ]
            )
        lines.extend(
            [
                "Plane checks compare nominal pad tops and pocket starts with overlapping XY boxes.",
                "Steps are matched by description and position. Unclear matches stay unresolved.",
                "A saved comparison includes both full feature histories and no external paths.",
            ]
        )
        section("Measurements and identity", lines)
        for side in comparison.SIDES:
            entry = getattr(self.request, side)
            section(_VIEWS[side], [entry.name, "", design_changes.history(entry.design())])
        close = button("Done", dialog.accept, role="primary")
        body.addWidget(close, 0, Qt.AlignRight)
        dialog.exec()

    def edit_step(self, change):
        if self.saved or self.job or not self.report or self.page.review is not self:
            return
        # An old button can outlive a successful baseline replacement.
        if not any(item is change for item in self.changes) or change.edit_step is None:
            return
        index = change.edit_step
        try:
            self.ensure(self.request)
        except _ERRORS:
            self.message(_STALE, True)
            return
        self.leave()
        self.page.select(index)
        self.page.edit.click()
        if self.page.form and self.page.edit_index == index:
            self.page.form.review_pocket(change.levels)

    def escape(self):
        if self.job:
            self.cancel_click()
        else:
            self.leave()

    def commands(self):
        request, asset, job = self.request, self.asset, self.job
        side, displayed = self.current, getattr(self.canvas, "meta", None)

        def available():
            if self.request is request and self.asset is asset and self.job is job:
                same_side = self.current == side and getattr(self.canvas, "meta", None) is displayed
                return [
                    (name, widget)
                    for name, widget in self.action_list()
                    if same_side or widget not in (self.step_export, self.bundle)
                ]
            return []

        self.host.command_dialog(available)

    def action_list(self):
        choices = [
            self.back,
            self.choose,
            self.stop,
            self.retry,
            self.save,
            *self.views.values(),
            self.focus_change,
            *self.cameras.values(),
            self.fit,
            self.step_export,
            self.bundle,
        ]
        if self.report and not self.job:
            choices.extend([self.seat_button, self.details, *self.editors])
        return [(w.accessibleName(), w) for w in choices if w and w.isVisible() and w.isEnabled()]

    def leave(self):
        if self.page.review is not self:
            return
        self.shutdown()
        self.host.pages.setCurrentWidget(self.page)
        self.host.pages.removeWidget(self)
        self.page.review = None
        trigger = self.page.open_button if self.saved else self.page.compare_button
        trigger.setFocus()
        self.deleteLater()

    def shutdown(self):
        self.cancel()
        self.canvas.shutdown()
        if self.asset:
            self.asset.cleanup()
        self.asset = self.raw = self.report = None

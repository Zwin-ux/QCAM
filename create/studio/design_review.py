"""Stock playback tied to an exact, manually sketched plate and local library snapshot."""

from hashlib import sha256
import json
from pathlib import Path

from PySide6 import QtCore as C, QtGui as G, QtWidgets as W
from PySide6.QtCore import Qt

from studio import assembly_data, cutter, design_build, design_stock, documents, launch
from studio.cam_panel import _json_object, launch_cutter
from studio.canvas import Canvas
from studio.controls import button, label, row, rule, spacer
from studio.stock_panel import StockPanel, _DRAWING


def fingerprint(data):
    return sha256(data).hexdigest()


def artifacts(page):
    if not page.asset or not page.receipt or page.form or page.job:
        raise ValueError("Rebuild the design before reviewing stock.")
    folder = Path(page.asset.name)
    step = assembly_data._read(folder, "model.step", design_build.STEP_LIMIT)
    mesh = assembly_data._read(folder, "part.mesh", design_build.MESH_LIMIT)
    source = design_stock.bind(page.plan(), page.receipt, step=step, mesh=mesh)
    return source, step


class ManualPanel(StockPanel):
    def active(self):
        return self.owner.isVisible() and not self.owner.host._closing

    def return_to_cam(self):
        self.owner.leave()

    def switch(self, use_tools):
        self.pause()
        review = self.owner
        if use_tools:
            self.plan = review.checked
            self.side = "coverage"
            self.source = review.library
        else:
            self.plan = review.source.drawing()
            self.side = _DRAWING
            self.source = (review.source.plan_sha256,)
        self.strip.show()
        self.present("Plate", manual=True)
        self.exit.setText("Back to part")
        self.exit.setAccessibleName("Back to part")
        self.exit.setToolTip("Back to the editable part")
        review.drawn.setChecked(not use_tools)
        review.coverage.setChecked(use_tools)

    def can_save(self):
        return not self.owner.job and super().can_save()

    def save_report(self):
        if not self.can_save():
            return
        self.pause()
        review = self.owner
        mode, shown_plan, frame = self.side, self.plan, self.state

        def current_study():
            if (
                not self.can_save()
                or self.side != mode
                or self.plan is not shown_plan
                or self.state is not frame
            ):
                raise ValueError()
            source = review.current()[0]
            manual = mode == _DRAWING
            plan = (
                source.drawing()
                if manual
                else source.coverage(review.report, library_sha256=fingerprint(review.library[0]))
            )
            if plan != shown_plan or self.frame(plan, frame["progress"]) != frame:
                raise ValueError()
            return source, plan

        try:
            source, plan = current_study()
            data = dict(
                format="qcam.design.stock/1",
                mode=mode,
                plan_sha256=source.plan_sha256,
                step_sha256=source.step_sha256,
                mesh_sha256=source.mesh_sha256,
                plan=plan,
                frame=frame,
                scope="Nominal opening review only. No toolpath, fixture or machine motion verified.",
            )
            if mode != _DRAWING:
                data["library_sha256"] = fingerprint(review.library[0])
            raw = (json.dumps(data, sort_keys=True, indent=2, allow_nan=False) + "\n").encode()
            if documents.new_document(
                review, "Save plate stock review", "Plate-stock.json", raw, before_write=current_study
            ):
                review.message("Saved the stock review with the design and STEP fingerprints.")
        except (OSError, TypeError, ValueError, KeyError, OverflowError):
            review.message("Couldn’t save this result. Check the design and choose a new filename.", True)


class DesignReview(W.QWidget):
    """One immutable source per visit. Never use the open chat revision or chat library."""

    def __init__(self, page):
        source, step = artifacts(page)
        drawing = source.drawing()
        super().__init__()
        self.page = page
        self.host = page.owner
        self.source = source
        self.asset = page.asset
        self.checked = self.library = self.report = self.job = self.candidate = None
        self.available = cutter.archive_path().is_file() and len(step) <= cutter.MAX_STEP
        self.deadline = C.QTimer(self)
        self.deadline.setSingleShot(True)
        self.deadline.timeout.connect(lambda: self.cancel("The library check timed out."))
        main = row(self, gap=0, vertical=True)
        bar = W.QWidget()
        bar.setFixedHeight(56)
        head = row(bar, (15, 0, 14, 0), 9)
        main.addWidget(bar)
        head.addWidget(label("Create", "mark"))
        head.addWidget(spacer(20))
        head.addWidget(label("Stock review", "name"))
        name = label("", "muted")
        name.setText(name.fontMetrics().elidedText(page.document_name, Qt.ElideMiddle, 195))
        name.setToolTip(page.document_name)
        head.addWidget(name)
        head.addStretch()
        self.search = button("Commands", self.commands, only=True, symbol="search")
        self.choose = button("Check tool library…", self.load, role="primary", symbol="folder")
        self.stop = button("Cancel check", self.cancel_click, role="line")
        for item in (self.search, self.choose, self.stop):
            head.addWidget(item)
        main.addWidget(rule())
        band = W.QWidget()
        band.setFixedHeight(51)
        main.addWidget(band)
        buttons = row(band, (14, 0, 13, 0), 5)
        self.drawn = button("Drawing", lambda: self.switch(False), role="tab")
        self.coverage = button("Tool coverage", lambda: self.switch(True), role="tab")
        for b in (self.drawn, self.coverage):
            b.setCheckable(True)
            buttons.addWidget(b)
        buttons.addStretch()
        self.canvas = Canvas(launch.safe_renderer())
        self.cameras = {}
        for name in ("Iso", "Top", "Front", "Right"):
            b = button(name, lambda checked=False, k=name: self.canvas.preset(k), role="tab")
            self.cameras[name] = b
            b.setCheckable(True)
            buttons.addWidget(b)
        self.fit_button = button("Fit", self.canvas.fit, symbol="fit")
        buttons.addWidget(self.fit_button)
        main.addWidget(rule())
        space = row(gap=0)
        main.addLayout(space, 1)
        drawing_area = row(gap=0, vertical=True)
        space.addLayout(drawing_area, 1)
        drawing_area.addWidget(self.canvas, 1)
        self.stock = ManualPanel(self, drawing_area, None)
        space.addWidget(rule(True))
        space.addWidget(self.stock)
        main.addWidget(rule())
        foot = row(margins=(16, 8, 18, 8), gap=10)
        self.note = label("", "muted", True)
        self.note.setMinimumHeight(26)
        self.note.setMinimumWidth(1)
        foot.addWidget(self.note, 1)
        foot.addWidget(label("STEP  " + source.step_sha256[:12] + "…", "small"))
        main.addLayout(foot)
        self.canvas.orbitChanged.connect(self.preset)
        self.canvas.stockShown.connect(self.stock.display)
        self.shortcuts = []
        for key, fn in (
            ("Escape", self.escape),
            ("Ctrl+S", self.stock.save_report),
            ("Ctrl+K", self.commands),
        ):
            s = G.QShortcut(G.QKeySequence(key), self)
            s.setContext(Qt.WidgetWithChildrenShortcut)
            s.activated.connect(fn)
            self.shortcuts.append(s)
        self.controls()
        self.message(
            f"{len(drawing['steps'])} openings in the plate. Preview nominal depth or check a local tool library."
            if self.available
            else "Nominal openings only. Tool library analysis is unavailable for this part."
        )

    def show_source(self):
        self.canvas.model(self.source.spec, True)
        self.stock.switch(False)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.stock.setFixedWidth(max(330, min(392, round(self.width() * 0.28))))

    def message(self, text, warn=False):
        self.note.setStyleSheet("color:#9d4000" if warn else "")
        self.note.setText(text)

    def preset(self, key):
        for name, b in self.cameras.items():
            b.setChecked(name == key)

    def current(self):
        if self.page.asset is not self.asset or self.host.pages.currentWidget() is not self:
            raise ValueError("Changed part.")
        source, step = artifacts(self.page)
        if source != self.source:
            raise ValueError("Changed source.")
        return source, step

    def controls(self):
        busy = self.job is not None
        self.choose.setVisible(not busy)
        self.choose.setEnabled(not busy and self.available)
        self.stop.setVisible(busy)
        self.stock.save.setEnabled(self.stock.can_save())
        self.coverage.setEnabled(not busy and self.checked is not None)
        self.drawn.setEnabled(not busy)

    def switch(self, use_tools):
        if self.job or use_tools and self.checked is None:
            return
        try:
            self.current()
            self.stock.switch(use_tools)
            if use_tools:
                self.coverage_text()
            else:
                self.message("The drawing preview includes every modeled opening, independent of tools.")
        except (ValueError, KeyError, TypeError, OSError):
            self.message("The design changed. Go back and rebuild the part.", True)

    def load(self):
        if self.job or not self.available:
            return
        self.stock.pause()
        name, _ = W.QFileDialog.getOpenFileName(
            self,
            "Check a local Fusion tool library",
            str(Path.home()),
            "Fusion tool libraries (*.tools *.json)",
        )
        if not name:
            return
        try:
            path = Path(name)
            if path.suffix.lower() not in (".tools", ".json"):
                raise ValueError()
            data = documents.read_document(name, cutter.MAX_LIBRARY)
            source, step = self.current()
            payload = cutter.request(step, data, path.suffix.lower())
        except (OSError, ValueError, KeyError, TypeError):
            self.message(
                "Check the current part and choose a Fusion .tools or .json library up to 8 MiB.", True
            )
            return
        self.candidate = (data, path.suffix.lower(), path.name)
        self.job = proc = C.QProcess(self)
        self.controls()
        self.stop.setFocus()
        self.message("Checking the reopened STEP against this library snapshot…")
        proc.finished.connect(
            lambda code, reason: self.finished(proc, code == 0 and reason == C.QProcess.NormalExit)
        )
        proc.errorOccurred.connect(
            lambda reason: self.finished(proc, False) if reason == C.QProcess.FailedToStart else None
        )
        proc.readyReadStandardOutput.connect(lambda: self.bound(proc))
        self.deadline.start(59000)
        launch_cutter(proc, self.host, payload)

    def bound(self, proc):
        if proc is self.job and proc.bytesAvailable() > 2 * 1024 * 1024:
            self.cancel("The library result was too large to review.")

    def finished(self, proc, ok):
        if proc is not self.job:
            return
        self.deadline.stop()
        library = self.candidate
        self.job = self.candidate = None
        proc.deleteLater()
        self.controls()
        try:
            source = self.current()[0]
            raw = proc.readAllStandardOutput().data()
            if not ok or len(raw) > 2 * 1024 * 1024:
                raise ValueError()
            result = json.loads(raw, object_pairs_hook=_json_object)
            if type(result) is not dict or set(result) != {"report"}:
                raise ValueError()
            report = result["report"]
            digest = fingerprint(library[0])
            cutter.validate_report(report, source.step_sha256, digest)
            checked = source.coverage(report, library_sha256=digest)
        except (OSError, ValueError, TypeError, KeyError, IndexError, OverflowError, RecursionError):
            self.message(
                "Couldn’t match that library to the current STEP. The displayed preview is unchanged.", True
            )
            self.choose.setFocus()
            return
        self.checked, self.report, self.library = checked, report, library
        self.controls()
        self.stock.switch(True)
        self.coverage_text()

    def coverage_text(self):
        steps = len(self.checked["steps"])
        total = steps + len(self.checked["omitted"])
        self.message(
            f"{steps} of {total} openings covered. This checks nominal geometry only.", steps != total
        )

    def cancel_click(self):
        self.cancel("Stopped the library check. The preview is unchanged.")

    def cancel(self, text=""):
        if self.job is None:
            return
        self.deadline.stop()
        proc = self.job
        self.job = self.candidate = None
        proc.terminate()
        if not proc.waitForFinished(3300):
            proc.kill()
            proc.waitForFinished(600)
        proc.deleteLater()
        self.controls()
        if text:
            self.message(text, True)
            self.choose.setFocus()

    def escape(self):
        if self.job:
            self.cancel_click()
        else:
            self.stock.escape()

    def commands(self):
        self.stock.pause()

        def available():
            choices = self.stock.commands() + [
                (b.accessibleName(), b)
                for b in (
                    self.drawn,
                    self.coverage,
                    self.choose,
                    self.stop,
                    self.fit_button,
                    *self.cameras.values(),
                )
            ]
            return [(name, w) for name, w in choices if w.isVisible() and w.isEnabled()]

        self.host.command_dialog(available)

    def leave(self):
        if self.page.review is not self:
            return
        self.shutdown()
        self.host.pages.setCurrentWidget(self.page)
        self.host.pages.removeWidget(self)
        self.page.review = None
        self.page.review_button.setFocus()
        self.deleteLater()

    def shutdown(self):
        self.stock.pause()
        self.cancel()
        self.stock.plan = self.stock.state = None
        self.canvas.close_display()
        self.checked = self.report = self.library = None

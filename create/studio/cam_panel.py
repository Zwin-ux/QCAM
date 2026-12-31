"""Optional local Create Mill cutter coverage for the active verified STEP.

The library stays in memory for the session. The only worker is a local,
read-only Create Mill analysis with explicit part and library fingerprints.
"""

from hashlib import sha256
import json
from pathlib import Path
import sys
from PySide6.QtCore import Qt
from PySide6 import QtCore as C, QtWidgets as W

from studio import coverage_delta, cutter, documents, drawing_stock, transport
from studio.controls import button, label, row, rule
from studio.review import dimension


def digest(raw):
    return sha256(raw).hexdigest()


def _json_object(pairs):
    values = dict(pairs)
    if len(values) != len(pairs):
        raise ValueError()
    return values


def launch_cutter(proc, owner, payload):
    """Use the same isolated STEP analyzer in both manual and chat workflows."""
    env = owner.private_environment()
    env.insert("QCAM_READER_PYTHON", str(owner.worker_python))
    proc.setProcessEnvironment(env)
    proc.setWorkingDirectory(str(owner.root))
    proc.start(sys.executable, ["-IB", str(owner.root / "studio/cutter.py")])
    proc.write(payload)
    proc.closeWriteChannel()


class CutterPane(W.QWidget):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.available = cutter.archive_path().is_file()
        self.n = 0
        self.task = None
        self.queued = False
        self.library = None
        self.other = None
        self.pair = self.secondary = None
        self.swapped = False
        self.report = None
        self.picks = []
        self.selected = None
        self.simulations = []
        self.drawing = None
        self.swap = None
        self.save = None
        self.compare = None
        self.setObjectName("rows")
        self.setAccessibleName("Local CAM coverage")
        self.deadline = C.QTimer(self)
        self.deadline.setSingleShot(True)
        self.deadline.timeout.connect(self.timeout)
        self.failure = ""
        layout = row(self, vertical=True, gap=0)
        self.scroll = W.QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        layout.addWidget(self.scroll)
        layout.addWidget(rule())
        footer = row(gap=7)
        self.load = button("Choose library…", self.choose, role="line", symbol="folder")
        self.forget = button("Disconnect", self.disconnect_library, role="line")
        self.stop_button = button("Cancel", self.cancel, role="line")
        for w in (self.load, self.forget, self.stop_button):
            footer.addWidget(w, 1)
        footer.setContentsMargins(14, 11, 14, 13)
        layout.addLayout(footer)
        self.redraw()

    def _busy_owner(self):
        stock = getattr(self.owner, "stock", None)
        return bool(
            self.owner._closing
            or self.owner._pending is not None
            or self.owner.opening is not None
            or (stock is not None and stock.plan is not None)
        )

    def choose(self, *, against=False):
        if (
            self.task
            or self.queued
            or self._busy_owner()
            or not self.available
            or not self.n
            or against
            and not self.report
        ):
            return
        title = "Compare another Fusion library" if against else "Choose a local Fusion tool library"
        selected, _ = W.QFileDialog.getOpenFileName(
            self.owner, title, str(Path.home()), "Fusion tool libraries (*.tools *.json)"
        )
        if not selected:
            return
        try:
            file = Path(selected)
            if file.suffix.lower() not in (".tools", ".json"):
                raise ValueError()
            data = documents.read_document(file, cutter.MAX_LIBRARY)
        except (ValueError, OSError):
            self.failure = (
                "Couldn’t load that file. Choose a local .tools or .json Fusion library up to 8 MiB."
            )
            self.redraw(preserve_focus=True)
            return
        if against:
            if digest(self.library[0]) == digest(data):
                self.failure = "The libraries match byte for byte. Choose a different library."
                self.redraw(preserve_focus=True)
                return
            self.other = (data, file.suffix.lower(), file.name)
            self.failure = ""
            self.pair = self.secondary = None
            self.swapped = False
            self.start()
            self.redraw()
        else:
            self.library = (data, file.suffix.lower(), file.name)
            self.display(self.owner.index + 1)

    def clear_pair(self):
        if self.task or self.queued or self._busy_owner():
            return
        self.other = None
        self.pair = self.secondary = None
        self.swapped = False
        self.failure = ""
        self.redraw(preserve_focus=True)

    def swap_libraries(self):
        if (
            self.task
            or self.queued
            or self._busy_owner()
            or not self.available
            or not self.n
            or self.owner.index + 1 != self.n
            or not self.library
            or not self.other
            or not self.report
            or not self.secondary
            or not self.pair
        ):
            return
        refocus = self.swap is not None and self.swap.hasFocus()
        try:
            part = self.owner.revisions[self.n - 1]
            if not part.get("step"):
                raise ValueError()
            _, step = documents.checked_file(self.owner.output, part, "model.step")
            step_sha = digest(step)
            left_sha = digest(self.library[0])
            right_sha = digest(self.other[0])
            flipped = coverage_delta.swap(
                self.report,
                self.secondary,
                step_sha256=step_sha,
                left_library_sha256=left_sha,
                right_library_sha256=right_sha,
                pair=self.pair,
            )
        except (
            ValueError,
            KeyError,
            TypeError,
            AttributeError,
            RecursionError,
            OSError,
            transport.Unavailable,
        ):
            self.failure = (
                "Couldn’t verify both library snapshots for this STEP. Recheck the model and libraries."
            )
            self.redraw(preserve_focus=True)
            if refocus and self.swap is not None and self.swap.isEnabled():
                self.swap.setFocus()
            return
        self.library, self.other = self.other, self.library
        self.report, self.secondary = self.secondary, self.report
        self.pair = flipped
        self.swapped = not self.swapped
        self.failure = ""
        self.redraw(preserve_focus=True)
        if refocus and self.swap is not None and self.swap.isEnabled():
            self.swap.setFocus()

    def clear_focus(self):
        self.selected = None
        for _, w in self.picks:
            w.setChecked(False)
        self.sync()

    def sync(self):
        visible = self.owner.panel.isChecked() and self.owner.cam.isChecked()
        canvas = self.owner.canvas
        canvas.cam_focus = self.selected if visible else None
        if canvas.cam_focus:
            self.owner.dimensions.setChecked(False)
            canvas.show_dimensions = False
            canvas.interval = None
        canvas.update()

    def _plain_item(self, feature):
        name = feature["kind"]
        if "diameter_mm" in feature:
            name = f"Ø{dimension(feature['diameter_mm'])} mm hole"
        elif "width_mm" in feature and "length_mm" in feature:
            name = f"{dimension(feature['length_mm'])} × {dimension(feature['width_mm'])} mm slot"
        return f"{feature['feature']:02d}   {name}"

    def select(self, feature):
        self.selected = None if self.selected is feature else feature
        for record, w in self.picks:
            w.setChecked(record is self.selected)
        self.sync()
        if self.selected:
            axis = feature["axis"]
            self.owner.canvas.preset("Front" if abs(axis[1]) > 0.999 else "Top")

    def disconnect_library(self):
        self.library = None
        self.display(self.n)

    def clear(self):
        self.library = None
        self.display(0)

    def _stop(self):
        if self.task is None:
            return
        self.deadline.stop()
        proc = self.task[0]
        proc.terminate()
        C.QTimer.singleShot(3200, lambda: proc.kill() if self.task and self.task[0] is proc else None)

    def shutdown(self):
        self.queued = False
        if self.task:
            proc = self.task[0]
            self._stop()
            if not proc.waitForFinished(3500):
                proc.kill()
                proc.waitForFinished(500)

    def cancel(self):
        if not self.task and not self.queued:
            return
        self.queued = False
        self.failure = (
            "Library comparison cancelled."
            if self.other
            else "CAM check cancelled. Choose a library to retry."
        )
        self._stop()
        self.redraw()

    def timeout(self):
        if not self.task and not self.queued:
            return
        self.cancel()
        self.failure = "CAM check timed out. Choose a smaller library to retry."
        self.redraw()

    def display(self, n):
        self.n = n
        self.other = None
        self.pair = self.secondary = None
        self.swapped = False
        self.failure = ""
        self.report = None
        self.clear_focus()
        self.queued = bool(self.available and self.library and n and self.owner.revisions[n - 1]["step"])
        if self.task:
            self._stop()
        elif self.queued:
            self.start()
        self.redraw()

    def start(self):
        self.queued = False
        data, suffix, _ = self.other or self.library
        try:
            part = self.owner.revisions[self.n - 1]
            _, step = documents.checked_file(self.owner.output, part, "model.step")
            payload = cutter.request(step, data, suffix)
        except (OSError, ValueError, transport.Unavailable):
            self.other = None
            self.secondary = None
            self.swapped = False
            self.failure = "Check that the original STEP file and chosen library are complete."
            return
        proc = C.QProcess(self)
        self.task = (proc, self.n, digest(step), digest(data))
        proc.finished.connect(
            lambda code, reason: self.finish(proc, code == 0 and reason == C.QProcess.NormalExit)
        )
        proc.errorOccurred.connect(
            lambda e: self.finish(proc, False) if e == C.QProcess.FailedToStart else None
        )
        self.deadline.start(59000)
        launch_cutter(proc, self.owner, payload)

    def finish(self, proc, ok):
        if not self.task or self.task[0] is not proc:
            return
        self.deadline.stop()
        _, n, step_sha, library_sha = self.task
        self.task = None
        proc.deleteLater()
        if self.owner._closing:
            return
        if self.queued:
            self.start()
        elif n == self.n and self.library and not self.failure:
            try:
                if (
                    not ok
                    or self.owner.index + 1 != n
                    or library_sha != digest((self.other or self.library)[0])
                ):
                    raise ValueError()
                part = self.owner.revisions[n - 1]
                _, step = documents.checked_file(self.owner.output, part, "model.step")
                if digest(step) != step_sha:
                    raise ValueError()
                raw = bytes(proc.readAllStandardOutput())
                if len(raw) > 2 * 1024 * 1024:
                    raise ValueError()
                result = json.loads(raw, object_pairs_hook=_json_object)
                if type(result) is not dict:
                    raise ValueError()
                if "error" in result and type(result["error"]) is str:
                    self.failure = result["error"]
                else:
                    candidate = result["report"]
                    cutter.validate_report(candidate, step_sha, library_sha)
                    if self.other:
                        if not self.report or digest(self.library[0]) == library_sha:
                            raise ValueError()
                        cutter.validate_report(self.report, step_sha, digest(self.library[0]))
                        self.pair = coverage_delta.compare(self.report, candidate, step_sha256=step_sha)
                        self.secondary = candidate
                        self.swapped = False
                    else:
                        self.report = candidate
            except (
                ValueError,
                KeyError,
                TypeError,
                AttributeError,
                RecursionError,
                OSError,
                transport.Unavailable,
            ):
                self.failure = "Couldn’t verify this CAM result. Check the local analyzer, model and library."
        if self.other and not self.pair and not self.task:
            self.other = None
            self.secondary = None
            self.swapped = False
        self.redraw()

    def save_report(self):
        if self.task or self._busy_owner() or not self.report or not self.library:
            return
        try:
            _, step = documents.checked_file(
                self.owner.output, self.owner.revisions[self.n - 1], "model.step"
            )
            step_sha = digest(step)
            left_sha = digest(self.library[0])
            cutter.validate_report(self.report, step_sha, left_sha)
            if self.pair:
                if not self.other or not self.secondary:
                    raise ValueError()
                right_sha = digest(self.other[0])
                cutter.validate_report(self.secondary, step_sha, right_sha)
                verified = coverage_delta.compare(self.report, self.secondary, step_sha256=step_sha)
                if (
                    verified != self.pair
                    or self.pair["step_sha256"] != step_sha
                    or self.pair["left_library_sha256"] != left_sha
                    or self.pair["right_library_sha256"] != right_sha
                ):
                    raise ValueError()
                result = dict(
                    self.pair,
                    format="qcam.create.library-comparison/1",
                    revision=self.n,
                    scope="Nominal geometry only. No setup, travel or tool motion check.",
                )
                name = "library-comparison"
            else:
                result = self.report
                name = "coverage"
            raw = (json.dumps(result, sort_keys=True, indent=2, allow_nan=False) + "\n").encode()
            if documents.new_document(self.owner, "Save local CAM result", f"{name}-r{self.n:02d}.json", raw):
                self.owner.notify_status("Saved the nominal CAM check with source fingerprints.")
        except (
            ValueError,
            KeyError,
            TypeError,
            AttributeError,
            RecursionError,
            OSError,
            transport.Unavailable,
        ):
            self.failure = "Couldn’t save. Check the original files and use a new name."
            self.redraw(preserve_focus=True)

    def _sweep_text(self, sweep):
        if sweep["mode"] == "straight":
            return "Straight sweep"
        return "Offset sweep   ·   Center offset " + dimension(sweep["center_offset_mm"]) + " mm"

    def _signed_mm3(self, value):
        sign = "+" if value > 0 else "−"
        return f"{sign}{dimension(abs(value))} mm³"

    def _remainder_text(self, side):
        line = f"Remainder   {dimension(side['remaining_mm3'])} mm³"
        residual = side.get("pocket_residual")
        if residual:
            line += (
                f"   ·   Depth {dimension(residual['depth_mm3'])}"
                f"   ·   Corners {dimension(residual['corners_mm3'])} mm³"
            )
        return line

    def pair_row(self, item, words):
        for heading, side in (("A", item["left"]), ("B", item["right"])):
            message = heading + "    " + side["status"].capitalize()
            if side["row"] is not None:
                message += f"    ·    Row {side['row']}"
                if side["ties"] > 1:
                    message += f"    ·    {side['ties']} tied"
            words(message, "green" if side["status"] == "full" else "warning")
            if side.get("reason"):
                words(side["reason"], "small")
            if side.get("slot_sweep"):
                words(self._sweep_text(side["slot_sweep"]), "small")
            if side.get("holder_issue"):
                words(side["holder_issue"], "small")
            if side.get("remaining_mm3") is not None and side["status"] == "partial":
                words(self._remainder_text(side), "small")
        diff = coverage_delta.row_differences(item)
        delta = diff["coverage"]
        if delta in ("lost", "gained"):
            text = "Coverage decreased" if delta == "lost" else "Coverage increased"
            if diff["remaining_delta_mm3"] is not None:
                direction = "more" if diff["remaining_delta_mm3"] > 0 else "less"
                text += f"   ·   B leaves {dimension(abs(diff['remaining_delta_mm3']))} mm³ {direction}"
            words(text, "warning" if delta == "lost" else "accent")
            if diff["residual_delta"]:
                parts = []
                for key, title in (("depth_mm3", "Depth"), ("corners_mm3", "Corners")):
                    change = diff["residual_delta"][key]
                    if change:
                        parts.append(f"{title} {self._signed_mm3(change)}")
                if parts:
                    words("Pocket delta (B − A)   ·   " + "   ·   ".join(parts), "small")
        elif diff["sweep_change"]:
            before, after = diff["sweep_change"]
            if before != after:
                detail = f"Slot sweep {before.capitalize()} → {after.capitalize()}"
            else:
                left_offset = dimension(item["left"]["slot_sweep"]["center_offset_mm"])
                right_offset = dimension(item["right"]["slot_sweep"]["center_offset_mm"])
                detail = f"Slot offset {left_offset} → {right_offset} mm"
            prefix = "Different tool   ·   " if diff["tool_changed"] else ""
            words(prefix + detail, "accent")
        elif item["choice_changed"]:
            words("Different tool" if diff["tool_changed"] else "Different tool or sweep", "accent")
        if diff["holder_change"]:
            words(
                "Holder declared in B only"
                if diff["holder_change"] == "gained"
                else "Holder declared in A only",
                "small",
            )

    def two_libraries(self, words):
        counts = coverage_delta.summary(self.pair)
        words(
            f"A    {counts['left_full']} of {counts['total']} full"
            f"      B    {counts['right_full']} of {counts['total']} full",
            "name",
        )
        words(
            f"{counts['gained']} improved    ·    {counts['lost']} reduced"
            f"    ·    {counts['choice_changed']} tool or sweep changes",
            "warning" if counts["lost"] else "muted",
        )
        if counts["sweep_changed"]:
            suffix = "s" if counts["sweep_changed"] != 1 else ""
            words(f"{counts['sweep_changed']} slot sweep difference{suffix}.", "small")
        if counts["both_incomplete"]:
            words(f"{counts['both_incomplete']} without full coverage in either library.", "warning")
        words(
            "Promoted library B to A. Prior A is now B. Comparing the same STEP."
            if self.swapped
            else "Rows belong to each library. Comparing the same STEP. Changing revision clears B.",
            "small",
        )

    def stock_actions(self, content, words):
        spec = self.owner.revisions[self.n - 1]["spec"]
        if spec["kind"] not in ("flange", "plate"):
            words("Stock preview supports flanges and flat plates.", "small")
            return
        if not (spec.get("bore_diameter") or spec.get("hole_diameter") or spec.get("slot_width")):
            words("Stock preview needs at least one modeled opening.", "small")
            return
        actions = row(gap=6)
        for side in ("A", "B") if self.pair else ("A",):
            title = ("Stock " + side) if self.pair else "Preview stock removal"
            control = button(
                title,
                lambda checked=False, k=side: self.owner.stock.begin(k),
                role="primary",
                symbol="play",
                tip="Preview stock removal" + (" · Library " + side if self.pair else ""),
            )
            self.simulations.append(control)
            control.setEnabled(self.owner._pending is None and self.owner.opening is None)
            actions.addWidget(control, 1)
        content.addLayout(actions)

    def drawing_revision(self):
        if self.task or not self.n or self.owner.index + 1 != self.n:
            return None
        revision = self.owner.revisions[self.n - 1]
        if self.available and revision["step"] and self.library:
            return None
        return revision

    def drawing_action(self, content, words):
        revision = self.drawing_revision()
        if revision is None:
            return
        try:
            preview = drawing_stock.plan(revision["spec"])
        except ValueError:
            return
        has_slot = any("width_mm" in step for step in preview["steps"])
        count = len(preview["steps"])
        words(f"{count} drawn opening" + ("s" if count != 1 else ""), "name")
        words(
            "Review each opening’s nominal depth on a filled outline. Cutter coverage is unassessed."
            if has_slot
            else "Review each bore’s nominal depth on a filled outline. Cutter coverage is unassessed."
        )
        self.drawing = button(
            "Preview drawn openings" if has_slot else "Preview drawn bores",
            lambda: self.owner.stock.begin("drawing"),
            role="primary",
            symbol="play",
        )
        self.drawing.setEnabled(self.owner._pending is None and self.owner.opening is None)
        content.addWidget(self.drawing)

    def redraw(self, *, preserve_focus=False):
        previous_selected = self.selected if preserve_focus else None
        self.simulations = []
        self.drawing = None
        self.swap = None
        self.save = None
        self.compare = None
        before = self.scroll.takeWidget()
        if before:
            before.hide()
            before.deleteLater()
        self.picks = []
        self.selected = None
        body = W.QWidget()
        body.setObjectName("rows")
        content = row(body, (17, 17, 17, 17), 9, True)

        def words(message, role="muted"):
            content.addWidget(label(message, role, True))

        def divide():
            content.addSpacing(5)
            content.addWidget(rule())
            content.addSpacing(3)

        busy = bool(self.task)
        step = bool(self.n and self.owner.revisions[self.n - 1]["step"])
        self.stop_button.setVisible(busy)
        self.load.setVisible(not busy and self.available and step)
        self.forget.setVisible(bool(self.library))
        self.load.setText("Change…" if self.library else "Choose library…")
        self.load.setEnabled(self.available)
        self.load.setAccessibleName(
            "Change Fusion library" if self.library else "Choose local Fusion library"
        )
        words("Cutter coverage" if busy or self.report else "CAM", "lead")

        def identity(source, prefix):
            file = prefix + source[2]
            text = label("", "body")
            text.setText(text.fontMetrics().elidedText(file, Qt.ElideMiddle, 239))
            text.setAccessibleName(file)
            content.addWidget(text)
            words(f"Rev {self.n:02d}   ·   Library {digest(source[0])[:12]}…", "small")

        if self.library and self.available and step:
            identity(self.library, "A    " if self.other else "")
            if self.other:
                identity(self.other, "B    ")
        if self.failure:
            words(self.failure, "warning")
        self.drawing_action(content, words)
        if self.drawing:
            divide()
        if not self.available:
            words("Cutter coverage uses the optional local Create Mill analyzer.", "small")
        elif not step:
            words("Create a model with STEP enabled to check cutter coverage.")
        elif busy:
            words("Checking the selected STEP and library locally…")
        elif not self.library:
            words("Choose a local Fusion library to check cutter coverage on the current STEP.", "small")
        elif self.report is not None:
            features = self.report["features"]
            total = len(features)
            covered = sum(f["status"] == "full" for f in features)
            divide()
            matched = {}
            pair_ready = False
            if (
                type(self.pair) is dict
                and type(self.pair.get("rows")) is list
                and all(
                    type(item) is dict
                    and type(item.get("left")) is dict
                    and type(item.get("right")) is dict
                    and "feature" in item
                    for item in self.pair["rows"]
                )
            ):
                candidate_map = {item["feature"]: item for item in self.pair["rows"]}
                if len(candidate_map) == len(self.pair["rows"]) and set(candidate_map) == {
                    f["feature"] for f in features
                }:
                    matched = candidate_map
                    pair_ready = True
            if pair_ready:
                self.two_libraries(words)
            elif total:
                words(f"Nominal coverage   ·   {covered} of {total}", "name")
                others = []
                for state in ("unresolved", "partial", "unsupported"):
                    count = sum(f["status"] == state for f in features)
                    if count:
                        others.append(f"{count} {state}")
                if others:
                    words("   ·   ".join(others), "warning")
            else:
                words("No supported openings found.", "name")
            n = self.report["unclassified_faces"]
            words(f"{n} unclassified faces. Other faces, setup and tool motion are unassessed.")
            if pair_ready:
                self.swap = button(
                    "Return to prior A" if self.swapped else "Use library B",
                    self.swap_libraries,
                    role="line",
                    tip=(
                        "Swap prior library A back to A and keep library B"
                        if self.swapped
                        else "Promote library B to A and keep prior A as B"
                    ),
                )
                self.swap.setEnabled(not self._busy_owner())
                content.addWidget(self.swap)
            actions = row(gap=6)
            self.save = button(
                "Save pair…" if pair_ready else "Save check…",
                self.save_report,
                role="line",
                symbol="export",
            )
            self.compare = button(
                "Clear B" if pair_ready else "Compare…",
                self.clear_pair if pair_ready else lambda: self.choose(against=True),
                role="line",
                tip=(
                    "Keep active library A and close library B"
                    if pair_ready
                    else "Compare with a second Fusion library"
                ),
            )
            actions.addWidget(self.compare, 1)
            actions.addWidget(self.save, 1)
            content.addLayout(actions)
            if total:
                self.stock_actions(content, words)
                words("Select an opening to locate it in the model.", "small")

                def priority(f):
                    if pair_ready:
                        item = matched[f["feature"]]
                        return (item["coverage"] != "lost", f["status"] == "full", f["feature"])
                    return (f["status"] == "full", f["feature"])

                ordered = sorted(features, key=priority)
                for f in ordered:
                    divide()
                    if "center_mm" in f and "axis" in f:
                        pick = button(
                            self._plain_item(f),
                            lambda checked=False, k=f: self.select(k),
                            role="choice",
                            symbol="target",
                            tip=f"Locate opening {f['feature']}",
                        )
                        pick.setCheckable(True)
                        self.picks.append((f, pick))
                        content.addWidget(pick)
                    else:
                        words(self._plain_item(f), "name")
                    if pair_ready:
                        self.pair_row(matched[f["feature"]], words)
                        continue
                    status = f["status"]
                    if status == "full":
                        row_name = f"Full   ·   Tool row {f['row']}"
                        if f["ties"] > 1:
                            row_name += f"   ·   {f['ties']} tied"
                        words(row_name, "green")
                    else:
                        words(status.capitalize(), "warning")
                    if f.get("reason"):
                        words(f["reason"], "small")
                    if f.get("slot_sweep"):
                        words(self._sweep_text(f["slot_sweep"]), "small")
                    if f.get("holder_issue"):
                        words(f["holder_issue"], "small")
                    if f.get("remaining_mm3") is not None and status == "partial":
                        words(self._remainder_text(f), "small")
                if previous_selected is not None and self.picks:
                    preserved = coverage_delta.find_feature(
                        (record for record, _ in self.picks), previous_selected
                    )
                    if preserved is not None:
                        self.selected = preserved
                        for record, widget in self.picks:
                            widget.setChecked(record is preserved)
        if self.report:
            divide()
            words(
                "Nominal geometry only. Coverage assumes filled openings. It does not verify fixtures, holders, machine travel or tool motion.",
                "small",
            )
        content.addStretch()
        self.scroll.setWidget(body)
        self.scroll.verticalScrollBar().setValue(0)
        if hasattr(self.owner, "cam"):
            self.sync()

"""Local revision, supplier and diameter checks beside the active part."""

from PySide6 import QtCore as C, QtWidgets as W
from PySide6.QtCore import Qt
import viewer
from studio import documents, interface, handoff, inspection, pin_check, revisions, transport
from studio import angle_review, inspection_results, marks, returned
from studio.inspection_results import millimetres as actual_value
from studio.mounting import MountDialog
from studio.controls import row, label, button, rule, Selector


def dimension(value):
    if value is None:
        return "—"
    return viewer.number(round(value, 6)) if abs(value) >= 1e-6 or value == 0 else f"{value:.4g}"


def fingerprint(item):
    key = "model.step" if item["step"] else "model.stl"
    return item["sha256"][key]


class ReviewPane(W.QScrollArea):
    def __init__(self, window):
        super().__init__()
        self.owner = window
        self.setWidgetResizable(True)
        self.setAccessibleName("Revision and supplier review")
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.n = self.base = 0
        self.overlay = None
        self.reading_buttons = []
        self.observations = {}
        self.pins = {}

    def clear(self):
        self.stop_overlay()
        self.n = self.base = 0
        self.reading_buttons.clear()
        self.observations.clear()
        self.pins.clear()
        old = self.takeWidget()
        if old:
            old.deleteLater()
        self.overlay = None

    def current(self):
        return self.owner.revisions[self.n - 1]

    def prior(self):
        return self.owner.revisions[self.base - 1] if self.base else None

    def sync_overlay(self):
        canvas = self.owner.canvas
        enabled = (
            self.owner.panel.isChecked()
            and self.owner.review.isChecked()
            and self.base
            and self.overlay is not None
            and self.overlay.isChecked()
        )
        if enabled or not self.owner.review.isChecked() or not self.owner.panel.isChecked():
            self.clear_reading()
        if enabled:
            self.owner.dimensions.setChecked(False)
            canvas.show_dimensions = False
            canvas.interval = None
        canvas.comparison = self.prior()["spec"] if enabled else None
        canvas.update()

    def stop_overlay(self):
        self.clear_reading()
        if self.overlay is not None:
            self.overlay.setChecked(False)
        self.owner.canvas.comparison = None
        self.owner.canvas.update()

    def _pair(self, k, v, role="name"):
        line = row(gap=8)
        line.addWidget(label(k, "muted", True), 1)
        number = label(v, role)
        number.setTextInteractionFlags(Qt.TextSelectableByMouse)
        line.addWidget(number)
        self.layout_rows.addLayout(line)

    def _start(self, name):
        self.layout_rows.addSpacing(7)
        self.layout_rows.addWidget(rule())
        self.layout_rows.addSpacing(4)
        self.layout_rows.addWidget(label(name, "name"))

    def _diff(self, field):
        unit = " " + field["unit"] if field["unit"] else ""
        values = f"{dimension(field['before'])}  →  {dimension(field['after'])}{unit}"
        item = row(gap=2, vertical=True)
        item.addWidget(label(field["label"], "muted", True))
        value = label(values, "reply", True)
        value.setTextInteractionFlags(Qt.TextSelectableByMouse)
        item.addWidget(value)
        self.layout_rows.addLayout(item)

    def _jump(self, idx):
        if idx < 0:
            return
        value = self.earlier.itemData(idx)
        if value != self.base:
            self.display(self.n, value)
            self.earlier.setFocus()

    def attached_pin(self):
        record = self.pins.get((self.base, self.n))
        if record is None:
            return None
        if (
            record["prior_bundle"] != self.prior()["sha256"]["part.zip"]
            or record["bundle"] != self.current()["sha256"]["part.zip"]
        ):
            raise ValueError("The pin check belongs to a different pair of models.")
        return record["diameter_mm"]

    def pin_summary(self):
        size = self.attached_pin()
        if size is None:
            return None
        return pin_check.summary(pin_check.assess(self.prior()["spec"], self.current()["spec"], size))

    def set_pin(self, dialog, size):
        if (
            self.n != dialog.n
            or self.base != dialog.base
            or self.prior() is not dialog.prior
            or self.current() is not dialog.now
            or self.owner.index + 1 != self.n
            or self.owner.opening
            or self.owner._pending
        ):
            raise ValueError("Comparison changed.")
        key = (self.base, self.n)
        if size is None:
            del self.pins[key]
        else:
            prior, current = self.prior(), self.current()
            pin_check.assess(prior["spec"], current["spec"], size)
            for revision in (prior, current):
                documents.checked_set(self.owner.output, revision)
            self.pins[key] = dict(
                base=self.base,
                revision=self.n,
                prior_bundle=prior["sha256"]["part.zip"],
                bundle=current["sha256"]["part.zip"],
                diameter_mm=size,
            )
        self.owner.unsaved_note = True

    def check_mounts(self):
        dialog = MountDialog(self)
        dialog.exec()
        changed = dialog.changed
        dialog.deleteLater()
        if changed:
            self.display(self.n, self.base)
            self.save_zip.setFocus()
            self.ensureWidgetVisible(self.save_zip, 8, 100)
            self.owner.notify_status("Supplier review updated. Save the conversation to keep this selection.")

    def supplier_summary(self, col):
        pin = self.pin_summary()
        self.pin_badge = None
        if pin is None:
            col.addWidget(
                label(
                    "Save the model, changes and opening list. Check ZIP compares the original files.",
                    "muted",
                    True,
                )
            )
            return
        size = pin_check.mm(pin["pin_diameter_mm"])
        delta = pin["limiting_diametral_mm"]
        value = ("+" if delta > 0 else "") + pin_check.mm(delta)
        status = {"clearance": "clearance", "interference": "interference", "line_to_line": "line to line"}[
            pin["status"]
        ]
        group = W.QFrame()
        group.setObjectName("pinEvidence")
        group.setStyleSheet(
            "QFrame#pinEvidence {background:#f1f5ff;border-radius:8px;border:1px solid #c9d7f7}"
        )
        card = row(group, (12, 9, 12, 11), 5, True)
        title = row(gap=7)
        title.addWidget(label(f"Ø{size} mm pin  ·  In ZIP", "name", True), 1)
        self.edit_pin = button(
            "Edit", self.check_mounts, role="line", tip="Edit or remove the attached pin check"
        )
        self.edit_pin.setAccessibleName("Edit attached pin check")
        title.addWidget(self.edit_pin)
        card.addLayout(title)
        self.pin_badge = label(f"{value} mm  ·  Nominal {status}", "accent" if delta > 0 else "warning", True)
        card.addWidget(self.pin_badge)
        card.addWidget(
            label(
                f"{pin['shared']} shared   ·   {pin['prior_only']} prior only   ·   {pin['current_only']} new",
                "body",
                True,
            )
        )
        card.addWidget(
            label("Minimum diameter difference across shared centers. Fit unchecked.", "small", True)
        )
        col.addWidget(group)

    def mount_faces(self, faces):
        self._start("Bracket mounting faces")
        self.layout_rows.addWidget(
            label("Nominal centers in mm. Each face has its own datum.", "muted", True)
        )
        for name, face in faces.items():
            counts = face["counts"]
            axis = face["axis"]
            fields = row(gap=7)
            caption = f"{face['label']}   ·   from {face['datum']}"
            fields.addWidget(label(caption, "name", True), 1)
            preset = "Top" if name == "base" else "Front"
            switch = button(
                preset,
                lambda _checked=False, view=preset: self.show_face(view),
                role="line",
                tip=f"View the {name} mounting face",
            )
            self.face_views[name] = switch
            fields.addWidget(switch)
            self.layout_rows.addLayout(fields)
            self.layout_rows.addWidget(
                label(
                    "   ·   ".join(
                        f"{counts[key]} {key}"
                        for key in ("shared", "moved", "added", "removed", "changed")
                        if key == "shared" or counts[key]
                    ),
                    "body",
                    True,
                )
            )
            for detail in face["rows"]:
                if detail["state"] == "unchanged":
                    continue

                def position(record):
                    if not record:
                        return "—"
                    x, y = record["center_mm"]
                    return f"X {dimension(x)}   {axis} {dimension(y)}"

                values = [position(detail[key]) for key in ("before", "after")]
                if detail["state"] == "changed":
                    continue  # Shared diameter and depth edits appear above, once.
                self.layout_rows.addWidget(label(f"{detail['label']}   ·   {detail['state']}", "muted", True))
                self.layout_rows.addWidget(label("   →   ".join(values), "body", True))
        self.layout_rows.addWidget(label("Center matches do not establish fit.", "small", True))

    def show_face(self, view):
        if self.overlay:
            self.overlay.setChecked(True)
            self.sync_overlay()
        self.owner.canvas.preset(view)

    def display(self, n, base):
        self.stop_overlay()
        self.reading_buttons.clear()
        self.read_return = self.open_report = self.save_report = None
        self.n, self.base = n, base
        self.overlay = None
        self.mounts = None
        self.face_views = {}
        old = self.takeWidget()
        if old:
            old.hide()
            old.deleteLater()
        now = self.current()
        spec = now["spec"]
        page = W.QWidget()
        page.setObjectName("rows")
        self.layout_rows = col = row(page, (17, 16, 17, 22), 9, True)
        self.earlier = Selector(page)
        self.earlier.setVisible(n > 1)
        self.earlier.setAccessibleName("Compare from revision")
        heading = row(gap=6)
        heading.addWidget(label(f"Revision {n:02d}", "lead"))
        heading.addStretch()
        if n > 1:
            heading.addWidget(label("From", "muted"))
            for i in range(n - 1, 0, -1):
                self.earlier.addItem(f"Rev {i:02d}", i)
            self.earlier.setCurrentIndex(self.earlier.findData(base))
            self.earlier.currentIndexChanged.connect(self._jump)
            heading.addWidget(self.earlier)
        col.addLayout(heading)
        if base:
            old_spec = self.prior()["spec"]
            details = revisions.compare(old_spec, spec)
            if not details["same_kind"]:
                col.addWidget(
                    label("Different part families. Dimensions and openings aren’t paired.", "muted", True)
                )
            elif not details["fields"]:
                col.addWidget(label("Both revisions have the same nominal dimensions.", "muted", True))
            else:
                for field in details["fields"]:
                    self._diff(field)
                counts = [len(details[k]) for k in ("added", "removed", "changed", "unchanged")]
                slot = marks.slot_change(old_spec, spec)
                faces = angle_review.compare(old_spec, spec)["faces"] if spec["kind"] == "angle" else None
                rounds = (
                    any(counts[:3])
                    if not faces
                    else any(item["outline_changed"] for face in faces.values() for item in face["rows"])
                )
                if slot or rounds:
                    title = (
                        "Compare openings"
                        if slot and rounds
                        else "Compare center slot"
                        if slot
                        else "Compare round holes"
                    )
                    self.overlay = button(
                        title,
                        self.sync_overlay,
                        role="line",
                        symbol="target",
                        tip="Outline the changed openings on both revisions",
                    )
                    self.overlay.setCheckable(True)
                    col.addWidget(self.overlay)
                    a, b, c, d = counts
                    totals = "   ·   ".join(
                        f"{count} {name}"
                        for count, name in zip((a, b, c, d), ("added", "removed", "changed", "unchanged"))
                        if count
                    )
                    if rounds:
                        col.addWidget(label("Round holes   ·   " + totals, "muted", True))
                    if slot:
                        col.addWidget(label(f"Center slot {slot}", "muted", True))
                    key = row(gap=12)
                    old_key = label("– –  Prior", "old")
                    key.addWidget(old_key)
                    key.addWidget(label("━━  Current", "accent"))
                    key.addStretch()
                    col.addLayout(key)
                    col.addWidget(
                        label(
                            "Projected outlines can include hidden faces. Edge-on openings are omitted.",
                            "small",
                            True,
                        )
                    )
                if faces and any(face["rows"] for face in faces.values()):
                    self.mount_faces(faces)
                if details["checks"]:
                    self._start("Affected measurements")
                    for check in details["checks"]:
                        self._diff(check)
            if all(s["kind"] in ("plate", "flange") for s in (spec, old_spec)) and (
                spec["hole_diameter"] or old_spec["hole_diameter"]
            ):
                shared = len(interface.compare(old_spec, spec)["shared"])
                self.mounts = button(
                    "Check mounting pattern…", self.check_mounts, role="line", symbol="geometry"
                )
                col.addWidget(self.mounts)
                col.addWidget(
                    label(
                        f"{shared} shared mounting center"
                        + ("s" if shared != 1 else "")
                        + ". Center bore counted separately.",
                        "muted",
                        True,
                    )
                )
            delta = details["volume_delta_mm3"]
            self._pair("Volume change", ("+" if delta > 0 else "") + dimension(delta) + " mm³", "body")
        else:
            col.addWidget(
                label("First revision. Change a dimension in chat to compare the two designs.", "muted", True)
            )
        note = self.owner.notes.get(n)
        self.edit_note = button(
            "Edit review note…" if note else "Add review note…",
            self.owner.edit_note,
            role="line",
            symbol="note",
        )
        if note:
            self._start(note["type"])
            for key, role in (("text", "body"), ("reason", "muted")):
                if note[key]:
                    value = note[key]
                    field = label(value[:200] + "…" if len(value) > 200 else value, role, True)
                    field.setMinimumWidth(1)
                    field.setTextInteractionFlags(Qt.TextSelectableByMouse)
                    col.addWidget(field)
        col.addWidget(self.edit_note)
        self._start("Supplier review")
        self.supplier_summary(col)
        self.save_zip = button("Save ZIP…", self.export_zip, role="line", symbol="export")
        self.inspect_zip = button(
            "Check ZIP…",
            self.check_zip,
            role="line",
            symbol="check",
            tip="Compare the unedited ZIP with the current revision and baseline",
        )
        package = row(gap=7)
        package.addWidget(self.save_zip, 1)
        package.addWidget(self.inspect_zip, 1)
        col.addLayout(package)
        self.zip_result = label("", "muted", True)
        self.zip_result.setProperty("notice", True)
        self.zip_result.setMargin(10)
        self.zip_result.hide()
        col.addWidget(self.zip_result)

        openings = revisions.openings(spec)
        self._start("Diameter inspection")
        if openings:
            col.addWidget(
                label(
                    f"{len(openings)} round openings. Enter the actual diameter and both absolute limits in mm in the CSV.",
                    "muted",
                    True,
                )
            )
            self.save_sheet = button("Blank CSV…", self.export_csv, role="line")
            self.read_sheet = button("Check CSV…", self.check_csv, role="line")
            buttons = row(gap=7)
            buttons.addWidget(self.save_sheet, 1)
            buttons.addWidget(self.read_sheet, 1)
            col.addLayout(buttons)
            self.read_return = button(
                "Read filled ZIP…",
                lambda: self.load_readings("return"),
                role="line",
                symbol="check",
                tip="Read the completed inspection.csv and check every other file against this review",
            )
            col.addWidget(self.read_return)
            self.open_report = button("Open results…", lambda: self.load_readings("report"), role="line")
            self.save_report = button("Save results…", self.export_results, role="line")
            self.save_report.setEnabled(False)
            reports = row(gap=7)
            reports.addWidget(self.open_report, 1)
            reports.addWidget(self.save_report, 1)
            col.addLayout(reports)
            self.results = label("No measurements loaded.", "muted", True)
            self.results.setProperty("notice", True)
            self.results.setMargin(10)
            col.addWidget(self.results)
            self.zip_provenance = label("", "small", True)
            self.zip_provenance.hide()
            col.addWidget(self.zip_provenance)
            self.worksheet = W.QWidget()
            col.addWidget(self.worksheet)
            self.show_results(self.observations.get((n, fingerprint(now))))
        else:
            self.save_sheet = self.read_sheet = None
            col.addWidget(label("No round through holes in this revision.", "muted", True))
        self._start("Model reference")
        fmt = "STEP" if now["step"] else "STL"
        ref = label(f"{fmt}   ·   SHA-256   ·   {fingerprint(now)[:16]}…", "muted", True)
        ref.setToolTip(fingerprint(now))
        col.addWidget(ref)
        col.addWidget(
            label(
                "Nominal model only. Confirm tolerances, material, finish and process against the approved drawing.",
                "small",
                True,
            )
        )
        col.addStretch()
        self.setWidget(page)
        self.verticalScrollBar().setValue(0)
        self.sync_overlay()

    def set_result(self, element, text, warning=False, *, verified=False):
        element.setText(text)
        element.setProperty("role", "warning" if warning else "green" if verified else "accent")
        element.style().unpolish(element)
        element.style().polish(element)
        element.show()
        element.updateGeometry()
        C.QTimer.singleShot(
            20,
            lambda: self.ensureWidgetVisible(element, 4, 12)
            if self.isVisible() and element in (self.zip_result, getattr(self, "results", None))
            else None,
        )

    def clear_reading(self):
        self.owner.canvas.inspection_focus = None
        for _, pick in self.reading_buttons:
            pick.setChecked(False)
        self.owner.canvas.update()

    def locate_reading(self, opening, widget):
        if (
            self.owner.index + 1 != self.n
            or not self.isEnabled()
            or (opening, widget) not in self.reading_buttons
        ):
            return
        show = widget.isChecked()
        self.stop_overlay()
        if not show:
            return
        self.owner.cutters.clear_focus()
        self.owner.dimensions.setChecked(False)
        canvas = self.owner.canvas
        canvas.interval = None
        canvas.show_dimensions = False
        canvas.inspection_focus = opening
        widget.setChecked(True)
        self.ensureWidgetVisible(widget, 6, 30)
        canvas.preset("Front" if opening["axis"][1] else "Top")

    def show_results(self, record):
        if not record:
            return
        report = record["report"]
        self.save_report.setEnabled(True)
        warning = report["outside"] or report["missing"] or report["incomplete"]
        title = {"csv": "CSV", "return": "Filled ZIP", "report": "Saved results"}[record["from"]]
        self.results.setText(
            f"{title}   ·   Rev {self.n:02d}   ·   {report['outside']} outside\n"
            f"{report['inside']} inside   ·   {report['incomplete']} incomplete   ·   {report['missing']} missing"
        )
        self.results.setProperty("role", "warning" if warning else "green")
        scope = record["zip_scope"]
        if scope is not None:
            baseline, pin = scope
            context = f"Rev {self.n:02d}"
            if baseline:
                context += f" from Rev {baseline:02d}"
            if pin is not None:
                context += f" with the Ø{pin_check.mm(pin)} mm pin check"
            detail = f"Other ZIP files matched {context} when loaded."
            if scope != self.reading_scope():
                detail += " Current supplier review differs."
            self.zip_provenance.setText(detail)
            self.zip_provenance.show()
        fields = row(self.worksheet, gap=8, vertical=True)
        features = {item["id"]: item for item in revisions.openings(self.current()["spec"])}
        for d in inspection_results.ordered(report):
            status = d["status"]
            delta = inspection_results.deviation(d)
            flag = status.capitalize()
            if delta is not None:
                sign = "+" if delta > 0 else ""
                boundary = "above max" if delta > 0 else "below min"
                flag = f"{sign}{actual_value(delta)} mm {boundary}"
            header = row(gap=8)
            header.addWidget(label(d["label"], "name", True), 1)
            header.addWidget(label(flag, "green" if status == "inside" else "warning", True), 1)
            fields.addLayout(header)
            if status != "missing":
                actual, low, high = [actual_value(d[key]) for key in ("actual", "lower", "upper")]
                fields.addWidget(label(f"Measured {actual}   ·   Limits {low} to {high} mm", "body", True))
            opening = features[d["id"]]
            mark = dict(
                id=d["id"],
                center_mm=opening["center"],
                axis=opening["axis"],
                diameter_mm=opening["diameter"],
                status=status,
                caption=f"{d['label']}   ·   {flag}",
            )
            pick = button(
                "Show on model", None, symbol="target", role="line", tip=f"Locate {d['label']} on the model"
            )
            pick.setCheckable(True)
            pick.clicked.connect(lambda _checked=False, m=mark, w=pick: self.locate_reading(m, w))
            fields.addWidget(pick)
            self.reading_buttons.append((mark, pick))
            fields.addWidget(rule())
        fields.addWidget(
            label(
                "Readings and limits are user-supplied. Sender identity and fit are unverified. Save results separately from chat.",
                "small",
                True,
            )
        )

    def files(self):
        return documents.checked_set(self.owner.output, self.current())

    def reading_scope(self):
        return self.base, self.attached_pin()

    def package(self):
        prior = (self.base, documents.checked_set(self.owner.output, self.prior())) if self.base else None
        return handoff.build(self.files(), self.n, prior=prior, pin_diameter_mm=self.attached_pin())

    def export_zip(self):
        if not self.n or not self.isEnabled():
            return
        try:
            n, base, selected = self.n, self.base, self.current()
            data = self.package()
            handoff.verify(data, n, fingerprint(selected))

            def recheck():
                if (
                    self.owner._closing
                    or not self.isEnabled()
                    or (self.n, self.base) != (n, base)
                    or self.current() is not selected
                    or self.package() != data
                ):
                    raise ValueError("The review changed. Check the selected revisions and save again.")

            if documents.new_document(
                self.owner,
                f"Save supplier review · Rev {n:02d}",
                f"review-r{n:02d}.zip",
                data,
                before_write=recheck,
            ):
                if self.attached_pin() is not None:
                    self.set_result(
                        self.zip_result, f"Rev {self.n:02d} ZIP saved with mounting.csv and the pin check."
                    )
                self.owner.notify_status(f"Saved the review for revision {self.n:02d}.")
        except (ValueError, OSError, transport.Unavailable) as exc:
            self.owner.warn(
                str(exc)
                if isinstance(exc, ValueError) and str(exc)
                else "Check the original files and choose a new destination."
            )

    def check_zip(self):
        try:
            data = documents.pick_document(self.owner, "Check supplier review", ".zip", 32 * 1024 * 1024)
            if data is None:
                return
            part = self.current()
            manifest = handoff.verify(data, self.n, fingerprint(part))
            baseline = manifest["prior"]["revision"] if manifest["prior"] else 0
            if baseline != self.base:
                raise ValueError(
                    "The model matches but the comparison revision differs. Check the From selector."
                )
            if manifest.get("mounting") != self.pin_summary():
                raise ValueError(
                    "The pin check differs. Compare the pin diameter and the attached revision pair."
                )
            if data != self.package():
                raise ValueError("The review contents differ from a fresh export of these revisions.")
            self.set_result(
                self.zip_result,
                f"All files match revision {self.n:02d}"
                + (
                    " and the attached pin check."
                    if self.attached_pin() is not None
                    else " and this comparison."
                )
                + " Sender identity is unverified.",
                verified=True,
            )
        except (ValueError, OSError, transport.Unavailable) as exc:
            message = (
                str(exc)
                if isinstance(exc, ValueError) and str(exc)
                else "Couldn’t check the package. Check the original model files."
            )
            if message == handoff._BAD_PACKAGE and self.read_return is not None:
                message = "ZIP differs from the original. If inspection.csv was filled in, use Read filled ZIP below."
            self.set_result(self.zip_result, message, True)

    def export_csv(self):
        try:
            self.files()
            part = self.current()
            raw = inspection.template(part["spec"], self.n, fingerprint(part))
            if documents.new_document(
                self.owner, "Save inspection sheet", f"diameters-r{self.n:02d}.csv", raw
            ):
                self.owner.notify_status(f"Saved the blank inspection sheet for revision {self.n:02d}.")
        except (ValueError, OSError, transport.Unavailable) as exc:
            self.owner.warn(
                str(exc)
                if isinstance(exc, ValueError) and str(exc)
                else "Check the model and destination files."
            )

    def check_csv(self):
        self.load_readings("csv")

    def load_readings(self, kind):
        if not self.isEnabled() or not self.n:
            return
        scroll = self.verticalScrollBar().value()
        part = self.current()
        key = (self.n, fingerprint(part))
        title, suffix, limit = {
            "csv": ("Check diameter sheet", ".csv", inspection.MAX_BYTES),
            "return": ("Read filled inspection ZIP", ".zip", returned.MAX_BYTES),
            "report": ("Open Create diameter results", ".json", inspection_results.MAX_BYTES),
        }[kind]
        try:
            raw = documents.pick_document(self.owner, title, suffix, limit)
            if raw is None or self.n != key[0] or self.current() is not part:
                return
            self.files()
            scope = None
            if kind == "return":
                raw = returned.worksheet(raw, self.package(), part["spec"], *key)
                scope = self.reading_scope()
            elif kind == "report":
                raw = inspection_results.reopen(raw, part["spec"], *key)
            report = inspection.review(raw, part["spec"], *key)
            self.observations[key] = {"report": report, "sheet": raw, "from": kind, "zip_scope": scope}
            error = None
        except (ValueError, OSError, transport.Unavailable) as exc:
            self.observations.pop(key, None)
            error = (
                str(exc)
                if isinstance(exc, ValueError) and str(exc)
                else "Couldn’t check the readings. Check the original files."
            )
        self.display(self.n, self.base)
        self.verticalScrollBar().setValue(scroll)
        if error:
            self.set_result(self.results, error, True)
        action = {"csv": self.read_sheet, "return": self.read_return, "report": self.open_report}[kind]
        action.setFocus()
        if self.reading_buttons:
            self.ensureWidgetVisible(self.reading_buttons[0][1], 6, 26)
        else:
            self.ensureWidgetVisible(self.results, 6, 65)

    def export_results(self):
        if not self.n or not self.isEnabled():
            return
        part = self.current()
        key = (self.n, fingerprint(part))
        current = self.observations.get(key)
        if not current:
            return
        try:
            self.files()
            raw = inspection_results.build(current["sheet"], part["spec"], *key)
            if documents.new_document(
                self.owner, "Save Create diameter results", f"diameter-results-r{self.n:02d}.json", raw
            ):
                self.owner.notify_status(f"Saved diameter results for revision {self.n:02d}.")
        except (ValueError, OSError, transport.Unavailable) as exc:
            self.owner.warn(
                str(exc)
                if isinstance(exc, ValueError) and str(exc)
                else "Couldn’t save results. Check the model and destination."
            )

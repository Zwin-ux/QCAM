"""Read-only stock playback for a drawing or one checked CAM library."""

from hashlib import sha256
import json
import math

from PySide6 import QtCore as C, QtWidgets as W
from PySide6.QtCore import Qt

from studio import documents, drawing_stock, removal, transport
from studio.controls import button, icon, label, row, rule
from studio.revisions import opening_size, stock_opening_text
from viewer import number


UNITS = 20
_DRAWING = "drawing"


def amount(value):
    return f"{value:,.3f} mm³"


class Timeline(W.QSlider):
    toggle = C.Signal()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Space:
            if not event.isAutoRepeat():
                self.toggle.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class StockPanel(W.QWidget):
    def __init__(self, owner, drawing, foot):
        super().__init__()
        self.owner = owner
        self.foot = foot
        self.plan = None
        self.state = None
        self.revision = None
        self.source = None
        self.side = None
        self.timer = C.QTimer(self)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.setInterval(40)
        self.timer.timeout.connect(self.tick)
        self.setAccessibleName("Stock removal inspection")
        self.strip = W.QFrame()
        self.strip.setFixedHeight(62)
        self.strip.setAccessibleName("Stock playback controls")
        strip = row(self.strip, (13, 0, 13, 0), 5)
        self.play = button("Play", self.toggle, symbol="play", role="primary", tip="Play stock preview")
        self.play.setFixedWidth(104)
        self.start = button("Show blank", lambda: self.seek(0), symbol="start", only=True)
        self.back = button("Previous opening", lambda: self.step(-1), symbol="left", only=True)
        self.forward = button("Next opening", lambda: self.step(1), symbol="right", only=True)
        self.end = button(
            "Show remaining stock", lambda: self.seek(self.slider.maximum()), symbol="end", only=True
        )
        self.slider = Timeline(Qt.Horizontal)
        self.slider.setSingleStep(1)
        self.slider.setPageStep(UNITS)
        self.slider.setMinimumWidth(98)
        self.slider.setMinimumHeight(33)
        self.slider.setAccessibleName("Preview depth by opening")
        self.slider.setAccessibleDescription(
            "Left and right adjust depth. Page Up and Page Down step through openings. Home resets and End shows remaining stock. Space toggles playback."
        )
        self.slider.setToolTip("Depth preview   ·   Space to play or pause   ·   Home / End")
        self.slider.setStyleSheet("""
            QSlider{background:white;border:1px solid white;border-radius:5px;padding:0 8px}
            QSlider:focus{border:1px solid #799aea}
            QSlider::groove:horizontal{height:5px;background:#d7e1ed;border-radius:2px}
            QSlider::sub-page:horizontal{background:#2146ea;border-radius:2px}
            QSlider::handle:horizontal{background:#163fef;width:12px;margin:-5px 0;border:1px solid white;border-radius:7px}
        """)
        self.slider.toggle.connect(self.toggle)
        self.slider.valueChanged.connect(self.seek)
        self.slider.sliderPressed.connect(self.pause)
        self.counter = label("Blank", "body")
        self.counter.setFixedWidth(84)
        self.counter.setAlignment(Qt.AlignCenter)
        for widget in (self.play, self.start, self.back, self.slider, self.counter, self.forward, self.end):
            strip.addWidget(widget, 1 if widget is self.slider else 0)
        drawing.addWidget(self.strip)
        self.strip.hide()
        side = row(self, vertical=True, gap=0)
        self.scroll = W.QScrollArea()
        self.scroll.setAccessibleName("Stock and remaining volume")
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setWidgetResizable(True)
        side.addWidget(self.scroll, 1)
        self.exit = button(
            "Coverage", self.return_to_cam, role="line", symbol="left", tip="Return to cutter coverage"
        )
        self.save = button("Save study…", self.save_report, role="line", symbol="export")
        side.addWidget(rule())
        actions = row(gap=8)
        actions.setContentsMargins(14, 11, 14, 13)
        actions.addWidget(self.exit, 1)
        actions.addWidget(self.save, 1)
        side.addLayout(actions)

    def inspect_source(self, side):
        cam = self.owner.cutters
        if side == _DRAWING:
            revision = cam.drawing_revision()
            if revision is None:
                raise ValueError()
            spec, files = self.checked_drawing(revision)
            source = tuple(sha256(files[key]).hexdigest() for key in ("parameters.json", "part.zip"))
            return revision, source, drawing_stock.plan(spec)
        primary = side == "A"
        source = cam.library if primary else cam.other
        report = cam.report if primary else cam.secondary
        if (
            self.owner.index < 0
            or self.owner.index + 1 != cam.n
            or not source
            or not report
            or cam.task
            or side not in ("A", "B")
            or not primary
            and not cam.pair
        ):
            raise ValueError()
        revision = self.owner.revisions[cam.n - 1]
        spec, files = self.checked_drawing(revision)
        if not revision["step"]:
            raise ValueError()
        plan = removal.plan(
            spec,
            report,
            step_sha256=sha256(files["model.step"]).hexdigest(),
            library_sha256=sha256(source[0]).hexdigest(),
        )
        return revision, source, plan

    def checked_drawing(self, revision):
        files = documents.checked_set(self.owner.output, revision)
        spec = json.loads(files["parameters.json"])
        if spec != revision["spec"]:
            raise ValueError()
        return spec, files

    def frame(self, plan, progress):
        preview = drawing_stock.frame if self.side == _DRAWING else removal.frame
        return preview(plan, progress)

    def begin(self, side="A"):
        if (
            self.plan
            or self.owner._pending
            or self.owner.opening
            or self.owner.deck.currentIndex() != 3
            or not self.owner.panel.isChecked()
        ):
            return
        try:
            revision, source, plan = self.inspect_source(side)
        except (ValueError, TypeError, KeyError, transport.Unavailable, OSError):
            cam = self.owner.cutters
            cam.failure = (
                "Couldn’t verify the drawing. Recheck the original model files."
                if side == _DRAWING
                else "Couldn’t match these openings to the checked design. Recheck the model and library."
            )
            cam.redraw()
            return
        if side == _DRAWING and self.owner.cutters.failure:
            self.owner.cutters.failure = ""
            self.owner.cutters.redraw()
        self.revision, self.source, self.plan, self.side = revision, source, plan, side
        self.n = self.owner.index + 1
        self.owner.cutters.clear_focus()
        self.owner.reviewer.stop_overlay()
        self.owner.canvas.show_dimensions = False
        self.owner.canvas.interval = None
        self.owner.dimensions.setChecked(False)
        self.owner.deck.setCurrentWidget(self)
        self.foot.hide()
        self.strip.show()
        self.owner.controls()
        self.present(f"Rev {self.n:02d}", "Library " + self.side + "    " if self.owner.cutters.pair else "")

    def present(self, caption, prefix="", *, manual=False):
        """Share playback without making a manual part into a conversation revision."""
        plan = self.plan
        self.build(caption, prefix, manual=manual)
        self.slider.blockSignals(True)
        self.slider.setRange(0, len(plan["steps"]) * UNITS)
        self.slider.blockSignals(False)
        self.slider.setEnabled(bool(plan["steps"]))
        self.play.setEnabled(bool(plan["steps"]))
        self.seek(0)
        if plan["steps"]:
            self.slider.setFocus()
        else:
            self.exit.setFocus()

    def build(self, caption, prefix, *, manual):
        plan = self.plan
        drawn = self.side == _DRAWING
        self.setAccessibleName("Drawing stock preview" if drawn else "Stock removal inspection")
        self.exit.setText("Back to CAM" if drawn else "Coverage")
        self.exit.setAccessibleName("Back to CAM" if drawn else "Return to cutter coverage")
        self.exit.setToolTip(self.exit.accessibleName())
        self.save.setText("Save preview…" if drawn else "Save study…")
        self.save.setAccessibleName(self.save.text())
        self.save.setToolTip(self.save.text())
        body = W.QWidget()
        body.setObjectName("rows")
        lines = row(body, (17, 16, 17, 20), 9, True)

        def metric(caption, value="", role="body"):
            fields = row(gap=5)
            fields.addWidget(label(caption, "muted", True), 1)
            item = label(value, role)
            item.setTextInteractionFlags(Qt.TextSelectableByMouse)
            fields.addWidget(item)
            lines.addLayout(fields)
            return item

        heading = row()
        heading.addWidget(label("Drawing stock preview" if drawn else "Stock removal", "lead"))
        heading.addStretch()
        heading.addWidget(label(caption, "muted"))
        lines.addLayout(heading)
        if drawn:
            lines.addWidget(
                label(
                    "Nominal depths in opening order. Toolpaths are unverified."
                    if manual
                    else "Nominal depths in drawing order. Cutter coverage is unassessed.",
                    "muted",
                    True,
                )
            )
        else:
            title = label()
            name = self.source[2]
            title.setText(title.fontMetrics().elidedText(prefix + name, Qt.ElideMiddle, 268))
            title.setAccessibleName(prefix + name)
            lines.addWidget(title)
            lines.addWidget(
                label("Filled outer profile. Only fully covered openings are removed.", "muted", True)
            )
        lines.addSpacing(2)
        lines.addWidget(rule())
        self.current = label("", "name", True)
        self.description = label("", "muted", True)
        self.description.setMinimumHeight(33)
        lines.addWidget(self.current)
        lines.addWidget(self.description)
        lines.addWidget(rule())
        metric("Blank", amount(plan["blank_mm3"]))
        self.removed = metric("Drawn removal" if drawn else "Removed")
        self.remaining = metric("Stock left")
        metric("Design", amount(plan["finished_mm3"]))
        self.excess = metric("Above design", "", "name")
        lines.addWidget(rule())
        om = plan["omitted"]
        if drawn:
            reference = "Design" if manual else "Parameters"
            lines.addWidget(label(f"{reference}   {self.source[0][:14]}…", "small", True))
        elif om:
            lines.addWidget(label("Uncut at the end", "name"))
            lines.addWidget(
                label(
                    f"{len(om)} opening"
                    + ("s" if len(om) != 1 else "")
                    + "    ·    "
                    + amount(plan["omitted_mm3"]),
                    "warning",
                    True,
                )
            )
            for opening in om:
                lines.addWidget(label(f"– –   {opening['label']}    {opening_size(opening)}", "old", True))
                lines.addWidget(label(opening["reason"] or opening["status"].capitalize(), "muted", True))
        else:
            lines.addWidget(label("All modeled openings are included.", "muted", True))
        if not drawn:
            lines.addWidget(rule())
            lines.addWidget(label("What this preview shows", "name"))
            lines.addWidget(
                label(
                    "Each step fills in the depth of one nominal opening. Timing and order are for review. No cutter path, fixture, holder or machine motion is verified.",
                    "muted",
                    True,
                )
            )
            lines.addWidget(
                label(
                    f"{plan['unclassified_faces']} unclassified faces. Dashed marks indicate omitted openings when viewed from above.",
                    "small",
                    True,
                )
            )
            lines.addWidget(
                label(
                    f"STEP   {plan['step_sha256'][:14]}…\nLibrary   {plan['library_sha256'][:14]}…",
                    "small",
                    True,
                )
            )
        lines.addStretch()
        self.scroll.setWidget(body)
        self.scroll.verticalScrollBar().setValue(0)

    def close_study(self):
        if self.plan is None:
            return
        self.pause()
        self.plan = self.state = self.revision = self.source = self.side = None
        self.strip.hide()
        self.foot.show()
        self.owner.canvas.show_stock(None)
        page = self.scroll.takeWidget()
        if page:
            page.deleteLater()
        self.owner.controls()

    def escape(self):
        if self.timer.isActive():
            self.pause()
        else:
            self.return_to_cam()

    def return_to_cam(self):
        drawn = self.side == _DRAWING
        self.owner.tab(3)
        action = self.owner.cutters.drawing
        if drawn and action is not None and action.isEnabled() and action.isVisible():
            action.setFocus()

    def pause(self):
        self.timer.stop()
        name = "Replay" if self.plan and self.slider.value() == self.slider.maximum() > 0 else "Play"
        self.play.setText(name)
        self.play.setIcon(icon("play", "#ffffff"))
        self.play.setAccessibleName(name + " stock preview")
        self.play.setToolTip(name + " stock preview")

    def toggle(self):
        if not self.plan or not self.plan["steps"]:
            return
        if self.timer.isActive():
            self.pause()
            return
        if self.slider.value() == self.slider.maximum():
            self.seek(0)
        self.play.setText("Pause")
        self.play.setIcon(icon("pause", "#ffffff"))
        self.play.setAccessibleName("Pause stock preview")
        self.play.setToolTip("Pause stock preview")
        self.timer.start()

    def active(self):
        return not self.owner._closing and self.owner.deck.currentWidget() is self

    def tick(self):
        if not self.plan or not self.active():
            self.pause()
            return
        if self.owner.canvas.free_to_animate():
            self.seek(self.slider.value() + 1, playing=True)

    def step(self, direction):
        position = self.slider.value() / UNITS
        step = math.floor(position) + 1 if direction > 0 else math.ceil(position) - 1
        self.seek(step * UNITS)

    def seek(self, value, *, playing=False):
        if self.plan is None:
            return
        total = self.slider.maximum()
        position = min(max(int(value), 0), total)
        self.slider.blockSignals(True)
        self.slider.setValue(position)
        self.slider.blockSignals(False)
        if not playing or position == total:
            self.pause()
        self.start.setEnabled(position > 0)
        self.back.setEnabled(position > 0)
        self.end.setEnabled(position < total)
        self.forward.setEnabled(position < total)
        self.state = self.frame(self.plan, position / UNITS)
        self.owner.canvas.show_stock(
            self.plan, self.state, fast=self.timer.isActive() or self.slider.isSliderDown()
        )
        self.save.setEnabled(self.can_save())
        if not self.owner.canvas.last_frame:
            self.display(self.state)

    def can_save(self):
        # Saving follows the painted frame on both software and Metal.
        canvas = self.owner.canvas
        return bool(
            self.plan
            and self.state
            and canvas.stock_plan is self.plan
            and canvas.stock_frame is self.state
            and canvas.painted_stock is self.state
        )

    def display(self, state):
        if not self.plan:
            return
        self.save.setEnabled(self.can_save())
        total = len(self.plan["steps"])
        complete = state["completed"]
        fraction = state["fraction"]
        if not state["progress"]:
            self.current.setText("Filled blank")
            self.description.setText(
                "Play the sequence or drag the slider to inspect a partial depth."
                if total
                else "No opening has full coverage in this library. Stock is unchanged."
            )
            self.counter.setText("Blank")
        else:
            step = self.plan["steps"][complete if fraction else complete - 1]
            heading, detail = stock_opening_text(step, drawn=self.side == _DRAWING)
            self.current.setText(heading)
            depth = state["active_depth_mm"] if fraction else step["depth_mm"]
            self.description.setText(
                f"{detail}\nDepth    {number(round(depth, 9))} of {number(step['depth_mm'])} mm"
            )
            self.counter.setText(f"{complete + (1 if fraction else 0)} / {total}")
        self.removed.setText(amount(state["removed_mm3"]))
        self.remaining.setText(amount(state["remaining_stock_mm3"]))
        self.excess.setText(amount(state["excess_mm3"]))

    def save_report(self):
        if not self.can_save():
            return
        self.pause()
        mode, plan, frame, selected, number = self.side, self.plan, self.state, self.revision, self.n
        drawn = mode == _DRAWING

        def current_bytes():
            if (
                not self.can_save()
                or self.side != mode
                or self.plan is not plan
                or self.state is not frame
                or self.revision is not selected
                or self.n != number
                or self.owner.index + 1 != number
                or not self.active()
            ):
                raise ValueError()
            revision, source, verified = self.inspect_source(mode)
            matches_source = source == self.source if drawn else source is self.source
            if revision is not selected or not matches_source or verified != plan:
                raise ValueError()
            state = self.frame(verified, frame["progress"])
            if state != frame:
                raise ValueError()
            payload = dict(
                format="qcam.create.drawing-stock/1" if drawn else "qcam.create.stock/1",
                revision=self.n,
                bundle_sha256=revision["sha256"]["part.zip"],
                plan=verified,
                frame=state,
            )
            if drawn:
                payload.update(mode=_DRAWING, parameters_sha256=source[0])
            return (
                json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n"
            ).encode("utf-8")

        def recheck():
            if current_bytes() != raw:
                raise ValueError()

        try:
            raw = current_bytes()
            name = "drawing-stock" if drawn else "stock"
            title = "Save drawing stock preview" if drawn else "Save stock study"
            if documents.new_document(
                self.owner, title, f"{name}-r{number:02d}.json", raw, before_write=recheck
            ):
                self.owner.notify_status(
                    "Saved the drawing stock preview with revision fingerprints."
                    if drawn
                    else "Saved the stock study and selected depth with source fingerprints."
                )
        except (ValueError, OSError, KeyError, TypeError, transport.Unavailable):
            self.owner.notify_status(
                "Couldn’t save the preview. Recheck the sources and use a new name."
                if drawn
                else "Couldn’t save the study. Recheck the sources and use a new name."
            )

    def commands(self):
        if not self.plan:
            return []
        return [
            (control.accessibleName(), control)
            for control in (self.play, self.start, self.back, self.forward, self.end, self.save, self.exit)
        ]

"""A single owner for program edits, cancellable study jobs and path navigation."""
from dataclasses import dataclass
from hashlib import sha256
from threading import Event, Thread

from qcam_core.mill_reference import paired, record_bytes, CAMOTICS
from qcam_core import mill_local_stock, mill_material, mill_relief_bounds
from qcam_core.mill_source import MAX_BYTES, Session, Snapshot
from qcam_core.mill_study import (MODES, PairedStockRefused, Study, build, build_relief_bounds,
                                refine, relief_bounds_available, suggested)
from qcam_core.setup_project import read_bounded
from .mill_controls import ContextLabel, elastic, toggle
from .mill_local_stock import StockDialog
from .mill_metrics import MetricsDialog
from .mill_evidence import ProfileScope, overview
from qcam_core.mill_scope import scope
from .mill_player import Player, combo
from .mill_rapid import RapidDialog, rapid
from .mill_pass_panel import PassPanel
from .program_panel import ProgramPanel
from .mill_files import MillFiles
from .mill_examples import Examples
from .mill_machines import Machines
from .mill_holding import Holding
from .mill_rigs import RigPanel
from .qt_compat import Qt, QtCore as C, QtGui as G, QtWidgets as W, Signal, QShortcut
from .setup_widgets import WorkspaceDialog, action, box, label, rule
from .studio import decorate


def _unequal_radii(path):
    if path.plot is not None:
        return bool(path.plot.varying)
    # A drawing can exceed its segment limit even on a fully assessed path.
    for event in path.review.events:
        if event.kind == "arc":
            curve = event.arc.describe(event.start_mm, event.end_mm)
            if abs(curve.r1 - curve.r0) > 1e-9:
                return True
    return False


@dataclass(frozen=True, slots=True, eq=False)
class _RangeContext:
    study: Study
    session: Session
    original: Snapshot
    working: Snapshot
    revision: int


@dataclass(frozen=True, slots=True)
class _RangeJob:
    token: Event
    context: _RangeContext
    previous: mill_relief_bounds.Study | None


def _matching_range(result, study):
    return (relief_bounds_available(study)
            and mill_relief_bounds.matches(result, study.working.review, study.material,
                                          study.pitch / 1000, study.removal))


class MillWorkspace(W.QWidget):
    finished = Signal(object, object, str)
    refined = Signal(object, object, object, str)
    stock_finished = Signal(object, object, str)
    range_finished = Signal(object, object, str)

    def __init__(self, window, head):
        super().__init__(window)
        self.window = window
        self.job = self.study = self._requested = None
        self._had_review = False
        self._layer_source = None
        self._stock_request = None
        self._range_request = self._range_context = None
        self._range_command = self._range_command_state = None
        self._refinement_command = self._refinement_command_state = None
        self._stock_assessment = (None, "", False)
        self.rapid_dialog = self._rapid_request = None
        self._metrics_dialog = self._metrics_binding = None
        self._metrics_workers = []
        self.embedded = None
        self.record = None
        self.record_issue = ""
        self.shortcuts = []
        self.title = ContextLabel("Offline review", "breadcrumb")
        head.addWidget(self.title, 1)
        self.files = MillFiles(self)
        head.addWidget(self.files.button)
        head.addWidget(self.files.cancel_open)
        self.examples = Examples(self)
        head.addWidget(self.examples.button)
        self.program = toggle("Program", self.show_editor)
        self.review = toggle("Path review", self.request, False)
        self.review.setAccessibleName("Review paths for the current program")
        self.machine_button = toggle("Machines",self.show_machines,False)
        for control, glyph in ((self.program,"mill"), (self.review,"motion"),(self.machine_button,"spindle")):
            head.addWidget(decorate(control, glyph, "#f1f4f7",18))
        self.fixture_button = toggle("Fixture", self.show_fixture, False, "Inspect static vise geometry")
        head.addWidget(decorate(self.fixture_button,"fixture","#f1f4f7",18))
        self.editor = ProgramPanel(self)
        self.player = Player()
        self.pages = W.QStackedWidget()
        self.entry = W.QWidget()
        self.pages.addWidget(self.entry)
        self.pages.addWidget(self.player)
        self.passes = PassPanel()
        self.pages.addWidget(self.passes)
        self.passes.chosen.connect(self.player.seek)
        self.passes.back.connect(self.request)
        self.player.passes_requested.connect(self.show_passes)
        self.machines = Machines(self.show_models)
        self.pages.addWidget(self.machines)
        self.rigs = RigPanel(self)
        self.pages.addWidget(self.rigs)
        self.holding = Holding(self)
        self.pages.addWidget(self.holding)
        box(self, spacing=0).addWidget(self.pages)
        col = box(self.entry, spacing=0)
        strip = W.QWidget()
        strip.setObjectName("strip")
        row = box(strip, True, (14, 6, 14, 6))
        row.addWidget(label("Review as", "muted"))
        self.profile = combo("Offline interpretation profile", [(v[0], k) for k,v in MODES.items()])
        row.addWidget(self.profile)
        self.scope_token = object()
        self._scope_dialog = None
        self.scope_button = action("Scope…", self.show_scope, "line", "Profile scope")
        row.addWidget(self.scope_button)
        self.pages.currentChanged.connect(self._retire_scope)
        self.profile.currentIndexChanged.connect(self._retire_scope)
        self.pitch = combo("Maximum stock sample spacing", [("0.125 mm",125),("0.25 mm",250),
                                                          ("0.5 mm",500),("1 mm",1000)])
        self.pitch.setCurrentIndex(1)
        row.addWidget(self.pitch)
        self.note = elastic(label("", "muted", True))
        row.addWidget(self.note, 1)
        self.run_button = decorate(action("Review path", self._review_program, "main",
                                          "Assess the working copy offline"), "play", "#ffffff")
        self.stop = action("Cancel", self.cancel, "line")
        row.addWidget(self.stop)
        row.addWidget(self.run_button)
        col.addWidget(strip)
        col.addWidget(rule())
        col.addWidget(self.editor, 1)
        self.editor.loaded.connect(self._opened)
        self.editor.open_review.connect(self.files.open_path)
        self.editor.content_changed.connect(self._sync)
        self.editor.line_shown.connect(self._editor_selection)
        self.profile.currentIndexChanged.connect(self._sync)
        self.pitch.currentIndexChanged.connect(self._pitch_changed)
        self.player.edit.connect(self.show_editor)
        self.player.evidence.connect(self.details)
        self.player.refine_requested.connect(self.refine_grid)
        self.player.retry_requested.connect(self.retry_files)
        self.player.stock_requested.connect(self.set_stock)
        self.player.stock_cancelled.connect(self.cancel_stock_preview)
        self.player.range_requested.connect(self.toggle_depth_range)
        self.player.range_cancelled.connect(self.cancel_depth_range)
        self.player.range_context_changed.connect(self._range_view_changed)
        self.player.selected.connect(self._refresh_material_bindings)
        self.player.rapid_requested.connect(self.compare_rapid)
        self.player.rapid_changed.connect(self._sync_rapid)
        self.player.metrics_requested.connect(self.path_metrics)
        self.player.metrics_changed.connect(self._sync_metrics)
        self.player.mode.currentIndexChanged.connect(self._stock_mode_changed)
        self.pages.currentChanged.connect(self._stock_page_changed)
        self.refined.connect(self._refined)
        self.finished.connect(self._receive)
        self.stock_finished.connect(self._stock_received)
        self.range_finished.connect(self._range_received)
        for keys, callback in (("Ctrl+Return", self.request), ("Ctrl+1", self.show_editor),
                               ("Ctrl+2", self.request), ("Ctrl+3", self.show_machines),
                               ("Ctrl+4", self.show_fixture), ("Ctrl+O", self._open),
                               ("Ctrl+Shift+O", self.files.open_dialog), ("Ctrl+S", self.files.save_dialog)):
            shortcut = QShortcut(G.QKeySequence(keys), window)
            shortcut.activated.connect(callback)
            self.shortcuts.append(shortcut)
        self._sync()

    def _open(self):
        self.cancel_depth_range(restore_focus=False)
        if self.job is not None or self.files.drafts.pending:
            return
        if self.pages.currentWidget() in (self.player, self.passes) and self._current(self.study):
            self.player.pause()
            if self.editor.pick_file(self) is False:
                self.files._notice(self.editor.status.text(), selection=True)
            return
        self.show_editor()
        self.editor.open_button.click()

    def _retire_scope(self, *_):
        self.scope_token = object()
        if self._scope_dialog is not None:
            self._scope_dialog.reject()

    def show_scope(self):
        if (self._scope_dialog is not None or not self.scope_button.isVisible()
                or not self.scope_button.isEnabled() or self.pages.currentWidget() is not self.entry):
            return
        token = self.scope_token
        focus = W.QApplication.focusWidget()
        dialog = self._scope_dialog = ProfileScope(self.window, self.profile.currentData())
        try:
            dialog.exec()
        finally:
            self._scope_dialog = None
            dialog.deleteLater()
        if (token is self.scope_token and self.scope_button.isVisible() and self.scope_button.isEnabled()
                and not self.window.isMinimized() and W.QApplication.activeWindow() in (None, self.window)
                and W.QApplication.activeModalWidget() in (None, self.window)):
            if not (focus and self.entry.isAncestorOf(focus) and focus.isVisible() and focus.isEnabled()):
                focus = self.scope_button
            focus.setFocus(Qt.OtherFocusReason)

    def _opened(self):
        self._retire_scope()
        self.invalidate()
        self._had_review = False
        self.embedded = None
        self.files.drafts.reset()
        digest = self.editor.session.original.digest
        if digest != self._layer_source:
            self._layer_source = digest
            self.player.view.reset_layers()
        if self.editor.source_path is not None:
            self.pitch.setCurrentIndex(1)
            self.profile.setCurrentIndex(self.profile.findData(suggested(digest)))
        self._sync()

    def _current(self, study):
        session = self.editor.session
        return (study is not None and session.working is not None and not self.editor._pending()
                and (not study.removal or study.pitch == self.pitch.currentData())
                and study.current(session.original.digest, session.working.digest,
                                  session.revision, self.profile.currentData()))

    def _pitch_changed(self):
        if (self.study and self.editor.session.original.digest in mill_material.SOURCES
                and self.profile.currentData()==suggested(self.editor.session.original.digest)
                and not self.study.removal):
            self.invalidate()
        self._sync()

    def _sync(self):
        session = self.editor.session
        # Retire a pending assessment on the first input change. A queued
        # reply must stay obsolete even when the same profile is reselected.
        if self._requested is not None and not self._requested[0]():
            self._retire_job()
        if self.study and not self._current(self.study):
            self.invalidate()
        if self._range_request is not None and self._range_scope() is not self._range_request.context:
            self._drop_range_job()
        if self.files.drafts.pending:
            if self.previewing_stock:
                self._stock_request[0].set()
                self.job = self._stock_request = None
            # A queued draft save temporarily locks the study, even on success.
            # Keep the last valid grid. Edits invalidate the study above.
            self.player.set_stock_status(False)
        busy = self.job is not None
        locked = busy or self.files.drafts.pending
        self.editor.setEnabled(not locked)
        retaining = self.files.keeping_page
        self.pages.setEnabled(not retaining)
        self.program.setEnabled(not retaining)
        self.files.button.setVisible(not retaining)
        self.files.button.setEnabled(not busy)
        self.files.cancel_open.setEnabled(retaining)
        self.files.cancel_open.setVisible(retaining)
        self.examples.button.setEnabled(not locked)
        if hasattr(self.window, "code_button"):
            self.window.code_button.setEnabled(not locked)
            self.window.review_access.check()
        self.machine_button.setEnabled(not busy)
        self.fixture_button.setEnabled(not busy)
        loaded = session.working is not None
        ready = loaded and not self.editor._pending()
        mode = self.profile.currentData()
        self.pitch.setVisible(bool(loaded and session.original.digest in mill_material.SOURCES
                                   and mode == suggested(session.original.digest)))
        self.pitch.setEnabled(not locked)
        assumptions = MODES[mode][3]
        self.profile.setToolTip(assumptions)
        recheck_program = self._nominal_retry()
        self.note.setText(assumptions + ("\nStock unavailable. " + self.record_issue if recheck_program else ""))
        self.run_button.setText("Recheck files" if recheck_program else "Review path")
        run_tip = self.player.retry.toolTip() if recheck_program else "Assess the working copy offline"
        self.run_button.setAccessibleName("Recheck files" if recheck_program else run_tip)
        self.run_button.setToolTip(run_tip)
        self.profile.setEnabled(not locked)
        if self.scope_button.isEnabledTo(self.entry) != (not locked) or self.scope_button.isHidden() == loaded:
            self._retire_scope()
        self.scope_button.setVisible(loaded)
        self.scope_button.setEnabled(not locked)
        self.run_button.setEnabled(ready and not busy)
        self.player.retry.setEnabled(ready and not locked and not self.embedded)
        self.player.compare_passes.setEnabled(ready and not locked)
        self.review.setEnabled(ready and not busy)
        self.stop.setVisible(busy)
        self.review.setChecked(self.pages.currentWidget() in (self.player,self.passes))
        self.program.setChecked(self.pages.currentWidget() is self.entry)
        self.machine_button.setChecked(self.pages.currentWidget() in (self.machines,self.rigs))
        self.fixture_button.setChecked(self.pages.currentWidget() is self.holding)
        invalidated = self._had_review and self.study is None and not busy
        if busy:
            status = "Sampling stock…" if self.previewing_stock else "Assessing…"
        elif loaded and not ready:
            status = "Review invalidated · Apply or revert" if invalidated else "Apply or revert typing"
        elif self.study:
            self._had_review = True
            report = self.study.working.review
            n = len(report.events)
            count = ("No assessed events" if not n else f"{n:,} event" + ("s" if n!=1 else ""))
            if report.blocker:
                status = f"Stopped at L{report.blocker.line:,} · {count}"
            else:
                status = count if report.state.ended else f"{count} · No end marker"
        elif invalidated:
            status = "Review invalidated"
        else:
            status = "Simulation unassessed"
        help_text = status
        if invalidated:
            help_text += ". The program or review assumptions changed. Choose Review path again."
        self.editor.simulation.setText(status)
        self.editor.simulation.setToolTip(help_text)
        self.editor.simulation.setAccessibleDescription(help_text)
        if loaded:
            name = self.editor.filename.text()
            original = session.original.digest
            tag = paired(original)
            project = mill_material.SOURCES.get(original)
            if original == mill_material.VCARVE and mode != "nominal_xyz":
                project = None
            hint = project.name if project else tag.name if tag else CAMOTICS.get(original, name)
            text = f"{hint}    /    Rev {session.revision}"
            self.title.setText(text)
            self.title.setToolTip(name + "    ·    " + original)
            if not busy:
                self.files.drafts.changed()
        if self.pages.currentWidget() in (self.machines,self.rigs,self.holding):
            self.title.setText("Independent study")
            self.title.setToolTip("These references are independent of the program.")
        elif not loaded:
            self.title.setText("Offline review")
            self.title.setToolTip("")
        self._sync_stock_controls()
        self._sync_range()

    def invalidate(self):
        self._drop_range_job()
        self._range_context = self._range_command = self._range_command_state = None
        self._refinement_command = self._refinement_command_state = None
        if self.previewing_stock:
            self._stock_request[0].set()
            self.job = self._stock_request = None
        self._stock_assessment = (None, "", False)
        self.study = self.record = None
        self.record_issue = ""
        self.player.release()
        self.passes.release()
        self.pages.setCurrentWidget(self.entry)

    def _retire_job(self):
        self.files.replay_token = None
        self.files.after_run = None
        self._requested = None
        self.job.set()
        self.job = None

    def cancel(self):
        if self.cancel_depth_range(restore_focus=False):
            return
        if self.cancel_stock_preview(restore_focus=False):
            return
        if self.job is not None:
            reopening = self.files.keeping_page
            self._retire_job()
            tapered_refine = self.player.refining and self.study and self.study.mode == "nominal_xyz"
            self.player.set_refining(False)
            self.editor.setEnabled(True)
            if reopening:
                self.files._notice("Open cancelled. Previous review retained.", selection=True)
            elif tapered_refine:
                self.files._notice("Refinement cancelled. Previous grid retained.", selection=True)
            else:
                self.editor.status.setText("Review cancelled. The editor is unchanged.")
            self._sync()

    @property
    def previewing_stock(self):
        return self._stock_request is not None

    def _stock_scope(self):
        p = self.player
        return (self.pages.currentWidget() is p and p.mode.currentData() == "working"
                and not self.files.drafts.pending and self.study is p.study and self._current(self.study)
                and p.session is self.editor.session)

    def _stock_reason(self):
        if self._stock_assessment[0] is not self.study:
            working = self.study.working
            arcs = any(e.kind == "arc" for e in working.review.events)
            issue = mill_local_stock.reason(self.study, interpolate_xy=arcs)
            self._stock_assessment = self.study, issue, arcs
        return self._stock_assessment[1]

    def _sync_stock_controls(self):
        visible = self._stock_scope() and not self._stock_reason()
        self.player.local_stock.setVisible(visible)
        self.player.local_stock.setEnabled(visible and self.job is None)
        self._sync_rapid()
        self._sync_metrics()

    def _stock_mode_changed(self):
        if self.player.mode.currentData() != "working":
            if not self.cancel_stock_preview(restore_focus=False):
                self.player.set_stock_status(False)
        self._sync_stock_controls()

    def _stock_page_changed(self):
        if self.pages.currentWidget() is not self.player:
            self.cancel_stock_preview(restore_focus=False)
            self.player.leave_depth_range()
        self._range_view_changed()
        self._sync_stock_controls()

    def _range_scope(self):
        p, study, session = self.player, self.study, self.editor.session
        eligible = (p.mode.currentData() == "working" and p.display.currentData() == "depth"
                    and study is not None
                    and self.pages.currentWidget() is p and p.isVisible() and not self.files.drafts.pending
                    and study is p.study and p.session is session and p.run is study.working
                    and not p.local_visible and p.paired_surface is not None
                    and p.view.surface is p.paired_surface and p.paired_surface.result is study.removal
                    and p.events is study.working.review.events and p.lines.records.snapshot is session.working
                    and self._current(study))
        ctx = self._range_context
        if not eligible:
            self._range_context = None
        elif (ctx is None or ctx.study is not study or ctx.session is not session
              or ctx.original is not session.original or ctx.working is not session.working
              or ctx.revision != session.revision):
            self._range_context = (_RangeContext(study, session, session.original, session.working, session.revision)
                                   if relief_bounds_available(study) else None)
        return self._range_context

    def _sync_range(self):
        p = self.player
        visible = self._range_scope() is not None
        p.depth_range.setVisible(visible)
        p.depth_range.setEnabled(visible and self.job is None)
        p.depth_range.setChecked(visible and p.range_active)
        if not visible and p.range_message.text():
            p.set_range_status()
        p._sync_material_strip()
        self._refresh_material_bindings()

    def _range_view_changed(self):
        if self._range_request is not None and self._range_scope() is not self._range_request.context:
            self._drop_range_job()
            self._sync()
        else:
            self._sync_range()

    def _refresh_material_bindings(self):
        self.range_binding()
        self.refinement_binding()

    def refinement_binding(self):
        """Bind the actual refinement action to its current grid and selection."""
        p, study, session = self.player, self.study, self.editor.session
        usable = (self.pages.currentWidget() is p and p.finer.isVisible() and p.finer.isEnabled()
                  and not self.files.drafts.pending and (self.job is None or p.refining)
                  and p.study is study and p.session is session and self._current(study))
        if not usable:
            self._refinement_command = self._refinement_command_state = None
            return None
        owners = session, session.original, session.working, study, p.view.surface, self.job
        selection = (session.revision, p.index, p.line, p.mode.currentData(),
                     p.display.currentData(), p.range_active, p.refining)
        previous = self._refinement_command_state
        if (previous is None or selection != previous[1]
                or any(current is not before for current, before in zip(owners, previous[0]))):
            self._refinement_command_state = owners, selection
            self._refinement_command = object()
        return self._refinement_command

    def range_binding(self):
        """Bind an enabled command to the current view, worker and selection."""
        p = self.player
        ctx = self._range_scope()
        pending = self._range_request
        cancellable = (pending is not None and pending.context is ctx and pending.token is self.job
                       and pending.previous is None and p.cancel_range.isVisible())
        usable = ctx is not None and (self.job is None or cancellable)
        state = (ctx, self.job, p.range_active, p.index, p.line) if usable else None
        if state != self._range_command_state:
            self._range_command_state = state
            self._range_command = object() if usable else None
        return self._range_command

    def _range_focus(self, target):
        if (self._range_scope() is not None and target.isVisible() and target.isEnabled()
                and W.QApplication.activeWindow() in (None, self.window)
                and W.QApplication.activeModalWidget() in (None, self.window)):
            target.setFocus(Qt.OtherFocusReason)

    def toggle_depth_range(self, binding=None):
        p = self.player
        ctx = self._range_scope()
        if (ctx is None or self.job is not None or not p.depth_range.isEnabled()
                or binding is not None and binding is not self.range_binding()
                or W.QApplication.activeModalWidget() not in (None, self.window)):
            self._sync_range()
            return False
        p.pause()
        p.set_range_status()
        if p.range_active:
            p.leave_depth_range()
        elif _matching_range(p.range_result, ctx.study):
            try:
                p.adopt_depth_range(p.range_result)
            except (MemoryError, ValueError):
                p.set_range_status(text="Range unavailable. Previous view retained.")
                self._sync_range()
                return False
        else:
            self._start_range(ctx)
        self._range_focus(p.view)
        return True

    def _start_range(self, context, *, previous=None):
        p = self.player
        p.pause()
        token = self.job = Event()
        self._range_request = _RangeJob(token, context, previous)
        refining = previous is not None
        p.set_range_status("refine" if refining else "calculate",
                           "Refining depth range…" if refining else "Calculating depth range…")
        if refining:
            p.set_refining(True)
        self._sync()
        deliver = self.range_finished
        study, source = context.study, context.original.data

        def work():
            payload, issue = None, ""
            try:
                accepted = refine(study, source, cancelled=token.is_set) if refining else study
                result = build_relief_bounds(accepted, source, cancelled=token.is_set)
                payload = accepted, result
            except ValueError as exc:
                issue = str(exc)
            except Exception:
                issue = "The depth range could not be calculated."
            if not token.is_set():
                try:
                    deliver.emit(token, payload, issue)
                except RuntimeError:
                    pass  # The owner was destroyed before the queued reply.

        try:
            Thread(target=work, name="Calculate Mill depth range", daemon=True).start()
        except RuntimeError:
            self._range_received(token, None, "The depth range worker could not start.")

    def _drop_range_job(self):
        pending, self._range_request = self._range_request, None
        if pending is not None:
            pending.token.set()
            if pending.token is self.job:
                self.job = None
            self.player.set_range_status()
            if pending.previous is not None:
                self.player.set_refining(False)
        return pending

    def cancel_depth_range(self, *, restore_focus=True):
        pending = self._range_request
        if pending is None:
            return False
        p = self.player
        current = self._range_scope() is pending.context
        self._drop_range_job()
        if current and restore_focus:
            p.set_range_status(text="Refinement cancelled. Previous depth range retained."
                               if pending.previous is not None else "Depth range cancelled.")
        self._sync()
        if current and restore_focus:
            self._range_focus(p.finer if pending.previous is not None else p.depth_range)
        return True

    def _range_received(self, token, payload, issue):
        pending = self._range_request
        if pending is None or token is not pending.token or token is not self.job or token.is_set():
            return
        p, ctx = self.player, pending.context
        refining = pending.previous is not None
        current = self._range_scope() is ctx and (
            p.range_active and p.range_result is pending.previous if refining else not p.range_active)
        restore_focus = p.cancel_range.hasFocus()
        self._drop_range_job()
        if current:
            study, result = payload if type(payload) is tuple and len(payload) == 2 else (None, None)
            old = ctx.study
            same = study is old
            if refining:
                same = (relief_bounds_available(study) and study.original is old.original
                        and study.working is old.working and study.material is old.material
                        and study.pitch == old.pitch // 2)
            if issue or not same or not _matching_range(result, study):
                issue = issue or "The accepted review or depth grid changed."
            else:
                try:
                    if refining:
                        p.adopt_grid(study, depth_range=result)
                        with C.QSignalBlocker(self.pitch):
                            self.pitch.setCurrentIndex(self.pitch.findData(study.pitch))
                        self.study = study
                    else:
                        p.adopt_depth_range(result)
                except (MemoryError, ValueError):
                    issue = "The depth range could not be displayed."
            if issue:
                p.set_range_status(text=issue + " Previous view retained.")
        self._sync()
        if restore_focus and current:
            self._range_focus(p.view if p.range_active else p.depth_range)

    def _stock_focus(self, target, *, after_dialog=False):
        active = W.QApplication.activeWindow()
        if (self._stock_scope() and self.window.isVisible() and target.isVisible() and target.isEnabled()
                and (active is self.window or after_dialog and active is None)
                and W.QApplication.applicationState() == Qt.ApplicationActive
                and W.QApplication.activeModalWidget() in (None, self.window)):
            target.setFocus()

    def _rapid_control(self):
        return self.player.sync_rapid(scoped=self._stock_scope,
                                      busy=self.job is not None,
                                      comparing=self._rapid_request is not None)

    def _sync_rapid(self):
        current = self._rapid_control()
        if self.rapid_dialog is not None and current is not self._rapid_request:
            self._dismiss_rapid()

    def _dismiss_rapid(self):
        dialog, self.rapid_dialog = self.rapid_dialog, None
        if dialog is not None:
            dialog.invalidate()

    def _rapid_current(self, dialog):
        return (self.rapid_dialog is dialog and self._rapid_request is not None
                and self.window.isVisible() and self._rapid_control() is self._rapid_request)

    def _rapid_closed(self, _result):
        if self.rapid_dialog is self.sender():
            self.rapid_dialog = None

    def compare_rapid(self):
        """Capture the paused surface and inspect it in an owned modal."""
        if (self._rapid_request is not None
                or W.QApplication.activeModalWidget() not in (None, self.window)):
            return
        p, current = self.player, self._rapid_control()
        if (current is None or p.rapid_token is None
                or not self.window.isVisible() or not p.compare_rapid.isVisible()
                or not p.compare_rapid.isEnabled()):
            return
        session, study, preview, index = self.editor.session, self.study, p.local_preview, p.index
        snapshot, issue = None, ""
        try:
            snapshot = rapid.capture(study, preview, p.view.surface.cursor, index,
                                     source=session.original.data, working=session.working.data)
        except ValueError as exc:
            issue = str(exc)
        except MemoryError:
            issue = "The temporary sample heights could not be captured."
        if self._rapid_control() is not current:
            return
        name = self.editor.filename.text()
        example = CAMOTICS.get(session.original.digest)
        if example and example != name:
            name = f"{example}  ·  {name}"
        dialog = RapidDialog(self.window, study, preview, index, name,
                             snapshot=snapshot, issue=issue, current=self._rapid_current)
        self.rapid_dialog, self._rapid_request = dialog, current
        dialog.finished.connect(self._rapid_closed)
        self._rapid_control()
        try:
            dialog.exec()
        finally:
            self.rapid_dialog = self._rapid_request = None
            dialog.discard()
            latest = self._rapid_control()
            invalidated = dialog.invalidated
            dialog.deleteLater()
        if not invalidated:
            self._stock_focus(p.compare_rapid if latest is current else p.view, after_dialog=True)

    def _metrics_scope(self):
        p, study, session = self.player, self.study, self.editor.session
        page = p.mode.currentData()
        if (self.pages.currentWidget() is not p or not p.isVisible() or not self.window.isVisible()
                or study is None or p.study is not study or p.session is not session
                or page not in ("original", "working") or p.ref_mode
                or session.original is None or session.working is None
                or self.editor._pending() or study.mode != self.profile.currentData()
                or study.removal and study.pitch != self.pitch.currentData()):
            return None
        path = study.original if page == "original" else study.working
        snapshot = session.original if page == "original" else session.working
        review = path.review
        unit, display = p.unit.currentData(), p.display.currentData()
        if (p.run is not path or p.events is not review.events or p.lines.records.snapshot is not snapshot
                or study.original.review.sha256 != session.original.digest
                or study.working.review.sha256 != session.working.digest
                or review.revision != session.revision
                or unit not in ("mm", "in") or display not in ("path", "stock", "depth", "coverage")
                or type(p.index) is not int or not -1 <= p.index < len(review.events)
                or type(p.line) is not int or not 1 <= p.line <= len(snapshot.lines)):
            return None
        return ((self.window, p, study, session, path, review, snapshot),
                (page, session.original.digest, session.working.digest, review.sha256, review.revision,
                 study.mode, p.index, p.line, unit, display, self.editor.filename.text()))

    def _sync_metrics(self):
        p = self.player
        binding = self._metrics_scope()
        available = (binding is not None and self.job is None and not self.files.drafts.pending
                     and not p.refining and not p.previewing_stock and not p.timer.isActive())
        previous = self._metrics_binding
        if not available:
            self._metrics_binding = p.metrics_token = None
        elif (previous is None or binding[1] != previous[1]
              or any(current is not prior for current, prior in zip(binding[0], previous[0]))):
            self._metrics_binding = binding
            p.metrics_token = object()
        p.path_metrics.setVisible(binding is not None)
        p.path_metrics.setEnabled(available)
        dialog = self._metrics_dialog
        if dialog is not None and dialog.token is not p.metrics_token:
            self._metrics_dialog = None
            dialog.invalidate()
        return p.metrics_token

    def _metrics_current(self, dialog):
        return (self._metrics_dialog is dialog and dialog.isVisible()
                and W.QApplication.activeModalWidget() is dialog
                and self._sync_metrics() is dialog.token and self._current(self.study)
                and self.player.path_metrics.isVisible())

    def _metrics_closed(self, _result):
        dialog = self.sender()
        if self._metrics_dialog is dialog:
            self._metrics_dialog = None
            token = dialog.token
            C.QTimer.singleShot(0, self, lambda: self._restore_metrics_focus(token))

    def _restore_metrics_focus(self, token):
        button = self.player.path_metrics
        if (self._metrics_dialog is None and self._sync_metrics() is token
                and self.window.isEnabled() and not self.window.isMinimized()
                and button.isVisible() and button.isEnabled()
                and W.QApplication.applicationState() == Qt.ApplicationActive
                and W.QApplication.activeWindow() in (None, self.window)
                and W.QApplication.activeModalWidget() in (None, self.window)
                and W.QApplication.activePopupWidget() is None):
            button.setFocus(Qt.OtherFocusReason)

    def path_metrics(self):
        p, owner = self.player, self.window
        if (self._metrics_dialog is not None or not p.path_metrics.isVisible()
                or not p.path_metrics.isEnabled() or not owner.isEnabled() or owner.isMinimized()
                or W.QApplication.activeModalWidget() not in (None, owner)
                or W.QApplication.activeWindow() not in (None, owner)):
            return
        token = self._sync_metrics()
        if token is None or not self._current(self.study):
            return
        document = self.editor.filename.text()
        revision = p.run.review.revision
        context = (f"{p.mode.currentText()}  ·  Rev {revision}  ·  {MODES[self.study.mode][0]}"
                   f"  ·  {p.unit.currentData()}")
        dialog = MetricsDialog(owner, token, p.run.review, p.index, p.line, p.unit.currentData(),
                               document, context, current=self._metrics_current)
        self._metrics_dialog = dialog
        dialog.finished.connect(self._metrics_closed)
        dialog.open()
        dialog.start(self._metrics_workers)

    def hideEvent(self, event):
        self.cancel_depth_range(restore_focus=False)
        self._range_context = self._range_command = self._range_command_state = None
        self._refinement_command = self._refinement_command_state = None
        self.player.leave_depth_range()
        self._dismiss_rapid()
        self._sync_metrics()
        super().hideEvent(event)

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_range()

    def set_stock(self):
        if self.job is not None or not self._stock_scope() or self._stock_reason():
            return
        p = self.player
        p.pause()
        study, session = self.study, self.editor.session
        current = p.local_preview.setup if p.local_preview else None
        arcs = self._stock_assessment[2]
        dialog = StockDialog(self.window, current, arcs=arcs,
                             varying=arcs and _unequal_radii(study.working))
        try:
            if (dialog.exec() and self.study is study and self.editor.session is session
                    and self._stock_scope() and self.job is None):
                if dialog.clear_requested:
                    p.clear_local_preview()
                    p.set_stock_status(False)
                elif self.preview_stock(dialog.setup):
                    return
        finally:
            dialog.deleteLater()
        self._stock_focus(p.local_stock, after_dialog=True)

    def preview_stock(self, setup):
        """Start the same cancellable job used by Preview stock in the setup dialog."""
        if (self.job is not None or type(setup) is not mill_local_stock.Setup
                or not self._stock_scope() or self._stock_reason()
                or setup.interpolate_xy is not self._stock_assessment[2]):
            return False
        p = self.player
        p.pause()
        study, session = self.study, self.editor.session
        source, working = session.original.data, session.working.data
        token = self.job = Event()
        self._stock_request = token, session, study, setup
        p.set_stock_status(True, "Sampling temporary stock…")
        self._sync()
        self._stock_focus(p.cancel_preview, after_dialog=True)
        deliver = self.stock_finished

        def work():
            result, issue = None, ""
            try:
                result = mill_local_stock.solve(study, source, working, setup, cancelled=token.is_set)
            except ValueError as exc:
                issue = str(exc)
            except Exception:
                issue = "The temporary stock could not be sampled."
            if not token.is_set():
                try:
                    deliver.emit(token, result, issue)
                except RuntimeError:
                    pass  # The owner was destroyed before the queued reply.

        try:
            Thread(target=work, name="Sample temporary Mill stock", daemon=True).start()
        except RuntimeError:
            self._stock_received(token, None, "The stock preview worker could not start.")
            return False
        return True

    def cancel_stock_preview(self, *, restore_focus=True):
        if not self.previewing_stock:
            return False
        p = self.player
        token, _, _, _ = self._stock_request
        token.set()
        self.job = self._stock_request = None
        p.set_stock_status(False, "Preview cancelled. Previous view retained." if self._stock_scope() else "")
        self._sync()
        if restore_focus:
            self._stock_focus(p.local_stock)
        return True

    def _stock_received(self, token, result, issue):
        if not self.previewing_stock or self.job is not token or token.is_set():
            return
        pending, session, study, setup = self._stock_request
        if pending is not token:
            return
        p = self.player
        restore_focus = p.cancel_preview.hasFocus()
        self.job = self._stock_request = None
        if self._stock_scope() and self.study is study and self.editor.session is session:
            if (type(result) is mill_local_stock.Preview
                    and result.current(study, session.original.data, session.working.data, setup)):
                try:
                    p.adopt_local_preview(result)
                except (MemoryError, ValueError):
                    issue = "The sampled stock could not be displayed."
            else:
                issue = issue or "The working review changed during the preview."
            if issue:
                issue += " Previous view retained."
        p.set_stock_status(False, issue if self._stock_scope() else "")
        self._sync()
        if restore_focus:
            self._stock_focus(p.view)

    def _editor_selection(self,number):
        """A deliberate source selection also sets the next review and save cursor."""
        p = self.player
        if (self.pages.currentWidget() is not self.entry or p.session is not self.editor.session
                or not self._current(self.study) or self.study is not p.study):
            return
        if p.ref_mode:
            p.mode.setCurrentIndex(p.mode.findData("working"))
        if p.line!=number:
            p._line(number-1)

    def show_working_blocker(self, number):
        """Align the working editor, playback and future save even on a repeated selection."""
        p = self.player
        if (not self._current(self.study) or p.study is not self.study
                or p.session is not self.editor.session):
            return
        block = self.study.working.review.blocker
        if block is None or block.line != number:
            return
        p.mode.setCurrentIndex(p.mode.findData("working"))
        p.blocker()
        self.show_editor(number)

    def show_editor(self, line=None):
        if self.files.keeping_page:
            return
        if self.player.refining:
            self.cancel()
        self.player.pause()
        focus_line = type(line) is int
        if (not focus_line and self._current(self.study) and self.player.study is self.study
                and self.player.session is self.editor.session and not self.player.ref_mode):
            line = self.player.line
        self.pages.setCurrentWidget(self.entry)
        if type(line) is int and line >= 1 and not self.editor._pending() and self.editor.session.working:
            self.editor._choose_line(line)
            if focus_line:
                self.editor.editor.setFocus()
        self._sync()

    def show_machines(self):
        if self.job is not None:
            return
        self.player.pause()
        self.pages.setCurrentWidget(self.machines)
        if not self.machines.rows and self.examples.root:
            self.machines.load_folder(self.examples.root/"machines")
        self.machines.search.setFocus()
        self._sync()

    def show_models(self, key=None):
        if self.job is not None:
            return False
        self.player.pause()
        self.pages.setCurrentWidget(self.rigs)
        if not self.rigs.model or key and key!=self.rigs.model.key:
            self.rigs.open(self.rigs.root or self.examples.root, key or "vmc")
        self._sync()
        return bool(self.rigs.model and (not key or self.rigs.model.key==key))

    def show_fixture(self):
        if self.job is not None:
            return
        self.player.pause()
        self.pages.setCurrentWidget(self.holding)
        if self.holding.state is None and self.holding.job is None:
            self.holding.load_example(self.examples.root)
        (self.holding.view if self.holding.state else self.holding.load).setFocus()
        self._sync()

    def refine_grid(self):
        player = self.player
        if player.refining:
            if not self.cancel_depth_range():
                self.cancel()
            return
        old = self.study
        if (self.job or self.files.drafts.pending or not self._current(old) or old is not player.study
                or not old.removal or old.pitch<=125 or not player.view.surface
                or not player._can_sample() or player.local_visible or player.display.currentData()=="path"):
            return
        if player.range_active:
            context = self._range_scope()
            if (context is not None and player.range_can_refine
                    and _matching_range(player.range_result, old)):
                self._start_range(context, previous=player.range_result)
            return
        player.pause()
        raw = self.editor.session.original.data
        token = self.job = Event()
        player.set_refining(True)
        self._sync()
        deliver = self.refined

        def work():
            result = None
            issue = ""
            try:
                result = refine(old,raw,cancelled=token.is_set)
            except ValueError as exc:
                issue = str(exc)
            except Exception:
                issue = "The finer grid could not be assessed."
            if not token.is_set():
                try:
                    deliver.emit(token,old,result,issue)
                except RuntimeError:
                    pass

        try:
            Thread(target=work, name="Refine stock sampling", daemon=True).start()
        except RuntimeError:
            self._refined(token, old, None, "The refinement worker could not start.")

    def _refined(self,token,old,result,issue):
        if token is not self.job or token.is_set():
            return
        self.job = None
        self.player.set_refining(False)
        if self.study is old and self.player.study is old and self._current(old):
            accepted = (result is not None and result.original is old.original and result.working is old.working
                        and result.mode == old.mode and result.material == old.material and result.removal
                        and result.pitch == old.pitch // 2)
            if accepted:
                try:
                    self.player.adopt_grid(result)
                except MemoryError:
                    accepted = False
                    issue = "The finer grid could not be displayed."
                else:
                    with C.QSignalBlocker(self.pitch):
                        self.pitch.setCurrentIndex(self.pitch.findData(result.pitch))
                    self.study = result
            if not accepted:
                self.files._notice((issue or "The grid changed.")+" Previous result retained.")
        self._sync()

    def _nominal_retry(self):
        return bool(self.embedded is None and self.editor.source_path is not None
                    and self._current(self.study) and self.record_issue
                    and self.study.mode == "nominal_xyz" and not self.study.removal
                    and self.study.original.review.sha256 == mill_material.VCARVE)

    def _review_program(self):
        if self._nominal_retry():
            self.retry_files()
        else:
            self.request()

    def retry_files(self):
        if (self.embedded is not None or self.job or self.files.drafts.pending
                or not self._current(self.study) or not (self.player.retry.isVisible()
                    or self.pages.currentWidget() is self.entry and self._nominal_retry())):
            return
        p=self.player
        p.pause()
        self.request(page=p.mode.currentData(),selection=(p.index,p.line),recheck=True)

    def request(self, *, page="working", selection=None, preview=None,recheck=False):
        if self.job is not None or self.editor._pending() or not self.editor.session.working:
            self._sync()
            return
        if self._current(self.study) and not recheck:
            self._present()
            return
        session = self.editor.session
        mode = self.profile.currentData()
        source, working = session.original, session.working
        revision = session.revision
        path = self.editor.source_path
        embedded = self.embedded
        pitch = self.pitch.currentData()
        token = self.job = Event()

        def current_inputs():
            return (not self.editor._pending() and self.editor.session is session and session.original is source
                    and session.working is working and session.revision == revision
                    and self.editor.source_path == path and self.embedded is embedded
                    and self.profile.currentData() == mode and self.pitch.currentData() == pitch)

        self._requested = current_inputs, page, selection, preview, recheck
        self.editor.setEnabled(False)
        self.editor.status.clear()
        self._sync()
        deliver = self.finished

        def work():
            raw = result = material = None
            issue = ""
            taper = (source.digest == mill_material.VCARVE and mode == "nominal_xyz"
                     and embedded is None and path is not None)
            pair_identity = companion = None

            def require_pair():
                try:
                    if (pair_identity is not None
                            and mill_material._pair_identity(path, companion) == pair_identity
                            and mill_material.document(path, source.digest) == material
                            and mill_material._pair_identity(path, companion) == pair_identity):
                        return
                except (OSError, ValueError):
                    pass
                raise ValueError("The original or published project changed during assessment. Recheck files.")

            try:
                if paired(source.digest):
                    try:
                        raw = embedded.record if embedded else record_bytes(path, source.digest)
                        if raw is None:
                            issue = "No published record was embedded in this review."
                    except ValueError as exc:
                        issue = str(exc)
                if source.digest in mill_material.SOURCES and mode == suggested(source.digest):
                    if taper:
                        companion = path.with_name(mill_material.SOURCES[source.digest].companion)
                        try:
                            pair_identity = mill_material._pair_identity(path, companion)
                        except (OSError, ValueError):
                            pass  # The bounded document read supplies the paired admission reason.
                    try:
                        material = embedded.material if embedded else mill_material.document(path, source.digest)
                        if material is None:
                            issue = "No project stock was embedded in this review."
                    except ValueError as exc:
                        issue = str(exc)
                try:
                    candidate = build(source.data, working.data, revision, mode, material=material,
                                      pitch=pitch if material else 250, record=raw, cancelled=token.is_set)
                except PairedStockRefused as exc:
                    if not taper or material is None or token.is_set():
                        raise
                    require_pair()
                    issue = "Paired tapered stock refused. " + str(exc)
                    candidate = build(source.data, working.data, revision, mode, cancelled=token.is_set)
                if token.is_set():
                    return
                if taper:
                    if material is not None:
                        require_pair()
                    else:
                        try:
                            matches = sha256(read_bounded(path, MAX_BYTES)).hexdigest() == source.digest
                        except (OSError, ValueError):
                            matches = False
                        if not matches:
                            raise ValueError("The original changed during assessment. Open it again.")
                result = candidate
            except ValueError as exc:
                issue = str(exc)
            except Exception:
                issue = "The offline review could not be completed."
            if token.is_set():
                return
            try:
                deliver.emit(token, (result, raw), issue)
            except RuntimeError:
                pass  # The review window was destroyed while the queued reply arrived.

        try:
            Thread(target=work, name="Virtual Mill offline study", daemon=True).start()
        except RuntimeError:
            self._receive(token, (None, None), "The review worker could not start.")

    def _receive(self, token, payload, issue):
        if self.job is not token or token.is_set():
            return
        self.job = None
        self.editor.setEnabled(True)
        current_inputs, page, selection, preview, recheck = self._requested
        self._requested = None
        result, raw = payload
        inputs_match = current_inputs()
        if not inputs_match or not self._current(result):
            message = (issue if inputs_match and result is None else
                       "The revision changed. Review the current copy.")
            self.editor.status.setText(message)
            if self.pages.currentWidget() is self.player and self._current(self.study):
                message += " Previous path retained."
                self.player.reason.setText(message)
                self.player.reason.setToolTip(message)
                self.player.warning.show()
            self._sync()
            return
        p = self.player
        camera = None
        if recheck and result.mode == "nominal_xyz" and self._current(self.study) and p.study is self.study:
            page, selection = p.mode.currentData(), (p.index, p.line)
            camera = p.view.yaw, p.view.pitch, p.view.zoom, p.view.pan
        self.study, self.record, self.record_issue = result, raw, issue
        p.bind(result, self.editor.session, page, selection, record=raw)
        if camera is not None:
            p.view.yaw, p.view.pitch, p.view.zoom, p.view.pan = camera
            p._orientation()
            p.view.redraw()
        if preview and self.player.events:
            if preview in ("stock","coverage") and result.removal:
                offsets = result.removal.offsets
                at = next((i for i in range(len(offsets)-2,-1,-1) if offsets[i+1]>offsets[i]),0)
                self.player.seek(at)
                display = "coverage" if preview=="coverage" and result.coverage else "stock"
                self.player.display.setCurrentIndex(self.player.display.findData(display))
            elif preview=="passes":
                self.player.seek(2)
            elif not self.player.problem:
                self.player.seek(len(self.player.events)//2)
                bar=self.player.landmarks
                if preview=="record" and not bar.isHidden() and bar.isolate.isEnabled():
                    bar.isolate.click()
        self._present()
        if preview=="passes":
            self.show_passes()
        self.files.assessed(token)

    def show_passes(self):
        p=self.player
        if (self.job is not None or self.files.drafts.pending or self.pages.currentWidget() is not p
                or self.study is not p.study or not self._current(self.study)
                or not p.ref_mode or p.compare_passes.isHidden()
                or self.study.original is not self.study.working):
            return
        p.pause()
        try:
            self.passes.bind(self.study,self.editor.session.original.data,self.record,p.index)
        except ValueError as exc:
            self.passes.release()
            self.files._notice(str(exc))
            return
        self.pages.setCurrentWidget(self.passes)
        self._sync()
        self.passes.view.setFocus()

    def _present(self):
        self.pages.setCurrentWidget(self.player)
        self._sync()
        digest=self.editor.session.original.digest
        reason=self.record_issue
        can_retry=self.embedded is None
        if digest in mill_material.SOURCES and not self.study.removal:
            mode=suggested(digest)
            if self.profile.currentData()!=mode:
                can_retry=False
                if digest != mill_material.VCARVE:
                    reason=f"Stock unavailable in this profile. In Program choose {MODES[mode][0]}."
            elif self.embedded is not None:
                reason="This saved review has no embedded project stock. Only the path can be shown."
            else:
                reason="Stock unavailable. "+(reason or "Verify the source and project.")
        elif paired(digest) and self.embedded is not None and not self.study.reference:
            reason=reason or "This saved review has no embedded published record."
        self.player.warning.setVisible(bool(reason))
        self.player.reason.setText(reason)
        self.player.reason.setToolTip(reason)
        self.player.retry.setVisible(bool(reason) and can_retry)
        self.player.view.setFocus()

    def details(self):
        p = self.player
        p.pause()
        if not self._current(self.study):
            return
        study = self.study
        focus = W.QApplication.focusWidget()
        working = p.mode.currentData() == "working"
        stock_reason = self._stock_reason() if working else None
        local = p.local_preview if working else None
        token = p.change_token
        selection = p.index, p.line, p.mode.currentData(), p.unit.currentData()
        dialog = StudyDetails(self.window, study, self.record_issue, player=p, local=local,
                              stock_reason=stock_reason, document=self.editor.filename.text(),
                              dirty=self.editor.dirty())

        def retire_changed():
            if (self.study is not study or p.study is not study or not self._current(study)
                    or self.pages.currentWidget() is not p or p.change_token is not token
                    or (p.index, p.line, p.mode.currentData(), p.unit.currentData()) != selection):
                dialog.reject()

        watch = C.QTimer(dialog)
        watch.timeout.connect(retire_changed)
        watch.start(50)
        p.selected.connect(retire_changed)
        try:
            dialog.exec()
        finally:
            p.selected.disconnect(retire_changed)
            watch.stop()
            dialog.deleteLater()
        if (self.study is study and self.pages.currentWidget() is p and p.isVisible()
                and self.window.isVisible() and not self.window.isMinimized()
                and W.QApplication.activeWindow() in (None, self.window)
                and W.QApplication.activeModalWidget() in (None, self.window)):
            owner = focus if focus and p.isAncestorOf(focus) and focus.isVisible() and focus.isEnabled() else p.view
            owner.setFocus(Qt.OtherFocusReason)


class StudyDetails(WorkspaceDialog):
    def __init__(self, owner, study, record_issue, *, player, document, dirty, local=None, stock_reason=None):
        super().__init__(owner)
        self.setWindowTitle("Path evidence")
        self.resize(min(760, owner.width()-40), min(710, owner.height()-36))
        col = box(self, margins=(20, 16, 20, 14), spacing=9)
        top = box(horizontal=True)
        top.addWidget(label("Path evidence", "big"))
        top.addStretch()
        top.addWidget(action("Close", self.accept, "line"))
        col.addLayout(top)
        summary = overview(self, col, player, document, dirty, local)
        text = W.QPlainTextEdit()
        text.setReadOnly(True)
        text.setAccessibleName("Assumptions, coverage and exact digests")
        report = evidence(study, record_issue)
        if local:
            setup, result = local.setup, local.removal
            low, high = (", ".join(map(str, bound)) for bound in (setup.lo, setup.hi))
            if setup.interpolate_xy:
                basis = "Temporary · Interpolated XY"
                estimate = ("Sampled estimate for assessed straight feeds and interpolated XY arcs. "
                            "Radius varies linearly with turn angle between unequal endpoints. "
                            "This is Create Mill’s geometric interpretation. Actual motion remains unknown.")
            else:
                basis = "Temporary · Entered stock"
                estimate = "Sampled estimate for assessed linear feeds only."
            columns, rows = setup.grid
            arcs = sum(event.kind == "arc" for event in study.working.review.events)
            entered = [basis + " · Working path only", f"Program XYZ min ({low}) mm",
                       f"Program XYZ max ({high}) mm", f"Vertical flat cutter diameter {setup.diameter} mm",
                       f"Maximum sample spacing {setup.pitch / 1000:g} mm",
                       f"Actual XY spacing {result.pitch_x:.6g} × {result.pitch_y:.6g} mm",
                       f"Grid {columns:,} × {rows:,} centers   ·   Working arcs {arcs:,}",
                       estimate + " Narrow cuts can fall between centers.",
                       "Actual stock, mounting, tool reach, origin, work offsets, fixture, machine, envelope, "
                       "timing, collision and safety are unassessed."]
            report = "\n".join(entered) + "\n\n" + report
        elif stock_reason:
            report = "Temporary stock unavailable\n" + stock_reason + "\n\n" + report
        rules = "\n".join(f"{name}   {value}" for name, value in scope(study.mode, detailed=True))
        text.setPlainText(report + "\n\nSelection at opening\n" + summary + "\n\nProfile scope\n" + rules)
        col.addWidget(text, 1)


def evidence(study, issue=""):
    mode, profile, initial, assumptions = MODES[study.mode]
    lines = [mode, profile, assumptions, "Coordinates in mm. Feed in units per minute.",
             "Feed pace uses measured moves. No cycle time, work offset, collision check or machine registration.",
             "Derived source links require matching motion order and positions.", ""]
    if study.mode == "nominal_xyz":
        lines.extend(["Absolute XYZ in the XY plane. Units are declared in the source.",
                      "The opening rapid establishes only the first known endpoint. "
                      "Known positions are joined by straight segments.", ""])
    for title, result in (("Working", study.working), ("Original", study.original)):
        review, plot = result.review, result.plot
        lines.extend([title, f"Assessed through line {review.last_line:,}  ·  {len(review.events):,} events",
                      review.sha256])
        if review.blocker:
            lines.append(f"Stopped at line {review.blocker.line}. {review.blocker.reason}")
            lines.append("This line and all later statements remain unassessed.")
        elif not review.state.ended:
            lines.append("Source exhausted. No supported end marker was assessed.")
        if result.issue:
            lines.append(result.issue)
        if plot:
            lines.append(f"{plot.endpoint_count:,} endpoints. {plot.varying:,} curves have unequal radii.")
        lines.append("")
    diff = study.comparison
    if diff:
        lines.extend(["Original to working copy",
                      "Paired in program order, with a shared projection and independent source locations."])
        for name, first, count in (("State", diff.first_state, diff.paired_states),
                                   ("Motion", diff.first_motion, diff.paired_motions)):
            if not count:
                lines.append(f"No paired {name.lower()}s. Agreement is unknown.")
            elif first:
                lines.append(f"{name} {first.index} differs. Original L{first.left.line} → "
                             f"working L{first.right.line}  ·  {', '.join(first.fields)}")
            else:
                lines.append(f"{name} agrees in the paired range.")
        for name, coverage in (("Original", diff.left), ("Working", diff.right)):
            if coverage.unmatched_motions or coverage.unmatched_states:
                lines.append(f"{name} unpaired states {coverage.unmatched_states or '—'}, "
                             f"unpaired motions {coverage.unmatched_motions or '—'}. "
                             "Agreement outside the paired range is unknown.")
        lines.append("")
    if study.reference:
        trace, match = study.reference, study.alignment
        lines.extend(["Published LinuxCNC 2.9.10 record", trace.pair.path,
                      f"{match.agreed:,} / {match.total:,} motion endpoints agree with the original study.",
                      match.discrepancy or "All printed motion endpoints in this record agree.",
                      "Compared in order at half the last printed digit. No independent source labels.",
                      "No claim about effects, speeds or intermediate positions.",
                      trace.pair.record, ""])
    elif issue:
        lines.extend([issue, ""])
    if study.removal:
        sample = study.removal
        stock = sample.stock
        identity = stock.source.metadata
        if stock.shape == "conical":
            identity = "Project SHA-256  " + identity
        lines.extend(["Sampled stock · original only", stock.source.name, identity,
                      f"{sample.columns:,} × {sample.rows:,} cell centers, "
                      f"{sample.pitch_x:.6g} × {sample.pitch_y:.6g} mm.",
                      f"Project bounds in mm {stock.lo} to {stock.hi}."])
        if stock.shape == "conical":
            association = ("Working shares this surface while it is identical to Original."
                           if study.working is study.original else "The edited Working path has no paired surface.")
            lines.extend([f"Verified paired project {stock.source.companion}.", association,
                          f"Conical cutter · Ø{2*stock.radius:g} mm nominal envelope · {stock.length:g} mm modeled axial height.",
                          f"Maximum sample spacing {study.pitch / 1000:g} mm.",
                          "The sole metric cutter in the paired project is modeled upright, "
                          "tapering from the listed outer radius at the base to a pointed tip.",
                          "Feed-only sampled estimate. Each point uses the lowest cone surface "
                          "along the straight programmed feed within the cone footprint. "
                          "The stock top stays below the cone base along the modeled feeds.",
                          "Some rapid endpoints are below the blank top. Rapids contribute no sampled changes. "
                          "Actual rapid travel, controller motion, contact, holder and reach remain unassessed."])
        else:
            lines.extend([f"{stock.shape.capitalize()} cutter, Ø {2*stock.radius:g} mm, "
                          f"listed length {stock.length:g} mm.",
                          "Tool 1 marker present." if stock.tool_selected else "Sole project cutter assumed.",
                          "Vertical cutter, feed moves only. Column heights and volumes are estimates. "
                          "Rapid moves, the holder and cutting length are unassessed."])
        lines.extend(["XY selects the first lowering of a sampled column. Sections use the nearest "
                      "row or column. Shading is for display only.", ""])
        if study.coverage:
            lines.extend(["XY coverage bounds",
                          "The flat cutter covers one layer at a single feed depth. Each fully cut "
                          "cell fits inside at least one swept footprint. Uncertain cells include "
                          "tangencies and cells jointly covered by several passes. The volume "
                          "limits conservatively bracket this model only. Display limits round outward.", ""])
    else:
        lines.extend(["No paired project stock for the original program.", ""])
    lines.extend(["Display", "Curves retain their signed turns and center. Unequal radii use a visual "
                  "interpolation. Display sampling targets 0.02 mm. No approach is drawn from an unknown position.",
                  "", "Study identity", study.key])
    return "\n".join(lines)

"""Explicit local disclosure, immutable review files and proof without program text."""
from hashlib import sha256
import json
from pathlib import Path
from threading import Event, Thread

from qcam_core import mill_local_stock, mill_project, mill_receipt, mill_replay, setup_project
from . import picker
from .mill_drafts import Drafts
from .qt_compat import Qt, QtCore as C, QtWidgets as W, Signal
from .setup_widgets import action


def engine_digest():
    """Cover the complete set of runtime mill modules from this build's verified inventory."""
    root = Path(__file__).resolve().parents[1]
    try:
        files = json.loads((root / "resources.json").read_bytes())["files"]
        paths = sorted(k for k in files if k.startswith("qcam_core/mill_"))
        if ("qcam_core/mill_blocks.py" in paths and all(
                sha256((root/k).read_bytes()).hexdigest() == files[k] for k in paths)):
            return sha256(json.dumps([(k,files[k]) for k in paths], separators=(",",":")).encode()).hexdigest()
    except (OSError, KeyError, TypeError, ValueError):
        pass
    raise ValueError("Could not verify the packaged review engine.")


class MillFiles(C.QObject):
    finished = Signal(object, object, str)

    def __init__(self, workspace):
        super().__init__(workspace)
        self.mill = workspace
        self.after_run = None
        self.replay_token = None
        self.cancel_open = action("Cancel", self._cancel_open, "line", "Cancel opening the saved review")
        self.button = action("File", self.menu, "line", "Open, save or check an offline review")
        self.drafts = Drafts(self)
        self.finished.connect(self._receive)

    @property
    def keeping_page(self):
        return self.replay_token is not None and self.replay_token is self.mill.job

    def _cancel_open(self):
        if self.keeping_page:
            self.mill.cancel()

    def menu(self):
        m = self.mill
        m.player.pause()
        menu = W.QMenu(m)
        def add(text, callback, enabled=True):
            item = menu.addAction(text)
            item.setEnabled(enabled)
            item.triggered.connect(lambda _: callback())
        add("Open program…", m._open, not self.drafts.pending)
        add("Open review or project…", self.open_dialog, not self.drafts.pending)
        menu.addSeparator()
        add("Save review as…", self.save_dialog,
            m.editor.session.working is not None and not m.editor._pending() and not self.drafts.pending)
        add("Save project with stock…", self.save_stock_dialog, self.can_save_stock())
        current = m._current(m.study)
        add("Save receipt…", lambda: self.save_dialog(receipt=True), current)
        add("Verify receipt…", self.verify_dialog, current)
        self.drafts.commands(menu,add)
        menu.exec(self.button.mapToGlobal(self.button.rect().bottomLeft()))
        menu.deleteLater()

    def _path(self, path):
        path = Path(path)
        if not picker.outside_app(path) or self.mill.editor.in_drafts(path):
            raise ValueError("Choose a file outside the application and the drafts folder.")
        return path

    def _notice(self, text, *, selection=False):
        m = self.mill
        m.editor.status.setText(text)
        if m.player.isVisible():
            m.player.show_notice(text, selection=selection)
        elif m.passes.isVisible():
            m.passes.summary.setText(text)
            m.passes.summary.setToolTip(text)

    def open_dialog(self):
        m = self.mill
        if m.job is not None:
            return
        m.player.pause()
        if m.editor._refuse_replacement():
            m.show_editor()
            return
        path, _ = W.QFileDialog.getOpenFileName(m, "Open offline review or project", "",
                                              "Mill files (*.millreview *.millproject)")
        if path:
            self.open_path(path)

    def open_path(self, path):
        return self.reopen(path,None)

    def can_save_stock(self):
        m = self.mill
        return (m.job is None and m._stock_scope() and not m.editor._pending()
                and m.player.local_preview is not None)

    def stock_selection(self):
        if not self.can_save_stock():
            raise ValueError("Preview stock on the current Working path first.")
        p = self.mill.player
        review = self.capture()
        preview = p.local_preview
        if not preview.current(p.study, review.original, review.working, preview.setup):
            raise ValueError("Preview stock again for this Working path.")
        return review, preview.setup, p.display.currentData()

    def _confirm_stock(self, selection, saving):
        project, setup, view = selection
        dialog = W.QMessageBox(self.mill)
        dialog.setWindowTitle("Save Mill project" if saving else "Open Mill project")
        dialog.setTextFormat(Qt.PlainText)
        dialog.setText("Save both programs and stock settings unencrypted?" if saving else
                       "Rebuild the stock preview using these assumptions?")
        details = (f"Working line {project.line}  ·  {view.title()}\n"
                   f"Stock min {setup.lo} mm\nStock max {setup.hi} mm\n"
                   f"Flat cutter Ø{setup.diameter:g} mm  ·  spacing {setup.pitch/1000:g} mm")
        if setup.interpolate_xy:
            details += "\nInclude interpolated XY arcs. Actual motion is unknown."
        dialog.setInformativeText(details + "\n\nSampled estimate only. No physical clearance check.")
        dialog.setDetailedText(mill_project.preflight(project).summary)
        accept = W.QMessageBox.Save if saving else W.QMessageBox.Open
        dialog.setStandardButtons(accept | W.QMessageBox.Cancel)
        dialog.setDefaultButton(W.QMessageBox.Cancel)
        try:
            return dialog.exec() == accept
        finally:
            dialog.deleteLater()

    def save_stock_dialog(self):
        try:
            chosen = self.stock_selection()
            pin = mill_project.stock_document(*chosen)[:64].decode("ascii")
            if not self._confirm_stock(chosen, True):
                return
            suffix = mill_project.STOCK_SUFFIX
            suggested = picker.suggestion("Mill project", suffix, self.mill.editor.source_path)
            file, _ = W.QFileDialog.getSaveFileName(
                self.mill, "Save Mill project", suggested, f"Mill project (*{suffix})",
                options=W.QFileDialog.DontConfirmOverwrite)
            if not file:
                return
            path = self._path(file if file.endswith(suffix) else file + suffix)
            mill_project.save_stock(path, *self.stock_selection(), pin)
            self.mill.editor.mark_saved()
            self._notice("Mill project saved. Reopen to rebuild stock at this event.", selection=True)
        except (ValueError, OSError) as exc:
            self._notice(str(exc) if isinstance(exc, ValueError) else "Could not save the Mill project.")

    def reopen(self, path, draft):
        m = self.mill
        if m.job is not None or self.drafts.pending:
            return False
        m.player.pause()
        if m.editor._refuse_replacement():
            m.show_editor()
            return False
        try:
            path = self._path(path) if draft is None else Path("Local draft " + draft.slot[:10])
        except (TypeError, ValueError):
            self._notice("Choose a local review outside the application and drafts folder.")
            return False
        stock = None
        if draft is None and path.suffix == mill_project.STOCK_SUFFIX:
            state = m.editor.session, m.editor.session.revision, m.study
            try:
                stock = mill_project.load_stock(path)
            except (ValueError, OSError):
                self._notice("Could not verify the Mill project. Current review retained.")
                return False
            if (not self._confirm_stock(stock, False) or m.job is not None or self.drafts.pending
                    or state != (m.editor.session, m.editor.session.revision, m.study) or m.editor.dirty()):
                return False
        # Hiding the player discards the active feed overlay. Retain the
        # last accepted page until a complete, current replay replaces it.
        keep = (m.pages.currentWidget() in (m.player, m.passes)
                and m.player.study is m.study and m._current(m.study))
        if not keep:
            m.show_editor()
        before = m.editor.session, m.editor.session.revision
        token = m.job = Event()
        self.replay_token = token if keep else None
        self._notice("Replaying the saved inputs…", selection=True)
        m._sync()
        deliver = self.finished

        def work():
            payload, issue = None, ""
            try:
                project = (stock[0] if stock else mill_project.load(path) if draft is None
                           else mill_project.decode(draft.data))
                replay = mill_replay.resume(project, cancelled=token.is_set)
                preview = None
                if stock:
                    preview = mill_local_stock.solve(replay[1], project.original, project.working,
                                                     stock[1], cancelled=token.is_set)
                    if (not preview.current(replay[1], project.original, project.working, stock[1])
                            or stock != mill_project.load_stock(path)):
                        raise ValueError("Mill project changed during replay. Open it again.")
                elif draft is None and project != mill_project.load(path):
                    raise ValueError("The review changed during replay. Open it again.")
                payload = before, path, project, replay, draft, preview, stock[2] if stock else None
            except ValueError as exc:
                issue = str(exc)
            except Exception:
                issue = "The saved review could not be assessed. The open document is unchanged."
            if token.is_set():
                return
            try:
                deliver.emit(token, payload, issue)
            except RuntimeError:
                pass

        Thread(target=work, name="Reopen Virtual Mill review", daemon=True).start()
        return True

    def _receive(self, token, payload, issue):
        m = self.mill
        if m.job is not token or token.is_set():
            return
        self.replay_token = None
        m.job = None
        m.editor.setEnabled(True)
        if payload is None:
            self._notice(issue, selection=True)
            m._sync()
            return
        before, path, project, (session, result, selection), draft, preview, stock_view = payload
        if before != (m.editor.session, m.editor.session.revision) or m.editor.dirty():
            self._notice("The editor changed during replay. Reopen the review when ready.")
            m._sync()
            return
        if draft and not self.drafts.unchanged(draft):
            self._notice("The selected draft changed during replay. Open the list again.")
            m._sync()
            return
        m.editor.adopt(session, path, embedded=True)
        m.embedded = project
        m.profile.setCurrentIndex(m.profile.findData(project.mode))
        m.pitch.setCurrentIndex(m.pitch.findData(project.pitch))
        m.study, m.record, m.record_issue = result, project.record, ""
        if result is not None:
            m.player.bind(result, session, "working" if project.page=="editor" else project.page,
                          selection,record=project.record)
            m.player.display.setCurrentIndex(m.player.display.findData(project.display))
            if preview is not None:
                m.player.adopt_local_preview(preview)
                m.player.display.setCurrentIndex(m.player.display.findData(stock_view))
        if draft:
            self.drafts.adopt(draft,project)
        if project.page == "editor":
            if result is not None:
                m.player._line(project.line-1)
            m.show_editor()
        else:
            m._present()
        if self.drafts.pending:
            self._notice("Save interrupted. Use Check save before editing. Destination left closed.")
        elif result is None:
            self._notice("Draft text restored. Path unavailable. Check the program and profile before review.")
        elif preview is not None:
            self._notice("Rebuilt the stock estimate from saved settings. Playback paused.")
        else:
            self._notice("Local draft restored." if draft else "Replayed the embedded programs. Playback paused.")

    def capture(self):
        m, p = self.mill, self.mill.player
        p.pause()
        if m.job is not None or not m._current(m.study) or m.study is not p.study:
            raise ValueError("Apply edits and review the current program first.")
        display = p.display.currentData() if p.view.surface and not p.local_visible else "path"
        return mill_replay.capture(m.editor.session, m.study, m.record, p.mode.currentData(),
                                   p.index, p.line, display)

    def _runs(self):
        study = self.mill.study
        return study.original.review, study.working.review

    def disclosure(self, *, receipt=False):
        project = self.capture()
        if not receipt:
            return mill_project.preflight(project)
        data = mill_receipt.encode(project, *self._runs(), engine_sha256=engine_digest())
        pin = sha256(data).hexdigest()
        return mill_project.Disclosure(pin, "Receipt SHA-256 " + pin + "\n\n" +
                                       json.dumps(json.loads(data), indent=2), len(data))

    def save_path(self, path, pin, *, receipt=False):
        try:
            path = self._path(path)
            project = self.capture()
            if receipt:
                mill_receipt.publish(path, project, *self._runs(), approved_pin=pin,
                                     engine_sha256=engine_digest())
                self.verify_path(path)
                message = "Receipt saved and checked. It contains no program bytes."
            else:
                if mill_project.preflight(project).pin != pin:
                    raise ValueError("The selected review changed. Confirm the new selection first.")
                self.drafts.queue(project,path)
                mill_project.publish(path, project, approved_pin=pin)
                if mill_project.load(path) != project:
                    raise ValueError("Check the saved copy independently. Your draft remains open.")
                if self.drafts.pending:
                    return self.drafts.check(path)
                self.mill.editor.mark_saved()
                message = "Review saved. Reopen it to resume at this selection."
        except (ValueError, OSError) as exc:
            self._notice(str(exc) if isinstance(exc, ValueError) else "Could not verify this file.")
            return False
        self._notice(message, selection=True)
        return True

    def save_dialog(self, *, receipt=False):
        m = self.mill
        if m.job is not None or self.drafts.pending and not receipt:
            return
        if not receipt and not m._current(m.study):
            if m.editor._pending() or m.editor.session.working is None:
                self._notice("Open a program and apply or revert pending typing before saving.")
                return
            m.request()
            self.after_run = m.job
            return
        try:
            disclosure = self.disclosure(receipt=receipt)
        except ValueError as exc:
            self._notice(str(exc))
            return
        name, suffix = ("receipt", ".json") if receipt else ("review", ".millreview")
        dialog = W.QMessageBox(m)
        dialog.setWindowTitle(f"Save {name}")
        dialog.setTextFormat(Qt.PlainText)
        dialog.setText("Save a copy of the receipt?" if receipt else "Save an unencrypted review?")
        selection = self.capture()
        target = ("Published row" if selection.page=="record" else selection.page.title()+" line")
        location = f"{target} {selection.line:,}"
        if selection.event>=0:
            location += f"   ·   Event {selection.event+1:,}"
        details = ("Includes document fingerprints, selection, counts and assessment limits. "
                   "It excludes source text and cannot certify physical performance." if receipt else
                   "This file contains both complete programs, the selection and any paired evidence. "
                   "Producer declarations stay separate. Choose a private location.")
        if m.player.local_preview is not None:
            details += " Temporary stock settings and estimates stay in this session."
        dialog.setInformativeText(location + "\n\n" + details)
        dialog.setDetailedText(disclosure.summary)
        dialog.setStandardButtons(W.QMessageBox.Save | W.QMessageBox.Cancel)
        dialog.setDefaultButton(W.QMessageBox.Cancel)
        approved = dialog.exec() == W.QMessageBox.Save
        dialog.deleteLater()
        if not approved:
            return
        suggested = picker.suggestion("Mill " + name, suffix, m.editor.source_path)
        file, _ = W.QFileDialog.getSaveFileName(m, "Save " + name + " as", suggested,
                                                 f"Mill {name} (*{suffix})",
                                                 options=W.QFileDialog.DontConfirmOverwrite)
        if file:
            path = Path(file)
            self.save_path(path if path.suffix else path.with_suffix(suffix),
                           disclosure.pin, receipt=receipt)

    def assessed(self, token):
        if token is self.after_run:
            self.after_run = None
            if not self.mill.window.isVisible():
                message="Review ready. Use Save again to confirm the selection."
                self.mill.editor.status.setText(message)
                self.mill.player.context.setText(message)
                self.mill.player.context.setToolTip(message)
                return
            self.save_dialog()

    def verify_path(self, path):
        project = self.capture()
        data = setup_project.read_bounded(self._path(path), mill_receipt.LIMIT)
        return mill_receipt.verify(data, project, *self._runs(), engine_sha256=engine_digest())

    def verify_dialog(self):
        self.mill.player.pause()
        name, _ = W.QFileDialog.getOpenFileName(self.mill, "Verify receipt", "", "Mill receipt (*.json)")
        if not name:
            return
        try:
            self.verify_path(name)
        except (OSError, ValueError):
            self._notice("Receipt unavailable or different. Check the build, review and selected event.")
            return
        self._notice("Receipt matches this assessment and selection. Machine behavior remains unknown.",
                     selection=True)

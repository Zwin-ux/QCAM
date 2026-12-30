"""Opt-in working drafts. A saved path is never opened by discovery or recovery."""
from pathlib import Path
import sys

from qcam_core import mill_material, mill_project, mill_replay
from qcam_core.mill_reference import paired, record_bytes
from qcam_core.mill_study import MODES, suggested
from . import recovery
from .qt_compat import Qt, QtWidgets as W

if sys.platform == "darwin":
    from qcam_core import mill_recovery as local
else:
    local = None


class Drafts:
    def __init__(self, files):
        self.files = files
        self.mill = files.mill
        shelf = getattr(self.mill.window.parentWidget(),"shelf",None)
        self.root = shelf.root / "Mill" if shelf and local else None
        self.reset()

    def reset(self):
        self.owner = self.entry = self.revision = None
        self.record = self.material = None
        self.issue = ""
        self.status()

    @property
    def pending(self):
        return self.entry is not None and self.entry.status == "pending"

    def signature(self):
        m = self.mill
        return m.editor.session.revision, m.profile.currentData(), m.pitch.currentData()

    def status(self):
        caption = ("Check save" if self.pending else "Draft issue" if self.issue else
                   "Local draft" if self.entry else "File")
        button = self.files.button
        if button.text() != caption:
            button.setText(caption)
            # A newly protected draft replaces File inside the active header.
            # Relayout before a following dialog can freeze the old geometry.
            parent = button.parentWidget()
            if parent is not None and parent.layout() is not None:
                parent.layout().invalidate()
                parent.layout().activate()
        self.files.button.setToolTip(self.issue or "Open, save or check an offline review and local drafts")
        self.files.button.setAccessibleName(caption + " · File and recovery menu")

    def commands(self, menu, add):
        if not self.root:
            return
        menu.addSeparator()
        editor = self.mill.editor
        if self.pending:
            add("Check interrupted save…", self.check_dialog)
        elif not self.entry:
            add("Keep a local draft…", self.protect_dialog,
                editor.session.working is not None and not editor._pending())
        else:
            add("Update draft now",self.update_now,not editor._pending())
            add("Keep in a new draft…",self.fork_dialog,not editor._pending())
        if self.entry:
            add("Remove local draft…",self.remove_dialog)
        add("Recover a local draft…",self.choose,not self.pending)

    def _agree(self, title, text):
        box = W.QMessageBox(self.mill)
        box.setWindowTitle(title)
        box.setTextFormat(Qt.PlainText)
        box.setText(text)
        box.setStandardButtons(W.QMessageBox.Yes | W.QMessageBox.Cancel)
        box.setDefaultButton(W.QMessageBox.Cancel)
        result = box.exec() == W.QMessageBox.Yes
        box.deleteLater()
        return result

    def _failure(self, message):
        self.issue = message
        self.status()
        self.files._notice(message)

    def protect_dialog(self):
        if self._agree("Keep a local draft?",
                "On this Mac, keep both programs, applied edits, paired evidence, review settings "
                "and any pending save location in a private unencrypted folder. Typing and producer "
                "declarations are excluded. This draft remains until you save a review or remove it."):
            self.protect()

    def protect(self):
        m = self.mill
        if (not self.root or self.entry or m.job is not None or m.editor._pending()
                or not m.editor.session.working):
            return False
        try:
            recovery._private_directory(self.root.parent, True)
            recovery._private_directory(self.root, True)
            self.owner = m.editor.session
            key = self.owner.original.digest
            path = m.editor.source_path
            if m.embedded:
                self.material, self.record = m.embedded.material, m.embedded.record
            elif m.study and (m.study.material or m.record):
                self.material, self.record = m.study.material, m.record
            elif path:
                try:
                    if paired(key):
                        self.record = record_bytes(path,key)
                    if key in mill_material.SOURCES:
                        self.material = mill_material.document(path,key)
                except ValueError:
                    pass  # A missing companion never prevents preserving the applied text.
            self._checkpoint(self.files.capture() if m._current(m.study) and (m.player.isVisible() or m.passes.isVisible()) else None)
            self.files._notice("Local draft active. Apply each edit to protect it.")
            return True
        except local.SyncUnconfirmed:
            return False
        except (ValueError, OSError):
            self.reset()
            self._failure("Local draft unavailable. Keep the window open or save a separate review.")
            return False

    def fork_dialog(self):
        if self._agree("Keep a separate draft?",
                "Store the current revision in a new private draft? The previous draft stays unchanged."):
            self.fork()

    def fork(self):
        m = self.mill
        if not self.entry or self.pending or m.editor._pending() or self.owner is not m.editor.session:
            return False
        try:
            self._checkpoint(self.files.capture() if m._current(m.study) and (m.player.isVisible() or m.passes.isVisible()) else None,
                             new=True)
        except (OSError,ValueError):
            self._failure("Draft could not be confirmed. Review the local drafts before closing.")
            return False
        self.files._notice("Kept a new local draft. The previous slot was left untouched.")
        return True

    def _checkpoint(self, project=None, *, new=False):
        m = self.mill
        mode = m.profile.currentData()
        material = self.material if mode == suggested(self.owner.original.digest) else None
        if project is None:
            project = mill_replay.draft(self.owner,mode,record=self.record,material=material,
                                        pitch=m.pitch.currentData() if material else 250)
        data = mill_project.encode(project)
        try:
            self.entry = local.checkpoint(self.root,data,previous=None if new else self.entry)
        except local.SyncUnconfirmed as error:
            self.entry = error.entry
            self._failure(str(error))
            raise
        self.revision = self.signature()
        self.issue = ""
        self.status()

    def changed(self):
        m = self.mill
        if (self.entry is None or self.pending or self.owner is not m.editor.session
                or m.editor._pending() or self.revision == self.signature()):
            return
        self.update_now()

    def update_now(self):
        m = self.mill
        if self.entry is None or self.pending or m.editor._pending() or self.owner is not m.editor.session:
            return
        try:
            self._checkpoint(self.files.capture() if m._current(m.study) and (m.player.isVisible() or m.passes.isVisible()) else None)
            self.files._notice("Applied revision stored in the local draft.")
        except (ValueError, OSError):
            self._failure("Draft update failed. Use File → Keep in a new draft to protect this copy.")

    def queue(self, project, path):
        if self.entry:
            if self.owner is not self.mill.editor.session or self.pending:
                raise ValueError("Check the previous save first.")
            self._checkpoint(project)
            try:
                self.entry = local.queue(self.root,self.entry,path)
            except local.SyncUnconfirmed as error:
                self.entry = error.entry
                self._failure(str(error))
                raise
            finally:
                self.status()
                self.mill._sync()

    def check_dialog(self):
        if self.pending and self._agree("Check interrupted save?",
                f"Compare the draft with the file at this location?\n\n{self.entry.destination}\n\n"
                "An exact, stable copy retires only this local draft. Nothing will be written there."):
            self.check(self.entry.destination)

    def check(self, destination):
        if not self.pending:
            return False
        try:
            path = self.files._path(destination)
            outcome, self.entry = local.reconcile(self.root,self.entry,path)
        except local.CleanupUnconfirmed:
            self.reset()
            self.mill.editor.mark_saved()
            self.mill._sync()
            self.files._notice("Saved copy verified. Draft cleanup is unconfirmed. Check the list later.")
            return True
        except local.SyncUnconfirmed as error:
            self.entry = error.entry
            self._failure(str(error))
            self.mill._sync()
            return False
        except (ValueError,OSError):
            outcome = "uncertain"
        m = self.mill
        if outcome=="exact":
            self.reset()
            m.editor.mark_saved()
            self.files._notice("Exact copy verified. Local draft retired.")
        elif outcome=="uncertain":
            self._failure("Save still uncertain. Draft retained. Check the location and retry.")
        else:
            self.issue = ""
            self.status()
            self.files._notice("Destination absent. Choose a new save name." if outcome=="absent"
                               else "A different file is there. Choose a new save name.")
        m._sync()
        return outcome=="exact"

    def remove_dialog(self):
        if self.entry and self._agree("Remove local draft?",
                "Remove only this private draft and its pending save record? Your open edits and "
                "any separately saved files will be preserved."):
            self.remove()

    def remove(self):
        if not self.entry:
            return False
        try:
            local.discard(self.root,self.entry)
        except local.CleanupUnconfirmed:
            self.reset()
            self.mill._sync()
            self.files._notice("Draft removed. Cleanup synchronization is unconfirmed.")
            return True
        except (ValueError,OSError):
            self._failure("The draft changed or could not be removed. Check the recovery list.")
            return False
        self.reset()
        self.mill._sync()
        self.files._notice("Local draft removed. Subsequent edits stay in memory.")
        return True

    def available(self):
        if not self.root:
            return (),0
        try:
            recovery._private_directory(self.root,False)
        except FileNotFoundError:
            return (),0
        return local.scan(self.root)

    def choose(self):
        try:
            slots, unavailable = self.available()
            choices = {}
            for slot in slots:
                entry = local.recover(self.root,slot)
                project = mill_project.decode(entry.data)
                label = (f"{entry.status.capitalize()}   ·   {MODES[project.mode][0]}   ·   "
                         f"Row {project.line:,}   ·   {project.study_key[:9]}   /   {slot[:10]}")
                choices[label] = slot,entry.token
            if not slots:
                self.files._notice(f"No readable mill drafts. {unavailable} unavailable.")
                return
            chosen, ok = W.QInputDialog.getItem(self.mill,"Recover a local draft",
                           f"{len(slots)} available, {unavailable} unavailable. Saved destinations stay closed.",
                           list(choices),0,False)
            if ok:
                self.restore(*choices[chosen])
        except (OSError,ValueError,KeyError):
            self._failure("The draft list changed or is unavailable. Refresh and try again.")

    def restore(self, slot, token):
        entry = local.recover(self.root,slot)
        if entry.token != token:
            raise ValueError("The draft has changed. Reopen the list.")
        return self.files.reopen(None,entry)

    def unchanged(self,entry):
        try:
            return local.recover(self.root,entry.slot) == entry
        except (OSError,ValueError):
            return False

    def adopt(self, entry, project):
        self.owner = self.mill.editor.session
        self.entry = entry
        self.material, self.record = project.material, project.record
        self.revision = self.signature()
        self.mill.editor.saved_digest = None
        self.mill.editor._update_controls()
        self.status()

    def retained(self):
        return bool(self.entry and not self.issue and self.owner is self.mill.editor.session
                    and self.revision == self.signature() and self.unchanged(self.entry))

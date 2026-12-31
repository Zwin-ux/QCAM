"""One locked, owner-local working copy per unfinished Workspace review.

The small atomic journal is the commit point. Immutable inputs are an ordinary
verified private Create Mill draft. Never open a destination while reading this store.
"""
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import stat
from uuid import uuid4

from qcam_core import inspection, review_brief as brief, setup_project as core
from .qt_compat import QtCore as C

LIMIT = 64 * 1024
SCHEMA = "qcam.local-review/2"


def _present(path):
    """Only ENOENT proves absence. In particular, EIO must stop cleanup."""
    try:
        path.lstat()
    except FileNotFoundError:
        return False
    return True


def _pack(slot, key, doc, pin, status, attempt):
    payload = dict(schema=SCHEMA, slot=slot, inputs=key, setup=doc.settings(),
                   item=(pin.details.name + "   ·   Rev " + pin.revision) if pin else "",
                   source=doc.primary.key,
                   inspection=doc.inspection.record(), status=status,
                   attempt=attempt.record() if attempt else None)
    return core._json(dict(payload=payload, sha256=core.digest(core._json(payload)))) + b"\n"


def _unpack(raw, slot):
    try:
        envelope = json.loads(raw.decode("utf8"), object_pairs_hook=core._unique)
        data = envelope["payload"]
        key = data["inputs"]
        core.require(data["schema"] == SCHEMA and data["slot"] == slot and type(key) is str
                     and re.fullmatch("[0-9a-f]{64}", key))
        core.require(core.digest(core._json(data)) == envelope["sha256"])
        status = data["status"]
        attempt = None if data["attempt"] is None else brief.Pending.restore(data["attempt"])
        core.require(status in ("editing", "pending", "absent", "conflict")
                     and (status == "editing") == (attempt is None))
        return data, attempt
    except (TypeError, ValueError, KeyError, AttributeError, RecursionError, OverflowError):
        raise core.SetupError("Cannot verify the local review record.") from None


def _private_directory(path, create):
    core.require(path.is_absolute() and not path.is_symlink() and not path.parent.is_symlink()
                 and not path.resolve().is_relative_to(Path(__file__).resolve().parents[1]),
                 "A private recovery directory is required.")
    if create:
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.lstat()
    core.require(stat.S_ISDIR(info.st_mode), "Recovery location is not a folder.")
    if os.name == "posix":
        core.require(info.st_uid == os.getuid() and not info.st_mode & 0o077,
                     "The recovery folder must be private to this account.")
    return info.st_dev, info.st_ino


@dataclass(frozen=True)
class Draft:
    """The list shows only journal metadata. A row points to an exact revision."""
    slot: str
    identity: tuple
    title: str
    note: str
    item: str
    source: str
    status: str


class DraftShelf:
    """No shared mutable index. Losing or locking one review cannot hide the others."""

    def __init__(self, directory):
        self.root = Path(directory)

    def new(self):
        # Allocate a private path, but create nothing until the first applied edit.
        return Recovery(self.root / uuid4().hex, shelf=self)

    def contains(self, path):
        try:
            return path.resolve().is_relative_to(self.root.resolve())
        except (OSError, RuntimeError, ValueError):
            return True

    def _record(self, slot):
        core.require(type(slot) is str and re.fullmatch("[a-f0-9]{32}", slot))
        return Recovery(self.root / slot, shelf=self)

    def retained(self):
        try:
            _private_directory(self.root, False)
        except FileNotFoundError:
            return []
        return sorted(p.name for p in self.root.iterdir()
                      if re.fullmatch("[a-f0-9]{32}", p.name) and not p.is_symlink()
                      and _present(p / "Cleanup.json"))

    def retry(self, slot):
        record = self._record(slot)
        record._acquire(False)
        try:
            record.finish_cleanup()
        finally:
            record.release()

    def scan(self):
        try:
            _private_directory(self.root, False)
        except FileNotFoundError:
            return [], 0
        entries, unavailable = [], 0
        for child in self.root.iterdir():
            if not re.fullmatch("[a-f0-9]{32}", child.name):
                continue
            record = self._record(child.name)
            try:
                record.owner = record._directory(False)
                if _present(record.marker):
                    decision=record._intent()[0]
                    if decision["journal"] or (decision.get("previous",False) is None
                                                and not _present(record.path)):
                        continue  # Pending retirement, or an interrupted first input.
                if not _present(record.path) and not any(child.iterdir()):
                    continue
                raw, identity = record._read(record.path, LIMIT)
                data, _ = _unpack(raw, child.name)
                title = core.label(data["setup"]["title"])
                note = inspection.Inspection.restore(data["inspection"]).note
                item, source = data["item"], data["source"]
                core.require(type(item) is str and item.isprintable() and len(item) <= 128
                             and type(source) is str and re.fullmatch("step:[0-9a-f]{64}", source))
                record._stamp(child / (data["inputs"] + ".qdraft"))
                entries.append(Draft(child.name, identity, title, note, item, source, data["status"]))
            except (OSError, ValueError, RuntimeError, TypeError, KeyError, OverflowError):
                unavailable += 1
        entries.sort(key=lambda e: (e.status == "pending", e.identity[0][3], e.slot), reverse=True)
        return entries, unavailable

    def open(self, entry):
        record = self._record(entry.slot)
        try:
            raw = record.claim()
            core.require(raw and record.identity == entry.identity,
                         "The draft changed. Choose it again from the refreshed list.")
            return record, raw
        except Exception:
            record.release()
            raise


class Recovery:
    def __init__(self, directory, *, shelf=None):
        self.root = Path(directory)
        self.shelf = shelf
        self.slot = self.root.name if shelf else None
        self.path = self.root / "Review.json"
        self.marker = self.root / "Cleanup.json"
        self.lock = None
        self.unconfirmed = None
        self._reset()

    def _reset(self):
        self.identity = self.inputs = self.assets = self.attempt = None
        self.status = "editing"

    @classmethod
    def local(cls):
        folder = C.QStandardPaths.writableLocation(C.QStandardPaths.AppLocalDataLocation)
        return DraftShelf(Path(folder) / "N51" / "Drafts").new()

    def _directory(self, create):
        if self.shelf:
            _private_directory(self.shelf.root, create)
        return _private_directory(self.root, create)

    def _acquire(self, create):
        core.require(self.lock is None, "Finish reviewing the interrupted save first.")
        self.owner = self._directory(create)
        guard = C.QLockFile(str(self.root / "save.lock"))
        guard.setStaleLockTime(0)
        core.require(guard.tryLock(0), "Another window is checking a save. Close it or try later.")
        self.lock = guard

    def release(self):
        if self.lock is not None:
            self.lock.unlock()
        self.lock = None
        self._reset()

    def _stamp(self, path):
        core.require(self._directory(False) == self.owner, "The recovery folder changed.")
        info = path.lstat()
        core.require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "Invalid recovery file.")
        if os.name == "posix":
            core.require(info.st_uid == os.getuid() and not info.st_mode & 0o077,
                         "The local draft must be private to this account.")
        return core.part._stamp(info)

    def _read(self, path, limit):
        stamp = self._stamp(path)
        raw = core.read_bounded(path, limit)
        core.require(stamp == self._stamp(path), "Recovery changed during read.")
        return raw, (stamp, core.digest(raw))

    def _check(self):
        core.require(self.lock is not None and self.lock.isLocked()
                     and self._directory(False) == self.owner, "Recovery ownership changed.")
        if self.identity is None:
            core.require(not _present(self.path),
                         "A local draft needs review. Restart Create Mill to restore it.")
        else:
            core.require(self._read(self.path, LIMIT)[1] == self.identity
                         and self._stamp(self.inputs[0]) == self.inputs[1][0],
                         "The local draft changed. It has been preserved.")

    def _sync(self):
        if os.name == "posix":
            fd = os.open(self.root, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
            try:
                os.fsync(fd)
            finally:
                os.close(fd)

    def has_marker(self):
        return _present(self.marker)

    def reconcile_first_write(self):
        """Reclaim only the first journal this exact review failed to read back."""
        core.require(self.identity is None and self.shelf and self.lock is None)
        if self.has_marker():
            self.shelf.retry(self.slot)
        if not _present(self.path):
            # A previous attempt may have failed before committing a journal.
            if self.unconfirmed:
                core.require(not _present(self.unconfirmed[2][0]))
            return
        core.require(self.unconfirmed is not None, "Unknown draft preserved.")
        owner, identity, inputs = self.unconfirmed
        try:
            core.require(self.claim() and self.owner == owner and self.identity == identity
                         and self.inputs == inputs, "The local review changed. Files preserved.")
            self.verify()
        except Exception:
            self.release()
            raise

    def claim(self):
        try:
            self._directory(False)
            self.path.lstat()
        except FileNotFoundError:
            return None
        self._acquire(False)
        try:
            if _present(self.marker):
                core.require(not self._intent()[0]["journal"], "This draft is awaiting cleanup.")
            raw, self.identity = self._read(self.path, LIMIT)
            data, self.attempt = _unpack(raw, self.slot)
            self.status = data["status"]
            path = self.root / (data["inputs"] + ".qdraft")
            self.inputs = (path, (self._stamp(path), data["inputs"]))
            return raw
        except Exception:
            self.release()
            raise

    def decode(self, raw, reader, cancel):
        """Rebuild the review from embedded inputs, without consulting a live file."""
        data, attempt = _unpack(raw, self.slot)
        path = self.root / (data["inputs"] + ".qdraft")
        base, identity = self._read(path, brief.LIMIT)
        core.require(identity[1] == data["inputs"], "Recovery input checksum mismatch.")
        model, stock, pin = brief.decode_complete(base, reader, cancel, draft=True)
        state = inspection.Inspection.restore(data["inspection"])
        doc = core.restore_settings(model.primary, model.fixture, data["setup"], state)
        inspection.plane(doc)
        core.require(raw == _pack(self.slot, data["inputs"], doc, pin, data["status"], attempt))
        if data["status"] == "pending":
            core.require(core.digest(brief.encode(doc, stock, pin)) == attempt.digest,
                         "The draft differs from the pending revision.")
        return doc, stock, pin, attempt if data["status"] == "pending" else None

    def bind(self, doc, stock, pin):
        self._check()
        self.assets = (doc.primary, doc.fixture, stock, pin)

    def _input(self, doc, stock, pin):
        assets = (doc.primary, doc.fixture, stock, pin)
        if self.inputs and self.assets and all(a is b for a, b in zip(assets, self.assets)):
            return self.inputs[1][1], None
        raw = brief.encode(doc, stock, pin, draft=True)
        key = core.digest(raw)
        if self.inputs and self.inputs[1][1]==key:
            self.verify()
            return key, None
        return key, raw

    def _remove_input(self, entry):
        path, identity = entry
        core.require(self._read(path, brief.LIMIT)[1] == identity,
                     "The private inputs changed. They have been preserved.")
        path.unlink()

    def _intent(self):
        raw, identity = self._read(self.marker, LIMIT)
        try:
            data = json.loads(raw, object_pairs_hook=core._unique)
            core.require(data["slot"] == self.slot and data["owner"] == list(self.owner))
            ids=[data["snapshot"]]
            if "target" in data:
                core.require(data["journal"] is None and re.fullmatch("[a-f0-9]{64}",data["target"]))
                if data["previous"] is not None:
                    journal, previous=data["previous"]
                    ids.extend((journal,previous))
                    core.require(previous[1]!=data["snapshot"][1])
            elif data["journal"] is not None:
                ids.append(data["journal"])
            for item in ids:
                stamp, digest = item
                core.require(len(stamp) == 5 and all(type(v) is int for v in stamp)
                             and re.fullmatch("[a-f0-9]{64}", digest))
            return data, identity
        except (KeyError, IndexError, ValueError, TypeError, RecursionError):
            raise core.SetupError("Cannot verify local cleanup. Files preserved.") from None

    def _retire(self, entry, *, journal=False, target=None):
        # A receipt contains identities only. Never guess ownership from a filename,
        # glob the directory for drafts to delete, or read a review destination.
        key = entry[1][1]
        core.require(entry[0] == self.root / (key + ".qdraft"))
        data=dict(slot=self.slot, owner=self.owner, snapshot=entry[1],
                  journal=self.identity if journal else None)
        if target is not None:
            data.update(target=target,previous=(self.identity,self.inputs[1]) if self.inputs else None)
        core._write_snapshot(self.marker, core._json(data), None, LIMIT, None, True)

    def _publish_input(self, key, raw, target):
        path=self.root / (key+".qdraft")
        core.require(not _present(path),"An unrecognized local input was preserved.")

        def reserve(candidate,empty):
            self._check()
            core.require(candidate==path and self._stamp(path)==empty and empty[2]==0)
            self._retire((path,(empty,key)),target=target)
            self._sync()

        core._write_snapshot(path,raw,None,brief.LIMIT,reserve)
        data,_=self._intent()
        entry=self._incoming(data)
        core.require(entry and data["target"]==target and entry[0]==path)
        self._sync()
        return entry

    def _incoming(self, data):
        stamp,key=data["snapshot"]
        path=self.root/(key+".qdraft")
        if not _present(path):
            return None
        _,identity=self._read(path,brief.LIMIT)
        # The empty reservation identifies the inode, and the intended digest
        # identifies its complete contents. Recheck the full stamp on removal.
        core.require(identity[0][:2]==tuple(stamp[:2]) and identity[1]==key,
                     "The incoming draft changed. Its files were preserved.")
        return path,identity

    def _finish_switch(self,data):
        """The verified journal decides which side of the switch is expendable."""
        previous=data["previous"]
        stamp,key=data["snapshot"]
        candidate=self.root/(key+".qdraft")
        empty=_present(candidate) and self._stamp(candidate)==tuple(stamp)
        incoming=None if empty else self._incoming(data)
        if _present(self.path):
            raw,identity=self._read(self.path,LIMIT)
            active=_unpack(raw,self.slot)[0]["inputs"]
            if identity[1]==data["target"]:
                core.require(incoming and active==incoming[1][1])
                if previous:
                    stamp,key=previous[1]
                    old=self.root/(key+".qdraft")
                    if _present(old):
                        self._remove_input((old,(tuple(stamp),key)))
                return
            core.require(previous and identity==(tuple(previous[0][0]),previous[0][1])
                         and active==previous[1][1],"The previous draft changed. Files preserved.")
            core.require(self._read(self.root/(active+".qdraft"),brief.LIMIT)[1]==
                         (tuple(previous[1][0]),active))
        else:
            core.require(previous is None,"The local review record is missing. Files preserved.")
        if incoming:
            self._remove_input(incoming)
        elif empty:
            core.require(stamp[2]==0 and self._stamp(candidate)==tuple(stamp))
            candidate.unlink()

    def finish_cleanup(self):
        core.require(self.lock and self.lock.isLocked())
        data, receipt = self._intent()
        # Either finish the input transfer or remove a retired journal.
        # No user destination is ever opened as part of this reconciliation.
        self._sync()
        if "target" in data:
            self._finish_switch(data)
        else:
            self._finish_retirement(data)
        self._sync()
        core.require(self._read(self.marker, LIMIT)[1] == receipt)
        self.marker.unlink()

    def _finish_retirement(self,data):
        stamp, key = data["snapshot"]
        entry = (self.root / (key + ".qdraft"), (tuple(stamp), key))
        expected = data["journal"]
        if _present(self.path):
            raw, identity = self._read(self.path, LIMIT)
            active = _unpack(raw, self.slot)[0]["inputs"]
            if expected:
                core.require(identity == (tuple(expected[0]), expected[1]) and active == key)
            else:
                core.require(active != key, "The snapshot is in use.")
        if _present(entry[0]):
            self._remove_input(entry)
        if expected and _present(self.path):
            core.require(self._read(self.path, LIMIT)[1] == (tuple(expected[0]), expected[1]))
            self.path.unlink()

    def _finish_prior(self):
        if _present(self.marker):
            data,_=self._intent()
            core.require(data["journal"] is None,"This draft is awaiting cleanup.")
            self.finish_cleanup()

    def _write(self, doc, stock, pin, status, attempt):
        fresh = self.lock is None
        if fresh:
            self._acquire(True)
        raw = inputs = payload = None
        committed = False
        try:
            self._check()
            self._finish_prior()
            key,payload=self._input(doc,stock,pin)
            raw = _pack(self.slot,key,doc,pin,status,attempt)
            core.require(len(raw) <= LIMIT)
            inputs=(self.inputs if payload is None else
                    self._publish_input(key,payload,core.digest(raw)))
            self._check()
            expected = self.identity[1] if self.identity else None
            core._write_snapshot(self.path, raw, expected, LIMIT, None, True)
            if fresh and self.shelf:
                self.unconfirmed = self.owner, (self._stamp(self.path), core.digest(raw)), inputs
            saved, identity = self._read(self.path, LIMIT)
            core.require(saved == raw, "Cannot verify the local working copy.")
            self.inputs, self.identity = inputs, identity
            self.status, self.attempt = status, attempt
            self.bind(doc, stock, pin)
            self.unconfirmed = None
            committed=True
            if payload is not None:
                self.finish_cleanup()
            else:
                self._sync()
        except Exception:
            try:
                # Read back a replacement whose acknowledgement was lost. Keep
                # the lock so Discard still targets that exact journal.
                current = self._read(self.path, LIMIT) if raw and _present(self.path) else None
                if inputs and current and current[0] == raw:
                    self.inputs, self.identity = inputs, current[1]
                    self.status, self.attempt = status, attempt
                    self.bind(doc, stock, pin)
                if payload is not None and not committed:
                    self._finish_prior()
            finally:
                if fresh and self.identity is None:
                    self.release()
            raise

    def edit(self, doc, stock, pin):
        core.require(self.status != "pending", "Check the interrupted save first.")
        self._write(doc, stock, pin, self.status, self.attempt)

    def stage(self, pending, doc, stock, pin):
        core.require(self.status != "pending", "Check the interrupted save first.")
        protected = self.shelf.root if self.shelf else self.root
        core.require(not pending.path.resolve().is_relative_to(protected.resolve()),
                     "Choose a destination outside the private recovery folder.")
        core.require(core.digest(brief.encode(doc, stock, pin)) == pending.digest,
                     "Review changed. Preview it again.")
        self._write(doc, stock, pin, "pending", pending)

    def retain(self, outcome, pending, doc, stock, pin):
        core.require(outcome in ("absent", "conflict") and
                     (self.identity is None or (self.status == "pending" and pending == self.attempt)),
                     "Check the original review destination.")
        self._write(doc, stock, pin, outcome, pending)

    def verify(self):
        self._check()
        core.require(self.identity is not None)
        core.require(self._read(self.inputs[0], brief.LIMIT)[1] == self.inputs[1],
                     "The private review inputs changed.")

    def verify_edit(self, doc, stock, pin, pending):
        self.verify()
        core.require(self.assets and all(a is b for a, b in zip(
            (doc.primary, doc.fixture, stock, pin), self.assets)))
        core.require(pending == (self.attempt if self.status == "pending" else None))
        raw = _pack(self.slot, self.inputs[1][1], doc, pin, self.status, self.attempt)
        core.require(core.digest(raw) == self.identity[1], "The latest changes are not protected.")

    def clear(self):
        self.verify()
        self._finish_prior()
        self._retire(self.inputs, journal=True)
        self.finish_cleanup()
        self.release()
        if self.shelf:
            try:
                # Never recurse or remove unknown files left by another process.
                if self._directory(False) == self.owner:
                    self.root.rmdir()
            except OSError:
                pass

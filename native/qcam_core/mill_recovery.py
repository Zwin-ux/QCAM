"""Private checkpoints for exact, already encoded offline mill reviews."""

from contextlib import contextmanager
import ctypes
from dataclasses import dataclass, field
import fcntl
from hashlib import sha256
import os
from pathlib import Path
import re
from secrets import token_hex
import stat
from struct import Struct
import sys
import unicodedata

from . import mill_project


_SUFFIX = ".milldraft"
_SLOT = re.compile(r"[0-9a-f]{32}")
_MAGIC = b"MILLDRF1"
# Magic, slot, nonce, status, path byte count, project byte count, attempted digest.
_HEADER = Struct("!8s16s16sBHI32s")
_STATES = ("editing", "pending", "absent", "conflict")
_PATH_LIMIT = 4096
_PATH_BYTES = 4 * _PATH_LIMIT
_ZERO_DIGEST = bytes(32)
_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
_READ_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK


class RecoveryError(ValueError):
    """A private draft could not be verified or changed."""


class SyncUnconfirmed(RecoveryError):
    """An atomic commit was visible but the directory sync failed."""
    def __init__(self, entry):
        self.entry = entry
        super().__init__("Draft synchronization unconfirmed. Check the current draft before closing.")


class CleanupUnconfirmed(RecoveryError):
    """The exact journal was removed but the directory sync failed."""


@dataclass(frozen=True, slots=True)
class Draft:
    slot: str
    token: str = field(repr=False)
    data: bytes = field(repr=False)
    status: str
    destination: Path | None = field(repr=False)
    attempted_sha256: str | None


def _require(condition, message):
    if not condition:
        raise RecoveryError(message)


def _local_path(value, message):
    try:
        name = os.fspath(value)
    except Exception:
        # Path-like objects can raise arbitrary exceptions from their own conversion.
        raise RecoveryError(message) from None
    _require(type(name) is str and name.startswith("/") and "\0" not in name
             and all(part not in ("", ".", "..") for part in name.split("/")[1:]), message)
    try:
        os.fsencode(name)
    except UnicodeError:
        raise RecoveryError(message) from None
    return Path(name)


def _target_path(root, value):
    message = "Choose an absolute local .millreview path outside the recovery directory."
    target = _local_path(value, message)
    name = str(target)
    _require(len(name) <= _PATH_LIMIT and name.isprintable() and "://" not in name
             and target.suffix == ".millreview", message)
    # Reject lexical aliases on case-insensitive and normalization-insensitive Mac volumes.
    if sys.platform == "darwin":
        target_check = Path(unicodedata.normalize("NFD", name).casefold())
        root_check = Path(unicodedata.normalize("NFD", str(root)).casefold())
    else:
        target_check, root_check = target, root
    _require(not target_check.is_relative_to(root_check), message)
    return target


@contextmanager
def _directory(path):
    """Open each component relative to its verified parent."""
    fd = os.open("/", _DIR_FLAGS)
    try:
        for component in path.parts[1:]:
            child = os.open(component, _DIR_FLAGS, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def _identity(info):
    return info.st_dev, info.st_ino


def _stamp(info):
    return (*_identity(info), info.st_mode, info.st_uid, info.st_nlink, info.st_size,
            info.st_mtime_ns, info.st_ctime_ns)


def _check_root(root, fd):
    info = os.fstat(fd)
    with _directory(root) as current:
        path_info = os.fstat(current)
    _require(_identity(info) == _identity(path_info)
             and info.st_uid == path_info.st_uid == os.geteuid()
             and stat.S_IMODE(info.st_mode) == stat.S_IMODE(path_info.st_mode) == 0o700,
             "Use an existing owner-only recovery directory without symbolic links.")


@contextmanager
def _locked(root):
    root = _local_path(root, "Choose an absolute recovery directory.")
    try:
        with _directory(root) as fd:
            _check_root(root, fd)
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            _check_root(root, fd)
            yield root, fd
    except OSError:
        raise RecoveryError("Recovery storage is unavailable. Reopen the draft before retrying.") from None


def _entry(fd, name):
    return os.stat(name, dir_fd=fd, follow_symlinks=False)


def _private_file(info):
    return (stat.S_ISREG(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o600
            and info.st_uid == os.geteuid() and info.st_nlink == 1)


def _record_limit():
    return _HEADER.size + _PATH_BYTES + mill_project.LIMIT + len(_ZERO_DIGEST)


def _read_private(fd, name):
    # Keep the size, owner and pathname checks relative to the locked descriptor.
    limit = _record_limit()
    before = _entry(fd, name)
    message = "The recovery record is unavailable or changed during the read."
    _require(_private_file(before) and 0 < before.st_size <= limit, message)
    stamp = _stamp(before)
    handle = os.open(name, _READ_FLAGS, dir_fd=fd)
    with os.fdopen(handle, "rb") as stream:
        _require(_stamp(os.fstat(handle)) == stamp, message)
        raw = stream.read(before.st_size + 1)
        _require(len(raw) == before.st_size and _stamp(os.fstat(handle)) == stamp
                 and _stamp(_entry(fd, name)) == stamp, message)
    return raw, before


def _validate_project(data):
    message = "Provide exact encoded mill review bytes within the project size limit."
    _require(type(data) is bytes and 0 < len(data) <= mill_project.LIMIT, message)
    try:
        mill_project.decode(data)  # The native decoder already verifies exact re-encoding.
    except (ValueError, TypeError, RecursionError, OverflowError):
        raise RecoveryError(message) from None


def _encode(slot, nonce, data, status, destination, attempted):
    path_data = str(destination).encode("utf-8") if destination is not None else b""
    digest = bytes.fromhex(attempted) if attempted is not None else _ZERO_DIGEST
    packed = _HEADER.pack(_MAGIC, bytes.fromhex(slot), bytes.fromhex(nonce),
                          _STATES.index(status), len(path_data), len(data), digest)
    body = b"".join((packed, path_data, data))
    return body + sha256(body).digest()


def _decode(root, fd, slot, raw, info):
    message = "The recovery record is malformed or inconsistent."
    _require(len(raw) >= _HEADER.size + len(_ZERO_DIGEST), message)
    magic, key, _, state, path_size, project_size, attempted = _HEADER.unpack_from(raw)
    path_end = _HEADER.size + path_size
    data_end = path_end + project_size
    _require(magic == _MAGIC and key.hex() == slot and state < len(_STATES)
             and path_size <= _PATH_BYTES and 0 < project_size <= mill_project.LIMIT
             and len(raw) == data_end + len(_ZERO_DIGEST), message)
    checksum = raw[data_end:]
    _require(sha256(memoryview(raw)[:data_end]).digest() == checksum, message)
    data = raw[path_end:data_end]
    status = _STATES[state]
    if status == "editing":
        _require(path_size == 0 and attempted == _ZERO_DIGEST, message)
        destination = digest = None
    else:
        try:
            name = raw[_HEADER.size:path_end].decode("utf-8")
        except UnicodeError:
            raise RecoveryError(message) from None
        destination = _target_path(root, name)
        digest = attempted.hex()
        _require(status != "pending" or sha256(data).digest() == attempted, message)
    _validate_project(data)
    # The frame checksum includes the fresh nonce. The stat stamp catches replacement
    # even when a different file contains byte-for-byte identical journal data.
    identity = repr((*_identity(os.fstat(fd)), *_stamp(info))).encode("ascii")
    token = sha256(identity + b"\0" + os.fsencode(root) + b"\0" + checksum).hexdigest()
    return Draft(slot, token, data, status, destination, digest)


def _slot_name(slot):
    _require(type(slot) is str and _SLOT.fullmatch(slot), "Choose a valid draft slot.")
    return slot + _SUFFIX


def _recover(root, fd, slot):
    name = _slot_name(slot)
    raw, info = _read_private(fd, name)
    draft = _decode(root, fd, slot, raw, info)
    _require(_stamp(_entry(fd, name)) == _stamp(info),
             "The recovery record changed during validation.")
    return draft


def _current(root, fd, draft):
    message = "The draft revision changed. Reopen it before retrying."
    _require(type(draft) is Draft and type(draft.token) is str and type(draft.data) is bytes
             and type(draft.status) is str and type(draft.destination) in (type(root), type(None))
             and type(draft.attempted_sha256) in (str, type(None)), message)
    current = _recover(root, fd, draft.slot)
    _require(current == draft, message)
    return current


def _exclusive_install(fd, source, destination):
    # macOS exclusive rename keeps the installed journal single-link even after a crash.
    try:
        rename = ctypes.CDLL(None, use_errno=True).renameatx_np
    except AttributeError:
        raise RecoveryError("Exclusive recovery installation is unavailable.") from None
    rename.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
    rename.restype = ctypes.c_int
    rename_excl = 0x00000004
    if rename(fd, os.fsencode(source), fd, os.fsencode(destination), rename_excl):
        raise OSError(ctypes.get_errno(), "Exclusive recovery installation failed.")


@contextmanager
def _stage(fd, name, raw):
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    handle = os.open(name, flags, 0o600, dir_fd=fd)
    with os.fdopen(handle, "wb") as stream:
        created = _identity(os.fstat(handle))
        try:
            os.fchmod(handle, 0o600)
            stream.write(raw)
            stream.flush()
            os.fsync(handle)
            readback, info = _read_private(fd, name)
            _require(readback == raw and _identity(info) == created,
                     "The staged recovery record changed before commit.")
            yield info
        finally:
            try:
                candidate = _entry(fd, name)
            except FileNotFoundError:
                pass
            else:
                if (_identity(candidate) == created and stat.S_ISREG(candidate.st_mode)
                        and candidate.st_uid == os.geteuid() and candidate.st_nlink == 1):
                    os.unlink(name, dir_fd=fd)


def _commit(root, fd, data, status, destination=None, attempted=None, previous=None):
    slot = token_hex(16) if previous is None else previous.slot
    name = _slot_name(slot)
    nonce = token_hex(16)
    stage = f".mill-stage-{nonce}"
    raw = _encode(slot, nonce, data, status, destination, attempted)
    with _stage(fd, stage, raw) as staged:
        _check_root(root, fd)
        if previous is not None:
            _current(root, fd, previous)
        _require(_stamp(_entry(fd, stage)) == _stamp(staged),
                 "The staged recovery record changed before commit.")
        if previous is None:
            _exclusive_install(fd, stage, name)
        else:
            os.replace(stage, name, src_dir_fd=fd, dst_dir_fd=fd)
        synced = True
        try:
            os.fsync(fd)
        except OSError:
            synced = False
        _check_root(root, fd)
        readback, info = _read_private(fd, name)
        _require(readback == raw and _identity(info) == _identity(staged),
                 "Recovery commit could not be verified. Reopen the draft before retrying.")
        installed = _decode(root, fd, slot, readback, info)
        if not synced:
            raise SyncUnconfirmed(installed)
        return installed


def checkpoint(root, data, *, previous=None) -> Draft:
    """Commit an applied revision in a new or explicitly identified slot."""
    _validate_project(data)
    with _locked(root) as (root, fd):
        if previous is None:
            return _commit(root, fd, data, "editing")
        current = _current(root, fd, previous)
        _require(current.status != "pending", "Check the pending save before applying edits.")
        return _commit(root, fd, data, current.status, current.destination,
                       current.attempted_sha256, previous=current)


def scan(root) -> tuple[tuple[str, ...], int]:
    """List valid journals and count unavailable records without reading a destination."""
    slots = []
    unavailable = 0
    with _locked(root) as (root, fd), os.scandir(fd) as entries:
        for entry in entries:
            slot = entry.name.removesuffix(_SUFFIX)
            if slot == entry.name or not _SLOT.fullmatch(slot):
                continue
            try:
                _recover(root, fd, slot)
            except (OSError, RecoveryError):
                unavailable += 1
            else:
                slots.append(slot)
        _check_root(root, fd)
    return tuple(sorted(slots)), unavailable


def recover(root, slot) -> Draft:
    """Reopen the verified journal for a single slot."""
    with _locked(root) as (root, fd):
        draft = _recover(root, fd, slot)
        _check_root(root, fd)
        return draft


def queue(root, draft, destination) -> Draft:
    """Persist intent to publish these exact bytes before a separate save."""
    with _locked(root) as (root, fd):
        current = _current(root, fd, draft)
        _require(current.status != "pending", "Check the pending save before starting another.")
        target = _target_path(root, destination)
        return _commit(root, fd, current.data, "pending", target,
                       sha256(current.data).hexdigest(), previous=current)


def _observed(target, parent_stamp, entry_stamp):
    try:
        with _directory(target.parent) as fd:
            if _stamp(os.fstat(fd)) != parent_stamp:
                return False
            try:
                current = _stamp(_entry(fd, target.name))
            except FileNotFoundError:
                current = None
            return current == entry_stamp and _stamp(os.fstat(fd)) == parent_stamp
    except OSError:
        return False


def _probe(target, data, attempted):
    """Read an explicitly authorized destination once, within the project bound."""
    try:
        with _directory(target.parent) as fd:
            parent = _stamp(os.fstat(fd))
            try:
                before = _entry(fd, target.name)
            except FileNotFoundError:
                before = None
            if before is None:
                stamp = None
                outcome = "absent"
            else:
                if not stat.S_ISREG(before.st_mode):
                    return "uncertain", None
                stamp = _stamp(before)
                handle = os.open(target.name, _READ_FLAGS, dir_fd=fd)
                with os.fdopen(handle, "rb") as stream:
                    if _stamp(os.fstat(handle)) != stamp:
                        return "uncertain", None
                    size_matches = before.st_size == len(data)
                    read_size = len(data) if size_matches else min(1, before.st_size)
                    observed = stream.read(read_size + 1 if size_matches else max(1, read_size))
                    if len(observed) != read_size or _stamp(os.fstat(handle)) != stamp:
                        return "uncertain", None
                outcome = ("exact" if size_matches and observed == data
                           and sha256(observed).hexdigest() == attempted else "conflict")
            if _stamp(os.fstat(fd)) != parent or not _observed(target, parent, stamp):
                return "uncertain", None
            return outcome, (parent, stamp)
    except OSError:
        return "uncertain", None


def _retire(root, fd, draft, *, observation=None):
    _check_root(root, fd)
    current = _current(root, fd, draft)
    if observation is not None and not _observed(current.destination, *observation):
        return False
    name = _slot_name(current.slot)
    os.unlink(name, dir_fd=fd)
    synced = True
    try:
        os.fsync(fd)
    except OSError:
        synced = False
    _check_root(root, fd)
    try:
        _entry(fd, name)
    except FileNotFoundError:
        if not synced:
            raise CleanupUnconfirmed("Draft cleanup was visible but synchronization failed.") from None
        return True
    raise RecoveryError("Recovery removal could not be verified. Reopen the draft before retrying.")


def reconcile(root, draft, destination) -> tuple[str, Draft | None]:
    """Check one independently authorized path and record a conclusive outcome."""
    with _locked(root) as (root, fd):
        current = _current(root, fd, draft)
        target = _target_path(root, destination)
        _require(current.status == "pending" and target == current.destination,
                 "Check the exact destination of the current pending save.")
        outcome, observation = _probe(target, current.data, current.attempted_sha256)
        if outcome == "uncertain":
            return outcome, current
        if outcome == "exact":
            if _retire(root, fd, current, observation=observation):
                return outcome, None
            return "uncertain", current
        return outcome, _commit(root, fd, current.data, outcome, target,
                                current.attempted_sha256, previous=current)


def discard(root, draft) -> None:
    """Explicitly remove only the currently verified draft."""
    with _locked(root) as (root, fd):
        _retire(root, fd, draft)

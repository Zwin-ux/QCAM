"""Bounded in-memory document intake and editing for the Virtual Mill study."""

from codecs import BOM_UTF8
from dataclasses import dataclass
from hashlib import sha256
from itertools import count
import os
import re
import stat
from threading import Lock


MAX_BYTES = 1 << 20
MAX_LINES = 50_000
_HISTORY_LIMIT = 8
_LINE_END = re.compile(rb"\r\n|\r|\n")
_BINARY_CONTROL = re.compile(rb"[\x01-\x08\x0b\x0c\x0e-\x1f\x7f]")
_revisions = count(1)


class Refused(ValueError):
    """The requested operation could not be applied to the document."""


@dataclass(frozen=True, slots=True)
class Line:
    start: int
    end: int
    ending: bytes


@dataclass(frozen=True, slots=True)
class Snapshot:
    data: bytes
    digest: str
    encoding: str
    lines: tuple[Line, ...]


def _snapshot(data: bytes) -> Snapshot:
    if not data:
        raise Refused("Document is empty.")
    if len(data) > MAX_BYTES:
        raise Refused(f"Document exceeds the {MAX_BYTES}-byte limit.")
    if data.startswith(BOM_UTF8) or b"\0" in data:
        raise Refused("Document must use UTF-8 without a byte order mark or NUL bytes.")
    if _BINARY_CONTROL.search(data):
        raise Refused("Document contains an unsupported control character.")
    try:
        data.decode("utf-8", errors="strict")
    except UnicodeDecodeError as exc:
        raise Refused("Document must use valid UTF-8.") from exc

    lines = []
    start = 0
    for match in _LINE_END.finditer(data):
        if len(lines) == MAX_LINES:
            raise Refused(f"Document exceeds the {MAX_LINES}-line limit.")
        lines.append(Line(start, match.start(), match.group()))
        start = match.end()
    if start < len(data):
        if len(lines) == MAX_LINES:
            raise Refused(f"Document exceeds the {MAX_LINES}-line limit.")
        lines.append(Line(start, len(data), b""))
    return Snapshot(data, sha256(data).hexdigest(), "utf-8", tuple(lines))


def _identity(details: os.stat_result) -> tuple[int, ...]:
    return (
        details.st_dev, details.st_ino, details.st_mode, details.st_size,
        details.st_mtime_ns, details.st_ctime_ns,
    )


def _read_source(path) -> bytes:
    try:
        path = os.fspath(path)
        requested = os.stat(path, follow_symlinks=False)
    except (OSError, TypeError, ValueError) as exc:
        raise Refused("Cannot inspect the source file.") from exc
    # Avoid opening known FIFOs or devices. Recheck the opened descriptor before any read.
    if not stat.S_ISREG(requested.st_mode):
        raise Refused("Source must be a regular file, excluding symlinks.")
    if requested.st_size > MAX_BYTES:
        raise Refused(f"Source is {requested.st_size} bytes. The limit is {MAX_BYTES} bytes.")
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_NOCTTY)
    except OSError as exc:
        raise Refused("Cannot open source as a regular file without following a symlink.") from exc

    try:
        try:
            before = os.fstat(descriptor)
            if _identity(before) != _identity(requested):
                raise Refused("Source changed before it could be read.")
            with os.fdopen(descriptor, "rb", closefd=False) as source:
                data = source.read(before.st_size + 1)
            after = os.fstat(descriptor)
            entry = os.stat(path, follow_symlinks=False)
            if len(data) != before.st_size or not _identity(before) == _identity(after) == _identity(entry):
                raise Refused("Source changed while it was being read.")
        finally:
            os.close(descriptor)
    except OSError as exc:
        raise Refused("Cannot read or verify source file.") from exc
    return data


class Session:
    def __init__(self):
        self._lock = Lock()
        self._original = None
        self._working = None
        self._revision = None
        self._selection = None
        self._undo = []
        self._redo = []

    @classmethod
    def restore(cls, original: bytes, working: bytes):
        """Prepare an independent one-line-edit session before replacing any open draft."""
        if type(original) is not bytes or type(working) is not bytes:
            raise Refused("Choose a review with two embedded programs.")
        before = _snapshot(original)
        after = before if original == working else _snapshot(working)
        if (len(before.lines) != len(after.lines)
                or any(a.ending != b.ending for a, b in zip(before.lines, after.lines))):
            raise Refused("The two copies need matching physical lines and line endings.")
        restored = cls()
        restored._original = before
        restored._activate(after)
        return restored

    @property
    def original(self) -> Snapshot | None:
        return self._original

    @property
    def working(self) -> Snapshot | None:
        return self._working

    @property
    def revision(self) -> int | None:
        return self._revision

    @property
    def selection(self) -> int | None:
        return self._selection

    def _current(self, revision) -> Snapshot:
        if self._working is None:
            raise Refused("No document is open.")
        if type(revision) is not int or revision != self._revision:
            raise Refused("Document revision is stale.")
        return self._working

    def _activate(self, snapshot: Snapshot) -> None:
        self._working = snapshot
        self._selection = None
        self._revision = next(_revisions)

    def open(self, path) -> None:
        with self._lock:
            snapshot = _snapshot(_read_source(path))
            self._original = snapshot
            self._undo.clear()
            self._redo.clear()
            self._activate(snapshot)

    def select(self, revision: int, line: int) -> None:
        with self._lock:
            working = self._current(revision)
            if type(line) is not int or not 1 <= line <= len(working.lines):
                raise Refused("Line is outside the document.")
            self._selection = line

    def replace(self, revision: int, start: int, end: int, text: str) -> None:
        with self._lock:
            working = self._current(revision)
            data = working.data
            if type(start) is not int or type(end) is not int or not 0 <= start <= end <= len(data):
                raise Refused("Edit range is outside the document.")
            if any(offset < len(data) and 0x80 <= data[offset] <= 0xBF for offset in (start, end)):
                raise Refused("Edit range splits a UTF-8 character.")
            if type(text) is not str:
                raise Refused("Replacement must be text.")
            available = MAX_BYTES - (len(data) - (end - start))
            if len(text) > available:
                raise Refused(f"Edit exceeds the {MAX_BYTES}-byte limit.")
            try:
                replacement = text.encode("utf-8", errors="strict")
            except UnicodeEncodeError as exc:
                raise Refused("Replacement must use valid UTF-8.") from exc
            if len(replacement) > available:
                raise Refused(f"Edit exceeds the {MAX_BYTES}-byte limit.")
            if replacement == data[start:end]:
                return

            snapshot = _snapshot(data[:start] + replacement + data[end:])
            self._undo.append(working)
            if len(self._undo) > _HISTORY_LIMIT:
                del self._undo[0]
            self._redo.clear()
            self._activate(snapshot)

    def undo(self, revision: int) -> None:
        with self._lock:
            working = self._current(revision)
            if not self._undo:
                raise Refused("No edit is available to undo.")
            self._redo.append(working)
            self._activate(self._undo.pop())

    def redo(self, revision: int) -> None:
        with self._lock:
            working = self._current(revision)
            if not self._redo:
                raise Refused("No edit is available to redo.")
            self._undo.append(working)
            self._activate(self._redo.pop())

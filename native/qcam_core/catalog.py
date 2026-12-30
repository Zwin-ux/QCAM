"""Append-only descriptive catalog. A receipt owns one frozen item, never a live lookup."""
from __future__ import annotations

from dataclasses import asdict, dataclass, replace
import json
import os
from pathlib import Path
import re
import unicodedata
from uuid import uuid4

from . import setup_project as core

SCHEMA = "qcam.catalog/1"
SNAPSHOT = "qcam.catalog-item/1"
LIMIT = 8 << 20
MAX_EVENTS = 10000
CATEGORIES = ("Accessory", "Assembly", "Component", "Material", "Organizer", "Other")
UNITS = ("pieces", "sets", "sheets", "mm", "cm", "m", "g", "kg", "mL", "L")


class CatalogError(core.SetupError):
    def __init__(self, message, field=None):
        super().__init__(message)
        self.field = field


class Conflict(CatalogError):
    pass


def check(condition, message="Invalid catalog record.", field=None):
    if not condition:
        raise CatalogError(message, field)


def identifier(value):
    check(type(value) is str and re.fullmatch(r"[0-9a-f]{32}", value), "Invalid catalog or item ID.")
    return value


def letter(number):
    result = ""
    while number:
        number, digit = divmod(number - 1, 26)
        result = chr(65 + digit) + result
    return result


@dataclass(frozen=True)
class Details:
    name: str
    reference: str
    category: str
    description: str
    quantity: str | None
    units: str | None

    def __post_init__(self):
        for key, title, limit in (("name", "Name", 100), ("reference", "Item reference", 60),
                                  ("description", "Description", 1000)):
            value = getattr(self, key)
            check(type(value) is str and len(value) <= limit,
                  f"{title} must be text up to {limit} characters.", key)
            check(key != "name" or value, "Enter an item name.", key)
            check(value == value.strip(), f"Remove surrounding spaces from {title.lower()}.", key)
            check(not any(unicodedata.category(c).startswith("C") and
                          not (c == "\n" and key == "description") for c in value),
                  f"Remove control characters from {title.lower()}.", key)
        check(type(self.category) is str and self.category in CATEGORIES, "Choose a category.", "category")
        check(self.units is None or (type(self.units) is str and self.units in UNITS),
              "Choose a listed unit.", "units")
        q = self.quantity
        if q is not None:
            check(type(q) is str and re.fullmatch(r"(0|[1-9][0-9]{0,8})(\.[0-9]{1,6})?", q),
                  "Use a nonnegative number with up to 9 digits and 6 decimal places.", "quantity")
            check(self.units is not None, "Select a unit for this quantity.", "units")
            check(self.units not in ("pieces", "sets", "sheets") or "." not in q,
                  "Pieces, sets and sheets use whole numbers.", "quantity")

    @property
    def amount(self):
        if self.quantity is None:
            return "Unknown" + ("  ·  " + self.units if self.units else "")
        unit = self.units
        if self.quantity == "1" and unit in ("pieces", "sets", "sheets"):
            unit = unit[:-1]
        return self.quantity + " " + unit


@dataclass(frozen=True)
class Snapshot:
    catalog_id: str
    item_id: str
    version: int
    details: Details

    def __post_init__(self):
        identifier(self.catalog_id)
        identifier(self.item_id)
        check(type(self.version) is int and 1 <= self.version <= MAX_EVENTS)
        check(isinstance(self.details, Details))

    @property
    def revision(self):
        return letter(self.version)

    def record(self):
        return dict(schema=SNAPSHOT, **asdict(self), revision=self.revision)

    @property
    def sha256(self):
        return core.digest(core._json(self.record()))

    @classmethod
    def restore(cls, record):
        try:
            snap = cls(record["catalog_id"], record["item_id"], record["version"],
                       Details(**record["details"]))
            check(snap.record() == record, "Invalid item revision.")
            return snap
        except (TypeError, KeyError):
            raise CatalogError("Incomplete item snapshot.") from None


@dataclass(frozen=True)
class Entry:
    history: tuple[Snapshot, ...]
    archived: bool = False

    @property
    def current(self):
        return self.history[-1]


@dataclass(frozen=True)
class Change:
    item_id: str
    action: str
    details: Details | None = None


@dataclass(frozen=True)
class Catalog:
    catalog_id: str
    changes: tuple[Change, ...] = ()

    @classmethod
    def new(cls):
        return cls(uuid4().hex)

    def entries(self):
        identifier(self.catalog_id)
        check(type(self.changes) is tuple and len(self.changes) <= MAX_EVENTS,
              "Catalog exceeds the 10,000 change limit.")
        items, refs = {}, {}
        for event in self.changes:
            check(type(event) is Change)
            key = identifier(event.item_id)
            old = items.get(key)
            if event.action in ("archive", "restore"):
                check(old and old.archived == (event.action == "restore") and event.details is None,
                      "Invalid archive or restore request.")
                items[key] = replace(old, archived=not old.archived)
                continue
            check(event.action == ("edit" if old else "create") and isinstance(event.details, Details))
            check(not old or not old.archived, "Restore the item before editing.")
            check(not old or event.details != old.current.details, "No changes to save.")
            history = old.history if old else ()
            item = Snapshot(self.catalog_id, key, len(history) + 1, event.details)
            if old and old.current.details.reference:
                del refs[old.current.details.reference.casefold()]
            ref = event.details.reference.casefold()
            if ref:
                check(ref not in refs, "Item reference is already used in this catalog.", "reference")
                refs[ref] = key
            items[key] = Entry(history + (item,))
        return items

    def change(self, action, item_id=None, details=None):
        if action == "create":
            check(item_id is None)
            item_id = uuid4().hex
        result = replace(self, changes=self.changes + (Change(item_id, action, details),))
        result.entries()
        return result

    def snapshot(self, item_id, version):
        item = self.entries().get(item_id)
        check(item and not item.archived, "Select an active catalog item.")
        check(type(version) is int and item.current.version == version,
              "Select the current revision to create a new link.")
        return item.current


def encode(catalog):
    catalog.entries()
    payload = dict(schema=SCHEMA, **asdict(catalog))
    data = core._json(dict(payload=payload, sha256=core.digest(core._json(payload)))) + b"\n"
    check(len(data) <= LIMIT, "Catalog exceeds the 8 MiB storage limit.")
    return data


def decode(raw):
    try:
        check(type(raw) is bytes and 0 < len(raw) <= LIMIT)
        envelope = json.loads(raw.decode("utf-8"), object_pairs_hook=core._unique)
        payload = envelope["payload"]
        check(payload["schema"] == SCHEMA and type(payload["changes"]) is list
              and len(payload["changes"]) <= MAX_EVENTS)
        check(core.digest(core._json(payload)) == envelope["sha256"], "Catalog checksum mismatch.")
        changes = tuple(Change(row["item_id"], row["action"],
                               Details(**row["details"]) if row["details"] is not None else None)
                        for row in payload["changes"])
        result = Catalog(payload["catalog_id"], changes)
        check(encode(result) == raw, "Unexpected catalog fields or formatting.")
        return result
    except CatalogError:
        raise
    except (ValueError, KeyError, TypeError, RecursionError, OverflowError, ArithmeticError):
        raise CatalogError("Invalid or incomplete catalog.") from None


def load(path):
    raw = core.read_bounded(path, LIMIT)
    book = decode(raw)
    check(core.read_bounded(path, LIMIT) == raw, "Catalog changed while opening. Try again.")
    return book, core.digest(raw)


def current(path, stamp):
    try:
        raw = core.read_bounded(path, LIMIT)
    except (OSError, core.SetupError):
        raise Conflict("The catalog is missing or unreadable. Reopen it or save a copy.") from None
    if core.digest(raw) != stamp:
        raise Conflict("The catalog changed on disk. Reopen it or save your edits as a copy.")
    return raw


def save(path, book, expected=None):
    """An ordinary save still has authority to add just one event."""
    return _publish(path,book,expected,1)


def save_batch(path, previous, events, expected):
    """Append an explicit CSV batch without rewriting or deleting any prior event."""
    check(type(events) is tuple and events and len(events) <= MAX_EVENTS, "No selected changes.")
    check(all(type(e) is Change and e.action in ("create","edit") for e in events)
          and len({e.item_id for e in events}) == len(events),
          "A CSV batch can create or revise each item only once.")
    check((expected is not None) or not previous.changes,"Reopen the current catalog before importing.")
    candidate = replace(previous, changes=previous.changes+events)
    return candidate, _publish(path,candidate,expected,len(events))


def _publish(path,book,expected,count):
    """Serialize cooperating updates on the opened inode, then recheck at atomic publication."""
    path = Path(path)
    check(path.suffix.lower() == ".qcatalog", "Choose a .qcatalog filename.")
    check(not path.resolve().is_relative_to(Path(__file__).resolve().parents[1]),
          "Choose a folder outside the application.")
    data = encode(book)
    if expected is None:
        return core._write_snapshot(path, data, None, LIMIT)
    # This candidate targets macOS and Linux local files. Never fall back to unlocked updates.
    try:
        import fcntl
    except ImportError:
        raise CatalogError("File locking is unavailable. Save a new copy.") from None
    current(path, expected)
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    except OSError:
        raise Conflict("Cannot lock this catalog. Open it again or save a copy.") from None
    with os.fdopen(descriptor, "rb"):
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if not os.path.samestat(os.fstat(descriptor), path.lstat()):
                raise Conflict("Catalog replaced. Reopen or save a copy.")
        except OSError:
            raise Conflict("Another writer has this catalog. Retry or save a copy.") from None
        previous = decode(current(path, expected))
        check(previous.catalog_id == book.catalog_id and len(previous.changes)+count == len(book.changes)
              and previous.changes == book.changes[:-count],
              "Updates must keep all previous revisions and append only the requested changes.")
        try:
            return core._write_snapshot(path, data, expected, LIMIT)
        except core.SetupError:
            raise Conflict("The catalog changed during save. Reopen or save a copy.") from None

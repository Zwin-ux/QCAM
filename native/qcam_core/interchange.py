"""Explicit local CSV inventory import. No dialect, category or unit inference.

mapping = {"library_id": "inventory", "revision": "A", "units": "mm",
           "columns": {"id":"Key", "number":"No", "label":"Name",
                       "category":"Group", "nominal_diameter":"Size"},
           "categories": {"Ring":"hole"}}

Columns are exact headers or zero-based indices. holder_label is optional.
The units entry is the caller's explicit mm/in choice. Confirm the returned
source_sha256 and mapping_sha256 together before applying normalized_bytes.
Logical records are numbered from 2 (header = 1), including quoted newlines.
"""
from __future__ import annotations

import csv
from dataclasses import dataclass
import hashlib
import io
import json

from . import library_review as lr

MAX_BYTES = 1 << 20
MAX_ROWS = 1000
MAX_COLUMNS = 64
REQUIRED = ("id", "number", "label", "category", "nominal_diameter")
KINDS = ("slot", "pocket", "hole")


class InterchangeError(ValueError):
    def __init__(self, message, omissions=()):
        super().__init__(message)
        self.omissions = tuple(omissions)


class _Record:
    __slots__ = ()

    def __getitem__(self, name):
        if name not in self.__dataclass_fields__:
            raise KeyError(name)
        return getattr(self, name)


@dataclass(frozen=True, slots=True)
class CsvPreview(_Record):
    headers: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]
    source_sha256: str


@dataclass(frozen=True, slots=True)
class Omission(_Record):
    row: int
    reason: str


@dataclass(frozen=True, slots=True)
class MappedInventory(_Record):
    accepted_rows: tuple[int, ...]
    omissions: tuple[Omission, ...]
    source_sha256: str
    mapping_sha256: str
    normalized_bytes: bytes
    normalized_sha256: str

    def matches(self, source_sha256, mapping_sha256):
        return (self.source_sha256, self.mapping_sha256) == (source_sha256, mapping_sha256)


def _check(ok, message):
    if not ok:
        raise InterchangeError(message)


def _hash(data):
    return hashlib.sha256(data).hexdigest()


def _json(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":"), allow_nan=False).encode("utf-8")


def _text(value):
    # All cells are inert, including columns discarded by the mapping.
    _check(type(value) is str and not value.lstrip().startswith(("=", "+", "-", "@"))
           and not any(c in value for c in "/\\:<>@") and ".." not in value
           and "www." not in value.lower()
           and all(c.isprintable() or c in "\r\n" for c in value),
           "Use plain inventory text without formulas, paths or links.")


def _quotes(text, delimiter=","):
    # csv.reader(strict=True) still accepts quotes halfway into bare cells.
    # Check boundaries before allocating a row, including delimiter floods.
    quoted, start, columns = False, True, 1
    for char in text:
        if char == '"':
            _check(quoted or start, "Malformed CSV quote.")
            quoted = not quoted
            start = True  # Next quote may be the second half of a doubled quote.
        elif not quoted:
            start = char in (delimiter, "\r", "\n")
            if char == delimiter:
                columns += 1
                _check(columns <= MAX_COLUMNS, "CSV exceeds 64 columns.")
            elif char in "\r\n":
                columns = 1
    _check(not quoted, "Unclosed CSV quote.")


def preview_csv(data: bytes) -> CsvPreview:
    _check(type(data) is bytes and 0 < len(data) <= MAX_BYTES,
           "Supply a nonempty CSV up to 1 MiB.")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeError:
        raise InterchangeError("Expected UTF-8 inventory CSV.") from None
    _quotes(text)
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=",", strict=True)
    try:
        headers = tuple(next(reader, ()))
        _check(headers and all(h and h == h.strip() for h in headers),
               "Use nonempty headers without outer whitespace.")
        for h in headers:
            _text(h)
            _check(h.isprintable(), "Invalid column heading.")
        _check(len(set(headers)) == len(headers), "Duplicate column heading.")
        rows = []
        for pos, row in enumerate(reader, 2):
            _check(pos <= MAX_ROWS + 1, "CSV exceeds 1,000 data rows.")
            _check(len(row) == len(headers), f"Wrong column count at record {pos}.")
            for cell in row:
                _text(cell)
            rows.append(tuple(row))
    except csv.Error:
        raise InterchangeError("Malformed or oversized CSV field.") from None
    _check(rows, "Expected at least one inventory record.")
    return CsvPreview(headers, tuple(rows), _hash(data))


def _mapping(preview, mapping):
    _check(type(mapping) is dict and mapping.keys() ==
           {"library_id", "revision", "units", "columns", "categories"},
           "Declare library ID, revision, units, columns and categories.")
    _check(mapping["units"] in ("mm", "in"), "Choose mm or in explicitly.")
    for field in ("library_id", "revision"):
        value = mapping[field]
        _text(value)
        _check(value and value.strip() == value and value.isprintable() and len(value) <= 128,
               "Declare library ID and revision.")
    columns = mapping["columns"]
    _check(type(columns) is dict and set(REQUIRED) <= columns.keys()
           <= set(REQUIRED) | {"holder_label"}, "Choose every required inventory column.")
    selected = {}
    for field, name in columns.items():
        if field == "holder_label" and name is None:
            continue
        if type(name) is int and 0 <= name < len(preview.headers):
            name = preview.headers[name]
        _check(type(name) is str and name in preview.headers, "Unknown inventory column.")
        selected[field] = name
    _check(len(set(selected.values())) == len(selected), "Choose distinct inventory columns.")
    tags = mapping["categories"]
    _check(type(tags) is dict and len(tags) <= MAX_ROWS, "Expected explicit category choices.")
    category_column = preview.headers.index(selected["category"])
    choices = {row[category_column] for row in preview.rows}
    for name, kind in tags.items():
        _check(type(name) is str and name.strip() and name in choices and kind in KINDS,
               "Choose a present category and a supported local tag.")
    return dict(mapping, columns=selected, categories=dict(tags))


def map_inventory(data: bytes, mapping: dict) -> MappedInventory:
    """Stage a candidate. Missing values and unmapped categories are omissions.

    Invalid mapped records, duplicate nonempty IDs (even omitted ones) and
    empty usable sets fail closed. No-usable-record errors carry omissions.
    """
    preview = preview_csv(data)
    config = _mapping(preview, mapping)
    indices = {k: preview.headers.index(h) for k, h in config["columns"].items()}
    seen, tools, accepted, omissions = set(), [], [], []
    for pos, cells in enumerate(preview.rows, 2):
        row = {k: cells[i] for k, i in indices.items()}
        uid = row["id"]
        if uid.strip():
            _check(uid == uid.strip() and uid not in seen,
                   f"Duplicate or padded inventory ID at record {pos}.")
            seen.add(uid)
        missing = [k for k in REQUIRED if not row[k].strip()]
        category = row.pop("category")
        kind = config["categories"].get(category)
        if missing or kind is None:
            reason = "Missing " + ", ".join(missing) if missing else "Unmapped category"
            omissions.append(Omission(pos, reason))
            continue
        if not row.get("holder_label", "").strip():
            row.pop("holder_label", None)
        row["kind"] = kind
        # Preserve display numbers, leading zeros and exact decimal strings.
        tools.append(row)
        accepted.append(pos)
    if not tools:
        raise InterchangeError("No mapped inventory records.", omissions)
    raw = _json(dict(schema=lr.SCHEMA, library_id=config["library_id"],
                     revision=config["revision"], units=config["units"], tools=tools))
    try:
        library = lr.read_library(raw)
    except lr.LibraryError as exc:
        raise InterchangeError(str(exc), omissions) from None
    _check(not library.skipped, "Unexpected library omission.")
    return MappedInventory(tuple(accepted), tuple(omissions), preview.source_sha256,
                           _hash(_json(config)), raw, library.raw_sha256)

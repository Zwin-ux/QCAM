"""Offline dimensional correspondence only. Never infer suitability from a link.

Snapshots in memory are chronological dicts with origin and library. Bindings
use setup, category, row_id, library_sha256 and state. Pass part= to impact and
decode_plan for feature deltas. A bare ReviewIndex lacks feature dimensions.
"""
from __future__ import annotations

import base64
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
import hashlib
import json
import re
from types import MappingProxyType
from typing import Mapping

from .part_review import ReviewError, decode_review, encode_review, evaluate, index_part

MAX_LIBRARY = 1 << 20
MAX_PLAN = 4 << 20
CATEGORIES = ("inspect dimensions", "compare record", "revisit fixture")
SCHEMA = "qcam.tool-library/1"
PLAN_SCHEMA = "qcam.library-review/1"


class LibraryError(ReviewError):
    pass


def _check(ok, message="Invalid local library or review structure."):
    if not ok:
        raise LibraryError(message)


@dataclass(frozen=True, slots=True)
class Row:
    id: str
    number: int | str
    label: str
    kind: str
    nominal_mm: Decimal
    holder_label: str | None
    duplicate_number: bool


@dataclass(frozen=True, slots=True)
class Library:
    library_id: str
    revision: str
    units: str
    raw_sha256: str
    rows: Mapping[str, Row]
    skipped: tuple
    raw: bytes = field(repr=False)


def _unique(pairs):
    result = {}
    for name, value in pairs:
        _check(name not in result, "Duplicate JSON key.")
        result[name] = value
    return result


def _invalid(_):
    raise LibraryError("Nonfinite number.")


def _load(data, limit):
    _check(type(data) is bytes and len(data) <= limit, f"Expected at most {limit >> 20} MiB.")
    try:
        return json.loads(data.decode("utf-8"), object_pairs_hook=_unique,
                          parse_constant=_invalid, parse_float=Decimal if limit == MAX_LIBRARY else float)
    except LibraryError:
        raise
    except (ValueError, RecursionError, InvalidOperation, OverflowError):
        raise LibraryError("Invalid UTF-8 JSON.") from None


def _dump(value):
    try:
        return json.dumps(value, allow_nan=False, sort_keys=True, separators=(",", ":"),
                          ensure_ascii=False).encode()
    except (ValueError, TypeError, RecursionError, OverflowError):
        raise LibraryError("Invalid review JSON.") from None


def _fields(obj, keys):
    _check(type(obj) is dict and obj.keys() == set(keys.split()))


def _plain(value):
    _check(type(value) is str and 0 < len(value) <= 128 and value.strip() == value
           and value.isprintable() and not any(c in value for c in "/\\:<>@")
           and ".." not in value and "www." not in value.lower(),
           "Use short plain text without paths or links.")
    return value


def _id(value):
    _check(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", _plain(value)), "Invalid stable ID.")
    return value


def _mm(value, units):
    _check(type(value) in (Decimal, int, str), "Expected a positive decimal.")
    if type(value) is str:
        _check(re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", value) and len(value) <= 128)
    d = Decimal(value)
    _check(d.is_finite() and d > 0 and -100 <= d.adjusted() <= 100
           and len(d.as_tuple().digits) <= 128, "Invalid or excessive nominal dimension.")
    if units == "mm":
        return d
    # Integer coefficient multiplication avoids dependence on ambient precision.
    _, digits, exponent = d.as_tuple()
    coefficient = int("".join(map(str, digits))) * 254
    return Decimal((0, tuple(map(int, str(coefficient))), exponent - 1))


def read_library(data: bytes) -> Library:
    doc = _load(data, MAX_LIBRARY)
    _fields(doc, "schema library_id revision units tools")
    _check(doc["schema"] == SCHEMA, "Unknown library version.")
    lineage, revision = _id(doc["library_id"]), _plain(doc["revision"])
    units, tools = doc["units"], doc["tools"]
    _check(units in ("mm", "in"), "Unknown library units.")
    _check(type(tools) is list and len(tools) <= 1000, "Expected at most 1,000 records.")
    required = {"id", "number", "label", "kind", "nominal_diameter"}
    seen, accepted, skipped = set(), [], []
    for pos, row in enumerate(tools, 1):
        _check(type(row) is dict and row.keys() <= required | {"holder_label"})
        missing = sorted(k for k in required if row.get(k) in (None, ""))
        uid = row.get("id")
        if "id" not in missing:
            _check(_id(uid) not in seen, "Duplicate record ID.")
            seen.add(uid)
        number = row.get("number")
        if "number" not in missing and type(number) is not int:
            _plain(number)
        if type(number) is int:
            _check(len(str(number)) <= 128)
        for k in ("label", "kind", "holder_label"):
            if k in row and k not in missing:
                _plain(row[k])
        if "nominal_diameter" not in missing:
            mm = _mm(row["nominal_diameter"], units)
        if missing or row["kind"] not in ("slot", "hole", "pocket"):
            reason = "Missing " + ", ".join(missing) if missing else "Unsupported category"
            skipped.append(MappingProxyType(dict(position=pos, id=uid, reason=reason)))
            continue
        accepted.append((uid, number, row["label"], row["kind"], mm, row.get("holder_label")))
    _check(accepted, "No usable local records.")
    counts = Counter(str(r[1]) for r in accepted)
    rows = {r[0]: Row(*r, counts[str(r[1])] > 1) for r in accepted}
    return Library(lineage, revision, units, hashlib.sha256(data).hexdigest(),
                   MappingProxyType(rows), tuple(skipped), data)


def _coverage(features, library):
    _check(len(features) * len(library.rows) <= 100000,
           "Coverage exceeds 100,000 feature × record pairs.")
    lookup = {}
    for row in library.rows.values():
        lookup.setdefault((row.kind, row.nominal_mm), []).append(row.id)
    result = {}
    for i, feature in enumerate(features):
        name = feature["kind"]
        kind = {"Slot": "slot", "Blind hole": "hole", "Through hole": "hole"}.get(name)
        value = feature.get("width" if kind == "slot" else "diameter")
        dim, ids, status = None, (), "unassessed"
        reason = "Geometry outside comparison scope." if not kind else "Dimension unavailable."
        if kind and type(value) in (int, float) and value > 0:
            dim = Decimal(str(value))
            ids = tuple(sorted(lookup.get((kind, dim), ())))
            status = "none" if not ids else "single" if len(ids) == 1 else "ambiguous"
            basis = "Slot width" if kind == "slot" else "Hole diameter only, orientation unassessed"
            reason = f"{basis} · {len(ids)} equal nominal records."
        result[f"feature:{i}"] = dict(status=status, dimension_mm=dim, row_ids=ids, reason=reason)
    return result


def coverage(part, index, library):
    _check(index_part(part, index.source_key) == index, "Part geometry changed.")
    return _coverage(part["features"], library)


def compare_libraries(before, after):
    a, b = before.rows, after.rows
    same = before.library_id == after.library_id
    shared = a.keys() & b.keys() if same else set()
    fields = ("kind", "nominal_mm", "number", "label", "holder_label")
    changes = {}
    for uid in sorted(shared):
        delta = tuple(k for k in fields if getattr(a[uid], k) != getattr(b[uid], k))
        if delta:
            changes[uid] = delta
    return dict(same_lineage=same, added=tuple(sorted(b.keys() - shared)),
                removed=tuple(sorted(a.keys() - shared)), modified=changes,
                unchanged=tuple(sorted(shared - changes.keys())))


def _bindings(steps, bindings, sources):
    _check(type(bindings) is dict and bindings.keys() <= {s["id"] for s in steps},
           "Unknown step binding.")
    for binding in bindings.values():
        _fields(binding, "setup category row_id library_sha256 state")
        _plain(binding["setup"])
        _check(binding["category"] in CATEGORIES and binding["state"] in ("pending", "reviewed"))
        uid, digest = binding["row_id"], binding["library_sha256"]
        if uid is None:
            _check(digest is None)
        else:
            _check(type(digest) is str and digest in sources and _id(uid) in sources[digest].rows,
                   "Unknown historical record or snapshot.")


def impact(index, steps, bindings, before, after, *, part=None, history=()):
    """Use history for links predating the compared pair. Deltas cover unlinked features too."""
    evaluate(index, steps, None)
    sources = {lib.raw_sha256: lib for lib in (*history, before, after)}
    _bindings(steps, bindings, sources)
    diff = compare_libraries(before, after)
    affected, lost, gained = {}, None, None
    if part is not None:
        old = coverage(part, index, before)
        new = _coverage(part["features"], after)
        lost, gained = {}, {}
        for key in old:
            a, b = set(old[key]["row_ids"]), set(new[key]["row_ids"])
            common = a & b if diff["same_lineage"] else set()
            if a - common:
                lost[key] = tuple(sorted(a - common))
            if b - common:
                gained[key] = tuple(sorted(b - common))
    cache = {before.raw_sha256: diff}
    for step in steps:
        sid = step["id"]
        link = bindings.get(sid)
        if not link or link["row_id"] is None:
            continue
        uid, digest = link["row_id"], link["library_sha256"]
        if digest == after.raw_sha256:
            continue
        if digest not in cache:
            cache[digest] = compare_libraries(sources[digest], after)
        delta = cache[digest]
        if not delta["same_lineage"]:
            affected[sid] = "Different library lineage. Relink explicitly."
        elif uid in delta["removed"]:
            affected[sid] = "Record removed or unavailable."
        elif uid in delta["modified"]:
            fields = delta["modified"][uid]
            prefix = "Dimension or kind" if {"nominal_mm", "kind"}.intersection(fields) else "Metadata"
            affected[sid] = prefix + " changed · " + ", ".join(fields)
    return dict(diff, affected=affected, lost=lost, gained=gained)


def encode_plan(index, review_state, libraries, bindings) -> bytes:
    review = json.loads(encode_review(index, review_state))
    _check(type(libraries) in (tuple, list) and libraries, "Select a library first.")
    snapshots, sources, size = [], {}, 0
    for entry in libraries:
        _fields(entry, "origin library")
        lib, origin = entry["library"], entry["origin"]
        _check(origin in ("sample", "imported") and isinstance(lib, Library))
        size += len(lib.raw)
        _check(size <= MAX_PLAN, "Plan exceeds 4 MiB.")
        verified = read_library(lib.raw)
        _check(verified == lib, "Snapshot mismatch.")
        sources[lib.raw_sha256] = verified
        snapshots.append(dict(origin=origin, raw_sha256=lib.raw_sha256,
                              data=base64.b64encode(lib.raw).decode("ascii")))
    _bindings(review["steps"], bindings, sources)
    data = _dump(dict(schema=PLAN_SCHEMA, review=review, libraries=snapshots, bindings=bindings))
    _check(len(data) <= MAX_PLAN, "Plan exceeds 4 MiB.")
    return data


def decode_plan(index, data, *, part=None):
    """Reject stored results. Without the part, unavailable coverage and deltas are None."""
    doc = _load(data, MAX_PLAN)
    _fields(doc, "schema review libraries bindings")
    _check(doc["schema"] == PLAN_SCHEMA, "Unknown plan version.")
    state = decode_review(index, _dump(doc["review"]))
    snapshots = doc["libraries"]
    _check(type(snapshots) is list and snapshots)
    entries, libs = [], []
    for item in snapshots:
        _fields(item, "origin raw_sha256 data")
        _check(item["origin"] in ("sample", "imported") and type(item["data"]) is str)
        try:
            raw = base64.b64decode(item["data"], validate=True)
        except ValueError:
            raise LibraryError("Invalid snapshot encoding.") from None
        lib = read_library(raw)
        _check(lib.raw_sha256 == item["raw_sha256"], "Snapshot digest mismatch.")
        entries.append(dict(origin=item["origin"], library=lib))
        libs.append(lib)
    current = libs[-1]
    previous = libs[-2] if len(libs) > 1 else current
    changes = impact(index, state["steps"], doc["bindings"], previous, current,
                     part=part, history=libs)
    rows = None if part is None else _coverage(part["features"], current)
    return dict(review_state=state, libraries=entries, bindings=doc["bindings"],
                impact=changes, coverage=rows)

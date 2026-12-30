"""Offline review of a validated qcam.part/1. All lengths use part-space mm.

State has steps, fixture and measurement (zero to two feature keys). The wire
format adds schema, source_key and geometry_digest. No cached result is trusted.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import hashlib
import json
import math
import re
from types import MappingProxyType

SAMPLE_KEY = "sample:e263eefcfc1f305386f76f312c45a22055a43cedf943ea38edbb5a8a03a77d63"
SCHEMA = "qcam.part-review/1"
MAX_BYTES = 256 * 1024
MAX_STEPS = 100
_GEOMETRY = ("vertices", "triangles", "edges", "faces", "features")
_STATE = {"steps", "fixture", "measurement"}


class ReviewError(ValueError):
    """A path-free user-facing review failure."""


def _check(ok, reason="Invalid part review."):
    if not ok:
        raise ReviewError(reason)


class _Record:
    __slots__ = ()

    def __getitem__(self, key):
        if key not in self.__dataclass_fields__:
            raise KeyError(key)
        return getattr(self, key)


@dataclass(frozen=True, slots=True)
class ReviewItem(_Record):
    label: str
    face_ids: tuple[int, ...]
    center_mm: tuple[float, ...] | None
    bounds_mm: tuple[float, ...] | None


@dataclass(frozen=True, slots=True)
class ReviewIndex:
    source_key: str
    geometry_digest: str
    items: Mapping[str, ReviewItem]


@dataclass(frozen=True, slots=True)
class ReviewFrame(_Record):
    step_id: str
    item_key: str
    face_ids: tuple[int, ...]
    relation: str


def _json(value):
    try:
        return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True,
                          separators=(",", ":")).encode("utf-8")
    except (TypeError, ValueError, RecursionError, OverflowError):
        raise ReviewError("Invalid review data.") from None


def _vector(value, count):
    _check(isinstance(value, (tuple, list)) and len(value) == count)
    try:
        _check(all(type(x) in (float, int) and math.isfinite(x) for x in value))
        return tuple(map(float, value))
    except OverflowError:
        raise ReviewError("Invalid coordinates.") from None


def _box(value, *, fixture=False):
    if value is None:
        return None
    box = _vector(value, 6)
    spans = [box[i+3] - box[i] for i in range(3)]
    _check(all(math.isfinite(s) and (s > 0 if fixture else s >= 0) for s in spans),
           "Fixture spans must be positive." if fixture else "Invalid face bounds.")
    return box


def _union(boxes):
    if not boxes or None in boxes:
        return None
    return tuple((min if i < 3 else max)(box[i] for box in boxes) for i in range(6))


def index_part(part, source_key) -> ReviewIndex:
    """Snapshot indexed geometry from the existing verified part reader."""
    _check(type(part) is dict and part.get("schema") == "qcam.part/1")
    _check(type(source_key) is str)
    if "step_id" in part:
        digest = part["step_id"]
        _check(type(digest) is str and re.fullmatch("[0-9a-f]{64}", digest)
               and source_key == "step:" + digest, "STEP identity mismatch.")
    else:
        _check(source_key == SAMPLE_KEY, "Unknown sample identity.")
    _check(all(type(part.get(key)) is list for key in _GEOMETRY))
    geometry = {key: part[key] for key in _GEOMETRY}
    if "components" in part:
        geometry["components"]=part["components"]
    digest = hashlib.sha256(_json(geometry)).hexdigest()
    items = {}
    for i, face in enumerate(part["faces"]):
        _check(type(face) is dict)
        extent=None if face.get("extent")=="envelope" else _box(face.get("bounds"))
        items[f"face:{i}"] = ReviewItem(f"Face {i+1}", (i,), None, extent)
    counts = {}
    for i, feature in enumerate(part["features"]):
        _check(type(feature) is dict)
        kind = feature.get("kind")
        _check(kind in ("Pocket", "Slot", "Blind hole", "Through hole", "Bore segment"))
        ids = feature.get("faces")
        _check(type(ids) is list and ids and all(type(n) is int and 0 <= n < len(part["faces"])
                                                for n in ids), "Invalid feature face reference.")
        bounds = _union([items[f"face:{n}"].bounds_mm for n in ids])
        center = feature.get("center")
        counts[kind] = counts.get(kind, 0) + 1
        items[f"feature:{i}"] = ReviewItem(f"{kind} {counts[kind]}", tuple(ids),
                                           None if center is None else _vector(center, 3), bounds)
    if "components" in part:
        from . import structure
        nodes=part["components"]
        for node,caption in zip(nodes,structure.labels(nodes)):
            if node["path"]:
                faces=tuple(range(node["first"],node["first"]+node["faces"]))
                items[structure.key(node)]=ReviewItem(caption,faces,None,_box(node["bounds"]))
    return ReviewIndex(source_key, digest, MappingProxyType(items))


def same_index(index, rebuilt):
    """Compare an attached index with a freshly rebuilt index, including ID types."""
    return (type(index) is ReviewIndex and type(index.items) is MappingProxyType
            and type(index.source_key) is str and type(index.geometry_digest) is str
            and rebuilt == index
            and all(type(key) is str and type(item) is ReviewItem and type(item.label) is str
                    and type(item.face_ids) is tuple and all(type(i) is int for i in item.face_ids)
                    and all(vector is None or (type(vector) is tuple
                            and all(type(x) is float for x in vector))
                            for vector in (item.center_mm, item.bounds_mm))
                    for key, item in index.items.items()))


def _item(index, key):
    _check(type(key) is str and key in index.items, "Unknown review item.")
    return index.items[key]


def _center(index, key):
    center = _item(index, key).center_mm
    _check(center is not None, "Select a recognized feature with a center.")
    return center


def measure_xy(index, a, b):
    start, end = _center(index, a), _center(index, b)
    dx, dy = end[0] - start[0], end[1] - start[1]
    distance = math.hypot(dx, dy)
    _check(math.isfinite(distance), "Invalid measurement.")
    return dx, dy, distance


def _relation(bounds, fixture):
    if bounds is None or fixture is None:
        return "unassessed"
    touching = False
    for i in range(3):
        low = max(bounds[i], fixture[i])
        high = min(bounds[i+3], fixture[i+3])
        if high < low:
            return "separated"
        touching |= high == low
    return "touching" if touching else "overlapping"


def evaluate(index, steps, fixture) -> tuple[ReviewFrame, ...]:
    """Classify axis-aligned envelopes in the supplied order. No interpolation."""
    box = _box(fixture, fixture=True)
    _check(isinstance(steps, (list, tuple)) and len(steps) <= MAX_STEPS,
           "Use at most 100 review steps.")
    seen, frames = set(), []
    for step in steps:
        _check(type(step) is dict and step.keys() == {"id", "item_key", "label"})
        uid, label, key = step["id"], step["label"], step["item_key"]
        _check(type(uid) is str and re.fullmatch(r"[A-Za-z0-9_:-]{1,128}", uid)
               and uid not in seen, "Invalid or duplicate step ID.")
        seen.add(uid)
        _check(type(label) is str and 0 < len(label) <= 128 and label == label.strip()
               and label.isprintable() and not any(c in label for c in "/\\:<>")
               and ".." not in label, "Use a short plain label without paths.")
        item = _item(index, key)
        frames.append(ReviewFrame(uid, key, item.face_ids, _relation(item.bounds_mm, box)))
    return tuple(frames)


def _state(index, state):
    _check(type(state) is dict and state.keys() == _STATE)
    steps, fixture, measurement = state["steps"], state["fixture"], state["measurement"]
    evaluate(index, steps, fixture)
    _check(isinstance(measurement, (list, tuple)) and len(measurement) <= 2)
    if len(measurement) == 2:
        measure_xy(index, *measurement)
    elif measurement:
        _center(index, measurement[0])
    return {"steps": [dict(step) for step in steps],
            "fixture": None if fixture is None else list(fixture),
            "measurement": list(measurement)}


def encode_review(index, state) -> bytes:
    record = _state(index, state)
    record.update(schema=SCHEMA, source_key=index.source_key, geometry_digest=index.geometry_digest)
    data = _json(record)
    _check(len(data) <= MAX_BYTES, "Review exceeds 256 KiB.")
    return data


def _unique(pairs):
    obj = {}
    for k, v in pairs:
        _check(k not in obj, "Duplicate review field.")
        obj[k] = v
    return obj


def _invalid_number(_):
    raise ReviewError("Invalid review number.")


def decode_review(index, data) -> dict:
    """Reject stale bindings before returning a detached, editable review state."""
    _check(type(data) is bytes and len(data) <= MAX_BYTES, "Expected at most 256 KiB.")
    try:
        doc = json.loads(data.decode("utf-8"), object_pairs_hook=_unique,
                         parse_constant=_invalid_number)
    except (ValueError, RecursionError):
        raise ReviewError("Invalid review JSON.") from None
    _check(type(doc) is dict and doc.keys() == _STATE | {"schema", "source_key", "geometry_digest"})
    _check(doc["schema"] == SCHEMA, "Unknown review version.")
    _check(doc["source_key"] == index.source_key and doc["geometry_digest"] == index.geometry_digest,
           "Review belongs to a different part or geometry revision.")
    return _state(index, {key: doc[key] for key in _STATE})

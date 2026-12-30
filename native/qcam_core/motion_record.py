"""Local motion settings that must be rebound before a new assessment."""
from dataclasses import dataclass, replace
from hashlib import sha256
import json
import re

from . import motion, part, part_review, setup_project

MAX_BYTES = 32768
SCHEMA = "qcam.motion-record/1"
POLICY = "qcam.translation/1"
ASSUMPTIONS = (
    "fixed orientation",
    "fixture offset from part bounds center",
    "lower holder face reference",
    "no inferred cutter stickout or trajectory",
)
_RESULT_KEYS = {
    "status", "evaluations", "component", "gap", "volume", "lower_bound",
    "points", "band_mm", "fraction", "common",
}


@dataclass(frozen=True)
class Settings:
    index: int
    placement: tuple
    spindle: motion.Spindle | None
    axis: str
    offset: tuple
    selected: str
    request: bytes


def _require(condition):
    if not condition:
        raise ValueError("Motion settings or input identities could not be verified.")


def _encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _digest(raw):
    return sha256(raw).hexdigest()


def _identity(value):
    _require(type(value) is str and re.fullmatch(r"[0-9a-f]{64}", value))
    return value


def _body(body):
    _require(type(body.raw) is bytes and 0 < len(body.raw) <= part._MAX_INPUT)
    digest = _digest(body.raw)
    _require(body.key == "step:" + digest and
             part_review.index_part(body.mesh, body.key).geometry_digest == body.index.geometry_digest)
    return {"step": digest, "geometry": _identity(body.index.geometry_digest)}


def _spindle(spindle):
    if spindle is None:
        return None
    _require(type(spindle) is motion.Spindle and type(spindle.raw) is bytes
             and 0 < len(spindle.raw) <= part._MAX_INPUT
             and spindle.digest == _digest(spindle.raw)
             and type(spindle.member) is str and type(spindle.archive) is str
             and bool(spindle.member) == bool(spindle.archive))
    return {
        "step": _identity(spindle.digest),
        "archive": _identity(spindle.archive) if spindle.archive else None,
        "member_sha256": _digest(spindle.member.encode()) if spindle.member else None,
        "group": spindle.group,
    }


def _coordinates(values, length):
    _require(type(values) in (tuple, list) and len(values) == length)
    for value in values:
        setup_project.numeric(value)
    # The canonical request distinguishes integer and floating-point offsets.
    return tuple(values)


def _targets(spindle):
    result = {"holder-part": 1, "holder-fixture": 1}
    if spindle is not None:
        count = len(spindle.indices) or (3 if spindle.digest == motion.HTNC else 1)
        result.update({"spindle-part": count, "spindle-fixture": count})
    return result


def _record(primary, fixture, placement, study, index, spindle, axis, offset, selected):
    placement = _coordinates(placement, 3)
    offset = _coordinates(offset, 2)
    _require(type(axis) is str and axis in ("X", "Z")
             and type(selected) is str and selected in _targets(spindle))
    primary_id, fixture_id = _body(primary), _body(fixture)
    spindle_id = _spindle(spindle)
    if spindle is not None and spindle.group is not None:
        bound = spindle.bind(spindle.indices, spindle.axis, spindle.datum)
        _require(_encode(bound.group) == _encode(spindle.group))
    library = _identity(study.library.sha256)
    request = motion.query(primary, fixture, placement, study, index, spindle, axis, offset)
    _require(0 < len(request) <= 16384)
    doc = json.loads(request)
    _require(doc["schema"] == POLICY)
    settings = Settings(index, placement, spindle, axis, offset, selected, request)
    record = {
        "schema": SCHEMA, "policy": POLICY, "units": "mm", "assumptions": ASSUMPTIONS,
        "primary": primary_id, "fixture": fixture_id, "library": library, "index": index,
        "feature_sha256": _digest(_encode(doc["feature"])),
        "tool_sha256": _digest(_encode(doc["tool"])),
        "spindle": spindle_id, "axis": axis, "placement": placement, "offset": offset,
        "selected": selected, "request_sha256": _digest(request),
    }
    record["checksum"] = _digest(_encode(record))
    return settings, _encode(record)


def _check_response(data, settings):
    _require(type(data) is dict and set(data) ==
             {"request_id", "start", "end", "diameter", "moving", "results"}
             and data["request_id"] == _digest(settings.request))
    start, end = data["start"], data["end"]
    _require(motion._point(start) and motion._point(end))
    axis = 0 if settings.axis == "X" else 2
    _require((start[0] < end[0] if axis == 0 else start[2] > end[2])
             and all(start[i] == end[i] for i in range(3) if i != axis))
    diameter = data["diameter"]
    _require(diameter is None or (settings.spindle is not None
                                 and motion._number(diameter) and diameter > 0))
    targets = _targets(settings.spindle)
    groups = {key.split("-")[0] for key in targets}
    moving, results = data["moving"], data["results"]
    _require(type(moving) is dict and set(moving) == groups and all(map(motion._mesh, moving.values()))
             and type(results) is dict and set(results) == set(targets))
    for key, count in targets.items():
        result = results[key]
        _require(type(result) is dict and set(result) == _RESULT_KEYS
                 and motion._validate(result, count))
        if result["status"] == "unassessed":
            band = result["band_mm"]
            _require(band is None or (motion._number(band) and band >= 1e-4))


def pack(primary, fixture, placement, study, index, spindle, axis, offset, request, data, selected):
    """Capture settings for a matching, verified panel response."""
    try:
        settings, payload = _record(primary, fixture, placement, study, index, spindle,
                                    axis, offset, selected)
        _require(type(request) is bytes and request == settings.request and len(payload) <= MAX_BYTES)
        _check_response(data, settings)
        return payload
    except (AttributeError, IndexError, KeyError, OverflowError, RecursionError, TypeError) as exc:
        raise ValueError("Invalid motion settings or response.") from exc


def restore(payload, primary, fixture, study, spindle):
    """Rebind current inputs and regenerate the identical request without running it."""
    try:
        _require(type(payload) is bytes and 0 < len(payload) <= MAX_BYTES)
        doc = json.loads(payload.decode("utf-8"), object_pairs_hook=setup_project._unique,
                         parse_float=part._finite, parse_constant=part._finite)
        _require(type(doc) is dict and doc.get("schema") == SCHEMA and doc.get("policy") == POLICY)
        saved = doc["spindle"]
        current = _spindle(spindle)
        if saved is None:
            _require(current is None)
        else:
            _require(type(saved) is dict and current is not None
                     and all(saved[key] == current[key] for key in ("step", "archive", "member_sha256")))
            group = saved["group"]
            if group is None:
                spindle = replace(spindle, indices=(), axis="", datum=())
            else:
                _require(type(group) is dict and set(group) == {"indices", "axis", "datum"})
                spindle = spindle.bind(group["indices"], group["axis"], group["datum"])
        settings, canonical = _record(primary, fixture, doc["placement"], study, doc["index"], spindle,
                                      doc["axis"], doc["offset"], doc["selected"])
        # This checks the checksum and the exact format, including all keys and numeric types.
        _require(payload == canonical)
        return settings
    except (AttributeError, IndexError, KeyError, OverflowError, RecursionError,
            TypeError, part.PartError) as exc:
        raise ValueError("Invalid motion settings or inputs.") from exc

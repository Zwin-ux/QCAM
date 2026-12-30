"""Offline evidence record for one verified through-hole variant."""

import hashlib
import json
import math
import re


_EPS = 1e-5
_SCOPE = "Temporary solid only. The variant may renumber features. No fixture or motion checks."
_RECEIPT_FIELDS = {
    "command", "features", "original", "original_covered", "revised",
    "revised_covered", "scope", "sources_sha256", "variant_sha256", "volume_reduction_mm3",
}
_FEATURE_FIELDS = {
    "axis", "center_mm", "depth_mm", "diameter_mm", "feature", "feature_key",
    "holder_available", "holder_issue", "kind", "nominal_mm3", "reason",
    "remaining_mm3", "row", "status", "ties", "tool_guid",
}
_RECORD_FIELDS = {
    "version", "active", "source", "geometry", "library", "child", "receipt_sha256",
    "kind", "axis", "midpoint_mm", "depth_mm", "before_mm", "after_mm",
    "removed_mm3", "unit", "record_sha256",
}
_DIGEST = re.compile(r"[0-9a-f]{64}")
_GUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _fields(value, keys):
    _require(type(value) is dict and value.keys() == keys, "Unexpected document fields.")


def _digest(value):
    _require(type(value) is str and _DIGEST.fullmatch(value), "Invalid source or record digest.")
    return value


def _number(value):
    _require(type(value) in (int, float), "Expected a finite number.")
    try:
        return_value = float(value)
    except OverflowError:
        raise ValueError("Expected a finite number.") from None
    _require(math.isfinite(return_value), "Expected a finite number.")
    return return_value


def _vector(value):
    _require(type(value) in (list, tuple) and len(value) == 3, "Expected a three-dimensional vector.")
    return [_number(component) for component in value]


def _unit_axis(value):
    axis = _vector(value)
    _require(abs(math.hypot(*axis) - 1) <= _EPS, "Expected a unit bore axis.")
    return axis


def _count(value, low, high=None):
    _require(type(value) is int and value >= low and (high is None or value <= high),
             "Invalid study count or index.")


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _hash(value):
    return hashlib.sha256(_canonical(value).encode("ascii")).hexdigest()


def _close(a, b):
    return math.isfinite(a) and math.isfinite(b) and math.isclose(a, b, abs_tol=_EPS, rel_tol=1e-8)


def _feature(row, count):
    _fields(row, _FEATURE_FIELDS)
    _require(row["kind"] == "Through hole", "Expected a round through hole.")
    _count(row["feature"], 1, count)
    _require(row["feature_key"] == f"feature:{row['feature'] - 1}",
             "Invalid study feature key.")
    _require(row["status"] in ("full", "unresolved"), "Unexpected round-hole coverage status.")

    axis = _unit_axis(row["axis"])
    center = _vector(row["center_mm"])
    depth = _number(row["depth_mm"])
    diameter = _number(row["diameter_mm"])
    nominal = _number(row["nominal_mm3"])
    residual = _number(row["remaining_mm3"])
    _require(depth > 0 and diameter > 0 and nominal > 0, "Expected a positive bore size.")
    _require(_close(nominal, math.pi / 4 * diameter * diameter * depth),
             "Nominal volume does not match the bore dimensions.")

    for field in ("reason", "holder_issue"):
        _require(row[field] is None or type(row[field]) is str and bool(row[field]),
                 "Invalid study reason or holder issue.")
    if row["status"] == "full":
        _count(row["row"], 1)
        _count(row["ties"], 1)
        _require(type(row["tool_guid"]) is str and _GUID.fullmatch(row["tool_guid"]),
                 "Invalid study tool identity.")
        _require(row["holder_available"] is (row["holder_issue"] is None)
                 and residual == 0 and row["reason"] is None,
                 "Inconsistent full coverage evidence.")
    else:
        _count(row["ties"], 0, 0)
        _require(row["tool_guid"] is row["row"] is row["holder_available"] is row["holder_issue"] is None
                 and row["reason"] is not None and _close(residual, nominal),
                 "Inconsistent unresolved coverage evidence.")

    midpoint = [_number(point - direction * depth / 2) for point, direction in zip(center, axis)]
    return axis, midpoint, depth, diameter


def _removed(before, after, depth):
    return math.pi / 4 * (after - before) * (after + before) * depth


def _seal(record, active):
    revised = {**record, "active": active, "axis": record["axis"].copy(),
               "midpoint_mm": record["midpoint_mm"].copy()}
    revised.pop("record_sha256", None)
    revised["record_sha256"] = _hash(revised)
    return revised


def create(receipt: dict) -> dict:
    """Build a child-active record from a measured plate-edit receipt."""
    _fields(receipt, _RECEIPT_FIELDS)
    _require(receipt["command"] == "variant" and receipt["scope"] == _SCOPE,
             "Expected a plate variant receipt.")
    hashes = receipt["sources_sha256"]
    _fields(hashes, {"part", "geometry", "library"})
    source, geometry, library = (_digest(hashes[key]) for key in ("part", "geometry", "library"))
    child = _digest(receipt["variant_sha256"])
    _require(child != source, "A child must have a distinct source digest.")
    count = receipt["features"]
    _count(count, 1)
    axis, midpoint, depth, before = _feature(receipt["original"], count)
    revised_axis, revised_midpoint, revised_depth, after = _feature(receipt["revised"], count)
    for name in ("original", "revised"):
        # A selected full row contributes one to the total. A missing match
        # leaves at most count - 1 covered openings.
        full = int(receipt[name]["status"] == "full")
        _count(receipt[f"{name}_covered"], full, count - 1 + full)
    _require(min(math.dist(axis, revised_axis), math.dist(axis, [-n for n in revised_axis])) <= _EPS
             and math.dist(midpoint, revised_midpoint) <= _EPS,
             "The receipt does not retain the same bore axis and midpoint.")
    _require(abs(depth - revised_depth) <= _EPS and after > before + _EPS,
             "Expected an enlarged diameter at the existing depth.")
    removed = _number(receipt["volume_reduction_mm3"])
    _require(removed > 0 and _close(removed, _removed(before, after, depth)),
             "Measured removal does not match the change in bore volume.")
    record = dict(version=1, source=source, geometry=geometry, library=library, child=child,
                  receipt_sha256=_hash(receipt), kind="Through hole", axis=axis, midpoint_mm=midpoint,
                  depth_mm=depth, before_mm=before, after_mm=after, removed_mm3=removed, unit="mm")
    return _seal(record, "child")


def _validate_record(record):
    _fields(record, _RECORD_FIELDS)
    _require(type(record["version"]) is int and record["version"] == 1
             and record["kind"] == "Through hole" and record["unit"] == "mm"
             and record["active"] in ("original", "child"), "Unsupported revision record.")
    for key in ("source", "geometry", "library", "child", "receipt_sha256", "record_sha256"):
        _digest(record[key])
    _require(record["source"] != record["child"], "A child must have a distinct source digest.")
    _unit_axis(record["axis"])
    _vector(record["midpoint_mm"])
    before, after, depth, removed = (
        _number(record[key]) for key in ("before_mm", "after_mm", "depth_mm", "removed_mm3")
    )
    _require(before > 0 and after > before + _EPS and depth > 0 and removed > 0
             and _close(removed, _removed(before, after, depth)), "Invalid bore revision dimensions.")
    base = {key: value for key, value in record.items() if key != "record_sha256"}
    _require(_hash(base) == record["record_sha256"], "The revision record integrity check failed.")


def undo(record: dict) -> dict:
    """Select the recorded original state in a new record."""
    _validate_record(record)
    _require(record["active"] == "child", "The original state is already active.")
    return _seal(record, "original")


def redo(record: dict) -> dict:
    """Select the recorded child state in a new record."""
    _validate_record(record)
    _require(record["active"] == "original", "The child state is already active.")
    return _seal(record, "child")


def dumps(record: dict) -> str:
    """Return a deterministic JSON representation of the checked record."""
    _validate_record(record)
    return _canonical(record)


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        _require(key not in result, "Duplicate JSON field.")
        result[key] = value
    return result


def inspect_record(text: str) -> dict:
    """Read a proposed diameter. A digest alone never authorizes a document change."""
    _require(type(text) is str and len(text) <= 8192, "Expected a compact revision document.")
    try:
        record = json.loads(text, object_pairs_hook=_unique_object)
    except RecursionError:
        raise ValueError("Invalid revision JSON.") from None
    _validate_record(record)
    return record


def loads(text: str, receipt: dict) -> dict:
    """Reopen a record only against its exact freshly recomputed receipt."""
    record = inspect_record(text)
    expected = _seal(create(receipt), record["active"])
    _require(_canonical(record) == _canonical(expected), "Revision does not match the current receipt.")
    return record


def archived_coverage(study) -> int:
    """Project and revision v1 count through slots only with an exact-width assignment.

    Current ranking exhausts the original exact pool before trying an offset.
    Each new offset match was unresolved under the persisted rule. Only the
    archive uses this projection. Live reports use the complete current study.
    """
    return sum(c.tool is not None and c.slot_offset_mm is None for c in study.choices)


def archive_receipt(receipt, original, revised):
    """Build the original storage contract from one verified live pair."""
    from .study_report import report

    create(receipt)  # Validate both rows, their shared bore, counts and volume.
    hashes = receipt["sources_sha256"]
    _require(original.source_key == "step:" + _digest(hashes["part"])
             and revised.source_key == "step:" + _digest(receipt["variant_sha256"])
             and original.geometry == hashes["geometry"]
             and original.library.sha256 == revised.library.sha256 == hashes["library"]
             and len(original.choices) == len(revised.choices) == receipt["features"],
             "Receipt must belong to the checked plate, child and library.")
    for side, study in (("original", original), ("revised", revised)):
        feature = receipt[side]
        observed = report(study)["features"][feature["feature"] - 1]
        _require(_canonical(observed) == _canonical(feature),
                 "Receipt must match the selected study row.")
        count = receipt[side + "_covered"]
        _require(type(count) is int and count == study.simulated,
                 "Receipt must match the current coverage.")
    return dict(receipt, original_covered=archived_coverage(original),
                revised_covered=archived_coverage(revised))


def reopen(text, receipt, original, revised):
    """Match one whole verified receipt, never mix counts from two interpretations."""
    archived = archive_receipt(receipt, original, revised)
    if archived != receipt and inspect_record(text)["receipt_sha256"] == _hash(archived):
        return loads(text, archived)
    return loads(text, receipt)


def target(text, study):
    """Resolve the original bore by measured geometry, independent of display order."""
    record = inspect_record(text)
    _require(study.source_key == "step:" + record["source"] and study.geometry == record["geometry"]
             and study.library.sha256 == record["library"], "Reopen the original plate and library.")
    matches = []
    for index, choice in enumerate(study.choices):
        hole = choice.hole
        if hole.kind != "Through hole" or hole.reason:
            continue
        mid = [p - d * hole.depth / 2 for p, d in zip(hole.center, hole.axis)]
        if (_close(hole.diameter, record["before_mm"]) and _close(hole.depth, record["depth_mm"])
                and math.dist(mid, record["midpoint_mm"]) <= _EPS
                and min(math.dist(record["axis"], [sign * d for d in hole.axis])
                        for sign in (1, -1)) <= _EPS):
            matches.append(index)
    _require(len(matches) == 1, "Cannot uniquely identify the original bore.")
    return matches[0], record["after_mm"]

"""Validate an installed component study before replacing one display surface."""

import base64
import json
import math
import struct

import schema
from studio import assembly_data as data, component_fit

LIMIT = 2 * 1024 * 1024


def _finite(value):
    return type(value) in (float, int) and abs(value) < 1e12 and math.isfinite(value)


def _box(box):
    data.check(data.vector(box, 6) and all(a < b for a, b in zip(box, box[3:])))
    return box


def _identity(item, index, meta):
    body = meta["bodies"][index]
    data.check(type(item["id"]) is int and item["id"] == index)
    data.check(type(item["solid_number"]) is int and item["solid_number"] == index + 1)
    data.check(item["name"] == body["name"] and item["group"] == meta["groups"][body["group"]])


def _size_matches(actual, expected):
    data.check(_finite(actual) and actual > 0 and math.isclose(actual, expected, rel_tol=1e-8, abs_tol=1e-6))


def verify_study(report, meta, revision):
    """Check identity, datum, geometry, pair accounting and delta arithmetic."""
    data.check(
        type(report) is dict
        and set(report)
        == {
            "format",
            "project",
            "component",
            "original",
            "replacement",
            "datum",
            "neighbors",
            "overlap_floor_mm3",
            "boolean_tests",
        }
    )
    data.check(report["format"] == "qcam.component-fit/1" and report["project"] == meta["id"])
    floor = component_fit.OVERLAP_FLOOR_MM3
    data.check(report["overlap_floor_mm3"] == floor)
    binding = meta["editable"]
    i = binding["id"]
    data.check(set(report["component"]) == {"id", "solid_number", "group", "name"})
    _identity(report["component"], i, meta)
    for model, spec, expected in (
        (report["original"], binding["spec"], binding["volume_mm3"]),
        (report["replacement"], revision["spec"], revision["volume"]),
    ):
        data.check(set(model) == {"spec", "bounds_mm", "volume_mm3"})
        data.check(model["spec"] == spec and spec["kind"] == binding["spec"]["kind"])
        data.check(dict(schema.validate(model["spec"]), units="mm") == spec)
        _size_matches(model["volume_mm3"], expected)
        _box(model["bounds_mm"])
    original = report["original"]["bounds_mm"]
    data.check(max(abs(a - b) for a, b in zip(original, meta["bodies"][i]["box"])) < 0.25)
    datum = report["datum"]
    data.check(
        set(datum) == {"label", "cap", "point_mm", "normal", "candidate_model_origin_mm", "rotation_xyz_deg"}
    )
    label, sign = component_fit._DATUMS[meta["id"]]
    data.check(
        datum["label"] == label and datum["cap"] == ("positive_local_z" if sign > 0 else "negative_local_z")
    )
    for key in ("point_mm", "normal", "candidate_model_origin_mm", "rotation_xyz_deg"):
        data.check(data.vector(datum[key], 3))
    normal, point = datum["normal"], datum["point_mm"]
    data.check(math.isclose(math.hypot(*normal), 1.0, abs_tol=1e-9))
    for key in ("original", "replacement"):
        model = report[key]
        thickness = model["spec"]["thickness"]
        box = model["bounds_mm"]
        center = [(a + b) / 2 for a, b in zip(box, box[3:])]
        expected = [x - n * thickness / 2 for x, n in zip(point, normal)]
        data.check(math.dist(center, expected) < 1e-5)
    origin = [x - n * thickness for x, n in zip(point, normal)] if sign > 0 else point
    data.check(math.dist(origin, datum["candidate_model_origin_mm"]) < 1e-6)
    peers = [j for j in range(len(meta["bodies"])) if j != i]
    data.check(type(report["neighbors"]) is list and len(report["neighbors"]) == len(peers))
    data.check(type(report["boolean_tests"]) is int and 0 <= report["boolean_tests"] <= 2 * len(peers))
    for j, pair in zip(peers, report["neighbors"]):
        data.check(
            set(pair)
            == {
                "id",
                "solid_number",
                "name",
                "group",
                "original_mm3",
                "replacement_mm3",
                "delta_mm3",
                "status",
            }
        )
        _identity(pair, j, meta)
        old, new = pair["original_mm3"], pair["replacement_mm3"]
        for amount, model in ((old, "original"), (new, "replacement")):
            data.check(
                _finite(amount)
                and (amount == 0 or floor < amount <= report[model]["volume_mm3"] * 1.000002 + floor)
            )
        data.check(_finite(pair["delta_mm3"]) and pair["delta_mm3"] == new - old)
        data.check(pair["status"] == component_fit._status(old, new))


def _vertices(text, index, box):
    data.check(type(text) is str)
    raw = base64.b64decode(text, validate=True)
    data.check(0 < len(raw) <= 1024 * 1024 and not len(raw) % 96)
    lower = [math.inf] * 3
    upper = [-math.inf] * 3
    for x, y, z, owner, nx, ny, nz, pad in data.VERTEX.iter_unpack(raw):
        data.check(owner == index and pad == 0 and 0.98 < nx * nx + ny * ny + nz * nz < 1.02)
        for axis, value in enumerate((x, y, z)):
            data.check(box[axis] - 0.25 <= value <= box[axis + 3] + 0.25)
            lower[axis] = min(lower[axis], value)
            upper[axis] = max(upper[axis], value)
    data.check(max(abs(a - b) for a, b in zip(lower + upper, box)) < 0.25)
    return raw


def substitute(meta, packed, reply, revision):
    """Only swap the editable body. Keep small meshes for measured intersections."""
    data.check(type(reply) is bytes and 0 < len(reply) <= LIMIT)
    result = json.loads(reply.decode("utf-8"), object_pairs_hook=schema._unique)
    data.check(
        type(result) is dict
        and set(result)
        == {"spec", "id", "triangles", "volume_mm3", "vertices", "assembly_sha256", "report", "witnesses"}
    )
    data.check(result["assembly_sha256"] == meta["sha256"])
    editable = meta["editable"]
    i = editable["id"]
    data.check(type(result["id"]) is int and result["id"] == i)
    data.check(result["spec"] == revision["spec"] and revision["step"])
    _size_matches(result["volume_mm3"], revision["volume"])
    report = result["report"]
    verify_study(report, meta, revision)
    box = report["replacement"]["bounds_mm"]
    raw = _vertices(result["vertices"], i, box)
    data.check(type(result["triangles"]) is int and len(raw) == result["triangles"] * 96)
    signature, count, n, groups = data.HEADER.unpack_from(packed)
    start = data.HEADER.size + count * data.PART.size

    def first(index):
        left, right = 0, n // 3
        while left < right:
            mid = (left + right) // 2
            seen = struct.unpack_from("<f", packed, start + mid * 96 + 12)[0]
            if seen < index:
                left = mid + 1
            else:
                right = mid
        return start + left * 96

    lo, hi = first(i), first(i + 1)
    data.check(start <= lo < hi <= len(packed))
    data.check(all(row[3] == i for row in data.VERTEX.iter_unpack(packed[lo:hi])))
    old = packed[lo:hi]
    data.check((old == raw) == (result["spec"] == editable["spec"]))

    def swapped(payload):
        size = n + (len(payload) - len(old)) // data.VERTEX.size
        data.check(start + size * data.VERTEX.size <= data.MAX_MESH)
        return (
            data.HEADER.pack(signature, count, size, groups)
            + packed[data.HEADER.size : lo]
            + payload
            + packed[hi:]
        )

    # A common solid uses the same part table as the assembly, but does
    # not carry any unrelated vertex arrays. Bound total reply geometry.
    entries = result["witnesses"]
    data.check(type(entries) is list and len(entries) <= 32)
    volumes = {}
    budget = 1024 * 1024 - len(raw)
    candidates = {r["id"] for r in report["neighbors"] if r["replacement_mm3"]}
    for witness in entries:
        data.check(type(witness) is dict and set(witness) == {"box", "peer", "vertices"})
        j = witness["peer"]
        data.check(type(j) is int and j in candidates and j not in volumes)
        extent = _box(witness["box"])
        for bounds in (box, meta["bodies"][j]["box"]):
            data.check(
                all(bounds[k] - 0.25 <= extent[k] and extent[k + 3] <= bounds[k + 3] + 0.25 for k in range(3))
            )
        fragment = _vertices(witness["vertices"], i, extent)
        budget -= len(fragment)
        data.check(budget >= 0)
        volumes[j] = (
            data.HEADER.pack(signature, count, len(fragment) // data.VERTEX.size, groups)
            + packed[data.HEADER.size : start]
            + fragment
        )
    return swapped(raw), report, volumes

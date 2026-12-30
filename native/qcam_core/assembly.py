"""Mesh bounds only. Assets map source keys to validated qcam.part/1 dictionaries.

decode_scene returns poses_a, poses_b, scene_a, scene_b and rows in a dict.
The manifest's assets object maps source keys to geometry digests.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import hashlib
import json
import math
import re

from . import library_review, part_review

SCHEMA = "qcam.assembly-review/1"
MAX_BYTES = 256 * 1024
MAX_INSTANCES = 8
MAX_TRIANGLES = 180000


class AssemblyError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class PlacedMesh:
    vertices: tuple[float, ...]
    triangles: tuple[int, ...]
    edges: tuple[int, ...]
    bounds_mm: tuple[float, ...]


@dataclass(frozen=True, slots=True)
class PlacedInstance:
    id: str
    mesh: PlacedMesh
    visible: bool


def _check(ok, reason="Invalid assembly data."):
    if not ok:
        raise AssemblyError(reason)


def _finite(x):
    try:
        return type(x) in (int, float) and math.isfinite(x)
    except OverflowError:
        return False


def _triple(v):
    _check(type(v) in (list, tuple) and len(v) == 3 and all(map(_finite, v)),
           "Expected three finite coordinates or angles.")
    return list(map(float, v))


def _bounds(vertices):
    low = tuple(min(vertices[i::3]) for i in range(3))
    high = tuple(max(vertices[i::3]) for i in range(3))
    _check(all(a < b and math.isfinite(b-a) for a, b in zip(low, high)),
           "Degenerate fixture bounds.")
    return low + high


def _trig(degrees):
    angle = math.remainder(degrees, 360)
    if angle % 90 == 0:
        return ((1, 0), (0, 1), (-1, 0), (0, -1))[int(angle / 90) % 4]
    radians = math.radians(angle)
    return math.cos(radians), math.sin(radians)


def _topology(part):
    _check(type(part) is dict and all(type(part.get(k)) is list
                                      for k in ("vertices", "triangles", "edges")))
    v, t, e = part["vertices"], part["triangles"], part["edges"]
    _check(len(v) >= 12 and len(v) % 3 == 0 and all(map(_finite, v)))
    _check(0 < len(t) <= 3 * MAX_TRIANGLES and not len(t) % 3 and not len(e) % 2)
    n = len(v) // 3
    _check(all(type(i) is int and 0 <= i < n for seq in (t, e) for i in seq))
    # Require a nonplanar span among referenced vertices, even for tilted sheets.
    origin = v[t[0]*3:t[0]*3+3]
    axis = normal = None
    for i in t:
        x, y, z = (v[i*3+j] - origin[j] for j in range(3))
        if axis is None:
            if x or y or z:
                axis = x, y, z
        elif normal is None:
            a, b, c = axis
            cross = b*z-c*y, c*x-a*z, a*y-b*x
            if any(cross):
                normal = cross
        else:
            a, b, c = normal
            if a*x+b*y+c*z:
                return v, tuple(t), tuple(e)
    raise AssemblyError("Fixture requires a three-dimensional mesh.")


def place(part, center_mm, rotation_deg, *, source_bounds=None) -> PlacedMesh:
    """Apply absolute right-handed X, Y, Z rotations to fresh source vertices."""
    tx, ty, tz = _triple(center_mm)
    (cx, sx), (cy, sy), (cz, sz) = map(_trig, _triple(rotation_deg))
    v, triangles, edges = _topology(part)
    # Legacy scenes recenter the mesh. The setup editor explicitly binds the
    # analytic STEP bounding box so asymmetric tessellation cannot move a part.
    box = _bounds(v) if source_bounds is None else source_bounds
    _check(len(box)==6 and all(map(_finite,box)) and all(box[j]<box[j+3] for j in range(3)))
    ox, oy, oz = (box[i] + (box[i+3]-box[i])/2 for i in range(3))
    world = []
    for i in range(0, len(v), 3):
        x, y, z = v[i]-ox, v[i+1]-oy, v[i+2]-oz
        y, z = cx*y-sx*z, sx*y+cx*z
        x, z = cy*x+sy*z, -sy*x+cy*z
        world.extend((cz*x-sz*y+tx, sz*x+cz*y+ty, z+tz))
    _check(all(map(_finite, world)), "Invalid transformed coordinates.")
    return PlacedMesh(tuple(world), triangles, edges, _bounds(world))


def _prepare(assets, poses):
    _check(isinstance(assets, Mapping))
    _check(type(poses) in (list, tuple) and len(poses) <= MAX_INSTANCES,
           "Use at most eight instances per arrangement.")
    result, seen, total = [], set(), 0
    for pose in poses:
        _check(type(pose) is dict and pose.keys() ==
               {"id", "asset_key", "center_mm", "rotation_deg", "visible"})
        uid, key = pose["id"], pose["asset_key"]
        _check(type(uid) is str and re.fullmatch(r"[A-Za-z0-9_:-]{1,128}", uid)
               and uid not in seen, "Invalid or duplicate instance ID.")
        seen.add(uid)
        _check(type(key) is str and key in assets, "Resolve missing fixture first.")
        part = assets[key]
        _check(type(part) is dict and type(part.get("triangles")) is list)
        total += len(part["triangles"])
        _check(total <= MAX_TRIANGLES * 3, "Arrangement exceeds 180,000 triangles.")
        _check(type(pose["visible"]) is bool)
        result.append(dict(pose, center_mm=_triple(pose["center_mm"]),
                           rotation_deg=_triple(pose["rotation_deg"])))
    return result


def _identity(assets, keys):
    return {k: part_review.index_part(assets[k], k).geometry_digest for k in sorted(keys)}


def _build(assets, poses):
    return tuple(PlacedInstance(p["id"], place(assets[p["asset_key"]], p["center_mm"],
                                                p["rotation_deg"]), p["visible"]) for p in poses)


def build_scene(assets, poses) -> tuple[PlacedInstance, ...]:
    ready = _prepare(assets, poses)
    _identity(assets, {p["asset_key"] for p in ready})
    return _build(assets, ready)


def _instances(scene):
    _check(type(scene) in (tuple, list) and len(scene) <= MAX_INSTANCES)
    result = {}
    for obj in scene:
        _check(isinstance(obj, PlacedInstance) and obj.id not in result)
        result[obj.id] = obj.mesh.bounds_mm
    return result


def compare(index, steps, scene_a, scene_b):
    """All ordered step × instance rows. Visibility is a drawing property."""
    a, b = _instances(scene_a), _instances(scene_b)
    rows = {}
    for frame in part_review.evaluate(index, steps, None):
        bounds = index.items[frame.item_key].bounds_mm
        for uid in dict.fromkeys((*a, *b)):
            left, right = (part_review._relation(bounds, s[uid]) if uid in s else "absent"
                           for s in (a, b))
            rows[frame.step_id, uid] = dict(item_key=frame.item_key, relation_a=left,
                                            relation_b=right, changed=left != right)
    return rows


def _unique(pairs):
    obj = dict(pairs)
    _check(len(obj) == len(pairs), "Duplicate assembly key.")
    return obj


def _reject(_):
    raise AssemblyError("Invalid JSON number.")


def _load(data, limit):
    _check(type(data) is bytes and len(data) <= limit, "Invalid or oversized document.")
    try:
        return json.loads(data.decode("utf-8"), object_pairs_hook=_unique, parse_constant=_reject)
    except (ValueError, RecursionError):
        raise AssemblyError("Invalid UTF-8 JSON.") from None


def _plan(index, data):
    doc = _load(data, library_review.MAX_PLAN)
    _check(type(doc) is dict)
    if doc.get("schema") == library_review.PLAN_SCHEMA:
        return library_review.decode_plan(index, data)["review_state"]["steps"]
    return part_review.decode_review(index, data)["steps"]


def _manifest(index, plan_bytes, assets, poses_a, poses_b):
    a, b = _prepare(assets, poses_a), _prepare(assets, poses_b)
    keys = {}
    for p in a + b:
        _check(keys.setdefault(p["id"], p["asset_key"]) == p["asset_key"],
               "Instance ID refers to different fixtures.")
    return dict(schema=SCHEMA, source_key=index.source_key, geometry_digest=index.geometry_digest,
                plan_sha256=hashlib.sha256(plan_bytes).hexdigest(),
                assets=_identity(assets, set(keys.values())), poses_a=a, poses_b=b)


def encode_scene(index, plan_bytes, assets, poses_a, poses_b) -> bytes:
    _plan(index, plan_bytes)
    doc = _manifest(index, plan_bytes, assets, poses_a, poses_b)
    for poses in (doc["poses_a"], doc["poses_b"]):
        _build(assets, poses)
    data = json.dumps(doc, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()
    _check(len(data) <= MAX_BYTES)
    return data


def decode_scene(index, plan_bytes, assets, data):
    doc = _load(data, MAX_BYTES)
    _check(type(doc) is dict and doc.keys() ==
           {"schema", "source_key", "geometry_digest", "plan_sha256", "assets", "poses_a", "poses_b"})
    steps = _plan(index, plan_bytes)
    expected = _manifest(index, plan_bytes, assets, doc["poses_a"], doc["poses_b"])
    _check(doc == expected, "Assembly version, plan, part or fixture mismatch.")
    a, b = expected["poses_a"], expected["poses_b"]
    scene_a, scene_b = _build(assets, a), _build(assets, b)
    return dict(poses_a=a, poses_b=b, scene_a=scene_a, scene_b=scene_b,
                rows=compare(index, steps, scene_a, scene_b))

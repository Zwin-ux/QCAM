"""Read-only material differences from one pinned, isolated STEP comparison."""
from __future__ import annotations

from dataclasses import dataclass, field, fields
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import stat
import subprocess
from tempfile import TemporaryDirectory
import time

from qcam_geometry import difference_evidence

from . import part, part_review, plate_history, setup_project


_WORKER = part._WORKER.with_name("difference_worker.py")
_SHA = "8ae1cef6fbd68f10c0e48f2bd7b2ad116ee4d186f08e7cbb64d5d38ffa3b30c5"
_CHECKS = _WORKER.with_name("difference_evidence.py")
_CHECKS_SHA = "0ed749970e233f76f456c152bee026b1089a69783eaf7d7ee4475770f27a52ef"
_TIMEOUT = 20
_REQUEST_LIMIT = 8192
_REPLY_LIMIT = 5 * 1024 * 1024
_COMPONENT_LIMIT = 128
_VERTEX_LIMIT = 45000
_TRIANGLE_LIMIT = 30000
_COORD_LIMIT = 1e8
_BOX_EPS = 1e-5
_ASSEMBLY = re.compile(rb"=\s*NEXT_ASSEMBLY_USAGE_OCCURRENCE\s*\(", re.I)
_MESSAGES = {
    "input": "Choose two current verified STEP solids and a valid translation.",
    "reader": "The configured STEP comparison reader is unavailable or changed.",
    "cancelled": "The material comparison was cancelled.",
    "timeout": "The material comparison timed out.",
    "unresolved": "The exact material difference could not be resolved.",
    "invalid_result": "The STEP comparison reader returned inconsistent evidence.",
    "budget": "The material comparison exceeds a supported size limit.",
}
_INVALID = (ValueError, TypeError, AttributeError, KeyError, IndexError, ArithmeticError,
            RecursionError, part.PartError)


class DifferenceError(ValueError):
    """Fixed, path-free reason from either side of the comparison boundary."""

    def __init__(self, code):
        self.code = code
        self.message = _MESSAGES[code]
        super().__init__(self.message)


@dataclass(frozen=True, slots=True)
class Component:
    volume_mm3: float
    bounds_mm: tuple[float, ...]
    before_faces: tuple[int, ...]
    after_faces: tuple[int, ...]
    vertices: tuple[float, ...]
    triangles: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class Result:
    request_id: str
    before_key: str
    before_geometry: str
    after_key: str
    after_geometry: str
    offset: tuple[float, float, float]
    before_mm3: float
    after_mm3: float
    added_mm3: float
    removed_mm3: float
    added: tuple[Component, ...]
    removed: tuple[Component, ...]
    shared_mm3: float
    band_mm: float
    _receipt: tuple[str, ...] = field(kw_only=True, repr=False, default=())

    @property
    def net_mm3(self):
        return self.added_mm3 - self.removed_mm3


def _require(ok, code="invalid_result"):
    if not ok:
        raise DifferenceError(code)


def _cancelled(cancel):
    _require(not cancel.is_set(), "cancelled")


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")


def _plain(value):
    return type(value) in (int, float) and math.isfinite(value)


def _coordinates(values, limit=_COORD_LIMIT):
    return all(_plain(value) and abs(value) <= limit for value in values)


def _offset(offset):
    _require(type(offset) is tuple and len(offset) == 3 and _coordinates(offset, 100000), "input")
    return tuple(float(n) if n else 0. for n in offset)


def _balanced(left, right):
    # Allow 1e-6 mm³ at small scales or 64 ULP of the larger operand.
    return abs(left - right) <= max(1e-6, 64 * math.ulp(max(abs(left), abs(right))))


def _box_capacity(bounds):
    return math.prod(bounds[i + 3] - bounds[i] for i in range(3))


def _box_valid(bounds):
    return (len(bounds) == 6 and _coordinates(bounds)
            and all(bounds[i + 3] > bounds[i] for i in range(3)))


def _within(point, bounds):
    return all(bounds[i] - _BOX_EPS <= value <= bounds[i + 3] + _BOX_EPS
               for i, value in enumerate(point))


def _evidence(body, cancel=None):
    if cancel is not None:
        _cancelled(cancel)
    _require(type(body) is setup_project.Body and body.assembly_v2 is False
             and type(body.mesh) is dict and "components" not in body.mesh
             and type(body.index) is part_review.ReviewIndex
             and type(body.raw) is bytes and bool(body.raw), "input")
    _require(len(body.raw) <= part._MAX_INPUT, "budget")
    plate_history._check_step_envelope(body.raw)
    # Match the ordinary import dispatch even for manually attached mesh data.
    _require(not _ASSEMBLY.search(body.raw), "input")
    digest = sha256(body.raw).hexdigest()
    for name, limit in (("faces", 4000), ("triangles", 180000 * 3)):
        _require(type(body.mesh[name]) is list, "input")
        _require(len(body.mesh[name]) <= limit, "budget")
    mesh = part._validate(body.mesh, digest)
    _require(len(json.dumps(mesh, separators=(",", ":"), allow_nan=False)) <= part._MAX_OUTPUT,
             "budget")
    _require(_box_valid(mesh["bounds"]), "input")
    capacity = _box_capacity(mesh["bounds"])
    _require(mesh["volume"] <= capacity or _balanced(mesh["volume"], capacity), "input")
    if cancel is not None:
        _cancelled(cancel)
    index = part_review.index_part(mesh, "step:" + digest)
    _require(part_review.same_index(body.index, index), "input")
    evidence = dict(key=index.source_key, geometry=index.geometry_digest, unit=mesh["units"],
                    size=tuple(mesh["size"]), bounds=tuple(mesh["bounds"]), volume=mesh["volume"],
                    faces=len(mesh["faces"]), length=len(body.raw))
    return evidence, body.raw


def _request(before, after, offset):
    data = _canonical(dict(schema="qcam.solid-difference/1", before=before, after=after,
                           offset=offset, worker=_SHA, reader=part._WORKER_SHA, checks=_CHECKS_SHA))
    _require(len(data) <= _REQUEST_LIMIT, "budget")
    return data


def _identity(before, after, offset, ticket):
    return dict(request_id=ticket, before_key=before["key"], before_geometry=before["geometry"],
                after_key=after["key"], after_geometry=after["geometry"], offset=offset)


def _bounds_order(component):
    return (component.bounds_mm, component.volume_mm3, component.before_faces, component.after_faces)


def _check_components(components, total, bounds, before_faces, after_faces):
    _require(type(components) is tuple)
    _require(len(components) <= _COMPONENT_LIMIT, "budget")
    vertices = triangles = 0
    for component in components:
        _require(type(component) is Component and _plain(component.volume_mm3)
                 and component.volume_mm3 > 1e-6)
        box = component.bounds_mm
        _require(type(box) is tuple and _box_valid(box)
                 and _within(box[:3], bounds) and _within(box[3:], bounds))
        capacity = _box_capacity(box)
        _require(component.volume_mm3 <= capacity or _balanced(component.volume_mm3, capacity))
        for ids, limit in ((component.before_faces, before_faces), (component.after_faces, after_faces)):
            _require(type(ids) is tuple and len(ids) <= limit
                     and all(type(i) is int and 0 <= i < limit for i in ids)
                     and ids == tuple(sorted(set(ids))))
        xyz, tri = component.vertices, component.triangles
        _require(type(xyz) is tuple and type(tri) is tuple and bool(xyz) == bool(tri))
        if xyz:
            _require(len(xyz) >= 9 and len(xyz) % 3 == 0 and len(tri) > 0 and len(tri) % 3 == 0)
            vertices += len(xyz) // 3
            triangles += len(tri) // 3
            _require(vertices <= _VERTEX_LIMIT and triangles <= _TRIANGLE_LIMIT, "budget")
            _require(_coordinates(xyz)
                     and all(_within(xyz[i:i + 3], box) for i in range(0, len(xyz), 3))
                     and all(type(i) is int and 0 <= i < len(xyz) // 3 for i in tri)
                     and all(a != b and b != c and a != c for a, b, c in zip(*[iter(tri)] * 3)))
    _require(bool(components) == (total > 0)
             and _balanced(math.fsum(c.volume_mm3 for c in components), total)
             and components == tuple(sorted(components, key=_bounds_order)))
    return vertices, triangles


def _verify(result, before, after, offset, ticket, before_faces, after_faces):
    _require(type(result) is Result and type(result.offset) is tuple
             and len(result.offset) == 3 and all(type(n) is float for n in result.offset))
    for field, expected in _identity(before, after, offset, ticket).items():
        actual = getattr(result, field)
        _require(type(actual) is type(expected) and actual == expected)

    start, finish = result.before_mm3, result.after_mm3
    shared, added, removed = result.shared_mm3, result.added_mm3, result.removed_mm3
    band = result.band_mm
    _require(all(_plain(n) and n >= 0 for n in (start, finish, shared, added, removed, band))
             and 0.0001 <= band <= _COORD_LIMIT and (shared == 0 or shared > 1e-6)
             and start == before["volume"] and finish == after["volume"]
             and _balanced(start, shared + removed) and _balanced(finish, shared + added)
             and _balanced(finish - start, added - removed))
    placed = tuple(n + offset[i % 3] for i, n in enumerate(after["bounds"]))
    fixed = before["bounds"]
    _require(difference_evidence.assessable(fixed, placed, offset, band, before_faces, after_faces))
    _require(added > 0 or difference_evidence.contains(fixed, placed))
    _require(removed > 0 or difference_evidence.contains(placed, fixed))
    overlap = math.prod(max(0., min(fixed[i + 3], placed[i + 3]) - max(fixed[i], placed[i]))
                        for i in range(3))
    for amount, ceiling in ((shared, min(start, finish, overlap)), (added, finish), (removed, start)):
        _require(amount <= ceiling or _balanced(amount, ceiling))
    _require(shared > 0 or (added > 0 and removed > 0))
    if before["key"] == after["key"] and not any(offset):
        _require(added == 0 and removed == 0)

    counts = [
        _check_components(result.added, added, placed, before["faces"], after["faces"]),
        _check_components(result.removed, removed, fixed, before["faces"], after["faces"]),
    ]
    _require(len(result.added) + len(result.removed) <= _COMPONENT_LIMIT
             and counts[0][0] + counts[1][0] <= _VERTEX_LIMIT
             and counts[0][1] + counts[1][1] <= _TRIANGLE_LIMIT, "budget")
    proof = result._receipt
    _require(type(proof) is tuple and len(proof) == 1 + len(result.added) + len(result.removed)
             and all(type(s) is str and (not s or re.fullmatch("[0-9a-f]{64}", s)) for s in proof))
    # Preserve the worker's ordered local face lists and numeric evidence even
    # if the caller drops optional meshes. Never accept a partial replacement.
    reply = {f.name: getattr(result, f.name) for f in fields(result)}
    for side in ("added", "removed"):
        reply[side] = [{f.name: getattr(c, f.name) for f in fields(c)} for c in reply[side]]
    _require(proof == difference_evidence.receipt(reply, proof))


def matches(before, after, result, *, offset=(0., 0., 0.)) -> bool:
    """Recheck canonical operands, pose and result invariants without reader work."""
    try:
        offset = _offset(offset)
        first, _ = _evidence(before)
        second, _ = _evidence(after)
        ticket = sha256(_request(first, second, offset)).hexdigest()
        _verify(result, first, second, offset, ticket, before.mesh["faces"], after.mesh["faces"])
    except _INVALID:
        return False
    return True


def _array(value):
    _require(type(value) is list)
    return tuple(value)


def _decode(path):
    try:
        info = path.lstat()
        _require(stat.S_ISREG(info.st_mode) and info.st_size > 0)
        _require(info.st_size <= _REPLY_LIMIT, "budget")
        data = setup_project.read_bounded(path, _REPLY_LIMIT)
        doc = json.loads(data, object_pairs_hook=part._object, parse_float=part._finite,
                         parse_constant=part._finite)
        _require(type(doc) is dict and doc.keys() == {f.name for f in fields(Result)})
        doc["offset"] = _array(doc["offset"])
        doc["_receipt"] = _array(doc["_receipt"])
        region_fields = {f.name for f in fields(Component)}
        regions = []
        for key in ("added", "removed"):
            children = _array(doc[key])
            _require(len(children) <= _COMPONENT_LIMIT, "budget")
            regions.append(children)
        _require(sum(map(len, regions)) <= _COMPONENT_LIMIT, "budget")
        for key, children in zip(("added", "removed"), regions, strict=True):
            decoded = []
            for child in children:
                _require(type(child) is dict and child.keys() == region_fields)
                decoded.append(Component(child["volume_mm3"], _array(child["bounds_mm"]),
                                         _array(child["before_faces"]), _array(child["after_faces"]),
                                         _array(child["vertices"]), _array(child["triangles"])))
            doc[key] = tuple(decoded)
        return Result(**doc)
    except DifferenceError:
        raise
    except _INVALID + (OSError,):
        raise DifferenceError("invalid_result") from None


def _run(python, cancel, root):
    try:
        _require(python and Path(python).is_absolute(), "reader")
        _require(sha256(_WORKER.read_bytes()).hexdigest() == _SHA
                 and sha256(_CHECKS.read_bytes()).hexdigest() == _CHECKS_SHA
                 and sha256(part._WORKER.read_bytes()).hexdigest() == part._WORKER_SHA, "reader")
        _cancelled(cancel)
        process = subprocess.Popen([str(python), "-I", "-B", str(_WORKER)], cwd=root,
                                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL)
    except DifferenceError:
        raise
    except (OSError, ValueError, TypeError, subprocess.SubprocessError):
        raise DifferenceError("reader") from None
    try:
        deadline = time.monotonic() + _TIMEOUT
        while process.poll() is None:
            _cancelled(cancel)
            remaining = deadline - time.monotonic()
            _require(remaining > 0, "timeout")
            cancel.wait(min(0.04, remaining))
        _cancelled(cancel)
        _require(time.monotonic() < deadline, "timeout")
        if process.returncode != 0:
            raise DifferenceError({1: "reader", 2: "input", 4: "budget"}.get(
                process.returncode, "unresolved"))
    finally:
        try:
            if process.poll() is None:
                process.kill()
        finally:
            process.wait()


def compare(before, after, python, cancel, *, offset=(0., 0., 0.)) -> Result:
    """Measure both STEP differences. Apply the direct offset to AFTER in BEFORE axes."""
    try:
        _cancelled(cancel)
        offset = _offset(offset)
        first, first_raw = _evidence(before, cancel)
        second, second_raw = _evidence(after, cancel)
        request = _request(first, second, offset)
    except DifferenceError:
        raise
    except _INVALID:
        raise DifferenceError("input") from None

    ticket = sha256(request).hexdigest()
    try:
        with TemporaryDirectory(prefix="qcam-difference-") as folder:
            root = Path(folder)
            for name, raw in (("request.json", request), ("before.step", first_raw), ("after.step", second_raw)):
                _cancelled(cancel)
                with (root / name).open("xb") as stream:
                    stream.write(raw)
            _run(python, cancel, root)
            result = _decode(root / "result.json")
            _require(setup_project.read_bounded(root / "request.json", _REQUEST_LIMIT) == request)
    except DifferenceError:
        raise
    except (OSError, ValueError, subprocess.SubprocessError):
        raise DifferenceError("invalid_result") from None

    try:
        latest_first, latest_first_raw = _evidence(before, cancel)
        latest_second, latest_second_raw = _evidence(after, cancel)
        _require(latest_first_raw == first_raw and latest_second_raw == second_raw
                 and request == _request(latest_first, latest_second, offset), "input")
    except DifferenceError:
        raise
    except _INVALID:
        raise DifferenceError("input") from None
    try:
        _verify(result, first, second, offset, ticket, before.mesh["faces"], after.mesh["faces"])
    except DifferenceError:
        raise
    except _INVALID:
        raise DifferenceError("invalid_result") from None
    _cancelled(cancel)
    return result

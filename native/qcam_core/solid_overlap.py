"""Static STEP pair assessment. Never infer a solid result from the display mesh."""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
import math
from pathlib import Path
import stat
import subprocess
from tempfile import TemporaryDirectory
import time

from . import assembly, part

_WORKER = part._WORKER.with_name("overlap_worker.py")
_SHA = "3678cd77d902bf831acfa3c3850366fb316d394e82b7f191f0a0657f73374875"


@dataclass(frozen=True)
class Result:
    request_id: str
    kind: str = "unassessed"
    reason: str = ""
    shared_mm3: float | None = None
    gap_mm: float | None = None
    band_mm: float | None = None
    vertices: tuple = ()
    triangles: tuple = ()
    closest: tuple = ()


def bounds_relation(a, b):
    spans = [min(a[i + 3], b[i + 3]) - max(a[i], b[i]) for i in range(3)]
    return "separate" if min(spans) < 0 else "touch" if min(spans) == 0 else "overlap"


def placement(bounds, center, angles):
    # Match assembly.place using the caller's source bounds. In a setup these
    # are the STEP bounds, independent of tessellation density.
    pivot = tuple(bounds[i] + (bounds[i + 3] - bounds[i]) / 2 for i in range(3))
    (cx, sx), (cy, sy), (cz, sz) = map(assembly._trig, assembly._triple(angles))
    rotation = ((cz*cy, cz*sy*sx - sz*cx, cz*sy*cx + sz*sx),
                (sz*cy, sz*sy*sx + cz*cx, sz*sy*cx - cz*sx),
                (-sy, cy*sx, cy*cx))
    matrix = []
    for row, target in zip(rotation, assembly._triple(center)):
        matrix.extend((*row, target - sum(a*b for a, b in zip(row, pivot))))
    if not all(map(math.isfinite, matrix)):
        raise ValueError("Invalid transform")
    return pivot, matrix


def request(index, pose, side, source_bounds):
    pivot, matrix = placement(source_bounds, pose["center_mm"], pose["rotation_deg"])
    doc = dict(schema="qcam.static-pair/1", worker=_SHA, reader=part._WORKER_SHA,
               primary=index.source_key, geometry=index.geometry_digest,
               fixture=pose["asset_key"], instance=pose["id"], arrangement="AB"[side],
               center_mm=pose["center_mm"], rotation_deg=pose["rotation_deg"],
               pivot_mm=pivot, matrix=matrix)
    return json.dumps(doc, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _decode(path, ticket):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_size > 5 * 1024 * 1024:
        raise ValueError
    doc = json.loads(path.read_bytes(), object_pairs_hook=part._object)
    kind = doc.pop("kind")
    if doc.pop("request_id") != ticket:
        raise ValueError
    def coords(values):
        if not isinstance(values, list) or not all(
                type(x) in (int,float) and math.isfinite(x) and abs(x) <= 1e8 for x in values):
            raise ValueError
        return tuple(values)
    extra = {}
    if kind == "overlap" and "vertices" in doc:
        xyz = coords(doc.pop("vertices"))
        tri = doc.pop("triangles")
        if (not isinstance(tri,list) or not 9 <= len(xyz) <= 135000 or len(xyz)%3
                or not 3 <= len(tri) <= 90000 or len(tri)%3
                or any(type(i) is not int or not 0 <= i < len(xyz)//3 for i in tri)):
            raise ValueError
        extra.update(vertices=xyz, triangles=tuple(tri))
    if kind in ("uncertain","separated") and "closest" in doc:
        pair = doc.pop("closest")
        if not isinstance(pair, list) or len(pair) != 2:
            raise ValueError
        pts = tuple(coords(p) for p in pair)
        if any(len(p)!=3 for p in pts):
            raise ValueError
        distance = math.dist(*pts)
        if (kind == "separated" and not math.isclose(distance,doc["gap_mm"],abs_tol=1e-6)
                or kind == "uncertain" and distance > doc["band_mm"]+1e-6):
            raise ValueError
        extra["closest"] = pts
    needed = {"overlap": {"shared_mm3"}, "separated": {"gap_mm"}, "uncertain": set()}[kind]
    if (set(doc) != needed | {"band_mm"} or
            any(type(v) not in (int, float) or not math.isfinite(v) or v <= 0 for v in doc.values())
            or doc["band_mm"] < 0.0001 or doc.get("gap_mm", math.inf) <= doc["band_mm"]
            or doc.get("shared_mm3", math.inf) <= 1e-6):
        raise ValueError
    return Result(ticket, kind, **doc, **extra)


def assess(data, primary, fixture, python, cancel, timeout=20):
    """Use the pinned reader in a bounded child and reap it even on cancellation."""
    ticket = sha256(data).hexdigest()
    def unknown(reason):
        return Result(ticket, reason=reason)
    try:
        if cancel.is_set():
            return unknown("Canceled")
        if not python or not Path(python).is_absolute():
            return unknown("STEP reader unavailable")
        doc = json.loads(data)
        if len(data) > 8192 or doc["worker"] != _SHA or doc["reader"] != part._WORKER_SHA:
            return unknown("Review version changed")
        for raw, key in ((primary, "primary"), (fixture, "fixture")):
            if (type(raw) is not bytes or not 0 < len(raw) <= part._MAX_INPUT
                    or doc[key] != "step:" + sha256(raw).hexdigest()):
                return unknown("Matching STEP snapshots required")
        if (sha256(_WORKER.read_bytes()).hexdigest() != _SHA or
                sha256(part._WORKER.read_bytes()).hexdigest() != part._WORKER_SHA):
            return unknown("Reader integrity check failed")
        with TemporaryDirectory(prefix="qcam-static-") as folder:
            root = Path(folder)
            for name, raw in (("request.json", data), ("primary.step", primary), ("fixture.step", fixture)):
                with (root / name).open("xb") as file:
                    file.write(raw)
            with subprocess.Popen([str(python), "-I", "-B", str(_WORKER)], cwd=root,
                                  stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL) as proc:
                try:
                    end = time.monotonic() + timeout
                    while proc.poll() is None:
                        if cancel.wait(0.04):
                            return unknown("Canceled")
                        if time.monotonic() >= end:
                            return unknown("Check timed out")
                finally:
                    if proc.poll() is None:
                        proc.kill()
            if cancel.is_set():
                return unknown("Canceled")
            if proc.returncode != 0:
                return unknown("Solid operation unresolved")
            return _decode(root / "result.json", ticket)
    except (OSError, TypeError, ValueError, KeyError, AttributeError, OverflowError,
            RecursionError, subprocess.SubprocessError, part.PartError):
        return unknown("Solid result unavailable")

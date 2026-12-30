"""Read-only STEP review. Invoke read_part off the GUI thread with a trusted interpreter."""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
from pathlib import Path
import stat
import subprocess
import tempfile
import time

_ROOT = Path(__file__).resolve().parents[1]
_WORKER = _ROOT / "qcam_geometry" / "step_engine.py"
_WORKER_SHA = "8d045f45bdd7827f0d415d8ae54590a6f971e701193262e94399a22743ad9108"
_ASSEMBLY = _WORKER.with_name("assembly_engine.py")
_REGION_WORKERS = {
    "region_worker.py":"8a2b64d5eda5cbdc6422a400a9b3d11cf2a36c35fbe4d72d7d16e74898e4b809",
    "staged.py":"a98cda1de78d06c6f50de57b7cc6bfaee566ee60d183a714dfd009a412c48d9f",
    "floors.py":"0f621ff02ae52a38e0f86d95a42d89e85071275f4bdd3b2c442d7a5f4a762580",
}
_ASSEMBLY_V1_SHA = "7103d22defac86ac1eef34b66b8421cf87f122499d30b008f1364b4b46c198d3"
_ASSEMBLY_SHA = "3a0bf39536a9944bc1d4bfd9d798d3fcb4201cd4ed3afa3def713ec4513cdad9"
_MAX_INPUT = 16 * 1024 * 1024
_MAX_OUTPUT = 32 * 1024 * 1024
_MAX_PLANES = 512 * 1024
_TIMEOUT = 90
_MESSAGES = {
    "cancelled": "STEP import cancelled.",
    "timeout": "The STEP reader timed out.",
    "reader_unavailable": "STEP reader unavailable. Check the configured Python interpreter and OCP.",
    "unsupported": "Choose a .step or .stp file.",
    "unreadable": "Choose a readable local STEP file.",
    "too_large": "STEP input exceeds 16 MiB.",
    "changed": "The source changed during import. Reopen the file.",
    "digest": "The STEP result does not match the imported bytes.",
    "rejected": "The reader could not load one complete supported STEP solid.",
    "workspace": "Open this STEP assembly in Workspace to inspect its components.",
    "structure": "Could not resolve a complete single-root STEP assembly. Keep all components in one file.",
    "external": "Linked documents are unsupported. Choose a self-contained STEP assembly.",
    "units": "The assembly needs a single supported source length unit.",
    "topology": "A component has invalid or incomplete solid geometry. The assembly was not opened.",
    "budget": "Assembly too large. Open a smaller subassembly with fewer faces or instances.",
    "output_limit": "The display data exceeds 32 MiB.",
    "invalid_result": "The STEP reader returned invalid display data.",
    "temporary": "Could not prepare or clean up the private STEP import.",
}


class PartError(Exception):
    """Only fixed, path-free codes and messages cross the review boundary."""

    def __init__(self, code):
        self.code = code
        self.message = _MESSAGES[code]
        super().__init__(self.message)


def _check(condition):
    if not condition:
        raise PartError("invalid_result")


def _object(pairs):
    result = {}
    for key, value in pairs:
        _check(key not in result)
        result[key] = value
    return result


def _finite(text):
    value = float(text)
    _check(math.isfinite(value))
    return value


def _numbers(items, count):
    _check(isinstance(items, list) and len(items) == count)
    _check(all(type(x) in (int, float) and math.isfinite(x) for x in items))


def _indices(items, width, limit):
    _check(isinstance(items, list) and len(items) % width == 0)
    _check(all(type(i) is int and 0 <= i < limit for i in items))


def _dimensions(record, names):
    for key in names:
        if key in record:
            _numbers([record[key]], 1)
            _check(record[key] > 0)


def _feature(feature, face_count):
    _check(isinstance(feature, dict) and feature["kind"] in
           ("Pocket", "Slot", "Through hole", "Blind hole", "Bore segment"))
    _indices(feature["faces"], 1, face_count)
    _check(feature["faces"] and "depth" in feature)
    _numbers(feature["center"], 3)
    if feature["axis"] != [] or feature["kind"] != "Bore segment":
        _numbers(feature["axis"], 3)
    _dimensions(feature, ("depth", "diameter", "width", "length", "corner_radius", "floor_area"))
    if "span" in feature:
        _numbers(feature["span"], 2)
        _check(min(feature["span"]) > 0)
    if "profile" in feature:
        _check(feature["profile"] in ("obround", "rounded_rectangle", "circular"))
    if "ends_xy" in feature:
        _check(isinstance(feature["ends_xy"], list) and len(feature["ends_xy"]) == 2)
        for point in feature["ends_xy"]:
            _numbers(point, 2)
    islands = feature.get("islands", [])
    _check(isinstance(islands, list) and len(islands) <= 24)
    for island in islands:
        _check(isinstance(island, dict) and island["faces"] and "height" in island)
        _indices(island["faces"], 1, face_count)
        _dimensions(island, ("height", "diameter"))
    gap = feature.get("gap")
    if gap is not None:
        _check(isinstance(gap, dict) and "distance" in gap)
        _dimensions(gap, ("distance",))
        _numbers(gap["start"], 3)
        _numbers(gap["end"], 3)
        _indices(gap["between"], 2, len(islands) + 1)
        _check(len(gap["between"]) == 2)
    _check(isinstance(feature["notes"], list) and isinstance(feature["access"], list))
    for probe in feature["access"]:
        _check(isinstance(probe, dict) and probe["status"] in
               ("unknown", "obstruction", "at_bounds", "no_sample_hit"))
        _numbers(probe["direction"], 3)
        _check(type(probe["rays"]) is int and 0 <= probe["rays"] <= 5000)
        if "distance" in probe:
            _dimensions(probe, ("distance",))
            _numbers(probe["start"], 3)
            _numbers(probe["hit"], 3)


def _safe_metadata(value):
    # Optional feature metadata must not carry paths, even in nested records.
    if isinstance(value, dict):
        for key, child in value.items():
            _check(key.isidentifier())
            _safe_metadata(child)
    elif isinstance(value, list):
        for child in value:
            _safe_metadata(child)
    elif isinstance(value, str):
        _check(value.isprintable() and not any(c in value for c in "/\\:"))
    elif value is not None:
        _numbers([value], 1)


def _validate(part, digest):
    _check(isinstance(part, dict))
    if "error" in part:
        if part["error"] in ("structure","external","units","topology","budget"):
            raise PartError(part["error"])
        raise PartError("rejected")
    tree = "components" in part
    _check(set(part) - {"components"} == {"schema", "units", "size", "bounds", "volume", "faces",
                         "features", "vertices", "triangles", "edges", "step_id"})
    _check(part["schema"] == "qcam.part/1")
    if part["step_id"] != digest:
        raise PartError("digest")
    _check(part["units"] in ("millimetre", "millimeter", "inch", "metre", "centimetre"))
    # OCP reports all geometry in mm, including inch-source files.
    size, box = part["size"], part["bounds"]
    _numbers(size, 3)
    _numbers(box, 6)
    for i, extent in enumerate(size):
        _check(0.001 <= extent <= 100000 and
               math.isclose(box[i+3] - box[i], extent, abs_tol=1e-7, rel_tol=0))
    _dimensions(part, ("volume",))
    vertices, triangles = part["vertices"], part["triangles"]
    _check(isinstance(vertices, list) and len(vertices) >= 9 and len(vertices) % 3 == 0)
    _numbers(vertices, len(vertices))
    for i, x in enumerate(vertices):
        _check(box[i % 3] - 1e-5 <= x <= box[i % 3 + 3] + 1e-5)
    _check(isinstance(triangles, list) and 0 < len(triangles) <= (280000 if tree else 180000) * 3)
    _indices(triangles, 3, len(vertices) // 3)
    _indices(part["edges"], 2, len(vertices) // 3)
    faces = part["faces"]
    _check(isinstance(faces, list) and 0 < len(faces) <= (8000 if tree else 4000))
    cursor = 0
    for face in faces:
        _check(isinstance(face, dict) and face["kind"] in
               ("Plane", "Cylinder", "Cone", "Sphere", "Torus", "Freeform"))
        _check(type(face["start"]) is int and face["start"] == cursor)
        count = face["count"]
        _check(type(count) is int and count > 0 and count % 3 == 0)
        cursor += count  # Face spans count flat index entries.
        _check(cursor <= len(triangles) and "area" in face)
        _dimensions(face, ("area", "radius"))
        if face["kind"] == "Plane":
            _numbers(face["normal"], 3)
        if face["kind"] == "Cylinder":
            _numbers(face["axis"], 3)
            _check("radius" in face)
        b = face["bounds"]
        if "extent" in face:
            _check(tree and face["extent"]=="envelope")
        _numbers(b, 6)
        _check(all(box[i]-1e-5 <= b[i] <= b[i+3] <= box[i+3]+1e-5 for i in range(3)))
    _check(cursor == len(triangles))
    _check(isinstance(part["features"], list) and len(part["features"]) <= len(faces))
    for feature in part["features"]:
        _feature(feature, len(faces))
    _safe_metadata(faces)
    _safe_metadata(part["features"])
    if tree:
        from . import structure
        structure.validate(part)
    return part


def _decode(data, digest):
    try:
        part = json.loads(data.decode("utf-8"), object_pairs_hook=_object,
                          parse_constant=_finite, parse_float=_finite)
        if digest is None:  # Only the hash-pinned internal plate reaches this branch.
            part.pop("slot_previews", None)
            part["step_id"] = None
        result = _validate(part, digest)
        if digest is None:
            del result["step_id"]
        return result
    except (ValueError, TypeError, KeyError, OverflowError, RecursionError, AttributeError):
        raise PartError("invalid_result") from None


def _cancelled(cancel):
    if cancel.is_set():
        raise PartError("cancelled")


def _stamp(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _source(path):
    try:
        info = path.stat()
        if not stat.S_ISREG(info.st_mode):
            raise PartError("unreadable")
        if info.st_size > _MAX_INPUT:
            raise PartError("too_large")
        with path.open("rb") as stream:
            data = stream.read(_MAX_INPUT + 1)
            if len(data) != info.st_size or _stamp(os.fstat(stream.fileno())) != _stamp(info):
                raise PartError("changed")
        return data, _stamp(info)
    except (OSError, ValueError):
        raise PartError("unreadable") from None


def _worker(reader_python, snapshot, output, cancel, *, tree=False, legacy=False, observe=False):
    try:
        if not reader_python or not Path(reader_python).is_absolute():
            raise PartError("reader_unavailable")
        if hashlib.sha256(_WORKER.read_bytes()).hexdigest() != _WORKER_SHA:
            raise PartError("reader_unavailable")
        if tree and hashlib.sha256(_ASSEMBLY.read_bytes()).hexdigest() != _ASSEMBLY_SHA:
            raise PartError("reader_unavailable")
        worker = _ASSEMBLY if tree else _WORKER
        if not tree and observe:
            if any(hashlib.sha256(_WORKER.with_name(k).read_bytes()).hexdigest()!=v
                   for k,v in _REGION_WORKERS.items()):
                raise PartError("reader_unavailable")
            worker = _WORKER.with_name("region_worker.py")
        _cancelled(cancel)
        process = subprocess.Popen(
            [os.fspath(reader_python), "-I", "-B", str(worker), str(snapshot), str(output),
             *(["--v1"] if tree and legacy else [])],
            cwd=str(snapshot.parent), shell=False, stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, ValueError, TypeError):
        raise PartError("reader_unavailable") from None
    try:
        deadline = time.monotonic() + _TIMEOUT
        while process.poll() is None:
            _cancelled(cancel)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise PartError("timeout")
            cancel.wait(min(0.05, remaining))
        _cancelled(cancel)
        if process.returncode:
            raise PartError("reader_unavailable")
    finally:
        try:
            if process.poll() is None:
                process.kill()
        finally:
            process.wait()


def _result(output, digest):
    try:
        info = output.lstat()
        _check(stat.S_ISREG(info.st_mode))
        if info.st_size > _MAX_OUTPUT:
            raise PartError("output_limit")
        with output.open("rb") as stream:
            data = stream.read(_MAX_OUTPUT + 1)
        _check(len(data) == info.st_size)
    except OSError:
        raise PartError("invalid_result") from None
    return _decode(data, digest)


def _plane_receipt(path):
    try:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= _MAX_PLANES:
            return None
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        stamp = _stamp(info)
        with os.fdopen(os.open(path, flags), "rb") as stream:
            if _stamp(os.fstat(stream.fileno())) != stamp:
                return None
            data = stream.read(_MAX_PLANES + 1)
            if (len(data) == info.st_size and _stamp(os.fstat(stream.fileno())) == stamp
                    and _stamp(path.lstat()) == stamp):
                return data
    except OSError:
        return None


def read_part(path, *, reader_python, cancel, assemblies=False, legacy=False, observations=None,
              plane_observations=None) -> dict:
    """Review a private snapshot and publish only while the original is unchanged."""
    _cancelled(cancel)
    try:
        source = Path(path)
    except (ValueError, TypeError):
        raise PartError("unreadable") from None
    if source.suffix.lower() not in (".step", ".stp"):
        raise PartError("unsupported")
    raw, stamp = _source(source)
    # Dispatch only. XDE, not the presence of a word, must resolve every instance.
    tree = bool(re.search(rb"=\s*NEXT_ASSEMBLY_USAGE_OCCURRENCE\s*\(",raw,re.I))
    if tree and not assemblies:
        raise PartError("workspace")
    digest = hashlib.sha256(raw).hexdigest()
    raw_planes = None
    try:
        with tempfile.TemporaryDirectory(prefix="qcam-step-") as directory:
            snapshot = Path(directory).absolute() / ("input" + source.suffix)
            output = snapshot.with_name("result.json")
            with snapshot.open("xb") as stream:
                stream.write(raw)
            snapshot.chmod(0o400)
            if snapshot.read_bytes() != raw:
                raise PartError("changed")
            observe = not tree and observations is not None
            _worker(reader_python, snapshot, output, cancel, tree=tree, legacy=legacy, observe=observe)
            part = _result(output, digest)
            _check(tree == ("components" in part))
            _cancelled(cancel)
            if observe:
                from . import regions
                receipt = snapshot.with_name("regions.json")
                _check(stat.S_ISREG(receipt.lstat().st_mode))
                with receipt.open("rb") as stream:
                    raw_regions = stream.read(regions.LIMIT+1)
                try:
                    regions.decode(raw_regions,digest,part)
                except ValueError:
                    raise PartError("invalid_result") from None
                if plane_observations is not None:
                    raw_planes = _plane_receipt(snapshot.with_name("planes.json"))
            try:
                current, now = _source(source)
            except PartError:
                raise PartError("changed") from None
            if current != raw or now != stamp or snapshot.read_bytes() != raw:
                raise PartError("changed")
    except OSError:
        raise PartError("temporary") from None
    _cancelled(cancel)
    if observe:
        observations.append(raw_regions)
        if raw_planes is not None:
            plane_observations.append(raw_planes)
    return part

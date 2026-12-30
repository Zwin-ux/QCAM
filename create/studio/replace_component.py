"""Build a verified display replacement for a bundled assembly component."""

from base64 import b64encode
from importlib import import_module
import json
import math
from pathlib import Path
from struct import error as StructError
import sys

if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    sys.path[:0] = [str(root), str(root / "engine")]

import project
import schema
from studio import assembly_data as data


MAX_REQUEST = 8192
MAX_VERTEX_BYTES = 1024 * 1024
_STRIDE = data.VERTEX.size
_TRIANGLE = 3 * _STRIDE
_REQUEST_ERROR = "Send one component specification within 8 KiB."
_VERIFY_ERROR = "Could not verify the original assembly component and its placement."


class ReplacementError(ValueError):
    """A fixed diagnostic suitable for the worker response."""


def _require(ok, message=_VERIFY_ERROR):
    if not ok:
        raise ReplacementError(message)


def decode(raw):
    """Admit one bounded worker request with no extra arguments or duplicate keys."""
    _require(type(raw) is bytes and 0 < len(raw) <= MAX_REQUEST, _REQUEST_ERROR)
    try:
        document = json.loads(raw.decode("utf-8"), object_pairs_hook=schema._unique)
    except (ValueError, RecursionError, OverflowError):
        raise ReplacementError(_REQUEST_ERROR) from None
    _require(type(document) is dict and set(document) == {"spec"}, _REQUEST_ERROR)
    return schema.validate(document["spec"])


def _check_bodies(scene, meta, packed):
    """Bind every measured neighbor to the actual project on screen."""
    from tools.build_projects import triangles

    groups = list(dict.fromkeys(body.group for body in scene.bodies))
    _require(groups == meta["groups"] and len(scene.bodies) == len(meta["bodies"]))
    cursor = data.HEADER.size + len(scene.bodies) * data.PART.size
    view = memoryview(packed)
    for i, body in enumerate(scene.bodies):
        group = groups.index(body.group)
        reference = meta["bodies"][i]
        _require(
            (body.name, group, body.material, list(body.explode))
            == (reference["name"], reference["group"], reference["material"], reference["explode"])
        )
        color, rough = data.MATERIALS[body.material]
        part = data.PART.pack(
            *body.explode, group + 1, *(value / 255 for value in bytes.fromhex(color)), rough
        )
        offset = data.HEADER.size + i * data.PART.size
        _require(view[offset : offset + data.PART.size] == part)
        start = cursor
        for _, triangle in triangles(body.located(), i):
            _require(view[cursor : cursor + _TRIANGLE] == triangle)
            cursor += _TRIANGLE
        _require(cursor > start)
    _require(cursor == len(packed))


def _mesh(solid, index):
    from tools.build_projects import triangles

    payload = bytearray()
    bounds = [math.inf] * 3 + [-math.inf] * 3
    for points, raw in triangles(solid, index):
        _require(
            len(raw) == _TRIANGLE and len(payload) + len(raw) <= MAX_VERTEX_BYTES,
            "The replacement exceeds the display mesh limit.",
        )
        for record in data.VERTEX.iter_unpack(raw):
            _require(
                all(map(math.isfinite, record))
                and record[3] == index
                and record[7] == 0
                and math.isclose(math.hypot(*record[4:7]), 1, rel_tol=0, abs_tol=2e-6),
                "The replacement contains invalid display vertices.",
            )
        for point in points:
            for axis, value in enumerate(point):
                bounds[axis] = min(bounds[axis], value)
                bounds[axis + 3] = max(bounds[axis + 3], value)
        payload.extend(raw)
    _require(payload, "The replacement contains no display triangles.")
    return payload, [round(value, 5) for value in bounds]


def replace(name, spec, *, folder=data.FOLDER):
    """Return a placed revision and the overlap check from one local CAD build."""
    _require(type(name) is str and name in data.NAMES, "Choose a bundled project.")
    target = schema.validate(spec)
    _require(project.has_step(), "Component replacement requires the pinned local STEP kernel.")
    try:
        meta, _, packed = data.read(name, folder)
    except (OSError, ValueError, TypeError, OverflowError, KeyError, StructError, RecursionError):
        raise ReplacementError("Could not read the bundled assembly.") from None

    from studio import component_fit

    source = import_module("studio.assemblies." + name)
    _require(target["kind"] == source.EDITABLE["spec"]["kind"], "Keep the original component family.")
    report, scene, installed, overlaps = component_fit.study(name, target, source)
    _check_bodies(scene, meta, packed)
    binding = meta["editable"]
    index = binding["id"]
    _require(report["component"]["id"] == index and report["original"]["spec"] == binding["spec"])
    _require(
        math.isclose(report["original"]["volume_mm3"], binding["volume_mm3"], rel_tol=1e-8, abs_tol=1e-6)
    )
    vertices, box = _mesh(installed, index)
    _require(max(abs(a - b) for a, b in zip(box, report["replacement"]["bounds_mm"])) < 0.25)
    # Retain the measured volumes even if some display meshes exceed the
    # aggregate budget. Give larger overlaps priority and never add volumes.
    witnesses = []
    remaining = MAX_VERTEX_BYTES - len(vertices)
    for peer in sorted(report["neighbors"], key=lambda p: -p["replacement_mm3"]):
        if remaining < _TRIANGLE or len(witnesses) == 32 or not peer["replacement_mm3"]:
            break
        j = peer["id"]
        try:
            raw, extent = _mesh(overlaps[j], index)
        except ReplacementError:
            continue
        if len(raw) <= remaining:
            remaining -= len(raw)
            witnesses.append(dict(peer=j, box=extent, vertices=b64encode(raw).decode("ascii")))
    return {
        "id": index,
        "spec": dict(target, units="mm"),
        "volume_mm3": report["replacement"]["volume_mm3"],
        "triangles": len(vertices) // _TRIANGLE,
        "vertices": b64encode(vertices).decode("ascii"),
        "assembly_sha256": meta["sha256"],
        "report": report,
        "witnesses": witnesses,
    }


def main():
    try:
        _require(len(sys.argv) == 2 and sys.argv[1] in data.NAMES, "Choose a bundled project.")
        spec = decode(sys.stdin.buffer.read(MAX_REQUEST + 1))
        result = replace(sys.argv[1], spec)
        status = 0
    except (ReplacementError, schema.Invalid) as exc:
        result, status = {"error": str(exc)}, 1
    except Exception:
        result, status = {"error": "Could not build a verified component replacement."}, 1
    print(json.dumps(result, ensure_ascii=True, allow_nan=False, separators=(",", ":")))
    return status


if __name__ == "__main__":
    sys.exit(main())

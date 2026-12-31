"""Build one checked manual design in a fresh working directory. No client or machine I/O."""

from hashlib import sha256
import json
import math
import os
from pathlib import Path
import stat
import sys

if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    sys.path[:0] = [str(root), str(root / "engine")]

import design_plan
from studio import assembly_data as data

PLAN_LIMIT = 256 * 1024
STEP_LIMIT = 24 * 1024 * 1024
MESH_LIMIT = 16 * 1024 * 1024
REPLY_LIMIT = 64 * 1024
ERROR = "Couldn’t verify the design. Check dimensions and intersections."


def _require(ok):
    if not ok:
        raise ValueError(ERROR)


def _stage(entry):
    bounds, volume = entry["bounds_mm"], entry["volume_mm3"]
    _require(type(bounds) in (list, tuple) and len(bounds) == 6)
    _require(all(type(v) in (float, int) and abs(v) <= 500.00001 for v in bounds))
    _require(all(lo < hi for lo, hi in zip(bounds, bounds[3:])))
    _require(type(volume) in (float, int) and 0 < volume <= 1_000_000_001)
    return dict(bounds_mm=list(bounds), volume_mm3=volume)


def material(name):
    color, rough = data.MATERIALS[name]
    return data.PART.pack(0, 0, 0, 1, *(c / 255 for c in bytes.fromhex(color)), rough)


def mesh_bytes(model, finish="silver"):
    from tools.build_projects import triangles

    packed = bytearray()
    for _, tri in triangles(model, 0):
        _require(len(packed) + len(tri) + data.HEADER.size + data.PART.size <= MESH_LIMIT)
        packed.extend(tri)
    _require(len(packed) > 0 and not len(packed) % 96)
    return data.HEADER.pack(b"QCM1", 1, len(packed) // data.VERTEX.size, 1) + material(finish) + packed


def verify_mesh(mesh, bounds, finish="silver"):
    _require(type(mesh) is bytes and len(mesh) <= MESH_LIMIT)
    offset = data.HEADER.size
    first = offset + data.PART.size
    _require(len(mesh) > first and not (len(mesh) - first) % 96)
    _require(data.HEADER.unpack_from(mesh) == (b"QCM1", 1, (len(mesh) - first) // data.VERTEX.size, 1))
    _require(mesh[offset:first] == material(finish))
    low = [math.inf] * 3
    high = [-math.inf] * 3
    for x, y, z, index, nx, ny, nz, pad in data.VERTEX.iter_unpack(mesh[first:]):
        _require(index == pad == 0 and 0.98 < nx * nx + ny * ny + nz * nz < 1.02)
        for j, value in enumerate((x, y, z)):
            _require(bounds[j] - 0.25 <= value <= bounds[j + 3] + 0.25)
            low[j] = min(value, low[j])
            high[j] = max(value, high[j])
    _require(max(abs(a - b) for a, b in zip(low + high, bounds)) <= 0.25)


def build(plan, folder):
    return build_model(plan, folder)[1]


def build_model(plan, folder):
    """Keep the verified, reopened solid available for in-worker geometry checks."""
    import design_solid

    _require(not any(folder.iterdir()))
    model, details = design_solid.build(plan, folder)
    _require(details["solids"] == 1 and len(details["stages"]) == len(plan["features"]))
    step = data._read(folder, "model.step", STEP_LIMIT)
    _require(step.startswith(b"ISO-10303-21;") and step.rstrip().endswith(b"END-ISO-10303-21;"))
    stage = _stage(details)
    stages = [_stage(v) for v in details["stages"]]
    for key in stage:
        if key == "bounds_mm":
            _require(math.dist(stages[-1][key], stage[key]) < 1e-4)
        else:
            _require(math.isclose(stages[-1][key], stage[key], abs_tol=1e-5, rel_tol=1e-7))
    mesh = mesh_bytes(model)
    with (folder / "part.mesh").open("xb") as f:
        f.write(mesh)
    return model, dict(
        plan=sha256(design_plan.dumps(plan)).hexdigest(),
        step=sha256(step).hexdigest(),
        mesh=sha256(mesh).hexdigest(),
        geometry=stage,
        stages=stages,
    )


def verify(raw, plan, folder):
    """The displayed triangles and STEP export must belong to this exact input."""
    _require(type(raw) is bytes and 0 < len(raw) <= REPLY_LIMIT)
    result = json.loads(raw)
    _require(type(result) is dict and set(result) == {"plan", "mesh", "step", "geometry", "stages"})
    _require(result["plan"] == sha256(design_plan.dumps(plan)).hexdigest())
    step = data._read(folder, "model.step", STEP_LIMIT)
    mesh = data._read(folder, "part.mesh", MESH_LIMIT)
    _require(sha256(step).hexdigest() == result["step"] and sha256(mesh).hexdigest() == result["mesh"])
    _require(step.startswith(b"ISO-10303-21;") and step.rstrip().endswith(b"END-ISO-10303-21;"))
    _require(type(result["stages"]) is list and len(result["stages"]) == len(plan["features"]))
    prev = 0
    for info, feature in zip(result["stages"], plan["features"]):
        amount = _stage(info)["volume_mm3"]
        _require(amount > prev if feature["op"] == "pad" else amount < prev)
        prev = amount
    bounds = _stage(result["geometry"])["bounds_mm"]
    _require(math.isclose(prev, result["geometry"]["volume_mm3"], abs_tol=1e-5, rel_tol=1e-7))
    _require(math.dist(result["stages"][-1]["bounds_mm"], bounds) < 1e-4)
    verify_mesh(mesh, bounds)
    return result


def export_inputs(kind, plan, folder, receipt):
    """Keep editable recovery available even if a derived file was lost."""
    source = design_plan.dumps(plan)
    _require(sha256(source).hexdigest() == receipt["plan"])
    if kind == "qdesign":
        return source, None, None
    step = data._read(folder, "model.step", STEP_LIMIT)
    _require(sha256(step).hexdigest() == receipt["step"])
    if kind == "step":
        return source, step, None
    mesh = data._read(folder, "part.mesh", MESH_LIMIT)
    _require(sha256(mesh).hexdigest() == receipt["mesh"])
    return source, step, mesh


def export_file(kind, plan, folder, receipt, finish):
    from delivery_formats import design_export

    source, step, mesh = export_inputs(kind, plan, folder, receipt)
    if kind == "qdesign":
        return source
    if kind == "step":
        return step
    verify_mesh(mesh, receipt["geometry"]["bounds_mm"])
    first = data.HEADER.size + data.PART.size
    records = data.VERTEX.iter_unpack(memoryview(mesh)[first:])
    vertices = (v[:3] for v in records)
    return design_export(kind, source, step, zip(vertices, vertices, vertices), data.MATERIALS[finish])


def main():
    os.umask(0o077)
    try:
        folder = Path.cwd()
        info = folder.lstat()
        comparison = sys.argv[1:] == ["--compare"]
        _require(
            (len(sys.argv) == 1 or comparison)
            and folder.name.startswith("qcam-design-")
            and stat.S_ISDIR(info.st_mode)
            and info.st_uid == os.getuid()
            and not info.st_mode & 0o077
        )
        import project

        if not project.has_step():
            raise ValueError("Sketching requires cadquery-ocp 7.7.2 in the local STEP environment.")
        if comparison:
            from studio import design_pair

            payload = sys.stdin.buffer.read(design_pair.LIMIT + 1)
            report = design_pair.build(payload, folder)
        else:
            payload = sys.stdin.buffer.read(PLAN_LIMIT + 1)
            _require(0 < len(payload) <= PLAN_LIMIT)
            plan = design_plan.loads(payload.decode("utf-8"))
            report = build(plan, folder)
        print(json.dumps(report, allow_nan=False, separators=(",", ":")))
        return 0
    except ValueError as exc:
        message = str(exc)
        if not message.isprintable() or "/" in message or "\\" in message or len(message) > 230:
            message = ERROR
    except Exception:
        message = ERROR
    print(json.dumps(dict(error=message)))
    return 1


if __name__ == "__main__":
    sys.exit(main())

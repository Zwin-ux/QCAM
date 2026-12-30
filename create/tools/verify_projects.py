#!/usr/bin/env python3
"""Independently verify the packed QCAM display assemblies with pinned Open CASCADE."""

import argparse
from hashlib import sha256
from importlib import import_module
import json
import math
import os
from pathlib import Path
from struct import Struct, error as StructError
import sys
from tempfile import TemporaryDirectory
from typing import NamedTuple

if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    sys.path[:0] = [str(root), str(root / "engine")]

import project
import schema
from studio import assembly_data as data


_POSITION = Struct("<3f")
_DEFLECTION_MM = 0.115
_ANGLE = 0.22
_BOUND_GAP_MM = 0.25
_VERTEX_BYTES = data.VERTEX.size
_TRIANGLE_BYTES = 3 * _VERTEX_BYTES


class Block(NamedTuple):
    start: int
    end: int
    bounds: tuple[float, ...]
    signed_volume: float

    @property
    def triangles(self):
        return (self.end - self.start) // _TRIANGLE_BYTES


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _bad_constant(_value):
    raise ValueError("Non-finite manifest number.")


def read_pack(name, folder):
    """Check the supplied pair without importing any code from its directory."""
    try:
        _, raw, payload = data.read(name, folder)
        meta = json.loads(raw, object_pairs_hook=schema._unique, parse_constant=_bad_constant)
        count = meta["triangles"]
        volume = meta["editable"]["volume_mm3"]
        _require(type(count) is int and count > 0, "Invalid manifest triangle count.")
        _require(
            type(volume) in (int, float) and math.isfinite(volume) and volume > 0, "Invalid editable volume."
        )
    except (OSError, ValueError, TypeError, OverflowError, KeyError, StructError, RecursionError) as err:
        raise ValueError("Invalid assembly manifest or mesh file.") from err
    return meta, raw, payload


def _double_area_square(a, b, c):
    ux, uy, uz = (b[i] - a[i] for i in range(3))
    vx, vy, vz = (c[i] - a[i] for i in range(3))
    return (uy * vz - uz * vy) ** 2 + (uz * vx - ux * vz) ** 2 + (ux * vy - uy * vx) ** 2


def _six_volume(a, b, c):
    return (
        a[0] * (b[1] * c[2] - b[2] * c[1])
        + a[1] * (b[2] * c[0] - b[0] * c[2])
        + a[2] * (b[0] * c[1] - b[1] * c[0])
    )


def scan_mesh(meta, payload):
    """Inspect every packed record and return contiguous per-body mesh evidence."""
    body_count = len(meta["bodies"])
    start = data.HEADER.size + body_count * data.PART.size
    _require(len(payload) == start + meta["triangles"] * _TRIANGLE_BYTES, "Truncated triangle stream.")
    result = []
    index, block_start = -1, start
    low, high, volumes = [], [], []
    for offset in range(start, len(payload), _TRIANGLE_BYTES):
        rows = tuple(data.VERTEX.unpack_from(payload, offset + i * _VERTEX_BYTES) for i in range(3))
        owner = rows[0][3]
        _require(
            math.isfinite(owner) and 0 <= owner < body_count and owner.is_integer(),
            "Invalid triangle body index.",
        )
        if owner != index:
            _require(owner == index + 1, "Mesh bodies are out of program order.")
            if index >= 0:
                result.append(Block(block_start, offset, tuple(low + high), math.fsum(volumes) / 6))
            index, block_start = int(owner), offset
            low, high, volumes = [math.inf] * 3, [-math.inf] * 3, []
        for x, y, z, body, nx, ny, nz, unused in rows:
            _require(all(map(math.isfinite, (x, y, z, body, nx, ny, nz, unused))), "Non-finite mesh data.")
            _require(body == owner and unused == 0, "Invalid triangle body or padding.")
            _require(abs(nx * nx + ny * ny + nz * nz - 1) <= 3e-6, "Non-unit mesh normal.")
            low[0], low[1], low[2] = min(low[0], x), min(low[1], y), min(low[2], z)
            high[0], high[1], high[2] = max(high[0], x), max(high[1], y), max(high[2], z)
        a, b, c = rows
        _require(_double_area_square(a, b, c) >= 1e-16, "Degenerate packed triangle.")
        volumes.append(_six_volume(a, b, c))
    if index >= 0:
        result.append(Block(block_start, len(payload), tuple(low + high), math.fsum(volumes) / 6))
    _require(len(result) == body_count, "A manifest body has no packed geometry.")
    return result


def _match_faces(shape, packed, block):
    """Re-tessellate the trusted CAD solid and compare all oriented face records."""
    from OCP.BRep import BRep_Tool
    from OCP.BRepLib import BRepLib_ToolTriangulatedShape
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.TopAbs import TopAbs_FACE, TopAbs_REVERSED
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopLoc import TopLoc_Location
    from OCP.TopoDS import TopoDS

    mesher = BRepMesh_IncrementalMesh(shape, _DEFLECTION_MM, False, _ANGLE, False)
    _require(mesher.IsDone(), "Independent face tessellation failed.")
    offset = block.start
    explorer = TopExp_Explorer(shape, TopAbs_FACE)
    while explorer.More():
        face = TopoDS.Face_s(explorer.Current())
        explorer.Next()
        location = TopLoc_Location()
        triangles = BRep_Tool.Triangulation_s(face, location)
        _require(triangles is not None, "No independent face tessellation.")
        BRepLib_ToolTriangulatedShape.ComputeNormals_s(face, triangles)
        pose = location.Transformation()
        direction = -1 if face.Orientation() == TopAbs_REVERSED else 1
        points, normals = [None], [None]
        for j in range(1, triangles.NbNodes() + 1):
            position = triangles.Node(j).Transformed(pose).Coord()
            points.append(_POSITION.unpack(_POSITION.pack(*position)))
            normals.append(tuple(direction * v for v in triangles.Normal(j).Transformed(pose).Coord()))
        for j in range(1, triangles.NbTriangles() + 1):
            a, b, c = triangles.Triangle(j).Get()
            if direction == -1:
                b, c = c, b
            if _double_area_square(points[a], points[b], points[c]) < 1e-16:
                continue
            _require(offset < block.end, "Too few packed triangles for the regenerated body.")
            for node in (a, b, c):
                record = data.VERTEX.unpack_from(packed, offset)
                _require(record[:3] == points[node], "Packed vertex disagrees with regenerated geometry.")
                _require(
                    math.dist(record[4:7], normals[node]) <= 2e-6,
                    "Packed normal disagrees with regenerated geometry.",
                )
                offset += _VERTEX_BYTES
    _require(offset == block.end, "Extra packed triangles after the regenerated body.")


def _solid_measurements(solid):
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    from OCP.TopAbs import TopAbs_SOLID

    _require(
        solid.ShapeType() == TopAbs_SOLID and BRepCheck_Analyzer(solid).IsValid(),
        "Not a valid solid in the fresh CAD assembly.",
    )
    volume, area = GProp_GProps(), GProp_GProps()
    BRepGProp.VolumeProperties_s(solid, volume)
    BRepGProp.SurfaceProperties_s(solid, area)
    bounds = Bnd_Box()
    BRepBndLib.AddOptimal_s(solid, bounds, False, False)
    size, surface_area = volume.Mass(), area.Mass()
    _require(
        math.isfinite(size) and size > 0 and math.isfinite(surface_area) and surface_area > 0,
        "Invalid analytic OCP volume or surface area.",
    )
    return bounds.Get(), size, surface_area


def _verify_body(body, item, group, index, packed, block):
    _require(
        item["name"] == body.name
        and item["group"] == group
        and item["material"] == body.material
        and item["explode"] == list(body.explode),
        "Manifest body identity differs from the fresh assembly.",
    )
    rgb, roughness = data.MATERIALS[body.material]
    part = data.PART.pack(*body.explode, group + 1, *(v / 255 for v in bytes.fromhex(rgb)), roughness)
    offset = data.HEADER.size + index * data.PART.size
    _require(
        packed[offset : offset + data.PART.size] == part, "Packed material, group or explode vector differs."
    )
    _require(
        [round(value, 5) for value in block.bounds] == item["box"], "Packed bounds differ from the manifest."
    )
    shape = body.located()
    bounds, volume, area = _solid_measurements(shape)
    gap = max(abs(a - b) for a, b in zip(bounds, block.bounds))
    _require(gap <= _BOUND_GAP_MM, "Packed bounds differ from the independent CAD bounds.")
    _require(
        0 < block.signed_volume and abs(block.signed_volume - volume) <= 2 * _DEFLECTION_MM * area,
        "Packed signed volume is inconsistent with the CAD body.",
    )
    _match_faces(shape, packed, block)
    return {
        "id": index,
        "group": body.group,
        "name": body.name,
        "material": body.material,
        "triangles": block.triangles,
        "mesh_bounds_mm": list(block.bounds),
        "cad_bounds_mm": list(bounds),
        "mesh_volume_mm3": block.signed_volume,
        "cad_volume_mm3": volume,
        "bounds_gap_mm": gap,
    }


def _verify_editable(meta, selected, bodies, scratch):
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.STEPControl import STEPControl_Reader

    import exact
    from studio.assemblies.scene import Scene

    matches = [
        i for i, body in enumerate(bodies) if (body.group, body.name) == (selected["group"], selected["name"])
    ]
    _require(matches == [meta["id"]], "Editable body identity has changed.")
    spec = schema.validate(selected["spec"])
    _require(dict(spec, units="mm") == meta["spec"], "Editable dimension recipe has changed.")
    local = Scene.move(bodies[meta["id"]].shape, (0, 0, spec["thickness"] / 2))
    expected = exact._verify(local, spec)
    with TemporaryDirectory(dir=scratch, prefix="editable-") as tmp:
        destination = Path(tmp)
        exact.build(spec, destination)
        path = destination / "model.step"
        step_hash = sha256(path.read_bytes()).hexdigest()
        with exact._step_session():
            reader = STEPControl_Reader()
            _require(
                reader.ReadFile(str(path)) == IFSelect_RetDone,
                "Published editable STEP could not be reopened.",
            )
            _require(
                reader.NbRootsForTransfer() == 1 and reader.TransferRoots() == 1,
                "Published editable STEP did not contain one model.",
            )
            step = exact._verify(reader.OneShape(), spec)
    _require(
        math.isclose(expected["volume_mm3"], meta["volume_mm3"], rel_tol=1e-9, abs_tol=1e-7)
        and math.isclose(expected["volume_mm3"], step["volume_mm3"], rel_tol=1e-9, abs_tol=1e-7)
        and math.dist(expected["bounds_mm"], step["bounds_mm"]) <= 1e-7,
        "Editable solid, manifest and STEP readback differ.",
    )
    return {
        "id": meta["id"],
        "group": selected["group"],
        "name": selected["name"],
        "spec": meta["spec"],
        "step_sha256": step_hash,
        "step_reopened": step,
    }


def verify_project(name, folder, scratch):
    """Bind one packed project to a fresh assembly from the trusted source tree."""
    from studio.assemblies.scene import Scene

    meta, raw, packed = read_pack(name, folder)
    blocks = scan_mesh(meta, packed)
    source = import_module("studio.assemblies." + name)
    scene = Scene()
    source.build(scene)
    groups = list(dict.fromkeys(body.group for body in scene.bodies))
    _require(
        (meta["title"], meta["summary"], meta["view"], meta["groups"])
        == (source.TITLE, source.SUMMARY, list(source.VIEW), groups),
        "Fresh assembly header differs.",
    )
    _require(len(scene.bodies) == len(meta["bodies"]), "Fresh assembly has a different body count.")
    bodies = []
    for index, (body, item, block) in enumerate(zip(scene.bodies, meta["bodies"], blocks)):
        try:
            bodies.append(_verify_body(body, item, groups.index(body.group), index, packed, block))
        except ValueError as err:
            raise ValueError(f"Body {index + 1} ({body.name}). {err}") from err
    editable = _verify_editable(meta["editable"], source.EDITABLE, scene.bodies, scratch)
    return {
        "id": name,
        "groups": groups,
        "triangles": meta["triangles"],
        "bodies": bodies,
        "total_body_volume_mm3": math.fsum(body["cad_volume_mm3"] for body in bodies),
        "max_bounds_gap_mm": max(body["bounds_gap_mm"] for body in bodies),
        "editable": editable,
        "manifest_sha256": sha256(raw).hexdigest(),
        "mesh_sha256": sha256(packed).hexdigest(),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--projects", type=Path, required=True, help="Directory with the bundled JSON and mesh pairs"
    )
    parser.add_argument("--report", type=Path, help="Create a fresh pathless JSON evidence file")
    args = parser.parse_args()
    if not project.has_step():
        parser.exit(1, "Verification requires the pinned cadquery-ocp environment.\n")
    os.umask(0o077)
    results = []
    failed = False
    with TemporaryDirectory(prefix="qcam-verify-projects-") as scratch:
        for name in data.NAMES:
            try:
                result = verify_project(name, args.projects, scratch)
            except (OSError, ValueError, RuntimeError) as err:
                print(
                    f"{name} failed. {err if isinstance(err, ValueError) else 'Local CAD verification failed.'}",
                    file=sys.stderr,
                    flush=True,
                )
                failed = True
                continue
            results.append(result)
            print(
                f"{name} verified. {len(result['groups'])} groups, {len(result['bodies'])} solids, "
                f"{result['triangles']} triangles, editable STEP reopened.",
                flush=True,
            )
    if failed:
        return 1
    if args.report is not None:
        try:
            with args.report.open("x", encoding="utf-8") as output:
                json.dump(
                    dict(format="qcam.assembly-verification/1", cadquery_ocp=project.OCP, projects=results),
                    output,
                    ensure_ascii=False,
                    sort_keys=True,
                    allow_nan=False,
                    indent=2,
                )
                output.write("\n")
        except OSError:
            parser.exit(1, "Could not create a fresh verification report.\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())

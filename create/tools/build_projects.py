#!/usr/bin/env python3
"""Tessellate original display assemblies with the isolated STEP environment."""

import argparse
from hashlib import sha256
import importlib
import json
import math
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "engine")]

from OCP.BRep import BRep_Tool
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepGProp import BRepGProp
from OCP.BRepLib import BRepLib_ToolTriangulatedShape
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.GProp import GProp_GProps
from OCP.TopAbs import TopAbs_FACE, TopAbs_REVERSED
from OCP.TopExp import TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS

import exact
import schema
from studio import assembly_data as data
from studio.assemblies.scene import Scene


def triangles(shape, index):
    mesh = BRepMesh_IncrementalMesh(shape, 0.115, False, 0.22, False)
    if not mesh.IsDone():
        raise ValueError("Body meshing failed.")
    faces = TopExp_Explorer(shape, TopAbs_FACE)
    while faces.More():
        face = TopoDS.Face_s(faces.Current())
        faces.Next()
        reverse = face.Orientation() == TopAbs_REVERSED
        loc = TopLoc_Location()
        tri = BRep_Tool.Triangulation_s(face, loc)
        BRepLib_ToolTriangulatedShape.ComputeNormals_s(face, tri)
        pose = loc.Transformation()
        points = [None]
        packed = [None]
        for i in range(1, tri.NbNodes() + 1):
            pos = tri.Node(i).Transformed(pose).Coord()
            nx, ny, nz = tri.Normal(i).Transformed(pose).Coord()
            if reverse:
                nx, ny, nz = -nx, -ny, -nz
            p = data.VERTEX.pack(*pos, index, nx, ny, nz, 0)
            points.append(data.VERTEX.unpack(p)[:3])
            packed.append(p)
        for i in range(1, tri.NbTriangles() + 1):
            a, b, c = tri.Triangle(i).Get()
            if reverse:
                b, c = c, b
            p, q, r = points[a], points[b], points[c]
            ax, ay, az = q[0] - p[0], q[1] - p[1], q[2] - p[2]
            bx, by, bz = r[0] - p[0], r[1] - p[1], r[2] - p[2]
            if (ay * bz - az * by) ** 2 + (az * bx - ax * bz) ** 2 + (ax * by - ay * bx) ** 2 < 1e-16:
                continue
            yield (p, q, r), packed[a] + packed[b] + packed[c]


def binding(module, items):
    item = module.EDITABLE
    chosen = [(i, b) for i, b in enumerate(items) if b.group == item["group"] and b.name == item["name"]]
    if len(chosen) != 1:
        raise ValueError("Choose exactly one editable component.")
    i, body = chosen[0]
    spec = dict(schema.validate(item["spec"]), units="mm")
    info = exact._verify(Scene.move(body.shape, (0, 0, spec["thickness"] / 2)), spec)
    return dict(id=i, spec=spec, volume_mm3=info["volume_mm3"])


def pack(name, folder):
    if name not in data.NAMES:
        raise ValueError("Unknown assembly")
    module = importlib.import_module("studio.assemblies." + name)
    scene = Scene()
    module.build(scene)
    groups = list(dict.fromkeys(body.group for body in scene.bodies))
    editable = binding(module, scene.bodies)
    parts = bytearray()
    geometry = bytearray()
    bodies = []
    for i, body in enumerate(scene.bodies):
        solid = body.located()
        volume = GProp_GProps()
        BRepGProp.VolumeProperties_s(solid, volume)
        if not BRepCheck_Analyzer(solid).IsValid() or not math.isfinite(volume.Mass()) or volume.Mass() <= 0:
            raise ValueError("Invalid volume in " + body.name)
        group = groups.index(body.group)
        rgb, rough = data.MATERIALS[body.material]
        parts += data.PART.pack(*body.explode, group + 1, *(c / 255 for c in bytes.fromhex(rgb)), rough)
        point_set = set()
        for points, raw in triangles(solid, i):
            point_set.update(points)
            geometry += raw
        if not point_set:
            raise ValueError("No mesh in " + body.name)
        axes = tuple(zip(*point_set))
        bounds = [round(f(axis), 5) for f in (min, max) for axis in axes]
        bodies.append(
            dict(group=group, name=body.name, material=body.material, box=bounds, explode=body.explode)
        )
    vertices = len(geometry) // data.VERTEX.size
    payload = data.HEADER.pack(b"QCM1", len(bodies), vertices, len(groups)) + parts + geometry
    meta = dict(
        format="qcam.assembly/1",
        id=name,
        title=module.TITLE,
        summary=module.SUMMARY,
        view=module.VIEW,
        bodies=bodies,
        groups=groups,
        triangles=vertices // 3,
        editable=editable,
        sha256=sha256(payload).hexdigest(),
    )
    with (folder / (name + ".mesh")).open("xb") as f:
        f.write(payload)
    with (folder / (name + ".json")).open("x", encoding="utf-8") as f:
        json.dump(meta, f, sort_keys=True, allow_nan=False, ensure_ascii=False, separators=(",", ":"))
        f.write("\n")
    data.read(name, folder)
    print(
        name,
        len(groups),
        "groups",
        len(bodies),
        "solids",
        vertices // 3,
        "triangles",
        len(payload),
        "bytes",
        flush=True,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--only", choices=data.NAMES)
    args = parser.parse_args()
    os.umask(0o077)
    args.destination.mkdir(mode=0o700, parents=True, exist_ok=True)
    for name in [args.only] if args.only else data.NAMES:
        pack(name, args.destination)


if __name__ == "__main__":
    main()

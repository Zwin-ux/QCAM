"""Stream one validated solid at a time from a bundled project definition.

Used by the headless recorder and the optional desktop rebuild. Construction
takes place in the same isolated OCCT environment as local part generation.
"""

import base64
from hashlib import sha256
import importlib
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "engine"), str(ROOT / "tools")]

from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps

import build_projects
from studio import assembly_data as data
from studio.assemblies.scene import Scene


def compile_live(reference, emit):
    """Mesh and emit each resolved solid after all its machining features exist."""
    name = reference["id"]
    data.check(name in data.NAMES)
    module = importlib.import_module("studio.assemblies." + name)
    groups = reference["groups"]
    expected = reference["bodies"]
    vertex_hash = sha256()
    parts = bytearray()
    total = 0

    # A seat can be cut using a later mate. Emitting from Scene.add would
    # show unmachined stock and bind that older shape to the final proof.
    scene = Scene()
    module.build(scene)
    data.check(len(scene.bodies) == len(expected))
    data.check(build_projects.binding(module, scene.bodies) == reference["editable"])
    for index, b in enumerate(scene.bodies):
        prior = expected[index]
        group = groups.index(b.group)
        data.check(
            (group, b.name, b.material, list(b.explode))
            == (prior["group"], prior["name"], prior["material"], prior["explode"])
        )
        solid = b.located()
        props = GProp_GProps()
        BRepGProp.VolumeProperties_s(solid, props)
        data.check(BRepCheck_Analyzer(solid).IsValid() and 0 < props.Mass() < 1e12)
        color, rough = data.MATERIALS[b.material]
        part = data.PART.pack(*b.explode, group + 1, *(c / 255 for c in bytes.fromhex(color)), rough)
        vertices = b"".join(raw for _, raw in build_projects.triangles(solid, index))
        data.check(0 < len(vertices) <= 12 * 1024 * 1024 and len(vertices) % 96 == 0)
        parts.extend(part)
        vertex_hash.update(vertices)
        total += len(vertices) // 96
        emit(index, part + vertices, total)

    data.check(total == reference["triangles"])
    return dict(
        id=name,
        bodies=len(expected),
        triangles=total,
        parts_sha256=sha256(parts).hexdigest(),
        vertices_sha256=vertex_hash.hexdigest(),
    )


def main():
    os.umask(0o077)
    if len(sys.argv) != 2 or sys.argv[1] not in data.NAMES:
        raise SystemExit("Choose a bundled project.")
    meta, _, mesh = data.read(sys.argv[1])
    expected = data.proof(meta, mesh)
    del mesh

    def write(i, part, total):
        sys.stdout.buffer.write(b"+" + base64.b64encode(part) + b"\n")
        sys.stdout.buffer.flush()

    result = compile_live(meta, write)
    data.check(result == expected)
    print("=" + json.dumps(result, sort_keys=True), flush=True)


if __name__ == "__main__":
    main()

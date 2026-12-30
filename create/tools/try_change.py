#!/usr/bin/env python3
"""Build the offline QCAM Handling arm fit study from trusted CAD geometry."""

import argparse
from base64 import b64encode
from gzip import compress
from hashlib import sha256
from html import escape
import json
import math
import os
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "engine")]

import project  # noqa: E402
import schema  # noqa: E402
from studio import assembly_data as data, component_fit, revisions  # noqa: E402
from tools import build_projects  # noqa: E402


def _encoded(payload):
    return b64encode(payload).decode("ascii")


def _common(left, right):
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
    from OCP.BRepCheck import BRepCheck_Analyzer

    from OCP.TopTools import TopTools_ListOfShape

    arguments, tools = TopTools_ListOfShape(), TopTools_ListOfShape()
    arguments.Append(left)
    tools.Append(right)
    operation = BRepAlgoAPI_Common()
    operation.SetArguments(arguments)
    operation.SetTools(tools)
    operation.SetRunParallel(False)
    operation.SetNonDestructive(True)
    operation.Build()
    if not operation.IsDone():
        raise ValueError("Could not calculate the study's geometric intersection.")
    shape = operation.Shape()
    if shape.IsNull() or not BRepCheck_Analyzer(shape).IsValid():
        raise ValueError("Could not verify the study's geometric intersection.")
    return shape


def _add_mesh(meta, geometry, materials, ranges, solid, name, role, group, material):
    index = len(meta["bodies"])
    start = len(geometry) // data.VERTEX.size
    lower, upper = [math.inf] * 3, [-math.inf] * 3
    for points, raw in build_projects.triangles(solid, index):
        for point in points:
            for axis, value in enumerate(point):
                lower[axis] = min(lower[axis], value)
                upper[axis] = max(upper[axis], value)
        geometry.extend(raw)
    count = len(geometry) // data.VERTEX.size - start
    if not count or not all(map(math.isfinite, lower + upper)):
        raise ValueError("An intersection or section could not be tessellated.")
    meta["bodies"].append(
        {
            "name": name,
            "role": role,
            "group": group,
            "material": material,
            "explode": [0, 0, 0],
            "box": lower + upper,
        }
    )
    color, roughness = data.MATERIALS[material]
    materials.extend(data.PART.pack(0, 0, 0, group + 1, *(c / 255 for c in bytes.fromhex(color)), roughness))
    ranges.append([start, count])
    return index


def _ranges(payload, count):
    ranges = [[0, 0] for _ in range(count)]
    previous = -1
    size = 3 * data.VERTEX.size
    for offset in range(0, len(payload), size):
        i = data.VERTEX.unpack_from(payload, offset)[3]
        if not i.is_integer() or not 0 <= i < count:
            raise ValueError("Invalid source body index.")
        i = int(i)
        if i != previous:
            if ranges[i][1]:
                raise ValueError("Source triangles are not grouped by body.")
            ranges[i][0] = offset // data.VERTEX.size
            previous = i
        ranges[i][1] += 3
    if any(not count for _, count in ranges):
        raise ValueError("A source body does not contain geometry.")
    return ranges


def _study(work):
    import exact
    from studio.assemblies import robot
    from studio.assemblies.scene import Scene, single

    source_hash = sha256(Path(robot.__file__).read_bytes()).hexdigest()
    built = work / "pack"
    built.mkdir()
    build_projects.pack("robot", built)
    meta, _, source = data.read("robot", built)
    editable = meta["editable"]["id"]
    groups = meta["groups"]
    base_count = len(meta["bodies"])
    boundary = data.HEADER.size + base_count * data.PART.size
    materials = bytearray(source[data.HEADER.size : boundary])
    geometry = bytearray(source[boundary:])
    ranges = _ranges(geometry, base_count)
    scene = Scene()
    robot.build(scene)
    (bearing,) = (i for i, body in enumerate(scene.bodies) if body.name == "Keyed bearing seat")
    if (editable, bearing) != (0, 1) or len(scene.bodies) != base_count:
        raise ValueError("Unexpected flange or bearing identity in the trusted assembly.")
    if any(
        (body.name, body.group, body.material) != (row["name"], groups[row["group"]], row["material"])
        for body, row in zip(scene.bodies, meta["bodies"])
    ):
        raise ValueError("Robot solids do not match the assembly pack.")
    selected, neighbor = scene.bodies[editable], scene.bodies[bearing]
    original = schema.validate(robot.EDITABLE["spec"])
    if original != schema.validate(meta["editable"]["spec"]):
        raise ValueError("The packed flange is different from the selected model.")
    seat = neighbor.located()
    native = {
        "original": original,
        "thickness": schema.validate(dict(original, thickness=10)),
        "bolts": schema.validate(dict(original, bolt_count=8)),
    }
    opens = {
        case: {hole["id"]: hole for hole in revisions.openings(spec) if hole["id"].startswith("bolt_")}
        for case, spec in native.items()
    }
    shared = sorted(opens["original"].keys() & opens["bolts"].keys())
    if len(shared) != 4 or any(
        opens["original"][key]["center"] != opens["bolts"][key]["center"] for key in shared
    ):
        raise ValueError("The bolt examples do not have the four verified shared centers.")

    def mesh(solid, role, body):
        name = f"{body.name} · section" if role.startswith("section") else body.name
        return _add_mesh(
            meta, geometry, materials, ranges, solid, name, role, groups.index(body.group), body.material
        )

    study = {}
    files = {}
    half_space = Scene.move(Scene.box((240, 120, 220)), (0, 60, 35))
    half_seat = single(_common(seat, half_space))
    original_plane_bearing = mesh(half_seat, "section-bearing", neighbor)
    for case, spec in native.items():
        report, _, part, intersections = component_fit.study("robot", spec, robot)
        row = next(item for item in report["neighbors"] if item["id"] == bearing)
        if report["datum"]["point_mm"] != (0.0, 0.0, 0.0) or report["datum"]["cap"] != "negative_local_z":
            raise ValueError("The flange no longer uses the scenario's base mounting face.")
        expected = 2 * math.pi * (37**2 - 30**2) if case == "thickness" else 0
        if not math.isclose(row["replacement_mm3"], expected, rel_tol=0, abs_tol=1e-6):
            raise ValueError("The keyed bearing fit no longer matches the intended example.")
        part_index = editable if case == "original" else mesh(part, "flange", selected)
        half_flange = single(_common(part, half_space))
        common_index = clipped_index = None
        section_bearing = original_plane_bearing
        if row["replacement_mm3"]:
            overlap = single(intersections[bearing])
            if not math.isclose(component_fit._volume(overlap), row["replacement_mm3"], abs_tol=1e-6):
                raise ValueError("The displayed overlap volume differs from the verified fit.")
            common_index = _add_mesh(
                meta, geometry, materials, ranges, overlap, "Common volume", "overlap", 0, "orange"
            )
            clipped = single(_common(overlap, half_space))
            if not math.isclose(2 * component_fit._volume(clipped), row["replacement_mm3"], abs_tol=1e-6):
                raise ValueError("The section did not partition the keyed bearing overlap.")
            half_flange = Scene.cut(half_flange, clipped)
            section_bearing = mesh(Scene.cut(half_seat, clipped), "section-bearing", neighbor)
            clipped_index = _add_mesh(
                meta, geometry, materials, ranges, clipped, "Common volume · section", "overlap", 0, "orange"
            )
        section_flange = mesh(half_flange, "section-flange", selected)
        destination = work / case
        destination.mkdir()
        measured = exact.build(spec, destination)
        if measured["solids"] != 1 or not math.isclose(
            measured["volume_mm3"], report["replacement"]["volume_mm3"]
        ):
            raise ValueError("The flange download differs from the verified replacement.")
        step = (destination / "model.step").read_bytes()
        files[case] = step
        study[case] = {
            "spec": dict(spec, units="mm"),
            "flange": part_index,
            "section_flange": section_flange,
            "section_bearing": section_bearing,
            "section_overlap": clipped_index,
            "overlap": common_index,
            "overlap_mm3": row["replacement_mm3"],
            "step_sha256": sha256(step).hexdigest(),
            "shared_centers": [opens[case][key]["center"] for key in shared],
        }
        print(f"Verified {case} flange and bearing · {row['replacement_mm3']:.6f} mm³", flush=True)
    if sha256(Path(robot.__file__).read_bytes()).hexdigest() != source_hash:
        raise ValueError("Robot source changed during the study build.")
    meta["triangles"] = len(geometry) // (3 * data.VERTEX.size)
    meta["study"] = {
        "revisions": study,
        "base_count": base_count,
        "bearing": bearing,
        "ranges": ranges,
        "source_sha256": source_hash,
        "assembly_sha256": meta["sha256"],
        "shared_count": len(shared),
    }
    packed = data.HEADER.pack(b"QCM1", len(meta["bodies"]), meta["triangles"] * 3, len(groups))
    return meta, packed + materials + geometry, files


def _viewer_core():
    shared = (ROOT / "studio/assemblies/viewer.js").read_text(encoding="utf-8")
    # Keep the tested drawing and picking pipelines. A study submits only its active draw ranges.
    start = shared.index("  function viewBasis(")
    stop = shared.index("\n  const gl = canvas.getContext", start)
    core = shared[start:stop]
    draw = "gl.drawArrays(gl.TRIANGLES, 0, mesh.vertices);"
    shadow = "if (camera.toward[2] > .02)"
    if core.count(draw) != 1 or core.count(shadow) != 1:
        raise ValueError("The bundled viewer draw API has changed.")
    declaration = "function binaryMesh()"
    header = "const header = new DataView(bytes.buffer);"
    allocation = "const bytes = new Uint8Array(encoded.length / 4 * 3 - padding);"
    if any(core.count(marker) != 1 for marker in (declaration, header, allocation)):
        raise ValueError("The bundled viewer mesh decoder has changed.")
    inflate = """
    const stream = new Blob([bytes]).stream().pipeThrough(new DecompressionStream('gzip'));
    bytes = new Uint8Array(await new Response(stream).arrayBuffer());
    """
    draw_spans = "for (const [start, count] of state.spans) gl.drawArrays(gl.TRIANGLES, start, count);"
    return (
        core.replace(draw, draw_spans)
        .replace(shadow, "if (camera.toward[2] > .02 && camera.toward[2] < .985)")
        .replace(declaration, "async function binaryMesh()")
        .replace(allocation, allocation.replace("const", "let", 1))
        .replace(header, inflate + header)
    )


def build(destination):
    if not project.has_step():
        raise ValueError("Use the pinned QCAM STEP kernel for this study.")
    if os.path.lexists(destination):
        raise ValueError("Choose a new HTML output path.")
    with TemporaryDirectory(prefix=".qcam-try-change-", dir=destination.parent) as scratch:
        work = Path(scratch)
        meta, mesh, files = _study(work)
        script = (ROOT / "tools/try_change.js").read_text(encoding="utf-8")
        script = script.replace("__VIEWER__", _viewer_core())
        template = (ROOT / "tools/try_change.html").read_text(encoding="utf-8")
        if "</script" in script.lower():
            raise ValueError("The bundled viewer includes an unexpected script terminator.")
        manifest = json.dumps(meta, ensure_ascii=True, allow_nan=False, separators=(",", ":"))
        manifest = manifest.replace("<", r"\u003c")
        fields = {
            "TITLE": escape(meta["title"]),
            "ICON": _encoded((ROOT / "assets/icon.png").read_bytes()),
            "INTEGRITY": _encoded(sha256(script.encode("utf-8")).digest()),
            "MANIFEST": manifest,
            "MESH": _encoded(compress(mesh, compresslevel=6, mtime=0)),
            "SCRIPT": script,
            "STEPS": "\n".join(
                f'<script id="step-{case}" type="application/octet-stream">{_encoded(step)}</script>'
                for case, step in files.items()
            ),
        }
        document = re.sub(r"__([A-Z]+)__", lambda match: fields[match[1]], template)
        staged = work / "study.html"
        staged.write_text(document, encoding="utf-8")
        os.link(staged, destination)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path, help="A new .html file")
    args = parser.parse_args()
    os.umask(0o077)
    try:
        build(args.destination)
    except (KeyError, OSError, TypeError, ValueError) as error:
        parser.exit(1, f"Could not build the Handling arm study. {error}\n")
    print(args.destination)


if __name__ == "__main__":
    main()

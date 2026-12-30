"""Measure neutral-pose positive volume shared by QCAM concept bodies.

Run with Python 3.9+ and cadquery-ocp 7.7.2. For example, from the repository
root, invoke `python -IB tools/measure_assembly_interference.py --output audit`.
Use --source to substitute a frozen tree with the same studio and engine layout.
The source is trusted Python, and the audit reads it without packaging it.
"""

import argparse
from collections import Counter
import csv
import hashlib
import importlib.util
from importlib.metadata import PackageNotFoundError, version
import itertools
import json
import math
from pathlib import Path
import time
import sys

from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepGProp import BRepGProp
from OCP.Bnd import Bnd_Box
from OCP.GProp import GProp_GProps
from OCP.TopTools import TopTools_ListOfShape

SOURCES = ("robot", "field", "inspection", "orbital")
VOLUME_FLOOR_MM3 = 1e-6
BOUNDS_PADDING_MM = 1e-6


class MeasurementError(ValueError):
    """Controlled diagnostic suitable for path-free evidence."""


def pathless_error(exc):
    if isinstance(exc, MeasurementError):
        return str(exc)
    return type(exc).__name__


def input_paths(root):
    assemblies = root / "studio" / "assemblies"
    engine = root / "engine"
    return {
        "schema.py": engine / "schema.py",
        "exact.py": engine / "exact.py",
        **{f"{name}.py": assemblies / f"{name}.py" for name in ("scene", *SOURCES)},
    }


def source_hashes(inputs):
    return {name: hashlib.sha256(path.read_bytes()).hexdigest() for name, path in inputs.items()}


def load_source(name, source):
    spec = importlib.util.spec_from_file_location(name, source)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def bounds(shape, *, optimal):
    box = Bnd_Box()
    if optimal:
        BRepBndLib.AddOptimal_s(shape, box, False, True)
    else:
        BRepBndLib.Add_s(shape, box, False)
    out = tuple(box.Get())
    if not all(map(math.isfinite, out)) or any(a > b for a, b in zip(out, out[3:])):
        raise MeasurementError("Invalid bounds")
    return out


def volume(shape):
    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, props, True, True, False)
    value = props.Mass()
    if not math.isfinite(value):
        raise MeasurementError("Nonfinite volume")
    return value


def boxes_touch(left, right):
    return all(
        min(left[axis + 3], right[axis + 3]) + BOUNDS_PADDING_MM >= max(left[axis], right[axis])
        for axis in range(3)
    )


def common(left, right):
    args = TopTools_ListOfShape()
    args.Append(left)
    tools = TopTools_ListOfShape()
    tools.Append(right)
    op = BRepAlgoAPI_Common()
    op.SetArguments(args)
    op.SetTools(tools)
    op.SetRunParallel(False)
    op.SetNonDestructive(True)
    op.Build()
    if not op.IsDone() or op.Shape().IsNull():
        raise MeasurementError("Intersection returned no result")
    result = op.Shape()
    if not BRepCheck_Analyzer(result).IsValid():
        raise MeasurementError("Invalid intersection")
    mass = volume(result)
    if mass < -VOLUME_FLOOR_MM3:
        raise MeasurementError(f"Negative signed common volume {mass}")
    return max(mass, 0)


def measure(name, definition, scene_class, output):
    started = time.monotonic()
    scene = scene_class()
    definition.build(scene)
    bodies = []
    shapes = []
    for i, body in enumerate(scene.bodies, 1):
        metadata = {
            "id": i,
            "group": body.group,
            "name": body.name,
            "material": body.material,
            "pos": body.pos,
            "rot": body.rot,
            "explode": body.explode,
        }
        try:
            shape = body.located()
            metadata["source_valid"] = BRepCheck_Analyzer(shape).IsValid()
            metadata["volume_mm3"] = volume(shape)
            try:
                metadata["tight"] = bounds(shape, optimal=True)
            except Exception as exc:
                metadata["tight_error"] = pathless_error(exc)
            try:
                metadata["coarse"] = bounds(shape, optimal=False)
            except Exception as exc:
                metadata["coarse_error"] = pathless_error(exc)
            if not metadata["source_valid"] or metadata["volume_mm3"] <= VOLUME_FLOOR_MM3:
                metadata["error"] = "source body failed validity or positive volume"
        except Exception as exc:
            shape = None
            metadata["error"] = pathless_error(exc)
        bodies.append(metadata)
        shapes.append(shape)

    coarse_count = 0
    candidate = []
    for i, j in itertools.combinations(range(len(bodies)), 2):
        left, right = bodies[i], bodies[j]
        coarse = (left.get("coarse"), right.get("coarse"))
        precise = (left.get("tight"), right.get("tight"))
        effective = (precise[0] or coarse[0], precise[1] or coarse[1])
        if not all(coarse) or boxes_touch(*coarse):
            coarse_count += 1
        if not all(effective) or boxes_touch(*effective):
            candidate.append((i, j))
    print(
        f"{name} bodies={len(bodies)} coarse={coarse_count} exact={len(candidate)} "
        f"bounds_elapsed={time.monotonic() - started:.1f}s",
        flush=True,
    )
    pairs = []
    for n, (i, j) in enumerate(candidate, 1):
        left, right = bodies[i], bodies[j]
        row = {"left": left["id"], "right": right["id"]}
        checked = time.monotonic()
        try:
            if "error" in left or "error" in right:
                raise MeasurementError("Source body unavailable or invalid")
            overlap = common(shapes[i], shapes[j])
            denom = min(left["volume_mm3"], right["volume_mm3"])
            if overlap > denom + max(VOLUME_FLOOR_MM3, abs(denom) * 1e-6):
                raise MeasurementError(f"Intersection {overlap} exceeds smaller body volume {denom}")
            row.update(
                common_mm3=overlap,
                left_percent=100 * overlap / left["volume_mm3"],
                right_percent=100 * overlap / right["volume_mm3"],
                status="positive" if overlap > VOLUME_FLOOR_MM3 else "below_floor",
            )
        except Exception as exc:
            row.update(status="unresolved", error=pathless_error(exc))
        row["seconds"] = time.monotonic() - checked
        pairs.append(row)
        if n % 50 == 0 or row["seconds"] > 20:
            print(
                f"{name} {n}/{len(candidate)} elapsed={time.monotonic() - started:.1f}s "
                f"pair={row['seconds']:.1f}s ids={i + 1},{j + 1}",
                flush=True,
            )
    cross_group = [
        row for row in pairs if bodies[row["left"] - 1]["group"] != bodies[row["right"] - 1]["group"]
    ]
    cross_status = Counter(row["status"] for row in cross_group)
    summary = {
        "body_count": len(bodies),
        "all_pairs": math.comb(len(bodies), 2),
        "coarse_count": coarse_count,
        "candidate_count": len(candidate),
        "positive": sum(row["status"] == "positive" for row in pairs),
        "below_floor": sum(row["status"] == "below_floor" for row in pairs),
        "unresolved": sum(row["status"] == "unresolved" for row in pairs),
        "cross_group_candidates": len(cross_group),
        "cross_group_positive": cross_status["positive"],
        "cross_group_at_or_below_floor": cross_status["below_floor"],
        "cross_group_unresolved": cross_status["unresolved"],
        "inputs_with_problems": [b["id"] for b in bodies if "error" in b],
        "seconds": time.monotonic() - started,
    }
    settings = {"volume_floor_mm3": VOLUME_FLOOR_MM3, "bounds_padding_mm": BOUNDS_PADDING_MM}
    payload = {"name": name, "settings": settings, "summary": summary, "bodies": bodies, "pairs": pairs}
    (output / f"{name}.json").write_text(json.dumps(payload, indent=2, allow_nan=False) + "\n")
    fields = (
        "left",
        "left_name",
        "left_group",
        "right",
        "right_name",
        "right_group",
        "status",
        "common_mm3",
        "left_percent",
        "right_percent",
        "seconds",
        "error",
    )
    with (output / f"{name}.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fields)
        writer.writeheader()
        for row in pairs:
            left, right = bodies[row["left"] - 1], bodies[row["right"] - 1]
            writer.writerow(
                dict(
                    row,
                    left_name=left["name"],
                    left_group=left["group"],
                    right_name=right["name"],
                    right_group=right["group"],
                )
            )
    print(f"{name} {json.dumps(summary)}", flush=True)
    rows = []
    for row in cross_group:
        if row["status"] == "below_floor":
            continue
        left, right = (bodies[row[side] - 1] for side in ("left", "right"))
        rows.append(
            dict(
                row,
                model=name,
                left_name=left["name"],
                left_group=left["group"],
                right_name=right["name"],
                right_group=right["group"],
            )
        )
    return summary, rows


def write_group_rows(path, rows):
    fields = (
        "model",
        "left",
        "left_name",
        "left_group",
        "right",
        "right_name",
        "right_group",
        "status",
        "common_mm3",
        "left_percent",
        "right_percent",
        "seconds",
        "error",
    )
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fields)
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--model", choices=SOURCES, action="append")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    inputs = input_paths(args.source.resolve())
    try:
        digests = source_hashes(inputs)
        sys.path.insert(0, str(args.source.resolve()))
        load_source("schema", inputs["schema.py"])
        load_source("exact", inputs["exact.py"])
        scene = load_source("studio.assemblies.scene", inputs["scene.py"])
        models = args.model or SOURCES
        definitions = {
            name: load_source("_qcam_interference_" + name, inputs[name + ".py"]) for name in models
        }
    except Exception as exc:
        parser.exit(1, f"Unable to load audit sources ({pathless_error(exc)}).\n")
    if args.output.exists() and any(args.output.iterdir()):
        parser.exit(1, "Choose a new or empty directory for this audit.\n")
    args.output.mkdir(parents=True, exist_ok=True)
    cross_rows, summaries = [], {}
    for name, definition in definitions.items():
        try:
            summary, rows = measure(name, definition, scene.Scene, args.output)
        except Exception as exc:
            parser.exit(1, f"Unable to measure {name} ({pathless_error(exc)}).\n")
        summaries[name] = summary
        cross_rows.extend(rows)
    if source_hashes(inputs) != digests:
        parser.exit(1, "Source changed during measurement. Use a frozen copy.\n")
    totals = {
        key: sum(summary[key] for summary in summaries.values())
        for key in next(iter(summaries.values()))
        if key not in ("seconds", "inputs_with_problems")
    }
    write_group_rows(args.output / "cross-group.csv", cross_rows)
    try:
        kernel = version("cadquery-ocp")
    except PackageNotFoundError:
        kernel = "unknown"
    record = {
        "source_sha256": digests,
        "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "cadquery_ocp": kernel,
        "pose": "assembled neutral",
        "volume_floor_mm3": VOLUME_FLOOR_MM3,
        "bounds_padding_mm": BOUNDS_PADDING_MM,
        "models": summaries,
        "totals": totals,
    }
    (args.output / "summary.json").write_text(json.dumps(record, indent=2, allow_nan=False) + "\n")


if __name__ == "__main__":
    main()

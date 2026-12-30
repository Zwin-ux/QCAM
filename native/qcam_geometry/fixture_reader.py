"""Independent OCP process for the original Carvera vise and its translated leaves."""

from hashlib import sha256
from importlib.metadata import version
import json
import math
from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from qcam_core import mill_fixture as review


def _matrix(solid):
    transform = solid.Location().Transformation()
    return tuple(transform.Value(row, column) for row in range(1, 4) for column in range(1, 5))


def _describe(shapes, records):
    return tuple(
        review._Solid(measured["index"], path, definition, _matrix(solid),
                      tuple(measured["bounds"]), measured["volume"])
        for solid, measured, (path, definition, _, _) in zip(shapes, records, review._LAYOUT)
    )


def _reconcile(assembly, solids):
    require = review._require
    require(assembly["step_id"] == review._SOURCE_ID and assembly["units"] == review._SOURCE_UNIT,
            "Assembly source identity or unit mismatch.")
    nodes = assembly["components"]
    leaves = tuple(tuple(node["path"]) for node in nodes if not node["children"])
    require(leaves == review._LEAVES, "XDE leaf paths disagree with the pinned STEP.")
    for node in nodes:
        path = tuple(node["path"])
        rows = [row for row in solids if row.path[:len(path)] == path]
        require(rows and node["solids"] == len(rows), "Inconsistent XDE occurrence count.")
        if not node["children"]:
            require(all(row.definition == node["definition"]
                        and review._close(row.transform, node["transform"], review._POSITION_EPS)
                        for row in rows), "XDE and spindle leaf poses disagree.")
        bounds = tuple((min if index < 3 else max)(row.bounds[index] for row in rows)
                       for index in range(6))
        require(review._close(node["bounds"], bounds, review._POSITION_EPS)
                and abs(node["volume"] - math.fsum(row.volume for row in rows)) <= review._VOLUME_EPS,
                "XDE and spindle occurrence geometry disagree.")


def main():
    require = review._require
    require(sys.flags.isolated and sys.dont_write_bytecode and version("cadquery-ocp") == "7.7.2",
            "Use the pinned isolated OCP reader.")
    request = review._read_bounded(Path("request.json"), review._MAX_REQUEST)
    schema, source_id, values = json.loads(request)
    offsets = tuple(review._offset(review._array(value)) for value in review._array(values))
    require(schema == review._SCHEMA and source_id == review._SOURCE_ID
            and len(offsets) == len(review._LEAVES)
            and request == review._encode([schema, source_id, offsets]),
            "Invalid fixture reader request.")
    fixture = Path("fixture.step")
    raw = review._read_bounded(fixture, review._SIZE)
    review._check_original(raw)

    from OCP.gp import gp_Trsf, gp_Vec
    from OCP.TopLoc import TopLoc_Location
    from qcam_geometry import assembly_engine, overlap_worker, spindle_import

    assembly = assembly_engine.analyze(fixture)
    shapes = spindle_import.read_solids(raw, source_id)
    require(len(shapes) == len(review._LAYOUT), "Incorrect spindle occurrence count.")
    source = _describe(shapes, spindle_import.describe_solids(shapes))
    _reconcile(assembly, source)

    locations = []
    for offset in offsets:
        translation = gp_Trsf()
        translation.SetTranslation(gp_Vec(*offset))
        locations.append(TopLoc_Location(translation))
    placed_shapes = tuple(solid if offsets[index] == review._ZERO else solid.Moved(locations[index])
                          for solid, index in zip(shapes, review._LEAF_INDEX))
    solids = _describe(placed_shapes, spindle_import.describe_solids(placed_shapes))

    pairs, witnesses = [], []
    for low, high in review._PAIR_NUMBERS:
        result = overlap_worker.measure(placed_shapes[low - 1], placed_shapes[high - 1])
        witnesses.append([result.get("closest"), {key: result[key] for key in ("vertices", "triangles")
                                                   if key in result} or None])
        pairs.append(review._Pair((low, high), result["kind"], result["band_mm"],
                                  result.get("shared_mm3"), result.get("gap_mm")))

    data = review._encode(dict(schema=schema, request_id=sha256(request).hexdigest(), sha256=source_id,
                               source_unit=assembly["units"], offsets=offsets, source_solids=source,
                               solids=solids, pairs=pairs, witnesses=witnesses,
                               bodies=[overlap_worker.common_display(s) for s in placed_shapes]))
    require(len(data) <= review._MAX_REPLY, "The fixture reply exceeds its size limit.")
    with Path("result.json").open("xb") as stream:
        stream.write(data)


if __name__ == "__main__":
    main()

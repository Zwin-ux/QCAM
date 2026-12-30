"""Exercise automatic opening discovery on the two original public goBILDA plates."""
import argparse
from collections import Counter
from dataclasses import replace
import math
import os
from pathlib import Path
import sys
from threading import Event
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from qcam_core import obrounds
from qcam_core.openings import scan_openings
from qcam_core.setup_project import digest, import_step


def check_plate(path, checksum, counts, reader):
    assert digest(path.read_bytes()) == checksum, "Expected the unchanged manufacturer STEP"
    body = import_step(path, reader, Event())
    rows = scan_openings(body)
    assert len(rows) == len(body.mesh["features"]) == sum(counts.values())
    assert rows == scan_openings(body)
    assert Counter(round(row.diameter, 6) for row in rows) == counts
    assert len({row.center for row in rows}) == len({row.faces for row in rows}) == len(rows)
    for i, row in enumerate(rows):
        assert row.key == f"feature:{i}" and row.kind == "Through hole" and not row.reason
        assert math.dist(row.axis, (1, 0, 0)) < 1e-8 and abs(row.depth - 2.5) < 1e-8
        assert abs(row.center[0] + 21.5) < 1e-8
        assert abs(row.center[0] - row.axis[0] * row.depth + 24) < 1e-8
        wall, = row.faces
        face = body.mesh["faces"][wall]
        assert face["kind"] == "Cylinder" and row.diameter == 2 * face["radius"]
        assert row.center == body.index.items[row.key].center_mm
    assert digest(path.read_bytes()) == checksum
    print("PASS", checksum, len(rows), "openings", counts, "2.5 mm, +X outward")
    return body


def check_metadata(body):
    # Disturb individual reader fields in memory. No model is generated or written.
    records = body.mesh["features"]
    first = records[0]

    def with_feature(**fields):
        changed = [{**first, **fields}, *records[1:]]
        return scan_openings(replace(body, mesh={**body.mesh, "features": changed}))

    for rows in (with_feature(axis=[-x for x in first["axis"]]),
                 with_feature(axis=[0, 0, 0]), with_feature(depth=float("nan")),
                 with_feature(diameter=first["diameter"] * 2), with_feature(kind="Bore segment")):
        assert rows[0].reason and all(not row.reason for row in rows[1:])
    duplicate = with_feature(faces=records[1]["faces"])
    assert duplicate[0].reason and duplicate[1].reason
    assert all(not row.reason for row in duplicate[2:])
    print("PASS reversed and missing orientation, invalid depth, diameter, segment and duplicate wall")


def check_slot_topology(body, counts):
    slots = obrounds.scan_slots(body)
    assert Counter(round(s.span, 5) for s in slots) == counts
    assert len({s.key for s in slots}) == len(slots)
    faces = body.mesh["faces"]
    links = obrounds._adjacency(body.mesh)
    # Drop or repeat one actual connection at the reader boundary. Leave
    # the STEP, triangle arrays and all neighboring openings untouched.
    with patch.object(obrounds, "_adjacency", return_value=links):
        for span in counts:
            slot = next(s for s in slots if round(s.span, 5) == span)
            others = tuple(s for s in slots if s != slot)
            caps = [i for i in slot.faces if faces[i]["kind"] == "Cylinder"]
            walls = [i for i in slot.faces if faces[i]["kind"] == "Plane"]
            assert len(caps) == len(walls) == 2
            for cap in caps:
                skins = set(links[cap]).difference(walls)
                assert len(skins) == 2
                for skin in skins:
                    with patch.dict(links[cap]):
                        del links[cap][skin]
                        assert obrounds.scan_slots(body) == others, (slot.key, "open end", cap, skin)
                for wall in walls:
                    edge, = links[wall][cap]
                    with patch.dict(links[wall], {cap: [edge, edge]}):
                        assert obrounds.scan_slots(body) == others, (slot.key, "ambiguous wall", wall, cap)
            assert obrounds.scan_slots(body) == slots
    assert obrounds.scan_slots(body) == slots
    print("PASS", len(slots), "through slots, missing end rims and ambiguous wall connections")


def must_reject(body):
    try:
        scan_openings(body)
    except ValueError:
        return
    raise AssertionError("Expected refusal to scan unsupported or stale geometry")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("long_plate", type=Path)
    parser.add_argument("short_plate", type=Path)
    parser.add_argument("--assembly", type=Path, help="Optional public goBILDA bearing STEP")
    args = parser.parse_args()
    reader = Path(os.environ["QCAM_READER_PYTHON"])
    long = check_plate(args.long_plate,
                       "7d339d45bc1b8324045a3fe8a59feb29a4a74ea79a6fd9fe31d2c618ea7a1911",
                       {14: 5, 4: 24}, reader)
    short = check_plate(args.short_plate,
                        "a028b681e9aa899326a5f32d244c432665659507f1b53c208d6fd3dba28c684f",
                        {14: 1, 4: 8}, reader)
    check_metadata(long)
    check_slot_topology(long, {.68629: 24, 1.37258: 6, 4.68629: 10})
    check_slot_topology(short, {.68629: 8, 1.37258: 2, 4.68629: 2})
    must_reject(replace(long, raw=short.raw))
    must_reject(replace(long, mesh={**long.mesh, "units": None}))
    print("PASS stale source and unavailable units")
    if args.assembly:
        expected = "70faa90eef9e3fd4d406feb96d88938d5df16a6388f5d7435ec2b3b9669ef38a"
        assert digest(args.assembly.read_bytes()) == expected
        assembly = import_step(args.assembly, reader, Event())
        assert assembly.mesh["components"]
        must_reject(assembly)
        print("PASS assembly excluded", expected)


if __name__ == "__main__":
    main()

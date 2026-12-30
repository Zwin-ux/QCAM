"""Check the terminal study on the original drawer, jaw and two Fusion exports."""
import argparse
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory

CLI = Path(__file__).resolve().parents[1] / "tools" / "spindle.py"
INPUTS = {
    "Voltavox.step": "eb2ca0dc954416e628931b09fa0285e4f8809c49c0dbc8bc5962b475bee597bf",
    "straight-jaw.step": "eb9be8a39cf72832955cb3899035810aaf8491feb5671f48cb34437e62cec9e2",
    "Langmuir.json": "e274c7d1fac0a85a24e32aea6fab750747299b5451f578f478c2f5133a6f8b4c",
    "Copenhagen.tools": "dd4aa45bdd576dd5026334f9a27d2fd197107aadc14aaea92fb8551e8d8aa473",
}


def analyze(part, library, *, pins=None):
    part_id, library_id = pins or (INPUTS[part.name], INPUTS[library.name])
    options = ["--part-sha256", part_id, "--library-sha256", library_id] if pins else []
    result = subprocess.run([sys.executable, "-IB", CLI, "analyze", "--part", part,
                             "--library", library, *options], stdin=subprocess.DEVNULL,
                            capture_output=True, text=True, timeout=120)
    assert result.returncode == 0 and not result.stderr
    assert len(result.stdout.splitlines()) == 1
    assert all(token not in result.stdout for token in
               (part.name, library.name, str(part.parent), str(library.parent), str(CLI.parent)))
    doc = json.loads(result.stdout)
    json.dumps(doc, allow_nan=False)
    assert doc["command"] == "analyze" and doc["scope"]
    assert (doc["length_unit"], doc["volume_unit"]) == ("mm", "mm3")
    hashes = doc["sources_sha256"]
    assert hashes["part"] == part_id and hashes["library"] == library_id
    assert re.fullmatch("[0-9a-f]{64}", hashes["geometry"])
    for i, feature in enumerate(doc["features"], 1):
        assert feature["feature"] == i
        if feature["kind"] == "Through slot":
            assert re.fullmatch(r"slot:[0-9]+", feature["feature_key"])
        else:
            assert feature["feature_key"] == f"feature:{i-1}"
    return doc


def check_dimensions(long_plate, short_plate, recesses, libraries):
    """Read real terminal rows using the same pinned originals as the desktop."""
    sys.path.insert(0, str(CLI.resolve().parents[1]))
    from tests.public_cutters import FILES
    from tests.public_plane_measure import BASE, LONG, ORIGINALS, PLATFORM, SENSOR_BOX, SHORT

    def along(row, direction):
        # A length axis describes an unoriented line through the rim center.
        axis = row["length_axis"]
        assert min(math.dist(axis, [s * x for x in direction]) for s in (-1, 1)) < 1e-7

    def rows(path, original, tool="Copenhagen.tools"):
        part, library = path.absolute(), (libraries / tool).absolute()
        pins = ORIGINALS[original][0], FILES[tool][0]
        before = part.read_bytes(), library.read_bytes()
        assert tuple(sha256(raw).hexdigest() for raw in before) == pins
        result = analyze(part, library, pins=pins)["features"]
        assert before == (part.read_bytes(), library.read_bytes())
        assert len({r["feature_key"] for r in result}) == len(result)
        for row in result:
            if row["status"] == "unsupported":
                assert row["reason"] and row["nominal_mm3"] is row["remaining_mm3"] is None
                assert not (row.keys() & {"center_mm", "axis", "length_axis", "depth_mm", "diameter_mm",
                                          "length_mm", "width_mm", "radius_mm", "pocket_residual", "slot_sweep"})
            else:
                assert len(row["center_mm"]) == len(row["axis"]) == 3
                assert math.isclose(math.hypot(*row["axis"]), 1.) and row["depth_mm"] > 0
                if row["kind"] in ("Through slot", "Blind slot", "Pocket"):
                    length = row["length_axis"]
                    assert math.isclose(math.hypot(*length), 1.)
                    assert abs(sum(u * v for u, v in zip(length, row["axis"], strict=True))) < 1e-8
                else:
                    assert "length_axis" not in row
        return result

    for path, name, tool, holes, slots, status, span in (
            (long_plate, LONG, "Copenhagen.tools", 29, 40, "full", 4.686291501015),
            (short_plate, SHORT, "Carbide3D.json", 9, 12, "unresolved", 8.686291501015)):
        plate = rows(path, name, tool)
        assert len(plate) == holes + slots
        first = plate[0]
        assert first["kind"] == "Through hole" and first["status"] == status
        assert math.isclose(first["diameter_mm"], 14.) and math.dist(first["center_mm"], (-21.5, 24., -21.5)) < 1e-7
        for i, row in enumerate(plate):
            assert math.isclose(row["depth_mm"], 2.5) and math.dist(row["axis"], (1, 0, 0)) < 1e-8
            assert math.isclose(row["center_mm"][0], -21.5)
            if i < holes:
                assert row["kind"] == "Through hole" and row["diameter_mm"] > 0
            else:
                assert row["kind"] == "Through slot" and math.isclose(row["width_mm"], 4.)
                assert row["length_mm"] > row["width_mm"] and "diameter_mm" not in row
        assert plate[holes]["feature_key"] == "slot:0" and math.isclose(plate[holes]["length_mm"], span)
        assert plate[holes + 1]["feature_key"] == "slot:2"
        along(plate[holes], (0., math.sqrt(.5), math.sqrt(.5)) if name == LONG else (0., 0., 1.))

    # A different cutter library changes coverage, never the measured pocket or rim.
    a = rows(recesses / SENSOR_BOX, SENSOR_BOX)
    b = rows(recesses / SENSOR_BOX, SENSOR_BOX, "Carbide3D.json")
    assert (a[0]["status"], b[0]["status"]) == ("unresolved", "partial")
    for box in (a, b):
        pocket, side, _, _, *unsupported = box
        along(pocket, (1., 0., 0.))
        assert pocket["kind"] == "Pocket" and math.dist(pocket["axis"], (0, 0, 1)) < 1e-8
        assert math.dist(pocket["center_mm"], (-27.875, -3.625, 4.)) < 2e-6
        assert math.dist([pocket[k] for k in ("width_mm", "length_mm", "radius_mm", "depth_mm")],
                         (2.25, 6.25, 0., 10.)) < 1e-6
        assert side["kind"] == "Blind hole" and math.dist(side["axis"], (0, -1, 0)) < 1e-8
        assert math.isclose(side["diameter_mm"], 2.8) and math.isclose(side["depth_mm"], 11.6)
        assert len(unsupported) == 4 and all(r["status"] == "unsupported" for r in unsupported)
    platform = rows(recesses / PLATFORM, PLATFORM)
    assert [r["kind"] for r in platform] == ["Blind slot"] * 6 + ["Bore segment"] * 3
    assert all(r["status"] == "unsupported" for r in platform[6:])
    for row, degrees in zip(platform[:6], (-30, 30, 90, 90, 30, -30), strict=True):
        angle = math.radians(degrees)
        along(row, (math.cos(angle), math.sin(angle), 0.))
        assert math.dist(row["axis"], (0, 0, 1)) < 1e-8 and math.isclose(row["center_mm"][2], 7.)
        assert math.dist([row[k] for k in ("width_mm", "length_mm", "depth_mm")], (6.35, 26.5, 2.2)) < 1e-7
    tilted = rows(recesses / BASE, BASE)
    angle = math.radians(5)
    assert len(tilted) == 4
    for row in tilted:
        assert row["kind"] == "Blind hole" and math.isclose(row["diameter_mm"], 6.1)
        assert math.isclose(row["depth_mm"], .5)
        assert math.dist(row["axis"], (0., -math.sin(angle), -math.cos(angle))) < 1e-8
    print("PASS terminal dimensions on both plates, sharp pocket, blind slots and tilted holes")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixtures", type=Path)
    parser.add_argument("libraries", type=Path)
    parser.add_argument("--dimensions", nargs=3, type=Path, metavar=("LONG", "SHORT", "RECESSES"))
    args = parser.parse_args()
    if args.dimensions:
        check_dimensions(*args.dimensions, args.libraries)
    drawer = args.fixtures.absolute() / "Voltavox.step"
    jaw = args.fixtures.absolute() / "straight-jaw.step"
    langmuir = args.libraries.absolute() / "Langmuir.json"
    copenhagen = args.libraries.absolute() / "Copenhagen.tools"
    originals = (drawer, jaw, langmuir, copenhagen)
    assert all(sha256(p.read_bytes()).hexdigest() == INPUTS[p.name] for p in originals)

    a = analyze(drawer, copenhagen)
    b = analyze(drawer, langmuir)
    assert a["sources_sha256"]["geometry"] == b["sources_sha256"]["geometry"]
    assert a["unclassified_faces"] == b["unclassified_faces"] == 25
    first, = a["features"]
    second, = b["features"]
    for pocket, radius in ((first, 2.), (second, 3.175)):
        assert (pocket["kind"], pocket["status"]) == ("Pocket", "partial")
        assert "Sharp corners" in pocket["reason"]
        assert math.isclose(pocket["nominal_mm3"], 96.5 * 99.25 * 15.5)
        assert math.isclose(pocket["remaining_mm3"], (4-math.pi) * radius**2 * 15.5)
        split = pocket["pocket_residual"]
        assert split["reach_mm"] == 15.5 and split["radius_mm"] == radius
        assert split["depth_gap_mm"] == split["depth_mm3"] == 0
        assert split["corners_mm3"] == pocket["remaining_mm3"]
    assert (first["row"], first["ties"]) == (1, 5)
    assert first["tool_guid"] == "00834841-8080-46c7-86dd-739d815cc377"
    assert first["holder_available"] is False and first["holder_issue"]
    assert (second["row"], second["ties"]) == (3, 1)
    assert second["tool_guid"] == "2e5331dd-9ef6-4fee-bdd7-429c11fe4982"
    assert second["holder_available"] is True and second["holder_issue"] is None

    detail = subprocess.run([sys.executable, "-IB", CLI, "evidence", "--part", drawer,
                             "--library", langmuir], capture_output=True, text=True, timeout=120)
    assert detail.returncode == 0 and not detail.stderr and str(drawer.parent) not in detail.stdout
    proof = json.loads(detail.stdout)
    assert proof["command"] == "evidence" and proof["part_sha256"] == INPUTS[drawer.name]
    assert proof["library_sha256"] == INPUTS[langmuir.name]
    assert (proof["length_unit"], proof["volume_unit"]) == ("mm", "mm3")
    feature, = proof["features"]
    assert feature["length_axis"] == second["length_axis"]
    assert feature["pocket_residual"] == second["pocket_residual"]
    assert feature["preview_guid"] == feature["holder"]["guid"] == second["tool_guid"]
    assert feature["holder"]["segments_mm"] and "name" not in feature["holder"]
    assert not feature["tie_guids"] and all(r["reason"] for r in feature["rows"])
    assert not any(r["eligible"] for r in feature["rows"])

    with TemporaryDirectory() as temp:
        altered = Path(temp) / langmuir.name
        data = json.loads(langmuir.read_bytes())
        data["data"][0]["unit"] = str(altered)
        altered.write_text(json.dumps(data))
        check = subprocess.run([sys.executable, "-IB", CLI, "evidence", "--part", drawer,
                                "--library", altered], capture_output=True, text=True, timeout=120)
        assert check.returncode == 0 and not check.stderr and temp not in check.stdout
        rejected = json.loads(check.stdout)["features"][0]["rows"][0]
        assert not rejected["eligible"] and rejected["source_unit"] is None

    # The STEP declares centimetres. Report both original openings in mm³.
    c = analyze(jaw, langmuir)
    assert c["unclassified_faces"] == 8 and len(c["features"]) == 2
    for hole in c["features"]:
        assert (hole["kind"], hole["status"]) == ("Through hole", "full")
        assert math.isclose(hole["nominal_mm3"], math.pi * 2.117**2 * 7.)
        assert hole["remaining_mm3"] == 0 and hole["reason"] is None
        assert "pocket_residual" not in hole
        assert hole["tool_guid"] == "349e7f49-aedf-45ea-92a4-031a7f311eea"
        assert (hole["row"], hole["ties"]) == (1, 1)
    assert all(sha256(p.read_bytes()).hexdigest() == INPUTS[p.name] for p in originals)
    print("PASS terminal study, partial pocket ties, holder availability and two complete holes")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions")
    main()

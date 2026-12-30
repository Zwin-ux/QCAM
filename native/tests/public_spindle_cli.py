"""Run the offline JSON commands in fresh processes on pinned public inputs."""
import argparse
from hashlib import sha256
import json
import math
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

CLI = Path(__file__).resolve().parents[1] / "tools" / "spindle.py"
HTNC = "643509f1d7cf1586aef86280c003ba1c892ffc302355c1ed0710394095599c1d"
PART = "eb2ca0dc954416e628931b09fa0285e4f8809c49c0dbc8bc5962b475bee597bf"
JAW = "eb9be8a39cf72832955cb3899035810aaf8491feb5671f48cb34437e62cec9e2"
LIB = "e274c7d1fac0a85a24e32aea6fab750747299b5451f578f478c2f5133a6f8b4c"
ARCHIVE = "b7503ee2d080a80e4dbac7ea10fe28c89c9e48f02c619061a847adad07c4902c"
BEARING = "70faa90eef9e3fd4d406feb96d88938d5df16a6388f5d7435ec2b3b9669ef38a"
MEMBER = "1613-0516-0008.STEP"


def command(folder, *words, error=False):
    cmd = [sys.executable, "-IB", CLI, *words]
    result = subprocess.run(cmd, cwd=folder, stdin=subprocess.DEVNULL, capture_output=True,
                            text=True, timeout=120)
    assert result.returncode == (2 if error else 0), (words[0], result.returncode)
    assert not result.stderr and len(result.stdout.splitlines()) == 1
    assert all(token not in result.stdout for token in
               (str(folder), str(CLI.parent), "private-marker", '"mesh"', '"common"', '"vertices"'))
    if words[0] != "members":
        assert MEMBER not in result.stdout
    data = json.loads(result.stdout)
    json.dumps(data, allow_nan=False)
    if error:
        assert set(data) == {"error"} and data["error"]
    else:
        assert data["command"] == words[0] and "error" not in data
    return data


def check_archive(folder, archive, params):
    listing = command(folder, "members", archive)
    assert listing["members"] == [MEMBER] and listing["archive_sha256"] == ARCHIVE
    source = (archive, "--member", MEMBER)
    pinned = (*source, "--archive-sha256", listing["archive_sha256"])
    info = command(folder, "inspect", *pinned, "--sha256", BEARING)
    assert info["archive_sha256"] == ARCHIVE and info["spindle_sha256"] == BEARING
    assert info["member_sha256"] == sha256(MEMBER.encode("utf-8")).hexdigest()
    assert len(info["solids"]) == 12 and info["machine_identity"] == "unverified"
    for bad in (("inspect", archive), ("inspect", archive, "--member", "private-marker.step"),
                ("inspect", *source, "--archive-sha256", "invalid"),
                ("inspect", *pinned, "--sha256", HTNC)):
        command(folder, *bad, error=True)
    # The correct STEP digest cannot override a changed archive pin.
    changed = ("0" if ARCHIVE[0] != "0" else "1") + ARCHIVE[1:]
    for mode, options in (("inspect", ()), ("simulate", (*params, "--solids", "1"))):
        result = command(folder, mode, *source, "--archive-sha256", changed,
                         "--sha256", BEARING, *options, error=True)
        assert "archive digest" in result["error"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixtures", type=Path)
    parser.add_argument("libraries", type=Path)
    parser.add_argument("spindle", type=Path)
    parser.add_argument("--archive", type=Path, help="Original goBILDA 1613-0516-0008.zip")
    args = parser.parse_args()
    kit = args.spindle.absolute()
    part = args.fixtures.absolute() / "Voltavox.step"
    fixture = args.fixtures.absolute() / "straight-jaw.step"
    cutters = args.libraries.absolute() / "Langmuir.json"
    inputs = {kit: HTNC, part: PART, fixture: JAW, cutters: LIB}
    if args.archive:
        inputs[args.archive.absolute()] = ARCHIVE
    assert all(sha256(p.read_bytes()).hexdigest() == key for p, key in inputs.items())
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        info = command(folder, "inspect", kit)
        assert info["machine_identity"] == "unverified" and info["spindle_sha256"] == HTNC
        assert info["archive_sha256"] is None and info["member_sha256"] is None
        assert [r["index"] for r in info["solids"]] == [1, 2, 3, 4, 5]
        assert info["solids"][2]["bounds"] == [-33.5, 194., -33.5, 33.5, 216., 33.5]

        params = ("--part", part, "--fixture", fixture, "--library", cutters,
                  "--axis=+Y", "--datum", "0", "0", "0")
        if args.archive:
            check_archive(folder, args.archive.absolute(), params)
        simulation = ("simulate", kit, *params, "--solids", "1,2,3")
        for bad in (("inspect", kit, "--archive-sha256", ARCHIVE),
                    ("inspect", kit, "--sha256", "0"*64), ("inspect", kit, "--sha", HTNC),
                    ("simulate", kit, *params, "--solids", "1,1"),
                    (*simulation, "--axis=+Z"), (*simulation, "--offset", "nan", "0")):
            command(folder, *bad, error=True)
        report = command(folder, *simulation, "--sha256", info["spindle_sha256"],
                         "--fixture-offset", "0", "0", "65", "--offset", "0", "12")
        assert report["sources_sha256"] == dict(part=PART, fixture=JAW, library=LIB)
        assert report["machine_identity"] == "unverified" and report["spindle_sha256"] == HTNC
        assert report["archive_sha256"] is None and report["member_sha256"] is None
        assert len(report["request_id"]) == 64
        assert report["selection"] == dict(solids=[1, 2, 3], axis="+Y", datum_mm=[0, 0, 0])
        placement = report["placement"]
        assert math.dist(placement["start_mm"], (-35.75, 46.625, -28.1)) < 1e-5
        assert math.dist(placement["end_mm"], (136.25, 46.625, -28.1)) < 1e-5
        assert report["assignment"]["feature"] == 1 and report["assignment"]["tool_guid"]
        assert math.isclose(report["largest_axial_cylinder_mm"], 67.)
        pairs = report["results"]
        assert set(pairs) == {"holder-part", "holder-fixture", "spindle-part", "spindle-fixture"}
        assert pairs["holder-fixture"]["status"] == pairs["holder-part"]["status"] == "separated"
        witness = pairs["spindle-fixture"]
        assert witness["status"] == "overlap" and witness["source_index"] in (1, 2, 3)
        assert math.isclose(witness["volume"], 3387.452591, abs_tol=1e-5)
        # Reverse the real third occurrence. Its end lies 216 mm below its
        # origin. An X-radius margin alone would miss the entire lower end.
        vertical = command(folder, "simulate", kit, "--part", part, "--fixture", fixture,
                           "--library", cutters, "--axis=-Y", "--datum", "0", "0", "0",
                           "--pass-axis", "Z", "--solids", "3", "--part-sha256", PART,
                           "--library-sha256", LIB)
        # Drawer top at -30.85, Fusion holder height 38.1 and solid end at 216.
        bottom = vertical["placement"]["start_mm"][2] + 38.1 - 216.
        assert math.isclose(bottom, -30.85 + 1., abs_tol=1e-5)
        assert vertical["results"]["spindle-part"]["status"]=="overlap"
        assert vertical["results"]["spindle-part"]["fraction"]==.125
        assert vertical["results"]["spindle-part"]["source_index"]==3
        for key in ("--part-sha256","--library-sha256"):
            command(folder,*simulation,key,"0"*64,error=True)
        assert not list(folder.iterdir())
    assert all(sha256(p.read_bytes()).hexdigest() == key for p, key in inputs.items())
    print("PASS local JSON commands, virtual endpoints, four comparisons and rejected inputs")
    if args.archive:
        print("PASS original ZIP, exact member and changed digest rejection")


if __name__ == "__main__":
    main()

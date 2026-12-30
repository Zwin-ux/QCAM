"""Check the NIST PTC V20 tool_motions pair in both directions and on cold reopen.

The standalone analytical prediction uses only the three pinned ASCII originals from
usnistgov/engineering-design-models at dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a.
The assembly establishes nominal CAD placement. Physical dimensions are unverified.
"""
import argparse
from hashlib import sha256
from itertools import product
from math import acos, hypot, pi, sqrt
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from qcam_core import cutter_library, setup_project, simulation, solid_difference
from qcam_core import regions, stepped_profiles, stock_comparison, stock_registration
from tests.public_cutters import FILES
from tests.public_stock_comparison import near
from tests.public_stock_registration import reject


PINS = {
    "spacer.prt.hh.sat.stp": "580e06835f0600e1936ceafd18fc3cad92beaa5713ebff68b00ba47d25ed24d2",
    "stock.prt.hh.sat.stp": "d6d259ccd6b20bba412b087dc4dd82820074321ca98ad1469bd04dbb951a8567",
    "tool_motions.asm.19": "46b5fbeca0b12964f21a6a09a89e9a2f795d2fa76c2c3b5662d0941a38d90a1e",
}
PART_SHA = PINS["spacer.prt.hh.sat.stp"]
STOCK_SHA = PINS["stock.prt.hh.sat.stp"]
PART_GEOMETRY = "e8ddb5c8854778f1f75093a1716504ca3beeeed295f6ec76b7739216de22846c"
STOCK_GEOMETRY = "e0568333a0e743482433e74ab941083b6d8d9f471678a152ca76f3e5974fb9b6"
# In order, shared, excess, shortfall in cubic millimeters.
EXPECTED = {
    0: (185097.29186843184, 48225.77388763559, 0.),
    1: (179078.4517848555, 54244.61397121192, 6018.840083576333),
    -1: (185097.29186843184, 48225.77388763559, 0.),
}


def source(folder, name):
    raw = (folder / name).read_bytes()
    assert sha256(raw).hexdigest() == PINS[name], name
    return raw.decode("ascii")


def registration(folder):
    # tool_motions.asm.19, 1-based lines 7047–7075. Equal member-to-model
    # matrices for spacer and STOCK imply identity of their relative frames.
    rows = source(folder, "tool_motions.asm.19").splitlines()
    matrix = ["$3FF,2*0", "$0,3FF,0", "$2*0,3FF", "$3*0"]
    assert rows[7046] == "@memb2model 49 2"
    for first, label, name in ((7048, 7059, "spacer"), (7066, 7075, "STOCK")):
        assert rows[first - 1] == "8 49 [4][3]"
        assert rows[first:first + 4] == matrix
        assert rows[label - 1] == "9 51 " + name
    # The embedded local_sys and transf blocks match too.
    for first in (2708, 2725, 2858, 2922):
        assert rows[first - 1:first + 3] == matrix


def entities(folder, name):
    # Only the literal record syntax in these two known files.
    compact = "".join(source(folder, name + ".prt.hh.sat.stp").split())
    assert compact.count("MANIFOLD_SOLID_BREP(") == 1
    assert compact.count("LENGTH_UNIT()") == 1
    assert "LENGTH_UNIT()NAMED_UNIT(*)SI_UNIT(.MILLI.,.METRE.)" in compact
    return {int(i): row for i, row in re.findall(r"#(\d+)=([^;]+);", compact)}


def point(records, number):
    row = records[number]
    assert row.startswith("CARTESIAN_POINT(")
    return tuple(float(s) for s in row.split(",(")[1][:-2].split(","))


def radius(records, *numbers):
    arcs = [records[i] for i in numbers]
    assert all(row.startswith(("CIRCLE(", "CYLINDRICAL_SURFACE(")) for row in arcs)
    values = {float(row.rsplit(",", 1)[1][:-1]) for row in arcs}
    assert len(values) == 1
    return values.pop()


def blank(folder, ymax, zmax):
    s = entities(folder, "stock")
    # Vertex points of the X=max face in boundary order, followed by X=0.
    end = [point(s, i) for i in (1, 3, 11, 19)]
    start = [point(s, i) for i in (41, 72, 96, 50)]
    length = end[0][0]
    assert all(p[0] == length and q == (0., *p[1:]) for p, q in zip(end, start))
    # The six plane faces make a prism with a skew YZ section. Integrate
    # its actual polygon, since the bounding box would overstate volume.
    assert sum(row.startswith("PLANE(") for row in s.values()) == 6
    twice_area = 0.
    for (_, y, z), (_, v, w) in zip(end, end[1:] + end[:1]):
        twice_area += y*w - z*v
        # Each corner of the spacer's enclosing rectangle is strictly
        # inside each directed side. All changes below affect only X.
        for a, b in product((-ymax, ymax), (-zmax, zmax)):
            assert (v-y)*(b-z) - (w-z)*(a-y) > 0
    return length, length * twice_area / 2


def prediction(folder):
    registration(folder)
    p = entities(folder, "spacer")
    # End planes #929, #601 and four outside cylindrical faces on X.
    assert point(p, 925) == (0., 0., 0.)
    length, _, _ = point(p, 597)
    outer = radius(p, 757, 810, 859, 905)
    # Y limits from #732/#834, Z limits from #785/#887.
    ymax, zmax = point(p, 728)[1], point(p, 781)[2]
    assert ymax == -point(p, 830)[1] and zmax == -point(p, 883)[2]
    stock_length, stock = blank(folder, ymax, zmax)
    assert max(ymax, zmax) < outer < hypot(ymax, zmax)  # four disjoint caps

    def cap(distance):
        return outer**2 * acos(distance / outer) - distance * sqrt(outer**2 - distance**2)

    # Two through-holes parallel to X, each formed by two half cylinders.
    hole = radius(p, 633, 651, 683, 701, 565, 585, 624, 674)
    _, cy, cz = point(p, 561)
    assert point(p, 581) == (length, -cy, cz)
    assert point(p, 620) == (0., -cy, cz) and point(p, 670) == (0., cy, cz)
    assert hypot(cy, cz) + hole < outer and cy + hole < ymax and cz + hole < zmax
    slab_area = pi*outer**2 - 2*(cap(ymax) + cap(zmax) + pi*hole**2)

    # The orthogonal bore has matching steps on both sides of Z=0.
    # Circle centres give axial stations. Paired arc records give radii.
    x, _, z1 = point(p, 13)                          # #17, #32
    z2, z3 = point(p, 131)[2], point(p, 304)[2]     # #135, #308
    for i, j, z in ((13, 28, z1), (131, 188, z2), (304, 354, z3), (404, 454, zmax)):
        for number, signed in ((i, z), (j, -z)):
            a, b, c = point(p, number)
            assert a == x and abs(b) < 1e-12 and c == signed
    r1 = radius(p, 17, 32, 41, 65)
    r2 = radius(p, 75, 105, 135, 192)
    r3 = radius(p, 239, 269, 308, 358)
    lip = radius(p, 408, 458)                       # conical mouths #417/#467
    largest = max(r1, r2, r3, lip)
    assert 0 < z1 < z2 < z3 < zmax and hypot(largest, zmax) < outer
    assert largest < min(cy - hole, x - 1., length - x)  # clear both holes and first slab
    half = pi * (z1*r1**2 + (z2-z1)*r2**2 + (z3-z2)*r3**2
                 + (zmax-z3)*(r3**2 + r3*lip + lip**2)/3)
    part = length * slab_area - 2 * half
    assert stock_length - 1. > length
    # Offset adds to the stock's coordinates. Only +1 loses material at
    # X=0..1. Negative and positive offsets are test perturbations.
    result = {}
    for dx in (0, 1, -1):
        shortfall = max(0, dx) * slab_area
        shared = part - shortfall
        result[dx] = shared, stock - shared, shortfall
        for value, published in zip(result[dx], EXPECTED[dx], strict=True):
            near(value, published)
    return result


def automatic(part, libraries):
    # The section in prediction() has three stages on each side of one
    # central bore. The two internal annuli at Z=±30.988 are not exits.
    staged = regions.inspect(part)["staged"]
    assert not staged["openings"] and stepped_profiles.verified(part) == ()
    exclusion, = staged["excluded"]
    assert exclusion["faces"] == list(range(11))  # seven walls and four shoulders
    assert "Unsupported" in exclusion["reason"] and "7" in exclusion["reason"]
    assert staged["unclassified"] == list(range(11, 23))
    for name, (digest, _, _) in FILES.items():
        library = cutter_library.load_cutters(libraries / name, expected_sha256=digest)
        study = simulation.simulate(part, library)
        assert (study.source_key, study.geometry) == (part.key, PART_GEOMETRY)
        assert study.library is library and study.other_faces == 20
        assert len(study.choices) == 7 and not study.counterbores
        denhac = name == "Denhac.json"
        assert study.simulated == (2 if denhac else 0)
        for index, choice in enumerate(study.choices):
            hole = choice.hole
            assert not choice.partial
            if index < 3:
                assert hole.kind == "Through hole" and not hole.reason
                assert hole.axis == ((1, 0, 0) if index < 2 else (0, 0, 1))
                near(hole.diameter, 7.1374 if index < 2 else 6.35)
                near(hole.depth, 31.75 if index < 2 else 56.261)
            else:
                assert hole.kind == "Bore segment" and hole.reason
            if denhac and index < 2:
                assert choice.tool is library.rows[2] and choice.ties == 1
            else:
                assert choice.disk is None and choice.reason and not choice.ties
        print(f"PASS spacer {name} {study.simulated}/7, four unsupported bore segments")


def compare(part, stock, result, dx, expected, *, reverse=False):
    offset = (-dx if reverse else dx, 0, 0)
    assert result.offset == offset
    assert solid_difference.matches(part, stock, result.difference, offset=offset)
    shared, excess, shortfall = expected[dx]
    if reverse:
        excess, shortfall = shortfall, excess
    near(result.shared_mm3, shared)
    near(result.excess_mm3, excess)
    near(result.shortfall_mm3, shortfall)
    near(result.part_mm3, shared + shortfall)
    near(result.stock_mm3, shared + excess)
    assert result.short == bool(shortfall) == bool(result.difference.removed)
    assert bool(result.difference.added) == bool(excess)
    assert not solid_difference.matches(stock, part, result.difference, offset=offset)


def inputs(paths, reader):
    part, stock = (setup_project.import_step(path, reader, Event()) for path in paths)
    for body, digest, geometry, faces in ((part, PART_SHA, PART_GEOMETRY, 23),
                                          (stock, STOCK_SHA, STOCK_GEOMETRY, 6)):
        assert body.key == "step:" + digest and body.unit == "mm"
        assert body.index.geometry_digest == geometry and len(body.mesh["faces"]) == faces
    return part, stock


def check(paths, reader, libraries, expected):
    part, stock = inputs(paths, reader)
    automatic(part, libraries)
    reject(TypeError, stock_comparison.assess, part, stock, reader, Event())
    reject(solid_difference.DifferenceError, stock_comparison.assess, part, stock, reader,
           Event(), offset=None)
    with TemporaryDirectory(prefix="qcam-public-blank-") as temp:
        folder = Path(temp).resolve()
        for dx in expected:
            offset = (dx, 0, 0)
            result = stock_comparison.assess(part, stock, reader, Event(), offset=offset)
            compare(part, stock, result, dx, expected)
            other = stock_comparison.assess(stock, part, reader, Event(), offset=(-dx, 0, 0))
            compare(stock, part, other, dx, expected, reverse=True)
            pack = stock_registration.pack
            reject(ValueError, pack, stock, part, result, offset_mm=offset)
            reject(ValueError, pack, part, stock, result, offset_mm=(dx, 1, 0))
            record = pack(part, stock, result, offset_mm=offset)
            destination = folder / f"Shift-{dx}.qstock"
            stock_registration.write(destination, record)
            reject((OSError, ValueError), stock_registration.write, destination, record)
            assert stock_registration.read(destination) == record
            print(f"PASS analytical stock X {dx:+d} mm forward and reverse", flush=True)
        subprocess.run([sys.executable, "-IB", str(Path(__file__).resolve()),
                        *map(str, paths), str(libraries), "--cold", str(folder)],
                       cwd=folder, check=True, timeout=150)
        terminal(paths, libraries / "Denhac.json", folder)


def terminal(paths, library, folder):
    """Match a direct placement to a fresh .qstock remeasurement without sharing state."""
    import json

    options = ["--part", str(paths[0]), "--library", str(library), "--stock", str(paths[1])]
    record = folder / "Shift-1.qstock"
    original = {f.name: f.read_bytes() for f in folder.iterdir()}

    def run(*args, refuse=False, command="stock"):
        result = subprocess.run([sys.executable, "-IB", str(ROOT / "tools/spindle.py"),
                                 command, *options, *args], cwd=folder, capture_output=True, timeout=90)
        assert result.returncode == (2 if refuse else 0) and not result.stderr, result.stdout[:120]
        assert all(token not in result.stdout for token in (b".stp", b"Shift-1", b"secret-marker",
                                                           b"/private/", b"/Users/", b"Denhac.json"))
        assert original == {f.name: f.read_bytes() for f in folder.iterdir()}
        payload = json.loads(result.stdout)
        if refuse:
            assert set(payload) == {"error"} and payload["error"]
        return payload

    saved = ("--registration", str(record))
    direct = ("--offset", "1", "0", "0")
    pins = ("--part-sha256", PART_SHA, "--stock-sha256", STOCK_SHA,
            "--library-sha256", FILES[library.name][0])
    shown = run(*direct, *pins)
    again = run(*saved, *pins)
    assert shown.pop("registration_sha256") is None
    assert again.pop("registration_sha256") == sha256(original[record.name]).hexdigest()
    assert shown == again and shown["schema"] == "qcam.stock-comparison/1"
    assert shown["command"] == "stock" and shown["stock_translation_mm"] == [1., 0., 0.]
    assert shown["stock_sha256"] == STOCK_SHA and shown["stock_geometry_sha256"] == STOCK_GEOMETRY
    for key, expected in zip(("shared_mm3", "excess_mm3", "shortfall_mm3"), EXPECTED[1], strict=True):
        near(shown[key], expected)
    near(shown["part_mm3"], EXPECTED[0][0])
    near(shown["stock_mm3"], sum(EXPECTED[0]))
    for direction in ("excess", "shortfall"):
        rows = shown[direction]
        assert rows
        near(sum(row["volume_mm3"] for row in rows), shown[direction + "_mm3"])
        for row in rows:
            for role, count in (("part_faces", 23), ("stock_faces", 6)):
                assert all(1 <= face <= count for face in row[role])
    slab, = shown["shortfall"]
    near(slab["min_xyz_mm"][0], 0.)
    near(slab["max_xyz_mm"][0], 1.)
    assert slab["part_faces"] and slab["stock_faces"]
    target = shown["target"]
    assert target["sources_sha256"] == dict(part=PART_SHA, geometry=PART_GEOMETRY, library=pins[-1])
    assert [row["status"] for row in target["features"]] == ["full"] * 2 + ["unresolved"] + ["unsupported"] * 4
    for extra in ((), direct + saved, direct + direct, ("--offset", "secret-marker", "0", "0"),
                  ("--offset", "NaN", "0", "0"), saved + ("--stock-sha256", PART_SHA),
                  direct + ("--stock-sha256", PART_SHA), direct + ("--part-sha256", STOCK_SHA),
                  direct + ("--library-sha256", STOCK_SHA), ("--registration", "secret-marker.qstock")):
        run(*extra, refuse=True)
    del options[-2:]
    reference = run(command="analyze")
    assert reference.pop("command") == "analyze" and reference == target
    print("PASS stock terminal direct and remeasured, exact feature parity and ten refusals")


def reopen(paths, reader, folder, expected):
    active = setup_project.import_step(paths[0], reader, Event())
    for dx in expected:
        record = stock_registration.parse(stock_registration.read(folder / f"Shift-{dx}.qstock"))
        assert record.offset_mm == (dx, 0, 0)
        restored = stock_registration.remeasure(record, active, paths[1], reader, Event())
        assert restored.part is not active and restored.part.raw == active.raw
        assert restored.stock.key == "step:" + STOCK_SHA
        compare(restored.part, restored.stock, restored.comparison, dx, expected)
        if dx == 1:
            reject(ValueError, stock_registration.remeasure, record, restored.stock,
                   paths[0], reader, Event())
            reject(ValueError, stock_registration.remeasure, record, active,
                   paths[0], reader, Event())
            reject((ValueError, OSError), stock_registration.remeasure, record, active,
                   folder / "Absent.stp", reader, Event())
    print("PASS cold blank registration at three translations with swapped and missing inputs refused")


def main():
    if not __debug__:
        raise RuntimeError("Assertions are required")
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("part", "stock", "libraries"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--cold", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    paths = args.part.absolute(), args.stock.absolute()
    folder = paths[0].parent
    assert paths == tuple(folder / name for name in tuple(PINS)[:2])
    expected = prediction(folder)
    reader = Path(os.environ["QCAM_READER_PYTHON"])
    if args.cold:
        reopen(paths, reader, args.cold, expected)
    else:
        check(paths, reader, args.libraries.absolute(), expected)
    assert prediction(folder) == expected


if __name__ == "__main__":
    main()

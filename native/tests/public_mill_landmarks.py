"""Published motion ranges in two original, locally unassessed LinuxCNC studies."""
import argparse
from bisect import bisect_left
from collections import Counter
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
import re
import runpy
import sys

ROOT = Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT / "launch.py"))["verify"]()
sys.path.insert(0, str(ROOT))
from qcam_core import mill_landmarks, mill_study
from qcam_core.setup_project import read_bounded


# LinuxCNC 2.9.10, commit 86cdca76fa2a36274c432caa21952b23c267989a.
LATCH = ("cam-nisley/cam.ngc",
         "53b44dd2d014595eaccae098364aaf904fbd27bc2278bf3f368536a961972a4a",
         "eaa5ccb98fa0c852c3141f9b229450b09aea313a4b53d06995f291e9704856fc")
CORNERS = ("inside-corners/test.ngc",
           "ffb83afccac02bc1e4398b4e55f2341689b5a832f81f313a2b8fec332119014a",
           "b12d92882dcd6df7389516a54741f8642ddec1c385ba9d56abbc46c21ee0d3ed")


def physical_rows(data):
    rows = data.decode("ascii").splitlines()
    assert all(r.startswith(" N..... ") for r in rows)
    motions = [n for n, row in enumerate(rows, 1)
               if row[8:].startswith(("STRAIGHT_TRAVERSE(", "STRAIGHT_FEED(", "ARC_FEED("))]
    return rows, motions


def latch_ranges(rows, motions):
    """Independent counts from the repeated Z levels in the original record."""
    assert (len(rows), len(motions)) == (1213, 317)
    # Operation marker, [first, stop), level markers, radius count and motions per radius.
    operations = (
        ("Shaft", 78, 5, 101, (81, 142, 203, 264, 325, 386), 5, 3),
        ("Cam OD", 447, 101, 129, (450, 475, 500, 525), 2, 3),
        ("Cam ID", 550, 131, 315, (571, 727, 883, 1039), 5, 9),
    )
    for name, marker, start, stop, levels, count, width in operations:
        assert f"--- Cut {name}".lower() in rows[marker-1].lower()
        yield "operation", marker, start, stop, None, name
        # Each level opens with a separate linear move before its first radius.
        size = 1 + count * width
        assert start + len(levels) * size == stop
        for i, level in enumerate(levels):
            a = start + i * size
            assert "to new Z level" in rows[level-1] and motions[a] == level+1
            assert "STRAIGHT_FEED(" in rows[motions[a]-1]
            yield "level", level, a, a+size, None, name
            for j in range(count):
                first = a + 1 + j * width
                if name == "Cam ID":
                    radius, cue = level + 14 + 30*j, "left side of air pass"
                else:
                    radius, cue = level + 4 + 12*j, "one pass CCW around shaft"
                assert cue in rows[radius-1] and motions[first] == radius+1
                assert "ARC_FEED(" in rows[motions[first]-1]
                yield "radius", radius, first, first+width, None, name


def printed_contour(rows, motions, plane):
    """Compare the recorded in-plane coordinates without calculating offsets."""
    for row in motions:
        kind, body = rows[row-1][8:-1].split("(")
        values = tuple(map(Decimal, body.split(",")))
        if kind == "ARC_FEED":
            # Published arc fields already follow plane order, including the center and turn.
            yield kind, values[:5]
        else:
            assert kind == "STRAIGHT_FEED"
            yield kind, values[:2] if plane == "XY" else (values[2], values[0])


def corner_ranges(rows, motions):
    """Pair by plane and ordinal. Both the first and third markers say left."""
    assert (len(rows), len(motions)) == (592, 302)
    # On/off physical rows, first/stop motion indexes, partner's first index.
    spans = ((28, 107, 4, 43, 157), (115, 205, 48, 98, 198), (213, 304, 103, 154, 250),
             (310, 389, 157, 196, 4), (394, 484, 198, 248, 48), (489, 580, 250, 301, 103))
    for i, (on, off, first, stop, other) in enumerate(spans):
        plane = "XY" if i < 3 else "ZX"
        side = ("left", "right", "left")[i % 3]
        selection = next(r for r in reversed(rows[:on-1]) if "SELECT_PLANE(" in r)
        assert ("PLANE_XY" if plane == "XY" else "PLANE_XZ") in selection
        assert "compensation on " + side in rows[on-1] and "compensation off" in rows[off-1]
        assert (bisect_left(motions, on), bisect_left(motions, off)) == (first, stop)
        if plane == "XY":
            xy = list(printed_contour(rows, motions[first:stop], "XY"))
            zx = list(printed_contour(rows, motions[other:other+stop-first], "ZX"))
            assert xy == zx and sum(kind == "STRAIGHT_FEED" for kind, _ in xy) == 16
        yield "contour", on, first, stop, other, (plane, side, i % 3 + 1)


def check(source, digest, data, expected):
    rows, motions = physical_rows(data)
    result = mill_landmarks.landmarks(digest, data)
    assert type(result) is tuple
    for item, target in zip(result, expected(rows, motions), strict=True):
        kind, marker, first, stop, partner, label = target
        assert not hasattr(item, "__dict__")
        assert all(type(n) is int for n in (item.marker, item.first, item.stop))
        assert item.partner is None or type(item.partner) is int
        assert (item.kind, item.marker, item.first, item.stop, item.partner) == target[:5], (item, target)
        assert 0 <= first < stop <= len(motions) and marker < motions[first]
        if partner is None:
            assert label in item.label, (item, label)
        else:
            plane, side, ordinal = label
            assert plane in item.label and side in item.label.lower(), item
            assert ordinal in map(int, re.findall(r"\d+", item.label)), item
            peer = next(p for p in result if p.first == partner)
            assert peer.partner == first and peer.stop - peer.first == stop - first
    try:
        result[0].first = result[0].first
    except AttributeError:
        pass
    else:
        raise AssertionError("A published range was mutable")
    if expected is latch_ranges:
        assert Counter(p.kind for p in result) == dict(operation=3, level=14, radius=58)
        for index in (5, 101, 131):
            assert [p.kind for p in result if p.first == index] == ["operation", "level"]
        # The shaft's last level and both cam openings share the same printed Z.
        # The three marker ranges must remain distinct.
        tied = [p.first for p in result if p.kind == "level"
                and Decimal(rows[motions[p.first]-1].split(",")[2]) == Decimal("-4.1700")]
        assert tied == [85, 101, 131]
        # Exclude setup, the two inter-operation moves at rows 554 and 558, and departure.
        gaps = [i for i in range(317) if not any(p.first <= i < p.stop for p in result)]
        assert gaps == [0, 1, 2, 3, 4, 129, 130, 315, 316]
    else:
        assert len(result) == 6 and len({p.label for p in result}) == 6

    # A printed marker is not an event or a source-line association.
    study = mill_study.build(source, source, 1, "explicit", record=data)
    assert [m.record for m in study.reference.motions] == motions
    assert study.alignment.total == len(motions) and not study.alignment.complete
    assert study.alignment.evaluated == study.alignment.agreed == 0 and not study.alignment.rows
    for path in (study.original, study.working):
        assert path.review.blocker and path.review.blocker.line == 1 and not path.review.events


def reject(digest, data):
    try:
        mill_landmarks.landmarks(digest, data)
    except ValueError:
        return
    raise AssertionError("Accepted an unpaired or truncated reference")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("inputs", type=Path)
    folder = parser.parse_args().inputs.resolve() / "linuxcnc/tests/interp"
    for (path, digest, pin), expected, other in ((LATCH, latch_ranges, CORNERS), (CORNERS, corner_ranges, LATCH)):
        source = read_bounded(folder / path, 1 << 20)
        data = read_bounded((folder / path).with_name("expected"), 128 << 10)
        assert sha256(source).hexdigest() == digest and sha256(data).hexdigest() == pin
        check(source, digest, data, expected)
        reject(sha256(source[:-1]).hexdigest(), data)
        reject(other[1], data)
        reject(digest, data[:-1])
    print("PASS 3 operations, 14 levels, 58 radii, 6 paired contours, both originals blocked")


if __name__ == "__main__":
    main()

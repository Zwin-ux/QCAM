"""Check event changes against four pinned CAMotics 1.2.0 projects, offline."""
import argparse
from bisect import bisect_left, bisect_right
from hashlib import sha256
from math import ceil, fsum, hypot, isclose, sqrt, ulp
from pathlib import Path
import re
import runpy
import sys

ROOT = Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT / "launch.py"))["verify"]()
sys.path.insert(0, str(ROOT))
from qcam_core import mill_material as mm
from qcam_core.setup_project import read_bounded


# Program and companion SHA-256 pairs from the N35 CAMotics input manifests.
PINS = {
    "Rotating squares": (
        "97f4176de479deabe512a768c3c116272a132e0a03a8bf420553c139ea3c6a5b",
        "44b7abc43180e7c4c491ff91e3cbf52df7b503200d71d50718ed8cdba4e9f129"),
    "Scorpion": (
        "237ab729c95c191687489ed9228ded17d5fb912dc85802d9233dc6970fd886ba",
        "4fa35b8e17d5e7b274f35d2f84669ee1319f27918ec11a852e3c1daf8725d3f6"),
    "Bear relief": (
        "43e8321cb74ffffa96564b2e85230d779d9b02de17bbdad233f7a19df1508940",
        "f3279abd67594a8016a56ed6dc68d0cb90bd0ea2811ea43fdb40219d3855a7df"),
    "Flower mold": (
        "145b29613e6cc0d4574a2db55ff2bd07d881ada9fa6bcb2557003b81911baebe",
        "7ee681f2c1030f6f1a926fb5427f20ebe23e8e78c8d21d4da8d9fb61012e7a27"),
}

# Original project bounds, tool radius in mm and one-based opening sweep rows.
# All stock tops are Z0. Bear specifies a 1/8 inch ball. Flower uses inch XYZ.
CASES = {
    "Rotating squares": ((-75, -75, -5), (75, 75), .5, 7, 8),
    "Scorpion": ((14.1468, -5.4365, -3), (216.309, 247.905), .5, 6, 6),
    "Bear relief": ((0, 0, -20), (80, 80), 25.4 / 16, 7, 9),
    "Flower mold": ((-3.92956, -3.92829, -9.95121), (61.0796, 61.0529), .5, 81, 81),
}


def feeds(raw):
    """Only these pinned files. Absolute linear moves, one event per source row."""
    point = {}
    scale = 25.4 if b"G20" in raw else 1.
    active = False
    for row in raw.decode("ascii").splitlines():
        if mode := re.search(r"G([01])(?!\d)", row):
            active = mode[1] == "1"
        words = re.findall(r"([XYZ])(-?[.\d]+)", row)
        before = point.copy()
        point.update((axis, scale * float(value)) for axis, value in words)
        if active and words:
            yield tuple(before[k] for k in "XYZ"), tuple(point[k] for k in "XYZ")
        else:
            yield None


def opening(name, moves, changes, dx, dy):
    """Independent center samples for the first lowering and overlapping Bear cuts."""
    lo, hi, radius, first, last = CASES[name]
    assert changes[0].following == first - 1
    heights = {}
    repeated = 0
    for line in range(first, last + 1):
        (x0, y0, z0), (x1, y1, z1) = moves[line - 1]
        assert y0 == y1 and x0 <= x1 and z1 <= z0
        drops = []
        for j in range(ceil((hi[1] - lo[1]) / .25)):
            lateral = lo[1] + (j + .5) * dy - y0
            if abs(lateral) > radius:
                continue
            half = sqrt(radius**2 - lateral**2)
            for i in range(ceil((hi[0] - lo[0]) / .25)):
                x = lo[0] + (i + .5) * dx
                if not x0 - half <= x <= x1 + half:
                    continue
                if name == "Bear relief":
                    # Vertical plunge, then two level moves. Nearest point wins.
                    along = max(x0 - x, x - x1, 0.)
                    new = z1 + radius - sqrt(max(0., radius**2 - hypot(lateral, along)**2))
                elif x0 == x1:
                    new = z1
                else:
                    # Flat end descending along X. Last point in the disk wins.
                    new = z0 + (z1 - z0) * min(1., (x + half - x0) / (x1 - x0))
                old = heights.get((i, j), 0.)
                if new < old:
                    repeated += old < 0.
                    drops.append(old - new)
                    heights[i, j] = new
        got = changes[line - 1]
        assert got.cells == len(drops) > 0, (name, line, got, len(drops))
        assert abs(got.volume - fsum(drops) * dx * dy) < 1e-8, (name, line, got)
    if name == "Bear relief":
        assert repeated and isclose(changes[6].side, -1.5865) and isclose(changes[6].floor, 2.632)
    elif name == "Scorpion":
        assert changes[5].floor == 0.
    elif name == "Flower mold":
        assert all(c.feed and not c.cells and c.following == 80 for c in changes[4:80])
    else:
        # N35 independent occupancy masks, 0.25 mm grid, after each source row.
        assert isclose(min(c.side for c in changes if c.feed), 3.789322)
        for line, count in ((7, 12), (8, 172), (137, 58412), (139, 58412), (287, 107572)):
            assert sum(c.cells for c in changes[:line]) == count
            assert fsum(c.volume for c in changes[:line]) == count * .25**2 * 3


def check(name, raw, meta):
    moves = list(feeds(raw))
    lo, hi, radius, _, _ = CASES[name]
    dx, dy = ((b - a) / ceil((b - a) / .25) for a, b in zip(lo, hi))
    result = mm.solve(raw, meta, pitch=.25)
    assert len(result.offsets) == len(moves) + 1
    changes = [mm.event_change(result, i) for i in range(len(moves))]
    opening(name, moves, changes, dx, dy)
    ids = memoryview(result.ids).cast("I")
    old, new = memoryview(result.before).cast("d"), memoryview(result.after).cast("d")
    spans = list(zip(result.offsets, result.offsets[1:]))
    cuts = [i for i, (a, b) in enumerate(spans) if b > a]
    for i, (move, c, (a, b)) in enumerate(zip(moves, changes, spans, strict=True)):
        where = name, i + 1, c
        left, right = bisect_left(cuts, i), bisect_right(cuts, i)
        assert c.previous == (cuts[left - 1] if left else None), where
        assert c.following == (cuts[right] if right < len(cuts) else None), where
        assert c.feed is (move is not None), where
        assert c.cells == len(set(ids[a:b])) == b - a, where
        if a == b:
            assert c.volume == 0., where
        else:
            # Sum individual height differences independently of cumulative totals.
            expected = fsum(old[k] - new[k] for k in range(a, b)) * dx * dy
            tolerance = max(1e-11, (b - a + 1) * ulp(result.volumes[i + 1]))
            assert expected > 0 and abs(c.volume - expected) <= tolerance, where
        if move:
            # Each signed distance is affine along the move, so inspect both ends.
            side = min(min(x-lo[0], hi[0]-x, y-lo[1], hi[1]-y) for x, y, z in move) - radius
            assert abs(c.side - side) < 1e-9, where
            assert abs(c.floor - (min(p[2] for p in move) - lo[2])) < 1e-9, where
        else:
            assert c.side is c.floor is None and c.cells == 0, where
    for invalid in (-1, len(moves), False, 1.0):
        try:
            mm.event_change(result, invalid)
        except ValueError:
            continue
        raise AssertionError((name, "accepted invalid event", invalid))
    try:
        changes[0].cells = 1
    except AttributeError:
        pass
    else:
        raise AssertionError("Mutable event change")
    return len(moves)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mill", type=Path)
    base = parser.parse_args().mill.resolve() / "camotics"
    count = 0
    for name, (digest, companion) in PINS.items():
        source = mm.SOURCES[digest]
        assert (source.name, source.metadata) == (name, companion)
        path = base / source.path
        raw = read_bounded(path, 1 << 20)
        meta = mm.document(path, digest)
        assert sha256(raw).hexdigest() == digest and sha256(meta).hexdigest() == companion
        count += check(name, raw, meta)
    print("PASS", count, "assessed events, sampled changes, neighbors and stock-relative distances")


if __name__ == "__main__":
    main()

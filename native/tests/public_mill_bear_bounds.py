"""Verify the private Bear depth interval against the original paired public inputs."""

from array import array
from argparse import ArgumentParser
from bisect import bisect_left, bisect_right
from collections import Counter
from dataclasses import dataclass, replace
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
import json
from math import ceil, floor, isqrt, nextafter
from pathlib import Path
from random import Random
import re
from time import perf_counter, perf_counter_ns
import sys
from unittest.mock import patch


PROGRAM = "43e8321cb74ffffa96564b2e85230d779d9b02de17bbdad233f7a19df1508940"
PROJECT = "f3279abd67594a8016a56ed6dc68d0cb90bd0ea2811ea43fdb40219d3855a7df"
EVENTS = 15163
FEEDS = range(7, 15159)
PREFIXES = (0, *range(1, 11), 13, 18, 561, 820, 7582, *range(15158, 15164))
TICKS = 2**24
VOLUME = 128_000
SCALE = 2**60
HEIGHT = 20 * SCALE
TICK = HEIGHT // TICKS
SPAN = 80 * SCALE
WORD = re.compile(r"([A-Z])(-?\d+(?:\.\d+)?)")


@dataclass(frozen=True)
class Position:
    kind: str
    first: tuple | None
    last: tuple | None
    tool: int
    feed: Decimal | None


def pinned(path, digest):
    data = path.read_bytes()
    assert sha256(data).hexdigest() == digest, f"Original input digest mismatch: {path.name}"
    return data


def recover(source, companion):
    """Lex only the observed grammar of this immutable public input."""
    project = json.loads(companion, parse_float=Decimal)
    assert project["units"] == "metric" and project["files"] == ["bear.nc"]
    assert project["workpiece"] == {
        "automatic": False, "margin": 0,
        "bounds": {"min": [0, 0, -20], "max": [80, 80, 0]},
    }
    assert set(project["tools"]) == {"1"}
    tool = project["tools"]["1"]
    assert (tool["units"], tool["shape"], tool["diameter"], tool["length"]) == (
        "imperial", "ballnose", Decimal("0.125"), 1,
    )
    radius_mm = tool["diameter"] * Decimal("25.4") / 2
    assert radius_mm == Decimal("1.5875")
    assert Decimal(tool["length"]) * Decimal("25.4") == Decimal("25.4")

    lines = source.decode("ascii").splitlines()
    assert len(lines) == EVENTS
    xyz = {axis: None for axis in "XYZ"}
    previous = None
    modal_motion = mode = feed = None
    tool = 0
    result = []
    observed = Counter()
    for number, line in enumerate(lines, 1):
        tokens = WORD.findall(line)
        assert "".join(a + b for a, b in tokens) == line, number
        words = {a: Decimal(b) for a, b in tokens}
        assert len(tokens) == len(words) and set(words) <= set("XYZGTMFS"), number
        g, m = words.get("G"), words.get("M")
        assert g in (None, 0, 1, 17, 21) and m in (None, 3, 6, 30), number
        if g == 21:
            mode = "metric"
        if "T" in words:
            assert m == 6 and words["T"] == 1 and number == 1
            tool = int(words["T"])
        if "F" in words:
            feed = words["F"]
        if g in (0, 1):
            modal_motion = ("rapid", "feed")[int(g)]
        if m == 30:
            assert number == EVENTS and len(words) == 1
            result.append(Position("end", None, None, tool, feed))
            continue
        axes = set(words).intersection(xyz)
        if not axes:
            result.append(Position("state", None, None, tool, feed))
            continue
        assert mode == "metric" and modal_motion is not None
        xyz.update({axis: words[axis] for axis in axes})
        if None in xyz.values():
            assert number == 4 and axes == {"Z"}
            result.append(Position("state", None, None, tool, feed))
            continue
        point = tuple(xyz[axis] for axis in "XYZ")
        if modal_motion == "feed":
            assert tool == 1 and previous is not None and feed == 6000
            moves = tuple(a != b for a, b in zip(previous, point))
            observed[moves] += 1
        result.append(Position(modal_motion, previous, point, tool, feed))
        previous = point
    assert [move.kind for move in result] == (
        ["state"] * 4 + ["rapid"] * 2 + ["feed"] * len(FEEDS) + ["rapid"] * 4 + ["end"]
    )
    assert observed == {(True, False, True): 13437, (True, False, False): 1394,
                        (False, True, False): 320, (False, False, True): 1}
    assert result[4].first is None and result[4].last == (0, 0, 20)
    assert result[-2].last == (0, 0, 20)
    return result, lattice(float(radius_mm))


def lattice(value):
    numerator, denominator = float(value).as_integer_ratio()
    assert SCALE % denominator == 0
    return numerator * (SCALE // denominator)


@dataclass(frozen=True)
class Sweep:
    start: tuple[int, int, int]
    step: tuple[int, int, int]
    box: tuple[int, int, int, int]

    def near(self, rect, radius):
        x0, x1, y0, y1 = self.box
        a, b, c, d = rect
        return x0 - radius <= b and x1 + radius >= a and y0 - radius <= d and y1 + radius >= c


def exact_sweep(item):
    start = tuple(map(lattice, item.first))
    end = tuple(map(lattice, item.last))
    return Sweep(start, tuple(b - a for a, b in zip(start, end)),
                 (*sorted((start[0], end[0])), *sorted((start[1], end[1]))))


def contact(sweep, rect, depth, radius, *, strict=False):
    """Test reach or strictly greater depth using exact time-domain quadratics.

    A point is a degenerate rectangle. On each time interval the closest XY
    point and the positive part of the vertical term are affine. Minimize the
    sum of their squares on that closed interval, including the vertex.
    """
    tip_peak = -min(sweep.start[2], sweep.start[2] + sweep.step[2])
    if depth > tip_peak or (strict and (depth >= HEIGHT or depth == tip_peak)):
        return False
    a, b, c, d = rect
    x, y, z = sweep.start
    vx, vy, vz = sweep.step
    vertical = z + radius + depth
    times = {Fraction(0), Fraction(1)}
    for base, velocity, edges in ((x, vx, (a, b)), (y, vy, (c, d)), (vertical, vz, (0,))):
        if velocity:
            for edge in edges:
                t = Fraction(edge - base, velocity)
                if 0 < t < 1:
                    times.add(t)
    limits = sorted(times)
    r2 = radius * radius
    for left, right in zip(limits, limits[1:]):
        mid = (left + right) / 2
        terms = []
        for base, velocity, low, high in ((x, vx, a, b), (y, vy, c, d)):
            value = base * mid.denominator + velocity * mid.numerator
            if value < low * mid.denominator:
                terms.append((base - low, velocity))
            elif value > high * mid.denominator:
                terms.append((base - high, velocity))
        if vertical * mid.denominator + vz * mid.numerator > 0:
            terms.append((vertical, vz))
        quadratic = sum(velocity * velocity for _, velocity in terms)
        linear_half = sum(base * velocity for base, velocity in terms)
        constant = sum(base * base for base, _ in terms) - r2
        probes = (left, right)
        if quadratic:
            vertex = Fraction(-linear_half, quadratic)
            if left < vertex < right:
                probes += (vertex,)
        for t in probes:
            n, den = t.numerator, t.denominator
            distance = quadratic * n * n + 2 * linear_half * n * den + constant * den * den
            if distance < 0 or (distance == 0 and (not strict or vertical * den + vz * n < 0)):
                return True
    return False


def point(x, y):
    return x, x, y, y


def corners(rect):
    x0, x1, y0, y1 = rect
    return tuple(point(x, y) for x in (x0, x1) for y in (y0, y1))


def reachable_tick(sweeps, rects, radius):
    """The largest positive reachable tick, or zero when none are reached."""
    low, high = 0, TICKS + 1
    while high - low > 1:
        middle = (low + high) // 2
        if any(all(contact(sweep, rect, middle * TICK, radius) for rect in rects)
               for sweep in sweeps):
            low = middle
        else:
            high = middle
    return low


def level_volume(records, prefix, radius):
    """Directed Darboux integration over a level capsule clipped by the blank.

    At E7–9 the plunge ends at the shared depth of both adjacent X feeds.
    Integrate the central extruded strip in one dimension and the clipped
    spherical ends in two. Every tile uses exact squared distance extrema and
    directed square roots, including the jump at the closed circular rim.
    """
    a, y, z = map(lattice, records[6].last)
    b = lattice(records[prefix - 1].last[0])
    for record in records[7:prefix]:
        assert tuple(map(lattice, record.first[1:])) == (y, z)
        assert tuple(map(lattice, record.last[1:])) == (y, z)
    assert 0 <= a <= b <= SPAN and 0 <= y <= SPAN
    center_depth = -z - radius
    upper_y = min(SPAN, y + radius)
    lower_y = max(0, y - radius)

    def heights(near2, far2):
        r2 = radius * radius
        if near2 > r2:
            return 0, 0
        upper = isqrt(r2 - near2) + 1
        lower = max(0, center_depth + isqrt(r2 - far2)) if far2 <= r2 else 0
        return lower, min(HEIGHT, center_depth + upper)

    def intervals(low, high, count):
        edges = [low + (high - low) * i // count for i in range(count + 1)]
        return zip(edges, edges[1:])

    def distance2(low, high, center):
        near = max(low - center, center - high, 0)
        far = max(abs(low - center), abs(high - center))
        return near * near, far * far

    total_low = total_high = 0
    for lo, hi in intervals(lower_y, upper_y, 2048):
        y_near, y_far = distance2(lo, hi, y)
        under, over = heights(y_near, y_far)
        area = (b - a) * (hi - lo)
        total_low += area * under
        total_high += area * over
    for lo, hi, end in ((max(0, a - radius), a, a), (b, min(SPAN, b + radius), b)):
        for x0, x1 in intervals(lo, hi, 128):
            x_near, x_far = distance2(x0, x1, end)
            for y0, y1 in intervals(lower_y, upper_y, 256):
                y_near, y_far = distance2(y0, y1, y)
                under, over = heights(x_near + y_near, x_far + y_far)
                area = (x1 - x0) * (y1 - y0)
                total_low += area * under
                total_high += area * over
    return Fraction(total_low, SCALE**3), Fraction(total_high, SCALE**3)


def point_witnesses(records, sweeps, radius):
    plunge = sweeps[7]
    x, y, _ = (lattice(value) for value in records[6].last)
    center = point(x, y)
    rim = point(x + radius, y)
    inside = point(x + radius - 1, y)
    outside = point(x + radius + 1, y)
    side = point(0, y)
    assert contact(plunge, center, lattice(17.368), radius)
    assert not contact(plunge, center, lattice(17.368) + 1, radius)
    rim_depth = lattice(17.368) - radius
    assert contact(plunge, rim, rim_depth, radius)
    assert not contact(plunge, rim, rim_depth, radius, strict=True)
    assert contact(plunge, rim, rim_depth - 1, radius, strict=True)
    assert contact(plunge, inside, rim_depth, radius, strict=True)
    assert not contact(plunge, outside, rim_depth - 1, radius)
    assert contact(plunge, side, lattice(17.36), radius)
    assert not contact(plunge, center, HEIGHT, radius)
    # A direct model arithmetic check at the full-height cap needs no fabricated path.
    assert not contact(plunge, center, HEIGHT, radius, strict=True)

    rising = sweeps[18]
    assert rising.step[0] > 0 and rising.step[2] > 0
    x, y, _ = rising.start
    interior = point(x + rising.step[0] // 2, y + SCALE // 4)
    best = reachable_tick((rising,), (interior,), radius)
    assert best > 0
    assert not contact(rising, interior, (best + 1) * TICK, radius)
    for t in (0, 1):
        pose = tuple(a + t * b for a, b in zip(rising.start, rising.step))
        static = Sweep(pose, (0, 0, 0), rising.box)
        assert not contact(static, interior, best * TICK, radius), "Both endpoints miss the interior depth"
    return ((7, center), (7, rim), (7, inside), (7, outside), (7, side), (18, interior))


def check_trajectory(study, source, expected, blocks):
    review = study.working.review
    assert study.original is study.working and study.mode == "project"
    assert study.current(PROGRAM, PROGRAM, 50, "project")
    assert review.revision == 50 and review.sha256 == PROGRAM
    assert review.blocker is None and review.last_line == EVENTS
    assert review.profile == blocks.EXAMPLE and review.limits == blocks.Limits()
    assert review.initial == blocks.EXAMPLE_START
    assert (review.initial.position_mm, review.initial.opening, review.initial.units) == (None, None, None)
    assert (review.state.position_mm, review.state.ended, review.state.tool) == ((0., 0., 20.), True, 1)
    assert len(review.rows) == len(review.events) == len(expected) == EVENTS
    offset = 0
    position = None
    for line, (row, event, wanted, raw) in enumerate(
            zip(review.rows, review.events, expected, source.splitlines(keepends=True), strict=True), 1):
        assert (row.line, row.first_event, row.event_count) == (line, line - 1, 1)
        assert (row.start, row.stop) == (offset, offset + len(raw.rstrip(b"\r\n")))
        assert (event.line, event.occurrence, event.leg, event.kind) == (line, 1, 1, wanted.kind)
        assert event.arc is None
        offset += len(raw)

        def binary(point):
            return tuple(map(float, point)) if point is not None else None

        # Metric (scale 1) makes the directly rounded decimal the exact binary value.
        assert event.start_mm == binary(wanted.first), (line, event.start_mm, wanted.first)
        assert event.end_mm == binary(wanted.last), (line, event.end_mm, wanted.last)
        assert event.feed_mm_min == (float(wanted.feed) if wanted.kind == "feed" else None)
        if wanted.last is not None:
            position = wanted.last
        assert row.state.position_mm == binary(position)
        assert row.state.opening == ((None, None, 20.) if line == 4 else None)
        assert row.state.feed_mm_min == wanted.feed
        assert row.state.units == ("G21" if line >= 2 else None)
        assert row.state.motion == (None if line < 4 else "G1" if line in FEEDS else "G0")
        assert row.state.spindle == (("M3", 15000.) if line >= 5 else None)
        assert (row.state.distance, row.state.plane, row.state.retract) == ("G90", "G17", None)
        assert (row.state.tool, row.state.ended) == (wanted.tool, line == EVENTS)
    assert offset == len(source) and review.rows[-1].state == review.state
    return review


def directed(interval, exact_lower, exact_upper):
    lower, upper = interval
    assert type(lower) is type(upper) is float and lower <= upper
    assert Fraction(lower) <= exact_lower < Fraction(nextafter(lower, float("inf")))
    assert Fraction(nextafter(upper, -float("inf"))) < exact_upper <= Fraction(upper)


@dataclass(frozen=True)
class Grid:
    pitch: Fraction
    size: int

    @property
    def count(self):
        return self.size**2

    @property
    def unit(self):
        return Fraction(VOLUME, self.count * TICKS)

    def extent(self, key):
        row, column = divmod(key, self.size)
        x, y = column * self.pitch, row * self.pitch
        return x, y, x + self.pitch, y + self.pitch

    def rect(self, key):
        x0, y0, x1, y1 = self.extent(key)
        return tuple(map(lattice, (x0, x1, y0, y1)))

    def key(self, x, y):
        step = lattice(self.pitch)
        assert 0 <= x <= SPAN and 0 <= y <= SPAN
        col, row = (min(self.size - 1, coord // step) for coord in (x, y))
        return row * self.size + col


def check_grid(result, study, review, bounds, pitch, radius):
    size = 160 if pitch == .5 else 320
    grid = Grid(Fraction(pitch), size)
    assert result.engine == "mill-bear-depth-range-1"
    assert result.review is review and result.event_count == EVENTS
    assert result.stock == study.removal.stock and result.metadata_sha256 == PROJECT
    assert (result.stock.lo, result.stock.hi) == ((0, 0, -20), (80, 80, 0))
    assert result.stock.volume == VOLUME and result.stock.shape == "ballnose"
    assert lattice(result.stock.radius) == radius and result.stock.length == 25.4
    assert result.stock.tool_selected is True
    assert (result.pitch, result.pitch_x, result.pitch_y) == (pitch,) * 3
    assert (result.columns, result.rows) == (size, size)
    assert result.width_ceiling_mm == 1.
    assert bounds.matches(result, review, study.material, pitch, study.removal) is True
    for key in (0, 1, size - 1, size, grid.count // 3, grid.count - 1):
        extent = result.extent(key)
        assert extent == grid.extent(key) and all(type(value) is Fraction for value in extent)
    return grid


class Oracle:
    def __init__(self, sweeps, radius):
        self.sweeps = sweeps
        self.radius = radius

    def nearby(self, line, rect):
        # Search the untouched program chronology, independently of the packed ledger.
        return tuple(sweep for event, sweep in self.sweeps.items()
                     if event <= line and sweep.near(rect, self.radius))

    def whole_cell(self, line, rect, interval):
        lo, hi = (int(Fraction(value) * SCALE) for value in interval)
        feeds = self.nearby(line, rect)
        assert not any(contact(feed, rect, hi, self.radius, strict=True) for feed in feeds), (
            line, rect, interval, "upper misses part of cell",
        )
        # The joint distance sublevel is convex in XY and t. Four corner
        # witnesses for one feed certify the whole rectangle for that feed.
        assert lo == 0 or any(all(contact(feed, p, lo, self.radius) for p in corners(rect))
                              for feed in feeds), (line, rect, interval, "lower exceeds cell")

    def point(self, line, rect, interval):
        lo, hi = (int(Fraction(value) * SCALE) for value in interval)
        feeds = self.nearby(line, rect)
        assert lo == 0 or any(contact(feed, rect, lo, self.radius) for feed in feeds)
        assert not any(contact(feed, rect, hi, self.radius, strict=True) for feed in feeds)

    def layer_patch(self, line, rect):
        """Integrate independently bounded layers on a selected stock patch."""
        x0, x1, y0, y1 = rect
        xmid, ymid = (x0 + x1) // 2, (y0 + y1) // 2
        feeds = tuple(sorted(self.nearby(line, rect),
                             key=lambda sweep: min(sweep.start[2], sweep.start[2] + sweep.step[2])))
        lower = upper = 0
        for xa, xb in ((x0, xmid), (xmid, x1)):
            for ya, yb in ((y0, ymid), (ymid, y1)):
                sub = xa, xb, ya, yb
                near = tuple(feed for feed in feeds if feed.near(sub, self.radius))
                low = reachable_tick(near, corners(sub), self.radius)
                high = reachable_tick(near, (sub,), self.radius)
                if high < TICKS and any(contact(feed, sub, high * TICK, self.radius, strict=True)
                                        for feed in near):
                    high += 1
                area = (xb - xa) * (yb - ya)
                lower += low * TICK * area
                upper += high * TICK * area
        return Fraction(lower, SCALE**3), Fraction(upper, SCALE**3)


def check_center_sweep(removal, grid, oracle):
    # Exercise the X-feed fast path against independent exact time-domain
    # contact at real cell centers. Include both directions and Z slopes,
    # the plunge, turns and feeds which leave the center samples unchanged.
    samples = removal.cursor()
    step = lattice(grid.pitch)
    cases = {7, 8, 9, 18, 561, 820, 7582, 15158, *range(10, 15158, 419)}
    directions = set()
    checks = 0
    for line in sorted(cases):
        samples.seek(line - 1)
        feed = oracle.sweeps[line]
        x, y, _ = feed.start
        dx, dy, dz = feed.step
        if dx and not dy:
            directions.add((dx > 0, dz > 0))
        for numerator in (0, 1, 2):
            a = min(SPAN, max(0, x + dx * numerator // 2))
            b = min(SPAN, max(0, y + dy * numerator // 2))
            key = grid.key(a, b)
            row, col = divmod(key, grid.size)
            spot = point(col * step + step // 2, row * step + step // 2)
            depth = -samples.heights[key]
            assert 0 <= depth <= 20
            oracle.point(line, spot, (max(0., depth - 1e-8), depth + 1e-8))
            checks += 1
    assert len(directions) == 4
    samples.seek(-1)
    assert samples.volume == 0. and not any(samples.heights)
    print(f"Bear {float(grid.pitch):g} mm: {checks} independent center checks", flush=True)


def check_witnesses(result, grid, oracle, points, early):
    cursor = result.cursor()
    for line, pair in early.items():
        cursor.seek(line - 1)
        lo, hi = map(Fraction, cursor.removed_mm3)
        assert 0 < lo <= pair[0] < pair[1] <= hi, (line, pair, (lo, hi))

    for line in (7, 8):
        cursor.seek(line - 1)
        reach = oracle.sweeps[line]
        step = lattice(grid.pitch)
        for row in range(grid.size):
            for col in range(grid.size):
                key = row * grid.size + col
                coarse_rect = col * step, (col + 1) * step, row * step, (row + 1) * step
                interval = cursor.depth_mm(key)
                if reach.near(coarse_rect, oracle.radius):
                    oracle.whole_cell(line, coarse_rect, interval)
                else:
                    assert interval == (0., 0.)
    for line, p in points:
        cursor.seek(line - 1)
        oracle.point(line, p, cursor.depth_mm(grid.key(p[0], p[2])))
    for line in (9, 10, 13, 18, 54, 561, 820, 7582, 15158):
        cursor.seek(line - 1)
        feed = oracle.sweeps[line]
        x, y, _ = (a + d // 2 for a, d in zip(feed.start, feed.step))
        for p in (point(x, y), point(x, min(SPAN, y + oracle.radius // 2))):
            key = grid.key(p[0], p[2])
            oracle.whole_cell(line, grid.rect(key), cursor.depth_mm(key))
            oracle.point(line, p, cursor.depth_mm(key))
    if grid.size == 320:
        for line in (561, 820):
            feed = oracle.sweeps[line]
            x, y, z = (a + b for a, b in zip(feed.start, feed.step))
            assert contact(feed, point(x, y), -z, oracle.radius)
            key = grid.key(x, y)
            cursor.seek(line - 2)
            prior = cursor.depth_mm(key)
            cursor.seek(line - 1)
            assert cursor.depth_mm(key) == prior and cursor.event_changed is False
            cursor.seek(line - 2)
            assert cursor.depth_mm(key) == prior
    cursor.seek(EVENTS - 1)
    for x in (0, SPAN):
        for y in (0, SPAN):
            oracle.point(EVENTS, point(x, y), cursor.depth_mm(grid.key(x, y)))

    # Compare real, deeper-prefix integrated patch volumes and outward readouts.
    # Coordinates select a central narrow interval, a lateral wide interval,
    # and an end-of-program patch. The subtiles split the actual plotted cells.
    for line, x, y in ((7582, 40.375, 30.375), (7582, .125, 31.625), (15158, 79.875, 79.875)):
        cursor.seek(line - 1)
        key = grid.key(lattice(x), lattice(y))
        p = point(lattice(x), lattice(y))
        interval = cursor.depth_mm(key)
        oracle.point(line, p, interval)
        oracle.whole_cell(line, grid.rect(key), interval)
        lower, upper = oracle.layer_patch(line, grid.rect(key))
        assert Fraction(interval[0]) * grid.pitch**2 <= lower <= upper <= Fraction(interval[1]) * grid.pitch**2
        if line == 7582 and grid.pitch == Fraction(1, 4):
            if x > 1:
                assert key == 121 * grid.size + 161
                assert (floor(interval[0] * 100), ceil(interval[1] * 100)) == (773, 776)
                assert ceil((Fraction(interval[1]) - Fraction(interval[0])) * 100) == 3
                assert tuple((floor, ceil)[i](value) for i, value in enumerate(cursor.removed_mm3)) == (
                    32103, 32850,
                )
                assert tuple((floor, ceil)[i](value) for i, value in enumerate(cursor.remaining_mm3)) == (
                    95150, 95897,
                )
            else:
                assert key == 126 * grid.size
                assert interval[1] - interval[0] > 16 and cursor.width_mask()[key] == 255


def candidate_counts(grid, oracle):
    edges = tuple(lattice(grid.pitch) * i for i in range(grid.size + 1))
    strips = visits = 0
    for feed in oracle.sweeps.values():
        x0, x1, y0, y1 = feed.box

        def count(lo, hi):
            first_edge = max(1, bisect_left(edges, lo - oracle.radius))
            last_edge = min(grid.size, bisect_right(edges, hi + oracle.radius))
            return max(0, last_edge - first_edge + 1)

        cols, rows = count(x0, x1), count(y0, y1)
        strips += cols if feed.step[1] else rows
        visits += cols * rows
    return strips, visits


def check_history(result, grid, oracle):
    """Independently rebuild both fields and exact sums from all packed changes."""
    assert type(result._records) is type(result._prefix) is bytes
    records = memoryview(result._records).cast("I")
    prefix = memoryview(result._prefix).cast("Q")
    assert len(records) % 5 == 0 and len(prefix) == 3 * (EVENTS + 1)
    ledger = len(records) // 5
    offsets = list(prefix[::3])
    checkpoints = {item.offset: item for item in result._checkpoints}
    positions = list(checkpoints)
    assert len(positions) == len(result._checkpoints) and positions[0] == 0 and positions[-1] == ledger
    assert all(0 < a - b <= 65_536 + 4096 for b, a in zip(positions, positions[1:]))
    assert set(positions) <= set(offsets)
    assert all(type(data) is bytes and len(data) == width * grid.count
               for item in checkpoints.values() for width, data in (
                   (4, item.lower), (4, item.upper), (1, item.width),
               ))
    usage = result.usage
    assert 0 < usage.row_strips <= 300_000
    assert usage.row_strips <= usage.candidate_visits <= 3_600_000
    assert (usage.row_strips, usage.candidate_visits) == candidate_counts(grid, oracle)
    if grid.size == 320:
        assert usage.candidate_visits > 3_500_000
    assert 0 < ledger == usage.changed_records <= 1_100_000
    assert usage.checkpoint_count == len(positions)
    size = len(result._records) + len(result._prefix) + len(positions) * 9 * grid.count
    assert size == usage.packed_bytes <= 64 << 20

    rng = Random(50)
    selected = set(PREFIXES)
    selected.update(rng.sample(range(EVENTS + 1), 20))
    for position in positions:
        line = bisect_left(offsets, position)
        selected.update(value for value in (line - 1, line, line + 1) if 0 <= value <= EVENTS)
    challenged = {7, 8, 9, 10, 13, 18, 54, 561, 820, 7582, 15158}
    lower, upper = array("I", [0]) * grid.count, array("I", [0]) * grid.count
    mask = bytearray(grid.count)
    exact = {}
    old_offset = max_changes = low_sum = high_sum = 0
    step = lattice(grid.pitch)
    visited_checkpoints = set()
    for line, offset in enumerate(offsets):
        changes = offset - old_offset
        assert 0 <= changes <= 4096 and offset <= ledger
        if line not in FEEDS or (grid.size == 320 and line in (561, 820)):
            assert changes == 0, line
        if line in (7, 8, 9, 10, 13, 18, 54, 7582, 15158):
            assert changes > 0, line
        max_changes = max(max_changes, changes)
        near = bisect_left(positions, offset)
        assert min(abs(offset - n) for n in positions[max(0, near - 1):near + 1]) <= 34_816
        keys = set()
        for record in range(old_offset, offset):
            key, old_lo, old_hi, lo, hi = records[record * 5:record * 5 + 5]
            assert 0 <= key < grid.count and key not in keys
            assert (old_lo, old_hi) == (lower[key], upper[key])
            assert old_lo <= lo <= hi <= TICKS and old_hi <= hi and (lo, hi) != (old_lo, old_hi)
            row, col = divmod(key, grid.size)
            rect = (col * step, (col + 1) * step, row * step, (row + 1) * step)
            feed = oracle.sweeps[line]
            assert feed.near(rect, oracle.radius)
            if line in challenged and record in (old_offset, (offset + old_offset) // 2, offset - 1):
                if lo > old_lo:
                    assert all(contact(feed, p, lo * TICK, oracle.radius) for p in corners(rect))
                if hi > old_hi:
                    assert contact(feed, rect, (hi - 1) * TICK, oracle.radius, strict=True)
                assert not contact(feed, rect, hi * TICK, oracle.radius, strict=True)
            keys.add(key)
            lower[key], upper[key] = lo, hi
            color, remainder = divmod((hi - lo) * 20 * 255, TICKS)
            mask[key] = min(255, color + bool(remainder))
            low_sum += lo - old_lo
            high_sum += hi - old_hi
        old_offset = offset
        assert tuple(prefix[line * 3 + 1:line * 3 + 3]) == (low_sum, high_sum)
        assert 0 <= low_sum <= high_sum <= grid.count * TICKS
        if offset in checkpoints and offset not in visited_checkpoints:
            checkpoint = checkpoints[offset]
            assert (checkpoint.lower, checkpoint.upper, checkpoint.width) == (
                lower.tobytes(), upper.tobytes(), bytes(mask),
            )
            visited_checkpoints.add(offset)
        if line in selected:
            exact[line] = (sha256(lower).digest(), sha256(upper).digest(), bytes(mask), low_sum, high_sum)
    assert max_changes == usage.max_event_writes == offsets[13] - offsets[12]
    assert 255 in mask and any(0 < b < 255 for b in mask)

    selected = sorted(selected)
    shuffled = list(selected)
    rng.shuffle(shuffled)
    cursor, other = result.cursor(), result.cursor()
    assert cursor.index == other.index == -1 and cursor.width_mask() == bytes(grid.count)
    assert cursor.event_changed is other.event_changed is False
    seek_ms = []
    order = [EVENTS, 0, EVENTS, *shuffled, *reversed(selected)]
    for active, lines in ((cursor, order), (other, reversed(order))):
        for line in lines:
            low_hash, high_hash, expected_mask, low_sum, high_sum = exact[line]
            start = perf_counter_ns()
            active.seek(line - 1)
            actual_mask = active.width_mask()
            seek_ms.append((perf_counter_ns() - start) / 1e6)
            assert active.index == line - 1 and actual_mask == expected_mask
            changed = line > 0 and offsets[line] > offsets[line - 1]
            assert active.event_changed is changed, line
            assert sha256(active._lower).digest() == low_hash and sha256(active._upper).digest() == high_hash
            directed(active.removed_mm3, grid.unit * low_sum, grid.unit * high_sum)
            directed(active.remaining_mm3, VOLUME - grid.unit * high_sum, VOLUME - grid.unit * low_sum)
            for key in (0, grid.count // 3, grid.count - 1):
                directed(active.depth_mm(key), Fraction(20 * active._lower[key], TICKS),
                         Fraction(20 * active._upper[key], TICKS))
            assert not active.seek(line - 1) and active.event_changed is changed

    # Check public volumes and directed complements at every prefix, including
    # prefixes between checkpoints and repeated records offsets.
    volumes = result.cursor()
    for line in range(EVENTS + 1):
        volumes.seek(line - 1)
        lo, hi = prefix[line * 3 + 1:line * 3 + 3]
        directed(volumes.removed_mm3, grid.unit * lo, grid.unit * hi)
        directed(volumes.remaining_mm3, VOLUME - grid.unit * hi, VOLUME - grid.unit * lo)

    old = cursor.index, cursor.removed_mm3, cursor.remaining_mm3, cursor.width_mask()
    for bad in (-2, EVENTS, True, .5, None):
        refused(lambda: cursor.seek(bad), "event")
    for bad in (-1, grid.count, True, .5, None):
        refused(lambda: cursor.depth_mm(bad), "cell")
        refused(lambda: result.extent(bad), "cell")
    assert old == (cursor.index, cursor.removed_mm3, cursor.remaining_mm3, cursor.width_mask())
    return sorted(seek_ms)[ceil(len(seek_ms) * .95) - 1]


def refused(action, reason=None, error=ValueError):
    try:
        action()
    except error as exc:
        assert reason is None or reason in str(exc).lower(), str(exc)
    else:
        raise AssertionError(f"An invalid range was accepted ({reason})")


def check_refusals(studies, bounds, study, result, source, companion, flower):
    review = study.working.review
    removal = study.removal
    solve = bounds.solve
    available, build = studies.relief_bounds_available, studies.build_relief_bounds
    changed = source[:-1] if source.endswith(b"\n") else source + b"\n"
    extended = companion + b"\n"
    flower_digest = "145b29613e6cc0d4574a2db55ff2bd07d881ada9fa6bcb2557003b81911baebe"
    assert bounds.supported(PROGRAM, companion, .5) and bounds.supported(PROGRAM, companion, .25)
    assert bounds.supported(flower_digest, flower, .125)
    assert not bounds.supported(flower_digest, companion, .25)
    assert not bounds.supported(PROGRAM, flower, .25)
    with patch.object(bounds, "_verify_path", side_effect=AssertionError("invalid pin began validation")):
        for raw, metadata in ((None, companion), (changed, companion), (source[:500], companion),
                              (source, flower), (source, None), (source, companion[:-1]),
                              (source, extended), (bytearray(source), companion),
                              (source, bytearray(companion))):
            refused(lambda: solve(raw, metadata, review=review, pitch=.5), "published")
        for pitch in (1, .125, 0, True, ".5", nextafter(.5, 1.), float("inf"), float("nan")):
            assert not bounds.supported(PROGRAM, companion, pitch)
            refused(lambda: solve(source, companion, review=review, pitch=pitch), "spacing")
        refused(lambda: build(study, changed), "published")

    revision = replace(review, revision=51)
    stale = replace(study.working, review=revision)
    edited = replace(study.working, review=replace(review, sha256=sha256(changed).hexdigest()))
    wrong_stock = replace(removal.stock, shape="conical")
    wrong_grid = replace(removal, pitch_x=nextafter(result.pitch, 1.))
    for invalid in (None, replace(study, removal=None), replace(study, original=stale),
                    replace(study, working=edited),
                    replace(study, reference=object()), replace(study, coverage=object()),
                    replace(study, material=None), replace(study, material=flower),
                    replace(study, mode="xy"), replace(study, pitch=125), replace(study, pitch=1000),
                    replace(study, key="stale"), replace(study, removal=wrong_grid),
                    replace(study, removal=replace(removal, stock=wrong_stock)),
                    replace(study, removal=replace(removal, columns=removal.columns - 1)),
                    replace(study, removal=replace(removal, offsets=removal.offsets[:-1]))):
        assert available(invalid) is False
        refused(lambda: build(invalid, source), "accepted")

    idx = 7581
    row, event = review.rows[idx], review.events[idx]
    x, y, z = event.end_mm
    variants = (
        replace(event, occurrence=2), replace(event, leg=2), replace(event, line=event.line - 1),
        replace(event, end_mm=(x, y, nextafter(z, -float("inf")))),
        replace(event, end_mm=(x, y, float("nan"))), replace(event, start_mm=None),
        replace(event, end_mm=(x, y + 1, z)), replace(event, kind="rapid"),
        replace(event, arc=object()),
    )
    forged_reviews = [
        replace(review, events=(*review.events[:idx], forged, *review.events[idx + 1:]))
        for forged in variants
    ]
    for state in (replace(row.state, tool=2), replace(row.state, spindle=("M3", 14999.)),
                  replace(row.state, feed_mm_min=5999.)):
        forged_row = replace(row, state=state)
        forged_reviews.append(replace(review, rows=(*review.rows[:idx], forged_row, *review.rows[idx + 1:])))
    forged_reviews.extend((
        replace(review, profile="other"), replace(review, revision=0), replace(review, blocker=object()),
        replace(review, initial=replace(review.initial, position_mm=(0., 0., 0.))),
        replace(review, limits=replace(review.limits, max_lines=10)),
        replace(review, rows=review.rows[:-1]), replace(review, events=review.events[:-1]),
        replace(review, state=replace(review.state, tool=2)),
        replace(review, state=replace(review.state, ended=False)),
    ))
    with patch.object(bounds, "_BearSweep", side_effect=AssertionError("invalid review began sweep")):
        for invalid in forged_reviews:
            refused(lambda: solve(source, companion, review=invalid, pitch=.5))
        bad_path = replace(study.working, review=forged_reviews[3])
        forged = replace(study, original=bad_path, working=bad_path)
        refused(lambda: build(forged, source), "review")
        bad_intermediate = (*removal.offsets[:2], 1, *removal.offsets[3:])
        bad_offsets = replace(removal, offsets=bad_intermediate)
        refused(lambda: build(replace(study, removal=bad_offsets), source), "offset")
    with patch.object(bounds, "solve", side_effect=AssertionError("availability swept")):
        assert available(study) is True

    def matches(candidate=result, record=review, metadata=companion, pitch=.5, grid=removal):
        return bounds.matches(candidate, record, metadata, pitch, grid)

    assert matches() is True
    # Keep lengths and most totals plausible. A partial or detached payload
    # cannot stand in for the solver's accepted immutable event history.
    displaced = array("Q")
    displaced.frombytes(result._prefix)
    displaced[3 * 6] = 1  # E6 is excluded and must have no writes.
    inverted = array("Q")
    inverted.frombytes(result._prefix)
    at = 3 * 7582 + 1
    inverted[at], inverted[at + 1] = inverted[at + 1], inverted[at]
    bad_key = (result.columns * result.rows).to_bytes(4, sys.byteorder)
    for detached in (
        replace(result, _prefix=displaced.tobytes()),
        replace(result, _prefix=inverted.tobytes()),
        replace(result, _records=bad_key + result._records[4:]),
        replace(result, _checkpoints=result._checkpoints[::2]),
        replace(result, usage=replace(result.usage, changed_records=0)),
        replace(result, _records=b"", _prefix=bytes(len(result._prefix)),
                _checkpoints=result._checkpoints[:1]),
    ):
        assert not matches(detached)
        refused(detached.cursor)
    for inappropriate in (
        None, replace(result, engine=bounds.ENGINE), replace(result, metadata_sha256=sha256(flower).hexdigest()),
        replace(result, review=replace(review)), replace(result, event_count=EVENTS - 1),
        replace(result, stock=wrong_stock), replace(result, rows=result.rows - 1),
        replace(result, pitch_x=wrong_grid.pitch_x), replace(result, _dx=Fraction(1, 3)),
        replace(result, _x0=Fraction(1, 2)), replace(result, _prefix=result._prefix[:-24]),
    ):
        assert matches(inappropriate) is False
    assert not matches(record=revision) and not matches(metadata=flower)
    assert not matches(pitch=.25) and not matches(pitch=.125)
    assert not matches(grid=bad_offsets) and not matches(grid=wrong_grid)
    assert not matches(replace(result, pitch_x=wrong_grid.pitch_x), grid=wrong_grid)
    assert not matches(replace(result, stock=wrong_stock), grid=replace(removal, stock=wrong_stock))

    for cap in ("_MAX_EVENTS", "_MAX_CELLS", "_MAX_ROW_STRIPS", "_MAX_BEAR_CANDIDATES",
                "_MAX_WRITES", "_MAX_EVENT_WRITES", "_MAX_PAYLOAD"):
        with patch.object(bounds, cap, 1):
            refused(lambda: solve(source, companion, review=review, pitch=.5), "budget")
    with patch.object(bounds, "_MAX_PAYLOAD", 1_020_000):
        refused(lambda: solve(source, companion, review=review, pitch=.5), "budget")

    # Direct tick arithmetic covers geometry outside the pinned plunge.
    for up in (False, True):
        for amount, wanted in ((-1, 0), (0, 0), (1, int(up)), (8, 2), (9, 2 + int(up)),
                               (4 * TICKS - 1, TICKS - 1 + int(up)), (4 * TICKS + 1, TICKS)):
            assert bounds._ball_tick(amount, 4, up) == wanted

    def raises():
        raise RuntimeError("callback refused")

    for callback in (lambda: 1, lambda: None, raises, object()):
        refused(lambda: build(study, source, cancelled=callback), "callback")


def check_cancellation(studies, bounds, study, result, source, poll_count):
    cursor, center = result.cursor(), study.removal.cursor()
    cursor.seek(7581)
    center.seek(7581)
    cell = result.columns * 60 + 80

    def state():
        return (study.key, study.working.review, study.removal, center.index, center.volume,
                center.heights[cell], cursor.index, cursor.removed_mm3, cursor.remaining_mm3,
                cursor.depth_mm(cell), cursor.width_mask())

    before = state()
    assert poll_count > 50_000
    elapsed = {}
    for stop in (1, 512, 50_000, poll_count - 1, poll_count):
        polls = 0
        requested_at = None

        def cancel():
            nonlocal polls, requested_at
            polls += 1
            if polls == stop:
                requested_at = perf_counter()
                return True
            return False

        start = perf_counter()
        refused(lambda: studies.build_relief_bounds(study, source, cancelled=cancel), "cancelled",
                bounds.ReliefBoundsCancelled)
        finish = perf_counter()
        assert polls == stop and requested_at is not None and state() == before
        elapsed[stop] = finish - start, finish - requested_at
    print("Bear cancellation by poll (total / response) " + ", ".join(
        f"{poll} at {total:.3f} s / {response * 1000:.2f} ms"
        for poll, (total, response) in elapsed.items()), flush=True)

    # Try to change a detached copy after the sweep, without touching the
    # original valid study or the already accepted range.
    detached = replace(study.working.review)
    path = replace(study.working, review=detached)
    other = replace(study, original=path, working=path)
    polls = 0

    def revise():
        nonlocal polls
        polls += 1
        if polls == poll_count - 1:
            object.__setattr__(detached, "revision", detached.revision + 1)
        return False

    refused(lambda: studies.build_relief_bounds(other, source, cancelled=revise), "changed")
    assert polls == poll_count - 1 and state() == before


def peak_rss():
    try:
        import resource
    except ImportError:
        return "unavailable"
    raw = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return f"{raw * (1 if sys.platform == 'darwin' else 1024) / (1 << 20):.1f} MiB process peak"


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("public_mill", type=Path, help="N35 input root containing camotics/examples")
    args = parser.parse_args()
    examples = args.public_mill / "camotics/examples"
    program_file, project_file = examples / "bear/bear.nc", examples / "bear/bear.camotics"
    flower_file = examples / "flower_mold/flower_mold.camotics"
    source, companion = pinned(program_file, PROGRAM), pinned(project_file, PROJECT)
    flower = pinned(flower_file, "7ee681f2c1030f6f1a926fb5427f20ebe23e8e78c8d21d4da8d9fb61012e7a27")
    try:
        expected, radius = recover(source, companion)
        sweeps = {line: exact_sweep(expected[line - 1]) for line in FEEDS}
        oracle = Oracle(sweeps, radius)
        points = point_witnesses(expected, sweeps, radius)
        early = {line: level_volume(expected, line, radius) for line in (7, 8, 9)}
        assert all(0 < lo < hi and hi - lo < 1 for lo, hi in early.values())
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from qcam_core import mill_blocks, mill_relief_bounds as bounds, mill_study as studies

        start = perf_counter()
        active = studies.build(source, source, 50, "project", material=companion, pitch=500)
        sample_time = perf_counter() - start
        review = check_trajectory(active, source, expected, mill_blocks)
        coarse_width = None
        for pitch, ceiling in ((.5, 2100), (.25, 1000)):
            if active.pitch != pitch * 1000:
                start = perf_counter()
                active = studies.refine(active, source)
                sample_time = perf_counter() - start
            assert active.working.review is review and active.original is active.working
            assert studies.relief_bounds_available(active) is True
            polls = 0

            def count_polls():
                nonlocal polls
                polls += 1
                return False

            start = perf_counter()
            result = studies.build_relief_bounds(active, source, cancelled=count_polls)
            solve_time = perf_counter() - start
            solve_rss = peak_rss()
            grid = check_grid(result, active, review, bounds, pitch, radius)
            check_center_sweep(active.removal, grid, oracle)
            check_witnesses(result, grid, oracle, points, early)
            p95 = check_history(result, grid, oracle)
            cursor = result.cursor()
            cursor.seek(EVENTS - 1)
            lo, hi = cursor.removed_mm3
            width = hi - lo
            assert 0 < lo < hi < VOLUME and 0 < width < ceiling
            if coarse_width is None:
                coarse_width = width
            else:
                assert width < coarse_width / 2
            print(f"Bear {pitch:g} mm: {grid.size} × {grid.size}, final removed {lo:.6f}–{hi:.6f} mm³, "
                  f"{result.usage.changed_records} changes, {result.usage.packed_bytes} packed bytes, "
                  f"center {sample_time:.3f} s, range {solve_time:.3f} s, {solve_rss}, seek and mask "
                  f"p95 {p95:.2f} ms, {polls} polls", flush=True)
            if pitch == .5:
                check_refusals(studies, bounds, active, result, source, companion, flower)
                check_cancellation(studies, bounds, active, result, source, polls)
        print("Bear independent early volume enclosures "
              + ", ".join(f"E{line} [{float(lo):.9f}, {float(hi):.9f}]" for line, (lo, hi) in early.items())
              + " mm³", flush=True)
    finally:
        assert (program_file.read_bytes(), project_file.read_bytes(), flower_file.read_bytes()) == (
            source, companion, flower,
        )
    assert not any(name.startswith(("PySide6", "qcam_native")) for name in sys.modules)
    print("PASS Bear relief depth ranges")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Independent pure checks for the pinned Flower mold depth ranges."""

import argparse
from array import array
from bisect import bisect_left
from collections import Counter
from dataclasses import dataclass, replace
from fractions import Fraction
from hashlib import sha256
import json
import math
from pathlib import Path
import random
import re
import sys
from unittest.mock import patch


SOURCE_HASH = "145b29613e6cc0d4574a2db55ff2bd07d881ada9fa6bcb2557003b81911baebe"
PROJECT_HASH = "7ee681f2c1030f6f1a926fb5427f20ebe23e8e78c8d21d4da8d9fb61012e7a27"
FLOWER = Path("camotics/examples/flower_mold")
TICKS = 1 << 24
WORD = re.compile(r"([A-Z])(-?[0-9]+(?:\.[0-9]+)?)")
RADIUS = Fraction(1, 2)
PI_LO = Fraction("3.14159265358979323846264338327950288419")
PI_HI = Fraction("3.14159265358979323846264338327950288420")


@dataclass(frozen=True)
class Row:
    line: int
    kind: str
    start: tuple
    end: tuple
    rate: Fraction | None


def original_rows(source):
    """Lex only the narrow syntax observed in this input, directly into rational mm."""
    rows = []
    end = (None, None, None)
    shapes = Counter()
    rate = None
    for number, line in enumerate(source.decode("ascii").splitlines(), 1):
        tokens = WORD.findall(line)
        assert "".join(letter + word for letter, word in tokens) == line
        start = end
        if line in ("G90G20M03S2000", "M30"):
            kind = "state" if number == 1 else "end"
        else:
            assert tokens[0] in (("G", "0"), ("G", "1"))
            kind = "feed" if tokens[0][1] == "1" else "rapid"
            words = dict(tokens[1:])
            assert len(words) == len(tokens) - 1 and words.keys() <= set("XYZF")
            if "F" in words:
                rate = Fraction(words["F"]) * Fraction(127, 5)
            end = tuple(
                Fraction(words[axis]) * Fraction(127, 5) if axis in words else before
                for axis, before in zip("XYZ", start)
            )
            if None in end:
                assert number == 2 and kind == "rapid" and end[:2] == (None, None)
                kind = "state"
        if kind == "feed":
            assert all(value is not None for value in start + end)
            if start[:2] == end[:2]:
                assert number == 5 and start[2] > end[2] == 0
                shapes["vertical"] += 1
            else:
                slope = (end[2] > start[2]) - (end[2] < start[2])
                shapes[slope] += 1
        rows.append(Row(number, kind, start, end, rate))

    assert Counter(row.kind for row in rows) == {"state": 2, "rapid": 6, "feed": 16553, "end": 1}
    assert all(row.start == row.end for row in rows[16559:16561])
    assert shapes == {-1: 7369, 1: 7409, 0: 1774, "vertical": 1}
    floor = min(row.end[2] for row in rows if row.kind == "feed")
    assert floor == Fraction("-9.23544")
    assert [row.line for row in rows if row.end[2] == floor] == [3495, 10227]
    assert all(row.end[2] >= 0 for row in rows[:80] if row.kind == "feed")
    return tuple(rows)


def stock_box(metadata):
    """Read the two models separately: published decimal values and accepted binary64."""
    values = json.loads(metadata, parse_float=Fraction)
    tool, = values["tools"].values()
    assert list(values["tools"]) == ["1"]
    assert values["units"] == tool["units"] == "metric"
    assert tool["shape"] == "cylindrical" and tool["diameter"] == 2 * RADIUS
    assert values["files"] == ["flower_mold.nc"] and values["workpiece"]["automatic"] is False
    bounds = values["workpiece"]["bounds"]
    decimal_box = tuple(tuple(bounds[side]) for side in ("min", "max"))
    assert decimal_box == (
        tuple(map(Fraction, ("-3.92956", "-3.92829", "-9.95121"))),
        tuple(map(Fraction, ("61.0796", "61.0529", "0"))),
    )
    return tuple(tuple(Fraction(float(value)) for value in limit) for limit in decimal_box)


@dataclass(frozen=True)
class Grid:
    low: tuple
    high: tuple
    columns: int
    rows: int

    @classmethod
    def at_pitch(cls, box, pitch):
        low, high = box
        columns, rows = (math.ceil((high[i] - low[i]) / Fraction(pitch)) for i in (0, 1))
        return cls(low, high, columns, rows)

    @property
    def volume(self):
        return math.prod(high - low for high, low in zip(self.high, self.low))

    def extent(self, column, row):
        width = (self.high[0] - self.low[0]) / self.columns
        height = (self.high[1] - self.low[1]) / self.rows
        left, bottom = self.low[:2]
        return (left + column * width, bottom + row * height,
                left + (column + 1) * width, bottom + (row + 1) * height)

    def key_for(self, xy):
        column, row = (
            min(count - 1, math.floor((value - low) * count / (high - low)))
            for value, low, high, count in zip(xy, self.low, self.high, (self.columns, self.rows))
        )
        assert 0 <= column < self.columns and 0 <= row < self.rows
        return column, row


def early_capsule_volumes(rows, box):
    """Integrate the area of each below-top horizontal slice of the early pair."""
    first, second = rows[80:82]
    a, b, c = first.start[0], first.end[0], second.end[0]
    y = first.start[1]
    h = -first.end[2]
    assert first.end == second.start
    assert first.start[2] == second.end[2] == 0 and h > 0
    assert first.end[1] == second.end[1] == y and a < b < c
    low, high = box
    assert low[0] < a - RADIUS < c + RADIUS < high[0]
    assert low[1] < y - RADIUS < y + RADIUS < high[1]
    assert -h > low[2]
    # Slice area at depth d is a rectangle of length span*(1-d/h) and two semicircles.
    return tuple(tuple(h * (RADIUS * span + pi * RADIUS**2) for pi in (PI_LO, PI_HI))
                 for span in (b - a, c - a))


@dataclass(frozen=True)
class Feed:
    a: tuple
    b: tuple
    bounds: tuple

    @classmethod
    def from_row(cls, row):
        a, b = row.start, row.end
        return cls(a, b, tuple((min(a[i], b[i]) - RADIUS, max(a[i], b[i]) + RADIUS) for i in (0, 1)))

    def near(self, xy):
        return all(low <= value <= high for value, (low, high) in zip(xy, self.bounds))

    def meets_depth(self, xy, depth, *, strict=False):
        """Clip by depth first, then measure the Euclidean distance to that subsegment."""
        a, b = self.a, self.b
        za, zb = -a[2], -b[2]
        peak = max(za, zb)
        if peak < depth or (strict and peak == depth):
            return False
        left, right = Fraction(0), Fraction(1)
        if za < depth:
            left = (depth - za) / (zb - za)
        elif zb < depth:
            right = (za - depth) / (za - zb)
        dx, dy = b[0] - a[0], b[1] - a[1]
        x, y = xy[0] - a[0], xy[1] - a[1]
        length_squared = dx * dx + dy * dy
        t = (x * dx + y * dy) / length_squared if length_squared else (left + right) / 2
        t = max(left, min(right, t))
        distance_squared = (x - t * dx)**2 + (y - t * dy)**2
        if distance_squared == RADIUS**2:
            return not strict or (1 - t) * za + t * zb > depth
        return distance_squared < RADIUS**2


class PointOracle:
    """Exact disk reach in an independently partitioned index, with no root rounding."""

    def __init__(self, feeds):
        self.feeds = feeds
        self.tiles = {}
        for line, feed in feeds.items():
            (x0, x1), (y0, y1) = feed.bounds
            for y in range(math.floor(y0 / 2), math.floor(y1 / 2) + 1):
                for x in range(math.floor(x0 / 2), math.floor(x1 / 2) + 1):
                    self.tiles.setdefault((x, y), []).append((line, feed))

    def reaches(self, line, xy, depth, *, strict=False):
        tile = tuple(math.floor(value / 2) for value in xy)
        for event, feed in reversed(self.tiles.get(tile, ())):
            if event <= line and feed.near(xy) and feed.meets_depth(xy, depth, strict=strict):
                return True
        return False

    def check_point(self, line, xy, interval):
        lo, hi = map(Fraction, interval)
        assert 0 <= lo <= hi
        assert lo == 0 or self.reaches(line, xy, lo), (line, xy, interval, "lower")
        assert not self.reaches(line, xy, hi, strict=True), (line, xy, interval, "upper")


def check_trajectory(review, rows, source, profile):
    assert review.profile == profile and review.sha256 == SOURCE_HASH
    assert review.initial.position_mm is None and review.initial.opening is None
    assert review.initial.units is None and review.initial.plane == "G17" and review.initial.distance == "G90"
    assert review.blocker is None and review.state.ended and review.state.tool is None
    assert review.last_line == len(review.events) == len(review.rows) == len(rows) == 16562

    def compare(actual, expected):
        if None in expected:
            assert actual is None
        else:
            assert len(actual) == len(expected)
            for value, decimal in zip(actual, expected):
                # Binary parsing and multiplying by 25.4 can each round once.
                tolerance = 2 * Fraction(math.ulp(float(decimal))) if decimal else 0
                assert abs(Fraction(value) - decimal) <= tolerance, (value, decimal)

    cursor = 0
    feeds = {}
    for expected, event, accepted, raw in zip(rows, review.events, review.rows, source.splitlines(keepends=True), strict=True):
        line = expected.line
        assert (event.line, event.occurrence, event.leg, event.kind) == (line, 1, 1, expected.kind)
        assert (accepted.line, accepted.first_event, accepted.event_count) == (line, line - 1, 1)
        assert (accepted.start, accepted.stop) == (cursor, cursor + len(raw.rstrip(b"\r\n")))
        cursor += len(raw)
        assert accepted.state.units == "G20" and accepted.state.distance == "G90"
        assert accepted.state.tool is None and accepted.state.plane == "G17"
        assert accepted.state.ended == (line == len(rows))
        compare(accepted.state.position_mm, expected.end)
        assert event.arc is None
        if event.kind in ("rapid", "feed"):
            compare(event.start_mm, expected.start)
            compare(event.end_mm, expected.end)
        else:
            assert event.start_mm is None and event.end_mm is None
        if event.kind == "feed":
            compare((event.feed_mm_min,), (expected.rate,))
            # Admit the path's binary values as exact for geometry only after comparing
            # every original coordinate and inherited axis independently.
            exact = replace(expected, start=tuple(map(Fraction, event.start_mm)),
                            end=tuple(map(Fraction, event.end_mm)))
            feeds[line] = Feed.from_row(exact)
        else:
            assert event.feed_mm_min is None
    return feeds


def check_directed(interval, lo, hi):
    lower, upper = interval
    assert type(lower) is type(upper) is float and math.isfinite(lower) and math.isfinite(upper)
    assert lower <= upper
    assert Fraction(lower) <= lo < Fraction(math.nextafter(lower, math.inf)), (interval, lo, "lower")
    assert Fraction(math.nextafter(upper, -math.inf)) < hi <= Fraction(upper), (interval, hi, "upper")


def check_early_geometry(cursor, grid, oracle, rows):
    binary_rows = tuple(replace(rows[line - 1], start=oracle.feeds[line].a, end=oracle.feeds[line].b)
                        for line in (81, 82))
    # The closed-form integrals differ slightly between printed decimals and the
    # accepted binary endpoints. Bound both, independently of the reported interval.
    stock = grid.low, grid.high
    paired_rows = rows[:80] + binary_rows
    exact_pair = early_capsule_volumes(paired_rows, stock)
    decimal_pair = early_capsule_volumes(rows, stock)
    for line, exact, decimal, summary in zip((81, 82), exact_pair, decimal_pair, (0.0522080972102, 0.2169948644102)):
        assert abs(float(exact[0]) - summary) < 1e-12
        assert abs(exact[0] - decimal[0]) < Fraction(1, 10**14)
        cursor.seek(line - 1)
        lo, hi = map(Fraction, cursor.removed_mm3)
        assert 0 < hi and lo <= min(exact[0], decimal[0]) < max(exact[1], decimal[1]) <= hi

    early = oracle.feeds[81]
    a, b = early.a, early.b
    x = (a[0] + 3 * b[0]) / 4
    tangent = b[1] + RADIUS
    column, row = grid.key_for((x, tangent))
    x0, y0, x1, y1 = grid.extent(column, row)
    assert (a[0] + b[0]) / 2 < x0 < x1 < b[0]
    assert b[1] - RADIUS < y0 < tangent < y1
    # At half the final depth the capsule covers exactly this portion of the
    # cell. The rest stays untouched even at depth zero (no earlier deep feed).
    area = (x1 - x0) * (tangent - y0)
    cell_area = (x1 - x0) * (y1 - y0)
    floor = -b[2]
    assert 0 < area < cell_area
    cursor.seek(80)
    lo, hi = cursor.depth_mm(row * grid.columns + column)
    assert lo == 0 and Fraction(hi) * cell_area >= floor / 2 * area
    epsilon = min(tangent - y0, y1 - tangent) / (1 << 32)
    for delta in (-epsilon, Fraction(0), epsilon):
        xy = x, tangent + delta
        assert oracle.reaches(81, xy, floor / 2) == (delta <= 0)
        assert not oracle.reaches(80, xy, Fraction(0), strict=True)
        oracle.check_point(81, xy, (lo, hi))


def check_witnesses(cursor, grid, oracle, pitch):
    def point(line, xy):
        column, row = grid.key_for(xy)
        cursor.seek(line - 1)
        interval = cursor.depth_mm(row * grid.columns + column)
        oracle.check_point(line, xy, interval)
        return interval

    plunge = oracle.feeds[5]
    assert plunge.meets_depth(plunge.a[:2], 0) and not plunge.meets_depth(plunge.a[:2], 0, strict=True)
    assert point(5, plunge.a[:2]) == (0.0, 0.0)
    falling, rising = (oracle.feeds[line] for line in (3495, 3496))
    assert rising.a == falling.b and falling.a[2] > falling.b[2] < rising.b[2]
    for line, feed, endpoint, direction in ((3495, falling, falling.b, -1), (3496, rising, rising.a, 1)):
        # A 0.4 mm cross-track offset leaves exactly 0.3 mm along track
        # inside the disk. At this offset an earlier raster pass cannot mask
        # either witness, as independently checked below.
        x = endpoint[0] + direction * (Fraction(3, 10) + Fraction(1, 4))
        y = endpoint[1] + Fraction(2, 5)
        assert feed.a[1] == feed.b[1] == endpoint[1]
        depth = -endpoint[2] - abs(feed.b[2] - feed.a[2]) * Fraction(1, 4) / abs(feed.b[0] - feed.a[0])
        assert feed.meets_depth((x, y), depth) and not feed.meets_depth((x, y), depth, strict=True)
        assert not oracle.reaches(line - 1, (x, y), depth)
        assert oracle.reaches(line, (x, y), depth)
        point(line - 1, (x, y))
        point(line, (x, y))

    for x in (grid.low[0], grid.high[0]):
        for y in (grid.low[1], grid.high[1]):
            assert point(16562, (x, y)) == (0.0, 0.0)

    reference = ((1000, 83, 54, 0, 11360959), (16562, 144, 33, 2457761, 10702364),
                 (5000, 165, 81, 15570465, 15570466), (16562, 165, 81, 15570465, 15570466))
    quarter = Grid.at_pitch((grid.low, grid.high), .25)
    offsets = ((0, 0), (0, 1), (1, 0), (1, 1), (Fraction(1, 2), Fraction(1, 2)),
               (Fraction(2, 13), Fraction(7, 11)), (Fraction(9, 10), Fraction(1, 17)))
    for line, column, row, low_tick, high_tick in reference:
        cursor.seek(line - 1)
        if pitch == .25:
            unit = (grid.high[2] - grid.low[2]) / TICKS
            check_directed(cursor.depth_mm(row * grid.columns + column), unit * low_tick, unit * high_tick)
        x0, y0, x1, y1 = quarter.extent(column, row)
        for u, v in offsets:
            xy = x0 + (x1 - x0) * u, y0 + (y1 - y0) * v
            if pitch == .25:
                # Closed corners must satisfy this specific cell, including a
                # corner shared with the neighboring cell in point lookup.
                interval = cursor.depth_mm(row * grid.columns + column)
                oracle.check_point(line, xy, interval)
            else:
                point(line, xy)

    # Sample exact rational offsets within the cells reached by chosen original feeds.
    rng = random.Random(49)
    for line in rng.sample(list(oracle.feeds), 36):
        column, row = grid.key_for(oracle.feeds[line].b[:2])
        x0, y0, x1, y1 = grid.extent(column, row)
        u, v = (Fraction(rng.randrange(1, 16), 16) for _ in range(2))
        point(line, (x0 + (x1 - x0) * u, y0 + (y1 - y0) * v))


def check_history(result, center, grid, rows):
    """Independently reconstruct the replay and checkpoints from packed event records."""
    size = grid.columns * grid.rows
    assert isinstance(result._prefix, bytes) and isinstance(result._records, bytes)
    prefix = memoryview(result._prefix).cast("Q")
    records = memoryview(result._records).cast("I")
    checkpoints = result._checkpoints
    assert len(prefix) == 3 * (len(rows) + 1) and len(records) % 5 == 0
    result_bytes = len(result._prefix) + len(result._records)
    offsets = tuple(c.offset for c in checkpoints)
    assert offsets[0] == 0 and offsets[-1] == len(records) // 5
    assert all(0 < b - a <= 65_536 + 4_096 for a, b in zip(offsets, offsets[1:]))
    assert set(offsets) <= set(prefix[::3])
    assert all(isinstance(data, bytes) for c in checkpoints for data in (c.lower, c.upper, c.width))
    result_bytes += sum(len(c.lower) + len(c.upper) + len(c.width) for c in checkpoints)
    usage = result.usage
    assert 0 < usage.row_strips <= 300_000
    assert usage.row_strips <= usage.candidate_visits <= 3_500_000
    assert 0 < usage.changed_records <= 1_100_000
    assert usage.changed_records * 5 == len(records)
    assert usage.checkpoint_count == len(checkpoints) and result_bytes == usage.packed_bytes <= 64 << 20

    # Exact expected intervals are obtained from an independent forward replay,
    # without reading the cursor state or trusting cached tick sums.
    lower, upper = array("I", [0]) * size, array("I", [0]) * size
    width = bytearray(size)
    unit = grid.volume / (size * TICKS)
    full_ticks = size * TICKS
    cursor = result.cursor()
    assert cursor.index == -1 and cursor.width_mask() == bytes(size)
    checkpoint_indices = tuple(bisect_left(prefix[::3], offset) - 1 for offset in offsets)
    expected_masks = {}
    rng = random.Random(49)
    selected = {-1, 0, 4, 79, 80, 81, 999, 3493, 3494, 3495, 4999, 7999,
                11999, 16556, len(rows) - 1}
    selected.update(rng.sample(range(len(rows)), 16))
    for index in checkpoint_indices:
        selected.update(candidate for candidate in (index - 1, index, index + 1) if -1 <= candidate < len(rows))

    old_offset = biggest = low_sum = high_sum = 0
    for index in range(-1, len(rows)):
        offset, claimed_lower, claimed_upper = prefix[3 * (index + 1):3 * (index + 2)]
        assert old_offset <= offset <= len(records) // 5
        if index < 80 or index >= 16557:
            assert old_offset == offset, index + 1
        elif rows[index].kind != "feed" or min(rows[index].start[2], rows[index].end[2]) >= 0:
            assert old_offset == offset, index + 1
        biggest = max(biggest, offset - old_offset)
        assert offset - old_offset <= 4096
        near = bisect_left(offsets, offset)
        nearest_distance = min(abs(offset - position) for position in offsets[max(0, near - 1):near + 1])
        assert nearest_distance <= 35_000
        keys = set()
        for start in range(5 * old_offset, 5 * offset, 5):
            key, old_lo, old_hi, lo, hi = records[start:start + 5]
            assert 0 <= key < size and key not in keys
            assert old_lo == lower[key] and old_hi == upper[key]
            assert old_lo <= lo <= hi <= TICKS and old_hi <= hi and (old_lo, old_hi) != (lo, hi)
            keys.add(key)
            lower[key], upper[key] = lo, hi
            width[key] = math.ceil(255 * (hi - lo) / TICKS)
            low_sum += lo - old_lo
            high_sum += hi - old_hi
        old_offset = offset
        assert (low_sum, high_sum) == (claimed_lower, claimed_upper)
        assert 0 <= low_sum <= high_sum <= full_ticks
        redraw = cursor.seek(index)
        assert type(redraw) is bool and cursor.index == index
        if not keys:
            assert not redraw
        check_directed(cursor.removed_mm3, unit * low_sum, unit * high_sum)
        check_directed(cursor.remaining_mm3, unit * (full_ticks - high_sum), unit * (full_ticks - low_sum))
        assert cursor.removed_mm3[0] <= center.volumes[index + 1] <= cursor.removed_mm3[1]

        if index in checkpoint_indices:
            checkpoint = checkpoints[checkpoint_indices.index(index)]
            assert checkpoint.lower == lower.tobytes() and checkpoint.upper == upper.tobytes()
            assert checkpoint.width == width
        if index in selected:
            mask = cursor.width_mask()
            assert isinstance(mask, bytes) and mask == width
            expected_masks[index] = (mask, sha256(lower).digest(), sha256(upper).digest(),
                                     cursor.removed_mm3, cursor.remaining_mm3)
            depth_unit = (grid.high[2] - grid.low[2]) / TICKS
            marks = rng.sample(range(size), 8) + list(keys)[:4]
            for key in marks:
                check_directed(cursor.depth_mm(key), depth_unit * lower[key], depth_unit * upper[key])

    assert biggest == usage.max_event_writes and biggest > 0
    assert any(byte for byte in expected_masks[len(rows) - 1][0])
    shuffled = sorted(expected_masks)
    rng.shuffle(shuffled)
    seek_order = [len(rows) - 1, -1, len(rows) - 1, *shuffled, *sorted(shuffled, reverse=True)]
    first, second = result.cursor(), result.cursor()
    first_mask = first.width_mask()
    for index, other_index in zip(seek_order, reversed(seek_order)):
        first_redraw = first.seek(index)
        second.seek(other_index)
        for active, target in ((first, index), (second, other_index)):
            mask, expected_low, expected_high, removed, remaining = expected_masks[target]
            assert active.width_mask() == mask
            assert sha256(active._lower).digest() == expected_low
            assert sha256(active._upper).digest() == expected_high
            assert active.removed_mm3 == removed and active.remaining_mm3 == remaining
            assert not active.seek(target)
        if first_mask != first.width_mask():
            assert first_redraw, index
        first_mask = first.width_mask()

    mark = first.index, first.removed_mm3, first.remaining_mm3, first.width_mask()
    for bad in (-2, len(rows), True, .5, None):
        refuse(lambda: first.seek(bad), "event")
    for bad in (-1, size, True, .5, None):
        refuse(lambda: first.depth_mm(bad), "cell")
        refuse(lambda: result.extent(bad), "cell")
    assert mark == (first.index, first.removed_mm3, first.remaining_mm3, first.width_mask())


def refuse(action, reason):
    try:
        action()
    except ValueError as exc:
        assert reason in str(exc).lower(), str(exc)
    else:
        raise AssertionError(f"Accepted a range request that must fail with {reason!r}")


def check_refusals(study_api, bounds, study, source, metadata):
    review = study.working.review
    solve = bounds.solve
    available = study_api.relief_bounds_available
    build = study_api.build_relief_bounds
    changed = source[:-1] + (b" " if source.endswith(b"\n") else b"\n")
    additional_project = metadata + b"\n"
    for args in ((changed, metadata), (source, additional_project), (source, None),
                 (bytearray(source), metadata), (source, bytearray(metadata))):
        refuse(lambda: solve(*args, review=review, pitch=.25), "published")
    for pitch in (1, -1, .25000000000000006, True, float("inf"), float("nan")):
        refuse(lambda: solve(source, metadata, review=review, pitch=pitch), "spacing")
    refuse(lambda: build(study, changed), "published")

    center = study.removal
    other_path = replace(study.working, review=replace(review, revision=review.revision + 1))
    for invalid in (None, replace(study, working=other_path), replace(study, removal=None),
                    replace(study, mode="xy"), replace(study, material=None),
                    replace(study, material=additional_project), replace(study, key="stale"),
                    replace(study, pitch=500), replace(study, pitch=1000),
                    replace(study, removal=replace(center, columns=center.columns - 1)),
                    replace(study, removal=replace(center, offsets=center.offsets[:-1])),
                    replace(study, removal=replace(center, feed_extents=center.feed_extents[:-1]))):
        assert available(invalid) is False
        refuse(lambda: build(invalid, source), "accepted")

    middle = 3494
    event = review.events[middle]
    x, y, z = event.end_mm
    forged = replace(event, end_mm=(x, y, math.nextafter(z, -math.inf)))
    altered_event = replace(review, events=review.events[:middle] + (forged,) + review.events[middle + 1:])
    row = review.rows[middle]
    forged_row = replace(row, state=replace(row.state, spindle=("M03", 1234.0)))
    altered_row = replace(review, rows=review.rows[:middle] + (forged_row,) + review.rows[middle + 1:])
    for corrupt in (altered_event, altered_row):
        refuse(lambda: solve(source, metadata, review=corrupt, pitch=.25), "review")
        path = replace(study.working, review=corrupt)
        wrapped = replace(study, original=path, working=path)
        refuse(lambda: build(wrapped, source), "review")
    for corrupt in (replace(review, events=review.events[:-1]), replace(review, rows=review.rows[:-1]),
                    replace(review, state=replace(review.state, ended=False)),
                    replace(review, initial=replace(review.initial, position_mm=(0., 0., 0.))),
                    replace(review, profile="other")):
        refuse(lambda: solve(source, metadata, review=corrupt, pitch=.25), "review")

    # Lower each true budget to force the production rejection route on the pin.
    for limit, threshold in (("_MAX_EVENTS", 10), ("_MAX_CELLS", 1), ("_MAX_ROW_STRIPS", 1),
                             ("_MAX_CANDIDATES", 1), ("_MAX_WRITES", 1), ("_MAX_EVENT_WRITES", 1),
                             ("_MAX_PAYLOAD", 1), ("_MAX_PAYLOAD", 1_020_000)):
        with patch.object(bounds, limit, threshold):
            refuse(lambda: solve(source, metadata, review=review, pitch=.25), "budget")

    # The pinned path stays above the floor. These direct arithmetic cases cover
    # clamping and degeneracy without creating a substitute source program.
    for up in (False, True):
        for depth, height, want in ((-1, 3, 0), (0, 3, 0), (3, 3, TICKS), (4, 3, TICKS),
                                    (1, TICKS, 1), (1, TICKS + 1, int(up))):
            assert bounds._tick(depth, height, up) == want

    with patch.object(bounds, "solve", side_effect=AssertionError("availability ran the solver")):
        assert available(study) is True
        refuse(lambda: build(study, source, cancelled=lambda: True), "cancelled")
    for callback in (lambda: 1, lambda: None, object()):
        refuse(lambda: build(study, source, cancelled=callback), "callback")


def check_cancellation(study_api, study, source, result, end_poll):
    center = study.removal.cursor()
    cursor = result.cursor()
    center.seek(4999)
    cursor.seek(4999)
    before = study.key, center.volume, cursor.removed_mm3, cursor.width_mask()
    assert end_poll > 20000
    for stop in (2, 100, 20000, end_poll):
        polls = 0

        def cancel():
            nonlocal polls
            polls += 1
            return polls == stop

        refuse(lambda: study_api.build_relief_bounds(study, source, cancelled=cancel), "cancelled")
        assert polls == stop
        assert before == (study.key, center.volume, cursor.removed_mm3, cursor.width_mask())


def check_grid(result, center, box, pitch):
    grid = Grid.at_pitch(box, pitch)
    size = grid.columns * grid.rows
    assert result.columns == center.columns == grid.columns and result.rows == center.rows == grid.rows
    assert result.engine and result.pitch == pitch and result.metadata_sha256 == PROJECT_HASH
    assert (result.columns, result.rows) == {.5: (131, 130), .25: (261, 260), .125: (521, 520)}[pitch]
    assert result.pitch_x == float((grid.high[0] - grid.low[0]) / grid.columns)
    assert result.pitch_y == float((grid.high[1] - grid.low[1]) / grid.rows)
    for key in (0, 1, grid.columns - 1, grid.columns, size // 3, size - 1):
        row, column = divmod(key, grid.columns)
        expected = grid.extent(column, row)
        actual = result.extent(key)
        assert all(type(value) is Fraction for value in actual) and actual == expected
    return grid


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("public_mill", type=Path, help="N35 input root containing camotics/examples")
    args = parser.parse_args()
    folder = args.public_mill / FLOWER
    paths = folder / "flower_mold.nc", folder / "flower_mold.camotics"
    source, metadata = (path.read_bytes() for path in paths)
    assert sha256(source).hexdigest() == SOURCE_HASH and sha256(metadata).hexdigest() == PROJECT_HASH
    try:
        rows, box = original_rows(source), stock_box(metadata)
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from qcam_core import mill_blocks, mill_relief_bounds, mill_study

        active = mill_study.build(source, source, 49, "project", material=metadata, pitch=500)
        review = active.working.review
        assert review.revision == 49 and active.original is active.working
        oracle = PointOracle(check_trajectory(review, rows, source, mill_blocks.EXAMPLE))
        prior_width = math.inf
        for pitch in (.5, .25, .125):
            if active.pitch != pitch * 1000:
                active = mill_study.refine(active, source)
            assert active.pitch == pitch * 1000 and active.working.review is review
            assert mill_study.relief_bounds_available(active) is True
            polls = 0

            def count_polls():
                nonlocal polls
                polls += 1
                return False

            result = mill_study.build_relief_bounds(active, source, cancelled=count_polls)
            assert result.review is review and result.event_count == len(rows)
            grid = check_grid(result, active.removal, box, pitch)
            cursor = result.cursor()
            check_early_geometry(cursor, grid, oracle, rows)
            check_witnesses(cursor, grid, oracle, pitch)
            check_history(result, active.removal, grid, rows)
            cursor.seek(result.event_count - 1)
            lo, hi = cursor.removed_mm3
            width = hi - lo
            assert 0 < width < prior_width * .6
            prior_width = width
            if pitch == .25:
                check_cancellation(mill_study, active, source, result, polls)
                check_refusals(mill_study, mill_relief_bounds, active, source, metadata)
            print(f"Flower {pitch:g} mm: {result.columns} × {result.rows}, final removed {lo:.6f}–{hi:.6f} mm³, "
                  f"{result.usage.changed_records} changes, {result.usage.packed_bytes} packed bytes", flush=True)
    finally:
        assert tuple(path.read_bytes() for path in paths) == (source, metadata)
    assert not any(name.startswith(("PySide6", "qcam_native")) for name in sys.modules)
    print("PASS Flower mold depth ranges")


if __name__ == "__main__":
    main()

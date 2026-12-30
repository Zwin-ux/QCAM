"""Check the pinned V-carve path and ideal-cone sample ledger offline, without Qt."""
import argparse
from bisect import bisect_left, bisect_right
from collections import Counter
from dataclasses import dataclass, replace
from decimal import Decimal
from hashlib import sha256
import json
from math import ceil, fsum, hypot, isclose, sqrt
from pathlib import Path
from shutil import copyfile
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
PROGRAM = Path("camotics/examples/vcarve/vcarve.ngc")
COMPANION = PROGRAM.with_suffix(".camotics")
MANIFEST = Path("proof/camotics-examples.tsv")
CAMOTICS_COMMIT = "a26af50604877e3c863091103b6667b207fa79ad"
SOURCE_SHA = "5ea6646a9d7a3b173292f66cd37d4c8f99ba11b060c8795308998bd33a61236a"
COMPANION_SHA = "741f199b1d0cc63accd92383fb326d87896db6c2ea8d2b46aedd4655eeb52156"
MANIFEST_SHA = "1bc7630d606ff96bbf188dd872121fa1c796e091c4d1565598f1caa3166f2d41"
MODE = "nominal_xyz"
PROFILE = "qcam-nominal-programmed-xyz-v1"
LOW = (-2.89442, 0.476477, -0.5)
HIGH = (13.5167, 5.56491, 0.25)
RADIUS, CONE_HEIGHT = 1., 2.
SLOPE = CONE_HEIGHT / RADIUS
HEIGHT_TOL = 2e-9
VOLUME_TOL = 2e-7
ORACLE_ROUNDOFF = 2e-12
WORD = re.compile(rb"([GXYZ])\s*([+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+))")
PINNED_GRIDS = {
    .5: (33, 11, 78, 4.539295253),
    .25: (66, 21, 349, 5.124887063),
    .125: (132, 41, 1362, 5.078502347),
}


def pin(path, digest):
    raw = path.read_bytes()
    assert sha256(raw).hexdigest() == digest, path.name
    return raw


def pinned(inputs):
    manifest = pin(inputs.parent / MANIFEST, MANIFEST_SHA)
    rows = {name: (digest, url) for digest, name, url in
            (row.split("\t") for row in manifest.decode("utf-8").splitlines())}
    raw = pin(inputs / PROGRAM, SOURCE_SHA)
    metadata = pin(inputs / COMPANION, COMPANION_SHA)
    for path, digest in ((PROGRAM, SOURCE_SHA), (COMPANION, COMPANION_SHA)):
        url = ("https://raw.githubusercontent.com/CauldronDevelopmentLLC/CAMotics/"
               f"{CAMOTICS_COMMIT}/{path.relative_to('camotics').as_posix()}")
        assert rows[path.as_posix()] == (digest, url)
    return raw, metadata


def close(actual, expected, tolerance=HEIGHT_TOL):
    assert isclose(actual, float(expected), rel_tol=0., abs_tol=tolerance), (actual, expected)


@dataclass(frozen=True)
class PhysicalRow:
    line: int
    start_byte: int
    stop_byte: int
    kind: str | None
    start: tuple | None
    end: tuple | None
    position: tuple | None
    feed: Decimal | None
    motion: str | None


def physical_rows(raw):
    """Read only the positive fixture. This grammar is specific to its pinned bytes."""
    mm_per_inch = Decimal("25.4")
    byte = 0
    position = feed = motion = None
    result = []
    for line, chunk in enumerate(raw.splitlines(keepends=True), 1):
        content = chunk.rstrip(b"\r\n")
        stripped = content.strip()
        start = end = None
        if line < 5:
            assert stripped.startswith(b"(") and stripped.endswith(b")")
            kind = None
        elif line == 5:
            units, words = stripped.split()
            assert units == b"G20" and words.startswith(b"F")
            feed = Decimal(words[1:].decode("ascii")) * mm_per_inch
            kind = "state"
        elif line == 6:
            assert stripped == b"G64 P0.001"
            kind = "state"
        elif stripped == b"M2":
            assert line == 4160
            kind = "end"
        else:
            pairs = tuple((key, Decimal(value.decode("ascii"))) for key, value in WORD.findall(stripped))
            words = dict(pairs)
            assert len(words) == len(pairs) and not WORD.sub(b"", stripped).strip()
            assert words[b"G"] in (0, 1) and len(words) > 1
            kind, motion = ("rapid", "G0") if words[b"G"] == 0 else ("feed", "G1")
            start = position
            if start is None:
                assert line == 7 and kind == "rapid" and len(words) == 4
            end = tuple(words[axis] * mm_per_inch if axis in words else start[index]
                        for index, axis in enumerate((b"X", b"Y", b"Z")))
            position = end
        result.append(PhysicalRow(line, byte, byte + len(content), kind, start, end, position,
                                  feed, motion))
        byte += len(chunk)
    assert byte == len(raw)
    assert Counter(row.kind for row in result) == {
        None: 4, "state": 2, "rapid": 119, "feed": 4034, "end": 1,
    }
    assert sum(row.kind == "feed" and row.start == row.end for row in result) == 418
    return tuple(result)


def minimum(x, y, start, end):
    """Bracket the convex height on [0, 1] using only evaluations of the surface."""
    ax, ay, az = start
    vx, vy, vz = (b - a for a, b in zip(start, end, strict=True))

    def height(t):
        return az + t * vz + SLOPE * hypot(ax + t * vx - x, ay + t * vy - y)

    if vx == vy == 0.:
        t = float(vz < 0.)
        return height(t), t
    lo, hi = 0., 1.
    ratio = (sqrt(5.) - 1.) / 2.
    left, right = hi - ratio, ratio
    left_height, right_height = height(left), height(right)
    for _ in range(62):
        if left_height <= right_height:
            hi, right, right_height = right, left, left_height
            left = hi - (hi - lo) * ratio
            left_height = height(left)
        else:
            lo, left, left_height = left, right, right_height
            right = lo + (hi - lo) * ratio
            right_height = height(right)
    return min((height(0.), 0.), (height(1.), 1.), (left_height, left), (right_height, right))


@dataclass(frozen=True)
class Grid:
    columns: int
    rows: int
    dx: float
    dy: float
    final: tuple
    frames: tuple
    volumes: tuple
    candidates: int

    def heights_at(self, index):
        heights = [HIGH[2]] * len(self.final)
        for frame in self.frames[:index + 1]:
            for key, (_, value, _) in frame.items():
                heights[key] = value
        return heights


def cone_grid(motions, metadata, pitch):
    """Calculate the pinned surface without any QCAM types or kernels."""
    description = json.loads(metadata, parse_float=Decimal)
    assert description["units"] == "metric" and description["files"] == [PROGRAM.name]
    assert description["workpiece"]["automatic"] is False
    assert tuple(map(float, description["workpiece"]["bounds"]["min"])) == LOW
    assert tuple(map(float, description["workpiece"]["bounds"]["max"])) == HIGH
    assert set(description["tools"]) == {"1"}
    tool = description["tools"]["1"]
    assert (tool["units"], tool["shape"], tool["diameter"], tool["length"]) == (
        "metric", "conical", 2 * RADIUS, CONE_HEIGHT)
    width, length = (b - a for a, b in zip(LOW[:2], HIGH[:2], strict=True))
    columns, rows = ceil(width / pitch), ceil(length / pitch)
    dx, dy = width / columns, length / rows
    xs = tuple(LOW[0] + (column + .5) * dx for column in range(columns))
    ys = tuple(LOW[1] + (row + .5) * dy for row in range(rows))
    top, floor = HIGH[2], LOW[2]
    heights = [top] * (rows * columns)
    frames, volumes = [], [0.]
    candidates = 0
    for event in motions:
        writes = {}
        if event.kind == "feed":
            start, end = (tuple(map(float, point)) for point in (event.start, event.end))
            min_z = min(start[2], end[2])
            # Points at/beyond the cone base radius are above this stock for
            # the whole move. Any unconstrained minimum below the stock top
            # is therefore inside the finite cone. The same fact bounds the
            # search rectangle without clipping the minimizer's t interval.
            reach = (top - min_z) / SLOPE + ORACLE_ROUNDOFF
            assert reach < RADIUS
            x1, x2 = sorted((start[0], end[0]))
            y1, y2 = sorted((start[1], end[1]))
            left, right = bisect_left(xs, x1 - reach), bisect_right(xs, x2 + reach)
            first, stop = bisect_left(ys, y1 - reach), bisect_right(ys, y2 + reach)
            for row in range(first, stop):
                for column in range(left, right):
                    candidates += 1
                    value, t = minimum(xs[column], ys[row], start, end)
                    key = row * columns + column
                    old, new = heights[key], max(floor, value)
                    if old - new > ORACLE_ROUNDOFF:
                        writes[key] = (old, new, t)
                        heights[key] = new
        frames.append(writes)
        delta = fsum(old - new for old, new, _ in writes.values()) * dx * dy
        volumes.append(volumes[-1] + delta)
    volume = fsum(top - z for z in heights) * dx * dy
    close(volumes[-1], volume, 1e-12)
    expected_columns, expected_rows, count, expected_volume = PINNED_GRIDS[pitch]
    assert (columns, rows, sum(z < top for z in heights)) == (expected_columns, expected_rows, count)
    close(volume, expected_volume, 1e-9)
    return Grid(columns, rows, dx, dy, tuple(heights), tuple(frames), tuple(volumes), candidates)


def event_index(line):
    # Active rows begin at L5. The data model indexes events from zero.
    return line - 5


def pinned_witnesses(coarse, fine):
    c = coarse.frames
    for line in (7, 10, 13, 2922, 4160):
        assert not c[event_index(line)], line
    assert len(c[event_index(11)]) == 1
    assert len(c[event_index(12)]) == 2
    assert len(c[event_index(2921)]) == 6
    assert len(c[event_index(2923)]) == 4
    old, new, _ = c[event_index(11)][476]
    close(old, .25)
    close(new, .226178797250)
    old, new, t = c[event_index(12)][476]
    close(old, .226178797250)
    close(new, .128427039630)
    close(t, .921703, 1e-6)
    close(c[event_index(12)][542][1], .203149334148)
    close(c[event_index(14)][476][0], .128427039630)
    close(c[event_index(14)][476][1], .063332493840)
    for line, volume in ((11, .001435234075), (12, .010147570213), (2923, 3.790354598319)):
        close(coarse.volumes[event_index(line) + 1], volume, 1e-9)
    old, new, _ = fine.frames[event_index(12)][2008]
    close(old, .163116613098)
    close(new, -.002365383407)
    assert 2008 not in fine.frames[event_index(13)]


LEGACY = {
    "explicit": ("From program", "76223dea3ea6d24f6a5411702e17782668924ca8723ec7ed9fbc60d32cfbd843"),
    "xy": ("Absolute · XY", "925e817966049840135e6f2feb4040e6478646a990ec0c3ef76891517457d8d4"),
    "xy_end": ("Absolute · XY · M30", "7d8b781814eff2f63168a5c9982d76a6b5539308b5be2f6e4f87ce9553bac2d2"),
    "tplang": ("CAMotics · tplang", "167a719705a8feaa33d969d7a4aa820210c13ba86d2caec3b01be2ede91de5fe"),
    "project": ("CAMotics · XYZ", "4cb46dd0bd72b2bd155fc383c6ad900704fc8d5ec63f34bdc66afde329e239b4"),
}
PINNED_PAIRED_DEFAULTS = {
    "97f4176de479deabe512a768c3c116272a132e0a03a8bf420553c139ea3c6a5b": "tplang",
    "237ab729c95c191687489ed9228ded17d5fb912dc85802d9233dc6970fd886ba": "project",
    "43e8321cb74ffffa96564b2e85230d779d9b02de17bbdad233f7a19df1508940": "project",
    "145b29613e6cc0d4574a2db55ff2bd07d881ada9fa6bcb2557003b81911baebe": "project",
}


def refusal(action, label, *, kind=ValueError, word=None):
    try:
        action()
    except kind as exc:
        assert str(exc) and (word is None or word in str(exc).casefold()), (label, str(exc))
        return exc
    raise AssertionError(f"Accepted {label}")


def same_point(observed, expected):
    if expected is None:
        assert observed is None
        return
    for actual, target in zip(observed, expected, strict=True):
        close(actual, target, 2e-12)


def compare_path(path, physical, revision):
    review = path.review
    assert (review.sha256, review.profile, review.revision, review.last_line) == (
        SOURCE_SHA, PROFILE, revision, len(physical))
    assert review.blocker is None and path.plot is not None
    assert len(review.events) == 4156
    index = 0
    for row, expected in zip(review.rows, physical, strict=True):
        assert (row.line, row.start, row.stop, row.first_event, row.event_count) == (
            expected.line, expected.start_byte, expected.stop_byte, index, int(expected.kind is not None))
        state = row.state
        assert (state.distance, state.plane, state.motion, state.ended, state.tool, state.spindle) == (
            "G90", "G17", expected.motion, expected.kind == "end", None, None)
        assert state.units == ("G20" if expected.feed is not None else None)
        same_point(state.position_mm, expected.position)
        if expected.feed is None:
            assert state.feed_mm_min is None
        else:
            close(state.feed_mm_min, expected.feed, 2e-12)
        if expected.kind is None:
            assert path.index_at(row.line) is None
            continue
        assert path.index_at(row.line) == index
        event = review.events[index]
        assert (event.line, event.occurrence, event.leg, event.kind, event.arc) == (
            expected.line, 1, 1, expected.kind, None)
        same_point(event.start_mm, expected.start)
        same_point(event.end_mm, expected.end)
        if expected.kind == "feed":
            close(event.feed_mm_min, Decimal("152.4"), 2e-12)
        else:
            assert event.feed_mm_min is None
        index += 1
    assert review.rows[4].state == review.rows[5].state
    assert review.events[2].start_mm is None
    assert review.state == review.rows[-1].state and review.state.ended


def compare_metrics(review, physical):
    from qcam_core.mill_metrics import measure

    def distance(row):
        return sqrt(float(sum((b - a) ** 2 for a, b in zip(row.start, row.end, strict=True))))

    feeds = fsum(distance(row) for row in physical if row.kind == "feed")
    rapids = fsum(distance(row) for row in physical if row.kind == "rapid" and row.start is not None)
    report = measure(review)
    assert report.review is review
    assert (report.end_line, report.feed_count, report.rapid_count, report.rapid_chord_count) == (
        4160, 4034, 119, 118)
    close(report.feed_distance_mm, feeds, 1e-10)
    close(report.rapid_chord_mm, rapids, 1e-10)
    close(report.feed_seconds, 60 * feeds / 152.4, 1e-10)
    assert report.selected(event_index(7), 7).basis == "unknown-start"
    assert report.selected(event_index(13), 13).distance_mm == 0.


def check_parser(raw, accepted):
    from qcam_core import mill_blocks as blocks, mill_study as study

    assert blocks.NOMINAL_XYZ == PROFILE
    assert blocks.NOMINAL_XYZ_START == blocks.State(distance="G90", plane="G17")
    assert tuple(study.MODES) == (*LEGACY, MODE) and study.ENGINE == "mill-study-1"
    label, profile, initial, note = study.MODES[MODE]
    assert (label, profile, initial) == ("Nominal XYZ endpoints", PROFILE, blocks.NOMINAL_XYZ_START)
    assert "Programmed endpoints. G64 blending unmodeled." in note
    assert study.suggested(SOURCE_SHA) == MODE
    for digest, mode in PINNED_PAIRED_DEFAULTS.items():
        assert study.suggested(digest) == mode
    for mode, (legacy_label, legacy_key) in LEGACY.items():
        previous = study.build(raw, raw, accepted.revision, mode)
        assert previous.key == legacy_key and study.MODES[mode][0] == legacy_label
        old = previous.working.review
        assert old.blocker and old.blocker.line == 6 and old.last_line == 5
        assert len(old.events) == 1 and old.events[0].kind == "state"

    def assess(data, **kwargs):
        return blocks.evaluate(data, revision=accepted.revision, profile=PROFILE,
                               initial=initial, **kwargs)

    def stopped(run, line, count):
        assert run.blocker and run.blocker.line == line, (line, run.blocker)
        assert run.last_line == line - 1 and len(run.events) == count
        assert run.state == (run.rows[-1].state if run.rows else initial)

    for limits, line in ((blocks.Limits(max_lines=5), 6),
                         (blocks.Limits(max_events=2), 7),
                         (blocks.Limits(max_events=4155), 4160)):
        prefix = assess(raw, limits=limits)
        stopped(prefix, line, max(0, line - 5))
        assert prefix.blocker.code == "limit"
        assert prefix.rows == accepted.rows[:line - 1] and prefix.events == accepted.events[:line - 5]
    assert assess(raw, limits=blocks.Limits(max_lines=4160, max_events=4156)).events == accepted.events
    metric_controls = assess(b"G21\nG17\nG90\nF8\nG64 P0.01\n")
    assert metric_controls.blocker is None
    assert metric_controls.state == blocks.State(units="G21", plane="G17", distance="G90", feed_mm_min=8.)
    assert all(event.kind == "state" and event.start_mm is None and event.end_mm is None
               for event in metric_controls.events)

    # Negative lexical controls are isolated declarations, or an original
    # prefix followed by one rejected declaration. No executable file is made.
    physical = raw.splitlines(keepends=True)
    units, blend, opening = physical[4:7]
    for control in (b"G64", b"G64 P0", b"G64 P-0.001", b"G64 P1000001",
                    b"G64 Q0.001", b"G64 P0.001 Q0.001", b"G64 P0.001 P0.002",
                    b"G64 P0.001 G90", b"G64 P0.001 F6", b"G64 P0.001e-3",
                    b"P0.001", b"G61", b"G91", b"G18", b"G81", b"G2", b"G92",
                    b"G54", b"G41", b"M6 T1", b"M3 S1", b"M30", b"O100 IF [1]"):
        rejected = assess(units + control)
        stopped(rejected, 2, 1)
        assert rejected.state == accepted.rows[4].state, control
    stopped(assess(blend), 1, 0)
    stopped(assess(units + blend + blend), 3, 2)
    stopped(assess(units + blend + opening + blend), 4, 3)
    stopped(assess(units + opening + blend), 3, 2)
    stopped(assess(units + blend.rstrip() + b" " + opening), 2, 1)
    for motion in (physical[7], physical[10]):
        stopped(assess(units + blend + motion), 3, 2)
    stopped(assess(opening), 1, 0)
    stopped(assess(raw + blend), 4161, 4156)
    with_trailer = assess(raw + b"\n(inert trailing review comment)\n")
    assert with_trailer.blocker is None and with_trailer.events == accepted.events
    early = iter([False] * 6 + [True])
    cancelled = assess(raw, cancelled=lambda: next(early))
    stopped(cancelled, 7, 2)
    assert cancelled.blocker.code == "cancelled"
    refusal(lambda: blocks.require_current(accepted, raw, revision=accepted.revision + 1,
                                           profile=PROFILE, initial=initial), "review from another revision")


def compare_ledger(result, oracle, physical):
    from qcam_core import mill_feed, mill_material

    stock = result.stock
    assert (stock.sha, stock.lo, stock.hi, stock.radius, stock.length, stock.shape) == (
        SOURCE_SHA, LOW, HIGH, RADIUS, CONE_HEIGHT, "conical")
    assert (result.columns, result.rows) == (oracle.columns, oracle.rows)
    close(result.pitch_x, oracle.dx, 1e-12)
    close(result.pitch_y, oracle.dy, 1e-12)
    table = result.cursor()
    assert result.offsets[0] == 0 and result.offsets[-1] == len(table.ids)
    assert len(result.offsets) == len(result.volumes) == len(oracle.frames) + 1
    assert len(table.ids) == len(table.before) == len(table.after)
    runtime_changed = [i for i, (a, b) in enumerate(zip(result.offsets, result.offsets[1:])) if a < b]
    histories = {key: [] for key in (0, 476, 542, 2008, len(oracle.final) - 1)
                 if key < len(oracle.final)}
    recorded = [HIGH[2]] * len(oracle.final)
    motions = (row for row in physical if row.kind)
    for index, (event, expected) in enumerate(zip(motions, oracle.frames, strict=True)):
        start, stop = result.offsets[index:index + 2]
        ids = tuple(table.ids[start:stop])
        assert (0 <= start <= stop <= len(table.ids)
                and ids == tuple(sorted(set(ids)))), (event.line, ids)
        assert all(0 <= key < len(recorded) for key in ids)
        change = mill_material.event_change(result, index)
        assert change.cells == len(ids) and change.feed == (event.kind == "feed")
        previous = bisect_left(runtime_changed, index)
        following = bisect_right(runtime_changed, index)
        assert change.previous == (runtime_changed[previous - 1] if previous else None)
        assert change.following == (runtime_changed[following] if following < len(runtime_changed) else None)
        if event.kind != "feed":
            assert not ids and change.volume == 0. and change.floor is None and change.side is None
        else:
            a, b = (tuple(map(float, point)) for point in (event.start, event.end))
            close(change.floor, min(a[2], b[2]) - LOW[2])
            side = min(min(a[0], b[0]) - LOW[0], HIGH[0] - max(a[0], b[0]),
                       min(a[1], b[1]) - LOW[1], HIGH[1] - max(a[1], b[1]))
            close(change.side, side - RADIUS)
        for offset, key in enumerate(ids, start):
            old, new = table.before[offset], table.after[offset]
            assert LOW[2] <= new < old == recorded[key] <= HIGH[2], (event.line, key, old, new)
            recorded[key] = new
            if key in expected:
                close(old, expected[key][0])
                close(new, expected[key][1])
            else:
                assert old - new <= HEIGHT_TOL, (event.line, key, old, new)
            if key in histories:
                histories[key].append((index, old, new))
        for key in expected.keys() - set(ids):
            assert expected[key][0] - expected[key][1] <= HEIGHT_TOL, (event.line, key)
        if event.line in (6, 7, 10, 13, 2922, 4160):
            assert not ids, event.line
        close(result.volumes[index + 1], oracle.volumes[index + 1], VOLUME_TOL)
        close(change.volume, oracle.volumes[index + 1] - oracle.volumes[index], VOLUME_TOL)

    for old, expected in zip(recorded, oracle.final, strict=True):
        close(old, expected)
        if expected < HIGH[2] - HEIGHT_TOL:
            assert old < HIGH[2]
    assert sum(z < HIGH[2] for z in recorded) == sum(z < HIGH[2] for z in oracle.final)

    for key, history in histories.items():
        assert result.history(key) == tuple(history)
        robust = [(i, frame[key][:2]) for i, frame in enumerate(oracle.frames)
                  if key in frame and frame[key][0] - frame[key][1] > HEIGHT_TOL]
        actual = {i: (old, new) for i, old, new in history if old - new > HEIGHT_TOL}
        for i, (old, new) in robust:
            close(actual[i][0], old)
            close(actual[i][1], new)
    for line in (7, 12, 13, 14, 2923):
        index = event_index(line)
        feed = mill_feed.frame(result, index)
        if line == 7:
            assert feed is None
        else:
            assert feed.index == index and feed.result is result and feed.count == len(oracle.frames[index])
            for key, (old, new, _) in oracle.frames[index].items():
                before, after = feed.sample(key)
                close(before, old)
                close(after, new)
    refusal(lambda: result.history(len(oracle.final)), "out-of-grid sample")

    blank = oracle.dx * oracle.dy * len(recorded) * (HIGH[2] - LOW[2])
    second = result.cursor()
    for line in (4160, 12, 13, 14, 12, 2923, 10, 4160, 4160, 4):
        index = event_index(line)
        close(table.seek(index), oracle.volumes[index + 1], VOLUME_TOL)
        heights = oracle.heights_at(index)
        for actual, expected in zip(table.heights, heights, strict=True):
            close(actual, expected)
        remaining = fsum(z - LOW[2] for z in table.heights) * oracle.dx * oracle.dy
        close(remaining + table.volume, blank, VOLUME_TOL)
        assert second.index == -1 and all(value == HIGH[2] for value in second.heights)
    refusal(lambda: table.seek(len(oracle.frames)), "out-of-range stock seek")


def check_admission(inputs, local, raw, metadata, changed):
    from qcam_core import mill_material as material, mill_study as study

    source = local / PROGRAM.name
    sister = local / COMPANION.name
    copyfile(inputs / PROGRAM, source)
    refusal(lambda: material.document(source, SOURCE_SHA), "missing sibling")
    path_only = study.build(raw, raw, 1, study.suggested(SOURCE_SHA))
    assert path_only.mode == MODE and path_only.working.review.state.ended
    assert path_only.removal is None and path_only.material is None

    # A published companion for a different source is still a mismatched sibling.
    copyfile(inputs / "camotics/examples/bear/bear.camotics", sister)
    refusal(lambda: material.document(source, SOURCE_SHA), "wrong sibling")
    sister.unlink()
    sister.symlink_to(inputs / COMPANION)
    refusal(lambda: material.document(source, SOURCE_SHA), "linked sibling")
    sister.unlink()
    copyfile(inputs / COMPANION, sister)
    source_link = local / "linked.ngc"
    source_link.symlink_to(source)
    refusal(lambda: material.document(source_link, SOURCE_SHA), "linked program")
    source_link.unlink()
    assert material.document(source, SOURCE_SHA) == metadata
    assert material.document(inputs / PROGRAM, SOURCE_SHA) == metadata

    # Inject different in-memory bytes under the same verified source filename.
    # The original and temporary file remain byte-identical to the public pin.
    read = material.read_bounded
    with patch.object(material, "read_bounded",
                      side_effect=lambda file, limit: changed if file == source else read(file, limit)):
        refusal(lambda: material.document(source, SOURCE_SHA), "substituted source bytes")
    assert pin(source, SOURCE_SHA) == raw and pin(sister, COMPANION_SHA) == metadata

    assert material.VCARVE == SOURCE_SHA
    assert material.SOURCES[SOURCE_SHA] == material.Source(
        "V-carve", "examples/vcarve/vcarve.ngc", "vcarve.camotics", COMPANION_SHA)
    assert study.suggested(sha256(changed).hexdigest()) == "explicit"
    refusal(lambda: material.solve(changed, metadata), "same-name changed program with cone metadata")
    refusal(lambda: material.solve(raw, metadata + b"\n"), "unverified cone metadata")
    refusal(lambda: material.assess(raw, None, revision=1), "missing data in a paired call")
    refusal(lambda: material.solve(raw, metadata, pitch=.126), "unsupported grid spacing")
    refusal(lambda: study.build(raw, raw, 1, MODE, material=metadata, pitch=124), "study spacing limit")
    refusal(lambda: study.build(raw, raw, 1, "xy", material=metadata), "legacy profile with cone")
    refusal(lambda: study.build(changed, changed, 1, MODE, material=metadata),
            "manual nominal profile without a verified pair")
    return source


class AfterPath:
    """Observe cancellation after a genuine complete parser call in the paired assessment."""
    def __init__(self, evaluate, limit=None):
        self.evaluate = evaluate
        self.limit = limit
        self.in_sweep = False
        self.polls = 0

    def assess_path(self, *args, **kwargs):
        self.in_sweep = False
        result = self.evaluate(*args, **kwargs)
        assert result.state.ended and result.blocker is None
        self.in_sweep = True
        return result

    def cancelled(self):
        if not self.in_sweep:
            return False
        self.polls += 1
        return self.limit is not None and self.polls >= self.limit


def check_binding(session, raw, metadata, pristine):
    from qcam_core import mill_blocks as blocks, mill_material as material, mill_study as study

    revision = session.revision
    timer = perf_counter()
    measured = AfterPath(blocks.evaluate)
    with patch.object(blocks, "evaluate", measured.assess_path):
        review, result = material.assess(raw, metadata, revision=revision, cancelled=measured.cancelled)
    print(f"Direct default paired assessment {perf_counter() - timer:.3f} s, "
          f"{measured.polls} post-parser cancellation polls", flush=True)
    assert review == pristine.original.review
    assert result == pristine.removal == material.solve(raw, metadata)
    assert measured.polls > 4156

    # Positive pinned input, with deliberately stale result metadata injected
    # at the public paired assessment boundary. Correct lengths are insufficient.
    stale_event = replace(review.events[2], end_mm=(0., 0., 0.01))
    stale_records = (
        (replace(review, revision=revision + 1), result),
        (replace(review, events=(*review.events[:2], stale_event, *review.events[3:])), result),
        (review, replace(result, pitch_x=result.pitch_x * 1.01)),
        (review, replace(result, stock=replace(result.stock, length=2.01))),
    )
    for stale in stale_records:
        with patch.object(material, "assess", return_value=stale):
            refusal(lambda: study.build(raw, raw, revision, MODE, material=metadata),
                    "injected stale paired assessment", kind=study.PairedStockRefused)
    with patch.object(material, "assess", side_effect=ValueError("Injected paired assessment refusal.")):
        refusal(lambda: study.build(raw, raw, revision, MODE, material=metadata),
                "paired assessment refusal", kind=study.PairedStockRefused)
    with patch.object(material, "assess", return_value=(replace(review, state=replace(review.state, ended=False)),
                                                       result)):
        refusal(lambda: study.build(raw, raw, revision, MODE, material=metadata),
                "injected incomplete paired path", kind=study.PairedStockRefused)

    cursor = pristine.removal.cursor()
    index = event_index(12)
    cursor.seek(index)
    prior = (cursor.index, cursor.volume, cursor.heights.tobytes(), pristine.key)
    attempt = AfterPath(blocks.evaluate, measured.polls // 2)
    with patch.object(blocks, "evaluate", attempt.assess_path):
        exc = refusal(lambda: study.refine(pristine, raw, cancelled=attempt.cancelled),
                      "cancellation deep in the cone sweep", word="cancel")
    assert type(exc) is not study.PairedStockRefused
    assert attempt.polls >= attempt.limit
    assert (cursor.index, cursor.volume, cursor.heights.tobytes(), pristine.key) == prior
    refusal(lambda: study.build(raw, raw, revision, MODE, material=metadata, cancelled=lambda: True),
            "already-cancelled build", word="cancel")


def check_local_stock(session, raw, changed, metadata, pristine):
    from qcam_core import (mill_bounds, mill_local_stock, mill_rapid, mill_rapids,
                           mill_spacing, mill_study)

    local = mill_local_stock
    setup = local.Setup(LOW, HIGH, 2.)
    assert all(not mill_bounds.supported(SOURCE_SHA, pitch) for pitch in (.125, .25, .5, 1.))
    refusal(lambda: mill_bounds.solve(raw, metadata, revision=session.revision),
            "full-cell cone coverage")
    assert local.reason(pristine)
    refusal(lambda: local.solve(pristine, raw, raw, setup), "temporary flat stock on paired cone")
    refusal(lambda: mill_rapid.capture(pristine, pristine.removal, pristine.removal.cursor(),
                                       event_index(7), source=raw, working=raw), "cone rapid comparison")
    refusal(lambda: mill_rapids.summarize(pristine, pristine.removal, source=raw, working=raw),
            "cone rapid list")
    refusal(lambda: mill_spacing.compare(pristine, pristine.removal, None, 500, source=raw, working=raw),
            "cone alternate spacing comparison")

    # The changed-byte fixture is a one-line inert comment edit in memory.
    # Manual nominal review of the same path also refuses entered flat stock.
    manual = mill_study.build(changed, changed, session.revision, MODE)
    assert manual.working.review.state.ended and manual.removal is None and local.reason(manual)
    refusal(lambda: local.solve(manual, changed, changed, setup), "temporary stock on a manual nominal path")

    first = session.original.lines[0]
    session.replace(session.revision, first.start, first.end, "(review identity check)")
    assert session.working.data == changed
    edited_revision = session.revision
    edited = mill_study.build(raw, changed, edited_revision, MODE, material=metadata)
    assert edited.working is not edited.original and edited.working.review.state.ended
    assert edited.original.review.sha256 == SOURCE_SHA and edited.removal == pristine.removal
    assert local.reason(edited)
    refusal(lambda: local.solve(edited, raw, changed, setup), "temporary stock on edited Working")
    for mode in ("xy", "xy_end"):
        old_mode = mill_study.build(raw, changed, edited_revision, mode)
        assert old_mode.removal is None and local.reason(old_mode)
        refusal(lambda: local.solve(old_mode, raw, changed, setup), "temporary stock after profile change")

    session.undo(edited_revision)
    assert session.working.data == session.original.data == raw and session.revision != edited_revision
    assert not pristine.current(SOURCE_SHA, SOURCE_SHA, session.revision, MODE)
    undone = mill_study.build(raw, raw, session.revision, MODE, material=metadata)
    assert undone.working is undone.original and undone.removal == pristine.removal and local.reason(undone)
    refusal(lambda: local.solve(undone, raw, raw, setup), "temporary stock after undo")
    return edited, undone


def publish(path, project):
    from qcam_core import mill_project

    encoded = mill_project.encode(project)
    assert mill_project.decode(encoded) == project
    approved = mill_project.preflight(project).pin
    assert mill_project.publish(path, project, approved_pin=approved) == approved
    assert mill_project.load(path) == project and path.read_bytes() == encoded
    refusal(lambda: mill_project.publish(path, project, approved_pin=approved),
            "overwrite of the accepted review", kind=mill_project.ProjectError)
    assert path.read_bytes() == encoded


def check_projects(folder, session, raw, changed_bytes, metadata, edited, study, fine):
    from qcam_core import mill_project, mill_receipt, mill_replay, mill_study

    coarse_line = 12
    line, event = 2923, event_index(2923)
    accepted = mill_replay.capture(session, fine, None, "working", event, line, "depth")
    assert (accepted.mode, accepted.line, accepted.event, accepted.pitch, accepted.display) == (
        MODE, line, event, 125, "depth")
    envelope = json.loads(mill_project.encode(accepted))
    assert set(envelope["payload"]) == {
        "schema", "mode", "study_key", "page", "line", "event", "display", "pitch",
        "original", "working", "record", "material",
    }
    assert envelope["payload"]["schema"] == "qcam.mill-review/2"
    publish(folder / "cone-depth.millreview", accepted)
    path_only = mill_study.build(raw, raw, session.revision, MODE)
    path_record = mill_replay.capture(session, path_only, None, "working",
                                      event_index(coarse_line), coarse_line, "path")
    assert path_record.material is None
    publish(folder / "nominal-path.millreview", path_record)
    legacy = mill_study.build(raw, raw, session.revision, "xy_end")
    legacy_record = mill_replay.capture(session, legacy, None, "working", 0, 6, "path")
    assert legacy_record.mode == "xy_end" and legacy_record.event == -1
    publish(folder / "legacy-path.millreview", legacy_record)

    changed = edited.working.review.sha256
    assert sha256(changed_bytes).hexdigest() == changed
    edited_session = type(session).restore(raw, changed_bytes)
    live_edit = mill_study.build(raw, changed_bytes, edited_session.revision, MODE, material=metadata)
    refusal(lambda: mill_replay.capture(edited_session, live_edit, None, "working",
                                        event_index(coarse_line), coarse_line, "stock"),
            "stock view on changed Working", kind=mill_project.ProjectError)
    original = mill_replay.capture(edited_session, live_edit, None, "original",
                                    event_index(coarse_line), coarse_line, "stock")
    publish(folder / "edited-original.millreview", original)
    refusal(lambda: replace(accepted, display="coverage"), "serialized cone Coverage",
            kind=mill_project.ProjectError)
    refusal(lambda: replace(accepted, material=None), "serialized Stock with no companion",
            kind=mill_project.ProjectError)
    refusal(lambda: mill_replay.resume(replace(accepted, event=event + 1)),
            "saved event on the wrong physical row", kind=mill_project.ProjectError)
    bad_material = metadata + b"\n"
    bad_key = mill_study.content_key(SOURCE_SHA, SOURCE_SHA, MODE, material=bad_material, pitch=125)
    refusal(lambda: mill_replay.resume(mill_project.decode(mill_project.encode(
                replace(accepted, material=bad_material, study_key=bad_key)))),
            "rehashed but non-pinned companion in a saved review")

    engine = sha256(b"public V-carve receipt test engine identity").hexdigest()
    receipt = mill_receipt.encode(accepted, fine.original.review, fine.working.review, engine_sha256=engine)
    assert mill_receipt.verify(receipt, accepted, fine.original.review, fine.working.review,
                               engine_sha256=engine)
    content = json.loads(receipt)
    assert content["profile"] == PROFILE and content["mode"] == MODE
    assert content["original"]["motions"] == 4153 and content["original"]["ended"] is True
    assert content["selection"] == dict(page="working", line=line, ordinal=event + 1,
                                        occurrence=1, leg=1, kind="feed")
    for token in (COMPANION_SHA.encode(), b"conical", b"volume", b"pitch", b"G64", b"https://"):
        assert token not in receipt, token

    cursor = study.removal.cursor()
    cursor.seek(event_index(coarse_line))
    before = (cursor.index, cursor.volume, cursor.heights.tobytes())
    refusal(lambda: mill_replay.resume(replace(accepted, study_key="0" * 64)),
            "changed review identity in a saved stock view", kind=mill_project.ProjectError)
    assert (cursor.index, cursor.volume, cursor.heights.tobytes()) == before


def offline(inputs, folder):
    """Cold child receives the save directory and the former exact-pair folder only."""
    from qcam_core import mill_project, mill_replay

    assert not (inputs / PROGRAM).exists() and not (inputs / COMPANION).exists()
    for name, mode, page, line, index, display, pitch in (
        ("cone-depth", MODE, "working", 2923, event_index(2923), "depth", 125),
        ("nominal-path", MODE, "working", 12, event_index(12), "path", 250),
        ("legacy-path", "xy_end", "working", 6, 0, "path", 250),
        ("edited-original", MODE, "original", 12, event_index(12), "stock", 250),
    ):
        record = mill_project.load(folder / f"{name}.millreview")
        session, study, selection = mill_replay.resume(record)
        assert (record.mode, record.page, record.line, record.display, record.pitch) == (
            mode, page, line, display, pitch)
        assert session.original.digest == SOURCE_SHA and study.key == record.study_key
        assert selection == (index, line) and study.mode == mode and study.pitch == pitch
        assert record.event == (index if name != "legacy-path" else -1)
        if display == "path":
            assert study.removal is None and record.material is None
            run = study.working.review
            if name == "legacy-path":
                assert run.blocker and run.blocker.line == 6 and study.key == LEGACY[mode][1]
            else:
                assert run.blocker is None and run.state.ended
        else:
            assert sha256(record.material).hexdigest() == COMPANION_SHA
            removal = study.removal
            cols, rows, _, _ = PINNED_GRIDS[pitch / 1000]
            assert (removal.columns, removal.rows) == (cols, rows) and study.coverage is None
            cursor = removal.cursor()
            cursor.seek(index)
            if name == "edited-original":
                assert study.working is not study.original and session.working.digest != SOURCE_SHA
                close(cursor.heights[476], .128427039630)
                close(cursor.volume, .010147570213, VOLUME_TOL)
            else:
                assert study.working is study.original
                physical = physical_rows(record.original)
                expected = cone_grid((row for row in physical if row.kind), record.material, .125)
                close(cursor.volume, expected.volumes[index + 1], VOLUME_TOL)
                for actual, height in zip(cursor.heights, expected.heights_at(index), strict=True):
                    close(actual, height)
    assert "PySide6" not in sys.modules
    print("PASS cold offline projects with no original or sibling in the original open folder", flush=True)


def runtime(inputs, raw, metadata, physical, grids):
    from qcam_core import mill_source, mill_study

    changed = raw.replace(raw.splitlines()[0], b"(review identity check)", 1)
    assert changed != raw and len(changed.splitlines()) == len(physical)
    with TemporaryDirectory(prefix="qcam-vcarve-test-") as scratch:
        root = Path(scratch).resolve()
        test_inputs, saves = root / "opened", root / "saved"
        local = test_inputs / PROGRAM.parent
        local.mkdir(parents=True)
        saves.mkdir()
        source = check_admission(inputs, local, raw, metadata, changed)
        session = mill_source.Session()
        session.open(source)
        revision = session.revision
        accepted = {}
        for pitch in (500, 250, 125):
            started = perf_counter()
            if pitch == 125:
                active = mill_study.refine(accepted[250], raw)
                assert active.original is accepted[250].original and active.working is accepted[250].working
                assert active.key != accepted[250].key
            else:
                active = mill_study.build(raw, raw, revision, MODE, material=metadata, pitch=pitch)
            elapsed = perf_counter() - started
            assert active.mode == MODE and active.pitch == pitch
            assert active.original is active.working and active.coverage is None
            assert active.current(SOURCE_SHA, SOURCE_SHA, revision, MODE)
            compare_ledger(active.removal, grids[pitch], physical)
            data = active.removal
            print(f"Paired {pitch / 1000:g} mm {data.columns} × {data.rows}, "
                  f"{data.offsets[-1]:,} ledger writes, {data.volumes[-1]:.12f} mm³, "
                  f"{len(data.ids) + len(data.before) + len(data.after):,} packed ledger bytes, {elapsed:.3f} s",
                  flush=True)
            accepted[pitch] = active
        assert mill_study.refine(accepted[500], raw).removal == accepted[250].removal
        refusal(lambda: mill_study.refine(accepted[125], raw), "refine beyond the finest grid")
        pristine = accepted[250]
        compare_path(pristine.original, physical, revision)
        compare_metrics(pristine.original.review, physical)
        check_parser(raw, pristine.original.review)
        check_binding(session, raw, metadata, pristine)
        edited, undone = check_local_stock(session, raw, changed, metadata, pristine)
        fine = mill_study.refine(undone, raw)
        check_projects(saves, session, raw, changed, metadata, edited, undone, fine)
        assert pin(source, SOURCE_SHA) == raw and pin(local / COMPANION.name, COMPANION_SHA) == metadata
        source.unlink()
        (local / COMPANION.name).unlink()
        subprocess.run([sys.executable, "-IB", str(Path(__file__).resolve()), str(test_inputs),
                        "--offline", str(saves)], cwd=saves, check=True, timeout=60)
    assert "PySide6" not in sys.modules


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", type=Path)
    phase = parser.add_mutually_exclusive_group()
    phase.add_argument("--oracle-only", action="store_true")
    phase.add_argument("--offline", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    inputs = args.inputs.resolve()
    if args.offline:
        sys.path.insert(0, str(ROOT))
        offline(inputs, args.offline.resolve())
        return

    raw, metadata = pinned(inputs)
    try:
        physical = physical_rows(raw)
        motions = tuple(row for row in physical if row.kind)
        grids = {pitch: cone_grid(motions, metadata, pitch / 1000) for pitch in (500, 250, 125)}
        pinned_witnesses(grids[250], grids[125])
        for pitch, grid in grids.items():
            print(f"Oracle {pitch / 1000:g} mm {grid.columns} × {grid.rows}, "
                  f"{grid.candidates:,} evaluated sample candidates, "
                  f"{sum(map(len, grid.frames)):,} lowerings, {grid.volumes[-1]:.12f} mm³", flush=True)
        print("PASS independent pinned Decimal path and point-sampled cone witnesses", flush=True)
        if not args.oracle_only:
            sys.path.insert(0, str(ROOT))
            runtime(inputs, raw, metadata, physical, grids)
            print("PASS V-carve public path, paired stock, refusal, replay and receipt contracts", flush=True)
    finally:
        assert pinned(inputs) == (raw, metadata)


if __name__ == "__main__":
    main()

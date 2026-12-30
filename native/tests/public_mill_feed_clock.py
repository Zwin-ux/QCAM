"""Check the pure programmed-feed clock against pinned public mill programs."""
import argparse
from dataclasses import FrozenInstanceError, replace
from decimal import Decimal
from hashlib import sha256
from itertools import groupby
from math import fsum, isclose, pi
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))  # Python -I
from public_mill_metrics import (
    ARC_PINS, MILL_PINS, Reading, check_event, close, decimal_distance,
    record_readings, refused, source_readings,
)

ROOT = Path(__file__).resolve().parents[1]
NS = 1_000_000_000
LATE = 10**100
DXF_PIN = (
    "camotics/tests/tplTests/DXFTest/expect/stdout",
    "b5291b26fcbe1994e51ded4ba59f907e9d957d3e79f5afc9f1a6f73169e6fc96",
)
B99_PIN = MILL_PINS["B99"]
MILL_CASES = {
    **{name: MILL_PINS[name] for name in ("A", "B", "B record", "D", "D record", "Bear")},
    "DXF": DXF_PIN, "B99": B99_PIN,
}


def pinned(public_mill, public_arc_examples):
    contents = {}
    for root, entries in ((public_mill, MILL_CASES), (public_arc_examples, ARC_PINS)):
        for name, (relative, digest) in entries.items():
            raw = (root / relative).read_bytes()
            assert sha256(raw).hexdigest() == digest, f"Public pin changed: {name}"
            contents[name] = raw
    return contents


def dxf_readings(raw):
    """Read the pinned CAMotics trace's explicit XYZ coordinates at F50."""
    rows = raw.decode("ascii").splitlines()
    assert rows[:2] == ["G21", "F50"]
    assert rows[880:885] == ["G1 Y11", "G1", "(polyline)", "G1 Y11", "G1 Y12.873075"]
    point = (Decimal(0),) * 3
    readings = {}
    for line, row in enumerate(rows, 1):
        if row.startswith("("):
            continue
        command, *arguments = row.split()
        if command == "%":
            readings[line] = Reading("end", "non-motion")
        elif not arguments:
            assert command in ("G21", "F50", "G1")
            readings[line] = Reading("state", "non-motion")
        else:
            coordinates = {word[0]: Decimal(word[1:]) for word in arguments}
            target = tuple(coordinates.get(axis, old) for axis, old in zip("XYZ", point, strict=True))
            distance = decimal_distance(point, target)
            if command == "G0":
                readings[line] = Reading("rapid", "rapid-chord", float(distance))
            else:
                assert command == "G1"
                readings[line] = Reading("feed", "straight-feed", float(distance), 50., float(60 * distance / 50))
            point = target
    return readings


def cycle_readings(raw, published):
    """Place the nine published feed rows at their assessed cycle legs."""
    rows = raw.decode("ascii").splitlines()
    assert rows[4].startswith("g20 ") and rows[6] == "f10"
    assert rows[32] == "g91 g81 x1 y1 z-2 r-1 l2" and rows[43] == "m2"
    feed_events = (9, 13, 17, 22, 26, 31, 34, 39, 42)
    feed_rows = (16, 24, 32, 42, 46, 57, 60, 71, 74)
    feeds = tuple((row, reading) for row, reading in record_readings(published) if reading.kind == "feed")
    assert tuple(row for row, _ in feeds) == feed_rows
    readings = {event: reading for event, (_, reading) in zip(feed_events, feeds, strict=True)}
    assert fsum(reading.seconds for reading in readings.values()) == 99.
    return tuple(readings.get(event) for event in range(1, 45))


def boundaries(readings):
    total = 0
    expected = []
    for reading in readings:
        if reading is not None and reading.seconds:
            total += max(1, round(Decimal.from_float(reading.seconds) * NS))
        expected.append(total)
    return tuple(expected)


def check_boundaries(clock, expected):
    assert type(clock.boundaries_ns) is tuple
    assert all(type(value) is int for value in clock.boundaries_ns)
    assert clock.boundaries_ns == expected
    assert type(clock.available) is bool and clock.available == bool(expected and expected[-1])
    assert type(clock.boundary_ns(-1)) is int and clock.boundary_ns(-1) == 0
    for index, value in enumerate(expected):
        assert type(clock.boundary_ns(index)) is int and clock.boundary_ns(index) == value
    assert type(clock.due_index(-1, LATE)) is int
    assert clock.due_index(-1, LATE) == len(expected) - 1
    assert clock.due_index(len(expected) - 1, LATE) == len(expected) - 1
    due = -1
    for value, tied in groupby(expected):
        if value > 0:
            assert clock.due_index(-1, value - 1) == due, value
        due += sum(1 for _ in tied)
        assert clock.due_index(-1, value) == due, value


def check_report(clock, review, readings, *, coverage, end, blocker=None):
    assert clock.review is review and clock.report.review is review
    assert len(review.events) == len(readings)
    report = clock.report
    measured = [reading.seconds for reading in readings if reading is not None and reading.seconds is not None]
    assert (report.coverage, report.end_line) == (coverage, end)
    assert (review.blocker.line if review.blocker else None) == blocker
    assert (report.feed_count, report.feed_distance_count, report.feed_seconds_count) == (len(measured),) * 3
    if measured:
        assert isclose(report.feed_seconds, fsum(measured), abs_tol=1e-11, rel_tol=1e-12)
    else:
        assert report.feed_seconds is None


def check_source(build, study, readings, *, coverage, end, blocker=None):
    review = study.original.review
    clock = build(review)
    check_report(clock, review, readings.values(), coverage=coverage, end=end, blocker=blocker)
    check_boundaries(clock, boundaries(readings.values()))
    for event, (line, reading) in enumerate(readings.items(), 1):
        selected = check_event(clock, event, line, reading)
        assert selected == clock.report.selected(event - 1, line)
    return clock


def check_arguments(clock):
    for bad_index in (True, 0., None, "-1", -2, len(clock.boundaries_ns)):
        refused(lambda: clock.selected(bad_index, 1))
        refused(lambda: clock.boundary_ns(bad_index))
        refused(lambda: clock.due_index(bad_index, 0))
    for bad_line in (True, 1., None, "1", 0, -1):
        refused(lambda: clock.selected(0, bad_line))
    for bad_elapsed in (True, 1., None, "1", -1, float("inf"), float("nan")):
        refused(lambda: clock.due_index(-1, bad_elapsed))
    assert clock.selected(-1, 1) is None and clock.selected(0, 2) is None
    try:
        clock.boundaries_ns = ()
    except FrozenInstanceError:
        pass
    else:
        raise AssertionError("Feed clock is mutable")


def check_cycle(build, evaluate, playback, study, raw, readings):
    review = study.original.review
    clock = build(review)
    check_report(clock, review, readings, coverage="ended", end=44)
    check_boundaries(clock, boundaries(readings))
    for index, reading in enumerate(readings):
        event = review.events[index]
        expected = reading.seconds if reading is not None else None
        close(clock.selected(index, event.line).feed_seconds, expected, (index, event.line))
    check_event(clock, 22, 33, readings[21], visit=1, leg=3)
    check_event(clock, 26, 33, readings[25], visit=2, leg=3)
    assert readings[21].seconds == readings[25].seconds == 12.
    assert clock.boundaries_ns[21:26] == (45 * NS,) * 4 + (57 * NS,)
    assert clock.selected(21, 32) is None and clock.selected(25, 34) is None
    assert (clock.report.rapid_count, clock.report.rapid_chord_count) == (29, 28)
    assert study.reference.motions

    fresh = evaluate(raw, revision=review.revision, profile=review.profile, initial=review.initial,
                     limits=review.limits)
    rebuilt = build(fresh)
    assert fresh is not review and fresh == review
    assert rebuilt.review is rebuilt.report.review is fresh
    assert clock.review is clock.report.review is review
    assert rebuilt.boundaries_ns == clock.boundaries_ns
    assert rebuilt.selected(21, 33) == clock.selected(21, 33)
    assert rebuilt.selected(25, 33) == clock.selected(25, 33)

    stops = playback(review, raw, revision=review.revision)
    stops.configure(kinds=("rapid",), warnings=())
    anchor = 21
    for stop_index, elapsed in ((22, LATE), (23, 0), (24, 0)):
        due = clock.due_index(anchor, elapsed)
        reached = stops.advance(anchor, due - anchor)
        assert reached.index == stop_index and reached.reasons == ("kind.rapid",)
        anchor = reached.index
    assert clock.due_index(anchor, 12 * NS - 1) == anchor
    due = clock.due_index(anchor, 12 * NS)
    assert due == 29
    assert stops.advance(anchor, due - anchor).index == 26


def check_cancellation(build, review):
    polls = 0

    def continue_build():
        nonlocal polls
        polls += 1
        return False

    baseline = build(review, cancelled=continue_build)
    assert len(review.events) == len(baseline.boundaries_ns) == 15_163
    assert baseline.available and baseline.report.end_line == 15_163
    assert baseline.review is baseline.report.review is review
    assert polls >= 3
    for at in (1, polls // 2, polls):
        visited = 0

        def cancel_at_poll():
            nonlocal visited
            visited += 1
            return visited == at

        refused(lambda: build(review, cancelled=cancel_at_poll), cancellation=True)
        assert visited == at
    rebuilt = build(review)
    assert rebuilt.review is review and rebuilt.boundaries_ns == baseline.boundaries_ns
    assert rebuilt.report == baseline.report


def check_first_changes(studies, comparison, pins):
    from qcam_core import mill_blocks
    # Published G98/G99 return mode cases agree until the second row's
    # state. Their first differing motion is much later, inside the cycle.
    result = studies.build(pins["B"], pins["B99"], 7, "explicit")
    different_start = studies.build(pins["B"], pins["B99"], 7, "xy")
    diff = result.comparison
    assert (diff.first_state.index, diff.first_motion.index) == (2, 5)
    for working, path in ((False, result.original), (True, result.working)):
        review = path.review
        state, motion = comparison.change_points(review, diff, working=working)
        assert (state.kind, state.event, state.difference.fields) == ("state", 1, ("retract",))
        assert (motion.kind, motion.event, motion.difference.fields) == ("motion", 9, ("end_mm",))
        target = review.events[motion.event]
        assert (target.line, target.occurrence, target.leg) == (18, 1, 4)
        refused(lambda: comparison.change_points(review, diff, working=not working))
        stale = replace(review, revision=8)
        refused(lambda: comparison.change_points(stale, diff, working=working))
        # Both programs establish a plane. Even if the printed motion and
        # revision are identical, navigation must use the assessed starting state.
        other = (different_start.working if working else different_start.original).review
        assert other.initial != review.initial and other.profile == review.profile
        assert other.events == review.events and other.last_line == review.last_line
        refused(lambda: comparison.change_points(other, diff, working=working))
        limited = mill_blocks.evaluate(
            pins["B99" if working else "B"], revision=review.revision,
            profile=review.profile, initial=review.initial, limits=replace(review.limits, max_repeats=99))
        assert limited.limits != review.limits and limited.events == review.events
        refused(lambda: comparison.change_points(limited, diff, working=working))
    # Exercise just the location resolver with fault-injected metadata on
    # a repeated row. The recorded paths have different retract sequences.
    # No source or event is altered. This is not a measured difference.
    assert result.original.review.rows[32].event_count == 8
    assert result.working.review.rows[32].event_count == 7
    here = comparison.Location(33, None, None)
    at = comparison.Location(33, 1, 1)
    rewired = diff._replace(first_state=diff.first_state._replace(left=here, right=here),
                             first_motion=diff.first_motion._replace(left=at, right=at))
    for working, side, last in ((False, result.original, 27), (True, result.working, 26)):
        located = comparison.change_points(side.review, rewired, working=working)
        assert [(item.kind, item.event + 1) for item in located] == [("motion", 20), ("state", last)]
    for invalid in (here._replace(line=3), here._replace(line=0), here._replace(line=len(result.working.review.rows) + 1)):
        bad = diff._replace(first_state=diff.first_state._replace(right=invalid))
        refused(lambda: comparison.change_points(result.working.review, bad, working=True))
    bad = diff._replace(first_motion=diff.first_motion._replace(right=at._replace(occurrence=3)))
    refused(lambda: comparison.change_points(result.working.review, bad, working=True))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("public_mill", type=Path, metavar="PUBLIC_MILL")
    parser.add_argument("public_arc_examples", type=Path, metavar="PUBLIC_ARC_EXAMPLES")
    args = parser.parse_args()
    pins = pinned(args.public_mill, args.public_arc_examples)
    try:
        a = source_readings(pins["A"], "A")
        b = cycle_readings(pins["B"], pins["B record"])
        dxf = dxf_readings(pins["DXF"])
        h = source_readings(pins["H"], "H")
        h_legacy = source_readings(pins["H"], "H", legacy=True)
        j = source_readings(pins["J"], "J")
        assert boundaries(a.values()) == (0,) * 5 + (
            1_200_000_000, 2_700_000_000, 4_200_000_000, 5_700_000_000,
        ) + (7_200_000_000,) * 4
        assert isclose(h[8].seconds, .331794288678995, abs_tol=1e-13)
        assert isclose(h[17].seconds, .0863003736510091, abs_tol=1e-13)
        assert isclose(fsum(event.seconds or 0 for event in h.values()), .818925335305084, abs_tol=1e-13)
        assert all(isclose(j[line].seconds, 1.2 * pi, abs_tol=1e-13) for line in (7, 9))
        assert isclose(fsum(event.seconds or 0 for event in j.values()), 51.73393491831093, abs_tol=1e-13)

        sys.path.insert(0, str(ROOT))
        from qcam_core import mill_blocks, mill_compare, mill_feed_clock, mill_stops, mill_study

        check_first_changes(mill_study, mill_compare, pins)

        def study(name, mode, *, record=None):
            raw = pins[name]
            return mill_study.build(raw, raw, 1, mode, record=pins.get(record))

        build = mill_feed_clock.build
        clock_a = check_source(build, study("A", "tplang"), a, coverage="ended", end=13)
        check_arguments(clock_a)
        assert clock_a.due_index(5, 1_500_000_000 - 1) == 5
        assert clock_a.due_index(5, 1_500_000_000) == 6
        limited_a = mill_blocks.evaluate(
            pins["A"], revision=1, profile=clock_a.review.profile, initial=clock_a.review.initial,
            limits=mill_blocks.Limits(max_lines=5),
        )
        clock_limited = build(limited_a)
        check_report(clock_limited, limited_a, tuple(a.values())[:5], coverage="stopped", end=None, blocker=6)
        check_boundaries(clock_limited, (0,) * 5)

        check_cycle(build, mill_blocks.evaluate, mill_stops.Playback, study("B", "explicit", record="B record"),
                    pins["B"], b)

        dxf_study = study("DXF", "tplang")
        clock_dxf = check_source(build, dxf_study, dxf, coverage="ended", end=2498)
        assert clock_dxf.review.events[864].end_mm == clock_dxf.review.events[866].end_mm == (0., 11., -5.)
        assert clock_dxf.selected(865, 882).feed_seconds is None
        assert clock_dxf.selected(865, 883) is None
        assert clock_dxf.selected(866, 884).feed_seconds == 0.
        assert isclose(clock_dxf.selected(867, 885).feed_seconds, 2.24769, abs_tol=1e-12)
        assert clock_dxf.due_index(864, 0) == clock_dxf.due_index(866, 2_247_690_000 - 1) == 866
        assert clock_dxf.due_index(866, 2_247_690_000) == 867
        stops = mill_stops.Playback(clock_dxf.review, pins["DXF"], revision=1)
        stops.configure(breakpoints=(884,), warnings=())
        stop = stops.advance(864, clock_dxf.due_index(864, 0) - 864)
        assert (stop.index, stop.line, stop.reasons) == (866, 884, ("breakpoint",))

        clock_h = check_source(build, study("H", "xy_end"), h, coverage="ended", end=20)
        legacy = check_source(build, study("H", "xy"), h_legacy, coverage="stopped", end=None, blocker=20)
        assert clock_h.boundaries_ns[:-1] == legacy.boundaries_ns
        assert clock_h.review is not legacy.review and clock_h.review.events[:19] == legacy.review.events
        assert clock_h.selected(19, 20).kind == "end" and legacy.selected(18, 20) is None
        assert clock_h.due_index(6, 331_794_288) == 6
        assert clock_h.due_index(6, 331_794_289) == 7
        assert clock_h.due_index(15, 86_300_373) == 15
        assert clock_h.due_index(15, 86_300_374) == 16
        assert clock_h.report.rapid_count == 1 and clock_h.report.rapid_chord_count == 0
        assert clock_h.report.xy_arc_count == clock_h.report.interpolated_xy_arc_count == 5

        clock_j = check_source(build, study("J", "xy"), j, coverage="unended", end=None)
        for arc_index in (6, 8):
            assert clock_j.due_index(arc_index - 1, 3_769_911_184 - 1) == arc_index - 1
            assert clock_j.due_index(arc_index - 1, 3_769_911_184) == arc_index
        assert clock_j.review.last_line == 10 and clock_j.report.xy_arc_count == 2

        blocked_study = study("D", "explicit", record="D record")
        blocked = blocked_study.original.review
        clock_d = build(blocked)
        check_report(clock_d, blocked, (), coverage="stopped", end=None, blocker=1)
        check_boundaries(clock_d, ())
        assert blocked_study.reference.motions and not blocked_study.alignment.rows
        assert clock_d.selected(-1, 1) is None and clock_d.due_index(-1, 0) == -1
        refused(lambda: clock_d.boundary_ns(0))
        refused(lambda: clock_d.due_index(0, 0))

        check_cancellation(build, study("Bear", "project").original.review)
    finally:
        assert pinned(args.public_mill, args.public_arc_examples) == pins
    assert not any(name == "PySide6" or name.startswith("PySide6.") for name in sys.modules)
    print("PASS public mill feed clock")


if __name__ == "__main__":
    main()

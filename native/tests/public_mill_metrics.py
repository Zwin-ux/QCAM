"""Check virtual path history and metrics against unchanged public originals, without Qt."""
import argparse
from dataclasses import asdict, dataclass, replace
from decimal import Decimal
from hashlib import sha256
import json
from math import atan2, fsum, hypot, isclose, nextafter, pi, sqrt, tau
from pathlib import Path
import re
import subprocess
import sys
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
LINUX = "linuxcnc/tests/interp"
G17_G98 = f"{LINUX}/g81/g17/g98"
G17_G99 = f"{LINUX}/g81/g17/g99"
G18_G98 = f"{LINUX}/g81/g18/g98"
CENTER_FORMAT = f"{LINUX}/good/good-arc.small.metric.center-format.ngc"

MILL_PINS = {
    "A": ("camotics/tests/tplTests/SquareTest/expect/stdout",
          "bdc846019d398f837cc8875c67d785d2631885a91aa5a297be94379df216bc58"),
    "R": ("camotics/tests/tplTests/RotateTest/expect/stdout",
          "66c2699e3bc70606346e0add234d5a874967affd0c3feb3673b29f86d0e6fba0"),
    "B": (f"{G17_G98}/g17-g98-g81.ngc", "d17f3733f49379b4273924c9186876b0ed444109e911cfa6461e4c785da64f20"),
    "B record": (f"{G17_G98}/expected", "d5817727fc68f385b1645d62dea4b5e03fa56b44ea1ccb09a96302e6e061a0b6"),
    "B99": (f"{G17_G99}/g17-g99-g81.ngc", "c63edc3fd02e9be972320b34018741645ab69d97f805c6a0779c26b20b7df35f"),
    "B99 record": (f"{G17_G99}/expected", "4baa516fd793a4dae4d59080492b9a662a1433cf492a9c46fd71ea8dca7f3b07"),
    "E": (f"{G18_G98}/g18-g98-g81.ngc", "6dafd834152dac05567e526de0614074eb92b1b9228954417547bcc025ce3fdb"),
    "E record": (f"{G18_G98}/expected", "42f085d300a75e73f065fd1ad6cef09a0c4f2968d22fba304485b39d577ffd62"),
    "C": (CENTER_FORMAT, "e9d0dcf149f31edf40506beb3071ae6736f443e4c34d458d6e522aab1f6d058a"),
    "C record": (f"{CENTER_FORMAT}.expected", "b2ed9540fd37e1776b54bb0dce499f974460f2f95119bf42fd23186bcbb8af2b"),
    "D": (f"{LINUX}/cam-nisley/cam.ngc", "53b44dd2d014595eaccae098364aaf904fbd27bc2278bf3f368536a961972a4a"),
    "D record": (f"{LINUX}/cam-nisley/expected", "eaa5ccb98fa0c852c3141f9b229450b09aea313a4b53d06995f291e9704856fc"),
    "V": ("camotics/examples/vcarve/vcarve.ngc",
          "5ea6646a9d7a3b173292f66cd37d4c8f99ba11b060c8795308998bd33a61236a"),
    "Bear": ("camotics/examples/bear/bear.nc",
             "43e8321cb74ffffa96564b2e85230d779d9b02de17bbdad233f7a19df1508940"),
}
ARC_PINS = {
    "H": ("bug424_long.ngc", "61c9cb2fa8f87658f1b8c2e7af02c9a0fd25eb7df3a7dd3fd40ce538f334cbd4"),
    "J": ("g2-arc.gcode", "087814e847174be097090748f853d71ff2a6d10ea1ec9ecc0a5fbcad3b558aef"),
}

# Frozen coverage, end line, blocker line, events, last line; feed distance and
# equivalents; rapid counts and chords; measured/interpolated XY arc counts.
CASES = {
    ("A", "tplang"): ("ended", 13, None, 13, 13, 5, 48., 7.2, 3, 3, 14.414213562373095, 0, 0),
    ("R", "tplang"): ("ended", 324, None, 284, 324, 200, 3240.000003959866, 486.000000593980,
                      80, 80, 104.110166928733, 0, 0),
    ("B", "explicit"): ("ended", 44, None, 44, 44, 9, 419.1, 99., 29, 28, 1724.715992314514, 0, 0),
    ("B99", "explicit"): ("ended", 45, None, 43, 45, 9, 419.1, 99., 28, 27, 1650.050472651256, 0, 0),
    ("E", "explicit"): ("ended", 44, None, 44, 44, 9, 419.1, 99., 29, 28, 1724.715992314514, 0, 0),
    ("C", "xy"): ("ended", 5, None, 5, 5, 1, 78.53982133135351, 4712.38927988121, 1, 0, None, 1, 1),
    ("H", "xy_end"): ("ended", 20, None, 20, 20, 17, 100.762001616324, .818925335305084,
                      1, 0, None, 5, 5),
    ("H", "xy"): ("stopped", None, 20, 19, 19, 17, 100.762001616324, .818925335305084, 1, 0, None, 5, 5),
    ("J", "xy"): ("unended", None, None, 10, 10, 8, 215.558062159629, 51.733934918311, 1, 0, None, 2, 0),
    ("D", "explicit"): ("stopped", None, 1, 0, 0, 0, None, None, 0, 0, None, 0, 0),
}
WORD = re.compile(r"([A-Z])\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+))")
CENTER_EXPRESSION = re.compile(r"I\[([\d.]+) - \[([\d.]+) \* SQRT\[(\d+)\]\]\]")
RECORD_COMMAND = re.compile(r"\s*(?:\d+\s+)?N\.\.\.\.\. (\w+)\((.*)\)")


def pinned(public_mill, arc_candidates):
    contents = {}
    for root, entries in ((public_mill, MILL_PINS), (arc_candidates, ARC_PINS)):
        for name, (relative, digest) in entries.items():
            raw = (root / relative).read_bytes()
            assert sha256(raw).hexdigest() == digest, f"Public pin changed: {name}"
            contents[name] = raw
    return contents


def close(actual, expected, where):
    if expected is None:
        assert actual is None, (where, actual)
    else:
        assert (type(actual) in (int, float) and
                isclose(actual, expected, abs_tol=1e-8, rel_tol=1e-12)), (where, actual, expected)


def decimal_distance(start, end):
    return sum((a - b)**2 for a, b in zip(start, end, strict=True)).sqrt()


def xy_length(start, end, offset, direction):
    """Integrate the speed from the source's offset vectors by Simpson quadrature."""
    before = tuple(-value for value in offset)
    after = tuple(b - a - delta for a, b, delta in zip(start[:2], end[:2], offset, strict=True))
    r0, r1 = (float(decimal_distance(v, (0, 0))) for v in (before, after))
    angle = atan2(before[1], before[0])
    stop = atan2(after[1], after[0])
    sweep = ((stop - angle) * direction) % tau
    assert start[2] == end[2] and 0 < sweep < tau
    change = r1 - r0
    n = 16_384

    def speed(i):
        return hypot(change, sweep * (r0 + change * i / n))

    length = fsum((speed(0), speed(n),
                   4 * fsum(speed(i) for i in range(1, n, 2)),
                   2 * fsum(speed(i) for i in range(2, n, 2)))) / (3 * n)
    return length, r0, r1


@dataclass(frozen=True)
class Reading:
    kind: str
    basis: str
    distance: float | None = None
    rate: float | None = None
    seconds: float | None = None


def source_readings(raw, name, *, legacy=False):
    """Read only the fixed linear and XY words used by A, R, C, H and J."""
    point = (Decimal(0),) * 3 if name in ("A", "R") else None
    motion = rate = None
    readings = {}
    for line, original in enumerate(raw.decode("ascii").upper().splitlines(), 1):
        body = original.strip()
        if not body or body.startswith("("):
            continue
        if body in ("%", "M2", "M30"):
            if not (legacy and body == "M30"):
                readings[line] = Reading("end", "non-motion")
            break
        words = {letter: Decimal(number) for letter, number in WORD.findall(body)}
        if words.get("G") in (0, 1, 2, 3):
            motion = int(words["G"])
        if "F" in words:
            rate = words["F"]
        if not any(axis in words for axis in "XYZ"):
            readings[line] = Reading("state", "non-motion")
            continue
        target = tuple(words[axis] if axis in words else point[index] for index, axis in enumerate("XYZ"))
        if motion == 0:
            chord = None if point is None else float(decimal_distance(point, target))
            reading = Reading("rapid", "unknown-start" if point is None else "rapid-chord", chord)
        elif motion == 1:
            distance = decimal_distance(point, target)
            reading = Reading("feed", "straight-feed", float(distance), float(rate),
                              float(60 * distance / rate))
        else:
            if name == "C":
                first, second, root = map(Decimal, CENTER_EXPRESSION.search(body).groups())
                offset = first - second * root.sqrt(), Decimal(0)
            else:
                offset = words.get("I", Decimal(0)), words.get("J", Decimal(0))
            length, r0, r1 = xy_length(point, target, offset, 1 if motion == 3 else -1)
            if name == "C":
                close(r0, 24.985999285732508, "C radius at start")
                close(r1, 25.014000714267492, "C radius at end")
            basis = "xy-arc" if r0 == r1 else "interpolated-xy-arc"
            reading = Reading("arc", basis, length, float(rate), length * 60 / float(rate))
        readings[line] = reading
        point = target
    return readings


def record_readings(raw):
    """Decode the published XYZ rows, with their own unit and rate settings."""
    previous = units = rate = None
    for row, text in enumerate(raw.decode("ascii").splitlines(), 1):
        op, body = RECORD_COMMAND.fullmatch(text).groups()
        if op == "USE_LENGTH_UNITS":
            units = {"CANON_UNITS_MM": Decimal(1), "CANON_UNITS_INCHES": Decimal("25.4")}[body]
        elif op == "SET_FEED_RATE":
            rate = Decimal(body) * units
        elif op in ("STRAIGHT_TRAVERSE", "STRAIGHT_FEED"):
            target = tuple(Decimal(word) * units for word in body.split(",")[:3])
            distance = None if previous is None else decimal_distance(previous, target)
            if op == "STRAIGHT_FEED":
                reading = Reading("feed", "straight-feed", float(distance), float(rate),
                                  float(60 * distance / rate))
            else:
                reading = Reading("rapid", "unknown-start" if distance is None else "rapid-chord",
                                  None if distance is None else float(distance))
            yield row, reading
            previous = target


def check_event(report, number, line, expected, *, visit=1, leg=1):
    selected = report.selected(number - 1, line)
    where = number, line, visit, leg
    assert selected is not None, where
    indexes = selected.index, selected.line, selected.occurrence, selected.leg
    assert all(type(i) is int for i in indexes)
    assert indexes == (number - 1, line, visit, leg), (where, indexes)
    assert (selected.kind, selected.basis) == (expected.kind, expected.basis), (where, selected)
    close(selected.distance_mm, expected.distance, where)
    close(selected.feed_mm_min, expected.rate, where)
    close(selected.feed_seconds, expected.seconds, where)
    return selected


def check_report(report, review, key):
    coverage, end, blocker, count, last, feeds, distance, seconds, rapids, chords, chord, arcs, interp = CASES[key]
    assert report.review is review
    assert (report.coverage, report.end_line, len(review.events), review.last_line) == (coverage, end, count, last), key
    assert (review.blocker.line if review.blocker else None) == blocker, key
    assert (report.feed_count, report.feed_distance_count, report.feed_seconds_count) == (feeds, feeds, feeds), key
    assert (report.rapid_count, report.rapid_chord_count) == (rapids, chords), key
    assert (report.xy_arc_count, report.interpolated_xy_arc_count, report.outside_scope_arc_count) == (arcs, interp, 0), key
    close(report.feed_distance_mm, distance, key)
    close(report.feed_seconds, seconds, key)
    close(report.rapid_chord_mm, chord, key)
    assert report.selected(-1, 1) is None
    if count:
        assert report.selected(count - 1, last + 1) is None


def check_source(report, readings):
    for number, (line, expected) in enumerate(readings.items(), 1):
        check_event(report, number, line, expected)
    assert len(readings) == len(report.review.events)


def check_cycle(report, name, published):
    feeds = []
    events = [(index, event) for index, event in enumerate(report.review.events, 1)
              if event.kind in ("feed", "rapid")]
    for (number, event), (physical_row, reading) in zip(events, published, strict=True):
        check_event(report, number, event.line, reading, visit=event.occurrence, leg=event.leg)
        if reading.kind == "feed":
            feeds.append((number, event.line, event.occurrence, event.leg, physical_row))
    assert len(feeds) == 9
    assert feeds[3] == (22, 33, 1, 3, 42)
    assert feeds[4] == ((25, 33, 2, 2, 45) if name == "B99" else (26, 33, 2, 3, 46))
    check_event(report, 22, 33, Reading("feed", "straight-feed", 50.8, 254., 12.), leg=3)


def refused(action, *, cancellation=False):
    try:
        action()
    except ValueError as exc:
        assert str(exc).strip()
        if cancellation:
            assert "cancel" in str(exc).lower(), str(exc)
    else:
        raise AssertionError("Invalid request was accepted")


def check_scope(pins):
    from qcam_core import mill_blocks, mill_scope, mill_study

    # Accepted source and final line, visible rule, then first excluded operation.
    cases = {
        "explicit": ("B", 44, "Cycles", "G81", "V", 6, b"G64"),
        "xy": ("C", 5, "Arcs", "I/J/K", "H", 20, b"M30"),
        "xy_end": ("H", 20, "End", "M30", "D", 1, b"%"),
        "tplang": ("A", 13, "End", "%", "H", 5, b"G3"),
        "project": ("Bear", 15_163, "Markers", "T1", "H", 5, b"G3"),
        "nominal_xyz": ("V", 4160, "Path control", "G64", "H", 5, b"G3"),
    }
    assert cases.keys() == mill_study.MODES.keys()
    refused(lambda: mill_scope.scope(None))
    for mode, (good, last, key, marker, bad, line, operation) in cases.items():
        title, profile, initial, _ = mill_study.MODES[mode]
        short = mill_scope.scope(mode)
        full = mill_scope.scope(mode, detailed=True)
        rows = dict(full)
        assert full[:len(short)] == short and len(rows) == len(full)
        assert marker in dict(short)[key] and "work offsets" in rows["Excluded"]
        assert all(value in rows["Version"] for value in (title, profile, mill_study.ENGINE))
        assert all(value in rows["Limits"] for value in ("1 MiB", "50,000", "4,096", "100,000"))
        assert "180,000" in rows["Display"] and "1,000,000" in rows["Numbers"]
        accepted = mill_blocks.evaluate(pins[good], revision=1, profile=profile, initial=initial)
        assert accepted.blocker is None and accepted.state.ended and accepted.last_line == last
        if mode == "project":
            assert accepted.rows[3].state.opening and accepted.rows[4].state.spindle[0] == "M3"
            assert accepted.events[4].kind == "rapid"
        stopped = mill_blocks.evaluate(pins[bad], revision=1, profile=profile, initial=initial)
        assert operation in pins[bad].splitlines()[line - 1].upper()
        assert (stopped.blocker.code, stopped.blocker.line, stopped.last_line) == ("unsupported", line, line - 1)
        assert stopped.blocker.reason.startswith(operation.decode("ascii") + " "), stopped.blocker.reason
        assert stopped.state == (stopped.rows[-1].state if stopped.rows else initial)
        assert all(event.line < line for event in stopped.events)

    # The center expression in the public arc must not mask the excluded G2.
    for mode in ("tplang", "project", "nominal_xyz"):
        run = mill_study.build(pins["C"], pins["C"], 1, mode).working
        stopped = run.review
        assert (stopped.blocker.code, stopped.blocker.line, stopped.last_line) == ("unsupported", 4, 3)
        assert stopped.state == stopped.rows[2].state and len(stopped.events) == 3
        assert [segment.index for segment in run.plot.segments] == [2]
        assert stopped.blocker.reason.startswith("G2 "), (mode, stopped.blocker.reason)

    # A budget that runs out inside a repeated block must leave both visits unassessed.
    _, profile, initial, _ = mill_study.MODES["explicit"]
    for limits in (mill_blocks.Limits(max_events=22), mill_blocks.Limits(max_repeats=1)):
        run = mill_blocks.evaluate(pins["B"], revision=1, profile=profile, initial=initial, limits=limits)
        assert (run.blocker.code, run.blocker.line, len(run.rows), len(run.events)) == ("limit", 33, 32, 19)


def check_history(path, raw):
    """Walk physical blocks in order, then revisit every event in reverse."""
    from qcam_core.mill_stops import Playback

    review, plot = path.review, path.plot
    assert plot is not None and not path.issue
    playback = Playback(review, raw, revision=review.revision)
    physical = raw.splitlines(keepends=True)
    offset = index = 0
    point = review.initial.position_mm
    for number, row in enumerate(review.rows, 1):
        line = physical[number - 1]
        assert (row.line, row.start, row.stop) == (number, offset, offset + len(line.rstrip(b"\r\n")))
        offset += len(line)
        assert row.first_event == index and path.index_at(number) == (index if row.event_count else None)
        for _ in range(row.event_count):
            event = review.events[index]
            assert event.line == number
            if event.end_mm is not None:
                assert point == event.start_mm
                point = event.end_mm
            index += 1
        assert row.state.position_mm == point
    assert index == len(review.events)
    identities = [(event.line, event.occurrence, event.leg) for event in review.events]
    assert identities == sorted(set(identities))
    for index in reversed(range(len(identities))):
        stop = playback.at(index)
        assert (stop.index, stop.line, stop.occurrence, stop.leg) == (index, *identities[index])
    playback.close()

    moves = ((i, event) for i, event in enumerate(review.events) if event.end_mm is not None)
    for segment, (index, event) in zip(plot.segments, moves, strict=True):
        assert (segment.index, segment.kind) == (index, event.kind)
        assert segment.points[-1] == event.end_mm
        if event.start_mm is None:
            assert segment.points == (event.end_mm,)
        elif event.arc:
            assert len(segment.points) > 2 and segment.points[0] == event.start_mm
        else:
            assert segment.points == (event.start_mm, event.end_mm)


def check_capture_identity(pins):
    from qcam_core import mill_blocks, mill_project, mill_replay, mill_source, mill_stops, mill_study

    session = mill_source.Session.restore(pins["B"], pins["B"])

    def capture(study, record):
        return mill_replay.capture(session, study, record, "working", 21, 33, "path")

    paired = mill_study.build(pins["B"], pins["B"], session.revision, "explicit", record=pins["B record"])
    other = mill_study.build(pins["E"], pins["E"], session.revision, "explicit", record=pins["E record"])
    unpaired = mill_study.build(pins["B"], pins["B"], session.revision, "explicit")
    a, b = paired.working.review, other.working.review
    # Both cycles reach event 22 on L33, visit 1, leg 3 in different planes.
    for review, plane in ((a, "G17"), (b, "G18")):
        event = review.events[21]
        assert (event.line, event.occurrence, event.leg, review.rows[32].state.plane) == (33, 1, 3, plane)
    assert paired.key != other.key and a.events[21].end_mm != b.events[21].end_mm
    assert unpaired.key != paired.key and unpaired.working.review == a
    saved = capture(paired, pins["B record"])
    refused(lambda: mill_stops.Playback(b, pins["B"], revision=session.revision))
    refused(lambda: capture(other, pins["E record"]))
    for owner, record in ((paired, pins["E record"]), (paired, None), (unpaired, pins["B record"])):
        try:
            capture(owner, record)
        except mill_project.ProjectError as exc:
            assert "record" in str(exc).casefold()
        else:
            raise AssertionError("A different record was accepted for event 22")
    assert capture(paired, pins["B record"]) == saved
    restored, study, cursor = mill_replay.resume(saved)
    assert restored.original.data == pins["B"] and study.key == paired.key and cursor == (21, 33)
    assert study.working.review.events == a.events and study.working.plot == paired.working.plot
    refused(lambda: capture(study, pins["B record"]))  # Same bytes, different live revision.

    assert mill_replay.resume(capture(unpaired, None))[2] == (21, 33)
    # An unsupported first block still permits review of its real published motions.
    stopped = mill_source.Session.restore(pins["D"], pins["D"])
    blocked = mill_study.build(pins["D"], pins["D"], stopped.revision, "explicit", record=pins["D record"])
    assert not blocked.working.review.events and blocked.working.review.blocker.line == 1
    for page, cursor in (("working", (-1, 1)), ("record", (0, 1))):
        saved = mill_replay.capture(stopped, blocked, pins["D record"], page, *cursor, "path")
        assert mill_replay.resume(saved)[2] == cursor

    # Hold source and revision fixed. B changes only initial assumptions, H only profile.
    for name, before, after in (("B", "explicit", "xy"), ("H", "xy", "xy_end")):
        raw = pins[name]
        old, new = (mill_study.build(raw, raw, 1, mode).working.review for mode in (before, after))
        assert old.events and old.events == new.events[:len(old.events)]
        assert (old.profile == new.profile, old.initial == new.initial) == (name == "B", name == "H")
        refused(lambda: mill_blocks.require_current(old, raw, revision=new.revision, profile=new.profile,
                                                   initial=new.initial, limits=new.limits))


def history_snapshot(pins):
    from qcam_core import mill_study

    result = {}
    for name, mode in CASES:
        raw = pins[name]
        study = mill_study.build(raw, raw, 1, mode, record=pins.get(f"{name} record"))
        assert study.original is study.working
        check_history(study.working, raw)
        # Includes the initial state, limits, all ordered rows, events and every sampled point.
        data = json.dumps(asdict(study.working), sort_keys=True, separators=(",", ":"), allow_nan=False)
        result[f"{name}/{mode}"] = (study.key, sha256(data.encode("ascii")).hexdigest())
    check_capture_identity(pins)
    assert not any(name.startswith(("PySide6", "qcam_native")) for name in sys.modules)
    return result


def repeat_history(public, candidates):
    def engine():
        return {path.name: sha256(path.read_bytes()).digest() for path in (ROOT / "qcam_core").glob("mill_*.py")}

    before = engine()
    command = [sys.executable, "-IB", Path(__file__).resolve(), public, candidates, "--history"]
    first, second = (json.loads(subprocess.check_output(command, stdin=subprocess.DEVNULL, timeout=15))
                     for _ in range(2))
    assert before == engine(), "The Mill engine changed during the repeat"
    assert len(first) == len(CASES) and first.keys() == second.keys()
    for key in first:
        assert first[key] == second[key], ("Different event history", key, first[key], second[key])
    print("PASS Mill event and drawing history in two fresh processes", len(first), "studies")


def with_event(review, number, **changes):
    index = number - 1
    return replace(review, events=(*review.events[:index], replace(review.events[index], **changes),
                                   *review.events[index + 1:]))


def check_refusals(measure, a, b, c, report):
    for index, line in ((True, 1), (1.0, 1), (None, 1), (-2, 1), (13, 1),
                        (0, True), (0, 1.0), (0, "1"), (0, 0), (-1, -1)):
        refused(lambda: report.selected(index, line))
    first = a.rows[0]
    cycles = b.events[25]
    for suspect in (
        None, object(), a.events,
        replace(a, rows=list(a.rows)),
        replace(a, events=list(a.events)),
        replace(a, rows=(replace(first, line=True), *a.rows[1:])),
        replace(a, rows=(replace(first, first_event=1), *a.rows[1:])),
        replace(a, rows=(replace(first, event_count=-1), *a.rows[1:])),
        replace(a, events=a.events[:-1]),
        replace(a, limits=replace(a.limits, max_events=12)),
        replace(a, limits=replace(a.limits, max_lines=12)),
        replace(a, rows=(first,) * 50_001, limits=replace(a.limits, max_lines=50_001)),
        replace(a, events=(a.events[0],) * 100_001, limits=replace(a.limits, max_events=100_001)),
        with_event(a, 6, line=7),
        with_event(b, 26, occurrence=cycles.occurrence + 1),
        with_event(b, 26, leg=cycles.leg + 1),
        with_event(a, 6, kind="unknown"),
        with_event(a, 6, end_mm=None),
        with_event(a, 6, end_mm=(0, 0)),
        with_event(a, 6, end_mm=(0, float("nan"), 0)),
        with_event(a, 6, start_mm=(0, 0, True)),
        with_event(a, 6, feed_mm_min=None),
        with_event(a, 6, feed_mm_min=0.),
        with_event(a, 6, feed_mm_min=float("inf")),
        with_event(a, 3, feed_mm_min=400.),
        with_event(c, 4, arc=None),
        with_event(c, 4, arc=replace(c.events[3].arc, turns=1)),
        with_event(c, 4, arc=replace(c.events[3].arc, plane="G18")),
    ):
        refused(lambda: measure(suspect))


def check_cancellation(measure, bear, a, cancelled_review):
    calls = 0

    def keep_going():
        nonlocal calls
        calls += 1
        return False

    report = measure(bear, cancelled=keep_going)
    checkpoints = (len(bear.rows) + len(bear.events) + 255) // 256 + 1
    assert calls >= checkpoints, (calls, checkpoints)
    assert report.review is bear and report.coverage == "ended" and report.end_line == 15_163
    check_event(report, 5, 5, Reading("rapid", "unknown-start"))
    for number in (15_161, 15_162):
        check_event(report, number, number, Reading("rapid", "rapid-chord", 0.))
    assert report.rapid_chord_count == report.rapid_count - 1

    for stop in (1, calls // 2, calls):
        visited = 0

        def cancel_at_checkpoint():
            nonlocal visited
            visited += 1
            return visited == stop

        refused(lambda: measure(bear, cancelled=cancel_at_checkpoint), cancellation=True)
        assert visited == stop

    def broken_callback():
        raise RuntimeError("cancel source is unavailable")

    for callback in (False, lambda: 0, lambda: None, broken_callback):
        refused(lambda: measure(a, cancelled=callback))
    assert cancelled_review.blocker.code == "cancelled"
    refused(lambda: measure(cancelled_review), cancellation=True)
    assert measure(bear) == report


def check_injected(measure, a, c_prefix, h, z):
    # Structural copies only. These exercise metrics guards for values and
    # arc types absent from the public originals.
    tiny_rate = float.fromhex("0x0.0000000000001p-1022")
    event_overflow = measure(with_event(a, 6, feed_mm_min=tiny_rate))
    check_event(event_overflow, 6, 6, Reading("feed", "straight-feed", 8., tiny_rate))
    assert event_overflow.feed_distance_count == 5 and event_overflow.feed_seconds_count == 4
    close(event_overflow.feed_distance_mm, 48., "one equivalent overflowed")
    close(event_overflow.feed_seconds, 6., "finite equivalents survive")

    finite_terms = with_event(with_event(a, 6, feed_mm_min=4e-306), 7, feed_mm_min=5e-306)
    subtotal_overflow = measure(finite_terms)
    assert subtotal_overflow.feed_seconds is None and subtotal_overflow.feed_seconds_count == 5
    close(subtotal_overflow.selected(5, 6).feed_seconds, 1.2e308, "finite term before overflow")
    close(subtotal_overflow.selected(6, 7).feed_seconds, 1.2e308, "finite term causing subtotal overflow")

    scale = 1.4e307

    def scaled(point):
        return None if point is None else tuple(axis * scale for axis in point)

    def scaled_state(state):
        return replace(state, position_mm=scaled(state.position_mm))

    expanded = replace(a, initial=scaled_state(a.initial), state=scaled_state(a.state),
                       rows=tuple(replace(row, state=scaled_state(row.state)) for row in a.rows),
                       events=tuple(replace(event, start_mm=scaled(event.start_mm), end_mm=scaled(event.end_mm))
                                    for event in a.events))
    large = measure(expanded)
    assert large.feed_distance_mm is large.rapid_chord_mm is None
    assert (large.feed_distance_count, large.feed_seconds_count, large.rapid_chord_count) == (5, 5, 3)
    close(large.feed_seconds, 7.2 * scale, "finite equivalent series despite overflowing lengths")

    event = c_prefix.events[3]
    for endpoint, arc in (
        (event.start_mm, event.arc),
        (event.end_mm, replace(event.arc, turns=-2)),
        ((*event.end_mm[:2], z), event.arc),
        (event.end_mm, replace(event.arc, plane="G18", center_uv=event.arc.center_uv[::-1])),
    ):
        state = replace(c_prefix.rows[-1].state, position_mm=endpoint, plane=arc.plane)
        changed = with_event(c_prefix, 4, end_mm=endpoint, arc=arc)
        changed = replace(changed, state=state, rows=(*changed.rows[:-1], replace(changed.rows[-1], state=state)))
        outside = measure(changed)
        assert (outside.feed_count, outside.feed_distance_count, outside.feed_seconds_count,
                outside.xy_arc_count, outside.outside_scope_arc_count) == (1, 0, 0, 0, 1)
        assert outside.feed_distance_mm is outside.feed_seconds is None
        check_event(outside, 4, 4, Reading("arc", "outside-arc-scope", rate=1.))

    near_circle = replace(event.arc, center_uv=(nextafter(25., 0.), 0.))
    near_report = measure(with_event(c_prefix, 4, arc=near_circle))
    close(near_report.feed_distance_mm, 25 * pi, "nearly equal radii")
    assert near_report.interpolated_xy_arc_count == 1

    zero = with_event(c_prefix, 4, kind="feed", end_mm=event.start_mm, arc=None)
    state = replace(c_prefix.state, position_mm=event.start_mm, motion="G1")
    zero = replace(zero, state=state, rows=(*zero.rows[:-1], replace(zero.rows[-1], state=state)))
    stationary = measure(zero)
    check_event(stationary, 4, 4, Reading("feed", "straight-feed", 0., 1., 0.))
    assert stationary.feed_distance_count == stationary.feed_seconds_count == 1
    assert stationary.feed_distance_mm == stationary.feed_seconds == 0.

    opening = h.events[1]
    rate = h.events[2].feed_mm_min
    assert opening.start_mm is None
    unknown = with_event(h, 2, kind="feed", feed_mm_min=rate)
    row = unknown.rows[1]
    state = replace(row.state, motion="G1", feed_mm_min=rate)
    unknown = replace(unknown, rows=(unknown.rows[0], replace(row, state=state), *unknown.rows[2:]))
    missing = measure(unknown)
    check_event(missing, 2, 2, Reading("feed", "unknown-start", rate=120_000.))
    assert (missing.feed_count, missing.feed_distance_count, missing.feed_seconds_count) == (18, 17, 17)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("public_mill", type=Path)
    parser.add_argument("arc_candidates", type=Path)
    parser.add_argument("--history", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    pins = pinned(args.public_mill, args.arc_candidates)
    try:
        if args.history:
            sys.path.insert(0, str(ROOT))
            print(json.dumps(history_snapshot(pins)))
            return
        repeat_history(args.public_mill, args.arc_candidates)
        source = {name: source_readings(pins[name], name) for name in ("A", "R", "C", "H", "J")}
        legacy = source_readings(pins["H"], "H", legacy=True)
        cycles = {name: tuple(record_readings(pins[f"{name} record"])) for name in ("B", "B99", "E")}

        sys.path.insert(0, str(ROOT))
        from qcam_core import mill_blocks, mill_metrics, mill_plot, mill_study
        measure = mill_metrics.measure
        check_scope(pins)

        reviews, reports = {}, {}
        for key in CASES:
            name, mode = key
            raw = pins[name]
            study = mill_study.build(raw, raw, 1, mode, record=pins.get(f"{name} record"))
            review = reviews[key] = study.original.review
            report = reports[key] = measure(review)
            check_report(report, review, key)
            assert study.working.review is review
            if name in source:
                check_source(report, legacy if key == ("H", "xy") else source[name])
            elif name in cycles:
                check_cycle(report, name, cycles[name])
            elif name == "D":
                assert study.reference.motions and not study.alignment.rows
                assert report.selected(-1, len(raw.splitlines())) is None

        a, r = (reports[key, "tplang"] for key in ("A", "R"))
        check_event(a, 4, 4, Reading("rapid", "rapid-chord", sqrt(2)))
        check_event(a, 5, 5, Reading("state", "non-motion"))
        check_event(a, 6, 6, Reading("feed", "straight-feed", 8., 400., 1.2))
        check_event(a, 10, 10, Reading("feed", "straight-feed", 10., 400., 1.5))
        check_event(a, 13, 13, Reading("end", "non-motion"))
        for number, line in ((25, 29), (256, 293)):
            check_event(r, number, line, Reading("rapid", "rapid-chord", 1.281231918168604))
        assert pins["R"].splitlines()[11].startswith(b"(angle=")
        assert r.selected(9, 11) is not None and r.selected(9, 12) is None
        assert reports["H", "xy"].selected(18, 19) is not None
        assert reports["H", "xy"].selected(18, 20) is None
        assert reports["H", "xy"].selected(-1, 20) is None
        for number in (7, 9):
            check_event(reports["J", "xy"], number, number, Reading("arc", "xy-arc", 5 * pi, 250., 1.2 * pi))

        raw_c = pins["C"]
        c = reviews["C", "xy"]
        without_record = mill_study.build(raw_c, raw_c, 1, "xy")
        assert without_record.original.review == c
        assert measure(without_record.original.review) == reports["C", "xy"]
        finer = mill_plot.sketch(c.events, tolerance_mm=.0002)
        assert finer != without_record.original.plot
        for plot in (None, finer):
            with patch.object(mill_study, "sketch", return_value=plot):
                altered = mill_study.build(raw_c, raw_c, 1, "xy")
            assert altered.original.plot is plot and altered.reference is None
            assert measure(altered.original.review) == reports["C", "xy"]

        a_review, b_review = reviews["A", "tplang"], reviews["B", "explicit"]
        check_refusals(measure, a_review, b_review, c, a)
        bear_raw = pins["Bear"]
        bear = mill_study.build(bear_raw, bear_raw, 1, "project").original.review
        assert len(bear.rows) == len(bear.events) == 15_163
        assert pins["Bear"].splitlines()[-4:] == [b"G0X0.000Y0.000Z20.000", b"G0Z20.000",
                                                 b"G0X0.000Y0.000", b"M30"]
        cancelled = mill_blocks.evaluate(pins["A"], revision=1, profile=a_review.profile,
                                         initial=a_review.initial, cancelled=lambda: True)
        check_cancellation(measure, bear, a_review, cancelled)
        # Inject a blocker after an assessed end marker without changing A's bytes.
        after_end = mill_blocks.Blocker(14, "after_end", "Test blocker following the end marker.")
        stopped_after_end = measure(replace(a_review, blocker=after_end))
        assert stopped_after_end.coverage == "stopped" and stopped_after_end.end_line == 13
        close(stopped_after_end.feed_distance_mm, 48., "stopped after end marker")
        prefix = mill_blocks.evaluate(raw_c, revision=1, profile=c.profile, initial=c.initial,
                                      limits=replace(c.limits, max_lines=4))
        stopped = measure(prefix)
        assert stopped.coverage == "stopped" and stopped.end_line is None
        assert stopped.review.last_line == 4 and stopped.review.blocker.line == 5
        assert stopped.selected(3, 5) is None
        close(stopped.feed_distance_mm, reports["C", "xy"].feed_distance_mm, "limited C prefix")
        h = reviews["H", "xy"]
        z = reviews["J", "xy"].events[1].end_mm[2]
        check_injected(measure, a_review, prefix, h, z)
    finally:
        assert pinned(args.public_mill, args.arc_candidates) == pins
    assert not any(name == "PySide6" or name.startswith("PySide6.") for name in sys.modules)
    print("PASS Mill path metrics")


if __name__ == "__main__":
    main()

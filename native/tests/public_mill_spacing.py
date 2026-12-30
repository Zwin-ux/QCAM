"""Verify comparison of complete rapid lists on two grids of pinned public programs."""
import argparse
from dataclasses import fields, is_dataclass, replace
from decimal import Decimal
import gc
from math import isclose
from pathlib import Path
import sys
from time import perf_counter
import tracemalloc
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import public_mill_rapid as n44
import public_mill_rapids as n45

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from qcam_core import mill_local_stock as local, mill_material, mill_rapid as rapid, mill_rapids as rapids
from qcam_core import mill_replay, mill_source, mill_study

KINDS = ("empty", "above", "near", "below", "edge")
ZERO = (0, 0, 0, 0, 0)
ROTATE_PAIRS = {
    (125, 250): (2, 78, (), "3d3a9ef00ed01bedff68e50e343f5b5e59c80e2986a56e437b09c9eb6d515754"),
    (125, 500): (8, 72, (25,), "d21f4bc8f99c34230f8de7f81c1341e3df35c53087f6462b4f13a70c28f1195b"),
    (125, 1000): (15, 65, (18,), "e0c86930ae8a24c9990185833ef639854622b6b87a66be693417b2de3b15f845"),
    (250, 500): (6, 74, (25,), "a84fef477c3039996bbc31ad87d5d715e2c0b1a91c8a65ec3d1040c29b20fbf3"),
    (250, 1000): (13, 67, (18,), "75ba5cc7325160297178e310ad80ef7f9a27fa5366e0d360ea98d23f27c539f8"),
    (500, 1000): (11, 69, (18, 25), "600f1036fe0cda1e5a0be67acd2783bb9cd9666c086ca638da91dcd2d439d26a"),
}
ROTATE_CHANGED = (17, 18, 25, 31, 94, 95, 186, 192, 262, 263, 269)
COVERAGE_CHANGED = (31, 32, 60, 66, 220, 221, 249, 255)


def difference(left, right):
    return tuple(kind for kind, a, b in zip(KINDS, left, right, strict=True) if a and not b)


def mask(kinds):
    return sum(1 << KINDS.index(kind) for kind in kinds)


def frozen_rotate(raw):
    """Calculate both directions from the N44 decimal geometry, before loading N46."""
    per_pitch = n45.frozen_rotate(raw)
    pairs = {}
    for (current, other), (changed, counts_only, below, digest) in ROTATE_PAIRS.items():
        rows = []
        for a, b in zip(per_pitch[current], per_pitch[other], strict=True):
            assert a[:4] == b[:4]
            left, right = a[4:9], b[4:9]
            rows.append((*a[:4], *left, *right,
                         mask(difference(left, right)), mask(difference(right, left))))
        assert n45.fingerprint(rows) == digest
        assert sum(bool(row[-2] | row[-1]) for row in rows) == changed
        assert sum(row[4:9] != row[9:14] and not (row[-2] | row[-1])
                   for row in rows) == counts_only
        assert tuple(row[0] for row in rows if (row[-2] | row[-1]) & 8) == below
        pairs[current, other] = tuple(rows)
        pairs[other, current] = tuple((*row[:4], *row[9:14], *row[4:9], row[-1], row[-2])
                                      for row in rows)
    return pairs


def frozen_cycles(pins):
    """Count centers strictly inside the two vertical returns at line 33 in each original."""
    for name in ("B", "B99"):
        assert pins[name].splitlines()[31:33] == [
            b"g90 g0 x10 y0 z2", b"g91 g81 x1 y1 z-2 r-1 l2"]
    inch = Decimal("25.4")
    counts = {}
    for pitch in (500, 1000):
        step = Decimal(pitch) / 1000
        offset = step / 2
        xs = [Decimal("274.4") + offset + step * i for i in range(int(36 / step))]
        ys = [Decimal("20.4") + offset + step * i for i in range(int(36 / step))]
        totals = []
        for visit in (1, 2):
            x, y = (10 + visit) * inch, visit * inch
            distances = [(sx - x) ** 2 + (sy - y) ** 2 for sx in xs for sy in ys]
            assert min(abs(distance - 1) for distance in distances) > Decimal("1e-8")
            totals.append(sum(distance < 1 for distance in distances))
        counts[pitch] = tuple(totals)
    assert counts == {500: (12, 13), 1000: (4, 3)}
    return counts


def active(study, raw, setup, *, source=None):
    source = raw if source is None else source
    preview = local.solve(study, source, raw, setup)
    base = rapids.summarize(study, preview, source=source, working=raw)
    return preview, base


def evaluate(compare, base, raw, pitch, *, source=None, cancelled=None):
    return compare(base.study, base.preview, base, pitch, source=raw if source is None else source,
                   working=raw, cancelled=cancelled)


def verify_result(result, base, pitch):
    assert result.current is base
    assert result.other_setup == replace(base.preview.setup, pitch=pitch)
    assert type(result.other_work) is int and 0 <= result.other_work <= 4_000_000
    assert type(result.rows) is tuple and len(result.rows) == len(base.rows)
    columns, grid_rows = result.other_setup.grid
    for entry, row in zip(result.rows, base.rows, strict=True):
        assert entry.current is row, n45.identity(row)
        if row.status == "assessed":
            other = entry.other
            assert type(other) is tuple and len(other) == 5
            assert all(type(count) is int and count >= 0 for count in other)
            assert sum(other) <= columns * grid_rows
            current = n45.counts(row)
            only_current, only_other = difference(current, other), difference(other, current)
            status = "changed" if only_current or only_other else "counts_only" if current != other else "same"
            coverage = (current == ZERO) != (other == ZERO)
        else:
            assert entry.other is None
            only_current, only_other, status, coverage = (), (), "unassessed", False
        assert (entry.only_current, entry.only_other, entry.status) == (only_current, only_other, status), row
        assert entry.below_changed is ("below" in only_current + only_other), row
        assert entry.edge_changed is ("edge" in only_current + only_other), row
        assert entry.coverage_changed is coverage, row
    statuses = ("changed", "counts_only", "same", "unassessed")
    flags = ("below_changed", "edge_changed", "coverage_changed")
    for key in statuses + flags:
        value = getattr(result, key)
        expected = (sum(entry.status == key for entry in result.rows) if key in statuses
                    else sum(getattr(entry, key) for entry in result.rows))
        assert type(value) is int and value == expected, (key, value, expected)
    assert sum(getattr(result, key) for key in statuses) == len(base.rows)
    return result


def event_map(result):
    return {entry.current.index + 1: entry for entry in result.rows}


def rotate_rows(result):
    return tuple((entry.current.index + 1, *n45.identity(entry.current)[1:],
                  *n45.counts(entry.current), *entry.other,
                  mask(entry.only_current), mask(entry.only_other))
                 for entry in result.rows)


def active_state(base, cursor, keys):
    removal = base.preview.removal
    buffers = (removal.offsets, removal.volumes, removal.feed_extents, removal.ids,
               removal.before, removal.after)
    return (tuple(id(buffer) for buffer in buffers), n44.ledger_state(base.study, removal, keys),
            n44.cursor_state(cursor))


def check_rotate(compare, raw, oracle):
    session = mill_source.Session.restore(raw, raw)
    study = mill_study.build(raw, raw, session.revision, "tplang")
    setup = local.Setup((-2, -2, -1), (52, 28, 1), 2, 125)
    saved = n44.stored(session, study, 25)
    for current in (125, 250, 500, 1000):
        preview, base = active(study, raw, replace(setup, pitch=current))
        cursor = preview.removal.cursor()
        cursor.seek(249)
        keys = n45.R_KEYS if current == 125 else (0, preview.removal.columns * preview.removal.rows - 1)
        state = active_state(base, cursor, keys)
        for pitch in (125, 250, 500, 1000):
            if current == pitch:
                continue
            result = verify_result(evaluate(compare, base, raw, pitch), base, pitch)
            assert rotate_rows(result) == oracle[current, pitch], (current, pitch)
            assert active_state(base, cursor, keys) == state
            assert n44.stored(session, study, 25) == saved
            if (current, pitch) == (500, 1000):
                assert (preview.setup.grid, result.other_setup.grid) == ((108, 60), (54, 30))
                assert (result.changed, result.counts_only, result.below_changed) == (11, 69, 2)
                rows = event_map(result)
                assert tuple(number for number, row in rows.items() if row.status == "changed") == ROTATE_CHANGED
                assert (rows[18].current.line, n45.counts(rows[18].current), rows[18].other) == (
                    21, (2, 18, 0, 3, 0), (0, 6, 0, 0, 0))
                assert (rows[25].current.line, n45.counts(rows[25].current), rows[25].other) == (
                    29, (0, 21, 0, 0, 0), (0, 6, 0, 1, 0))
                assert (rows[263].current.below, rows[263].other[3], rows[263].below_changed,
                        rows[263].only_current, rows[263].only_other) == (7, 2, False, ("empty",), ())
                assert base.with_below == sum(entry.other[3] > 0 for entry in result.rows) == 7
                n44.frozen(result, "other_work", -1)
                n44.frozen(rows[18], "status", "same")
                for obj in (result, rows[18]):
                    assert len(repr(obj)) < 2048
                    assert all(name not in repr(obj) for name in ("Study(", "Preview(", "Removal("))
            if (current, pitch) == (125, 250):
                rows = event_map(result)
                assert tuple(number for number, row in rows.items() if row.status == "changed") == (24, 80)
                assert rows[24].only_current == ("near",) and rows[80].only_current == ("empty",)
                assert base.with_below == sum(entry.other[3] > 0 for entry in result.rows) == 8

    setup = local.Setup((0, 0, -4), (12, 12, 0), 2, 500)
    for current, pitch, outside in ((500, 125, (22, 14)), (125, 500, (14, 22))):
        _, base = active(study, raw, replace(setup, pitch=current))
        result = verify_result(evaluate(compare, base, raw, pitch), base, pitch)
        assert (result.changed, result.counts_only, result.same, result.unassessed) == (11, 55, 14, 0)
        assert (base.outside, sum(entry.other == ZERO for entry in result.rows)) == outside
        assert tuple(entry.current.index + 1 for entry in result.rows if entry.coverage_changed) == COVERAGE_CHANGED
        assert base.with_below == sum(entry.other[3] > 0 for entry in result.rows) == 0


def check_cycles(compare, pins, disk_counts):
    setup = local.Setup((274.4, 20.4, -5), (310.4, 56.4, 0), 2, 500)
    for name, second, leg, row_count in (("B", 27, 4, 7), ("B99", 26, 3, 6)):
        raw = pins[name]
        outputs = {}
        for record in (None, pins[f"{name} record"]):
            study = mill_study.build(raw, raw, 1, "explicit", record=record)
            for current, pitch in ((500, 1000), (1000, 500)):
                preview, base = active(study, raw, replace(setup, pitch=current))
                result = verify_result(evaluate(compare, base, raw, pitch), base, pitch)
                assert (result.changed, result.counts_only, result.same, result.unassessed) == (0, row_count, 21, 1)
                assert all(entry.other == ZERO for entry in result.rows if entry.status == "same")
                rows = event_map(result)
                unknown = rows[6]
                assert unknown.current.status == "unknown" and unknown.other is None
                assert mill_replay.position(study, "working", unknown.current.line, 5) == (5, 10)
                cursor = preview.removal.cursor()
                n44.refuse(lambda: n44.capture_at(rapid, study, preview, cursor, 6, raw),
                           "unassessed rapid detail", reason="start position unknown")
                for event, visit, event_leg in ((23, 1, 4), (second, 2, leg), (23, 1, 4)):
                    entry = rows[event]
                    assert n45.identity(entry.current) == (event - 1, 33, visit, event_leg)
                    assert mill_replay.position(study, "working", 33, event - 1) == (event - 1, 33)
                    assert n45.counts(entry.current) == (disk_counts[current][visit - 1], 0, 0, 0, 0)
                    assert entry.other == (disk_counts[pitch][visit - 1], 0, 0, 0, 0)
                    detail = n44.compare_at(rapid, study, preview, cursor, event, raw)
                    assert n45.counts(detail) == n45.counts(entry.current)
                    if name == "B" and record is not None:
                        assert study.alignment.rows[event - 1] == (43 if visit == 1 else 47)
                if record is None:
                    outputs[current] = result.rows
                else:
                    assert result.rows == outputs[current]


def check_square(compare, pins):
    raw = pins["A"]
    study = mill_study.build(raw, raw, 1, "tplang")
    setup = local.Setup((0, 0, -4), (12, 12, 0), 2, 500)
    expected = {500: ((0, 0, 3, 0, 0), (0, 13, 0, 0, 0), (0, 0, 12, 0, 0)),
                1000: ((0, 0, 1, 0, 0), (0, 4, 0, 0, 0), (0, 0, 4, 0, 0))}
    for current, pitch in ((500, 1000), (1000, 500)):
        _, base = active(study, raw, replace(setup, pitch=current))
        result = verify_result(evaluate(compare, base, raw, pitch), base, pitch)
        assert tuple(event_map(result)) == (3, 4, 11)
        assert tuple(n45.counts(row) for row in base.rows) == expected[current]
        assert tuple(entry.other for entry in result.rows) == expected[pitch]
        assert (result.changed, result.counts_only, result.same, result.unassessed) == (0, 3, 0, 0)

    revised = mill_study.build(pins["R"], raw, 2, "tplang")
    assert revised.original.review is not revised.working.review
    _, base = active(revised, raw, setup, source=pins["R"])
    result = verify_result(evaluate(compare, base, raw, 1000, source=pins["R"]), base, 1000)
    assert tuple(entry.other for entry in result.rows) == expected[1000]
    n44.refuse(lambda: evaluate(compare, base, raw, 1000), "original replaced by the Working copy")

    off_path = local.Setup((40, 40, -4), (52.25, 52.5, 0), 2, 1000)
    preview, base = active(study, raw, off_path)
    result = verify_result(evaluate(compare, base, raw, 500), base, 500)
    assert (preview.setup.grid, result.other_setup.grid) == ((13, 13), (25, 25))
    assert (preview.removal.pitch_x, preview.removal.pitch_y) == (12.25 / 13, 12.5 / 13)
    steps = tuple(span / size for span, size in zip(result.other_setup.spans[:2],
                                                   result.other_setup.grid, strict=True))
    assert all(isclose(step, expected, rel_tol=0, abs_tol=1e-12)
               for step, expected in zip(steps, (.49, .5), strict=True))
    assert result.same == 3 and all(entry.current.count == 0 and entry.other == ZERO for entry in result.rows)


def check_path_boundaries(compare, pins):
    for name, mode, event, lo, hi in (
        ("C", "xy", 3, (-2, -2, -1), (52, 28, 1)),
        ("H", "xy_end", 2, (53, -65, -5), (65, -53, 1)),
    ):
        raw = pins[name]
        study = mill_study.build(raw, raw, 1, mode, record=pins.get(f"{name} record"))
        for current, pitch in ((500, 1000), (1000, 500)):
            setup = local.Setup(lo, hi, 2, current, interpolate_xy=True)
            preview, base = active(study, raw, setup)
            result = verify_result(evaluate(compare, base, raw, pitch), base, pitch)
            assert preview.setup.interpolate_xy and result.other_setup.interpolate_xy
            assert (result.changed, result.counts_only, result.same, result.unassessed, result.other_work) == (
                0, 0, 0, 1, 0)
            assert tuple(event_map(result)) == (event,)
            assert result.rows[0].current.status == "unknown"
            assert result.rows[0].other is None

    stock = local.Setup((0, 0, -4), (12, 12, 0), 2, 500)
    raw = pins["A"]
    study = mill_study.build(raw, raw, 1, "tplang")
    preview, base = active(study, raw, stock)
    for name, mode in (("J", "xy"), ("H", "xy"), ("G18", "explicit"), ("G19", "explicit")):
        blocked_raw = pins[name]
        blocked = mill_study.build(blocked_raw, blocked_raw, 1, mode)
        n44.refuse(lambda: compare(blocked, preview, base, 1000, source=blocked_raw, working=blocked_raw), name)
    paired_raw = pins["F"]
    paired = mill_study.build(paired_raw, paired_raw, 1, "tplang", material=pins["F stock"])
    assert paired.coverage is not None
    n44.refuse(lambda: compare(paired, paired.removal, base, 1000, source=paired_raw, working=paired_raw),
               "paired ledger in place of a local Working preview")
    with_record_raw = pins["B"]
    with_record = mill_study.build(with_record_raw, with_record_raw, 1, "explicit", record=pins["B record"])
    n44.refuse(lambda: compare(with_record, with_record.alignment, base, 1000, source=with_record_raw,
                               working=with_record_raw), "Published record in place of a preview")
    n44.refuse(lambda: compare(paired, paired.coverage, base, 1000, source=paired_raw, working=paired_raw),
               "Coverage in place of a preview")


def unexpected_work(*args, **kwargs):
    raise AssertionError("This request must finish without running a new solve, scan, or one-event review")


def check_requests(compare, pins):
    raw = pins["B"]
    study = mill_study.build(raw, raw, 1, "explicit")
    preview, base = active(study, raw, local.Setup((274.4, 20.4, -5), (310.4, 56.4, 0), 2, 500))
    rebuilt = mill_study.build(raw, raw, 1, "explicit")
    assert rebuilt.key == study.key and rebuilt.working.review is not study.working.review
    fresh, _ = active(study, raw, preview.setup)
    assert fresh.setup == preview.setup and fresh.setup is not preview.setup
    assert fresh.removal == preview.removal and fresh.removal is not preview.removal

    def attempt(run=study, stock=preview, summary=base, pitch=1000, *, source=raw, working=raw, cancelled=None):
        return compare(run, stock, summary, pitch, source=source, working=working, cancelled=cancelled)

    def row_edit(index, /, **metadata):
        return n45.replace_at(base.rows, index, replace(base.rows[index], **metadata))

    visit_index = next(i for i, row in enumerate(base.rows) if row.index == 26)
    unknown_index = next(i for i, row in enumerate(base.rows) if row.index == 5)
    cell_count = preview.removal.columns * preview.removal.rows
    bad_rows = (
        ("empty", ()), ("truncated", base.rows[:-1]), ("reordered", base.rows[::-1]),
        ("duplicate", base.rows[:-1] + (base.rows[-2],)), ("mutable", list(base.rows)),
        ("bool index", row_edit(0, index=True)), ("bool occurrence", row_edit(0, occurrence=True)),
        ("wrong line", row_edit(visit_index, line=32)), ("wrong visit", row_edit(visit_index, occurrence=1)),
        ("wrong leg", row_edit(visit_index, leg=3)),
        ("wrong unknown status", row_edit(unknown_index, status="stationary")),
        ("counts on unknown", row_edit(unknown_index, edge=0)),
        ("assessed as unknown", row_edit(visit_index, status="unknown")),
        ("negative count", row_edit(visit_index, above=-1)),
        ("bool count", row_edit(visit_index, below=False)),
        ("noninteger count", row_edit(visit_index, edge=0.0)),
        ("too many counted centers", row_edit(visit_index, empty=cell_count, above=1)),
        ("focus missing", row_edit(visit_index, focus_key=None)),
        ("focus outside grid", row_edit(visit_index, focus_key=cell_count)),
        ("focus for zero", row_edit(visit_index, empty=0)),
    )
    assert base.rows[visit_index].count == 13
    assert verify_result(attempt(), base, 1000).unassessed == 1
    with patch.object(local, "solve", unexpected_work), patch.object(rapids, "summarize", unexpected_work):
        for pitch in (False, True, 0, -125, 125.0, 1000.0, Decimal(1000), "1000", None, 375, 500):
            n44.refuse(lambda: attempt(pitch=pitch), f"invalid other pitch {pitch!r}")
        for label, invalid_run in (
            ("independently rebuilt equal study", rebuilt),
            ("wrong revision", mill_study.build(raw, raw, 2, "explicit")),
            ("wrong interpretation and profile", mill_study.build(raw, raw, 1, "xy")),
            ("Original path in place of Study", study.original),
        ):
            n44.refuse(lambda: attempt(run=invalid_run), label)
        for label, stock in (
            ("same grid from a second solve", fresh),
            ("equal unregistered setup", replace(preview, setup=replace(preview.setup))),
            ("substituted removal", replace(preview, removal=fresh.removal)),
        ):
            n44.refuse(lambda: attempt(stock=stock), label)
        for label, invalid_summary in (
            ("missing summary", None), ("wrong type", object()),
            ("summary from equal study", replace(base, study=rebuilt)),
            ("summary for another preview", replace(base, preview=fresh)),
            *((f"invalid work {work!r}", replace(base, work=work)) for work in (-1, False, 1.0, 4_000_001)),
            *((label, replace(base, rows=rows)) for label, rows in bad_rows),
        ):
            n44.refuse(lambda: attempt(summary=invalid_summary), label)
        n44.refuse(lambda: attempt(source=pins["R"]), "mismatched source bytes")
        n44.refuse(lambda: attempt(working=pins["R"]), "mismatched Working bytes")
        n44.refuse(lambda: attempt(working=bytearray(raw)), "mutable Working bytes")
        n44.refuse(lambda: attempt(cancelled=lambda: True), "cancelled before entry", reason="cancel")
        for callback in (False, 1, lambda: 0, lambda: None, lambda: 1 / 0):
            n44.refuse(lambda: attempt(cancelled=callback), "invalid cancellation callback", reason="cancel")

    # The alternate is also checked after its producer returns. Feed these
    # wrong outputs through the real join, leaving the public bytes alone.
    other, alternate = active(study, raw, replace(preview.setup, pitch=1000))
    with patch.object(local, "solve", return_value=fresh), patch.object(rapids, "summarize", unexpected_work):
        n44.refuse(attempt, "alternate solve returned the wrong spacing")
    invalid_other_rows = (
        ("truncated", alternate.rows[:-1]),
        ("reordered", alternate.rows[::-1]),
        ("wrong visit", n45.replace_at(alternate.rows, visit_index,
                                       replace(alternate.rows[visit_index], occurrence=1))),
        ("inconsistent status", n45.replace_at(alternate.rows, unknown_index,
                                                replace(alternate.rows[unknown_index], status="assessed"))),
        ("negative count", n45.replace_at(alternate.rows, visit_index,
                                          replace(alternate.rows[visit_index], empty=-1))),
    )
    with patch.object(local, "solve", return_value=other):
        for label, output in (
            ("different summary preview", base),
            ("different summary study", replace(alternate, study=rebuilt)),
            *((label, replace(alternate, rows=rows)) for label, rows in invalid_other_rows),
        ):
            with patch.object(rapids, "summarize", return_value=output):
                n44.refuse(attempt, f"invalid alternate output: {label}")


def check_limits(compare, raw):
    study = mill_study.build(raw, raw, 1, "tplang")
    tangent = local.Setup((-.0625, -1.0625, -1), (.0625, -.9375, 1), 2, 125)
    distant = local.Setup((80000, 80000, -1), (81000, 81000, 1), 2, 1000)
    for setup, pitch, reason in ((tangent, 500, "same sample grid"), (distant, 500, "grid limit")):
        _, base = active(study, raw, setup)
        before = base.rows
        if setup is tangent:
            assert [row.edge for row in base.rows] == [1, 1, 0] and base.outside == 1
        else:
            assert base.outside == 3 and base.work == 0
        with patch.object(local, "solve", unexpected_work), patch.object(rapids, "summarize", unexpected_work):
            n44.refuse(lambda: evaluate(compare, base, raw, pitch), reason, reason=reason)
        assert base.rows is before

    setup = local.Setup((0, 0, -4), (200, 125, 0), 1000, 500)
    preview, base = active(study, raw, setup)
    cursor = preview.removal.cursor()
    cursor.seek(2)
    state = active_state(base, cursor, (0, 99_999))
    assert base.work == 300_750
    original_solve = local.solve
    admitted = []

    def solve(*args, **kwargs):
        alternate = original_solve(*args, **kwargs)
        removal = alternate.removal
        admitted.append((removal.columns, removal.rows, removal.offsets[-1]))
        return alternate

    with patch.object(local, "solve", solve):
        n44.refuse(lambda: evaluate(compare, base, raw, 125), "alternate rapid scan budget", reason="work limit")
    assert admitted == [(1600, 1000, 1_600_000)]
    assert 3 * 1000 * (1600 + 1) == 4_803_000 > rapids.WORK_LIMIT
    assert active_state(base, cursor, (0, 99_999)) == state
    detail = n44.compare_at(rapid, study, preview, cursor, 3, raw)
    assert (detail.count, detail.near, detail.focus_key) == (100_000, 100_000, 0)


def check_cancellation(compare, raw):
    setup = local.Setup((0, 0, -4), (120, 120, 0), 200, 500)
    study = mill_study.build(raw, raw, 1, "tplang")
    preview, base = active(study, raw, setup)
    cursor = preview.removal.cursor()
    cursor.seek(2)
    keys = (0, 57_599)
    state = active_state(base, cursor, keys)
    original_solve, original_scan = local.solve, rapids.summarize
    original_sweep, original_assess = mill_material._sweep, rapids._assess
    for target, after, expected_trace in (
        ("sweep", 12, ["solve", "sweep"]),
        ("after solve", 1, ["solve", "sweep", "after solve"]),
        ("assess", 3, ["solve", "sweep", "after solve", "scan", "assess"]),
        ("after scan", 2, ["solve", "sweep", "after solve", "scan", "assess", "after scan"]),
    ):
        phase = "initial validation"
        trace = []
        polls = 0

        def enter(name):
            nonlocal phase
            phase = name
            if not trace or trace[-1] != name:
                trace.append(name)

        def cancelled():
            nonlocal polls
            if phase == target:
                polls += 1
                return polls >= after
            return False

        def solve(*args, **kwargs):
            assert kwargs["cancelled"] is cancelled
            enter("solve")
            alternate = original_solve(*args, **kwargs)
            assert alternate.removal.offsets[-1] == 651_204
            enter("after solve")
            return alternate

        def sweep(*args, **kwargs):
            enter("sweep")
            return original_sweep(*args, **kwargs)

        def scan(*args, **kwargs):
            assert kwargs["cancelled"] is cancelled
            enter("scan")
            alternate = original_scan(*args, **kwargs)
            assert alternate.work == 1_948_144
            enter("after scan")
            return alternate

        def assess(*args, **kwargs):
            enter("assess")
            return original_assess(*args, **kwargs)

        with (patch.object(local, "solve", solve), patch.object(rapids, "summarize", scan),
              patch.object(mill_material, "_sweep", sweep), patch.object(rapids, "_assess", assess)):
            n44.refuse(lambda: evaluate(compare, base, raw, 125, cancelled=cancelled),
                       f"cancellation during {target}", reason="cancel")
        assert trace == expected_trace and polls == after, (target, trace, polls)
        assert active_state(base, cursor, keys) == state

    # Cancel after the last pair is assembled, without depending on the
    # internal polling interval or the number of summary checks.
    from qcam_core import mill_spacing
    original_change = mill_spacing._change
    joined = []

    def after_join(left, right):
        row = original_change(left, right)
        joined.append(left.index)
        return row

    with patch.object(mill_spacing, "_change", after_join):
        n44.refuse(lambda: evaluate(compare, base, raw, 1000,
                                    cancelled=lambda: len(joined) == len(base.rows)),
                   "cancellation before publication", reason="cancel")
    assert joined == [row.index for row in base.rows]
    assert active_state(base, cursor, keys) == state

    recovered = verify_result(evaluate(compare, base, raw, 125), base, 125)
    assert recovered.other_work == 1_948_144
    assert tuple(entry.other for entry in recovered.rows) == (
        (0, 0, 502_660, 0, 0), (0, 515_524, 0, 0, 0), (0, 0, 515_524, 0, 0))
    assert active_state(base, cursor, keys) == state


def object_ids(value, skip):
    """Traverse the compact result payload without following the authorized base."""
    if value is skip:
        return
    yield id(value)
    if is_dataclass(value):
        children = (getattr(value, field.name) for field in fields(value))
    elif type(value) is tuple:
        children = iter(value)
    else:
        assert type(value) in (int, float, bool, str, type(None)), type(value)
        return
    for child in children:
        yield from object_ids(child, skip)


def check_large_grid(compare, raw):
    study = mill_study.build(raw, raw, 1, "tplang")
    preview, base = active(study, raw, local.Setup((0, 0, -4), (200, 125, 0), 2, 500))
    cursor = preview.removal.cursor()
    cursor.seek(base.rows[0].index)
    state = active_state(base, cursor, (0, 99_999))
    original_solve, original_scan = local.solve, rapids.summarize

    def cancelled():
        return False

    def measure():
        calls = []
        temporary = {}
        forbidden_payload = set()

        def track(value):
            assert gc.is_tracked(value)
            temporary[id(value)] = type(value)

        def solve(study, source, working, setup, *, cancelled):
            assert study is base.study and source is raw and working is raw
            assert setup == replace(preview.setup, pitch=125)
            assert cancelled is callback
            alternate = original_solve(study, source, working, setup, cancelled=cancelled)
            removal = alternate.removal
            assert removal.offsets[-1] == 75_436 and alternate.setup.grid == (1600, 1000)
            track(alternate)
            track(removal)
            forbidden_payload.update(map(id, (removal.ids, removal.before, removal.after)))
            calls.append("solve")
            return alternate

        def scan(study, preview, *, source, working, cancelled, work_limit=rapids.WORK_LIMIT):
            assert study is base.study and type(preview) is local.Preview and id(preview) in temporary
            assert source is raw and working is raw and cancelled is callback
            assert work_limit == rapids.WORK_LIMIT
            alternate = original_scan(study, preview, source=source, working=working, cancelled=cancelled,
                                      work_limit=work_limit)
            track(alternate)
            for row in alternate.rows:
                track(row)
            calls.append("scan")
            return alternate

        callback = cancelled
        with (patch.object(local, "solve", solve), patch.object(rapids, "summarize", scan),
              patch.object(rapid, "capture", unexpected_work), patch.object(rapid, "compare", unexpected_work),
              patch.object(type(preview.removal), "cursor", unexpected_work)):
            start = perf_counter()
            result = evaluate(compare, base, raw, 125, cancelled=callback)
            elapsed = perf_counter() - start
        assert calls == ["solve", "scan"]
        gc.collect()
        assert not any(temporary.get(id(obj)) is type(obj) for obj in gc.get_objects())
        assert forbidden_payload.isdisjoint(object_ids(result, base))
        return result, elapsed

    result, elapsed = measure()
    verify_result(result, base, 125)
    assert (result.changed, result.counts_only, result.same, result.unassessed) == (0, 83, 13, 0)
    assert result.other_work == 374_629
    assert tuple(map(sum, zip(*(entry.other for entry in result.rows), strict=True))) == (
        81_215, 214_222, 52, 0, 0)
    assert sum(sum(entry.other) for entry in result.rows) == 295_489
    gc.collect()
    tracemalloc.start()
    try:
        baseline, _ = tracemalloc.get_traced_memory()
        measured, _ = measure()
        retained, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert measured.rows == result.rows
    assert retained - baseline < 1_048_576, retained - baseline
    assert active_state(base, cursor, (0, 99_999)) == state
    print(f"D 500→125 µm: {elapsed:.4f} s, {peak - baseline:,} peak traced bytes, "
          f"{retained - baseline:,} retained traced bytes, {result.other_work:,} work units", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("public_mill", type=Path)
    parser.add_argument("arc_candidates", type=Path)
    args = parser.parse_args()
    pins = n45.pinned(args.public_mill, args.arc_candidates)
    assert len(pins) == 15
    try:
        oracle = frozen_rotate(pins["R"])
        cycles = frozen_cycles(pins)
        from qcam_core import mill_spacing

        assert mill_spacing.KINDS == KINDS
        compare = mill_spacing.compare
        check_rotate(compare, pins["R"], oracle)
        check_cycles(compare, pins, cycles)
        check_square(compare, pins)
        check_path_boundaries(compare, pins)
        check_requests(compare, pins)
        check_limits(compare, pins["A"])
        check_cancellation(compare, pins["A"])
        check_large_grid(compare, pins["D"])
    finally:
        assert n45.pinned(args.public_mill, args.arc_candidates) == pins
    assert not any(name.startswith(("PySide6", "qcam_native")) for name in sys.modules)
    print("PASS rapid spacing comparison")


if __name__ == "__main__":
    main()

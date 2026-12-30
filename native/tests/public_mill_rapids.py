"""Verify whole-program rapid counts and replay against pinned public inputs."""
import argparse
from array import array
from dataclasses import replace
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
import sys
from time import perf_counter
import tracemalloc
from unittest.mock import patch

# Python -I omits the script directory. The N44 oracle is a read-only test
# dependency and imports no application code until its test functions run.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import public_mill_rapid as n44

EXTRA_PINS = {
    "D": ("camotics/tests/tplTests/DXFTest/expect/stdout",
          "b5291b26fcbe1994e51ded4ba59f907e9d957d3e79f5afc9f1a6f73169e6fc96"),
    "B99": ("linuxcnc/tests/interp/g81/g17/g99/g17-g99-g81.ngc",
            "c63edc3fd02e9be972320b34018741645ab69d97f805c6a0779c26b20b7df35f"),
    "B99 record": ("linuxcnc/tests/interp/g81/g17/g99/expected",
                   "4baa516fd793a4dae4d59080492b9a662a1433cf492a9c46fd71ea8dca7f3b07"),
}

R_EXPECTED = {
    125: (8, 2542, "fb673c932582a112e538eb7bdf1c7895a181b0eaab35e8040698e8f5f607b3da"),
    250: (8, 631, "52bed83f6e08dfe1de92e8b193a8569a2a391ecf00fe7672e88e78e1742afe9a"),
    500: (7, 161, "e56e86f574885e1788336da317fd26caae62b9d8b759ff5aa1a773bb2ba13cae"),
    1000: (7, 42, "b30291c10a6c48585432a868356df6d769e58b8f70f9abae71f747de0b23e5c9"),
}

CATEGORIES = ("empty", "above", "near", "below", "edge")
IDENTITY = ("index", "line", "occurrence", "leg")
R_KEYS = (29930, 48903, 51053, 53202)
A_COUNTS = ((0, 0, 1, 0, 0), (0, 4, 0, 0, 0), (0, 0, 4, 0, 0))
A_DENSE = (502660, 515524, 515524)


def pinned(public, candidates):
    found = n44.pinned(public, candidates)
    for name, (path, digest) in EXTRA_PINS.items():
        raw = (public / path).read_bytes()
        assert sha256(raw).hexdigest() == digest, f"Changed public pin {name}"
        found[name] = raw
    return found


def counts(obj):
    return tuple(getattr(obj, key) for key in CATEGORIES)


def identity(obj):
    return tuple(getattr(obj, field) for field in IDENTITY)


def fingerprint(rows):
    payload = "".join(",".join("-" if value is None else str(value) for value in row) + "\n"
                      for row in rows)
    return sha256(payload.encode("ascii")).hexdigest()


def frozen_rotate(raw):
    """Derive all expectations before importing either rapid runtime."""
    expected = {}
    for pitch, (events, pairs, digest) in R_EXPECTED.items():
        moves, projections = n44.rotate_oracle(raw, pitch, range(1, 285))
        rows = []
        for number, (mask, _) in projections.items():
            focus = mask.find(4)
            if focus == -1:
                focus = next((key for key, mark in enumerate(mask) if mark), None)
            rows.append((number, moves[number - 1].line, 1, 1,
                         *(mask.count(mark) for mark in range(1, 6)), focus))
        assert len(rows) == 80 and fingerprint(rows) == digest, (pitch, fingerprint(rows))
        assert (sum(row[7] > 0 for row in rows), sum(row[7] for row in rows)) == (events, pairs)
        expected[pitch] = tuple(rows)
    return expected


def frozen_square():
    """Count A's two disks and the swept segment in exact 1/16 mm units."""
    start = end = sweep = 0
    radius_sq = 1600 ** 2
    for y in range(1, 1920, 2):
        for x in range(1, 1920, 2):
            origin = x * x + y * y
            finish = (x - 16) ** 2 + (y - 16) ** 2
            start += origin < radius_sq
            end += finish < radius_sq
            # All centers are in the positive quadrant. The perpendicular
            # projection lies before the segment end exactly when x+y < 32.
            sweep += ((x - y) ** 2 < 2 * radius_sq if x + y < 32 else finish < radius_sq)
    assert (start, sweep, end) == A_DENSE


def cycle_keys(visit):
    x, y = ((10 + visit) * Decimal("25.4"), visit * Decimal("25.4"))
    return tuple(row * 36 + col for row in range(36) for col in range(36)
                 if (Decimal("274.9") + col - x) ** 2 + (Decimal("20.9") + row - y) ** 2 < 1)


def verify_summary(result, study, preview):
    assert result.study is study and result.preview is preview
    assert type(result.rows) is tuple and type(result.work) is int and result.work >= 0
    events = study.working.review.events
    assert tuple(row.index for row in result.rows) == tuple(
        i for i, event in enumerate(events) if event.kind == "rapid")
    for row in result.rows:
        event = events[row.index]
        assert (row.line, row.occurrence, row.leg) == (event.line, event.occurrence, event.leg)
        status = ("unknown" if event.start_mm is None else "stationary"
                  if event.start_mm == event.end_mm else "assessed")
        assert row.status == status
        if status == "assessed":
            values = counts(row)
            assert all(type(value) is int and value >= 0 for value in values)
            assert type(row.count) is int and row.count == sum(values)
            if row.count:
                assert type(row.focus_key) is int
                assert 0 <= row.focus_key < preview.removal.columns * preview.removal.rows
            else:
                assert row.focus_key is None
        else:
            assert (*counts(row), row.count, row.focus_key) == (None,) * 7
    totals = tuple(getattr(result, name)
                   for name in ("assessed", "with_below", "with_edge", "outside", "unknown", "stationary"))
    assert all(type(total) is int for total in totals)
    assert totals == (sum(row.status == "assessed" for row in result.rows),
                      sum(bool(row.below) for row in result.rows),
                      sum(bool(row.edge) for row in result.rows),
                      sum(row.count == 0 for row in result.rows),
                      sum(row.status == "unknown" for row in result.rows),
                      sum(row.status == "stationary" for row in result.rows))


def differential(rapid, result, raw):
    cursor = result.preview.removal.cursor()
    for row in result.rows:
        if row.status != "assessed":
            continue
        prior = n44.compare_at(rapid, result.study, result.preview, cursor, row.index + 1, raw)
        assert (counts(row), row.count, row.focus_key) == (counts(prior), prior.count, prior.focus_key), identity(row)


def tally(result):
    return tuple(sum(getattr(row, kind) or 0 for row in result.rows) for kind in CATEGORIES)


def run_rotate(pins, oracle, local, rapid, rapids, source, studies):
    raw = pins["R"]
    session = source.Session.restore(raw, raw)
    study = studies.build(raw, raw, session.revision, "tplang")
    setup = local.Setup((-2, -2, -1), (52, 28, 1), 2, 125)
    for pitch, expected in oracle.items():
        preview = local.solve(study, raw, raw, replace(setup, pitch=pitch))
        removal = preview.removal
        cursor = removal.cursor()
        cursor.seek(249)
        held = removal.offsets, removal.volumes, removal.feed_extents, removal.ids, removal.before, removal.after
        before = n44.ledger_state(study, removal, R_KEYS if pitch == 125 else (0,))
        location = n44.cursor_state(cursor)
        saved = n44.stored(session, study, 25)
        visits = 0
        original_classify = rapid._Geometry.classify

        def classify(geometry, x, y, height):
            nonlocal visits
            visits += 1
            return original_classify(geometry, x, y, height)

        with patch.object(rapid._Geometry, "classify", classify):
            result = rapids.summarize(study, preview, source=raw, working=raw)
        verify_summary(result, study, preview)
        serialized = tuple((row.index + 1, *identity(row)[1:], *counts(row), row.focus_key)
                           for row in result.rows)
        assert serialized == expected
        differential(rapid, result, raw)

        # _bounds is N44's event rectangle, before N45 narrows it row by row.
        row_work = 0
        for row in result.rows:
            event = study.working.review.events[row.index]
            geometry = rapid._Geometry.for_event(event, preview.setup)
            pad = geometry.radius + rapid.XY_GUARD_MM + geometry.roundoff
            left, right = rapid._bounds(event.start_mm[0], event.end_mm[0], pad, preview.setup.lo[0],
                                        removal.pitch_x, removal.columns)
            first, stop = rapid._bounds(event.start_mm[1], event.end_mm[1], pad, preview.setup.lo[1],
                                        removal.pitch_y, removal.rows)
            if left < right:
                row_work += max(0, stop - first)
        assert result.work == row_work + visits, (pitch, result.work, row_work, visits)
        if pitch == 125:
            assert (result.assessed, result.outside, result.with_edge, tally(result)) == (
                80, 0, 0, (11099, 13207, 46, 2542, 0))
            assert [(row.index + 1, row.below) for row in result.rows if row.below] == [
                (4, 2013), (11, 72), (18, 57), (25, 3), (256, 125), (263, 115), (270, 100), (277, 57)]
            for event, key in ((25, 53202), (256, 29930)):
                detail = n44.compare_at(rapid, study, preview, removal.cursor(), event, raw)
                assert detail.sample(key).kind == "below"
            n44.frozen(result, "work", 0)
            n44.frozen(result.rows[0], "empty", -1)
            assert len(repr(result)) < 2048
            assert "Study(" not in repr(result) and "Preview(" not in repr(result)
            check_limits(rapids, study, preview, raw, result)
        assert n44.ledger_state(study, removal, R_KEYS if pitch == 125 else (0,)) == before
        assert n44.cursor_state(cursor) == location and n44.stored(session, study, 25) == saved
        assert all(old is new for old, new in zip(held, (
            removal.offsets, removal.volumes, removal.feed_extents, removal.ids, removal.before, removal.after
        ), strict=True))
        print(f"R {pitch:,} µm: {len(result.rows)} rows, {result.work:,} work units", flush=True)


def check_limits(rapids, study, preview, raw, result):
    def summarize(**options):
        return rapids.summarize(study, preview, source=raw, working=raw, **options)

    assert (rapids.MAX_RAPIDS, rapids.WORK_LIMIT) == (8192, 4_000_000)
    exact = summarize(work_limit=result.work)
    assert (exact.rows, exact.work) == (result.rows, result.work)
    n44.refuse(lambda: summarize(work_limit=result.work - 1), "budget one below actual work")
    for limit in (None, False, True, 0, -1, 1.0, "1", rapids.WORK_LIMIT + 1):
        n44.refuse(lambda: summarize(work_limit=limit), f"invalid work limit {limit!r}")
    with patch.object(rapids, "MAX_RAPIDS", 80):
        assert summarize().rows == result.rows
    with patch.object(rapids, "MAX_RAPIDS", 79):
        n44.refuse(summarize, "rapid row limit one below complete list")
    assert rapids.MAX_RAPIDS == 8192


def run_cycles(pins, local, rapid, rapids, replay, studies):
    setup = local.Setup((274.4, 20.4, -5), (310.4, 56.4, 0), 2, 1000)
    for name, expect in (("B", (29, 108)), ("B99", (28, 105))):
        raw = pins[name]
        series = []
        for record in (None, pins[f"{name} record"]):
            study = studies.build(raw, raw, 1, "explicit", record=record)
            preview = local.solve(study, raw, raw, setup)
            result = rapids.summarize(study, preview, source=raw, working=raw)
            verify_summary(result, study, preview)
            differential(rapid, result, raw)
            assert (len(result.rows), result.assessed, result.unknown, result.outside) == (
                expect[0], expect[0] - 1, 1, 21)
            assert tally(result) == (14, expect[1], 0, 0, 0)
            assert not [row for row in result.rows if row.below]
            assert [row.index + 1 for row in result.rows if row.status == "unknown"] == [6]
            if name == "B" and record is None:
                reject_event(rapids, study, preview, raw, 5, "unknown rapid outside its source row", line=9)
                reject_event(rapids, study, preview, raw, 5, "unknown rapid with no end", end_mm=None)
                reject_event(rapids, study, preview, raw, 19, "cycle starts at visit two", occurrence=2)
                reject_event(rapids, study, preview, raw, 20, "cycle repeats its first leg", leg=1)
                reject_event(rapids, study, preview, raw, 23, "cycle skips its second visit", occurrence=3)
            if name == "B99" and record is None:
                reject_event(rapids, study, preview, raw, 25, "cycle return relabelled as a new visit",
                             occurrence=3, leg=1)
            selected = {row.index + 1: row for row in result.rows if row.line == 33}
            if name == "B":
                assert tuple(selected) == (20, 21, 23, 24, 25, 27)
                via = (23, 27, 23)
            else:
                assert (selected[26].occurrence, selected[26].leg) == (2, 3)
                via = (23, 26, 23)
            cursor = preview.removal.cursor()
            for number in via:
                row = selected[number]
                expected_visit = 1 if number == 23 else 2
                keys = cycle_keys(expected_visit)
                assert keys == ((148, 149, 184, 185) if expected_visit == 1 else (1074, 1109, 1110))
                assert row.occurrence == expected_visit
                assert (replay.position(study, "working", 33, row.index), row.focus_key) == (
                    (row.index, 33), keys[0])
                detail = n44.compare_at(rapid, study, preview, cursor, number, raw)
                assert tuple(detail.ids) == keys and detail.marks == bytes([1]) * len(keys)
                if name == "B" and record is not None:
                    assert study.alignment.rows[row.index] == (43 if number == 23 else 47)
                assert row.leg == (3 if name == "B99" and number == 26 else 4)
            series.append(result.rows)
        assert series[0] == series[1]


def run_path_boundaries(pins, local, rapids, studies):
    base = local.Setup((0, 0, -4), (12, 12, 0), 2, 1000)
    for name, mode, event, setup in (
        ("C", "xy", 3, local.Setup((-2, -2, -1), (52, 28, 1), 2, 125, interpolate_xy=True)),
        ("H", "xy_end", 2, local.Setup((53, -65, -5), (65, -53, 1), 2, 250, interpolate_xy=True)),
    ):
        raw = pins[name]
        study = studies.build(raw, raw, 1, mode, record=pins.get(f"{name} record"))
        preview = local.solve(study, raw, raw, setup)
        result = rapids.summarize(study, preview, source=raw, working=raw)
        verify_summary(result, study, preview)
        assert [(row.index + 1, row.status) for row in result.rows] == [(event, "unknown")]
        assert (result.work, result.unknown) == (0, 1)
        n44.refuse(lambda: local.solve(study, raw, raw, replace(setup, interpolate_xy=False)),
                   f"{name} without interpolation consent", reason="choosing")

    for name, mode, reason in (("J", "xy", "end marker"), ("H", "xy", "stopped at line 20"),
                               ("G18", "explicit", "non-xy"), ("G19", "explicit", "non-xy")):
        raw = pins[name]
        study = studies.build(raw, raw, 1, mode)
        n44.refuse(lambda: local.solve(study, raw, raw, base), name, reason=reason)
        n44.refuse(lambda: rapids.summarize(study, None, source=raw, working=raw), name)
    raw = pins["F"]
    study = studies.build(raw, raw, 1, "tplang", material=pins["F stock"])
    assert study.coverage is not None
    n44.refuse(lambda: local.solve(study, raw, raw, base), "paired F", reason="paired")
    n44.refuse(lambda: rapids.summarize(study, study.removal, source=raw, working=raw), "paired Removal")


def replace_at(sequence, index, value):
    return sequence[:index] + (value,) + sequence[index + 1:]


def corrupt_buffer(buffer, code, value):
    values = array(code, buffer)
    values[0] = value
    return values.tobytes()


def reject_review(rapids, study, preview, raw, altered, label):
    # Mutate only transient review metadata to probe defense in depth. The
    # complete original program and accepted numerical ledger are unchanged.
    path = replace(study.working, review=altered)
    assert study.original is study.working
    run = replace(study, original=path, working=path)
    registered = replace(preview, _original=altered, _review=altered)
    assert registered.current(run, raw, raw, preview.setup)
    n44.refuse(lambda: rapids.summarize(run, registered, source=raw, working=raw), label,
               reason="source rows disagree")


def reject_event(rapids, study, preview, raw, index, label, **fields):
    review = study.working.review
    event = replace(review.events[index], **fields)
    altered = replace(review, events=replace_at(review.events, index, event))
    reject_review(rapids, study, preview, raw, altered, label)


def reject_mismatches(pins, local, rapids, studies, study, preview):
    raw = pins["A"]

    def run(current=study, accepted=preview, *, source=raw, working=raw):
        return rapids.summarize(current, accepted, source=source, working=working)

    equivalent = studies.build(raw, raw, 1, "tplang")
    own = local.solve(equivalent, raw, raw, preview.setup)
    assert equivalent.key == study.key and equivalent.working.review is not study.working.review
    assert own.setup == preview.setup and own.removal == preview.removal and own.removal is not preview.removal
    assert run(equivalent, own).rows == run().rows
    fresh = local.solve(study, raw, raw, preview.setup)
    assert run(study, fresh).rows == run().rows
    for alternate in (equivalent, studies.build(raw, raw, 2, "tplang"), studies.build(raw, raw, 1, "xy")):
        n44.refuse(lambda: run(alternate), "different review, revision or mode")
    n44.refuse(lambda: run(study, own), "equal independently registered grid from another review")
    n44.refuse(lambda: run(equivalent, preview), "borrowed accepted preview")
    n44.refuse(lambda: run(accepted=replace(preview, removal=fresh.removal)), "unregistered equal grid")
    n44.refuse(lambda: run(accepted=replace(preview, setup=replace(preview.setup))), "unregistered equal setup")
    n44.refuse(lambda: run(source=pins["R"]), "stale original bytes")
    n44.refuse(lambda: run(working=pins["R"]), "stale Working bytes")
    n44.refuse(lambda: run(source=bytearray(raw)), "mutable source snapshot")
    revised = studies.build(pins["R"], raw, 2, "tplang")
    revised_preview = local.solve(revised, pins["R"], raw, preview.setup)
    assert run(revised, revised_preview, source=pins["R"]).rows == run().rows
    arc_run = studies.build(pins["C"], pins["C"], 1, "xy")
    arc = next(event.arc for event in arc_run.working.review.events if event.kind == "arc")
    for label, fields in (
        ("rapid missing end", {"end_mm": None}),
        ("rapid nonfinite start", {"start_mm": (float("nan"), 0., 0.)}),
        ("rapid nonfinite end", {"end_mm": (float("inf"), 0., 0.)}),
        ("rapid with feed rate", {"feed_mm_min": 5.}),
        ("rapid with arc geometry", {"arc": arc}),
        ("rapid outside its source row", {"line": 2}),
        ("single-event rapid at another visit", {"occurrence": 2}),
        ("single-event rapid at another leg", {"leg": 2}),
    ):
        reject_event(rapids, study, preview, raw, 2, label, **fields)
    review = study.working.review
    source_row = review.rows[review.events[2].line - 1]
    shortened = replace(source_row, stop=source_row.stop - 1)
    altered = replace(review, rows=replace_at(review.rows, source_row.line - 1, shortened))
    reject_review(rapids, study, preview, raw, altered, "shortened physical source span")

    removal = preview.removal
    offsets, volumes, extents = removal.offsets, removal.volumes, removal.feed_extents
    assert len(removal.ids) and offsets[2] == offsets[3] == 0 < offsets[6]
    for label, fields in (
        ("offset length", {"offsets": offsets[:-1]}),
        ("offset type", {"offsets": replace_at(offsets, 4, False)}),
        ("offset origin", {"offsets": replace_at(offsets, 0, 1)}),
        ("offset inversion", {"offsets": replace_at(offsets, 7, -1)}),
        ("offset final", {"offsets": replace_at(offsets, len(offsets) - 1, offsets[-1] + 1)}),
        ("volume length", {"volumes": volumes[:-1]}),
        ("extent length", {"feed_extents": extents[:-1]}),
        ("rapid write", {"offsets": replace_at(offsets, 3, 1)}),
        ("state write", {"offsets": replace_at(offsets, 1, 1)}),
        ("rapid volume change", {"volumes": replace_at(volumes, 3, .5)}),
        ("rapid feed extent", {"feed_extents": replace_at(extents, 2, (0., 0.))}),
        ("wrong grid spacing", {"pitch_x": removal.pitch_x / 2}),
        ("mutable IDs", {"ids": bytearray(removal.ids)}),
        ("incomplete IDs", {"ids": removal.ids[:-1]}),
        ("incomplete heights", {"before": removal.before[:-1]}),
        ("out-of-grid ID", {"ids": corrupt_buffer(removal.ids, "I", removal.columns * removal.rows)}),
        ("wrong before height", {"before": corrupt_buffer(removal.before, "d", -.5)}),
        ("nonfinite before height", {"before": corrupt_buffer(removal.before, "d", float("inf"))}),
        ("nonfinite lowered height", {"after": corrupt_buffer(removal.after, "d", float("nan"))}),
        ("below-blank lowered height", {"after": corrupt_buffer(removal.after, "d", -4.01)}),
        ("height did not decrease", {"after": corrupt_buffer(removal.after, "d", 0.)}),
    ):
        changed = replace(removal, **fields)
        forged = replace(preview, removal=changed, _registered=changed)
        n44.refuse(lambda: run(accepted=forged), label)


def count_until(stop):
    state = [0]

    def callback():
        state[0] += 1
        return state[0] == stop

    return callback, state


def cancel_scans(rapid, rapids, study, wide, raw):
    def run(callback):
        return rapids.summarize(study, wide, source=raw, working=raw, cancelled=callback)

    def failing():
        raise LookupError("Intentional cancellation callback failure")

    for callback in (False, lambda: None, lambda: 0, lambda: [False], failing):
        n44.refuse(lambda: run(callback), "invalid cancellation callback", reason="cancel")
    callback, polls = count_until(None)
    completed = run(callback)
    assert (wide.removal.columns, wide.removal.rows) == (8192, 1)
    assert len(completed.rows) == 3
    assert (completed.rows[0].near, completed.rows[0].focus_key) == (8000, 96)
    assert polls[0] >= sum(row.count // 512 for row in completed.rows)
    for stop in (1, polls[0], polls[0]):
        callback, calls = count_until(stop)
        n44.refuse(lambda: run(callback), f"cancel at poll {stop}", reason="cancel")
        assert calls[0] == stop

    visited = last_poll = longest_gap = 0
    original = rapid._Geometry.classify

    def classify(geometry, x, y, height):
        nonlocal visited
        visited += 1
        return original(geometry, x, y, height)

    def during_row():
        nonlocal last_poll, longest_gap
        longest_gap = max(longest_gap, visited - last_poll)
        last_poll = visited
        return visited >= 1024

    with patch.object(rapid._Geometry, "classify", classify):
        n44.refuse(lambda: run(during_row), "cancel during one 8,192-column row", reason="cancel")
    assert 1024 <= visited < completed.rows[0].count
    assert longest_gap <= 512, longest_gap
    start = perf_counter()
    retry = run(None)
    assert (retry.rows, retry.work) == (completed.rows, completed.work)
    print(f"A cancellation and retry: {polls[0]:,} polls, row cancelled at {visited:,} centers, "
          f"retry {perf_counter() - start:.4f} s", flush=True)


def reject_scrambled_writes(rapids, study, preview, raw):
    removal = preview.removal
    start, stop = removal.offsets[5:7]
    assert study.working.review.events[5].kind == "feed" and stop - start > 513
    before = memoryview(removal.before).cast("d")
    after = memoryview(removal.after).cast("d")
    for left in (start + 5, start + 511):
        right = left + 1
        # Equal height pairs exchange IDs without changing the replayed
        # surface or volumes. The second pair crosses the polling boundary.
        assert before[left] == before[right] and after[left] == after[right]
        ids = array("I", removal.ids)
        assert ids[left] < ids[right]
        ids[left], ids[right] = ids[right], ids[left]
        changed = replace(removal, ids=ids.tobytes())
        registered = replace(preview, removal=changed, _registered=changed)
        n44.refuse(lambda: rapids.summarize(study, registered, source=raw, working=raw),
                   f"reordered feed IDs at writes {left - start}/{right - start}", reason="ledger")


def cancel_during_writes(rapid, rapids, study, preview, raw):
    removal = preview.removal
    # A E6 lowers the wide disk in a single contiguous ledger event. After
    # E4's candidate scan there are only two event boundaries before E6.
    assert removal.offsets[6] - removal.offsets[5] > 500_000
    visited = previous = quiet = stopped = 0
    original = rapid._Geometry.classify

    def classify(geometry, x, y, height):
        nonlocal visited
        visited += 1
        return original(geometry, x, y, height)

    def during_writes():
        nonlocal previous, quiet, stopped
        quiet = quiet + 1 if visited == previous else 0
        previous = visited
        if visited > 900_000 and quiet == 32:
            stopped = visited
            return True
        return False

    start = perf_counter()
    with patch.object(rapid._Geometry, "classify", classify):
        n44.refuse(lambda: rapids.summarize(study, preview, source=raw, working=raw, cancelled=during_writes),
                   "cancel in long feed ledger", reason="cancel")
    assert stopped == visited > 900_000, (stopped, visited)
    print(f"A long-write cancellation: {perf_counter() - start:.4f} s", flush=True)


def run_square(pins, local, rapid, rapids, studies):
    raw = pins["A"]
    study = studies.build(raw, raw, 1, "tplang")

    def assess(setup):
        preview = local.solve(study, raw, raw, setup)
        result = rapids.summarize(study, preview, source=raw, working=raw)
        verify_summary(result, study, preview)
        assert tuple(row.index + 1 for row in result.rows) == (3, 4, 11)
        differential(rapid, result, raw)
        return preview, result

    setup = local.Setup((0, 0, -4), (12, 12, 0), 2, 1000)
    small, expected = assess(setup)
    assert tuple(counts(row) for row in expected.rows) == A_COUNTS
    assert tuple(row.focus_key for row in expected.rows) == (0, 0, 0)
    reject_mismatches(pins, local, rapids, studies, study, small)

    _, tangent = assess(local.Setup((-.0625, -1.0625, -1), (.0625, -.9375, 1), 2, 125))
    assert (tangent.rows[0].edge, tangent.rows[1].edge, tangent.with_edge) == (1, 1, 2)
    _, distant = assess(local.Setup((80000, 80000, -1), (81000, 81000, 1), 2, 1000))
    assert (distant.assessed, distant.outside, distant.work, tally(distant)) == (3, 3, 0, (0,) * 5)
    dense, result = assess(replace(setup, hi=(120, 120, 0), diameter=200, pitch=125))
    assert tuple(counts(row) for row in result.rows) == (
        (0, 0, A_DENSE[0], 0, 0), (0, A_DENSE[1], 0, 0, 0), (0, 0, A_DENSE[2], 0, 0))
    assert tuple(row.focus_key for row in result.rows) == (0, 0, 0)
    reject_scrambled_writes(rapids, study, dense, raw)
    cancel_during_writes(rapid, rapids, study, dense, raw)

    wide = local.solve(study, raw, raw, local.Setup((-512, -.0625, -4), (512, .0625, 0), 1000, 125))
    cancel_scans(rapid, rapids, study, wide, raw)
    huge = local.solve(study, raw, raw, replace(setup, hi=(200, 125, 0), diameter=1000, pitch=125))
    cursor = huge.removal.cursor()
    cursor.seek(2)
    before = n44.cursor_state(cursor), n44.ledger_state(study, huge.removal, (0, 1599999))
    assert (huge.removal.columns, huge.removal.rows) == (1600, 1000)
    assert huge.removal.offsets[-1] == 1_600_000
    n44.refuse(lambda: rapids.summarize(study, huge, source=raw, working=raw),
               "4,803,000 work units on accepted full grid")
    assert before == (n44.cursor_state(cursor), n44.ledger_state(study, huge.removal, (0, 1599999)))
    one = n44.compare_at(rapid, study, huge, cursor, 3, raw)
    assert (one.count, one.near, one.focus_key) == (1_600_000, 1_600_000, 0)
    assert rapids.summarize(study, small, source=raw, working=raw).rows == expected.rows


def run_dxf(pins, local, rapid, rapids, studies):
    raw = pins["D"]
    study = studies.build(raw, raw, 1, "tplang")
    preview = local.solve(study, raw, raw, local.Setup((0, 0, -4), (200, 125, 0), 2, 125))
    assert (preview.removal.columns, preview.removal.rows) == (1600, 1000)
    before = n44.ledger_state(study, preview.removal, (0, 1599999))

    def unexpected(*args, **kwargs):
        raise AssertionError("A program summary must not capture events or use a playback cursor")

    with patch.object(rapid, "capture", unexpected), patch.object(type(preview.removal), "cursor", unexpected):
        start = perf_counter()
        result = rapids.summarize(study, preview, source=raw, working=raw)
        elapsed = perf_counter() - start
        tracemalloc.start()
        try:
            measured = rapids.summarize(study, preview, source=raw, working=raw)
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
    assert (measured.rows, measured.work) == (result.rows, result.work)
    verify_summary(result, study, preview)
    assert (result.assessed, result.outside, tally(result)) == (96, 13, (81215, 214222, 52, 0, 0))
    assert sum(row.count for row in result.rows) == 295489
    assert 295489 < result.work < 4_000_000
    assert peak < 12_800_000 + 1_048_576, peak
    differential(rapid, result, raw)
    assert n44.ledger_state(study, preview.removal, (0, 1599999)) == before
    print(f"D 1,600,000 centers: {elapsed:.4f} s post-solve, {peak:,} peak traced bytes, "
          f"{result.work:,} work units", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("public_mill", type=Path)
    parser.add_argument("arc_candidates", type=Path)
    args = parser.parse_args()
    pins = pinned(args.public_mill, args.arc_candidates)
    try:
        oracle = frozen_rotate(pins["R"])
        frozen_square()
        assert cycle_keys(1) == (148, 149, 184, 185)
        assert cycle_keys(2) == (1074, 1109, 1110)
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from qcam_core import mill_local_stock as local, mill_rapid as rapid, mill_rapids as rapids
        from qcam_core import mill_replay, mill_source, mill_study

        run_rotate(pins, oracle, local, rapid, rapids, mill_source, mill_study)
        run_cycles(pins, local, rapid, rapids, mill_replay, mill_study)
        run_path_boundaries(pins, local, rapids, mill_study)
        run_square(pins, local, rapid, rapids, mill_study)
        run_dxf(pins, local, rapid, rapids, mill_study)
    finally:
        assert pinned(args.public_mill, args.arc_candidates) == pins
    assert not any(name.startswith(("PySide6", "qcam_native")) for name in sys.modules)
    print("PASS all rapid summaries")


if __name__ == "__main__":
    main()

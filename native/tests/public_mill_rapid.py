"""Independently verify sampled rapid comparisons on the frozen public inputs."""
import argparse
from array import array
from bisect import bisect_left, bisect_right
from dataclasses import dataclass, replace
from decimal import Decimal, localcontext
from hashlib import sha256
from math import isclose
from pathlib import Path
import re
import sys
from time import perf_counter
import tracemalloc

PINS = {
    "R": ("camotics/tests/tplTests/RotateTest/expect/stdout",
          "66c2699e3bc70606346e0add234d5a874967affd0c3feb3673b29f86d0e6fba0"),
    "A": ("camotics/tests/tplTests/SquareTest/expect/stdout",
          "bdc846019d398f837cc8875c67d785d2631885a91aa5a297be94379df216bc58"),
    "B": ("linuxcnc/tests/interp/g81/g17/g98/g17-g98-g81.ngc",
          "d17f3733f49379b4273924c9186876b0ed444109e911cfa6461e4c785da64f20"),
    "B record": ("linuxcnc/tests/interp/g81/g17/g98/expected",
                 "d5817727fc68f385b1645d62dea4b5e03fa56b44ea1ccb09a96302e6e061a0b6"),
    "C": ("linuxcnc/tests/interp/good/good-arc.small.metric.center-format.ngc",
          "e9d0dcf149f31edf40506beb3071ae6736f443e4c34d458d6e522aab1f6d058a"),
    "C record": ("linuxcnc/tests/interp/good/good-arc.small.metric.center-format.ngc.expected",
                 "b2ed9540fd37e1776b54bb0dce499f974460f2f95119bf42fd23186bcbb8af2b"),
    "F": ("camotics/tests/tplTests/StarTest/expect/stdout",
          "97f4176de479deabe512a768c3c116272a132e0a03a8bf420553c139ea3c6a5b"),
    "F stock": ("camotics/tests/tplTests/StarTest/data/project.xml",
                "44b7abc43180e7c4c491ff91e3cbf52df7b503200d71d50718ed8cdba4e9f129"),
    "G18": ("linuxcnc/tests/interp/g81/g18/g98/g18-g98-g81.ngc",
            "6dafd834152dac05567e526de0614074eb92b1b9228954417547bcc025ce3fdb"),
    "G19": ("linuxcnc/tests/interp/g81/g19/g98/g19-g98-g81.ngc",
            "6566d147f89aac6ea170e9c088c78c3ae3e1b24f80510b5311ef2a3322670a7c"),
    "H": ("bug424_long.ngc",
          "61c9cb2fa8f87658f1b8c2e7af02c9a0fd25eb7df3a7dd3fd40ce538f334cbd4"),
    "J": ("g2-arc.gcode",
          "087814e847174be097090748f853d71ff2a6d10ea1ec9ecc0a5fbcad3b558aef"),
}
EXPANDED_DIGESTS = {
    # E4 was independently frozen with the quadratic oracle. The other
    # four digests are from the N43 measurements.
    4: "c05adf094d2f1a976bcbb94592fc15f790b69137bbe9c76a42c8c1759f98e69d",
    11: "0d158a523b081a4be8a383b7ebfe23fa6339a49b197f49b3c8e333412c6658dc",
    24: "73dbd3c2d58c4babd5159dbc1e9a0192a4b53af3be21091047cae270a6e623fb",
    25: "c4e56ba8144b0b71d666cae1559cf23999561837f4945c70e26000ec0e57c512",
    256: "3715d082c078d66cc204580e5791afbd907efec15117af66cb5ff7f628af2739",
}
TABLE = {
    4: (5, 2013, 0, 0, 0, 2013, 0),
    11: (13, 359, 94, 193, 0, 72, 0),
    24: (27, 251, 0, 246, 5, 0, 0),
    25: (29, 351, 0, 348, 0, 3, 0),
    256: (293, 351, 0, 226, 0, 125, 0),
}
COARSE = {1000: (7, 1), 500: (21, 0), 250: (88, 1)}
MARK_LIMIT = 16_384
KINDS = ("outside", "empty", "above", "near", "below", "edge")
ZERO, ONE = Decimal(0), Decimal(1)
XY_GUARD = Decimal("1e-8")
Z_GUARD = Decimal("1e-9")


def pinned(public, candidates):
    found = {}
    for label, (relative, digest) in PINS.items():
        path = (candidates if label in ("H", "J") else public) / relative
        raw = path.read_bytes()
        assert sha256(raw).hexdigest() == digest, f"Changed public pin {label}"
        found[label] = raw
    return found


@dataclass(frozen=True, slots=True)
class Move:
    line: int
    kind: str
    start: tuple | None = None
    end: tuple | None = None


def rotate_moves(raw):
    """Read the small exact dialect of the frozen R original independently."""
    moves = []
    position = (ZERO, ZERO, ZERO)
    for line, block in enumerate(raw.decode("ascii").splitlines(), 1):
        if block.startswith("(angle=") and block.endswith(")"):
            continue
        if block in ("G21", "F400", "G0", "%"):
            moves.append(Move(line, "end" if block == "%" else "state"))
            continue
        match = re.fullmatch(r"G([01])(?: X(-?[\d.]+))?(?: Y(-?[\d.]+))?(?: Z(-?[\d.]+))?", block)
        assert match is not None, (line, block)
        command, *xyz = match.groups()
        assert any(xyz), (line, block)
        point = tuple(Decimal(value) if value is not None else previous
                      for value, previous in zip(xyz, position, strict=True))
        moves.append(Move(line, "rapid" if command == "0" else "feed", position, point))
        position = point
    assert len(moves) == 284
    assert sum(move.kind == "feed" for move in moves) == 200
    assert sum(move.kind == "rapid" for move in moves) == 80
    return moves


@dataclass(frozen=True, slots=True)
class Quadratic:
    """Intersect a 60-digit quadratic in t with [0, 1]."""
    a: tuple
    b: tuple
    vx: Decimal
    vy: Decimal
    squared_xy: Decimal

    @classmethod
    def from_move(cls, move):
        ax, ay, _ = move.start
        bx, by, _ = move.end
        vx, vy = bx - ax, by - ay
        return cls(move.start, move.end, vx, vy, vx * vx + vy * vy)

    def candidates(self, xs, ys, pad):
        x0, y0, _ = self.a
        x1, y1, _ = self.b
        first_col = bisect_left(xs, min(x0, x1) - pad)
        last_col = bisect_right(xs, max(x0, x1) + pad)
        first_row = bisect_left(ys, min(y0, y1) - pad)
        last_row = bisect_right(ys, max(y0, y1) + pad)
        for row in range(first_row, last_row):
            for col in range(first_col, last_col):
                yield row * len(xs) + col, xs[col], ys[row]

    def crossing(self, x, y, radius, guard, *, unresolved=True):
        u, v = self.a[0] - x, self.a[1] - y
        linear_half = u * self.vx + v * self.vy
        t_close = min(ONE, max(ZERO, -linear_half / self.squared_xy)) if self.squared_xy else ZERO
        d2 = (u + t_close * self.vx) ** 2 + (v + t_close * self.vy) ** 2
        if d2 > (radius + guard) ** 2:
            return "outside", None
        if unresolved and d2 >= (radius - guard) ** 2:
            return "edge", None
        if not self.squared_xy:
            return "inside", (ZERO, ONE)
        constant = u * u + v * v - radius * radius
        discriminant = linear_half * linear_half - self.squared_xy * constant
        # Feed replay admits its original 1e-10 mm radial allowance, with
        # tiny negative discriminants collapsed to the closest along-line t.
        root = max(ZERO, discriminant).sqrt()
        entry = max(ZERO, min(ONE, (-linear_half - root) / self.squared_xy))
        leave = min(ONE, max(ZERO, (-linear_half + root) / self.squared_xy))
        assert entry <= leave
        return "inside", (entry, leave)

    def minimum(self, interval):
        az, bz = self.a[2], self.b[2]
        at = interval[1 if bz < az else 0]
        return at, az + at * (bz - az)


def rotate_oracle(raw, pitch, selections):
    with localcontext(prec=60):
        moves = rotate_moves(raw)
        step = Decimal(pitch) / 1000
        cols, rows = int(54 / step), int(30 / step)
        xs = tuple(-2 + step * (Decimal(col) + Decimal(".5")) for col in range(cols))
        ys = tuple(-2 + step * (Decimal(row) + Decimal(".5")) for row in range(rows))
        heights = [ONE] * (cols * rows)
        estimates = {}
        radius = ONE
        for number, move in enumerate(moves, 1):
            if move.kind == "feed":
                equation = Quadratic.from_move(move)
                allowance = Decimal("1e-10")
                for key, x, y in equation.candidates(xs, ys, radius + allowance):
                    _, interval = equation.crossing(x, y, radius, allowance, unresolved=False)
                    if interval is not None:
                        _, face = equation.minimum(interval)
                        heights[key] = min(heights[key], max(-ONE, face))
            if move.kind != "rapid" or number not in selections:
                continue
            equation = Quadratic.from_move(move)
            projection = bytearray(cols * rows)
            pins = {}
            for key, x, y in equation.candidates(xs, ys, radius + XY_GUARD):
                kind, interval = equation.crossing(x, y, radius, XY_GUARD)
                top = heights[key]
                at = face = delta = None
                if kind == "inside":
                    at, face = equation.minimum(interval)
                    if top == -ONE:
                        kind = "empty"
                    else:
                        delta = face - top
                        kind = "above" if delta > Z_GUARD else "below" if delta < -Z_GUARD else "near"
                projection[key] = KINDS.index(kind)
                if kind != "outside" and number in TABLE:
                    first, last = interval if interval is not None else (None, None)
                    pins[key] = (kind, top, first, last, at, face, delta)
            estimates[number] = (bytes(projection), pins)
        return moves, estimates


def frozen_oracle(raw):
    moves, primary = rotate_oracle(raw, 125, range(1, 285))
    assert len(primary) == 80
    assert (sum(mask.count(4) > 0 for mask, _ in primary.values()),
            sum(mask.count(4) for mask, _ in primary.values())) == (8, 2542)
    for event, (line, count, *categories) in TABLE.items():
        mask, _ = primary[event]
        assert moves[event - 1].line == line
        assert (len(mask) - mask.count(0), *(mask.count(i) for i in range(1, 6))) == (count, *categories)
    for event, digest in EXPANDED_DIGESTS.items():
        assert sha256(primary[event][0]).hexdigest() == digest
    coarse = {}
    for pitch, expected in COARSE.items():
        _, estimates = rotate_oracle(raw, pitch, (25,))
        mask, pins = estimates[25]
        assert (len(mask) - mask.count(0), mask.count(4)) == expected
        coarse[pitch] = mask, pins
    return moves, primary, coarse


def close(actual, expected):
    if expected is None:
        assert actual is None, actual
    else:
        assert isclose(actual, float(expected), rel_tol=0, abs_tol=1e-9), (actual, expected)


def refuse(action, label, *, reason=None):
    try:
        action()
    except ValueError as exc:
        assert str(exc).strip(), label
        if reason is not None:
            assert reason in str(exc).lower(), (label, str(exc))
    else:
        raise AssertionError(f"Accepted {label}")


def frozen(obj, field, value):
    assert not hasattr(obj, "__dict__"), type(obj)
    try:
        setattr(obj, field, value)
    except AttributeError:
        return
    raise AssertionError(f"Mutable {type(obj).__name__}.{field}")


def capture_at(rapid, study, preview, cursor, event, raw, *, source=None):
    index = event - 1
    cursor.seek(index)
    snapshot = rapid.capture(study, preview, cursor, index, source=raw if source is None else source,
                             working=raw)
    assert snapshot.study is study and snapshot.preview is preview
    assert snapshot.index == index and snapshot.event is study.working.review.events[index]
    assert type(snapshot.heights) is bytes
    assert snapshot.heights == cursor.heights.tobytes()
    return snapshot


def compare_at(rapid, study, preview, cursor, event, raw):
    snapshot = capture_at(rapid, study, preview, cursor, event, raw)
    result = rapid.compare(snapshot)
    assert result.snapshot is snapshot
    return result


def counts(result):
    return (result.count, *(getattr(result, kind) for kind in KINDS[1:]))


def sparse(result):
    ids, marks = result.ids, result.marks
    assert isinstance(ids, memoryview) and type(marks) is bytes
    assert ids.readonly and ids.c_contiguous and ids.ndim == 1
    assert (type(ids.obj), ids.format, ids.itemsize, ids.shape) == (bytes, "I", array("I").itemsize, (result.count,))
    assert len(ids.obj) == ids.nbytes and len(ids) == len(marks) == result.count
    assert all(a < b for a, b in zip(ids, ids[1:]))
    assert all(1 <= code <= 5 for code in marks)
    assert counts(result) == (len(ids), *(marks.count(i) for i in range(1, 6)))
    return ids, marks


def check_mask(result, expected):
    ids, marks = sparse(result)
    grid = result.snapshot.preview.removal
    assert len(expected) == grid.columns * grid.rows
    expanded = bytearray(len(expected))
    for key, code in zip(ids, marks, strict=True):
        assert key < len(expanded)
        expanded[key] = code
    assert expanded == expected
    lowest = expanded.find(4)
    if lowest < 0 and ids:
        lowest = ids[0]
    assert result.focus_key == (None if lowest < 0 else lowest)


def pin_values(pin):
    return (pin.kind, pin.prior_z, pin.entry, pin.exit, pin.minimum_t, pin.face_z, pin.delta_z)


def check_sample(result, key, expected):
    pin = result.sample(key)
    assert pin.key == key and pin.kind == expected[0], (key, pin.kind, expected[0])
    for actual, value in zip(pin_values(pin)[1:], expected[1:], strict=True):
        close(actual, value)
    if pin.entry is not None:
        assert 0 <= pin.entry <= pin.minimum_t <= pin.exit <= 1, (key, pin)
        for actual, value in zip((pin.entry, pin.exit, pin.minimum_t), expected[2:5], strict=True):
            if value in (0, 1):
                assert actual == value, (key, actual, value)
    return pin


def check_center(grid, key, point):
    row, col = divmod(key, grid.columns)
    close(grid.stock.lo[0] + (col + .5) * grid.pitch_x, point[0])
    close(grid.stock.lo[1] + (row + .5) * grid.pitch_y, point[1])


def ledger_state(study, removal, keys):
    review = study.working.review
    buffers = (removal.ids, removal.before, removal.after)
    histories = tuple(removal.history(key) for key in keys)
    return (study.key, review.sha256, review.state, review.events, review.rows,
            removal.offsets, removal.volumes, removal.feed_extents,
            tuple(sha256(buffer).digest() for buffer in buffers), histories)


def cursor_state(cursor):
    return cursor.index, cursor.volume, sha256(cursor.heights).digest()


def stored(session, study, event):
    from qcam_core import mill_project, mill_receipt, mill_replay

    index = event - 1
    line = study.working.review.events[index].line
    project = mill_replay.capture(session, study, None, "working", index, line, "path")
    reviews = study.original.review, study.working.review
    encoded = mill_project.encode(project)
    receipt = mill_receipt.encode(project, *reviews, engine_sha256=sha256(b"Mill rapid QA").hexdigest())
    draft = mill_project.encode(mill_replay.draft(session, study.mode))
    counts = mill_receipt.run_counts(session.working.data, reviews[1])
    return encoded, receipt, draft, counts


def rotate(pins, oracle, rapid):
    from qcam_core import mill_local_stock as local, mill_project, mill_replay, mill_source, mill_study

    raw = pins["R"]
    source_moves, projections, coarse = oracle
    session = mill_source.Session.restore(raw, raw)
    study = mill_study.build(raw, raw, session.revision, "tplang")
    setup = local.Setup((-2, -2, -1), (52, 28, 1), 2, 125)
    preview = local.solve(study, raw, raw, setup)
    removal = preview.removal
    assert (removal.columns, removal.rows) == (432, 240)
    cursor, other = removal.cursor(), removal.cursor()
    other.seek(249)
    other_before = cursor_state(other)
    ledger = ledger_state(study, removal, (29930, 48903, 51053, 53202))
    held_records = (removal.offsets, removal.volumes, removal.feed_extents,
                    removal.ids, removal.before, removal.after)
    review = study.working.review
    saved = stored(session, study, 25)
    for expected, actual in zip(source_moves, review.events, strict=True):
        assert (actual.line, actual.kind) == (expected.line, expected.kind)
        if expected.kind in ("rapid", "feed"):
            for actual_point, expected_point in zip(
                    (actual.start_mm, actual.end_mm), (expected.start, expected.end), strict=True):
                for coordinate, value in zip(actual_point, expected_point, strict=True):
                    close(coordinate, value)

    below_events = below_pairs = 0
    for event, (mask, expected_pins) in projections.items():
        index = event - 1
        cursor.seek(index - 1)
        earlier = sha256(cursor.heights).digest()
        snapshot = capture_at(rapid, study, preview, cursor, event, raw)
        assert earlier == sha256(snapshot.heights).digest()
        position = cursor_state(cursor)
        result = rapid.compare(snapshot)
        assert result.snapshot is snapshot and cursor_state(cursor) == position
        assert cursor_state(other) == other_before
        check_mask(result, mask)
        below_events += result.below > 0
        below_pairs += result.below
        for key, expected in expected_pins.items():
            check_sample(result, key, expected)
    assert (below_events, below_pairs) == (8, 2542)

    held = compare_at(rapid, study, preview, cursor, 25, raw)
    assert held.focus_key == 52767
    assert tuple(key for key, mark in zip(held.ids, held.marks, strict=True) if mark == 4) == (52767, 53201, 53202)
    check_center(removal, 53202, (6.3125, 13.4375))
    expected = ("below", 1, .4270211567635883, 1, .4270211567635883, .9600314832235071, -.0399685167764929)
    sample = check_sample(held, 53202, expected)
    # Pin details must retain the correctly rounded center interval and
    # minimum for the actual binary64 endpoints. A threshold-only fast path
    # can classify a center correctly while discarding significant digits in
    # its entry fraction, face height or signed difference.
    with localcontext(prec=60):
        event = review.events[24]
        move = replace(source_moves[24], start=tuple(map(Decimal, event.start_mm)),
                       end=tuple(map(Decimal, event.end_mm)))
        equation = Quadratic.from_move(move)
        for key in (52767, 53201, 53202):
            row, col = divmod(key, removal.columns)
            x, y = (Decimal(n) + Decimal(".5") for n in (col, row))
            kind, interval = equation.crossing(x / 8 - 2, y / 8 - 2, ONE, XY_GUARD)
            assert kind == "inside"
            minimum, face = equation.minimum(interval)
            pin = held.sample(key)
            assert pin.prior_z == 1. and pin.kind == "below"
            assert pin_values(pin)[2:] == tuple(map(float, (*interval, minimum, face, face - ONE))), key
    stable = pin_values(sample)
    frozen(sample, "key", 0)
    frozen(held, "count", 0)
    frozen(held.snapshot, "heights", b"")
    assert len(repr(held.snapshot)) < 2048 and len(repr(held)) < 2048
    assert other.heights[29930] == removal.history(29930)[0][2]

    for event, prior in ((26, .400542), (27, .22798325232171154), (25, 1), (24, 1), (25, 1)):
        cursor.seek(event - 1)
        close(cursor.heights[53202], prior)
        assert pin_values(held.sample(53202)) == stable
        if event in (24, 25):
            result = compare_at(rapid, study, preview, cursor, event, raw)
            check_mask(result, projections[event][0])
            assert result is not held and result != held
            assert result.snapshot is not held.snapshot and result.snapshot != held.snapshot
            if event == 24:
                assert result.sample(51053).kind == "near"

    check_center(removal, 29930, (13.3125, 6.6875))
    last = compare_at(rapid, study, preview, cursor, 256, raw)
    expected = ("below", .8706223110767619, 0, .857898436317672,
                .857898436317672, .8042952884040695, -.0663270226726924)
    check_sample(last, 29930, expected)
    history = removal.history(29930)
    assert history[0][0] == 249
    close(history[0][2], .8706223110767619)
    move = source_moves[255]
    x, y = Decimal("13.3125"), Decimal("6.6875")
    for t in (ZERO, Decimal(".5"), ONE):
        px, py, pz = (a + t * (b - a) for a, b in zip(move.start, move.end, strict=True))
        assert (px - x) ** 2 + (py - y) ** 2 > 1 or pz >= Decimal(str(expected[1]))

    first = compare_at(rapid, study, preview, cursor, 11, raw).sample(48903)
    close(first.entry, .5763435968731889)
    close(first.exit, .8451894547433659)
    for pitch, (mask, expected_pins) in coarse.items():
        temporary = local.solve(study, raw, raw, replace(setup, pitch=pitch))
        result = compare_at(rapid, study, temporary, temporary.removal.cursor(), 25, raw)
        check_mask(result, mask)
        assert (result.count, result.below) == COARSE[pitch]
        for key, expected in expected_pins.items():
            check_sample(result, key, expected)
        assert pin_values(held.sample(53202)) == stable
    assert ledger_state(study, removal, (29930, 48903, 51053, 53202)) == ledger
    assert all(current is original for current, original in zip(held_records, (
        removal.offsets, removal.volumes, removal.feed_extents, removal.ids, removal.before, removal.after
    ), strict=True))
    assert cursor_state(other) == other_before
    assert stored(session, study, 25) == saved
    _, reopened, selection = mill_replay.resume(mill_project.decode(saved[0]))
    assert (reopened.key, selection) == (study.key, (24, 29))
    assert reopened.material is reopened.removal is reopened.coverage is None


def square(rapid, study, preview, raw):
    cursor = preview.removal.cursor()
    for event, keys, kind, top, face in (
        (3, (0,), "near", 0, 0),
        (4, (0, 1, 12, 13), "above", 0, 5),
        (11, (0, 1, 12, 13), "near", -3, -3),
    ):
        result = compare_at(rapid, study, preview, cursor, event, raw)
        ids, marks = sparse(result)
        assert tuple(ids) == keys and marks == bytes([KINDS.index(kind)]) * len(keys)
        assert result.focus_key == keys[0]
        for key in keys:
            pin = result.sample(key)
            assert (pin.kind, pin.prior_z, pin.face_z, pin.delta_z) == (kind, top, face, face - top)
            assert pin.minimum_t == pin.entry
            if event in (3, 11):
                assert (pin.entry, pin.exit, pin.minimum_t) == (0, 1, 0)


def boundaries(rapid, study, raw):
    from qcam_core import mill_local_stock as local

    # A E3 has a vertical projection at the origin. Translating this
    # one-center region lets the published tangent fixture bracket each guard.
    tangent = local.Setup((-.0625, -1.0625, -1), (.0625, -.9375, 1), 2, 125)
    for shift, kind in ((-1.25e-8, "outside"), (-.75e-8, "edge"), (0, "edge"),
                        (.75e-8, "edge"), (1.25e-8, "below")):
        lo, hi = tangent.lo, tangent.hi
        setup = replace(tangent, lo=(lo[0], lo[1] + shift, lo[2]), hi=(hi[0], hi[1] + shift, hi[2]))
        preview = local.solve(study, raw, raw, setup)
        result = compare_at(rapid, study, preview, preview.removal.cursor(), 3, raw)
        code = KINDS.index(kind)
        check_mask(result, bytes([code]))
        interval = (0, 1, 0, 0, -1) if kind == "below" else (None,) * 5
        check_sample(result, 0, (kind, 1, *interval))
        # For E4 the closest point to this center is the start endpoint.
        # Bracket the same guard where there is nonzero XY travel.
        endpoint = compare_at(rapid, study, preview, preview.removal.cursor(), 4, raw)
        if kind == "below":
            pin = endpoint.sample(0)
            assert (pin.kind, pin.entry, pin.minimum_t, pin.face_z, pin.delta_z) == ("above", 0, 0, 5, 4)
            assert 0 < pin.exit < 2e-8
            check_mask(endpoint, b"\x02")
        else:
            check_mask(endpoint, bytes([code]))
            check_sample(endpoint, 0, (kind, 1, None, None, None, None, None))

    narrow = replace(tangent, lo=(-.005, tangent.lo[1], -1), hi=(.005, tangent.hi[1], 1))
    preview = local.solve(study, raw, raw, narrow)
    assert (preview.removal.pitch_x, preview.removal.pitch_y) == (.01, .125)
    check_center(preview.removal, 0, (0, -1))
    check_mask(compare_at(rapid, study, preview, preview.removal.cursor(), 3, raw), b"\x05")

    offset = .5 ** .5
    for x, y, kind in ((.5 + offset, .5 - offset, "edge"), (-1, -1, "outside"), (2, 2, "outside")):
        # An interior tangency is unresolved. The other two centers are
        # on the supporting line, beyond the finite endpoints of the move.
        setup = replace(tangent, lo=(x - .05, y - .05, -1), hi=(x + .05, y + .05, 1))
        preview = local.solve(study, raw, raw, setup)
        result = compare_at(rapid, study, preview, preview.removal.cursor(), 4, raw)
        check_mask(result, bytes([KINDS.index(kind)]))
        check_sample(result, 0, (kind, 1, None, None, None, None, None))

    for top, kind in ((-1.25e-9, "above"), (-1e-9, "near"), (-.75e-9, "near"),
                      (0, "near"), (.75e-9, "near"), (1e-9, "near"),
                      (1.25e-9, "below"), (2, "below")):
        floor = 1 if top == 2 else -1
        setup = local.Setup((-.0625, -.0625, floor), (.0625, .0625, top), 2, 125)
        preview = local.solve(study, raw, raw, setup)
        result = compare_at(rapid, study, preview, preview.removal.cursor(), 3, raw)
        check_mask(result, bytes([KINDS.index(kind)]))
        check_sample(result, 0, (kind, top, 0, 1, 0, 0, -top))

    distant = local.Setup((80000, 80000, -1), (81000, 81000, 1), 2, 1000)
    preview = local.solve(study, raw, raw, distant)
    result = compare_at(rapid, study, preview, preview.removal.cursor(), 3, raw)
    ids, marks = sparse(result)
    assert not ids and marks == b"" and result.focus_key is None
    for key in (0, 999999):
        check_sample(result, key, ("outside", 1, None, None, None, None, None))
    cursor = preview.removal.cursor()
    cursor.seek(2)
    cursor.heights[0] = float("nan")
    snapshot = rapid.capture(study, preview, cursor, 2, source=raw, working=raw)
    polls = 0

    def bounded():
        nonlocal polls
        polls += 1
        return polls > 3

    fast = rapid.compare(snapshot, cancelled=bounded)
    assert fast.count == 0 and 2 <= polls <= 3
    refuse(lambda: fast.sample(0), "nonfinite height at outside pin")
    check_sample(fast, 999999, ("outside", 1, None, None, None, None, None))


def mark_limit(rapid, study, small, raw):
    from qcam_core import mill_local_stock as local

    times = []
    for width, height, count, last in ((128, 128, 16_384, 16383), (129, 128, 16_512, 16511),
                                       (960, 960, 502_660, 767067)):
        setup = replace(small.setup, hi=(width / 8, height / 8, 0), diameter=200, pitch=125)
        preview = local.solve(study, raw, raw, setup)
        grid = preview.removal
        assert (grid.columns, grid.rows) == (width, height)
        # Independent integer disk in sixteenth-millimetre XY units.
        expected = bytearray(width * height)
        for row in range(height):
            for col in range(width):
                if (2 * col + 1) ** 2 + (2 * row + 1) ** 2 < 1600 ** 2:
                    expected[row * width + col] = 3
        assert (expected.count(3), expected.rfind(3)) == (count, last)
        cursor = grid.cursor()
        cursor.seek(2)
        state = cursor_state(cursor)
        tracemalloc.start()
        try:
            snapshot = rapid.capture(study, preview, cursor, 2, source=raw, working=raw)
            _, capture_peak = tracemalloc.get_traced_memory()
            capture_used, _ = tracemalloc.get_traced_memory()
            tracemalloc.reset_peak()
            result = rapid.compare(snapshot)
            _, compare_peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        assert snapshot.heights == cursor.heights.tobytes()
        assert len(snapshot.heights) == width * height * array("d").itemsize
        assert capture_peak - len(snapshot.heights) < 256 * 1024, capture_peak
        assert compare_peak - capture_used < 384 * 1024, compare_peak - capture_used
        assert counts(result) == (count, 0, 0, count, 0, 0) and result.focus_key == 0
        if count == MARK_LIMIT:
            check_mask(result, expected)
        else:
            assert result.ids is result.marks is None
        for key in (0, last):
            check_sample(result, key, ("near", 0, 0, 1, 0, 0, 0))
        if width == 960:
            check_sample(result, 921599, ("outside", 0, None, None, None, None, None))
            start = perf_counter()
            measured = rapid.capture(study, preview, cursor, 2, source=raw, working=raw)
            split = perf_counter()
            measured_result = rapid.compare(measured)
            finish = perf_counter()
            assert counts(measured_result) == counts(result)
            assert cursor_state(cursor) == state
            times.append((split - start, finish - split, capture_peak, compare_peak - capture_used))
            del measured_result, measured
        del snapshot, result
    square(rapid, study, small, raw)
    return times[0]


def cancellation_and_grid_limits(rapid, study, small, raw):
    from qcam_core import mill_local_stock as local

    wide = local.Setup((-512, -.0625, -4), (512, .0625, 0), 1000, 125)
    assert wide.grid == (8192, 1)
    preview = local.solve(study, raw, raw, wide)
    removal = preview.removal
    cursor = removal.cursor()
    snapshot = capture_at(rapid, study, preview, cursor, 3, raw)
    state = cursor_state(cursor)

    def failing():
        raise LookupError("Intentional test failure")

    for callback in (False, lambda: None, lambda: 0, lambda: [False], failing):
        refuse(lambda: rapid.compare(snapshot, cancelled=callback), "invalid cancellation callback",
               reason="cancel")

    def count_until(stop):
        calls = 0

        def callback():
            nonlocal calls
            calls += 1
            return calls == stop

        return callback, lambda: calls

    sample_callback, polled = count_until(None)
    completed = rapid.compare(snapshot, cancelled=sample_callback)
    assert counts(completed) == (8000, 0, 0, 8000, 0, 0)
    assert completed.focus_key == 96
    assert polled() >= 2 + (completed.count - 1) // 512, polled()
    for stop in (1, 4, 4, polled()):
        callback, calls = count_until(stop)
        refuse(lambda: rapid.compare(snapshot, cancelled=callback), f"cancellation at poll {stop}",
               reason="cancel")
        assert calls() == stop
    assert cursor_state(cursor) == state
    retry = rapid.compare(snapshot)
    assert tuple(retry.ids) == tuple(completed.ids) and retry.marks == completed.marks

    exact = local.Setup(small.setup.lo, (200, 125, 0), 2, 125)
    assert exact.grid == (1600, 1000)
    preview = local.solve(study, raw, raw, exact)
    full = compare_at(rapid, study, preview, preview.removal.cursor(), 3, raw)
    assert len(full.snapshot.heights) == 12_800_000
    assert full.count == sum((2 * col + 1) ** 2 + (2 * row + 1) ** 2 < 16 ** 2
                             for row in range(8) for col in range(8))
    check_sample(full, 1_599_999, ("outside", 0, None, None, None, None, None))
    refuse(lambda: replace(wide, hi=(512.125, .0625, 0)), "8,193-column setup")
    refuse(lambda: replace(exact, hi=(200.125, 125, 0)), "1,601,000-center setup")


def cycles(pins, rapid):
    from qcam_core import mill_local_stock as local, mill_replay, mill_study

    raw = pins["B"]
    setup = local.Setup((274.4, 20.4, -5), (310.4, 56.4, 0), 2, 1000)
    series = []
    for record in (None, pins["B record"]):
        study = mill_study.build(raw, raw, 1, "explicit", record=record)
        preview = local.solve(study, raw, raw, setup)
        cursor = preview.removal.cursor()
        masks = []
        for event, visit, leg, count, kind in ((21, 1, 2, 4, "above"), (23, 1, 4, 4, "empty"),
                                              (27, 2, 4, 3, "empty")):
            result = compare_at(rapid, study, preview, cursor, event, raw)
            selected = result.snapshot.event
            assert (selected.line, selected.occurrence, selected.leg) == (33, visit, leg)
            assert mill_replay.position(study, "working", 33, event - 1) == (event - 1, 33)
            x, y = Decimal(10 + visit) * Decimal("25.4"), Decimal(visit) * Decimal("25.4")
            keys = tuple(row * 36 + col for row in range(36) for col in range(36)
                         if (Decimal("274.9") + col - x) ** 2 + (Decimal("20.9") + row - y) ** 2 < 1)
            assert keys == ((148, 149, 184, 185) if visit == 1 else (1074, 1109, 1110))
            ids, marks = sparse(result)
            assert tuple(ids) == keys and marks == bytes([KINDS.index(kind)]) * count
            assert result.focus_key == keys[0]
            for key in keys:
                at = 1 if event == 21 else 0
                face = 25.4 if event == 21 else -25.4
                check_sample(result, key, (kind, 0 if at else -5, 0, 1, at, face, face if at else None))
                assert result.sample(key).face_z == (selected.end_mm if at else selected.start_mm)[2]
            masks.append((keys, marks))
            if record is not None and event in (23, 27):
                row = (43, 47)[visit - 1]
                assert study.alignment.rows[event - 1] == row
                motion = next(i for i, item in enumerate(study.reference.motions) if item.record == row)
                assert mill_replay.position(study, "record", row, motion) == (motion, motion + 1)
        series.append(masks)
        unknown_start(rapid, study, preview, cursor, 6, raw)
    assert series[0] == series[1]


def unknown_start(rapid, study, preview, cursor, event, raw):
    index = event - 1
    assert study.working.review.events[index].start_mm is None
    cursor.seek(index)
    before = cursor_state(cursor)
    refuse(lambda: rapid.capture(study, preview, cursor, index, source=raw, working=raw), "unknown start",
           reason="start")
    assert cursor_state(cursor) == before


def refusals(pins, rapid, study, preview):
    from qcam_core import mill_local_stock as local, mill_material, mill_study

    raw = pins["A"]
    remove = preview.removal
    cursor = remove.cursor()
    cursor.seek(2)

    def capture(run=study, temporary=preview, selected=cursor, index=2, *, source=raw, working=raw):
        return rapid.capture(run, temporary, selected, index, source=source, working=working)

    state = cursor_state(cursor)
    snap = capture()
    valid = rapid.compare(snap)
    result_before = pin_values(valid.sample(0))
    for invalid in (False, True, -1, 2.0, "2", None, len(study.working.review.events)):
        refuse(lambda: capture(index=invalid), f"event index {invalid!r}")
    for invalid in (False, True, -1, 0.0, "0", None, remove.columns * remove.rows):
        refuse(lambda: valid.sample(invalid), f"sample key {invalid!r}")
    for invalid in (None, False, preview, remove):
        refuse(lambda: rapid.compare(invalid), f"snapshot type {type(invalid).__name__}")
    refuse(lambda: capture(temporary=None), "missing Preview")
    refuse(lambda: capture(temporary=remove), "Removal substituted for Preview")
    refuse(lambda: capture(selected=None), "missing Cursor")
    assert remove.offsets[2] == remove.offsets[3]
    assert remove.volumes[2] == remove.volumes[3]
    assert remove.feed_extents[2] is None
    assert cursor_state(cursor) == state

    cursor.seek(5)
    refuse(capture, "cursor on another event")
    refuse(lambda: capture(index=5), "feed instead of rapid")
    cursor.seek(2)
    other = local.solve(study, raw, raw, preview.setup)
    assert other.setup == preview.setup and other.removal == remove and other.removal is not remove
    wrong_cursor = other.removal.cursor()
    wrong_cursor.seek(2)
    refuse(lambda: capture(selected=wrong_cursor), "independently solved cursor at the same event")
    refuse(lambda: capture(temporary=other), "independently solved Preview at the same event")
    refuse(lambda: capture(temporary=replace(preview, removal=other.removal)), "unregistered Removal")
    refuse(lambda: capture(temporary=replace(preview, setup=replace(preview.setup))), "substituted Setup")

    for run in (mill_study.build(raw, raw, 1, "tplang"),
                mill_study.build(raw, raw, 2, "tplang"),
                mill_study.build(raw, raw, 1, "xy"),
                mill_study.build(pins["R"], raw, 1, "tplang")):
        refuse(lambda: capture(run=run), "different review identity")
    refuse(lambda: capture(source=pins["R"]), "different pinned original bytes")
    refuse(lambda: capture(working=pins["R"]), "different pinned working bytes")
    accepted = mill_study.build(pins["R"], raw, 1, "tplang")
    changed = local.solve(accepted, pins["R"], raw, preview.setup)
    changed_result = rapid.compare(capture_at(rapid, accepted, changed, changed.removal.cursor(), 3, raw,
                                              source=pins["R"]))
    assert accepted.working.review is not accepted.original.review
    assert (counts(changed_result), pin_values(changed_result.sample(0))) == (counts(valid), result_before)

    for heights in (array("d", [0]), array("f", cursor.heights), tuple(cursor.heights)):
        damaged = remove.cursor()
        damaged.seek(2)
        damaged.heights = heights
        refuse(lambda: capture(selected=damaged), "invalid native height buffer")
    for height in (float("nan"), float("inf"), -4.01, .01):
        damaged = remove.cursor()
        damaged.seek(2)
        damaged.heights[0] = height
        refuse(lambda: rapid.compare(capture(selected=damaged)), f"invalid consulted height {height!r}")

    offsets, volumes, feed_extents = remove.offsets, remove.volumes, remove.feed_extents
    for label, altered in (
        ("event offset length", replace(remove, offsets=offsets[:-1])),
        ("event volume length", replace(remove, volumes=volumes[:-1])),
        ("event extent length", replace(remove, feed_extents=feed_extents[:-1])),
        ("rapid write", replace(remove, offsets=offsets[:3] + (1,) + offsets[4:])),
        ("rapid volume change", replace(remove, volumes=volumes[:3] + (.5,) + volumes[4:])),
        ("rapid feed extent", replace(remove, feed_extents=feed_extents[:2] + ((0., 0.),) + feed_extents[3:])),
        ("mismatched pitch", replace(remove, pitch_x=remove.pitch_x / 2)),
        ("mismatched grid", replace(remove, rows=remove.rows - 1)),
    ):
        forged = replace(preview, removal=altered, _registered=altered)
        candidate = mill_material.Cursor(altered)
        candidate.index = 2
        refuse(lambda: capture(temporary=forged, selected=candidate), label)
    assert cursor_state(cursor) == state
    assert pin_values(valid.sample(0)) == result_before


def ineligible_paths(pins, rapid):
    from qcam_core import mill_local_stock as local, mill_study

    for name, mode, event, setup in (
        ("C", "xy", 3, local.Setup((-2, -2, -1), (52, 28, 1), 2, 125, interpolate_xy=True)),
        ("H", "xy_end", 2, local.Setup((53, -65, -5), (65, -53, 1), 2, 250, interpolate_xy=True)),
    ):
        raw = pins[name]
        record = pins["C record"] if name == "C" else None
        run = mill_study.build(raw, raw, 1, mode, record=record)
        preview = local.solve(run, raw, raw, setup)
        unknown_start(rapid, run, preview, preview.removal.cursor(), event, raw)

    base = local.Setup((0, 0, -4), (12, 12, 0), 2, 1000)
    for name, mode, reason in (("J", "xy", "end marker"), ("H", "xy", "stopped at line 20"),
                               ("G18", "explicit", "non-xy"), ("G19", "explicit", "non-xy")):
        raw = pins[name]
        run = mill_study.build(raw, raw, 1, mode)
        refuse(lambda: local.solve(run, raw, raw, base), f"ineligible {name}", reason=reason)

    raw = pins["F"]
    run = mill_study.build(raw, raw, 1, "tplang", material=pins["F stock"])
    assert run.original is run.working and run.coverage is not None
    refuse(lambda: local.solve(run, raw, raw, base), "paired F", reason="paired")
    cursor = run.removal.cursor()
    cursor.seek(69)
    refuse(lambda: rapid.capture(run, run.removal, cursor, 69, source=raw, working=raw),
           "paired Removal supplied for a temporary Preview")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("public_mill", type=Path)
    parser.add_argument("arc_candidates", type=Path)
    args = parser.parse_args()
    pins = pinned(args.public_mill, args.arc_candidates)
    try:
        oracle = frozen_oracle(pins["R"])
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from qcam_core import mill_local_stock as local, mill_rapid as rapid, mill_study

        assert (rapid.MARK_LIMIT, rapid.XY_GUARD_MM, rapid.Z_GUARD_MM) == (MARK_LIMIT, 1e-8, 1e-9)
        rotate(pins, oracle, rapid)
        cycles(pins, rapid)
        ineligible_paths(pins, rapid)

        raw = pins["A"]
        study = mill_study.build(raw, raw, 1, "tplang")
        preview = local.solve(study, raw, raw, local.Setup((0, 0, -4), (12, 12, 0), 2, 1000))
        square(rapid, study, preview, raw)
        refusals(pins, rapid, study, preview)
        boundaries(rapid, study, raw)
        cancellation_and_grid_limits(rapid, study, preview, raw)
        capture, compare, capture_peak, compare_peak = mark_limit(rapid, study, preview, raw)
    finally:
        assert pinned(args.public_mill, args.arc_candidates) == pins
    assert not any(name.startswith(("PySide6", "qcam_native")) for name in sys.modules)
    print(f"Mill rapid 960 × 960 capture {capture:.4f} s, compare {compare:.4f} s, "
          f"capture peak {capture_peak:,} bytes, compare extra peak {compare_peak:,} bytes")
    print("PASS Mill rapid comparison, source masks, pins, boundaries, history, cancellation and storage")


if __name__ == "__main__":
    main()

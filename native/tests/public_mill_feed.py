"""Compare selected-feed evidence to pinned public stock and exact cursor snapshots."""
import argparse
from array import array
from dataclasses import dataclass, replace
from hashlib import sha256
from itertools import accumulate
import json
from math import fsum, isclose
from pathlib import Path
from struct import pack
import sys
import tracemalloc

ROOT = Path(__file__).resolve().parents[1]
PINS = {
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
    "H": ("bug424_long.ngc",
          "61c9cb2fa8f87658f1b8c2e7af02c9a0fd25eb7df3a7dd3fd40ce538f334cbd4"),
    "J": ("g2-arc.gcode",
          "087814e847174be097090748f853d71ff2a6d10ea1ec9ecc0a5fbcad3b558aef"),
}
MARK_LIMIT = 16_384
H_MARKS = "507428b848a8043627fa47243b153175330e09ebe36a8b1ed49af86a52da8dfb"
C_MARKS = "ffcb37dc4fc98cb5e6d94628a979387ed7e4afae759c82e85201979f254ed9f2"


def pinned(public, candidates):
    result = {}
    for label, (relative, digest) in PINS.items():
        path = (candidates if label in ("H", "J") else public) / relative
        assert path.is_file(), f"Missing public pin {label}"
        raw = path.read_bytes()
        assert sha256(raw).hexdigest() == digest, f"Changed public pin {label}"
        result[label] = raw
    return result


def close(actual, expected):
    assert isclose(actual, expected, rel_tol=0, abs_tol=1e-7), (actual, expected)


def refusal(action, label):
    try:
        action()
    except ValueError:
        return
    raise AssertionError(f"Accepted {label}")


@dataclass(frozen=True, slots=True)
class Delta:
    """Compact expectations from two cursor heights, with no log-offset lookup."""

    count: int
    volume: float
    first: int
    deeper: int
    views: tuple[bytes, bytes, bytes]
    marks: bytes | None
    after: bytes
    pins: tuple[int, ...]


def changed_keys(before, after):
    """Skip equal blocks in the height snapshots, then compare exact doubles."""
    old, new = before.tobytes(), after.tobytes()
    size = before.itemsize
    for start in range(0, len(before), 1024):
        stop = min(len(before), start + 1024)
        if old[start * size:stop * size] != new[start * size:stop * size]:
            yield from (key for key in range(start, stop) if before[key] != after[key])


def expected_deltas(result, events):
    before, after = result.cursor(), result.cursor()
    floor, top = result.stock.lo[2], result.stock.hi[2]
    area = result.pitch_x * result.pitch_y
    expected = []
    for index, event in enumerate(events):
        before.seek(index - 1)
        after.seek(index)
        keys = array("I", changed_keys(before.heights, after.heights))
        old = array("d", (before.heights[key] for key in keys))
        new = array("d", (after.heights[key] for key in keys))
        assert all(floor <= b < a <= top for a, b in zip(old, new, strict=True))
        assert event.kind in ("feed", "arc") or not keys, (index, event.kind)
        first = old.count(top)
        marks = bytes(1 if z == top else 2 for z in old) if len(keys) <= MARK_LIMIT else None
        pins = (keys[0], keys[len(keys) // 2], keys[-1]) if keys else ()
        expected.append(Delta(len(keys), fsum(a - b for a, b in zip(old, new, strict=True)) * area,
                              first, len(keys) - first,
                              tuple(sha256(data).digest() for data in (keys, old, new)),
                              marks, sha256(after.heights).digest(), pins))
    return expected


def check_frame(feed, result, index, event, expected):
    frame = feed.frame(result, index)
    if event.kind not in ("feed", "arc"):
        assert frame is None, (index, event.kind)
        return
    assert isinstance(frame, feed.Feed) and frame.result is result and frame.index == index
    assert frame.count == expected.count, (index, frame.count, expected.count)
    close(frame.volume, expected.volume)
    for view, data, code, digest in zip((frame.ids, frame.before, frame.after),
                                       (result.ids, result.before, result.after),
                                       ("I", "d", "d"), expected.views, strict=True):
        assert isinstance(view, memoryview) and type(data) is bytes and view.obj is data
        assert view.readonly and view.c_contiguous and view.ndim == 1
        assert (view.format, view.itemsize, view.shape) == (code, array(code).itemsize, (frame.count,))
        assert sha256(view).digest() == digest, (index, code)
    assert frame.marks == expected.marks
    if expected.marks is None:
        assert frame.first is frame.deeper is None
    else:
        assert type(frame.marks) is bytes
        assert (frame.first, frame.deeper) == (expected.first, expected.deeper)
    for rank, key in zip((0, frame.count // 2, frame.count - 1), expected.pins):
        assert frame.sample(key) == (frame.before[rank], frame.after[rank]), (index, key)
    if frame.count < result.columns * result.rows:
        missing = next((key for key, value in enumerate(frame.ids) if key != value), frame.count)
        assert frame.sample(missing) is None, (index, missing)


def review_result(feed, study, result, jumps=()):
    review = study.working.review
    events = review.events
    assert len(events) + 1 == len(result.offsets) == len(result.volumes)
    buffers = (result.offsets, result.volumes, result.ids, result.before, result.after, result.feed_extents)
    state = (study.key, review.sha256, review.state)
    keys = tuple((e.line, e.occurrence, e.leg) for e in events)
    digests = tuple(sha256(blob).digest() for blob in buffers[2:5])
    expected = expected_deltas(result, events)
    totals = tuple(accumulate(delta.volume for delta in expected))
    witness, cursor = result.cursor(), result.cursor()
    witness.seek(len(events) // 2)
    seen = witness.index, witness.volume
    witness_digest = sha256(witness.heights).digest()

    def seek(indices):
        for index in indices:
            current = expected[index]
            cursor.seek(index)
            close(cursor.volume, totals[index])
            assert cursor.index == index and sha256(cursor.heights).digest() == current.after
            check_frame(feed, result, index, events[index], current)
            assert cursor.index == index and sha256(cursor.heights).digest() == current.after
            assert (witness.index, witness.volume) == seen

    seek(index - 1 for index in jumps)
    seek(range(0, len(events), 2))
    seek(reversed(range(1, len(events), 2)))
    cursor.seek(-1)
    seek(range(len(events)))
    seek(reversed(range(len(events))))
    close(fsum(delta.volume for delta in expected), result.volumes[-1])
    assert sha256(witness.heights).digest() == witness_digest
    assert all(getattr(result, name) is original for name, original in
               zip(("offsets", "volumes", "ids", "before", "after", "feed_extents"), buffers, strict=True))
    assert tuple(sha256(blob).digest() for blob in buffers[2:5]) == digests
    assert (study.key, review.sha256, review.state) == state
    assert review.events is events and tuple((e.line, e.occurrence, e.leg) for e in events) == keys
    return expected


def sparse_digest(frame):
    expanded = bytearray(frame.result.columns * frame.result.rows)
    for key, mark in zip(frame.ids, frame.marks, strict=True):
        expanded[key] = mark
    return sha256(expanded).hexdigest()


def artifacts(session, study, index, *, page="working", display="path"):
    from qcam_core import mill_project, mill_receipt, mill_replay

    event = study.working.review.events[index]
    project = mill_replay.capture(session, study, None, page, index, event.line, display)
    reviews = study.original.review, study.working.review
    encoded = mill_project.encode(project)
    receipt = mill_receipt.encode(project, *reviews, engine_sha256=sha256(b"Mill feed QA").hexdigest())
    summary = mill_receipt.run_counts(session.working.data, reviews[1])
    assert set(json.loads(encoded)["payload"]) == {
        "schema", "mode", "study_key", "page", "line", "event", "record", "material",
        "pitch", "display", "original", "working"}
    assert set(json.loads(receipt)) == {
        "schema", "project_pin", "study_key", "mode", "profile", "engine_sha256",
        "record_sha256", "original", "working", "selection", "reference", "exclusions"}
    assert set(summary) == {
        "lines", "last_line", "events", "motions", "ended", "blocker", "warnings", "unassessed_lines"}
    return encoded, receipt, summary


def mixed(pins, feed, study, local):
    from qcam_core import mill_project, mill_replay, mill_source
    from tests.public_mill_arc_stock import mixed_oracle

    raw = pins["H"]
    session = mill_source.Session.restore(raw, raw)
    accepted = study.build(raw, raw, session.revision, "xy_end")
    setup = local.Setup((53, -65, -5), (65, -53, 1), 2, 250, interpolate_xy=True)
    persisted = artifacts(session, accepted, 7)
    for pitch in (250, 1000):
        preview = local.solve(accepted, raw, raw, replace(setup, pitch=pitch))
        result = preview.removal
        ledgers, volumes, _ = mixed_oracle(raw, pitch=pitch / 1000)
        deltas = review_result(feed, accepted, result, (8, 7, 6, 8, 20, 8))
        for index, (event_writes, delta) in enumerate(zip(ledgers, deltas, strict=True)):
            close(result.volumes[index + 1], volumes[index])
            first = sum(old == 1 for _, old, _ in event_writes)
            assert (delta.first, delta.deeper) == (first, len(event_writes) - first)
            if event_writes:
                frame = feed.frame(result, index)
                for key, old, new in event_writes:
                    pair = frame.sample(key)
                    assert pair is not None, (index, key)
                    close(pair[0], old)
                    close(pair[1], new)
        short = feed.frame(result, 5)
        if pitch == 1000:
            assert (short.count, short.volume, short.first, short.deeper, short.marks) == (0, 0, 0, 0, b"")
            continue
        assert (sum(d.first for d in deltas), sum(d.deeper for d in deltas)) == (705, 451)
        assert tuple(short.ids) == (362, 458, 506, 600)
        close(short.volume, .25)
        assert deltas[6].first == 145
        assert (deltas[7].first, deltas[7].deeper, deltas[16].first) == (9, 47, 27)
        close(deltas[7].volume, 11.625597273)
        assert accepted.working.review.events[16].arc.turns == -1
        assert sparse_digest(feed.frame(result, 7)) == H_MARKS
        assert (53 + (756 % 48 + .5) / 4, -65 + (756 // 48 + .5) / 4) == (62.125, -61.125)
        assert feed.frame(result, 6).sample(756) == (1, 0)
        before, after = feed.frame(result, 7).sample(756)
        assert before == 0
        assert isclose(after, -.369412228378383, rel_tol=0, abs_tol=1e-12)
        assert feed.frame(result, 8).sample(756) is None
        assert feed.frame(result, 7).sample(1142)[0] == 1
        assert result.history(756)[:2] == ((6, 1., 0.), (7, before, after))
    assert artifacts(session, accepted, 7) == persisted
    _, resumed, selection = mill_replay.resume(mill_project.decode(persisted[0]))
    assert (resumed.key, selection) == (accepted.key, (7, 8))
    assert resumed.material is resumed.removal is None

    legacy = study.build(raw, raw, 1, "xy")
    assert legacy.working.review.blocker.line == 20
    refusal(lambda: local.solve(legacy, raw, raw, setup), "blocked H with old XY")
    raw_j = pins["J"]
    unended = study.build(raw_j, raw_j, 1, "xy_end")
    assert not unended.working.review.state.ended
    refusal(lambda: local.solve(unended, raw_j, raw_j, setup), "unended J")


def paired_record(pins, feed, study, local):
    from qcam_core import mill_replay, mill_source
    from tests.public_mill_arc_stock import semicircle

    for name, mode, setup, visits, jumps in (
        ("B", "explicit", local.Setup((274.4, 20.4, -5), (310.4, 56.4, 0), 2, 1000),
         (21, 25), (22, 26, 23, 22)),
        ("C", "xy", local.Setup((-2, -2, -1), (52, 28, 1), 2, 125, interpolate_xy=True),
         (3,), (4, 5, 4, 3)),
    ):
        raw, record = pins[name], pins[f"{name} record"]
        session = mill_source.Session.restore(raw, raw)
        previous = None
        for published in (None, record):
            accepted = study.build(raw, raw, session.revision, mode, record=published)
            result = local.solve(accepted, raw, raw, setup).removal
            deltas = review_result(feed, accepted, result, jumps)
            if previous is not None:
                assert result == previous and result is not previous
            previous = result
            if name == "B":
                assert accepted.working.index_at(17) is None
                inert = mill_replay.position(accepted, "working", 17, -1)
                assert inert[1] == 17 and accepted.working.review.events[inert[0]].line != 17
                for visit, (index, expected_ids) in enumerate(
                        zip(visits, ((148, 149, 184, 185), (1074, 1109, 1110))), 1):
                    event = accepted.working.review.events[index]
                    assert (event.line, event.occurrence, event.leg) == (33, visit, 3)
                    assert mill_replay.position(accepted, "working", 33, index) == (index, 33)
                    center = (10 + visit) * 25.4, visit * 25.4
                    disk = tuple(row * 36 + col for row in range(36) for col in range(36)
                                 if (274.4 + col + .5 - center[0]) ** 2
                                 + (20.4 + row + .5 - center[1]) ** 2 <= 1)
                    assert tuple(feed.frame(result, index).ids) == disk == expected_ids
                    assert (deltas[index].first, deltas[index].deeper) == (len(disk), 0)
                    close(deltas[index].volume, (20, 15)[visit - 1])
                assert all(feed.frame(result, i) is None for i in range(22, 25))
            else:
                curve = semicircle("small.metric")
                expected_ids = tuple(row * 432 + col for row in range(240) for col in range(432)
                                     if curve.covers(-2 + (col + .5) / 8, -2 + (row + .5) / 8, 1))
                frame = feed.frame(result, 3)
                assert tuple(frame.ids) == expected_ids and (frame.first, frame.deeper) == (10_261, 0)
                close(frame.volume, 160.328125)
                assert sparse_digest(frame) == C_MARKS
                assert deltas[3].after == deltas[4].after and feed.frame(result, 4) is None
            if published:
                rows = tuple(accepted.alignment.rows[i] for i in visits)
                assert rows == ((42, 46) if name == "B" else (10,))
                for index, row in zip(visits, rows, strict=True):
                    motion = next(i for i, m in enumerate(accepted.reference.motions) if m.record == row)
                    saved = mill_replay.capture(session, accepted, record, "record", motion, motion + 1, "path")
                    assert mill_replay.position(accepted, "record", saved.line, saved.event) == (motion, motion + 1)
                    event = accepted.working.review.events[index]
                    assert mill_replay.position(accepted, "working", event.line, index) == (index, event.line)
                    assert feed.frame(result, index).result is result


def malformed(feed, result):
    index = 5
    frame = feed.frame(result, index)
    assert not hasattr(frame, "__dict__")
    same_data = replace(result)
    assert same_data == result and same_data is not result
    assert feed.frame(same_data, index) != frame
    assert feed.frame(same_data, index).result is same_data
    try:
        frame.index = 6
    except AttributeError:
        pass
    else:
        raise AssertionError("Mutable feed frame")
    for invalid in (False, True, -1, len(result.offsets) - 1, 5., "5", None):
        refusal(lambda: feed.frame(result, invalid), f"event index {invalid!r}")
    for invalid in (False, True, -1, result.columns * result.rows, 0., "0", None):
        refusal(lambda: frame.sample(invalid), f"sample key {invalid!r}")
    refusal(lambda: feed.frame(object(), index), "non-Removal")
    start = result.offsets[index]
    z = start * array("d").itemsize
    key = start * array("I").itemsize
    offsets = list(result.offsets)
    offsets[index + 1] = -1
    for label, altered in (
        ("truncated ID buffer", replace(result, ids=result.ids[:-1])),
        ("truncated before buffer", replace(result, before=result.before[:-8])),
        ("mutable after buffer", replace(result, after=bytearray(result.after))),
        ("empty grid", replace(result, columns=0)),
        ("negative offset", replace(result, offsets=tuple(offsets))),
        ("nonfinite height", replace(result, after=result.after[:z] + pack("d", float("nan")) + result.after[z + 8:])),
        ("lowering below floor", replace(result, after=result.after[:z] + pack("d", -5.) + result.after[z + 8:])),
        ("non-lowering", replace(result, after=result.after[:z] + result.before[z:z + 8] + result.after[z + 8:])),
        ("out-of-grid ID", replace(result, ids=result.ids[:key] + pack("I", 144) + result.ids[key + 4:])),
        ("duplicate ID", replace(result, ids=result.ids[:key] + result.ids[key + 4:key + 8] + result.ids[key + 4:])),
    ):
        refusal(lambda: feed.frame(altered, index), label)
    # A malformed height in a different event must never be read for E6.
    later = result.offsets[index + 1] * array("d").itemsize
    remote = replace(result, after=result.after[:later] + pack("d", float("nan")) + result.after[later + 8:])
    assert tuple(feed.frame(remote, index).ids) == tuple(frame.ids)
    refusal(lambda: feed.frame(remote, index + 1), "malformed selected height")


def squares(pins, feed, study, local):
    raw = pins["A"]
    accepted = study.build(raw, raw, 1, "tplang")
    setup = local.Setup((0, 0, -4), (12, 12, 0), 2, 1000)
    result = local.solve(accepted, raw, raw, setup).removal
    deltas = review_result(feed, accepted, result, (6, 11, 10, 13, 6))
    assert tuple(d.first for d in deltas[5:10]) == (4, 20, 20, 20, 16)
    assert not any(d.deeper for d in deltas)
    assert all(feed.frame(result, i) is None for i in range(10, 13))
    malformed(feed, result)
    for width, height, count, volume in ((128, 128, 16_384, 768), (129, 128, 16_512, 774),
                                         (960, 960, 515_524, 24_165.1875)):
        stress = replace(setup, hi=(width / 8, height / 8, 0), diameter=200, pitch=125)
        removal = local.solve(accepted, raw, raw, stress).removal
        assert (removal.columns, removal.rows) == (width, height)
        review_result(feed, accepted, removal, (6, 11, 13, 6))
        expected = array("I", (row * width + col for row in range(height) for col in range(width)
                               if (2 * col + 1 - 16) ** 2 + (2 * row + 1 - 16) ** 2 <= 1600 ** 2))
        # Assess allocation only after the solver and oracle have released their temporaries.
        tracemalloc.start()
        try:
            frame = feed.frame(removal, 5)
            assert frame.sample(0) == (0, -3)
            assert frame.sample(expected[-1]) == (0, -3)
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        assert frame.ids == memoryview(expected) and frame.count == len(expected) == count
        close(frame.volume, volume)
        if count <= MARK_LIMIT:
            assert frame.marks == b"\x01" * count and (frame.first, frame.deeper) == (count, 0)
        else:
            assert frame.marks is frame.first is frame.deeper is None and peak < 64 * 1024, peak
        if width == 960:
            assert expected[-1] == 774755 and frame.sample(width * height - 1) is None
            old = removal.after
            assert frame.sample(0) == (0, -3)
            # Above the limit, defer local validation to the matched pin.
            corrupt = replace(removal, after=pack("d", float("nan")) + old[8:])
            unpainted = feed.frame(corrupt, 5)
            assert unpainted.sample(774755) == (0, -3)
            refusal(lambda: unpainted.sample(0), "invalid matched pin above limit")
        small = feed.frame(result, 5)
        assert small.result is result and (small.first, small.deeper, small.marks) == (4, 0, b"\x01" * 4)


def paired_stock(pins, feed, study, local):
    from qcam_core import mill_source
    from tests.public_mill_arc_stock import linear_depth

    raw, material = pins["F"], pins["F stock"]
    session = mill_source.Session.restore(raw, raw)
    accepted = study.build(raw, raw, session.revision, "tplang", material=material)
    result = accepted.removal
    assert accepted.original is accepted.working and accepted.coverage is not None and accepted.pitch == 250
    persisted = artifacts(session, accepted, 70, page="original", display="stock")
    refusal(lambda: local.solve(accepted, raw, raw, local.Setup((0, 0, -4), (12, 12, 0), 2, 1000)),
            "temporary stock for paired original")
    review_result(feed, accepted, result, (71, 70, 71, 287, 71))
    assert (result.columns, result.rows) == (600, 600)
    # E70 plunged at (-50, -50). E71 traverses to (50, -50) after that plunge.
    ids = []
    for row in range(90, 110):
        for col in range(90, 510):
            x, y = -75 + (col + .5) / 4, -75 + (row + .5) / 4
            covered = linear_depth(x, y, .5, (-50, -50, -3), (50, -50, -3)) is not None
            if covered and (x + 50) ** 2 + (y + 50) ** 2 > .25:
                ids.append(row * 600 + col)
    frame = feed.frame(result, 70)
    assert list(frame.ids) == ids and (frame.first, frame.deeper) == (1600, 0)
    assert frame.sample(ids[0]) == (0, -3)
    close(frame.volume, 300)
    finer = study.refine(accepted, raw)
    assert finer.original is accepted.original and finer.working is accepted.working
    assert finer.pitch == 125 and finer.coverage is not None and finer.removal is not result
    assert feed.frame(finer.removal, 70).result is finer.removal
    assert artifacts(session, accepted, 70, page="original", display="stock") == persisted


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("public_mill", type=Path)
    parser.add_argument("arc_candidates", type=Path)
    args = parser.parse_args()
    sys.path.insert(0, str(ROOT))
    from qcam_core import mill_feed, mill_local_stock, mill_study

    pins = pinned(args.public_mill, args.arc_candidates)
    assert mill_feed.MARK_LIMIT == MARK_LIMIT
    try:
        for case in (mixed, paired_record, squares, paired_stock):
            case(pins, mill_feed, mill_study, mill_local_stock)
    finally:
        assert pinned(args.public_mill, args.arc_candidates) == pins
    assert not any(name == "PySide6" or name.startswith("PySide6.") for name in sys.modules)
    print("PASS Mill selected feed, exact pins, history, replay and mark limits")


if __name__ == "__main__":
    main()

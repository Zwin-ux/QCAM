"""Check interpolated XY stock against immutable public programs, without Qt."""
import argparse
from array import array
from collections import Counter
from dataclasses import dataclass, replace
from hashlib import sha256
import json
from math import asin, atan2, cos, dist, hypot, isclose, pi, sin, sqrt, tau
from pathlib import Path
import re
import sys
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
GOOD = Path("linuxcnc/tests/interp/good")
VARIANTS = {
    "small.metric": ("e9d0dcf149f31edf40506beb3071ae6736f443e4c34d458d6e522aab1f6d058a",
                     "b2ed9540fd37e1776b54bb0dce499f974460f2f95119bf42fd23186bcbb8af2b"),
    "small.imperial": ("c547d76732062f503f210fb105b3cdfaec2671418107850003d74e97789078c4",
                       "8b637ac5d4276578fa81da634e6f5265c0eb827682f702f935f88efb8457e5c2"),
    "medium.metric": ("7971bf0613998f9c9e2d4293f99640637be57a98ea5f984c9531feafc85e54a3",
                      "79c8b78a27f3f3d1dacb80ff4e69362bf62ca13fda9b02316a1518868a5248aa"),
    "medium.imperial": ("72cf55cdd1e47c5abd7e2d173c6d18179f8c76c611d6c4e9bc6a6b47bd3328b9",
                        "1a228720f3126454b27b7baa5d5675a41e04f1040d4f0d80fc5e20ed1706ab3c"),
    "big.metric": ("8790523ccf6fcf471359cc4db01e56287d34a4fa5e0c536a8f9b0a6a55d608f5",
                   "be1d4d339a5f2ba78e3cd9233675e88e00d0b4c6fc15b8d39449b73ab0f78588"),
    "big.imperial": ("6c10c0966bc5095554020ff4f0f600c794a406f7d91f49c830b5689b3fbd648e",
                     "ccef802ddd2b1cda074dab14bdaeda6da33aec5e409684151d2897387491e0fa"),
}
CANDIDATES = {
    "H": ("bug424_long.ngc", "61c9cb2fa8f87658f1b8c2e7af02c9a0fd25eb7df3a7dd3fd40ce538f334cbd4"),
    "J": ("g2-arc.gcode", "087814e847174be097090748f853d71ff2a6d10ea1ec9ecc0a5fbcad3b558aef"),
}
OTHER_PINS = {
    "A": ("camotics/tests/tplTests/SquareTest/expect/stdout",
          "bdc846019d398f837cc8875c67d785d2631885a91aa5a297be94379df216bc58"),
    "D": ("linuxcnc/tests/interp/cam-nisley/cam.ngc",
          "53b44dd2d014595eaccae098364aaf904fbd27bc2278bf3f368536a961972a4a"),
    "E": ("linuxcnc/tests/interp/g81/g18/g98/g18-g98-g81.ngc",
          "6dafd834152dac05567e526de0614074eb92b1b9228954417547bcc025ce3fdb"),
    "F": ("camotics/tests/tplTests/StarTest/expect/stdout",
          "97f4176de479deabe512a768c3c116272a132e0a03a8bf420553c139ea3c6a5b"),
}
STUDY_KEYS = {
    "explicit": "e7dc1aeb270b43d615e69017744cf7c6f2872f6083c4e4f2000f1c1bb5ebd7a0",
    "xy": "ddadc24313ce2c34226b6d885ab0f524443188e914aad86b98383db81c02c8d4",
    "xy_end": "a2d330ef9e192590e3772e46e66b54bcc490d54b684c51018079cb618ec2a794",
}
MIXED_BOUNDS = ((53, -65, -5), (65, -53, 1), 2)
MIXED_WRITES = (0, 0, 2, 224, 180, 4, 145, 56, 57, 90, 58, 57, 58, 59, 60, 59, 27, 14, 6, 0)
NUMBER_WORD = re.compile(rb"([A-Z])([+-]?(?:\d+(?:\.\d*)?|\.\d+))")


def pinned(root, candidates):
    paths = {name: (candidates / path, digest) for name, (path, digest) in CANDIDATES.items()}
    paths.update({name: (root / path, digest) for name, (path, digest) in OTHER_PINS.items()})
    for variant, (source, record) in VARIANTS.items():
        path = root / GOOD / f"good-arc.{variant}.center-format.ngc"
        paths[variant] = path, source
        paths[f"{variant} record"] = path.with_suffix(".ngc.expected"), record
    result = {}
    for name, (path, expected) in paths.items():
        raw = path.read_bytes()
        assert sha256(raw).hexdigest() == expected, f"Changed public pin {name}"
        result[name] = raw
    return result


def close(actual, expected, tolerance=1e-9):
    assert isclose(actual, expected, rel_tol=0, abs_tol=tolerance), (actual, expected)


def refusal(action, words=()):
    try:
        action()
    except ValueError as exc:
        message = str(exc).casefold()
        assert message and (not words or any(word in message for word in words)), message
    else:
        raise AssertionError("Invalid request was accepted")


@dataclass(frozen=True)
class PolarSweep:
    """Independent polar representation of one pinned curve in program mm."""

    center: tuple
    radii: tuple
    start: float
    sweep: float

    @classmethod
    def from_words(cls, before, after, offset, direction):
        center = tuple(p + q for p, q in zip(before[:2], offset))
        radii = tuple(dist(p[:2], center) for p in (before, after))
        first, last = (atan2(p[1] - center[1], p[0] - center[0]) for p in (before, after))
        return cls(center, radii, first, direction * ((last - first) * direction % tau))

    def point(self, t):
        x, y = self.center
        first, last = self.radii
        radius = first + (last - first) * t
        theta = self.start + self.sweep * t
        return x + radius * cos(theta), y + radius * sin(theta)

    def margin(self, x, y, radius, lo=0., hi=1.):
        """Use distance to the mean-radius sector and bound the radial difference."""
        u, v = x - self.center[0], y - self.center[1]
        first, last = self.radii
        mid_radius = first + (last - first) * (lo + hi) / 2
        rad_error = abs(last - first) * (hi - lo) / 2
        angle = self.start + self.sweep * lo
        span = self.sweep * (hi - lo)
        sign = 1 if span > 0 else -1
        projection = (atan2(v, u) - angle) * sign % tau
        if projection <= abs(span):
            distance = abs(hypot(u, v) - mid_radius)
        else:
            distance = min(hypot(u - mid_radius * cos(a), v - mid_radius * sin(a))
                           for a in (angle, angle + span))
        return radius - distance, rad_error

    def covers(self, x, y, radius, lo=0., hi=1.):
        gap, uncertainty = self.margin(x, y, radius, lo, hi)
        if gap > uncertainty + 1e-12:
            return True
        if gap < -uncertainty - 1e-12:
            return False
        assert hi - lo > 2 ** -32, (x, y, radius)
        mid = (lo + hi) / 2
        return self.covers(x, y, radius, lo, mid) or self.covers(x, y, radius, mid, hi)


def mixed_geometry(raw):
    """Extract only the coordinates of the frozen H fixture for the reference calculation."""
    xyz, motion = (0., 0., 0.), None
    result = {}
    for line, text in enumerate(raw.upper().splitlines(), 1):
        words = {key: float(value) for key, value in NUMBER_WORD.findall(text)}
        motion = int(words.get(b"G", motion))
        if motion not in (1, 2, 3):
            continue
        finish = tuple(words.get(axis, v) for axis, v in zip((b"X", b"Y", b"Z"), xyz))
        curve = None
        if motion in (2, 3):
            curve = PolarSweep.from_words(xyz, finish, (words[b"I"], words[b"J"]),
                                          1 if motion == 3 else -1)
        result[line - 1] = xyz, finish, curve
        xyz = finish
        if line == 19:  # The following source row is the literal end marker.
            break
    return result


def linear_depth(x, y, radius, start, end):
    """Intersect the quadratic disk inequality with t in [0, 1]."""
    ax, ay, az = start
    bx, by, bz = end
    dx, dy = bx - ax, by - ay
    px, py = ax - x, ay - y
    aa = dx * dx + dy * dy
    bb = 2 * (px * dx + py * dy)
    cc = px * px + py * py - radius * radius
    discriminant = bb * bb - 4 * aa * cc
    if discriminant < 0:
        return None
    if not aa:
        return min(az, bz) if cc <= 0 else None
    root = sqrt(discriminant)
    lo = max(0., (-bb - root) / (2 * aa))
    hi = min(1., (-bb + root) / (2 * aa))
    if lo > hi:
        return None
    return az + (bz - az) * (lo if bz >= az else hi)


def mixed_oracle(raw, floor=-5, pitch=.25):
    motions = mixed_geometry(raw)
    count = round(12 / pitch)
    samples = tuple((53 + (x + .5) * pitch, -65 + (y + .5) * pitch)
                    for y in range(count) for x in range(count))
    field = [1.] * len(samples)
    ledgers, volumes, frames = [], [], []
    volume = 0.
    for index in range(20):
        changes = []
        if index in motions:
            start, end, curve = motions[index]
            for key, (x, y) in enumerate(samples):
                if curve is None:
                    tip = linear_depth(x, y, 1., start, end)
                else:
                    gap, uncertainty = curve.margin(x, y, 1.)
                    minimum_margin = .000099 if pitch == .25 else 0.
                    assert abs(gap) - uncertainty > minimum_margin
                    tip = start[2] if gap > 0 else None
                if tip is not None and max(floor, tip) < field[key]:
                    after = max(floor, tip)
                    changes.append((key, field[key], after))
                    volume += (field[key] - after) * pitch * pitch
                    field[key] = after
        ledgers.append(changes)
        volumes.append(volume)
        frames.append(tuple(field))
    return ledgers, volumes, frames


def terminal_rows(review, legacy, blocks):
    """Exercise row grammar alone; the full-document checks use unchanged files."""
    initial = review.rows[18].state

    def parse(text, profile=review.profile, state=initial):
        return blocks._assess_row(text, 20, state, review.limits, None, profile)

    for text in ("M30", "m30", "\t (ordinary) m30 (ordinary)", "M30; ordinary"):
        ended, events = parse(text)
        assert ended == replace(initial, ended=True)
        assert [(e.kind, e.start_mm, e.end_mm, e.arc) for e in events] == [("end", None, None, None)]
    rejected = ("M+30", "M030", "M30.0", "M30.", "M 30", "M3(comment)0",
                "M30 M30", "M30M2", "M30 X0", "G1 M30", "M30 (DEBUG,message)",
                "(DEBUG,message) M30", "M30 (unclosed")
    for text in rejected + ("M30", "m30"):
        profile = legacy if text in ("M30", "m30") else review.profile
        try:
            parse(text, profile)
        except blocks._Blocked:
            pass
        else:
            raise AssertionError(f"Unexpected row outcome for {text!r} in {profile}")

    ended, _ = parse("M30")
    assert parse(" (inert) ; inert", state=ended) == (ended, ())
    for text in ("M30", "M2", "X7", "(DEBUG,message)"):
        try:
            parse(text, state=ended)
        except blocks._Blocked as exc:
            assert exc.code == "after_end", (text, exc.code)
        else:
            raise AssertionError(f"Accepted active row after end: {text!r}")
    for profile in (review.profile, legacy):
        assert parse("M2", profile)[0] == ended
    assert parse("%", blocks.GENERATOR, blocks.GENERATOR_START)[0].ended
    assert parse("M30", blocks.EXAMPLE, blocks.EXAMPLE_START)[0].ended


def interpretation(h, j, blocks, study, project, replay, receipt, source):
    assert study.suggested(sha256(h).hexdigest()) == study.suggested(sha256(j).hexdigest()) == "explicit"
    assert tuple(study.MODES) == ("explicit", "xy", "xy_end", "tplang", "project", "nominal_xyz")
    name, profile, initial, _ = study.MODES["xy_end"]
    assert name == "Absolute · XY · M30"
    assert profile == blocks.CURVES_XY_END == "linuxcnc-2.9.10-review-xy-end-v1"
    assert initial == blocks.State(distance="G90", plane="G17")
    refusal(lambda: blocks.evaluate(h, revision=1, profile=profile, initial=blocks.State()))
    refusal(lambda: blocks.evaluate(h, revision=1, profile=profile,
                                    initial=replace(initial, position_mm=(0., 0., 0.))))
    session = source.Session.restore(h, h)
    studies = {mode: study.build(h, h, session.revision, mode) for mode in STUDY_KEYS}
    assert {mode: s.key for mode, s in studies.items()} == STUDY_KEYS
    explicit, legacy, mixed = (studies[mode].working.review for mode in STUDY_KEYS)
    assert (explicit.last_line, explicit.blocker.line, len(explicit.events)) == (1, 2, 1)
    assert (legacy.last_line, legacy.blocker.line, len(legacy.events)) == (19, 20, 19)
    assert not legacy.state.ended
    assert mixed.last_line == len(mixed.rows) == len(mixed.events) == 20
    assert mixed.blocker is None and mixed.state.ended
    assert legacy.events == mixed.events[:-1]
    assert [(e.line, e.occurrence, e.leg) for e in mixed.events] == [(i, 1, 1) for i in range(1, 21)]
    assert Counter(e.kind for e in mixed.events) == {"state": 1, "rapid": 1, "feed": 12, "arc": 5, "end": 1}
    assert mixed.events[1].start_mm is None
    assert [(e.line, e.arc.turns) for e in mixed.events if e.arc] == [(5, 1), (6, 1), (7, 1), (17, -1), (18, -1)]
    final = mixed.events[-1]
    assert final.kind == "end" and final.start_mm is final.end_mm is final.feed_mm_min is final.arc is None
    assert mixed.rows[-1].state == replace(mixed.rows[-2].state, ended=True)
    terminal_rows(mixed, legacy.profile, blocks)

    for mode, index, other in (("xy", 18, "xy_end"), ("xy_end", 19, "xy")):
        active = studies[mode]
        saved = replay.capture(session, active, None, "working", index, 20, "path")
        expected_event = -1 if mode == "xy" else 19
        assert (saved.line, saved.event) == (20, expected_event)
        encoded = project.encode(saved)
        assert json.loads(encoded)["payload"]["schema"] == "qcam.mill-review/2"
        restored = project.decode(encoded)
        assert restored == saved
        recovered, run, cursor = replay.resume(restored)
        assert (run.mode, run.key, cursor, recovered.selection) == (mode, STUDY_KEYS[mode], (index, 20), 20)
        assert run.removal is None and run.material is None
        assert (run.working.review.blocker.line if run.working.review.blocker else None) == (20 if mode == "xy" else None)
        refusal(lambda: replay.resume(replace(restored, mode=other)))
        refusal(lambda: replay.resume(replace(restored, event=19 if expected_event == -1 else -1)))

        draft = replay.draft(session, mode)
        _, draft_run, position = replay.resume(project.decode(project.encode(draft)))
        assert draft_run.mode == mode and draft_run.key == STUDY_KEYS[mode] and position is None

        engine = sha256(b"Independent receipt test identity").hexdigest()
        reviews = active.original.review, active.working.review
        proof = receipt.encode(restored, *reviews, engine_sha256=engine)
        body = json.loads(proof)
        assert body["schema"] == "qcam.mill-receipt/3" and body["mode"] == mode
        assert body["selection"]["ordinal"] == (20 if mode == "xy_end" else None)
        assert receipt.verify(proof, restored, *reviews, engine_sha256=engine)
        refusal(lambda: receipt.encode(replace(restored, mode=other), *reviews, engine_sha256=engine))
        altered = proof.replace(f'"mode":"{mode}"'.encode(), f'"mode":"{other}"'.encode())
        refusal(lambda: receipt.verify(altered, restored, *reviews, engine_sha256=engine))
        refusal(lambda: receipt.verify(proof, restored, *reviews, engine_sha256="0" * 64))

    missing = {}
    explicit_j = study.build(j, j, 1, "explicit").working.review
    assert explicit_j.blocker.line == 2
    for mode in ("xy", "xy_end"):
        active = study.build(j, j, 1, mode)
        missing[mode] = active
        valid = active.working.review
        assert valid.last_line == len(valid.events) == 10 and not valid.state.ended and valid.blocker is None
        assert Counter(e.kind for e in valid.events) == {"state": 1, "rapid": 1, "feed": 6, "arc": 2}
        assert [(e.line, e.arc.turns) for e in valid.events if e.arc] == [(7, -1), (9, -1)]
        for line, index in ((7, 6), (9, 8), (7, 6), (10, 9)):
            assert replay.position(active, "working", line, index) == (index, line)
    return studies, missing


def compare_mixed(removal, raw, material, floor=-5, pitch=.25):
    expected, volumes, frames = mixed_oracle(raw, floor, pitch)
    changes = [index for index, writes in enumerate(expected) if writes]
    assert (removal.columns, removal.rows) == (round(12 / pitch),) * 2
    assert removal.pitch_x == removal.pitch_y == pitch
    assert len(removal.offsets) == len(removal.volumes) == 21
    assert len(removal.feed_extents) == 20
    assert removal.offsets[0] == removal.volumes[0] == 0
    ids = memoryview(removal.ids).cast("I")
    before = memoryview(removal.before).cast("d")
    after = memoryview(removal.after).cast("d")
    for index, writes in enumerate(expected):
        lo, hi = removal.offsets[index:index + 2]
        assert list(ids[lo:hi]) == [key for key, _, _ in writes], (index, "row-major writes")
        change = material.event_change(removal, index)
        assert change.feed == (2 <= index <= 18) and change.cells == len(writes)
        assert change.previous == max((i for i in changes if i < index), default=None)
        assert change.following == min((i for i in changes if i > index), default=None)
        close(removal.volumes[index + 1], volumes[index], 1e-7)
        close(change.volume, volumes[index] - (volumes[index - 1] if index else 0), 1e-7)
        for position, (_, old, new) in enumerate(writes, lo):
            close(before[position], old)
            close(after[position], new)

    cursor = removal.cursor()
    for index in (19, 6, 4, -1, 5, 7, 16, 18, 19, -1):
        cursor.seek(index)
        frame = frames[index] if index >= 0 else (1.,) * (removal.rows * removal.columns)
        for actual, predicted in zip(cursor.heights, frame, strict=True):
            close(actual, predicted)
    return removal


def mixed_stock(studies, raw, local, material):
    active = studies["xy_end"]
    setup = local.Setup(*MIXED_BOUNDS, interpolate_xy=True)
    default = replace(setup, interpolate_xy=False)
    assert local.reason(active, interpolate_xy=True) == ""
    assert "arc" in local.reason(active).casefold()
    refusal(lambda: local.solve(active, raw, raw, default), ("arc",))
    for mode, line in (("explicit", 2), ("xy", 20)):
        for consent in (False, True):
            assert f"line {line}" in local.reason(studies[mode], interpolate_xy=consent).casefold()
        refusal(lambda: local.solve(studies[mode], raw, raw, setup), (f"line {line}",))
    result = local.solve(active, raw, raw, setup)
    assert result.setup.interpolate_xy and result.removal.stock is result.setup
    assert result.current(active, raw, raw, setup)
    assert not result.current(active, raw, raw, default)
    assert not replace(result, setup=replace(setup)).current(active, raw, raw, setup)
    assert not replace(result, removal=replace(result.removal)).current(active, raw, raw, setup)
    assert not result.current(studies["xy"], raw, raw, setup)
    removal = compare_mixed(result.removal, raw, material)
    assert removal.stock.volume == 864
    assert tuple(b - a for a, b in zip(removal.offsets, removal.offsets[1:])) == MIXED_WRITES
    assert removal.offsets[-1] == 1156 and len(set(memoryview(removal.ids).cast("I"))) == 705
    assert removal.history(362) == ((5, 1., 0.),)
    history = removal.history(756)
    assert len(history) == 2 and history[0] == (6, 1., 0.) and history[1][:2] == (7, 0.)
    close(history[1][2], -.3694122284)
    for line, volume in ((4, 14.125), (5, 25.375), (6, 25.625), (7, 34.6875),
                         (16, 72.7593799102), (17, 80.3446924102), (18, 84.2778174102),
                         (19, 85.9634424102), (20, 85.9634424102)):
        close(removal.volumes[line], volume)

    sixth = material.event_change(removal, 5)
    assert sixth.feed and sixth.cells == 4
    close(sixth.floor, 5)
    close(sixth.side, 1.2179618932, 1e-8)
    close(material.event_change(removal, 16).floor, 1.505)
    clipped = local.solve(active, raw, raw, replace(setup, lo=(53, -65, -2)))
    compare_mixed(clipped.removal, raw, material, floor=-2)
    close(clipped.removal.volumes[-1], 68.5347246845)
    coarse = local.solve(active, raw, raw, replace(setup, pitch=1000))
    compare_mixed(coarse.removal, raw, material, pitch=1.)
    assert len({result.key, clipped.key, coarse.key}) == 3
    assert not result.current(active, raw, raw, coarse.setup)
    no_change = material.event_change(coarse.removal, 5)
    assert no_change.feed and no_change.cells == no_change.volume == 0
    close(no_change.side, sixth.side)
    close(no_change.floor, sixth.floor)
    close(coarse.removal.volumes[-1], 84.2928119606)
    return result


# End X, center I and unit scale as written in the six pinned programs.
SEMICIRCLES = {
    "small.metric": (50., 25 - .0099 * sqrt(2), 1.),
    "small.imperial": (5., 2.5 - .00099 * sqrt(2), 25.4),
    "medium.metric": (2000., .9995 * 1000, 1.),
    "medium.imperial": (200., .9995 * 100, 25.4),
    "big.metric": (6000., 3000 + 100 * .0099 * sqrt(2), 1.),
    "big.imperial": (600., 300 + 100 * .00099 * sqrt(2), 25.4),
}


def semicircle(variant):
    end, center, scale = SEMICIRCLES[variant]
    radius = center * scale
    return PolarSweep((radius, 0.), (radius, end * scale - radius), pi, -pi)


def tiny_center_inside(curve):
    """Prove a miss on the growing radii and witness a hit on the shrinking radii."""
    first, last = curve.radii
    growth = (last - first) / pi
    if growth < 0:
        assert dist(curve.point(.005 / (first * pi)), (.005, .005)) < .005
        return True
    # A hit requires 0 <= x,y <= .01. When cos(angle) <= 0, x >= first.
    # Otherwise y <= .01 implies angle <= limit. On 0 < angle <= limit,
    # x <= first*angle²/2 - growth*angle*cos(angle) < 0.
    limit = asin(.01 / first)
    assert first * limit / 2 < growth * cos(limit)
    assert hypot(.005, .005) > .005
    return False


def variants_stock(pins, study, material, local):
    tiny = local.Setup((0, 0, 0), (.01, .01, .01), .01, 125, interpolate_xy=True)
    states = {}
    for name in VARIANTS:
        raw = pins[name]
        paired = study.build(raw, raw, 1, "xy", record=pins[f"{name} record"])
        unpaired = study.build(raw, raw, 1, "xy")
        events = unpaired.working.review.events
        assert [e.kind for e in events] == ["state", "state", "rapid", "arc", "end"]
        assert unpaired.working.review == paired.working.review and paired.alignment.complete
        assert [row for row in paired.alignment.rows if row] == [9, 10]
        arc = events[3]
        assert (arc.line, arc.occurrence, arc.leg, arc.arc.turns, arc.end_mm[2]) == (4, 1, 1, -1, 0.)
        assert local.reason(unpaired, interpolate_xy=True) == ""
        assert "arc" in local.reason(unpaired).casefold()
        result = local.solve(unpaired, raw, raw, tiny).removal
        change = material.event_change(result, 3)
        hit = tiny_center_inside(semicircle(name))
        assert hit == name.startswith("big.")
        assert (result.columns, result.rows, change.feed, change.cells) == (1, 1, True, int(hit))
        assert (result.volumes[-1] > 0) == hit
        close(result.volumes[-1], .000001 if hit else 0., 1e-14)
        states[name] = paired, unpaired
    return states["small.metric"]


def large_c_stock(raw, paired, unpaired, local, material):
    setup = local.Setup((-2, -2, -1), (52, 28, 1), 2, 125, interpolate_xy=True)
    with_record = local.solve(paired, raw, raw, setup)
    separate = local.solve(unpaired, raw, raw, setup)
    removal = with_record.removal
    assert (removal.columns, removal.rows) == (432, 240)
    assert separate.key != with_record.key and separate.removal == removal
    assert not with_record.current(unpaired, raw, raw, setup)
    assert with_record.current(paired, raw, raw, setup)
    curve = semicircle("small.metric")
    expected_ids = tuple(row * 432 + col for row in range(240) for col in range(432)
                         if curve.covers(-2 + (col + .5) / 8, -2 + (row + .5) / 8, 1.))
    assert len(expected_ids) == 10_261
    assert removal.offsets == (0, 0, 0, 0, len(expected_ids), len(expected_ids))
    assert tuple(memoryview(removal.ids).cast("I")) == expected_ids
    assert set(memoryview(removal.before).cast("d")) == {1.}
    assert set(memoryview(removal.after).cast("d")) == {0.}
    assert material.event_change(removal, 2).following == 3
    assert material.event_change(removal, 4).previous == 3
    assert material.event_change(removal, 3).floor == 1.
    assert removal.history(expected_ids[0]) == ((3, 1., 0.),)
    blank = array("d", [1.]) * (432 * 240)
    final = blank[:]
    for key in expected_ids:
        final[key] = 0.
    first, second = removal.cursor(), removal.cursor()
    for index in (4, 2, 3, -1, 4, -1, 3):
        assert first.seek(index) == (160.328125 if index >= 3 else 0.)
        assert first.heights.tobytes() == (final if index >= 3 else blank).tobytes()
        assert second.index == -1 and second.heights.tobytes() == blank.tobytes()
    second.seek(4)
    assert second.heights.tobytes() == final.tobytes()
    first.seek(-1)
    assert first.heights.tobytes() == blank.tobytes() and second.heights.tobytes() == final.tobytes()
    return separate


def rejections(pins, studied, missing, result, unpaired, large, local, study):
    h, j, c = (pins[name] for name in ("H", "J", "small.metric"))
    setup = result.setup
    for proposal in (0, 1, None, "yes"):
        refusal(lambda: replace(setup, interpolate_xy=proposal))
    for active in missing.values():
        assert "end" in local.reason(active, interpolate_xy=True).casefold()
        assert "end" in local.reason(active).casefold()
        refusal(lambda: local.solve(active, j, j, setup), ("end",))
    for name, mode, words in (("A", "tplang", ("arc",)), ("D", "explicit", ("line 1",)),
                              ("E", "explicit", ("xy", "plane")), ("F", "tplang", ("paired", "project"))):
        raw = pins[name]
        active = study.build(raw, raw, 1, mode)
        assert any(word in local.reason(active, interpolate_xy=True).casefold() for word in words)
        refusal(lambda: local.solve(active, raw, raw, setup), words)

    original = studied["xy_end"]
    edited = h[:-1] + b" \n"
    assert h.endswith(b"\n")
    changed = study.build(h, edited, original.working.review.revision + 1, original.mode)
    same_content = study.build(h, h, changed.working.review.revision + 1, original.mode)
    assert same_content.key == original.key
    assert not result.current(same_content, h, h, setup)
    assert not result.current(changed, h, edited, setup)
    assert not result.current(original, h, edited, setup)
    assert not result.current(original, edited, h, setup)
    refusal(lambda: local.solve(original, h, edited, setup), ("changed", "snapshot", "byte", "review"))
    after_edit = local.solve(changed, h, edited, setup)
    assert after_edit.key != result.key and after_edit.removal == result.removal
    assert after_edit.current(changed, h, edited, setup)

    review = original.working.review
    arc = review.events[4]
    feed = review.events[3]
    edits = (
        (4, replace(arc, occurrence=2)),
        (4, replace(arc, leg=2)),
        (4, replace(arc, end_mm=(*arc.end_mm[:2], arc.end_mm[2] + .1))),
        (4, replace(arc, arc=replace(arc.arc, plane="G18"))),
        (4, replace(arc, arc=replace(arc.arc, turns=2))),
        (4, replace(arc, arc=replace(arc.arc, turns=-arc.arc.turns))),
        (4, replace(arc, end_mm=arc.start_mm)),
        (4, replace(arc, arc=replace(arc.arc, center_uv=arc.start_mm[:2]))),
        (3, replace(feed, start_mm=None)),
    )
    for index, event in edits:
        tampered = replace(review, events=review.events[:index] + (event,) + review.events[index + 1:])
        forged = replace(original, working=replace(original.working, review=tampered))
        assert forged.key == original.key and not result.current(forged, h, h, setup)
        refusal(lambda: local.solve(forged, h, h, setup))
    altered_row = replace(review.rows[4], state=replace(review.rows[4].state, tool=1))
    tampered = replace(review, rows=review.rows[:4] + (altered_row,) + review.rows[5:])
    forged = replace(original, working=replace(original.working, review=tampered))
    assert not result.current(forged, h, h, setup)
    refusal(lambda: local.solve(forged, h, h, setup))

    # Exact endpoint tangency at (0, -1) on C. The whole interpolated half-turn
    # is in y >= 0. Only its starting point has XY distance exactly 1 here.
    tangent = local.Setup((-.0625, -1.0625, -1), (.0625, -.9375, 1), 2, 125, interpolate_xy=True)
    refusal(lambda: local.solve(unpaired, c, c, tangent), ("resolv", "boundary", "tangenc", "uncertain"))
    no_lowering = local.solve(unpaired, c, c, replace(tangent, hi=(.0625, -.9375, 0))).removal
    assert no_lowering.offsets == (0,) * 6 and no_lowering.feed_extents[3] is not None
    off_stock = local.Setup((80000, 80000, -1), (81000, 81000, 1), 2, 1000, interpolate_xy=True)
    away = local.solve(unpaired, c, c, off_stock).removal
    assert (away.columns, away.rows) == (1000, 1000)
    assert away.offsets == away.volumes == (0,) * 6
    assert away.feed_extents[3][0] == 1 and away.feed_extents[3][1] < -79000

    refusal(lambda: local.solve(unpaired, c, c, large.setup, cancelled=lambda: True), ("cancel",))
    refusal(lambda: local.solve(unpaired, c, c, large.setup, cancelled=lambda: 0), ("bool",))
    counter = 0

    def count():
        nonlocal counter
        counter += 1
        return False

    reference = local.solve(unpaired, c, c, large.setup, cancelled=count)
    assert reference.removal == large.removal
    stop = counter * 3 // 4
    counter = 0

    def delayed():
        return count() or counter >= stop

    assert stop > 20
    refusal(lambda: local.solve(unpaired, c, c, large.setup, cancelled=delayed), ("cancel",))
    assert counter >= stop and large.current(unpaired, c, c, large.setup)
    assert large.removal.cursor().seek(4) == 160.328125


def injected_limits(raw, study, accepted, local, material, arc_stock):
    def attempt():
        return local.solve(study, raw, raw, accepted.setup)

    # Lower private caps to exercise refusals cheaply on the same public sweep.
    # These checks do not measure a stock solve at the production limits.
    assert material._WORK_LIMIT == 40_000_000
    assert material._WRITE_LIMIT == 3_500_000
    assert (arc_stock._ARC_INTERVAL_LIMIT, arc_stock._STUDY_INTERVAL_LIMIT) == (8192, 180_000)
    with patch.object(material, "_WORK_LIMIT", 1000):
        refusal(attempt, ("budget", "work limit"))
    writes = accepted.removal.offsets[-1]
    with patch.object(material, "_WRITE_LIMIT", writes):
        assert attempt().removal == accepted.removal
    with patch.object(material, "_WRITE_LIMIT", writes - 1):
        refusal(attempt, ("lowering", "write"))
    for name in ("_ARC_INTERVAL_LIMIT", "_STUDY_INTERVAL_LIMIT"):
        with patch.object(arc_stock, name, 2):
            refusal(attempt, ("subdiv", "interval", "segment"))
    assert accepted.current(study, raw, raw, accepted.setup)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("public_mill", type=Path)
    parser.add_argument("arc_candidates", type=Path)
    args = parser.parse_args()
    sys.path.insert(0, str(ROOT))
    from qcam_core import (mill_arc_stock, mill_blocks, mill_local_stock, mill_material, mill_project,
                           mill_receipt, mill_replay, mill_source, mill_study)

    pins = pinned(args.public_mill, args.arc_candidates)
    try:
        studied, missing = interpretation(pins["H"], pins["J"], mill_blocks, mill_study,
                                          mill_project, mill_replay, mill_receipt, mill_source)
        result = mixed_stock(studied, pins["H"], mill_local_stock, mill_material)
        paired, unpaired = variants_stock(pins, mill_study, mill_material, mill_local_stock)
        large = large_c_stock(pins["small.metric"], paired, unpaired, mill_local_stock, mill_material)
        rejections(pins, studied, missing, result, unpaired, large, mill_local_stock, mill_study)
        injected_limits(pins["small.metric"], unpaired, large, mill_local_stock, mill_material, mill_arc_stock)
    finally:
        assert pinned(args.public_mill, args.arc_candidates) == pins
    assert not any(name == "PySide6" or name.startswith("PySide6.") for name in sys.modules)
    print("PASS Mill XY arc interpretation, replay, independent footprints, history and refusal checks")


if __name__ == "__main__":
    main()

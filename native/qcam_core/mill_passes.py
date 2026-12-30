"""Read-only comparison of the pinned LinuxCNC crazy-paths source and record.

Only the zero calls have body-line comparisons. The other calls label entire
recorded passes, including their approach and exit. This does not evaluate
subroutines, compute compensation or extend the assessed program prefix.
"""

from dataclasses import dataclass
from hashlib import sha256
from itertools import pairwise

from .mill_reference import paired, parse_record
from .mill_source import MAX_BYTES


@dataclass(frozen=True, slots=True)
class Pass:
    """Zero-based half-open motion range. Lines and physical record rows start at one."""

    role: str
    call_line: int
    first: int
    stop: int
    on_row: int | None
    off_row: int


@dataclass(frozen=True, slots=True)
class Check:
    """One baseline comparison. XY errors are absolute millionths of a mm."""

    source_line: int
    record_row: int
    endpoint_error: tuple[int, int]
    center_error: tuple[int, int] | None
    turn: int | None


@dataclass(frozen=True, slots=True)
class Group:
    number: int
    subroutine: int
    passes: tuple[Pass, ...]
    checks: tuple[Check, ...]


_GROUPS = 25
_MOTIONS = 624
_ROLES = ("baseline", "right", "left")
_ARGUMENTS = ("[0]", "[-.5]", "[.5]")
_BODY_LINES = (3, 7, 8, 9, 10, 11, 13)
_KINDS = {"G0": "rapid", "G1": "feed", "G2": "arc", "G3": "arc"}
_TURNS = {"G2": -1, "G3": 1}
_MARKER = ' N..... COMMENT("interpreter: cutter radius compensation {}")'


def _error(xy, recorded):
    # The record prints four decimals. Recover its grid before subtraction.
    error = (abs(xy[0] - round(recorded[0] * 1_000_000)),
             abs(xy[1] - round(recorded[1] * 1_000_000)))
    if max(error)>50:
        raise ValueError("A baseline coordinate differs beyond the printed precision.")
    return error


def _baseline(body, motions):
    """Compare absolute XY and incremental IJ using the previous *source* XY."""
    checks = []
    previous = None
    for (line, text), motion in zip(body, motions, strict=True):
        code, *words = text.upper().removeprefix("G90 ").split()
        # All coordinates in these seven rows have exactly six decimal places.
        values = {word[0]: int(word[1:].replace(".", "")) for word in words}
        x = values["X"] if "X" in values else previous[0]
        xy = x, values["Y"]
        turn = _TURNS.get(code)
        if (motion.units != "G21" or motion.plane != "G17" or motion.kind != _KINDS[code]
                or turn != (motion.arc.turns if motion.arc else None)):
            raise ValueError("The recorded baseline motion differs in type, units, plane or turn.")
        center_error = None
        if turn is not None:
            center = previous[0] + values["I"], previous[1] + values["J"]
            center_error = _error(center, motion.arc.center_uv)
        checks.append(Check(line, motion.record, _error(xy, motion.end_mm), center_error, turn))
        previous = xy
    return tuple(checks)


def _recorded_pass(role, call_line, bounds, motions, rows):
    first, stop = bounds
    # The on marker follows the rapid. The off marker precedes the exit feed.
    on_row = None if role == "baseline" else motions[first].record + 1
    off_row = motions[stop - 1].record - 1
    if (motions[stop - 1].kind != "feed"
            or rows[off_row - 1] != _MARKER.format("off")
            or (on_row is not None and rows[on_row - 1] != _MARKER.format(f"on {role}"))):
        raise ValueError("The published compensation markers do not match the pass.")
    return Pass(role, call_line, first, stop, on_row, off_row)


def compare(source: bytes, record: bytes) -> tuple[Group, ...]:
    """Require both original digests before examining any source or record rows."""
    if type(source) is not bytes or len(source) > MAX_BYTES:
        raise ValueError("Expected an original program snapshot.")
    pair = paired(sha256(source).hexdigest())
    if pair is None or pair.path != "crazy-paths/test.ngc":
        raise ValueError("Pass comparison requires the original Compensated paths program.")
    # parse_record checks the record digest against this pair before decoding.
    motions = parse_record(pair.source, record).motions
    starts = [i for i, motion in enumerate(motions) if motion.kind == "rapid"]
    if len(motions) != _MOTIONS or len(starts) != 3 * _GROUPS or starts[0] != 0:
        raise ValueError("The published passes do not cover all recorded motion.")
    bounds = tuple(pairwise([*starts, len(motions)]))
    rows = record.decode("ascii").splitlines()
    lines = source.decode("ascii").splitlines()
    groups = []
    # Each pinned definition and its three calls occupy 19 physical lines.
    for index in range(_GROUPS):
        base = index * 19
        sub = int(lines[base].split()[0][1:])
        passes = []
        for slot, role in enumerate(_ROLES):
            call = base + 17 + slot
            if lines[call - 1] != f"O{sub} call {_ARGUMENTS[slot]}":
                raise ValueError("Expected a zero, negative and positive call in order.")
            passes.append(_recorded_pass(role, call, bounds[3 * index + slot], motions, rows))
        baseline = passes[0]
        body = ((base + n, lines[base + n - 1]) for n in _BODY_LINES)
        checks = _baseline(body, motions[baseline.first:baseline.stop])
        groups.append(Group(index + 1, sub, tuple(passes), checks))
    return tuple(groups)


def locate(groups: tuple[Group, ...], index: int) -> tuple[int, int]:
    """Locate a zero-based motion only within a complete, contiguous pass map."""
    if type(index) is not int or not 0 <= index < _MOTIONS:
        raise ValueError("Motion index is outside the published record.")
    if type(groups) is not tuple or len(groups) != _GROUPS:
        raise ValueError("Expected the complete pass comparison.")
    cursor = 0
    location = None
    for i, group in enumerate(groups):
        if (type(group) is not Group or type(group.number) is not int or group.number != i + 1
                or type(group.subroutine) is not int or group.subroutine != i * 2
                or type(group.passes) is not tuple or len(group.passes) != len(_ROLES)
                or type(group.checks) is not tuple or len(group.checks) != len(_BODY_LINES)):
            raise ValueError("Invalid pass group.")
        for j, item in enumerate(group.passes):
            if (type(item) is not Pass or item.role != _ROLES[j]
                    or type(item.first) is not int or type(item.stop) is not int
                    or item.first != cursor or item.stop <= cursor
                    or (j == 0 and item.stop - cursor != len(group.checks))):
                raise ValueError("Invalid or discontinuous motion range.")
            if item.first <= index < item.stop:
                location = i, j
            cursor = item.stop
    if cursor != _MOTIONS or location is None:
        raise ValueError("Incomplete motion coverage.")
    return location

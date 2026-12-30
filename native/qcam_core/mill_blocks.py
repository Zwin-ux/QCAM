"""Bounded interpretation of an explicit LinuxCNC subset for offline review."""

from dataclasses import dataclass, replace
from hashlib import sha256
from math import isfinite, sqrt
import re
from typing import Callable
from .mill_curves import Arc, ORDER
from .mill_numbers import offset_value


PROFILE = "linuxcnc-2.9.10-linear-g81-v1"
CURVES = "linuxcnc-2.9.10-review-v2"
CURVES_XY_END = "linuxcnc-2.9.10-review-xy-end-v1"
GENERATOR = "camotics-1.2.0-tplang-output-v1"
EXAMPLE = "camotics-1.2.0-xyz-project-v1"
NOMINAL_XYZ = "qcam-nominal-programmed-xyz-v1"
SUPPORTED = ("G0", "G1", "G17", "G18", "G19", "G20", "G21", "G80",
             "G81", "G90", "G91", "G98", "G99", "M2")
EXCLUSIONS = (
    "Arcs, offsets, transformations and compensation",
    "Tools, spindle, auxiliary actions and program flow",
    "Expressions, variables and active comments",
    "Implicit canned cycle continuation",
    "Controller equivalence, timing, stock, setup and physical effects",
)
ASSUMPTIONS = (
    "The caller supplies any known opening state. All other modal values start unknown.",
    "XYZ positions are in a fixed coordinate space, reported in millimetres.",
    "Feed is fixed to units per minute and reported in millimetres per minute.",
    "The first absolute destination can be known while its start remains unknown.",
)

Point = tuple[float, float, float]
_AXES = "XYZ"
_NORMAL_AXIS = {"G17": 2, "G18": 1, "G19": 0}
_UNIT_SCALE = {"G20": 25.4, "G21": 1.0}
_DISTANCE_CODES = ("G90", "G91")
_RETRACT_CODES = ("G98", "G99")
_MOTION_CODES = ("G0", "G1", "G81", "G2", "G3")
_MODAL_GROUPS = {
    **dict.fromkeys(_NORMAL_AXIS, "plane"),
    **dict.fromkeys(_UNIT_SCALE, "units"),
    **dict.fromkeys(_DISTANCE_CODES, "distance"),
    **dict.fromkeys(_RETRACT_CODES, "retract"),
    **dict.fromkeys((*_MOTION_CODES, "G80"), "motion"),
}
_VALUE_WORDS = frozenset("XYZFRL")
_NOMINAL_CODES = frozenset(("G0", "G1", "G17", "G20", "G21", "G64", "G90", "M2"))
_NOMINAL_WORDS = frozenset("XYZFP")
_EVENT_KINDS = ("rapid", "feed", "arc", "state", "end")
_BLOCKER_CODES = ("unsupported", "invalid", "conflict", "missing_context",
                  "limit", "cancelled", "after_end")
_LINE_END = re.compile(rb"\r\n|\r|\n")
_FORBIDDEN = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\ufeff]")
_WORD = re.compile(r"([A-Za-z])[ \t]*([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))")
_DIRECTIVE = re.compile(r"[%/#]|[Oo](?=[ \t]*(?:[0-9<]))")
_EXPR = re.compile(r"([IiJjKk])[ \t]*(?=\[)")
_ACTIVE_COMMENT = re.compile(
    r"^[ \t]*(?:(?:MSG|DEBUG|PRINT|LOG|LOGOPEN|LOGAPPEND|PY|ABORT)[ \t]*,"
    r"|(?:PROBEOPEN|PROBECLOSE)(?=[ \t,]|$)"
    r"|(?:LOGCLOSE|PYRELOAD)(?:[ \t]*,|[ \t]*$))",
    re.IGNORECASE | re.ASCII,
)
_MAX_MAGNITUDE = 1_000_000
_MAX_DOCUMENT_BYTES = 1 << 20


@dataclass(frozen=True, slots=True)
class State:
    position_mm: Point | None = None
    units: str | None = None
    plane: str | None = None
    distance: str | None = None
    retract: str | None = None
    motion: str | None = None
    feed_mm_min: float | None = None
    ended: bool = False
    spindle: tuple[str, float | None] | None = None
    tool: int | None = None
    opening: tuple[float | None, float | None, float | None] | None = None


GENERATOR_START = State(position_mm=(0., 0., 0.), distance="G90", plane="G17")
EXAMPLE_START = State(distance="G90", plane="G17")
XY_END_START = State(distance="G90", plane="G17")
NOMINAL_XYZ_START = State(distance="G90", plane="G17")


@dataclass(slots=True)
class _NominalContext:
    g64_seen: bool = False


@dataclass(frozen=True, slots=True)
class Limits:
    max_lines: int = 50_000
    max_line_bytes: int = 4_096
    max_events: int = 100_000
    max_repeats: int = 100


@dataclass(frozen=True, slots=True)
class Blocker:
    line: int
    code: str
    reason: str


@dataclass(frozen=True, slots=True)
class Row:
    line: int
    start: int
    stop: int
    state: State
    first_event: int
    event_count: int


@dataclass(frozen=True, slots=True)
class Event:
    line: int
    occurrence: int
    leg: int
    kind: str
    start_mm: Point | None
    end_mm: Point | None
    feed_mm_min: float | None
    arc: Arc | None = None


@dataclass(frozen=True, slots=True)
class Review:
    sha256: str
    revision: int
    profile: str
    initial: State
    limits: Limits
    rows: tuple[Row, ...]
    events: tuple[Event, ...]
    state: State
    last_line: int
    blocker: Blocker | None


_DEFAULT_LIMITS = Limits()


class _Blocked(Exception):
    def __init__(self, code: str, reason: str):
        super().__init__(reason)
        self.code = code
        self.reason = reason


def _bounded_number(value):
    return type(value) in (int, float) and -_MAX_MAGNITUDE <= value <= _MAX_MAGNITUDE


def _valid_point(value):
    return value is None or (
        type(value) is tuple and len(value) == 3 and all(map(_bounded_number, value))
    )


def _valid_feed(value):
    return value is None or (_bounded_number(value) and value > 0)


def _valid_state(state):
    if type(state) is not State or type(state.ended) is not bool:
        return False
    modes = (
        (state.units, _UNIT_SCALE), (state.plane, _NORMAL_AXIS),
        (state.distance, _DISTANCE_CODES), (state.retract, _RETRACT_CODES),
        (state.motion, _MOTION_CODES),
    )
    return (
        all(value is None or (type(value) is str and value in allowed)
            for value, allowed in modes)
        and _valid_point(state.position_mm)
        and _valid_feed(state.feed_mm_min)
        and (state.tool is None or type(state.tool) is int and 1 <= state.tool <= 9999)
        and (state.opening is None or (
            state.position_mm is None and type(state.opening) is tuple and len(state.opening) == 3
            and all(x is None or _bounded_number(x) for x in state.opening)))
        and (state.spindle is None or (
            type(state.spindle) is tuple and len(state.spindle) == 2
            and type(state.spindle[0]) is str
            and ((state.spindle[0] == "M5" and state.spindle[1] is None)
                 or (state.spindle[0] in ("M3", "M4") and _bounded_number(state.spindle[1])
                     and state.spindle[1] > 0))))
    )


def _valid_limits(limits):
    if type(limits) is not Limits:
        return False
    for name in ("max_lines", "max_line_bytes", "max_events", "max_repeats"):
        value = getattr(limits, name)
        if type(value) is not int or not 1 <= value <= getattr(_DEFAULT_LIMITS, name):
            return False
    return True


def _validate_context(raw, revision, profile, initial, limits):
    if type(raw) is not bytes or not 1 <= len(raw) <= _MAX_DOCUMENT_BYTES:
        raise ValueError("Document must be nonempty bytes within the one MiB cap.")
    if type(revision) is not int or revision < 1:
        raise ValueError("Revision must be a positive integer.")
    if type(profile) is not str or profile not in (PROFILE, CURVES, CURVES_XY_END,
                                                  GENERATOR, EXAMPLE, NOMINAL_XYZ):
        raise ValueError("Review profile is unsupported.")
    if not _valid_state(initial) or initial.ended:
        raise ValueError("Initial state is invalid.")
    if ((profile != CURVES and initial.motion in ("G2", "G3"))
            or initial.spindle is not None or initial.tool is not None or initial.opening is not None
            or (profile == CURVES_XY_END and initial != XY_END_START)
            or (profile == EXAMPLE and initial != EXAMPLE_START)
            or (profile == NOMINAL_XYZ and initial != NOMINAL_XYZ_START)
            or (profile == GENERATOR and initial != GENERATOR_START)):
        raise ValueError("Initial state and profile disagree.")
    if not _valid_limits(limits):
        raise ValueError("Review limits are invalid.")
    try:
        decoded = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError("Document must use valid UTF-8.") from None
    if _FORBIDDEN.search(decoded):
        raise ValueError("Document contains a byte order mark or forbidden control.")


def _physical_rows(raw):
    start = 0
    for match in _LINE_END.finditer(raw):
        yield start, match.start()
        start = match.end()
    if start < len(raw):
        yield start, len(raw)


def _poll(cancelled):
    if cancelled is None:
        return
    try:
        result = cancelled()
    except Exception:
        raise ValueError("Cancellation callback could not be called.") from None
    if type(result) is not bool:
        raise ValueError("Cancellation callback must return a boolean.")
    if result:
        raise _Blocked("cancelled", "Review was cancelled before committing this block.")


def _reject_active_comment(comment):
    if _ACTIVE_COMMENT.match(comment):
        raise _Blocked("unsupported", "Active comments are outside this review profile.")


def _active_text(text):
    pieces = []
    start = 0
    for match in re.finditer(r"[();]", text):
        index = match.start()
        if index < start:
            continue
        pieces.append(text[start:index])
        if match[0] == ";":
            _reject_active_comment(text[index + 1:])
            start = len(text)
            break
        if match[0] == ")":
            raise _Blocked("invalid", "Unexpected closing parenthesis.")
        stop = text.find(")", index + 1)
        if stop < 0 or text.find("(", index + 1, stop) >= 0:
            raise _Blocked("invalid", "Parenthesis comments must be balanced and nonnested.")
        _reject_active_comment(text[index + 1:stop])
        pieces.append(" ")
        start = stop + 1
    pieces.append(text[start:])
    return "".join(pieces)


def _integer_word(value):
    whole, _, fraction = value.lstrip("+-").partition(".")
    if fraction.strip("0"):
        return None
    digits = whole.lstrip("0") or "0"
    return "-" + digits if value.startswith("-") and digits != "0" else digits


def _read_words(text, profile):
    if text == "%":
        raise _Blocked("unsupported", "% is outside this review profile.")
    directive = _DIRECTIVE.search(text)
    if directive:
        # Name the operation class without echoing a parameter, expression or label.
        marker = directive[0].upper()
        label = {"O": "O-word control", "#": "Parameter syntax", "/": "Block delete or division",
                 "%": "A percent marker"}[marker]
        raise _Blocked("unsupported", f"{label} is outside this review profile.")
    if profile != CURVES and ("[" in text or "]" in text):
        first = _WORD.match(text)
        if first and first[1].upper() == "G" and len(first[2]) <= 40:
            digits = _integer_word(first[2])
            if digits in ("2", "3"):
                raise _Blocked("unsupported", f"G{digits} and bracket expressions are outside this review profile.")
        raise _Blocked("unsupported", "Bracket expressions are outside this review profile.")
    modes = {}
    values = {}
    end = False
    cursor = 0
    while cursor < len(text):
        if text[cursor] in " \t":
            cursor += 1
            continue
        expr = _EXPR.match(text, cursor) if profile == CURVES else None
        if expr:
            letter = expr[1].upper()
            if letter in values:
                raise _Blocked("conflict", "A center offset was repeated.")
            try:
                values[letter], cursor = offset_value(text, expr.end())
            except ValueError:
                raise _Blocked("invalid", "The center expression is unresolved.") from None
            continue
        match = _WORD.match(text, cursor)
        if not match:
            raise _Blocked("invalid", "Expected a word with an ordinary decimal number.")
        letter, number = match.groups()
        if len(number) > 40:
            raise _Blocked("limit", "A numeric word exceeds the supported precision.")
        letter = letter.upper()
        cursor = match.end()
        if letter in ("G", "M"):
            digits = _integer_word(number)
            code = letter + digits if digits is not None else None
            # Name only the bounded numeric word, never the rest of the source row.
            operation = code or letter + number
            if profile == GENERATOR and code not in ("G0", "G1", "G20", "G21", "M3", "M4", "M5", "M2"):
                raise _Blocked("unsupported", f"{operation} is outside the standalone generator format.")
            if profile == EXAMPLE and code not in (
                    "G0","G1","G17","G20","G21","G90","M3","M5","M6","M30"):
                raise _Blocked("unsupported", f"{operation} is outside the fixed XYZ example profile.")
            if profile == NOMINAL_XYZ and code not in _NOMINAL_CODES:
                raise _Blocked("unsupported", f"{operation} is outside the nominal XYZ endpoints profile.")
            if profile == EXAMPLE and code == "M6":
                if "tool" in modes:
                    raise _Blocked("conflict", "Conflicting tool declarations.")
                modes["tool"] = code
                continue
            if profile in (GENERATOR, EXAMPLE) and code in ("M3", "M4", "M5"):
                if "spindle" in modes:
                    raise _Blocked("conflict", "Conflicting spindle declarations.")
                modes["spindle"] = code
                continue
            if code in ("G2", "G3") and profile != CURVES:
                raise _Blocked("unsupported", f"{operation} requires a supported center-offset profile.")
            if code == "M2" or (profile == EXAMPLE and code == "M30"):
                if end:
                    raise _Blocked("conflict", "End marker is repeated.")
                end = True
                continue
            group = "path_control" if profile == NOMINAL_XYZ and code == "G64" else _MODAL_GROUPS.get(code)
            if group is None:
                raise _Blocked("unsupported", f"{operation} is outside this review profile.")
            if group in modes:
                raise _Blocked("conflict", "More than one code selects the same modal group.")
            modes[group] = code
        else:
            allowed = (letter in _NOMINAL_WORDS if profile == NOMINAL_XYZ else
                       (letter in _VALUE_WORDS or (profile == CURVES and letter in "IJKP")
                        or (profile == GENERATOR and letter == "S")
                        or (profile == EXAMPLE and letter in "ST")))
            if not allowed:
                raise _Blocked("unsupported", f"The {letter} word is outside this review profile.")
            if letter in values:
                raise _Blocked("conflict", "A parameter word is repeated.")
            values[letter] = number
    return modes, values, end


def _check_magnitude(value):
    if not isfinite(value) or abs(value) > _MAX_MAGNITUDE:
        raise _Blocked("invalid", "Normalized number is outside the supported magnitude.")
    return value


def _millimetres(word, units):
    if units is None:
        raise _Blocked("missing_context", "Length units must be declared before numeric words.")
    return _check_magnitude(float(word) * _UNIT_SCALE[units])


def _straight(line, state, words):
    if state.distance is None:
        raise _Blocked("missing_context", "Distance mode is required for straight motion.")
    start = state.position_mm
    if start is None and (state.distance != "G90" or not all(axis in words for axis in _AXES)):
        raise _Blocked("missing_context",
                       "Straight motion needs a known start or a complete absolute point.")
    point = []
    for index, axis in enumerate(_AXES):
        if axis not in words:
            point.append(start[index])
            continue
        value = _millimetres(words[axis], state.units)
        if state.distance == "G91":
            value = _check_magnitude(start[index] + value)
        point.append(value)
    target = tuple(point)
    kind = "feed" if state.motion == "G1" else "rapid"
    rate = state.feed_mm_min if kind == "feed" else None
    event = Event(line, 1, 1, kind, start, target, rate)
    return replace(state, position_mm=target), (event,)


def _repeat_count(word, cap):
    digits = _integer_word(word)
    if digits is None or digits.startswith("-") or digits == "0":
        raise _Blocked("invalid", "Cycle repeat must be a positive integer.")
    upper = str(cap)
    if len(digits) > len(upper) or (len(digits) == len(upper) and digits > upper):
        raise _Blocked("limit", "Cycle repeat limit would be exceeded.")
    return int(digits)


def _at_level(point, normal, level):
    return (*point[:normal], level, *point[normal + 1:])


def _cycle(line, state, words, limits, cancelled):
    if not all(axis in words for axis in "XYZR"):
        raise _Blocked("missing_context",
                       "G81 requires an explicit complete XYZ point and R plane.")
    if None in (state.position_mm, state.plane, state.units, state.distance,
                state.retract, state.feed_mm_min):
        raise _Blocked("missing_context",
                       "G81 requires known position, plane, units, distance, retract and feed.")
    count = _repeat_count(words.get("L", "1"), limits.max_repeats)
    normal = _NORMAL_AXIS[state.plane]
    point = state.position_mm
    entry_level = point[normal]
    axes = tuple(_millimetres(words[axis], state.units) for axis in _AXES)
    r_level = _millimetres(words["R"], state.units)
    depth = axes[normal]
    incremental = state.distance == "G91"
    if incremental:
        r_level = _check_magnitude(entry_level + r_level)
        depth = _check_magnitude(r_level + depth)
    if depth > r_level:
        raise _Blocked("invalid", "Cycle depth is above the R plane.")
    clear_level = max(entry_level, r_level) if state.retract == "G98" else r_level

    events = []
    for occurrence in range(1, count + 1):
        _poll(cancelled)
        traverse_level = max(point[normal], r_level)
        targets = []
        if point[normal] < r_level:
            targets.append(("rapid", _at_level(point, normal, r_level)))
        lateral_axes = list(axes)
        lateral_axes[normal] = traverse_level
        if incremental:
            for index, value in enumerate(axes):
                if index != normal:
                    lateral_axes[index] = _check_magnitude(point[index] + value)
        lateral = tuple(lateral_axes)
        targets.append(("rapid", lateral))
        if traverse_level != r_level:
            targets.append(("rapid", _at_level(lateral, normal, r_level)))
        targets.append(("feed", _at_level(lateral, normal, depth)))
        targets.append(("rapid", _at_level(lateral, normal, clear_level)))
        for leg, (kind, target) in enumerate(targets, 1):
            rate = state.feed_mm_min if kind == "feed" else None
            events.append(Event(line, occurrence, leg, kind, point, target, rate))
            point = target
    return replace(state, position_mm=point), tuple(events)


def describe_arc(arc, start, end, units):
    """Apply the same center and radius checks to program and stock views."""
    if type(arc) is not Arc or units not in ("G20", "G21"):
        raise ValueError("A center-offset arc needs declared units.")
    try:
        curve = arc.describe(start, end)
    except ValueError:
        raise ValueError("Unresolved arc center or radius.") from None
    # Default standalone center tolerance in the pinned 2.9.10 source, normalized to mm.
    absolute = 2 * sqrt(2) * (.001 * 25.4 if units == "G20" else .01)
    error = abs(curve.r1 - curve.r0)
    if (min(curve.r0, curve.r1) < .00005 * 25.4 or error > 100 * absolute
            or (error > absolute and error > .001 * max(curve.r0, curve.r1))):
        raise ValueError("Arc radii are outside the profile tolerance.")
    return curve


def _curve(line, state, words):
    """Center offsets in the declared plane. No inferred radius-format solution."""
    if None in (state.position_mm, state.plane, state.distance, state.units, state.feed_mm_min):
        raise _Blocked("missing_context", "Curves need a start, plane, distance mode, units and feed.")
    i, j, k = ORDER[state.plane]
    offsets = "IJK"
    if offsets[k] in words or not any(offsets[n] in words for n in (i, j)):
        raise _Blocked("invalid", "Use center offsets in the selected plane.")
    if "R" in words or "L" in words:
        raise _Blocked("unsupported", "Only center-offset arcs are assessed.")
    turns = _repeat_count(words.get("P", "1"), 16)
    start = state.position_mm
    center = tuple(_check_magnitude(start[n] + _millimetres(words.get(offsets[n], "0"), state.units))
                   for n in (i, j))
    # Reuse the straight target calculation. The temporary straight event never commits.
    proposed, _ = _straight(line, state, words)
    arc = Arc(state.plane, center, -turns if state.motion == "G2" else turns)
    try:
        describe_arc(arc, start, proposed.position_mm, state.units)
    except ValueError as exc:
        raise _Blocked("invalid", str(exc)) from None
    return proposed, (Event(line, 1, 1, "arc", start, proposed.position_mm, state.feed_mm_min, arc),)


def _after_end():
    return _Blocked("after_end", "Only blank or inert comment rows may follow the end marker.")


def _assess_row(text, line, state, limits, cancelled, profile, *, nominal=None):
    try:
        active = _active_text(text).strip(" \t")
    except _Blocked:
        if state.ended:
            raise _after_end() from None
        raise
    if not active:
        return state, ()
    if state.ended:
        raise _after_end()
    # Treat only the literal, isolated marker as a program boundary. Keep
    # the original curve grammar (and all previously saved profiles) intact.
    if profile == CURVES_XY_END:
        if active in ("M30", "m30"):
            return replace(state, ended=True), (Event(line, 1, 1, "end", None, None, None),)
        profile = CURVES
    if active == "%" and profile == GENERATOR:
        return replace(state, ended=True), (Event(line, 1, 1, "end", None, None, None),)
    modes, words, end = _read_words(active, profile)

    if end:
        if modes or words:
            raise _Blocked("conflict", "The end marker must be the only active word in a block.")
        return replace(state, ended=True), (Event(line, 1, 1, "end", None, None, None),)

    if "path_control" in modes:
        if len(modes) != 1 or words.keys() != {"P"}:
            raise _Blocked("invalid", "G64 requires a standalone declaration with one P tolerance.")
        if nominal is not None and nominal.g64_seen:
            raise _Blocked("conflict", "Only one G64 declaration is supported.")
        if state.position_mm is not None:
            raise _Blocked("unsupported", "G64 must be declared before the opening rapid.")
        if _millimetres(words["P"], state.units) <= 0:
            raise _Blocked("invalid", "The G64 P tolerance must be positive.")
        if nominal is not None:
            nominal.g64_seen = True
        return state, (Event(line, 1, 1, "state", None, None, None),)
    if profile == NOMINAL_XYZ and "P" in words:
        raise _Blocked("unsupported", "P is supported only in the standalone G64 declaration.")

    explicit_motion = modes.get("motion")
    if "tool" in modes or "T" in words:
        if set(modes) != {"tool"} or set(words) != {"T"} or _integer_word(words["T"]) != "1":
            raise _Blocked("unsupported", "Only the standalone tool 1 marker is understood.")
        modes["tool"] = 1
    if "spindle" in modes or "S" in words:
        spindle = modes.get("spindle")
        if ((profile != EXAMPLE and (len(modes) != 1 or set(words) - {"S"}))
                or spindle is None or (spindle == "M5") == ("S" in words)):
            if profile == EXAMPLE:
                raise _Blocked("unsupported", "XYZ spindle markers are M3 with S or M5 without S.")
            raise _Blocked("unsupported", "Generator spindle markers must be isolated M3 or M4 with S, or M5 without S.")
        rate = _check_magnitude(float(words["S"])) if "S" in words else None
        if rate is not None and rate <= 0.:
            raise _Blocked("invalid", "Spindle markers require a positive S value.")
        modes["spindle"] = spindle, rate
    if explicit_motion == "G80":
        modes["motion"] = None
    proposed = replace(state, **modes)
    if "F" in words:
        rate = _millimetres(words["F"], proposed.units)
        if rate <= 0:
            raise _Blocked("invalid", "Feed must be positive.")
        proposed = replace(proposed, feed_mm_min=rate)

    has_curve_words = any(key in words for key in "IJKP")
    if has_curve_words and proposed.motion not in ("G2", "G3"):
        raise _Blocked("unsupported", "Arc parameters require an active curve.")
    if proposed.motion in ("G2", "G3") and (
            explicit_motion or has_curve_words or any(axis in words for axis in _AXES)):
        return _curve(line, proposed, words)
    if explicit_motion == "G81":
        return _cycle(line, proposed, words, limits, cancelled)
    if "R" in words or "L" in words:
        raise _Blocked("unsupported", "Cycle parameters require an explicit G81 block.")
    has_coordinates = any(axis in words for axis in _AXES)
    if proposed.motion == "G81" and has_coordinates:
        raise _Blocked("unsupported", "Implicit G81 continuation is outside this profile.")
    if proposed.motion == "G1" and (explicit_motion == "G1" or has_coordinates):
        if proposed.feed_mm_min is None:
            raise _Blocked("missing_context", "G1 requires a known feed.")
    if has_coordinates:
        if proposed.motion not in ("G0", "G1"):
            raise _Blocked("missing_context", "Coordinates require a supported active motion.")
        if profile == EXAMPLE and proposed.motion == "G0" and proposed.position_mm is None:
            # Partial first rapids establish individual axis readings, never a path from zero.
            known = list(proposed.opening or (None, None, None))
            for index, axis in enumerate(_AXES):
                if axis in words:
                    known[index] = _millimetres(words[axis], proposed.units)
            if None in known:
                return replace(proposed, opening=tuple(known)), (Event(line, 1, 1, "state", None, None, None),)
            target = tuple(known)
            return (replace(proposed, position_mm=target, opening=None),
                    (Event(line, 1, 1, "rapid", None, target, None),))
        if profile == EXAMPLE and proposed.position_mm is None:
            raise _Blocked("missing_context", "A feed needs a known XYZ starting position.")
        if profile == NOMINAL_XYZ and proposed.position_mm is None and proposed.motion != "G0":
            raise _Blocked("missing_context", "The opening motion must be a complete absolute XYZ rapid.")
        return _straight(line, proposed, words)
    return proposed, (Event(line, 1, 1, "state", None, None, None),)


def evaluate(raw, *, revision, profile=PROFILE, initial=State(), limits=Limits(),
             cancelled: Callable[[], bool] | None = None) -> Review:
    """Assess complete physical blocks until the first blocker or end of input."""
    _validate_context(raw, revision, profile, initial, limits)
    if cancelled is not None and not callable(cancelled):
        raise ValueError("Cancellation callback must be callable.")

    rows = []
    events = []
    state = initial
    blocker = None
    nominal = _NominalContext() if profile == NOMINAL_XYZ else None
    for line, (start, stop) in enumerate(_physical_rows(raw), 1):
        try:
            _poll(cancelled)
            if line > limits.max_lines:
                raise _Blocked("limit", "Physical row count limit would be exceeded.")
            if stop - start > limits.max_line_bytes:
                raise _Blocked("limit", "Physical row byte limit would be exceeded.")
            proposed, staged = _assess_row(raw[start:stop].decode("utf-8"), line,
                                           state, limits, cancelled, profile, nominal=nominal)
            if len(events) + len(staged) > limits.max_events:
                raise _Blocked("limit", "Event limit would be exceeded by this block.")
        except _Blocked as exc:
            blocker = Blocker(line, exc.code, exc.reason)
            break

        rows.append(Row(line, start, stop, proposed, len(events), len(staged)))
        events.extend(staged)
        state = proposed

    return Review(sha256(raw).hexdigest(), revision, profile, initial, limits,
                  tuple(rows), tuple(events), state, len(rows), blocker)


def _valid_record_sequences(review, document_length):
    if len(review.rows) != review.last_line or len(review.rows) > review.limits.max_lines:
        return False
    if len(review.events) > review.limits.max_events:
        return False

    previous_stop = 0
    next_event = 0
    for line, row in enumerate(review.rows, 1):
        if type(row) is not Row or not _valid_state(row.state):
            return False
        if not all(type(value) is int for value in
                   (row.line, row.start, row.stop, row.first_event, row.event_count)):
            return False
        if row.line != line or not previous_stop <= row.start <= row.stop <= document_length:
            return False
        if row.first_event != next_event or row.event_count < 0:
            return False
        previous_stop = row.stop
        next_event += row.event_count
    if next_event != len(review.events):
        return False

    for event in review.events:
        if type(event) is not Event or not all(type(value) is int for value in
                                               (event.line, event.occurrence, event.leg)):
            return False
        if not 1 <= event.line <= review.last_line or min(event.occurrence, event.leg) < 1:
            return False
        if type(event.kind) is not str or event.kind not in _EVENT_KINDS:
            return False
        if event.kind == "arc" and type(event.arc) is not Arc:
            return False
        if event.kind != "arc" and event.arc is not None:
            return False
        if (event.kind in ("state", "end")) != (event.end_mm is None):
            return False
        if (event.kind in ("feed", "arc")) != (event.feed_mm_min is not None):
            return False
        if not (_valid_point(event.start_mm) and _valid_point(event.end_mm)
                and _valid_feed(event.feed_mm_min)):
            return False
        if event.arc:
            if (review.profile not in (CURVES, CURVES_XY_END)
                    or event.arc.plane != review.rows[event.line-1].state.plane):
                return False
            try:
                event.arc.describe(event.start_mm, event.end_mm)
            except ValueError:
                return False
    point = review.initial.position_mm
    for row in review.rows:
        for i in range(row.first_event, row.first_event + row.event_count):
            event = review.events[i]
            if event.line != row.line:
                return False
            if event.end_mm is not None:
                if point != event.start_mm:
                    return False
                point = event.end_mm
            elif event.start_mm is not None:
                return False
        if point != row.state.position_mm:
            return False
    if review.state != (review.rows[-1].state if review.rows else review.initial):
        return False
    return True


def require_current(review, raw, *, revision, profile=PROFILE, initial=State(),
                    limits=Limits()):
    """Return the same result when its full source and context are still current."""
    _validate_context(raw, revision, profile, initial, limits)
    if (
        type(review) is not Review
        or type(review.sha256) is not str
        or type(review.revision) is not int
        or type(review.profile) is not str
        or not _valid_state(review.initial)
        or not _valid_limits(review.limits)
        or type(review.rows) is not tuple
        or type(review.events) is not tuple
        or not _valid_state(review.state)
        or type(review.last_line) is not int
        or (review.blocker is not None and type(review.blocker) is not Blocker)
    ):
        raise ValueError("Review argument is invalid.")
    if (review.revision != revision or review.profile != profile
            or review.initial != initial or review.limits != limits
            or review.sha256 != sha256(raw).hexdigest()):
        raise ValueError("Review no longer matches the document and context.")
    blocker = review.blocker
    if blocker is not None and (
        type(blocker.line) is not int or blocker.line != review.last_line + 1
        or type(blocker.code) is not str or blocker.code not in _BLOCKER_CODES
        or type(blocker.reason) is not str or not blocker.reason.strip()
    ):
        raise ValueError("Review blocker is invalid.")
    if not _valid_record_sequences(review, len(raw)):
        raise ValueError("Review records are invalid.")
    return review

"""Temporary, explicitly entered stock for one offline working-path review."""
from dataclasses import dataclass, field
from decimal import Decimal, localcontext
from hashlib import sha256
import json
from math import ceil, tau

from . import mill_blocks as blocks, mill_material, mill_study
from .mill_curves import Arc
from .mill_reference import Trace, paired

__all__ = ("Setup", "Preview", "reason", "solve")

_PITCHES = (125, 250, 500, 1000)
_EVENTS = frozenset(("state", "rapid", "feed", "arc", "end"))
_VERSION = "mill-local-stock-2"


def _dimensions(values, name):
    if type(values) is not tuple or len(values) != 3:
        raise ValueError(f"{name} must be an XYZ tuple in mm.")
    for axis, value in zip("XYZ", values):
        if type(value) not in (int, float) or not -100_000 <= value <= 100_000:
            raise ValueError(f"{name} {axis} must be finite and within ±100000 mm.")
    return tuple(float(value) or 0. for value in values)


@dataclass(frozen=True, slots=True)
class Setup:
    lo: tuple
    hi: tuple
    diameter: float
    pitch: int = 250
    interpolate_xy: bool = field(default=False, kw_only=True)

    def __post_init__(self):
        object.__setattr__(self, "lo", _dimensions(self.lo, "Min"))
        object.__setattr__(self, "hi", _dimensions(self.hi, "Max"))
        for axis, span in zip("XYZ", self._decimal_spans()):
            if not Decimal("0.01") <= span <= 10_000:
                raise ValueError(f"{axis} span from Min to Max must be 0.01 to 10000 mm.")
        if type(self.diameter) not in (int, float) or not .01 <= self.diameter <= 1000:
            raise ValueError("Flat cutter diameter must be 0.01 to 1000 mm.")
        object.__setattr__(self, "diameter", float(self.diameter))
        if type(self.pitch) is not int or self.pitch not in _PITCHES:
            raise ValueError("Choose a supported maximum sample spacing.")
        if type(self.interpolate_xy) is not bool:
            raise ValueError("The interpolated XY arc choice must be a boolean.")
        columns, rows = self.grid
        if max(columns, rows) > 8192 or columns * rows > 1_600_000:
            raise ValueError("Stock exceeds the grid limit. Choose a coarser spacing or smaller blank.")

    def _decimal_spans(self):
        # A translated 0.25 mm interval such as 0.85 to 1.10 must still fit
        # one 250 µm cell. Use the decimal bounds for sizing, floats for sweep.
        with localcontext(prec=40):
            return tuple(Decimal(str(hi)) - Decimal(str(lo)) for lo, hi in zip(self.lo, self.hi))

    @property
    def grid(self):
        width, length, _ = self._decimal_spans()
        with localcontext(prec=40):
            return ceil(width * 1000 / self.pitch), ceil(length * 1000 / self.pitch)

    @property
    def spans(self):
        return tuple(map(float, self._decimal_spans()))

    @property
    def volume(self):
        width, length, height = self.spans
        return width * length * height

    @property
    def radius(self):
        return self.diameter / 2

    @property
    def shape(self):
        return "cylindrical"


def _setup(value):
    if type(value) is not Setup:
        raise ValueError("Enter a valid temporary stock setup.")
    return Setup(value.lo, value.hi, value.diameter, value.pitch,
                 interpolate_xy=value.interpolate_xy)


def _digest(value):
    return (type(value) is str and len(value) == 64
            and all(char in "0123456789abcdef" for char in value))


def _context(study):
    if (type(study) is not mill_study.Study or not _digest(study.key) or type(study.mode) is not str
            or study.mode not in mill_study.MODES or type(study.original) is not mill_study.Path
            or type(study.working) is not mill_study.Path):
        raise ValueError("Review the current Working path first.")
    _, profile, initial, _ = mill_study.MODES[study.mode]
    original, working = study.original.review, study.working.review
    for review in (original, working):
        if (type(review) is not blocks.Review or not _digest(review.sha256)
                or type(review.revision) is not int or review.revision < 1
                or type(review.profile) is not str or review.profile != profile
                or not blocks._valid_state(review.initial) or review.initial != initial
                or not blocks._valid_limits(review.limits) or review.limits != mill_study.LIMITS):
            raise ValueError("The path review or its interpretation changed.")
    trace = study.reference
    if trace is not None and (type(trace) is not Trace or trace.pair is None
                              or trace.pair != paired(original.sha256)):
        raise ValueError("The path review identity changed.")
    if (original.revision != working.revision or type(study.pitch) is not int
            or study.pitch not in _PITCHES
            or (study.material is not None and type(study.material) is not bytes)
            or not study.current(original.sha256, working.sha256, working.revision, study.mode)):
        raise ValueError("The path review identity changed.")
    return original, working


def _level_xy(event, row, profile):
    arc = event.arc
    if profile not in (blocks.CURVES, blocks.CURVES_XY_END) or type(arc) is not Arc:
        raise ValueError(f"Line {event.line} has no supported arc interpretation.")
    if arc.plane != "G17" or row.state.plane != "G17":
        raise ValueError(f"Line {event.line} uses a non-XY arc.")
    if type(arc.turns) is not int or abs(arc.turns) != 1:
        raise ValueError(f"Line {event.line} uses a multi-turn arc.")
    if row.state.motion != ("G2" if arc.turns < 0 else "G3"):
        raise ValueError(f"Line {event.line} has an inconsistent arc direction.")
    if (type(arc.center_uv) is not tuple or len(arc.center_uv) != 2
            or not all(map(blocks._bounded_number, arc.center_uv))):
        raise ValueError(f"Line {event.line} has an arc center outside the profile limits.")
    if event.start_mm[2] != event.end_mm[2]:
        raise ValueError(f"Line {event.line} changes Z during an arc.")
    if (event.occurrence != 1 or event.leg != 1 or row.event_count != 1
            or row.state.units not in ("G20", "G21")):
        raise ValueError(f"Line {event.line} has an invalid arc source row.")
    curve = blocks.describe_arc(arc, event.start_mm, event.end_mm, row.state.units)
    if not 0 < abs(curve.sweep) < tau:
        raise ValueError(f"Line {event.line} uses a complete or degenerate arc.")


def _eligible(original, working, *, interpolate_xy, cancelled=None):
    if original.sha256 == mill_material.VCARVE or working.sha256 == mill_material.VCARVE:
        raise ValueError("V-carve uses only its verified paired stock and conical cutter.")
    if working.profile == blocks.NOMINAL_XYZ:
        raise ValueError("Nominal XYZ endpoints do not support entered flat stock.")
    if working.sha256 == original.sha256 and working.sha256 in mill_material.SOURCES:
        raise ValueError("This unchanged program is reserved for its paired project stock.")
    if type(working.blocker) is blocks.Blocker:
        raise ValueError(f"Working path stopped at line {working.blocker.line}. {working.blocker.reason}")
    if (working.blocker is not None or not blocks._valid_state(working.state)
            or type(working.last_line) is not int
            or type(working.events) is not tuple or type(working.rows) is not tuple):
        raise ValueError("The working review is invalid.")
    if not working.state.ended:
        raise ValueError("Stock preview requires an assessed end marker.")
    if working.state.tool is not None:
        raise ValueError("Tool-selection markers are outside this single-cutter preview.")
    feed = arcs = ended = False
    for event in working.events:
        mill_material._check(cancelled)
        if type(event) is not blocks.Event or type(event.kind) is not str or event.kind not in _EVENTS:
            raise ValueError("The working review contains an unsupported event.")
        if ended:
            raise ValueError("Only inert rows may follow the assessed end marker.")
        if type(event.line) is not int or not 1 <= event.line <= len(working.rows):
            raise ValueError("An event is missing its source row.")
        row = working.rows[event.line - 1]
        if type(row) is not blocks.Row or not blocks._valid_state(row.state):
            raise ValueError("An event is missing its source state.")
        if row.state.tool is not None:
            raise ValueError("Tool-selection markers are outside this single-cutter preview.")
        if event.kind in ("feed", "arc"):
            feed = True
            if event.start_mm is None or event.end_mm is None or not (
                    blocks._valid_point(event.start_mm) and blocks._valid_point(event.end_mm)):
                raise ValueError("A feed is missing a complete finite XYZ endpoint.")
            if event.feed_mm_min != row.state.feed_mm_min:
                raise ValueError("A feed differs from its source rate.")
            if event.kind == "arc":
                arcs = True
                _level_xy(event, row, working.profile)
            elif row.state.motion not in ("G1", "G81"):
                raise ValueError(f"Line {event.line} has an inconsistent straight feed.")
        if event.kind in ("feed", "rapid") and row.state.motion == "G81":
            if row.state.plane != "G17":
                raise ValueError(f"Line {event.line} uses a non-XY drilling cycle.")
        if event.kind == "rapid" and row.state.motion not in ("G0", "G81"):
            raise ValueError(f"Line {event.line} has an inconsistent rapid move.")
        if event.kind == "end":
            if not row.state.ended or row.event_count != 1:
                raise ValueError("The end marker is missing its source state.")
            ended = True
        elif row.state.ended:
            raise ValueError("An event has an inconsistent end state.")
    if not ended:
        raise ValueError("Stock preview requires an assessed end marker.")
    if not blocks._valid_record_sequences(working, blocks._MAX_DOCUMENT_BYTES):
        raise ValueError("The working review records are invalid.")
    mill_material._check(cancelled)
    if not feed:
        raise ValueError("Stock preview requires at least one assessed feed.")
    if arcs and not interpolate_xy:
        raise ValueError("Arc feeds require choosing Include interpolated XY arcs.")
    if interpolate_xy and not arcs:
        raise ValueError("The Working path has no XY arcs to interpolate.")


def reason(study, *, interpolate_xy=False) -> str:
    """Explain whether a current Working path can receive entered stock."""
    try:
        if type(interpolate_xy) is not bool:
            raise ValueError("The interpolated XY arc choice must be a boolean.")
        _eligible(*_context(study), interpolate_xy=interpolate_xy)
    except ValueError as exc:
        return str(exc)
    return ""


def _snapshots(study, source, working):
    if not all(type(raw) is bytes and 1 <= len(raw) <= blocks._MAX_DOCUMENT_BYTES
               for raw in (source, working)):
        raise ValueError("The original and working document must be exact byte snapshots.")
    first, active = _context(study)
    if first.sha256 != sha256(source).hexdigest() or active.sha256 != sha256(working).hexdigest():
        raise ValueError("The program bytes changed. Review the current copy.")
    return first, active


def _parameters(review):
    return dict(revision=review.revision, profile=review.profile, initial=review.initial,
                limits=review.limits)


def _key(study, original, working, setup):
    identity = (_VERSION, study.key, original.sha256, working.sha256, working.revision,
                study.mode, working.profile, setup.lo, setup.hi, setup.diameter, setup.pitch,
                setup.interpolate_xy)
    return sha256(json.dumps(identity, separators=(",", ":"), allow_nan=False).encode("ascii")).hexdigest()


@dataclass(frozen=True, slots=True)
class Preview:
    setup: Setup
    removal: mill_material.Removal
    key: str
    _review: blocks.Review = field(repr=False)
    _original: blocks.Review = field(repr=False)
    # A second reference to the exact immutable worker result, never a copy of
    # its buffers. Reject a grid relabelled with another preview's metadata.
    _registered: mill_material.Removal = field(repr=False, compare=False)

    def current(self, study, source: bytes, working: bytes, setup: Setup) -> bool:
        try:
            setup = _setup(setup)
            original, active = _snapshots(study, source, working)
            if (self.removal is not self._registered or self.removal.stock is not self.setup
                    or setup != self.setup or active != self._review or original != self._original
                    or self.key != _key(study, original, active, setup)):
                return False
            if active is not self._review:
                blocks.require_current(active, working, **_parameters(active))
            if original is not self._original and original is not active:
                blocks.require_current(original, source, **_parameters(original))
        except (AttributeError, TypeError, ValueError):
            return False
        return True


def _reassess(review, raw, name, cancelled):
    mill_material._check(cancelled)
    parameters = _parameters(review)
    blocks.require_current(review, raw, **parameters)
    mill_material._check(cancelled)
    evaluated = blocks.evaluate(raw, cancelled=cancelled, **parameters)
    if evaluated.blocker and evaluated.blocker.code == "cancelled":
        raise ValueError("Material review cancelled.")
    if evaluated != review:
        raise ValueError(f"The {name} review differs from a fresh assessment of its bytes.")


def solve(study, source: bytes, working: bytes, setup: Setup, *, cancelled=None) -> Preview:
    """Replay an independently validated working review against the entered blank."""
    mill_material._check(cancelled)
    setup = _setup(setup)
    original, active = _snapshots(study, source, working)
    _eligible(original, active, interpolate_xy=setup.interpolate_xy, cancelled=cancelled)
    if original is not active:
        _reassess(original, source, "original", cancelled)
    _reassess(active, working, "working", cancelled)
    removal = mill_material._sweep(active, setup, *setup.grid, interpolate_xy=setup.interpolate_xy,
                                   cancelled=cancelled)
    preview = Preview(setup, removal, _key(study, original, active, setup), active, original,
                      _registered=removal)
    mill_material._check(cancelled)
    return preview

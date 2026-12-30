"""Directed depth and volume enclosures for the pinned Flower and Bear feeds."""

from array import array
from bisect import bisect_left
from dataclasses import dataclass, field, replace
from fractions import Fraction
from hashlib import sha256
from itertools import pairwise
from math import ceil, inf, isfinite, isqrt, lcm

from . import mill_blocks as blocks, mill_material
from .mill_bounds import _outward


ENGINE = "mill-flower-depth-range-1"
FLOWER = "145b29613e6cc0d4574a2db55ff2bd07d881ada9fa6bcb2557003b81911baebe"
METADATA_SHA256 = "7ee681f2c1030f6f1a926fb5427f20ebe23e8e78c8d21d4da8d9fb61012e7a27"
SPACINGS = (.5, .25, .125)
BEAR_ENGINE = "mill-bear-depth-range-1"
BEAR = "43e8321cb74ffffa96564b2e85230d779d9b02de17bbdad233f7a19df1508940"
BEAR_METADATA_SHA256 = "f3279abd67594a8016a56ed6dc68d0cb90bd0ea2811ea43fdb40219d3855a7df"
BEAR_SPACINGS = (.5, .25)
_POLICY = blocks.Limits()
_EVENT_COUNT = 16_562
_BEAR_EVENT_COUNT = 15_163
_BEAR_SCALE = 1 << 60
_TICKS = 1 << 24
_MAX_EVENTS = 17_000
_MAX_CELLS = 300_000
_MAX_ROW_STRIPS = 300_000
_MAX_CANDIDATES = 3_500_000
_MAX_BEAR_CANDIDATES = 3_600_000
_MAX_WRITES = 1_100_000
_MAX_EVENT_WRITES = 4_096
_MAX_PAYLOAD = 64 << 20
_CHECKPOINT_EVERY = 65_536
_RECORD_FIELDS = 5
_RECORD_BYTES = 4 * _RECORD_FIELDS
_PREFIX_FIELDS = 3
_PREFIX_BYTES = 8 * _PREFIX_FIELDS


class ReliefBoundsCancelled(ValueError):
    """The range build was cancelled before publication."""


@dataclass(frozen=True, slots=True)
class _Pair:
    digest: str
    metadata_sha256: str
    engine: str
    pitches: tuple[float, ...]
    event_count: int
    tool: int | None


_PAIRS = {
    FLOWER: _Pair(FLOWER, METADATA_SHA256, ENGINE, SPACINGS, _EVENT_COUNT, None),
    BEAR: _Pair(BEAR, BEAR_METADATA_SHA256, BEAR_ENGINE, BEAR_SPACINGS, _BEAR_EVENT_COUNT, 1),
}


def _poll(cancelled):
    if cancelled is None:
        return
    try:
        stop = cancelled()
    except Exception:
        raise ValueError("Depth range cancellation callback could not be called.") from None
    if type(stop) is not bool:
        raise ValueError("Depth range cancellation callback must return a boolean.")
    if stop:
        raise ReliefBoundsCancelled("Depth range cancelled.")


def _supported_pair(digest, metadata, pitch):
    pair = _PAIRS.get(digest) if type(digest) is str else None
    if (pair is not None and type(pitch) in (float, int) and pitch in pair.pitches
            and type(metadata) is bytes and 0 < len(metadata) <= 4096
            and sha256(metadata).hexdigest() == pair.metadata_sha256):
        return pair
    return None


def supported(digest, metadata, pitch):
    return _supported_pair(digest, metadata, pitch) is not None


def _verified_stock(metadata, digest=FLOWER):
    stock = mill_material.interpret(digest, metadata)
    if digest == BEAR:
        expected = ("ballnose", 1.5875, True, (0, 0, -20), (80, 80, 0))
    else:
        expected = ("cylindrical", .5, False, (-3.92956, -3.92829, -9.95121), (61.0796, 61.0529, 0))
    if (stock.shape, stock.radius, stock.tool_selected, stock.lo, stock.hi) != expected:
        raise ValueError("Depth range requires the published stock and cutter geometry.")
    return stock


def _review_matches(review, pair):
    return (type(review) is blocks.Review and type(review.sha256) is str and review.sha256 == pair.digest
            and type(review.revision) is int and review.revision >= 1
            and type(review.profile) is str and review.profile == blocks.EXAMPLE
            and type(review.initial) is blocks.State and review.initial == blocks.EXAMPLE_START
            and type(review.limits) is blocks.Limits and review.limits == _POLICY and review.blocker is None
            and type(review.state) is blocks.State and review.state.ended is True
            and type(review.state.tool) is type(pair.tool) and review.state.tool == pair.tool
            and type(review.last_line) is int and review.last_line == pair.event_count
            and type(review.events) is tuple and len(review.events) == pair.event_count
            and type(review.rows) is tuple and len(review.rows) == pair.event_count)


def _accepted_stock(review, metadata, pitch):
    if type(review) is not blocks.Review:
        return None
    pair = _supported_pair(review.sha256, metadata, pitch)
    if pair is None or not _review_matches(review, pair):
        return None
    try:
        return _verified_stock(metadata, pair.digest)
    except ValueError:
        return None


def _verify_path(review, source, pair, cancelled):
    if (type(review) is not blocks.Review or type(review.events) is not tuple
            or type(review.rows) is not tuple):
        raise ValueError("Depth range requires the accepted chronological review.")
    if len(review.events) > _MAX_EVENTS or len(review.rows) > _MAX_EVENTS:
        raise ValueError("Depth range event budget exceeded.")
    if not _review_matches(review, pair):
        raise ValueError("Depth range requires the complete published project review.")
    rows, events, state, revision = review.rows, review.events, review.state, review.revision
    _poll(cancelled)
    blocks.require_current(review, source, revision=revision, profile=blocks.EXAMPLE,
                           initial=blocks.EXAMPLE_START, limits=_POLICY)
    _poll(cancelled)
    cap = replace(_POLICY, max_lines=min(_MAX_EVENTS, _POLICY.max_lines),
                  max_events=min(_MAX_EVENTS, _POLICY.max_events))
    fresh = blocks.evaluate(source, revision=revision, profile=blocks.EXAMPLE,
                            initial=blocks.EXAMPLE_START, limits=cap, cancelled=cancelled)
    if fresh.blocker and fresh.blocker.code == "cancelled":
        raise ReliefBoundsCancelled("Depth range cancelled.")
    if (fresh.blocker or fresh.last_line != pair.event_count or fresh.state != state
            or len(fresh.events) != len(events)):
        raise ValueError("Depth range interpretation differs from the accepted review.")
    for start in range(0, pair.event_count, 256):
        _poll(cancelled)
        group = slice(start, start + 256)
        if fresh.events[group] != events[group] or fresh.rows[group] != rows[group]:
            raise ValueError("Depth range rows or events differ from the accepted review.")
    return fresh, (rows, events, state, revision)


@dataclass(frozen=True, slots=True)
class Usage:
    row_strips: int
    candidate_visits: int
    changed_records: int
    max_event_writes: int
    checkpoint_count: int
    packed_bytes: int


@dataclass(frozen=True, slots=True)
class _Checkpoint:
    offset: int
    lower: bytes = field(repr=False)
    upper: bytes = field(repr=False)
    width: bytes = field(repr=False)


@dataclass(frozen=True, slots=True)
class Study:
    engine: str
    review: blocks.Review = field(repr=False)
    stock: mill_material.Stock
    metadata_sha256: str
    pitch: float
    pitch_x: float
    pitch_y: float
    columns: int
    rows: int
    event_count: int
    usage: Usage
    _x0: Fraction = field(repr=False)
    _y0: Fraction = field(repr=False)
    _dx: Fraction = field(repr=False)
    _dy: Fraction = field(repr=False)
    _depth_unit: Fraction = field(repr=False)
    _volume_unit: Fraction = field(repr=False)
    _prefix: bytes = field(repr=False)
    _records: bytes = field(repr=False)
    _checkpoints: tuple[_Checkpoint, ...] = field(repr=False)
    _publication: tuple = field(kw_only=True, default=(), compare=False, repr=False)

    def _current_payload(self):
        # Only the exact immutable storage and review issued by this solve
        # can back the cache. No second copy or full scan on every UI seek.
        if type(self.review) is not blocks.Review or type(self._publication) is not tuple:
            return False
        live = (self.review, self.review.revision, self.review.rows, self.review.events,
                self.review.state, self.stock, self.usage, self._prefix, self._records, self._checkpoints)
        return (len(live) == len(self._publication)
                and all(a is b for a, b in zip(self._publication, live)))

    @property
    def width_ceiling_mm(self):
        return 1.0 if self.engine == BEAR_ENGINE else self.stock.spans[2]

    def _cell(self, key):
        if type(key) is not int or not 0 <= key < self.columns * self.rows:
            raise ValueError("Cell outside the depth range grid.")
        return divmod(key, self.columns)

    def extent(self, key):
        """Exact closed XY cell bounds, in program millimetres."""
        row, col = self._cell(key)
        x, y = self._x0 + col * self._dx, self._y0 + row * self._dy
        return x, y, x + self._dx, y + self._dy

    def cursor(self):
        if not self._current_payload():
            raise ValueError("Depth range storage changed. Recalculate the range.")
        return Cursor(self)


def _sample_matches(removal, stock, pitch, event_count):
    width, length, _ = stock.spans
    columns, rows = ceil(width / pitch), ceil(length / pitch)
    return (type(removal) is mill_material.Removal and type(removal.stock) is mill_material.Stock
            and removal.stock == stock and removal.stock.tool_selected is stock.tool_selected
            and type(removal.columns) is int and type(removal.rows) is int
            and (removal.columns, removal.rows) == (columns, rows)
            and type(removal.pitch_x) is float and type(removal.pitch_y) is float
            and (removal.pitch_x, removal.pitch_y) == (width / columns, length / rows)
            and type(removal.offsets) is tuple and len(removal.offsets) == event_count + 1
            and type(removal.volumes) is tuple and len(removal.volumes) == event_count + 1
            and type(removal.feed_extents) is tuple and len(removal.feed_extents) == event_count
            and type(removal.ids) is bytes and type(removal.before) is bytes and type(removal.after) is bytes
            and len(removal.before) == len(removal.after) == 2 * len(removal.ids)
            and type(removal.offsets[0]) is int and removal.offsets[0] == 0
            and type(removal.offsets[-1]) is int and len(removal.ids) == 4 * removal.offsets[-1])


def _sample_offsets_match(review, removal):
    size = removal.columns * removal.rows
    for event, (before, after) in zip(review.events, pairwise(removal.offsets), strict=True):
        if type(after) is not int or not 0 <= after - before <= size:
            return False
        if before != after and (type(event) is not blocks.Event or event.kind != "feed"):
            return False
    return True


def matches(result, review, metadata, pitch, removal) -> bool:
    """Check a range against the paired review and both theoretical grids."""
    if type(result) is not Study or result.review is not review or not result._current_payload():
        return False
    stock = _accepted_stock(review, metadata, pitch)
    if stock is None:
        return False
    pair = _PAIRS[stock.sha]
    if (result.engine != pair.engine or result.metadata_sha256 != pair.metadata_sha256
            or type(result.pitch) is not float or result.pitch != pitch
            or type(result.event_count) is not int or result.event_count != pair.event_count
            or type(result.stock) is not mill_material.Stock or result.stock != stock
            or result.stock.tool_selected is not stock.tool_selected
            or not _sample_matches(removal, stock, pitch, pair.event_count)):
        return False
    # The sampler divides a rounded float span. The range divides the exact
    # difference of the two binary endpoints before converting its own steps.
    x0, y0, z0 = map(Fraction, stock.lo)
    x1, y1, z1 = map(Fraction, stock.hi)
    width, length, height = x1 - x0, y1 - y0, z1 - z0
    columns, rows = ceil(width / Fraction(pitch)), ceil(length / Fraction(pitch))
    dx, dy = width / columns, length / rows
    if (type(result.columns) is not int or type(result.rows) is not int
            or (result.columns, result.rows) != (columns, rows)
            or (removal.columns, removal.rows) != (columns, rows)
            or type(result.pitch_x) is not float or type(result.pitch_y) is not float
            or (result.pitch_x, result.pitch_y) != (float(dx), float(dy))
            or (result._x0, result._y0, result._dx, result._dy) != (x0, y0, dx, dy)
            or result._depth_unit != height / _TICKS
            or result._volume_unit != height * dx * dy / _TICKS
            or type(result._records) is not bytes or len(result._records) % _RECORD_BYTES
            or type(result._prefix) is not bytes
            or len(result._prefix) != (pair.event_count + 1) * _PREFIX_BYTES
            or type(result._checkpoints) is not tuple or not result._checkpoints):
        return False
    prefix = memoryview(result._prefix).cast("Q")
    offsets = prefix[::_PREFIX_FIELDS]
    size, previous = columns * rows, -1
    for checkpoint in result._checkpoints:
        if (type(checkpoint) is not _Checkpoint or type(checkpoint.offset) is not int
                or not previous < checkpoint.offset <= offsets[-1]
                or type(checkpoint.lower) is not bytes or len(checkpoint.lower) != 4 * size
                or type(checkpoint.upper) is not bytes or len(checkpoint.upper) != 4 * size
                or type(checkpoint.width) is not bytes or len(checkpoint.width) != size):
            return False
        previous = checkpoint.offset
    return (result._checkpoints[0].offset == offsets[0] == 0
            and previous == offsets[-1] == len(result._records) // _RECORD_BYTES
            and prefix[1] == prefix[2] == 0
            and prefix[-2] <= prefix[-1] <= size * _TICKS
            and all(0 <= after - before <= _MAX_EVENT_WRITES for before, after in pairwise(offsets))
            and _sample_offsets_match(review, removal))


def _interval(unit, lower, upper):
    return _outward(unit * lower, -inf), _outward(unit * upper, inf)


def _intensity(lower, upper):
    # Upward quantization lets a 1-tick gap have a distinct color from zero.
    return ((upper - lower) * 255 + _TICKS - 1) // _TICKS


def _bear_intensity(lower, upper):
    return min(255, ((upper - lower) * 5_100 + _TICKS - 1) // _TICKS)


class Cursor:
    """One independently seekable pair of depth fields and its width raster."""

    def __init__(self, study):
        self._study = study
        self._index = -1
        self._offset = 0
        self._records = memoryview(study._records).cast("I")
        self._prefix = memoryview(study._prefix).cast("Q")
        self._positions = tuple(checkpoint.offset for checkpoint in study._checkpoints)
        initial = study._checkpoints[0]
        self._lower = memoryview(bytearray(initial.lower)).cast("I")
        self._upper = memoryview(bytearray(initial.upper)).cast("I")
        self._width = bytearray(initial.width)
        self._mask = initial.width

    @property
    def index(self):
        return self._index

    @property
    def event_changed(self) -> bool:
        """Did this event update any cell bounds, independent of the previous seek?"""
        return (self._index >= 0
                and self._prefix[(self._index + 1) * _PREFIX_FIELDS]
                != self._prefix[self._index * _PREFIX_FIELDS])

    @property
    def removed_mm3(self):
        prefix = (self._index + 1) * _PREFIX_FIELDS
        lower, upper = self._prefix[prefix + 1], self._prefix[prefix + 2]
        return _interval(self._study._volume_unit, lower, upper)

    @property
    def remaining_mm3(self):
        prefix = (self._index + 1) * _PREFIX_FIELDS
        lower, upper = self._prefix[prefix + 1], self._prefix[prefix + 2]
        total = self._study.columns * self._study.rows * _TICKS
        return _interval(self._study._volume_unit, total - upper, total - lower)

    def depth_mm(self, key):
        self._study._cell(key)
        return _interval(self._study._depth_unit, self._lower[key], self._upper[key])

    def width_mask(self):
        if self._mask is None:
            self._mask = bytes(self._width)
        return self._mask

    def seek(self, index):
        if type(index) is not int or not -1 <= index < self._study.event_count:
            raise ValueError("Event outside the depth range review.")
        target = self._prefix[(index + 1) * _PREFIX_FIELDS]
        nearest = bisect_left(self._positions, target)
        source, checkpoint = self._offset, None
        for position in range(max(0, nearest - 1), min(len(self._positions), nearest + 1)):
            candidate = self._positions[position]
            if abs(target - candidate) < abs(target - source):
                source, checkpoint = candidate, self._study._checkpoints[position]

        lower, upper, width = self._lower, self._upper, self._width
        changed = False
        if checkpoint is not None:
            lower.cast("B")[:] = checkpoint.lower
            upper.cast("B")[:] = checkpoint.upper
            changed = width != checkpoint.width
            width[:] = checkpoint.width

        records = self._records
        forward = target >= source
        if forward:
            offsets = range(source * _RECORD_FIELDS, target * _RECORD_FIELDS, _RECORD_FIELDS)
            value_index = 3
        else:
            offsets = range((source - 1) * _RECORD_FIELDS, (target - 1) * _RECORD_FIELDS,
                            -_RECORD_FIELDS)
            value_index = 1
        intensity = _bear_intensity if self._study.engine == BEAR_ENGINE else _intensity
        for offset in offsets:
            key = records[offset]
            lo, hi = records[offset + value_index], records[offset + value_index + 1]
            lower[key], upper[key] = lo, hi
            color = intensity(lo, hi)
            if width[key] != color:
                width[key] = color
                changed = True
        self._index, self._offset = index, target
        if not changed or self._mask is not None and self._mask == width:
            return False
        self._mask = None
        return True


def _sqrt_up(square):
    root = isqrt(square)
    return root + (root * root != square)


def _scale(value, lattice):
    numerator, denominator = value.as_integer_ratio()
    return numerator * (lattice // denominator)


def _tick(depth, height, upper):
    if depth <= 0:
        return 0
    if depth >= height:
        return _TICKS
    numerator = depth * _TICKS
    return (numerator + height - 1) // height if upper else numerator // height


def _at_contact(dot, discriminant, length2, top_offset, rise, height, peak, upper):
    if discriminant < 0:
        return 0
    root = _sqrt_up(discriminant) if upper else isqrt(discriminant)
    first = dot - root
    if dot + root < 0 or first > length2:
        return 0
    if first <= 0 or not rise:
        return peak
    return _tick(top_offset - rise * first, height, upper)


@dataclass(frozen=True, slots=True)
class _Lattice:
    x: int
    y: int
    dx: int
    dy: int
    inner: int
    outer: int
    xy_scale: int
    z_scale: int
    top: int
    height: int


def _lattice(stock, review, x0, y0, dx, dy, columns, rows, cancelled):
    xy_den = max(value.as_integer_ratio()[1]
                 for value in (*stock.lo[:2], *stock.hi[:2], stock.radius))
    z_den = max(value.as_integer_ratio()[1] for value in (stock.lo[2], stock.hi[2]))
    for index, event in enumerate(review.events):
        if index % 256 == 0:
            _poll(cancelled)
        if (event.kind not in ("feed", "rapid", "state", "end") or event.arc is not None
                or (event.line, event.occurrence, event.leg) != (index + 1, 1, 1)):
            raise ValueError("Depth range requires the original straight-feed chronology.")
        if event.kind != "feed":
            continue
        start, end = event.start_mm, event.end_mm
        if start is None or end is None or not all(isfinite(value) for value in (*start, *end)):
            raise ValueError("Depth range requires finite feed endpoints.")
        xy_den = max(xy_den, *(value.as_integer_ratio()[1] for value in (*start[:2], *end[:2])))
        z_den = max(z_den, start[2].as_integer_ratio()[1], end[2].as_integer_ratio()[1])

    # The extra factor of two makes the centers and the half spans integral.
    xy_scale = xy_den * 2 * lcm(columns, rows)
    x, y, sx, sy = (_scale(value, xy_scale) for value in (x0, y0, dx, dy))
    radius = _scale(stock.radius, xy_scale)
    diagonal = _sqrt_up((sx // 2) ** 2 + (sy // 2) ** 2)
    top, floor = (_scale(value, z_den) for value in (stock.hi[2], stock.lo[2]))
    return _Lattice(x + sx // 2, y + sy // 2, sx, sy, radius - diagonal, radius + diagonal,
                    xy_scale, z_den, top, top - floor)


class _Sweep:
    def __init__(self, columns, rows, event_count, cancelled):
        self.columns, self.rows, self.cancelled = columns, rows, cancelled
        size = columns * rows
        self._prefix_bytes = (event_count + 1) * _PREFIX_BYTES
        self._checkpoint_size = 9 * size
        self._checkpoint_allowance = _MAX_PAYLOAD - self._prefix_bytes
        if self._checkpoint_size > self._checkpoint_allowance:
            raise ValueError("Depth range packed payload budget exceeded.")
        self.lower = array("I", [0]) * size
        self.upper = array("I", [0]) * size
        self.width = bytearray(size)
        self.prefix = array("Q", [0, 0, 0])
        self.records = array("I")
        self.checkpoints = []
        self.row_strips = self.candidates = self.writes = self.max_event_writes = 0
        self.total_low = self.total_high = 0
        self.checkpoint()

    def checkpoint(self):
        _poll(self.cancelled)
        remaining = self._checkpoint_allowance - self._checkpoint_size
        if self.writes * _RECORD_BYTES > remaining:
            raise ValueError("Depth range packed payload budget exceeded.")
        self._checkpoint_allowance = remaining
        self.checkpoints.append(_Checkpoint(self.writes, self.lower.tobytes(),
                                            self.upper.tobytes(), bytes(self.width)))

    def event(self, event):
        previous = self.writes
        if event.kind == "feed":
            self._feed(event.start_mm, event.end_mm)
        self.max_event_writes = max(self.max_event_writes, self.writes - previous)
        self.prefix.extend((self.writes, self.total_low, self.total_high))
        if self.writes - self.checkpoints[-1].offset >= _CHECKPOINT_EVERY:
            self.checkpoint()

    def _charge(self, strips, visits, candidate_limit):
        if (self.row_strips + strips > _MAX_ROW_STRIPS
                or self.candidates + visits > candidate_limit):
            raise ValueError("Depth range candidate work budget exceeded.")
        self.row_strips += strips
        self.candidates += visits

    def _write_stop(self):
        return min(self.writes + _MAX_EVENT_WRITES, _MAX_WRITES,
                   self._checkpoint_allowance // _RECORD_BYTES)

    def usage(self):
        return Usage(self.row_strips, self.candidates, self.writes, self.max_event_writes,
                     len(self.checkpoints),
                     _MAX_PAYLOAD - self._checkpoint_allowance + self.writes * _RECORD_BYTES)


class _FlowerSweep(_Sweep):
    def __init__(self, lattice, columns, rows, event_count, cancelled):
        self.lattice = lattice
        super().__init__(columns, rows, event_count, cancelled)

    def _feed(self, start, end):
        # Orient the segment toward nondecreasing Z. Its earliest contact then
        # gives the same minimum Z for either original travel direction.
        if start[2] > end[2]:
            start, end = end, start
        grid = self.lattice
        if _scale(start[2], grid.z_scale) >= grid.top:
            return
        ax, ay, bx, by = (_scale(value, grid.xy_scale) for value in (*start[:2], *end[:2]))
        z, z_end = (_scale(value, grid.z_scale) for value in (start[2], end[2]))
        top_offset, rise = grid.top - z, z_end - z
        peak_low, peak_high = _tick(top_offset, grid.height, False), _tick(top_offset, grid.height, True)
        first_x = max(0, (min(ax, bx) - grid.outer - grid.x + grid.dx - 1) // grid.dx)
        last_x = min(self.columns - 1, (max(ax, bx) + grid.outer - grid.x) // grid.dx)
        first_y = max(0, (min(ay, by) - grid.outer - grid.y + grid.dy - 1) // grid.dy)
        last_y = min(self.rows - 1, (max(ay, by) + grid.outer - grid.y) // grid.dy)
        if first_x > last_x or first_y > last_y:
            return
        strip_count = last_y - first_y + 1
        self._charge(strip_count, strip_count * (last_x - first_x + 1), _MAX_CANDIDATES)

        vx, vy = bx - ax, by - ay
        length2 = vx * vx + vy * vy
        height = grid.height * (length2 or 1)
        origin_depth = top_offset * length2
        inner2 = grid.inner * grid.inner if grid.inner >= 0 else -1
        outer2 = grid.outer * grid.outer
        inner_line, outer_line = inner2 * length2, outer2 * length2
        write_stop = self._write_stop()
        writes = self.writes
        low_sum, high_sum = self.total_low, self.total_high
        lower, upper, width, records = self.lower, self.upper, self.width, self.records
        for row in range(first_y, last_y + 1):
            _poll(self.cancelled)
            ry = grid.y + row * grid.dy - ay
            row_dot, row_cross = ry * vy, ry * vx
            first_key = row * self.columns + first_x
            for col, key in enumerate(range(first_key, first_key + last_x - first_x + 1), first_x):
                old_lo, old_hi = lower[key], upper[key]
                if old_lo >= peak_low and old_hi >= peak_high:
                    continue
                rx = grid.x + col * grid.dx - ax
                lo, hi = old_lo, old_hi
                if length2:
                    dot = rx * vx + row_dot
                    cross = rx * vy - row_cross
                    cross2 = cross * cross
                    if lo < peak_low and inner2 >= 0:
                        lo = max(lo, _at_contact(dot, inner_line - cross2, length2, origin_depth,
                                                 rise, height, peak_low, False))
                    if hi < peak_high:
                        hi = max(hi, _at_contact(dot, outer_line - cross2, length2, origin_depth,
                                                 rise, height, peak_high, True))
                else:
                    distance = rx * rx + ry * ry
                    if distance <= inner2:
                        lo = max(lo, peak_low)
                    if distance <= outer2:
                        hi = max(hi, peak_high)
                if lo == old_lo and hi == old_hi:
                    continue
                if lo > hi:
                    raise ValueError("Depth range enclosure could not be established.")
                if writes >= write_stop:
                    raise ValueError("Depth range changed-record or packed payload budget exceeded.")
                records.extend((key, old_lo, old_hi, lo, hi))
                lower[key], upper[key] = lo, hi
                width[key] = _intensity(lo, hi)
                writes += 1
                low_sum += lo - old_lo
                high_sum += hi - old_hi
        self.writes, self.total_low, self.total_high = writes, low_sum, high_sum


def _bear_coordinate(value):
    numerator, denominator = value.as_integer_ratio()
    multiplier, remainder = divmod(_BEAR_SCALE, denominator)
    if remainder:
        raise ValueError("Depth range coordinate is outside the verified integer lattice.")
    return numerator * multiplier


def _verify_bear(review, cancelled):
    x_slope = x_level = y_level = plunge = 0
    for line, (row, event) in enumerate(zip(review.rows, review.events, strict=True), 1):
        if line % 256 == 1:
            _poll(cancelled)
        if line <= 4:
            kind = "state"
        elif 7 <= line <= 15158:
            kind = "feed"
        else:
            kind = "end" if line == _BEAR_EVENT_COUNT else "rapid"
        if ((row.line, row.first_event, row.event_count) != (line, line - 1, 1)
                or (event.line, event.occurrence, event.leg) != (line, 1, 1)
                or event.kind != kind or event.arc is not None or row.state.tool != 1):
            raise ValueError("Depth range requires the original Bear chronology and tool.")
        if ((line <= 4 and row.state.position_mm is not None)
                or (line == 5 and event.start_mm is not None)):
            raise ValueError("Depth range requires the original Bear opening position.")
        if kind != "feed":
            continue
        start, end = event.start_mm, event.end_mm
        if start is None or end is None or not all(isfinite(value) for value in (*start, *end)):
            raise ValueError("Depth range requires finite feed endpoints.")
        ax, ay, az, bx, by, bz = map(_bear_coordinate, (*start, *end))
        if ax != bx and ay == by:
            x_slope += az != bz
            x_level += az == bz
        elif ay != by and ax == bx and az == bz:
            y_level += 1
        elif line == 7 and (ax, ay) == (bx, by) and az > bz:
            plunge += 1
        else:
            raise ValueError("Depth range requires the original Bear feed axes.")
    if (x_slope, x_level, y_level, plunge) != (13437, 1394, 320, 1):
        raise ValueError("Depth range requires the complete Bear feed geometry.")


def _ball_tick(numerator, denominator, upper):
    """Round depth divided by one tick, including clipping to the blank."""
    if numerator <= 0:
        return 0
    if upper:
        numerator += denominator - 1
    return min(_TICKS, numerator // denominator)


class _BallProfile:
    """Depth along the feed axis at one transverse displacement."""

    __slots__ = ("base", "cap", "end_base", "first", "last", "middle", "middle_tick",
                 "peak", "rise", "root", "run", "tick")

    def __init__(self, cap, base, run, rise, rise_squared, length_squared, tick, upper):
        self.peak = 0
        if cap < 0:
            return
        root = _ball_sqrt_up if upper else isqrt
        self.peak = _ball_tick(base + root(cap), tick, upper)
        # Apply the same ceiling bias once to each branch numerator.
        self.base = base + tick - 1 if upper else base
        self.end_base = self.base - rise if run else self.base
        self.cap, self.run, self.rise = cap, run, rise
        self.tick, self.root = tick, root
        # Floor of the unconstrained optimizer's offset. Integral x selects
        # the exact branch before any directed depth rounding.
        self.first = isqrt(rise_squared * cap // length_squared) if rise and run else 0
        self.last = run + self.first
        if rise and run:
            # Retain the common numerator over run through tick division.
            self.middle_tick = run * tick
            bias = self.middle_tick - 1 if upper else 0
            self.middle = run * base + root(cap * length_squared) + bias

    def depth(self, x):
        if x == 0 or not self.peak:
            return self.peak
        if self.first < x <= self.last:
            if not self.rise:
                return self.peak
            ticks = (self.middle - self.rise * x) // self.middle_tick
        else:
            base = self.base
            if x > self.last:
                x -= self.run
                base = self.end_base
            square = self.cap - x * x
            if square < 0:
                return 0
            ticks = (base + self.root(square)) // self.tick
        if ticks <= 0:
            return 0
        return min(ticks, _TICKS)


def _ball_sqrt_up(square):
    return isqrt(square - 1) + 1 if square else 0


def _bear_candidates(lo, hi, radius, step, count):
    # A cell intersecting either edge of the closed envelope is a candidate.
    first = (lo - radius + step - 1) // step - 1
    return max(0, first), min(count - 1, (hi + radius) // step)


class _BearSweep(_Sweep):
    def __init__(self, stock, dx, dy, columns, rows, event_count, cancelled):
        if dx != dy or stock.lo[:2] != (0, 0):
            raise ValueError("Depth range requires the original square Bear grid.")
        self.step, self.radius = _bear_coordinate(dx), _bear_coordinate(stock.radius)
        self.top = _bear_coordinate(stock.hi[2])
        height = self.top - _bear_coordinate(stock.lo[2])
        self.tick, remainder = divmod(height, _TICKS)
        if remainder or not self.tick:
            raise ValueError("Depth range ticks are outside the verified integer lattice.")
        super().__init__(columns, rows, event_count, cancelled)

    def _feed(self, start, end):
        if start[2] > end[2]:
            start, end = end, start
        ax, ay, az, bx, by, bz = map(_bear_coordinate, (*start, *end))
        # The deeper endpoint becomes the longitudinal origin. Transpose Y
        # feeds and reflect reverse travel so the rise and run are nonnegative.
        along_y = ay != by
        if along_y:
            ax, ay, bx = ay, ax, by
        run, rise = abs(bx - ax), bz - az
        step, radius = self.step, self.radius
        span, cross_span = (self.rows, self.columns) if along_y else (self.columns, self.rows)
        first, last = _bear_candidates(min(ax, bx), max(ax, bx), radius, step, span)
        first_row, last_row = _bear_candidates(ay, ay, radius, step, cross_span)
        if first > last or first_row > last_row:
            return
        count, strips = last - first + 1, last_row - first_row + 1
        self._charge(strips, strips * count, _MAX_BEAR_CANDIDATES)

        base = self.top - az - radius
        rise_squared = rise * rise
        length_squared = run * run + rise_squared
        radius_squared = radius * radius
        lower, upper, width, records = self.lower, self.upper, self.width, self.records
        writes, write_stop = self.writes, self._write_stop()
        low_sum, high_sum = self.total_low, self.total_high
        reverse = bx < ax
        first_x = ax - (first + 1) * step if reverse else first * step - ax
        x_step = -step if reverse else step
        key_step = self.columns if along_y else 1
        points = []
        for a in range(first_x, first_x + count * x_step, x_step):
            b = a + step
            if a >= 0:
                points.append((a, b, None))
            elif b <= 0:
                points.append((b, a, None))
            else:
                points.append((0, a, b))
        for row in range(first_row, last_row + 1):
            _poll(self.cancelled)
            c = row * step - ay
            d = c + step
            near = max(c, -d, 0)
            far = max(-c, d)
            high = _BallProfile(radius_squared - near * near, base, run, rise, rise_squared,
                                length_squared, self.tick, True)
            if not high.peak:
                continue
            low = _BallProfile(radius_squared - far * far, base, run, rise, rise_squared,
                               length_squared, self.tick, False)
            first_key = first * self.columns + row if along_y else row * self.columns + first
            keys = range(first_key, first_key + count * key_step, key_step)
            hi_peak, lo_peak = high.peak, low.peak
            hi_depth, lo_depth = high.depth, low.depth
            for (nearest, farthest, other), key in zip(points, keys):
                old_lo, old_hi = lower[key], upper[key]
                if old_lo >= lo_peak and old_hi >= hi_peak:
                    continue
                lo, hi = old_lo, old_hi
                # Depth peaks at x=0 for fixed y and decreases outward on each
                # side. Near y gives the cell maximum and far y the minimum.
                if old_hi < hi_peak:
                    depth = hi_depth(nearest)
                    if depth > hi:
                        hi = depth
                if old_lo < lo_peak:
                    depth = lo_depth(farthest)
                    if other is not None:
                        depth = min(depth, lo_depth(other))
                    if depth > lo:
                        lo = depth
                if lo == old_lo and hi == old_hi:
                    continue
                if lo > hi:
                    raise ValueError("Depth range enclosure could not be established.")
                if writes >= write_stop:
                    raise ValueError("Depth range changed-record or packed payload budget exceeded.")
                records.extend((key, old_lo, old_hi, lo, hi))
                lower[key], upper[key] = lo, hi
                width[key] = _bear_intensity(lo, hi)
                writes += 1
                low_sum += lo - old_lo
                high_sum += hi - old_hi
        self.writes, self.total_low, self.total_high = writes, low_sum, high_sum


def solve(source: bytes, metadata: bytes, *, review: blocks.Review, pitch: float,
          cancelled=None) -> Study:
    """Bound each cell and chronological feed prefix of an admitted relief grid."""
    _poll(cancelled)
    digest = sha256(source).hexdigest() if type(source) is bytes and 0 < len(source) <= 1 << 20 else None
    pair = _supported_pair(digest, metadata, pitch)
    if pair is None:
        raise ValueError("Depth range requires a published relief program, project and spacing.")
    stock = _verified_stock(metadata, pair.digest)
    verified, (frozen_rows, frozen_events, frozen_state, revision) = _verify_path(
        review, source, pair, cancelled)

    x0, y0, z0 = map(Fraction, stock.lo)
    x1, y1, z1 = map(Fraction, stock.hi)
    width, length, height = x1 - x0, y1 - y0, z1 - z0
    columns, rows = ceil(width / Fraction(pitch)), ceil(length / Fraction(pitch))
    size = columns * rows
    if size > _MAX_CELLS or columns > 2_048:
        raise ValueError("Depth range grid budget exceeded.")
    if array("I").itemsize != 4 or array("Q").itemsize != 8:
        raise ValueError("Depth range requires 32- and 64-bit packed integer fields.")
    dx, dy = width / columns, length / rows
    if pair.digest == BEAR:
        _verify_bear(verified, cancelled)
        sweep = _BearSweep(stock, dx, dy, columns, rows, pair.event_count, cancelled)
    else:
        lattice = _lattice(stock, verified, x0, y0, dx, dy, columns, rows, cancelled)
        sweep = _FlowerSweep(lattice, columns, rows, pair.event_count, cancelled)
    for index, event in enumerate(verified.events):
        if index % 256 == 0:
            _poll(cancelled)
        sweep.event(event)
    # Include the tail so no seek needs more than half a checkpoint interval
    # plus half one event's writes. Equal offsets describe identical fields.
    if sweep.checkpoints[-1].offset != sweep.writes:
        sweep.checkpoint()
    _poll(cancelled)
    prefix, records = sweep.prefix.tobytes(), sweep.records.tobytes()
    _poll(cancelled)
    if (not _review_matches(review, pair) or review.revision != revision
            or review.rows is not frozen_rows or review.events is not frozen_events
            or review.state is not frozen_state or sha256(source).hexdigest() != digest):
        raise ValueError("Depth range review changed before publication.")
    usage, checkpoints = sweep.usage(), tuple(sweep.checkpoints)
    issued = (review, revision, frozen_rows, frozen_events, frozen_state, stock,
              usage, prefix, records, checkpoints)
    return Study(pair.engine, review, stock, pair.metadata_sha256, float(pitch), float(dx), float(dy),
                 columns, rows, pair.event_count, usage, x0, y0, dx, dy,
                 height / _TICKS, width * length * height / (size * _TICKS),
                 prefix, records, checkpoints, _publication=issued)

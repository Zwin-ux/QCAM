"""Compare sample heights against one explicitly assumed straight rapid segment."""

from array import array
from dataclasses import dataclass, field
from decimal import Context, Decimal, localcontext
from math import ceil, floor, hypot, inf, isfinite, sqrt, ulp
from struct import calcsize

from . import mill_blocks, mill_local_stock, mill_material, mill_study

MARK_LIMIT = 16_384
XY_GUARD_MM = 1e-8
Z_GUARD_MM = 1e-9
_ID_BYTES = calcsize("I")
_HEIGHT_BYTES = calcsize("d")
_INVALID = "The temporary stock and selected rapid do not share a current Working path."
_UNRESOLVED = "The straight-segment sample interval could not be resolved."
_KINDS = ("outside", "empty", "above", "near", "below", "edge")
_OUTSIDE = (0, None, None, None, None, None)
_EDGE = (5, None, None, None, None, None)
_PRECISE = Context(prec=80)


@dataclass(frozen=True, slots=True, eq=False, init=False)
class Snapshot:
    study: mill_study.Study = field(repr=False)
    preview: mill_local_stock.Preview = field(repr=False)
    index: int
    event: mill_blocks.Event = field(repr=False)
    heights: bytes = field(repr=False)

    def __init__(self):
        raise ValueError("Capture the selected rapid from its current temporary stock.")


@dataclass(frozen=True, slots=True)
class Sample:
    key: int
    kind: str
    prior_z: float
    entry: float | None
    exit: float | None
    minimum_t: float | None
    face_z: float | None
    delta_z: float | None


@dataclass(frozen=True, slots=True, eq=False)
class Comparison:
    snapshot: Snapshot = field(repr=False)
    count: int
    above: int
    below: int
    near: int
    empty: int
    edge: int
    ids: memoryview | None = field(repr=False)
    marks: bytes | None = field(repr=False)
    focus_key: int | None

    def sample(self, key: int) -> Sample:
        """Read one frozen height directly, including a center outside the segment."""
        result = self.snapshot.preview.removal
        if type(key) is not int or not 0 <= key < result.columns * result.rows:
            raise ValueError("Sample outside the temporary stock grid.")
        row, col = divmod(key, result.columns)
        x0, y0, _ = result.stock.lo
        height = memoryview(self.snapshot.heights).cast("d")[key]
        geometry = _Geometry.for_event(self.snapshot.event, result.stock)
        # A fast threshold decision can be reliable even when cancellation
        # has lost digits in an interior root. Always resolve the single
        # selected center from the accepted coordinates at high precision.
        mark, *details = geometry.precise(x0 + (col + .5) * result.pitch_x,
                                          y0 + (row + .5) * result.pitch_y, height)
        return Sample(key, _KINDS[mark], height, *details)


def _registration(study, preview):
    if (type(study) is not mill_study.Study or type(preview) is not mill_local_stock.Preview
            or type(study.original) is not mill_study.Path or type(study.working) is not mill_study.Path
            or type(preview.setup) is not mill_local_stock.Setup
            or type(preview.removal) is not mill_material.Removal
            or preview.removal is not preview._registered or preview.removal.stock is not preview.setup
            or preview._original is not study.original.review or preview._review is not study.working.review):
        raise ValueError(_INVALID)
    review = study.working.review
    if (type(review) is not mill_blocks.Review or review.blocker is not None
            or type(review.state) is not mill_blocks.State or review.state.ended is not True
            or type(review.events) is not tuple or not review.events
            or type(review.events[-1]) is not mill_blocks.Event or review.events[-1].kind != "end"
            or type(review.rows) is not tuple or review.last_line != len(review.rows)):
        raise ValueError("Compare rapid requires a complete Working path with an assessed end.")
    return review, preview.removal


def _selected(review, index):
    if type(index) is not int or not 0 <= index < len(review.events):
        raise ValueError("Choose a rapid event in the current Working path.")
    event = review.events[index]
    if (type(event) is not mill_blocks.Event or event.kind != "rapid"
            or event.arc is not None or event.feed_mm_min is not None):
        raise ValueError("Choose a rapid event in the current Working path.")
    if event.start_mm is None:
        raise ValueError("Start position unknown.")
    if (event.end_mm is None or not mill_blocks._valid_point(event.start_mm)
            or not mill_blocks._valid_point(event.end_mm)):
        raise ValueError("The rapid needs complete finite XYZ endpoints.")
    if event.start_mm == event.end_mm:
        raise ValueError("The rapid has no change in XYZ position.")
    if type(event.line) is not int or not 1 <= event.line <= len(review.rows):
        raise ValueError("The rapid is missing its source row.")
    row = review.rows[event.line - 1]
    if (type(row) is not mill_blocks.Row or row.line != event.line
            or type(row.first_event) is not int or type(row.event_count) is not int
            or not 0 <= row.first_event <= index < row.first_event + row.event_count <= len(review.events)):
        raise ValueError("The rapid is missing its source row.")
    return event


def _grid_size(result):
    columns, rows = result.columns, result.rows
    if (type(columns) is not int or type(rows) is not int
            or not 1 <= columns <= 8192 or not 1 <= rows <= 8192
            or columns * rows > 1_600_000 or (columns, rows) != result.stock.grid):
        raise ValueError("The temporary stock grid changed.")
    width, length, _ = result.stock.spans
    if (type(result.pitch_x) is not float or type(result.pitch_y) is not float
            or not 0 < result.pitch_x == width / columns
            or not 0 < result.pitch_y == length / rows):
        raise ValueError("The temporary stock spacing changed.")
    return columns * rows


def _stable_surface(result, index, events):
    if (type(result.offsets) is not tuple or len(result.offsets) != events + 1
            or type(result.volumes) is not tuple or len(result.volumes) != events + 1
            or type(result.feed_extents) is not tuple or len(result.feed_extents) != events
            or any(type(data) is not bytes for data in (result.ids, result.before, result.after))):
        raise ValueError(_INVALID)
    writes, partial = divmod(len(result.ids), _ID_BYTES)
    before, after = result.offsets[index:index + 2]
    old_volume, new_volume = result.volumes[index:index + 2]
    if (partial or len(result.before) != writes * _HEIGHT_BYTES or len(result.after) != len(result.before)
            or type(before) is not int or type(after) is not int or not 0 <= before == after <= writes
            or (index == 0 and before != 0)
            or any(type(value) not in (int, float) for value in (old_volume, new_volume))
            or not 0 <= old_volume == new_volume < inf
            or result.feed_extents[index] is not None):
        raise ValueError("The accepted surface changes at this event.")


def capture(study, preview, cursor, index: int, *, source: bytes, working: bytes) -> Snapshot:
    """Freeze the displayed pre-event heights on the cursor's owning thread."""
    review, result = _registration(study, preview)
    if not preview.current(study, source, working, preview.setup):
        raise ValueError(_INVALID)
    event = _selected(review, index)
    if type(cursor) is not mill_material.Cursor or cursor.record is not result:
        raise ValueError("Choose the current temporary stock cursor.")
    if type(cursor.index) is not int or cursor.index != index:
        raise ValueError("The temporary stock cursor is on another event.")
    size = _grid_size(result)
    heights = cursor.heights
    if (type(heights) is not array or heights.typecode != "d" or heights.itemsize != _HEIGHT_BYTES
            or len(heights) != size):
        raise ValueError("The cursor heights do not match the temporary stock grid.")
    _stable_surface(result, index, len(review.events))
    data = heights.tobytes()
    if (cursor.record is not result or cursor.heights is not heights
            or type(cursor.index) is not int or cursor.index != index or len(data) != size * _HEIGHT_BYTES):
        raise ValueError("The temporary stock cursor changed during capture.")
    snapshot = object.__new__(Snapshot)
    object.__setattr__(snapshot, "study", study)
    object.__setattr__(snapshot, "preview", preview)
    object.__setattr__(snapshot, "index", index)
    object.__setattr__(snapshot, "event", event)
    object.__setattr__(snapshot, "heights", data)
    return snapshot


def _height_mark(delta):
    if delta > Z_GUARD_MM:
        return 2
    return 4 if delta < -Z_GUARD_MM else 3


@dataclass(frozen=True, slots=True)
class _Geometry:
    start: mill_blocks.Point
    end: mill_blocks.Point
    length: float
    ux: float
    uy: float
    radius: float
    floor_z: float
    top_z: float
    roundoff: float

    @classmethod
    def for_event(cls, event, stock):
        ax, ay, _ = event.start_mm
        bx, by, _ = event.end_mm
        vx, vy = bx - ax, by - ay
        length = hypot(vx, vy)
        radius = stock.radius
        # Bound the roundoff of XY subtraction, projection and grid clipping at
        # the scale of the largest operand, including both translated origins.
        scale = max(length, radius, abs(ax), abs(ay), abs(bx), abs(by),
                    abs(stock.lo[0]), abs(stock.lo[1]), abs(stock.hi[0]), abs(stock.hi[1]))
        return cls(event.start_mm, event.end_mm, length,
                   vx / length if length else 0., vy / length if length else 0., radius,
                   stock.lo[2], stock.hi[2], 32 * ulp(scale))

    def classify(self, x, y, height):
        """Resolve just the mark in the bulk pass, without returning rounded roots."""
        if not self.floor_z <= height <= self.top_z:
            raise ValueError("A sampled height is outside the temporary stock bounds.")
        ax, ay, az = self.start
        bx, by, bz = self.end
        length = self.length
        radius = self.radius
        error = self.roundoff
        px, py = x - ax, y - ay
        if length:
            along = px * self.ux + py * self.uy
            perpendicular = abs(px * self.uy - py * self.ux)
            if along <= 0.:
                closest = hypot(px, py)
            elif along >= length:
                closest = hypot(x - bx, y - by)
            else:
                closest = perpendicular
        else:
            closest = hypot(px, py)

        gap = closest - radius
        if abs(abs(gap) - XY_GUARD_MM) <= error or 0. < length <= error:
            return self.precise(x, y, height)[0]
        if gap > XY_GUARD_MM:
            return 0
        if gap >= -XY_GUARD_MM:
            return 5

        entry, exit = 0., 1.
        if length:
            radial = (radius - perpendicular) * (radius + perpendicular)
            if radial <= 0.:
                return self.precise(x, y, height)[0]
            half = sqrt(radial)
            first, last = along - half, along + half
            interval_error = error * (1. + radius / half)
            if (first > length or last < 0.
                    or abs(first) <= interval_error or abs(last - length) <= interval_error):
                return self.precise(x, y, height)[0]
            entry, exit = max(0., first) / length, min(length, last) / length
        minimum = entry if az <= bz else exit
        if minimum == 0. or az == bz:
            face = az
        elif minimum == 1.:
            face = bz
        else:
            dz = bz - az
            face = az + minimum * dz if minimum <= .5 else bz - (1. - minimum) * dz
            # Near either height threshold, include error amplified by the
            # circle root and by the ratio of vertical to horizontal change.
            height_error = interval_error * abs(dz) / length
            height_error += 8 * ulp(max(abs(az), abs(bz), abs(height)))
            if height != self.floor_z and abs(abs(face - height) - Z_GUARD_MM) <= height_error:
                return self.precise(x, y, height)[0]
        if not (0. <= entry <= exit <= 1. and isfinite(face)):
            raise ValueError(_UNRESOLVED)
        if height == self.floor_z:
            return 1
        return _height_mark(face - height)

    def precise(self, x, y, height):
        """Resolve an inspected center or a threshold case from binary64 inputs."""
        if not self.floor_z <= height <= self.top_z:
            raise ValueError("A sampled height is outside the temporary stock bounds.")
        with localcontext(_PRECISE):
            ax, ay, az = map(Decimal, self.start)
            bx, by, bz = map(Decimal, self.end)
            vx, vy = bx - ax, by - ay
            px, py = Decimal(x) - ax, Decimal(y) - ay
            norm = vx * vx + vy * vy
            dot = px * vx + py * vy
            cross = px * vy - py * vx
            perpendicular2 = cross * cross / norm if norm else Decimal(0)
            if dot <= 0:
                distance2 = px * px + py * py
            elif dot >= norm:
                dx, dy = Decimal(x) - bx, Decimal(y) - by
                distance2 = dx * dx + dy * dy
            else:
                distance2 = perpendicular2
            radius, guard = Decimal(self.radius), Decimal(XY_GUARD_MM)
            if distance2 > (radius + guard) ** 2:
                return _OUTSIDE
            if distance2 >= (radius - guard) ** 2:
                return _EDGE

            entry, exit = Decimal(0), Decimal(1)
            if norm:
                radial = (radius * radius - perpendicular2) * norm
                if radial <= 0:
                    raise ValueError(_UNRESOLVED)
                root = radial.sqrt()
                # Use the well-separated root plus the product of roots to
                # avoid cancellation in the other root close to an endpoint.
                far = dot + root if dot >= 0 else dot - root
                near_t = (px * px + py * py - radius * radius) / far
                far_t = far / norm
                entry = max(entry, min(near_t, far_t))
                exit = min(exit, max(near_t, far_t))
            if not 0 <= entry <= exit <= 1:
                raise ValueError(_UNRESOLVED)
            minimum = entry if az <= bz else exit
            face = az if minimum == 0 else bz if minimum == 1 else az + minimum * (bz - az)
            if height == self.floor_z:
                return 1, float(entry), float(exit), float(minimum), float(face), None
            delta = float(face - Decimal(height))
            return _height_mark(delta), float(entry), float(exit), float(minimum), float(face), delta


def _bounds(start, end, pad, origin, pitch, count):
    first = ceil((min(start, end) - pad - origin) / pitch - .5)
    last = floor((max(start, end) + pad - origin) / pitch - .5)
    return max(0, first), min(count, last + 1)


def compare(snapshot: Snapshot, *, cancelled=None) -> Comparison:
    """Scan each candidate center once. Only a completed result is returned."""
    poll = mill_material._check
    poll(cancelled)
    if type(snapshot) is not Snapshot or not hasattr(snapshot, "heights"):
        raise ValueError("Capture a current rapid before comparing its sampled heights.")
    review, result = _registration(snapshot.study, snapshot.preview)
    event = _selected(review, snapshot.index)
    size = _grid_size(result)
    if (event is not snapshot.event or type(snapshot.heights) is not bytes
            or len(snapshot.heights) != size * _HEIGHT_BYTES):
        raise ValueError("The rapid snapshot does not match its selected event and grid.")
    heights = memoryview(snapshot.heights).cast("d")
    geometry = _Geometry.for_event(event, result.stock)
    pad = geometry.radius + XY_GUARD_MM + geometry.roundoff
    columns, rows = result.columns, result.rows
    pitch_x, pitch_y = result.pitch_x, result.pitch_y
    x0, y0, _ = result.stock.lo
    ax, ay, _ = event.start_mm
    bx, by, _ = event.end_mm
    left, right = _bounds(ax, bx, pad, x0, pitch_x, columns)
    first, stop = _bounds(ay, by, pad, y0, pitch_y, rows)

    ids, marks = array("I"), bytearray()
    counts = [0] * len(_KINDS)
    count = 0
    first_key = below_key = None
    classify = geometry.classify
    if left < right:
        for row in range(first, stop):
            poll(cancelled)
            y = y0 + (row + .5) * pitch_y
            base = row * columns
            for block in range(left, right, 512):
                if block != left:
                    poll(cancelled)
                for col in range(block, min(block + 512, right)):
                    key = base + col
                    mark = classify(x0 + (col + .5) * pitch_x, y, heights[key])
                    if not mark:
                        continue
                    if count == 0:
                        first_key = key
                    if mark == 4 and below_key is None:
                        below_key = key
                    counts[mark] += 1
                    count += 1
                    if count <= MARK_LIMIT:
                        ids.append(key)
                        marks.append(mark)
                    elif count == MARK_LIMIT + 1:
                        ids = marks = None

    id_view = memoryview(ids.tobytes()).cast("I") if ids is not None else None
    mark_bytes = bytes(marks) if marks is not None else None
    poll(cancelled)
    _, empty, above, near, below, edge = counts
    return Comparison(snapshot, count, above, below, near, empty, edge, id_view, mark_bytes,
                      below_key if below_key is not None else first_key)

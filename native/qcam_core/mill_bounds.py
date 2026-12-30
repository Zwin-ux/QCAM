"""Spatial bounds on one flat layer in two identified public project studies."""

from array import array
from dataclasses import dataclass, field
from fractions import Fraction
from hashlib import sha256
from math import ceil, inf, isfinite, lcm, nextafter
from sys import byteorder

from . import mill_blocks, mill_material


_SCORPION = "237ab729c95c191687489ed9228ded17d5fb912dc85802d9233dc6970fd886ba"
_SOURCES = frozenset((mill_material.STAR, _SCORPION))
_UNVISITED = 65535
_FRAME_CHUNK = 32768
_SPACINGS = (.125, .25, .5, 1.)


class BoundsCancelled(ValueError):
    """A study or frame was cancelled before publication."""


def supported(digest, pitch):
    return type(pitch) in (int,float) and digest in _SOURCES and pitch in _SPACINGS


def _poll(cancelled):
    if cancelled is None:
        return
    try:
        stop = cancelled()
    except Exception:
        raise ValueError("Cancellation callback could not be called.") from None
    if type(stop) is not bool:
        raise ValueError("Cancellation callback must return a boolean.")
    if stop:
        raise BoundsCancelled("Stock bounds cancelled.")


def _validate(source, metadata, revision, pitch):
    if type(source) is not bytes or not 1 <= len(source) <= 1 << 20:
        raise ValueError("Expected nonempty original bytes within the source limit.")
    if type(metadata) is not bytes or not 1 <= len(metadata) <= 4096:
        raise ValueError("Expected nonempty paired project bytes within the metadata limit.")
    if type(revision) is not int or revision < 1:
        raise ValueError("Revision must be a positive integer.")
    if type(pitch) not in (int, float) or pitch not in _SPACINGS:
        raise ValueError("Unsupported stock bounds spacing.")


def _outward(value, direction):
    nearest = float(value)
    if (direction == -inf and nearest > value) or (direction == inf and nearest < value):
        return nextafter(nearest, direction)
    return nearest


def _visit_bytes(visit):
    raw = visit.tobytes()
    low = int(byteorder == "big")
    return raw[low::2], raw[1 - low::2]


def _reached(visit, start, stop, low_limit, earlier_high, same_high):
    low, high = visit
    high = high[start:stop]
    earlier = int.from_bytes(high.translate(earlier_high), "little")
    same = int.from_bytes(high.translate(same_high), "little")
    by_low = int.from_bytes(low[start:stop].translate(low_limit), "little")
    return earlier | (same & by_low)


@dataclass(frozen=True, slots=True)
class Frame:
    index: int
    mask: bytes = field(repr=False)
    full: int
    boundary: int
    removed_mm3: tuple[float, float]
    remaining_mm3: tuple[float, float]


@dataclass(frozen=True, slots=True)
class Study:
    stock: mill_material.Stock
    metadata_sha256: str
    revision: int
    profile: str
    pitch: float
    columns: int
    rows: int
    pitch_x: float
    pitch_y: float
    cut_z: float
    event_count: int
    _x0: Fraction = field(repr=False)
    _y0: Fraction = field(repr=False)
    _dx: Fraction = field(repr=False)
    _dy: Fraction = field(repr=False)
    _cell_removal: Fraction = field(repr=False)
    _stock_volume: Fraction = field(repr=False)
    _possible: tuple[bytes, bytes] = field(repr=False)
    _full: tuple[bytes, bytes] = field(repr=False)

    def require_current(self, source, metadata, *, revision, pitch):
        _validate(source, metadata, revision, pitch)
        if (revision != self.revision or pitch != self.pitch
                or sha256(source).hexdigest() != self.stock.sha
                or sha256(metadata).hexdigest() != self.metadata_sha256):
            raise ValueError("Stock bounds are stale for this study context.")

    def extent(self, column, row):
        if (type(column) is not int or type(row) is not int
                or not 0 <= column < self.columns or not 0 <= row < self.rows):
            raise ValueError("Cell outside the stock bounds grid.")
        left = self._x0 + column * self._dx
        bottom = self._y0 + row * self._dy
        return left, bottom, left + self._dx, bottom + self._dy

    def visits(self, column, row):
        """First possible and first fully covered event, in the assessed history."""
        self.extent(column,row)
        key = row*self.columns + column
        indices = [lo[key]+256*hi[key] for lo,hi in (self._possible,self._full)]
        return tuple(None if n==_UNVISITED else n for n in indices)

    def frame(self, index, *, cancelled=None):
        if type(index) is not int or not -1 <= index < self.event_count:
            raise ValueError("Position outside the stock bounds study.")
        _poll(cancelled)
        size = self.columns * self.rows
        full = boundary = 0
        if index == -1:
            mask = bytes(size)
        else:
            mask = bytearray(size)
            high, low = divmod(index, 256)
            low_limit = b"\1" * (low + 1) + bytes(255 - low)
            earlier_high = b"\1" * high + bytes(256 - high)
            same_high = bytes(high) + b"\1" + bytes(255 - high)
            # One bit per byte represents a reached cell. Thresholding the two
            # visit bytes this way keeps reverse and arbitrary seeks independent.
            for start in range(0, size, _FRAME_CHUNK):
                stop = min(size, start + _FRAME_CHUNK)
                possible = _reached(self._possible, start, stop, low_limit, earlier_high, same_high)
                complete = _reached(self._full, start, stop, low_limit, earlier_high, same_high)
                unresolved = possible ^ complete
                full += complete.bit_count()
                boundary += unresolved.bit_count()
                mask[start:stop] = (unresolved | (complete << 1)).to_bytes(stop - start, "little")
                _poll(cancelled)
            mask = bytes(mask)
        low = self._cell_removal * full
        high = self._cell_removal * (full + boundary)
        removed = (_outward(low, -inf), _outward(high, inf))
        remaining = (_outward(self._stock_volume - high, -inf),
                     _outward(self._stock_volume - low, inf))
        _poll(cancelled)
        return Frame(index, mask, full, boundary, removed, remaining)


@dataclass(frozen=True, slots=True)
class _Grid:
    x: tuple[int, ...]
    y: tuple[int, ...]
    dx: int
    dy: int
    radius: int


def _strips(grid, segment):
    """Return exact closed-cell candidate ranges for each intersected row strip."""
    ax, ay, bx, by = segment
    radius = grid.radius
    dy = by - ay
    first = max(0, (ay - radius - grid.y[0] - 1) // grid.dy)
    stop = min(len(grid.y) - 1, (by + radius - grid.y[0]) // grid.dy + 1)
    # Intersect the segment with the expanded strip before finding its X span.
    # X endpoints have denominator dy (or 1 for a horizontal strip).
    denominator = dy or 1
    origin = grid.x[0] * denominator
    step = grid.dx * denominator
    padding = radius * denominator
    for row in range(first, stop):
        if dy:
            bottom = max(0, grid.y[row] - radius - ay)
            top = min(dy, grid.y[row + 1] + radius - ay)
            x1 = ax * dy + bottom * (bx - ax)
            x2 = ax * dy + top * (bx - ax)
        else:
            x1, x2 = ax, bx
        # ceil(low / step) - 1 includes the cell meeting an exact low tangent.
        left = max(0, (min(x1, x2) - padding - origin - 1) // step)
        right = min(len(grid.x) - 1, (max(x1, x2) + padding - origin) // step + 1)
        if left < right:
            yield row, left, right


def _axis_coverage(lx, ly, hx, hy, sx, sy, tx, ty, radius_squared):
    # For an axis-aligned segment its bounding rectangle is the segment itself.
    # The nearest and farthest points in the cell separate by coordinate.
    far_x = max(sx - lx, hx - tx, 0)
    far_y = max(sy - ly, hy - ty, 0)
    if far_x * far_x + far_y * far_y <= radius_squared:
        return 2
    near_x = max(sx - hx, lx - tx, 0)
    near_y = max(sy - hy, ly - ty, 0)
    return int(near_x * near_x + near_y * near_y <= radius_squared)


def _end_hits(x, y, lx, ly, hx, hy, radius_squared):
    dx = max(lx - x, x - hx, 0)
    dy = max(ly - y, y - hy, 0)
    return dx * dx + dy * dy <= radius_squared


def _diagonal_coverage(lx, ly, hx, hy, segment, radius_squared, contains, already_possible):
    # A capsule is convex. A proof for all corners covers the entire cell.
    if contains(lx, ly):
        return 2 if contains(hx, ly) and contains(lx, hy) and contains(hx, hy) else 1
    if already_possible or contains(hx, ly) or contains(lx, hy) or contains(hx, hy):
        return 1
    ax, ay, bx, by = segment
    if (_end_hits(ax, ay, lx, ly, hx, hy, radius_squared)
            or _end_hits(bx, by, lx, ly, hx, hy, radius_squared)):
        return 1

    # No corner or endpoint is close. Test centerline crossing by projecting
    # onto the rectangle axes and the centerline normal (the separating axes).
    if hx < min(ax, bx) or lx > max(ax, bx) or hy < ay or ly > by:
        return 0
    vx, vy = bx - ax, by - ay
    low_y, high_y = (hy, ly) if vx > 0 else (ly, hy)
    cross_low = (lx - ax) * vy - (low_y - ay) * vx
    cross_high = (hx - ax) * vy - (high_y - ay) * vx
    return int(cross_low <= 0 <= cross_high)


def _paint(possible, full, grid, segment, index, strips, cancelled):
    """Record first visits from one verified feed in chronological order."""
    ax, ay, bx, by = segment
    vx, vy = bx - ax, by - ay
    length_squared = vx * vx + vy * vy
    radius_squared = grid.radius * grid.radius
    radial_cross_limit = radius_squared * length_squared
    sx, tx = min(ax, bx), max(ax, bx)

    def contains(x, y):
        px, py = x - ax, y - ay
        dot = px * vx + py * vy
        if dot <= 0:
            return px * px + py * py <= radius_squared
        if dot >= length_squared:
            px, py = x - bx, y - by
            return px * px + py * py <= radius_squared
        cross = px * vy - py * vx
        return cross * cross <= radial_cross_limit

    columns = len(grid.x) - 1
    for row, left, right in strips:
        ly, hy = grid.y[row], grid.y[row + 1]
        base = row * columns
        for column in range(left, right):
            position = base + column
            if full[position] != _UNVISITED:
                continue
            lx, hx = grid.x[column], grid.x[column + 1]
            if vx and vy:
                coverage = _diagonal_coverage(lx, ly, hx, hy, segment, radius_squared,
                                              contains, possible[position] != _UNVISITED)
            else:
                coverage = _axis_coverage(lx, ly, hx, hy, sx, ay, tx, by, radius_squared)
            if coverage and possible[position] == _UNVISITED:
                possible[position] = index
            if coverage == 2:
                full[position] = index
        _poll(cancelled)


def _feeds(review, stock, cancelled):
    feeds = []
    cut_z = None
    for index, event in enumerate(review.events):
        _poll(cancelled)
        if event.kind in ("state", "end", "rapid"):
            continue
        start, end = event.start_mm, event.end_mm
        if (event.kind != "feed" or event.arc is not None or start is None or end is None
                or not all(isfinite(value) for value in (*start, *end))):
            raise ValueError("A straight feed with known endpoints is required.")
        if stock.tool_selected and review.rows[event.line - 1].state.tool != 1:
            raise ValueError("The original tool marker is missing before a feed.")
        if start[2] != end[2] and (start[:2] != end[:2] or end[2] > start[2]):
            raise ValueError("Only straight level feeds and vertical plunges are supported.")
        lowest = min(start[2], end[2])
        if cut_z is None:
            cut_z = lowest
        if lowest != cut_z or not stock.lo[2] <= lowest < stock.hi[2]:
            raise ValueError("A single modeled cutting depth within the stock is required.")
        feeds.append((index, start, end))
    if cut_z is None:
        raise ValueError("At least one supported cutting feed is required.")
    return feeds, cut_z


def solve(source, metadata, *, revision, pitch=.5, cancelled=None):
    """Precompute first possible and full coverage for the verified flat project."""
    _validate(source, metadata, revision, pitch)
    _poll(cancelled)
    digest = sha256(source).hexdigest()
    if digest not in _SOURCES:
        raise ValueError("No flat stock bounds study is available for this original.")
    stock = mill_material.interpret(digest, metadata)
    if (stock.shape != "cylindrical" or not isfinite(stock.radius) or stock.radius <= 0
            or not all(isfinite(lo) and isfinite(hi) and lo < hi
                       for lo, hi in zip(stock.lo, stock.hi, strict=True))):
        raise ValueError("Positive rectangular stock and a cylindrical profile are required.")

    if digest == mill_material.STAR:
        profile, initial = mill_blocks.GENERATOR, mill_blocks.GENERATOR_START
    else:
        profile, initial = mill_blocks.EXAMPLE, mill_blocks.EXAMPLE_START
    review = mill_blocks.evaluate(source, revision=revision, profile=profile, initial=initial,
                                  cancelled=cancelled)
    if review.blocker and review.blocker.code == "cancelled":
        raise BoundsCancelled("Stock bounds cancelled.")
    _poll(cancelled)
    if (review.blocker or not review.state.ended or not review.events
            or review.events[-1].kind != "end"):
        raise ValueError("A complete supported interpretation is required.")
    if stock.tool_selected and review.state.tool != 1:
        raise ValueError("The original tool marker is missing.")
    if len(review.events) > _UNVISITED:
        raise ValueError("Stock bounds event budget exceeded.")
    feeds, cut_z = _feeds(review, stock, cancelled)

    x0, y0, z0 = map(Fraction, stock.lo)
    x1, y1, z1 = map(Fraction, stock.hi)
    width, length = x1 - x0, y1 - y0
    columns, rows = ceil(width / Fraction(pitch)), ceil(length / Fraction(pitch))
    size = columns * rows
    if size > (3_300_000 if digest == _SCORPION else 1_600_000):
        raise ValueError("Stock bounds grid budget exceeded. Choose a coarser spacing.")
    dx, dy = width / columns, length / rows

    # All input ratios have power-of-two denominators. Add both grid counts
    # to the scale so endpoints, radius and cell boundaries are exact integers.
    denominator = max(value.as_integer_ratio()[1]
                      for value in (*stock.lo[:2], *stock.hi[:2], stock.radius))
    for _, start, end in feeds:
        denominator = max(denominator, *(value.as_integer_ratio()[1]
                                         for value in (*start[:2], *end[:2])))
    scale = denominator * lcm(columns, rows)

    def scaled(value):
        numerator, denominator = value.as_integer_ratio()
        return numerator * (scale // denominator)

    ix, iy, sx, sy = scaled(x0), scaled(y0), scaled(dx), scaled(dy)
    grid = _Grid(tuple(ix + i * sx for i in range(columns + 1)),
                 tuple(iy + j * sy for j in range(rows + 1)), sx, sy, scaled(stock.radius))
    possible = array("H", [_UNVISITED]) * size
    full = array("H", [_UNVISITED]) * size
    budget = 40_000_000
    for index, start, end in feeds:
        _poll(cancelled)
        ax, ay = map(scaled, start[:2])
        bx, by = map(scaled, end[:2])
        segment = (ax, ay, bx, by) if ay <= by else (bx, by, ax, ay)
        strips = tuple(_strips(grid, segment))
        budget -= sum(right - left for _, left, right in strips)
        if budget < 0:
            raise ValueError("Stock bounds work budget exceeded. Choose a coarser spacing.")
        _paint(possible, full, grid, segment, index, strips, cancelled)
    first_possible, first_full = _visit_bytes(possible), _visit_bytes(full)
    _poll(cancelled)
    return Study(stock, sha256(metadata).hexdigest(), revision, profile, float(pitch),
                 columns, rows, float(dx), float(dy), cut_z, len(review.events), x0, y0, dx, dy,
                 dx * dy * (z1 - Fraction(cut_z)), width * length * (z1 - z0),
                 first_possible, first_full)

"""Selected-event views of the accepted stock lowering ledger."""

from bisect import bisect_left
from dataclasses import dataclass, field
from struct import calcsize
from sys import float_info

from .mill_local_stock import Setup
from .mill_material import Removal, Stock, event_change

MARK_LIMIT = 16_384
_ID_BYTES = calcsize("I")
_HEIGHT_BYTES = calcsize("d")
_INVALID = "Selected feed details are unavailable for this material study."


@dataclass(frozen=True, slots=True, eq=False)
class Feed:
    result: Removal = field(repr=False)
    index: int
    count: int
    volume: float
    ids: memoryview = field(repr=False)
    before: memoryview = field(repr=False)
    after: memoryview = field(repr=False)
    marks: bytes | None = field(repr=False)
    first: int | None
    deeper: int | None

    def sample(self, key: int) -> tuple[float, float] | None:
        """Look up this event's exact lowering at a grid center."""
        result = self.result
        if type(key) is not int or not 0 <= key < result.columns * result.rows:
            raise ValueError("Sample outside the stock.")
        rank = bisect_left(self.ids, key)
        if rank == self.count or self.ids[rank] != key:
            return None
        old, new = self.before[rank], self.after[rank]
        if not result.stock.lo[2] <= new < old <= result.stock.hi[2]:
            raise ValueError(_INVALID)
        return old, new


def _finite(value):
    return type(value) in (int, float) and -float_info.max <= value <= float_info.max


def _grid_size(result: Removal) -> int:
    columns, rows = result.columns, result.rows
    stock = result.stock
    if (type(columns) is not int or type(rows) is not int or min(columns, rows) < 1
            or type(stock) not in (Stock, Setup)):
        raise ValueError(_INVALID)
    size = columns * rows
    if size > 1 << (8 * _ID_BYTES):
        raise ValueError(_INVALID)
    for corner in (stock.lo, stock.hi):
        if type(corner) is not tuple or len(corner) != 3 or not all(map(_finite, corner)):
            raise ValueError(_INVALID)
    width, length, depth = stock.spans
    if (not all(_finite(span) and span > 0 for span in (width, length, depth))
            or not stock.lo[2] < stock.hi[2]
            or not _finite(result.pitch_x) or not _finite(result.pitch_y)
            or not 0 < result.pitch_x == width / columns
            or not 0 < result.pitch_y == length / rows):
        raise ValueError(_INVALID)
    return size


def frame(result: Removal, index: int) -> Feed | None:
    """Return just the selected feed's immutable writes and bounded display marks."""
    if (type(result) is not Removal or type(index) is not int
            or type(result.offsets) is not tuple or not 0 <= index < len(result.offsets) - 1):
        raise ValueError("Choose an event in this material study.")
    events = len(result.offsets) - 1
    if (type(result.volumes) is not tuple or len(result.volumes) != events + 1
            or type(result.feed_extents) is not tuple or len(result.feed_extents) != events
            or any(type(data) is not bytes for data in (result.ids, result.before, result.after))):
        raise ValueError(_INVALID)
    writes, partial = divmod(len(result.ids), _ID_BYTES)
    if partial or len(result.before) != writes * _HEIGHT_BYTES or len(result.after) != len(result.before):
        raise ValueError(_INVALID)
    size = _grid_size(result)
    start, stop = result.offsets[index:index + 2]
    old_volume, new_volume = result.volumes[index:index + 2]
    extents = result.feed_extents[index]
    if (type(start) is not int or type(stop) is not int or not 0 <= start <= stop <= writes
            or stop - start > size or (index == 0 and start != 0)
            or (index == events - 1 and stop != writes)
            or not _finite(old_volume) or not _finite(new_volume) or not 0 <= old_volume <= new_volume
            or (start == stop and old_volume != new_volume)
            or (extents is None and start != stop)
            or (extents is not None and (type(extents) is not tuple or len(extents) != 2
                                         or not all(map(_finite, extents))))):
        raise ValueError(_INVALID)
    try:
        change = event_change(result, index)
    except TypeError:
        raise ValueError(_INVALID) from None
    if not change.feed:
        return None

    ids = memoryview(result.ids).cast("I")[start:stop]
    before = memoryview(result.before).cast("d")[start:stop]
    after = memoryview(result.after).cast("d")[start:stop]
    count = change.cells
    if count > MARK_LIMIT:
        return Feed(result, index, count, change.volume, ids, before, after, None, None, None)

    floor, top = result.stock.lo[2], result.stock.hi[2]
    marks = bytearray(count)
    previous, first = -1, 0
    for rank, (key, old, new) in enumerate(zip(ids, before, after, strict=True)):
        if not (previous < key < size and floor <= new < old <= top):
            raise ValueError(_INVALID)
        previous = key
        mark = 1 if old == top else 2
        marks[rank] = mark
        first += mark == 1
    return Feed(result, index, count, change.volume, ids, before, after,
                bytes(marks), first, count - first)

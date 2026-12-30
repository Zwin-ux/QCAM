"""Review the rapids against prior sample heights in one Working preview."""

from array import array
from dataclasses import dataclass, field
from math import inf, isfinite, nextafter

from . import mill_blocks, mill_local_stock, mill_material, mill_rapid

MAX_RAPIDS = 8192
WORK_LIMIT = 4_000_000
_EVENT_LIMIT = 100_000
_POLL_INTERVAL = 512
_CYCLE_PREFIX = (("rapid",), ("rapid", "feed"), ("feed",))
_BAD_LEDGER = "The temporary stock ledger is inconsistent. Rebuild the preview."
_BAD_PATH = "The Working path and source rows disagree. Review the current copy."


@dataclass(frozen=True, slots=True)
class Row:
    index: int
    line: int
    occurrence: int
    leg: int
    status: str
    empty: int | None
    above: int | None
    near: int | None
    below: int | None
    edge: int | None
    focus_key: int | None

    @property
    def count(self) -> int | None:
        if self.status != "assessed":
            return None
        return sum((self.empty, self.above, self.near, self.below, self.edge))


@dataclass(frozen=True, slots=True, eq=False)
class Summary:
    study: object = field(repr=False)
    preview: object = field(repr=False)
    rows: tuple[Row, ...] = field(repr=False)
    work: int

    @property
    def assessed(self) -> int:
        return sum(row.status == "assessed" for row in self.rows)

    @property
    def with_below(self) -> int:
        return sum(bool(row.below) for row in self.rows)

    @property
    def with_edge(self) -> int:
        return sum(bool(row.edge) for row in self.rows)

    @property
    def outside(self) -> int:
        return sum(row.count == 0 for row in self.rows)

    @property
    def unknown(self) -> int:
        return sum(row.status == "unknown" for row in self.rows)

    @property
    def stationary(self) -> int:
        return sum(row.status == "stationary" for row in self.rows)


def _buffers(result, events):
    if (type(result.offsets) is not tuple or len(result.offsets) != events + 1
            or type(result.volumes) is not tuple or len(result.volumes) != events + 1
            or type(result.feed_extents) is not tuple or len(result.feed_extents) != events
            or any(type(data) is not bytes for data in (result.ids, result.before, result.after))):
        raise ValueError(_BAD_LEDGER)
    writes, partial = divmod(len(result.ids), mill_rapid._ID_BYTES)
    if (partial or writes > mill_material._WRITE_LIMIT
            or len(result.before) != writes * mill_rapid._HEIGHT_BYTES
            or len(result.after) != len(result.before)
            or type(result.offsets[0]) is not int or result.offsets[0] != 0
            or type(result.offsets[-1]) is not int or result.offsets[-1] != writes
            or type(result.volumes[0]) not in (int, float) or result.volumes[0] != 0):
        raise ValueError(_BAD_LEDGER)
    return (memoryview(result.ids).cast("I"), memoryview(result.before).cast("d"),
            memoryview(result.after).cast("d"))


def _event_kind(event, row, point, setup):
    if (type(event) is not mill_blocks.Event or type(event.kind) is not str
            or event.kind not in mill_local_stock._EVENTS
            or type(event.line) is not int or event.line != row.line
            or type(event.occurrence) is not int or event.occurrence < 1
            or type(event.leg) is not int or event.leg < 1):
        raise ValueError(_BAD_PATH)
    kind = event.kind
    if kind in ("state", "end"):
        if (event.start_mm is not None or event.end_mm is not None
                or (kind == "end" and row.event_count != 1)):
            raise ValueError(_BAD_PATH)
    elif (event.end_mm is None or not mill_blocks._valid_point(event.end_mm)
            or not mill_blocks._valid_point(event.start_mm) or event.start_mm != point):
        raise ValueError(_BAD_PATH)
    if ((kind == "end") != row.state.ended or (kind != "arc" and event.arc is not None)
            or (kind not in ("feed", "arc") and event.feed_mm_min is not None)):
        raise ValueError(_BAD_PATH)
    if (kind in ("feed", "arc")
            and (event.start_mm is None or event.feed_mm_min is None
                 or not mill_blocks._valid_feed(event.feed_mm_min)
                 or event.feed_mm_min != row.state.feed_mm_min)):
        raise ValueError(_BAD_PATH)
    if kind in ("feed", "rapid") and row.state.motion == "G81" and row.state.plane != "G17":
        raise ValueError("Temporary stock requires an XY drilling cycle.")
    if ((kind == "rapid" and row.state.motion not in ("G0", "G81"))
            or (kind == "feed" and row.state.motion not in ("G1", "G81"))
            or (kind in ("rapid", "feed") and row.state.motion == "G81" and row.event_count == 1)):
        raise ValueError(_BAD_PATH)
    if kind == "arc" and not setup.interpolate_xy:
        raise ValueError("Rebuild the temporary preview with interpolated XY arcs.")
    return kind


def _charge(remaining, units):
    if units > remaining:
        raise ValueError("Rapid review exceeds its work limit. Choose coarser temporary stock spacing.")
    return remaining - units


def _clip_row(ax, ay, vx, vy, y, pad, error, origin, pitch, columns, left, right):
    if abs(vy) <= error or vx == 0.:
        return left, right

    # Start from the single-event rectangle. Expand the Y band before finding
    # its segment fractions and round the interval outward. Expand X as well
    # to account for roundoff at the interpolated endpoints.
    wide = pad + error
    delta = y - ay
    a, b = (delta - wide) / vy, (delta + wide) / vy
    if not isfinite(a) or not isfinite(b):
        return left, right
    start = max(0., nextafter(min(a, b), -inf))
    stop = min(1., nextafter(max(a, b), inf))
    if start > stop:
        return left, right
    xa, xb = ax + start * vx, ax + stop * vx
    lo, hi = mill_rapid._bounds(xa, xb, wide, origin, pitch, columns)
    return max(left, lo), min(right, hi)


def _assess(event, index, result, heights, remaining, cancelled):
    stock = result.stock
    geometry = mill_rapid._Geometry.for_event(event, stock)
    pad = geometry.radius + mill_rapid.XY_GUARD_MM + geometry.roundoff
    columns, rows = result.columns, result.rows
    pitch_x, pitch_y = result.pitch_x, result.pitch_y
    x0, y0, _ = stock.lo
    ax, ay, _ = event.start_mm
    bx, by, _ = event.end_mm
    vx, vy = bx - ax, by - ay
    left, right = mill_rapid._bounds(ax, bx, pad, x0, pitch_x, columns)
    first, stop = mill_rapid._bounds(ay, by, pad, y0, pitch_y, rows)

    counts = [0] * 6
    first_key = below_key = None
    classify = geometry.classify
    if left < right:
        for row in range(first, stop):
            mill_material._check(cancelled)
            remaining = _charge(remaining, 1)
            y = y0 + (row + .5) * pitch_y
            base = row * columns
            lo, hi = _clip_row(ax, ay, vx, vy, y, pad, geometry.roundoff,
                               x0, pitch_x, columns, left, right)
            for block in range(lo, hi, _POLL_INTERVAL):
                if block != lo:
                    mill_material._check(cancelled)
                limit = min(block + _POLL_INTERVAL, hi)
                remaining = _charge(remaining, limit - block)
                for col in range(block, limit):
                    key = base + col
                    mark = classify(x0 + (col + .5) * pitch_x, y, heights[key])
                    if mark:
                        counts[mark] += 1
                        if first_key is None:
                            first_key = key
                        if mark == 4 and below_key is None:
                            below_key = key

    focus = below_key if below_key is not None else first_key
    return Row(index, event.line, event.occurrence, event.leg, "assessed", *counts[1:], focus), remaining


def _replay(study, preview, source, working, cancelled, work_limit):
    review, result = mill_rapid._registration(study, preview)
    total = len(review.events)
    if total > _EVENT_LIMIT:
        raise ValueError("The Working path exceeds the rapid review event limit.")
    setup = preview.setup
    if not preview.current(study, source, working, setup):
        raise ValueError("Review the exact Working copy and its current temporary stock.")
    if review.sha256 == study.original.review.sha256 and review.sha256 in mill_material.SOURCES:
        raise ValueError("This unchanged program is reserved for its paired project stock.")
    if len(review.rows) > review.limits.max_lines or review.state.tool is not None:
        raise ValueError(_BAD_PATH)

    size = mill_rapid._grid_size(result)
    ids, before, after = _buffers(result, total)
    floor_z, top_z = setup.lo[2], setup.hi[2]
    area = result.pitch_x * result.pitch_y
    mill_material._check(cancelled)
    heights = array("d", [top_z]) * size
    rows = []
    remaining = work_limit
    offset = end_index = 0
    volume = 0.
    has_feed = has_arc = False
    point = review.initial.position_mm
    physical_rows = mill_blocks._physical_rows(working)
    for line, source_row in enumerate(review.rows, 1):
        mill_material._check(cancelled)
        if (type(source_row) is not mill_blocks.Row or not mill_blocks._valid_state(source_row.state)
                or source_row.state.tool is not None
                or any(type(value) is not int for value in (source_row.line, source_row.start,
                       source_row.stop, source_row.first_event, source_row.event_count))
                or source_row.line != line or source_row.first_event != end_index
                or (source_row.start, source_row.stop) != next(physical_rows, None)
                or source_row.stop - source_row.start > review.limits.max_line_bytes
                or not 0 <= source_row.event_count <= total - end_index):
            raise ValueError(_BAD_PATH)
        start_index, end_index = end_index, end_index + source_row.event_count
        cycle = source_row.event_count > 1
        if cycle and source_row.state.motion != "G81":
            raise ValueError(_BAD_PATH)
        occurrence = leg = 1
        retract = False
        for index in range(start_index, end_index):
            mill_material._check(cancelled)
            event = review.events[index]
            kind = _event_kind(event, source_row, point, setup)
            if (event.occurrence != occurrence or event.leg != leg
                    or occurrence > review.limits.max_repeats):
                raise ValueError(_BAD_PATH)
            if cycle:
                # A cycle visit has one or two positioning rapids, then
                # feed and retract. Only the retract completes the visit.
                if retract:
                    if kind != "rapid":
                        raise ValueError(_BAD_PATH)
                    occurrence += 1
                    leg = 1
                    retract = False
                elif kind in _CYCLE_PREFIX[leg - 1]:
                    leg += 1
                    retract = kind == "feed"
                else:
                    raise ValueError(_BAD_PATH)
            if kind == "end" and index != total - 1:
                raise ValueError(_BAD_PATH)
            if event.end_mm is not None:
                point = event.end_mm
            stop = result.offsets[index + 1]
            extent = result.feed_extents[index]
            cutting = kind in ("feed", "arc")
            if (type(stop) is not int or not offset <= stop <= len(ids)
                    or (not cutting and (stop != offset or extent is not None))):
                raise ValueError(_BAD_LEDGER)
            if cutting:
                has_feed = True
                if kind == "arc":
                    mill_local_stock._level_xy(event, source_row, review.profile)
                    has_arc = True
                if (type(extent) is not tuple or len(extent) != 2
                        or not all(type(value) in (int, float) and isfinite(value) for value in extent)):
                    raise ValueError(_BAD_LEDGER)
                # Both feed and arc sweeps lower centers in row-major order.
                last_key = -1
                for block in range(offset, stop, _POLL_INTERVAL):
                    mill_material._check(cancelled)
                    for write in range(block, min(block + _POLL_INTERVAL, stop)):
                        key, old, new = ids[write], before[write], after[write]
                        if not last_key < key < size or old != heights[key] or not floor_z <= new < old:
                            raise ValueError(_BAD_LEDGER)
                        last_key = key
                        heights[key] = new
                        volume += (old - new) * area
            recorded = result.volumes[index + 1]
            if type(recorded) not in (int, float) or recorded != volume:
                raise ValueError(_BAD_LEDGER)
            offset = stop
            if kind == "rapid":
                mill_rapid._stable_surface(result, index, total)
                if len(rows) >= MAX_RAPIDS:
                    raise ValueError("The Working path has too many rapids for one list. Compare one rapid.")
                if event.start_mm is None or event.start_mm == event.end_mm:
                    status = "unknown" if event.start_mm is None else "stationary"
                    row = Row(index, line, event.occurrence, event.leg, status,
                              None, None, None, None, None, None)
                else:
                    mill_rapid._selected(review, index)
                    row, remaining = _assess(event, index, result, heights, remaining, cancelled)
                rows.append(row)
        if leg != 1 or point != source_row.state.position_mm:
            raise ValueError(_BAD_PATH)

    if (end_index != total or next(physical_rows, None) is not None
            or review.state != review.rows[-1].state):
        raise ValueError(_BAD_PATH)
    if not has_feed or has_arc != setup.interpolate_xy:
        raise ValueError("The Working path and its temporary stock assumptions disagree. Rebuild the preview.")
    summary = Summary(study, preview, tuple(rows), work_limit - remaining)
    mill_material._check(cancelled)
    return summary


def summarize(study, preview, *, source: bytes, working: bytes,
              cancelled=None, work_limit=WORK_LIMIT) -> Summary:
    """Return a complete ordered list tied to the accepted Working preview."""
    mill_material._check(cancelled)
    if type(work_limit) is not int or not 1 <= work_limit <= WORK_LIMIT:
        raise ValueError("Choose a whole-number rapid review work limit from 1 to 4,000,000.")
    try:
        return _replay(study, preview, source, working, cancelled, work_limit)
    except ArithmeticError as exc:
        raise ValueError("Rapid review could not resolve the sampled geometry. Rebuild temporary stock.") from exc

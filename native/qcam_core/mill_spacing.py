"""Compare category presence on two sample grids at the same Working events."""

from dataclasses import dataclass, field, replace
from operator import attrgetter

from . import mill_blocks, mill_local_stock, mill_material, mill_rapid, mill_rapids

KINDS = ("empty", "above", "near", "below", "edge")
_Counts = tuple[int, int, int, int, int]
_counts = attrgetter(*KINDS)
_identity = attrgetter("index", "line", "occurrence", "leg")
_POLL_INTERVAL = 512
_BAD_LIST = "The rapid list does not match the current Working path. Review rapids again."


@dataclass(frozen=True, slots=True)
class Change:
    current: mill_rapids.Row
    other: _Counts | None
    only_current: tuple[str, ...]
    only_other: tuple[str, ...]
    status: str

    @property
    def below_changed(self) -> bool:
        return "below" in self.only_current or "below" in self.only_other

    @property
    def edge_changed(self) -> bool:
        return "edge" in self.only_current or "edge" in self.only_other

    @property
    def coverage_changed(self) -> bool:
        return self.other is not None and bool(self.current.count) != any(self.other)


@dataclass(frozen=True, slots=True)
class Comparison:
    current: mill_rapids.Summary = field(repr=False)
    other_setup: mill_local_stock.Setup
    other_work: int
    rows: tuple[Change, ...] = field(repr=False)

    @property
    def changed(self) -> int:
        return sum(row.status == "changed" for row in self.rows)

    @property
    def counts_only(self) -> int:
        return sum(row.status == "counts_only" for row in self.rows)

    @property
    def same(self) -> int:
        return sum(row.status == "same" for row in self.rows)

    @property
    def unassessed(self) -> int:
        return sum(row.status == "unassessed" for row in self.rows)

    @property
    def below_changed(self) -> int:
        return sum(row.below_changed for row in self.rows)

    @property
    def edge_changed(self) -> int:
        return sum(row.edge_changed for row in self.rows)

    @property
    def coverage_changed(self) -> int:
        return sum(row.coverage_changed for row in self.rows)


def _preview_grid(study, preview, source, working):
    review, removal = mill_rapid._registration(study, preview)
    if not preview.current(study, source, working, preview.setup):
        raise ValueError("Review the exact Working copy and its current temporary stock.")
    if review.sha256 == study.original.review.sha256 and review.sha256 in mill_material.SOURCES:
        raise ValueError("This unchanged program is reserved for its paired project stock.")
    if len(review.events) > mill_rapids._EVENT_LIMIT:
        raise ValueError("The Working path exceeds the rapid review event limit.")
    return review, mill_rapid._grid_size(removal)


def _rapid_status(review, event, index):
    if (type(event.line) is not int or not 1 <= event.line <= len(review.rows)
            or type(event.occurrence) is not int or not 1 <= event.occurrence <= review.limits.max_repeats
            or type(event.leg) is not int or event.leg < 1
            or event.arc is not None or event.feed_mm_min is not None
            or event.end_mm is None or not mill_blocks._valid_point(event.end_mm)
            or not mill_blocks._valid_point(event.start_mm)):
        raise ValueError(_BAD_LIST)
    source_row = review.rows[event.line - 1]
    if (type(source_row) is not mill_blocks.Row or type(source_row.line) is not int
            or source_row.line != event.line or type(source_row.first_event) is not int
            or type(source_row.event_count) is not int
            or not 0 <= source_row.first_event <= index < source_row.first_event + source_row.event_count
            <= len(review.events)):
        raise ValueError(_BAD_LIST)
    if event.start_mm is None:
        return "unknown"
    return "stationary" if event.start_mm == event.end_mm else "assessed"


def _row_count(row, identity, status, size):
    if type(row) is not mill_rapids.Row or type(row.status) is not str or row.status != status:
        raise ValueError(_BAD_LIST)
    fields = _identity(row)
    if any(type(value) is not int for value in fields) or fields != identity:
        raise ValueError(_BAD_LIST)
    counts = _counts(row)
    focus = row.focus_key
    if status != "assessed":
        if any(value is not None for value in counts) or focus is not None:
            raise ValueError(_BAD_LIST)
        return 0
    if any(type(value) is not int or not 0 <= value <= size for value in counts):
        raise ValueError(_BAD_LIST)
    total = sum(counts)
    if total > size or (total == 0 and focus is not None) or (
            total > 0 and (type(focus) is not int or not 0 <= focus < size)):
        raise ValueError(_BAD_LIST)
    return total


def _check_summary(summary, study, preview, review, size, cancelled):
    if (type(summary) is not mill_rapids.Summary or summary.study is not study
            or summary.preview is not preview or type(summary.rows) is not tuple
            or len(summary.rows) > mill_rapids.MAX_RAPIDS
            or type(summary.work) is not int or not 0 <= summary.work <= mill_rapids.WORK_LIMIT):
        raise ValueError(_BAD_LIST)

    row_index = centers = 0
    for index, event in enumerate(review.events):
        if index % _POLL_INTERVAL == 0:
            mill_material._check(cancelled)
        if type(event) is not mill_blocks.Event:
            raise ValueError(_BAD_LIST)
        if event.kind != "rapid":
            continue
        if row_index >= len(summary.rows):
            raise ValueError(_BAD_LIST)
        status = _rapid_status(review, event, index)
        identity = (index, event.line, event.occurrence, event.leg)
        centers += _row_count(summary.rows[row_index], identity, status, size)
        row_index += 1
    if row_index != len(summary.rows) or centers > summary.work:
        raise ValueError(_BAD_LIST)


def _change(current, other):
    if current.status != "assessed":
        return Change(current, None, (), (), "unassessed")
    current_counts, other_counts = _counts(current), _counts(other)
    only_current = tuple(kind for kind, left, right in zip(KINDS, current_counts, other_counts)
                         if left and not right)
    only_other = tuple(kind for kind, left, right in zip(KINDS, current_counts, other_counts)
                       if right and not left)
    if only_current or only_other:
        status = "changed"
    else:
        status = "same" if current_counts == other_counts else "counts_only"
    return Change(current, other_counts, only_current, only_other, status)


def compare(study, preview, current, other_pitch, *, source: bytes, working: bytes,
            cancelled=None) -> Comparison:
    """Assess one alternate spacing using the completed current rapid list."""
    mill_material._check(cancelled)
    if type(other_pitch) is not int or other_pitch not in mill_local_stock._PITCHES:
        raise ValueError("Choose a supported maximum sample spacing.")
    try:
        review, size = _preview_grid(study, preview, source, working)
        if preview.setup.pitch == other_pitch:
            raise ValueError("Choose a different maximum sample spacing.")
        _check_summary(current, study, preview, review, size, cancelled)

        other_setup = replace(preview.setup, pitch=other_pitch)
        if other_setup.grid == preview.setup.grid:
            raise ValueError("Both maximum spacings give the same sample grid. Choose another spacing.")
        mill_material._check(cancelled)
        alternate = mill_local_stock.solve(study, source, working, other_setup, cancelled=cancelled)
        mill_material._check(cancelled)
        other_review, other_size = _preview_grid(study, alternate, source, working)
        if other_review is not review or alternate.setup != other_setup:
            raise ValueError("The alternate preview does not match the requested stock and Working path.")

        other = mill_rapids.summarize(study, alternate, source=source, working=working,
                                     cancelled=cancelled)
        mill_material._check(cancelled)
        _check_summary(other, study, alternate, review, other_size, cancelled)

        rows = []
        for index, (left, right) in enumerate(zip(current.rows, other.rows, strict=True)):
            if index % _POLL_INTERVAL == 0:
                mill_material._check(cancelled)
            rows.append(_change(left, right))
        result = Comparison(current, other_setup, other.work, tuple(rows))
        del other, alternate
    except ArithmeticError as exc:
        raise ValueError("The spacing comparison could not resolve the sampled geometry.") from exc
    mill_material._check(cancelled)
    return result

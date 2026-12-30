"""Compare the assessed ordinal ranges of two current offline mill reviews."""

from dataclasses import fields, is_dataclass
from math import isfinite
from typing import NamedTuple

from .mill_blocks import Limits, State


class Location(NamedTuple):
    line: int
    occurrence: int | None
    leg: int | None


class Difference(NamedTuple):
    index: int
    left: Location
    right: Location
    fields: tuple[str, ...]


class Coverage(NamedTuple):
    sha256: str
    revision: int
    profile: str
    setup: str | None
    last_line: int
    blocker_line: int | None
    blocker_code: str | None
    states: int
    motions: int
    unmatched_states: tuple[int, int] | None
    unmatched_motions: tuple[int, int] | None
    initial: State
    limits: Limits


class Comparison(NamedTuple):
    frame: str
    camera: str | None
    left: Coverage
    right: Coverage
    changes: tuple[str, ...]
    confounded: bool
    paired_states: int
    paired_motions: int
    first_state: Difference | None
    first_motion: Difference | None
    volume_delta_mm3: None


class ChangePoint(NamedTuple):
    event: int
    kind: str
    difference: Difference


def change_points(review, comparison, *, working: bool) -> tuple[ChangePoint, ...]:
    """Order the first state and motion differences by this copy's event index.

    The two comparison ordinals count different things. A state belongs to the
    completed row. A motion belongs to a particular visit and leg of that row.
    """
    owner = comparison.right if working else comparison.left
    if ((owner.sha256, owner.revision, owner.profile, owner.last_line, owner.initial, owner.limits)
            != (review.sha256, review.revision, review.profile, review.last_line, review.initial, review.limits)):
        raise ValueError("Review changed. Compare the current copies again.")
    points = []
    for kind, diff in (("state", comparison.first_state), ("motion", comparison.first_motion)):
        if diff is None:
            continue
        location = diff.right if working else diff.left
        if not 1 <= location.line <= len(review.rows):
            raise ValueError("The change is outside the assessed range.")
        row = review.rows[location.line - 1]
        stop = row.first_event + row.event_count
        if row.event_count < 1 or not 0 <= row.first_event < stop <= len(review.events):
            raise ValueError("The changed row has no assessed event.")
        if kind == "state":
            index = stop - 1
        else:
            for index in range(row.first_event, stop):
                event = review.events[index]
                if (event.kind in _MOTION_KINDS and event.occurrence == location.occurrence
                        and event.leg == location.leg):
                    break
            else:
                raise ValueError("The changed motion is outside this visit.")
        if review.events[index].line != location.line:
            raise ValueError("The change belongs to another line.")
        points.append(ChangePoint(index, kind, diff))
    return tuple(sorted(points, key=lambda point: point.event))


class ComparisonCancelled(ValueError):
    """The caller cancelled before a comparison could be returned."""


_MOTION_KINDS = ("rapid", "feed", "arc")
_EVENT_KINDS = (*_MOTION_KINDS, "state", "end")
_BLOCKER_CODES = ("unsupported", "invalid", "conflict", "missing_context",
                  "limit", "cancelled", "after_end")
_MOTION_FIELDS = ("kind", "start_mm", "end_mm", "feed_mm_min")
_ARC_FIELDS = ("plane", "center_uv", "turns")


def _identifier(value):
    return type(value) is str and 1 <= len(value) <= 128 and bool(value.strip())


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
        raise ComparisonCancelled("Comparison was cancelled.")


def _record_fields(value):
    if not is_dataclass(value) or isinstance(value, type):
        raise ValueError("Expected a dataclass instance for state or assumptions.")
    return {field.name: getattr(value, field.name) for field in fields(value)}


def _changed_fields(left, right):
    changed = left.keys() ^ right.keys()
    changed.update(name for name in left.keys() & right.keys() if left[name] != right[name])
    return tuple(sorted(changed))


def _number(value):
    return type(value) is int or (type(value) is float and isfinite(value))


def _point(value, dimensions):
    return type(value) is tuple and len(value) == dimensions and all(map(_number, value))


def _motion_fields(event):
    if type(event.kind) is not str or event.kind not in _MOTION_KINDS:
        raise ValueError("Expected a motion event.")
    values = {name: getattr(event, name) for name in _MOTION_FIELDS}
    if ((event.start_mm is not None and not _point(event.start_mm, 3))
            or not _point(event.end_mm, 3)
            or (event.feed_mm_min is not None and not _number(event.feed_mm_min))):
        raise ValueError("Motion event coordinates or feed are invalid.")
    arc = getattr(event, "arc", None)
    if arc is not None:
        if (type(arc.plane) is not str or not arc.plane.strip()
                or not _point(arc.center_uv, 2) or type(arc.turns) is not int):
            raise ValueError("Arc details are invalid.")
        values.update((f"arc.{name}", getattr(arc, name)) for name in _ARC_FIELDS)
    elif event.kind == "arc":
        raise ValueError("Arc motion requires arc details.")
    return values


def motion_changes(left_event, right_event) -> tuple[str, ...]:
    """Return the changed normalized fields for an ordinal motion pair."""
    try:
        return _changed_fields(_motion_fields(left_event), _motion_fields(right_event))
    except AttributeError:
        raise ValueError("Motion event is missing a required attribute.") from None


def _scan(run, setup, cancelled):
    rows, events = run.rows, run.events
    if (type(rows) is not tuple or type(events) is not tuple
            or len(rows) > 50_000 or len(events) > 100_000):
        raise ValueError("Review rows or events exceed the supported structure or bounds.")
    if (type(run.last_line) is not int or run.last_line != len(rows)
            or type(run.revision) is not int or run.revision < 1
            or type(run.sha256) is not str or len(run.sha256) != 64
            or any(character not in "0123456789abcdef" for character in run.sha256)
            or type(run.profile) is not str or not run.profile.strip()):
        raise ValueError("Review identity or last line is invalid.")
    blocker = run.blocker
    if blocker is not None and (
        type(blocker.line) is not int or blocker.line != run.last_line + 1
        or type(blocker.code) is not str or blocker.code not in _BLOCKER_CODES
        or type(blocker.reason) is not str or not blocker.reason.strip()
    ):
        raise ValueError("Review blocker is invalid.")

    states, motions = [], []
    next_event = previous_stop = 0
    for line, row in enumerate(rows, 1):
        _poll(cancelled)
        if (any(type(value) is not int for value in
                (row.line, row.start, row.stop, row.first_event, row.event_count))
                or row.line != line or not previous_stop <= row.start <= row.stop
                or row.first_event != next_event
                or not 0 <= row.event_count <= len(events) - next_event):
            raise ValueError("Review row or event ownership is invalid.")
        previous_stop = row.stop
        state_fields = _record_fields(row.state)
        if row.event_count:
            states.append((Location(line, None, None), state_fields))
        occurrence, leg = 1, 0
        for event_index in range(next_event, next_event + row.event_count):
            _poll(cancelled)
            event = events[event_index]
            position = (event.occurrence, event.leg)
            next_leg = (occurrence, leg + 1)
            next_occurrence = (occurrence + 1, 1) if leg else next_leg
            if (any(type(value) is not int for value in (event.line, *position))
                    or event.line != line or position not in (next_leg, next_occurrence)):
                raise ValueError("Review event location is invalid.")
            occurrence, leg = position
            if type(event.kind) is not str or event.kind not in _EVENT_KINDS:
                raise ValueError("Review event kind is unsupported.")
            if event.kind in _MOTION_KINDS:
                motions.append((Location(line, occurrence, leg), _motion_fields(event)))
            elif (event.start_mm, event.end_mm, event.feed_mm_min) != (None, None, None):
                raise ValueError("Nonmotion event carries motion values.")
        next_event += row.event_count
    if next_event != len(events):
        raise ValueError("Review has events without an owning row.")

    coverage = Coverage(run.sha256, run.revision, run.profile, setup, run.last_line,
                        None if blocker is None else blocker.line,
                        None if blocker is None else blocker.code,
                        len(states), len(motions), None, None, run.initial, run.limits)
    return coverage, states, motions


def _first_difference(left, right, cancelled):
    for index, ((left_at, left_fields), (right_at, right_fields)) in enumerate(zip(left, right), 1):
        _poll(cancelled)
        changed = _changed_fields(left_fields, right_fields)
        if changed:
            return Difference(index, left_at, right_at, changed)
    return None


def _unmatched(total, paired):
    return (paired + 1, total) if total > paired else None


def compare(left, right, *, frame, camera=None, left_setup=None, right_setup=None,
            cancelled=None) -> Comparison:
    """Compare reviews in the caller's declared common XYZ frame.

    The caller checks both reviews for freshness before comparison.
    """
    if not _identifier(frame) or any(value is not None and not _identifier(value)
                                     for value in (camera, left_setup, right_setup)):
        raise ValueError("Identifiers must be nonblank strings up to 128 characters.")
    if cancelled is not None and not callable(cancelled):
        raise ValueError("Cancellation callback must be callable.")
    _poll(cancelled)
    try:
        left_coverage, left_states, left_motions = _scan(left, left_setup, cancelled)
        right_coverage, right_states, right_motions = _scan(right, right_setup, cancelled)
        changes = [name for name in ("profile", "setup")
                   if getattr(left_coverage, name) != getattr(right_coverage, name)]
        for name in ("initial", "limits"):
            left_fields = _record_fields(getattr(left, name))
            right_fields = _record_fields(getattr(right, name))
            changes.extend(f"{name}.{field}" for field in _changed_fields(left_fields, right_fields))
    except AttributeError:
        raise ValueError("Review record is missing a required attribute.") from None

    paired_states = min(left_coverage.states, right_coverage.states)
    paired_motions = min(left_coverage.motions, right_coverage.motions)
    left_coverage, right_coverage = (
        coverage._replace(unmatched_states=_unmatched(coverage.states, paired_states),
                          unmatched_motions=_unmatched(coverage.motions, paired_motions))
        for coverage in (left_coverage, right_coverage)
    )
    return Comparison(frame, camera, left_coverage, right_coverage, tuple(sorted(changes)),
                      bool(changes), paired_states, paired_motions,
                      _first_difference(left_states, right_states, cancelled),
                      _first_difference(left_motions, right_motions, cancelled), None)

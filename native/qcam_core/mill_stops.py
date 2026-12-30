"""Navigate pauses within a single evaluated Virtual Mill review."""

from bisect import bisect_left, bisect_right
from dataclasses import dataclass
import re

from . import mill_blocks


_MOTION = ("rapid", "feed", "arc")
_KINDS = (*_MOTION, "state", "end")
_CHANGES = ("units", "plane", "distance", "retract", "motion", "feed_mm_min",
            "tool", "spindle")
_WARNINGS = ("unknown_start", "radius_mismatch")
_LINE_END = re.compile(rb"\r\n|\r|\n")
_MAX_LINES = 50_000
_MAX_ADVANCE = 100_000


class PlaybackCancelled(ValueError):
    """The caller cancelled construction or a policy rebuild."""


class PlaybackExpired(ValueError):
    """The owning session closed this playback."""


@dataclass(frozen=True, slots=True)
class Coverage:
    sha256: str
    revision: int
    profile: str
    total_lines: int
    last_line: int
    event_count: int
    last_event: int | None
    last_motion: int | None
    blocker_line: int | None
    blocker_code: str | None
    unknown: tuple[int, int] | None


@dataclass(frozen=True, slots=True)
class Issue:
    code: str
    line: int
    index: int | None


@dataclass(frozen=True, slots=True)
class Stop:
    index: int | None
    line: int
    occurrence: int | None
    leg: int | None
    kind: str
    reasons: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _Policy:
    stops: tuple[Stop, ...]
    positions: tuple[int, ...]
    unavailable: tuple[int, ...]


def _poll(cancelled):
    if cancelled is None:
        return
    try:
        result = cancelled()
    except Exception:
        raise ValueError("Cancellation callback failed.") from None
    if type(result) is not bool:
        raise ValueError("Cancellation callback must return a boolean.")
    if result:
        raise PlaybackCancelled("Playback was cancelled.")


def _count_lines(raw, cancelled):
    count = 0
    for count, _ in enumerate(_LINE_END.finditer(raw), 1):
        if count > _MAX_LINES:
            raise ValueError("Playback row limit exceeded.")
        if count % 64 == 0:
            _poll(cancelled)
    if not raw.endswith((b"\r", b"\n")):
        count += 1
    if count > _MAX_LINES:
        raise ValueError("Playback row limit exceeded.")
    return count


def observations(review, total_lines, cancelled=None):
    """Describe a verified review independent of any playback preferences."""
    blocker = review.blocker
    if blocker is None:
        if review.last_line != total_lines:
            raise ValueError("Playback rows disagree with review coverage.")
        unknown = None
    else:
        if not review.last_line < blocker.line <= total_lines:
            raise ValueError("Playback blocker falls outside review coverage.")
        unknown = (blocker.line, total_lines)

    last_motion = None
    issues = []
    for index, event in enumerate(review.events):
        if index % 64 == 0:
            _poll(cancelled)
        if event.kind not in _MOTION:
            continue
        last_motion = index
        if event.start_mm is None and event.end_mm is not None:
            issues.append(Issue("unknown_start", event.line, index))
        if event.arc is not None:
            arc = event.arc.describe(event.start_mm, event.end_mm)
            if abs(arc.r0 - arc.r1) > 1e-8:
                issues.append(Issue("radius_mismatch", event.line, index))
    if blocker is not None:
        issues.append(Issue(blocker.code, blocker.line, None))

    event_count = len(review.events)
    coverage = Coverage(
        sha256=review.sha256,
        revision=review.revision,
        profile=review.profile,
        total_lines=total_lines,
        last_line=review.last_line,
        event_count=event_count,
        last_event=event_count - 1 if event_count else None,
        last_motion=last_motion,
        blocker_line=blocker.line if blocker is not None else None,
        blocker_code=blocker.code if blocker is not None else None,
        unknown=unknown,
    )
    return coverage, tuple(issues)


def _selectors(values, allowed):
    if (type(values) is not tuple or len(values) > len(allowed)
            or any(type(value) is not str or value not in allowed for value in values)
            or len(set(values)) != len(values)):
        raise ValueError("Playback selectors are invalid.")
    return values


def _breakpoints(lines, total_lines):
    if (type(lines) is not tuple or len(lines) > total_lines
            or any(type(line) is not int or not 1 <= line <= total_lines for line in lines)):
        raise ValueError("Playback breakpoints are invalid.")
    selected = set(lines)
    if len(selected) != len(lines):
        raise ValueError("Playback breakpoints must be distinct.")
    return selected


def _check_index(index, lower, upper):
    if type(index) is not int or not lower <= index <= upper:
        raise ValueError("Playback index is out of range.")


def _event_stop(index, event, reasons=()):
    return Stop(index, event.line, event.occurrence, event.leg, event.kind, reasons)


def _at(events, policy, index):
    match = bisect_left(policy.positions, index)
    if match < len(policy.positions) and policy.positions[match] == index:
        return policy.stops[match]
    return _event_stop(index, events[index])


class Playback:
    """Evidence and pause policies bound to one immutable evaluated result."""

    def __init__(self, review, raw, *, revision, cancelled=None):
        _poll(cancelled)
        if type(review) is not mill_blocks.Review:
            raise ValueError("Playback needs an evaluated review.")
        review = mill_blocks.require_current(
            review, raw, revision=revision, profile=review.profile,
            initial=review.initial, limits=review.limits,
        )
        _poll(cancelled)
        total_lines = _count_lines(raw, cancelled)
        self._coverage, self._issues = observations(review, total_lines, cancelled)
        self._review = review
        self._blocker = (
            Stop(None, review.blocker.line, None, None, "blocker", ("blocker",))
            if review.blocker is not None else None
        )
        self.configure(cancelled=cancelled)

    def _require_open(self):
        review = self._review
        if review is None:
            raise PlaybackExpired("Playback has expired.")
        return review

    @property
    def coverage(self):
        self._require_open()
        return self._coverage

    @property
    def issues(self):
        self._require_open()
        return self._issues

    @property
    def stops(self):
        self._require_open()
        return self._policy.stops

    @property
    def unavailable(self):
        self._require_open()
        return self._policy.unavailable

    def configure(self, *, kinds=(), changes=(), warnings=_WARNINGS, breakpoints=(),
                  cancelled=None):
        """Replace the pause policy only after the complete rebuild succeeds."""
        review = self._require_open()
        _poll(cancelled)
        kinds = _selectors(kinds, _KINDS)
        changes = _selectors(changes, _CHANGES)
        warnings = _selectors(warnings, _WARNINGS)
        unavailable = _breakpoints(breakpoints, self._coverage.total_lines)
        warning_reasons = {
            issue.index: f"warning.{issue.code}"
            for issue in self._issues if issue.index is not None and issue.code in warnings
        }
        stops = []
        positions = []
        previous = review.initial
        for row in review.rows:
            if row.line % 64 == 0:
                _poll(cancelled)
            changed = tuple(f"change.{field}" for field in changes
                            if getattr(previous, field) != getattr(row.state, field))
            previous = row.state
            breakpoint = row.line in unavailable
            for index in range(row.first_event, row.first_event + row.event_count):
                if index % 64 == 0:
                    _poll(cancelled)
                event = review.events[index]
                reasons = []
                if event.kind in kinds:
                    reasons.append(f"kind.{event.kind}")
                if index == row.first_event:
                    reasons.extend(changed)
                if index in warning_reasons:
                    reasons.append(warning_reasons[index])
                if breakpoint and event.leg == 1:
                    reasons.append("breakpoint")
                    unavailable.discard(row.line)
                if reasons:
                    positions.append(index)
                    stops.append(_event_stop(index, event, tuple(sorted(reasons))))
        if self._blocker is not None:
            positions.append(len(review.events))
            stops.append(self._blocker)
        policy = _Policy(tuple(stops), tuple(positions), tuple(sorted(unavailable)))
        _poll(cancelled)
        self._require_open()
        self._policy = policy

    def at(self, index):
        events = self._require_open().events
        _check_index(index, 0, len(events) - 1)
        return _at(events, self._policy, index)

    def opening(self):
        events = self._require_open().events
        if self._blocker is not None:
            return self._blocker
        return _at(events, self._policy, 0) if events else None

    def jump(self, index, direction=1):
        events = self._require_open().events
        _check_index(index, -1, len(events))
        if type(direction) is not int or direction not in (-1, 1):
            raise ValueError("Playback direction must be 1 or -1.")
        policy = self._policy
        if direction == 1:
            match = bisect_right(policy.positions, index)
        else:
            match = bisect_left(policy.positions, index) - 1
        return policy.stops[match] if 0 <= match < len(policy.stops) else None

    def advance(self, index, count=1):
        events = self._require_open().events
        _check_index(index, -1, len(events) - 1)
        if type(count) is not int or not 1 <= count <= _MAX_ADVANCE:
            raise ValueError("Playback event budget is out of range.")

        target = index + count
        policy = self._policy
        match = bisect_right(policy.positions, index)
        if match < len(policy.positions) and policy.positions[match] <= target:
            return policy.stops[match]
        reached = min(target, len(events) - 1)
        return _event_stop(reached, events[reached]) if reached > index else None

    def close(self):
        self._review = None

"""Distances and programmed-feed equivalents from one assessed path."""

from dataclasses import dataclass
from math import atanh, dist, hypot, isfinite, tau
from sys import float_info
from typing import Callable

from . import mill_blocks
from .mill_curves import Arc, ORDER


@dataclass(frozen=True, slots=True)
class EventMetrics:
    index: int
    line: int
    occurrence: int
    leg: int
    kind: str
    basis: str
    distance_mm: float | None
    feed_mm_min: float | None
    feed_seconds: float | None


@dataclass(frozen=True, slots=True)
class Report:
    review: mill_blocks.Review
    coverage: str
    end_line: int | None
    feed_count: int
    feed_distance_count: int
    feed_seconds_count: int
    feed_distance_mm: float | None
    feed_seconds: float | None
    xy_arc_count: int
    interpolated_xy_arc_count: int
    outside_scope_arc_count: int
    rapid_count: int
    rapid_chord_count: int
    rapid_chord_mm: float | None

    def selected(self, index: int, line: int) -> EventMetrics | None:
        """Read the exact event on this line, including a stationary event."""
        if (type(index) is not int or not -1 <= index < len(self.review.events)
                or type(line) is not int or line < 1):
            raise ValueError("Choose an event index and positive source line.")
        if index == -1:
            return None
        event = self.review.events[index]
        if event.line != line:
            return None
        row = self.review.rows[line - 1]
        return EventMetrics(index, line, event.occurrence, event.leg, event.kind,
                            *_readings(event, row))


class _Subtotal:
    """Compensated streaming sum of finite nonnegative readings."""

    __slots__ = ("count", "_sum", "_correction")

    def __init__(self):
        self.count = 0
        self._sum = 0.0
        self._correction = 0.0

    def add(self, value: float | None):
        if value is None:
            return
        self.count += 1
        if isfinite(self._sum):
            adjusted = value - self._correction
            total = self._sum + adjusted
            if isfinite(total):
                self._correction = (total - self._sum) - adjusted
            self._sum = total

    def value(self) -> float | None:
        if self.count and isfinite(self._sum):
            return self._sum
        return None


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
        raise ValueError("Path metrics were cancelled.")


def _finite(value) -> bool:
    return type(value) in (int, float) and -float_info.max <= value <= float_info.max


def _point(value) -> bool:
    return type(value) is tuple and len(value) == 3 and all(map(_finite, value))


def _arc_reading(event, row) -> tuple[str, float | None]:
    arc = event.arc
    state = row.state
    if (type(arc) is not Arc or event.start_mm is None or type(state.units) is not str
            or type(arc.plane) is not str or arc.plane not in ORDER
            or type(state.plane) is not str or arc.plane != state.plane
            or type(arc.turns) is not int or not 1 <= abs(arc.turns) <= 16
            or type(arc.center_uv) is not tuple or len(arc.center_uv) != 2
            or not all(map(_finite, arc.center_uv))
            or type(state.motion) is not str or state.motion not in ("G2", "G3")
            or (arc.turns > 0) != (state.motion == "G3")):
        raise ValueError(f"The arc and source state disagree at L{row.line}.")
    curve = mill_blocks.describe_arc(arc, event.start_mm, event.end_mm, state.units)
    sweep = abs(curve.sweep)
    if (not isfinite(sweep) or sweep <= 0 or not isfinite(curve.r0)
            or not isfinite(curve.r1) or min(curve.r0, curve.r1) <= 0):
        raise ValueError(f"The arc geometry is invalid at L{row.line}.")
    if curve.plane != "G17" or abs(arc.turns) != 1 or sweep >= tau or curve.z0 != curve.z1:
        return "outside-arc-scope", None

    if curve.r0 == curve.r1:
        basis = "xy-arc"
        length = sweep * curve.r0
    else:
        basis = "interpolated-xy-arc"
        radial_speed = abs(curve.r1 - curve.r0)
        low, high = sorted((sweep * curve.r0, sweep * curve.r1))
        high_speed = hypot(radial_speed, high)
        speeds = hypot(radial_speed, low) + high_speed
        z = (high - low) / speeds
        ratio = atanh(z) / z if z else 1.0
        # Integral of hypot(dr, sweep * r(t)), using a divided difference.
        length = (0.5 * (high_speed + low * ((high + low) / speeds))
                  + radial_speed * (radial_speed / speeds) * ratio)
    if not isfinite(length) or length <= 0:
        raise ValueError(f"The arc distance is invalid at L{row.line}.")
    return basis, length


def _readings(event, row) -> tuple[str, float | None, float | None, float | None]:
    kind = event.kind
    rate = event.feed_mm_min
    if kind in ("state", "end"):
        if any(value is not None for value in (event.start_mm, event.end_mm, rate, event.arc)):
            raise ValueError(f"A non-motion event has motion data at L{row.line}.")
        return "non-motion", None, None, None
    if (not _point(event.end_mm) or (event.start_mm is not None and not _point(event.start_mm))
            or (kind != "arc" and event.arc is not None)):
        raise ValueError(f"The motion geometry is invalid at L{row.line}.")
    if kind in ("feed", "arc"):
        if not _finite(rate) or rate <= 0:
            raise ValueError(f"The programmed feed rate is invalid at L{row.line}.")
        rate = float(rate)
    elif rate is not None:
        raise ValueError(f"A rapid has a programmed feed rate at L{row.line}.")

    if kind == "arc":
        basis, distance = _arc_reading(event, row)
    elif event.start_mm is None:
        return "unknown-start", None, rate, None
    else:
        basis = "rapid-chord" if kind == "rapid" else "straight-feed"
        distance = dist(event.start_mm, event.end_mm)
        if not isfinite(distance):
            raise ValueError(f"The motion distance is not finite at L{row.line}.")
    if distance is None or rate is None:
        return basis, distance, rate, None
    numerator = 60.0 * distance
    seconds = numerator / rate if isfinite(numerator) else 60.0 * (distance / rate)
    return basis, distance, rate, seconds if isfinite(seconds) else None


def _check_review(review):
    if (type(review) is not mill_blocks.Review or type(review.rows) is not tuple
            or type(review.events) is not tuple or type(review.limits) is not mill_blocks.Limits
            or type(review.last_line) is not int or review.last_line != len(review.rows)
            or type(review.state) is not mill_blocks.State or type(review.state.ended) is not bool):
        raise ValueError("Path metrics need a valid assessed review.")
    limits = review.limits
    if (type(limits.max_lines) is not int or type(limits.max_events) is not int
            or min(limits.max_lines, limits.max_events) < 1
            or len(review.rows) > min(limits.max_lines, 50_000)
            or len(review.events) > min(limits.max_events, 100_000)):
        raise ValueError("The assessed path exceeds its row or event limits.")
    blocker = review.blocker
    if blocker is not None:
        if (type(blocker) is not mill_blocks.Blocker or type(blocker.line) is not int
                or blocker.line != review.last_line + 1 or type(blocker.code) is not str
                or not blocker.code or type(blocker.reason) is not str or not blocker.reason.strip()):
            raise ValueError("The review blocker is invalid.")
        if blocker.code == "cancelled":
            raise ValueError("The interpreted review was cancelled.")


def measure(review: mill_blocks.Review, *,
            cancelled: Callable[[], bool] | None = None) -> Report:
    """Measure the assessed events in one pass, retaining the exact input review."""
    return _measure(review, cancelled, None)


def measure_events(
    review: mill_blocks.Review, *, cancelled: Callable[[], bool] | None = None,
) -> tuple[Report, tuple[EventMetrics, ...]]:
    """Measure once and retain a reading for each event in assessed order."""
    events: list[EventMetrics] = []
    report = _measure(review, cancelled, events)
    return report, tuple(events)


def _measure(review: mill_blocks.Review, cancelled: Callable[[], bool] | None,
             readings: list[EventMetrics] | None) -> Report:
    if cancelled is not None and not callable(cancelled):
        raise ValueError("Cancellation callback must be callable.")
    _check_review(review)
    _poll(cancelled)
    feed_distance, feed_seconds, rapid_chord = _Subtotal(), _Subtotal(), _Subtotal()
    feed_count = xy_arcs = interpolated_arcs = outside_arcs = rapid_count = 0
    end_line = None
    next_event = processed = 0
    for line, row in enumerate(review.rows, 1):
        processed += 1
        if processed % 256 == 0:
            _poll(cancelled)
        if (type(row) is not mill_blocks.Row or type(row.state) is not mill_blocks.State
                or type(row.line) is not int or row.line != line
                or type(row.first_event) is not int or row.first_event != next_event
                or type(row.event_count) is not int
                or not 0 <= row.event_count <= len(review.events) - next_event):
            raise ValueError(f"Invalid assessed row or event range at L{line}.")
        visit = leg = 0
        for index in range(next_event, next_event + row.event_count):
            processed += 1
            if processed % 256 == 0:
                _poll(cancelled)
            event = review.events[index]
            if (end_line is not None or type(event) is not mill_blocks.Event
                    or type(event.line) is not int or event.line != line
                    or type(event.occurrence) is not int or type(event.leg) is not int
                    or type(event.kind) is not str
                    or event.kind not in ("rapid", "feed", "arc", "state", "end")):
                raise ValueError(f"Invalid assessed event {index + 1} at L{line}.")
            if event.occurrence == visit + 1 and event.leg == 1:
                visit, leg = event.occurrence, 1
            elif visit and event.occurrence == visit and event.leg == leg + 1:
                leg += 1
            else:
                raise ValueError(f"Invalid visit or leg for event {index + 1} at L{line}.")

            basis, distance, rate, seconds = _readings(event, row)
            if readings is not None:
                readings.append(EventMetrics(index, line, event.occurrence, event.leg,
                                             event.kind, basis, distance, rate, seconds))
            if event.kind in ("feed", "arc"):
                feed_count += 1
                feed_distance.add(distance)
                feed_seconds.add(seconds)
                xy_arcs += basis in ("xy-arc", "interpolated-xy-arc")
                interpolated_arcs += basis == "interpolated-xy-arc"
                outside_arcs += basis == "outside-arc-scope"
            elif event.kind == "rapid":
                rapid_count += 1
                rapid_chord.add(distance)
            elif event.kind == "end":
                if row.event_count != 1:
                    raise ValueError(f"The end marker must own its row at L{line}.")
                end_line = line
        if row.state.ended is not (end_line is not None):
            raise ValueError(f"The end marker and source state disagree at L{line}.")
        next_event += row.event_count

    if next_event != len(review.events) or review.state.ended is not (end_line is not None):
        raise ValueError("The assessed rows do not account for the review events and end state.")
    coverage = "stopped" if review.blocker is not None else "ended" if end_line else "unended"
    _poll(cancelled)
    return Report(review, coverage, end_line, feed_count, feed_distance.count, feed_seconds.count,
                  feed_distance.value(), feed_seconds.value(), xy_arcs, interpolated_arcs,
                  outside_arcs, rapid_count, rapid_chord.count, rapid_chord.value())

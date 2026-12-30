"""Immutable event deadlines for virtual review at modeled programmed feed."""

from bisect import bisect_right
from dataclasses import dataclass
from typing import Callable

from . import mill_blocks, mill_metrics


_NS_PER_SECOND = 1_000_000_000


@dataclass(frozen=True, slots=True)
class FeedClock:
    """Cumulative feed-only time for one exact assessed review."""

    report: mill_metrics.Report
    boundaries_ns: tuple[int, ...]
    _events: tuple[mill_metrics.EventMetrics, ...]

    @property
    def review(self) -> mill_blocks.Review:
        return self.report.review

    @property
    def available(self) -> bool:
        """Whether any measured feed contributes positive duration."""
        return bool(self.boundaries_ns) and self.boundaries_ns[-1] > 0

    def _check_index(self, index: int) -> None:
        if type(index) is not int or not -1 <= index < len(self.boundaries_ns):
            raise ValueError("Feed clock event index is out of range.")

    def selected(self, index: int, line: int) -> mill_metrics.EventMetrics | None:
        """Return a reading only when the exact event belongs to this row."""
        self._check_index(index)
        if type(line) is not int or line < 1:
            raise ValueError("Choose a positive source line.")
        if index == -1:
            return None
        event = self._events[index]
        return event if event.line == line else None

    def boundary_ns(self, index: int) -> int:
        """Return the post-event boundary, or zero before the first event."""
        self._check_index(index)
        return 0 if index == -1 else self.boundaries_ns[index]

    def due_index(self, index: int, elapsed_ns: int) -> int:
        """Return the last event due from the anchor, including equal boundaries."""
        boundary = self.boundary_ns(index)
        if type(elapsed_ns) is not int or elapsed_ns < 0:
            raise ValueError("Feed clock elapsed time must be a nonnegative integer.")
        return bisect_right(self.boundaries_ns, boundary + elapsed_ns, lo=index + 1) - 1


def _duration_ns(seconds: float) -> int:
    # Scale the exact finite reading without floating-point overflow or loss of ns.
    numerator, denominator = seconds.as_integer_ratio()
    rounded, remainder = divmod(numerator * _NS_PER_SECOND, denominator)
    twice_remainder = 2 * remainder
    if twice_remainder > denominator or (twice_remainder == denominator and rounded % 2):
        rounded += 1
    return max(1, rounded)


def build(review: mill_blocks.Review, *,
          cancelled: Callable[[], bool] | None = None) -> FeedClock:
    """Build deadlines from validated metrics without a wall-clock dependency."""
    report, events = mill_metrics.measure_events(review, cancelled=cancelled)
    boundaries = []
    total = 0
    for count, event in enumerate(events, 1):
        if count % 256 == 0:
            mill_metrics._poll(cancelled)
        if event.feed_seconds is not None and event.feed_seconds > 0:
            total += _duration_ns(event.feed_seconds)
        boundaries.append(total)
    mill_metrics._poll(cancelled)
    return FeedClock(report, tuple(boundaries), events)

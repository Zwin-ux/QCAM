"""A review drawing derived from one run. No changes to positions, rates or scope."""
from dataclasses import dataclass
from math import dist
from .mill_curves import polyline

MAX_DRAW = 180_000


@dataclass(frozen=True, slots=True)
class Segment:
    index: int
    kind: str
    points: tuple


@dataclass(frozen=True, slots=True)
class Plot:
    segments: tuple[Segment, ...]
    bounds: tuple | None
    endpoint_count: int
    varying: int
    tolerance_mm: float

    @property
    def center(self):
        if not self.bounds:
            return None
        lo, hi = self.bounds
        return tuple((a + b) * .5 for a, b in zip(lo, hi))

    @property
    def diagonal(self):
        return dist(*self.bounds) if self.bounds else 0.


def sketch(events, *, tolerance_mm=.02, cancelled=None):
    """Each segment belongs to exactly one event. A missing start creates only a point."""
    budget, varying, segments = MAX_DRAW, 0, []
    low = [float("inf")] * 3
    high = [-float("inf")] * 3
    for index, event in enumerate(events):
        if cancelled is not None and cancelled():
            raise ValueError("Drawing cancelled.")
        if event.end_mm is None:
            continue
        arc = getattr(event, "arc", None)
        if event.kind == "arc" and arc is None:
            raise ValueError("An arc has no center.")
        points = polyline(event.start_mm, event.end_mm, arc, tolerance_mm=tolerance_mm,
                          available=min(8192, budget))
        if arc:
            curve = arc.describe(event.start_mm, event.end_mm)
            varying += abs(curve.r1 - curve.r0) > 1e-9
        budget -= max(1, len(points) - 1)
        for point in points:
            for i, value in enumerate(point):
                low[i] = min(low[i], value)
                high[i] = max(high[i], value)
        segments.append(Segment(index, event.kind, points))
    bounds = (tuple(low), tuple(high)) if segments else None
    return Plot(tuple(segments), bounds, len(segments), varying, tolerance_mm)

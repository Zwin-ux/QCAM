"""Measure vertical material spans at a common signed U station."""

from math import fsum
from typing import Iterator, Literal, NamedTuple, Optional, Union


Number = Union[int, float]
Span = tuple[float, float]
Spans = tuple[Span, ...]
Status = Literal["unavailable", "edge", "clear", "material"]


class Sample(NamedTuple):
    status: Status
    spans: Spans


def sample(section: Optional[dict], u: Number, guard: Optional[Number]) -> Sample:
    """Read a station in a verified section. Withhold readings near any U edge."""
    if type(u) not in (int, float) or not -1500 <= u <= 1500:
        raise ValueError("Enter a finite signed U station from −1500 to 1500 mm.")
    if guard is not None and (type(guard) not in (int, float) or not 2e-6 <= guard <= 1e-3):
        raise ValueError("The station guard must be between 0.000002 and 0.001 mm.")
    if section is None or guard is None:
        return Sample("unavailable", ())

    if section.get("guard_mm", guard) != guard:
        return Sample("unavailable", ())
    if any(a <= u <= b for a, b in section.get("walls_mm", ())):
        return Sample("edge", ())
    if any(edge - guard <= u <= edge + guard for edge in section.get("contacts_mm", ())):
        return Sample("edge", ())
    spans: list[Span] = []
    for z0, z1, edges in section["bands"]:
        # Compare to the inclusive coordinates of the rounded guard limits.
        # Subtracting a nearby station from an edge can round the distance up.
        if any(edge - guard <= u <= edge + guard for edge in edges):
            return Sample("edge", ())
        if any(lo < u < hi for lo, hi in zip(edges[::2], edges[1::2])):
            if spans and spans[-1][1] == z0:
                spans[-1] = (spans[-1][0], z1)
            else:
                spans.append((z0, z1))
    return Sample("material", tuple(spans)) if spans else Sample("clear", ())


def _gaps(material: Spans, excluded: Spans) -> Iterator[float]:
    """Yield lengths of material outside the excluded spans along Z."""
    index = 0
    for cursor, stop in material:
        while index < len(excluded) and excluded[index][1] <= cursor:
            index += 1
        while index < len(excluded) and excluded[index][0] < stop:
            lower, upper = excluded[index]
            if lower > cursor:
                yield lower - cursor
            cursor = max(cursor, upper)
            if cursor >= stop:
                break
            index += 1
        if cursor < stop:
            yield stop - cursor


def changes(before: Sample, after: Sample) -> Optional[tuple[float, float]]:
    """Return removed and added lengths for two resolved readings at the same station."""
    if before.status in ("unavailable", "edge") or after.status in ("unavailable", "edge"):
        return None
    return fsum(_gaps(before.spans, after.spans)), fsum(_gaps(after.spans, before.spans))

"""Format a linked vertical measurement through verified STEP seat sections."""

import math
import re

from studio import seat_probe, seat_readings as readings


_LIMIT = 1500
_TEXT = re.compile(r"[+-]?(?:[0-9]{1,4}(?:\.[0-9]{0,6})?|\.[0-9]{1,6})")
_SIDES = ("before", "after")


def parse(text):
    """Signed U in mm. Never clamp an invalid station onto the part."""
    if type(text) is not str or len(text) > 40:
        return None
    value = text.strip()
    if not _TEXT.fullmatch(value):
        return None
    u = float(value)
    return u if abs(u) <= _LIMIT else None


def coordinate(value):
    """Use the exact number visible in the edit for both calculations and lines."""
    return f"{round(value, 6) or 0:.6f}".rstrip("0").rstrip(".")


def step(text, ticks):
    value = parse(text)
    if value is None:
        return None
    updated = (round(value * 1_000_000) + ticks * 100_000) / 1_000_000
    return coordinate(updated) if abs(updated) <= _LIMIT else None


def measurements(pair, cuts, u):
    results = {}
    for side in _SIDES:
        entry = getattr(pair, side)
        if entry is not None:
            results[side] = seat_probe.sample(cuts[side], u, entry["guard_mm"])
    return results


def length(value):
    if 0 < value < 1e-6:
        return "< 0.000001 mm"
    return f"{value:.7g} mm"


def short(sample):
    if sample.status == "edge":
        return "Near edge"
    if sample.status == "unavailable":
        return "Unavailable"
    if not sample.spans:
        return "No solid on line"
    return f"{len(sample.spans)} span{'s' if len(sample.spans) != 1 else ''} · Readings"


def inline(sample):
    if sample.status != "material" or len(sample.spans) > 2:
        return short(sample)
    parts = []
    for low, high in sample.spans:
        a, b = readings.number(low), readings.number(high)
        if a == b:
            return short(sample)
        parts.append(f"{a} to {b}")
    return "Z " + ",  ".join(parts) + " mm"


def delta(results):
    if len(results) != 2:
        return None
    return seat_probe.changes(results["before"], results["after"])


def notes(pair, u, results):
    """List every interval, including separated slabs, in model coordinates."""
    x, y = (c + unit * u for c, unit in zip(pair.center, pair.direction))
    lines = [
        f"Material along Z    U {coordinate(u)} mm    ·    XY ({readings.coords((x, y))}) mm",
        "This reads one vertical line of the section. A gap between spans contains no section material.",
    ]
    for side in _SIDES:
        sample = results.get(side)
        if sample is None:
            continue
        title = readings.TITLES[side]
        guard = getattr(pair, side)["guard_mm"]
        if sample.status == "edge":
            lines.append(
                f"{title}    Near a section edge or possible wall contact (guard {readings.number(guard)} mm). Choose another U."
            )
        elif sample.status == "unavailable":
            lines.append(f"{title}    Section or edge guard unavailable.")
        elif sample.status == "clear":
            lines.append(f"{title}    No section material on this line.")
        else:
            amount = math.fsum(high - low for low, high in sample.spans)
            lines.append(f"{title}    Total {length(amount)}    ·    Edge guard {readings.number(guard)} mm")
            for low, high in sample.spans:
                lines.append(f"    Z {low:.15g} to {high:.15g} mm    ·    {length(high - low)}")
    lengths = delta(results)
    if lengths is not None:
        lines.append(f"On this line    Removed {length(lengths[0])}    ·    Added {length(lengths[1])}")
    return "\n".join(lines)

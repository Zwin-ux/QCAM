"""Derive bounded seat evidence from the two original, verified worker builds."""

from collections import Counter
from typing import NamedTuple

import design_seat
import design_section

SIDES = ("before", "after")


class Row(NamedTuple):
    center: list
    direction: list
    before: dict = None
    after: dict = None


def _require(ok):
    if not ok:
        raise ValueError("Seat evidence does not match this comparison.")


def _center(seat):
    return tuple(seat["nominal"]["center_xy_mm"])


def _requested(plans):
    return {side: design_seat.candidates(plans[side])[: design_seat.MAX_POCKETS] for side in SIDES}


def rows(plans, readings):
    """Share a plane only at a unique common center. No feature identity is inferred."""
    counts = {
        side: Counter(
            (plan["features"][i]["x"], plan["features"][i]["y"]) for i in design_seat.candidates(plan)
        )
        for side, plan in plans.items()
    }
    prior = {_center(a): a for a in readings["before"] if counts["before"][_center(a)] == 1}
    matched = set()
    results = []

    def entry(a, b):
        evidence = b if b is not None else a
        point = evidence if evidence["witness"] else (a or evidence)
        results.append(Row(list(_center(evidence)), design_section.radial(point), a, b))

    for b in readings["after"]:
        key = _center(b)
        a = prior.get(key) if counts["after"][key] == 1 else None
        if a is not None:
            matched.add(key)
        entry(a, b)
    for a in readings["before"]:
        if _center(a) not in matched:
            entry(a, None)
    return tuple(results)


def planes(row):
    """Order by the visible 3D witness, then the other witness and the model axes.

    Reversing U gives the same physical plane. Keep the first sign so the
    primary point lies on the positive side, then skip duplicate geometry.
    """
    candidates = []
    for side in ("after", "before"):
        item = getattr(row, side)
        if item and item["witness"]:
            candidates.append(("B sample" if side == "after" else "A sample", design_section.radial(item)))
    candidates.extend((("X axis", [1.0, 0.0]), ("Y axis", [0.0, 1.0])))
    options = []
    for name, (x, y) in candidates:
        if any(abs(x * v - y * u) <= 1e-14 for _, (u, v) in options):
            continue
        if abs(y) <= 1e-14:
            name = "X axis" if x > 0 else "−X axis"
        elif abs(x) <= 1e-14:
            name = "Y axis" if y > 0 else "−Y axis"
        options.append((name, [x, y]))
    return tuple(options)


def _cut(row, models, direction):
    cuts = {}
    for side in SIDES:
        entry = getattr(row, side)
        if entry is not None:
            cut = design_section.cut(
                models[side], row.center, direction, guard=entry["guard_mm"] or design_seat.MIN_GUARD_MM
            )
            # A local inconsistency hides only one section. A contradiction
            # in a delivered worker reply still fails verification.
            cuts[side] = cut if design_section.agrees(cut, entry) else None
    return cuts


def build(plans, models):
    """Worker only. Keep each solid and its own receipt paired throughout."""
    report = {}
    for side, indexes in _requested(plans).items():
        report[side] = (
            list(design_seat.assess_verified(plans[side], models[side], indexes)) if indexes else []
        )
    sections = [[_cut(row, models, direction) for _, direction in planes(row)] for row in rows(plans, report)]
    return dict(readings=report, sections=sections)


def verify(report, plans, receipts):
    """No geometry imports here. Reject a reordered or detached worker reply."""
    _require(type(report) is dict and set(report) == {"readings", "sections"})
    readings, sections = report["readings"], report["sections"]
    _require(type(readings) is dict and set(readings) == set(SIDES))
    checked = {}
    for side, indexes in _requested(plans).items():
        entries = readings[side]
        _require(type(entries) is list and len(entries) == len(indexes))
        checked[side] = [
            design_seat.validate_report(value, plans[side], receipts[side], index)
            for value, index in zip(entries, indexes)
        ]
    pairs = rows(plans, checked)
    _require(type(sections) is list and len(sections) == len(pairs))
    for pair, group in zip(pairs, sections):
        wanted = {side for side in SIDES if getattr(pair, side) is not None}
        options = planes(pair)
        _require(type(group) is list and len(group) == len(options))
        for cuts, (_, direction) in zip(group, options):
            _require(type(cuts) is dict and set(cuts) == wanted)
            for side, cut in cuts.items():
                if cut is not None:
                    design_section.validate(cut, receipts[side], pair.center, direction)
                    expected = getattr(pair, side)["guard_mm"] or design_seat.MIN_GUARD_MM
                    _require(cut["guard_mm"] == expected)
                    _require(design_section.agrees(cut, getattr(pair, side)))
    return dict(readings=checked, sections=sections)

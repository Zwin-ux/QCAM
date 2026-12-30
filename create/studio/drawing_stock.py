"""Nominal filled-outline playback from drawing dimensions alone."""

import math

import schema
from . import revisions


_MODE = "drawing"
_SCOPE = "Drawing preview of nominal stock. The steps follow the drawing opening order."
_PLAN = "Use a drawing stock plan."
_PROGRESS = "Use progress from zero through the number of drawn openings."
_MAX_VOLUME = 500.0**3


class DrawingPlan(dict):
    """A serializable drawing plan, distinct from a cutter coverage result."""

    __slots__ = ()


def _balanced(total, terms):
    return math.isclose(total, math.fsum(terms), rel_tol=1e-12, abs_tol=1e-8)


def _slot_volume(length, width, depth):
    return ((length - width) * width + math.pi * (width / 2) ** 2) * depth


def plan(spec):
    """Return one step per drawn through opening, in drawing order."""
    part = schema.validate(spec)
    kind = part["kind"]
    if kind not in ("plate", "flange"):
        raise ValueError("Drawing stock preview supports flanges and flat plates.")
    openings = revisions.openings(part)
    has_slot = kind == "plate" and bool(part["slot_width"])
    if not openings and not has_slot:
        raise ValueError("Drawing stock preview needs at least one drawn opening.")

    steps = []
    if has_slot:
        depth = part["thickness"]
        slot_length, slot_width = part["slot_length"], part["slot_width"]
        steps.append(
            {
                "feature": 1,
                "opening_id": "center_slot",
                "label": "Center slot",
                "bit": 0,
                "center_mm": [0.0, 0.0, depth],
                "length_mm": slot_length,
                "width_mm": slot_width,
                "depth_mm": depth,
                "volume_mm3": _slot_volume(slot_length, slot_width, depth),
            }
        )

    first_bit = 0 if part.get("bore_diameter") else 1
    first_feature = len(steps) + 1
    for offset, opening in enumerate(openings):
        diameter, depth = opening["diameter"], opening["depth"]
        steps.append(
            {
                "feature": first_feature + offset,
                "opening_id": opening["id"],
                "label": opening["label"],
                "bit": first_bit + offset,
                "center_mm": opening["center"],
                "diameter_mm": diameter,
                "depth_mm": depth,
                "volume_mm3": math.pi * (diameter / 2) ** 2 * depth,
            }
        )

    filled = dict(part, hole_diameter=0.0)
    if kind == "flange":
        filled.update(bore_diameter=0.0, bolt_circle=0.0, bolt_count=0)
    else:
        filled.update(inset_x=0.0, inset_y=0.0, slot_length=0.0, slot_width=0.0)
    blank = schema.expected(filled)["volume_mm3"]
    finished = schema.expected(part)["volume_mm3"]
    drawn = math.fsum(step["volume_mm3"] for step in steps)
    if not _balanced(blank, (finished, drawn)):
        raise ValueError("The nominal drawing volumes do not agree.")

    return DrawingPlan(
        mode=_MODE,
        kind=kind,
        blank_mm3=blank,
        finished_mm3=finished,
        drawn_mm3=drawn,
        steps=steps,
        omitted=[],
        omitted_mm3=0.0,
        scope=_SCOPE,
    )


def _between(value, low, high):
    return type(value) in (int, float) and low <= value <= high


def _valid_shape(step):
    has_diameter = "diameter_mm" in step
    has_slot = "width_mm" in step or "length_mm" in step
    if has_diameter and not has_slot:
        return _between(step["diameter_mm"], 1, 500)
    if has_slot and not has_diameter:
        width, length = step.get("width_mm"), step.get("length_mm")
        return (
            _between(width, 1, 500)
            and _between(length, 1, 500)
            and length + schema.EPS >= width + 0.5
            and step.get("bit") == 0
        )
    return False


def _frame_data(plan):
    if type(plan) is not DrawingPlan or plan.get("mode") != _MODE:
        raise ValueError(_PLAN)
    steps = plan.get("steps")
    blank, finished, drawn = (plan.get(key) for key in ("blank_mm3", "finished_mm3", "drawn_mm3"))
    if (
        type(steps) is not list
        or not 1 <= len(steps) <= 17
        or not all(_between(value, 1e-12, _MAX_VOLUME) for value in (blank, finished, drawn))
        or not _balanced(blank, (finished, drawn))
    ):
        raise ValueError(_PLAN)
    volumes, seen = [], set()
    for step in steps:
        if (
            type(step) is not dict
            or type(step.get("bit")) is not int
            or not 0 <= step["bit"] <= 16
            or step["bit"] in seen
            or not _valid_shape(step)
            or not _between(step.get("depth_mm"), 1, 500)
            or not _between(step.get("volume_mm3"), 1e-12, _MAX_VOLUME)
        ):
            raise ValueError(_PLAN)
        seen.add(step["bit"])
        volumes.append(step["volume_mm3"])
    if not _balanced(drawn, volumes):
        raise ValueError(_PLAN)
    return steps, volumes


def frame(plan, progress):
    """Return the standard stock animation frame for one drawing plan."""
    steps, volumes = _frame_data(plan)
    if not _between(progress, 0, len(steps)):
        raise ValueError(_PROGRESS)
    progress = float(progress) or 0.0
    completed = int(progress)
    fraction = progress - completed
    mask = sum(1 << step["bit"] for step in steps[:completed])

    active_bit, depth, partial = None, 0.0, 0.0
    later = volumes[completed:]
    if fraction:
        active = steps[completed]
        active_bit = active["bit"]
        depth = fraction * active["depth_mm"]
        partial = fraction * later[0]
        later[0] *= 1.0 - fraction
    removed = math.fsum((*volumes[:completed], partial))
    excess = math.fsum(later)
    remaining = math.fsum((plan["finished_mm3"], excess)) if progress else plan["blank_mm3"]
    return {
        "progress": progress,
        "completed": completed,
        "mask": mask,
        "active_bit": active_bit,
        "fraction": fraction,
        "active_depth_mm": depth,
        "remaining_stock_mm3": remaining,
        "removed_mm3": removed,
        "excess_mm3": excess,
    }

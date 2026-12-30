"""Compare nominal revisions of the supported single-part families."""

from fractions import Fraction
import math

import schema
from viewer import LABELS, number


_SIGNS = ((-1, "neg", "−"), (1, "pos", "+"))
_CARDINAL = ((1.0, 0.0), (0.0, 1.0), (-1.0, 0.0), (0.0, -1.0))


def _opening(id_, label, center, diameter, depth, *, upright=False):
    return {
        "id": id_,
        "label": label,
        "center": list(center),
        "axis": [0.0, -1.0, 0.0] if upright else [0.0, 0.0, 1.0],
        "diameter": diameter,
        "depth": depth,
    }


def _flange_openings(spec):
    depth = spec["thickness"]
    result = []
    if spec["bore_diameter"]:
        result.append(_opening("center_bore", "Center bore", (0.0, 0.0, depth), spec["bore_diameter"], depth))
    radius = spec["bolt_circle"] / 2
    count = spec["bolt_count"]
    for index in range(count):
        turn = Fraction(index, count)
        quarter_turns = turn * 4
        if quarter_turns.denominator == 1:
            x, y = _CARDINAL[quarter_turns.numerator]
        else:
            angle = math.tau * float(turn)
            x, y = math.cos(angle), math.sin(angle)
        fraction = f"{turn.numerator}_{turn.denominator}"
        result.append(
            _opening(
                f"bolt_{fraction}",
                f"Bolt hole {index + 1}",
                (radius * x, radius * y, depth),
                spec["hole_diameter"],
                depth,
            )
        )
    return result


def _plate_openings(spec):
    x = spec["length"] / 2 - spec["inset_x"]
    y = spec["width"] / 2 - spec["inset_y"]
    diameter, depth = spec["hole_diameter"], spec["thickness"]
    return [
        _opening(
            f"mount_{x_id}_x_{y_id}_y",
            f"Mounting hole {x_label}X {y_label}Y",
            (x_sign * x, y_sign * y, depth),
            diameter,
            depth,
        )
        for x_sign, x_id, x_label in _SIGNS
        for y_sign, y_id, y_label in _SIGNS
    ]


def _angle_openings(spec):
    x = spec["length"] / 2 - spec["inset_x"]
    diameter, depth = spec["hole_diameter"], spec["thickness"]
    y = (spec["width"] + depth) / 2
    z = (spec["height"] + depth) / 2
    return [
        _opening(f"base_{id_}_x", f"Base hole {label}X", (sign * x, y, depth), diameter, depth)
        for sign, id_, label in _SIGNS
    ] + [
        _opening(
            f"upright_{id_}_x", f"Upright hole {label}X", (sign * x, 0.0, z), diameter, depth, upright=True
        )
        for sign, id_, label in _SIGNS
    ]


def openings(spec):
    """List round through holes in a schema-valid millimetre spec.

    Center is on the entry face and axis is its outward normal. IDs are
    tied to model signs or to a reduced fraction of a turn from +X.
    """
    if spec["kind"] == "flange":
        return _flange_openings(spec)
    if not spec["hole_diameter"]:
        return []
    return {"plate": _plate_openings, "angle": _angle_openings}[spec["kind"]](spec)


def opening_size(opening):
    """Format the size of a drawing or tool-coverage stock opening."""
    if "diameter_mm" in opening:
        return f"Ø{number(opening['diameter_mm'])} mm"
    return f"{number(opening['length_mm'])} × {number(opening['width_mm'])} mm slot"


def stock_opening_text(step, *, drawn):
    """Use the nominal location in both review orders. The cutter row is separate."""
    size = opening_size(step)
    detail = size if drawn else f"{size}    ·    Cutter row {step['row']}"
    return step["label"], detail


def _flange_metrics(spec):
    outer, bore, pitch, count, diameter = (
        spec[key] for key in ("diameter", "bore_diameter", "bolt_circle", "bolt_count", "hole_diameter")
    )
    spacing = pitch * math.sin(math.pi / count) if count else None
    return {
        "bore_rim_gap": ("Bore-to-rim radius difference", (outer - bore) / 2 if bore else None),
        "bore_web": ("Web from bore to bolt hole", (pitch - bore - diameter) / 2 if count and bore else None),
        "rim_web": ("Web from bolt hole to rim", (outer - pitch - diameter) / 2 if count else None),
        "bolt_spacing": ("Adjacent bolt center spacing", spacing),
        "adjacent_web": ("Web between adjacent bolt holes", spacing - diameter if count else None),
    }


def _plate_metrics(spec):
    length, width, diameter, x, y, slot_length, slot_width = (
        spec[key]
        for key in ("length", "width", "hole_diameter", "inset_x", "inset_y", "slot_length", "slot_width")
    )
    spacing_x, spacing_y = length - 2 * x, width - 2 * y
    hole_web = min(spacing_x, spacing_y) - diameter if diameter else None
    slot_hole_gap = None
    if diameter and slot_width:
        cap_x = (slot_length - slot_width) / 2
        slot_hole_gap = math.hypot(max(0.0, spacing_x / 2 - cap_x), spacing_y / 2)
        slot_hole_gap -= (slot_width + diameter) / 2
    return {
        "hole_spacing_x": ("Mounting hole center spacing in X", spacing_x if diameter else None),
        "hole_spacing_y": ("Mounting hole center spacing in Y", spacing_y if diameter else None),
        "adjacent_web": ("Minimum web between mounting holes", hole_web),
        "hole_end_gap": ("Mounting hole clearance to X end", x - diameter / 2 if diameter else None),
        "hole_side_gap": ("Mounting hole clearance to Y side", y - diameter / 2 if diameter else None),
        "slot_end_gap": ("Slot clearance to X end", (length - slot_length) / 2 if slot_width else None),
        "slot_side_gap": ("Slot clearance to Y side", (width - slot_width) / 2 if slot_width else None),
        "slot_hole_gap": ("Minimum slot clearance to mounting hole", slot_hole_gap),
    }


def _angle_metrics(spec):
    diameter = spec["hole_diameter"]
    flat_width = spec["width"] - spec["thickness"]
    flat_height = spec["height"] - spec["thickness"]
    spacing = spec["length"] - 2 * spec["inset_x"]
    return {
        "base_flat": ("Base flat width", flat_width),
        "upright_flat": ("Upright flat height", flat_height),
        "hole_spacing_x": ("Hole center spacing on each leg", spacing if diameter else None),
        "adjacent_web": ("Web between holes on each leg", spacing - diameter if diameter else None),
        "hole_end_gap": ("Hole clearance to X end", spec["inset_x"] - diameter / 2 if diameter else None),
        "base_hole_web": (
            "Base hole clearance to front edge and inside corner",
            (flat_width - diameter) / 2 if diameter else None,
        ),
        "upright_hole_web": (
            "Upright hole clearance to top edge and inside corner",
            (flat_height - diameter) / 2 if diameter else None,
        ),
    }


def _change(key, label, before, after, unit="mm"):
    return {"key": key, "label": label, "before": before, "after": after, "unit": unit}


def _checks(before, after, kind):
    measure = {"plate": _plate_metrics, "flange": _flange_metrics, "angle": _angle_metrics}[kind]
    previous, current = measure(before), measure(after)
    result = []
    for key, (label, old) in previous.items():
        _, new = current[key]
        if old == new:
            continue
        # Ignore arithmetic noise from rearranged but equivalent dimensions.
        if old is not None and new is not None and math.isclose(old, new, rel_tol=0, abs_tol=1e-12):
            continue
        result.append(_change(key, label, old, new))
    return result


def _geometry(opening):
    # Numbered bolt labels can shift when the pattern is edited.
    return opening["center"], opening["axis"], opening["diameter"], opening["depth"]


def compare(before, after):
    """Report nominal differences between schema-valid millimetre specs.

    A missing measurement endpoint is None. Family replacements remove the
    previous openings and add the new ones without pairing dimensions or holes.
    Volume delta is always after minus before in cubic millimetres.
    """
    kind = before["kind"]
    same_kind = kind == after["kind"]
    previous = {item["id"]: item for item in openings(before)}
    current = {item["id"]: item for item in openings(after)}
    result = {
        "same_kind": same_kind,
        "fields": [],
        "checks": [],
        "volume_delta_mm3": schema.expected(after)["volume_mm3"] - schema.expected(before)["volume_mm3"],
        "added": [],
        "removed": [],
        "changed": [],
        "unchanged": [],
    }
    if not same_kind:
        result["added"], result["removed"] = list(current), list(previous)
        return result

    required, optional = schema.FAMILIES[kind]
    result["fields"] = [
        _change(key, LABELS[key], before[key], after[key], "" if key == "bolt_count" else "mm")
        for key in required + optional
        if before[key] != after[key]
    ]
    result["checks"] = _checks(before, after, kind)
    result["removed"] = [id_ for id_ in previous if id_ not in current]
    for id_, item in current.items():
        if id_ not in previous:
            result["added"].append(id_)
        elif _geometry(previous[id_]) != _geometry(item):
            result["changed"].append(id_)
        else:
            result["unchanged"].append(id_)
    return result

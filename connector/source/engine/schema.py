"""The single dimensional contract used by desktop, private tools and Python chats."""

import json
import math

FAMILIES = {
    "plate": (
        ("length", "width", "thickness"),
        ("corner_radius", "hole_diameter", "inset_x", "inset_y", "slot_length", "slot_width"),
    ),
    "flange": (("diameter", "thickness"), ("bore_diameter", "bolt_circle", "bolt_count", "hole_diameter")),
    "angle": (("length", "width", "height", "thickness"), ("hole_diameter", "inset_x")),
}
FIELDS = {
    "length": "Overall size along X.",
    "width": "Overall size along Y, including the upright of an angle.",
    "height": "Overall height of an angle, including its base.",
    "thickness": "Plate or disk thickness, or the common wall thickness of an angle.",
    "corner_radius": "Outside plan radius on all four plate corners. Zero means sharp corners.",
    "diameter": "Outer diameter of a circular flange.",
    "bore_diameter": "Diameter of the optional central through bore in a flange.",
    "bolt_circle": "Pitch circle diameter, measured between bolt centers on a diameter.",
    "bolt_count": "Integer bolt count, 3 through 16, or zero for no pattern. First bolt at +X.",
    "hole_diameter": "Diameter of the through mounting holes, or zero to omit the full pattern.",
    "inset_x": "Hole center distance from each X end on a plate or angle.",
    "inset_y": "Plate hole center distance from each Y edge.",
    "slot_length": "Total end-to-end length of the centered horizontal capsule slot on a plate.",
    "slot_width": "Full width of the centered plate slot.",
}
EPS = 1e-9


class Invalid(ValueError):
    """An actionable, fixed diagnostic, with no reflected paths or user content."""


def require(condition, message):
    if not condition:
        raise Invalid(message)


def _unique(pairs):
    output = {}
    for key, value in pairs:
        require(key not in output, "Supply every field once.")
        output[key] = value
    return output


def parse(text):
    require(isinstance(text, (str, bytes)) and 0 < len(text) <= 8192, "Use one parameter object up to 8 KiB.")
    try:
        if isinstance(text, bytes):
            text = text.decode("utf-8")
        return validate(json.loads(text, object_pairs_hook=_unique))
    except Invalid:
        raise
    except (RecursionError, ValueError, OverflowError):
        raise Invalid("Supply one valid JSON object with numeric dimensions.") from None


def _pattern(d, x, y, length, width, radius):
    if d == 0:
        require(not x and not y, "Omit the insets when there are no mounting holes.")
    else:
        require(d >= 1 and x > 0 and y > 0, "Supply a hole diameter of at least 1 mm and both insets.")
        require(
            min(x, y) + EPS >= radius + d / 2 + 0.5,
            "Inset each hole center by at least the corner radius plus half the diameter plus 0.5 mm.",
        )
        require(
            min(length - 2 * x, width - 2 * y) + EPS >= d + 0.5,
            "Reduce the insets or hole diameter to leave 0.5 mm between neighboring holes.",
        )


def _plate(s):
    length, w, r = s["length"], s["width"], s["corner_radius"]
    d, x, y = s["hole_diameter"], s["inset_x"], s["inset_y"]
    a, b = s["slot_length"], s["slot_width"]
    require(r == 0 or r >= 0.5, "Use a corner radius of at least 0.5 mm or zero.")
    require(min(length, w) + EPS >= 2 * r + 1, "Leave at least 1 mm of straight edge between corner radii.")
    _pattern(d, x, y, length, w, r)
    if a or b:
        require(
            b >= 1 and a + EPS >= b + 0.5,
            "Supply both slot sizes. Width must reach 1 mm. Length must exceed width by at least 0.5 mm.",
        )
        # Distance from the two centers of the slot to the eroded rounded outline.
        end = (a - b) / 2
        slack = b / 2 + 0.5
        require(
            length / 2 + EPS >= end + slack and w / 2 + EPS >= slack,
            "Leave 0.5 mm outside both slot ends and both sides.",
        )
        if d:
            clearance = math.hypot(max(0, length / 2 - x - end), w / 2 - y) - (b + d) / 2
            require(
                clearance + EPS >= 0.5,
                "Move the mounting holes or shorten the slot to leave 0.5 mm between them.",
            )


def _flange(s):
    diameter, bore, bolt = s["diameter"], s["bore_diameter"], s["bolt_circle"]
    count, d = s["bolt_count"], s["hole_diameter"]
    require(
        diameter >= 1 and (not bore or bore >= 1),
        "Use diameters of at least 1 mm. Omit the bore for a solid disk.",
    )
    require(diameter + EPS >= bore + 1, "Leave at least 0.5 mm around the center bore.")
    if count or bolt or d:
        require(
            3 <= count <= 16 and d >= 1 and bolt > 0,
            "Supply 3 to 16 holes, a pitch circle diameter and a hole diameter of at least 1 mm.",
        )
        require(
            diameter + EPS >= bolt + d + 1 and (not bore or bolt + EPS >= bore + d + 1),
            "Leave 0.5 mm between each bolt hole and both the center bore and outside wall.",
        )
        require(
            bolt * math.sin(math.pi / count) + EPS >= d + 0.5,
            "Increase the bolt circle or reduce the hole count to separate neighboring holes by 0.5 mm.",
        )


def _angle(s):
    length, t = s["length"], s["thickness"]
    flats = min(s["width"], s["height"]) - t
    d, x = s["hole_diameter"], s["inset_x"]
    require(
        length >= 1 and flats + EPS >= 1,
        "Use at least 1 mm of length and leave 1 mm on each leg beyond the shared corner.",
    )
    if d or x:
        require(
            d >= 1 and x + EPS >= d / 2 + 0.5,
            "Use a hole diameter of at least 1 mm and inset each center by half the diameter plus 0.5 mm.",
        )
        require(
            flats + EPS >= d + 1 and length - 2 * x + EPS >= d + 0.5,
            "The holes need 0.5 mm of material at each edge, the inside corner and between neighbors.",
        )


def validate(data):
    require(type(data) is dict, "Supply a single JSON object.")
    name, units = data.get("kind"), data.get("units", "mm")
    require(isinstance(name, str) and name in FAMILIES, "Choose plate, flange or angle.")
    require(units in ("mm", "in"), "Use one unit for every dimension, mm or in.")
    required, optional = FAMILIES[name]
    require(
        not (set(data) - set(required + optional) - {"kind", "units"}),
        "Remove fields outside the selected family. Paths and custom code are unavailable.",
    )
    require(all(key in data for key in required), "Required dimensions are " + ", ".join(required) + ".")
    scale = 1 if units == "mm" else 25.4
    model = {"kind": name}
    for key in required + optional:
        value = data.get(key, 0)
        if key == "bolt_count":
            require(type(value) is int, "Use a whole number for bolt_count.")
            model[key] = value
            continue
        require(
            type(value) in (int, float) and 0 <= value <= 500 and math.isfinite(value),
            "Use finite, non-negative numeric dimensions no larger than 500 mm.",
        )
        mm = round(float(value) * scale, 9)
        require(mm <= 500 and (value == 0 or mm > 0), "Keep each dimension within 500 mm.")
        model[key] = mm if mm else 0.0
    require(model["thickness"] >= 1, "The thickness must be at least 1 mm.")
    {"plate": _plate, "flange": _flange, "angle": _angle}[name](model)
    return model


def expected(s):
    """Analytic bounds and volume. Independent of tessellation and the STEP builder."""
    name, t, d = s["kind"], s["thickness"], s["hole_diameter"]
    if name == "flange":
        r = s["diameter"] / 2
        bounds = [-r, -r, 0.0, r, r, t]
        area = math.pi * (r * r - (s["bore_diameter"] ** 2 + s["bolt_count"] * d * d) / 4)
    else:
        length, w = s["length"], s["width"]
        if name == "plate":
            bounds = [-length / 2, -w / 2, 0.0, length / 2, w / 2, t]
            width = s["slot_width"]
            area = (
                length * w
                - (4 - math.pi) * s["corner_radius"] ** 2
                - math.pi * d * d
                - (s["slot_length"] - width) * width
                - math.pi * width**2 / 4
            )
        else:
            h = s["height"]
            bounds = [-length / 2, 0.0, 0.0, length / 2, w, h]
            area = length * (w + h - t) - math.pi * d * d
    return {"volume_mm3": area * t, "bounds_mm": bounds}


def input_schema():
    properties = {
        "kind": {"type": "string", "enum": list(FAMILIES)},
        "units": {"type": "string", "enum": ["mm", "in"], "default": "mm"},
    }
    for key, info in FIELDS.items():
        count = key == "bolt_count"
        properties[key] = {
            "type": "integer" if count else "number",
            "minimum": 0,
            "maximum": 16 if count else 500,
            "description": info,
        }
    return dict(
        type="object", required=["kind", "thickness"], properties=properties, additionalProperties=False
    )

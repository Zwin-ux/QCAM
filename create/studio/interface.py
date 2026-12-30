"""Check nominal mounting layouts in a fixed, common center XY frame."""

from fractions import Fraction
import math

import schema
from studio import revisions


_PIN_ERROR = "Supply one finite positive nominal pin diameter in millimetres."


def _number(value):
    return Fraction(str(value))


def _flat(data):
    spec = schema.validate(data)
    schema.require(
        spec["kind"] in ("plate", "flange"), "Compare two flat plates or flanges in their center XY frame."
    )
    scale = Fraction(127, 5) if data.get("units") == "in" else 1
    for key, value in spec.items():
        if key in data and key not in ("kind", "bolt_count"):
            schema.require(
                _number(data[key]) * scale == _number(value),
                "Use dimensions that convert exactly to the model's nine decimal places in mm.",
            )
    return spec


def _pin_size(diameter):
    if diameter is None:
        return None
    schema.require(type(diameter) in (int, float), _PIN_ERROR)
    try:
        value = float(diameter)
    except OverflowError:
        raise schema.Invalid(_PIN_ERROR) from None
    schema.require(math.isfinite(value) and value > 0, _PIN_ERROR)
    return value


def _mounting_record(hole, xy):
    return {
        "id": hole["id"],
        "label": hole["label"],
        "xy_mm": [float(value) for value in xy],
        "diameter_mm": hole["diameter"],
    }


def _mounting(spec):
    holes = revisions.openings(spec)
    if spec["kind"] == "flange":
        pitch = _number(spec["bolt_circle"])
        return {
            ("flange", pitch, hole["id"]): _mounting_record(hole, hole["center"][:2])
            for hole in holes
            if hole["id"] != "center_bore"
        }

    half_x = _number(spec["length"]) / 2 - _number(spec["inset_x"])
    half_y = _number(spec["width"]) / 2 - _number(spec["inset_y"])
    points = {}
    for hole in holes:
        x, y, _ = hole["center"]
        xy = (-half_x if x < 0 else half_x, -half_y if y < 0 else half_y)
        points[("plate", *xy)] = _mounting_record(hole, xy)
    return points


def _center_bore(left, right):
    a = left.get("bore_diameter", 0) or None
    b = right.get("bore_diameter", 0) or None
    if a is None:
        state = "absent" if b is None else "right_only"
    elif b is None:
        state = "left_only"
    else:
        state = "same" if a == b else "different"
    return {"left_diameter_mm": a, "right_diameter_mm": b, "status": state}


def _pin_check(diameter, left, right):
    if diameter is None:
        return None
    a = _number(left) - _number(diameter)
    b = _number(right) - _number(diameter)
    limiting = min(a, b)
    state = "interference" if limiting < 0 else "clearance" if limiting > 0 else "line_to_line"
    return {
        "left_diametral_mm": float(a),
        "right_diametral_mm": float(b),
        "limiting_diametral_mm": float(limiting),
        "status": state,
    }


def compare(left, right, *, pin_diameter_mm=None):
    """Return nominal common-frame mounting, bore and optional pin details.

    Admission follows schema.validate. An input that would lose decimal precision
    in normalization is refused. Use the same center, X/Y axes and generated
    flange phase (+X, counterclockwise). Z, thickness and slots are outside
    this planar check. The return is plain JSON data, ordered by the left model
    for shared/left-only rows and by the right model for right-only rows.

    Plate keys are exact decimal center coordinates. Flange keys use pitch and
    reduced angular phase. At a rational fraction of a turn, rational circle
    coordinates relative to its radius coexist only on the cardinal axes.
    Valid plate mounting centers are off both axes and finite decimals, so
    exact mixed-family matches are absent. The reported XY values are for
    display. Pin values are signed nominal hole-minus-pin diametral clearances
    for shared centers. Actual fit requires separate tolerance and part checks.
    """
    left_spec, right_spec = _flat(left), _flat(right)
    pin = _pin_size(pin_diameter_mm)
    left_mounts, right_mounts = _mounting(left_spec), _mounting(right_spec)
    shared = []
    for key, a in left_mounts.items():
        if key in right_mounts:
            b = right_mounts[key]
            left_diameter, right_diameter = a["diameter_mm"], b["diameter_mm"]
            shared.append(
                {
                    "xy_mm": a["xy_mm"],
                    "left": a,
                    "right": b,
                    "diameter_changed": left_diameter != right_diameter,
                    "pin": _pin_check(pin, left_diameter, right_diameter),
                }
            )
    return {
        "frame": "center_xy",
        "units": "mm",
        "pin_diameter_mm": pin,
        "shared": shared,
        "left_only": [a for key, a in left_mounts.items() if key not in right_mounts],
        "right_only": [b for key, b in right_mounts.items() if key not in left_mounts],
        "center_bore": _center_bore(left_spec, right_spec),
    }

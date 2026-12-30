"""Compare nominal round mounting holes on the two generated angle faces."""

from fractions import Fraction

import schema
from studio import revisions


_FACES = (
    ("base", "Base XY", "Y", "Y=0", (0.0, 0.0, 1.0)),
    ("upright", "Upright XZ", "Z", "Z=0", (0.0, -1.0, 0.0)),
)
_STATES = ("moved", "added", "removed", "changed", "unchanged")


def _number(value):
    return Fraction(str(value))


def _angle(data):
    spec = schema.validate(data)
    schema.require(spec["kind"] == "angle", "Compare two L-bracket revisions.")
    scale = Fraction(127, 5) if data.get("units") == "in" else 1
    for key in spec.keys() - {"kind"}:
        schema.require(
            _number(data.get(key, 0)) * scale == _number(spec[key]),
            "Use dimensions that convert exactly to the model's nine decimal places in mm.",
        )
    return spec


def _openings(spec):
    x = _number(spec["length"]) / 2 - _number(spec["inset_x"])
    t = _number(spec["thickness"])
    extents = {"base": _number(spec["width"]), "upright": _number(spec["height"])}
    faces = {face: {} for face in extents}
    for opening in revisions.openings(spec):
        face = "base" if opening["axis"][2] else "upright"
        u = -x if opening["center"][0] < 0 else x
        v = (extents[face] + t) / 2
        xyz = (u, v, t) if face == "base" else (u, Fraction(0), v)
        faces[face][opening["id"]] = (
            (u, v),
            {
                "label": opening["label"],
                "center_mm": [float(u), float(v)],
                "entry_mm": list(map(float, xyz)),
                "diameter_mm": opening["diameter"],
                "depth_mm": opening["depth"],
            },
        )
    return faces


def _row(key, old, new, face):
    if old is None or new is None:
        a, b = (old[1] if old else None), (new[1] if new else None)
        state = "added" if old is None else "removed"
        delta = None
        diameter_changed = depth_changed = False
        outline_changed = True
    else:
        old_xy, a = old
        new_xy, b = new
        delta = [float(v - u) for u, v in zip(old_xy, new_xy)]
        moved = old_xy != new_xy
        diameter_changed = a["diameter_mm"] != b["diameter_mm"]
        depth_changed = a["depth_mm"] != b["depth_mm"]
        state = "moved" if moved else "changed" if diameter_changed or depth_changed else "unchanged"
        outline_changed = moved or diameter_changed or (face == "base" and depth_changed)
    return {
        "id": key,
        "label": (b or a)["label"],
        "before": a,
        "after": b,
        "state": state,
        "shift_mm": delta,
        "diameter_changed": diameter_changed,
        "depth_changed": depth_changed,
        "outline_changed": outline_changed,
    }


def compare(before, after):
    """Return two independent nominal mounting views of an L-bracket revision.

    Align X at the centered length, base Y at the rear outside Y=0 plane,
    and upright Z at the bottom outside Z=0 plane. Keep the generated
    corresponding signs on each face. Shared counts describe exact equal
    2D centers, including any diameter or depth edits at those positions.
    Moving a center keeps the signed feature in the detail list but does
    not count it as shared. A depth-only edit moves the base entry plane
    while the outside upright entry plane stays at Y=0.

    Both inputs must satisfy the angle schema without lossy unit conversion.
    This comparison uses nominal dimensions. Fit needs independent checks.
    """
    prior = _openings(_angle(before))
    current = _openings(_angle(after))
    faces = {}
    for face, label, axis, datum, normal in _FACES:
        a, b = prior[face], current[face]
        rows = [_row(key, a.get(key), b.get(key), face) for key in dict.fromkeys((*a, *b))]
        counts = {name: sum(row["state"] == name for row in rows) for name in _STATES}
        counts["shared"] = counts["changed"] + counts["unchanged"]
        faces[face] = {
            "label": label,
            "axis": axis,
            "datum": datum,
            "normal": list(normal),
            "counts": counts,
            "rows": rows,
        }
    return {"units": "mm", "faces": faces}

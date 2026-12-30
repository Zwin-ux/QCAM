"""Validate and expand one bounded, explicit millimetre sketch/feature plan."""

import json
import math
from sys import float_info


FORMAT = "qcam.design/1"
BOUND_MM = 500.0
MIN_MM = 0.1
MAX_FEATURES = 32
MAX_INSTANCES = 96
MAX_PATTERN = 32
MAX_VERTICES = 64
MAX_TEXT = 256 * 1024
_EPS = 1e-9
_SPAN = 2 * BOUND_MM
_DIAGONAL = math.hypot(_SPAN, _SPAN)
_SHAPES = {
    "rectangle": ("x", "y", "width", "height", "radius", "angle"),
    "circle": ("x", "y", "diameter"),
    "slot": ("x", "y", "length", "width", "angle"),
    "polygon": ("points",),
}
_OPS = ("pad", "pocket", "through")
_FRAME = "Keep each placed profile and operation within ±500 mm."
_CARDINAL = {0.0: (1.0, 0.0), 90.0: (0.0, 1.0), 180.0: (-1.0, 0.0), 270.0: (0.0, -1.0)}


class Invalid(ValueError):
    """A local validation diagnostic without reflected input text."""


def _require(condition, message):
    if not condition:
        raise Invalid(message)


def _number(value, low, high, message):
    _require(type(value) in (int, float) and low <= value <= high, message)
    return float(value) or 0.0


def _coordinate(value):
    return _number(value, -BOUND_MM, BOUND_MM, _FRAME)


def _dimension(value, maximum):
    return _number(value, MIN_MM, maximum, "Use dimensions of at least 0.1 mm within the design bounds.")


def _angle(value):
    _number(value, -float_info.max, float_info.max, "Use a finite angle in degrees.")
    phase = value % 360
    # A negative subnormal angle can round to 360 during reduction.
    return float(phase) if 0 < phase < 360 else 0.0


def _rotation(angle):
    if angle in _CARDINAL:
        return _CARDINAL[angle]
    radians = math.radians(angle)
    return math.cos(radians), math.sin(radians)


def _exact_keys(value, keys):
    return type(value) is dict and all(type(key) is str for key in value) and value.keys() == keys


def _straight(value):
    return value == 0 or value + _EPS >= MIN_MM


def _cross(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _side(a, b, c):
    cross = _cross(a, b, c)
    if abs(cross) <= _EPS * math.dist(a, b):
        return 0
    return 1 if cross > 0 else -1


def _between(a, b, p):
    return all(min(x, y) - _EPS <= q <= max(x, y) + _EPS for x, y, q in zip(a, b, p))


def _touch(a, b, c, d):
    # Check proper crossings and endpoints touching a non-adjacent edge.
    a_side, b_side = _side(c, d, a), _side(c, d, b)
    c_side, d_side = _side(a, b, c), _side(a, b, d)
    return (
        a_side * b_side < 0
        and c_side * d_side < 0
        or a_side == 0
        and _between(c, d, a)
        or b_side == 0
        and _between(c, d, b)
        or c_side == 0
        and _between(a, b, c)
        or d_side == 0
        and _between(a, b, d)
    )


def _polygon(value):
    _require(type(value) is list and 3 <= len(value) <= MAX_VERTICES, "Use 3 to 64 polygon vertices.")
    _require(
        all(type(point) is list and len(point) == 2 for point in value), "Use XY pairs for polygon vertices."
    )
    vertices = [(_coordinate(point[0]), _coordinate(point[1])) for point in value]
    _require(
        len(set(vertices)) == len(vertices), "Use distinct polygon vertices without repeating the first."
    )
    edges = tuple(zip(vertices, vertices[1:] + vertices[:1]))
    for a, b in edges:
        _require(math.dist(a, b) + _EPS >= MIN_MM, "Use polygon edges at least 0.1 mm long.")
    for i, vertex in enumerate(vertices):
        a, c = vertices[i - 1], vertices[(i + 1) % len(vertices)]
        _require(_side(a, vertex, c) != 0, "Omit collinear vertices from the polygon.")
    for i, (a, b) in enumerate(edges):
        stop = len(edges) - 1 if i == 0 else len(edges)
        for j in range(i + 2, stop):
            c, d = edges[j]
            _require(
                not _touch(a, b, c, d),
                "Polygon edges must form one simple outline without crossing or touching.",
            )
    area = math.fsum(_cross(vertices[0], a, b) for a, b in edges)
    _require(area != 0, "Use a polygon with a positive enclosed area.")
    if area < 0:
        vertices = [vertices[0], *reversed(vertices[1:])]
    return [list(point) for point in vertices]


def _pattern(value):
    _require(type(value) is dict and type(value.get("kind")) is str, "Choose a radial or grid pattern.")
    kind = value["kind"]
    if kind == "radial":
        _require(_exact_keys(value, {"kind", "count"}), "A radial pattern needs only its kind and count.")
        count = value["count"]
        _require(type(count) is int and 1 <= count <= MAX_PATTERN, "Use 1 to 32 radial instances.")
        return {"kind": "radial", "count": count}
    _require(
        kind == "grid" and _exact_keys(value, {"kind", "columns", "rows", "dx", "dy"}),
        "A grid pattern needs its kind, columns, rows, dx and dy.",
    )
    columns, rows = value["columns"], value["rows"]
    _require(
        type(columns) is int
        and type(rows) is int
        and 1 <= columns <= MAX_PATTERN
        and 1 <= rows <= MAX_PATTERN
        and columns * rows <= MAX_PATTERN,
        "Use 1 to 32 grid instances.",
    )
    dx = _number(value["dx"], -_SPAN, _SPAN, "Use grid spacing within ±1000 mm.")
    dy = _number(value["dy"], -_SPAN, _SPAN, "Use grid spacing within ±1000 mm.")
    _require(
        (columns == 1 or abs(dx) >= MIN_MM) and (rows == 1 or abs(dy) >= MIN_MM),
        "Use at least 0.1 mm of spacing along each repeated grid axis.",
    )
    return {"kind": "grid", "columns": columns, "rows": rows, "dx": dx, "dy": dy}


def _feature(value):
    _require(
        type(value) is dict and all(type(key) is str for key in value), "Use one object for each feature."
    )
    op, shape = value.get("op"), value.get("shape")
    _require(type(op) is str and op in _OPS, "Choose pad, pocket or through for the feature operation.")
    _require(type(shape) is str and shape in _SHAPES, "Choose rectangle, circle, slot or polygon.")
    keys = {"op", "shape", *_SHAPES[shape]}
    if op != "through":
        keys.update(("z", "depth"))
    _require(
        value.keys() - {"pattern"} == keys,
        "Supply exactly the fields for this shape and operation. Use no depth or z for through cuts.",
    )
    clean = {"op": op, "shape": shape}
    if shape == "polygon":
        clean["points"] = _polygon(value["points"])
    else:
        clean["x"], clean["y"] = _coordinate(value["x"]), _coordinate(value["y"])
        if shape == "circle":
            clean["diameter"] = _dimension(value["diameter"], _SPAN)
        elif shape == "rectangle":
            width, height = (_dimension(value[key], _DIAGONAL) for key in ("width", "height"))
            radius = _number(
                value["radius"],
                0,
                min(width, height) / 2,
                "Use a rectangle radius from zero to half its smaller dimension.",
            )
            _require(radius == 0 or radius >= MIN_MM, "Use zero radius or a radius of at least 0.1 mm.")
            _require(
                _straight(width - 2 * radius) and _straight(height - 2 * radius),
                "Use a full rounding or leave each straight rectangle side at least 0.1 mm.",
            )
            clean.update(width=width, height=height, radius=radius, angle=_angle(value["angle"]))
        else:
            length, width = (_dimension(value[key], _DIAGONAL) for key in ("length", "width"))
            _require(
                length >= width and _straight(length - width),
                "Use equal slot sizes for a circle or make the overall length at least 0.1 mm greater than the width.",
            )
            clean.update(length=length, width=width, angle=_angle(value["angle"]))
    if op != "through":
        z, depth = _coordinate(value["z"]), _dimension(value["depth"], _SPAN)
        end = z + depth if op == "pad" else z - depth
        _require(abs(end) <= BOUND_MM + _EPS, _FRAME)
        clean.update(z=z, depth=depth)
    if "pattern" in value:
        clean["pattern"] = _pattern(value["pattern"])
    return clean


def _placed(profile, phase, dx, dy):
    placed = dict(profile)
    c, s = _rotation(phase)

    def move(x, y):
        return (c * x - s * y + dx) or 0.0, (s * x + c * y + dy) or 0.0

    if profile["shape"] == "polygon":
        placed["points"] = [list(move(x, y)) for x, y in profile["points"]]
    else:
        placed["x"], placed["y"] = move(profile["x"], profile["y"])
        if "angle" in profile:
            placed["angle"] = _angle(profile["angle"] + phase)
    return placed


def _bounds(profile):
    shape = profile["shape"]
    if shape == "polygon":
        _require(all(abs(value) <= BOUND_MM + _EPS for point in profile["points"] for value in point), _FRAME)
        xs, ys = zip(*profile["points"])
        return min(xs), min(ys), max(xs), max(ys)
    if shape == "circle":
        hx = hy = profile["diameter"] / 2
    else:
        c, s = map(abs, _rotation(profile["angle"]))
        if shape == "rectangle":
            radius = profile["radius"]
            a, b = profile["width"] / 2 - radius, profile["height"] / 2 - radius
            hx, hy = c * a + s * b + radius, s * a + c * b + radius
        else:
            radius = profile["width"] / 2
            half_span = (profile["length"] - profile["width"]) / 2
            hx, hy = c * half_span + radius, s * half_span + radius
    x, y = profile["x"], profile["y"]
    _require(abs(x) + hx <= BOUND_MM + _EPS and abs(y) + hy <= BOUND_MM + _EPS, _FRAME)
    return x - hx, y - hy, x + hx, y + hy


def _expanded(feature):
    profile = {key: value for key, value in feature.items() if key != "pattern"}
    pattern = feature.get("pattern")
    if pattern is None:
        copies = (profile,)
    elif pattern["kind"] == "radial":
        count = pattern["count"]
        copies = tuple(_placed(profile, i * 360.0 / count, 0.0, 0.0) for i in range(count))
    else:
        copies = tuple(
            _placed(profile, 0.0, col * pattern["dx"], row * pattern["dy"])
            for row in range(pattern["rows"])
            for col in range(pattern["columns"])
        )
    for item in copies:
        _bounds(item)
    return copies


def instances(feature) -> tuple[dict, ...]:
    """Return independent profiles in pattern order, with no pattern fields."""
    return _expanded(_feature(feature))


def instance_boxes(feature):
    """Return nominal XY envelopes in instance order, including rotations and rounded corners."""
    return tuple(_bounds(profile) for profile in instances(feature))


def validate(plan) -> dict:
    """Return a fresh normalized millimetre plan; raise Invalid on refusal."""
    _require(
        _exact_keys(plan, {"format", "units", "features"}),
        "Use a design object with format, units and features.",
    )
    _require(type(plan["format"]) is str and plan["format"] == FORMAT, "Use design format qcam.design/1.")
    _require(
        type(plan["units"]) is str and plan["units"] == "mm", "Use millimetres for every design dimension."
    )
    source = plan["features"]
    _require(type(source) is list and 1 <= len(source) <= MAX_FEATURES, "Use 1 to 32 features.")
    features = []
    count = 0
    for index, raw in enumerate(source, 1):
        try:
            feature = _feature(raw)
            _require(
                index > 1 or feature["op"] == "pad" and feature["z"] == 0, "Start with a pad at z = 0 mm."
            )
            count += len(_expanded(feature))
            _require(count <= MAX_INSTANCES, "Use at most 96 profiles including pattern instances.")
        except Invalid as exc:
            raise Invalid(f"Feature {index}. {exc}") from None
        features.append(feature)
    return {"format": FORMAT, "units": "mm", "features": features}


def _unique(pairs):
    obj = {}
    for key, value in pairs:
        _require(key not in obj, "Supply each design field once.")
        obj[key] = value
    return obj


def _parse_int(text):
    _require(len(text.lstrip("-")) <= 309, "Use finite JSON numbers within the design bounds.")
    return int(text)


def _constant(_):
    raise Invalid("Use finite JSON numbers within the design bounds.")


def loads(text: str) -> dict:
    """Parse bounded JSON text and return a validated design plan."""
    _require(type(text) is str and 0 < len(text) <= MAX_TEXT, "Use a UTF-8 design document up to 256 KiB.")
    try:
        plan = json.loads(text, object_pairs_hook=_unique, parse_int=_parse_int, parse_constant=_constant)
    except Invalid:
        raise
    except (ValueError, RecursionError, OverflowError):
        raise Invalid("Use one valid JSON design document.") from None
    return validate(plan)


def dumps(plan) -> bytes:
    """Serialize a validated plan as deterministic, readable UTF-8 JSON."""
    text = json.dumps(validate(plan), ensure_ascii=True, indent=2, allow_nan=False) + "\n"
    _require(len(text) <= MAX_TEXT, "Use a UTF-8 design document up to 256 KiB.")
    return text.encode("utf-8")

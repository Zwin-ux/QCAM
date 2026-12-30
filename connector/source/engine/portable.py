"""Tessellate normalized QCAM Create parts using the Python standard library."""

import math
from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator
from struct import Struct
from typing import Any


Point2 = tuple[float, float]
Point3 = tuple[float, float, float]
FaceTriangle = tuple[Point2, Point2, Point2]
Triangle = tuple[Point3, Point3, Point3]
Edge = tuple[Point2, Point2]
Ring = list[Point2]
Embed = Callable[[Point2], Point3]

_FLOAT32 = Struct("<f")
# Allow for coordinate rounding within the 0.025 mm sagitta budget.
_SAGITTA = 0.0249


def _coordinate(value: float) -> float:
    # Snap noise near zero as well as quantizing to the requested STL precision.
    return _FLOAT32.unpack(_FLOAT32.pack(round(value, 6)))[0] or 0.0


def _point(x: float, y: float) -> Point2:
    return _coordinate(x), _coordinate(y)


def _quadrant(radius: float) -> Ring:
    if radius <= _SAGITTA:
        return [(radius, 0.0), (0.0, radius)]
    step = 2 * math.acos(1 - _SAGITTA / radius)
    count = math.ceil((math.pi / 2) / step)
    points = [(radius, 0.0)]
    for index in range(1, count):
        angle = index * (math.pi / 2) / count
        points.append((radius * math.cos(angle), radius * math.sin(angle)))
    points.append((0.0, radius))
    return points


def _arc(center: Point2, quadrant: Ring, turn: int) -> Ring:
    x, y = center
    if turn == 0:
        return [_point(x + u, y + v) for u, v in quadrant]
    if turn == 1:
        return [_point(x - v, y + u) for u, v in quadrant]
    if turn == 2:
        return [_point(x - u, y - v) for u, v in quadrant]
    return [_point(x + v, y - u) for u, v in quadrant]


def _circle(x: float, y: float, radius: float) -> Ring:
    quadrant = _quadrant(radius)
    return [point for turn in range(4) for point in _arc((x, y), quadrant, turn)[:-1]]


def _rectangle(xmin: float, xmax: float, ymin: float, ymax: float) -> Ring:
    return [_point(xmin, ymin), _point(xmax, ymin), _point(xmax, ymax), _point(xmin, ymax)]


def _rounded_rectangle(half_length: float, half_width: float, radius: float) -> Ring:
    if radius == 0:
        return _rectangle(-half_length, half_length, -half_width, half_width)
    x, y = half_length - radius, half_width - radius
    centers = [(x, y), (-x, y), (-x, -y), (x, -y)]
    quadrant = _quadrant(radius)
    return [point for turn, center in enumerate(centers) for point in _arc(center, quadrant, turn)]


def _capsule(length: float, width: float) -> Ring:
    offset = (length - width) / 2
    quadrant = _quadrant(width / 2)
    right_top = _arc((offset, 0.0), quadrant, 0)
    left_top = _arc((-offset, 0.0), quadrant, 1)
    left_bottom = _arc((-offset, 0.0), quadrant, 2)
    right_bottom = _arc((offset, 0.0), quadrant, 3)
    return right_top + left_top + left_bottom[1:] + right_bottom[:-1]


def _height(edge: Edge, x: float) -> float:
    (a, u), (b, v) = edge
    if x == a:
        return u
    if x == b:
        return v
    return _coordinate(u + (v - u) * ((x - a) / (b - a)))


def _surface(rings: list[Ring], columns: Iterable[float] = ()) -> list[FaceTriangle]:
    """Triangulate the region inside an outer ring and outside its hole rings."""
    starts: dict[float, list[Edge]] = defaultdict(list)
    ends: dict[float, list[Edge]] = defaultdict(list)
    vertices: dict[float, set[float]] = defaultdict(set)
    for ring in rings:
        for first, second in zip(ring, ring[1:] + ring[:1]):
            x, y = first
            vertices[x].add(y)
            a, b = sorted((first, second))
            if a[0] != b[0]:
                starts[a[0]].append((a, b))
                ends[b[0]].append((a, b))

    # Between consecutive vertex columns, nonvertical edges never cross.
    # Their vertical ordering alternates between solid and empty intervals.
    xs = sorted(vertices.keys() | set(columns))
    active: set[Edge] = set()
    result: list[FaceTriangle] = []
    for left_x, right_x in zip(xs, xs[1:]):
        active.difference_update(ends[left_x])
        active.update(starts[left_x])
        levels = [(_height(edge, left_x), _height(edge, right_x)) for edge in active]
        levels.sort(key=lambda pair: (pair[0] + pair[1], pair))

        # Both slabs adjoining a column cut it at every edge intersection
        # and polygon vertex, including where a hole starts or ends.
        left_cuts = sorted(vertices[left_x] | {left for left, _ in levels})
        right_cuts = sorted(vertices[right_x] | {right for _, right in levels})
        for bottom, top in zip(levels[::2], levels[1::2]):
            low_left, low_right = bottom
            high_left, high_right = top
            left_side = [y for y in left_cuts if low_left <= y <= high_left]
            right_side = [y for y in right_cuts if low_right <= y <= high_right]

            # The diagonal leaves a fan for each column. A side that shrinks
            # to a point creates no triangles in its fan.
            for low, high in zip(left_side, left_side[1:]):
                result.append(((left_x, low), (right_x, high_right), (left_x, high)))
            for low, high in zip(right_side, right_side[1:]):
                result.append(((left_x, low_left), (right_x, low), (right_x, high)))
    return result


def _boundary(surface: Iterable[FaceTriangle]) -> Iterator[Edge]:
    edges: dict[Edge, None] = {}
    for a, b, c in surface:
        for start, end in ((a, b), (b, c), (c, a)):
            reverse = end, start
            if reverse in edges:
                del edges[reverse]
            else:
                edges[start, end] = None
    yield from edges


def _walls(edges: Iterable[Edge], lower: Embed, upper: Embed) -> Iterator[Triangle]:
    for start, end in edges:
        a, b = lower(start), lower(end)
        c, d = upper(end), upper(start)
        yield a, b, c
        yield a, c, d


def _embed(axis: int, height: float) -> Embed:
    if axis == 1:
        return lambda point: (point[0], height, point[1])
    return lambda point: (point[0], point[1], height)


def _cap(surface: Iterable[FaceTriangle], embed: Embed, reverse: bool) -> Iterator[Triangle]:
    for a, b, c in surface:
        yield embed(a), embed(c if reverse else b), embed(b if reverse else c)


def _extrude(rings: list[Ring], thickness: float) -> list[Triangle]:
    surface = _surface(rings)
    lower, upper = _embed(2, 0.0), _embed(2, _coordinate(thickness))
    return [
        *_cap(surface, lower, reverse=True),
        *_cap(surface, upper, reverse=False),
        *_walls(_boundary(surface), lower, upper),
    ]


def _plate(spec: dict[str, Any]) -> list[Triangle]:
    x, y = spec["length"] / 2, spec["width"] / 2
    rings = [_rounded_rectangle(x, y, spec["corner_radius"])]
    radius = spec["hole_diameter"] / 2
    if radius:
        hole_x, hole_y = x - spec["inset_x"], y - spec["inset_y"]
        for u in (-hole_x, hole_x):
            for v in (-hole_y, hole_y):
                rings.append(_circle(u, v, radius))
    if spec["slot_width"]:
        rings.append(_capsule(spec["slot_length"], spec["slot_width"]))
    return _extrude(rings, spec["thickness"])


def _flange(spec: dict[str, Any]) -> list[Triangle]:
    rings = [_circle(0.0, 0.0, spec["diameter"] / 2)]
    if spec["bore_diameter"]:
        rings.append(_circle(0.0, 0.0, spec["bore_diameter"] / 2))
    count, offset, radius = spec["bolt_count"], spec["bolt_circle"] / 2, spec["hole_diameter"] / 2
    for index in range(count):
        angle = index * math.tau / count
        rings.append(_circle(offset * math.cos(angle), offset * math.sin(angle), radius))
    return _extrude(rings, spec["thickness"])


def _interior_edges(surface: list[FaceTriangle], outer: Ring) -> Iterator[Edge]:
    (xmin, ymin), _, (xmax, ymax), _ = outer
    for a, b in _boundary(surface):
        if (a[0] == b[0] and a[0] in (xmin, xmax)) or (a[1] == b[1] and a[1] in (ymin, ymax)):
            continue
        yield a, b


def _angle(spec: dict[str, Any]) -> list[Triangle]:
    half_length = _coordinate(spec["length"] / 2)
    width, height, thickness = (_coordinate(spec[name]) for name in ("width", "height", "thickness"))
    base_holes: list[Ring] = []
    upright_holes: list[Ring] = []
    radius = spec["hole_diameter"] / 2
    if radius:
        x = spec["length"] / 2 - spec["inset_x"]
        center_y = (spec["width"] + spec["thickness"]) / 2
        center_z = (spec["height"] + spec["thickness"]) / 2
        base_holes = [_circle(u, center_y, radius) for u in (-x, x)]
        upright_holes = [_circle(u, center_z, radius) for u in (-x, x)]

    # A common X partition joins all six faces and both mouths of each bore.
    columns = {x for ring in base_holes + upright_holes for x, _ in ring}
    result: list[Triangle] = []
    faces = [
        (0.0, width, base_holes, 2, 0.0, True),
        (0.0, thickness, [], 1, width, True),
        (thickness, width, base_holes, 2, thickness, False),
        (thickness, height, upright_holes, 1, thickness, True),
        (0.0, thickness, [], 2, height, False),
        (0.0, height, upright_holes, 1, 0.0, False),
    ]
    for low, high, holes, axis, plane, reverse in faces:
        outer = _rectangle(-half_length, half_length, low, high)
        surface = _surface([outer, *holes], columns)
        embed = _embed(axis, plane)
        result.extend(_cap(surface, embed, reverse))
        if holes and not reverse:
            other = _embed(axis, thickness if axis == 1 else 0.0)
            result.extend(_walls(_interior_edges(surface, outer), other, embed))

    # Fan from the inside corner. It sees every edge of the L section.
    section = [(thickness, height), (0.0, height), (0.0, 0.0), (width, 0.0), (width, thickness)]
    for a, b in zip(section, section[1:]):
        result.append(((half_length, thickness, thickness), (half_length, *a), (half_length, *b)))
        result.append(((-half_length, thickness, thickness), (-half_length, *b), (-half_length, *a)))
    return result


def triangles(spec: dict[str, Any]) -> list[Triangle]:
    """Return outward-oriented triangles in millimetres for a validated spec."""
    kind = spec["kind"]
    if kind == "plate":
        return _plate(spec)
    if kind == "flange":
        return _flange(spec)
    if kind == "angle":
        return _angle(spec)
    raise ValueError("unsupported part kind")


# Read-back checking uses nominal drawing profiles and the actual float32
# boundary, independently of the arc sampling above.
_PROFILE_EPS = 3.2e-5
_MAX_PROFILE_ERROR = 0.025
_PROFILE_ERROR = "STL curved feature exceeds the faceting allowance."
_RIM_ERROR = "STL feature rims disagree with the dimensional drawing."


def _profiles(spec):
    """Describe cap rims as a rectangle or line offset by the drawing radius."""
    thickness = spec["thickness"]
    radius = spec["hole_diameter"] / 2

    def circle(x, y, r):
        return (x, y, x, y), r

    if spec["kind"] == "flange":
        rims = [circle(0.0, 0.0, spec["diameter"] / 2)]
        if spec["bore_diameter"]:
            rims.append(circle(0.0, 0.0, spec["bore_diameter"] / 2))
        count, pitch = spec["bolt_count"], spec["bolt_circle"] / 2
        for index in range(count):
            angle = 2 * math.pi * index / count
            rims.append(circle(pitch * math.cos(angle), pitch * math.sin(angle), radius))
    else:
        x = spec["length"] / 2
        bore_x = x - spec["inset_x"]
        if spec["kind"] == "angle":

            def leg(span, start):
                outer = ((-x, start, x, span), 0.0)
                holes = (
                    [circle(u, (span + thickness) / 2, radius) for u in (-bore_x, bore_x)] if radius else []
                )
                return [outer, *holes]

            width, height = spec["width"], spec["height"]
            return {
                (2, 0.0): leg(width, 0.0),
                (2, thickness): leg(width, thickness),
                (1, 0.0): leg(height, 0.0),
                (1, thickness): leg(height, thickness),
            }

        y, corner = spec["width"] / 2, spec["corner_radius"]
        rims = [((corner - x, corner - y, x - corner, y - corner), corner)]
        if radius:
            bore_y = y - spec["inset_y"]
            rims.extend(circle(u, v, radius) for u in (-bore_x, bore_x) for v in (-bore_y, bore_y))
        if spec["slot_width"]:
            end = (spec["slot_length"] - spec["slot_width"]) / 2
            rims.append(((-end, 0.0, end, 0.0), spec["slot_width"] / 2))
    return {(2, 0.0): rims, (2, thickness): rims}


def _rim_loops(edges):
    """Recover every cap loop from its actual oriented STL edges."""
    while edges:
        first = next(iter(edges))
        point, loop = first, []
        while True:
            loop.append(point)
            point = edges.pop(point, None)
            if point == first:
                break
            if point not in edges:
                raise ValueError(_RIM_ERROR)
        yield loop


def _core_offset(point, core):
    x, y = point
    xmin, ymin, xmax, ymax = core
    return x - min(max(x, xmin), xmax), y - min(max(y, ymin), ymax)


def _minimum_square(a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    square = dx * dx + dy * dy
    t = min(max(-(a[0] * dx + a[1] * dy) / square, 0.0), 1.0) if square else 0.0
    return (a[0] + t * dx) ** 2 + (a[1] + t * dy) ** 2


def _check_profile(loop, core, radius):
    """Bound the normal deviation along each complete rim segment."""
    near = (radius - _MAX_PROFILE_ERROR) ** 2
    far = (radius + _MAX_PROFILE_ERROR) ** 2
    offsets = [_core_offset(point, core) for point in loop]
    if any(x * x + y * y > far for x, y in offsets):
        raise ValueError(_PROFILE_ERROR)
    for a, b, start, end in zip(loop, loop[1:] + loop[:1], offsets, offsets[1:] + offsets[:1]):
        # Clamping to the core is piecewise linear along the segment. Split
        # where it changes, then minimize each quadratic distance exactly.
        cuts = []
        for x, y, low, high in zip(a, b, core[:2], core[2:]):
            if low != high:
                cuts.extend((limit - x) / (y - x) for limit in (low, high) if min(x, y) < limit < max(x, y))
        ax, ay = a
        dx, dy = b[0] - ax, b[1] - ay
        points = [start, *(_core_offset((ax + t * dx, ay + t * dy), core) for t in sorted(cuts)), end]
        if any(_minimum_square(u, v) < near for u, v in zip(points, points[1:])):
            raise ValueError(_PROFILE_ERROR)


def check_curvature(spec, edges):
    """Verify expected curved rims from (plane axis, start, end) STL boundaries."""
    sections = _profiles(spec)
    rims = {section: {} for section in sections}
    for axis, a, b in edges:
        for section, ring in rims.items():
            normal, plane = section
            if axis == normal and abs(a[axis] - plane) <= _PROFILE_EPS:
                other = 1 if axis == 2 else 2
                start, end = (a[0], a[other]), (b[0], b[other])
                if start in ring:
                    raise ValueError(_RIM_ERROR)
                ring[start] = end
                break
    for section, profiles in sections.items():
        pending = list(profiles)
        for loop in _rim_loops(rims[section]):
            x, y = zip(*loop)
            extent = min(x), min(y), max(x), max(y)
            for index, (core, radius) in enumerate(pending):
                bounds = (core[0] - radius, core[1] - radius, core[2] + radius, core[3] + radius)
                if all(abs(a - b) <= _PROFILE_EPS for a, b in zip(extent, bounds)):
                    if radius:
                        _check_profile(loop, core, radius)
                    pending.pop(index)
                    break
            else:
                raise ValueError(_RIM_ERROR)
        if pending:
            raise ValueError(_RIM_ERROR)

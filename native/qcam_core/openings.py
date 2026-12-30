"""Local openings from a validated single-solid STEP body. All lengths are mm."""
from collections import Counter
from dataclasses import dataclass
import math

from .setup_project import Body, SOURCES, digest

_EPS = 1e-5  # Numerical allowance shared with the STEP reader.
_UP = (0., 0., 1.)


@dataclass(frozen=True, slots=True)
class Opening:
    """The far rim or floor center is center minus depth times axis."""
    key: str
    kind: str
    center: tuple[float, ...]
    axis: tuple[float, ...]
    diameter: float
    depth: float
    faces: tuple[int, ...]
    reason: str


@dataclass(frozen=True, slots=True)
class Recess(Opening):
    """Overall length along direction, width across it, radius at the corners."""
    direction: tuple[float, ...]
    length: float
    radius: float

    @property
    def width(self):
        return self.diameter

    @property
    def span(self):
        """Separation of the two semicircular cap centers on an obround."""
        return self.length - self.width if self.kind == "Blind slot" else 0.


def _number(x):
    return type(x) in (int, float) and math.isfinite(x)


def _unit(v):
    return (isinstance(v, (list, tuple)) and len(v) == 3 and all(map(_number, v))
            and abs(math.hypot(*v) - 1) <= 1e-9)


class _Excluded(ValueError):
    pass


def _check(ok, reason):
    if not ok:
        raise _Excluded(reason)


def _area(face, expected):
    return (_number(face["area"]) and face["area"] > 0
            and math.isclose(face["area"], expected, abs_tol=_EPS, rel_tol=1e-6))


def _parallel(v, axis):
    return _unit(v) and min(math.dist(axis, v), math.dist(axis, [-x for x in v])) <= 1e-8


def _circle(feature, faces, center, axis, depth):
    # bore() proves two closed rims on an inner cylinder. A blind bore needs
    # exactly one additional planar face bounded only by the far rim.
    blind = feature["kind"] == "Blind hole"
    _check(len(faces) == (2 if blind else 1) and faces[0]["kind"] == "Cylinder",
           "A complete cylindrical wall is required.")
    wall = faces[0]
    diameter, radius = feature.get("diameter"), wall.get("radius")
    _check(all(_number(v) and v > 0 for v in (diameter, radius))
           and abs(diameter - 2*radius) <= _EPS and _area(wall, math.pi*diameter*depth),
           "Opening dimensions disagree with the cylindrical wall.")
    _check(_parallel(wall.get("axis"), axis), "The wall and opening axes disagree.")

    # Project each rim onto the three model axes. Full circles on tilted
    # cylinders span less than a diameter along some world axes.
    end = tuple(p - d*depth for p, d in zip(center, axis))
    extent = tuple(radius * math.hypot(axis[(j+1) % 3], axis[(j+2) % 3]) for j in range(3))
    bounds = tuple(op(a, b) + sign*r for op, sign in ((min, -1), (max, 1))
                   for a, b, r in zip(center, end, extent))
    _check(math.dist(bounds, wall["bounds"]) <= _EPS, "Rims disagree with the wall bounds.")
    if blind:
        floor = faces[1]
        disk = tuple(p + sign*r for sign in (-1, 1) for p, r in zip(end, extent))
        _check(floor["kind"] == "Plane" and _unit(floor["normal"])
               and math.dist(floor["normal"], axis) <= 1e-8
               and math.dist(floor["bounds"], disk) <= _EPS and _area(floor, math.pi*radius**2),
               "The blind hole needs a complete flat floor.")
    return diameter


def _box(center, half, base):
    x, y, z = center
    dx, dy = half
    return (x-dx, y-dy, base, x+dx, y+dy, z)


def _side_walls(planes, center, depth, u, v, length, width, radius, slot):
    # Each inward wall normal determines its opposite side and exact endpoints.
    needed = {(i, sign) for i in range(1 if slot else 0, 2) for sign in (-1, 1)}
    reason = "Straight walls do not match the floor outline."
    for wall in planes:
        n = wall["normal"]
        _check(_unit(n), reason)
        i = 0 if _parallel(n, u) else 1
        axis, tangent, side, span = (u, v, length, width) if i == 0 else (v, u, width, length)
        sign = 1 if sum(a*b for a, b in zip(n, axis)) > 0 else -1
        _check(_parallel(n, axis) and (i, sign) in needed, reason)
        needed.remove((i, sign))
        midpoint = tuple(p - sign*a*side/2 for p, a in zip(center, axis))
        half = tuple(abs(t)*(span/2 - radius) for t in tangent[:2])
        _check(_area(wall, (span-2*radius)*depth)
               and math.dist(wall["bounds"], _box(midpoint, half, center[2]-depth)) <= _EPS, reason)
    _check(not needed, reason)


def _arc_extent(x, y, slot):
    """Farthest component of a unit half/quarter circle in the given direction."""
    if slot:
        return 1. if x >= 0 else abs(y)
    return 1. if min(x, y) >= 0 else max(x, y)


def _curves(cylinders, center, depth, u, v, length, width, radius, slot):
    # The reader verified tangency and angular span. Check the actual side
    # surfaces and their bounds, including the orientation of each curved end.
    expected = []
    for a in (-1, 1):
        for b in ((1,) if slot else (-1, 1)):
            bounds = []
            for sign in (-1, 1):
                for j in (0, 1):
                    origin = center[j] + a*u[j]*(length/2-radius) + b*v[j]*(width/2-radius)
                    bounds.append(origin + sign*radius*_arc_extent(sign*a*u[j], sign*b*v[j], slot))
                bounds.append(center[2] - depth if sign < 0 else center[2])
            expected.append(bounds)
    reason = "The curved walls do not match the floor outline."
    for wall in cylinders:
        fits = [box for box in expected if math.dist(wall["bounds"], box) <= _EPS]
        _check(len(fits) == 1 and _parallel(wall.get("axis"), _UP)
               and _number(wall.get("radius")) and abs(wall["radius"]-radius) <= _EPS
               and _area(wall, math.pi*radius*depth/(1 if slot else 2)), reason)
        expected.remove(fits[0])
    _check(not expected, reason)


def _recess(feature, faces, center, axis, depth):
    # recess() only emits a single upper rim with vertical walls. An island,
    # a perforated floor or an arbitrary floor marker cannot define this sweep.
    floor, *walls = faces
    planes = [wall for wall in walls if wall["kind"] == "Plane"]
    arcs = [wall for wall in walls if wall["kind"] == "Cylinder"]
    _check(floor["kind"] == "Plane" and _unit(floor.get("normal"))
           and math.dist(floor["normal"], _UP) <= 1e-8 and math.dist(axis, _UP) <= 1e-8,
           "A horizontal, upward-facing floor is required.")
    slot = feature["kind"] == "Slot"
    profile = feature.get("profile")
    _check(len(planes) + len(arcs) == len(walls) and len(planes) == (2 if slot else 4),
           "Only closed rectangular or obround floors are supported.")
    if profile is None:
        # The reader labels rounded profiles only. Recover sharp dimensions
        # from the four planar wall areas, never from an axis-aligned envelope.
        _check(not slot and not arcs, "Unverified floor profile.")
        spans = sorted(w["area"]/depth for w in planes)
        length, width, radius = spans[-1], spans[0], 0.
    else:
        _check(profile == ("obround" if slot else "rounded_rectangle")
               and len(arcs) == len(planes), "Unverified rounded floor profile.")
        length, width, radius = feature["length"], feature["width"], feature["corner_radius"]
        _check(_number(radius) and radius > _EPS, "A measured corner radius is required.")
    _check(_number(length) and _number(width) and length >= width > _EPS,
           "Invalid floor dimensions.")
    if slot:
        ends = feature.get("ends_xy", ())
        _check(len(ends) == 2 and all(len(p) == 2 and all(map(_number, p)) for p in ends)
               and abs(width-2*radius) <= _EPS and length-width > _EPS,
               "A blind slot needs two measured semicircular ends.")
        a, b = ends
        span = math.dist(a, b)
        _check(span > _EPS and abs(span-(length-width)) <= _EPS
               and math.dist(center[:2], [(x+y)/2 for x, y in zip(a, b)]) <= _EPS,
               "Slot ends disagree with the rim center or length.")
        u = ((b[0]-a[0])/span, (b[1]-a[1])/span, 0.)
    else:
        _check(width - 2*radius > _EPS, "The pocket needs four straight sides.")
        # The shorter wall's normal points along the longer dimension.
        n = min(planes, key=lambda w: w["area"])["normal"]
        _check(_unit(n) and abs(n[2]) <= 1e-8, "The pocket walls must be vertical.")
        sign = 1 if max(n, key=abs) > 0 else -1
        u = (sign*n[0], sign*n[1], 0.)
    v = (-u[1], u[0], 0.)
    size = tuple((length-2*radius)*abs(u[j]) + (width-2*radius)*abs(v[j]) + 2*radius
                 for j in (0, 1))
    base = center[2]-depth
    bounds = _box((*center[:2], base), (size[0]/2, size[1]/2), base)
    _check(math.dist(feature["span"], size) <= _EPS and math.dist(floor["bounds"], bounds) <= _EPS
           and _area(floor, length*width - (4-math.pi)*radius**2),
           "The floor area or bounds disagree with its profile.")
    _side_walls(planes, center, depth, u, v, length, width, radius, slot)
    if arcs:
        _curves(arcs, center, depth, u, v, length, width, radius, slot)
    return width, u, length, radius


def _scan(body, key, feature, claims):
    item = body.index.items[key]
    ids, center = item.face_ids, item.center_mm
    kind = "Blind slot" if feature["kind"] == "Slot" else feature["kind"]

    def reject(reason):
        return Opening(key, kind, (), (), 0., 0., ids, reason)

    try:
        _check(kind in ("Through hole", "Blind hole", "Blind slot", "Pocket"),
               "The bore ends do not establish an opening and a complete rim or floor.")
        _check("islands" not in feature, "The floor contains raised material.")
        _check(tuple(feature["faces"]) == ids and all(claims[i] == 1 for i in ids),
               "The floor or wall assignment is ambiguous.")
        faces = [body.mesh["faces"][i] for i in ids]
        _check(all("extent" not in face and tuple(face["bounds"]) == body.index.items[f"face:{i}"].bounds_mm
                   for i, face in zip(ids, faces)), "Exact indexed face bounds are required.")
        depth, axis = feature["depth"], tuple(feature["axis"])
        _check(_number(depth) and depth > _EPS, "Invalid opening depth.")
        _check(center is not None and tuple(feature["center"]) == center
               and all(map(_number, center)) and _unit(axis),
               "The opening center or axis is inconsistent.")
        if kind in ("Through hole", "Blind hole"):
            diameter = _circle(feature, faces, center, axis, depth)
            return Opening(key, kind, center, axis, diameter, depth, ids, "")
        width, direction, length, radius = _recess(feature, faces, center, axis, depth)
        return Recess(key, kind, center, axis, width, depth, ids, "", direction, length, radius)
    except _Excluded as error:
        return reject(str(error))
    except (ArithmeticError, IndexError, KeyError, TypeError, ValueError):
        return reject("Incomplete floor or wall measurements.")


def scan_openings(body: Body) -> tuple[Opening, ...]:
    """Keep one row per recognized feature. Empty reason means verified geometry.

    The trusted reader converts every supported STEP source unit to mm. This
    checks the local shape only, without inferring access or initial stock.
    """
    mesh = body.mesh
    if "components" in mesh or body.assembly_v2:
        raise ValueError("Open one solid to inspect its openings.")
    if (mesh.get("schema") != "qcam.part/1" or mesh.get("units") not in SOURCES
            or mesh.get("step_id") != digest(body.raw) or body.key != "step:" + mesh["step_id"]):
        raise ValueError("Reopen the original STEP to verify geometry and units.")
    features = mesh["features"]
    claims = Counter(face for feature in features for face in feature["faces"])
    return tuple(_scan(body, f"feature:{i}", feature, claims)
                 for i, feature in enumerate(features))

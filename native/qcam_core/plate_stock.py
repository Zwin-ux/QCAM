"""Nominal virtual stock for a verified rectangular STEP plate, in mm and mm³.

Only disjoint, complete round and obround through openings are additive.
The box is an explicit simulation assumption. Its difference from the STEP
solid must balance *all* opening volumes, even those without a matching disk.
"""
from dataclasses import dataclass, field
from itertools import accumulate
import math

from .part_review import index_part
from .setup_project import Body
from .simulation import Choice, Study, frame, simulate

# Bounds on validation work and numeric representation, not shop tolerances.
_MAX_OPENINGS = 512
_EPS = 1e-5


@dataclass(frozen=True, slots=True)
class Stock:
    reason: str
    initial: float | None = None
    target: float | None = None
    covered: float | None = None
    unresolved: float | None = None
    axis: int | None = None
    normal: tuple[float, ...] | None = None
    _choices: tuple[Choice, ...] = field(default=(), repr=False)
    _prefix: tuple[float, ...] = field(default=(), repr=False)

    @property
    def available(self) -> bool:
        return not self.reason

    def at(self, index: int, fraction: float) -> float:
        """Cumulative nominal removal at a zero-based event, independent of seek order."""
        if not self.available:
            raise ValueError(self.reason)
        if (type(index) is not int or not 0 <= index < len(self._choices)
                or type(fraction) not in (int, float) or not 0 <= fraction <= 1):
            raise ValueError("Choose an opening and a fraction from 0 to 1.")
        choice = self._choices[index]
        if choice.tool is None or fraction == 0:
            return self._prefix[index]
        if fraction == 1:
            return self._prefix[index + 1]
        return self._prefix[index] + frame(choice, fraction).removed


class _Unavailable(ValueError):
    pass


def _require(condition, reason):
    if not condition:
        raise _Unavailable(reason)


def _principal(vector):
    i = max(range(3), key=lambda j: abs(vector[j]))
    sign = 1. if vector[i] > 0 else -1.
    normal = tuple(sign if j == i else 0. for j in range(3))
    _require(math.dist(vector, normal) <= 1e-8, "The plate must align with the model axes.")
    return i, normal


def _exterior(faces, outside, bounds, size, axis, target):
    """One full planar face per box side, minus the openings on both skins."""
    reason = "The six outer faces do not form a rectangular plate."
    _require(len(outside) == 6, reason)
    sides = set()
    for n in outside:
        face = faces[n]
        _require(face["kind"] == "Plane" and "extent" not in face, reason)
        i, normal = _principal(face["normal"])
        side = i + (3 if normal[i] > 0 else 0)
        sides.add(side)
        expected = list(bounds)
        expected[i] = expected[i + 3] = bounds[side]
        area = target / size[i] if i == axis else math.prod(size) / size[i]
        _require(math.dist(face["bounds"], expected) <= _EPS
                 and math.isclose(face["area"], area, abs_tol=_EPS, rel_tol=1e-8), reason)
    _require(len(sides) == 6, reason)


def _point_distance(p, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    if dx == dy == 0:
        return math.dist(p, a)
    t = ((p[0] - a[0])*dx + (p[1] - a[1])*dy) / (dx*dx + dy*dy)
    t = min(1., max(0., t))
    return math.hypot(p[0] - a[0] - t*dx, p[1] - a[1] - t*dy)


def _side(a, b, p):
    return (b[0]-a[0])*(p[1]-a[1]) - (b[1]-a[1])*(p[0]-a[0])


def _distance(a, b, c, d):
    # Crossings need a separate test. Endpoint distances also cover parallel
    # and collinear segments, and circles whose centerline is a single point.
    if (_side(a, b, c)*_side(a, b, d) < 0 and _side(c, d, a)*_side(c, d, b) < 0):
        return 0.
    return min(_point_distance(a, c, d), _point_distance(b, c, d),
               _point_distance(c, a, b), _point_distance(d, a, b))


def _disjoint(choices, bounds, size, axis):
    plane = tuple(j for j in range(3) if j != axis)
    footprints = []
    for choice in choices:
        h = choice.hole
        i, normal = _principal(h.axis)
        rim = bounds[i + (3 if normal[i] > 0 else 0)]
        _require(i == axis and abs(h.center[i] - rim) <= _EPS
                 and abs(h.depth - size[i]) <= _EPS,
                 "All openings must span the same two plate faces.")
        r = h.diameter / 2
        center = tuple(h.center[j] for j in plane)
        a = b = center
        if choice.slot:
            a = tuple(h.center[j] - h.span*h.direction[j]/2 for j in plane)
            b = tuple(h.center[j] + h.span*h.direction[j]/2 for j in plane)
        _require(all(bounds[j] + r + _EPS < p[k] < bounds[j + 3] - r - _EPS
                     for p in (a, b) for k, j in enumerate(plane)),
                 "An opening reaches the plate edge.")
        footprints.append((min(a[0], b[0]) - r, max(a[0], b[0]) + r, a, b, r))

    active = []
    for start, end, a, b, r in sorted(footprints):
        active = [entry for entry in active if entry[0] + _EPS >= start]
        for _, c, d, s in active:
            _require(_distance(a, b, c, d) > r + s + _EPS, "Opening footprints touch or overlap.")
        active.append((end, a, b, r))


def _analyze(body, study):
    mesh, choices = body.mesh, study.choices
    _require(body.key == study.source_key and body.index.geometry_digest == study.geometry,
             "The simulation belongs to a different model.")
    _require(all(c.hole.kind in ("Through hole", "Through slot") for c in choices),
             "Whole stock is unavailable for this model.")
    _require(choices and study.other_faces == 6 and "components" not in mesh,
             "A single rectangular plate with through openings is required.")
    faces = mesh["faces"]
    _require(len(choices) <= _MAX_OPENINGS and len(faces) <= 4*_MAX_OPENINGS + 6
             and len(mesh["triangles"]) <= 300_000, "This plate exceeds the stock review limit.")
    _require(index_part(mesh, body.key).geometry_digest == study.geometry,
             "Model geometry changed. Reopen the STEP.")
    bounds, target = mesh["bounds"], mesh["volume"]
    size = tuple(bounds[i+3] - bounds[i] for i in range(3))
    initial = math.prod(size)
    _require(all(d > _EPS for d in size) and math.dist(size, mesh["size"]) <= _EPS
             and math.isfinite(initial) and 0 < target < initial,
             "The STEP solid needs valid dimensions and volume.")

    # Recompute the ordered decisions, including misses. Checking only the
    # selected disks would miss stale exclusions after a library change.
    expected = simulate(body, study.library)
    _require(expected.choices == choices and expected.other_faces == study.other_faces,
             "Recalculate the simulation for this model and library.")
    outside = set(range(len(faces)))
    for choice in choices:
        h = choice.hole
        _require(not h.reason and outside.issuperset(h.faces),
                 "The openings do not account for distinct STEP walls.")
        outside.difference_update(h.faces)
    axis, normal = _principal(choices[0].hole.axis)
    _exterior(faces, outside, bounds, size, axis, target)
    _disjoint(choices, bounds, size, axis)
    total = math.fsum(c.volume for c in choices)
    _require(math.isclose(initial - target, total, abs_tol=_EPS, rel_tol=1e-8),
             "Opening volumes do not balance the STEP solid.")

    prefix = tuple(accumulate((c.volume if c.tool is not None else 0. for c in choices), initial=0.))
    unresolved = math.fsum(c.volume for c in choices if c.tool is None)
    return Stock("", initial, target, prefix[-1], unresolved, axis, normal, choices, prefix)


def analyze_stock(body: Body, study: Study) -> Stock:
    """Return unavailable with no values when a whole-plate result cannot be verified.

    The reference normal follows the first opening. Individual openings can
    start on either skin, but their axes must be parallel and span both skins.
    """
    try:
        return _analyze(body, study)
    except _Unavailable as error:
        return Stock(str(error))
    except (ArithmeticError, AttributeError, IndexError, KeyError, TypeError, ValueError):
        return Stock("Cannot verify the STEP faces and opening dimensions.")

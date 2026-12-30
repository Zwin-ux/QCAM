"""Plan and verify signed edits to the four sides of a rectangular through plate."""
from dataclasses import dataclass
import math

from . import part, plate_edit, plate_stock, setup_project as core
from .simulation import Study, simulate

_EPS = 1e-5
_AXES = "XYZ"


@dataclass(frozen=True, slots=True)
class Side:
    """Reference in the imported world frame. The face index is local to this body."""
    name: str
    index: int
    axis: int
    sign: int
    normal: tuple
    bounds: tuple
    area: float
    span: float
    clearance: float

    def span_after(self, offset):
        core.require(type(offset) in (float, int) and -100000 <= offset <= 100000
                     and abs(offset) > _EPS, "Enter a nonzero offset in millimeters.")
        core.require(offset + self.clearance > _EPS, "That move reaches an opening. Reduce the trim.")
        core.require(_EPS < self.span + offset <= 100000, "That dimension is outside the supported range.")
        return self.span + offset


def validated(body, study):
    if (not isinstance(body, core.Body) or type(body.raw) is not bytes
            or not 0 < len(body.raw) <= core.STEP_LIMIT or body.key != "step:" + core.digest(body.raw)
            or not isinstance(study, Study)):
        raise ValueError("Reopen the original plate and Fusion library.")
    stock = plate_stock.analyze_stock(body, study)
    core.require(stock.available, stock.reason)
    return stock


def _clearance(choice, axis, sign, wall):
    h = choice.hole
    extent = h.diameter / 2
    if choice.slot:
        extent += abs(h.direction[axis])*h.span/2
    return (wall-h.center[axis])*sign - extent


def sides(body, study, stock):
    """Only side planes have no inner wires. Moving a skin would change every bore."""
    core.require(stock.available and study.source_key == body.key and study.geometry == body.index.geometry_digest,
                 "Select a plate in the current study.")
    box = body.mesh["bounds"]
    found = []
    for axis in range(3):
        if axis == stock.axis:
            continue
        for sign in (1, -1):
            normal = tuple(float(sign * (i == axis)) for i in range(3))
            wall = box[axis + (3 if sign > 0 else 0)]
            bounds = list(box)
            bounds[axis] = bounds[axis+3] = wall
            candidates = [(i, f) for i, f in enumerate(body.mesh["faces"])
                          if f["kind"] == "Plane" and "extent" not in f
                          and math.dist(f["normal"], normal) <= _EPS
                          and math.dist(f["bounds"], bounds) <= _EPS]
            if len(candidates) != 1:
                raise ValueError("The selected side is split or missing.")
            index, face = candidates[0]
            gap = min(_clearance(c, axis, sign, wall) for c in study.choices)
            area = math.prod(box[i+3]-box[i] for i in range(3) if i != axis)
            core.require(gap > _EPS and math.isclose(face["area"], area, abs_tol=_EPS, rel_tol=1e-8),
                         "The plate does not have a clear rectangular side.")
            found.append(Side(("+" if sign > 0 else "-")+_AXES[axis], index, axis, sign, normal,
                              tuple(bounds), face["area"], box[axis+3]-box[axis], gap))
    return tuple(found)


def select(surfaces, name):
    hit = [side for side in surfaces if side.name == name]
    core.require(len(hit) == 1, "Choose one of the four plate edges.")
    return hit[0]


def _midpoint(hole):
    return tuple(p - hole.depth * a / 2 for p, a in zip(hole.center, hole.axis))


def _cap_centers(hole, midpoint):
    return tuple(tuple(p + sign * hole.span * a / 2 for p, a in zip(midpoint, hole.direction))
                 for sign in (-1, 1))


def _same_opening(original, new):
    a, b = original.hole, new.hole
    if (a.kind != b.kind or abs(a.diameter - b.diameter) > _EPS
            or abs(a.depth - b.depth) > _EPS
            or min(math.dist(a.axis, b.axis), math.dist(a.axis, [-v for v in b.axis])) > _EPS):
        return False
    a_mid, b_mid = _midpoint(a), _midpoint(b)
    if math.dist(a_mid, b_mid) > _EPS:
        return False
    if not original.slot:
        return True
    if abs(a.span - b.span) > _EPS:
        return False
    a_caps, b_caps = _cap_centers(a, a_mid), _cap_centers(b, b_mid)
    return any(all(math.dist(p, q) <= _EPS for p, q in zip(a_caps, positions))
               for positions in (b_caps, b_caps[::-1]))


def _opening_map(original, updated):
    if len(original.choices) != len(updated.choices):
        raise ValueError("An opening was lost or split during the edit.")
    mapping = []
    for choice in original.choices:
        matches = [i for i, other in enumerate(updated.choices) if _same_opening(choice, other)]
        if len(matches) != 1:
            raise ValueError("An opening changed or has ambiguous matches in the edited plate.")
        mapping.append(matches[0])
    if len(set(mapping)) != len(mapping):
        raise ValueError("More than one opening matched the same opening in the edited plate.")
    return tuple(mapping)


@dataclass(frozen=True, slots=True)
class Result:
    child: core.Body
    study: Study
    side: Side
    affected: tuple[int, ...]
    delta_mm3: float
    opening_map: tuple[int, ...]


def move(body, study, name, offset, reader, cancel):
    """Build from the source B-rep and verify the result independently after STEP reimport."""
    try:
        part._cancelled(cancel)
        stock = validated(body, study)
        side = select(sides(body, study, stock), name)
        side.span_after(offset)
        bounds = list(body.mesh["bounds"])
        bounds[side.axis + (3 if side.sign > 0 else 0)] += side.sign * offset
        size = tuple(bounds[i+3]-bounds[i] for i in range(3))
        plate_stock._disjoint(study.choices, bounds, size, stock.axis)
        walls = {face for c in study.choices for face in c.hole.faces}
        neighbors = tuple(i for i, f in enumerate(body.mesh["faces"])
                          if i not in walls and abs(f["normal"][side.axis]) <= _EPS)
        core.require(len(neighbors) == 4 and side.index not in neighbors,
                     "The side does not have four neighboring surfaces.")
        request = dict(source=body.key, offset=offset,
                       face=dict(area=side.area, bounds=side.bounds, normal=side.normal))
        child = plate_edit._rebuild(body, request, reader, cancel)
        updated = simulate(child, study.library)
        changed = validated(child, updated)
        delta = child.mesh["volume"] - body.mesh["volume"]
        if (changed.axis != stock.axis or child.key == body.key or updated.geometry == study.geometry
                or math.dist(child.mesh["bounds"], bounds) > _EPS or delta*offset <= 0
                or not math.isclose(delta, side.area*offset, rel_tol=1e-8, abs_tol=_EPS)):
            raise ValueError("Cannot verify the new plate bounds or volume.")
        select(sides(child, updated, changed), name)
        mapping = _opening_map(study, updated)
        part._cancelled(cancel)
        return Result(child, updated, side, (side.index, *neighbors), delta, mapping)
    except part.PartError as exc:
        raise ValueError(exc.message) from None
    except (OSError, AttributeError, ArithmeticError, IndexError, KeyError, TypeError, RecursionError):
        raise ValueError("Cannot verify this side on the active plate.") from None

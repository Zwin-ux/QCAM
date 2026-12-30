"""Recognize simple obrounds from the original STEP reader's indexed faces.

Use triangle boundaries for adjacency only. Accept two rectangular walls and
two entire half cylinders connecting the same opposing pair of planar faces.
Split, chamfered, ambiguous and interrupted walls stay outside this scope.
"""
from collections import Counter, defaultdict
from dataclasses import dataclass
import math

from .openings import Opening, _unit
from .setup_project import Body, SOURCES, digest

EPS = 1e-5


@dataclass(frozen=True, slots=True)
class Slot(Opening):
    direction: tuple[float, ...]
    span: float


def _adjacency(mesh):
    # STEP triangulations own separate vertex indices per face. Match edges by
    # both endpoints, retaining the unrounded coordinates for all measurements.
    triangles, xyz = mesh["triangles"], mesh["vertices"]
    registry = defaultdict(list)
    links = [defaultdict(list) for _ in mesh["faces"]]
    for i, face in enumerate(mesh["faces"]):
        counts = Counter()
        for j in range(face["start"], face["start"] + face["count"], 3):
            a, b, c = triangles[j:j + 3]
            for u, v in ((a, b), (b, c), (c, a)):
                counts[(u, v) if u < v else (v, u)] += 1
        for edge, n in counts.items():
            if n == 2:
                continue
            if n != 1:
                links[i][None] = []
                continue
            points = tuple(tuple(xyz[3*k:3*k+3]) for k in edge)
            key = tuple(sorted(tuple(round(x, 6) for x in p) for p in points))
            registry[key].append((i, points))
    for key, pairs in registry.items():
        if len(pairs) != 2 or pairs[0][0] == pairs[1][0] or key[0] == key[1]:
            for i, _ in pairs:
                links[i][None] = []
            continue
        (i, first), (j, second) = pairs
        links[i][j].append(first)
        links[j][i].append(second)
    return links


def _delta(p, q):
    return tuple(x - y for x, y in zip(p, q))


def _dot(p, q):
    return sum(x*y for x, y in zip(p, q))


def _shift(p, v, distance):
    return tuple(x + distance*y for x, y in zip(p, v))


def _midpoint(p, q):
    return tuple((x + y)/2 for x, y in zip(p, q))


def _area(face, expected):
    return math.isclose(face["area"], expected, abs_tol=EPS, rel_tol=1e-7)


def _match(faces, links, walls, caps, skins):
    if any("extent" in faces[i] for i in walls + caps + skins):
        return
    if any(set(links[i]) != set(walls + skins) for i in caps):
        return
    if any(not _unit(faces[i].get("normal")) for i in walls + skins):
        return
    a, b = walls
    top, bottom = skins
    axis = tuple(faces[top]["normal"])
    if max(axis, key=abs) < 0:
        top, bottom = bottom, top
        axis = tuple(faces[top]["normal"])
    inward = faces[a]["normal"]
    if (abs(_dot(axis, inward)) > 1e-8 or _dot(axis, faces[bottom]["normal"]) > -1 + 1e-9
            or _dot(inward, faces[b]["normal"]) > -1 + 1e-9):
        return

    # Each end of a rectangular wall has one corner on each opening plane.
    points = {}
    for side in walls:
        for cap in caps:
            ends = set(links[side][cap][0])
            for plane in (top, bottom):
                common = ends.intersection(links[side][plane][0])
                if len(common) != 1:
                    return
                points[side, cap, plane] = common.pop()

    p, q = (points[a, cap, top] for cap in caps)
    span = math.dist(p, q)
    depth = _dot(_delta(p, points[a, caps[0], bottom]), axis)
    width = 2 * faces[caps[0]]["radius"]
    if min(span, depth, width) <= EPS:
        return
    direction = tuple(x / span for x in _delta(q, p))
    if (abs(_dot(direction, axis)) > 1e-8 or abs(_dot(direction, inward)) > 1e-8
            or not all(_area(faces[i], span * depth) for i in walls)):
        return

    for sign, cap in zip((-1, 1), caps):
        face = faces[cap]
        if (not _unit(face.get("axis")) or abs(_dot(face["axis"], axis)) < 1 - 1e-9
                or abs(2 * face["radius"] - width) > EPS
                or not _area(face, math.pi * width/2 * depth)):
            return
        for side in walls:
            if math.dist(_shift(points[side, cap, bottom], axis, depth),
                         points[side, cap, top]) > EPS:
                return
        for plane in (top, bottom):
            near = points[a, cap, plane]
            far = points[b, cap, plane]
            if math.dist(_shift(near, inward, width), far) > EPS:
                return
            center = _midpoint(near, far)
            # Check both rim arcs against the true radius and the outward
            # semicircle. Distinguish an opening from a convex protrusion.
            rim = links[cap][plane]
            if len(rim) < 3:
                return
            for edge in rim:
                for point in edge:
                    offset = _delta(point, center)
                    if (abs(_dot(offset, axis)) > EPS or sign * _dot(offset, direction) < -EPS
                            or abs(math.hypot(*offset) - width/2) > EPS):
                        return

    ids = tuple(sorted(walls + caps))
    center = _midpoint(p, points[b, caps[1], top])
    return Slot(f"slot:{ids[0]}", "Through slot", center, axis, width, depth,
                ids, "", direction, span)


def scan_slots(body: Body) -> tuple[Slot, ...]:
    """Find full-depth slots in one validated solid in the model coordinate frame."""
    mesh = body.mesh
    if ("components" in mesh or body.assembly_v2 or mesh.get("schema") != "qcam.part/1"
            or mesh.get("units") not in SOURCES or mesh.get("step_id") != digest(body.raw)
            or body.key != "step:" + mesh["step_id"]):
        raise ValueError("Open one verified STEP solid to inspect its slots.")
    faces = mesh["faces"]
    candidates = [i for i, f in enumerate(faces) if f["kind"] == "Plane" and f["count"] == 6]
    if len(candidates) < 2:
        return ()
    links = _adjacency(mesh)
    groups = defaultdict(list)
    for i in candidates:
        adjacent = links[i]
        if (None in adjacent or len(adjacent) != 4
                or any(len(edges) != 1 for edges in adjacent.values())):
            continue
        groups[tuple(sorted(adjacent))].append(i)

    claimed = {i for f in mesh["features"] for i in f["faces"]}
    slots = []
    for neighbors, pair in groups.items():
        if len(pair) != 2:
            continue
        caps = tuple(i for i in neighbors if faces[i]["kind"] == "Cylinder")
        skins = tuple(i for i in neighbors if faces[i]["kind"] == "Plane")
        if len(caps) != 2 or len(skins) != 2 or claimed.intersection((*pair, *caps)):
            continue
        slot = _match(faces, links, tuple(pair), caps, skins)
        if slot is not None:
            slots.append(slot)
    return tuple(sorted(slots, key=lambda s: s.faces))

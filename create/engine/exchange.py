"""Encode and inspect portable exchange files. All geometry is in millimetres."""

from bisect import bisect_left
from math import cos, sin, dist, fsum, isfinite, pi, sqrt
import struct

from portable import check_curvature
from schema import expected

FACET = struct.Struct("<12fH")


def _cross(a, b):
    x, y, z = a
    u, v, w = b
    return y * w - z * v, z * u - x * w, x * v - y * u


def _dot(a, b):
    return fsum(x * y for x, y in zip(a, b))


def _normal(a, b, c):
    v = _cross(tuple(y - x for x, y in zip(a, b)), tuple(y - x for x, y in zip(a, c)))
    length = sqrt(_dot(v, v))
    if not isfinite(length) or length == 0:
        raise ValueError("The mesh contains an invalid triangle.")
    return tuple(x / length for x in v)


def stl(faces, *, beta=False):
    label = b"QCAM Create" if beta else b"Create"
    data = bytearray((label + b"   /   units mm").ljust(80, b" ") + struct.pack("<I", len(faces)))
    for a, b, c in faces:
        data.extend(FACET.pack(*_normal(a, b, c), *a, *b, *c, 0))
    return bytes(data)


def _curved_perimeter(s):
    holes = s.get("bolt_count", 4) * s["hole_diameter"]
    arcs = s.get("diameter", 0) + s.get("bore_diameter", 0)
    arcs += 2 * s.get("corner_radius", 0) + s.get("slot_width", 0)
    return pi * (arcs + holes)


def _landmarks(s):
    """Independent tangent points fixed by the drawing, on every relevant face."""
    t, d = s["thickness"], s["hole_diameter"]

    def circle(x, y, diameter, upright=False):
        r = diameter / 2
        for a, b in ((x + r, y), (x - r, y), (x, y + r), (x, y - r)):
            for z in (0.0, t):
                yield (a, z, b) if upright else (a, b, z)

    if s["kind"] == "flange":
        yield from circle(0.0, 0.0, s["diameter"])
        if s["bore_diameter"]:
            yield from circle(0.0, 0.0, s["bore_diameter"])
        radius = s["bolt_circle"] / 2
        for i in range(s["bolt_count"]):
            angle = 2 * pi * i / s["bolt_count"]
            yield from circle(radius * cos(angle), radius * sin(angle), d)
        return

    x, width = s["length"] / 2, s["width"]
    for sign in (-1, 1):
        a = sign * (x - s["inset_x"])
        if s["kind"] == "angle":
            for b, c in ((0, 0), (width, 0), (width, t), (t, t), (t, s["height"]), (0, s["height"])):
                yield sign * x, b, c
            if d:
                yield from circle(a, (width + t) / 2, d)
                yield from circle(a, (s["height"] + t) / 2, d, upright=True)
        else:
            r, y = s["corner_radius"], width / 2
            for side in (-1, 1):
                for z in (0.0, t):
                    yield sign * x, side * (y - r), z
                    yield sign * (x - r), side * y, z
                    if s["slot_length"]:
                        u, v = s["slot_length"] / 2, s["slot_width"] / 2
                        yield sign * u, 0.0, z
                        yield sign * (u - v), side * v, z
                if d:
                    yield from circle(a, side * (y - s["inset_y"]), d)


def _check_landmarks(points, spec):
    # A shifted hole pattern can preserve volume, bounding box and triangle count.
    # The portable tessellator keeps each tangent at an actual float32 vertex.
    ordered = sorted(points)
    eps = 3.2e-5
    for wanted in set(_landmarks(spec)):
        i = bisect_left(ordered, (wanted[0] - eps,))
        while i < len(ordered) and ordered[i][0] <= wanted[0] + eps:
            if dist(wanted, ordered[i]) <= eps:
                break
            i += 1
        else:
            raise ValueError("STL feature locations disagree with the dimensional drawing.")


def check_stl(data, spec):
    """Read the actual float32 file back. Verify a connected, consistently wound shell."""
    if len(data) < 84:
        raise ValueError("Missing STL header.")
    (count,) = struct.unpack_from("<I", data, 80)
    if not 4 <= count <= 100000 or len(data) != 84 + count * FACET.size:
        raise ValueError("STL size and triangle count disagree.")
    volume = []
    edges = {}
    pairs = [[] for _ in range(count)]
    points = set()
    curved_perimeter = _curved_perimeter(spec)
    planes = bytearray(count) if curved_perimeter else None
    upright = spec["kind"] == "angle"
    for index, record in enumerate(FACET.iter_unpack(memoryview(data)[84:])):
        a, b, c = record[3:6], record[6:9], record[9:12]
        if not all(map(isfinite, record)):
            raise ValueError("Non-finite data in STL file.")
        if record[12] or dist(record[:3], _normal(a, b, c)) > 1e-6:
            raise ValueError("Invalid triangle orientation.")
        points.update((a, b, c))
        volume.append(_dot(a, _cross(b, c)) / 6)
        if planes is not None:
            planes[index] = (4 if a[2] == b[2] == c[2] else 0) | (
                2 if upright and a[1] == b[1] == c[1] else 0
            )
        for edge in ((a, b), (b, c), (c, a)):
            if edge in edges:
                raise ValueError("Duplicate triangle edge.")
            edges[edge] = index
    rims = []
    for (a, b), index in edges.items():
        other = edges.get((b, a))
        if other is None:
            raise ValueError("Open triangle edge.")
        pairs[index].append(other)
        if planes is not None:
            boundary = planes[index] & ~planes[other]
            if boundary:
                rims.append((2 if boundary == 4 else 1, a, b))
    seen, pending = set(), [0]
    while pending:
        index = pending.pop()
        if index not in seen:
            seen.add(index)
            pending.extend(pairs[index])
    # Each through feature adds a handle to the single shell.
    handles = spec.get("bolt_count", 4) if spec["hole_diameter"] else 0
    handles += bool(spec.get("bore_diameter")) + bool(spec.get("slot_length"))
    if len(seen) != count or len(points) - len(edges) // 2 + count != 2 - 2 * handles:
        raise ValueError("Unexpected number of connected surfaces or openings.")
    _check_landmarks(points, spec)
    box = [fn(axis) for fn in (min, max) for axis in zip(*points)]
    ideal = expected(spec)
    if max(abs(x - y) for x, y in zip(box, ideal["bounds_mm"])) > 3.2e-5:
        raise ValueError("STL dimensions disagree with the requested part.")
    # Upper bound on faceting loss, plus coordinate quantization at the 500 mm envelope.
    faces_area = sum((box[i + 3] - box[i]) * (box[j + 3] - box[j]) for i, j in ((0, 1), (1, 2), (2, 0)))
    bound = 0.025 * curved_perimeter * spec["thickness"] + 0.0001 * faces_area
    size = fsum(volume)
    if size <= 0 or abs(size - ideal["volume_mm3"]) > bound:
        raise ValueError("The STL volume is outside the faceting allowance.")
    if planes is not None:
        check_curvature(spec, rims)
    return {
        "triangles": count,
        "vertices": len(points),
        "shells": 1,
        "through_features": handles,
        "bounds_mm": box,
        "volume_mm3": size,
        "volume_error_limit_mm3": bound,
        "closed_edges": True,
        "outward": True,
    }

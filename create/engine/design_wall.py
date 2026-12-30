"""Conservative signed-U guards for vertical walls in the reopened STEP solid.

A small separation along a section is an upper bound on distance to the wall.
Near a tangent the latter can approach zero quadratically. Solve for distance
in XY first and limit the solutions to the bounds of the trimmed face.
"""

import math


def _require(condition):
    if not condition:
        raise ValueError("Couldn’t check distance to the section walls.")


def _strip(window, at, slope, lo, hi):
    """Clip U to lo <= at + slope * U <= hi, allowing either direction."""
    a, b = window
    if not slope:
        return window if lo <= at <= hi else ()
    c, d = sorted(((lo - at) / slope, (hi - at) / slope))
    a, b = max(a, c), min(b, d)
    return (a, b) if a <= b else ()


def _ring(window, x, y, direction, radius, gap):
    """Intersection with a cylindrical wall thickened on each side."""
    dx, dy = direction
    _require(math.isfinite(radius) and radius > 0)
    norm = math.hypot(dx, dy)
    closest = (dx * x + dy * y) / (norm * norm)
    offset = abs(dx * y - dy * x) / norm
    outer = radius + gap
    if offset > outer:
        return []
    chord = math.sqrt((outer - offset) * (outer + offset)) / norm
    left, right = max(window[0], closest - chord), min(window[1], closest + chord)
    if right < left:
        return []
    inner = radius - gap
    if offset >= inner:
        return [(left, right)]
    hole = math.sqrt((inner - offset) * (inner + offset)) / norm
    return [
        (a, b) for a, b in ((left, min(right, closest - hole)), (max(left, closest + hole), right)) if a <= b
    ]


def _trim(face, window, center, direction, gap):
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib

    box = Bnd_Box()
    BRepBndLib.AddOptimal_s(face, box, False, False)
    _require(not box.IsVoid() and not box.IsOpen())
    limits = box.Get()
    _require(all(math.isfinite(x) for x in limits))
    for i in (0, 1):
        window = _strip(window, center[i], direction[i], limits[i] - gap, limits[i + 3] + gap)
        if not window:
            break
    return window


def _merge(intervals):
    merged = []
    for a, b in sorted(intervals):
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(b, merged[-1][1])
        else:
            merged.append([a, b])
    return merged


def intervals(solid, plane, center, direction, window, guard):
    """Support Z extrusions only. A genuinely coplanar wall invalidates the slice."""
    from OCP.BRep import BRep_Tool
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.GeomAbs import GeomAbs_Cylinder, GeomAbs_Plane
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    # Include a numerical margin far below the minimum measurement guard.
    gap = guard + 2e-9
    window = (window[0] - 2 * gap, window[1] + 2 * gap)
    cx, cy = center
    dx, dy = direction
    hits = []
    faces = TopExp_Explorer(solid, TopAbs_FACE)
    while faces.More():
        face = TopoDS.Face_s(faces.Current())
        faces.Next()
        surface = BRepAdaptor_Surface(face)
        if surface.GetType() == GeomAbs_Plane:
            base = surface.Plane()
            normal = base.Axis().Direction()
            if math.hypot(normal.X(), normal.Y()) < 1e-12:
                continue
            _require(abs(normal.Z()) < 1e-12)
            if plane.Axis().Direction().IsParallel(normal, 1e-10):
                tolerance = BRep_Tool.Tolerance_s(face)
                _require(math.isfinite(tolerance) and tolerance >= 0)
                _require(plane.Distance(base.Location()) > max(1e-7, tolerance) * 2)
            location = base.Location()
            at = (cx - location.X()) * normal.X() + (cy - location.Y()) * normal.Y()
            slope = dx * normal.X() + dy * normal.Y()
            limits = _strip(window, at, slope, -gap, gap)
            candidates = [limits] if limits else []
        elif surface.GetType() == GeomAbs_Cylinder:
            cylinder = surface.Cylinder()
            axis = cylinder.Axis().Direction()
            _require(math.hypot(axis.X(), axis.Y()) < 1e-12)
            p = cylinder.Location()
            candidates = _ring(window, p.X() - cx, p.Y() - cy, direction, cylinder.Radius(), gap)
        else:
            raise ValueError("Unsupported seat wall surface.")
        for interval in candidates:
            hit = _trim(face, interval, center, direction, gap)
            if hit:
                hits.append(hit)
    return _merge(hits)

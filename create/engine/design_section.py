"""Vertical sections of the reopened solid in a signed radial coordinate and model Z.

Manual features are extruded along Z. A supported plane therefore has straight
horizontal or vertical edges. Curves, invalid faces and unresolved sections
leave the drawing unavailable. No outline is inferred from the design history.
"""

import math


FORMAT = "qcam.design.section/3"
MAX_RUNS = 512
MAX_BANDS = 128
_MAX_EDGES = 2048
_EPS = 1e-8
_ERROR = "Couldn’t resolve this seat section."


def _require(condition):
    if not condition:
        raise ValueError(_ERROR)


def _number(v):
    return type(v) in (int, float) and math.isfinite(v)


def _point(v):
    return type(v) is list and len(v) == 2 and all(_number(x) for x in v)


def radial(seat):
    """An obstruction witness takes precedence over the default +X plane."""
    sample = seat["witness"]
    if sample is None:
        return [1.0, 0.0]
    x, y, _ = sample["material_xyz_mm"]
    cx, cy = seat["nominal"]["center_xy_mm"]
    distance = math.hypot(x - cx, y - cy)
    _require(distance > 0 and math.isfinite(distance))
    dx, dy = (x - cx) / distance, (y - cy) / distance
    # Drop the roundoff from a nominally cardinal sample. Even 1500 mm
    # from the axis the cross-track adjustment stays below 2e-11 mm.
    if abs(dx) <= 1e-14:
        return [0.0, math.copysign(1.0, dy)]
    if abs(dy) <= 1e-14:
        return [math.copysign(1.0, dx), 0.0]
    return [dx, dy]


def witness(entry, center, direction):
    """Project the two exact sample locations only when they lie on this plane."""
    sample = entry["witness"]
    if not sample:
        return None
    x, y, z = sample["material_xyz_mm"]
    dx, dy = direction
    x, y = x - center[0], y - center[1]
    if abs(dx * y - dy * x) > 1e-9:
        return None
    return x * dx + y * dy, sample["cavity_xyz_mm"][2], z


def agrees(section, entry):
    """A valid area and box alone cannot distinguish a cap from a lifted floor.

    Compare only overlap inside the verified radial band. A section can miss
    off-plane overhead. It must agree with an in-plane witness, when present.
    This is a consistency check, not proof of a section's provenance.
    """
    if section is None or entry["status"] == "unknown":
        return True
    n = entry["nominal"]
    g = entry["guard_mm"]
    inner = n["inner_radius_mm"] + g
    outer = n["outer_radius_mm"] - g
    bottom = n["floor_z_mm"] + g
    top = math.inf if entry["status"] == "open" else n["mouth_z_mm"] - g
    sample = witness(entry, section["center_xy_mm"], section["unit_xy"])
    found = False
    for z0, z1, points in section["bands"]:
        check = min(top, z1) - max(bottom, z0) > _EPS
        for a, b in zip(points[::2], points[1::2]):
            if check and (min(b, outer) - max(a, inner) > _EPS or min(b, -inner) - max(a, -outer) > _EPS):
                return False
            if sample is None:
                continue
            u, air, solid = sample
            if a - _EPS <= u <= b + _EPS:
                if z0 - _EPS <= air <= z1 + _EPS:
                    return False
                if z0 - _EPS <= solid <= z1 + _EPS:
                    found = True
    return sample is None or found


def _limits(receipt, center, direction):
    _require(_point(center) and _point(direction))
    _require(abs(math.hypot(*direction) - 1.0) < 1e-12)
    x, y = center
    dx, dy = direction
    x0, y0, z0, x1, y1, z1 = receipt["geometry"]["bounds_mm"]
    horizontal = [(u - x) * dx + (v - y) * dy for u in (x0, x1) for v in (y0, y1)]
    return min(horizontal), z0, max(horizontal), z1


def _bands(edges):
    """Sweep the section edge set. Repeated edges cancel at shared faces."""
    events = {}
    for left, right in edges:
        a, b = left
        c, d = right
        if abs(b - d) <= _EPS:
            _require(abs(a - c) > _EPS)
            continue
        _require(abs(a - c) <= _EPS)
        u = (a + c) / 2
        for z in (b, d):
            events.setdefault(z, []).append(u)
    _require(1 < len(events) <= _MAX_EDGES)
    active = set()
    bands = []
    count = 0
    # Exact shared heights form one event. A narrow gap cannot be rounded to solid.
    prev = None
    for z in sorted(events):
        if prev is not None:
            _require(z - prev > _EPS)
            if active:
                xs = sorted(active)
                _require(len(xs) % 2 == 0)
                if bands and bands[-1][1] == prev and bands[-1][2] == xs:
                    bands[-1][1] = z
                else:
                    count += len(xs) // 2
                    _require(len(bands) < MAX_BANDS and count <= MAX_RUNS)
                    bands.append([prev, z, xs])
        prev = z
        for u in events[z]:
            if u in active:
                active.remove(u)
            else:
                active.add(u)
    _require(not active and bands)
    return bands


def _area(bands, limits):
    _require(type(bands) is list and 1 <= len(bands) <= MAX_BANDS)
    left, low, right, high = limits
    last = low - 1e-7
    parts = []
    for band in bands:
        _require(type(band) is list and len(band) == 3)
        z0, z1, xs = band
        _require(_number(z0) and _number(z1) and last <= z0 < z1 <= high + 1e-7 and z1 - z0 > _EPS)
        if parts:
            _require(last == z0 or z0 - last > _EPS)
        _require(type(xs) is list and 0 < len(xs) <= 2 * (MAX_RUNS - len(parts)) and len(xs) % 2 == 0)
        _require(all(_number(x) and left - 1e-7 <= x <= right + 1e-7 for x in xs))
        _require(all(b - a > _EPS for a, b in zip(xs, xs[1:])))
        parts.extend((b - a) * (z1 - z0) for a, b in zip(xs[::2], xs[1::2]))
        last = z1
    return math.fsum(parts)


def validate(section, receipt, center, direction):
    """Bind a bounded set of material intervals to this exact STEP and plane."""
    _require(
        type(section) is dict
        and set(section)
        == {
            "format",
            "plan",
            "step",
            "center_xy_mm",
            "unit_xy",
            "bands",
            "area_mm2",
            "contacts_mm",
            "guard_mm",
            "walls_mm",
        }
    )
    _require(section["format"] == FORMAT)
    _require(section["plan"] == receipt["plan"] and section["step"] == receipt["step"])
    _require(_point(section["center_xy_mm"]) and section["center_xy_mm"] == center)
    _require(_point(section["unit_xy"]) and section["unit_xy"] == direction)
    limits = _limits(receipt, center, direction)
    area = _area(section["bands"], limits)
    actual = section["area_mm2"]
    _require(_number(actual) and actual > 0 and math.isclose(actual, area, abs_tol=1e-7, rel_tol=1e-9))
    cx, cy = center
    dx, dy = direction
    x0, y0, _, x1, y1, _ = receipt["geometry"]["bounds_mm"]
    guard = section["guard_mm"]
    _require(_number(guard) and 2e-6 <= guard <= 1e-3)
    walls = section["walls_mm"]
    _require(type(walls) is list and len(walls) <= _MAX_EDGES)
    last = -math.inf
    for interval in walls:
        _require(_point(interval))
        lo, hi = interval
        _require(last < lo <= hi and limits[0] - 3 * guard <= lo and hi <= limits[2] + 3 * guard)
        last = hi
    touches = section["contacts_mm"]
    _require(type(touches) is list and len(touches) <= _MAX_EDGES)
    _require(all(_number(u) for u in touches) and touches == sorted(set(touches)))
    edges = {u for _, _, xs in section["bands"] for u in xs}
    _require(edges.isdisjoint(touches))
    for u in edges.union(touches):
        _require(x0 - 1e-7 <= cx + dx * u <= x1 + 1e-7 and y0 - 1e-7 <= cy + dy * u <= y1 + 1e-7)
    return section


def _only_width(xs, other):
    """Length inside the first set only. Sum the actual gaps, not a subtraction of totals."""
    j = 0
    gaps = []
    for start, end in zip(xs[::2], xs[1::2]):
        while j < len(other) and other[j + 1] <= start:
            j += 2
        while j < len(other) and other[j] < end:
            if other[j] > start:
                gaps.append(other[j] - start)
            start = max(start, other[j + 1])
            if start >= end:
                break
            j += 2
        if end > start:
            gaps.append(end - start)
    return math.fsum(gaps)


def differences(before, after):
    """Removed and added areas in a single common section, in square mm."""
    if before is None or after is None:
        return None
    _require(before["unit_xy"] == after["unit_xy"] and before["center_xy_mm"] == after["center_xy_mm"])
    left, right = before["bands"], after["bands"]
    heights = sorted(set(z for rows in (left, right) for lo, hi, _ in rows for z in (lo, hi)))
    i = j = 0
    removed, added = [], []
    for low, high in zip(heights, heights[1:]):
        while i < len(left) and left[i][1] <= low:
            i += 1
        while j < len(right) and right[j][1] <= low:
            j += 1
        a = left[i][2] if i < len(left) and left[i][0] <= low else ()
        b = right[j][2] if j < len(right) and right[j][0] <= low else ()
        removed.append((high - low) * _only_width(a, b))
        added.append((high - low) * _only_width(b, a))
    return math.fsum(removed), math.fsum(added)


def _intersect(solid, receipt, center, direction, guard):
    import design_wall
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.BRepGProp import BRepGProp
    from OCP.GeomAbs import GeomAbs_Line
    from OCP.GProp import GProp_GProps
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS
    from OCP.gp import gp_Ax3, gp_Dir, gp_Pln, gp_Pnt

    left, low, right, high = _limits(receipt, center, direction)
    cx, cy = center
    dx, dy = direction
    axes = gp_Ax3(gp_Pnt(cx, cy, 0), gp_Dir(dy, -dx, 0), gp_Dir(dx, dy, 0))
    plane = gp_Pln(axes)
    walls = design_wall.intervals(solid, plane, center, direction, (left, right), guard)
    face = BRepBuilderAPI_MakeFace(plane, left - 1, right + 1, low - 1, high + 1).Face()
    import design_solid

    shape = design_solid._probe_boolean(solid, face)
    _require(not shape.IsNull() and BRepCheck_Analyzer(shape).IsValid())
    # A free tangent edge is contact, not the boundary of a material region.
    # Never let two contacts turn into an apparent strip of solid.
    _require(not TopExp_Explorer(shape, TopAbs_EDGE, TopAbs_FACE).More())
    props = GProp_GProps()
    BRepGProp.SurfaceProperties_s(shape, props)
    area = props.Mass()
    _require(math.isfinite(area) and area > 0)

    def project(point):
        x, y = point.X() - cx, point.Y() - cy
        _require(abs(x * dy - y * dx) < 1e-7)
        return x * dx + y * dy, point.Z()

    edges = []
    scan = TopExp_Explorer(shape, TopAbs_EDGE)
    while scan.More():
        curve = BRepAdaptor_Curve(TopoDS.Edge_s(scan.Current()))
        _require(curve.GetType() == GeomAbs_Line and len(edges) < _MAX_EDGES)
        a, b = (project(curve.Value(param)) for param in (curve.FirstParameter(), curve.LastParameter()))
        edges.append((a, b))
        scan.Next()
    bands = _bands(edges)
    # Shared vertical edges cancel in the area sweep. A tangent cylinder
    # still touches the solid there, so retain these U values for probing.
    vertical = {(a + c) / 2 for (a, b), (c, d) in edges if abs(b - d) > _EPS}
    exposed = {u for _, _, xs in bands for u in xs}
    return dict(
        format=FORMAT,
        plan=receipt["plan"],
        step=receipt["step"],
        center_xy_mm=list(center),
        unit_xy=list(direction),
        bands=bands,
        contacts_mm=sorted(vertical - exposed),
        walls_mm=walls,
        guard_mm=guard,
        area_mm2=area,
    )


def cut(model_and_receipt, center, direction, *, guard=2e-6):
    """Use the same worker-owned solid and receipt as the material comparison."""
    from OCP.Standard import Standard_Failure

    solid, receipt = model_and_receipt
    try:
        _require(_number(guard) and 2e-6 <= guard <= 1e-3)
        section = _intersect(solid, receipt, center, direction, guard)
        return validate(section, receipt, center, direction)
    except (Standard_Failure, ValueError, RuntimeError, ArithmeticError):
        # Unresolved sections never replace a valid seat assessment.
        return None

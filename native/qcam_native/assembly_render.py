"""Static fixture drawing helpers. Scene vertices are already in part millimetres."""
from dataclasses import dataclass
from itertools import product
from math import isfinite

from .qt_compat import Qt, QtGui as G


@dataclass(frozen=True)
class Solid:
    id: str
    xyz: tuple
    triangles: tuple
    edges: tuple
    bounds: tuple


def snapshot(scene):
    """Validate before replacing an existing render. Hidden members count toward limits."""
    solids, names, total = [], set(), 0
    for item in scene:
        mesh = item.mesh
        if (not isinstance(item.id, str) or not item.id or item.id in names or
                type(item.visible) is not bool or len(names) >= 8):
            raise ValueError("Invalid instance")
        names.add(item.id)
        total += len(mesh.triangles)
        if total > 540000 or not mesh.triangles or len(mesh.triangles) % 3:
            raise ValueError("Invalid triangle budget")
        if not item.visible:
            continue
        vertices = tuple(mesh.vertices)
        triangles, edges = tuple(mesh.triangles), tuple(mesh.edges)
        if not vertices or len(vertices) % 3 or len(edges) % 2:
            raise ValueError("Invalid topology")
        if any(type(n) not in (int, float) or not isfinite(n) for n in vertices):
            raise ValueError("Invalid vertex")
        xyz = tuple(zip(*[iter(vertices)]*3))
        if any(type(i) is not int or not 0 <= i < len(xyz) for seq in (triangles, edges) for i in seq):
            raise ValueError("Invalid index")
        bounds = tuple(fn(vertices[i::3]) for fn in (min, max) for i in range(3))
        if bounds != tuple(mesh.bounds_mm) or any(bounds[i] >= bounds[i+3] for i in range(3)):
            raise ValueError("Inconsistent mesh bounds")
        solids.append(Solid(item.id, xyz, triangles, edges, bounds))
    return tuple(solids)


def union_bounds(part, scene, ghost):
    boxes = [part, *(s.bounds for s in scene + ghost)]
    bounds = tuple((min if i < 3 else max)(b[i] for b in boxes) for i in range(6))
    if not isfinite(sum(bounds[i+3]-bounds[i] for i in range(3))) or not all(
            isfinite(bounds[i]+bounds[i+3]) for i in range(3)):
        raise ValueError("Unrepresentable scene")
    return bounds


def wire(solid, project, bounds=False):
    path = G.QPainterPath()
    if bounds:
        corners = list(product(*zip(solid.bounds[:3], solid.bounds[3:])))
        pairs = ((corners[i], corners[i+bit]) for bit in (1,2,4) for i in range(8) if not i & bit)
    else:
        ids = iter(solid.edges)
        pairs = ((solid.xyz[a], solid.xyz[b]) for a, b in zip(ids, ids))
    for a, b in pairs:
        path.moveTo(project(a))
        path.lineTo(project(b))
    return path


def stroke(painter, path, style):
    ink, width, pattern = {
        "solid": ("#374950", 1.2, Qt.SolidLine),
        "selected": ("#006b5e", 2.4, Qt.SolidLine),
        "ghost": ("#735890", 1.5, Qt.DashLine),
        "bounds": ("#b6660f", 2.1, Qt.DotLine),
    }[style]
    pen = G.QPen(G.QColor(ink), width)
    pen.setStyle(pattern)
    painter.strokePath(path, pen)

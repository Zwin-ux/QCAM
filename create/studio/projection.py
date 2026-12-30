"""Orthographic triangle fills for the desktop viewport's Python fallback."""

from dataclasses import dataclass
from functools import lru_cache
import math
from operator import itemgetter
from typing import Any

import portable
from schema import validate

Point2 = portable.Point2
Point3 = portable.Point3
RGB = tuple[int, int, int]
ScreenTriangle = tuple[Point2, Point2, Point2]
Fill = tuple[RGB, ScreenTriangle]


def _dot(a: Point3, b: Point3) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _unit(vector: Point3) -> Point3:
    length = math.sqrt(_dot(vector, vector))
    return vector[0] / length, vector[1] / length, vector[2] / length


@dataclass(frozen=True)
class _Mesh:
    vertices: tuple[Point3, ...]
    faces: tuple[tuple[int, int, int, Point3], ...]


@lru_cache(maxsize=4)
def _mesh(parameters: tuple[tuple[str, Any], ...], stock=None) -> _Mesh:
    vertices: dict[Point3, int] = {}
    faces = []
    if stock is None:
        triangles = portable.triangles(dict(parameters))
    else:
        from studio import stockmesh

        triangles = stockmesh.triangles(dict(parameters), *stock)
    for a, b, c in triangles:
        ux, uy, uz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
        vx, vy, vz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
        normal = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
        if normal == (0.0, 0.0, 0.0):
            continue
        ia = vertices.setdefault(a, len(vertices))
        ib = vertices.setdefault(b, len(vertices))
        ic = vertices.setdefault(c, len(vertices))
        faces.append((ia, ib, ic, _unit(normal)))
    if not faces:
        raise ValueError("Projection requires a nonempty mesh.")
    return _Mesh(tuple(vertices), tuple(faces))


@dataclass(frozen=True)
class _View:
    mesh: _Mesh
    points: list[Point3]
    axes: tuple[Point3, Point3, Point3]
    target: Point3
    span: float
    scale: float


def _view(
    spec: dict[str, Any],
    width: int,
    height: int,
    azimuth: float,
    elevation: float,
    zoom: float,
    pan: Point2,
    stock=None,
) -> _View:
    pan_x, pan_y = pan
    if not all(map(math.isfinite, (width, height, azimuth, elevation, zoom, pan_x, pan_y))):
        raise ValueError("Viewport and camera values must be finite.")
    if min(width, height, zoom) <= 0:
        raise ValueError("Viewport dimensions and zoom must be positive.")
    if spec.get("units", "mm") != "mm":
        raise ValueError("The viewport requires dimensions in millimetres.")
    mesh = _mesh(tuple(sorted(validate(spec).items())), stock)

    az = math.radians(azimuth % 360)
    el = math.radians(elevation % 360)
    sin_a, cos_a = math.sin(az), math.cos(az)
    sin_e, cos_e = math.sin(el), math.cos(el)
    right = -sin_a, cos_a, 0.0
    up = -cos_a * sin_e, -sin_a * sin_e, cos_e
    toward = cos_a * cos_e, sin_a * cos_e, sin_e
    points = [(_dot(p, right), _dot(p, up), _dot(p, toward)) for p in mesh.vertices]
    xs, ys, depths = zip(*points)
    xmin, xmax = min(xs), max(xs)
    ymin, ymax = min(ys), max(ys)
    span = max(xmax - xmin, (ymax - ymin) * (width / height)) / (0.8 * zoom)
    if not math.isfinite(span) or span <= 0:
        raise ValueError("Viewport scale is outside the supported range.")
    scale = width / span
    if not math.isfinite(scale) or scale <= 0:
        raise ValueError("Viewport scale is outside the supported range.")
    target = (
        (xmin + xmax) / 2 - pan_x / scale,
        (ymin + ymax) / 2 + pan_y / scale,
        (min(depths) + max(depths)) / 2,
    )
    if not all(map(math.isfinite, target)):
        raise ValueError("Viewport pan is outside the supported range.")
    return _View(mesh, points, (right, up, toward), target, span, scale)


def frame(
    spec: dict[str, Any],
    width: int,
    height: int,
    azimuth: float,
    elevation: float,
    zoom: float = 1.0,
    pan: Point2 = (0.0, 0.0),
) -> tuple[Point3, float]:
    """Return the model-space camera target and width span in millimetres.

    The model fits within 80 percent of the canvas at unit zoom. Pan shifts the
    image right and down in pixels. Azimuth runs from +X toward +Y. Positive
    elevation raises the camera toward +Z.
    """
    view = _view(spec, width, height, azimuth, elevation, zoom, pan)
    right, up, toward = view.axes
    x, y, z = view.target
    target = (
        x * right[0] + y * up[0] + z * toward[0],
        x * right[1] + y * up[1] + z * toward[1],
        x * right[2] + y * up[2] + z * toward[2],
    )
    if not all(map(math.isfinite, target)):
        raise ValueError("Viewport pan is outside the supported range.")
    return target, view.span


_KEY = _unit((-0.47, 0.55, 0.70))
_FILL = _unit((0.72, 0.16, 0.55))
_HALF = _unit((_KEY[0], _KEY[1], _KEY[2] + 1.0))


def _silver(normal: Point3) -> RGB:
    light = 0.26 + 0.48 * max(0.0, _dot(normal, _KEY)) + 0.18 * max(0.0, _dot(normal, _FILL))
    highlight = 0.12 * max(0.0, _dot(normal, _HALF)) ** 14
    tone = round(131 + 101 * min(1.0, light + highlight))
    return tone, tone + 3, tone + 7


def project(
    spec: dict[str, Any],
    width: int,
    height: int,
    azimuth: float,
    elevation: float,
    zoom: float = 1.0,
    pan: Point2 = (0.0, 0.0),
    *,
    stock=None,
) -> list[Fill]:
    """Return RGB triangle fills in painter order with canvas Y pointing down."""
    view = _view(spec, width, height, azimuth, elevation, zoom, pan, stock)
    right, up, toward = view.axes
    tx, ty, _ = view.target
    scale = view.scale
    pixels = [(width / 2 + (x - tx) * scale, height / 2 - (y - ty) * scale) for x, y, _ in view.points]
    draws = []
    cover = []
    colors: dict[Point3, RGB] = {}
    cap_z = None
    if spec["kind"] in ("plate", "flange") and abs(toward[2]) > 1e-10:
        extent = max if toward[2] > 0 else min
        cap_z = extent(point[2] for point in view.mesh.vertices)
    for i, j, k, normal in view.mesh.faces:
        facing = _dot(normal, toward)
        if facing <= 1e-10:
            continue
        a, b, c = pixels[i], pixels[j], pixels[k]
        area = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
        if area == 0.0 or not math.isfinite(area):
            continue
        color = colors.get(normal)
        if color is None:
            color = _silver((_dot(normal, right), _dot(normal, up), facing))
            colors[normal] = color
        if cap_z is not None and abs(normal[2]) == 1 and view.mesh.vertices[i][2] == cap_z:
            # The nearer cap geometrically masks recessed walls wherever its solid triangles cover the ray.
            cover.append((color, (a, b, c)))
            continue
        depth = view.points[i][2] + view.points[j][2] + view.points[k][2]
        draws.append((depth, color, (a, b, c)))
    draws.sort(key=itemgetter(0))
    return [(color, face) for _, color, face in draws] + cover

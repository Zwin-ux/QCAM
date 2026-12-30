"""Render the portable solid as a studio PNG using only the standard library."""

import math
import struct
import zlib
from array import array
from operator import itemgetter
from typing import Dict, Iterator, Sequence, Tuple


Vertex = Tuple[float, float, float]
Triangle = Tuple[Vertex, Vertex, Vertex]
Projection = Tuple[float, float, float]


def _dot(a: Vertex, b: Vertex) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _unit(v: Vertex) -> Vertex:
    length = math.sqrt(_dot(v, v))
    return v[0] / length, v[1] / length, v[2] / length


def _normal(triangle: Triangle) -> Vertex:
    a, b, c = triangle
    ux, uy, uz = (b[i] - a[i] for i in range(3))
    vx, vy, vz = (c[i] - a[i] for i in range(3))
    return _unit((uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx))


def _spans(points: Sequence[Projection]) -> Iterator[Tuple[int, int, int]]:
    """Yield half-open scanline spans for a triangle framed inside the canvas."""
    top, middle, bottom = sorted(points, key=itemgetter(1))
    if bottom[1] == top[1]:
        return
    long_slope = (bottom[0] - top[0]) / (bottom[1] - top[1])
    for start, end in ((top, middle), (middle, bottom)):
        if end[1] == start[1]:
            continue
        short_slope = (end[0] - start[0]) / (end[1] - start[1])
        first = math.ceil(start[1] - 0.5)
        stop = math.ceil(end[1] - 0.5)
        for row in range(first, stop):
            y = row + 0.5
            left = top[0] + (y - top[1]) * long_slope
            right = start[0] + (y - start[1]) * short_slope
            if left > right:
                left, right = right, left
            x0 = math.ceil(left - 0.5)
            x1 = math.ceil(right - 0.5)
            if x0 < x1:
                yield row, x0, x1


def _draw_triangle(
    points: Sequence[Projection],
    shades: Sequence[int],
    face: int,
    width: int,
    depth: array,
    faces: array,
    surface: bytearray,
) -> None:
    (ax, ay, az), (bx, by, bz), (cx, cy, cz) = points
    ux, uy, uz = bx - ax, by - ay, bz - az
    vx, vy, vz = cx - ax, cy - ay, cz - az
    determinant = ux * vy - vx * uy
    if determinant == 0.0:
        return
    dz_dx = (uz * vy - vz * uy) / determinant
    dz_dy = (ux * vz - vx * uz) / determinant
    sa, sb, sc = shades
    ds_dx = ((sb - sa) * vy - (sc - sa) * uy) / determinant
    ds_dy = (ux * (sc - sa) - vx * (sb - sa)) / determinant
    for row, x0, x1 in _spans(points):
        row_start = row * width
        offset_x, offset_y = x0 + 0.5 - ax, row + 0.5 - ay
        z = az + offset_y * dz_dy + offset_x * dz_dx
        samples = range(row_start + x0, row_start + x1)
        if sa == sb == sc:
            for index in samples:
                if z > depth[index]:
                    depth[index] = z
                    faces[index] = face
                    surface[index] = sa
                z += dz_dx
            continue
        shade = sa + offset_y * ds_dy + offset_x * ds_dx
        for index in samples:
            if z > depth[index]:
                depth[index] = z
                faces[index] = face
                surface[index] = round(shade)
            z += dz_dx
            shade += ds_dx


def _blur(mask: bytearray, width: int, height: int, radius: int) -> bytearray:
    """Apply a separable box blur with a transparent border."""
    stride = width + 2 * radius + 1
    span = 2 * radius + 1
    padded = bytearray(stride * height)
    for row in range(height):
        start = row * width
        line = row * stride
        padded[line + radius : line + radius + width] = mask[start : start + width]
        total = sum(padded[line : line + span])
        for x in range(width):
            mask[start + x] = total // span
            total += padded[line + x + span] - padded[line + x]
    vertical = bytearray(width * (height + 2 * radius + 1))
    vertical[radius * width : (radius + height) * width] = mask
    totals = [sum(vertical[x : span * width : width]) for x in range(width)]
    for row in range(height):
        start = row * width
        entering = start + span * width
        for x, total in enumerate(totals):
            mask[start + x] = total // span
            totals[x] += vertical[entering + x] - vertical[start + x]
    return mask


def _shadow_mask(
    triangles: Sequence[Triangle],
    normals: Sequence[Vertex],
    light: Vertex,
    ground: Dict[Vertex, Projection],
    cast: Dict[Vertex, Projection],
    width: int,
    height: int,
    radius: int,
) -> bytearray:
    contact = bytearray(width * height)
    shadow = bytearray(width * height)
    ink = b"\xff" * width
    for triangle, normal in zip(triangles, normals):
        if _dot(normal, light) > 0:
            for row, x0, x1 in _spans([cast[v] for v in triangle]):
                line = row * width
                shadow[line + x0 : line + x1] = ink[: x1 - x0]
        if all(v[2] == 0.0 for v in triangle):
            for row, x0, x1 in _spans([ground[v] for v in triangle]):
                line = row * width
                contact[line + x0 : line + x1] = ink[: x1 - x0]

    _blur(_blur(shadow, width, height, radius), width, height, radius)
    _blur(contact, width, height, max(1, radius // 2))
    return bytearray((29 * c + 25 * s) // 255 for c, s in zip(contact, shadow))


def _palettes() -> Dict[int, Tuple[bytes, ...]]:
    palettes = {}
    for shift in range(-5, 6):
        colors = []
        for shade in range(256):
            tone = min(1.0, max(0.0, (shade + shift) / 255))
            colors.append(bytes((round(49 + 181 * tone), round(63 + 174 * tone), round(81 + 164 * tone))))
        palettes[shift] = tuple(colors)
    return palettes


def _occlusion(
    depth: array,
    faces: array,
    camera_normals: Sequence[Vertex],
    width: int,
    height: int,
    scale: float,
) -> bytearray:
    """Estimate nearby surfaces blocking ambient light above the visible tangent plane."""
    low_width, low_height = (width + 1) // 2, (height + 1) // 2
    reduced_depth = array("f")
    reduced_faces = array(faces.typecode)
    for row in range(low_height):
        start = (4 * row + 1) * width * 2
        stop = start + width * 2
        reduced_depth.extend(depth[start + 1 : stop : 4])
        reduced_faces.extend(faces[start + 1 : stop : 4])

    result = bytearray(low_width * low_height)
    near = max(1, min(low_width, low_height) // 45)
    far = 2 * near
    # Probe two neighborhoods. World distances keep the shading stable across dimensions.
    probes = [
        (x, y, x * 2 / scale, y * 2 / scale, step * 2 / scale, weight)
        for step, weight in ((near, 0.62), (far, 0.38))
        for x, y in ((step, 0), (-step, 0), (0, step), (0, -step))
    ]
    for row in range(low_height):
        line = row * low_width
        for col in range(low_width):
            index = line + col
            face = reduced_faces[index]
            if not face:
                continue
            nx, ny, nz = camera_normals[face]
            z = reduced_depth[index]
            occlusion = 0.0
            for dx, dy, wx, wy, radius, weight in probes:
                if not (0 <= col + dx < low_width and 0 <= row + dy < low_height):
                    continue
                dz = reduced_depth[index + dy * low_width + dx] - z
                if abs(dz) > 2.5 * radius:
                    continue
                height_above_plane = nx * wx + ny * wy + nz * dz
                if height_above_plane > radius * 0.02:
                    occlusion += weight * height_above_plane * radius / (radius * radius + dz * dz)
            result[index] = min(49, round(47 * occlusion))
    return result


def _sample_mask(mask: bytearray, x: int, adjacent_x: int, row: int, adjacent_row: int) -> int:
    return (
        9 * mask[row + x]
        + 3 * mask[row + adjacent_x]
        + 3 * mask[adjacent_row + x]
        + mask[adjacent_row + adjacent_x]
        + 8
    ) // 16


def _pixels(
    surface: bytearray,
    shadow: bytearray,
    occlusion: bytearray,
    width: int,
    height: int,
    bounds: Tuple[int, int, int, int],
) -> bytes:
    palettes = _palettes()
    stride = 2 * width
    shadow_width = (width + 1) // 2
    shadow_height = (height + 1) // 2
    nearby_xs = [min(shadow_width - 1, max(0, x // 2 + (1 if x % 2 else -1))) for x in range(width)]
    raw = bytearray((width * 3 + 1) * height)
    x0, y0, x1, y1 = bounds
    for row in range(height):
        v = row / max(1, height - 1)
        palette = palettes[round(5 - 10 * v)]
        red, green, blue = round(250 - 10 * v), round(252 - 8 * v), round(254 - 5 * v)
        pixel = row * (width * 3 + 1) + 1
        raw[pixel : pixel + 3 * width] = bytes((red, green, blue)) * width
        if not y0 <= row < y1:
            continue
        background = tuple(bytes((red - s, green - s * 7 // 8, blue - s * 3 // 4)) for s in range(55))
        start = row * stride * 2
        shadow_y = row // 2
        shadow_line = shadow_y * shadow_width
        nearby_y = min(shadow_height - 1, max(0, shadow_y + (1 if row % 2 else -1)))
        nearby_line = nearby_y * shadow_width
        pixel += 3 * x0
        for x in range(x0, x1):
            i = start + 2 * x
            a, b, c, d = surface[i], surface[i + 1], surface[i + stride], surface[i + stride + 1]
            shadow_x = x // 2
            nearby_x = nearby_xs[x]
            ambient = 0
            if a or b or c or d:
                local = occlusion[shadow_line + shadow_x]
                if local:
                    ambient = _sample_mask(occlusion, shadow_x, nearby_x, shadow_line, nearby_line)
            if a and a == b == c == d:
                rgb = palette[a - ambient]
            elif a and b and c and d:
                rgb = palette[(a + b + c + d + 2) // 4 - ambient]
            else:
                local = shadow[shadow_line + shadow_x]
                # Interpolate the half-resolution shadow around its pixel centers.
                if 0 < local < 54:
                    local = _sample_mask(shadow, shadow_x, nearby_x, shadow_line, nearby_line)
                rgb = background[local]
                if a or b or c or d:
                    covered = (a > 0) + (b > 0) + (c > 0) + (d > 0)
                    material = palette[(a + b + c + d + covered // 2) // covered - ambient]
                    rgb = bytes(
                        (metal * covered + ground * (4 - covered) + 2) // 4
                        for metal, ground in zip(material, rgb)
                    )
            raw[pixel : pixel + 3] = rgb
            pixel += 3
    return bytes(raw)


def _chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def _lighting(normal: Vertex, key: Vertex, fill: Vertex, half: Vertex) -> int:
    diffuse = 0.29 + 0.58 * max(0.0, _dot(normal, key)) + 0.21 * max(0.0, _dot(normal, fill))
    specular = 0.16 * max(0.0, _dot(normal, half)) ** 14
    return min(255, round((diffuse + specular) * 255))


def _surface_normals(triangles: Sequence[Triangle], normals: Sequence[Vertex]) -> Dict[Vertex, set[Vertex]]:
    # Round insignificant floating noise so a tessellation's small coplanar triangles
    # do not outweigh their neighbors at a genuinely curved edge.
    adjacent: Dict[Vertex, set[Vertex]] = {}
    for triangle, normal in zip(triangles, normals):
        rounded = tuple(round(component, 6) for component in normal)
        for vertex in triangle:
            adjacent.setdefault(vertex, set()).add(rounded)
    return adjacent


def _smooth(normal: Vertex, adjacent: set[Vertex]) -> Vertex:
    # Round walls blend across facets while the machined corners and bore rims stay sharp.
    aligned = [candidate for candidate in sorted(adjacent) if _dot(normal, candidate) > 0.87]
    return _unit(tuple(map(sum, zip(*aligned))))


def png(spec: dict, triangles: Sequence[Triangle], width: int = 960, height: int = 720) -> bytes:
    """Return an antialiased orthographic view after validation and tessellation."""
    if not triangles or width < 1 or height < 1:
        raise ValueError("Preview requires triangles and positive canvas dimensions.")

    azimuth = math.radians(27)
    elevation = math.radians(38 if spec["kind"] == "angle" else 47)
    near = -math.sin(azimuth), math.cos(azimuth), 0.0
    right = -near[1], near[0], 0.0
    up = -near[0] * math.sin(elevation), -near[1] * math.sin(elevation), math.cos(elevation)
    view = near[0] * math.cos(elevation), near[1] * math.cos(elevation), math.sin(elevation)
    key = _unit(tuple(0.72 * f - 0.58 * r + 0.59 * u for f, r, u in zip(view, right, up)))
    fill = _unit(tuple(0.62 * f + 0.81 * r + 0.12 * u for f, r, u in zip(view, right, up)))
    half = _unit(tuple(a + b for a, b in zip(key, view)))
    shadow_x, shadow_y = -0.56 * key[0] / key[2], -0.56 * key[1] / key[2]

    normals = [_normal(triangle) for triangle in triangles]
    adjacent = _surface_normals(triangles, normals)
    view_points = {v: (_dot(v, right), -_dot(v, up), _dot(v, view)) for v in adjacent}
    floor_points = {v: (v[0] + shadow_x * v[2], v[1] + shadow_y * v[2], 0.0) for v in adjacent}
    cast_points = {v: (_dot(p, right), -_dot(p, up), 0.0) for v, p in floor_points.items()}
    framed = list(view_points.values()) + list(cast_points.values())
    xmin, xmax = min(p[0] for p in framed), max(p[0] for p in framed)
    ymin, ymax = min(p[1] for p in framed), max(p[1] for p in framed)
    scale = 0.80 / max((xmax - xmin) / width, (ymax - ymin) / height)
    dx = (width - scale * (xmin + xmax)) / 2
    dy = (height - scale * (ymin + ymax)) / 2

    projected = {v: (2 * (x * scale + dx), 2 * (y * scale + dy), z) for v, (x, y, z) in view_points.items()}
    ground = {
        v: ((x * scale + dx) / 2, (y * scale + dy) / 2, 0.0)
        for v, (x, y, _) in view_points.items()
        if v[2] == 0.0
    }
    cast = {v: ((x * scale + dx) / 2, (y * scale + dy) / 2, 0.0) for v, (x, y, _) in cast_points.items()}

    # Four depth-tested point samples per output pixel keep silhouettes and bores crisp.
    depth = array("f", [-math.inf]) * (4 * width * height)
    surface = bytearray(4 * width * height)
    faces = array("H" if len(triangles) <= 65535 else "I", [0]) * len(surface)
    camera_normals = [(0.0, 0.0, 0.0)]
    for face, (triangle, normal) in enumerate(zip(triangles, normals), start=1):
        camera_normal = _dot(normal, right), -_dot(normal, up), _dot(normal, view)
        camera_normals.append(camera_normal)
        if camera_normal[2] <= 0:
            continue
        shades = [_lighting(_smooth(normal, adjacent[v]), key, fill, half) for v in triangle]
        _draw_triangle([projected[v] for v in triangle], shades, face, 2 * width, depth, faces, surface)
    occlusion = _occlusion(depth, faces, camera_normals, width, height, scale)
    del depth, faces

    shadow_width, shadow_height = (width + 1) // 2, (height + 1) // 2
    radius = max(1, min(shadow_width, shadow_height) // 72)
    light = -shadow_x, -shadow_y, 1.0
    shadow = _shadow_mask(triangles, normals, light, ground, cast, shadow_width, shadow_height, radius)
    padding = 4 * radius + 2
    bounds = (
        max(0, math.floor(xmin * scale + dx) - padding),
        max(0, math.floor(ymin * scale + dy) - padding),
        min(width, math.ceil(xmax * scale + dx) + padding),
        min(height, math.ceil(ymax * scale + dy) + padding),
    )
    pixels = _pixels(surface, shadow, occlusion, width, height, bounds)
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", header)
        + _chunk(b"IDAT", zlib.compress(pixels))
        + _chunk(b"IEND", b"")
    )

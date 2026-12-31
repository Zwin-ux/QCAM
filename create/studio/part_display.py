"""Orthographic software display for one verified manual-design mesh.

The protocol carries packed ProjectCamera lenses and returns row-major RGBA.
Alpha is a pick ID, so the consumer should make it opaque before displaying.
"""

from array import array
from dataclasses import dataclass
from functools import lru_cache
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
import stat
from struct import Struct
import sys


HEADER = Struct("<4s3I")
PART = Struct("<8f")
VERTEX = Struct("<8f")
MAX_MESH_BYTES = 16 * 1024 * 1024
MAX_PIXELS = 600_000
MAX_SIDE = 3072
MAX_LENS_BYTES = 2048
MAX_SCANLINES = 1_500_000
MAX_SAMPLES = 6_000_000
MAX_EDGES = 60_000
MAX_EDGE_STEPS = 500_000
ERR_MESH = "Invalid single-part mesh."
ERR_LENS = "Invalid part camera lens."
ERR_WORK = "The part exceeds the software display work limit."

Vec3 = tuple[float, float, float]
Point = tuple[float, float, float]


@dataclass(frozen=True, eq=False)
class Mesh:
    points: tuple
    normals: tuple
    triangles: tuple
    finish: tuple[float, float, float, float]
    closed_outward: bool


@dataclass(frozen=True)
class Lens:
    width: int
    height: int
    span: float
    focus: Vec3
    radius: float
    right: Vec3
    up: Vec3
    eye: Vec3
    quality: bool
    grid: bool
    edges: bool
    selected: bool


def _require(ok, error):
    if not ok:
        raise ValueError(error)


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b):
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def decode_mesh(raw):
    """Decode and validate the manual worker's single-body QCM1 bytes."""
    start = HEADER.size + PART.size
    _require(type(raw) is bytes and start < len(raw) <= MAX_MESH_BYTES, ERR_MESH)
    signature, bodies, count, groups = HEADER.unpack_from(raw)
    _require(
        signature == b"QCM1"
        and bodies == groups == 1
        and count >= 3
        and count % 3 == 0
        and start + count * VERTEX.size == len(raw),
        ERR_MESH,
    )
    *placement, red, green, blue, rough = PART.unpack_from(raw, HEADER.size)
    _require(
        placement == [0.0, 0.0, 0.0, 1.0] and all(0 <= v <= 1 for v in (red, green, blue, rough)), ERR_MESH
    )

    points, normals, triangles = {}, {}, []
    pids, nids = [], []
    for x, y, z, index, nx, ny, nz, pad in VERTEX.iter_unpack(memoryview(raw)[start:]):
        point, normal = (x, y, z), (nx, ny, nz)
        _require(
            index == pad == 0 and all(-501 <= p <= 501 for p in point) and 0.98 < _dot(normal, normal) < 1.02,
            ERR_MESH,
        )
        pids.append(points.setdefault(point, len(points)))
        nids.append(normals.setdefault(normal, len(normals)))
        if len(pids) == 3:
            _require(len(set(pids)) == 3, ERR_MESH)
            triangles.append((*pids, *nids))
            pids.clear()
            nids.clear()

    vertices = tuple(points)
    for a, b, c, _, _, _ in triangles:
        first, second, third = vertices[a], vertices[b], vertices[c]
        one = tuple(s - f for f, s in zip(first, second))
        two = tuple(t - f for f, t in zip(first, third))
        cross = _cross(one, two)
        _require(_dot(cross, cross) >= 1e-16, ERR_MESH)
    facets = tuple(triangles)
    return Mesh(
        vertices, tuple(normals), facets, (red, green, blue, rough), _closed_outward(vertices, facets)
    )


def _closed_outward(points, triangles):
    # Cull back faces only for an outward-oriented connected enclosure with
    # a matching opposite use of every exact packed edge.
    if len(triangles) > MAX_EDGES:
        return False
    pairs = {}
    links = [[] for _ in triangles]
    volume = 0.0
    for i, (a, b, c, _, _, _) in enumerate(triangles):
        volume += _dot(points[a], _cross(points[b], points[c]))
        for u, v in ((a, b), (b, c), (c, a)):
            key = (u, v) if u < v else (v, u)
            sign = u < v
            if key not in pairs:
                pairs[key] = (i, sign)
                continue
            previous = pairs[key]
            if previous is None or previous[1] == sign:
                return False
            j = previous[0]
            links[i].append(j)
            links[j].append(i)
            pairs[key] = None
    if volume <= 0 or any(pair is not None for pair in pairs.values()):
        return False
    pending, reached = [0], {0}
    for i in pending:
        for j in links[i]:
            if j not in reached:
                reached.add(j)
                pending.append(j)
    return len(reached) == len(triangles)


def load_mesh(path, expected_sha256):
    """Read one immutable bounded snapshot from a regular absolute file."""
    path = Path(path)
    _require(
        path.is_absolute()
        and type(expected_sha256) is str
        and re.fullmatch("[0-9a-f]{64}", expected_sha256) is not None,
        ERR_MESH,
    )
    before = path.lstat()
    _require(stat.S_ISREG(before.st_mode) and 0 < before.st_size <= MAX_MESH_BYTES, ERR_MESH)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as opened:
        info = os.fstat(opened.fileno())
        _require(
            stat.S_ISREG(info.st_mode) and os.path.samestat(before, info) and before.st_size == info.st_size,
            ERR_MESH,
        )
        raw = opened.read(info.st_size + 1)
        after = os.fstat(opened.fileno())
    _require(
        len(raw) == info.st_size == after.st_size
        and info.st_mtime_ns == after.st_mtime_ns
        and sha256(raw).hexdigest() == expected_sha256,
        ERR_MESH,
    )
    return decode_mesh(raw)


def parse_lens(values):
    """Validate an unchanged 24-number ProjectCamera.pack lens for one body."""
    _require(type(values) is list and len(values) == 24, ERR_LENS)
    _require(
        all(type(value) in (int, float) and -1_000_000 <= value <= 1_000_000 for value in values), ERR_LENS
    )
    (
        w,
        h,
        span,
        spread,
        fx,
        fy,
        fz,
        radius,
        rx,
        ry,
        rz,
        selected,
        ux,
        uy,
        uz,
        isolated,
        ex,
        ey,
        ez,
        body,
        mode,
        flags,
        _,
        end,
    ) = values
    _require(
        type(w) is int
        and type(h) is int
        and 1 <= w <= MAX_SIDE
        and 1 <= h <= MAX_SIDE
        and w * h <= MAX_PIXELS
        and 1e-6 <= span <= 1_000_000
        and 1e-6 <= radius <= 1_000_000,
        ERR_LENS,
    )
    _require(
        spread == end == 0
        and all(n in (0, 1) for n in (selected, isolated, body, mode))
        and type(flags) is int
        and 0 <= flags <= 3,
        ERR_LENS,
    )
    right, up, eye = (rx, ry, rz), (ux, uy, uz), (ex, ey, ez)
    _require(
        all(abs(_dot(v, v) - 1) < 1e-6 for v in (right, up, eye))
        and abs(_dot(right, up)) < 1e-6
        and abs(_dot(right, eye)) < 1e-6
        and abs(_dot(up, eye)) < 1e-6
        and _dot(_cross(right, up), eye) > 0.999999,
        ERR_LENS,
    )
    return Lens(
        w,
        h,
        span,
        (fx, fy, fz),
        radius,
        right,
        up,
        eye,
        bool(mode),
        bool(flags & 1),
        bool(flags & 2),
        bool(selected and not (isolated or body)),
    )


def _pixel(r, g, b, pick):
    return int.from_bytes(bytes((r, g, b, pick)), sys.byteorder)


@lru_cache(maxsize=3)
def _paper(width, height, grid):
    pixels = array("I")
    dot = _pixel(207, 218, 229, 0)
    for y in range(height):
        p = _pixel(249 - y * 12 // height, 251 - y * 8 // height, 254 - y * 4 // height, 0)
        row = array("I", [p]) * width
        if grid and (y - height // 2) % 26 == 0:
            for x in range(width // 2 % 26, width, 26):
                row[x] = dot
        pixels.extend(row)
    return pixels.tobytes()


_KEY = (-0.47766, -0.3753, 0.79434)
_FILL = (0.737, 0.425, 0.525)


def _shade(normal, eye, rough, quality):
    facing = _dot(normal, eye)
    if facing < 0:
        normal = (-normal[0], -normal[1], -normal[2])
        facing = -facing
    key = _dot(normal, _KEY)
    fill = max(0.0, _dot(normal, _FILL))
    light = 0.52 + 0.18 * normal[2] + 0.52 * max(0.0, key) + 0.18 * fill
    if quality:
        # A vertical softbox reflected by cylindrical walls. Use the same
        # camera basis as the GPU material so the highlight travels on orbit.
        rx = 2 * facing * normal[0] - eye[0]
        ry = 2 * facing * normal[1] - eye[1]
        strip = max(0.0, 1 - abs(0.76 * rx + 0.65 * ry - 0.34) / (0.12 + rough * 0.48))
        light += (1 - abs(normal[2])) * (0.73 * strip**2 - 0.16)
        reflected = min(1.0, max(0.0, 2 * facing * key - _dot(eye, _KEY)))
        light += 0.30 * reflected ** (24 - 18 * rough) + 0.14 * max(0.0, 1 - facing) ** 3
    return min(255, max(0, round(175 * light)))


def _palette(finish, selected):
    r, g, b, _ = finish
    tint = (r, g, b)
    if selected:
        tint = tuple(a * 0.84 + b * 0.16 for a, b in zip(tint, (0.12, 0.30, 0.91)))
    result = []
    for i in range(256):
        shade = i / 175
        gain = min(1.04, shade)
        glow = min(0.27, max(0.0, shade - 0.98) * 0.36)
        channels = [min(255, round(255 * (c * gain + (1 - c * 0.65) * glow))) for c in tint]
        result.append(_pixel(*channels, 1))
    return tuple(result)


def _project(points, lens):
    fx, fy, fz = lens.focus
    rx, ry, rz = lens.right
    ux, uy, uz = lens.up
    ex, ey, ez = lens.eye
    px = lens.width / lens.span
    ox, oy = lens.width * 0.5, lens.height * 0.5
    result = []
    for x, y, z in points:
        x, y, z = x - fx, y - fy, z - fz
        result.append(
            (
                ox + (x * rx + y * ry + z * rz) * px,
                oy - (x * ux + y * uy + z * uz) * px,
                x * ex + y * ey + z * ez,
            )
        )
    return result


def _clipped(a, delta, lower, upper, first, last):
    if not delta:
        return (first, last) if lower <= a <= upper else (1.0, 0.0)
    x, y = (lower - a) / delta, (upper - a) / delta
    return max(first, min(x, y)), min(last, max(x, y))


def _band(y0, ax, ay, long_slope, low, low_slope):
    left = ax + (y0 + 0.5 - ay) * long_slope
    right = low[0] + (y0 + 0.5 - low[1]) * low_slope
    if right < left or (right == left and low_slope < long_slope):
        left, right, long_slope, low_slope = right, left, low_slope, long_slope
    return left, right, long_slope, low_slope


def _shade_gradient(a, b, c, da, db, scale):
    aby, acy = b[1] - a[1], c[1] - a[1]
    abx, acx = b[0] - a[0], c[0] - a[0]
    return (da * acy - db * aby) * scale, (abx * db - acx * da) * scale


def _pixel_coverage(mesh, lens, points, shade, palette, image, depths, owners):
    width, height = lens.width, lens.height
    zlim = lens.radius / 0.9
    cull = mesh.closed_outward and all(abs(point[2]) < zlim for point in points)
    work = scans = 0
    # A broad overhead light falls off towards the base of an upright
    # part. Interpolate at vertices so shared edges remain continuous.
    ramp = None
    if lens.quality and 0.12 < lens.eye[2] < 0.98:
        heights = [p[2] for p in mesh.points]
        low_z, high_z = min(heights), max(heights)
        if high_z > low_z:
            ramp = [(z - low_z) / (high_z - low_z) for z in heights]
    facing = bytearray(len(mesh.triangles) + 1)
    for owner, (ai, bi, ci, na, nb, nc) in enumerate(mesh.triangles, 1):
        a, b, c = points[ai], points[bi], points[ci]
        ad = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
        if abs(ad) < 1e-10:
            continue
        facing[owner] = 1 if ad < 0 else 2
        if cull and ad > 0:
            continue
        low, mid, hi = sorted((a, b, c), key=lambda q: q[1])
        y0 = max(0, math.ceil(low[1] - 0.5))
        y1 = min(height, math.ceil(hi[1] - 0.5))
        if y0 >= y1 or max(a[0], b[0], c[0]) < 0 or min(a[0], b[0], c[0]) > width:
            continue
        if max(a[2], b[2], c[2]) < -zlim or min(a[2], b[2], c[2]) > zlim:
            continue
        zclip = max(abs(a[2]), abs(b[2]), abs(c[2])) > zlim
        ax, ay, az = a
        scale = 1.0 / ad
        zx, zy = _shade_gradient(a, b, c, b[2] - az, c[2] - az, scale)
        sa, sb, sc = shade[na], shade[nb], shade[nc]
        if ramp is not None:
            weight = 32 if abs(mesh.normals[na][2]) < 0.1 else 15
            sa += round(weight * (ramp[ai] - 0.54))
            sb += round(weight * (ramp[bi] - 0.54))
            sc += round(weight * (ramp[ci] - 0.54))
        varied = lens.quality and not (sa == sb == sc)
        if varied:
            sx, sy = _shade_gradient(a, b, c, sb - sa, sc - sa, scale)
        else:
            color = palette[min(255, max(0, (sa + sb + sc) // 3))]
        long_slope = (hi[0] - low[0]) / (hi[1] - low[1])
        ym = min(y1, max(y0, math.ceil(mid[1] - 0.5)))
        spans = []
        if y0 < ym:
            short = (mid[0] - low[0]) / (mid[1] - low[1])
            spans.append((y0, ym, low, short))
        if ym < y1:
            short = (hi[0] - mid[0]) / (hi[1] - mid[1])
            spans.append((ym, y1, mid, short))
        scans += y1 - y0
        if scans > MAX_SCANLINES:
            raise ValueError(ERR_WORK)
        for first, last, corner, short in spans:
            left, right, lx, rx = _band(first, low[0], low[1], long_slope, corner, short)
            for y in range(first, last):
                start = max(0, math.ceil(left - 0.5))
                stop = min(width, math.ceil(right - 0.5))
                left += lx
                right += rx
                dy = y + 0.5 - ay
                z = az + dy * zy + (start + 0.5 - ax) * zx
                if zclip and start < stop:
                    if zx:
                        p, q = (-zlim - z) / zx, (zlim - z) / zx
                        offset = max(0, math.ceil(min(p, q)))
                        stop = min(stop, start + math.floor(max(p, q)) + 1)
                        start += offset
                        z += offset * zx
                    elif abs(z) > zlim:
                        continue
                if start >= stop:
                    continue
                work += stop - start
                if work > MAX_SAMPLES:
                    raise ValueError(ERR_WORK)
                offset = y * width
                if varied:
                    s = sa + dy * sy + (start + 0.5 - ax) * sx + 0.5
                    for i in range(offset + start, offset + stop):
                        if z > depths[i]:
                            depths[i], owners[i] = z, owner
                            image[i] = palette[min(255, max(0, int(s)))]
                        z += zx
                        s += sx
                else:
                    for i in range(offset + start, offset + stop):
                        if z > depths[i]:
                            depths[i], owners[i] = z, owner
                            image[i] = color
                        z += zx
    return facing


@lru_cache(maxsize=1)
def _edges(mesh):
    if len(mesh.triangles) > MAX_EDGES:
        return ()
    # Welding is only for identifying shared drawing edges. Raster positions
    # still use the exact packed geometry.
    points = mesh.points
    keys = [tuple(round(v, 6) for v in point) for point in points]
    contacts, normals = {}, [None]
    for i, (a, b, c, _, _, _) in enumerate(mesh.triangles, 1):
        p, q, r = points[a], points[b], points[c]
        face = _cross(tuple(y - x for x, y in zip(p, q)), tuple(y - x for x, y in zip(p, r)))
        m = math.sqrt(_dot(face, face))
        normals.append(tuple(d / m for d in face))
        for u, v in ((a, b), (b, c), (c, a)):
            ku, kv = keys[u], keys[v]
            if ku != kv:
                key = (ku, kv) if ku < kv else (kv, ku)
                contacts.setdefault(key, []).append((i, u, v))
    result = []
    for users in contacts.values():
        front, a, b = users[0]
        back = users[1][0] if len(users) > 1 else 0
        crease = not back or len(users) != 2 or _dot(normals[front], normals[back]) < 0.82
        result.append((a, b, front, back, crease))
    return tuple(result)


def _ink(image, owners, points, lens, edges, facing, mesh):
    width, height = lens.width, lens.height
    work = 0
    coverage = bytearray(width * height) if lens.quality else None
    fast_ink = _pixel(83, 95, 116, 1)
    touched = []
    for a, b, owner, other, crease in edges:
        if not crease and facing[owner] + facing[other] != 3:
            continue
        first, last = 0.0, 1.0
        x, y, z = points[a]
        dx, dy, dz = (t - start for t, start in zip(points[b], points[a]))
        first, last = _clipped(x, dx, -1, width + 1, first, last)
        first, last = _clipped(y, dy, -1, height + 1, first, last)
        zlim = lens.radius / 0.9
        first, last = _clipped(z, dz, -zlim, zlim, first, last)
        if last < first:
            continue
        steps = max(1, math.ceil(max(abs(dx), abs(dy)) * (last - first)))
        work += steps
        if work > MAX_EDGE_STEPS:
            break
        stride = (last - first) / steps
        sx, sy = x + first * dx, y + first * dy
        stepx, stepy = dx * stride, dy * stride
        if coverage is None:
            # While orbiting use a one-pixel stroke with the same depth owner.
            for _ in range(steps + 1):
                col, row = math.floor(sx), math.floor(sy)
                sx += stepx
                sy += stepy
                if 0 <= col < width and 0 <= row < height:
                    index = row * width + col
                    hit = owners[index]
                    if hit == owner or (hit and hit == other):
                        image[index] = fast_ink
            continue
        for _ in range(steps + 1):
            cx, cy = sx - 0.5, sy - 0.5
            left, top = math.floor(cx), math.floor(cy)
            for row in (top, top + 1):
                if not 0 <= row < height:
                    continue
                offset = row * width
                for col in (left, left + 1):
                    if not 0 <= col < width:
                        continue
                    index = offset + col
                    hit = owners[index]
                    if hit != owner and (not hit or hit != other):
                        continue
                    # Only ink pixels won by an incident triangle, so hidden
                    # lines cannot bleed through a nearly coincident front face.
                    amount = round(max(0, 1.52 - math.hypot(cx - col, cy - row)) * 166)
                    if amount > coverage[index]:
                        if not coverage[index]:
                            touched.append(index)
                        coverage[index] = amount
            sx += stepx
            sy += stepy
    light_rim = 0.1 < lens.eye[2] < 0.98 and sum(mesh.finish[:3]) < 1.65
    for index in touched:
        opacity = coverage[index]
        r, g, b, _ = image[index].to_bytes(4, sys.byteorder)
        # Catch light on upward-facing rims. Recess walls and end faces
        # keep their dark contour. Never add pixels outside the actual part.
        normal = mesh.normals[mesh.triangles[owners[index] - 1][3]]
        bright = light_rim and normal[2] > 0.7
        sr, sg, sb = (168, 227, 255) if bright else (18, 30, 59)
        rgb = (
            r + (sr - r) * opacity // 255,
            g + (sg - g) * opacity // 255,
            b + (sb - b) * opacity // 255,
        )
        image[index] = _pixel(*rgb, 1)


def render(mesh, lens):
    """Render a validated mesh and Lens to exact pick-aware RGBA bytes."""
    count = lens.width * lens.height
    image = array("I")
    image.frombytes(_paper(lens.width, lens.height, lens.grid))
    owners = array("I", [0]) * count
    depths = array("d", [-math.inf]) * count
    points = _project(mesh.points, lens)
    shade = [_shade(n, lens.eye, mesh.finish[3], lens.quality) for n in mesh.normals]
    palette = _palette(mesh.finish, lens.selected)
    facing = _pixel_coverage(mesh, lens, points, shade, palette, image, depths, owners)
    if lens.edges:
        _ink(image, owners, points, lens, _edges(mesh), facing, mesh)
    return image.tobytes()


def main():
    if len(sys.argv) != 3:
        print("Use the verified mesh path and digest.", file=sys.stderr)
        return 1
    try:
        mesh = load_mesh(sys.argv[1], sys.argv[2])
        source, target = sys.stdin.buffer, sys.stdout.buffer
        while line := source.readline(MAX_LENS_BYTES + 1):
            _require(len(line) <= MAX_LENS_BYTES and line.endswith(b"\n"), ERR_LENS)
            lens = parse_lens(json.loads(line))
            target.write(render(mesh, lens))
            target.flush()
    except (ValueError, OSError, TypeError, OverflowError, MemoryError):
        print("The software part display could not process the request.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

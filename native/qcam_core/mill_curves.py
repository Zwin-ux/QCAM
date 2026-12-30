"""Program-space curves. Stored endpoints and centers are independent of display sampling."""
from dataclasses import dataclass
from math import atan2, ceil, cos, dist, isfinite, sin, sqrt, tau

Point = tuple[float, float, float]
# Right-handed local coordinates. The first arc parameter in G18 is Z, not X.
ORDER = {"G17": (0, 1, 2), "G18": (2, 0, 1), "G19": (1, 2, 0)}


def from_plane(plane, u, v, normal):
    i, j, k = ORDER[plane]
    point = [0., 0., 0.]
    point[i], point[j], point[k] = u, v, normal
    return tuple(point)


def _finite(values, length):
    return (type(values) is tuple and len(values) == length and
            all(type(x) in (int, float) and abs(x) <= 2_000_000 and isfinite(x) for x in values))


@dataclass(frozen=True, slots=True)
class Arc:
    plane: str
    center_uv: tuple[float, float]
    turns: int

    def __post_init__(self):
        if (type(self.plane) is not str or self.plane not in ORDER
                or type(self.turns) is not int or not 1 <= abs(self.turns) <= 16
                or not _finite(self.center_uv, 2)):
            raise ValueError("Invalid plane, center or signed turns.")

    def describe(self, start: Point, end: Point):
        if not _finite(start, 3) or not _finite(end, 3):
            raise ValueError("A curve needs both endpoints.")
        i, j, k = ORDER[self.plane]
        a = start[i], start[j]
        b = end[i], end[j]
        u, v = self.center_uv
        r0 = dist(a, self.center_uv)
        r1 = dist(b, self.center_uv)
        if min(r0, r1) <= 1e-10:
            raise ValueError("An endpoint coincides with the arc center.")
        direction = 1 if self.turns > 0 else -1
        first = atan2(a[1] - v, a[0] - u)
        last = atan2(b[1] - v, b[0] - u)
        sweep = ((last - first) * direction) % tau
        # A same-ray end represents a whole turn. Never collapse it to a dot.
        if sweep == 0.:
            sweep = tau
        sweep = direction * (sweep + tau * (abs(self.turns) - 1))
        return Curve(self.plane, u, v, r0, r1, first, sweep, start[k], end[k])


@dataclass(frozen=True, slots=True)
class Curve:
    plane: str
    u: float
    v: float
    r0: float
    r1: float
    angle: float
    sweep: float
    z0: float
    z1: float

    def at(self, fraction):
        """A visual radial interpolation when the supplied radii differ."""
        theta = self.angle + self.sweep * fraction
        radius = self.r0 + (self.r1 - self.r0) * fraction
        return from_plane(self.plane, self.u + radius * cos(theta),
                          self.v + radius * sin(theta), self.z0 + (self.z1 - self.z0) * fraction)

    def intervals(self, tolerance_mm):
        """Bound the interpolation error by max |d²p/dt²| / (8 n²)."""
        if type(tolerance_mm) not in (int, float) or not 1e-9 <= tolerance_mm <= 1e6:
            raise ValueError("Invalid drawing tolerance.")
        bound = max(self.r0, self.r1) * self.sweep**2 + 2 * abs((self.r1 - self.r0) * self.sweep)
        return max(2, ceil(12 * abs(self.sweep) / tau), ceil(sqrt(bound / (8 * tolerance_mm))))


def polyline(start, end, arc=None, *, tolerance_mm=.02, available=8192):
    """Display-only subdivision. Never join an arc by a chord when a budget is exhausted."""
    if type(available) is not int or not 1 <= available <= 8192 or not _finite(end, 3):
        raise ValueError("Missing endpoint or drawing budget.")
    if start is None and arc is None:
        return (end,)
    if not _finite(start, 3):
        raise ValueError("Missing start point.")
    if arc is None:
        return start, end
    curve = arc.describe(start, end)
    count = curve.intervals(tolerance_mm)
    if count > available:
        raise ValueError("Drawing detail exceeds the segment budget.")
    return (start, *(curve.at(i / count) for i in range(1, count)), end)

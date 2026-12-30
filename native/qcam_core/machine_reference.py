"""Published dimensions and model-space sections for an illustrative comparison."""
from dataclasses import dataclass
import math

from .plate_stock import Stock
from .setup_project import Body
from .simulation import Study


# Preserve the two published widths independently. Neither identifies a table.
TRAVEL_MM = (762, 406, 508)
SOURCE = "Haas VF-2/VF-2SS/VF-2TR · Machine Layout Drawing · 17 Jan 2023"
DRAWING = "https://www.haascnc.com/content/dam/haascnc/pdp_feed/mld/vf-2_mld__1_2023.pdf"
SPEC = "https://legacy-aem.haascnc.com/content/haascnc/mx/machines/vertical-mills/vf-series/models/small/vf-2ss.html"


@dataclass(frozen=True)
class Table:
    source: str
    url: str
    length: int
    width: int
    pitch: int
    slot: tuple[float, float]


DRAWN = Table("Haas drawing · 17 Jan 2023, p. 5", DRAWING + "#page=5", 914, 368, 125, (16, 16))
LISTED = Table("Haas VF-2SS specifications", SPEC, 914, 356, 125, (15.90, 16.00))
THROUGH = ("Through hole", "Through slot")
CLOSED = ("Blind hole", "Blind slot", "Pocket")


@dataclass(frozen=True)
class Illustration:
    # Model XYZ preserved. Only the midpoint of its extents is translated.
    center: tuple[float, ...]
    size: tuple[float, ...]
    rims: tuple[tuple[float, ...] | None, ...]


def _rim(h):
    if h.reason or h.kind not in THROUGH + CLOSED:
        return None
    if (len(h.center) != 3 or len(h.axis) != 3 or not all(map(math.isfinite, h.center))
            or not math.isclose(math.hypot(*h.axis), 1., abs_tol=1e-8)
            or not 0 < h.diameter < math.inf or not 0 < h.depth < math.inf):
        return None
    # Isometric depth increases along (+X, −Y, +Z). Only through openings
    # have a second rim. A closed recess always retains its actual entry.
    x, y, z = h.axis
    if h.kind in THROUGH and x-y+z < 0:
        return tuple(p-n*h.depth for p, n in zip(h.center, h.axis))
    return h.center


def illustrate(study: Study, stock: Stock, body: Body) -> Illustration:
    """Keep the actual STEP and original event numbers even without a stock model."""
    if (study.source_key != body.key or study.geometry != body.index.geometry_digest
            or "components" in body.mesh):
        raise ValueError("The study does not match this single solid.")
    if stock.available and stock.target != body.mesh["volume"]:
        raise ValueError("The plate and opening study are inconsistent.")
    bounds = body.mesh["bounds"]
    center = tuple((bounds[i] + bounds[i+3])/2 for i in range(3))
    size = tuple(bounds[i+3] - bounds[i] for i in range(3))
    return Illustration(center, size, tuple(_rim(choice.hole) for choice in study.choices))


def _cross(a, b):
    return tuple(a[i-2]*b[i-1] - a[i-1]*b[i-2] for i in range(3))


def basis(h):
    """Longitudinal and transverse unit directions in the observed rim plane."""
    if h.kind in ("Through slot", "Blind slot", "Pocket"):
        u = h.direction
    else:
        index = min(range(3), key=lambda i: abs(h.axis[i]))
        seed = tuple(int(i == index) for i in range(3))
        raw = _cross(h.axis, seed)
        norm = math.hypot(*raw)
        u = tuple(v/norm for v in raw)
    return u, _cross(h.axis, u)


def profile(h):
    """Overall length, width and corner radius for a validated opening only."""
    if h.kind == "Pocket":
        return h.length, h.width, h.radius
    return h.diameter + getattr(h, "span", 0.), h.diameter, h.diameter/2


@dataclass(frozen=True)
class Section:
    # Lines are (face index, start, end). The second coordinate is depth
    # from the entry plane, regardless of the model's axis orientation.
    lines: tuple
    floor: int | None


def section(h, xyz, triangles, owners) -> Section:
    """Intersect actual STEP display triangles with the opening center plane.

    No stock, inferred walls, filled contours or invented floor are drawn.
    """
    u, v = basis(h)
    cx, cy, cz = h.center
    side = [(x-cx)*v[0] + (y-cy)*v[1] + (z-cz)*v[2] for x, y, z in xyz]

    def crossing(i, j):
        f = side[i] / (side[i]-side[j])
        q = tuple(a + f*(b-a) - c for a, b, c in zip(xyz[i], xyz[j], h.center))
        return sum(x*a for x,a in zip(q,u)), -sum(x*n for x,n in zip(q,h.axis))

    lines = []
    floor = None
    for k, owner in enumerate(owners):
        a, b, c = triangles[3*k:3*k+3]
        # A half-open test avoids duplicating edges on the section plane.
        if (side[a] > 0) == (side[b] > 0) == (side[c] > 0):
            continue
        left, right = (crossing(i, j) for i, j in ((a,b),(b,c),(c,a))
                       if (side[i] > 0) != (side[j] > 0))
        if math.dist(left, right) < 1e-8:
            continue
        lines.append((owner, left, right))
        if (h.kind in CLOSED and owner in h.faces and min(left[0], right[0]) <= 1e-6
                and max(left[0], right[0]) >= -1e-6
                and max(abs(left[1]-h.depth), abs(right[1]-h.depth)) <= 1e-6):
            floor = owner
    return Section(tuple(lines), floor)

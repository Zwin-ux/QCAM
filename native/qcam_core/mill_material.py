"""Bounded 2.5D stock study for individually identified, external public projects.

All dimensions in this module are mm. Only feed moves contribute. The model samples
vertical columns, ignores shank/holder behavior and cannot certify a setup.
"""
from array import array
from bisect import bisect_left, bisect_right
from collections import Counter
from dataclasses import dataclass, field
from hashlib import sha256
import json
from math import ceil, floor, sqrt
from pathlib import Path
import stat
import xml.etree.ElementTree as ET
from typing import TYPE_CHECKING

from . import mill_blocks as blocks
from .mill_arc_stock import ArcSampler
from .mill_cone_stock import ConeFeed
from .mill_source import _identity as _file_identity
from .setup_project import read_bounded

if TYPE_CHECKING:
    from .mill_local_stock import Setup


_WORK_LIMIT = 40_000_000
_WRITE_LIMIT = 3_500_000


@dataclass(frozen=True, slots=True)
class Source:
    name: str
    path: str
    companion: str
    metadata: str


STAR = "97f4176de479deabe512a768c3c116272a132e0a03a8bf420553c139ea3c6a5b"
VCARVE = "5ea6646a9d7a3b173292f66cd37d4c8f99ba11b060c8795308998bd33a61236a"
SOURCES = {
    STAR: Source("Rotating squares", "tests/tplTests/StarTest/expect/stdout", "project.xml",
                 "44b7abc43180e7c4c491ff91e3cbf52df7b503200d71d50718ed8cdba4e9f129"),
    "237ab729c95c191687489ed9228ded17d5fb912dc85802d9233dc6970fd886ba":
        Source("Scorpion", "examples/scorpion/scorpion.nc", "scorpion.camotics",
               "4fa35b8e17d5e7b274f35d2f84669ee1319f27918ec11a852e3c1daf8725d3f6"),
    "43e8321cb74ffffa96564b2e85230d779d9b02de17bbdad233f7a19df1508940":
        Source("Bear relief", "examples/bear/bear.nc", "bear.camotics",
               "f3279abd67594a8016a56ed6dc68d0cb90bd0ea2811ea43fdb40219d3855a7df"),
    "145b29613e6cc0d4574a2db55ff2bd07d881ada9fa6bcb2557003b81911baebe":
        Source("Flower mold", "examples/flower_mold/flower_mold.nc", "flower_mold.camotics",
               "7ee681f2c1030f6f1a926fb5427f20ebe23e8e78c8d21d4da8d9fb61012e7a27"),
    VCARVE: Source("V-carve", "examples/vcarve/vcarve.ngc", "vcarve.camotics",
                   "741f199b1d0cc63accd92383fb326d87896db6c2ea8d2b46aedd4655eeb52156"),
}


@dataclass(frozen=True, slots=True)
class Stock:
    sha: str
    lo: tuple
    hi: tuple
    radius: float
    length: float
    shape: str
    tool_selected: bool
    resolution: float

    @property
    def source(self):
        return SOURCES[self.sha]

    @property
    def spans(self):
        return tuple(b-a for a,b in zip(self.lo, self.hi))

    @property
    def volume(self):
        x, y, z = self.spans
        return x * y * z


def _pair_identity(filename, companion):
    # Verify the route to both siblings. Directory identity ignores unrelated
    # file activity in ancestors, while each file is checked for replacement.
    directories = []
    for parent in reversed(filename.absolute().parents):
        info = parent.lstat()
        if not stat.S_ISDIR(info.st_mode):
            raise ValueError("Linked project directory.")
        directories.append((info.st_dev, info.st_ino, info.st_mode))
    return tuple(directories), _file_identity(filename.lstat()), _file_identity(companion.lstat())


def document(path, digest):
    """Read only the paired settings. No file named by XML or JSON is opened."""
    source = SOURCES.get(digest)
    if not source:
        raise ValueError("No paired material description for this input.")
    try:
        filename = Path(path)
        if digest == VCARVE:
            companion = filename.with_name(source.companion)
            identity = _pair_identity(filename, companion)
        if sha256(read_bounded(filename, 1 << 20)).hexdigest() != digest:
            raise ValueError("The original changed.")
        if digest == STAR:
            if filename.parent.name != "expect" or filename.parent.is_symlink():
                raise ValueError("Expected the published study folder.")
            folder = filename.parent.parent / "data"
            if folder.is_symlink():
                raise ValueError("Linked data directory.")
        else:
            folder = filename.parent
        raw = read_bounded(folder / source.companion, 4096)
        if digest == VCARVE and _pair_identity(filename, companion) != identity:
            raise ValueError("Published project changed during open.")
    except (OSError, TypeError, ValueError):
        raise ValueError("Open the unmodified program next to its published project.") from None
    if sha256(raw).hexdigest() != source.metadata:
        raise ValueError("The published stock definition changed.")
    return raw


def interpret(digest, raw):
    source = SOURCES.get(digest)
    if (not source or type(raw) is not bytes or len(raw) > 4096
            or sha256(raw).hexdigest() != source.metadata):
        raise ValueError("The stock and program have no verified association.")
    if digest == STAR:
        tree = ET.fromstring(raw)
        def value(name):
            return tree.find(name).get("v")
        def triple(name):
            return tuple(map(float, value(name).strip("()").split(",")))
        tool = tree.find("tool_table/tool")
        if (tree.findtext("nc-files").strip() != "../expect/stdout" or value("automatic-workpiece") != "false"
                or tool.get("shape") != "CYLINDRICAL" or tool.get("units") != "MM"):
            raise ValueError("The project definition is unsupported.")
        return Stock(digest, triple("workpiece-min"), triple("workpiece-max"),
                     float(tool.get("radius")), float(tool.get("length")), "cylindrical",
                     False, float(value("resolution")))
    data = json.loads(raw)
    block = data["workpiece"]
    if (data["units"] != "metric" or block["automatic"] or set(data["tools"]) != {"1"}
            or data["files"] != [source.path.rsplit("/", 1)[1]]):
        raise ValueError("Expected an explicit metric stock and a single cutter.")
    low, high = block["bounds"]["min"], block["bounds"]["max"]
    tool = data["tools"]["1"]
    if digest == VCARVE:
        if (block["automatic"] is not False or tool["units"] != "metric"
                or tool["shape"] != "conical" or tool["diameter"] != 2 or tool["length"] != 2
                or low != [-2.89442, 0.476477, -0.5] or high != [13.5167, 5.56491, 0.25]):
            raise ValueError("Expected the published metric cone and rectangular stock.")
        return Stock(digest, tuple(low), tuple(high), tool["diameter"]/2,
                     float(tool["length"]), "conical", False, data["resolution"])
    factor = {"metric":1., "imperial":25.4}[tool["units"]]
    if tool["shape"] not in ("cylindrical", "ballnose"):
        raise ValueError("Only the identified cylinder and ball are available.")
    return Stock(digest, tuple(low), tuple(high), factor*tool["diameter"]/2,
                 factor*tool["length"], tool["shape"],
                 source.name in ("Scorpion", "Bear relief"), data["resolution"])


def _check(cancelled):
    if cancelled is None:
        return
    try:
        result = cancelled()
    except Exception:
        raise ValueError("Cancellation callback could not be called.") from None
    if type(result) is not bool:
        raise ValueError("Cancellation callback must return a boolean.")
    if result:
        raise ValueError("Material review cancelled.")


@dataclass(frozen=True, slots=True)
class Removal:
    stock: "Stock | Setup"
    columns: int
    rows: int
    pitch_x: float
    pitch_y: float
    offsets: tuple[int, ...]
    volumes: tuple[float, ...]
    ids: bytes = field(repr=False)
    before: bytes = field(repr=False)
    after: bytes = field(repr=False)
    # Per-event distances are computed from the accepted feed geometry.
    # Do not reconstruct endpoints from the sampled grid after clipping.
    feed_extents: tuple[tuple[float, float] | None, ...] = field(repr=False)

    def cursor(self):
        return Cursor(self)

    def history(self,key):
        """Ordered event, old Z and new Z for one sample including later cuts."""
        if type(key) is not int or not 0<=key<self.columns*self.rows:
            raise ValueError("Sample outside the stock.")
        before = memoryview(self.before).cast("d")
        after = memoryview(self.after).cast("d")
        needle = array("I",[key]).tobytes()
        size = len(needle)
        result=[]
        # Skip unaligned byte matches. Avoid a reverse index with millions
        # of Python objects or expanding an entire height field on each pick.
        start = 0
        while (pos := self.ids.find(needle,start))>=0:
            row,partial = divmod(pos,size)
            start = (row+1)*size
            if not partial:
                event = bisect_right(self.offsets,row)-1
                result.append((event,before[row],after[row]))
        return tuple(result)


@dataclass(frozen=True, slots=True)
class EventChange:
    """Sampled volume and signed feed extents, never machine clearance."""
    cells: int
    volume: float
    previous: int | None
    following: int | None
    feed: bool
    floor: float | None
    side: float | None


def event_change(result: Removal, index: int) -> EventChange:
    """Find strictly earlier and later lowerings in two binary searches.

    One lowering is a change to one grid center during this event. The same
    center can change again on later passes, even without a change of tool.
    """
    if (not isinstance(result, Removal) or type(index) is not int
            or not 0 <= index < len(result.offsets)-1):
        raise ValueError("Choose an event in this material study.")
    offsets = result.offsets
    before, after = offsets[index:index+2]
    previous = bisect_left(offsets, before)-1
    following = bisect_right(offsets, after)-1
    extents = result.feed_extents[index]
    bottom, side = extents if extents is not None else (None, None)
    return EventChange(after-before, result.volumes[index+1]-result.volumes[index],
                       previous if previous >= 0 else None,
                       following if following < len(offsets)-1 else None,
                       extents is not None, bottom, side)


class Cursor:
    """Reapply exact column values both ways. A cursor never mutates a second view."""
    def __init__(self, record):
        self.record = record
        self.index = -1
        self.heights = array("d", [float(record.stock.hi[2])]) * (record.columns * record.rows)
        self.ids = memoryview(record.ids).cast("I")
        self.before = memoryview(record.before).cast("d")
        self.after = memoryview(record.after).cast("d")

    @property
    def volume(self):
        return self.record.volumes[self.index + 1]

    def seek(self, index):
        r = self.record
        if type(index) is not int or not -1 <= index < len(r.offsets)-1:
            raise ValueError("Position outside the material study.")
        start, end = r.offsets[self.index+1], r.offsets[index+1]
        ids, z = self.ids, self.heights
        if abs(end-start) >= 4096:
            # _sweep writes unique, strictly increasing grid indices inside
            # each event. Apply entire contiguous spans in one typed copy.
            # Visits to the same sample in different events still replay in
            # chronological (or reverse chronological) order.
            forward = end > start
            steps = (range(self.index+1, index+1) if forward else
                     range(self.index, index, -1))
            source = self.after if forward else self.before
            dest = memoryview(z)
            for step in steps:
                first, stop = r.offsets[step], r.offsets[step+1]
                while first < stop:
                    last = min(first+128, stop)
                    base = ids[first]
                    if ids[last-1]-base == last-first-1:
                        dest[base:base+last-first] = source[first:last]
                    else:
                        for j in range(first, last):
                            z[ids[j]] = source[j]
                    first = last
        elif start < end:
            for j in range(start, end):
                z[ids[j]] = self.after[j]
        else:
            for j in range(start-1, end-1, -1):
                z[ids[j]] = self.before[j]
        self.index = index
        return self.volume


def assess(source, metadata, *, revision, pitch=.25, cancelled=None) -> tuple[blocks.Review, Removal]:
    """Independently assess an accepted pair and return its path and seekable height field."""
    if type(source) is not bytes or len(source) > 1 << 20 or type(pitch) not in (int, float) or pitch not in (.125, .25, .5, 1.):
        raise ValueError("Unsupported material request.")
    digest = sha256(source).hexdigest()
    stock = interpret(digest, metadata)
    if digest == VCARVE:
        profile, initial = blocks.NOMINAL_XYZ, blocks.NOMINAL_XYZ_START
    elif digest == STAR:
        profile, initial = blocks.GENERATOR, blocks.GENERATOR_START
    else:
        profile, initial = blocks.EXAMPLE, blocks.EXAMPLE_START
    review = blocks.evaluate(source, revision=revision, profile=profile, initial=initial,
                             cancelled=cancelled)
    _check(cancelled)
    if digest == VCARVE:
        blocks.require_current(review, source, revision=revision, profile=profile, initial=initial)
    if review.blocker or not review.state.ended:
        raise ValueError("A complete supported path is required.")
    if digest == VCARVE:
        if (review.last_line != 4160 or review.state.tool is not None
                or Counter(event.kind for event in review.events)
                != {"state": 2, "rapid": 119, "feed": 4034, "end": 1}
                or any((event.line, event.occurrence, event.leg) != (line, 1, 1)
                       for line, event in enumerate(review.events, 5))
                or review.events[-1].kind != "end"):
            raise ValueError("The published tapered path must contain every nominal event.")
    if stock.tool_selected and review.state.tool != 1:
        raise ValueError("The original tool marker is missing.")
    width, length, _ = stock.spans
    cols, rows = ceil(width / pitch), ceil(length / pitch)
    # The largest pinned 0.125 mm study is Scorpion (~3.28M columns). Its
    # flat layer permits only one height change per cell. Keep the smaller
    # bound for arbitrary-depth relief, plus independent write/work limits.
    capacity = 3_300_000 if stock.source.name=="Scorpion" else 1_600_000
    if cols * rows > capacity:
        raise ValueError("Use a coarser sampling interval for this stock.")
    return review, _sweep(review, stock, cols, rows, tool_selected=stock.tool_selected,
                          cancelled=cancelled)


def solve(source, metadata, *, pitch=.25, cancelled=None):
    """Build a seekable height field from the exact original paired project."""
    return assess(source, metadata, revision=1, pitch=pitch, cancelled=cancelled)[1]


def _sweep(review, stock, cols, rows, *, tool_selected=False, interpolate_xy=False, cancelled=None):
    """Sample an already validated review using its exact, ordered event boundaries."""
    _check(cancelled)
    x0, y0, floor_z = stock.lo
    upper = stock.hi[2]
    width, length, _ = stock.spans
    dx, dy = width / cols, length / rows
    area = dx * dy
    cells = array("d", [float(upper)]) * (cols * rows)
    ids, before, after = array("I"), array("d"), array("d")
    offsets, volumes = [0], [0.]
    feed_extents = []
    xs = tuple(x0 + (i+.5)*dx for i in range(cols))
    ys = tuple(y0 + (j+.5)*dy for j in range(rows))
    r = stock.radius
    ball = stock.shape == "ballnose"
    conical = stock.shape == "conical"
    r2 = r*r
    pad = r + 1e-10
    allowed = pad * pad
    budget = _WORK_LIMIT
    volume = 0.

    def poll():
        _check(cancelled)

    def charge(units):
        nonlocal budget
        budget -= units
        if budget < 0:
            raise ValueError("Material budget exceeded. Choose a coarser interval.")

    def lower(pos, old, new):
        nonlocal volume
        if len(ids) >= _WRITE_LIMIT:
            raise ValueError("Material lowering limit exceeded. Choose a coarser interval.")
        ids.append(pos)
        before.append(old)
        after.append(new)
        cells[pos] = new
        volume += (old - new) * area

    arcs = ArcSampler(xs, ys, dx, dy, r, charge, poll) if interpolate_xy else None
    for event in review.events:
        poll()
        extents = None
        if event.kind == "feed":
            if tool_selected and review.rows[event.line-1].state.tool!=1:
                raise ValueError("The original tool marker is missing before a feed.")
            if event.start_mm is None or event.end_mm is None:
                raise ValueError("A feed is missing an endpoint.")
            ax, ay, az = event.start_mm
            bx, by, bz = event.end_mm
            # Each signed distance to a box plane is linear along this
            # feed. The XY envelope uses the full nominal radius, including
            # for a ball. This is not a contact test or a holder model.
            side = min(min(ax,bx)-x0, stock.hi[0]-max(ax,bx),
                       min(ay,by)-y0, stock.hi[1]-max(ay,by)) - r
            extents = min(az,bz)-floor_z, side
            cone = ConeFeed(event.start_mm, event.end_mm, stock) if conical else None
            vx, vy, vz = bx-ax, by-ay, bz-az
            length2 = vx*vx + vy*vy
            low = max(floor_z, min(az, bz))
            flat = not ball and (length2 == 0 or vz == 0)
            inv = 1./length2 if length2 else 0.
            # For a ball, minimize z(t) + r - sqrt(r² - distance_xy(t)²).
            slope = vz / sqrt(length2 + vz*vz) if ball and length2 else 0.
            first = max(0, ceil((min(ay, by) - pad - y0) / dy - .5))
            stop = min(rows, floor((max(ay, by) + pad - y0) / dy - .5) + 1)
            # For an X feed the projection and both endpoint distances in X
            # depend only on the column. Keep at most one feed's columns.
            ball_columns = None
            if ball and length2 and not vy:
                left = max(0, ceil((min(ax, bx) - pad - x0)/dx - .5))
                right = min(cols, floor((max(ax, bx) + pad - x0)/dx - .5) + 1)
                ball_columns = []
                for i in range(left, right):
                    px = xs[i] - ax
                    # Keep the same operations as the general sweep. In
                    # particular, x*x and x**2 can round differently.
                    ball_columns.append((i, px, px*vx * inv, px*px, px**2, (px-vx)**2))
                za, zb = az+r, az+vz+r
            for j in range(first, stop):
                poll()
                charge(1)
                py = ys[j]-ay
                if ball_columns is not None:
                    charge(len(ball_columns))
                    cross = py*vx
                    perp2 = cross * cross * inv
                    if perp2 > allowed:
                        continue
                    shift = slope * sqrt(max(0., (r2-perp2) * inv))
                    py2 = py**2
                    start_y2 = py*py
                    # The clipped t lies in [0, 1], so its rounded Z term
                    # cannot be below min(za, zb). Subtracting a nonnegative
                    # X square first can only decrease the radicand.
                    row_low = max(low, min(za, zb) - sqrt(max(0., r2-py2)))
                    base = j*cols
                    for i, px, projection, start_x2, ax2, bx2 in ball_columns:
                        pos = base+i
                        old = cells[pos]
                        if old <= row_low:
                            continue
                        if projection < 0 and start_x2 + start_y2 > allowed:
                            continue
                        if projection > 1 and bx2 + py2 > allowed:
                            continue
                        t = projection - shift
                        if t <= 0.:
                            radial = r2 - ax2 - py2
                            z = za
                        elif t >= 1.:
                            radial = r2 - bx2 - py2
                            z = zb
                        else:
                            radial = r2 - (px-t*vx)**2 - py2
                            z = az + t*vz + r
                        new = z - sqrt(radial if radial > 0. else 0.)
                        if new < floor_z:
                            new = floor_z
                        if new < old:
                            lower(pos, old, new)
                    continue
                if vy:
                    t0, t1 = (py - pad)/vy, (py + pad)/vy
                    start, finish = max(0., min(t0, t1)), min(1., max(t0, t1))
                    if start > finish:
                        continue
                    xa, xb = ax+start*vx, ax+finish*vx
                else:
                    xa, xb = ax, bx
                left = max(0, ceil((min(xa, xb) - pad - x0)/dx - .5))
                right = min(cols, floor((max(xa, xb) + pad - x0)/dx - .5) + 1)
                charge(max(0, right-left))
                base = j*cols
                if cone is not None:
                    y = ys[j]
                    for i in range(left, right):
                        pos = base+i
                        old = cells[pos]
                        if old <= low:
                            continue
                        new = cone.height(xs[i], y)
                        if new is not None:
                            new = max(floor_z, new)
                            if new < old - cone.roundoff:
                                lower(pos, old, new)
                    continue
                for i in range(left, right):
                    pos = base+i
                    old = cells[pos]
                    if old <= low:
                        continue
                    px = xs[i]-ax
                    if length2:
                        projection = (px*vx + py*vy) * inv
                        cross = px*vy - py*vx
                        perp2 = cross * cross * inv
                        if perp2 > allowed:
                            continue
                        if projection < 0 and px*px + py*py > allowed:
                            continue
                        if projection > 1 and (px-vx)**2 + (py-vy)**2 > allowed:
                            continue
                    else:
                        perp2 = px*px + py*py
                        if perp2 > allowed:
                            continue
                    if flat:
                        new = low
                    elif not length2:
                        new = min(az, bz) + r - sqrt(max(0., r2-perp2))
                    else:
                        half = sqrt(max(0., (r2-perp2) * inv))
                        if ball:
                            t = min(1., max(0., projection - slope*half))
                            radial = r2 - (px-t*vx)**2 - (py-t*vy)**2
                            new = az + t*vz + r - sqrt(max(0., radial))
                        else:
                            t = min(1., max(0., projection + (half if vz < 0 else -half)))
                            new = az + t*vz
                    if new < floor_z:
                        new = floor_z
                    if new < old:
                        lower(pos, old, new)
        elif event.kind == "arc" and arcs is not None:
            start, end = event.start_mm, event.end_mm
            curve = event.arc.describe(start, end)
            extents = arcs.extent(curve, start, end, stock)
            low = max(floor_z, start[2])
            for pos in arcs.lowerings(curve, start, end, cells, low):
                lower(pos, cells[pos], low)
        elif event.kind not in ("state", "end", "rapid"):
            raise ValueError("Curved feeds require a separate sweep model.")
        offsets.append(len(ids))
        feed_extents.append(extents)
        volumes.append(volume)
    poll()
    result = Removal(stock, cols, rows, dx, dy, tuple(offsets), tuple(volumes),
                     ids.tobytes(), before.tobytes(), after.tobytes(), tuple(feed_extents))
    poll()
    return result

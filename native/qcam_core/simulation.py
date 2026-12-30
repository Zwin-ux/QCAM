"""Offline geometric simulation of measured through openings and flat-bottom recesses. No machine I/O."""
from dataclasses import dataclass
import math

from . import counterbores
from .counterbores import CounterboreAssessment
from .cutter_library import Cutter, CutterLibrary
from .openings import Opening, _number, _unit, scan_openings
from .obrounds import Slot, scan_slots
from .setup_project import Body

EPS = counterbores.EPS
TAU = math.tau


def _positive_length(value):
    return _number(value) and value > 0


def _slot_geometry_issue(hole):
    if hole.kind == "Through slot" and not (
        isinstance(hole, Slot)
        and all(map(_positive_length, (hole.diameter, hole.depth, hole.span)))
        and isinstance(hole.center, tuple) and len(hole.center) == 3 and all(map(_number, hole.center))
        and _unit(hole.axis) and _unit(hole.direction)
        and abs(sum(a * b for a, b in zip(hole.axis, hole.direction))) <= 1e-8
    ):
        return "A verified through slot with a finite original frame is required."
    return ""


def _exact_slot_width(hole, tool):
    return abs(hole.diameter - tool.diameter) <= EPS


def _slot_flute_short(hole, tool):
    if tool.diameter < hole.diameter and not _exact_slot_width(hole, tool):
        return tool.flute < hole.depth
    return tool.flute + EPS < hole.depth


def _through_slot_issue(hole, tool):
    if tool.kind != "flat end mill" or tool.unit not in ("millimeters", "inches"):
        return "A flat profile with declared units is required"
    if not all(map(_positive_length, (tool.diameter, tool.flute))):
        return "Missing disk or flute dimensions"
    if tool.diameter > hole.diameter and not _exact_slot_width(hole, tool):
        return "Wider than the opening"
    if _slot_flute_short(hole, tool):
        return "Flute shorter than the opening"
    if not _exact_slot_width(hole, tool) and tool.diameter < hole.diameter / 2:
        return "Narrower than half the slot width"
    return ""


def _pocket_area(hole, radius):
    # Four corner squares minus their inscribed quarter circles.
    return hole.length * hole.width - (4 - math.pi) * radius**2


def _pocket_issue(hole, tool):
    """Require a documented flat disk narrow enough to enter the nominal outline."""
    if tool.reason:
        return tool.reason
    if tool.kind != "flat end mill" or tool.unit not in ("millimeters", "inches"):
        return "A flat profile with declared units is required"
    if not all(type(d) in (float, int) and math.isfinite(d) and d > 0
               for d in (tool.diameter, tool.flute)):
        return "Missing disk or flute dimensions"
    if tool.diameter > hole.width:
        return "Wider than the pocket"
    return ""


def _pocket_limits(hole, disk):
    # The union of all contained disk placements preserves the four side
    # lines and rounds the corners. No path, tool position or timing follows.
    return min(hole.depth, disk.flute), max(hole.radius, disk.diameter / 2)


def _pocket_volume(hole, disk, fraction):
    depth, radius = _pocket_limits(hole, disk)
    return _pocket_area(hole, radius) * (depth * fraction)


def excluded(hole, tool):
    geometry = hole.reason or _slot_geometry_issue(hole)
    if geometry:
        return geometry
    if tool.reason:
        return tool.reason
    if hole.kind == "Through slot":
        return _through_slot_issue(hole, tool)
    if hole.kind == "Pocket":
        issue = _pocket_issue(hole, tool)
        if issue:
            return issue
        depth, radius = _pocket_limits(hole, tool)
        limits = []
        if radius > hole.radius:
            limits.append("Sharp corners remain" if hole.radius == 0 else "Corner radius too large")
        if depth < hole.depth:
            limits.append(f"Flute limits depth to {depth:g} mm")
        return " · ".join(limits)
    if tool.diameter > hole.diameter + EPS:
        return "Wider than the opening"
    if tool.flute + EPS < hole.depth:
        return "Flute shorter than the opening"
    if hole.kind == "Blind slot" and abs(hole.diameter-tool.diameter) > EPS:
        return "A straight sweep needs the slot width"
    if tool.diameter * 2 + EPS < hole.diameter:
        return "One circular sweep leaves a core"
    return ""


@dataclass(frozen=True, slots=True)
class PocketResidual:
    """Final local material. The four corner wedges stop at the reach plane."""
    reach_mm: float
    depth_gap_mm: float
    radius_mm: float
    depth_mm3: float
    corners_mm3: float

    @property
    def total_mm3(self):
        return self.depth_mm3 + self.corners_mm3


def _pocket_residual(hole, disk) -> PocketResidual | None:
    if _pocket_issue(hole, disk):
        return None
    reach, radius = _pocket_limits(hole, disk)
    gap = hole.depth - reach
    # Count the full measured footprint below the reachable layers. Above
    # it only the difference between the two sets of corner arcs remains.
    # Factor r² - R² to avoid subtracting two large, nearly equal areas.
    corner_area = (4 - math.pi) * (radius - hole.radius) * (radius + hole.radius)
    return PocketResidual(reach, gap, radius, _pocket_area(hole, hole.radius) * gap,
                          corner_area * reach)


@dataclass(frozen=True)
class Choice:
    hole: Opening | Slot
    tool: Cutter | None
    ties: int
    candidates: int
    reason: str
    # Only complete coverage may populate tool, ties and candidates.
    preview: Cutter | None = None
    preview_ties: int = 0
    preview_candidates: int = 0

    @property
    def disk(self):
        return self.tool or self.preview

    @property
    def partial(self):
        return self.preview is not None

    @property
    def pocket(self):
        return not self.hole.reason and self.hole.kind == "Pocket"

    @property
    def limit_depth(self):
        if self.disk is None:
            return None
        return _pocket_limits(self.hole, self.disk)[0] if self.pocket else self.hole.depth

    @property
    def limit_radius(self):
        if self.disk is None:
            return None
        return _pocket_limits(self.hole, self.disk)[1] if self.pocket else self.hole.diameter/2

    @property
    def pocket_residual(self) -> PocketResidual | None:
        """Disjoint depth and radius limits. Never attribute an unassigned pocket."""
        if not self.pocket or self.disk is None:
            return None
        return _pocket_residual(self.hole, self.disk)

    @property
    def residual(self):
        """Nominal local volume left after playback. Unknown shapes have no value."""
        if self.hole.reason:
            return None
        if self.disk is None:
            return self.volume
        if self.partial:
            split = self.pocket_residual
            return split.total_mm3 if split else None
        return 0.

    @property
    def slot(self):
        return self.hole.kind in ("Through slot", "Blind slot")

    @property
    def blind(self):
        return not self.hole.reason and self.hole.kind in ("Blind hole", "Blind slot", "Pocket")

    @property
    def sweep(self):
        return bool(self.tool and not self.slot and not self.pocket
                    and self.tool.diameter < self.hole.diameter - EPS)

    @property
    def slot_offset_mm(self):
        """Maximum center offset in the selected nominal through-slot sweep."""
        if (self.tool is not None and self.hole.kind == "Through slot"
                and self.tool.diameter < self.hole.diameter
                and not _exact_slot_width(self.hole, self.tool)):
            return (self.hole.diameter - self.tool.diameter) / 2
        return None

    @property
    def size(self):
        # Snap machine precision roundoff at the two analytical boundaries.
        if self.disk is None:
            return 0.
        if self.pocket or self.slot_offset_mm is not None:
            return self.disk.diameter
        return max(self.hole.diameter/2, self.tool.diameter) if self.sweep else self.hole.diameter

    @property
    def volume(self):
        if self.hole.reason:
            raise ValueError("Opening volume is unknown.")
        if self.hole.kind == "Pocket":
            return _pocket_area(self.hole, self.hole.radius) * self.hole.depth
        width = self.hole.diameter
        span = self.hole.span if self.slot else 0.
        return (math.pi * (width/2)**2 + width*span) * self.hole.depth


@dataclass(frozen=True)
class Study:
    source_key: str
    geometry: str
    library: CutterLibrary
    choices: tuple[Choice, ...]
    other_faces: int
    counterbores: tuple[CounterboreAssessment, ...] = ()

    @property
    def simulated(self):
        return sum(c.tool is not None for c in self.choices)


def _checked(items, check):
    if check is None:
        yield from items
        return
    for item in items:
        check()
        yield item


@dataclass(frozen=True, slots=True)
class _FullSelection:
    tool: Cutter | None
    ties: tuple[Cutter, ...]
    candidates: int
    reasons: tuple[str, ...]


def _full_selection(hole, rows, check=None):
    """Rank one eligibility pool and keep reasons in the supplied row order."""
    reasons = tuple(excluded(hole, tool) for tool in _checked(rows, check))
    if hole.kind == "Through slot" and any(
        not reason and _exact_slot_width(hole, tool)
        for tool, reason in _checked(zip(rows, reasons, strict=True), check)
    ):
        reasons = tuple(
            reason or ("" if _exact_slot_width(hole, tool) else "An exact-width straight sweep takes priority")
            for tool, reason in _checked(zip(rows, reasons, strict=True), check)
        )
    fits = [tool for tool, reason in _checked(zip(rows, reasons, strict=True), check) if not reason]
    # Anchor the tie band at the largest eligible diameter, even if the
    # stable Fusion ID selects a slightly smaller representative.
    best = max((tool.diameter for tool in _checked(fits, check)), default=0.)
    ties = tuple(tool for tool in _checked(fits, check) if best - tool.diameter <= EPS)
    tool = min(_checked(ties, check), key=lambda tool: tool.guid, default=None)
    return _FullSelection(tool, ties, len(fits), reasons)


def _preview(hole, rows, check=None):
    """Rank incomplete disk envelopes by actual covered volume, then stable Fusion ID."""
    best_volume = 0.
    winner = None
    ties = count = 0
    for disk in _checked(rows, check):
        if _pocket_issue(hole, disk):
            continue
        count += 1
        volume = _pocket_volume(hole, disk, 1.)
        if volume > best_volume:
            winner, best_volume, ties = disk, volume, 1
        elif volume == best_volume and winner is not None:
            ties += 1
            if disk.guid < winner.guid:
                winner = disk
    return winner, ties, count


def simulate(body: Body, library: CutterLibrary) -> Study:
    """Classify every recognized feature. No selected face, tool or UI state is an input."""
    holes = scan_openings(body) + scan_slots(body)
    walls = {face for hole in holes if not hole.reason for face in hole.faces}
    return Study(body.key, body.index.geometry_digest, library, _rank(holes, library),
                 len(body.mesh["faces"]) - len(walls), counterbores.assess(body, library))


def simulate_against(body: Body, reference: Study, library: CutterLibrary, *, cancelled) -> Study:
    """Rank the observations of the active study against another cutter library."""
    def check():
        if cancelled():
            raise InterruptedError

    check()
    if reference.source_key != body.key or reference.geometry != body.index.geometry_digest:
        raise ValueError("Compare two studies of the same STEP solid.")
    choices = _rank((choice.hole for choice in reference.choices), library, check)
    whole = counterbores.assess(body, library, cancelled=cancelled)
    result = Study(reference.source_key, reference.geometry, library, choices, reference.other_faces, whole)
    check()
    return result


def _rank(holes, library, check=None):
    # A pocket's length affects the volume ranking of partial alternatives.
    # Keep occurrence and original frame independent when sharing ranking work.
    classes = {}
    has_profiles = any(not row.reason for row in _checked(library.rows, check))
    choices = []
    for h in _checked(holes, check):
        geometry = h.reason or _slot_geometry_issue(h)
        if geometry:
            choices.append(Choice(h, None, 0, 0, geometry))
            continue
        signature = (h.kind, h.diameter, h.depth, getattr(h, "radius", None),
                     getattr(h, "length", None))
        if signature not in classes:
            if (len(classes) + 1) * len(library.rows) > 1_000_000:
                raise ValueError("Too many distinct opening and tool pairs for this simulation.")
            selection = _full_selection(h, library.rows, check)
            partial = (None, 0, 0)
            if selection.tool is None and h.kind == "Pocket":
                partial = _preview(h, library.rows, check)
            classes[signature] = (selection.tool, len(selection.ties), selection.candidates, partial)
        tool, ties, count, partial = classes[signature]
        reason = ""
        if tool is None:
            if partial[0] is not None:
                reason = excluded(h, partial[0])
            elif h.kind == "Through slot":
                reason = "No eligible cutter covers the through slot in a straight or offset sweep."
            elif not has_profiles:
                reason = "The library has no supported flat cutter geometry."
            elif h.kind == "Pocket":
                reason = "No supported flat disk fits the pocket width."
                if h.radius==0:
                    reason += " Round disks also leave sharp corners."
            elif h.kind == "Blind slot":
                reason = "No eligible cutter matches the slot width for a single straight sweep."
            else:
                reason = "No eligible cutter covers the hole in a single centered or circular sweep."
        choices.append(Choice(h, tool, ties, count, reason, *partial))
    return tuple(choices)


@dataclass(frozen=True)
class Frame:
    depth: float
    angle: float | None
    offset: float | None
    removed: float
    slot_radius_mm: float | None = None
    slot_span_mm: float | None = None


def _offset_slot_frame(choice, fraction, maximum_offset):
    hole = choice.hole
    if fraction == 1.:
        return Frame(hole.depth, None, None, choice.volume, hole.diameter / 2, hole.span)

    depth = hole.depth * min(1., fraction / .35)
    r = choice.size / 2
    if fraction <= .675:
        span = hole.span * min(1., max(0., (fraction - .35) / .325))
        radius = r
        angle, center = 0., -hole.span / 2 + span
    else:
        span = hole.span
        radius = r + maximum_offset * min(1., max(0., (fraction - .675) / .325))
        # Sweeping the boundary around the spine fills the whole capsule
        # because the current center offset is at most the cutter radius.
        # The envelope supplies no single current center on that boundary.
        angle = center = None
    removed = depth * (math.pi * radius**2 + 2 * radius * span)
    return Frame(depth, angle, center, removed, radius, span)


def frame(choice: Choice, fraction: float) -> Frame:
    """Volume removed from a local opening initially assumed full.

    A pocket fills the entire disk envelope one layer at a time. There is
    no unique disk center, so the angle and offset are deliberately absent.

    For an eccentric disk, r >= offset. Every disk contains the origin.
    At a given polar angle the outermost radius comes from the nearest
    visited angle. Integrate the two endpoint lobes and full-radius sector.
    Progress is normalized animation time only.
    """
    if choice.disk is None or type(fraction) not in (float, int) or not 0 <= fraction <= 1:
        raise ValueError("Choose a supported result and a finite fraction in [0, 1].")
    if choice.pocket:
        return Frame(choice.limit_depth * fraction, None, None,
                     _pocket_volume(choice.hole, choice.disk, fraction))
    offset = choice.slot_offset_mm
    if offset is not None:
        return _offset_slot_frame(choice, fraction, offset)
    radius, depth = choice.hole.diameter/2, choice.hole.depth
    if choice.slot:
        distance = choice.hole.span * max(0., (fraction-.35)/.65)
        h = depth * min(1., fraction/.35)
        volume = (math.pi*radius**2 + 2*radius*distance)*h
        return Frame(h, 0., distance - choice.hole.span/2, volume)
    if not choice.sweep:
        return Frame(depth*fraction, 0., 0., choice.volume*fraction)
    r = choice.size/2
    a = radius - r
    h = depth * min(1., fraction/.35)
    theta = TAU * max(0., (fraction-.35)/.65)
    u = (TAU-theta)/2
    y = a*math.sin(u)
    caps = (r*r*u + a*a*math.sin(2*u)/2 + y*math.sqrt(max(0., r*r-y*y))
            + r*r*math.asin(min(1., y/r)))
    area = theta*radius*radius/2 + caps
    return Frame(h, theta, a, min(choice.volume, h*area))


def contour(choice, state, samples=96):
    """Outer boundary of the disk union in local coordinates for display."""
    if choice.disk is None:
        raise ValueError("No disk envelope is available.")
    if choice.pocket:
        r = choice.limit_radius
        dx, dy = choice.hole.length/2 - r, choice.hole.width/2 - r
        steps = max(1, samples//4)
        for quarter, (sx, sy) in enumerate(((1, 1), (-1, 1), (-1, -1), (1, -1))):
            for k in range(steps + 1):
                a = (quarter + k/steps) * math.pi/2
                yield sx*dx + r*math.cos(a), sy*dy + r*math.sin(a)
        return
    if choice.slot:
        a = -choice.hole.span / 2
        r = state.slot_radius_mm if state.slot_radius_mm is not None else choice.size / 2
        b = a + state.slot_span_mm if state.slot_span_mm is not None else state.offset
        for side, x in enumerate((b, a)):
            for i in range(samples//2 + 1):
                phi = (side - .5)*math.pi + TAU*i/samples
                yield x+r*math.cos(phi), r*math.sin(phi)
        return
    r = choice.size/2
    a = state.offset
    for i in range(samples):
        phi = TAU*i/samples
        delta = max(0., min(phi-state.angle, TAU-phi))
        extent = a*math.cos(delta) + math.sqrt(max(0., r*r - (a*math.sin(delta))**2))
        yield extent*math.cos(phi), extent*math.sin(phi)


def slot_section(choice: Choice, state: Frame):
    """Return the local axial cut limits and optional cutter tip of an offset slot."""
    if choice.slot_offset_mm is None or state.slot_radius_mm is None or state.slot_span_mm is None:
        raise ValueError("Choose an offset slot envelope.")
    a = -choice.hole.span / 2
    b = a + state.slot_span_mm
    tip_left = tip_right = None
    if state.offset is not None:
        r = choice.size / 2
        tip_left, tip_right = state.offset - r, state.offset + r
    return state.depth, tip_left, tip_right, a - state.slot_radius_mm, b + state.slot_radius_mm

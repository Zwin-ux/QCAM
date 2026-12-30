"""Connect a verified manual flat-plate history to the existing stock ledgers."""

from dataclasses import dataclass
from hashlib import sha256
import math

import design_plan
import schema
from . import design_build, drawing_stock, removal

_OUTLINE = "Stock review requires one centered, axis-aligned rectangular pad and interior through cuts."
_OPENINGS = "Use a centered horizontal slot, four equal symmetric holes, or both."
_RECEIPT = "Stock review needs the current verified design and its original build files."
_METRICS = "The verified design measurements do not match the stock drawing."
_PATTERN_TOL_MM = 1e-9
_BOUNDS_TOL_MM = 1e-7


def _symmetry(holes):
    if len(holes) != 4:
        raise ValueError(_OPENINGS)
    diameter, x, y = holes[0]["diameter"], abs(holes[0]["x"]), abs(holes[0]["y"])
    quadrants = set()
    for hole in holes:
        hx, hy = hole["x"], hole["y"]
        if (
            not hx
            or not hy
            or hole["diameter"] != diameter
            or abs(abs(hx) - x) > _PATTERN_TOL_MM
            or abs(abs(hy) - y) > _PATTERN_TOL_MM
        ):
            raise ValueError(_OPENINGS)
        quadrants.add((hx > 0, hy > 0))
    if len(quadrants) != 4:
        raise ValueError(_OPENINGS)
    return diameter, x, y


def _projection(plan):
    """Derive the canonical outline and nominal volume of every original stage."""
    pad, *cuts = plan["features"]
    if pad["shape"] != "rectangle" or "pattern" in pad or pad["x"] or pad["y"] or pad["angle"] % 90:
        raise ValueError(_OUTLINE)
    length, width = pad["width"], pad["height"]
    if pad["angle"] % 180:
        length, width = width, length
    depth = pad["depth"]
    base = dict(kind="plate", length=length, width=width, thickness=depth, corner_radius=pad["radius"])
    holes, slot, removed = [], None, []
    for cut in cuts:
        if cut["op"] != "through":
            raise ValueError(_OUTLINE)
        items = design_plan.instances(cut)
        if cut["shape"] == "circle":
            holes.extend(items)
            removed.append(len(items) * math.pi * (cut["diameter"] / 2) ** 2 * depth)
            continue
        if cut["shape"] != "slot" or slot or len(items) != 1:
            raise ValueError(_OPENINGS)
        slot = items[0]
        if slot["x"] or slot["y"] or slot["angle"] % 180:
            raise ValueError(_OPENINGS)
        a, b = slot["length"], slot["width"]
        removed.append(((a - b) * b + math.pi * (b / 2) ** 2) * depth)
    if not holes and not slot:
        raise ValueError(_OPENINGS)

    part = dict(base)
    if holes:
        diameter, x, y = _symmetry(holes)
        part.update(hole_diameter=diameter, inset_x=length / 2 - x, inset_y=width / 2 - y)
    if slot:
        part.update(slot_length=slot["length"], slot_width=slot["width"])
    part = schema.validate(part)
    blank = schema.expected(schema.validate(base))["volume_mm3"]
    expected_volumes = [blank - math.fsum(removed[:i]) for i in range(len(cuts) + 1)]
    return part, expected_volumes


def project(plan):
    """Return a fresh native stock plate spec for an eligible, validated history."""
    part, _ = _projection(design_plan.validate(plan))
    return part


def _measurements(entry, bounds, volume):
    if type(entry) is not dict or set(entry) != {"bounds_mm", "volume_mm3"}:
        raise ValueError(_RECEIPT)
    seen_bounds, seen_volume = entry["bounds_mm"], entry["volume_mm3"]
    if (
        type(seen_bounds) is not list
        or len(seen_bounds) != 6
        or not all(type(value) in (int, float) and -501 <= value <= 501 for value in seen_bounds)
        or type(seen_volume) not in (int, float)
        or not 0 < seen_volume <= 500**3 + 1
    ):
        raise ValueError(_RECEIPT)
    # A kernel measurement of the largest blank can round just above 500³.
    if any(abs(a - b) > _BOUNDS_TOL_MM for a, b in zip(seen_bounds, bounds)) or not math.isclose(
        seen_volume, volume, abs_tol=1e-7, rel_tol=1e-9
    ):
        raise ValueError(_METRICS)


@dataclass(frozen=True)
class Source:
    """Snapshot identity and projected plate from the trusted design worker."""

    plan_sha256: str
    step_sha256: str
    mesh_sha256: str
    _parameters: tuple

    @property
    def spec(self):
        return dict(self._parameters)

    def drawing(self):
        """Return existing nominal drawing stock playback for this source."""
        return drawing_stock.plan(self.spec)

    def coverage(self, report, *, library_sha256):
        """Align an independent real cutter report on this same STEP."""
        return removal.plan(self.spec, report, step_sha256=self.step_sha256, library_sha256=library_sha256)

    def current(self, plan, receipt, *, step, mesh):
        """Recheck before adopting or exporting results, using live owner artifacts."""
        try:
            return self == bind(plan, receipt, step=step, mesh=mesh)
        except ValueError:
            return False


def bind(plan, receipt, *, step, mesh):
    """Bind the active receipt returned by design_build.verify to its exact bytes.

    The receipt must come from the application's successful local design worker,
    which already checks STEP material equivalence against its exact replay.
    This boundary validates correspondence and stock eligibility.
    """
    clean = design_plan.validate(plan)
    part, stages = _projection(clean)
    if (
        type(receipt) is not dict
        or set(receipt) != {"plan", "mesh", "step", "geometry", "stages"}
        or type(receipt["stages"]) is not list
        or len(receipt["stages"]) != len(stages)
        or type(step) is not bytes
        or not 0 < len(step) <= design_build.STEP_LIMIT
        or not step.startswith(b"ISO-10303-21;")
        or type(mesh) is not bytes
        or not 0 < len(mesh) <= design_build.MESH_LIMIT
        or not mesh.startswith(b"QCM1")
    ):
        raise ValueError(_RECEIPT)
    fingerprints = (
        sha256(design_plan.dumps(clean)).hexdigest(),
        sha256(step).hexdigest(),
        sha256(mesh).hexdigest(),
    )
    if any(
        type(receipt[key]) is not str or receipt[key] != value
        for key, value in zip(("plan", "step", "mesh"), fingerprints)
    ):
        raise ValueError(_RECEIPT)
    expected = schema.expected(part)
    bounds = expected["bounds_mm"]
    for entry, volume in zip(receipt["stages"], stages):
        _measurements(entry, bounds, volume)
    _measurements(receipt["geometry"], bounds, stages[-1])
    _measurements(receipt["geometry"], bounds, expected["volume_mm3"])
    return Source(*fingerprints, tuple(part.items()))

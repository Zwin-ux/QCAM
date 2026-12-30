"""Check for material over a concentric circular seat towards model +Z."""

from copy import deepcopy
from hashlib import sha256
import math
import re
from typing import NamedTuple, Optional, TypedDict

import design_plan


FORMAT = "qcam.design.seat/1"
MAX_POCKETS = 4
MIN_GUARD_MM = 2e-6
MAX_GUARD_MM = 1e-3
_BOX_LIMIT_MM = design_plan.BOUND_MM + 1e-5
_BOX_TOL_MM = 1e-7
_VOLUME_LIMIT_MM3 = 1_000_000_001.0
_HASH = re.compile("[0-9a-f]{64}")
_INVALID_REPORT = "The seat report does not match the verified design."
_INVALID_BINDING = "The seat check requires the matching verified model and receipt."
_UNCERTAIN = {"seat_unconfirmed", "obstruction_unconfirmed", "material_near_seat_rim", "unresolved_geometry"}


class Identity(TypedDict):
    plan_sha256: str
    step_sha256: str


class Nominal(TypedDict):
    center_xy_mm: list[float]
    inner_radius_mm: float
    outer_radius_mm: float
    floor_z_mm: float
    mouth_z_mm: float


class Witness(TypedDict):
    cavity_xyz_mm: list[float]
    material_xyz_mm: list[float]


class Region(TypedDict):
    volume_mm3: float
    bounds_mm: Optional[list[float]]


class Assessment(TypedDict):
    format: str
    identity: Identity
    pocket_index: int
    status: str
    reason: str
    nominal: Optional[Nominal]
    guard_mm: Optional[float]
    overhead: Optional[Region]
    witness: Optional[Witness]


class _Seat(NamedTuple):
    x: float
    y: float
    inner: float
    outer: float
    floor: float
    mouth: float

    def nominal(self):
        return Nominal(
            center_xy_mm=[self.x, self.y],
            inner_radius_mm=self.inner,
            outer_radius_mm=self.outer,
            floor_z_mm=self.floor,
            mouth_z_mm=self.mouth,
        )


class _Binding(NamedTuple):
    identity: Identity
    bounds: list[float]
    volume: float


def _require(condition, message=_INVALID_REPORT):
    if not condition:
        raise ValueError(message)


def _keys(value, *names):
    return type(value) is dict and set(value) == set(names)


def _number(value, low, high):
    return type(value) in (int, float) and low <= value <= high


def _coordinates(values, count):
    return (
        type(values) is list
        and len(values) == count
        and all(_number(v, -_BOX_LIMIT_MM, _BOX_LIMIT_MM) for v in values)
    )


def _box(values):
    return _coordinates(values, 6) and all(lo < hi for lo, hi in zip(values, values[3:]))


def _volume_tolerance(volume):
    return max(1e-7, volume * 1e-10)


def _bind(plan, receipt):
    digest = sha256(design_plan.dumps(plan)).hexdigest()
    _require(type(receipt) is dict, _INVALID_BINDING)
    plan_digest = receipt.get("plan")
    _require(type(plan_digest) is str and plan_digest == digest, _INVALID_BINDING)
    step, body = receipt.get("step"), receipt.get("geometry")
    _require(type(step) is str and _HASH.fullmatch(step), _INVALID_BINDING)
    _require(_keys(body, "bounds_mm", "volume_mm3"), _INVALID_BINDING)
    bounds, volume = body["bounds_mm"], body["volume_mm3"]
    _require(_box(bounds) and _number(volume, 0, _VOLUME_LIMIT_MM3) and volume > 0, _INVALID_BINDING)
    capacity = math.prod(hi - lo for lo, hi in zip(bounds, bounds[3:]))
    _require(volume <= capacity + _volume_tolerance(capacity), _INVALID_BINDING)
    return _Binding(Identity(plan_sha256=digest, step_sha256=step), list(bounds), volume)


def _indexes(plan, values):
    message = "Choose one to four distinct zero-based pocket feature indexes."
    _require(type(values) in (list, tuple) and 1 <= len(values) <= MAX_POCKETS, message)
    count = len(plan["features"])
    _require(all(type(index) is int and 0 <= index < count for index in values), message)
    _require(len(set(values)) == len(values), message)
    return tuple(values)


def _seat(plan, index):
    pocket = plan["features"][index]
    if pocket["op"] != "pocket" or pocket["shape"] != "circle" or "pattern" in pocket:
        return None
    x, y = pocket["x"], pocket["y"]
    # Find actual expanded footprints so patterned coaxial bores cannot be
    # silently ignored when selecting the nominal pilot.
    pilots = [
        (feature, instance["diameter"] / 2)
        for feature in plan["features"]
        if feature["op"] == "through" and feature["shape"] == "circle"
        for instance in design_plan.instances(feature)
        if (instance["x"], instance["y"]) == (x, y)
    ]
    outer = pocket["diameter"] / 2
    if len(pilots) != 1 or "pattern" in pilots[0][0] or pilots[0][1] >= outer:
        return None
    return _Seat(x, y, pilots[0][1], outer, pocket["z"] - pocket["depth"], pocket["z"])


def candidates(plan):
    """Unpatterned round pockets with a single smaller concentric through cut."""
    return tuple(i for i in range(len(plan["features"])) if _seat(plan, i) is not None)


def _has_room(seat, guard):
    return seat.outer - guard - (seat.inner + guard) > 2 * guard and (
        seat.mouth - seat.floor > 4 * guard and seat.inner > 2 * guard
    )


def _check_model(solid, binding):
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib
    from OCP.TopAbs import TopAbs_SOLID
    from OCP.TopoDS import TopoDS_Shape

    import design_solid

    _require(
        isinstance(solid, TopoDS_Shape) and not solid.IsNull() and solid.ShapeType() == TopAbs_SOLID,
        _INVALID_BINDING,
    )
    box = Bnd_Box()
    BRepBndLib.AddOptimal_s(solid, box, False, False)
    _require(not box.IsVoid() and not box.IsOpen(), _INVALID_BINDING)
    found = list(box.Get())
    _require(
        _box(found) and max(abs(a - b) for a, b in zip(found, binding.bounds)) <= _BOX_TOL_MM,
        _INVALID_BINDING,
    )
    volume = design_solid._volume(solid)
    _require(abs(volume - binding.volume) <= _volume_tolerance(binding.volume), _INVALID_BINDING)


def _kernel_tolerance(solid):
    from OCP.BRep import BRep_Tool
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_VERTEX
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    import exact

    tolerance = exact._LINEAR_TOL_MM
    for kind, cast in (
        (TopAbs_FACE, TopoDS.Face_s),
        (TopAbs_EDGE, TopoDS.Edge_s),
        (TopAbs_VERTEX, TopoDS.Vertex_s),
    ):
        explorer = TopExp_Explorer(solid, kind)
        while explorer.More():
            value = BRep_Tool.Tolerance_s(cast(explorer.Current()))
            if not math.isfinite(value) or value < 0:
                raise ValueError("Unresolved STEP tolerance.")
            tolerance = max(tolerance, value)
            explorer.Next()
    return tolerance


def _clip(seat, solid, inner, outer, lower, upper, *, remove=False, components=None):
    import design_delta
    import design_solid
    import exact

    holes = [exact._circle_wire(seat.x, seat.y, inner)] if inner else []
    section = exact._xy_prism(exact._circle_wire(seat.x, seat.y, outer), holes, upper - lower)
    probe = design_solid._move(section, z=lower)
    result = design_solid._probe_boolean(probe, solid, remove=remove)
    region = design_delta._region(
        result, [seat.x - outer, seat.y - outer, lower, seat.x + outer, seat.y + outer, upper]
    )
    if components is not None and region["bounds_mm"] is not None:
        from OCP.Bnd import Bnd_Box
        from OCP.BRepBndLib import BRepBndLib

        # Narrow disjoint covers can fall between every spoke. Bound the
        # extra search by subregion, then confirm both points on the solid.
        for piece in design_delta._pieces(result):
            if len(components) == 8:
                break
            box = Bnd_Box()
            BRepBndLib.AddOptimal_s(piece, box, False, False)
            if not box.IsVoid() and not box.IsOpen():
                components.append(list(box.Get()))
    return region


def _slices(lo, hi):
    return (lo + (hi - lo) * fraction for fraction in (0.5, 0.25, 0.75))


def _witness(seat, guard, bounds, classify, *, radial=True):
    lo_x, lo_y, lo_z, hi_x, hi_y, hi_z = bounds
    middle = (seat.floor + seat.mouth) / 2
    inner, outer = seat.inner + guard, seat.outer - guard
    # A bounded grid in the overlap box also finds localized covers between
    # the polar spokes. Each positive report still needs actual point states.
    grid = ((x, y) for x in _slices(lo_x, hi_x) for y in _slices(lo_y, hi_y))
    polar = (
        (seat.x + radius * math.cos(turn), seat.y + radius * math.sin(turn))
        for radius in _slices(inner, outer)
        for turn in (n * math.tau / 16 for n in range(16))
    )
    for candidates in (grid, polar if radial else ()):
        for x, y in candidates:
            if not inner < math.hypot(x - seat.x, y - seat.y) < outer:
                continue
            cavity = [x, y, middle]
            if classify(*cavity) is not False or classify(x, y, seat.floor - 2 * guard) is not True:
                continue
            for z in _slices(lo_z, hi_z):
                if z > middle and classify(x, y, z) is True:
                    return Witness(cavity_xyz_mm=cavity, material_xyz_mm=[x, y, z])
    return None


def _assess(result, seat, solid, bounds, classify):
    guard = result["guard_mm"]
    inner, outer = seat.inner + guard, seat.outer - guard
    floor, mouth = seat.floor, seat.mouth
    if not _has_room(seat, guard):
        result["reason"] = "insufficient_resolution"
        return result

    # A larger, later counterbore can leave air and a floor at the old radii
    # while erasing the old wall. Check material just outside the nominal wall
    # along its full guarded height as well as the floor and pilot.
    if (
        _clip(seat, solid, inner, outer, floor + guard, mouth - guard)["bounds_mm"] is not None
        or _clip(seat, solid, inner, outer, floor - 3 * guard, floor - guard, remove=True)["bounds_mm"]
        is not None
        or _clip(seat, solid, 0, seat.inner - guard, bounds[2] - guard, bounds[5] + guard)["bounds_mm"]
        is not None
        or _clip(
            seat, solid, seat.outer + guard, seat.outer + 3 * guard, floor + guard, mouth - guard, remove=True
        )["bounds_mm"]
        is not None
    ):
        result["reason"] = "seat_unconfirmed"
        return result

    mid_x = seat.x + (inner + outer) / 2
    if (
        classify(mid_x, seat.y, (floor + mouth) / 2) is not False
        or classify(mid_x, seat.y, floor - 2 * guard) is not True
        or classify(seat.x, seat.y, floor - 2 * guard) is not False
        or classify(seat.x + seat.outer + 2 * guard, seat.y, (floor + mouth) / 2) is not True
    ):
        result["reason"] = "seat_unconfirmed"
        return result

    hi_z = bounds[5]
    if hi_z > mouth - guard:
        # Start within confirmed cavity air. This catches a cap just below
        # the nominal mouth as well as material added above the mouth.
        components = []
        roof = _clip(seat, solid, inner, outer, mouth - 2 * guard, hi_z + guard, components=components)
        if roof["bounds_mm"] is not None:
            witness = _witness(seat, guard, roof["bounds_mm"], classify)
            for piece in components:
                if witness is not None:
                    break
                if piece != roof["bounds_mm"]:
                    witness = _witness(seat, guard, piece, classify, radial=False)
            if witness is None:
                result["reason"] = "obstruction_unconfirmed"
                return result
            return dict(
                result, status="overhead", reason="material_above_cavity", overhead=roof, witness=witness
            )

    if hi_z > mouth:
        # Enlarge the radial bounds for an open result. If this intersects
        # material above the mouth, that material may lie in the guard band
        # or immediately beside the true seat. Say neither open nor covered.
        halo = _clip(seat, solid, seat.inner - guard, seat.outer + guard, floor + guard, hi_z + guard)
        if halo["bounds_mm"] is not None and halo["bounds_mm"][5] > mouth:
            result["reason"] = "material_near_seat_rim"
            return result
    return dict(
        result, status="open", reason="checked_band_clear", overhead=dict(volume_mm3=0.0, bounds_mm=None)
    )


def _entry(binding, index, seat):
    return Assessment(
        format=FORMAT,
        identity=binding.identity.copy(),
        pocket_index=index,
        status="unknown",
        reason="unsupported_seat",
        nominal=seat.nominal() if seat is not None else None,
        guard_mm=None,
        overhead=None,
        witness=None,
    )


def _setup_probes(solid, binding):
    from OCP.BRepClass3d import BRepClass3d_SolidClassifier
    from OCP.Standard import Standard_Failure
    from OCP.TopAbs import TopAbs_IN, TopAbs_OUT
    from OCP.gp import gp_Pnt

    try:
        _check_model(solid, binding)
    except Standard_Failure:
        raise ValueError(_INVALID_BINDING) from None
    try:
        tolerance = _kernel_tolerance(solid)
        guard = max(MIN_GUARD_MM, 16 * tolerance)
        if guard > MAX_GUARD_MM:
            return None, None, "kernel_tolerance_limit"
        classifier = BRepClass3d_SolidClassifier(solid)
    except (Standard_Failure, ValueError):
        return None, None, "unresolved_geometry"

    def classify(x, y, z):
        classifier.Perform(gp_Pnt(x, y, z), tolerance)
        state = classifier.State()
        if state == TopAbs_IN:
            return True
        if state == TopAbs_OUT:
            return False
        return None

    return guard, classify, None


def _probe(outcome, seat, solid, bounds, classify):
    from OCP.Standard import Standard_Failure

    try:
        return _assess(outcome, seat, solid, bounds, classify)
    except (Standard_Failure, ValueError):
        outcome["reason"] = "unresolved_geometry"
        return outcome


def assess_verified(plan, model_and_receipt, pocket_indices) -> tuple[Assessment, ...]:
    """Assess at most four explicitly requested indexes in one trusted worker build.

    Pass the untouched (reopened solid, receipt) from design_build.build_model.
    Sanity checks on volume and bounds cannot establish the provenance of a
    substituted solid. The receipt's STEP hash relies on that trusted pairing.
    No files are read, rebuilt, or published by this entry point.
    """
    plan = design_plan.validate(plan)
    indexes = _indexes(plan, pocket_indices)
    _require(type(model_and_receipt) is tuple and len(model_and_receipt) == 2, _INVALID_BINDING)
    solid, receipt = model_and_receipt
    binding = _bind(plan, receipt)
    seats = [_seat(plan, index) for index in indexes]
    entries = [_entry(binding, index, seat) for index, seat in zip(indexes, seats)]
    if all(seat is None for seat in seats):
        return tuple(entries)

    guard, classify, unavailable = _setup_probes(solid, binding)
    for position, (index, entry, seat) in enumerate(zip(indexes, entries, seats)):
        if seat is None:
            continue
        if unavailable is not None:
            entry["reason"] = unavailable
        else:
            entry["guard_mm"] = guard
            measured = _probe(entry, seat, solid, binding.bounds, classify)
            try:
                _validate(measured, binding, index, seat)
            except ValueError:
                entries[position] = dict(
                    _entry(binding, index, seat), reason="unresolved_geometry", guard_mm=guard
                )
            else:
                entries[position] = measured
    return tuple(entries)


def assess(plan, pocket_index: int) -> Assessment:
    """Rebuild and check a zero-based, unpatterned circular seat in model +Z.

    Overhead measures material above a shared-XY cavity point. Open refers
    to the guarded annular band, with rim collars and other directions
    outside the check. Invalid inputs and failed STEP rebuilds raise.
    """
    plan = design_plan.validate(plan)
    _indexes(plan, (pocket_index,))
    import design_delta

    solid, details, identity = design_delta._build(plan, design_plan.dumps(plan))
    receipt = dict(
        plan=identity["plan_sha256"],
        step=identity["step_sha256"],
        geometry={key: details[key] for key in ("bounds_mm", "volume_mm3")},
    )
    return assess_verified(plan, (solid, receipt), (pocket_index,))[0]


def _within(box, point):
    return all(lo - _BOX_TOL_MM <= value <= hi + _BOX_TOL_MM for lo, hi, value in zip(box, box[3:], point))


def _check_seat_support(seat, guard, bounds):
    outer = seat.outer + 3 * guard
    _require(_within(bounds, (seat.x - outer, seat.y - outer, seat.floor - 3 * guard)))
    _require(_within(bounds, (seat.x + outer, seat.y + outer, seat.mouth - guard)))


def _check_overhead(report, seat, guard, binding):
    material = report["overhead"]
    _require(_keys(material, "volume_mm3", "bounds_mm"))
    box, amount = material["bounds_mm"], material["volume_mm3"]
    _require(_box(box) and _number(amount, 0, _VOLUME_LIMIT_MM3) and amount > 0)
    _require(_within(binding.bounds, box[:3]) and _within(binding.bounds, box[3:]))
    outer, inner = seat.outer - guard, seat.inner + guard
    bottom, top = seat.mouth - 2 * guard, binding.bounds[5]
    envelope = (seat.x - outer, seat.y - outer, bottom, seat.x + outer, seat.y + outer, top)
    _require(_within(envelope, box[:3]) and _within(envelope, box[3:]))
    annular_volume = math.pi * (outer - inner) * (outer + inner) * (top - bottom)
    box_volume = math.prod(hi - lo for lo, hi in zip(box, box[3:]))
    capacity = min(binding.volume, annular_volume, box_volume)
    _require(capacity > 0 and amount <= capacity + _volume_tolerance(capacity))

    witness = report["witness"]
    _require(_keys(witness, "cavity_xyz_mm", "material_xyz_mm"))
    cavity, roof = witness["cavity_xyz_mm"], witness["material_xyz_mm"]
    _require(_coordinates(cavity, 3) and _coordinates(roof, 3))
    _require(cavity[:2] == roof[:2] and cavity[2] == (seat.floor + seat.mouth) / 2 < roof[2])
    distance = math.hypot(cavity[0] - seat.x, cavity[1] - seat.y)
    _require(inner < distance < outer and _within(binding.bounds, cavity) and _within(box, roof))


def _validate(report, binding, pocket_index, seat):
    _require(
        _keys(
            report,
            "format",
            "identity",
            "pocket_index",
            "status",
            "reason",
            "nominal",
            "guard_mm",
            "overhead",
            "witness",
        )
    )
    _require(type(report["format"]) is str and report["format"] == FORMAT)
    _require(type(report["pocket_index"]) is int and report["pocket_index"] == pocket_index)
    identity = report["identity"]
    _require(_keys(identity, *binding.identity) and all(type(value) is str for value in identity.values()))
    _require(identity == binding.identity)

    status, reason, guard = report["status"], report["reason"], report["guard_mm"]
    _require(type(status) is str and type(reason) is str)
    if seat is None:
        _require(status == "unknown" and reason == "unsupported_seat")
        _require(all(report[key] is None for key in ("nominal", "guard_mm", "overhead", "witness")))
        return

    nominal = report["nominal"]
    wanted = seat.nominal()
    _require(_keys(nominal, *wanted) and _coordinates(nominal["center_xy_mm"], 2))
    _require(all(type(nominal[key]) in (int, float) for key in wanted if key != "center_xy_mm"))
    _require(nominal == wanted)

    if guard is None:
        _require(status == "unknown" and reason in {"unresolved_geometry", "kernel_tolerance_limit"})
    else:
        _require(_number(guard, MIN_GUARD_MM, MAX_GUARD_MM))
        if not _has_room(seat, guard):
            _require(status == "unknown" and reason == "insufficient_resolution")
        elif status == "overhead":
            _require(reason == "material_above_cavity")
            _check_seat_support(seat, guard, binding.bounds)
            _check_overhead(report, seat, guard, binding)
        elif status == "open":
            overhead = report["overhead"]
            _require(reason == "checked_band_clear" and _keys(overhead, "volume_mm3", "bounds_mm"))
            _require(_number(overhead["volume_mm3"], 0, 0) and overhead["bounds_mm"] is None)
            _check_seat_support(seat, guard, binding.bounds)
        else:
            _require(status == "unknown" and reason in _UNCERTAIN)
    if status == "unknown":
        _require(report["overhead"] is None)
    if status != "overhead":
        _require(report["witness"] is None)


def validate_report(report, plan, receipt, pocket_index: int) -> Assessment:
    """Check one parsed report against the expected selector and verified build receipt.

    Stdlib-only. This validates binding, schema, and geometric constraints
    on the reported numbers. Only the trusted worker certifies the probes.
    The enclosing protocol must bound JSON and reject duplicate keys.
    """
    plan = design_plan.validate(plan)
    _indexes(plan, (pocket_index,))
    binding = _bind(plan, receipt)
    _validate(report, binding, pocket_index, _seat(plan, pocket_index))
    return deepcopy(report)

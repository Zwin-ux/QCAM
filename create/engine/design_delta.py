"""Measure directional material changes on verified manual CAD revisions."""

from hashlib import sha256
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Optional, TypedDict

from OCP.Bnd import Bnd_Box
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepCheck import BRepCheck_Analyzer, BRepCheck_NoError, BRepCheck_Shell
from OCP.GeomAbs import GeomAbs_Cylinder, GeomAbs_Plane
from OCP.Standard import Standard_Failure
from OCP.TopAbs import TopAbs_COMPOUND, TopAbs_COMPSOLID, TopAbs_FACE, TopAbs_SHELL, TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS, TopoDS_Iterator

import design_plan
import design_solid
import exact


class Identity(TypedDict):
    plan_sha256: str
    step_sha256: str


class Region(TypedDict):
    volume_mm3: float
    bounds_mm: Optional[list[float]]


class Delta(TypedDict):
    before: Identity
    after: Identity
    added: Region
    removed: Region
    net_volume_mm3: float


_LINEAR_MM = exact._LINEAR_TOL_MM
_STEP_LIMIT = 24 * 1024 * 1024
# These compare analytic support coordinates below the kernel's modeling tolerance.
_SUPPORT_MM = 1e-9
_SUPPORT_DIRECTION = 1e-11
_UNRESOLVED = "Couldn’t resolve the exact material difference between these designs."


def _build(plan, encoded):
    with TemporaryDirectory(prefix="qcam-design-delta-") as scratch:
        folder = Path(scratch)
        shape, receipt = design_solid.build(plan, folder)
        with (folder / "model.step").open("rb") as step:
            data = step.read(_STEP_LIMIT + 1)
        if not data or len(data) > _STEP_LIMIT:
            raise ValueError("The verified STEP exceeds the design comparison limit.")
        identity = Identity(plan_sha256=sha256(encoded).hexdigest(), step_sha256=sha256(data).hexdigest())
    return exact._one_solid(shape), receipt, identity


def _children(shape):
    children = TopoDS_Iterator(shape)
    while children.More():
        yield children.Value()
        children.Next()


def _pieces(shape):
    kind = shape.ShapeType()
    if kind == TopAbs_SOLID:
        yield TopoDS.Solid_s(shape)
    elif kind in (TopAbs_COMPOUND, TopAbs_COMPSOLID):
        for child in _children(shape):
            yield from _pieces(child)
    else:
        raise ValueError(_UNRESOLVED)


def _region(shape, outer):
    margins = Bnd_Box()
    volumes = []
    for solid in _pieces(shape):
        shells = list(_children(solid))
        if not shells or any(
            shell.ShapeType() != TopAbs_SHELL
            or BRepCheck_Shell(TopoDS.Shell_s(shell)).Closed() != BRepCheck_NoError
            for shell in shells
        ):
            raise ValueError(_UNRESOLVED)
        if not BRepCheck_Analyzer(solid, True, False, True).IsValid():
            raise ValueError(_UNRESOLVED)
        design_solid._check_manifold(solid)

        box = Bnd_Box()
        BRepBndLib.AddOptimal_s(solid, box, False, False)
        if box.IsVoid() or box.IsOpen():
            raise ValueError(_UNRESOLVED)
        limits = box.Get()
        lengths = [hi - lo for lo, hi in zip(limits, limits[3:])]
        volume = design_solid._volume(solid)
        capacity = math.prod(lengths)
        if (
            not all(math.isfinite(v) for v in limits)
            or not all(length > 0 for length in lengths)
            or not math.isfinite(volume)
            or volume <= 0
            or volume > capacity + design_solid._volume_tolerance(capacity)
        ):
            raise ValueError(_UNRESOLVED)
        margins.Add(box)
        volumes.append(volume)

    if not volumes:
        return Region(volume_mm3=0.0, bounds_mm=None)
    bounds = [value or 0.0 for value in margins.Get()]
    if any(bounds[i] < outer[i] - _LINEAR_MM or bounds[i + 3] > outer[i + 3] + _LINEAR_MM for i in range(3)):
        raise ValueError(_UNRESOLVED)
    return Region(volume_mm3=math.fsum(volumes), bounds_mm=bounds)


def _supports(shape):
    # Manual CAD extrudes its sketch along Z. Compare the underlying planes
    # and cylinders even when two equivalent build histories partition a face
    # differently or choose a different STEP seam.
    faces = TopExp_Explorer(shape, TopAbs_FACE)
    while faces.More():
        face = BRepAdaptor_Surface(TopoDS.Face_s(faces.Current()))
        if face.GetType() == GeomAbs_Plane:
            plane = face.Plane()
            normal = plane.Axis().Direction().Coord()
            head = next(value for value in normal if abs(value) > _SUPPORT_DIRECTION)
            unit = tuple(value if head > 0 else -value for value in normal)
            offset = math.fsum(a * b for a, b in zip(unit, plane.Location().Coord()))
            yield (unit, (offset,))
        elif face.GetType() == GeomAbs_Cylinder:
            cylinder = face.Cylinder()
            axis = cylinder.Axis()
            if math.hypot(*axis.Direction().Coord()[:2]) > _SUPPORT_DIRECTION:
                raise ValueError(_UNRESOLVED)
            yield ((), (*axis.Location().Coord()[:2], cylinder.Radius()))
        else:
            raise ValueError(_UNRESOLVED)
        faces.Next()


def _matches(left, right):
    directions, coords = left
    other_directions, other_coords = right
    return (
        len(directions) == len(other_directions)
        and math.dist(directions, other_directions) <= _SUPPORT_DIRECTION
        and math.dist(coords, other_coords) <= _SUPPORT_MM
    )


def _same_supports(before, after):
    left = set(_supports(before))
    right = set(_supports(after))
    return all(any(_matches(a, b) for b in right) for a in left - right) and all(
        any(_matches(a, b) for a in left) for b in right - left
    )


def _partition(before, after, old, new):
    # Check both set directions directly. Neither value derives from
    # subtraction of two stock-sized masses.
    a, b = old["bounds_mm"], new["bounds_mm"]
    gain_shape = design_solid._boolean(BRepAlgoAPI_Cut, after, before)
    loss_shape = design_solid._boolean(BRepAlgoAPI_Cut, before, after)
    added = _region(gain_shape, b)
    removed = _region(loss_shape, a)
    old_volume, new_volume = old["volume_mm3"], new["volume_mm3"]
    gain, loss = added["volume_mm3"], removed["volume_mm3"]
    net = math.fsum((gain, -loss))
    common = design_solid._boolean(BRepAlgoAPI_Common, before, after)
    try:
        overlap = _region(common, a)
    except design_solid._IncompleteTopology:
        # Two valid bores can touch only in the intersection of the revisions.
        # Discard that nonmanifold intermediate. Require a separately checked
        # union and prove both differences against it instead.
        outer = [(min if i < 3 else max)(lo, hi) for i, (lo, hi) in enumerate(zip(a, b))]
        union = _region(design_solid._boolean(BRepAlgoAPI_Fuse, before, after), outer)
        box = union["bounds_mm"]
        if box is None or any(abs(x - y) > _LINEAR_MM for x, y in zip(box, outer)):
            raise ValueError(_UNRESOLVED)
        combined = union["volume_mm3"]
        first, second = math.fsum((combined, -old_volume, -gain)), math.fsum((combined, -new_volume, -loss))
    else:
        if overlap["bounds_mm"] and any(
            overlap["bounds_mm"][i] < b[i] - _LINEAR_MM or overlap["bounds_mm"][i + 3] > b[i + 3] + _LINEAR_MM
            for i in range(3)
        ):
            raise ValueError(_UNRESOLVED)
        shared = overlap["volume_mm3"]
        first, second = math.fsum((old_volume, -shared, -loss)), math.fsum((new_volume, -shared, -gain))
    for residual in (first, second, math.fsum((new_volume, -old_volume, -net))):
        # Only the consistency check can scale with stock. Report both local
        # volumes, including tiny ones, directly from their own BReps.
        if abs(residual) > design_solid._volume_tolerance(old_volume, new_volume):
            raise ValueError(_UNRESOLVED)
    return added, removed, net, dict(added=gain_shape, removed=loss_shape)


def measure_verified(baseline, revision):
    """Use the two freshly reopened solids from design_solid.build and retain their difference shapes.

    Each entry carries the solid, its measurements and its checked plan and STEP hashes.
    No file or display mesh can substitute for a solid.
    """
    before, old, old_id = baseline
    after, new, new_id = revision
    try:
        added, removed, net, shapes = _partition(before, after, old, new)
        if added["bounds_mm"] is None and removed["bounds_mm"] is None:
            if old_id["step_sha256"] != new_id["step_sha256"] and not _same_supports(before, after):
                raise ValueError(_UNRESOLVED)
        return Delta(before=old_id, after=new_id, added=added, removed=removed, net_volume_mm3=net), shapes
    except (RuntimeError, OSError, Standard_Failure, OverflowError):
        raise ValueError(_UNRESOLVED) from None


def compare(before_plan, after_plan) -> Delta:
    """Rebuild two plans and measure the exact CAD difference in their shared XYZ frame.

    An empty region has zero volume and no bounds. A region may contain multiple
    solids; its bounds enclose their union. Measurements are at OCCT's native
    geometric precision. Invalid plans and unresolved differences raise ValueError.
    """
    plans = [design_plan.validate(plan) for plan in (before_plan, after_plan)]
    try:
        before, after = [_build(plan, design_plan.dumps(plan)) for plan in plans]
        return measure_verified(before, after)[0]
    except (RuntimeError, OSError, Standard_Failure, OverflowError):
        raise ValueError(_UNRESOLVED) from None

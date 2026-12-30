"""Continuous linear translation check for two imported solids, in millimetres."""
from collections import deque
import math

from OCP.BOPAlgo import BOPAlgo_BOP, BOPAlgo_COMMON
from OCP.BRep import BRep_Tool
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_SOLID, TopAbs_VERTEX
from OCP.TopExp import TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.gp import gp_Trsf, gp_Vec


def _require(valid):
    if not valid:
        raise ValueError("Unresolved solid translation")


def _volume(shape):
    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, props, True, True, False)
    volume = props.Mass()
    _require(math.isfinite(volume) and volume > 0)
    return volume


def _pose(moving, fixed, offset, band, maximum):
    transform = gp_Trsf()
    transform.SetTranslation(gp_Vec(*offset))
    placed = moving.Moved(TopLoc_Location(transform))

    # Check the solid interiors even when the two boundaries are disjoint.
    op = BOPAlgo_BOP()
    op.SetOperation(BOPAlgo_COMMON)
    op.SetNonDestructive(True)
    op.SetRunParallel(False)
    op.AddArgument(placed)
    op.AddTool(fixed)
    op.Perform()
    _require(not op.HasErrors() and not op.HasWarnings())
    common = op.Shape()
    _require(not common.IsNull() and BRepCheck_Analyzer(common).IsValid())
    if TopExp_Explorer(common, TopAbs_SOLID).More():
        shared = _volume(common)
        _require(shared <= maximum * (1 + 1e-6))
        props = GProp_GProps()
        BRepGProp.SurfaceProperties_s(common, props)
        area = props.Mass()
        _require(math.isfinite(area) and area > 0)
        if shared > max(1e-6, area * band):
            return 0., None, shared, common
        return 0., None, None, None  # Thin sliver inside the review band.

    query = BRepExtrema_DistShapeShape(placed, fixed)
    _require(query.IsDone() and query.NbSolution() > 0 and not query.InnerSolution())
    gap = query.Value()
    points = [list(query.PointOnShape1(1).Coord()), list(query.PointOnShape2(1).Coord())]
    _require(math.isfinite(gap) and gap >= 0 and abs(math.dist(*points) - gap) <= band)
    return gap, points, None, None


def check_sweep(moving, obstacle, start, end, *, max_evaluations=65, on_overlap=None):
    """Check fixed-orientation XYZ translations from start to end, inclusive.

    Report a positive common solid at one sampled fraction, or a distance
    lower bound covering every interval, subject to the kernel's tolerances.
    The closest sampled pair need not be the global minimum. An overlap is
    never a first-hit claim. The optional callback receives the witness solid.
    """
    result = dict(status="unassessed", fraction=None, gap=None, volume=None,
                  points=None, lower_bound=None, evaluations=0, band_mm=None)
    try:
        _require(type(max_evaluations) is int and 1 <= max_evaluations <= 1025)
        for point in (start, end):
            _require(isinstance(point, (tuple, list)) and len(point) == 3
                     and all(type(x) in (float, int) and math.isfinite(x) and abs(x) < 1e8
                             for x in point))
        shapes = moving, obstacle
        for shape in shapes:
            _require(not shape.IsNull() and shape.ShapeType() == TopAbs_SOLID
                     and BRepCheck_Analyzer(shape).IsValid())
        tolerances = [BRep_Tool.MaxTolerance_s(s, k) for s in shapes
                      for k in (TopAbs_VERTEX, TopAbs_EDGE, TopAbs_FACE)]
        _require(all(math.isfinite(t) and t >= 0 for t in tolerances))
        band = max(0.0001, 2 * max(tolerances))
        result["band_mm"] = band
        maximum = min(map(_volume, shapes))
        length = math.dist(start, end)

        def sample(t):
            offset = [a + t * (b - a) for a, b in zip(start, end)]
            result["evaluations"] += 1
            gap, points, volume, common = _pose(moving, obstacle, offset, band, maximum)
            if volume is not None or result["gap"] is None or gap < result["gap"]:
                result.update(fraction=t, gap=gap, points=points, volume=volume)
            if common is not None:
                result["status"] = "overlap"
                if on_overlap is not None:
                    try:
                        on_overlap(common)
                    except Exception:
                        pass  # Optional display failure cannot change measured evidence.
            return gap

        left = sample(0.)
        if result["status"] == "overlap":
            return result
        if length and max_evaluations == 1:
            result["status"] = "uncertain"
            return result
        right = sample(1.) if length else left
        if result["status"] == "overlap":
            return result
        pending = deque([(0., 1., left, right)])
        lower = math.inf
        unresolved = False
        while pending:
            a, b, ga, gb = pending.popleft()
            span = length * (b - a)
            # Rigid translation is 1-Lipschitz in distance. At every point,
            # twice the gap is at least ga + gb - span, by adding the two
            # endpoint inequalities. Reserve the full topology band as error.
            _require(abs(ga - gb) <= span + 2 * band)
            bound = min(ga, gb, (ga + gb - span) / 2) - band
            if bound > 0:
                lower = min(lower, bound)
                continue
            if span <= band or result["evaluations"] >= max_evaluations:
                unresolved = True
                continue
            mid = (a + b) / 2
            gap = sample(mid)
            if result["status"] == "overlap":
                return result
            pending.extend(((a, mid, ga, gap), (mid, b, gap, gb)))
        if unresolved:
            result["status"] = "uncertain"
        else:
            result.update(status="separated", lower_bound=lower)
    except Exception:
        # Geometry exceptions and invalid inputs cannot establish separation.
        result.update(status="unassessed", fraction=None, gap=None, points=None, volume=None)
    return result

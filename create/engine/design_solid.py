"""Build one verified exact solid from a validated, ordered sketch feature plan."""

import math
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TypedDict

from OCP.Bnd import Bnd_Box
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
from OCP.BRepCheck import BRepCheck_Analyzer, BRepCheck_NoError, BRepCheck_Shell
from OCP.BRepGProp import BRepGProp
from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec
from OCP.GProp import GProp_GProps
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_Reader
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_SHELL, TopAbs_SOLID, TopAbs_VERTEX
from OCP.TopExp import TopExp, TopExp_Explorer
from OCP.TopoDS import TopoDS, TopoDS_Iterator, TopoDS_Shape
from OCP.TopTools import (
    TopTools_IndexedDataMapOfShapeListOfShape,
    TopTools_IndexedMapOfShape,
    TopTools_ListOfShape,
)

import design_plan
import exact


class _IncompleteTopology(ValueError):
    """A later copy in the same feature may resolve this contact."""


class Stage(TypedDict):
    volume_mm3: float
    bounds_mm: list[float]


class Result(Stage):
    solids: int
    stages: list[Stage]


_Z = gp_Ax1(gp_Pnt(), gp_Dir(0, 0, 1))
_LINEAR_MM = exact._LINEAR_TOL_MM
_VOLUME_MM3 = 1e-7
_VOLUME_REL = 1e-10
_THROUGH_MARGIN_MM = 0.5


def _move(shape, x=0.0, y=0.0, z=0.0, angle=0.0):
    if not (angle or x or y or z):
        return shape
    transform = gp_Trsf()
    if angle:
        transform.SetRotation(_Z, math.radians(angle))
    transform.SetTranslationPart(gp_Vec(x, y, z))
    return BRepBuilderAPI_Transform(shape, transform, False).Shape()


def _rectangle(width, height, radius):
    if radius * 2 != min(width, height):
        return exact._plate_outline(width / 2, height / 2, radius), 0.0
    if width == height:
        return exact._circle_wire(0.0, 0.0, radius), 0.0
    return exact._capsule(max(width, height), min(width, height)), 90.0 if width < height else 0.0


def _polygon(points):
    # Accommodate either traversal while keeping the extrusion's outer wire CCW.
    x0, y0 = points[0]
    offsets = [(x - x0, y - y0) for x, y in points]
    area2 = math.fsum(ax * by - ay * bx for (ax, ay), (bx, by) in zip(offsets, offsets[1:] + offsets[:1]))
    if area2 == 0:
        raise ValueError("Use a polygon with a nonzero enclosed area.")
    ordered = points if area2 > 0 else reversed(points)
    return exact._polygon([gp_Pnt(x, y, 0.0) for x, y in ordered])


def _extrude(feature, before):
    op, shape = feature["op"], feature["shape"]
    if op == "through":
        lo, hi = before["bounds_mm"][2], before["bounds_mm"][5]
        z, depth = lo - _THROUGH_MARGIN_MM, hi - lo + 2 * _THROUGH_MARGIN_MM
    else:
        depth = feature["depth"]
        z = feature["z"] if op == "pad" else feature["z"] - depth
    angle = feature.get("angle", 0.0)
    if shape == "rectangle":
        outline, turn = _rectangle(feature["width"], feature["height"], feature["radius"])
        angle += turn
    elif shape == "circle":
        outline = exact._circle_wire(0.0, 0.0, feature["diameter"] / 2)
    elif shape == "slot":
        length, width = feature["length"], feature["width"]
        outline = (
            exact._circle_wire(0.0, 0.0, width / 2) if length == width else exact._capsule(length, width)
        )
    else:
        outline = _polygon(feature["points"])
    prism = exact._xy_prism(outline, [], depth)
    return _move(prism, feature.get("x", 0.0), feature.get("y", 0.0), z, angle)


def _volume(shape):
    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, props, 1e-10, True, False)
    return props.Mass()


def _check_manifold(solid):
    # A seam can use the same face twice. Count uses, not distinct faces.
    edge_faces = TopTools_IndexedDataMapOfShapeListOfShape()
    TopExp.MapShapesAndAncestors_s(solid, TopAbs_EDGE, TopAbs_FACE, edge_faces)
    faces = TopTools_IndexedMapOfShape()
    vertices = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(solid, TopAbs_FACE, faces)
    TopExp.MapShapes_s(solid, TopAbs_VERTEX, vertices)
    fans = [{} for _ in range(vertices.Extent())]
    for i in range(1, edge_faces.Extent() + 1):
        uses = edge_faces.FindFromIndex(i)
        if uses.Extent() != 2:
            raise _IncompleteTopology(
                "The solid has a nonmanifold edge. Leave a gap or overlap the features."
            )
        # Iterate the vertex children directly. ListOfShape iteration is costly
        # in the pinned binding, particularly on patterns of through holes.
        a, b = faces.FindIndex(uses.First()), faces.FindIndex(uses.Last())
        ends = TopoDS_Iterator(edge_faces.FindKey(i))
        if not (a and b and ends.More()):
            raise ValueError("The solid has an incomplete edge.")
        while ends.More():
            index = vertices.FindIndex(ends.Value())
            if not index:
                raise ValueError("The solid has an invalid edge endpoint.")
            adjacent = fans[index - 1]
            adjacent.setdefault(a, set()).add(b)
            adjacent.setdefault(b, set()).add(a)
            ends.Next()

    # A vertex must meet one connected fan of faces, even when every edge
    # separately has two uses. Opposed bores can otherwise touch at one point.
    for adjacent in fans:
        if not adjacent:
            raise ValueError("The solid has an isolated vertex.")
        pending = [next(iter(adjacent))]
        while pending:
            face = pending.pop()
            pending.extend(adjacent.pop(face, ()))
        if adjacent:
            raise _IncompleteTopology(
                "The solid has a nonmanifold vertex. Leave a gap or overlap the features."
            )


def _measure(shape):
    try:
        selected = exact._one_solid(shape)
    except RuntimeError:
        if not shape.IsNull():
            solids = TopExp_Explorer(shape, TopAbs_SOLID)
            if solids.More():
                solids.Next()
                if solids.More():
                    raise _IncompleteTopology("The result must be one solid.") from None
        raise
    solid = TopoDS.Solid_s(selected)
    shells = TopoDS_Iterator(solid)
    if not shells.More() or shells.Value().ShapeType() != TopAbs_SHELL:
        raise ValueError("Expected one closed shell.")
    check = BRepCheck_Shell(TopoDS.Shell_s(shells.Value()))
    if check.Closed() != BRepCheck_NoError:
        raise ValueError("The solid has an open shell.")
    shells.Next()
    if shells.More():
        while shells.More():
            shell = shells.Value()
            if (
                shell.ShapeType() != TopAbs_SHELL
                or BRepCheck_Shell(TopoDS.Shell_s(shell)).Closed() != BRepCheck_NoError
            ):
                raise ValueError("The solid has an open shell.")
            shells.Next()
        raise _IncompleteTopology("The solid has an enclosed void.")
    if not BRepCheck_Analyzer(solid, True, False, True).IsValid():
        raise ValueError("The solid failed geometry and topology checks.")
    _check_manifold(solid)
    box = Bnd_Box()
    BRepBndLib.AddOptimal_s(solid, box, False, False)
    bounds = list(box.Get())
    volume = _volume(solid)
    if (
        not all(map(math.isfinite, bounds))
        or any(lo >= hi for lo, hi in zip(bounds, bounds[3:]))
        or not math.isfinite(volume)
        or volume <= _VOLUME_MM3
    ):
        raise ValueError("The solid must have finite extents and positive volume.")
    capacity = math.prod(hi - lo for lo, hi in zip(bounds, bounds[3:]))
    if volume > capacity + _volume_tolerance(volume):
        raise ValueError("The solid volume exceeds its bounding volume.")
    return solid, {"volume_mm3": volume, "bounds_mm": bounds}


def _volume_tolerance(*volumes):
    return max(_VOLUME_MM3, _VOLUME_REL * max(volumes))


def _boolean(operation_type, left, right, *, simplify=False):
    arguments, tools = TopTools_ListOfShape(), TopTools_ListOfShape()
    arguments.Append(left)
    tools.Append(right)
    operation = operation_type()
    operation.SetArguments(arguments)
    operation.SetTools(tools)
    operation.SetRunParallel(False)
    operation.SetNonDestructive(True)
    operation.Build()
    if not operation.IsDone() or operation.Shape().IsNull():
        raise ValueError("The solid operation could not resolve this interface.")
    if simplify:
        operation.SimplifyResult(True, True, exact._ANGULAR_TOL)
    return operation.Shape()


def _probe_boolean(left, right, *, remove=False):
    """Measurement only. Surface kernel warnings before classifying an empty result."""
    from OCP.BOPAlgo import BOPAlgo_BOP, BOPAlgo_COMMON, BOPAlgo_CUT

    operation = BOPAlgo_BOP()
    operation.AddArgument(left)
    operation.AddTool(right)
    operation.SetRunParallel(False)
    operation.SetNonDestructive(True)
    operation.SetOperation(BOPAlgo_CUT if remove else BOPAlgo_COMMON)
    operation.Perform()
    if operation.HasErrors() or operation.HasWarnings() or operation.Shape().IsNull():
        raise ValueError("This intersection could not be measured reliably.")
    return operation.Shape()


def _instance(solid, before, prism, tool, op):
    if solid is None:
        return prism, tool
    operation = BRepAlgoAPI_Fuse if op == "pad" else BRepAlgoAPI_Cut
    updated, after = _measure(_boolean(operation, solid, prism, simplify=True))
    previous_volume, next_volume = before["volume_mm3"], after["volume_mm3"]
    tool_volume = tool["volume_mm3"]
    tolerance = _volume_tolerance(previous_volume, next_volume, tool_volume)
    delta = next_volume - previous_volume if op == "pad" else previous_volume - next_volume
    if delta <= tolerance:
        raise ValueError("This instance does not change enough material to verify.")
    if delta > tool_volume + tolerance:
        raise ValueError("The material change exceeds the sketch extrusion volume.")
    original, actual = before["bounds_mm"], after["bounds_mm"]
    if op == "pad":
        added = tool["bounds_mm"]
        envelope = [choose(original[i], added[i]) for i, choose in enumerate((min,) * 3 + (max,) * 3)]
        if not _bounds_match(actual, envelope):
            raise ValueError("The pad extents disagree with the sketch and the existing body.")
    elif any(
        actual[i] < original[i] - _LINEAR_MM or actual[i + 3] > original[i + 3] + _LINEAR_MM for i in range(3)
    ):
        raise ValueError("A cut extended the body outside its previous bounds.")
    return updated, after


def _bounds_match(left, right):
    return all(abs(a - b) <= _LINEAR_MM for a, b in zip(left, right))


def _separated(a, b):
    # Cheap rejection only. Contacting or overlapping boxes still require OCCT.
    left, right = a["bounds_mm"], b["bounds_mm"]
    return any(left[i] > right[i + 3] + _LINEAR_MM or right[i] > left[i + 3] + _LINEAR_MM for i in range(3))


def _model(plan):
    solid = before = None
    stages = []
    for number, feature in enumerate(plan["features"], 1):
        op = feature["op"]
        if solid is None and op != "pad":
            raise ValueError("Feature 1 must add a pad before cuts.")
        pending = []
        for item, instance in enumerate(design_plan.instances(feature), 1):
            try:
                prism, tool = _measure(_extrude(instance, before))
            except (RuntimeError, ValueError):
                raise ValueError(
                    f"Feature {number}, instance {item}. Could not form a valid sketch extrusion."
                ) from None
            pending.append((item, prism, tool))

        # A neighbouring copy can join a pad, fill a pinched contact, or trim
        # a piece that would otherwise split off. Try other copies against the
        # last valid solid and retry only once others have made progress.
        while pending:
            later = []
            reasons = {}
            for item, prism, tool in pending:
                if op == "pad" and before and _separated(before, tool):
                    later.append((item, prism, tool))
                    reasons[item] = "The result must be one solid."
                    continue
                try:
                    solid, before = _instance(solid, before, prism, tool, op)
                except _IncompleteTopology as error:
                    later.append((item, prism, tool))
                    reasons[item] = str(error)
                except RuntimeError:
                    # An unclassified kernel failure is not a pending contact.
                    raise ValueError(
                        f"Feature {number}, instance {item}. The result must be one solid."
                    ) from None
                except ValueError as error:
                    raise ValueError(f"Feature {number}, instance {item}. {error}") from None
            if len(later) == len(pending):
                first = later[0][0]
                raise ValueError(f"Feature {number}, instance {first}. {reasons[first]}")
            pending = later
        stages.append(before)
    return solid, stages


def _readback(working, staged, expected):
    reader = STEPControl_Reader()
    if reader.ReadFile(str(staged)) != IFSelect_RetDone:
        raise RuntimeError("The STEP could not be read back.")
    if reader.NbRootsForTransfer() != 1 or reader.TransferRoots() != 1:
        raise RuntimeError("The STEP could not be read back as one model.")
    solid, result = _measure(reader.OneShape())
    target_volume, actual_volume = expected["volume_mm3"], result["volume_mm3"]
    tolerance = _volume_tolerance(target_volume, actual_volume)
    if (
        not _bounds_match(expected["bounds_mm"], result["bounds_mm"])
        or abs(target_volume - actual_volume) > tolerance
    ):
        raise RuntimeError("The STEP extents or volume differ from the built solid.")
    # Integrate the actual excess and missing regions instead of subtracting
    # two large masses. A small moved feature must not inherit stock-size slack.
    for original, other in ((working, solid), (solid, working)):
        residual = _volume(_boolean(BRepAlgoAPI_Cut, original, other))
        if not math.isfinite(residual) or abs(residual) > _VOLUME_MM3:
            raise RuntimeError("The reopened STEP material differs from the built solid.")
    return solid, result


def build(plan, destination: Path) -> tuple[TopoDS_Shape, Result]:
    """Publish only the verified STEP and return the same reopened solid for display."""
    plan = design_plan.validate(plan)
    try:
        if (
            destination.is_symlink()
            or not destination.is_dir()
            or next(destination.iterdir(), None) is not None
        ):
            raise ValueError("Choose an existing empty directory for the STEP.")
        with TemporaryDirectory(dir=destination) as temporary:
            directory = Path(temporary)
            staged = directory / "model.step"
            with exact._step_session():
                working, stages = _model(plan)
                exact._write_step(working, staged)
                reopened, result = _readback(working, staged, stages[-1])
            if any(path != directory for path in destination.iterdir()):
                raise ValueError("The STEP destination changed during the build.")
            os.link(staged, destination / "model.step")
            return reopened, dict(result, solids=1, stages=stages)
    except OSError:
        raise RuntimeError("The STEP output directory could not be used.") from None

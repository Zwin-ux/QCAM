"""Rebuild one bore, side or through slot in a private, isolated STEP reader."""
from dataclasses import dataclass, replace
import hashlib
import json
import math
from pathlib import Path
import re
import sys

from OCP.BOPAlgo import BOPAlgo_BOP, BOPAlgo_CUT, BOPAlgo_FUSE
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepBuilderAPI import (BRepBuilderAPI_Copy, BRepBuilderAPI_MakeEdge,
                                BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakeWire)
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepGProp import BRepGProp
from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder, BRepPrimAPI_MakePrism
from OCP.BRepTools import BRepTools
from OCP.GC import GC_MakeArcOfCircle
from OCP.GeomAbs import GeomAbs_Circle, GeomAbs_Line
from OCP.GProp import GProp_GProps
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt, gp_Vec
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer
from OCP.ShapeUpgrade import ShapeUpgrade_UnifySameDomain
from OCP.TopAbs import TopAbs_COMPOUND, TopAbs_REVERSED, TopAbs_SHELL, TopAbs_SOLID, TopAbs_WIRE
from OCP.TopoDS import TopoDS, TopoDS_Iterator

sys.path.insert(0, str(Path(__file__).resolve().parent))
from step_engine import EPS, Topology, box, dot, objects, read_solid, step_bytes


_ANGLE = 1e-8
_MAX_LENGTH = 100000
_SLOT_FIELDS = {"faces", "midpoint_mm", "axis", "direction", "width_mm", "depth_mm", "length_mm"}
_UNVERIFIED_SLOT = "The selected walls do not form one complete through slot"


def _require(condition, message=_UNVERIFIED_SLOT):
    if not condition:
        raise ValueError(message)


def _unique_object(pairs):
    record = {}
    for key, value in pairs:
        _require(key not in record, "Duplicate edit field")
        record[key] = value
    return record


def _number(value, limit=sys.float_info.max):
    return type(value) in (int, float) and -limit <= value <= limit


def _vector(value, limit=sys.float_info.max):
    return type(value) is list and len(value) == 3 and all(_number(x, limit) for x in value)


def _slot_request(request):
    _require(set(request) == {"source", "slot", "length_mm"}, "Invalid slot edit fields")
    slot = request["slot"]
    _require(type(slot) is dict and set(slot) == _SLOT_FIELDS, "Invalid slot witness fields")
    ids = slot["faces"]
    _require(type(ids) is list and len(ids) == 4
             and all(type(i) is int and 0 <= i < 4000 for i in ids)
             and ids == sorted(set(ids)), "Invalid slot wall indices")
    _require(_vector(slot["midpoint_mm"]), "Invalid slot midpoint")
    axis, direction = slot["axis"], slot["direction"]
    _require(all(_vector(v, 2) and abs(math.hypot(*v) - 1) <= 1e-9 for v in (axis, direction))
             and abs(dot(axis, direction)) <= _ANGLE, "Invalid slot axes")
    width, depth, original, length = (slot["width_mm"], slot["depth_mm"], slot["length_mm"],
                                      request["length_mm"])
    _require(all(_number(value, _MAX_LENGTH) for value in (width, depth, original, length))
             and min(width, depth) > EPS and original - width > EPS and length > original + EPS,
             "Invalid slot dimensions")


def _delta(a, b):
    return tuple(x - y for x, y in zip(a, b))


def _offset(point, direction, distance):
    return tuple(p + distance * d for p, d in zip(point, direction))


def _parallel(a, b):
    return min(math.dist(a, b), math.dist(a, tuple(-x for x in b))) <= _ANGLE


def _same_points(a, b, c, d):
    return ((math.dist(a, c) <= EPS and math.dist(b, d) <= EPS)
            or (math.dist(b, c) <= EPS and math.dist(a, d) <= EPS))


@dataclass(frozen=True)
class _Slot:
    midpoint: tuple
    axis: tuple
    direction: tuple
    radius: float
    depth: float
    span: float

    def profile(self, axial_offset):
        """Cap centers and their tangent endpoints on either straight side."""
        mid = _offset(self.midpoint, self.axis, axial_offset)
        across = gp_Dir(*self.axis).Crossed(gp_Dir(*self.direction)).Coord()
        centers = tuple(_offset(mid, self.direction, sign * self.span / 2) for sign in (-1, 1))
        sides = tuple(tuple(_offset(p, across, sign * self.radius) for p in centers)
                      for sign in (-1, 1))
        return across, centers, sides


def _exterior_planes(topology, bounds):
    sides = {}
    for i, face in enumerate(topology.meta):
        if face["kind"] != "Plane" or not topology.exterior.Contains(topology.faces[i]):
            continue
        normal = face["normal"]
        axis = max(range(3), key=lambda j: abs(normal[j]))
        positive = normal[axis] > 0
        principal = tuple((1.0 if positive else -1.0) if j == axis else 0.0 for j in range(3))
        expected = list(bounds)
        expected[axis] = expected[axis + 3] = bounds[axis + 3 * positive]
        if math.dist(normal, principal) <= _ANGLE and math.dist(face["bounds"], expected) <= EPS:
            _require((axis, positive) not in sides, "The plate exterior is split")
            sides[axis, positive] = i
    _require(len(sides) == 6, "The plate needs six rectangular exterior planes")
    return frozenset(sides.values())


def _inner_wires(topology, skin):
    face = topology.faces[skin]
    outer = BRepTools.OuterWire_s(face)
    wires = objects(face, TopAbs_WIRE)
    for i in range(1, wires.Extent() + 1):
        wire = TopoDS.Wire_s(wires.FindKey(i))
        if not wire.IsSame(outer):
            yield topology.edge_ids(wire)


def _slot_rims(topology, walls, caps, exterior):
    """Index a shared edge for each wall pair and prove both complete skin wires."""
    neighbors = {}
    for i in walls + caps:
        face = topology.faces[i]
        edges = topology.boundary[i]
        _require(topology.exterior.Contains(face) and len(edges) == 4 and edges == topology.outer[i]
                 and objects(face, TopAbs_WIRE).Extent() == 1
                 and all(not BRep_Tool.IsClosed_s(topology.edge(edge), face) for edge in edges))
        adjacent = {topology.neighbor(i, edge): edge for edge in edges}
        adjacent_walls = caps if i in walls else walls
        _require(len(adjacent) == 4 and None not in adjacent
                 and set(adjacent_walls).issubset(adjacent))
        neighbors[i] = adjacent
    skins = tuple(sorted(set(neighbors[walls[0]]) - set(caps)))
    _require(len(skins) == 2 and exterior.issuperset(skins)
             and all(set(skins).issubset(adjacent) for adjacent in neighbors.values()))
    for skin in skins:
        rim = {adjacent[skin] for adjacent in neighbors.values()}
        _require(len(rim) == 4 and sum(wire == rim for wire in _inner_wires(topology, skin)) == 1)
    return skins, neighbors


def _ends(curve):
    first, last = curve.FirstParameter(), curve.LastParameter()
    return curve.Value(first).Coord(), curve.Value(last).Coord()


def _line_between(curve, a, b):
    return curve.GetType() == GeomAbs_Line and _same_points(*_ends(curve), a, b)


def _measure_slot(topology, ids, exterior):
    _require(all(0 <= i < len(topology.faces) for i in ids))
    walls = tuple(i for i in ids if topology.meta[i]["kind"] == "Plane")
    caps = tuple(i for i in ids if topology.meta[i]["kind"] == "Cylinder")
    _require(len(walls) == len(caps) == 2)
    skins, neighbors = _slot_rims(topology, walls, caps, exterior)
    low, high = skins
    axis = tuple(topology.meta[high]["normal"])
    _require(math.dist(axis, tuple(-d for d in topology.meta[low]["normal"])) <= _ANGLE)
    planes = {i: BRepAdaptor_Surface(topology.faces[i]).Plane().Location().Coord() for i in skins}
    depth = dot(_delta(planes[high], planes[low]), axis)
    arcs = {(cap, skin): BRepAdaptor_Curve(topology.edge(neighbors[cap][skin]))
            for cap in caps for skin in skins}
    _require(all(curve.GetType() == GeomAbs_Circle for curve in arcs.values()))
    first, last = [arcs[cap, low].Circle().Location().Coord() for cap in caps]
    span = math.dist(first, last)
    radius = arcs[caps[0], low].Circle().Radius()
    _require(min(span, depth, 2 * radius) > EPS)
    direction = tuple(d / span for d in _delta(last, first))
    _require(abs(dot(axis, direction)) <= _ANGLE)
    halfway = _offset(_offset(first, direction, span / 2), axis, depth / 2)
    slot = _Slot(halfway, axis, direction, radius, depth, span)

    profiles = {skin: slot.profile(axial_offset)
                for skin, axial_offset in zip(skins, (-depth / 2, depth / 2))}
    across = profiles[low][0]
    # Order the planar sides by inward normal to match the profile endpoints.
    walls = tuple(sorted(walls, key=lambda i: -dot(topology.meta[i]["normal"], across)))
    for j, (sign, i) in enumerate(zip((1, -1), walls)):
        info = topology.meta[i]
        _require(math.dist(info["normal"], tuple(sign * x for x in across)) <= _ANGLE
                 and math.isclose(info["area"], span * depth, rel_tol=1e-8, abs_tol=EPS))
        for skin in skins:
            line = BRepAdaptor_Curve(topology.edge(neighbors[i][skin]))
            _require(_line_between(line, *profiles[skin][2][j]))
        for k, cap in enumerate(caps):
            line = BRepAdaptor_Curve(topology.edge(neighbors[i][cap]))
            _require(_line_between(line, profiles[low][2][j][k], profiles[high][2][j][k]))

    for k, cap in enumerate(caps):
        face = topology.faces[cap]
        surface = BRepAdaptor_Surface(face)
        cylinder = surface.Cylinder()
        centerline = cylinder.Axis()
        _require(face.Orientation() == TopAbs_REVERSED
                 and _parallel(centerline.Direction().Coord(), axis)
                 and abs(cylinder.Radius() - radius) <= EPS
                 and abs(surface.LastUParameter() - surface.FirstUParameter() - math.pi) <= _ANGLE
                 and abs(surface.LastVParameter() - surface.FirstVParameter() - depth) <= EPS
                 and math.isclose(topology.meta[cap]["area"], math.pi * radius * depth,
                                  rel_tol=1e-8, abs_tol=EPS))
        for skin in skins:
            _, centers, sides = profiles[skin]
            center = centers[k]
            curve = arcs[cap, skin]
            circle = curve.Circle()
            first, last = curve.FirstParameter(), curve.LastParameter()
            offset = _delta(center, centerline.Location().Coord())
            tip = _offset(center, direction, (-1, 1)[k] * radius)
            _require(math.dist(offset, _offset((0, 0, 0), axis, dot(offset, axis))) <= EPS
                     and abs(dot(_delta(center, planes[skin]), axis)) <= EPS
                     and abs(circle.Radius() - radius) <= EPS
                     and _parallel(circle.Axis().Direction().Coord(), axis)
                     and math.dist(circle.Location().Coord(), center) <= EPS
                     and abs(last - first - math.pi) <= _ANGLE
                     and _same_points(*_ends(curve), sides[0][k], sides[1][k])
                     and math.dist(curve.Value((first + last) / 2).Coord(), tip) <= EPS)
    return slot


def _single_closed_solid(shape):
    while not shape.IsNull() and shape.ShapeType() == TopAbs_COMPOUND:
        children = TopoDS_Iterator(shape)
        if not children.More():
            raise ValueError("Missing result solid")
        shape = children.Value()
        children.Next()
        if children.More():
            raise ValueError("Unexpected result bodies")
    if shape.IsNull() or shape.ShapeType() != TopAbs_SOLID:
        raise ValueError("Expected one result solid")
    shells = objects(shape, TopAbs_SHELL)
    if (shells.Extent() != 1 or not BRep_Tool.IsClosed_s(shells.FindKey(1))
            or not BRepCheck_Analyzer(shape).IsValid()):
        raise ValueError("Result solid must be valid and closed")
    return shape


def _slot_matches(slot, reference):
    return (math.dist(slot.midpoint, reference.midpoint) <= EPS
            and _parallel(slot.axis, reference.axis)
            and _parallel(slot.direction, reference.direction)
            and abs(2 * (slot.radius - reference.radius)) <= EPS
            and abs(slot.depth - reference.depth) <= EPS
            and abs(slot.span - reference.span) <= EPS)


def _slot_prism(slot, *, extra=1.):
    _, (left, right), ((a, b), (d, c)) = slot.profile(-slot.depth / 2 - extra)
    right_tip = _offset(right, slot.direction, slot.radius)
    left_tip = _offset(left, slot.direction, -slot.radius)
    segments = [BRepBuilderAPI_MakeEdge(gp_Pnt(*a), gp_Pnt(*b)),
                BRepBuilderAPI_MakeEdge(GC_MakeArcOfCircle(
                    gp_Pnt(*b), gp_Pnt(*right_tip), gp_Pnt(*c)).Value()),
                BRepBuilderAPI_MakeEdge(gp_Pnt(*c), gp_Pnt(*d)),
                BRepBuilderAPI_MakeEdge(GC_MakeArcOfCircle(
                    gp_Pnt(*d), gp_Pnt(*left_tip), gp_Pnt(*a)).Value())]
    wire = BRepBuilderAPI_MakeWire()
    for edge in segments:
        _require(edge.IsDone(), "Could not construct the new slot profile")
        wire.Add(edge.Edge())
    _require(wire.IsDone(), "Could not close the new slot profile")
    face = BRepBuilderAPI_MakeFace(wire.Wire(), True)
    _require(face.IsDone(), "Could not form the new slot cutting face")
    vector = gp_Vec(*(a * (slot.depth + 2 * extra) for a in slot.axis))
    prism = BRepPrimAPI_MakePrism(face.Face(), vector, True, True)
    _require(prism.IsDone(), "Could not extrude the slot through both faces")
    return _single_closed_solid(prism.Shape())


def _slot_boolean(solid, prism, method):
    operation = BOPAlgo_BOP()
    operation.SetOperation(method)
    operation.SetNonDestructive(True)
    operation.SetRunParallel(False)
    operation.AddArgument(solid)
    operation.AddTool(prism)
    operation.Perform()
    _require(not operation.HasErrors() and not operation.HasWarnings(),
             "Could not join the original slot" if method == BOPAlgo_FUSE else "Slot cut failed")
    unified = ShapeUpgrade_UnifySameDomain(_single_closed_solid(operation.Shape()), True, True, False)
    unified.Build()
    return _single_closed_solid(unified.Shape())


def _slot_blank(solid, slot, count):
    # Directly subtracting almost coincident caps can leave narrow edges
    # beside the old tangent points, even on analytic STEP input. Close
    # only the verified four-wall void on the working copy. Check both
    # skins and the exact filled volume before cutting the replacement.
    working = BRepBuilderAPI_Copy(solid, True, False).Shape()
    blank = _slot_boolean(working, _slot_prism(slot, extra=0.), BOPAlgo_FUSE)
    topology = Topology(blank)
    bounds = box(solid)
    _exterior_planes(topology, bounds)
    volume = slot.depth * slot.radius * (2 * slot.span + math.pi * slot.radius)
    _require(len(topology.faces) == count - 4 and math.dist(box(blank), bounds) <= EPS
             and math.isclose(_volume(blank) - _volume(solid), volume, abs_tol=EPS, rel_tol=1e-8),
             "Could not verify the original slot volume")
    return blank


def _lengthen_slot(solid, topology, reference, length):
    solid = _single_closed_solid(solid)
    bounds = box(solid)
    exterior = _exterior_planes(topology, bounds)
    original = _measure_slot(topology, reference["faces"], exterior)
    width = reference["width_mm"]
    expected = _Slot(tuple(reference["midpoint_mm"]), tuple(reference["axis"]),
                     tuple(reference["direction"]), width / 2, reference["depth_mm"],
                     reference["length_mm"] - width)
    _require(_slot_matches(original, expected)
             and abs(original.span + 2 * original.radius - reference["length_mm"]) <= EPS,
             "The original slot witness does not match the transferred faces")
    updated = replace(original, span=length - 2 * original.radius)
    _require(updated.span > original.span + EPS, "The slot requires a longer overall length")

    _, centers, _ = updated.profile(0)
    plane = tuple(i for i in range(3) if abs(updated.axis[i]) < _ANGLE)
    margin = updated.radius + EPS
    _require(len(plane) == 2 and all(bounds[i] + margin < p[i] < bounds[i + 3] - margin
                                    for p in centers for i in plane), "The slot reaches the plate edge")
    blank = _slot_blank(solid, original, len(topology.faces))
    result = _slot_boolean(blank, _slot_prism(updated), BOPAlgo_CUT)
    removed = 2 * original.radius * original.depth * (updated.span - original.span)
    return result, updated, removed


def _volume(shape):
    properties = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, properties)
    return properties.Mass()


def _verify_slot_export(raw, before, face_count, slot, removed):
    after, _ = read_solid(raw)
    after = _single_closed_solid(after)
    bounds = box(before)
    target_volume = _volume(after)
    delta = _volume(before) - target_volume
    _require(math.dist(bounds, box(after)) <= EPS and target_volume > 0 and delta > 0
             and math.isclose(delta, removed, abs_tol=EPS, rel_tol=1e-8),
             "The reimported plate has unexpected bounds or volume")
    topology = Topology(after)
    _require(len(topology.faces) == face_count, "The reimported plate has unexpected faces")
    exterior = _exterior_planes(topology, bounds)
    # Face IDs are local to each transfer. Inspect the inner wires on one
    # reimported skin to find the measured slot at its new span.
    skins = [i for i in sorted(exterior) if _parallel(topology.meta[i]["normal"], slot.axis)]
    _require(len(skins) == 2, "The reimported plate needs two intact skins")
    skin = skins[0]
    matches = 0
    for wire in _inner_wires(topology, skin):
        if len(wire) != 4:
            continue
        walls = {topology.neighbor(skin, edge) for edge in wire}
        if len(walls) != 4 or None in walls:
            continue
        try:
            candidate = _measure_slot(topology, tuple(sorted(walls)), exterior)
        except ValueError:
            continue
        matches += _slot_matches(candidate, slot)
    _require(matches == 1, "The reimported STEP does not preserve the selected slot")


def _move(solid, topology, reference, offset):
    # Resolve the oriented support again in the transferred, untouched B-rep.
    if (type(offset) not in (int, float) or not math.isfinite(offset)
            or not EPS < abs(offset) <= 100000):
        raise ValueError("Invalid face offset")
    matches = [i for i, face in enumerate(topology.meta)
               if face["kind"] == "Plane" and topology.exterior.Contains(topology.faces[i])
               and math.dist(face["normal"], reference["normal"]) <= EPS
               and math.dist(face["bounds"], reference["bounds"]) <= EPS
               and abs(face["area"] - reference["area"]) <= EPS]
    if len(matches) != 1:
        raise ValueError("Cannot uniquely resolve the original end on the transferred solid")
    face = matches[0]
    if topology.boundary[face] != topology.outer[face] or len(topology.outer[face]) != 4:
        raise ValueError("The original end requires a single outer wire with four edges")

    vector = gp_Vec(*(offset * a for a in topology.meta[face]["normal"]))
    prism = BRepPrimAPI_MakePrism(topology.faces[face], vector, True, True)
    if not prism.IsDone():
        raise ValueError("Could not sweep the original end face")
    operation = BOPAlgo_BOP()
    operation.SetOperation(BOPAlgo_FUSE if offset > 0 else BOPAlgo_CUT)
    operation.SetNonDestructive(True)
    operation.SetRunParallel(False)
    operation.AddArgument(solid)
    operation.AddTool(prism.Shape())
    operation.Perform()
    if operation.HasErrors() or operation.HasWarnings():
        raise ValueError("End edit failed")
    unified = ShapeUpgrade_UnifySameDomain(_single_closed_solid(operation.Shape()), True, True, False)
    unified.Build()
    return _single_closed_solid(unified.Shape())


def cut(request, solid, topology):
    if "face" in request:
        return _move(solid, topology, request["face"], request["offset"])
    i = request["wall"]
    if (type(i) is not int or not 0 <= i < len(topology.meta)
            or topology.meta[i]["kind"] != "Cylinder"):
        raise ValueError("Missing cylindrical wall")
    # Derive the axis and both rims again from the source B-rep.
    bore = topology.bore(i)
    diameter = request["diameter"]
    if (not bore or bore["kind"] != "Through hole"
            or type(diameter) not in (int, float) or not bore["diameter"] < diameter <= 100000):
        raise ValueError("Invalid bore")
    axis = bore["axis"]
    base = [p - (bore["depth"] + 1.) * a for p, a in zip(bore["center"], axis)]
    frame = gp_Ax2(gp_Pnt(*base), gp_Dir(*axis))
    # Extend beyond both skins to avoid coincident end faces.
    cylinder = BRepPrimAPI_MakeCylinder(frame, diameter / 2, bore["depth"] + 2.).Shape()
    op = BOPAlgo_BOP()
    op.SetOperation(BOPAlgo_CUT)
    op.SetNonDestructive(True)
    op.SetRunParallel(False)
    op.AddArgument(solid)
    op.AddTool(cylinder)
    op.Perform()
    if op.HasErrors() or op.HasWarnings():
        raise ValueError("Cut failed")
    shape = op.Shape()
    if (shape.IsNull() or objects(shape, TopAbs_SOLID).Extent() != 1
            or not BRepCheck_Analyzer(shape).IsValid()):
        raise ValueError("Invalid result")
    return shape


def main():
    with Path("edit.json").open("rb") as source:
        encoded = source.read(4097)
    _require(len(encoded) <= 4096, "Plate edit request is too large")
    request = json.loads(encoded, object_pairs_hook=_unique_object)
    _require(type(request) is dict, "Invalid plate edit request")
    is_slot = "slot" in request
    if is_slot:
        _slot_request(request)
    raw = step_bytes(Path("source.step"))
    _require(request.get("source") == "step:" + hashlib.sha256(raw).hexdigest(), "Source mismatch")
    solid, _ = read_solid(raw)
    topology = Topology(solid)
    if is_slot:
        shape, slot, removed = _lengthen_slot(solid, topology, request["slot"], request["length_mm"])
    else:
        shape = cut(request, solid, topology)
    writer = STEPControl_Writer()
    if (writer.Transfer(shape, STEPControl_AsIs) != IFSelect_RetDone
            or writer.Write("variant.step") != IFSelect_RetDone):
        raise ValueError("STEP transfer failed")
    # Strip local identity and use a constant writer timestamp for reproducible
    # bytes. Only this new export is normalized. Never modify the original.
    head, sep, tail = step_bytes(Path("variant.step")).partition(b"ENDSEC;")
    head, count = re.subn(
        rb"FILE_NAME\('[^']*','[^']*',\s*\(\s*'[^']*'\s*\),\s*\(\s*'[^']*'\s*\),",
        b"FILE_NAME('QCAM variant.step','2000-01-01T00:00:00',(''),(''),", head)
    if not sep or count != 1:
        raise ValueError("Unexpected STEP header")
    exported = head + sep + tail
    if is_slot:
        _verify_slot_export(exported, solid, len(topology.faces), slot, removed)
    with Path("QCAM variant.step").open("xb") as output:
        output.write(exported)


if __name__ == "__main__":
    main()

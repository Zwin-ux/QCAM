"""Measure one exact STEP pair in a private, short-lived reader process."""
import hashlib
from importlib.metadata import PackageNotFoundError, version
import json
import math
from pathlib import Path
import sys

from OCP.BOPAlgo import BOPAlgo_BOP, BOPAlgo_COMMON, BOPAlgo_CUT, BOPAlgo_PaveFiller
from OCP.BRep import BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.BRepGProp import BRepGProp
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.GProp import GProp_GProps
from OCP.TopAbs import (TopAbs_COMPOUND, TopAbs_EDGE, TopAbs_FACE, TopAbs_REVERSED,
                        TopAbs_SHELL, TopAbs_SOLID, TopAbs_VERTEX)
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS, TopoDS_Iterator
from OCP.gp import gp_Trsf, gp_Vec

sys.path.insert(0, str(Path(__file__).resolve().parent))
from difference_evidence import assessable, contains, receipt
from step_engine import MAX_RESULT, Rejected, box, describe, objects, read_solid, step_bytes


_REQUEST_LIMIT = 8192
_REPLY_LIMIT = 5 * 1024 * 1024
_COMPONENT_LIMIT = 128
_VERTEX_LIMIT = 45000
_TRIANGLE_LIMIT = 30000
_COORD_LIMIT = 1e8
_BOX_EPS = 1e-5
_FIELDS = ("vertices", "triangles", "edges", "faces", "features")


class _Failure(ValueError):
    def __init__(self, code):
        self.code = code


def _require(ok, code=3):
    if not ok:
        raise _Failure(code)


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _unique(fields):
    result = dict(fields)
    _require(len(result) == len(fields), 2)
    return result


def _number(value, limit=_COORD_LIMIT):
    return type(value) in (float, int) and math.isfinite(value) and abs(value) <= limit


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _solid(shape):
    _require(not shape.IsNull() and shape.ShapeType() == TopAbs_SOLID
             and BRepCheck_Analyzer(shape).IsValid())
    shells = objects(shape, TopAbs_SHELL)
    _require(shells.Extent() > 0 and all(BRep_Tool.IsClosed_s(shells.FindKey(i))
                                        for i in range(1, shells.Extent() + 1)))
    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, props, True, True, False)
    value = props.Mass()
    _require(math.isfinite(value) and value > 0)
    return value


def _balanced(left, right):
    # Same balance allowance as the client, in cubic millimetres.
    return abs(left - right) <= max(1e-6, 64 * math.ulp(max(abs(left), abs(right))))


def _load(name, expected):
    raw = step_bytes(Path(name))
    digest = _digest(raw)
    _require(type(expected) is dict and expected.get("key") == "step:" + digest
             and expected.get("length") == len(raw), 2)
    shape, unit = read_solid(raw)
    mass = _solid(shape)
    model = describe(shape, unit)
    # Match the normal reader's display data limit and ReviewIndex digest.
    model["step_id"] = digest
    display = json.dumps(model, separators=(",", ":"), allow_nan=False)
    _require(len(display) <= MAX_RESULT, 4)
    geometry = {key: model[key] for key in _FIELDS}
    indexed = json.dumps(geometry, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                         allow_nan=False).encode("utf-8")
    evidence = dict(key="step:" + digest, geometry=_digest(indexed),
                    unit=unit, size=model["size"], bounds=model["bounds"], volume=model["volume"],
                    faces=len(model["faces"]), length=len(raw))
    _require(_canonical(expected) == _canonical(evidence), 2)
    _require(_balanced(mass, evidence["volume"]))
    faces = _faces(shape)
    _require(len(faces) == evidence["faces"])
    return shape, faces, model["faces"]


def _faces(shape):
    indexed = objects(shape, TopAbs_FACE)
    return tuple(indexed.FindKey(i) for i in range(1, indexed.Extent() + 1))


def _place(shape, faces, offset):
    if not any(offset):
        return shape, faces
    translation = gp_Trsf()
    translation.SetTranslation(gp_Vec(*offset))
    location = TopLoc_Location(translation)
    placed = shape.Moved(location)
    moved = tuple(face.Moved(location) for face in faces)
    indexed = objects(placed, TopAbs_FACE)
    _require(indexed.Extent() == len(moved)
             and {indexed.FindIndex(face) for face in moved} == set(range(1, len(moved) + 1)))
    return placed, moved


def _intersections(before, after):
    filler = BOPAlgo_PaveFiller()
    filler.SetNonDestructive(True)
    filler.SetRunParallel(False)
    filler.AddArgument(before)
    filler.AddArgument(after)
    filler.Perform()
    _require(not filler.HasErrors() and not filler.HasWarnings())
    return filler


def _boolean(operation, argument, tool, filler, *, history):
    op = BOPAlgo_BOP()
    op.SetOperation(operation)
    op.SetNonDestructive(True)
    op.SetRunParallel(False)
    op.SetToFillHistory(history)
    op.AddArgument(argument)
    op.AddTool(tool)
    op.PerformWithFiller(filler)
    _require(not op.HasErrors() and not op.HasWarnings() and not op.Shape().IsNull())
    return op


def _components(shape, limit=None):
    """Accept only solids and their compound wrappers, also allowing a true empty result."""
    pending = [shape]
    solids = []
    while pending:
        candidate = pending.pop()
        if candidate.ShapeType() == TopAbs_SOLID:
            solids.append(candidate)
            _require(limit is None or len(solids) <= limit, 4)
        else:
            _require(candidate.ShapeType() == TopAbs_COMPOUND)
            children = TopoDS_Iterator(candidate)
            while children.More():
                pending.append(children.Value())
                children.Next()
    return solids


def _measurement(shape, band):
    volume = _solid(shape)
    props = GProp_GProps()
    BRepGProp.SurfaceProperties_s(shape, props)
    area = props.Mass()
    _require(math.isfinite(area) and area > 0 and volume > max(1e-6, area * band))
    bounds = box(shape)
    spans = [bounds[i + 3] - bounds[i] for i in range(3)]
    _require(all(map(_number, bounds)) and min(spans) > 0)
    capacity = math.prod(spans)
    _require(volume <= capacity or _balanced(volume, capacity))
    return volume, bounds


def _contained(point, bounds):
    return all(bounds[i] - _BOX_EPS <= value <= bounds[i + 3] + _BOX_EPS
               for i, value in enumerate(point))


def _provenance(op, solids, sources):
    """Translate unchanged/modified/generated BRep faces back to each source's local IDs."""
    history = op.History()
    _require(history is not None)
    result_faces = objects(op.Shape(), TopAbs_FACE)
    component_by_face = {}
    for component, solid in enumerate(solids):
        for face in _faces(solid):
            key = result_faces.FindIndex(face)
            _require(key > 0)
            component_by_face.setdefault(key, set()).add(component)
    for source in sources:
        related = [set() for _ in solids]
        for index, face in enumerate(source):
            candidates = [face]
            for linked in (history.Modified(face), history.Generated(face)):
                # The OCP iterator has significant setup cost even for empty lists.
                count = linked.Extent()
                if count == 1:
                    candidates.append(linked.First())
                elif count > 1:
                    candidates.extend(linked)
            for candidate in candidates:
                if candidate.ShapeType() == TopAbs_FACE:
                    key = result_faces.FindIndex(candidate)
                    for component in component_by_face.get(key, ()):
                        related[component].add(index)
        yield [tuple(sorted(faces)) for faces in related]


def _cut(argument, tool, filler, faces, bounds, band, limit):
    op = _boolean(BOPAlgo_CUT, argument, tool, filler, history=True)
    solids = _components(op.Shape(), limit)
    if not solids:
        return []
    measured = [_measurement(solid, band) for solid in solids]
    before_faces, after_faces = _provenance(op, solids, faces)
    entries = []
    for solid, (volume, region), old, new in zip(solids, measured, before_faces, after_faces):
        _require(_contained(region[:3], bounds) and _contained(region[3:], bounds))
        entries.append((dict(volume_mm3=volume, bounds_mm=region, before_faces=old, after_faces=new,
                             vertices=(), triangles=()), solid))
    entries.sort(key=lambda pair: (pair[0]["bounds_mm"], pair[0]["volume_mm3"],
                                   pair[0]["before_faces"], pair[0]["after_faces"]))
    return entries


def _common(before, after, filler, band):
    op = _boolean(BOPAlgo_COMMON, before, after, filler, history=False)
    solids = _components(op.Shape())
    if solids:
        return math.fsum(_measurement(solid, band)[0] for solid in solids)
    query = BRepExtrema_DistShapeShape(before, after)
    _require(query.IsDone() and query.NbSolution() > 0 and not query.InnerSolution()
             and math.isfinite(query.Value()) and query.Value() > band)
    return 0.


def _mesh(shape, bounds, vertex_limit, triangle_limit):
    """Optional drawing data on an independent copy, after exact measurements and history."""
    display = BRepBuilderAPI_Copy(shape, False, False).Shape()
    if display.IsNull() or not BRepMesh_IncrementalMesh(display, 0.025, False, 0.27, False).IsDone():
        return (), ()
    xyz, tri = [], []
    for source in _faces(display):
        face = TopoDS.Face_s(source)
        location = TopLoc_Location()
        mesh = BRep_Tool.Triangulation_s(face, location)
        if (not mesh or not mesh.NbTriangles() or mesh.NbNodes() + len(xyz) // 3 > vertex_limit
                or mesh.NbTriangles() + len(tri) // 3 > triangle_limit):
            return (), ()
        base = len(xyz) // 3 - 1
        transform = location.Transformation()
        for j in range(1, mesh.NbNodes() + 1):
            point = mesh.Node(j).Transformed(transform).Coord()
            if not all(map(_number, point)) or not _contained(point, bounds):
                return (), ()
            xyz.extend(point)
        for j in range(1, mesh.NbTriangles() + 1):
            a, b, c = mesh.Triangle(j).Get()
            if a == b or b == c or a == c or not all(1 <= i <= mesh.NbNodes() for i in (a, b, c)):
                return (), ()
            if face.Orientation() == TopAbs_REVERSED:
                b, c = c, b
            tri.extend((base + a, base + b, base + c))
    return (xyz, tri) if tri else ((), ())


def _draw_components(entries):
    vertices, triangles = _VERTEX_LIMIT, _TRIANGLE_LIMIT
    for record, shape in entries:
        try:
            xyz, tri = _mesh(shape, record["bounds_mm"], vertices, triangles)
        except (RuntimeError, ValueError, ArithmeticError):
            continue
        vertices -= len(xyz) // 3
        triangles -= len(tri) // 3
        record.update(vertices=xyz, triangles=tri)


def _measure(pair, before, before_faces, fixed, after, after_faces, moving):
    offset = pair["offset"]
    after, after_faces = _place(after, after_faces, offset)
    tolerances = [BRep_Tool.MaxTolerance_s(shape, kind) for shape in (before, after)
                  for kind in (TopAbs_VERTEX, TopAbs_EDGE, TopAbs_FACE)]
    _require(all(_number(t) and t >= 0 for t in tolerances))
    band = max(0.0001, 2 * max(tolerances))
    _require(band <= _COORD_LIMIT)

    start, finish = pair["before"], pair["after"]
    bounds = tuple(n + offset[i % 3] for i, n in enumerate(finish["bounds"]))
    _require(assessable(start["bounds"], bounds, offset, band, fixed, moving))
    faces = (before_faces, after_faces)
    # Compute the intersections once. Each Boolean builds and measures its own
    # result topology with the specified arguments, tools and operation.
    filler = _intersections(before, after)
    added = _cut(after, before, filler, faces, bounds, band, _COMPONENT_LIMIT)
    removed = _cut(before, after, filler, faces, start["bounds"], band, _COMPONENT_LIMIT - len(added))
    shared = _common(before, after, filler, band)
    excess = math.fsum(record["volume_mm3"] for record, _ in added)
    shortfall = math.fsum(record["volume_mm3"] for record, _ in removed)
    v0, v1 = start["volume"], finish["volume"]
    overlap = math.prod(max(0., min(start["bounds"][i + 3], bounds[i + 3])
                            - max(start["bounds"][i], bounds[i])) for i in range(3))
    for value, capacity in ((shared, min(v0, v1, overlap)), (shortfall, v0), (excess, v1)):
        _require(math.isfinite(value) and value >= 0
                 and (value <= capacity or _balanced(value, capacity)))
    _require(_balanced(v0, shared + shortfall) and _balanced(v1, shared + excess)
             and _balanced(v1 - v0, excess - shortfall)
             and (shared > 0 or (excess > 0 and shortfall > 0)))
    _require(excess > 0 or contains(start["bounds"], bounds))
    _require(shortfall > 0 or contains(bounds, start["bounds"]))
    if start["key"] == finish["key"] and not any(offset):
        _require(excess == 0 and shortfall == 0)

    _draw_components(added + removed)
    return dict(before_key=start["key"], before_geometry=start["geometry"], after_key=finish["key"],
                after_geometry=finish["geometry"], offset=offset, before_mm3=v0, after_mm3=v1,
                added_mm3=excess, removed_mm3=shortfall, shared_mm3=shared, band_mm=band,
                added=[record for record, _ in added], removed=[record for record, _ in removed])


def _main():
    try:
        _require(sys.flags.isolated and sys.dont_write_bytecode
                 and version("cadquery-ocp") == "7.7.2", 1)
    except PackageNotFoundError:
        raise _Failure(1) from None
    with Path("request.json").open("rb") as stream:
        request = stream.read(_REQUEST_LIMIT + 1)
    _require(0 < len(request) <= _REQUEST_LIMIT, 4)
    pair = json.loads(request, object_pairs_hook=_unique)
    directory = Path(__file__).resolve().parent
    _require(type(pair) is dict and pair.keys() == {"schema", "before", "after", "offset", "worker", "reader", "checks"}
             and pair["schema"] == "qcam.solid-difference/1"
             and request == _canonical(pair).encode("ascii"), 2)
    _require(pair["worker"] == _digest(Path(__file__).read_bytes())
             and pair["checks"] == _digest((directory / "difference_evidence.py").read_bytes())
             and pair["reader"] == _digest((directory / "step_engine.py").read_bytes()), 1)
    offset = pair["offset"]
    _require(type(offset) is list and len(offset) == 3
             and all(type(n) is float and _number(n, 100000) for n in offset), 2)
    before = _load("before.step", pair["before"])
    after = _load("after.step", pair["after"])
    result = _measure(pair, *before, *after)
    result["request_id"] = _digest(request)
    result["_receipt"] = receipt(result)
    data = json.dumps(result, separators=(",", ":"), allow_nan=False).encode("ascii")
    _require(len(data) <= _REPLY_LIMIT, 4)
    with Path("result.json").open("xb") as stream:
        stream.write(data)


if __name__ == "__main__":
    try:
        _main()
    except _Failure as exc:
        sys.exit(exc.code)
    except Rejected as exc:
        sys.exit(4 if any(term in str(exc) for term in ("4,000 faces", "180,000 triangles")) else 3)
    except (ValueError, RuntimeError, ArithmeticError, KeyError, TypeError, OSError, IndexError, RecursionError):
        sys.exit(3)

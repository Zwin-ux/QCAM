"""One static pair per process. The caller supplies two private STEP snapshots."""
import hashlib
import json
import math
from pathlib import Path
import sys

from OCP.BOPAlgo import BOPAlgo_BOP, BOPAlgo_COMMON
from OCP.BRep import BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.BRepGProp import BRepGProp
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.TopAbs import TopAbs_REVERSED
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS
from OCP.GProp import GProp_GProps
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_SOLID, TopAbs_VERTEX
from OCP.gp import gp_Trsf

sys.path.insert(0, str(Path(__file__).resolve().parent))
from step_engine import objects, read_solid, step_bytes


def require(ok):
    if not ok:
        raise ValueError("Unresolved solid pair")


def load(name, key):
    raw = step_bytes(Path(name))
    require("step:" + hashlib.sha256(raw).hexdigest() == key)
    shape, _ = read_solid(raw)
    return shape


def volume(shape):
    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, props, True, True, False)
    value = props.Mass()
    require(math.isfinite(value) and value > 0)
    return value


def common_display(shape):
    """Only the Boolean common, in the primary file frame. No bounds proxy."""
    if not BRepMesh_IncrementalMesh(shape, .015, False, .22, False).IsDone():
        return {}
    faces = objects(shape, TopAbs_FACE)
    vertices, triangles = [], []
    for i in range(1, faces.Extent()+1):
        face = TopoDS.Face_s(faces.FindKey(i))
        loc = TopLoc_Location()
        mesh = BRep_Tool.Triangulation_s(face, loc)
        if (not mesh or not mesh.NbTriangles()
                or len(triangles)//3 + mesh.NbTriangles() > 30000
                or len(vertices)//3 + mesh.NbNodes() > 45000):
            return {}
        base = len(vertices)//3 - 1
        transform = loc.Transformation()
        for j in range(1, mesh.NbNodes()+1):
            vertices.extend(mesh.Node(j).Transformed(transform).Coord())
        for j in range(1, mesh.NbTriangles()+1):
            a,b,c = mesh.Triangle(j).Get()
            if face.Orientation() == TopAbs_REVERSED:
                b,c = c,b
            triangles.extend((base+a,base+b,base+c))
    return dict(vertices=vertices, triangles=triangles) if triangles else {}


def measure(primary, placed):
    # A review band in model units, widened for loose source topology.
    tolerances = [BRep_Tool.MaxTolerance_s(s, k) for s in (primary, placed)
                  for k in (TopAbs_VERTEX, TopAbs_EDGE, TopAbs_FACE)]
    require(all(math.isfinite(t) and t >= 0 for t in tolerances))
    band = max(0.0001, 2 * max(tolerances))
    maximum = min(volume(primary), volume(placed))
    op = BOPAlgo_BOP()
    op.SetOperation(BOPAlgo_COMMON)
    op.SetNonDestructive(True)
    op.SetRunParallel(False)
    op.AddArgument(primary)
    op.AddTool(placed)
    op.Perform()
    require(not op.HasErrors() and not op.HasWarnings())
    common = op.Shape()
    require(not common.IsNull() and BRepCheck_Analyzer(common).IsValid())
    count = objects(common, TopAbs_SOLID).Extent()
    if count:
        shared = volume(common)
        require(shared <= maximum * (1 + 1e-6))
        props = GProp_GProps()
        BRepGProp.SurfaceProperties_s(common, props)
        area = props.Mass()
        require(math.isfinite(area) and area > 0)
        # Thin slivers cannot establish a reliable positive volume.
        if shared <= max(1e-6, area * band):
            return dict(kind="uncertain", band_mm=band)
        result = dict(kind="overlap", band_mm=band, shared_mm3=shared)
        try:
            result.update(common_display(common))
        except (RuntimeError, ValueError, OverflowError):
            pass  # A missing highlight does not change the measured volume.
        return result
    query = BRepExtrema_DistShapeShape(primary, placed)
    require(query.IsDone() and query.NbSolution() > 0)
    distance = query.Value()
    require(math.isfinite(distance) and distance >= 0)
    if query.InnerSolution():
        return dict(kind="uncertain", band_mm=band)
    closest = [query.PointOnShape1(1).Coord(), query.PointOnShape2(1).Coord()]
    if distance <= band:
        return dict(kind="uncertain", band_mm=band, closest=closest)
    return dict(kind="separated", band_mm=band, gap_mm=distance, closest=closest)


def pocket_solid(record):
    """Rebuild only the analytical layer envelope. No operation sequence or stock."""
    from OCP.BRepBuilderAPI import (BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace,
                                    BRepBuilderAPI_MakeWire)
    from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
    from OCP.GC import GC_MakeArcOfCircle
    from OCP.gp import gp_Pnt, gp_Vec
    require(record["profile"] == "pocket/1")
    cx,cy,cz = record["origin"]
    ux,uy,uz = record["direction"]
    length, width, r, d = (record[k] for k in ("length","width","radius","depth"))
    require(all(math.isfinite(n) and abs(n)<1e8 for n in (cx,cy,cz,ux,uy,uz,length,width,r,d)))
    require(abs(math.hypot(ux,uy)-1)<1e-8 and abs(uz)<1e-8
            and 0 < 2*r <= width+1e-7 and width<=length+1e-7 and d>0)
    def point(x,y):
        return gp_Pnt(cx+ux*x-uy*y, cy+uy*x+ux*y, cz)
    dx,dy = max(0.,length/2-r),max(0.,width/2-r)
    wire = BRepBuilderAPI_MakeWire()
    first = last = None
    for i,(x,y) in enumerate(((dx,dy),(-dx,dy),(-dx,-dy),(dx,-dy))):
        a,b,c = [point(x+r*math.cos(t),y+r*math.sin(t))
                 for t in ((i+k)*math.pi/2 for k in (0,.5,1))]
        if first is None:
            first = a
        elif last.Distance(a) > 1e-8:
            wire.Add(BRepBuilderAPI_MakeEdge(last,a).Edge())
        wire.Add(BRepBuilderAPI_MakeEdge(GC_MakeArcOfCircle(a,b,c).Value()).Edge())
        last = c
    if last.Distance(first)>1e-8:
        wire.Add(BRepBuilderAPI_MakeEdge(last,first).Edge())
    require(wire.IsDone())
    face = BRepBuilderAPI_MakeFace(wire.Wire(),True).Face()
    prism = BRepPrimAPI_MakePrism(face,gp_Vec(0,0,-d)).Shape()
    require(BRepCheck_Analyzer(prism).IsValid()
            and math.isclose(volume(prism),record["volume"],rel_tol=1e-7,abs_tol=1e-6))
    return prism


def main():
    with Path("request.json").open("rb") as stream:
        request = stream.read(8193)
    require(len(request) <= 8192)
    pair = json.loads(request)
    shape = load("primary.step", pair["primary"])
    fixture = load("fixture.step", pair["fixture"])
    matrix = pair["matrix"]
    require(len(matrix) == 12 and all(math.isfinite(x) for x in matrix))
    trsf = gp_Trsf()
    trsf.SetValues(*matrix)
    placed = BRepBuilderAPI_Transform(fixture, trsf, True).Shape()
    require(not placed.IsNull() and BRepCheck_Analyzer(placed).IsValid())
    subject = pocket_solid(pair["envelope"]) if "envelope" in pair else shape
    result = measure(subject, placed)
    result["request_id"] = hashlib.sha256(request).hexdigest()
    with Path("result.json").open("x") as stream:
        json.dump(result, stream, allow_nan=False)


if __name__ == "__main__":
    main()

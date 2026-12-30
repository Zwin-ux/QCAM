"""Isolated simulation of translating STEP solids. No equipment interface."""
import hashlib
import json
import math
from pathlib import Path
import sys

from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.GeomAbs import GeomAbs_Cylinder
from OCP.TopAbs import TopAbs_FACE, TopAbs_FORWARD
from OCP.TopoDS import TopoDS
from OCP.TopAbs import TopAbs_SOLID
from OCP.gp import gp_Trsf

sys.path.insert(0, str(Path(__file__).resolve().parent))
from holder import holder_solid
from overlap_worker import common_display, load, require
from step_engine import box, objects, read_solid, step_bytes
from sweep import check_sweep
import spindle_import

# One externally pinned STEP product. Other assemblies have no implied spindle.
HTNC = "643509f1d7cf1586aef86280c003ba1c892ffc302355c1ed0710394095599c1d"


def transform(shape, matrix):
    require(len(matrix) == 12 and all(math.isfinite(x) and abs(x) < 1e8 for x in matrix))
    tr = gp_Trsf()
    tr.SetValues(*matrix)
    placed = BRepBuilderAPI_Transform(shape, tr, True).Shape()
    require(placed.ShapeType() == TopAbs_SOLID and BRepCheck_Analyzer(placed).IsValid())
    return placed


def spindle_solids(raw, key, height, group=None):
    require(hashlib.sha256(raw).hexdigest() == key)
    if group is not None:
        return spindle_import.spindle_solids(raw,key,height,group["indices"],
                                              group["datum"],group["axis"])
    if key == HTNC:
        # Preserve the pinned N27 product mapping. Never select kit parts by name.
        return spindle_import.spindle_solids(raw,key,height,[1,2,3],[0,0,0],"+Y")
    # Backward-compatible CLI convention for a single upright STEP.
    shape, _ = read_solid(raw)
    x, y, z, u, v, _ = box(shape)
    return [transform(shape,(1,0,0,-(x+u)/2, 0,1,0,-(y+v)/2, 0,0,1,height-z))]


def axial_diameter(group):
    """Largest coaxial exterior cylinder with a full angular span, possibly trimmed."""
    diameters = []
    for shape in group:
        faces = objects(shape,TopAbs_FACE)
        for i in range(1,faces.Extent()+1):
            face = TopoDS.Face_s(faces.FindKey(i))
            surface = BRepAdaptor_Surface(face)
            if (surface.GetType()!=GeomAbs_Cylinder or face.Orientation()!=TopAbs_FORWARD
                    or surface.LastUParameter()-surface.FirstUParameter()<math.tau-1e-7):
                continue
            cylinder = surface.Cylinder()
            axis = cylinder.Axis()
            x,y,_ = axis.Location().Coord()
            if abs(axis.Direction().Z())>1-1e-10 and math.hypot(x,y)<1.e-5:
                diameters.append(cylinder.Radius()*2)
    return max(diameters, default=None)


def inspect(doc):
    raw = step_bytes(Path("spindle.step"))
    solids = spindle_import.read_solids(raw,doc["spindle"])
    records = spindle_import.describe_solids(solids)
    # Geometry is always checked on the source bodies, not these display meshes.
    remaining = 300000
    for shape,entry in zip(solids,records):
        entry["mesh"] = {}
        if remaining <= 0:
            continue
        mesh = common_display(shape)
        cost = sum(len(v) for v in mesh.values())
        if cost<=remaining:
            entry["mesh"] = mesh
            remaining -= cost
    return {"records":records}


def display(solids):
    vertices, indices = [], []
    for shape in solids:
        mesh = common_display(shape)
        require(mesh)
        base = len(vertices)//3
        indices.extend(i+base for i in mesh["triangles"])
        vertices.extend(mesh["vertices"])
    require(len(vertices) <= 270000 and len(indices) <= 180000)
    return dict(vertices=vertices, triangles=indices)


def compare(solids, target, start, end):
    # Positive overlap of any component proves interference. Separation requires
    # every component. Never add potentially overlapping component volumes.
    checks = []
    for i, moving in enumerate(solids):
        mesh = {}
        result = check_sweep(moving, target, start, end,
                             on_overlap=lambda common: mesh.update(common_display(common)))
        result.update(component=i+1, common=mesh)
        checks.append(result)
        if result["status"] == "overlap":
            break
    priority = ("overlap","unassessed","uncertain","separated")
    best = min(checks, key=lambda r: (priority.index(r["status"]), r["gap"] or 0.))
    best["evaluations"] = sum(r["evaluations"] for r in checks)
    if best["status"] == "separated":
        best["lower_bound"] = min(r["lower_bound"] for r in checks)
    return best


def solve(doc):
    require(doc["schema"] == "qcam.translation/1")
    primary = load("primary.step",doc["primary"])
    jaw = transform(load("fixture.step",doc["fixture"]),doc["matrix"])
    moving = {"holder":[holder_solid(doc["segments"])]}
    if doc["spindle"]:
        height = sum(h for h,_,_ in doc["segments"])
        moving["spindle"] = spindle_solids(step_bytes(Path("spindle.step")), doc["spindle"], height, doc.get("group"))
    # The illustrative cross-section is independent of any cutter tip or stickout.
    y,z = doc["offset"]
    require(all(type(x) in (int,float) and math.isfinite(x) and abs(x)<=100000 for x in (y,z)))
    a,b = box(primary),box(jaw)
    xmid,ymid,zmid = ((a[i]+a[i+3])/2 for i in range(3))
    bounds = [box(shape) for group in moving.values() for shape in group]
    radius = max(max(abs(bb[0]),abs(bb[3])) for bb in bounds)
    if doc["axis"]=="X":
        half_span = max(xmid-min(a[0],b[0]), max(a[3],b[3])-xmid) + radius + 1.
        start = [xmid-half_span,ymid+y,zmid+z]
        end = [xmid+half_span,ymid+y,zmid+z]
    else:
        require(doc["axis"]=="Z")
        end = [xmid,ymid+y,zmid+z]
        # A reversed source axis can put a body far below its mating datum.
        margin = max(radius, -min(bb[2] for bb in bounds))
        start = [xmid,ymid+y,max(a[5],b[5],end[2])+margin+1.]
    results = {}
    for name, group in moving.items():
        for target, shape in (("fixture",jaw),("part",primary)):
            results[name+"-"+target] = compare(group, shape, start, end)
    try:
        diameter = axial_diameter(moving.get("spindle",[]))
    except (RuntimeError,ValueError):
        diameter = None
    return dict(start=start,end=end,results=results,diameter=diameter,
                moving={k:display(v) for k,v in moving.items()})


if __name__ == "__main__":
    raw = Path("request.json").read_bytes()
    require(0 < len(raw) <= 16384)
    request = json.loads(raw)
    result = inspect(request) if request["schema"]=="qcam.spindle/1" else solve(request)
    result["request_id"] = hashlib.sha256(raw).hexdigest()
    with Path("result.json").open("x") as f:
        json.dump(result, f, allow_nan=False, separators=(",",":"))

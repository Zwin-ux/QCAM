"""Generate an original sensor plate solid and offline inspection snapshot."""
import json
from pathlib import Path
import sys

from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer
from OCP.TopAbs import TopAbs_EDGE
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from desktop.geometry.step_engine import analyze, objects
from desktop.geometry import sweep


def rounded(x, y, z, length, width, height, radius):
    block = BRepPrimAPI_MakeBox(gp_Pnt(x - length/2, y - width/2, z), length, width, height).Shape()
    fillet = BRepFilletAPI_MakeFillet(block)
    edges = objects(block, TopAbs_EDGE)
    for i in range(edges.Extent()):
        edge = TopoDS.Edge_s(edges.FindKey(i + 1))
        if abs(BRepAdaptor_Curve(edge).Line().Direction().Z()) > 0.99:
            fillet.Add(radius, edge)
    return fillet.Shape()


def cut(solid, tool):
    return BRepAlgoAPI_Cut(solid, tool).Shape()


def drill(solid, point, radius, length, direction=(0, 0, 1)):
    axis = gp_Ax2(gp_Pnt(*point), gp_Dir(*direction))
    return cut(solid, BRepPrimAPI_MakeCylinder(axis, radius, length).Shape())


def plate():
    body = rounded(0, 0, 0, 108, 70, 16, 9)
    body = cut(body, rounded(0, 0, 7, 48, 38, 10, 6))
    for sign in (-1, 1):
        x = sign * 37
        body = cut(body, BRepPrimAPI_MakeBox(gp_Pnt(x-4, -12, 9), 8, 24, 8).Shape())
        for y in (-12, 12):
            body = drill(body, (x, y, 9), 4, 8)
        for y in (-26, 26):
            body = drill(body, (sign * 45, y, -1), 3.25, 18)
        body = drill(body, (sign*19, 27, 6), 2.5, 11)
    return drill(body, (0, -36, 8), 2, 14, (0, 1, 0))


def bridge():
    """A visible obstruction 10 mm above a flat pocket. All dimensions in mm."""
    body = BRepPrimAPI_MakeBox(80, 60, 20).Shape()
    for y in (0, 50):
        support = BRepPrimAPI_MakeBox(gp_Pnt(0, y, 20), 80, 10, 20).Shape()
        body = BRepAlgoAPI_Fuse(body, support).Shape()
    roof = BRepPrimAPI_MakeBox(gp_Pnt(35, 10, 30), 10, 40, 10).Shape()
    body = BRepAlgoAPI_Fuse(body, roof).Shape()
    return cut(body, rounded(40, 30, 10, 40, 30, 11, 5))


def write_step(solid, target):
    writer = STEPControl_Writer()
    if writer.Transfer(solid, STEPControl_AsIs) != IFSelect_RetDone:
        raise RuntimeError("Could not transfer the plate to STEP")
    if writer.Write(str(target)) != IFSelect_RetDone:
        raise RuntimeError("Could not write the plate STEP file")


def snapshot(source, name):
    result = analyze(source)
    if name == "plate":
        result["slot_previews"] = {}
        for i, feature in enumerate(result["features"]):
            if feature["kind"] == "Slot":
                request = dict(step_id=result["step_id"], slot=i, stock=list(result["bounds"]), fixtures=[],
                               tool=dict(number=23, diameter=6, flute=10, projection=18, overall=45),
                               settings=dict(stepdown=2.5, floor=0.25, lift=5, holder_diameter=24, holder_length=26))
                result["slot_previews"][str(i)] = sweep.plan(source.read_bytes(), source.name, request)
    print(result["size"], [(f["kind"], f["depth"]) for f in result["features"]])
    (ROOT / "desktop/geometry" / (name + ".qpart")).write_text(
        json.dumps(result, separators=(",", ":"), allow_nan=False) + "\n", encoding="utf-8")


def motion_snapshot():
    path = ROOT / "examples/clamp.qsweep"
    job = sweep.read_job(path)
    blob = (path.parent / job["part"]).read_bytes()
    data = sweep.analyze_job(path)
    library = json.loads((path.parent / "motion-library.json").read_text())
    # Fixed metric fixture only. The desktop tests compare these three
    # entries with the output of the real Fusion parser on the five rows.
    tools = []
    for row in library["data"][:3]:
        g = row["geometry"]
        tools.append(dict(number=row["post-process"]["number"], diameter=g["DC"],
                          flute=g["LCF"], projection=g["LB"], overall=g["OAL"]))
    choices = sweep.compare(job, blob, dict(motion_id=data["motion_id"], tools=tools))
    data["demo"] = dict(job=path.read_text(encoding="utf-8"), step=blob.decode("ascii"),
                        library=library, choices=choices)
    (ROOT / "desktop/geometry/clamp.qpart").write_text(
        json.dumps(data, separators=(",", ":"), allow_nan=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    for filename, name, build in [("bridge", "bridge", bridge), ("sensor-plate", "plate", plate)]:
        source = ROOT / "examples" / (filename + ".step")
        write_step(build(), source)
        snapshot(source, name)
    snapshot(ROOT / "examples/rptu/9.step", "islands")
    motion_snapshot()

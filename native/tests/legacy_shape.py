"""Original desk caddy for offline inspection. Runs in the isolated OCP environment."""
from math import sqrt
from pathlib import Path
import re

from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakeWire
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder, BRepPrimAPI_MakePrism
from OCP.GC import GC_MakeArcOfCircle
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt, gp_Vec
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer


def rounded(center, size, radius):
    """Extrude a single planar profile with tangent arcs, including semicircular ends."""
    x, y, z = center
    width, depth, height = size
    a, b = width/2-radius, depth/2-radius
    if min(a,b)<0 or min(radius,height)<=0 or a+b==0:
        raise ValueError("Invalid rounded profile")
    wire = BRepBuilderAPI_MakeWire()
    first = previous = None
    for u,v in ((1,1),(-1,1),(-1,-1),(1,-1)):
        cx,cy = x+u*a,y+v*b
        h = gp_Pnt(cx+u*radius,cy,z)
        k = gp_Pnt(cx,cy+v*radius,z)
        start,end = (h,k) if u==v else (k,h)
        if previous is not None and previous.Distance(start)>1e-9:
            wire.Add(BRepBuilderAPI_MakeEdge(previous,start).Edge())
        mid = gp_Pnt(cx+u*radius/sqrt(2),cy+v*radius/sqrt(2),z)
        arc = GC_MakeArcOfCircle(start,mid,end).Value()
        wire.Add(BRepBuilderAPI_MakeEdge(arc).Edge())
        if first is None:
            first = start
        previous = end
    if previous.Distance(first)>1e-9:
        wire.Add(BRepBuilderAPI_MakeEdge(previous,first).Edge())
    face = BRepBuilderAPI_MakeFace(wire.Wire()).Face()
    return BRepPrimAPI_MakePrism(face,gp_Vec(0,0,height)).Shape()


def caddy():
    shape = rounded((0,0,0),(152,90,22),15)
    # A memo well, two card slots and a pair of pen wells. Coordinates in mm.
    voids = [rounded((-19,-10,5),(94,48,19),9)]
    voids += [rounded((x,28,8),(40,10,16),5) for x in (-43,5)]
    for y in (-20,20):
        axis = gp_Ax2(gp_Pnt(51,y,4),gp_Dir(0,0,1))
        voids.append(BRepPrimAPI_MakeCylinder(axis,12,20).Shape())
    for space in voids:
        shape = BRepAlgoAPI_Cut(shape,space).Shape()
    if not BRepCheck_Analyzer(shape).IsValid():
        raise ValueError("Invalid desk caddy")
    return shape


def generate():
    # The caller provides a private, empty working directory.
    output = Path("model.step")
    if output.exists() or output.is_symlink():
        raise FileExistsError("Use an empty working directory")
    writer = STEPControl_Writer()
    if writer.Transfer(caddy(),STEPControl_AsIs)!=IFSelect_RetDone:
        raise ValueError("Could not serialize the desk caddy")
    if writer.Write(str(output))!=IFSelect_RetDone:
        raise ValueError("Could not write example STEP")
    # Freeze writer timestamp, remove local identity fields and retain the real software header.
    data = output.read_bytes()
    head, sep, tail = data.partition(b"ENDSEC;")
    head, count = re.subn(
        rb"FILE_NAME\('[^']*','[^']*',\s*\(\s*'[^']*'\s*\),\s*\(\s*'[^']*'\s*\),",
        b"FILE_NAME('Desk caddy.step','2000-01-01T00:00:00',(''),(''),", head)
    if not sep or count!=1:
        raise ValueError("Unexpected writer header")
    output.write_bytes(head+sep+tail)


if __name__=="__main__":
    generate()

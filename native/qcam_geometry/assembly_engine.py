"""Bounded embedded STEP assemblies. Run in the same isolated OCP reader as solids."""
import hashlib
import io
import math
import re
import sys
import unicodedata
from pathlib import Path

from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
from OCP.Precision import Precision
from OCP.STEPCAFControl import STEPCAFControl_Reader
from OCP.STEPConstruct import STEPConstruct_ExternRefs
from OCP.TCollection import TCollection_ExtendedString
from OCP.TDataStd import TDataStd_Name
from OCP.TDF import TDF_LabelSequence, TDF_Label
from OCP.TDocStd import TDocStd_Document
from OCP.TopLoc import TopLoc_Location
from OCP.XCAFDoc import XCAFDoc_DocumentTool, XCAFDoc_ShapeTool as ST

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from qcam_geometry import step_engine as s


def require(condition, reason="structure"):
    if not condition:
        raise s.Rejected(reason)


def caption(node):
    attr = TDataStd_Name()
    if not node.FindAttribute(TDataStd_Name.GetID_s(), attr):
        return ""
    text = unicodedata.normalize("NFKC", attr.Get().ToExtString())
    text = text.replace("\\", "/").split("/")[-1]
    return " ".join("".join(c if c.isprintable() else " " for c in text).split())[:160].strip()


def solids(shape, depth=0):
    require(not shape.IsNull() and depth <= 12)
    if shape.ShapeType() == s.TopAbs_SOLID:
        yield shape
        return
    require(shape.ShapeType() == s.TopAbs_COMPOUND)
    it = s.TopoDS_Iterator(shape)
    require(it.More())
    while it.More():
        yield from solids(it.Value(), depth+1)
        it.Next()


def combine(boxes):
    return [(min if i < 3 else max)(b[i] for b in boxes) for i in range(6)]


def enclosure(face):
    """An outer bound on the entire supporting surface, independent of meshing."""
    surface=s.BRepAdaptor_Surface(face)
    kind=surface.GetType()
    margin=max(s.BRep_Tool.Tolerance_s(face),1e-6)
    if kind==s.GeomAbs_Torus:
        torus=surface.Torus()
        # Bound the entire centre arc, enlarged by the full tube radius.
        # In each projection extrema are endpoints or stationary angles.
        center=torus.Location().Coord()
        x,y=torus.Position().XDirection().Coord(),torus.Position().YDirection().Coord()
        first,last=surface.FirstUParameter(),surface.LastUParameter()
        if not -math.tau<=first<=last<=2*math.tau:
            return None
        lo,hi=[],[]
        for c,a,b in zip(center,x,y):
            ends=[a*math.cos(t)+b*math.sin(t) for t in (first,last)]
            peak=math.atan2(b,a)
            for angle,sign in ((peak,1),(peak+math.pi,-1)):
                if first+(angle-first)%math.tau<=last:
                    ends.append(sign*math.hypot(a,b))
            lo.append(c+torus.MajorRadius()*min(ends)-torus.MinorRadius())
            hi.append(c+torus.MajorRadius()*max(ends)+torus.MinorRadius())
    elif kind==s.GeomAbs_BSplineSurface:
        # The adaptor returns poles transformed into assembly coordinates.
        # A positive-weight spline lies in the convex hull of those poles.
        spline=surface.BSpline()
        u0,u1,v0,v1=spline.Bounds()
        # Imported trims can differ at the last bit of a knot. Constrain
        # coincidence by both the kernel's angular/parametric limit and
        # the supporting surface's model-space resolution.
        du=min(Precision.PConfusion_s(),surface.UResolution(margin/2))
        dv=min(Precision.PConfusion_s(),surface.VResolution(margin/2))
        if (spline.NbUPoles()*spline.NbVPoles()>4096 or
                not u0-du<=surface.FirstUParameter()<=surface.LastUParameter()<=u1+du or
                not v0-dv<=surface.FirstVParameter()<=surface.LastVParameter()<=v1+dv):
            return None
        hull=s.Bnd_Box()
        for u in range(1,spline.NbUPoles()+1):
            for v in range(1,spline.NbVPoles()+1):
                if not spline.Weight(u,v)>0:
                    return None
                hull.Add(spline.Pole(u,v))
        b=hull.Get()
        lo,hi=b[:3],b[3:]
    else:
        return None
    return [v-margin for v in lo]+[v+margin for v in hi]


def extents(faces):
    """Tight occurrence bounds and conservative envelopes for interior faces.

    A face inside the limits already established by exact extrema cannot change any
    of the six limits. Keep topology order independent of evaluation order.
    """
    count=faces.Extent()
    require(0<count<=8000,"budget")
    boxes=[None]*count
    inside=set()
    candidates=[]
    for i in range(count):
        face=s.TopoDS.Face_s(faces.FindKey(i+1))
        envelope=enclosure(face)
        if envelope is None:
            boxes[i]=s.box(face)
            continue
        require(all(map(math.isfinite,envelope)))
        candidates.append((-sum(s.spans(envelope)),i,envelope))
    initial=[b for b in boxes if b is not None]
    limits=combine(initial) if initial else None
    for _,i,b in sorted(candidates):
        if limits and all(limits[j]<=b[j] and b[j+3]<=limits[j+3] for j in range(3)):
            boxes[i]=b
            inside.add(i)
        else:
            tight=s.box(s.TopoDS.Face_s(faces.FindKey(i+1)))
            boxes[i]=tight
            limits=combine((limits,tight)) if limits else tight
    return limits,boxes,inside


class Tree:
    def __init__(self, dense, legacy):
        self.dense = dense
        self.legacy = legacy
        self.nodes = []
        self.faces, self.vertices, self.triangles, self.edges = [], [], [], []
        self.definitions = {}
        self.shapes = {}

    def read_definition(self, label, key):
        if key not in self.shapes:
            body = ST.GetShape_s(label)
            count = 0
            volume = 0.
            for solid in solids(body):
                count += 1
                require(count <= 128 and s.objects(solid,s.TopAbs_FACE).Extent() <= 8000, "budget")
                require(s.BRepCheck_Analyzer(solid).IsValid(), "topology")
                props = s.GProp_GProps()
                s.BRepGProp.VolumeProperties_s(solid,props)
                require(props.Mass() > 0, "topology")
                volume += props.Mass()
            # Mesh each definition once. Occurrences share that tessellation only.
            size = max(s.spans(extents(s.objects(body,s.TopAbs_FACE))[0]))
            tolerance, angle = (max(.075,size/340),.76) if self.dense else (max(.008,size/700),.40)
            require(s.BRepMesh_IncrementalMesh(body,tolerance,False,angle,False).IsDone())
            self.shapes[key] = body, count, volume
        return self.shapes[key]

    def append_shape(self, shape):
        mapping = s.objects(shape, s.TopAbs_FACE)
        require(0 < mapping.Extent() <= 8000-len(self.faces), "budget")
        if not self.legacy:
            _,boxes,inside=extents(mapping)
        edges = s.TopTools_IndexedMapOfShape()
        for i in range(1, mapping.Extent()+1):
            face = s.TopoDS.Face_s(mapping.FindKey(i))
            loc = TopLoc_Location()
            poly = s.BRep_Tool.Triangulation_s(face, loc)
            if not poly or not poly.NbTriangles():
                # A narrow face can disappear at overview resolution. Re-mesh
                # its own B-rep on a copy without changing adjoining faces.
                face = s.TopoDS.Face_s(BRepBuilderAPI_Copy(face).Shape())
                require(s.BRepMesh_IncrementalMesh(face,.00005,False,.45,False).IsDone(),"topology")
                poly = s.BRep_Tool.Triangulation_s(face,loc)
            require(poly and poly.NbTriangles(), "topology")
            require(len(self.triangles)//3 + poly.NbTriangles() <= 280000, "budget")
            offset = len(self.vertices)//3-1
            transform = loc.Transformation()
            for j in range(1,poly.NbNodes()+1):
                self.vertices.extend(poly.Node(j).Transformed(transform).Coord())
            reverse = face.Orientation() == s.TopAbs_REVERSED
            start = len(self.triangles)
            for j in range(1,poly.NbTriangles()+1):
                a,b,c = poly.Triangle(j).Get()
                self.triangles.extend((a+offset,c+offset,b+offset) if reverse else (a+offset,b+offset,c+offset))
            surface = s.BRepAdaptor_Surface(face)
            area = s.GProp_GProps()
            s.BRepGProp.SurfaceProperties_s(face,area)
            kind = s.TYPES.get(surface.GetType(),"Freeform")
            info = dict(kind=kind, area=area.Mass(), bounds=s.box(face) if self.legacy else boxes[i-1],
                        start=start, count=len(self.triangles)-start)
            if not self.legacy and i-1 in inside:
                info["extent"]="envelope"
            if kind == "Plane":
                sign = -1 if reverse else 1
                info["normal"] = [sign*x for x in surface.Plane().Axis().Direction().Coord()]
            if kind == "Cylinder":
                info.update(radius=surface.Cylinder().Radius(),
                            axis=surface.Cylinder().Axis().Direction().Coord())
            self.faces.append(info)
            boundary = s.objects(face, s.TopAbs_EDGE)
            for k in range(1,boundary.Extent()+1):
                edge = s.TopoDS.Edge_s(boundary.FindKey(k))
                if edges.Contains(edge) or s.BRep_Tool.IsClosed_s(edge, face):
                    continue
                edges.Add(edge)
                path = s.BRep_Tool.PolygonOnTriangulation_s(edge,poly,loc)
                if path:
                    for j in range(1,path.NbNodes()):
                        self.edges.extend((offset+path.Node(j), offset+path.Node(j+1)))

    def visit(self,node,parent,path,ancestors):
        require(len(path)<=12 and len(self.nodes)<256, "budget")
        ref = TDF_Label()
        if ST.IsReference_s(node):
            require(ST.GetReferredShape_s(node,ref))
            world = parent.Multiplied(ST.GetLocation_s(node))
        else:
            ref = node
            world = parent
        require(not any(ref.IsEqual(p) for p in ancestors))
        # XDE shape labels are direct children of the document's shape table.
        require(ref.Depth()==self.root_depth)
        key = self.definitions.setdefault(ref.Tag(),len(self.definitions)+1)
        matrix = world.Transformation()
        record = dict(path=list(path), definition=key, name=caption(ref), instance=caption(node),
                      transform=[matrix.Value(i,j) for i in range(1,4) for j in range(1,5)],
                      first=len(self.faces), edge=len(self.edges), children=0)
        self.nodes.append(record)
        if ST.IsAssembly_s(ref):
            child = TDF_LabelSequence()
            require(ST.GetComponents_s(ref,child) and child.Length()>0)
            children = [self.visit(child.Value(i),world,path+(i,),ancestors+(ref,))
                        for i in range(1,child.Length()+1)]
            record.update(children=len(children), solids=sum(c["solids"] for c in children),
                          volume=sum(c["volume"] for c in children),
                          bounds=combine([c["bounds"] for c in children]))
        else:
            shape,count,volume = self.read_definition(ref,key)
            placed = shape.Moved(world)
            self.append_shape(placed)
            record.update(solids=count, volume=volume,
                          bounds=combine([f["bounds"] for f in self.faces[record["first"]:]]))
        record.update(faces=len(self.faces)-record["first"], edges=len(self.edges)-record["edge"])
        return record

    def export(self,root,units,data):
        self.root_depth = root.Depth()
        top = self.visit(root,TopLoc_Location(),(),())
        require(top["children"])
        return dict(schema=s.SCHEMA, step_id=hashlib.sha256(data).hexdigest(), units=units,
                    size=s.spans(top["bounds"]), bounds=top["bounds"], volume=top["volume"],
                    faces=self.faces, features=[], vertices=self.vertices, triangles=self.triangles,
                    edges=self.edges, components=self.nodes)


def analyze(path,legacy=False):
    data = s.step_bytes(Path(path))
    require(data.lstrip().startswith(b"ISO-10303-21;") and data.rstrip().endswith(b"END-ISO-10303-21;"))
    # No external documents, links or reference sections in this single-file mode.
    upper=data.upper()
    require(not any(word in upper for word in (b"DOCUMENT",b"EXTERNAL",b"REFERENCE")) or
            not re.search(rb"\b(?:[A-Z0-9_]*(?:DOCUMENT|EXTERNAL)[A-Z0-9_]*\s*\(|REFERENCE\s*;)",upper),
            "external")
    reader = STEPCAFControl_Reader()
    reader.SetNameMode(True)
    reader.SetColorMode(False)
    reader.SetLayerMode(False)
    reader.SetGDTMode(False)
    require(reader.ReadStream("review.step",io.BytesIO(data)) == s.IFSelect_RetDone)
    base = reader.Reader()
    refs = STEPConstruct_ExternRefs(base.WS())
    refs.LoadExternRefs()
    require(not refs.NbExternRefs(),"external")
    lengths = s.Strings()
    base.FileUnits(lengths,s.Strings(),s.Strings())
    units = {lengths.Value(i+1).ToCString().lower() for i in range(lengths.Length())}
    require(len(units)==1 and units <= {"millimetre","millimeter","inch","metre","centimetre"}, "units")
    doc = TDocStd_Document(TCollection_ExtendedString("BinXCAF"))
    require(reader.NbRootsForTransfer()==1 and reader.Transfer(doc))
    tool = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
    roots = TDF_LabelSequence()
    tool.GetFreeShapes(roots)
    require(roots.Length()==1 and ST.IsAssembly_s(roots.Value(1)))
    return Tree(base.WS().Model().NbEntities()>80000,legacy).export(roots.Value(1),units.pop(),data)


if __name__ == "__main__":
    require(sys.argv[3:] in ([],["--v1"]))
    s.main(*sys.argv[1:3],reader=lambda path:analyze(path,legacy=bool(sys.argv[3:])))

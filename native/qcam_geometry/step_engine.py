"""QCAM single-part STEP reader. Run in a separate, short-lived Python process."""
import hashlib
import io
import json
import math
from pathlib import Path
import sys

from OCP.Bnd import Bnd_Box
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.BRepClass3d import BRepClass3d
from OCP.gp import gp_Pnt, gp_Lin, gp_Dir
from OCP.IntCurvesFace import IntCurvesFace_ShapeIntersector
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepGProp import BRepGProp
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.BRepTools import BRepTools
from OCP.GProp import GProp_GProps
from OCP.GeomAbs import (GeomAbs_Circle, GeomAbs_Line, GeomAbs_Plane, GeomAbs_BSplineSurface,
                         GeomAbs_Cylinder, GeomAbs_Cone, GeomAbs_Sphere, GeomAbs_Torus)
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_Reader
from OCP.ShapeUpgrade import ShapeUpgrade_UnifySameDomain
from OCP.TColStd import TColStd_SequenceOfAsciiString as Strings
from OCP.TopAbs import (TopAbs_REVERSED, TopAbs_COMPOUND, TopAbs_SOLID,
                        TopAbs_EDGE, TopAbs_FACE, TopAbs_IN, TopAbs_WIRE)
from OCP.TopExp import TopExp
from OCP.TopLoc import TopLoc_Location
from OCP.TopTools import TopTools_IndexedMapOfShape
from OCP.TopoDS import TopoDS, TopoDS_Iterator

SCHEMA = "qcam.part/1"
MAX_FILE = 16 * 1024 * 1024
MAX_RESULT = 32 * 1024 * 1024
EPS = 1e-5
MAX_ISLANDS = 24
TYPES = {GeomAbs_Plane: "Plane", GeomAbs_Cylinder: "Cylinder",
         GeomAbs_Cone: "Cone", GeomAbs_Sphere: "Sphere", GeomAbs_Torus: "Torus"}


class Rejected(ValueError):
    """A short, displayable error with no file paths or parser text."""


def objects(shape, kind):
    result = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(shape, kind, result)
    return result


def box(shape):
    bounds = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape, bounds, False, False)
    return bounds.Get()


def spans(bounds):
    return [bounds[i + 3] - bounds[i] for i in range(3)]


def dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def load_step(path):
    return read_solid(step_bytes(path))


def step_bytes(path):
    if path.suffix.lower() not in (".step", ".stp") or not path.is_file():
        raise Rejected("Choose one local .step or .stp file.")
    with path.open("rb") as source:
        data = source.read(MAX_FILE + 1)
    if len(data) > MAX_FILE:
        raise Rejected("This file exceeds the 16 MiB import limit.")
    return data


def read_solid(data):
    if not data.lstrip().startswith(b"ISO-10303-21;") or not data.rstrip().endswith(b"END-ISO-10303-21;"):
        raise Rejected("Incomplete STEP file. Export a complete STEP solid and try again.")
    reader = STEPControl_Reader()
    if reader.ReadStream("part.step", io.BytesIO(data)) != IFSelect_RetDone:
        raise Rejected("Open CASCADE could not read this STEP file.")
    lengths = Strings()
    reader.FileUnits(lengths, Strings(), Strings())
    units = {lengths.Value(i + 1).ToCString().lower() for i in range(lengths.Length())}
    if len(units) != 1 or not units <= {"millimetre", "millimeter", "inch", "metre", "centimetre"}:
        raise Rejected("Unknown or mixed length units. Re-export the solid in millimetres.")
    if reader.NbRootsForTransfer() != 1 or reader.TransferRoots() != 1:
        raise Rejected("Export a single solid. Multiple roots or failed transfers need review.")
    shape = reader.OneShape()
    while not shape.IsNull() and shape.ShapeType() == TopAbs_COMPOUND:
        children = TopoDS_Iterator(shape)
        if not children.More():
            raise Rejected("The STEP file contains no solid.")
        shape = children.Value()
        children.Next()
        if children.More():
            raise Rejected("Export one solid without other bodies, sketches or assemblies.")
    if shape.IsNull() or shape.ShapeType() != TopAbs_SOLID:
        raise Rejected("A single closed solid is required. Sheets and assemblies are unsupported.")
    if objects(shape, TopAbs_FACE).Extent() > 4000:
        raise Rejected("More than 4,000 faces. Export a simpler solid.")
    if not BRepCheck_Analyzer(shape).IsValid():
        raise Rejected("Invalid solid topology. Repair the part in CAD before importing it.")
    # Join split cylindrical patches from exporters that divide a complete bore in two.
    unify = ShapeUpgrade_UnifySameDomain(shape, True, True, False)
    unify.Build()
    joined = unify.Shape()
    if (not joined.IsNull() and joined.ShapeType() == TopAbs_SOLID
            and BRepCheck_Analyzer(joined).IsValid()):
        shape = joined
    return shape, units.pop()


class Topology:
    """Shared edges, oriented faces and analytical measurements in millimetres."""

    def __init__(self, shape):
        self.exterior = objects(BRepClass3d.OuterShell_s(TopoDS.Solid_s(shape)), TopAbs_FACE)
        self.edges = objects(shape, TopAbs_EDGE)
        self.gap_budget = 1200  # bound wire-pair searches across the entire solid
        self.owners = [[] for _ in range(self.edges.Extent() + 1)]
        self.faces, self.outer, self.boundary, self.meta = [], [], [], []
        faces = objects(shape, TopAbs_FACE)
        for i in range(faces.Extent()):
            face = TopoDS.Face_s(faces.FindKey(i + 1))
            self.faces.append(face)
            self.outer.append(self.edge_ids(BRepTools.OuterWire_s(face)))
            self.boundary.append(self.edge_ids(face))
            for e in self.boundary[i]:
                self.owners[e].append(i)
            surface = BRepAdaptor_Surface(face)
            props = GProp_GProps()
            BRepGProp.SurfaceProperties_s(face, props)
            kind = TYPES.get(surface.GetType(), "Freeform")
            info = dict(kind=kind, area=props.Mass(), bounds=box(face))
            if kind == "Plane":
                sign = -1 if face.Orientation() == TopAbs_REVERSED else 1
                info["normal"] = [n * sign for n in surface.Plane().Axis().Direction().Coord()]
            if kind == "Cylinder":
                info["radius"] = surface.Cylinder().Radius()
                info["axis"] = surface.Cylinder().Axis().Direction().Coord()
            self.meta.append(info)

    def edge_ids(self, shape):
        if shape.IsNull():
            return set()
        edges = objects(shape, TopAbs_EDGE)
        return {self.edges.FindIndex(edges.FindKey(i + 1)) for i in range(edges.Extent())}

    def edge(self, e):
        return TopoDS.Edge_s(self.edges.FindKey(e))

    def neighbor(self, face, edge):
        pair = self.owners[edge]
        if len(pair) == 2:
            return pair[1] if pair[0] == face else pair[0]
        return None

    def bore(self, i):
        face = self.faces[i]
        surface = BRepAdaptor_Surface(face)
        if face.Orientation() != TopAbs_REVERSED:
            return
        if abs(surface.LastUParameter() - surface.FirstUParameter() - math.tau) > EPS:
            return
        radius, axis = self.meta[i]["radius"], self.meta[i]["axis"]
        ends = []
        for e in self.boundary[i]:
            curve = BRepAdaptor_Curve(self.edge(e))
            if curve.GetType() == GeomAbs_Line and len(self.owners[e]) == 1:
                continue  # parameter seam
            if curve.GetType() != GeomAbs_Circle:
                return
            circle = curve.Circle()
            center = circle.Location().Coord()
            if (abs(circle.Radius() - radius) > EPS
                    or abs(dot(axis, circle.Axis().Direction().Coord())) < 1 - EPS):
                return
            # Differently placed cylinder and cone seams can split a rim into arcs.
            for _, point, arcs in ends:
                if math.dist(center, point) <= EPS:
                    break
            else:
                arcs = {}
                ends.append((dot(axis, center), center, arcs))
                if len(ends) > 2:
                    return
            arcs[e] = curve.LastParameter() - curve.FirstParameter()
        if len(ends) != 2 or any(abs(sum(end[2].values()) - math.tau) > EPS for end in ends):
            return
        ends.sort(key=lambda end: end[0])
        depth = ends[1][0] - ends[0][0]
        if depth < EPS or abs(self.meta[i]["area"] - math.tau * radius * depth) > EPS * max(1, radius * depth):
            return
        floors, openings, capped = [], [], set()
        for sign, (_, center, arcs) in zip((-1, 1), ends):
            neighbors = {self.neighbor(i, edge) for edge in arcs}
            if len(neighbors) != 1 or None in neighbors:
                continue
            adjacent = neighbors.pop()
            if self.meta[adjacent]["kind"] != "Plane":
                continue
            facing = dot(self.meta[adjacent]["normal"], axis) * sign
            if self.outer[adjacent].isdisjoint(arcs) and facing > 1 - EPS:
                openings.append((sign, center))
            if self.boundary[adjacent] == set(arcs) and facing < -1 + EPS:
                floors.append(adjacent)
                capped.add(sign)
        if len(openings) == 2:
            kind = "Through hole"
        elif len(openings) == 1 and len(floors) == 1:
            kind = "Blind hole"
        else:
            kind = "Bore segment"
        if openings:
            sign, center = max(openings, key=lambda pair: pair[1][2])
        elif len(capped) == 1:
            sign = -next(iter(capped))
            center = ends[int(sign == 1)][1]
        else:
            # Both ends may be under chamfers or inside other counterbores.
            sign = 0
            center = [(a + b) / 2 for a, b in zip(ends[0][1], ends[1][1])]
        direction = [sign * x for x in axis] if sign else []
        return dict(kind=kind, faces=[i] + floors, center=center, axis=direction,
                    depth=depth, diameter=radius * 2)

    def floor_marker(self, i, x, y, z):
        # A concave pocket's bounding box centre can lie on uncut material.
        face = self.faces[i]

        def inside(p):
            return BRepClass_FaceClassifier(face, p, EPS).State() == TopAbs_IN

        if inside(gp_Pnt(x, y, z)):
            return x, y
        loc = TopLoc_Location()
        mesh = BRep_Tool.Triangulation_s(face, loc)
        candidates = []
        for j in range(1, mesh.NbTriangles() + 1):
            a, b, c = [mesh.Node(k).Transformed(loc.Transformation()).Coord()
                       for k in mesh.Triangle(j).Get()]
            area2 = abs((b[0]-a[0])*(c[1]-a[1]) - (b[1]-a[1])*(c[0]-a[0]))
            candidates.append((area2, (a[0]+b[0]+c[0])/3, (a[1]+b[1]+c[1])/3))
        for _, px, py in sorted(candidates, reverse=True)[:32]:
            if inside(gp_Pnt(px, py, z)):
                return px, py
        return None

    def rounded_profile(self, lines, curves, area):
        """Prove a simple tangent slot or rounded rectangle, independent of XY rotation."""
        n = len(curves)
        if n not in (2, 4) or len(lines) != n:
            return None
        if any(c.GetType() != GeomAbs_Circle or
               abs(c.LastParameter() - c.FirstParameter() - math.tau/n) > EPS
               for c in curves):
            return None
        radius = min(c.Circle().Radius() for c in curves)
        if any(abs(c.Circle().Radius()-radius) > EPS for c in curves):
            return None
        # Merely counting four arcs would also admit non-tangent, sharp junctions.
        joins = []
        for c in curves:
            for angle in (c.FirstParameter(), c.LastParameter()):
                joins.append((c.Value(angle), c.Circle().Location()))
        lengths = []
        for e in sorted(lines):
            c = BRepAdaptor_Curve(self.edge(e))
            if c.GetType() != GeomAbs_Line:
                return None
            direction = c.Line().Direction().Coord()
            lengths.append(c.LastParameter()-c.FirstParameter())
            for end in (c.FirstParameter(), c.LastParameter()):
                point = c.Value(end)
                matches = [j for j, (p, _) in enumerate(joins) if point.Distance(p) < EPS]
                if len(matches) != 1:
                    return None
                _, center = joins.pop(matches[0])
                radial = [(a-b)/radius for a, b in zip(point.Coord(), center.Coord())]
                if abs(dot(radial, direction)) > EPS:
                    return None
        lengths.sort()
        if any(abs(a-b) > EPS for a, b in zip(lengths[::2], lengths[1::2])):
            return None
        length = lengths[-1] + 2*radius
        width = 2*radius + (lengths[0] if n == 4 else 0)
        expected = length*width - (4-math.pi)*radius**2
        if abs(area-expected) > EPS*max(1, expected):
            return None
        return dict(profile="obround" if n == 2 else "rounded_rectangle",
                    corner_radius=radius, length=length, width=width)

    def vertical_wall(self, index):
        side = self.meta[index]
        if side["kind"] == "Plane":
            return abs(side["normal"][2]) < EPS
        if side["kind"] == "Cylinder":
            return math.hypot(*side["axis"][:2]) < EPS
        # Some STEP exporters encode a vertical extrusion as a ruled B-spline.
        # Demand matching control points in XY across its linear direction.
        surface = BRepAdaptor_Surface(self.faces[index])
        if surface.GetType() != GeomAbs_BSplineSurface:
            return False
        spline = surface.BSpline()
        if spline.IsURational() or spline.IsVRational():
            return False
        u, v = spline.NbUPoles(), spline.NbVPoles()
        for n, m, swap in ((u, v, False), (v, u, True)):
            if m != 2 or n > 4096:
                continue
            pairs = ((spline.Pole(1, j), spline.Pole(2, j)) if swap else
                     (spline.Pole(j, 1), spline.Pole(j, 2)) for j in range(1, n+1))
            if all(math.dist(a.Coord()[:2], b.Coord()[:2]) < EPS for a, b in pairs):
                return True
        return False

    def plane_z(self, index):
        # Optimal bounding boxes can include padding larger than a fit comparison.
        return BRepAdaptor_Surface(self.faces[index]).Plane().Location().Z()

    def raised_island(self, floor, wire, z):
        """Follow a complete inner loop upward to one flat, uninterrupted cap."""
        base = self.edge_ids(wire)
        walls = {self.neighbor(floor, e) for e in base}
        if not walls or None in walls:
            return
        caps = set()
        for wall in walls:
            bounds = self.meta[wall]["bounds"]
            if abs(bounds[2]-z) > EPS or bounds[5] <= z+EPS or not self.vertical_wall(wall):
                return  # downward hole, taper or step below the floor
            for e in self.boundary[wall] - base:
                other = self.neighbor(wall, e)
                if other is None:
                    if not BRep_Tool.IsClosed_s(self.edge(e), self.faces[wall]):
                        return
                elif other not in walls:
                    caps.add(other)
        if len(caps) != 1:
            return
        cap = caps.pop()
        top = self.meta[cap]
        if (top.get("normal", [0, 0, 0])[2] < 1-EPS or self.boundary[cap] != self.outer[cap]
                or top["bounds"][5]-top["bounds"][2] > EPS
                or {self.neighbor(cap, e) for e in self.outer[cap]} != walls
                or any(abs(self.meta[w]["bounds"][5]-top["bounds"][5]) > EPS for w in walls)):
            return
        island = dict(faces=[cap] + sorted(walls), height=self.plane_z(cap)-z)
        if len(walls) == 1:
            side = self.meta[next(iter(walls))]
            if side["kind"] == "Cylinder":
                island["diameter"] = side["radius"] * 2
        return island

    def floor_gap(self, wires, floor, z):
        """Measure between distinct floor loops, including island-to-island pairs."""
        cost = len(wires)*(len(wires)-1)//2
        if cost > self.gap_budget:
            return
        self.gap_budget -= cost
        best = None
        for a, left in enumerate(wires):
            for b in range(a+1, len(wires)):
                query = BRepExtrema_DistShapeShape(left, wires[b])
                if not query.IsDone() or not query.NbSolution():
                    return
                distance = query.Value()
                if not math.isfinite(distance) or distance <= EPS:
                    return
                if best and distance >= best["distance"]:
                    continue
                p = query.PointOnShape1(1).Coord()
                q = query.PointOnShape2(1).Coord()
                if abs(math.dist(p, q)-distance) > EPS or max(abs(p[2]-z), abs(q[2]-z)) > EPS:
                    return
                best = dict(distance=distance, start=p, end=q, between=[a, b])
        midpoint = gp_Pnt(*[(x+y)/2 for x, y in zip(best["start"], best["end"])])
        if BRepClass_FaceClassifier(self.faces[floor], midpoint, EPS).State() == TopAbs_IN:
            return best

    def island_floor(self, i, z):
        outer = BRepTools.OuterWire_s(self.faces[i])
        loops = objects(self.faces[i], TopAbs_WIRE)
        if not 2 <= loops.Extent() <= MAX_ISLANDS+1:
            return
        wires, islands = [outer], []
        for j in range(1, loops.Extent()+1):
            wire = TopoDS.Wire_s(loops.FindKey(j))
            if wire.IsSame(outer):
                continue
            record = self.raised_island(i, wire, z)
            if not record:
                return
            wires.append(wire)
            islands.append(record)
        # Check the outline independently of the material remaining inside it.
        filled = BRepBuilderAPI_MakeFace(BRepAdaptor_Surface(self.faces[i]).Plane(), outer, True)
        if not filled.IsDone():
            return
        props = GProp_GProps()
        BRepGProp.SurfaceProperties_s(filled.Face(), props, 1e-9)
        area = abs(props.Mass())
        # A vertical extrusion must conserve projected area. Use adaptive
        # integration here because trimmed spline boundaries need extra accuracy.
        total = 0.0
        for index in [i] + [island["faces"][0] for island in islands]:
            BRepGProp.SurfaceProperties_s(self.faces[index], props, 1e-9)
            self.meta[index]["area"] = props.Mass()
            total += props.Mass()
        if not math.isclose(total, area, rel_tol=1e-6, abs_tol=EPS**2):
            return
        try:
            gap = self.floor_gap(wires, i, z)
        except (RuntimeError, ValueError):
            gap = None
        return dict(islands=islands, gap=gap, floor_area=self.meta[i]["area"]), area

    def recess(self, i):
        # Closed, constant-height walls from an upward planar floor to a single rim.
        floor = self.meta[i]
        if floor["normal"][2] < 1 - EPS or floor["bounds"][5]-floor["bounds"][2] > EPS:
            return
        z = self.plane_z(i)
        interrupted = self.boundary[i] != self.outer[i]
        if len(self.outer[i]) < 3 and not interrupted:
            return
        outline = self.pocket_outline(i, z)
        if not outline:
            return
        walls, height, lines, arcs, profile = outline
        extra, area = {}, floor["area"]
        if interrupted:
            result = self.island_floor(i, z)
            if not result:
                return
            extra, area = result
        x, y, _, xx, yy, _ = floor["bounds"]
        marker = self.floor_marker(i, (x+xx)/2, (y+yy)/2, z)
        if marker is None:
            return
        feature = dict(kind="Pocket", faces=[i] + sorted(walls), center=[*marker, height],
                       axis=[0, 0, 1], depth=height-z, span=[xx-x, yy-y], **extra)
        if not profile:
            curves = [BRepAdaptor_Curve(self.edge(e)) for e in arcs]
            profile = self.rounded_profile(lines, curves, area)
        if profile:
            feature.update(profile)
            if profile["profile"] == "obround" and not interrupted:
                feature["kind"] = "Slot"
                # Recover the axis from the actual semicircles, including
                # slots rotated relative to both world axes.
                centers = sorted(c.Circle().Location().Coord()[:2] for c in curves)
                if abs(centers[0][0]-centers[1][0]) < EPS:
                    centers.sort(key=lambda p: p[1])
                if abs(math.dist(*centers) - (profile["length"] - profile["width"])) <= EPS:
                    feature["ends_xy"] = centers
        return feature

    def pocket_outline(self, i, z):
        adjacent = {self.neighbor(i, e) for e in self.outer[i]}
        if len(adjacent) == 1 and None not in adjacent:
            if self.outer[i] == self.boundary[i]:
                return  # simple blind hole already owned by bore()
            wall = next(iter(adjacent))
            if self.meta[wall]["kind"] != "Cylinder" or not self.vertical_wall(wall):
                return
            bore = self.bore(wall)
            if (not bore or not bore["axis"] or bore["axis"][2] < 1-EPS
                    or abs(self.meta[wall]["bounds"][2]-z) > EPS):
                return
            return adjacent, z+bore["depth"], [], [], dict(profile="circular", width=bore["diameter"])
        walls, rims, heights, lines, arcs = set(), set(), [], [], []
        for e in self.outer[i]:
            wall = self.neighbor(i, e)
            if wall is None:
                return
            side = self.meta[wall]
            if side["kind"] == "Plane" and abs(side["normal"][2]) < EPS:
                lines.append(e)
            elif (side["kind"] == "Cylinder" and abs(side["axis"][2]) > 1 - EPS
                  and self.faces[wall].Orientation() == TopAbs_REVERSED):
                arcs.append(e)
            else:
                return
            bounds = side["bounds"]
            if abs(bounds[2] - z) > EPS or bounds[5] <= z + EPS:
                return
            heights.append(bounds[5])
            walls.add(wall)
            if len(self.boundary[wall]) != 4:
                return
            for top in self.boundary[wall] - {e}:
                neighbor = self.neighbor(wall, top)
                if neighbor is None:
                    return
                if self.meta[neighbor].get("normal", (0, 0, 0))[2] > 1 - EPS:
                    if top in self.outer[neighbor]:
                        return
                    rims.add(neighbor)
        if len(rims) != 1 or max(heights) - min(heights) > EPS:
            return
        rim = next(iter(rims))
        if any(len(self.boundary[w] & self.boundary[rim]) != 1 for w in walls):
            return
        if any(self.neighbor(w, e) not in walls | {i, rim} for w in walls for e in self.boundary[w]):
            return
        return walls, self.plane_z(rim), lines, arcs, None

    def features(self):
        found = []
        for i, face in enumerate(self.meta):
            if not self.exterior.Contains(self.faces[i]):
                continue
            if face["kind"] == "Cylinder":
                result = self.bore(i)
            elif face["kind"] == "Plane":
                result = self.recess(i)
            else:
                continue
            if result:
                notes = []
                if "islands" in result:
                    notes.append("Check access around raised material in CAM.")
                    if not result["gap"]:
                        notes.append("Floor gap unavailable.")
                if result["kind"] == "Bore segment":
                    notes.append("Complex ends. Only the cylindrical wall span is known.")
                if not result["axis"]:
                    notes.append("Approach direction unknown.")
                elif result["axis"][2] < 1 - EPS:
                    notes.append("Off the top approach. Review the setup direction.")
                if result["depth"] > 3 * result.get("diameter", result.get("width", math.inf)):
                    notes.append("Depth exceeds 3× the opening. Check tool reach.")
                result["notes"] = notes
                found.append(result)
        # A circular pocket with raised material owns its cylindrical outer wall.
        pocket_walls = {f["faces"][1] for f in found if f.get("profile") == "circular"}
        found = [f for f in found if f["kind"] != "Bore segment" or f["faces"][0] not in pocket_walls]
        order = ["Pocket", "Slot", "Blind hole", "Through hole", "Bore segment"]
        return sorted(found, key=lambda f: (order.index(f["kind"]), -f.get("diameter", 0), tuple(f["center"])))

    def mesh(self, shape, size):
        mesher = BRepMesh_IncrementalMesh(shape, max(0.003, size / 4000), False, 0.19, False)
        if not mesher.IsDone():
            raise Rejected("Could not triangulate this solid.")
        vertices, triangles, lines = [], [], []
        for i, face in enumerate(self.faces):
            loc = TopLoc_Location()
            mesh = BRep_Tool.Triangulation_s(face, loc)
            if mesh is None or not mesh.NbTriangles():
                raise Rejected("A face could not be displayed.")
            if len(triangles) // 3 + mesh.NbTriangles() > 180000:
                raise Rejected("Display limit of 180,000 triangles exceeded.")
            offset = len(vertices) // 3 - 1
            transform = loc.Transformation()
            for j in range(1, mesh.NbNodes() + 1):
                vertices.extend(mesh.Node(j).Transformed(transform).Coord())
            self.meta[i].update(start=len(triangles), count=mesh.NbTriangles() * 3)
            reverse = face.Orientation() == TopAbs_REVERSED
            for j in range(1, mesh.NbTriangles() + 1):
                a, b, c = mesh.Triangle(j).Get()
                triangles.extend((offset + a, offset + c, offset + b) if reverse
                                 else (offset + a, offset + b, offset + c))
            for e in sorted(self.boundary[i]):
                if len(self.owners[e]) != 2 or self.owners[e][0] != i:
                    continue
                poly = BRep_Tool.PolygonOnTriangulation_s(self.edge(e), mesh, loc)
                if poly:
                    for j in range(1, poly.NbNodes()):
                        lines.extend((offset + poly.Node(j), offset + poly.Node(j + 1)))
        return dict(vertices=vertices, triangles=triangles, edges=lines)


class AccessProbe:
    """Report positive evidence along sample lines, never a clearance verdict."""

    def __init__(self, shape, bounds):
        self.bounds = bounds
        self.range = math.hypot(*spans(bounds)) + 1.0
        self.remaining = 5000
        self.probe = IntCurvesFace_ShapeIntersector()
        self.probe.Load(shape, EPS)

    @staticmethod
    def samples(feature, topology, center, axis):
        yield center
        if "diameter" in feature:
            normal = gp_Dir(*axis)
            u = normal.Crossed(gp_Dir(1, 0, 0) if abs(axis[0]) < 0.9 else gp_Dir(0, 1, 0))
            v = normal.Crossed(u)
            radius = feature["diameter"] / 2
            for count, distance in ((8, radius * 0.5), (16, radius * 0.95)):
                for i in range(count):
                    angle = math.tau * i / count
                    yield [p + distance * (math.cos(angle)*a + math.sin(angle)*b)
                           for p, a, b in zip(center, u.Coord(), v.Coord())]
        else:
            idx = feature["faces"][0]
            x, y, z, xx, yy, _ = topology.meta[idx]["bounds"]
            for row in range(7):
                for col in range(7):
                    px = x + (xx-x) * (col + 0.5) / 7
                    py = y + (yy-y) * (row + 0.5) / 7
                    if math.hypot(px-center[0], py-center[1]) <= EPS:
                        continue
                    classifier = BRepClass_FaceClassifier(topology.faces[idx], gp_Pnt(px, py, z), EPS)
                    if classifier.State() == TopAbs_IN:
                        yield [px, py, center[2]]

    def end(self, feature, topology, center, axis):
        record = dict(direction=axis, status="unknown", rays=0)
        far = [self.bounds[i + (3 if axis[i] >= 0 else 0)] for i in range(3)]
        if dot(axis, far) - dot(axis, center) <= EPS:
            record["status"] = "at_bounds"
            return record
        try:
            for point in self.samples(feature, topology, center, axis):
                if self.remaining <= 0:
                    return record
                self.remaining -= 1
                self.probe.Perform(gp_Lin(gp_Pnt(*point), gp_Dir(*axis)), EPS * 10, self.range)
                if not self.probe.IsDone():
                    return record
                record["rays"] += 1
                for index in range(1, self.probe.NbPnt() + 1):
                    distance = self.probe.WParameter(index)
                    if distance < record.get("distance", math.inf):
                        record.update(status="obstruction", distance=distance, start=point,
                                      hit=self.probe.Pnt(index).Coord())
        except (RuntimeError, ValueError):
            return record
        if record["status"] != "obstruction":
            record["status"] = "no_sample_hit"
        return record

    def check(self, feature, topology):
        feature["access"] = []
        if feature["kind"] == "Bore segment":
            return
        center, axis = feature["center"], feature["axis"]
        ends = [(center, axis)]
        if feature["kind"] == "Through hole":
            other = [p - feature["depth"]*d for p, d in zip(center, axis)]
            ends.append((other, [-d for d in axis]))
        for point, direction in ends:
            result = self.end(feature, topology, point, direction)
            feature["access"].append(result)
            if result["status"] == "unknown":
                feature["notes"].append("Obstruction check incomplete.")


def analyze(path):
    blob = step_bytes(Path(path))
    return dict(describe(*read_solid(blob)), step_id=hashlib.sha256(blob).hexdigest())


def describe(shape, units):
    bounds = box(shape)
    size = spans(bounds)
    if min(size) < 0.001 or max(size) > 100000 or not all(math.isfinite(n) for n in bounds):
        raise Rejected("Part size outside the supported range of 0.001 to 100,000 mm.")
    properties = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, properties)
    if properties.Mass() <= 0:
        raise Rejected("The solid has no positive volume.")
    topology = Topology(shape)
    display = topology.mesh(shape, max(size))
    features = topology.features()
    probe = AccessProbe(shape, bounds)
    for feature in features:
        probe.check(feature, topology)
    return dict(schema=SCHEMA, units=units, size=size, bounds=bounds, volume=properties.Mass(),
                faces=topology.meta, features=features, **display)


def main(source, destination, reader=analyze):
    try:
        result = json.dumps(reader(source), separators=(",", ":"), allow_nan=False)
        if len(result) > MAX_RESULT:
            raise Rejected("The display data exceeds 32 MiB. Simplify the solid.")
    except Rejected as error:
        result = json.dumps({"error": str(error)})
    except Exception:
        result = json.dumps({"error": "Geometry analysis incomplete. Check file permissions and solid geometry."})
    with Path(destination).open("x", encoding="utf-8") as output:
        output.write(result)


if __name__ == "__main__":
    main(*sys.argv[1:])

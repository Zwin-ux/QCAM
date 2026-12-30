"""Recognize open steps and protected caps in the imported +Z direction."""
import math
import re

_EPS = 1e-5
_AREA_TOL = 2e-5  # mm² across independently trimmed spline rims
_MAX_EDGES = 1000000


def _fields(row, *keys):
    if type(row) is not dict or any(type(key) is not str for key in row) or row.keys() != set(keys):
        raise ValueError("Unexpected floor reader fields.")


def _identifier(value, first, last):
    if type(value) is not int or not first <= value <= last:
        raise ValueError("Out-of-range topology ID in floor reply.")
    return value


def _list(value):
    if type(value) is not list:
        raise ValueError("An array is required in the floor reply.")
    return value


def _ordered_ids(values, first, last):
    ordered = [_identifier(value, first, last) for value in _list(values)]
    if ordered != sorted(set(ordered)):
        raise ValueError("Unordered or duplicate topology IDs in floor reply.")
    return ordered


def _finite(value):
    try:
        return type(value) in (float, int) and math.isfinite(value)
    except OverflowError:
        return False


def _reason(value):
    return type(value) is str and bool(value.strip())


def _validate_floor(row, face_count, edge_count, unclassified, excluded):
    _fields(row, "face", "z_mm", "area_mm2", "kind", "reason",
            "boundary_edges", "outer", "islands")

    def face_id(value):
        return _identifier(value, 0, face_count - 1)

    index = face_id(row["face"])
    if not _finite(row["z_mm"]) or not _finite(row["area_mm2"]) or row["area_mm2"] <= 0:
        raise ValueError("Invalid floor measurement in reader reply.")
    boundary = _ordered_ids(row["boundary_edges"], 1, edge_count)
    outer_edges, outer_walls, senses = [], set(), set()
    for side in _list(row["outer"]):
        _fields(side, "edge", "wall", "sense")
        outer_edges.append(_identifier(side["edge"], 1, edge_count))
        wall = face_id(side["wall"])
        if wall not in unclassified or type(side["sense"]) is not str or side["sense"] not in ("rise", "drop"):
            raise ValueError("Invalid wall reference or direction in floor reply.")
        outer_walls.add(wall)
        senses.add(side["sense"])
    if not outer_edges or outer_edges != sorted(set(outer_edges)):
        raise ValueError("Incomplete or unordered outer floor boundary.")

    inner_edges, inner_walls, caps = [], set(), []
    for island in _list(row["islands"]):
        _fields(island, "edges", "walls", "cap", "height_mm", "area_mm2")
        edges = _ordered_ids(island["edges"], 1, edge_count)
        walls = _ordered_ids(island["walls"], 0, face_count - 1)
        cap = face_id(island["cap"])
        if (not edges or not walls or len(walls) > len(edges)
                or not set(walls) <= unclassified or cap not in excluded
                or inner_walls.intersection(walls) or outer_walls.intersection(walls)):
            raise ValueError("Invalid protected loop or wall/cap references.")
        if any(not _finite(island[k]) or island[k] <= 0 for k in ("height_mm", "area_mm2")):
            raise ValueError("Invalid protected island measurement.")
        inner_edges.extend(edges)
        inner_walls.update(walls)
        caps.append(cap)
    if sorted(outer_edges + inner_edges) != boundary or caps != sorted(set(caps)):
        raise ValueError("Incomplete, duplicated or unordered floor boundary evidence.")

    kind, reason = row["kind"], row["reason"]
    if kind == "open":
        valid = senses == {"rise", "drop"} and not caps and _reason(reason) and "stock" in reason.lower()
    else:
        valid = (kind == ("island" if caps else "walled")
                 and senses == {"rise"} and reason is None)
    if type(kind) is not str or not valid:
        raise ValueError("Floor status conflicts with its boundary evidence.")
    return index, boundary, caps


def _receipt_matches(actual, expected):
    if type(actual) is not type(expected):
        return False
    if type(expected) is dict:
        return (all(type(key) is str for key in actual) and actual.keys() == expected.keys()
                and all(_receipt_matches(actual[key], value) for key, value in expected.items()))
    if type(expected) is list:
        return len(actual) == len(expected) and all(_receipt_matches(a, b) for a, b in zip(actual, expected))
    return actual == expected


def validate(report, expected_sha256):
    """Check consistency with the embedded reader receipt. Re-scan for geometry provenance."""
    _fields(report, "sha256", "units", "occurrence", "face_count", "edge_count",
            "stock_outline", "floors", "excluded", "unclassified", "topology_receipt")
    if (type(expected_sha256) is not str or not re.fullmatch("[0-9a-f]{64}", expected_sha256)
            or type(report["sha256"]) is not str or report["sha256"] != expected_sha256
            or type(report["units"]) is not str or report["units"] != "mm"
            or type(report["occurrence"]) is not int or report["occurrence"] != 1
            or report["stock_outline"] is not None):
        raise ValueError("Floor reply does not match the imported solid.")
    face_count = _identifier(report["face_count"], 1, 4000)
    edge_count = _identifier(report["edge_count"], 1, _MAX_EDGES)

    unclassified = _ordered_ids(report["unclassified"], 0, face_count - 1)
    excluded = []
    for row in _list(report["excluded"]):
        _fields(row, "face", "reason")
        excluded.append(_identifier(row["face"], 0, face_count - 1))
        if not _reason(row["reason"]):
            raise ValueError("A face exclusion needs a reason.")
    if excluded != sorted(set(excluded)):
        raise ValueError("Unordered or duplicate face exclusions.")

    floors, receipt_claims, used_edges, used_caps = [], [], set(), set()
    other_faces, excluded_faces = set(unclassified), set(excluded)
    for row in _list(report["floors"]):
        index, boundary, caps = _validate_floor(
            row, face_count, edge_count, other_faces, excluded_faces)
        if used_edges.intersection(boundary) or used_caps.intersection(caps):
            raise ValueError("Multiple floors claim the same boundary edge or protected cap.")
        floors.append(index)
        used_edges.update(boundary)
        used_caps.update(caps)
        islands = [dict(edges=entry["edges"], walls=entry["walls"], cap=entry["cap"])
                   for entry in row["islands"]]
        receipt_claims.append(dict(face=index, boundary_edges=boundary, outer=row["outer"], islands=islands))
    if floors != sorted(set(floors)) or sorted(floors + excluded + unclassified) != list(range(face_count)):
        raise ValueError("Incomplete or duplicated face accounting in floor reply.")

    topology_claim = dict(
        sha256=expected_sha256, face_count=face_count, edge_count=edge_count,
        upward=sorted(floors + excluded), floors=receipt_claims,
    )
    if not _receipt_matches(report["topology_receipt"], topology_claim):
        raise ValueError("Floor boundaries or local directions disagree with the reader's topology receipt.")


class _Unsupported(ValueError):
    """Evidence for the face was insufficient to call it a floor."""


def _matches_area(left, right):
    return math.isclose(left, right, rel_tol=1e-6, abs_tol=_AREA_TOL)


def _surface_area(face):
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps

    props = GProp_GProps()
    error = BRepGProp.SurfaceProperties_s(face, props, 1e-9)
    if not math.isfinite(error) or not math.isfinite(props.Mass()) or error > 1e-7:
        raise _Unsupported("Adaptive integration did not establish the trimmed area.")
    return props.Mass()


def _loop_area(face, wire):
    from OCP.BRep import BRep_Builder
    from OCP.TopoDS import TopoDS

    # Use a temporary view of the same surface and original pcurves. Rebuilding
    # a face from 3D wires can reproject and slightly change a spline boundary.
    trimmed = TopoDS.Face_s(face.EmptyCopied())
    BRep_Builder().Add(trimmed, wire)
    return abs(_surface_area(trimmed))


def _upward_plane(meta):
    return meta.get("normal", (0, 0, 0))[2] >= math.sqrt(1 - _EPS**2)


class _Geometry:
    """Extract floor evidence from unified topology independent of study pins."""

    def __init__(self, topology):
        self.topology = topology
        self.vertical = {}
        self.wall_edges = {}

    def _ordered_loop(self, face, wire):
        from OCP.BRep import BRep_Tool
        from OCP.BRepTools import BRepTools_WireExplorer
        from OCP.TopAbs import TopAbs_FORWARD, TopAbs_REVERSED
        from OCP.TopExp import TopExp

        topo = self.topology
        walker = BRepTools_WireExplorer(wire, face)
        ordered = []
        first = previous = None
        while walker.More():
            edge = walker.Current()
            edge_id = topo.edges.FindIndex(edge)
            start = TopExp.FirstVertex_s(edge, True)
            finish = TopExp.LastVertex_s(edge, True)
            if (edge_id < 1 or edge.Orientation() not in (TopAbs_FORWARD, TopAbs_REVERSED)
                    or BRep_Tool.Degenerated_s(edge) or start.IsNull() or finish.IsNull()
                    or (previous is not None and not previous.IsSame(start))):
                raise _Unsupported("A boundary wire has an unsupported or disconnected edge.")
            if first is None:
                first = start
            previous = finish
            ordered.append(edge_id)
            walker.Next()
        if (not ordered or not first.IsSame(previous)
                or sorted(ordered) != sorted(topo.edge_ids(wire))):
            raise _Unsupported("A boundary wire is incomplete, repeated or open.")
        return frozenset(ordered)

    def _loops(self, index):
        from OCP.BRepTools import BRepTools
        from OCP.TopAbs import TopAbs_FORWARD, TopAbs_REVERSED, TopAbs_WIRE
        from OCP.TopoDS import TopoDS, TopoDS_Iterator

        topo = self.topology
        face = topo.faces[index]
        outer = BRepTools.OuterWire_s(face)
        if outer.IsNull() or face.Orientation() not in (TopAbs_FORWARD, TopAbs_REVERSED):
            raise _Unsupported("No supported oriented outer wire.")
        boundary = set()
        outside, inside = None, []
        children = TopoDS_Iterator(face)
        while children.More():
            child = children.Value()
            children.Next()
            if child.ShapeType() != TopAbs_WIRE:
                raise _Unsupported("Unsupported face boundary topology.")
            wire = TopoDS.Wire_s(child)
            edges = self._ordered_loop(face, wire)
            if boundary.intersection(edges):
                raise _Unsupported("Boundary wires share an edge.")
            boundary.update(edges)
            if wire.IsSame(outer):
                outside = wire, edges
            else:
                inside.append((wire, edges))
        if outside is None or boundary != topo.boundary[index] or outside[1] != topo.outer[index]:
            raise _Unsupported("Face edges and oriented wires do not account for the same trim.")
        return outside, inside

    def _oriented_wall_edges(self, wall):
        from OCP.TopAbs import TopAbs_EDGE
        from OCP.TopExp import TopExp_Explorer
        from OCP.TopoDS import TopoDS

        if wall not in self.wall_edges:
            edges = {}
            walker = TopExp_Explorer(self.topology.faces[wall], TopAbs_EDGE)
            while walker.More():
                edge = TopoDS.Edge_s(walker.Current())
                index = self.topology.edges.FindIndex(edge)
                # A periodic seam may occur twice. It cannot be a shared floor edge.
                edges[index] = None if index in edges else edge
                walker.Next()
            self.wall_edges[wall] = edges
        return self.wall_edges[wall]

    def _direction(self, wall, edge_id, z):
        from OCP.BRepAdaptor import BRepAdaptor_Curve2d, BRepAdaptor_Surface
        from OCP.TopAbs import TopAbs_FORWARD, TopAbs_REVERSED
        from OCP.gp import gp_Pnt, gp_Pnt2d, gp_Vec, gp_Vec2d

        face = self.topology.faces[wall]
        edge = self._oriented_wall_edges(wall).get(edge_id)
        orientations = {TopAbs_FORWARD: 1, TopAbs_REVERSED: -1}
        if edge is None or edge.Orientation() not in orientations or face.Orientation() not in orientations:
            return
        orientation = orientations[edge.Orientation()] * orientations[face.Orientation()]
        trim = BRepAdaptor_Curve2d(edge, face)
        surface = BRepAdaptor_Surface(face)
        start, end = trim.FirstParameter(), trim.LastParameter()
        directions = set()
        for fraction in (0.2, 0.5, 0.8):
            uv, along_uv = gp_Pnt2d(), gp_Vec2d()
            point, du, dv = gp_Pnt(), gp_Vec(), gp_Vec()
            trim.D1(start + fraction * (end - start), uv, along_uv)
            surface.D1(uv.X(), uv.Y(), point, du, dv)
            if abs(point.Z() - z) > _EPS:
                return
            tangent = du.Multiplied(along_uv.X()).Added(dv.Multiplied(along_uv.Y()))
            # Outward normal crossed with oriented trim points into the wall
            # from this edge, even when the same wall spans both elevations elsewhere.
            inward = du.Crossed(dv).Crossed(tangent)
            length = inward.Magnitude()
            if not math.isfinite(length) or length <= 1e-15:
                return
            slope = orientation * inward.Z() / length
            if not math.isfinite(slope) or abs(slope) <= _EPS:
                return
            directions.add("rise" if slope > 0 else "drop")
        if len(directions) == 1:
            return directions.pop()

    def _sides(self, floor, edges, z):
        topo = self.topology
        sides = []
        for edge in sorted(edges):
            wall = topo.neighbor(floor, edge)
            if wall is None or not topo.exterior.Contains(topo.faces[wall]):
                raise _Unsupported("Boundary edge lacks one shared exterior wall.")
            try:
                direction = self._direction(wall, edge, z)
                if wall not in self.vertical:
                    self.vertical[wall] = topo.vertical_wall(wall)
            except (RuntimeError, ValueError):
                direction = None
            sides.append((edge, wall, direction, self.vertical.get(wall, False)))
        return sides

    def _blind_bore(self, floor, sides, edges):
        walls = {wall for _, wall, _, _ in sides}
        if len(walls) != 1:
            return False
        wall = next(iter(walls))
        topo = self.topology
        if topo.meta[wall]["kind"] != "Cylinder":
            return False
        record = topo.bore(wall)
        # A circular bottom can belong to a capped cylinder beneath a second
        # stage such as a cone. The real floor still terminates the circular bore.
        return record is not None and floor in record["faces"] and topo.boundary[floor] == edges

    def _connects_rims(self, edge, z, top):
        from OCP.BRepAdaptor import BRepAdaptor_Curve
        from OCP.GeomAbs import GeomAbs_Line

        curve = BRepAdaptor_Curve(edge)
        if curve.GetType() != GeomAbs_Line or math.hypot(*curve.Line().Direction().Coord()[:2]) > _EPS:
            return False
        elevations = sorted(curve.Value(t).Z() for t in (curve.FirstParameter(), curve.LastParameter()))
        return abs(elevations[0] - z) <= _EPS and abs(elevations[1] - top) <= _EPS

    def _island(self, index, wire, edges, z):
        from OCP.BRep import BRep_Tool

        topo = self.topology
        try:
            sides = self._sides(index, edges, z)
        except _Unsupported as error:
            raise _Unsupported("Inner wire lacks a complete shared exterior wall.") from error
        if any(sense == "drop" for _, _, sense, _ in sides):
            raise _Unsupported("Inner wire has a descending wall and cannot protect an island.")
        if not all(vertical and sense == "rise" for _, _, sense, vertical in sides):
            raise _Unsupported("Inner wire lacks a complete rising vertical wall.")
        proof = topo.raised_island(index, wire, z)
        if not proof:
            raise _Unsupported("Inner wire lacks a complete raised cap.")
        cap, *walls = proof["faces"]
        if not _upward_plane(topo.meta[cap]) or not topo.exterior.Contains(topo.faces[cap]):
            raise _Unsupported("Inner wire has no upward exterior cap.")
        (_, cap_edges), cap_inner = self._loops(cap)
        if cap_inner or set(walls) != {wall for _, wall, _, _ in sides}:
            raise _Unsupported("Inner wire and cap have inconsistent topology.")

        top = topo.plane_z(cap)
        for wall in walls:
            base = edges & topo.boundary[wall]
            rim = cap_edges & topo.boundary[wall]
            if (not base or not rim or {topo.neighbor(wall, edge) for edge in base} != {index}
                    or {topo.neighbor(wall, edge) for edge in rim} != {cap}):
                raise _Unsupported("Island wall does not join both complete rims.")
            for edge_id in topo.boundary[wall] - base - rim:
                edge = topo.edge(edge_id)
                neighbor = topo.neighbor(wall, edge_id)
                seam = neighbor is None and BRep_Tool.IsClosed_s(edge, topo.faces[wall])
                if (not (seam or neighbor in walls) or not self._connects_rims(edge, z, top)):
                    raise _Unsupported("An island wall is interrupted between its rims.")

        area = _surface_area(topo.faces[cap])
        if area <= 0 or not _matches_area(_loop_area(topo.faces[index], wire), area):
            raise _Unsupported("Protected cap area does not agree with its floor cutout.")
        return dict(edges=sorted(edges), walls=walls, cap=cap, height_mm=top - z, area_mm2=area)

    def _floor(self, index):
        topo = self.topology
        (outer, edges), inner = self._loops(index)
        z = topo.plane_z(index)
        sides = self._sides(index, edges, z)
        if all(sense == "drop" for _, _, sense, _ in sides):
            raise _Unsupported("Ordinary top with descending outside boundaries.")
        if not inner and self._blind_bore(index, sides, edges):
            raise _Unsupported("Circular blind bore floor.")
        islands = sorted((self._island(index, wire, ring, z) for wire, ring in inner),
                         key=lambda row: row["cap"])
        if not all(vertical and sense is not None for _, _, sense, vertical in sides):
            raise _Unsupported("Outer wire has an unsupported or ambiguous side.")
        senses = {sense for _, _, sense, _ in sides}
        if senses == {"rise", "drop"}:
            if islands:
                raise _Unsupported("An open outer wire with protected inner loops is unsupported.")
            kind, reason = "open", "Missing stock evidence leaves the open span unresolved."
        elif senses == {"rise"}:
            kind, reason = ("island" if islands else "walled"), None
        else:
            raise _Unsupported("Outer wire does not establish a supported floor.")
        face = topo.faces[index]
        area = _surface_area(face)
        if area <= 0 or not _matches_area(area + sum(row["area_mm2"] for row in islands),
                                           _loop_area(face, outer)):
            raise _Unsupported("Trimmed floor and protected caps do not conserve outline area.")
        return dict(face=index, z_mm=z, area_mm2=area, kind=kind, reason=reason,
                    boundary_edges=sorted(topo.boundary[index]),
                    outer=[dict(edge=edge, wall=wall, sense=sense) for edge, wall, sense, _ in sides],
                    islands=islands)

    def report(self):
        topo = self.topology
        floors, excluded, unclassified = [], [], []
        for index, face in enumerate(topo.faces):
            if not _upward_plane(topo.meta[index]):
                unclassified.append(index)
                continue
            if not topo.exterior.Contains(face):
                excluded.append(dict(face=index, reason="Upward face is outside the exterior shell."))
                continue
            try:
                floors.append(self._floor(index))
            except _Unsupported as error:
                excluded.append(dict(face=index, reason=str(error)))
            except (RuntimeError, ValueError):
                excluded.append(dict(face=index, reason="Could not verify the original trimmed topology."))
        return dict(units="mm", occurrence=1, face_count=len(topo.faces), edge_count=topo.edges.Extent(),
                    stock_outline=None, floors=floors, excluded=excluded, unclassified=unclassified)


def _probe_wall_direction(edge, wall, floor_z):
    from OCP.BRepAdaptor import BRepAdaptor_Curve2d, BRepAdaptor_Surface
    from OCP.BRepClass import BRepClass_FaceClassifier
    from OCP.TopAbs import TopAbs_IN, TopAbs_OUT
    from OCP.gp import gp_Pnt, gp_Pnt2d, gp_Vec, gp_Vec2d

    trim = BRepAdaptor_Curve2d(edge, wall)
    surface = BRepAdaptor_Surface(wall)
    start, end = trim.FirstParameter(), trim.LastParameter()
    directions = set()
    for fraction in (0.2, 0.5, 0.8):
        uv, tangent = gp_Pnt2d(), gp_Vec2d()
        point, du, dv = gp_Pnt(), gp_Vec(), gp_Vec()
        trim.D1(start + fraction * (end - start), uv, tangent)
        surface.D1(uv.X(), uv.Y(), point, du, dv)
        across_u, across_v = -tangent.Y(), tangent.X()
        scale = du.Multiplied(across_u).Added(dv.Multiplied(across_v)).Magnitude()
        if not math.isfinite(scale) or scale <= 1e-15:
            raise ValueError("Could not locate an interior wall probe.")
        # In UV we can classify both sides even when the spline surface ends
        # at the trim. A 3D projection can clamp the exterior point to the rim.
        step = 0.005 / scale
        probes = [gp_Pnt2d(uv.X() + sign * step * across_u, uv.Y() + sign * step * across_v)
                  for sign in (1, -1)]
        states = [BRepClass_FaceClassifier(wall, probe, 1e-8).State() for probe in probes]
        if states.count(TopAbs_IN) != 1 or states.count(TopAbs_OUT) != 1:
            raise ValueError("Wall probe did not separate the inside and outside of its trim.")
        interior = probes[states.index(TopAbs_IN)]
        rise = surface.Value(interior.X(), interior.Y()).Z() - floor_z
        if not math.isfinite(rise) or abs(rise) <= _EPS:
            raise ValueError("Wall probe did not establish a local vertical direction.")
        directions.add("rise" if rise > 0 else "drop")
    if len(directions) != 1:
        raise ValueError("Wall probes disagreed on the local vertical direction.")
    return directions.pop()


class _TopologyReceipt:
    """Read original trim incidence and classify wall sides without the floor claims."""

    def __init__(self, topology):
        self.topology = topology

    def _sides(self, index, edge_ids):
        topo = self.topology
        floor_z = topo.plane_z(index)
        sides = []
        for edge_id in sorted(edge_ids):
            wall = topo.neighbor(index, edge_id)
            if wall is None:
                raise ValueError("Receipt boundary edge lacks a shared wall.")
            direction = _probe_wall_direction(topo.edge(edge_id), topo.faces[wall], floor_z)
            sides.append(dict(edge=edge_id, wall=wall, sense=direction))
        return sides

    def _island(self, index, edge_ids):
        topo = self.topology
        sides = self._sides(index, edge_ids)
        walls = {side["wall"] for side in sides}
        caps = {topo.neighbor(wall, edge_id) for wall in walls for edge_id in topo.boundary[wall]}
        caps.difference_update(walls | {None, index})
        if len(caps) != 1 or any(side["sense"] != "rise" for side in sides):
            raise ValueError("Receipt inner wire lacks a single rising cap.")
        cap = caps.pop()
        if (not _upward_plane(topo.meta[cap]) or topo.boundary[cap] != topo.outer[cap]
                or {topo.neighbor(cap, edge_id) for edge_id in topo.boundary[cap]} != walls):
            raise ValueError("Receipt inner wire and cap have inconsistent adjacency.")
        return dict(edges=sorted(edge_ids), walls=sorted(walls), cap=cap)

    def _floor(self, index):
        from OCP.BRepTools import BRepTools
        from OCP.TopAbs import TopAbs_WIRE
        from qcam_geometry.step_engine import objects

        topo = self.topology
        face = topo.faces[index]
        outer = BRepTools.OuterWire_s(face)
        wires = objects(face, TopAbs_WIRE)
        islands = []
        for wire_index in range(1, wires.Extent() + 1):
            wire = wires.FindKey(wire_index)
            if not wire.IsSame(outer):
                islands.append(self._island(index, topo.edge_ids(wire)))
        return dict(face=index, boundary_edges=sorted(topo.edge_ids(face)),
                    outer=self._sides(index, topo.edge_ids(outer)),
                    islands=sorted(islands, key=lambda row: row["cap"]))

    def collect(self, expected, floor_ids):
        # IDs select where to corroborate claims. No boundary, wall, cap or
        # direction from the report enters the independent extraction above.
        topo = self.topology
        return dict(sha256=expected, face_count=len(topo.faces), edge_count=topo.edges.Extent(),
                    upward=[i for i, meta in enumerate(topo.meta) if _upward_plane(meta)],
                    floors=[self._floor(index) for index in floor_ids])


def inspect(topology, digest):
    report = _Geometry(topology).report()
    report["sha256"] = digest
    ids = [row["face"] for row in report["floors"]]
    report["topology_receipt"] = _TopologyReceipt(topology).collect(digest, ids)
    validate(report, digest)
    return report

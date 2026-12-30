"""Automatic counterbore and countersink recognition from trimmed STEP neighbors."""
from dataclasses import dataclass
import math
from typing import Optional

_EPS = 1e-5


def _number(value):
    return type(value) in (float, int) and math.isfinite(value)


def _fields(record, *fields):
    if type(record) is not dict or record.keys() != set(fields):
        raise ValueError("Unexpected staged opening reader fields.")


def _volume(start_radius, end_radius, depth):
    return math.pi * depth * (start_radius**2 + start_radius * end_radius + end_radius**2) / 3


def validate(reply, expected):
    _fields(reply, "sha256", "occurrence", "units", "face_count", "openings", "excluded", "unclassified")
    count = reply["face_count"]
    if (reply["sha256"] != expected or type(reply["occurrence"]) is not int or reply["occurrence"] != 1
            or reply["units"] != "mm" or type(count) is not int or not 1 <= count <= 4000):
        raise ValueError("Staged opening reader reply does not match the request.")

    def face(index):
        if type(index) is not int or not 0 <= index < count:
            raise ValueError("Invalid face ID in reader reply.")
        return index

    def face_list(indices):
        if type(indices) is not list or list(map(face, indices)) != sorted(set(indices)):
            raise ValueError("Unordered or duplicate face IDs in reader reply.")
        return indices

    if type(reply["openings"]) is not list or type(reply["excluded"]) is not list:
        raise ValueError("Invalid opening list in reader reply.")
    assigned = list(face_list(reply["unclassified"]))
    first_faces = []
    references = set()
    excluded_faces = []
    for excluded in reply["excluded"]:
        _fields(excluded, "faces", "reason")
        faces = face_list(excluded["faces"])
        if not faces or not isinstance(excluded["reason"], str) or not excluded["reason"].strip():
            raise ValueError("Invalid reader refusal.")
        excluded_faces.append(faces[0])
        assigned.extend(faces)
    for opening in reply["openings"]:
        _fields(opening, "kind", "entry_mm", "axis", "entry_face", "exit_face",
                "shoulder_face", "stages", "volume_mm3")
        entry = face(opening["entry_face"])
        exit_face = face(opening["exit_face"])
        if entry == exit_face:
            raise ValueError("Invalid planar mouth references in reader reply.")
        references.update((entry, exit_face))
        for vector in (opening["entry_mm"], opening["axis"]):
            if type(vector) is not list or len(vector) != 3 or not all(map(_number, vector)):
                raise ValueError("Invalid opening vector in reader reply.")
        if not math.isclose(math.hypot(*opening["axis"]), 1.0, abs_tol=_EPS):
            raise ValueError("Invalid opening direction in reader reply.")
        stages = opening["stages"]
        if type(stages) is not list or len(stages) != 2:
            raise ValueError("Expected two stages in reader reply.")
        volume = 0.0
        for stage in stages:
            _fields(stage, "face", "kind", "start_diameter_mm", "end_diameter_mm", "depth_mm")
            assigned.append(face(stage["face"]))
            start, end, depth = (stage[key] for key in ("start_diameter_mm", "end_diameter_mm", "depth_mm"))
            if not all(_number(n) and n > 0 for n in (start, end, depth)):
                raise ValueError("Invalid stage dimensions in reader reply.")
            volume += _volume(start / 2, end / 2, depth)
        first, pilot = stages
        first_faces.append(first["face"])
        wide = first["start_diameter_mm"]
        transition = first["end_diameter_mm"]
        narrow = pilot["start_diameter_mm"]
        if (pilot["kind"] != "cylinder" or abs(narrow - pilot["end_diameter_mm"]) > _EPS
                or wide <= narrow + _EPS):
            raise ValueError("Invalid pilot profile in reader reply.")
        shoulder = opening["shoulder_face"]
        if opening["kind"] == "counterbore" and first["kind"] == "cylinder" and abs(wide - transition) <= _EPS:
            assigned.append(face(shoulder))
        elif (opening["kind"] != "countersink" or first["kind"] != "cone"
              or abs(transition - narrow) > _EPS or shoulder is not None):
            raise ValueError("Invalid stage transition in reader reply.")
        measured = opening["volume_mm3"]
        if not _number(measured) or not math.isclose(measured, volume, rel_tol=1e-9):
            raise ValueError("Invalid opening volume in reader reply.")

    if (sorted(assigned) != list(range(count)) or first_faces != sorted(first_faces)
            or excluded_faces != sorted(excluded_faces) or not references <= set(reply["unclassified"])):
        raise ValueError("Invalid face accounting in reader reply.")


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def _sub(a, b):
    return tuple(x - y for x, y in zip(a, b))


def _near(a, b):
    return abs(a - b) <= _EPS


def _area_matches(measured, ideal):
    return math.isclose(measured, ideal, rel_tol=_EPS, abs_tol=_EPS**2)


@dataclass(frozen=True)
class _Rim:
    center: tuple
    radius: float
    edges: frozenset


@dataclass(frozen=True)
class _Wall:
    kind: str
    axis: tuple
    rims: tuple

    def outward(self, end):
        sign = 1 if end == 1 else -1
        return tuple(sign * v for v in self.axis)

    @property
    def depth(self):
        return _dot(_sub(self.rims[1].center, self.rims[0].center), self.axis)


@dataclass(frozen=True)
class _Link:
    wall: int
    end: int
    shoulder: Optional[int] = None


def _covers_circle(arcs):
    """Compare angular intervals in one frame, including split or reversed arcs."""
    _, first, _, _ = arcs[0]
    u = first.XAxis().Direction().Coord()
    v = first.YAxis().Direction().Coord()
    axis = first.Axis().Direction().Coord()
    center = first.Location().Coord()
    intervals = []
    for _, circle, start, sweep in arcs:
        if not 0 < sweep <= math.tau + _EPS:
            return False
        point = _sub(start, center)
        angle = math.atan2(_dot(point, v), _dot(point, u))
        if _dot(axis, circle.Axis().Direction().Coord()) < 0:
            angle -= sweep
        angle %= math.tau
        end = angle + sweep
        intervals.append((angle, min(end, math.tau)))
        if end > math.tau:
            intervals.append((0.0, end - math.tau))
    covered = 0.0
    for start, end in sorted(intervals):
        if not _near(start, covered):
            return False
        covered = end
    return _near(covered, math.tau)


class _Geometry:
    def __init__(self, topology):
        self.topology = topology
        self.walls = {}
        self.exclusions = []
        for index, meta in enumerate(topology.meta):
            if meta["kind"] in ("Cylinder", "Cone"):
                wall = self._wall(index, meta)
                if wall is not None:
                    self.walls[index] = wall

    def _wall(self, index, meta):
        from OCP.BRep import BRep_Tool
        from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
        from OCP.GeomAbs import GeomAbs_Circle, GeomAbs_Line
        from OCP.gp import gp_Pnt, gp_Vec
        from OCP.TopAbs import TopAbs_FORWARD, TopAbs_REVERSED

        topo = self.topology
        face = topo.faces[index]
        if not topo.exterior.Contains(face) or face.Orientation() not in (TopAbs_FORWARD, TopAbs_REVERSED):
            return
        surf = BRepAdaptor_Surface(face)
        if not _near(surf.LastUParameter() - surf.FirstUParameter(), math.tau):
            return
        kind = meta["kind"].lower()
        profile = surf.Cylinder() if kind == "cylinder" else surf.Cone()
        axis = profile.Axis().Direction().Coord()
        origin = profile.Axis().Location().Coord()

        # The oriented surface normal must point into the bore. Work in the
        # actual surface frame so reflected or tilted parameterizations agree.
        point, along_u, along_v = gp_Pnt(), gp_Vec(), gp_Vec()
        surf.D1((surf.FirstUParameter() + surf.LastUParameter()) / 2,
                (surf.FirstVParameter() + surf.LastVParameter()) / 2,
                point, along_u, along_v)
        delta = _sub(point.Coord(), origin)
        radial = _sub(delta, tuple(_dot(delta, axis) * a for a in axis))
        sense = 1 if face.Orientation() == TopAbs_FORWARD else -1
        if sense * _dot(along_u.Crossed(along_v).Coord(), radial) >= 0:
            return

        groups = []
        for edge_id in sorted(topo.boundary[index]):
            edge = topo.edge(edge_id)
            curve = BRepAdaptor_Curve(edge)
            if (curve.GetType() == GeomAbs_Line and len(topo.owners[edge_id]) == 1
                    and BRep_Tool.IsClosed_s(edge, face)):
                continue
            if curve.GetType() != GeomAbs_Circle or len(topo.owners[edge_id]) != 2:
                return
            circle = curve.Circle()
            center = circle.Location().Coord()
            axial = _dot(_sub(center, origin), axis)
            if (abs(_dot(axis, circle.Axis().Direction().Coord())) < 1 - _EPS**2 / 2
                    or math.dist(center, tuple(p + axial * a for p, a in zip(origin, axis))) > _EPS):
                return
            radius = (profile.Radius() if kind == "cylinder" else
                      profile.RefRadius() + axial * math.tan(profile.SemiAngle()))
            if radius <= _EPS or not _near(radius, circle.Radius()):
                return
            for rim_center, _, arcs in groups:
                if math.dist(center, rim_center) <= _EPS:
                    break
            else:
                if len(groups) == 2:
                    return
                arcs = []
                groups.append((center, radius, arcs))
            start = curve.FirstParameter()
            arcs.append((edge_id, circle, curve.Value(start).Coord(), curve.LastParameter() - start))

        if len(groups) != 2 or not all(_covers_circle(arcs) for _, _, arcs in groups):
            return
        groups.sort(key=lambda group: _dot(group[0], axis))
        rims = tuple(_Rim(center, radius, frozenset(arc[0] for arc in arcs))
                     for center, radius, arcs in groups)
        wall = _Wall(kind, axis, rims)
        first, other = (rim.radius for rim in rims)
        slant = math.hypot(wall.depth, first - other)
        if (wall.depth <= _EPS or (kind == "cone" and _near(first, other))
                or not _area_matches(meta["area"], math.pi * (first + other) * slant)):
            return
        return wall

    def _neighbors(self, index, rim):
        return {self.topology.neighbor(index, edge) for edge in rim.edges}

    def _plane(self, index, center, direction):
        from OCP.BRepAdaptor import BRepAdaptor_Surface

        topo = self.topology
        face = topo.faces[index]
        meta = topo.meta[index]
        return (meta["kind"] == "Plane" and topo.exterior.Contains(face)
                and _dot(meta["normal"], direction) >= 1 - _EPS**2 / 2
                and _near(_dot(_sub(center, BRepAdaptor_Surface(face).Plane().Location().Coord()),
                               meta["normal"]), 0.0))

    def _wires(self, plane):
        from OCP.TopAbs import TopAbs_WIRE
        from OCP.TopoDS import TopoDS
        from qcam_geometry.step_engine import objects

        indexed = objects(self.topology.faces[plane], TopAbs_WIRE)
        return [TopoDS.Wire_s(indexed.FindKey(i)) for i in range(1, indexed.Extent() + 1)]

    def _oriented_loop(self, plane, rim, wire, turn):
        from OCP.BRepAdaptor import BRepAdaptor_Curve
        from OCP.BRepTools import BRepTools_WireExplorer
        from OCP.TopAbs import TopAbs_FORWARD, TopAbs_REVERSED

        topo = self.topology
        if topo.edge_ids(wire) != rim.edges:
            return False
        explorer = BRepTools_WireExplorer(wire, topo.faces[plane])
        normal = topo.meta[plane]["normal"]
        visited = set()
        while explorer.More():
            edge = explorer.Current()
            index = topo.edges.FindIndex(edge)
            orientation = edge.Orientation()
            if index in visited or orientation not in (TopAbs_FORWARD, TopAbs_REVERSED):
                return False
            curve_axis = BRepAdaptor_Curve(edge).Circle().Axis().Direction().Coord()
            sense = 1 if orientation == TopAbs_FORWARD else -1
            if turn * sense * _dot(curve_axis, normal) < 1 - _EPS**2 / 2:
                return False
            visited.add(index)
            explorer.Next()
        return visited == rim.edges

    def _mouth(self, index, end):
        wall = self.walls[index]
        rim = wall.rims[end]
        neighbors = self._neighbors(index, rim)
        if len(neighbors) != 1 or None in neighbors:
            return
        plane = next(iter(neighbors))
        if (rim.edges.isdisjoint(self.topology.outer[plane]) and self._plane(plane, rim.center, wall.outward(end))
                and any(self._oriented_loop(plane, rim, wire, -1) for wire in self._wires(plane))):
            # A planar inner loop can be the narrow rim of an internal
            # shoulder. Follow its verified coaxial neighbor before treating
            # it as a mouth. Skip the transition search on multi-hole planes.
            topo = self.topology
            if (wall.kind == "cylinder"
                    and len(topo.boundary[plane]) == len(topo.outer[plane]) + len(rim.edges)
                    and self._transition(index, end) is not None):
                return None
            return plane

    def _matching_end(self, index, end, neighbor, edges):
        if neighbor not in self.walls:
            return
        wall = self.walls[index]
        rim = wall.rims[end]
        other = self.walls[neighbor]
        for other_end, other_rim in enumerate(other.rims):
            if (other_rim.edges == edges and math.dist(other_rim.center, rim.center) <= _EPS
                    and _dot(wall.outward(end), other.outward(other_end)) <= -1 + _EPS**2 / 2):
                return other_end

    def _transition(self, index, end):
        topo = self.topology
        wall = self.walls[index]
        rim = wall.rims[end]
        neighbors = self._neighbors(index, rim)
        if len(neighbors) != 1 or None in neighbors:
            return
        adjacent = next(iter(neighbors))
        if adjacent in self.walls and wall.kind != self.walls[adjacent].kind:
            other_end = self._matching_end(index, end, adjacent, rim.edges)
            if (other_end is not None and _near(rim.radius, self.walls[adjacent].rims[other_end].radius)
                    and self._neighbors(adjacent, self.walls[adjacent].rims[other_end]) == {index}):
                return _Link(adjacent, other_end)
        if wall.kind != "cylinder" or topo.meta[adjacent]["kind"] != "Plane":
            return
        other_edges = topo.boundary[adjacent] - rim.edges
        neighbors = {topo.neighbor(adjacent, edge) for edge in other_edges}
        if len(neighbors) != 1 or None in neighbors:
            return
        neighbor = next(iter(neighbors))
        other_end = self._matching_end(index, end, neighbor, other_edges)
        if other_end is None or self.walls[neighbor].kind != "cylinder":
            return
        other = self.walls[neighbor].rims[other_end]
        if _near(rim.radius, other.radius):
            return
        wide, narrow = sorted((rim, other), key=lambda r: -r.radius)
        normal = wall.outward(end) if rim is narrow else wall.outward(1 - end)
        if topo.outer[adjacent] != wide.edges or not self._plane(adjacent, rim.center, normal):
            return
        wires = self._wires(adjacent)
        if len(wires) != 2 or not all(
                any(self._oriented_loop(adjacent, circle, wire, turn) for wire in wires)
                for circle, turn in ((wide, 1), (narrow, -1))):
            return
        if _area_matches(topo.meta[adjacent]["area"], math.pi * (wide.radius**2 - narrow.radius**2)):
            return _Link(neighbor, other_end, adjacent)

    def _trace(self, index, end, mouths):
        stages, shoulders = [], []
        visited = set()
        while index not in visited:
            visited.add(index)
            stages.append((index, end))
            far = (index, 1 - end)
            if far in mouths:
                return stages, shoulders, mouths[far]
            link = self._transition(*far)
            if link is None:
                return
            if link.shoulder is not None:
                shoulders.append(link.shoulder)
            index, end = link.wall, link.end

    def _opening(self, sequence, shoulders, entry, exit_face):
        stages = []
        volume = 0.0
        for index, end in sequence:
            wall = self.walls[index]
            start, finish = wall.rims[end], wall.rims[1 - end]
            stages.append(dict(face=index, kind=wall.kind, start_diameter_mm=2 * start.radius,
                               end_diameter_mm=2 * finish.radius, depth_mm=wall.depth))
            volume += _volume(start.radius, finish.radius, wall.depth)
        index, end = sequence[0]
        wall = self.walls[index]
        return dict(kind="counterbore" if shoulders else "countersink",
                    entry_mm=list(wall.rims[end].center), axis=list(wall.outward(end)),
                    entry_face=entry, exit_face=exit_face, shoulder_face=shoulders[0] if shoulders else None,
                    stages=stages, volume_mm3=volume)

    def openings(self):
        mouths = {}
        for index, wall in self.walls.items():
            for end, rim in enumerate(wall.rims):
                mouth = self._mouth(index, end)
                if mouth is not None:
                    mouths[index, end] = mouth
                    continue
                neighbors = self._neighbors(index, rim)
                if (wall.kind == "cylinder" and len(neighbors) > 1 and None not in neighbors
                        and all(self.topology.meta[n]["kind"] == "Plane" for n in neighbors)):
                    self.exclusions.append(([index], "A circular rim meets multiple planar faces."))
        claims = []
        for (index, end), entry in mouths.items():
            path = self._trace(index, end, mouths)
            if path is None:
                continue
            stages, shoulders, exit_face = path
            last, far_end = stages[-1]
            # This endpoint order visits a through profile once, before choosing its entry.
            if len(stages) < 2 or index >= last:
                continue
            outward = self.walls[index].outward(end)
            opposed = self.walls[last].outward(1 - far_end)
            faces = sorted({face for face, _ in stages} | set(shoulders))
            if entry == exit_face or _dot(outward, opposed) > -1 + _EPS**2 / 2:
                self.exclusions.append((faces, "The planar mouths are not distinct and opposed."))
                continue
            first_radius = self.walls[index].rims[end].radius
            last_radius = self.walls[last].rims[1 - far_end].radius
            if shoulders and len(stages) > 2:
                reason = f"Unsupported through profile with {len(stages)} connected stages and internal shoulders."
                self.exclusions.append((faces, reason))
                continue
            if _near(first_radius, last_radius):
                self.exclusions.append((faces, "Ambiguous entry between equal-diameter opposed mouths."))
                continue
            if last_radius > first_radius:
                stages = [(face, 1 - side) for face, side in reversed(stages)]
                entry, exit_face = exit_face, entry
            if len(stages) != 2 or self.walls[stages[1][0]].kind != "cylinder":
                self.exclusions.append((faces, "The through profile has an unsupported stage sequence."))
                continue
            claims.append((faces, self._opening(stages, shoulders, entry, exit_face)))
        return claims

    def report(self, expected):
        claims = self.openings()
        exclusions = []
        assigned = set()
        for faces, reason in sorted(self.exclusions):
            available = sorted(set(faces) - assigned)
            if available:
                assigned.update(available)
                exclusions.append(dict(faces=available, reason=reason))
        claims_by_face = {}
        for faces, _ in claims:
            for face in faces:
                claims_by_face[face] = claims_by_face.get(face, 0) + 1
        openings, conflicts = [], set()
        for faces, opening in claims:
            if assigned.intersection(faces) or any(claims_by_face[face] > 1 for face in faces):
                conflicts.update(faces)
            else:
                openings.append(opening)
                assigned.update(faces)
        conflicts -= assigned
        if conflicts:
            exclusions.append(dict(faces=sorted(conflicts), reason="Opening claims share profile faces."))
            assigned.update(conflicts)
        count = len(self.topology.faces)
        return dict(sha256=expected, occurrence=1, units="mm", face_count=count,
                    openings=sorted(openings, key=lambda item: item["stages"][0]["face"]),
                    excluded=sorted(exclusions, key=lambda item: item["faces"][0]),
                    unclassified=sorted(set(range(count)) - assigned))


def inspect(topology, digest):
    result = _Geometry(topology).report(digest)
    validate(result, digest)
    return result

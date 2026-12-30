"""Independent sectional geometry and Fusion-record oracle for nominal slot coverage."""
import argparse
from dataclasses import dataclass, replace
from hashlib import sha256
import io
import json
import math
import os
from pathlib import Path
import subprocess
import sys
from threading import Event
import zipfile

ROOT = Path(__file__).resolve().parents[1]
PLATE_PINS = (
    "7d339d45bc1b8324045a3fe8a59feb29a4a74ea79a6fd9fe31d2c618ea7a1911",
    "a028b681e9aa899326a5f32d244c432665659507f1b53c208d6fd3dba28c684f",
    "6cb0558f0fa0e3baa04ea75446422660dce1b5aa831cbd8addccf7b14f2af298",
)
BLIND_PIN = "013d70cf2cbebd0c58b35a6908193a5608f8e8195156de37cc795ee91bc13f7f"
VERKSTADEN = "Verkstaden5.tools"
VERKSTADEN_PIN = "1153ecb12fc4f3fcae837eb7948582a2f760be287fcdcc0060a4fa9af8a3cdbf"
# Rows frozen by decoding the original exports directly. Lists are in source order.
VERK_NARROW = (1, 2, 4, 5, 6, 9, 10, 12, 13, 14, 21, 22, 23, 26, 27, 29, 30, 31,
               34, 35, 36, 47, 48, 52, 58, 64, 65, 70, 71, 76, 77, 90, 91, 96,
               97, 104, 105)
VERK_EXACT = (59, 60, 66, 67, 72, 78, 79, 86, 87, 92, 93, 98, 99, 106, 107)
VERK_REV_TIES = (1, 2, 4, 5, 6, 9, 10, 12, 13, 14, 21, 22, 23, 26, 27, 29, 30, 31,
                 34, 35, 36, 47, 48, 52)


@dataclass(frozen=True)
class Outcome:
    full: tuple
    width4: tuple
    width32: tuple
    slot_rows: tuple
    narrow_rows: tuple


OUTCOMES = {
    "Copenhagen.tools": Outcome((69, 21, 1), (1, 5, 5), None, (1, 3, 4, 8, 12), ()),
    "Carbide3D.json": Outcome((64, 20, 13), (5, 1, 1), (5, 1, 1), (5,), (5,)),
    "Catalyst.json": Outcome((64, 20, 13), (24, 2, 2), (24, 2, 2), (24, 26), (24, 26)),
    "Denhac.json": Outcome((69, 21, 13), (15, 3, 3), (15, 3, 3), (10, 15, 18),
                          (10, 15, 18)),
    "Langmuir.json": Outcome((69, 21, 13), (1, 1, 1), (1, 1, 1), (1,), (1,)),
    VERKSTADEN: Outcome((69, 21, 13), (106, 15, 15), (35, 37, 24), VERK_EXACT, VERK_NARROW),
}
PLATE_VOLUMES = (1972.331151903, 553.071928573, 538.639503483)
KERNEL_TOL = 1e-7
GEOMETRY_TOL = 1e-6


def close(actual, expected, tolerance=GEOMETRY_TOL):
    assert math.isclose(actual, expected, rel_tol=0., abs_tol=tolerance), (
        actual, expected, tolerance)


def checked_bytes(path, expected):
    payload = path.read_bytes()
    assert sha256(payload).hexdigest() == expected, path.name
    return payload


def fusion_rows(payload, name):
    if name == "Copenhagen.tools":
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            assert archive.namelist() == ["tools.json"]
            payload = archive.read("tools.json")
    return json.loads(payload)["data"]


def nominal_dimensions(row):
    if row["type"] != "flat end mill":
        return None
    scale = {"millimeters": 1, "inches": 25.4}[row["unit"]]
    diameter = row["geometry"]["DC"] * scale
    flute = row["geometry"]["LCF"] * scale
    assert 0 < diameter < math.inf and 0 < flute < math.inf
    return diameter, flute


def reference_pool(rows, width, depth, *, slot=True):
    exact, narrow = {}, {}
    for index, row in enumerate(rows, 1):
        dimensions = nominal_dimensions(row)
        if dimensions is None:
            continue
        diameter, flute = dimensions
        if flute < depth:
            continue
        if slot and math.isclose(diameter, width, abs_tol=KERNEL_TOL, rel_tol=0):
            exact[index] = (diameter, row["guid"].strip().lower())
        elif width / 2 <= diameter <= width:
            narrow[index] = (diameter, row["guid"].strip().lower())
    selected = exact or narrow
    if not selected:
        return (), tuple(narrow), (), None
    largest = max(diameter for diameter, _ in selected.values())
    ties = tuple(index for index, (diameter, _) in selected.items() if diameter == largest)
    winner = min(ties, key=lambda index: selected[index][1])
    return tuple(selected), tuple(narrow), ties, winner


def inspect_sections(pin):
    """Reader process. Use original STEP entities and direct OCCT plane intersections."""
    from importlib.metadata import version
    from OCP.Bnd import Bnd_Box
    from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Section
    from OCP.BRepBndLib import BRepBndLib
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
    from OCP.BRepClass import BRepClass_FaceClassifier
    from OCP.BRepClass3d import BRepClass3d_SolidClassifier
    from OCP.BRepGProp import BRepGProp
    from OCP.GeomAbs import GeomAbs_Circle, GeomAbs_Line
    from OCP.GProp import GProp_GProps
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.ShapeAnalysis import ShapeAnalysis_FreeBounds
    from OCP.ShapeUpgrade import ShapeUpgrade_UnifySameDomain
    from OCP.STEPControl import STEPControl_Reader
    from OCP.TColStd import TColStd_SequenceOfAsciiString
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_IN, TopAbs_OUT, TopAbs_SOLID
    from OCP.TopExp import TopExp
    from OCP.TopTools import TopTools_HSequenceOfShape, TopTools_IndexedMapOfShape
    from OCP.TopoDS import TopoDS, TopoDS_Shape
    from OCP.gp import gp_Dir, gp_Pln, gp_Pnt, gp_Vec

    assert sys.version_info[:3] == (3, 9, 6)
    assert version("cadquery-ocp") == "7.7.2"
    payload = sys.stdin.buffer.read(16 * 1024 * 1024 + 1)
    assert 0 < len(payload) <= 16 * 1024 * 1024 and sha256(payload).hexdigest() == pin
    reader = STEPControl_Reader()
    assert reader.ReadStream("part.step", io.BytesIO(payload)) == IFSelect_RetDone
    strings = TColStd_SequenceOfAsciiString
    lengths = strings()
    reader.FileUnits(lengths, strings(), strings())
    assert lengths.Length() == 1 and lengths.Value(1).ToCString().lower() == "millimetre"
    assert reader.NbRootsForTransfer() == reader.TransferRoots() == 1

    def indexed(shape, kind):
        index = TopTools_IndexedMapOfShape()
        TopExp.MapShapes_s(shape, kind, index)
        return index

    def items(index):
        return (index.FindKey(i) for i in range(1, index.Extent() + 1))

    solids = list(items(indexed(reader.OneShape(), TopAbs_SOLID)))
    solid, = solids
    # Apply the same OCCT face-joining operation only to recover the public face IDs.
    join = ShapeUpgrade_UnifySameDomain(solid, True, True, False)
    join.Build()
    unified = join.Shape()
    owner_faces = indexed(unified, TopAbs_FACE)

    def measure(shape, calculator):
        props = GProp_GProps()
        calculator(shape, props)
        return abs(props.Mass())

    box = Bnd_Box()
    BRepBndLib.AddOptimal_s(solid, box, False, False)
    bounds = box.Get()

    def plane_section(shape, level, count_owners=False):
        plane = gp_Pln(gp_Pnt(level, 0., 0.), gp_Dir(1., 0., 0.))
        cut = BRepAlgoAPI_Section(shape, plane, False)
        cut.Build()
        assert cut.IsDone()
        edges = indexed(cut.Shape(), TopAbs_EDGE)
        inputs, wires = TopTools_HSequenceOfShape(), TopTools_HSequenceOfShape()
        for edge in items(edges):
            inputs.Append(edge)
        ShapeAnalysis_FreeBounds.ConnectEdgesToWires_s(inputs, KERNEL_TOL, False, wires)
        total_edges = 0
        loops = []
        for i in range(1, wires.Length() + 1):
            wire = TopoDS.Wire_s(wires.Value(i))
            bounded = BRepBuilderAPI_MakeFace(plane, wire, True)
            assert bounded.IsDone()
            face = bounded.Face()
            boundary = list(items(indexed(wire, TopAbs_EDGE)))
            total_edges += len(boundary)
            material_inside, owners, arcs, lines = set(), set(), [], []
            cap_owners = {}
            for edge in boundary:
                curve = BRepAdaptor_Curve(TopoDS.Edge_s(edge))
                first, last = curve.FirstParameter(), curve.LastParameter()
                a, b = curve.Value(first), curve.Value(last)
                if count_owners:
                    ancestor = TopoDS_Shape()
                    assert cut.HasAncestorFaceOn1(edge, ancestor)
                    owner = owner_faces.FindIndex(ancestor)
                    assert owner > 0
                    owners.add(owner - 1)
                if curve.GetType() == GeomAbs_Circle:
                    circle = curve.Circle()
                    center = circle.Location()
                    close(abs(circle.Axis().Direction().X()), 1.)
                    arc_center = (center.Y(), center.Z())
                    arcs.append((arc_center, circle.Radius(), last - first))
                    if count_owners:
                        cap_owners[owner - 1] = arc_center
                else:
                    assert curve.GetType() == GeomAbs_Line
                    lines.append(((a.Y(), a.Z()), (b.Y(), b.Z())))
                for fraction in (.3, .7):
                    point, tangent = gp_Pnt(), gp_Vec()
                    curve.D1(first + (last - first) * fraction, point, tangent)
                    tangent_length = math.hypot(tangent.Y(), tangent.Z())
                    dy, dz = (.01 * d / tangent_length for d in (-tangent.Z(), tangent.Y()))
                    probes = [gp_Pnt(level, point.Y() + dy, point.Z() + dz),
                              gp_Pnt(level, point.Y() - dy, point.Z() - dz)]
                    inside = [BRepClass_FaceClassifier(face, p, KERNEL_TOL).State() for p in probes]
                    solid_side = [BRepClass3d_SolidClassifier(shape, p, KERNEL_TOL).State()
                                  for p in probes]
                    assert set(inside) == set(solid_side) == {TopAbs_IN, TopAbs_OUT}
                    material_inside.add(inside == solid_side)
            side, = material_inside
            if side:
                loops.append(dict(area=measure(face, BRepGProp.SurfaceProperties_s), outside=True))
                continue
            centers = []
            for center, radius, angle in arcs:
                if any(math.dist(center, previous) < KERNEL_TOL for previous in centers):
                    continue
                centers.append(center)
            assert len(centers) in (1, 2), (centers, lines)
            close(sum(arc[2] for arc in arcs), math.tau)
            assert all(abs(arc[1] - arcs[0][1]) < KERNEL_TOL for arc in arcs)
            if len(centers) == 2:
                assert len(lines) == 2
                for a, b in lines:
                    close(math.dist(a, b), math.dist(*centers))
                height_a, height_b = (math.dist(lines[0][0], p) for p in lines[1])
                close(min(height_a, height_b), 2 * arcs[0][1])
            else:
                assert not lines
            wall_diameter = None
            if cap_owners:
                original_wall = TopoDS.Face_s(owner_faces.FindKey(min(cap_owners) + 1))
                wall_diameter = 2 * BRepAdaptor_Surface(original_wall).Cylinder().Radius()
                close(wall_diameter, 2 * arcs[0][1])
            loops.append(dict(area=measure(face, BRepGProp.SurfaceProperties_s), outside=False,
                              ends=sorted(centers), radius=arcs[0][1], owners=sorted(owners),
                              wall_diameter=wall_diameter,
                              directed_ends=[cap_owners[key] for key in sorted(cap_owners)]))
        assert total_edges == edges.Extent()
        return loops

    sections = []
    for fraction in (.25, .75):
        level = bounds[0] + fraction * (bounds[3] - bounds[0])
        raw_loops = plane_section(solid, level)
        with_owners = plane_section(unified, level, count_owners=True)
        exterior, = [loop for loop in raw_loops if loop["outside"]]
        voids = [loop for loop in raw_loops if "ends" in loop]
        for loop in voids:
            matching, = [m for m in with_owners if len(m.get("ends", [])) == len(loop["ends"])
                         and all(math.dist(a, b) < GEOMETRY_TOL
                                 for a, b in zip(m["ends"], loop["ends"]))]
            close(matching["area"], loop["area"])
            close(matching["radius"], loop["radius"])
            loop["owners"] = matching["owners"]
            loop["directed_ends"] = matching["directed_ends"]
            loop["wall_diameter"] = matching["wall_diameter"]
        sections.append(dict(level=level, exterior=exterior["area"], openings=voids))
    print(json.dumps(dict(bounds=bounds, volume=measure(solid, BRepGProp.VolumeProperties_s),
                          faces=owner_faces.Extent(), sections=sections), allow_nan=False))


if __name__ == "__main__" and len(sys.argv) == 3 and sys.argv[1] == "--sections":
    inspect_sections(sys.argv[2])
    sys.exit(0)


def read_sections(reader, pin, payload):
    result = subprocess.run([str(reader), "-IB", str(Path(__file__).resolve()), "--sections", pin],
                            input=payload, capture_output=True, timeout=90, check=True)
    assert not result.stderr, result.stderr
    assert 0 < len(result.stdout) < 256 * 1024
    return json.loads(result.stdout)


def slot_area(left, right, radius):
    """Apply Green's theorem to the two tangent lines and two observed cap forms."""
    def cross(a, b):
        return a[0] * b[1] - a[1] * b[0]

    def arc_integral(center_x, angle_a, angle_b):
        return (radius * center_x * (math.sin(angle_b) - math.sin(angle_a))
                + radius**2 * (angle_b - angle_a))

    lower = cross((left, -radius), (right, -radius))
    upper = cross((right, radius), (left, radius))
    return (lower + arc_integral(right, -math.pi / 2, math.pi / 2)
            + upper + arc_integral(left, math.pi / 2, 3 * math.pi / 2)) / 2


FRACTIONS = (1., .175, .675 + 1e-6, .35 - 1e-6, .8375, 0., .675, .5,
             .35 + 1e-6, .35, .675 - 1e-6, .5)


def expected_phase(fraction, height, span, cutter_radius, rim_radius):
    # Affine interpolation between design-defined animation landmarks.
    left = -span / 2
    start = (0., left, cutter_radius)
    drilled = (height, left, cutter_radius)
    traversed = (height, -left, cutter_radius)
    complete = (height, -left, rim_radius)
    for begin, end, a, b in ((0., .35, start, drilled), (.35, .675, drilled, traversed),
                             (.675, 1., traversed, complete)):
        if begin <= fraction <= end:
            portion = (fraction - begin) / (end - begin)
            depth, right, radius = tuple((1 - portion) * x + portion * y
                                         for x, y in zip(a, b, strict=True))
            return depth, left, right, radius
    raise ValueError(fraction)


def validate_contour(points, left, right, radius, rim_radius):
    assert len(points) >= 512
    # Each sampled point lies on the boundary of the union of swept disks.
    for x, y in points:
        nearest = min(right, max(left, x))
        close(math.hypot(x - nearest, y), radius, 3e-8)
    # Measure support on the caps, flanks and oblique views. Finite sampling
    # can lose a small sagitta. The bound remains well below the REV offset.
    for i in range(16):
        angle = math.tau * i / 16
        nx, ny = math.cos(angle), math.sin(angle)
        actual = max(x * nx + y * ny for x, y in points)
        expected = max(left * nx, right * nx) + radius
        close(actual, expected, 4e-5)
    polygon_area = abs(sum(x * v - u * y for (x, y), (u, v) in
                           zip(points, points[1:] + points[:1], strict=True))) / 2
    close(polygon_area, slot_area(left, right, radius), 4e-4)
    # Crossing the flank of a traversed prefix would cut outside the source.
    assert max(abs(y) for _, y in points) < rim_radius + GEOMETRY_TOL


def validate_offset_frame(sweep, choice, loop, height, cutter_radius, *, contour_probe):
    span = math.dist(*loop["ends"])
    rim_radius = loop["radius"]
    previous = {}
    for fraction in FRACTIONS:
        depth, left, right, radius = expected_phase(fraction, height, span, cutter_radius, rim_radius)
        state = sweep.frame(choice, fraction)
        if fraction in previous:
            assert state == previous[fraction]
        previous[fraction] = state
        close(state.depth, depth, 3e-8)
        close(state.slot_radius_mm, radius, 3e-8)
        close(state.slot_span_mm, right - left, 3e-8)
        close(state.removed, depth * slot_area(left, right, radius), 3e-8)
        if fraction == 0:
            assert state.removed == 0.
        if fraction == 1:
            assert state.removed == choice.volume
            close(state.removed, height * loop["area"])
        thickness, tip_left, tip_right, cut_left, cut_right = sweep.slot_section(choice, state)
        close(thickness, depth, 3e-8)
        close(cut_left, left - radius, 3e-8)
        close(cut_right, right + radius, 3e-8)
        if fraction <= .675:
            assert state.angle == 0.
            close(state.offset, right, 3e-8)
            close(tip_left, right - cutter_radius, 3e-8)
            close(tip_right, right + cutter_radius, 3e-8)
            if fraction == .5:
                assert abs(state.offset) > .01  # actual shifted disk in the source frame
                start, end = loop["directed_ends"]
                model_disk = tuple(x + state.offset * unit for x, unit in
                                   zip(choice.hole.center[1:], choice.hole.direction[1:]))
                position = (right - left) / span
                witness = tuple(a + position * (b - a) for a, b in zip(start, end))
                assert math.dist(model_disk, witness) < GEOMETRY_TOL
        else:
            assert state.angle is state.offset is tip_left is tip_right is None
            # A boundary placement can touch the widened flank. The original
            # centered disk misses that strip, and the two sides overlap.
            off_center = radius - cutter_radius
            assert 0 < off_center <= cutter_radius < rim_radius
            close(off_center + cutter_radius, radius, 3e-8)
        if contour_probe:
            points = list(sweep.contour(choice, state, samples=512))
            validate_contour(points, left, right, radius, rim_radius)
        if fraction in (.675, .8375):
            assert radius < rim_radius
        if fraction == 1:
            close(radius, rim_radius, 3e-8)

    states = [state for _, state in sorted(previous.items())]
    for field in ("depth", "slot_radius_mm", "slot_span_mm", "removed"):
        values = [getattr(state, field) for state in states]
        assert all(a <= b + 1e-12 for a, b in zip(values, values[1:]))


def assert_rejected(error, function, *args, **kwargs):
    try:
        function(*args, **kwargs)
    except error:
        return
    raise AssertionError(f"{function.__name__} accepted a rejected input")


def validate_geometry(part, study, geometry, plate):
    lim = geometry["bounds"]
    thickness = lim[3] - lim[0]
    close(thickness, (2.5, 2.5, 3.)[plate])
    close(geometry["volume"], part.mesh["volume"])
    close(geometry["volume"], (12629.461110912, 4570.755559075, 2462.253879652)[plate])
    initial = math.prod(b - a for a, b in zip(lim[:3], lim[3:]))
    close(initial, (17280., 5760., 3240.)[plate])
    assert len(part.mesh["faces"]) == geometry["faces"] == (195, 63, 49)[plate]
    assert study.source_key == part.key == "step:" + PLATE_PINS[plate]
    assert study.geometry == part.index.geometry_digest
    assert study.other_faces == 6
    left, right = geometry["sections"]
    result = {}
    ordered_faces = []
    for fraction, section in zip((.25, .75), (left, right), strict=True):
        close(section["level"], lim[0] + thickness * fraction)
        close(section["exterior"], initial / thickness)
        slots = [loop for loop in section["openings"] if len(loop["ends"]) == 2]
        assert len(slots) == (40, 12, 10)[plate]
        close(sum(loop["area"] for loop in slots) * thickness, PLATE_VOLUMES[plate])
        close(initial - sum(loop["area"] for loop in section["openings"]) * thickness,
              geometry["volume"])
        assert len(section["openings"]) == len(study.choices) == (69, 21, 13)[plate]
        loops = {tuple(loop["owners"]): loop for loop in section["openings"]}
        assert len(loops) == len(study.choices)
        claimed_faces = set()
        for choice in study.choices:
            hole = choice.hole
            face_ids = tuple(sorted(hole.faces))
            assert not (claimed_faces & set(face_ids))
            claimed_faces.update(face_ids)
            assert not hole.reason and hole.kind in ("Through slot", "Through hole")
            loop = loops.pop(face_ids)
            assert not loop["outside"]
            close(hole.diameter, 2 * loop["radius"])
            close(hole.depth, thickness)
            close(choice.volume, loop["area"] * thickness)
            center = tuple(sum(axis) / len(axis) for axis in zip(*loop["ends"]))
            assert math.dist(hole.center[1:], center) < GEOMETRY_TOL
            assert math.dist(hole.axis, (math.copysign(1, hole.axis[0]), 0., 0.)) < GEOMETRY_TOL
            close(hole.center[0], lim[3] if hole.axis[0] > 0 else lim[0])
            if choice.slot:
                assert hole.key == f"slot:{min(face_ids)}" and len(face_ids) == 4
                assert hole.axis[0] > 0
                assert hole.diameter == loop["wall_diameter"]
                a, b = loop["directed_ends"]
                span = math.dist(a, b)
                close(hole.span, span)
                assert math.dist(hole.direction, (0., *((y - x) / span for x, y in zip(a, b)))) < GEOMETRY_TOL
                ordered_faces.append(face_ids[0])
            if section is right:
                other = result[hole.key]
                close(loop["area"], other["area"])
                assert loop["owners"] == other["owners"]
                assert all(math.dist(a, b) < GEOMETRY_TOL for a, b in
                           zip(loop["ends"], other["ends"], strict=True))
            result[hole.key] = loop
        assert not loops
        assert len(claimed_faces) + study.other_faces == geometry["faces"]
        assert ordered_faces == sorted(ordered_faces)
        ordered_faces.clear()
    return thickness, initial, result


def validate_holder(cutter, original, packet):
    holder = original.get("holder")
    if holder is None:
        assert not cutter.segments and cutter.holder_issue
        assert not packet["name"] and not packet["segments_mm"] and packet["issue"]
    else:
        scale = {"millimeters": 1, "inches": 25.4}[holder["unit"]]
        segments = tuple(tuple(segment[k] * scale for k in
                               ("height", "lower-diameter", "upper-diameter"))
                         for segment in holder["segments"])
        assert cutter.segments == segments
        assert cutter.holder_name == holder["description"]
        assert not cutter.holder_issue
        assert packet["name"] == cutter.holder_name and not packet["issue"]
        assert packet["segments_mm"] == [list(segment) for segment in segments]
    assert packet["guid"] == original["guid"].lower()


def validate_rows(library, records):
    assert len(library.rows) == len(records)
    guids = set()
    for row, original in zip(library.rows, records, strict=True):
        assert row.guid == original["guid"].lower()
        assert row.guid not in guids
        guids.add(row.guid)
        assert row.kind == original["type"]
        assert row.unit == original["unit"]
        dimensions = nominal_dimensions(original)
        assert bool(row.reason) == (dimensions is None)
        if dimensions is not None:
            assert (row.diameter, row.flute) == dimensions


def sweep_field(row, expected):
    assert ("slot_sweep" in row) == (expected is not None)
    if expected is not None:
        actual = row["slot_sweep"]
        assert set(actual) == {"mode", "center_offset_mm"}
        assert actual["mode"] == expected["mode"]
        close(actual["center_offset_mm"], expected["center_offset_mm"], 3e-8)
    assert not (row.keys() & {"path", "motion", "moves", "clearance", "toolpath", "gcode"})


def validate_choices(sweep, study, detail, evidence, records, plate, matched, height):
    library = study.library
    outcome = OUTCOMES[library.name]
    assert study.simulated == outcome.full[plate]
    assert detail["sources_sha256"] == {"part": PLATE_PINS[plate], "geometry": study.geometry,
                                       "library": library.sha256}
    assert (evidence["part_sha256"], evidence["geometry_sha256"], evidence["library_sha256"]) == (
        PLATE_PINS[plate], study.geometry, library.sha256)
    for i, (choice, row, proof) in enumerate(zip(study.choices, detail["features"],
                                                evidence["features"], strict=True), 1):
        hole = choice.hole
        assert (row["feature"], row["feature_key"], row["kind"]) == (i, hole.key, hole.kind)
        assert (proof["feature"], proof["feature_key"], proof["kind"]) == (i, hole.key, hole.kind)
        if not choice.slot:
            assert choice.slot_offset_mm is None
            sweep_field(row, None)
            sweep_field(proof, None)
            assert set(row) == {
                "feature", "feature_key", "kind", "status", "center_mm", "axis",
                "depth_mm", "diameter_mm", "nominal_mm3", "remaining_mm3", "reason",
                "tool_guid", "row", "ties", "holder_available", "holder_issue",
            }
            width = round(2 * matched[hole.key]["radius"], 8)
            candidates, _, ties, wanted = reference_pool(records, width, height, slot=False)
            assert tuple(r["row"] for r in proof["rows"] if r["eligible"]) == candidates
            assert proof["tie_guids"] == sorted(records[j - 1]["guid"].lower() for j in ties)
            assert (row["row"], choice.candidates, choice.ties) == (wanted, len(candidates), len(ties))
            if wanted is None:
                assert row["status"] == "unresolved" and choice.tool is None
            else:
                assert row["status"] == "full" and row["remaining_mm3"] == 0.
                assert choice.tool is library.rows[wanted - 1]
                validate_holder(choice.tool, records[wanted - 1], proof["holder"])
            continue
        width = (4., 4., 3.2)[plate]
        fixed = outcome.width32 if plate == 2 else outcome.width4
        expected_pool, eligible_narrow, ties, wanted = reference_pool(records, width, height)
        assert eligible_narrow == outcome.narrow_rows
        # A nominal Ø2 disk lies at the edge on goBILDA. Read the original
        # cylinder's measured diameter to distinguish the strict half-width
        # test from rounding the display width to 4 mm.
        wall_width = matched[hole.key]["wall_diameter"]
        actual_pool, measured_narrow, _, _ = reference_pool(records, wall_width, height)
        assert actual_pool == expected_pool
        if plate != 2:
            assert expected_pool == outcome.slot_rows
        if library.name == VERKSTADEN and plate == 2:
            assert expected_pool == VERK_NARROW and ties == VERK_REV_TIES
        assert not choice.sweep and not choice.blind and not choice.partial
        assert tuple(r["row"] for r in proof["rows"]) == tuple(range(1, len(records) + 1))
        assert tuple(r["row"] for r in proof["rows"] if r["eligible"]) == expected_pool
        assert proof["tie_guids"] == sorted(records[j - 1]["guid"].lower() for j in ties)
        for evidence_row, cutter in zip(proof["rows"], library.rows, strict=True):
            assert evidence_row["guid"] == cutter.guid
            assert (evidence_row["diameter_mm"], evidence_row["flute_mm"]) == (
                cutter.diameter, cutter.flute)
            if cutter.row in measured_narrow and cutter.row not in expected_pool:
                assert not sweep.excluded(hole, cutter)
                reason = evidence_row["reason"].lower()
                assert "exact" in reason or ("straight" in reason and "priorit" in reason)
            elif cutter.row in eligible_narrow and cutter.row not in measured_narrow:
                assert "half" in evidence_row["reason"].lower()
                assert "half" in sweep.excluded(hole, cutter).lower()
            else:
                assert evidence_row["reason"] == sweep.excluded(hole, cutter)
        if fixed is None:
            assert wanted is None and choice.tool is None and choice.slot_offset_mm is None
            assert choice.candidates == choice.ties == 0
            assert "straight" in choice.reason.lower() and "offset" in choice.reason.lower()
            assert row["status"] == "unresolved" and not proof["holder"]
            assert row["row"] is None and proof["selected_guid"] is None
            assert row["remaining_mm3"] == row["nominal_mm3"]
            sweep_field(row, None)
            sweep_field(proof, None)
            continue
        assert fixed == (wanted, len(expected_pool), len(ties))
        assert (choice.tool.row, choice.candidates, choice.ties) == fixed
        assert choice.tool is library.rows[wanted - 1]
        assert (row["status"], row["row"], row["tool_guid"], row["ties"]) == (
            "full", wanted, choice.tool.guid, len(ties))
        assert not row["reason"] and row["remaining_mm3"] == choice.residual == 0.
        assert proof["selected_guid"] == choice.tool.guid
        validate_holder(choice.tool, records[wanted - 1], proof["holder"])
        if expected_pool != eligible_narrow:
            assert choice.slot_offset_mm is None
            expected = {"mode": "straight", "center_offset_mm": 0.}
            span = math.dist(*matched[hole.key]["ends"])
            for fraction in (1., .175, .5, .35, 0., 1.):
                state = sweep.frame(choice, fraction)
                assert state.slot_radius_mm is state.slot_span_mm is None and state.angle == 0.
                left = -span / 2
                right = left + max(0., (fraction - .35) / .65) * span
                close(state.offset, right)
                close(state.removed, min(1., fraction / .35) * height
                      * slot_area(left, right, width / 2))
        else:
            expected_offset = .0125 if plate == 2 else .4125
            close(choice.slot_offset_mm, expected_offset, 3e-8)
            assert choice.size == choice.tool.diameter == 3.175
            expected = {"mode": "offset", "center_offset_mm": expected_offset}
            validate_offset_frame(sweep, choice, matched[hole.key], height, 3.175 / 2,
                                  contour_probe=library.name == "Langmuir.json")
        sweep_field(row, expected)
        sweep_field(proof, expected)


def check_comparisons(compare, compare_many, studies):
    copenhagen, carbide, langmuir, verkstaden = ("Copenhagen.tools", "Carbide3D.json",
                                                "Langmuir.json", VERKSTADEN)
    for plate, cases in enumerate(studies):
        active, alternate = cases[copenhagen], cases[langmuir]
        forward, reverse = compare(active, alternate), compare(alternate, active)
        assert compare_many(active, (cases[carbide], alternate, cases[verkstaden]))[1] == forward
        assert forward["sources_sha256"] == dict(part=PLATE_PINS[plate], geometry=active.geometry,
                                                 library=active.library.sha256, against=alternate.library.sha256)
        delta = 12 if plate == 2 else 0
        assert (forward["counts"]["gained_full"], forward["counts"]["lost_full"]) == (delta, 0)
        assert (reverse["counts"]["gained_full"], reverse["counts"]["lost_full"]) == (0, delta)
        for row, back, choice in zip(forward["features"], reverse["features"], active.choices, strict=True):
            assert row["feature_key"] == back["feature_key"] == choice.hole.key
            assert row["library"] == back["against"] and row["against"] == back["library"]
            close(row["remaining_delta_mm3"], -back["remaining_delta_mm3"])
            if choice.slot:
                field = None if plate == 2 else dict(mode="straight", center_offset_mm=0.)
                sweep_field(row["library"], field)
                sweep_field(row["against"], dict(mode="offset", center_offset_mm=.0125 if plate == 2 else .4125))
                close(row["remaining_delta_mm3"], -choice.volume if plate == 2 else 0.)
            else:
                sweep_field(row["library"], None)
                sweep_field(row["against"], None)
    assert_rejected(ValueError, compare, studies[0][copenhagen], studies[1][langmuir])


def check_blind(sweep, report, stock, body, libraries):
    winners = {"Copenhagen.tools": (2, 3), "Carbide3D.json": (7, 1), "Catalyst.json": (2, 2),
               "Denhac.json": (4, 6), "Langmuir.json": (3, 1), VERKSTADEN: None}
    for name, library in libraries.items():
        study = sweep.simulate(body, library)
        expected = winners[name]
        assert study.simulated == (6 if expected else 0)
        assert len(study.choices) == 9
        rows = report(study)["features"]
        for index, (choice, row) in enumerate(zip(study.choices[:6], rows[:6], strict=True)):
            assert choice.slot and choice.blind and choice.slot_offset_mm is None
            assert choice.hole.kind == "Blind slot"
            assert choice.hole.faces[0] == (79, 82, 81, 83, 84, 80)[index]
            close(choice.hole.diameter, 6.35)
            close(choice.hole.span, 20.15)
            close(choice.hole.depth, 2.2)
            sweep_field(row, None)
            if expected is None:
                assert choice.tool is None and "straight" in choice.reason.lower()
                assert "offset" not in choice.reason.lower()
                assert row["status"] == "unresolved"
            else:
                assert (choice.tool.row, choice.ties) == expected
                assert choice.candidates == choice.ties
                frame = sweep.frame(choice, 1.)
                assert frame.slot_span_mm is frame.slot_radius_mm is None
                close(frame.removed, 2.2 * slot_area(-20.15/2, 20.15/2, 3.175))
        assert all(c.hole.reason and c.tool is None for c in study.choices[6:])
        assert not stock(body, study).available
    # Row 5 is a real offset-size cutter on both plate widths and exactly half
    # the blind slot width. The blind slot still requires an exact-width disk.
    carbide = libraries["Carbide3D.json"]
    only_narrow = replace(carbide, rows=(carbide.rows[4],))
    blind = sweep.simulate(body, only_narrow)
    assert blind.simulated == 0
    assert all(c.slot and c.tool is None and c.slot_offset_mm is None for c in blind.choices[:6])
    return blind


def check_blockers(sweep, evidence, report, stock, make_cutter, body, studies, records, blind):
    copenhagen, carbide, langmuir = (studies[name] for name in
                                   ("Copenhagen.tools", "Carbide3D.json", "Langmuir.json"))
    i = 3
    hole = carbide.choices[i].hole
    assert hole.key == "slot:0"
    rows = {c.row: c for c in carbide.library.rows}
    assert "flute" in sweep.excluded(hole, rows[1]).lower()
    assert "wider" in sweep.excluded(hole, rows[7]).lower()
    under = sweep.excluded(hole, rows[9]).lower()
    assert ("half" in under or "narrow" in under) and under != sweep.excluded(hole, rows[1]).lower()
    assert sweep.excluded(hole, rows[5]) == ""
    gap = evidence.unresolved_gap(copenhagen, i)
    assert (gap.kind, gap.rows) == ("too_wide", (1, 3, 4, 8, 12))
    close(gap.required_mm, 3.2)
    close(gap.actual_mm, 4.)
    for originals, row in ((carbide, rows[1]), (carbide, rows[9])):
        subset = replace(originals.library, rows=(row,))
        isolated = sweep.simulate(body, subset)
        assert isolated.choices[i].tool is None
        gap = evidence.unresolved_gap(isolated, i)
        if row is rows[1]:
            assert gap is None  # the same genuine record fails width and flute
        else:
            assert gap is not None and gap.rows == (9,)
            close(gap.required_mm, 1.6)
            close(gap.actual_mm, 1.5875)
            close(gap.difference_mm, .0125)
    if blind:
        gap = evidence.unresolved_gap(blind, 0)
        assert gap is not None and gap.rows == (5,) and gap.kind == "too_narrow"
        close(gap.required_mm, 6.35)
        close(gap.actual_mm, 3.175)

    for invalid in (-1, 1.00001, math.inf, math.nan, True, None):
        assert_rejected(ValueError, sweep.frame, langmuir.choices[i], invalid)
    for fraction in (0, .5, 1):
        assert_rejected(ValueError, sweep.frame, copenhagen.choices[i], fraction)
    assert not stock(body, replace(langmuir, library=copenhagen.library)).available
    replaced = replace(langmuir, choices=langmuir.choices[:i] + (copenhagen.choices[i],) + langmuir.choices[i + 1:])
    assert not stock(body, replaced).available
    assert_rejected(ValueError, evidence.explain, replaced)
    # A damaged in-memory reader face cannot supply the original slot proof.
    mesh_faces = body.mesh["faces"].copy()
    face_id = hole.faces[0]
    mesh_faces[face_id] = dict(mesh_faces[face_id], extent="envelope")
    damaged = replace(body, mesh=dict(body.mesh, faces=mesh_faces))
    damage_study = sweep.simulate(damaged, carbide.library)
    assert hole.key not in {choice.hole.key for choice in damage_study.choices}
    assert not stock(damaged, damage_study).available

    original = records["Langmuir.json"][0]
    invalid_holder = dict(original["holder"], segments=[])
    malformed = make_cutter(1, dict(original, holder=invalid_holder))
    assert not malformed.reason and malformed.holder_issue and not malformed.segments
    library = replace(langmuir.library, rows=(malformed, *langmuir.library.rows[1:]))
    damaged_study = sweep.simulate(body, library)
    damaged_choice = damaged_study.choices[i]
    assert damaged_choice.tool is malformed and damaged_choice.slot_offset_mm == langmuir.choices[i].slot_offset_mm
    row = report(damaged_study)["features"][i]
    assert row["status"] == "full" and row["holder_available"] is False
    assert row["holder_issue"] == malformed.holder_issue
    probe = evidence.explain(damaged_study)["features"][i]["holder"]
    assert probe["guid"] == malformed.guid and not probe["segments_mm"]
    assert probe["issue"] == malformed.holder_issue


def check_repeated_ranking(sweep, body, study, reference, evidence, expected_evidence):
    reverse = replace(study.library, rows=tuple(reversed(study.library.rows)))
    checks = 0

    def continue_run():
        nonlocal checks
        checks += 1
        return False

    repeated = sweep.simulate_against(body, reference, reverse, cancelled=continue_run)
    assert repeated.choices == study.choices
    assert repeated.geometry == study.geometry and repeated.source_key == study.source_key
    assert repeated.other_faces == study.other_faces and repeated.library is reverse
    assert all(a.hole is b.hole for a, b in zip(repeated.choices, reference.choices, strict=True))
    assert all(a.tool is b.tool for a, b in zip(repeated.choices, study.choices, strict=True))
    assert evidence.explain(repeated) == expected_evidence
    total = checks
    assert total > 10
    for stop in (1, 9, total - 1):
        checks = 0

        def cancel():
            nonlocal checks
            checks += 1
            return checks == stop

        assert_rejected(InterruptedError, sweep.simulate_against, body, reference, reverse, cancelled=cancel)
        assert checks == stop
    assert sweep.simulate_against(body, reference, reverse, cancelled=lambda: False) == repeated
    stale = replace(reference, geometry=reference.source_key.removeprefix("step:"))
    assert_rejected(ValueError, sweep.simulate_against, body, stale, reverse, cancelled=lambda: False)


def check_half_width(sweep, part, library, openings):
    two_mm = library.rows[57]
    assert two_mm.row == 58 and two_mm.diameter == 2.
    # Re-rank with one genuine record to exercise the inclusive lower bound
    # without the mixed export's exact pool masking the assignment.
    study = sweep.simulate(part, replace(library, rows=(two_mm,)))
    fitted = set()
    for choice in study.choices:
        if not choice.slot:
            continue
        width = openings[choice.hole.key]["wall_diameter"]
        fits = width <= 2 * two_mm.diameter
        fitted.add(fits)
        if fits:
            assert choice.tool is two_mm and choice.ties == choice.candidates == 1
            close(choice.slot_offset_mm, (width - two_mm.diameter) / 2)
            assert sweep.frame(choice, 1.).removed == choice.volume
        else:
            assert choice.tool is None and choice.slot_offset_mm is None
            assert "half" in sweep.excluded(choice.hole, two_mm).lower()
    assert fitted == {True, False}


def main():
    if not __debug__:
        raise RuntimeError("Enable assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("long_plate", "short_plate", "rev_plate", "library_folder", "fixture_folder"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--blind-plate", type=Path)
    args = parser.parse_args()

    sys.path.insert(0, str(ROOT))
    from qcam_core import simulation as sweep, tool_evidence as evidence
    from qcam_core.cutter_library import _cutter, load_cutters
    from qcam_core.cutter_usage import group_by_cutter
    from qcam_core.library_delta import compare, compare_many
    from qcam_core.plate_stock import analyze_stock
    from qcam_core.review_counts import cam
    from qcam_core.setup_project import import_step
    from qcam_core.study_report import report
    from tests.public_cutters import FILES

    legacy = sweep.Frame(1., 0., 0., 2.)
    assert legacy.slot_radius_mm is legacy.slot_span_mm is None
    reader = Path(os.environ["QCAM_READER_PYTHON"])
    plate_paths = (args.long_plate, args.short_plate, args.rev_plate)
    pins = dict(zip(plate_paths, PLATE_PINS, strict=True))
    export_paths = {name: args.library_folder / name for name in FILES}
    export_paths[VERKSTADEN] = args.fixture_folder / VERKSTADEN
    pins.update({export_paths[name]: pin for name, (pin, _, _) in FILES.items()})
    pins[export_paths[VERKSTADEN]] = VERKSTADEN_PIN
    if args.blind_plate:
        pins[args.blind_plate] = BLIND_PIN
    originals = {path: checked_bytes(path, pin) for path, pin in pins.items()}
    records = {name: fusion_rows(originals[path], name) for name, path in export_paths.items()}
    try:
        geometry = [read_sections(reader, pins[path], originals[path]) for path in plate_paths]
        libraries = {name: load_cutters(path, expected_sha256=pins[path]) for name, path in export_paths.items()}
        for name, library in libraries.items():
            validate_rows(library, records[name])
        bodies = [import_step(path, reader, Event()) for path in plate_paths]
        studies = [{name: sweep.simulate(body, library) for name, library in libraries.items()}
                   for body in bodies]
        for plate, (part, case, sections) in enumerate(zip(bodies, studies, geometry, strict=True)):
            reference = case["Copenhagen.tools"]
            height, initial, matched = validate_geometry(part, reference, sections, plate)
            for name, study in case.items():
                assert study.library is libraries[name]
                assert tuple(c.hole for c in study.choices) == tuple(c.hole for c in reference.choices)
                expected_evidence = evidence.explain(study)
                try:
                    validate_choices(sweep, study, report(study), expected_evidence, records[name],
                                     plate, matched, height)
                    check_repeated_ranking(sweep, part, study, reference, evidence, expected_evidence)
                except AssertionError as error:
                    raise AssertionError(f"Failed {part.name} with {name}: {error}") from error
                stock = analyze_stock(part, study)
                assert stock.available, stock.reason
                cumulative = 0.
                for i, choice in enumerate(study.choices):
                    close(stock.at(i, 0.), cumulative)
                    if choice.tool is not None:
                        cumulative += matched[choice.hole.key]["area"] * height
                    close(stock.at(i, 1.), cumulative)
                close(stock.initial, initial)
                close(stock.target, sections["volume"])
                close(stock.covered, cumulative)
                close(initial - stock.target - stock.covered, stock.unresolved)
            if plate != 2:
                check_half_width(sweep, part, libraries[VERKSTADEN], matched)
            if plate == 2:
                for name, full, first in (("Copenhagen.tools", 1, 2), ("Langmuir.json", 13, 0)):
                    assert cam(case[name]) == dict(schema="qcam.review/1", kind="cam", features=13,
                                                  full=full, partial=0, unresolved=13-full, unsupported=0,
                                                  unclassified_faces=6, first_issue=first,
                                                  first_status="unresolved" if first else "none")
                chosen = case["Langmuir.json"]
                groups = group_by_cutter(chosen)
                row1, = [group for group in groups.groups if group.key[:2] == ("record", 1)]
                assert row1.cutter is libraries["Langmuir.json"].rows[0]
                assert [item.index for item in row1.members] == list(range(1, 13))
                assert all((item.status, item.tie_count) == ("full", 1) for item in row1.members)
                assert (groups.source_key, groups.geometry, groups.library_sha256) == (
                    chosen.source_key, chosen.geometry, chosen.library.sha256)
        check_comparisons(compare, compare_many, studies)
        blind = None
        if args.blind_plate:
            part = import_step(args.blind_plate, reader, Event())
            assert part.key == "step:" + BLIND_PIN
            blind = check_blind(sweep, report, analyze_stock, part, libraries)
        check_blockers(sweep, evidence, report, analyze_stock, _cutter, bodies[2], studies[2], records, blind)
    finally:
        for path, pin in pins.items():
            assert checked_bytes(path, pin) == originals[path], path.name
    if args.blind_plate is None:
        print("Through-slot checks passed. The blind control requires --blind-plate MAGNETIC_PLATFORM.STEP.")
    else:
        print("PASS CAM offset slot sweep")


if __name__ == "__main__":
    main()

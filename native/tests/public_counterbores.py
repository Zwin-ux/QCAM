"""Check the compound CAM lane using original STEP and Fusion data, without Qt."""
import argparse
from dataclasses import FrozenInstanceError, replace
from hashlib import sha256
from io import BytesIO
import json
import math
import os
import re
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
BOTTOM = "COVERCHECK_BOTTOM.STEP"
TOP = "COVERCHECK_TOP.STEP"
PLATFORM = "MAGNETIC_PLATFORM.STEP"
BOX = "MINI-fsenzor-box.STEP"
COVER = "MINI-fsenzor-cover.STEP"
DOOR = "MINI-inspection-door.STEP"
COPENHAGEN = "Copenhagen.tools"
CARBIDE = "Carbide3D.json"
LANGMUIR = "Langmuir.json"
DISPLAY = "MINI-display-box.STEP"
MODELS = {
    DISPLAY: "0cbce7139089d4feb493b02a0f27a429514f3251af5969f166aed4c6ce705855",
    BOTTOM: "2b9b78c100c49496123c06c7da94850c7630f883134e8533d4165c1f7f530c39",
    TOP: "1e9aae402d3923ba53df33b8c43e07148d1f5ba919bc6d510179d4a10ba56a0d",
    PLATFORM: "013d70cf2cbebd0c58b35a6908193a5608f8e8195156de37cc795ee91bc13f7f",
    BOX: "c8b06ef5271166c367d27be13e9c8f93a7ae07707033e4d23bd1ed5997285cb6",
    COVER: "e6391172f932b141483f7b8b1a0b560c4260ba1116e588873916ba0ecacb2bd5",
    DOOR: "fae711f6b62a2fd163d7db5607017f51038f1951b9969606643ead0b99b61d62",
}
LIBRARIES = {
    COPENHAGEN: "dd4aa45bdd576dd5026334f9a27d2fd197107aadc14aaea92fb8551e8d8aa473",
    CARBIDE: "fa2c6aec2d7214a212b0a53800e133640a229f97aea6bc014d1b118abc8cc3ac",
    "Catalyst.json": "bb1339c1f01cd3ed997553223eb10385ab360ee0d29b9002c67fa3001b9f3646",
    "Denhac.json": "2bffc78c02e28dd581cc141cf3337fce87a36f20fd639fcf8d6eb8096644853f",
    LANGMUIR: "e274c7d1fac0a85a24e32aea6fab750747299b5451f578f478c2f5133a6f8b4c",
}

# Product face numbering from the pinned CAM/Design observations. The
# independent, flat OCP import uses a different traversal order.
ENTRY = (29.2080005066386, 15.1909116740637, -11.7)
AXIS = (0., 0., -1.)
PLANES = (28, 63, 41)
WALLS = (62, 68)
LOCAL_FACES = ((42, 43), (68,), (62,))
TOL = 1e-5
KERNEL_TOL = 1e-7
EXPECTED_ROWS = {
    COPENHAGEN: (((1, 3, 4, 8, 10, 12), (10,)), ((1, 3, 4, 8, 12), (1, 3, 4, 8, 12))),
    CARBIDE: (((5,), (5,)), ((5,), (5,))),
    "Catalyst.json": (((24, 26), (24, 26)), ((24, 26), (24, 26))),
    "Denhac.json": (((10, 15, 18), (15, 18, 10)), ((10, 15, 18), (15, 18, 10))),
    LANGMUIR: (((1,), (1,)), ((1,), (1,))),
}
COUNTERSINKS = {
    PLATFORM: ((0, 2), (3, 4), (5, 6)),
    BOX: ((55, 56), (58, 57), (60, 61), (93, 94)),
    COVER: ((0, 2),),
    DOOR: (),
    TOP: (),
}
PILOT_OCCURRENCES = {PLATFORM: (9, 8, 7), BOX: (7, 6, 5, 8), COVER: (1,), DOOR: (), TOP: ()}
LOCAL_CONTROLS = {
    PLATFORM: ((1, "full"),),
    BOX: ((1, "unresolved"),),
    COVER: ((2, "unsupported"), (3, "unsupported")),
    DOOR: ((1, "unsupported"),),
    TOP: ((1, "full"),),
}


def hash_bytes(raw):
    return sha256(raw).hexdigest()


def pinned(path, digest):
    raw = path.read_bytes()
    assert raw and hash_bytes(raw) == digest, path.name
    return raw


def near(actual, expected, tol=TOL):
    assert math.isclose(actual, expected, rel_tol=0., abs_tol=tol), (actual, expected)


def shift(point, direction, offset):
    return tuple(x + n * offset for x, n in zip(point, direction))


def occ(path):
    """Child process. Measure the original solid directly with Open CASCADE."""
    from importlib.metadata import version

    from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
    from OCP.BRepClass3d import BRepClass3d_SolidClassifier
    from OCP.BRepGProp import BRepGProp
    from OCP.GeomAbs import GeomAbs_Circle, GeomAbs_Cylinder, GeomAbs_Plane
    from OCP.GProp import GProp_GProps
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.IntCurvesFace import IntCurvesFace_ShapeIntersector
    from OCP.STEPControl import STEPControl_Reader
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_FORWARD, TopAbs_IN, TopAbs_OUT, TopAbs_SOLID
    from OCP.TopExp import TopExp
    from OCP.TopTools import TopTools_IndexedMapOfShape
    from OCP.TopoDS import TopoDS
    from OCP.gp import gp_Dir, gp_Lin, gp_Pnt

    assert version("cadquery-ocp") == "7.7.2"
    original = pinned(path, MODELS[BOTTOM])

    def subshapes(shape, kind):
        indexed = TopTools_IndexedMapOfShape()
        TopExp.MapShapes_s(shape, kind, indexed)
        return tuple(indexed.FindKey(i) for i in range(1, indexed.Extent() + 1))

    source = STEPControl_Reader()
    assert source.ReadFile(str(path)) == IFSelect_RetDone
    assert source.NbRootsForTransfer() == source.TransferRoots() == 1
    solid, = subshapes(source.OneShape(), TopAbs_SOLID)
    faces = tuple(map(TopoDS.Face_s, subshapes(solid, TopAbs_FACE)))
    surfaces = tuple(map(BRepAdaptor_Surface, faces))
    assert len(faces) == 72

    cylinders = []
    for face, surface in zip(faces, surfaces):
        if surface.GetType() != GeomAbs_Cylinder:
            continue
        cylinder = surface.Cylinder()
        origin = cylinder.Location().Coord()
        direction = cylinder.Axis().Direction().Coord()
        if math.dist(origin[:2], ENTRY[:2]) <= TOL and abs(direction[2]) >= 1. - TOL:
            cylinders.append((cylinder.Radius(), face))
    assert len(cylinders) == 2
    (wide_r, wide_wall), (pilot_r, pilot_wall) = sorted(cylinders, key=lambda it: -it[0])
    assert wide_r > pilot_r > 0.

    def rims(wall, radius):
        circles = []
        for edge in subshapes(wall, TopAbs_EDGE):
            curve = BRepAdaptor_Curve(TopoDS.Edge_s(edge))
            if curve.GetType() != GeomAbs_Circle:
                continue
            circle = curve.Circle()
            near(circle.Radius(), radius)
            near(curve.LastParameter() - curve.FirstParameter(), math.tau)
            neighbors = [i for i, (face, surface) in enumerate(zip(faces, surfaces))
                         if surface.GetType() == GeomAbs_Plane
                         and any(edge.IsSame(e) for e in subshapes(face, TopAbs_EDGE))]
            plane, = neighbors
            circles.append((circle.Location().Coord(), plane))
        assert len(circles) == 2
        return {plane: center for center, plane in circles}

    wide = rims(wide_wall, wide_r)
    pilot = rims(pilot_wall, pilot_r)
    shoulder, = wide.keys() & pilot.keys()
    entry_plane, = wide.keys() - pilot.keys()
    exit_plane, = pilot.keys() - wide.keys()
    entry, step, exit = wide[entry_plane], wide[shoulder], pilot[exit_plane]
    near(math.dist(step, pilot[shoulder]), 0.)
    length = math.dist(entry, exit)
    axis = tuple((a - b) / length for a, b in zip(entry, exit))
    shoulder_depth = math.dist(entry, step)
    near(math.dist(step, shift(entry, axis, -shoulder_depth)), 0.)
    for index, sign in ((entry_plane, 1), (shoulder, 1), (exit_plane, -1)):
        normal = surfaces[index].Plane().Axis().Direction().Coord()
        if faces[index].Orientation() != TopAbs_FORWARD:
            normal = tuple(-value for value in normal)
        near(math.dist(normal, tuple(sign * value for value in axis)), 0.)
    gprops = GProp_GProps()
    BRepGProp.SurfaceProperties_s(faces[shoulder], gprops)
    near(gprops.Mass(), math.pi * (wide_r ** 2 - pilot_r ** 2))

    rays = IntCurvesFace_ShapeIntersector()
    rays.Load(solid, KERNEL_TOL)
    classifier = BRepClass3d_SolidClassifier(solid)

    def state_at(point):
        classifier.Perform(gp_Pnt(*point), KERNEL_TOL)
        return classifier.State()

    offset = .001
    for depth, radius, wall in (
        (shoulder_depth / 2, wide_r, wide_wall),
        (shoulder_depth - offset, wide_r, wide_wall),
        (shoulder_depth + offset, pilot_r, pilot_wall),
        ((shoulder_depth + length) / 2, pilot_r, pilot_wall),
    ):
        center = shift(entry, axis, -depth)
        assert state_at(center) == TopAbs_OUT
        for i in range(8):
            angle = math.tau * (i + .5) / 8
            radial = (math.cos(angle), math.sin(angle), 0.)
            rays.Perform(gp_Lin(gp_Pnt(*center), gp_Dir(*radial)), 0., 5.)
            assert rays.IsDone() and rays.NbPnt() > 0
            hit = min(range(1, rays.NbPnt() + 1), key=rays.WParameter)
            assert rays.Face(hit).IsSame(wall)
            near(rays.WParameter(hit), radius)

    for depth, annular_state in ((shoulder_depth - offset, TopAbs_OUT),
                                 (shoulder_depth + offset, TopAbs_IN)):
        center = shift(entry, axis, -depth)
        for radius, expected in ((pilot_r - .1, TopAbs_OUT),
                                 ((wide_r + pilot_r) / 2, annular_state),
                                 (wide_r + .1, TopAbs_IN)):
            assert state_at(shift(center, (1., 0., 0.), radius)) == expected
    assert state_at(shift(entry, axis, offset)) == TopAbs_OUT
    assert state_at(shift(exit, axis, -offset)) == TopAbs_OUT
    assert pinned(path, MODELS[BOTTOM]) == original
    print(json.dumps(dict(entry=entry, axis=axis, radii=(wide_r, pilot_r),
                          edges=(0., shoulder_depth, length), shoulder_area=gprops.Mass()),
                     allow_nan=False))


def raw_library(name, blob):
    if name == COPENHAGEN:
        with ZipFile(BytesIO(blob)) as archive:
            blob = archive.read("tools.json")
    return json.loads(blob)["data"]


def native_dimensions(record):
    geometry = record.get("geometry", {})
    scale = {"inches": 25.4, "millimeters": 1.}[record["unit"]]
    return tuple(geometry.get(k, 0.) * scale for k in ("DC", "LCF"))


def oracle(rows, diameter, end, selected=None):
    # The exact exported diameters in these pools are either identical or
    # separated by more than EPS. These originals do not witness near ties.
    candidates = []
    for number, row in enumerate(rows, 1):
        if row["type"] != "flat end mill" or (selected is not None and number not in selected):
            continue
        disk, flute = native_dimensions(row)
        if diameter / 2 <= disk <= diameter and flute >= end:
            candidates.append((number, disk, row["guid"].strip().lower()))
    largest = max((row[1] for row in candidates), default=0.)
    ties = sorted((row for row in candidates if row[1] == largest), key=lambda row: row[2])
    return tuple(row[0] for row in candidates), tuple(row[0] for row in ties)


def display_section(raw):
    """Independent radii and axial intervals from this pinned STEP's circular trims."""
    text = "".join(raw.decode("ascii").split())
    rows = {int(i): row for i, row in re.findall(r"#(\d+)=([^;]+);", text)}
    assert "GLOBAL_UNIT_ASSIGNED_CONTEXT((#6022," in text
    assert "SI_UNIT(.MILLI.,.METRE.)" in rows[6022]

    def circle(i):
        record = rows[i]
        assert record.startswith("CIRCLE(")
        frame = rows[int(record.split("#")[1].split(",")[0])]
        origin = rows[int(frame.split("#")[1].split(",")[0])]
        center = tuple(float(v) for v in origin.split(",(")[1][:-2].split(","))
        assert center[1:] == (48.96, 18.5)
        return center, float(record.rsplit(",", 1)[1][:-1])

    entry, wide = circle(185)
    shoulder, other = circle(212)
    pilot, narrow = circle(214)
    exit_point, last = circle(175)
    assert shoulder == pilot and wide == other > narrow == last
    assert entry[0] > shoulder[0] > exit_point[0]
    return dict(entry=entry, axis=(1., 0., 0.), radii=(wide, narrow),
                edges=(0., entry[0] - shoulder[0], entry[0] - exit_point[0]))


def stage_specs(measured, walls=WALLS):
    edges = measured["edges"]
    return tuple((face, start, end, 2 * radius, math.pi * radius ** 2 * (end - start))
                 for face, start, end, radius in zip(walls, edges, edges[1:], measured["radii"]))


def holder_record(tool, record):
    holder = record.get("holder")
    if not holder:
        assert not tool.segments and not tool.holder_name and tool.holder_issue
        return
    assert tool.holder_name == holder["description"] and not tool.holder_issue
    scale = {"inches": 25.4, "millimeters": 1.}[holder["unit"]]
    rows = tuple(tuple(segment[key] * scale for key in ("height", "lower-diameter", "upper-diameter"))
                 for segment in holder["segments"])
    assert tool.segments == rows and tool.stickout is None


def check_result(result, body, library, records, measured, expected, *, walls=WALLS, planes=PLANES):
    specs = stage_specs(measured, walls)
    profile = result.profile
    assert (profile.source_key, profile.geometry, profile.receipt_sha256) == (
        body.key, body.index.geometry_digest, hash_bytes(body.regions))
    assert result.library_sha256 == library.sha256
    assert profile.kind == "counterbore" and profile.faces == (*walls, planes[1])
    assert (profile.entry_face, profile.shoulder_face, profile.exit_face) == planes
    near(math.dist(profile.entry_mm, measured["entry"]), 0.)
    near(math.dist(profile.axis, measured["axis"]), 0.)
    near(profile.depth_mm, measured["edges"][-1])
    assert type(result.stages) is tuple and len(result.stages) == 2
    candidates_by_number = {tool.row: tool for tool in library.rows}
    covered, remaining = [], []
    for stage, observation, bounds, rank in zip(result.stages, profile.stages, specs, expected, strict=True):
        face, start, end, diameter, volume = bounds
        candidates, ties = rank
        assert observation.face == stage.face == face and observation.kind == "cylinder"
        near(observation.start_diameter_mm, diameter)
        near(observation.end_diameter_mm, diameter)
        near(observation.depth_mm, end - start)
        near(stage.start_mm, start)
        near(stage.end_mm, end)
        near(stage.diameter_mm, diameter)
        near(stage.nominal_mm3, volume)
        assert stage.required_reach_mm == stage.end_mm
        near(stage.required_reach_mm, end)
        assert stage.candidates == len(candidates)
        assert type(stage.ties) is tuple and tuple(row.row for row in stage.ties) == ties
        if not ties:
            assert stage.tool is None
            reason = stage.reason.casefold()
            assert "fit" in reason and "reach" in reason and ("mouth" in reason or "entry" in reason)
            assert stage.covered_mm3 == 0.
            remaining.append(volume)
            continue

        assert stage.tool is candidates_by_number[ties[0]] and not stage.reason
        near(stage.covered_mm3, volume)
        covered.append(volume)
        for tool, number in zip(stage.ties, ties, strict=True):
            original = records[number - 1]
            assert tool is candidates_by_number[number]
            assert tool.guid == original["guid"].strip().lower()
            assert tool.description == original["description"].strip()
            assert (tool.diameter, tool.flute) == native_dimensions(original)
            holder_record(tool, original)

        # Radially, every point in every disk is within center travel + disk
        # radius. The opposite bound shows the center is contained, including
        # the exact-width cutter, which has zero center travel.
        disk_radius = stage.tool.diameter / 2
        center_circle = diameter / 2 - disk_radius
        assert 0. <= center_circle <= disk_radius
        near(center_circle + disk_radius, diameter / 2)
        if start > 0.:
            assert center_circle + disk_radius < measured["radii"][0]

    assert result.status == ("unresolved", "partial", "full")[len(covered)]
    nominal = math.fsum(entry[-1] for entry in specs)
    near(profile.volume_mm3, nominal)
    near(result.nominal_mm3, nominal)
    near(result.covered_mm3, math.fsum(covered))
    near(result.remaining_mm3, math.fsum(remaining))
    near(result.covered_mm3 + result.remaining_mm3, nominal)
    for item, field in ((result, "library_sha256"), (result.stages[0], "face")):
        try:
            setattr(item, field, getattr(item, field))
        except (FrozenInstanceError, AttributeError):
            pass
        else:
            raise AssertionError(f"Mutable compound result field {field}")


def receipt_variant(body, edit):
    """Alter only in-memory observation evidence of the genuine solid."""
    record = json.loads(body.regions)
    edit(record)
    return replace(body, regions=json.dumps(record, allow_nan=False).encode())


def mutate_opening(record, edit):
    opening, = record["staged"]["openings"]
    edit(opening)


def drift_diameter(record, stage_index):
    """The prior verifier tolerates tiny disagreement across a declared cylinder."""
    opening, = record["staged"]["openings"]
    opening["stages"][stage_index]["end_diameter_mm"] += 2e-7
    radii = ((s["start_diameter_mm"] / 2, s["end_diameter_mm"] / 2, s["depth_mm"])
             for s in opening["stages"])
    opening["volume_mm3"] = math.fsum(math.pi * depth * (a*a + a*b + b*b) / 3
                                     for a, b, depth in radii)


def refuses(exception, invoke):
    try:
        invoke()
    except exception:
        return
    raise AssertionError(f"Expected {exception.__name__}")


class ObservedRows(tuple):
    """Use real row objects and signal while a consumer is reading them."""
    def __new__(cls, rows, signal=None, interrupt_at=None):
        result = super().__new__(cls, rows)
        result.signal = signal
        result.interrupt_at = interrupt_at
        result.visits = 0
        return result

    def __iter__(self):
        for item in super().__iter__():
            self.visits += 1
            if self.signal is not None and self.visits == self.interrupt_at:
                self.signal.set()
            yield item


def main(step_folder, library_folder):
    from qcam_core import counterbores, regions, review_brief, review_counts, stepped_profiles
    from qcam_core.cutter_library import load_cutters
    from qcam_core.library_delta import compare, compare_many
    from qcam_core.plate_stock import analyze_stock
    from qcam_core.setup_project import import_step, new_project
    from qcam_core.simulation import Study, frame, simulate, simulate_against
    from qcam_core.study_report import report, status_of
    from qcam_core.tool_evidence import explain

    models = {name: (step_folder / name).absolute() for name in MODELS}
    library_paths = {name: (library_folder / name).absolute() for name in LIBRARIES}
    pins = {**MODELS, **LIBRARIES}
    paths = {**models, **library_paths}
    originals = {name: pinned(path, pins[name]) for name, path in paths.items()}
    reader = Path(os.environ["QCAM_READER_PYTHON"]).absolute()
    try:
        with TemporaryDirectory(prefix="qcam-counterbore-oracle-") as scratch:
            child = subprocess.run([str(reader), "-IB", str(Path(__file__).resolve()),
                                    "--occ", str(models[BOTTOM])],
                                   cwd=scratch, capture_output=True, text=True, timeout=40)
        assert child.returncode == 0 and child.stdout, child.stderr
        measured = json.loads(child.stdout.splitlines()[-1])
        near(math.dist(measured["entry"], ENTRY), 0.)
        near(math.dist(measured["axis"], AXIS), 0.)
        near(math.dist(measured["edges"], (0., 3., 7.5)), 0.)
        near(math.dist(measured["radii"], (3., 2.4)), 0.)
        near(measured["shoulder_area"], 3.24 * math.pi)
        specs = stage_specs(measured)
        near(specs[0][-1], 84.823001647)
        near(specs[1][-1], 81.430081581)
        print("PASS counterbore independent OCP geometry, 32 radial rays, annular shoulder and through exit",
              flush=True)

        records = {name: raw_library(name, originals[name]) for name in LIBRARIES}
        raw_expectations = {
            name: tuple(oracle(rows, diameter, end) for _, _, end, diameter, _ in specs)
            for name, rows in records.items()
        }
        assert raw_expectations == EXPECTED_ROWS
        libraries = {name: load_cutters(path, expected_sha256=pins[name]) for name, path in library_paths.items()}
        bodies = {name: import_step(path, reader, Event()) for name, path in models.items()}
        for name, body in bodies.items():
            assert body.raw == originals[name] and body.key == "step:" + pins[name]
        # The wide wall follows the pilot in this model's face order.
        display = bodies[DISPLAY]
        section = display_section(originals[DISPLAY])
        assert section["radii"] == (3.25, 1.75)
        near(math.dist(section["edges"], (0., 1.52, 9.27)), 0.)
        for name, library in libraries.items():
            study = simulate(display, library)
            result, = study.counterbores
            assert result.status == ("partial" if name == COPENHAGEN else "full")
            expected = tuple(oracle(records[name], 2 * r, end)
                             for r, end in zip(section["radii"], section["edges"][1:], strict=True))
            check_result(result, display, library, records[name], section, expected,
                         walls=(168, 162), planes=(45, 163, 14))
            near(result.nominal_mm3, 125.0020081909)
            assert study.simulated == (1 if name == COPENHAGEN else 2)
        bottom = bodies[BOTTOM]
        assert len(bottom.mesh["faces"]) == 72
        receipt = regions.inspect(bottom)
        without_staged = receipt_variant(bottom, lambda data: data.update(staged=None))
        assert regions.inspect(without_staged)["floors"] == receipt["floors"]
        assert counterbores.assess(without_staged, libraries[COPENHAGEN]) == ()
        studies = {}
        legacy = {}

        def check_unchanged(model, current, baseline):
            assert replace(current, counterbores=()) == baseline
            assert current.simulated == baseline.simulated
            assert report(current) == report(baseline) and explain(current) == explain(baseline)
            assert review_counts.cam(current) == review_counts.cam(baseline) == dict(
                schema="qcam.review/1", kind="cam", features=3, full=2, partial=0,
                unresolved=0, unsupported=1, unclassified_faces=69,
                first_issue=3, first_status="unsupported")
            assert analyze_stock(model, current) == analyze_stock(model, baseline)
            for left, right in zip(current.choices, baseline.choices, strict=True):
                if left.disk is None:
                    refuses(ValueError, lambda: frame(left, 0.))
                    refuses(ValueError, lambda: frame(right, 0.))
                    continue
                for position in (0., .375, 1.):
                    assert frame(left, position) == frame(right, position)

        for name, library in libraries.items():
            assert library.name == name and library.sha256 == pins[name]
            study = studies[name] = simulate(bottom, library)
            reference = legacy[name] = simulate(without_staged, library)
            assert study.library is library
            assert study.source_key == bottom.key and study.geometry == bottom.index.geometry_digest
            assert type(study.counterbores) is tuple
            direct, = counterbores.assess(bottom, library)
            stored, = study.counterbores
            assert direct == stored
            check_result(stored, bottom, library, records[name], measured, raw_expectations[name])
            reverse = replace(library, rows=library.rows[::-1])
            assert counterbores.assess(bottom, reverse) == (stored,)
            assert tuple(choice.hole.faces for choice in study.choices) == LOCAL_FACES
            assert tuple(choice.hole.key for choice in study.choices) == ("feature:0", "feature:1", "feature:2")
            assert tuple(status_of(choice) for choice in study.choices) == ("full", "full", "unsupported")
            assert study.simulated == 2 and study.other_faces == 69
            local, pilot, unsupported = report(study)["features"]
            assert (local["feature"], pilot["feature"], unsupported["feature"]) == (1, 2, 3)
            assert pilot["row"] == stored.stages[1].tool.row
            near(pilot["nominal_mm3"], specs[1][-1])
            assert unsupported["nominal_mm3"] is unsupported["remaining_mm3"] is None
            assert stepped_profiles.member((stored.profile,), study.choices[0].hole.faces) is None
            assert stepped_profiles.member((stored.profile,), (PLANES[1],)) is None
            assert stepped_profiles.member((stored.profile,), WALLS) is None
            assert stepped_profiles.member((stored.profile,), (68,)) == (stored.profile, 1)
            assert stepped_profiles.member((stored.profile,), (62,)) == (stored.profile, 0)
            assert not analyze_stock(bottom, study).available
            check_unchanged(bottom, study, reference)

        original_review = review_brief.encode(new_project(bottom), None)
        assert original_review == review_brief.encode(new_project(without_staged), None)
        print("PASS counterbore 5 Fusion libraries, 10 stage ranks, exact rows and unchanged legacy projections",
              flush=True)

        controls = (
            (COPENHAGEN, (10,), "partial", (10, None)),
            (LANGMUIR, (3,), "unresolved", (None, None)),
            (CARBIDE, (1, 9), "unresolved", (None, None)),
            (CARBIDE, (4,), "unresolved", (None, None)),
            ("Catalyst.json", (19, 24), "full", (24, 24)),
            ("Denhac.json", (10,), "full", (10, 10)),
        )
        for name, numbers, status, winners in controls:
            library = libraries[name]
            subset = replace(library, rows=tuple(library.rows[n - 1] for n in numbers))
            result, = counterbores.assess(bottom, subset)
            assert result.status == status
            assert tuple(stage.tool.row if stage.tool else None for stage in result.stages) == winners
            expected = tuple(oracle(records[name], diameter, end, selected=numbers)
                             for _, _, end, diameter, _ in specs)
            check_result(result, bottom, subset, records[name], measured, expected)
        long_name = libraries["Denhac.json"].rows[9]
        assert len(long_name.description) == 136 and '"' in long_name.description
        assert long_name.label == f"{long_name.kind} · {long_name.guid[:8]}"
        legacy_name = replace(long_name, description="")
        assert long_name == legacy_name and hash(long_name) == hash(legacy_name)
        near(libraries[COPENHAGEN].rows[9].diameter, 6.)
        near(libraries[COPENHAGEN].rows[9].flute, 21.)
        near(libraries[COPENHAGEN].rows[0].flute, 17.)
        assert libraries[LANGMUIR].rows[0].holder_name == "Langmuir Collet"
        assert 2 * len(libraries[COPENHAGEN].rows) < 1_000_000
        repeated = (libraries[COPENHAGEN].rows[0],) * 500_001
        oversized = ObservedRows(repeated)
        assert counterbores.assess(bottom, replace(libraries[COPENHAGEN], rows=oversized)) == ()
        assert oversized.visits == 0, "The work cap must be applied before scanning the rows."

        for name, faces in COUNTERSINKS.items():
            body = bodies[name]
            verified = stepped_profiles.verified(body)
            assert (verified is not None and tuple(profile.faces for profile in verified) == faces), name
            study = simulate(body, libraries[COPENHAGEN])
            assert study.counterbores == counterbores.assess(body, study.library) == (), name
            for profile, occurrence in zip(verified, PILOT_OCCURRENCES[name], strict=True):
                assert profile.kind == "countersink"
                choice = study.choices[occurrence - 1]
                assert choice.hole.faces == (profile.faces[1],)
                assert stepped_profiles.member(verified, choice.hole.faces) == (profile, 1)
                if profile.faces in ((93, 94), (0, 2)) and name in (BOX, COVER):
                    near(math.dist(profile.axis, (0., 1., 0.)), 0.)
            for occurrence, status in LOCAL_CONTROLS[name]:
                assert status_of(study.choices[occurrence - 1]) == status
            if name in (COVER, DOOR):
                excluded = regions.inspect(body)["staged"]["excluded"]
                refused_faces = {(49,), (50,)} if name == COVER else {(33, 34, 44)}
                assert refused_faces <= {tuple(row["faces"]) for row in excluded}

        library = libraries[COPENHAGEN]
        active = studies[COPENHAGEN]
        # Remove only the shoulder reference from the decoded reader reply.
        # The original receipt, local walls and assigned pilot stay intact.
        validate_stages = regions.staged.validate

        def missing_shoulder(reply, expected):
            opening, = reply["openings"]
            assert opening["shoulder_face"] == PLANES[1]
            with patch.dict(opening, shoulder_face=None):
                validate_stages(reply, expected)

        with patch.object(regions.staged, "validate", side_effect=missing_shoulder):
            refuses(ValueError, lambda: regions.inspect(bottom))
            incomplete = simulate(bottom, library)
            assert incomplete.counterbores == ()
            check_unchanged(bottom, incomplete, legacy[COPENHAGEN])
            assert simulate_against(bottom, active, libraries[CARBIDE],
                                    cancelled=Event().is_set) == legacy[CARBIDE]
        assert regions.inspect(bottom) == receipt and simulate(bottom, library) == active

        # The other cover has a raised island. Losing an inner edge must
        # invalidate the observation without offering its material for removal.
        top = bodies[TOP]
        evidence = regions.inspect(top)
        floor, = (row for row in evidence["floors"]["floors"] if row["face"] == 27)
        island, = floor["islands"]
        assert floor["kind"] == "island" and island["cap"] == 38
        assert island["edges"] == [3, 5, 8, 11, 14, 17, 20, 25, 27]
        assert [side["edge"] for side in floor["outer"]] == [
            30, 34, 35, 38, 41, 46, 49, 52, 53, 56, 59, 62, 65, 68, 71, 76, 79, 81]
        # A separate flat STEPControl read and adaptive surface integration
        # measured closed 18- and 9-edge wires at Z=1.5 and a cap at Z=2.05.
        near(floor["z_mm"], 1.5)
        near(floor["area_mm2"], 17.361485725762556)
        near(island["height_mm"], .55)
        near(island["area_mm2"], 3.1635907237711796)
        top_study = simulate(top, library)
        only, = top_study.choices
        assert only.hole.kind == "Through hole" and only.hole.faces == (83,)
        assert not analyze_stock(top, top_study).available
        validate_floors = regions.floors.validate

        def missing_edge(reply, expected):
            observed, = (row for row in reply["floors"] if row["face"] == 27)
            inner, = observed["islands"]
            with patch.dict(inner, edges=inner["edges"][:-1]):
                validate_floors(reply, expected)

        with patch.object(regions.floors, "validate", side_effect=missing_edge):
            refuses(ValueError, lambda: regions.inspect(top))
            assert simulate(top, library) == top_study
        assert regions.inspect(top) == evidence
        print("PASS missing shoulder, unchanged pilot and incomplete island loop", flush=True)

        opposite = receipt_variant(bottom, lambda data: mutate_opening(
            data, lambda row: row.update(axis=[-v for v in row["axis"]])))
        duplicate = receipt_variant(bottom, lambda data: mutate_opening(
            data, lambda row: row["stages"][1].update(face=row["stages"][0]["face"])))
        missing_rim = receipt_variant(bottom, lambda data: mutate_opening(
            data, lambda row: row.update(exit_face=row["entry_face"])))
        conflicting = receipt_variant(bottom, lambda data: data["staged"]["excluded"].append(
            {"faces": [WALLS[1]], "reason": "Conflicting ownership"}))
        unsupported = (
            ("missing receipt", replace(bottom, regions=None)),
            ("foreign receipt", replace(bottom, regions=bodies[PLATFORM].regions)),
            ("stale source bytes", replace(bottom, raw=bodies[TOP].raw)),
            ("foreign geometry index", replace(bottom, index=bodies[TOP].index)),
            ("truncated receipt", replace(bottom, regions=bottom.regions[:-1])),
            ("opposite axis", opposite),
            ("duplicate wall", duplicate),
            ("missing distinct exit rim", missing_rim),
            ("wall in exclusion", conflicting),
            ("assembly marker", replace(bottom, assembly_v2=True)),
        )
        for name, changed in unsupported:
            assert counterbores.assess(changed, library) == (), name
        for i in (0, 1):
            changed = receipt_variant(bottom, lambda data: drift_diameter(data, i))
            drifted, = stepped_profiles.verified(changed)
            assert drifted.stages[i].start_diameter_mm != drifted.stages[i].end_diameter_mm
            assert counterbores.assess(changed, library) == (), "Cylinder endpoints must match exactly."
        for changed in (opposite, duplicate, missing_rim, conflicting):
            simulated = simulate(changed, library)
            assert simulated.counterbores == ()
            check_unchanged(bottom, simulated, legacy[COPENHAGEN])
        refreshed_body = replace(bottom, regions=bottom.regions.rstrip() + b" \n")
        assert regions.inspect(refreshed_body) == receipt and refreshed_body.regions != bottom.regions
        newer, = simulate(refreshed_body, library).counterbores
        fresh = stepped_profiles.verified(refreshed_body)
        old, = active.counterbores
        assert old.profile != newer.profile and fresh == (newer.profile,)
        assert replace(newer.profile, receipt_sha256=old.profile.receipt_sha256) == old.profile
        refuses(ValueError, lambda: stepped_profiles.datums(refreshed_body, (old.profile,)))
        assert stepped_profiles.datums(refreshed_body, fresh)
        assert simulate(bottom, library) == active
        print("PASS counterbore genuine rejection controls, 8 countersinks, stale receipts and bounded work", flush=True)

        no_cancel = Event().is_set
        b = libraries[LANGMUIR]
        candidate = simulate_against(bottom, active, b, cancelled=no_cancel)
        assert candidate == studies[LANGMUIR] and candidate.library is b
        assert candidate.counterbores[0].library_sha256 != old.library_sha256
        assert candidate.counterbores[0].profile == old.profile
        assert simulate_against(bottom, candidate, library, cancelled=no_cancel) == active
        direct = compare(active, candidate)
        backward = compare(candidate, active)
        assert compare_many(active, (candidate, active)) == (direct, compare(active, active))
        assert direct == compare(legacy[COPENHAGEN], legacy[LANGMUIR])
        assert backward == compare(legacy[LANGMUIR], legacy[COPENHAGEN])
        assert direct["counts"]["library"] == backward["counts"]["against"] == dict(
            full=2, partial=0, unresolved=0, unsupported=1)
        for left, right in zip(direct["features"], backward["features"], strict=True):
            assert left["library"] == right["against"] and left["against"] == right["library"]
        changed_result = simulate_against(refreshed_body, active, b, cancelled=no_cancel)
        assert changed_result.counterbores[0].profile == newer.profile
        assert changed_result.counterbores[0].library_sha256 == b.sha256
        assert simulate_against(opposite, active, b, cancelled=no_cancel) == legacy[LANGMUIR]
        for stale in (bodies[TOP], replace(bottom, index=replace(bottom.index, geometry_digest="0" * 64))):
            refuses(ValueError, lambda: simulate_against(stale, active, b, cancelled=no_cancel))
        assert not Study(active.source_key, active.geometry, active.library,
                         active.choices, active.other_faces).counterbores

        cancelled = Event()
        cancelled.set()
        refuses(InterruptedError, lambda: counterbores.assess(bottom, library, cancelled=cancelled.is_set))
        refuses(InterruptedError, lambda: simulate_against(bottom, active, b, cancelled=cancelled.is_set))
        for stop in (4, len(library.rows) + 4):
            cancelled.clear()
            watched = ObservedRows(library.rows, cancelled, stop)
            refuses(InterruptedError, lambda: counterbores.assess(
                bottom, replace(library, rows=watched), cancelled=cancelled.is_set))
            assert cancelled.is_set() and watched.visits == stop

        verify = stepped_profiles.verified
        interrupted = Event()

        def cancel_after_verification(body):
            found = verify(body)
            assert found == (old.profile,)
            interrupted.set()
            return found

        with patch.object(stepped_profiles, "verified", side_effect=cancel_after_verification) as observed:
            refuses(InterruptedError, lambda: simulate_against(bottom, active, b, cancelled=interrupted.is_set))
            assert observed.call_count == 1 and interrupted.is_set()
        assert studies[COPENHAGEN] == active == simulate(bottom, library)
        cold = import_step(models[BOTTOM], reader, Event())
        assert cold is not bottom and cold.regions == bottom.regions
        assert simulate(cold, library) == active
        print("PASS counterbore independent A/B/A binding, interrupted comparison and cold repeat", flush=True)
    finally:
        for name, path in paths.items():
            assert pinned(path, pins[name]) == originals[name], name
    assert not any(name.startswith(("PySide6", "qcam_native")) for name in sys.modules)
    print("PASS public counterbores | 7 STEP originals and 5 Fusion exports", flush=True)


if __name__ == "__main__":
    assert __debug__
    if sys.argv[1:2] == ["--occ"]:
        occ(Path(sys.argv[2]))
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("step_folder", type=Path)
        parser.add_argument("library_folder", type=Path)
        args = parser.parse_args()
        sys.path.insert(0, str(ROOT))
        main(args.step_folder, args.library_folder)

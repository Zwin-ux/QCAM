"""Check verified through-slot edits against direct OCC transfers of real public plates."""
import argparse
from dataclasses import dataclass, replace
from hashlib import sha256
from itertools import combinations
import json
import math
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch


EPS = 1e-5
ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class Original:
    sha: str
    faces: tuple
    ends: tuple
    width: float
    depth: float
    volume: float
    openings: int
    slots: int


# The YZ cap centers, opening counts and source mass below come from a direct
# STEP transfer, enumerating inner circular/linear wires on the two X skins.
SHORT = Original(
    "a028b681e9aa899326a5f32d244c432665659507f1b53c208d6fd3dba28c684f",
    (1, 28, 29, 30), ((24., -37.5), (24., -32.813708498985)),
    4., 2.5, 4570.755559075187, 21, 12,
)
LONG = Original(
    "7d339d45bc1b8324045a3fe8a59feb29a4a74ea79a6fd9fe31d2c618ea7a1911",
    (1, 63, 160, 161), ((135.514718625761, -29.985281374239), (136., -29.5)),
    4., 2.5, 12629.461110911736, 69, 40,
)
REV = Original(
    "6cb0558f0fa0e3baa04ea75446422660dce1b5aa831cbd8addccf7b14f2af298",
    (1, 2, 3, 4), ((6.928203230276, 4.), (8.856406460551, 3.)),
    3.2, 3., 2462.2538796522795, 13, 10,
)
BLIND = "013d70cf2cbebd0c58b35a6908193a5608f8e8195156de37cc795ee91bc13f7f"


def near(a, b):
    return math.isclose(a, b, abs_tol=EPS, rel_tol=1e-8)


def midpoint(a, b):
    return tuple((p + q) / 2 for p, q in zip(a, b))


def move(point, direction, distance):
    return tuple(p + v * distance for p, v in zip(point, direction))


def ordered(points):
    return tuple(sorted(points, key=lambda p: tuple(round(v, 7) for v in p)))


def direction(a, b):
    span = math.dist(a, b)
    return tuple((q - p) / span for p, q in zip(a, b))


def same_profile(a, b):
    return (near(a[0], b[0]) and len(a[1]) == len(b[1])
            and all(math.dist(p, q) <= EPS for p, q in zip(ordered(a[1]), ordered(b[1]))))


def opening_position(profile):
    ends = profile[1]
    return midpoint(ends[0], ends[-1])


def match_profiles(expected, observed):
    assert len(expected) == len(observed), (len(expected), len(observed))
    mapping = tuple(tuple(i for i, seen in enumerate(observed) if same_profile(profile, seen))
                    for profile in expected)
    assert all(len(hit) == 1 for hit in mapping), mapping
    result = tuple(hit[0] for hit in mapping)
    assert len(set(result)) == len(observed), result
    return result


def clearance(profile_a, profile_b):
    width_a, arc_centers_a = profile_a
    width_b, arc_centers_b = profile_b
    a0, a1 = arc_centers_a[0], arc_centers_a[-1]
    b0, b1 = arc_centers_b[0], arc_centers_b[-1]

    def side(a, b, point):
        return (b[0] - a[0]) * (point[1] - a[1]) - (b[1] - a[1]) * (point[0] - a[0])

    def point_segment(point, start, end):
        span = math.dist(start, end)
        if span == 0:
            return math.dist(point, start)
        vector = direction(start, end)
        offset = math.fsum((p - s) * d for p, s, d in zip(point, start, vector))
        projection = move(start, vector, min(max(offset, 0.), span))
        return math.dist(point, projection)

    if side(a0, a1, b0) * side(a0, a1, b1) < 0 and side(b0, b1, a0) * side(b0, b1, a1) < 0:
        centerline_distance = 0.
    else:
        centerline_distance = min(point_segment(a0, b0, b1), point_segment(a1, b0, b1),
                                  point_segment(b0, a0, a1), point_segment(b1, a0, a1))
    return centerline_distance - (width_a + width_b) / 2


def edge_clearance(profile, bounds):
    width, ends = profile
    return min(min(point[i] - bounds[1 + i], bounds[4 + i] - point[i])
               for point in ends for i in range(2)) - width / 2


def assert_disjoint(profiles, bounds):
    assert all(edge_clearance(profile, bounds) > EPS for profile in profiles)
    assert all(clearance(a, b) > EPS for a, b in combinations(profiles, 2))


def occ(before_path, after_path=None, ends=None, growth=0., blind=False):
    """Read only the given files in the configured OCC interpreter, without QCAM."""
    from OCP.Bnd import Bnd_Box
    from OCP.BRep import BRep_Tool
    from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
    from OCP.BRepBndLib import BRepBndLib
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.BRepClass3d import BRepClass3d_SolidClassifier
    from OCP.BRepGProp import BRepGProp
    from OCP.BRepTools import BRepTools
    from OCP.GeomAbs import GeomAbs_Circle, GeomAbs_Line, GeomAbs_Plane
    from OCP.GProp import GProp_GProps
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.STEPControl import STEPControl_Reader
    from OCP.TopAbs import (
        TopAbs_EDGE, TopAbs_FACE, TopAbs_IN, TopAbs_OUT, TopAbs_SHELL, TopAbs_SOLID, TopAbs_WIRE,
    )
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS
    from OCP.gp import gp_Pnt

    def shapes(shape, kind):
        explorer = TopExp_Explorer(shape, kind)
        while explorer.More():
            yield explorer.Current()
            explorer.Next()

    def bounds(shape):
        box = Bnd_Box()
        BRepBndLib.AddOptimal_s(shape, box, False, False)
        return box.Get()

    def volume(shape):
        properties = GProp_GProps()
        BRepGProp.VolumeProperties_s(shape, properties, True, False, False)
        return properties.Mass()

    def read(path):
        reader = STEPControl_Reader()
        assert reader.ReadFile(str(path)) == IFSelect_RetDone, path.name
        assert reader.NbRootsForTransfer() == reader.TransferRoots() == 1, path.name
        solids = list(shapes(reader.OneShape(), TopAbs_SOLID))
        assert len(solids) == 1, path.name
        solid = TopoDS.Solid_s(solids[0])
        shells = list(shapes(solid, TopAbs_SHELL))
        assert len(shells) == 1 and BRep_Tool.IsClosed_s(shells[0]), path.name
        assert BRepCheck_Analyzer(solid).IsValid() and volume(solid) > 0, path.name
        return solid

    def wire_profile(wire):
        arcs = []
        lines = []
        for edge in shapes(wire, TopAbs_EDGE):
            curve = BRepAdaptor_Curve(TopoDS.Edge_s(edge))
            first, last = curve.FirstParameter(), curve.LastParameter()
            if curve.GetType() == GeomAbs_Line:
                lines.append(math.dist(curve.Value(first).Coord(), curve.Value(last).Coord()))
                continue
            assert curve.GetType() == GeomAbs_Circle
            circle = curve.Circle()
            assert near(abs(circle.Axis().Direction().X()), 1.)
            center, radius = circle.Location().Coord()[1:], circle.Radius()
            hits = [cap for cap in arcs if math.dist(cap[0], center) <= EPS and near(cap[1], radius)]
            if hits:
                assert len(hits) == 1
                hits[0][2] += abs(last - first)
            else:
                arcs.append([center, radius, abs(last - first)])
        assert len(arcs) in (1, 2) and all(near(cap[1], arcs[0][1]) for cap in arcs), arcs
        points = ordered(cap[0] for cap in arcs)
        if len(arcs) == 1:
            assert not lines and near(arcs[0][2], math.tau)
        else:
            assert len(lines) == 2 and all(near(line, math.dist(*points)) for line in lines)
            assert all(near(cap[2], math.pi) for cap in arcs), arcs
        return arcs[0][1] * 2, points

    def measure(solid):
        envelope = bounds(solid)
        faces = {}
        areas = {}
        for item in shapes(solid, TopAbs_FACE):
            face = TopoDS.Face_s(item)
            surface = BRepAdaptor_Surface(face)
            if surface.GetType() != GeomAbs_Plane:
                continue
            normal = surface.Plane().Axis().Direction().Coord()
            for side in range(6):
                axis = side % 3
                rectangle = list(envelope)
                rectangle[axis] = rectangle[axis + 3] = envelope[side]
                if near(abs(normal[axis]), 1.) and math.dist(bounds(face), rectangle) <= EPS:
                    assert side not in faces, side
                    faces[side] = face
                    properties = GProp_GProps()
                    BRepGProp.SurfaceProperties_s(face, properties, False, False)
                    areas[side] = properties.Mass()
        assert len(faces) == 6, tuple(faces)
        rims = []
        mass = volume(solid)
        dimensions = tuple(envelope[i + 3] - envelope[i] for i in range(3))
        for side, face in faces.items():
            axis = side % 3
            skin = axis == 0
            assert near(areas[side], (mass if skin else math.prod(dimensions)) / dimensions[axis])
            outer = BRepTools.OuterWire_s(face)
            wires = [wire for wire in shapes(face, TopAbs_WIRE) if not wire.IsSame(outer)]
            if skin:
                rims.append(tuple(map(wire_profile, wires)))
            else:
                assert not wires, side
        match_profiles(*rims)
        assert_disjoint(rims[0], envelope)
        return dict(bounds=envelope, depth=dimensions[0], volume=mass, profiles=rims[0])

    def difference(a, b):
        difference = BRepAlgoAPI_Cut(a, b)
        assert difference.IsDone()
        shape = difference.Shape()
        assert not shape.IsNull() and BRepCheck_Analyzer(shape).IsValid()
        return volume(shape)

    before = read(before_path)
    if blind:
        # Two original cap centers straddle this point in the Prusa recess.
        # The original cut is open near Z=7 and solid below its Z=4.8 floor.
        center = midpoint((0., 17.788210243795), (0., 37.938210243795))
        assert BRepClass3d_SolidClassifier(before, gp_Pnt(*center, 6.), 1e-7).State() == TopAbs_OUT
        assert BRepClass3d_SolidClassifier(before, gp_Pnt(*center, 4.5), 1e-7).State() == TopAbs_IN
        return dict(volume=volume(before))
    source = measure(before)
    if after_path is None:
        return source
    after = read(after_path)
    revised = measure(after)
    assert math.dist(source["bounds"], revised["bounds"]) <= EPS
    assert near(source["depth"], revised["depth"])
    original_profiles = source["profiles"]
    matches = [i for i, profile in enumerate(original_profiles)
               if len(profile[1]) == 2 and same_profile(profile, (profile[0], ends))]
    assert len(matches) == 1, matches
    selected = matches[0]
    width, (first, last) = original_profiles[selected]
    unit = direction(first, last)
    expected = list(original_profiles)
    new_ends = (move(first, unit, -growth / 2), move(last, unit, growth / 2))
    expected[selected] = (width, new_ends)
    reassigned = match_profiles(expected, revised["profiles"])
    _, (new_first, new_last) = revised["profiles"][reassigned[selected]]
    assert near(math.dist(first, new_first), growth / 2)
    assert near(math.dist(last, new_last), growth / 2)
    assert math.dist(midpoint(first, last), midpoint(new_first, new_last)) <= EPS

    # Each cap extends by half the length increment. Classify one point strictly
    # inside each gained lobe at three different depths of the original stock.
    tips = (move(first, unit, -(width / 2 + growth / 4)),
            move(last, unit, width / 2 + growth / 4))
    center = midpoint(first, last)
    flank = move(center, (-unit[1], unit[0]), width / 2 + 0.15)
    for fraction in (.05, .50, .95):
        x = source["bounds"][0] + source["depth"] * fraction
        witnesses = [(tip, TopAbs_IN, TopAbs_OUT) for tip in tips]
        witnesses += [(flank, TopAbs_IN, TopAbs_IN), (center, TopAbs_OUT, TopAbs_OUT)]
        for (y, z), before_state, after_state in witnesses:
            point = gp_Pnt(x, y, z)
            assert BRepClass3d_SolidClassifier(before, point, 1e-7).State() == before_state
            assert BRepClass3d_SolidClassifier(after, point, 1e-7).State() == after_state

    removed = width * growth * source["depth"]
    loss, addition = difference(before, after), difference(after, before)
    assert near(source["volume"] - revised["volume"], removed)
    assert near(loss, removed) and near(addition, 0.), (loss, addition)
    return dict(source=source, revised=revised, loss=loss, addition=addition)


@dataclass(frozen=True)
class Case:
    path: Path
    original: Original
    body: object
    study: object
    index: int
    evidence: dict

    @property
    def source_length(self):
        return self.original.width + math.dist(*self.original.ends)


def study_profile(choice):
    hole = choice.hole
    center = move(hole.center, hole.axis, -hole.depth / 2)
    if choice.slot:
        points = tuple(move(center, hole.direction, sign * hole.span / 2)[1:] for sign in (-1, 1))
    else:
        points = (center[1:],)
    return hole.diameter, ordered(points)


def reverse(vector):
    return tuple(-v for v in vector)


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")


def hash_bytes(data):
    return sha256(data).hexdigest()


class SlotTests(unittest.TestCase):
    @classmethod
    def read_occ(cls, *args):
        result = subprocess.run(
            [str(cls.reader), "-IB", str(Path(__file__).resolve()), "--occ", *map(str, args)],
            cwd=cls.folder, capture_output=True, text=True, timeout=120,
        )
        if result.returncode:
            raise AssertionError(result.stdout + result.stderr)
        return json.loads(result.stdout.splitlines()[-1])

    @classmethod
    def setUpClass(cls):
        cls.reader = Path(os.environ["QCAM_READER_PYTHON"]).absolute()
        temporary = TemporaryDirectory(prefix="qcam-plate-slot-oracle-")
        cls.addClassCleanup(temporary.cleanup)
        cls.folder = Path(temporary.name)
        cls.paths = dict(zip((args.short, args.long, args.rev, args.blind),
                             (SHORT.sha, LONG.sha, REV.sha, BLIND), strict=True))
        cls.paths.update({args.libraries / name: pin[0] for name, pin in FILES.items()})
        cls.check_pins()
        cls.addClassCleanup(cls.check_pins)
        cls.library = load_cutters(args.libraries / "Copenhagen.tools")
        cls.second = load_cutters(args.libraries / "Langmuir.json")
        assert cls.library.sha256 == FILES["Copenhagen.tools"][0]
        assert cls.second.sha256 == FILES["Langmuir.json"][0]
        cls.cases = []
        for path, original in zip((args.short, args.long, args.rev), (SHORT, LONG, REV), strict=True):
            evidence = cls.read_occ(path)
            assert near(evidence["depth"], original.depth)
            assert near(evidence["volume"], original.volume)
            assert len(evidence["profiles"]) == original.openings
            assert sum(len(profile[1]) == 2 for profile in evidence["profiles"]) == original.slots
            body = import_step(path, cls.reader, Event())
            study = simulate(body, cls.library)
            assert body.key == study.source_key == "step:" + original.sha
            assert body.index.geometry_digest == study.geometry
            assert len(study.choices) == original.openings
            index = next(i for i, c in enumerate(study.choices) if c.hole.key == "slot:0")
            target = study.choices[index]
            assert target.hole.kind == "Through slot" and not target.hole.reason
            assert tuple(f + 1 for f in target.hole.faces) == original.faces
            assert same_profile(study_profile(target), (original.width, original.ends))
            match_profiles(evidence["profiles"], [study_profile(c) for c in study.choices])
            cls.cases.append(Case(path, original, body, study, index, evidence))

    @classmethod
    def check_pins(cls):
        for path, key in cls.paths.items():
            assert hash_bytes(path.read_bytes()) == key, path.name

    def assert_state_length(self, state, change, length):
        index = change.locate_opening(state.study)
        hole = state.study.choices[index].hole
        self.assertAlmostEqual(hole.diameter + hole.span, length, delta=EPS)
        self.assertEqual(state.body.key, state.study.source_key)
        self.assertEqual(state.body.index.geometry_digest, state.study.geometry)
        self.assertEqual(state.study, simulate(state.body, self.library))
        self.assertTrue(state.stock.available)
        self.assertAlmostEqual(state.stock.target, state.body.mesh["volume"], delta=EPS)

    def test_real_edits_both_lobes_and_whole_solid(self):
        face_reordered = False
        for case, covered, row in zip(self.cases, (21, 69, 1), (1, 1, None), strict=True):
            with self.subTest(part=case.path.name):
                body, study, index = case.body, case.study, case.index
                selected = study.choices[index]
                self.assertEqual(study.simulated, covered)
                self.assertEqual(selected.tool.row if selected.tool else None, row)
                stock = analyze_stock(body, study)
                self.assertTrue(stock.available, stock.reason)
                length = case.source_length + 2
                with patch.object(plate_edit, "_rebuild") as rebuild:
                    preview = plate_slots.plan(body, study, stock, index, length)
                    rebuild.assert_not_called()
                self.assertEqual(preview.target, plate_slots.target(selected))
                self.assertAlmostEqual(preview.original_length_mm, case.source_length, delta=EPS)
                self.assertEqual(preview.length_mm, length)
                loss = case.original.width * 2 * case.original.depth
                self.assertAlmostEqual(preview.removed_mm3, loss, delta=EPS)
                result = plate_slots.lengthen(body, study, index, length, self.reader, Event())
                after, updated = result.child, result.study
                self.assertNotEqual(after.key, body.key)
                self.assertNotEqual(updated.geometry, study.geometry)
                self.assertEqual(after.key, updated.source_key)
                self.assertEqual(after.key, "step:" + hash_bytes(after.raw))
                self.assertEqual(after.index.geometry_digest, updated.geometry)
                self.assertEqual(updated.library.sha256, self.library.sha256)
                self.assertEqual(updated, simulate(after, self.library))
                self.assertEqual((updated.simulated, updated.other_faces), (covered, 6))
                self.assertAlmostEqual(result.removed_mm3, loss, delta=EPS)
                self.assertEqual(result.index, result.opening_map[index])
                self.assertEqual(result.index, plate_slots.locate(updated, preview.target))

                # Reversing both axes is the same identity, with the mouth
                # moved to the other skin and the wall IDs in reverse order.
                h = selected.hole
                reversed_hole = replace(h, axis=reverse(h.axis), direction=reverse(h.direction),
                                        center=move(h.center, h.axis, -h.depth),
                                        faces=tuple(reversed(h.faces)))
                reversed_target = plate_slots.target(replace(selected, hole=reversed_hole))
                self.assertEqual(plate_slots.locate(updated, reversed_target), result.index)

                exported = self.folder / case.path.name
                with exported.open("xb") as stream:
                    stream.write(after.raw)
                self.assertEqual(exported.read_bytes(), after.raw)
                raw = self.read_occ(case.path, exported, json.dumps(case.original.ends), 2.)
                self.assertAlmostEqual(raw["loss"], loss, delta=EPS)
                self.assertAlmostEqual(raw["addition"], 0., delta=EPS)
                cold = import_step(exported, self.reader, Event())
                fresh = simulate(cold, load_cutters(args.libraries / self.library.name))
                self.assertEqual(cold.raw, after.raw)
                self.assertEqual(cold.index.geometry_digest, after.index.geometry_digest)
                self.assertEqual(fresh, updated)
                revised_stock = analyze_stock(cold, fresh)
                self.assertTrue(revised_stock.available, revised_stock.reason)
                self.assertAlmostEqual(revised_stock.initial, stock.initial, delta=EPS)
                self.assertAlmostEqual(revised_stock.target, raw["revised"]["volume"], delta=EPS)
                self.assertAlmostEqual(revised_stock.initial, revised_stock.target
                                       + revised_stock.covered + revised_stock.unresolved, delta=EPS)
                selected_child = fresh.choices[result.index]
                self.assertEqual(selected_child.tool.row if selected_child.tool else None, row)
                self.assertEqual(selected_child.ties, selected.ties)
                self.assertEqual(selected_child.candidates, selected.candidates)
                self.assertAlmostEqual(selected_child.hole.span + selected_child.hole.diameter,
                                       length, delta=EPS)
                face_reordered |= selected_child.hole.faces != selected.hole.faces

                # Derive the expected study bijection from the OCC measurements
                # of both complete opening inventories, independent of face IDs.
                old_raw, new_raw = raw["source"]["profiles"], raw["revised"]["profiles"]
                old_to_raw = match_profiles([study_profile(c) for c in study.choices], old_raw)
                raw_to_new = match_profiles(new_raw, [study_profile(c) for c in fresh.choices])
                self.assertIsInstance(result.opening_map, tuple)
                self.assertEqual(sorted(result.opening_map), list(range(len(fresh.choices))))
                for i, source_occ in enumerate(old_to_raw):
                    point = opening_position(old_raw[source_occ])
                    hits = [j for j, profile in enumerate(new_raw)
                            if math.dist(point, opening_position(profile)) <= EPS]
                    self.assertEqual(len(hits), 1)
                    self.assertEqual(result.opening_map[i], raw_to_new[hits[0]])
                self.assertEqual(body.raw, case.path.read_bytes())
                self.assertEqual(study, simulate(body, self.library))
                print(f"PASS {case.path.name}: {case.source_length:.9f} → {length:.9f} mm, "
                      f"removed {raw['loss']:.9f} mm³, {covered}/{case.original.openings} covered")
        self.assertTrue(face_reordered)

    def test_geometric_edit_under_second_library(self):
        case = self.cases[2]
        study = simulate(case.body, self.second)
        self.assertEqual(study.simulated, 13)
        self.assertEqual(study.choices[case.index].tool.row, 1)
        result = plate_slots.lengthen(case.body, study, case.index, case.source_length + 2.,
                                      self.reader, Event())
        self.assertEqual(result.study.library.sha256, self.second.sha256)
        self.assertNotEqual(result.study.library.sha256, case.study.library.sha256)
        fresh = simulate(result.child, self.second)
        choice = fresh.choices[result.index]
        self.assertEqual(result.study, fresh)
        self.assertEqual(fresh.simulated, 13)
        self.assertEqual(choice.tool.row, 1)
        self.assertAlmostEqual(choice.tool.diameter, 3.175, delta=EPS)
        self.assertAlmostEqual(choice.residual, 0., delta=EPS)

    def test_drawing_reuses_only_the_verified_history_state(self):
        for case in self.cases:
            state = plate_history.History.begin(case.body, case.study).current
            outline = plate_slots.Outline.from_history(state)
            length = case.source_length + 2
            plan = plate_slots.plan(state.body, state.study, state.stock, case.index, length)
            with patch.object(plate_slots, "_verified_body") as check_body, \
                    patch.object(plate_slots, "_verified_stock") as check_stock:
                self.assertEqual(outline.preview(state, case.index, length), plan)
                for bad in (case.source_length, length + 48, math.nan, None):
                    with self.assertRaises(ValueError):
                        outline.preview(state, case.index, bad)
                for changed in (replace(state, body=replace(state.body)),
                                replace(state, study=replace(state.study)),
                                replace(state, stock=replace(state.stock))):
                    with self.assertRaisesRegex(ValueError, "plate changed"):
                        outline.preview(changed, case.index, length)
                check_body.assert_not_called()
                check_stock.assert_not_called()
            self.assertEqual(case.path.read_bytes(), state.body.raw)

    def test_refusal_before_worker(self):
        case, other = self.cases[:2]
        body, study, index = case.body, case.study, case.index
        length = case.source_length + 2.
        stock = analyze_stock(body, study)
        another_stock = analyze_stock(other.body, other.study)
        chosen = study.choices[index]
        duplicate = replace(study, choices=study.choices + (chosen,))
        substituted = replace(study, choices=tuple(
            replace(chosen, hole=replace(chosen.hole, faces=study.choices[index + 1].hole.faces))
            if i == index else candidate for i, candidate in enumerate(study.choices)
        ))
        stale_index = replace(body.index, geometry_digest=other.study.geometry)
        evidence = self.read_occ(args.blind, "--blind")
        self.assertAlmostEqual(evidence["volume"], 17990.51593001253, delta=EPS)
        blind = import_step(args.blind, self.reader, Event())
        blind_study = simulate(blind, self.library)
        blind_index = next(i for i, c in enumerate(blind_study.choices) if c.hole.kind == "Blind slot")
        # Independent geometric cause from the original OCC cap centers and
        # neighbor inventory, before exercising the application's validation.
        width, (first, last) = case.original.width, case.original.ends
        unit = direction(first, last)
        overlap = (width, (move(first, unit, -4.), move(last, unit, 4.)))
        edge_break = (width, (move(first, unit, -24.), move(last, unit, 24.)))
        neighbors = [p for p in case.evidence["profiles"] if not same_profile(p, (width, (first, last)))]
        self.assertGreater(edge_clearance(overlap, case.evidence["bounds"]), EPS)
        self.assertLess(min(clearance(overlap, p) for p in neighbors), 0.)
        self.assertLess(edge_clearance(edge_break, case.evidence["bounds"]), 0.)
        with patch.object(plate_edit, "_rebuild") as rebuild:
            for invalid in (math.nan, math.inf, -math.inf, True, None, "10.68", 100001.,
                            case.source_length, case.source_length - 1., case.source_length + 1e-6):
                with self.subTest(length=invalid), self.assertRaises(ValueError):
                    plate_slots.plan(body, study, stock, index, invalid)
                with self.subTest(rebuild_length=invalid), self.assertRaises(ValueError):
                    plate_slots.lengthen(body, study, index, invalid, self.reader, Event())
            for invalid in (-1, True, float(index), len(study.choices)):
                with self.subTest(index=invalid), self.assertRaises(ValueError):
                    plate_slots.plan(body, study, stock, invalid, length)
            for growth, reason in ((8., "overlap|touch"), (48., "edge")):
                with self.subTest(growth=growth), self.assertRaisesRegex(ValueError, reason):
                    plate_slots.lengthen(body, study, index, case.source_length + growth,
                                         self.reader, Event())
            for b, s in ((body, other.study), (replace(body, raw=other.body.raw), study),
                         (replace(body, index=stale_index), study), (body, duplicate),
                         (body, substituted), (body, replace(study, choices=study.choices[::-1]))):
                with self.subTest(body_key=b.key, study_key=s.source_key), self.assertRaises(ValueError):
                    plate_slots.lengthen(b, s, index, length, self.reader, Event())
            with self.assertRaises(ValueError):
                plate_slots.plan(body, study, another_stock, index, length)
            with self.assertRaises(ValueError):
                plate_slots.plan(body, study, replace(stock, target=stock.target + 1), index, length)
            with self.assertRaises(ValueError):
                plate_slots.lengthen(blind, blind_study, blind_index, 28.5, self.reader, Event())
            with self.assertRaisesRegex(ValueError, "reader"):
                plate_slots.lengthen(body, study, index, length, None, Event())
            canceled = Event()
            canceled.set()
            with self.assertRaisesRegex(ValueError, "cancel"):
                plate_slots.lengthen(body, study, index, length, self.reader, canceled)
            rebuild.assert_not_called()

    def test_verification_refuses_unchanged_and_wrong_occurrence_solids(self):
        case = self.cases[0]
        body, study = case.body, case.study
        length = case.source_length + 2.
        # A real slot on the same plate has the same dimensions and required
        # volume delta. Its exact rebuilt child is an adversarial valid reply.
        wrong_index = next(i for i, c in enumerate(study.choices)
                           if same_profile(study_profile(c), (4., ((24., -10.186291501015),
                                                                   (24., -5.5)))))
        wrong = plate_slots.lengthen(body, study, wrong_index, length, self.reader, Event())
        self.assertAlmostEqual(wrong.removed_mm3, 20., delta=EPS)
        self.assertEqual(wrong.study.simulated, 21)
        self.assertTrue(analyze_stock(wrong.child, wrong.study).available)
        for label, reply in (("false result", None), ("unchanged", body),
                             ("different model", self.cases[1].body), ("wrong occurrence", wrong.child)):
            with self.subTest(reply=label), patch.object(plate_edit, "_rebuild", return_value=reply):
                with self.assertRaises(ValueError):
                    plate_slots.lengthen(body, study, case.index, length, self.reader, Event())
        self.assertEqual(body.raw, case.path.read_bytes())
        self.assertEqual(study, simulate(body, self.library))

    def test_cancel_with_real_worker_and_readback(self):
        case = self.cases[0]
        original = plate_edit._rebuild
        args = (case.body, case.study, case.index, case.source_length + 2, self.reader)

        class CancelOnPoll(Event):
            def wait(self, timeout=None):
                self.set()
                return True

        # Cancellation is delivered during the actual child's poll loop.
        cancel = CancelOnPoll()
        with patch.object(plate_edit, "_rebuild", wraps=original) as rebuild:
            with self.assertRaisesRegex(ValueError, "cancel"):
                plate_slots.lengthen(*args, cancel)
            rebuild.assert_called_once()
            self.assertTrue(cancel.is_set())

        # Cancellation at the start of ordinary independent readback.
        import_rebuilt = plate_edit.import_step
        cancel = Event()

        def stop_readback(path, reader, token):
            token.set()
            return import_rebuilt(path, reader, token)

        with patch.object(plate_edit, "import_step", side_effect=stop_readback) as readback:
            with self.assertRaisesRegex(ValueError, "cancel"):
                plate_slots.lengthen(*args, cancel)
            readback.assert_called_once()
        self.assertEqual(case.body.raw, case.path.read_bytes())

    def test_isolated_worker_checks_schema_and_topology_witness(self):
        case = self.cases[0]
        body, study, index = case.body, case.study, case.index
        with patch.object(plate_edit, "_rebuild", wraps=plate_edit._rebuild) as rebuild:
            plate_slots.lengthen(body, study, index, case.source_length + 2., self.reader, Event())
        rebuild.assert_called_once()
        args = rebuild.call_args.args
        submitted = args[1]
        witness = submitted["slot"]
        self.assertEqual(set(submitted), {"source", "slot", "length_mm"})
        self.assertEqual(set(witness), {"faces", "midpoint_mm", "axis", "direction", "width_mm",
                                        "depth_mm", "length_mm"})
        self.assertEqual(submitted["source"], body.key)
        self.assertEqual(tuple(witness["faces"]), study.choices[index].hole.faces)
        wrong_four_walls = next(c.hole.faces for c in study.choices
                                if same_profile(study_profile(c), (4., ((24., -10.186291501015),
                                                                        (24., -5.5)))))
        for label, invalid in (
                ("source digest", {**submitted, "source": self.cases[1].body.key}),
                ("unrecognized field", {**submitted, "diameter": 4.}),
                ("wrong slot picked by wall IDs", {**submitted, "slot": {**witness,
                                                                        "faces": wrong_four_walls}}),
                ("foreign midpoint", {**submitted, "slot": {**witness, "midpoint_mm": (0., 0., 0.)}}),
                ("boolean dimension", {**submitted, "length_mm": True}),
        ):
            with self.subTest(request=label), self.assertRaises(ValueError):
                plate_edit._rebuild(body, invalid, self.reader, Event())
        self.assertEqual(body.raw, case.path.read_bytes())

    def test_mixed_timeline_transaction_and_v2_scope(self):
        case = self.cases[0]
        initial = plate_history.History.begin(case.body, case.study)
        length = case.source_length
        change = plate_history.Change.slot(case.study.choices[case.index], length + 2.)
        self.assertEqual(change.kind, "slot")
        self.assertEqual(change.locate_opening(case.study), case.index)
        self.assertEqual(change.value, length + 2.)
        self.assertTrue(initial.project_compatible)

        first = initial.apply(change, self.reader, Event())
        self.assert_state_length(first.current, change, length + 2.)
        self.assertIs(first.original.body, case.body)
        self.assertIs(first.original.study, case.study)
        side = first.apply(plate_history.Change("move", "+Y", 1.), self.reader, Event())
        self.assertAlmostEqual(side.current.body.mesh["bounds"][4], case.body.mesh["bounds"][4] + 1.,
                               delta=EPS)
        bore_index = next(i for i, c in enumerate(side.current.study.choices)
                          if not c.slot and near(c.hole.diameter, 14.))
        bore = plate_history.Change.bore(side.current.study.choices[bore_index], 14.5)
        self.assertEqual(bore.locate_opening(side.current.study), bore.locate_bore(side.current.study))
        with_bore = side.apply(bore, self.reader, Event())
        self.assert_state_length(with_bore.current, change, length + 2.)
        last_index = change.locate_opening(with_bore.current.study)
        again = plate_history.Change.slot(with_bore.current.study.choices[last_index], length + 3.)
        complete = with_bore.apply(again, self.reader, Event())
        moved_bore = bore.locate_opening(complete.current.study)
        self.assertAlmostEqual(complete.current.study.choices[moved_bore].hole.diameter, 14.5, delta=EPS)
        self.assert_state_length(complete.current, change, length + 3.)

        undone = complete.seek(2)
        self.assertEqual(undone.cursor, 2)
        self.assertIs(undone.current, complete.states[2])
        self.assertIs(undone.seek(4).current, complete.current)
        self.assertIs(undone.seek(0).current, initial.current)
        revised = undone.revise(1, length + 1.5, self.reader, Event())
        self.assertEqual((revised.cursor, len(revised.states)), (2, 5))
        self.assert_state_length(revised.current, change, length + 1.5)
        self.assert_state_length(revised.seek(4).current, change, length + 3.)
        self.assertIs(revised.original, initial.current)
        self.assertIsNot(revised.current, undone.current)
        states_before = undone.states
        keys_before = tuple(state.body.key for state in states_before)
        with self.assertRaisesRegex(ValueError, r"[Ss]tep 4"):
            undone.revise(1, length + 3.5, self.reader, Event())
        self.assertIs(undone.states, states_before)
        self.assertEqual(tuple(s.body.key for s in undone.states), keys_before)
        self.assertEqual(undone.cursor, 2)
        self.assertIs(undone.seek(4).current, complete.current)

        # Include a retained slot in the schema choice even on Original.
        # A subsequent branch that trims all slot steps still uses exact v2.
        rewound = undone.seek(0)
        for history in (complete, undone, rewound):
            self.assertTrue(history.project_compatible)
            data = plate_history.pack(history)
            encoded, source = data.split(b"\n", 1)
            header = json.loads(encoded)
            self.assertEqual((header["schema"], header["rebuild"]), ("qcam.plate/3", "plate_history/2"))
            self.assertEqual(header["cursor"], history.cursor)
            self.assertEqual(len(header["steps"]), len(complete.states) - 1)
            self.assertTrue(any(change["kind"] == "slot" for change in header["steps"]))
            self.assertEqual(source, case.path.read_bytes())
        invalid = plate_history.Change.slot(case.study.choices[case.index], length + 8.)
        with self.assertRaises(ValueError):
            rewound.apply(invalid, self.reader, Event())
        self.assertIs(rewound.seek(4).current, complete.current)
        branch = rewound.apply(bore, self.reader, Event())
        self.assertTrue(branch.project_compatible)
        self.assertEqual((branch.cursor, len(branch.states)), (1, 2))
        packed = plate_history.pack(branch.seek(0))
        reopened = plate_history.restore(packed, self.library, self.reader, Event())
        self.assertEqual(reopened.cursor, 0)
        self.assertEqual(reopened.states[1].body.raw, branch.states[1].body.raw)
        self.assertEqual(plate_history.pack(reopened), packed)

        # Deliberately forge only metadata around a genuine bbox-preserving bore
        # derivative. Even a valid header checksum cannot admit a v2 slot step.
        encoded, source = packed.split(b"\n", 1)
        header = json.loads(encoded)
        self.assertEqual((header["schema"], header["rebuild"]), ("qcam.plate/2", "plate_history/1"))
        header["steps"][0].update(kind="slot", target={
            "midpoint_mm": (-22.75, *midpoint(*case.original.ends)),
            "axis": (1., 0., 0.), "direction": (0., 0., 1.),
            "width_mm": 4., "depth_mm": 2.5,
        }, value=length + 2.)
        header.pop("header_sha256")
        header["header_sha256"] = hash_bytes(canonical(header))
        with patch.object(part, "read_part") as read_part:
            with self.assertRaises(ValueError):
                plate_history.restore(canonical(header) + b"\n" + source,
                                      self.library, self.reader, Event())
            read_part.assert_not_called()
        self.assertEqual(case.body.raw, case.path.read_bytes())

    def test_equal_diagonals_reject_roundoff_at_extension_limit(self):
        case = self.cases[0]
        history = plate_history.History.begin(case.body, case.study)
        # Parallel 4 mm slots on the short plate. Their row numbers can
        # change, so select each occurrence by its own cap-center midpoint.
        centers = ((8.242640687, -13.257359313), (32.242640687, -13.257359313))
        def at(state, center):
            index, = [i for i, c in enumerate(state.study.choices)
                      if c.slot and math.dist(opening_position(study_profile(c)), center) < EPS]
            return index

        for center in centers:
            state = history.current
            choice = state.study.choices[at(state, center)]
            change = plate_history.Change.slot(choice, 5.186292)
            history = history.apply(change, self.reader, Event())
        state = history.current
        outline = plate_slots.Outline.from_history(state)
        for center in centers:
            index = at(state, center)
            hole = state.study.choices[index].hole
            self.assertAlmostEqual(hole.span + hole.diameter, 5.186292, delta=1e-9)
            # A second transfer can make the first slot shorter by a few
            # trillionths of a mm. A nominal 0.000010 mm edit must stay out.
            with self.assertRaises(ValueError):
                outline.preview(state, index, 5.186302)
            with self.assertRaises(ValueError):
                plate_slots.plan(state.body, state.study, state.stock, index, 5.186302)
            with patch.object(plate_edit, "_rebuild") as rebuild:
                with self.assertRaisesRegex(ValueError, "Increase the overall length"):
                    history.apply(plate_history.Change.slot(state.study.choices[index], 5.186302),
                                  self.reader, Event())
                rebuild.assert_not_called()
            self.assertEqual(outline.preview(state, index, 5.186303),
                             plate_slots.plan(state.body, state.study, state.stock, index, 5.186303))

    def test_short_extension_and_history_budget(self):
        # The six-decimal input can cross the 0.00001 mm geometric
        # threshold. Use the actual transferred length for this boundary.
        case = self.cases[0]
        root = plate_history.History.begin(case.body, case.study)
        selected = case.study.choices[case.index]
        current = selected.hole.span + selected.hole.diameter
        minimum = current + 1e-5
        with patch.object(plate_edit, "_rebuild") as rebuild:
            with self.assertRaises(ValueError):
                root.apply(plate_history.Change.slot(selected, minimum), self.reader, Event())
            rebuild.assert_not_called()
        value = round(current + 2e-5, 6)
        change = plate_history.Change.slot(selected, value)
        history = root.apply(change, self.reader, Event())
        self.assert_state_length(history.current, change, value)
        delta = root.current.stock.target - history.current.stock.target
        self.assertGreater(delta, 0)
        self.assertAlmostEqual(delta, (value-current) * case.original.width * case.original.depth,
                               delta=1e-6)
        # Use the two measured states. Reduce each limit separately to
        # exercise retention failure without a large generated test fixture.
        sizes = {"_MAX_INPUT": sum(len(s.body.raw) for s in history.states),
                 "_MAX_INDICES": sum(len(s.body.mesh["triangles"]) for s in history.states)}
        for key, count in sizes.items():
            with self.subTest(limit=key):
                with patch.object(plate_history, key, count):
                    self.assertEqual(plate_history.History(history.states, 1), history)
                with patch.object(plate_history, key, count-1):
                    with self.assertRaisesRegex(ValueError, "memory limit"):
                        plate_history.History(history.states, 1)
                self.assertIs(history.seek(0).current, root.current)
                self.assertEqual(root.current.body.raw, case.path.read_bytes())
        self.assertTrue(history.seek(0).project_compatible)
        self.assertEqual(plate_history.project_schema(plate_history.pack(history.seek(0))), "qcam.plate/3")

    def test_twelve_real_edits_exhaust_history(self):
        case = self.cases[0]
        history = plate_history.History.begin(case.body, case.study)
        target = plate_slots.target(case.study.choices[case.index])
        self.assertEqual(plate_history.MAX_EDITS, 12)
        for n in range(1, 13):
            current = history.current.study
            index = plate_slots.locate(current, target)
            change = plate_history.Change.slot(current.choices[index], case.source_length + n / 10)
            history = history.apply(change, self.reader, Event())
        self.assertEqual((history.cursor, len(history.states)), (12, 13))
        self.assert_state_length(history.current, change, case.source_length + 1.2)
        current = history.current.study
        next_change = plate_history.Change.slot(current.choices[plate_slots.locate(current, target)],
                                               case.source_length + 1.3)
        with patch.object(plate_edit, "_rebuild") as rebuild:
            with self.assertRaisesRegex(ValueError, "12"):
                history.apply(next_change, self.reader, Event())
            rebuild.assert_not_called()
        self.assertEqual(history.original.body.raw, case.path.read_bytes())


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions.")
    if sys.argv[1:2] == ["--occ"]:
        if len(sys.argv) == 3:
            print(json.dumps(occ(Path(sys.argv[2]))))
        elif sys.argv[3:] == ["--blind"]:
            print(json.dumps(occ(Path(sys.argv[2]), blind=True)))
        else:
            _, _, before, after, ends, growth = sys.argv
            print(json.dumps(occ(Path(before), Path(after), json.loads(ends), float(growth))))
    else:
        sys.path.insert(0, str(ROOT))
        from qcam_core import part, plate_edit, plate_history, plate_slots
        from qcam_core.cutter_library import load_cutters
        from qcam_core.plate_stock import analyze_stock
        from qcam_core.setup_project import import_step
        from qcam_core.simulation import simulate
        from tests.public_cutters import FILES

        parser = argparse.ArgumentParser(description=__doc__)
        for label in ("short", "long", "rev", "blind", "libraries"):
            parser.add_argument(label, type=lambda value: Path(value).resolve())
        args = parser.parse_args()
        unittest.main(argv=[sys.argv[0]], verbosity=2)

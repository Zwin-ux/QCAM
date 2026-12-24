"""Analytical STEP regressions. Use scripts/check.py --step for the complete run."""
from collections import Counter
import importlib.util
import itertools
import json
import math
from pathlib import Path
import tempfile
import unittest

HAS_KERNEL = importlib.util.find_spec("OCP") is not None
if HAS_KERNEL:
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCone, BRepPrimAPI_MakeCylinder
    from OCP.Interface import Interface_Static
    from OCP.STEPControl import STEPControl_Writer
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
    from desktop.geometry.sweep import create_plate
    from desktop.geometry.step_engine import MAX_FILE, Rejected, Topology, analyze, load_step, main
    from scripts.make_step_example import cut, drill, rounded, write_step

ROOT = Path(__file__).resolve().parents[1]


def block(x, y, z, a, b, c):
    return BRepPrimAPI_MakeBox(gp_Pnt(x, y, z), a, b, c).Shape()


@unittest.skipUnless(HAS_KERNEL, "optional Open CASCADE environment")
class StepTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "dim test µ.STP"

    def inspect(self, part):
        # The CAD writer's filename support varies by platform.
        output = self.path.with_name("test.step")
        write_step(part, output)
        output.replace(self.path)
        return analyze(self.path)

    def test_new_plate_round_trip(self):
        for dimensions in ([83, 51.5, 14], [83, 51.5, 14, 35, 7.5, 6]):
            with self.subTest(dimensions=dimensions):
                result = create_plate(self.path, dimensions)
                disk = analyze(self.path)
                self.assertEqual(disk["step_id"], result["step_id"])
                self.assertEqual(disk["size"], dimensions[:3])
                self.assertEqual(len(disk["features"]), int(len(dimensions) == 6))
                if disk["features"]:
                    slot = disk["features"][0]
                    self.assertEqual(slot["kind"], "Slot")
                    for key, value in zip(("length", "width", "depth"), dimensions[3:]):
                        self.assertAlmostEqual(slot[key], value)
                self.path.unlink()

    def test_new_plate_invalid_and_existing_files(self):
        for args in [None, [0, 2, 1], [True, 2, 3], [float("nan"), 10, 20],
                     [80, 50, 10, 80, 20, 4], [80, 50, 10, 20, 20, 4],
                     [80, 50, 10, 50, 12, 10], [80, 50, 10, 70, 51, 8]]:
            with self.subTest(args=args), self.assertRaises(Rejected):
                create_plate(self.path, args)
            self.assertFalse(self.path.exists())
        with self.assertRaises(Rejected):
            create_plate(self.path.with_suffix(".txt"), [80, 50, 10])
        self.path.write_bytes(b"original")
        with self.assertRaises(Rejected):
            create_plate(self.path, [80, 50, 10])
        self.assertEqual(self.path.read_bytes(), b"original")

    def test_sensor_plate_and_mesh_contract(self):
        r = analyze(ROOT / "examples/sensor-plate.step")
        self.assertEqual(r["size"], [108, 70, 16])
        self.assertEqual(Counter(f["kind"] for f in r["features"]),
                         {"Pocket": 1, "Slot": 2, "Blind hole": 3, "Through hole": 4})
        pocket, a, b = r["features"][:3]
        self.assertEqual((pocket["span"], pocket["depth"]), ([48, 38], 9))
        self.assertEqual((pocket["profile"], pocket["corner_radius"]), ("rounded_rectangle", 6))
        for slot in (a, b):
            self.assertEqual((slot["width"], slot["length"], slot["depth"]), (8, 32, 7))
            self.assertEqual((slot["profile"], slot["corner_radius"]), ("obround", 4))
        side = next(f for f in r["features"] if f.get("diameter") == 4)
        self.assertEqual(side["axis"], [0, -1, 0])
        self.assertEqual(side["depth"], 13)
        self.assertEqual(len(side["notes"]), 2)
        count = 0
        for face in r["faces"]:
            self.assertEqual(face["start"], count)
            self.assertEqual(face["count"] % 3, 0)
            count += face["count"]
        self.assertEqual(count, len(r["triangles"]))
        self.assertTrue(all(0 <= i < len(r["vertices"])//3 for i in r["edges"] + r["triangles"]))
        cached = json.loads((ROOT / "desktop/geometry/plate.qpart").read_text(encoding="utf-8"))
        self.assertEqual(cached["features"], json.loads(json.dumps(r["features"])))

    def test_openpocket_published_dimensions(self):
        r = analyze(ROOT / "examples/openpocket/openpocket-shell.step")
        for value, expected in zip(r["size"], (80, 48, 12.6)):
            self.assertAlmostEqual(value, expected, places=5)
        for diameter, depth, x, y in [(10.3, 2.1, 21, 13), (1.6, 6.5, 35.2, 20.05)]:
            found = [f for f in r["features"] if f["kind"] == "Blind hole"
                     and abs(f["diameter"] - diameter) < 1e-5]
            self.assertEqual(len(found), 4)
            centers = {(round(f["center"][0], 4), round(f["center"][1], 4)) for f in found}
            self.assertEqual(centers, set(itertools.product([-x, x], [-y, y])))
            for f in found:
                self.assertAlmostEqual(f["depth"], depth, places=5)
                self.assertEqual(f["access"][0]["status"], "no_sample_hit")

    def test_no_bore_on_external_cylinder(self):
        r = self.inspect(BRepPrimAPI_MakeCylinder(8, 20).Shape())
        self.assertEqual(r["features"], [])
        self.assertEqual(len(r["faces"]), 3)

    def test_sealed_cavity_is_not_a_candidate(self):
        base = cut(block(0, 0, 0, 40, 40, 20), block(5, 5, 10, 30, 30, 6))
        base = drill(base, (10, 10, 4), 2, 8)
        base = cut(base, block(18, 13, 3, 8, 9, 10))
        self.assertEqual(self.inspect(base)["features"], [])

    def test_underside_countersink_direction(self):
        base = drill(block(0, 0, 0, 40, 40, 20), (20, 20, -1), 2, 12)
        cone = BRepPrimAPI_MakeCone(gp_Ax2(gp_Pnt(20, 20, 0), gp_Dir(0, 0, 1)), 5, 2, 3)
        f, = self.inspect(cut(base, cone.Shape()))["features"]
        self.assertEqual(f["kind"], "Bore segment")
        self.assertEqual(f["axis"], [0, 0, -1])
        self.assertAlmostEqual(f["center"][2], 3)
        self.assertAlmostEqual(f["depth"], 8)
        self.assertEqual(f["access"], [])

    def test_equal_bore_segments_with_different_ends(self):
        # A countersunk blind bore and a double countersink have different end evidence.
        body = block(0, 0, 0, 40, 40, 20)
        for x, length in [(10, 12), (30, 22)]:
            body = drill(body, (x, 20, -1), 2, length)
            body = cut(body, BRepPrimAPI_MakeCone(
                gp_Ax2(gp_Pnt(x, 20, 0), gp_Dir(0, 0, 1)), 5, 2, 3).Shape())
        body = cut(body, BRepPrimAPI_MakeCone(
            gp_Ax2(gp_Pnt(30, 20, 20), gp_Dir(0, 0, -1)), 5, 2, 3).Shape())
        left, right = self.inspect(body)["features"]
        self.assertEqual([left["kind"], right["kind"]], ["Bore segment"] * 2)
        self.assertEqual(left["axis"], [0, 0, -1])
        self.assertEqual(right["axis"], [])
        self.assertAlmostEqual(right["center"][2], 10)

    def test_roof_above_blind_and_through_holes(self):
        body = cut(block(0, 0, 0, 60, 60, 40), block(15, -1, 15, 46, 62, 15))
        for start in (5, -1):
            with self.subTest(start=start):
                f, = self.inspect(drill(body, (35, 30, start), 5, 18))["features"]
                self.assertEqual(f["kind"], "Blind hole" if start == 5 else "Through hole")
                self.assertAlmostEqual(f["depth"], 10 if start == 5 else 15)
                self.assertEqual(f["access"][0]["status"], "obstruction")
                self.assertAlmostEqual(f["access"][0]["distance"], 15)
                self.assertAlmostEqual(f["access"][0]["hit"][2], 30)
                if start < 0:
                    self.assertEqual(f["access"][1]["status"], "at_bounds")

    def test_bridge_above_pocket(self):
        f, = analyze(ROOT / "examples/bridge.step")["features"]
        self.assertEqual((f["kind"], f["span"], f["depth"]), ("Pocket", [40, 30], 10))
        self.assertEqual(f["access"][0]["status"], "obstruction")
        self.assertAlmostEqual(f["access"][0]["distance"], 10)

    def test_concave_u_marker_is_on_the_floor(self):
        tool = cut(block(10, 10, 10, 40, 40, 12), block(22, 25, 9, 16, 26, 15))
        body = cut(block(0, 0, 0, 60, 60, 20), tool)
        f, = self.inspect(body)["features"]
        x, y, z = f["center"]
        self.assertEqual((f["kind"], z), ("Pocket", 20))
        self.assertTrue(x < 22 or x > 38 or y < 25)
        self.assertNotIn("profile", f)
        self.assertEqual(f["access"][0]["status"], "at_bounds")

    def test_rounded_and_sharp_corner_limits(self):
        part = block(0, 0, 0, 80, 40, 10)
        part = cut(part, rounded(25, 20, 2, 40, 20, 10, 3.15))
        part = cut(part, block(55, 10, 2, 20, 20, 10))
        rounded_cut, sharp_cut = self.inspect(part)["features"]
        self.assertEqual(rounded_cut["profile"], "rounded_rectangle")
        self.assertAlmostEqual(rounded_cut["corner_radius"], 3.15)
        self.assertAlmostEqual(rounded_cut["width"], 20)
        self.assertNotIn("profile", sharp_cut)

    def test_freeform_island_and_four_corner_arcs(self):
        part = analyze(ROOT / "examples/rptu/7.step")
        pocket, = part["features"]
        self.assertEqual(pocket["kind"], "Pocket")
        self.assertEqual(pocket["profile"], "rounded_rectangle")
        self.assertAlmostEqual(pocket["corner_radius"], 3)
        self.assertAlmostEqual(pocket["depth"], 10, places=5)
        island, = pocket["islands"]
        self.assertAlmostEqual(island["height"], 6, places=5)
        self.assertEqual(len(island["faces"]), 2)
        self.assertTrue(set(island["faces"]).isdisjoint(pocket["faces"]))
        self.assertAlmostEqual(pocket["gap"]["distance"], 8.57967, places=4)
        self.assertEqual(pocket["gap"]["between"], [0, 1])

    def test_round_pocket_with_pins_and_islands(self):
        part = analyze(ROOT / "examples/rptu/9.step")
        pocket, *rest = part["features"]
        self.assertEqual(pocket["kind"], "Pocket")
        self.assertEqual([f["kind"] for f in rest], ["Blind hole"] * 4)
        self.assertEqual(pocket["profile"], "circular")
        self.assertAlmostEqual(pocket["width"], 75, places=5)
        self.assertAlmostEqual(pocket["depth"], 8, places=5)
        self.assertEqual(len(pocket["islands"]), 8)
        self.assertAlmostEqual(pocket["floor_area"], 3618.88034, places=3)
        cached = json.loads((ROOT / "desktop/geometry/islands.qpart").read_text(encoding="utf-8"))
        self.assertEqual(len(cached["features"]), len(part["features"]))
        self.assertEqual(len(cached["features"][0]["islands"]), 8)
        self.assertAlmostEqual(cached["features"][0]["gap"]["distance"], 8, places=5)
        gap = pocket["gap"]
        self.assertAlmostEqual(gap["distance"], 8, places=5)
        self.assertNotIn(0, gap["between"])
        for pt in (gap["start"], gap["end"]):
            self.assertAlmostEqual(pt[2], 44, places=5)
        self.assertEqual(sum("diameter" in i for i in pocket["islands"]), 4)
        for island in pocket["islands"]:
            self.assertAlmostEqual(island["height"], 6, places=5)
            if "diameter" in island:
                self.assertAlmostEqual(island["diameter"], 4, places=5)

    def test_rectangular_island_keeps_real_floor_and_excludes_its_cap(self):
        cutter = cut(rounded(30, 30, 8, 50, 40, 15, 6), block(20, 15, 7, 20, 30, 9))
        part = self.inspect(cut(block(0, 0, 0, 60, 60, 20), cutter))
        pocket, = part["features"]
        self.assertEqual(pocket["kind"], "Pocket")
        self.assertEqual(pocket["depth"], 12)
        self.assertAlmostEqual(pocket["gap"]["distance"], 5)
        self.assertEqual(pocket["islands"][0]["height"], 8)
        self.assertEqual(len(pocket["islands"][0]["faces"]), 5)
        self.assertAlmostEqual(pocket["floor_area"], 50*40-(4-math.pi)*36-20*30, places=5)
        x, y, _ = pocket["center"]
        self.assertFalse(20 <= x <= 40 and 15 <= y <= 45)

    def test_inner_hole_and_conical_boss_are_not_straight_islands(self):
        base = block(0, 0, 0, 60, 60, 20)
        cutter = rounded(30, 30, 8, 50, 40, 15, 6)
        drilled = drill(cut(base, cutter), (30, 30, -1), 4, 12)
        self.assertEqual([f["kind"] for f in self.inspect(drilled)["features"]], ["Through hole"])
        cone = BRepPrimAPI_MakeCone(gp_Ax2(gp_Pnt(30, 30, 7), gp_Dir(0, 0, 1)), 8, 4, 9)
        self.assertEqual(self.inspect(cut(base, cut(cutter, cone.Shape())))["features"], [])

    def test_capped_gap_search_preserves_islands_but_reports_unknown(self):
        solid, _ = load_step(ROOT / "examples/rptu/9.step")
        topology = Topology(solid)
        topology.mesh(solid, 80)
        topology.gap_budget = 0
        pocket = topology.features()[0]
        self.assertEqual(len(pocket["islands"]), 8)
        self.assertIsNone(pocket["gap"])
        self.assertIn("Floor gap unavailable.", pocket["notes"])

    def test_multiple_solids_rejected(self):
        split = cut(block(0, 0, 0, 20, 10, 10), block(9, -1, -1, 2, 12, 12))
        with self.assertRaises(Rejected):
            self.inspect(split)

    def test_inch_dimensions_are_mm(self):
        STEPControl_Writer()  # Initialize the translator before changing the writer unit.
        try:
            self.assertTrue(Interface_Static.SetCVal_s("write.step.unit", "INCH"))
            r = self.inspect(block(0, 0, 0, 25.4, 50.8, 12.7))
            self.assertEqual(r["units"], "inch")
            self.assertEqual(r["size"], [25.4, 50.8, 12.7])
        finally:
            Interface_Static.SetCVal_s("write.step.unit", "MM")

    def test_broken_file_and_output_protection(self):
        self.path.write_bytes(b"ISO-10303-21;")
        output = self.path.with_name("result.qpart")
        main(self.path, output)
        self.assertIn("Incomplete", json.loads(output.read_text())["error"])
        with self.assertRaises(FileExistsError):
            main(self.path, output)
        with self.path.open("wb") as file:
            file.truncate(MAX_FILE + 1)
        with self.assertRaisesRegex(Rejected, "16 MiB"):
            analyze(self.path)

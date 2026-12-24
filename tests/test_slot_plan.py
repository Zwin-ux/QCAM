"""Independent geometry checks for generated simulation paths."""
import copy
import hashlib
import importlib.util
import json
import math
from pathlib import Path
import tempfile
import unittest

HAS_KERNEL = importlib.util.find_spec("OCP") is not None
if HAS_KERNEL:
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
    from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt, gp_Trsf
    from desktop.geometry import slot_plan, step_engine as cad, sweep
    from scripts.make_step_example import plate, write_step

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "examples/sensor-plate.step"


@unittest.skipUnless(HAS_KERNEL, "optional Open CASCADE environment")
class SlotPlanTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.blob = SAMPLE.read_bytes()
        cls.part = cad.analyze(SAMPLE)
        cls.cache = json.loads((ROOT / "desktop/geometry/plate.qpart").read_text())

    def setUp(self):
        self.request = dict(step_id=hashlib.sha256(self.blob).hexdigest(), slot=1,
                            tool=dict(number=23, diameter=6, flute=10, projection=18, overall=45),
                            settings=dict(stepdown=2.5, floor=.25, lift=5, holder_diameter=24, holder_length=26),
                            stock=list(self.part["bounds"]), fixtures=[])

    def run_plan(self):
        return sweep.plan(self.blob, SAMPLE.name, self.request)

    def test_opposite_slots_and_round_trip(self):
        self.assertEqual(self.request["step_id"], self.cache["step_id"])
        for i, x in [(1, -37), (2, 37)]:
            self.request["slot"] = i
            data = self.run_plan()
            plan, replay = data["plan"], data["motion"]
            job = json.loads(plan["job"])
            self.assertEqual(job["start"], [x, -12, 21])
            self.assertEqual([m["end"] for m in job["moves"]], [
                [x, -12, 13.75], [x, 12, 13.75], [x, 12, 11.5], [x, -12, 11.5],
                [x, -12, 9.25], [x, 12, 9.25], [x, 12, 21]])
            self.assertEqual([m["mode"] for m in job["moves"]], ["cut"]*6 + ["travel"])
            self.assertEqual(plan["verified_layers"], 3)
            self.assertEqual((plan["wall"], plan["floor"]), (1, .25))
            removed = (24*6 + math.pi*9)*6.75
            self.assertAlmostEqual(replay["moves"][-1]["total_removed"], removed)
            self.assertAlmostEqual(plan["remaining"], (24*8 + math.pi*16)*7 - removed)
            self.assertEqual(data["motion_id"], sweep.fingerprint(job, self.blob))
            preview = self.cache["slot_previews"][str(i)]
            self.assertEqual(json.loads(preview["plan"]["job"]), job)
            self.assertEqual(preview["motion"]["moves"], replay["moves"])
            self.assertEqual(preview["motion_id"], data["motion_id"])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "review.qsweep"
            (path.parent / SAMPLE.name).write_bytes(self.blob)
            path.write_text(plan["job"])
            loaded = sweep.analyze_job(path)
            self.assertEqual(loaded["motion_id"], data["motion_id"])
            self.assertEqual(loaded["motion"]["moves"], replay["moves"])

    def test_rotated_step_uses_cap_centres(self):
        angle = math.radians(31)
        transform = gp_Trsf()
        transform.SetRotation(gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), angle)
        rotated = BRepBuilderAPI_Transform(plate(), transform, True).Shape()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "rotation.step"
            write_step(rotated, path)
            blob = path.read_bytes()
            part = cad.analyze(path)
            self.request.update(stock=list(part["bounds"]), step_id=part["step_id"])
            data = sweep.plan(blob, path.name, self.request)
        actual = [m["end"][:2] for m in data["motion"]["moves"][:2]]
        for y in (-12, 12):
            expected = [-37*math.cos(angle)-y*math.sin(angle), -37*math.sin(angle)+y*math.cos(angle)]
            self.assertLess(min(math.dist(p, expected) for p in actual), 1e-6)
        self.assertAlmostEqual(data["motion"]["moves"][-1]["total_removed"], (144+9*math.pi)*6.75)

    def test_holder_collision_blocks_first_layer_and_cut_credit(self):
        self.request["fixtures"] = [dict(name="Jaw", bounds=[-46, -1, 16, -43, 1, 32])]
        result = self.run_plan()
        self.assertEqual(result["plan"]["verified_layers"], 0)
        first, interrupted = result["motion"]["moves"]
        hit = interrupted["hit"]
        self.assertEqual((hit["component"], hit["obstacle"]), ("Holder", "Jaw"))
        self.assertFalse(hit["pair_at_end"])
        self.assertAlmostEqual(hit["tip"][1], -1-math.sqrt(12**2-6**2), delta=sweep.BRACKET)
        self.assertEqual(first["total_removed"], interrupted["total_removed"])
        self.assertEqual(interrupted["removed"], 0)

    def test_stock_allowance_and_retract_side(self):
        self.request["stock"][5] = 18
        self.request["settings"]["stepdown"] = 5
        result = self.run_plan()
        info = result["plan"]
        self.assertEqual(info["layers"], 2)
        self.assertEqual(info["step"], 4.375)
        self.assertAlmostEqual(info["expected"], (144+9*math.pi)*8.75)
        self.assertAlmostEqual(info["remaining"], (192+16*math.pi)*7-(144+9*math.pi)*6.75)
        self.assertEqual(result["motion"]["moves"][-1]["end"], [-37, -12, 23])

    def test_refuses_changed_revision_unsupported_and_unbounded_geometry(self):
        self.request["step_id"] = "stale"
        with self.assertRaisesRegex(cad.Rejected, "changed"):
            self.run_plan()
        for key, value in [("slot", 0), ("slot", 3), ("slot", -1), ("slot", True),
                           ("stock", [0]*5), ("stock", [-54,-35,0,54,35,20])]:
            with self.subTest(key=key, value=value), self.assertRaises(cad.Rejected):
                slot_plan.generate(self.part, SAMPLE.name, dict(self.request, **{key: value}))
        for group, key, value in [("settings","floor",0), ("settings","floor",7),
                                  ("settings","stepdown",0.1), ("settings","lift",float("nan")),
                                  ("settings","holder_length",False), ("settings","holder_diameter",6),
                                  ("tool","diameter",7.99), ("tool","flute",3), ("tool","number",False),
                                  ("tool","overall",18), ("tool","projection",10)]:
            bad = copy.deepcopy(self.request)
            bad[group][key] = value
            with self.subTest(field=key, value=value), self.assertRaises(cad.Rejected):
                slot_plan.generate(self.part, SAMPLE.name, bad)
        bad = copy.deepcopy(self.part)
        bad["features"][1]["access"][0]["status"] = "obstruction"
        with self.assertRaises(cad.Rejected):
            slot_plan.generate(bad, SAMPLE.name, self.request)

    def test_removal_guard_rejects_corrupt_or_partial_replay(self):
        saved = self.cache["slot_previews"]["1"]
        partial = copy.deepcopy(saved["motion"])
        partial["moves"].pop()
        with self.assertRaisesRegex(cad.Rejected, "Incomplete"):
            slot_plan.check_removal(partial, saved["plan"].copy())
        partial["moves"][1]["total_removed"] += .01
        with self.assertRaisesRegex(cad.Rejected, "disagrees"):
            slot_plan.check_removal(partial, saved["plan"].copy())

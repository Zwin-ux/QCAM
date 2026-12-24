"""Geometry contracts for continuous, fixed-axis motion in the local worker."""
import importlib.util
import json
import math
import random
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

HAS_KERNEL = importlib.util.find_spec("OCP") is not None
if HAS_KERNEL:
    from desktop.geometry import sweep as s

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "examples/clamp.qsweep"


@unittest.skipUnless(HAS_KERNEL, "optional Open CASCADE environment")
class MotionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.part, _ = s.cad.load_step(SAMPLE.with_name("sensor-plate.step"))

    def setUp(self):
        self.job = s.read_job(SAMPLE)

    def run_moves(self, start, *moves):
        self.job.update(start=start, moves=[dict(mode=mode, end=end) for mode, end in moves])
        return s.simulate(self.job, self.part)

    def test_same_cutter_and_projection_different_holder_envelopes(self):
        # The return pass at Y=26 is 9 mm from the clamp at Y=35.
        # Keep the tip path, shank, stock and 18 mm projection unchanged.
        for diameter in (16, 18, 24):
            with self.subTest(diameter=diameter):
                self.job["tool"]["holder_diameter"] = diameter
                s.validate_job(self.job)
                moves = s.simulate(self.job, self.part)["moves"]
                if diameter == 16:
                    self.assertEqual(len(moves), 4)
                    self.assertIsNone(moves[-1]["hit"])
                    self.assertAlmostEqual(moves[-1]["total_removed"], 3888)
                else:
                    self.assertEqual(len(moves), 3)
                    hit = moves[-1]["hit"]
                    self.assertEqual((hit["component"], hit["obstacle"]), ("Holder", "Side clamp"))
                    self.assertFalse(hit["pair_at_end"])
                    # The solver flags a gap up to CONTACT, which moves the
                    # first reported point along the path even at tangency.
                    threshold = 1 + math.sqrt((diameter/2 + s.CONTACT)**2 - 9**2)
                    self.assertAlmostEqual(hit["tip"][0], threshold, delta=s.BRACKET)

    def test_first_contact_has_independent_answer_and_cached_replay(self):
        result = s.analyze_job(SAMPLE)
        sample = json.loads((ROOT / "desktop/geometry/clamp.qpart").read_text())
        for key in ("motion", "comparison"):
            report = result[key]
            self.assertEqual(sample[key]["moves"], json.loads(json.dumps(report["moves"])))
            self.assertEqual(len(sample[key]["states"]), len(report["states"]))
        run = result["motion"]
        self.assertEqual((len(run["moves"]), run["count"]), (3, 4))
        self.assertEqual(len(run["states"]), 2)
        last = run["moves"][-1]
        hit = last["hit"]
        self.assertEqual((hit["component"], hit["obstacle"]), ("Holder", "Side clamp"))
        self.assertFalse(hit["pair_at_end"])
        expected = 1 + math.sqrt(12**2 - 9**2)
        self.assertAlmostEqual(hit["tip"][0], expected, delta=s.BRACKET)
        self.assertLessEqual(hit["bracket_mm"], s.BRACKET)
        self.assertEqual(hit["witness"][:2], (1, 35))
        self.assertEqual(last["removed"], 0)
        self.assertAlmostEqual(last["total_removed"], 108*6*3)
        other = result["comparison"]
        self.assertEqual(len(other["moves"]), 4)
        self.assertFalse(any(m["hit"] for m in other["moves"]))
        self.assertAlmostEqual(other["moves"][-1]["total_removed"], 2*108*6*3)

    def test_oblique_and_vertical_sweeps_have_analytic_volume(self):
        for end, expected in [([5, 7, 6], (math.pi*4 + 4*5)*3),
                              ([-1, -1, 6], (math.pi*4 + 4*5)*3),
                              ([2, 3, -4], math.pi*4*13), ([2, 3, 6], math.pi*4*3)]:
            body = s.swept([2, 3, 6], end, (4, 2, 3))
            self.assertAlmostEqual(s.volume(body), expected)

    def test_rptu_pin_offset_contact_and_centered_pass(self):
        path = ROOT / "examples/rptu/pin.qsweep"
        report = s.analyze_job(path)["motion"]
        self.assertEqual(len(report["moves"]), 2)
        hit = report["moves"][-1]["hit"]
        self.assertEqual((hit["component"], hit["obstacle"]), ("Flutes", "Part"))
        self.assertFalse(hit["pair_at_end"])
        # Pin at (6, -6), summed radii 5, horizontal separation 4.8.
        self.assertAlmostEqual(hit["tip"][1], -6 + math.sqrt(25-4.8**2), delta=s.BRACKET)
        job = s.read_job(path)
        job["start"][0] = 0
        for move in job["moves"]:
            move["end"][0] = 0
        part, _ = s.cad.load_step(path.with_name(job["part"]))
        centered = s.simulate(job, part)
        self.assertEqual(len(centered["moves"]), 3)
        self.assertTrue(all(move["hit"] is None for move in centered["moves"]))
        self.assertAlmostEqual(centered["moves"][1]["removed"], 6*13*7)

    def test_submillimetre_fixture_and_earliest_of_several(self):
        self.job["fixtures"] = [dict(name="Far", bounds=[41, 35, 0, 43, 36, 39]),
                                dict(name="Shim", bounds=[1.22, 35, 30, 1.24, 36, 39])]
        # Tangent to the 12 mm radius across only 0.02 mm of a 124 mm path.
        hit = self.run_moves([-62, 23, 20.5], ("travel", [62, 23, 20.5]))["moves"][0]["hit"]
        self.assertEqual(hit["obstacle"], "Shim")
        self.assertAlmostEqual(hit["tip"][0], 1.22, delta=0.02)
        miss = self.run_moves([-62, 22.99, 20.5], ("travel", [62, 22.99, 20.5]))
        self.assertIsNone(miss["moves"][0]["hit"])

    def test_reverse_and_endpoint_tangency(self):
        hit = self.run_moves([-62, 26, 20.5], ("travel", [62, 26, 20.5]))["moves"][0]["hit"]
        self.assertAlmostEqual(hit["tip"][0], -1-math.sqrt(63), delta=s.BRACKET)
        hit = self.run_moves([-62, 23, 20.5], ("travel", [-1, 23, 20.5]))["moves"][0]["hit"]
        self.assertTrue(hit["pair_at_end"])

    def test_boxes_against_independent_point_rectangle_distance(self):
        rng = random.Random(1337)
        for _ in range(256):
            a, b = [[rng.uniform(-20, 20), rng.uniform(-20, 20), 0] for _ in range(2)]
            x, y = rng.uniform(-7, 7), rng.uniform(-7, 7)
            rect = [x, y, -2, x+rng.uniform(0.01, 6), y+rng.uniform(0.01, 6), 1]

            def gap(t):
                u, v = (p+(q-p)*t for p, q in zip(a[:2], b[:2]))
                return math.hypot(max(x-u, u-rect[3], 0), max(y-v, v-rect[4], 0)) - 3

            # Convex distance along a line. Locate a minimum, then the
            # earliest radius crossing on the descending interval.
            lo, hi = 0, 1
            for _ in range(80):
                left, right = (lo*2+hi)/3, (lo+hi*2)/3
                if gap(left) < gap(right):
                    hi = right
                else:
                    lo = left
            hit = s.first_contact(a, b, {"tool": (0, 3, 9)}, [("tool", "fixture", s.block(rect), rect)])
            self.assertEqual(hit is not None, gap(hi) <= s.CONTACT)
            if hit:
                lo = 0
                for _ in range(50):
                    mid = (lo+hi)/2
                    if gap(mid) > s.CONTACT:
                        lo = mid
                    else:
                        hi = mid
                self.assertLessEqual(abs(hi-hit["fraction"])*math.dist(a, b), s.BRACKET)

    def test_recut_and_travel_reuse_previous_channel(self):
        a, b = [-62, 0, 17], [62, 0, 17]
        run = self.run_moves(a, ("cut", b), ("travel", a), ("cut", b))
        self.assertEqual([m["removed"] for m in run["moves"]], [1944, 0, 0])
        self.assertTrue(all(m["hit"] is None for m in run["moves"]))
        self.assertEqual(len(run["states"]), 2)
        run = self.run_moves(a, ("cut", b), ("travel", [62, 1, 17]), ("travel", [-62, 1, 17]))
        self.assertEqual(run["moves"][-1]["hit"]["obstacle"], "Stock")

    def test_travel_cannot_cut_raw_stock(self):
        rec = self.run_moves([-62, 0, 17], ("travel", [62, 0, 17]))["moves"][0]
        self.assertEqual(rec["hit"]["obstacle"], "Stock")
        self.assertAlmostEqual(rec["hit"]["tip"][0], -57, delta=s.BRACKET)
        self.assertEqual(rec["total_removed"], 0)

    def test_plunge_then_retract_and_larger_shank(self):
        start, end = [0, 0, 25], [0, 0, 8]
        run = self.run_moves(start, ("cut", end), ("travel", start))
        self.assertIsNone(run["moves"][-1]["hit"])
        self.assertAlmostEqual(run["moves"][-1]["total_removed"], 12*math.pi*9)
        self.job["tool"]["shank_diameter"] = 8
        rec = self.run_moves(start, ("cut", end))["moves"][0]
        self.assertEqual((rec["hit"]["component"], rec["hit"]["obstacle"]), ("Shank", "Stock"))
        self.assertAlmostEqual(rec["hit"]["tip"][2], 10, delta=s.BRACKET)
        self.assertEqual(rec["total_removed"], 0)

    def test_protected_part_touch_and_actual_pocket_floor(self):
        hit = self.run_moves([0, 0, 25], ("cut", [0, 0, 4]))["moves"][0]["hit"]
        self.assertEqual((hit["component"], hit["obstacle"]), ("Flutes", "Part"))
        self.assertAlmostEqual(hit["tip"][2], 7, delta=s.BRACKET)
        hit = self.run_moves([-62, 0, 16], ("cut", [62, 0, 16]))["moves"][0]["hit"]
        self.assertEqual(hit["obstacle"], "Part")

    def test_start_overlap_cannot_be_erased_by_a_cut(self):
        hit = self.run_moves([0, 0, 19], ("cut", [0, 0, 10]))["moves"][0]["hit"]
        self.assertEqual((hit["fraction"], hit["obstacle"]), (0, "Stock"))
        self.assertIsNone(hit["witness"])
        self.assertTrue(s.intersects(s.block([1, 1, 1, 2, 2, 2]), s.block([0, 0, 0, 4, 4, 4]), False))

    def test_invalid_setup_or_kernel_failure_cannot_be_reported_as_clear(self):
        with patch.object(s, "boolean", side_effect=s.Rejected("Failed")):
            with self.assertRaises(s.Rejected):
                s.simulate(self.job, self.part)
        self.job["fixtures"][0]["bounds"][1] = 34
        with self.assertRaises(s.Rejected):
            s.simulate(self.job, self.part)
        self.job["stock"][3] = 51
        with self.assertRaises(s.Rejected):
            s.simulate(self.job, self.part)

    def test_job_boundary(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "move.qsweep"
            for change in (dict(part="../x.step"), dict(part="C:\\x.step"), dict(units="inch"),
                           dict(tool=dict(self.job["tool"], diameter=True)), dict(start=[math.nan, 0, 0]),
                           dict(compare_projection=1), dict(fixtures=[dict(name="Stock", bounds=self.job["stock"])]),
                           dict(stock=[0]*6), dict(moves=[]), dict(moves=self.job["moves"]*9),
                           dict(moves=[dict(mode="cut", end=[0, 1, 0])]),
                           dict(moves=[dict(mode="cut", end=self.job["start"])]),
                           dict(moves=[dict(mode="arc", end=[0, 0, 17])]), dict(extra=1)):
                with self.subTest(change=change):
                    path.write_text(json.dumps(dict(self.job, **change)))
                    with self.assertRaises(s.Rejected):
                        s.read_job(path)
            for text in ('{"units":1,"units":2}', "{"+" "*65536, "["):
                path.write_text(text)
                with self.assertRaises(s.Rejected):
                    s.read_job(path)

"""Offline proposal ordering and independent geometric verification."""
from copy import deepcopy
import importlib.util
import json
from pathlib import Path
import unittest
from unittest.mock import patch

HAS_KERNEL = importlib.util.find_spec("OCP") is not None
if HAS_KERNEL:
    from desktop.geometry import proposal, sweep
    from scripts import train_proposal

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(HAS_KERNEL, "optional Open CASCADE environment")
class ProposalTests(unittest.TestCase):
    def setUp(self):
        self.job = sweep.read_job(ROOT / "examples/clamp.qsweep")
        self.blob = (ROOT / "examples/sensor-plate.step").read_bytes()
        self.request = dict(motion_id=sweep.fingerprint(self.job, self.blob), tools=[
            dict(number=23, diameter=6, flute=10, projection=18, overall=45),
            dict(number=27, diameter=6, flute=10, projection=24, overall=45),
            dict(number=32, diameter=6, flute=2, projection=28, overall=45),
        ])

    def run_batch(self):
        return sweep.compare(self.job, self.blob, self.request)

    def test_replay_matches_offline_demo(self):
        original = deepcopy(self.job)
        result = self.run_batch()
        self.assertEqual(self.job, original)
        self.assertEqual(result["order"], [1, 2, 0])
        clear, short, clamp = result["reports"]
        self.assertEqual(clear["moves"][-1]["total_removed"], 3888)
        self.assertEqual(short["moves"][-1]["hit"]["component"], "Shank")
        self.assertEqual(short["moves"][-1]["total_removed"], 0)
        self.assertEqual(clamp["moves"][-1]["hit"]["component"], "Holder")
        for report in result["reports"]:
            self.assertEqual(report["tool"]["holder_diameter"], 24)
            self.assertEqual(report["tool"]["holder_length"], 26)
        sample = json.loads((ROOT / "desktop/geometry/clamp.qpart").read_text())
        demo = sample["demo"]
        self.assertEqual(json.loads(demo["job"]), self.job)
        self.assertEqual(demo["step"].encode("ascii"), self.blob)
        self.assertEqual(sample["motion_id"], self.request["motion_id"])
        self.assertEqual(demo["library"], json.loads((ROOT / "examples/motion-library.json").read_text()))
        self.assertEqual(demo["choices"]["order"], result["order"])
        for cached, live in zip(demo["choices"]["reports"], result["reports"]):
            self.assertEqual(cached["moves"], json.loads(json.dumps(live["moves"])))

    def test_bad_model_order_cannot_override_collision(self):
        with patch.object(proposal, "score", return_value=1):
            report = self.run_batch()
        self.assertEqual(report["order"], [0, 1, 2])
        first, next_tool, last = report["reports"]
        self.assertEqual(first["moves"][-1]["hit"]["obstacle"], "Side clamp")
        self.assertIsNone(next_tool["moves"][-1]["hit"])
        self.assertEqual(last["moves"][-1]["hit"]["obstacle"], "Stock")

    def test_input_identity_and_limits(self):
        with self.assertRaisesRegex(sweep.Rejected, "changed"):
            sweep.compare(self.job, self.blob+b" ", self.request)
        with self.assertRaisesRegex(sweep.Rejected, "changed"):
            sweep.compare(dict(self.job, fixtures=[]), self.blob, self.request)
        for tools in ([], self.request["tools"]*5):
            with self.assertRaises(sweep.Rejected):
                sweep.compare(self.job, self.blob, dict(self.request, tools=tools))
        for change in (dict(number=23), dict(number=True), dict(number=0), dict(number=1.5),
                       dict(diameter=6.001), dict(flute=24), dict(projection=45),
                       dict(projection=float("inf")), dict(overall=None), dict(holder_diameter=1)):
            with self.subTest(change=change):
                request = deepcopy(self.request)
                request["tools"][1].update(change)
                with self.assertRaises(sweep.Rejected):
                    sweep.compare(self.job, self.blob, request)

    def test_mid_batch_failure_yields_no_shortlist(self):
        with patch.object(sweep, "simulate", side_effect=[{"states": []}, sweep.Rejected("failure")]):
            with self.assertRaisesRegex(sweep.Rejected, "failure"):
                self.run_batch()

    def test_synthetic_training_and_holdout_are_separate(self):
        samples = list(train_proposal.jobs(944, 1, False))
        weights = train_proposal.fit(samples)
        self.assertEqual(len(weights), len(proposal.WEIGHTS))
        mixed = [[((1, 0, 0, -1), 0, 27), ((1, 0, 0, 1), 1, 22)]]
        result = train_proposal.evaluate(mixed, proposal.WEIGHTS)
        self.assertEqual(result, dict(mixed_jobs=1, first_row_completed=0, longest_completed=0,
                                      minimum_gap_completed=1, proposal_completed=1))

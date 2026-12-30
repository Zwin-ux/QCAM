"""Seat report binding, validation and bounded worker dispatch without OCCT."""

from copy import deepcopy
from hashlib import sha256
import json
from types import ModuleType
import unittest
from unittest.mock import Mock, patch

import design_plan
import design_seat


def example():
    return design_plan.validate(
        dict(
            format="qcam.design/1",
            units="mm",
            features=[
                dict(
                    op="pad",
                    shape="rectangle",
                    x=0,
                    y=0,
                    width=100,
                    height=80,
                    radius=0,
                    angle=0,
                    z=0,
                    depth=17,
                ),
                dict(op="through", shape="circle", x=0, y=0, diameter=14),
                dict(op="pocket", shape="circle", x=0, y=0, diameter=24, z=16, depth=3),
                dict(op="through", shape="circle", x=-25, y=9, diameter=14),
                dict(op="pocket", shape="circle", x=-25, y=9, diameter=24, z=17, depth=3),
            ],
        )
    )


def receipt(plan):
    return dict(
        plan=sha256(design_plan.dumps(plan)).hexdigest(),
        step="1" * 64,
        mesh="2" * 64,
        stages=[],
        geometry=dict(bounds_mm=[-50, -40, 0, 50, 40, 17], volume_mm3=100_000),
    )


def overhead(plan):
    info = receipt(plan)
    return dict(
        format="qcam.design.seat/1",
        identity=dict(plan_sha256=info["plan"], step_sha256=info["step"]),
        pocket_index=2,
        status="overhead",
        reason="material_above_cavity",
        guard_mm=2e-6,
        nominal=dict(
            center_xy_mm=[0, 0], inner_radius_mm=7, outer_radius_mm=12, floor_z_mm=13, mouth_z_mm=16
        ),
        overhead=dict(volume_mm3=7.7, bounds_mm=[10, -2, 16, 11.999998, 2, 17]),
        witness=dict(cavity_xyz_mm=[11, 0, 14.5], material_xyz_mm=[11, 0, 16.5]),
    )


def open_probe(entry, *args):
    return dict(
        entry,
        status="open",
        reason="checked_band_clear",
        overhead=dict(volume_mm3=0, bounds_mm=None),
    )


class DesignSeatReportTests(unittest.TestCase):
    def setUp(self):
        self.plan = example()
        self.receipt = receipt(self.plan)
        self.model = object(), self.receipt

    def check(self, report, *, index=2):
        return design_seat.validate_report(report, self.plan, self.receipt, index)

    def test_accepts_versioned_json_and_returns_detached_copy(self):
        report = json.loads(json.dumps(overhead(self.plan), allow_nan=False))
        checked = self.check(report)
        self.assertEqual(checked, report)
        checked["overhead"]["bounds_mm"][0] = 11
        self.assertEqual(report["overhead"]["bounds_mm"][0], 10)

    def test_rejects_wrong_snapshot_even_when_measured_geometry_matches(self):
        report = overhead(self.plan)
        for wrong in (None, "b" * 64, "F" * 64):
            with self.subTest(step=wrong), self.assertRaises(ValueError):
                design_seat.validate_report(report, self.plan, dict(self.receipt, step=wrong), 2)
        changed = deepcopy(self.plan)
        changed["features"][4]["depth"] += 1
        with self.assertRaises(ValueError):
            design_seat.validate_report(report, changed, receipt(changed), 2)
        with self.assertRaises(ValueError):
            self.check(report, index=4)

    def test_rejects_out_of_contract_fields_numbers_and_mismatched_points(self):
        edits = (
            (("format",), "qcam.design.seat/2"),
            (("identity", "plan_sha256"), "bad"),
            (("pocket_index",), 2.0),
            (("pocket_index",), False),
            (("status",), []),
            (("reason",), "likewise"),
            (("guard_mm",), 0),
            (("guard_mm",), 0.0011),
            (("guard_mm",), float("nan")),
            (("nominal", "floor_z_mm"), 14),
            (("nominal", "center_xy_mm", 0), False),
            (("overhead", "bounds_mm", 2), 15),
            (("overhead", "bounds_mm", 5), 17.001),
            (("overhead", "bounds_mm", 4), float("inf")),
            (("overhead", "volume_mm3"), 1e10),
            (("overhead", "volume_mm3"), True),
            (("overhead", "volume_mm3"), 0),
            (("overhead", "volume_mm3"), 8.1),
            (("witness", "cavity_xyz_mm", 0), 11.5),
            (("witness", "cavity_xyz_mm", 2), 13.5),
            (("witness", "material_xyz_mm", 2), 15.9),
        )
        for path, value in edits:
            with self.subTest(path=path, value=value), self.assertRaises(ValueError):
                report = overhead(self.plan)
                entry = report
                for key in path[:-1]:
                    entry = entry[key]
                entry[path[-1]] = value
                self.check(report)
        for optional in ("nominal", "witness", "guard_mm"):
            report = overhead(self.plan)
            report.pop(optional)
            with self.assertRaises(ValueError):
                self.check(report)
        with self.assertRaises(ValueError):
            self.check(dict(overhead(self.plan), filename="model.step"))

    def test_checks_open_and_unknown_combinations_and_supported_selector(self):
        reports = (
            ("open", "checked_band_clear", 2e-6, dict(volume_mm3=0, bounds_mm=None)),
            ("unknown", "unresolved_geometry", None, None),
            ("unknown", "kernel_tolerance_limit", None, None),
            ("unknown", "seat_unconfirmed", 2e-6, None),
        )
        for status, reason, guard, region in reports:
            with self.subTest(reason=reason):
                report = dict(
                    overhead(self.plan),
                    status=status,
                    reason=reason,
                    guard_mm=guard,
                    overhead=region,
                    witness=None,
                )
                self.assertEqual(self.check(report), report)
                if status == "unknown":
                    with self.assertRaises(ValueError):
                        self.check(dict(report, overhead=dict(volume_mm3=0, bounds_mm=None)))
        valid_open = open_probe(dict(overhead(self.plan), witness=None))
        with self.assertRaises(ValueError):
            self.check(dict(valid_open, guard_mm=None))
        with self.assertRaises(ValueError):
            self.check(dict(valid_open, overhead=dict(volume_mm3=False, bounds_mm=None)))
        with self.assertRaises(ValueError):
            self.check(dict(valid_open, status="unknown", reason="unsupported_seat"))
        with self.assertRaises(ValueError):
            self.check(dict(valid_open, status="unknown", reason="insufficient_resolution", overhead=None))
        with self.assertRaises(ValueError):
            design_seat.validate_report(
                valid_open,
                self.plan,
                dict(self.receipt, geometry=dict(bounds_mm=[-50, -40, 15, 50, 40, 17], volume_mm3=6_000)),
                2,
            )

    def test_worker_checks_batch_once_in_requested_order_and_skips_unsupported(self):
        classifier = Mock()
        with patch.object(design_seat, "_setup_probes", return_value=(2e-6, classifier, None)) as setup:
            with patch.object(design_seat, "_probe", side_effect=open_probe) as probe:
                rows = design_seat.assess_verified(self.plan, self.model, [4, 2, 0, 1])
        self.assertEqual([entry["pocket_index"] for entry in rows], [4, 2, 0, 1])
        self.assertEqual([entry["status"] for entry in rows], ["open", "open", "unknown", "unknown"])
        setup.assert_called_once()
        self.assertIs(setup.call_args.args[0], self.model[0])
        self.assertEqual(probe.call_count, 2)
        self.assertTrue(all(call.args[-1] is classifier for call in probe.call_args_list))
        for row in rows:
            self.assertEqual(self.check(row, index=row["pocket_index"]), row)
        rows[0]["identity"]["step_sha256"] = "wrong"
        self.assertEqual(rows[1]["identity"]["step_sha256"], self.receipt["step"])

    def test_worker_refuses_invalid_batches_and_receipts_before_any_probes(self):
        with patch.object(design_seat, "_setup_probes") as setup:
            invalid = ([], [0, 1, 2, 3, 4], [2, 2], [True], [2.0], [-1], [5], "2", iter([2]))
            for values in invalid:
                with self.subTest(values=values), self.assertRaises(ValueError):
                    design_seat.assess_verified(self.plan, self.model, values)
            for model in (
                list(self.model),
                (self.model[0], dict(self.receipt, plan="a" * 64)),
                (self.model[0], dict(self.receipt, step="../old.step")),
                (self.model[0], dict(self.receipt, geometry=dict(bounds_mm=[0] * 6, volume_mm3=1))),
            ):
                with self.subTest(receipt=model[1]), self.assertRaises(ValueError):
                    design_seat.assess_verified(self.plan, model, [2])
        setup.assert_not_called()

    def test_worker_returns_no_claim_if_probes_unavailable_or_out_of_envelope(self):
        with patch.object(design_seat, "_setup_probes", return_value=(None, None, "kernel_tolerance_limit")):
            row, other = design_seat.assess_verified(self.plan, self.model, [2, 0])
        self.assertEqual(row["reason"], "kernel_tolerance_limit")
        self.assertEqual(self.check(row), row)
        self.assertEqual(other["reason"], "unsupported_seat")

        bad = overhead(self.plan)
        bad["overhead"]["bounds_mm"][5] = 100
        with patch.object(design_seat, "_setup_probes", return_value=(2e-6, Mock(), None)):
            with patch.object(design_seat, "_probe", return_value=bad):
                (row,) = design_seat.assess_verified(self.plan, self.model, [2])
        self.assertEqual(row["reason"], "unresolved_geometry")
        self.assertEqual(self.check(row), row)

    def test_probe_accepts_same_xy_cavity_and_roof_and_stops_on_a_filled_cavity(self):
        binding = design_seat._bind(self.plan, self.receipt)
        seat = design_seat._seat(self.plan, 2)
        entry = dict(design_seat._entry(binding, 2, seat), guard_mm=2e-6)
        region = overhead(self.plan)["overhead"]
        empty = dict(bounds_mm=None, volume_mm3=0)

        def classify(x, y, z):
            return x > 12 or (7 < x < 12 and (z < 13 or 16 < z < 17))

        with patch.object(design_seat, "_clip", side_effect=[empty, empty, empty, empty, region]) as clip:
            checked = design_seat._assess(dict(entry), seat, self.model[0], binding.bounds, classify)
        self.assertEqual(checked["status"], "overhead")
        self.assertEqual(clip.call_count, 5)
        self.assertEqual(self.check(checked), checked)

        with patch.object(design_seat, "_clip", return_value=region) as clip:
            declined = design_seat._assess(dict(entry), seat, self.model[0], binding.bounds, classify)
        clip.assert_called_once()
        self.assertEqual(declined["reason"], "seat_unconfirmed")
        self.assertEqual(self.check(declined), declined)

    def test_standalone_builds_once_then_delegates_to_same_receipt_path(self):
        mock_delta = ModuleType("design_delta")
        claim = overhead(self.plan)
        details = dict(self.receipt["geometry"], solids=1, stages=[])
        mock_delta._build = Mock(return_value=(self.model[0], details, claim["identity"]))
        with patch.dict("sys.modules", {"design_delta": mock_delta}):
            with patch.object(design_seat, "assess_verified", return_value=(claim,)) as worker:
                self.assertEqual(design_seat.assess(self.plan, 2), claim)
                with self.assertRaises(ValueError):
                    design_seat.assess(self.plan, False)
        mock_delta._build.assert_called_once_with(self.plan, design_plan.dumps(self.plan))
        design, (model, metadata), indexes = worker.call_args.args
        self.assertEqual(design, self.plan)
        self.assertIs(model, self.model[0])
        self.assertEqual(metadata, {key: self.receipt[key] for key in ("plan", "step", "geometry")})
        self.assertEqual(indexes, (2,))


if __name__ == "__main__":
    unittest.main()

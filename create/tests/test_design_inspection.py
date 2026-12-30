"""Keep the comparison, its seat readings and sections bound across real replays."""

from copy import deepcopy
from hashlib import sha256
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import design_plan
import design_seat
import design_section
import project
from studio import design_inspection, design_pair as compare
from test_design_seat_report import example, receipt


def readings(plan):
    results = []
    for i in design_seat.candidates(plan)[:4]:
        seat = design_seat._seat(plan, i)
        outcome = design_seat._entry(design_seat._bind(plan, receipt(plan)), i, seat)
        outcome["reason"] = "unresolved_geometry"
        results.append(outcome)
    return results


class InspectionTests(unittest.TestCase):
    def test_duplicate_seat_center_never_implies_a_feature_match(self):
        original = example()
        updated = deepcopy(original)
        wider = dict(original["features"][2], diameter=32)
        updated["features"].append(wider)
        plans = dict(before=original, after=updated)
        rows = design_inspection.rows(plans, {key: readings(plan) for key, plan in plans.items()})
        self.assertEqual(len(rows), 4)
        shared = [r for r in rows if r.before and r.after]
        self.assertEqual(len(shared), 1)
        self.assertEqual(shared[0].center, [-25, 9])
        self.assertEqual(sum(1 for row in rows if row.center == [0, 0]), 3)

    def test_caps_per_side_and_rejects_missing_reordered_and_extra_data(self):
        design = example()
        design["features"].extend(dict(design["features"][2], diameter=d) for d in (25, 26, 27))
        design = design_plan.validate(design)
        self.assertEqual(len(design_seat.candidates(design)), 5)
        plans = {"before": design, "after": example()}
        reports = {k: readings(v) for k, v in plans.items()}
        self.assertEqual([r["pocket_index"] for r in reports["before"]], [2, 4, 5, 6])
        receipts = {k: receipt(plan) for k, plan in plans.items()}
        cuts = [
            [{k: None for k in plans if getattr(row, k)} for _ in design_inspection.planes(row)]
            for row in design_inspection.rows(plans, reports)
        ]
        good = dict(readings=reports, sections=cuts)
        self.assertEqual(design_inspection.verify(good, plans, receipts), good)
        for bad in (
            dict(readings=dict(reports, after=reports["before"])),
            dict(readings=dict(reports, after=reports["after"][::-1])),
            dict(readings=dict(reports, before=[])),
            dict(sections=cuts[:-1]),
            dict(sections=cuts[::-1]),
            dict(sections=[None] * len(cuts)),
            dict(path="forged"),
            dict(readings={}),
            dict(sections=True),
        ):
            with self.subTest(keys=list(bad)), self.assertRaises(ValueError):
                design_inspection.verify(dict(good, **bad), plans, receipts)

    def test_no_circular_seats_require_no_additional_shape_work(self):
        design = example()
        design["features"] = design["features"][:1]
        pair = dict(before=design, after=design)
        with patch.object(design_seat, "assess_verified", side_effect=AssertionError):
            self.assertEqual(
                design_inspection.build(pair, {}), dict(readings=dict(before=[], after=[]), sections=[])
            )


@unittest.skipUnless(project.has_step(), "A pinned OCCT reader is required")
class ReopenedPairTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from test_design_delta import carrier

        root = TemporaryDirectory()
        cls.addClassCleanup(root.cleanup)
        cls.folder = Path(root.name)
        first = compare.Snapshot("Revision.qdesign", design_plan.dumps(carrier(40, 13, 22)))
        second = compare.Snapshot("Revision.qdesign", design_plan.dumps(carrier(40, 13, 23)))
        cls.pair = compare.Pair(first, second)
        built = compare.build(cls.pair.payload(), cls.folder)
        cls.raw = compare._encode(built)
        cls.report = compare.verify(cls.raw, cls.pair, cls.folder)

    def test_reused_reopened_solids_measure_different_states(self):
        data = self.report["inspection"]
        self.assertEqual(len(data["sections"]), 1)
        a, b = (data["readings"][k][0] for k in compare.SIDES)
        self.assertEqual((a["status"], b["status"]), ("overhead", "open"))
        self.assertEqual((a["pocket_index"], b["pocket_index"]), (3, 3))
        self.assertAlmostEqual(
            a["overhead"]["volume_mm3"],
            math.pi * ((25 - a["guard_mm"]) ** 2 - (20 + a["guard_mm"]) ** 2),
            places=6,
        )
        self.assertEqual(b["overhead"]["volume_mm3"], 0)
        self.assertEqual(
            self.report["before"]["geometry"]["bounds_mm"], self.report["after"]["geometry"]["bounds_mm"]
        )
        self.assertAlmostEqual(self.report["material"]["net_volume_mm3"], 0, places=6)
        for label, row in zip(compare.SIDES, (a, b)):
            source = (self.folder / label / "model.step").read_bytes()
            self.assertEqual(sha256(source).hexdigest(), row["identity"]["step_sha256"])
            section = data["sections"][0][0][label]
            self.assertEqual(section["step"], self.report[label]["step"])
            self.assertTrue(math.isclose(section["area_mm2"], 1036))
            self.assertEqual(section["unit_xy"], [1.0, 0.0])
        cut = data["sections"][0][0]
        before, after = design_section.differences(cut["before"], cut["after"])
        self.assertAlmostEqual(before, 10)
        self.assertAlmostEqual(after, 10)
        self.assertLess(len(self.raw), compare.REPLY_LIMIT)

    def test_alternate_planes_preserve_provenance_and_unresolved_states(self):
        data = self.report["inspection"]
        a, b = data["sections"][0]
        for side in compare.SIDES:
            self.assertEqual(a[side]["unit_xy"], [1.0, 0.0])
            self.assertEqual(b[side]["unit_xy"], [0.0, 1.0])
            self.assertAlmostEqual(b[side]["area_mm2"], 748)
            self.assertEqual(b[side]["step"], self.report[side]["step"])
        for altered in ([b, a], [a, a], [a], [a, b, b], [a, dict(b, after=b["before"])]):
            bad = dict(self.report, inspection=dict(data, sections=[altered]))
            with self.assertRaises(ValueError):
                compare.verify(compare._encode(bad), self.pair, self.folder)
        copy = deepcopy(self.report)
        with patch.object(compare, "REPLY_LIMIT", len(self.raw) - 1):
            compare._fit_sections(copy)
            self.assertLessEqual(len(compare._encode(copy)), compare.REPLY_LIMIT)
            self.assertEqual(copy["inspection"]["sections"][0], [a, dict(before=None, after=None)])
            self.assertEqual(
                compare.verify(compare._encode(copy), self.pair, self.folder)["material"], copy["material"]
            )

    def test_orthogonal_overhangs_at_one_center_need_two_planes(self):
        from test_design_changes import blank, circle, plan
        from studio import seat_station

        def localized_cover(axis):
            return plan(
                blank(width=100, height=60, radius=0, depth=8),
                circle(op="pad", diameter=40, z=8, depth=8),
                circle(diameter=14),
                circle(op="pocket", diameter=24, z=16, depth=3),
                blank(
                    x=14 if axis == "x" else 0,
                    y=14 if axis == "y" else 0,
                    width=8 if axis == "x" else 4,
                    height=4 if axis == "x" else 8,
                    radius=0,
                    z=16,
                    depth=1,
                ),
            )

        requests = [
            compare.Snapshot(axis + ".qdesign", design_plan.dumps(localized_cover(axis))) for axis in "xy"
        ]
        pair = compare.Pair(*requests)
        with TemporaryDirectory() as folder:
            path = Path(folder)
            value = compare.verify(compare._encode(compare.build(pair.payload(), path)), pair, path)
        report = value["inspection"]
        (row,) = design_inspection.rows(
            {side: getattr(pair, side).design() for side in compare.SIDES}, report["readings"]
        )
        self.assertEqual(row.before["status"], "overhead")
        self.assertEqual(row.after["status"], "overhead")
        self.assertEqual(design_inspection.planes(row), (("Y axis", [0.0, 1.0]), ("X axis", [1.0, 0.0])))
        for i, (_, direction) in enumerate(design_inspection.planes(row)):
            read = row._replace(direction=direction)
            cuts = report["sections"][0][i]
            blocked, clear = ("after", "before") if i == 0 else ("before", "after")
            self.assertIsNotNone(design_section.witness(getattr(row, blocked), row.center, direction))
            self.assertIsNone(design_section.witness(getattr(row, clear), row.center, direction))
            # X spans 100 mm across the rectangular base. Y spans 60.
            span = 60 if i == 0 else 100
            area = (span - 14) * 8 + (40 - 14) * 8 - (24 - 14) * 3
            self.assertAlmostEqual(cuts[blocked]["area_mm2"], area + 8)
            self.assertAlmostEqual(cuts[clear]["area_mm2"], area)
            station = seat_station.measurements(read, cuts, 11)
            self.assertEqual(station[blocked].spans, ((0, 13), (16, 17)))
            self.assertEqual(station[clear].spans, ((0, 13),))
            self.assertEqual(seat_station.delta(station), (0, 1) if i == 0 else (1, 0))

    def test_evidence_is_recomputed_and_never_supplied_by_saved_files(self):
        record = compare.dumps(self.pair, self.report)
        self.assertNotIn("inspection", json.loads(record))
        other = compare.loads(record)
        self.assertEqual(compare.dumps(other, self.report), record)
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            checked = compare.verify(compare._encode(compare.build(other.payload(), folder)), other, folder)
        self.assertEqual(checked["inspection"], self.report["inspection"])
        self.assertEqual(compare.dumps(other, checked), record)
        self.assertEqual(json.loads(record)["format"], "qcam.design.comparison/1")

    def test_worker_withholds_one_conflicting_cut_without_losing_other_measurements(self):
        data = self.report["inspection"]
        plans = {side: getattr(self.pair, side).design() for side in compare.SIDES}
        models = {side: (None, self.report[side]) for side in compare.SIDES}
        readings = [data["readings"][side] for side in compare.SIDES]
        before, after = (data["sections"][0][0][side] for side in compare.SIDES)
        conflict = dict(before, bands=after["bands"])
        self.assertFalse(design_section.agrees(conflict, readings[0][0]))
        with (
            patch.object(design_seat, "assess_verified", side_effect=readings),
            patch.object(design_section, "cut", side_effect=[conflict, after, None, None]),
        ):
            result = design_inspection.build(plans, models)
        self.assertIsNone(result["sections"][0][0]["before"])
        self.assertEqual(result["sections"][0][0]["after"], after)
        self.assertEqual(result["readings"], data["readings"])
        report = dict(self.report, inspection=result)
        restored = compare.verify(compare._encode(report), self.pair, self.folder)
        self.assertEqual(restored["material"], self.report["material"])
        self.assertEqual(restored["inspection"], result)

    def test_refuses_crossed_receipts_cuts_and_out_of_range_intervals(self):
        baseline = self.report["inspection"]

        def rejected(data):
            bad = dict(self.report, inspection=data)
            with self.assertRaises(ValueError):
                compare.verify(compare._encode(bad), self.pair, self.folder)

        rejected(dict(baseline, readings=dict(baseline["readings"], before=baseline["readings"]["after"])))
        for key, value in (
            ("step", self.report["after"]["step"]),
            ("unit_xy", [0, 1]),
            ("area_mm2", 1300),
            ("bands", [[0, 10, [30, 40, 35, 50]]]),
            ("center_xy_mm", [9, 0]),
        ):
            altered = deepcopy(baseline)
            altered["sections"][0][0]["before"][key] = value
            rejected(altered)
        # Swapping just the bands leaves the same area, extent and provenance
        # strings. It moves material from the roof to the floor or vice versa.
        for first, second in (("before", "after"), ("after", "before")):
            altered = deepcopy(baseline)
            cuts = altered["sections"][0][0]
            cuts[first]["bands"] = cuts[second]["bands"]
            rejected(altered)
        altered = deepcopy(baseline)
        altered["readings"]["before"][0]["witness"]["material_xyz_mm"][0] += 1
        rejected(altered)
        with self.assertRaises(ValueError):
            compare.verify(
                self.raw.replace(b'"inspection":', b'"inspection":{},"inspection":'), self.pair, self.folder
            )

"""Signed vertical measurement presentation, including unpaired and unavailable sections."""

import unittest
from types import SimpleNamespace

from studio import seat_probe, seat_station as ui


class StationTests(unittest.TestCase):
    def setUp(self):
        self.part = {"guard_mm": 2e-6}
        self.pair = SimpleNamespace(center=[4, -3], direction=[0, 1], before=self.part, after=self.part)
        self.cuts = {
            "before": {"bands": [[0, 17, [20, 50]], [17, 22, [25, 50]], [22, 23, [20, 50]]]},
            "after": {"bands": [[0, 18, [20, 50]], [18, 23, [25, 50]]]},
        }

    def test_six_decimals_are_roundtrippable_and_invalid_pastes_never_clip(self):
        for station in (0, 0.000001, -0.000001, -22.5, 500.128, 1414.213562, -1500, 1500):
            self.assertEqual(ui.parse(ui.coordinate(station)), station)
        self.assertEqual(ui.parse(" +22.5 "), 22.5)
        self.assertEqual(ui.parse("-.03"), -0.03)
        self.assertEqual(ui.coordinate(-0.0000001), "0")
        for bad in (
            "nan",
            "inf",
            "19,2",
            "1e2",
            "24 mm",
            "+22.5000001",
            "1500.000001",
            "-1500.000001",
            "١١",
            "1_000",
            "",
            ".",
            "+",
            None,
            True,
            " " * 256 + "42",
        ):
            self.assertIsNone(ui.parse(bad))
            self.assertIsNone(ui.step(bad, 1))

    def test_keys_count_tenths_without_drift(self):
        text = "-0.000002"
        for _ in range(500):
            text = ui.step(text, 1)
        self.assertEqual(text, "49.999998")
        for _ in range(500):
            text = ui.step(text, -1)
        self.assertEqual(text, "-0.000002")
        self.assertIsNone(ui.step("1499.99", 1))
        self.assertIsNone(ui.step("-1500", -1))

    def test_equal_totals_keep_changed_intervals_and_model_xy(self):
        read = ui.measurements(self.pair, self.cuts, 22.5)
        self.assertEqual(ui.delta(read), (1, 1))
        self.assertEqual(ui.inline(read["before"]), "Z 0 to 17,  22 to 23 mm")
        self.assertEqual(ui.inline(read["after"]), "Z 0 to 18 mm")
        summary = ui.notes(self.pair, 22.5, read)
        self.assertIn("XY (4, 19.5) mm", summary)
        self.assertEqual(summary.count("Total 18 mm"), 2)
        for fragment in ("Z 0 to 17 mm", "Z 22 to 23 mm", "Removed 1 mm", "Added 1 mm"):
            self.assertIn(fragment, summary)

    def test_guarded_absent_and_empty_do_not_share_outcomes(self):
        for u in (20, 20.000002, 25, 50):
            read = ui.measurements(self.pair, self.cuts, u)
            self.assertIsNone(ui.delta(read))
            self.assertIn("section edge", ui.notes(self.pair, u, read))
        empty = ui.measurements(self.pair, self.cuts, -50)
        self.assertEqual(ui.delta(empty), (0, 0))
        self.assertIn("No section material", ui.notes(self.pair, -50, empty))
        read = ui.measurements(self.pair, dict(self.cuts, before=None), 22.5)
        self.assertEqual(read["before"].status, "unavailable")
        self.assertIsNone(ui.delta(read))
        self.assertIn("unavailable", ui.notes(self.pair, 22.5, read))
        self.assertNotIn("Removed", ui.notes(self.pair, 22.5, read))
        self.pair.before = None
        read = ui.measurements(self.pair, self.cuts, 22.5)
        self.assertNotIn("before", read)
        self.assertIsNone(ui.delta(read))
        self.assertNotIn("Baseline", ui.notes(self.pair, 22.5, read))

    def test_short_report_never_rounds_away_a_positive_interval(self):
        sliver = seat_probe.Sample("material", ((488, 488.0000001),))
        self.assertIn("Readings", ui.inline(sliver))
        self.assertEqual(ui.length(488.0000001 - 488), "< 0.000001 mm")
        self.assertIn("488.0000001", ui.notes(self.pair, 22.5, {"after": sliver}))


if __name__ == "__main__":
    unittest.main()

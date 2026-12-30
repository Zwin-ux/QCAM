"""Re-read saved measurements without trusting a previous pass or fail label."""

import csv
from decimal import Decimal
from hashlib import sha256
import io
import json
import unittest

import schema
from studio import inspection, inspection_results as results


class InspectionResultsTests(unittest.TestCase):
    def setUp(self):
        spec = schema.validate(
            dict(
                kind="flange",
                diameter=120,
                thickness=8,
                bore_diameter=60,
                bolt_circle=94,
                bolt_count=8,
                hole_diameter=6,
            )
        )
        self.args = spec, 2, "b4" * 32
        raw = inspection.template(*self.args).decode("utf-8")
        rows = list(csv.reader(io.StringIO(raw)))[0:-1]
        rows[1][-3:] = ["60.03", "59.97", "60.03"]
        rows[2][-3:] = ["5.90", "5.95", "6.05"]
        rows[4][-3:] = ["6.051", "5.95", "6.05"]
        rows[5][-3:] = ["0", "0", "0"]
        output = io.StringIO(newline="")
        csv.writer(output).writerows([rows[0], *reversed(rows[1:])])
        self.sheet = output.getvalue().encode("utf-8-sig")
        self.raw = results.build(self.sheet, *self.args)
        self.doc = json.loads(self.raw)

    def test_round_trip_preserves_bom_crlf_and_checks_current_revision(self):
        self.assertEqual(results.reopen(self.raw, *self.args), self.sheet)
        self.assertEqual(self.doc["worksheet_sha256"], sha256(self.sheet).hexdigest())
        self.assertEqual(self.raw, results.build(self.sheet, *self.args))
        spec, rev, digest = self.args
        for other in (
            (spec, rev + 1, digest),
            (spec, rev, "a3" * 32),
            (dict(spec, hole_diameter=6.2), rev, digest),
        ):
            with self.assertRaises(ValueError):
                results.reopen(self.raw, *other)

    def test_outliers_first_and_against_nearest_bound_not_nominal(self):
        self.assertEqual(self.doc["counts"], dict(outside=2, incomplete=4, missing=1, inside=2))
        rows = self.doc["rows"]
        self.assertEqual([row["outside_by_mm"] for row in rows], ["-0.05", "0.001"] + [None] * 7)
        self.assertEqual([row["status"] for row in rows[:3]], ["outside", "outside", "missing"])
        self.assertEqual(rows[-1]["actual"], 0)
        self.assertEqual(results.millimetres(60.0), "60")
        self.assertEqual(results.millimetres(10), "10")
        self.assertEqual(results.millimetres(1e-7), "0.0000001")
        self.assertEqual(results.millimetres(1e20), "100000000000000000000")
        self.assertEqual(results.millimetres(None), "—")
        d = results.deviation(dict(status="outside", actual=1e-25, lower=1e25, upper=1e25))
        self.assertEqual(d, Decimal("-" + "9" * 25 + "." + "9" * 25))

    def test_damaged_or_edited_report_rejected(self):
        for bad in (
            self.raw.replace(b'"outside": 2', b'"outside": 0'),
            self.raw.replace(b"-0.05", b"-0.01"),
            self.raw.replace(b'"version": 1', b'"version": true'),
            self.raw.replace(b'"version": 1', b'"version": 1, "version": 1'),
            self.raw.replace(b"5.90", b"6.00"),
            self.raw[:-3],
            b'{"worksheet_utf8":"\\ud800"}',
            b'{"worksheet_utf8":42}',
            b"[" * 2000 + b"]" * 2000,
            b"x" * (results.MAX_BYTES + 1),
            b"",
            self.sheet,
            None,
            b"\xff",
        ):
            with self.assertRaises(ValueError):
                results.reopen(bad, *self.args)

    def test_readings_can_be_missing_but_no_inferred_pass(self):
        template = inspection.template(*self.args)
        record = json.loads(results.build(template, *self.args))
        self.assertEqual(record["counts"], dict(outside=0, inside=0, incomplete=9, missing=0))
        self.assertTrue(all(item["actual"] is None for item in record["rows"]))

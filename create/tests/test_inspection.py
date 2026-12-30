"""Check round-opening inspection CSVs without files, Qt or physical measurements."""

import csv
import io
import unittest

import schema
from studio import inspection


# F07, Five-Hole Interface Gauge, from the public flange register.
FLANGE = schema.validate(
    {
        "kind": "flange",
        "diameter": 104,
        "thickness": 6,
        "bore_diameter": 44,
        "bolt_circle": 80,
        "bolt_count": 5,
        "hole_diameter": 6,
    }
)
PLATE_WITH_SLOT = schema.validate(
    {
        "kind": "plate",
        "length": 100,
        "width": 60,
        "thickness": 8,
        "corner_radius": 6,
        "slot_length": 36,
        "slot_width": 10,
    }
)
REVISION = 3
DIGEST = "a1" * 32
STALE_DIGEST = "b2" * 32


def csv_rows(data):
    return list(csv.reader(io.StringIO(data.decode("utf-8"), newline="")))


def csv_bytes(rows):
    stream = io.StringIO(newline="")
    csv.writer(stream).writerows(rows)
    return stream.getvalue().encode("utf-8")


def counts(result):
    return {key: result[key] for key in ("missing", "incomplete", "inside", "outside")}


class InspectionTests(unittest.TestCase):
    def setUp(self):
        self.template = inspection.template(FLANGE, REVISION, DIGEST)
        self.csv = csv_rows(self.template)

    def review(self, rows, spec=FLANGE, revision=REVISION, digest=DIGEST):
        return inspection.review(csv_bytes(rows), spec, revision, digest)

    def test_inch_and_sparse_inputs_use_mm_for_template_and_review(self):
        inch = dict(kind="flange", diameter=3, thickness=0.25, bore_diameter=1.5, units="in")
        metric = dict(kind="flange", diameter=76.2, thickness=6.35, bore_diameter=38.1)
        template = inspection.template(inch, REVISION, DIGEST)
        self.assertEqual(template, inspection.template(metric, REVISION, DIGEST))
        rows = csv_rows(template)
        self.assertEqual(rows[1][4], "38.1")
        rows[1][5:] = ["38.1", "38", "38.2"]
        self.assertEqual(self.review(rows, inch), self.review(rows, metric))
        rows[1][4] = "1.5"
        with self.assertRaisesRegex(ValueError, "nominal"):
            self.review(rows, inch)

    def test_template_binds_demo_openings_to_model_and_leaves_measurements_blank(self):
        self.assertEqual(self.template, inspection.template(FLANGE, REVISION, DIGEST))
        self.assertEqual(
            self.csv[0],
            [
                "revision",
                "sha256",
                "id",
                "label",
                "nominal_mm",
                "actual_mm",
                "lower_mm",
                "upper_mm",
            ],
        )
        body = self.csv[1:]
        self.assertEqual(
            [row[2] for row in body],
            [
                "center_bore",
                "bolt_0_1",
                "bolt_1_5",
                "bolt_2_5",
                "bolt_3_5",
                "bolt_4_5",
            ],
        )
        self.assertEqual([float(row[4]) for row in body], [44, 6, 6, 6, 6, 6])
        for row in body:
            self.assertEqual(row[:2], [str(REVISION), DIGEST])
            self.assertTrue(row[3])
            self.assertEqual(row[5:], ["", "", ""])
        result = inspection.review(self.template, FLANGE, REVISION, DIGEST)
        self.assertEqual(counts(result), {"missing": 0, "incomplete": 6, "inside": 0, "outside": 0})
        self.assertEqual(
            result["rows"][0],
            {
                "id": "center_bore",
                "label": body[0][3],
                "status": "incomplete",
                "nominal": 44,
                "actual": None,
                "lower": None,
                "upper": None,
            },
        )

    def test_reordered_rows_missing_rows_partial_results_and_inclusive_limits(self):
        header, bore, first, second, third, fourth, fifth = self.csv
        bore[5:] = ["44.000", "44.00", "44.00"]
        first[5:] = ["5.90", "5.9", "6.1"]
        second[5:] = ["6.10", "5.9", "6.1"]
        third[5:] = ["5.899", "5.9", "6.1"]
        fourth[5:] = ["6.07", "", "6.1"]
        result = self.review([header, fourth, second, first, third, bore])
        self.assertEqual(counts(result), {"missing": 1, "incomplete": 1, "inside": 3, "outside": 1})
        self.assertEqual(
            [row["status"] for row in result["rows"]],
            [
                "inside",
                "inside",
                "inside",
                "outside",
                "incomplete",
                "missing",
            ],
        )
        self.assertEqual(
            [row["id"] for row in result["rows"]],
            [row[2] for row in (bore, first, second, third, fourth, fifth)],
        )
        partial, missing = result["rows"][-2:]
        self.assertEqual((partial["actual"], partial["lower"], partial["upper"]), (6.07, None, 6.1))
        self.assertEqual((missing["actual"], missing["lower"], missing["upper"]), (None, None, None))

    def test_zero_is_a_recorded_value_and_only_entered_limits_are_compared(self):
        header, bore = self.csv[:2]
        bore[5:] = ["0", ".0", ".5"]
        result = self.review([header, bore])
        self.assertEqual(result["rows"][0]["status"], "inside")
        self.assertEqual(result["rows"][0]["actual"], 0)
        bore[5] = "0.501"
        self.assertEqual(self.review([header, bore])["rows"][0]["status"], "outside")

    def test_slot_only_plate_templates_have_no_rows_and_header_only_counts_missing(self):
        blank = inspection.template(PLATE_WITH_SLOT, REVISION, DIGEST)
        self.assertEqual(csv_rows(blank), self.csv[:1])
        self.assertEqual(
            inspection.review(blank, PLATE_WITH_SLOT, REVISION, DIGEST),
            {
                "rows": [],
                "missing": 0,
                "incomplete": 0,
                "inside": 0,
                "outside": 0,
            },
        )
        self.assertEqual(self.review(self.csv[:1])["missing"], 6)
        with self.assertRaisesRegex(ValueError, "unknown round opening"):
            self.review(self.csv[:2], spec=PLATE_WITH_SLOT)

    def test_rejects_stale_revision_digest_nominal_and_conflicting_rows(self):
        for version, digest in ((REVISION + 1, DIGEST), (REVISION, STALE_DIGEST)):
            with self.subTest(version=version, digest=digest):
                with self.assertRaisesRegex(ValueError, "different model revision"):
                    self.review(self.csv, revision=version, digest=digest)
        enlarged = schema.validate(dict(FLANGE, hole_diameter=8))
        with self.assertRaisesRegex(ValueError, "nominal diameter"):
            self.review(self.csv, spec=enlarged)
        for column, value, pattern in (
            (0, "2", "different model revision"),
            (1, STALE_DIGEST, "different model revision"),
            (2, "../../bad.csv", "unknown round opening"),
            (3, "=1+1", "opening label"),
            (4, "", "nominal diameter"),
            (4, "6.000000000000000001", "precision"),
        ):
            with self.subTest(column=column, value=value):
                mixed = [row.copy() for row in self.csv]
                mixed[2][column] = value
                with self.assertRaisesRegex(ValueError, pattern) as caught:
                    self.review(mixed)
                self.assertNotIn("../../bad.csv", str(caught.exception))
        for replacement in ("", "6.1"):
            duplicate = self.csv[2].copy()
            duplicate[5] = replacement
            with self.subTest(replacement=replacement):
                with self.assertRaisesRegex(ValueError, "repeats a round opening"):
                    self.review(self.csv + [duplicate])

    def test_rejects_formulas_ambiguous_and_nonfinite_numbers_even_in_partial_rows(self):
        header, bore = self.csv[:2]
        for value in (
            "NaN",
            "inf",
            "1e2",
            "1,2",
            "6.0 mm",
            "Ø6",
            "6/2",
            "6..0",
            "−2",
            " 6",
            "6 ",
            "=6",
            "\t=6",
            "+6",
            "-6",
            "@SUM(6)",
            "６",
            "9" * 31,
        ):
            with self.subTest(value=value):
                bore[5] = value
                with self.assertRaisesRegex(ValueError, "actual_mm"):
                    self.review([header, bore])
        bore[5:] = ["", "45", "43"]
        with self.assertRaisesRegex(ValueError, "lower limit above its upper limit"):
            self.review([header, bore])

    def test_rejects_empty_malformed_and_oversized_input(self):
        valid_header = csv_bytes(self.csv[:1])
        valid_row = csv_bytes(self.csv[1:2])
        nul_row = self.csv[1].copy()
        nul_row[5] = "6\x00"
        for data in (
            b"",
            b"\xff",
            b"\x00",
            b"wrong,headers\r\n",
            valid_header + b'"open quote',
            valid_header + valid_row + b"\r\n",
            valid_header + csv_bytes([nul_row]),
            valid_header + valid_row.rstrip(b"\r\n") + b",unexpected\r\n",
            valid_header + b"x" * 32768,
        ):
            with self.subTest(size=len(data), prefix=data[:10]):
                with self.assertRaises(ValueError):
                    inspection.review(data, FLANGE, REVISION, DIGEST)

    def test_accepts_utf8_bom_and_lf_line_endings(self):
        alternate = b"\xef\xbb\xbf" + self.template.replace(b"\r\n", b"\n")
        self.assertEqual(inspection.review(alternate, FLANGE, REVISION, DIGEST), self.review(self.csv))

    def test_expected_model_identity_is_checked_before_export_and_review(self):
        for revision, digest in (
            (0, DIGEST),
            (True, DIGEST),
            ("3", DIGEST),
            (REVISION, "a1"),
            (REVISION, DIGEST.upper()),
            (REVISION, "z" * 64),
        ):
            with self.subTest(revision=revision, digest=digest):
                with self.assertRaises(ValueError):
                    inspection.template(FLANGE, revision, digest)
                with self.assertRaises(ValueError):
                    self.review(self.csv, revision=revision, digest=digest)


if __name__ == "__main__":
    unittest.main()

"""Exercise the local supplier package with independently checked ZIP members."""

import base64
import csv
from hashlib import sha256
from html.parser import HTMLParser
from io import BytesIO, StringIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import warnings
import zipfile

import project
from studio import handoff, inspection


FLANGE = {
    "kind": "flange",
    "diameter": 80,
    "thickness": 8,
    "bore_diameter": 32,
    "bolt_circle": 60,
    "bolt_count": 6,
    "hole_diameter": 6,
}
UPDATED = dict(FLANGE, bore_diameter=36, bolt_circle=62, bolt_count=5)
ANGLE = {
    "kind": "angle",
    "length": 80,
    "width": 40,
    "height": 50,
    "thickness": 6,
    "hole_diameter": 6,
    "inset_x": 12,
}


class Documents(HTMLParser):
    def __init__(self):
        super().__init__()
        self.assets = []
        self.links = []
        self.tags = []

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        values = dict(attrs)
        if "src" in values:
            self.assets.append(values["src"])
        if "href" in values:
            self.links.append(values["href"])


def digest(data):
    return sha256(data).hexdigest()


def rows(data):
    return list(csv.DictReader(StringIO(data.decode("utf-8"), newline="")))


def rewrite(raw, replacements=None, added=None):
    replacements = replacements or {}
    result = BytesIO()
    with zipfile.ZipFile(BytesIO(raw)) as before, zipfile.ZipFile(result, "w") as after:
        for entry in before.infolist():
            data = replacements.get(entry.filename, before.read(entry))
            after.writestr(entry, data)
        if added:
            after.writestr(*added)
    return result.getvalue()


class HandoffTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temporary = tempfile.TemporaryDirectory(prefix="qcam-handoff-test-")
        cls.addClassCleanup(temporary.cleanup)
        cls.root = Path(temporary.name)
        cls.first = cls.generate(FLANGE)
        cls.second = cls.generate(UPDATED)

    @classmethod
    def generate(cls, spec, mode="portable"):
        folder, _ = project.generate(spec, cls.root, mode=mode)
        return {item.name: item.read_bytes() for item in folder.iterdir()}

    def test_flange_review_preserves_files_and_prints_the_nominal_delta(self):
        package = handoff.build(self.second, 2, prior=(1, self.first))
        self.assertEqual(
            package, handoff.build(dict(reversed(list(self.second.items()))), 2, prior=(1, self.first))
        )
        geometry = digest(self.second["model.stl"])
        manifest = handoff.verify(package, 2, geometry)
        current = {name: data for name, data in self.second.items() if name != "part.zip"}
        self.assertEqual(manifest["model"], {"file": "model.stl", "sha256": geometry})
        self.assertEqual(manifest["part_sha256"], {name: digest(data) for name, data in current.items()})
        self.assertEqual(manifest["prior"]["revision"], 1)
        self.assertEqual(
            manifest["prior"]["model"], {"file": "model.stl", "sha256": digest(self.first["model.stl"])}
        )

        delta = manifest["prior"]["delta"]
        self.assertEqual(
            {row["key"]: (row["before"], row["after"]) for row in delta["fields"]},
            {"bore_diameter": (32, 36), "bolt_count": (6, 5), "bolt_circle": (60, 62)},
        )
        self.assertEqual(delta["changed"], ["center_bore", "bolt_0_1"])
        self.assertEqual(len(delta["added"]), 4)
        self.assertEqual(len(delta["removed"]), 5)

        with zipfile.ZipFile(BytesIO(package)) as archive:
            names = set(current) | {"index.html", "openings.csv", "inspection.csv", "manifest.json"}
            self.assertEqual(archive.namelist(), sorted(names))
            self.assertIsNone(archive.testzip())
            self.assertTrue(all(entry.date_time == (1980, 1, 1, 0, 0, 0) for entry in archive.infolist()))
            self.assertEqual(
                manifest["members"], {name: digest(archive.read(name)) for name in names - {"manifest.json"}}
            )
            self.assertEqual(json.loads(archive.read("manifest.json")), manifest)
            for name, data in current.items():
                self.assertEqual(archive.read(name), data)

            schedule = rows(archive.read("openings.csv"))
            self.assertEqual(len(schedule), 6)
            self.assertEqual(schedule[0]["opening_id"], "center_bore")
            self.assertEqual(float(schedule[0]["diameter_mm"]), 36)
            bolt = schedule[1]
            self.assertEqual(bolt["opening_id"], "bolt_0_1")
            self.assertEqual(
                tuple(float(bolt[key]) for key in ("center_x_mm", "center_y_mm", "center_z_mm")), (31, 0, 8)
            )
            self.assertTrue(
                all(
                    tuple(float(row[key]) for key in ("axis_x", "axis_y", "axis_z")) == (0, 0, 1)
                    and float(row["depth_mm"]) == 8
                    for row in schedule
                )
            )
            checks = archive.read("inspection.csv")
            self.assertEqual(checks, inspection.template(json.loads(current["parameters.json"]), 2, geometry))
            self.assertTrue(
                all(
                    row["sha256"] == geometry
                    and row["revision"] == "2"
                    and not any(row[key] for key in ("actual_mm", "lower_mm", "upper_mm"))
                    for row in rows(checks)
                )
            )

            html = archive.read("index.html").decode("utf-8")
            assets = Documents()
            assets.feed(html)
            for text in (
                "Revision 2",
                "Change from revision 1",
                geometry,
                "Nominal geometry only.",
                "Tolerances, materials, setups",
                "PMI",
                "@media print",
            ):
                self.assertIn(text, html)
            self.assertEqual(
                assets.assets,
                ["data:image/png;base64," + base64.b64encode(current["preview.png"]).decode("ascii")],
            )
            self.assertNotIn("script", assets.tags)
            self.assertEqual(set(assets.links), names - {"index.html"})

    def test_same_named_prior_file_is_stale_even_when_package_is_intact(self):
        package_path = self.root / "supplier-review.zip"
        package_path.write_bytes(handoff.build(self.first, 1))
        with self.assertRaisesRegex(ValueError, "does not match"):
            handoff.verify(package_path.read_bytes(), 2, digest(self.second["model.stl"]))
        package_path.write_bytes(handoff.build(self.first, 2))
        with self.assertRaisesRegex(ValueError, "does not match"):
            handoff.verify(package_path.read_bytes(), 2, digest(self.second["model.stl"]))
        with self.assertRaisesRegex(ValueError, "does not match"):
            handoff.verify(package_path.read_bytes(), 1, digest(self.first["model.stl"]))

    def test_changed_members_and_unexpected_zip_contents_are_rejected(self):
        raw = handoff.build(self.first, 1)
        expected = digest(self.first["model.stl"])
        with zipfile.ZipFile(BytesIO(raw)) as archive:
            changed_manifest = json.loads(archive.read("manifest.json"))
            sheet_manifest = json.loads(archive.read("manifest.json"))
            filled_sheet = archive.read("inspection.csv").replace(b",,,\r\n", b",6,,\r\n", 1)
        changed_manifest["members"]["preview.png"] = "0" * 64
        sheet_manifest["members"]["inspection.csv"] = digest(filled_sheet)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            duplicate = rewrite(raw, added=("model.stl", self.first["model.stl"]))
        cases = {
            "changed review": rewrite(raw, {"index.html": b"altered document"}),
            "changed original": rewrite(raw, {"model.stl": self.second["model.stl"]}),
            "changed manifest": rewrite(raw, {"manifest.json": json.dumps(changed_manifest).encode("utf-8")}),
            "nonblank bound worksheet": rewrite(
                raw,
                {"inspection.csv": filled_sheet, "manifest.json": json.dumps(sheet_manifest).encode("utf-8")},
            ),
            "unexpected path": rewrite(raw, added=("../elsewhere", b"extra")),
            "duplicate name": duplicate,
            "truncated archive": raw[:-1],
            "trailing bytes": raw + b"extra",
            "invalid local header": raw[:14] + bytes([raw[14] ^ 1]) + raw[15:],
            "invalid ZIP": b"garbage",
        }
        for case, package in cases.items():
            with (
                self.subTest(case=case),
                self.assertRaisesRegex(ValueError, "damaged or has unexpected contents"),
            ):
                handoff.verify(package, 1, expected)
        with patch.object(handoff, "_MAX_ZIP", len(raw) - 1):
            with self.assertRaisesRegex(ValueError, "damaged or has unexpected contents"):
                handoff.verify(raw, 1, expected)

    def test_no_round_openings_has_a_header_and_no_inspection_file(self):
        files = self.generate(
            {"kind": "plate", "length": 72, "width": 44, "thickness": 5, "slot_length": 25, "slot_width": 8}
        )
        package = handoff.build(files, 1)
        manifest = handoff.verify(package, 1, digest(files["model.stl"]))
        self.assertIsNone(manifest["prior"])
        self.assertNotIn("inspection.csv", manifest["members"])
        with zipfile.ZipFile(BytesIO(package)) as archive:
            self.assertEqual(rows(archive.read("openings.csv")), [])
            html = archive.read("index.html").decode("utf-8")
            self.assertIn("no round through openings", html)
            self.assertIn("capsule slot", html)

    def test_angle_csv_preserves_entry_coordinates_and_different_axes(self):
        files = self.generate(ANGLE)
        package = handoff.build(files, 1)
        with zipfile.ZipFile(BytesIO(package)) as archive:
            schedule = rows(archive.read("openings.csv"))
        by_id = {row["opening_id"]: row for row in schedule}
        base, upright = by_id["base_pos_x"], by_id["upright_pos_x"]
        expected = {
            "base": (base, (28, 23, 6, 0, 0, 1)),
            "upright": (upright, (28, 0, 28, 0, -1, 0)),
        }
        for label, (row, values) in expected.items():
            with self.subTest(label=label):
                self.assertEqual(
                    tuple(
                        float(row[key])
                        for key in ("center_x_mm", "center_y_mm", "center_z_mm", "axis_x", "axis_y", "axis_z")
                    ),
                    values,
                )

    @unittest.skipUnless(project.has_step(), "The pinned optional STEP kernel is unavailable")
    def test_exact_package_has_step_identity_and_keeps_the_portable_original(self):
        files = self.generate(FLANGE, "step")
        package = handoff.build(files, 2, prior=(1, self.first))
        step, stl = digest(files["model.step"]), digest(files["model.stl"])
        manifest = handoff.verify(package, 2, step)
        self.assertEqual(manifest["model"], {"file": "model.step", "sha256": step})
        self.assertEqual(manifest["prior"]["model"]["file"], "model.stl")
        self.assertEqual(manifest["part_sha256"]["model.stl"], stl)
        with zipfile.ZipFile(BytesIO(package)) as archive:
            self.assertEqual(archive.read("model.step"), files["model.step"])
            self.assertEqual(archive.read("model.stl"), files["model.stl"])
            self.assertTrue(all(row["sha256"] == step for row in rows(archive.read("inspection.csv"))))
        with self.assertRaisesRegex(ValueError, "does not match"):
            handoff.verify(package, 2, stl)

    def test_build_rejects_invalid_revision_inputs_and_mixed_originals(self):
        for revision in (0, -1, True, 1.0):
            with self.subTest(revision=revision), self.assertRaises(ValueError):
                handoff.build(self.first, revision)
        with self.assertRaises(ValueError):
            handoff.build(self.first, 1, prior=(1, self.first))
        stale = dict(self.second, **{"model.stl": self.first["model.stl"]})
        with self.assertRaises(ValueError):
            handoff.build(stale, 2)


if __name__ == "__main__":
    unittest.main()

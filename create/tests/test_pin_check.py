"""Supplier checks must belong to one pair and one explicitly chosen pin."""

import csv
from hashlib import sha256
from io import BytesIO, StringIO
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

import project
from studio import conversation, handoff, pin_check


BASE = dict(
    kind="flange", diameter=120, thickness=8, bore_diameter=60, bolt_circle=94, bolt_count=12, hole_diameter=6
)


def unpack(raw):
    with zipfile.ZipFile(BytesIO(raw)) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


def digest(value):
    return sha256(value).hexdigest()


class Attachment(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.files = []
        cls.models = []
        cls.turns = []
        for n, spec in enumerate([BASE, dict(BASE, bolt_count=8), dict(BASE, bolt_circle=92)], 1):
            folder, _ = project.generate(spec, Path(tmp.name), mode="portable")
            source = {p.name: p.read_bytes() for p in folder.iterdir()}
            cls.files.append(source)
            cls.models.append(
                dict(
                    folder=folder.name,
                    spec=json.loads(source["parameters.json"]),
                    sha256={"part.zip": digest(source["part.zip"])},
                )
            )
            cls.turns.append(
                dict(
                    request="Build the flange.",
                    reply="Flange.",
                    provider="local",
                    style="reply",
                    revision=n,
                    base=n - 1,
                )
            )
        cls.pair = dict(
            base=1,
            revision=2,
            prior_bundle=cls.models[0]["sha256"]["part.zip"],
            bundle=cls.models[1]["sha256"]["part.zip"],
            diameter_mm=5.8,
        )
        cls.expected = digest(cls.files[1]["model.stl"])

    def package(self, size=5.8):
        return handoff.build(self.files[1], 2, prior=(1, self.files[0]), pin_diameter_mm=size)

    def test_explicit_check_and_unmatched_positions(self):
        raw = self.package()
        self.assertEqual(raw, self.package())
        saved = handoff.verify(raw, 2, self.expected)
        self.assertEqual(saved["version"], 2)
        self.assertEqual(
            saved["mounting"],
            dict(
                frame="center_xy",
                pin_diameter_mm=5.8,
                limiting_diametral_mm=0.2,
                status="clearance",
                shared=4,
                prior_only=8,
                current_only=4,
            ),
        )
        content = unpack(raw)
        table = list(csv.DictReader(StringIO(content["mounting.csv"].decode("ascii"))))
        self.assertEqual(len(table), 16)
        self.assertEqual({r["current_geometry_sha256"] for r in table}, {self.expected})
        for i, row in enumerate(table):
            self.assertEqual(row["prior_geometry_sha256"], digest(self.files[0]["model.stl"]))
            self.assertEqual(row["limiting_diametral_mm"], "0.2" if i < 4 else "")
            self.assertEqual(row["pin_diameter_mm"], "5.8" if i < 4 else "")
            self.assertEqual(
                row["center_status"], "shared" if i < 4 else "prior_only" if i < 12 else "current_only"
            )
        self.assertIn(b"+0.2 mm minimum nominal diametral clearance", content["index.html"])
        self.assertIn(b'href="mounting.csv"', content["index.html"])
        legacy = self.package(None)
        self.assertEqual(legacy, handoff.build(self.files[1], 2, prior=(1, self.files[0])))
        self.assertNotIn("mounting.csv", unpack(legacy))
        self.assertEqual(handoff.verify(legacy, 2, self.expected)["version"], 1)

    def test_tamper_even_with_updated_member_hash(self):
        original = unpack(self.package())
        for target in ("mounting.csv", "index.html", "summary", "comparison", "flag", "removed"):
            with self.subTest(target=target):
                payload = original.copy()
                meta = json.loads(payload["manifest.json"])
                if target in ("mounting.csv", "index.html"):
                    payload[target] = payload[target].replace(b"0.2", b"0.3")
                    self.assertNotEqual(payload[target], original[target])
                    meta["members"][target] = digest(payload[target])
                elif target == "summary":
                    meta["mounting"]["shared"] = 5
                elif target == "comparison":
                    meta["prior"]["delta"]["fields"][0]["before"] = 8
                elif target == "flag":
                    meta["version"] = 1
                    del meta["mounting"]
                else:
                    del payload["mounting.csv"]
                    del meta["members"]["mounting.csv"]
                payload["manifest.json"] = json.dumps(meta).encode()
                with self.assertRaises(ValueError):
                    handoff.verify(handoff._archive(payload), 2, self.expected)

    def test_admission_and_boundary_cases(self):
        for bad in (False, 0, -1, "5.8", 10000, 0.0000000001, 5.7777777777, float("nan"), float("inf")):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.package(bad)
        with self.assertRaises(ValueError):
            handoff.build(self.files[2], 3, prior=(1, self.files[0]), pin_diameter_mm=5.8)
        with self.assertRaises(ValueError):
            handoff.build(self.files[1], 2, pin_diameter_mm=5.8)
        for size, status, gap in ((6, "line_to_line", 0), (6.000000001, "interference", -1e-9)):
            check = handoff.verify(self.package(size), 2, self.expected)["mounting"]
            self.assertEqual((check["status"], check["limiting_diametral_mm"]), (status, gap))
        old = dict(BASE, hole_diameter=5.9)
        self.assertEqual(pin_check.summary(pin_check.assess(old, BASE, 5.85))["limiting_diametral_mm"], 0.05)

    def test_chat_admission_and_pair_binding(self):
        existing = conversation.encode(self.models, self.turns, 2)
        self.assertEqual(conversation.parse(existing)["format"], conversation.FORMAT)
        checked = conversation.encode(self.models, self.turns, 2, pins=[self.pair])
        doc = conversation.parse(checked)
        self.assertEqual((doc["format"], doc["pins"]), (conversation.CHECKED_FORMAT, [self.pair]))
        for updates in (
            {"base": True},
            {"revision": 1},
            {"revision": 3, "bundle": self.models[2]["sha256"]["part.zip"]},
            {"bundle": "a" * 64},
            {"prior_bundle": ""},
            {"diameter_mm": "5.8"},
            {"label": "unsafe"},
        ):
            bad = dict(doc, pins=[dict(self.pair, **updates)])
            with self.subTest(updates=updates), self.assertRaises(ValueError):
                conversation.parse(json.dumps(bad).encode())
        for pairs in ([self.pair, self.pair], [], None):
            with self.assertRaises(ValueError):
                conversation.parse(json.dumps(dict(doc, pins=pairs)).encode())

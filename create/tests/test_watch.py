"""Synthetic receipts for offline Watch build-time checks. No video decode."""

from base64 import b64decode
from hashlib import sha256
import json
import math
from pathlib import Path
import plistlib
import tempfile
import unittest

import design_plan
from studio import design_pair
from tools import watch


def digest(raw):
    return sha256(raw).hexdigest()


def circular(op, diameter, **fields):
    return dict(op=op, shape="circle", x=0, y=0, diameter=diameter, **fields)


class BearingWatchTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.part = self.root / "Speedpaints" / "Bearing"
        self.proof = self.part / "Proof"
        self.proof.mkdir(parents=True)
        self.pair_path = self.part / "Bearing.qcompare"
        self.plist = self.proof / "Info.plist"
        record = b"# inert record fixture\n"
        (self.proof / "Record.py").write_bytes(record)
        self.plist.write_bytes(plistlib.dumps({"CFBundleShortVersionString": "0.3.0"}))
        original = [
            dict(
                op="pad", shape="rectangle", x=0, y=0, width=144, height=96, radius=12, angle=0, z=0, depth=10
            ),
            circular("pad", 76, z=10, depth=12),
            circular("through", 40),
            circular("pocket", 50, z=22, depth=5),
            dict(circular("through", 5), x=31, pattern={"kind": "radial", "count": 8}),
            dict(
                op="through",
                shape="slot",
                x=-54,
                y=-30,
                length=22,
                width=8,
                angle=0,
                pattern={"kind": "grid", "columns": 2, "rows": 2, "dx": 108, "dy": 60},
            ),
            dict(
                op="pocket",
                shape="rectangle",
                x=-54,
                y=0,
                width=16,
                height=38,
                radius=6,
                angle=0,
                z=10,
                depth=6,
            ),
        ]
        raised = original.copy()
        raised[1] = dict(raised[1], depth=13)
        corrected = raised.copy()
        corrected[3] = dict(corrected[3], z=23)
        stages = [
            self.snapshot("relief", original, b"mock original STEP"),
            self.snapshot("height", raised, b"mock raised STEP"),
            self.snapshot("raise-seat", corrected, b"mock corrected STEP"),
        ]
        self.before, self.after = [stages[i][0] for i in (1, 2)]
        original_step = stages[0][0].step
        checks = [check for _, check in stages]
        checks.append(dict(checks[-1], tag="reopened"))
        (self.part / "Bearing.step").write_bytes(b"mock corrected STEP")
        (self.part / "Bearing.qdesign").write_bytes(self.after.plan)
        volume = 225 * math.pi
        self.material = dict(
            added=dict(volume_mm3=volume, bounds_mm=[-25, -25, 17, 25, 25, 18]),
            removed=dict(volume_mm3=volume, bounds_mm=[-25, -25, 22, 25, 25, 23]),
            net_volume_mm3=0,
        )
        self.report = dict(material=self.material, before=checks[1], after=checks[2])
        self.pair_path.write_bytes(design_pair.dumps(design_pair.Pair(self.before, self.after), self.report))
        marks = {key: index * 0.75 for index, (key, _) in enumerate(watch.FILMS["Bearing"][2])}
        marks["raise-seat-apply"] = marks["seat-click"] + 0.625
        start = marks["seat-click"] + 0.25
        equal_pair = dict(before=self.before.step, after=self.after.step)
        self.session = dict(
            app="QCAM Create",
            source="offscreen Qt Window from signed bundle",
            format="qcam.desktop.record/1",
            scale=1.25,
            width=1920,
            height=1080,
            complete=True,
            errors=[],
            checks=checks,
            files={"Contents/Info.plist": watch.fingerprint(self.plist)},
            frames=[[i / 4] for i in range(80)],
            events=[[start, "down", 100, 80, "Edit step 04"], [start + 0.25, "up", 100, 80, "Edit step 04"]],
            recorder=digest(record),
            marks=marks,
            comparison_sha256=watch.fingerprint(self.pair_path),
            comparisons=[
                dict(
                    tag="offset",
                    changes=[dict(detail="1 mm below pad top")],
                    saved=False,
                    steps=dict(before=original_step, after=self.before.step),
                ),
                dict(tag="equal", steps=equal_pair.copy(), material=self.material, saved=False),
                dict(tag="review-reopened", steps=equal_pair.copy(), material=self.material, saved=True),
            ],
        )

    def snapshot(self, tag, features, step):
        raw = design_plan.dumps(dict(format=design_plan.FORMAT, units="mm", features=features))
        return design_pair.Snapshot(tag, raw, digest(step)), dict(
            tag=tag,
            plan=digest(raw),
            step=digest(step),
            features=7,
            geometry=dict(bounds_mm=[-72, -48, 0, 72, 48, 23], volume_mm3=150_000),
        )

    def write_receipts(self):
        source = json.dumps(self.session).encode()
        (self.proof / "Session.json").write_bytes(source)
        for cut, count in (("18s", 1080), ("54s", 3240), ("Full", 1200)):
            stem = "Bearing-" + cut
            movie = ("mock " + stem + " bytes").encode()
            (self.part / (stem + ".mp4")).write_bytes(movie)
            receipt = dict(
                movie=digest(movie),
                source=digest(source),
                fps=60,
                source_frames=80,
                used_frames=80,
                frames=count,
                source_frame_for_each_output=[80 * i // count for i in range(count)],
                chapters=[
                    dict(stage=key, source=value, output=value * count / 1200)
                    for key, value in self.session["marks"].items()
                ],
            )
            (self.proof / (stem + ".json")).write_text(json.dumps(receipt), encoding="utf8")

    def prepare(self):
        self.write_receipts()
        return watch.prepare(self.root, "Bearing")

    def make_closeup(self):
        self.write_receipts()
        movie = self.root / "QCAM-Bearing.mp4"
        movie.write_bytes(b"one-take fixture")
        receipt = self.root / "Proof" / "Bearing" / "Edit.json"
        receipt.parent.mkdir(parents=True)
        edit = dict(
            format="qcam.edit/1",
            frames=1188,
            duration=19.8,
            fps=60,
            timeline=[["Bearing", 80 * i // 1188, 0, 0, 1920] for i in range(1188)],
            movie_sha256=watch.fingerprint(movie),
            session_sha256={"Bearing": watch.fingerprint(self.proof / "Session.json")},
        )
        receipt.write_text(json.dumps(edit), encoding="utf8")
        return edit, receipt

    def test_two_chapters_can_share_a_held_image_without_sharing_the_zoom_target(self):
        # Like the pause between the warning and Edit step 04 in the real take.
        self.session["marks"]["seat-draw"] = 1.68
        self.make_closeup()
        movie = self.prepare()
        starts = [frame for frame, _ in movie["chapters"]["Zoom"]]
        self.assertEqual(starts[2:4], [90, 100])
        self.assertEqual([movie["cuts"]["Zoom"][i] for i in starts[2:4]], [6, 6])

    def test_closeup_preserves_all_frame_identities_and_chapter_order(self):
        self.make_closeup()
        movie = self.prepare()
        self.assertEqual(len(movie["crops"]), 1188)
        self.assertEqual(set(movie["cuts"]["Zoom"]), set(movie["cuts"]["18s"]))
        self.assertEqual(
            [title for _, title in movie["chapters"]["Zoom"]],
            [title for _, title in movie["chapters"]["Full"]],
        )

    def test_bad_edit_evidence_cannot_offer_a_matched_view(self):
        edit, receipt = self.make_closeup()
        for defect in ("crop", "offscreen", "missing", "order", "wrong_take", "movie"):
            with self.subTest(defect):
                updated = json.loads(json.dumps(edit))
                timeline = updated["timeline"]
                if defect == "crop":
                    for row in timeline:
                        row[2:] = [700, 80, 950]
                elif defect == "offscreen":
                    timeline[100][2] = 1
                elif defect == "missing":
                    for row in timeline:
                        if row[1] == 9:
                            row[1] = 8
                elif defect == "order":
                    timeline[5], timeline[70] = timeline[70], timeline[5]
                elif defect == "wrong_take":
                    updated["session_sha256"]["Bearing"] = "a" * 64
                else:
                    updated["movie_sha256"] = "b" * 64
                receipt.write_text(json.dumps(updated), encoding="utf8")
                with self.assertRaises(AssertionError):
                    self.prepare()

    def test_binds_portable_files_and_cursor_to_recording(self):
        film = self.prepare()
        self.assertEqual(film["comparison"], watch.fingerprint(self.pair_path))
        self.assertEqual(film["step"], self.after.step)
        self.assertEqual(film["version"], "0.3.0")
        self.assertEqual(film["positions"][0][1:], [125, 100])
        self.assertIn("Edit step 04", [label for _, label in film["chapters"]["18s"]])
        self.assertIn("Reopen the saved comparison", [label for _, label in film["chapters"]["Full"]])

    def test_offline_downloads_are_identical_to_saved_documents(self):
        docs = self.prepare()["documents"]
        self.assertEqual(set(docs), {"qdesign", "step", "qcompare"})
        for key, payload in docs.items():
            self.assertEqual(b64decode(payload, validate=True), (self.part / f"Bearing.{key}").read_bytes())

    def test_portable_download_limits_and_replacements(self):
        path = self.part / "limited.bin"
        path.write_bytes(b"small")
        pin = watch.fingerprint(path)
        self.assertEqual(b64decode(watch.portable_copy(path, pin, 5)), b"small")
        with self.assertRaises(AssertionError):
            watch.portable_copy(path, pin, 4)
        path.write_bytes(b"other")
        with self.assertRaises(AssertionError):
            watch.portable_copy(path, pin, 5)
        path.unlink()
        path.symlink_to(self.pair_path)
        with self.assertRaises(AssertionError):
            watch.portable_copy(path, watch.fingerprint(self.pair_path), 128 * 1024)

    def test_rejects_rebound_but_different_saved_history(self):
        old = self.before.design()
        old["features"][3]["depth"] = 4
        changed = design_plan.dumps(old)
        substitute = design_pair.Snapshot("Substitute", changed, self.before.step)
        report = dict(self.report, before=dict(self.report["before"], plan=digest(changed)))
        self.pair_path.write_bytes(design_pair.dumps(design_pair.Pair(substitute, self.after), report))
        self.session["comparison_sha256"] = watch.fingerprint(self.pair_path)
        with self.assertRaises(AssertionError):
            self.prepare()

    def test_rejects_wrong_comparison_file(self):
        self.pair_path.write_bytes(self.pair_path.read_bytes() + b"\n")
        with self.assertRaises(AssertionError):
            self.prepare()

    def test_rejects_unpaired_reopen(self):
        self.session["comparisons"][-1]["steps"]["before"] = self.after.step
        with self.assertRaises(AssertionError):
            self.prepare()

    def test_rejects_missing_bundle_version_proof(self):
        self.plist.unlink()
        with self.assertRaises(FileNotFoundError):
            self.prepare()

    def test_rejects_wrong_bundle_version_or_hash(self):
        self.plist.write_bytes(plistlib.dumps({"CFBundleShortVersionString": "0.2.0"}))
        with self.assertRaises(AssertionError):
            self.prepare()
        self.session["files"]["Contents/Info.plist"] = watch.fingerprint(self.plist)
        with self.assertRaises(AssertionError):
            self.prepare()

    def test_press_index_rejects_overlapping_incomplete_and_invisible_events(self):
        times = [x / 10 for x in range(14)]
        a = [0.12, "down", 0, 0, "  Start  Z  "]
        b = [0.4, "up", 0, 0, "Start Z"]
        c = [0.61, "down", 0, 0, "fileNameEdit"]
        d = [0.9, "up", 0, 0, "fileNameEdit"]
        cuts = dict(Full=list(range(14)), quick=[0, 1, 1, 3, 4, 8, 9, 10])
        for invalid in ([b], [a, a, b], [a, b, c], [c, d, a, b], [a, [0.18, "up"]]):
            with self.assertRaises(AssertionError):
                watch.inspect_presses(invalid, times, cuts)
        with self.assertRaises(AssertionError):
            watch.inspect_presses([a, b, c, d], times, dict(quick=[0, 4, 7, 10]))
        got = watch.inspect_presses([a, b, [0.5, "key", 0, 0, "private"], c, d], times, cuts)
        self.assertEqual(
            got,
            [
                dict(time=0.12, label="Start Z", frames=dict(Full=2, quick=3)),
                dict(time=0.61, label="File name", frames=dict(Full=7, quick=5)),
            ],
        )

    def measure(self):
        self.plist.write_bytes(plistlib.dumps({"CFBundleShortVersionString": "0.4.0"}))
        s = self.session
        s["files"]["Contents/Info.plist"] = watch.fingerprint(self.plist)
        s["measurement"] = {
            "direction": "X axis",
            "u_mm": 22.5,
            "spans_mm": {"before": [[0, 17], [22, 23]], "after": [[0, 18]]},
            "added": "Added 1 mm",
            "removed": "Removed 1 mm",
            "readings": ["A   Z 0 to 17, 22 to 23 mm", "B   Z 0 to 18 mm"],
        }
        marks = s["marks"]
        for name, t in marks.items():
            if t > marks["equal"]:
                marks[name] = t + 6
        for i, (tag, control) in enumerate(
            (
                ("section-click", "Inspect seat section…"),
                ("wall", "A   Baseline seat section"),
                ("pick", "Signed U position in mm"),
                ("line", "Full section"),
                ("across", "Done"),
            )
        ):
            start = marks["equal"] + 1 + i
            marks[tag] = start
            s["events"].extend(
                [[start + 0.2, "down", 20, 20, control], [start + 0.48, "up", 20, 20, control]]
            )
            if tag == "pick":
                s["events"].extend([start + 0.5 + k / 20, "key", 0, 0, c] for k, c in enumerate("22.5\r"))
        marks["review"] = marks["equal"] + 6

    def test_section_film_requires_actual_inputs_and_matched_readings(self):
        self.measure()
        self.make_closeup()
        data = self.prepare()
        self.assertEqual(data["version"], "0.4.0")
        self.assertEqual(data["inputs"][3]["label"], "Signed U position in mm")
        for name, chapters in data["chapters"].items():
            self.assertIn("Read the spans at +22.5 mm", [row[1] for row in chapters])
            self.assertLess(data["inputs"][3]["frames"][name], data["inputs"][4]["frames"][name])
        with self.assertRaises(AssertionError):
            self.session["measurement"]["spans_mm"]["after"] = [[0, 17]]
            watch.verify_seat_reading(self.session)
        self.session["measurement"]["spans_mm"]["after"] = [[0, 18]]
        with self.assertRaises(AssertionError):
            self.session["events"] = [e for e in self.session["events"] if e[1] != "key"]
            watch.verify_seat_reading(self.session)

    def test_pocket_command_and_explicit_depth_choice_are_version_bound(self):
        self.measure()
        self.plist.write_bytes(plistlib.dumps({"CFBundleShortVersionString": "0.4.1"}))
        s = self.session
        s["files"]["Contents/Info.plist"] = watch.fingerprint(self.plist)
        with self.assertRaises(AssertionError):
            self.prepare()
        at = s["marks"]["seat-click"]
        s["events"][:2] = [
            [at, "down", 100, 80, watch.POCKET_EDIT],
            [at + 0.20, "up", 100, 80, watch.POCKET_EDIT],
            [at + 0.26, "down", 102, 84, watch.KEEP_DEPTH],
            [at + 0.58, "up", 102, 84, watch.KEEP_DEPTH],
        ]
        data = self.prepare()
        self.assertEqual(data["version"], "0.4.1")
        self.assertIn("At X = +22.5 mm in the XZ section, read along Z.", data["story"])
        for chapters in data["chapters"].values():
            self.assertIn("Edit pocket start", [title for _, title in chapters])
        self.assertEqual(data["inputs"][0]["label"], "Edit pocket start")
        self.assertEqual(data["inputs"][1]["label"], "Keep depth at 5 mm")
        for event in s["events"][2:4]:
            event[4] = "Keep floor"
        with self.assertRaisesRegex(AssertionError, "Keep depth"):
            self.prepare()

    def test_version_controls_section_claim(self):
        self.measure()
        self.plist.write_bytes(plistlib.dumps({"CFBundleShortVersionString": "0.3.0"}))
        self.session["files"]["Contents/Info.plist"] = watch.fingerprint(self.plist)
        with self.assertRaises(AssertionError):
            self.prepare()

"""Verify the Studio turn worker with local models and simulated provider replies."""

from hashlib import sha256
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import library
import project
import schema
from studio import transport, worker


PLATE = {"kind": "plate", "units": "mm", "length": 30, "width": 20, "thickness": 3}
BUILD = "Make a 30 × 20 × 3 mm plate."


def normalized(spec):
    return dict(schema.validate(spec), units="mm")


class WorkerTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="qcam-worker-test-")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.home = self.root / "home"
        self.work = self.root / "work"
        self.temp_dir = self.root / "tmp"
        for folder in (self.home, self.work, self.temp_dir):
            folder.mkdir(mode=0o700)
        self.environment = {
            "HOME": str(self.home),
            "USERPROFILE": str(self.home),
            "TMPDIR": str(self.temp_dir),
        }
        self.models = self.home / project.FOLDER
        for stub in (
            patch.dict(os.environ, self.environment, clear=True),
            patch.object(tempfile, "tempdir", str(self.temp_dir)),
        ):
            stub.start()
            self.addCleanup(stub.stop)

    def _invoke(self, document):
        data = document if isinstance(document, bytes) else json.dumps(document).encode("utf-8")
        proc = subprocess.run(
            [sys.executable, "-IB", worker.__file__],
            input=data,
            cwd=self.work,
            env=self.environment,
            capture_output=True,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr.decode(errors="replace"))
        self.assertEqual(proc.stderr, b"")
        self.assertEqual(len(proc.stdout.splitlines()), 1)
        return json.loads(proc.stdout)

    def _check_artifacts(self, result):
        folder = self.models / result["folder"]
        self.assertEqual(set(result["sha256"]), {p.name for p in folder.iterdir()})
        self.assertEqual(result["spec"], json.loads((folder / "parameters.json").read_bytes()))
        for name, digest in result["sha256"].items():
            self.assertEqual(sha256((folder / name).read_bytes()).hexdigest(), digest)
        with zipfile.ZipFile(folder / "part.zip") as archive:
            self.assertEqual(set(archive.namelist()), set(result["sha256"]) - {"part.zip"})
            self.assertEqual(archive.read("parameters.json"), (folder / "parameters.json").read_bytes())
        return folder

    def test_local_edit_creates_a_distinct_verified_part(self):
        original, _ = project.generate(PLATE, mode="portable")
        contents = {p.name: p.read_bytes() for p in original.iterdir()}
        with (
            patch.object(project, "has_step", return_value=False),
            patch.object(transport, "call", side_effect=AssertionError("External client not permitted")),
        ):
            edited = worker.result("local", "Make it 5 mm thick.", PLATE)
        folder = self._check_artifacts(edited)
        self.assertNotEqual(folder, original)
        self.assertEqual(edited["spec"], normalized(dict(PLATE, thickness=5)))
        self.assertEqual(edited["size"], "30 × 20 × 5 mm")
        self.assertEqual(edited["features"], 0)
        self.assertEqual(edited["volume"], 3000)
        self.assertTrue(edited["closed"])
        self.assertFalse(edited["step"])
        self.assertIn("from 3 to 5 mm", edited["reply"])
        self.assertEqual({p.name: p.read_bytes() for p in original.iterdir()}, contents)

    @unittest.skipUnless(project.has_step(), "Requires the pinned STEP reader")
    def test_local_edits_match_distances_between_exported_step_faces(self):
        import itertools
        import math

        from OCP.BRepAdaptor import BRepAdaptor_Surface
        from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeVertex
        from OCP.BRepExtrema import BRepExtrema_DistShapeShape
        from OCP.GeomAbs import GeomAbs_Cylinder
        from OCP.gp import gp_Pnt
        from OCP.IFSelect import IFSelect_RetDone
        from OCP.STEPControl import STEPControl_Reader
        from OCP.TopAbs import TopAbs_FACE
        from OCP.TopExp import TopExp_Explorer
        from OCP.TopoDS import TopoDS
        from studio import clarify, measure

        def build(command, previous=None):
            with patch.object(transport, "call", side_effect=AssertionError("Unexpected client call")):
                result = worker.result("local", command, previous)
            self.assertTrue(result["step"] and result["closed"])
            folder = self._check_artifacts(result)
            reader = STEPControl_Reader()
            self.assertEqual(reader.ReadFile(str(folder / "model.step")), IFSelect_RetDone)
            self.assertEqual(reader.TransferRoots(), 1)
            surfaces = {}
            faces = TopExp_Explorer(reader.OneShape(), TopAbs_FACE)
            while faces.More():
                face = TopoDS.Face_s(faces.Current())
                surface = BRepAdaptor_Surface(face, True)
                if surface.GetType() == GeomAbs_Cylinder:
                    radius = round(surface.Cylinder().Radius(), 6)
                    surfaces.setdefault(radius, []).append(face)
                faces.Next()
            return result, surfaces

        def distance(a, b):
            check = BRepExtrema_DistShapeShape(a, b)
            self.assertTrue(check.IsDone() and check.NbSolution() > 0)
            return check.Value()

        def compare(question, result, left, right):
            pairs = itertools.combinations(left, 2) if left is right else itertools.product(left, right)
            gap = min(distance(a, b) for a, b in pairs)
            displayed = f"{gap:.6f}".rstrip("0").rstrip(".")
            self.assertIn(f"{displayed} mm", result["reply"])
            _, start, end = measure.model_span(question, result["spec"])
            self.assertAlmostEqual(math.dist(start, end), gap, places=6)
            for point, walls in ((start, left), (end, right)):
                vertex = BRepBuilderAPI_MakeVertex(gp_Pnt(*point)).Vertex()
                self.assertLess(min(distance(vertex, wall) for wall in walls), 1e-6)
            return gap

        flange, original = build(
            "Make a flange Ø120 mm, 8 mm thick, with a Ø60 mm bore and 8 holes Ø6 mm on a Ø94 mm bolt circle."
        )
        question = "what is the minimum web between adjacent bolt holes?"
        new, revised = build("Use 12 holes, " + question, flange["spec"])
        self.assertEqual((len(original[3]), len(revised[3])), (8, 12))
        old_gap = min(distance(a, b) for a, b in itertools.combinations(original[3], 2))
        new_gap = compare(question, new, revised[3], revised[3])
        self.assertAlmostEqual(old_gap, 29.972243, places=6)
        self.assertAlmostEqual(new_gap, 18.32899, places=6)
        self.assertNotEqual(flange["sha256"]["model.step"], new["sha256"]["model.step"])
        self._check_artifacts(flange)

        plate, original = build("Build P08")
        question = "what is the minimum clearance from the slot to a mounting hole?"
        request = "Plate 126 × 70 × 8 mm with a centered 66 × 15 mm through slot, " + question
        (keep,) = clarify.preflight(request, plate["spec"])["options"]
        new, revised = build(keep["command"], plate["spec"])
        for faces in (original, revised):
            self.assertEqual(len(faces[2.25]), 4)
            self.assertEqual(len(faces[6]), 4)
        self.assertEqual(len(revised[7.5]), 2)
        self.assertNotEqual(plate["sha256"]["model.step"], new["sha256"]["model.step"])
        compare(question, new, revised[7.5], revised[2.25])
        self._check_artifacts(plate)

    @unittest.skipUnless(project.has_step(), "Requires the pinned STEP reader")
    def test_web_witness_matches_the_interior_of_reopened_steps(self):
        import math
        from OCP.BRepClass3d import BRepClass3d_SolidClassifier
        from OCP.gp import gp_Pnt
        from OCP.IFSelect import IFSelect_RetDone
        from OCP.STEPControl import STEPControl_Reader
        from OCP.TopAbs import TopAbs_IN, TopAbs_ON, TopAbs_OUT
        from studio import measure

        plate = dict(
            kind="plate",
            units="mm",
            length=92,
            width=44,
            thickness=3,
            corner_radius=2,
            hole_diameter=6,
            inset_x=18,
            inset_y=14,
            slot_width=8,
        )
        flange = dict(
            kind="flange", units="mm", diameter=80, thickness=8, bolt_circle=60, bolt_count=3, hole_diameter=6
        )
        question = "What is the minimum web between the holes?"
        for delta, state in ((-1, TopAbs_IN), (0, TopAbs_ON), (1, TopAbs_OUT)):
            for spec, mid in (
                (dict(plate, slot_length=56 + delta), (28, 0, 1.5)),
                (dict(flange, bore_diameter=30 + delta), (7.5, 7.5 * math.sqrt(3), 4)),
            ):
                with self.subTest(part=spec["kind"], delta=delta):
                    result = worker.result("local", json.dumps(spec), None)
                    folder = self._check_artifacts(result)
                    reader = STEPControl_Reader()
                    self.assertEqual(reader.ReadFile(str(folder / "model.step")), IFSelect_RetDone)
                    self.assertEqual(reader.TransferRoots(), 1)
                    classifier = BRepClass3d_SolidClassifier(reader.OneShape())
                    classifier.Perform(gp_Pnt(*mid), 1e-7)
                    self.assertEqual(classifier.State(), state)
                    model = result["spec"]
                    if state == TopAbs_IN:
                        self.assertIn("web", measure.checked_answer(question, model))
                        _, start, end = measure.model_span(question, model)
                        for i in range(1, 20):
                            x, y = (a + i * (b - a) / 20 for a, b in zip(start[:2], end[:2]))
                            classifier.Perform(gp_Pnt(x, y, mid[2]), 1e-7)
                            self.assertEqual(classifier.State(), TopAbs_IN)
                    else:
                        with self.assertRaisesRegex(schema.Invalid, "interrupts"):
                            measure.checked_answer(question, model)
                        self.assertIsNone(measure.model_span(question, model))
                    self.assertIn("center to center", measure.answer("Hole spacing?", model))

    def test_measure_the_new_revision_in_the_same_turn(self):
        flange = dict(
            kind="flange",
            units="mm",
            diameter=120,
            thickness=8,
            bore_diameter=48,
            bolt_circle=94,
            bolt_count=8,
            hole_diameter=6,
        )
        text = "Use 12 holes, what is the minimum web between adjacent bolt holes?"
        with (
            patch.object(project, "has_step", return_value=False),
            patch.object(transport, "call", side_effect=AssertionError("Unexpected client call")),
        ):
            answer = worker.result("local", text, flange)
        self.assertIn("18.32899 mm", answer["reply"])
        self.assertNotIn("29.972243", answer["reply"])
        self.assertIn("from 8 to 12", answer["reply"])
        self.assertEqual(answer["spec"], normalized(dict(flange, bolt_count=12)))
        self.assertEqual(flange["bolt_count"], 8)
        self._check_artifacts(answer)

    def test_mixed_edits_validate_both_halves_before_creating_a_folder(self):
        flange = dict(
            kind="flange",
            units="mm",
            diameter=120,
            thickness=8,
            bore_diameter=48,
            bolt_circle=94,
            bolt_count=8,
            hole_diameter=6,
        )
        with (
            patch.object(project, "generate", side_effect=AssertionError("Premature generation")),
            patch.object(transport, "call", side_effect=AssertionError("Unexpected client call")),
        ):
            for text in (
                "Use no holes, what is the minimum web between the bolt holes?",
                "Use 99 holes, what is the minimum web between the bolt holes?",
                "Use 12 holes, what is the volume if the thickness is doubled?",
                "Use 12 holes, what is the minimum web between the bolt holes? Use 10 holes.",
                "What is the web between the bolt holes? Use 12 holes.",
                "What is the minimum web between 12 holes?",
                "For a different flange, what is the web between the bolt holes?",
                "Use 12 holes and also move a face, what is the web between the bolt holes?",
                "Use 12 holes, what is the pitch circle diameter and what is the minimum web?",
                "Use 12 holes, what is the pitch circle diameter and the minimum web?",
                "Use 12 holes, what is the web between bolt holes in the previous revision?",
                "Use 12 holes, what clearance does a 5 mm pin have in a 7 mm mounting hole?",
                "Use 12 holes, would a 5 mm pin fit the center bore and the mounting holes?",
                "Use 12 holes, what is the web with sixteen holes?",
                "What clearance does a pin diameter of 5 in the mounting holes have?",
                "Make the diameter 122 mm, what is the volume?",
                "Flange Ø120 mm, 8 mm thick.",
            ):
                with self.subTest(text=text), self.assertRaises(schema.Invalid):
                    worker.result("local", text, flange)
        self.assertFalse(self.models.exists())

    def test_exact_catalog_requests_and_ids_reach_generation_with_the_full_spec(self):
        class AtGeneration(Exception):
            pass

        with (
            patch.object(project, "generate", side_effect=AtGeneration) as generate,
            patch.object(transport, "call", side_effect=AssertionError("Unexpected client call")),
        ):
            for record in library.examples():
                beta = record["build"].replace("In Create, build ", "Use QCAM Create. Create ", 1)
                for request in (record["build"], beta, "Build " + record["id"]):
                    with self.subTest(request=record["id"]):
                        generate.reset_mock()
                        with self.assertRaises(AtGeneration):
                            worker.result("local", request, dict(PLATE))
                        generate.assert_called_once_with(normalized(record["spec"]))
        self.assertFalse(self.models.exists())

    def test_supported_compound_edits_stay_local_and_free_form_retains_its_provider(self):
        flange = dict(
            kind="flange",
            units="mm",
            diameter=120,
            thickness=8,
            bore_diameter=48,
            bolt_circle=94,
            bolt_count=8,
            hole_diameter=6,
        )
        for provider in ("codex", "grok"):
            with patch.object(transport, "call", return_value=(None, "Review the drawing.")) as client:
                for text in ("Use 12 holes, what is the minimum web?", "Use 99 holes, what is the web?"):
                    with self.subTest(provider=provider, text=text), self.assertRaises(schema.Invalid):
                        worker.result(provider, text, flange)
                client.assert_not_called()
                free = "Review this spec as a supplier, then tell me what drawing callouts to check."
                self.assertEqual(
                    worker.result(provider, free, flange),
                    {"reply": "Review the drawing.", "advisory": True},
                )
                client.assert_called_once_with(provider, free, flange)

    def test_worker_cannot_bypass_a_feature_choice(self):
        from studio import language

        prior = language.parse("Build P08")
        with patch.object(project, "generate", side_effect=AssertionError("Unconfirmed replacement")):
            with self.assertRaisesRegex(schema.Invalid, "mounting holes"):
                worker.result(
                    "local", "Plate 126 × 70 × 8 mm with a centered 66 × 15 mm through slot.", prior
                )

    def test_local_measurement_and_rejections_write_no_files(self):
        with (
            patch.object(project, "generate", side_effect=AssertionError("Unexpected model creation")),
            patch.object(transport, "call", side_effect=AssertionError("Unexpected client call")),
        ):
            answer = worker.result("local", "What is the volume?", PLATE)
            self.assertEqual(answer, {"reply": "The nominal solid volume is 1800 mm³."})
            for provider, text, current in (
                ("local", "Make it bigger.", PLATE),
                ("local", "What is the volume?", None),
                ("local", BUILD, dict(PLATE, thickness=-1)),
                ("local", "\x00" + BUILD, PLATE),
                ("unknown", BUILD, PLATE),
            ):
                with self.subTest(provider=provider, text=text, current=current):
                    with self.assertRaises(schema.Invalid):
                        worker.result(provider, text, current)
        self.assertEqual(list(self.home.iterdir()), [])

    def test_worker_protocol_enforces_size_and_unique_envelope_keys(self):
        request = {"provider": "local", "text": "What is the volume?", "current": PLATE}
        data = json.dumps(request).encode("utf-8")
        self.assertEqual(
            self._invoke(data.ljust(16384, b" ")), {"reply": "The nominal solid volume is 1800 mm³."}
        )
        duplicate = b'{"provider":"local",' + data[1:]
        nested = data.replace(b'"thickness": 3', b'"thickness": 4, "thickness": 3')
        for rejected in (
            data.ljust(16385, b" "),
            duplicate,
            nested,
            {**request, "extra": True},
            b"malformed",
        ):
            with self.subTest(length=len(rejected)):
                error = self._invoke(rejected)
                self.assertEqual(set(error), {"error"})
                self.assertTrue(error["error"].strip())
                self.assertNotIn(str(self.root), error["error"])
        self.assertEqual(list(self.home.iterdir()), [])
        self.assertEqual(list(self.work.iterdir()), [])
        self.assertEqual(list(self.temp_dir.iterdir()), [])

    def test_both_provider_results_are_verified_against_the_local_request(self):
        for provider in ("codex", "grok"):
            with self.subTest(provider=provider):
                folder, _ = project.generate(PLATE, mode="portable")
                with patch.object(transport, "call", return_value=(folder, "Created the plate.")) as request:
                    reply = worker.result(provider, BUILD, None)
                request.assert_called_once_with(provider, BUILD, None)
                self.assertEqual(reply["folder"], folder.name)
                self.assertEqual(reply["reply"], "Created the plate.")
                self.assertEqual(reply["spec"], normalized(PLATE))
                self.assertEqual(self._check_artifacts(reply), folder)

    def test_understood_invalid_requests_never_fall_through_to_a_client(self):
        original = dict(
            kind="flange",
            units="mm",
            diameter=48,
            bolt_circle=36,
            bolt_count=4,
            hole_diameter=4,
            bore_diameter=24,
            thickness=6,
        )
        smaller, _ = project.generate(dict(original, bore_diameter=30), mode="portable")
        for provider in ("grok", "codex"):
            with patch.object(transport, "call", return_value=(smaller, "Bore changed.")) as client:
                for text in (
                    "Make the bore 1.25 in.",
                    "Make the bore 31.75 mm.",
                    "Make the bore 30.",
                    "Make the bore 5/0 in.",
                    "Use 22 holes.",
                    "Make a plate 20 x 12 x 0 mm.",
                    "Build F98.",
                    "Make the length 15 mm.",
                    "Set bore_diameter=38 units=mm",
                    "Make a flange Ø48 mm, 6 mm thick, with a Ø50 mm bore.",
                    "Make a plate 1 in x 50 mm x 8 mm.",
                    '{"kind":"flange"}',
                ):
                    with self.subTest(provider=provider, text=text), self.assertRaises(schema.Invalid):
                        worker.result(provider, text, original)
                client.assert_not_called()
                with self.assertRaises(transport.Unavailable):
                    worker.result(provider, "Make the bore 1 3/16 in.", original)
                client.assert_called_once()
        self.assertEqual(original["bore_diameter"], 24)

    def test_unparsed_model_requires_user_review(self):
        folder, _ = project.generate(PLATE, mode="portable")
        with patch.object(transport, "call", return_value=(folder, "Created a small flat sample.")):
            proposal = worker.result(
                "codex", "Please propose a small flat sample using the allowed shapes.", None
            )
            self.assertTrue(proposal["proposal"])
            self.assertFalse(worker.result("codex", BUILD, None)["proposal"])
            self.assertEqual(proposal["spec"], normalized(PLATE))

    def test_provider_mismatch_and_missing_result_leave_the_prior_part(self):
        prior, _ = project.generate(PLATE, mode="portable")
        before = {p.name: p.read_bytes() for p in prior.iterdir()}
        incorrect, _ = project.generate(dict(PLATE, thickness=7), mode="portable")
        text = "Make it 5 mm thick."
        with patch.object(transport, "call", return_value=(incorrect, "Created a new variation.")) as request:
            with self.assertRaisesRegex(transport.Unavailable, "dimensions differ"):
                worker.result("grok", text, PLATE)
        request.assert_called_once_with("grok", text, normalized(PLATE))
        with patch.object(transport, "call", return_value=(None, "No part was returned.")):
            with self.assertRaisesRegex(transport.Unavailable, "verify the new model"):
                worker.result("codex", text, PLATE)
        self.assertEqual({p.name: p.read_bytes() for p in prior.iterdir()}, before)

    def test_empty_provider_reply_identifies_local_summary(self):
        folder, _ = project.generate(PLATE, mode="portable")
        with patch.object(transport, "call", return_value=(folder, "")):
            output = worker.result("codex", BUILD, None)
        self.assertTrue(output["local_summary"])
        self.assertEqual(output["reply"], worker.local_caption(None, output["spec"]))

    def test_provider_advice_requires_no_verified_model(self):
        with (
            patch.object(transport, "call", return_value=(None, "Use dimensions from the drawing.")),
            patch.object(transport, "verify", side_effect=AssertionError("No candidate folder")),
        ):
            result = worker.result("grok", "What should I measure?", PLATE)
        self.assertEqual(result, {"reply": "Use dimensions from the drawing.", "advisory": True})
        self.assertEqual(list(self.home.iterdir()), [])

    def test_termination_handler_exits_with_cancellation_status(self):
        with self.assertRaises(SystemExit) as ended:
            worker.stop(signal.SIGTERM, None)
        self.assertEqual(ended.exception.code, 130)
        self.assertEqual(list(self.home.iterdir()), [])


if __name__ == "__main__":
    unittest.main()

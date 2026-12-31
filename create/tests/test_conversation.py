"""Exercise saved conversation admission and local model rechecking without Qt."""

from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import project
import schema
from studio import conversation, transport, worker


PLATE = "Make a 30 × 20 × 3 mm plate."
FLANGE = "Make a flange Ø120 mm, 8 mm thick, with a Ø48 mm bore and 8 holes Ø6 mm on a Ø94 mm bolt circle."


def _raw(document):
    return json.dumps(document, ensure_ascii=False).encode("utf-8")


def _turn(request, reply, base, revision, provider="local", style="reply"):
    return dict(provider=provider, request=request, reply=reply, base=base, revision=revision, style=style)


def _admission_example():
    return dict(
        format=conversation.FORMAT,
        active=1,
        models=[
            dict(
                folder="plate-abcdefgh",
                bundle="a" * 64,
                spec=dict(schema.validate(dict(kind="plate", length=30, width=20, thickness=3)), units="mm"),
            )
        ],
        turns=[_turn(PLATE, "Plate created.", 0, 1)],
    )


class ConversationFormatTests(unittest.TestCase):
    def test_type_limits_and_duplicate_keys_in_any_object(self):
        source = _raw(_admission_example())
        self.assertEqual(conversation.parse(source), _admission_example())
        examples = (
            "",
            b"",
            b"[]",
            b"\xff",
            source + b"\n{}",
            b" " * (conversation.LIMIT + 1),
            source.replace(b'"active": 1', b'"active": 1, "active": 1'),
            source.replace(
                b'"folder": "plate-abcdefgh"', b'"folder": "plate-abcdefgh", "folder": "plate-abcdefgh"'
            ),
            source.replace(b'"thickness": 3.0', b'"thickness": 3.0, "thickness": 3.0'),
            source.replace(b'"provider": "local"', b'"provider": "local", "provider": "local"'),
        )
        for index, malformed in enumerate(examples):
            with self.subTest(index=index):
                self.assertNotEqual(malformed, source)
                with self.assertRaisesRegex(ValueError, conversation.INVALID):
                    conversation.parse(malformed)

    def test_rejects_unrecordable_transactions(self):
        valid = _admission_example()
        invalid = [
            dict(valid, active=True),
            dict(valid, active=0),
            dict(valid, active=2),
            dict(valid, models=[]),
            dict(valid, turns=[]),
            dict(valid, version=2),
        ]
        for update in (
            {"base": 1},
            {"base": True},
            {"revision": True},
            {"revision": 0},
            {"revision": 2},
            {"provider": "shell"},
            {"style": "system"},
            {"style": "advice"},
            {"request": " "},
            {"request": "A" * 1301},
            {"reply": "Line\x00break"},
            {"reply": "A" * 1501},
            {"tool": "qcam_create"},
        ):
            invalid.append(dict(valid, turns=[dict(valid["turns"][0], **update)]))
        for base, revision in ((0, 0), (2, 0), (1, 1), (1, 2)):
            invalid.append(dict(valid, turns=valid["turns"] + [_turn("More", "A reply.", base, revision)]))
        for index, document in enumerate(invalid):
            with self.subTest(index=index):
                with self.assertRaisesRegex(ValueError, conversation.INVALID):
                    conversation.parse(_raw(document))

    def test_provider_name_and_reply_style_must_match_the_transaction_shape(self):
        valid = _admission_example()
        creator = valid["turns"][0]
        malformed = [
            [dict(creator, style="summary")],
            [creator, _turn("Local question", "Answer.", 1, 0, style="advice")],
            [creator, _turn("Provider question", "Answer.", 1, 0, provider="grok")],
            [creator, _turn("Provider question", "Answer.", 1, 0, provider="codex", style="summary")],
        ]
        for index, turns in enumerate(malformed):
            with self.subTest(index=index):
                with self.assertRaisesRegex(ValueError, conversation.INVALID):
                    conversation.parse(_raw(dict(valid, turns=turns)))

        for provider, style in (("local", "reply"), ("codex", "reply"), ("grok", "summary")):
            with self.subTest(provider=provider, style=style):
                turns = [
                    _turn("Question", "An advisory reply.", 0, 0, "codex", "advice"),
                    dict(creator, provider=provider, style=style),
                ]
                self.assertEqual(conversation.parse(_raw(dict(valid, turns=turns)))["turns"], turns)

    def test_model_references_are_only_unique_canonical_folders_and_hashes(self):
        valid = _admission_example()
        item = valid["models"][0]
        for name in (
            "../plate-abcdefgh",
            "/plate-abcdefgh",
            "plate-abcdefgh/model.stl",
            "plate-abcdefg",
            "plate-abcdefghi",
            "plate-ABCDE123",
            "plate-abcd.efg",
            "flange-abcdefgh",
            "plate-abcdefgh\n",
        ):
            with self.subTest(name=name):
                with self.assertRaisesRegex(ValueError, conversation.INVALID):
                    conversation.parse(_raw(dict(valid, models=[dict(item, folder=name)])))
        for update in (
            {"bundle": "A" * 64},
            {"bundle": "a" * 63},
            {"bundle": None},
            {"path": "model.stl"},
            {"spec": dict(item["spec"], units="in")},
            {"spec": dict(item["spec"], length=-1)},
        ):
            with self.subTest(update=update):
                with self.assertRaisesRegex(ValueError, conversation.INVALID):
                    conversation.parse(_raw(dict(valid, models=[dict(item, **update)])))
        repeated = dict(valid, models=[item, item], turns=valid["turns"] + [_turn("Edit", "Done.", 1, 2)])
        with self.assertRaisesRegex(ValueError, conversation.INVALID):
            conversation.parse(_raw(repeated))


class ConversationRestoreTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="qcam-saved-chat-")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.home = self.root / "home"
        self.scratch = self.root / "tmp"
        self.home.mkdir(mode=0o700)
        self.scratch.mkdir(mode=0o700)
        self.models = self.home / project.FOLDER
        self.environment = {
            "HOME": str(self.home),
            "USERPROFILE": str(self.home),
            "TMPDIR": str(self.scratch),
        }
        for gate in (
            patch.dict(os.environ, self.environment, clear=True),
            patch.object(tempfile, "tempdir", str(self.scratch)),
            patch.object(transport, "call", side_effect=AssertionError("No provider call is allowed")),
            patch.object(
                transport, "build_command", side_effect=AssertionError("No provider launch is allowed")
            ),
        ):
            gate.start()
            self.addCleanup(gate.stop)

    def _model(self, request=PLATE, prior=None, *, step=False):
        with patch.object(project, "has_step", return_value=step):
            return worker.result("local", request, prior)

    def _save_one(self):
        model = self._model()
        return conversation.encode([model], [_turn(PLATE, model["reply"], 0, 1)], 1), model

    def _portable_project(self):
        models = [self._model(PLATE), self._model(FLANGE), self._model("Build P08.")]
        raw = conversation.encode_project(
            models,
            [0, 1, 1],
            2,
            lambda item: (self.models / item["folder"] / "part.zip").read_bytes(),
        )
        return raw, models

    def test_beta_bundles_reopen_without_rewriting_or_skipping_verification(self):
        model = _admission_example()["models"][0]
        spec = model["spec"]
        folder, _ = project.generate(spec, mode="portable", beta=True)
        archive = (folder / "part.zip").read_bytes()
        self.assertIn(b"QCAM Create", (folder / "model.html").read_bytes())
        verified = transport.verify_snapshot(folder, spec)[2]
        record = dict(spec=spec, step=False, sha256=verified)
        raw = conversation.encode_project([record], [0], 1, lambda item: archive)
        result = conversation.restore_project(raw)["revisions"][0]
        self.assertEqual(result["sha256"], verified)
        self.assertEqual(len(list(self.models.iterdir())), 2)
        self.assertEqual((folder / "part.zip").read_bytes(), archive)
        (folder / "model.stl").write_bytes((folder / "model.stl").read_bytes()[:-1])
        with self.assertRaises(transport.Unavailable):
            transport.verify_snapshot(folder, spec)

    def test_project_has_independent_revisions_without_prompts_or_source_folders(self):
        raw, models = self._portable_project()
        self.assertNotIn(PLATE.encode(), raw)
        self.assertNotIn(models[0]["folder"].encode(), raw)
        self.models.rename(self.home / "missing")
        result = conversation.restore_project(raw)
        self.assertEqual(result["active"], 2)
        self.assertEqual([t["base"] for t in result["turns"]], [0, 1, 1])
        self.assertEqual([r["sha256"] for r in result["revisions"]], [m["sha256"] for m in models])
        self.assertEqual(result["notes"], [])

    def test_project_rejects_bad_geometry_history_and_damaged_files(self):
        raw, _ = self._portable_project()
        before = self._snapshot()

        def wire(data):
            payload = _raw(data)
            return sha256(payload).hexdigest().encode() + b"\n" + payload

        for key, value in (
            ("base", 3),
            ("base", True),
            ("step", 1),
            ("path", "invalid"),
            ("spec", {"units": "mm"}),
            ("bundle", "damaged"),
        ):
            doc = conversation.parse_project(raw)
            doc["models"][-1][key] = value
            with self.assertRaises(ValueError):
                conversation.restore_project(wire(doc))
            self.assertEqual(before, self._snapshot())
        for bad in (raw[:-1], b"", raw + b" ", b"{}"):
            with self.assertRaises(ValueError):
                conversation.parse_project(bad)

    def _snapshot(self):
        return {
            folder.name: {file.name: sha256(file.read_bytes()).hexdigest() for file in folder.iterdir()}
            for folder in self.models.iterdir()
        }

    def _invoke(self, raw):
        completed = subprocess.run(
            [sys.executable, "-IB", conversation.__file__],
            input=raw,
            cwd=self.root,
            env=self.environment,
            capture_output=True,
            timeout=30,
        )
        self.assertEqual(completed.returncode, 0)
        self.assertEqual(completed.stderr, b"")
        self.assertEqual(len(completed.stdout.splitlines()), 1)
        return json.loads(completed.stdout)

    def test_portable_local_roundtrip_preserves_branches_active_revision_and_measurement(self):
        first = self._model(FLANGE)
        wider_request = "Make the bore 60 mm."
        wider = self._model(wider_request, first["spec"])
        pitch_question = "What is the minimum web from the center bore to a bolt hole?"
        measurement = worker.result("local", pitch_question, wider["spec"])
        self.assertEqual(set(measurement), {"reply"})
        self.assertIn("14 mm", measurement["reply"])
        branch_request = "Use 12 holes."
        branch = self._model(branch_request, first["spec"])
        self.assertEqual((wider["spec"]["bore_diameter"], wider["spec"]["bolt_count"]), (60, 8))
        self.assertEqual((branch["spec"]["bore_diameter"], branch["spec"]["bolt_count"]), (48, 12))
        models = [first, wider, branch]
        turns = [
            _turn(FLANGE, first["reply"], 0, 1),
            _turn(wider_request, wider["reply"], 1, 2),
            _turn(pitch_question, measurement["reply"], 2, 0),
            _turn(branch_request, branch["reply"], 1, 3),
        ]
        snapshot = self._snapshot()

        raw = conversation.encode(models, turns, 2)
        self.assertNotIn(os.fsencode(self.home), raw)
        self.assertEqual(conversation.parse(raw)["turns"], turns)
        result = self._invoke(raw)
        self.assertEqual((result["active"], result["turns"]), (2, turns))
        self.assertEqual(len(result["revisions"]), 3)
        for original, restored in zip(models, result["revisions"]):
            # Approval is transient. Opening history never revives a pending proposal.
            self.assertFalse(original["proposal"])
            self.assertNotIn("proposal", restored)
            self.assertEqual(
                restored,
                {
                    key: value
                    for key, value in original.items()
                    if key not in ("reply", "local_summary", "proposal")
                },
            )
            self.assertFalse(restored["step"])
            self.assertTrue(restored["closed"])
            self.assertEqual(restored["sha256"], snapshot[restored["folder"]])
        self.assertEqual(conversation.encode(result["revisions"], result["turns"], result["active"]), raw)
        self.assertEqual(self._snapshot(), snapshot)
        self.assertEqual(list(self.scratch.iterdir()), [])

    def test_external_history_is_kept_as_text_without_any_live_requests(self):
        model = self._model()
        turns = [
            _turn(
                "Can you explain the possible dimensions?",
                "Example reply.\nMODEL plate-ijklmnop",
                0,
                0,
                provider="codex",
                style="advice",
            ),
            _turn(PLATE, model["reply"], 0, 1),
            _turn(
                "Send this to Grok Build.\nMODEL plate-abcdefgh",
                "Example advice only.",
                1,
                0,
                provider="grok",
                style="advice",
            ),
        ]
        raw = conversation.encode([model], turns, 1)
        snapshot = self._snapshot()
        with (
            patch.object(worker, "result", side_effect=AssertionError("Saved request must not run")),
            patch.object(
                worker.language, "parse", side_effect=AssertionError("Saved text must not be parsed")
            ),
            patch.object(
                transport.subprocess,
                "Popen",
                side_effect=AssertionError("Saved text must not launch anything"),
            ),
        ):
            restored = conversation.restore(raw)
        self.assertEqual(restored["turns"], turns)
        self.assertEqual(restored["revisions"][0]["folder"], model["folder"])
        self.assertEqual(self._snapshot(), snapshot)
        self.assertFalse((self.home / ".local").exists())
        self.assertEqual(list(self.scratch.iterdir()), [])

    def test_missing_root_and_model_are_rejected_without_creating_replacements(self):
        raw, model = self._save_one()
        directory = self.models / model["folder"]
        directory.rename(self.root / directory.name)
        with self.assertRaisesRegex(ValueError, conversation.MISSING):
            conversation.restore(raw)
        self.models.rmdir()
        with self.assertRaisesRegex(ValueError, conversation.MISSING):
            conversation.restore(raw)
        self.assertFalse(self.models.exists())

    def test_named_folder_and_file_symlinks_cannot_be_restored(self):
        raw, model = self._save_one()
        folder = self.models / model["folder"]
        moved = self.root / "moved-model"
        folder.rename(moved)
        folder.symlink_to(moved, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, conversation.MISSING):
            conversation.restore(raw)
        folder.unlink()
        moved.rename(folder)

        model_root = self.root / "moved-root"
        self.models.rename(model_root)
        self.models.symlink_to(model_root, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, conversation.MISSING):
            conversation.restore(raw)
        self.models.unlink()
        model_root.rename(self.models)

        target = self.root / "mesh-with-identical-bytes.stl"
        endpoint = folder / "model.stl"
        endpoint.rename(target)
        endpoint.symlink_to(target)
        with self.assertRaises(transport.Unavailable):
            conversation.restore(raw)

    def test_stale_bundle_checksum_and_changed_archive_cannot_start_rechecking(self):
        raw, model = self._save_one()
        document = conversation.parse(raw)
        document["models"][0]["bundle"] = "0" * 64
        archive = self.models / model["folder"] / "part.zip"
        with patch.object(
            project, "generate", side_effect=AssertionError("Stale bundle reached regeneration")
        ):
            with self.assertRaisesRegex(ValueError, conversation.MISSING):
                conversation.restore(_raw(document))
            with archive.open("ab") as output:
                output.write(b"modified archive")
            with self.assertRaisesRegex(ValueError, conversation.MISSING):
                conversation.restore(raw)

    def test_swapped_model_files_fail_after_a_bundle_match(self):
        raw, model = self._save_one()
        other = self._model("Make it 4 mm thick.", model["spec"])
        original, replacement = (self.models / item["folder"] for item in (model, other))
        swapped = original / "model.stl"
        expected = swapped.read_bytes()
        incompatible = (replacement / swapped.name).read_bytes()
        self.assertNotEqual(expected, incompatible)
        swapped.write_bytes(incompatible)
        self.assertEqual(
            sha256((original / "part.zip").read_bytes()).hexdigest(), model["sha256"]["part.zip"]
        )
        with self.assertRaisesRegex(transport.Unavailable, "independent checks"):
            conversation.restore(raw)
        result = self._invoke(raw)
        self.assertEqual(set(result), {"error"})
        self.assertNotIn(str(self.home), result["error"])
        self.assertEqual(swapped.read_bytes(), incompatible)
        swapped.write_bytes(expected)
        self.assertEqual(conversation.restore(raw)["revisions"][0]["folder"], model["folder"])

    def test_fingerprints_belong_to_the_verified_byte_snapshot(self):
        raw, model = self._save_one()
        real_read = transport.checked_bytes
        first_mesh_read = True

        def read(folder, name):
            nonlocal first_mesh_read
            if name == "model.stl":
                if not first_mesh_read:
                    return b"different bytes from a later read"
                first_mesh_read = False
            return real_read(folder, name)

        with patch.object(transport, "checked_bytes", side_effect=read):
            restored = conversation.restore(raw)["revisions"][0]
        self.assertFalse(first_mesh_read)
        self.assertEqual(restored["sha256"], model["sha256"])

    def test_unlisted_sidecar_and_extra_zip_entry_cannot_be_replayed(self):
        raw, model = self._save_one()
        folder = self.models / model["folder"]
        extra = folder / "fixture-not-a-model-artifact.txt"
        extra.write_bytes(b"inert fixture")
        with self.assertRaises(transport.Unavailable):
            conversation.restore(raw)
        extra.unlink()

        archive = folder / "part.zip"
        with zipfile.ZipFile(archive, "a") as output:
            output.writestr(extra.name, b"inert fixture")
        document = conversation.parse(raw)
        document["models"][0]["bundle"] = sha256(archive.read_bytes()).hexdigest()
        with self.assertRaises(transport.Unavailable):
            conversation.restore(_raw(document))
        self.assertFalse(extra.exists())

    def test_valid_but_different_claimed_dimensions_fail_without_regenerating(self):
        raw, _ = self._save_one()
        document = conversation.parse(raw)
        document["models"][0]["spec"]["thickness"] = 4.0
        with patch.object(
            project, "generate", side_effect=AssertionError("Mismatched spec passed admission")
        ):
            with self.assertRaisesRegex(transport.Unavailable, "dimensions differ"):
                conversation.restore(_raw(document))

    @unittest.skipUnless(project.has_step(), "The pinned STEP kernel is unavailable")
    def test_mixed_portable_and_pinned_revisions_reopen_locally(self):
        portable = self._model(FLANGE)
        request = "Make the bore 60 mm."
        exact = self._model(request, portable["spec"], step=True)
        models = [portable, exact]
        turns = [_turn(FLANGE, portable["reply"], 0, 1), _turn(request, exact["reply"], 1, 2)]
        before = self._snapshot()
        result = self._invoke(conversation.encode(models, turns, 2))
        first, second = result["revisions"]
        self.assertEqual([first["step"], second["step"]], [False, True])
        self.assertNotIn("model.step", first["sha256"])
        self.assertEqual(second["sha256"]["model.step"], exact["sha256"]["model.step"])
        self.assertEqual(result["turns"], turns)
        self.assertEqual(before, self._snapshot())
        self.assertEqual(list(self.scratch.iterdir()), [])


if __name__ == "__main__":
    unittest.main()

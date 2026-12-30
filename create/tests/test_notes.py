"""A review note stays local to one verified conversation revision."""

import json
import unittest

import schema
from studio import conversation as chat


class NoteTests(unittest.TestCase):
    def setUp(self):
        self.models = []
        self.turns = []
        for n in range(2):
            self.models.append(
                dict(
                    folder="plate-" + ("ab"[n] * 8),
                    spec=dict(
                        schema.validate(dict(kind="plate", length=30 + n, width=20, thickness=3)), units="mm"
                    ),
                    sha256={"part.zip": str(n) * 64},
                )
            )
            self.turns.append(
                dict(
                    request="Make a plate.",
                    reply="Plate.",
                    provider="local",
                    style="reply",
                    base=n,
                    revision=n + 1,
                )
            )
        self.note = dict(
            revision=1,
            bundle="0" * 64,
            type="Decision",
            text="Leave end stock",
            reason="Check the drawing.\nUse the approved reference.",
        )

    def test_round_trip_mixed_revisions(self):
        second = dict(
            self.note, revision=2, bundle="1" * 64, type="Open question", text="Which edge?", reason=""
        )
        notes = [second, self.note]
        result = chat.parse(chat.encode(self.models, self.turns, 2, notes))
        self.assertEqual(result["format"], chat.NOTED_FORMAT)
        self.assertEqual(result["notes"], notes)
        self.assertEqual(result["turns"], self.turns)
        self.assertNotIn("notes", result["models"][0])

    def test_no_notes_write_original_format(self):
        existing = chat.encode(self.models, self.turns, 1)
        self.assertEqual(existing, chat.encode(self.models, self.turns, 1, []))
        self.assertEqual(chat.parse(existing)["format"], chat.FORMAT)
        self.assertNotIn("notes", chat.parse(existing))

    def test_limits_and_binding(self):
        note = dict(self.note, type="Observation", text="Ø" * 180, reason="b" * 1000)
        self.assertEqual(chat.parse(chat.encode(self.models, self.turns, 1, [note]))["notes"], [note])
        for change in (
            {"revision": 2},
            {"revision": 0},
            {"revision": True},
            {"revision": 3},
            {"text": "short\ncut"},
            {"reason": "\x00"},
            {"text": " "},
            {"text": "t" * 181},
            {"reason": "b" * 1001},
            {"bundle": "1" * 64},
            {"type": "Approved"},
            {"path": "other"},
        ):
            with self.subTest(fields=list(change)), self.assertRaises(ValueError):
                chat.encode(self.models, self.turns, 1, [dict(self.note, **change)])
        with self.assertRaises(ValueError):
            chat.encode(self.models, self.turns, 1, [self.note] * 2)

    def test_read_rejects_malformed_or_unsupported_notes(self):
        doc = chat.parse(chat.encode(self.models, self.turns, 1, [self.note]))
        for d in (
            dict(doc, format=chat.FORMAT),
            dict(doc, notes={}),
            dict(doc, notes=[self.note] * 2),
            dict(doc, notes=[dict(self.note, revision=2)]),
            dict(doc, notes=[dict(self.note, reason="x" * 1001)]),
        ):
            with self.subTest(fields=list(d)), self.assertRaises(ValueError):
                chat.parse(json.dumps(d).encode())

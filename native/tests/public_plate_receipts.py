"""Keep old bore and plate counts reproducible while the live CAM study uses all eligible slots."""
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import runpy
import sys
from threading import Event
import unittest

ROOT = Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT / "launch.py"))["verify"]()
sys.path.insert(0, str(ROOT))

from qcam_core import bore_revision as rev, plate_edit, plate_history, plate_project, setup_project
from qcam_core.cutter_library import load_cutters
from qcam_core.simulation import simulate
from tests.public_cutters import FILES
from tests.public_stock import PLATES


class ReceiptCounts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.reader = Path(os.environ["QCAM_READER_PYTHON"])
        cls.plate = setup_project.import_step(source, cls.reader, Event())
        assert cls.plate.key == PLATES[1][0]
        assert cls.plate.raw == source.read_bytes()
        cls.library = load_cutters(folder / "Langmuir.json")
        assert cls.library.sha256 == FILES["Langmuir.json"][0]
        cls.study = simulate(cls.plate, cls.library)
        i, = (i for i, c in enumerate(cls.study.choices)
              if c.hole.kind == "Through hole" and abs(c.hole.diameter - 14) < 1e-6)
        cls.child, cls.revised, _, cls.live = plate_edit.rebuild(
            cls.plate, cls.study, i, 15, cls.reader, Event())
        # The original and the changed plate each have 9 circular openings
        # and 12 slots. No flat cutter in this exact library matches width 4.
        cls.legacy = dict(cls.live, original_covered=9, revised_covered=9)

    @classmethod
    def tearDownClass(cls):
        assert source.read_bytes() == cls.plate.raw
        assert sha256((folder / "Langmuir.json").read_bytes()).hexdigest() == cls.library.sha256

    def test_exact_archive_and_live_contracts(self):
        live = deepcopy(self.live)
        self.assertEqual([live[k] for k in ("original_covered", "revised_covered")], [21, 21])
        for result in (self.study, self.revised):
            self.assertEqual(sum(c.hole.kind == "Through hole" for c in result.choices), 9)
            self.assertEqual(sum(c.slot and c.slot_offset_mm is not None for c in result.choices), 12)
            self.assertEqual(rev.archived_coverage(result), 9)
        self.assertEqual(rev.archive_receipt(live, self.study, self.revised), self.legacy)
        self.assertEqual(live, self.live)
        # JSON decoding changes vector tuples into lists. Identity remains canonical.
        decoded = json.loads(json.dumps(live))
        for receipt in (self.legacy, live):
            saved = rev.create(receipt)
            for record in (saved, rev.undo(saved)):
                text = rev.dumps(record)
                self.assertEqual(rev.reopen(text, decoded, self.study, self.revised), record)
                self.assertEqual(rev.loads(text, receipt), record)
        with self.assertRaises(ValueError):
            rev.loads(rev.dumps(rev.create(self.legacy)), live)

    def test_portable_revision_recomputes_live(self):
        record = rev.undo(rev.create(self.legacy))
        package = plate_project.pack(self.plate, record)
        read = plate_project.restore(package, self.library, self.reader, Event())
        self.assertEqual((read.study.simulated, read.result[1].simulated), (21, 21))
        self.assertEqual(read.result[0].raw, self.child.raw)
        self.assertEqual(plate_project.pack(read.source, read.record), package)
        state = plate_history.History.begin(self.plate, self.study).current
        self.assertEqual((state.study.simulated, state.receipt()["covered"]), (21, 9))

    def test_mixed_or_forged_evidence_rejected(self):
        for a, b in ((9, 21), (21, 9), (8, 8), (20, 20)):
            altered = dict(self.live, original_covered=a, revised_covered=b)
            text = rev.dumps(rev.create(altered))
            with self.subTest(a=a, b=b), self.assertRaises(ValueError):
                rev.reopen(text, self.live, self.study, self.revised)
            with self.assertRaises(ValueError):
                rev.archive_receipt(altered, self.study, self.revised)
        moved = deepcopy(self.live)
        for key in ("original", "revised"):
            xyz = list(moved[key]["center_mm"])
            xyz[1] += 1.
            moved[key]["center_mm"] = xyz
        foreign = rev.dumps(rev.create(moved))
        with self.assertRaises(ValueError):
            rev.reopen(foreign, moved, self.study, self.revised)
        with self.assertRaises(ValueError):
            rev.archive_receipt(self.live, self.revised, self.study)
        wrong = simulate(self.plate, load_cutters(folder / "Carbide3D.json"))
        with self.assertRaises(ValueError):
            rev.archive_receipt(self.live, wrong, self.revised)
        with self.assertRaises(ValueError):
            rev.archive_receipt(dict(self.live, original_covered=True), self.study, self.revised)


if __name__ == "__main__":
    source, folder = (Path(x).resolve() for x in sys.argv[1:])
    unittest.main(argv=[sys.argv[0]], verbosity=2)

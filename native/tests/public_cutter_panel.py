"""Check native cutter evidence against pinned public STEP and Fusion exports."""
import argparse
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import runpy
import sys
from threading import Event
import unittest

ROOT = Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT / "launch.py"))["verify"]()
sys.path.insert(0, str(ROOT))

from PySide6.QtTest import QTest
from qcam_core import fixture_check, motion
from qcam_core.cutter_library import _cutter, load_cutters
from qcam_core.setup_project import import_step
from qcam_core.simulation import excluded, simulate
from qcam_native.cutter_panel import CutterDialog
from qcam_native.qt_compat import Qt, QtCore as C, QtWidgets as W
from qcam_native.setup_widgets import STYLE
from qcam_native.simulation import STEPS
from qcam_native.workspace import MainWindow


PLATE = "7d339d45bc1b8324045a3fe8a59feb29a4a74ea79a6fd9fe31d2c618ea7a1911"
DRAWER = "eb2ca0dc954416e628931b09fa0285e4f8809c49c0dbc8bc5962b475bee597bf"
LANGMUIR = "e274c7d1fac0a85a24e32aea6fab750747299b5451f578f478c2f5133a6f8b4c"
COPENHAGEN = "dd4aa45bdd576dd5026334f9a27d2fd197107aadc14aaea92fb8551e8d8aa473"
CARBIDE = "fa2c6aec2d7214a212b0a53800e133640a229f97aea6bc014d1b118abc8cc3ac"
TIED = {
    "00834841-8080-46c7-86dd-739d815cc377",
    "221f3b9b-e4dd-49ae-bc5a-d0ded04c39e7",
    "4f3049aa-861d-4199-bf74-56ae2d19eb02",
    "863b9f90-b7c6-4a1d-98f8-58147547ff86",
    "b787d814-d8f4-4a88-aeac-dd2ca58bffe1",
}
ASSIGNED = "a624bd8c-f294-43bc-ab68-43f004b2a5b6"


def pinned(path, digest):
    data = path.read_bytes()
    if sha256(data).hexdigest() != digest:
        raise ValueError(f"Unexpected revision of {path.name}.")
    return data


class CutterEvidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.reader = Path(os.environ["QCAM_READER_PYTHON"])
        cls.app = W.QApplication([])
        cls.app.setStyleSheet(STYLE)
        cls.langmuir_path = args.libraries / "Langmuir.json"
        cls.raw = json.loads(pinned(cls.langmuir_path, LANGMUIR))["data"]
        cls.langmuir = load_cutters(cls.langmuir_path)
        path = args.libraries / "Copenhagen.tools"
        pinned(path, COPENHAGEN)
        cls.copenhagen = load_cutters(path)
        if (cls.langmuir.sha256, cls.copenhagen.sha256) != (LANGMUIR, COPENHAGEN):
            raise ValueError("Library changed during import.")
        drawer = args.fixtures / "Voltavox.step"
        for name, path, digest in (("plate", args.plate, PLATE), ("drawer", drawer, DRAWER)):
            pinned(path, digest)
            body = import_step(path, cls.reader, Event())
            if body.key != "step:" + digest:
                raise ValueError(f"Reader imported the wrong bytes for {path.name}.")
            setattr(cls, name, body)

    def dialog(self, study, index, size=(900, 550)):
        dialog = CutterDialog(study, index)
        self.addCleanup(dialog.close)
        dialog.resize(*size)
        dialog.show()
        self.app.processEvents()
        self.assertEqual((dialog.width(), dialog.height()), size)
        self.assertEqual(dialog.table.rowCount(), len(study.library.rows))
        self.assertEqual(dialog.table.editTriggers(), W.QAbstractItemView.NoEditTriggers)
        self.assertTrue(dialog.detail.isReadOnly())
        for widget in (dialog.table, dialog.detail, dialog.summary):
            self.assertTrue(widget.isVisible())
            self.assertTrue(dialog.rect().contains(widget.mapTo(dialog, widget.rect().bottomRight())))
        rows = {dialog.table.item(i, 0).data(Qt.UserRole): i
                for i in range(dialog.table.rowCount())}
        self.assertEqual(set(rows), {tool.guid for tool in study.library.rows})
        disk = study.choices[index].disk
        if disk:
            self.assertEqual(dialog.table.currentRow(), rows[disk.guid])
            self.assertIn(disk.guid, dialog.summary.text())
        return dialog, rows

    def assert_holder(self, dialog, tool, holder):
        detail = dialog.detail.toPlainText()
        self.assertTrue(dialog.profile.isVisible())
        self.assertEqual(dialog.profile.segments, tool.segments)
        self.assertFalse(dialog.profile.grab().isNull())
        self.assertIn(tool.guid, detail)
        self.assertIn(holder["description"], detail)
        self.assertIn("mm", detail)
        factor = {"inches": 25.4, "millimeters": 1}[holder["unit"]]
        lines = detail.splitlines()
        for segment in holder["segments"]:
            values = [f"{segment[key] * factor:g}" for key in
                      ("height", "lower-diameter", "upper-diameter")]
            fields = [r"(?<![\d.])" + re.escape(value) + r"(?![\d.])" for value in values]
            match = next((i for i, line in enumerate(lines)
                          if re.search(r".*?".join(fields), line)), None)
            self.assertIsNotNone(match, f"Missing segment {values!r} in {detail!r}")
            lines = lines[match + 1:]

    def assert_status(self, dialog, row, value):
        items = [dialog.table.item(row, col) for col in range(dialog.table.columnCount())]
        self.assertTrue(any(item and value in item.text() for item in items), value)

    def test_each_embedded_holder_on_partial_drawer_coverage(self):
        self.assertEqual(len(self.langmuir.eligible), 4)
        for tool in self.langmuir.eligible:
            with self.subTest(guid=tool.guid):
                study = simulate(self.drawer, replace(self.langmuir, rows=(tool,)))
                choice, = study.choices
                self.assertIsNone(choice.tool)
                self.assertEqual(choice.preview, tool)
                self.assertGreater(choice.residual, 0)
                dialog, rows = self.dialog(study, 0)
                self.assertIn("Partial", dialog.summary.text())
                self.assert_status(dialog, rows[tool.guid], "Partial")
                self.assert_holder(dialog, tool, self.raw[tool.row - 1]["holder"])
                dialog.close()

    def test_ties_keyboard_and_coverage_keep_automatic_assignment(self):
        study = simulate(self.plate, self.copenhagen)
        indices = [i for i, choice in enumerate(study.choices) if choice.ties == len(TIED)]
        self.assertEqual(len(study.choices), 69)
        self.assertEqual(len(indices), 64)
        index = indices[0]
        winner = study.choices[index].disk
        self.assertEqual(winner.guid, min(TIED))
        for size in ((900, 550), (1180, 720)):
            with self.subTest(size=size):
                dialog, rows = self.dialog(study, index, size)
                summary = dialog.summary.text()
                self.assertIn("Full", summary)
                self.assertIn("No holder declared.", dialog.detail.toPlainText())
                self.assertRegex(summary, r"(?i)(?:5\s+tie|ties\D*5\b|5\s+tied)")
                self.assert_status(dialog, rows[winner.guid], "Selected")
                for guid in TIED - {winner.guid}:
                    self.assert_status(dialog, rows[guid], "Tied")
                dialog.table.setFocus()
                key = Qt.Key_Up if dialog.table.currentRow() else Qt.Key_Down
                QTest.keyClick(dialog.table, key)
                self.assertNotEqual(dialog.table.currentRow(), rows[winner.guid])
                current = dialog.table.item(dialog.table.currentRow(), 0).data(Qt.UserRole)
                detail = dialog.detail.toPlainText()
                self.assertIn(current, detail)
                self.assertNotIn(winner.guid, detail)
                self.assertEqual(dialog.summary.text(), summary)
                self.assertEqual(study.choices[index].disk, winner)
                QTest.keyClick(dialog, Qt.Key_Escape)
                self.assertFalse(dialog.isVisible())

    def test_unresolved_and_stale_choice(self):
        # The offset sweep now covers all 40 long-plate slots in Langmuir.
        # Preserve the unassigned case with the five 14 mm bores in Carbide3D.
        complete = simulate(self.plate, self.langmuir)
        self.assertEqual(complete.simulated, 69)
        self.assertEqual(sum(c.slot_offset_mm is not None for c in complete.choices), 40)
        path = args.libraries / "Carbide3D.json"
        pinned(path, CARBIDE)
        library = load_cutters(path, expected_sha256=CARBIDE)
        study = simulate(self.plate, library)
        missing = [i for i, choice in enumerate(study.choices) if choice.disk is None]
        self.assertEqual(missing, list(range(5)))
        self.assertTrue(all(c.hole.kind == "Through hole" and abs(c.hole.diameter - 14.) < 1e-7
                            for c in study.choices[:5]))
        index = missing[0]
        dialog, rows = self.dialog(study, index)
        choice = study.choices[index]
        self.assertIn(choice.reason, dialog.summary.text())
        for tool in library.rows:
            reason = excluded(choice.hole, tool)
            self.assertTrue(reason)
            self.assert_status(dialog, rows[tool.guid], reason)
        with self.assertRaises(ValueError):
            CutterDialog(study, -1)
        with self.assertRaisesRegex(ValueError, "disagrees"):
            CutterDialog(replace(study, library=self.copenhagen), index)

    def test_malformed_assigned_holder_blocks_motion_without_substitution(self):
        study = simulate(self.plate, self.langmuir)
        indices = [i for i, choice in enumerate(study.choices)
                   if choice.tool and choice.tool.guid == ASSIGNED]
        self.assertEqual(len(indices), 5)
        index = indices[0]
        choice = study.choices[index]
        winner = choice.tool
        alternatives = [tool for tool in self.langmuir.eligible
                        if tool != winner and tool.segments and not excluded(choice.hole, tool)]
        self.assertTrue(alternatives)
        self.assertTrue(any(tool.holder_name == winner.holder_name for tool in alternatives))
        placement = fixture_check.source_offset(self.plate, self.drawer)
        query = json.loads(motion.query(self.plate, self.drawer, placement, study,
                                        index, None, "Z", (0, 0)))
        self.assertEqual(query["tool"], ASSIGNED)
        self.assertEqual(query["segments"], [list(segment) for segment in winner.segments])

        malformed = deepcopy(self.raw[winner.row - 1])
        malformed["holder"]["segments"][0]["height"] = 0
        broken = _cutter(winner.row, malformed)
        library = replace(self.langmuir, rows=tuple(
            broken if tool.guid == ASSIGNED else tool for tool in self.langmuir.rows))
        changed = simulate(self.plate, library)
        self.assertEqual(changed.choices[index], replace(choice, tool=broken))
        self.assertFalse(broken.segments)
        dialog, rows = self.dialog(changed, index)
        self.assertIn("Full", dialog.summary.text())
        self.assert_status(dialog, rows[ASSIGNED], "Selected")
        detail = dialog.detail.toPlainText()
        self.assertIn(ASSIGNED, detail)
        self.assertIn("Invalid height.", detail)
        self.assertFalse(dialog.profile.isVisible())
        self.assertNotIn(winner.holder_name, detail)
        self.assertNotIn("33.7312", detail)
        alternate = alternatives[0]
        summary = dialog.summary.text()
        dialog.table.setCurrentCell(rows[alternate.guid], 0)
        self.assert_holder(dialog, alternate, self.raw[alternate.row - 1]["holder"])
        self.assertEqual(dialog.summary.text(), summary)
        self.assertIn("Invalid height.", summary)
        with self.assertRaisesRegex(ValueError, r"^Invalid height\.$"):
            motion.query(self.plate, self.drawer, placement, changed, index, None, "Z", (0, 0))
        pinned(self.langmuir_path, LANGMUIR)

        window = MainWindow(reader_python=self.reader)
        self.addCleanup(window.close)
        sim = window.simulation
        panel = sim.motion
        self.addCleanup(panel.invalidate)
        sim.source, sim.study, sim.library = self.plate, study, self.langmuir
        sim.fixture.body, sim.fixture.offset = self.drawer, placement
        with C.QSignalBlocker(sim.slider):
            sim.slider.setRange(0, len(study.choices) * STEPS)
            sim.slider.setValue(index * STEPS)
        sim.scenes.setCurrentWidget(panel.scene)
        panel.refresh(60_000)
        self.assertEqual(json.loads(panel.request)["tool"], ASSIGNED)
        self.assertTrue(panel.delay.isActive())

        sim.study, sim.library = changed, library
        panel.refresh()
        self.assertIsNone(panel.request)
        self.assertIsNone(panel.data)
        self.assertIsNone(panel.job)
        self.assertFalse(panel.delay.isActive())
        self.assertIn("Invalid height.", panel.detail.text())
        self.assertIn(ASSIGNED, panel.holder.toolTip())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plate", type=Path)
    parser.add_argument("libraries", type=Path)
    parser.add_argument("fixtures", type=Path)
    args = parser.parse_args()
    unittest.main(argv=[sys.argv[0]], verbosity=2)

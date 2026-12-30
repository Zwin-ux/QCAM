"""Returned worksheets and part-family measurements on the real desktop controls."""

import csv
import io
import zipfile
from unittest.mock import patch

from PySide6 import QtWidgets as W
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from studio import inspection
from studio.review import fingerprint


def filled(original, sheet):
    output = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(original)) as base:
        with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as result:
            for name in reversed(base.namelist()):
                result.writestr(name, sheet if name == "inspection.csv" else base.read(name))
    return output.getvalue()


def open_with(path, widget, press):
    with patch.object(W.QFileDialog, "getOpenFileName", return_value=(str(path), "")):
        press(widget)


def check_return(ui, work, sheet, prior, press, wait, capture):
    rev, canvas = ui.reviewer, ui.canvas
    path = work / "filled.zip"
    path.write_bytes(filled(rev.package(), sheet.read_bytes()))
    original = rev.package()
    open_with(path, rev.inspect_zip, press)
    assert "Read filled ZIP" in rev.zip_result.text() and rev.zip_result.property("role") == "warning"
    open_with(path, rev.read_return, press)
    assert "Filled ZIP" in rev.results.text() and "1 outside" in rev.results.text()
    assert rev.results.property("role") == "warning" and rev.save_report.isEnabled()
    provenance = rev.zip_provenance.text()
    assert "Rev 03 from Rev 02" in provenance and "when loaded" in provenance
    assert "Current supplier review differs" not in provenance
    QTest.keyClick(rev.earlier, Qt.Key_Down)
    assert rev.base == 1 and rev.package() == prior
    assert "1 outside" in rev.results.text() and rev.save_report.isEnabled()
    assert rev.zip_provenance.text() == provenance + " Current supplier review differs."
    QTest.keyClick(rev.earlier, Qt.Key_Up)
    assert rev.base == 2 and rev.package() == original
    assert rev.zip_provenance.text() == provenance
    first, pick = rev.reading_buttons[0]
    assert first["caption"] == "Bolt hole 1   ·   -0.05 mm below min" and first["center_mm"] == [47, 0, 8]
    assert len(rev.reading_buttons) == 13
    assert rev.reading_buttons[-1][0]["status"] == "inside"
    assert rev.reading_buttons[1][0]["status"] == "missing"
    assert rev.package() == original
    pick.setFocus()
    QTest.keyClick(pick, Qt.Key_Space)
    wait(lambda: canvas.ready)
    assert canvas.inspection_focus is first and canvas.view == "Top" and not canvas.show_dimensions
    assert not canvas.comparison and not canvas.cam_focus and not rev.overlay.isChecked()
    assert rev.horizontalScrollBar().maximum() == 0
    capture(ui, "outside-on-model")
    press(rev.overlay)
    assert canvas.comparison and canvas.inspection_focus is None and not pick.isChecked()
    press(pick)
    assert canvas.inspection_focus and canvas.comparison is None
    press(ui.talk)
    assert canvas.inspection_focus is None and not pick.isChecked()
    press(ui.review)
    assert not canvas.inspection_focus
    output = work / "results.json"
    with patch.object(W.QFileDialog, "getSaveFileName", return_value=(str(output), "")):
        press(rev.save_report)
    assert output.is_file() and b"-0.05" in output.read_bytes()
    count = len(rev.observations)
    with patch.object(W.QFileDialog, "getOpenFileName", return_value=("", "")):
        press(rev.open_report)
    assert len(rev.observations) == count
    path.write_bytes(filled(prior, sheet.read_bytes()))
    open_with(path, rev.read_return, press)
    assert not rev.reading_buttons and not rev.save_report.isEnabled() and not rev.observations
    open_with(output, rev.open_report, press)
    assert "Saved results" in rev.results.text() and "1 missing" in rev.results.text()
    assert rev.zip_provenance.isHidden()
    assert rev.reading_buttons[0][0] == first
    capture(ui, "rechecked-results")
    corrupt = work / "edited.json"
    corrupt.write_bytes(output.read_bytes().replace(b"-0.05", b"-0.01"))
    open_with(corrupt, rev.open_report, press)
    assert not rev.observations and not rev.reading_buttons and rev.results.property("role") == "warning"
    assert rev.package() == original
    return output


def more_families(ui, work, send, press, wait, capture):
    examples = (
        (
            "Build a rectangular plate 120 × 72 mm, 8 mm thick with R6 corners, "
            "four Ø5 mm through holes inset 10 mm on X and 12 mm on Y, and a centered 52 × 14 mm slot.",
            "Slot clearance to the outside",
            "Slot to side",
            "Top",
        ),
        (
            "Make an L-bracket 80 x 40 x 50 mm, 6 mm thick with two Ø6 mm holes per leg inset 12 mm on X.",
            "Hole spacing on the upright?",
            "Centers X",
            "Front",
        ),
    )
    for text, question, title, view in examples:
        answer = W.QMessageBox.Discard if ui.unsaved_note else W.QMessageBox.Yes
        with patch.object(W.QMessageBox, "question", return_value=answer):
            press(ui.new)
        assert ui.index == -1 and not ui.reviewer.observations and not ui.canvas.inspection_focus
        send(ui, text)
        assert ui.index == 0
        send(ui, question)
        assert len(ui.turns) == 2 and len(ui.revisions) == 1
        link = ui.chat.messages[-1].findChild(W.QPushButton, "revision")
        assert link and link.text() == "Show on model"
        press(link)
        wait(lambda: ui.canvas.ready)
        assert ui.canvas.interval[0] == title and ui.canvas.view == view
        capture(ui, "span-" + view.lower())
        if view == "Top":
            send(ui, "Extend the slot length by 8 mm.")
            assert ui.index == 1 and ui.chat.impact.isVisible() and "slot changed" in ui.chat.overlap.text()
            press(ui.chat.inspect)
            wait(lambda: ui.canvas.ready)
            assert ui.reviewer.overlay.isChecked() and ui.canvas.comparison["slot_length"] == 52
            assert ui.canvas.spec["slot_length"] == 60 and ui.canvas.view == "Top"
            assert ui.reviewer.overlay.text() == "Compare center slot"
            ui.reviewer.overlay.setFocus()
            QTest.keyClick(ui.reviewer.overlay, Qt.Key_Space)
            assert ui.canvas.comparison is None
            QTest.keyClick(ui.reviewer.overlay, Qt.Key_Space)
            wait(lambda: ui.canvas.comparison is not None)
            capture(ui, "slot-outline")
            press(ui.talk)
    press(ui.review)
    rev = ui.reviewer
    part = rev.current()
    raw = inspection.template(part["spec"], 1, fingerprint(part))
    rows = list(csv.reader(io.StringIO(raw.decode())))
    assert len(rows) == 5 and "Upright" in rows[-1][3]
    for index, row in enumerate(rows[1:]):
        row[-3:] = ["6.1" if index == 3 else "6.02", "5.95", "6.05"]
    out = io.StringIO(newline="")
    csv.writer(out).writerows(rows)
    path = work / "bracket.csv"
    path.write_bytes(out.getvalue().encode())
    open_with(path, rev.read_sheet, press)
    assert rev.results.property("role") == "warning"
    mark, pick = rev.reading_buttons[0]
    assert mark["caption"].endswith("+0.05 mm above max")
    press(pick)
    wait(lambda: ui.canvas.ready)
    assert ui.canvas.inspection_focus is mark and ui.canvas.view == "Front" and not ui.canvas.interval
    capture(ui, "upright-result")
    press(ui.dimensions)
    assert ui.canvas.inspection_focus is None and not pick.isChecked()
    press(rev.reading_buttons[1][1])
    wait(lambda: ui.canvas.ready)
    assert ui.canvas.inspection_focus["axis"] == [0, 0, 1] and ui.canvas.view == "Top"
    press(ui.panel)
    assert not ui.canvas.inspection_focus
    press(ui.panel)
    assert not ui.canvas.inspection_focus
    press(ui.talk)
    send(ui, "Set the height to 62 mm.")
    assert ui.index == 1 and ui.chat.impact.isVisible() and ui.chat.overlap.text().startswith("Upright holes")
    press(ui.chat.inspect)
    wait(lambda: ui.canvas.ready)
    assert ui.canvas.comparison["height"] == 50 and ui.canvas.view == "Iso"
    assert not rev.mounts and not rev.reading_buttons and not ui.canvas.inspection_focus
    assert rev.horizontalScrollBar().maximum() == 0
    for name, preset in (("base", "Top"), ("upright", "Front")):
        trigger = rev.face_views[name]
        trigger.setFocus()
        QTest.keyClick(trigger, Qt.Key_Space)
        wait(lambda: ui.canvas.ready)
        assert ui.canvas.view == preset and rev.overlay.isChecked() and ui.canvas.comparison["height"] == 50
        assert rev.horizontalScrollBar().maximum() == 0
        capture(ui, name + "-comparison")
    press(ui.talk)
    assert not ui.canvas.comparison
    print(ui.width(), "Inspection returns, saved results and part-family measurements passed", flush=True)

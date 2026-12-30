"""Keep CAM navigation, tool evidence and the shareable review's four outcomes aligned."""
import argparse
from dataclasses import asdict
from hashlib import sha256
import os
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT / "launch.py"))["verify"]()
sys.path.insert(0, str(ROOT))

from PySide6.QtTest import QTest
from qcam_core import review_counts
from qcam_native.feature_browser import FeatureBrowser
from qcam_native.qt_compat import Qt, QtWidgets as W
from qcam_native.workspace import MainWindow
from tests.public_cutters import FILES
from tests.public_feature_browser import indices
from tests.public_spindle_cli import command
from tests.public_study_report import INPUTS
from tests.public_variant import wait
from tests.public_workbench import modal


def drawer_analysis(drawer, library):
    """Run analyze with both pins, then change just one original input at a time."""
    jaw = drawer.with_name("straight-jaw.step")
    other = library.with_name("Langmuir.json")
    paths = (drawer, library, jaw, other)
    assert all(sha256(p.read_bytes()).hexdigest() == INPUTS[p.name] for p in paths)
    pins = ("--part-sha256", INPUTS[drawer.name], "--library-sha256", INPUTS[library.name])
    with TemporaryDirectory(prefix="qcam-drawer-") as scratch:
        root = Path(scratch)
        result = command(root, "analyze", "--part", drawer, "--library", library, *pins)
        # command checks exit 2, a single JSON error line and empty stderr.
        for model, tools, message in (
            (jaw, library, "The part differs from the analyzed STEP."),
            (drawer, other, "The library differs from the analyzed Fusion library."),
        ):
            failure = command(root, "analyze", "--part", model, "--library", tools, *pins, error=True)
            assert failure == {"error": message}
        assert not list(root.iterdir())
    assert all(sha256(p.read_bytes()).hexdigest() == INPUTS[p.name] for p in paths)
    return result


def check_drawer(result, body, study):
    # Read the live model and preview directly, independently of the CLI serializer.
    pins = result["sources_sha256"]
    assert "step:" + pins["part"] == body.key == study.source_key
    assert pins["geometry"] == body.index.geometry_digest == study.geometry
    assert pins["library"] == study.library.sha256
    assert (result["length_unit"], result["volume_unit"]) == ("mm", "mm3")
    assert result["unclassified_faces"] == study.other_faces == 25
    assert "Other faces are unassessed" in result["scope"]
    feature, = result["features"]
    choice, = study.choices
    hole, disk = choice.hole, choice.preview
    assert choice.partial and choice.tool is None and disk is study.library.rows[feature["row"] - 1]
    assert feature["feature"] == 1 and feature["feature_key"] == hole.key
    assert feature["kind"] == hole.kind == "Pocket" and feature["status"] == "partial"
    assert tuple(feature["center_mm"]) == hole.center and tuple(feature["axis"]) == hole.axis
    for name in ("depth", "width", "length", "radius"):
        assert feature[name + "_mm"] == getattr(hole, name)
    assert tuple(feature["length_axis"]) == hole.direction
    assert feature["nominal_mm3"] == choice.volume and feature["remaining_mm3"] == choice.residual
    assert feature["pocket_residual"] == asdict(choice.pocket_residual)
    assert feature["reason"] == choice.reason
    assert feature["tool_guid"] == disk.guid and feature["row"] == disk.row == 1
    assert feature["ties"] == choice.preview_ties == 5
    assert feature["holder_available"] is False and not disk.segments
    assert feature["holder_issue"] == disk.holder_issue
    return feature


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("recesses", type=Path)
    parser.add_argument("fixtures", type=Path)
    parser.add_argument("libraries", type=Path)
    parser.add_argument("--views", type=Path)
    args = parser.parse_args()
    assert __debug__
    if args.views:
        assert not args.views.resolve().is_relative_to(ROOT)
        args.views.mkdir(mode=0o700)
    library = args.libraries.absolute() / "Copenhagen.tools"
    assert sha256(library.read_bytes()).hexdigest() == FILES[library.name][0]
    cases = (
        (args.recesses / "MINI-display-box.STEP",
         "0cbce7139089d4feb493b02a0f27a429514f3251af5969f166aed4c6ce705855",
         ["Full", "Unresolved"] + ["Unsupported"] * 5),
        (args.recesses / "COVERCHECK_BOTTOM.STEP",
         "2b9b78c100c49496123c06c7da94850c7630f883134e8533d4165c1f7f530c39",
         ["Full", "Full", "Unsupported"]),
        (args.fixtures / "Voltavox.step",
         "eb2ca0dc954416e628931b09fa0285e4f8809c49c0dbc8bc5962b475bee597bf",
         ["Partial"]),
    )
    app = W.QApplication([])
    for path, digest, results in cases:
        assert sha256(path.read_bytes()).hexdigest() == digest
        terminal = drawer_analysis(path.absolute(), library) if path.name == "Voltavox.step" else None
        gaps = [i for i, status in enumerate(results) if status != "Full"]
        expected = {name: [i for i, value in enumerate(results) if value == name]
                    for name in ("Full", "Partial", "Unresolved", "Unsupported")}
        w = MainWindow(reader_python=Path(os.environ["QCAM_READER_PYTHON"]))
        sim = w.simulation

        def capture(widget, name):
            QTest.qWait(30)
            assert widget.isVisible() and widget.width() <= width and widget.height() <= height
            if args.views:
                assert widget.grab().save(str(args.views / f"{path.stem}-{name}-{width}.png"))

        def commands(dialog):
            available = sim.issue.isVisibleTo(w) and sim.issue.isEnabled()
            for term in ("needs review", "unresolved", "unsupported", "partial"):
                dialog.query.setText(term)
                buttons = [dialog.entries[dialog.results.item(i).data(Qt.UserRole)][1]
                           for i in range(dialog.results.count())]
                present = available and (term == "needs review" or bool(expected[term.capitalize()]))
                assert buttons.count(sim.issue) == int(present), (term, expected, buttons)
            QTest.keyClick(dialog.query, Qt.Key_Escape)

        def inspect(dialog):
            assert isinstance(dialog, FeatureBrowser)
            table, coverage = dialog.table, dialog.coverage
            capture(dialog, "all")
            totals = " ".join(label.text().lower() for label in dialog.findChildren(W.QLabel)
                              if label.isVisible())
            assert indices(table) == list(range(len(results)))
            assert [table.item(i, 4).text() for i in indices(table)] == results, totals
            if terminal:
                assert dialog.study is study and dialog.body is body
                assert f'{terminal["unclassified_faces"]} unclassified faces' in totals
                assert table.item(0, 0).text() == str(feature["feature"])
                assert feature["feature_key"] in dialog.caption.toolTip()
                assert table.item(0, 1).text() == feature["kind"]
                assert table.item(0, 4).text().lower() == feature["status"]
                assert table.item(0, 5).text().split()[0] == str(feature["row"])
                assert table.item(0, 6).text() == f'{feature["remaining_mm3"]:,.3f}'
                assert table.item(0, 7).text() == feature["reason"]
                detail = dialog.detail.toPlainText()
                assert feature["tool_guid"] in detail and f'{feature["ties"]} tied' in detail
            for name, rows in expected.items():
                if rows:
                    assert f"{len(rows)} {name.lower()}" in totals, totals
            for name, rows in {**expected, "Needs review": gaps}.items():
                assert coverage.findText(name) > 0
                coverage.setCurrentText(name)
                assert indices(table) == rows, (name, indices(table))
                assert dialog.show_feature.isEnabled() == bool(rows)
                if not rows:
                    assert not dialog.locate.isEnabled()
                    assert "No matching" in dialog.caption.text()
            capture(dialog, "gaps")
            coverage.setCurrentIndex(0)
            for name in ("unresolved", "no match", "partial", "unsupported", "needs review"):
                dialog.query.setText(name)
                rows = (gaps if name == "needs review" else
                        expected["Unresolved" if name == "no match" else name.capitalize()])
                assert indices(table) == rows, (name, rows, indices(table))
            dialog.query.clear()
            if width == 1024:
                QTest.keyClick(dialog.query, Qt.Key_Escape)
                assert dialog.selection is None
            else:
                coverage.setCurrentText(results[gaps[-1]])
                index = indices(table).index(gaps[-1])
                table.setCurrentCell(index, 0)
                QTest.keyClick(table, Qt.Key_Return)
                assert dialog.selection == gaps[-1]
            assert not dialog.isVisible()

        try:
            w.resize(1024, 680)
            w.show()
            w.activateWindow()
            assert w.open_path(library) and w.open_path(path.absolute(), preview=True)
            wait(lambda: not w.job)
            doc, study, body = w.doc, sim.study, sim.source
            assert sim.active and tuple(gaps) == sim.missing
            if terminal:
                feature = check_drawer(terminal, body, study)
                assert sim.current() + 1 == feature["feature"]
                assert sim.detail.text().startswith(f'Row {feature["row"]} ')
                assert f'{feature["remaining_mm3"]:,.3f} mm³ left at end' in sim.amount.text()
            summary = review_counts.cam(study)
            assert summary["first_issue"] == gaps[0] + 1
            assert summary["first_status"] == results[gaps[0]].lower()
            for name, rows in expected.items():
                assert summary[name.lower()] == len(rows)
            for width, height in ((1024, 680), (1440, 900)):
                w.resize(width, height)
                sim.jump(0)
                QTest.qWait(65)
                assert (w.width(), w.height()) == (width, height)
                if not sim.panel.isVisible():
                    QTest.mouseClick(w.inspector_button, Qt.LeftButton)
                assert sim.issue.isVisible() == (len(results) > 1)
                capture(w, "start")
                modal(w.commands.click, commands)
                if sim.issue.isVisible():
                    sim.issue.setEnabled(False)
                    modal(w.commands.click, commands)
                    sim.issue.setEnabled(True)
                if width == 1440:
                    QTest.mouseClick(w.inspector_button, Qt.LeftButton)
                    assert not sim.panel.isVisible()
                    modal(w.commands.click, commands)
                page, value = sim.scenes.currentWidget(), sim.slider.value()
                modal(lambda: QTest.mouseClick(w.cam_button, Qt.LeftButton), inspect)
                assert sim.panel.isVisible() == (width == 1024)
                if width == 1024:
                    assert (sim.scenes.currentWidget(), sim.slider.value()) == (page, value)
                else:
                    assert sim.current() == gaps[-1]
                    QTest.mouseClick(w.inspector_button, Qt.LeftButton)
                    sim.jump(0)
                if len(results) > 1:
                    assert str(len(gaps)) in sim.issue.text() and "review" in sim.issue.text().lower()
                    for name, rows in expected.items():
                        if rows and name != "Full":
                            assert f"{len(rows)} {name.lower()}" in sim.issue.toolTip().lower()
                    for i in gaps + [gaps[0]]:
                        QTest.mouseClick(sim.issue, Qt.LeftButton)
                        assert sim.current() == i and sim.profile.text() == results[i]
                        assert results[i] in sim.stage.text()
                        assert results[i] in sim.groups.item(sim.row_at[i]).toolTip()
                        if results[i] == "Unsupported":
                            assert sim.amount.text() == "Unassessed geometry"
                else:
                    assert "Partial" in sim.profile.text() and "Partial" in sim.stage.text()
                capture(w, "selected")
                assert sim.source is body and sim.study is study and w.doc is doc
                assert not w.dirty and not w.job and not sim.timer.isActive()
        finally:
            w.close()
            app.processEvents()
        assert sha256(path.read_bytes()).hexdigest() == digest
    assert sha256(library.read_bytes()).hexdigest() == FILES[library.name][0]
    print("PASS CAM outcome labels, distinct counts, combined review, exact search and issue cycle")


if __name__ == "__main__":
    main()

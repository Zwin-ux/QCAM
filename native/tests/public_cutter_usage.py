"""Verify exact cutter grouping and feature return on pinned public inputs."""
import argparse
from contextlib import ExitStack, contextmanager
from dataclasses import FrozenInstanceError, replace
from hashlib import sha256
import json
from math import isclose, pi
import os
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

PLATE, REV, SENSOR = "1123-0048-0048.STEP", "REV-41-1793.STEP", "MINI-fsenzor-box.STEP"
COPENHAGEN, CARBIDE, LANGMUIR, VERK = (
    "Copenhagen.tools", "Carbide3D.json", "Langmuir.json", "Verkstaden5.tools")
PINS = {
    PLATE: "a028b681e9aa899326a5f32d244c432665659507f1b53c208d6fd3dba28c684f",
    REV: "6cb0558f0fa0e3baa04ea75446422660dce1b5aa831cbd8addccf7b14f2af298",
    SENSOR: "c8b06ef5271166c367d27be13e9c8f93a7ae07707033e4d23bd1ed5997285cb6",
    COPENHAGEN: "dd4aa45bdd576dd5026334f9a27d2fd197107aadc14aaea92fb8551e8d8aa473",
    CARBIDE: "fa2c6aec2d7214a212b0a53800e133640a229f97aea6bc014d1b118abc8cc3ac",
    LANGMUIR: "e274c7d1fac0a85a24e32aea6fab750747299b5451f578f478c2f5133a6f8b4c",
    VERK: "1153ecb12fc4f3fcae837eb7948582a2f760be287fcdcc0060a4fa9af8a3cdbf",
}
GEOMETRY = {
    PLATE: "6e7f82a41a8200636c1edaa55bc10d85575bb530b29ce407ce7d9e09fdd9f16f",
    REV: "a0e9afb957385323e7fc385b6c0ba0855d8e754d5994b2693312ffd8437aced7",
    SENSOR: "f20420337e3f2c2e02e26ad2239aa59700b4a4014831d1d7d9b756a5a3ffe736",
}
DIMENSIONS = {
    PLATE: ((14, 2.5),) + ((4, 2.5),) * 20,
    REV: ((9, 3),) + ((3.2, 3),) * 12,
    SENSOR: ((2.25, 10), (2.8, 11.6), (3.6, 2.75), (3.4, 2.4)),
}
SLOTS = {PLATE: range(9, 21), REV: range(3, 13), SENSOR: ()}
SIZES = ((1024, 680), (1440, 900))
SCALE = {"millimeters": 1, "inches": 25.4}
ROW_105 = "a4273511-824a-4cae-aabb-6507e7910b6f"


def members(numbers, status, ties=0):
    return tuple((number - 1, status, ties) for number in numbers)


# Record/member order and the tie sizes are fixed from the measured STEP
# openings and the original Fusion rows, independently of the projection.
EXPECTED = {
    (PLATE, COPENHAGEN): ((1, members(range(2, 22), "full", 5)),
                         (6, members((1,), "full", 1))),
    (REV, COPENHAGEN): ((15, members((1,), "full", 1)),
                       ("unresolved", members(range(2, 14), "unresolved"))),
    (REV, LANGMUIR): ((1, members(range(2, 14), "full", 1)), (3, members((1,), "full", 1))),
    (SENSOR, VERK): ((35, members((3, 4), "full", 24)),
                    (105, members((1,), "partial", 6) + members((2,), "full", 6)),
                    ("unsupported", members(range(5, 9), "unsupported"))),
    (SENSOR, CARBIDE): ((5, members((3, 4), "full", 1)), (9, members((1,), "partial", 1)),
                       ("unresolved", members((2,), "unresolved")),
                       ("unsupported", members(range(5, 9), "unsupported"))),
    (SENSOR, COPENHAGEN): (("unresolved", members(range(1, 5), "unresolved")),
                          ("unsupported", members(range(5, 9), "unsupported"))),
}


def verify_originals(paths):
    for name, path in paths.items():
        assert not path.is_relative_to(ROOT), path
        assert sha256(path.read_bytes()).hexdigest() == PINS[name], name


def raw_rows(path):
    if path.name == COPENHAGEN:
        with ZipFile(path) as archive:
            return json.loads(archive.read("tools.json"))["data"]
    return json.loads(path.read_bytes())["data"]


def near(observed, expected):
    assert isclose(observed, expected, rel_tol=0, abs_tol=1e-7), (observed, expected)


def raw_dimensions(record):
    assert record["type"] == "flat end mill"
    scale = SCALE[record["unit"]]
    return tuple(record["geometry"][field] * scale for field in ("DC", "LCF"))


def check_raw_ties(exports):
    def rows_of(name):
        return [(row, record["guid"].lower(), *raw_dimensions(record))
                for row, record in enumerate(exports[name], 1) if record["type"] == "flat end mill"]

    copenhagen = rows_of(COPENHAGEN)
    plate_ties = [(row, guid) for row, guid, diameter, flute in copenhagen
                  if diameter == 4 and flute >= 2.5]
    assert [row for row, _ in plate_ties] == [1, 3, 4, 8, 12]
    assert min(plate_ties, key=lambda entry: entry[1]) == (1, "00834841-8080-46c7-86dd-739d815cc377")
    assert exports[COPENHAGEN][5]["guid"].lower() == "699bc08d-83eb-4dc0-ba26-b470cc2b6314"
    assert raw_dimensions(exports[COPENHAGEN][5]) == (12.7, 25.4)
    for row, guid, diameter, holder in (
            (1, "349e7f49-aedf-45ea-92a4-031a7f311eea", 3.175, "Langmuir Collet"),
            (3, "2e5331dd-9ef6-4fee-bdd7-429c11fe4982", 6.35, "Langmuir ER20 Collet Holder")):
        record = exports[LANGMUIR][row - 1]
        assert record["guid"].lower() == guid and raw_dimensions(record)[0] == diameter
        assert record["holder"]["description"] == holder and record["holder"]["unit"] == "inches"
        segment, = record["holder"]["segments"]
        for field, value in zip(("height", "lower-diameter", "upper-diameter"),
                                (38.1, 33.7312, 33.7312), strict=True):
            near(segment[field] * 25.4, value)

    verk = rows_of(VERK)
    scored = [(row, guid, (6.25 * 2.25 - (4 - pi) * (diameter / 2)**2) * min(10, flute))
              for row, guid, diameter, flute in verk if diameter <= 2.25]
    maximum = max(score for _, _, score in scored)
    peers = [(row, guid) for row, guid, value in scored if value == maximum]
    assert [row for row, _ in peers] == [65, 71, 77, 91, 97, 105]
    assert min(peers, key=lambda entry: entry[1]) == (105, ROW_105)
    near(6.25 * 2.25 * 10 - maximum, 8.584073464)
    assert [(row, guid) for row, guid, diameter, flute in verk
            if diameter == 2.0 and flute >= 11.6] == peers
    short_peers = [(row, guid) for row, guid, diameter, flute in verk
                   if diameter == 3.175 and flute >= 2.75]
    assert len(short_peers) == 24
    assert min(short_peers, key=lambda entry: entry[1]) == (35, "04179eb4-8935-4721-9c9f-0d723c888c42")


def raw_evidence(cutter, record):
    assert (cutter.guid, cutter.unit) == (record["guid"].lower(), record["unit"])
    assert not cutter.reason
    for actual, expected in zip((cutter.diameter, cutter.flute), raw_dimensions(record), strict=True):
        near(actual, expected)
    holder = record.get("holder")
    if holder is None:
        assert not cutter.segments and not cutter.holder_name and cutter.holder_issue
    else:
        assert cutter.holder_name == holder["description"] and not cutter.holder_issue
        for observed, segment in zip(cutter.segments, holder["segments"], strict=True):
            expected = [segment[field] * SCALE[holder["unit"]]
                        for field in ("height", "lower-diameter", "upper-diameter")]
            for actual, value in zip(observed, expected, strict=True):
                near(actual, value)


def check_projection(usage, study, expected, original):
    assert (usage.source_key, usage.geometry, usage.library_sha256) == (
        study.source_key, study.geometry, study.library.sha256)
    assert type(usage.groups) is tuple
    indices = []
    for group, (row, wanted) in zip(usage.groups, expected, strict=True):
        if isinstance(row, int):
            record = original[row - 1]
            assert group.key == ("record", row, record["guid"].lower())
            own, = (cutter for cutter in study.library.rows if cutter.row == row)
            assert group.cutter is own
            raw_evidence(own, record)
        else:
            assert group.key == (row, None, None) and group.cutter is None
        assert type(group.members) is tuple and group.members
        observed = tuple((use.index, use.status, use.tie_count) for use in group.members)
        assert observed == wanted, (group.key, observed, wanted)
        for index, status, ties in wanted:
            indices.append(index)
            choice = study.choices[index]
            if status == "full":
                assert choice.tool is group.cutter and choice.preview is None
                assert (choice.ties, choice.preview_ties) == (ties, 0)
            elif status == "partial":
                assert choice.preview is group.cutter and choice.tool is None
                assert (choice.ties, choice.preview_ties) == (0, ties)
            else:
                assert choice.tool is choice.preview is None and choice.ties == choice.preview_ties == 0
                assert bool(choice.hole.reason) == (status == "unsupported")
    assert sorted(indices) == list(range(len(study.choices)))


def check_pure(paths, reader):
    from qcam_core import cutter_library, setup_project, simulation
    from qcam_core.study_report import report

    names = (COPENHAGEN, CARBIDE, LANGMUIR, VERK)
    exports = {name: raw_rows(paths[name]) for name in names}
    check_raw_ties(exports)
    libraries = {name: cutter_library.load_cutters(paths[name]) for name in names}
    bodies = {name: setup_project.import_step(paths[name], reader, Event()) for name in DIMENSIONS}
    studies = {}
    for model, library in EXPECTED:
        body = bodies[model]
        study = simulation.simulate(body, libraries[library])
        studies[model, library] = study
        assert body.raw == paths[model].read_bytes()
        assert study.source_key == body.key == "step:" + PINS[model]
        assert study.geometry == body.index.geometry_digest == GEOMETRY[model]
        assert study.library is libraries[library] and study.library.sha256 == PINS[library]
        for index, choice in enumerate(study.choices):
            assert choice.slot == (index in SLOTS[model])
            if index < len(DIMENSIONS[model]):
                width, depth = DIMENSIONS[model][index]
                near(choice.hole.diameter, width)
                near(choice.hole.depth, depth)
            else:
                assert choice.hole.reason
    mixed = studies[SENSOR, VERK]
    pocket, blind = mixed.choices[:2]
    assert pocket.pocket and pocket.hole.key == "feature:0"
    assert tuple(face + 1 for face in pocket.hole.faces) == (133, 129, 130, 131, 132)
    near(pocket.hole.length, 6.25)
    near(pocket.hole.width, 2.25)
    near(pocket.residual, 8.584073464)
    assert blind.blind and blind.sweep and blind.hole.key == "feature:1"
    assert tuple(face + 1 for face in blind.hole.faces) == (29, 38)
    foreign = cutter_library.load_cutters(paths[COPENHAGEN]).rows[5]
    assert foreign == studies[PLATE, COPENHAGEN].choices[0].tool

    def forbidden(*args, **kwargs):
        raise AssertionError("Cutter grouping accessed files, scanned features or ranked records")

    with ExitStack() as stack:
        for owner, name in ((Path, "open"), (cutter_library, "load_cutters"),
                            (setup_project, "import_step"), (simulation, "simulate"),
                            (simulation, "simulate_against"), (simulation, "_rank"),
                            (simulation, "_preview"), (simulation, "excluded"),
                            (simulation, "scan_openings"), (simulation, "scan_slots")):
            stack.enter_context(patch.object(owner, name, forbidden))
        from qcam_core.cutter_usage import group_by_cutter

        for case, study in studies.items():
            source_rows, choices, before = study.library.rows, study.choices, report(study)
            usage = group_by_cutter(study)
            check_projection(usage, study, EXPECTED[case], exports[case[1]])
            reversed_study = replace(study, library=replace(study.library, rows=source_rows[::-1]))
            assert group_by_cutter(reversed_study) == usage
            empty = replace(study, choices=())
            check_projection(group_by_cutter(empty), empty, (), exports[case[1]])
            assert study.library.rows is source_rows and study.choices is choices and report(study) == before

        sample = group_by_cutter(mixed)
        for value, field, replacement in ((sample, "groups", ()), (sample.groups[0], "members", ()),
                                          (sample.groups[0].members[0], "index", 99)):
            assert not hasattr(value, "__dict__")
            try:
                setattr(value, field, replacement)
            except FrozenInstanceError:
                pass
            else:
                raise AssertionError((type(value), field))

        plate = studies[PLATE, COPENHAGEN]
        first, *remaining = plate.choices
        selected = first.tool
        assert foreign is not selected
        options = {
            "new load with equal bytes": replace(first, tool=foreign),
            "same-row copy": replace(first, tool=replace(selected)),
            "both lanes": replace(first, preview=selected, preview_ties=1),
            "missing full tie": replace(first, ties=0),
            "negative full tie": replace(first, ties=-1),
            "noninteger full tie": replace(first, ties=1.5),
            "bool full tie": replace(first, ties=True),
            "inactive preview ties": replace(first, preview_ties=1),
            "unassigned with ties": replace(first, tool=None),
            "unsupported disk": replace(mixed.choices[4], tool=selected, ties=1),
        }
        bad = [(label, replace(plate, choices=(choice, *remaining))) for label, choice in options.items()]
        for label, choice in (("missing preview tie", replace(pocket, preview_ties=0)),
                              ("inactive full ties", replace(pocket, ties=1))):
            bad.append((label, replace(mixed, choices=(choice, *mixed.choices[1:]))))
        bad.append(("duplicate row", replace(plate, library=replace(
            plate.library, rows=plate.library.rows + (selected,)))))
        for label, repaired in (("excluded record", replace(selected, reason=plate.library.rows[1].reason
                                                            or "Only flat end mills are modeled.")),
                                 ("missing ID", replace(selected, guid="")),
                                 ("nonpositive source row", replace(selected, row=0))):
            rows = tuple(repaired if cutter is selected else cutter for cutter in plate.library.rows)
            bad.append((label, replace(plate, library=replace(plate.library, rows=rows),
                                       choices=(replace(first, tool=repaired), *remaining))))
        for label, state in bad:
            try:
                group_by_cutter(state)
            except ValueError:
                pass
            else:
                raise AssertionError(f"Accepted {label}")

        rev = studies[REV, LANGMUIR]
        original = rev.choices[0].tool
        assert original.segments and original.holder_name != rev.choices[1].tool.holder_name
        for issue in ("No holder declared.", "Unknown holder."):
            missing = replace(original, segments=(), holder_name="", holder_issue=issue)
            rows = tuple(missing if row is original else row for row in rev.library.rows)
            altered = replace(rev, library=replace(rev.library, rows=rows),
                              choices=(replace(rev.choices[0], tool=missing), *rev.choices[1:]))
            changed = group_by_cutter(altered)
            baseline = group_by_cutter(rev)
            assert [(g.key, g.members) for g in changed.groups] == [
                (g.key, g.members) for g in baseline.groups]
            assert changed.groups[0].cutter is rev.choices[1].tool
            assert changed.groups[1].cutter is missing and changed.groups[1].cutter.holder_issue == issue

    assert "PySide6" not in sys.modules
    print("PASS cutter usage projection on six pinned public studies", flush=True)
    return studies


def check_native(paths, reader, studies, private, views):
    from PySide6.QtTest import QTest

    from qcam_core import cutter_usage
    from qcam_core.review_brief import encode
    from qcam_native import feature_browser
    from qcam_native.feature_browser import FeatureBrowser
    from qcam_native.navigation import CommandDialog
    from qcam_native.plate_panel import PlateDialog
    from qcam_native.recovery import DraftShelf
    from qcam_native.qt_compat import Qt, QtCore as C, QtGui as G, QtWidgets as W
    from qcam_native.simulation import STEPS
    from qcam_native.workspace import MainWindow
    from tests.public_first_use import connect_library, resize, send_drop, visible
    from tests.public_floors import click, wait
    from tests.public_library_set import escape_dialog, modal_run
    from tests.public_opening_camera import scroll_to

    app = W.QApplication([])
    assert app.platformName() == "offscreen"
    shelf = DraftShelf(private / "Drafts")
    shelf.root.mkdir(mode=0o700)
    window = MainWindow(reader_python=reader, recovery=shelf.new())
    sim = window.simulation
    exports = {name: raw_rows(paths[name]) for name in (COPENHAGEN, CARBIDE, LANGMUIR, VERK)}

    def capture(widget, name):
        QTest.qWait(40)
        assert widget.isVisible() and widget.width() <= window.width() and widget.height() <= window.height()
        if views:
            pixmap = widget.grab()
            assert not pixmap.isNull() and pixmap.save(str(views / f"{name}-{window.width()}.png"))

    def snapshot():
        assert not sim.timer.isActive() and not window.job and not window.publication
        drafts = tuple((path.relative_to(private), sha256(path.read_bytes()).hexdigest())
                       for path in sorted(shelf.root.rglob("*")) if path.is_file())
        return (id(window.doc), id(sim.source), id(sim.study), id(sim.library), sim.library_path,
                sim.current(), sim.slider.value(), sim.scenes.currentIndex(), sim.view.camera_pose(),
                sim.recess.camera_pose(), sim.view.index, id(sim.fixture.body),
                window.local_copy, window.dirty, drafts,
                sha256(encode(window.review_document(), window.stock, window.pin)).hexdigest())

    def controls(dialog, state):
        for widget, caption in ((dialog.group_by_cutter, "Group by cutter"),
                                (dialog.show_openings, "Show openings"),
                                (dialog.back_to_cutters, "Back to cutters")):
            assert widget.text() == widget.accessibleName() == caption
            if widget.isVisible():
                visible(widget)
        assert dialog.group_by_cutter.isCheckable()
        assert dialog.group_by_cutter.isChecked() == (state != "ordinary")
        for widget in (dialog.query, dialog.kind, dialog.coverage, dialog.table, dialog.show_feature):
            assert widget.isVisible() == (state != "groups"), widget.accessibleName()
        assert dialog.group_table.isVisible() == dialog.show_openings.isVisible() == (state == "groups")
        assert dialog.back_to_cutters.isVisible() == (state == "drill")
        if state == "groups":
            assert not dialog.locate.isVisible()

    def occurrences(dialog, expected, selected=None):
        items = [dialog.table.item(row, 0) for row in range(dialog.table.rowCount())]
        actual = [item.data(Qt.UserRole) for item in items]
        assert actual == list(expected), actual
        for index, item in zip(actual, items, strict=True):
            assert type(index) is int and item.text() == str(index + 1)
        if selected is not None:
            assert actual[dialog.table.currentRow()] == selected

    def group_rows(dialog, model, library):
        table = dialog.group_table
        expected = EXPECTED[model, library]
        assert table.accessibleName() == "Cutter record groups"
        assert table.selectionBehavior() == W.QAbstractItemView.SelectRows
        assert table.selectionMode() == W.QAbstractItemView.SingleSelection
        assert table.editTriggers() == W.QAbstractItemView.NoEditTriggers
        headings = ("Row", "Library record or status", "Ø (mm)", "Full", "Partial preview",
                    "No record", "Holder evidence")
        assert tuple(table.horizontalHeaderItem(i).text() for i in range(table.columnCount())) == headings
        assert table.rowCount() == len(expected)
        labels = {row.row: row.label for row in studies[model, library].library.rows}
        for i, (row, uses) in enumerate(expected):
            cells = [table.item(i, column) for column in range(table.columnCount())]
            assert type(cells[0].data(Qt.UserRole)) is int and cells[0].data(Qt.UserRole) == i
            values = [item.text() for item in cells]
            if isinstance(row, int):
                original = exports[library][row - 1]
                assert values[0] == str(row) and values[1] == labels[row]
                tip = cells[1].toolTip()
                document = G.QTextDocument()
                if tip.startswith("<span>"):
                    document.setHtml(tip)
                else:
                    document.setPlainText(tip)
                assert document.toPlainText() == labels[row], (tip, labels[row])
                accessible = cells[1].data(Qt.AccessibleTextRole) or cells[1].text()
                assert accessible == labels[row], (accessible, labels[row])
                near(float(values[2].removeprefix("Ø").strip()), raw_dimensions(original)[0])
                for column, label in ((3, "full"), (4, "partial")):
                    assert int(values[column]) == sum(status == label for _, status, _ in uses)
                assert values[5] in ("—", "–", "-")
                assert values[6] == ("Profile present" if original.get("holder") else "Unavailable")
            else:
                assert values[1] == row.title() and int(values[5]) == len(uses)
                assert all(values[column] in ("—", "–", "-") for column in (0, 2, 3, 4, 6))
        assert any(library in label.text() and PINS[library] in label.toolTip()
                   for label in dialog.findChildren(W.QLabel) if label.isVisible())

    def pick(table, row, *, double=False):
        item = table.item(row, 0)
        table.scrollToItem(item)
        point = table.visualItemRect(item).center()
        assert table.viewport().rect().contains(point)
        QTest.mouseClick(table.viewport(), Qt.LeftButton, pos=point)
        assert table.currentRow() == row
        if double:
            QTest.mouseDClick(table.viewport(), Qt.LeftButton, pos=point)
            QTest.qWait(20)

    def tab_to(dialog, target):
        for _ in range(35):
            widget = app.focusWidget()
            assert widget is not None and (widget is dialog or dialog.isAncestorOf(widget)), widget
            if widget is target:
                return
            QTest.keyClick(widget, Qt.Key_Tab)
        raise AssertionError(f"Tab did not reach {target.accessibleName()}")

    def find(dialog, text):
        focused = app.focusWidget()
        assert focused is not None and dialog.isAncestorOf(focused)
        QTest.keyClick(focused, Qt.Key_F, Qt.ControlModifier)
        assert dialog.query.hasFocus()
        dialog.query.selectAll()
        QTest.keyClicks(dialog.query, text)

    def reset(dialog):
        buttons = [button for button in dialog.findChildren(W.QAbstractButton)
                   if button.isVisible() and button.text() == "Reset"]
        button, = buttons
        click(button)

    def detail_text(dialog):
        return "\n".join(widget.toPlainText() for widget in dialog.findChildren(W.QPlainTextEdit)
                         if widget.isVisible())

    def open_browser(inspect, *, command=False, shortcut=False):
        window.activateWindow()
        QTest.qWait(40)
        if command:
            def enter(dialog):
                assert dialog.query.hasFocus()
                available = [button for _, button, _ in dialog.entries]
                assert all(b.isVisible() and b.isEnabled() for b in available)
                for term in ("group by cutter", "show openings", "back to cutters"):
                    dialog.query.setText(term)
                    assert dialog.results.count() == 0, term
                for term in ("features", "tools"):
                    dialog.query.setText(term)
                    hits = [dialog.entries[dialog.results.item(n).data(Qt.UserRole)]
                            for n in range(dialog.results.count())]
                    assert [b for title, b, _ in hits if title == "Browse features and tools"] == [window.cam_button]
                dialog.query.setText("Browse features and tools")
                assert dialog.results.count() == 1
                QTest.keyClick(dialog.query, Qt.Key_Return)

            modal_run(lambda: QTest.keyClick(window, Qt.Key_K, Qt.ControlModifier),
                      (CommandDialog, enter), (FeatureBrowser, inspect))
        elif shortcut:
            modal_run(lambda: QTest.keyClick(window, Qt.Key_6, Qt.ControlModifier),
                      (FeatureBrowser, inspect))
        else:
            modal_run(lambda: click(window.cam_button), (FeatureBrowser, inspect))

    def check_plate(dialog, *, keyboard, confirm):
        controls(dialog, "ordinary")
        assert dialog.table.hasFocus(), "Feature browser entry did not focus the occurrence table"
        occurrences(dialog, range(21), selected=0)
        find(dialog, "#1")
        dialog.kind.setCurrentText("Through hole")
        dialog.coverage.setCurrentText("Full")
        occurrences(dialog, (0,), selected=0)
        capture(dialog, "plate-ordinary")
        if keyboard:
            tab_to(dialog, dialog.group_by_cutter)
            QTest.keyClick(dialog.group_by_cutter, Qt.Key_Space)
        else:
            click(dialog.group_by_cutter)
        controls(dialog, "groups")
        group_rows(dialog, PLATE, COPENHAGEN)
        table = dialog.group_table
        assert table.currentRow() == 1 and table.hasFocus()
        if keyboard:
            QTest.keyClick(table, Qt.Key_Up)
            assert table.currentRow() == 0
        else:
            pick(table, 0)
        capture(dialog, "plate-groups")
        if keyboard:
            QTest.keyClick(table, Qt.Key_Return)
        else:
            click(dialog.show_openings)
        assert dialog.isVisible() and dialog.selection is None
        controls(dialog, "drill")
        assert dialog.table.hasFocus()
        assert not dialog.query.text() and dialog.kind.currentIndex() == dialog.coverage.currentIndex() == 0
        occurrences(dialog, range(1, 21), selected=1)
        if keyboard:
            for key, modifier in ((Qt.Key_Return, Qt.NoModifier), (Qt.Key_Enter, Qt.KeypadModifier)):
                repeated = G.QKeyEvent(C.QEvent.KeyPress, key, modifier, "\r", True, 1)
                W.QApplication.sendEvent(dialog.table, repeated)
                assert repeated.isAccepted() and dialog.isVisible() and dialog.selection is None
            occurrences(dialog, range(1, 21), selected=1)
        find(dialog, "#21")
        occurrences(dialog, (20,), selected=20)
        assert all(f"F{face}" in dialog.caption.toolTip() for face in (60, 61, 62, 63))
        assert "5 tied" in detail_text(dialog)
        for unrelated in ("row 6", "#1"):
            find(dialog, unrelated)
            occurrences(dialog, ())
            assert not dialog.show_feature.isEnabled() and dialog.query.hasFocus()
            QTest.keyClick(dialog.query, Qt.Key_Return)
            assert dialog.isVisible() and dialog.selection is None
        capture(dialog, "plate-unmatched")
        reset(dialog)
        occurrences(dialog, range(1, 21))
        if keyboard:
            tab_to(dialog, dialog.back_to_cutters)
            QTest.keyClick(dialog.back_to_cutters, Qt.Key_Space)
        else:
            click(dialog.back_to_cutters)
        controls(dialog, "groups")
        assert table.currentRow() == 0 and table.hasFocus()
        # Deliver old events after leaving the drill; the visible summary
        # must stay open and must never accept the old occurrence index.
        dialog.show_feature.clicked.emit()
        dialog.table.cellDoubleClicked.emit(0, 0)
        assert dialog.isVisible() and dialog.selection is None and table.hasFocus()
        click(dialog.group_by_cutter)
        controls(dialog, "ordinary")
        assert (dialog.query.text(), dialog.kind.currentText(), dialog.coverage.currentText()) == (
            "#1", "Through hole", "Full")
        occurrences(dialog, (0,), selected=0)
        dialog.show_openings.clicked.emit()
        dialog.group_table.cellDoubleClicked.emit(0, 0)
        controls(dialog, "ordinary")

        if not confirm:
            # The ordinary empty state survives a direct toggle from drill.
            find(dialog, "no-such-feature")
            click(dialog.group_by_cutter)
            pick(table, 0, double=True)
            controls(dialog, "drill")
            click(dialog.group_by_cutter)
            occurrences(dialog, ())
            assert dialog.query.text() == "no-such-feature" and dialog.query.hasFocus()
            escape_dialog(dialog)
            assert dialog.result() == W.QDialog.Rejected
            return

        click(dialog.group_by_cutter)
        pick(table, 0)
        if keyboard:
            tab_to(dialog, dialog.show_openings)
            QTest.keyClick(dialog.show_openings, Qt.Key_Space)
        else:
            click(dialog.show_openings)
        controls(dialog, "drill")
        find(dialog, "#21")
        occurrences(dialog, (20,), selected=20)
        capture(dialog, "plate-drill")
        if keyboard:
            QTest.keyClick(dialog.query, Qt.Key_Return)
        else:
            click(dialog.show_feature)
        assert dialog.selection == 20 and dialog.result() == W.QDialog.Accepted

    def check_sensor(dialog, model, library):
        click(dialog.group_by_cutter)
        group_rows(dialog, model, library)
        if library == VERK:
            assert dialog.group_table.currentRow() == 1
            summary = detail_text(dialog)
            for value in (ROW_105, "105", "SC-2F-D2.0-L15-E5b · Straight router bits", "15", "No holder declared."):
                assert value in summary, (value, summary)
            assert "Full" in summary and "Partial preview" in summary and "tie" in summary.lower()
            capture(dialog, "sensor-groups")
            click(dialog.show_openings)
            occurrences(dialog, (0, 1), selected=0)
            assert [dialog.table.item(row, 4).text() for row in range(2)] == ["Partial preview", "Full"]
            assert all(value in detail_text(dialog) for value in ("Sharp corners remain", ROW_105, "6 tied"))
            assert any("105" in label.text() and "SC-2F-D2.0" in label.text()
                       for label in dialog.findChildren(W.QLabel) if label.isVisible())
            capture(dialog, "sensor-mixed")
            dialog.coverage.setCurrentText("Partial")
            occurrences(dialog, (0,))
            dialog.coverage.setCurrentText("Full")
            occurrences(dialog, (1,))
            assert all(value in detail_text(dialog) for value in (ROW_105, "6 tied"))
            click(dialog.back_to_cutters)
            assert dialog.group_table.currentRow() == 1 and dialog.group_table.hasFocus()
        else:
            for row, label, indices, reason in (
                    (2, "Unresolved", (1,), "No eligible cutter covers the hole"),
                    (3, "Unsupported", range(4, 8), "bore ends do not establish an opening")):
                pick(dialog.group_table, row)
                details = detail_text(dialog)
                assert label in details
                assert not any(x in details for x in ("Fusion ID", "Holder", ROW_105))
                click(dialog.show_openings)
                occurrences(dialog, indices)
                evidence = detail_text(dialog)
                assert reason in evidence and "Fusion ID" not in evidence
                assert {dialog.table.item(i, 4).text() for i in range(len(indices))} == {label}
                click(dialog.back_to_cutters)
                assert dialog.group_table.currentRow() == row
        escape_dialog(dialog)

    def stale(dialog, *, drilled, dependency):
        click(dialog.group_by_cutter)
        if drilled:
            click(dialog.show_openings)
        captured = getattr(sim, dependency)
        replacement = replace(captured)
        assert replacement == captured and replacement is not captured
        with patch.object(sim, dependency, replacement):
            if drilled:
                dialog.show_feature.clicked.emit()
                dialog.table.cellDoubleClicked.emit(0, 0)
                assert not dialog.show_feature.isEnabled()
            else:
                dialog.show_openings.clicked.emit()
                dialog.group_table.cellDoubleClicked.emit(0, 0)
                assert not dialog.show_openings.isEnabled()
            focused = app.focusWidget()
            if focused is not None and dialog.isAncestorOf(focused):
                QTest.keyClick(focused, Qt.Key_Return)
            assert dialog.isVisible() and dialog.selection is None
            assert getattr(sim, dependency) is replacement
            message = detail_text(dialog) + "\n" + "\n".join(
                label.text() for label in dialog.findChildren(W.QLabel) if label.isVisible())
            assert "reopen" in message.lower()
            escape_dialog(dialog)

    @contextmanager
    def track_projection(**behavior):
        with patch.object(cutter_usage, "group_by_cutter", **behavior) as projector:
            if hasattr(feature_browser, "group_by_cutter"):
                with patch.object(feature_browser, "group_by_cutter", projector):
                    yield projector
            else:
                yield projector

    def failed_projection(dialog):
        if dialog.group_by_cutter.isEnabled():
            click(dialog.group_by_cutter)
        assert not dialog.group_by_cutter.isEnabled()
        controls(dialog, "ordinary")
        occurrences(dialog, range(21), selected=0)
        find(dialog, "#21")
        occurrences(dialog, (20,), selected=20)
        assert dialog.show_feature.isEnabled()
        escape_dialog(dialog)

    def plate_owner(plate):
        def browser(dialog):
            controls(dialog, "ordinary")
            occurrences(dialog, range(21))
            click(dialog.group_by_cutter)
            pick(dialog.group_table, 0)
            click(dialog.show_openings)
            find(dialog, "#21")
            occurrences(dialog, (20,), selected=20)
            pick(dialog.table, 0, double=True)
            assert dialog.selection == 20

        modal_run(lambda: click(plate.cam), (FeatureBrowser, browser))
        assert plate.target == 20 and plate.history.current.study is sim.study
        escape_dialog(plate)

    def switch_library(path):
        scroll_to(sim.lib)
        with patch.object(W.QFileDialog, "getOpenFileName", return_value=(str(path), "")) as picker:
            click(sim.lib)
        picker.assert_called_once()
        wait(lambda: not window.job)
        assert sim.library_path == path and sim.study.library is sim.library

    try:
        window.resize(*SIZES[0])
        window.show()
        window.activateWindow()
        QTest.qWait(60)

        def no_browser(dialog):
            assert dialog.query.hasFocus()
            assert not any(button is window.cam_button for _, button, _ in dialog.entries)
            dialog.query.setText("Browse features and tools")
            assert not dialog.results.count()
            QTest.keyClick(dialog.query, Qt.Key_Return)
            assert dialog.isVisible()
            escape_dialog(dialog)

        modal_run(lambda: QTest.keyClick(window, Qt.Key_K, Qt.ControlModifier),
                  (CommandDialog, no_browser))
        connect_library(window, paths[COPENHAGEN])
        send_drop(window, [C.QUrl.fromLocalFile(str(paths[PLATE]))], accepted=True)
        wait(lambda: not window.job)
        assert sim.study == studies[PLATE, COPENHAGEN] and sim.current() == 0
        click(sim.buttons[1])
        click(sim.view.cameras["Iso"])
        assert sim.scenes.currentWidget() is sim.view
        for width, height in SIZES:
            keyboard = width == 1440
            if window.inspector_button.isChecked() == keyboard:
                click(window.inspector_button)
            resize(window, width, height)
            assert sim.panel.isVisible() != keyboard
            sim.slider.setValue(STEPS // 3)
            before = snapshot()
            with track_projection(wraps=cutter_usage.group_by_cutter) as projector:
                open_browser(lambda dialog: check_plate(dialog, keyboard=keyboard, confirm=False),
                             command=keyboard)
                projector.assert_called_once_with(sim.study)
            assert snapshot() == before
            open_browser(lambda dialog: check_plate(dialog, keyboard=keyboard, confirm=True),
                         shortcut=keyboard)
            assert sim.scenes.currentWidget() is sim.view and sim.view.hasFocus()
            assert sim.current() == sim.view.index == 20 and sim.slider.value() == 20 * STEPS
            exact = sim.study.choices[20].hole
            assert sim.view.study is sim.study and sim.view._selected() is exact
            assert exact.key == "slot:59" and tuple(face + 1 for face in exact.faces) == (60, 61, 62, 63)
            assert id(sim.study) == before[2] and id(sim.library) == before[3]
            assert snapshot()[-1] == before[-1]
            capture(window, "returned-slot")
            sim.slider.setValue(STEPS // 3)

        def rail_transition(dialog, inspector):
            find(dialog, "#1")
            click(dialog.group_by_cutter)
            group_rows(dialog, PLATE, COPENHAGEN)
            pick(dialog.group_table, 0)
            click(dialog.show_openings)
            find(dialog, "#21")
            for width in (1150, 1149):
                resize(window, width, 780)
                assert sim.panel.isVisible() == inspector
                controls(dialog, "drill")
                assert dialog.query.text() == "#21"
                occurrences(dialog, (20,), selected=20)
                capture(dialog, f"transition-{'inspector' if inspector else 'collapsed'}")
            click(dialog.back_to_cutters)
            assert dialog.group_table.currentRow() == 0 and dialog.group_table.hasFocus()
            escape_dialog(dialog)

        resize(window, 1149, 780)
        for inspector in (True, False):
            if window.inspector_button.isChecked() != inspector:
                click(window.inspector_button)
            before = snapshot()
            open_browser(lambda dialog: rail_transition(dialog, inspector))
            assert snapshot() == before

        before = snapshot()
        for dependency in ("study", "library"):
            for drilled in (False, True):
                open_browser(lambda dialog: stale(dialog, drilled=drilled, dependency=dependency))
                assert snapshot() == before

        failure = ValueError("Cutter projection is unavailable.")
        with track_projection(side_effect=failure) as projector:
            open_browser(failed_projection)
            projector.assert_called_once_with(sim.study)
        assert snapshot() == before
        modal_run(lambda: click(window.plate_button), (PlateDialog, plate_owner))
        assert snapshot() == before

        resize(window, *SIZES[0])
        if not window.inspector_button.isChecked():
            click(window.inspector_button)
        switch_library(paths[VERK])
        assert window.open_path(paths[SENSOR], preview=True)
        wait(lambda: not window.job)
        assert sim.study == studies[SENSOR, VERK] and sim.current() == 0 and sim.recess.isVisible()
        sim.slider.setValue(STEPS // 3)
        for width, height in SIZES:
            resize(window, width, height)
            before = snapshot()
            open_browser(lambda dialog: check_sensor(dialog, SENSOR, VERK))
            assert snapshot() == before
        old = sim.study
        switch_library(paths[CARBIDE])
        assert sim.study == studies[SENSOR, CARBIDE] and sim.study is not old
        before = snapshot()
        open_browser(lambda dialog: check_sensor(dialog, SENSOR, CARBIDE), command=True)
        assert snapshot() == before

        def rev_holders(dialog):
            click(dialog.group_by_cutter)
            group_rows(dialog, REV, LANGMUIR)
            for position, row in enumerate((1, 3)):
                pick(dialog.group_table, position)
                record = exports[LANGMUIR][row - 1]
                evidence = detail_text(dialog)
                assert record["guid"].lower() in evidence
                assert record["holder"]["description"] in evidence and "segment" in evidence.lower()
            capture(dialog, "rev-holder")
            escape_dialog(dialog)

        switch_library(paths[LANGMUIR])
        assert window.open_path(paths[REV], preview=True)
        wait(lambda: not window.job)
        assert sim.study == studies[REV, LANGMUIR]
        for width, height in SIZES:
            resize(window, width, height)
            before = snapshot()
            open_browser(rev_holders)
            assert snapshot() == before
    finally:
        window.close()
        app.processEvents()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("plate", "rev", "floors", "fixtures", "libraries"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--pure", action="store_true", help="Run the projection checks without Qt")
    parser.add_argument("--views", type=Path, help="Fresh external directory for native evidence")
    args = parser.parse_args()
    if args.pure and args.views:
        parser.error("--views requires the native checks")
    paths = {PLATE: args.plate, REV: args.rev, SENSOR: args.floors / SENSOR, VERK: args.fixtures / VERK,
             **{name: args.libraries / name for name in (COPENHAGEN, CARBIDE, LANGMUIR)}}
    paths = {name: path.resolve(strict=True) for name, path in paths.items()}
    reader = Path(os.environ["QCAM_READER_PYTHON"])
    if not args.pure:
        assert os.environ.get("QT_QPA_PLATFORM") == "offscreen", "Use tools/quiet_check.py"
        runpy.run_path(str(ROOT / "launch.py"))["verify"]()
        if args.views:
            assert not args.views.resolve().is_relative_to(ROOT)
            args.views.mkdir(mode=0o700)
    verify_originals(paths)
    try:
        studies = check_pure(paths, reader)
        if not args.pure:
            with TemporaryDirectory(prefix="qcam-cutter-usage-") as folder:
                check_native(paths, reader, studies, Path(folder).resolve(), args.views)
    finally:
        verify_originals(paths)
    if not args.pure:
        print("PASS CAM cutter usage", flush=True)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions")
    main()

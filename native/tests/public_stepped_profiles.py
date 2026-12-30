"""Verify Design stepped profiles and receipt refusal on byte-pinned public STEP files."""
import argparse
from contextlib import contextmanager, nullcontext
from dataclasses import FrozenInstanceError, dataclass, replace
from hashlib import sha256
import json
from math import atan2, degrees, dist, isclose, pi
import os
from pathlib import Path
import re
import runpy
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT / "launch.py"))["verify"]()
sys.path.insert(0, str(ROOT))

from PySide6.QtTest import QTest
from qcam_core import part_review, regions, review_brief, stepped_profiles as profiles
from qcam_core.openings import scan_openings
from qcam_core.study_report import status_of
from qcam_native.hole_table import HoleTable
from qcam_native.qt_compat import Qt, QtCore as C, QtWidgets as W
from qcam_native.recovery import DraftShelf
from qcam_native.region_panel import RegionDialog
from qcam_native.workspace import MainWindow
from tests.public_hole_table import Check as HoleCheck
from tests.public_hole_table import coords, detail_vector, displayed, find, row_keys, row_text, select, selected
from tests.public_opening_navigation import cam_record, last_good
from tests.public_rim import click
from tests.public_workbench import modal, wait


PLATFORM = "MAGNETIC_PLATFORM.STEP"
BOTTOM = "COVERCHECK_BOTTOM.STEP"
SENSOR = "MINI-fsenzor-box.STEP"
COVER = "MINI-fsenzor-cover.STEP"
DOOR = "MINI-inspection-door.STEP"
KO = "Ko-Base.STEP"
REV = "REV-41-1793.STEP"
TOOLS = "Copenhagen.tools"
PINS = {
    PLATFORM: "013d70cf2cbebd0c58b35a6908193a5608f8e8195156de37cc795ee91bc13f7f",
    BOTTOM: "2b9b78c100c49496123c06c7da94850c7630f883134e8533d4165c1f7f530c39",
    SENSOR: "c8b06ef5271166c367d27be13e9c8f93a7ae07707033e4d23bd1ed5997285cb6",
    COVER: "e6391172f932b141483f7b8b1a0b560c4260ba1116e588873916ba0ecacb2bd5",
    DOOR: "fae711f6b62a2fd163d7db5607017f51038f1951b9969606643ead0b99b61d62",
    KO: "c52b54ae04da6d690318fe286540d6ee3036293ca82053d4bc976f185aafebf3",
    REV: "6cb0558f0fa0e3baa04ea75446422660dce1b5aa831cbd8addccf7b14f2af298",
    TOOLS: "dd4aa45bdd576dd5026334f9a27d2fd197107aadc14aaea92fb8551e8d8aa473",
}
SIZES = ((1024, 680), (1440, 900))
Z = (0., 0., 1.)
NEG_Z = (0., 0., -1.)
Y = (0., 1., 0.)
ZERO = (0., 0., 0.)
NUMBER = re.compile(r"[+−-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?")
FACES = re.compile(r"\bF(\d+)\b", re.IGNORECASE)


@dataclass(frozen=True)
class Expected:
    """One-based face labels and directed measurements from the N42 originals."""
    faces: tuple
    planes: tuple
    axis: tuple
    entry: tuple
    diameters: tuple
    depths: tuple

    @property
    def key(self):
        return f"profile:{self.faces[0] - 1}"

    @property
    def kind(self):
        return "counterbore" if len(self.faces) == 3 else "countersink"

    @property
    def angle(self):
        entry, pilot = self.diameters
        return degrees(2 * atan2(entry - pilot, 2 * self.depths[0]))


EXPECTED = {
    PLATFORM: (
        Expected((1, 3), (2, 79), Z, (9.00449790420559, 15.5858595365534, 7), (5.5, 2.5), (1.5, 3.5)),
        Expected((4, 5), (2, 79), Z, (8.9955013463689, -15.5910537016425, 7), (5.5, 2.5), (1.5, 3.5)),
        Expected((6, 7), (2, 79), Z, (-17.9999992505738, .00519416508893693, 7), (5.5, 2.5), (1.5, 3.5)),
    ),
    BOTTOM: (
        Expected((63, 69, 64), (29, 42), NEG_Z, (29.2080005066386, 15.1909116740637, -11.7),
                 (6., 4.8), (3., 4.5)),
    ),
    SENSOR: (
        Expected((56, 57), (45, 35), Z, (14.9999990463257, -10.0000000298023, 4.00000005960464),
                 (3.3594144955480814, 2.8), (4., 9.)),
        Expected((59, 58), (60, 35), Z, (-16.0000009536743, -13.5000000298023, -3.99999994039536),
                 (3.3621633388095638, 2.8), (2., 3.)),
        Expected((61, 62), (45, 35), Z, (-35.0000009536743, -9.00000002980232, 4.00000005960464),
                 (3.3594144955480814, 2.8), (4., 9.)),
        Expected((94, 95), (89, 137), Y, (0., -3.75000002980232, 0.),
                 (2.362163219600282, 1.7999998807907178), (2., 4.25)),
    ),
    COVER: (
        Expected((1, 3), (2, 11), Y, (-16.0000009536743, 8.00000005960464, 13.4999995231628),
                 (7.5, 6.5), (.8660254037844295, 2.13397459621557)),
    ),
    DOOR: (),
    KO: (),
    REV: (),
}
# (ordinary rows, supported ordinary datum keys) from the unchanged opening scan.
ORDINARY = {
    PLATFORM: (3, ()),
    BOTTOM: (3, ("feature:0", "feature:1")),
    SENSOR: (7, ("feature:1", "feature:2", "feature:3")),
    COVER: (3, ()),
    DOOR: (1, ()),
    KO: (4, ("feature:0", "feature:1", "feature:2", "feature:3")),
    REV: (3, ("feature:0", "feature:1", "feature:2")),
}


def verify_inputs(paths):
    assert set(paths) == set(PINS)
    for name, path in paths.items():
        assert path.is_file() and not path.is_symlink(), name
        assert sha256(path.read_bytes()).hexdigest() == PINS[name], name


def nearby(actual, expected, context):
    assert dist(actual, expected) <= 1e-6, (context, actual, expected)


def axial_bounds(body, expected, stage):
    """Check axis-aligned pinned walls directly from their indexed extents."""
    face = expected.faces[stage]
    bounds = body.index.items[f"face:{face - 1}"].bounds_mm
    axis_index = next(i for i, value in enumerate(expected.axis) if value)
    direction = expected.axis[axis_index]
    width_indices = [i for i in range(3) if i != axis_index]
    for i in width_indices:
        assert isclose((bounds[i] + bounds[i + 3]) / 2, expected.entry[i], abs_tol=1e-7)
        assert isclose(bounds[i + 3] - bounds[i], expected.diameters[stage], abs_tol=1e-7)
    top = expected.entry[axis_index] - direction * sum(expected.depths[:stage])
    bottom = top - direction * expected.depths[stage]
    nearby((bounds[axis_index], bounds[axis_index + 3]), sorted((top, bottom)), face)


def check_profile(body, report, actual, expected):
    assert actual.key == expected.key and actual.kind == expected.kind
    assert type(actual.faces) is tuple and tuple(face + 1 for face in actual.faces) == expected.faces
    assert all(type(face) is int for face in actual.faces)
    assert (actual.entry_face + 1, actual.exit_face + 1) == expected.planes
    shoulder = expected.faces[2] - 1 if len(expected.faces) == 3 else None
    assert actual.shoulder_face == shoulder
    assert actual.source_key == body.key and actual.geometry == body.index.geometry_digest
    assert actual.receipt_sha256 == sha256(body.regions).hexdigest()
    assert type(actual.entry_mm) is tuple and type(actual.axis) is tuple and type(actual.stages) is tuple
    nearby(actual.entry_mm, expected.entry, expected.key)
    nearby(actual.axis, expected.axis, expected.key)
    assert isclose(actual.depth_mm, sum(expected.depths), abs_tol=1e-7)
    entry, pilot = expected.diameters
    first, second = expected.depths
    taper = shoulder is None
    wide_area = (entry**2 + entry * pilot + pilot**2) / 3 if taper else entry**2
    assert isclose(actual.volume_mm3, pi * (wide_area * first + pilot**2 * second) / 4, abs_tol=1e-7)
    for i, stage in enumerate(actual.stages):
        assert stage.face == expected.faces[i] - 1
        assert stage.kind == ("cone" if taper and i == 0 else "cylinder")
        assert isclose(stage.start_diameter_mm, expected.diameters[i], abs_tol=1e-7)
        assert isclose(stage.end_diameter_mm, pilot if taper else expected.diameters[i], abs_tol=1e-7)
        assert isclose(stage.depth_mm, expected.depths[i], abs_tol=1e-7)
        axial_bounds(body, expected, i)
    target = actual.target()
    reader, = (row for row in report["openings"] if row["stages"][0]["face"] == expected.faces[0] - 1)
    assert target == reader
    target["entry_mm"][0] += 1
    target["axis"][2] = -1
    target["stages"][0]["face"] = -1
    assert actual.target() == reader
    try:
        actual.stages[0].depth_mm = 0
    except FrozenInstanceError:
        pass
    else:
        raise AssertionError("Profile stage is mutable")


def refuses(label, operation, *args):
    try:
        operation(*args)
    except ValueError:
        return
    raise AssertionError(f"{label} was accepted")


def receipt_variant(body, edit):
    """Change receipt metadata only. Keep source bytes, index and mesh untouched."""
    record = json.loads(body.regions)
    edit(record)
    return replace(body, regions=json.dumps(record, allow_nan=False).encode())


def openings_in(record):
    return record["staged"]["openings"]


def changed_depth(record):
    # Keep the reader's volume equation consistent so this exercises the new check.
    row = openings_in(record)[0]
    depth = row["stages"][1]["depth_mm"]
    row["stages"][1]["depth_mm"] = depth + .125
    row["volume_mm3"] += pi * 1.25**2 * .125


def swap_centers(record):
    first, second, _ = openings_in(record)
    first["entry_mm"], second["entry_mm"] = second["entry_mm"], first["entry_mm"]


def reverse_stages(record):
    openings_in(record)[0]["stages"].reverse()


def duplicate_owner(record):
    openings_in(record)[1]["stages"][1]["face"] = 2


def reverse_axis(record):
    candidate = openings_in(record)[0]
    candidate["axis"] = [-value for value in candidate["axis"]]


def wrong_shoulder(record):
    candidate, = openings_in(record)
    old = candidate["shoulder_face"]
    # Exchange the owned shoulder for an unrelated real plane while retaining
    # normal receipt face accounting.
    free = record["staged"]["unclassified"]
    assert 0 in free
    free.remove(0)
    free.append(old)
    free.sort()
    candidate["shoulder_face"] = 0


def check_refusals(platform, bottom, platform_rows, bottom_rows, base_datum, foreign_datum):
    valid = regions.inspect(platform)
    copy_swapped = receipt_variant(platform, swap_centers)
    checked = regions.inspect(copy_swapped)
    assert checked["staged"]["openings"][0]["entry_mm"] == valid["staged"]["openings"][1]["entry_mm"]
    copy_depth = receipt_variant(platform, changed_depth)
    assert regions.inspect(copy_depth)["staged"]["openings"][0]["stages"][1]["depth_mm"] > 3.6
    foreign_receipt = replace(platform, regions=bottom.regions)
    stale_index = replace(platform, index=replace(platform.index, geometry_digest="0" * 64))
    shoulder = receipt_variant(bottom, wrong_shoulder)
    for description, candidate in (
        ("exchanged same-size entries", copy_swapped),
        ("changed depth with matching volume", copy_depth),
        ("reversed stage order", receipt_variant(platform, reverse_stages)),
        ("duplicate pilot owner", receipt_variant(platform, duplicate_owner)),
        ("reversed outward axis", receipt_variant(platform, reverse_axis)),
        ("foreign receipt", foreign_receipt),
        ("wrong shoulder", shoulder),
        ("stale source digest", receipt_variant(platform, lambda r: r.update(sha256="0" * 64))),
        ("truncated receipt", replace(platform, regions=platform.regions[:-1])),
        ("stale index digest", stale_index),
        ("stale index contents", replace(platform, index=replace(platform.index, items={}))),
        ("assembly body", replace(platform, assembly_v2=True)),
    ):
        refuses(description, profiles.verified, candidate)
    for candidate in (replace(platform, regions=None),
                      receipt_variant(platform, lambda r: r.update(staged=None))):
        assert profiles.verified(candidate) is None
        assert profiles.datums(candidate, None) == ()
        refuses("absent observation with stale profile snapshot", profiles.datums, candidate, platform_rows)
    # Whitespace changes exact receipt identity while preserving every old decoded field.
    respaced = replace(platform, regions=platform.regions.rstrip() + b" \n")
    assert regions.inspect(respaced) == valid and respaced.regions != platform.regions
    updated = profiles.verified(respaced)
    assert updated[0].receipt_sha256 == sha256(respaced.regions).hexdigest()
    refuses("old snapshot against semantically equal receipt", profiles.datums, respaced, platform_rows)
    refuses("partial snapshot", profiles.datums, platform, platform_rows[:1])
    refuses("other part snapshot", profiles.datums, platform, bottom_rows)
    for description, datum in (
        ("foreign part datum", foreign_datum),
        ("foreign geometry datum", replace(base_datum, geometry="0" * 64)),
        ("old receipt datum", profiles.datums(respaced, updated)[0]),
        ("nonfinite datum", replace(base_datum, center=(float("inf"), 0., 0.))),
    ):
        refuses(description, profiles.coordinates, platform_rows[1], datum)
    assert regions.inspect(platform) == valid


def check_core(body):
    name = body.name
    assert body.key == "step:" + PINS[name]
    assert part_review.index_part(body.mesh, body.key) == body.index
    assert sha256(body.raw).hexdigest() == PINS[name]
    legacy = regions.inspect(body)["staged"]
    snapshot = profiles.verified(body)
    assert type(snapshot) is tuple and len(snapshot) == len(EXPECTED[name])
    ordinary = [row for row in scan_openings(body)
                if row.kind in ("Through hole", "Blind hole", "Bore segment")]
    count, ordinary_keys = ORDINARY[name]
    indexed = {row.key: row for row in ordinary if not row.reason}
    assert len(ordinary) == count and tuple(indexed) == ordinary_keys
    datums = profiles.datums(body, snapshot)
    if not snapshot:
        assert datums == ()
        return snapshot, datums
    assert tuple(datum.key for datum in datums) == (*[row.key for row in EXPECTED[name]], *ordinary_keys)
    for profile, expected in zip(snapshot, EXPECTED[name]):
        check_profile(body, legacy, profile, expected)
        for i, face in enumerate(expected.faces[:2]):
            assert profiles.member(snapshot, (face - 1,)) == (profile, i)
        invalid = [(), (True,), (float(profile.faces[0]),), profile.faces,
                   (profile.faces[0], profile.faces[0]), (profile.entry_face,), (profile.exit_face,),
                   (profile.faces[0], profile.entry_face)]
        if profile.shoulder_face is not None:
            invalid.append((profile.shoulder_face,))
        assert all(profiles.member(snapshot, faces) is None for faces in invalid), invalid
        assert profiles.member((profile, profile), (profile.faces[0],)) is None
        assert profiles.member(None, (profile.faces[0],)) is None
        position, spacing = profiles.coordinates(profile)
        nearby(position, expected.entry, profile.key)
        assert spacing is None
        expected_centers = [row.entry for row in EXPECTED[name]] + [row.center for row in indexed.values()]
        for datum, center in zip(datums, expected_centers):
            assert (datum.source_key, datum.geometry, datum.receipt_sha256) == (
                body.key, body.index.geometry_digest, profile.receipt_sha256)
            assert type(datum.center) is tuple
            nearby(datum.center, center, datum.key)
            delta = tuple(a - b for a, b in zip(expected.entry, center))
            observed, separation = profiles.coordinates(profile, datum)
            nearby(observed, delta, datum.key)
            assert isclose(separation, dist(expected.entry, center), abs_tol=1e-6)
            if name == PLATFORM and profile.key != datum.key:
                assert isclose(separation, 31.17691453624, abs_tol=1e-6)
            if profile.key == datum.key:
                assert observed == ZERO and separation == 0.
    return snapshot, datums


def datum_keys(dialog):
    assert dialog.datum.itemText(0) == "Model origin"
    return tuple(dialog.datum.itemData(i) for i in range(dialog.datum.count()))


def choose_datum(dialog, key):
    assert key in datum_keys(dialog), key
    dialog.datum.setCurrentIndex(dialog.datum.findData(key))
    assert dialog.datum.currentData() == key


def numbers(text):
    return [float(value.replace("−", "-")) for value in NUMBER.findall(text)]


def named_measurement(detail, name, expected, tolerance=1e-5):
    lines = [line for line in detail.splitlines() if name.casefold() in line.casefold()]
    assert any(abs(value - expected) <= tolerance for line in lines for value in numbers(line)), (
        name, expected, detail)


def visible_text(dialog):
    return " ".join(label.text() for label in dialog.findChildren(W.QLabel) if label.isVisible())


def preserved_state(window):
    draft = window.recovery.path
    if window.local_copy:
        assert draft.is_file()
    encoded = review_brief.encode(window.review_document(), window.stock, window.pin)
    return (last_good(window), encoded, draft.read_bytes() if draft.is_file() else None)


@contextmanager
def substituted_receipt(body, receipt):
    """Inject an independent bad reply while preserving the current body object."""
    old = body.regions
    object.__setattr__(body, "regions", receipt)
    try:
        yield
    finally:
        object.__setattr__(body, "regions", old)


def command_text(button, text):
    assert button.text() == text and button.accessibleName() == text


class Check(HoleCheck):
    def check_action(self, d, term, target=None):
        assert d.windowTitle() == "Find a command", d.windowTitle()
        wait(d.query.hasFocus)
        super().check_action(d, term, target)

    def capture(self, widget, name):
        self.app.processEvents()
        if isinstance(widget, HoleTable):
            button = widget.show_feature
            assert button.width() >= button.fontMetrics().horizontalAdvance(button.text()) + 12
            preview = widget.profile_section
            if widget.stepped.isChecked() and button.isEnabled():
                assert preview.isVisible() and preview.target and preview.selected is None
                assert preview.focusPolicy() == Qt.NoFocus
                if widget.datum.currentData() is not None:
                    for heading in ("Entry spacing from datum", "Entry ΔXYZ"):
                        cursor = widget.detail.document().find(heading)
                        assert not cursor.isNull()
                        rect = widget.detail.cursorRect(cursor)
                        assert 0 <= rect.top() <= rect.bottom() < widget.detail.viewport().height(), rect
            else:
                assert not preview.isVisible() and preview.target is None
        super().capture(widget, name)

    def read(self, path):
        w = self.w
        with patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Discard):
            assert w.open_path(path, preview=True), w.alert.text()
            wait(lambda: not w.job)
        assert w.brief_active and w.doc.primary.name == path.name
        assert w.doc.primary.key == "step:" + PINS[path.name]
        if w.simulation.active:
            w.simulation.leave()
        return w.doc.primary

    def section_and_pin(self):
        w = self.w
        if not w.inspector_button.isChecked():
            click(w.inspector_button)
        w.brief.summary()
        w.brief.quick_note.setText("Inspect wide entry across section")
        assert w.local_copy and w.doc.inspection.note == "Inspect wide entry across section"
        w.tools.section.setCurrentIndex(w.tools.section.findData("Z"))
        assert w.viewport.plane is not None
        click(w.tools.measure)
        pair = w.tools.pair
        for control, key in ((pair.a, "feature:0"), (pair.b, "feature:1")):
            assert control.findData(key) >= 0, key
            control.setCurrentIndex(control.findData(key))
        pair.name.setText("Independent indexed bores")
        click(pair.pin)
        pin, = w.review_document().inspection.pins
        assert (pin.start, pin.end, pin.name) == ("feature:0", "feature:1", "Independent indexed bores")
        assert w.viewport.measurement is not None and w.recovery.path.is_file()

    def check_unavailable_profiles(self, d):
        # The independent Slots mode remains usable on a single STEP solid
        # when the optional stepped-profile receipt is absent or invalid.
        assert d.bores.isVisible() and d.bores.isChecked() and d.bores.text() == "Indexed bores"
        assert d.slots.isVisible() and d.slots.isEnabled() and not d.slots.isChecked()
        assert d.slot_table is None and not d.stepped.isVisible()

    def check_bores(self, d, name):
        assert isinstance(d, HoleTable) and d.selection is None
        assert row_keys(d) and len(row_keys(d)) == ORDINARY[name][0]
        assert datum_keys(d) == (None, *ORDINARY[name][1])
        assert d.datum.currentData() is None
        command_text(d.show_feature, "Show feature")
        assert not d.profile_section.isVisible() and d.profile_section.target is None
        if EXPECTED[name]:
            assert d.bores.isCheckable() and d.bores.isChecked() and d.bores.isVisible()
            assert d.stepped.isCheckable() and not d.stepped.isChecked() and d.stepped.isVisible()
            assert d.bores.text() == "Indexed bores"
            assert d.stepped.text() == f"Stepped profiles ({len(EXPECTED[name])})"
            assert d.stepped.accessibleName() == "Stepped profiles"
        else:
            self.check_unavailable_profiles(d)

    def profile_table(self, d, name):
        assert d.stepped.isChecked() and not d.bores.isChecked()
        command_text(d.show_feature, "Inspect profile")
        assert d.detail.isReadOnly() and d.selection is None
        expected = EXPECTED[name]
        assert row_keys(d) == [row.key for row in expected]
        assert datum_keys(d) == (None, *[row.key for row in expected], *ORDINARY[name][1])
        assert d.datum.currentData() is None
        keys = [d.datum.itemText(i).split()[0] for i in range(1, d.datum.count())]
        assert len(keys) == len(set(keys))
        assert keys[:len(expected)] == [f"F{record.faces[0]}" for record in expected]
        assert d.table.columnCount() == 8
        for column, heading in enumerate(("Type", "Entry Ø", "Pilot Ø", "Total depth", "X", "Y", "Z", "Faces")):
            actual = d.table.horizontalHeaderItem(column).text()
            assert actual.casefold().startswith(heading.casefold()), (column, actual, heading)
        for record in expected:
            row = row_text(d, record.key)
            assert row[0].casefold() == record.kind
            for value, expected_value in zip(row[1:4], (*record.diameters, sum(record.depths))):
                displayed(value, expected_value)
            coords(d, record.key, record.entry)
            assert tuple(map(int, FACES.findall(row[7]))) == record.faces
            bounds = d.table.visualItemRect(d.table.item(row_keys(d).index(record.key), 7))
            text_width = d.table.fontMetrics().horizontalAdvance(row[7])
            assert bounds.width() >= text_width + 10, (d.width(), record.faces, bounds.width(), text_width)
        if ORDINARY[name][1]:
            wide_entry = d.datum.itemText(d.datum.findData(expected[0].key)).casefold()
            ordinary_entry = d.datum.itemText(d.datum.findData(ORDINARY[name][1][0])).casefold()
            assert ("entry" in wide_entry or expected[0].kind in wide_entry) and wide_entry != ordinary_entry
        self.fit(d, f"{Path(name).stem}-profiles")

    def detail(self, d, expected, delta=None, spacing=None):
        text = d.detail.toPlainText()
        assert expected.kind in text.casefold(), text
        detail_vector(text, ("entry",), expected.entry)
        detail_vector(text, ("axis",), expected.axis)
        assert set((*expected.faces, *expected.planes)) <= set(map(int, FACES.findall(text))), text
        for value in (*expected.diameters, *expected.depths):
            assert any(abs(value - candidate) <= 1e-5 for candidate in numbers(text)), (value, text)
        if expected.kind == "counterbore":
            assert "shoulder" in text.casefold(), text
        else:
            named_measurement(text, "angle", expected.angle)
        assert d.profile_section.isVisible() and d.profile_section.selected is None
        assert tuple(stage["face"] + 1 for stage in d.profile_section.target["stages"]) == expected.faces[:2]
        if delta is not None:
            coords(d, expected.key, delta)
            for column, axis in enumerate(("ΔX", "ΔY", "ΔZ"), 4):
                assert d.table.horizontalHeaderItem(column).text().startswith(axis)
            named_measurement(text, "spacing", spacing)
            assert "3D" in text and "datum" in text.casefold()

    def tab_to(self, dialog, target):
        for _ in range(40):
            if dialog.focusWidget() is target:
                break
            QTest.keyClick(dialog.focusWidget(), Qt.Key_Tab)
        assert target.hasFocus() and target.focusPolicy() != Qt.NoFocus, (
            target.accessibleName(), dialog.focusWidget().accessibleName(),
            self.app.focusWidget().accessibleName() if self.app.focusWidget() else None)

    def enter_mode(self, d, keyboard=False):
        if keyboard:
            wait(d.query.hasFocus)
            # Qt's exclusive group enters on the checked mode. Use its
            # directional navigation before activating an unchecked peer.
            self.tab_to(d, d.bores)
            QTest.keyClick(d.bores, Qt.Key_Right)
            assert d.stepped.hasFocus(), d.focusWidget().accessibleName()
            if not d.stepped.isChecked():
                QTest.keyClick(d.stepped, Qt.Key_Space)
        else:
            click(d.stepped)
        assert d.stepped.isChecked()

    def focused_child(self, dialog, trigger, record, *, transitions=False):
        before = preserved_state(self.w)
        modal(trigger, lambda child: self.geometry(child, dialog, record, transitions=transitions))
        assert self.app.activeModalWidget() is dialog and dialog.isVisible()
        assert dialog.selection is None and selected(dialog) == record.key
        assert dialog.focusWidget() is dialog.table, dialog.focusWidget()
        assert preserved_state(self.w) == before

    def geometry(self, child, parent, record, *, transitions=False):
        assert isinstance(child, RegionDialog) and child.parentWidget() is parent
        assert child.windowTitle() == "Design geometry"
        assert "design geometry" in (child.close_button.accessibleName() or child.close_button.toolTip()).casefold()
        assert child.body is self.w.doc.primary
        assert child.width() <= self.w.width() and child.height() <= self.w.height()
        expected_faces = tuple(face - 1 for face in record.faces)
        entries = [i for i, row in enumerate(child.entries)
                   if row.group == "Openings" and row.faces == expected_faces]
        assert len(entries) == 1 and child.current == entries[0]
        entry = child.entries[child.current]
        old_report = regions.inspect(child.body)["staged"]["openings"]
        source, = [row for row in old_report if row["stages"][0]["face"] == expected_faces[0]]
        assert entry.target == source
        assert child.selected is None and child.part._faces == set(expected_faces)
        assert child.pages.currentWidget() is child.canvas and child.local.isChecked()
        assert tuple(child.face.itemData(i) for i in range(child.face.count())) == (None, *expected_faces)
        assert all(control.isVisible() for control in (child.face, child.local, child.whole, child.close_button))
        self.capture(child, f"{Path(child.body.name).stem}-detail")

        for face in expected_faces[:2]:
            area = child.canvas.areas[face]
            point = area.boundingRect().center().toPoint()
            assert area.contains(C.QPointF(point)), face
            QTest.mouseClick(child.canvas, Qt.LeftButton, pos=point)
            assert child.selected == child.canvas.selected == face
            assert child.face.currentData() == face and child.part._faces == {face}

        child.face.setCurrentIndex(0)
        click(child.whole)
        assert child.pages.currentWidget() is child.part and child.part._faces == set(expected_faces)
        child.camera.setCurrentIndex(child.camera.findText("Entry"))
        child.camera.activated.emit(child.camera.currentIndex())
        assert child.camera.currentText() == "Entry"
        if len(expected_faces) == 3:
            shoulder = expected_faces[2]
            child.face.setCurrentIndex(child.face.findData(shoulder))
            assert child.selected == shoulder and child.part._faces == {shoulder}
            assert child.pages.currentWidget() is child.part and child.camera.currentText() == "Entry"
            assert child.face.currentText().startswith("F64 ")
        if transitions:
            previous_size = child.size()
            for width, sidebar, inspector in ((1099, 208, 253), (1100, 240, 285)):
                child.resize(width, child.height())
                self.app.processEvents()
                assert child.width() == width
                assert (child.sidebar.width(), child.inspector.width()) == (sidebar, inspector)
                assert child.current == entries[0] and child.pages.currentWidget() is child.part
            child.resize(previous_size)
            self.app.processEvents()
            assert child.size() == previous_size
        self.capture(child, f"{Path(child.body.name).stem}-part")
        if self.w.width() == 1024:
            QTest.keyClick(child.focusWidget(), Qt.Key_Escape)
        else:
            click(child.close_button)
        assert not child.isVisible()

    def platform(self, keyboard):
        w = self.w
        first, second, third = EXPECTED[PLATFORM]
        assert not w.simulation.library
        if keyboard != w.inspector_button.isChecked():
            click(w.inspector_button)
        if keyboard:
            w.brief.open_detail("geometry", picked="feature:8")
            assert w.doc.selection == "feature:8" and tuple(w.viewport._faces) == (2,)
        before = preserved_state(w)

        def inspect(d):
            self.check_bores(d, PLATFORM)
            assert "0 supported" in visible_text(d) and "3 unresolved" in visible_text(d)
            assert not d.show_feature.isEnabled()
            self.fit(d, "platform-indexed")
            find(d, "F3")
            assert selected(d) == "feature:8" and row_keys(d) == ["feature:8"]
            assert not d.precision.isEnabled()
            self.enter_mode(d, keyboard)
            assert selected(d) == first.key, "First switch follows the selected indexed F3"
            self.profile_table(d, PLATFORM)
            assert d.query.text() == "" and not d.precision.isChecked()
            if keyboard:
                self.tab_to(d, d.datum)
                QTest.keyClick(d.datum, Qt.Key_Down)
                assert d.datum.currentData() == first.key
            else:
                choose_datum(d, first.key)
            select(d, first.key)
            find(d, "F1", shortcut=True)
            assert row_keys(d) == [first.key]
            for query, keys in (
                ("F1", [first.key]), ("F10", []), ("F2", []), ("F79", []), ("F1 F5", []),
                ("countersink 5.5 F4 f5", [second.key]), ("F4 -31.17691", [second.key]),
            ):
                find(d, query)
                assert row_keys(d) == keys and d.datum.currentData() == first.key, query
                assert d.show_feature.isEnabled() == bool(keys)
                if not keys:
                    assert not d.profile_section.isVisible() and d.profile_section.target is None
                    self.assert_no_child(d, lambda: QTest.keyClick(d.query, Qt.Key_Return))
                    assert d.selection is None
            find(d, "")
            select(d, first.key)
            QTest.keyClick(d.table, Qt.Key_Down)
            assert selected(d) == second.key
            self.capture(d, "platform-spacing")
            click(d.precision)
            delta = (-.00899655783669, -31.1769132381959, 0.)
            self.detail(d, second, delta, 31.17691453624)
            self.capture(d, "platform-relative")
            assert "-31.17691" in d.detail.toPlainText()
            assert any(abs(value - delta[1]) < 1e-11 for value in numbers(d.detail.toPlainText()))
            find(d, "F4 F5")
            profile_state = d.query.text(), selected(d), d.datum.currentData(), d.precision.isChecked()
            click(d.bores)
            assert (d.query.text(), selected(d), d.datum.currentData(), d.precision.isChecked()) == (
                "F3", "feature:8", None, False)
            click(d.stepped)
            assert (d.query.text(), selected(d), d.datum.currentData(), d.precision.isChecked()) == profile_state
            if keyboard:
                if not d.query.hasFocus():
                    d.query.setFocus()
                self.focused_child(d, lambda: QTest.keyClick(d.query, Qt.Key_Return), second)
            else:
                self.focused_child(d, lambda: select(d, second.key, double=True), second, transitions=True)
            assert (d.query.text(), selected(d), d.datum.currentData(), d.precision.isChecked()) == profile_state
            QTest.keyClick(d.table, Qt.Key_Escape)
            assert d.isVisible() and not d.query.text()
            assert d.datum.currentData() == first.key and row_keys(d) == [first.key, second.key, third.key]
            QTest.keyClick(d.table, Qt.Key_Escape)
            assert not d.isVisible() and d.selection is None

        if keyboard:
            self.open_command("bore coordinates", inspect)
        else:
            self.open_button(inspect)
        self.focus_return(w.commands if keyboard else self.holes, w.viewport)
        assert preserved_state(w) == before

    def bottom(self, keyboard):
        w, sim = self.w, self.w.simulation
        record, = EXPECTED[BOTTOM]
        if w.inspector_button.isChecked() != keyboard:
            click(w.inspector_button)
        before = preserved_state(w)
        assert sim.current() == 1 and sim.slider.value() == 1375 and not sim.timer.isActive()
        assert not sim.active and sim.source is w.doc.primary

        def inspect(d):
            self.check_bores(d, BOTTOM)
            choose_datum(d, "feature:0")
            select(d, "feature:0")
            click(d.precision)
            find(d, "F63")
            assert selected(d) == "feature:2" and not d.show_feature.isEnabled()
            assert "unresolved" in d.detail.toPlainText().casefold()
            self.enter_mode(d, keyboard)
            self.profile_table(d, BOTTOM)
            choose_datum(d, "feature:1")
            self.detail(d, record, (0., 0., -7.5), 7.5)
            self.capture(d, "bottom-relative")
            find(d, "counterbore F63 F69 F64")
            assert row_keys(d) == [record.key]
            if keyboard:
                self.focused_child(d, lambda: QTest.keyClick(d.query, Qt.Key_Return), record)
            else:
                self.focused_child(d, lambda: click(d.show_feature), record, transitions=True)
            click(d.bores)
            assert selected(d) == "feature:2" and not d.show_feature.isEnabled()
            assert d.query.text() == "F63" and d.datum.currentData() == "feature:0"
            assert d.precision.isChecked()
            find(d, "F43 F44")
            assert row_keys(d) == ["feature:0"] and d.show_feature.isEnabled()
            find(d, "F69")
            assert row_keys(d) == ["feature:1"] and d.show_feature.isEnabled()
            click(d.stepped)
            assert d.datum.currentData() == "feature:1" and selected(d) == record.key
            assert d.query.text() == "counterbore F63 F69 F64"
            find(d, "")
            QTest.keyClick(d.query, Qt.Key_Escape)
            assert not d.isVisible() and d.selection is None

        if keyboard:
            self.open_command("hole table", inspect)
        else:
            self.open_button(inspect)
        self.focus_return(w.commands if keyboard else self.holes, w.viewport)
        assert preserved_state(w) == before

    def stale_activation(self, body):
        """Exercise live refusal while retaining the selected row and parent review."""
        w = self.w
        key = EXPECTED[PLATFORM][1].key

        def refuse(d, context):
            self.check_bores(d, PLATFORM)
            self.enter_mode(d)
            choose_datum(d, EXPECTED[PLATFORM][0].key)
            find(d, "F4")
            assert selected(d) == key and d.show_feature.isEnabled()
            with context(d):
                before = preserved_state(w)
                self.assert_no_child(d, lambda: QTest.keyClick(d.query, Qt.Key_Return))
                assert d.selection is None and selected(d) == key and d.query.text() == "F4"
                assert not d.show_feature.isEnabled()
                assert "reopen" in visible_text(d).casefold()
                assert not d.profile_section.isVisible() and d.profile_section.target is None
                assert preserved_state(w) == before
            QTest.keyClick(d.query, Qt.Key_Escape)
            QTest.keyClick(d.query, Qt.Key_Escape)
            assert not d.isVisible()

        replacement = replace(body)
        assert replacement is not body and replacement.regions == body.regions
        assert replacement.index == body.index and replacement.raw == body.raw

        def invalid_datum(d):
            # Leave the painted selection in place while substituting its user data.
            changed = d.datum.currentIndex()
            with C.QSignalBlocker(d.datum):
                d.datum.setItemData(changed, "profile:9999")
            return nullcontext()

        variants = (
            lambda _d: patch.object(w, "doc", replace(w.doc, primary=replacement)),
            lambda _d: substituted_receipt(body, receipt_variant(body, swap_centers).regions),
            lambda _d: substituted_receipt(body, body.regions.rstrip() + b" \n"),
            invalid_datum,
        )
        before = preserved_state(w)
        for context in variants:
            self.open_button(lambda d: refuse(d, context))
            assert preserved_state(w) == before

    def assert_no_child(self, parent, trigger):
        # Close an unexpected modal so a regression fails with an assertion
        # instead of leaving the serial test runner blocked in its event loop.
        timer = C.QTimer()
        timer.setSingleShot(True)
        unexpected = []

        def close():
            child = self.app.activeModalWidget()
            if child is not None and child is not parent:
                unexpected.append(child.windowTitle())
                child.reject()

        timer.timeout.connect(close)
        timer.start(100)
        try:
            trigger()
        finally:
            timer.stop()
        assert not unexpected and self.app.activeModalWidget() is parent and parent.isVisible(), unexpected

    def report_unavailable(self, body):
        w = self.w
        assert w.doc.primary is body
        for receipt in (None, receipt_variant(body, swap_centers).regions):
            with substituted_receipt(body, receipt):
                before = preserved_state(w)

                def inspect(d):
                    assert row_keys(d) == ["feature:6", "feature:7", "feature:8"]
                    assert datum_keys(d) == (None,) and not d.show_feature.isEnabled()
                    self.check_unavailable_profiles(d)
                    if receipt is not None:
                        assert "reopen" in visible_text(d).casefold()
                    QTest.keyClick(d.query, Qt.Key_Escape)
                    assert not d.isVisible()

                self.open_button(inspect)
                assert preserved_state(w) == before

    def damaged_bottom(self, body):
        """Malformed optional evidence must leave the two verified bores actionable."""
        receipt = receipt_variant(body, wrong_shoulder).regions
        with substituted_receipt(body, receipt):
            before = preserved_state(self.w)

            def inspect(d):
                self.check_unavailable_profiles(d)
                assert datum_keys(d) == (None, "feature:0", "feature:1")
                assert "reopen" in visible_text(d).casefold()
                for query, key in (("F43 F44", "feature:0"), ("F69", "feature:1")):
                    find(d, query)
                    assert row_keys(d) == [key] and d.show_feature.isEnabled()
                find(d, "F63")
                assert row_keys(d) == ["feature:2"] and not d.show_feature.isEnabled()
                find(d, "")
                QTest.keyClick(d.query, Qt.Key_Escape)
                assert not d.isVisible() and d.selection is None

            self.open_button(inspect)
            assert preserved_state(self.w) == before

    def transition(self):
        self.size(1149, 800)

        def inspect(d):
            self.enter_mode(d)
            record = EXPECTED[PLATFORM][1]
            choose_datum(d, EXPECTED[PLATFORM][0].key)
            find(d, "F4 F5")
            click(d.precision)
            state = d.query.text(), selected(d), d.datum.currentData(), d.precision.isChecked()
            self.fit(d, "platform-host-compact")
            self.size(1150, 800)
            assert state == (d.query.text(), selected(d), d.datum.currentData(), d.precision.isChecked())
            assert selected(d) == record.key
            self.fit(d, "platform-host-wide")
            QTest.keyClick(d.query, Qt.Key_Escape)
            QTest.keyClick(d.query, Qt.Key_Escape)

        self.open_button(inspect)

    def secondary(self, name):
        body = self.w.doc.primary
        legacy = regions.inspect(body)["staged"]
        assert name in (SENSOR, COVER, DOOR, KO, REV)
        before = preserved_state(self.w)

        def inspect(d):
            self.check_bores(d, name)
            if name in (SENSOR, COVER):
                self.enter_mode(d)
                self.profile_table(d, name)
            if name == SENSOR:
                first, second, _, side = EXPECTED[SENSOR]
                choose_datum(d, first.key)
                find(d, "F59 f58")
                assert row_keys(d) == [second.key]
                self.detail(d, second, (-31., -3.5, -8.), 32.20636583)
                assert not any(abs(value - 31.19695498) < 1e-5 for value in numbers(d.detail.toPlainText()))
                find(d, "F94 F95")
                assert selected(d) == side.key
                choose_datum(d, None)
                self.detail(d, side)
            elif name == COVER:
                record, = EXPECTED[COVER]
                assert [tuple(item["faces"]) for item in legacy["excluded"]] == [(49,), (50,)]
                assert all("multiple planar faces" in item["reason"] for item in legacy["excluded"])
                find(d, "F50")
                assert not row_keys(d) and not d.show_feature.isEnabled()
                find(d, "F1 F3")
                self.detail(d, record)
            elif name == DOOR:
                refusal, = legacy["excluded"]
                assert refusal["faces"] == [33, 34, 44] and "opposed" in refusal["reason"]
                assert not d.show_feature.isEnabled()
            elif name == KO:
                choose_datum(d, "feature:0")
                select(d, "feature:1")
                assert tuple(map(int, FACES.findall(row_text(d, "feature:1")[7]))) == (69, 70)
                named_measurement(d.detail.toPlainText(), "spacing", 99.90122810)
            elif name == REV:
                for datum, target, spacing in (("feature:0", "feature:1", 8.),
                                               ("feature:0", "feature:2", 8.),
                                               ("feature:1", "feature:2", 16.)):
                    choose_datum(d, datum)
                    select(d, target)
                    named_measurement(d.detail.toPlainText(), "spacing", spacing)
                assert sum(bool(choice.slot) for choice in self.w.simulation.study.choices) == 10
            find(d, "")
            QTest.keyClick(d.query, Qt.Key_Escape)
            assert not d.isVisible() and d.selection is None

        self.open_button(inspect)
        assert preserved_state(self.w) == before

    def reopen_review(self, folder):
        w = self.w
        path = folder / "retained.qbrief"
        before = preserved_state(w)
        saved = before[1]
        old_body = w.doc.primary
        original_review = w.review_document()
        with path.open("xb") as receipt:
            receipt.write(saved)
        with patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Discard):
            assert w.open_path(path, preview=True)
            wait(lambda: not w.job)
        assert w.doc.primary is not old_body and w.doc.primary.key == old_body.key
        assert w.doc.primary.raw == old_body.raw and w.doc.primary.index == old_body.index
        assert w.doc.inspection == original_review.inspection and w.doc.inspection.pins
        assert w.doc.selection == original_review.selection
        if w.simulation.active:
            w.simulation.leave()
        assert preserved_state(w)[1] == saved
        record, = EXPECTED[BOTTOM]
        before = preserved_state(w)

        def inspect(d):
            self.check_bores(d, BOTTOM)
            click(d.stepped)
            assert row_keys(d) == [record.key]
            QTest.keyClick(d.table, Qt.Key_Escape)
            assert not d.isVisible() and d.selection is None

        self.open_button(inspect)
        assert preserved_state(w) == before and path.read_bytes() == saved


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("floor_inputs", type=Path)
    parser.add_argument("rev_plate", type=Path)
    parser.add_argument("libraries", type=Path)
    parser.add_argument("--views", type=Path, help="New private capture directory")
    args = parser.parse_args()
    assert __debug__ and os.environ["QT_QPA_PLATFORM"] == "offscreen"
    assert Path.home().name.startswith("qcam-check-"), "Use tools/quiet_check.py"
    inputs = args.floor_inputs.absolute()
    library = args.libraries.absolute() / TOOLS
    paths = {name: inputs / name for name in EXPECTED if name != REV}
    paths.update({REV: args.rev_plate.absolute(), TOOLS: library})
    verify_inputs(paths)
    views = args.views.resolve() if args.views else None
    if views:
        excluded = (ROOT, inputs.resolve(), library.parent.resolve(), paths[REV].parent.resolve())
        assert not any(views.is_relative_to(root) for root in excluded), views
        views.mkdir(mode=0o700)

    app = W.QApplication([])
    assert app.platformName() == "offscreen"
    with TemporaryDirectory(prefix="qcam-stepped-profiles-") as scratch:
        folder = Path(scratch).resolve()
        shelf = DraftShelf(folder / "Drafts")
        w = MainWindow(reader_python=Path(os.environ["QCAM_READER_PYTHON"]), recovery=shelf.new())
        check = Check(app, w, views)
        try:
            w.show()
            w.activateWindow()
            check.size(*SIZES[0])
            platform = check.read(paths[PLATFORM])
            platform_rows, platform_datums = check_core(platform)
            check.platform(keyboard=True)
            check.size(*SIZES[1])
            check.platform(keyboard=False)
            check.stale_activation(platform)
            check.report_unavailable(platform)
            check.transition()
            print("PASS platform exact profiles, temporary datums, activation and stale refusal", flush=True)

            check.size(*SIZES[0])
            bottom = check.read(paths[BOTTOM])
            bottom_rows, bottom_datums = check_core(bottom)
            check_refusals(platform, bottom, platform_rows, bottom_rows, platform_datums[0], bottom_datums[0])
            assert w.open_path(library, preview=True)
            sim = w.simulation
            assert sim.library.sha256 == PINS[TOOLS] and sim.source is bottom and sim.active
            assert len(sim.study.choices) == 3
            assert tuple(choice.hole.faces for choice in sim.study.choices) == ((42, 43), (68,), (62,))
            assert tuple(status_of(choice) for choice in sim.study.choices[1:]) == ("full", "unsupported")
            nearby(sim.study.choices[1].hole.axis, Z, "ordinary F69 axis")
            assert profiles.member(bottom_rows, sim.study.choices[1].hole.faces) == (bottom_rows[0], 1)
            assert profiles.member(bottom_rows, sim.study.choices[2].hole.faces) == (bottom_rows[0], 0)
            sim.slider.setValue(1375)
            sim.show_scene(1)
            QTest.keyClick(sim.view, Qt.Key_Up)
            sim.leave()
            check.section_and_pin()
            w.viewport.look("Isometric")
            w.viewport._magnify(1.4)
            cam_before = cam_record(sim)
            for width, height in SIZES:
                check.size(width, height)
                # The host resize can change render caches. Freeze each modal's
                # Design and CAM state only after positioning the host.
                check.bottom(keyboard=width == 1024)
            assert cam_record(sim) == cam_before
            check.damaged_bottom(bottom)
            check.reopen_review(folder)
            print("PASS bottom directed counterbore, retained 1375 playhead and current-version review reopen",
                  flush=True)

            check.size(*SIZES[0])
            for name in (SENSOR, COVER, DOOR, KO, REV):
                body = check.read(paths[name])
                check_core(body)
                check.secondary(name)
            print("PASS pinned side openings, exclusions and ordinary bore controls", flush=True)
            print(f"Offscreen global focus observed after {sum(check.focus_events)} of "
                  f"{len(check.focus_events)} main modal dismissals. Logical focus checked for all.", flush=True)
        finally:
            with patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Discard):
                w.close()
            app.processEvents()
            verify_inputs(paths)


if __name__ == "__main__":
    main()

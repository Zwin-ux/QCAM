"""Verify signed slot coordinates and live ownership on pinned original STEP solids."""

from __future__ import annotations

import argparse
from copy import deepcopy
from dataclasses import FrozenInstanceError, replace
from math import copysign, dist, fsum, isfinite
import os
from pathlib import Path
import sys
from threading import Event
from types import MappingProxyType
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tests.public_opening_offsets import original_paths, reference_catalog, run_oracle
from tests.public_plane_measure import (
    BASE, BOTTOM, DISPLAY, DOOR, EMPTY_REVIEW_SHA, LONG, ORIGINALS,
    PINNED_REVIEW_SHA, PLATFORM, READER_SHA, REV, SENSOR_BOX, SENSOR_COVER,
    SHORT, TOP, digest, near, refused, verify_inputs,
)

TOL = 1e-8
ZERO = (0., 0., 0.)
SLOT_KINDS = ("Through slot", "Blind slot")
ROUND_KINDS = ("Through hole", "Blind hole", "Pilot hole")

# Frozen N47 identities plus ordered rim and opposing support planes from
# the analytical oracle. All face labels in these constants are one-based.
THROUGH = {SHORT: (2, 23, 2.5), LONG: (2, 80, 2.5), REV: (5, 48, 3.)}
COUNTS = {
    SHORT: (12, 9), LONG: (40, 29), REV: (10, 3), PLATFORM: (6, 0),
    BOTTOM: (0, 2), SENSOR_BOX: (0, 3), BASE: (0, 4), DOOR: (0, 0),
    DISPLAY: (0, 2), SENSOR_COVER: (0, 0), TOP: (0, 1),
}
FIXED = {
    SHORT: (
        ("slot:0", (1, 28, 29, 30), 2, (1., 0., 0.),
         4., 8.686291501015, (-21.5, 24., -35.156854249492)),
        ("slot:2", (3, 21, 50, 51), 2, (1., 0., 0.),
         4., 4.686291501015, (-21.5, 8.242640687119, -13.257359312881)),
    ),
    LONG: (
        ("slot:0", (1, 63, 160, 161), 2, (1., 0., 0.),
         4., 4.686291501015, (-21.5, 135.757359312881, -29.742640687119)),
    ),
    REV: (
        ("slot:0", (1, 2, 3, 4), 5, (1., 0., 0.),
         3.2, 5.372088326299, (22.5, 7.892304845413, 3.5)),
    ),
    PLATFORM: (
        ("feature:5", (81, 28, 29, 30, 31), 2, (0., 0., 1.),
         6.35, 26.5, (24.130247902114, -13.931605121898, 7.)),
    ),
}
FIXED_DIFFERENCES = (
    (SHORT, "slot:0", "feature:1", (0., 8., -29.656854249492), 30.716917227737),
    (SHORT, "slot:2", "slot:0", (0., -15.757359312881, 21.899494936612), 26.979293003967),
    (REV, "slot:0", "feature:0", (3., 7.892304845413, 3.5), 9.139938499407),
    (PLATFORM, "feature:5", "feature:4", (0., -27.863210243795, 0.), 27.863210243795),
    (SHORT, "slot:0", "slot:0", ZERO, 0.),
)


def vector(actual, expected, label):
    assert type(actual) is tuple and len(actual) == 3, label
    assert all(type(x) in (int, float) and isfinite(x) for x in actual), label
    near(dist(actual, expected), 0., TOL, label)


def differences(center, reference):
    if reference is None:
        return tuple(center), None
    delta = tuple(a - b for a, b in zip(center, reference, strict=True))
    return delta, dist(center, reference)


def analytic_rows(reader, name, path, body):
    reference = run_oracle(reader, name, path, reference_catalog(name, body))
    slots = tuple(row for row in reference["entries"] if row["kind"] in SLOT_KINDS)
    bores = tuple(row for row in reference["entries"] if row["kind"] in ROUND_KINDS)
    assert (len(slots), len(bores)) == COUNTS[name], name
    by_key = {row["key"]: row for row in reference["entries"]}
    for key, faces, support, axis, width, length, center in FIXED.get(name, ()):
        row = by_key[key]
        assert tuple(i + 1 for i in row["faces"]) == faces, (name, key)
        assert row["supports"] == [support - 1], (name, key)
        near(dist(row["axis"], axis), 0., TOL, (name, key, "axis"))
        near(dist(row["center_mm"], center), 0., TOL, (name, key, "center"))
        near(row["size_mm"], width, TOL, (name, key, "width"))
        near(row["length_mm"], length, TOL, (name, key, "length"))

    for row in slots:
        if row["kind"] == "Through slot":
            support, opposite, depth = THROUGH[name]
            assert row["supports"] == [support - 1] and opposite - 1 not in row["faces"]
            signed = -row["signed"][reference["planes"].index(opposite - 1)]
        else:
            assert row["supports"] == [1], (name, row["key"])
            floor = row["faces"][0]
            signed, depth = row["signed"][reference["planes"].index(floor)], 2.2
        near(signed, depth, TOL, (name, row["key"], "support to floor/opposite rim"))
        row["depth_mm"] = signed

    for original, key, datum, delta, distance in FIXED_DIFFERENCES:
        if name == original:
            actual, mm = differences(by_key[key]["center_mm"], by_key[datum]["center_mm"])
            near(dist(actual, delta), 0., TOL, (name, key, datum))
            near(mm, distance, TOL, (name, key, datum))
    return slots, bores, by_key


def check_entries(name, body, table, slots, bores, by_key):
    from qcam_core import obrounds, openings, slot_coordinates

    assert table.body is body and table.validate() is None, name
    assert type(table.entries) is tuple and type(table.datums) is tuple, name
    assert len(table.entries) == len(slots) and len(table.datums) == len(slots) + len(bores), name
    assert all(a is b for a, b in zip(table.entries, table.datums[len(bores):], strict=True)), name
    scanned = {row.key: row for row in (*openings.scan_openings(body), *obrounds.scan_slots(body))}
    claimed = set()
    for entry, row in zip(table.datums, (*bores, *slots), strict=True):
        label = (name, row["key"])
        assert type(entry) is slot_coordinates.Entry and not hasattr(entry, "__dict__"), label
        assert entry.key == row["key"] and table.entry(entry.key) is entry, label
        assert type(entry.faces) is tuple and all(type(face) is int for face in entry.faces), label
        assert entry.faces == tuple(row["faces"]), label
        assert not claimed.intersection(entry.faces) and not claimed.intersection(row["supports"]), label
        assert not set(entry.faces).intersection(row["supports"]), label
        claimed.update(entry.faces)
        for face in entry.faces:
            assert body.index.items[f"face:{face}"].face_ids == (face,), label
        observed = scanned[entry.key]
        assert type(entry.opening) is type(observed) and entry.opening == observed, label
        assert not entry.opening.reason, label
        kind = "Through hole" if row["kind"] == "Pilot hole" else row["kind"]
        assert entry.kind == kind, label
        vector(entry.center_mm, row["center_mm"], (*label, "center"))
        vector(entry.axis, row["axis"], (*label, "axis"))
        near(dist(entry.axis, ZERO), 1., TOL, (*label, "unit axis"))
        assert isfinite(entry.depth_mm) and entry.depth_mm > 0, label
        if kind in SLOT_KINDS:
            surfaces = tuple(body.mesh["faces"][i]["kind"] for i in entry.faces)
            assert surfaces.count("Cylinder") == 2, label
            if kind == "Through slot":
                assert type(entry.opening) is obrounds.Slot, label
                assert len(entry.faces) == 4 and surfaces.count("Plane") == 2, label
                assert entry.key not in body.index.items, label
            else:
                assert type(entry.opening) is openings.Recess, label
                assert len(entry.faces) == 5 and surfaces.count("Plane") == 3, label
                assert surfaces[0] == "Plane", label
                assert body.index.items[entry.key].face_ids == entry.faces, label
            assert 0 < entry.width_mm < entry.length_mm, label
            near(entry.width_mm, row["size_mm"], TOL, (*label, "width"))
            near(entry.length_mm, row["length_mm"], TOL, (*label, "overall length"))
            near(entry.depth_mm, row["depth_mm"], TOL, (*label, "depth"))
            near(entry.opening.span, row["length_mm"] - row["size_mm"], TOL, (*label, "span"))
            near(dist(entry.opening.direction, ZERO), 1., TOL, (*label, "unit direction"))
            dot = fsum(a * b for a, b in zip(entry.axis, entry.opening.direction, strict=True))
            near(dot, 0., TOL, (*label, "direction in rim"))
        else:
            assert kind in ROUND_KINDS and type(entry.opening) is openings.Opening, label
            assert entry.width_mm is None and entry.length_mm is None, label
            assert body.index.items[entry.key].face_ids == entry.faces, label
            near(entry.depth_mm, observed.depth, TOL, (*label, "round depth"))

    issued = {entry.key for entry in table.datums}
    for key in (scanned.keys() | by_key.keys()) - issued:
        row = scanned.get(key)
        assert row is None or row.reason or row.kind not in (*SLOT_KINDS, *ROUND_KINDS), (name, key)
        refused((name, key, "excluded reference"), table.entry, key)
    for entry in table.datums[:len(bores)]:
        refused((name, entry.key, "round datum as target"), table.measure, entry)


def check_measurements(name, table, slots, by_key):
    from qcam_core.slot_coordinates import Reading

    count = 0
    for datum in (None, *table.datums):
        rows = table.rows(datum)
        reference = None if datum is None else by_key[datum.key]["center_mm"]
        assert type(rows) is tuple and len(rows) == len(slots), name
        for entry, row, expected in zip(table.entries, rows, slots, strict=True):
            label = (name, entry.key, None if datum is None else datum.key)
            delta, distance = differences(expected["center_mm"], reference)
            assert type(row) is Reading and not hasattr(row, "__dict__"), label
            assert row.entry is entry and row.datum is datum, label
            vector(row.delta_mm, delta, (*label, "XYZ"))
            if distance is None:
                assert row.distance_mm is None, label
            else:
                assert isfinite(row.distance_mm), label
                near(row.distance_mm, distance, TOL, (*label, "3D distance"))
            if datum is entry:
                assert row.delta_mm == ZERO and row.distance_mm == 0., label
                assert all(copysign(1., d) == 1. for d in (*row.delta_mm, row.distance_mm)), label
            count += 1
        if rows:
            for row in (rows[0], rows[-1]):
                single = table.measure(row.entry, datum)
                assert single == row and single.entry is row.entry and single.datum is datum, name
    return count


def check_handles(short, long, reloaded, bottom, empty=None):
    from qcam_core.slot_coordinates import Entry, Table

    table, other, reload_table, foreign = (Table(body) for body in (short, short, reloaded, long))
    assert reloaded is not short and reloaded.key == short.key and reloaded.raw == short.raw
    slot, bore = table.entry("slot:0"), table.entry("feature:1")
    previous = table.measure(slot, bore)
    for owner, field, value in (
        (slot, "opening", bore.opening), (previous, "delta_mm", ZERO),
    ):
        try:
            setattr(owner, field, value)
        except FrozenInstanceError:
            pass
        else:
            raise AssertionError((field, "issued value is mutable"))
    for field, value in (("body", long), ("entries", ()), ("datums", ())):
        try:
            setattr(table, field, value)
        except AttributeError:
            pass
        else:
            raise AssertionError((field, "issued table property is writable"))

    for label, target, datum in (
        ("copies", replace(slot), replace(bore)),
        ("constructed handles", Entry(slot.opening), Entry(bore.opening)),
        ("same body in another table", other.entry(slot.key), other.entry(bore.key)),
        ("same bytes reimported", reload_table.entry(slot.key), reload_table.entry(bore.key)),
        ("different model with the same key", foreign.entry(slot.key), foreign.entry(bore.key)),
        ("key strings in place of handles", slot.key, bore.key),
    ):
        refused((label, "target"), table.measure, target, bore)
        refused((label, "datum"), table.measure, slot, datum)
        refused((label, "batch"), table.rows, datum)
        assert table.measure(slot, bore) == previous and table.validate() is None, label
    for key in ("slot:9999", "Slot:0", "slot:00", "slot:0 ", "face:0", "F1", "", None, 0, []):
        refused(("invalid key", key), table.entry, key)
    refused("missing target", table.measure, None, bore)

    # This compound profile has one admitted local bore entry and no slot rows.
    blank = Table(bottom)
    pilot = blank.entry("feature:1")
    assert pilot.faces == (68,) and pilot.kind == "Through hole"
    assert blank.entries == blank.rows() == blank.rows(pilot) == ()
    refused("wide compound profile datum", blank.entry, "profile:62")
    refused("empty slots must still validate their datum", blank.rows, slot)
    if empty is not None:
        body = replace(empty)
        bare = Table(body)
        assert bare.entries == bare.datums == bare.rows() == ()
        refused("fully empty table must still validate its datum", bare.rows, pilot)
        set_field(body, "index", replace(body.index))
        refused("fully empty table must still validate its body", bare.rows)
    assert table.measure(slot, bore) == previous


def set_field(obj, field, value):
    """Return the previous field value when perturbing a frozen import record."""
    prior = getattr(obj, field)
    object.__setattr__(obj, field, value)
    return prior


def check_stale(short, long, platform):
    from qcam_core.slot_coordinates import Table

    body = replace(short, mesh=deepcopy(short.mesh))
    table = Table(body)
    slot, bore = table.entry("slot:0"), table.entry("feature:1")
    original = table.measure(slot, bore)
    def stale(label):
        refused(label, table.validate)
        refused(label, table.rows, bore)
        refused(label, table.measure, slot, bore)

    fresh_bytes = memoryview(body.raw).tobytes()
    assert fresh_bytes == body.raw and fresh_bytes is not body.raw
    mapping = dict(body.index.items)
    mapping["face:0"] = mapping["face:9"]
    for obj, field, invalid in (
        (body, "assembly_v2", True),
        (body, "raw", fresh_bytes),
        (body, "raw", long.raw),
        (body, "mesh", deepcopy(body.mesh)),
        (body, "index", replace(body.index)),
        (body.index, "items", MappingProxyType(mapping)),
        (body.index, "geometry_digest", long.index.geometry_digest),
        (body.index, "source_key", long.key),
    ):
        prior = set_field(obj, field, invalid)
        try:
            stale(field)
        finally:
            set_field(obj, field, prior)

    face = body.mesh["faces"][slot.faces[0]]
    previous_area = face["area"]
    try:
        face["area"] = previous_area + 1.
        stale("changed in-place wall geometry with same source")
        refused("changed geometry at issue", Table, body)
    finally:
        face["area"] = previous_area

    fresh = Table(body)
    assert fresh.measure(fresh.entry(slot.key), fresh.entry(bore.key)) == original
    remapped = dict(platform.index.items)
    blind = remapped["feature:5"]
    remapped["feature:5"] = replace(blind, face_ids=blind.face_ids[::-1])
    refused("changed blind floor/wall order", Table,
            replace(platform, index=replace(platform.index, items=MappingProxyType(remapped))))
    refused("unsupported assembly at issue", Table, replace(short, assembly_v2=True))
    no_receipts = Table(replace(short, regions=None, planes=None, plane_stamp=None))
    assert no_receipts.measure(no_receipts.entry(slot.key), no_receipts.entry(bore.key)) == original


def check_scanner_contract(short, platform):
    from qcam_core import obrounds, openings, slot_coordinates

    raw_slots = obrounds.scan_slots(short)
    raw_openings = openings.scan_openings(short)
    slot = raw_slots[0]
    # Replace only F28 with its actual F2 mouth plane. The same key and
    # four-face count would otherwise allow the mouth plane as a side wall.
    assert slot.faces == (0, 27, 28, 29)
    assert short.mesh["faces"][27]["kind"] == short.mesh["faces"][1]["kind"] == "Plane"
    mouth_as_wall = replace(slot, faces=(0, 1, 28, 29))
    # Keep the slot key and wall types while claiming the indexed F10 cylinder.
    assert short.mesh["faces"][9]["kind"] == "Cylinder"
    cap = next(face for face in slot.faces[1:] if short.mesh["faces"][face]["kind"] == "Cylinder")
    bore_as_wall = replace(slot, faces=tuple(sorted(9 if face == cap else face for face in slot.faces)))
    with patch.object(obrounds, "scan_slots", return_value=raw_slots) as scan_slots:
        with patch.object(openings, "scan_openings", return_value=raw_openings) as scan_openings:
            table = slot_coordinates.Table(short)
            entry = table.entry(slot.key)
            assert entry.opening is slot
            assert table.entry("feature:1").opening is raw_openings[1]
            with patch.object(type(table), "validate", autospec=True, side_effect=type(table).validate) as validate:
                assert table.rows(entry)[0].entry is entry
                validate.assert_called_once_with(table)
                validate.reset_mock()
                assert table.measure(entry, entry).distance_mm == 0.
                validate.assert_called_once_with(table)
        scan_slots.assert_called_once_with(short)
        scan_openings.assert_called_once_with(short)

    for label, claims in (
        ("duplicate key", (*raw_slots, slot)),
        ("competing face ownership", (*raw_slots, replace(slot, key="slot:9998"))),
        ("missing wall", (replace(slot, faces=slot.faces[:-1]), *raw_slots[1:])),
        ("out-of-range wall", (replace(slot, faces=(*slot.faces[:-1], 9998)), *raw_slots[1:])),
        ("mouth support as wall", (mouth_as_wall, *raw_slots[1:])),
        ("round face as wall", (bore_as_wall, *raw_slots[1:])),
        ("nonfinite center", (replace(slot, center=(float("nan"), 0., 0.)), *raw_slots[1:])),
        ("nonunit axis", (replace(slot, axis=(2., 0., 0.)), *raw_slots[1:])),
        ("zero depth", (replace(slot, depth=0.), *raw_slots[1:])),
        ("zero width", (replace(slot, diameter=0.), *raw_slots[1:])),
        ("overall length equals width", (replace(slot, span=0.), *raw_slots[1:])),
    ):
        with patch.object(obrounds, "scan_slots", return_value=claims):
            refused(label, slot_coordinates.Table, short)

    excluded = replace(slot, reason="The end walls could not be verified.")
    with patch.object(obrounds, "scan_slots", return_value=(excluded, *raw_slots[1:])):
        table = slot_coordinates.Table(short)
        refused("rejected scanner row", table.entry, slot.key)
        assert len(table.entries) == len(raw_slots) - 1

    blind_records = openings.scan_openings(platform)
    blind = next(row for row in blind_records if row.key == "feature:5")
    for label, invalid in (
        ("blind floor omitted", replace(blind, faces=blind.faces[1:])),
        ("blind floor not first", replace(blind, faces=blind.faces[::-1])),
        ("blind overall length equals width", replace(blind, length=blind.width)),
    ):
        with patch.object(openings, "scan_openings",
                          return_value=tuple(invalid if row is blind else row for row in blind_records)):
            refused(label, slot_coordinates.Table, platform)
    assert len(slot_coordinates.Table(short).entries) == len(raw_slots)
    assert len(slot_coordinates.Table(platform).entries) == COUNTS[PLATFORM][0]


def check_review(short):
    from qcam_core import inspection, review_brief, setup_project
    from qcam_core.slot_coordinates import Table

    body = replace(short, name=SHORT)
    project = setup_project.new_project(body)
    pin = inspection.Spacing.make(body, "feature:0", "feature:1", name="Datum check")
    state = inspection.Inspection(section="Y", note="Check skins", explicit_measurements=True, pins=(pin,))
    pinned = replace(project, selection="face:1", inspection=state)
    plain, saved = review_brief.encode(project, None), review_brief.encode(pinned, None)
    assert digest(plain) == EMPTY_REVIEW_SHA and digest(saved) == PINNED_REVIEW_SHA
    table = Table(body)
    slot, bore = table.entry("slot:0"), table.entry("feature:1")
    assert table.measure(slot, bore) in table.rows(bore)
    refused("review's copied datum", table.rows, replace(bore))
    assert review_brief.encode(project, None) == plain
    assert review_brief.encode(pinned, None) == saved


def main():
    from qcam_core import setup_project

    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("SHORT_STEP", "LONG_STEP", "RECESSES", "REV_STEP"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--extra", metavar="WORKBENCH", type=Path)
    args = parser.parse_args()
    files = original_paths(args.SHORT_STEP, args.LONG_STEP, args.RECESSES, args.REV_STEP, args.extra)
    reader = Path(os.environ["QCAM_READER_PYTHON"])
    assert __debug__ and reader.is_absolute() and reader.is_file()
    engine = ROOT / "qcam_geometry" / "step_engine.py"
    verify_inputs(files)
    assert digest(engine.read_bytes()) == READER_SHA
    try:
        bodies = {name: setup_project.import_step(path, reader, Event()) for name, path in files.items()}
        expected = {name: analytic_rows(reader, name, path, bodies[name]) for name, path in files.items()}

        from qcam_core.slot_coordinates import Table

        readings = 0
        for name, body in bodies.items():
            assert body.key == "step:" + ORIGINALS[name][0] and digest(body.raw) == ORIGINALS[name][0], name
            table = Table(body)
            check_entries(name, body, table, *expected[name])
            slots, _, by_key = expected[name]
            readings += check_measurements(name, table, slots, by_key)
        assert readings == 3246, readings
        reloaded = setup_project.import_step(files[SHORT], reader, Event())
        check_handles(bodies[SHORT], bodies[LONG], reloaded, bodies[BOTTOM], bodies.get(DOOR))
        check_stale(bodies[SHORT], bodies[LONG], bodies[PLATFORM])
        check_scanner_contract(bodies[SHORT], bodies[PLATFORM])
        check_review(bodies[SHORT])
    finally:
        verify_inputs(files)
        assert digest(engine.read_bytes()) == READER_SHA
    assert not any(name.partition(".")[0] in {"OCP", "PySide6", "qcam_native"} for name in sys.modules)
    print(f"Verified {readings} slot readings on {len(files)} original STEP solids.")
    print("PASS slot coordinates")


if __name__ == "__main__":
    main()

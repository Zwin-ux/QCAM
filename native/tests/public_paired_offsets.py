"""Check the ordered, signed opening offsets on pinned original STEP solids."""

from __future__ import annotations

import argparse
from copy import deepcopy
from dataclasses import FrozenInstanceError, replace
from itertools import combinations
import json
from math import fsum, isfinite
import os
from pathlib import Path
import sys
from threading import Event
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tests.public_opening_offsets import COUNTS, original_paths, reference_catalog, run_oracle
from tests.public_plane_measure import (
    BASE, BOTTOM, DISPLAY, DOOR, EMPTY_REVIEW_SHA, LONG, ORIGINALS, PINNED_REVIEW_SHA,
    PLATFORM, READER_SHA, REV, SENSOR_BOX, SENSOR_COVER, SHORT, TOP,
    digest, near, refused, run_python, verify_inputs,
)

TOL = 1e-8
PERPENDICULAR = 1e-12

# N46 contract values use one-based face IDs and the stated datum order.
# Each part supplies the pair count, selected datum pair and fixed opening examples.
FIXED = {
    SHORT: (156, (27, 25), (
        ("feature:1", (10,), (-16., -8.)),
        ("slot:0", (1, 28, 29, 30), (-24., -37.656854249492)),
        ("slot:2", (3, 21, 50, 51), (-8.242640687119, -15.757359312881)),
    )),
    LONG: (1052, (61, 60), (
        ("slot:0", (1, 63, 160, 161), (-8.242640687119, -32.242640687119)),
    )),
    REV: (76, (48, 2), (
        (None, (11,), (0., 8.340525223633)),
        ("slot:0", (1, 2, 3, 4), (-3., 1.6)),
    )),
    BOTTOM: (555, (64, 8), (
        ("profile:62", (63, 69, 64), (3., 2.332118980975)),
        ("feature:1", (69,), (-4.5, 2.332118980975)),
    )),
    PLATFORM: (378, (81, 28), (
        ("feature:5", (81, 28, 29, 30, 31), (2.2, 3.175)),
    )),
    SENSOR_BOX: (2350, (89, 2), (
        ("profile:93", (94, 95), (0., -4.101219963085)),
    )),
    BASE: (249, (46, 32), (
        ("feature:2", (67, 68), (0., -85.178499627232)),
    )),
    DOOR: (68, (4, 11), ()),
    DISPLAY: (3123, (78, 1), (
        (None, (138,), (0., -14.58)),
    )),
    SENSOR_COVER: (673, (2, 5), (
        ("profile:0", (1, 3), (0., -14.5)),
    )),
    TOP: (800, (38, 1), (
        (None, (84,), (0., .947929231188)),
    )),
}
DISPLAY_MOUTH_PAIR = (46, 1)
DISPLAY_MOUTH_ROWS = (
    ("profile:168", (169, 163, 164), (0., -16.07)),
    ("feature:1", (163,), (-9.27, -16.07)),
)


def normal_dot(first, second):
    return abs(fsum(a * b for a, b in zip(first["normal"], second["normal"], strict=True)))


def projection(center, plane):
    return fsum(n * (c - p) for n, c, p in zip(plane["normal"], center, plane["point_mm"], strict=True))


def check_examples(name, planes, rims, faces, examples):
    a, b = faces
    assert normal_dot(planes[a], planes[b]) <= PERPENDICULAR, (name, faces)
    for key, owned_faces, expected in examples:
        row, = (row for row in rims["entries"] if tuple(i + 1 for i in row["faces"]) == owned_faces)
        if key is not None:
            assert row["key"] == key, (name, owned_faces, row["key"], key)
        for face, value in zip(faces, expected, strict=True):
            near(projection(row["center_mm"], planes[face]), value, TOL, (name, owned_faces, face))


def check_oracle(name, planes, rims):
    count, faces, examples = FIXED[name]
    assert [face - 1 for face in planes] == rims["planes"], name
    actual = sum(normal_dot(a, b) <= PERPENDICULAR for a, b in combinations(planes.values(), 2))
    assert actual == count, (name, actual, count)
    check_examples(name, planes, rims, faces, examples)
    if name == DISPLAY:
        # Independently pinned +X mouth at X -25.66 and +Y plane at Y 65.03.
        check_examples(name, planes, rims, DISPLAY_MOUTH_PAIR, DISPLAY_MOUTH_ROWS)
    return actual


def check_reading(reading, datum, entry, signed, label):
    from qcam_core.opening_offsets import Reading

    assert type(reading) is Reading, label
    assert reading.datum is datum and reading.entry is entry, label
    assert type(reading.signed_mm) is float and isfinite(reading.signed_mm), label
    assert type(reading.distance_mm) is float and reading.distance_mm == abs(reading.signed_mm), label
    near(reading.signed_mm, signed, TOL, label)
    near(reading.distance_mm, abs(signed), TOL, label)
    if abs(signed) > TOL:
        assert (reading.signed_mm > 0.) == (signed > 0.), label


def check_pair(pair, first, second, entry, signed, label):
    from qcam_core.opening_offsets import PairedReading

    assert type(pair) is PairedReading and not hasattr(pair, "__dict__"), label
    check_reading(pair.first, first, entry, signed[0], (label, "first"))
    check_reading(pair.second, second, entry, signed[1], (label, "second"))


def rows_once(session, table, first, second):
    with patch.object(session, "validate", wraps=session.validate) as validate:
        with patch.object(session, "measure", wraps=session.measure) as measure:
            rows = table.paired_rows(first, second)
    measure.assert_called_once_with(first, second)
    assert validate.call_count == 1, validate.call_count
    assert type(rows) is tuple
    return rows


def issued_pair(session, faces):
    first, second = faces
    return session.face(first - 1), session.face(second - 1)


def check_batch(name, session, table, faces, planes, rims):
    first, second = issued_pair(session, faces)
    entries = table.entries
    assert type(entries) is tuple and len(entries) == COUNTS[name], name
    forward = rows_once(session, table, first, second)
    reverse = rows_once(session, table, second, first)
    singles_first, singles_second = table.rows(first), table.rows(second)
    for entry, analytic, fwd, rev, single_a, single_b in zip(
        entries, rims["entries"], forward, reverse, singles_first, singles_second, strict=True,
    ):
        label = (name, faces, entry.key)
        assert (entry.key, entry.kind, entry.faces) == (
            analytic["key"], analytic["kind"], tuple(analytic["faces"])
        ), label
        assert table.entry(entry.key) is entry, label
        signed = tuple(projection(analytic["center_mm"], planes[face]) for face in faces)
        check_pair(fwd, first, second, entry, signed, label)
        check_pair(rev, second, first, entry, signed[::-1], label)
        assert fwd.first == rev.second == single_a == table.measure(first, entry), label
        assert fwd.second == rev.first == single_b == table.measure(second, entry), label
        for a, b, expected, row in (
            (first, second, signed, fwd),
            (second, first, signed[::-1], rev),
        ):
            individual = table.measure_pair(a, b, entry)
            check_pair(individual, a, b, entry, expected, label)
            assert individual == row, label
        if (name, faces, entry.key) == (BASE, (46, 32), "feature:2"):
            # A zero rounded for display still has a negative signed residual.
            assert -1e-11 < signed[0] < -1e-12 and fwd.first.signed_mm < 0., label
            near(fwd.first.signed_mm, signed[0], 2.5e-13, label)
    assert all(current is issued for current, issued in zip(table.entries, entries, strict=True)), name
    return len(forward)


def reject_pair(label, table, first, second, entry):
    refused(label + " batch", table.paired_rows, first, second)
    refused(label + " entry", table.measure_pair, first, second, entry)


def check_incompatible(name, session, table, planes, rims):
    cases = {
        SHORT: (((27, 27), None), ((27, 26), "parallel")),
        BOTTOM: (((54, 59), "coincident"),),
        REV: (((2, 49), "oblique"),),
        SENSOR_BOX: (((2, 111), "oblique"),),
    }.get(name, ())
    if not cases:
        return

    good = issued_pair(session, FIXED[name][1])
    entry = table.entries[0]
    previous_rows = table.paired_rows(*good)
    previous = table.measure_pair(*good, entry)
    for faces, kind in cases:
        first, second = issued_pair(session, faces)
        if kind is not None:
            assert session.measure(first, second).kind == kind, (name, faces, kind)
            if faces == (2, 111):
                near(normal_dot(planes[2], planes[111]), 5.126461920283897e-8, 1e-14, (name, faces))
                assert normal_dot(planes[2], planes[111]) > PERPENDICULAR
        reject_pair(f"{name} F{faces[0]}/F{faces[1]}", table, first, second, entry)
        reject_pair(f"{name} F{faces[1]}/F{faces[0]}", table, second, first, entry)
        assert table.paired_rows(*good) == previous_rows, (name, faces)
        assert table.measure_pair(*good, entry) == previous, (name, faces)

    if name == SHORT:
        entry = table.entry("feature:1")
        center = next(row["center_mm"] for row in rims["entries"] if row["key"] == entry.key)
        for face, expected in ((24, -40.), (2, 0.)):
            first, second = issued_pair(session, (27, face))
            signed = projection(center, planes[27]), projection(center, planes[face])
            near(signed[1], expected, TOL, (name, face))
            check_pair(table.measure_pair(first, second, entry), first, second, entry, signed, (name, face))


def check_handle_refusals(short, long, reloaded):
    from qcam_core.opening_offsets import Table
    from qcam_core.plane_measure import Session

    assert reloaded is not short and reloaded.raw == short.raw and reloaded.key == short.key
    session, other, reload_session, foreign = (Session(body) for body in (short, short, reloaded, long))
    table, reload_table, foreign_table = (Table(item) for item in (session, reload_session, foreign))
    first, second = issued_pair(session, (27, 25))
    slot = table.entry("slot:0")
    previous = table.measure_pair(first, second, slot)
    with patch.object(session, "validate", wraps=session.validate) as validate:
        with patch.object(session, "measure", wraps=session.measure) as measure:
            assert table.measure_pair(first, second, slot) == previous
    measure.assert_called_once_with(first, second)
    assert validate.call_count == 1, validate.call_count

    try:
        previous.first = previous.second
    except FrozenInstanceError:
        pass
    else:
        raise AssertionError("A PairedReading field can be reassigned.")

    for label, invalid in (
        ("copied plane", (replace(first), replace(second))),
        ("another session on same body", issued_pair(other, (27, 25))),
        ("session on same bytes reimported", issued_pair(reload_session, (27, 25))),
        ("session on different model", issued_pair(foreign, (61, 60))),
        ("missing face", (None, None)),
    ):
        reject_pair(label + " first", table, invalid[0], second, slot)
        reject_pair(label + " second", table, first, invalid[1], slot)
        assert table.measure_pair(first, second, slot) == previous, label

    for label, invalid in (
        ("copied entry", replace(slot)),
        ("fabricated entry", replace(slot, key="slot:9999")),
        ("new table on same session", Table(session).entry(slot.key)),
        ("entry on same bytes reimported", reload_table.entry(slot.key)),
        ("same slot key from the long plate", foreign_table.entry(slot.key)),
        ("missing entry", None),
    ):
        refused(label, table.measure_pair, first, second, invalid)
        assert table.measure_pair(first, second, slot) == previous, label

    session.close()
    reject_pair("closed session", table, first, second, slot)
    reload_first, reload_second = issued_pair(reload_session, (27, 25))
    reload_slot = reload_table.entry(slot.key)
    reject_pair("closed handle in first position", reload_table, first, reload_second, reload_slot)
    reject_pair("closed handle in second position", reload_table, reload_first, second, reload_slot)
    assert reload_table.measure_pair(reload_first, reload_second, reload_slot) == previous
    for active in (other, reload_session, foreign):
        active.close()


def check_changed_evidence(short, long, bottom):
    from qcam_core.opening_offsets import Table
    from qcam_core.plane_measure import Session

    mutable = replace(short, mesh=deepcopy(short.mesh))
    session = Session(mutable)
    table = Table(session)
    first, second = issued_pair(session, (27, 25))
    slot = table.entry("slot:0")
    previous = table.measure_pair(first, second, slot)
    face = mutable.mesh["faces"][first.face]
    area = face["area"]
    face["area"] = area + 1.
    reject_pair("changed mesh with same STEP digest", table, first, second, slot)
    session.close()
    face["area"] = area
    fresh = Session(mutable)
    fresh_table = Table(fresh)
    first, second = issued_pair(fresh, (27, 25))
    entry = fresh_table.entry(slot.key)
    assert fresh_table.measure_pair(first, second, entry) == previous
    object.__setattr__(mutable, "raw", long.raw)
    reject_pair("changed source bytes after issuing handles", fresh_table, first, second, entry)
    fresh.close()

    body = replace(bottom)
    session = Session(body)
    table = Table(session)
    first, second = issued_pair(session, (64, 8))
    profile = table.entry("profile:62")
    previous = table.measure_pair(first, second, profile)
    receipt = body.regions
    object.__setattr__(body, "regions", memoryview(receipt).tobytes())
    assert body.regions == receipt and body.regions is not receipt
    with patch.object(session, "measure", wraps=session.measure) as measure:
        reject_pair("changed region receipt identity", table, first, second, profile)
    measure.assert_not_called()
    assert session.measure(first, second).kind == "perpendicular"
    fresh_table = Table(session)
    assert fresh_table.measure_pair(first, second, fresh_table.entry(profile.key)) == previous
    session.close()


def check_display_reopen(session, table, reloaded, planes, rims):
    from qcam_core.opening_offsets import Table
    from qcam_core.plane_measure import Session

    body = session.body
    assert reloaded is not body and reloaded.raw == body.raw and reloaded.key == body.key
    assert reloaded.index.geometry_digest == body.index.geometry_digest
    fresh = Session(reloaded)
    current = Table(fresh)
    assert check_batch(DISPLAY, fresh, current, DISPLAY_MOUTH_PAIR, planes, rims) == 3
    first, second = issued_pair(fresh, DISPLAY_MOUTH_PAIR)
    old_first, old_second = issued_pair(session, DISPLAY_MOUTH_PAIR)
    for key, _, signed in DISPLAY_MOUTH_ROWS:
        stale, entry = table.entry(key), current.entry(key)
        assert stale == entry and stale is not entry
        check_pair(current.measure_pair(first, second, entry), first, second, entry, signed,
                   (DISPLAY, key, "reopened mouth pair"))
        refused("previous display-box opening for pair", current.measure_pair, first, second, stale)
        reject_pair("previous display-box first datum", current, old_first, second, entry)
        reject_pair("previous display-box second datum", current, first, old_second, entry)
    fresh.close()


def check_review(short):
    from qcam_core import inspection, review_brief, setup_project
    from qcam_core.opening_offsets import Table
    from qcam_core.plane_measure import Session

    body = replace(short, name=SHORT)
    project = setup_project.new_project(body)
    pin = inspection.Spacing.make(body, "feature:0", "feature:1", name="Datum check")
    state = inspection.Inspection(section="Y", note="Check skins", explicit_measurements=True, pins=(pin,))
    pinned = replace(project, selection="face:1", inspection=state)
    plain, saved = review_brief.encode(project, None), review_brief.encode(pinned, None)
    assert digest(plain) == EMPTY_REVIEW_SHA and digest(saved) == PINNED_REVIEW_SHA

    session = Session(body)
    table = Table(session)
    first, second = issued_pair(session, (27, 25))
    entry = table.entry("feature:1")
    assert table.measure_pair(first, second, entry) in table.paired_rows(first, second)
    reject_pair("review model parallel choice", table, first, session.face(25), entry)
    session.close()
    assert review_brief.encode(project, None) == plain
    assert review_brief.encode(pinned, None) == saved


def main():
    from qcam_core import setup_project
    from qcam_core.opening_offsets import Table
    from qcam_core.plane_measure import Session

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
        pair_count, row_count = 0, 0
        for name, path in files.items():
            analytic = json.loads(run_python(reader, "--oracle", name, path))
            rims = run_oracle(reader, name, path, reference_catalog(name, bodies[name]))
            planes = {row["face"] + 1: row for row in analytic["planes"]}
            pair_count += check_oracle(name, planes, rims)
            body = bodies[name]
            assert body.key == "step:" + ORIGINALS[name][0] and digest(body.raw) == ORIGINALS[name][0], name
            session = Session(body)
            table = Table(session)
            row_count += check_batch(name, session, table, FIXED[name][1], planes, rims)
            check_incompatible(name, session, table, planes, rims)
            if name == BASE:
                dot = normal_dot(planes[40], planes[94])
                near(dot, 2.875270573537449e-13, 1e-15, (name, "F40/F94"))
                assert 0. < dot <= PERPENDICULAR
                check_batch(name, session, table, (40, 94), planes, rims)
            if name == DISPLAY:
                assert check_batch(name, session, table, DISPLAY_MOUTH_PAIR, planes, rims) == 3
                reloaded = setup_project.import_step(path, reader, Event())
                check_display_reopen(session, table, reloaded, planes, rims)
            session.close()
        assert pair_count == (9480 if args.extra is not None else 4816), pair_count
        assert row_count == (131 if args.extra is not None else 126), row_count
        reloaded = setup_project.import_step(files[SHORT], reader, Event())
        check_handle_refusals(bodies[SHORT], bodies[LONG], reloaded)
        check_changed_evidence(bodies[SHORT], bodies[LONG], bodies[BOTTOM])
        check_review(bodies[SHORT])
    finally:
        verify_inputs(files)
        assert digest(engine.read_bytes()) == READER_SHA
    assert not any(name.partition(".")[0] in {"OCP", "PySide6", "qcam_native"} for name in sys.modules)
    print(f"Verified {row_count} opening rows from fixed pairs and {pair_count} eligible datum pairs.")
    print("PASS paired opening offsets")


if __name__ == "__main__":
    main()

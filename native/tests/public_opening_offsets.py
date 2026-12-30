"""Pure acceptance for signed opening offsets on pinned original STEP solids."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from copy import deepcopy
from dataclasses import FrozenInstanceError, replace
from hashlib import sha256
import json
from math import dist, fsum, isfinite, pi
import os
from pathlib import Path
import subprocess
import sys
from threading import Event
from types import MappingProxyType
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SELF = Path(__file__).resolve()
sys.path.insert(0, str(ROOT))

from tests.public_plane_measure import (
    BASE, BOTTOM, DISPLAY, DOOR, EMPTY_REVIEW_SHA, EXTRAS, LONG, ORIGINALS,
    PINNED_REVIEW_SHA, PLATFORM, READER_SHA, RECESSES, REV, SENSOR_BOX,
    SENSOR_COVER, SHORT, TOP, near, refused, verify_inputs,
)

TOL = 1e-8
COUNTS = dict(zip(
    (SHORT, LONG, REV, BOTTOM, PLATFORM, SENSOR_BOX, BASE, *EXTRAS),
    (21, 69, 13, 3, 9, 7, 4, 0, 3, 1, 1),
))
KINDS = Counter({
    "Through slot": 62, "Through hole": 45, "Pilot hole": 2, "Blind hole": 6,
    "Blind slot": 6, "Countersink": 8, "Counterbore": 2,
})

# One-based face IDs and model mm from the frozen N45 contract.
# A group identifies an ordered set of owned faces. Dict keys are original scanner keys.
FIXED = {
    SHORT: {
        (10,): {27: -16., 26: -32., 25: -8., 2: 0., 23: -2.5},
        "slot:0": {24: -10.343145751, 28: 2.},
        "slot:2": {27: -8.242640687},
    },
    LONG: {"slot:0": {61: -8.242640687, 62: -135.757359313}},
    REV: {(11,): {48: 0., 5: -3.}, "slot:0": {48: -3., 5: 0., 2: 1.6, 3: 1.6, 49: -14.607695155}},
    BOTTOM: {"profile:62": {64: 3.}, "feature:1": {64: -4.5}, (43, 44): {44: 3.5}},
    PLATFORM: {"feature:5": {81: 2.2, 79: -5., 28: 3.175}},
    SENSOR_BOX: {"profile:93": {89: 0., 137: -6.25}},
    BASE: {(65, 66): {46: 0., 66: .5, 70: .5, 95: -4.234}},
    DISPLAY: {
        "feature:1": {78: 17.05, 1: -16.07, 15: 0., 46: -9.27, 164: -7.75},
        "profile:168": {1: -16.07, 15: -9.27, 46: 0., 164: 1.52},
    },
    SENSOR_COVER: {"profile:0": {2: 0., 11: -3.}},
    TOP: {(84,): {38: 0., 65: -5.575}},
}
FACES = {
    SHORT: {"slot:0": (1, 28, 29, 30), "slot:2": (3, 21, 50, 51)},
    LONG: {"slot:0": (1, 63, 160, 161)},
    REV: {"slot:0": (1, 2, 3, 4)},
    BOTTOM: {"profile:62": (63, 69, 64), "feature:1": (69,)},
    PLATFORM: {"feature:5": (81, 28, 29, 30, 31)},
    SENSOR_BOX: {"profile:93": (94, 95)},
    DISPLAY: {"profile:168": (169, 163, 164), "feature:1": (163,)},
    SENSOR_COVER: {"profile:0": (1, 3)},
}


def original_paths(short, long, recesses, rev, extra):
    files = {SHORT: short.absolute(), LONG: long.absolute(), REV: rev.absolute()}
    files.update({name: (recesses / name).absolute() for name in RECESSES})
    if extra is not None:
        assert extra.is_dir(), "Expected the original workbench input directory."
        for name in EXTRAS:
            path = extra / name
            files[name] = (path if path.is_file() else recesses / name).absolute()
    return files


def reference_catalog(name, body):
    """Use existing recognition to locate owned faces and choose the reference side."""
    from qcam_core import obrounds, openings, stepped_profiles

    catalog = []
    for entry in (*openings.scan_openings(body), *obrounds.scan_slots(body)):
        if entry.reason or entry.kind not in ("Through hole", "Blind hole", "Blind slot", "Through slot"):
            continue
        kind = "Pilot hole" if name in (BOTTOM, DISPLAY) and entry.key == "feature:1" else entry.kind
        length = None
        if kind == "Through slot":
            length = entry.span + entry.diameter
        if kind == "Blind slot":
            length = entry.length
        catalog.append(dict(key=entry.key, kind=kind, faces=entry.faces, axis=entry.axis,
                            verifier_center=entry.center, verifier_size=entry.diameter,
                            verifier_length=length, mouth=None))
    for profile in stepped_profiles.verified(body) or ():
        catalog.append(dict(key=profile.key, kind=profile.kind.capitalize(), faces=profile.faces,
                            axis=profile.axis, verifier_center=profile.entry_mm,
                            verifier_size=profile.stages[0].start_diameter_mm,
                            verifier_length=None, mouth=profile.entry_face))
    assert len(catalog) == COUNTS[name], (name, len(catalog))
    assert len({row["key"] for row in catalog}) == len(catalog)
    return catalog


def dot(a, b):
    return fsum(x * y for x, y in zip(a, b))


def difference(a, b):
    return tuple(x - y for x, y in zip(a, b))


def oracle(name, path, catalog):
    """Measure original circular rim edges and plane supports in the pinned OCP reader."""
    from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
    from OCP.GeomAbs import GeomAbs_Circle, GeomAbs_Cone, GeomAbs_Cylinder, GeomAbs_Plane
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_REVERSED
    from OCP.TopoDS import TopoDS
    from qcam_geometry.step_engine import objects, read_solid

    verify_inputs({name: path})
    solid, _ = read_solid(path.read_bytes())
    face_map, edge_map = objects(solid, TopAbs_FACE), objects(solid, TopAbs_EDGE)
    edges_by_face, owners, planes, surfaces = {}, defaultdict(set), {}, {}
    for i in range(face_map.Extent()):
        face = TopoDS.Face_s(face_map.FindKey(i + 1))
        surface = BRepAdaptor_Surface(face)
        surfaces[i] = surface.GetType()
        edges = objects(face, TopAbs_EDGE)
        edge_ids = edges_by_face[i] = tuple(
            edge_map.FindIndex(edges.FindKey(j + 1)) for j in range(edges.Extent())
        )
        assert all(edge_ids), (name, i)
        for edge in edge_ids:
            owners[edge].add(i)
        if surfaces[i] == GeomAbs_Plane:
            plane = surface.Plane()
            normal = plane.Axis().Direction()
            if face.Orientation() == TopAbs_REVERSED:
                normal.Reverse()
            planes[i] = (plane.Location().Coord(), normal.Coord())
    assert len(planes) == ORIGINALS[name][1]

    def rim(face, direction, slot):
        candidates = []
        for edge in edges_by_face[face]:
            curve = BRepAdaptor_Curve(TopoDS.Edge_s(edge_map.FindKey(edge)))
            if curve.GetType() != GeomAbs_Circle:
                continue
            circle = curve.Circle()
            center, axis = circle.Location().Coord(), circle.Axis().Direction().Coord()
            near(abs(dot(axis, direction)), 1., TOL, (name, face, "rim direction"))
            candidates.append((dot(direction, center), edge, center, circle.Radius(), axis,
                               curve.LastParameter() - curve.FirstParameter()))
        assert len(candidates) >= 2, (name, face, "circular rims", candidates)
        _, edge, center, radius, axis, arc = max(candidates)
        rim_edges = (edge,)
        if name == DISPLAY and face == 168:
            # The original mouth can retain the complementary arcs of STEP
            # edges #1785 and #1786. Verify the entire rim, not its longest arc.
            mouth = [row for row in candidates if dist(row[2], center) <= TOL]
            for row in mouth:
                near(row[3], radius, TOL, (name, face, "shared mouth radius"))
            assert len(mouth) in (1, 2), (name, face, mouth)
            if len(mouth) == 2:
                angles = sorted(row[-1] for row in mouth)
                for actual, expected in zip(angles, (pi/2, 3*pi/2), strict=True):
                    near(actual, expected, TOL, (name, face, "complementary mouth arcs"))
                endpoints = []
                for _, edge_id, *_ in mouth:
                    curve = BRepAdaptor_Curve(TopoDS.Edge_s(edge_map.FindKey(edge_id)))
                    endpoints.append((curve.Value(curve.FirstParameter()).Coord(),
                                      curve.Value(curve.LastParameter()).Coord()))
                (a, b), (c, d) = endpoints
                assert dist(a, b) > TOL
                near(min(max(dist(a, c), dist(b, d)), max(dist(a, d), dist(b, c))),
                     0., TOL, (name, face, "shared mouth trim endpoints"))
            arc = fsum(row[-1] for row in mouth)
            rim_edges = tuple(row[1] for row in mouth)
        near(arc, pi if slot else 2*pi, TOL, (name, face, "rim arc"))
        direction = axis if dot(direction, axis) > 0 else tuple(-n for n in axis)
        supports = set.intersection(*(
            {owner for owner in owners[edge_id] if owner in planes
             and dist(planes[owner][1], direction) <= TOL
             and abs(dot(direction, difference(center, planes[owner][0]))) <= TOL}
            for edge_id in rim_edges
        ))
        assert supports, (name, face, edge, "no outward planar support at rim")
        return center, radius, direction, supports

    rows = []
    for entry in catalog:
        faces, kind, key = entry["faces"], entry["kind"], entry["key"]
        assert len(set(faces)) == len(faces) and all(i in surfaces for i in faces), (name, key, faces)
        slot = kind in ("Blind slot", "Through slot")
        if kind in ("Countersink", "Counterbore"):
            assert surfaces[faces[0]] == (GeomAbs_Cone if kind == "Countersink" else GeomAbs_Cylinder)
            walls = faces[:1]
        else:
            walls = [face for face in faces if surfaces[face] == GeomAbs_Cylinder]
        assert len(walls) == (2 if slot else 1), (name, key)
        center, radius, axis, supports = rim(walls[0], entry["axis"], slot)
        assert not supports.intersection(faces), (name, key, supports)
        if entry["mouth"] is not None:
            assert entry["mouth"] in supports, (name, key, entry["mouth"], supports)
        size, length = 2 * radius, None
        if slot:
            second, other_radius, other_axis, other_supports = rim(walls[1], entry["axis"], slot)
            assert supports.intersection(other_supports), (name, key)
            near(radius, other_radius, TOL, (name, key, "cap radii"))
            near(dist(axis, other_axis), 0., TOL, (name, key, "cap axes"))
            near(dot(axis, difference(center, second)), 0., TOL, (name, key, "cap rim plane"))
            length = dist(center, second) + size
            center = tuple((a + b) / 2 for a, b in zip(center, second))
        near(dist(center, entry["verifier_center"]), 0., TOL, (name, key, "rim center"))
        near(dist(axis, entry["axis"]), 0., TOL, (name, key, "outward axis"))
        near(size, entry["verifier_size"], TOL, (name, key, "rim diameter"))
        if slot:
            near(length, entry["verifier_length"], TOL, (name, key, "overall slot length"))
        rows.append(dict(key=key, kind=kind, faces=faces, center_mm=center, axis=axis,
                         size_mm=size, length_mm=length, supports=sorted(supports),
                         signed=[dot(normal, difference(center, point)) for point, normal in planes.values()]))
    check_fixed(name, tuple(planes), rows)
    return dict(planes=list(planes), entries=rows)


def check_fixed(name, planes, rows):
    by_key = {row["key"]: row for row in rows}
    by_faces = {tuple(i + 1 for i in row["faces"]): row for row in rows}
    for key, faces in FACES.get(name, {}).items():
        assert tuple(i + 1 for i in by_key[key]["faces"]) == faces, (name, key)
    for ref, expected in FIXED.get(name, {}).items():
        row = by_key[ref] if isinstance(ref, str) else by_faces[ref]
        for face, value in expected.items():
            near(row["signed"][planes.index(face - 1)], value, TOL, (name, ref, face))
    if name == SHORT:
        hole = by_faces[10,]
        near(dist(hole["center_mm"], (-21.5, 16., -5.5)), 0., TOL, "short F10 center")
        near(hole["size_mm"], 4., TOL, "short F10 diameter")
        near(dist(by_key["slot:0"]["center_mm"], (-21.5, 24., -35.156854249)), 0., TOL, "short slot:0")
    if name in (REV, BOTTOM):
        refs, dimension, values, axes = (
            ((by_faces[11,], by_key["slot:0"]), 0, (19.5, 22.5), ((-1, 0, 0), (1, 0, 0)))
            if name == REV else
            ((by_key["profile:62"], by_key["feature:1"]), 2, (-11.7, -4.2), ((0, 0, -1), (0, 0, 1)))
        )
        for row, value, axis in zip(refs, values, axes):
            near(row["center_mm"][dimension], value, TOL, (name, row["key"], "reference end"))
            near(dist(row["axis"], axis), 0., TOL, (name, row["key"], "directed side"))
    if name == DISPLAY:
        # Exact independent circles #185 and #175 from the frozen STEP.
        for key, kind, center, axis, diameter, support in (
            ("profile:168", "Counterbore", (-25.66, 48.96, 18.5), (1., 0., 0.), 6.5, 46),
            ("feature:1", "Pilot hole", (-34.93, 48.96, 18.5), (-1., 0., 0.), 3.5, 15),
        ):
            row = by_key[key]
            assert row["kind"] == kind and row["supports"] == [support - 1], (name, key, row)
            near(dist(row["center_mm"], center), 0., TOL, (name, key, "original rim center"))
            near(dist(row["axis"], axis), 0., TOL, (name, key, "original outward axis"))
            near(row["size_mm"], diameter, TOL, (name, key, "original rim diameter"))
    if name == PLATFORM:
        slot = by_key["feature:5"]
        near(slot["size_mm"], 6.35, TOL, "blind slot width")
        near(slot["length_mm"], 26.5, TOL, "blind slot overall length")
        mouths = [row["supports"] for row in rows if row["key"].startswith("profile:")]
        assert len(mouths) == 3 and all(1 in support for support in mouths)


def run_oracle(reader, name, path, catalog):
    result = subprocess.run([str(reader), "-IB", str(SELF), "--oracle", name, str(path)],
                            input=json.dumps(catalog, allow_nan=False), text=True, capture_output=True,
                            check=False, timeout=90)
    assert result.returncode == 0, (name, result.stderr)
    return json.loads(result.stdout)


def check_table(name, body, expected):
    from qcam_core.opening_offsets import Table
    from qcam_core.plane_measure import Session

    session = Session(body)
    assert session.body is body
    assert [ref.face for ref in session.faces] == expected["planes"]
    table = Table(session)
    entries = table.entries
    assert type(entries) is tuple and len(entries) == COUNTS[name]
    for entry, analytic in zip(entries, expected["entries"], strict=True):
        label = (name, entry.key)
        assert table.entry(entry.key) is entry
        assert entry.key == analytic["key"] and entry.kind == analytic["kind"], label
        assert type(entry.faces) is tuple and all(type(face) is int for face in entry.faces), label
        assert entry.faces == tuple(analytic["faces"]), label
        for field in ("center_mm", "axis"):
            values = getattr(entry, field)
            assert type(values) is tuple and all(type(x) is float and isfinite(x) for x in values), label
            near(dist(values, analytic[field]), 0., TOL, (label, field))
        for field in ("size_mm", "length_mm"):
            actual, value = getattr(entry, field), analytic[field]
            if value is None:
                assert actual is None, label
            else:
                assert type(actual) is float and isfinite(actual) and actual > 0, label
                near(actual, value, TOL, (label, field))
        if entry.key.startswith("slot:"):
            assert entry.key not in body.index.items, label

    pairs, small_residuals = 0, 0
    for index, datum in enumerate(session.faces):
        rows = table.rows(datum)
        assert type(rows) is tuple and len(rows) == len(entries)
        for entry, reading, analytic in zip(entries, rows, expected["entries"], strict=True):
            label = (name, datum.face + 1, entry.key)
            signed = analytic["signed"][index]
            assert reading.datum is datum and reading.entry is entry, label
            assert type(reading.signed_mm) is float and isfinite(reading.signed_mm), label
            assert type(reading.distance_mm) is float and reading.distance_mm == abs(reading.signed_mm), label
            near(reading.signed_mm, signed, TOL, label)
            if abs(signed) > 1e-9:
                assert (reading.signed_mm > 0) == (signed > 0), label
            # Two actual planes have nonzero residuals below 1e-9 mm.
            # These check preservation of numerical evidence only. Other
            # near-zero projections can change sign under a different origin.
            if label in ((BOTTOM, 49, "profile:62"), (BASE, 46, "feature:2")):
                assert 1e-12 < abs(signed) < 1e-9, (label, signed)
                assert (signed > 0.) == (name == BOTTOM), label
                near(reading.signed_mm, signed, 2.5e-13, label)
                small_residuals += 1
            pairs += 1
        if index in (0, len(session.faces) - 1):
            assert table.rows(datum) == rows
            if entries:
                assert table.measure(datum, entries[-1]) == rows[-1]
    session.close()
    return pairs, small_residuals, Counter(entry.kind for entry in entries)


def check_refusals(short, long, bottom, reloaded):
    from qcam_core import obrounds, openings, plane_measure, stepped_profiles
    from qcam_core.opening_offsets import Table

    session = plane_measure.Session(short)
    datum = session.face(26)
    table = Table(session)
    slot = table.entry("slot:0")
    initial = table.measure(datum, slot)
    same = plane_measure.Session(short)
    assert reloaded.key == short.key and reloaded.raw == short.raw and reloaded is not short
    reload_session = plane_measure.Session(reloaded)
    reload_table = Table(reload_session)
    for label, wrong in (("copied datum", replace(datum)), ("other session", same.face(datum.face)),
                         ("same source reload", reload_session.face(datum.face)), ("missing datum", None)):
        refused(label, table.measure, wrong, slot)
        refused(label, table.rows, wrong)
        assert table.measure(datum, slot) == initial
    foreign = plane_measure.Session(long)
    for label, wrong in (
        ("copied entry", replace(slot)), ("same source reload entry", reload_table.entry(slot.key)),
        ("other table on same session", Table(session).entry(slot.key)),
        ("long plate matching slot key", Table(foreign).entry(slot.key)), ("missing entry", None),
    ):
        refused(label, table.measure, datum, wrong)
        assert table.measure(datum, slot) == initial
    for issued, field, value in ((slot, "kind", "Pocket"), (initial, "signed_mm", 9.)):
        try:
            setattr(issued, field, value)
        except FrozenInstanceError:
            pass
        else:
            raise AssertionError((field, "issued field changed"))

    # A batch may validate the session once and must keep its issued identities.
    with patch.object(session, "validate", wraps=session.validate) as verify:
        assert table.rows(datum)[table.entries.index(slot)] == initial
        assert verify.call_count == 1, verify.call_count

    session.close()
    refused("closed session", Table, session)
    refused("closed table measurement", table.measure, datum, slot)
    refused("closed table batch", table.rows, datum)
    assert reload_table.measure(reload_session.face(datum.face), reload_table.entry(slot.key)) == initial
    for active in (same, foreign, reload_session):
        active.close()

    changed = replace(short, mesh=deepcopy(short.mesh))
    session = plane_measure.Session(changed)
    table = Table(session)
    datum = session.face(26)
    entry = table.entry("slot:0")
    face = changed.mesh["faces"][datum.face]
    area = face["area"]
    face["area"] = area + 1.
    refused("changed mesh with same STEP digest", table.measure, datum, entry)
    refused("changed mesh batch", table.rows, datum)
    face["area"] = area
    session.close()
    fixed = plane_measure.Session(changed)
    fixed_table = Table(fixed)
    near(fixed_table.measure(fixed.face(datum.face), fixed_table.entry("slot:0")).signed_mm,
         initial.signed_mm, TOL, "recovered mesh")
    fixed.close()

    no_mapping = dict(short.index.items)
    del no_mapping["face:27"]
    refused("missing face mapping", plane_measure.Session,
            replace(short, index=replace(short.index, items=MappingProxyType(no_mapping))))

    altered = replace(bottom)
    session = plane_measure.Session(altered)
    table = Table(session)
    datum, entry = session.face(63), table.entry("profile:62")
    receipt = altered.regions
    object.__setattr__(altered, "regions", memoryview(receipt).tobytes())
    assert altered.regions == receipt and altered.regions is not receipt
    refused("stale profile receipt identity", table.measure, datum, entry)
    refused("stale profile receipt batch", table.rows, datum)
    near(session.measure(session.face(28), datum).spacing_mm, 3., TOL, "plane pair survives stale offsets")
    session.close()

    absent = plane_measure.Session(replace(bottom, regions=None))
    assert all(not entry.key.startswith("profile:") for entry in Table(absent).entries)
    absent.close()
    malformed = plane_measure.Session(replace(bottom, regions=b"{}"))
    refused("malformed profile observation", Table, malformed)
    near(malformed.measure(malformed.face(28), malformed.face(63)).spacing_mm, 3., TOL,
         "plane pair survives malformed offsets")
    malformed.close()

    # Perturb scan claims on real admitted bodies. No replacement STEP is needed.
    session = plane_measure.Session(short)
    baseline_slots = obrounds.scan_slots(short)
    first = baseline_slots[0]
    for label, claim in (
        ("duplicate key", first),
        ("out-of-range owned face", replace(first, key="slot:9900", faces=(9900, *first.faces[1:]))),
        ("unexplained shared wall", replace(first, key="slot:9901")),
    ):
        with patch.object(obrounds, "scan_slots", return_value=(*baseline_slots, claim)):
            refused(label, Table, session)
        assert len(Table(session).entries) == COUNTS[SHORT]
    session.close()
    session = plane_measure.Session(bottom)
    baseline_openings = openings.scan_openings(bottom)
    pilot = next(opening for opening in baseline_openings if opening.key == "feature:1")
    for label, wrong in (
        ("reversed pilot direction", replace(pilot, axis=tuple(-n for n in pilot.axis))),
        ("wrong pilot depth", replace(pilot, depth=pilot.depth + .01)),
        ("wrong pilot diameter", replace(pilot, diameter=pilot.diameter + .01)),
    ):
        with patch.object(openings, "scan_openings",
                          return_value=tuple(wrong if row is pilot else row for row in baseline_openings)):
            refused(label, Table, session)
    profiles = stepped_profiles.verified(bottom)
    with patch.object(stepped_profiles, "verified", return_value=(*profiles, profiles[0])):
        refused("duplicate wide claim", Table, session)
    assert len(Table(session).entries) == COUNTS[BOTTOM]
    session.close()


def check_display_reopen(body, reloaded, expected):
    from qcam_core.opening_offsets import Table
    from qcam_core.plane_measure import Session

    assert reloaded is not body and reloaded.raw == body.raw and reloaded.key == body.key
    assert reloaded.index.geometry_digest == body.index.geometry_digest
    assert check_table(DISPLAY, reloaded, expected)[0] == 369
    old, fresh = Session(body), Session(reloaded)
    prior, current = Table(old), Table(fresh)
    for key, offset in (("profile:168", 0.), ("feature:1", -9.27)):
        stale, entry = prior.entry(key), current.entry(key)
        assert stale == entry and stale is not entry
        datum = fresh.face(45)
        near(current.measure(datum, entry).signed_mm, offset, TOL, (DISPLAY, key, "fresh mouth datum"))
        refused("previous display-box opening", current.measure, datum, stale)
        refused("previous display-box datum", current.measure, old.face(45), entry)
    old.close()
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
    assert sha256(plain).hexdigest() == EMPTY_REVIEW_SHA
    assert sha256(saved).hexdigest() == PINNED_REVIEW_SHA
    session = Session(body)
    table = Table(session)
    table.rows(session.face(26))
    near(session.measure(session.face(1), session.face(22)).spacing_mm, 2.5, TOL, "review model")
    session.close()
    assert review_brief.encode(project, None) == plain
    assert review_brief.encode(pinned, None) == saved


def main():
    from qcam_core import setup_project

    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("SHORT_STEP", "LONG_STEP", "RECESSES", "REV_STEP"):
        parser.add_argument(arg, type=Path)
    parser.add_argument("--extra", metavar="WORKBENCH", type=Path)
    args = parser.parse_args()
    files = original_paths(args.SHORT_STEP, args.LONG_STEP, args.RECESSES, args.REV_STEP, args.extra)
    reader = Path(os.environ["QCAM_READER_PYTHON"])
    assert __debug__ and reader.is_absolute() and reader.is_file()
    engine = ROOT / "qcam_geometry" / "step_engine.py"
    verify_inputs(files)
    assert sha256(engine.read_bytes()).hexdigest() == READER_SHA
    try:
        bodies = {name: setup_project.import_step(path, reader, Event()) for name, path in files.items()}
        expected = {name: run_oracle(reader, name, path, reference_catalog(name, bodies[name]))
                    for name, path in files.items()}
        pairs, residuals, kinds = 0, 0, Counter()
        for name, body in bodies.items():
            count, small, labels = check_table(name, body, expected[name])
            pairs += count
            residuals += small
            kinds.update(labels)
        assert pairs == (8750 if args.extra else 8276), pairs
        assert kinds.total() == (131 if args.extra else 126), kinds
        if args.extra:
            assert kinds == KINDS, kinds
        assert residuals == 2, "Check the signed residuals on COVERCHECK_BOTTOM and Ko-Base."
        print(f"Verified {pairs} offsets from {kinds.total()} entries and two sub-nanometer residuals.")
        reloaded = setup_project.import_step(files[SHORT], reader, Event())
        check_refusals(bodies[SHORT], bodies[LONG], bodies[BOTTOM], reloaded)
        if DISPLAY in bodies:
            fresh_display = setup_project.import_step(files[DISPLAY], reader, Event())
            check_display_reopen(bodies[DISPLAY], fresh_display, expected[DISPLAY])
        check_review(bodies[SHORT])
    finally:
        verify_inputs(files)
        assert sha256(engine.read_bytes()).hexdigest() == READER_SHA
    assert not any(name.partition(".")[0] in {"OCP", "PySide6", "qcam_native"} for name in sys.modules)
    print("PASS signed opening offsets")


if __name__ == "__main__":
    if sys.argv[1:2] == ["--oracle"]:
        print(json.dumps(oracle(sys.argv[2], Path(sys.argv[3]), json.load(sys.stdin)), allow_nan=False))
    else:
        main()

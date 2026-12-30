"""Pure acceptance for N44 plane receipts on pinned original STEP solids."""

from __future__ import annotations

import argparse
from copy import deepcopy
from dataclasses import FrozenInstanceError, dataclass, replace
from hashlib import sha256
import json
from math import fsum, isclose, pi, ulp
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event
from types import MappingProxyType
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SELF = Path(__file__).resolve()
SHORT = "1123-0048-0048.STEP"
LONG = "1123-0048-0144.STEP"
REV = "REV-41-1793.STEP"
BOTTOM = "COVERCHECK_BOTTOM.STEP"
PLATFORM = "MAGNETIC_PLATFORM.STEP"
SENSOR_BOX = "MINI-fsenzor-box.STEP"
BASE = "Ko-Base.STEP"
DOOR = "MINI-inspection-door.STEP"
DISPLAY = "MINI-display-box.STEP"
SENSOR_COVER = "MINI-fsenzor-cover.STEP"
TOP = "COVERCHECK_TOP.STEP"

# Frozen from N44 LEAD and the literal original test pins before comparing
# implementation results. Face labels below are the one-based UI labels.
ORIGINALS = {
    SHORT: ("a028b681e9aa899326a5f32d244c432665659507f1b53c208d6fd3dba28c684f", 30),
    LONG: ("7d339d45bc1b8324045a3fe8a59feb29a4a74ea79a6fd9fe31d2c618ea7a1911", 86),
    REV: ("6cb0558f0fa0e3baa04ea75446422660dce1b5aa831cbd8addccf7b14f2af298", 26),
    BOTTOM: ("2b9b78c100c49496123c06c7da94850c7630f883134e8533d4165c1f7f530c39", 48),
    PLATFORM: ("013d70cf2cbebd0c58b35a6908193a5608f8e8195156de37cc795ee91bc13f7f", 51),
    SENSOR_BOX: ("c8b06ef5271166c367d27be13e9c8f93a7ae07707033e4d23bd1ed5997285cb6", 93),
    BASE: ("c52b54ae04da6d690318fe286540d6ee3036293ca82053d4bc976f185aafebf3", 30),
    DOOR: ("fae711f6b62a2fd163d7db5607017f51038f1951b9969606643ead0b99b61d62", 26),
    DISPLAY: ("0cbce7139089d4feb493b02a0f27a429514f3251af5969f166aed4c6ce705855", 123),
    SENSOR_COVER: ("e6391172f932b141483f7b8b1a0b560c4260ba1116e588873916ba0ecacb2bd5", 48),
    TOP: ("1e9aae402d3923ba53df33b8c43e07148d1f5ba919bc6d510179d4a10ba56a0d", 57),
}
RECESSES = (BOTTOM, PLATFORM, SENSOR_BOX, BASE)
EXTRAS = (DOOR, DISPLAY, SENSOR_COVER, TOP)
GEOMETRY_SHA = "6e7f82a41a8200636c1edaa55bc10d85575bb530b29ce407ce7d9e09fdd9f16f"
REGIONS_SHA = "b899d333fbb3f95683c3b00f6c8899af1f2732b077006807c50a67b6ec867ec4"
EMPTY_REVIEW_SHA = "127cd732dae315bc176c8b37a41937b19b919e603513795efaacc24d7263cadf"
PINNED_REVIEW_SHA = "66c086e8d4b41776e361a60b2aca55d9847ad05389dc1d364cb5a7ee9f1b7405"
READER_SHA = "8d045f45bdd7827f0d415d8ae54590a6f971e701193262e94399a22743ad9108"
MAX_RECEIPT = 524288


@dataclass(frozen=True)
class Case:
    a: int
    b: int
    kind: str
    spacing: float | None
    plane_angle: float = 0.0
    normal_angle: float | None = None
    trim_minimum: float | None = None
    tolerance: float = 1e-8


PAIRS = {
    SHORT: (
        Case(2, 23, "parallel", 2.5, normal_angle=180),
        Case(2, 25, "perpendicular", None, 90, 90),
        Case(24, 25, "parallel", 48, normal_angle=180),
        Case(26, 27, "parallel", 48, normal_angle=180),
    ),
    REV: (
        Case(48, 5, "parallel", 3),
        Case(2, 3, "parallel", 3.2),
        Case(2, 49, "oblique", None, 62.587953774, 117.412046226),
    ),
    BOTTOM: (
        Case(29, 64, "parallel", 3, normal_angle=0),
        Case(64, 42, "parallel", 4.5, normal_angle=180),
        Case(29, 42, "parallel", 7.5, normal_angle=180),
        Case(54, 59, "coincident", 0.000001856324, tolerance=1e-10),
    ),
    PLATFORM: (Case(2, 81, "parallel", 2.2), Case(79, 81, "parallel", 2.8)),
    SENSOR_BOX: (
        Case(98, 12, "parallel", 10.7, trim_minimum=19.662082843),
        Case(111, 129, "oblique", None, 0.000004153894, tolerance=1e-10),
    ),
    BASE: (
        Case(46, 95, "parallel", 4.234),
        Case(46, 66, "parallel", 0.5),
        Case(66, 70, "coincident", 0, trim_minimum=93.801228102),
    ),
    DOOR: (Case(4, 22, "parallel", 9.45),),
    DISPLAY: (Case(46, 164, "parallel", 1.52, normal_angle=0),),
    SENSOR_COVER: (Case(2, 47, "parallel", 4), Case(11, 47, "parallel", 1, normal_angle=0)),
    TOP: (Case(38, 53, "parallel", 6),),
}


def digest(data):
    return sha256(data).hexdigest()


def near(actual, expected, tolerance, label):
    assert isclose(actual, expected, rel_tol=0, abs_tol=tolerance), (label, actual, expected)


def verify_inputs(files):
    for name, path in files.items():
        assert path.is_file() and not path.is_symlink(), name
        assert digest(path.read_bytes()) == ORIGINALS[name][0], name


def oracle(name, path):
    """Run only in the isolated OCP reader interpreter, before importing product results."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape
    from OCP.GeomAbs import GeomAbs_Plane
    from OCP.gp import gp_Pnt, gp_Vec
    from OCP.TopAbs import TopAbs_FACE, TopAbs_REVERSED
    from OCP.TopoDS import TopoDS
    from qcam_geometry.step_engine import box, objects, read_solid

    verify_inputs({name: path})
    shape, units = read_solid(path.read_bytes())
    bounds = box(shape)
    origin = tuple((lo + hi) * 0.5 for lo, hi in zip(bounds[:3], bounds[3:]))
    mapped = objects(shape, TopAbs_FACE)
    faces, planes, normals, rows = {}, {}, {}, []
    for number in range(1, mapped.Extent() + 1):
        face = TopoDS.Face_s(mapped.FindKey(number))
        surface = BRepAdaptor_Surface(face)
        if surface.GetType() != GeomAbs_Plane:
            continue
        plane = surface.Plane()
        normal = plane.Axis().Direction()
        if face.Orientation() == TopAbs_REVERSED:
            normal.Reverse()
        faces[number], planes[number], normals[number] = face, plane, normal
        rows.append({"face": number - 1, "normal": normal.Coord(), "point_mm": plane.Location().Coord(),
                     "offset_mm": gp_Vec(gp_Pnt(*origin), plane.Location()).Dot(gp_Vec(normal))})
    assert len(rows) == ORIGINALS[name][1], (name, len(rows))

    pairs = []
    for case in PAIRS.get(name, ()):
        a, b = case.a, case.b
        radians = normals[a].Angle(normals[b])
        angle, outward = min(radians, pi - radians) * 180 / pi, radians * 180 / pi
        cross = gp_Vec(normals[a]).Crossed(gp_Vec(normals[b])).Magnitude()
        dot = normals[a].Dot(normals[b])
        spacing = None
        if case.spacing is None:
            assert cross > 1e-12, (name, a, b)
            assert (abs(dot) <= 1e-12) == (case.kind == "perpendicular"), (name, a, b)
        else:
            assert cross <= 1e-12, (name, a, b)
            spacing = planes[a].Distance(planes[b].Location())
            near(planes[b].Distance(planes[a].Location()), spacing, case.tolerance, (name, b, a))
            near(spacing, case.spacing, case.tolerance, (name, a, b, "spacing"))
            assert (spacing <= 1e-5) == (case.kind == "coincident"), (name, a, b)
        near(angle, case.plane_angle, case.tolerance, (name, a, b, "plane angle"))
        if case.normal_angle is not None:
            near(outward, case.normal_angle, case.tolerance, (name, a, b, "normal angle"))
        if case.trim_minimum is not None:
            trim = BRepExtrema_DistShapeShape(faces[a], faces[b])
            assert trim.IsDone() and trim.NbSolution() > 0, (name, a, b)
            near(trim.Value(), case.trim_minimum, 1e-5, (name, a, b, "trim minimum"))
            assert trim.Value() > spacing + 1, (name, a, b)
        pairs.append((spacing, angle, outward))

    if name == SHORT:
        near(planes[2].Location().X(), -21.5, 1e-8, "F2 on +X skin")
        near(planes[23].Location().X(), -24, 1e-8, "F23 on -X skin")
        near(normals[24].Dot(normals[26]), 0, 1e-12, "48 mm axes")
    return dict(source_units=units, face_count=mapped.Extent(), bounds_mm=bounds,
                origin_mm=origin, planes=rows, pairs=pairs)


def encode(value):
    return json.dumps(value, separators=(",", ":"), allow_nan=False).encode("ascii")


def face_hash(faces):
    return digest(json.dumps(faces, ensure_ascii=False, allow_nan=False, sort_keys=True,
                             separators=(",", ":")).encode("utf-8"))


def with_receipt(body, data):
    stamp = digest(body.index.geometry_digest.encode("ascii") + bytes(data))
    return replace(body, planes=data, plane_stamp=stamp)


def run_python(python, *args):
    process = subprocess.run([str(python), "-IB", str(SELF), *map(str, args)], check=False,
                             stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=90)
    assert process.returncode == 0, (args[0], process.stderr)
    return process.stdout


def check_readings(name, body, expected):
    from qcam_core import inspection, plane_measure

    original, count = ORIGINALS[name]
    assert body.key == "step:" + original and digest(body.raw) == original, name
    assert body.mesh["step_id"] == original, name
    data = body.planes
    assert type(data) is bytes and 0 < len(data) <= MAX_RECEIPT, name
    receipt = json.loads(data.decode("ascii"))
    assert encode(receipt) == data, name
    assert receipt.keys() == {"schema", "sha256", "face_count", "faces_sha256", "source_units",
                              "bounds_mm", "origin_mm", "planes"}, name
    assert receipt["schema"] == "qcam.planes/1" and receipt["sha256"] == original, name
    assert body.plane_stamp == with_receipt(body, data).plane_stamp, name
    for field in ("source_units", "face_count", "bounds_mm", "origin_mm"):
        assert receipt[field] == expected[field], (name, field)
    faces = body.mesh["faces"]
    assert len(faces) == receipt["face_count"], name
    assert face_hash(faces) == receipt["faces_sha256"], name
    assert receipt["source_units"] == body.mesh["units"] and receipt["bounds_mm"] == body.mesh["bounds"], name

    session = plane_measure.Session(body)
    rows = receipt["planes"]
    assert type(session.faces) is tuple and len(rows) == len(session.faces) == count, name
    assert [row["face"] for row in rows] == [i for i, f in enumerate(faces) if f["kind"] == "Plane"], name
    for row, reference, independent in zip(rows, session.faces, expected["planes"], strict=True):
        assert row.keys() == {"face", "normal", "point_mm", "offset_mm"}, name
        face = row["face"]
        assert type(face) is int and face == reference.face == independent["face"], name
        assert session.face(face) is reference and body.index.items[f"face:{face}"].face_ids == (face,), name
        assert tuple(row["normal"]) == reference.normal == tuple(independent["normal"]), (name, face)
        for actual, analytic in zip(row["point_mm"], independent["point_mm"], strict=True):
            near(actual, analytic, 1e-10, (name, face, "analytic location"))
        assert row["offset_mm"] == reference.offset_mm, (name, face)
        near(reference.offset_mm, independent["offset_mm"], 1e-10, (name, face, "analytic offset"))

    for case, independent in zip(PAIRS.get(name, ()), expected["pairs"], strict=True):
        a, b = session.face(case.a - 1), session.face(case.b - 1)
        result, inverse = session.measure(a, b), session.measure(b, a)
        label = (name, case.a, case.b)
        assert result.a is a and result.b is b and inverse.a is b and inverse.b is a, label
        assert result.kind == inverse.kind == case.kind, label
        expected_spacing, expected_plane, expected_normal = independent
        if expected_spacing is None:
            assert result.spacing_mm is inverse.spacing_mm is None, label
        else:
            assert result.spacing_mm == inverse.spacing_mm >= 0, label
            assert result.plane_angle_deg == 0 and result.normal_angle_deg in (0, 180), label
            near(result.spacing_mm, expected_spacing, case.tolerance, (label, "spacing"))
        assert result.plane_angle_deg == inverse.plane_angle_deg, label
        assert result.normal_angle_deg == inverse.normal_angle_deg, label
        near(result.plane_angle_deg, expected_plane, case.tolerance, (label, "plane angle"))
        near(result.normal_angle_deg, expected_normal, case.tolerance, (label, "normal angle"))
    session.close()

    if name in (DOOR, SENSOR_COVER, TOP):
        assert len(tuple(inspection.anchors(body))) == (1 if name == TOP else 0), name
    check_display_trap(name, body.mesh, expected["planes"])


def check_display_trap(name, mesh, independent_planes):
    traps = {PLATFORM: (81, 0.000000800335, 1e-10),
             DOOR: (5, 0.542651, 1e-6), DISPLAY: (32, 0.006486576, 1e-8)}
    if name not in traps:
        return
    label, expected, tolerance = traps[name]
    row = next(row for row in independent_planes if row["face"] == label - 1)
    face = mesh["faces"][label - 1]
    if name in (DISPLAY, PLATFORM):
        start = 3 * mesh["triangles"][face["start"]]
        point = mesh["vertices"][start:start + 3]
    else:
        lo, hi = face["bounds"][:3], face["bounds"][3:]
        point = [(a + b) * 0.5 for a, b in zip(lo, hi)]
    error = abs(fsum(n * (q - p) for n, q, p in zip(row["normal"], point, row["point_mm"])))
    near(error, expected, tolerance, (name, label, "display point misses analytic plane"))


def refused(label, call, *args):
    try:
        call(*args)
    except ValueError as error:
        message = str(error)
        assert message and "/" not in message and "\\" not in message, (label, message)
    else:
        raise AssertionError((label, "invalid evidence accepted"))


def check_receipt_refusals(body, foreign):
    from qcam_core.plane_measure import Session

    data = body.planes
    original = json.loads(data)
    row_index = next(i for i, row in enumerate(original["planes"]) if row["face"] == 1)
    rows = original["planes"]
    payloads = {
        "missing": b"",
        "truncated": data[:-1],
        "oversized": data + b" " * (1 + MAX_RECEIPT - len(data)),
        "invalid ASCII": data + b"\xff",
        "duplicate top-level key": b'{"schema":"qcam.planes/1",' + data[1:],
        "duplicate row key": data.replace(b'"face":', b'"face":-1,"face":', 1),
    }
    for label, value in payloads.items():
        refused(label, Session, with_receipt(body, value))
    refused("mutable receipt", Session, with_receipt(body, bytearray(data)))
    refused("wrong stamp", Session, replace(body, plane_stamp="0" * 64))
    refused("missing observation", Session, replace(body, planes=None, plane_stamp=None))

    for key, value in (
        ("schema", "qcam.planes/2"), ("sha256", foreign.key[5:]),
        ("face_count", float(original["face_count"])), ("source_units", "inch"),
        ("faces_sha256", "0" * 64), ("bounds_mm", original["bounds_mm"][::-1]),
        ("origin_mm", [x + 1 for x in original["origin_mm"]]),
        ("planes", rows[1::-1] + rows[2:]), ("planes", rows[:1] + rows[:-1]),
        ("planes", rows[:-1]), ("extra", None),
    ):
        refused(f"invalid {key}", Session, with_receipt(body, encode({**original, key: value})))

    def changed_row(**changes):
        changed = rows.copy()
        changed[row_index] = {**rows[row_index], **changes}
        return encode({**original, "planes": changed})

    row = rows[row_index]
    point, normal, offset = row["point_mm"], row["normal"], row["offset_mm"]
    assert normal[0] == 1 and normal[1] == 0, normal
    outside_point = [point[0] + 1, *point[1:]]
    uncertain_point = [point[0], 1e12, point[2]]
    assert 64 * ulp(uncertain_point[1]) > 1e-6
    for label, changes in (
        ("boolean ID equal to correct ID", dict(face=True)),
        ("float ID equal to correct ID", dict(face=1.0)),
        ("boolean normal component", dict(normal=[True, 0, 0])),
        ("boolean point component", dict(point_mm=[True, *point[1:]])),
        ("boolean offset", dict(offset_mm=False)),
        ("string offset", dict(offset_mm=str(offset))),
        ("inverted normal", dict(normal=[-n for n in normal], offset_mm=-offset)),
        ("inconsistent offset inside projection slack", dict(offset_mm=offset + 5e-9)),
        ("consistent offset outside face bounds", dict(point_mm=outside_point, offset_mm=offset + 1)),
        ("ill-conditioned location on the same support", dict(point_mm=uncertain_point)),
        ("extra row field", dict(extra=None)),
    ):
        refused(label, Session, with_receipt(body, changed_row(**changes)))
    for value in (b"NaN", b"Infinity", b"1e999"):
        offset_text = encode(offset)
        needle = b'"offset_mm":' + offset_text
        modified = data.replace(needle, b'"offset_mm":' + value, 1)
        assert modified != data
        refused("nonfinite offset " + value.decode(), Session, with_receipt(body, modified))


def check_session_refusals(body, foreign, reloaded):
    from qcam_core.plane_measure import FaceRef, Session

    session, other = Session(body), Session(body)
    a, b = session.face(1), session.face(22)
    assert other.face(1) == a and other.face(1) is not a
    assert reloaded is not body and reloaded.raw == body.raw and reloaded.key == body.key
    reload_session = Session(reloaded)
    assert reload_session.face(1) == a and reload_session.face(1) is not a
    first = session.measure(a, b)
    for item, key, value in ((a, "face", 22), (first, "kind", "oblique")):
        try:
            setattr(item, key, value)
        except FrozenInstanceError:
            continue
        raise AssertionError((key, "issued field changed"))

    for label, item in (
        ("copied value", replace(a)), ("forged reference", FaceRef(a.face, a.normal, a.offset_mm)),
        ("foreign session on same body", other.face(1)), ("foreign body reusing F2", Session(foreign).face(1)),
        ("same-byte reload", reload_session.face(1)), ("duplicate face", b),
        ("missing reference", None),
    ):
        refused(label, session.measure, item, b)
        refused(label, session.measure, b, item)
        assert session.measure(a, b) == first
    curved = next(i for i, face in enumerate(body.mesh["faces"]) if face["kind"] != "Plane")
    for i in (-1, len(body.mesh["faces"]), curved, True, 1.0, "F2"):
        refused(f"unsupported face {i!r}", session.face, i)

    items = dict(body.index.items)
    items["face:1"], items["face:22"] = items["face:22"], items["face:1"]
    for label, altered in (
        ("wrong raw bytes", replace(body, raw=foreign.raw)),
        ("mutable raw bytes", replace(body, raw=bytearray(body.raw))),
        ("wrong source key", replace(body, index=replace(body.index, source_key=foreign.key))),
        ("wrong mesh ID", replace(body, mesh={**body.mesh, "step_id": foreign.mesh["step_id"]})),
        ("assembly flag", replace(body, assembly_v2=True)),
        ("assembly mesh", replace(body, mesh={**body.mesh, "components": []})),
        ("exchanged face mappings", replace(body, index=replace(body.index, items=MappingProxyType(items)))),
    ):
        refused(label, Session, altered)

    # A mutable mesh can retain its object and STEP hash while the geometry changes.
    mesh = deepcopy(body.mesh)
    mutable = replace(body, mesh=mesh)
    stale = Session(mutable)
    face = mesh["faces"][a.face]
    area = face["area"]
    face["area"] += 1
    refused("changed geometry with same source key", Session, mutable)
    refused("changed geometry after issuing", stale.measure, stale.face(a.face), stale.face(b.face))
    face["area"] = area
    fresh = Session(mutable)
    assert fresh.measure(fresh.face(a.face), fresh.face(b.face)).spacing_mm == first.spacing_mm

    session.close()
    session.close()
    refused("closed measurement", session.measure, a, b)
    refused("closed lookup", session.face, a.face)
    refused("reference from closed session", other.measure, a, other.face(22))
    assert other.measure(other.face(1), other.face(22)).spacing_mm == first.spacing_mm
    other.close()
    reload_session.close()


def require_part_error(code, call):
    from qcam_core.part import PartError

    try:
        call()
    except PartError as error:
        assert error.code == code, (error.code, code)
    else:
        raise AssertionError((code, "reader unexpectedly published"))


def check_import_isolation(path, reader, original):
    from qcam_core import openings, part, regions, review_brief, setup_project, simulation
    from qcam_core.plane_measure import Session

    original_worker = part._worker

    def alter_plane_sidecar(mode):
        def run_worker(python, snapshot, output, cancel, **kwargs):
            original_worker(python, snapshot, output, cancel, **kwargs)
            plane = snapshot.with_name("planes.json")
            assert plane.is_file() and not plane.is_symlink()
            if mode == "symlink":
                target = plane.with_name("real-plane-receipt")
                plane.rename(target)
                plane.symlink_to(target)
                return
            plane.unlink()
            if mode == "directory":
                plane.mkdir()
            elif mode == "empty":
                plane.touch()
            elif mode == "oversized":
                plane.write_bytes(original.planes + b" " * MAX_RECEIPT)
        return run_worker

    for mode in ("missing", "symlink", "directory", "empty", "oversized"):
        with patch.object(part, "_worker", alter_plane_sidecar(mode)):
            body = setup_project.import_step(path, reader, Event())
        assert body.planes is body.plane_stamp is None, mode
        assert body.mesh == original.mesh and body.regions == original.regions, mode
        assert regions.inspect(body) == regions.inspect(original), mode
        assert openings.scan_openings(body) == openings.scan_openings(original), mode
        assert simulation.scan_slots(body) == simulation.scan_slots(original), mode
        actual = review_brief.encode(setup_project.new_project(body), None)
        expected = review_brief.encode(setup_project.new_project(original), None)
        assert actual == expected, mode
        refused(mode, Session, body)

    library = os.environ.get("QCAM_CHECK_LIBRARY_2")
    if library:
        from qcam_core.cutter_library import load_cutters

        tools = load_cutters(Path(library),
                             expected_sha256="dd4aa45bdd576dd5026334f9a27d2fd197107aadc14aaea92fb8551e8d8aa473")
        study = simulation.simulate(original, tools)
        assert study.simulated > 0 and simulation.simulate(body, tools) == study

    regional, planes = [], []
    cancel = Event()

    def observed_import():
        return part.read_part(path, reader_python=reader, cancel=cancel,
                              observations=regional, plane_observations=planes)

    pins = {**part._REGION_WORKERS, "region_worker.py": "0" * 64}
    with patch.object(part, "_REGION_WORKERS", pins):
        require_part_error("reader_unavailable", observed_import)
    assert regional == planes == []

    def cancel_after_read(python, snapshot, output, flag, **kwargs):
        original_worker(python, snapshot, output, flag, **kwargs)
        flag.set()

    with patch.object(part, "_worker", cancel_after_read):
        require_part_error("cancelled", observed_import)
    assert regional == planes == []
    cancel.clear()

    raw, stamp = part._source(path)
    changed_stamp = (*stamp[:-1], stamp[-1] + 1)
    with patch.object(part, "_source", side_effect=[(raw, stamp), (raw, changed_stamp)]):
        require_part_error("changed", observed_import)
    assert regional == planes == []

    assert observed_import() == original.mesh
    assert regional == [original.regions] and planes == [original.planes]
    assert part.read_part(path, reader_python=reader, cancel=cancel) == original.mesh


def check_worker_failure(original_path):
    """Run only under the OCP interpreter. Fail one optional channel in the real reader."""
    from qcam_geometry import region_worker

    verify_inputs({SHORT: original_path})
    with TemporaryDirectory(prefix="qcam-plane-worker-") as directory:
        snapshot = Path(directory) / SHORT
        snapshot.write_bytes(original_path.read_bytes())
        with patch.object(region_worker, "_planes", side_effect=ValueError("Plane observation failed.")):
            baseline = region_worker.analyze(snapshot)
        region_path = snapshot.with_name("regions.json")
        assert digest(region_path.read_bytes()) == REGIONS_SHA
        plane_path = snapshot.with_name("planes.json")
        assert not plane_path.exists()
        region_path.unlink()
        # A pre-existing destination must survive a failed exclusive publication.
        occupied = b"occupied"
        plane_path.write_bytes(occupied)
        assert region_worker.analyze(snapshot) == baseline
        assert plane_path.read_bytes() == occupied
        assert digest(region_path.read_bytes()) == REGIONS_SHA


def check_old_review(body, reader):
    from qcam_core import inspection, review_brief, setup_project
    from qcam_core.plane_measure import Session

    assert body.name == SHORT and body.index.geometry_digest == GEOMETRY_SHA
    assert digest(body.regions) == REGIONS_SHA
    assert set(body.record()) == {"name", "unit", "sha256", "geometry", "step"}
    empty = setup_project.new_project(body)
    plain = review_brief.encode(empty, None)
    assert digest(plain) == EMPTY_REVIEW_SHA
    pin = inspection.Spacing.make(body, "feature:0", "feature:1", name="Datum check")
    state = inspection.Inspection(section="Y", note="Check skins", explicit_measurements=True, pins=(pin,))
    project = replace(empty, selection="face:1", inspection=state)
    serialized = review_brief.encode(project, None)
    assert len(serialized) == 291986 and digest(serialized) == PINNED_REVIEW_SHA

    session = Session(body)
    near(session.measure(session.face(1), session.face(22)).spacing_mm, 2.5, 1e-8, "review model")
    session.close()
    assert review_brief.encode(project, None) == serialized
    assert review_brief.encode(empty, None) == plain

    with TemporaryDirectory(prefix="qcam-plane-review-") as directory:
        first = Path(directory) / "first.qbrief"
        with first.open("xb") as stream:
            stream.write(serialized)
        moved_folder = Path(directory) / "moved"
        moved_folder.mkdir()
        moved = first.rename(moved_folder / "relocated.qbrief")
        assert run_python(sys.executable, "--cold", moved, reader).strip() == PINNED_REVIEW_SHA
        assert moved.read_bytes() == serialized


def cold_review(path, reader):
    from qcam_core import review_brief
    from qcam_core.plane_measure import Session

    previous = path.read_bytes()
    assert digest(previous) == PINNED_REVIEW_SHA
    restored, stamp, stock = review_brief.load(path, reader, Event())
    assert stamp == PINNED_REVIEW_SHA and stock is None
    assert restored.primary.index.geometry_digest == GEOMETRY_SHA
    assert digest(restored.primary.regions) == REGIONS_SHA
    assert restored.selection == "face:1" and restored.inspection.section == "Y"
    assert restored.inspection.note == "Check skins" and restored.inspection.explicit_measurements
    pin, = restored.inspection.pins
    assert pin.name == "Datum check"
    near(pin.resolve(restored.primary)["value"], 17.88854382, 1e-8, "restored center pin")
    session = Session(restored.primary)
    reading = session.measure(session.face(1), session.face(22))
    near(reading.spacing_mm, 2.5, 1e-8, "new plane measurement in moved review")
    assert reading.kind == "parallel" and reading.normal_angle_deg == 180
    session.close()
    assert review_brief.encode(restored, stock) == previous
    print(stamp)


def main():
    from qcam_core import setup_project

    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("short_step", "long_step", "recesses", "rev_step"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--extra", type=Path, metavar="WORKBENCH",
                        help="With workbench inputs, verify its four additional STEP solids under RECESSES.")
    args = parser.parse_args()
    files = {SHORT: args.short_step.absolute(), LONG: args.long_step.absolute(), REV: args.rev_step.absolute()}
    files.update({name: (args.recesses / name).absolute() for name in RECESSES})
    if args.extra is not None:
        assert args.extra.is_dir(), "Expected the original workbench input directory."
        files.update({name: (args.recesses / name).absolute() for name in EXTRAS})
    reader = Path(os.environ["QCAM_READER_PYTHON"])
    assert reader.is_absolute() and reader.is_file()

    verify_inputs(files)
    engine = ROOT / "qcam_geometry" / "step_engine.py"
    assert digest(engine.read_bytes()) == READER_SHA
    try:
        expected = {name: json.loads(run_python(reader, "--oracle", name, path)) for name, path in files.items()}
        if args.extra is not None:
            assert sum(len(item["planes"]) for item in expected.values()) == 618
            assert sum(item["face_count"] for item in expected.values()) == 1106
        bodies = {name: setup_project.import_step(path, reader, Event()) for name, path in files.items()}
        # The N43 review pin is intentionally bound to the manufacturer's basename.
        short = replace(bodies[SHORT], name=SHORT)
        for name, body in bodies.items():
            check_readings(name, body, expected[name])
        reloaded = setup_project.import_step(files[SHORT], reader, Event())
        check_session_refusals(short, bodies[LONG], reloaded)
        check_receipt_refusals(short, bodies[LONG])
        check_import_isolation(files[SHORT], reader, bodies[SHORT])
        run_python(reader, "--worker-failure", files[SHORT])
        check_old_review(short, reader)
    finally:
        verify_inputs(files)
        assert digest(engine.read_bytes()) == READER_SHA
    assert not any(name.partition(".")[0] in {"OCP", "PySide6", "qcam_native"} for name in sys.modules)
    print("PASS analytical plane checks")


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    if sys.argv[1:2] == ["--oracle"]:
        print(json.dumps(oracle(sys.argv[2], Path(sys.argv[3])), allow_nan=False))
    elif sys.argv[1:2] == ["--worker-failure"]:
        check_worker_failure(Path(sys.argv[2]))
    elif sys.argv[1:2] == ["--cold"]:
        cold_review(Path(sys.argv[2]), Path(sys.argv[3]))
    else:
        main()

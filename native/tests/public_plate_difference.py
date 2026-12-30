"""Exercise the exact Plate comparison from genuine, pinned STEP revisions."""
import argparse
from dataclasses import replace
from hashlib import sha256
import json
from math import cos, dist, isclose, pi, sin
import os
from pathlib import Path
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic
from types import MappingProxyType
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
PINS = (
    "7d339d45bc1b8324045a3fe8a59feb29a4a74ea79a6fd9fe31d2c618ea7a1911",
    "a028b681e9aa899326a5f32d244c432665659507f1b53c208d6fd3dba28c684f",
    "dd4aa45bdd576dd5026334f9a27d2fd197107aadc14aaea92fb8551e8d8aa473",
)
LENGTHS = (144, 48)
OPENINGS = {144: 69, 48: 21}
VOLUMES = {144: 12629.461110912, 48: 4570.755559075}
THICKNESS = 2.5
BORE_CENTER = (-22.75, 24., -21.5)
SLOT_CAPS = ((24., -37.5), (24., -32.813708498985))
ANNULUS = pi * (15**2 - 14**2) * THICKNESS / 4
STRIP = 48 * THICKNESS * 2
ANNULUS_BOUNDS = (-24., 16.5, -29., -21.5, 31.5, -14.)
EPS = 1e-5


def digest(raw):
    return sha256(raw).hexdigest()


def near(actual, expected):
    assert isclose(actual, expected, abs_tol=EPS, rel_tol=0), (actual, expected)


def verify_files(paths):
    for path, expected in zip(paths, PINS, strict=True):
        assert digest(path.read_bytes()) == expected, path.name


def midpoint(hole):
    return tuple(x - axis * hole.depth / 2 for x, axis in zip(hole.center, hole.axis))


def bore(study):
    choice, = (choice for choice in study.choices
               if choice.hole.kind == "Through hole"
               and abs(choice.hole.axis[0]) > 1 - EPS
               and dist(midpoint(choice.hole), BORE_CENTER) <= EPS)
    return choice


def slot(study):
    center = (-22.75, 24., sum(cap[1] for cap in SLOT_CAPS) / 2)
    choice, = (choice for choice in study.choices
               if choice.hole.kind == "Through slot"
               and abs(choice.hole.axis[0]) > 1 - EPS
               and dist(midpoint(choice.hole), center) <= EPS)
    return choice


def witnesses(length):
    return (
        ((-22.75, 31.25, -21.5), True, False, False),  # Annulus removed
        ((-22.75, length + 1., -21.5), False, False, True),  # End strip added
        (BORE_CENTER, False, False, False),  # Original bore still void
        ((-22.75, 1., -21.5), True, True, True),  # Original stock retained
    )


def classify(paths, length):
    """Check solid membership through a fresh direct STEP transfer under OCP."""
    from OCP.BRepClass3d import BRepClass3d_SolidClassifier
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.STEPControl import STEPControl_Reader
    from OCP.TopAbs import TopAbs_IN, TopAbs_OUT, TopAbs_SOLID
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS
    from OCP.gp import gp_Pnt

    for revision, path in enumerate(paths):
        reader = STEPControl_Reader()
        assert reader.ReadFile(str(path)) == IFSelect_RetDone
        assert reader.NbRootsForTransfer() == reader.TransferRoots() == 1
        explorer = TopExp_Explorer(reader.OneShape(), TopAbs_SOLID)
        assert explorer.More()
        solid = TopoDS.Solid_s(explorer.Current())
        explorer.Next()
        assert not explorer.More()
        for point, *states in witnesses(length):
            classifier = BRepClass3d_SolidClassifier(solid, gp_Pnt(*point), 1e-6)
            assert classifier.State() == (TopAbs_IN if states[revision] else TopAbs_OUT), (
                revision, point, classifier.State())
    print("PASS isolated STEP solid classification", flush=True)


def independent_reader(history, path, reader, length, folder):
    snapshots = [path]
    for i in (1, 2):
        snapshot = folder / f"{length}-edit-{i}.step"
        with snapshot.open("xb") as output:
            output.write(history.states[i].body.raw)
        snapshots.append(snapshot)
    completed = subprocess.run(
        [str(reader), "-IB", str(Path(__file__).resolve()), "--classify",
         str(length), *map(str, snapshots)],
        capture_output=True, text=True, timeout=18,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert "PASS isolated STEP solid classification" in completed.stdout


def covers(component, point):
    """Test projected triangle containment in the face-on YZ plane."""
    vertices = list(zip(component.vertices[::3], component.vertices[1::3], component.vertices[2::3]))
    assert vertices and component.triangles

    def cross(a, b, q):
        return (b[1] - a[1]) * (q[2] - a[2]) - (b[2] - a[2]) * (q[1] - a[1])

    indices = component.triangles
    for i, j, k in zip(indices[::3], indices[1::3], indices[2::3]):
        a, b, c = vertices[i], vertices[j], vertices[k]
        area = cross(a, b, c)
        if abs(area) < 1e-9:
            continue
        if all(side / area >= -1e-8 for side in (cross(a, b, point), cross(b, c, point),
                                                cross(c, a, point))):
            return True
    return False


def strip_bounds(length):
    return (-24., length, -45.5, -21.5, length + 2., 2.5)


def check_result(result, before, after, added, removed):
    from qcam_core import solid_difference
    assert solid_difference.matches(before.body, after.body, result)
    assert result.offset == (0., 0., 0.)
    assert (result.before_key, result.after_key) == (before.body.key, after.body.key)
    assert (result.before_geometry, result.after_geometry) == (before.study.geometry, after.study.geometry)
    near(result.before_mm3, before.body.mesh["volume"])
    near(result.after_mm3, after.body.mesh["volume"])
    near(result.shared_mm3, before.body.mesh["volume"] - removed)
    near(result.net_mm3, added - removed)
    for total, components, expected in ((result.added_mm3, result.added, added),
                                        (result.removed_mm3, result.removed, removed)):
        if expected == 0.:
            assert total == 0. and components == ()
        else:
            near(total, expected)
            near(sum(component.volume_mm3 for component in components), expected)
            for component in components:
                for faces, state in ((component.before_faces, before), (component.after_faces, after)):
                    assert faces == tuple(sorted(set(faces)))
                    assert all(type(i) is int and 0 <= i < len(state.body.mesh["faces"]) for i in faces)


def end_face(state, y):
    side, = (side for side in state.surfaces if side.name == "+Y")
    assert side.axis == 1 and side.normal == (0., 1., 0.)
    near(side.bounds[1], y)
    near(side.bounds[4], y)
    return side.index


def check_geometry(result, history, length):
    original, bored, edited = history.states
    ring, = result.removed
    extension, = result.added
    near(dist(ring.bounds_mm, ANNULUS_BOUNDS), 0.)
    near(dist(extension.bounds_mm, strip_bounds(length)), 0.)
    assert set(bore(original.study).hole.faces) <= set(ring.before_faces)
    assert set(bore(edited.study).hole.faces) <= set(ring.after_faces)
    assert end_face(original, length) in extension.before_faces
    assert end_face(edited, length + 2) in extension.after_faces
    for angle in (0., pi / 3, pi / 2, pi, 3 * pi / 2):
        assert covers(ring, (-22.75, 24. + 7.25 * cos(angle), -21.5 + 7.25 * sin(angle)))
    assert not covers(ring, BORE_CENTER)
    assert not covers(ring, (-22.75, 32., -21.5))
    assert covers(extension, (-22.75, length + 1., -21.5))
    assert not covers(extension, (-22.75, length - 1., -21.5))
    assert not covers(extension, (-22.75, length + 1., 2.75))
    near(bore(original.study).hole.diameter, 14)
    near(bore(bored.study).hole.diameter, 15)
    near(bore(edited.study).hole.diameter, 15)


def openings(study):
    return {(choice.hole.kind, tuple(round(v, 5) for v in midpoint(choice.hole))):
            (round(choice.hole.diameter, 5), round(getattr(choice.hole, "span", 0.), 5))
            for choice in study.choices}


def import_history(path, library, reader):
    from qcam_core import plate_history, setup_project
    from qcam_core.simulation import simulate
    body = setup_project.import_step(path, reader, Event())
    history = plate_history.History.begin(body, simulate(body, library))
    change = plate_history.Change.bore(bore(history.current.study), 15)
    history = history.apply(change, reader, Event())
    return history.apply(plate_history.Change("move", "+Y", 2), reader, Event())


def check_automatic(history, length, library, reader, folder):
    from qcam_core import setup_project
    from qcam_core.simulation import simulate
    base = openings(history.original.study)
    selected = ("Through hole", BORE_CENTER)
    assert base[selected] == (14., 0.)
    after_bore = base.copy()
    after_bore[selected] = (15., 0.)
    near(history.original.body.mesh["volume"], VOLUMES[length])
    if length == 144:
        assert sum(kind == "Through hole" and values[0] == 14.
                   for (kind, _), values in base.items()) == 5
    for index, state in enumerate(history.states):
        source = folder / f"{length}-fresh-{index}" / state.body.name
        source.parent.mkdir()
        source.write_bytes(state.body.raw)
        fresh_body = setup_project.import_step(source, reader, Event())
        fresh_study = simulate(fresh_body, library)
        assert state.body.key == "step:" + digest(state.body.raw) == fresh_body.key
        assert state.body.index.geometry_digest == fresh_body.index.geometry_digest
        assert state.study == fresh_study and state.study.library.sha256 == PINS[2]
        assert len(state.study.choices) == state.study.simulated == OPENINGS[length]
        assert openings(state.study) == (base if index == 0 else after_bore)
        assert len(openings(state.study)) == OPENINGS[length]


def compare_pairs(history, length, reader):
    from qcam_core import plate_difference, plate_history, solid_difference
    saved = plate_history.pack(history)
    seen = {}
    for i, j, added, removed in ((0, 1, 0., ANNULUS), (1, 0, ANNULUS, 0.),
                                  (1, 2, STRIP, 0.), (2, 1, 0., STRIP),
                                  (0, 2, STRIP, ANNULUS), (2, 0, ANNULUS, STRIP),
                                  (2, 2, 0., 0.)):
        result = plate_difference.compare(history, i, j, reader, Event())
        check_result(result, history.states[i], history.states[j], added, removed)
        seen[i, j] = result
    before, after = history.original.body, history.current.body
    result = seen[0, 2]
    check_geometry(result, history, length)
    assert solid_difference.compare(before, after, reader, Event()) == result
    assert len({value.request_id for value in seen.values()}) == len(seen)
    reverse = seen[2, 0]
    for forward, backward in ((result.added, reverse.removed), (result.removed, reverse.added)):
        assert len(forward) == len(backward) == 1
        near(dist(forward[0].bounds_mm, backward[0].bounds_mm), 0.)
        assert forward[0].before_faces == backward[0].after_faces
        assert forward[0].after_faces == backward[0].before_faces
    assert plate_history.pack(history) == saved
    print(f"PASS Plate {length} mm: fresh studies, localized add and remove, reversals and repeat", flush=True)
    return result


def check_retained(history, library, reader):
    from qcam_core import plate_difference, plate_history
    undone = history.seek(1)
    packed = plate_history.pack(undone)
    restored = plate_history.restore(packed, library, reader, Event())
    assert len(restored.states) == 3 and restored.cursor == 1
    assert plate_history.pack(restored) == packed
    check_result(plate_difference.compare(restored, 0, 1, reader, Event()),
                 restored.original, restored.current, 0., ANNULUS)
    redo = restored.seek(2)
    check_result(plate_difference.compare(redo, 0, 2, reader, Event()),
                 redo.original, redo.current, STRIP, ANNULUS)
    branch = restored.apply(plate_history.Change("move", "+Y", 1), reader, Event())
    check_result(plate_difference.compare(branch, 0, 2, reader, Event()),
                 branch.original, branch.current, STRIP / 2, ANNULUS)
    assert redo.current.body.key != branch.current.body.key
    assert plate_history.pack(restored) == packed
    assert restored.states[2] is redo.current
    print("PASS cold restore, retained redo and independent branch", flush=True)


def check_slot(history, reader):
    from qcam_core import plate_difference, plate_history, solid_difference
    original = history.seek(0)
    old = slot(original.current.study)
    change = plate_history.Change.slot(old, old.hole.span + old.hole.diameter + 2.)
    edited = original.apply(change, reader, Event())
    current = slot(edited.current.study)
    near(dist(midpoint(old.hole), midpoint(current.hole)), 0.)
    near(current.hole.span - old.hole.span, 2.)
    near(current.hole.depth, THICKNESS)
    near(current.hole.diameter, 4.)
    result = plate_difference.compare(edited, 0, 1, reader, Event())
    check_result(result, edited.original, edited.current, 0., 4 * 2 * THICKNESS)
    assert len(result.removed) == 2
    old_faces, new_faces = set(old.hole.faces), set(current.hole.faces)
    for component in result.removed:
        near(component.volume_mm3, 10.)
        assert old_faces.intersection(component.before_faces)
        assert new_faces.intersection(component.after_faces)
    first, second = sorted(result.removed, key=lambda comp: comp.bounds_mm[2])
    assert first.bounds_mm[5] < second.bounds_mm[2]
    assert covers(first, (-22.75, 24., SLOT_CAPS[0][1] - 2.5))
    assert covers(second, (-22.75, 24., SLOT_CAPS[1][1] + 2.5))
    assert not covers(first, midpoint(old.hole)) and not covers(second, midpoint(old.hole))
    assert solid_difference.compare(edited.original.body, edited.current.body, reader, Event()) == result
    other_orientation = replace(old.hole, direction=tuple(-v for v in old.hole.direction))
    fake_choice = replace(old, hole=other_orientation)
    fake_study = replace(original.current.study,
                         choices=tuple(fake_choice if choice is old else choice
                                       for choice in original.current.study.choices))
    mismatched = replace(edited.original, study=fake_study)
    spliced = replace(edited, states=(mismatched, edited.current))
    refuses("input", plate_difference.compare, spliced, 0, 1, reader, Event())
    print("PASS symmetric slot length change, two stable tip regions and stale slot orientation", flush=True)


def refuses(codes, action, *args, **kwargs):
    from qcam_core import solid_difference
    expected = (codes,) if isinstance(codes, str) else codes
    try:
        action(*args, **kwargs)
    except solid_difference.DifferenceError as error:
        assert error.code in expected, (expected, error.code, str(error))
        assert not any(str(value) in str(error) for value in args if isinstance(value, Path))
        return
    raise AssertionError(f"{action.__name__} accepted invalid evidence, expected {expected}")


def check_history_rejection(history, other, reader):
    from qcam_core import plate_difference, plate_history
    compare = plate_difference.compare
    saved = plate_history.pack(history)
    for i, j in ((-1, 2), (0, 3), (False, 1), (0, True), (1., 2), (0, None)):
        refuses("input", compare, history, i, j, reader, Event())
    refuses("input", compare, history.seek(1), 0, 2, reader, Event())
    spliced = replace(history, states=(other.original, *history.states[1:]))
    refuses("input", compare, spliced, 0, 2, reader, Event())
    state = history.current
    for changed in (
        replace(state, change=replace(state.change, value=3.)),
        replace(state, _checked_inputs=None),
        replace(state, study=other.current.study),
        replace(state, study=replace(state.study, library=replace(state.study.library, sha256="0" * 64))),
        replace(state, study=replace(state.study, choices=state.study.choices[::-1])),
        replace(state, body=replace(state.body, raw=history.original.body.raw)),
    ):
        altered = replace(history, states=(*history.states[:-1], changed))
        refuses("input", compare, altered, 0, 2, reader, Event())
    initial = history.seek(0)
    singleton = replace(initial, states=(initial.current,))
    check_result(compare(singleton, 0, 0, reader, Event()), singleton.current, singleton.current, 0., 0.)
    invalid_singleton = replace(singleton, states=(replace(singleton.current, _checked_inputs=None),))
    refuses("input", compare, invalid_singleton, 0, 0, reader, Event())
    assert plate_history.pack(history) == saved
    print("PASS invalid history, stale state, study, library, and input rejection", flush=True)


def check_body_rejection(history, other, reader):
    from qcam_core import part_review, solid_difference
    compare = solid_difference.compare
    before, after = history.original.body, history.current.body
    for offset in ((False, 0, 0), (0, float("inf"), 0), (0, 0, 100001), [0, 0, 0]):
        refuses("input", compare, before, after, reader, Event(), offset=offset)
    for body in (replace(before, raw=after.raw), replace(before, assembly_v2=True),
                 replace(before, index=after.index)):
        refuses("input", compare, body, after, reader, Event())
    for alias in (False, 0.0):
        changed = dict(before.index.items)
        changed["face:0"] = replace(changed["face:0"], face_ids=(alias,))
        index = replace(before.index, items=MappingProxyType(changed))
        assert index == before.index
        refuses("input", compare, replace(before, index=index), after, reader, Event())
    bound = list(before.mesh["bounds"])
    bound[1] -= .01
    dimensions = list(before.mesh["size"])
    dimensions[1] += .01
    for mesh in (
        dict(before.mesh, volume=before.mesh["volume"] - 10.),
        dict(before.mesh, units="inch"),
        dict(before.mesh, bounds=bound, size=dimensions),
        dict(other.original.body.mesh, step_id=digest(before.raw)),
    ):
        # Re-index the actual mesh copy so a coherent index alone cannot authorize it.
        index = part_review.index_part(mesh, before.key)
        body = replace(before, mesh=mesh, index=index)
        refuses(("input", "unresolved", "invalid_result"), compare, body, after, reader, Event())
    refuses("reader", compare, before, after, Path("relative-python"), Event())
    refuses("reader", compare, before, after, reader.with_name("reader-file-does-not-exist"), Event())
    cancel = Event()
    cancel.set()
    with patch.object(subprocess, "Popen") as spawn:
        refuses("cancelled", compare, before, after, reader, cancel)
        spawn.assert_not_called()
    print("PASS changed STEP evidence, ordinary offset typing, missing reader and entry cancel", flush=True)


def check_result_rejection(history, result):
    from qcam_core import solid_difference
    before, after = history.original.body, history.current.body
    ring, = result.removed
    for invalid in (
        replace(result, _receipt=()),
        replace(result, request_id="z" * 64),
        replace(result, request_id="0" * 64),
        replace(result, before_key=after.key),
        replace(result, after_geometry=before.index.geometry_digest),
        replace(result, offset=(0., 1., 0.)),
        replace(result, before_mm3=True),
        replace(result, after_mm3=float("inf")),
        replace(result, added_mm3=-1.),
        replace(result, shared_mm3=result.shared_mm3 + .01),
        replace(result, band_mm=float("nan")),
        replace(result, removed=result.removed * 129),
        *[replace(result, removed=(component,)) for component in (
            replace(ring, volume_mm3=ring.volume_mm3 / 2),
            replace(ring, bounds_mm=(*ring.bounds_mm[:3], *ring.bounds_mm[:3])),
            replace(ring, before_faces=ring.before_faces + ring.before_faces),
            replace(ring, after_faces=(-1,)),
            replace(ring, after_faces=(next(i for i in range(len(after.mesh["faces"]))
                                            if i not in ring.after_faces),)),
            replace(ring, triangles=(0, 0, 0)),
            replace(ring, triangles=ring.triangles[:-3]),
            replace(ring, triangles=(*ring.triangles[3:], *ring.triangles[:3])),
            replace(ring, after_faces=(len(after.mesh["faces"]),)),
            replace(ring, after_faces=(True,)),
            replace(ring, vertices=ring.vertices[:-1]),
            replace(ring, triangles=ring.triangles[:-1]),
            replace(ring, vertices=(1e9, *ring.vertices[1:])),
            replace(ring, vertices=(float("nan"), *ring.vertices[1:])),
            replace(ring, vertices=(1., *ring.vertices[1:])),
            replace(ring, triangles=(True, *ring.triangles[1:])),
            replace(ring, triangles=(len(ring.vertices), *ring.triangles[1:])),
            replace(ring, vertices=ring.vertices[0:3] * 45001),
            replace(ring, vertices=()),
        )],
    ):
        assert not solid_difference.matches(before, after, invalid), invalid.request_id
    no_mesh = replace(result, removed=(replace(ring, vertices=(), triangles=()),))
    assert solid_difference.matches(before, after, no_mesh)
    assert not solid_difference.matches(after, before, result)
    assert not solid_difference.matches(before, after, result, offset=(0., 0., 1.))
    print("PASS reply ticket, volumes, meshes, limits, strict face IDs and optional display", flush=True)


def check_worker_lifecycle(history, result, reader):
    from qcam_core import plate_history, solid_difference
    compare = solid_difference.compare
    before, after = history.original.body, history.current.body
    saved = plate_history.pack(history)
    spawn, decode = subprocess.Popen, solid_difference._decode
    children = []

    def launch(*args, **kwargs):
        child = spawn(*args, **kwargs)
        children.append((child, kwargs["cwd"]))
        assert child.poll() is None
        return child

    def cleaned():
        child, folder = children[-1]
        assert child.returncode is not None and not folder.exists()
        try:
            os.waitpid(child.pid, os.WNOHANG)
        except ChildProcessError:
            return
        raise AssertionError("The comparison child was not reaped")

    cancel = Event()

    def launch_cancelled(*args, **kwargs):
        child = launch(*args, **kwargs)
        cancel.set()
        return child

    with patch.object(subprocess, "Popen", side_effect=launch_cancelled) as invoked:
        refuses("cancelled", compare, before, after, reader, cancel)
        invoked.assert_called_once()
    cleaned()

    with patch.object(subprocess, "Popen", side_effect=launch) as invoked:
        with patch.object(solid_difference, "_TIMEOUT", .001):
            refuses("timeout", compare, before, after, reader, Event())
        invoked.assert_called_once()
    cleaned()

    with patch.object(subprocess, "Popen") as blocked:
        with patch.object(solid_difference, "_SHA", "0" * 64):
            refuses("reader", compare, before, after, reader, Event())
        with patch.object(solid_difference, "_CHECKS_SHA", "0" * 64):
            refuses("reader", compare, before, after, reader, Event())
        blocked.assert_not_called()

    def corrupt_wire(path):
        # All probes are mutations of the genuine reader's bounded reply.
        raw = path.read_bytes()
        message = json.loads(raw)
        malformed = (
            ("invalid_result", raw.replace(b"{", b'{"request_id":"duplicate",', 1)),
            ("invalid_result", json.dumps({**message, "debug": {}}).encode("ascii")),
            ("invalid_result", json.dumps({**message, "band_mm": float("inf")}).encode("ascii")),
            ("invalid_result", json.dumps({**message, "added": True}).encode("ascii")),
            ("budget", raw + b" " * (5 * 1024 * 1024)),
        )
        for code, payload in malformed:
            path.write_bytes(payload)
            refuses(code, decode, path)

        optional = message["removed"][0]
        optional["vertices"] = optional["triangles"] = []
        path.write_bytes(json.dumps(message).encode("ascii"))
        optional_result = decode(path)
        assert solid_difference.matches(before, after, optional_result)
        assert optional_result.removed_mm3 == result.removed_mm3

        path.write_bytes(raw)
        answer = decode(path)
        request = path.with_name("request.json")
        with request.open("ab") as altered:
            altered.write(b" ")
        return answer

    with patch.object(subprocess, "Popen", side_effect=launch):
        with patch.object(solid_difference, "_decode", side_effect=corrupt_wire) as invoked:
            refuses("invalid_result", compare, before, after, reader, Event())
            invoked.assert_called_once()
    cleaned()

    cancel.clear()

    def late(path):
        reply = decode(path)
        assert reply == result
        cancel.set()
        return reply

    with patch.object(subprocess, "Popen", side_effect=launch):
        with patch.object(solid_difference, "_decode", side_effect=late) as invoked:
            refuses("cancelled", compare, before, after, reader, cancel)
            invoked.assert_called_once()
    cleaned()
    assert plate_history.pack(history) == saved
    print("PASS genuine child cancellation, timeout, reaping, malformed wire and late response", flush=True)


def check_thin_edit(history, reader):
    from qcam_core import plate_difference, plate_history, solid_difference
    start = history.seek(0)
    for child in (start.original, history.states[1]):
        # A genuine sub-band translation cannot silently become a coincident pair.
        refuses("unresolved", solid_difference.compare, start.original.body, child.body,
                reader, Event(), offset=(.0000001, 0, 0))
    thin = start.apply(plate_history.Change("move", "+Y", .00005), reader, Event())
    near(thin.current.body.mesh["volume"] - thin.original.body.mesh["volume"], 120 * .00005)
    saved = plate_history.pack(thin)
    refuses("unresolved", plate_difference.compare, thin, 0, 1, reader, Event())
    assert plate_history.pack(thin) == saved
    print("PASS exact volume withheld for verified near-band side edit", flush=True)


def main():
    from qcam_core.cutter_library import load_cutters
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("long", type=Path)
    parser.add_argument("short", type=Path)
    parser.add_argument("library_folder", type=Path)
    args = parser.parse_args()
    paths = (args.long.resolve(), args.short.resolve(), args.library_folder.resolve() / "Copenhagen.tools")
    reader = Path(os.environ["QCAM_READER_PYTHON"]).absolute()
    verify_files(paths)
    start = monotonic()
    try:
        library = load_cutters(paths[2])
        assert library.sha256 == PINS[2]
        histories, results = {}, {}
        with TemporaryDirectory(prefix="qcam-cad-difference-oracle-") as directory:
            folder = Path(directory)
            for length, path in zip(LENGTHS, paths[:2], strict=True):
                histories[length] = history = import_history(path, library, reader)
                check_automatic(history, length, library, reader, folder)
                independent_reader(history, path, reader, length, folder)
                results[length] = compare_pairs(history, length, reader)
        short, long = histories[48], histories[144]
        check_retained(short, library, reader)
        check_slot(short, reader)
        check_history_rejection(short, long, reader)
        check_body_rejection(short, long, reader)
        check_result_rejection(short, results[48])
        check_worker_lifecycle(short, results[48], reader)
        check_thin_edit(short, reader)
    finally:
        verify_files(paths)
    print(f"PASS public Plate difference ({monotonic() - start:.1f} s)", flush=True)


if __name__ == "__main__":
    if len(sys.argv) == 6 and sys.argv[1] == "--classify":
        classify(tuple(map(Path, sys.argv[3:])), int(sys.argv[2]))
    else:
        runpy.run_path(str(ROOT / "launch.py"))["verify"]()
        sys.path.insert(0, str(ROOT))
        main()

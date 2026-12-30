"""Exercise Qt-free Plate project replay with pinned public STEP and Fusion inputs."""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from qcam_core import part, plate_edit, plate_history, plate_project, plate_slots, setup_project
from qcam_core.cutter_library import load_cutters
from qcam_core.plate_stock import analyze_stock
from qcam_core.simulation import simulate
from tests.public_plate_slots import LONG, REV, SHORT, midpoint, same_profile, study_profile


V1, V2, V3 = ("qcam.plate/1", "qcam.plate/2", "qcam.plate/3")
EPS = 1e-5
HEADER_LIMIT = 16_384
STEP_LIMIT = 16 * 1024 * 1024
LIBRARIES = {
    "Copenhagen.tools": "dd4aa45bdd576dd5026334f9a27d2fd197107aadc14aaea92fb8551e8d8aa473",
    "Carbide3D.json": "fa2c6aec2d7214a212b0a53800e133640a229f97aea6bc014d1b118abc8cc3ac",
    "Langmuir.json": "e274c7d1fac0a85a24e32aea6fab750747299b5451f578f478c2f5133a6f8b4c",
}

# Independent N48 cold transfers recorded before the v3 reader and writer.
SHORT_REVISIONS = (
    (SHORT.sha, "6e7f82a41a8200636c1edaa55bc10d85575bb530b29ce407ce7d9e09fdd9f16f"),
    ("4ffbc48ca04f284360500252adbae3e0c5a03285bf9bee09daad0eb446c4467f",
     "7d0cdbc0dc437d982aa7f3fb90785e80bb47967890aa69214fb9c56c51a882b9"),
    ("bbb68c1882a0b5c4acfcf4fddab61e5f38a7f02dc2b1370992144bea45143ae2",
     "53ae0da3cf954eb50ba759d24e9cc439ec34ddbd63fed2a5f9d23441c37e4972"),
    ("fd42bff84d306d93e3d22d78d75ad49292b1c84aa302794f9fc7dcc22c4c288f",
     "e82693ba2da2e1ad9fbaba9d304a6e74050bb9b9ac2d562bd526757bde9ba6fe"),
    ("af8c1ee41ee06be608206e7cdb3b5cf92c279d76364f5f20222cb76775e173be",
     "b0453c53e34c6c2a82a36fac6483945d25bb04ea87bd84b63e37c6d256c03c83"),
)
SHORT_LENGTHS = (8.686291501015, 10.686292, 10.686292, 10.686292, 11.686292)
SHORT_KINDS = ("slot", "move", "bore", "slot")


def digest(data):
    return sha256(data).hexdigest()


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")


def reseal(header, raw):
    unsigned = {key: value for key, value in header.items() if key != "header_sha256"}
    return canonical(dict(unsigned, header_sha256=digest(canonical(unsigned)))) + b"\n" + raw


def close(actual, expected):
    assert math.isclose(actual, expected, rel_tol=0, abs_tol=EPS), (actual, expected)


def refusal(label, action, pattern=None):
    try:
        action()
    except ValueError as error:
        if pattern is not None:
            assert re.search(pattern, str(error), re.IGNORECASE), (label, str(error))
    else:
        raise AssertionError(f"Accepted {label}")


def pins(args):
    paths = {args.short: SHORT.sha, args.long: LONG.sha}
    if args.rev is not None:
        paths[args.rev] = REV.sha
    paths.update({args.libraries / name: value for name, value in LIBRARIES.items()})
    for path, value in paths.items():
        assert digest(path.read_bytes()) == value, f"Use the pinned original {path.name}."


def library_at(folder, name="Copenhagen.tools"):
    return load_cutters(folder / name, expected_sha256=LIBRARIES[name])


def begin(path, library, reader):
    body = setup_project.import_step(path, reader, Event())
    return plate_history.History.begin(body, simulate(body, library))


def original_slot(study, original):
    choice, = [choice for choice in study.choices
               if choice.slot and same_profile(study_profile(choice), (original.width, original.ends))]
    assert tuple(face + 1 for face in choice.hole.faces) == original.faces
    return choice


def short_slot(state):
    yz = midpoint(*SHORT.ends)
    choice, = [choice for choice in state.study.choices
               if choice.slot and math.dist(midpoint(*study_profile(choice)[1]), yz) <= EPS]
    return choice


def center_bore(state):
    choice, = [choice for choice in state.study.choices if choice.hole.kind == "Through hole"
               and math.dist(choice.hole.center[1:], (24., -21.5)) <= EPS]
    return choice


def mixed(initial, reader):
    first = original_slot(initial.current.study, SHORT)
    result = initial.apply(plate_history.Change.slot(first, SHORT_LENGTHS[1]), reader, Event())
    result = result.apply(plate_history.Change("move", "+Y", 1.), reader, Event())
    result = result.apply(plate_history.Change.bore(center_bore(result.current), 14.5), reader, Event())
    return result.apply(plate_history.Change.slot(short_slot(result.current), SHORT_LENGTHS[4]),
                        reader, Event()).seek(2)


def check_short(history, library, cursor):
    assert history.cursor == cursor and len(history.states) == 5
    original = history.states[0]
    assert original.change is None and history.current is history.states[cursor]
    assert tuple(s.change.kind for s in history.states[1:]) == SHORT_KINDS
    assert tuple(s.change.value for s in history.states[1:]) == (10.686292, 1., 14.5, 11.686292)
    assert history.states[2].change.target == "+Y"
    first, last = (history.states[index].change.target for index in (1, 4))
    for target in (first, last):
        assert type(target) is plate_slots.Target
        assert math.dist(target.midpoint_mm, (-22.75, *midpoint(*SHORT.ends))) <= EPS
        assert math.dist(target.axis, (1., 0., 0.)) <= EPS
        assert math.dist(target.direction, (0., 0., 1.)) <= EPS
        close(target.width_mm, 4.)
        close(target.depth_mm, 2.5)
    assert math.dist(history.states[3].change.target, (-22.75, 24., -21.5)) <= EPS

    for index, (state, length, (source, geometry)) in enumerate(
            zip(history.states, SHORT_LENGTHS, SHORT_REVISIONS, strict=True)):
        body, study, stock = state.body, state.study, state.stock
        assert history.seek(index).current is state
        assert digest(body.raw) == source and body.key == study.source_key == "step:" + source
        assert body.index.geometry_digest == study.geometry == geometry
        assert study.library == library and len(study.choices) == study.simulated == SHORT.openings
        slot = short_slot(state).hole
        close(slot.diameter + slot.span, length)
        close(slot.diameter, 4.)
        close(slot.depth, 2.5)
        diameter = 14.5 if index >= 3 else 14.
        close(center_bore(state).hole.diameter, diameter)
        side = 49. if index >= 2 else 48.
        assert math.dist(body.mesh["bounds"], (-24., 0., -45.5, -21.5, side, 2.5)) <= EPS
        volume = (SHORT.volume - (length - SHORT_LENGTHS[0]) * 4. * 2.5
                  + (side - 48.) * 48. * 2.5 - (diameter**2 - 14.**2) * math.pi * 2.5 / 4)
        close(body.mesh["volume"], volume)
        assert stock.available and stock.axis == 0, stock.reason
        close(stock.initial, side * 48. * 2.5)
        close(stock.target, volume)
        close(stock.unresolved, 0.)
        close(stock.initial - stock.covered, volume)
        assert study == simulate(body, library)
        assert stock == analyze_stock(body, study)


def result_fields(state):
    """Project the documented wire fields from ordinary body and study evidence."""
    return dict(source=digest(state.body.raw), geometry=state.body.index.geometry_digest,
                openings=len(state.study.choices), volume_mm3=state.body.mesh["volume"])


def checked_v3(history, source_path):
    data = plate_history.pack(history)
    assert plate_history.project_schema(data) == V3 and plate_history.is_history(data)
    headline, raw = data.split(b"\n", 1)
    header = json.loads(headline)
    assert len(headline) <= HEADER_LIMIT
    assert raw == source_path.read_bytes()
    assert header.keys() == {"schema", "rebuild", "source", "original", "library",
                             "cursor", "steps", "header_sha256"}
    assert header["schema"] == V3 and header["rebuild"] == "plate_history/2"
    assert header["source"] == dict(name=source_path.name,
                                    unit=history.original.body.mesh["units"], size=len(raw))
    assert header["cursor"] == history.cursor
    assert header["library"] == LIBRARIES["Copenhagen.tools"]
    assert header["original"] == result_fields(history.original)
    for recipe, state in zip(header["steps"], history.states[1:], strict=True):
        change = state.change
        if change.kind == "slot":
            target = change.target
            encoded = dict(midpoint_mm=list(target.midpoint_mm), axis=list(target.axis),
                           direction=list(target.direction), width_mm=target.width_mm,
                           depth_mm=target.depth_mm)
        else:
            encoded = list(change.target) if change.kind == "bore" else change.target
        assert recipe == dict(target=encoded, kind=change.kind, value=change.value,
                              result=result_fields(state))
    assert reseal(header, raw) == data
    return data


def change_field(header, path, value):
    changed = deepcopy(header)
    field = changed
    for item in path[:-1]:
        field = field[item]
    field[path[-1]] = value
    return changed


def check_dispatch(data):
    encoded = canonical({"schema": V3})
    for schema in (V1, V2, V3):
        # Dispatch checks only the bounded top-level schema. Readers verify the payload.
        probe = canonical({"schema": schema}) + b"\n"
        assert plate_history.project_schema(probe) == schema
        assert plate_history.is_history(probe) is (schema != V1)
    assert plate_history.project_schema(encoded.ljust(HEADER_LIMIT, b" ") + b"\n") == V3
    invalid = {
        "oversized header": encoded.ljust(HEADER_LIMIT + 1, b" ") + b"\n",
        "oversized project": data.ljust(STEP_LIMIT + HEADER_LIMIT + 2, b" "),
        "no separator": encoded,
        "empty header": b"\n" + data,
        "bytearray": bytearray(data),
        "nested schema only": b'{"nested":{"schema":"qcam.plate/3"}}\n',
        "unknown version": b'{"schema":"qcam.plate/30"}\n',
        "malformed schema type": b'{"schema":[]}\n',
        "duplicate schema": b'{"schema":"qcam.plate/3","schema":"qcam.plate/3"}\n',
        "duplicate nested key": b'{"schema":"qcam.plate/3","data":{"x":0,"x":0}}\n',
        "non-ASCII metadata": b'{"schema":"qcam.plate/3","name":"\xc3\xa9"}\n',
        "non-finite numbers": b'{"schema":"qcam.plate/3","data":1e999}\n',
    }
    for label, probe in invalid.items():
        refusal(label, lambda: plate_history.project_schema(probe))
        assert not plate_history.is_history(probe), label
    return invalid


def check_metadata(data, v2, root, libraries, reader, library):
    headline, raw = data.split(b"\n", 1)
    header = json.loads(headline)
    invalid = check_dispatch(data)
    cases = (
        ("unexpected header key", ("export",), {}),
        ("unsupported engine", ("rebuild",), "plate_history/99"),
        ("wrong engine version", ("rebuild",), "plate_history/1"),
        ("object engine", ("rebuild",), {}),
        ("negative cursor", ("cursor",), -1),
        ("too-large cursor", ("cursor",), 5),
        ("boolean cursor", ("cursor",), True),
        ("floating cursor", ("cursor",), 2.0),
        ("path basename", ("source", "name"), "../part.STEP"),
        ("backslash basename", ("source", "name"), "folder\\part.STEP"),
        ("control basename", ("source", "name"), "part\x00.STEP"),
        ("wrong extension", ("source", "name"), "part.qplate"),
        ("unknown unit", ("source", "unit"), "furlong"),
        ("unsupported unit type", ("source", "unit"), []),
        ("false size", ("source", "size"), True),
        ("extra source field", ("source", "child"), "cache"),
        ("wrong length", ("source", "size"), len(raw) - 1),
        ("noncanonical library hash", ("library",), header["library"].upper()),
        ("positive count bound", ("original", "openings"), 513),
        ("boolean opening count", ("original", "openings"), True),
        ("boolean volume", ("original", "volume_mm3"), True),
        ("zero volume", ("original", "volume_mm3"), 0),
        ("v2 coverage in v3", ("original", "covered"), 21),
        ("empty timeline", ("steps",), []),
        ("too many edits", ("steps",), [header["steps"][0]] * 13),
        ("v3 without slot", ("steps",), [header["steps"][1]] * 3),
        ("unexpected step key", ("steps", 0, "mesh"), []),
        ("unknown kind", ("steps", 3, "kind"), "scale"),
        ("unknown side", ("steps", 1, "target"), "Y"),
        ("zero move", ("steps", 1, "value"), 0),
        ("wrong coordinate count", ("steps", 2, "target"), [24., -21.5]),
        ("boolean coordinate", ("steps", 2, "target"), [True, 24., -21.5]),
        ("string bore diameter", ("steps", 2, "value"), "14.5"),
        ("boolean slot length", ("steps", 0, "value"), True),
        ("oversized slot length", ("steps", 0, "value"), 100_001),
        ("invalid slot shape", ("steps", 0, "target"), [24., -35., -22.75]),
        ("slot uses face IDs", ("steps", 0, "target", "faces"), [1, 28, 29, 30]),
        ("out-of-range midpoint", ("steps", 0, "target", "midpoint_mm"), [0, 0, 100_001]),
        ("non-orthogonal slot basis", ("steps", 0, "target", "axis"), [0., 0., 1.]),
        ("non-unit slot basis", ("steps", 0, "target", "direction"), [0., 0., 2.]),
        ("noncanonical axis sign", ("steps", 0, "target", "axis"), [-1., 0., 0.]),
        ("noncanonical negative zero", ("steps", 0, "target", "axis"), [1., -0., 0.]),
        ("noncanonical direction sign", ("steps", 0, "target", "direction"), [0., 0., -1.]),
        ("zero slot width", ("steps", 0, "target", "width_mm"), 0),
        ("boolean slot depth", ("steps", 0, "target", "depth_mm"), False),
        ("wrong result field type", ("steps", 3, "result", "geometry"), [0]),
    )
    invalid.update({label: reseal(change_field(header, path, value), raw)
                    for label, path, value in cases})
    invalid["bad checksum"] = canonical(dict(header, header_sha256="0" * 64)) + b"\n" + raw
    invalid["leading whitespace"] = b" " + data
    invalid["noncanonical number"] = headline.replace(b'"value":14.5', b'"value":145e-1') + b"\n" + raw
    invalid["nested duplicate"] = data.replace(b'"depth_mm":2.5', b'"depth_mm":2.5,"depth_mm":2.5', 1)
    invalid["changed source"] = headline + b"\n" + raw.replace(b"2017-05-05", b"2018-05-05", 1)
    assert invalid["changed source"] != data
    invalid["trailing payload"] = data + b"extra"
    for label, changed_raw in {
        "resealed extra bytes": raw + b"extra",
        "resealed second STEP exchange": raw + raw,
        "resealed missing STEP terminator": raw[:raw.rfind(b"END-ISO-10303-21;")],
        "resealed data between terminators": raw + b"extra\nEND-ISO-10303-21;",
    }.items():
        changed = deepcopy(header)
        changed["source"]["size"] = len(changed_raw)
        changed["original"]["source"] = digest(changed_raw)
        invalid[label] = reseal(changed, changed_raw)
    old_head, old_raw = v2.split(b"\n", 1)
    old = json.loads(old_head)
    old["steps"][0].update({key: header["steps"][0][key] for key in ("kind", "target", "value")})
    invalid["slot in resealed v2"] = reseal(old, old_raw)

    lookalike_path = root / library.name
    with ZipFile(libraries / library.name) as original:
        lookalike_path.write_bytes(original.read("tools.json"))
    lookalike = load_cutters(lookalike_path)
    assert lookalike.name == library.name and lookalike.rows == library.rows
    assert lookalike.sha256 != library.sha256
    wrong_library = library_at(libraries, "Carbide3D.json")
    cancelled = Event()
    cancelled.set()
    with patch.object(part, "read_part") as read_part, patch.object(plate_edit, "_rebuild") as worker:
        for label, probe in invalid.items():
            refusal(label, lambda: plate_history.restore(probe, library, reader, Event()))
        for other in (lookalike, wrong_library, None):
            refusal("wrong library", lambda: plate_history.restore(data, other, reader, Event()), "same.*library")
        refusal("pre-cancelled open", lambda: plate_history.restore(data, library, reader, cancelled),
                "cancel")
        read_part.assert_not_called()
        worker.assert_not_called()
    return len(invalid)


def check_legacy(history, reader, library):
    # Replace an active branch from Original and drop every slot in redo.
    branch = history.seek(0).apply(plate_history.Change("move", "+Y", 1.), reader, Event())
    branch = branch.apply(plate_history.Change.bore(center_bore(branch.current), 14.5),
                          reader, Event()).seek(1)
    assert branch.states[0] is history.states[0] and len(branch.states) == 3
    assert branch.current.change.kind == "move" and branch.seek(2).current.change.kind == "bore"
    refusal("discarded redo", lambda: branch.seek(3))
    body = branch.original.body
    legacy = dict(schema=V2, rebuild="plate_history/1", library=library.sha256, cursor=1,
                  source=dict(name=body.name, unit=body.mesh["units"], size=len(body.raw)),
                  original=dict(result_fields(branch.original), covered=21),
                  steps=[
                      dict(kind="move", target="+Y", value=1.,
                           result=dict(result_fields(branch.states[1]), covered=21)),
                      dict(kind="bore", target=list(branch.states[2].change.target), value=14.5,
                           result=dict(result_fields(branch.states[2]), covered=21)),
                  ])
    data = plate_history.pack(branch)
    assert data == reseal(legacy, body.raw)
    assert plate_history.project_schema(data) == V2 and plate_history.is_history(data)
    reopened = plate_history.restore(data, library, reader, Event())
    assert reopened.cursor == 1 and len(reopened.states) == 3
    for seen, wanted in zip(reopened.states, branch.states, strict=True):
        assert seen.body.raw == wanted.body.raw and seen.study == wanted.study
        assert seen.stock == wanted.stock and seen.change == wanted.change
    assert plate_history.pack(reopened) == data
    return data


def check_transaction_failures(data, selected, archive, long_path, reader, library):
    header_bytes, original = data.split(b"\n", 1)
    header = json.loads(header_bytes)
    first, move, bore, last = header["steps"]
    root = selected.seek(0)
    # The corresponding slot reflected across the midline can accept the same edit.
    across = (24., -43. - midpoint(*SHORT.ends)[1])
    alternate, = [choice for choice in root.current.study.choices if choice.slot
                  and math.dist(choice.hole.center[1:], across) <= EPS]
    alternate_target = plate_slots.target(alternate)
    actual_target = dict(first["target"], midpoint_mm=alternate_target.midpoint_mm,
                         axis=alternate_target.axis, direction=alternate_target.direction,
                         width_mm=alternate_target.width_mm, depth_mm=alternate_target.depth_mm)
    challenges = (
        ("different legal slot length in redo", ("steps", 3, "value"), 11.436292, 4),
        ("different existing slot target", ("steps", 0, "target"), actual_target, 1),
        ("substituted child source digest", ("steps", 0, "result", "source"), last["result"]["source"], 1),
        ("substituted child geometry digest", ("steps", 2, "result", "geometry"), move["result"]["geometry"], 3),
        ("swapped first two recipes", ("steps",), [move, first, bore, last], 1),
        ("substituted pre-bore state in redo", ("steps", 2, "result"), move["result"], 3),
        ("slot no-op in redo", ("steps", 3, "value"), SHORT_LENGTHS[1], 4),
    )
    for label, path, value, step in challenges:
        probe = reseal(change_field(header, path, value), original)
        with patch.object(plate_edit, "_rebuild", wraps=plate_edit._rebuild) as worker:
            refusal(label, lambda: plate_history.restore(probe, library, reader, Event()),
                    rf"step {step}\b")
            # The final no-op is refused by its preceding verified geometry before a worker.
            assert worker.call_count == (step - 1 if label.startswith("slot no-op") else step), label

    other = long_path.read_bytes()
    substitute = deepcopy(header)
    substitute["original"]["source"] = digest(other)
    substitute["source"]["size"] = len(other)
    with patch.object(part, "read_part", wraps=part.read_part) as read_part:
        probe = reseal(substitute, other)
        refusal("valid substitute with resealed source hash",
                lambda: plate_history.restore(probe, library, reader, Event()), "original.*evidence")
        assert read_part.call_count == 1

    token = Event()
    rebuild = plate_edit._rebuild

    def cancel_after_real_rebuild(body, request, path, cancel):
        built = rebuild(body, request, path, cancel)
        assert digest(built.raw) == SHORT_REVISIONS[1][0]
        token.set()
        return built

    with patch.object(plate_edit, "_rebuild", side_effect=cancel_after_real_rebuild) as worker:
        refusal("cancellation during replay", lambda: plate_history.restore(data, library, reader, token),
                "cancel")
        assert worker.call_count == 1 and token.is_set()

    # Exercise the retention limits with the exact memory use of these real states.
    for field, exact in (
        ("_MAX_INPUT", sum(len(state.body.raw) for state in selected.states)),
        ("_MAX_INDICES", sum(len(state.body.mesh["triangles"]) for state in selected.states)),
    ):
        with patch.object(plate_history, field, exact):
            assert selected.seek(4).current is selected.states[4]
        with patch.object(plate_history, field, exact - 1):
            refusal(field, lambda: selected.seek(4), "memory limit")

    rejected = plate_history.Change.slot(short_slot(root.current), SHORT_LENGTHS[0] + 8.)
    refusal("rejected replacement branch", lambda: root.apply(rejected, reader, Event()))
    revised = selected.revise(1, 10.186292, reader, Event())
    assert revised.cursor == 2 and len(revised.states) == 5
    close(short_slot(revised.current).hole.span + 4., 10.186292)
    close(short_slot(revised.seek(4).current).hole.span + 4., SHORT_LENGTHS[4])
    revised_data = plate_history.pack(revised)
    assert revised_data != data and plate_history.project_schema(revised_data) == V3
    refusal("invalidated last slot", lambda: selected.revise(1, 12.186292, reader, Event()),
            r"step 4.*slot midpoint.*-22[.]75, 24, -35[.]156854")
    check_short(selected, library, 2)
    assert plate_history.pack(selected) == archive.read_bytes() == data
    return len(challenges) + 1


def check_second(path, original, library, reader):
    first = begin(path, library, reader)
    choice = original_slot(first.current.study, original)
    length = original.width + math.dist(*original.ends)
    increased = round(length + 0.5, 6)
    history = first.apply(plate_history.Change.slot(choice, increased), reader, Event())
    data = checked_v3(history, path)
    restored = plate_history.restore(data, library, reader, Event())
    assert restored.cursor == 1 and len(restored.states) == 2
    assert plate_history.pack(restored) == data and restored.original.body.raw == path.read_bytes()
    assert restored.current.body.raw == history.current.body.raw
    assert restored.current.study == simulate(restored.current.body, library)
    assert len(restored.current.study.choices) == original.openings
    index = restored.current.change.locate_opening(restored.current.study)
    edited = restored.current.study.choices[index].hole
    close(edited.diameter + edited.span, increased)
    close(edited.diameter, original.width)
    close(edited.depth, original.depth)
    close(restored.current.stock.target,
          original.volume - (increased - length) * original.width * original.depth)
    if original is REV:
        assert choice.tool is None and restored.current.study.choices[index].tool is None
    print(f"PASS second source {path.name} archive {digest(data)}", flush=True)


def fresh_check(args, reader):
    archive, evidence = map(Path, args.cold[:2])
    cursor = int(args.cold[2])
    library = library_at(args.libraries)
    data = archive.read_bytes()
    assert archive.parent != Path.cwd() and cursor in (0, 2)
    reopened = plate_history.restore(data, library, reader, Event())
    check_short(reopened, library, cursor)
    assert checked_v3(reopened, args.short) == data
    for index, state in enumerate(reopened.states):
        snapshot = evidence / str(index) / state.body.name
        raw = snapshot.read_bytes()
        assert raw == state.body.raw
        if cursor == 2:
            ordinary = setup_project.import_step(snapshot, reader, Event())
            assert ordinary.raw == raw and ordinary.key == state.body.key
            assert ordinary.index.geometry_digest == state.study.geometry
            assert simulate(ordinary, library) == state.study
            assert analyze_stock(ordinary, state.study) == state.stock
    if cursor == 0:
        regenerated = mixed(begin(args.short, library, reader), reader).seek(0)
        assert plate_history.pack(regenerated) == data
        for replayed, rebuilt in zip(reopened.states, regenerated.states, strict=True):
            assert replayed.body.raw == rebuilt.body.raw
            assert replayed.change == rebuilt.change and replayed.study == rebuilt.study
    assert archive.read_bytes() == data
    print(f"PASS cold cursor {cursor}/4 archive {digest(data)}", flush=True)


def isolated_open(args, root, archive, cursor):
    folder = root / f"cold-{cursor}"
    folder.mkdir()
    env = dict(os.environ, HOME=str(folder), TMPDIR=str(folder))
    cmd = [sys.executable, "-IB", str(Path(__file__).resolve()),
           str(args.short), str(args.long), str(args.libraries), "--cold",
           str(archive), str(root), str(cursor)]
    subprocess.run(cmd, cwd=folder, env=env, check=True, timeout=120)


def main(args, reader):
    library = library_at(args.libraries)
    with TemporaryDirectory(prefix="qcam-public-plate-replay-") as tmp:
        root = Path(tmp)
        initial = begin(args.short, library, reader)
        refusal("empty save", lambda: plate_history.pack(initial))
        history = mixed(initial, reader)
        check_short(history, library, 2)
        with patch.object(part, "read_part") as read_part, patch.object(plate_edit, "_rebuild") as worker:
            data = checked_v3(history, args.short)
            zero = checked_v3(history.seek(0), args.short)
            read_part.assert_not_called()
            worker.assert_not_called()
        for cursor, archive_data in ((2, data), (0, zero)):
            (root / f"saved-{cursor}.qplate").write_bytes(archive_data)
        for index, state in enumerate(history.states):
            folder = root / str(index)
            folder.mkdir()
            (folder / state.body.name).write_bytes(state.body.raw)
            print(f"PASS revision {index} {digest(state.body.raw)} {state.study.geometry}", flush=True)
        for cursor in (2, 0):
            isolated_open(args, root, root / f"saved-{cursor}.qplate", cursor)

        # A v1 tag dispatches to the separate reader. The integrator tests real v1 exchange.
        refusal("v3 given to v1 reader", lambda: plate_project.restore(data, library, reader, Event()))
        legacy = check_legacy(history, reader, library)
        assert plate_history.pack(history) == data
        print(f"PASS exact v2 projection at cursor 1/2 {digest(legacy)}", flush=True)
        malformed = check_metadata(data, legacy, root, args.libraries, reader, library)
        replay = check_transaction_failures(data, history, root / "saved-2.qplate",
                                            args.long, reader, library)
        print(f"PASS early refusals {malformed}, rehashed replay refusals {replay}, "
              "cancellation, rejected edits and retention bounds", flush=True)
        check_second(args.long, LONG, library, reader)
        if args.rev is not None:
            check_second(args.rev, REV, library, reader)
        assert (root / "saved-0.qplate").read_bytes() == zero


if __name__ == "__main__":
    assert __debug__ and sys.flags.isolated and sys.flags.dont_write_bytecode
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("short", "long", "libraries"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--rev", type=lambda value: Path(value).resolve())
    parser.add_argument("--cold", nargs=3, help=argparse.SUPPRESS)
    arguments = parser.parse_args()
    reader_python = Path(os.environ["QCAM_READER_PYTHON"])
    assert reader_python.is_absolute() and reader_python.is_file()
    pins(arguments)
    try:
        (fresh_check if arguments.cold else main)(arguments, reader_python)
    finally:
        pins(arguments)
    assert not any(name.startswith(("PySide6", "qcam_native")) for name in sys.modules)
    if not arguments.cold:
        print("PASS public Plate replay (Qt-free)")

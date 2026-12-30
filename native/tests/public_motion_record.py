"""Reopen the pinned public drawer motion record in an independent process."""
import argparse
from hashlib import sha256
from dataclasses import replace
import json
import math
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from qcam_core import cutter_library, motion, motion_record, setup_project, simulation
from qcam_native import motion_files
from tests.public_spindle_archive import ARCHIVE, NAME, STEP

PART = "eb2ca0dc954416e628931b09fa0285e4f8809c49c0dbc8bc5962b475bee597bf"
JAW = "eb9be8a39cf72832955cb3899035810aaf8491feb5671f48cb34437e62cec9e2"
LIBRARY = "e274c7d1fac0a85a24e32aea6fab750747299b5451f578f478c2f5133a6f8b4c"
PLACEMENT = (0., 0., 0.)
OFFSET = (0., 0.)
SELECTED = "holder-fixture"
GROUP = (1, 2, 3)


def pinned(path, digest):
    assert sha256(path.read_bytes()).hexdigest() == digest, path.name
    return path.resolve()


def refuses(exceptions, function, *args):
    try:
        function(*args)
    except exceptions:
        return
    raise AssertionError(f"{function.__name__} accepted an invalid input")


def inputs(drawer, jaw, library, spindle, reader):
    cancel = Event()
    primary = setup_project.import_step(drawer, reader, cancel)
    fixture = setup_project.import_step(jaw, reader, cancel)
    study = simulation.simulate(primary, cutter_library.load_cutters(library))
    source = motion.read_spindle(spindle)
    assert primary.key == "step:" + PART and fixture.key == "step:" + JAW
    assert study.library.sha256 == LIBRARY and source.digest == motion.HTNC
    return primary, fixture, study, source


def measured(request, primary, fixture, spindle, reader):
    data = motion.assess(request, primary.raw, fixture.raw, spindle, reader, Event())
    assert "error" not in data, data.get("error")
    assert data["request_id"] == sha256(request).hexdigest()
    witness = data["results"][SELECTED]
    assert witness["status"] == "overlap" and witness["fraction"] == .5
    assert witness["common"]
    assert math.isclose(witness["volume"], 1458.600836, rel_tol=0., abs_tol=1e-5)
    if spindle is not None and spindle.digest == motion.HTNC:
        assert math.isclose(math.dist(data["start"], data["end"]), 172.)
    return data


def reopen(path, drawer, jaw, library, spindle, reader):
    primary, fixture, study, source = inputs(drawer, jaw, library, spindle, reader)
    assert not source.indices
    record = motion_files.read(path)
    restored = motion_record.restore(record, primary, fixture, study, source)
    assert restored.selected == SELECTED and restored.axis == "X"
    assert tuple(restored.placement) == PLACEMENT and tuple(restored.offset) == OFFSET
    assert restored.spindle.digest == source.digest and restored.spindle.raw == source.raw
    assert restored.spindle.indices == GROUP and restored.spindle.axis == "+Y"
    assert restored.spindle.datum == (0., 0., 0.)
    request = motion.query(primary, fixture, restored.placement, study, restored.index,
                           restored.spindle, restored.axis, restored.offset)
    assert restored.request == request
    data = measured(request, primary, fixture, restored.spindle, reader)
    assert data["results"]["spindle-fixture"]["status"] == "separated"
    print(json.dumps(dict(request=request.hex(), selected=restored.selected,
                          pose=data["results"][restored.selected]["fraction"])))


def archive_check(archive, temp, primary, fixture, study, index, reader):
    source = motion.read_spindle(archive, NAME)
    assert source.archive == ARCHIVE and source.digest == STEP and source.member == NAME
    # The original bearing's first occurrence lacks a display mesh.
    # Solid 2 exercises archive identity without relying on that mesh.
    group = source.bind((2,), "+Z", (0., 0., 0.))
    request = motion.query(primary, fixture, PLACEMENT, study, index, group, "X", OFFSET)
    data = measured(request, primary, fixture, group, reader)
    record = motion_record.pack(primary, fixture, PLACEMENT, study, index, group,
                                "X", OFFSET, request, data, SELECTED)
    assert NAME.encode() not in record
    restored = motion_record.restore(record, primary, fixture, study, source)
    assert restored.spindle == group and restored.request == request
    refuses(ValueError, motion_record.restore, record, primary, fixture, study,
            replace(source, member=NAME.lower()))
    flat_path = Path(temp) / NAME
    flat_path.write_bytes(source.raw)
    flat = motion.read_spindle(flat_path)
    assert flat.digest == source.digest and not flat.archive and not flat.member
    refuses(ValueError, motion_record.restore, record, primary, fixture, study, flat)


def check_preview_holder(primary, fixture, study):
    choice, = study.choices
    other = study.library.rows[0]
    assert choice.partial and choice.preview.row == 3
    assert other.segments and other.segments == choice.preview.segments
    assert other.guid != choice.preview.guid and other.holder_name != choice.preview.holder_name
    # Equal holder geometry must not authorize a different cutter.
    stale = replace(study, choices=(replace(choice, preview=other),))
    refuses(ValueError, motion.query, primary, fixture, PLACEMENT, stale, 0, None, "X", OFFSET)
    original = json.loads(motion.query(primary, fixture, PLACEMENT, study, 0, None, "X", OFFSET))
    assert original["tool"] == choice.preview.guid
    assert original["segments"] == [list(segment) for segment in choice.preview.segments]


def exercise(drawer, jaw, library, spindle, reader, archive):
    primary, fixture, study, source = inputs(drawer, jaw, library, spindle, reader)
    check_preview_holder(primary, fixture, study)
    index, = (i for i, choice in enumerate(study.choices)
              if choice.disk and choice.disk.segments and not choice.disk.holder_issue)
    group = source.bind(GROUP, "+Y", (0., 0., 0.))
    request = motion.query(primary, fixture, PLACEMENT, study, index, group, "X", OFFSET)
    data = measured(request, primary, fixture, group, reader)
    record = motion_record.pack(primary, fixture, PLACEMENT, study, index, group,
                                "X", OFFSET, request, data, SELECTED)
    assert 0 < len(record) <= motion_record.MAX_BYTES == 32768
    doc = json.loads(record)
    assert "schema" in doc and "policy" in doc
    assert not set(doc).intersection(("results", "moving", "common", "volume"))
    assert all(str(path).encode() not in record for path in (drawer, jaw, library, spindle))
    restore_args = (primary, fixture, study, source)
    mixed = replace(primary, mesh=fixture.mesh)
    refuses(ValueError, motion_record.restore, record, mixed, fixture, study, source)
    for invalid in (b'{"index":0,' + record[1:], b'{"extra":NaN,' + record[1:],
                    b'{"extra":1e500,' + record[1:], b'{"extra":1,' + record[1:],
                    record.replace(b'holder-fixture', b'holder-part')):
        refuses(ValueError, motion_record.restore, invalid, *restore_args)
    mismatched = replace(study, library=replace(study.library, sha256=JAW))
    refuses(ValueError, motion_record.restore, record, primary, fixture, mismatched, source)
    refuses(ValueError, motion_record.restore, record, primary, fixture, study,
            replace(source, raw=fixture.raw))
    refuses(ValueError, motion_record.pack, primary, fixture, PLACEMENT, study, index, group,
            "X", OFFSET, request, data, "unknown")
    for field in ("schema", "policy"):
        altered = json.dumps({**doc, field: "unknown-version"}).encode()
        refuses(ValueError, motion_record.restore, altered, *restore_args)
    refuses(ValueError, motion_record.restore, record[:len(record) // 2], *restore_args)
    oversized = record.ljust(motion_record.MAX_BYTES + 1, b" ")
    refuses(ValueError, motion_record.restore, oversized, *restore_args)
    refuses(ValueError, motion_record.restore, record, primary, fixture, study, None)

    bare_request = motion.query(primary, fixture, PLACEMENT, study, index, None, "X", OFFSET)
    assert bare_request != request
    refuses(ValueError, motion_record.pack, primary, fixture, PLACEMENT, study, index,
            None, "X", OFFSET, bare_request, data, SELECTED)
    bare_data = measured(bare_request, primary, fixture, None, reader)
    assert set(bare_data["results"]) == {"holder-part", "holder-fixture"}
    bare_record = motion_record.pack(primary, fixture, PLACEMENT, study, index, None,
                                     "X", OFFSET, bare_request, bare_data, SELECTED)
    bare = motion_record.restore(bare_record, primary, fixture, study, None)
    assert bare.spindle is None and bare.request == bare_request and bare.selected == SELECTED

    with TemporaryDirectory(prefix="qcam-motion-record-") as temp:
        path = Path(temp) / "drawer.qmotion"
        motion_files.write(path, record)
        refuses((OSError, ValueError), motion_files.write, path, bare_record)
        assert motion_files.read(path) == record
        report = subprocess.check_output(
            [sys.executable, "-IB", str(Path(__file__).resolve()),
             str(drawer.parent), str(library.parent), str(spindle), "--reopen", str(path)],
            cwd=temp, timeout=120,
        )
        assert json.loads(report) == dict(request=request.hex(), selected=SELECTED, pose=.5)

        changed_path = Path(temp) / jaw.name
        changed_path.write_bytes(jaw.read_bytes())
        original_jaw = setup_project.import_step(changed_path, reader, Event())
        assert original_jaw.key == fixture.key
        motion_record.restore(motion_files.read(path), primary, original_jaw, study, source)
        changed_path.write_bytes(drawer.read_bytes())
        changed = setup_project.import_step(changed_path, reader, Event())
        assert changed.key == primary.key and changed.key != original_jaw.key
        refuses(ValueError, motion_record.restore, motion_files.read(path),
                primary, changed, study, source)
        assert motion_files.read(path) == record
        if archive is not None:
            archive_check(archive, temp, primary, fixture, study, index, reader)
    print("PASS public motion record, exact cold request and 50% witness, stale and invalid inputs")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixtures", type=Path)
    parser.add_argument("libraries", type=Path)
    parser.add_argument("spindle", type=Path)
    parser.add_argument("--reopen", type=Path)
    parser.add_argument("--archive", type=Path)
    args = parser.parse_args()
    drawer = pinned(args.fixtures / "Voltavox.step", PART)
    jaw = pinned(args.fixtures / "straight-jaw.step", JAW)
    library = pinned(args.libraries / "Langmuir.json", LIBRARY)
    spindle = pinned(args.spindle, motion.HTNC)
    reader = Path(os.environ["QCAM_READER_PYTHON"]).absolute()
    if args.reopen is not None:
        reopen(args.reopen, drawer, jaw, library, spindle, reader)
    else:
        archive = pinned(args.archive, ARCHIVE) if args.archive else None
        exercise(drawer, jaw, library, spindle, reader, archive)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run the motion record check without Python optimization.")
    main()

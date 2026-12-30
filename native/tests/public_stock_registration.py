"""Save and remeasure a stock registration using the original goBILDA STEP pair."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import FrozenInstanceError, replace
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Barrier, Event
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from qcam_core import part, setup_project, solid_difference, stock_comparison, stock_registration
from tests.public_stock import PLATES
from tests.public_stock_comparison import (
    GEOMETRIES, PARTIAL_VOLUMES, REVERSE, SEPARATE, SHIFT, ZERO, analytical_volume,
    compare_components, near, oracle, verify_plates,
)

IDENTITIES = tuple(
    {"step_sha256": plate[0].removeprefix("step:"), "geometry_sha256": geometry}
    for plate, geometry in zip(PLATES, GEOMETRIES, strict=True)
)
LOCAL_FAILURE = (ValueError, OSError)


def reject(errors, operation, *args, **kwargs):
    try:
        operation(*args, **kwargs)
    except errors as error:
        if not isinstance(error, OSError):
            assert str(error) and not any(
                item in str(error) for item in ("/private/", "1123-", "PRIVATE_SENTINEL")
            ), str(error)
        return error
    raise AssertionError(f"{operation.__name__} accepted an invalid stock registration operation")


def encoded(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")


def envelope(payload):
    return encoded({"payload": payload, "sha256": sha256(encoded(payload)).hexdigest()}) + b"\n"


def canonical(part_index, stock_index, axes):
    return envelope({
        "schema": "qcam.stock-registration/1",
        "frame": "part-model/exported-stock-translation",
        "units": "mm",
        "part": IDENTITIES[part_index],
        "stock": IDENTITIES[stock_index],
        "offset": list(axes),
    })


def check_record(raw, part_index, stock_index, offset, axes):
    assert stock_registration.MAX_BYTES == 1024
    assert stock_registration.EXTENSION == ".qstock"
    assert 0 < len(raw) <= 1024 and raw == canonical(part_index, stock_index, axes)
    record = stock_registration.parse(raw)
    assert type(record) is stock_registration.Registration
    assert type(record.offset_mm) is tuple and record.offset_mm == offset
    assert all(type(axis) is float for axis in record.offset_mm)
    for saved, index in ((record.part, part_index), (record.stock, stock_index)):
        assert type(saved) is stock_registration.Identity
        assert (saved.step_sha256, saved.geometry_sha256) == (
            IDENTITIES[index]["step_sha256"], IDENTITIES[index]["geometry_sha256"])
    reject(FrozenInstanceError, setattr, record, "offset_mm", (999., 0., 0.))
    reject(FrozenInstanceError, setattr, record.part, "step_sha256", record.stock.step_sha256)
    return record


def check_axis_text():
    for value, expected in (
        (0., "0"), (-0., "0"), (3, "3"), (1.2345678901, "1.2345678901"),
        (-0.0000000001, "-0.0000000001"), (-100000., "-100000"), (100000., "100000"),
    ):
        text = stock_registration.axis_text(value)
        assert text == expected and setup_project.from_field(text, "mm") == value
    for value in (False, "1", 1j, math.nan, math.inf, -math.inf, 0.00000000001,
                  math.nextafter(1., 2.), -100000.0001, 100000.0001):
        reject(ValueError, stock_registration.axis_text, value)


def check_parse_failures(raw):
    document = json.loads(raw)
    payload = document["payload"]
    part_id = payload["part"]
    document_without_digest = encoded({"payload": payload}) + b"\n"
    wrong_order = json.dumps({"sha256": document["sha256"], "payload": payload},
                             separators=(",", ":")).encode("ascii") + b"\n"
    invalid = [
        b"", raw[:-1], raw + b"\n", raw[:-1] + b"\r\n", b" " + raw, raw + b"\xff",
        b"\xef\xbb\xbf" + raw, raw[:len(raw) // 2], raw.ljust(1025, b" "),
        raw.replace(b'"mm"', b'"\\u006dm"'),
        raw.replace(b'"units":"mm"', b'"units":"mm","units":"mm"'),
        raw.replace(b'{"payload":', b'{"payload":null,"payload":', 1),
        document_without_digest, wrong_order, b"[" * 500 + b"0" + b"]" * 500 + b"\n",
        encoded({**document, "sha256": "0" * 64}) + b"\n",
        encoded({**document, "sha256": None}) + b"\n",
        encoded({**document, "extra": "PRIVATE_SENTINEL"}) + b"\n",
        envelope({**payload, "extra": "PRIVATE_SENTINEL"}),
        envelope({key: value for key, value in payload.items() if key != "offset"}),
        envelope([payload]), envelope(None),
        envelope({**payload, "schema": "qcam.stock-registration/2"}),
        envelope({**payload, "frame": "bounds-center"}),
        envelope({**payload, "units": "inch"}),
        envelope({**payload, "stock": part_id}),
        envelope({**payload, "part": [part_id]}),
        envelope({**payload, "part": {"step_sha256": part_id["step_sha256"]}}),
        envelope({**payload, "part": {**part_id, "path": "PRIVATE_SENTINEL"}}),
        envelope({**payload, "part": {**part_id, "step_sha256": 1}}),
        envelope({**payload, "part": {**part_id, "step_sha256": part_id["step_sha256"].upper()}}),
        envelope({**payload, "part": {**part_id, "geometry_sha256": "0" * 63}}),
        envelope({**payload, "offset": {"x": "1", "y": "50", "z": "3"}}),
        envelope({**payload, "offset": ["1", "50", "3", "0"]}),
        envelope({**payload, "offset": ["1", "50"]}),
    ]
    invalid.extend(envelope({**payload, "offset": [value, "50", "3"]}) for value in (
        1, True, None, ["1"], "1e0", "+1", "01", "1.0", ".1", "1.", "-0", " 1", "1,5",
        "1.00000000001", "100000.00000000001", "100001", "-100001", "NaN", "Infinity",
    ))
    for index, variant in enumerate(invalid):
        try:
            reject(ValueError, stock_registration.parse, variant)
        except AssertionError as error:
            raise AssertionError(f"Incorrect refusal for malformed record case {index}") from error
    for wrong_type in (bytearray(raw), memoryview(raw), raw.decode("ascii")):
        reject(ValueError, stock_registration.parse, wrong_type)


def check_measurement(part_body, stock_body, comparison, pose, evidence):
    part_index, stock_index, offset = pose
    shared, excess, shortfall = evidence
    assert solid_difference.matches(part_body, stock_body, comparison.difference, offset=offset)
    assert comparison.offset == offset
    near(comparison.shared_mm3, shared)
    near(comparison.excess_mm3, sum(volume for volume, _ in excess))
    near(comparison.shortfall_mm3, sum(volume for volume, _ in shortfall))
    near(comparison.part_mm3, analytical_volume(PLATES[part_index]))
    near(comparison.stock_mm3, analytical_volume(PLATES[stock_index]))
    near(comparison.part_mm3, comparison.shared_mm3 + comparison.shortfall_mm3)
    near(comparison.stock_mm3, comparison.shared_mm3 + comparison.excess_mm3)
    compare_components(comparison.difference.added, excess, part_body, stock_body,
                       comparison.excess_mm3)
    compare_components(comparison.difference.removed, shortfall, part_body, stock_body,
                       comparison.shortfall_mm3)


def check_files(directory, raw, reverse):
    destination = directory / "Registration.QSTOCK"
    stock_registration.write(destination, raw)
    assert destination.read_bytes() == stock_registration.read(destination) == raw
    reject(LOCAL_FAILURE, stock_registration.write, destination, reverse)
    assert destination.read_bytes() == raw

    reversed_path = directory / "Reversed.qstock"
    stock_registration.write(reversed_path, reverse)
    assert stock_registration.read(reversed_path) == reverse != raw

    link = directory / "Linked.qstock"
    link.symlink_to(destination)
    reject(LOCAL_FAILURE, stock_registration.read, link)
    reject(LOCAL_FAILURE, stock_registration.write, link, reverse)
    assert link.is_symlink() and destination.read_bytes() == raw

    nonregular = directory / "Folder.qstock"
    nonregular.mkdir()
    missing = directory / "Missing.qstock"
    wrong_suffix = directory / "Registration.json"
    wrong_suffix.write_bytes(raw)
    oversized = directory / "Oversized.qstock"
    oversized.write_bytes(raw.ljust(1025, b" "))
    empty = directory / "Empty.qstock"
    empty.touch()
    relative_input = Path(os.path.relpath(destination))
    for path in (nonregular, missing, wrong_suffix, oversized, empty, relative_input):
        reject(LOCAL_FAILURE, stock_registration.read, path)
    relative_output = Path(os.path.relpath(directory / "Relative.qstock"))
    for path in (nonregular, directory / "absent" / "Output.qstock", relative_output):
        reject(LOCAL_FAILURE, stock_registration.write, path, raw)
    assert not relative_output.exists()
    invalid_output = directory / "Invalid.qstock"
    reject(ValueError, stock_registration.write, invalid_output, raw[:-1])
    assert not invalid_output.exists()

    race = directory / "Contested.qstock"
    barrier = Barrier(2, timeout=10)

    def compete(record):
        barrier.wait()
        try:
            stock_registration.write(race, record)
        except LOCAL_FAILURE:
            return None
        return record

    with ThreadPoolExecutor(max_workers=2) as workers:
        candidates = list(workers.map(compete, (raw, reverse)))
    winners = [candidate for candidate in candidates if candidate is not None]
    assert len(winners) == 1 and stock_registration.read(race) == winners[0]

    uncertain = directory / "Unconfirmed.qstock"
    real_open = os.open

    def unavailable(path, *args, **kwargs):
        if path == uncertain:
            raise PermissionError("Registration readback unavailable")
        return real_open(path, *args, **kwargs)

    with patch.object(setup_project.os, "open", side_effect=unavailable):
        reject(LOCAL_FAILURE, stock_registration.write, uncertain, raw)
    assert stock_registration.read(uncertain) == raw
    reject(LOCAL_FAILURE, stock_registration.write, uncertain, reverse)
    assert uncertain.read_bytes() == raw and destination.read_bytes() == raw

    swapped = directory / "Synced.qstock"
    twin = directory / "Same bytes.qstock"
    twin.write_bytes(raw)
    original_link = os.link
    published = []

    def exchange(source, target):
        original_link(source, target)
        if target == swapped:
            published.append(target.stat())
            twin.replace(target)

    with patch.object(setup_project.os, "link", side_effect=exchange):
        reject(stock_registration.SaveUnconfirmedError, stock_registration.write, swapped, raw)
    assert len(published) == 1 and not os.path.samestat(published[0], swapped.stat())
    assert swapped.read_bytes() == raw and not twin.exists()

    changed = directory / "Changing.qstock"
    replacement = directory / "Replacement.qstock"
    changed.write_bytes(raw)
    replacement.write_bytes(raw)

    def replace_during_read(path, *args, **kwargs):
        descriptor = real_open(path, *args, **kwargs)
        if path == changed:
            replacement.replace(changed)
        return descriptor

    with patch.object(setup_project.os, "open", side_effect=replace_during_read):
        reject(LOCAL_FAILURE, stock_registration.read, changed)
    assert stock_registration.read(changed) == raw
    return destination


def check_reopen(paths, reader, registration_path, picked_part, picked_stock):
    active = setup_project.import_step(picked_part, reader, Event())
    picked_part.rename(picked_part.with_name("Moved after import.STEP"))
    raw = stock_registration.read(registration_path)
    record = check_record(raw, 0, 1, SHIFT, ("1", "50", "3"))
    snapshots = []
    real_read = part.read_part

    def read_snapshot(path, *args, **kwargs):
        snapshots.append(sha256(path.read_bytes()).hexdigest())
        return real_read(path, *args, **kwargs)

    with patch.object(part, "read_part", side_effect=read_snapshot), \
            patch.object(solid_difference, "compare", wraps=solid_difference.compare) as measure:
        stock_registration.require_part(record, active)
        assert snapshots == []
        cancel = Event()
        restored = stock_registration.remeasure(record, active, picked_stock, reader, cancel)
        assert type(restored) is stock_registration.Restored
        measure.assert_called_once_with(restored.part, restored.stock, reader, cancel, offset=SHIFT)
    assert snapshots == [identity["step_sha256"] for identity in IDENTITIES]
    assert restored.part is not active and restored.part.index is not active.index
    assert restored.part.mesh is not active.mesh and restored.part.raw == active.raw
    assert restored.stock.raw == paths[1].read_bytes()
    assert solid_difference.matches(active, restored.stock, restored.comparison.difference,
                                    offset=SHIFT)
    for value, expected in zip(
        (restored.comparison.shared_mm3, restored.comparison.excess_mm3,
         restored.comparison.shortfall_mm3), PARTIAL_VOLUMES, strict=True,
    ):
        near(value, expected)
    assert stock_registration.pack(active, restored.stock, restored.comparison,
                                   offset_mm=SHIFT) == raw


def check_refusals(directory, paths, bodies, reader, raw, record, result):
    active, stock = bodies
    pack = stock_registration.pack
    require_part = stock_registration.require_part
    remeasure = stock_registration.remeasure
    for operation, role in (("_body", "Active Part"), ("import_step", "Stock")):
        with patch.object(setup_project, operation, side_effect=part.PartError("timeout")):
            error = reject(ValueError, remeasure, record, active, paths[1], reader, Event())
            assert str(error).startswith(role + " STEP import failed.") and "timed out" in str(error)
    for wrong_part in (stock, replace(active, raw=stock.raw), replace(active, assembly_v2=True),
                       replace(active, index=replace(active.index, geometry_digest=GEOMETRIES[1]))):
        reject(ValueError, require_part, record, wrong_part)
        reject(ValueError, pack, wrong_part, stock, result, offset_mm=SHIFT)
    reject(ValueError, pack, active, replace(stock, assembly_v2=True), result, offset_mm=SHIFT)
    reject(ValueError, pack, stock, active, result, offset_mm=SHIFT)
    reject(ValueError, pack, active, stock, None, offset_mm=SHIFT)
    reject(ValueError, pack, active, stock, result.difference, offset_mm=SHIFT)
    reject(ValueError, pack, active, stock, result, offset_mm=ZERO)
    reject(ValueError, pack, active, stock, result, offset_mm=(True, 50, 3))
    reject(ValueError, pack, active, stock,
           replace(result, difference=replace(result.difference, shared_mm3=result.shared_mm3 + 1)),
           offset_mm=SHIFT)

    payload = json.loads(raw)["payload"]
    for role in ("part", "stock"):
        identity = {**payload[role], "geometry_sha256": payload[
            "stock" if role == "part" else "part"]["geometry_sha256"]}
        mismatch = stock_registration.parse(envelope({**payload, role: identity}))
        if role == "part":
            reject(ValueError, require_part, mismatch, active)
        else:
            reject(ValueError, remeasure, mismatch, active, paths[1], reader, Event())

    wrong_stock = directory / paths[1].name
    wrong_stock.write_bytes(active.raw)
    relative_stock = Path(os.path.relpath(paths[1]))
    for bad_path in (wrong_stock, directory / "Missing.STEP", directory, relative_stock):
        reject(LOCAL_FAILURE, remeasure, record, active, bad_path, reader, Event())
    blocked = directory / "Unavailable.STEP"
    blocked.write_bytes(stock.raw)
    real_open = os.open

    def unreadable(path, *args, **kwargs):
        if path == blocked:
            raise PermissionError("Stock unavailable")
        return real_open(path, *args, **kwargs)

    with patch.object(setup_project.os, "open", side_effect=unreadable):
        reject(LOCAL_FAILURE, remeasure, record, active, blocked, reader, Event())

    contact = stock_registration.parse(canonical(0, 1, ("2.5", "0", "0")))
    error = reject(solid_difference.DifferenceError, remeasure,
                   contact, active, paths[1], reader, Event())
    assert error.code == "unresolved"

    changing = directory / "Changing.STEP"
    changing.write_bytes(stock.raw)
    real_assess = stock_comparison.assess

    def change_stock(*args, **kwargs):
        comparison = real_assess(*args, **kwargs)
        changing.write_bytes(active.raw)
        return comparison

    with patch.object(stock_comparison, "assess", side_effect=change_stock) as assess:
        reject(LOCAL_FAILURE, remeasure, record, active, changing, reader, Event())
        assess.assert_called_once()
    assert changing.read_bytes() == active.raw


def check_cancellation(record, active, stock_path, reader):
    remeasure = stock_registration.remeasure
    stopped = (ValueError, part.PartError)
    cancel = Event()
    cancel.set()
    with patch.object(part, "read_part", wraps=part.read_part) as read:
        reject(stopped, remeasure, record, active, stock_path, reader, cancel)
        read.assert_not_called()

    real_read = part.read_part

    def cancel_after_part(*args, **kwargs):
        mesh = real_read(*args, **kwargs)
        cancel.set()
        return mesh

    cancel = Event()
    with patch.object(part, "read_part", side_effect=cancel_after_part) as read, \
            patch.object(stock_comparison, "assess", wraps=stock_comparison.assess) as assess:
        reject(stopped, remeasure, record, active, stock_path, reader, cancel)
        read.assert_called_once()
        assess.assert_not_called()

    real_compare = solid_difference.compare

    def cancel_after_measurement(*args, **kwargs):
        result = real_compare(*args, **kwargs)
        cancel.set()
        return result

    cancel = Event()
    with patch.object(solid_difference, "compare", side_effect=cancel_after_measurement) as measure:
        error = reject(stopped, remeasure, record, active, stock_path, reader, cancel)
        assert "cancel" in str(error).lower()
        measure.assert_called_once()


def exercise(paths, reader):
    evidence = oracle(reader, paths)
    bodies = tuple(setup_project.import_step(path, reader, Event()) for path in paths)
    original = tuple((body.raw, body.index, deepcopy(body.mesh)) for body in bodies)
    check_axis_text()

    cases = ((0, 1, ZERO, ("0", "0", "0")), (0, 1, SHIFT, ("1", "50", "3")),
             (1, 0, REVERSE, ("-1", "-50", "-3")), (0, 1, SEPARATE, ("5", "0", "0")))
    with TemporaryDirectory(prefix="qcam-stock-registration-") as temp:
        directory = Path(temp)
        records = []
        for (first, second, offset, axes), expected in zip(cases, evidence, strict=True):
            active, stock = bodies[first], bodies[second]
            result = stock_comparison.assess(active, stock, reader, Event(), offset=offset)
            check_measurement(active, stock, result, (first, second, offset), expected)
            editor_offset = (-0., 0., -0.) if offset == ZERO else offset
            raw = stock_registration.pack(active, stock, result, offset_mm=editor_offset)
            record = check_record(raw, first, second, offset, axes)
            assert stock_registration.pack(active, stock, result, offset_mm=offset) == raw
            supported = stock_registration.remeasure(record, active, paths[second], reader, Event())
            check_measurement(supported.part, supported.stock, supported.comparison,
                              (first, second, offset), expected)
            assert supported.part is not active and supported.stock is not stock
            records.append((raw, record, result))
        zero, shifted, reversed_order, separated = records
        assert zero[2].shared_mm3 > 0 and zero[2].shared_mm3 != shifted[2].shared_mm3
        assert separated[2].shared_mm3 == 0 and separated[2].shortfall_mm3 > 0
        near(shifted[2].excess_mm3, reversed_order[2].shortfall_mm3)
        near(shifted[2].shortfall_mm3, reversed_order[2].excess_mm3)
        reject(ValueError, stock_registration.require_part, reversed_order[1], bodies[0])

        raw, record, result = shifted
        check_parse_failures(raw)
        path = check_files(directory, raw, reversed_order[0])
        other = directory / "Moved"
        other.mkdir()
        moved_file = path.rename(other / "Reopen.qstock")
        picked = (other / "Part relocated.STEP", other / "Stock relocated.STEP")
        for alias, body in zip(picked, bodies, strict=True):
            alias.write_bytes(body.raw)
        subprocess.run(
            [sys.executable, "-IB", str(Path(__file__).resolve()), *(str(path) for path in paths),
             "--reopen", str(moved_file), *(str(path) for path in picked)],
            cwd=other, check=True, timeout=90,
        )
        assert moved_file.read_bytes() == raw and picked[1].read_bytes() == bodies[1].raw
        check_refusals(directory, paths, bodies, reader, raw, record, result)
        check_cancellation(record, bodies[0], paths[1], reader)
        assert moved_file.read_bytes() == raw

    for body, (raw, index, mesh) in zip(bodies, original, strict=True):
        assert body.raw == raw and body.index is index and body.mesh == mesh


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("long", type=Path)
    parser.add_argument("short", type=Path)
    parser.add_argument("--reopen", type=Path, nargs=3, help=argparse.SUPPRESS)
    args = parser.parse_args()
    paths = (args.long.absolute(), args.short.absolute())
    reader = Path(os.environ["QCAM_READER_PYTHON"])
    assert reader.is_absolute()
    verify_plates(paths)
    try:
        if args.reopen:
            check_reopen(paths, reader, *args.reopen)
        else:
            exercise(paths, reader)
    finally:
        verify_plates(paths)
    assert not any(name.partition(".")[0] in {"OCP", "PySide6"} for name in sys.modules)
    if not args.reopen:
        print("PASS public stock registration")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run the stock registration check without Python optimization.")
    main()

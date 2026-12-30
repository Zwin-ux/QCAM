"""Measure direct stock differences on the two pinned original goBILDA plates."""
import argparse
from copy import deepcopy
from dataclasses import FrozenInstanceError, replace
from hashlib import sha256
from importlib.metadata import version
import json
import math
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

NAMES = ("1123-0048-0144.STEP", "1123-0048-0048.STEP")
GEOMETRIES = (
    "6d624dba6594a7518d945d43a70c60eb411cf3df59ee5a7b225d968a6fc6fa2d",
    "6e7f82a41a8200636c1edaa55bc10d85575bb530b29ce407ce7d9e09fdd9f16f",
)
ZERO = (0, 0, 0)
SHIFT = (1, 50, 3)
REVERSE = tuple(-coordinate for coordinate in SHIFT)
SEPARATE = (5, 0, 0)
CONTACT = ((2.5, 0, 0), (2.50005, 0, 0))
TOLERANCE = 1e-5

# Published history is an additional check on the independent kernel run.
PARTIAL_VOLUMES = (1715.634836, 2855.120723, 10913.826275)
REVERSE_VOLUMES = (1715.634836, 10913.826275, 2855.120723)
POSES = ((0, 1, ZERO), (0, 1, SHIFT), (1, 0, REVERSE), (0, 1, SEPARATE))


def verify_plates(paths, keys=None):
    if keys is None:
        from tests.public_stock import PLATES

        keys = tuple(plate[0] for plate in PLATES)
    for path, key, name in zip(paths, keys, NAMES):
        assert path.name == name and "step:" + sha256(path.read_bytes()).hexdigest() == key, name


def near(actual, expected):
    assert math.isclose(actual, expected, rel_tol=0, abs_tol=TOLERANCE), (actual, expected)


def analytical_volume(plate):
    from tests.public_stock import SPANS

    _, length, small, large, slots = plate
    circles = math.pi * (small * 2**2 + large * 7**2)
    obrounds = sum(n * (4 * math.pi + 4 * span) for n, span in zip(slots, SPANS))
    return 2.5 * (48 * length - circles - obrounds)


def direct_oracle(paths, output, expected):
    """Standalone OCP process. The tested worker and adapters are never imported."""
    assert sys.version_info[:3] == (3, 9, 6) and version("cadquery-ocp") == "7.7.2"
    keys, masses = zip(*expected)
    verify_plates(paths, keys)
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Cut
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    from OCP.TopAbs import TopAbs_SOLID
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopLoc import TopLoc_Location
    from OCP.gp import gp_Trsf, gp_Vec
    from qcam_geometry.step_engine import box, read_solid

    def mass(shape):
        properties = GProp_GProps()
        BRepGProp.VolumeProperties_s(shape, properties)
        return properties.Mass()

    def solids(operation):
        assert operation.IsDone()
        shape = operation.Shape()
        assert not shape.IsNull() and BRepCheck_Analyzer(shape).IsValid()
        explorer = TopExp_Explorer(shape, TopAbs_SOLID)
        parts = []
        while explorer.More():
            solid = explorer.Current()
            volume = mass(solid)
            assert volume > 0
            parts.append((volume, box(solid)))
            explorer.Next()
        return parts

    shapes = [read_solid(path.read_bytes())[0] for path in paths]
    for shape, volume in zip(shapes, masses):
        near(mass(shape), volume)
    replies = []
    for part_index, stock_index, offset in POSES:
        part, stock = shapes[part_index], shapes[stock_index]
        transform = gp_Trsf()
        transform.SetTranslation(gp_Vec(*offset))
        moved = stock.Moved(TopLoc_Location(transform))
        shared = sum(volume for volume, _ in solids(BRepAlgoAPI_Common(part, moved)))
        excess = solids(BRepAlgoAPI_Cut(moved, part))
        shortfall = solids(BRepAlgoAPI_Cut(part, moved))
        replies.append((shared, excess, shortfall))
    verify_plates(paths, keys)
    with output.open("x", encoding="utf-8") as file:
        json.dump(replies, file, allow_nan=False)


def oracle(reader, paths):
    from tests.public_stock import PLATES

    expected = [(plate[0], analytical_volume(plate)) for plate in PLATES]
    with TemporaryDirectory(prefix="qcam-stock-oracle-") as directory:
        output = Path(directory) / "measures.json"
        subprocess.run(
            [str(reader), "-IB", str(Path(__file__).resolve()), "--direct-oracle",
             *(str(path) for path in paths), str(output), json.dumps(expected)],
            check=True, timeout=45, stdout=subprocess.DEVNULL,
        )
        return json.loads(output.read_bytes())


def compare_components(components, measured, before, after, total):
    assert type(components) is tuple and len(components) == len(measured)
    near(sum(component.volume_mm3 for component in components), total)
    remaining = list(measured)
    for component in components:
        # Associate disconnected solids by both volume and bounds. Similar
        # volumes alone cannot distinguish regions on opposite sides.
        candidates = [
            record for record in remaining
            if abs(record[0] - component.volume_mm3) <= TOLERANCE
            and all(abs(a - b) <= TOLERANCE
                    for a, b in zip(record[1], component.bounds_mm, strict=True))
        ]
        assert len(candidates) == 1, (component.bounds_mm, candidates)
        remaining.remove(candidates[0])
        for body, faces in ((before, component.before_faces), (after, component.after_faces)):
            assert faces == tuple(sorted(set(faces)))
            assert all(type(face) is int and 0 <= face < len(body.mesh["faces"]) for face in faces)
        assert component.before_faces or component.after_faces, component.bounds_mm


def reject(code, action, *args, **kwargs):
    from qcam_core.solid_difference import DifferenceError

    try:
        action(*args, **kwargs)
    except DifferenceError as error:
        assert error.code in ((code,) if isinstance(code, str) else code), (code, error.code, error)
        assert str(error) and all(marker not in str(error) for marker in ("/", "\\", "1123-"))
    else:
        raise AssertionError(f"Expected stock comparison rejection: {code}")


def check_rejections(bodies, paths, reader, answers):
    from qcam_core import solid_difference, stock_comparison
    from qcam_core.setup_project import import_step

    assess = stock_comparison.assess
    long, short = bodies
    zero, partial, reverse, separated = answers
    args = (long, short, reader)
    try:
        assess(*args, Event())
    except TypeError:
        pass
    else:
        raise AssertionError("Accepted a comparison without an explicit offset")

    alias = replace(import_step(paths[0], reader, Event()), name="Same content.STEP")
    assert alias is not long and alias.name != long.name and alias.key == long.key
    for before, after in ((None, short), (long, None), (long, alias), (long, long)):
        reject("input", assess, before, after, reader, Event(), offset=ZERO)
    for offset in (
        None, [0, 0, 0], (), (0, 0), (0, 0, 0, 0), (False, 0, 0),
        (0, "0", 0), (0j, 0, 0), (math.nan, 0, 0), (0, math.inf, 0),
        (0, 0, -math.inf), (0, 0, 100000.0001), (-100001, 0, 0),
    ):
        reject("input", assess, *args, Event(), offset=offset)
    # The exact inclusive boundary is valid and decisively separated.
    boundary = (100000, -100000, 100000)
    distant = assess(*args, Event(), offset=boundary)
    assert distant.offset == boundary and distant.shared_mm3 == 0
    near(distant.excess_mm3, separated.excess_mm3)
    near(distant.shortfall_mm3, separated.shortfall_mm3)

    bad_bodies = (
        replace(long, raw=short.raw),
        replace(long, index=replace(long.index, source_key=short.key)),
        replace(long, index=replace(long.index, geometry_digest=short.index.geometry_digest)),
        replace(long, mesh=dict(long.mesh, units="inch")),
        replace(long, mesh=dict(long.mesh, volume=long.mesh["volume"] + 1)),
        replace(long, mesh=dict(long.mesh, bounds=(long.mesh["bounds"][0] - 1,
                                                  *long.mesh["bounds"][1:]))),
    )
    for forged in bad_bodies:
        assert not solid_difference.matches(forged, short, partial.difference, offset=SHIFT)
        reject(("input", "invalid_result", "unresolved"), assess,
               forged, short, reader, Event(), offset=SHIFT)

    with TemporaryDirectory(prefix="qcam-stock-reader-") as directory:
        reject("reader", assess, long, short, Path(directory) / "missing", Event(), offset=SHIFT)
    for offset in CONTACT:
        reject("unresolved", assess, *args, Event(), offset=offset)

    bad_replies = (
        zero.difference,
        reverse.difference,
        separated.difference,
        replace(partial.difference, before_geometry=short.index.geometry_digest),
        replace(partial.difference, shared_mm3=partial.shared_mm3 + 1),
    )
    for reply in bad_replies:
        assert not solid_difference.matches(long, short, reply, offset=SHIFT)
        with patch.object(solid_difference, "compare", return_value=reply) as compare:
            cancel = Event()
            reject("invalid_result", assess, *args, cancel, offset=SHIFT)
            compare.assert_called_once_with(long, short, reader, cancel, offset=SHIFT)

    cancelled = Event()
    cancelled.set()
    with patch.object(solid_difference, "compare", return_value=partial.difference) as compare:
        reject("cancelled", assess, *args, cancelled, offset=SHIFT)
        compare.assert_not_called()

    def cancel_after_reply(before, after, python, cancel, *, offset):
        cancel.set()
        return partial.difference

    with patch.object(solid_difference, "compare", side_effect=cancel_after_reply) as compare:
        cancelled = Event()
        reject("cancelled", assess, *args, cancelled, offset=SHIFT)
        compare.assert_called_once_with(long, short, reader, cancelled, offset=SHIFT)

    cancelled = Event()
    actual_matches = solid_difference.matches

    def cancel_after_validation(*operands, **options):
        valid = actual_matches(*operands, **options)
        assert valid
        cancelled.set()
        return valid

    with patch.object(solid_difference, "compare", return_value=partial.difference) as compare, \
            patch.object(solid_difference, "matches", side_effect=cancel_after_validation) as matches:
        reject("cancelled", assess, *args, cancelled, offset=SHIFT)
        compare.assert_called_once_with(long, short, reader, cancelled, offset=SHIFT)
        matches.assert_called_once()
    with patch.object(solid_difference, "compare", return_value=partial.difference) as compare:
        cancel = Event()
        retained = assess(*args, cancel, offset=SHIFT)
        compare.assert_called_once_with(long, short, reader, cancel, offset=SHIFT)
        assert retained.difference is partial.difference
    for code in ("reader", "timeout", "budget", "unresolved"):
        with patch.object(solid_difference, "compare",
                          side_effect=solid_difference.DifferenceError(code)) as compare:
            reject(code, assess, *args, Event(), offset=SHIFT)
            compare.assert_called_once()


def check_thickness_band(bodies, reader, zero_shared):
    from qcam_core.stock_comparison import assess

    long, short = bodies
    # Coincident skins translate through the same 2.5 mm extrusion
    # thickness. A resolved X displacement preserves the common footprint.
    thickness, dx = 2.5, .001
    expected = zero_shared * (1 - dx / thickness)
    forward = assess(long, short, reader, Event(), offset=(dx, 0, 0))
    reverse = assess(short, long, reader, Event(), offset=(-dx, 0, 0))
    for comparison in (forward, reverse):
        assert 0 < comparison.shared_mm3 < zero_shared and comparison.short
        near(comparison.shared_mm3, expected)
    near(forward.excess_mm3, reverse.shortfall_mm3)
    near(forward.shortfall_mm3, reverse.excess_mm3)

    # The thin cap still exists when the footprints also shift along Y.
    # Do not accept coincident-looking output that loses this component.
    tiny = .0000001
    for before, after, y in ((long, short, 50), (short, long, -50)):
        for x, import_y in ((tiny, 0), (-tiny, 0), (math.copysign(tiny, y), y)):
            reject("unresolved", assess, before, after, reader, Event(),
                   offset=(x, import_y, 0))

    # At Y = 48 the matching internal apertures coincide. Both outside
    # differences are already positive, so zero-only checks miss a lost rim.
    exact = assess(long, short, reader, Event(), offset=(0, 48, 0))
    near(exact.shared_mm3, 4029.3527759183)
    for x, y in ((0, 48 + tiny), (0, 48 - tiny), (1, 48 + tiny)):
        reject("unresolved", assess, long, short, reader, Event(), offset=(x, y, 0))
    resolved = assess(long, short, reader, Event(), offset=(0, 48 + dx, 0))
    # Projected common aperture area decreases by at least the combined
    # central chord strips of the 21 matched openings times the displacement.
    assert exact.shared_mm3 - resolved.shared_mm3 >= (13.9 + 20 * 3.9) * thickness * dx
    print("PASS direct and internal near-coincident STEP offsets", flush=True)


def exercise(paths, reader, evidence):
    from qcam_core import solid_difference, stock_comparison
    from qcam_core.setup_project import import_step
    from qcam_core.simulation import scan_openings, scan_slots
    from tests.public_stock import PLATES

    bodies = tuple(import_step(path, reader, Event()) for path in paths)
    original = tuple((body.raw, body.index, deepcopy(body.mesh)) for body in bodies)
    for body, (key, *_), digest, count in zip(bodies, PLATES, GEOMETRIES, (69, 21), strict=True):
        assert body.key == key and body.index.geometry_digest == digest
        assert len(scan_openings(body)) + len(scan_slots(body)) == count

    answers = []
    for (part_index, stock_index, offset), (shared, added, removed) in zip(POSES, evidence):
        before, after = bodies[part_index], bodies[stock_index]
        comparison = stock_comparison.assess(before, after, reader, Event(), offset=offset)
        difference = comparison.difference
        assert isinstance(comparison, stock_comparison.Comparison)
        assert solid_difference.matches(before, after, difference, offset=offset)
        assert (difference.before_key, difference.after_key) == (before.key, after.key)
        assert (difference.before_geometry, difference.after_geometry) == (
            before.index.geometry_digest, after.index.geometry_digest)
        assert comparison.offset == offset == difference.offset
        assert all(type(coordinate) is float for coordinate in difference.offset)
        assert comparison.band_mm == difference.band_mm >= .0001
        assert (comparison.part_mm3, comparison.stock_mm3, comparison.excess_mm3,
                comparison.shortfall_mm3, comparison.shared_mm3) == (
            difference.before_mm3, difference.after_mm3, difference.added_mm3,
            difference.removed_mm3, difference.shared_mm3)
        near(comparison.part_mm3, analytical_volume(PLATES[part_index]))
        near(comparison.stock_mm3, analytical_volume(PLATES[stock_index]))
        near(comparison.shared_mm3, shared)
        near(comparison.excess_mm3, sum(volume for volume, _ in added))
        near(comparison.shortfall_mm3, sum(volume for volume, _ in removed))
        near(comparison.stock_mm3, comparison.shared_mm3 + comparison.excess_mm3)
        near(comparison.part_mm3, comparison.shared_mm3 + comparison.shortfall_mm3)
        assert comparison.short is True
        compare_components(difference.added, added, before, after, comparison.excess_mm3)
        compare_components(difference.removed, removed, before, after, comparison.shortfall_mm3)
        answers.append(comparison)

    zero, partial, reverse, separated = answers
    assert zero.shared_mm3 > 0 and zero.shared_mm3 != partial.shared_mm3
    assert separated.shared_mm3 == 0
    for result, reference in ((partial, PARTIAL_VOLUMES), (reverse, REVERSE_VOLUMES)):
        for value, expected in zip((result.shared_mm3, result.excess_mm3, result.shortfall_mm3),
                                   reference):
            near(value, expected)
    assert reverse.stock_mm3 > reverse.part_mm3 and reverse.shortfall_mm3 > 0
    assert stock_comparison.assess(*bodies, reader, Event(), offset=SHIFT) == partial
    try:
        partial.difference = zero.difference
    except FrozenInstanceError:
        pass
    else:
        raise AssertionError("Stock comparison wrapper is mutable")

    check_rejections(bodies, paths, reader, answers)
    check_thickness_band(bodies, reader, evidence[0][0])
    assert all(body.raw == raw and body.index is index and body.mesh == mesh
               for body, (raw, index, mesh) in zip(bodies, original, strict=True))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("long", type=Path)
    parser.add_argument("short", type=Path)
    args = parser.parse_args()
    paths = (args.long.absolute(), args.short.absolute())
    reader = Path(os.environ["QCAM_READER_PYTHON"])
    assert reader.is_absolute()
    verify_plates(paths)
    try:
        exercise(paths, reader, oracle(reader, paths))
    finally:
        verify_plates(paths)
    assert not any(name.partition(".")[0] in {"OCP", "PySide6"} for name in sys.modules)
    print("PASS public stock comparison")


if __name__ == "__main__":
    if len(sys.argv) == 6 and sys.argv[1] == "--direct-oracle":
        direct_oracle(tuple(map(Path, sys.argv[2:4])), Path(sys.argv[4]), json.loads(sys.argv[5]))
    else:
        main()

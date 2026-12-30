"""Cross-check the independent REV Robotics STEP against geometry and library revisions."""
import argparse
from collections import Counter
import math
import os
from pathlib import Path
import sys
from threading import Event

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from qcam_core.cutter_library import load_cutters
from qcam_core.plate_stock import analyze_stock
from qcam_core.setup_project import digest, import_step
from qcam_core.simulation import simulate
from tests.public_cutters import FILES

# Exact bytes served by the manufacturer. Do not substitute a line-normalized copy.
REV = "6cb0558f0fa0e3baa04ea75446422660dce1b5aa831cbd8addccf7b14f2af298"
# Measured end-center separations from the two OCCT sections of the original.
ROTATED = math.hypot(4 * math.sqrt(3) - 5, 1)
SHORT = 15 - 8 * math.sqrt(3)
SLOT_SPANS = (ROTATED,) * 4 + (SHORT, 5., 5., SHORT, 5., 5.)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plate", type=Path)
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    assert digest(args.plate.read_bytes()) == REV
    body = import_step(args.plate, Path(os.environ["QCAM_READER_PYTHON"]), Event())
    assert body.key == "step:" + REV
    assert math.dist(body.mesh["size"], (3., 45., 24.)) < 1e-6
    # Original cylinder fragments must not generate extra openings in the reader.
    assert Counter(f["kind"] for f in body.mesh["faces"]) == {"Cylinder": 23, "Plane": 26}
    prior = None
    for name, (hashcode, _, _) in FILES.items():
        library = load_cutters(args.folder / name)
        assert library.sha256 == hashcode
        study = simulate(body, library)
        holes = [c.hole for c in study.choices if not c.slot]
        slots = [c.hole for c in study.choices if c.slot]
        occurrences = tuple(c.hole for c in study.choices)
        assert len({h.key for h in occurrences}) == len(occurrences) == 13
        assert prior is None or prior == occurrences
        prior = occurrences
        assert Counter(round(h.diameter, 6) for h in holes) == {9: 1, 3.2: 2}
        assert all(abs(h.depth - 3) < 1e-6 and not h.reason for h in occurrences)
        assert {round(h.axis[0]) for h in occurrences} == {-1, 1}
        assert Counter(round(h.span, 5) for h in slots) == {5.: 4, 2.17209: 4, 1.14359: 2}
        assert all(abs(h.diameter-3.2) < 1e-6 for h in slots)
        angles = [math.degrees(math.atan(h.direction[2]/h.direction[1])) for h in slots]
        assert Counter(round(a, 4) for a in angles) == {0: 6, 27.412: 2, -27.412: 2}
        expected = {"feature:0"}
        if name != "Copenhagen.tools":
            expected.update(("feature:1", "feature:2"))
            expected.update(h.key for h in slots)
            assert all(c.slot_offset_mm is not None for c in study.choices if c.slot)
        else:
            assert all(c.slot_offset_mm is None and not c.tool for c in study.choices if c.slot)
        assert {c.hole.key for c in study.choices if c.tool} == expected
        assert all(c.tool or c.reason.strip() for c in study.choices)
        stock = analyze_stock(body, study)
        assert stock.available, stock.reason
        assert stock.axis == 0 and abs(stock.initial - 3240.) < 1e-6
        assert abs(stock.target - 2462.253879652) < 1e-6
        # Only Copenhagen still misses the narrower round holes and every slot.
        by_feature = [3 * math.pi * 4.5**2] + [0.] * 12
        if name != "Copenhagen.tools":
            for slot, span in zip(slots, SLOT_SPANS, strict=True):
                assert math.isclose(slot.span, span, abs_tol=1e-6)
            by_feature[1:3] = [3 * math.pi * 1.6**2] * 2
            by_feature[3:] = [3 * (math.pi * 1.6**2 + 3.2 * span) for span in SLOT_SPANS]
            assert abs(sum(by_feature[3:]) - 538.639503483) < 1e-6
        volume = sum(by_feature)
        assert abs(stock.covered - volume) < 1e-6
        assert abs(stock.unresolved - (3240. - 2462.253879652 - volume)) < 1e-5
        for i in (12, 3, 4, 11, 3):
            assert abs(stock.at(i, 0) - sum(by_feature[:i])) < 1e-6
            assert abs(stock.at(i, 1) - sum(by_feature[:i + 1])) < 1e-6
            if name == "Copenhagen.tools":
                assert stock.at(i, 0) == stock.at(i, 1)
        assert digest((args.folder / name).read_bytes()) == hashcode
        print(f"PASS REV {name} {len(expected)}/13, {stock.unresolved:.4f} mm3 excess")
    assert digest(args.plate.read_bytes()) == REV


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions")
    main()

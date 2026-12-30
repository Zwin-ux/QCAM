"""Published Crazy paths passes. Only the literal baseline is compared in XY."""
import argparse
from collections import Counter
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
import re
import runpy
import sys

ROOT = Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT / "launch.py"))["verify"]()
sys.path.insert(0, str(ROOT))
from qcam_core import mill_passes, mill_study
from qcam_core.setup_project import read_bounded


# LinuxCNC 2.9.10, commit 86cdca76fa2a36274c432caa21952b23c267989a.
SOURCE = "995da5381bcffdae4b18597a2c0dcd53ca6e8e1187e2f9533b9b5732248f5d6d"
RECORD = "176aebeb615403910a17390b7db13ae0325c256881899402cbcc3d295c31207d"
ROLES = ("baseline", "right", "left")
BASE_ROWS = (3, 7, 8, 9, 10, 11, 13)  # one-based within each 19-line source group


def rejected(fn, *args):
    try:
        fn(*args)
    except ValueError:
        return
    raise AssertionError(f"{fn.__name__} accepted invalid input")


def immutable(item, field):
    try:
        setattr(item, field, getattr(item, field))
    except AttributeError:
        return
    raise AssertionError(f"Mutable {type(item).__name__}.{field}")


def errors(actual, nominal, printed, where):
    # The program uses six decimal places and the record four. Keep half-unit
    # comparisons exact, without relying on QCAM's floating-point conversions.
    expected = tuple(int(abs(x-y) * 1_000_000) for x, y in zip(nominal, printed, strict=True))
    assert type(actual) is tuple and len(actual) == 2 and actual == expected, (where, actual, expected)
    assert all(type(n) is int and 0 <= n <= 50 for n in actual), where
    return max(actual)


def baseline(group, base, source, rows, record, turns, maxima):
    # The zero call skips the conditional. Assume absolute XY and incremental
    # IJ. Keep the previous source XY rather than the rounded record endpoint.
    point = {}
    assert type(group.checks) is tuple and len(group.checks) == 7
    for offset, row, check in zip(BASE_ROWS, rows, group.checks, strict=True):
        line = base + offset
        where = group.number, line, row
        assert type(check.source_line) is type(check.record_row) is int, where
        assert (check.source_line, check.record_row) == (line, row), where
        text = source[line-1]
        words = {a: Decimal(n) for a, n in re.findall(r"([XYIJ])(-?\d+\.\d{6})", text)}
        before = point.copy()
        point.update(words)
        cmd, body = record[row-1][8:-1].split("(")
        values = tuple(map(Decimal, body.split(",")))
        assert not any(values[-4:]), where
        xy = point["X"], point["Y"]
        maxima[0] = max(maxima[0], errors(check.endpoint_error, xy, values[:2], where))
        if "I" in words:
            assert cmd == "ARC_FEED" and len(values) == 9, where
            center = before["X"] + words["I"], before["Y"] + words["J"]
            maxima[1] = max(maxima[1], errors(check.center_error, center, values[2:4], where))
            sign = {"G2": -1, "G3": 1}[text.split()[0]]
            assert type(check.turn) is int and check.turn == sign == values[4], where
            turns[sign] += 1
        else:
            assert cmd == ("STRAIGHT_TRAVERSE" if offset == 3 else "STRAIGHT_FEED"), where
            assert len(values) == 6 and check.center_error is check.turn is None, where


def check_pair(raw, published):
    source = raw.decode("ascii").upper().splitlines()
    record = published.decode("ascii").splitlines()
    assert len(source) == 476 and len(record) == 889
    assert all(line.startswith(" N..... ") for line in record)
    # Physical record rows include settings and comments. Motion indexes do not.
    motions = [n for n, text in enumerate(record, 1)
               if text[8:].startswith(("STRAIGHT_TRAVERSE(", "STRAIGHT_FEED(", "ARC_FEED("))]
    starts = [i for i, row in enumerate(motions) if "STRAIGHT_TRAVERSE(" in record[row-1]]
    assert len(motions) == 624 and len(starts) == 75 and starts[0] == 0
    starts.append(len(motions))
    groups = mill_passes.compare(raw, published)
    assert type(groups) is tuple and len(groups) == 25
    immutable(groups[0], "number")
    immutable(groups[0].passes[0], "first")
    immutable(groups[0].checks[0], "turn")
    totals, arcs, turns = Counter(), Counter(), Counter()
    maxima = [0, 0]
    linked, side_rows = set(), set()
    for g, group in enumerate(groups):
        base = 19 * g
        assert type(group.number) is type(group.subroutine) is int
        assert (group.number, group.subroutine) == (g+1, 2*g)
        assert type(group.passes) is tuple and len(group.passes) == 3
        for k, (role, part) in enumerate(zip(ROLES, group.passes, strict=True)):
            call = base + 17 + k
            assert source[call-1].split() == [f"O{2*g}", "CALL", ("[0]", "[-.5]", "[.5]")[k]]
            assert (part.role, part.call_line) == (role, call)
            ordinal = 3*g + k
            first, stop = starts[ordinal:ordinal+2]
            rows = motions[first:stop]
            assert all(type(n) is int for n in (part.first, part.stop, part.call_line, part.off_row))
            assert (part.first, part.stop) == (first, stop), (g, role)
            assert part.off_row == rows[-1]-1 and record[part.off_row-1].endswith('compensation off")')
            assert "STRAIGHT_FEED(" in record[rows[-1]-1]
            if k == 0:
                assert part.on_row is None
                baseline(group, base, source, rows, record, turns, maxima)
                linked.update(c.record_row for c in group.checks)
            else:
                assert type(part.on_row) is int and part.on_row == rows[0]+1
                assert record[part.on_row-1].endswith(f'compensation on {role}")')
                assert getattr(part, "source_line", None) is None and not getattr(part, "checks", ())
                side_rows.update(rows)
            totals[role] += stop-first
            arcs[role] += sum("ARC_FEED(" in record[row-1] for row in rows)
            for index in range(first, stop):
                position = mill_passes.locate(groups, index)
                assert position == (g, k) and all(type(n) is int for n in position), index
    assert totals == dict(baseline=175, right=230, left=219)
    assert arcs == dict(baseline=42, right=97, left=86) and turns == {-1: 26, 1: 16}
    assert maxima == [49, 49]
    assert len(linked) == 175 and len(side_rows) == 449 and linked.isdisjoint(side_rows)
    assert linked | side_rows == set(motions)
    for bad in (-1, 624, 625, False, True, 1.0):
        rejected(mill_passes.locate, groups, bad)
    # An otherwise intact pair missing just the last byte must lose its link.
    rejected(mill_passes.compare, raw[:-1], published)
    rejected(mill_passes.compare, raw, published[:-1])

    # Comparing printed coordinates must never promote the blocked source to a run.
    study = mill_study.build(raw, raw, 1, "explicit", record=published)
    for path in (study.original, study.working):
        review = path.review
        assert review.blocker and review.blocker.line == 1 and not review.events
    assert not study.alignment.complete and not study.alignment.rows
    assert study.alignment.agreed == study.alignment.evaluated == 0
    assert study.alignment.total == 624
    assert [m.record for m in study.reference.motions] == motions


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("inputs", type=Path)
    folder = parser.parse_args().inputs.resolve() / "linuxcnc/tests/interp/crazy-paths"
    raw = read_bounded(folder / "test.ngc", 1 << 20)
    published = read_bounded(folder / "expected", 128 << 10)
    assert sha256(raw).hexdigest() == SOURCE and sha256(published).hexdigest() == RECORD
    check_pair(raw, published)
    print("PASS 25 groups, 624 indexed motions, 175 baseline endpoints, 42 centers and turns, line 1 blocked")


if __name__ == "__main__":
    main()

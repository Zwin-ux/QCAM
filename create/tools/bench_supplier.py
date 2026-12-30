"""Reproduce synthetic supplier QA cases using only the Python standard library."""

import argparse
from collections import Counter
import csv
from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from typing import Callable
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "engine")]

import exchange  # noqa: E402
import project  # noqa: E402
import schema  # noqa: E402
from studio import handoff, inspection, inspection_results, returned  # noqa: E402


FIXTURES = {
    "plate": (
        "Optical bench cover coupon",
        dict(
            kind="plate",
            length=104,
            width=68,
            thickness=7,
            corner_radius=5,
            hole_diameter=5.2,
            inset_x=12,
            inset_y=13,
            slot_length=39,
            slot_width=8,
        ),
        {"slot_length": 31},
        4,
        5.2,
        5.0,
        (4, 0, 0),
    ),
    "flange": (
        "Airflow gauge adapter coupon",
        dict(
            kind="flange",
            diameter=112,
            thickness=7.5,
            bore_diameter=37,
            bolt_circle=88,
            bolt_count=12,
            hole_diameter=6.1,
        ),
        {"bolt_count": 8, "hole_diameter": 5.8},
        13,
        37.0,
        5.6,
        (4, 4, 8),
    ),
    "angle": (
        "Lab angle datum coupon",
        dict(kind="angle", length=84, width=43, height=54, thickness=5.5, hole_diameter=4.8, inset_x=14),
        {"height": 51, "hole_diameter": 4.6},
        4,
        4.8,
        None,
        None,
    ),
}
_REV = 2
_SHEET = "inspection.csv"
_COUNTS = ("inside", "outside", "missing", "incomplete")


@dataclass(frozen=True)
class Case:
    id: str
    gate: str
    title: str
    expected: dict
    observe: Callable[[], dict]


@dataclass(frozen=True)
class Fixture:
    kind: str
    spec: dict
    current: dict
    prior: dict
    v1: bytes
    v2: bytes
    stale: bytes
    pin: float
    mount_counts: tuple
    count: int
    first_nominal: float

    @property
    def digest(self):
        return digest(self.current["model.stl"])


def digest(data):
    return sha256(data).hexdigest()


def json_bytes(data):
    return (json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n").encode()


def members(data):
    with zipfile.ZipFile(BytesIO(data)) as archive:
        return {item.filename: archive.read(item) for item in archive.infolist()}


def repack(files):
    """Use a different, deterministic ZIP order and wrapper than the handoff."""
    stream = BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        for name, data in reversed(list(files.items())):
            item = zipfile.ZipInfo(name, (2026, 1, 2, 0, 0, 0))
            item.compress_type = zipfile.ZIP_DEFLATED
            item.external_attr = 0o100600 << 16
            archive.writestr(item, data)
    return stream.getvalue()


def updated_archive(original, **changes):
    files = members(original)
    for name, data in changes.items():
        if data is None:
            del files[name]
        else:
            files[name] = data
    return repack(files)


def model(spec, scratch):
    path, _ = project.generate(spec, scratch, mode="portable")
    return {p.name: p.read_bytes() for p in path.iterdir()}


def fixtures(scratch, output):
    prepared = {}
    descriptions = {}
    for kind, (name, spec, old_dims, count, nominal, pin, mount_counts) in FIXTURES.items():
        old, new = model(dict(spec, **old_dims), scratch), model(spec, scratch)
        v1 = handoff.build(new, _REV, prior=(1, old))
        v2 = handoff.build(new, _REV, prior=(1, old), pin_diameter_mm=pin) if pin else None
        stale = handoff.build(old, 1)
        prepared[kind] = Fixture(
            kind, schema.validate(spec), new, old, v1, v2, stale, pin, mount_counts, count, nominal
        )
        path = output / kind
        path.mkdir()
        (path / "approved-v1.zip").write_bytes(v1)
        (path / "prior-r01.zip").write_bytes(stale)
        (path / "model.stl").write_bytes(new["model.stl"])
        if v2 is not None:
            (path / "approved-v2.zip").write_bytes(v2)
        descriptions[kind] = {
            "name": name,
            "previous": dict(spec, **old_dims, units="mm"),
            "current": dict(spec, units="mm"),
            "expected_inspection_rows": count,
            "synthetic_pin_mm": pin,
        }
    (output / "fixtures.json").write_bytes(json_bytes(descriptions))
    return prepared


def csv_rows(data):
    return list(csv.reader(StringIO(data.decode("utf-8-sig"), newline="")))


def csv_bytes(rows):
    result = StringIO(newline="")
    csv.writer(result).writerows(rows)
    return result.getvalue().encode("utf-8")


def complete_sheet(packet):
    header, *rows = csv_rows(members(packet)[_SHEET])
    # Use illustrative inclusive limits. Controls exercise both exact bounds.
    for i, row in enumerate(rows):
        nominal = Decimal(row[4])
        lower, upper = nominal - Decimal("0.05"), nominal + Decimal("0.05")
        actual = lower if i == 0 else upper if i == 1 else nominal
        row[5:] = map(str, (actual, lower, upper))
    return csv_bytes([header, *rows])


def geometry_check(fixture):
    files = fixture.current
    mesh = exchange.check_stl(files["model.stl"], fixture.spec)
    original = members(files["part.zip"])
    return {
        "verified_closed_stl": mesh["closed_edges"] and mesh["triangles"] > 0,
        "portable": "model.step" not in original,
        "part_members_same": original == {key: data for key, data in files.items() if key != "part.zip"},
    }


def issue_check(fixture, packet, *, baseline=None):
    approved = fixture.prior if baseline is None else baseline
    manifest = handoff.verify(packet, _REV, fixture.digest)
    content = members(packet)
    return {
        "version": manifest["version"],
        "matches_model_bytes": content["model.stl"] == fixture.current["model.stl"],
        "matches_requested_baseline": manifest["prior"]["model"]["sha256"] == digest(approved["model.stl"]),
        "worksheet_rows": len(csv_rows(content[_SHEET])) - 1,
        "mounting_evidence": "mounting.csv" in content,
    }


def selected_issue(fixture, packet, *, version=1, revision=2):
    if revision == 1:
        expected = handoff.build(fixture.prior, 1)
        selected = digest(fixture.prior["model.stl"])
    else:
        baseline = (1, fixture.prior)
        pin = fixture.pin if version == 2 else None
        expected = handoff.build(fixture.current, _REV, prior=baseline, pin_diameter_mm=pin)
        selected = fixture.digest
    active = handoff.verify(packet, revision, selected)
    fresh = handoff.verify(expected, revision, selected)
    return {
        "selected_revision": revision,
        "same_baseline_revision": (active["prior"] or {}).get("revision")
        == (fresh["prior"] or {}).get("revision"),
        "same_pin_summary": active.get("mounting") == fresh.get("mounting"),
        "exact_approved_zip": packet == expected,
    }


def mounting_check(fixture, packet):
    manifest = handoff.verify(packet, _REV, fixture.digest)
    table = list(csv.DictReader(StringIO(members(packet)["mounting.csv"].decode("ascii"))))
    return {
        "summary": manifest["mounting"],
        "rows_by_status": dict(Counter(item["center_status"] for item in table)),
        "shared_check_fields": sorted(
            {item["limiting_diametral_mm"] for item in table if item["center_status"] == "shared"}
        ),
        "unmatched_check_fields_empty": all(
            not any(item[key] for key in ("pin_diameter_mm", "limiting_diametral_mm", "nominal_status"))
            for item in table
            if item["center_status"] != "shared"
        ),
        "all_row_digests_match": all(
            item["current_geometry_sha256"] == fixture.digest
            and item["prior_geometry_sha256"] == digest(fixture.prior["model.stl"])
            for item in table
        ),
    }


def worksheet(fixture, raw, reference):
    return returned.worksheet(raw, reference, fixture.spec, _REV, fixture.digest)


def measurements(fixture, sheet):
    return inspection.review(sheet, fixture.spec, _REV, fixture.digest)


def counts(review):
    return {key: review[key] for key in _COUNTS}


def all_inside(count):
    return {"inside": count, "outside": 0, "missing": 0, "incomplete": 0}


def inspect_return(fixture, raw, reference, expected_sheet, evidence):
    sheet = worksheet(fixture, raw, reference)
    review = measurements(fixture, sheet)
    saved = inspection_results.build(sheet, fixture.spec, _REV, fixture.digest)
    evidence.with_suffix(".results.json").write_bytes(saved)
    evidence.with_suffix(".inspection.csv").write_bytes(sheet)
    return {
        "counts": counts(review),
        "first_nominal_mm": review["rows"][0]["nominal"],
        "reopen_exact_csv": inspection_results.reopen(saved, fixture.spec, _REV, fixture.digest)
        == expected_sheet,
        "returned_csv_exact": sheet == expected_sheet,
        "return_repacked": raw != reference,
    }


def fail_with(text):
    return {"reject_contains": text}


def declare(data, alternate, output):
    cases = []
    for fixture in data.values():
        cases.append(
            Case(
                f"{fixture.kind}-engine",
                "Generation",
                "Binary STL and part ZIP describe the same generated model",
                {"verified_closed_stl": True, "portable": True, "part_members_same": True},
                lambda f=fixture: geometry_check(f),
            )
        )
        cases.append(
            Case(
                f"{fixture.kind}-r01-approved",
                "Exact issue review",
                "Revision 01 passes when selected against its own model",
                {
                    "selected_revision": 1,
                    "same_baseline_revision": True,
                    "same_pin_summary": True,
                    "exact_approved_zip": True,
                },
                lambda f=fixture: selected_issue(f, f.stale, revision=1),
            )
        )
        for version, package in ((1, fixture.v1), (2, fixture.v2)):
            if package is None:
                continue
            label = f"{fixture.kind}-v{version}"
            approved = {
                "version": version,
                "matches_model_bytes": True,
                "matches_requested_baseline": True,
                "worksheet_rows": fixture.count,
                "mounting_evidence": version == 2,
            }
            cases.append(
                Case(
                    f"{label}-issue",
                    "Issue review",
                    "Current and prior local identities match",
                    approved,
                    lambda f=fixture, p=package: issue_check(f, p),
                )
            )
            cases.append(
                Case(
                    f"{label}-exact-issue",
                    "Exact issue review",
                    "Freshly generated ZIP equals the independently issued package",
                    {
                        "selected_revision": 2,
                        "same_baseline_revision": True,
                        "same_pin_summary": True,
                        "exact_approved_zip": True,
                    },
                    lambda f=fixture, p=package, v=version: selected_issue(f, p, version=v),
                )
            )
            path = output / fixture.kind / f"return-v{version}"
            sheet = complete_sheet(package)
            raw = updated_archive(package, **{_SHEET: sheet})
            path.with_suffix(".zip").write_bytes(raw)
            observations = {
                "counts": all_inside(fixture.count),
                "first_nominal_mm": fixture.first_nominal,
                "reopen_exact_csv": True,
                "returned_csv_exact": True,
                "return_repacked": True,
            }
            cases.append(
                Case(
                    f"{label}-control",
                    "Accept measured return",
                    "Repacked return, inclusive boundaries and exact CSV reopen",
                    observations,
                    lambda f=fixture, r=raw, p=package, s=sheet, a=path: inspect_return(f, r, p, s, a),
                )
            )
        if fixture.v2 is not None:
            n, old, new = fixture.mount_counts
            states = {
                key: value
                for key, value in zip(("shared", "prior_only", "current_only"), (n, old, new))
                if value
            }
            cases.append(
                Case(
                    f"{fixture.kind}-pin",
                    "Nominal pin evidence",
                    "Pin margin at shared centers and blank fields at unmatched centers",
                    {
                        "summary": {
                            "frame": "center_xy",
                            "pin_diameter_mm": fixture.pin,
                            "limiting_diametral_mm": 0.2,
                            "status": "clearance",
                            "shared": n,
                            "prior_only": old,
                            "current_only": new,
                        },
                        "rows_by_status": states,
                        "shared_check_fields": ["0.2"],
                        "unmatched_check_fields_empty": True,
                        "all_row_digests_match": True,
                    },
                    lambda f=fixture: mounting_check(f, f.v2),
                )
            )

    plate = data["plate"]
    approve = plate.v2
    current_sheet = complete_sheet(approve)
    edits = output / "challenges"
    edits.mkdir()
    changed = updated_archive(
        approve, **{_SHEET: current_sheet, "model.scad": members(approve)["model.scad"] + b"\n"}
    )
    stale = updated_archive(plate.stale, **{_SHEET: complete_sheet(plate.stale)})
    wrong_number = handoff.build(plate.prior, _REV)
    wrong_baseline = handoff.build(plate.current, _REV, prior=(1, alternate), pin_diameter_mm=plate.pin)
    alternate_return = updated_archive(wrong_baseline, **{_SHEET: complete_sheet(wrong_baseline)})
    changed_mounts = members(approve)
    mount_rows = csv_rows(changed_mounts["mounting.csv"])
    mount_rows[1][-2] = "0.3"
    altered = csv_bytes(mount_rows)
    changed_mounts["mounting.csv"] = altered
    manifest = json.loads(changed_mounts["manifest.json"])
    manifest["members"]["mounting.csv"] = digest(altered)
    changed_mounts["manifest.json"] = json_bytes(manifest)
    bad_mounting = repack(changed_mounts)
    mounting_return = updated_archive(bad_mounting, **{_SHEET: current_sheet})
    missing_file = updated_archive(approve, **{_SHEET: None})
    for name, raw in {
        "changed-other-member": changed,
        "prior-return": stale,
        "wrong-geometry": wrong_number,
        "alternate-baseline-issue": wrong_baseline,
        "alternate-baseline-return": alternate_return,
        "edited-mounting-rehashed": bad_mounting,
        "edited-mounting-return": mounting_return,
        "missing-worksheet": missing_file,
    }.items():
        (edits / f"{name}.zip").write_bytes(raw)

    cases.extend(
        (
            Case(
                "stale-issue",
                "Issue review",
                "Earlier approved revision presented as current",
                fail_with("ZIP revision 01 does not match selected revision 02"),
                lambda: handoff.verify(plate.stale, 2, plate.digest),
            ),
            Case(
                "wrong-geometry",
                "Issue review",
                "Current revision label with the earlier generated STL",
                fail_with("does not match the selected revision and model"),
                lambda: handoff.verify(wrong_number, 2, plate.digest),
            ),
            Case(
                "stale-return",
                "Return member equality",
                "Earlier revision returned against the selected v1 package",
                fail_with("except inspection.csv unchanged"),
                lambda: worksheet(plate, stale, plate.v1),
            ),
            Case(
                "changed-other-member",
                "Return member equality",
                "A supplier changed the SCAD member as well as CSV",
                fail_with("except inspection.csv unchanged"),
                lambda: worksheet(plate, changed, approve),
            ),
            Case(
                "missing-worksheet",
                "Return member equality",
                "Return ZIP has no worksheet member",
                fail_with("except inspection.csv unchanged"),
                lambda: worksheet(plate, missing_file, approve),
            ),
            Case(
                "alternate-baseline-unsigned",
                "Issue review",
                "Internally consistent alternate baseline with current model",
                {
                    "version": 2,
                    "matches_model_bytes": True,
                    "matches_requested_baseline": False,
                    "worksheet_rows": 4,
                    "mounting_evidence": True,
                },
                lambda: issue_check(plate, wrong_baseline),
            ),
            Case(
                "alternate-baseline-exact",
                "Exact issue review",
                "Same revision numbers and pin summary still fail exact selected-package equality",
                {
                    "selected_revision": 2,
                    "same_baseline_revision": True,
                    "same_pin_summary": True,
                    "exact_approved_zip": False,
                },
                lambda: selected_issue(plate, wrong_baseline, version=2),
            ),
            Case(
                "alternate-baseline-return",
                "Return member equality",
                "Alternate-baseline return cannot replace approved v2",
                fail_with("except inspection.csv unchanged"),
                lambda: worksheet(plate, alternate_return, approve),
            ),
            Case(
                "edited-mounting-issue",
                "Nominal pin evidence",
                "Edited clearance with an updated member digest",
                fail_with("damaged or has unexpected contents"),
                lambda: handoff.verify(bad_mounting, 2, plate.digest),
            ),
            Case(
                "edited-mounting-return",
                "Return member equality",
                "Edited mounting.csv in a completed return",
                fail_with("except inspection.csv unchanged"),
                lambda: worksheet(plate, mounting_return, approve),
            ),
            Case(
                "blank-return",
                "Worksheet admission",
                "Original worksheet returned without any readings or limits",
                fail_with("Enter at least one reading or limit"),
                lambda: worksheet(plate, approve, approve),
            ),
        )
    )

    rows = csv_rows(current_sheet)
    header, first, second, third, fourth = rows
    low, high, incomplete = first.copy(), second.copy(), third.copy()
    low[5], high[5], incomplete[7] = "5.10", "5.30", ""
    partial = csv_bytes([header, low, high, incomplete])
    partial_return = updated_archive(approve, **{_SHEET: partial})
    (edits / "outside-and-partial.zip").write_bytes(partial_return)

    def outside():
        sheet = worksheet(plate, partial_return, approve)
        report = measurements(plate, sheet)
        raw = inspection_results.build(sheet, plate.spec, _REV, plate.digest)
        (edits / "outside-and-partial.inspection.csv").write_bytes(sheet)
        (edits / "outside-and-partial.results.json").write_bytes(raw)
        result = json.loads(raw)
        return {
            "counts": counts(report),
            "signed_outside_by_mm": [
                row["outside_by_mm"] for row in result["rows"] if row["status"] == "outside"
            ],
            "action_order": [row["status"] for row in result["rows"]],
            "reopen_exact_csv": inspection_results.reopen(raw, plate.spec, _REV, plate.digest) == partial,
        }

    wrong_nominal, formula = first.copy(), first.copy()
    wrong_nominal[4] = "5.25"
    formula[5] = "=1+1"
    wrong_nominal_csv = csv_bytes([header, wrong_nominal, second, third, fourth])
    formula_csv = csv_bytes([header, formula, second, third, fourth])
    (edits / "wrong-nominal.csv").write_bytes(wrong_nominal_csv)
    (edits / "formula-cell.csv").write_bytes(formula_csv)
    (edits / "prior-sheet.csv").write_bytes(complete_sheet(plate.stale))

    def reopen_saved(*, damaged=False):
        raw = inspection_results.build(current_sheet, plate.spec, _REV, plate.digest)
        if damaged:
            doc = json.loads(raw)
            doc["counts"]["inside"] = 5
            raw = (json.dumps(doc, indent=2, allow_nan=False, ensure_ascii=False) + "\n").encode("utf-8")
            (edits / "edited-derived-results.json").write_bytes(raw)
            return inspection_results.reopen(raw, plate.spec, _REV, plate.digest)
        return inspection_results.reopen(raw, plate.spec, _REV, digest(plate.prior["model.stl"]))

    cases.extend(
        (
            Case(
                "outside-and-partial",
                "Diameter results",
                "Under and over limits, missing row, incomplete row and exact reopen",
                {
                    "counts": {"inside": 0, "outside": 2, "missing": 1, "incomplete": 1},
                    "signed_outside_by_mm": ["-0.05", "0.05"],
                    "action_order": ["outside", "outside", "missing", "incomplete"],
                    "reopen_exact_csv": True,
                },
                outside,
            ),
            Case(
                "prior-sheet",
                "Worksheet admission",
                "Prior-revision standalone CSV",
                fail_with("belongs to a different model revision"),
                lambda: measurements(plate, complete_sheet(plate.stale)),
            ),
            Case(
                "wrong-nominal",
                "Worksheet admission",
                "Fresh identifiers with a copied, incorrect nominal diameter",
                fail_with("changed nominal diameter"),
                lambda: measurements(plate, wrong_nominal_csv),
            ),
            Case(
                "formula-cell",
                "Worksheet admission",
                "Synthetic formula-like content in an actual-diameter cell",
                fail_with("plain non-negative decimal in actual_mm"),
                lambda: measurements(plate, formula_csv),
            ),
            Case(
                "wrong-result-model",
                "Reopen results",
                "Saved results reopened against another model fingerprint",
                fail_with("belongs to a different model revision"),
                lambda: reopen_saved(),
            ),
            Case(
                "edited-derived-result",
                "Reopen results",
                "Saved counts changed independently of the embedded worksheet",
                fail_with("original, unchanged QCAM results JSON"),
                lambda: reopen_saved(damaged=True),
            ),
        )
    )
    return cases


def evaluate(case):
    expected = case.expected
    try:
        actual = case.observe()
    except ValueError as error:
        actual = {"rejected": str(error)}
    except Exception as error:
        actual = {"execution_error": type(error).__name__}
    if not isinstance(actual, dict):
        actual = {"unexpected_type": type(actual).__name__}
    passed = (
        expected["reject_contains"] in actual.get("rejected", "")
        if "reject_contains" in expected
        else actual == expected
    )
    return {
        "id": case.id,
        "gate": case.gate,
        "title": case.title,
        "expected": expected,
        "observed": actual,
        "pass": passed,
    }


def disposition(result):
    value = result["observed"]
    if not result["pass"]:
        return "Investigate benchmark mismatch"
    if "rejected" in value:
        return "Hold input and request corrected evidence"
    if value.get("exact_approved_zip") is False or value.get("matches_requested_baseline") is False:
        return "Use the independently selected baseline"
    if any(value.get("counts", {}).get(key, 0) for key in ("outside", "missing", "incomplete")):
        return "Review exceptions and obtain missing limits or readings"
    return {
        "Generation": "Use generated model as the local reference",
        "Issue review": "Check the issue against the exact selected package",
        "Exact issue review": "Use this revision-bound issue",
        "Accept measured return": "Review captured diameter readings",
        "Nominal pin evidence": "Use nominal center data for comparison",
    }.get(result["gate"], "Review the captured evidence")


def markdown(results):
    total = len(results)
    passed = sum(case["pass"] for case in results)
    table = [
        "# Synthetic supplier QA pilot",
        "",
        f"**{passed}/{total} declared cases matched their expected outcomes.**",
        "The fixtures are fabricated civil laboratory coupons and the readings are synthetic.",
        "Each case calls QCAM Create's portable generation or the active issue, return, inspection or reopen API.",
        "",
        "| Case | Gate | Assertion | Result | Next action |",
        "| --- | --- | --- | --- | --- |",
        *(
            f"| {r['id']} | {r['gate']} | {r['title']} | {'Matched' if r['pass'] else 'Mismatch'} | {disposition(r)} |"
            for r in results
        ),
        "",
        "## Reading the evidence",
        "",
        "- Revision 01 and Revision 02 each have an approved control. Revision 01 is superseded when Revision 02 is selected. "
        "The benchmark exercises revision freshness, and uses no time-based expiry rule.",
        "- The issue check takes an independently chosen current revision and model digest. "
        "A self-consistent unsigned ZIP can pass with a different declared prior model. The same baseline revision number and "
        "pin summary do not make it equal to the freshly issued package. The desktop Check ZIP path uses that exact equality.",
        "- Return verification compares each original member except the worksheet with the approved local package. "
        "A normal repack passes. An alternate baseline, modified SCAD or changed mounting evidence cannot replace the reference.",
        "- One synthetic plate reading falls 0.05 mm below its lower limit and a second exceeds its upper limit by 0.05 mm. "
        "A missing row and an incomplete row remain separate from inside-limit readings.",
        "- A wrong nominal is a worksheet mismatch. A formula-like token is a malformed numeric input. "
        "The two cases report distinct diagnostics.",
        "- The nominal pin check applies only to shared mounting centers. This pilot uses supplied absolute diameter limits "
        "and does not assess toleranced fit, physical measurements, other drawing features, or sender identity.",
        "",
        "See results.json for exact expected and observed values. The ZIP and CSV artifacts are synthetic benchmarks.",
    ]
    return "\n".join(table) + "\n"


def run(output):
    output.mkdir(mode=0o700)
    with TemporaryDirectory(prefix="engine-", dir=output) as scratch:
        data = fixtures(Path(scratch), output)
        alternate = model(dict(FIXTURES["plate"][1], slot_length=28), Path(scratch))
        cases = declare(data, alternate, output)
        declared = [{"id": c.id, "gate": c.gate, "title": c.title, "expected": c.expected} for c in cases]
        (output / "assertions.json").write_bytes(json_bytes(declared))
        observed = [evaluate(case) for case in cases]
    sources = (
        "engine/exchange.py",
        "engine/project.py",
        "engine/schema.py",
        "studio/handoff.py",
        "studio/inspection.py",
        "studio/inspection_results.py",
        "studio/interface.py",
        "studio/pin_check.py",
        "studio/returned.py",
        "studio/review.py",
        "tools/bench_supplier.py",
    )
    (output / "provenance.json").write_bytes(
        json_bytes(
            {
                "mode": "portable",
                "qcam_version": project.VERSION,
                "python_version": ".".join(map(str, sys.version_info[:3])),
                "source_sha256": {name: digest((ROOT / name).read_bytes()) for name in sources},
            }
        )
    )
    (output / "results.json").write_bytes(json_bytes(observed))
    (output / "REPORT.md").write_text(markdown(observed), encoding="utf-8")
    return observed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New output directory in a private parent")
    args = parser.parse_args()
    os.umask(0o077)
    results = run(args.output)
    passed = sum(item["pass"] for item in results)
    print(f"{passed}/{len(results)} declared supplier QA cases matched.")
    for item in results:
        if not item["pass"]:
            print(item["id"], item["observed"])
    return int(passed != len(results))


if __name__ == "__main__":
    raise SystemExit(main())

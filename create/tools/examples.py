"""Guard the editorial register and export reproducible, verified demonstration parts."""

import argparse
from collections import Counter
import hashlib
import json
import os
import sys
from pathlib import Path
import zipfile

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "engine"))
import library
import project
import schema
import exchange


def inspect():
    rows = library.examples()
    values = set("id title stage role need prompt decision alternative check spec build".split())
    if len(rows) != 100:
        raise ValueError("Expected 100 records.")
    for key in ("id", "title", "prompt", "build", "need", "decision", "alternative", "check"):
        if len({r[key].casefold() for r in rows}) != len(rows):
            raise ValueError("Duplicate " + key)
    stages = Counter((r["spec"]["kind"], r["stage"]) for r in rows)
    for kind in library.FAMILIES:
        if min(stages[kind, x] for x in library.STAGES) < 3:
            raise ValueError(kind)
    for r in rows:
        if (
            set(r) != values
            or not 40 <= len(r["prompt"].split()) <= 95
            or any((not str(r[k]).strip() or ";" in r[k] or ":" in r[k]) for k in values - {"spec"})
            or r["spec"]["units"] != "mm"
            or dict(schema.validate(r["spec"]), units="mm") != r["spec"]
            or not any(c.isdigit() for c in r["check"])
        ):
            raise ValueError(r["id"])
    return rows


def compare(r, path):
    spec = schema.validate(r["spec"])
    if schema.parse((path / "parameters.json").read_bytes()) != spec:
        raise ValueError("Different parameters for " + r["id"])
    report = json.loads((path / "report.json").read_bytes())
    if (
        report["nominal"] != schema.expected(spec)
        or not report.get("step")
        or report["step"]["solids"] != 1
        or report["stl"] != exchange.check_stl((path / "model.stl").read_bytes(), spec)
    ):
        raise ValueError("Part report mismatch for " + r["id"])
    for k, digest in report["sha256"].items():
        if hashlib.sha256((path / k).read_bytes()).hexdigest() != digest:
            raise ValueError("Content changed for " + r["id"])
    names = set(report["sha256"]) | {"model.html", "report.json"}
    with zipfile.ZipFile(path / "part.zip") as z:
        if sorted(z.namelist()) != sorted(names) or any(z.read(f) != (path / f).read_bytes() for f in names):
            raise ValueError("Bundle mismatch for " + r["id"])
    return report


def export(folder):
    rows = inspect()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    if folder.is_symlink():
        raise ValueError("Use a new output directory.")
    # A failed run can be resumed. Never replace a completed model.
    for index, r in enumerate(rows, 1):
        dest = folder / r["id"]
        if not dest.exists():
            if dest.is_symlink():
                raise ValueError("Refusing a link.")
            path, _ = project.generate(r["spec"], folder, mode="step")
            path.rename(dest)
        if dest.is_symlink():
            raise ValueError("Refusing a link.")
        report = compare(r, dest)
        print(index, r["id"], "1 solid", report["stl"]["triangles"], "triangles", flush=True)


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--export", type=Path, help="Create models in a new folder or verify an interrupted export."
    )
    args = parser.parse_args()
    if args.export:
        export(args.export)
    else:
        print(len(inspect()), "unique engineering briefs and checked parameter sets")

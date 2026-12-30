"""Rebuild the 100 public designs through local chat and compare the optional generated gallery."""

import argparse
from hashlib import sha256
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--gallery", type=Path, help="A trusted, locally generated engineering directory containing Parts/"
    )
    opt = parser.parse_args()
    os.umask(0o077)
    root = Path(__file__).resolve().parents[1]
    sys.path[:0] = [str(root), str(root / "engine"), str(root / "tools")]
    import examples
    import project
    from studio import language

    if not project.has_step():
        raise SystemExit("The pinned STEP environment is required to verify every solid.")
    rows = examples.inspect()
    count = 0
    for row in rows:
        name = row["id"]
        build = "Build " + name + "."
        spec = language.parse(build)
        if spec != row["spec"] or spec != language.parse(row["build"]):
            raise SystemExit(f"Parameter discrepancy in {name}.")
        with TemporaryDirectory(prefix="qcam-check-gallery-") as tmp:
            fresh, _ = project.generate(spec, parent=tmp, mode="step")
            examples.compare(row, fresh)
            files = sorted(p.name for p in fresh.iterdir())
            if opt.gallery:
                prior = opt.gallery / "Parts" / name
                if sorted(p.name for p in prior.iterdir()) != files:
                    raise SystemExit(f"Inventory discrepancy in {name}.")
                for file in files:
                    if (prior / file).read_bytes() != (fresh / file).read_bytes():
                        raise SystemExit(f"Rebuild differs for {name}/{file}.")
            count += len(files)
            print(name, sha256((fresh / "part.zip").read_bytes()).hexdigest(), flush=True)
    print(f"Checked {len(rows)} designs and {count} files.")


if __name__ == "__main__":
    main()

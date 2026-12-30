"""Build the local engineering library after re-reading all 100 part bundles."""

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path

import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from examples import ROOT, compare, inspect
import library
from viewer import size_text


def brief(r, base):
    rid = r["id"]
    links = base + rid + "/"
    return f"""## {rid} · {r["title"]}

**{r["stage"]} · {r["role"]}**

{r["need"]}

### PRD prompt

{r["prompt"]}

### Model prompt

{r["build"]}

### Proposed decision

{r["decision"]}

### Alternative considered

{r["alternative"]}

### Acceptance check

{r["check"]}

### Geometry

{r["size"]} · {r["mm3"]:,.3f} mm³ nominal · One STEP solid reopened · One closed STL shell

[Interactive model]({links}model.html) · [STEP]({links}model.step) · [Part ZIP]({links}part.zip) · [Parameters]({links}parameters.json) · [Geometry report]({links}report.json)

The measurements describe ideal geometry. Test the stated acceptance criteria before approving a design.
"""


def encoded(data):
    return base64.b64encode(data).decode("ascii")


def gallery(location):
    cases = []
    entries = inspect()
    for row in entries:
        report = compare(row, location / "Parts" / row["id"])
        info = report["nominal"]
        cases.append(
            dict(
                row, tags=library.tags(row["spec"]), mm3=info["volume_mm3"], size=size_text(info["bounds_mm"])
            )
        )
    data = json.dumps(cases, allow_nan=False, separators=(",", ":"), ensure_ascii=False).replace(
        "<", "\\u003c"
    )

    def read(name):
        return (ROOT / "kit" / ("decisions." + name)).read_text(encoding="utf-8")

    js = read("js").replace("@FILTERS@", json.dumps(library.FILTERS)).replace("@ROWS@", data)
    page = (
        read("html")
        .replace("@DIGEST@", encoded(hashlib.sha256(js.encode()).digest()))
        .replace("@ICON@", encoded((ROOT / "assets/icon.png").read_bytes()))
        .replace("@CSS@", read("css"))
        .replace("@JS@", js)
    )
    docs = location / "Briefs"
    docs.mkdir(exist_ok=True)
    book = [
        "# QCAM Create · 100 engineering decisions\n",
        "Select a product requirement, weigh a tradeoff and inspect the matching model. "
        "These examples are illustrative. No field qualification or production release is implied.\n",
        "[Browse and search](index.html)\n",
    ]
    for r in cases:
        detail = brief(r, "../Parts/")
        (docs / (r["id"] + ".md")).write_text(detail, encoding="utf-8")
        book.append(brief(r, "Parts/"))
    (location / "PRDs.md").write_text("\n".join(book), encoding="utf-8")
    (location / "index.html").write_text(page, encoding="utf-8")
    (location / "LICENSE").write_bytes((ROOT / "LICENSE").read_bytes())
    print("Library prepared", len(cases), "model and decision pairs")


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("location", type=Path, help="Engineering folder containing Parts from examples.py")
    gallery(parser.parse_args().location)

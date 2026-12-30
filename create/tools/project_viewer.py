#!/usr/bin/env python3
"""Make standalone, offline HTML viewers from verified QCAM assembly packs."""

import argparse
from base64 import b64encode
import csv
from hashlib import sha256
from html import escape
from io import StringIO
import json
import os
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "engine")]

from studio import assembly_data


def _spreadsheet_text(value):
    if value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def _bill_of_materials(meta):
    stream = StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(
        (
            "part_key",
            "body",
            "group",
            "display_material",
            "approx_mesh_x_mm",
            "approx_mesh_y_mm",
            "approx_mesh_z_mm",
        )
    )
    rows = []
    for key, body in enumerate(meta["bodies"], 1):
        box = body["box"]
        envelope = [f"{hi - lo:.1f}" for lo, hi in zip(box[:3], box[3:])]
        rows.append({"key": key, "envelope_mm": envelope})
        writer.writerow(
            (
                key,
                _spreadsheet_text(body["name"]),
                _spreadsheet_text(meta["groups"][body["group"]]),
                body["material"],
                *envelope,
            )
        )
    return rows, stream.getvalue().encode("utf-8-sig")


def page(meta, mesh, template, script, icon):
    # The JSON node is a data block. Escape characters that can end it early.
    bom, csv_bytes = _bill_of_materials(meta)
    manifest = json.dumps(dict(meta, bom=bom), ensure_ascii=True, allow_nan=False, separators=(",", ":"))
    manifest = manifest.replace("<", r"\u003c")
    fields = {
        "TITLE": escape(meta["title"]),
        "SUMMARY": escape(meta["summary"]),
        "ICON": b64encode(icon).decode("ascii"),
        "INTEGRITY": b64encode(sha256(script.encode("utf-8")).digest()).decode("ascii"),
        "MANIFEST": manifest,
        "MESH": b64encode(mesh).decode("ascii"),
        "SCRIPT": script,
        "BOM": b64encode(csv_bytes).decode("ascii"),
        "PROJECT": escape(meta["id"]),
    }
    return re.sub(r"__([A-Z]+)__", lambda marker: fields[marker[1]], template)


def build(destination, models, names):
    if os.path.lexists(destination):
        raise ValueError("Choose a new viewer directory.")
    sources = ROOT / "studio/assemblies"
    template = (sources / "viewer.html").read_text(encoding="utf-8")
    script = (sources / "viewer.js").read_text(encoding="utf-8")
    icon = (ROOT / "assets/icon.png").read_bytes()
    # Verify and prepare all pages before the output directory becomes visible.
    with TemporaryDirectory(prefix=".qcam-viewer-", dir=destination.parent) as directory:
        staged = Path(directory)
        for name in names:
            meta, _, mesh = assembly_data.read(name, models)
            (staged / f"{name}.html").write_text(page(meta, mesh, template, script, icon), encoding="utf-8")
        destination.mkdir(mode=0o700)
        for name in names:
            filename = f"{name}.html"
            os.link(staged / filename, destination / filename)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path, help="New directory for the HTML viewers")
    parser.add_argument(
        "--models",
        type=Path,
        default=assembly_data.FOLDER,
        help="Directory containing the verified .json and .mesh packs",
    )
    parser.add_argument("--only", choices=assembly_data.NAMES, help="Build just this project")
    args = parser.parse_args()
    os.umask(0o077)
    try:
        build(args.destination, args.models, [args.only] if args.only else assembly_data.NAMES)
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.exit(1, f"Could not build project viewers. {error}\n")
    print(args.destination)


if __name__ == "__main__":
    main()

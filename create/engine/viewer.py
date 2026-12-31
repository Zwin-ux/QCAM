"""Assemble the private, self-contained WebGL inspection file."""

from base64 import b64encode
from hashlib import sha256
from html import escape
from pathlib import Path
import json

ROOT = Path(__file__).resolve().parent
TITLES = {"plate": "Plate", "flange": "Flange", "angle": "L-bracket"}
LABELS = {
    "length": "Length",
    "width": "Width",
    "height": "Height",
    "thickness": "Thickness",
    "corner_radius": "Corner radius",
    "hole_diameter": "Hole diameter",
    "inset_x": "X inset",
    "inset_y": "Y inset",
    "slot_length": "Slot length",
    "slot_width": "Slot width",
    "diameter": "Outer diameter",
    "bore_diameter": "Bore diameter",
    "bolt_circle": "Bolt circle diameter",
    "bolt_count": "Holes on circle",
}


def _encode(value):
    return b64encode(value).decode("ascii")


def _table(items):
    return "".join("<dt>" + escape(k) + "</dt><dd>" + escape(v) + "</dd>" for k, v in items)


def number(value):
    return f"{value:.9f}".rstrip("0").rstrip(".")


def size_text(box):
    return " × ".join(number(box[i + 3] - box[i]) for i in range(3)) + " mm"


def assemble(spec, report, files, *, beta=False):
    kind = spec["kind"]
    title = TITLES[kind]
    if kind == "plate" and spec["slot_length"]:
        title = "Slotted plate"
    if kind == "flange" and not spec["bolt_count"]:
        title = "Spacer ring" if spec["bore_diameter"] else "Disk"
    mesh = report["stl"]
    step = report["step"]
    ideal = report["nominal"]
    box = ideal["bounds_mm"]
    values = [(LABELS[k], number(v)) for k, v in spec.items() if k != "kind" and v]
    if spec["hole_diameter"] and kind != "flange":
        values.append(("Through holes", "4"))
    metrics = [
        ("Nominal volume", f"{ideal['volume_mm3']:,.3f} mm³"),
        ("STL triangles", f"{mesh['triangles']:,}"),
        ("STL shells", "1 closed"),
    ]
    if step:
        metrics.append(("STEP solids", "1 valid"))
    else:
        metrics.append(("STEP", "Unavailable"))
    links = []
    for name, label in (
        ("model.step", "STEP"),
        ("model.stl", "STL"),
        ("model.scad", "OpenSCAD"),
        ("parameters.json", "Parameters"),
        ("report.json", "Report"),
        ("preview.png", "PNG"),
    ):
        if name in files:
            anchor = ' id="stl"' if label == "STL" else ""
            links.append(
                f'<a download="{name}"{anchor} href="data:application/octet-stream;base64,'
                + _encode(files[name])
                + '">'
                + label
                + "</a>"
            )
    data = json.dumps({"box": box, "kind": kind}, allow_nan=False)
    script = (ROOT / "viewer.js").read_text("utf-8").replace("__DATA__", data)
    page = (ROOT / "viewer.html").read_text("utf-8")
    tokens = {
        "PRODUCT": "QCAM Create" if beta else "Create",
        "ICON": _encode((ROOT.parent / "assets" / "icon.png").read_bytes()),
        "TITLE": title,
        "SIZES": size_text(box),
        "PARAMS": _table(values),
        "PREVIEW": _encode(files["preview.png"]),
        "MEASURES": _table(metrics),
        "CHECKS": "STEP reopened · STL checked" if step else "STL checked",
        "INTEGRITY": _encode(sha256(script.encode()).digest()),
        "SCRIPT": script,
        "FILES": "".join(links),
    }
    for key, value in tokens.items():
        page = page.replace("__" + key + "__", value)
    return page.encode("utf-8")


def comparison(summary, meshes, files):
    """One offline document. Only checked geometry, dimensions and fixed download names."""
    records = [summary["parent"], summary["selected"]]
    title = TITLES[summary["kind"]]
    details = [dict(label=LABELS[key], **item) for key, item in summary["changes"].items()]
    payload = dict(
        kind=summary["kind"],
        versions=records,
        meshes=meshes,
        changes=details,
        delta=summary["nominal_volume_delta_mm3"],
        downloads={name: _encode(raw) for name, raw in files.items()},
    )
    raw = json.dumps(payload, ensure_ascii=True, separators=(",", ":"), allow_nan=False).replace(
        "<", "\\u003c"
    )
    script = (ROOT / "viewport.js").read_text("utf-8") + (ROOT / "compare.js").read_text("utf-8")
    script = script.replace("__PAIR__", raw)
    if "</script" in script.lower():
        raise ValueError("Invalid comparison page.")
    page = (ROOT / "compare.html").read_text("utf-8")
    return (
        page.replace("__TITLE__", escape(title))
        .replace("__ICON__", _encode((ROOT.parent / "assets" / "icon.png").read_bytes()))
        .replace("__INTEGRITY__", _encode(sha256(script.encode()).digest()))
        .replace("__SCRIPT__", script)
        .encode("utf-8")
    )

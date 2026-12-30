"""Read packaged visual assemblies. No executable project content is accepted."""

from hashlib import sha256
import json
import math
from pathlib import Path
import stat
import struct

import schema
from studio import language
from viewer import number

NAMES = ("robot", "inspection", "field", "orbital")
FOLDER = Path(__file__).resolve().parents[1] / "assets" / "projects"
HEADER = struct.Struct("<4s3I")
PART = struct.Struct("<8f")
VERTEX = struct.Struct("<8f")
MAX_MESH = 56 * 1024 * 1024
MAX_MANIFEST = 384 * 1024
MATERIALS = {
    # sRGB surface tint and microfacet roughness
    "ink": ("222735", 0.43),
    "carbon": ("363e49", 0.45),
    "slate": ("68788a", 0.39),
    "silver": ("bdc8d4", 0.31),
    "pearl": ("e2e6eb", 0.38),
    "blue": ("164bcb", 0.33),
    "sky": ("7db3f7", 0.38),
    "orange": ("f86216", 0.36),
    "amber": ("efa72c", 0.32),
    "copper": ("b56e39", 0.30),
    "rubber": ("191d25", 0.66),
    "glass": ("0a2950", 0.12),
    "cyan": ("47daf5", 0.21),
    "red": ("d43e31", 0.34),
}


def check(ok):
    if not ok:
        raise ValueError("Invalid bundled assembly.")


def _read(folder, name, limit):
    file = folder / name
    info = file.lstat()
    check(stat.S_ISDIR(folder.lstat().st_mode) and stat.S_ISREG(info.st_mode) and 0 < info.st_size <= limit)
    with file.open("rb") as h:
        raw = h.read(limit + 1)
    check(len(raw) == info.st_size)
    return raw


def label(value):
    return isinstance(value, str) and value.strip() and value.isprintable() and len(value) <= 180


def vector(seq, size):
    return (
        type(seq) is list
        and len(seq) == size
        and all(type(x) in (int, float) and -10000 <= x <= 10000 and math.isfinite(x) for x in seq)
    )


def component_request(spec):
    """A visible, round-tripping local design request for the editable solid."""
    d = {k: number(v) for k, v in spec.items() if k not in ("kind", "units")}
    if spec["kind"] == "flange":
        text = "Make a flange Ø{diameter} mm, {thickness} mm thick, with a Ø{bore_diameter} mm bore and {bolt_count} holes Ø{hole_diameter} mm on a Ø{bolt_circle} mm bolt circle."
    elif spec["kind"] == "plate":
        text = "Make a {length} × {width} × {thickness} mm plate with R{corner_radius} corners and four Ø{hole_diameter} mm holes inset {inset_x} mm on X and {inset_y} mm on Y"
        if spec["slot_width"]:
            text += " and a {slot_length} × {slot_width} mm slot"
        text += "."
    else:
        raise ValueError("Unsupported assembly component.")
    request = text.format(**d)
    check(language.parse(request) == spec)
    return request


def proof(meta, mesh):
    boundary = HEADER.size + len(meta["bodies"]) * PART.size
    return dict(
        id=meta["id"],
        bodies=len(meta["bodies"]),
        triangles=meta["triangles"],
        parts_sha256=sha256(mesh[HEADER.size : boundary]).hexdigest(),
        vertices_sha256=sha256(mesh[boundary:]).hexdigest(),
    )


def read(name, folder=FOLDER):
    check(name in NAMES)
    raw = _read(folder, name + ".json", MAX_MANIFEST)
    meta = json.loads(raw)
    check(isinstance(meta, dict) and meta["id"] == name and meta["format"] == "qcam.assembly/1")
    check(label(meta["title"]) and label(meta["summary"]) and vector(meta["view"], 2))
    groups = meta["groups"]
    items = meta["bodies"]
    check(
        type(groups) is list
        and 1 <= len(groups) <= 18
        and all(label(k) for k in groups)
        and len(set(groups)) == len(groups)
    )
    check(type(items) is list and 1 <= len(items) <= 512)
    for body in items:
        check(type(body) is dict and label(body["name"]) and body["material"] in MATERIALS)
        check(type(body["group"]) is int and 0 <= body["group"] < len(groups))
        check(vector(body["box"], 6) and vector(body["explode"], 3))
        check(all(a < b for a, b in zip(body["box"][:3], body["box"][3:])))
    editable = meta["editable"]
    check(type(editable["id"]) is int and 0 <= editable["id"] < len(items))
    check(editable["spec"] == dict(schema.validate(editable["spec"]), units="mm"))
    payload = _read(folder, name + ".mesh", MAX_MESH)
    check(sha256(payload).hexdigest() == meta["sha256"])
    magic, count, n, ng = HEADER.unpack_from(payload)
    check(
        magic == b"QCM1"
        and count == len(items)
        and ng == len(groups)
        and n == meta["triangles"] * 3
        and n > 0
    )
    check(HEADER.size + count * PART.size + n * VERTEX.size == len(payload))
    return meta, raw, payload

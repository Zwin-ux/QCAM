"""Build and verify the local, revision-bound supplier review package."""

from base64 import b64encode
import csv
from hashlib import sha256
from html import escape
from io import BytesIO, StringIO
import json
import math
import re
import struct
import zipfile

import schema
from viewer import LABELS, TITLES, number, size_text
from studio import inspection, pin_check, revisions


_REQUIRED = frozenset(
    {
        "model.stl",
        "model.html",
        "model.scad",
        "preview.png",
        "parameters.json",
        "report.json",
    }
)
_FORMAT = "qcam-create-supplier-review"
_SCOPE = "Nominal geometry only"
_MAX_ORIGINAL = 3 * 1024 * 1024  # The desktop's per-file limit for verified generation.
_MAX_INDEX = 4 * 1024 * 1024 + 128 * 1024  # Embedded PNG and local markup.
_MAX_TABLE = 128 * 1024
_MAX_ZIP = 32 * 1024 * 1024
_SHA256 = re.compile(r"[0-9a-f]{64}")
_END = struct.Struct("<4s4H2IH")
_LOCAL = struct.Struct("<4s5H3I2H")
_BAD_PACKAGE = "The supplier review package is damaged or has unexpected contents."
_STALE_PACKAGE = "The supplier review package does not match the selected revision and model."

_OPENING_COLUMNS = (
    "opening_id",
    "label",
    "center_x_mm",
    "center_y_mm",
    "center_z_mm",
    "axis_x",
    "axis_y",
    "axis_z",
    "diameter_mm",
    "depth_mm",
)

_CSS = """
:root{color:#17283a;background:#eef2f6;font:16px/1.5 system-ui,sans-serif}
*{box-sizing:border-box}
body{margin:0}
main{max-width:66rem;margin:2rem auto;padding:2rem 2.6rem;background:#fff;border:1px solid #d6dee7}
header{border-top:5px solid #1648b7;border-bottom:1px solid #d6dee7;padding:1.3rem 0 1rem}
.brand{font-size:.95rem;font-weight:750;color:#1648b7;letter-spacing:.02em}
h1{font-size:clamp(1.8rem,4vw,2.6rem);line-height:1.12;margin:.35rem 0 .55rem}
h2{font-size:1.24rem;margin:1.55rem 0 .65rem}
h3{font-size:1.02rem;margin:1rem 0 .35rem}
p{margin:.45rem 0}
.scope{border-left:4px solid #1648b7;background:#edf3ff;padding:.65rem .9rem;margin:1.2rem 0 0}
.figures{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:1.4rem;align-items:start}
figure{margin:1.5rem 0 0}
img{display:block;width:100%;height:auto;border:1px solid #d6dee7}
figcaption,.note{color:#415365;font-size:.9rem}
dl{display:grid;grid-template-columns:1fr auto;gap:.22rem 1rem;margin:.55rem 0}
dt,dd{margin:0;border-bottom:1px solid #e4eaf0;padding:.2rem 0}
dd,td{font-variant-numeric:tabular-nums}
dd{text-align:right;font-weight:620}
.table-scroll{overflow-x:auto}
table{border-collapse:collapse;width:100%;font-size:.9rem;margin:.6rem 0}
th,td{border-bottom:1px solid #d6dee7;padding:.4rem .55rem;text-align:left}
thead{background:#edf2f8}
code{font-size:.85em;overflow-wrap:anywhere}
ul{padding-left:1.3rem;margin:.45rem 0}
a{color:#1648b7}
@media(max-width:45rem){
  main{margin:0;padding:1.1rem;border:0}
  .figures{display:block}
}
@media print{
  @page{margin:13mm}
  :root{background:#fff;font-size:11pt}
  main{max-width:none;margin:0;padding:0;border:0}
  header,.scope,figure,tr{break-inside:avoid}
  h2,h3{break-after:avoid}
  thead{display:table-header-group}
  a{color:inherit;text-decoration:none}
  .figures{display:grid}
  .table-scroll{overflow:visible}
}
"""


def _digest(data):
    return sha256(data).hexdigest()


def _revision(value):
    return type(value) is int and value > 0


def _is_digest(value):
    return type(value) is str and _SHA256.fullmatch(value) is not None


def _object(pairs):
    values = dict(pairs)
    if len(values) != len(pairs):
        raise ValueError()
    return values


def _invalid_constant(_value):
    raise ValueError()


def _finite_float(text):
    value = float(text)
    if not math.isfinite(value):
        raise ValueError()
    return value


def _load(data):
    return json.loads(
        data.decode("utf-8"),
        object_pairs_hook=_object,
        parse_constant=_invalid_constant,
        parse_float=_finite_float,
    )


def _geometry(hashes):
    file = "model.step" if "model.step" in hashes else "model.stl"
    return {"file": file, "sha256": hashes[file]}


def _part(files):
    if type(files) is not dict:
        raise ValueError()
    required = _REQUIRED | {"part.zip"}
    names = set(files)
    if not required <= names or names - required - {"model.step"}:
        raise ValueError()
    if any(type(data) is not bytes or not 0 < len(data) <= _MAX_ORIGINAL for data in files.values()):
        raise ValueError()
    original = {name: files[name] for name in names - {"part.zip"}}
    fingerprints = {name: _digest(data) for name, data in original.items()}
    return _verified_spec(original, fingerprints), original, fingerprints


def _verified_spec(original, fingerprints):
    params = _load(original["parameters.json"])
    spec = schema.validate(params)
    if params != dict(spec, units="mm"):
        raise ValueError()
    report = _load(original["report.json"])
    if (
        report["kind"] != spec["kind"]
        or report["units"] != "mm"
        or report["nominal"] != schema.expected(spec)
        or bool(report["step"]) != ("model.step" in original)
        or report["stl"]["closed_edges"] is not True
        or report["sha256"]
        != {name: fingerprints[name] for name in fingerprints if name not in {"model.html", "report.json"}}
    ):
        raise ValueError()
    return spec


def _opening_cells(opening):
    return (
        opening["id"],
        opening["label"],
        *opening["center"],
        *opening["axis"],
        opening["diameter"],
        opening["depth"],
    )


def _openings_csv(openings):
    out = StringIO(newline="")
    rows = csv.writer(out, lineterminator="\n")
    rows.writerow(_OPENING_COLUMNS)
    rows.writerows(_opening_cells(opening) for opening in openings)
    return out.getvalue().encode("utf-8")


def _text(value):
    if value is None:
        return "Unavailable"
    if type(value) in (int, float):
        return number(round(value, 9) or 0)
    return str(value)


def _cell(value):
    return escape(_text(value))


def _table(columns, rows):
    heads = "".join('<th scope="col">' + escape(label) + "</th>" for label in columns)
    body = "".join(
        "<tr>" + "".join("<td>" + _cell(value) + "</td>" for value in row) + "</tr>" for row in rows
    )
    return (
        '<div class="table-scroll"><table><thead><tr>'
        + heads
        + "</tr></thead><tbody>"
        + body
        + "</tbody></table></div>"
    )


def _display_vector(coords):
    return "(" + ", ".join(_text(coord) for coord in coords) + ")"


def _comparison(prior):
    if prior is None:
        return ""
    model, delta = prior["model"], prior["delta"]
    block = [
        "<section><h2>Change from revision " + str(prior["revision"]) + "</h2>",
        "<p>Prior geometry <code>"
        + escape(model["file"])
        + "</code> · <code>"
        + model["sha256"]
        + "</code></p>",
    ]
    if not delta["same_kind"]:
        block.append(
            '<p class="note">The part family changed. Check the applicability of '
            "prior requirements and verify the current opening references.</p>"
        )
    if delta["volume_delta_mm3"] is not None:
        signed = delta["volume_delta_mm3"]
        block.append(
            "<p>Nominal volume change <strong>"
            + ("+" if signed > 0 else "")
            + _cell(signed)
            + " mm³</strong></p>"
        )
    for key, heading in (("fields", "Parameter changes"), ("checks", "Derived measurements")):
        if delta[key]:
            block.append("<h3>" + heading + "</h3>")
            rows = ((row["label"], row["before"], row["after"], row["unit"] or "—") for row in delta[key])
            block.append(_table(("Measurement", "Prior", "Current", "Unit"), rows))
    for key in ("added", "removed", "changed", "unchanged"):
        ids = delta[key]
        if ids:
            block.append(
                "<p><strong>"
                + key.capitalize()
                + " opening references</strong> "
                + ", ".join(escape(item) for item in ids)
                + "</p>"
            )
    if (
        delta["same_kind"]
        and not delta["fields"]
        and not any(delta[k] for k in ("added", "removed", "changed"))
    ):
        block.append("<p>The supplied revisions have the same nominal parameters and opening references.</p>")
    block.append("</section>")
    return "".join(block)


def _pin_page(manifest):
    if "mounting" not in manifest:
        return ""
    item = manifest["mounting"]
    pin = pin_check.mm(item["pin_diameter_mm"])
    gap = item["limiting_diametral_mm"]
    signed = ("+" if gap > 0 else "") + pin_check.mm(gap)
    status = {"interference": "interference", "line_to_line": "line to line", "clearance": "clearance"}[
        item["status"]
    ]
    return (
        '<section class="scope"><h2>Mounting check · Ø' + pin + " mm pin</h2>"
        f"<p><strong>{signed} mm minimum nominal diametral {status}</strong> "
        f"at {item['shared']} shared centers. "
        f"{item['prior_only']} prior only · {item['current_only']} current only.</p>"
        "<p>Smallest shared opening minus pin diameter across both revisions. "
        "Coordinates use the same XY center and axes. Unmatched positions and the center bore are excluded. "
        "Check alignment, tolerances and actual fit separately.</p>"
        '<a href="mounting.csv">Mounting positions and pin differences (CSV)</a></section>\n'
    )


def _verify_mounting(manifest, members, spec, model):
    if manifest["version"] == 1:
        if "mounting.csv" in members:
            raise ValueError()
        return
    prior, item = manifest["prior"], manifest["mounting"]
    if not prior or not prior["delta"]["same_kind"] or type(item) is not dict:
        raise ValueError()
    # A same-family delta carries all previous dimensions that differ. Rebuild
    # them for the pin calculation, never trust a clearance supplied by a ZIP.
    original = dict(spec)
    for row in prior["delta"]["fields"]:
        key = row["key"]
        if key == "kind" or key not in original:
            raise ValueError()
        original[key] = row["before"]
    if revisions.compare(original, spec) != prior["delta"]:
        raise ValueError()
    report = pin_check.assess(original, spec, item["pin_diameter_mm"])
    expected = pin_check.summary(report)
    if json.dumps(expected, sort_keys=True) != json.dumps(item, sort_keys=True):
        raise ValueError()
    if members["mounting.csv"] != pin_check.rows_csv(report, prior, manifest["revision"], model):
        raise ValueError()
    if members["index.html"] != _page(spec, members["preview.png"], revisions.openings(spec), manifest):
        raise ValueError()


def _page(spec, preview, openings, manifest):
    title = TITLES[spec["kind"]]
    if spec["kind"] == "plate" and spec["slot_width"]:
        title = "Slotted plate"
    ideal = schema.expected(spec)
    dimensions = [
        "<dt>Envelope X × Y × Z</dt><dd>" + size_text(ideal["bounds_mm"]) + "</dd>",
        "<dt>Nominal volume</dt><dd>" + f"{ideal['volume_mm3']:,.3f} mm³</dd>",
    ]
    for name, value in spec.items():
        if name in LABELS and value:
            unit = "" if name == "bolt_count" else " mm"
            dimensions.append("<dt>" + escape(LABELS[name]) + "</dt><dd>" + _cell(value) + unit + "</dd>")

    schedule = "<p>This model has no round through openings.</p>"
    if openings:
        rows = (
            (
                o["id"],
                o["label"],
                _display_vector(o["center"]),
                _display_vector(o["axis"]),
                o["diameter"],
                o["depth"],
            )
            for o in openings
        )
        schedule = _table(
            (
                "ID",
                "Opening",
                "Center X, Y, Z (mm)",
                "Outward axis X, Y, Z",
                "Diameter (mm)",
                "Through depth (mm)",
            ),
            rows,
        )
        schedule += '<p class="note">Use the blank inspection CSV to record round opening diameters and their supplied limits.</p>'

    if spec["kind"] == "plate" and spec["slot_width"]:
        schedule += '<p class="note">The capsule slot is described by its length and width above.</p>'

    artifacts = (
        ("model.step", "STEP solid"),
        ("model.stl", "STL mesh"),
        ("model.scad", "OpenSCAD source"),
        ("model.html", "Interactive model"),
        ("parameters.json", "Dimensions JSON"),
        ("report.json", "Model verification report"),
        ("preview.png", "Preview PNG"),
        ("openings.csv", "Nominal opening schedule CSV"),
        ("inspection.csv", "Blank opening inspection CSV"),
        ("manifest.json", "Revision manifest"),
    )
    links = "".join(
        f'<li><a href="{name}">{label}</a></li>'
        for name, label in artifacts
        if name in manifest["members"] or name == "manifest.json"
    )
    model = manifest["model"]
    preview_uri = b64encode(preview).decode("ascii")
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>{escape(title)} · Revision {manifest["revision"]} · Supplier review</title>
<style>{_CSS}</style></head><body><main>
<header><div class="brand">QCAM Create</div><h1>{escape(title)}</h1>
<p>Supplier review · Revision {manifest["revision"]} · Millimetres</p>
<p>Geometry fingerprint <code>{escape(model["file"])}</code> · SHA-256 <code>{model["sha256"]}</code></p></header>
<div class="scope"><strong>{_SCOPE}.</strong> Tolerances, materials, setups, and product and manufacturing
information (PMI) are unspecified. Confirm requirements with the governing documents before quoting or inspection.</div>
{_pin_page(manifest)}<div class="figures"><figure><img alt="Isometric preview of the nominal {escape(title.lower())}" src="data:image/png;base64,{preview_uri}">
<figcaption>Nominal geometry preview</figcaption></figure>
<section><h2>Dimensions</h2><dl>{"".join(dimensions)}</dl></section></div>
<section><h2>Round through openings</h2>
<p class="note">Centers lie on the entry face in model coordinates. The axis is the outward unit vector at that face.</p>{schedule}</section>
{_comparison(manifest["prior"])}
<section><h2>Package files</h2><ul>{links}</ul></section>
</main></body></html>
""".encode("utf-8")


def _archive(files):
    target = BytesIO()
    # Stored entries allow bounded validation without decompression or a runtime compressor dependency.
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_STORED, allowZip64=False) as archive:
        for name in sorted(files):
            entry = zipfile.ZipInfo(name)
            entry.create_system = 3
            entry.external_attr = 0o100600 << 16
            archive.writestr(entry, files[name])
    return target.getvalue()


def build(files, revision, *, prior=None, pin_diameter_mm=None):
    """Build a deterministic review ZIP from a verified desktop generation."""
    if not _revision(revision):
        raise ValueError("Choose a positive supplier review revision.")
    try:
        spec, originals, fingerprints = _part(files)
        model = _geometry(fingerprints)
        previous = None
        if prior is not None:
            if type(prior) is not tuple or len(prior) != 2 or not _revision(prior[0]) or prior[0] >= revision:
                raise ValueError()
            old_spec, _, old_hashes = _part(prior[1])
            previous = {
                "revision": prior[0],
                "model": _geometry(old_hashes),
                "delta": revisions.compare(old_spec, spec),
            }
        openings = revisions.openings(spec)
        members = dict(originals)
        members["openings.csv"] = _openings_csv(openings)
        if openings:
            members["inspection.csv"] = inspection.template(spec, revision, model["sha256"])
        manifest = {
            "format": _FORMAT,
            "version": 1,
            "scope": _SCOPE,
            "revision": revision,
            "model": model,
            "part_sha256": fingerprints,
            "prior": previous,
            "members": {name: _digest(data) for name, data in members.items()},
        }
        if pin_diameter_mm is not None:
            if not previous:
                raise ValueError()
            report = pin_check.assess(old_spec, spec, pin_diameter_mm)
            manifest.update(version=2, mounting=pin_check.summary(report))
            members["mounting.csv"] = pin_check.rows_csv(report, previous, revision, model)
            manifest["members"]["mounting.csv"] = _digest(members["mounting.csv"])
        members["index.html"] = _page(spec, originals["preview.png"], openings, manifest)
        manifest["members"]["index.html"] = _digest(members["index.html"])
        members["manifest.json"] = (
            json.dumps(manifest, ensure_ascii=False, allow_nan=False, indent=2, sort_keys=True) + "\n"
        ).encode("utf-8")
        return _archive(members)
    except (ValueError, KeyError, TypeError, RecursionError):
        raise ValueError("Could not build a review from the verified model revisions.") from None


def _member_limit(name):
    if name in _REQUIRED or name == "model.step":
        return _MAX_ORIGINAL
    if name == "index.html":
        return _MAX_INDEX
    return _MAX_TABLE


def _central_directory(raw):
    if type(raw) is not bytes or not _END.size <= len(raw) <= _MAX_ZIP:
        raise ValueError()
    magic, disk, start_disk, count, total, size, offset, comment = _END.unpack_from(raw, len(raw) - _END.size)
    if (
        magic != b"PK\x05\x06"
        or disk
        or start_disk
        or comment
        or count != total
        or not len(_REQUIRED) + 3 <= total <= len(_REQUIRED) + 6
        or not 0 < size <= 2048
        or offset + size + _END.size != len(raw)
    ):
        raise ValueError()
    return offset, total


def _read_members(raw):
    central_offset, count = _central_directory(raw)
    required = _REQUIRED | {"manifest.json", "index.html", "openings.csv"}
    with zipfile.ZipFile(BytesIO(raw), "r") as archive:
        entries = archive.infolist()
        names = {entry.filename for entry in entries}
        if (
            len(entries) != count
            or len(names) != count
            or not required <= names
            or names - required - {"model.step", "inspection.csv", "mounting.csv"}
        ):
            raise ValueError()
        offset = 0
        for entry in sorted(entries, key=lambda item: item.header_offset):
            name = entry.filename
            name_bytes = name.encode("ascii")
            if (
                entry.header_offset != offset
                or entry.flag_bits
                or entry.extra
                or entry.comment
                or entry.create_system != 3
                or entry.external_attr != 0o100600 << 16
                or entry.orig_filename != name
                or entry.compress_type != zipfile.ZIP_STORED
                or not 0 < entry.file_size <= _member_limit(name)
                or entry.compress_size != entry.file_size
                or offset + _LOCAL.size > central_offset
            ):
                raise ValueError()
            magic, _, flags, method, _, _, crc, compressed, size, length, extra = _LOCAL.unpack_from(
                raw, offset
            )
            if (
                magic != b"PK\x03\x04"
                or flags
                or method != zipfile.ZIP_STORED
                or crc != entry.CRC
                or compressed != size
                or size != entry.file_size
                or length != len(name_bytes)
                or extra
            ):
                raise ValueError()
            offset += _LOCAL.size + length + size
        if offset != central_offset:
            raise ValueError()
        return {entry.filename: archive.read(entry) for entry in entries}


def _validate_prior(prior, revision):
    if prior is None:
        return
    if (
        set(prior) != {"revision", "model", "delta"}
        or not _revision(prior["revision"])
        or prior["revision"] >= revision
    ):
        raise ValueError()
    model, delta = prior["model"], prior["delta"]
    if (
        set(model) != {"file", "sha256"}
        or model["file"] not in {"model.step", "model.stl"}
        or not _is_digest(model["sha256"])
    ):
        raise ValueError()
    if (
        set(delta)
        != {"same_kind", "fields", "checks", "volume_delta_mm3", "added", "removed", "changed", "unchanged"}
        or type(delta["same_kind"]) is not bool
    ):
        raise ValueError()
    for key in ("fields", "checks"):
        if type(delta[key]) is not list or any(
            type(row) is not dict or set(row) != {"key", "label", "before", "after", "unit"}
            for row in delta[key]
        ):
            raise ValueError()
    for key in ("added", "removed", "changed", "unchanged"):
        if type(delta[key]) is not list or any(type(item) is not str for item in delta[key]):
            raise ValueError()


def verify(raw, expected_revision, expected_digest):
    """Check contents and geometry against an independent expectation, without authenticating a sender."""
    if not _revision(expected_revision) or not _is_digest(expected_digest):
        raise ValueError(_STALE_PACKAGE)
    try:
        members = _read_members(raw)
        manifest = _load(members.pop("manifest.json"))
        hashes = {name: _digest(data) for name, data in members.items()}
        originals = {name: hashes[name] for name in hashes if name in _REQUIRED or name == "model.step"}
        model = _geometry(originals)
        keys = {"format", "version", "scope", "revision", "model", "part_sha256", "prior", "members"}
        if manifest["version"] == 2:
            keys.add("mounting")
        if (
            set(manifest) != keys
            or manifest["format"] != _FORMAT
            or type(manifest["version"]) is not int
            or manifest["version"] not in (1, 2)
            or manifest["scope"] != _SCOPE
            or not _revision(manifest["revision"])
            or manifest["model"] != model
            or manifest["part_sha256"] != originals
            or manifest["members"] != hashes
        ):
            raise ValueError()
        _validate_prior(manifest["prior"], manifest["revision"])
        spec = _verified_spec(members, originals)
        _verify_mounting(manifest, members, spec, model)
        openings = revisions.openings(spec)
        worksheet = inspection.template(spec, manifest["revision"], model["sha256"]) if openings else None
        if members["openings.csv"] != _openings_csv(openings) or members.get("inspection.csv") != worksheet:
            raise ValueError()
    except (
        ValueError,
        TypeError,
        KeyError,
        OSError,
        OverflowError,
        EOFError,
        RecursionError,
        NotImplementedError,
        struct.error,
        zipfile.BadZipFile,
    ):
        raise ValueError(_BAD_PACKAGE) from None
    if manifest["revision"] != expected_revision:
        if max(manifest["revision"], expected_revision) <= 9999:
            raise ValueError(
                f"ZIP revision {manifest['revision']:02d} does not match selected revision {expected_revision:02d}."
            )
        raise ValueError(_STALE_PACKAGE)
    if model["sha256"] != expected_digest:
        raise ValueError(_STALE_PACKAGE)
    return manifest

"""Read-only reference previews. No CAM execution, inferred units or archive extraction."""
import io
import hashlib
import json
import math
from pathlib import Path
import re
import struct
import sys
import zipfile
from collections import Counter

if __package__:
    from . import impact
else:
    import impact

LIMIT = 16 * 1024**2
TEXT_LIMIT = 160000
MAX_TRIANGLES = 80000


class Invalid(ValueError):
    pass


def preview(kind, summary, scope, body="", **data):
    if len(body) > TEXT_LIMIT:
        body = body[:TEXT_LIMIT] + "\n\n[Preview truncated]"
    return dict(schema="qcam.reference/1", kind=kind, summary=summary, scope=scope, body=body, **data)


def archive(blob, ext):
    # Keep member names as data. Never resolve them as paths or open nested projects.
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        entries = [m for m in z.infolist() if not m.is_dir()]
        if not 1 <= len(entries) <= 4096:
            raise Invalid("Empty archive or over 4,096 members.")
        if ext == ".tools":
            files = [m for m in entries if m.filename.lower().endswith(".json")]
            if not files and len(entries) == 1:
                files = entries
            if len(files) != 1:
                raise Invalid("Expected one JSON library. Export uncompressed JSON from Fusion.")
            m = files[0]
            if (m.flag_bits & 1 or m.file_size > LIMIT or m.compress_type not in
                    (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)):
                raise Invalid("Use unencrypted stored or deflated JSON up to 16 MiB.")
            with z.open(m) as f:
                raw = f.read(LIMIT + 1)
            if len(raw) != m.file_size or len(raw) > LIMIT:
                raise Invalid("Invalid library size.")
            return library(raw)
        counts = Counter(Path(m.filename).suffix.lower() for m in entries)
        types = [f"{k}    {v}" for k, v in counts.most_common(30) if re.fullmatch(r"\.[a-z0-9]{1,12}", k)]
        return preview("Fusion archive", f"{ext.upper()[1:]}   ·   {len(entries)} archive entries",
                       "Container inventory only. Project identity, geometry and CAM operations are unverified.",
                       "Open the project in Autodesk Fusion\n\n"
                       "1. For geometry, export a single solid as STEP.\n"
                       "2. For tool assignments, run QCAMExport in Scripts and Add-Ins on the active CAM document.\n"
                       "3. Open its JSON with Open file… in QCAM.\n\n"
                       "Embedded file types\n\n" + ("\n".join(types) or "No named extensions"))


def unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise Invalid("Duplicate field in the library.")
    return obj


def finite(n):
    return type(n) in (float, int) and math.isfinite(n)


def holder_info(holder):
    if not isinstance(holder, dict):
        return "Holder unavailable"
    units = holder.get("unit")
    segs = holder.get("segments")
    if not segs:
        return "No holder segments"
    if units not in ("inches", "millimeters") or not isinstance(segs, list) or len(segs) > 128:
        return "Holder units or segments unresolved"
    scale = 25.4 if units == "inches" else 1
    width = height = 0
    for s in segs:
        if not isinstance(s, dict) or not all(finite(s.get(k)) and 0 < s[k]*scale <= 5000
                                              for k in ("height", "lower-diameter", "upper-diameter")):
            return "Invalid holder segment"
        width = max(width, s["lower-diameter"], s["upper-diameter"])
        height += s["height"]
    return f"Holder   Ø{width*scale:.8g} max   ·   {height*scale:.8g} mm total   ·   {len(segs)} segments"


def library(blob):
    doc = json.loads(blob.decode("utf-8-sig"), object_pairs_hook=unique)
    rows = doc.get("data") if isinstance(doc, dict) else None
    if not isinstance(rows, list) or not 1 <= len(rows) <= 5000:
        raise Invalid("Expected a Fusion library with 1–5,000 rows.")
    lines = []
    for i, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            raise Invalid("Invalid library row.")
        post = row.get("post-process")
        num = post.get("number") if isinstance(post, dict) else None
        tag = f"T{int(num)}" if finite(num) and 0 < num < 100000 and int(num) == num else "No tool number"
        name = row.get("type")
        label = name if isinstance(name, str) and re.fullmatch(r"[\w .-]{1,60}", name) else "Unknown tool"
        lines.append(f"Row {i}    {tag}    {label}")
        unit = row.get("unit")
        geo = row.get("geometry")
        if isinstance(geo, dict) and unit in ("inches", "millimeters"):
            k = 25.4 if unit == "inches" else 1
            values = [f"{title} {geo[key]*k:.8g}" if finite(geo.get(key)) and 0 < geo[key]*k <= 5000
                      else f"{title} ?" for key, title in (("DC", "Ø"), ("LCF", "Flute"), ("LB", "Projection"))]
            lines.append("    " + "    ·    ".join(values) + " mm")
        lines.append("    " + holder_info(row if name == "holder" else row.get("holder")))
        lines.append("")
    ops = doc.get("operations") if doc.get("qcam") == 2 else None
    if ops is not None:
        if not isinstance(ops, list) or len(ops) > 10000:
            raise Invalid("Invalid operation list.")
        seen = set()
        info = []
        for op in ops:
            if not isinstance(op, dict) or not all(type(op.get(k)) is int for k in ("id", "setup")):
                raise Invalid("Invalid document operation.")
            key = op["id"]
            linked = op.get("row")
            if key in seen or (linked is not None and (type(linked) is not int or not 1 <= linked <= len(rows))):
                raise Invalid("Ambiguous document operation or invalid tool row.")
            seen.add(key)
            link = f"Row {linked}" if linked is not None else "Unresolved tool"
            state = op.get("state")
            if state not in ("suppressed", "missing path", "invalid path", "path present", "unknown"):
                raise Invalid("Unknown operation state.")
            info.append(f"Setup {op['setup']}    Op {key}    ·    {link}    ·    {state}")
        lines = ["Document operations", *info, "", "Library rows", ""] + lines
    summary = f"{len(rows)} library rows" + (f"   ·   {len(ops)} document operations" if ops is not None else "")
    return preview("Fusion library", summary,
                   "Planned dimensions only. Segment totals are not gauge lengths. No physical identity or motion verified.",
                   "\n".join(lines), library=doc)


def mesh(blob):
    count = struct.unpack_from("<I", blob, 80)[0] if len(blob) >= 84 else 0
    if len(blob) == 84 + 50*count:
        if not 1 <= count <= MAX_TRIANGLES:
            raise Invalid("Use an STL with 1–80,000 triangles.")
        values = [v for t in struct.iter_unpack("<12x9f2x", memoryview(blob)[84:]) for v in t]
        fmt = "Binary"
    else:
        stream = iter(s.strip() for s in io.StringIO(blob.decode("ascii")) if s.strip())
        if next(stream, "").split()[:1] != ["solid"]:
            raise Invalid("Expected binary STL or an ASCII solid.")
        values = []
        for line in stream:
            if line.split()[:1] == ["endsolid"]:
                if next(stream, None) is not None:
                    raise Invalid("Choose an STL with one ASCII solid.")
                break
            if line.split()[:2] != ["facet", "normal"] or next(stream, "").split() != ["outer", "loop"]:
                raise Invalid("Malformed STL facet.")
            for _ in range(3):
                words = next(stream, "").split()
                if len(words) != 4 or words[0] != "vertex":
                    raise Invalid("Malformed STL vertex.")
                values.extend(map(float, words[1:]))
            if next(stream, "") != "endloop" or next(stream, "") != "endfacet" or len(values) > 9*MAX_TRIANGLES:
                raise Invalid("Malformed or oversized ASCII STL.")
        else:
            raise Invalid("Incomplete ASCII STL.")
        fmt = "ASCII"
    if not values or any(not math.isfinite(v) or abs(v) > 1e7 for v in values):
        raise Invalid("Invalid STL coordinates.")
    bounds = [f(values[i::3]) for f in (min, max) for i in range(3)]
    size = [bounds[i+3]-bounds[i] for i in range(3)]
    if sorted(size)[1] < 1e-6:
        raise Invalid("STL has no displayable surface.")
    span = " × ".join(f"{n:.7g}" for n in size)
    return preview("STL mesh", f"{fmt}   ·   {len(values)//9:,} triangles   ·   {span} source units",
                   "Unitless surface preview. Drag to orbit, Shift-drag to pan, scroll to zoom. Use STEP for feature checks.",
                   mesh=dict(vertices=values, triangles=list(range(len(values)//3)), bounds=bounds, faces=[], edges=[]))


def drawing(blob):
    # A planar subset of textual DXF. Ignore blocks and never follow external references.
    if blob.startswith(b"AutoCAD Binary DXF"):
        raise Invalid("Export as ASCII DXF.")
    inp = iter(io.StringIO(blob.decode("latin-1")))
    section = ""
    current = []
    units = "Units unspecified"
    counts = Counter()
    skips = Counter()
    points = []
    want_units = False
    eof = False

    def entity(record):
        kind = record[0][1]
        fields = dict(record[1:])
        def val(code, default=None):
            n = float(fields.get(code, default))
            if not math.isfinite(n) or abs(n) > 1e7:
                raise Invalid("Invalid DXF coordinate.")
            return n
        if (kind not in ("LINE", "ARC", "CIRCLE") or val(67, 0) or val(30, 0) or val(31, 0)
                or val(210, 0) or val(220, 0) or val(230, 1) != 1):
            skips[kind[:32]] += 1
            return
        x, y = val(10), val(20)
        if kind == "LINE":
            points.extend([x, y, val(11), val(21)])
        else:
            radius = val(40)
            if radius <= 0:
                raise Invalid("Invalid DXF radius.")
            start, end = (0, 360) if kind == "CIRCLE" else (val(50), val(51))
            sweep = (end-start) % 360 or 360
            n = math.ceil(sweep/4)
            prev = None
            for j in range(n+1):
                a = math.radians(start + j*sweep/n)
                point = [x+radius*math.cos(a), y+radius*math.sin(a)]
                if prev:
                    points.extend(prev+point)
                prev = point
        counts[kind] += 1
        if len(points) > 400000:
            raise Invalid("DXF preview exceeds 100,000 line segments.")

    for i, code in enumerate(inp):
        if i > 500000:
            raise Invalid("Too many DXF groups.")
        code, value = int(code), next(inp).strip()
        if code == 0:
            if section == "ENTITIES" and current:
                entity(current)
            current = []
            if value == "EOF":
                eof = True
                break
            if value in ("SECTION", "ENDSEC"):
                section = "new" if value == "SECTION" else ""
            elif section == "ENTITIES":
                current = [(code, value)]
        elif section == "new" and code == 2:
            section = value
        elif section == "HEADER":
            if want_units and code == 70:
                units = {"1": "Inches", "4": "Millimetres", "5": "Centimetres", "6": "Metres"}.get(value, units)
            want_units = code == 9 and value == "$INSUNITS"
        elif current:
            current.append((code, value))
    if not eof or not points:
        raise Invalid("No complete planar LINE, ARC or CIRCLE preview. Export a flat ASCII DXF.")
    details = "   ·   ".join(f"{v} {k.lower()}{'s' if v != 1 else ''}" for k, v in counts.items())
    return preview("DXF drawing", f"{units}   ·   {details}",
                   f"Planar outlines only. {sum(skips.values())} unsupported entities omitted. No depth or machining inferred.",
                   lines=points)


def program(blob):
    text = blob.decode("utf-8-sig")
    if not text.strip() or re.search(r"[\x00-\x08\x0b-\x1f]", text.replace("\r", "")):
        raise Invalid("Expected plain UTF-8 program text.")
    if text.count("\n") > 200000 or text.count("\r") > 200000:
        raise Invalid("Program exceeds 200,000 lines.")
    lines = text.splitlines()
    if len(lines) > 200000 or any(len(line) > 4096 for line in lines):
        raise Invalid("Program exceeds 200,000 lines or 4,096 characters per line.")
    return preview("NC source", f"{len(lines):,} lines   ·   Read only",
                   "Source text with review line numbers. No dialect interpretation, execution or motion verification.",
                   "\n".join(f"{i:5}    {line}" for i, line in enumerate(lines[:5000], 1)) +
                   ("\n[Preview stops at line 5,000]" if len(lines) > 5000 else ""))


def sheet(blob):
    try:
        from pypdf import PdfReader
    except ImportError:
        raise Invalid("PDF reader missing. Run scripts/setup_geometry.py --pdf once.")
    if not blob.startswith(b"%PDF"):
        raise Invalid("Expected a PDF document.")
    pdf = PdfReader(io.BytesIO(blob), strict=True)
    if pdf.is_encrypted:
        raise Invalid("Choose an unencrypted setup sheet.")
    total = len(pdf.pages)
    if not 1 <= total <= 1000:
        raise Invalid("Choose a PDF with 1–1,000 pages.")
    pages = []
    for i in range(min(total, 20)):
        text = pdf.pages[i].extract_text().strip()
        pages.append(f"Page {i+1}\n\n" + (text or "[No extractable text on this page]"))
        if sum(map(len, pages)) >= TEXT_LIMIT:
            break
    return preview("PDF text", f"First {len(pages)} of {total} pages   ·   Extracted text",
                   "Check the original sheet. Table order, drawings, scanned pages and tolerances may be missing. No OCR.",
                   "\n\n".join(pages))


def read(source, request=None):
    path = Path(source)
    ext = path.suffix.lower()
    if not path.is_file() or path.stat().st_size > LIMIT:
        raise Invalid("Choose a file up to 16 MiB.")
    with path.open("rb") as f:
        blob = f.read(LIMIT+1)
    if not 0 < len(blob) <= LIMIT:
        raise Invalid("Empty or oversized file.")
    if ext == ".qimpact":
        saved = json.loads(blob.decode("utf-8"), object_pairs_hook=unique)
        if (not isinstance(saved, dict) or saved.get("schema") != impact.SCHEMA
                or not isinstance(saved.get("body"), str) or not isinstance(saved.get("saved"), str)):
            raise Invalid("Invalid historical review.")
        return preview("Historical record", "Practice" if saved.get("practice") else "Operator record",
                       "Historical text only. No link to the current part. Reopen the source to recheck.",
                       saved["saved"] + " UTC\n\n" + saved["body"])
    if ext in (".json", ".tools"):
        result = library(blob) if ext == ".json" else archive(blob, ext)
        digest = hashlib.sha256(blob).hexdigest()
        if request is not None:
            return impact.review(result["library"], request, digest)
        result["digest"] = digest
        return result
    if ext in (".f3d", ".f3z"):
        return archive(blob, ext)
    return {".stl": mesh, ".dxf": drawing, ".nc": program,
            ".gcode": program, ".pdf": sheet}[ext](blob)


if __name__ == "__main__":
    try:
        request = None
        if sys.argv[3:] == ["--impact"]:
            with zipfile.ZipFile(sys.argv[0]) as bundle:
                request = json.loads(bundle.read("request.json"))
        payload = json.dumps(read(sys.argv[1], request), allow_nan=False, separators=(",", ":"))
        if len(payload) > 2*LIMIT:
            raise Invalid("Preview exceeds 32 MiB.")
    except (Invalid, impact.InvalidReview) as exc:
        payload = json.dumps({"error": str(exc)})
    except Exception:
        payload = json.dumps({"error": "Cannot preview this file. Check format, encoding and integrity."})
    with Path(sys.argv[2]).open("x", encoding="ascii") as out:
        out.write(payload)

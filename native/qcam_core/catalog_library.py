"""Offline library snapshots. Only the descriptive allowlist enters a catalog."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import io
import json
import math
from pathlib import Path
import re
import stat
import struct
import zipfile
import zlib

from . import catalog as cat, catalog_csv as inv, setup_project as core

FUSION_VERSIONS = (1, 17, 18, 36)
GUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.I)
CRIB_SIGNATURE = {"slot", "description", "serialno", "tool", "generic", "geometry",
                  "flutes", "toolFamily", "units", "vendor", "product", "idNo", "insNo"}
UNITS = {"millimeters": "mm", "inches": "in", "": "Unknown"}


@dataclass(frozen=True)
class Record:
    number: int
    reference: str = ""
    label: str = ""
    unit: str = ""
    details: cat.Details | None = None
    note: str = ""
    error: str = ""


@dataclass(frozen=True)
class Library:
    path: Path
    sha256: str
    title: str
    rows: tuple[Record, ...]
    fusion: bool

    def review(self, book):
        # A snapshot cannot overwrite a counted, edited or archived inventory item.
        keys = Counter(r.reference.casefold() for r in self.rows if r.reference)
        existing = {e.current.details.reference.casefold(): e for e in book.entries().values()}
        rows = []
        for r in self.rows:
            key = r.reference.casefold()
            prior = existing.get(key)
            if r.error:
                action, reason = "Invalid", r.error
            elif keys[key] > 1:
                action, reason = "Conflict", "Repeated source ID. Check both entries."
            elif prior and prior.archived:
                action, reason = "Conflict", "This reference is archived."
            elif prior and prior.current.details != r.details:
                action, reason = "Conflict", "Reference already has different data. Existing item kept."
            elif prior:
                action, reason = "Unchanged", "Already in this catalog."
            else:
                action, reason = "Add", r.note or "New item."
            rows.append(inv.Row(r.number, action, reason, r.details.name if r.details else "",
                                r.reference, r.details, prior.current if prior else None))
        return inv.Plan(self, inv.Mapping(), book, tuple(rows))


def _unpack(blob):
    """One small, flat member, read in memory. No path is extracted or executed."""
    message = "Choose a .tools archive containing only one unencrypted tools.json."
    # Check directory count and size before constructing ZipInfo objects.
    cat.check(len(blob) >= 22 and blob.startswith(b"PK\x03\x04") and
              blob[-22:-10] == b"PK\x05\x06\x00\x00\x00\x00\x01\x00\x01\x00" and
              blob[-2:] == b"\x00\x00" and int.from_bytes(blob[-10:-6], "little") <= 65536,
              message)
    try:
        with zipfile.ZipFile(io.BytesIO(blob)) as archive:
            entries = archive.infolist()
            cat.check(len(entries) == 1, message)
            entry = entries[0]
            cat.check(entry.orig_filename == "tools.json" and entry.header_offset == 0
                      and not entry.flag_bits & 1
                      and stat.S_IFMT(entry.external_attr >> 16) in (0, stat.S_IFREG)
                      and entry.compress_type in (zipfile.ZIP_DEFLATED, zipfile.ZIP_STORED), message)
            cat.check(0 < entry.file_size <= cat.LIMIT and
                      entry.file_size <= 200 * entry.compress_size, "Expanded library exceeds its limit.")
            data = archive.read(entry)
            cat.check(len(data) == entry.file_size, message)
            return data
    except (zipfile.BadZipFile, NotImplementedError, RuntimeError, EOFError, zlib.error,
            UnicodeError, struct.error, OSError):
        raise cat.CatalogError(message) from None


def _finite(value):
    number = float(value)
    cat.check(math.isfinite(number), "Invalid JSON number.")
    return number


def _text(data, key, limit=160):
    value = data.get(key, "")
    cat.check(isinstance(value, str) and len(value) <= limit and value.isprintable(),
              f"Check the {key} field.")
    return value.strip()


def _record(path, sha, title, number, data, fusion):
    ref = label = unit = note = ""
    try:
        cat.check(isinstance(data, dict), "Expected one record.")
        if fusion:
            guid = _text(data, "guid")
            cat.check(GUID.fullmatch(guid), "Missing or invalid Fusion GUID.")
            ref, label = "Fusion " + guid.lower(), guid
            category = _text(data, "type", 80)
            cat.check(category, "Missing library type.")
            product = _text(data, "product-id")
            quantity = None
        else:
            slot = _text(data, "slot")
            cat.check(re.fullmatch(r"[0-9]{1,9}", slot), "Invalid slot ID.")
            # Slots are local to a crib. A changed file at the same name is a conflict.
            stem = path.stem
            if len(stem) > 38:
                stem = stem[:24] + "-" + core.digest(stem.encode())[:12]
            ref, label = f"Crib {stem} · {slot}", slot
            if "status" in data:
                cat.check(_text(data, "status") == "OK", "Only crib entries marked OK can be added.")
            category = _text(data, "toolFamily")
            product = _text(data, "product")
            quantity = data.get("quantity") or None
        unit = _text(data, "unit" if fusion else "units")
        cat.check(unit in UNITS and (unit or not fusion), "Missing or unsupported library unit.")
        vendor = _text(data, "vendor")
        description = _text(data, "description", 500)
        name = description
        if not name or len(name) > 100:
            cat.check(fusion, "Enter a crib description of up to 100 characters.")
            name = f"{category} · {guid[:8]}"
            note = ("Long description kept in details." if description
                    else "No description. Name uses type and short ID.")
        caption = "GUID" if fusion else "Slot"
        lines = [f"{title}  ·  {path.name}  ·  row {number}",
                 f"{caption} {label}  ·  Library units {unit or 'unknown'}"]
        if category:
            lines.append("Type   " + category)
        if vendor:
            lines.append("Vendor   " + vendor)
        if product:
            lines.append("Product   " + product)
        if description and description != name:
            lines.append(description)
        lines.append("SHA-256 " + sha)
        details = cat.Details(name, ref, "Other", "\n".join(lines), quantity,
                              "pieces" if quantity is not None else None)
        return Record(number, ref, label, UNITS[unit], details, note)
    except cat.CatalogError as exc:
        return Record(number, ref, label, UNITS.get(unit, ""), error=str(exc))


def display_note(details):
    """Separate the recorded input hash for display only. This is an editable note."""
    note, _, sha = details.description.rpartition("\nSHA-256 ")
    if (details.reference.startswith(("Fusion ", "Crib ")) and
            note.startswith(("Fusion v", "G-Wizard crib ")) and re.fullmatch("[0-9a-f]{64}", sha)):
        return note, sha
    return details.description, ""


def read(path):
    """Dispatch only in Catalog. Ordinary CSV and TSV retain their existing mapping flow."""
    path = Path(path).absolute()
    fusion = path.suffix.lower() in (".tools", ".json")
    if fusion:
        raw = core.read_bounded(path, cat.LIMIT)
        sha = core.digest(raw)
        blob = _unpack(raw) if path.suffix.lower() == ".tools" else raw
        try:
            doc = json.loads(blob.decode("utf-8-sig"), object_pairs_hook=core._unique,
                             parse_constant=_finite, parse_float=_finite)
        except (ValueError, RecursionError, OverflowError):
            raise cat.CatalogError("Choose valid UTF-8 Fusion JSON with unique keys.") from None
        cat.check(isinstance(doc, dict) and isinstance(doc.get("data"), list)
                  and type(doc.get("version")) is int, "Expected a Fusion library with data and version.")
        cat.check(doc["version"] in FUSION_VERSIONS, "Unsupported Fusion library version.")
        title = f"Fusion v{doc['version']}"
        data = doc["data"]
        cat.check(0 < len(data) <= cat.MAX_EVENTS, "Choose a library with 1 to 10,000 records.")
        rows = (_record(path, sha, title, i, item, True) for i, item in enumerate(data, 1))
    else:
        csv = inv.read(path)
        if not CRIB_SIGNATURE <= set(csv.headers):
            return csv
        cat.check(not set(csv.flags).difference({"status"}) and
                  not ({"stock", "qty", "on hand", "unit", "uom"} & {h.casefold() for h in csv.headers})
                  and not any(h.casefold() == "quantity" and h != "quantity" for h in csv.headers),
                  "Conflicting crib status, quantity or unit columns.")
        sha, title = csv.sha256, "G-Wizard crib"
        rows = (_record(path, sha, title, i, dict(zip(csv.headers, row)), False)
                if len(row) == len(csv.headers) else Record(i, error="Wrong number of columns.")
                for i, row in enumerate(csv.rows, 2))
    cat.check(path.name.isprintable() and path.name == path.name.strip(),
              "Use a library filename without control characters or outer spaces.")
    return Library(path, sha, title, tuple(rows), fusion)

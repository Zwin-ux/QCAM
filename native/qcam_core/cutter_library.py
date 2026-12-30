"""Nominal cutter envelopes from the original Fusion data, independent of Qt."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field, replace
import json
from pathlib import Path

from qcam_geometry.holder import MAX_SEGMENTS, validate_segments

from . import catalog, catalog_library as fusion, setup_project as core


@dataclass(frozen=True, slots=True)
class Cutter:
    row: int
    guid: str
    label: str
    kind: str
    unit: str  # Cutter source declaration. All dimensions below are millimetres.
    diameter: float | None
    flute: float | None
    reason: str
    segments: tuple[tuple[float, float, float], ...] = ()
    holder_name: str = ""
    holder_issue: str = "No holder declared."
    # LB, OAL, shoulder and assembly gauge lengths do not identify the holder face.
    stickout: float | None = None
    # Display evidence. The normalized label and cutter comparisons keep their existing meaning.
    description: str = field(default="", compare=False, repr=False, kw_only=True)


@dataclass(frozen=True, slots=True)
class CutterLibrary:
    name: str
    sha256: str
    rows: tuple[Cutter, ...]

    @property
    def eligible(self) -> tuple[Cutter, ...]:
        return tuple(row for row in self.rows if not row.reason)


def _dimension(geometry, key, factor):
    if key not in geometry:
        raise ValueError(f"Missing {key}.")
    value = geometry[key]
    if value is None:
        raise ValueError(f"Unknown {key}.")
    if type(value) not in (int, float) or not 0 < value <= 100000 / factor:
        raise ValueError(f"Invalid {key}.")
    return value * factor


def _holder(item):
    """Read only this row's embedded profile, never a similarly named standalone row."""
    holder = item["holder"]
    if holder is None:
        raise ValueError("Unknown holder.")
    if not isinstance(holder, dict) or holder.get("type") != "holder":
        raise ValueError("Invalid holder record.")
    unit = holder.get("unit")
    if unit not in ("inches", "millimeters"):
        raise ValueError("Missing or unsupported holder unit.")
    factor = 25.4 if unit == "inches" else 1.0
    name = fusion._text(holder, "description", 100)
    if "<" in name:
        raise ValueError("Invalid holder description.")
    raw = holder.get("segments")
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_SEGMENTS:
        raise ValueError(f"Expected 1 to {MAX_SEGMENTS} holder segments.")
    segments = []
    for segment in raw:
        if not isinstance(segment, dict):
            raise ValueError("Invalid holder segment.")
        if segment.get("unit", unit) != unit:
            raise ValueError("Conflicting holder segment units.")
        segments.append(tuple(_dimension(segment, key, factor)
                              for key in ("height", "lower-diameter", "upper-diameter")))
    validate_segments(segments)
    return name, tuple(segments)


def _cutter(row, item):
    guid = kind = unit = ""
    label = f"Row {row}"
    diameter = flute = None
    description = reason = ""
    try:
        if not isinstance(item, dict):
            raise ValueError("Expected a Fusion tool record.")
        raw_id = fusion._text(item, "guid")
        if not fusion.GUID.fullmatch(raw_id):
            raise ValueError("Missing or invalid Fusion ID.")
        guid = raw_id.lower()
        kind = fusion._text(item, "type", 80)
        unit = fusion._text(item, "unit")
        description = fusion._text(item, "description", 500)
        if description and len(description) <= 100 and "<" not in description:
            label = description
        elif kind and "<" not in kind:
            label = f"{kind} · {guid[:8]}"
        if item.get("type") != "flat end mill":
            raise ValueError("Only flat end mills are modeled.")
        if item.get("unit") not in ("inches", "millimeters"):
            raise ValueError("Missing or unsupported length unit.")
        factor = 25.4 if unit == "inches" else 1.0
        geometry = item.get("geometry")
        if not isinstance(geometry, dict):
            raise ValueError("Missing or invalid cutter geometry.")
        if "unit" in geometry and geometry["unit"] != unit:
            raise ValueError("Conflicting geometry units.")
        diameter = _dimension(geometry, "DC", factor)
        flute = _dimension(geometry, "LCF", factor)
        # A flat type supplies the nominal profile. Do not infer measured radii.
        for key in ("RE", "TA", "SIG", "tip-length", "tip-offset"):
            if key in geometry and (type(geometry[key]) not in (float, int) or geometry[key] != 0):
                raise ValueError(f"Unsupported flat profile ({key}).")
        if "tip-diameter" in geometry and _dimension(geometry, "tip-diameter", factor) != diameter:
            raise ValueError("Conflicting tip diameter.")
        for key in ("OAL", "LB", "shoulder-length"):
            if key in geometry and _dimension(geometry, key, factor) < flute:
                raise ValueError(f"Flute exceeds {key}.")
    except ValueError as exc:
        reason = str(exc)
    cutter = Cutter(row, guid, label, kind, unit, diameter, flute, reason, description=description)
    if not isinstance(item, dict) or "holder" not in item:
        return cutter
    # Missing or malformed holder data never changes nominal cutter eligibility.
    try:
        name, segments = _holder(item)
        return replace(cutter, segments=segments, holder_name=name, holder_issue="")
    except ValueError as exc:
        return replace(cutter, holder_issue=str(exc))


def _rows(data):
    rows = tuple(_cutter(n, item) for n, item in enumerate(data, 1))
    counts = Counter(r.guid for r in rows if r.guid)
    return tuple(replace(r, reason="Duplicate Fusion ID.") if counts[r.guid] > 1 else r
                 for r in rows)


def load_cutters(path: Path, *, expected_sha256=None) -> CutterLibrary:
    """Read one bounded snapshot. Excluded records remain inspectable by row."""
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix not in (".tools", ".json"):
        raise ValueError("Choose a Fusion .tools or .json library.")
    if not path.name.isprintable() or path.name != path.name.strip():
        raise ValueError("Check the library filename.")
    try:
        raw = core.read_bounded(path, catalog.LIMIT)
    except OSError:
        raise ValueError("Cannot open the Fusion library.") from None
    digest = core.digest(raw)
    if expected_sha256 is not None and (type(expected_sha256) is not str or digest!=expected_sha256):
        raise ValueError("The selected library changed. Check it before reconnecting.")
    # Some Fusion exports use .tools for a plain JSON object. Only route a
    # recognizable object to JSON. All archive restrictions remain in force.
    is_json = raw.removeprefix(b"\xef\xbb\xbf").lstrip().startswith(b"{")
    blob = fusion._unpack(raw) if suffix == ".tools" and not is_json else raw
    try:
        doc = json.loads(blob.decode("utf-8-sig"), object_pairs_hook=core._unique,
                         parse_float=fusion._finite, parse_constant=fusion._finite)
    except (ValueError, RecursionError, OverflowError):
        raise ValueError("Choose valid UTF-8 Fusion JSON with unique keys.") from None
    if not isinstance(doc, dict) or not isinstance(doc.get("data"), list):
        raise ValueError("Expected a Fusion library with a data array.")
    if type(doc.get("version")) is not int or doc["version"] not in (*fusion.FUSION_VERSIONS, 35):
        raise ValueError("Unsupported Fusion library version.")
    if not 0 < len(doc["data"]) <= catalog.MAX_EVENTS:
        raise ValueError("Choose a library with 1 to 10,000 records.")
    return CutterLibrary(path.name, digest, _rows(doc["data"]))

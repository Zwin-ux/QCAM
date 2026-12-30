"""Persistent, re-checkable snapshots of a user-supplied diameter worksheet."""

from decimal import Decimal, localcontext
from hashlib import sha256
import json

from . import inspection


MAX_BYTES = 160 * 1024
_ORDER = ("outside", "missing", "incomplete", "inside")
_BAD = "Choose the original, unchanged QCAM results JSON for this revision."


def millimetres(value):
    if value is None:
        return "—"
    text = format(Decimal(str(value)), "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def deviation(row):
    """Return the signed distance to the breached limit, never to nominal."""
    if row["status"] != "outside":
        return None
    limit = "lower" if row["actual"] < row["lower"] else "upper"
    # Values may span up to 30 decimal places either side of the point.
    with localcontext() as ctx:
        ctx.prec = 64
        return Decimal(str(row["actual"])) - Decimal(str(row[limit]))


def ordered(report):
    """Group by action, preserving the drawing order within each group."""
    return sorted(report["rows"], key=lambda row: _ORDER.index(row["status"]))


def build(sheet, spec, revision, digest):
    report = inspection.review(sheet, spec, revision, digest)
    rows = []
    for row in ordered(report):
        signed = deviation(row)
        rows.append(dict(row, outside_by_mm=millimetres(signed) if signed is not None else None))
    record = {
        "format": "QCAM diameter results",
        "version": 1,
        "revision": revision,
        "model_sha256": digest,
        "units": "mm",
        "scope": "User readings and absolute limits. Negative is below, positive is above. Sender and fit unverified.",
        "counts": {key: report[key] for key in _ORDER},
        "rows": rows,
        "worksheet_sha256": sha256(sheet).hexdigest(),
        "worksheet_utf8": sheet.decode("utf-8"),
    }
    data = (json.dumps(record, indent=2, allow_nan=False, ensure_ascii=False) + "\n").encode("utf-8")
    if len(data) > MAX_BYTES:
        raise ValueError("The results are too large. Keep the original inspection.csv.")
    return data


def reopen(raw, spec, revision, digest):
    """Rebuild all fields before accepting the embedded CSV. This is not a signature."""
    if type(raw) is not bytes or not 0 < len(raw) <= MAX_BYTES:
        raise ValueError(_BAD)
    try:
        data = json.loads(raw.decode("utf-8"))
        if type(data) is not dict or type(data.get("worksheet_utf8")) is not str:
            raise ValueError()
        sheet = data["worksheet_utf8"].encode("utf-8")
    except (ValueError, RecursionError, OverflowError):
        raise ValueError(_BAD) from None
    if raw != build(sheet, spec, revision, digest):
        raise ValueError(_BAD)
    return sheet

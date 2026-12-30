"""Round through-hole CSV evidence bound to one model revision."""

import csv
from decimal import Decimal
import io
import re

import schema
from .revisions import openings


HEADER = (
    "revision",
    "sha256",
    "id",
    "label",
    "nominal_mm",
    "actual_mm",
    "lower_mm",
    "upper_mm",
)
MAX_BYTES = 32 * 1024
_DECIMAL_MM = re.compile(r"(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)")
_DIGEST = re.compile(r"[0-9a-f]{64}")


def _revision_text(revision, sha256):
    if type(revision) is not int or revision < 1:
        raise ValueError("Use a positive revision number.")
    if not isinstance(sha256, str) or not _DIGEST.fullmatch(sha256):
        raise ValueError("The model digest must use 64 lowercase hexadecimal digits.")
    return str(revision)


def template(spec, revision, sha256):
    """Return the UTF-8 CSV worksheet with empty result and limit cells."""
    revision_text = _revision_text(revision, sha256)
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(HEADER)
    for opening in openings(schema.validate(spec)):
        diameter = format(Decimal(str(opening["diameter"])), "f")
        writer.writerow((revision_text, sha256, opening["id"], opening["label"], diameter, "", "", ""))
    return output.getvalue().encode("utf-8")


def _millimetres(cell, field, line):
    if cell == "":
        return None
    if len(cell) > 30 or not _DECIMAL_MM.fullmatch(cell):
        raise ValueError(f"CSV line {line} needs a plain non-negative decimal in {field}.")
    decimal = Decimal(cell)
    value = float(decimal)
    if Decimal(str(value)) != decimal:
        raise ValueError(f"CSV line {line} uses too much precision in {field}.")
    return value


def _measurements(raw, expected, revision_text, sha256):
    if not isinstance(raw, bytes) or not raw:
        raise ValueError("Choose a nonempty inspection CSV.")
    if len(raw) > MAX_BYTES:
        raise ValueError("Inspection CSV must be at most 32 KiB.")
    try:
        source = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ValueError("Save the inspection CSV in UTF-8.") from None

    reader = csv.reader(io.StringIO(source, newline=""), strict=True)
    measurements = {}
    try:
        if next(reader, None) != list(HEADER):
            raise ValueError("Use the column headers from the inspection template.")
        for row in reader:
            line = reader.line_num
            if len(row) != len(HEADER):
                raise ValueError(f"CSV line {line} needs eight cells.")
            rev, digest, feature, label, nominal, actual, lower, upper = row
            if rev != revision_text or digest != sha256:
                raise ValueError(f"CSV line {line} belongs to a different model revision.")
            if feature not in expected:
                raise ValueError(f"CSV line {line} names an unknown round opening.")
            if feature in measurements:
                raise ValueError(f"CSV line {line} repeats a round opening.")
            opening = expected[feature]
            if label != opening["label"]:
                raise ValueError(f"CSV line {line} has a changed opening label.")
            if _millimetres(nominal, "nominal_mm", line) != opening["diameter"]:
                raise ValueError(f"CSV line {line} has a changed nominal diameter.")
            actual = _millimetres(actual, "actual_mm", line)
            lower = _millimetres(lower, "lower_mm", line)
            upper = _millimetres(upper, "upper_mm", line)
            if lower is not None and upper is not None and lower > upper:
                raise ValueError(f"CSV line {line} has a lower limit above its upper limit.")
            measurements[feature] = actual, lower, upper
    except csv.Error:
        raise ValueError("The inspection CSV contains malformed cells.") from None
    return measurements


def review(raw, spec, revision, sha256):
    """Compare entered diameters to inclusive absolute limits in millimetres."""
    revision_text = _revision_text(revision, sha256)
    expected = {opening["id"]: opening for opening in openings(schema.validate(spec))}
    measurements = _measurements(raw, expected, revision_text, sha256)

    rows = []
    result = {"rows": rows, "missing": 0, "incomplete": 0, "inside": 0, "outside": 0}
    for feature, opening in expected.items():
        reading = measurements.get(feature)
        if reading is None:
            status = "missing"
            actual = lower = upper = None
        else:
            actual, lower, upper = reading
            if None in reading:
                status = "incomplete"
            elif lower <= actual <= upper:
                status = "inside"
            else:
                status = "outside"
        rows.append(
            dict(
                id=feature,
                label=opening["label"],
                status=status,
                nominal=opening["diameter"],
                actual=actual,
                lower=lower,
                upper=upper,
            )
        )
        result[status] += 1
    return result

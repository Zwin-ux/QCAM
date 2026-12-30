"""An explicitly attached, reproducible pin check for one pair of revisions."""

import csv
from decimal import Decimal
from io import StringIO
import math

from studio import interface


def mm(value):
    """Keep the full nine-place metric contract, including very small differences."""
    return f"{value:.9f}".rstrip("0").rstrip(".") or "0"


def assess(before, after, diameter):
    if (
        type(diameter) not in (int, float)
        or not 0 < diameter < 10000
        or not math.isfinite(diameter)
        or Decimal(str(diameter)).as_tuple().exponent < -9
    ):
        raise ValueError("Use a positive pin diameter with up to nine decimal places in mm.")
    report = interface.compare(before, after, pin_diameter_mm=diameter)
    if not report["shared"]:
        raise ValueError("A pin check needs a shared mounting center.")
    return report


def summary(report):
    limiting = min((p["pin"] for p in report["shared"]), key=lambda pin: pin["limiting_diametral_mm"])
    return {
        "frame": "center_xy",
        "pin_diameter_mm": report["pin_diameter_mm"],
        "limiting_diametral_mm": limiting["limiting_diametral_mm"],
        "status": limiting["status"],
        "shared": len(report["shared"]),
        "prior_only": len(report["left_only"]),
        "current_only": len(report["right_only"]),
    }


def rows_csv(report, prior, revision, model):
    """Include unmatched positions explicitly. Their clearance fields must stay blank."""
    stream = StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\r\n")
    writer.writerow(
        (
            "prior_revision",
            "current_revision",
            "prior_geometry_sha256",
            "current_geometry_sha256",
            "center_status",
            "center_x_mm",
            "center_y_mm",
            "prior_opening",
            "current_opening",
            "prior_diameter_mm",
            "current_diameter_mm",
            "pin_diameter_mm",
            "prior_diametral_mm",
            "current_diametral_mm",
            "limiting_diametral_mm",
            "nominal_status",
        )
    )
    prefix = (prior["revision"], revision, prior["model"]["sha256"], model["sha256"])

    def write(kind, left=None, right=None, pin=None):
        row = left or right
        values = ("", "", "", "", "")
        if pin:
            values = (
                mm(report["pin_diameter_mm"]),
                mm(pin["left_diametral_mm"]),
                mm(pin["right_diametral_mm"]),
                mm(pin["limiting_diametral_mm"]),
                pin["status"],
            )
        writer.writerow(
            (
                *prefix,
                kind,
                *row["xy_mm"],
                left["id"] if left else "",
                right["id"] if right else "",
                mm(left["diameter_mm"]) if left else "",
                mm(right["diameter_mm"]) if right else "",
                *values,
            )
        )

    for shared in report["shared"]:
        write("shared", shared["left"], shared["right"], shared["pin"])
    for item in report["left_only"]:
        write("prior_only", left=item)
    for item in report["right_only"]:
        write("current_only", right=item)
    return stream.getvalue().encode("ascii")

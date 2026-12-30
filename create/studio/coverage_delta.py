"""Compare two validated N48 nominal studies on the same verified STEP."""

from copy import deepcopy
import math

from . import cutter


_OPENING_GEOMETRY = (
    "feature",
    "feature_key",
    "kind",
    "center_mm",
    "axis",
    "depth_mm",
    "diameter_mm",
    "width_mm",
    "length_mm",
    "radius_mm",
    "nominal_mm3",
)
_STATUS_RANK = {"unresolved": 0, "partial": 1, "full": 2}
_INVALID = "Could not verify both cutter coverage reports."
_STALE = "Choose cutter coverage reports for the same STEP and opening geometry."


def _sources(report):
    if type(report) is not dict or type(report.get("sources_sha256")) is not dict:
        raise ValueError(_INVALID)
    sources = report["sources_sha256"]
    cutter.validate_report(report, sources.get("part"), sources.get("library"))
    return sources


def _coverage(left, right):
    if left["status"] == "unsupported":
        return "unassessed"
    # Status takes precedence. Among partial results, lower nominal remainder
    # means more of the modeled opening is covered.
    before = (_STATUS_RANK[left["status"]], -left["remaining_mm3"])
    after = (_STATUS_RANK[right["status"]], -right["remaining_mm3"])
    if after > before:
        return "gained"
    if after < before:
        return "lost"
    return "unchanged"


def _choice(row):
    # Row indices identify records only inside their own library snapshot.
    return (row["tool_guid"], row.get("slot_sweep"), row.get("pocket_residual"))


def _scoped(row, library_sha256):
    return dict(deepcopy(row), library_sha256=library_sha256)


def compare(left, right, *, step_sha256=None):
    """Return the original ordered openings with two library-scoped results.

    Pass the active independent STEP digest in step_sha256 to reject two
    internally consistent reports for a different part. STEP and geometry
    fingerprints, unclassified-face counts, and ordered opening observations
    must match. Each side retains its native row fields and library_sha256.
    A different reported selection or sweep is visible as choice_changed.
    Unassessed openings carry no coverage gain or loss. Equal reported choices
    leave tool equivalence and physical setup outside the comparison.
    """
    left_source, right_source = _sources(left), _sources(right)
    step = left_source["part"]
    geometry = left_source["geometry"]
    left_library, right_library = left_source["library"], right_source["library"]
    left_features, right_features = left["features"], right["features"]
    if (
        step != right_source["part"]
        or geometry != right_source["geometry"]
        or (step_sha256 is not None and (type(step_sha256) is not str or step != step_sha256))
        or left["unclassified_faces"] != right["unclassified_faces"]
        or len(left_features) != len(right_features)
        or (left_library == right_library and left_features != right_features)
    ):
        raise ValueError(_STALE)

    rows = []
    for previous, current in zip(left_features, right_features):
        if any(previous.get(key) != current.get(key) for key in _OPENING_GEOMETRY):
            raise ValueError(_STALE)
        if previous["status"] == "unsupported" and previous["reason"] != current["reason"]:
            raise ValueError(_STALE)
        rows.append(
            {
                "feature": previous["feature"],
                "feature_key": previous["feature_key"],
                "kind": previous["kind"],
                "left": _scoped(previous, left_library),
                "right": _scoped(current, right_library),
                "coverage": _coverage(previous, current),
                "choice_changed": _choice(previous) != _choice(current),
            }
        )
    return {
        "step_sha256": step,
        "geometry_sha256": geometry,
        "left_library_sha256": left_library,
        "right_library_sha256": right_library,
        "unclassified_faces": left["unclassified_faces"],
        "rows": rows,
    }


def swap(left, right, *, step_sha256, left_library_sha256=None, right_library_sha256=None, pair=None):
    """Return the validated B-vs-A comparison after promoting B to A.

    Treat both reports and any existing pair dict as untrusted. Re-verify both
    reports against the active STEP digest and supplied library digests, confirm
    that the libraries differ, and require an exact match when pair is passed.
    """
    if type(step_sha256) is not str:
        raise ValueError(_STALE)
    current = compare(left, right, step_sha256=step_sha256)
    if left_library_sha256 is not None and (
        type(left_library_sha256) is not str or current["left_library_sha256"] != left_library_sha256
    ):
        raise ValueError(_STALE)
    if right_library_sha256 is not None and (
        type(right_library_sha256) is not str or current["right_library_sha256"] != right_library_sha256
    ):
        raise ValueError(_STALE)
    if current["left_library_sha256"] == current["right_library_sha256"]:
        raise ValueError(_STALE)
    if pair is not None and (type(pair) is not dict or pair != current):
        raise ValueError(_STALE)
    return compare(right, left, step_sha256=step_sha256)


def find_feature(features, selected):
    """Return the matching highlightable feature record, or None if not offered."""
    if type(selected) is not dict:
        return None
    key = selected.get("feature_key")
    number = selected.get("feature")
    if type(key) is not str or type(number) is not int:
        return None
    matches = []
    for record in features:
        if (
            type(record) is dict
            and record.get("feature_key") == key
            and record.get("feature") == number
            and record.get("center_mm") is not None
            and record.get("axis") is not None
            and all(record.get(field) == selected.get(field) for field in _OPENING_GEOMETRY)
        ):
            matches.append(record)
    return matches[0] if len(matches) == 1 else None


def _finite_number(value):
    return type(value) in (int, float) and math.isfinite(value)


def row_differences(item):
    """Return factual coverage, slot-sweep, residual and holder deltas for one row."""
    if type(item) is not dict or type(item.get("left")) is not dict or type(item.get("right")) is not dict:
        raise ValueError(_INVALID)
    left, right = item["left"], item["right"]
    coverage = item.get("coverage")
    left_rem, right_rem = left.get("remaining_mm3"), right.get("remaining_mm3")
    remaining_delta_mm3 = None
    if coverage in ("gained", "lost") and _finite_number(left_rem) and _finite_number(right_rem):
        delta = right_rem - left_rem
        if not math.isclose(delta, 0.0, abs_tol=1e-12):
            remaining_delta_mm3 = delta

    left_sweep, right_sweep = left.get("slot_sweep"), right.get("slot_sweep")
    sweep_change = None
    if (
        type(left_sweep) is dict
        and type(right_sweep) is dict
        and "mode" in left_sweep
        and "mode" in right_sweep
        and left_sweep != right_sweep
    ):
        sweep_change = (left_sweep["mode"], right_sweep["mode"])

    left_res, right_res = left.get("pocket_residual"), right.get("pocket_residual")
    residual_delta = None
    if (
        type(left_res) is dict
        and type(right_res) is dict
        and _finite_number(left_res.get("depth_mm3"))
        and _finite_number(right_res.get("depth_mm3"))
        and _finite_number(left_res.get("corners_mm3"))
        and _finite_number(right_res.get("corners_mm3"))
    ):
        depth_delta = right_res["depth_mm3"] - left_res["depth_mm3"]
        corners_delta = right_res["corners_mm3"] - left_res["corners_mm3"]
        if not (
            math.isclose(depth_delta, 0.0, abs_tol=1e-12) and math.isclose(corners_delta, 0.0, abs_tol=1e-12)
        ):
            residual_delta = {"depth_mm3": depth_delta, "corners_mm3": corners_delta}

    tool_changed = left.get("tool_guid") != right.get("tool_guid")
    left_holder, right_holder = left.get("holder_available"), right.get("holder_available")
    holder_change = None
    if type(left_holder) is bool and type(right_holder) is bool and left_holder != right_holder:
        holder_change = "gained" if right_holder else "lost"

    return {
        "coverage": coverage,
        "remaining_delta_mm3": remaining_delta_mm3,
        "tool_changed": tool_changed,
        "sweep_changed": sweep_change is not None,
        "sweep_change": sweep_change,
        "residual_delta": residual_delta,
        "holder_change": holder_change,
    }


def summary(pair):
    """Return aggregate coverage and sweep counts for a validated comparison dict."""
    if type(pair) is not dict or type(pair.get("rows")) is not list:
        raise ValueError(_INVALID)
    rows = pair["rows"]
    return {
        "total": len(rows),
        "left_full": sum(row["left"]["status"] == "full" for row in rows),
        "right_full": sum(row["right"]["status"] == "full" for row in rows),
        "gained": sum(row["coverage"] == "gained" for row in rows),
        "lost": sum(row["coverage"] == "lost" for row in rows),
        "choice_changed": sum(bool(row["choice_changed"]) for row in rows),
        "sweep_changed": sum(row_differences(row)["sweep_changed"] for row in rows),
        "both_incomplete": sum(
            row["left"]["status"] != "full" and row["right"]["status"] != "full" for row in rows
        ),
    }

"""Review nominal through openings in N48 feature order on a filled outline."""

import math

import schema
from . import cutter, revisions


_SCOPE = "Nominal filled-outline stock. N48 feature order is a review sequence."
_FAMILY = "Choose a flange or a flat plate with openings."
_ALIGNMENT = "The cutter report does not match every drawing opening."
_PLAN = "Use a verified nominal removal plan."
_PROGRESS = "Use progress from zero through the number of measured openings."
_LENGTH_EPS = 1e-6  # Drawing-to-STEP numerical agreement, in mm.
_AXIS_EPS = 1e-8
_MAX_VOLUME = 500.0**3  # The schema envelope in mm³.


def _slot_volume(length, width, depth):
    return ((length - width) * width + math.pi * (width / 2) ** 2) * depth


def _agrees_hole(row, opening, volume):
    return (
        row["kind"] == "Through hole"
        and math.dist(row["center_mm"], opening["center"]) <= _LENGTH_EPS
        and math.dist(row["axis"], opening["axis"]) <= _AXIS_EPS
        and abs(row["diameter_mm"] - opening["diameter"]) <= _LENGTH_EPS
        and abs(row["depth_mm"] - opening["depth"]) <= _LENGTH_EPS
        and math.isclose(row["nominal_mm3"], volume, abs_tol=1e-6, rel_tol=1e-8)
    )


def _agrees_slot(row, opening, volume):
    return (
        row["kind"] == "Through slot"
        and math.dist(row["center_mm"], opening["center"]) <= _LENGTH_EPS
        and math.dist(row["axis"], opening["axis"]) <= _AXIS_EPS
        and abs(row["width_mm"] - opening["width"]) <= _LENGTH_EPS
        and abs(row["length_mm"] - opening["length"]) <= _LENGTH_EPS
        and abs(row["depth_mm"] - opening["depth"]) <= _LENGTH_EPS
        and math.isclose(row["nominal_mm3"], volume, abs_tol=1e-6, rel_tol=1e-8)
    )


def _balanced(total, terms):
    return math.isclose(total, math.fsum(terms), abs_tol=1e-8, rel_tol=1e-12)


def plan(spec, report, *, step_sha256, library_sha256):
    """Bind the ledger to the expected STEP and Fusion library byte digests.

    Only round through-holes and centered horizontal plate through-slots with
    the drawing's +Z entry and dimensions can align. The verified N48 feature
    order determines the review sequence. Each bit is a drawing opening index.
    Full rows become steps and unresolved aligned rows carry their original
    reason in omitted.
    """
    part = schema.validate(spec)
    kind = part["kind"]
    if kind not in ("plate", "flange"):
        raise ValueError(_FAMILY)
    openings = revisions.openings(part)
    geometry = []
    if kind == "plate" and part["slot_width"]:
        depth = part["thickness"]
        slot_opening = {
            "id": "center_slot",
            "label": "Center slot",
            "center": [0.0, 0.0, depth],
            "axis": [0.0, 0.0, 1.0],
            "length": part["slot_length"],
            "width": part["slot_width"],
            "depth": depth,
        }
        geometry.append(
            (0, "slot", slot_opening, _slot_volume(part["slot_length"], part["slot_width"], depth))
        )
    first_bit = 0 if part.get("bore_diameter") else 1
    for bit, opening in enumerate(openings, first_bit):
        geometry.append((bit, "hole", opening, math.pi * (opening["diameter"] / 2) ** 2 * opening["depth"]))
    if not geometry:
        raise ValueError(_FAMILY)

    cutter.validate_report(report, step_sha256, library_sha256)
    rows = report["features"]
    if len(rows) != len(geometry):
        raise ValueError(_ALIGNMENT)

    steps, omitted, used = [], [], set()
    for row in rows:
        # N48 unsupported and partial rows cannot align to nominal through openings.
        if row["kind"] not in ("Through hole", "Through slot") or row["status"] not in (
            "full",
            "unresolved",
        ):
            raise ValueError(_ALIGNMENT)
        matches = [
            item
            for item in geometry
            if (
                _agrees_slot(row, item[2], item[3])
                if item[1] == "slot"
                else _agrees_hole(row, item[2], item[3])
            )
        ]
        if len(matches) != 1 or matches[0][0] in used:
            raise ValueError(_ALIGNMENT)
        bit, shape, opening, volume = matches[0]
        used.add(bit)
        item = {
            "feature": row["feature"],
            "feature_key": row["feature_key"],
            "opening_id": opening["id"],
            "label": opening["label"],
            "bit": bit,
            "center_mm": opening["center"],
            "depth_mm": opening["depth"],
            "status": row["status"],
            "volume_mm3": volume,
            "row": row["row"],
            "tool_guid": row["tool_guid"],
            "reason": row["reason"],
        }
        if shape == "slot":
            item["length_mm"] = opening["length"]
            item["width_mm"] = opening["width"]
            if "slot_sweep" in row:
                item["slot_sweep"] = dict(row["slot_sweep"])
        else:
            item["diameter_mm"] = opening["diameter"]
        (steps if row["status"] == "full" else omitted).append(item)

    finished = schema.expected(part)["volume_mm3"]
    # Recompute the filled profile independently with the openings disabled.
    filled = dict(part, hole_diameter=0.0)
    if kind == "flange":
        filled.update(bore_diameter=0.0, bolt_circle=0.0, bolt_count=0)
    else:
        filled.update(inset_x=0.0, inset_y=0.0, slot_length=0.0, slot_width=0.0)
    blank = schema.expected(filled)["volume_mm3"]
    covered = math.fsum(row["volume_mm3"] for row in steps)
    pending = math.fsum(row["volume_mm3"] for row in omitted)
    if not _balanced(blank, (finished, covered, pending)):
        raise ValueError(_ALIGNMENT)

    return {
        "kind": kind,
        "step_sha256": step_sha256,
        "library_sha256": library_sha256,
        "geometry_sha256": report["sources_sha256"]["geometry"],
        "finished_mm3": finished,
        "blank_mm3": blank,
        "covered_mm3": covered,
        "omitted_mm3": pending,
        "unclassified_faces": report["unclassified_faces"],
        "steps": steps,
        "omitted": omitted,
        "scope": _SCOPE,
    }


def _between(value, low, high):
    return type(value) in (int, float) and low <= value <= high


def _valid_shape(row):
    has_diameter = "diameter_mm" in row
    has_slot = "width_mm" in row or "length_mm" in row
    if has_diameter and not has_slot:
        return _between(row["diameter_mm"], 1, 500)
    if has_slot and not has_diameter:
        width, length = row.get("width_mm"), row.get("length_mm")
        return (
            _between(width, 1, 500)
            and _between(length, 1, 500)
            and length + schema.EPS >= width + 0.5
            and row.get("bit") == 0
        )
    return False


def _frame_data(plan):
    if type(plan) is not dict:
        raise ValueError(_PLAN)
    steps = plan.get("steps")
    finished, blank, covered, omitted = (
        plan.get(key) for key in ("finished_mm3", "blank_mm3", "covered_mm3", "omitted_mm3")
    )
    if (
        type(steps) is not list
        or len(steps) > 17
        or not all(_between(value, 0, _MAX_VOLUME) for value in (finished, blank, covered, omitted))
        or finished <= 0
        or not _balanced(blank, (finished, covered, omitted))
    ):
        raise ValueError(_PLAN)

    mask, volumes = 0, []
    for row in steps:
        if (
            type(row) is not dict
            or row.get("status") != "full"
            or type(row.get("bit")) is not int
            or not 0 <= row["bit"] <= 16
            or not _valid_shape(row)
            or not _between(row.get("volume_mm3"), 1e-12, _MAX_VOLUME)
            or not _between(row.get("depth_mm"), 1, 500)
        ):
            raise ValueError(_PLAN)
        bit = 1 << row["bit"]
        if mask & bit:
            raise ValueError(_PLAN)
        mask |= bit
        volumes.append(row["volume_mm3"])
    if not _balanced(covered, volumes):
        raise ValueError(_PLAN)
    return steps, volumes


def frame(plan, progress):
    """Return completed openings and the depth fraction of the sole active bore.

    Progress is counted in review steps. At an integer there is no active
    bore. The mask includes completed drawing bits only.
    """
    steps, volumes = _frame_data(plan)
    if not _between(progress, 0, len(steps)):
        raise ValueError(_PROGRESS)
    progress = float(progress) or 0.0
    complete = int(progress)
    fraction = progress - complete
    mask = sum(1 << row["bit"] for row in steps[:complete])

    active_bit, depth, partial = None, 0.0, 0.0
    later = volumes[complete:]
    if fraction:
        active = steps[complete]
        active_bit = active["bit"]
        depth = fraction * active["depth_mm"]
        partial = fraction * later[0]
        later[0] *= 1.0 - fraction
    removed = math.fsum((*volumes[:complete], partial))
    excess = math.fsum((*later, plan["omitted_mm3"]))
    remaining = math.fsum((plan["finished_mm3"], excess)) if progress else plan["blank_mm3"]
    return {
        "progress": progress,
        "completed": complete,
        "mask": mask,
        "active_bit": active_bit,
        "fraction": fraction,
        "active_depth_mm": depth,
        "remaining_stock_mm3": remaining,
        "removed_mm3": removed,
        "excess_mm3": excess,
    }

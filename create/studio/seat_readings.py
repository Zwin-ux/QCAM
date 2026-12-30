"""Shared drawing coordinates and text for already verified seat inspections."""

import design_seat
from design_section import differences, witness
from studio import design_inspection


STATUS = {
    "overhead": "Material above pocket",
    "open": "Guarded band clear",
    "unknown": "Seat unresolved",
}
REASONS = {
    "seat_unconfirmed": "The intended floor, wall, cavity or through bore could not be confirmed.",
    "obstruction_unconfirmed": "Material intersected the band, but a point over cavity air was not confirmed.",
    "material_near_seat_rim": "Material near a rim leaves the reading uncertain.",
    "kernel_tolerance_limit": "The solid’s tolerance is too large for this check.",
    "insufficient_resolution": "There is too little room between the guarded boundaries.",
    "unresolved_geometry": "The solid could not be measured reliably.",
    "unsupported_seat": "This feature is outside the seat check.",
    "material_above_cavity": "The two measured points share XY. The higher point is in solid material.",
    "checked_band_clear": "No material was resolved above the cavity inside the guarded band.",
}
TITLES = {"before": "A   Baseline", "after": "B   Revision"}


def number(x):
    return format(x, ".9g") if x else "0"


def area(mm2):
    # Preserve a small nonzero result without implying the last digits are resolved.
    if 0 < mm2 < 1e-6:
        return "< 0.000001 mm²"
    return f"{mm2:.6g} mm²"


def coords(xyz):
    return ", ".join(map(number, xyz))


def step(entry):
    return f"Step {entry['pocket_index'] + 1:02d}"


def summary(row):
    return "   ·   ".join(
        f"{mark}  {step(entry)}" for mark, entry in (("A", row.before), ("B", row.after)) if entry
    )


def opening_label(row):
    """A matched pair at the same history position needs only one step label."""
    if row.before and row.after and step(row.before) == step(row.after):
        return step(row.before)
    return " · ".join(
        "\u00a0".join((mark, *step(entry).split()))
        for mark, entry in (("A", row.before), ("B", row.after))
        if entry
    )


def scope(plans):
    limits = []
    for side, plan in plans.items():
        n = len(design_seat.candidates(plan))
        if n > design_seat.MAX_POCKETS:
            limits.append(f"{TITLES[side][0]} first {design_seat.MAX_POCKETS} of {n}")
    return "Checked seats   ·   " + "   ·   ".join(limits) if limits else ""


def primary(rows):
    """Surface obstructions first, then unknowns. Prefer B at equal priority."""
    score = {"overhead": 0, "unknown": 1, "open": 2}
    options = (
        (score[entry["status"]], side != "after", i, side, entry)
        for i, pair in enumerate(rows)
        for side, entry in pair._asdict().items()
        if side in design_inspection.SIDES and entry is not None
    )
    _, _, index, side, entry = min(options)
    return index, f"{TITLES[side][0]}   {step(entry)}   ·   {STATUS[entry['status']]}", entry["status"]


def opening(side, entry):
    """Summarize the checked STEP band. A baseline obstruction is not a revision warning."""
    if entry is None:
        return "No matching seat", "muted"
    status = entry["status"]
    state = {
        "overhead": "Material above pocket",
        "open": "Clear in checked area",
        "unknown": "Could not verify",
    }[status]
    role = "accent" if status == "open" else "warning"
    return state, role if side == "after" else "muted"


def frame(pair, sections, whole):
    """Return common bounds in signed distance from the seat axis and model Z."""
    us, zs = [], []
    for side in design_inspection.SIDES:
        item = getattr(pair, side)
        if item is None:
            continue
        nominal = item["nominal"]
        inner, outer = nominal["inner_radius_mm"], nominal["outer_radius_mm"]
        us.extend((inner, outer))
        zs.extend((nominal["floor_z_mm"], nominal["mouth_z_mm"]))
        probe = witness(item, pair.center, pair.direction)
        if probe:
            us.append(probe[0])
            zs.extend(probe[1:])
        section = sections[side]
        if whole:
            us.extend((-outer, 0))
            if section:
                for a, b, levels in section["bands"]:
                    us.extend((levels[0], levels[-1]))
                    zs.extend((a, b))
    span = max(max(us) - min(us), max(zs) - min(zs))
    margin = span * (0.055 if whole else 0.27)
    return min(us) - margin, min(zs) - margin, max(us) + margin, max(zs) + margin


def details(side, entry, cut, pair):
    text = [f"{TITLES[side]}   ·   {step(entry)}   ·   {STATUS[entry['status']]}", REASONS[entry["reason"]]]
    n = entry["nominal"]
    text += [
        f"Center XY    {coords(pair.center)} mm",
        f"Positive U direction XY    {coords(pair.direction)}",
        f"Nominal floor Z    {number(n['floor_z_mm'])} mm     ·     Opening Z    {number(n['mouth_z_mm'])} mm",
        f"Through radius    {number(n['inner_radius_mm'])} mm     ·     Pocket radius    {number(n['outer_radius_mm'])} mm",
    ]
    g = entry["guard_mm"]
    if g is not None:
        text.append(f"Guard    {number(g)} mm")
        if entry["status"] != "unknown":
            lo, hi = n["inner_radius_mm"] + g, n["outer_radius_mm"] - g
            text.append(f"Checked radial band    {number(lo)} to {number(hi)} mm")
    overhead = entry["overhead"]
    if overhead is not None:
        text.append(f"Overhead material in band    {number(overhead['volume_mm3'])} mm³")
        if overhead["bounds_mm"]:
            z = overhead["bounds_mm"][2::3]
            text.append(f"Overhead Z bounds    {number(z[0])} to {number(z[1])} mm")
    sample = entry["witness"]
    if sample:
        text += [
            f"Air XYZ    {coords(sample['cavity_xyz_mm'])} mm",
            f"Material XYZ    {coords(sample['material_xyz_mm'])} mm",
        ]
        if witness(entry, pair.center, pair.direction) is None:
            text.append("The measured points lie outside the displayed plane.")
    text += [
        "Section through the full solid    " + (number(cut["area_mm2"]) + " mm²" if cut else "unavailable"),
        f"Design SHA-256    {entry['identity']['plan_sha256']}",
        f"STEP SHA-256    {entry['identity']['step_sha256']}",
    ]
    if cut:
        if cut.get("contacts_mm"):
            text.append("Additional edge contacts at U " + coords(cut["contacts_mm"]) + " mm")
        text += ["", "Full section material intervals (signed U in mm)"]
        for z0, z1, xs in cut["bands"]:
            ranges = "    ".join(f"[{number(a)}, {number(b)}]" for a, b in zip(xs[::2], xs[1::2]))
            text.append(f"Z {number(z0)} to {number(z1)}    {ranges}")
    return "\n".join(text)


def notes(pair, cuts):
    intro = [
        "Seat check on each rebuilt STEP solid",
        "The check uses unpatterned round pockets with one smaller concentric through bore.",
        "A pair shares a unique XY center in the model frame. Matching centers do not establish feature identity.",
        "A clear band applies only between guarded radii. The guard excludes each rim.",
        "The section is a single vertical plane. The 3D check can find overhead elsewhere around the seat.",
        "This check cannot establish fit, cutter access, or a safe setup.",
    ]
    areas = differences(cuts.get("before"), cuts.get("after"))
    if areas:
        intro += [
            "",
            f"Entire section plane    Removed {area(areas[0])}    ·    Added {area(areas[1])}",
        ]
    data = ["\n".join(intro)]
    for side in design_inspection.SIDES:
        entry = getattr(pair, side)
        if entry:
            data.append(details(side, entry, cuts[side], pair))
    return "\n\n".join(data)

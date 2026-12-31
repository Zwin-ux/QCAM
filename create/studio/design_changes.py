"""Summarize canonical manual design histories without inferring feature identity."""

from collections import Counter
from decimal import Context, Decimal, localcontext
from itertools import product
import json
import math
from typing import NamedTuple, Optional

import design_plan


class HeightChoice(NamedTuple):
    """One explicit draft edit, retaining a dimension of the current pocket."""

    name: str
    start: float
    depth: float
    floor: float


class PocketLevels(NamedTuple):
    before: int
    after: int
    feature: str
    headline: str
    rows: tuple[tuple[str, str], ...]
    manual_note: str
    choices: tuple[HeightChoice, ...]


class Change(NamedTuple):
    kind: str
    heading: str
    detail: str
    edit_step: Optional[int] = None
    levels: Optional[PocketLevels] = None


_OPERATIONS = {"pad": "Extrude", "pocket": "Pocket", "through": "Through cut"}
_PROFILES = {"rectangle": "Rectangle", "circle": "Circle", "slot": "Slot", "polygon": "Polygon"}
_PATTERNS = {"single": "Single", "grid": "Grid", "radial": "Circular"}
_FIELDS = (
    ("length", "Overall length", " mm"),
    ("width", "Width", " mm"),
    ("height", "Height", " mm"),
    ("diameter", "Diameter", " mm"),
    ("radius", "Corner radius", " mm"),
    ("x", "X position", " mm"),
    ("y", "Y position", " mm"),
    ("angle", "Angle", "°"),
    ("z", "Start Z", " mm"),
    ("depth", "Depth", " mm"),
)
_PATTERN_FIELDS = (
    ("count", "Instances", ""),
    ("columns", "Columns", ""),
    ("rows", "Rows", ""),
    ("dx", "Pitch X", " mm"),
    ("dy", "Pitch Y", " mm"),
)
_DETAIL_LIMIT = 240


def _number(value):
    if value == int(value):
        return str(int(value))
    return str(value)


def _value(value, unit):
    return "—" if value is None else _number(value) + unit


def _dimensions(before, after, fields):
    for key, label, unit in fields:
        old, new = before.get(key), after.get(key)
        if old != new:
            yield label, old, new, unit


def _values(before, after, fields):
    for label, old, new, unit in _dimensions(before, after, fields):
        yield f"{label} {_value(old, unit)} → {_value(new, unit)}"


def draft_rows(before, after):
    """Compare one validated edit at a known step, before the solid is rebuilt."""

    def values(left, right, fields):
        for label, old, new, unit in _dimensions(left, right, fields):
            # Retain units at the non-empty end when an operation loses a field.
            yield label, f"{_value(old, unit if new is None else '')} → {_value(new, unit)}"

    if before["op"] != after["op"]:
        yield "Operation", f"{_OPERATIONS[before['op']]} → {_OPERATIONS[after['op']]}"
    yield from values(before, after, _FIELDS)
    for description in _vertices(before, after):
        yield "", description
    old, new = before.get("pattern", {}), after.get("pattern", {})
    a, b = old.get("kind", "single"), new.get("kind", "single")
    if a != b:
        yield "Pattern", f"{_PATTERNS[a]} → {_PATTERNS[b]}"
    yield from values(old, new, _PATTERN_FIELDS)


def _label(feature):
    return f"{_OPERATIONS[feature['op']]} · {_PROFILES[feature['shape']]}"


def _step(old, new):
    return f"Step {old + 1:02d}" if old == new else f"Step {old + 1:02d} → {new + 1:02d}"


def _point(point):
    x, y = map(_number, point)
    return f"({x}, {y}) mm"


def _added_vertex(shorter, longer):
    if len(longer) != len(shorter) + 1:
        return None
    i = next((i for i, (a, b) in enumerate(zip(shorter, longer)) if a != b), len(shorter))
    if shorter == longer[:i] + longer[i + 1 :]:
        return i + 1, longer[i]
    return None


def _vertices(before, after):
    old, new = before.get("points"), after.get("points")
    if old == new:
        return
    if old is None or new is None or len(old) != len(new):
        left = len(old) if old else "—"
        right = len(new) if new else "—"
        yield f"Vertices {left} → {right}"
        if old and new:
            added, removed = _added_vertex(old, new), _added_vertex(new, old)
            if added:
                yield f"Added vertex {_point(added[1])} at position {added[0]}"
            elif removed:
                yield f"Removed vertex {_point(removed[1])} from position {removed[0]}"
            else:
                yield "Review vertex positions in the two outlines"
        return
    moved = [(i, a, b) for i, (a, b) in enumerate(zip(old, new), 1) if a != b]
    if any(new == old[i:] + old[:i] for i in range(1, len(old))):
        yield f"First vertex {_point(old[0])} → {_point(new[0])} with the same cyclic outline"
        return
    for i, a, b in moved[:2]:
        yield f"Vertex position {i} {_point(a)} → {_point(b)}"
    if len(moved) > 2:
        yield f"{len(moved) - 2} more vertex positions changed"


def _descriptions(before, after):
    for key, label, names in (("op", "Operation", _OPERATIONS), ("shape", "Profile", _PROFILES)):
        if before[key] != after[key]:
            yield f"{label} {names[before[key]]} → {names[after[key]]}"
    yield from _values(before, after, _FIELDS)
    yield from _vertices(before, after)
    old, new = before.get("pattern", {}), after.get("pattern", {})
    a, b = old.get("kind", "single"), new.get("kind", "single")
    if a != b:
        yield f"Pattern {_PATTERNS[a]} → {_PATTERNS[b]}"
    yield from _values(old, new, _PATTERN_FIELDS)


def _rows(kind, heading, items):
    detail = ""
    for item in items:
        line = f"{detail} · {item}" if detail else item
        if len(line) > _DETAIL_LIMIT:
            yield Change(kind, heading, detail)
            heading, line = heading.removesuffix(" · continued") + " · continued", item
        detail = line
    if detail:
        yield Change(kind, heading, detail)


def _key(feature):
    return json.dumps(feature, ensure_ascii=True, sort_keys=True, separators=(",", ":"))


def _anchors(before, after):
    old, new = list(map(_key, before)), list(map(_key, after))
    old_count, new_count = Counter(old), Counter(new)
    shared = old_count & new_count
    second = {key: j for j, key in enumerate(new)}
    for i, key in enumerate(old):
        if old_count[key] != 1 or new_count[key] != 1:
            continue
        j = second[key]
        left_old, left_new = Counter(old[:i]), Counter(new[:j])
        right_old, right_new = Counter(old[i + 1 :]), Counter(new[j + 1 :])
        # A repeated description crossing this anchor can cause a false delete
        # or insert. Keep it within one ambiguous run when its copies cannot
        # all be accounted for on the same sides of the anchor.
        if all(
            name == key
            or min(left_old[name], left_new[name]) + min(right_old[name], right_new[name]) >= count
            for name, count in shared.items()
        ):
            yield i, j


def _clear_positions(old, new):
    if len(old) == len(new) == 1:
        return True
    a = [(f["op"], f["shape"]) for f in old]
    b = [(f["op"], f["shape"]) for f in new]
    return a == b and len(a) == len(set(a))


def _span(start, end):
    return f"{start + 1:02d}" if start + 1 == end else f"{start + 1:02d}–{end:02d}"


def _align(before, after):
    rows, matches = [], []
    start, end = 0, 0
    for i, j in [*_anchors(before, after), (len(before), len(after))]:
        old, new = before[start:i], after[end:j]
        if old == new:
            pass
        elif not old:
            rows.extend(
                Change("insert", f"Added at step {n + 1:02d}", _label(after[n])) for n in range(end, j)
            )
        elif not new:
            rows.extend(
                Change("delete", f"Removed from step {n + 1:02d}", _label(before[n])) for n in range(start, i)
            )
        elif _clear_positions(old, new):
            for a, b in zip(range(start, i), range(end, j)):
                matches.append((a, b))
                heading = (
                    f"{_step(a, b)} · {_label(before[a])}"
                    if _label(before[a]) == _label(after[b])
                    else _step(a, b)
                )
                rows.extend(_rows("change", heading, _descriptions(before[a], after[b])))
        else:
            heading = f"Baseline steps {_span(start, i)} → current {_span(end, j)}"
            detail = (
                "The same step descriptions appear in a different order."
                if Counter(map(_key, old)) == Counter(map(_key, new))
                else "Step correspondence is ambiguous. Compare the two feature lists."
            )
            rows.append(Change("ambiguous", heading, detail))
        if i < len(before):
            matches.append((i, j))
        start, end = i + 1, j + 1
    return rows, matches


def _overlap(left, right):
    # Ignore roundoff at mere edge contact. Boxes are a candidate test only.
    return any(
        min(c, w) - max(a, u) > 1e-9 and min(d, x) - max(b, v) > 1e-9
        for (a, b, c, d), (u, v, w, x) in product(left, right)
    )


def _top(feature):
    # On canonical millimetre inputs, compare the stated decimal dimensions.
    return Decimal(str(feature["z"])) + Decimal(str(feature["depth"]))


def _concentric(pad, pocket):
    return (
        pad["shape"] == pocket["shape"] == "circle"
        and "pattern" not in pad
        and "pattern" not in pocket
        and pad["x"] == pocket["x"]
        and pad["y"] == pocket["y"]
        and pocket["diameter"] <= pad["diameter"]
    )


def _only_round_pocket(features, pocket):
    """A second pocket on this axis could depend on the original floor."""
    center = (pocket["x"], pocket["y"])
    return (
        sum(
            (copy["x"], copy["y"]) == center
            for step in features
            if step["op"] == "pocket" and step["shape"] == "circle"
            for copy in design_plan.instances(step)
        )
        == 1
    )


def _pad_may_cover_pocket(features, index, top):
    """A taller extrusion, or material added after the pocket, can break an opening."""
    pocket = features[index]
    low = min(Decimal(str(pocket["z"])), top) - Decimal(str(pocket["depth"]))
    ox, oy = pocket["x"], pocket["y"]
    radius = pocket["diameter"] / 2
    for step, feature in enumerate(features):
        if feature["op"] != "pad" or _top(feature) <= (top if step < index else low):
            continue
        # Include tangency. For non-round profiles use a conservative
        # distance to the profile's own box, never the whole pattern.
        if feature["shape"] == "circle":
            limit = radius + feature["diameter"] / 2 + 1e-9
            if any(math.hypot(f["x"] - ox, f["y"] - oy) <= limit for f in design_plan.instances(feature)):
                return True
        else:
            for x0, y0, x1, y1 in design_plan.instance_boxes(feature):
                dx, dy = max(x0 - ox, 0.0, ox - x1), max(y0 - oy, 0.0, oy - y1)
                if math.hypot(dx, dy) <= radius + 1e-9:
                    return True
    return False


def _height_choices(after, index, top, floor):
    """Suggest absolute dimensions only when the complete edited plan is representable."""
    pocket = after[index]
    for title, depth in (("Keep depth", Decimal(str(pocket["depth"]))), ("Keep floor", top - floor)):
        numbers = (top, depth, top - depth)
        if any(Decimal(str(float(n))) != n for n in numbers):
            continue
        choice = HeightChoice(title, *map(float, numbers))
        features = list(after)
        features[index] = dict(pocket, z=choice.start, depth=choice.depth)
        try:
            design_plan.validate(dict(format=design_plan.FORMAT, units="mm", features=features))
        except design_plan.Invalid:
            continue
        yield choice


def _height_pair(a, b):
    return f"Z {_number(b)} mm" if a == b else f"Z {_number(a)} → {_number(b)} mm"


def _pocket_levels(before, after, i, j, left, right, a, b):
    old, new = before[i], after[j]
    prior, current = Decimal(str(old["z"])), Decimal(str(new["z"]))
    first_floor = prior - Decimal(str(old["depth"]))
    floor = current - Decimal(str(new["depth"]))
    # An overlapping bounding box alone never identifies a supporting face.
    boss = left > 0 and right > 0 and _concentric(before[left], old) and _concentric(after[right], new)
    obstructed = boss and _pad_may_cover_pocket(after, j, b)
    boss = boss and not obstructed
    independent = (
        boss
        and all(old[field] == new[field] for field in ("x", "y", "diameter"))
        and _only_round_pocket(before, old)
        and _only_round_pocket(after, new)
    )
    top_label = "Boss top" if boss else f"Extrusion {right + 1:02d} top"
    target = "the boss top" if boss else f"the top of extrusion {right + 1:02d}"
    gap = b - current
    if gap:
        direction = "below" if gap > 0 else "above"
        headline = f"Starts {_number(abs(gap))} mm {direction} {target}"
    else:
        headline = f"Starts at {target}"
    feature = (
        f"Ø{_number(new['diameter'])} mm pocket"
        if new["shape"] == "circle"
        else f"{_PROFILES[new['shape']]} pocket"
    )
    return PocketLevels(
        i,
        j,
        feature,
        headline,
        (
            (top_label, _height_pair(a, b)),
            ("Pocket start", _height_pair(prior, current)),
            ("Pocket floor", _height_pair(first_floor, floor)),
        ),
        "Another extrusion may cover the pocket. Check the start plane." if obstructed else "",
        tuple(_height_choices(after, j, b, floor)) if independent and gap else (),
    )


def _pocket_checks(before, after, matches):
    pads = []
    for i, j in matches:
        old, new = before[i], after[j]
        if old["op"] == new["op"] == "pad":
            pads.append((i, j, _top(old), _top(new)))
        if old["op"] != "pocket" or new["op"] != "pocket":
            continue
        prior, current = Decimal(str(old["z"])), Decimal(str(new["z"]))
        candidates = []
        unchanged_references = []
        level_edited = prior != current or old["depth"] != new["depth"]
        for left, right, a, b in pads:
            first, second = before[left], after[right]
            fixed_start = prior == current == a and a != b
            meets_top = prior != current and current == b and (prior == a or a == b)
            if (
                fixed_start
                and _overlap(design_plan.instance_boxes(first), design_plan.instance_boxes(old))
                and _overlap(design_plan.instance_boxes(second), design_plan.instance_boxes(new))
            ):
                candidates.append((left, right, a, b))
            elif _concentric(first, old) and _concentric(second, new):
                if meets_top:
                    candidates.append((left, right, a, b))
                elif level_edited and all(old[key] == new[key] for key in ("x", "y", "diameter")):
                    if prior == a and a != b:
                        candidates.append((left, right, a, b))
                    elif current != b and first == second and left > 0 and right > 0:
                        unchanged_references.append((left, right, a, b))
        # The immediate baseline after a manual pocket edit already includes
        # the pad change. Use a unique unchanged boss when no level identifies it.
        if not candidates:
            candidates = unchanged_references
        if len(candidates) != 1:
            continue
        left, right, a, b = candidates[0]
        levels = _pocket_levels(before, after, i, j, left, right, a, b)
        pad = _step(left, right)
        top = f"top {_value(a, ' mm')} → {_value(b, ' mm')}" if a != b else f"top {_value(b, ' mm')}"
        start = (
            f"stays at {_value(current, ' mm')}"
            if prior == current
            else f"{_value(prior, ' mm')} → {_value(current, ' mm')}"
        )
        gap = b - current
        if not gap:
            # A nominal height match is informational. It is not a supporting-face test.
            detail = f"{pad} {top}. Pocket start {start}."
            yield Change("level", f"{_step(i, j)} · Nominal levels match", detail, levels=levels)
            continue
        direction = " below" if gap > 0 else " above"
        offset = _value(abs(gap), " mm") + direction + " pad top"
        detail = (
            f"{pad} {top}. Pocket start {start}. Nominal offset {offset}. Check the intended start plane."
        )
        yield Change("check", f"{_step(i, j)} · Pocket start", detail, j, levels)


def _retained_mounts(before, after, matches):
    for i, j in matches:
        old, new = before[i], after[j]
        if old != new or old["op"] != "through" or old["shape"] != "circle" or "pattern" not in old:
            continue
        centers = sorted({(profile["x"], profile["y"]) for profile in design_plan.instances(old)})
        if len(centers) != 4:
            continue
        diameter = _value(old["diameter"], " mm")
        items = [
            f"Diameter {diameter}",
            "Nominal XY",
            *map(_point, centers),
            "Other cuts can alter the openings.",
        ]
        yield from _rows("retained", f"{_step(i, j)} · Unchanged hole dimensions", items)


def summarize(before_plan, after_plan) -> tuple[Change, ...]:
    """Return immutable, ordered rows comparing canonical design_plan inputs.

    Step numbers are positions in the corresponding histories. A check uses
    overlapping profile boxes and prior nominal planes, without a solid model.
    """
    before, after = before_plan["features"], after_plan["features"]
    if before == after:
        return ()
    rows, matches = _align(before, after)
    with localcontext(Context(prec=28)):
        rows.extend(_pocket_checks(before, after, matches))
    rows.extend(_retained_mounts(before, after, matches))
    return tuple(rows)


def export_dimension(selected, other) -> Optional[str]:
    """Name a single nominal edit only when all other history is unchanged."""
    current, alternate = selected["features"], other["features"]
    if len(current) != len(alternate):
        return None
    changed = [(n, a, b) for n, (a, b) in enumerate(zip(current, alternate), 1) if a != b]
    if len(changed) != 1:
        return None
    step, feature, previous = changed[0]
    fields = {key for key in feature.keys() | previous.keys() if feature.get(key) != previous.get(key)}
    for key, name, unit in _FIELDS:
        if fields == {key} and key in feature and key in previous:
            profile = _PROFILES[feature["shape"]]
            label = "length" if key == "length" else name[0].lower() + name[1:]
            if key in ("x", "y"):
                label = name
            value = _value(feature[key], unit).replace("-", "−")
            return f"{profile} {label} {value} · Step {step:02d}"
    return None


def history(plan):
    """Return every nominal dimension and vertex in feature order, including unpaired steps."""
    rows = []
    for i, feature in enumerate(plan["features"], 1):
        values = [name + " " + _value(feature[key], unit) for key, name, unit in _FIELDS if key in feature]
        if "points" in feature:
            values.extend(f"Vertex {n} {_point(p)}" for n, p in enumerate(feature["points"], 1))
        if "pattern" in feature:
            pattern = feature["pattern"]
            values.append(_PATTERNS[pattern["kind"]] + " pattern")
            values.extend(
                name + " " + _value(pattern[key], unit)
                for key, name, unit in _PATTERN_FIELDS
                if key in pattern
            )
        rows.append(f"Step {i:02d}   ·   {_label(feature)}\n" + "   ·   ".join(values))
    return "\n\n".join(rows)

"""One document row, one operator assertion, one projection comparison."""
from decimal import Decimal
import re

SCHEMA = "qcam.impact/1"
FIELDS = ("job", "revision", "assembly", "holder", "reviewer")
MEASUREMENTS = ("observed", "uncertainty", "limit")
STATES = ("suppressed", "missing path", "invalid path", "path present", "unknown")
METHODS = ("Manual", "Presetter", "Practice")


class InvalidReview(ValueError):
    pass


def require(value, reason):
    if not value:
        raise InvalidReview(reason)


def measurement(text):
    require(isinstance(text, str) and re.fullmatch(r"[0-9]{1,4}(?:\.[0-9]{1,4})?", text),
            "Enter millimetres with up to four decimal places.")
    number = Decimal(text)
    require(number <= 5000, "Check the measurement range.")
    return number


def projection(row):
    geo = row.get("geometry")
    unit = row.get("unit")
    if unit not in ("millimeters", "inches") or not isinstance(geo, dict):
        return None
    value = geo.get("LB")
    if type(value) not in (int, float) or not 0 < value <= 5000:
        return None
    mm = Decimal(str(value)) * (Decimal("25.4") if unit == "inches" else 1)
    return mm if Decimal("0.0001") <= mm <= 5000 else None


def mm(value):
    return format(value.normalize(), "f")


def review(doc, facts, digest):
    require(isinstance(doc, dict) and doc.get("qcam") == 2 and isinstance(doc.get("data"), list)
            and isinstance(doc.get("operations"), list) and 1 <= len(doc["operations"]) <= 10000,
            "Use a QCAM document export with operations.")
    require(isinstance(facts, dict) and isinstance(digest, str) and re.fullmatch("[a-f0-9]{64}", digest)
            and digest == facts.get("digest"), "Export changed. Reopen it and confirm the assembly again.")
    index = facts.get("row")
    require(type(index) is int and 1 <= index <= len(doc["data"]), "Select a document row.")
    selected = doc["data"][index-1]
    require(isinstance(selected, dict), "Invalid document row.")
    for field in FIELDS:
        require(isinstance(facts.get(field), str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,31}", facts[field]),
                f"Enter a short {field} code using letters, digits, dots, underscores or dashes.")
    require(facts.get("method") in METHODS, "Record how the projection was measured.")
    require(type(facts.get("confirmed")) is bool, "Check the measurement reference.")
    observed, uncertainty, limit = [measurement(facts.get(key)) for key in MEASUREMENTS]
    require(0 < observed and 0 < uncertainty < observed and limit > 0,
            "Enter a positive projection, smaller positive uncertainty and positive shop limit.")
    planned = projection(selected)
    refs = []
    seen = set()
    for op in doc["operations"]:
        require(isinstance(op, dict) and all(type(op.get(k)) is int and 0 <= op[k] <= 2147483647
                for k in ("id", "setup")) and op["id"] not in seen and op.get("state") in STATES,
                "Duplicate or invalid operation in the export.")
        seen.add(op["id"])
        link = op.get("row")
        require(link is None or type(link) is int and 1 <= link <= len(doc["data"]), "Invalid operation link.")
        group = "unlinked" if link is None else "other" if link != index else (
            "suppressed" if op["state"] == "suppressed" else "linked")
        refs.append(dict(setup=op["setup"], id=op["id"], state=op["state"], group=group))
    refs.sort(key=lambda x: (x["setup"], x["id"]))
    active = [op["id"] for op in refs if op["group"] == "linked"]
    missing = [op["id"] for op in refs if op["group"] == "unlinked"]
    delta = observed - planned if planned is not None else None
    state = "unresolved"
    if not facts["confirmed"]:
        reason = "Confirm the assembly, holder and tip-to-nose reference for every linked use."
    elif delta is None:
        reason = "Planned length below holder or units unavailable."
    elif not active:
        reason = "No active operation links to this row."
    elif abs(delta) - uncertainty > limit:
        state, reason = "changed", "The full measurement interval exceeds the entered shop limit."
    elif abs(delta) + uncertainty <= limit:
        state, reason = "within", "The full measurement interval is within the entered shop limit."
    else:
        reason = "The measurement interval crosses the shop limit. Verify the measurement."
    require(type(doc.get("practice", False)) is bool, "Invalid practice flag.")
    practice = doc.get("practice") is True or facts["method"] == "Practice"
    record = dict(schema=SCHEMA, digest=digest, practice=practice, row=index,
                  inputs={k: facts[k] for k in FIELDS + MEASUREMENTS + ("method", "confirmed")},
                  planned_mm=mm(planned) if planned is not None else None,
                  delta_mm=mm(delta) if delta is not None and facts["confirmed"] else None,
                  state=state, reason=reason, operations=refs,
                  affected=active if state == "changed" else [], unlinked=missing)
    record["body"] = render(record)
    return record


def render(result):
    info = result["inputs"]
    titles = {"changed": "Recheck linked operations", "within": "Within entered limit",
              "unresolved": "Measurement unresolved"}
    lines = [titles[result["state"]] + ("   ·   Incomplete links" if result["unlinked"] else ""),
             f"Job {info['job']}    Rev {info['revision']}    Row {result['row']}",
             f"Assembly {info['assembly']}   ·   Holder {info['holder']}   ·   Reviewer {info['reviewer']}",
             f"{info['method']}   ·   Reference " + ("confirmed" if info["confirmed"] else "unconfirmed"),
             "", f"Planned   {result['planned_mm'] or '?'} mm    Recorded   {info['observed']} ± {info['uncertainty']} mm",
             f"Difference   {result['delta_mm'] or '?'} mm    Shop limit   ±{info['limit']} mm",
             result["reason"], "", "Operation review"]
    if result["unlinked"]:
        lines.append("Some assignments are unknown. This list may be incomplete.")
    labels = {"linked": "Linked", "suppressed": "Suppressed", "other": "Other row", "unlinked": "Unresolved"}
    for op in sorted(result["operations"], key=lambda x: list(labels).index(x["group"])):
        action = "Recheck" if op["group"] == "linked" and result["state"] == "changed" else labels[op["group"]]
        lines.append(f"{action}    ·    Setup {op['setup']}    Op {op['id']}    ·    {op['state']}")
    return "\n".join(lines + ["", "Projection only. Motion unchecked. Confirm the setup and paths in CAM."])

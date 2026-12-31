"""Identify selected ambiguous desktop edits without changing the parser contract."""

import json

import library
import schema
from studio import language, measure


_DIAMETERS = (
    ("diameter", "Outside diameter", "outside diameter"),
    ("bore_diameter", "Center bore diameter", "center bore diameter"),
    ("hole_diameter", "Bolt hole diameter", "bolt hole diameter"),
    ("bolt_circle", "Pitch circle diameter", "pitch circle diameter"),
)
_FEATURES = {
    "plate": (
        ("corner_radius", "rounded corners"),
        ("hole_diameter", "mounting holes"),
        ("slot_width", "slot"),
    ),
    "flange": (("bore_diameter", "center bore"), ("bolt_count", "bolt pattern")),
    "angle": (("hole_diameter", "mounting holes"),),
}


def _number(value):
    return f"{value:.9f}".rstrip("0").rstrip(".")


def _command(fields):
    assignments = " ".join(f"{key}={_number(value)}" for key, value in fields.items())
    return f"set {assignments} units=mm"


def _option(title, fields, prior):
    command = _command(fields)
    try:
        spec = language.parse(command, prior)
    except schema.Invalid:
        return None
    return {"title": title, "command": command}, spec


def _dimension(phrase, current):
    edit = language._EDIT_DELTA.fullmatch(phrase) or language._EDIT.fullmatch(phrase)
    if edit is None or edit["value_unit"] is None:
        return None
    label = edit["label"].lower()
    kind = current["kind"]
    if kind == "flange" and label == "diameter":
        choices = tuple(option for option in _DIAMETERS if current[option[0]])
        if len(choices) < 2:
            return None
        reason = "flange_diameter"
        message = "Which flange diameter should change?"
    elif kind == "plate" and current["slot_width"] and label in {"length", "width"}:
        reason = f"plate_{label}"
        message = f"Change the overall plate {label} or the slot {label}?"
        choices = (
            (label, f"Overall plate {label}", label),
            (f"slot_{label}", f"Slot {label}", f"slot {label}"),
        )
    else:
        return None

    start, end = edit.span("label")
    options = []
    for key, title, explicit in choices:
        try:
            result = language.parse(phrase[:start] + explicit + phrase[end:], current)
        except schema.Invalid:
            continue
        if result[key] == current[key]:
            continue
        value = _number(result[key])
        option = _option(f"{title} to {value} mm", {key: result[key]}, current)
        if option is not None and option[1] == result:
            options.append(option[0])
    if not options:
        message += " None of these dimensions can take the requested value. Enter a different size."
    return {"reason": reason, "message": message, "options": options}


def _specified(phrase):
    if phrase.startswith("{"):
        # The caller invokes this only after the complete JSON request has passed validation.
        return set(json.loads(phrase))
    prefix = language._PREFIX.match(phrase)
    if prefix:
        phrase = phrase[prefix.end() :]
    start = language._STRUCTURED.match(phrase)
    if start is None:
        # Preserve explicit zeros such as square corners or no bore. Edits
        # and example IDs are not new dimensional restatements.
        return set(language._natural_request(phrase))
    if (start.group(1) or "").lower() == "set":
        return None
    return {field["key"].lower() for field in language._FIELD.finditer(phrase, start.end())}


def _omissions(text, phrase, current):
    if library.is_catalog_prompt(phrase) or language._IDENTIFIER.fullmatch(phrase):
        return None
    try:
        replacement = language.parse(text, current)
        specified = _specified(phrase)
    except schema.Invalid:
        return None
    if replacement["kind"] != current["kind"] or specified is None:
        return None
    lost = [
        label
        for field, label in _FEATURES[current["kind"]]
        if field not in specified and current[field] and not replacement[field]
    ]
    if not lost:
        return None

    required, optional = schema.FAMILIES[current["kind"]]
    full = {key: replacement[key] for key in (*required, *optional)}
    patch = {key: value for key, value in full.items() if key in specified}
    options = []
    keep = _option("Apply the supplied dimensions and keep omitted features", patch, current)
    if keep is not None and keep[1] != dict(current, units="mm"):
        options.append(keep[0])
    complete = _option("Replace the design and remove omitted features", full, current)
    if complete is not None and complete[1] == replacement:
        options.append(complete[0])
    message = (
        "A complete replacement would remove " + ", ".join(lost) + ". Choose how to apply these dimensions."
    )
    if keep is None:
        message += " The supplied dimensions cannot keep all omitted features."
    return {"reason": "feature_omission", "message": message, "options": options}


def preflight(text, prior):
    """Return a deterministic choice, or None to continue through normal parsing.

    The prior model must be the active revision. A choice with no valid options
    must not run the original request. Recheck the base before submitting any
    selected command. Explicit structured sets bypass this preflight.
    """
    if prior is None or type(text) is not str or not text.strip() or len(text) > 8192:
        return None
    if not all(char.isprintable() or char == "\n" for char in text):
        return None
    current = schema.validate(prior)
    stripped, question = measure.split_request(text.strip())
    phrase = " ".join(stripped.split())
    phrase = language._POLITE.sub("", phrase.removesuffix(".").rstrip(), count=1)
    start = language._STRUCTURED.match(phrase)
    if start and (start.group(1) or "").lower() == "set":
        return None
    choice = _dimension(phrase, current) or _omissions(stripped, phrase, current)
    if choice and question is not None:
        checked = []
        for option in choice["options"]:
            command = option["command"] + ", " + question
            if len(command) > 1300:
                raise schema.Invalid("Shorten the question or send it separately after the edit.")
            try:
                measure.checked_answer(question, language.parse(option["command"], current))
            except schema.Invalid:
                continue
            checked.append(dict(option, command=command))
        if len(checked) != len(choice["options"]):
            choice["message"] += (
                " Only choices that can answer the measurement are shown."
                if checked
                else " The measurement is unavailable for these choices. Change the request."
            )
        choice["options"] = checked
    return choice

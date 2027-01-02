"""Parse complete local model requests without executing user text."""

from fractions import Fraction
import json
import re

import library
import schema


_NUMBER = r"(?:[0-9]{1,4}(?:\.[0-9]{1,9})?|\.[0-9]{1,9})"
_FRACTION = r"(?:(?:[0-9]{1,4}\s+)?[0-9]{1,4}\s*/\s*[0-9]{1,4})"
_DIMENSION_NUMBER = rf"(?:{_FRACTION}|{_NUMBER})"
_UNIT = r'(?:mm|millimet(?:re|er)s?|in(?:ch(?:es)?)?|["″])'
_GAP = r"\s*[×x]\s*"
_DIA = r"(?:[ø⌀]\s*)?"
_SEPARATOR = r"(?:\s*,\s*(?:and\s+)?|\s+and\s+)"
_CORRECTION = "Name one part and give its dimensions, or try Build F07."


class Unrecognized(schema.Invalid):
    """The request has no supported local grammar, distinct from invalid dimensions."""


def _dim(name):
    return rf"(?P<{name}>{_DIMENSION_NUMBER})(?:\s*(?P<{name}_unit>{_UNIT}))?"


def _match(pattern):
    return re.compile(pattern, re.IGNORECASE)


def _head(pattern):
    return _match(pattern + r"(?:\s*,?\s+with\s+(?P<features>.+))?")


_L, _W, _H, _T = (_dim(key) for key in ("length", "width", "height", "thickness"))
_D, _B, _P, _H_D = (_DIA + _dim(key) for key in ("diameter", "bore_diameter", "bolt_circle", "hole_diameter"))
_R = _dim("corner_radius")
_SX, _SY = (_dim(key) for key in ("slot_length", "slot_width"))
_IX, _IY = (_dim(key) for key in ("inset_x", "inset_y"))
_N = r"(?P<bolt_count>[0-9]{1,2})"
_THICK = r"\s*,?\s+(?:and\s+)?" + _T + r"\s+thick"
_PLATE = r"(?:rectangular\s+)?plate"
_ANGLE = r"(?:angle|(?:l[ -])?bracket)"
_OUTER_DIAMETER = r"(?:(?:outer\s+|outside\s+)?diameter|od)"
_STOCK = {
    "plate": (
        _head(_GAP.join((_L, _W, _T)) + r"\s+" + _PLATE),
        _head(_PLATE + r"\s+" + _GAP.join((_L, _W, _T))),
        _head(_L + _GAP + _W + r"\s+" + _PLATE + _THICK),
        _head(_PLATE + r"\s+" + _L + _GAP + _W + _THICK),
    ),
    "flange": (
        _head(r"(?:circular\s+)?flange\s*,?\s+" + _D + rf"(?:\s+{_OUTER_DIAMETER}|\s+outside)?" + _THICK),
        _head(r"flange\s*,?\s+" + _OUTER_DIAMETER + r"\s+(?:of\s+)?" + _D + _THICK),
        _head(_D + r"(?:\s+diameter)?\s+flange" + _THICK),
    ),
    "angle": (
        _head(_GAP.join((_L, _W, _H)) + r"\s+" + _ANGLE + _THICK),
        _head(_GAP.join((_L, _W, _H, _T)) + r"\s+" + _ANGLE),
        _head(_ANGLE + r"\s+" + _GAP.join((_L, _W, _H, _T))),
        _head(_ANGLE + r"\s+" + _GAP.join((_L, _W, _H)) + _THICK),
    ),
}


_PATTERN_END = (
    r"\s+on\s+(?:a\s+)?" + _P + r"\s+(?:bolt\s+circle|pitch\s+circle|pcd)(?:\s+starting\s+at\s+\+x)?"
)
_FEATURES = {
    "plate": (
        (_match(r"r\s*" + _R + r"\s+(?:outer\s+)?corners"), {}),
        (_match(r"square\s+corners"), {"corner_radius": 0}),
        (
            _match(
                r"(?:a\s+)?(?:centered\s+)?"
                + _SX
                + _GAP
                + _SY
                + r"\s+(?:centered\s+)?(?:through\s+)?slot(?:\s+along\s+x)?"
            ),
            {},
        ),
        (
            _match(
                r"(?:four|4)\s+"
                + _H_D
                + r"\s+(?:through\s+)?holes\s+inset\s+"
                + _IX
                + r"\s+on\s+x\s+and\s+"
                + _IY
                + r"\s+on\s+y"
            ),
            {},
        ),
    ),
    "flange": (
        (_match(r"(?:a\s+)?(?:centered\s+)?" + _B + r"\s+(?:through\s+)?bore"), {}),
        (_match(r"no\s+bore"), {"bore_diameter": 0}),
        (_match(_N + r"\s+(?:evenly\s+spaced\s+)?(?:through\s+)?holes\s+" + _H_D + _PATTERN_END), {}),
        (_match(_N + r"\s+(?:evenly\s+spaced\s+)?" + _H_D + r"\s+(?:through\s+)?holes" + _PATTERN_END), {}),
    ),
    "angle": (
        (
            _match(
                r"(?:two|2)\s+"
                + _H_D
                + r"\s+(?:through\s+)?holes\s+per\s+leg\s+inset\s+"
                + _IX
                + r"\s+on\s+x"
            ),
            {},
        ),
    ),
}
_JOIN = _match(_SEPARATOR)
_POLITE = _match(r"^please\s+")
_PREFIX = _match(r"^(?:make|build|create)\s+(?:(?:a|an)\s+)?")
_IDENTIFIER = _match(r"(?:please\s+)?(?:(?:make|build|create)\s+)?(?:example\s+)?([pfa][0-9]{2})")
_STRUCTURED = _match(
    r"(?:(plate|flange|angle|l[ -]bracket|bracket|set)\s*,?\s+(?=[a-z_]+\s*=))?(?=[a-z_]+\s*=)"
)
_FIELD = _match(rf"(?P<key>[a-z_]+)\s*=\s*(?P<value>{_NUMBER}|[a-z]+)(?=\s|,|$)")
_FIELD_SEPARATOR = _match(r"(?:\s*,\s*|\s+)")
_FIELD_ALIASES = {key.replace("_", " "): key for key in schema.FIELDS}
_FIELD_ALIASES.update(
    {
        "bore": "bore_diameter",
        "center bore": "bore_diameter",
        "centre bore": "bore_diameter",
        "central bore": "bore_diameter",
        "center bore diameter": "bore_diameter",
        "centre bore diameter": "bore_diameter",
        "central bore diameter": "bore_diameter",
        "outer diameter": "diameter",
        "outside diameter": "diameter",
        "od": "diameter",
        "bolt circle diameter": "bolt_circle",
        "pitch circle": "bolt_circle",
        "pitch circle diameter": "bolt_circle",
        "pcd": "bolt_circle",
        "holes on circle": "bolt_count",
        "hole count": "bolt_count",
        "bolt hole count": "bolt_count",
        "bolt hole diameter": "hole_diameter",
        "mounting hole diameter": "hole_diameter",
        "bolt holes": "hole_diameter",
        "mounting holes": "hole_diameter",
        "outer corner radius": "corner_radius",
        "outside corner radius": "corner_radius",
        "x inset": "inset_x",
        "y inset": "inset_y",
    }
)
_FIELD_LABELS = "|".join(re.escape(label) for label in sorted(_FIELD_ALIASES, key=len, reverse=True))
_DIAMETER_FIELDS = {"diameter", "bore_diameter", "bolt_circle", "hole_diameter"}
_DELTA_UP = ("increase", "enlarge", "widen", "extend")
_DELTA_DOWN = ("decrease", "reduce", "shrink", "narrow", "shorten")
_EDIT = _match(
    rf"(?:make|set|change)\s+(?:the\s+)?(?P<label>{_FIELD_LABELS})\s+(?:to\s+)?"
    r"(?P<mark>[ø⌀r])?\s*" + _dim("value") + r"(?P<diameter_wording>\s+in\s+diameter)?"
)
_EDIT_DELTA = _match(
    rf"(?P<verb>{'|'.join(_DELTA_UP + _DELTA_DOWN)})\s+(?:the\s+)?"
    rf"(?P<label>{_FIELD_LABELS})\s+by\s+" + _dim("value")
)
_KEEP_MOUNTS = (
    r"(?:\s*(?:,\s*(?:and\s+)?|\s+(?:and|while)\s+)"
    r"(?P<keep>keep(?:ing)?\s+(?:the\s+)?(?:existing\s+)?(?:(?:four|4)\s+)?mounting\s+holes))?"
)
_SLOT_SIZE = _match(
    r"(?:make|set|change|resize)\s+(?:the\s+)?(?:centered\s+)?(?:through\s+)?slot\s+(?:to\s+)?"
    + _SX
    + _GAP
    + _SY
    + _KEEP_MOUNTS
)
_SLOT_AXES = _match(
    r"(?:make|set|change)\s+(?:the\s+)?slot\s+length\s+(?:to\s+)?"
    + _SX
    + r"\s+and\s+(?:(?:its|the\s+slot|slot)\s+)?width\s+(?:to\s+)?"
    + _SY
    + _KEEP_MOUNTS
)
_EDIT_THICK = _match(r"(?:make|set)\s+it\s+(?:to\s+)?" + _T + r"\s+thick")
_EDIT_COUNT = _match(r"use\s+" + _N + r"\s+(?:bolt\s+)?holes")
_NO_HOLES = _match(r"use\s+no\s+(?P<target>(?:(?:bolt|mounting)\s+)?holes)")
_REMOVE = _match(
    r"(?:remove|omit|delete)\s+(?:the\s+)?"
    r"(?P<target>"
    r"(?:(?:center|centre|central)\s+)?(?:through\s+)?bore"
    r"|(?:(?:centered|centred)\s+)?(?:through\s+)?slot"
    r"|(?:bolt\s+pattern|bolt\s+circle|(?:bolt|mounting)\s+holes|holes)"
    r"|(?:(?:outer|outside)\s+)?corner\s+radi(?:us|i)"
    r")"
)
_SQUARE_CORNERS = _match(
    r"(?:(?:make|set)\s+(?:the\s+)?(?:outer\s+)?corners\s+square|use\s+square\s+corners)"
)


def _unit(name):
    if not _match(_UNIT).fullmatch(name):
        raise schema.Invalid("Use mm or in for dimensions.")
    return "mm" if name.lower().startswith("m") else "in"


def _finish(request):
    return dict(schema.validate(request), units="mm")


def _merge(change, units, prior):
    if prior is None:
        raise schema.Invalid("Build a part before changing its dimensions.")
    current = schema.validate(prior)
    if not change or not change.keys() <= current.keys() - {"kind"}:
        raise schema.Invalid("Name a dimension on the current part.")
    scale = 25.4 if units == "in" else 1
    for key, value in change.items():
        current[key] = value if key == "bolt_count" else value * scale
    return _finish(current)


def _number(key, value):
    pattern = r"[0-9]{1,2}" if key == "bolt_count" else _DIMENSION_NUMBER
    if not re.fullmatch(pattern, value):
        raise schema.Invalid("Use explicit numbers and a whole hole count.")
    if key == "bolt_count":
        return int(value)
    return float(_exact_amount(value))


def _add(values, new):
    if values.keys() & new.keys():
        raise schema.Invalid("Give each dimension once.")
    values.update(new)


def _collect(match, values, units):
    for key, value in match.groupdict().items():
        if value is None:
            continue
        if key.endswith("_unit"):
            units.add(_unit(value))
        elif key in schema.FIELDS:
            _add(values, {key: _number(key, value)})


def _one_unit(units):
    if len(units) != 1:
        raise schema.Invalid("Give dimensions in one unit, mm or in.")
    return next(iter(units))


def _edit_dimensions(edit, prior):
    key = _FIELD_ALIASES[edit["label"].lower()]
    unit = edit["value_unit"]
    mark = (edit["mark"] or "").lower()
    diameter_wording = edit["diameter_wording"]
    if (mark in ("ø", "⌀") or diameter_wording) and key not in _DIAMETER_FIELDS:
        raise schema.Invalid("Use diameter notation for a diameter field.")
    if mark == "r" and (key != "corner_radius" or diameter_wording):
        raise schema.Invalid("Use R for the corner radius.")
    if key == "bolt_count":
        if unit:
            raise schema.Invalid("Give the hole count as a whole number.")
        return _merge({key: _number(key, edit["value"])}, "mm", prior)
    if unit is None:
        raise schema.Invalid("Give the new dimension in mm or in.")
    return _merge({key: _number(key, edit["value"])}, _unit(unit), prior)


def _exact_amount(value):
    if not re.fullmatch(_DIMENSION_NUMBER, value):
        raise schema.Invalid("Use explicit numbers and a whole hole count.")
    if "/" not in value:
        return Fraction(value)
    dividend, divisor = value.split("/")
    parts = dividend.split()
    numerator, denominator = int(parts[-1]), int(divisor)
    if denominator == 0 or len(parts) == 2 and numerator >= denominator:
        raise schema.Invalid("Use a valid fraction, such as 3/8 in or 1 1/2 in.")
    whole = int(parts[0]) if len(parts) == 2 else 0
    return Fraction(whole * denominator + numerator, denominator)


def _edit_delta(edit, prior):
    if prior is None:
        raise schema.Invalid("Build a part before changing its dimensions.")
    current = schema.validate(prior)
    key = _FIELD_ALIASES[edit["label"].lower()]
    if key not in current:
        raise schema.Invalid("Name a dimension on the current part.")
    sign = 1 if edit["verb"].lower() in _DELTA_UP else -1
    unit = edit["value_unit"]
    if key == "bolt_count":
        if unit:
            raise schema.Invalid("Give the hole count change as a whole number.")
        step = _number(key, edit["value"])
        if step <= 0:
            raise schema.Invalid("Give a positive change amount.")
        if not current[key]:
            raise schema.Invalid("The current flange has no bolt pattern to adjust.")
        updated = current[key] + sign * step
        if updated < 3:
            raise schema.Invalid("Keep 3 to 16 bolt holes, or remove the bolt pattern explicitly.")
        return _merge({key: updated}, "mm", current)
    if unit is None:
        raise schema.Invalid("Give the change amount in mm or in.")
    amount = _exact_amount(edit["value"])
    if amount <= 0:
        raise schema.Invalid("Give a positive change amount.")
    if not current[key]:
        raise schema.Invalid("That feature is absent on the current part. Set an explicit size instead.")
    scale = Fraction(127, 5) if _unit(unit) == "in" else Fraction(1)
    updated = Fraction(str(current[key])) + sign * amount * scale
    if updated <= 0:
        raise schema.Invalid("The resulting dimension must stay positive, or remove the feature explicitly.")
    result = _merge({key: float(updated)}, "mm", current)
    if result[key] == current[key]:
        raise schema.Invalid("The change is smaller than the supported metric precision.")
    return result


def _remove_feature(target, prior):
    if prior is None:
        raise schema.Invalid("Build a part before changing its dimensions.")
    current = schema.validate(prior)
    kind = current["kind"]
    name = target.lower()
    if "bore" in name:
        keys = ("bore_diameter",)
    elif "slot" in name:
        keys = ("slot_length", "slot_width")
    elif "corner" in name:
        keys = ("corner_radius",)
    elif kind == "flange":
        if name == "holes" and current["bore_diameter"]:
            raise schema.Invalid("Name the bolt pattern or the center bore to remove it.")
        keys = ("bolt_count", "bolt_circle", "hole_diameter")
    elif "bolt" in name:
        raise schema.Invalid("Name a feature on the current part.")
    elif kind == "plate":
        keys = ("hole_diameter", "inset_x", "inset_y")
    else:
        keys = ("hole_diameter", "inset_x")
    if not current.get(keys[0]):
        raise schema.Invalid("The current part has no such feature to remove.")
    return _merge(dict.fromkeys(keys, 0), "mm", current)


def _natural_features(kind, tail, values, units):
    while tail:
        for pattern, fixed in _FEATURES[kind]:
            match = pattern.match(tail)
            if match and (match.end() == len(tail) or _JOIN.match(tail, match.end())):
                break
        else:
            raise schema.Invalid("State supported features with sizes and insets.")
        _add(values, fixed)
        _collect(match, values, units)
        if match.end() == len(tail):
            return
        tail = tail[_JOIN.match(tail, match.end()).end() :]
        if not tail:
            raise schema.Invalid("Finish the feature after the separator.")


def _structured(text, start, prior):
    kind = (start.group(1) or "").lower()
    fields = text[start.end() :]
    values = {}
    while fields:
        match = _FIELD.match(fields)
        if not match:
            raise schema.Invalid("Write fields as name=value, with units=mm or units=in.")
        key = match["key"].lower()
        value = match["value"].lower()
        if key not in schema.FIELDS and key not in {"kind", "units"}:
            raise schema.Invalid("Use only supported parameter names.")
        _add(values, {key: value if key in ("kind", "units") else _number(key, value)})
        if match.end() == len(fields):
            break
        join = _FIELD_SEPARATOR.match(fields, match.end())
        if not join or join.end() == len(fields):
            raise schema.Invalid("Separate each name=value field with a space or comma.")
        fields = fields[join.end() :]

    units = values.pop("units", None)
    if units is None and values.keys() - {"kind", "bolt_count"}:
        raise schema.Invalid("Include units=mm or units=in.")
    units = _unit(units) if units else "mm"
    if kind == "set":
        return _merge(values, units, prior)
    if kind:
        _add(values, {"kind": "angle" if "bracket" in kind else kind})
    return _finish(dict(values, units=units))


def part_file(raw):
    """Read only a complete, explicit millimetre parameter set from a .qpart."""
    spec = schema.parse(raw)
    fields = json.loads(raw)
    if fields.get("units") != "mm" or fields.keys() != spec.keys() | {"units"}:
        raise schema.Invalid("Choose a complete Create part in millimetres.")
    return dict(spec, units="mm")


def parse(text, prior=None):
    """Return a fresh, validated millimetre parameter dictionary."""
    if type(text) is not str or not text.strip() or len(text) > 8192:
        raise schema.Invalid("Give one model request under 8 KiB.")
    phrase = text.strip()
    if phrase.startswith("{"):
        result = schema.parse(phrase)
        if "units" not in json.loads(phrase):
            raise schema.Invalid("Include a units field with mm or in.")
        return dict(result, units="mm")

    phrase = " ".join(phrase.split())
    identifier = _IDENTIFIER.fullmatch(phrase.removesuffix("."))
    if phrase.startswith(library.BETA_PREFIX):
        phrase = library.PROMPT_PREFIX + phrase.removeprefix(library.BETA_PREFIX)
    if identifier or library.is_catalog_prompt(phrase):
        for record in library.examples():
            if (identifier and record["id"] == identifier[1].upper()) or record["build"] == phrase:
                return _finish(library.starter(record))
        if identifier:
            raise schema.Invalid("Use an example ID such as P08, F07 or A17.")
        raise schema.Invalid("Paste the complete build request or state explicit dimensions.")

    phrase = _POLITE.sub("", phrase.removesuffix(".").rstrip(), count=1)
    slot = _SLOT_SIZE.fullmatch(phrase) or _SLOT_AXES.fullmatch(phrase)
    if slot:
        if prior is None:
            raise schema.Invalid("Build a plate before changing its slot.")
        current = schema.validate(prior)
        if current["kind"] != "plate":
            raise schema.Invalid("The current part is not a plate with a supported slot.")
        if slot["keep"] and not current["hole_diameter"]:
            raise schema.Invalid("The current plate has no mounting holes to keep.")
        values, units = {}, set()
        _collect(slot, values, units)
        return _merge(values, _one_unit(units), current)
    edit = _EDIT.fullmatch(phrase)
    if edit:
        return _edit_dimensions(edit, prior)
    edit = _EDIT_DELTA.fullmatch(phrase)
    if edit:
        return _edit_delta(edit, prior)
    edit = _EDIT_THICK.fullmatch(phrase)
    if edit:
        values, units = {}, set()
        _collect(edit, values, units)
        return _merge(values, _one_unit(units), prior)
    edit = _EDIT_COUNT.fullmatch(phrase)
    if edit:
        count = _number("bolt_count", edit["bolt_count"])
        if count == 0:
            return _remove_feature("bolt holes", prior)
        return _merge({"bolt_count": count}, "mm", prior)
    edit = _NO_HOLES.fullmatch(phrase)
    if edit:
        return _remove_feature(edit["target"], prior)
    edit = _REMOVE.fullmatch(phrase)
    if edit:
        return _remove_feature(edit["target"], prior)
    if _SQUARE_CORNERS.fullmatch(phrase):
        return _remove_feature("corner radius", prior)

    prefix = _PREFIX.match(phrase)
    if prefix:
        phrase = phrase[prefix.end() :]
    structured = _STRUCTURED.match(phrase)
    if structured:
        if prefix and (structured.group(1) or "").lower() == "set":
            raise schema.Invalid("Start with Set to edit, or name one part to build.")
        return _structured(phrase, structured, prior)
    return _finish(_natural_request(phrase))


def _natural_request(phrase):
    """Parse a full dimensional restatement before defaults hide which fields were omitted."""
    for kind, patterns in _STOCK.items():
        for pattern in patterns:
            match = pattern.fullmatch(phrase)
            if match:
                values, units = {"kind": kind}, set()
                _collect(match, values, units)
                if not units:
                    raise schema.Invalid("Give the part dimensions in mm or in.")
                _natural_features(kind, match["features"] or "", values, units)
                return dict(values, units=_one_unit(units))
    raise Unrecognized(_CORRECTION)

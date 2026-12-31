"""Answer local measurement questions from the current nominal model."""

import math
import re
from typing import Optional

import library
import schema
from viewer import number


_EDIT = re.compile(
    r"\b(?:make|set|change|increase|decrease|enlarge|reduce|shrink|resize|move|relocate|update|"
    r"widen|narrow|extend|shorten|remove|omit|delete|add|replace|create|build|rotate|translate|skip|"
    r"doubl(?:e[ds]?|ing)|halv(?:e[ds]?|ing)|remov(?:ed|ing)|enlarg(?:ed|ing)|"
    r"save|export|send|publish|run|execute)\b"
)
_QUESTION = re.compile(
    r"\s*(?:please\s+)?(?:what|how|would|does|can you|could you|"
    r"is there|measure|calculate|check|tell me|show me|give me)\b",
    re.I,
)
_FOLLOW = re.compile(
    r"(?:[,;.]|\b(?:and|then)\b)\s*(?:and\s+)?(?:then\s+)?(?=" + _QUESTION.pattern + ")", re.I
)
_ALTERNATIVE = re.compile(
    r"\b(?:if|before|after|once|suppose|assuming|instead|using|use|were|becomes?)\b|"
    r"\bwith\s+(?:different|another|more|fewer|larger|smaller|thicker|thinner)\b|"
    r"\b(?:previous|prior|original|baseline|other|alternate)\s+"
    r"(?:part|flange|plate|bracket|design|model|revision|pattern)\b|[;!?]\s*\S"
)
_COUNT = re.compile(
    r"\b(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|"
    r"thirteen|fourteen|fifteen|sixteen|no)\s+"
    r"(?:(?:bolt|mounting|through)\s+)?holes?\b"
)
_MORE_METRICS = re.compile(
    r"\b(?:and|or)\s+(?:(?:the|its|total|minimum|nominal|wall)\s+)*"
    r"(?:volume|web|ligament|clearance|spacing|(?:bolt\s+|pitch\s+)?circle\s+diameter|"
    r"(?:hole|bolt)\s+spacing|rim\s+land|length|width|height|depth|thickness|diameter|radius|area|angle)\b"
)
_TERSE = re.compile(
    r"^\s*(?:nominal volume|volume|(?:minimum )?(?:cent(?:er|re) )?bore web|minimum web|hole spacing|slot clearance|"
    r"distance from (?:the )?(?:cent(?:er|re) )?bore to|pin clearance|radial clearance|diametral clearance|pitch circle diameter)\b"
)
_HOLE = re.compile(r"\b(?:holes?|bores?)\b")
_PATTERN = re.compile(r"\b(?:bolts?|mounting|fasteners?|pattern)\b")
# In a flange, a single unqualified bore refers to the center feature.
_BORE = re.compile(r"(?<!bolt )(?<!mounting )(?<!fastener )\bbore\b")
_CENTER = re.compile(r"\b(?:cent(?:er|re|ral)|main)\s+(?:through\s+)?(?:bore|hole|opening)\b")
_OUTSIDE = re.compile(
    r"\b(?:outside|outer|rim land|outline|perimeter|edge margin|(?:to|from) the (?:edge|rim))\b"
)
_HOLE_RIM = re.compile(
    r"\b(?:(?:outer|outside)\s+)?(?:edge|rim)\s+of\s+"
    r"(?:(?:a|an|the|any|each|nearest|mounting|bolt|fastener)\s+)*holes?\b"
)
_EDGE_AMOUNT = re.compile(r"\b(?:material|land|margin|radial thickness|distance|how far|how much)\b")
_WEB = re.compile(
    r"\b(?:web|ligament|bridge|gap|clearance|edge.to.edge|rim.to.rim|"
    r"wall(?: thickness)? (?:from|between|to)|material (?:is )?(?:left )?between)\b"
)
_SPACING = re.compile(r"\b(?:spacing|pitch|cent(?:er|re).to.cent(?:er|re)|distance between|how far apart)\b")
_UNSUPPORTED_PAIR = re.compile(r"\b(?:opposite|across (?:the )?flange)\b")
_PLATE_AXIS = re.compile(
    r"\b(?:along|in|on)\s+(?:(?:the|both)\s+)?([xyz])\b"
    r"(?:\s*(?:and|or|/)\s*(?:(?:along|in|on)\s+)?(?:the\s+)?([xyz])\b)?"
)
_OUTPUT_UNIT = re.compile(
    r"\b(?:in|to|as)\s+(?:(?P<word>square|cubic)\s+)?"
    r"(?P<unit>inch(?:es)?|imperial|in|mm|millimet(?:er|re)s?|cm|centimet(?:er|re)s?|"
    r"m|met(?:er|re)s?|[µμu]m|microns?|mils?|ft|feet|foot)"
    r"(?P<glyph>[²³]|\^?[23])?\b"
)
_PITCH = re.compile(
    r"\b(?:pitch diameter|(?:bolt|pitch) circle diameter)\b|"
    r"\b(?:what is|measure|diameter of)\s+(?:the\s+)?(?:bolt|pitch) circle\b"
)
_PIN = re.compile(r"\bpins?\b")
_PIN_CHECK = re.compile(r"\b(?:clearance|fit|fits|interference|play)\b")
_VALUE = r"(?P<value>[+\-]?(?:(?:\d+\s+)?\d+\s*/\s*\d+|\d+(?:\.\d+)?|\.\d+))"
_UNIT = r"\s*(?P<unit>millimet(?:er|re)s?|mm|inches|inch|in\b|[\"″])(?=$|\W)"
_PIN_BEFORE = re.compile(
    r"(?<![\w./])(?:[ø⌀]\s*)?" + _VALUE + _UNIT + r"\s*(?:(?:diameter|dia\.?)\s*|[ø⌀]\s*)?pins?\b"
)
_PIN_AFTER = re.compile(
    r"\bpins?\s+(?:(?:of\s+|with\s+(?:a\s+)?)?(?:diameter|dia\.?)"
    r"\s*(?:of\s+|is\s+|=\s*)?(?:[ø⌀]\s*)?|[ø⌀]\s*)" + _VALUE + _UNIT
)


def split_request(text):
    """Return one candidate edit and an optional question. Both still need validation."""
    text = text.strip()
    # The exact catalog form includes its own verification and preview language.
    if text.startswith("{") or library.is_catalog_prompt(text):
        return text, None
    split = _FOLLOW.search(text)
    if split and split.start():
        return text[: split.start()].rstrip(), text[split.end() :].strip()
    return text, None


def _intent(text):
    # A later clause cannot authorize measuring the earlier, unchanged model.
    if not (_QUESTION.match(text) or _TERSE.match(text)):
        return None
    if (
        _EDIT.search(text)
        or _ALTERNATIVE.search(text)
        or _FOLLOW.search(text)
        or _COUNT.search(text)
        or _MORE_METRICS.search(text)
    ):
        return None
    if _PIN.search(text) and _PIN_CHECK.search(text):
        return "pin"
    if re.search(r"[=\d]", _OUTPUT_UNIT.sub("", text)):
        return None
    outside = _OUTSIDE.search(text) and (_EDGE_AMOUNT.search(text) or _WEB.search(text))
    if re.search(r"\bslot\b", text) and (_WEB.search(text) or outside):
        return "slot"
    if _PITCH.search(text):
        return "pitch"
    if _HOLE.search(text) or _PATTERN.search(text):
        if outside:
            return "outside"
        if _UNSUPPORTED_PAIR.search(text):
            return None
        if _WEB.search(text):
            return "web"
        if _SPACING.search(text):
            return "spacing"
    if re.search(r"\bvolume\b", text) and not re.search(
        r"\b(?:holes?|slots?|bores?|cutout|stock|blank|difference)\b", text
    ):
        return "volume"
    return None


def _output_inches(text, power):
    inches = False
    powers = {"square": 2, "cubic": 3, "²": 2, "³": 3, "2": 2, "3": 3, "^2": 2, "^3": 3}
    for match in _OUTPUT_UNIT.finditer(text):
        if not match["unit"].startswith(("in", "imperial", "mm", "millimet")):
            raise schema.Invalid("Ask for the measurement in millimeters or inches.")
        if any(powers.get(match[key], power) != power for key in ("word", "glyph")):
            raise schema.Invalid("Use cubic units for volume and linear units for distance.")
        inches |= match["unit"].startswith(("in", "imperial"))
    return inches


def _quantity(value: float, inches: bool, power: int = 1) -> str:
    suffix = "³" if power == 3 else ""
    metric = f"{_precise(value)} mm{suffix}"
    if inches:
        return f"{metric} ({_precise(value / 25.4**power)} in{suffix})"
    return metric


def _precise(value):
    return f"{value:.3g}" if value and abs(value) < 1e-6 else number(round(value, 6))


def _slot_outline(text):
    return _OUTSIDE.search(_HOLE_RIM.sub("", text))


def _slot(spec, text, inches):
    if spec["kind"] != "plate" or not spec["slot_width"]:
        raise schema.Invalid("The current model needs a through slot for this clearance check.")
    slot_length, slot_width = spec["slot_length"], spec["slot_width"]
    length_gap = (spec["length"] - slot_length) / 2
    side_gap = (spec["width"] - slot_width) / 2
    rim = min(length_gap, side_gap)
    rim_label = "outer outline"
    if _slot_outline(text):
        return (
            f"The slot is {_quantity(length_gap, inches)} from each X end and "
            f"{_quantity(side_gap, inches)} from each Y side. The minimum to the {rim_label} is "
            f"{_quantity(rim, inches)}."
        )
    if not spec["hole_diameter"]:
        if _HOLE.search(text):
            raise schema.Invalid("The plate has no mounting holes for this slot clearance check.")
        return f"The minimum clearance from the slot to the {rim_label} is {_quantity(rim, inches)}."
    hx = spec["length"] / 2 - spec["inset_x"]
    hy = spec["width"] / 2 - spec["inset_y"]
    cap_x = (slot_length - slot_width) / 2
    hole = math.hypot(max(0.0, hx - cap_x), hy) - (slot_width + spec["hole_diameter"]) / 2
    if _HOLE.search(text):
        return f"The minimum clearance from the slot to a mounting hole is {_quantity(hole, inches)}."
    bordering = [(rim, f"the {rim_label}"), (hole, "a mounting hole")]
    (closest, limit), (other, other_edge) = sorted(bordering)
    return (
        f"The minimum clearance around the slot is {_quantity(closest, inches)} to {limit}. "
        f"The minimum to {other_edge} is {_quantity(other, inches)}."
    )


def _flange(spec, intent, text, inches):
    outside, bore, pitch, count, diameter = (
        spec[k] for k in ("diameter", "bore_diameter", "bolt_circle", "bolt_count", "hole_diameter")
    )
    if (
        _CENTER.search(text)
        or _BORE.search(text)
        or (not count and bore and intent == "outside" and not _PATTERN.search(text))
    ):
        if not bore:
            raise schema.Invalid("The flange needs a center bore for this check.")
        if intent == "outside":
            distance = _quantity((outside - bore) / 2, inches)
            result = f"The radial distance from the center bore to the outside rim is {distance}."
            if count:
                web = _quantity((pitch - bore - diameter) / 2, inches)
                result += f" The nearest bolt hole leaves a {web} web from the bore."
            return result
        if intent == "web" and count:
            return f"The minimum web from the center bore to a bolt hole is {_quantity((pitch - bore - diameter) / 2, inches)}."
        raise schema.Invalid(
            "Specify a flange with both a center bore and a bolt pattern for a bore-to-hole check."
        )
    if not count:
        raise schema.Invalid("The flange has no bolt holes for this check.")
    if intent == "pitch":
        return f"The bolt pitch circle diameter is {_quantity(pitch, inches)}."
    if intent == "outside":
        land = _quantity((outside - pitch - diameter) / 2, inches)
        return f"There is {land} of radial material between each bolt hole and the outside rim."
    adjacent = pitch * math.sin(math.pi / count)
    if intent == "web":
        return f"The minimum web between adjacent bolt holes is {_quantity(adjacent - diameter, inches)}."
    return f"Adjacent bolt holes are {_quantity(adjacent, inches)} center to center."


def _plate_axes(text):
    return {axis for pair in _PLATE_AXIS.findall(text) for axis in pair if axis}


def _interrupted_web(spec, text):
    """Only label a rim-to-rim span as a web if it stays in nominal material."""
    if not spec["hole_diameter"]:
        return None
    if spec["kind"] == "flange":
        count, bore = spec["bolt_count"], spec["bore_diameter"]
        if count and bore and not (_CENTER.search(text) or _BORE.search(text)):
            # Twice the perpendicular distance from the bore axis to the
            # adjacent-hole chord. Its midpoint lies between the facing rims.
            if spec["bolt_circle"] * math.cos(math.pi / count) <= bore + schema.EPS:
                return (
                    "The center bore interrupts the web between adjacent bolt holes. "
                    "Ask for hole spacing or the web from the bore to a bolt hole."
                )
    if spec["kind"] == "plate" and spec["slot_width"]:
        dx = spec["length"] - 2 * spec["inset_x"]
        dy = spec["width"] - 2 * spec["inset_y"]
        axes = _plate_axes(text)
        if not axes:
            axes = {"y"} if dy < dx else {"x"}
        # The line midpoint is on the slot's axis of symmetry. Include
        # tangency because the straight span has no material there.
        if axes == {"x"} and dy <= spec["slot_width"] + schema.EPS:
            return "The slot interrupts the web along X. Ask for hole spacing or slot clearance."
        if axes == {"y"} and dx <= spec["slot_length"] + schema.EPS:
            return "The slot interrupts the web along Y. Ask for hole spacing or slot clearance."
    return None


def _hole_pattern(spec, intent, text, inches):
    if not spec["hole_diameter"]:
        raise schema.Invalid("The current model has no mounting holes for this check.")
    radius = spec["hole_diameter"] / 2
    dx = spec["length"] - 2 * spec["inset_x"]
    end = spec["inset_x"] - radius
    if spec["kind"] == "plate":
        dy = spec["width"] - 2 * spec["inset_y"]
        if intent == "outside":
            return (
                f"Each mounting hole has {_quantity(end, inches)} of material to the nearest X end and "
                f"{_quantity(spec['inset_y'] - radius, inches)} to the nearest Y side."
            )
        if intent == "web":
            axes = _plate_axes(text)
            if "z" in axes or len(axes) > 1:
                raise schema.Invalid("Ask for the mounting-hole web along either X or Y.")
            if axes:
                axis, pitch = ("Y", dy) if axes == {"y"} else ("X", dx)
                return (
                    f"The web between mounting holes along {axis} is {_quantity(pitch - 2 * radius, inches)}."
                )
            return f"The minimum web between mounting holes is {_quantity(min(dx, dy) - 2 * radius, inches)}."
        return f"The mounting holes are {_quantity(dx, inches)} apart in X and {_quantity(dy, inches)} in Y, center to center."
    if intent == "outside":
        base_gap = (spec["width"] - spec["thickness"]) / 2 - radius
        upright_gap = (spec["height"] - spec["thickness"]) / 2 - radius
        return (
            f"Each mounting hole has {_quantity(end, inches)} of material to the nearest X end. The base hole rim "
            f"is {_quantity(base_gap, inches)} from the front edge and the bend. The upright hole rim is "
            f"{_quantity(upright_gap, inches)} from the top edge and the bend."
        )
    if intent == "web":
        return f"On each leg, the web between its two mounting holes is {_quantity(dx - 2 * radius, inches)} along X."
    return f"On each leg, the two mounting holes are {_quantity(dx, inches)} apart along X, center to center."


def _pin_diameter(text):
    diameters = set()
    consumed = []
    for pattern in (_PIN_BEFORE, _PIN_AFTER):
        for match in pattern.finditer(text):
            if (
                pattern is _PIN_AFTER
                and match["unit"] == "in"
                and re.match(r"\s+(?:the|a|an|this|that|these|those)\b", text[match.end() :])
            ):
                raise schema.Invalid("Use mm or spell out inches after the pin diameter.")
            consumed.append(match.span())
            words = match["value"].strip().split("/")
            if len(words) == 2:
                numerator = words[0].split()
                denominator = float(words[1])
                if denominator == 0:
                    raise schema.Invalid("Use a positive pin diameter with a nonzero denominator.")
                size = float(numerator[-1]) / denominator
                if len(numerator) == 2:
                    if not 0 <= size < 1:
                        raise schema.Invalid("Use a proper mixed fraction, such as 1 1/2 in.")
                    size = math.copysign(abs(float(numerator[0])) + size, float(numerator[0]))
            else:
                size = float(words[0])
            if not match["unit"].startswith("m"):
                size *= 25.4
            if not math.isfinite(size) or not 0 < size <= 500:
                raise schema.Invalid("Use a positive pin diameter up to 500 mm.")
            diameters.add(round(size, 9))
    if len(consumed) == 1:
        a, b = consumed[0]
        if re.search(r"[=\d]", text[:a] + text[b:]):
            raise schema.Invalid("Specify only the pin diameter. Change part dimensions separately.")
    if len(consumed) != 1 or len(diameters) != 1 or 0 in diameters:
        raise schema.Invalid("Give one pin diameter with units, for example a 5 mm pin.")
    return diameters.pop()


def _pin_fit(spec, text, inches):
    pin = _pin_diameter(text)
    if re.search(r"\bslot\b", text):
        raise schema.Invalid("This pin check needs a round through hole.")
    bore = spec.get("bore_diameter", 0)
    mounting = spec["hole_diameter"]
    center = _CENTER.search(text) or _BORE.search(text)
    pattern = _PATTERN.search(text)
    if center and pattern:
        raise schema.Invalid("Check one pin and one opening type at a time.")
    if bore and mounting and not (center or pattern):
        raise schema.Invalid("Specify whether the pin goes in the center bore or a mounting hole.")
    use_bore = center or bore and not mounting and not pattern
    diameter = bore if use_bore else mounting
    if not diameter:
        raise schema.Invalid("The requested round through hole is absent from the current model.")
    target = "center bore" if use_bore else "mounting hole"
    difference = diameter - pin
    if abs(difference) < 1e-9:
        return f"The pin and the {target} have the same nominal diameter, {_quantity(diameter, inches)}. Nominal clearance is zero."
    description = "clearance" if difference > 0 else "interference"
    radial = _quantity(abs(difference) / 2, inches)
    diametral = _quantity(abs(difference), inches)
    return (
        f"A pin of diameter {_quantity(pin, inches)} in the {_quantity(diameter, inches)} {target} "
        f"has {radial} nominal radial {description} ({diametral} diametral)."
    )


def answer(text: str, spec: Optional[dict]) -> Optional[str]:
    """Return a nominal answer or leave an unrelated request to the edit parser."""
    if not isinstance(text, str):
        return None
    question = text.lower().replace("−", "-")
    intent = _intent(question)
    if intent is None:
        return None
    if spec is None:
        raise schema.Invalid("Create or open a model before checking its dimensions.")
    if type(spec) is not dict or spec.get("units", "mm") not in ("mm", "in"):
        raise schema.Invalid("The current dimensions must be a normalized model in millimetres.")
    # Chat state stores canonical mm dimensions. A units label only describes the entry display.
    model = schema.validate(dict(spec, units="mm"))
    inches = _output_inches(question, 3 if intent == "volume" else 1)
    if intent == "volume":
        volume = _quantity(schema.expected(model)["volume_mm3"], inches, 3)
        return f"The nominal solid volume is {volume}."
    if intent == "pin":
        return _pin_fit(model, question, inches)
    if intent == "slot":
        return _slot(model, question, inches)
    if intent == "web" and (issue := _interrupted_web(model, question)):
        raise schema.Invalid(issue)
    if model["kind"] == "flange":
        return _flange(model, intent, question, inches)
    if _CENTER.search(question) or _BORE.search(question):
        raise schema.Invalid(
            "A center bore check requires a flange. For mounting holes, specify the hole pattern."
        )
    if intent == "pitch":
        raise schema.Invalid("Only a flange with a bolt pattern has a pitch circle.")
    return _hole_pattern(model, intent, question, inches)


def checked_answer(question, spec):
    """A compound turn requires a resolvable measurement on its proposed model."""
    try:
        response = answer(question, spec)
    except schema.Invalid as error:
        raise schema.Invalid(f"{error} No revision was added.") from None
    if response is None:
        raise schema.Invalid(
            "Ask one supported question or split the request into two turns. No revision was added."
        )
    return response


def drawable_question(request, spec, *, combined_reply=None):
    """Recover the question for a recorded turn without replaying its edit."""
    if combined_reply is not None:
        _, question = split_request(request)
        if not question:
            return None
        try:
            response = checked_answer(question, spec)
        except schema.Invalid:
            return None
        if not combined_reply.endswith(" " + response):
            return None
    else:
        question = request
    return question if model_span(question, spec) else None


def flange_span(text, spec):
    """Describe a supported planar distance by its two nominal points on the top face.

    Call only for accepted local measurement questions. Ignore unrelated
    requests, including volume, pin and draft operations.
    """
    if not spec or spec.get("kind") != "flange":
        return None
    question = text.lower().replace("−", "-")
    intent = _intent(question)
    count = spec["bolt_count"]
    if intent == "web" and _interrupted_web(spec, question):
        return None
    if (
        intent == "outside"
        and spec["bore_diameter"]
        and (
            _CENTER.search(question)
            or _BORE.search(question)
            or (not count and not _PATTERN.search(question))
        )
    ):
        # Run between adjacent holes so the witness crosses only solid material.
        phi = math.pi / count if count else 0

        def radial(diameter):
            return diameter * math.cos(phi) / 2, diameter * math.sin(phi) / 2, spec["thickness"]

        return "Bore to rim", radial(spec["bore_diameter"]), radial(spec["diameter"])
    if not count:
        return None
    radius = spec["bolt_circle"] / 2
    hole = spec["hole_diameter"] / 2
    z = spec["thickness"]
    if _CENTER.search(question) or _BORE.search(question):
        if intent != "web" or not spec["bore_diameter"]:
            return None
        return "Bore web", (spec["bore_diameter"] / 2, 0, z), (radius - hole, 0, z)
    if intent == "outside":
        return "Rim", (radius + hole, 0, z), (spec["diameter"] / 2, 0, z)
    if intent == "pitch":
        return "Pitch circle", (-radius, 0, z), (radius, 0, z)
    if intent not in ("web", "spacing"):
        return None
    phi = math.pi / spec["bolt_count"]
    x, y = -math.sin(phi), math.cos(phi)
    distance = 2 * radius * math.sin(phi)
    trim = hole if intent == "web" else 0
    start = (radius + trim * x, trim * y, z)
    end = (radius + (distance - trim) * x, (distance - trim) * y, z)
    return ("Web" if trim else "Centers"), start, end


def model_span(text, spec):
    """Locate one of the reported nominal distances on its actual entry face."""
    if not spec or not isinstance(text, str):
        return None
    if spec["kind"] == "flange":
        return flange_span(text, spec)
    question = text.lower().replace("−", "-")
    intent = _intent(question)
    if (
        intent not in ("slot", "web", "spacing", "outside")
        or (intent == "web" and _interrupted_web(spec, question))
        or _CENTER.search(question)
        or _BORE.search(question)
    ):
        return None
    s = spec
    t = s["thickness"]
    is_plate = s["kind"] == "plate"
    x = s["length"] / 2 - s["inset_x"]
    y = s["width"] / 2 - s["inset_y"] if is_plate else (s["width"] + t) / 2
    r = s["hole_diameter"] / 2
    if intent == "slot":
        if not is_plate or not s["slot_width"]:
            return None
        a, b = s["slot_length"] / 2, s["slot_width"] / 2
        end = ("Slot to end", (a, 0, t), (s["length"] / 2, 0, t))
        side = ("Slot to side", (0, b, t), (0, s["width"] / 2, t))
        outer = min((end, side), key=lambda d: math.dist(d[1], d[2]))
        if _slot_outline(question):
            return outer
        if not r:
            return None if _HOLE.search(question) else outer
        # The nearest point on the slot centerline can be on its straight
        # section or at the cap. Endpoints lie on the two physical rims.
        u = min(x, a - b)
        distance = math.hypot(x - u, y)
        ux, uy = (x - u) / distance, y / distance
        closest = ("Slot to hole", (u + b * ux, b * uy, t), (x - r * ux, y - r * uy, t))
        if _HOLE.search(question):
            return closest
        return min((closest, outer), key=lambda d: math.dist(d[1], d[2]))
    if not r:
        return None
    upright = not is_plate and bool(re.search(r"\b(?:upright|vertical)\b", question))
    z = (s["height"] + t) / 2 if upright else t
    if upright:
        y = 0
    if intent == "outside":
        if not is_plate:
            if upright:
                return "Top margin", (x, 0, z + r), (x, 0, s["height"])
            if re.search(r"\b(?:base|front)\b", question):
                return "Base margin", (x, y + r, t), (x, s["width"], t)
        elif s["inset_y"] < s["inset_x"]:
            return "Y margin", (x, y + r, t), (x, s["width"] / 2, t)
        return "X margin", (x + r, y, z), (s["length"] / 2, y, z)
    trim = r if intent == "web" else 0
    tag = "Hole gap" if trim else "Centers"
    if is_plate:
        axes = _plate_axes(question)
        if "z" in axes or len(axes) > 1:
            return None
        if axes == {"y"} or (not axes and y < x):
            return tag + " Y", (x, -y + trim, t), (x, y - trim, t)
    return tag + " X", (-x + trim, y, z), (x - trim, y, z)

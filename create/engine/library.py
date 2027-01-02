"""Fixed, authored product briefs, engineering decisions and matching model requests."""

from functools import lru_cache
import json
from pathlib import Path
import re

import schema
from viewer import number

DOCS = Path(__file__).resolve().parent.parent / "docs"
FAMILIES = {"plate": ("P", 40), "flange": ("F", 30), "angle": ("A", 30)}
STAGES = ["Discovery", "Interface", "Trade study", "Prototype", "Verification", "Change", "Handoff"]
FILTERS = {
    "all": "all",
    "plate": "plate",
    "plates": "plate",
    "flange": "flange",
    "flanges": "flange",
    "angle": "angle",
    "angles": "angle",
    "bracket": "angle",
    "brackets": "angle",
    "slotted": "slotted",
}
PAGE_SIZE = 6
PAGE_LIMIT = (sum(n for _, n in FAMILIES.values()) + PAGE_SIZE - 1) // PAGE_SIZE


def starter(record):
    # The app and both kits bundle the shared module beside this engine.
    # Only a source checkout has a separate connector build context.
    if (DOCS.parent / "tools" / "desktop_macos.py").is_file():
        import sys

        shared = str(DOCS.parent.parent / "connector" / "shared")
        if shared not in sys.path:
            sys.path.append(shared)
    import starter_recipes

    return starter_recipes.part_for(record)


def tags(spec):
    return ["all", spec["kind"]] + (["slotted"] if spec.get("slot_width") else [])


PROMPT_PREFIX = "In Create, build "
BETA_PREFIX = "Use QCAM Create. Create "


def is_catalog_prompt(text):
    return text.startswith((PROMPT_PREFIX, BETA_PREFIX))


def model_prompt(model):
    """A copyable build request with all dimensions needed to repeat the example."""
    s = schema.validate(model)
    v = {k: number(x) for k, x in s.items() if k != "kind"}
    t = v["thickness"]
    d = v["hole_diameter"]
    kind = s["kind"]
    if kind == "plate":
        text = f"Create a {v['length']} × {v['width']} mm rectangular plate, {t} mm thick, " + (
            f"with R{v['corner_radius']} mm outer corners." if s["corner_radius"] else "with square corners."
        )
        if s["hole_diameter"]:
            text += (
                f" Add four Ø{d} mm through holes, centered {v['inset_x']} mm in from each X end"
                f" and {v['inset_y']} mm in from each Y edge."
            )
        if s["slot_width"]:
            text += (
                f" Cut a centered through slot along X, {v['slot_length']} mm end to end"
                f" and {v['slot_width']} mm wide with semicircular ends."
            )
    elif kind == "flange":
        text = f"Create a circular flange, Ø{v['diameter']} mm outside and {t} mm thick."
        if s["bore_diameter"]:
            text += f" Include a centered Ø{v['bore_diameter']} mm through bore."
        if s["bolt_count"]:
            text += (
                f" Place {v['bolt_count']} evenly spaced Ø{d} mm through holes on a"
                f" Ø{v['bolt_circle']} mm bolt circle with the first center on +X."
            )
    else:
        text = (
            f"Create a square-corner L-bracket {v['length']} mm along X with a {v['width']} mm base"
            f" along Y, {v['height']} mm overall height along Z and {t} mm uniform thickness."
            " Put the upright at Y = 0."
        )
        if s["hole_diameter"]:
            text += (
                f" Put two Ø{d} mm through holes in each leg, centered {v['inset_x']} mm from each"
                " X end and midway across the exposed flat of that leg."
            )
    return (
        PROMPT_PREFIX
        + text.removeprefix("Create ")
        + " Omit any unlisted features. Show a preview, check the dimensions"
        " and provide the model files. Say whether STEP was reopened."
    )


@lru_cache(maxsize=1)
def examples():
    records = []
    for kind, (prefix, count) in FAMILIES.items():
        group = json.loads((DOCS / (kind + ".json")).read_text(encoding="utf-8"))
        if len(group) != count:
            raise ValueError("Unexpected example count.")
        for index, record in enumerate(group, 1):
            if (
                record["id"] != f"{prefix}{index:02d}"
                or record["spec"]["kind"] != kind
                or record["stage"] not in STAGES
            ):
                raise ValueError("Invalid example.")
            records.append(dict(record, build=model_prompt(record["spec"])))
    return tuple(records)


def find(query, page=1):
    if type(query) is not str or not query.strip() or len(query) > 100 or not query.isprintable():
        raise schema.Invalid("Supply one ID or a few search terms, up to 100 characters.")
    if type(page) is not int or not 1 <= page <= PAGE_LIMIT:
        raise schema.Invalid(f"Use a whole page number between 1 and {PAGE_LIMIT}.")
    phrase = query.strip()
    words = re.sub(r"\bl[- ]bracket", "bracket", phrase.lower())
    terms = re.findall(r"[^\W_]+(?:\.\d+)?", words)
    if not terms:
        raise schema.Invalid("Enter an ID, a family, a requirement or a stage.")
    exact = next((r for r in examples() if r["id"] == phrase.upper()), None)
    if exact:
        if page != 1:
            raise schema.Invalid("An example ID has only one page.")
        return {"example": exact}
    matches = []
    required = {FILTERS[q] for q in terms if q in FILTERS}
    terms = [q for q in terms if q not in FILTERS]
    for r in examples():
        if not required.issubset(tags(r["spec"])):
            continue
        fields = [r["id"], r["spec"]["kind"], r["title"], r["role"], r["stage"]]
        key = " ".join(fields).lower()
        full = " ".join(
            (key, r["prompt"], r["need"], r["decision"], r["alternative"], r["check"], r["build"])
        ).lower()
        if all(q in full for q in terms):
            matches.append(
                (sum(q in key for q in terms), {k: r[k] for k in ("id", "title", "role", "stage", "need")})
            )
    matches.sort(key=lambda pair: -pair[0])
    start = PAGE_SIZE * (page - 1)
    if start and start >= len(matches):
        raise schema.Invalid("That page is beyond the last matching brief. Start at page 1.")
    next_page = page + 1 if start + PAGE_SIZE < len(matches) else None
    return {
        "total": len(matches),
        "matches": [x[1] for x in matches[start : start + PAGE_SIZE]],
        "page": page,
        "next_page": next_page,
        "next": (
            "Use one ID for the full PRD, tradeoff, geometry and acceptance check."
            if matches
            else "Try fewer terms or search for plates, flanges or brackets."
        ),
    }

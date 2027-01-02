"""Public starter identities. Load with the host's existing library and schema."""

from hashlib import sha256
import json

import library
import schema


# Pin the normalized recipe, never a second set of editable dimensions.
_PINS = {
    "create.public.v1/P08": "5e8c59c852ee169d426cefef7fb002b1ce398e09043eb09a70de22e47e088c61",
    "create.public.v1/A08": "c95c26bf974d897f7f19aa3745f43524e1dc6a82dd578cdafa6058749eefae1a",
    "create.public.v1/F08": "c9f694e993a50bf396784a01ecf9c2d75e0296ca522c62d4e9fecaca9000d0e7",
}
_ALIASES = {identity.split("/")[1]: identity for identity in _PINS}


class RecipeError(ValueError):
    """The exception string is a stable code. Never echo the request."""


def resolve(reference):
    """Return a fresh JSON envelope. Only its qpart object belongs in the file."""
    if type(reference) is not str or not 1 <= len(reference) <= 64 or not reference.isascii():
        raise RecipeError("invalid_reference")
    identity = _ALIASES.get(reference, reference)
    if identity not in _PINS:
        raise RecipeError("unsupported_recipe")
    sample = identity.split("/")[1]
    try:
        record = library.find(sample)["example"]
        if record["id"] != sample or record["spec"]["units"] != "mm":
            raise ValueError
        part = dict(schema.validate(record["spec"]), units="mm")
        encoded = json.dumps(part, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (KeyError, TypeError, ValueError, OSError):
        raise RecipeError("catalog_unavailable") from None
    digest = sha256(encoded.encode("ascii")).hexdigest()
    if digest != _PINS[identity]:
        raise RecipeError("recipe_changed")
    return {"template_id": identity, "example_id": sample, "sha256": digest, "qpart": part}


def part_for(record):
    """Keep non-versioned examples unchanged. Refuse drift in pinned starters."""
    if record["id"] not in _ALIASES:
        return record["spec"]
    try:
        return resolve(record["id"])["qpart"]
    except RecipeError as exc:
        raise schema.Invalid("This starter could not be verified.") from exc

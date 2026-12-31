"""JSON Schemas for successful Create MCP structuredContent."""

_ID = r"^(?:P(?:0[1-9]|[1-3][0-9]|40)|[AF](?:0[1-9]|[12][0-9]|30))$"
_STAGES = ("Discovery", "Interface", "Trade study", "Prototype", "Verification", "Change", "Handoff")
_FIELDS = {
    "plate": (
        "length",
        "width",
        "thickness",
        "corner_radius",
        "hole_diameter",
        "inset_x",
        "inset_y",
        "slot_length",
        "slot_width",
    ),
    "flange": ("diameter", "thickness", "bore_diameter", "bolt_circle", "bolt_count", "hole_diameter"),
    "angle": ("length", "width", "height", "thickness", "hole_diameter", "inset_x"),
}


def _object(properties, required=None):
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties if required is None else required),
        "additionalProperties": False,
    }


def _text(**constraints):
    return {"type": "string", "minLength": 1, **constraints}


def _integer(minimum, maximum):
    return {"type": "integer", "minimum": minimum, "maximum": maximum}


def _dimension(field):
    if field == "bolt_count":
        return _integer(0, 16)
    return {"type": "number", "minimum": 0, "maximum": 500}


def _parameters():
    return {
        "type": "object",
        "anyOf": [
            _object(
                {
                    "kind": {"type": "string", "enum": [kind]},
                    "units": {"type": "string", "enum": ["mm"]},
                    **{field: _dimension(field) for field in fields},
                }
            )
            for kind, fields in _FIELDS.items()
        ],
    }


def model_schema():
    """The dimensions and checks. Files never enter structuredContent."""
    standard = {
        "size_mm": _text(),
        "parameters": _parameters(),
        "nominal_volume_mm3": {"type": "number", "exclusiveMinimum": 0},
        "stl_closed": {"type": "boolean", "enum": [True]},
        "through_features": _integer(0, 17),
        "scope": _text(),
    }
    edit_fields = dict.fromkeys(field for fields in _FIELDS.values() for field in fields)
    return _object(
        {
            **standard,
            "example_id": _text(pattern=_ID),
            "edits": _object(
                {
                    field: _object({"from": _dimension(field), "to": _dimension(field)})
                    for field in edit_fields
                },
                required=(),
            ),
            "volume_change_from_example_mm3": {"type": "number"},
        },
        required=standard,
    )


def brief_schema():
    """One authored example or one search page."""
    summary = {
        "id": _text(pattern=_ID),
        "title": _text(),
        "stage": {"type": "string", "enum": list(_STAGES)},
        "role": _text(),
        "need": _text(),
    }
    search = {
        "total": _integer(0, 100),
        "matches": {"type": "array", "items": _object(summary), "maxItems": 6},
        "page": _integer(1, 17),
        "next_page": {"type": ["integer", "null"], "minimum": 1, "maximum": 17},
        "next": _text(),
    }
    example = _object(
        {
            **summary,
            **{field: _text() for field in ("prompt", "decision", "alternative", "check", "build")},
            "spec": _parameters(),
        }
    )
    return {
        "type": "object",
        "oneOf": [
            _object({"scope": _text(), "example": example}),
            _object({"scope": _text(), **search}),
        ],
    }

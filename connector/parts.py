"""Public examples and portable part generation. No account, arbitrary path, CAD input or equipment."""

import json
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore

import component
import outputs
from delivery import Budget, Busy

sys.path.insert(0, str(Path(__file__).resolve().parent / "source" / "engine"))
import library
import project
import schema
import viewer

MODEL = "qcam_create"
BRIEF = "qcam_prd"
SCOPE = "Nominal geometry only. No STEP, tolerances, physical fit, cutting or machine verification."
EXAMPLE_PATTERN = r"^(?:P(?:0[1-9]|[1-3][0-9]|40)|[AF](?:0[1-9]|[12][0-9]|30))$"


def tools():
    model = schema.input_schema()
    model["properties"]["example_id"] = {
        "type": "string",
        "pattern": EXAMPLE_PATTERN,
        "description": "Optional base example such as P08. Omitted dimensions keep the example values in mm.",
    }
    model["required"] = []
    # The same flat object works with hosts that do not expose top-level union schemas.
    model["description"] = (
        "Supply an example_id and optional edits in mm, or a kind and the complete base dimensions. "
        "Provide scalar dimensions only. Do not send confidential designs."
    )
    static = {"destructiveHint": False, "openWorldHint": False}
    return [
        {
            "name": MODEL,
            "title": "Create a 3D part",
            "description": (
                "Generate a plate, flange or L-bracket from non-confidential dimensions. "
                "Start from an example_id such as P08 with optional millimetre changes, or provide kind, "
                "thickness and length/width for plate, diameter for flange, or length/width/height for angle. "
                "Displays the interactive 3D model in chat with orbit, editable dimensions and file export. "
                "Returns nominal dimensions and mesh checks. No external links, uploads or STEP."
            ),
            "inputSchema": model,
            "outputSchema": outputs.model_schema(),
            "securitySchemes": [{"type": "noauth"}],
            "_meta": component.tool_meta(),
            "annotations": dict(static, readOnlyHint=True, idempotentHint=True),
        },
        {
            "name": BRIEF,
            "title": "Find a part example",
            "securitySchemes": [{"type": "noauth"}],
            "_meta": {"securitySchemes": [{"type": "noauth"}]},
            "description": (
                "Look up an authored Create mechanical design example by ID, such as P08, or search "
                "the 100 example briefs by a few terms. A specific ID includes exact dimensions, "
                "a design decision, an alternative and a proposed test. No model is generated."
            ),
            "outputSchema": outputs.brief_schema(),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "minLength": 1,
                        "maxLength": 100,
                        "description": "Example ID, short search terms or all. Do not include private data.",
                    },
                    "page": {"type": "integer", "minimum": 1, "maximum": library.PAGE_LIMIT},
                },
                "required": ["query"],
                "additionalProperties": False,
            },
            "annotations": dict(static, readOnlyHint=True, idempotentHint=True),
        },
    ]


def _request(args):
    source = args.get("example_id")
    original = None
    request = args.copy()
    if "example_id" in args:
        schema.require(
            type(source) is str and re.fullmatch(EXAMPLE_PATTERN, source),
            "Choose a catalog ID from P01–P40, A01–A30 or F01–F30.",
        )
        original = library.find(source)["example"]["spec"]
        schema.require(
            args.get("kind", original["kind"]) == original["kind"],
            "Choose a base example in the requested part family.",
        )
        schema.require(
            args.get("units", "mm") == "mm",
            "Use millimetres for edits to an example. For inches, specify the complete part.",
        )
        del request["example_id"]
        request = {**original, **request}
    if request.get("kind") == "plate" and all(
        type(request.get(k)) in (int, float) for k in ("slot_length", "slot_width")
    ):
        scale = 25.4 if request.get("units") == "in" else 1
        length, width = request["slot_length"], request["slot_width"]
        if 0 < width <= 500 and 0 < length <= 500 and (length - width) * scale < 0.5 - 1e-9:
            raise schema.Invalid(
                "Slot length must exceed slot width by at least 0.5 mm. Check both values."
            )
    return schema.validate(request), source, original


def _model(spec, source, original):
    with TemporaryDirectory(prefix="part-") as root:
        out, report = project.generate(spec, parent=Path(root), mode="portable", bundle=False)
        if report["step"] or not report["stl"]["closed_edges"]:
            raise ValueError("Unexpected output scope.")
        file = component.bundle(out, report)
    nominal = report["nominal"]
    data = {
        "size_mm": viewer.size_text(nominal["bounds_mm"]),
        "parameters": dict(spec, units="mm"),
        "nominal_volume_mm3": round(nominal["volume_mm3"], 6),
        "stl_closed": True,
        "through_features": report["stl"]["through_features"],
        "scope": SCOPE,
    }
    if original:
        base = schema.validate(original)
        data["example_id"] = source
        data["edits"] = {k: {"from": base[k], "to": v} for k, v in spec.items() if v != base[k]}
        before = schema.expected(base)["volume_mm3"]
        data["volume_change_from_example_mm3"] = round(nominal["volume_mm3"] - before, 6)
    return data, file


def failure(message):
    return {"content": [{"type": "text", "text": message}], "isError": True}


def answer(data, file=None):
    content = [{"type": "text", "text": json.dumps(data, ensure_ascii=False, allow_nan=False)}]
    result = {"isError": False, "structuredContent": data, "content": content}
    if file:
        result["_meta"] = {"qcam/part": file}
    return result


class Parts:
    def __init__(self, origin):
        self.origin = origin
        self.model_budget = Budget(12, 4)
        self.queue = BoundedSemaphore(3)
        self.worker = BoundedSemaphore(1)

    def call(self, name, args):
        try:
            if name == BRIEF:
                if "query" not in args or set(args) - {"query", "page"}:
                    raise schema.Invalid("Supply a short search or a case ID, such as P08.")
                result = library.find(args["query"], args.get("page", 1))
                if "example" in result:
                    example = result["example"]
                    build = example["build"].removesuffix(" Say whether STEP was reopened.")
                    build = build.replace("Use QCAM Create. Create ", "In Create, build ", 1)
                    # The shared catalog is also used by the desktop generator. Do not change its cache.
                    result = {"example": dict(example, build=build)}
                return answer(
                    dict(
                        result,
                        scope="Illustrative briefs. Tests are proposals. Hosted output excludes STEP.",
                    )
                )
            if name != MODEL:
                return failure("Use qcam_prd for an example or qcam_create for a model.")
            # Validate first so a correction never competes with the request it replaces.
            prepared = _request(args)
            if not self.queue.acquire(blocking=False):
                raise Busy
            try:
                if not self.worker.acquire(timeout=5):
                    raise Busy
                try:
                    if not self.model_budget.take():
                        raise Busy
                    data, file = _model(*prepared)
                    return answer(data, file)
                finally:
                    self.worker.release()
            finally:
                self.queue.release()
        except schema.Invalid as error:
            return failure(str(error))
        except Busy:
            return failure(
                "The review service is at capacity. Wait a minute and try the same dimensions again."
            )
        except Exception:
            return failure("Create could not verify a model for those dimensions. Try a simpler part.")

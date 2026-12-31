"""Create's existing portable engine, with a small stdin / stdout boundary for Discord."""

import json
import sys
from base64 import b64encode
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "connector" / "source" / "engine"))

import exchange  # noqa: E402
import library  # noqa: E402
import portable  # noqa: E402
import preview  # noqa: E402
import schema  # noqa: E402
import viewer  # noqa: E402


def command():
    """Use the engine's field definitions for both command registration and request validation."""
    options = []
    share = {
        "name": "share",
        "description": "Share the preview, 3D review and STL in this channel. Defaults to just you.",
        "type": 5,
    }
    for family, (required, optional) in schema.FAMILIES.items():
        dimensions = []
        for key in required + optional:
            count = key == "bolt_count"
            dimensions.append(
                {
                    "name": key,
                    "description": ("mm · " if not count else "") + schema.FIELDS[key],
                    "type": 4 if count else 10,
                    "required": key in required,
                    "min_value": 1 if key in required else 0,
                    "max_value": 16 if count else 500,
                }
            )
        options.append(
            {
                "name": "bracket" if family == "angle" else family,
                "description": f"{viewer.TITLES[family]} in mm. Use non-confidential dimensions only.",
                "type": 1,
                "options": [*dimensions, share],
            }
        )
    options.append(
        {
            "name": "example",
            "description": "Try one of 100 sample models. Start with P08.",
            "type": 1,
            "options": [
                {
                    "name": "id",
                    "type": 3,
                    "description": "P01–P40 for plates, F01–F30 for flanges, A01–A30 for brackets.",
                    "min_length": 3,
                    "max_length": 3,
                },
                share,
            ],
        }
    )
    return {
        "name": "qcam",
        "type": 1,
        "description": "Build a part, preview its dimensions and download the STL.",
        "options": options,
    }


def details(spec):
    dimensions = []
    number = viewer.number
    if spec.get("corner_radius"):
        dimensions.append(f"R{number(spec['corner_radius'])} corners")
    if spec.get("slot_length"):
        dimensions.append(f"{number(spec['slot_length'])} × {number(spec['slot_width'])} slot")
    if spec.get("bore_diameter"):
        dimensions.append(f"Ø{number(spec['bore_diameter'])} bore")
    if spec["hole_diameter"]:
        holes = f"{spec.get('bolt_count', 4)} × Ø{number(spec['hole_diameter'])} holes"
        if spec.get("bolt_circle"):
            holes += f" on Ø{number(spec['bolt_circle'])} PCD"
        dimensions.append(holes)
    if spec["kind"] == "angle":
        dimensions.append(f"{number(spec['thickness'])} wall")
    return " · ".join(dimensions)


def part(request, turn=None):
    example = None
    if request.get("kind") == "example":
        example = next((x for x in library.examples() if x["id"] == request.get("id", "P08")), None)
        if not example:
            raise schema.Invalid("Choose a sample from P01–P40, F01–F30 or A01–A30.")
        request = example["spec"]
    spec = schema.validate(request)
    faces = portable.triangles(spec)
    # Match the connector's Create label without changing the pinned engine or facets.
    stl = b"Create   /   units mm".ljust(80) + exchange.stl(faces)[80:]
    mesh = exchange.check_stl(stl, spec)
    nominal = schema.expected(spec)
    if len(stl) > 2 * 1024**2 or not mesh["closed_edges"]:
        raise ValueError("Export unavailable.")
    title = viewer.TITLES[spec["kind"]]
    if spec.get("slot_length"):
        title = "Slotted plate"
    if example:
        title = f"{example['id']} · {example['title']}"
    result = {
        "spec": spec,
        "title": title,
        "size": viewer.size_text(nominal["bounds_mm"]),
        "details": details(spec),
        "volume": round(nominal["volume_mm3"], 3),
        "openings": mesh["through_features"],
        "stl": b64encode(stl).decode("ascii"),
    }
    if turn is not None:
        # Rotate only the displayed copy. The checked STL stays in model coordinates.
        for _ in range(turn):
            faces = [tuple((-y, x, z) for x, y, z in face) for face in faces]
        png = preview.png(spec, faces, width=720, height=540)
        result["png"] = b64encode(png).decode("ascii")
    return result


def build(request):
    turn = request["turn"]
    if type(turn) is not int or turn not in range(4):
        raise schema.Invalid("Choose a quarter turn.")
    result = part(request["spec"], turn)
    if request.get("before"):
        result["before"] = part(request["before"])
        if result["before"]["spec"]["kind"] != result["spec"]["kind"]:
            raise schema.Invalid("Compare two versions of the same part family.")
    return result


if __name__ == "__main__":
    try:
        result = command() if sys.argv[1:] == ["--command"] else build(json.load(sys.stdin))
    except schema.Invalid as error:
        result = {"error": str(error)}
    print(json.dumps(result, allow_nan=False))

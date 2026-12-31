"""One self-contained, immutable MCP App resource and an exact, in-conversation part."""

from base64 import b64encode
from functools import cache
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

MIME = "text/html;profile=mcp-app"
ASSETS = Path(__file__).resolve().parent / "widget"
MAX_ZIP = 1024 * 1024
MAX_STL = 2 * 1024 * 1024


@cache
def html():
    page = (ASSETS / "part.html").read_text("utf-8")
    for name in ("part.css", "mesh.js", "dimensions.js", "app.js"):
        key = "<!-- " + name + " -->"
        source = (ASSETS / name).read_text("utf-8")
        if page.count(key) != 1 or any(end in source.lower() for end in ("</script", "</style")):
            raise ValueError("Invalid component source.")
        page = page.replace(key, source)
    return page


@cache
def uri():
    digest = sha256(html().encode()).hexdigest()[:16]
    return f"ui://qcam/part-{digest}.html"


def descriptor():
    return {
        "uri": uri(),
        "name": "qcam-part",
        "title": "Interactive part",
        "description": "Orbit, inspect, revise and save a checked 3D model directly in the conversation.",
        "mimeType": MIME,
    }


def resource(origin):
    # Host messages are the only I/O. No subframes, third-party scripts or model URLs.
    meta = {
        "ui": {
            "domain": origin,
            "prefersBorder": True,
            "csp": {"connectDomains": [], "resourceDomains": []},
        },
        "openai/widgetDescription": (
            "The interactive 3D part appears here with dimensions, a revision editor, "
            "before and after comparison, and STL, editable QPART and ZIP export. There is no external model URL."
        ),
        "openai/widgetPrefersBorder": True,
        "openai/widgetDomain": origin,
        "openai/widgetCSP": {"connect_domains": [], "resource_domains": []},
    }
    return {"uri": uri(), "mimeType": MIME, "text": html(), "_meta": meta}


def tool_meta():
    return {
        "ui": {"resourceUri": uri(), "visibility": ["model", "app"]},
        "openai/outputTemplate": uri(),
        "openai/widgetAccessible": True,
        "openai/toolInvocation/invoking": "Building the 3D part",
        "openai/toolInvocation/invoked": "Part ready to inspect",
        "securitySchemes": [{"type": "noauth"}],
    }


def bundle(root, report):
    """Reuse the checked STL as the render mesh. Never send HTML, URLs or base64 to model context."""
    # Preserve the pinned generator. Only the fixed 80-byte STL header and
    # the OpenSCAD comment change. Keep the exported report self-consistent.
    members = ("model.stl", "model.scad", "parameters.json", "preview.png")
    files = {name: (root / name).read_bytes() for name in members}
    if any(sha256(data).hexdigest() != report["sha256"][name] for name, data in files.items()):
        raise ValueError("Generated model changed.")
    files["model.stl"] = b"Create   /   units mm".ljust(80) + files["model.stl"][80:]
    files["model.scad"] = files["model.scad"].replace(b"// QCAM Create ", b"// Create ", 1)
    hashes = {name: sha256(data).hexdigest() for name, data in files.items()}
    revised = dict(report, sha256=hashes)
    files["report.json"] = (
        json.dumps(revised, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    ).encode()
    buffer = BytesIO()
    # The app reads the checked STL plus parameters and report from this fixed order.
    # Keep the five ASCII member names, no extra fields and no data descriptors.
    with ZipFile(buffer, mode="w") as archive:
        for name in ["model.stl", "model.scad", "parameters.json", "report.json", "preview.png"]:
            info = ZipInfo(name)
            info.external_attr = 0o100600 << 16
            archive.writestr(info, files[name], compress_type=ZIP_DEFLATED)
        stl = archive.getinfo("model.stl")
    data = buffer.getvalue()
    if len(data) > MAX_ZIP or stl.file_size > MAX_STL:
        raise ValueError("Part exceeds the inline file limit.")
    return {
        "version": 1,
        "zip": b64encode(data).decode("ascii"),
        "sha256": sha256(data).hexdigest(),
        "stl": {
            "bytes": stl.file_size,
            "compressed": stl.compress_size,
            "sha256": hashes["model.stl"],
        },
    }

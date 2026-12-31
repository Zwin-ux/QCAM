#!/usr/bin/env python3
"""QCAM Create local stdio tools. No arguments supply a path or executable."""

from base64 import b64encode
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    sys.path.insert(1, str(Path(__file__).resolve().parents[1]))

import delivery_formats as delivery
import library
import project
import schema
from studio import language

LIMIT = 65536
CURRENT = "2026-07-28"
PRIOR = ["2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"]
PROTOCOL = "io.modelcontextprotocol/"
INFO = {"name": "qcam-create", "version": project.VERSION}
CAPABILITIES = {"tools": {}, "prompts": {}}
PROMPT = {
    "name": "create_part",
    "description": "Build a dimensioned part and choose local exports.",
    "arguments": [
        {
            "name": "part",
            "description": "Example ID or complete dimensions, e.g. Build P08",
            "required": True,
        },
        {"name": "target", "description": "E.g. Blender, SolidWorks, 3MF, or all", "required": False},
    ],
}
OUTPUTS = {
    "type": "array",
    "minItems": 1,
    "maxItems": 16,
    "uniqueItems": True,
    "items": {"type": "string", "enum": [*delivery.FORMATS, *delivery.ALIASES, "all"]},
    "description": "Optional local exports. Blender uses GLB. SolidWorks uses STEP with the pinned CAD engine.",
}
CACHE = {"ttlMs": 0, "cacheScope": "private"}
ERRORS = {
    -32700: "Parse error",
    -32600: "Invalid request",
    -32601: "Method not found",
    -32602: "Invalid parameters",
    -32603: "Internal error",
    -32022: "Unsupported protocol version",
}


def listing():
    build = {
        "name": "qcam_create",
        "title": "Create a part from dimensions",
        "description": (
            "Create a new local 3D part from explicit dimensions under ~/QCAM Models. "
            "Plate requires length, width and thickness. Flange requires diameter and thickness. "
            "An angle also needs length, width, height and thickness. "
            "Choose mm or in. Omit unused features. No arbitrary code, user paths or machine control. "
            "Returns a PNG preview and a report. STEP only if checked, STL in mm."
        ),
        "inputSchema": schema.input_schema(),
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": False,
            "openWorldHint": False,
        },
    }
    lookup = {
        "name": "qcam_prd",
        "title": "Find an engineering brief",
        "description": (
            "Find a QCAM product requirements example in the offline catalog by terms or ID. "
            "P01–40 plates, F01–30 flanges, A01–30 brackets. An ID returns its prompt, "
            "proposed decision, alternative, acceptance check, and exact build parameters. "
            "Use query 'all' to browse, then page with next_page. No file changes."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["query"],
            "additionalProperties": False,
            "properties": {
                "query": {"type": "string", "minLength": 1, "maxLength": 100},
                "page": {"type": "integer", "minimum": 1, "maximum": library.PAGE_LIMIT},
            },
        },
        "annotations": {
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        },
    }
    build["inputSchema"]["properties"]["exports"] = OUTPUTS
    prompt = {
        "name": "qcam_prompt",
        "title": "Create a part from a prompt",
        "description": (
            "Build one local plate, flange or angle from a supported description or example ID. "
            "Try 'Build P08 for Blender and SolidWorks' or 'Make a plate 100 x 60 x 8 mm'. "
            "Optional edit applies to this part only, e.g. 'Set slot_length=66 units=mm'. "
            "Use exports for extra files. No network, commands, paths or machine control."
        ),
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["prompt"],
            "properties": {
                "prompt": {"type": "string", "minLength": 1, "maxLength": 1300},
                "edit": {"type": "string", "minLength": 1, "maxLength": 1300},
                "exports": OUTPUTS,
            },
        },
        "annotations": build["annotations"],
    }
    return [build, lookup, prompt]


def _text(value):
    if type(value) is not str or not value.strip() or len(value) > 1300 or not value.isprintable():
        raise schema.Invalid("Use one line of part dimensions or an example such as Build P08.")
    return value.strip()


def _formats(values):
    if type(values) is not list or not 1 <= len(values) <= 16:
        raise schema.Invalid("Choose one or more export formats.")
    selected = []
    for item in values:
        name = _text(item).casefold()
        if name == "all":
            selected.extend(f for f in delivery.FORMATS if f != "step" or project.has_step())
            continue
        name = delivery.ALIASES.get(name, name)
        if name not in delivery.FORMATS:
            raise schema.Invalid("Choose Blender, SolidWorks, all, or " + ", ".join(delivery.FORMATS) + ".")
        if name == "step" and not project.has_step():
            raise schema.Invalid(
                "For STEP use the pinned cadquery-ocp 7.7.2 environment. Other formats work offline."
            )
        selected.append(name)
    return list(dict.fromkeys(selected))


def _part(name, args):
    fields = args.copy()
    formats = _formats(fields.pop("exports")) if "exports" in fields else []
    if name == "qcam_create":
        return fields, formats
    if set(fields) - {"prompt", "edit"}:
        raise schema.Invalid("Use prompt, optional edit and exports only.")
    phrase = _text(fields.get("prompt"))
    pieces = re.split(r"\s+for\s+", phrase, flags=re.I)
    if len(pieces) == 2:
        try:
            extra = _formats(re.split(r"\s*(?:,|\band\b|\+)\s*", pieces[1].rstrip("."), flags=re.I))
        except schema.Invalid:
            # A catalog instruction can contain 'for' in the description.
            if not phrase.casefold().startswith("use qcam create."):
                raise
        else:
            formats = list(dict.fromkeys(formats + extra))
            phrase = pieces[0]
    spec = language.parse(phrase)
    if "edit" in fields:
        spec = language.parse(_text(fields["edit"]), spec)
    return spec, formats or ["glb", "qpart"]


def _deliver(path, formats):
    # Extra files live beside the original folder. Its strict inventory stays valid.
    data = delivery.exports(formats, lambda key: (path / key).read_bytes())
    folder = Path(tempfile.mkdtemp(prefix="exports-", dir=path.parent))
    try:
        for filename, blob in data.items():
            project._write(folder / filename, blob)
        project._write(folder / "exports.zip", delivery.bundle(data))
        return {
            "folder": "~/" + project.FOLDER + "/" + folder.name,
            "files": [*data, "exports.zip"],
            "mesh_units": "GLB and glTF metres, other meshes mm",
        }
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise


def _error(ident, code, extra=None):
    failure = {"code": code, "message": ERRORS[code]}
    if extra is not None:
        failure["data"] = extra
    return {"jsonrpc": "2.0", "id": ident, "error": failure}


def _success(ident, result, modern):
    if modern:
        result = dict(result, resultType="complete", _meta={PROTOCOL + "serverInfo": INFO})
    return {"jsonrpc": "2.0", "id": ident, "result": result}


def _failure(message):
    return {"isError": True, "content": [{"type": "text", "text": message}]}


def invoke(name, args):
    try:
        if name == "qcam_prd":
            if "query" not in args or set(args) - {"query", "page"}:
                raise schema.Invalid("Use one query, for example F07.")
            result = library.find(args["query"], args.get("page", 1))
            attachments = []
        elif name in ("qcam_create", "qcam_prompt"):
            spec, formats = _part(name, args)
            path, report = project.generate(spec)
            result = project.summary(path, report, desktop=True)
            if formats:
                try:
                    result["exports"] = _deliver(path, formats)
                except Exception:
                    shutil.rmtree(path, ignore_errors=True)
                    raise
            attachments = [
                {
                    "type": "image",
                    "mimeType": "image/png",
                    "data": b64encode((path / "preview.png").read_bytes()).decode("ascii"),
                }
            ]
        else:
            return _failure("Select qcam_prd, qcam_prompt or qcam_create.")
        return {
            "content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False)}] + attachments,
            "isError": False,
        }
    except schema.Invalid as exc:
        return _failure(str(exc))
    except Exception:
        return _failure(
            "QCAM could not finish the request. Check the package, geometry environment and output folder."
        )


def _object(value):
    return type(value) is dict


def _version(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value)


def _client(value):
    return _object(value) and all(isinstance(value.get(k), str) for k in ("name", "version"))


class Connection:
    def __init__(self):
        self.legacy = False

    def reply(self, request):
        if not _object(request) or request.get("jsonrpc") != "2.0":
            return _error(None, -32600)
        if "id" not in request:
            if (
                type(request.get("method")) is not str
                or set(request) - {"jsonrpc", "method", "params"}
                or not _object(request.get("params", {}))
            ):
                return _error(None, -32600)
            # Ignore notifications, including method names resembling a write request.
            return None
        ident = request["id"]
        if not (
            (type(ident) is int and abs(ident) < 2**53)
            or (type(ident) is str and len(ident) <= 128 and ident.isprintable())
        ):
            return _error(None, -32600)
        params, method = request.get("params", {}), request.get("method")
        if type(method) is not str or set(request) - {"jsonrpc", "method", "params", "id"}:
            return _error(ident, -32600)
        if not _object(params) or not _object(params.get("_meta", {})):
            return _error(ident, -32602)
        params = params.copy()
        meta = params.pop("_meta", {})
        modern = method == "server/discover" or any(
            PROTOCOL + k in meta for k in ("protocolVersion", "clientCapabilities", "clientInfo")
        )
        if modern:
            version = meta.get(PROTOCOL + "protocolVersion")
            if (
                not _version(version)
                or not _object(meta.get(PROTOCOL + "clientCapabilities"))
                or (PROTOCOL + "clientInfo" in meta and not _client(meta[PROTOCOL + "clientInfo"]))
            ):
                return _error(ident, -32602)
            if version != CURRENT:
                return _error(ident, -32022, {"requested": version, "supported": [CURRENT] + PRIOR})
        if method == "initialize" and not modern:
            v = params.get("protocolVersion")
            if (
                self.legacy
                or not _version(v)
                or not _client(params.get("clientInfo"))
                or not _object(params.get("capabilities"))
                or set(params) - {"clientInfo", "capabilities", "protocolVersion"}
            ):
                return _error(ident, -32602)
            self.legacy = True
            result = {
                "protocolVersion": v if v in PRIOR else PRIOR[0],
                "capabilities": CAPABILITIES,
                "serverInfo": INFO,
            }
        elif method == "server/discover" and not params:
            result = dict(CACHE, supportedVersions=[CURRENT] + PRIOR, capabilities=CAPABILITIES)
        elif method == "ping" and not modern and not params:
            result = {}
        elif not (modern or self.legacy):
            return _error(ident, -32602)
        elif method == "prompts/list" and not params:
            result = dict(CACHE if modern else {}, prompts=[PROMPT])
        elif method == "prompts/get":
            args = params.get("arguments")
            if (
                set(params) != {"name", "arguments"}
                or params["name"] != PROMPT["name"]
                or not _object(args)
                or set(args) - {"part", "target"}
            ):
                return _error(ident, -32602)
            try:
                query = {"prompt": _text(args.get("part"))}
                if "target" in args:
                    query["exports"] = _formats([args["target"]])
                _part("qcam_prompt", query)
            except (ValueError, TypeError, OverflowError, RecursionError):
                return _error(ident, -32602)
            message = (
                "Create this local part with qcam_prompt and show the preview and export folder. "
                + json.dumps(query)
            )
            result = {"messages": [{"role": "user", "content": {"type": "text", "text": message}}]}
        elif method == "tools/list":
            if params:
                return _error(ident, -32602)
            result = dict(CACHE if modern else {}, tools=listing())
        elif method == "tools/call":
            name, args = params.get("name"), params.get("arguments", {})
            if (
                set(params) - {"name", "arguments"}
                or not _object(args)
                or name not in ("qcam_prd", "qcam_create", "qcam_prompt")
            ):
                return _error(ident, -32602)
            result = invoke(name, args)
        else:
            return _error(ident, -32601)
        return _success(ident, result, modern)


def _constant(_):
    raise ValueError("Invalid number.")


def process(source, sink):
    connection = Connection()
    while True:
        data = source.readline(LIMIT + 1)
        if not data:
            break
        if len(data) > LIMIT:
            while data and not data.endswith(b"\n"):
                data = source.readline(LIMIT + 1)
            response = _error(None, -32700)
        else:
            try:
                value = json.loads(
                    data.decode("utf-8"), object_pairs_hook=schema._unique, parse_constant=_constant
                )
                response = connection.reply(value)
            except (ValueError, RecursionError, OverflowError):
                response = _error(None, -32700)
            except Exception:
                response = _error(None, -32603)
        if response is not None:
            sink.write(json.dumps(response, separators=(",", ":"), allow_nan=False).encode("ascii") + b"\n")
            sink.flush()


if __name__ == "__main__":
    os.umask(0o077)
    try:
        process(sys.stdin.buffer, sys.stdout.buffer)
    except BrokenPipeError:
        pass

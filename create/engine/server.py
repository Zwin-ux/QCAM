#!/usr/bin/env python3
"""QCAM Create local stdio tools. No arguments supply a path or executable."""

from base64 import b64encode
import json
import os
from pathlib import Path
import re
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import library
import project
import schema

LIMIT = 65536
CURRENT = "2026-07-28"
PRIOR = ["2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"]
PROTOCOL = "io.modelcontextprotocol/"
INFO = {"name": "qcam-create", "version": project.VERSION}
CAPABILITIES = {"tools": {}}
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
        "title": "Create a QCAM part",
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
    return [build, lookup]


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
        elif name == "qcam_create":
            path, report = project.generate(args)
            result = project.summary(path, report, desktop=True)
            attachments = [
                {
                    "type": "image",
                    "mimeType": "image/png",
                    "data": b64encode((path / "preview.png").read_bytes()).decode("ascii"),
                }
            ]
        else:
            return _failure("Select qcam_prd or qcam_create.")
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
        elif method == "tools/list":
            if params:
                return _error(ident, -32602)
            result = dict(CACHE if modern else {}, tools=listing())
        elif method == "tools/call":
            name, args = params.get("name"), params.get("arguments", {})
            if (
                set(params) - {"name", "arguments"}
                or not _object(args)
                or name not in ("qcam_prd", "qcam_create")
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

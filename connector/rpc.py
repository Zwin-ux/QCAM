"""Stateless JSON-RPC binding for legacy and modern MCP clients."""

from base64 import b64decode
import json
import math
import re

import component
from parts import BRIEF, MODEL, schema, tools

CURRENT = "2026-07-28"
PRIOR = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
NS = "io.modelcontextprotocol/"
SERVER = {"name": "qcam-create", "title": "QCAM Create", "version": "0.2.0"}
CAPABILITIES = {"tools": {}, "resources": {}}
CACHE = {"ttlMs": 0, "cacheScope": "private"}
MESSAGES = {
    -32700: "Parse error",
    -32600: "Invalid request",
    -32601: "Method not found",
    -32602: "Invalid parameters",
    -32603: "Internal error",
    -32002: "Resource not found",
    -32020: "Header mismatch",
    -32022: "Unsupported protocol version",
}


def _number(text):
    value = float(text)
    if not math.isfinite(value):
        raise ValueError
    return value


def _id(value):
    if type(value) is int:
        return abs(value) < 2**53
    return isinstance(value, str) and len(value) <= 128 and value.isprintable()


def _client(info):
    return type(info) is dict and all(isinstance(info.get(key), str) for key in ("name", "version"))


def _match_name(header, expected):
    if not header or not header.isascii() or not header.isprintable() or header.strip() != header:
        return False
    if header.startswith("=?base64?"):
        if not header.endswith("?="):
            return False
        try:
            header = b64decode(header[9:-2], validate=True).decode("utf-8")
        except ValueError:
            return False
    return header == expected


def error(code, ident=None, *, status=400, data=None):
    detail = {"code": code, "message": MESSAGES[code]}
    if data is not None:
        detail["data"] = data
    return status, {"jsonrpc": "2.0", "id": ident, "error": detail}


def respond(env, body, service):
    try:
        request = json.loads(
            body.decode("utf-8"),
            object_pairs_hook=schema._unique,
            parse_float=_number,
            parse_constant=_number,
        )
    except (ValueError, OverflowError, RecursionError):
        return error(-32700)
    if (
        type(request) is not dict
        or request.get("jsonrpc") != "2.0"
        or set(request) - {"jsonrpc", "id", "method", "params"}
    ):
        return error(-32600)
    method = request.get("method")
    params = request.get("params", {})
    if (
        not isinstance(method, str)
        or not re.fullmatch(r"[A-Za-z0-9_./$-]{1,128}", method)
        or type(params) is not dict
        or type(params.get("_meta", {})) is not dict
    ):
        return error(-32600)
    if "id" not in request:
        # Notifications never dispatch tools, including a tools/call without an id.
        return 202, None
    ident = request["id"]
    if not _id(ident):
        return error(-32600)
    meta = params.pop("_meta", {})
    requested = meta.get(NS + "protocolVersion")
    header = env.get("HTTP_MCP_PROTOCOL_VERSION")
    modern = (
        method == "server/discover"
        or header == CURRENT
        or any(NS + k in meta for k in ("protocolVersion", "clientCapabilities", "clientInfo"))
    )
    if modern:
        if not requested or header != requested or env.get("HTTP_MCP_METHOD") != method:
            return error(-32020, ident)
        name = env.get("HTTP_MCP_NAME")
        if method in ("tools/call", "prompts/get", "resources/read"):
            if not _match_name(name, params.get("uri" if method == "resources/read" else "name")):
                return error(-32020, ident)
        elif name is not None:
            return error(-32020, ident)
        if requested != CURRENT:
            if not isinstance(requested, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", requested):
                return error(-32602, ident)
            return error(-32022, ident, data={"requested": requested, "supported": [CURRENT, *PRIOR]})
        if type(meta.get(NS + "clientCapabilities")) is not dict or (
            NS + "clientInfo" in meta and not _client(meta[NS + "clientInfo"])
        ):
            return error(-32602, ident)
    elif header is not None and header not in PRIOR:
        return error(-32022, ident, data={"supported": [CURRENT, *PRIOR]})
    elif "HTTP_MCP_METHOD" in env and env["HTTP_MCP_METHOD"] != method:
        return error(-32020, ident)
    elif "HTTP_MCP_NAME" in env and not _match_name(env["HTTP_MCP_NAME"], params.get("name")):
        return error(-32020, ident)
    if method == "initialize" and not modern:
        version = params.get("protocolVersion")
        if (
            not isinstance(version, str)
            or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", version)
            or type(params.get("capabilities")) is not dict
            or not _client(params.get("clientInfo"))
        ):
            return error(-32602, ident)
        result = dict(
            protocolVersion=version if version in PRIOR else PRIOR[0],
            capabilities=CAPABILITIES,
            serverInfo=SERVER,
        )
    elif method == "server/discover" and not params:
        result = dict(CACHE, supportedVersions=[CURRENT, *PRIOR], capabilities=CAPABILITIES)
    elif method == "ping" and not params and not modern:
        result = {}
    elif method in ("resources/list", "resources/templates/list"):
        if params and params != {"cursor": ""}:
            return error(-32602, ident)
        listing = (
            {"resources": [component.descriptor()]}
            if method == "resources/list"
            else {"resourceTemplates": []}
        )
        result = dict(CACHE if modern else {}, **listing)
    elif method == "resources/read":
        if set(params) != {"uri"} or not isinstance(params["uri"], str):
            return error(-32602, ident)
        if params["uri"] != component.uri():
            return error(-32002, ident, status=200)
        result = dict(CACHE if modern else {}, contents=[component.resource(service.origin)])
    elif method == "tools/list":
        if params and params != {"cursor": ""}:
            return error(-32602, ident)
        result = dict(CACHE if modern else {}, tools=tools())
    elif method == "tools/call":
        name, args = params.get("name"), params.get("arguments", {})
        if name not in (BRIEF, MODEL) or type(args) is not dict or set(params) - {"name", "arguments"}:
            return error(-32602, ident)
        result = service.call(name, args)
    else:
        return error(-32601, ident, status=404 if modern else 200)
    if modern:
        result = dict(
            result, resultType="complete", _meta={**result.get("_meta", {}), NS + "serverInfo": SERVER}
        )
    return 200, {"jsonrpc": "2.0", "id": ident, "result": result}

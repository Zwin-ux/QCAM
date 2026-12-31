"""QCAM Create. Single-process, bounded, stateless MCP with inline 3D parts."""

from http import HTTPStatus
import json
import os
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit

from waitress import serve

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import pages
from delivery import Budget
from parts import Parts
import rpc

MAX_BODY = 65536
JSON = "application/json"
PLAIN = "text/plain; charset=utf-8"
NO_MATCH = b"Not found."
BUSY = (429, PLAIN, b"Service busy. Try again in one minute.", {"Retry-After": "60"})
SITE_CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; "
    "form-action 'none'; frame-src 'none'; frame-ancestors 'none'; base-uri 'none'"
)
WEB_CLIENTS = {"https://chatgpt.com", "https://claude.ai", "https://grok.com"}


def json_data(data):
    return json.dumps(data, ensure_ascii=True, allow_nan=False, separators=(",", ":")).encode("ascii")


def _is_origin(text):
    # An explicit local address is permitted only for the loopback test harness.
    label = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
    return len(text) <= 261 and re.fullmatch(
        rf"https://(?:{label}\.)+[a-z]{{2,63}}|http://127\.0\.0\.1:[0-9]{{1,5}}", text
    )


def _body(env, expected):
    if env.get("CONTENT_TYPE", "").split(";", 1)[0].strip().lower() != expected:
        return 415, b"Unsupported media type."
    if env.get("HTTP_CONTENT_ENCODING", "identity").lower() != "identity":
        return 415, b"Unsupported content encoding."
    value = env.get("CONTENT_LENGTH", "")
    if not re.fullmatch(r"[0-9]{1,10}", value):
        return 411, b"Content length required."
    size = int(value)
    if size > MAX_BODY:
        return 413, b"Request too large."
    data = env["wsgi.input"].read(size)
    if not data or len(data) != size:
        return 400, b"Invalid body."
    return 0, data


class Application:
    def __init__(self, origin, challenge=None):
        if not _is_origin(origin):
            raise ValueError("Use the service's HTTPS origin.")
        self.origin = origin
        self.host = urlsplit(origin).netloc
        self.parts = Parts(origin)
        self.public = pages.pages(origin, challenge)
        self.requests = Budget(180, 180)
        self.bytes = Budget(16 * 1024**2, 2 * 1024**2)

    def __call__(self, env, start_response):
        head = env.get("REQUEST_METHOD") == "HEAD"
        try:
            status, mime, value, extra = self.route(env)
            body = json_data(value) if mime == JSON and value is not None else value or b""
            if not head and len(body) > 1024 and not self.bytes.take(len(body)):
                status, mime, body, extra = BUSY
        except Exception:
            # Do not echo a prompt, file, request path, stack trace or private token on failure.
            status, mime, body, extra = 500, PLAIN, b"Create could not complete that request.", {}
        headers = {
            "Content-Type": mime,
            "Content-Length": str(len(body)),
            "Cache-Control": "private, no-store",
            "Referrer-Policy": "no-referrer",
            "X-Content-Type-Options": "nosniff",
            "X-Robots-Tag": "noindex, nofollow",
            "X-Frame-Options": "DENY",
            "Content-Security-Policy": SITE_CSP,
            "Permissions-Policy": "geolocation=(), camera=(), microphone=()",
            **extra,
        }
        start_response(f"{status} {HTTPStatus(status).phrase}", list(headers.items()))
        return [b"" if head else body]

    def route(self, env):
        path = env.get("PATH_INFO", "")
        method = env.get("REQUEST_METHOD", "")
        origin = env.get("HTTP_ORIGIN")
        if origin is not None and origin != self.origin and not (path == "/mcp" and origin in WEB_CLIENTS):
            return 403, PLAIN, b"Origin not allowed.", {}
        if path == "/healthz" and method in ("GET", "HEAD"):
            return 200, PLAIN, b"ok\n", {}
        if env.get("HTTP_HOST", "").lower() != self.host:
            return 421, PLAIN, b"Unexpected host.", {}
        if not self.requests.take():
            return 429, PLAIN, b"Please retry in one minute.", {"Retry-After": "60"}
        if path == "/mcp":
            if method != "POST":
                return 405, PLAIN, b"Use an MCP client to send requests.", {"Allow": "POST"}
            status, data = _body(env, JSON)
            if status:
                return status, PLAIN, data, {}
            # Reject new work cheaply if we cannot send even a minimal large reply.
            if not self.bytes.take(1025, check_only=True):
                return BUSY
            status, result = rpc.respond(env, data, self.parts)
            return status, JSON, result, {}
        if path not in self.public:
            return 404, PLAIN, NO_MATCH, {}
        if method not in ("GET", "HEAD"):
            return 405, PLAIN, b"Method not allowed.", {"Allow": "GET, HEAD"}
        mime, body = self.public[path]
        return 200, mime, body, {}


def run():
    # Production reads the assigned Railway hostname only. Do not trust proxy headers or request Host.
    os.umask(0o077)
    domain = os.environ.get("RAILWAY_PUBLIC_DOMAIN")
    port = int(os.environ.get("PORT", "8080"))
    origin = "https://" + domain if domain else f"http://127.0.0.1:{port}"
    app = Application(origin, os.environ.get("QCAM_OPENAI_CHALLENGE"))
    serve(
        app,
        host="0.0.0.0" if domain else "127.0.0.1",
        port=port,
        threads=5,
        connection_limit=48,
        max_request_body_size=MAX_BODY,
        max_request_header_size=16384,
        channel_timeout=30,
        outbuf_overflow=12 * 1024**2,
        channel_request_lookahead=0,
        expose_tracebacks=False,
        clear_untrusted_proxy_headers=True,
        log_socket_errors=False,
        ident="QCAM",
    )


if __name__ == "__main__":
    run()

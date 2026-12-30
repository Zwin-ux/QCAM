#!/usr/bin/env python3
"""Check the QCAM plugin wire contract using numeric Unix-socket fixtures."""
import argparse
from contextlib import contextmanager, suppress
import json
import os
from pathlib import Path
import select
import shutil
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

ROOT = Path(__file__).resolve().parents[1]
VERSION = "2026-07-28"
LEGACY = "2025-11-25"
META_VERSION = "io.modelcontextprotocol/protocolVersion"
META_CAPS = "io.modelcontextprotocol/clientCapabilities"
META_CLIENT = "io.modelcontextprotocol/clientInfo"
UI_EXTENSION = "io.modelcontextprotocol/ui"
APP_MIME = "text/html;profile=mcp-app"
APP_URI = "ui://qcam/review.html"
CLIENT = {"name": "qcam-protocol-check", "version": "1"}
MARKER = "QCAM_PROTOCOL_ONLY"
WAIT = 5
REVIEW_LIMIT = 4096
STDOUT_LIMIT = 256 * 1024

SCHEMA = {"schema": "qcam.review/1"}
DESIGN = dict(SCHEMA, kind="design", faces=9, features=5, through_holes=2,
              blind_holes=1, slots=1, other_features=1)
CAM = dict(SCHEMA, kind="cam", features=7, full=3, partial=2, unresolved=1,
           unsupported=1, unclassified_faces=2, first_issue=2, first_status="partial")
EMPTY_CAM = dict(CAM, features=0, full=0, partial=0, unresolved=0, unsupported=0,
                 first_issue=0, first_status="none")
ORIGINAL = dict(lines=12, last_line=12, events=6, motions=3, ended=True,
                blocker=None, warnings=0, unassessed_lines=0)
WORKING = dict(ORIGINAL, last_line=8, events=4, motions=2, ended=False,
               blocker={"line": 9, "code": "unsupported"}, warnings=1, unassessed_lines=4)
MILL = dict(SCHEMA, kind="mill", original=ORIGINAL, working=WORKING)


def require(condition, label):
    if not condition:
        raise AssertionError(label)


def wire(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=True).encode("ascii")


class Rpc:
    """One bounded stdio connection to the exact Node entry under test."""

    def __init__(self, node, server, home, cwd):
        env = {"HOME": str(home), "TMPDIR": str(cwd), "LANG": "C"}
        self.process = subprocess.Popen(
            [str(node), str(server)], cwd=cwd, env=env, stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        )
        self.pending = bytearray()
        self.sequence = 0
        self.modern = True

    def __enter__(self):
        return self

    def __exit__(self, kind, _value, _traceback):
        clean_exit = kind is None
        try:
            if clean_exit:
                self.process.stdin.close()
                self.process.stdin = None
                require(not self.pending, "Unsolicited output on stdout")
                require(select.select([self.process.stdout], [], [], WAIT)[0],
                        "Node kept stdout open after stdin EOF")
                require(os.read(self.process.stdout.fileno(), 1) == b"",
                        "Unsolicited output or logs on stdout")
                require(self.process.wait(timeout=WAIT) == 0, "Node did not exit cleanly on stdin EOF")
        finally:
            if self.process.poll() is None:
                self.process.kill()
            if self.process.stdin is not None:
                with suppress(BrokenPipeError):
                    self.process.stdin.close()
            self.process.stdout.close()
            self.process.wait(timeout=WAIT)

    def send(self, method, params=None, *, notification=False, meta=None):
        params = dict(params or {})
        if self.modern:
            params["_meta"] = meta if meta is not None else request_meta()
        message = {"jsonrpc": "2.0", "method": method, "params": params}
        if not notification:
            self.sequence += 1
            message["id"] = self.sequence
        self.write(wire(message) + b"\n")
        return message.get("id")

    def write(self, data):
        self.process.stdin.write(data)
        self.process.stdin.flush()

    def receive(self, request_id, label):
        deadline = time.monotonic() + WAIT
        while b"\n" not in self.pending:
            remaining = max(0, deadline - time.monotonic())
            require(select.select([self.process.stdout], [], [], remaining)[0],
                    f"{label}: no stdio response before deadline")
            chunk = os.read(self.process.stdout.fileno(), 32768)
            require(chunk, f"{label}: unexpected stdout EOF")
            self.pending.extend(chunk)
            require(len(self.pending) <= STDOUT_LIMIT, f"{label}: stdout frame too large")
        line, _, self.pending = self.pending.partition(b"\n")
        try:
            response = json.loads(line)
        except (UnicodeError, ValueError):
            raise AssertionError(f"{label}: stdout is not newline-delimited JSON") from None
        require(isinstance(response, dict) and response.get("jsonrpc") == "2.0",
                f"{label}: invalid RPC envelope")
        require("id" in response and type(response["id"]) is type(request_id)
                and response["id"] == request_id, f"{label}: wrong reply ID")
        require(("result" in response) != ("error" in response), f"{label}: invalid reply body")
        require(MARKER.encode("ascii") not in line, f"{label}: echoed untrusted input")
        if self.modern and "result" in response:
            require(isinstance(response["result"], dict)
                    and response["result"].get("resultType") == "complete",
                    f"{label}: missing modern complete result")
        return response

    def call(self, method, params=None, **options):
        return self.receive(self.send(method, params, **options), method)

    def tool(self, name, arguments):
        return self.call("tools/call", {"name": name, "arguments": arguments})


def request_meta(*, version=VERSION, widget=False):
    capabilities = {"extensions": {UI_EXTENSION: {"mimeTypes": [APP_MIME]}}} if widget else {}
    return {META_VERSION: version, META_CAPS: capabilities, META_CLIENT: CLIENT}


def result(reply, label):
    value = reply.get("result")
    require(isinstance(value, dict), f"{label}: expected a result")
    return value


def error(reply, label, *, code=None):
    value = reply.get("error")
    if value is None and code is None:
        failure = reply.get("result", {})
        require(failure.get("isError") is True and "structuredContent" not in failure,
                f"{label}: expected failure without structured content")
        return text_content(failure, label)
    require(isinstance(value, dict) and type(value.get("code")) is int
            and (code is None or value["code"] == code)
            and isinstance(value.get("message"), str) and value["message"],
            f"{label}: expected JSON-RPC error")
    return value["message"]


def text_content(value, label):
    content = value.get("content")
    require(isinstance(content, list) and content, f"{label}: missing text fallback")
    require(all(isinstance(item, dict) and item.get("type") == "text"
                and isinstance(item.get("text"), str) and item["text"].strip()
                for item in content), f"{label}: expected only nonempty text blocks")
    return " ".join(item["text"] for item in content).lower()


def approved(reply, expected, label):
    value = result(reply, label)
    require(value.get("isError", False) is False, f"{label}: reported a tool error")
    require(value.get("structuredContent") == expected, f"{label}: unexpected structured content")
    require(json.loads(value["content"][-1]["text"]) == expected, f"{label}: wrong legacy text data")
    return text_content(value, label)


def cache_fields(value, label):
    require(type(value.get("ttlMs")) is int and value["ttlMs"] >= 0
            and value.get("cacheScope") in ("public", "private"),
            f"{label}: missing modern cache metadata")


def tools_list(reply):
    listed = result(reply, "list tools").get("tools", [])
    names = {tool["name"] for tool in listed}
    require(len(listed) == 2 and names == {"qcam_review", "qcam_compare"}, "Unexpected tools")
    for tool in listed:
        schema = tool["inputSchema"]
        expected = {"before", "after"} if tool["name"] == "qcam_compare" else set()
        require(schema.get("type") == "object" and schema.get("additionalProperties") is False
                and set(schema.get("properties", {})) == expected
                and set(schema.get("required", [])) == expected, f"{tool['name']}: open schema")
        require(tool.get("annotations", {}).get("readOnlyHint") is True,
                f"{tool['name']}: missing read-only annotation")
    return listed


def current_protocol(rpc):
    # Start without initialize to catch an accidental handshake dependency.
    discovery = result(rpc.call("server/discover"), "discover")
    require(VERSION in discovery.get("supportedVersions", ()), "Current version not discoverable")
    capabilities = discovery.get("capabilities", {})
    require("tools" in capabilities, "Discovery did not advertise tools")
    cache_fields(discovery, "discover")
    listing_reply = rpc.call("tools/list")
    listed = tools_list(listing_reply)
    cache_fields(result(listing_reply, "list tools"), "list tools")
    error(rpc.call("tools/list", meta={META_VERSION: VERSION}),
          "missing per-request capabilities", code=-32602)
    unsupported = rpc.call("tools/list", meta=request_meta(version="1900-01-01"))
    error(unsupported, "unsupported per-request version", code=-32022)
    detail = unsupported["error"].get("data", {})
    require(VERSION in detail.get("supported", []) and detail.get("requested") == "1900-01-01",
            "Unsupported version error did not identify supported and requested versions")
    return capabilities, listed


def malformed_stdio(rpc):
    rpc.write(b"{malformed\n")
    error(rpc.receive(None, "malformed RPC JSON"), "malformed RPC JSON", code=-32700)
    # A syntactically valid large line must not consume unbounded stdio memory.
    message = {"jsonrpc": "2.0", "id": "oversized-test", "method": "tools/list",
               "params": {"_meta": request_meta()}}
    rpc.write(wire(message) + b" " * (32 * 1024) + b"\n")
    error(rpc.receive(None, "oversized RPC frame"), "oversized RPC frame", code=-32700)
    tools_list(rpc.call("tools/list"))


def optional_app(rpc, capabilities, plain_tools, sentinel):
    meta = request_meta(widget=True)
    listed = tools_list(rpc.call("tools/list", meta=meta))
    ui_tools = [tool for tool in listed if tool.get("_meta", {}).get("ui", {}).get("resourceUri")]
    require(not any(tool.get("_meta", {}).get("ui") for tool in plain_tools),
            "Text-only client received an app reference")
    require(len(ui_tools)==len(listed) and "resources" in capabilities
            and UI_EXTENSION in capabilities.get("extensions", {}), "Missing built-in plugin viewer")
    if ui_tools:
        require(ui_tools and all(tool["_meta"]["ui"]["resourceUri"] == APP_URI for tool in ui_tools),
                "Wrong app tool resource URI")
        resources = result(rpc.call("resources/list", meta=meta), "list app resources")
        cache_fields(resources, "list app resources")
        published = resources.get("resources", [])
        require(len(published) == 1 and published[0].get("uri") == APP_URI,
                "Unexpected resource listing")
        value = result(rpc.call("resources/read", {"uri": APP_URI}, meta=meta), "app resource")
        cache_fields(value, "app resource")
        contents = value.get("contents", [])
        require(len(contents) == 1 and contents[0].get("uri") == APP_URI
                and contents[0].get("mimeType") == APP_MIME
                and "<html" in contents[0].get("text", "").lower(), "Invalid app HTML resource")
        error(rpc.call("resources/read", {"uri": APP_URI}), "app resource without capability")
        plain = tools_list(rpc.call("tools/list"))
        require(not any(tool.get("_meta", {}).get("ui") for tool in plain),
                "An earlier request leaked per-request app support")
    for uri in (sentinel.as_uri(), "https://qcam.invalid:65536/review.html"):
        error(rpc.call("resources/read", {"uri": uri}, meta=meta), "arbitrary resource URI")


@contextmanager
def listener(path):
    require(len(os.fsencode(path)) < 104, "Fixture exceeded macOS sockaddr_un limit")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as endpoint:
        endpoint.bind(str(path))
        path.chmod(0o600)
        endpoint.listen(8)
        endpoint.settimeout(WAIT)
        yield endpoint


def no_connection(endpoint, label):
    require(not select.select([endpoint], [], [], 0)[0], f"{label}: unexpected socket access")


def served_review(rpc, endpoint, data, *, clean_eof=True):
    request_id = rpc.send("tools/call", {"name": "qcam_review", "arguments": {}})
    connection, _ = endpoint.accept()
    with connection:
        connection.settimeout(WAIT)
        connection.sendall(data)
        if clean_eof:
            connection.shutdown(socket.SHUT_WR)
        reply = rpc.receive(request_id, "socket review")
        require(connection.recv(1) == b"", "Plugin wrote a request to the passive endpoint")
    return reply


def invalid_summaries():
    missing = dict(DESIGN)
    del missing["slots"]
    return (
        ("missing key", missing),
        ("unknown kind", dict(DESIGN, kind=MARKER)),
        ("wrong schema", dict(DESIGN, schema="qcam.review/2")),
        ("extra key", dict(DESIGN, note=MARKER)),
        ("zero design faces", dict(DESIGN, faces=0)),
        ("count overflow", dict(DESIGN, faces=10_000_001)),
        ("boolean count", dict(DESIGN, faces=True)),
        ("fractional count", dict(DESIGN, faces=1.5)),
        ("negative count", dict(DESIGN, faces=-1)),
        ("design count mismatch", dict(DESIGN, features=4)),
        ("CAM count mismatch", dict(CAM, full=4)),
        ("CAM first issue too late", dict(CAM, first_issue=5)),
        ("CAM first issue missing", dict(CAM, first_issue=0)),
        ("CAM wrong first status", dict(CAM, first_status="full")),
        ("CAM first status absent from counts",
         dict(CAM, first_status="unsupported", unsupported=0, unresolved=2)),
        ("empty CAM with issue", dict(EMPTY_CAM, first_issue=1, first_status="partial")),
        ("Mill too many lines", dict(MILL, working=dict(WORKING, lines=50_001))),
        ("Mill zero lines", dict(MILL, working=dict(WORKING, lines=0))),
        ("Mill last line too high", dict(MILL, working=dict(WORKING, last_line=13))),
        ("Mill excess motion count", dict(MILL, working=dict(WORKING, motions=5))),
        ("Mill nonboolean end flag", dict(MILL, working=dict(WORKING, ended=0))),
        ("Mill excess unassessed lines", dict(MILL, working=dict(WORKING, unassessed_lines=13))),
        ("Mill uncovered range excludes blocker", dict(MILL, working=dict(WORKING, unassessed_lines=3))),
        ("Mill uncovered without blocker", dict(MILL, working=dict(WORKING, blocker=None))),
        ("Mill late blocker", dict(MILL, working=dict(WORKING, blocker={"line": 10, "code": "invalid"}))),
        ("Mill unsupported after end", dict(MILL, working=dict(WORKING, ended=True))),
        ("Mill after_end without end", dict(MILL, working=dict(WORKING, blocker={"line": 9, "code": "after_end"}))),
        ("Mill end without event", dict(MILL, original=dict(ORIGINAL, motions=6))),
        ("Mill warnings without motions", dict(MILL, working=dict(WORKING, motions=0))),
        ("Mill events before first row", dict(MILL, working=dict(
            WORKING, last_line=0, unassessed_lines=12, blocker={"line": 1, "code": "limit"}))),
        ("Mill nested extra key", dict(MILL, working=dict(WORKING, path=MARKER))),
        ("Mill blocker out of range", dict(MILL, working=dict(WORKING, blocker={"line": 13, "code": "invalid"}))),
        ("Mill blocker unknown", dict(MILL, working=dict(WORKING, blocker={"line": 9, "code": MARKER}))),
        ("Mill blocker extra key", dict(MILL, working=dict(WORKING, blocker={"line": 9, "code": "invalid", "text": MARKER}))),
    )


def unavailable(reply, label, default_error):
    require(error(reply, label) == default_error, f"{label}: disclosed details about an unavailable review")


def socket_payloads(rpc, endpoint, default_error):
    for summary, label in (
        (DESIGN, "design"), (dict(DESIGN, faces=10_000_000), "design upper count"),
        (CAM, "CAM"), (EMPTY_CAM, "empty CAM"), (MILL, "Mill"),
    ):
        text = approved(served_review(rpc, endpoint, wire(summary) + b"\n"), {"summary": summary}, label)
        require("qcam" in text and "unassessed" in text, f"{label}: missing review guidance or limitations")
    for side, marker in (
        (WORKING, "unassessed"), (dict(ORIGINAL, ended=False), "missing"),
        (dict(WORKING, ended=True, blocker={"line": 9, "code": "after_end"}), "seen"),
        (dict(WORKING, ended=True, blocker={"line": 9, "code": "limit"}), "seen"),
    ):
        summary = dict(MILL, working=side)
        text = approved(served_review(rpc, endpoint, wire(summary) + b"\n"), {"summary": summary}, marker)
        require("end marker " + marker in text.split("working.")[-1], "Incorrect working end marker")
    compact = wire(DESIGN)
    boundary = compact + b" " * (REVIEW_LIMIT - len(compact) - 1) + b"\n"
    approved(served_review(rpc, endpoint, boundary), {"summary": DESIGN}, "4096-byte response")
    for label, raw in (
        ("missing newline", compact),
        ("second frame", compact + b"\n" + compact + b"\n"),
        ("extra newline", compact + b"\n\n"),
        ("bytes after final newline", compact + b"\n "),
        ("non-ASCII bytes", b"\xef\xbb\xbf" + compact + b"\n"),
        ("invalid JSON", b'{"schema":' + MARKER.encode() + b'}\n'),
        ("duplicate key", compact[:-1] + b',"faces":9}\n'),
        ("oversized payload", b" " + boundary),
        ("empty grant", b""),
    ):
        unavailable(served_review(rpc, endpoint, raw), label, default_error)
    unavailable(served_review(rpc, endpoint, compact + b"\n", clean_eof=False),
                "grant timeout without EOF", default_error)
    for label, invalid in invalid_summaries():
        unavailable(served_review(rpc, endpoint, wire(invalid) + b"\n"), label, default_error)


def denied_and_comparisons(rpc, endpoint, sentinel):
    invalid_review = (
        {"path": str(sentinel)}, {"url": "https://qcam.invalid:65536/" + MARKER},
        {"token": MARKER}, {"authorization": MARKER}, {"command": MARKER},
        {"selector": MARKER}, {"input": MARKER * 600}, [], "bad", None,
    )
    for args in invalid_review:
        error(rpc.tool("qcam_review", args), "unexpected tool arguments")
        no_connection(endpoint, "invalid qcam_review")
    for name in ("qcam_grant", "qcam_export", "qcam_run"):
        error(rpc.tool(name, {}), "unknown tool")
    for method in ("auth/login", "roots/list", "sampling/createMessage"):
        error(rpc.call(method), "unexpected RPC method", code=-32601)
    no_connection(endpoint, "unknown method or tool")

    for before, after in ((DESIGN, dict(DESIGN, faces=10)), (CAM, EMPTY_CAM),
                          (MILL, dict(MILL, working=ORIGINAL))):
        arguments = {"before": before, "after": after}
        text = approved(rpc.tool("qcam_compare", arguments), arguments, f"{before['kind']} comparison")
        require("identity" in text and "qcam" in text, "Comparison omitted the source identity limitation")
        no_connection(endpoint, "valid comparison")
    for label, args in (
        ("mixed kinds", {"before": DESIGN, "after": CAM}),
        ("missing baseline", {"after": DESIGN}),
        ("invalid after", {"before": CAM, "after": dict(CAM, first_issue=0)}),
        ("extra comparison argument", {"before": DESIGN, "after": DESIGN, "note": MARKER}),
        ("nonobject comparison", []),
    ):
        error(rpc.tool("qcam_compare", args), label)
        no_connection(endpoint, label)
    counterparts = {"design": DESIGN, "cam": CAM, "mill": MILL}
    for label, invalid in invalid_summaries():
        same_kind = counterparts.get(invalid.get("kind"), DESIGN)
        error(rpc.tool("qcam_compare", {"before": invalid, "after": same_kind}), label)
        no_connection(endpoint, label)


def replaced_listener(rpc, endpoint, path, default_error):
    request_id = rpc.send("tools/call", {"name": "qcam_review", "arguments": {}})
    connection, _ = endpoint.accept()
    retired = path.with_name("retired.sock")
    with connection:
        connection.settimeout(WAIT)
        path.rename(retired)
        try:
            with listener(path) as replacement:
                with suppress(BrokenPipeError, ConnectionResetError):
                    connection.sendall(wire(DESIGN) + b"\n")
                with suppress(OSError):
                    connection.shutdown(socket.SHUT_WR)
                unavailable(rpc.receive(request_id, "replaced endpoint"), "replaced endpoint", default_error)
                no_connection(replacement, "replaced endpoint")
        finally:
            path.unlink(missing_ok=True)
            retired.rename(path)


def check_endpoints(rpc, home, sentinel):
    failure = error(rpc.tool("qcam_review", {}), "no grant by default")
    require("qcam" in failure.lower() and "share" in failure.lower(),
            "Unavailable review gives no guidance about sharing in QCAM")
    link = home / ".qcam-link"
    path = link / "review.sock"
    link.mkdir(mode=0o700)
    path.write_bytes(wire(DESIGN) + b"\n")
    path.chmod(0o600)
    unavailable(rpc.tool("qcam_review", {}), "regular file at socket path", failure)
    path.unlink()
    os.mkfifo(path, 0o600)
    unavailable(rpc.tool("qcam_review", {}), "FIFO at socket path", failure)
    path.unlink()

    other = home / "other.sock"
    with listener(other) as endpoint:
        path.symlink_to(other)
        unavailable(rpc.tool("qcam_review", {}), "symlink at socket path", failure)
        no_connection(endpoint, "symlink socket")
        path.unlink()
    other.unlink()

    with listener(path) as endpoint:
        for node, mode, secure, label in (
            (home, 0o770, 0o700, "group-writable HOME"),
            (home, 0o702, 0o700, "world-writable HOME"),
            (link, 0o750, 0o700, "group-accessible endpoint directory"),
            (link, 0o500, 0o700, "endpoint directory mode is not 0700"),
            (path, 0o700, 0o600, "unexpected socket owner permissions"),
            (path, 0o660, 0o600, "group-accessible socket"),
            (path, 0o604, 0o600, "world-accessible socket"),
        ):
            node.chmod(mode)
            try:
                unavailable(rpc.tool("qcam_review", {}), label, failure)
                no_connection(endpoint, label)
            finally:
                node.chmod(secure)
        denied_and_comparisons(rpc, endpoint, sentinel)
        socket_payloads(rpc, endpoint, failure)
        replaced_listener(rpc, endpoint, path, failure)
    # A dead grant owner can leave a socket inode, but it cannot serve old data.
    unavailable(rpc.tool("qcam_review", {}), "stale listener after fixture grant removal", failure)
    path.unlink()
    unavailable(rpc.tool("qcam_review", {}), "removed listener after fixture grant removal", failure)
    relocated = home / "relocated"
    link.rename(relocated)
    link.symlink_to(relocated, target_is_directory=True)
    with listener(relocated / path.name) as endpoint:
        unavailable(rpc.tool("qcam_review", {}), "symlinked endpoint directory", failure)
        no_connection(endpoint, "symlinked endpoint directory")
    link.unlink()
    relocated.rename(link)
    path.unlink()


def legacy_protocol(rpc, path, version):
    rpc.modern = False
    info = result(rpc.call("initialize", {
        "protocolVersion": version, "capabilities": {}, "clientInfo": CLIENT,
    }), "legacy initialize")
    require(info.get("protocolVersion") == version and "tools" in info.get("capabilities", {})
            and info.get("serverInfo", {}).get("name"), "Legacy initialize incomplete")
    rpc.send("notifications/initialized", notification=True)
    tools_list(rpc.call("tools/list"))
    error(rpc.tool("qcam_review", {}), "legacy no grant")
    args = {"before": DESIGN, "after": DESIGN}
    approved(rpc.tool("qcam_compare", args), args, "legacy comparison")
    with listener(path) as endpoint:
        approved(served_review(rpc, endpoint, wire(DESIGN) + b"\n"), {"summary": DESIGN},
                 "legacy review")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server", type=Path, default=ROOT / "plugins/qcam/server/index.js")
    parser.add_argument("--node", type=Path, default=shutil.which("node"))
    args = parser.parse_args()
    if args.node is None:
        parser.error("Node executable not found. Supply --node PATH.")
    server = args.server.resolve(strict=True)
    node = args.node.resolve(strict=True)
    base = "/private/tmp" if sys.platform == "darwin" else "/tmp"
    with TemporaryDirectory(prefix="qcp-", dir=base) as scratch:
        root = Path(scratch)
        home, cwd = root / "h", root / "cwd"
        home.mkdir(mode=0o700)
        cwd.mkdir(mode=0o700)
        sentinel = cwd / "probe"
        sentinel.write_text(MARKER, encoding="ascii")
        with Rpc(node, server, home, cwd) as rpc:
            capabilities, listed = current_protocol(rpc)
            optional_app(rpc, capabilities, listed, sentinel)
            malformed_stdio(rpc)
            check_endpoints(rpc, home, sentinel)
        path = home / ".qcam-link/review.sock"
        alias = root / "alias"
        alias.symlink_to(home, target_is_directory=True)
        with Rpc(node, server, alias, cwd) as rpc, listener(path) as endpoint:
            tools_list(rpc.call("tools/list"))  # No discovery or initialize on this connection.
            error(rpc.tool("qcam_review", {}), "symlinked HOME")
            no_connection(endpoint, "symlinked HOME")
        path.unlink()
        for version in (LEGACY, "2025-06-18", "2025-03-26", "2024-11-05"):
            path.unlink(missing_ok=True)
            with Rpc(node, server, home, cwd) as rpc:
                legacy_protocol(rpc, path, version)
        require(set(cwd.iterdir()) == {sentinel} and sentinel.read_text(encoding="ascii") == MARKER,
                "Plugin modified the isolated work directory")
        require(set(home.iterdir()) == {path.parent} and set(path.parent.iterdir()) == {path},
                "Plugin persisted an unexpected file under HOME")
    print("QCAM plugin protocol checks passed.")


if __name__ == "__main__":
    try:
        main()
    except (AssertionError, OSError, subprocess.SubprocessError) as exc:
        sys.exit(f"QCAM plugin protocol check failed: {exc}")

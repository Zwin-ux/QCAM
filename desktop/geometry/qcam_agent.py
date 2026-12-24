"""QCAM's local stdio MCP endpoint. Only a live desktop session answers tools."""
import json
import os
from pathlib import Path
import secrets
import sys
import time

ROOT = Path(__file__).resolve().parent
VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
REVISION = {"revision": {"type": "integer", "minimum": 1}}
LIMIT = 16384


def tool(name, description, properties=None):
    return {"name": "qcam_"+name, "description": description,
            "inputSchema": {"type": "object", "properties": properties or {},
                            "required": ["revision"] if properties else [],
                            "additionalProperties": False}}


TOOLS = [
    tool("inspect", "Read the shared top slot, selected setup, numbered cutters and last result. All dimensions in mm."),
    tool("preview", "Change the draft only. Use a listed tool. Keep fixtures fixed unless asked. "
         "Supply extra_box as [xmin,ymin,zmin,xmax,ymax,zmax] only if enabled. Inspect before simulating.",
         {**REVISION, "tool_number": {"type": "integer", "minimum": 1, "maximum": 99999},
          "stepdown": {"type": "number", "minimum": 0.01, "maximum": 2000},
          "extra_box": {"type": "array", "minItems": 6, "maxItems": 6,
                        "items": {"type": "number", "minimum": -100000, "maximum": 100000}}}),
    tool("simulate", "Check the exact preview in QCAM. A stopped path has an unchecked remainder. "
         "A complete path is a geometry result only. Never approve machining.", REVISION),
    tool("replay", "Replay the checked portion in the connected desktop window.", REVISION),
    tool("reset", "Restore the setup from the start of this session and discard the simulated result.", REVISION),
]


def exchange(name, args):
    if name not in {t["name"] for t in TOOLS} or not isinstance(args, dict):
        return {"error": "Unknown command or invalid arguments."}
    nonce = secrets.token_hex(16)
    packet = json.dumps(dict(id=nonce, name=name, args=args), allow_nan=False).encode()
    if len(packet) > 4096:
        return {"error": "Request too large."}
    request = ROOT/"request"
    reply = ROOT/"reply"
    tmp = ROOT/"sending"
    try:
        if not (ROOT/"active").exists():
            return {"error": "Open a new session in QCAM."}
        if request.exists():
            return {"error": "Another operation is pending."}
        reply.unlink(missing_ok=True)
        with tmp.open("xb") as out:
            out.write(packet)
        tmp.replace(request)
        deadline = time.monotonic()+100
        while time.monotonic() < deadline:
            if not (ROOT/"active").exists():
                return {"error": "The user ended the session."}
            if reply.is_file():
                with reply.open("rb") as data:
                    response = json.loads(data.read(65536))
                reply.unlink(missing_ok=True)
                if response.get("id") != nonce:
                    return {"error": "Stale reply. Inspect again."}
                return response["result"]
            time.sleep(.05)
        return {"error": "Desktop did not respond. Recheck the visible result before retrying."}
    except (OSError, KeyError, ValueError):
        return {"error": "Session unavailable. Reconnect from QCAM."}


def error(key, code, message):
    return {"jsonrpc": "2.0", "id": key, "error": {"code": code, "message": message}}


def serve(stream, output):
    initialized = ready = False
    while True:
        line = stream.readline(LIMIT+1)
        if not line:
            return
        if len(line)>LIMIT:
            while line and not line.endswith(b"\n"):
                line = stream.readline(LIMIT+1)
            output(error(None, -32600, "Message too long"))
            continue
        try:
            req = json.loads(line)
        except (ValueError, RecursionError):
            output(error(None, -32700, "Invalid JSON"))
            continue
        if not isinstance(req, dict) or req.get("jsonrpc") != "2.0" or not isinstance(req.get("method"), str):
            output(error(None, -32600, "Invalid request"))
            continue
        method, key, params = req["method"], req.get("id"), req.get("params", {})
        if "id" not in req:
            if initialized and method == "notifications/initialized":
                ready = True
            continue
        if not isinstance(params, dict) or type(key) not in (str, int):
            output(error(None, -32600, "Invalid id or params"))
            continue
        if method == "initialize" and not initialized:
            version = params.get("protocolVersion")
            result = {"protocolVersion": version if version in VERSIONS else VERSIONS[0],
                      "serverInfo": {"name": "qcam", "version": "0.16.3"},
                      "capabilities": {"tools": {"listChanged": False}}}
            initialized = True
        elif method == "ping":
            result = {}
        elif not ready:
            output(error(key, -32002, "Initialize first"))
            continue
        elif method == "tools/list":
            result = {"tools": TOOLS}
        elif method == "tools/call":
            try:
                data = exchange(params.get("name"), params.get("arguments", {}))
                result = {"content": [{"type": "text", "text": json.dumps(data, allow_nan=False)}],
                          "isError": "error" in data}
            except (TypeError, ValueError, RecursionError):
                output(error(key, -32602, "Invalid tool arguments"))
                continue
        else:
            output(error(key, -32601, "Method not found"))
            continue
        output({"jsonrpc": "2.0", "id": key, "result": result})


def main():
    if not (ROOT/"active").exists():
        sys.exit("Start a session from the QCAM desktop.")
    if sys.argv[1:] in (["claude"], ["codex"]):
        # Session flags only. The terminal client owns its login and credentials.
        arguments = ["-I", "-B", str(ROOT/"qcam_agent.py")]
        if sys.argv[1] == "claude":
            config = {"mcpServers": {"qcam": {"type": "stdio", "command": sys.executable,
                                                "args": arguments}}}
            os.execvp("claude", ["claude", "--mcp-config", json.dumps(config)])
        os.execvp("codex", ["codex", "-c", "mcp_servers.qcam.command="+json.dumps(sys.executable),
                            "-c", "mcp_servers.qcam.args="+json.dumps(arguments)])
    if sys.argv[1:] not in ([], ["test"]):
        sys.exit("Start this bridge with the command shown in QCAM.")
    # A single client owns the queue. Reconnecting creates a new session.
    try:
        fd = os.open(ROOT/"client", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except OSError:
        sys.exit("Session already in use or expired.")
    os.close(fd)
    try:
        if sys.argv[1:] == ["test"]:
            result = exchange("qcam_inspect", {})
            print(json.dumps(result, indent=2))
            return int("error" in result)
        serve(sys.stdin.buffer, lambda msg: print(json.dumps(msg, allow_nan=False), flush=True))
    finally:
        (ROOT/"client").unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except OSError:
        sys.exit("Could not start the terminal client. Check your CLI installation and PATH.")

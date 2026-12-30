"""Ask one explicitly linked QCAM study for results or playback control."""
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import runpy
import secrets
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
USAGE = """Enable Link… on the simulation page, then request status.
  live.py status
  live.py show FEATURE --revision REV
  live.py seek STEP --revision REV
  live.py play|pause|next-issue --revision REV
  live.py propose-hole FEATURE DIAMETER_MM --revision REV
  live.py propose-slot FEATURE LENGTH_MM --revision REV

Use the revision returned by status. Features are numbered from 1. STEP
is the absolute integer slider value from 0 to max_step. A slot length
includes the two rounded ends. Either proposal waits for review in QCAM.
Only the person using the editor can rebuild and save the result."""


def request(args):
    try:
        with redirect_stdout(io.StringIO()):
            runpy.run_path(str(ROOT / "launch.py"))["verify"]()
    except SystemExit:
        return {"error": "Use Python -IB and a verified QCAM checkout."}
    sys.path.insert(0, str(ROOT))
    from qcam_native.study_link import MAX_REPLY, REQUEST, endpoint, open_pipe, pipe_identity

    if not 1 <= len(args) <= 5 or any(not a.isascii() or any(c.isspace() for c in a) for a in args):
        return {"error": "Invalid study command. See live --help."}
    raw = " ".join(args).encode("ascii")
    if not REQUEST.fullmatch(raw):
        return {"error": "Check the study command and revision. See live --help."}
    path = endpoint()
    tag = secrets.token_hex(16)
    reply_path = path.with_name(tag)
    os.mkfifo(reply_path, 0o600)
    identity = pipe_identity(reply_path)
    try:
        fd = open_pipe(reply_path, os.O_RDONLY)
        try:
            query = open_pipe(path, os.O_WRONLY)
            try:
                # Under PIPE_BUF so concurrent clients cannot interleave their commands.
                message = tag.encode("ascii") + b" " + raw + b"\n"
                if os.write(query, message) != len(message):
                    raise OSError
            finally:
                os.close(query)
            end = time.monotonic() + 5
            reply = bytearray()
            while len(reply) <= MAX_REPLY and time.monotonic() < end:
                try:
                    block = os.read(fd, 65536)
                except BlockingIOError:
                    block = b""
                if not block:
                    time.sleep(.01)
                    continue
                reply.extend(block)
                if reply.endswith(b"\n") and len(reply) <= MAX_REPLY + 1:
                    result = json.loads(reply)
                    if isinstance(result, dict) and ("error" in result or "revision" in result):
                        return result
                    break
            raise ValueError
        finally:
            os.close(fd)
    finally:
        if os.path.samestat(identity, pipe_identity(reply_path)):
            reply_path.unlink()


def main():
    if sys.argv[1:] in (["--help"], ["-h"]):
        print(USAGE)
        return 0
    try:
        result = request(sys.argv[1:])
        print(json.dumps(result, allow_nan=False))
        return 2 if "error" in result else 0
    except (AttributeError, OSError, ValueError, RecursionError):
        print(json.dumps({"error": "No verified study reply. Check Link… in the active simulation."}))
        return 2


if __name__ == "__main__":
    sys.exit(main())

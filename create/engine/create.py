#!/usr/bin/env python3
"""Generate one model from stdin in an isolated Python process."""

from pathlib import Path
import argparse
import json
import os
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import project
import schema


def main():
    parser = argparse.ArgumentParser(description="Read a single QCAM Create JSON part from stdin.")
    parser.add_argument("--version", action="version", version=project.VERSION)
    parser.add_argument(
        "--chat", action="store_true", help="Use a private subfolder of the current chat output folder."
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--portable", action="store_true", help="No optional STEP environment.")
    mode.add_argument("--step", action="store_true", help="Require a checked STEP file.")
    args = parser.parse_args()
    os.umask(0o077)
    try:
        request = schema.parse(sys.stdin.buffer.read(8193))
        parent = Path.cwd() / project.FOLDER if args.chat else None
        mode = "step" if args.step else "portable" if args.portable else "auto"
        path, report = project.generate(request, parent, mode=mode)
    except schema.Invalid as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 2
    except Exception:
        message = (
            "The exact STEP environment is unavailable."
            if args.step and not project.has_step()
            else "Could not create and verify the part. Check the local geometry environment and output folder."
        )
        print(json.dumps({"error": message}), file=sys.stderr)
        return 1
    print(json.dumps(project.summary(path, report), ensure_ascii=True, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

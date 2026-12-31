#!/usr/bin/env python3
"""Generate one model from stdin in an isolated Python process."""

from pathlib import Path
import argparse
import json
import os
import shutil
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import delivery_formats
import project
import schema


def main():
    parser = argparse.ArgumentParser(description="Read a single Create JSON part from stdin.")
    parser.add_argument("--version", action="version", version=project.VERSION)
    parser.add_argument(
        "--chat", action="store_true", help="Use a private subfolder of the current chat output folder."
    )
    parser.add_argument(
        "--export",
        action="append",
        metavar="FORMAT",
        help="Write extra files and exports.zip. Repeat for several formats or use all.",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--portable", action="store_true", help="No optional STEP environment.")
    mode.add_argument("--step", action="store_true", help="Require a checked STEP file.")
    args = parser.parse_args()
    os.umask(0o077)
    try:
        request = schema.parse(sys.stdin.buffer.read(8193))
        formats = delivery_formats.select(args.export, portable=args.portable) if args.export else []
        parent = Path.cwd() / "Create Models" if args.chat else None
        mode = "step" if args.step else "portable" if args.portable else "auto"
        path, report = project.generate(request, parent, mode=mode)
        result = project.summary(path, report)
        if formats:
            try:
                result["exports"] = delivery_formats.write(path, formats)
            except Exception:
                shutil.rmtree(path, ignore_errors=True)
                raise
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
    print(json.dumps(result, ensure_ascii=True, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Review complete .qpart blobs at two Git revisions, without opening the proposed worktree."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import quote_from_bytes

CREATE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CREATE))
sys.path.insert(0, str(CREATE / "engine"))
import schema  # noqa: E402
from studio.language import part_file  # noqa: E402

LIMIT = 100
KINDS = {"angle": "Bracket", "flange": "Flange", "plate": "Plate"}


class ReviewError(ValueError):
    pass


def git(repo, *args):
    return subprocess.run(
        ["git", "--no-replace-objects", "-C", str(repo), *args],
        check=True,
        stdout=subprocess.PIPE,
        stdin=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=15,
    ).stdout


def part(repo, mode, blob):
    if mode == "000000":
        return None
    if mode not in ("100644", "100755"):
        return {"error": "Use a regular part file."}
    if int(git(repo, "cat-file", "-s", blob)) > 8192:
        return {"error": "Part exceeds 8 KiB."}
    try:
        model = part_file(git(repo, "cat-file", "blob", blob))
    except schema.Invalid:
        return {"error": "Expected a complete Create part in millimetres."}
    # Identify the normalized part independently of JSON whitespace and key order.
    data = json.dumps(model, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")
    return {
        "qpart": model,
        "sha256": sha256(data).hexdigest(),
        "volume_mm3": schema.expected(model)["volume_mm3"],
    }


def change(before, after):
    result = {"before": before, "after": after}
    if not after:
        state = "Removed"
    elif "error" in after:
        state = "Invalid"
    elif not before:
        state = "Added"
    elif "error" in before:
        state = "Repaired"
    else:
        a, b = before["qpart"], after["qpart"]
        state = "Edited" if a != b else "Same geometry"
        if a["kind"] != b["kind"]:
            state = "Replaced"
        result["delta_mm3"] = round(after["volume_mm3"] - before["volume_mm3"], 9)
        if a["kind"] == b["kind"]:
            result["fields"] = [
                {"name": k, "from": a[k], "to": b[k], "unit": "" if k == "bolt_count" else "mm"}
                for k in a
                if a[k] != b[k]
            ]
    return dict(result, status=state)


def compare(repo, base, head):
    for value in (base, head):
        if (
            not re.fullmatch(r"[a-f0-9]{40}(?:[a-f0-9]{24})?", value)
            or git(repo, "cat-file", "-t", value) != b"commit\n"
        ):
            raise ReviewError("Use two full Git commit IDs.")
    raw = git(
        repo,
        "diff-tree",
        "-r",
        "--raw",
        "-z",
        "--no-abbrev",
        "--no-renames",
        "--no-ext-diff",
        "--no-textconv",
        base,
        head,
        "--",
        ":(glob,icase)**/*.qpart",
    )
    fields = raw.split(b"\0")[:-1]
    if len(fields) > LIMIT * 2:
        raise ReviewError("More than 100 changed parts. Split the review into smaller changes.")
    changes = []
    for meta, path in zip(fields[::2], fields[1::2]):
        old_mode, new_mode, old, new, _ = meta[1:].decode("ascii").split()
        before, after = part(repo, old_mode, old), part(repo, new_mode, new)
        # Only ASCII URL-encoded names enter the summary, never raw Git filenames or file content.
        changes.append(dict(path=quote_from_bytes(path), **change(before, after)))
    return {"format": "create.part-review.v1", "base": base, "head": head, "parts": changes}


def number(n):
    return f"{n:.9f}".rstrip("0").rstrip(".")


def summary(report):
    items = report["parts"]
    errors = sum(item["status"] == "Invalid" for item in items)
    lines = ["## Create · Part changes", ""]
    if not items:
        return "\n".join(lines + ["No editable parts changed.\n"])
    if errors:
        lines.extend([f"**Invalid parts: {errors}.** Fix the marked files before merging.", ""])
    lines.extend(["| Part | Change | Dimensions | Nominal volume (mm³) |", "| --- | --- | --- | ---: |"])
    for item in items:
        path = item["path"]
        if len(path) > 180:
            path = path[:70] + "…" + path[-85:] + " " + sha256(path.encode()).hexdigest()[:10]
        changes = []
        volumes = []
        kinds = []
        for side in (item["before"], item["after"]):
            if side and "qpart" in side:
                kinds.append(KINDS[side["qpart"]["kind"]])
                volumes.append(f"{side['volume_mm3']:,.2f}")
        if item["status"] == "Invalid":
            changes.append(item["after"]["error"])
        for field in item.get("fields", []):
            name = field["name"].replace("_", " ").capitalize()
            changes.append(f"{name} {number(field['from'])} → {number(field['to'])} {field['unit']}".rstrip())
        if item["status"] in ("Repaired", "Added", "Replaced"):
            model = item["after"]["qpart"]
            changes.extend(
                f"{k.capitalize()} {number(model[k])} mm"
                for k in ("length", "width", "height", "diameter", "thickness")
                if k in model
            )
        change_label = " · ".join(filter(None, [item["status"], " → ".join(dict.fromkeys(kinds))]))
        volume = " → ".join(volumes) or "—"
        if item["status"] == "Invalid":
            volume = "—"
        if "delta_mm3" in item:
            delta = item["delta_mm3"]
            volume += " (" + ("+" if delta > 0 else "") + number(delta) + ")"
        lines.append(f"| `{path}` | {change_label} | {'<br>'.join(changes) or '—'} | {volume} |")
    lines.extend(["", "Calculated from the saved dimensions. No physical fit or manufacturing checks.", ""])
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base")
    parser.add_argument("head")
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--json", action="store_true", help="Include complete editable dimensions in JSON.")
    args = parser.parse_args()
    try:
        report = compare(args.repo, args.base, args.head)
    except ReviewError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except (subprocess.SubprocessError, OSError, ValueError):
        print("Could not read the Git revisions. Check the checkout and its history.", file=sys.stderr)
        return 2
    print(json.dumps(report, allow_nan=False) if args.json else summary(report))
    return int(any(item["status"] == "Invalid" for item in report["parts"]))


if __name__ == "__main__":
    raise SystemExit(main())

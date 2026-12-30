"""Saved local chat transcripts. A file never selects a provider or runs a request."""

import json
import os
import re
import sys
from hashlib import sha256
from pathlib import Path

if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    sys.path[:0] = [str(root), str(root / "engine")]

import project
import schema
from studio import pin_check, transport


FORMAT = "qcam.create.chat/1"
NOTED_FORMAT = "qcam.create.chat/2"
CHECKED_FORMAT = "qcam.create.chat/3"
NOTE_KINDS = ("Decision", "Open question", "Observation")
LIMIT = 512 * 1024
MAX_MODELS = 30
MAX_TURNS = 180
DIGEST = re.compile(r"[a-f0-9]{64}")
MISSING = "A model is missing or has changed. Restore the original files in QCAM Models."
INVALID = "Choose a valid QCAM Create conversation saved on this computer."


def require(ok, message=INVALID):
    if not ok:
        raise ValueError(message)


def plain(value, maximum):
    return (
        type(value) is str
        and 0 < len(value) <= maximum
        and value.strip()
        and all(c.isprintable() or c == "\n" for c in value)
    )


def validate(document):
    require(type(document) is dict and document.get("format") in (FORMAT, NOTED_FORMAT, CHECKED_FORMAT))
    keys = {"format", "models", "turns", "active"}
    if document["format"] in (NOTED_FORMAT, CHECKED_FORMAT):
        keys.add("notes")
    if document["format"] == CHECKED_FORMAT:
        keys.add("pins")
    require(set(document) == keys)
    models, turns, active = (document[k] for k in ("models", "turns", "active"))
    require(type(models) is list and type(turns) is list and type(active) is int)
    require(
        len(models) <= MAX_MODELS and len(turns) <= MAX_TURNS,
        "Keep up to 30 models and 180 completed requests per saved conversation.",
    )
    require(1 <= active <= len(models) <= len(turns))
    seen = set()
    for model in models:
        require(type(model) is dict and set(model) == {"folder", "spec", "bundle"})
        name = model["folder"]
        require(type(name) is str and transport.FOLDER.fullmatch(name) and name not in seen)
        seen.add(name)
        require(type(model["bundle"]) is str and DIGEST.fullmatch(model["bundle"]))
        spec = model["spec"]
        require(type(spec) is dict and spec == dict(schema.validate(spec), units="mm"))
        require(name.startswith(spec["kind"] + "-"))
    count = 0
    for turn in turns:
        require(
            type(turn) is dict and set(turn) == {"provider", "request", "reply", "base", "revision", "style"}
        )
        require(type(turn["provider"]) is str and turn["provider"] in transport.NAMES)
        require(plain(turn["request"], 1300) and plain(turn["reply"], 1500))
        require(type(turn["base"]) is int and (1 if count else 0) <= turn["base"] <= count)
        require(type(turn["revision"]) is int and turn["revision"] in (0, count + 1))
        if turn["provider"] == "local":
            require(turn["style"] == "reply")
        elif turn["revision"]:
            require(turn["style"] in ("reply", "summary"))
        else:
            require(turn["style"] == "advice")
        if turn["revision"]:
            require(turn["style"] != "advice")
            count += 1
        else:
            require(count > 0 or turn["style"] == "advice")
            require(turn["style"] != "summary")
    require(count == len(models))
    notes = document.get("notes", [])
    require(type(notes) is list and len(notes) <= len(models))
    seen.clear()
    for note in notes:
        require(type(note) is dict and set(note) == {"revision", "bundle", "type", "text", "reason"})
        n = note["revision"]
        require(type(n) is int and 1 <= n <= len(models) and n not in seen)
        seen.add(n)
        require(note["bundle"] == models[n - 1]["bundle"] and note["type"] in NOTE_KINDS)
        require(plain(note["text"], 180) and "\n" not in note["text"])
        require(note["reason"] == "" or plain(note["reason"], 1000))
    if "pins" in document:
        pins = document["pins"]
        require(type(pins) is list and 1 <= len(pins) <= len(models) * (len(models) - 1) // 2)
        seen.clear()
        for item in pins:
            require(
                type(item) is dict
                and set(item) == {"base", "revision", "prior_bundle", "bundle", "diameter_mm"}
            )
            b, n = item["base"], item["revision"]
            require(type(n) is int and type(b) is int and 1 <= b < n <= len(models) and (b, n) not in seen)
            seen.add((b, n))
            before, after = models[b - 1], models[n - 1]
            require(item["prior_bundle"] == before["bundle"] and item["bundle"] == after["bundle"])
            pin_check.assess(before["spec"], after["spec"], item["diameter_mm"])
    return document


def encode(revisions, turns, active, notes=None, *, pins=None):
    items = [
        {"folder": row["folder"], "spec": row["spec"], "bundle": row["sha256"]["part.zip"]}
        for row in revisions
    ]
    data = dict(format=FORMAT, models=items, turns=turns, active=active)
    if notes:
        data.update(format=NOTED_FORMAT, notes=notes)
    if pins:
        data.update(format=CHECKED_FORMAT, notes=notes or [], pins=pins)
    validate(data)
    raw = (json.dumps(data, sort_keys=True, ensure_ascii=False, allow_nan=False, indent=2) + "\n").encode(
        "utf-8"
    )
    require(len(raw) <= LIMIT, "This conversation is too large to save as one file.")
    return raw


def parse(raw):
    require(type(raw) is bytes and 0 < len(raw) <= LIMIT)
    try:
        return validate(json.loads(raw.decode("utf-8"), object_pairs_hook=schema._unique))
    except (ValueError, TypeError, OverflowError, RecursionError, KeyError, UnicodeError):
        raise ValueError(INVALID) from None


def restore(raw):
    """Regenerate and compare private files. Never use text as a path or instruction."""
    d = parse(raw)
    root = Path.home() / project.FOLDER
    require(transport.check_private(root), MISSING)
    revisions = []
    for model in d["models"]:
        folder = root / model["folder"]
        require(transport.check_private(folder), MISSING)
        require(sha256(transport.checked_bytes(folder, "part.zip")).hexdigest() == model["bundle"], MISSING)
        spec, report, fingerprints = transport.verify_snapshot(folder, model["spec"])
        summary = project.summary(folder, report, desktop=True)
        require(fingerprints["part.zip"] == model["bundle"], MISSING)
        revisions.append(
            dict(
                spec=spec,
                folder=folder.name,
                size=summary["size_mm"],
                sha256=fingerprints,
                features=summary["through_features"],
                volume=summary["nominal_volume_mm3"],
                step=summary["step_reopened"],
                closed=bool(summary["stl_closed"]),
            )
        )
    result = dict(active=d["active"], turns=d["turns"], revisions=revisions, notes=d.get("notes", []))
    if "pins" in d:
        result["pins"] = d["pins"]
    return result


def main():
    os.umask(0o077)
    try:
        value = restore(sys.stdin.buffer.read(LIMIT + 1))
    except Exception:
        value = {"error": "Couldn’t reopen the conversation. Check its format and the original model files."}
    print(json.dumps(value, allow_nan=False, ensure_ascii=True))


if __name__ == "__main__":
    main()

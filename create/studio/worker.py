"""Single-turn desktop worker. Isolates each calculation and optional client."""

from hashlib import sha256
import json
import os
from pathlib import Path
import signal
import sys

if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    sys.path[:0] = [str(root), str(root / "engine")]

import project
import schema
from viewer import LABELS, TITLES, number
from studio import clarify, language, measure, transport


def local_caption(previous, spec):
    if previous and spec["kind"] == previous["kind"]:
        changed = [key for key in spec if key not in ("kind", "units") and spec[key] != previous.get(key, 0)]
        if not changed:
            return "The dimensions are unchanged. I created a separate copy."
        if len(changed) <= 2:
            lines = []
            for key in changed:
                unit = "" if key == "bolt_count" else " mm"
                lines.append(
                    f"{LABELS[key]} changed from {number(previous[key])} to {number(spec[key])}{unit}."
                )
            return " ".join(lines)
    kind = spec["kind"]
    if kind == "flange" and spec["bolt_count"]:
        return (
            "Created a flange with "
            + str(spec["bolt_count"])
            + " holes on a Ø"
            + number(spec["bolt_circle"])
            + " mm bolt circle."
        )
    if kind == "plate" and spec["slot_width"]:
        return (
            "Created a plate with a "
            + number(spec["slot_length"])
            + " × "
            + number(spec["slot_width"])
            + " mm through slot."
        )
    return TITLES[kind] + " created at the requested dimensions."


def result(provider, text, current):
    if provider not in transport.NAMES or type(text) is not str:
        raise schema.Invalid("Select a chat and enter a part request.")
    text = text.strip()
    if not text or len(text) > 1300 or not all(c.isprintable() or c == "\n" for c in text):
        raise schema.Invalid("Use a request between 1 and 1,300 characters.")
    if current is not None:
        current = dict(schema.validate(current), units="mm")
    proposal = False
    local_summary = False
    hashes = None
    command, question = measure.split_request(text)
    if provider == "local":
        choices = clarify.preflight(text, current)
        if choices is not None:
            raise schema.Invalid(choices["message"])
        if question is None:
            response = measure.answer(text, current)
            if response is not None:
                return {"reply": response}
        spec = language.parse(command, current)
        reply = local_caption(current, spec)
        if question is not None:
            reply += " " + measure.checked_answer(question, spec)
        folder, report = project.generate(spec)
    else:
        try:
            expected = language.parse(command, current)
        except language.Unrecognized:
            # Only free-form text can fall back to an unchecked interpretation.
            # Invalid geometry or units stay local and fail before any client call.
            expected = None
            proposal = True
        else:
            if question is not None:
                raise schema.Invalid("Use LOCAL for a single edit with a measurement.")
        folder, reply = transport.call(provider, text, current)
        if folder is None:
            if expected or not reply:
                raise transport.Unavailable(
                    "I couldn't verify a new model from this reply. Check the plugin or choose LOCAL."
                )
            return {"reply": reply, "advisory": True}
        spec, report, hashes = transport.verify_snapshot(folder, expected)
        if not reply:
            local_summary = True
            reply = local_caption(current, spec)
    summary = project.summary(folder, report, desktop=True)
    return dict(
        reply=reply,
        local_summary=local_summary,
        proposal=proposal,
        spec=spec,
        folder=folder.name,
        size=summary["size_mm"],
        features=summary["through_features"],
        volume=summary["nominal_volume_mm3"],
        step=summary["step_reopened"],
        closed=bool(summary["stl_closed"]),
        sha256=hashes
        or {name: sha256(transport.checked_bytes(folder, name)).hexdigest() for name in summary["files"]},
    )


def stop(signum, frame):
    raise SystemExit(130)


def main():
    os.umask(0o077)
    signal.signal(signal.SIGTERM, stop)
    try:
        raw = sys.stdin.buffer.read(16385)
        if len(raw) > 16384:
            raise schema.Invalid("Request too large.")
        data = json.loads(raw, object_pairs_hook=schema._unique)
        if type(data) is not dict or set(data) != {"provider", "text", "current"}:
            raise schema.Invalid("Invalid request.")
        payload = result(**data)
    except (transport.Unavailable, schema.Invalid) as exc:
        payload = {"error": str(exc)}
    except Exception:
        payload = {
            "error": "I couldn't verify a model. Check the local geometry engine and your output folder."
        }
    print(json.dumps(payload, ensure_ascii=True, allow_nan=False))


if __name__ == "__main__":
    main()

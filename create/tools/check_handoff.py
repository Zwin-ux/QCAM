#!/usr/bin/env python3
"""Exercise five chat-to-desktop examples offline in a disposable profile."""

import base64
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[2]
INCH_PLATE = {
    "kind": "plate",
    "units": "in",
    "length": 4,
    "width": 2.5,
    "thickness": 0.25,
    "corner_radius": 0.125,
    "hole_diameter": 0.1875,
    "inset_x": 0.5,
    "inset_y": 0.375,
}
CASES = [
    ({"example_id": "P08"}, 5, 62750.123980),
    ({"example_id": "P08", "slot_length": 66}, 5, 62270.123980),
    ({"example_id": "F07"}, 6, 40997.784129),
    ({"example_id": "A17"}, 4, 121499.535526),
    (INCH_PLATE, 4, 40460.237712),
]


def connector_samples():
    # Keep the connector's pinned engine out of the desktop import path.
    sys.path.insert(0, str(ROOT / "connector"))
    from parts import MODEL, Parts

    service = Parts("https://example.invalid")
    for args, _, _ in CASES:
        reply = service.call(MODEL, dict(args))
        assert not reply.get("isError"), reply.get("content")
        print(json.dumps([reply["structuredContent"], reply["_meta"]["qcam/part"]]))


def verify(work):
    sys.path[:0] = [str(ROOT / "create"), str(ROOT / "create/engine")]
    from studio import language
    import library

    samples = subprocess.check_output(
        [sys.executable, "-IB", str(Path(__file__).resolve()), "--connector"], cwd=work, timeout=180
    ).splitlines()
    assert len(samples) == len(CASES)
    for number, ((args, count, volume), sample) in enumerate(zip(CASES, samples), 1):
        chat, meta = json.loads(sample)
        raw = base64.b64decode(meta["zip"], validate=True)
        assert sha256(raw).hexdigest() == meta["sha256"]
        options = [
            sys.executable,
            "-IB",
            str(ROOT / "create/engine/create.py"),
            "--chat",
            "--portable",
            "--export",
            "all",
        ]
        if len(args) == 1:
            options.extend(["--example", args["example_id"]])
            request = b""
        elif "example_id" in args:
            baseline = library.find(args["example_id"])["example"]["spec"]
            request = json.dumps(dict(baseline, slot_length=args["slot_length"])).encode()
        else:
            request = json.dumps(args).encode()
        desktop = json.loads(subprocess.check_output(options, cwd=work, input=request, timeout=90))
        for result in (chat, desktop):
            assert result["through_features"] == count
            assert result["nominal_volume_mm3"] == volume
            assert result["stl_closed"] is True
        folder = Path(desktop["folder"])
        part = (Path(desktop["exports"]["folder"]) / "model.qpart").read_bytes()
        assert language.part_file(part) == chat["parameters"]
        with ZipFile(BytesIO(raw)) as files:
            expected = ["model.stl", "model.scad", "parameters.json", "preview.png"]
            assert sorted(files.namelist()) == sorted([*expected, "report.json"])
            report = json.loads(files.read("report.json"))
            assert not report["step"]
            for name in expected:
                data = files.read(name)
                assert data == (folder / name).read_bytes(), (number, name)
                assert sha256(data).hexdigest() == report["sha256"][name]
            assert files.read("parameters.json") == part
        print(
            f"P{number}   {chat['size_mm']}   {count} through features   {volume:.6f} mm³   matched",
            flush=True,
        )


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without Python optimization.")
    if sys.argv[1:] == ["--connector"]:
        connector_samples()
    else:
        with tempfile.TemporaryDirectory(prefix="create-handoff-") as home:
            os.environ.update(HOME=home, USERPROFILE=home)
            verify(Path(home))

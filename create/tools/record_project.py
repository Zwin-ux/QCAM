#!/usr/bin/env python3
"""Record a real headless OCCT build in the same Metal renderer as the app."""

import argparse
import base64
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import time
import zlib

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "engine")]

from studio import assembly_data as data
from studio.project_camera import ProjectCamera
from studio.rebuild import compile_live


def record(name, folder, renderer, target, width, height, orbit):
    meta, _, reference = data.read(name, folder)
    expected = data.proof(meta, reference)
    del reference
    target.mkdir(mode=0o700)
    camera = ProjectCamera(meta)
    n = len(meta["bodies"])
    # Leave the title and counter margins clear even for wide solar panels.
    camera.zoom = {"orbital": 0.885, "field": 0.95}.get(name, 1.0)
    data.check(256 <= width <= 2560 and 224 <= height <= 1440 and width * height <= 3900000)
    shader = ROOT / "studio/Assembly.metal"
    report = dict(
        id=name,
        title=meta["title"],
        mode="live OCCT add",
        width=width,
        height=height,
        display="RGBA, fourth byte is the visible group ID",
        encoding="zlib",
        source_sha256=sha256((ROOT / ("studio/assemblies/" + name + ".py")).read_bytes()).hexdigest(),
        mesh_sha256=meta["sha256"],
        renderer_sha256=sha256(renderer.read_bytes()).hexdigest(),
        shader_sha256=sha256(shader.read_bytes()).hexdigest(),
        frames=[],
    )
    start = time.monotonic()

    def elapsed():
        return round(time.monotonic() - start, 6)

    with subprocess.Popen(
        [renderer, shader, "--build"], stdin=subprocess.PIPE, stdout=subprocess.PIPE
    ) as player:

        def frame(i, block, total):
            number = i + 1
            row = meta["bodies"][i] if i >= 0 else None
            stamp = dict(at=elapsed(), bodies=number, triangles=total)
            if block:
                stamp.update(
                    name=row["name"],
                    group=meta["groups"][row["group"]],
                    solid_sha256=sha256(block).hexdigest(),
                )
                player.stdin.write(b"+" + base64.b64encode(block) + b"\n")
            t = number / n
            camera.az = meta["view"][0] + orbit * (t - 0.56)
            camera.el = meta["view"][1] + 6 * math.cos(t * math.pi)
            lens = camera.pack(width, height)
            lens[:2] = [width, height]
            player.stdin.write(json.dumps(lens, allow_nan=False).encode() + b"\n")
            player.stdin.flush()
            raw = player.stdout.read(width * height * 4)
            data.check(len(raw) == width * height * 4)
            if number == 0:
                data.check(not any(raw[3::4]))
            else:
                data.check(any(raw[3::4]))
            path = target / f"{number:04d}.z"
            path.write_bytes(zlib.compress(raw, 1))
            stamp.update(lens=lens, frame=path.name, image_sha256=sha256(raw).hexdigest(), captured=elapsed())
            report["frames"].append(stamp)
            if number % 25 == 0 or number == n:
                print(name, number, "/", n, "solids", total, "triangles", stamp["captured"], "s", flush=True)

        try:
            frame(-1, None, 0)
            result = compile_live(meta, frame)
        finally:
            player.stdin.close()
        data.check(player.wait() == 0)
    data.check(result == expected)
    data.check(len(report["frames"]) == n + 1)
    report.update(result=result, seconds=elapsed())
    (target / "capture.json").write_text(
        json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2) + "\n", encoding="utf-8"
    )
    print("Rebuilt mesh matches the packaged project.", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name", choices=data.NAMES)
    parser.add_argument("--projects", type=Path, required=True)
    parser.add_argument("--renderer", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--width", type=int, default=1920)
    parser.add_argument("--height", type=int, default=1080)
    parser.add_argument("--orbit", type=float, default=38)
    args = parser.parse_args()
    os.umask(0o077)
    record(
        args.name,
        args.projects,
        args.renderer.resolve(strict=True),
        args.out,
        args.width,
        args.height,
        args.orbit,
    )


if __name__ == "__main__":
    main()

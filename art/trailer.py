"""QCAM • Six millimetres. Edit real Godot captures at 24 fps, without a soundtrack."""
import argparse
from collections import defaultdict
import json
import os
from pathlib import Path
import subprocess


FPS = 24
# Exposures, then output frames. The plate slot and the separate reference files
# are different studies. Do not substitute the clamp sample's 42.8% here.
COUNTS = dict(home=1, new=48, part=56, measure=1, distance=1, library=1,
              dimensions=48, box=60, impact=100, stop=56, tool23=36, tool27=36,
              reach=88, finish=120, result=1, drawing=50, mesh=55, signature=90)
# Use the entire application window in every frame, including the short edit.
CUT = [
    ("home", 48), ("new", 84), ("home", 24), ("part", 90),
    ("measure", 28), ("distance", 60), ("library", 60), ("dimensions", 78),
    ("box", 84), ("stop", 78), ("tool23", 54), ("tool27", 66),
    ("finish", 140), ("result", 42), ("drawing", 54), ("mesh", 66),
]
SHORT = [
    ("part", 54), ("dimensions", 42), ("box", 46), ("stop", 48),
    ("tool23", 36), ("tool27", 38), ("finish", 78), ("result", 18),
]


def read(folder):
    groups = defaultdict(list)
    for line in (folder/"poses.txt").read_text().splitlines():
        row = json.loads(line)
        groups[row["shot"]].append(row)
    if {k:len(v) for k,v in groups.items()} != COUNTS:
        raise ValueError("Capture incomplete")
    for shot in ["impact","stop","tool23"]:
        if not groups[shot][-1]["contact"]:
            raise ValueError("Missing modeled contact")
    if any(r["contact"] for s in ["tool27","reach","finish","result"] for r in groups[s]):
        raise ValueError("Unexpected contact on T27")
    return groups


def render(folder, out, short):
    shots = SHORT if short else CUT
    sources = read(folder)
    if sum(n for _, n in shots) != FPS * (15 if short else 44):
        raise ValueError("Unexpected edit duration")
    # Pipe the actual screen captures directly into FFmpeg. No crop or overlays.
    cmd = [os.environ.get("FFMPEG","ffmpeg"),"-v","error","-y","-f","image2pipe",
           "-framerate",str(FPS),"-vcodec","mjpeg","-i","pipe:0","-an",
           "-vf","scale=1920:1080:force_original_aspect_ratio=decrease:force_divisible_by=2,pad=1920:1080:(ow-iw)/2:(oh-ih)/2:0xf3f3f5,setsar=1",
           "-c:v","libx264","-threads","4","-preset","fast","-crf","15",
           "-pix_fmt","yuv420p","-movflags","+faststart",
           "-metadata","title=QCAM desktop",
           "-metadata","comment=Simulation. OpenPocket shell by TanskiSzymon, CERN-OHL-P-2.0. https://github.com/TanskiSzymon/open-pocket",str(out)]
    with subprocess.Popen(cmd,stdin=subprocess.PIPE) as proc:
        for name, length in shots:
            rows = sources[name]
            for i in range(length):
                row = rows[round(i*(len(rows)-1)/(length-1))]
                if row["width"] != 1920 or row["height"] not in (1080, 1144):
                    raise ValueError("Expected full application capture")
                proc.stdin.write((folder/row["file"]).read_bytes())
        proc.stdin.close()
        if proc.wait():
            raise RuntimeError("Encoder failed")


if __name__=="__main__":
    p = argparse.ArgumentParser()
    p.add_argument("frames", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--short", action="store_true")
    a = p.parse_args()
    render(a.frames, a.output, a.short)

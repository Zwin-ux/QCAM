"""Render PTS-based movies of a QCAM desktop take without replacing pixels or changing sequence."""

import argparse
from bisect import bisect_left, bisect_right
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import zlib

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("folder", type=Path)
parser.add_argument("mode", choices=("full", "quick", "study"))
parser.add_argument("--ffmpeg", default="ffmpeg")
parser.add_argument("--output", type=Path, help="New .mp4 path in an existing directory")
parser.add_argument("--dry-run", action="store_true")
args = parser.parse_args()
if not __debug__:
    raise SystemExit("Run with checks enabled.")
os.umask(0o077)
root = args.folder.absolute()
source = root / "session.json"
report = json.loads(source.read_bytes())
assert report["complete"] and not report["errors"] and report["format"] == "qcam.desktop.record/1"
assert report["width"] == 1920 and report["height"] == 1080
times, names, hashes = zip(*report["frames"])
assert list(times) == sorted(set(times))
assert list(names) == [f"{k:06d}" for k in range(len(names))]
marks = report["marks"]
tags = list(marks)
assert sorted(marks.values()) == list(marks.values())
original = report["seconds"]
fps = 60
full = args.mode == "full"
chapters = []
if full:
    seconds = original
    n = round(original * fps)
    # Quantize the input timestamps onto 60 Hz. Every changed grab is included,
    # even if two consecutive grabs would round to one output frame.
    starts = [0]
    for j, t in enumerate(times[1:], 1):
        starts.append(max(starts[-1] + 1, round(t * fps)))
    assert starts[-1] < n
    mapping = [max(0, bisect_right(starts, f) - 1) for f in range(n)]
    assert set(mapping) == set(range(len(times)))
    maximum_drift = max(abs(f / fps - t) for t, f in zip(times, starts))
    assert maximum_drift < 0.075
    chapters = [dict(stage=k, source=marks[k], output=marks[k]) for k in tags]
else:
    seconds = 18 if args.mode == "quick" else 54
    n = round(seconds * fps)
    weights = dict(
        compare=1.85,
        review=0.72,
        tools=0.86,
        coverage=0.69,
        playing=3.30,
        removal=0.73,
        back=0.55,
        revised=0.49,
        launch=0.62,
        blank=0.25,
        base=0.49,
        boss=0.41,
        bore=0.38,
        seat=0.42,
        bolt=0.48,
        slots=0.47,
        relief=0.60,
        history=1.04,
        diameter=0.43,
        undo=0.23,
        redo=0.26,
        color=1.24,
        inspect=0.77,
        save=0.61,
        export=0.56,
        saved=0.20,
        new=0.63,
        reopened=1.32,
        result=0.59,
    )

    def weight(tag):
        if tag in weights:
            return weights[tag]
        if tag.endswith("-apply"):
            return 0.18
        if tag.endswith("-click"):
            return 0.31
        if tag.endswith("-draw"):
            return max(0.82, min(1.74, (marks[tag[:-5] + "-apply"] - marks[tag]) * 0.21))
        return 0.72

    durations = [weight(k) for k in tags]
    ends = [round(n * sum(durations[: i + 1]) / sum(durations)) for i in range(len(tags))]
    # Allocate time in the order of the actual captures. In a fast timeline a
    # complete click may be shorter than one sample. Guarantee the viewer sees
    # the down state, the end of a drag, the release, and the next key result.
    # The longer study retains every changed grab from the original session.
    expected = []

    def output_time(t):
        if t >= original:
            return n
        i = max(0, bisect_right(list(marks.values()), t) - 1)
        start = marks[tags[i]] if i else 0
        stop = marks[tags[i + 1]] if i + 1 < len(tags) else original
        begin = ends[i - 1] if i else 0
        return begin + (ends[i] - begin) * (t - start) / (stop - start)

    for a, b in zip(times, (*times[1:], original)):
        expected.append(output_time(b) - output_time(a))
    minima = [int(args.mode == "study")] * len(times)
    minima[0] = minima[-1] = 1
    first = None
    for event in report["events"]:
        at, kind = event[:2]
        i = min(len(times) - 1, bisect_left(times, at))
        if kind == "down":
            assert first is None
            first = i
        elif kind == "up":
            assert first is not None and first < i and times[i] >= at
            hold = 4 if args.mode == "quick" else 6
            last_frame = None
            for j in range(hold):
                frame = first + round((i - 1 - first) * j / (hold - 1))
                if frame != last_frame:
                    placed = 0
                placed += 1
                minima[frame] = max(minima[frame], placed)
                last_frame = frame
            minima[i] = max(minima[i], 1)
            first = None
        elif kind == "key":
            minima[i] = max(minima[i], 1)
    assert first is None and sum(minima) < n
    low, high = 0.0, 1.05
    for _ in range(48):
        scale = (low + high) / 2
        if sum(max(w * scale, k) for w, k in zip(expected, minima)) < n:
            low = scale
        else:
            high = scale
    mapping = []
    target_count = 0.0
    for i, (w, k) in enumerate(zip(expected, minima)):
        target_count += max(k, w * high)
        count = round(target_count) - len(mapping)
        assert count >= k
        mapping.extend([i] * count)
    assert len(mapping) == n and mapping == sorted(mapping)
    if args.mode == "study":
        assert set(mapping) == set(range(len(times)))
    for k in tags:
        t = marks[k]
        # A chapter may start while a still frame is held.
        i = max(0, bisect_right(times, t) - 1)
        last = times[i + 1] if i + 1 < len(times) else original
        first = bisect_left(mapping, i)
        stop = bisect_right(mapping, i)
        out = first + (stop - first) * (t - times[i]) / (last - times[i])
        chapters.append(dict(stage=k, source=t, output=round(out / fps, 4)))
clicks = []
for ev in report["events"]:
    if ev[1] == "down":
        begin = ev
    elif ev[1] == "up":
        first = bisect_left(mapping, bisect_left(times, begin[0]))
        stop = bisect_left(mapping, bisect_left(times, ev[0]))
        assert first < stop and stop < len(mapping)
        clicks.append(dict(control=begin[4], source=begin[0], output_frame=first, held_frames=stop - first))
assert clicks
target = args.output or root / (args.mode + ".mp4")
assert target.suffix == ".mp4"
assert not target.exists() and not target.with_suffix(".json").exists()
print(
    args.mode,
    n,
    len(times),
    len(set(mapping)),
    len(clicks),
    "clicks",
    min(c["held_frames"] for c in clicks),
    "minimum frames",
    flush=True,
)
if args.dry_run:
    raise SystemExit(0)
audit = dict(
    format="qcam.desktop.movie/1",
    source=sha256(source.read_bytes()).hexdigest(),
    seconds=round(n / fps, 5),
    presses=clicks,
    source_seconds=original,
    frames=n,
    fps=fps,
    chapters=chapters,
    source_frames=len(times),
    used_frames=len(set(mapping)),
    cut="real time" if full else "variable speed, chronological, press frames retained",
    source_frame_for_each_output=mapping,
)
if full:
    audit["max_timestamp_error"] = round(maximum_drift, 6)
cmd = [
    args.ffmpeg,
    "-nostdin",
    "-n",
    "-loglevel",
    "error",
    "-f",
    "rawvideo",
    "-pix_fmt",
    "bgra",
    "-s",
    "1920x1080",
    "-r",
    str(fps),
    "-i",
    "pipe:0",
    "-an",
    "-vf",
    "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p",
    "-c:v",
    "libx264",
    "-pix_fmt",
    "yuv420p",
    "-preset",
    "veryfast",
    "-crf",
    "15",
    "-threads",
    "3",
    "-g",
    str(fps * 2),
    "-colorspace",
    "bt709",
    "-color_primaries",
    "bt709",
    "-color_trc",
    "bt709",
    "-movflags",
    "+faststart",
    "-map_metadata",
    "-1",
    "-metadata",
    "title=QCAM Create | " + ("Full desktop session" if full else "From sketch to solid"),
    str(target),
]
prev = None
with subprocess.Popen(cmd, stdin=subprocess.PIPE) as proc:
    for q, i in enumerate(mapping):
        if i != prev:
            raw = zlib.decompress((root / "frames" / names[i]).read_bytes())
            assert len(raw) == 1920 * 1080 * 4 and sha256(raw).hexdigest() == hashes[i]
            prev = i
        proc.stdin.write(raw)
        if q and q % 600 == 0:
            print(q, flush=True)
    proc.stdin.close()
    assert proc.wait() == 0
verify = subprocess.check_output(
    [
        args.ffmpeg,
        "-nostdin",
        "-loglevel",
        "error",
        "-xerror",
        "-threads",
        "2",
        "-i",
        str(target),
        "-progress",
        "pipe:1",
        "-f",
        "null",
        "-",
    ],
    text=True,
)
assert int(verify.rsplit("frame=", 1)[1].splitlines()[0]) == n
audit["movie"] = sha256(target.read_bytes()).hexdigest()
with target.with_suffix(".json").open("x") as f:
    json.dump(audit, f, indent=1, allow_nan=False)
print("decoded and matched", n, target.stat().st_size, flush=True)

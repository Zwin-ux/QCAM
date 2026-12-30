"""Build the local recordings player and verify each accompanying session/file map."""

import argparse
from base64 import b64encode
from bisect import bisect_left, bisect_right
from hashlib import sha256
import json
from math import pi
from pathlib import Path
import plistlib
import sys

OPTIONAL = ("Mill", "Bearing")
MEASURED_VERSIONS = ("0.4.0", "0.4.1")
POCKET_EDIT = "Edit pocket start in revision B · Step 04"
KEEP_DEPTH = "Keep depth · Set Start Z to the boss top at 23 mm · 5 mm deep · Floor Z 18 mm"

FILMS = {
    "Carrier": (
        "Bearing carrier",
        "Widen the bore from Ø36 to Ø40 while keeping the seat and eight bolt holes.",
        [
            ("base-draw", "Draw a rounded base"),
            ("boss-draw", "Raise the circular boss"),
            ("bore-draw", "Cut the Ø36 bore"),
            ("seat-draw", "Pocket the Ø50 seat"),
            ("bolt-draw", "Pattern eight bolt holes"),
            ("slots-draw", "Lay out four slots"),
            ("relief-draw", "Pocket both sides"),
            ("history", "Change the bore to Ø40"),
            ("undo-click", "Undo and redo"),
            ("color", "Orbit and inspect"),
        ],
    ),
    "Clevis": (
        "Fork clevis",
        "Plot each cheek point by point, bridge the two with webs and cut one pin bore through both.",
        [
            ("lower-draw", "Trace the lower cheek"),
            ("heel-draw", "Raise the heel"),
            ("webs-draw", "Add paired webs"),
            ("upper-draw", "Trace the upper cheek"),
            ("pin-draw", "Cut through both cheeks"),
            ("mounts-draw", "Add mounting holes"),
            ("color", "Inspect the fork gap"),
        ],
    ),
    "Optics": (
        "Optical adapter",
        "Build a stepped lens seat, then index the mounting holes and the four shallow slots.",
        [
            ("base-draw", "Extrude a circular base"),
            ("collar-draw", "Raise the collar"),
            ("lands-draw", "Pattern four screw lands"),
            ("bolt-draw", "Cut the screw bores"),
            ("bore-draw", "Open the Ø36 aperture"),
            ("seat-draw", "Pocket the Ø48 seat"),
            ("slots-draw", "Pattern four indexing slots"),
            ("color", "Orbit and inspect"),
        ],
    ),
    "Plate44": (
        "Slotted plate",
        "Lengthen the slot from 36 to 44 mm, compare the 640 mm³ change and review nominal removal.",
        [
            ("base-draw", "Extrude the blank"),
            ("bolt-draw", "Lay out four bores"),
            ("slot-draw", "Cut the 36 mm slot"),
            ("history", "Extend the slot to 44 mm"),
            ("compare", "Compare both revisions"),
            ("review", "Open stock review"),
            ("tools", "Check the tool library"),
            ("playing", "Play nominal removal"),
            ("removal", "Save the stock study"),
        ],
    ),
    "Mill": (
        "Virtual Mill",
        "The older path leaves about 640 mm³ at the ends of the 44 mm slot and 896 mm³ in four untouched holes. The grid detected no missing stock outside the openings.",
        [
            ("launch", "Start in QCAM Native"),
            ("library", "Choose the tool library"),
            ("plate-open", "Open the exported STEP"),
            ("mill-program", "Open the older QA path"),
            ("review-request", "Review the Working copy"),
            ("stock-open", "Enter stock and cutter"),
            ("play-path", "Play the sampled cut"),
            ("path-result", "Step back to the plunge"),
            ("compare-open", "Align plate and stock"),
            ("compare-result", "Check final stock"),
            ("choose-slot", "Locate uncut slot ends"),
            ("back-to-part", "Return to the plate"),
        ],
    ),
    "Bearing": (
        "Bearing seat",
        "Raise the boss from 12 to 13 mm, then lift the concentric seat from Z22 to Z23. "
        "The seat edit adds 706.858 mm³ at the lower surface and removes the same volume above.",
        [
            ("launch", "Open a blank sketch"),
            ("base-draw", "Draw the rounded base"),
            ("boss-draw", "Raise the circular boss"),
            ("seat-draw", "Pocket the concentric seat"),
            ("bolt-draw", "Pattern the bolt holes"),
            ("history", "Raise the boss to 13 mm"),
            ("offset", "Find the seat 1 mm below the top"),
            ("seat-click", "Edit step 04"),
            ("equal", "Compare equal added and removed volumes"),
            ("low", "Find the lower slice in Right view"),
            ("upper", "Find the upper slice"),
            ("review-save", "Save both design histories"),
            ("save", "Save the design and export STEP"),
            ("review-reopened", "Reopen the saved comparison"),
            ("reopened", "Reopen the editable bearing"),
        ],
    ),
}


def fingerprint(path):
    return sha256(path.read_bytes()).hexdigest()


def portable_copy(path, expected, cap):
    # Browsers can treat other file: URLs as cross-origin pages and ignore
    # download. Only package the small, fixed, receipt-bound CAD files.
    assert not path.is_symlink() and path.is_file()
    with path.open("rb") as source:
        data = source.read(cap + 1)
    assert 0 < len(data) <= cap and sha256(data).hexdigest() == expected, "Unverified download"
    return b64encode(data).decode("ascii")


def verify_seat_reading(session):
    """Bind this particular 0.4 example to the tool, location and two readings."""
    observed = session["measurement"]
    assert observed["u_mm"] == 22.5 and observed["direction"] == "X axis"
    assert observed["spans_mm"] == {"before": [[0, 17], [22, 23]], "after": [[0, 18]]}
    assert observed["added"] == "Added 1 mm" and observed["removed"] == "Removed 1 mm"
    assert [" ".join(row.split()) for row in observed["readings"]] == [
        "A Z 0 to 17, 22 to 23 mm",
        "B Z 0 to 18 mm",
    ]
    marks = session["marks"]
    when = [
        marks[key] for key in ("equal", "section-click", "wall", "pick", "line", "across", "review", "low")
    ]
    assert when == sorted(set(when))
    # A screenshot of the result alone does not establish how it was reached.
    for start, end, name in (
        ("section-click", "wall", "Inspect seat section…"),
        ("wall", "pick", "A Baseline seat section"),
        ("pick", "line", "Signed U position in mm"),
        ("line", "across", "Full section"),
        ("across", "review", "Done"),
    ):
        presses = [e for e in session["events"] if marks[start] <= e[0] < marks[end] and e[1] == "down"]
        assert len(presses) == 1 and " ".join(presses[0][4].split()) == name, name
        if end == "line":
            keys = [e[4] for e in session["events"] if presses[0][0] < e[0] < marks[end] and e[1] == "key"]
            assert keys[-5:] == ["2", "2", ".", "5", "\r"], "Missing station entry"


def inspect_presses(events, times, cuts):
    """Find the first retained down image in each cut without copying any keystrokes."""
    labels = {"fileNameEdit": "File name", "qt_scrollarea_viewport": "Scrollable view", "main": "Main view"}
    labels.update({POCKET_EDIT: "Edit pocket start", KEEP_DEPTH: "Keep depth at 5 mm"})
    inputs = []
    pending = None
    previous = -1
    for event in events:
        if event[1] == "down":
            assert pending is None and previous <= event[0]
            pending = event
        if event[1] == "up":
            assert pending is not None and pending[0] < event[0]
            start = bisect_left(times, pending[0])
            end = bisect_left(times, event[0])
            assert start < end, "No image of this press"
            label = " ".join(pending[4].split())
            assert label and len(label) <= 160
            frames = {}
            for cut, retained in cuts.items():
                idx = bisect_left(retained, start)
                assert idx < len(retained) and start <= retained[idx] < end, "Missing press in " + cut
                frames[cut] = idx
            inputs.append(dict(label=labels.get(label, label), time=pending[0], frames=frames))
            previous = event[0]
            pending = None
    assert pending is None and inputs
    return inputs


def bearing_details(part, session, final):
    """Bind the portable comparison to the three observed build states."""
    from studio import design_pair

    assert session["app"] == "QCAM Create" and session["scale"] == 1.25
    assert session["source"] == "offscreen Qt Window from signed bundle"
    states = {item["tag"]: item for item in session["checks"]}
    original, raised, corrected = (states[tag] for tag in ("relief", "height", "raise-seat"))
    assert all(item["features"] == 7 for item in (original, raised, corrected, final))
    assert len({item["step"] for item in (original, raised, corrected)}) == 3
    assert (corrected["plan"], corrected["step"]) == (final["plan"], final["step"]), (
        "The reopened bearing must match the corrected bearing."
    )
    assert [item["tag"] for item in session["comparisons"]] == ["offset", "equal", "review-reopened"]
    offset, equal, reopened = session["comparisons"]
    assert offset["steps"] == {"before": original["step"], "after": raised["step"]}
    assert any("1 mm below pad top" in item["detail"] for item in offset["changes"])
    assert (offset["saved"], equal["saved"], reopened["saved"]) == (False, False, True)
    expected_steps = {"before": raised["step"], "after": final["step"]}
    assert equal["steps"] == reopened["steps"] == expected_steps, (
        "The open and saved comparisons must identify the same two builds."
    )

    with (part / "Bearing.qcompare").open("rb") as handle:
        raw = handle.read(design_pair.LIMIT + 1)
    digest = sha256(raw).hexdigest()
    assert digest == session["comparison_sha256"], "The comparison file changed after recording."
    pair = design_pair.loads(raw)
    for snapshot, state in ((pair.before, raised), (pair.after, final)):
        assert sha256(snapshot.plan).hexdigest() == state["plan"] and snapshot.step == state["step"], (
            "Both saved design histories must match the recorded plan and STEP hashes."
        )

    before, after = (snapshot.design()["features"] for snapshot in (pair.before, pair.after))
    assert before[1]["op"] == "pad" and before[1]["depth"] == 13
    assert before[3]["op"] == "pocket" and before[3]["shape"] == "circle" and before[3]["z"] == 22
    moved = before.copy()
    moved[3] = dict(moved[3], z=23)
    assert len(before) == 7 and moved == after, "The paired histories must differ only at the seat Z level."
    material = json.loads(pair.expected)
    assert material == equal["material"] == reopened["material"]
    assert abs(material["net_volume_mm3"]) < 1e-8
    for kind, limits in (("added", [17, 18]), ("removed", [22, 23])):
        assert abs(material[kind]["volume_mm3"] - 225 * pi) < 1e-6
        assert material[kind]["bounds_mm"][2::3] == limits

    raw_plist = (part / "Proof" / "Info.plist").read_bytes()
    assert session["files"]["Contents/Info.plist"] == sha256(raw_plist).hexdigest(), (
        "The bundle plist must match the recording's hash."
    )
    version = plistlib.loads(raw_plist)["CFBundleShortVersionString"]
    assert version in {"0.3.0", *MEASURED_VERSIONS}
    actions = [
        " ".join(event[4].split())
        for event in session["events"]
        if event[1] == "down"
        and session["marks"]["seat-click"] <= event[0] < session["marks"]["raise-seat-apply"]
    ]
    if version == "0.4.1":
        assert actions == [POCKET_EDIT, KEEP_DEPTH], "Show the pocket edit and Keep depth in order."
    else:
        assert "Edit step 04" in actions, "Show the original seat edit."
    if version in MEASURED_VERSIONS:
        verify_seat_reading(session)
    else:
        assert "measurement" not in session and "section-click" not in session["marks"]
    return dict(version=version, comparison=digest)


def closeup(root, log, session, cuts, markers):
    movie = root / "QCAM-Bearing.mp4"
    receipt = root / "Proof" / "Bearing" / "Edit.json"
    if not movie.exists() and not receipt.exists():
        return {}
    record = json.loads(receipt.read_bytes())
    assert record["format"] == "qcam.edit/1" and record["fps"] == 60 and record["duration"] == 19.8
    assert record["session_sha256"] == {"Bearing": fingerprint(log)}
    assert record["movie_sha256"] == fingerprint(movie)
    assert len(record["timeline"]) == record["frames"] == 1188
    frames, crops = [], []
    for name, i, x, y, width in record["timeline"]:
        assert name == "Bearing" and type(i) is int and 0 <= i < len(session["frames"])
        assert 576 <= width <= 1920 and x >= 0 and y >= 0
        assert x + width <= 1920.001 and y + width * 9 / 16 <= 1080.001
        frames.append(i)
        crops.append([x, y, width])
    assert frames == sorted(frames) and set(frames) == set(cuts["18s"])
    times = [session["frames"][i][0] for i in frames]
    # The press and the same region of the app must be visible together.
    pending = None
    for event in session["events"]:
        if event[1] == "down":
            assert pending is None
            pending = event
        if event[1] != "up":
            continue
        start = bisect_left(times, pending[0])
        stop = bisect_left(times, event[0])
        px, py = [round(coord * session["scale"]) for coord in pending[2:4]]
        assert stop - start >= 4 and all(
            x <= px < x + width and y <= py < y + width * 9 / 16 for x, y, width in crops[start:stop]
        ), "A recorded press is outside the close-up"
        pending = None
    assert pending is None
    cuts["Zoom"] = frames

    # Camera cuts can stretch a held image. A later action can start on
    # the very same image as an earlier chapter. Carry its relative position
    # within the hold so the two links do not both jump to the first frame.
    def zoom_frame(frame):
        quick = cuts["18s"]
        image = quick[frame]
        first = bisect_left(quick, image)
        last = bisect_right(quick, image) - 1
        start = bisect_left(frames, image)
        end = bisect_right(frames, image) - 1
        if first == last:
            return start
        return start + round((frame - first) * (end - start) / (last - first))

    markers["Zoom"] = {stage: zoom_frame(frame) for stage, frame in markers["18s"].items()}
    return {"crops": crops}


def prepare(root, name):
    part = root / "Speedpaints" / name
    proof = part / "Proof"
    log = proof / "Session.json"
    session = json.loads(log.read_bytes())
    assert session["complete"] and not session["errors"]
    assert session["format"] == "qcam.desktop.record/1"
    assert session["recorder"] == fingerprint(proof / "Record.py")
    assert session["width"] == 1920 and session["height"] == 1080
    final = session["checks"][-1]
    model = "Plate44" if name == "Mill" else name
    files = root / "Speedpaints" / model
    step = fingerprint(files / f"{model}.step")
    if name == "Mill":
        assert session["driver"] == fingerprint(proof / "plate44_gestures.py")
        assert final["plate_sha256"] == step
        assert final["grid"] == [400, 240] and final["spacing_mm"] == 0.25
        assert final["slot_remaining_mm3"] == 640 and final["holes_remaining_mm3"] == 896
        assert final["remaining_mm3"] == 1536 and final["missing_mm3"] == 0
        assert final["slot_outline"] and final["playback_removed_mm3"] == 2712
        assert final["early_event_removed_mm3"] == 632
        final = json.loads((files / "Proof" / "Session.json").read_bytes())["checks"][-1]
    assert final["tag"] == "reopened"
    assert step == final["step"]
    assert fingerprint(files / f"{model}.qdesign") == final["plan"]
    details = bearing_details(part, session, final) if name == "Bearing" else {}
    if name != "Mill":
        documents = {
            "qdesign": portable_copy(files / f"{model}.qdesign", final["plan"], 128 * 1024),
            "step": portable_copy(files / f"{model}.step", final["step"], 1024 * 1024),
        }
        if name == "Bearing":
            documents["qcompare"] = portable_copy(
                part / "Bearing.qcompare", details["comparison"], 128 * 1024
            )
        details["documents"] = documents
    times = [frame[0] for frame in session["frames"]]
    assert times == sorted(set(times))
    positions = []
    # Store only positions. A playback focus never needs the pressed keys.
    for ev in session["events"]:
        if ev[1] in ("move", "down", "up"):
            x, y = [round(c * session["scale"]) for c in ev[2:4]]
            positions.append([bisect_left(times, ev[0]), x, y])
    starts = [e[0] for e in session["events"] if e[1] == "down"]
    ends = [e[0] for e in session["events"] if e[1] == "up"]
    assert len(starts) == len(ends) > 0
    cuts = {}
    markers = {}
    for cut in ("18s", "54s", "Full"):
        stem = f"{name}-{cut}"
        receipt = json.loads((proof / f"{stem}.json").read_bytes())
        assert receipt["movie"] == fingerprint(part / f"{stem}.mp4")
        assert receipt["source"] == fingerprint(log)
        assert receipt["fps"] == 60 and receipt["source_frames"] == len(times)
        frames = receipt["source_frame_for_each_output"]
        assert len(frames) == receipt["frames"] and frames == sorted(frames)
        assert frames[0] == 0 and frames[-1] == len(times) - 1
        assert len(set(frames)) == receipt["used_frames"]
        if cut != "18s":
            assert len(set(frames)) == len(times)
        mapped_times = [times[f] for f in frames]
        interval = min(
            bisect_left(mapped_times, b) - bisect_left(mapped_times, a) for a, b in zip(starts, ends)
        )
        assert interval >= {"18s": 4, "54s": 6, "Full": 1}[cut]
        cuts[cut] = frames
        # A chapter can begin while the image is held. The first later
        # capture can be seconds away or even past the end of the film.
        markers[cut] = {}
        for mark in receipt["chapters"]:
            stage = mark["stage"]
            assert stage not in markers[cut] and mark["source"] == session["marks"][stage]
            frame = round(mark["output"] * receipt["fps"])
            assert 0 <= frame < len(frames)
            markers[cut][stage] = 0 if stage == "launch" else frame
    if name == "Bearing":
        details.update(closeup(root, log, session, cuts, markers))
    title, story, steps = FILMS[name]
    if name == "Bearing" and details["version"] == "0.4.1":
        steps = [(key, "Edit pocket start" if key == "seat-click" else title) for key, title in steps]
        story = (
            "Raise the boss by 1 mm. Move the pocket start from Z22 to Z23 and keep the 5 mm depth. "
            "The floor rises from Z17 to Z18. The shape changes while the volume stays the same. "
            "The edit adds 706.858 mm³ at the floor and removes the same volume at the top."
        )
    if name == "Bearing" and details["version"] in MEASURED_VERSIONS:
        story += (
            " At X = +22.5 mm in the XZ section, read along Z. The top loses 1 mm and the floor gains 1 mm."
        )
        at = next(i for i, (key, _) in enumerate(steps) if key == "low")
        steps = (
            steps[:at]
            + [
                ("section-click", "Inspect the seat section"),
                ("line", "Read the spans at +22.5 mm"),
                ("across", "Check the full section"),
            ]
            + steps[at:]
        )
    if name not in OPTIONAL:
        steps = [
            ("launch", "Open a blank sketch"),
            *steps,
            ("save", "Save and export STEP"),
            ("new", "Clear and reopen"),
        ]
    chapters = {}
    for cut, starts_by_stage in markers.items():
        beginnings = [starts_by_stage[k] for k, _ in steps]
        assert beginnings == sorted(set(beginnings)) and beginnings[0] == 0
        chapters[cut] = [[starts_by_stage[k], label] for k, label in steps]
    bounds = final["geometry"]["bounds_mm"]
    dimensions = " × ".join(f"{b - a:g}" for a, b in zip(bounds[:3], bounds[3:])) + " mm"
    return dict(
        name=name,
        model=model,
        title=title,
        story=story,
        dimensions=dimensions,
        features=final["features"],
        presses=len(starts),
        chapters=chapters,
        cuts=cuts,
        positions=positions,
        inputs=inspect_presses(session["events"], times, cuts),
        step=final["step"],
        **details,
    )


def build(root):
    recordings = [
        prepare(root, name)
        for name in FILMS
        if name not in OPTIONAL or (root / "Speedpaints" / name).exists()
    ]
    data = json.dumps(recordings, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    folder = Path(__file__).parent
    js = (folder / "watch.js").read_text(encoding="utf8")
    template = (folder / "watch.html").read_text(encoding="utf8")
    icon = b64encode((folder.parent / "assets/icon.png").read_bytes()).decode("ascii")
    integrity = b64encode(sha256(js.encode()).digest()).decode("ascii")
    html = template.replace("%%INTEGRITY%%", integrity).replace("%%ICON%%", icon).replace("%%CODE%%", js)
    html = html.replace("%%FILMS%%", data.replace("<", r"\u003c"))
    assert "%%" not in html
    with (root / "Watch.html").open("x", encoding="utf8", newline="") as handle:
        handle.write(html)
    print(f"{len(recordings)} verified recordings, {sum(r['presses'] for r in recordings)} presses")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run with checks enabled.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("library", type=Path, help="Existing package directory containing Speedpaints")
    source = Path(__file__).resolve().parent.parent
    sys.path[:0] = [str(source), str(source / "engine")]
    build(parser.parse_args().library)

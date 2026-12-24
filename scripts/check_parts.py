"""Reproduce the public STEP corpus regression locally. No network requests."""
import argparse
import hashlib
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from desktop.geometry.step_engine import analyze

KINDS = ("Pocket", "Slot", "Blind hole", "Through hole", "Bore segment")
# Pinned Git blobs and observed outputs, not independent design tolerances.
CASES = {
    "LCD-knob.stp": ("9e755a8255d0f3d8c8d96a846b9c6936f0dc20fc",
        [31.2981, 36.1407, 8], 64, [0, 0, 0, 0, 1]),
    "extruder-motor-plate.stp": ("cc8609e3a5a7640769545ccb131080b78bec2ae0",
        [48, 54.85, 11], 208, [1, 0, 1, 0, 5]),
    "fs-lever.stp": ("4fa20853cd301132eb2a5b089406a0163a236f0f",
        [11.675, 20.7656, 9.75], 46, [0, 0, 0, 0, 1]),
    "openpocket-button-cap.step": ("0b14f180c1baa72a2aee9e0da333fef8eb2c6484",
        [6.2, 3, 6.2], 8, [0, 0, 1, 0, 0]),
    "openpocket-lid.step": ("912fd8cb30295a90b178e68f636e65b3b870f938",
        [78.2, 46.2, 2], 357, [1, 0, 1, 14, 4]),
    "openpocket-rf-insert.step": ("473f7de2080b5e622705fbeaa7bac08c78255543",
        [12.8, 34.8, 2], 24, [0, 0, 0, 0, 0]),
    "openpocket-shell.step": ("163046f99b25a318eec2b239ffb3230290c3ef52",
        [80, 48, 12.6], 971, [0, 0, 8, 1, 1]),
    "openpocket-tray.step": ("78617ce90fda1226fa598a505035ed2822863b30",
        [76.15, 44.1, 7], 154, [0, 0, 0, 0, 0]),
    "y-belt-holder.stp": ("65e9e14661fcc66b2819077423061132069d9a5e",
        [21.5, 26.44, 18], 141, [0, 0, 0, 2, 2]),
    "y-belt-idler.stp": ("a7f65c28c1e009f60913929995fd58985626dd62",
        [23, 34, 25], 143, [0, 0, 0, 2, 4]),
    "y-motor-holder.stp": ("0763404162514a35a8a5c808710290ec9ff84f0b",
        [42, 48, 19], 175, [0, 0, 0, 2, 4]),
    "y-rod-holder.stp": ("6aaff40451be31bb6542ffd2f42ccc39a30b5b11",
        [27.9546, 17.375, 10], 110, [0, 0, 0, 0, 7]),
}


def check(path, expected):
    blob, size, faces, features = expected
    data = path.read_bytes()
    digest = hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()
    if digest != blob:
        raise ValueError("Different source revision")
    r = analyze(path)
    counts = [sum(f["kind"] == kind for f in r["features"]) for kind in KINDS]
    if counts != features or len(r["faces"]) != faces:
        raise ValueError(f"Changed counts {counts} on {len(r['faces'])} faces")
    if any(abs(a-b) > 0.0001 for a, b in zip(size, r["size"])):
        raise ValueError("Bounds changed")
    # Independent text-level sanity check for these specific millimetre files.
    # A matching radius somewhere in the source does not prove feature identity.
    radii = [float(x) for x in re.findall(
        rb"CYLINDRICAL_SURFACE\s*\(\s*'[^']*'\s*,\s*#\d+\s*,\s*([\d.Ee+-]+)", data)]
    for f in r["features"]:
        if "diameter" in f and not any(abs(f["diameter"]-2*rad) < 1e-5 for rad in radii):
            raise ValueError("No matching STEP cylinder radius")
    return counts


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path, nargs="?", default=ROOT / "private/bench")
    args = parser.parse_args()
    errors = 0
    for name, expected in CASES.items():
        try:
            print(name, check(args.folder / name, expected))
        except Exception as error:
            print("FAILED", name, error)
            errors += 1
    print(f"{len(CASES)-errors} of {len(CASES)} public parts passed")
    sys.exit(int(errors > 0))

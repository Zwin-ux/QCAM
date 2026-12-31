"""Assemble the self-contained QCAM player from public assets using Python 3."""

import argparse
from base64 import b64encode
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
import struct
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parent


def read(path):
    return (ROOT / path).read_text(encoding="utf-8")


def b64(data):
    return b64encode(data).decode("ascii")


def samples():
    checks = json.loads(read("Checks.json"))["files"]

    def part(n, extension):
        name = f"Plate{n}.{extension}"
        data = (ROOT / "parts" / name).read_bytes()
        if sha256(data).hexdigest() != checks[name]:
            raise ValueError(f"Sample checksum mismatch for {name}")
        return data

    models = {}
    for n in range(36, 45):
        archive = part(n, "zip")
        with ZipFile(BytesIO(archive)) as bundle:
            mesh = bundle.read("model.stl")
            report = json.loads(bundle.read("report.json"))
        item = {
            "volume": round(report["nominal"]["volume_mm3"], 6),
            "frames": struct.unpack_from("<I", mesh, 80)[0],
            "zip_sha256": sha256(archive).hexdigest(),
            "stl_sha256": sha256(mesh).hexdigest(),
            "archive": b64(archive),
            "mesh": b64(mesh),
        }
        for ext in ("qdesign", "step", "qcompare"):
            if n == 36 and ext == "qcompare":
                continue  # Plate36 is the reference for each comparison.
            data = part(n, ext)
            item[ext] = b64(data)
            item[ext + "_sha256"] = sha256(data).hexdigest()
        models[str(n)] = item
    return json.dumps(models, separators=(",", ":"))


def build():
    models = samples()
    digest = sha256(models.encode()).hexdigest()
    js = ("(() => {\n" + read("../create/engine/viewport.js") + read("viewport.js") + "\n"
          + f'const samplesHash="{digest}";\n' + read("Screening.js") + "\n})();")
    css = read("Screening.css")
    assets = {
        "JS": js,
        "CSS": css,
        "ICON": b64((ROOT.parent / "create/assets/icon.png").read_bytes()),
        "MODELS": models,
        "SCRIPT": b64(sha256(js.encode()).digest()),
        "STYLE": b64(sha256(css.encode()).digest()),
        "REEL": b64((ROOT / "films/trailer.mp4").read_bytes()),
        "REELCC": read("films/trailer.vtt"),
        "FILM": b64((ROOT / "films/slot.mp4").read_bytes()),
        "CC": read("films/slot.vtt"),
    }
    for key in ("JS", "MODELS", "CC", "REELCC", "CSS"):
        if re.search(r"</(?:script|style)", assets[key], re.I):
            raise ValueError(f"Unexpected closing tag in {key}")
    html = re.sub(r"!([A-Z]+)!", lambda match: assets[match[1]], read("Screening.html"))
    return (html + "<!--\n" + read("../LICENSE") + "-->\n").encode()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="compare without writing")
    args = parser.parse_args()
    page = build()
    target = ROOT / "index.html"
    if args.check:
        if target.read_bytes() != page:
            raise SystemExit("The player differs. Run build.py to regenerate it.")
    else:
        target.write_bytes(page)
    print(sha256(page).hexdigest(), target.name)

"""Assemble and test local preview ZIPs. Never sign or publish from this script."""
import argparse
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
VERSION = re.search(r'config/version="([^"]+)"', (ROOT / "desktop/project.godot").read_text())[1]
EXAMPLES = """assembly-review.json bridge.step camera-nest-mm.dxf clamp.qsweep library.json
motion-library.json openpocket/LICENSE.txt openpocket/NOTICE.md openpocket/openpocket-shell.step
openpocket/openpocket-shell.stl pocket-review.json repeat-job.json rptu/7.step rptu/9.step
rptu/NOTICE.md rptu/pin.qsweep sensor-plate.step""".split()
MAC = "QCAM.app/Contents/"
APP_FILES = [MAC + name for name in ("Info.plist", "PkgInfo", "MacOS/QCAM",
             "Resources/icon.icns", "Resources/PrivacyInfo.xcprivacy",
             "Resources/QCAM.pck", "_CodeSignature/CodeResources")]
COMMON = ["LICENSE", "scripts/setup_geometry.py", "fusion/QCAMExport/QCAMExport.manifest",
          "fusion/QCAMExport/QCAMExport.py"] + ["examples/" + item for item in EXAMPLES]


def require(value, message):
    if not value:
        raise SystemExit(message)


def smoke(pack, examples, work, live=False, reports=False):
    mode = "live" if live else "offline"
    proof = work / (mode + ".txt")
    env = os.environ.copy()
    if not live:
        profile = work / "Empty profile"
        profile.mkdir(exist_ok=True)
        env["HOME"] = env["USERPROFILE"] = str(profile)
    cmd = [env.get("GODOT", "godot"), "--headless", "--main-pack", str(pack), "--script",
           str(ROOT / "scripts/check_beta.gd"), "--", str(examples), "--" + mode, "--proof", str(proof)]
    if reports:
        cmd += ["--reports", str(work)]
    output = subprocess.run(cmd, cwd=work, env=env, text=True, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, timeout=240)
    print(output.stdout, flush=True)
    errors = [s for s in output.stdout.splitlines() if "ERROR:" in s and
              not (sys.platform == "darwin" and 'Condition "ret != noErr"' in s and
                   "get_system_ca_certificates" in output.stdout)]
    require(not output.returncode and not errors and proof.is_file()
            and proof.read_text() == VERSION + " " + mode, "Failed " + mode + " package check")


def assemble(folder, platform, live):
    mac = platform == "macOS"
    name = f"QCAM-{VERSION}-{platform}"
    pack = MAC + "Resources/QCAM.pck" if mac else "QCAM.pck"
    files = APP_FILES if mac else ["QCAM.exe", "QCAM.pck"]
    with tempfile.TemporaryDirectory(prefix="QCAM beta ", dir=folder) as tmp:
        work = Path(tmp)
        smoke(folder / pack, ROOT / "examples", work, reports=True)
        entries = {path: ROOT / path for path in COMMON}
        for item in ["GODOT-LICENSE.txt", "LUCIDE-LICENSE.txt", "START.txt", "showcase.gif"]:
            entries[item] = ROOT / "docs" / item
        require(VERSION in entries["START.txt"].read_text(encoding="utf8").splitlines()[0],
                "START.txt has the wrong version")
        for item in ["Part review.html", "Tool comparison.html"]:
            report = (work / item).read_text(encoding="utf8")
            require("<script" not in report.lower() and str(ROOT) not in report and
                    ("74 mm" if item == "Part review.html" else "42.8%") in report, "Unexpected " + item)
            entries[item] = work / item
        entries.update({path: folder / path for path in files})
        result = work / (name + ".zip")
        with zipfile.ZipFile(result, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for path, source in sorted(entries.items()):
                require(source.is_file() and not source.is_symlink(), "Check " + path)
                archive.write(source, name + "/" + path)
        # Read only our just-created allowlisted archive.
        target = work / name
        with zipfile.ZipFile(result) as archive:
            archive.extractall(work)
            for path, source in entries.items():
                require((target / path).read_bytes() == source.read_bytes(), "Extraction mismatch " + path)
            if mac:
                mode = archive.getinfo(name + "/" + MAC + "MacOS/QCAM").external_attr >> 16
                require(mode & 0o111, "Missing Mac execute permissions")
                (target / MAC / "MacOS/QCAM").chmod(mode & 0o777)
                subprocess.run(["codesign", "--verify", "--deep", "--strict", target / "QCAM.app"], check=True)
        smoke(target / pack, target / "examples", target)
        if live:
            smoke(target / pack, target / "examples", target, live=True)
        dest = folder / result.name
        result.replace(dest)
        print("Checked", dest.name, "via Godot on", sys.platform, flush=True)
        return hashlib.sha256(dest.read_bytes()).hexdigest() + "  " + dest.name + "\n"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path, help="Directory containing the exported app or EXE and PCK")
    parser.add_argument("targets", nargs="+", choices=["macOS", "Windows"])
    parser.add_argument("--live", action="store_true", help="Also require a working local reader")
    args = parser.parse_args()
    folder = args.folder.resolve(strict=True)
    require("macOS" not in args.targets or sys.platform == "darwin", "Check Mac signatures on macOS")
    checksums = [assemble(folder, target, args.live) for target in dict.fromkeys(args.targets)]
    (folder / "SHA256SUMS").write_bytes("".join(checksums).encode("ascii"))


if __name__ == "__main__":
    main()

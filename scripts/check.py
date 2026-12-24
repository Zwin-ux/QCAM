"""Run the desktop and companion checks locally. No dependency downloads."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
GODOT = os.environ.get("GODOT", "godot")
BLENDER = os.environ.get("BLENDER", "blender")


def run(*args, godot=False):
    result = subprocess.run(args, cwd=ROOT, text=True, encoding="utf-8", errors="replace",
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=150)
    lines = result.stdout.splitlines()
    errors = [line for line in lines if "ERROR:" in line]
    # The offline macOS sandbox can deny system certificate enumeration at startup.
    if sys.platform == "darwin" and "get_system_ca_certificates" in result.stdout:
        errors = [line for line in errors if 'Condition "ret != noErr"' not in line]
    if result.returncode or (godot and errors):
        print(result.stdout, flush=True)
        raise SystemExit(f"{args[0]} failed")
    return result.stdout


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--geometry", action="store_true", help="Verify exported meshes in Blender")
    parser.add_argument("--step", action="store_true", help="Require the STEP worker and test actual imports")
    args = parser.parse_args()
    python = sys.executable
    if args.step:
        python = Path.home() / ".qcam/ocp-7.7.2" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
        if not python.is_file():
            raise SystemExit("Run scripts/setup_geometry.py first")
        print(run(python, "-I", "-B", "-c", "import OCP; print('OCP', OCP.__version__)").strip())
    godot_version = run(GODOT, "--version").strip()
    if not godot_version.startswith("4.8.stable."):
        raise SystemExit("Use Godot 4.8 stable or set GODOT to its executable")
    print("Godot", godot_version)
    run(GODOT, "--headless", "--path", "desktop", "--import", godot=True)
    output = run(GODOT, "--headless", "--path", "desktop", "--script", "res://test_desktop.gd",
                 *(["--", "--step"] if args.step else []), godot=True)
    report = re.search(r"Desktop checks: [1-9]\d* / failures: 0\b", output)
    if not report:
        raise SystemExit("No successful desktop test summary")
    print(report.group())
    for name in ("geometry.js", "view.js"):
        run("node", "--check", name)
    print(run("node", "--test", *sorted((ROOT / "tests").glob("*.test.js"))))
    print(run(python, "-B", "-m", "unittest", "discover", "-s", "tests", "-v"))
    json.loads((ROOT / "fusion/QCAMExport/QCAMExport.manifest").read_text(encoding="utf-8"))
    for doc in [ROOT / "README.md", *(ROOT / "docs").glob("*.md")]:
        for target in re.findall(r"\]\(([^)]+)\)", doc.read_text(encoding="utf-8")):
            if not target.startswith("https://") and not (doc.parent / target.split("#")[0]).exists():
                raise SystemExit(f"Broken local link in {doc.name} to {target}")
    if args.geometry:
        mesh = run(BLENDER, "--background", "--factory-startup", "--python-exit-code", "1",
                   "--python", "art/check_cell.py")
        if "Blender GLB checks passed" not in mesh:
            raise SystemExit("Missing Blender test result")
        shell = run(BLENDER, "--background", "--factory-startup", "--python-exit-code", "1",
                    "--python", "art/openpocket.py")
        if "OpenPocket reference checks passed" not in shell:
            raise SystemExit("Missing OpenPocket result")
        print("Blender cell and OpenPocket geometry checks passed")
    print("All requested checks passed")


if __name__ == "__main__":
    main()

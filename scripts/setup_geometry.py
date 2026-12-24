"""Install or check QCAM's private STEP reader and optional PDF text reader."""
import argparse
from pathlib import Path
import subprocess
import sys
import venv

HOME = Path.home() / ".qcam" / "ocp-7.7.2"
PYTHON = HOME / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
PACKAGE = "cadquery-ocp==7.7.2"
PDF = "pypdf==6.21.4"


def works(package):
    probe = ("import OCP,sys; from OCP.STEPControl import STEPControl_Writer; "
             "sys.exit(OCP.__version__ != '7.7.2.0')") if package == PACKAGE else (
             "import pypdf,sys; sys.exit(pypdf.__version__ != '6.21.4')")
    return PYTHON.is_file() and subprocess.run(
        [PYTHON, "-I", "-B", "-c", probe], stderr=subprocess.DEVNULL).returncode == 0


def ensure(package, check_only=False):
    if works(package):
        return
    if check_only:
        raise SystemExit(f"{package} is missing or could not load. Rerun setup without --check.")
    # The interpreter may exist even if the wheel download was interrupted.
    if not (HOME / "pyvenv.cfg").is_file():
        raise SystemExit("Expected a QCAM virtual environment. No packages changed.")
    if subprocess.run([PYTHON, "-I", "-m", "pip", "--version"],
                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode:
        subprocess.run([PYTHON, "-I", "-m", "ensurepip"], check=True)
    subprocess.run([PYTHON, "-I", "-m", "pip", "install", "--only-binary=:all:",
                    "--force-reinstall", *(["--no-deps"] if package == PACKAGE else []), package], check=True)
    if not works(package):
        raise SystemExit(f"{package} could not load. Check your Python version and architecture.")


def install_geometry(check_only=False):
    if not PYTHON.is_file() and not check_only:
        if not (3, 9) <= sys.version_info[:2] <= (3, 12):
            raise SystemExit("Run this setup with 64-bit CPython 3.9–3.12.")
        if HOME.exists():
            raise SystemExit(f"Incomplete environment at {HOME}. Inspect it before retrying.")
        venv.create(HOME, with_pip=True)
    ensure(PACKAGE, check_only)
    print("Open CASCADE reader ready (7.7.2)")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--pdf", action="store_true", help="Include the PDF text reader")
    parser.add_argument("--check", action="store_true", help="Check imports without installing anything")
    args = parser.parse_args()
    try:
        install_geometry(args.check)
        if args.pdf:
            ensure(PDF, args.check)
            print("PDF text reader ready")
    except (OSError, subprocess.CalledProcessError) as error:
        if args.check:
            raise SystemExit("Could not start the reader. Check the QCAM Python installation.") from error
        raise SystemExit("Setup stopped. Check network access, available storage and the Python "
                         "version. Run this same command again to retry.") from error


if __name__ == "__main__":
    main()

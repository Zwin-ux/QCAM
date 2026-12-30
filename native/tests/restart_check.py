"""Separate-process tests for portable documents and explicit recovery."""
import argparse
from dataclasses import replace
from hashlib import sha256
from itertools import product
import os
from pathlib import Path
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT / "launch.py"))["verify"]()
sys.path.insert(0, str(ROOT))
from tests import legacy_example as starter
from qcam_core import inspection, review_brief as brief, setup_project as core


def require(ok, message):
    if not ok:
        raise SystemExit(message)


def child(draft, reader):
    """Verify an in-memory document was not required to retain the unresolved intent."""
    from PySide6.QtTest import QTest
    from qcam_native.qt_compat import Qt, QtWidgets as W
    from qcam_native.workspace import MainWindow
    import time
    app = W.QApplication([])
    window = MainWindow(reader_python=reader)
    try:
        require(window.open_path(draft), "Could not start recovery")
        window.show()
        deadline = time.monotonic() + 80
        while window.job and time.monotonic() < deadline:
            QTest.qWait(30)
        require(window.dirty and window.recovery_bar.isVisible(), "Pending draft must open unresolved")
        pending = window.publication
        require(pending.path == draft.parent / "Pending.qbrief", "Pending destination missing")
        require(not window.save_active() and not window.save_to(draft.parent / "Repeat.qbrief",
                new=True, preview=pending.digest), "A second publication was allowed")
        with patch.object(core, "_write_snapshot", side_effect=AssertionError("implicit retry")):
            QTest.mouseClick(window.verify_button, Qt.LeftButton)
        require(not window.publication and not window.dirty and window.path == pending.path
                and window.file_digest == pending.digest, "Could not confirm exact contents")
        print("PASS", app.platformName(), "cold draft blocked repeat and confirmed the existing bytes")
    finally:
        window.hide()


def check(folder, reader, matrix):
    doc = starter.create(reader, Event())
    target = folder / "Pending.qbrief"
    draft = folder / "Resume.qdraft"
    raw = brief.encode(doc, None)
    digest = sha256(raw).hexdigest()
    write = core._write_snapshot

    def lost(*args):
        write(*args)
        raise OSError("simulated lost acknowledgement")

    try:
        with patch.object(core, "_write_snapshot", side_effect=lost):
            brief.save(target, doc, None, preview=digest)
    except brief.PublicationError as exc:
        require(exc.status == "published", "Expected a stable matched file")
        brief.checkpoint(draft, doc, None, None, pending=exc.pending)
    else:
        raise SystemExit("Save unexpectedly reported success")
    subprocess.run([sys.executable, "-IB", Path(__file__).resolve(), "--resume", draft],
                   cwd=folder, check=True, timeout=100)
    require(target.read_bytes() == raw and set(folder.iterdir()) == {target, draft},
            "Unexpected change or duplicate")
    if not matrix:
        return
    moved = folder / "Moved reviews"
    moved.mkdir()
    labels = list(product(inspection.PRODUCTS, inspection.REFERENCES))
    for i, (family, reference) in enumerate(labels, 1):
        state = replace(doc.inspection, product=family, reference=reference,
                        count=inspection.Count("present", 0), section="X", zoom=1.15)
        proposed = replace(doc, inspection=state, selection="feature:4")
        key = core.digest(brief.encode(proposed, None))
        original = folder / f"Review {i}.qbrief"
        brief.save(original, proposed, None, preview=key)
        path = original.rename(moved / original.name)
        result = subprocess.run([sys.executable, "-IB", ROOT/"launch.py", "--smoke", path],
                                cwd=folder, check=True, capture_output=True, text=True, timeout=130)
        require(f"PASS inspection {key} opened" in result.stdout and "feature:4 mm" in result.stdout,
                "Restored inspection differs")
        backend = next(line.split()[1] for line in result.stdout.splitlines() if "visible main window" in line)
        print("PASS", backend, family, reference, key, flush=True)
    print("Cold label and receipt checks", len(labels), "of", len(labels),
          "Vendor compatibility remains E0")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--matrix", action="store_true", help="Also check ten independent label restores")
    parser.add_argument("--resume", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    reader = Path(os.environ["QCAM_READER_PYTHON"])
    if args.resume:
        child(args.resume, reader)
    else:
        with TemporaryDirectory() as directory:
            check(Path(directory), reader, args.matrix)


if __name__ == "__main__":
    os.umask(0o077)
    main()

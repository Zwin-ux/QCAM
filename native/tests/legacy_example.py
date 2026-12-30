"""Original synthetic review generated locally without a catalog or saved file."""
from dataclasses import replace
from pathlib import Path
from subprocess import DEVNULL, Popen, TimeoutExpired
from tempfile import TemporaryDirectory
from time import monotonic

from qcam_core import inspection, part, review_brief, setup_project as core

ROOT = Path(__file__).resolve().parents[1]
MODEL = ROOT / "tests" / "legacy_shape.py"
TITLE = "Desk caddy"


def create(reader, cancel):
    """Generate with isolated OCP, then import through the regular STEP reader."""
    core.require(reader and Path(reader).is_absolute(), "The starter needs the local CAD reader.")
    with TemporaryDirectory(prefix="qcam-example-") as folder:
        part._cancelled(cancel)
        try:
            with Popen([str(reader), "-I", "-B", str(MODEL)], cwd=folder,
                       stdin=DEVNULL, stdout=DEVNULL, stderr=DEVNULL) as process:
                until = monotonic()+45
                while process.poll() is None:
                    if cancel.is_set() or monotonic() >= until:
                        process.kill()
                        process.wait()
                        part._cancelled(cancel)
                        raise core.SetupError("Creating the starter timed out. Try again or open a STEP file.")
                    try:
                        process.wait(timeout=.1)
                    except TimeoutExpired:
                        pass
                core.require(process.returncode==0, "Unable to create the starter. Check the reader version.")
            part._cancelled(cancel)
            path = Path(folder)/(TITLE+".step")
            (Path(folder)/"model.step").rename(path)
            body = core.import_step(path,reader,cancel)
        except OSError as exc:
            raise core.SetupError("Check the CAD reader and temporary folder. No project changed.") from exc
    state = inspection.Inspection(note="Compare the card slots and pen wells.")
    return replace(core.new_project(body),inspection=state)


def write_example(destination,reader,cancel):
    """Explicit local convenience. Only write in a new directory."""
    destination = Path(destination).absolute()
    core.require(not destination.resolve().is_relative_to(ROOT), "Choose a folder outside the checkout.")
    core.require(destination.parent.is_dir(), "The parent folder does not exist.")
    if destination.exists() or destination.is_symlink():
        raise core.SetupError("Use a new folder for the starter files.")
    doc = create(reader,cancel)
    preview = core.digest(review_brief.encode(doc,None))
    destination.mkdir(mode=0o700)
    step = destination/doc.primary.name
    review = destination/(TITLE+".qbrief")
    core._write_snapshot(step,doc.primary.raw,None,core.STEP_LIMIT)
    review_brief.save(review,doc,None,preview=preview)
    return step,review

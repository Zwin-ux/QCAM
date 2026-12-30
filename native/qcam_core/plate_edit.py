"""Return a new, verified STEP body for one round through-hole enlargement."""
from dataclasses import replace
import json
import math
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import time

from . import part, plate_stock
from .setup_project import Body, STEP_LIMIT, digest, import_step
from .simulation import simulate

_WORKER = part._WORKER.with_name("plate_edit_worker.py")
_SHA = "38d27da892cfa42bf33862e3cab71b350e7a7504cda327e2bc05b6b4dc678854"
_EPS = 1e-5  # STEP reader precision in mm, not a manufacturing tolerance.


def _midpoint(hole):
    return tuple(p - d * hole.depth / 2 for p, d in zip(hole.center, hole.axis))


def _locate(study, original):
    # STEP transfer can reverse the reported rim and reorder every face.
    point = _midpoint(original)
    found = [i for i, c in enumerate(study.choices)
             if c.hole.kind == original.kind and not c.hole.reason
             and math.dist(point, _midpoint(c.hole)) <= _EPS]
    if len(found) != 1:
        raise ValueError("The new model does not preserve every opening center.")
    return found[0]


def locate_opening(study, original_hole):
    """Follow one round or obround through opening across a verified plate history."""
    if original_hole.kind not in ("Through hole","Through slot") or original_hole.reason:
        raise ValueError("Select a complete through opening.")
    return _locate(study,original_hole)


def locate(study, original_hole):
    """Find the new zero-based study index of a previously selected through hole."""
    if original_hole.kind != "Through hole" or original_hole.reason:
        raise ValueError("Select a complete round through hole.")
    return _locate(study, original_hole)


def _verify(before, study, after, expected, axis, removed):
    updated = simulate(after, study.library)
    stock = plate_stock.analyze_stock(after, updated)
    if (not stock.available or stock.axis != axis or len(updated.choices) != len(expected)
            or math.dist(before.mesh["bounds"], after.mesh["bounds"]) > _EPS
            or not math.isclose(before.mesh["volume"] - after.mesh["volume"], removed,
                                abs_tol=_EPS, rel_tol=1e-8)):
        raise ValueError("Could not verify the changed plate and its volume.")
    seen = set()
    for c in expected:
        old = c.hole
        i = _locate(updated, old)
        new = updated.choices[i].hole
        if (i in seen or abs(old.diameter - new.diameter) > _EPS
                or abs(old.depth - new.depth) > _EPS):
            raise ValueError("An opening has unexpected dimensions.")
        seen.add(i)
        if c.slot:
            a = tuple(x * old.span for x in old.direction)
            b = tuple(x * new.span for x in new.direction)
            if min(math.dist(a, b), math.dist(a, [-x for x in b])) > _EPS:
                raise ValueError("A slot changed during the edit.")


def _rebuild(body, request, reader, cancel):
    if not reader or not Path(reader).is_absolute():
        raise ValueError("The configured STEP reader is required.")
    if digest(_WORKER.read_bytes()) != _SHA or digest(part._WORKER.read_bytes()) != part._WORKER_SHA:
        raise ValueError("STEP reader integrity check failed.")
    with TemporaryDirectory(prefix="qcam-edit-") as folder:
        root = Path(folder)
        (root / "source.step").write_bytes(body.raw)
        (root / "edit.json").write_text(json.dumps(request, allow_nan=False), encoding="ascii")
        part._cancelled(cancel)
        with subprocess.Popen([str(reader), "-IB", str(_WORKER)], cwd=root,
                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL) as proc:
            try:
                deadline = time.monotonic() + part._TIMEOUT
                while proc.poll() is None:
                    part._cancelled(cancel)
                    if time.monotonic() >= deadline:
                        raise ValueError("Plate edit timed out.")
                    cancel.wait(.04)
            finally:
                if proc.poll() is None:
                    proc.kill()
        part._cancelled(cancel)
        if proc.returncode:
            raise ValueError("The STEP reader could not create a valid plate variant.")
        return import_step(root / "QCAM variant.step", reader, cancel)


def _cut(body, hole, diameter, reader, cancel):
    request = dict(source=body.key, wall=hole.faces[0], diameter=diameter)
    return _rebuild(body, request, reader, cancel)


def preview(body, study, stock, index, diameter):
    """Test the requested geometry without creating an edited body."""
    if type(index) is not int or not 0 <= index < len(study.choices):
        raise ValueError("Choose an existing opening.")
    choice = study.choices[index]
    hole = choice.hole
    if hole.kind != "Through hole":
        raise ValueError("Select a round through hole. Slots have a separate length control in Plate.")
    if (type(diameter) not in (int, float)
            or not hole.diameter + _EPS < diameter <= 100000):
        raise ValueError("Enter a larger, finite diameter in mm.")
    expected = list(study.choices)
    expected[index] = replace(choice, hole=replace(hole, diameter=diameter))
    plate_stock._disjoint(expected, body.mesh["bounds"], body.mesh["size"], stock.axis)
    removed = math.pi * (diameter**2 - hole.diameter**2) * hole.depth / 4
    return expected, removed


def enlarge(body, study, index, diameter, reader, cancel) -> Body:
    """Enlarge one study choice (zero based, diameter in mm). Do not publish files."""
    try:
        part._cancelled(cancel)
        if (not isinstance(body, Body) or type(body.raw) is not bytes
                or not 0 < len(body.raw) <= STEP_LIMIT or body.key != "step:" + digest(body.raw)):
            raise ValueError("Reopen the original STEP before editing.")
        stock = plate_stock.analyze_stock(body, study)
        if not stock.available:
            raise ValueError(stock.reason)
        expected, removed = preview(body, study, stock, index, diameter)
        hole = study.choices[index].hole
        result = _cut(body, hole, diameter, reader, cancel)
        _verify(body, study, result, expected, stock.axis, removed)
        part._cancelled(cancel)
        return result
    except part.PartError as error:
        raise ValueError(error.message) from None
    except (OSError, subprocess.SubprocessError, AttributeError, ArithmeticError, IndexError,
            KeyError, TypeError, RecursionError):
        raise ValueError("Cannot verify this edit. Check the model and STEP reader.") from None


def rebuild(body, study, index, diameter, reader, cancel):
    """Return the reimported solid, updated study, relocated bore and shared evidence."""
    from .study_report import variant
    child = enlarge(body, study, index, diameter, reader, cancel)
    updated = simulate(child, study.library)
    target = locate(updated, study.choices[index].hole)
    return child, updated, target, variant(body, study, index, child, updated, target)

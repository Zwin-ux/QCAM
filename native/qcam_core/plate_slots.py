"""Preview and verify a symmetric edit to one through slot on a rectangular plate."""
from dataclasses import dataclass, replace
import math
from pathlib import Path
import subprocess
from sys import float_info

from . import obrounds, part, plate_edit, plate_faces, plate_stock, setup_project as core
from .cutter_library import CutterLibrary
from .part_review import index_part
from .simulation import Choice, Study, simulate


_EPS = 1e-5  # Numerical verification in mm.
# STEP retransfer can perturb diagonal lengths by a few trillionths of a mm.
# Exclude numerical ties from new previews without changing saved recipe replay.
_PREVIEW_MIN_GROWTH = _EPS + 1e-9
_MAX_LENGTH = 100000
_SLOT_REQUIRED = "Select a verified through slot."
_BAD_FRAME = "The selected slot has invalid dimensions or axes."
_EVIDENCE_ERRORS = (OSError, subprocess.SubprocessError, AttributeError, ArithmeticError,
                    IndexError, KeyError, TypeError, RecursionError)
_XYZ = tuple[float, float, float]


def _xyz(value):
    return (type(value) is tuple and len(value) == 3
            and all(type(x) in (int, float) and abs(x) <= float_info.max for x in value))


def _unsigned(vector):
    sign = -1 if max(vector, key=abs) < 0 else 1
    return tuple(sign * x if x else 0. for x in vector)


def _parallel(a, b):
    return min(math.dist(a, b), math.dist(a, tuple(-x for x in b))) <= _EPS


@dataclass(frozen=True, slots=True)
class Target:
    """Geometry identity shared by verified revisions of the same occurrence."""
    midpoint_mm: _XYZ
    axis: _XYZ
    direction: _XYZ
    width_mm: float
    depth_mm: float

    def __post_init__(self):
        core.require(_xyz(self.midpoint_mm) and _xyz(self.axis) and _xyz(self.direction)
                     and abs(math.hypot(*self.axis) - 1) <= 1e-9
                     and abs(math.hypot(*self.direction) - 1) <= 1e-9
                     and abs(sum(a * b for a, b in zip(self.axis, self.direction))) <= 1e-8
                     and all(type(x) in (int, float) and 0 < x <= _MAX_LENGTH
                             for x in (self.width_mm, self.depth_mm)), _BAD_FRAME)
        object.__setattr__(self, "axis", _unsigned(self.axis))
        object.__setattr__(self, "direction", _unsigned(self.direction))


@dataclass(frozen=True, slots=True)
class Plan:
    target: Target
    original_length_mm: float
    length_mm: float
    removed_mm3: float


@dataclass(frozen=True, slots=True)
class Result:
    child: core.Body
    study: Study
    index: int
    opening_map: tuple[int, ...]
    removed_mm3: float


def target(choice) -> Target:
    """Capture a slot's preserved frame without its face IDs or adjustable span."""
    core.require(type(choice) is Choice and type(choice.hole) is obrounds.Slot, _SLOT_REQUIRED)
    h = choice.hole
    core.require(h.kind == "Through slot" and not h.reason and type(h.faces) is tuple
                 and len(h.faces) == 4 and all(type(i) is int and i >= 0 for i in h.faces)
                 and len(set(h.faces)) == 4, _SLOT_REQUIRED)
    core.require(_xyz(h.center) and _xyz(h.axis) and math.hypot(*h.axis) <= 1 + 1e-9
                 and type(h.depth) in (int, float) and 0 < h.depth <= _MAX_LENGTH
                 and type(h.span) in (int, float) and 0 < h.span <= float_info.max, _BAD_FRAME)
    return Target(plate_edit._midpoint(h), h.axis, h.direction, h.diameter, h.depth)


def locate(study, signature) -> int:
    """Resolve exactly one occurrence, regardless of face order or rim direction."""
    core.require(type(study) is Study and type(study.choices) is tuple
                 and type(signature) is Target, _SLOT_REQUIRED)
    hits = []
    for i, choice in enumerate(study.choices):
        core.require(type(choice) is Choice, _SLOT_REQUIRED)
        if type(choice.hole) is not obrounds.Slot or choice.hole.reason:
            continue
        other = target(choice)
        if (math.dist(other.midpoint_mm, signature.midpoint_mm) <= _EPS
                and abs(other.width_mm - signature.width_mm) <= _EPS
                and abs(other.depth_mm - signature.depth_mm) <= _EPS
                and _parallel(other.axis, signature.axis)
                and _parallel(other.direction, signature.direction)):
            hits.append(i)
    core.require(len(hits) == 1, "The slot moved, disappeared or matched more than once. Select it again.")
    return hits[0]


def _verified_body(body):
    core.require(type(body) is core.Body and body.assembly_v2 is False
                 and type(body.mesh) is dict and "components" not in body.mesh
                 and type(body.raw) is bytes and 0 < len(body.raw) <= core.STEP_LIMIT,
                 "Open one verified STEP solid to edit a slot.")
    digest = core.digest(body.raw)
    core.require(body.key == "step:" + digest, "Reopen the original STEP before editing.")
    part._validate(body.mesh, digest)
    core.require(body.index == index_part(body.mesh, body.key), "Model geometry changed. Reopen the STEP.")


def _verified_stock(body, study):
    core.require(type(study) is Study and type(study.library) is CutterLibrary
                 and type(study.choices) is tuple, "Open the plate with its current Fusion library.")
    stock = plate_stock.analyze_stock(body, study)
    core.require(stock.available, stock.reason)
    return stock


@dataclass(frozen=True, slots=True, eq=False)
class Outline:
    """Drawing inputs from a verified history state. Never accepted by lengthen()."""
    body: core.Body
    study: Study
    stock: plate_stock.Stock
    bounds: tuple[float, ...]
    size: _XYZ

    @classmethod
    def from_history(cls, state):
        # History.begin and every successful replay validate the whole plate.
        # Capture just its immutable footprint inputs for repeated spin-box edits.
        try:
            b = state.body
            return cls(b, state.study, state.stock, tuple(b.mesh["bounds"]), tuple(b.mesh["size"]))
        except _EVIDENCE_ERRORS:
            raise ValueError("Reopen the plate before previewing the slot.") from None

    def preview(self, state, index, length_mm) -> Plan:
        try:
            b = self.body
            core.require(state.body is b and state.study is self.study and state.stock is self.stock
                         and self.stock.available and self.study.source_key == b.key
                         and self.study.geometry == b.index.geometry_digest
                         and self.stock.target == b.mesh["volume"]
                         and self.bounds == tuple(b.mesh["bounds"]) and self.size == tuple(b.mesh["size"]),
                         "The plate changed. Select the slot again.")
            plan, _ = _proposed(self.study, self.stock.axis, self.bounds, self.size, index, length_mm)
            return plan
        except _EVIDENCE_ERRORS:
            raise ValueError("Cannot preview the slot on this plate.") from None


def _proposed(study, axis, bounds, size, index, length_mm, *, minimum_growth=_PREVIEW_MIN_GROWTH):
    core.require(type(index) is int and 0 <= index < len(study.choices), "Choose an existing opening.")
    choice = study.choices[index]
    signature = target(choice)
    core.require(locate(study, signature) == index, _SLOT_REQUIRED)
    hole = choice.hole
    original_length = hole.span + signature.width_mm
    core.require(type(length_mm) in (int, float) and original_length < length_mm <= _MAX_LENGTH,
                 "Enter a larger, finite overall length in mm.")
    core.require(original_length + minimum_growth < length_mm,
                 "Increase the overall length by more than 0.00001 mm.")
    expected = list(study.choices)
    expected[index] = replace(choice, hole=replace(hole, span=length_mm - signature.width_mm))
    plate_stock._disjoint(expected, bounds, size, axis)
    removed = signature.width_mm * (length_mm - original_length) * signature.depth_mm
    return Plan(signature, original_length, length_mm, removed), replace(study, choices=tuple(expected))


def plan(body, study, stock, index, length_mm) -> Plan:
    """Preflight the complete proposed footprint against the current whole stock."""
    try:
        _verified_body(body)
        current = _verified_stock(body, study)
        core.require(type(stock) is plate_stock.Stock and stock == current,
                     "Stock evidence changed. Reopen the plate preview.")
        preview, _ = _proposed(study, current.axis, body.mesh["bounds"], body.mesh["size"],
                               index, length_mm)
        return preview
    except part.PartError as exc:
        raise ValueError(exc.message) from None
    except _EVIDENCE_ERRORS:
        raise ValueError("Cannot verify the slot preview against the active plate.") from None


def lengthen(body, study, index, length_mm, reader, cancel, *, _replay=False) -> Result:
    """Edit a snapshot of the source and accept only the verified reimported variant."""
    try:
        part._cancelled(cancel)
        core.require(reader and Path(reader).is_absolute() and Path(reader).is_file(),
                     "The configured STEP reader is required.")
        _verified_body(body)
        stock = _verified_stock(body, study)
        preview, expected = _proposed(study, stock.axis, body.mesh["bounds"], body.mesh["size"],
                                      index, length_mm, minimum_growth=(
                                          _EPS if _replay else _PREVIEW_MIN_GROWTH))
        signature = preview.target
        request = dict(source=body.key, length_mm=preview.length_mm,
                       slot=dict(faces=study.choices[index].hole.faces,
                                 midpoint_mm=signature.midpoint_mm, axis=signature.axis,
                                 direction=signature.direction, width_mm=signature.width_mm,
                                 depth_mm=signature.depth_mm, length_mm=preview.original_length_mm))
        part._cancelled(cancel)
        child = plate_edit._rebuild(body, request, reader, cancel)
        part._cancelled(cancel)
        _verified_body(child)
        updated = simulate(child, study.library)
        revised = _verified_stock(child, updated)
        removed = stock.target - revised.target
        core.require(child.key != body.key and updated.geometry != study.geometry
                     and revised.axis == stock.axis
                     and math.dist(child.mesh["bounds"], body.mesh["bounds"]) <= _EPS
                     and math.dist(child.mesh["size"], body.mesh["size"]) <= _EPS
                     and removed > 0 and math.isclose(removed, preview.removed_mm3,
                                                       abs_tol=_EPS, rel_tol=1e-8),
                     "Could not verify the edited plate bounds, thickness or removed volume.")
        mapping = plate_faces._opening_map(expected, updated)
        part._cancelled(cancel)
        return Result(child, updated, mapping[index], mapping, removed)
    except part.PartError as exc:
        raise ValueError(exc.message) from None
    except _EVIDENCE_ERRORS:
        raise ValueError("Cannot verify this slot edit. Check the model and STEP reader.") from None

"""Immutable plate timeline. A file contains the source STEP and recipes, never trusted meshes."""
from dataclasses import dataclass, field, replace
from hmac import compare_digest
import json
import math
import re
import subprocess
from sys import float_info

from . import bore_revision, part, plate_edit, plate_faces, plate_project, plate_slots, plate_stock
from . import setup_project as core
from .cutter_library import CutterLibrary
from .simulation import Study, simulate


_VARIANT_SCHEMA = "qcam.plate/1"
_LEGACY_SCHEMA = "qcam.plate/2"
_SLOT_SCHEMA = "qcam.plate/3"
_ENGINES = {_LEGACY_SCHEMA: "plate_history/1", _SLOT_SCHEMA: "plate_history/2"}
_SLOT_FIELDS = {"midpoint_mm", "axis", "direction", "width_mm", "depth_mm"}
_STEP_END = b"END-ISO-10303-21;"
_STEP_TOKENS = re.compile(rb"END-ISO-10303-21;|/\*|'")
MAX_EDITS = 12
_MAX_INPUT = 64 * 1024 * 1024
_MAX_INDICES = 3_000_000
_HEX = re.compile(r"[0-9a-f]{64}")
_EVIDENCE_ERRORS = (OSError, subprocess.SubprocessError, ArithmeticError, AttributeError,
                    IndexError, KeyError, TypeError, RecursionError)


@dataclass(frozen=True, slots=True)
class Change:
    """A side name or a through opening defined by preserved geometry."""
    kind: str
    target: str | tuple | plate_slots.Target
    value: float

    def __post_init__(self):
        core.numeric(self.value)
        if self.kind == "move":
            core.require(type(self.target) is str and self.target in ("+X","-X","+Y","-Y","+Z","-Z")
                         and abs(self.value) > 1e-5, "Choose a side and enter a nonzero distance.")
        elif self.kind == "bore":
            core.require(type(self.target) is tuple and self.value > 0, "Choose a bore and diameter.")
            core.vector(self.target)
        elif self.kind == "slot":
            core.require(type(self.target) is plate_slots.Target and self.value > self.target.width_mm,
                         "Choose a through slot and enter its larger overall length.")
            core.vector(self.target.midpoint_mm)
        else:
            raise ValueError("Unsupported plate operation.")

    @classmethod
    def bore(cls, choice, diameter):
        core.require(choice.hole.kind == "Through hole" and not choice.hole.reason, "Choose a round opening.")
        return cls("bore", plate_edit._midpoint(choice.hole), diameter)

    @classmethod
    def slot(cls, choice, length_mm):
        return cls("slot", plate_slots.target(choice), length_mm)

    def locate_opening(self, study):
        if self.kind == "slot":
            return plate_slots.locate(study, self.target)
        return self.locate_bore(study)

    def locate_bore(self, study):
        core.require(self.kind == "bore")
        hits = [i for i,c in enumerate(study.choices)
                if c.hole.kind == "Through hole" and not c.hole.reason
                and math.dist(plate_edit._midpoint(c.hole),self.target) <= 1e-5]
        core.require(len(hits) == 1, "The bore moved, disappeared or matched more than once.")
        return hits[0]

    @property
    def label(self):
        if self.kind == "move":
            return f"Move {self.target}    {self.value:+.6f}".rstrip("0").rstrip(".")+" mm"
        if self.kind == "slot":
            return "Slot    "+core.display(self.value,"mm")+" mm"
        return "Bore    Ø"+core.display(self.value,"mm")+" mm"


@dataclass(frozen=True, slots=True)
class State:
    body: core.Body
    study: Study
    stock: plate_stock.Stock
    change: Change | None = None
    _checked_inputs: tuple | None = field(default=None, repr=False, compare=False)

    @classmethod
    def _checked(cls, body, study, change=None, parent=None):
        state = cls(body, study, plate_faces.validated(body, study), change)
        return replace(state, _checked_inputs=state._inputs(parent))

    def _inputs(self, parent):
        # Bind the verified recipe to its parent and result without replaying STEP at save time.
        recipe = plate_project._canonical(_recipe(self.change)) if self.change is not None else None
        result = plate_project._canonical(self._geometry_receipt())
        return (parent, self.body.name, self.body.mesh["units"], self.body.assembly_v2,
                self.study.library, result, recipe)

    @property
    def surfaces(self):
        return plate_faces.sides(self.body, self.study, self.stock)

    def receipt(self):
        """Reproduce the plate_history/1 record independently of added CAM matches."""
        return dict(self._geometry_receipt(), covered=bore_revision.archived_coverage(self.study))

    def _geometry_receipt(self):
        return dict(source=self.body.key[5:], geometry=self.study.geometry, openings=len(self.study.choices),
                    volume_mm3=self.body.mesh["volume"])


@dataclass(frozen=True, slots=True)
class History:
    states: tuple[State, ...]
    cursor: int = 0

    @classmethod
    def begin(cls, body, study):
        return cls((State._checked(body, study),))

    def __post_init__(self):
        core.require(type(self.states) is tuple and 1 <= len(self.states) <= MAX_EDITS+1
                     and type(self.cursor) is int and 0 <= self.cursor < len(self.states)
                     and self.states[0].change is None
                     and all(isinstance(s.change, Change) for s in self.states[1:]),
                     "Invalid plate timeline.")
        core.require(sum(len(s.body.raw) for s in self.states) <= _MAX_INPUT
                     and sum(len(s.body.mesh["triangles"]) for s in self.states) <= _MAX_INDICES,
                     "This timeline exceeds the memory limit. Save the current STEP copy first.")

    @property
    def current(self):
        return self.states[self.cursor]

    @property
    def original(self):
        return self.states[0]

    @property
    def project_compatible(self) -> bool:
        return all(s.change.kind in ("move", "bore", "slot") for s in self.states[1:])

    def seek(self, position):
        return replace(self, cursor=position)

    def apply(self, change, reader, cancel, *, _replay=False):
        """Create a new branch at the current position only on a successful reimport."""
        core.require(self.cursor < MAX_EDITS, f"A plate project can contain up to {MAX_EDITS} edits.")
        core.require(type(change) is Change, "Choose a supported edit.")
        part._cancelled(cancel)
        state = self.current
        body, study = state.body, state.study
        if change.kind == "move":
            result = plate_faces.move(body, study, change.target, change.value, reader, cancel)
            child, updated = result.child, result.study
        elif change.kind == "slot":
            index = change.locate_opening(study)
            result = plate_slots.lengthen(body, study, index, change.value, reader, cancel, _replay=_replay)
            child, updated = result.child, result.study
        else:
            index = change.locate_bore(study)
            child = plate_edit.enlarge(body, study, index, change.value, reader, cancel)
            updated = simulate(child, study.library)
        checked = State._checked(child, updated, change, body.key)
        part._cancelled(cancel)
        return History(self.states[:self.cursor+1]+(checked,), self.cursor+1)

    def revise(self, step, value, reader, cancel):
        """A failed downstream change never replaces the caller's previous timeline."""
        core.require(type(step) is int and 1 <= step < len(self.states), "Choose an edit to revise.")
        candidate = self.seek(step-1)
        for i, state in enumerate(self.states[step:], start=step):
            change = replace(state.change, value=value) if i == step else state.change
            try:
                candidate = candidate.apply(change, reader, cancel, _replay=i != step)
            except ValueError as exc:
                part._cancelled(cancel)
                raise _rebuild_error(i, change, exc) from None
        return candidate.seek(max(step, self.cursor))


def _rebuild_error(step, change, reason):
    message = f"Step {step} could not be rebuilt. {reason}"
    if change.kind == "slot":
        # A row number can refer to a different opening after an earlier edit.
        xyz = ", ".join(core.display(v, "mm") for v in change.target.midpoint_mm)
        message += f" Requested slot midpoint (X, Y, Z) = ({xyz}) mm."
    return ValueError(message)


def _recipe(change):
    target = change.target
    if change.kind == "slot":
        target = dict(midpoint_mm=target.midpoint_mm, axis=target.axis, direction=target.direction,
                      width_mm=target.width_mm, depth_mm=target.depth_mm)
    return dict(kind=change.kind, target=target, value=change.value)


def _result(state, legacy):
    return state.receipt() if legacy else state._geometry_receipt()


def _check_step_envelope(raw):
    message = "The embedded plate must contain one complete STEP file."
    end = len(raw.rstrip())
    core.require(raw.lstrip().startswith(b"ISO-10303-21;") and raw.endswith(_STEP_END, 0, end), message)
    if raw.count(_STEP_END) == 1:
        return
    # OCP can stop at the first terminator. Skip comments and quoted strings,
    # including adjacent strings formed by doubled quotes, before checking for extra data.
    offset = 0
    while (token := _STEP_TOKENS.search(raw, offset, end)) is not None:
        if token.group() == _STEP_END:
            core.require(token.end() == end, message)
            return
        close = b"*/" if token.group() == b"/*" else b"'"
        stop = raw.find(close, token.end(), end)
        if stop == -1:
            break
        offset = stop + len(close)
    raise ValueError(message)


def _header(history):
    source = history.original
    body = source.body
    meta = dict(name=body.name, unit=body.mesh["units"], size=len(body.raw))
    plate_project._source_fields(meta, len(body.raw))
    legacy = all(state.change.kind != "slot" for state in history.states[1:])
    if not legacy:
        _check_step_envelope(body.raw)
    schema = _LEGACY_SCHEMA if legacy else _SLOT_SCHEMA
    steps = [dict(_recipe(state.change), result=_result(state, legacy)) for state in history.states[1:]]
    header = dict(schema=schema, rebuild=_ENGINES[schema], source=meta, original=_result(source, legacy),
                  library=source.study.library.sha256, cursor=history.cursor, steps=steps)
    header["header_sha256"] = core.digest(plate_project._canonical(header))
    return plate_project._canonical(header)


def pack(history: History) -> bytes:
    """Persist the full timeline including redo entries and current position."""
    try:
        core.require(type(history) is History and len(history.states) > 1,
                     "Make a change before saving a project.")
        library = history.original.study.library
        core.require(isinstance(library, CutterLibrary) and _digest_field(library.sha256),
                     "Connect the same Fusion library before saving this plate.")
        parent = None
        for state in history.states:
            core.require(state._checked_inputs == state._inputs(parent)
                         and state.study.library == library
                         and plate_faces.validated(state.body, state.study) == state.stock,
                         "A timeline input changed. Rebuild before saving.")
            parent = state.body.key
        header = _header(history)
        core.require(len(header) <= plate_project._HEADER_LIMIT, "The plate edit history is too large.")
        return header + b"\n" + history.original.body.raw
    except _EVIDENCE_ERRORS:
        raise ValueError("Cannot verify this plate history.") from None


def _digest_field(value):
    return type(value) is str and _HEX.fullmatch(value) is not None


def _validate_result(record, legacy):
    keys = {"source", "geometry", "openings", "volume_mm3"}
    if legacy:
        keys.add("covered")
    core.require(type(record) is dict and record.keys() == keys, "Invalid plate result fields.")
    count, volume = record["openings"], record["volume_mm3"]
    core.require(_digest_field(record["source"]) and _digest_field(record["geometry"])
                 and type(count) is int and 0 <= count <= 512
                 and type(volume) in (int, float) and 0 < volume <= float_info.max,
                 "Invalid plate result evidence.")
    if legacy:
        covered = record["covered"]
        core.require(type(covered) is int and 0 <= covered <= count, "Invalid archived plate coverage.")


def _finite_number(text):
    value = float(text)
    core.require(math.isfinite(value), "Plate project numbers must be finite.")
    return value


def _project_header(data):
    core.require(type(data) is bytes and 0 < len(data) <= plate_project.MAX_BYTES,
                 "Invalid plate project length.")
    end = data.find(b"\n", 0, plate_project._HEADER_LIMIT + 1)
    core.require(end > 0, "Expected a bounded plate project header.")
    try:
        header = json.loads(data[:end].decode("ascii"), object_pairs_hook=core._unique,
                            parse_float=_finite_number, parse_constant=_finite_number)
    except (ValueError, RecursionError):
        raise ValueError("Invalid plate project header.") from None
    core.require(type(header) is dict, "Invalid plate project header.")
    schema = header.get("schema")
    core.require(type(schema) is str and (schema == _VARIANT_SCHEMA or schema in _ENGINES),
                 "Unsupported plate project version. Open it in a compatible version of QCAM.")
    return end, header


def project_schema(data: bytes) -> str:
    """Dispatch by the exact schema in a bounded header with unique keys."""
    return _project_header(data)[1]["schema"]


def is_history(data) -> bool:
    """Recognize either history version without raising on invalid input."""
    try:
        return project_schema(data) in _ENGINES
    except ValueError:
        return False


def _vector(value):
    core.require(type(value) is list, "Expected a three-coordinate plate target.")
    core.vector(value)
    # Keep the existing encoder's plain integer and float representations.
    return tuple(value)


def _decode_step(step, legacy):
    core.require(type(step) is dict and step.keys() == {"kind", "target", "value", "result"},
                 "Invalid plate operation fields.")
    kind, target, value = step["kind"], step["target"], step["value"]
    allowed = ("move", "bore") if legacy else ("move", "bore", "slot")
    core.require(type(kind) is str and kind in allowed, "Unsupported plate project operation.")
    _validate_result(step["result"], legacy)
    if kind == "bore":
        target = _vector(target)
    elif kind == "slot":
        core.require(type(target) is dict and target.keys() == _SLOT_FIELDS, "Invalid slot target fields.")
        target = plate_slots.Target(_vector(target["midpoint_mm"]), _vector(target["axis"]),
                                    _vector(target["direction"]), target["width_mm"], target["depth_mm"])
    change = Change(kind, target, value)
    core.require(plate_project._canonical(_recipe(change))
                 == plate_project._canonical(dict(kind=kind, target=step["target"], value=value)),
                 "Plate operation target is not canonical.")
    return change


def restore(data: bytes, library: CutterLibrary, reader, cancel) -> History:
    """Reject stale metadata before geometry work, then verify every stored result in order."""
    try:
        end, header = _project_header(data)
        schema = header["schema"]
        core.require(schema in _ENGINES, "Open this single edit with the Variant project reader.")
        legacy = schema == _LEGACY_SCHEMA
        encoded = data[:end]
        core.require(header.keys() == {
            "schema", "rebuild", "source", "original", "library", "cursor", "steps", "header_sha256"
        }, "Unexpected plate project fields.")
        core.require(type(header["rebuild"]) is str and header["rebuild"] == _ENGINES[schema],
                     "Unsupported plate rebuild version. Open it in a compatible version of QCAM.")
        core.require(plate_project._canonical(header) == encoded, "Plate project header is not canonical.")
        checksum = header.pop("header_sha256")
        core.require(_digest_field(checksum) and compare_digest(checksum, core.digest(plate_project._canonical(header))),
                     "Plate project checksum mismatch.")
        meta = header["source"]
        _validate_result(header["original"], legacy)
        plate_project._source_fields(meta, len(data) - end - 1)
        core.require(_digest_field(header["library"]) and isinstance(library, CutterLibrary)
                     and header["library"] == library.sha256,
                     "Plate not opened. Reconnect the same Fusion library used to save it. "
                     "The workspace is unchanged.")
        steps, cursor = header["steps"], header["cursor"]
        core.require(type(steps) is list and 1 <= len(steps) <= MAX_EDITS
                     and type(cursor) is int and 0 <= cursor <= len(steps),
                     "Invalid plate project steps or cursor.")
        edits = []
        for number, step in enumerate(steps, 1):
            try:
                edits.append(_decode_step(step, legacy))
            except ValueError as exc:
                raise ValueError(f"Invalid plate recipe at step {number}. {exc}") from None
        core.require(legacy or any(change.kind == "slot" for change in edits),
                     "This plate project version requires a slot edit.")
        raw = data[end+1:]
        core.require(core.digest(raw) == header["original"]["source"], "The embedded plate changed.")
        if not legacy:
            _check_step_envelope(raw)
        part._cancelled(cancel)
        body = core._body(meta["name"], raw, reader, cancel)
        history = History.begin(body, simulate(body, library))
        core.require(body.mesh["units"] == meta["unit"] and
                     plate_project._canonical(_result(history.original, legacy))
                     == plate_project._canonical(header["original"]),
                     "Original plate evidence differs.")
        for number, (change, step) in enumerate(zip(edits, steps, strict=True), 1):
            try:
                # Recheck retained edits against their original geometric tolerance and result.
                history = history.apply(change, reader, cancel, _replay=True)
            except ValueError as exc:
                part._cancelled(cancel)
                raise _rebuild_error(number, change, exc) from None
            except _EVIDENCE_ERRORS:
                part._cancelled(cancel)
                raise ValueError(f"Step {number} could not be rebuilt.") from None
            core.require(plate_project._canonical(_result(history.current, legacy))
                         == plate_project._canonical(step["result"]), f"Rebuilt plate differs at step {number}.")
        history = history.seek(cursor)
        core.require(_header(history) == encoded and history.original.body.raw == raw,
                     "Project did not reproduce exactly.")
        part._cancelled(cancel)
        return history
    except part.PartError as exc:
        raise ValueError(exc.message) from None
    except _EVIDENCE_ERRORS:
        raise ValueError("Cannot verify this plate history.") from None

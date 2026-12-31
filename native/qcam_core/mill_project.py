"""Portable storage for an offline review. Replay remains the caller's job."""

import base64
from collections.abc import Callable
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
import stat

from . import mill_source, setup_project


SCHEMA = "qcam.mill-review/2"
LIMIT = (4 << 20) + 4096
_PAGES = ("original", "working", "record")
_DOCUMENTS = (*_PAGES, "material")
_PAYLOAD_FIELDS = {*_DOCUMENTS, "schema", "mode", "study_key", "page", "line", "event", "display", "pitch"}
_WIRE = re.compile(rb'["A-Za-z0-9+/={}:,._-]+\n')
_HEX = re.compile(r"[0-9a-f]{64}")


class ProjectError(ValueError):
    """Review validation or a file operation failed."""


class ProjectCancelled(ProjectError):
    """Publication was cancelled before committing."""


@dataclass(frozen=True, slots=True)
class Project:
    original: bytes = field(repr=False)
    working: bytes = field(repr=False)
    mode: str
    study_key: str
    record: bytes | None = field(default=None, repr=False)
    page: str = "working"
    line: int = 1
    event: int = -1
    material: bytes | None = field(default=None, repr=False)
    pitch: int = 250
    display: str = "path"

    def __post_init__(self):
        _document_digests(self)


@dataclass(frozen=True, slots=True)
class Disclosure:
    pin: str
    summary: str
    size: int


def _require(condition, message):
    if not condition:
        raise ProjectError(message)


def _digest_string(value):
    return type(value) is str and _HEX.fullmatch(value) is not None


def _document_digests(project):
    _require(type(project.mode) is str
             and project.mode in ("explicit", "xy", "xy_end", "tplang", "project", "nominal_xyz"),
             "Choose a supported review mode.")
    _require(type(project.page) is str and project.page in (*_PAGES,"editor"),
             "Choose a supported review page.")
    _require(project.page != "editor" or (project.display == "path" and project.event == -1),
             "An unapplied view cannot specify a motion.")
    _require(type(project.pitch) is int and project.pitch in (125, 250, 500, 1000),
             "Choose a supported stock sampling interval.")
    _require(type(project.display) is str and project.display in ("path", "stock", "depth", "coverage"),
             "Choose a supported review display.")
    _require(project.material is not None or (project.pitch == 250 and project.display == "path"),
             "This view requires the paired stock definition.")
    _require(project.material is None or (type(project.material) is bytes
             and len(project.material) <= 4096 and project.record is None),
             "Choose one type of paired evidence.")
    _require(project.display == "path" or project.page == "original" or project.original == project.working,
             "Stock applies to the embedded original only.")
    _require(_digest_string(project.study_key), "Use a lowercase SHA-256 study key.")
    _require(type(project.line) is int and 1 <= project.line <= mill_source.MAX_LINES,
             "Choose a line on the selected page.")
    _require(type(project.event) is int and -1 <= project.event <= 99_999,
             "Choose a valid event index or clear the event selection.")
    _require(project.page != "record" or project.record is not None,
             "Choose a page with an embedded document.")
    digests = {}
    for name in _DOCUMENTS:
        raw = getattr(project, name)
        if name in ("record", "material") and raw is None:
            continue
        _require(type(raw) is bytes, f"Use exact bytes for the {name} document.")
        try:
            snapshot = mill_source._snapshot(raw)
        except mill_source.Refused:
            raise ProjectError(f"Check the UTF-8 text, size and line count of the {name} document.") from None
        if project.page == name or project.page == "editor" and name == "working":
            _require(project.line <= len(snapshot.lines), "Choose a line on the selected page.")
        digests[name] = snapshot.digest
    if project.display=="coverage":
        from . import mill_bounds
        _require(mill_bounds.supported(digests["original"],project.pitch/1000),
                 "This original or spacing has no full-cell assessment.")
    return digests


def _prepare(project):
    _require(type(project) is Project, "Provide a mill review project.")
    try:
        digests = _document_digests(project)
    except AttributeError:
        raise ProjectError("Provide a complete mill review project.") from None
    payload = dict(schema=SCHEMA, mode=project.mode, study_key=project.study_key,
                   page=project.page, line=project.line, event=project.event, record=None,
                   material=None, pitch=project.pitch, display=project.display)
    for name, digest in digests.items():
        raw = getattr(project, name)
        payload[name] = dict(data=base64.b64encode(raw).decode("ascii"),
                             size=len(raw), sha256=digest)
    # All values admitted above are ASCII, including the document encodings.
    pin = setup_project.digest(setup_project._json(payload))
    encoded = setup_project._json(dict(payload=payload, sha256=pin)) + b"\n"
    _require(len(encoded) <= LIMIT, "Review exceeds the encoded size limit.")
    return encoded, pin, digests


def encode(project: Project) -> bytes:
    return _prepare(project)[0]


def _parse_integer(token):
    _require(len(token) <= 7, "Review contains an oversized integer.")
    return int(token)


def _reject_number(_):
    raise ProjectError("Use only integer values in the review.")


def _has_fields(value, fields):
    return type(value) is dict and value.keys() == fields


def _read_document(value):
    _require(_has_fields(value, {"data", "size", "sha256"}), "Invalid embedded document fields.")
    data, size, digest = value["data"], value["size"], value["sha256"]
    _require(type(size) is int and 0 < size <= mill_source.MAX_BYTES,
             "Check the embedded document size.")
    _require(type(data) is str and len(data) == 4 * ((size + 2) // 3) and _digest_string(digest),
             "Invalid embedded document encoding or digest.")
    raw = base64.b64decode(data, validate=True)
    _require(len(raw) == size and setup_project.digest(raw) == digest,
             "Embedded document size or SHA-256 does not match.")
    return raw


def decode(data: bytes) -> Project:
    _require(type(data) is bytes and 0 < len(data) <= LIMIT,
             "Provide encoded review bytes within the size limit.")
    # No valid string contains a colon or brace. Bound structure before JSON parsing.
    _require(data.count(b"{") <= 5 and data.count(b":") <= 23 and _WIRE.fullmatch(data),
             "Use a canonical mill review file.")
    try:
        envelope = json.loads(data, object_pairs_hook=setup_project._unique,
                              parse_int=_parse_integer, parse_float=_reject_number,
                              parse_constant=_reject_number)
        _require(_has_fields(envelope, {"payload", "sha256"}), "Invalid mill review envelope.")
        payload, pin = envelope["payload"], envelope["sha256"]
        _require(_has_fields(payload, _PAYLOAD_FIELDS) and payload["schema"] == SCHEMA,
                 "Use a supported mill review schema and fields.")
        _require(_digest_string(pin) and setup_project.digest(setup_project._json(payload)) == pin,
                 "Review SHA-256 does not match the payload.")
        record, material = payload["record"], payload["material"]
        project = Project(_read_document(payload["original"]), _read_document(payload["working"]),
                          payload["mode"], payload["study_key"],
                          record=None if record is None else _read_document(record),
                          page=payload["page"], line=payload["line"], event=payload["event"],
                          material=None if material is None else _read_document(material),
                          pitch=payload["pitch"], display=payload["display"])
        _require(encode(project) == data, "Use a canonical mill review file.")
        return project
    except ProjectError:
        raise
    except (ValueError, RecursionError):
        raise ProjectError("Invalid JSON or document encoding. Open a valid mill review file.") from None


def preflight(project: Project) -> Disclosure:
    encoded, pin, digests = _prepare(project)
    summary = ["This file contains recoverable unencrypted content for offline review."]
    labels = ("Embedded original", "Working copy", "Published record", "Stock and cutter description")
    for name, label in zip(_DOCUMENTS, labels):
        if name in digests:
            size = len(getattr(project, name))
            summary.append(f"{label} ({size} bytes, SHA-256 {digests[name]}).")
        else:
            summary.append(f"{label} is absent.")
    summary.append("Working bytes are identical to the original." if project.original == project.working
                   else "Working bytes differ from the original.")
    event = "none" if project.event == -1 else str(project.event + 1)
    if project.material:
        summary.append(f"Maximum stock spacing {project.pitch / 1000:g} mm.")
    summary.extend((f"Mode {project.mode}.", f"Study key {project.study_key}.",
                    f"Page {project.page}, row {project.line}, event {event}, view {project.display}.",
                    "Producer declarations, undo history, camera and live equipment state are excluded.",
                    f"Total encoded size {len(encoded)} bytes.", f"Approval pin {pin}."))
    return Disclosure(pin, "\n".join(summary), len(encoded))


def _review_path(path, suffix=".millreview"):
    try:
        name = os.fspath(path)
    except Exception:
        raise ProjectError("Choose an accessible local .millreview path.") from None
    try:
        if isinstance(name, str):
            name = str.__str__(name)
        _require(isinstance(name, str) and name.endswith(suffix)
                 and ":" not in name[len(Path(name).drive):] and "\0" not in name
                 and not name.startswith(("//", "\\\\")),
                 f"Choose a local file with the {suffix} extension.")
        os.fsencode(name)
        target = Path(name).absolute()
        _require(target.suffix == suffix and not target.anchor.startswith(("//", "\\\\")),
                 f"Choose a local {suffix} file with a basename.")
        for parent in reversed(target.parents):
            _require(stat.S_ISDIR(parent.lstat().st_mode),
                     "Choose an existing directory without symlink components.")
        return target
    except ProjectError:
        raise
    except (OSError, TypeError, ValueError):
        raise ProjectError("Choose an accessible local .millreview path.") from None


def _poll(cancelled):
    if cancelled is None:
        return
    _require(callable(cancelled), "Provide a zero-argument cancellation callback.")
    try:
        stop = cancelled()
    except Exception:
        raise ProjectError("Cancellation callback failed. Provide a callback returning a boolean.") from None
    _require(type(stop) is bool, "Cancellation callback must return a boolean.")
    if stop:
        raise ProjectCancelled("Save cancelled before publication.")


def publish(path, project: Project, *, approved_pin: str | None = None,
            cancelled: Callable[[], bool] | None = None) -> str:
    _poll(cancelled)
    encoded, pin, _ = _prepare(project)
    _require(project.page != "editor", "Assess the applied draft before saving a portable review.")
    _require(_digest_string(approved_pin) and approved_pin == pin,
             "Approve the current disclosure pin before saving.")
    target = _review_path(path)
    try:
        target.lstat()
    except FileNotFoundError:
        pass
    except OSError:
        raise ProjectError("Cannot inspect the save destination. Check directory permissions.") from None
    else:
        raise ProjectError("A destination already exists. Choose a fresh name.")
    _poll(cancelled)
    try:
        setup_project._write_snapshot(target, encoded, None, LIMIT)
    except (OSError, setup_project.SetupError):
        raise ProjectError("Save failed. Check directory permissions and choose a fresh name.") from None
    return pin


def _read_review(path):
    try:
        return setup_project.read_bounded(path, LIMIT)
    except (OSError, setup_project.SetupError):
        raise ProjectError("Choose an accessible regular review file within the size limit.") from None


def load(path) -> Project:
    target = _review_path(path)
    raw = _read_review(target)
    project = decode(raw)
    _require(project.page != "editor", "Open this working draft from the local recovery list.")
    _require(_read_review(target) == raw, "Review changed during open. Try reopening it.")
    return project
# A separate opt-in document. Standard reviews, drafts and receipts stay unchanged.
STOCK_SUFFIX = ".millproject"
STOCK_LIMIT = LIMIT + 1024


def stock_document(project, setup, view):
    from . import mill_local_stock

    _require(project.page == "working" and project.display == "path"
             and view in ("path", "stock", "depth"), "Choose a Working preview.")
    setup = mill_local_stock._setup(setup)
    header = dict(schema="qcam.mill-project/1", min_mm=setup.lo, max_mm=setup.hi,
                  diameter_mm=setup.diameter, pitch_um=setup.pitch,
                  interpolate_xy=setup.interpolate_xy, view=view)
    body = json.dumps(header, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")
    content = body + b"\n" + encode(project)
    return setup_project.digest(content).encode("ascii") + b"\n" + content


def load_stock(path):
    from .mill_local_stock import Setup

    raw = setup_project.read_bounded(_review_path(path, STOCK_SUFFIX), STOCK_LIMIT)
    try:
        _, header, data = raw.split(b"\n", 2)
        _require(len(header) <= 900, "Invalid project header.")
        fields = json.loads(header)
        setup = Setup(tuple(fields["min_mm"]), tuple(fields["max_mm"]), fields["diameter_mm"],
                      fields["pitch_um"], interpolate_xy=fields["interpolate_xy"])
        project = decode(data)
        view = fields["view"]
        _require(stock_document(project, setup, view) == raw, "Changed document.")
    except (ValueError, KeyError, TypeError, OverflowError, RecursionError):
        raise ProjectError("The Mill project or its stock settings could not be verified.") from None
    return project, setup, view


def save_stock(path, project, setup, view, approved_pin):
    raw = stock_document(project, setup, view)
    _require(approved_pin == raw[:64].decode("ascii"), "The preview changed. Confirm it again.")
    target = _review_path(path, STOCK_SUFFIX)
    try:
        setup_project._write_snapshot(target, raw, None, STOCK_LIMIT)
    except (OSError, setup_project.SetupError):
        raise ProjectError("Choose a fresh filename in a writable folder.") from None
    _require(load_stock(target) == (project, setup, view), "Could not verify the saved project.")

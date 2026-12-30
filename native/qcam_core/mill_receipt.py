"""Canonical offline evidence for a freshly evaluated mill review project."""

from collections.abc import Callable
from dataclasses import asdict
import json
import os
from pathlib import Path
import re
import stat

from . import mill_blocks, mill_project, mill_source, mill_stops, setup_project
from .mill_reference import parse_record
from .mill_study import LIMITS, MODES, content_key, difference


SCHEMA = "qcam.mill-receipt/3"
LIMIT = 16384
_HEX = re.compile(r"[0-9a-f]{64}")
_PROFILE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,95}")
_MOTIONS = ("rapid", "feed", "arc")
_EVENTS = ("state", "end", *_MOTIONS)
_BLOCKERS = ("unsupported", "invalid", "conflict", "missing_context", "limit",
             "cancelled", "after_end")
_EXCLUSIONS = ("controller", "physical_setup", "timing", "stock", "safety", "release")


class ReceiptError(ValueError):
    """Receipt validation or publication failed."""


class ReceiptCancelled(ReceiptError):
    """Publication was cancelled before committing."""


def _require(condition, message):
    if not condition:
        raise ReceiptError(message)


def _is_digest(value):
    return type(value) is str and _HEX.fullmatch(value) is not None


def _json(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=True, allow_nan=False,
                      separators=(",", ":")).encode("ascii")


def _current_run(raw, review):
    _require(type(review) is mill_blocks.Review, "Provide a current mill review.")
    try:
        _require(type(review.profile) is str and _PROFILE.fullmatch(review.profile),
                 "Choose a supported review profile.")
        mill_blocks.require_current(review, raw, revision=review.revision,
                                    profile=review.profile, initial=review.initial,
                                    limits=review.limits)
        lines = len(mill_source._snapshot(raw).lines)
        coverage, issues = mill_stops.observations(review, lines)
        context = _json(dict(initial=asdict(review.initial), limits=asdict(review.limits)))
    except ReceiptError:
        raise
    except (AttributeError, TypeError, ValueError):
        raise ReceiptError("Provide a current mill review for each document.") from None

    _require(0 <= review.last_line <= lines, "Review line count is invalid.")
    blocker = review.blocker
    if blocker is not None:
        _require(blocker.code in _BLOCKERS and 1 <= blocker.line <= lines,
                 "Review blocker is invalid.")
        blocker = dict(line=blocker.line, code=blocker.code)
    motions = tuple(event for event in review.events if event.kind in _MOTIONS)
    # Full ordered evidence is committed even if the receipt's inline list
    # has to be bounded. An actual blocker is always retained separately.
    warnings = [[i.code,i.line,i.index+1] for i in issues if i.index is not None]
    warning_summary = dict(count=len(warnings),sha256=setup_project.digest(_json(warnings)),
                           code_line_event=warnings[:64], omitted=max(0,len(warnings)-64))
    summary = dict(sha256=review.sha256, context_sha256=setup_project.digest(context),
                   lines=lines, last_line=review.last_line, events=len(review.events),
                   motions=len(motions), ended=review.state.ended, blocker=blocker,
                   warnings=warning_summary, unassessed_lines=coverage.unknown)
    return summary, motions


def run_counts(raw, review):
    """Limit a current run to event counts, end state and the first blocker."""
    summary, _ = _current_run(raw, review)
    # The receipt keeps an inclusive line range. Only its count leaves the review.
    unknown = summary["unassessed_lines"]
    counts = {k:summary[k] for k in ("lines","last_line","events","motions","ended","blocker")}
    counts["unassessed_lines"] = unknown[1]-unknown[0]+1 if unknown is not None else 0
    counts["warnings"] = summary["warnings"]["count"]
    return counts


def _selection(project, original, working, trace):
    page, line, index = project.page, project.line, project.event
    if index == -1:
        return dict(page=page, line=line, ordinal=None, occurrence=None, leg=None, kind=None)
    if page == "record":
        _require(trace and 0 <= index < len(trace.motions) and trace.motions[index].record == line,
                 "Select an identified published motion.")
        return dict(page=page, line=line, ordinal=index+1, occurrence=None, leg=None,
                    kind=trace.motions[index].kind)
    run = original if page == "original" else working
    _require(line <= len(run.rows) and index < len(run.events), "Selected event is unavailable.")
    row, event = run.rows[line - 1], run.events[index]
    _require(row.line == event.line == line
             and row.first_event <= index < row.first_event + row.event_count
             and event.kind in _EVENTS, "Selected event does not match the line.")
    return dict(page=page, line=line, ordinal=index + 1, occurrence=event.occurrence,
                leg=event.leg, kind=event.kind)


def _compare(run, motions, trace):
    count = len(trace.motions)
    paired = min(len(motions), count)
    first = next((i for i, (event, expected) in enumerate(zip(motions, trace.motions), 1)
                  if difference(run, event, expected)), None)
    return dict(paired=paired, matched_prefix=paired if first is None else first - 1,
                first_difference=first, unpaired_run=len(motions) - paired,
                unpaired_record=count - paired)


def encode(project: mill_project.Project, original: mill_blocks.Review,
           working: mill_blocks.Review, *, engine_sha256: str) -> bytes:
    """Summarize evaluated evidence without embedding source or motion data."""
    _require(_is_digest(engine_sha256), "Provide a lowercase SHA-256 engine build digest.")
    try:
        project_pin = mill_project.preflight(project).pin
    except mill_project.ProjectError:
        raise ReceiptError("Provide a valid mill review project.") from None
    original_summary, original_motions = _current_run(project.original, original)
    working_summary, working_motions = _current_run(project.working, working)
    _, profile, initial, _ = MODES[project.mode]
    _require(all(r.profile == profile and r.initial == initial and r.limits == LIMITS
                 for r in (original, working)), "Review assumptions must match the saved profile.")
    record_digest = None if project.record is None else setup_project.digest(project.record)
    _require(content_key(original.sha256, working.sha256, project.mode,
                         record_digest, project.material, project.pitch) == project.study_key,
             "Reassess the current review before saving a receipt.")
    trace = parse_record(original.sha256, project.record) if project.record is not None else None
    selection = _selection(project, original, working, trace)
    reference = dict(status="absent", expected_motions=None, original=None, working=None)
    if trace:
        reference.update(status="pinned", expected_motions=len(trace.motions),
                         original=_compare(original, original_motions, trace),
                         working=_compare(working, working_motions, trace))
    data = _json(dict(schema=SCHEMA, project_pin=project_pin, study_key=project.study_key,
                      mode=project.mode, profile=original.profile, engine_sha256=engine_sha256,
                      record_sha256=record_digest, original=original_summary, working=working_summary,
                      selection=selection, reference=reference, exclusions=_EXCLUSIONS)) + b"\n"
    _require(len(data) <= LIMIT, "Receipt exceeds the size limit.")
    return data


def verify(data: bytes, project: mill_project.Project, original: mill_blocks.Review,
           working: mill_blocks.Review, *, engine_sha256: str) -> bool:
    """Compare with canonical bytes rebuilt from the supplied current evidence."""
    _require(type(data) is bytes and 0 < len(data) <= LIMIT,
             "Provide receipt bytes within the size limit.")
    _require(data == encode(project, original, working, engine_sha256=engine_sha256),
             "Receipt does not match the current review.")
    return True


def _destination(path):
    try:
        name = os.fspath(path)
    except Exception:
        raise ReceiptError("Choose an accessible local .json path.") from None
    _require(isinstance(name, str), "Choose a local .json file.")
    # Use the returned path text without invoking methods on a string subclass.
    name = str.__str__(name)
    _require(name.endswith(".json") and "\0" not in name
             and not name.startswith(("//", "\\\\")), "Choose a local .json file.")
    try:
        os.fsencode(name)
        target = Path(name).absolute()
        _require(target.suffix == ".json" and ":" not in name[len(Path(name).drive):],
                 "Choose a local .json file with a basename.")
        for parent in reversed(target.parents):
            _require(stat.S_ISDIR(parent.lstat().st_mode),
                     "Choose an existing directory without symlink components.")
        try:
            target.lstat()
        except FileNotFoundError:
            return target
        raise ReceiptError("A destination already exists. Choose a fresh name.")
    except ReceiptError:
        raise
    except (OSError, TypeError, ValueError):
        raise ReceiptError("Choose an accessible local .json path.") from None


def _poll(cancelled):
    if cancelled is None:
        return
    _require(callable(cancelled), "Provide a zero-argument cancellation callback.")
    try:
        stop = cancelled()
    except Exception:
        raise ReceiptError("Cancellation callback failed.") from None
    _require(type(stop) is bool, "Cancellation callback must return a boolean.")
    if stop:
        raise ReceiptCancelled("Save cancelled before publication.")


def publish(path, project: mill_project.Project, original: mill_blocks.Review,
            working: mill_blocks.Review, *, engine_sha256: str, approved_pin: str | None = None,
            cancelled: Callable[[], bool] | None = None) -> str:
    """Install only the approved fresh receipt in an existing trusted directory."""
    _poll(cancelled)
    data = encode(project, original, working, engine_sha256=engine_sha256)
    pin = setup_project.digest(data)
    _require(_is_digest(approved_pin) and approved_pin == pin,
             "Approve the current receipt pin before saving.")
    target = _destination(path)
    _poll(cancelled)
    try:
        setup_project._write_snapshot(target, data, None, LIMIT)
    except (OSError, setup_project.SetupError):
        raise ReceiptError("Save failed. Check permissions and choose a fresh name.") from None
    return pin

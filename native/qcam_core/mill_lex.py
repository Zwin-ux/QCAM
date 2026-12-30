"""Lexical cues tied to one physical row of an admitted Mill document."""

from bisect import bisect_right
from codecs import utf_8_decode
from collections.abc import Iterator
from dataclasses import dataclass
import re
from string import ascii_letters

from .mill_source import Line, Snapshot


_MAX_PREVIEW_BYTES = 4096
_SPACE = re.compile(r"[ \t]+")
_NUMERIC_RUN = re.compile(r"[0-9.+-]+")
_DECIMAL = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)")
_VARIABLE = re.compile(r"#(?:[0-9]+|<[^<>()[\];#]*>)")
# Keep these directive prefixes aligned with MILL08-02 without importing its evaluator.
_ACTIVE_COMMENT = re.compile(
    r"[ \t]*(?:(?:MSG|DEBUG|PRINT|LOG|LOGOPEN|LOGAPPEND|PY|ABORT)[ \t]*,"
    r"|(?:PROBEOPEN|PROBECLOSE)(?=[ \t,]|$)"
    r"|(?:LOGCLOSE|PYRELOAD)(?:[ \t]*,|[ \t]*$))",
    re.IGNORECASE | re.ASCII,
)
_CUES = {"word": "Word", "comment": "Comment", "unresolved": "Unresolved", "space": ""}
_CLOSE = {"(": ")", "[": "]"}


@dataclass(frozen=True, slots=True, kw_only=True)
class Span:
    kind: str
    start: int
    end: int
    columns: tuple[int, int] | None
    cue: str


@dataclass(frozen=True, slots=True, kw_only=True)
class Annotation:
    digest: str
    revision: int
    line: int
    start: int
    end: int
    visible_end: int
    clipped: bool
    limited: bool
    spans: tuple[Span, ...]


def _line_bounds(snapshot: Snapshot, line: int, revision: int) -> tuple[int, int]:
    if (
        type(snapshot) is not Snapshot
        or type(snapshot.data) is not bytes
        or type(snapshot.lines) is not tuple
        or type(snapshot.digest) is not str
        or type(snapshot.encoding) is not str
        or snapshot.encoding != "utf-8"
    ):
        raise ValueError("Expected an admitted UTF-8 snapshot.")
    if type(revision) is not int or revision < 1:
        raise ValueError("Expected a positive integer revision.")
    if type(line) is not int or not 1 <= line <= len(snapshot.lines):
        raise ValueError("Line is outside the snapshot.")
    row = snapshot.lines[line - 1]
    if (
        type(row) is not Line
        or type(row.start) is not int
        or type(row.end) is not int
        or not 0 <= row.start <= row.end <= len(snapshot.data)
    ):
        raise ValueError("Line range is invalid.")
    return row.start, row.end


def _coordinates(text: str, start: int) -> tuple[list[int], list[int]]:
    offsets = [start]
    columns = [0]
    for character in text:
        value = ord(character)
        if value < 0x80:
            byte_count = 1
        elif value < 0x800:
            byte_count = 2
        elif value < 0x10000:
            byte_count = 3
        else:
            byte_count = 4
        # The preview replaces U+2028 and U+2029 with literal six-character escapes.
        column_count = 6 if value in (0x2028, 0x2029) else 1 + (value >= 0x10000)
        offsets.append(offsets[-1] + byte_count)
        columns.append(columns[-1] + column_count)
    return offsets, columns


def _balanced_end(text: str, start: int) -> tuple[int | None, bool]:
    opening = text[start]
    closing = _CLOSE[opening]
    depth = 1
    nested = False
    for index in range(start + 1, len(text)):
        if text[index] == opening:
            depth += 1
            nested = True
        elif text[index] == closing:
            depth -= 1
            if depth == 0:
                return index + 1, nested
    return None, nested


def _address(text: str, start: int) -> tuple[str, int]:
    after_address = start + 1
    if after_address < len(text) and text[after_address] == "[":
        end, _ = _balanced_end(text, after_address)
        return "unresolved", end if end is not None else len(text)

    space = _SPACE.match(text, after_address)
    number_start = space.end() if space else after_address
    number = _NUMERIC_RUN.match(text, number_start)
    if number is None:
        return "unresolved", after_address
    end = number.end()
    if _DECIMAL.fullmatch(text, number_start, end):
        return "word", end
    return "unresolved", end


def _tokens(text: str) -> Iterator[tuple[str, int, int]]:
    start = 0
    while start < len(text):
        character = text[start]
        kind = "unresolved"
        end = start + 1
        if character in " \t":
            kind = "space"
            end = _SPACE.match(text, start).end()
        elif character in ascii_letters:
            kind, end = _address(text, start)
        elif character == ";":
            end = len(text)
            if not _ACTIVE_COMMENT.match(text, start + 1, end):
                kind = "comment"
        elif character == "(":
            closing, nested = _balanced_end(text, start)
            end = closing if closing is not None else len(text)
            if (
                closing is not None
                and not nested
                and not _ACTIVE_COMMENT.match(text, start + 1, end - 1)
            ):
                kind = "comment"
        elif character == "[":
            closing, _ = _balanced_end(text, start)
            end = closing if closing is not None else len(text)
        elif character in "0123456789.+-":
            end = _NUMERIC_RUN.match(text, start).end()
        elif character == "#":
            variable = _VARIABLE.match(text, start)
            if variable:
                end = variable.end()
        yield kind, start, end
        start = end


def annotate(
    snapshot: Snapshot, line: int, *, revision: int, preview_bytes: int = 2048, **unsupported
) -> Annotation:
    """Partition the selected line and locate its visible spans in the preview."""
    if unsupported:
        raise ValueError("Unsupported annotation argument.")
    start, end = _line_bounds(snapshot, line, revision)
    if type(preview_bytes) is not int or not 1 <= preview_bytes <= _MAX_PREVIEW_BYTES:
        raise ValueError("Preview byte limit must be an integer from 1 to 4096.")

    limited = end - start > _MAX_PREVIEW_BYTES
    preview_end = min(start + preview_bytes, end)
    inspected_end = preview_end if limited else end
    try:
        text, _ = utf_8_decode(snapshot.data[start:inspected_end], "strict", inspected_end == end)
    except UnicodeDecodeError:
        raise ValueError("Line contains invalid UTF-8.") from None
    if "\r" in text or "\n" in text:
        raise ValueError("Line range includes a terminator.")

    offsets, columns = _coordinates(text, start)
    visible = bisect_right(offsets, preview_end) - 1
    if limited:
        spans = (Span(
            kind="unresolved",
            start=start,
            end=end,
            columns=(0, columns[visible]) if visible else None,
            cue="Unresolved",
        ),)
    else:
        spans = tuple(
            Span(
                kind=kind,
                start=offsets[left],
                end=offsets[right],
                columns=(columns[left], columns[min(right, visible)]) if left < visible else None,
                cue=_CUES[kind],
            )
            for kind, left, right in _tokens(text)
        )
    visible_end = offsets[visible]
    return Annotation(
        digest=snapshot.digest,
        revision=revision,
        line=line,
        start=start,
        end=end,
        visible_end=visible_end,
        clipped=visible_end < end,
        limited=limited,
        spans=spans,
    )


def require_current(
    annotation: Annotation, snapshot: Snapshot, *, revision: int, **unsupported
) -> Annotation:
    """Reuse only an annotation bound to the caller's current row and revision."""
    if unsupported:
        raise ValueError("Unsupported annotation argument.")
    if type(annotation) is not Annotation:
        raise ValueError("Expected a line annotation.")
    start, end = _line_bounds(snapshot, annotation.line, revision)
    if (
        type(annotation.digest) is not str
        or annotation.digest != snapshot.digest
        or type(annotation.revision) is not int
        or annotation.revision != revision
        or type(annotation.start) is not int
        or type(annotation.end) is not int
        or annotation.start != start
        or annotation.end != end
    ):
        raise ValueError("Line annotation is stale.")
    return annotation

"""Compare the original and working text along preserved physical lines."""

from dataclasses import dataclass
from difflib import SequenceMatcher
from itertools import accumulate

from qcam_core.mill_source import Snapshot

from .program_search import DISPLAY_ESCAPES, PREVIEW_BYTES


_LINE_BUDGET = 32_768
_DOCUMENT_BUDGET = 262_144


@dataclass(frozen=True, slots=True)
class Span:
    start: int
    end: int
    columns: tuple[int, int] | None


@dataclass(frozen=True, slots=True)
class Change:
    line: int
    original: Span
    working: Span
    grouped: bool


def _common_edges(original: str, working: str) -> tuple[int, int]:
    limit = min(len(original), len(working))
    prefix = 0
    while prefix < limit and original[prefix] == working[prefix]:
        prefix += 1
    suffix = 0
    while suffix < limit - prefix and original[-1 - suffix] == working[-1 - suffix]:
        suffix += 1
    return prefix, suffix


def _offsets(text: str, start: int) -> list[int]:
    return list(accumulate((len(char.encode("utf-8")) for char in text), initial=start))


def _preview_units(data: bytes) -> int:
    rendered = data.decode("utf-8").translate(DISPLAY_ESCAPES)
    return len(rendered.encode("utf-16-le")) // 2


def _span(data: bytes, line_start: int, start: int, end: int) -> Span:
    columns = None
    if end <= PREVIEW_BYTES:
        left = _preview_units(data[:start])
        columns = (left, left + _preview_units(data[start:end]))
    return Span(line_start + start, line_start + end, columns)


def changes(original: Snapshot, working: Snapshot) -> tuple[Change, ...]:
    """Return byte changes in physical line order, with an empty span on either side as needed."""
    if len(original.lines) != len(working.lines):
        raise ValueError("Program comparison requires matching physical line counts.")
    if original.digest == working.digest and original.data == working.data:
        return ()
    if any(before.ending != after.ending for before, after in zip(original.lines, working.lines)):
        raise ValueError("Program comparison requires matching physical line endings.")

    result = []
    budget = _DOCUMENT_BUDGET
    for number, (before, after) in enumerate(zip(original.lines, working.lines), 1):
        before_data = original.data[before.start:before.end]
        after_data = working.data[after.start:after.end]
        if before_data == after_data:
            continue

        before_text = before_data.decode("utf-8")
        after_text = after_data.decode("utf-8")
        prefix, suffix = _common_edges(before_text, after_text)
        before_middle = before_text[prefix:len(before_text) - suffix]
        after_middle = after_text[prefix:len(after_text) - suffix]
        start = len(before_text[:prefix].encode("utf-8"))
        cost = len(before_middle) * len(after_middle)
        if cost == 0 or cost > min(_LINE_BUDGET, budget):
            before_end = start + len(before_middle.encode("utf-8"))
            after_end = start + len(after_middle.encode("utf-8"))
            result.append(Change(
                number,
                _span(before_data, before.start, start, before_end),
                _span(after_data, after.start, start, after_end),
                grouped=cost != 0,
            ))
            continue

        budget -= cost
        before_offsets = _offsets(before_middle, start)
        after_offsets = _offsets(after_middle, start)
        matcher = SequenceMatcher(None, before_middle, after_middle, autojunk=False)
        for tag, i, j, k, stop in matcher.get_opcodes():
            if tag == "equal":
                continue
            result.append(Change(
                number,
                _span(before_data, before.start, before_offsets[i], before_offsets[j]),
                _span(after_data, after.start, after_offsets[k], after_offsets[stop]),
                grouped=False,
            ))

    return tuple(result)

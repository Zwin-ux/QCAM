"""Group a frozen automatic study by the exact cutter records it uses."""
from dataclasses import dataclass
from typing import Literal, TypeAlias

from .catalog_library import GUID
from .cutter_library import Cutter
from .simulation import Study
from .study_report import status_of


GroupKey: TypeAlias = tuple[Literal["record", "unresolved", "unsupported"], int | None, str | None]


@dataclass(frozen=True, slots=True)
class OpeningUse:
    index: int
    status: Literal["full", "partial", "unresolved", "unsupported"]
    tie_count: int


@dataclass(frozen=True, slots=True)
class CutterGroup:
    key: GroupKey
    cutter: Cutter | None
    members: tuple[OpeningUse, ...]


@dataclass(frozen=True, slots=True)
class CutterUsage:
    source_key: str
    geometry: str
    library_sha256: str
    groups: tuple[CutterGroup, ...]


def group_by_cutter(study: Study) -> CutterUsage:
    """Project existing study choices in source-row and occurrence order."""
    library_rows: dict[int, Cutter] = {}
    for cutter in study.library.rows:
        if cutter.row in library_rows:
            raise ValueError(f"Duplicate cutter library row {cutter.row}.")
        library_rows[cutter.row] = cutter

    records: dict[int, list[OpeningUse]] = {}
    unassigned: dict[Literal["unresolved", "unsupported"], list[OpeningUse]] = {
        "unresolved": [], "unsupported": [],
    }
    for index, choice in enumerate(study.choices):
        status = status_of(choice)
        full, partial = status == "full", status == "partial"
        if (choice.tool is not None) != full or (choice.preview is not None) != partial:
            raise ValueError(f"Inconsistent cutter assignment for opening #{index + 1}.")
        if (type(choice.ties) is not int or type(choice.preview_ties) is not int
                or (choice.ties < 1 if full else choice.ties != 0)
                or (choice.preview_ties < 1 if partial else choice.preview_ties != 0)):
            raise ValueError(f"Invalid cutter tie count for opening #{index + 1}.")

        if status in ("unresolved", "unsupported"):
            unassigned[status].append(OpeningUse(index, status, 0))
            continue
        cutter, ties = (choice.tool, choice.ties) if full else (choice.preview, choice.preview_ties)
        if (type(cutter.row) is not int or cutter.row < 1
                or library_rows.get(cutter.row) is not cutter or cutter.reason
                or not isinstance(cutter.guid, str) or not GUID.fullmatch(cutter.guid)
                or cutter.guid != cutter.guid.lower()):
            raise ValueError(f"Invalid library cutter for opening #{index + 1}.")
        records.setdefault(cutter.row, []).append(OpeningUse(index, status, ties))

    groups = []
    for row in sorted(records):
        cutter = library_rows[row]
        groups.append(CutterGroup(("record", row, cutter.guid), cutter, tuple(records[row])))
    for status, members in unassigned.items():
        if members:
            groups.append(CutterGroup((status, None, None), None, tuple(members)))
    return CutterUsage(study.source_key, study.geometry, study.library.sha256, tuple(groups))

"""Data a person can preview and share without source bytes or identifying metadata."""
from collections import Counter

from .study_report import status_of

SCHEMA = "qcam.review/1"


def design(body):
    mesh = body.mesh
    kinds = Counter(f["kind"] for f in mesh["features"])
    through = kinds["Through hole"]
    blind = kinds["Blind hole"]
    slots = kinds["Slot"]
    total = len(mesh["features"])
    return dict(schema=SCHEMA, kind="design", faces=len(mesh["faces"]), features=total,
                through_holes=through, blind_holes=blind, slots=slots,
                other_features=total-through-blind-slots)


def cam(study):
    counts = Counter()
    first, status = 0, "none"
    for i, choice in enumerate(study.choices, 1):
        result = status_of(choice)
        counts[result] += 1
        if not first and result != "full":
            first, status = i, result
    return dict(schema=SCHEMA, kind="cam", features=len(study.choices),
                full=counts["full"], partial=counts["partial"],
                unresolved=counts["unresolved"], unsupported=counts["unsupported"],
                unclassified_faces=study.other_faces, first_issue=first, first_status=status)


def mill(study, session):
    from .mill_receipt import run_counts
    if not study.current(session.original.digest, session.working.digest, session.revision, study.mode):
        raise ValueError("Reassess this working copy before sharing.")
    return dict(schema=SCHEMA, kind="mill",
                original=run_counts(session.original.data, study.original.review),
                working=run_counts(session.working.data, study.working.review))

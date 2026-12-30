"""Recompute saved studies, including the exact repeated source visit or trace row."""
from .mill_project import Project, ProjectError
from .mill_source import MAX_BYTES, Session
from .mill_study import build, content_key
from .mill_reference import parse_record
from .mill_material import interpret
from .setup_project import digest


def position(study, page, line, event):
    """Convert a saved physical row and event into the list cursor and drawing index.

    Comments and unassessed lines have no event of their own. The view can still
    point at the last assessed position, reconstructed here from earlier rows.
    """
    if page == "record":
        ref = study.reference
        if ref and 0 <= event < len(ref.motions) and ref.motions[event].record == line:
            return event, event + 1
        raise ProjectError("The selected motion does not match this published record row.")
    run = study.original if page == "original" else study.working
    review = run.review
    if line <= review.last_line:
        row = review.rows[line-1]
        if row.event_count:
            if (row.first_event <= event < row.first_event + row.event_count
                    and review.events[event].line == line):
                return event, line
            raise ProjectError("The event does not belong to this program line.")
    if event != -1:
        raise ProjectError("This line has no assessed event.")
    previous = min(line-1, review.last_line)
    if not previous:
        return -1, line
    row = review.rows[previous-1]
    return row.first_event + row.event_count - 1, line


def capture(session, study, record, page, index, line, display):
    """Bind a cursor from this session, never a nearby position from another run."""
    if not study.current(session.original.digest, session.working.digest, session.revision, study.mode):
        raise ProjectError("Review the current revisions before saving.")
    # Two published records can share a line, visit and leg while describing
    # different motion. Bind the actual bytes to the study before saving.
    expected = study.reference.pair.record if study.reference else None
    if (record is not None and (type(record) is not bytes or len(record) > MAX_BYTES)
            or (digest(record) if record is not None else None) != expected):
        raise ProjectError("The published record no longer matches this review.")
    if page == "record":
        if not study.reference or not 0 <= index < len(study.reference.motions) or line != index+1:
            raise ProjectError("Select a published motion.")
        row, event = study.reference.motions[index].record, index
    else:
        review = (study.original if page == "original" else study.working).review
        row = line
        event = index if 0 <= index < len(review.events) and review.events[index].line == line else -1
    project = Project(session.original.data, session.working.data, study.mode, study.key,
                      record, page, row, event, study.material, study.pitch, display)
    if position(study, page, row, event) != (index, line):
        raise ProjectError("Refresh this selection before saving.")
    return project


def draft(session, mode, *, record=None, material=None, pitch=250):
    """An applied working revision can be recovered even before the first assessment."""
    key = content_key(session.original.digest, session.working.digest, mode,
                      digest(record) if record else None, material, pitch)
    return Project(session.original.data, session.working.data, mode, key, record=record,
                   material=material, pitch=pitch, page="editor", line=session.selection or 1)


def resume(project, *, cancelled=None):
    """Validate before adoption. Embedded bytes confer no privileges or machine evidence."""
    session = Session.restore(project.original, project.working)
    expected = content_key(session.original.digest, session.working.digest, project.mode,
                           digest(project.record) if project.record else None, project.material, project.pitch)
    if project.study_key != expected:
        raise ProjectError("The review inputs or assessment version have changed.")
    if project.page=="editor":
        session.select(session.revision, project.line)
        if project.record:
            parse_record(session.original.digest,project.record)
        if project.material:
            interpret(session.original.digest,project.material)
    try:
        study = build(project.original, project.working, session.revision, project.mode,
                      record=project.record, material=project.material, pitch=project.pitch,
                      cancelled=cancelled)
    except ValueError:
        # The editor accepts a broader range of UTF-8 than the assessment engine.
        # Preserve applied bytes without installing an assessment or resuming playback.
        if project.page=="editor" and not (cancelled and cancelled()):
            return session,None,None
        raise
    if study.key != expected:
        raise ProjectError("The reconstructed review has a different identity.")
    if project.display != "path" and (not study.removal or
            (project.page != "original" and study.working is not study.original)):
        raise ProjectError("Only the original program has sampled stock.")
    if project.display=="coverage" and not study.coverage:
        raise ProjectError("The full-cell assessment is unavailable.")
    if project.page == "editor":
        return session, study, None
    selection = position(study, project.page, project.line, project.event)
    if project.page == "working":
        session.select(session.revision, project.line)
    return session, study, selection

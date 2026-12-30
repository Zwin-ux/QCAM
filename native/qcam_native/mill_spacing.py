"""Presentation and background work for comparing two rapid sample grids."""
from qcam_core import mill_spacing

CATEGORIES = (("At floor", "empty"), ("Face above", "above"), ("Near equal", "near"),
              ("Face below", "below"), ("Edge unresolved", "edge"))
FILTERS = (("All", "all"), ("Changed categories", "changed"), ("Face below changed", "below_changed"),
           ("Edge changed", "edge_changed"), ("No centers on one grid", "coverage_changed"),
           ("Counts only", "counts_only"), ("Unassessed", "unassessed"))
STATUSES = {"changed": "Changed categories", "counts_only": "Counts only", "same": "Same counts"}


def scan(summary, pitch, source, working, cancel, outbox):
    """Keep the live player and Qt objects on the UI thread."""
    result, issue = None, ""
    try:
        result = mill_spacing.compare(summary.study, summary.preview, summary, pitch,
                                      source=source, working=working, cancelled=cancel.is_set)
    except ValueError as exc:
        issue = str(exc)
    except Exception:
        issue = "The other sample spacing could not be compared."
    if not cancel.is_set():
        outbox.put((result, issue))


def grid_text(side, setup, columns, rows, step_x, step_y):
    return (f"{side} max {setup.pitch / 1000:g} mm  ·  {columns:,} × {rows:,} grid  ·  "
            f"XY spacing {step_x:.8g} × {step_y:.8g} mm")


def other_grid_text(setup):
    columns, rows = setup.grid
    width, length, _ = setup.spans
    return grid_text("Other", setup, columns, rows, width / columns, length / rows)


def totals(result):
    total = len(result.rows)
    below = sum(row.other is not None and row.other[3] > 0 for row in result.rows)
    event = "event" if total == 1 else "events"
    return (f"{total:,} rapid {event}  ·  {result.changed:,} changed categories  ·  "
            f"{result.counts_only:,} counts only  ·  {result.same:,} same counts  ·  "
            f"{result.unassessed:,} unassessed\n"
            f"Events with Face below  ·  Current {result.current.with_below:,}  ·  Other {below:,}")


def category_names(kinds):
    return ", ".join(title for title, kind in CATEGORIES if kind in kinds) or "none"


def filtered(rows, code):
    if code == "all":
        return rows
    if code in ("below_changed", "edge_changed", "coverage_changed"):
        return tuple(row for row in rows if getattr(row, code))
    return tuple(row for row in rows if row.status == code)

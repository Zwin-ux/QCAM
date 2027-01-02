"""Read-only timeline captions derived from the current native review, never saved."""
from dataclasses import dataclass
from html import escape


GRAPHICS = (
    "Graphics display reference only. Visit and leg numbers come from Create. "
    "Control version and physical fit are unknown."
)


@dataclass(frozen=True, slots=True)
class Caption:
    text: str
    detail: str

    @property
    def tooltip(self):
        return "<qt><b>" + escape(self.text) + "</b><br>" + escape(self.detail) + "</qt>"


def caption(study, page, index, line):
    """Resolve a Player cursor in constant time, including a carried drawing index."""
    if page == "record":
        trace = study.reference
        if trace and 0 <= index < len(trace.motions) and line == index + 1:
            row = trace.motions[index].record
            return Caption(f"Published record  ·  Row {row:,}  ·  No source visit supplied",
                           f"LinuxCNC 2.9.10  ·  Record SHA-256 {trace.pair.record}")
        return Caption("Record unavailable", "Select a published motion.")
    if page not in ("working", "original"):
        return Caption("No path selected", "Choose Original or Working.")

    review = (study.working if page == "working" else study.original).review
    prefix = f"{page.title()}  ·  L{line:,}  ·  "
    provenance = (f"Source SHA-256 {review.sha256}  ·  {review.profile}  ·  "
                  f"Study SHA-256 {study.key}")
    # Paired software examples have their own evidence. Do not imply a Haas link.
    reference = study.mode in ("explicit", "xy", "xy_end") and not study.reference
    issue = review.blocker
    if issue and line >= issue.line:
        state = "Stopped" if line == issue.line else f"Unassessed  ·  Stopped at L{issue.line:,}"
        coverage = f"Assessed through L{review.last_line:,}" if review.last_line else "No assessed lines"
        return Caption(prefix + state + "  ·  " + issue.reason,
                       f"{coverage}. No event on this line. {provenance}")
    if not 1 <= line <= review.last_line:
        return Caption(prefix + "Source unavailable", provenance)
    row = review.rows[line - 1]
    if not row.event_count:
        prior = f"Prior event {index+1:,} retained" if index >= 0 else "No prior event"
        return Caption(prefix + "No event  ·  " + prior, provenance)
    end = row.first_event + row.event_count
    if not (row.line == line and 0 <= row.first_event <= index < end <= len(review.events)
            and review.events[index].line == review.events[end-1].line == line):
        return Caption(prefix + "Visit unavailable", provenance)
    event = review.events[index]
    visits = review.events[end-1].occurrence
    identity = f"Visit {event.occurrence:,} of {visits:,}  ·  Leg {event.leg:,}"
    if row.event_count > 1:
        identity += f"  ·  Line event {index-row.first_event+1:,} of {row.event_count:,}"
    if reference:
        identity += "     |     Graphics reference only"
        provenance = GRAPHICS + " " + provenance
    return Caption(prefix + identity, provenance)

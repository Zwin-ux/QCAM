"""Read-only interpretation scope and selected path evidence."""
from html import escape

from qcam_core.mill_study import MODES
from qcam_core.mill_scope import scope
from .mill_controls import TITLES, format_number, stock_dimension
from .qt_compat import Qt, QtWidgets as W
from .setup_widgets import ContextLabel, WorkspaceDialog, action, box, label, rule


class ProfileScope(WorkspaceDialog):
    """Read the same evaluator scope before running or in Path evidence."""
    def __init__(self, owner, mode):
        super().__init__(owner)
        self.setWindowTitle("Profile scope")
        self.resize(min(750, owner.width()-44), min(665, owner.height()-38))
        col = box(self, margins=(20, 16, 20, 14), spacing=9)
        top = box(horizontal=True)
        top.addWidget(label(MODES[mode][0], "big"))
        top.addStretch()
        self.close_button = action("Close", self.accept, "line")
        top.addWidget(self.close_button)
        col.addLayout(top)
        col.addWidget(label("Create Mill profile scope   ·   Offline interpretation only", "muted"))
        col.addWidget(rule())
        self.scroll = W.QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setAccessibleName("Profile rules and limits")
        self.scroll.setFocusPolicy(Qt.StrongFocus)
        body = W.QWidget()
        table = W.QGridLayout(body)
        table.setContentsMargins(0, 4, 6, 5)
        table.setColumnStretch(1, 1)
        table.setHorizontalSpacing(16)
        table.setVerticalSpacing(8)
        self.fields = {}
        for i, (name, value) in enumerate(scope(mode, detailed=True)):
            caption = label(name, "muted")
            caption.setAlignment(Qt.AlignLeft | Qt.AlignTop)
            field = label(value, "", True)
            field.setAccessibleName(name + ". " + value)
            field.setTextInteractionFlags(Qt.TextSelectableByMouse)
            field.setAlignment(Qt.AlignLeft | Qt.AlignTop)
            table.addWidget(caption, i, 0)
            table.addWidget(field, i, 1)
            self.fields[name] = field
        table.setRowStretch(len(self.fields), 1)
        self.scroll.setWidget(body)
        col.addWidget(self.scroll, 1)
        # Fit the selected rules at the actual text scale. Retain the bounded
        # scroll area when wrapped rows need more space than the owner offers.
        self.ensurePolished()
        body.ensurePolished()
        col.activate()
        frame = 2 * self.scroll.frameWidth()
        content = table.totalHeightForWidth(self.scroll.width() - frame)
        if content > 0:
            chrome = self.height() - self.scroll.height() + frame
            self.resize(self.width(), min(self.height(), chrome + content + 4))
        self.close_button.setFocus(Qt.OtherFocusReason)


def _units(code):
    return {"G20": "Inch source", "G21": "Metric source"}.get(code, "Source units unknown")


def _position(point, unit, *, published=False):
    if point is None:
        return "Unknown · No endpoint on this line"
    xyz = "    ".join(f"{axis} {format_number(value, unit)}" for axis, value in zip("XYZ", point, strict=True))
    basis = "Published endpoint" if published else "Program endpoint"
    return f"{xyz}   {unit}   ·   {basis}"


def _stock(study, working, temporary):
    if working and temporary:
        setup = temporary.setup
        return f"Temporary · Entered flat cutter Ø{stock_dimension(setup.diameter)} mm · Working only"
    if study.removal and (not working or study.original is study.working):
        stock = study.removal.stock
        return f"Paired · {stock.source.name} · {stock.shape} Ø{stock_dimension(2 * stock.radius)} mm"
    return "No stock linked to this copy"


def _selection(player, study, temporary):
    index, line = player.index, player.line
    unit = player.unit.currentData()
    if player.ref_mode:
        trace = study.reference
        motion = trace.motions[index]
        title = f"Published record    /    Row {motion.record:,}    ·    {TITLES[motion.kind]}"
        position = _position(motion.end_mm, unit, published=True)
        source = f"LinuxCNC 2.9.10 · {_units(motion.units)} · {motion.plane}"
        scope = f"{len(trace.motions):,} published moves · No source lines supplied"
        stock = "No stock linked to the published record"
    else:
        working = player.mode.currentData() == "working"
        path = study.working if working else study.original
        review = path.review
        event = review.events[index] if 0 <= index < len(review.events) else None
        name = "Working path" if working else "Original path"
        blocked = review.blocker and line >= review.blocker.line
        if event is None or blocked or event.line != line:
            prefix = "Stopped at" if blocked and line == review.blocker.line else "No event on"
            title = f"{name}    /    {prefix} L{line:,}"
            position = _position(None, unit)
            source = f"{MODES[study.mode][0]} · No evaluated state on this line"
        else:
            state = review.rows[line - 1].state
            title = f"{name}    /    Event {index+1:,}   ·   L{line:,}   ·   {TITLES[event.kind]}"
            if event.end_mm is not None:
                title += f"   ·   Visit {event.occurrence:,}   ·   Leg {event.leg:,}"
            if state.opening is not None:
                axes = "    ".join(f"{k} {format_number(v, unit)}" if v is not None else f"{k} unknown"
                                    for k, v in zip("XYZ", state.opening, strict=True))
                position = f"{axes}   {unit}   ·   Partial opening"
            else:
                position = _position(event.end_mm, unit)
            source = " · ".join(value for value in (MODES[study.mode][0], _units(state.units),
                                state.plane, state.distance, state.retract if state.motion == "G81" else None)
                                if value)
        if review.blocker:
            scope = f"Stopped at L{review.blocker.line:,} · Assessed through L{review.last_line:,}" if review.last_line else (
                f"Stopped at L{review.blocker.line:,} · No assessed lines")
        elif review.state.ended:
            scope = f"Through end marker · {len(review.events):,} events in this interpretation"
        else:
            scope = f"No end marker · Assessed through L{review.last_line:,}"
        stock = _stock(study, working, temporary)
    return title, {
        "Position": position, "Source": source, "Coverage": scope, "Stock": stock,
        "Machine": "Unknown · No linked machine frame, work offset or fixture pose",
    }


def _line(text, role, accessible):
    widget = ContextLabel(text, role, Qt.ElideRight)
    widget.setAccessibleName(accessible)
    widget.setToolTip("<qt>" + escape(accessible) + "</qt>")
    return widget


def overview(dialog, column, player, document, dirty, temporary):
    """Present facts for this selection. Keep full text for narrow windows."""
    title, facts = _selection(player, player.study, temporary)
    dialog.selection = _line(title, "heading", title)
    column.addWidget(dialog.selection)
    revision = player.study.working.review.revision
    name = " ".join(document.split())
    status = "Unsaved changes" if dirty else "No unsaved edits"
    identity = f"{name}    /    Rev {revision}    ·    {status}"
    dialog.document = _line(identity, "muted", identity)
    dialog.document.elide = Qt.ElideMiddle
    column.addWidget(dialog.document)
    column.addWidget(rule())
    rows = W.QGridLayout()
    rows.setContentsMargins(0, 0, 0, 0)
    rows.setHorizontalSpacing(24)
    rows.setVerticalSpacing(9)
    rows.setColumnStretch(1, 1)
    dialog.facts = {}
    for row, (key, value) in enumerate(facts.items()):
        field = _line(value, "heading" if row == 0 else "", f"{key}. {value}")
        rows.addWidget(label(key, "muted"), row, 0)
        rows.addWidget(field, row, 1)
        dialog.facts[key] = field
    column.addLayout(rows)
    column.addWidget(rule())
    column.addWidget(label("Full report", "heading"))
    return "\n".join([title, identity, *(f"{key}    {value}" for key, value in facts.items())])

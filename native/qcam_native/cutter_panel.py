"""Inspect the existing automatic cutter choice and exact Fusion holder records."""
from html import escape

from qcam_core.tool_evidence import (
    _evidence, compare_pocket_record, pocket_options, preview_tie_guids, unresolved_gap,
)
from .qt_compat import Qt, QtCore as C, QtGui as G, QtWidgets as W
from .setup_widgets import action, box, label, rule, WorkspaceDialog


def _dimension(value):
    return f"{value:g}" if value is not None else "—"


def _pocket_amount(value, unit):
    displayed = "<0.001" if 0 < value < .001 else f"{value:.3f}".rstrip("0").rstrip(".")
    return f"{displayed} {unit}"


def _pocket_change(value):
    if value == 0:
        return "0 mm³"
    if abs(value) < .001:
        return f"<0.001 mm³ {'more' if value > 0 else 'less'}"
    sign = "+" if value > 0 else "−"
    return f"{sign}{abs(value):,.3f} mm³"


def gap_description(study, index):
    """A single measured exclusion in this model. Never a tool recommendation."""
    gap = unresolved_gap(study, index)
    if gap is None:
        return ""
    if len(gap.rows) == 1:
        records = f"Row {gap.rows[0]}"
    elif len(gap.rows) <= 5:
        records = "Rows " + ", ".join(map(str, gap.rows))
    else:
        records = f"Row {gap.rows[0]} and {len(gap.rows)-1} tied"
    direction = {
        "too_wide": "wider than the opening",
        "too_narrow": ("narrower than the offset sweep minimum diameter"
                       if study.choices[index].hole.kind == "Through slot"
                       else "narrower than the one-pass slot width"),
        "core": "below the single-sweep minimum diameter",
        "short_flute": "short of the opening depth",
    }[gap.kind]
    dimension = "Flute " if gap.kind == "short_flute" else "Ø"
    return (f"{records}   ·   {dimension}{gap.actual_mm:g} mm is {gap.difference_mm:g} mm "
            f"{direction} ({gap.required_mm:g} mm).")


class HolderProfile(W.QWidget):
    """Orthographic exterior of the browsed record in its own holder frame."""
    def __init__(self):
        super().__init__()
        self.segments = ()
        self.setMinimumSize(180, 90)
        self.setAccessibleName("Embedded holder exterior")
        self.hide()

    def bind(self, cutter):
        self.segments = cutter.segments if not cutter.holder_issue else ()
        self.setVisible(bool(self.segments))
        self.update()

    def paintEvent(self, event):
        if not self.segments:
            return
        height = sum(row[0] for row in self.segments)
        width = max(max(lo, hi) for _, lo, hi in self.segments)
        scale = min((self.height()-36)/height, (self.width()-24)/width)
        x = self.width()/2
        base = (self.height()-21+height*scale)/2
        painter = G.QPainter(self)
        painter.setRenderHint(G.QPainter.Antialiasing)
        painter.fillRect(self.rect(), G.QColor("#f4f7f8"))
        fill = G.QLinearGradient(x-width*scale/2, 0, x+width*scale/2, 0)
        for stop, color in ((0, "#83a2ab"), (.28, "#e8f1f4"), (.6, "#b8cdd3"), (1, "#76939d")):
            fill.setColorAt(stop, G.QColor(color))
        painter.setPen(G.QPen(G.QColor("#47626b"), .9))
        painter.setBrush(G.QBrush(fill))
        for length, lower, upper in self.segments:
            top = base - length * scale
            a, b = lower * scale / 2, upper * scale / 2
            painter.drawPolygon(G.QPolygonF([C.QPointF(x-a, base), C.QPointF(x-b, top),
                                             C.QPointF(x+b, top), C.QPointF(x+a, base)]))
            base = top
        painter.setPen(G.QPen(G.QColor("#087760"), 1, Qt.DashLine))
        painter.drawLine(C.QPointF(x, 2), C.QPointF(x, self.height()-22))
        painter.setPen(G.QColor("#3d565d"))
        painter.drawText(0, self.height()-21, self.width(), 20, Qt.AlignCenter,
                         f"Ø{width:g} max  ·  H {height:g} mm")
        painter.end()


class CutterDialog(WorkspaceDialog):
    def __init__(self, study, index, parent=None):
        from .simulation import title

        super().__init__(parent)
        if type(index) is not int or not 0 <= index < len(study.choices):
            raise ValueError("Choose a feature from the current study.")
        choice = self._choice = study.choices[index]
        library = study.library
        self.cutters = library.rows
        evidence = _evidence(choice, self.cutters)
        self.tie_guids = frozenset(evidence["tie_guids"])
        self.preview_tie_guids = frozenset(preview_tie_guids(choice, self.cutters))
        self.selected = choice.tool
        self.preview = choice.preview
        options = None
        if choice.pocket and choice.partial:
            try:
                options = pocket_options(study, index)
            except ValueError:
                pass  # Keep the original inspection available if the option evidence disagrees.
        self._pocket_groups = ({id(cutter): group for group in options.groups for cutter in group.records}
                               if options else {})
        self._option_rows = frozenset(
            row for row, cutter in enumerate(self.cutters)
            if (group := self._pocket_groups.get(id(cutter))) is not None and group.contained_by is None
        ) if options else frozenset()

        self.setWindowTitle("Cutter comparison")
        self.resize(930, 620)
        layout = box(self, margins=(20, 16, 20, 16), spacing=8)
        heading = title(choice)
        if not choice.hole.reason:
            heading += f"   ·   {choice.hole.depth:g} mm deep"
        row = box(horizontal=True, spacing=12)
        row.addWidget(label("TOOLING   /", "eyebrow"))
        row.addWidget(label(heading, "big", True), 1)
        self._record_count = label(f"{len(self.cutters)} records", "badge")
        row.addWidget(self._record_count)
        layout.addLayout(row)

        if self.selected:
            outcome = f'Full coverage · Selected {evidence["selected_guid"]}'
        elif self.preview:
            outcome = f'Partial coverage · Preview {evidence["preview_guid"]}'
        else:
            outcome = "Unassessed geometry" if choice.hole.reason else "No coverage"
        if self.selected:
            count = len(self.tie_guids)
            outcome += "   ·   " + ("1 at top diameter" if count == 1 else f"{count} tied for top diameter")
        elif self.preview and len(self.preview_tie_guids) > 1:
            tied_rows = sorted(cutter.row for cutter in self.cutters
                               if cutter.guid in self.preview_tie_guids and cutter != self.preview)
            listed = ", ".join(map(str, tied_rows[:8]))
            if len(tied_rows) > 8:
                listed += f" and {len(tied_rows) - 8} more in the table"
            outcome += (f"   ·   {len(self.preview_tie_guids)} tied for preview volume\n"
                        f"Assigned row {self.preview.row} · Also tied rows {listed}")
        elif self.preview:
            outcome += f"   ·   Assigned row {self.preview.row}"
        if choice.disk and choice.disk.holder_issue:
            outcome += f"\nMotion unavailable for this assignment. {choice.disk.holder_issue}"
        coverage = evidence["coverage"].rstrip(".")
        verb = "record covers" if len(self.cutters) == 1 else "records cover"
        counts = f"{choice.candidates} of {len(self.cutters)} {verb} the nominal shape."
        if choice.hole.kind == "Through slot":
            counts = f"{choice.candidates} of {len(self.cutters)} records eligible for selection."
        offset = choice.slot_offset_mm
        if offset is not None:
            coverage = f"Offset sweep · Maximum center offset {offset:g} mm"
        self.summary = label(
            f"{outcome}\n{coverage}. {counts}",
            "result" if self.selected else "warning", True)
        self.summary.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.summary)
        ranking = ("The largest modeled local volume removed wins. Exact ties use the lowest normalized Fusion ID."
                   if choice.partial else
                   "Full coverage uses the largest eligible diameter, then the lowest Fusion ID among ties.")
        if choice.hole.kind == "Through slot":
            ranking = "Eligible straight sweeps take priority. " + ranking
        layout.addWidget(label(ranking, "muted", True))

        sources = label(
            f"Fusion library   {library.name}\nSHA-256   {library.sha256}   ·   STEP {study.source_key[5:17]}",
            "muted", True)
        sources.setTextInteractionFlags(Qt.TextSelectableByMouse)
        sources.setToolTip(escape(study.source_key))
        layout.addWidget(sources)
        layout.addWidget(rule())

        self.pocket_counts = self.pocket_filter = None
        if options is not None:
            distinct = len(options.groups)
            option_count = sum(group.contained_by is None for group in options.groups)
            envelopes = "envelope" if distinct == 1 else "envelopes"
            option = "option" if option_count == 1 else "options"
            records = "record has" if options.total_records == 1 else "records have"
            self.pocket_counts = label(
                f"{options.modeled_records} of {options.total_records} {records} a modeled envelope"
                f" · {distinct} distinct {envelopes} · {option_count} depth and corner {option}", "muted", True)
            self.pocket_counts.setAccessibleName("Pocket option counts")
            self.pocket_filter = W.QCheckBox("Depth and corner options only")
            self.pocket_filter.setAccessibleName(self.pocket_filter.text())
            self.pocket_filter.setFocusPolicy(Qt.StrongFocus)
            option_bar = box(horizontal=True, spacing=12)
            option_bar.addWidget(self.pocket_counts, 1)
            option_bar.addWidget(self.pocket_filter)
            layout.addLayout(option_bar)

        split = W.QSplitter(Qt.Vertical)
        split.setChildrenCollapsible(False)
        table = self.table = W.QTableWidget(len(self.cutters), 4)
        table.setAccessibleName("Fusion library comparison")
        table.setHorizontalHeaderLabels(["Cutter record", "Ø (mm)", "Flute (mm)", "Geometry result"])
        table.setSelectionBehavior(W.QAbstractItemView.SelectRows)
        table.setSelectionMode(W.QAbstractItemView.SingleSelection)
        table.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
        table.setTabKeyNavigation(False)
        table.setWordWrap(False)
        table.setShowGrid(False)
        table.setStyleSheet("QTableWidget {alternate-background-color:#f7f9fa; selection-background-color:#dfebff;"
                            "selection-color:#124c43; outline:0;} QTableWidget:focus {border-color:#32977f;}")
        table.setAlternatingRowColors(True)
        table.verticalHeader().hide()
        table.verticalHeader().setDefaultSectionSize(28)
        header = table.horizontalHeader()
        header.setSectionResizeMode(0, W.QHeaderView.Stretch)
        header.setSectionResizeMode(1, W.QHeaderView.ResizeToContents)
        header.setSectionResizeMode(2, W.QHeaderView.ResizeToContents)
        header.setSectionResizeMode(3, W.QHeaderView.Stretch)

        self.statuses = []
        initial = 0
        for row, (cutter, info) in enumerate(zip(self.cutters, evidence["rows"], strict=True)):
            status = self._status(cutter, info["reason"], choice.pocket)
            self.statuses.append(status)
            values = (f"{cutter.row}   {cutter.label}", _dimension(cutter.diameter),
                      _dimension(cutter.flute), status)
            for column, value in enumerate(values):
                item = W.QTableWidgetItem(value)
                if cutter == choice.disk:
                    font = item.font()
                    font.setBold(True)
                    item.setFont(font)
                if column == 0:
                    item.setData(Qt.UserRole, cutter.guid)
                    item.setToolTip(escape(f"{cutter.label} · {cutter.guid}"))
                elif column in (1, 2):
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                else:
                    item.setToolTip(escape(status))
                table.setItem(row, column, item)
            if cutter == choice.disk:
                initial = row

        detail_panel = W.QWidget()
        detail_layout = box(detail_panel, spacing=5)
        detail_layout.addWidget(label("Browsed record and embedded holder", "heading"))
        self.detail = W.QPlainTextEdit()
        self.detail.setAccessibleName("Selected cutter record and embedded holder")
        self.detail.setReadOnly(True)
        self.detail.setTabChangesFocus(True)
        self.detail.setMinimumHeight(90)
        self.detail.setStyleSheet("border: 1px solid #dae2e4; border-radius: 5px; padding: 4px; color: #2b3e46;")
        profile_row = box(horizontal=True, spacing=12)
        self.profile = HolderProfile()
        profile_row.addWidget(self.detail, 3)
        profile_row.addWidget(self.profile, 1)
        detail_layout.addLayout(profile_row, 1)
        split.addWidget(table)
        split.addWidget(detail_panel)
        split.setSizes([190, 160])
        layout.addWidget(split, 1)

        footer = box(horizontal=True, spacing=15)
        note = "Browsing preserves the automatic choice. Nominal coverage does not establish clearance."
        if choice.disk and not choice.disk.holder_issue:
            note += (" Motion assesses a separate illustrative translation." if offset is not None else
                     " Use Motion for holder and fixture checks.")
        footer.addWidget(label(note, "muted", True), 1)
        done = action("Done", self.accept, "main")
        footer.addWidget(done)
        layout.addLayout(footer)
        if self.pocket_filter is not None:
            self.setTabOrder(table, self.pocket_filter)
            self.setTabOrder(self.pocket_filter, self.detail)
            self.pocket_filter.toggled.connect(self._filter_options)
        else:
            self.setTabOrder(table, self.detail)
        self.setTabOrder(self.detail, done)
        table.currentCellChanged.connect(self._show_record)
        if self.cutters:
            table.setCurrentCell(initial, 0)
            table.scrollToItem(table.item(initial, 0))
        else:
            self.detail.setPlainText("The library has no cutter records.")
        table.setFocus()

    def _filter_options(self, options_only):
        table = self.table
        current = table.currentRow()
        table.setUpdatesEnabled(False)
        try:
            for row in range(table.rowCount()):
                table.setRowHidden(row, options_only and row not in self._option_rows)
            if options_only and current not in self._option_rows:
                current = min(self._option_rows)
            if table.currentRow() != current:
                table.setCurrentCell(current, 0)
            # Restoring all rows can move the current record by a hundred
            # rows in one turn. Rebuild the scroll range before revealing it.
            table.doItemsLayout()
            table.scrollToItem(table.item(current, 0), W.QAbstractItemView.PositionAtCenter)
        finally:
            table.setUpdatesEnabled(True)
        total = table.rowCount()
        self._record_count.setText(f"{len(self._option_rows)} of {total} records shown"
                                   if options_only else f"{total} records")
        # The count can grow while a keyboard toggle still owns focus.
        # Give the full text its space before the next table interaction.
        self._record_count.setMinimumWidth(self._record_count.sizeHint().width())
        self.layout().activate()

    def _status(self, cutter, reason, pocket):
        if cutter == self.selected:
            return "Selected"
        if cutter == self.preview:
            return f"Partial · Assigned · {reason}"
        if cutter.guid in self.preview_tie_guids and reason:
            return f"Partial tie · {reason}"
        if reason:
            return reason
        if cutter.guid in self.tie_guids:
            return f"Tied · {cutter.guid}"
        return "Eligible" if pocket else "Smaller disk"

    def _show_record(self, row, *_):
        if row < 0:
            self.profile.hide()
            self.detail.clear()
            return
        cutter = self.cutters[row]
        self.profile.bind(cutter)
        lines = [f"Row {cutter.row} · {cutter.label}"]
        identity = [
            f"Fusion ID   {cutter.guid or 'Unavailable'}",
            f"Geometry result   {self.statuses[row]}   ·   Source unit   {cutter.unit or 'Unavailable'}",
        ]
        group = self._pocket_groups.get(id(cutter))
        if group is not None:
            witness = group.contained_by
            envelope = (f"Contained by row {witness.row}, which models at least as deep with no larger corners"
                        if witness is not None else "Depth and corner option")
            if len(group.records) > 1:
                envelope += f"   ·   {len(group.records)} records share this envelope"
            residual = group.residual
            comparison = compare_pocket_record(self._choice, group)
            corner = f"Modeled corner radius   {_pocket_amount(residual.radius_mm, 'mm')}"
            if comparison is not None:
                lines.append(
                    f"Measured target   Depth {_pocket_amount(comparison.target_depth_mm, 'mm')}   ·   "
                    f"Corner radius {_pocket_amount(comparison.target_corner_radius_mm, 'mm')}"
                )
                corner += f"   ·   Corner radius gap   {_pocket_amount(comparison.corner_radius_gap_mm, 'mm')}"
            lines.extend((
                f"Modeled depth   {_pocket_amount(residual.reach_mm, 'mm')}   ·   "
                f"Depth gap   {_pocket_amount(residual.depth_gap_mm, 'mm')}",
                corner,
                f"Material below modeled depth   {_pocket_amount(residual.depth_mm3, 'mm³')}   ·   "
                f"Corners in modeled layers   {_pocket_amount(residual.corners_mm3, 'mm³')}",
            ))
            if comparison is not None and self.preview is not None and cutter != self.preview:
                preview = self.preview.row
                if comparison.same_envelope:
                    lines.insert(1, f"Same modeled envelope as preview row {preview} · 0 mm³ change")
                else:
                    lines.insert(1, f"Remaining vs preview row {preview} (browsed minus preview)"
                                    f"   ·   Total {_pocket_change(comparison.remaining_delta_mm3)}")
                    contributions = (f"Change below layers {_pocket_change(comparison.depth_delta_mm3)}   ·   "
                                     f"Change in corners {_pocket_change(comparison.corners_delta_mm3)}")
                    if (comparison.depth_delta_mm3 > 0 and comparison.corners_delta_mm3 < 0
                            and residual.radius_mm == self._choice.limit_radius):
                        contributions += "   ·   Same radius, fewer modeled layers."
                    lines.insert(2, contributions)
            lines.append(envelope)
        lines.extend(identity)
        lines.append(f"Embedded holder   {cutter.holder_name or 'Unavailable'}")
        if cutter.holder_issue:
            lines.append(cutter.holder_issue)
            if cutter == (self.selected or self.preview):
                lines.append("Motion unavailable for this cutter.")
        if cutter.segments:
            lines.append("Segments from the lower holder face (mm)")
            lines.extend(
                f"{number}.  Height {height:g} mm   ·   Lower Ø {lower:g} mm   ·   Upper Ø {upper:g} mm"
                for number, (height, lower, upper) in enumerate(cutter.segments, 1)
            )
        self.detail.setPlainText("\n".join(lines))

"""Inspect an automatic study without changing its selection or playback."""
from html import escape

from qcam_core import cutter_usage, regions, stepped_profiles
from qcam_core.review_counts import cam as cam_counts
from qcam_core.study_report import status_of, volume_text
from .cam_profile_evidence import CompoundPanel, counterbore_index, index_compounds
from .cutter_panel import gap_description
from .region_panel import _entries as region_entries, match_entry, summary
from .qt_compat import Qt, QtCore as C, QtGui as G, QtWidgets as W, QShortcut
from .setup_widgets import action, box, label, WorkspaceDialog
from .studio import decorate, icon


def _tooltip(value):
    # Render an exported label as text, including quotes, inch marks and ampersands.
    safe = escape(value, quote=False)
    return value if safe == value else f"<span>{safe}</span>"


def _geometry(choice):
    h = choice.hole
    if h.reason:
        return "Unknown"
    if choice.pocket or choice.slot:
        return f"{h.diameter + h.span:g} × {h.diameter:g}" if choice.slot else f"{h.length:g} × {h.width:g}"
    return f"Ø{h.diameter:g}"


def _status(choice):
    return status_of(choice).capitalize()


def _explanation(choice):
    if choice.reason or choice.hole.reason:
        return choice.reason or choice.hole.reason
    if choice.pocket:
        return "Full pocket layers"
    if choice.slot:
        return "Offset sweep" if choice.slot_offset_mm is not None else "Straight sweep"
    return "Circular sweep" if choice.sweep else "Centered disk"


def _vector(values):
    return "   ".join("0" if abs(v) < 1e-12 else f"{v:.6g}" for v in values)


def _entry(index, choice):
    h, disk = choice.hole, choice.disk
    status = _status(choice)
    columns = (str(index + 1), h.kind, _geometry(choice),
               "—" if h.reason else f"{h.depth:g} mm", status,
               f"{disk.row}  ·  Ø{disk.diameter:g}" if disk else "—",
               volume_text(choice.residual), _explanation(choice))
    search = [*columns, h.key, *(f"F{i+1}" for i in h.faces)]
    if not h.reason:
        search.append(_vector(h.center))
    if disk:
        search.extend((disk.label, disk.guid, f"row {disk.row}"))
    if status != "Full":
        search.append("needs review")
    if status == "Unresolved":
        search.append("no match")
    return columns, " ".join(search).casefold()


def _details(choice, *, compound=False):
    h, disk = choice.hole, choice.disk
    lines = ["Local result only"] if compound else []
    if h.reason:
        lines.append(f"{_explanation(choice)}\nDimensions and volume are unassessed. No cutter assigned.")
        return "\n".join(lines)
    lines.extend((f"Center XYZ (mm)    {_vector(h.center)}        Axis    {_vector(h.axis)}",
                  f"Nominal   {volume_text(choice.volume)} mm³     ·     "
                  f"Remaining   {volume_text(choice.residual)} mm³     ·     {_explanation(choice)}"))
    split = choice.pocket_residual
    if split:
        lines.append(f"Depth gap   {split.depth_gap_mm:g} mm   ·   {volume_text(split.depth_mm3)} mm³ below reach"
                     f"     ·     {volume_text(split.corners_mm3)} mm³ in the four corners")
    if disk:
        assignment = "Partial preview" if choice.partial else "Selected"
        ties = choice.preview_ties if choice.partial else choice.ties
        lines.append(f"{assignment}   ·   Row {disk.row}   ·   Ø{disk.diameter:g} mm   ·   "
                     f"{disk.flute:g} mm flute   ·   {disk.label}")
        lines.append(f"Fusion ID   {disk.guid}" + (f"     ·     {ties} tied" if ties > 1 else ""))
        if (offset := choice.slot_offset_mm) is not None:
            holder = "Holder available" if disk.segments and not disk.holder_issue else "No usable holder"
            lines.append(f"Maximum center offset   {offset:g} mm     ·     {holder}")
    return "\n".join(lines)


def _study_table(name, headings, widths, stretch):
    table = W.QTableWidget(0, len(headings))
    table.setAccessibleName(name)
    table.setHorizontalHeaderLabels(headings)
    table.setSelectionBehavior(W.QAbstractItemView.SelectRows)
    table.setSelectionMode(W.QAbstractItemView.SingleSelection)
    table.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
    table.setTabKeyNavigation(False)
    table.setWordWrap(False)
    table.setShowGrid(False)
    table.setAlternatingRowColors(True)
    table.setStyleSheet("QTableWidget{selection-background-color:#e2edff;selection-color:#123b82}"
                        "QTableWidget::item{padding:0 4px}"
                        "QTableWidget:focus{border:1px solid #215cd6}")
    table.verticalHeader().hide()
    table.verticalHeader().setDefaultSectionSize(28)
    for column, width in widths.items():
        table.setColumnWidth(column, width)
    table.horizontalHeader().setSectionResizeMode(stretch, W.QHeaderView.Stretch)
    return table


def _group_counts(group):
    full = sum(member.status == "full" for member in group.members)
    return full, len(group.members) - full


def _holder_present(cutter):
    return bool(cutter.segments and not cutter.holder_issue)


class FeatureBrowser(WorkspaceDialog):
    """Return a study index only after confirmation. The caller validates the study."""

    def __init__(self, sim, *, study=None, body=None, initial=0):
        super().__init__(sim)
        self.plate=study is not None
        if study is None:
            study = sim.study
            body = sim.source
            initial = sim.current() if study.choices else -1
        self.study = study
        self.body=body
        self._receipt = body.regions if body is not None else None
        self._body_index = body.index if body is not None else None
        self._compounds = index_compounds(body, study)
        self._counterbores = counterbore_index(study)
        self.observations=()
        if body and study.source_key==body.key and study.geometry==body.index.geometry_digest:
            try:
                report=regions.inspect(body)
                if summary(report):
                    self.observations=tuple(region_entries(report,body.mesh))
            except ValueError:
                pass
        self.selection = None
        self._initial = initial if study.choices else -1
        self._entries = tuple(_entry(i, c) for i, c in enumerate(study.choices))
        self._usage = None
        self._ordinary_state = None
        self._drill_group = None
        self._member_indices = ()
        self._stale = False
        self.setWindowTitle("Feature browser")
        self.resize(938, 590)
        layout = box(self, margins=(20, 16, 20, 16), spacing=10)
        heading = box(horizontal=True, spacing=12)
        heading.addWidget(label("CAM   /", "eyebrow"))
        heading.addWidget(label("Feature browser", "big"))
        heading.addStretch()
        counts = cam_counts(study)
        heading.addWidget(label(f"{counts['full']} full", "result" if counts["full"] else "muted"))
        for status in ("partial", "unresolved", "unsupported"):
            if counts[status]:
                heading.addWidget(label(f"{counts[status]} {status}", "warning"))
        self.count = label("", "badge")
        heading.addWidget(self.count)
        self.geometry_button = decorate(action("Geometry",self._geometry,"line",
            "Inspect all profiles and floors on this STEP"),"cut")
        self.geometry_button.setVisible(bool(self.observations))
        heading.addWidget(self.geometry_button)
        layout.addLayout(heading)
        source = label("", "muted")
        name = source.fontMetrics().elidedText(study.library.name, Qt.ElideMiddle, 290)
        source.setText(f"{name}   ·   STEP {study.source_key.removeprefix('step:')[:12]}"
                       f"   ·   {study.other_faces} unclassified faces")
        source.setToolTip(escape(f"{study.library.name}\n{study.library.sha256}\n{study.source_key}"))
        source.setAccessibleDescription(f"{study.library.name}, SHA-256 {study.library.sha256}")
        layout.addWidget(source)

        self._group_notice = label("", "warning", True)
        self._group_notice.hide()
        layout.addWidget(self._group_notice)
        toolbar = box(horizontal=True, spacing=8)
        self.filters = W.QWidget()
        controls = box(self.filters, horizontal=True, spacing=8)
        self.query = W.QLineEdit()
        self.query.setAccessibleName("Search study features")
        self.query.setPlaceholderText("Find #12, F32, row 6, a cutter or reason")
        self.query.setMaxLength(128)
        self.query.setClearButtonEnabled(True)
        self.query.addAction(icon("search"), W.QLineEdit.LeadingPosition)
        controls.addWidget(self.query, 1)
        self.kind = W.QComboBox()
        self.kind.setAccessibleName("Filter by feature type")
        self.kind.addItem("All types")
        self.kind.addItems(sorted({c.hole.kind for c in study.choices}))
        self.kind.setMaximumWidth(175)
        controls.addWidget(self.kind)
        self.coverage = W.QComboBox()
        self.coverage.setAccessibleName("Filter by nominal coverage")
        self.coverage.addItems(["All coverage", "Full", "Needs review", "Partial", "Unresolved", "Unsupported"])
        self.coverage.setToolTip("Needs review includes partial previews, unresolved tool matches and unsupported geometry.")
        controls.addWidget(self.coverage)
        controls.addWidget(action("Reset", self._reset, "line"))
        toolbar.addWidget(self.filters, 1)
        self.group_by_cutter = action("Group by cutter", self._toggle_groups, "line")
        self.group_by_cutter.setCheckable(True)
        self.group_by_cutter.setEnabled(body is not None and bool(self._entries))
        toolbar.addWidget(self.group_by_cutter, alignment=Qt.AlignRight)
        layout.addLayout(toolbar)
        self.scope = label("", "muted")
        self.scope.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Preferred)
        self.scope.hide()
        layout.addWidget(self.scope)

        table = self.table = _study_table(
            "Recognized features in study order",
            ["#", "Feature", "Geometry (mm)", "Depth", "Coverage", "Cutter (mm)", "Left (mm³)", "Reason"],
            dict(enumerate((47, 113, 132, 78, 118, 112, 93))), 7)
        table.horizontalHeaderItem(5).setToolTip("Library row and nominal diameter")
        table.horizontalHeaderItem(6).setToolTip("Local volume left at the end of the study")
        layout.addWidget(table, 1)
        self.group_table = _study_table(
            "Cutter record groups",
            ["Row", "Library record or status", "Ø (mm)", "Full", "Partial preview", "No record", "Holder evidence"],
            {0: 58, 2: 80, 3: 58, 4: 128, 5: 98, 6: 148}, 1)
        self.group_table.hide()
        layout.addWidget(self.group_table, 1)

        self.caption = label("", "heading")
        layout.addWidget(self.caption)
        self.detail = W.QPlainTextEdit()
        self.detail.setAccessibleName("Geometry, coverage and cutter evidence")
        self.detail.setReadOnly(True)
        self.detail.setTabChangesFocus(True)
        self.detail.setFixedHeight(110)
        self.detail.setStyleSheet("QPlainTextEdit{background:#f5f8fc; font-size:12px; padding:5px 8px}")
        layout.addWidget(self.detail)
        self.profile_panel = CompoundPanel()
        self.compound = self.profile_panel.detail
        layout.addWidget(self.profile_panel)
        footer = box(horizontal=True, spacing=10)
        footer.addWidget(label("Nominal coverage assumes each opening starts filled. "
                               "Machine clearance is unverified.", "muted", True), 1)
        self.locate=decorate(action("Locate faces",lambda:self._geometry(True),"line"),"cross")
        self.locate.setVisible(bool(self.observations))
        footer.addWidget(self.locate)
        self.back_to_cutters = action("Back to cutters", self._back_to_groups, "line")
        self.back_to_cutters.hide()
        self.back_to_cutters.setEnabled(False)
        footer.addWidget(self.back_to_cutters)
        footer.addWidget(action("Cancel", self.reject, "line"))
        self.show_feature = action("Show feature", self.accept, "main")
        footer.addWidget(self.show_feature)
        self.show_openings = action("Show openings", self._open_group, "main")
        self.show_openings.hide()
        self.show_openings.setEnabled(False)
        footer.addWidget(self.show_openings)
        layout.addLayout(footer)

        self.find = QShortcut(G.QKeySequence("Ctrl+F"), self)
        self.find.activated.connect(self._find)
        self.query.installEventFilter(self)
        table.installEventFilter(self)
        self.group_table.installEventFilter(self)
        self.query.textChanged.connect(self._refresh)
        self.kind.currentIndexChanged.connect(self._refresh)
        self.coverage.currentIndexChanged.connect(self._refresh)
        self.query.returnPressed.connect(self.accept)
        table.currentCellChanged.connect(self._show_detail)
        table.cellDoubleClicked.connect(self._double_click)
        self.group_table.currentCellChanged.connect(self._show_group_detail)
        self.group_table.cellDoubleClicked.connect(self._double_click_group)
        self._refresh()
        table.setFocus()

    def _index(self):
        item = self.table.item(self.table.currentRow(), 0)
        index = item.data(Qt.UserRole) if item is not None else None
        return index if type(index) is int and 0 <= index < len(self._entries) else None

    @property
    def _showing_groups(self):
        return self._ordinary_state is not None and self._drill_group is None

    def _set_mode_widgets(self):
        groups = self._showing_groups
        drilled = self._drill_group is not None
        self.filters.setVisible(not groups)
        self.scope.setVisible(drilled)
        self.table.setVisible(not groups)
        self.group_table.setVisible(groups)
        self.locate.setVisible(not groups and bool(self.observations))
        self.show_feature.setVisible(not groups)
        self.show_feature.setEnabled(False)
        self.show_openings.setVisible(groups)
        self.show_openings.setEnabled(False)
        self.back_to_cutters.setVisible(drilled)
        self.back_to_cutters.setEnabled(drilled)
        self.find.setEnabled(not groups)

    def _toggle_groups(self):
        if not self.isVisible() or not self.group_by_cutter.isEnabled():
            return
        if not self._require_current():
            self.group_by_cutter.setChecked(self._ordinary_state is not None)
            return
        if not self.group_by_cutter.isChecked():
            if self._ordinary_state is not None:
                query, kind, coverage, selected = self._ordinary_state
                self._ordinary_state = None
                self._drill_group = None
                self._member_indices = ()
                self._set_mode_widgets()
                self._set_filters(query, kind, coverage)
                self._refresh(preferred=selected)
                (self.table if selected is not None else self.query).setFocus()
            return
        if self._ordinary_state is not None:
            return
        if self._usage is None:
            try:
                usage = cutter_usage.group_by_cutter(self.study)
                if (usage.source_key != self.study.source_key or usage.geometry != self.study.geometry
                        or usage.library_sha256 != self.study.library.sha256 or not usage.groups):
                    raise ValueError("The cutter groups do not match this study.")
            except ValueError as exc:
                self.group_by_cutter.setChecked(False)
                self.group_by_cutter.setEnabled(False)
                self.group_by_cutter.setToolTip(escape(str(exc)))
                self._group_notice.setText(f"Cutter grouping unavailable. {exc}")
                self._group_notice.show()
                (self.table if self._index() is not None else self.query).setFocus()
                return
            self._usage = usage
            self._populate_groups()

        selected = self._index()
        self._ordinary_state = (self.query.text(), self.kind.currentIndex(), self.coverage.currentIndex(), selected)
        position = next((i for i, group in enumerate(self._usage.groups)
                         if any(member.index == selected for member in group.members)), 0)
        self._set_mode_widgets()
        with C.QSignalBlocker(self.group_table):
            self.group_table.setCurrentCell(position, 0)
        self.group_table.scrollToItem(self.group_table.item(position, 0))
        self._show_group_detail()
        self.group_table.setFocus()

    def _populate_groups(self):
        table = self.group_table
        with C.QSignalBlocker(table):
            table.setRowCount(len(self._usage.groups))
            for position, group in enumerate(self._usage.groups):
                cutter = group.cutter
                if cutter is None:
                    values = ("—", group.key[0].title(), "—", "—", "—", str(len(group.members)), "—")
                else:
                    full, partial = _group_counts(group)
                    values = (str(cutter.row), cutter.label, f"{cutter.diameter:g}", str(full),
                              str(partial), "—", "Profile present" if _holder_present(cutter) else "Unavailable")
                for column, value in enumerate(values):
                    item = W.QTableWidgetItem(value)
                    item.setData(Qt.AccessibleTextRole, value)
                    item.setToolTip(_tooltip(value))
                    if column == 0:
                        item.setData(Qt.UserRole, position)
                    if column in (0, 2, 3, 4, 5):
                        item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                    table.setItem(position, column, item)

    def _selected_group(self):
        item = self.group_table.item(self.group_table.currentRow(), 0)
        position = item.data(Qt.UserRole) if item is not None else None
        if type(position) is int and 0 <= position < len(self._usage.groups):
            return self._usage.groups[position]
        return None

    def _show_group_detail(self, *_):
        if not self._showing_groups or not self._require_current():
            return
        group = self._selected_group()
        self.show_openings.setEnabled(group is not None)
        self.locate.setEnabled(False)
        self.profile_panel.present(None)
        total = len(self._usage.groups)
        self.count.setText(f"{total} {'group' if total == 1 else 'groups'}")
        self.caption.setToolTip("")
        if group is None:
            self.caption.setText("Select a cutter record or status")
            self.detail.clear()
            return
        cutter = group.cutter
        if cutter is None:
            title = group.key[0].title()
            reason = ("No eligible cutter provides a Full result or Partial preview for these openings."
                      if title == "Unresolved" else "The study could not establish supported opening geometry.")
            self.caption.setText(title)
            self.detail.setPlainText(f"{title}   ·   {len(group.members)} without a cutter record\n{reason}")
            return
        full, partial = _group_counts(group)
        full_ties = sum(member.status == "full" and member.tie_count > 1 for member in group.members)
        partial_ties = sum(member.status == "partial" and member.tie_count > 1 for member in group.members)
        segments = len(cutter.segments)
        holder = (f"{cutter.holder_name}   ·   {segments} {'segment' if segments == 1 else 'segments'}"
                  if _holder_present(cutter) else cutter.holder_issue)
        self.caption.setText(f"Library record · Row {cutter.row}")
        self.detail.setPlainText(f"{cutter.label}\nRow {cutter.row}   ·   Ø{cutter.diameter:g} mm"
                                 f"   ·   {cutter.flute:g} mm flute\nFusion ID   {cutter.guid}\n"
                                 f"Full   {full} ({full_ties} with ties)   ·   "
                                 f"Partial preview   {partial} ({partial_ties} with ties)\nHolder   {holder}")

    def _open_group(self):
        if not self.isVisible() or not self._showing_groups or not self._require_current():
            return
        group = self._selected_group()
        if group is None:
            return
        self._drill_group = group
        self._member_indices = tuple(member.index for member in group.members)
        selected = self._ordinary_state[3]
        self._set_mode_widgets()
        self._update_scope()
        self._set_filters()
        self._refresh(preferred=selected if selected in self._member_indices else self._member_indices[0])
        self.table.setFocus()

    def _double_click_group(self, row, column):
        if (self.isVisible() and self._showing_groups and self._require_current()
                and 0 <= row < self.group_table.rowCount()):
            self.group_table.setCurrentCell(row, column)
            self._open_group()

    def _back_to_groups(self):
        if not self.isVisible() or self._drill_group is None or not self._require_current():
            return
        self._drill_group = None
        self._member_indices = ()
        self._set_mode_widgets()
        self._show_group_detail()
        self.group_table.setFocus()

    def _update_scope(self):
        group = self._drill_group
        cutter = group.cutter
        name = f"Row {cutter.row} · {cutter.label}" if cutter else group.key[0].title()
        scope = f"Openings · {name}"
        self.scope.setText(self.scope.fontMetrics().elidedText(scope, Qt.ElideRight, self.width() - 40))
        self.scope.setToolTip(_tooltip(scope))
        self.scope.setAccessibleName(scope)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._drill_group is not None:
            self._update_scope()
        if self.profile_panel.isVisible() and not self._compound_current():
            self._show_detail()

    def showEvent(self, event):
        super().showEvent(event)
        self._show_detail()

    def _find(self):
        if self.isVisible() and not self._showing_groups and self._require_current():
            self.query.setFocus()
            self.query.selectAll()

    def _current(self):
        owner=self.parentWidget()
        if self.body is not None and (self.body.key != self.study.source_key
                                      or self.body.index.geometry_digest != self.study.geometry):
            return False
        if self.plate:
            return (owner._current() and not owner.job and not owner._pending() and
                    owner.history.current.study is self.study and owner.state.body is self.body
                    and owner.canvas.study is self.study)
        return (owner.active and owner.study is self.study and owner.source is self.body
                and self.body is getattr(owner.host.doc, "primary", None)
                and owner.library is self.study.library and not owner.host.job and not owner.host.publication)

    def _require_current(self):
        if self._stale:
            return False
        if self._current():
            return True
        self._stale = True
        for widget in (self.group_by_cutter, self.filters, self.find, self.group_table, self.table,
                       self.geometry_button, self.locate, self.back_to_cutters, self.show_openings, self.show_feature):
            widget.setEnabled(False)
        self.caption.setText("Study changed")
        self.caption.setToolTip("")
        self.detail.setPlainText("Close and reopen the Feature browser on the current study.")
        self.profile_panel.present(None)
        return False

    def _geometry(self,focused=False):
        from .region_panel import RegionDialog
        if (not self.isVisible() or (focused and self._showing_groups)
                or not self._require_current() or not self.observations):
            return
        match = None
        if focused:
            index = self._index()
            if index is None or (self._drill_group is not None and index not in self._member_indices):
                return
            faces = self.study.choices[index].hole.faces
            match = self._compounds.get(index)
            if match is not None:
                if not self._compound_current():
                    self._withhold_compound(index)
                    return
            elif self._ordinary_location(faces) is None:
                return
        try:
            dialog=RegionDialog(self,self.body)
        except ValueError as exc:
            if match is not None:
                self._withhold_compound(index)
            self.count.setText(str(exc))
            return
        try:
            if match is not None:
                if not self._locate_compound(dialog, faces, match):
                    self._withhold_compound(index)
                    return
            elif focused and not dialog.locate(faces):
                self.locate.setEnabled(False)
                return
            dialog.exec()
        finally:
            dialog.deleteLater()
            if self.isVisible():
                self._show_detail()
                caller = self.locate if focused else self.geometry_button
                if caller.isEnabled() and W.QApplication.activeWindow() in (None, self):
                    caller.setFocus(Qt.OtherFocusReason)

    def _compound_current(self):
        owner = self.parentWidget()
        return (self.body is not None and self._current()
                and (self.plate or self.body is getattr(owner.host.doc, "primary", None))
                and self.body.regions == self._receipt
                and self.body.index is self._body_index
                and self.body.key == self.study.source_key
                and self.body.index.geometry_digest == self.study.geometry)

    def _locate_compound(self, dialog, faces, match):
        profile, stage = match
        target = profile.target()
        entries = [i for i, entry in enumerate(dialog.entries)
                   if entry.group == "Openings" and entry.faces == profile.faces and entry.target == target]
        return (self._compound_current() and stepped_profiles.member(dialog.profiles, faces) == match
                and len(entries) == 1 and dialog.locate(faces)
                and dialog.current == entries[0] and dialog.selected == profile.stages[stage].face)

    def _withhold_compound(self, index):
        self._compounds.pop(index, None)
        self._show_detail()

    def _ordinary_location(self, faces):
        match = match_entry(self.observations, faces)
        if match is not None and self.observations[match[0]].group != "Openings":
            return match
        return None

    def _reset(self):
        if not self.isVisible() or self._showing_groups or not self._require_current():
            return
        self._set_filters()
        self._refresh()
        self._find()

    def _set_filters(self, query="", kind=0, coverage=0):
        with C.QSignalBlocker(self.query), C.QSignalBlocker(self.kind), C.QSignalBlocker(self.coverage):
            self.query.setText(query)
            self.kind.setCurrentIndex(kind)
            self.coverage.setCurrentIndex(coverage)

    def _refresh(self, *_, preferred=-1):
        if self._showing_groups or not self._require_current():
            return
        terms, rows = [], set()
        for term in self.query.text().casefold().split():
            if term.isdecimal() and terms and terms[-1] == "row":
                # A row number is a library identity. A digit elsewhere in the
                # description, feature coordinates or GUID is not a match.
                terms.pop()
                rows.add(int(term))
            else:
                terms.append(term)
        kind = self.kind.currentText() if self.kind.currentIndex() else ""
        coverage = self.coverage.currentText() if self.coverage.currentIndex() else ""
        drilled = self._drill_group is not None
        indices = self._member_indices if drilled else range(len(self._entries))
        matches = []
        for index in indices:
            values, search = self._entries[index]
            if rows:
                disk = self.study.choices[index].disk
                if disk is None or rows != {disk.row}:
                    continue
            if kind and values[1] != kind:
                continue
            if coverage and not (values[4] != "Full" if coverage == "Needs review" else values[4] == coverage):
                continue
            if drilled and values[4] == "Partial":
                search += " preview"
            if all((term == "#" + values[0] if term.startswith("#") else
                    int(term[1:])-1 in self.study.choices[index].hole.faces
                    if term.startswith("f") and term[1:].isdecimal() else term in search) for term in terms):
                matches.append(index)

        table = self.table
        previous = self._index() if preferred == -1 else preferred
        fallback = self._member_indices[0] if drilled else self._initial
        target = previous if previous in matches else fallback
        active = matches.index(target) if target in matches else 0
        table.setUpdatesEnabled(False)
        try:
            with C.QSignalBlocker(table):
                table.setRowCount(len(matches))
                for row, index in enumerate(matches):
                    values, _ = self._entries[index]
                    if drilled and values[4] == "Partial":
                        values = (*values[:4], "Partial preview", *values[5:])
                    old = table.item(row, 0)
                    if old is not None and old.data(Qt.UserRole) == index and table.item(row, 4).text() == values[4]:
                        continue
                    for column, text in enumerate(values):
                        item = W.QTableWidgetItem(text)
                        item.setToolTip(_tooltip(text))
                        if column == 0:
                            item.setData(Qt.UserRole, index)
                        elif column == 4:
                            item.setForeground(G.QColor("#006b66" if text == "Full" else "#904908"))
                        if column in (0, 3, 6):
                            item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                        table.setItem(row, column, item)
                if matches:
                    table.setCurrentCell(active, 0)
                    table.scrollToItem(table.item(active, 0), W.QAbstractItemView.PositionAtCenter)
        finally:
            table.setUpdatesEnabled(True)
        self.count.setText(f"{len(matches)} of {len(indices)} shown")
        self._show_detail()

    def _show_detail(self, *_):
        if self._showing_groups or not self._require_current():
            return
        index = self._index()
        self.show_feature.setEnabled(index is not None)
        self.locate.setEnabled(False)
        self.locate.setText("Locate faces")
        self.locate.setToolTip("Select one feature with a unique geometry observation.")
        compound = self._compounds.get(index) if self._compound_current() else None
        assessment = self._counterbores.get(compound[0]) if compound is not None else None
        self.profile_panel.present(compound, assessment=assessment)
        if index is None:
            self.locate.setAccessibleName(self.locate.toolTip())
            self.caption.setText("No matching features" if self._entries else "No recognized features")
            self.caption.setToolTip("")
            self.detail.setPlainText("Clear the search or reset the filters." if self._entries else
                                     "This study has no recognized openings to browse.")
            return
        choice = self.study.choices[index]
        ordinary = self._ordinary_location(choice.hole.faces)
        if compound is not None or ordinary is not None:
            face = choice.hole.faces[0] if compound is not None else ordinary[1]
            name = f"Locate F{face+1}" if face is not None else "Locate feature"
            self.locate.setText(name)
            self.locate.setEnabled(True)
            self.locate.setToolTip(name+" in this STEP geometry report")
        self.locate.setAccessibleName(self.locate.toolTip())
        faces="   ".join(f"F{face+1}" for face in choice.hole.faces)
        status = self.table.item(self.table.currentRow(), 4).text()
        text=f"#{index+1}    {choice.hole.kind}    ·    {status}    ·    {faces}"
        self.caption.setText(self.caption.fontMetrics().elidedText(text,Qt.ElideRight,830))
        self.caption.setToolTip(escape(text + "\nSource key   " + choice.hole.key))
        details = _details(choice, compound=compound is not None)
        gap = gap_description(self.study, index)
        self.detail.setPlainText(details + ("\n" + gap if gap else ""))

    def _double_click(self, row, column):
        if (self.isVisible() and not self._showing_groups and self._require_current()
                and 0 <= row < self.table.rowCount()):
            self.table.setCurrentCell(row, column)
            self.accept()

    def accept(self):
        if not self.isVisible() or self._showing_groups or not self._require_current():
            return
        if self.profile_panel.isVisible() and not self._compound_current():
            self._show_detail()
        selected = self._index()
        if selected is not None and (self._drill_group is None or selected in self._member_indices):
            self.selection = selected
            super().accept()

    def eventFilter(self, obj, event):
        if event.type() == C.QEvent.KeyPress and event.modifiers() in (Qt.NoModifier, Qt.KeypadModifier):
            if obj is self.query and event.key() in (Qt.Key_Up, Qt.Key_Down):
                if self.query.isVisible() and self._require_current():
                    self.table.setFocus()
                return True
            if obj in (self.table, self.group_table) and event.key() in (Qt.Key_Return, Qt.Key_Enter):
                # The first Return can move focus into the openings table.
                # Holding it must not immediately accept that first opening.
                if event.isAutoRepeat():
                    return True
                if obj is self.group_table:
                    self._open_group()
                else:
                    self.accept()
                return True
        return super().eventFilter(obj, event)

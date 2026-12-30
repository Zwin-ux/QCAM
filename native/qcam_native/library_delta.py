"""Review Fusion exports against the active study before a deliberate switch."""
from dataclasses import dataclass, replace
from html import escape
from pathlib import Path
from threading import Event, Thread

from shiboken6 import isValid

from qcam_core.cutter_library import load_cutters
from qcam_core.library_delta import MAX_ALTERNATIVES, compare, pocket_breakdown
from qcam_core.simulation import Study, simulate_against
from qcam_core.study_report import volume_text
from . import picker
from .cam_profile_evidence import CompoundPanel, counterbore_index, index_compounds
from .cutter_panel import CutterDialog, gap_description
from .design import PLATE, RESULT, WARNING
from .qt_compat import Qt, QtCore as C, QtGui as G, QtWidgets as W
from .setup_widgets import action, box, label, rule, WorkspaceDialog
from .studio import decorate


@dataclass(frozen=True)
class _Alternative:
    path: Path
    study: Study
    result: dict


def _change(row):
    a, b = row["library"], row["against"]
    if a["status"] != b["status"]:
        if a["status"] == "full":
            return "Lost full coverage"
        if b["status"] == "full":
            return "Gained full coverage"
        return "Coverage changed"
    delta = row["remaining_delta_mm3"]
    if delta:
        return "More material left" if delta > 0 else "Less material left"
    fields = row["changes"]
    if any(key in fields for key in ("tool_guid", "diameter_mm", "flute_mm")):
        return "Different cutter"
    if any(key.startswith("holder") for key in fields):
        return "Holder changed"
    if "ties" in fields:
        return "Tie count changed"
    return "Record changed" if fields else "Unchanged"


def _detail(side):
    remaining = side["remaining_mm3"]
    volume = f"{volume_text(remaining)} mm³ left" if remaining is not None else "Remaining volume unknown"
    text = f'{side["status"].capitalize()}   ·   {volume}'
    if side["tool_guid"]:
        holder = "Holder available" if side["holder_available"] else "No usable holder"
        text += (f'   ·   Row {side["row"]}   ·   Ø{side["diameter_mm"]:g} mm'
                 f'   ·   Flute {side["flute_mm"]:g} mm')
        if (sweep := side.get("slot_sweep")) is not None:
            text += (f'   ·   Offset sweep ({sweep["center_offset_mm"]:g} mm max center offset)'
                     if sweep["mode"] == "offset" else "   ·   Straight sweep")
        text += f"   ·   {holder}"
        if side["ties"] > 1:
            text += f'   ·   {side["ties"]} tied'
    return text


_BELOW_DEPTH = "Below modeled depth"
_CORNERS = "Corners in modeled layers"
_UNASSESSED = "Unassessed"


def _pocket_at(active, candidate, index, is_current):
    if index is None or not is_current():
        return None
    try:
        return pocket_breakdown(active, candidate, index)
    except ValueError:
        return None


def _component_delta(value):
    if value is None:
        return _UNASSESSED
    if value == 0:
        return "0 mm³"
    if abs(value) < .0005:
        direction = "less" if value < 0 else "more"
        return f"<0.001 mm³ {direction}"
    return f"{value:+,.3f} mm³"


class _PocketPanel(W.QWidget):
    """Read two independent nominal local end envelopes at one occurrence."""

    _fields = (
        (_BELOW_DEPTH, "depth_mm3", "depth_delta_mm3"),
        (_CORNERS, "corners_mm3", "corners_delta_mm3"),
        ("Modeled depth", "reach_mm", None),
        ("Depth gap", "depth_gap_mm", None),
        ("Modeled corner radius", "radius_mm", None),
    )
    _columns = ("A", "B", "B minus A")
    _scope = ("Below modeled depth counts the full pocket footprint through the depth gap. "
              "Corner wedges span only the modeled layers. More modeled layers can leave a larger corner volume.")

    def __init__(self):
        super().__init__()
        self.setAccessibleName("Pocket material remaining")
        self.setToolTip(self._scope)
        grid = W.QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(2)
        grid.setColumnStretch(0, 3)
        heading = box(horizontal=True, spacing=10)
        heading.addWidget(label(self.accessibleName(), "heading"))
        heading.addWidget(label("Nominal local end envelopes", "muted"))
        heading.addStretch()
        grid.addLayout(heading, 0, 0)
        for column, caption in enumerate(self._columns, 1):
            field = label(caption, "muted")
            field.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            grid.addWidget(field, 0, column)
            grid.setColumnStretch(column, 1)
        self._values = []
        for row, (caption, _, delta_attr) in enumerate(self._fields, 1):
            style = "" if delta_attr else "muted"
            columns = self._columns if delta_attr else self._columns[:2]
            grid.addWidget(label(caption, style), row, 0)
            fields = []
            for column, side in enumerate(columns, 1):
                field = label("", style)
                field.setAccessibleName(f"{caption}, {side}")
                field.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
                grid.addWidget(field, row, column)
                fields.append(field)
            self._values.append(fields)
        self.hide()

    def present(self, breakdown):
        if breakdown is None or (breakdown.a is None and breakdown.b is None):
            for fields in self._values:
                for field in fields:
                    field.clear()
                    field.setAccessibleDescription("")
            self.setAccessibleDescription("")
            self.hide()
            return
        for (_, value_attr, delta_attr), fields in zip(self._fields, self._values):
            values = []
            for side in (breakdown.a, breakdown.b):
                if side is None:
                    values.append(_UNASSESSED)
                else:
                    value = getattr(side, value_attr)
                    values.append(f"{volume_text(value)} mm³" if delta_attr else f"{value:g} mm")
            if delta_attr:
                values.append(_component_delta(getattr(breakdown, delta_attr)))
            for field, value in zip(fields, values):
                field.setText(value)
                field.setAccessibleDescription(value)
        self.setAccessibleDescription(f"Nominal local end envelopes. {self._scope}")
        self.show()


def _tip(*lines):
    return "<qt>" + "<br>".join(escape(line) for line in lines) + "</qt>"


def _source_label(result):
    source = result["sources_sha256"]["part"]
    filename = label(f"STEP   {source[:12]}", "muted")
    filename.setToolTip(source)
    filename.setAccessibleName(f"STEP SHA-256 {source}")
    return filename


def _holders(result, side):
    return sum(row[side]["status"] == "full" and bool(row[side]["holder_available"])
               for row in result["features"])


def _library_line(code, library, counts):
    line = box(horizontal=True)
    slot = label(code, "heading")
    slot.setMinimumWidth(88)
    line.addWidget(slot)
    name = label()
    name.setText(name.fontMetrics().elidedText(library.name, Qt.ElideMiddle, 225))
    name.setToolTip(_tip(library.name, library.sha256))
    name.setAccessibleName(f"{code} {library.name}, SHA-256 {library.sha256}")
    line.addWidget(name)
    line.addWidget(label(library.sha256[:12], "muted"))
    line.addStretch()
    line.addWidget(label("   ·   ".join(f"{n} {status}" for status, n in counts.items())))
    return line


def _table(columns, name, stretch):
    tree = W.QTreeWidget()
    tree.setAccessibleName(name)
    tree.setHeaderLabels(columns)
    tree.setRootIsDecorated(False)
    tree.setUniformRowHeights(True)
    tree.setTextElideMode(Qt.ElideMiddle)
    tree.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    tree.setMinimumHeight(105)
    header = tree.header()
    header.setStretchLastSection(False)
    header.setSectionResizeMode(W.QHeaderView.ResizeToContents)
    for column in stretch:
        header.setSectionResizeMode(column, W.QHeaderView.Stretch)
    return tree


def _activate_with(tree, button):
    tree.itemDoubleClicked.connect(lambda *_: button.click())
    for key in ("Return", "Enter"):
        shortcut = G.QShortcut(G.QKeySequence(key), tree)
        shortcut.setContext(Qt.WidgetShortcut)
        shortcut.setAutoRepeat(False)
        shortcut.activated.connect(button.click)


def _common_unresolved(alternatives):
    # Each comparison already requires identical ordered occurrences and geometry.
    # Equal group sizes do not imply the same openings were unresolved.
    features = (a.result["features"] for a in alternatives)
    return frozenset(i for i, rows in enumerate(zip(*features, strict=True))
                     if rows[0]["library"]["status"] == "unresolved"
                     and all(row["against"]["status"] == "unresolved" for row in rows))


def _compound_lookup(source, study, is_current, candidates):
    receipt = source.regions if source is not None else None
    body_index = source.index if source is not None else None
    compounds = index_compounds(source, study)
    active_results = counterbore_index(study)
    candidate_results = {id(candidate): counterbore_index(candidate) for candidate in candidates}

    def lookup(index, candidate):
        match = compounds.get(index)
        other = candidate_results.get(id(candidate))
        if (match is None or other is None or not is_current() or source.regions != receipt
                or source.index is not body_index or source.key != study.source_key
                or source.index.geometry_digest != study.geometry or candidate.source_key != study.source_key
                or candidate.geometry != study.geometry or index >= len(candidate.choices)
                or candidate.choices[index].hole != study.choices[index].hole):
            return None, None
        profile, _ = match
        return match, (active_results.get(profile), other.get(profile))

    return lookup


def _direct_lookup(simulation, is_current, pairs):
    """Validate comparisons supplied directly, outside the picker preparation."""
    source, study = simulation.source, simulation.study

    def current():
        return (is_current() and simulation.source is source and simulation.study is study
                and source is getattr(simulation.host.doc, "primary", None)
                and simulation.library is study.library)

    if study is not None and current():
        pairs = tuple(pairs)
        try:
            if all(compare(study, other) == result for other, result in pairs):
                return _compound_lookup(source, study, current, (other for other, _ in pairs))
        except ValueError:
            pass
    return lambda *_: (None, None)


def _clear_stale_compound(panel, lookup, index, candidate):
    if panel.isVisible() and lookup(index, candidate)[0] is None:
        panel.present(None)


class _ComparisonReply(C.QObject):
    advanced = C.Signal(int)
    finished = C.Signal(object, str)

    def __init__(self):
        # The relay outlives a disposed workspace until its bounded worker exits.
        super().__init__(W.QApplication.instance())
        self.cancelled = Event()
        self.done = Event()


class ComparisonProgress(WorkspaceDialog):
    def __init__(self, simulation, study, opening, count, current, reply):
        from .simulation import title

        super().__init__(simulation)
        self.setWindowTitle("Preparing library comparison")
        self._current = current
        self._cancelled = reply.cancelled
        self.alternatives = None
        self.error = ""

        layout = box(self, margins=(20, 16, 20, 16))
        self._title = label(self.windowTitle(), "big")
        layout.addWidget(self._title)
        self.context = label("", "muted", True)
        self.context.setAccessibleName("Current comparison context")
        library = study.library
        name = self.context.fontMetrics().elidedText(library.name, Qt.ElideMiddle, 180)
        caption = (f"Opening {opening+1} of {len(study.choices)}   ·   {title(study.choices[opening])}"
                   if opening >= 0 else "No openings in this study")
        self.context.setText(f"A   ·   {name}   ·   {library.sha256[:12]}\n{caption}")
        self.context.setToolTip(_tip(library.name, library.sha256, caption))
        self.context.setAccessibleDescription(f"Active library {library.name}, SHA-256 {library.sha256}. {caption}")
        layout.addWidget(self.context)

        row = box(horizontal=True)
        self.progress = W.QProgressBar()
        self.progress.setAccessibleName("Library comparison progress")
        self.progress.setRange(0, count)
        self.progress.setValue(0)
        self.progress.setFormat("%v of %m")
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(10)
        self.progress.setStyleSheet(PLATE.style(
            "QProgressBar { border: none; background: $checked; border-radius: 5px; }"
            "QProgressBar::chunk { background: $primary; border-radius: 5px; }"))
        row.addWidget(self.progress, 1)
        self._count = label(self.progress.text(), "muted")
        row.addWidget(self._count)
        layout.addLayout(row)

        buttons = box(horizontal=True)
        buttons.addStretch()
        self.cancel = action("Cancel comparison", self.reject, "line")
        buttons.addWidget(self.cancel)
        layout.addLayout(buttons)
        self.resize(min(520, simulation.window().width()-84), self.sizeHint().height())
        self.cancel.setFocus()

        reply.advanced.connect(self._advance, Qt.QueuedConnection)
        reply.finished.connect(self._finish, Qt.QueuedConnection)
        cancelled, done = reply.cancelled, reply.done
        self.destroyed.connect(lambda *_: cancelled.set() if not done.is_set() else None)
        simulation.destroyed.connect(self._owner_disposed)
        simulation.host.destroyed.connect(self._owner_disposed)
        self._watch = C.QTimer(self)
        self._watch.timeout.connect(self._check_current)
        self._watch.start(50)

    def reject(self):
        self._cancelled.set()
        self.cancel.setEnabled(False)
        self.setWindowTitle("Stopping comparison…")
        self._title.setText(self.windowTitle())
        self._watch.stop()

    def closeEvent(self, event):
        event.ignore()
        self.reject()

    def _check_current(self):
        if not self._current():
            self.reject()

    @C.Slot()
    def _owner_disposed(self):
        self._cancelled.set()

    @C.Slot(int)
    def _advance(self, count):
        if not self._cancelled.is_set():
            if self._current():
                self.progress.setValue(count)
                self._count.setText(self.progress.text())
            else:
                self.reject()

    @C.Slot(object, str)
    def _finish(self, alternatives, error):
        self._watch.stop()
        self._check_current()
        if self._cancelled.is_set():
            super().done(W.QDialog.Rejected)
        else:
            self.alternatives, self.error = alternatives, error
            super().done(W.QDialog.Accepted)


class LibraryOverview(WorkspaceDialog):
    """Keep the picker order and use the same active reference for every row."""
    def __init__(self, simulation, alternatives, opening, is_current, inspect, *, compound_at=None):
        from .simulation import title

        super().__init__(simulation)
        self.setWindowTitle("Compare Fusion libraries")
        self.resize(min(1090, simulation.window().width()-84), min(590, simulation.window().height()-90))
        self.outcome = None
        self._alternatives = alternatives
        self._active = simulation.study
        self.common = _common_unresolved(alternatives)
        self._opening = opening
        self._opening_name = title(simulation.study.choices[opening]) if opening >= 0 else ""
        self._is_current = is_current
        self._inspect = inspect
        self._compound_at = compound_at if compound_at is not None else _direct_lookup(
            simulation, is_current, ((a.study, a.result) for a in alternatives))

        layout = box(self, margins=(20, 16, 20, 16))
        top = box(horizontal=True)
        top.addWidget(label("Compare libraries", "big"))
        top.addStretch()
        first = alternatives[0].result
        top.addWidget(_source_label(first))
        layout.addLayout(top)
        active = simulation.study.library
        layout.addLayout(_library_line("A   Active", active, first["counts"]["library"]))
        layout.addWidget(label(f'{first["counts"]["total"]} openings   ·   '
                               f'{first["unclassified_faces"]} unclassified faces   ·   '
                               f'{_holders(first, "library")} full with holders in A   ·   '
                               f'{len(self.common)} unresolved in every library', "muted", True))
        layout.addWidget(rule())
        layout.addWidget(label("Gained and Lost count changes in full coverage against A. "
                               "Holders count full assignments with a usable embedded profile.", "muted", True))

        tree = self.tree = _table(["Library", "Full", "Partial", "Unresolved", "Unsupported", "Gained",
                                   "Lost", "Changed", "Holders"], "Library coverage against active study", (0,))
        self._labels = []
        seen = {active.sha256: "A"}
        for index, alternative in enumerate(alternatives):
            library = alternative.study.library
            result = alternative.result
            counts = result["counts"]
            holders = _holders(result, "against")
            number = index+1
            duplicate = seen.get(library.sha256)
            seen.setdefault(library.sha256, f"#{number}")
            suffix = f"   ·   Copy of {duplicate}" if duplicate is not None else ""
            row = W.QTreeWidgetItem()
            self._labels.append((row, f"{number}   ", library.name, f"   ·   {library.sha256[:12]}{suffix}"))
            row.setData(0, Qt.UserRole, index)
            row.setToolTip(0, _tip(f"Selection {number} · {library.name}{suffix}", library.sha256))
            row.setData(0, Qt.AccessibleTextRole,
                        f"Selection {number} {library.name}{suffix}, SHA-256 {library.sha256}")
            coverage = counts["against"]
            metrics = (coverage["full"], coverage["partial"], coverage["unresolved"], coverage["unsupported"],
                       counts["gained_full"], counts["lost_full"],
                       counts["changed"], holders)
            for column, value in enumerate(metrics, 1):
                row.setData(column, Qt.DisplayRole, value)
                row.setTextAlignment(column, Qt.AlignRight | Qt.AlignVCenter)
            tree.addTopLevelItem(row)
        layout.addWidget(tree, 1)

        self.summary = label("", "", True)
        self.summary.setAccessibleName("Current opening comparison")
        self.summary.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.summary)
        self.pocket_summary = label("", "", True)
        self.pocket_summary.setAccessibleName("Selected pocket tradeoff")
        self.pocket_summary.hide()
        layout.addWidget(self.pocket_summary)
        self.profile_panel = CompoundPanel()
        self.compound = self.profile_panel.detail
        layout.addWidget(self.profile_panel)
        layout.addWidget(rule())
        layout.addWidget(label("Nominal coverage and embedded holders do not establish clearance.", "muted", True))
        buttons = box(horizontal=True)
        buttons.addStretch()
        buttons.addWidget(action("Close", self.reject, "line"))
        self.inspect = decorate(action("Inspect changes", self._inspect_selected, "main"), "compare", "#ffffff")
        buttons.addWidget(self.inspect)
        layout.addLayout(buttons)
        _activate_with(tree, self.inspect)
        tree.header().sectionResized.connect(self._fit_labels, Qt.QueuedConnection)
        tree.setCurrentItem(tree.topLevelItem(0))
        tree.currentItemChanged.connect(self._show_summary)
        self._show_summary()
        tree.setFocus()

    def showEvent(self, event):
        super().showEvent(event)
        self._fit_labels()
        self._show_summary()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.isVisible():
            self._check_compound()

    def _check_compound(self):
        item = self.tree.currentItem()
        if item is not None:
            candidate = self._alternatives[item.data(0, Qt.UserRole)].study
            _clear_stale_compound(self.profile_panel, self._compound_at, self._opening, candidate)

    def _fit_labels(self):
        # Preserve selection number, fingerprint and copy identity at compact
        # widths. Only the filename may contract, with its full text on hover.
        metrics = self.tree.fontMetrics()
        width = self.tree.columnWidth(0) - 24
        for item, prefix, name, suffix in self._labels:
            available = width - metrics.horizontalAdvance(prefix + suffix)
            stem = metrics.elidedText(name, Qt.ElideMiddle, max(0, available))
            title = prefix + stem + suffix
            if title != item.text(0):
                item.setText(0, title)

    def _show_summary(self):
        selected = self.tree.currentItem()
        self._show_pocket_summary()
        self.inspect.setEnabled(selected is not None)
        if selected is None:
            self.summary.clear()
            self.profile_panel.present(None)
            return
        index = selected.data(0, Qt.UserRole)
        rows = self._alternatives[index].result["features"]
        if not rows:
            self.summary.setText(f"Selection {index+1}   ·   No openings in this study")
            self.profile_panel.present(None)
            return
        row = rows[self._opening]
        lines = [f"Opening {self._opening+1} of {len(rows)}   ·   {self._opening_name}   ·   {_change(row)}"]
        for caption, key, study in (("A   Active", "library", self._active),
                                    (f"B   Selection {index+1}", "against", self._alternatives[index].study)):
            side = row[key]
            reason = gap_description(study, self._opening) or side["reason"]
            lines.append("   ·   ".join(x for x in (caption, _detail(side), reason, side["holder_issue"]) if x))
        self.summary.setText("\n".join(lines))
        match, sides = self._compound_at(self._opening, self._alternatives[index].study)
        self.profile_panel.present(match, sides=sides, concise=True)

    def _show_pocket_summary(self):
        selected = self.tree.currentItem()
        text = ""
        if selected is not None:
            candidate = self._alternatives[selected.data(0, Qt.UserRole)].study
            breakdown = _pocket_at(self._active, candidate, self._opening, self._is_current)
            if breakdown is not None:
                depth, corners = breakdown.depth_delta_mm3, breakdown.corners_delta_mm3
                if depth and corners and (depth < 0) != (corners < 0):
                    text = (f"Pocket tradeoff   ·   B minus A   ·   {_BELOW_DEPTH} {_component_delta(depth)}"
                            f"   ·   {_CORNERS} {_component_delta(corners)}")
        self.pocket_summary.setText(text)
        self.pocket_summary.setAccessibleDescription(text)
        self.pocket_summary.setVisible(bool(text))

    def _inspect_selected(self):
        item = self.tree.currentItem()
        if item is None:
            return
        self._check_compound()
        if not self._is_current():
            self.reject()
            return
        self.outcome = self._inspect(self._alternatives[item.data(0, Qt.UserRole)], self)
        if self.outcome is not None:
            self.accept()
        elif not self._is_current():
            self.reject()
        else:
            self._show_summary()
            self.tree.setFocus(Qt.OtherFocusReason)


class _Feature(W.QTreeWidgetItem):
    """Retain the study index across sorting and filtering."""
    def __init__(self, index, row, caption):
        delta = row["remaining_delta_mm3"]
        value = "Unknown" if delta is None else f"{delta:+,.3f}" if delta else "0"
        super().__init__([str(index+1), caption, row["library"]["status"].capitalize(),
                          row["against"]["status"].capitalize(), value, _change(row)])
        self.index = index
        self.delta = delta
        self.setTextAlignment(4, Qt.AlignRight | Qt.AlignVCenter)
        self.setToolTip(1, _tip(caption))
        if self.delta:
            self.setForeground(5, G.QColor(WARNING if self.delta > 0 else RESULT))

    def __lt__(self, other):
        column = self.treeWidget().sortColumn()
        if column == 0:
            return self.index < other.index
        if column == 4:
            return (self.delta is None, self.delta, self.index) < (other.delta is None, other.delta, other.index)
        return super().__lt__(other)


class Comparison(WorkspaceDialog):
    def __init__(self, simulation, alternative, result, candidate_study, opening, is_current, parent=None,
                 *, compound_at=None):
        from .simulation import title

        super().__init__(simulation if parent is None else parent)
        self.setWindowTitle("Compare Fusion libraries")
        self.resize(min(1080, simulation.window().width()-100), min(665, simulation.window().height()-110))
        self.rows = result["features"]
        self.switch = False
        self._is_current = is_current
        active_study = simulation.study
        self._studies = active_study, candidate_study
        self._compound_at = compound_at if compound_at is not None else _direct_lookup(
            simulation, is_current, ((candidate_study, result),))
        self._shared = (parent.common if parent is not None else
                        frozenset(i for i, row in enumerate(self.rows)
                                  if row["library"]["status"] == row["against"]["status"] == "unresolved"))
        active_library = active_study.library
        counts = result["counts"]
        identical = active_library.sha256 == alternative.sha256
        layout = box(self, margins=(21, 17, 21, 16))
        top = box(horizontal=True)
        top.addWidget(label("Compare libraries", "big"))
        top.addStretch()
        top.addWidget(_source_label(result))
        layout.addLayout(top)
        totals = box(horizontal=True)
        totals.addWidget(label(
            f'Changed features   {counts["changed"]} of {counts["total"]}      ·      '
            f'Gained full coverage   {counts["gained_full"]}      ·      Lost full coverage   {counts["lost_full"]}',
            "result", True), 1)
        totals.addWidget(label(f'{result["unclassified_faces"]} unclassified faces', "muted"))
        layout.addLayout(totals)
        layout.addLayout(_library_line("A   Active", active_library, counts["library"]))
        layout.addLayout(_library_line("B   Copy of A" if identical else "B   Compare", alternative, counts["against"]))
        layout.addWidget(rule())
        controls = box(horizontal=True)
        self.filter = W.QComboBox()
        self.filter.setAccessibleName("Filter feature differences")
        self.filter.addItems(["All features", "Changed only", "Gained full coverage", "Lost full coverage",
                              "Less material left", "More material left",
                              "Unresolved in every library" if parent is not None else "Unresolved in both"])
        controls.addWidget(self.filter)
        self.summary = label("", "muted")
        controls.addWidget(self.summary)
        sign = label("Δ left = B minus A   ·   Positive values mean more material remains", "muted", True)
        sign.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        controls.addWidget(sign, 1)
        layout.addLayout(controls)
        tree = self.tree = _table(["No.", "Feature", "A", "B", "Δ left (mm³)", "Change"],
                                  "Feature outcomes by library", (1, 5))
        self.items = [_Feature(i, row, title(active_study.choices[i])) for i, row in enumerate(self.rows)]
        tree.addTopLevelItems(self.items)
        tree.setSortingEnabled(True)
        tree.sortItems(0, Qt.AscendingOrder)
        layout.addWidget(tree, 1)
        self.details = []
        for letter in ("A", "B"):
            line = box(horizontal=True, spacing=10)
            line.addWidget(label(letter, "heading"))
            detail = label("", "", True)
            detail.setTextInteractionFlags(Qt.TextSelectableByMouse)
            line.addWidget(detail, 1)
            self.details.append(detail)
            layout.addLayout(line)
        self.pocket = _PocketPanel()
        layout.addWidget(self.pocket)
        self.profile_panel = CompoundPanel()
        self.compound = self.profile_panel.detail
        layout.addWidget(self.profile_panel)
        layout.addWidget(rule())
        layout.addWidget(label("Each opening starts filled. Volumes apply to one feature at a time. "
                               "Check holder and spindle interference separately in Motion.", "muted", True))
        buttons = box(horizontal=True)
        self.change = action("Use library B", self._switch, "line", "Switch to library B for this session")
        self.change.setEnabled(not identical)
        buttons.addWidget(self.change)
        self.inspect_a = action("Inspect A", lambda: self._inspect_cutter(active_study), "line")
        self.inspect_b = action("Inspect B", lambda: self._inspect_cutter(candidate_study), "line")
        buttons.addWidget(self.inspect_a)
        buttons.addWidget(self.inspect_b)
        buttons.addStretch()
        buttons.addWidget(action("Close", self.reject, "line"))
        self.focus = action("Show feature", self.accept, "main", "Inspect the selected feature with library A")
        buttons.addWidget(self.focus)
        layout.addLayout(buttons)
        self.filter.currentIndexChanged.connect(self._filter)
        tree.currentItemChanged.connect(self._details)
        tree.header().sortIndicatorChanged.connect(self._show_pocket)
        tree.header().sortIndicatorChanged.connect(self._check_compound)
        _activate_with(tree, self.focus)
        if self.items:
            tree.setCurrentItem(self.items[opening])
        self._filter()
        tree.setFocus()

    def showEvent(self, event):
        super().showEvent(event)
        self._details()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.isVisible():
            self._check_compound()

    def _switch(self):
        self.switch = True
        self.accept()

    def accept(self):
        if not self._is_current():
            # A replacement study owns the workspace. Discard this dialog's
            # intent as well as its evidence, just like a cancelled comparison.
            self.switch = False
            self.profile_panel.present(None)
            self.reject()
            return
        self._show_compound(self.selected_index())
        super().accept()

    def selected_index(self):
        item = self.tree.currentItem()
        return item.index if item is not None and not item.isHidden() else None

    def _inspect_cutter(self, study):
        index = self.selected_index()
        self._check_compound()
        if index is None or not self._is_current():
            self.profile_panel.present(None)
            self.pocket.present(None)
            return
        previous_focus = self.focusWidget()
        dialog = CutterDialog(study, index, self)
        dialog.resize(min(dialog.width(), self.width()), min(dialog.height(), self.height()))
        try:
            dialog.exec()
        finally:
            dialog.deleteLater()
            self._show_compound(self.selected_index())
            self._show_pocket()
            if self.isVisible() and previous_focus is not None:
                previous_focus.setFocus(Qt.OtherFocusReason)

    def _filter(self):
        mode = self.filter.currentIndex()
        for item, row in zip(self.items, self.rows):
            delta = row["remaining_delta_mm3"]
            show = (mode == 0 or (mode == 1 and bool(row["changes"]))
                    or (mode in (2, 3) and _change(row) == self.filter.currentText())
                    or (mode == 4 and delta is not None and delta < 0)
                    or (mode == 5 and delta is not None and delta > 0)
                    or (mode == 6 and item.index in self._shared))
            item.setHidden(not show)
        visible = [self.tree.topLevelItem(i) for i in range(len(self.items))
                   if not self.tree.topLevelItem(i).isHidden()]
        self.summary.setText(f"{len(visible)} shown" if visible else "No matching features")
        if self.tree.currentItem() not in visible:
            self.tree.setCurrentItem(visible[0] if visible else None)
        self._details()

    def _details(self):
        index = self.selected_index()
        self._show_compound(index)
        self._show_pocket()
        for button in (self.focus, self.inspect_a, self.inspect_b):
            button.setEnabled(index is not None)
        for field, key, study in zip(self.details, ("library", "against"), self._studies):
            if index is None:
                field.setText("—")
                continue
            side = self.rows[index][key]
            reason = gap_description(study, index) or side["reason"]
            note = "   ·   ".join(x for x in (side["tool_guid"], reason, side["holder_issue"]) if x)
            field.setText(_detail(side) + ("\n" + note if note else ""))

    def _show_compound(self, index):
        match, sides = self._compound_at(index, self._studies[1])
        self.profile_panel.present(match, sides=sides)

    def _check_compound(self):
        _clear_stale_compound(self.profile_panel, self._compound_at, self.selected_index(), self._studies[1])

    def _show_pocket(self):
        active, candidate = self._studies
        self.pocket.present(_pocket_at(active, candidate, self.selected_index(), self._is_current))


def compare_libraries(simulation):
    """Review local snapshots, then apply only the explicitly accepted action."""
    if not isValid(simulation) or getattr(simulation, "_comparison_active", False):
        return False
    previous = getattr(simulation, "_comparison_work_done", None)
    if previous is not None and not previous.is_set():
        return False
    w = simulation.host
    if not isValid(w):
        return False
    source, study, ticket = simulation.source, simulation.study, w.ticket
    library, path = simulation.library, simulation.library_path
    owner_visible = w.isVisible()

    def workspace_current():
        return (isValid(simulation) and isValid(w) and (not owner_visible or w.isVisible())
                and simulation.active and source is not None and simulation.source is source
                and source is getattr(w.doc, "primary", None) and w.ticket == ticket
                and w.mode == "setup" and w.brief_active and not (w.job or w.publication or w.desk.busy))

    def current():
        return (study is not None and workspace_current() and simulation.study is study
                and simulation.library is library is study.library and simulation.library_path == path)

    def inspect(alternative, parent=None):
        if not current():
            return None
        other = alternative.study.library
        dialog = Comparison(simulation, other, alternative.result, alternative.study, opening, current, parent,
                            compound_at=compound_at)
        try:
            if not dialog.exec() or not current() or not isValid(dialog):
                return None
            index = dialog.selected_index()
            if dialog.switch:
                if other.sha256 != library.sha256:
                    return alternative, index, True
            elif index is not None:
                return alternative, index, False
            return None
        finally:
            if isValid(dialog):
                dialog.deleteLater()

    if not current():
        return False
    simulation._comparison_active = True
    completed = False
    try:
        simulation.pause()
        if not current():
            return False
        names, _ = W.QFileDialog.getOpenFileNames(
            w, "Compare with Fusion tool libraries", str(picker.directory(path)),
            "Fusion library (*.tools *.json *.TOOLS *.JSON)")
        if not names or not current():
            return False
        if len(names) > MAX_ALTERNATIVES:
            w.message(f"Choose at most {MAX_ALTERNATIVES} libraries and try again. Previous library retained.")
            return False
        opening = simulation.current()
        paths = tuple(Path(name) for name in names)
        for number, alternative_path in enumerate(paths, 1):
            if w.shelf and w.shelf.contains(alternative_path):
                if current():
                    w.message(f"Selection {number} is inside the drafts folder. Choose libraries outside drafts "
                              "and try again. Previous library retained.")
                return False
        if not current():
            return False
        alternatives, error = _prepare(simulation, source, study, paths, opening, current)
        if not current():
            return False
        if error:
            w.message(error)
        if alternatives is None:
            return False
        compound_at = _compound_lookup(source, study, current, (a.study for a in alternatives))
        if not current():
            return False
        if len(alternatives) == 1:
            outcome = inspect(alternatives[0])
        else:
            overview = LibraryOverview(simulation, alternatives, opening, current, inspect, compound_at=compound_at)
            try:
                outcome = overview.outcome if overview.exec() and isValid(overview) else None
            finally:
                if isValid(overview):
                    overview.deleteLater()
        if outcome is None or not current():
            return False
        alternative, index, switch = outcome
        if switch:
            digest = alternative.study.library.sha256
            if not simulation.connect_file(alternative.path, expected_sha256=digest):
                return False
            if not workspace_current():
                return False
            connected = simulation.study
            if (connected is None or simulation.library is not connected.library
                    or connected.library.sha256 != digest or simulation.library_path != alternative.path):
                return False
            if index is not None and (index >= len(connected.choices)
                                      or connected.choices[index].hole != study.choices[index].hole):
                return False
        if index is not None:
            simulation.jump(index)
            simulation.show_scene(3 if simulation.study.choices[index].blind else 1)
            if simulation.scenes.currentWidget() is simulation.view:
                simulation.view.reveal_selection()
            simulation.slider.setFocus()
        completed = True
        return True
    finally:
        pending = None
        if isValid(simulation):
            simulation._comparison_active = False
            pending = getattr(simulation, "_comparison_work_done", None)
            if pending is not None and pending.is_set():
                simulation._comparison_work_done = None
        if (not completed and (pending is None or pending.is_set()) and current()
                and simulation.delta.isVisible() and simulation.delta.isEnabled()
                and W.QApplication.activeWindow() in (None, w) and not W.QApplication.activeModalWidget()):
            simulation.delta.setFocus(Qt.OtherFocusReason)


def _prepare(simulation, source, study, paths, opening, current):
    unavailable = "Cannot start the comparison. Choose the libraries again. Previous library retained."
    try:
        reply = _ComparisonReply()
    except (RuntimeError, OSError):
        return None, unavailable
    cancelled, done = reply.cancelled, reply.done
    simulation._comparison_work_done = done
    dialog = None
    started = delivered = False
    try:
        try:
            dialog = ComparisonProgress(simulation, study, opening, len(paths), current, reply)
            worker = Thread(target=_load_alternatives, args=(source, study, paths, reply),
                            name="QCAM library comparison", daemon=True)
            worker.start()
            started = True
        except (RuntimeError, OSError):
            return None, unavailable
        if dialog.exec() and not cancelled.is_set() and current() and isValid(dialog):
            delivered = True
            return dialog.alternatives, dialog.error
        return None, ""
    finally:
        if not delivered:
            cancelled.set()
        # Only a started worker can release the relay and unblock the next attempt.
        if not started:
            done.set()
            if isValid(reply):
                reply.deleteLater()
        if dialog is not None and isValid(dialog):
            dialog.deleteLater()


def _selection_error(number, path, exc):
    basename = "".join(c if c.isprintable() else "�" for c in path.name)
    if len(basename) > 76:
        basename = f"{basename[:38]}…{basename[-37:]}"
    if isinstance(exc, ValueError):
        reason = "".join(c if c.isprintable() else "�" for c in str(exc))
        if len(reason) > 160:
            reason = reason[:159] + "…"
    elif isinstance(exc, OSError):
        reason = "Cannot open the Fusion library."
    else:
        reason = "Cannot prepare this library comparison."
    return (f"Selection {number} · {basename}. {reason} Choose the libraries again. "
            "Previous library retained.")


def _load_alternatives(source, study, paths, reply):
    cancelled = reply.cancelled.is_set

    def check():
        if cancelled():
            raise InterruptedError

    # The request pins one source and reference. Every path is read even on a digest hit.
    memo = {study.library.sha256: study}
    candidates = []
    alternatives, error = None, ""
    try:
        for number, path in enumerate(paths, 1):
            try:
                check()
                library = load_cutters(path)
                check()
                cached = memo.get(library.sha256)
                if cached is not None and cached.library.rows == library.rows:
                    # The same reviewed bytes can arrive under another name.
                    # Keep the already assessed row objects in that snapshot.
                    candidate = replace(cached, library=replace(library, rows=cached.library.rows))
                else:
                    candidate = simulate_against(source, study, library, cancelled=cancelled)
                    memo[library.sha256] = candidate
                check()
                result = compare(study, candidate)
                check()
            except InterruptedError:
                return
            except Exception as exc:
                error = _selection_error(number, path, exc)
                return
            candidates.append(_Alternative(path, candidate, result))
            reply.advanced.emit(number)
        alternatives = tuple(candidates)
    except RuntimeError:
        pass  # The application owning the signal relay has exited.
    finally:
        reply.done.set()
        try:
            reply.finished.emit(alternatives, error)
            reply.deleteLater()
        except RuntimeError:
            pass  # The application owning the signal relay has exited.

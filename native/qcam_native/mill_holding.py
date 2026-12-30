"""Offline STEP workholding in its own source frame. No association with the program."""
from collections import Counter
from pathlib import Path
from threading import Event, Thread

from qcam_core import mill_fixture as fixture, setup_project
from .mill_controls import elastic, toggle
from .mill_player import combo
from .mill_vise_view import ViseView
from .qt_compat import Qt, QtCore as C, QtGui as G, QtWidgets as W, Signal
from .setup_widgets import action, box, label, rule


KINDS = (("Overlap", "overlap"), ("Uncertain", "uncertain"), ("Separated", "separated"))
ORDER = {key: i for i, (_,key) in enumerate(KINDS)}
NAMES = {i: tuple(n+1 for n, group in enumerate(fixture._LEAF_INDEX) if group == i)
         for i in range(len(fixture._LEAVES))}


def caption(numbers):
    word = ("Clamp screw" if len(numbers)>1 else
            fixture._LAYOUT[numbers[0]-1][2].replace("_", " ").capitalize())
    return "·".join(map(str, numbers)) + "    " + word


def describe(pair):
    if pair.kind == "overlap":
        return f"{pair.shared:,.5g} mm³ shared"
    if pair.kind == "separated":
        return f"{pair.gap:,.6g} mm gap"
    return "Contact uncertain"


class Holding(W.QWidget):
    finished = Signal(object, object, str)

    def __init__(self, mill):
        super().__init__()
        self.mill = mill
        self.job = self.state = self.baseline = self.pair = self.leaf = None
        self._updating = False
        self.recent = []
        self.pending_offsets = {}
        col = box(self, spacing=0)
        strip = W.QWidget()
        strip.setObjectName("strip")
        top = box(strip, True, (14, 7, 14, 7), 10)
        top.addWidget(label("Carvera Air    /    M5 vise", "heading"))
        self.summary = elastic(label("", "muted"))
        top.addWidget(self.summary, 1)
        self.cancel_button = action("Cancel", self.cancel, "line")
        self.load = action("Open vise…", self.choose, "line", "Open the original Carvera Air STEP")
        self.reset = action("Source pose", self.restore, "line", "Return to the original vise and labels")
        self.undo = action("Undo", self.back, "line", "Undo a fixture change")
        for button in (self.cancel_button, self.undo, self.reset, self.load):
            top.addWidget(button)
        col.addWidget(strip)
        col.addWidget(rule())
        self.content = W.QWidget()
        row = box(self.content, True, spacing=0)
        parts = W.QWidget()
        parts.setFixedWidth(201)
        left = box(parts, margins=(10, 12, 10, 10), spacing=8)
        left.addWidget(label("COMPONENTS   /   15", "eyebrow"))
        self.parts = W.QListWidget()
        self.parts.setAccessibleName("Placed leaves with their solid numbers")
        self.parts.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        for i, numbers in NAMES.items():
            self.parts.addItem(caption(numbers))
            self.parts.item(i).setToolTip("STEP occurrence " + ".".join(map(str,fixture._LEAVES[i])))
        self.parts.currentRowChanged.connect(self.select_leaf)
        left.addWidget(self.parts, 1)
        left.addWidget(label("REVIEW ROLE", "eyebrow"))
        self.role = combo("Label the current leaf, clearing its contact notes",
                          [(r.replace("_"," ").capitalize(), r) for r in sorted(fixture._ROLES)])
        self.role.activated.connect(self.assign)
        left.addWidget(self.role)
        left.addWidget(label("Roles are labels. All pairs remain measured.", "muted", True))
        row.addWidget(parts)
        row.addWidget(rule(True))
        center = box(spacing=0)
        self.view = ViseView()
        self.view.picked.connect(self.pick)
        center.addWidget(self.view,1)
        center.addWidget(rule())
        view_bar = box(horizontal=True, margins=(10, 6, 10, 6))
        self.active = elastic(label("", "result"))
        view_bar.addWidget(self.active, 1)
        self.isolate = toggle("Isolate pair", self.redraw, False, "Show just the selected pair or leaf")
        view_bar.addWidget(self.isolate)
        center.addLayout(view_bar)
        row.addLayout(center,1)
        row.addWidget(rule(True))
        issues = W.QWidget()
        issues.setFixedWidth(254)
        right = box(issues,margins=(10,12,10,10),spacing=7)
        right.addWidget(label("SOLID PAIRS   /   136", "eyebrow"))
        self.filter = combo("Filter solid measurements", [("All measurements", "all"),
                            *KINDS, ("Expected contacts", "expected"), ("Changed from source", "changed")])
        right.addWidget(self.filter)
        self.filter.currentIndexChanged.connect(self.filter_pairs)
        self.limit = W.QCheckBox("Selected component only")
        self.limit.toggled.connect(self.filter_pairs)
        right.addWidget(self.limit)
        self.pairs = W.QListWidget()
        self.pairs.setAccessibleName("Fixture pair measurements in millimetres")
        self.pairs.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.pairs.currentRowChanged.connect(self.select_pair)
        right.addWidget(self.pairs,1)
        self.measure = label("", "heading", True)
        self.names = label("", "muted", True)
        self.before = label("", "muted", True)
        for field in (self.measure, self.names, self.before):
            right.addWidget(field)
        self.declare = toggle("Expect contact", self.annotate, False,
                              "Add a note, preserving the geometry result")
        right.addWidget(self.declare)
        row.addWidget(issues)
        col.addWidget(self.content,1)
        col.addWidget(rule())
        self.placement = W.QWidget()
        strip = box(self.placement, True, (12,8,12,8), 6)
        strip.addWidget(label("From source   /   mm","muted"))
        self.offsets = []
        for axis in "XYZ":
            strip.addSpacing(5)
            strip.addWidget(label(axis, "heading"))
            spin = W.QDoubleSpinBox()
            spin.setDecimals(3)
            spin.setRange(-fixture._MAX_OFFSET, fixture._MAX_OFFSET)
            spin.setSingleStep(1.)
            spin.setButtonSymbols(W.QAbstractSpinBox.PlusMinus)
            spin.setMinimumWidth(104)
            spin.setAccessibleName(axis+" displacement from original STEP position in mm")
            spin.valueChanged.connect(self._edited)
            self.offsets.append(spin)
            strip.addWidget(spin, 1)
        self.zero = action("Zero",self.zero_leaf,"line","Set the three input values to zero")
        self.apply = action("Measure pose", self.place, "main",
                            "Measure this position. Clear notes on pairs touching this component.")
        strip.addWidget(self.zero)
        strip.addWidget(self.apply)
        col.addWidget(self.placement)
        hint = box(horizontal=True,margins=(13,0,13,8))
        self.status = elastic(label("", "warning", True))
        self.status.setMinimumHeight(32)
        hint.addWidget(self.status, 1)
        hint.addWidget(label("Session only   ·   No machine or stock registration", "muted"))
        col.addLayout(hint)
        self.finished.connect(self._receive)
        self._sync()

    def choose(self):
        path, _ = W.QFileDialog.getOpenFileName(self, "Open original Carvera Air M5 vise", "",
                                                "STEP assembly (*.step *.stp *.STEP *.STP)")
        if path:
            self.open_path(Path(path))

    def open_path(self, path):
        if self.job is not None:
            return
        try:
            if not path.is_absolute() or self.mill.editor.in_drafts(path):
                raise ValueError
            raw = setup_project.read_bounded(path, fixture._SIZE)
            fixture._check_original(raw)
        except (ValueError, OSError, RuntimeError):
            self.status.setText("Choose the original Carvera Air M5 vise STEP. The file is missing or changed.")
            return
        if self.state is not None:
            self.status.setText("This source is already open. Source pose restores the initial view and labels.")
            return
        self._run(fixture.open_fixture, raw)

    def load_example(self, root):
        if not root or root.is_symlink():
            self.status.setText("Open the public Carvera Air M5 vise STEP or choose an examples folder.")
            return
        self.open_path(root/"Carvera-vise.step")

    def _run(self, operation, *args):
        token = self.job = Event()
        reader = getattr(self.mill.window.parentWidget(), "reader", None)
        deliver = self.finished
        self._sync()

        def work():
            state, issue = None, ""
            try:
                state = operation(*args, reader, token)
                fixture.report(state, state.revision_id)
            except Exception as exc:
                state = None
                issue = (str(exc) if isinstance(exc,ValueError) and len(str(exc)) <= 116
                         else "The STEP reader could not measure this pose.")
            if not token.is_set():
                try:
                    deliver.emit(token, state, issue)
                except RuntimeError:
                    pass

        Thread(target=work, name="Vise pair review", daemon=True).start()

    def cancel(self):
        if self.job is not None:
            self.job.set()
            self.job = None
            self._sync()
            self.status.setText("Cancelled. No change to the last measured pose.")

    def _receive(self, token, state, issue):
        if token is not self.job or token.is_set():
            return
        self.job = None
        if state is None:
            self._sync()
            self.status.setText(issue)
            return
        if self.baseline is None:
            self.baseline = state
        self.adopt(state)
        if self.isVisible():
            self.view.setFocus()

    def _edited(self):
        if self._updating or self.state is None or self.leaf is None:
            return
        entered = tuple(spin.value() for spin in self.offsets)
        if entered==self.state.offsets[self.leaf]:
            self.pending_offsets.pop(self.leaf,None)
        else:
            self.pending_offsets[self.leaf] = entered
        self._sync()

    def _sync(self):
        busy = self.job is not None
        ready = self.state is not None
        changes = ready and self.leaf is not None and (
            tuple(x.value() for x in self.offsets) != self.state.offsets[self.leaf])
        self.content.setEnabled(ready and not busy)
        self.placement.setEnabled(ready and not busy)
        self.load.setEnabled(not busy)
        self.cancel_button.setVisible(busy)
        self.reset.setEnabled(ready and (self.state is not self.baseline or bool(self.pending_offsets)) and not busy)
        self.undo.setEnabled(bool(self.recent) and not busy)
        self.apply.setEnabled(bool(changes) and not busy)
        if busy:
            self.status.setText("Measuring 136 solid pairs…  The view shows the previous pose." if ready else
                                "Reading the STEP assembly and measuring all 136 solid pairs…")
        elif changes:
            self.status.setText("Offset pending. The scene shows the measured pose. Measure to apply.")
        elif self.pending_offsets:
            count = len(self.pending_offsets)
            self.status.setText(f"{count} pending offset{'s' if count!=1 else ''} on other components. "
                                "The scene shows the measured pose.")
        elif ready:
            self.status.setText("Static fixture study, unregistered to any program or stock. Notes do not change measurements.")
        else:
            self.status.setText("Open the original public STEP assembly to inspect its 17 solids.")

    def adopt(self, state, *, remember=True):
        if self.state is state:
            self._sync()
            return
        if remember and self.state is not None:
            self.recent = (self.recent+[self.state])[-8:]
        self.state = state
        self.pending_offsets = {i:offset for i,offset in self.pending_offsets.items()
                                if offset!=state.offsets[i]}
        self.view.bind_pose(state)
        totals = Counter(p.kind for p in state.pairs)
        text = "    ·    ".join(f"{totals[k]} {name.lower()}" for name,k in KINDS)
        self.summary.setText(text)
        self.summary.setToolTip(text + "\nSource    " + fixture._SOURCE_ID + "\nRevision    " + state.revision_id)
        self._update_pairs()
        self._sync()

    def back(self):
        if self.recent and self.job is None:
            self.adopt(self.recent.pop(), remember=False)

    def restore(self):
        if self.baseline and self.job is None:
            self.pending_offsets.clear()
            if self.state is self.baseline:
                self._selection()
            else:
                self.adopt(self.baseline)
            self.view.fit()

    def zero_leaf(self):
        for spin in self.offsets:
            spin.setValue(0.)

    def place(self):
        if not self.apply.isEnabled() or self.leaf is None:
            return
        offset = tuple(spin.value() for spin in self.offsets)
        self._run(fixture.place, self.state, self.state.revision_id, fixture._LEAVES[self.leaf], offset)

    def assign(self):
        if not self._updating and self.state and self.leaf is not None and self.job is None:
            self.adopt(fixture.assign(self.state, self.state.revision_id,
                                      fixture._LEAVES[self.leaf], self.role.currentData()))

    def annotate(self):
        if self.pair is None or self.job is not None:
            return
        declarations = set(self.state.contacts)
        declarations.symmetric_difference_update((self.state.pairs[self.pair].numbers,))
        self.adopt(fixture.declare(self.state, self.state.revision_id, tuple(declarations)))

    def filter_pairs(self):
        if not self._updating and self.state:
            self._update_pairs()

    def pick(self, number):
        self.select_leaf(fixture._LEAF_INDEX[number-1])

    def select_leaf(self, index):
        if self._updating or not self.state or index < 0:
            return
        self.leaf = index
        self._update_pairs(prefer_leaf=True)

    def select_pair(self, row):
        if self._updating or row < 0:
            return
        self.pair = self.pairs.item(row).data(Qt.UserRole)
        numbers = self.state.pairs[self.pair].numbers
        if not set(NAMES[self.leaf]).intersection(numbers):
            self.leaf = fixture._LEAF_INDEX[numbers[0]-1]
        self._selection()

    def _update_pairs(self, *, prefer_leaf=False):
        self._updating = True
        self.pairs.clear()
        key = self.filter.currentData()
        active = NAMES.get(self.leaf, ())
        priorities = []
        for i, pair in enumerate(self.state.pairs):
            own = bool(set(pair.numbers).intersection(active))
            if self.limit.isChecked() and active and not own:
                continue
            expected = pair.numbers in self.state.contacts
            changed = pair != self.baseline.pairs[i]
            if (key in ("all",pair.kind) or key=="expected" and expected or key=="changed" and changed):
                priorities.append((ORDER[pair.kind],i,own,expected))
        preferred = nearest = None
        for row, (_, i, own, expected) in enumerate(sorted(priorities)):
            pair = self.state.pairs[i]
            a,b = pair.numbers
            text = f"{a} × {b}    {describe(pair)}"
            item = W.QListWidgetItem(text,self.pairs)
            item.setData(Qt.UserRole,i)
            item.setToolTip(text + ("   ·   Expected contact" if expected else ""))
            if expected:
                font = item.font()
                font.setBold(True)
                item.setFont(font)
            if pair.kind != "separated":
                item.setForeground(G.QColor("#a33927" if pair.kind=="overlap" else "#83510b"))
            if i==self.pair and (own or not prefer_leaf):
                preferred = row
            if own and nearest is None:
                nearest = row
        row = preferred if preferred is not None else nearest
        if row is None and priorities and not prefer_leaf:
            row = 0
        self.pair = None if row is None else self.pairs.item(row).data(Qt.UserRole)
        if self.pair is not None:
            self.pairs.setCurrentRow(row)
            nums = self.state.pairs[self.pair].numbers
            if not set(active).intersection(nums):
                self.leaf = fixture._LEAF_INDEX[nums[0]-1]
        self._updating = False
        self._selection()

    def _selection(self):
        self._updating = True
        index = self.leaf
        self.parts.setCurrentRow(index)
        self.role.setCurrentIndex(self.role.findData(self.state.roles[index]))
        for spin, value in zip(self.offsets,self.pending_offsets.get(index,self.state.offsets[index])):
            spin.setValue(value)
        self.active.setText("Selected   /   " + caption(NAMES[index]))
        current = self.state.pairs[self.pair] if self.pair is not None else None
        self.declare.setChecked(bool(current and current.numbers in self.state.contacts))
        self.declare.setEnabled(bool(current and all(self.state.roles[fixture._LEAF_INDEX[n-1]]
                                                    != "excluded_region" for n in current.numbers)))
        if current:
            src = self.baseline.pairs[self.pair]
            self.measure.setText(describe(current))
            self.names.setText("  ×  ".join(caption((n,)) for n in current.numbers))
            self.before.setText(f"Source   {describe(src)}\nReview band   {current.band:.5g} mm")
        else:
            self.measure.setText("No matching pair")
            self.names.setText("Change the filter or pick a different solid.")
            self.before.clear()
        self.redraw()
        self._updating = False
        self._sync()

    def redraw(self):
        if self.state is None:
            return
        pair = self.state.pairs[self.pair] if self.pair is not None else None
        detail = self.state.display[1][self.pair] if pair else None
        self.view.select(NAMES[self.leaf], pair.numbers if pair else (), pair, detail, self.isolate.isChecked())

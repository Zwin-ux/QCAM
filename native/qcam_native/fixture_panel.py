"""Session-only static comparisons for the simulation workspace."""
from html import escape
from pathlib import Path
from threading import Event, Thread

from qcam_core import fixture_check, setup_project as setup, solid_overlap
from . import navigation
from .fixture_view import FixtureView
from .qt_compat import Qt, QtCore as C, QtWidgets as W, Signal
from .setup_widgets import action, box, label, rule


def metric(result):
    if result.kind == "overlap":
        return f"{result.shared_mm3:,.6g} mm³ shared"
    if result.kind == "separated":
        return f"{result.gap_mm:.6g} mm gap"
    if result.kind == "uncertain":
        return "Contact uncertain"
    return "Unassessed"


class FixturePanel(W.QWidget):
    completed = Signal(int, int, object)

    def __init__(self, sim):
        super().__init__()
        self.sim = sim
        self.view = FixtureView()
        self.body = None
        self.serial = 0
        self.job = None
        self.results = {}
        self.queries = {}
        self.index = None
        self.timer = C.QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._check)
        self.completed.connect(self._receive, Qt.QueuedConnection)

        col = box(self, margins=(18,16,18,14), spacing=9)
        col.addWidget(label("Fixture", "big"))
        self.name = label("", "heading")
        self.name.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Preferred)
        col.addWidget(self.name)
        row = box(horizontal=True)
        self.replace = action("Open fixture…", self.choose, "line")
        row.addWidget(self.replace,1)
        row.addWidget(action("Remove", self.remove))
        col.addLayout(row)
        col.addWidget(rule())
        col.addWidget(label("Center offset", "heading"))
        col.addWidget(label("Relative to part center, mm", "muted"))
        axes = box(horizontal=True,spacing=5)
        self.axes = []
        for axis,key in enumerate("XYZ"):
            field = W.QDoubleSpinBox()
            field.setAccessibleName("Fixture "+key+" center offset in millimeters")
            field.setRange(-100000.,100000.)
            field.setDecimals(4)
            field.setButtonSymbols(W.QAbstractSpinBox.NoButtons)
            field.setKeyboardTracking(True)
            field.setSizePolicy(W.QSizePolicy.Ignored,W.QSizePolicy.Fixed)
            field.setMinimumWidth(55)
            field.setMinimumHeight(30)
            field.setAlignment(Qt.AlignCenter)
            field.valueChanged.connect(lambda value,i=axis:self.edited(i,value))
            axes.addWidget(label(key,"muted"))
            axes.addWidget(field,1)
            self.axes.append(field)
        col.addLayout(axes)
        row = box(horizontal=True)
        self.origin = action("Source", self.original, "line", "Use original STEP coordinates")
        self.center = action("Center", lambda:self.set_offset((0.,0.,0.)), "line",
                             "Align the centers of both bounds")
        row.addWidget(self.origin,1)
        row.addWidget(self.center,1)
        col.addLayout(row)
        col.addSpacing(6)
        col.addWidget(rule())
        col.addWidget(label("Static interference", "heading"))
        self.targets = []
        for i,name in enumerate(("Part", "Final pocket")):
            button = action(name, lambda k=i:self.select(k), "line")
            button.setCheckable(True)
            button.setMinimumHeight(33)
            self.targets.append(button)
            col.addWidget(button)
        self.details = label("", "muted", True)
        col.addWidget(self.details)
        self.retry = action("Check again", self.refresh, "line")
        col.addWidget(self.retry)
        col.addStretch(1)
        col.addWidget(rule())
        self.info = label("VF-2SS reference   ·   One pose\nSession only", "muted", True)
        col.addWidget(self.info)

    @property
    def busy(self):
        return self.job is not None or self.timer.isActive()

    def choose(self):
        self.sim.pause()
        w = self.sim.host
        path,_ = W.QFileDialog.getOpenFileName(w,"Open fixture STEP",w._picker_directory(),
                                                "STEP (*.step *.stp *.STEP *.STP)")
        if path:
            self.load(Path(path))

    def load(self, path, *, spindle=None):
        w = self.sim.host
        source = self.sim.source
        if not source or not self.sim.active or w.job or w.publication:
            return False
        self.sim.pause()
        if w.shelf and w.shelf.contains(path):
            w.message("Open a fixture outside the drafts folder.")
            return False
        reader = w.reader

        def read(cancel):
            body = setup.import_step(path,reader,cancel)
            setup.new_project(source).with_fixture(body)
            if spindle is not None:
                from qcam_core.motion import read_spindle
                if w.shelf and w.shelf.contains(spindle):
                    raise setup.SetupError("Choose a spindle outside the drafts folder.")
                return body, read_spindle(spindle)
            return body, None

        def attach(pair):
            body, moving = pair
            if self.sim.source is source and self.sim.active:
                self.bind(body)
                self.sim.motion.spindle = moving
                self.sim.show_scene(5 if moving else 4)
                w.inspector_button.setChecked(True)
                (self.sim.motion.view if moving else self.view).setFocus()
        return w._start("Reading fixture…", read, attach)

    def bind(self, body, offset=(0.,0.,0.)):
        self.clear()
        self.body = body
        self.sim.buttons[5].show()
        self.name.setText(self.name.fontMetrics().elidedText(body.name,Qt.ElideMiddle,288))
        self.name.setToolTip(escape(body.name+"\n"+body.key))
        self.original_offset = fixture_check.source_offset(self.sim.source, body)
        self.origin.setEnabled(max(map(abs,self.original_offset))<=100000)
        self.view.bind(self.sim.source,body,offset)
        self.sim.machine.set_fixture(body,offset)
        self.set_offset(offset)

    def original(self):
        self.set_offset(self.original_offset)

    def edited(self, axis, value):
        # Exported STEP origins can be more precise than the spin box.
        # Editing X must never round Y or Z, especially near the contact band.
        updated = list(self.offset)
        updated[axis] = value
        self.set_offset(tuple(updated), delay=350)

    def set_offset(self, offset, delay=0):
        self.offset = setup.vector(offset)
        for field, value in zip(self.axes,self.offset):
            with C.QSignalBlocker(field):
                if field.value()!=value:
                    field.setValue(value)
                field.setToolTip(f"{value:.10g} mm")
        self.sim.motion.invalidate()
        self.view.set_offset(self.offset)
        self.sim.machine.set_fixture(self.body,self.offset)
        self.refresh(delay)
        if self.sim.motion.active:
            self.sim.motion.refresh(delay)

    def remove(self):
        self.sim.show_scene(2 if not self.sim.machine.issue else 1)
        self.clear()
        navigation.sync_openings(self.sim.host)

    def cancel(self):
        self.serial += 1
        self.timer.stop()
        if self.job:
            self.job.set()
            self.job = None

    def clear(self):
        self.cancel()
        self.results.clear()
        self.queries.clear()
        self.sim.motion.clear()
        self.sim.buttons[5].hide()
        self.body = None
        self.index = None
        self.view.clear()
        self.sim.machine.set_fixture(None)

    def refresh(self, delay=0):
        self.cancel()
        self.results.clear()
        self.index = self.sim.current()
        study = self.sim.study
        primary = self.sim.source
        self.queries = {0:fixture_check.query(primary,self.body,self.offset)}
        if self.index >= 0:
            choice = study.choices[self.index]
            if choice.pocket and choice.disk:
                self.queries[1] = fixture_check.query(primary,self.body,self.offset,
                                                     study=study,index=self.index)
        self.targets[1].setVisible(1 in self.queries)
        self.select(0)
        self.timer.start(delay)

    def _check(self):
        serial, cancel = self.serial, Event()
        self.job = cancel
        first, second = self.sim.source.raw, self.body.raw
        reader = self.sim.host.reader
        tasks = tuple(self.queries.items())

        def run():
            for target, query in tasks:
                if cancel.is_set():
                    return
                try:
                    result = solid_overlap.assess(query, first, second, reader, cancel, timeout=45)
                except Exception:
                    from hashlib import sha256
                    result = solid_overlap.Result(sha256(query).hexdigest(),reason="Solid check failed.")
                if not cancel.is_set():
                    try:
                        self.completed.emit(serial, target, result)
                    except RuntimeError:
                        return
        Thread(target=run, name="QCAM fixture", daemon=False).start()

    def _receive(self, serial, target, result):
        if self.serial != serial or not fixture_check.matches(self.queries.get(target),result):
            return
        self.results[target] = result
        if len(self.results)==len(self.queries):
            self.job = None
        self.select(self.selected)

    def select(self, target):
        if target not in self.queries:
            return
        self.selected = target
        for i,button in enumerate(self.targets):
            subject = "Part" if i==0 else "Final pocket"
            r = self.results.get(i)
            button.setChecked(i==target)
            button.setText(subject+"   ·   "+(metric(r) if r else "Checking…"))
            button.setAccessibleName(button.text())
            color = "#9f4328" if r and r.kind=="overlap" else "#825215" if r and r.kind!="separated" else "#23252b"
            button.setStyleSheet("QPushButton {color:"+color+";font-size:12px}"
                                 "QPushButton:checked {background:#eaeef1;border-color:#cdd2d7}")
        result = self.results.get(target)
        self.view.set_subject("Final pocket" if target else "Part")
        self.view.set_result(result)
        self.retry.setVisible(bool(result and result.kind=="unassessed"))
        if result is None:
            note = "Comparing solid geometry…"
        elif result.kind=="overlap":
            note = ("Fixture intersects the final modeled removal volume." if target else
                    "Fixture intersects the imported part.")
            if not result.vertices:
                note += " Intersection mesh unavailable."
        elif result.kind=="separated":
            note = "Minimum gap between the two solids at this pose."
        elif result.kind=="uncertain":
            note = f"Touching or too close to distinguish at the {result.band_mm:g} mm review band."
        else:
            note = result.reason or "Solid result unavailable."
        self.details.setText(note)
        self.details.setToolTip(escape(result.request_id if result else ""))
        self.sim.fixture_status()

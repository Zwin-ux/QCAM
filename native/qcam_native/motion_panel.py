"""One virtual translation. The verification is independent of playback frames."""
from hashlib import sha256
from html import escape
import math
from pathlib import Path
from threading import Thread, Event

from qcam_core import motion
from qcam_core.study_report import volume_text
from qcam_core.machine_reference import TRAVEL_MM
from .fixture_view import FixtureView
from .spindle_dialog import SpindleDialog
from .qt_compat import Qt, QtCore as C, QtWidgets as W, Signal
from .setup_widgets import box, label, action, rule
from .studio import decorate


def _title(key):
    name,target = key.split("-")
    return name.title()+" and "+target


def _summary(result):
    kind = result["status"]
    if kind=="overlap":
        return f"Overlap at {result['fraction']:.1%}"
    return {"separated":"Separated","uncertain":"Uncertain","unassessed":"Unassessed"}[kind]


class MotionPanel(W.QWidget):
    completed = Signal(int,object)
    scale = 10000

    def __init__(self,sim):
        super().__init__()
        self.sim = sim
        self.serial = 0
        self.dialog = None
        self.job = self.request = self.data = self.spindle = self.selected = None
        self.delay = C.QTimer(self)
        self.delay.setSingleShot(True)
        self.delay.timeout.connect(self._check)
        self.completed.connect(self._receive,Qt.QueuedConnection)

        self.scene = W.QWidget()
        canvas = box(self.scene,spacing=0)
        self.view = FixtureView()
        canvas.addWidget(self.view,1)
        self.transport = W.QWidget()
        self.transport.setObjectName("paper")
        canvas.addWidget(self.transport)
        line = box(self.transport,True,(16,12,16,12),9)
        self.play = action("Play",self.toggle,"main","Play or pause translation")
        self.play.setFixedWidth(82)
        self.slider = W.QSlider(Qt.Horizontal)
        self.slider.setAccessibleName("Translation progress")
        self.slider.setRange(0,self.scale)
        self.slider.setSingleStep(100)
        self.slider.setPageStep(1000)
        self.slider.valueChanged.connect(self.seek)
        self.slider.sliderPressed.connect(self.pause)
        self.slider.actionTriggered.connect(self.pause)
        self.position = label("0%","muted")
        self.position.setFixedWidth(46)
        self.jump = action("Show pose",self.locate,"line","Jump to the measured pose")
        self.inspect_button = decorate(action("Setup review",self.inspect_setup,"line",
            "Review translation layers, sections and all pairs"),"inspector")
        for item in (self.play,self.slider,self.position,self.jump,self.inspect_button):
            line.addWidget(item,1 if item is self.slider else 0)
        self.clock = C.QElapsedTimer()
        self.timer = C.QTimer(self)
        self.timer.setInterval(32)
        self.timer.timeout.connect(self.tick)

        col = box(self,margins=(18,15,18,12),spacing=8)
        header = box(horizontal=True)
        header.addWidget(label("Motion","big"), 1)
        self.open_setup = action("Open…", self.choose_setup, "line", "Recompute a saved motion setup")
        self.save_setup = action("Save…", self.choose_destination, "line", "Save this motion setup separately")
        header.addWidget(self.open_setup)
        header.addWidget(self.save_setup)
        col.addLayout(header)
        self.holder = label("","heading",True)
        col.addWidget(self.holder)
        self.origin = label("","muted",True)
        col.addWidget(self.origin)
        line = box(horizontal=True)
        self.load_button = action("Open spindle…", self.choose, "line", "Open a spindle STEP or ZIP")
        self.edit_group = action("Solids…",self.configure,"line","Select spindle solids, axis and datum")
        self.unload = action("Remove",lambda:self.attach(None))
        line.addWidget(self.load_button,1)
        line.addWidget(self.edit_group)
        line.addWidget(self.unload)
        col.addLayout(line)
        col.addWidget(rule())
        line = box(horizontal=True)
        self.axis = W.QComboBox()
        self.axis.setAccessibleName("Translation direction")
        self.axis.addItems(["Across X","Down Z"])
        self.axis.currentIndexChanged.connect(self.changed)
        line.addWidget(self.axis)
        self.offsets = []
        for axis in "YZ":
            field = W.QDoubleSpinBox()
            field.setAccessibleName(axis+" offset relative to part center in millimeters")
            field.setRange(-100000,100000)
            field.setToolTip(axis+" offset of holder base from part center (mm)")
            field.setDecimals(3)
            field.setButtonSymbols(W.QAbstractSpinBox.NoButtons)
            field.setSizePolicy(W.QSizePolicy.Ignored,W.QSizePolicy.Fixed)
            field.setMinimumSize(56,30)
            field.setAlignment(Qt.AlignCenter)
            field.valueChanged.connect(self.changed)
            line.addWidget(label(axis,"muted"))
            line.addWidget(field,1)
            self.offsets.append(field)
        col.addLayout(line)
        col.addWidget(label("Holder base from part center, mm","muted"))
        self.travel = label("","muted",True)
        col.addWidget(self.travel)
        self.diameter = label("", "muted", True)
        self.diameter.setToolTip("Largest exterior cylinder spanning 360° on this axis. It may have cutouts. "
                                 "This does not identify a model or establish its full envelope.")
        col.addWidget(self.diameter)
        col.addWidget(rule())
        self.rows = {}
        for target in ("fixture","part"):
            for name in ("holder","spindle"):
                key = name+"-"+target
                btn = action(_title(key),lambda k=key:self.select(k),"line")
                btn.setCheckable(True)
                btn.setMinimumHeight(32)
                col.addWidget(btn)
                self.rows[key] = btn
        self.detail = label("","muted",True)
        col.addWidget(self.detail)
        self.retry = action("Check again",self.refresh,"line")
        self.library = action("Change library…",sim.choose,"line")
        col.addWidget(self.retry)
        col.addWidget(self.library)
        col.addStretch()
        self.setup_note = label("", "muted", True)
        col.addWidget(self.setup_note)
        self.clear()

    @property
    def busy(self):
        return self.job is not None or self.delay.isActive()

    @property
    def active(self):
        return self.sim.scenes.currentWidget() is self.scene

    def pause(self):
        self.timer.stop()
        self.play.setText("Play")

    def toggle(self):
        if not self.data or not self.active or not self.sim.active or self.sim.host.job:
            return
        if self.timer.isActive():
            return self.pause()
        if self.slider.value()==self.scale:
            self.slider.setValue(0)
        self.initial = self.slider.value()
        self.clock.start()
        self.play.setText("Pause")
        self.timer.start()

    def tick(self):
        if not self.active or not self.sim.active or self.sim.host.job:
            return self.pause()
        frame = self.initial+int(self.scale*self.clock.elapsed()/5000)
        # Timer jitter must never skip a measured interference while playing.
        if self.selected:
            selected = self.data["results"][self.selected]
            t = selected["fraction"]
            if selected["status"]=="overlap" and self.initial < round(t*self.scale) <= frame:
                self.locate()
                return
        self.slider.setValue(frame)
        if self.slider.value()==self.scale:
            self.pause()

    def seek(self,value):
        if self.data:
            self.view.set_fraction(value/self.scale)
            self.position.setText(f"{value/self.scale:.1%}")

    def locate(self):
        self.pause()
        if self.data and self.selected:
            t = self.data["results"][self.selected]["fraction"]
            if t is not None:
                self.slider.setValue(round(t*self.scale))
                self.view.set_fraction(t)
                self.position.setText(f"{t:.1%}")

    def inspect_setup(self):
        if (not self.sim.active or not self.active or not self.data or self.busy or
                self.sim.host.job or self.sim.host.publication or W.QApplication.activeModalWidget()):
            return
        from .translation_panel import TranslationDialog
        self.pause()
        self.sim.link.stop()
        try:
            dialog=TranslationDialog(self)
        except ValueError as exc:
            self.detail.setText(str(exc))
            return
        try:
            dialog.exec()
        finally:
            dialog.deleteLater()

    def choose_setup(self):
        self.pause()
        path, _ = W.QFileDialog.getOpenFileName(self, "Open motion setup", "",
                                                "Motion setup (*.qmotion *.QMOTION)")
        if path:
            self.restore_setup(Path(path))

    def choose_destination(self):
        self.pause()
        name, _ = W.QFileDialog.getSaveFileName(
            self, "Save a new motion setup", "Motion setup.qmotion", "Motion setup (*.qmotion)",
            options=W.QFileDialog.DontConfirmOverwrite)
        if name:
            path = Path(name)
            self.publish_setup(path if path.suffix else path.with_suffix(".qmotion"))

    def _can_use_setup(self, path):
        w = self.sim.host
        return (self.sim.active and self.active and self.sim.fixture.body and self.sim.study
                and not w.job and not w.publication and path.is_absolute()
                and not (w.shelf and w.shelf.contains(path)))

    def publish_setup(self, path):
        from qcam_core import motion_record
        from . import motion_files
        if not self._can_use_setup(path) or self.busy or not self.data:
            return False
        f = self.sim.fixture
        try:
            payload = motion_record.pack(
                self.sim.source, f.body, f.offset, self.sim.study, self.sim.current(), self.spindle,
                ("X","Z")[self.axis.currentIndex()], tuple(field.value() for field in self.offsets),
                self.request, self.data, self.selected)
            motion_files.write(path, payload)
        except (ValueError, OSError):
            self.setup_note.setText("Setup unconfirmed. Use a new .qmotion name.")
            return False
        self.setup_note.setText("Setup saved · Reopen with the same original files.")
        return True

    def restore_setup(self, path):
        from qcam_core import motion_record
        from . import motion_files
        if not self._can_use_setup(path):
            return False
        f = self.sim.fixture
        try:
            state = motion_record.restore(motion_files.read(path), self.sim.source, f.body,
                                          self.sim.study, self.spindle)
            # The holder inputs have fewer decimals than a measured fixture transform.
            if any(v != round(v, field.decimals()) or not field.minimum() <= v <= field.maximum()
                   for v, field in zip(state.offset, self.offsets, strict=True)):
                raise ValueError
            converted = tuple(float(v) if v else 0. for v in state.offset)
            if motion.query(self.sim.source, f.body, state.placement, self.sim.study, state.index,
                            state.spindle, state.axis, converted) != state.request:
                raise ValueError
        except (ValueError, OSError, ArithmeticError, RecursionError):
            self.setup_note.setText("Cannot restore. Check the setup, part, fixture, library and spindle.")
            return False
        self.sim.pause()
        self.sim.jump(state.index)
        self.place(state.spindle, ("X","Z").index(state.axis), state.offset)
        f.set_offset(state.placement)
        if self.request != state.request:
            self.invalidate()
            self.setup_note.setText("Setup differs after restoration. Recheck the inputs.")
            return False
        self.restoring = state.selected
        self.setup_note.setText("Recomputing saved setup…")
        return True

    def choose(self):
        self.pause()
        w = self.sim.host
        path,_ = W.QFileDialog.getOpenFileName(w,"Open spindle",w._picker_directory(),
                                                "STEP or ZIP (*.step *.stp *.STEP *.STP *.zip *.ZIP)")
        if path:
            self.load(Path(path))

    def load(self,path):
        w = self.sim.host
        if w.shelf and w.shelf.contains(path):
            w.message("Choose a spindle outside the drafts folder.")
            return False
        self.pause()
        serial = self.serial

        def read(cancel):
            try:
                if path.suffix.lower()==".zip":
                    raw = motion.archive_bytes(path)
                    names = motion.spindle_archive.entries(raw)
                    if len(names)>1:
                        return raw,names
                    return motion.from_archive(raw,names[0])
                return motion.read_spindle(path)
            except ValueError as exc:
                return str(exc)

        def ready(result):
            if serial!=self.serial or not self.active or not self.sim.active:
                return
            if isinstance(result,tuple):
                raw,names = result
                member,ok = W.QInputDialog.getItem(w,"Spindle archive","STEP file",names,0,False)
                if ok and serial==self.serial:
                    w._start("Reading STEP…",lambda cancel:motion.from_archive(raw,member),ready)
            elif result.digest==motion.HTNC:
                self.attach(result)
            else:
                self.configure(result)

        return w._start("Reading spindle…",read,ready)

    def configure(self,spindle=None):
        w = self.sim.host
        spindle = spindle or self.spindle
        if not spindle or self.dialog or w.job or not self.active:
            return False
        self.pause()
        serial,reader = self.serial,w.reader

        def inspect(cancel):
            try:
                return motion.inspect_spindle(spindle,reader,cancel)
            except ValueError as exc:
                return str(exc)

        def show(records):
            if serial!=self.serial or not self.active or not self.sim.active:
                return
            known = spindle.digest==motion.HTNC
            dlg = SpindleDialog(spindle.name,records,w,
                                 selected=spindle.indices or ((1,2,3) if known else ()),
                                 axis=spindle.axis or ("+Y" if known else None),
                                 datum=spindle.datum or (0.,0.,0.))
            self.dialog = dlg

            def finish(code):
                self.dialog = None
                dlg.deleteLater()
                if (code==W.QDialog.Accepted and self.serial==serial and self.active
                        and self.sim.active and not w.job):
                    self.attach(spindle.bind(*dlg.selection()))
                    self.view.setFocus()

            dlg.finished.connect(finish)
            dlg.open()

        return w._start("Inspecting spindle solids…",inspect,show)

    def attach(self,spindle):
        self.spindle = spindle
        self.refresh()

    def cancel(self):
        self.pause()
        self.serial += 1
        self.delay.stop()
        if self.job:
            self.job.set()
        self.job = None

    def invalidate(self):
        self.cancel()
        self.request = self.data = self.selected = self.restoring = None
        self.setup_note.setText("Illustrative placement · Fixed orientation")
        self.save_setup.setEnabled(False)
        self.view.clear()
        self.transport.hide()
        for b in (*self.rows.values(),self.retry,self.library):
            b.hide()
        self.detail.clear()
        self.detail.setToolTip("")
        self.travel.clear()
        self.diameter.hide()
        self.diameter.clear()

    def clear(self):
        self.invalidate()
        self.place(None,0,(0.,0.))

    def place(self,spindle,axis,offsets):
        """Restore the inputs together before requesting any new result."""
        self.spindle = spindle
        for field, value in zip(self.offsets,offsets,strict=True):
            with C.QSignalBlocker(field):
                field.setValue(value)
        with C.QSignalBlocker(self.axis):
            self.axis.setCurrentIndex(axis)

    def changed(self,*args):
        if self.active:
            self.refresh(300)

    def refresh(self,delay=0):
        self.invalidate()
        f = self.sim.fixture
        if not f.body or not self.active:
            return
        self.view.bind(self.sim.source,f.body,f.offset)
        self.detail.setToolTip("")
        self.load_button.setText("Replace…" if self.spindle else "Open spindle…")
        self.edit_group.setVisible(bool(self.spindle))
        self.unload.setVisible(bool(self.spindle))
        if self.spindle:
            sp = self.spindle
            name = self.fontMetrics().elidedText(sp.name,Qt.ElideMiddle,250)
            if sp.indices:
                count = len(sp.indices)
                caption = f"{name} · {count} solid{'' if count==1 else 's'} · Axis {sp.axis}"
            elif sp.digest==motion.HTNC:
                caption = "HTNC spindle · Three solids · Axis +Y"
            else:
                caption = name+"\nBottom centered · Axis assumed +Z"
            self.origin.setText(caption)
            source = [sp.member or sp.name,sp.digest]
            if sp.archive:
                source.append("ZIP "+sp.archive)
            if sp.indices:
                source.extend(["Solids "+", ".join(map(str,sp.indices)),
                               "Datum "+", ".join(map(str,sp.datum))+" mm"])
            self.origin.setToolTip(escape("\n".join(source)))
        else:
            self.origin.setText("Spindle unassessed. Open a STEP or ZIP.")
            self.origin.setToolTip("")
        index = self.sim.current()
        tool = self.sim.study.choices[index].disk if index>=0 else None
        name = (tool.holder_name or "Fusion holder") if tool and tool.segments else "Holder unavailable"
        self.holder.setText(self.holder.fontMetrics().elidedText(name,Qt.ElideMiddle,280))
        self.holder.setToolTip(escape(f"{name}\n{tool.label}\n{self.sim.library.name}\n{tool.guid}") if tool else "")
        axis = ("X","Z")[self.axis.currentIndex()]
        try:
            self.request = motion.query(self.sim.source,f.body,f.offset,self.sim.study,index,
                                        self.spindle,axis,[field.value() for field in self.offsets])
        except ValueError as exc:
            self.detail.setText(str(exc)+" Choose a library with an embedded holder for this opening.")
            self.library.show()
            return
        self.detail.setText("Checking the translation…")
        self.delay.start(delay)

    def _check(self):
        serial, cancel = self.serial, Event()
        self.job = cancel
        args = (self.request,self.sim.source.raw,self.sim.fixture.body.raw,
                self.spindle,self.sim.host.reader,cancel)
        def run():
            data = motion.assess(*args)
            if not cancel.is_set():
                try:
                    self.completed.emit(serial,data)
                except RuntimeError:
                    pass
        Thread(target=run,name="QCAM translation",daemon=False).start()

    def _receive(self,serial,data):
        if (serial!=self.serial or not self.request or
                data.get("request_id")!=sha256(self.request).hexdigest()):
            return
        self.job = None
        if "error" in data:
            if self.restoring:
                self.setup_note.setText("Setup loaded · Recalculation failed")
                self.restoring = None
            self.detail.setText(data["error"])
            self.retry.show()
            return
        self.data = data
        self.view.set_motion(data["moving"],data["start"],data["end"])
        self.transport.show()
        self.slider.setValue(0)
        self.seek(0)
        axis = ("X","Z")[self.axis.currentIndex()]
        travel = TRAVEL_MM[0 if axis=="X" else 2]
        span = math.dist(data["start"],data["end"])
        self.travel.setText(f"{span:g} mm pass · VF-2SS {axis} travel {travel} mm"
                            if span<=travel else f"Span exceeds VF-2SS {axis} travel ({travel} mm)")
        if self.spindle:
            d = data["diameter"]
            self.diameter.setText(f"Axial face Ø{d:.6g} mm · Imported geometry" if d else
                                  "No axial cylinder measured")
            self.diameter.show()
        for key,b in self.rows.items():
            if key in data["results"]:
                b.show()
                r = data["results"][key]
                text = _title(key)+"   ·   "+_summary(r)
                b.setText(text)
                b.setAccessibleName(text)
                ink = {"overlap":"#ab391d","separated":"#23252b"}.get(r["status"],"#81561a")
                b.setStyleSheet("QPushButton {color:"+ink+";font-size:12px}"
                                "QPushButton:checked {background:#eaeef1;border-color:#cdd2d7}")
        self.save_setup.setEnabled(True)
        if self.restoring in data["results"]:
            self.select(self.restoring)
            self.restoring = None
            self.setup_note.setText("Setup recomputed · Illustrative placement")
            return
        priority = ("overlap","unassessed","uncertain","separated")
        self.select(min((key for key in self.rows if key in data["results"]),
                        key=lambda k:priority.index(data["results"][k]["status"])))

    def select(self,key):
        self.pause()
        self.selected = key
        for k,b in self.rows.items():
            b.setChecked(k==key)
        r = self.data["results"][key]
        kind,t = r["status"],r["fraction"]
        name,target = key.split("-")
        self.jump.setVisible(t is not None)
        if t is None:
            self.view.set_witness(None,0.)
            text = "Unassessed. The solid check could not finish."
        else:
            self.view.set_witness(name,t,r["common"],r["points"],target=target,kind=kind)
            self.locate()
            if kind=="overlap":
                text = f"{volume_text(r['volume'])} mm³ shared at {t:.2%} of the pass."
                if name=="spindle":
                    n = r["component"]
                    source = self.spindle.indices[n-1] if self.spindle.indices else n
                    text += f" Spindle solid {source}."
                text += " First contact unknown."
            elif kind=="separated":
                text = f"Entire pass checked. Gap at {t:.2%} is {r['gap']:.4g} mm. Exact minimum unknown."
            else:
                text = "Near contact or unresolved interval. Full separation unverified."
        self.detail.setText(text)
        self.detail.setToolTip(f"{r['evaluations']} solid checks\n"+self.data["request_id"])

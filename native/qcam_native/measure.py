"""Transient two-center selection. Only Pin or Update changes the document."""
from qcam_core import inspection, setup_project as core
from .qt_compat import Qt, QtCore as C, QtWidgets as W
from .setup_widgets import action, box, edit, label


class Measure(W.QWidget):
    def __init__(self, window, combo):
        super().__init__()
        self.w = window
        self.original = None
        self.body = None
        self.keys = ()
        self.active = False
        column = box(self, spacing=5)
        pair = box(horizontal=True, spacing=5)
        column.addLayout(pair)
        self.a = combo("First feature center", [])
        self.b = combo("Second feature center", [])
        self.plane = combo("Distance in model coordinates", [(s,s) for s in inspection.PLANES])
        self.plane.setSizePolicy(W.QSizePolicy.Fixed,W.QSizePolicy.Fixed)
        self.plane.setFixedWidth(70)
        self.swap = action("⇄", self.reverse, tip="Swap A and B")
        self.swap.setStyleSheet("font-size:18px;padding:0 6px")
        pair.addWidget(label("A", "heading"))
        pair.addWidget(self.a, 1)
        pair.addWidget(self.swap)
        pair.addWidget(label("B", "heading"))
        pair.addWidget(self.b, 1)
        pair.addWidget(self.plane)
        self.cancel = action("Cancel", self.stop, tip="Cancel measurement (Esc)")
        pair.addWidget(self.cancel)
        self.reading = label("", "result", True)
        self.reading.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        column.addWidget(self.reading)
        self.controls = W.QWidget()
        buttons = box(self.controls, True)
        self.name = edit("Measurement name", 48)
        self.name.setStyleSheet("QLineEdit{background:white}")
        self.name.setPlaceholderText("Name this measurement (optional)")
        self.remove = action("Remove pin", self.erase)
        self.pin = action("Pin", self.commit, "main")
        self.rim = action("Rim gap", self.preview, "line",
                          "Show nearest rim points. The saved dimension always uses centers.")
        self.rim.setCheckable(True)
        self.rim.hide()
        buttons.addWidget(self.name, 1)
        buttons.addWidget(self.rim)
        buttons.addWidget(self.remove)
        buttons.addWidget(self.pin)
        column.addWidget(self.controls)
        self.name.returnPressed.connect(self.commit)
        for field in (self.a, self.b, self.plane):
            field.currentIndexChanged.connect(self.preview)
        self.hide()

    def begin(self, original=None, start=None):
        w = self.w
        if self.active:
            self.reading.setFocus()
            return
        if not w.brief_active or w.job or w.publication or not w.doc or w.mode != "setup":
            return
        self.reset()
        body = w.doc.primary
        self.keys = tuple(inspection.anchors(body))
        if len(self.keys) < 2:
            w.message("This solid has fewer than two recognized hole or slot centers.")
            return
        self.body = body
        self.original = original
        self.generation = w.generation
        for field, key in ((self.a, original.start if original else start),
                           (self.b, original.end if original else None)):
            field.clear()
            field.addItem("Choose center", None)
            for k in self.keys:
                field.addItem(body.index.items[k].label, k)
            field.setCurrentIndex(field.findData(key) if key in self.keys else 0)
        self.plane.setCurrentIndex(inspection.PLANES.index(original.plane) if original else 0)
        self.name.setText(original.name if original else "")
        self.remove.setVisible(bool(original))
        self.pin.setText("Update centers" if original else "Pin centers")
        self.pin.setAccessibleName(self.pin.text())
        self.active = True
        w.message()
        w.tools.measure.setChecked(True)
        w.tools.select.setChecked(False)
        w.tools.annotations.hide()
        w.viewport.targets = {k:body.index.items[k].center_mm for k in self.keys}
        self.show()
        w._state()
        self.preview()
        (self.b if self.a.currentData() else self.a).setFocus(Qt.TabFocusReason)

    def confirm_transition(self):
        """A preview is local to Design and is absent from recovery drafts."""
        if not self.active:
            return True
        a,b = self.a.currentData(), self.b.currentData()
        if self.original:
            changed=(a,b,self.plane.currentData(),self.name.text()) != (
                self.original.start,self.original.end,self.original.plane,self.original.name)
        else:
            changed=bool((a and b) or self.name.text().strip())
        if changed:
            box=W.QMessageBox
            answer=box.question(self.w,"Discard this measurement?",
                "The current measurement has not been pinned. Cancel to keep editing it.",
                box.Discard|box.Cancel,box.Cancel)
            if answer!=box.Discard:
                self.w._state()
                (self.pin if self.pin.isEnabled() else self.a).setFocus()
                return False
        self.stop()
        return True

    def reset(self):
        self.active = False
        self.rim.setChecked(False)
        self.rim.hide()
        self.original = self.body = None
        self.keys = ()
        self.hide()
        if hasattr(self.w, "viewport"):
            self.w.viewport.targets = {}
            self.w.viewport.preview = None
            self.w.viewport.update()
            self.w.tools.measure.setChecked(False)
            self.w.tools.select.setChecked(True)
            doc = self.w.doc
            self.w.tools.annotations.setVisible(bool(doc and doc.view == "model" and
                                                    doc.inspection and doc.inspection.pins))

    def stop(self):
        self.reset()
        if self.w.doc and self.w.brief_active:
            self.w.tools.status(self.w.review_document())
        self.w._state()
        self.w.message()
        self.w.viewport.setFocus(Qt.OtherFocusReason)

    def toggle(self):
        if self.active:
            self.stop()
        else:
            self.begin()

    def pick(self, key):
        if not self.active or self.generation != self.w.generation:
            return
        if key not in self.keys or key not in dict(self.w.viewport._targets()):
            self.reading.setText("Choose a visible center or use the A and B lists.")
            return
        if not self.a.currentData() or self.b.currentData():
            self.b.setCurrentIndex(0)
            self.a.setCurrentIndex(self.a.findData(key))
            self.preview()
        elif key == self.a.currentData():
            self.reading.setText("A is already selected. Choose a different center for B.")
        else:
            self.b.setCurrentIndex(self.b.findData(key))
            self.pin.setFocus(Qt.TabFocusReason)

    def reverse(self):
        a,b = self.a.currentIndex(), self.b.currentIndex()
        with C.QSignalBlocker(self.a):
            self.a.setCurrentIndex(b)
        self.b.setCurrentIndex(a)
        self.preview()

    def pair(self):
        return inspection.Spacing.make(self.body, self.a.currentData(), self.b.currentData(),
                                       self.plane.currentData(), self.name.text())

    def preview(self):
        if not self.active:
            return
        v = self.w.viewport
        a,b = self.a.currentData(), self.b.currentData()
        v.preview = None
        complete = bool(a and b and a != b)
        self.controls.setVisible(complete or self.original is not None)
        self.swap.setEnabled(complete)
        if complete:
            try:
                row = self.pair().resolve(self.body)
            except core.SetupError as exc:
                self.pin.setEnabled(False)
                self.rim.hide()
                self.rim.setChecked(False)
                self.reading.setText(str(exc))
                v.update()
                return
            self.pin.setEnabled(True)
            witness = inspection.rim_witness(self.body,row)
            self.rim.setVisible(witness is not None)
            result = "Centers  "+inspection.caption(row)
            if witness:
                gap,points=witness
                value = f"{gap:.3f}" if gap >= .001 else "<0.001"
                result += f"      Rim gap  {value} mm"
                if self.rim.isChecked():
                    row=dict(row,endpoints=points,caption=f"Rim gap   {value} mm")
            else:
                self.rim.setChecked(False)
            self.reading.setText(result+"\nCenter offsets    "+inspection.offsets(row))
            self.pin.setToolTip("Save the selected center distance to this review.")
            v.preview = row
        else:
            self.pin.setEnabled(False)
            self.rim.hide()
            self.rim.setChecked(False)
            self.reading.setText("Choose a different center for B." if a and b else
                                 "Pick center B on the model or from the list." if a else
                                 "Pick center A on the model or from the list.")
            if a:
                v.preview = dict(start=a, endpoints=[v.targets[a]])
        if v.plane:
            self.w.tools.status(self.w.review_document())
        v.update()

    def commit(self):
        if not self.active or not self.pin.isEnabled():
            return
        try:
            self.apply(self.pair())
        except core.SetupError as exc:
            self.w.message(str(exc))

    def erase(self):
        if self.active and self.original:
            self.apply(None)

    def apply(self, pin):
        w = self.w
        if not self.active or not w.doc or w.doc.primary is not self.body:
            return
        current = w.review_document().inspection.pins
        if self.original and self.original not in current:
            w.message("This pin changed. Reopen it from the brief.")
            return
        updated = tuple(item for item in current if item != self.original)
        if pin:
            if len(updated) >= inspection.MAX_PINS:
                w.message(f"Keep up to {inspection.MAX_PINS} measurements per review.")
                return
            updated = (pin,) + updated
        if w.adjust_inspection(self.generation, pins=updated, explicit_measurements=True, annotations=True):
            self.reset()
            w._state()
            w.brief.summary()
            w.viewport.setFocus(Qt.OtherFocusReason)

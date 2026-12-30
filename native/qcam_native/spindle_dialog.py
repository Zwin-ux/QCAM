"""Explicit, session-only grouping of an inspected STEP assembly."""
from html import escape
import math

from .inspection_controls import choices, sync
from .part_viewport import PartViewport
from .qt_compat import Qt, QtCore as C, QtGui as G, QtWidgets as W
from .setup_widgets import action, box, edit, label, rule

AXES = ("+X", "-X", "+Y", "-Y", "+Z", "-Z")


def _preview(records):
    """One pickable span per supplied solid. Never substitute bounding boxes."""
    xyz, triangles, spans = [], [], []
    for record in records:
        mesh = record["mesh"]
        base = len(xyz)//3
        spans.append(dict(start=len(triangles), count=len(mesh["triangles"])))
        xyz.extend(mesh["vertices"])
        triangles.extend(i+base for i in mesh["triangles"])
    bounds = [(min if i < 3 else max)(r["bounds"][i] for r in records) for i in range(6)]
    return dict(schema="qcam.part/1", vertices=xyz, triangles=triangles, edges=(),
                faces=spans, bounds=bounds)


class _SpindleView(PartViewport):
    """Use the native picking and selection buffers, including after zoom."""
    caption = ""
    direction = datum = None

    def _annotations(self, painter, project, axis):
        self.component_caption = self.caption
        if self.datum is None:
            return
        origin = project(self.datum)
        clip = C.QRectF(self.rect()).adjusted(5,47,-5,-47)
        if not clip.contains(origin):
            self.component_caption = "Datum outside view"
            return
        ink = G.QColor("#47376c")
        painter.save()
        if self.direction:
            target = list(self.datum)
            target["XYZ".index(self.direction[1])] += 1 if self.direction[0]=="+" else -1
            ray = project(target)-origin
            ray = ray * (1 / max(math.hypot(ray.x(),ray.y()),1e-12))
            across = C.QPointF(-ray.y(),ray.x())
            end = origin+ray*34
            for color, width in ((G.QColor("white"),4), (ink,1.8)):
                painter.setPen(G.QPen(color,width,Qt.SolidLine,Qt.RoundCap))
                painter.drawLine(origin,end)
                for side in (-1,1):
                    painter.drawLine(end,end-ray*7+across*(side*4))
        painter.setPen(G.QPen(ink,2))
        painter.setBrush(G.QColor("white"))
        painter.drawEllipse(origin,4.,4.)
        painter.restore()


class SpindleDialog(W.QDialog):
    """Return the checked one-based IDs and source frame only on explicit Apply."""
    def __init__(self, name, records, parent=None, *, selected=(), axis=None, datum=(0.,0.,0.)):
        super().__init__(parent)
        self.setWindowTitle("Spindle assembly")
        self.resize(792,518)
        self.records = tuple(records)
        self.shown = ()
        self.setStyleSheet("""
            QListWidget {background:white; color:#252a30; font-size:13px; border:1px solid #e0e4e6;
                         border-radius:7px; outline:none; padding:3px;}
            QListWidget:focus {border-color:#215cd6;}
            QListWidget::item {padding:6px 4px; border-radius:4px;}
            QListWidget::item:selected {background:#e4edff; color:#1749ac;}
        """)
        col = box(self, margins=(21,18,21,16), spacing=12)
        top = box(horizontal=True)
        top.addWidget(label("Spindle assembly","big"))
        top.addStretch()
        filename = label("", "muted")
        filename.setText(filename.fontMetrics().elidedText(name,Qt.ElideMiddle,315))
        filename.setToolTip(escape(name))
        top.addWidget(filename)
        col.addLayout(top)

        body = box(horizontal=True,spacing=18)
        col.addLayout(body,1)
        left = box(spacing=6)
        body.addLayout(left,4)
        self.stack = W.QStackedWidget()
        self.view = _SpindleView()
        self.view._fit.setAutoDefault(False)
        self.empty = label("No mesh available for these solids.", "muted", True)
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setStyleSheet("background:#edf2f8; color:#626972")
        self.stack.addWidget(self.view)
        self.stack.addWidget(self.empty)
        left.addWidget(self.stack,1)
        controls = box(horizontal=True)
        self.hint = label("", "muted", True)
        controls.addWidget(self.hint,1)
        self.isolate = action("Checked only", self._refresh, "line",
                              "Show only the checked spindle solids")
        self.isolate.setCheckable(True)
        controls.addWidget(self.isolate)
        left.addLayout(controls)

        right = box(spacing=8)
        body.addLayout(right,3)
        title = box(horizontal=True)
        title.addWidget(label("Spindle group", "heading"))
        self.count = label("", "muted")
        title.addStretch()
        title.addWidget(self.count)
        right.addLayout(title)
        right.addWidget(label("Check the spindle solids. Leave out clamps and enclosures.",
                              "muted", True))
        self.solids = W.QListWidget()
        self.solids.setAccessibleName("Spindle solids in source order")
        self.solids.setAccessibleDescription("Use the arrows to inspect a solid and Space to check it.")
        self.solids.setMinimumSize(275,105)
        self.solids.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.solids.setTextElideMode(Qt.ElideRight)
        for record in self.records:
            b = record["bounds"]
            number = record["index"]
            size = " × ".join(f"{b[i+3]-b[i]:.5g}" for i in range(3))
            item = W.QListWidgetItem(f"Solid {number}     {size} mm")
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if number in selected else Qt.Unchecked)
            bounds = "   ".join(f"{k} {b[i]:g} to {b[i+3]:g}" for i,k in enumerate("XYZ"))
            item.setToolTip(f"Solid {number} · Source bounds in mm\n{bounds}")
            self.solids.addItem(item)
        right.addWidget(self.solids,1)
        self.details = label("", "muted", True)
        right.addWidget(self.details)
        right.addWidget(rule())

        direction = box(horizontal=True)
        direction.addWidget(label("Source axis"))
        self.axis = choices("Spindle axis from the mating datum into the body",
                            [("Choose axis",None)]+[(a,a) for a in AXES])
        self.axis.setFixedWidth(132)
        self.axis.setSizePolicy(W.QSizePolicy.Fixed,W.QSizePolicy.Fixed)
        self.axis.setToolTip("Direction from the mating datum into the spindle body")
        sync(self.axis, axis)
        direction.addWidget(self.axis)
        right.addLayout(direction)
        right.addWidget(label("Mating datum in source coordinates, mm", "muted"))
        fields = box(horizontal=True,spacing=5)
        self.datum = []
        for key, value in zip("XYZ",datum):
            field = edit(f"Mating datum {key} in millimeters")
            field.setText("0" if value == 0 else str(value))
            field.setMinimumWidth(56)
            field.setAlignment(Qt.AlignCenter)
            fields.addWidget(label(key,"muted"))
            fields.addWidget(field,1)
            self.datum.append(field)
        right.addLayout(fields)
        col.addWidget(rule())
        buttons = box(horizontal=True)
        self.status = label("","muted",True)
        buttons.addWidget(self.status,1)
        self.cancel = action("Cancel",self.reject)
        self.apply = action("Apply",self.accept,"main")
        self.apply.setDefault(True)
        buttons.addWidget(self.cancel)
        buttons.addWidget(self.apply)
        col.addLayout(buttons)

        self.view.facePicked.connect(self._pick)
        self.solids.currentRowChanged.connect(self._details)
        self.solids.itemChanged.connect(self._refresh)
        self.axis.currentIndexChanged.connect(self._refresh)
        for field in self.datum:
            field.textChanged.connect(self._refresh)
        if self.records:
            self.solids.setCurrentRow(0)
        self._refresh()
        self.solids.setFocus()

    def _details(self, row):
        if row < 0:
            self.details.clear()
            return
        r = self.records[row]
        note = "" if r.get("mesh") else " · No display mesh"
        self.details.setText(f"Solid {r['index']}  ·  {r['volume']:,.6g} mm³{note}")

    def _pick(self, generation, face):
        if generation == self.view.generation and 0 <= face < len(self.shown):
            row = self.shown[face]
            self.solids.setCurrentRow(row)
            item = self.solids.item(row)
            item.setCheckState(Qt.Unchecked if item.checkState()==Qt.Checked else Qt.Checked)

    def _checked(self):
        return sorted(r["index"] for i,r in enumerate(self.records)
                      if self.solids.item(i).checkState()==Qt.Checked)

    def _coordinates(self):
        try:
            texts = [f.text().strip() for f in self.datum]
            if len(texts)==3 and all(s.isascii() and "_" not in s for s in texts):
                point = list(map(float,texts))
                if all(abs(x)<=100000 for x in point):
                    return point
        except ValueError:
            pass
        return None

    def _refresh(self):
        checked = self._checked()
        self.count.setText(f"{len(checked)} of {len(self.records)} checked")
        if not checked:
            self.isolate.setChecked(False)
        self.isolate.setEnabled(bool(checked))
        active = [i for i,r in enumerate(self.records)
                  if not self.isolate.isChecked() or r["index"] in checked]
        shown = tuple(i for i in active if self.records[i].get("mesh"))
        view = self.view
        if shown != self.shown:
            self.shown = shown
            if shown:
                mesh = _preview([self.records[i] for i in shown])
                if not view.set_part(mesh,view.generation+1):
                    self.shown = ()
        self.stack.setCurrentWidget(view if self.shown else self.empty)
        missing = len(active)-len(self.shown)
        self.hint.setText(f"{missing} without a display mesh" if missing else
                          "Click a solid or press Space in the list.")
        coords = self._coordinates()
        axis = self.axis.currentData()
        if self.shown:
            faces = [face for face,i in enumerate(self.shown)
                     if self.records[i]["index"] in checked]
            view.caption = f"{len(faces)} checked in view"
            view.direction, view.datum = axis,coords
            view.set_overlay(view.generation,faces,(),None)
            view.setAccessibleName("Spindle assembly in source coordinates")
            view.setAccessibleDescription(view.caption+" · "+self.hint.text())

        if not self.records:
            problem = "No solids available."
        elif len(checked)>16:
            problem = "Choose at most 16 solids."
        elif coords is None:
            problem = "Enter X, Y and Z between −100000 and 100000 mm."
        elif not checked:
            problem = "Check at least one solid."
        elif axis not in AXES:
            problem = "Choose the axis pointing from the datum into the spindle."
        else:
            problem = ""
        self.apply.setEnabled(not problem)
        omitted = len(checked)-sum(self.records[i]["index"] in checked for i in self.shown)
        note = (f"{omitted} checked without a display mesh." if omitted else
                "User-defined grouping and placement · Source unverified")
        self.status.setText(problem or note)

    def selection(self):
        if not self.apply.isEnabled():
            raise ValueError("Incomplete spindle selection")
        return self._checked(), self.axis.currentData(), self._coordinates()

    def accept(self):
        if self.apply.isEnabled():
            super().accept()

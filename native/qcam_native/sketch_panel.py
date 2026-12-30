"""Temporary 2D sketch of a verified plate's projected stock face."""
from math import atan2, ceil, cos, floor, hypot, log10, pi, sin

from qcam_core.sketch import Sketch
from .setup_widgets import label, action, rule
from .qt_compat import QtCore as C, QtGui as G, QtWidgets as W, Qt, QShortcut


INK = "#18273D"
MUTED = "#52647A"
BLUE = "#215CD6"
TEAL = "#007C75"
CONSTRUCTION = "#8056AE"
REFERENCE = "#6A809B"

_TOOLS = (
    ("select", "Select", "S"),
    ("line", "Line", "L"),
    ("rectangle", "Rectangle", "R"),
    ("circle", "Circle", "C"),
)

def _label(layout, words="", role="muted"):
    field = label(words, role, True)
    layout.addWidget(field)
    return field


def _pen(color, width=1, dashed=False):
    return G.QPen(G.QColor(color), width, Qt.DashLine if dashed else Qt.SolidLine)


class _Canvas(W.QWidget):
    def __init__(self, panel):
        super().__init__(panel)
        self.panel = panel
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)
        self.setMinimumSize(390, 290)
        self.setAccessibleName("Plate sketch drawing area")
        self.setAccessibleDescription(
            "Use arrow keys to move the drawing cursor and Enter to place or select."
        )
        self.pointer = None
        self.raw_cursor = None
        self.snap_enabled = True

    def _view(self):
        sketch = self.panel.sketch
        scale = min(max(1, self.width() - 108) / sketch.width,
                    max(1, self.height() - 102) / sketch.height)
        left = (self.width() - sketch.width * scale) / 2
        bottom = (self.height() + sketch.height * scale) / 2
        return scale, left, bottom

    def to_screen(self, point):
        scale, left, bottom = self._view()
        return C.QPointF(left + point[0] * scale, bottom - point[1] * scale)

    def _set_pointer(self, point, modifiers=Qt.NoModifier):
        if not all(-100000 <= value <= 100000 for value in point):
            return False
        snap = not bool(modifiers & Qt.AltModifier)
        cursor = self.panel.sketch.snap(point, 9 / self._view()[0]) if snap else point
        if not all(-100000 <= value <= 100000 for value in cursor):
            return False
        self.raw_cursor, self.pointer, self.snap_enabled = point, cursor, snap
        self.panel.update_cursor()
        self.update()
        return True

    def _mouse_pointer(self, event):
        scale, left, bottom = self._view()
        pos = event.position()
        return self._set_pointer(((pos.x() - left) / scale, (bottom - pos.y()) / scale),
                                 event.modifiers())

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.setFocus()
            if self._mouse_pointer(event):
                self.panel.activate_point(self.pointer, self.raw_cursor)
        elif event.button() == Qt.RightButton:
            self.panel.cancel()

    def mouseMoveEvent(self, event):
        self._mouse_pointer(event)

    def leaveEvent(self, event):
        self.pointer = self.raw_cursor = None
        self.panel.update_cursor()
        self.update()
        super().leaveEvent(event)

    def keyPressEvent(self, event):
        directions = {
            Qt.Key_Left: (-1, 0), Qt.Key_Right: (1, 0),
            Qt.Key_Down: (0, -1), Qt.Key_Up: (0, 1),
        }
        key = event.key()
        sketch = self.panel.sketch
        if key == Qt.Key_Home:
            self._set_pointer((sketch.width / 2, sketch.height / 2))
        elif key in directions:
            dx, dy = directions[key]
            step = max(sketch.width, sketch.height) / 24
            if event.modifiers() & Qt.ShiftModifier:
                step /= 5
            x, y = self.raw_cursor or (sketch.width / 2, sketch.height / 2)
            self._set_pointer((x + step * dx, y + step * dy), event.modifiers())
        elif key in (Qt.Key_Return, Qt.Key_Enter):
            if self._set_pointer(self.raw_cursor or (sketch.width / 2, sketch.height / 2),
                                 event.modifiers()):
                self.panel.activate_point(self.pointer, self.raw_cursor)
        elif key in (Qt.Key_Delete, Qt.Key_Backspace):
            self.panel._delete()
        elif key == Qt.Key_Escape and self.panel.cancel():
            event.accept()
        else:
            super().keyPressEvent(event)

    def _line(self, painter, a, b):
        painter.drawLine(self.to_screen(a), self.to_screen(b))

    def _circle(self, painter, center, radius):
        screen_radius = radius * self._view()[0]
        painter.drawEllipse(self.to_screen(center), screen_radius, screen_radius)

    def _marker(self, painter, point, radius):
        center = self.to_screen(point)
        painter.drawRect(C.QRectF(center.x() - radius, center.y() - radius,
                                  radius * 2, radius * 2))

    def _reference_slot(self, painter, a, b, radius):
        direction = atan2(b[1] - a[1], b[0] - a[0])
        path = G.QPainterPath()
        for center, offset in ((a, pi / 2), (b, -pi / 2)):
            for i in range(19):
                angle = direction + offset + pi * i / 18
                point = self.to_screen((center[0] + radius * cos(angle),
                                        center[1] + radius * sin(angle)))
                if path.elementCount():
                    path.lineTo(point)
                else:
                    path.moveTo(point)
        path.closeSubpath()
        painter.drawPath(path)

    def _grid(self, painter):
        scale, left, bottom = self._view()
        approximate = 31 / scale
        decade = 10 ** floor(log10(approximate))
        step = next(factor * decade for factor in (1, 2, 5, 10)
                    if factor * decade >= approximate)
        painter.setPen(_pen("#D7E1ED"))
        for i in range(ceil(-left / scale / step),
                       floor((self.width() - left) / scale / step) + 1):
            x = left + i * step * scale
            painter.drawLine(C.QPointF(x, 0), C.QPointF(x, self.height()))
        for i in range(ceil((bottom - self.height()) / scale / step),
                       floor(bottom / scale / step) + 1):
            y = bottom - i * step * scale
            painter.drawLine(C.QPointF(0, y), C.QPointF(self.width(), y))
        return step

    def _dimension(self, painter, circle):
        """Place the leader outside the plate in the reserved top margin."""
        x, y = circle.a
        sign = 1 if x < self.panel.sketch.width / 2 else -1
        d = circle.radius / 2**.5
        rim = self.to_screen((x + sign*d, y + d))
        if not self.rect().contains(rim.toPoint()):
            return
        text = f"Ø {2*circle.radius:.3f} mm"
        w = painter.fontMetrics().horizontalAdvance(text) + 18
        run = min(120., max(28., .38 * (rim.y() - 22)))
        elbow = max(14 + w, min(self.width() - 14 - w, rim.x() + run*sign))
        tip = C.QPointF(elbow, 22)
        field = C.QRectF(elbow - (w if sign < 0 else 0), 10, w, 24)
        # Leave a small paper break where the leader crosses a nearby rim.
        painter.setPen(_pen("#FAFCFE", 3.8))
        painter.drawLine(rim, tip)
        painter.setPen(_pen(BLUE, 1.3))
        painter.drawLine(rim, tip)
        painter.setBrush(G.QColor(BLUE))
        painter.drawEllipse(rim, 2.5, 2.5)
        painter.drawRoundedRect(field, 4, 4)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(_pen("#FFFFFF"))
        painter.drawText(field, Qt.AlignCenter, text)

    def paintEvent(self, event):
        p = G.QPainter(self)
        p.setRenderHint(G.QPainter.Antialiasing)
        p.fillRect(self.rect(), G.QColor("#EDF2F8"))
        step = self._grid(p)
        panel = self.panel
        sketch = panel.sketch
        a, b = self.to_screen((0, 0)), self.to_screen((sketch.width, sketch.height))
        p.fillRect(C.QRectF(a, b).normalized(), G.QColor("#FAFCFE"))

        p.setPen(_pen(REFERENCE, 1, True))
        for item in sketch.original:
            if item.kind == "line":
                self._line(p, item.a, item.b)
            else:
                self._circle(p, item.a, item.radius)
        for start, end, radius in sketch.slots:
            self._reference_slot(p, start, end, radius)
            self._line(p, start, end)

        p.setPen(_pen(REFERENCE))
        for item in sketch.original:
            self._marker(p, item.a, 2)
        for start, end, _ in sketch.slots:
            self._marker(p, start, 2)
            self._marker(p, end, 2)

        for i, item in enumerate(sketch.entities):
            selected = i == panel.selection
            color = (BLUE if selected else CONSTRUCTION if item.construction else
                     TEAL if item.link else INK)
            p.setPen(_pen(color, 3 if selected else 1.7, item.construction))
            if item.kind == "line":
                self._line(p, item.a, item.b)
            else:
                self._circle(p, item.a, item.radius)
            p.setPen(_pen(color))
            self._marker(p, item.a, 2)
            if item.kind == "line":
                self._marker(p, item.b, 2)

        if panel.selection is not None:
            selected = sketch.entities[panel.selection]
            if selected.kind == "circle":
                self._dimension(p, selected)

        if panel.anchor is not None and self.pointer is not None:
            anchor, cursor = panel.anchor, self.pointer
            color = CONSTRUCTION if panel.construction.isChecked() else BLUE
            p.setPen(_pen(color, 1.6, True))
            if panel.tool == "line":
                self._line(p, anchor, cursor)
            elif panel.tool == "rectangle":
                p.drawRect(C.QRectF(self.to_screen(anchor), self.to_screen(cursor)).normalized())
            elif panel.tool == "circle":
                self._circle(p, anchor, hypot(cursor[0] - anchor[0], cursor[1] - anchor[1]))
        if self.pointer is not None and panel.tool != "select":
            q = self.to_screen(self.pointer)
            p.setPen(_pen(TEAL, 1.6))
            if panel.is_snapped():
                self._marker(p, self.pointer, 5)
            else:
                p.drawLine(q + C.QPointF(-5, 0), q + C.QPointF(5, 0))
                p.drawLine(q + C.QPointF(0, -5), q + C.QPointF(0, 5))

        p.setPen(_pen(MUTED))
        p.drawText(C.QPointF(14, self.height() - 14), f"Grid {step:g} mm")
        p.drawText(a + C.QPointF(-12, 18), "0")
        p.drawText(C.QPointF(b.x() + 9, a.y() + 5), sketch.plane[0])
        p.drawText(C.QPointF(a.x() - 19, b.y() + 5), sketch.plane[1])
        p.setPen(_pen(BLUE if self.hasFocus() else "#c2d0de", 2 if self.hasFocus() else 1))
        p.drawRect(self.rect().adjusted(1, 1, -2, -2))


class SketchPanel(W.QWidget):
    """Edit and verify an in-memory profile. The enclosing dialog owns closing."""

    def __init__(self, sim, parent=None):
        super().__init__(parent)
        self.sim, self.study = sim, sim.study
        self.sketch = Sketch(sim.source, sim.study, sim.stock)
        self.tool = "select"
        self.anchor = None
        self.selection = None
        self.error = ""
        self.setObjectName("plateSketch")
        if parent is None:
            self.setStyleSheet(sim.host.styleSheet())
        root = W.QVBoxLayout(self)
        root.setContentsMargins(6, 4, 6, 4)
        root.setSpacing(8)
        sketch = self.sketch
        origin = ", ".join(f"{value:g}" for value in sketch.origin)
        plane = W.QHBoxLayout()
        root.addLayout(plane)
        plane.addWidget(label(f"{sketch.plane} plane  ·  +{'XYZ'[sim.stock.axis]} face", "heading"))
        plane.addWidget(label(f"   {sketch.width:g} × {sketch.height:g} mm   /   Origin ({origin}) mm", "muted"))
        plane.addStretch()
        self.parent_label = label("", "muted")
        plane.addWidget(self.parent_label)

        toolbar = W.QHBoxLayout()
        toolbar.setSpacing(6)
        root.addLayout(toolbar)
        group = W.QButtonGroup(self)
        self.tool_buttons = {}
        for name, title, key in _TOOLS:
            button = self._button(toolbar, title, lambda name=name: self.set_tool(name))
            button.setCheckable(True)
            button.setToolTip(f"{title} ({key})")
            group.addButton(button)
            self.tool_buttons[name] = button
            self._shortcut(key, lambda name=name: self.set_tool(name))
        self.construction = W.QCheckBox("Construction")
        self.construction.toggled.connect(self._toggle_construction)
        toolbar.addWidget(self.construction)
        toolbar.addStretch()
        self.undo_button = self._button(toolbar, "Undo", self._undo)
        self.redo_button = self._button(toolbar, "Redo", self._redo)
        self.reset_button = self._button(toolbar, "Reset", self._reset)
        self._shortcut(G.QKeySequence.StandardKey.Undo, self._undo)
        self._shortcut(G.QKeySequence.StandardKey.Redo, self._redo)

        main = W.QHBoxLayout()
        main.setSpacing(12)
        root.addLayout(main, 1)
        self.canvas = _Canvas(self)
        main.addWidget(self.canvas, 1)

        scroll = W.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFixedWidth(264)
        scroll.setFrameShape(W.QFrame.NoFrame)
        side = W.QFrame()
        side.setObjectName("paper")
        scroll.setWidget(side)
        main.addWidget(scroll)
        sidebar = W.QVBoxLayout(side)
        sidebar.setContentsMargins(12, 10, 12, 10)
        sidebar.setSpacing(7)
        self.status_title = _label(sidebar, "", "result")
        self.status_detail = _label(sidebar)
        self.error_text = _label(sidebar, "", "message")
        self.error_text.hide()
        sidebar.addWidget(rule())
        self.selection_label = _label(sidebar, "", "heading")
        self.source_label = _label(sidebar)
        self.diameter_editor = W.QWidget()
        diameter_row = W.QHBoxLayout(self.diameter_editor)
        diameter_row.setContentsMargins(0, 0, 0, 0)
        self.diameter = W.QDoubleSpinBox()
        self.diameter.setAccessibleName("Circle diameter (mm)")
        self.diameter.setDecimals(5)
        self.diameter.setRange(0.00001, 200000)
        self.diameter.setSuffix(" mm")
        self.diameter.setKeyboardTracking(False)
        diameter_row.addWidget(self.diameter, 1)
        self.apply_diameter_button = self._button(diameter_row, "Apply", self._apply_diameter)
        self.apply_diameter_button.setAccessibleName("Apply circle diameter")
        sidebar.addWidget(self.diameter_editor)
        self.link_actions = W.QWidget()
        links = W.QHBoxLayout(self.link_actions)
        links.setContentsMargins(0, 0, 0, 0)
        links.setSpacing(5)
        self.copy_button = self._button(links, "Copy as guide", self._copy_reference)
        self.copy_button.setToolTip("Keep a detached construction circle at this diameter")
        self.copy_button.setAccessibleName("Copy as detached construction circle")
        self.edit_button = self._button(links, "Edit bore…", self._edit_bore)
        self.edit_button.setToolTip("Rebuild a solid and project the verified bore onto this sketch")
        sidebar.addWidget(self.link_actions)
        self.delete_button = self._button(sidebar, "Delete selected", self._delete_or_revert)
        sidebar.addStretch()
        sidebar.addWidget(rule())
        self.legend = _label(sidebar)
        status = W.QHBoxLayout()
        root.addLayout(status)
        self.hint = _label(status)
        status.setStretch(0, 1)
        self.coords = label("", "muted")
        status.addWidget(self.coords)
        footer = W.QHBoxLayout()
        root.addLayout(footer)
        _label(footer, "Temporary sketch   /   Only a single bore enlargement can transfer to a solid.")
        footer.setStretch(0, 1)
        self.review = action("Review enlargement…", self._review, "main")
        footer.addWidget(self.review)
        self.review.setToolTip("Check the 3D solid, including the slots, and recompute cutter coverage")
        self._loaded_diameter = None
        self.diameter.lineEdit().textChanged.connect(self._controls)
        self.diameter.valueChanged.connect(self._controls)
        self.set_tool("select")

    def _button(self, layout, words, callback):
        button = action(words, callback, "line")
        layout.addWidget(button)
        return button

    def _shortcut(self, key, action):
        shortcut = QShortcut(G.QKeySequence(key), self)
        shortcut.setContext(Qt.WidgetWithChildrenShortcut)
        shortcut.activated.connect(action)

    def _pending(self):
        return self._loaded_diameter is not None and self.diameter.text() != self._loaded_diameter

    def dirty(self):
        return self.sketch.dirty or self._pending()

    def _controls(self):
        pending = self._pending()
        ready = not pending
        for button in (*self.tool_buttons.values(), self.construction):
            button.setEnabled(ready)
        self.review.setEnabled(ready and bool(self.sketch.enlargement()) and self.anchor is None)
        self.undo_button.setEnabled(ready and self.sketch.can_undo)
        self.redo_button.setEnabled(ready and self.sketch.can_redo)
        self.reset_button.setEnabled(ready and (self.sketch.dirty or self.anchor is not None))
        self.delete_button.setEnabled(self.selection is not None)
        self.delete_button.setText("Revert typing" if pending else "Delete selected")
        self.apply_diameter_button.setEnabled(pending)
        self.link_actions.setEnabled(ready)

    def _delete_or_revert(self):
        if self._pending():
            self.diameter.lineEdit().setText(self._loaded_diameter)
            self.diameter.interpretText()
            self._controls()
        else:
            self._delete()

    def set_tool(self, name):
        if self._pending():
            return
        self.tool = name
        self.anchor = None
        self.selection = None
        self.error = ""
        self.tool_buttons[name].setChecked(True)
        self.canvas.setCursor(Qt.ArrowCursor if name == "select" else Qt.CrossCursor)
        self.canvas.setFocus()
        self._refresh()

    def _toggle_construction(self):
        self.anchor = None
        self.error = ""
        self._refresh()

    def cancel(self):
        if self._pending():
            self._delete_or_revert()
            return True
        if self.anchor is not None or self.selection is not None or self.error:
            self.anchor = self.selection = None
            self.error = ""
            self._refresh()
            return True
        return False

    def is_snapped(self):
        point = self.canvas.pointer
        return point is not None and self.canvas.snap_enabled and self.sketch.is_anchor(point)

    def update_cursor(self):
        axis = self.sketch.plane
        point = self.canvas.pointer
        if point is None:
            self.coords.setText(f"{axis[0]} / {axis[1]} (mm)")
            return
        snap = "  ·  Snapped" if self.tool != "select" and self.is_snapped() else ""
        self.coords.setText(f"{axis[0]} {point[0]:.3f}  ·  {axis[1]} {point[1]:.3f} mm{snap}")

    def activate_point(self, point, raw):
        if self._pending():
            self.diameter.setFocus()
            return
        self.error = ""
        if self.tool == "select":
            self.selection = self.sketch.hit(raw, 8 / self.canvas._view()[0], self.selection)
        elif self.anchor is None:
            self.anchor = point
        else:
            construction = self.construction.isChecked()
            try:
                if self.tool == "line":
                    self.sketch.line(self.anchor, point, construction=construction)
                    self.anchor = point
                elif self.tool == "rectangle":
                    self.sketch.rectangle(self.anchor, point, construction=construction)
                    self.anchor = None
                else:
                    radius = hypot(point[0] - self.anchor[0], point[1] - self.anchor[1])
                    self.sketch.circle(self.anchor, radius, construction=construction)
                    self.anchor = None
            except ValueError as error:
                self.error = str(error)
        self._refresh()

    def _history(self, action):
        if self._pending():
            return
        action()
        self.anchor = self.selection = None
        self.error = ""
        self._refresh()

    def _undo(self):
        if self.sketch.can_undo:
            self._history(self.sketch.undo)

    def _redo(self):
        if self.sketch.can_redo:
            self._history(self.sketch.redo)

    def _reset(self):
        self.canvas.pointer = self.canvas.raw_cursor = None
        self._history(self.sketch.reset)

    def _copy_reference(self):
        if self._pending():
            return
        self.error = ""
        try:
            self.sketch.copy_reference(self.selection)
        except ValueError as error:
            self.error = str(error)
        self._refresh()

    def _edit_bore(self):
        if self.selection is not None and not self._pending():
            edge = self.sketch.entities[self.selection]
            if edge.link:
                self._variant(edge.link.original_index, round(2 * edge.radius, 6))

    def _review(self):
        change = self.sketch.enlargement()
        if change and not self._pending():
            self._variant(*change)

    def _variant(self, index, diameter):
        # The dialog can publish a STEP, project or revision before Project
        # to sketch is clicked. Check for conflicting edits before it opens.
        if self._pending():
            self.diameter.setFocus()
            return
        if (self.sim.study is not self.study or not self.sim.active
                or self.sim.source is not self.sketch.source):
            self.error = "The source changed. Reopen the sketch."
            self._refresh()
            return
        self.error = self.sketch.variant_conflict(index)
        if self.error:
            self._refresh()
            return
        from .variant import VariantDialog
        dialog = VariantDialog(self.sim, index, diameter, sketch=self.window())
        baseline = self.sketch.entities

        def current():
            return (self.sketch.entities is baseline and dialog._current() and not dialog.job
                    and dialog.result is not None and dialog.record is not None
                    and dialog.changed.isChecked() and dialog.record["active"] == "child"
                    and dialog.view.study is dialog.result[1])

        def project():
            if not current():
                dialog.status.setText("Rebuild and select the variant before projecting.")
                return
            body, study, _ = dialog.result
            try:
                self.sketch.project_variant(index, body, study, dialog.record)
            except ValueError as error:
                dialog.status.setText(str(error))
                return
            self.error = ""
            self.selection = next(i for i, edge in enumerate(self.sketch.entities)
                                  if edge.link and edge.link.original_index == index)
            self._refresh()
            dialog.accept()

        dialog.project = action("Project to sketch", project, "line",
                                "Refresh linked bores from this variant. Keep detached copies fixed.")
        dialog.detail.insertWidget(dialog.detail.indexOf(dialog.inspect)+1, dialog.project)
        dialog.project.setEnabled(False)

        def refresh():
            dialog.project.setEnabled(current())

        dialog.changed.toggled.connect(refresh)
        # A checked button toggles before VariantDialog's clicked handler
        # swaps the displayed study. Refresh again once that swap completes.
        dialog.changed.clicked.connect(refresh)
        dialog.original.clicked.connect(refresh)
        dialog.size_field.valueChanged.connect(refresh)
        dialog.ready.connect(refresh, Qt.QueuedConnection)
        dialog.preview.clicked.connect(refresh)
        dialog.open_record.clicked.connect(refresh)
        if dialog.preview.isEnabled():
            dialog.rebuild()
        dialog.exec()
        dialog.deleteLater()

    def _delete(self):
        if self.selection is not None:
            self._history(lambda: self.sketch.delete(self.selection))

    def _apply_diameter(self):
        self.error = ""
        self.diameter.interpretText()
        try:
            self.sketch.set_radius(self.selection, self.diameter.value() / 2)
        except ValueError as error:
            self.error = str(error)
        self._refresh()

    def _refresh(self):
        sketch = self.sketch
        issue = sketch.issue()
        role = "message" if issue else "result"
        self.status_title.setText("Profile blocked" if issue else "Profile verified")
        if self.status_title.objectName() != role:
            self.status_title.setObjectName(role)
            self.status_title.style().unpolish(self.status_title)
            self.status_title.style().polish(self.status_title)
        self.status_detail.setText(issue or "Closed contours   ·   Construction excluded")
        self.error_text.setText(self.error)
        self.error_text.setVisible(bool(self.error))
        self._loaded_diameter = None
        circle_selected = (self.selection is not None
                           and sketch.entities[self.selection].kind == "circle")
        self.diameter_editor.setVisible(circle_selected)
        if circle_selected:
            self.diameter.setValue(2 * sketch.entities[self.selection].radius)
            self._loaded_diameter = self.diameter.text()
        self._controls()
        parent = next((e.link.source_key for e in sketch.entities if e.link), self.study.source_key)
        origin = "Original STEP" if parent == self.study.source_key else "Projected variant"
        self.parent_label.setText(f"{origin}   /   {parent[5:17]}")
        self.parent_label.setToolTip(f"Plate   {self.study.source_key}\nProjection   {parent}")
        self.link_actions.setVisible(bool(circle_selected and sketch.entities[self.selection].link))
        copies = sum(e.detached for e in sketch.entities)
        bores = sum(e.link is not None for e in sketch.entities)
        self.legend.setText(f"{bores} linked   ·   {copies} detached\n"
                            f"{len(sketch.slots)} slot references   /   dashed")
        self.delete_button.setVisible(self.selection is not None)
        if self.selection is None:
            self.selection_label.setText("Plate references")
            self.source_label.setText("Select a teal bore to edit its diameter or copy it as "
                                      "detached construction. The outer outline is the face silhouette.")
        else:
            entity = sketch.entities[self.selection]
            length = (hypot(entity.b[0] - entity.a[0], entity.b[1] - entity.a[1])
                      if entity.kind == "line" else 2 * entity.radius)
            if entity.link:
                link = entity.link
                self.selection_label.setText(f"Linked bore {link.index+1}")
                detail = f"Source Ø {link.diameter:g} mm"
                fixed = [e for e in sketch.entities if e.detached and e.a == entity.a]
                if fixed:
                    detail += f"\nDetached copy Ø {2*fixed[-1].radius:g} mm"
                elif abs(link.diameter - length) > 1e-6:
                    detail += "    /    local edit"
            elif entity.detached:
                self.selection_label.setText("Detached copy")
                detail = "Construction only. Changes to the source leave this circle fixed."
            else:
                self.selection_label.setText("Silhouette" if entity.silhouette else entity.kind.capitalize())
                detail = ("Length" if entity.kind == "line" else "Diameter") + f"   {length:.3f} mm"
                if entity.construction:
                    detail += "   /   Construction"
            self.source_label.setText(detail)
        start, end = {
            "select": ("Click again to cycle coincident circles. Delete removes a selection.", ""),
            "line": ("Choose the start of the line chain.", "Choose the next point. Esc ends the chain."),
            "rectangle": ("Choose the first corner.", "Choose the opposite corner. Esc cancels."),
            "circle": ("Choose the center.", "Choose a point on the circle. Esc cancels."),
        }[self.tool]
        self.hint.setText((end if self.anchor is not None else start)
                          + ("   /   Option bypasses snapping" if self.tool != "select" else ""))
        self.update_cursor()
        self.canvas.update()

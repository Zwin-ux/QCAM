"""Presentation of one virtual setup and the explicitly scoped reference."""
from pathlib import Path
from dataclasses import replace
from .design import GAP
from .qt_compat import Qt, QtCore as C, QtGui as G, QtWidgets as W
from .part_viewport import PartViewport
from .inspection_detail import Refinement
from .orbit_view import OrbitView, VIEWS, _basis, _dot, _entry_angles
from qcam_core import setup_project as core, inspection, structure, openings
from . import instruments
from .section import clip

BASE=Path(__file__).resolve().parents[1]
from .studio import STYLE


def label(value="", style="", wrap=False):
    field=W.QLabel()
    field.setTextFormat(Qt.PlainText)
    field.setObjectName(style)
    field.setText(value)
    field.setWordWrap(wrap)
    field.setSizePolicy(W.QSizePolicy.Ignored if wrap else W.QSizePolicy.Preferred,
                        W.QSizePolicy.Preferred)
    return field


class ContextLabel(W.QLabel):
    """Leave the name intact for accessibility and elide only its paint."""
    def __init__(self, text, style, elide=Qt.ElideMiddle):
        super().__init__()
        self.elide = elide
        self.setTextFormat(Qt.PlainText)
        self.setObjectName(style)
        self.setText(text)
        self.setMinimumWidth(0)
        self.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Preferred)

    def visible_text(self):
        return self.fontMetrics().elidedText(self.text(), self.elide, self.contentsRect().width())

    def paintEvent(self, event):
        p=G.QPainter(self)
        try:
            p.setPen(self.palette().windowText().color())
            area=self.contentsRect()
            p.drawText(area, self.alignment(), self.visible_text())
        finally:
            p.end()


class ActionButton(W.QPushButton):
    """Focused actions take precedence over page playback shortcuts."""
    def event(self,event):
        if (event.type()==C.QEvent.ShortcutOverride and self.hasFocus()
                and not event.modifiers() and event.key()==Qt.Key_Space):
            event.accept()
            return True
        return super().event(event)

    def keyPressEvent(self,event):
        if (self.hasFocus() and event.key() in (Qt.Key_Return,Qt.Key_Enter)
                and not event.modifiers()):
            event.accept()
            if not event.isAutoRepeat():
                self.click()
            return
        super().keyPressEvent(event)


class WorkspaceDialog(W.QDialog):
    """Restore an active modal's owner without taking focus back from another app."""

    def restore_after_popup(self, *combos):
        # Qt can leave the closed popup active after accepting a combo item.
        # Only the same visible modal may reclaim an empty or stale window.
        active = W.QApplication.activeWindow()
        dismissed = (active is not None and not active.isVisible()
                     and any(active is combo.view().window() for combo in combos))
        if ((active is None or dismissed) and W.QApplication.activeModalWidget() is self
                and W.QApplication.applicationState() == Qt.ApplicationActive
                and W.QApplication.activePopupWidget() is None and self.isVisible()
                and self.isEnabled() and not self.isMinimized()):
            self.activateWindow()

    def done(self, result):
        owner = self.parentWidget().window() if self.parentWidget() else None
        restore = (owner is not None and self.isActiveWindow()
                   and W.QApplication.activeModalWidget() is self
                   and W.QApplication.applicationState()==Qt.ApplicationActive)
        super().done(result)
        if (restore and owner.isVisible() and owner.isEnabled() and not owner.isMinimized()
                and W.QApplication.activeWindow() in (None,self)
                and W.QApplication.activeModalWidget() in (None,owner)):
            owner.activateWindow()


def action(caption,fn,style="",tip=""):
    b=ActionButton(caption)
    b.setObjectName(style)
    b.setCursor(Qt.PointingHandCursor)
    b.setAutoDefault(False)
    b.clicked.connect(lambda _:fn())
    b.setAccessibleName(tip or caption)
    if tip:
        b.setToolTip(tip)
    return b


def box(parent=None, horizontal=False, margins=(0,0,0,0), spacing=GAP):
    q=(W.QHBoxLayout if horizontal else W.QVBoxLayout)(parent)
    q.setContentsMargins(*margins)
    q.setSpacing(spacing)
    return q


def rule(vertical=False):
    r=W.QFrame()
    r.setObjectName("rule")
    (r.setFixedWidth if vertical else r.setFixedHeight)(1)
    return r


def group(buttons):
    g=W.QButtonGroup(buttons[0].parent() or buttons[0])
    for b in buttons:
        b.setCheckable(True)
        g.addButton(b)
    return g


def edit(name,limit=80):
    e=W.QLineEdit()
    e.setAccessibleName(name)
    e.setMaxLength(limit)
    e.setMinimumWidth(1)
    e.setSizePolicy(W.QSizePolicy.Ignored,W.QSizePolicy.Fixed)
    return e


def geometry_icon(kind):
    pix=G.QPixmap(40,40)
    pix.fill(Qt.transparent)
    p=G.QPainter(pix)
    p.setRenderHint(G.QPainter.Antialiasing)
    p.scale(2,2)
    p.setPen(G.QPen(G.QColor("#505c67"),1.3,Qt.SolidLine,Qt.RoundCap,Qt.RoundJoin))
    if kind=="part":
        p.drawPolygon(G.QPolygonF([C.QPointF(*xy) for xy in [(2,6),(10,2),(18,6),(18,14),(10,18),(2,14)]]))
        p.drawPolyline(G.QPolygonF([C.QPointF(*xy) for xy in [(2,6),(10,10),(18,6)]]))
        p.drawLine(10,10,10,18)
    elif kind=="fixture":
        p.drawEllipse(4,2,12,5)
        p.drawLine(4,5,4,15)
        p.drawLine(16,5,16,15)
        p.drawArc(4,12,12,6,0,-180*16)
    elif kind=="Pocket":
        p.drawRoundedRect(C.QRectF(2,4,16,12),3,3)
        p.drawRoundedRect(C.QRectF(5,7,10,6),1,1)
    elif kind=="Slot":
        p.drawRoundedRect(C.QRectF(1,6,18,8),4,4)
    elif kind=="face":
        p.drawPolygon(G.QPolygonF([C.QPointF(*xy) for xy in [(2,12),(7,5),(18,5),(13,12)]]))
    else:
        p.drawEllipse(3,3,14,14)
        if kind in ("Bore segment","Blind hole"):
            p.drawEllipse(6,6,8,8)
    p.end()
    pix.setDevicePixelRatio(2.)
    return G.QIcon(pix)


class SetupView(OrbitView):
    """Keep the native depth buffer, face IDs and drawing projection in sync."""
    datum=(0.,0.,0.)
    zoomChanged=C.Signal(int,float)
    plane=None
    centerPicked=C.Signal(str)
    targets=None
    measurement=None
    preview=None
    isolated=None
    hidden=()
    component_caption=""
    bore=None
    _bore_body=None
    _free=False
    zoom_limits=(.4,5.)
    retain_depth=True
    _framed=None

    def __init__(self):
        super().__init__()
        self._detail=Refinement(self)
        self.cube=instruments.ViewCube(self,self._camera)
        self.cube.hide()
        self.cameraChanged.connect(lambda _: self.cube.orient(*_basis(*self._rotation)[:2]))

    def resizeEvent(self,event):
        super().resizeEvent(event)
        self.cube.move(self.width()-91,5)

    def _camera(self,name):
        if self._free:
            target={"XY":"Top","XZ":"Front","YZ":"Right","Iso":"Isometric",
                    "Bottom":"Bottom","Back":"Back","Left":"Left"}
            self.look(target[name])
            self.setFocus()

    def _allow_camera(self,enabled):
        if self._free!=enabled:
            if self._framed:
                self._zoom=self._framed[1]
                self._framed=None
            self._free=enabled
            self._anchor=None
            self._cache=self._ids=self._selection=self._palette_ids=self._depths=None
            self._coverage_image=self._changed_mask=None
            self._pan=C.QPointF()
            self._drag=None
            self._preview=False
            self.unsetCursor()
            self._orient(VIEWS["Isometric"],"Isometric")
        self.cube.setVisible(enabled)
        self._fit.setVisible(not enabled)
        hints=("Select a face · Drag to orbit · Shift-drag to pan · Arrows rotate · F frames selection · "
               if enabled else "")
        self.setToolTip(hints+"Wheel or +/− zoom · Home fits")
        self.setAccessibleDescription(self.toolTip())

    def _ensure_model(self):
        if self._free:
            return super()._ensure_model()
        return PartViewport._ensure_model(self)

    @property
    def _refinement(self):
        return self._detail.visible_frame()

    def hideEvent(self,event):
        self._detail.reset()
        super().hideEvent(event)

    def _model(self,painter):
        if self._free and not self._preview:
            self._ensure_model()
        frame=self._detail.for_paint()
        if frame is None:
            return super()._model(painter)
        self._ground(painter)
        frame.paint(painter,self._faces)
        self._annotations(painter,self._model_point,None)

    def face_at(self,pos):
        frame=self._refinement
        if frame is None:
            return super().face_at(pos)
        if 42 <= pos.y() < self.height()-42 and 0 <= pos.x() < self.width():
            sample=frame.sample(pos)
            if sample is not None and frame.ids[sample]>=0:
                return frame.ids[sample]
        return None

    def _model_point(self,xyz):
        if self._free:
            return super()._model_point(xyz)
        return PartViewport._model_point(self,xyz)

    def keyPressEvent(self,event):
        if self._free:
            if name := instruments.projection_key(event):
                self._camera(name)
                event.accept()
                return
            return super().keyPressEvent(event)
        return PartViewport.keyPressEvent(self,event)

    def frame_opening(self,opening):
        if not self._free or not self._faces or self.selection_hidden():
            return
        # Preserve useful views, including the reverse of a through opening.
        # The transient frame must not reset the saved inspection zoom.
        if not self.plane:
            facing=_dot(opening.axis,_basis(*self._rotation)[2])
            if (abs(facing) if opening.kind=="Through hole" else facing) < .1:
                self._orient(_entry_angles(opening.axis),"Entry")
        self.frame_selection()

    def frame_selection(self):
        if self._free and self._faces:
            self._framed=self._faces,self.review_zoom()
            super().frame_selection()

    def review_zoom(self):
        # A framed selection uses a transient camera. The brief format
        # records a centered zoom, never a pan measured in viewport pixels.
        return float(self._framed[1] if self._framed else self._zoom)

    def _reset_review(self):
        if hasattr(self,"_detail"):
            self._detail.reset()
        super()._reset_review()
        self.bore=self._bore_body=None
        self._foot_mesh=self._depths=None
        self._bores={}
        if hasattr(self,"cube"):
            self._allow_camera(False)

    def _resolve_bore(self,doc,selected):
        if doc.components or doc.fixture or doc.view!="model":
            return None
        if self._bore_body is not doc.primary:
            self._bore_body=doc.primary
            self._bores={}
            try:
                for hole in openings.scan_openings(doc.primary):
                    if hole.kind=="Through hole" and not hole.reason:
                        self._bores[hole.key]=hole
            except (ValueError,TypeError,KeyError,IndexError):
                self._bores.clear()
        hole=self._bores.get(doc.selection)
        if hole and selected and frozenset(hole.faces)==frozenset(selected.face_ids):
            return hole

    def fit(self):
        old=self.review_zoom()
        self._framed=None
        super().fit()
        if old != self._zoom:
            self.zoomChanged.emit(self.generation,self._zoom)

    def _magnify(self,steps,pos=None):
        old=self._zoom
        super()._magnify(steps,pos if self._free else None)
        if old != self._zoom and not self._framed:
            self.zoomChanged.emit(self.generation,self._zoom)

    def _display_mesh(self):
        mesh=self._mesh
        if self.isolated:
            node=self.isolated
            start=mesh.spans[node["first"]].start
            end=mesh.spans[node["first"]+node["faces"]-1].stop
            edge=node["edge"]
            mesh=replace(mesh,triangles=mesh.triangles[start:end],owners=mesh.owners[start//3:end//3],
                         edges=mesh.edges[edge:edge+node["edges"]])
        elif self.hidden:
            triangles,owners,edges=[],[],[]
            for node in self.visible_leaves:
                start=mesh.spans[node["first"]].start
                end=mesh.spans[node["first"]+node["faces"]-1].stop
                first=node["edge"]
                triangles.extend(mesh.triangles[start:end])
                owners.extend(mesh.owners[start//3:end//3])
                edges.extend(mesh.edges[first:first+node["edges"]])
            mesh=replace(mesh,triangles=tuple(triangles),owners=tuple(owners),edges=tuple(edges))
        return clip(mesh,self.plane) if self.plane else mesh

    def _world_bounds(self):
        if self.isolated:
            return tuple(self.isolated["bounds"])
        return super()._world_bounds()

    def is_removed(self, xyz):
        if not self.plane:
            return False
        axis,middle,sign=self.plane
        return (xyz[axis]-middle)*sign>0

    def selection_hidden(self,doc=None):
        faces=self._faces
        if doc is not None:
            selected=doc.primary.index.items.get(doc.selection)
            faces=selected.face_ids if selected else ()
        if not self.plane or not faces:
            return False
        m=self._mesh
        return all(self.is_removed(m.xyz[m.triangles[k+j]]) for f in faces
                   for k in m.spans[f] for j in range(3))

    def inspect(self, doc):
        plane=inspection.plane(doc)
        self._allow_camera(bool(doc.inspection and doc.view=="model" and
                                not doc.components and not doc.fixture and not plane))
        isolate=doc.inspection and doc.inspection.isolate
        selected=doc.primary.index.items.get(doc.selection)
        self.bore=self._resolve_bore(doc,selected)
        self.component_caption=""
        if doc.components:
            self.component_caption=("Isolated    " if isolate else "")+(
                selected.label if selected else structure.name(doc.components[0]))
            self.set_overlay(self.generation,selected.face_ids if selected and not isolate else (),(),None)
        focused=structure.node_for(doc.primary.mesh,doc.selection) if isolate else None
        hidden=doc.inspection.hidden if doc.inspection and not isolate else ()
        if plane!=self.plane or focused is not self.isolated or hidden!=self.hidden:
            self.hidden=hidden
            self.visible_leaves=[n for n in doc.components if not n["children"] and structure.key(n) not in hidden]
            self.isolated=focused
            self.plane=plane
            self._cache=self._ids=self._selection=self._palette_ids=None
        state=doc.inspection
        self.measurement=(state.pins[0].resolve(doc.primary)
                          if state and state.annotations and state.pins else None)
        if self._framed and self._faces!=self._framed[0]:
            self._anchor=None
            self._pan=C.QPointF()
            self._zoom=self._framed[1]
            self._framed=None
        if state and not self._framed:
            self._zoom=state.zoom
        self.update()

    def _safe_area(self):
        return C.QRectF(12, 54, self.width()-24, self.height()-108)

    def _click(self,event):
        if self._pick_center(event):
            return
        pos=event.position()
        # Face-on walls have no projected area. Pick empty pixels only
        # inside one verified through aperture normal to the view.
        if (self._free and not self.targets and self._safe_area().contains(pos)
                and self.face_at(pos) is None):
            eye=_basis(*self._rotation)[2]
            image=self._cache[0]
            scale=self._scale*self._target(image).width()/image.width()
            hits=[]
            for hole in self._bores.values():
                if abs(_dot(hole.axis,eye))>1-1e-9:
                    offset=pos-self._model_point(hole.center)
                    if C.QPointF.dotProduct(offset,offset)<(hole.diameter*scale/2)**2:
                        hits.append(hole.faces[0])
            if len(hits)==1:
                self.facePicked.emit(self.generation,hits[0])
                event.accept()
                return
        super()._click(event)

    def _center_visible(self,center,point):
        if not self._safe_area().contains(point) or self.is_removed(center):
            return False
        if not self._free:
            return True
        frame=self._refinement
        if frame is not None:
            sample,scale,depths=frame.sample(point),frame.scale,frame.depths
        else:
            sample,scale,depths=self._sample_at(point),self._scale,self._depths
        z=(_dot(_basis(*self._rotation)[2],center)-self._origin[2])*scale
        return sample is not None and depths[sample]<=z+1.5

    def _targets(self):
        if self.targets and self._cache and self._mode=="model":
            for key,center in self.targets.items():
                point=self._model_point(center)
                if self._center_visible(center,point):
                    yield key,point

    def _pick_center(self,event):
        if event.button()==Qt.LeftButton and self.targets:
            hits=[key for key,p in self._targets() if (p-event.position()).manhattanLength()<=9]
            if len(hits)==1:
                self.centerPicked.emit(hits[0])
                event.accept()
                return True
        return False

    def mousePressEvent(self,event):
        # OrbitView decides on release whether a press was a click or drag.
        if self._free:
            super().mousePressEvent(event)
        elif not self._pick_center(event):
            PartViewport.mousePressEvent(self,event)

    def _dimensions(self,painter,project):
        row=self.preview if self.targets else self.measurement
        area=self._safe_area()
        ink=G.QColor("#123eee")
        if self.targets:
            painter.save()
            painter.setPen(G.QPen(G.QColor("#ffffff"),1))
            painter.setBrush(ink)
            visible=dict(self._targets())
            for pt in visible.values():
                painter.drawEllipse(pt,3.2,3.2)
            painter.restore()
            if row and any(key and key not in visible for key in (row.get("start"),row.get("end"))):
                painter.save()
                painter.setPen(G.QColor("#82420b"))
                painter.drawText(C.QRectF(12,42,self.width()-120,28),
                                 Qt.AlignLeft|Qt.AlignVCenter,"Selected center outside view or hidden")
                painter.restore()
                return
        if not row:
            return
        points=[project(p) for p in row["endpoints"]]
        if not self.targets and any(not self._center_visible(q,p) for q,p in zip(row["endpoints"],points)):
            return
        if any(self.is_removed(p) for p in row["endpoints"]) or any(not area.contains(p) for p in points):
            return
        painter.save()
        painter.setPen(G.QPen(ink,1.3))
        painter.setBrush(G.QColor("#fcfffe"))
        if len(points)==2 and (points[0]-points[1]).manhattanLength()>=22:
            a,b=points
            u=b-a
            normal=C.QPointF(u.y(),-u.x())/(u.x()**2+u.y()**2)**0.5
            caption=row.get("caption") or inspection.caption(row)
            width=painter.fontMetrics().horizontalAdvance(caption)+22
            # Favor the side with room for two leaders and a fully legible label.
            best=None
            for size in (108,-108,84,-84,58,-58,36,-36,18,-18):
                delta=normal*size
                center=(a+b)*.5+delta
                rect=C.QRectF(center.x()-width/2,center.y()-14,width,28)
                if (area.contains(rect) and area.contains(a+delta) and area.contains(b+delta)
                        and not any(rect.adjusted(-10,-10,10,10).contains(p) for p in points)):
                    best=delta,rect
                    break
            if best:
                delta,rect=best
                for pt in points:
                    painter.drawLine(pt,pt+delta)
                painter.drawLine(a+delta,b+delta)
                painter.setPen(G.QPen(G.QColor("#b2cfc8"),1))
                painter.drawRoundedRect(rect,7,7)
                painter.setPen(ink)
                painter.drawText(rect,Qt.AlignCenter,caption)
        for tag,pt in zip("AB",points):
            painter.setPen(G.QPen(G.QColor("#ffffff"),1.2))
            painter.setBrush(ink)
            painter.drawEllipse(pt,10.,10.)
            painter.drawText(C.QRectF(pt.x()-10,pt.y()-10,20,20),Qt.AlignCenter,tag)
        painter.restore()

    def _ground(self,painter):
        # Only use the bounding rectangle if all four corners really touch.
        if (self._scene or self.plane or self.isolated or self.hidden or self.component_caption or
                self._rotation!=VIEWS["Isometric"]):
            return
        if getattr(self,"_foot_mesh",None) is not self._mesh:
            self._foot_mesh=self._mesh
            x,y,z,a,b,_=self._mesh.bounds
            corners=((x,y,z),(a,y,z),(a,b,z),(x,b,z))
            touched={tuple(round(c,5) for c in xyz) for xyz in self._mesh.xyz if abs(xyz[2]-z)<1e-5}
            self._foot=corners if all(tuple(round(c,5) for c in pt) in touched for pt in corners) else ()
        if self._foot:
            instruments.footprint(painter,[self._model_point(pt) for pt in self._foot])

    def _callout(self,painter,project,*,leader=True):
        from .cut_view import _plane, _rim
        h=self.bore
        if (not h or self.plane or self._scene or self._ghost or
                self._faces!=frozenset(h.faces)):
            return False
        center,u,v,normal=_plane(h,project)
        facing=_dot(h.axis,_basis(*self._rotation)[2])
        if abs(facing)<.04:
            return False
        if facing<0:
            center-=normal*h.depth
        path=_rim(center,u,v,h.diameter*.5)
        area=self._safe_area()
        if not area.intersects(path.boundingRect()):
            return False
        aperture=G.QPainterPath()
        anchors=[]
        frame=self._refinement
        if frame is None:
            image=self._cache[0]
            target=self._target(image)
            sample_at,ids,depths,scale=self._sample_at,self._ids,self._depths,self._scale
        else:
            image,target=frame.image,frame.target
            sample_at,ids,depths,scale=frame.sample,frame.ids,frame.depths,frame.scale
        ratio=target.width()/image.width()
        # Resolve the lip's host plane at the actual pixel center. A nearer
        # face (for example, the wall of a boss) suppresses the covered arc.
        if self._free:
            x,y,eye=_basis(*self._rotation)
            nx,ny=_dot(x,h.axis),_dot(y,h.axis)
            cz=(_dot(eye,h.center)-self._origin[2]-min(facing,0.)*h.depth)*scale
            cx=(center.x()-target.x())/ratio
            cy=(center.y()-target.y())/ratio

        def visible(pt):
            if self._free:
                outward=pt-center
                length=(outward.x()**2+outward.y()**2)**.5
                sample=sample_at(pt+outward*(1.65*ratio/max(.01,length)))
                if sample is None or ids[sample]<0:
                    return False
                py,px=divmod(sample,image.width())
                # The integer scanline coordinates in _surface are the
                # nominal sample locations in this raster.
                z=cz-((px-cx)*nx+(py-cy)*ny)/facing
                return abs(z-depths[sample])<.07
            return any(self.face_at(pt+C.QPointF(dx,dy)) in self._faces
                       for dx,dy in ((0,0),(1,0),(-1,0),(0,1),(0,-1)))

        active=False
        for i in range(129):
            pt=path.pointAtPercent(i/128.)
            if not area.contains(pt) or not visible(pt):
                active=False
                continue
            if active:
                aperture.lineTo(pt)
            else:
                aperture.moveTo(pt)
            active=True
            if not self._free or not self.cube.geometry().contains(pt.toPoint()):
                anchors.append(pt)
        if not anchors:
            return False
        painter.strokePath(aperture,G.QPen(G.QColor("#123eee"),2.25))
        if not leader:
            return True
        right=area.right()-center.x()>=center.x()-area.left()-48
        point=(max if right else min)(anchors,key=lambda pt:pt.x())
        instruments.leader(painter,point,f"Ø{h.diameter:.6g} mm",area,side=1 if right else -1)
        return True

    def _annotations(self,painter,project,axis):
        if self.component_caption:
            return
        if not axis:
            if self.measurement and not self.targets:
                self._callout(painter,project,leader=False)
            self._dimensions(painter,project)
        if self.measurement or self.targets or self.is_removed(self.datum):
            return
        if not axis and self._callout(painter,project):
            return
        point=project(self.datum)
        painter.save()
        painter.setPen(G.QPen(G.QColor("#146859"),1.5))
        painter.setBrush(G.QColor("#ffffff"))
        painter.drawEllipse(point,4.,4.)
        for dx,dy in [(1,0),(0,1)]:
            v=C.QPointF(dx*10,dy*10)
            painter.drawLine(point-v,point+v)
        painter.restore()

    def set_selection(self,doc):
        self.datum=doc.datum
        item=doc.primary.index.items.get(doc.selection)
        self._selected_id="fixture" if doc.selection=="fixture" else None
        self.set_overlay(self.generation, item.face_ids if item else (), (), None)
        self.set_view(doc.view)
        self.inspect(doc)


class ReferenceDialog(W.QDialog):
    def __init__(self,parent):
        super().__init__(parent)
        self.setWindowTitle("Compatibility")
        self.resize(550,470)
        col=box(self,False,(22,20,22,18),10)
        col.addWidget(label("Haas VF-2SS references","heading"))
        col.addWidget(label("Table reference   914 × 356 mm   ·   Nominal metric dimensions","muted"))
        col.addWidget(label("Implemented in Create Mill","heading"))
        col.addWidget(label("Changing mm and in converts the displayed datum and fixture offsets. The project stores millimeters and keeps both STEP files unchanged.","",True))
        col.addWidget(label("Based on the unit convention in Haas Setting 9. The reference does not control this virtual setup.","muted",True))
        col.addWidget(rule())
        col.addWidget(label("CAM and controller compatibility","heading"))
        grid=W.QTableWidget(5,3)
        grid.setHorizontalHeaderLabels(["Source","NGC","Classic"])
        grid.setAccessibleName("Ten unverified CAM and controller combinations")
        grid.verticalHeader().hide()
        grid.verticalHeader().setDefaultSectionSize(27)
        grid.horizontalHeader().setSectionResizeMode(W.QHeaderView.Stretch)
        grid.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
        grid.setSelectionMode(W.QAbstractItemView.NoSelection)
        for i,source in enumerate(inspection.PRODUCTS):
            for j,val in enumerate((source,"E0 · Unverified","E0 · Unverified")):
                grid.setItem(i,j,W.QTableWidgetItem(val))
        grid.setMinimumHeight(175)
        self.table=grid
        col.addWidget(grid)
        col.addWidget(label("No controller emulation, hardware connection or motion assessment.","muted",True))
        bottom=box(horizontal=True)
        bottom.addStretch()
        bottom.addWidget(action("Done",self.accept,"main"))
        col.addLayout(bottom)

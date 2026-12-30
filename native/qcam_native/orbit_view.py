"""Orthographic inspection of an unchanged STEP mesh, with depth-tested selection."""
from math import asin, atan2, ceil, cos, degrees, radians, sin, sqrt

from .part_viewport import PartViewport, _surface, _outlines, _finish
from .qt_compat import Qt, QtCore as C, QtGui as G, Signal


VIEWS = {
    "Isometric": (-45.,degrees(asin(1/sqrt(3)))),
    "Top": (-90.,90.), "Bottom": (-90.,-90.),
    "Front": (-90.,0.), "Back": (90.,0.),
    "Left": (180.,0.), "Right": (0.,0.),
}


def _basis(azimuth, elevation):
    ca,sa = cos(radians(azimuth)),sin(radians(azimuth))
    ce,se = cos(radians(elevation)),sin(radians(elevation))
    # Screen X right, Y down, Z toward the viewer.
    return (-sa,ca,0.), (ca*se,sa*se,-ce), (ca*ce,sa*ce,se)


def _entry_angles(axis):
    x,y,z=axis
    azimuth=degrees(atan2(y,x)) if abs(x)+abs(y)>1e-7 else -90.
    return azimuth,degrees(asin(max(-1.,min(1.,z))))


def _dot(vec,p):
    return vec[0]*p[0]+vec[1]*p[1]+vec[2]*p[2]


class OrbitView(PartViewport):
    """Supports a single part. Each orientation gets its own raster and hit buffer."""
    cameraChanged = Signal(str)
    zoom_limits = (.35,12.)
    retain_depth = False

    def __init__(self):
        super().__init__()
        self._fit.hide()
        self._fit.setAutoDefault(False)
        self.bounds_button.hide()
        self._drag = None
        self._pan = C.QPointF()
        self._anchor = None
        self._rotation = VIEWS["Isometric"]
        self._view_name = "Isometric"
        self._origin = None
        self._preview = False
        self.setToolTip("Click a face · Drag to orbit · Shift-drag to pan · Wheel to zoom · Home to fit")

    def set_part(self,part,generation):
        if not super().set_part(part,generation):
            return False
        self._anchor = None
        self._rotation = VIEWS["Isometric"]
        self._view_name = "Isometric"
        self._origin = None
        self._drag = None
        self._preview = False
        self.setAccessibleDescription("Pick a surface. Arrow keys rotate. Plus and minus zoom. Home fits the part.")
        return True

    def look(self,name,axis=None):
        if name in VIEWS:
            rotation=VIEWS[name]
        elif axis is not None and name=="Entry":
            rotation=_entry_angles(axis)
        else:
            return
        self.fit()
        self._orient(rotation,name)

    def _orient(self,angles,name="Custom"):
        if self._rotation!=angles:
            self._cache = self._ids = self._selection = self._palette_ids = None
            self._depths = None
            self._coverage_image = self._changed_mask = None
            self._rotation = angles
        self._view_name = name
        self.cameraChanged.emit(name)
        self.update()

    def keep_orientation(self):
        """Keep the camera when its previous reference face goes away."""
        self._orient(self._rotation)

    def _compass_axes(self):
        return tuple(zip(*_basis(*self._rotation)[:2]))

    def _model_title(self):
        return ("Rotating" if self._preview else self._view_name)+("   ·   Outline" if self._preview else "")

    def _ensure_model(self):
        if self._cache is not None or not self._mesh:
            return
        right,down,eye = _basis(*self._rotation)
        pts = [(_dot(right,q),_dot(down,q),_dot(eye,q)) for q in self._mesh.xyz]
        extents = [(min(p),max(p)) for p in zip(*pts)]
        cx,cy,cz = self._origin = tuple((lo+hi)*.5 for lo,hi in extents)
        dx,dy = (hi-lo for lo,hi in extents[:2])
        size = min(1344,max(820,ceil(max(self.width(),self.height())*1.3)))
        factor = self._scale = (size-10)/max(dx,dy,1e-10)
        w,h = ceil(dx*factor)+10,ceil(dy*factor)+10
        points = [(w/2+(x-cx)*factor,h/2+(y-cy)*factor,(z-cz)*factor) for x,y,z in pts]
        self._projected = points
        image,depths,self._ids = _surface(points,self._mesh.triangles,w,h,self._mesh.owners,
                                         paints=[(207,207,211)])
        _finish(image)
        if self.retain_depth:
            self._depths=depths
        self._cache = (image,_outlines(points,self._mesh.edges,depths,w,h))
        if self._anchor:
            self._center_anchor(right,down,cx,cy,self._scale*self._target(image).width()/w)

    def _center_anchor(self,right,down,cx,cy,scale):
        # A camera target lives in the model. Its old screen displacement
        # has no meaning after an orbit, particularly at an edge-on angle.
        px,py=_dot(right,self._anchor),_dot(down,self._anchor)
        self._pan=C.QPointF(cx-px,cy-py)*scale

    def _model_point(self,xyz):
        self._ensure_model()
        right,down,_ = _basis(*self._rotation)
        image = self._cache[0]
        target = self._target(image)
        scale = self._scale*target.width()/image.width()
        return target.center()+C.QPointF((_dot(right,xyz)-self._origin[0])*scale,
                                        (_dot(down,xyz)-self._origin[1])*scale)

    def _target(self,image):
        return super()._target(image).translated(self._pan)

    def resizeEvent(self,event):
        super().resizeEvent(event)
        if self._cache and not self._pan.isNull() and event.oldSize().isValid():
            image=self._cache[0]
            def fit(size):
                return min((size.width()-38)/image.width(),(size.height()-98)/image.height())
            old=fit(event.oldSize())
            if old>0 and fit(event.size())>0:
                self._pan*=fit(event.size())/old

    def fit(self):
        self._anchor = None
        self._pan = C.QPointF()
        super().fit()

    def frame_selection(self):
        self._frame_faces(self._faces)

    def _frame_faces(self, faces):
        """Frame indexed mesh faces without changing the current selection or overlay."""
        if not self._mesh or not faces:
            return
        self._ensure_model()
        image=self._cache[0]
        ids={self._mesh.triangles[i+j] for f in faces
             for i in self._mesh.spans[f] for j in range(3)}
        if not ids:
            return
        xs,ys,_=zip(*(self._projected[i] for i in ids))
        self._anchor=tuple((min(values)+max(values))*.5
                           for values in zip(*(self._mesh.xyz[i] for i in ids)))
        self._pan=C.QPointF()
        PartViewport.fit(self)
        target = self._target(image)
        ratio = target.width()/image.width()
        self._zoom = min(self.zoom_limits[1],max(1.,.69*min((self.width()-38)/max((max(xs)-min(xs))*ratio,1),
                                             (self.height()-98)/max((max(ys)-min(ys))*ratio,1))))
        self._center_anchor(*_basis(*self._rotation)[:2],*self._origin[:2],
                            self._scale*ratio*self._zoom)
        self.update()

    def _magnify(self,steps,pos=None):
        start=self._zoom
        low,high=self.zoom_limits
        self._zoom=max(low,min(high,self._zoom*1.15**max(-10,min(10,steps))))
        pivot=C.QPointF() if pos is None else pos-C.QPointF(self.width()/2,self.height()/2)
        self._pan = pivot + (self._pan-pivot)*(self._zoom/start)
        self.update()

    def wheelEvent(self,event):
        self._magnify(event.angleDelta().y()/120,event.position())
        event.accept()

    def keyPressEvent(self,event):
        key=event.key()
        if key in (Qt.Key_Left,Qt.Key_Right,Qt.Key_Up,Qt.Key_Down):
            yaw,pitch=self._rotation
            yaw+=15*((key==Qt.Key_Right)-(key==Qt.Key_Left))
            pitch+=15*((key==Qt.Key_Up)-(key==Qt.Key_Down))
            self._orient((yaw%360,max(-90.,min(90.,pitch))))
        elif key==Qt.Key_F and not event.modifiers():
            self.frame_selection()
        else:
            return super().keyPressEvent(event)
        event.accept()

    def mousePressEvent(self,event):
        if event.button() in (Qt.LeftButton,Qt.MiddleButton) and self._mesh:
            pan = event.button()==Qt.MiddleButton or bool(event.modifiers() & Qt.ShiftModifier)
            self._drag = event.position(), self._pan, self._rotation, pan
            self.setFocus()
            event.accept()

    def mouseMoveEvent(self,event):
        if not self._drag:
            return
        start,old,angles,pan=self._drag
        shift=event.position()-start
        if shift.manhattanLength()<=4 and not self._preview:
            return
        self.setCursor(Qt.ClosedHandCursor)
        if pan:
            self._anchor = None
            self._pan = old+shift
        else:
            self._preview=True
            self._orient(((angles[0]-shift.x()*.47)%360,max(-90.,min(90.,angles[1]+shift.y()*.47))))
        self.update()

    def mouseReleaseEvent(self,event):
        if not self._drag:
            return
        start,_,_,pan=self._drag
        click=not pan and not self._preview and (start-event.position()).manhattanLength()<=4
        self._drag=None
        self._preview=False
        self.unsetCursor()
        self.update()
        if click:
            self._click(event)

    def _click(self,event):
        super().mousePressEvent(event)

    def _model(self,painter):
        if not self._preview:
            return super()._model(painter)
        # Project original model edges as the camera moves. No picking until release.
        right,down,_=_basis(*self._rotation)
        pts=[(_dot(right,p),_dot(down,p)) for p in self._mesh.xyz]
        xs,ys=zip(*pts)
        cx,cy=(min(xs)+max(xs))/2,(min(ys)+max(ys))/2
        scale=self._zoom*min((self.width()-38)/max(max(xs)-min(xs),1e-10),
                             (self.height()-98)/max(max(ys)-min(ys),1e-10))
        if self._anchor:
            self._center_anchor(right,down,cx,cy,scale)
        eye=C.QPointF(self.width()/2,self.height()/2)+self._pan
        screen=[eye+C.QPointF(x-cx,y-cy)*scale for x,y in pts]
        path=G.QPainterPath()
        edges=self._mesh.edges
        for j in range(0,len(edges),2):
            path.moveTo(screen[edges[j]])
            path.lineTo(screen[edges[j+1]])
        painter.strokePath(path,G.QPen(G.QColor("#42618b"),1.25))

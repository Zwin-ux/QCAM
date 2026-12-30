"""A pose viewer with model-space sections, independent visibility and an exact witness."""
from .fixture_view import (FixtureView, _render, _middle, _extent, _corners, _plus, ZERO,
                           SHARED, PART, FIXTURE, MOVING, AMBER, MUTED)
from .qt_compat import Qt, QtCore as C, QtGui as G
from .section import clip

LAYERS = ("part","fixture","holder","spindle","witness","trace")
_TAG = {"part":1,"fixture":2,"witness":3,**{key:value[0] for key,value in MOVING.items()}}
_OPACITY = {"part":.57,"fixture":.72,"witness":1.,"holder":.91,"spindle":.77}


class PoseView(FixtureView):
    """Use the solver's actual meshes at one displayed pose. No geometric recomputation."""
    def __init__(self):
        self.layers=frozenset(LAYERS)
        self.plane=None
        self.rendered=()
        self.anchor=None
        self._partial=False
        super().__init__()

    def visible_layers(self,layers):
        keys=frozenset(layers)
        if not keys<=set(LAYERS):
            raise ValueError("Unknown layer.")
        self.layers=keys
        self._refresh()

    def section(self,plane):
        self.plane=plane
        self._refresh()

    def _refresh(self):
        self.rendered=()
        self.anchor=None
        self._partial=False
        super()._refresh()

    def _pose(self):
        self.anchor=None
        self.rendered=()
        self._partial=False
        super()._pose()

    def _legend(self):
        return [(name,ink) for name,ink in super()._legend() if name.lower() in self.layers]

    def _show_witness(self):
        return "witness" in self.layers and self.witness and self.fraction==self.witness.fraction

    def _geometry(self):
        objects=[("fixture",self.fixture,self.shift),("part",self.part,ZERO)]
        objects.extend((k,m,self.translation) for k,m in self.moving.items())
        if self._show_witness() and self.witness.mesh and self._xray.isChecked():
            objects.append(("witness",self.witness.mesh,ZERO))
        for key,mesh,shift in objects:
            if key not in self.layers:
                continue
            if self.plane:
                axis,pos,direction=self.plane
                level=pos-shift[axis]
                lo,hi=mesh.bounds[axis],mesh.bounds[axis+3]
                if min((lo-level)*direction,(hi-level)*direction)>0:
                    continue
                if max((lo-level)*direction,(hi-level)*direction)>0:
                    if key=="witness":
                        self._partial=True
                    mesh=clip(mesh,(axis,level,direction))
            if mesh.triangles:
                yield key,mesh,shift

    def _raster(self):
        self.anchor=None
        self._partial=False
        project,w,h=self._projection()
        layers={}
        for key,mesh,shift in self._geometry():
            layers[key]=(_TAG[key],project(mesh.xyz,shift),mesh.triangles,mesh.edges)
        self.rendered=tuple(layers)
        if not layers:
            return []
        if not self._xray.isChecked():
            return [(_render(tuple(layers.values()),w,h),1.,C.QPointF())]
        result=[]
        for key,layer in layers.items():
            image=_render((layer,),w,h)
            result.append((image,_OPACITY[key],C.QPointF()))
            if key=="witness":
                # Anchor the leader on a visible shared pixel, even for hollow results.
                indices=layer[2]
                vertices=layer[1]
                pts=[vertices[i][:2] for i in indices]
                xs,ys=zip(*pts)
                x0,x1=max(0,int(min(xs))),min(w,int(max(xs))+1)
                y0,y1=max(0,int(min(ys))),min(h,int(max(ys))+1)
                if x1<=x0 or y1<=y0:
                    continue
                cx,cy=(x0+x1)/2,(y0+y1)/2
                step=max(1,int(max(x1-x0,y1-y0)/45))
                samples=((x,y) for y in range(y0,y1,step) for x in range(x0,x1,step)
                         if image.pixelColor(x,y).alpha()>0)
                best=min(samples,key=lambda v:(v[0]-cx)**2+(v[1]-cy)**2,default=None)
                if best:
                    self.anchor=self.area.topLeft()+C.QPointF((best[0]+.5)*self.area.width()/w,
                                                              (best[1]+.5)*self.area.height()/h)
        return result

    def _path(self,p):
        if "trace" in self.layers and not self.plane:
            super()._path(p)

    def _wire(self,p):
        for key,mesh,shift in self._geometry():
            if key=="witness":
                continue
            ink={"part":PART,"fixture":FIXTURE}.get(key)
            if ink is None and not self.plane:
                self._draw_box(p,tuple(_plus(pt,shift) for pt in _corners(mesh.bounds)),MOVING[key][1])
                continue
            path=G.QPainterPath()
            for i,index in enumerate(mesh.edges):
                method=path.lineTo if i%2 else path.moveTo
                method(self._point(_plus(mesh.xyz[index],shift)))
            p.strokePath(path,G.QPen(G.QColor(ink or MOVING[key][1]),1.))

    def _points_visible(self):
        if not self._closest or not self._show_witness():
            return False
        if self.plane:
            axis,level,direction=self.plane
            if any((p[axis]-level)*direction>0 for p in self._closest):
                return False
        return all(self.area.contains(self._point(pt)) for pt in self._closest)

    def _markers(self,p):
        if self._press is not None or not self._show_witness():
            return
        if self._points_visible():
            super()._markers(p)
        elif self.anchor is not None:
            text=self.witness.component.title()+" / "+self.witness.target
            font=self.font()
            font.setPixelSize(13)
            font.setWeight(G.QFont.DemiBold)
            p.save()
            p.setFont(font)
            width=p.fontMetrics().horizontalAdvance(text)+20
            a=self.anchor
            right=a.x()+width+56<self.width()
            x=a.x()+58 if right else a.x()-width-58
            x=max(7,min(self.width()-width-7,x))
            y=a.y()-95 if a.y()>self.area.top()+120 else a.y()+58
            box=C.QRectF(x,max(self.area.top()+4,min(self.area.bottom()-36,y)),width,30)
            end=C.QPointF(box.left() if right else box.right(),box.center().y())
            for ink,size in (("#ffffff",3.3),("#bd3319",1.5)):
                p.setPen(G.QPen(G.QColor(ink),size))
                p.drawLine(a,end)
            p.setBrush(G.QColor("white"))
            p.drawRoundedRect(box,5,5)
            p.drawEllipse(a,5.,5.)
            p.drawText(box,Qt.AlignCenter,text)
            p.restore()

    def _motion_label(self):
        if self._press is not None and self._cache is None:
            return "Outline preview", MUTED
        if not self.layers:
            return "All layers hidden", AMBER
        if not self.witness:
            return "Illustrative placement", MUTED
        if self.fraction!=self.witness.fraction:
            return f"Current pose {self.fraction:.2%}   ·   Measured at {self.witness.fraction:.2%}",MUTED
        if not self._show_witness():
            return "Measurement hidden",AMBER
        if self._shared:
            if not self._xray.isChecked():
                return "Enable X-ray to see the shared mesh",MUTED
            if self._cache is not None and self.anchor is None:
                return "Shared mesh outside this view or too small",AMBER
            if self._partial:
                return "Section through the shared mesh",SHARED
        if self._closest and hasattr(self,"area") and self._cache is not None and not self._points_visible():
            return "Closest points outside this view",AMBER
        return super()._motion_label()

    def focus_scene(self,component):
        """Frame the local part and fixture, keeping the tall spindle in context."""
        if not self.part or not self.moving:
            return
        source=[*self.boxes[0],*self.boxes[1]]
        if component in self.moving:
            source.extend(_plus(point,self.translation) for point in _corners(self.moving[component].bounds))
        self._pivot=_middle(_extent(source))
        self._pan=C.QPointF()
        self._zoom=1.
        self._camera()
        pts=[self._point(point)-self._origin for point in source]
        self._zoom=max(1.,min(14.,self.area.width()*.44/max(1.,max(abs(p.x()) for p in pts)),
                              self.area.height()*.44/max(1.,max(abs(p.y()) for p in pts))))
        self._refresh()

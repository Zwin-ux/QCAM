"""Read-only qcam.part/1 model and drawing. No NC or reader dependencies."""
from array import array
from dataclasses import dataclass
from itertools import product
from math import ceil, dist, isfinite, sqrt

from . import assembly_render as assembly
from . import instruments
from .coverage_view import COLORS
from .qt_compat import Qt, QtCore, QtGui, QtWidgets

Point = QtCore.QPointF
Color = QtGui.QColor
from .studio import PAPER, decorate, drafting_surface
# Orthogonal screen axes, with the third component toward the viewer.
U, V, D = 1 / sqrt(2), 1 / sqrt(6), 1 / sqrt(3)
MAX_RASTER = 1600


@dataclass(frozen=True)
class _Mesh:
    points: tuple
    triangles: tuple
    edges: tuple
    width: float
    height: float
    xyz: tuple
    bounds: tuple
    spans: tuple
    owners: tuple


def _project(part):
    """Snapshot validated data and center using the actual mm bounds."""
    if part["schema"] != "qcam.part/1":
        raise ValueError("Expected qcam.part/1")
    bounds = tuple(part["bounds"])
    xyz = tuple(part["vertices"])
    triangles, edges = tuple(part["triangles"]), tuple(part["edges"])
    if (len(bounds) != 6 or not xyz or len(xyz) % 3 or len(edges) % 2
            or not 0 < len(triangles) <= (840000 if "components" in part else 540000) or len(triangles) % 3):
        raise ValueError("Invalid mesh arrays")
    for values in (bounds, xyz):
        if not all(type(n) in (int, float) and isfinite(n) for n in values):
            raise ValueError("Invalid coordinate")
    for indices in (triangles, edges):
        if not all(type(i) is int and 0 <= i < len(xyz)//3 for i in indices):
            raise ValueError("Invalid vertex index")
    dx, dy, dz = (bounds[i+3] - bounds[i] for i in range(3))
    if not all(isfinite(d) and d > 0 for d in (dx, dy, dz)):
        raise ValueError("Invalid bounds")
    cx, cy, cz = (bounds[i] + (bounds[i+3]-bounds[i])/2 for i in range(3))
    points = []
    for i in range(0, len(xyz), 3):
        x, y, z = xyz[i]-cx, xyz[i+1]-cy, xyz[i+2]-cz
        points.append(((x+y)*U, (x-y-2*z)*V, (x-y+z)*D))
    spans, owners = [], []
    for face_id, face in enumerate(part.get("faces", ())):
        start, count = face["start"], face["count"]
        if (type(start) is not int or type(count) is not int or start != 3*len(owners)
                or count <= 0 or count % 3 or start + count > len(triangles)):
            raise ValueError("Invalid face span")
        spans.append(range(start, start+count, 3))
        owners.extend([face_id] * (count//3))
    if "faces" in part and 3*len(owners) != len(triangles):
        raise ValueError("Incomplete face spans")
    return _Mesh(tuple(points), triangles, edges, (dx+dy)*U, (dx+dy+2*dz)*V,
                 tuple(zip(*[iter(xyz)]*3)), bounds, tuple(spans), tuple(owners))


def _satin(paints):
    """One compact color ramp per solid, with a cool broad highlight."""
    steps = 255//len(paints)
    colors = [0]
    for rgb in paints:
        for k in range(steps):
            light = k/(steps-1)
            gloss = 50 * max(0., (light-.78)/.22)**2
            colors.append(Color(*(min(255,round(c*(.29+light*.83)+gloss)) for c in rgb)).rgb())
    return steps,colors


def _surface(points, indices, width, height, owners, instances=None, *, paints=None, check=None):
    """Scan-convert the worker's oriented triangles at pixel centers.

    Keep the nearest sample per pixel so an opening shows its actual interior.
    A single indexed image avoids drawing seams between adjacent triangles.
    """
    depths = array("f", [float("-inf")]) * (width*height)
    ids = array("i", [-1]) * (width*height)
    pixels = bytearray(width*height)
    if paints:
        steps,colors = _satin(paints)
    for i in range(0, len(indices), 3):
        owner = owners[i//3] if owners else -1
        a, b, c = (points[indices[i+j]] for j in range(3))
        if check:
            check()
            if (max(a[0],b[0],c[0]) < 0 or min(a[0],b[0],c[0]) >= width or
                    max(a[1],b[1],c[1]) < 0 or min(a[1],b[1],c[1]) >= height):
                continue
        ux, uy, uz = (b[j]-a[j] for j in range(3))
        vx, vy, vz = (c[j]-a[j] for j in range(3))
        nz = uy*vx - ux*vy
        if nz <= 1e-10:  # Back-facing or edge-on in screen coordinates.
            continue
        nx, ny = uz*vy - uy*vz, ux*vz - uz*vx
        length = sqrt(nx*nx + ny*ny + nz*nz)
        if paints:
            index = -2-owner if instances is not None else 0
            x,y,z = nx/length,ny/length,nz/length
            key = -.4*x-.79*y+.46*z
            fill = .83*x-.21*y+.51*z
            highlight = max(0.,-.24*x-.46*y+.85*z)**15
            light = (.34+.39*key+.14*max(0.,fill)+.1*z+.19*highlight+
                     .16*max(0.,1.-z)**5)
            if instances is None and owners is not None:
                light=.40+.345*z-.309*y+.232*x+.08*highlight
            tone = 1+index*steps+round((steps-1)*min(1.,max(0.,light)))
        else:
            light = (-0.29*nx - 0.81*ny + 0.5*nz) / length
            tone = round(115 + 100*light)
        slope = -nx/nz
        lo, mid, hi = sorted((a, b, c), key=lambda p: p[1])
        for left, right in ((lo, mid), (mid, hi)):
            first, last = max(0, ceil(left[1])), min(height, ceil(right[1]))
            if first >= last:
                continue
            outer = (hi[0]-lo[0]) / (hi[1]-lo[1])
            inner = (right[0]-left[0]) / (right[1]-left[1])
            for y in range(first, last):
                if check and not y % 64:
                    check()
                x0 = lo[0] + outer*(y-lo[1])
                x1 = left[0] + inner*(y-left[1])
                if x1 < x0:
                    x0, x1 = x1, x0
                start, end = max(0, ceil(x0)), min(width, ceil(x1))
                z = a[2] + slope*(start-a[0]) - ny/nz*(y-a[1])
                for k in range(y*width+start, y*width+end):
                    if z > depths[k]:
                        depths[k] = z
                        pixels[k] = tone
                        if instances is not None:
                            # Negative owners below -1 belong only to the fixture layer.
                            instances[k] = max(0, -1-owner)
                        ids[k] = owner if owner >= 0 else -1
                    z += slope
    image = QtGui.QImage(bytes(pixels), width, height, width, QtGui.QImage.Format_Indexed8)
    image.setColorTable(colors if paints else [0] +
                        [Color(i, i, min(i+3, 255)).rgb() for i in range(1, 256)])
    return image.convertToFormat(QtGui.QImage.Format_ARGB32_Premultiplied), depths, ids


def _edge_range(a, b, count, width, height):
    """Clip stepping to a crop without changing the original segment sample phase."""
    lower, upper = 0., 1.
    for axis, size in enumerate((width, height)):
        delta = b[axis] - a[axis]
        if not delta:
            if not -1 <= a[axis] <= size:
                return 0, 0
            continue
        first, last = (-1-a[axis])/delta, (size-a[axis])/delta
        lower = max(lower, min(first, last))
        upper = min(upper, max(first, last))
        if upper <= lower:
            return 0, 0
    return int(lower * count), ceil(upper * count)


def _outlines(points, edges, depths, width, height, *, check=None):
    """Clip only supplied edge pairs against visible samples, never mesh diagonals."""
    path = QtGui.QPainterPath()
    for i in range(0, len(edges), 2):
        a, b = points[edges[i]], points[edges[i+1]]
        count = max(1, ceil(dist(a[:2], b[:2])))
        start = None
        if check:
            check()
            first, stop = _edge_range(a, b, count, width, height)
        else:
            first, stop = 0, count
        for j in range(first, stop):
            t = (j+0.5)/count
            x = round(a[0] + (b[0]-a[0])*t)
            y = round(a[1] + (b[1]-a[1])*t)
            z = a[2] + (b[2]-a[2])*t
            visible = (0 <= x < width and 0 <= y < height
                       and z + 1.35 >= depths[y*width+x])
            if visible and start is None:
                start = j/count
            if start is not None and (not visible or j == stop-1):
                end = (j+int(visible))/count
                path.moveTo(a[0]+(b[0]-a[0])*start, a[1]+(b[1]-a[1])*start)
                path.lineTo(a[0]+(b[0]-a[0])*end, a[1]+(b[1]-a[1])*end)
                start = None
    return path


def _finish(image, full=None):
    """Studio reflection on the opaque samples only. Depth and hit buffers stay unchanged."""
    w,h=image.width(),image.height()
    p=QtGui.QPainter(image)
    try:
        p.setCompositionMode(QtGui.QPainter.CompositionMode_SourceAtop)
        x,y,w,h = full or (0,0,w,h)
        g=QtGui.QLinearGradient(x+w*.1,y,x+w*.95,y+h)
        for t,a in ((0,-34),(.18,-13),(.33,40),(.46,89),(.54,39),(.69,-22),(.85,26),(1,-18)):
            g.setColorAt(t,Color(255,254,251,a) if a>=0 else Color(35,35,46,-a))
        p.fillRect(image.rect(),g)
    finally:
        p.end()


def _render(mesh, scene, bounds):
    # One nearest-depth pass. Ghost geometry never enters either ID buffer.
    dx, dy, dz = (bounds[i+3]-bounds[i] for i in range(3))
    span = ((dx+dy)*U, (dx+dy+2*dz)*V)
    scale = (MAX_RASTER-8) / max(span)
    width, height = (ceil(n*scale)+8 for n in span)
    center = tuple((bounds[i]+bounds[i+3])/2 for i in range(3))

    def project(xyz):
        x, y, z = (xyz[i]-center[i] for i in range(3))
        return width/2+(x+y)*U*scale, height/2+(x-y-2*z)*V*scale, (x-y+z)*D*scale

    if bounds == mesh.bounds:
        points = [(width/2+x*scale, height/2+y*scale, z*scale) for x,y,z in mesh.points]
    else:
        points = list(map(project, mesh.xyz))
    indices, owners = mesh.triangles, mesh.owners
    layers, instances = {}, None
    if scene:
        instances = bytearray(width*height)
        indices = list(indices)
        owners = list(owners) if owners else [-1]*(len(indices)//3)
        for k, solid in enumerate(scene):
            offset = len(points)
            points.extend(map(project, solid.xyz))
            indices.extend(offset+i for i in solid.triangles)
            owners.extend([-2-k]*(len(solid.triangles)//3))
            layers[solid.id] = tuple(offset+i for i in solid.edges)
    image, depths, ids = _surface(points, indices, width, height, owners, instances,
                                  paints=None if scene else [(207,207,211)])
    if not scene:
        _finish(image)
    edges = _outlines(points, mesh.edges, depths, width, height)
    for key, pairs in layers.items():
        layers[key] = _outlines(points, pairs, depths, width, height)
    if scene:
        # Neutral blue-grey wash retains the original directional shading.
        raw = bytes(instances)
        mask = QtGui.QImage(raw, width, height, width, QtGui.QImage.Format_Indexed8)
        mask.setColorTable([0]+[Color(91,115,133,116).rgba()]*len(scene))
        painter = QtGui.QPainter(image)
        try:
            painter.drawImage(0, 0, mask)
        finally:
            painter.end()
    return (image, edges), ids, scale, instances, layers


def _face_tint(pixels, w, h, radius=2):
    """The raster or crop has an outer guard wider than the inner rim."""
    bits = int.from_bytes(pixels, "little")
    inside = bits
    for stride in (8, 8*w):
        for distance in range(1, radius+1):
            shift = stride*distance
            inside &= (bits >> shift) & (bits << shift)
    data = (bits | ((bits ^ inside) << 1)).to_bytes(w*h, "little")
    mask = QtGui.QImage(data, w, h, w, QtGui.QImage.Format_Indexed8)
    mask.setColorTable([0, Color(16, 60, 242, 68).rgba(), 0, Color("#103cf2").rgba()])
    return mask.convertToFormat(QtGui.QImage.Format_ARGB32_Premultiplied)


class PartViewport(QtWidgets.QWidget):
    """Fixed isometric view. Only strictly newer integer generations may replace it."""

    instancePicked = QtCore.Signal(int, int, str)
    facePicked = QtCore.Signal(int, int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.generation = -1
        self._mesh = None
        self._cache = None
        self.bounds_button = QtWidgets.QPushButton("Bounds", self)
        self.bounds_button.setCheckable(True)
        self.bounds_button.setFixedSize(76, 32)
        self.bounds_button.setAccessibleName("Show fixture mesh bounds")
        self.bounds_button.setToolTip("Dotted mesh bounds only")
        self.bounds_button.setStyleSheet("""
            QPushButton { background:#eceef0; color:#36444a; border:1px solid transparent;
                          border-radius:6px; padding:0; font-size:12px }
            QPushButton:checked { background:#f6e6d1; color:#704212 }
            QPushButton:focus { border-color:#00795d }
        """)
        self.bounds_button.toggled.connect(lambda checked: self.update())
        self._reset_review()
        self._zoom = 1.0
        self.setMinimumSize(240, 180)
        self.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Expanding)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName("Part model")
        self.setToolTip("Wheel or +/− to zoom · Home to fit")
        self._fit = QtWidgets.QPushButton("Fit", self)
        self._fit.setFixedSize(48, 32)
        self._fit.setAccessibleName("Fit part to window")
        self._fit.clicked.connect(self.fit)
        self._fit.setObjectName("resetView")
        decorate(self._fit, "fit", size=13)

    @property
    def triangle_count(self):
        return len(self._mesh.triangles)//3 if self._mesh else 0

    @property
    def edge_count(self):
        return len(self._mesh.edges)//2 if self._mesh else 0

    def set_part(self, part, generation):
        if type(generation) is not int or generation <= self.generation:
            return False
        # Prepare before committing. A malformed candidate leaves the current part intact.
        try:
            mesh = _project(part)
        except (ValueError, TypeError, KeyError, IndexError, OverflowError):
            return False
        self._reset_review()
        self.generation = generation
        self._mesh = mesh
        self._cache = None
        self.setAccessibleDescription(f"{self.triangle_count} triangles, {self.edge_count} edge pairs")
        self.fit()
        return True

    def clear(self, generation):
        if type(generation) is not int or generation < self.generation:
            return False
        self._reset_review()
        self.generation = generation
        self._mesh = self._cache = None
        self.setAccessibleDescription("No part")
        self.fit()
        return True

    def fit(self):
        self._zoom = 1.0
        self.update()

    def resizeEvent(self, event):
        self.bounds_button.move(self.width()-140, 8)
        self._fit.move(self.width()-58, 8)
        super().resizeEvent(event)

    def _magnify(self, steps):
        self._zoom = max(0.4, min(5, self._zoom * 1.15**max(-10, min(10, steps))))
        self.update()

    def wheelEvent(self, event):
        self._magnify(event.angleDelta().y()/120)
        event.accept()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Home:
            self.fit()
        elif event.key() in (Qt.Key_Plus, Qt.Key_Equal, Qt.Key_Minus):
            self._magnify(-1 if event.key() == Qt.Key_Minus else 1)
        else:
            super().keyPressEvent(event)

    def _target(self, image):
        ratio = self._zoom * min((self.width()-38)/image.width(),
                                 (self.height()-98)/image.height())
        w, h = image.width()*ratio, image.height()*ratio
        return QtCore.QRectF((self.width()-w)/2, (self.height()-h)/2, w, h)

    def _reset_review(self):
        self._scene = self._ghost = ()
        self._assembly_revision = -1
        self._selected_id = self._assembly_bounds = self._instance_ids = None
        self._solid_edges = {}
        self._wires = {}
        self.bounds_button.hide()
        self.bounds_button.setChecked(False)
        self._ids = self._selection = None
        self._palette_ids = None
        self._faces = frozenset()
        self._centers = ()
        self._fixture = None
        self._mode = "model"
        self.setAccessibleName("Part model")
        self._paths = {}
        self._coverage = {}
        self._affected = frozenset()
        self._coverage_image = self._changed_mask = None
        self._coverage_edges = {}

    def set_assembly(self, generation, revision, scene, ghost, selected_id):
        if (self._mesh is None or type(generation) is not int or generation != self.generation
                or type(revision) is not int or not 0 <= revision <= 2147483647
                or revision < self._assembly_revision
                or (selected_id is not None and not isinstance(selected_id, str))):
            return False
        try:
            active = assembly.snapshot(scene)
            other = assembly.snapshot(() if ghost is None else ghost)
            bounds = assembly.union_bounds(self._mesh.bounds, active, other)
        except (AttributeError, TypeError, ValueError, IndexError, OverflowError):
            return False
        changed = active != self._scene or other != self._ghost
        if revision == self._assembly_revision and changed:
            return False
        if active != self._scene or bounds != self._world_bounds():
            self._cache = self._ids = self._palette_ids = self._selection = None
            self._instance_ids = self._coverage_image = self._changed_mask = None
            self._solid_edges.clear()
        if changed:
            self._wires.clear()
        self._assembly_bounds = bounds
        self._scene, self._ghost = active, other
        self._selected_id = selected_id
        self._assembly_revision = revision
        self.bounds_button.setVisible(bool(active))
        self.update()
        return True

    def clear_assembly(self, generation, revision):
        return self.set_assembly(generation, revision, (), (), None)

    def _world_bounds(self):
        return self._assembly_bounds or self._mesh.bounds

    def _draw_assembly(self, painter, axis, transform):
        if not self._scene and not self._ghost:
            return
        if axis not in self._wires:
            if axis:
                def project(point):
                    return Point(point[0], -point[axis])
            else:
                bounds = self._world_bounds()
                center = [(bounds[i]+bounds[i+3])/2 for i in range(3)]
                image = self._cache[0]

                def project(point):
                    x, y, z = (point[i]-center[i] for i in range(3))
                    return Point(image.width()/2+(x+y)*U*self._scale,
                                 image.height()/2+(x-y-2*z)*V*self._scale)
            active = {s.id: assembly.wire(s, project) for s in self._scene} if axis else self._solid_edges
            ghosts = [assembly.wire(s, project) for s in self._ghost]
            boxes = [assembly.wire(s, project, True) for s in self._scene]
            self._wires[axis] = active, ghosts, boxes
        active, ghosts, boxes = self._wires[axis]
        for path in ghosts:
            assembly.stroke(painter, transform.map(path), "ghost")
        for key, path in active.items():
            if key != self._selected_id:
                assembly.stroke(painter, transform.map(path), "solid")
        if self._selected_id in active:
            assembly.stroke(painter, transform.map(active[self._selected_id]), "selected")
        if self.bounds_button.isChecked():
            for path in boxes:
                assembly.stroke(painter, transform.map(path), "bounds")

    def set_coverage(self, generation, face_status, affected_faces):
        """Replace inventory marks only. Selected geometry always has priority."""
        if type(generation) is not int or generation != self.generation or not self._mesh:
            return False
        try:
            states = dict(face_status)
            affected = frozenset(affected_faces)
            if any(type(i) is not int or not 0 <= i < len(self._mesh.spans)
                   for i in (*states, *affected)) or any(s not in COLORS for s in states.values()):
                return False
        except (TypeError, ValueError):
            return False
        if states != self._coverage or affected != self._affected:
            self._coverage, self._affected = states, affected
            self._coverage_image = self._changed_mask = None
            self._coverage_edges.clear()
            self.update()
        return True

    def _inventory_mask(self, image):
        if self._coverage_image is None:
            palette = [0]
            table = bytearray(len(self._mesh.spans)+1)
            codes = {}
            for status, color in COLORS.items():
                tint = Color(color)
                tint.setAlpha(125)
                codes[status] = len(palette)
                palette.append(tint.rgba())
            for face, status in self._coverage.items():
                if face not in self._faces:
                    table[face+1] = codes[status]
            if len(table) <= 256:
                if self._palette_ids is None:
                    self._palette_ids = bytes(i+1 for i in self._ids)
                raw = self._palette_ids.translate(bytes(table).ljust(256, b"\0"))
            else:
                raw = bytes(table[i+1] for i in self._ids)
            w, h = image.width(), image.height()
            mask = QtGui.QImage(raw, w, h, w, QtGui.QImage.Format_Indexed8)
            mask.setColorTable(palette)
            self._coverage_image = mask.convertToFormat(QtGui.QImage.Format_ARGB32_Premultiplied)
        return self._coverage_image

    def _inventory_edges(self, axis):
        # Match only worker edge pairs to adjacent faces. Never stroke mesh seams.
        if axis not in self._coverage_edges:
            m = self._mesh
            owners = {}
            for f in self._coverage:
                for i in m.spans[f]:
                    a, b, c = (m.xyz[j] for j in m.triangles[i:i+3])
                    for u, v in ((a,b), (b,c), (c,a)):
                        pair = (u, v) if u <= v else (v, u)
                        state, changed = owners.get(pair, (self._coverage[f], False))
                        if state != self._coverage[f]:
                            state = "mixed"
                        owners[pair] = state, changed or f in self._affected
            paths = {}
            for i in range(0, len(m.edges), 2):
                a, b = (m.xyz[j] for j in m.edges[i:i+2])
                group = owners.get((a,b) if a <= b else (b,a))
                if group is not None:
                    if group not in paths:
                        paths[group] = QtGui.QPainterPath()
                    paths[group].moveTo(a[0], -a[axis])
                    paths[group].lineTo(b[0], -b[axis])
            self._coverage_edges[axis] = paths
        return self._coverage_edges[axis]

    def set_view(self, mode):
        if mode not in ("model", "drawing"):
            return False
        if self._mode != mode:
            self._mode = mode
            self.fit()
        self.setAccessibleName("Part model" if mode == "model" else "XY and XZ drawing")
        return True

    def set_overlay(self, generation, face_ids, centers, fixture):
        if type(generation) is not int or generation != self.generation or not self._mesh:
            return False
        try:
            faces = tuple(face_ids)
            points = tuple(tuple(p) for p in centers)
            box = None if fixture is None else tuple(fixture)
            if any(type(i) is not int or not 0 <= i < len(self._mesh.spans) for i in faces):
                return False
            if len(points) > 2 or any(len(p) != 3 for p in points):
                return False
            if any(type(n) not in (float, int) or not isfinite(n)
                   for seq in (*points, box or ()) for n in seq):
                return False
            if box is not None and (len(box) != 6 or any(
                    box[i] >= box[i+3] or not isfinite(box[i+3]-box[i]) for i in range(3))):
                return False
        except (TypeError, ValueError, OverflowError):
            return False
        if self._faces != frozenset(faces):
            self._faces = frozenset(faces)
            self._selection = self._coverage_image = self._changed_mask = None
            self._paths.clear()
        self._centers, self._fixture = points, box
        self.update()
        return True

    def _display_mesh(self):
        return self._mesh

    def _ensure_model(self):
        if self._cache is None:
            (self._cache, self._ids, self._scale, self._instance_ids,
             self._solid_edges) = _render(self._display_mesh(), self._scene, self._world_bounds())

    def _sample_at(self, pos):
        """Qt positions and target are both in logical pixels, including at high DPI."""
        if self._mesh is None or self._mode != "model" or (
                not 42 <= pos.y() < self.height()-42):
            return None
        self._ensure_model()
        image = self._cache[0]
        target = self._target(image)
        x = (pos.x()-target.x()) * image.width()/target.width()
        y = (pos.y()-target.y()) * image.height()/target.height()
        if 0 <= x < image.width() and 0 <= y < image.height():
            return int(y)*image.width()+int(x)
        return None

    def face_at(self, pos):
        sample = self._sample_at(pos)
        if sample is not None and self._ids[sample] >= 0:
            return self._ids[sample]
        return None

    def instance_at(self, pos):
        sample = self._sample_at(pos)
        if sample is not None and self._instance_ids and self._instance_ids[sample]:
            return self._scene[self._instance_ids[sample]-1].id
        return None

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            pos = event.position() if hasattr(event, "position") else event.localPos()
            instance = self.instance_at(pos)
            if instance is not None:
                self.instancePicked.emit(self.generation, self._assembly_revision, instance)
                event.accept()
                return
            face = self.face_at(pos)
            if face is not None:
                self.facePicked.emit(self.generation, face)
                event.accept()
                return
        super().mousePressEvent(event)

    def _mask(self, image):
        # Reuse a palette for ordinary parts. For larger face sets generate
        # the binary mask on demand. Outlines follow the visible depth samples.
        if self._selection is None:
            w, h = image.width(), image.height()
            if len(self._mesh.spans) <= 255:
                if self._palette_ids is None:
                    self._palette_ids = bytes(i+1 for i in self._ids)
                table = bytearray(256)
                for i in self._faces:
                    table[i+1] = 1
                pixels = self._palette_ids.translate(bytes(table))
            else:
                pixels = bytes(i in self._faces for i in self._ids)
            self._selection = _face_tint(pixels, w, h)
        return self._selection

    def _model_point(self, xyz):
        bounds = self._world_bounds()
        x, y, z = (xyz[i]-(bounds[i]+bounds[i+3])/2 for i in range(3))
        image = self._cache[0]
        target = self._target(image)
        scale = self._scale * target.width()/image.width()
        return target.center() + Point((x+y)*U*scale, (x-y-2*z)*V*scale)

    def _model(self, painter):
        self._ensure_model()
        image, outlines = self._cache
        target = self._target(image)
        self._ground(painter)
        painter.drawImage(target, image)
        if self._coverage:
            painter.drawImage(target, self._inventory_mask(image))
            if self._affected & self._coverage.keys():
                if self._changed_mask is None:
                    table = bytearray(len(self._mesh.spans)+1)
                    for f in (self._affected & self._coverage.keys()) - self._faces:
                        table[f+1] = 1
                    if len(table) <= 256:
                        raw = self._palette_ids.translate(bytes(table).ljust(256, b"\0"))
                    else:
                        raw = bytes(table[i+1] for i in self._ids)
                    # Outline only affected visible faces, leaving the inventory tint intact.
                    bits = int.from_bytes(raw, "little")
                    inside = bits
                    for shift in (8, 16, 24, 32):
                        for stride in (1, image.width()):
                            n = shift*stride
                            inside &= (bits >> n) & (bits << n)
                    raw = (inside ^ bits).to_bytes(len(raw), "little")
                    changed = QtGui.QImage(raw, image.width(), image.height(), image.width(),
                                           QtGui.QImage.Format_Indexed8)
                    changed.setColorTable([0, Color("#834018").rgba()])
                    self._changed_mask = changed.convertToFormat(QtGui.QImage.Format_ARGB32_Premultiplied)
                painter.save()
                painter.setOpacity(.92)
                painter.drawImage(target, self._changed_mask)
                painter.restore()
        if self._faces:
            painter.drawImage(target, self._mask(image))
        painter.save()
        painter.translate(target.topLeft())
        ratio = target.width()/image.width()
        painter.scale(ratio, ratio)
        pen = QtGui.QPen(Color("#52545a"), 1.0)
        pen.setCosmetic(True)
        painter.strokePath(outlines, pen)
        painter.restore()
        self._draw_assembly(painter, 0, QtGui.QTransform(ratio, 0, 0, ratio, target.x(), target.y()))
        self._annotations(painter, self._model_point, None)

    def _ground(self,painter):
        pass

    def _drawing_layout(self):
        b = self._world_bounds()
        if self._fixture:
            b = tuple((min if i < 3 else max)(n, self._fixture[i]) for i, n in enumerate(b))
        dx, dy, dz = (b[i+3]-b[i] for i in range(3))
        scale = self._zoom * min((self.width()-80)/dx, (self.height()-144)/(dy+dz))
        x = (self.width()-scale*dx)/2
        top = (self.height()-scale*(dy+dz)-52)/2
        return scale, x-b[0]*scale, top+b[4]*scale, top+dy*scale+52+b[5]*scale

    def _drawing_paths(self, axis):
        if axis not in self._paths:
            mesh = self._mesh
            points = [Point(p[0], -p[axis]) for p in mesh.xyz]
            lines = QtGui.QPainterPath()
            rim = QtGui.QPainterPath()
            # Match supplied edges to selected triangle sides by coordinate
            # because adjacent worker faces can use separate vertex indices.
            selected = set()
            for face in self._faces:
                for i in mesh.spans[face]:
                    a, b, c = (mesh.xyz[j] for j in mesh.triangles[i:i+3])
                    selected.update(((a,b), (b,c), (c,a)))
            for i in range(0, len(mesh.edges), 2):
                a, b = mesh.edges[i:i+2]
                if (mesh.xyz[a], mesh.xyz[b]) in selected or (mesh.xyz[b], mesh.xyz[a]) in selected:
                    rim.moveTo(points[a])
                    rim.lineTo(points[b])
                lines.moveTo(points[mesh.edges[i]])
                lines.lineTo(points[mesh.edges[i+1]])
            highlight = QtGui.QPainterPath()
            highlight.setFillRule(Qt.WindingFill)
            for face in self._faces:
                for i in mesh.spans[face]:
                    a, b, c = (points[mesh.triangles[j]] for j in range(i, i+3))
                    cross = (b.x()-a.x())*(c.y()-a.y()) - (b.y()-a.y())*(c.x()-a.x())
                    if not cross:
                        continue
                    if cross < 0:
                        b, c = c, b
                    highlight.moveTo(a)
                    highlight.lineTo(b)
                    highlight.lineTo(c)
                    highlight.closeSubpath()
            self._paths[axis] = lines, highlight, rim
        return self._paths[axis]

    def _drawing(self, painter):
        scale, x, xy, xz = self._drawing_layout()
        for axis, y, title in ((1, xy, "XY"), (2, xz, "XZ")):
            transform = QtGui.QTransform(scale, 0, 0, scale, x, y)
            lines, fill, rim = self._drawing_paths(axis)
            painter.fillPath(transform.map(fill), Color(0, 171, 137, 96))
            painter.strokePath(transform.map(lines), QtGui.QPen(Color("#444c52"), 1.1))

            if self._coverage:
                for (state, changed), path in self._inventory_edges(axis).items():
                    pen = QtGui.QPen(Color(COLORS[state]), 2.3 if changed else 1.65)
                    if changed:
                        pen.setStyle(Qt.DashLine)
                    painter.strokePath(transform.map(path), pen)
            painter.strokePath(transform.map(rim), QtGui.QPen(Color("#00775e"), 1.8))

            def project(point):
                return transform.map(Point(point[0], -point[axis]))

            self._draw_assembly(painter, axis, transform)
            self._annotations(painter, project, axis)
            b = self._mesh.bounds
            pos = project(tuple((b[i]+b[i+3])/2 for i in range(3)))
            painter.setPen(Color("#525b63"))
            painter.drawText(Point(10, pos.y()+4), title)

    def _annotations(self, painter, project, axis):
        box = self._fixture
        if box:
            corners = list(product(*zip(box[:3], box[3:])))
            pts = list(map(project, corners))
            painter.save()
            painter.setPen(QtGui.QPen(Color("#a46616"), 1.35))
            painter.setBrush(Color(233, 165, 60, 75))
            if axis:
                painter.drawRect(QtCore.QRectF(pts[0], pts[-1]).normalized())
            else:
                for face in ((1, 3, 7, 5), (0, 1, 5, 4), (4, 5, 7, 6)):
                    painter.drawPolygon(QtGui.QPolygonF([pts[i] for i in face]))
            painter.restore()
        if not self._centers:
            return
        pts = list(map(project, self._centers))
        ink = Color("#006856")
        painter.setPen(QtGui.QPen(ink, 1.3))
        if len(pts) == 2 and axis != 2:
            a, b = pts
            delta = b-a
            length = max(1.0, dist((a.x(), a.y()), (b.x(), b.y())))
            offset = Point(delta.y(), -delta.x()) * (32/length)
            if offset.y() > 0:
                offset = -offset
            if min(a.y(), b.y()) + offset.y() < 56:
                offset = -offset
            for pt in pts:
                painter.drawLine(pt, pt+offset*1.15)
            painter.drawLine(a+offset, b+offset)
            label = f"XY  {dist(*(p[:2] for p in self._centers)):.3f} mm"
            width = painter.fontMetrics().horizontalAdvance(label)+16
            center = (a+b)*0.5 + offset
            if axis == 1 and (length < width+24 or self.height() < 320):
                scale, _, top, _ = self._drawing_layout()
                ymin = self._world_bounds()[1]
                if self._fixture:
                    ymin = min(ymin, self._fixture[1])
                center = Point(self.width()/2, top-scale*ymin+26)
            rect = QtCore.QRectF(center.x()-width/2, center.y()-10, width, 20)
            painter.fillRect(rect, Color(PAPER))
            painter.drawText(rect, Qt.AlignCenter, label)
        for name, pt in zip("AB", pts):
            painter.setBrush(Color("white"))
            painter.drawEllipse(pt, 4, 4)
            if self.height() >= 320:
                rect = QtCore.QRectF(pt.x()+6, pt.y()+3, 14, 16)
                painter.fillRect(rect, Color(PAPER))
                painter.drawText(rect, Qt.AlignCenter, name)
        painter.setBrush(Qt.NoBrush)

    def _model_title(self):
        return "Isometric"

    def _compass_axes(self):
        return ((U,V),(U,-V),(0.,-2*V))

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        try:
            if self._mesh and self._mode=="model":
                instruments.stage(painter,self.rect())
            else:
                drafting_surface(painter, self.rect())
            painter.setRenderHint(QtGui.QPainter.Antialiasing)
            painter.setRenderHint(QtGui.QPainter.SmoothPixmapTransform)
            font = self.font()
            font.setPixelSize(13)
            painter.setFont(font)
            painter.setPen(Color("#545960"))
            if self._mesh is None:
                painter.drawText(self.rect(), Qt.AlignCenter, "No part selected")
                return
            painter.save()
            painter.setClipRect(0, 42, self.width(), self.height()-84)
            drawing = self._mode == "drawing"
            (self._drawing if drawing else self._model)(painter)
            painter.restore()
            title = "Projected edges · hidden included" if drawing else self._model_title()
            if self.width() < 320 and drawing:
                title = "Includes hidden edges"
            if self._scene or self._ghost:
                title = f"{len(self._scene)} fixture" + ("s" if len(self._scene) != 1 else "")
                if self._ghost:
                    title += "   ·   Dashed ghost"
                if self._scene and self.bounds_button.isChecked():
                    title = "Mesh bounds only   ·   " + title
                if drawing:
                    title += "   ·   Hidden edges included"
                title = painter.fontMetrics().elidedText(title, Qt.ElideRight, self.width()-(160 if self._scene else 80))
            painter.drawText(Point(14, 28), title)
            margin = 14
            if not drawing:
                base = Point(39, self.height()-42)
                for label,(x,y),ink in zip("XYZ",self._compass_axes(),("#b84c43","#138268","#3e74a9")):
                    if x*x+y*y < .01:
                        continue
                    painter.setPen(QtGui.QPen(Color(ink), 1.8))
                    painter.drawLine(base, base + Point(x*21, y*21))
                    painter.drawText(base + Point(x*34-4, y*34+4), label)
                margin = 82
            parts = []
            if self._selected_id and any(s.id == self._selected_id for s in self._scene):
                parts.append("Fixture selected")
            if self._coverage:
                active = self._faces & self._coverage.keys()
                states = {self._coverage[i] for i in active}
                text = "Inventory" if not states else " / ".join(sorted(states)).capitalize()
                if states and (self._scene or self._ghost):
                    text = "Inventory " + text.lower()
                if active & self._affected:
                    text += " · Changed"
                elif self._affected & self._coverage.keys():
                    text += " · Changes marked"
                parts.append(text)
            if getattr(self,"component_caption",""):
                parts.append(self.component_caption)
            elif self._faces:
                parts.append(f"Face {next(iter(self._faces))+1}" if len(self._faces)==1 else f"{len(self._faces)} faces selected")
            if self._fixture:
                parts.insert(0, "Manual box" if self._scene or self._ghost else "Fixture bounds")
            if drawing:
                parts.append("Select in list")
            painter.setPen(Color("#41645d"))
            summary = painter.fontMetrics().elidedText("   ·   ".join(parts), Qt.ElideRight,
                                                       self.width()-margin-10)
            painter.drawText(Point(margin, self.height()-16), summary)
            if self.hasFocus():
                painter.setPen(QtGui.QPen(Color("#103cf2"), 1.5))
                painter.drawRoundedRect(QtCore.QRectF(self.rect()).adjusted(1,1,-1,-1), 6, 6)
        finally:
            painter.end()

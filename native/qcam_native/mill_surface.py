"""Display the sampled height field without feeding any pixel value back into the study."""
from functools import lru_cache
from fractions import Fraction
from math import ceil, floor, hypot, sqrt
from qcam_core.mill_material import Stock
from .qt_compat import Qt, QtCore as C, QtGui as G

Color = G.QColor
Point = C.QPointF
Rect = C.QRectF
TOP = 255
WALL = 254
CUT = "#268786"
COVER = (("#c3d1de","Untouched"),("#cf8025","Uncertain edge"),("#106b67","Full layer cut"))
RANGE_RAMP = ((27, 38, 53), (141, 84, 36), (255, 204, 105))


def _mix(first, second, factor):
    return Color(*(round(a + (b-a)*factor) for a,b in zip(first, second))).rgba()


@lru_cache(maxsize=2)
def _table(depth):
    ramp = ((26,57,137), (33,150,166), (143,218,186)) if depth else (
        (5,53,57), (17,143,133), (162,247,225))
    entries = [0]
    for k in range(1, WALL):
        t = (k-1)/(WALL-2)
        entries.append(_mix(*ramp[:2], 2*t) if t<.5 else _mix(*ramp[1:], 2*t-1))
    return entries + [Color("#688184").rgba(), Color("#b8c7ce").rgba()]


@lru_cache(maxsize=1)
def _range_table():
    return [_mix(*RANGE_RAMP[:2], k / 127.5) if k < 128 else
            _mix(*RANGE_RAMP[1:], k / 127.5 - 1) for k in range(256)]


def range_interval(bounds, places):
    """Round the already directed endpoints outward in decimal units."""
    factor = 10 ** places
    lo, hi = (Fraction(value) * factor for value in bounds)
    return f"{_decimal(floor(lo), places)}–{_decimal(ceil(hi), places)}"


def _decimal(value, places):
    if not places:
        return f"{value:,}"
    whole, part = divmod(value, 10 ** places)
    return f"{whole:,}.{part:0{places}d}"


def _label(p, text, x, y, ink="#2e475f"):
    p.setPen(Color(ink))
    p.drawText(Point(x, y), text)


def _image(data, w, h, depth):
    image = G.QImage(bytes(data), w,h,w, G.QImage.Format_Indexed8).copy()
    image.setColorTable(_table(depth))
    return image


def _project(raster, rows, lift, depth, *, facets=False):
    """Cast from the front along each display column. Heights displace only screen Y.

    Nearer columns obscure farther columns. Descending the projected rows once
    bounds the cost independently of stock thickness and visible height changes.
    """
    width, height = raster.width(), raster.height()
    data = bytes(raster.constBits())
    tone, z = data[1::4], data[0::4]
    offset = [round(i*lift/255) for i in range(256)]
    size = rows+round(lift)+1
    base = [round(i*rows/height)+round(lift) for i in range(height)]
    field = bytearray(size*width)
    wall = bytes([WALL])*size
    cut_wall = bytes([64])*size
    if facets and not depth:
        light, dark = bytes([103])*size, bytes([51])*size
    for x in range(width):
        front = size
        span = bytearray(size)
        t, h = tone[x::width], z[x::width]
        for row in range(height-1, -1, -1):
            color = t[row]
            if not color:
                continue
            upper = base[row]-offset[h[row]]
            if upper >= front:
                continue
            if color != TOP:
                if depth:
                    color = min(WALL-1, max(1, h[row]))
                elif color >= WALL:
                    color = WALL-1
            span[upper] = color
            # Connect visible interior samples with the surface tone. Only an edge
            # of intact stock or a gap in occupancy exposes a vertical wall.
            if upper+1 < front and upper < base[row]:
                end = min(front, base[row]+1)
                if color != TOP and row+1 < height and t[row+1]:
                    span[upper+1:end] = bytes([color])*(end-upper-1)
                else:
                    fills = cut_wall if row+1 < height and t[row+1] else wall
                    if facets and not depth and fills is cut_wall and 3 <= x < width-3:
                        # Light opposing vertical sides differently. Use only
                        # nearby height samples and leave the depth map alone.
                        at = row*width+x
                        gradient = z[at+3]-z[at-3]
                        fills = light if gradient > 0 else dark if gradient < 0 else cut_wall
                    span[upper+1:end] = fills[:end-upper-1]
            front = upper
        field[x::width] = span
    return _image(field, width, size, depth)


def _tone(x, y):
    length = hypot(x, y, 1.)
    light = (.5*x-.48*y+.72)/length
    highlight = max(0., (.27*x-.19*y+.944)/length)
    return max(1, min(WALL-1, round(79+151*(.88*light + .31*highlight**19))))


class Surface:
    """All numeric readouts use unrounded heights and exact sample locations."""
    def __init__(self, removal, coverage=None):
        self.result = removal
        self.coverage = coverage
        self.frame = None
        self.cursor = removal.cursor()
        self.stock = removal.stock
        self.conical = isinstance(self.stock, Stock) and self.stock.shape == "conical"
        self.flat = isinstance(self.stock, Stock) and self.stock.source.name in ("Rotating squares", "Scorpion")
        # Interpolating packed heights can turn a flat-cutter step into a
        # striped ramp. Only the continuous paired reliefs use that filter.
        self.smooth_relief = isinstance(self.stock, Stock) and not self.flat
        count = removal.columns * removal.rows
        self.shade = bytearray([TOP])*count
        self.height = bytearray([TOP])*count
        self.image = None
        self.section = False
        self.section_info = ""
        self.mode = "stock"
        self._sample = self._history = None
        self.range_result = self.range_cursor = self.range_image = None

    def set_range(self, result, index):
        """Prepare the width image before publishing the new read-only display."""
        cursor = result.cursor()
        cursor.seek(index)
        image = self._width_image(result, cursor)
        self.range_result, self.range_cursor, self.range_image = result, cursor, image

    def _width_image(self, result, cursor):
        image = G.QImage(cursor.width_mask(), result.columns, result.rows, result.columns,
                         G.QImage.Format_Indexed8).copy()
        if image.isNull():
            raise MemoryError("Depth range image is unavailable.")
        image.setColorTable(_range_table())
        return image

    def range_probe(self, key):
        left, bottom, right, top = self.range_result.extent(key)
        x, y = float((left + right) / 2), float((bottom + top) / 2)
        interval = self.range_cursor.depth_mm(key)
        depth = range_interval(interval, 2)
        lo, hi = map(Fraction, interval)
        width = _decimal(ceil((hi - lo) * 100), 2)
        return f"X {x:.3f}   Y {y:.3f} mm", f"Depth {depth} mm", f"Width ≤{width} mm"

    def history(self,key):
        if type(key) is not int:
            raise ValueError("Choose a grid sample.")
        if key!=self._sample:
            self._history=self.result.history(key)
            self._sample=key
        return self._history

    def _flat_runs(self, w, h, top, floor_z, scale):
        """Fill flat interiors in strips. Leave all sloping and boundary samples to _update."""
        heights = self.cursor.heights
        raw = heights.tobytes()
        stride = heights.itemsize
        tone = _tone(0., 0.)
        yield from range(w)
        for row in range(1, h-1):
            start = row*w
            yield start
            stop = start+w-1
            for a in range(start+1, stop, 64):
                b = min(a+64, stop)
                offset = stride*a
                item = raw[offset:offset+stride]
                span = item*(b-a)
                if not raw.startswith(span, offset):
                    yield from range(a,b)
                    continue
                z = heights[a]
                if z >= top:
                    depth = color = TOP
                elif z <= floor_z:
                    depth = color = 0
                elif (raw.startswith(item, offset-stride) and raw.startswith(item, stride*b)
                      and raw.startswith(span, offset-w*stride) and raw.startswith(span, offset+w*stride)):
                    depth = max(1, min(WALL-1, round((z-floor_z)*scale)))
                    color = tone
                else:
                    yield from range(a,b)
                    continue
                self.height[a:b] = bytes([depth])*(b-a)
                self.shade[a:b] = bytes([color])*(b-a)
            yield stop
        yield from range((h-1)*w, h*w)

    def _update(self, cells):
        r, heights = self.result, self.cursor.heights
        w, h = r.columns, r.rows
        floor_z, top = self.stock.lo[2], self.stock.hi[2]
        scale = 255/(top-floor_z)
        if not self.flat:
            if len(cells) > w*h//5:
                cells = (self._flat_runs(w, h, top, floor_z, scale)
                         if w >= 66 and h >= 3 and w*h >= 16_384 else range(w*h))
            else:
                halo = set(cells)
                for index in cells:
                    if index % w:
                        halo.add(index-1)
                    if index % w != w-1:
                        halo.add(index+1)
                    if index >= w:
                        halo.add(index-w)
                    if index < w*(h-1):
                        halo.add(index+w)
                cells = halo
        dx,dy = 2*r.pitch_x, 2*r.pitch_y
        for i in cells:
            z = heights[i]
            if z >= top:
                self.height[i] = self.shade[i] = TOP
                continue
            if z <= floor_z:
                self.height[i] = self.shade[i] = 0
                continue
            self.height[i] = max(1, min(WALL-1, round((z-floor_z)*scale)))
            if not self.flat and i >= w and i < w*(h-1) and 0 < i%w < w-1:
                x = (heights[i+1]-heights[i-1])/dx
                y = (heights[i+w]-heights[i-w])/dy
                self.shade[i] = _tone(x, y)
            else:
                self.shade[i] = round(79+151*.72)
        self.image = None

    def seek(self, index):
        if self.mode == "range":
            cursor = self.range_cursor
            prior = cursor.index
            if index == prior or not cursor.seek(index):
                return False
            try:
                image = self._width_image(self.range_result, cursor)
            except (MemoryError, ValueError):
                # A changed numeric interval must never reuse a different event's raster.
                cursor.seek(prior)
                raise
            self.range_image = image
            return True
        c = self.cursor
        update = self.mode=="coverage" and (self.frame is None or self.frame.index!=index)
        if update:
            self.frame = self.coverage.frame(index)
        if c.index == index:
            return update
        a, b = self.result.offsets[c.index+1], self.result.offsets[index+1]
        c.seek(index)
        if a != b:
            # Broad seeks can touch millions of samples. The renderer already
            # repaints the whole field in this case, so avoid an equally large set.
            count = self.result.columns * self.result.rows
            limit = count//5 if isinstance(self.stock, Stock) else min(count//5, 48_000)
            cells = range(count) if abs(a-b) > limit else set(c.ids[min(a,b):max(a,b)])
            self._update(cells)
            return True
        return update

    def _raster(self):
        if self.image is None:
            r = self.result
            data = bytearray([255])*(4*len(self.height))
            data[::4] = self.height
            data[1::4] = self.shade
            self.image = G.QImage(bytes(data), r.columns, r.rows,
                                  4*r.columns, G.QImage.Format_RGBA8888).copy()
        return self.image

    def _plan(self, p, view):
        r = self.result
        depth = self.mode == "depth"
        if self.mode == "range":
            r, image = self.range_result, self.range_image
        elif self.mode=="coverage":
            image = G.QImage(self.frame.mask,r.columns,r.rows,r.columns,G.QImage.Format_Indexed8)
            image.setColorTable([Color(ink).rgba() for ink,_ in COVER])
        else:
            image = _image(self.height if depth else self.shade,r.columns,r.rows,depth)
            if depth:
                # Only a depth plan includes the floor. A through opening
                # remains transparent in Stock and in the 3D projection.
                image.setColor(0,_table(True)[1])
        lo = view._map(self.stock.lo)
        p.save()
        if self.mode in ("coverage", "range"):
            p.setRenderHint(G.QPainter.SmoothPixmapTransform,False)
        p.translate(lo)
        p.setTransform(G.QTransform(view.right[0]*r.pitch_x*view.scale,view.down[0]*r.pitch_x*view.scale,
                                    view.right[1]*r.pitch_y*view.scale,view.down[1]*r.pitch_y*view.scale,0.,0.), True)
        p.drawImage(Point(),image)
        p.restore()

    def _relief(self, p, view):
        r = self.result
        low, high = self.stock.lo, self.stock.hi
        origin, right, down = view._map(low), view.right, view.down
        x,y,z = self.stock.spans
        width = view.scale*(abs(right[0])*x + abs(right[1])*y)
        height = view.scale*(abs(down[0])*x + abs(down[1])*y)
        lift = max(0.,-z*down[2]*view.scale)
        center = view.origin
        left = max(0., floor(center.x()-width/2-1))
        top = max(0., floor(center.y()-(height+lift)/2-1))
        width = min(view.width(),ceil(center.x()+width/2+1))-left
        height = min(view.height()+lift,ceil(center.y()+(height+lift)/2+1))-top-lift
        if width < 1. or height < 1.:
            return
        aspect = min(1., max(.36, hypot(down[0],down[1])*1.30))
        # Restrict the display raster while orbiting, zooming or playing. Numeric
        # data always retains the independently selected project grid.
        limit = 98000 if view.interactive else 980000
        factor = min(view.devicePixelRatioF()*1.65, sqrt(limit / (width*(height/aspect+lift))),
                     1950/max(width,height/aspect+lift))
        w, rows = max(1,ceil(width*factor)), max(1,ceil(height*factor))
        h = ceil(rows/aspect)
        plane = G.QImage(w,h,G.QImage.Format_RGBA8888)
        plane.fill(0)
        painter = G.QPainter(plane)
        try:
            painter.setRenderHint(G.QPainter.SmoothPixmapTransform, self.smooth_relief)
            sx, sy = w/width, h/height
            tx, ty = (origin.x()-left)*sx, (origin.y()-top-lift)*sy
            ax,ay = r.pitch_x*view.scale, r.pitch_y*view.scale
            painter.setTransform(G.QTransform(right[0]*ax*sx, down[0]*ax*sy,
                                              right[1]*ay*sx, down[1]*ay*sy, tx,ty))
            painter.drawImage(Point(), self._raster())
        finally:
            painter.end()
        image = _project(plane, rows, lift*factor, self.mode=="depth",
                         facets=not isinstance(self.stock, Stock))
        p.save()
        p.setRenderHint(G.QPainter.SmoothPixmapTransform)
        p.drawImage(Rect(left,top,width,height+lift),image)
        p.restore()

    def _section(self, p, view, point):
        """Section at the selected endpoint along the closest sampled row."""
        r, c = self.result, self.cursor
        lo, hi = self.stock.lo, self.stock.hi
        axis = 0 if abs(view.right[0])>.999999 else 1
        normal = 1-axis
        count = r.columns if axis == 0 else r.rows
        across = r.rows if axis == 0 else r.columns
        pitch = r.pitch_y if axis == 0 else r.pitch_x
        if view.pin is not None:
            point = self.probe(view.pin)[:3]
        at = point[normal] if point else (lo[normal]+hi[normal])*.5
        name = "YX"[axis]
        if not lo[normal] <= at <= hi[normal]:
            self.section_info = f"{name} {at:.5g} mm outside stock. Section unavailable."
            p.setPen(Color("#89410c"))
            p.drawText(view.area, Qt.AlignCenter | Qt.TextWordWrap, self.section_info)
            return
        index = min(across-1,floor((at-lo[normal])/pitch))
        actual = lo[normal] + (index+.5)*pitch
        length = (view.area.width()-28)*view.zoom
        x0 = view.origin.x()-length*.5
        width = length/count
        width_mm = (hi[axis]-lo[axis])/count
        height = view.area.height()*.56*view.zoom
        roof = view.origin.y()-.5*height
        scale = height/(hi[2]-lo[2])
        base = roof+height
        p.save()
        p.setClipRect(view.area.adjusted(-4,46,4,-24),Qt.IntersectClip)
        p.setPen(G.QPen(Color("#728ca4"),1,Qt.DashLine))
        p.drawLine(Point(x0, roof), Point(x0+length, roof))
        path = G.QPainterPath()
        path.moveTo(x0, base)
        for i in range(count):
            column = index*r.columns + i if not axis else i*r.columns + index
            y = base - (c.heights[column]-lo[2])*scale
            path.lineTo(x0 + i*width, y)
            path.lineTo(x0 + (i+1)*width, y)
        path.lineTo(x0+length, base)
        path.closeSubpath()
        gradient = G.QLinearGradient(0, roof, 0, base)
        gradient.setColorAt(0, Color("#71bfb3"))
        gradient.setColorAt(1, Color("#276274"))
        p.fillPath(path, gradient)
        p.strokePath(path, G.QPen(Color("#185567"), 1.1))
        p.setPen(G.QPen(Color("#5b728a"), 1.))
        p.drawLine(Point(x0,base), Point(x0+length,base))
        axis_name = "XY"[axis]
        aspect = scale*(hi[axis]-lo[axis])/length
        x = point[axis] if point else (lo[axis]+hi[axis])*.5
        caption = "Outside stock"
        if lo[axis] <= x <= hi[axis]:
            i = min(count-1, floor((x-lo[axis])/width_mm))
            column = index*r.columns + i if not axis else i*r.columns + index
            depth = hi[2] - c.heights[column]
            y = roof + depth*scale
            pos = x0+(i+.5)*width
            p.setPen(G.QPen(Color("#b43c12"),1.,Qt.DashLine))
            p.drawLine(Point(pos,roof-5),Point(pos,base))
            p.setPen(G.QPen(Color("#ffffff"),1.4))
            p.setBrush(Color("#c33d09"))
            p.drawEllipse(Point(pos,y),4.5,4.5)
            p.setBrush(Qt.NoBrush)
            caption = f"{axis_name} {lo[axis]+(i+.5)*width_mm:.3f}    Depth {depth:.4f} mm"
        p.restore()
        source = "Pinned" if view.pin is not None else "Requested" if point else "Midpoint"
        first = f"{source} {name} {at:.5f}    Sample {actual:.5f} mm"
        second = f"{caption}    Z ×{aspect:.2f}"
        self.section_info = first + ". " + second
        for loc, text in ((view.area.top()+17,first), (view.area.top()+36,second),
                          (view.area.bottom()-4,f"Stock {axis_name} {lo[axis]:g} to {hi[axis]:g} mm    Floor Z {lo[2]:g} mm")):
            space = int(view.area.width()-(85 if view.cube.isVisible() and loc<100 else 0))
            _label(p,p.fontMetrics().elidedText(text,Qt.ElideRight,space),view.area.left(),loc)

    def draw(self, p, view, point):
        self.section = view.is_section()
        if self.section:
            self._section(p, view, point)
        elif view.pitch == 90.:
            self._plan(p,view)
        else:
            self._relief(p,view)

    def legend(self, p, view):
        p.save()
        font = p.font()
        font.setPixelSize(12)
        p.setFont(font)
        if self.mode == "range":
            title = "Depth range width"
            _label(p, title, 13, 23)
            x = 22 + p.fontMetrics().horizontalAdvance(title)
            ramp = G.QLinearGradient(x, 0, x + 54, 0)
            for index, ink in enumerate(RANGE_RAMP):
                ramp.setColorAt(index / 2, Color(*ink))
            p.fillRect(Rect(x, 13, 54, 11), ramp)
            ceiling = self.range_result.width_ceiling_mm
            capped = "+" if ceiling < self.stock.spans[2] else ""
            _label(p, f"0–{ceiling:g}{capped} mm", x + 62, 23)
            p.restore()
            return
        if self.mode=="coverage":
            x=13
            for ink,word in COVER:
                p.fillRect(Rect(x,13,12,11),Color(ink))
                _label(p,word,x+18,23)
                x+=p.fontMetrics().horizontalAdvance(word)+33
            p.restore()
            return
        p.fillRect(Rect(13, 13, 12, 11), Color("#96adbf"))
        _label(p, "Stock", 31, 23)
        if self.mode=="stock":
            p.fillRect(Rect(81, 13, 12, 11), Color(CUT))
            _label(p, "Exposed", 99, 23)
        else:
            ramp = G.QLinearGradient(81.,0.,151.,0.)
            for u in (0.,.5,1.):
                ramp.setColorAt(u,Color.fromRgba(_table(True)[253-round(u*252)]))
            p.fillRect(Rect(81,13,70,11),ramp)
            _label(p, f"0 – {self.stock.spans[2]:g} mm deep", 158,23)
        p.restore()

    def cell(self, view, position):
        """Only a true plan has an unambiguous XY pick at any depth."""
        if (view.pitch!=90 or position is None or not view.area.contains(position)
                or view.cube.isVisible() and view.cube.geometry().contains(position.toPoint())):
            return None
        r = self.range_result if self.mode == "range" else self.result
        a,b = (position.x()-view.origin.x())/view.scale,(position.y()-view.origin.y())/view.scale
        x = view.mid[0]+a*view.right[0]+b*view.down[0]
        y = view.mid[1]+a*view.right[1]+b*view.down[1]
        i = floor((x-self.stock.lo[0])/r.pitch_x)
        j = floor((y-self.stock.lo[1])/r.pitch_y)
        if 0 <= i < r.columns and 0 <= j < r.rows:
            return j*r.columns+i
        return None

    def probe(self, key):
        r = self.result
        height = self.cursor.heights[key]
        x = self.stock.lo[0]+(key % r.columns+.5)*r.pitch_x
        y = self.stock.lo[1]+(key // r.columns+.5)*r.pitch_y
        return x,y,height,self.stock.hi[2]-height

    def first_cut(self, view, position):
        if self.mode == "range":
            return None
        key = self.cell(view,position)
        if key is not None:
            if self.mode=="coverage":
                return self.coverage.visits(key%self.result.columns,key//self.result.columns)[0]
            if changes := self.history(key):
                return changes[0][0]
        return None

    def footprint(self,key):
        study = self.coverage
        column,row = key%study.columns,key//study.columns
        left,low,right,high = map(float,study.extent(column,row))
        title = COVER[self.frame.mask[key]][1]
        return (title + f"    ·    Cell {column+1}, {row+1}",
                f"X {left:.3f} to {right:.3f} mm    Y {low:.3f} to {high:.3f} mm")

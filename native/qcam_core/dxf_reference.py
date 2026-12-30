"""Bounded ASCII DXF reference reader. Only explicit planar model entities are drawn."""
from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
from math import atan2, cos, degrees, dist, hypot, isfinite, radians, sin
import re
from types import MappingProxyType
from typing import Mapping, Optional

MAX_BYTES = 4 * 1024 * 1024
MAX_ENTITIES = 20_000
_NAME = re.compile(r"[A-Z0-9_.$-]{1,64}")
_DECIMAL = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[Ee][+-]?[0-9]+)?")
_INTEGER = re.compile(r"[+-]?[0-9]{1,20}")


class DxfError(ValueError):
    """Diagnostics never interpolate source text or paths."""


@dataclass(frozen=True)
class Entity:
    kind: str
    layer: str
    coords: tuple
    handle: Optional[str] = None

    def arc_point(self, angle):
        x,y,r = self.coords[:3]
        return x+r*cos(radians(angle)), y+r*sin(radians(angle))

    def on_arc(self, angle):
        start, sweep = self.coords[3:]
        return (angle-start)%360 <= sweep

    def points(self):
        """Polyline vertices or radial extrema, in the actual model XY frame."""
        if self.kind == "ARC":
            start, sweep = self.coords[3:]
            return tuple(self.arc_point(a) for a in
                         (start,start+sweep,*(a for a in (0,90,180,270) if self.on_arc(a))))
        if self.kind == "CIRCLE":
            x,y,r = self.coords
            return ((x-r,y-r),(x+r,y+r))
        return tuple(zip(self.coords[::2], self.coords[1::2]))

    def length(self):
        if self.kind == "ARC":
            return self.coords[2]*radians(self.coords[4])
        if self.kind == "CIRCLE":
            return 2*self.coords[2]
        vertices = self.points()
        return sum(dist(a,b) for a,b in zip(vertices,vertices[1:]))

    def distance(self, x, y):
        """Nearest distance for hit testing. A full circle can also be picked at its center."""
        if self.kind in ("ARC","CIRCLE"):
            cx,cy,r = self.coords[:3]
            d = hypot(x-cx,y-cy)
            if self.kind == "CIRCLE":
                return min(d,abs(d-r))
            if self.on_arc(degrees(atan2(y-cy,x-cx))):
                return abs(d-r)
            return min(dist(pt,(x,y)) for pt in self.points()[:2])
        closest = float("inf")
        pts = self.points()
        for (a,b),(c,d) in zip(pts,pts[1:]):
            u,v = c-a,d-b
            span = hypot(u,v)
            if span:
                u,v = u/span,v/span
                t = min(span,max(0.,u*(x-a)+v*(y-b)))
                closest = min(closest,hypot(x-a-t*u,y-b-t*v))
        return closest


@dataclass(frozen=True)
class DxfDocument:
    source_sha256: str
    version: Optional[str]
    insunits: Optional[int]
    layers: tuple
    entities: tuple
    excluded: Mapping[str, int]
    reasons: Mapping[str, int]
    suppressed: Mapping[str, str]
    omissions: Mapping[tuple, int]

    @property
    def unit_hint(self):
        return {1:"in", 4:"mm"}.get(self.insunits)

    @property
    def partial(self):
        return bool(self.excluded)

    def supports(self, unit):
        return unit in ("mm","in") and (self.insunits in (None,0) or unit == self.unit_hint)

    def measure(self, digest, first, second=None, *, units=None, hidden=()):
        """Return a source-unit dimension only after explicit confirmation for this document."""
        _require(self.source_sha256 == digest, "The drawing changed. Reselect the references.")
        _require(self.supports(units), "Confirm units compatible with the DXF header.")
        def visible(index):
            _require(type(index) is int and 0 <= index < len(self.entities), "Select a drawing entity.")
            entity = self.entities[index]
            _require(entity.layer not in self.suppressed and entity.layer not in hidden,
                     "Select a visible reference.")
            return entity
        a = visible(first)
        if second is None:
            return a.length()
        b = visible(second)
        _require(first != second and a.kind == b.kind == "CIRCLE", "Select two different circle centers.")
        return dist(a.coords[:2],b.coords[:2])


def _require(condition, message="Malformed ASCII DXF."):
    if not condition:
        raise DxfError(message)


def _pairs(data):
    _require(not data.startswith(b"AutoCAD Binary DXF") and
             not re.search(rb"[^\t\r\n\x20-\x7e]", data), "Expected plain ASCII DXF.")
    text = data.decode("ascii").replace("\r\n", "\n").replace("\r", "\n")
    # Bound memory before splitting even on input consisting entirely of newlines.
    _require(text.count("\n") <= 1_000_000, "Too many DXF groups.")
    lines = iter(text.rstrip("\n").split("\n"))
    for line in lines:
        raw = next(lines, None)
        _require(raw is not None and len(raw) <= 4096 and len(line) <= 32)
        code = line.strip()
        _require(code.isdigit() and len(code) <= 4 and int(code) <= 1071)
        code, value = int(code), raw.strip()
        if code == 999:
            continue
        if (10 <= code <= 59 or 110 <= code <= 149 or 210 <= code <= 239
                or 460 <= code <= 469 or 1010 <= code <= 1059):
            _require(len(value) <= 80 and _DECIMAL.fullmatch(value), "Invalid DXF number.")
            number = float(value)
            _require(isfinite(number) and (number != 0 or not re.search("[1-9]", value.lower().split("e")[0])),
                     "DXF number is outside the supported range.")
            value = number
        elif (60 <= code <= 99 or 160 <= code <= 179 or 270 <= code <= 299
              or 370 <= code <= 389 or 400 <= code <= 409 or 420 <= code <= 459
              or code in (1060, 1070, 1071)):
            _require(_INTEGER.fullmatch(value), "Invalid DXF integer.")
            value = int(value)
        yield code, value


def _records(data):
    """Group by structural code 0. HEADER variables use code 9."""
    marker = None
    fields = []
    for code, value in _pairs(data):
        if code in (0, 9):
            if marker is not None:
                yield marker[0], marker[1], fields
            marker = (code, value.upper())
            fields = []
        else:
            _require(marker is not None and len(fields) < 100_000)
            fields.append((code, value))
    if marker is not None:
        yield marker[0], marker[1], fields


def _one(fields, code, default=None):
    values = [v for k,v in fields if k == code]
    _require(len(values) <= 1, "Duplicate geometry or header field.")
    return values[0] if values else default


def _layer(name):
    _require(0 < len(name) <= 255 and not any(c in name for c in '<>/\\":;?*=\t'),
             "Unsupported DXF layer name.")
    return name


def _polyline(fields):
    count, flag = _one(fields,90), _one(fields,70,0)
    if flag & ~129 or any(code in (40,41,42,43) and value for code,value in fields):
        return None,"polyline width, bulge or flags"
    v = [(code,value) for code,value in fields if code in (10,20)]
    _require(count is not None and 2 <= count <= MAX_ENTITIES and len(v) == count*2
             and all(code == (10 if i%2==0 else 20) for i,(code,_) in enumerate(v)),
             "Incomplete lightweight polyline.")
    coords = tuple(val for _,val in v)
    _require(all(abs(n)<=1e12 for n in coords), "Drawing extent exceeds the viewer range.")
    if flag & 1 and coords[-2:]!=coords[:2]:
        coords += coords[:2]
    if any(coords[j:j+2] == coords[j+2:j+4] for j in range(0,len(coords)-2,2)):
        return None,"zero length polyline edge"
    return coords,None


def _entity(kind, fields):
    if kind not in ("LINE", "CIRCLE", "ARC", "LWPOLYLINE"):
        return None, "unsupported"
    paper = _one(fields, 67, 0)
    _require(paper in (0,1))
    if paper or _one(fields, 410, "Model").casefold() != "model":
        return None, "paper space"
    if any(_one(fields,k,0) for k in (30,31,38,39,210,220)) or _one(fields,230,1) != 1:
        return None, "nonplanar or nondefault extrusion"
    if _one(fields,60,0):
        return None, "invisible"
    if kind == "LWPOLYLINE":
        return _polyline(fields)
    codes = (10,20,11,21) if kind=="LINE" else (10,20,40,50,51) if kind=="ARC" else (10,20,40)
    values = tuple(_one(fields, code) for code in codes)
    _require(None not in values, "Incomplete line, arc or circle.")
    _require(all(abs(n) <= 1e12 for n in values), "Drawing extent exceeds the viewer range.")
    if kind == "LINE":
        _require(values[:2] != values[2:], "Zero length line.")
    else:
        _require(values[2] > 0, "Invalid radius.")
        if kind == "ARC":
            start,end = values[3:]
            if not 0 < abs(end-start) < 360:
                return None,"ambiguous arc sweep"
            values = (*values[:3],start%360,(end-start)%360)
    return values, None


def read_dxf(data: bytes) -> DxfDocument:
    _require(type(data) is bytes and 0 < len(data) <= MAX_BYTES, "Expected DXF bytes up to 4 MiB.")
    section = None
    seen, headers = set(), set()
    layers, entities, curves = {}, [], []
    suppressed, declared, omissions = {}, set(), Counter()
    excluded, reasons = Counter(), Counter()
    version = units = None
    eof = in_block = False
    count = 0
    for code, kind, fields in _records(data):
        _require(not eof and _NAME.fullmatch(kind))
        if code == 9:
            _require(section == "HEADER")
            if kind in ("$ACADVER", "$INSUNITS"):
                _require(kind not in headers)
                headers.add(kind)
                if kind == "$ACADVER":
                    version = _one(fields, 1)
                    _require(version and re.fullmatch(r"AC[0-9.]{2,12}", version))
                else:
                    units = _one(fields, 70)
                    _require(units is not None and 0 <= units <= 32767)
            continue
        if kind == "SECTION":
            _require(section is None and len(fields) == 1 and fields[0][0] == 2)
            section = fields[0][1].upper()
            _require(_NAME.fullmatch(section) and section not in seen)
            seen.add(section)
        elif kind == "ENDSEC":
            _require(section and not fields and not in_block)
            section = None
        elif kind == "EOF":
            _require(not fields and section is None)
            eof = True
        else:
            _require(section and section != "HEADER")
            if section == "TABLES" and kind == "LAYER":
                name = _layer(_one(fields, 2, ""))
                _require(name not in declared, "Duplicate layer declaration.")
                declared.add(name)
                layers[name] = None
                flags,color = _one(fields,70,0),_one(fields,62,0)
                states = [text for flag,text in ((flags & 1,"frozen"),(color < 0,"off")) if flag]
                if states:
                    suppressed[name] = " + ".join(states)
            if section not in ("ENTITIES", "BLOCKS"):
                continue
            if section == "BLOCKS":
                if kind == "ENDBLK":
                    _require(in_block)
                    in_block = False
                    continue
                if kind == "BLOCK":
                    _require(not in_block)
                    in_block = True
                _require(in_block)
            count += 1
            _require(count <= MAX_ENTITIES, "DXF exceeds 20,000 entities.")
            layer = _layer(_one(fields, 8, "0"))
            layers[layer] = None
            if section == "BLOCKS":
                values, reason = None, "block definition"
            else:
                values, reason = _entity(kind, fields)
            if reason:
                excluded[kind] += 1
                reasons[reason] += 1
                omissions[(layer,kind,reason)] += 1
            else:
                h = _one(fields,5,"")
                handle = h.upper() if re.fullmatch("[a-fA-F0-9]{1,16}",h) else None
                # Keep older line / circle indices stable when adding curve references.
                target = curves if kind in ("ARC","LWPOLYLINE") else entities
                target.append(Entity(kind, layer, values, handle))
    _require(eof and "ENTITIES" in seen, "Missing ENTITIES or EOF.")
    entities.extend(curves)
    _require(entities, "No supported planar model-space references.")
    _require(len(layers) <= MAX_ENTITIES, "Too many DXF layers.")
    _require(len({name.casefold() for name in layers})==len(layers), "Inconsistent DXF layer spelling.")
    return DxfDocument(sha256(data).hexdigest(), version, units, tuple(layers), tuple(entities),
                       MappingProxyType(dict(excluded)), MappingProxyType(dict(reasons)),
                       MappingProxyType(suppressed), MappingProxyType(dict(omissions)))

"""Read only reference axes and attach frames from pinned offline machine definitions.

These are diagrams of the published kinematic chains. The arbors, travel stops,
workpiece origin, actual positions, controller configuration and geometry are unknown.
"""
from dataclasses import dataclass
from hashlib import sha256
import json
from math import cos, sin, radians, hypot, isfinite, isclose
from pathlib import Path

from .setup_project import read_bounded

CATALOG = "b74fedaa83f174d7b2f06d79121278511f6abc2b6ae4899db1d8d54056124c8e"
LIMIT = 4 << 20


def _check(ok, message="The machine definition has incompatible kinematics."):
    if not ok:
        raise ValueError(message)


def _number(value):
    _check(type(value) in (int,float) and isfinite(value))
    return float(value)


def _vector(raw, *, unit=False):
    _check(type(raw) is list and len(raw)==3)
    result = tuple(_number(v) for v in raw)
    if unit:
        _check(abs(hypot(*result)-1.)<1e-5)
    return result


def _interval(low, high):
    def end(v):
        return None if v is None or v=="unlimited" else _number(v)
    a,b = end(low),end(high)
    _check(a is None or b is None or a<=b)
    return a,b


@dataclass(frozen=True,slots=True)
class Joint:
    name: str
    link: str
    low: float | None
    high: float | None
    kind: str = ""
    direction: tuple | None = None
    pivot: tuple | None = None
    identifier: str = ""

    @property
    def window(self):
        """A display interval for the schematic slider, never a controller limit."""
        if self.kind=="rotary" and (self.low is None or self.high is None):
            return (self.low if self.low is not None else -180.,
                    self.high if self.high is not None else 180.)
        return self.low,self.high

    @property
    def unit(self):
        return {"rotary":"°","linear":" mm"}.get(self.kind,"")


@dataclass(frozen=True,slots=True)
class Model:
    vendor: str
    model: str
    filename: str
    digest: str
    version: str
    axes: tuple

    @property
    def title(self):
        return self.vendor + "  " + self.model

    def names(self,link):
        return tuple(j.name for j in self.axes if j.link==link)

    def matches(self, text, count=None):
        searchable = f"{self.title} {self.filename} {self.digest}".casefold()
        return ((not count or len(self.axes)==count)
                and all(word in searchable for word in text.casefold().split()))


def catalog(data):
    _check(type(data) is bytes and sha256(data).hexdigest()==CATALOG,
           "Use the exact public machine index for this preview.")
    result = []
    for row in json.loads(data):
        if row.get("machining")!="MILLING" or row.get("hidden",False):
            continue
        name = row["filename"]
        _check(name.endswith(".mch") and name == Path(name).name and "\\" not in name)
        axes = tuple(Joint(t["id"],t["link"],*_interval(t["rangeMin"],t["rangeMax"]))
                     for t in row["axis"])
        result.append(Model(row["vendor"],row["model"],name,row["sha256"],row["version"],axes))
    _check(len(result)==len(set(r.digest for r in result))==516)
    return tuple(result)


def directory(path):
    """Index one user-selected folder. Never follow data-driven paths or search subfolders."""
    root = Path(path)
    _check(root.is_absolute() and not root.is_symlink(),"Choose a local machine folder.")
    try:
        rows = catalog(read_bounded(root/"machines.json",LIMIT))
        present = {p.name for p in root.iterdir() if p.suffix==".mch"}
    except (OSError, ValueError):
        raise ValueError("Choose a folder containing the pinned machines.json index.") from None
    available = {}
    issues = set()
    for item in rows:
        if item.filename not in present:
            continue
        try:
            data = read_bounded(root/item.filename,LIMIT)
            available[item.digest] = definition(item,data)
        except (OSError, ValueError):
            issues.add(item.digest)
    return rows,available,frozenset(issues)


@dataclass(frozen=True,slots=True)
class Frame:
    name: str
    chain: tuple
    origin: tuple
    x: tuple
    z: tuple

    @property
    def y(self):
        return cross(self.z,self.x)


@dataclass(frozen=True,slots=True)
class Definition:
    item: Model
    head: Frame
    table: Frame
    axes: tuple
    differences: tuple

    def joint(self, name):
        return next(axis for axis in self.axes if axis.name==name)

    def transform(self, label, increments):
        """Move the reference triad for an illustrative combination of axis displacements."""
        _check(label in ("head","table"))
        frame = getattr(self,label)
        keys = {a.name for a in self.axes}
        _check(type(increments) is dict and set(increments)<=keys)
        for name,value in increments.items():
            low,high = self.joint(name).window
            _check(low is not None and high is not None and low<=_number(value)<=high,
                   "Keep the displacement within the displayed interval.")
        p,x,z = frame.origin,frame.x,frame.z
        # Nodes use the common published rest frame. Apply the innermost transform first.
        for name in reversed(frame.chain):
            axis = self.joint(name)
            delta = increments.get(name,0.)
            if axis.kind=="linear":
                p = add(p,scaled(axis.direction,delta))
            else:
                origin = axis.pivot
                a = axis.direction
                p = add(origin,turn(subtract(p,origin),a,delta))
                x,z = turn(x,a,delta),turn(z,a,delta)
        return Frame(label,frame.chain,p,x,z)


def add(a,b):
    return tuple(x+y for x,y in zip(a,b,strict=True))


def subtract(a,b):
    return tuple(x-y for x,y in zip(a,b,strict=True))


def scaled(a,s):
    return tuple(x*s for x in a)


def cross(a,b):
    x,y,z = a
    u,v,w = b
    return y*w-z*v,z*u-x*w,x*v-y*u


def turn(v,axis,degrees):
    a = radians(degrees)
    c,s = cos(a),sin(a)
    factor = (1-c)*sum(x*y for x,y in zip(v,axis,strict=True))
    return add(add(scaled(v,c),scaled(cross(axis,v),s)), scaled(axis,factor))


def _same(x,y):
    return x is y or x is not None and y is not None and isclose(x,y,abs_tol=1e-5)


def definition(model,data):
    _check(type(model) is Model and type(data) is bytes and len(data)<=LIMIT and
           sha256(data).hexdigest()==model.digest,"Machine file does not match its catalog entry.")
    try:
        doc = json.loads(data)
        _check((doc["general"]["vendor"],doc["general"]["model"])==(model.vendor,model.model))
        k = doc["kinematics"]["default"]
        _check(k["units"]["angle"]=="degrees" and k["units"]["length"]=="mm"
               and k["conventions"]["rotation"]=="right-handed")
        frames, axes, differences = {}, {}, []

        def visit(nodes,parents):
            _check(len(parents)<=8)
            for n in nodes:
                kind, chain = n["type"],parents
                if kind in ("linear","rotary"):
                    chain = parents+(n,)
                elif kind in ("head","table"):
                    _check(kind not in frames)
                    attach = n["attach_frame"]
                    x = _vector(attach["x_direction"],unit=True)
                    z = _vector(attach["z_direction"],unit=True)
                    _check(abs(sum(u*v for u,v in zip(x,z)))<1e-5)
                    names = tuple(v["name"] for v in chain)
                    frames[kind] = Frame(kind,names,_vector(attach["point"]),x,z)
                    for v in chain:
                        name = v["name"]
                        _check(name not in axes)
                        rotary = v["type"]=="rotary"
                        geom = v["axis_of_rotation"] if rotary else v
                        limits = _interval(v.get("min"),v.get("max"))
                        axes[name] = Joint(name,kind,*limits,v["type"],_vector(geom["direction"],unit=True),
                                            _vector(geom["point"]) if rotary else None,v["id"])
                else:
                    _check(kind=="static")
                visit(n.get("parts",()),chain)

        visit(k["parts"],())
        _check(len(axes)==len(model.axes) and set(frames)=={"table","head"})
        for frame in frames.values():
            if frame.chain!=model.names(frame.name):
                differences.append(frame.name + " chain")
        for joint in model.axes:
            actual = axes.get(joint.name)
            if not actual or actual.link!=joint.link or not (
                    _same(actual.low,joint.low) and _same(actual.high,joint.high)):
                differences.append(joint.name + " interval or link")
        return Definition(model,frames["head"],frames["table"],tuple(axes.values()),tuple(differences))
    except (KeyError,TypeError,OverflowError,RecursionError):
        raise ValueError("Cannot describe the kinematics of this file.") from None

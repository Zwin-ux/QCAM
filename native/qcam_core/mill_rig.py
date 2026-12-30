"""Two offline LinuxCNC 2.9.10 Vismach mesh references.

Only the 12 pinned triangle assets are read. The transforms are observations
of those models, independent of HAL, actual machinery or the open program.
"""
from dataclasses import dataclass
from hashlib import sha256
from math import sin, cos, radians, isfinite
from pathlib import Path

from .setup_project import read_bounded

VERSION = "LinuxCNC 2.9.10"
COMMIT = "86cdca76fa2a36274c432caa21952b23c267989a"
PIN = {
    "arm.stl": "b6632ae3e05086647eaf2397ae05ada660973d54eaf7af9f3514464f7cccb4ff",
    "base.stl": "22c5c877c6a151a5c238b033f68eb4ead930f853e63d0aca6e4709bc62f8a584",
    "carousel.stl": "6a0b1fb49207686627c0f865f7a5d19ba8b828e449594255cea740e468174e57",
    "head.stl": "833c281df3ed101549d166e9a22af14a3605e9d329c30515091a1aec3345ed93",
    "saddle.stl": "219fff1ff760d63e0684077f156af750f3c84058a9998a65aaf21858ad743202",
    "table.stl": "c583e90d6a30f7928f5ed6b47afddd6868aee0dfeb612e302c8733fbda4d05b8",
    "atc.obj": "7dedd58e932b382285bf21595d950b6192b11f191607cfcf79c2aee0c8049cd9",
    "bed.obj": "6a6db87a0b6c459f9a5a22e381f6694870d070c1b8d2fc75a4d676a231bcd643",
    "gantri.obj": "b2defeacf3d9edddc9905a967e7bb64847a7b51414509e38c2a203eb8da3ed3b",
    "head.obj": "f2a6f5ce26e0c72e9dfbb4d40bbd81d0455eb0a13f5a6a620564269cd8eb5f6a",
    "headz.obj": "8ef9a0e45d9b7bac7db9c3802a8d084b4f90a6d78ce1201e012e6dc9663c44b6",
    "rangka.obj": "4f9b0148fb54672007ae30ac7007ce2b1cb32cf36285fd3f7060b52248496259",
}
MODELS = {
    "vmc": ("Vertical mill", "linuxcnc/configs/sim/axis/vismach/VMC_toolchange", "stl"),
    "router": ("Gantry router", "linuxcnc/share/qtvcp/panels/vismach_router_atc", "obj"),
}
PARTS = {
    "vmc": (("base","Column",()), ("saddle","Saddle",("Y",)), ("table","Table",("Y","X")),
            ("head","Head",("Z",)), ("arm","Changer arm",("Arm",)),
            ("carousel","Carousel",("Arm","Carousel"))),
    "router": (("rangka","Frame",()), ("bed","Bed",()), ("atc","Tool rack",()),
               ("gantri","Gantry",("Y",)), ("head","Carriage",("Y","X")),
               ("headz","Head",("Y","X","Z"))),
}


@dataclass(frozen=True, slots=True)
class Control:
    key: str
    low: float
    high: float
    suffix: str
    note: str


@dataclass(frozen=True, slots=True)
class Body:
    filename: str
    label: str
    joints: tuple
    xyz: tuple
    triangles: tuple

    @property
    def bounds(self):
        xs,ys,zs = zip(*self.xyz)
        return tuple(f(axis) for f in (min,max) for axis in (xs,ys,zs))


@dataclass(frozen=True, slots=True)
class Model:
    key: str
    parts: tuple
    controls: tuple

    def pose(self, values):
        if (type(values) is not dict or set(values)!={a.key for a in self.controls}
                or any(type(n) not in (float,int) or not a.low<=n<=a.high
                       for a in self.controls for n in [values[a.key]])):
            raise ValueError("Supply one position within each diagram window.")
        return tuple(_placed(self.key, part, values) for part in self.parts)


def _mesh(filename, raw):
    """Read just the indexed or unindexed triangle positions. Ignore all material links."""
    if type(raw) is not bytes or filename not in PIN or sha256(raw).hexdigest()!=PIN[filename]:
        raise ValueError("This reference mesh is missing or changed.")
    text = raw.decode("ascii")
    if filename.endswith(".obj"):
        vertices = tuple(tuple(map(float,line.split()[1:]))
                         for line in text.splitlines() if line.startswith("v "))
        triangles = tuple(int(item.split("/",1)[0])-1 for line in text.splitlines()
                          if line.startswith("f ") for item in line.split()[1:])
    else:
        unique = {}
        flat = []
        for line in text.splitlines():
            if line.lstrip().startswith("vertex "):
                v = tuple(map(float, line.split()[1:]))
                flat.append(unique.setdefault(v,len(unique)))
        vertices = tuple(unique)
        triangles = tuple(flat)
    if (not 3<=len(vertices)<=20000 or not 3<=len(triangles)<=40000 or len(triangles)%3
            or any(i<0 or i>=len(vertices) for i in triangles)
            or any(len(v)!=3 or any(not isfinite(x) or abs(x)>10000 for x in v) for v in vertices)):
        raise ValueError("The model has inconsistent display geometry.")
    return vertices, triangles


def _controls(key, parts):
    if key=="vmc":
        # Both published VMC simulation INIs specify the same XYZ windows in mm.
        return tuple(Control(k,lo,hi," mm","Virtual axis setting  ·  0.1 model unit per mm")
                     for k,lo,hi in (("X",-300.,300.),("Y",-100.,100.),("Z",-400.,0.))) + (
            Control("Arm",-180.,180.,"°","Illustration only  ·  angle about model Z"),
            Control("Carousel",0.,10.," idx","Illustration only  ·  36° per index about its own center"))
    # No matching router limits or physical input unit are assumed. The
    # viewing windows use the published mesh spans in each displayed axis.
    base,z = parts[1].bounds,parts[5].bounds
    return tuple(Control(k,-d,d," model units","Illustrative range only  ·  unknown physical scale")
                 for k,d in zip("XYZ",(base[3]-base[0],base[5]-base[2],z[4]-z[1])))


def load(root, key):
    """Read a complete model or refuse without returning a partial assembly."""
    if type(key) is not str or key not in MODELS or not isinstance(root,Path) or not root.is_absolute():
        raise ValueError("Choose an original model and its local inputs folder.")
    _,rel,ext = MODELS[key]
    folder = root/rel
    try:
        if (any(p.is_symlink() for p in (folder,*folder.parents) if p.is_relative_to(root))
                or not folder.resolve().is_relative_to(root.resolve())):
            raise ValueError
        parts = []
        for name,label,joints in PARTS[key]:
            filename = name+"."+ext
            data = read_bounded(folder/filename, 1500000)
            parts.append(Body(filename,label,joints,*_mesh(filename,data)))
    except (OSError, RuntimeError, ValueError):
        raise ValueError("Choose the original inputs folder. A model file is missing or changed.") from None
    return Model(key,tuple(parts),_controls(key,parts))


def _placed(key, part, v):
    name = part.filename.split(".")[0]
    if key=="router":
        # The source meshes stand on Y. The published model rotates +90° around X,
        # then the vertical slide sits at 133 minus 77 relative to that origin.
        x,y,z = (v[k] if k in part.joints else 0. for k in "XYZ")
        if name=="headz":
            z += 56.
        points = tuple((i+x,-k+y,j+z) for i,j,k in part.xyz)
    elif name in ("carousel","arm"):
        angle = radians(v["Arm"])
        s,c = sin(angle),cos(angle)
        points = part.xyz
        if name=="carousel":
            turn = radians(36*v["Carousel"])
            a,b = sin(turn),cos(turn)
            x,y = 19.689,43.93
            points = tuple((x+b*(i-x)-a*(j-y),y+a*(i-x)+b*(j-y),k) for i,j,k in points)
        points = tuple((c*i-s*j,s*i+c*j,k) for i,j,k in points)
    else:
        x,y,z = (.1*v[k] if k in part.joints else 0. for k in "XYZ")
        if name=="head":
            z += 4.
        # Local offsets precede grouping. Only the Y joint moves both together.
        if name=="saddle":
            y += 7.
        if name=="table":
            y += 8.
        points = tuple((i+x,j+y,k+z) for i,j,k in part.xyz)
    return Body(part.filename,part.label,part.joints,points,part.triangles)

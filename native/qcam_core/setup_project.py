"""Static projects. Source STEP bytes are authoritative and display data is rebuilt."""
from __future__ import annotations
import base64
from dataclasses import dataclass, replace
from decimal import Decimal
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
import unicodedata

from typing import TYPE_CHECKING

from . import assembly, part, part_review

if TYPE_CHECKING:
    from .inspection import Inspection

SCHEMA = "qcam.static-setup/1"
LIMIT = 46 * 1024 * 1024
STEP_LIMIT = 16 * 1024 * 1024
FACTORS = {"mm": Decimal(1), "in": Decimal("25.4")}
SOURCES = {"millimetre":"mm","millimeter":"mm","inch":"in","metre":"m","centimetre":"cm"}
REFERENCE = "VF-2SS · NGC"
REFERENCE_ID = "haas.vf-2ss.ngc.dimensioning-reference/1"
TABLE_MM = (914, 356)


class SetupError(ValueError):
    pass


def require(ok, message="Invalid or inconsistent setup project."):
    if not ok:
        raise SetupError(message)


def digest(blob):
    return sha256(blob).hexdigest()


def _json(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, allow_nan=False,
                      separators=(",", ":")).encode("utf-8")


def _unique(entries):
    out = {}
    for key,value in entries:
        require(key not in out)
        out[key] = value
    return out


def label(value, limit=80, optional=False):
    require(type(value) is str and len(value) <= limit and value == value.strip()
            and (bool(value) or optional), "Check the name and length.")
    safe = unicodedata.normalize("NFKC", value)
    require(not any(c in "/\\:" or unicodedata.category(c).startswith("C") for c in safe)
            and safe not in (".",".."), "Use a name without paths or control characters.")
    return value


def numeric(value, bound=100000):
    require(type(value) in (float, int) and -bound <= value <= bound,
            "A setup coordinate is outside the review range.")
    return float(value)


def vector(vals):
    require(type(vals) in (list,tuple) and len(vals)==3)
    return tuple(numeric(x) for x in vals)


def from_field(text, unit):
    s = text.strip()
    require(re.fullmatch(r"[+-]?(?:[0-9]{1,8}(?:[.][0-9]{0,10})?|[.][0-9]{1,10})", s),
            "Enter a decimal value using the displayed units.")
    return numeric(float(Decimal(s)*FACTORS[unit]))


def display(mm, unit, digits=6):
    # Display strings are never written back unless the operator edits that axis.
    s = f"{Decimal(str(mm))/FACTORS[unit]:.{digits}f}".rstrip("0").rstrip(".")
    return "0" if s == "-0" else s


def read_bounded(path, maximum):
    path = Path(path)
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and 0 < info.st_size <= maximum,
            "Choose a regular file within the size limit.")
    fd = os.open(path, os.O_RDONLY | getattr(os,"O_NOFOLLOW",0) | getattr(os,"O_NONBLOCK",0))
    with os.fdopen(fd,"rb") as stream:
        require(part._stamp(os.fstat(fd)) == part._stamp(info), "Source changed during open.")
        blob = stream.read(maximum+1)
        require(len(blob)==info.st_size and part._stamp(path.lstat())==part._stamp(info)
                and part._stamp(os.fstat(fd))==part._stamp(info), "Source changed during open.")
    return blob


@dataclass(frozen=True, eq=False)
class Body:
    name: str
    raw: bytes
    mesh: dict
    index: part_review.ReviewIndex
    assembly_v2: bool = False
    regions: bytes | None = None
    planes: bytes | None = None
    plane_stamp: str | None = None

    @property
    def key(self):
        return self.index.source_key

    @property
    def unit(self):
        return SOURCES[self.mesh["units"]]

    def record(self):
        return dict(name=self.name, unit=self.mesh["units"], sha256=self.key[5:],
                    geometry=self.index.geometry_digest, step=base64.b64encode(self.raw).decode("ascii"),
                    **({"assembly":"qcam.xde/2"} if self.assembly_v2 else {}))


def _body(name, data, reader, cancel, *, legacy=False, active=None):
    label(name,255)
    require(Path(name).suffix.lower() in (".stp",".step") and 0<len(data)<=STEP_LIMIT,
            "Choose one self-contained STEP file up to 16 MiB.")
    identity=digest(data)
    # Only the model already on screen may be reused. Never cache a previous
    # document, its settings, or its review bytes. Revalidate and reindex it.
    reuse=bool(reader and active and "components" in active.mesh and
               active.assembly_v2== (not legacy) and active.raw==data and
               active.key=="step:"+identity)
    observations = []
    plane_observations = []
    if reuse:
        part._cancelled(cancel)
        mesh=part._validate(active.mesh,identity)
    else:
        with tempfile.TemporaryDirectory(prefix="qcam-setup-") as tmp:
            snapshot = Path(tmp)/"source.step"
            snapshot.write_bytes(data)
            mesh = part.read_part(snapshot,reader_python=reader,cancel=cancel,assemblies=True,legacy=legacy,
                                  observations=observations,plane_observations=plane_observations)
    index = part_review.index_part(mesh,"step:"+identity)
    part._cancelled(cancel)
    if reuse:
        require(index.geometry_digest==active.index.geometry_digest,
                "The active geometry changed. Reopen the source in a new workspace.")
    planes = plane_observations[0] if plane_observations else None
    return Body(name,data,mesh,index,assembly_v2=bool("components" in mesh and not legacy),
                regions=observations[0] if observations else None,planes=planes,
                plane_stamp=digest(index.geometry_digest.encode("ascii") + planes) if planes is not None else None)


def import_step(path,reader,cancel,*,active=None):
    path = Path(path)
    return _body(path.name,read_bounded(path,STEP_LIMIT),reader,cancel,active=active)


def _restore(meta,reader,cancel,*,active=None):
    require(type(meta) is dict)
    fields={"name","unit","sha256","geometry","step"}
    new_assembly="assembly" in meta
    require(set(meta)==fields or (set(meta)==fields|{"assembly"} and meta["assembly"]=="qcam.xde/2"))
    require(type(meta["step"]) is str and len(meta["step"]) <= 4*((STEP_LIMIT+2)//3))
    raw = base64.b64decode(meta["step"],validate=True)
    require(digest(raw)==meta["sha256"], "Embedded STEP checksum mismatch.")
    body = _body(meta["name"],raw,reader,cancel,legacy=not new_assembly,active=active)
    require(body.assembly_v2==new_assembly,"Inconsistent assembly revision.")
    require(body.mesh["units"]==meta["unit"] and body.index.geometry_digest==meta["geometry"],
            "Source units or geometry changed. Selection cannot be restored.")
    return body


@dataclass(frozen=True)
class Setup:
    primary: Body
    title: str
    fixture: Body | None = None
    material: str = ""
    units: str = "mm"
    datum: tuple = (0.,0.,0.)
    center: tuple = (0.,0.,0.)
    angle: float = 0.
    selection: str = "part"
    view: str = "model"
    inspection: Inspection | None = None

    @property
    def components(self):
        return self.primary.mesh.get("components",())

    def __post_init__(self):
        label(self.title)
        label(self.material,64,True)
        require(self.units in FACTORS and self.view in ("model","drawing"))
        require(type(self.selection) is str and (self.selection=="part"
                or self.selection=="fixture" and self.fixture is not None
                or self.selection in self.primary.index.items), "Missing saved selection.")
        if self.components:
            require(self.fixture is None and self.view=="model" and
                    (self.selection=="part" or self.selection.startswith("occ:")),
                    "Use the component browser for a STEP assembly.")
        if self.inspection and self.inspection.isolate:
            require(self.components and self.selection.startswith("occ:"),
                    "Select a component to isolate it.")
        if self.inspection and self.inspection.hidden:
            from . import structure
            require(set(self.inspection.hidden) < structure.leaves(self.components),
                    "Keep at least one component visible. Check the saved component identities.")
        require(isinstance(self.datum,tuple) and isinstance(self.center,tuple))
        vector(self.datum)
        vector(self.center)
        numeric(self.angle,360)
        if self.inspection and self.inspection.pins:
            from .inspection import pinned
            pinned(self.primary, self.inspection.pins)
        require(self.fixture is not None or (self.center==(0.,0.,0.) and self.angle==0.))
        if self.fixture:
            require("components" not in self.fixture.mesh, "A second input must be one solid.")
            require(sum(len(b.mesh["triangles"]) for b in (self.primary,self.fixture))<=540000,
                    "This pair exceeds the 180,000 triangle review limit.")

    def with_fixture(self,body):
        bounds=self.primary.mesh["bounds"]
        center=tuple((bounds[i]+bounds[i+3])/2 for i in range(3))
        return replace(self,fixture=body,center=center,angle=0.,selection="fixture")

    def without_fixture(self):
        return replace(self,fixture=None,center=(0.,0.,0.),angle=0.,selection="part")

    def pose(self):
        require(self.fixture is not None)
        return dict(id="fixture",asset_key=self.fixture.key,visible=True,
                    center_mm=list(self.center), rotation_deg=[0.,0.,self.angle])

    def scene(self):
        if not self.fixture:
            return ()
        return (assembly.PlacedInstance("fixture",assembly.place(self.fixture.mesh,self.center,
                    (0.,0.,self.angle),source_bounds=self.fixture.mesh["bounds"]),True),)

    def settings(self):
        return dict(title=self.title,material=self.material,units=self.units,datum_mm=self.datum,
                    center_mm=self.center,rotation_z_deg=self.angle,selection=self.selection,
                    view=self.view,reference=REFERENCE_ID if self.inspection is None else None)


def new_project(body):
    return Setup(body,Path(body.name).stem.strip()[:80].rstrip() or "Untitled",
                 units="in" if body.unit=="in" else "mm")


def encode(project, *, review=False):
    require(project.inspection is None or review, "Use a review receipt to retain the inspection.")
    payload=dict(schema=SCHEMA if project.inspection is None else "qcam.review-setup/1",primary=project.primary.record(),
                 fixture=project.fixture.record() if project.fixture else None,
                 setup=project.settings())
    data=_json(dict(payload=payload,sha256=digest(_json(payload))))+b"\n"
    require(len(data)<=LIMIT)
    return data


def _check_settings(s, inspection):
    require(type(s) is dict and set(s)=={"title","material","units","datum_mm","center_mm",
            "rotation_z_deg","selection","view","reference"} and
            s["reference"]==(REFERENCE_ID if inspection is None else None))


def restore_settings(primary, other, s, inspection):
    """Restore a bounded set of values against already verified solid identities."""
    _check_settings(s, inspection)
    return Setup(primary,s["title"],other,s["material"],s["units"],vector(s["datum_mm"]),
                 vector(s["center_mm"]),numeric(s["rotation_z_deg"],360),s["selection"],s["view"],inspection)


def decode(data,reader,cancel,*,inspection=None,active=None):
    try:
        require(0<len(data)<=LIMIT)
        doc=json.loads(data.decode("utf-8"),object_pairs_hook=_unique,
                       parse_constant=lambda _: require(False))
        require(type(doc) is dict and set(doc)=={"payload","sha256"})
        p=doc["payload"]
        require(type(p) is dict and set(p)=={"schema","primary","fixture","setup"}
                and p["schema"]==(SCHEMA if inspection is None else "qcam.review-setup/1"))
        require(digest(_json(p))==doc["sha256"],"Project checksum mismatch.")
        _check_settings(p["setup"],inspection)
        primary=_restore(p["primary"],reader,cancel,active=active)
        other=_restore(p["fixture"],reader,cancel) if p["fixture"] is not None else None
        return restore_settings(primary,other,p["setup"],inspection)
    except SetupError:
        raise
    except (ValueError,KeyError,TypeError,RecursionError,OverflowError,UnicodeError):
        raise SetupError("Invalid setup file. The open project was retained.") from None


def load(path,reader,cancel,*,active=None):
    path=Path(path)
    if path.suffix.lower()==".qsetup":
        raw=read_bounded(path,LIMIT)
        project=decode(raw,reader,cancel,active=active)
        require(read_bounded(path,LIMIT)==raw,"Project changed during open.")
        return project,digest(raw)
    return new_project(import_step(path,reader,cancel,active=active)),None


def save(path,project,expected=None):
    """Save a new private file, or replace the exact project version previously opened."""
    path=Path(path)
    require(path.suffix.lower()==".qsetup", "Use the .qsetup extension.")
    return _write_snapshot(path,encode(project),expected,LIMIT)


def _install_private_record(source, destination):
    """Exclusive create without a second hard link on macOS and Windows."""
    if sys.platform == "darwin":
        # macOS <sys/stdio.h>. A crash after link() but before unlink() would
        # strand a two-link record which the single-owner reader must reject.
        import ctypes
        lib = ctypes.CDLL(None, use_errno=True)
        rename = lib.renamex_np
        rename.argtypes = ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint
        rename.restype = ctypes.c_int
        RENAME_EXCL = 0x00000004
        if rename(os.fsencode(source), os.fsencode(destination), RENAME_EXCL):
            error = ctypes.get_errno()
            raise OSError(error, os.strerror(error))
    elif os.name == "nt":
        os.rename(source, destination)  # Windows refuses existing destinations.
    else:
        os.link(source, destination)


def _write_snapshot(path,raw,expected,limit,reserve_input=None,private_record=False,*,return_identity=False):
    """Publish atomically. For a new file the caller can request its staged identity."""
    if return_identity:
        require(expected is None and reserve_input is None and not private_record)
    if reserve_input is not None:
        # No plaintext in an anonymous staging directory during a crash.
        # Only an exclusive, unreferenced input is allowed here. Review.json
        # continues to reference the last complete input until readback.
        require(expected is None and path.suffix==".qdraft" and 0<len(raw)<=limit)
        with path.open("xb") as stream:
            os.chmod(stream.fileno() if os.name=="posix" else path,0o600)
            empty=part._stamp(os.fstat(stream.fileno()))
            try:
                reserve_input(path,empty)
            except Exception:
                if part._stamp(path.lstat())==empty:
                    path.unlink()
                raise
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        return digest(raw)
    with tempfile.TemporaryDirectory(prefix=".qcam-save-",dir=path.parent) as directory:
        tmp=Path(directory)/"setup"
        with tmp.open("xb") as stream:
            os.chmod(tmp,0o600)
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
            if return_identity:
                # Link/unlink updates ctime. Device and inode survive publication.
                identity = part._stamp(os.fstat(stream.fileno()))[:2]
        if expected is None:
            require(read_bounded(tmp,limit)==raw, "The staged document changed before publication.")
            try:
                if private_record:
                    require(path.name in {"Cleanup.json", "Review.json"})
                    _install_private_record(tmp, path)
                else:
                    os.link(tmp,path)
            except FileExistsError:
                raise SetupError("A file with this name exists. Choose a new name.") from None
        else:
            require(digest(read_bounded(path,limit))==expected,
                    "Project changed on disk. Use Save As to keep your edits.")
            os.replace(tmp,path)
    return identity if return_identity else digest(raw)

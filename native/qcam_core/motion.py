"""Bind a virtual translation to the active part, library, fixture and spindle."""
from dataclasses import dataclass, replace
from hashlib import sha256
import json
import math
from pathlib import Path
import stat
import subprocess
from tempfile import TemporaryDirectory
import time

from . import fixture_check, part, setup_project, solid_overlap, spindle_archive
from qcam_geometry.holder import validate_segments

HTNC = "643509f1d7cf1586aef86280c003ba1c892ffc302355c1ed0710394095599c1d"
_WORKER = part._WORKER.with_name("motion_worker.py")
_PINS = {
    "step_engine.py":part._WORKER_SHA, "overlap_worker.py":solid_overlap._SHA,
    "holder.py":"218a57757783da9c5479662becee6d0f1c32826a10ef169758a470c729307ecf",
    "motion_worker.py":"3fd2e9b9b1b46774a123413d90ec444ef8ce4b5c919f8f3af86d84c4665e1601",
    "spindle_import.py":"629a59ec12ea7dfe3b9e1ed6eefb4b7612943ac9d5a70d0d803b7ae37dae5778",
    "sweep.py":"45ccde30fe510f9397b0860f2c34f695d2d4c51890ffc2e3cb132c93a948c442",
}


@dataclass(frozen=True)
class Spindle:
    name: str
    digest: str
    raw: bytes
    indices: tuple = ()
    axis: str = ""
    datum: tuple = ()
    archive: str = ""
    member: str = ""

    def bind(self, ids, axis, datum):
        if (not isinstance(ids,(tuple,list)) or not 1<=len(ids)<=16
                or not all(type(i) is int and 1<=i<=128 for i in ids) or len(set(ids))!=len(ids)
                or axis not in ("+X","-X","+Y","-Y","+Z","-Z")
                or not isinstance(datum,(tuple,list)) or len(datum)!=3
                or not all(_number(x) and abs(x)<=100000 for x in datum)):
            raise ValueError("Check the selected solids, axis and datum.")
        return replace(self,indices=tuple(ids),axis=axis,datum=tuple(map(float,datum)))

    @property
    def group(self):
        if not self.indices:
            return None
        return dict(indices=self.indices,axis=self.axis,datum=self.datum)


def archive_bytes(path):
    if Path(path).suffix.lower()!=".zip":
        raise ValueError("Choose a ZIP archive.")
    return setup_project.read_bounded(Path(path),spindle_archive.MAX_ARCHIVE)


def members(path):
    return spindle_archive.entries(archive_bytes(path))


def from_archive(raw,member):
    step = spindle_archive.read_member(raw,member)
    return Spindle(Path(member).name,sha256(step).hexdigest(),step,
                   archive=sha256(raw).hexdigest(),member=member)


def read_spindle(path,member=None):
    path = Path(path)
    if path.suffix.lower()==".zip":
        raw = archive_bytes(path)
        if member is None:
            choices = spindle_archive.entries(raw)
            if len(choices)!=1:
                raise ValueError("Choose one STEP member from the archive.")
            member = choices[0]
        return from_archive(raw,member)
    if member is not None or path.suffix.lower() not in (".step",".stp") or not path.name.isprintable():
        raise ValueError("Choose a spindle STEP or ZIP.")
    data = setup_project.read_bounded(path,part._MAX_INPUT)
    return Spindle(path.name,sha256(data).hexdigest(),data)


def inspect_spindle(spindle,python,cancel):
    raw = json.dumps(dict(schema="qcam.spindle/1",pins=_PINS,spindle=spindle.digest),
                     sort_keys=True,separators=(",",":")).encode()
    response = assess(raw,None,None,spindle,python,cancel)
    if "error" in response:
        raise ValueError(response["error"])
    return response["records"]


def query(primary, fixture, placement, study, index, spindle, axis, offset):
    if (study.source_key != primary.key or study.geometry != primary.index.geometry_digest
            or type(index) is not int or not 0 <= index < len(study.choices)):
        raise ValueError("No opening with an assigned cutter.")
    choice = study.choices[index]
    cutter = choice.disk
    if not cutter or cutter.reason:
        raise ValueError("This opening has no assigned cutter.")
    if not cutter.segments or cutter.holder_issue:
        raise ValueError(cutter.holder_issue or "The assigned cutter has no holder.")
    from .tool_evidence import checked_full_selection, validate_preview
    checked_full_selection(choice, study.library.rows)
    validate_preview(choice, study.library.rows)
    validate_segments(cutter.segments)
    if (axis not in ("X","Z") or len(offset)!=2 or
            not all(type(x) in (float,int) and abs(x)<=100000 for x in offset)):
        raise ValueError("Check the virtual offsets.")
    doc = json.loads(fixture_check.query(primary,fixture,placement))
    doc.update(schema="qcam.translation/1", pins=_PINS, axis=axis, offset=offset,
               library=study.library.sha256, feature=choice.hole.key, tool=cutter.guid,
               segments=cutter.segments, spindle=spindle.digest if spindle else None,
               group=spindle.group if spindle else None,
               container=spindle.archive if spindle else "",
               member=spindle.member if spindle else "")
    return json.dumps(doc,allow_nan=False,sort_keys=True,separators=(",",":")).encode()


def _number(v):
    return type(v) in (int,float) and math.isfinite(v)


def _point(x):
    return type(x) is list and len(x)==3 and all(_number(v) and abs(v)<1e8 for v in x)


def _mesh(mesh):
    if not isinstance(mesh,dict) or set(mesh)!={"vertices","triangles"}:
        return False
    v,t = mesh["vertices"],mesh["triangles"]
    return (type(v) is list and type(t) is list and 9<=len(v)<=270000 and 3<=len(t)<=180000
            and not (len(v)%3 or len(t)%3) and all(_number(x) and abs(x)<1e8 for x in v)
            and all(type(i) is int and 0<=i<len(v)//3 for i in t))


def _validate(r, count):
    kind = r["status"]
    if (kind not in ("overlap","separated","uncertain","unassessed")
            or type(r["evaluations"]) is not int or not 0<=r["evaluations"]<=count*65
            or type(r["component"]) is not int or not 1<=r["component"]<=count):
        return False
    gap,volume,bound = r["gap"],r["volume"],r["lower_bound"]
    points,band,fraction = r["points"],r["band_mm"],r["fraction"]
    if kind=="unassessed":
        return all(v is None for v in (gap,volume,bound,fraction,points)) and r["common"]=={}
    if not (_number(fraction) and 0<=fraction<=1 and _number(gap) and gap>=0
            and _number(band) and band>=1e-4 and r["evaluations"]>0):
        return False
    if kind=="overlap":
        return (gap==0 and _number(volume) and volume>1e-6 and bound is None and points is None
                and (r["common"]=={} or _mesh(r["common"])))
    if volume is not None or r["common"]!={}:
        return False
    if points is not None and not (type(points) is list and len(points)==2
            and all(map(_point,points)) and abs(math.dist(*points)-gap)<=band):
        return False
    if kind=="separated":
        return points is not None and _number(bound) and 0<bound<=gap and gap>band
    return bound is None


def _decode(path, ticket, doc):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_size>16*1024*1024:
        raise ValueError
    data = json.loads(path.read_bytes(),object_pairs_hook=part._object,
                      parse_float=part._finite,parse_constant=part._finite)
    if data["request_id"]!=ticket:
        raise ValueError
    if doc["schema"]=="qcam.spindle/1":
        records = data["records"]
        if not isinstance(records,list) or not 1<=len(records)<=128:
            raise ValueError
        for i,row in enumerate(records,1):
            b = row["bounds"]
            if (type(row["index"]) is not int or row["index"]!=i or len(b)!=6
                    or not _point(b[:3]) or not _point(b[3:])
                    or any(b[j]>=b[j+3] for j in range(3))
                    or not _number(row["volume"]) or row["volume"]<=0
                    or (row["mesh"]!={} and not _mesh(row["mesh"]))):
                raise ValueError
        return data
    if data["diameter"] is not None and (not doc["spindle"] or
            not _number(data["diameter"]) or data["diameter"]<=0):
        raise ValueError
    groups = {"holder":1}
    if doc["spindle"]:
        groups["spindle"] = (len(doc["group"]["indices"]) if doc.get("group") else
                             3 if doc["spindle"]==HTNC else 1)
    targets = {name+"-"+subject:n for name,n in groups.items() for subject in ("part","fixture")}
    a,b = data["start"],data["end"]
    axis = 0 if doc["axis"]=="X" else 2
    if (data["request_id"]!=ticket or not _point(a) or not _point(b)
            or not (a[0]<b[0] if axis==0 else a[2]>b[2])
            or any(a[i]!=b[i] for i in range(3) if i!=axis)
            or set(data["moving"])!=set(groups) or not all(map(_mesh,data["moving"].values()))
            or set(data["results"])!=set(targets)
            or not all(_validate(data["results"][k],n) for k,n in targets.items())):
        raise ValueError
    return data


def assess(raw, primary, fixture, spindle, python, cancel, timeout=60):
    """The response includes either bound evidence or a short, local failure reason."""
    ticket = sha256(raw).hexdigest()
    def failed(reason):
        return {"request_id":ticket,"error":reason}
    try:
        if cancel.is_set():
            return failed("Canceled")
        if not python or not Path(python).is_absolute() or len(raw)>16384:
            return failed("Reader unavailable.")
        doc = json.loads(raw,object_pairs_hook=part._object)
        if doc["pins"]!=_PINS or any(sha256(_WORKER.with_name(k).read_bytes()).hexdigest()!=v
                                     for k,v in _PINS.items()):
            return failed("Reader changed. Restore the verified source.")
        inspecting = doc["schema"]=="qcam.spindle/1"
        if not inspecting and doc["schema"]!="qcam.translation/1":
            return failed("Unknown request.")
        snapshots = {} if inspecting else {"primary":primary, "fixture":fixture}
        if spindle is not None:
            if not inspecting and (doc.get("group")!=json.loads(json.dumps(spindle.group))
                    or doc.get("container")!=spindle.archive or doc.get("member")!=spindle.member):
                return failed("Spindle selection changed.")
            snapshots["spindle"]=spindle.raw
        elif doc["spindle"] is not None:
            return failed("Spindle input missing.")
        with TemporaryDirectory(prefix="qcam-translation-") as folder:
            root = Path(folder)
            (root/"request.json").write_bytes(raw)
            for key,data in snapshots.items():
                prefix = "" if key=="spindle" else "step:"
                if (type(data) is not bytes or not 0<len(data)<=part._MAX_INPUT
                        or doc[key]!=prefix+sha256(data).hexdigest()):
                    return failed("Inputs changed. Reopen the original files.")
                (root/(key+".step")).write_bytes(data)
            with subprocess.Popen([str(python),"-IB",str(_WORKER)],cwd=root,
                                  stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL) as proc:
                try:
                    deadline = time.monotonic()+timeout
                    while proc.poll() is None:
                        if cancel.wait(.04):
                            return failed("Canceled")
                        if time.monotonic()>=deadline:
                            return failed("Time limit reached. Motion unassessed.")
                finally:
                    if proc.poll() is None:
                        proc.kill()
            if cancel.is_set():
                return failed("Canceled")
            if proc.returncode:
                if inspecting:
                    return failed("Choose a self-contained STEP with valid solids and a single root.")
                return failed("Cannot resolve the assembly. Check the STEP solids and holder.")
            return _decode(root/"result.json",ticket,doc)
    except (OSError,TypeError,KeyError,ValueError,AttributeError,OverflowError,RecursionError,
            subprocess.SubprocessError,part.PartError):
        return failed("Motion result unavailable.")

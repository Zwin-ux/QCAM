"""Private review transport. Call the geometry/plan validators before UI commit.

Only explicitly supplied bytes enter the folder. inspect_folder verifies integrity,
not authorship. STEP entries with value None require explicit relink by the user.
"""
import ctypes
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile

from .part_review import SAMPLE_KEY

SCHEMA = "qcam.review-folder/1"
BUILD = "N8-private.1"
MANIFEST = "manifest.json"
M = 1 << 20
LIMITS = {"plan":4*M, "assembly":M//4, "drawing":4*M, "asset":16*M}
TOTAL = 64*M


def _check(ok, message="Invalid review folder."):
    if not ok:
        raise ValueError(message)


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _digest(s):
    return isinstance(s, str) and re.fullmatch("[a-f0-9]{64}", s)


def _step(key):
    return isinstance(key, str) and key.startswith("step:") and _digest(key[5:])


def _pairs(pairs):
    obj = dict(pairs)
    _check(len(obj)==len(pairs), "Duplicate JSON field.")
    return obj


def _reject(value):
    raise ValueError("Invalid number.")


def _json(data):
    try:
        obj = json.loads(data.decode("utf-8"), object_pairs_hook=_pairs, parse_constant=_reject)
    except RecursionError:
        raise ValueError("Excessive nesting.") from None
    _check(type(obj) is dict)
    return obj


def _dump(obj):
    return json.dumps(obj, sort_keys=True, separators=(",",":"), allow_nan=False).encode()


def _path(path):
    p = Path(path)
    _check(".." not in p.parts and p.name, "Choose a local path without traversal.")
    # Trusted OS aliases on macOS are canonicalized before checking descendants.
    p = p.absolute()
    if sys.platform=="darwin" and p.parts[1] in ("var","tmp"):
        p = Path("/private").joinpath(*p.parts[1:])
    for entry in (*reversed(p.parents),p):
        _check(not entry.is_symlink() and not getattr(entry,"is_junction",lambda:False)(),
               "Links are not supported.")
    return p


def _read(p, limit):
    st = p.lstat()
    _check(stat.S_ISREG(st.st_mode) and st.st_nlink==1 and 0<st.st_size<=limit,
           "Expected a bounded, nonempty regular file.")
    fd = os.open(p, os.O_RDONLY | getattr(os,"O_NOFOLLOW",0) | getattr(os,"O_BINARY",0)
                 | getattr(os,"O_NONBLOCK",0))
    with os.fdopen(fd,"rb") as stream:
        _check(os.path.samestat(st,os.fstat(fd)))
        data = stream.read(limit+1)
        _check(len(data)==st.st_size and os.path.samestat(st,p.lstat()),"File changed.")
        return data


def read_step(path):
    p = _path(path)
    _check(p.suffix.lower() in (".stp",".step"),"Select a STEP file.")
    return _read(p,LIMITS["asset"])


def relink(key,path):
    _check(_step(key))
    data = read_step(path)
    _check(_sha(data)==key[5:],"STEP digest mismatch.")
    return data


def _normalize(items):
    result = dict(assembly=None, drawing=None, units=None, mappings=[], assets={})
    _check(type(items) is dict and "plan" in items and items.keys() <= result.keys()|{"plan"})
    result.update(items)
    assets = result["assets"]
    _check(type(assets) is dict and len(assets)<=17)
    for role in ("plan","assembly","drawing"):
        data = result[role]
        if role=="plan" or data is not None:
            _check(type(data) is bytes and 0<len(data)<=LIMITS[role],"Invalid "+role+" size.")
    plan = _json(result["plan"])
    library = plan.get("schema")=="qcam.library-review/1"
    review = plan.get("review") if library else plan
    _check(type(review) is dict and review.get("schema")=="qcam.part-review/1")
    _check(library or len(result["plan"])<=M//4)
    source = review.get("source_key")
    _check(source==SAMPLE_KEY or _step(source))
    _check(_digest(review.get("geometry_digest")))
    keys = set() if source==SAMPLE_KEY else {source}
    if result["assembly"] is not None:
        scene = _json(result["assembly"])
        _check(scene.get("schema")=="qcam.assembly-review/1"
               and scene.get("source_key")==source
               and scene.get("geometry_digest")==review["geometry_digest"]
               and scene.get("plan_sha256")==_sha(result["plan"]),"Assembly and plan differ.")
        refs = scene.get("assets")
        _check(type(refs) is dict and len(refs)<=16 and
               all(_step(k) and _digest(v) for k,v in refs.items()))
        keys.update(refs)
    _check(assets.keys()<=keys,"Unexpected STEP reference.")
    result["assets"] = {k:assets.get(k) for k in sorted(keys)}
    for k,data in result["assets"].items():
        if data is not None:
            _check(type(data) is bytes and 0<len(data)<=LIMITS["asset"] and _sha(data)==k[5:],
                   "STEP digest mismatch.")
    _check(result["units"] in (None,"mm","in") and
           (result["drawing"] is not None or result["units"] is None))
    snapshots = plan.get("libraries") if library else []
    _check(type(snapshots) is list and (not library or snapshots))
    libs = set()
    for entry in snapshots:
        _check(type(entry) is dict and _digest(entry.get("raw_sha256")))
        libs.add(entry["raw_sha256"])
    provenance = result["mappings"]
    _check(type(provenance) is list and len(provenance)<=128)
    seen = set()
    for record in provenance:
        _check(type(record) is dict and set(record)=={"source_sha256","mapping_sha256","library_sha256"}
               and all(_digest(v) for v in record.values()) and record["library_sha256"] in libs
               and _dump(record) not in seen,"Invalid inventory mapping provenance.")
        seen.add(_dump(record))
    return result,source,plan["schema"]


def _package(items):
    result,source,schema = _normalize(items)
    files,entries = {},[]
    def add(role,name,version,data,key=None):
        digest = key[5:] if key else _sha(data)
        if data is not None:
            files[name] = data
        entries.append(dict(role=role,name=name if data is not None else None,
                            schema=version,bytes=len(data) if data is not None else None,
                            sha256=digest))
    add("plan","plan.qlreview.json" if schema=="qcam.library-review/1" else "plan.qreview.json",
        schema,result["plan"])
    if result["assembly"] is not None:
        add("assembly","scene.qassembly.json","qcam.assembly-review/1",result["assembly"])
    if result["drawing"] is not None:
        add("drawing","reference.dxf","ascii-dxf/1",result["drawing"])
    for i,(key,data) in enumerate(result["assets"].items()):
        add("asset-%02d"%i,"asset-%02d.step"%i,"STEP",data,key)
    _check(sum(map(len,files.values()))<=TOTAL,"Folder exceeds 64 MiB.")
    files[MANIFEST] = _dump(dict(schema=SCHEMA,build=BUILD,source_key=source,
        mappings=result["mappings"],units=result["units"],entries=entries))
    return result,files


def inspect_folder(folder):
    root = _path(folder)
    _check(root.is_dir())
    doc = _json(_read(root/MANIFEST,M//8))
    entries = doc.get("entries")
    _check(type(entries) is list and 1<=len(entries)<=20)
    items = dict(assets={},units=doc.get("units"),mappings=doc.get("mappings"))
    names,roles,total = {MANIFEST},set(),0
    for row in entries:
        _check(type(row) is dict)
        role,name,n,digest = (row.get(k) for k in ("role","name","bytes","sha256"))
        _check(type(role) is str and role not in roles and _digest(digest),"Invalid or duplicate role.")
        roles.add(role)
        asset = re.fullmatch("asset-(0[0-9]|1[0-6])",role)
        allowed = {"plan":("plan.qreview.json","plan.qlreview.json"),
                   "drawing":("reference.dxf",),"assembly":("scene.qassembly.json",)}
        key = "step:"+digest
        if asset:
            _check(key not in items["assets"])
            if name is None:
                _check(n is None)
                items["assets"][key] = None
                continue
            allowed[role] = (role+".step",)
        _check(name in allowed.get(role,()) and name not in names,"Unexpected filename.")
        names.add(name)
        _check(type(n) is int and 0<n<=LIMITS["asset" if asset else role])
        total += n
        _check(total<=TOTAL)
        raw = _read(root/name,n)
        _check(len(raw)==n and _sha(raw)==digest,"Digest mismatch for "+role+".")
        if asset:
            items["assets"][key] = raw
        else:
            items[role] = raw
    for path in root.iterdir():
        _check(path.name in names,"Unexpected folder entry.")
    result,files = _package(items)
    _check(files[MANIFEST]==_dump(doc),"Manifest mismatch.")
    return result


def _publish(stage,dest):
    # Directory creation must be exclusive even if another writer wins the race.
    if os.name=="nt":
        os.rename(stage,dest)
        return
    libc = ctypes.CDLL(None,use_errno=True)
    a,b = os.fsencode(stage),os.fsencode(dest)
    if sys.platform=="darwin":
        rc = libc.renamex_np(a,b,4)  # RENAME_EXCL
    elif sys.platform.startswith("linux") and hasattr(libc,"renameat2"):
        rc = libc.renameat2(-100,a,-100,b,1)  # AT_FDCWD, RENAME_NOREPLACE
    else:
        raise OSError("Exclusive directory publication unavailable.")
    if rc:
        err = ctypes.get_errno()
        raise OSError(err,os.strerror(err))


def save_new(folder,items):
    dest = _path(folder)
    if dest.exists():
        raise FileExistsError("Select a new folder.")
    result,files = _package(items)
    stage = Path(tempfile.mkdtemp(prefix=".qcam-",dir=dest.parent))
    try:
        for name,data in files.items():
            with (stage/name).open("xb") as stream:
                stream.write(data)
        inspect_folder(stage)
        _publish(stage,dest)
    except BaseException:
        shutil.rmtree(stage,ignore_errors=True)
        raise
    return result

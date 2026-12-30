"""Read independent geometry observations without changing simulation coverage."""
from hashlib import sha256
import json
import math

from qcam_geometry import floors, staged

LIMIT = 2*1024*1024+256


def _unique(pairs):
    data = dict(pairs)
    if len(data)!=len(pairs):
        raise ValueError("Duplicate observation field.")
    return data


def _require(ok):
    if not ok:
        raise ValueError("Invalid or stale region evidence.")


def decode(data, digest, mesh):
    """Recheck source and face identities against the standard study mesh."""
    _require(type(data) is bytes and 0<len(data)<=LIMIT and "components" not in mesh)
    try:
        doc = json.loads(data.decode("ascii"),object_pairs_hook=_unique)
        _require(type(doc) is dict and doc.keys()=={"sha256","staged","floors"}
                 and doc["sha256"]==mesh["step_id"]==digest)
        faces = mesh["faces"]
        for key,validator in (("staged",staged.validate),("floors",floors.validate)):
            report = doc[key]
            if report is None:
                continue
            validator(report,digest)
            _require(report["face_count"]==len(faces))
        if doc["staged"]:
            for opening in doc["staged"]["openings"]:
                planes = [opening["entry_face"],opening["exit_face"]]
                if opening["shoulder_face"] is not None:
                    planes.append(opening["shoulder_face"])
                _require(all(faces[i]["kind"]=="Plane" for i in planes))
                axis = opening["axis"]
                _require(math.dist(faces[planes[0]]["normal"],axis)<1e-5
                         and math.dist(faces[planes[1]]["normal"],[-v for v in axis])<1e-5)
                for step in opening["stages"]:
                    face = faces[step["face"]]
                    _require(face["kind"].lower()==step["kind"])
                    if step["kind"]=="cylinder":
                        _require(abs(face["radius"]*2-step["start_diameter_mm"])<1e-5)
        if doc["floors"]:
            report = doc["floors"]
            _require(report["topology_receipt"]["upward"]==[
                i for i,f in enumerate(faces) if f["kind"]=="Plane"
                and f["normal"][2]>=math.sqrt(1-1e-10)])
            for floor in report["floors"]:
                plane = faces[floor["face"]]
                _require(abs(plane["bounds"][2]-floor["z_mm"])<1e-5)
                for island in floor["islands"]:
                    cap = faces[island["cap"]]
                    _require(abs(cap["bounds"][2]-floor["z_mm"]-island["height_mm"])<1e-5)
        return doc
    except (KeyError,IndexError,TypeError,ArithmeticError,RecursionError,AttributeError):
        raise ValueError("Unreadable geometry observations.") from None


def inspect(body):
    """Fresh report from an immutable in-memory receipt. Never load it from a project."""
    if body.regions is None:
        return None
    _require(body.key=="step:"+sha256(body.raw).hexdigest())
    return decode(body.regions,body.key[5:],body.mesh)

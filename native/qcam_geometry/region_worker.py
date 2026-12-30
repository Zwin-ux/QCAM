"""Extra observations in the isolated STEP process. Preserve the original display schema."""
import hashlib
import json
import math
import os
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from qcam_geometry import floors, staged, step_engine as engine


_PLANE_LIMIT = 512 * 1024


def _planes(topology, model, digest):
    faces = model["faces"]
    bounds = model["bounds"]
    origin = [(bounds[i] + bounds[i + 3]) * 0.5 for i in range(3)]
    planes = []
    for i, face in enumerate(topology.faces):
        record = faces[i]
        if topology.meta[i]["kind"] != record["kind"]:
            return None
        if record["kind"] != "Plane":
            continue
        surface = engine.BRepAdaptor_Surface(face)
        if surface.GetType() != engine.GeomAbs_Plane:
            return None
        plane = surface.Plane()
        sign = -1 if face.Orientation() == engine.TopAbs_REVERSED else 1
        normal = [sign * n for n in plane.Axis().Direction().Coord()]
        if normal != record["normal"]:
            return None
        point = plane.Location().Coord()
        offset = math.fsum(normal[j] * (point[j] - origin[j]) for j in range(3))
        planes.append(dict(face=i, normal=normal, point_mm=point, offset_mm=offset))
    mapped = json.dumps(faces, ensure_ascii=False, allow_nan=False, sort_keys=True,
                        separators=(",", ":")).encode("utf-8")
    receipt = dict(schema="qcam.planes/1", sha256=digest, face_count=len(faces),
                   faces_sha256=hashlib.sha256(mapped).hexdigest(), source_units=model["units"],
                   bounds_mm=bounds, origin_mm=origin, planes=planes)
    data = json.dumps(receipt, separators=(",", ":"), allow_nan=False).encode("ascii")
    return data if len(data) <= _PLANE_LIMIT else None


def _write_planes(path, data):
    # Publish only after the complete payload is closed, with exclusive creation.
    staging = path.with_name(".planes.tmp")
    stream = staging.open("xb")
    try:
        with stream:
            if stream.write(data) != len(data):
                return
        os.link(staging, path)
    finally:
        staging.unlink()


def observe(shape, model, digest, *, plane_observations=None):
    # Expensive cases must not crowd out the primary simulation or assembly reader.
    reports = {"sha256":digest, "staged":None, "floors":None}
    if len(model["faces"])>1200:
        return reports
    topology = engine.Topology(shape)
    if len(topology.faces)!=len(model["faces"]) or topology.edges.Extent()>16000:
        return reports
    for key,scanner in (("staged",staged),("floors",floors)):
        try:
            observation = scanner.inspect(topology,digest)
            if len(json.dumps(observation,separators=(",",":"),allow_nan=False))<=1024*1024:
                reports[key] = observation
        except (ValueError,RuntimeError,ArithmeticError,KeyError,TypeError,IndexError):
            # A partial traversal cannot stand for a complete geometric claim.
            continue
    if plane_observations is not None:
        try:
            evidence = _planes(topology, model, digest)
            if evidence is not None:
                plane_observations.append(evidence)
        except Exception:
            # The plane receipt is optional, independently of both region reports.
            pass
    return reports


def analyze(source):
    raw = engine.step_bytes(Path(source))
    digest = hashlib.sha256(raw).hexdigest()
    shape, unit = engine.read_solid(raw)
    result = dict(engine.describe(shape,unit),step_id=digest)
    plane_observations = []
    try:
        reports = observe(shape,result,digest,plane_observations=plane_observations)
    except Exception:
        reports = {"sha256":digest, "staged":None, "floors":None}
    with Path(source).with_name("regions.json").open("xb") as f:
        f.write(json.dumps(reports,separators=(",",":"),allow_nan=False).encode("ascii"))
    if plane_observations:
        try:
            _write_planes(Path(source).with_name("planes.json"), plane_observations[0])
        except OSError:
            pass
    return result


if __name__=="__main__":
    engine.main(*sys.argv[1:],reader=analyze)

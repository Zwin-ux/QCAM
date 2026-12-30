"""Session-only measurements of analytical STEP face supports, in model mm."""

from dataclasses import dataclass
from hashlib import sha256
import json
import math
from types import MappingProxyType

from . import part_review
from .setup_project import Body, SOURCES, STEP_LIMIT


_RECEIPT_LIMIT = 524288
_FACE_LIMIT = 1200
_ANGULAR_TOL = 1e-12
_LENGTH_TOL = 1e-6
_BOUNDS_TOL = 1e-5
_COINCIDENT_TOL = 1e-5
_INVALID = "Invalid or stale plane evidence. Reopen the model."
_UNAVAILABLE = "Analytical plane evidence is unavailable."
_CLOSED = "This plane measurement is closed."
_PICK = "Choose a plane from this measurement."
_UNSTABLE = "The plane measurement exceeds the numerical tolerance."

_FIELDS = {"schema", "sha256", "face_count", "faces_sha256", "source_units",
           "bounds_mm", "origin_mm", "planes"}
_PLANE_FIELDS = {"face", "normal", "point_mm", "offset_mm"}


@dataclass(frozen=True, slots=True)
class FaceRef:
    face: int
    normal: tuple[float, float, float]
    offset_mm: float


@dataclass(frozen=True, slots=True)
class Reading:
    a: FaceRef
    b: FaceRef
    kind: str
    spacing_mm: float | None
    plane_angle_deg: float
    normal_angle_deg: float


def _require(ok):
    if not ok:
        raise ValueError(_INVALID)


def _unique(pairs):
    obj = dict(pairs)
    _require(len(obj) == len(pairs))
    return obj


def _constant(_):
    raise ValueError(_INVALID)


def _number(value):
    _require(type(value) in (int, float) and math.isfinite(value))
    return float(value)


def _vector(values, count):
    _require(type(values) is list and len(values) == count)
    return tuple(_number(value) for value in values)


def _bounds(values):
    bounds = _vector(values, 6)
    _require(all(bounds[i] <= bounds[i + 3] for i in range(3)))
    return bounds


def _precision(values):
    _require(64 * max(map(math.ulp, values)) <= _LENGTH_TOL)


def _review_index(mesh, loaded, key):
    _require(type(loaded) is part_review.ReviewIndex and type(loaded.items) is MappingProxyType
             and type(loaded.source_key) is str and loaded.source_key == key
             and type(loaded.geometry_digest) is str)
    current = part_review.index_part(mesh, key)
    _require(current.geometry_digest == loaded.geometry_digest and current.items == loaded.items)
    for item in loaded.items.values():
        # Equality alone would accept a boolean or float in place of an integer ID.
        _require(type(item) is part_review.ReviewItem and type(item.label) is str
                 and type(item.face_ids) is tuple and all(type(i) is int for i in item.face_ids))
        for vector in (item.center_mm, item.bounds_mm):
            _require(vector is None or (type(vector) is tuple and all(type(x) is float for x in vector)))
    return current


def _plane(row, face_id, face, origin):
    _require(type(row) is dict and row.keys() == _PLANE_FIELDS
             and type(row["face"]) is int and row["face"] == face_id)
    normal = _vector(row["normal"], 3)
    _require(normal == _vector(face["normal"], 3) and abs(math.hypot(*normal) - 1) <= _ANGULAR_TOL)
    point = _vector(row["point_mm"], 3)
    offset = _number(row["offset_mm"])
    bounds = _bounds(face["bounds"])
    _precision((*point, offset, *bounds))

    recalculated = math.fsum(n * (p - o) for n, p, o in zip(normal, point, origin))
    _require(abs(recalculated - offset) <= 1e-10)
    projections = [(n * (bounds[i] - origin[i]), n * (bounds[i + 3] - origin[i]))
                   for i, n in enumerate(normal)]
    low = math.fsum(map(min, projections))
    high = math.fsum(map(max, projections))
    _require(low - _BOUNDS_TOL <= offset <= high + _BOUNDS_TOL)
    return FaceRef(face_id, normal, offset)


def _observations(body):
    if type(body) is Body and body.planes is None:
        raise ValueError(_UNAVAILABLE)
    try:
        _require(type(body) is Body and body.assembly_v2 is False)
        raw, mesh, loaded, receipt = body.raw, body.mesh, body.index, body.planes
        _require(type(raw) is bytes and 0 < len(raw) <= STEP_LIMIT
                 and type(mesh) is dict and "components" not in mesh
                 and type(receipt) is bytes and 0 < len(receipt) <= _RECEIPT_LIMIT)
        digest = sha256(raw).hexdigest()
        _require(type(mesh["step_id"]) is str and mesh["step_id"] == digest)
        faces = mesh["faces"]
        _require(type(faces) is list and 0 < len(faces) <= _FACE_LIMIT)
        current = _review_index(mesh, loaded, "step:" + digest)
        _require(type(body.plane_stamp) is str and
                 body.plane_stamp == sha256(current.geometry_digest.encode("ascii") + receipt).hexdigest())

        doc = json.loads(receipt.decode("ascii"), object_pairs_hook=_unique, parse_constant=_constant)
        _require(type(doc) is dict and doc.keys() == _FIELDS and doc["schema"] == "qcam.planes/1"
                 and doc["sha256"] == digest
                 and type(doc["face_count"]) is int and doc["face_count"] == len(faces))
        units = mesh["units"]
        _require(type(units) is str and units in SOURCES and doc["source_units"] == units)
        bounds = _bounds(doc["bounds_mm"])
        _require(bounds == _bounds(mesh["bounds"]))
        origin = _vector(doc["origin_mm"], 3)
        _precision((*bounds, *origin))
        _require(origin == tuple((bounds[i] + bounds[i + 3]) * 0.5 for i in range(3)))
        diagonal = math.dist(bounds[:3], bounds[3:])
        _require(math.isfinite(diagonal) and diagonal > 0)

        mapped = json.dumps(faces, ensure_ascii=False, allow_nan=False, sort_keys=True,
                            separators=(",", ":")).encode("utf-8")
        _require(doc["faces_sha256"] == sha256(mapped).hexdigest())
        ids = [i for i, face in enumerate(faces) if face["kind"] == "Plane"]
        rows = doc["planes"]
        _require(type(rows) is list and len(rows) == len(ids))
        refs = []
        for i, row in zip(ids, rows):
            _require(current.items[f"face:{i}"].face_ids == (i,))
            refs.append(_plane(row, i, faces[i], origin))
        return tuple(refs), diagonal
    except (ValueError, AttributeError, TypeError, KeyError, ArithmeticError, RecursionError):
        raise ValueError(_INVALID) from None


class Session:
    """Issue face references for the current, independently observed solid."""

    def __init__(self, body: Body):
        self._faces, self._diagonal = _observations(body)
        self._body = body
        self._identity = (body.raw, body.mesh, body.index, body.planes)
        self._stamp = body.plane_stamp
        self._issued = {ref.face: ref for ref in self._faces}
        self._closed = False

    @property
    def body(self) -> Body:
        """The single body bound to this session."""
        return self._body

    @property
    def faces(self):
        return self._faces

    def face(self, face_id):
        """Return an issued face by its zero-based mapped ID."""
        if self._closed:
            raise ValueError(_CLOSED)
        if type(face_id) is not int or face_id not in self._issued:
            raise ValueError(_PICK)
        return self._issued[face_id]

    def validate(self):
        """Revalidate the evidence for an explicit selection or measurement."""
        if self._closed:
            raise ValueError(_CLOSED)
        body = self._body
        current = (body.raw, body.mesh, body.index, body.planes)
        _require(all(saved is active for saved, active in zip(self._identity, current))
                 and body.plane_stamp == self._stamp)
        refs, diagonal = _observations(body)
        _require(refs == self._faces and diagonal == self._diagonal)

    def measure(self, a, b):
        """Measure angles and, for parallel supports, perpendicular spacing."""
        if self._closed:
            raise ValueError(_CLOSED)
        for ref in (a, b):
            if type(ref) is not FaceRef or self.face(ref.face) is not ref:
                raise ValueError(_PICK)
        if a is b:
            raise ValueError("Choose two different flat faces.")
        self.validate()

        x, y, z = a.normal
        u, v, w = b.normal
        sine = math.hypot(y * w - z * v, z * u - x * w, x * v - y * u)
        cosine = math.fsum((x * u, y * v, z * w))
        if sine <= _ANGULAR_TOL:
            if sine * self._diagonal > _LENGTH_TOL:
                raise ValueError(_UNSTABLE)
            spacing = abs((b.offset_mm if cosine >= 0 else -b.offset_mm) - a.offset_mm)
            if not math.isfinite(spacing):
                raise ValueError(_UNSTABLE)
            kind = "coincident" if spacing <= _COINCIDENT_TOL else "parallel"
            return Reading(a, b, kind, spacing, 0.0, 0.0 if cosine >= 0 else 180.0)

        plane_angle = math.degrees(math.atan2(sine, abs(cosine)))
        normal_angle = math.degrees(math.atan2(sine, cosine))
        if not (math.isfinite(plane_angle) and math.isfinite(normal_angle)):
            raise ValueError(_UNSTABLE)
        kind = "perpendicular" if abs(cosine) <= _ANGULAR_TOL else "oblique"
        return Reading(a, b, kind, None, plane_angle, normal_angle)

    def close(self):
        self._closed = True

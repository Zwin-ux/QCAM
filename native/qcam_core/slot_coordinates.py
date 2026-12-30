"""Temporary model-space coordinates for verified slots in one STEP solid."""

from dataclasses import dataclass
from hashlib import sha256
from math import hypot, isfinite

from . import obrounds, openings, part, part_review
from .setup_project import Body, STEP_LIMIT


_XYZ = tuple[float, float, float]
_SLOT_KINDS = ("Blind slot", "Through slot")
_BORE_KINDS = ("Through hole", "Blind hole")
_INVALID = "Slot coordinates require one verified STEP solid."
_STALE = "Slot coordinates changed. Reopen Hole table."
_PICK_SLOT = "Choose a slot from this table."
_PICK_DATUM = "Choose a datum from this table."
_EVIDENCE_ERRORS = (AttributeError, IndexError, KeyError, TypeError, ValueError,
                    ArithmeticError, RecursionError, part.PartError)


@dataclass(frozen=True, slots=True)
class Entry:
    opening: openings.Opening

    @property
    def key(self) -> str:
        return self.opening.key

    @property
    def kind(self) -> str:
        return self.opening.kind

    @property
    def faces(self) -> tuple[int, ...]:
        return self.opening.faces

    @property
    def center_mm(self) -> _XYZ:
        return self.opening.center

    @property
    def axis(self) -> _XYZ:
        return self.opening.axis

    @property
    def depth_mm(self) -> float:
        return self.opening.depth

    @property
    def width_mm(self) -> float | None:
        if type(self.opening) is openings.Recess:
            return self.opening.width
        if type(self.opening) is obrounds.Slot:
            return self.opening.diameter
        return None

    @property
    def length_mm(self) -> float | None:
        if type(self.opening) is openings.Recess:
            return self.opening.length
        if type(self.opening) is obrounds.Slot:
            return self.opening.span + self.opening.diameter
        return None


@dataclass(frozen=True, slots=True)
class Reading:
    entry: Entry
    datum: Entry | None
    delta_mm: _XYZ
    distance_mm: float | None


def _require(condition, message=_INVALID):
    if not condition:
        raise ValueError(message)


def _header(mesh):
    # The review digest covers the mesh and feature arrays. Bind the body-level
    # measurements and units as well.
    return mesh["units"], tuple(mesh["size"]), tuple(mesh["bounds"]), mesh["volume"]


def _verified_index(body):
    raw, mesh, index = body.raw, body.mesh, body.index
    _require(body.assembly_v2 is False and type(raw) is bytes and 0 < len(raw) <= STEP_LIMIT
             and type(mesh) is dict and "components" not in mesh)
    digest = sha256(raw).hexdigest()
    part._validate(mesh, digest)
    rebuilt = part_review.index_part(mesh, "step:" + digest)
    _require(part_review.same_index(index, rebuilt))
    return rebuilt


def _claim(body, entry, claimed, keys):
    row, faces = entry.opening, entry.faces
    mesh_faces = body.mesh["faces"]
    _require(type(faces) is tuple and faces and len(set(faces)) == len(faces)
             and all(type(i) is int and 0 <= i < len(mesh_faces) for i in faces)
             and claimed.isdisjoint(faces)
             and type(entry.key) is str and entry.key not in keys)
    for i in faces:
        _require(body.index.items[f"face:{i}"].face_ids == (i,)
                 and body.index.items[f"face:{i}"].bounds_mm == tuple(mesh_faces[i]["bounds"]))
    _require(type(row.center) is tuple and len(row.center) == 3
             and all(map(openings._number, row.center))
             and type(row.axis) is tuple and openings._unit(row.axis)
             and all(openings._number(x) and x > 0 for x in (row.depth, row.diameter)))
    if row.kind in _SLOT_KINDS:
        _require(openings._number(entry.length_mm) and entry.length_mm > entry.width_mm
                 and openings._unit(row.direction))
        walls = [mesh_faces[i] for i in faces]
        if row.kind == "Blind slot":
            floor, *walls = walls
            _require(floor["kind"] == "Plane" and openings._unit(floor.get("normal"))
                     and obrounds._dot(floor["normal"], row.axis) >= 1 - 1e-9)
        _require(sorted(face["kind"] for face in walls) == ["Cylinder", "Cylinder", "Plane", "Plane"])
        # A mouth plane can be shared by many entries. Only the two opposing
        # side walls belong to this slot, even when the face count matches.
        normals = [face.get("normal") for face in walls if face["kind"] == "Plane"]
        _require(all(openings._unit(normal) and abs(obrounds._dot(normal, row.axis)) <= 1e-8
                     for normal in normals) and obrounds._dot(*normals) <= -1 + 1e-9)
    claimed.update(faces)
    keys.add(entry.key)


def _scan(body):
    features = body.mesh["features"]
    indexed = openings.scan_openings(body)
    _require(len(indexed) == len(features))
    bores, slots = [], []
    claimed, keys = set(), set()
    for number, (row, feature) in enumerate(zip(indexed, features)):
        if row.reason or row.kind not in (*_BORE_KINDS, "Blind slot"):
            continue
        blind_slot = row.kind == "Blind slot"
        _require(type(row) is (openings.Recess if blind_slot else openings.Opening)
                 and row.key == f"feature:{number}")
        item = body.index.items[row.key]
        _require(feature["kind"] == ("Slot" if blind_slot else row.kind)
                 and row.faces == item.face_ids == tuple(feature["faces"])
                 and row.center == item.center_mm == tuple(feature["center"])
                 and row.axis == tuple(feature["axis"]) and row.depth == feature["depth"]
                 and row.diameter == feature["width" if blind_slot else "diameter"]
                 and (not blind_slot or row.length == feature["length"]))
        entry = Entry(row)
        _claim(body, entry, claimed, keys)
        (slots if blind_slot else bores).append(entry)

    indexed_faces = {i for feature in features for i in feature["faces"]}
    for row in obrounds.scan_slots(body):
        if row.reason or row.kind != "Through slot":
            continue
        _require(type(row) is obrounds.Slot and len(row.faces) == 4
                 and row.faces == tuple(sorted(row.faces))
                 and row.key == f"slot:{row.faces[0]}" and indexed_faces.isdisjoint(row.faces))
        entry = Entry(row)
        _claim(body, entry, claimed, keys)
        slots.append(entry)

    return tuple(slots), tuple(bores + slots)


def _read(entry, datum):
    reference = (0., 0., 0.) if datum is None else datum.center_mm
    delta = tuple(a - b for a, b in zip(entry.center_mm, reference))
    delta = tuple(value if value else 0. for value in delta)
    distance = None if datum is None else hypot(*delta)
    _require(all(map(isfinite, delta)) and (distance is None or isfinite(distance)),
             "The slot coordinates are outside the measurement range.")
    return Reading(entry, datum, delta, distance)


class Table:
    """Issue read-only slot rows and opening datums for the bound body."""

    def __init__(self, body: Body):
        _require(type(body) is Body)
        try:
            self._binding = body, body.raw, body.mesh, body.index, body.index.items
            index = _verified_index(body)
            self._source_key, self._geometry = index.source_key, index.geometry_digest
            self._header = _header(body.mesh)
            self._entries, self._datums = _scan(body)
            self._issued = {entry.key: entry for entry in self._datums}
            self._check_identity()
        except _EVIDENCE_ERRORS:
            raise ValueError(_INVALID) from None

    @property
    def body(self) -> Body:
        return self._binding[0]

    @property
    def entries(self) -> tuple[Entry, ...]:
        return self._entries

    @property
    def datums(self) -> tuple[Entry, ...]:
        return self._datums

    def _check_identity(self):
        body, raw, mesh, index, items = self._binding
        try:
            _require(body.raw is raw and body.mesh is mesh and body.index is index
                     and index.items is items and index.source_key == self._source_key
                     and index.geometry_digest == self._geometry and body.assembly_v2 is False,
                     _STALE)
        except AttributeError:
            raise ValueError(_STALE) from None

    def validate(self) -> None:
        """Recheck current source and geometry once for an explicit operation."""
        self._check_identity()
        try:
            current = _verified_index(self.body)
            _require(current.source_key == self._source_key and current.geometry_digest == self._geometry
                     and _header(self.body.mesh) == self._header, _STALE)
        except _EVIDENCE_ERRORS:
            raise ValueError(_STALE) from None

    def entry(self, key: str) -> Entry:
        """Look up an issued handle by exact key for selection."""
        self._check_identity()
        _require(type(key) is str and key in self._issued, "Choose an opening from this table.")
        return self._issued[key]

    def _check_datum(self, datum):
        if datum is not None:
            self._check_handle(datum, _PICK_DATUM)

    def _check_handle(self, entry, message):
        _require(type(entry) is Entry
                 and type(getattr(entry, "opening", None)) in (openings.Opening, openings.Recess, obrounds.Slot)
                 and type(entry.key) is str and self._issued.get(entry.key) is entry, message)

    def rows(self, datum: Entry | None = None) -> tuple[Reading, ...]:
        self._check_datum(datum)
        self.validate()
        return tuple(_read(entry, datum) for entry in self._entries)

    def measure(self, entry: Entry, datum: Entry | None = None) -> Reading:
        self._check_handle(entry, _PICK_SLOT)
        _require(entry.kind in _SLOT_KINDS, _PICK_SLOT)
        self._check_datum(datum)
        self.validate()
        return _read(entry, datum)

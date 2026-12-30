"""Session-only offsets from outward datum planes to verified opening entries."""

from dataclasses import dataclass
from hashlib import sha256
import math

from . import obrounds, openings, plane_measure, stepped_profiles
from .part import PartError


_XYZ = tuple[float, float, float]
_LENGTH_TOL = 1e-5
_DIRECTION_TOL = 1e-8
_INVALID = "Invalid opening evidence. Reopen the original STEP."
_STALE = "Opening references changed. Reopen Measure planes."
_CONFLICT = "Opening references have conflicting face ownership."
_PICK_DATUM = "Choose a datum plane from this measurement."
_PICK_ENTRY = "Choose an opening from this measurement."
_EMPTY = "No verified opening entries in this model."
_ORDINARY = {"Through hole", "Blind hole", "Blind slot"}
_WIDE = {"counterbore": "Counterbore", "countersink": "Countersink"}


@dataclass(frozen=True, slots=True)
class Entry:
    key: str
    kind: str
    faces: tuple[int, ...]
    center_mm: _XYZ
    axis: _XYZ
    size_mm: float
    length_mm: float | None


@dataclass(frozen=True, slots=True)
class Reading:
    datum: plane_measure.FaceRef
    entry: Entry
    signed_mm: float
    distance_mm: float


@dataclass(frozen=True, slots=True)
class PairedReading:
    first: Reading
    second: Reading


def _require(condition, message=_INVALID):
    if not condition:
        raise ValueError(message)


def _identities(body):
    return (body, body.raw, body.mesh, body.index, body.index.geometry_digest,
            body.planes, body.plane_stamp, body.regions)


def _mapped(body, ids):
    faces = body.mesh["faces"]
    _require(type(ids) is tuple and ids
             and all(type(i) is int and 0 <= i < len(faces) for i in ids)
             and len(ids) == len(set(ids)))
    for i in ids:
        mapped = body.index.items[f"face:{i}"]
        _require(mapped.face_ids == (i,) and mapped.bounds_mm == tuple(faces[i]["bounds"]))


def _entry(body, key, kind, faces, center, axis, size, length=None):
    _mapped(body, faces)
    _require(type(center) is tuple and len(center) == 3 and all(map(openings._number, center))
             and type(axis) is tuple and openings._unit(axis)
             and openings._number(size) and size > 0
             and (length is None or (openings._number(length) and length > size)))
    return Entry(key, kind, faces, tuple(map(float, center)), tuple(map(float, axis)),
                 float(size), None if length is None else float(length))


def _back(center, depth, axis):
    return tuple(p - depth * n for p, n in zip(center, axis))


def _check_pilot(body, opening, member):
    """Check the second stage from its exit rim back to the transition."""
    profile, stage = member
    first, pilot = profile.stages
    outward = tuple(-n for n in profile.axis)
    exit_center = _back(profile.entry_mm, profile.depth_mm, profile.axis)
    transition = _back(profile.entry_mm, first.depth_mm, profile.axis)
    _require(stage == 1 and opening.kind == "Through hole" and opening.faces == (pilot.face,)
             and pilot.kind == "cylinder" and body.mesh["faces"][pilot.face]["kind"] == "Cylinder"
             and abs(opening.diameter - pilot.start_diameter_mm) <= _LENGTH_TOL
             and abs(opening.diameter - pilot.end_diameter_mm) <= _LENGTH_TOL
             and abs(opening.depth - pilot.depth_mm) <= _LENGTH_TOL
             and math.dist(opening.center, exit_center) <= _LENGTH_TOL
             and math.dist(opening.axis, outward) <= _DIRECTION_TOL
             and math.dist(_back(opening.center, opening.depth, opening.axis), transition) <= _LENGTH_TOL,
             _CONFLICT)


def _scan(body):
    ordinary = openings.scan_openings(body)
    slots = obrounds.scan_slots(body)
    profiles = stepped_profiles.verified(body)
    features = body.mesh["features"]
    _require(len(ordinary) == len(features))
    feature_faces = {i for feature in features for i in feature["faces"]}
    wide_entries = []
    wide_faces = set()
    if profiles is not None:
        receipt = sha256(body.regions).hexdigest()
        for profile in profiles:
            _require(profile.source_key == body.key and profile.geometry == body.index.geometry_digest
                     and profile.receipt_sha256 == receipt)
            _mapped(body, (profile.entry_face, profile.exit_face))
            wide = _entry(body, profile.key, _WIDE[profile.kind], profile.faces,
                          profile.entry_mm, profile.axis, profile.stages[0].start_diameter_mm)
            _require(wide_faces.isdisjoint(wide.faces), _CONFLICT)
            wide_faces.update(wide.faces)
            wide_entries.append(wide)

    entries = []
    owned = set()
    for i, (opening, feature) in enumerate(zip(ordinary, features)):
        if opening.reason or opening.kind not in _ORDINARY:
            continue
        kind = "Blind slot" if feature["kind"] == "Slot" else feature["kind"]
        item = body.index.items[opening.key]
        slot = kind == "Blind slot"
        size = feature["width" if slot else "diameter"]
        length = feature["length"] if slot else None
        _require(opening.key == f"feature:{i}" and opening.kind == kind
                 and opening.faces == item.face_ids == tuple(feature["faces"])
                 and opening.center == item.center_mm == tuple(feature["center"])
                 and opening.axis == tuple(feature["axis"]) and opening.depth == feature["depth"]
                 and opening.diameter == size and (not slot or opening.length == length))
        _require(owned.isdisjoint(opening.faces), _CONFLICT)
        if not wide_faces.isdisjoint(opening.faces):
            member = stepped_profiles.member(profiles, opening.faces)
            _require(member is not None, _CONFLICT)
            _check_pilot(body, opening, member)
            kind = "Pilot hole"
        entries.append(_entry(body, opening.key, kind, opening.faces,
                              opening.center, opening.axis, size, length))
        owned.update(opening.faces)

    for slot in slots:
        if slot.reason or slot.kind != "Through slot":
            continue
        entry = _entry(body, slot.key, slot.kind, slot.faces, slot.center, slot.axis,
                       slot.diameter, slot.span + slot.diameter)
        _require(len(entry.faces) == 4 and entry.faces == tuple(sorted(entry.faces))
                 and entry.key == f"slot:{entry.faces[0]}")
        _require(feature_faces.isdisjoint(entry.faces) and owned.isdisjoint(entry.faces)
                 and wide_faces.isdisjoint(entry.faces), _CONFLICT)
        owned.update(entry.faces)
        # The verified through-slot midpoint averages opposite boundary corners
        # at the reference end. No new rim or reference side is inferred here.
        entries.append(entry)
    entries.extend(wide_entries)
    return tuple(entries), profiles is not None


class Table:
    """One live plane session and its temporary snapshot of verified entries."""

    def __init__(self, session: plane_measure.Session):
        _require(type(session) is plane_measure.Session, _PICK_DATUM)
        session.validate()
        self._session = session
        body = session.body
        self._identity = _identities(body)
        bounds = body.mesh["bounds"]
        self._origin = tuple((bounds[i] + bounds[i + 3]) * 0.5 for i in range(3))
        try:
            self._entries, self._compound_available = _scan(body)
        except (PartError, ArithmeticError, AttributeError, IndexError, KeyError,
                RecursionError, TypeError):
            raise ValueError(_INVALID) from None
        except ValueError as error:
            if str(error) in (_INVALID, _CONFLICT):
                raise
            raise ValueError(_INVALID) from None
        self._issued = {entry.key: entry for entry in self._entries}
        _require(len(self._entries) == len(self._issued), "Duplicate opening reference.")
        self._check_identity()

    @property
    def entries(self) -> tuple[Entry, ...]:
        return self._entries

    @property
    def compound_available(self) -> bool:
        """Whether this import supplied a verified stepped observation."""
        return self._compound_available

    @property
    def reason(self) -> str:
        return "" if self._entries else _EMPTY

    def _check_identity(self):
        try:
            active = _identities(self._session.body)
        except AttributeError:
            raise ValueError(_STALE) from None
        _require(all(a is b for a, b in zip(self._identity, active)), _STALE)

    def validate(self):
        """Revalidate the snapshot for an explicit action."""
        self._check_identity()
        self._session.validate()

    def entry(self, key: str) -> Entry:
        """Retrieve an already issued reference by its exact key."""
        self._check_identity()
        _require(type(key) is str and key in self._issued and self._session.faces, _PICK_ENTRY)
        # Check the session is still live without hashing the model for lookup.
        witness = self._session.faces[0]
        _require(self._session.face(witness.face) is witness, _STALE)
        return self._issued[key]

    def _datum(self, datum):
        _require(type(datum) is plane_measure.FaceRef and self._session.face(datum.face) is datum,
                 _PICK_DATUM)

    def _check_pair(self, first, second):
        self._check_identity()
        pair = self._session.measure(first, second)
        _require(pair.kind == "perpendicular", "Choose two perpendicular datum planes.")

    def _check_entry(self, entry):
        _require(type(entry) is Entry and type(entry.key) is str and self._issued.get(entry.key) is entry,
                 _PICK_ENTRY)

    def _project(self, datum, entry):
        signed = math.fsum(n * (p - o) for n, p, o in
                           zip(datum.normal, entry.center_mm, self._origin)) - datum.offset_mm
        _require(math.isfinite(signed), "The opening offset is not finite.")
        return Reading(datum, entry, signed, abs(signed))

    def rows(self, datum: plane_measure.FaceRef) -> tuple[Reading, ...]:
        self.validate()
        self._datum(datum)
        return tuple(self._project(datum, entry) for entry in self._entries)

    def measure(self, datum: plane_measure.FaceRef, entry: Entry) -> Reading:
        self.validate()
        self._datum(datum)
        self._check_entry(entry)
        return self._project(datum, entry)

    def paired_rows(self, first: plane_measure.FaceRef,
                    second: plane_measure.FaceRef) -> tuple[PairedReading, ...]:
        """Measure all issued entries from two perpendicular datum planes in order."""
        self._check_pair(first, second)
        return tuple(PairedReading(self._project(first, entry), self._project(second, entry))
                     for entry in self._entries)

    def measure_pair(self, first: plane_measure.FaceRef, second: plane_measure.FaceRef,
                     entry: Entry) -> PairedReading:
        """Measure one issued entry from two perpendicular datum planes in order."""
        self._check_pair(first, second)
        self._check_entry(entry)
        return PairedReading(self._project(first, entry), self._project(second, entry))

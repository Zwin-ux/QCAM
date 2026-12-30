"""Bind staged STEP observations to measured faces in the loaded part index."""
from dataclasses import asdict, dataclass
from hashlib import sha256
import math

from . import openings, part, part_review, regions
from .setup_project import Body, SOURCES

_EPS = 1e-5
_DIRECTION_EPS = 1e-8
_XYZ = tuple[float, float, float]


@dataclass(frozen=True, slots=True)
class Stage:
    face: int
    kind: str
    start_diameter_mm: float
    end_diameter_mm: float
    depth_mm: float


@dataclass(frozen=True, slots=True)
class Profile:
    source_key: str
    geometry: str
    receipt_sha256: str
    kind: str
    entry_mm: _XYZ
    axis: _XYZ
    entry_face: int
    exit_face: int
    shoulder_face: int | None
    stages: tuple[Stage, Stage]
    volume_mm3: float

    @property
    def faces(self) -> tuple[int, ...]:
        walls = tuple(stage.face for stage in self.stages)
        return walls if self.shoulder_face is None else (*walls, self.shoulder_face)

    @property
    def depth_mm(self) -> float:
        return sum(stage.depth_mm for stage in self.stages)

    @property
    def key(self) -> str:
        return f"profile:{self.stages[0].face}"

    @property
    def included_angle_deg(self) -> float | None:
        if self.kind != "countersink":
            return None
        first, pilot = self.stages
        return 2 * math.degrees(math.atan2(
            first.start_diameter_mm - pilot.start_diameter_mm, 2 * first.depth_mm))

    def target(self) -> dict:
        """Return a detached opening in the reader's shape."""
        return dict(kind=self.kind, entry_mm=list(self.entry_mm), axis=list(self.axis),
                    entry_face=self.entry_face, exit_face=self.exit_face,
                    shoulder_face=self.shoulder_face, stages=[asdict(stage) for stage in self.stages],
                    volume_mm3=self.volume_mm3)


@dataclass(frozen=True, slots=True)
class Datum:
    key: str
    source_key: str
    geometry: str
    receipt_sha256: str
    center: _XYZ


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _finite_xyz(value):
    try:
        return type(value) is tuple and len(value) == 3 and all(map(openings._number, value))
    except OverflowError:
        return False


def _circle_bounds(center, axis, radius):
    extent = tuple(radius * math.hypot(axis[(i+1) % 3], axis[(i+2) % 3]) for i in range(3))
    return tuple(p + sign*r for sign in (-1, 1) for p, r in zip(center, extent))


def _plane(mesh, face_id, radius, center, normal):
    face = mesh["faces"][face_id]
    reason = "The staged rim does not agree with its indexed plane."
    _require(face["kind"] == "Plane" and openings._unit(face["normal"])
             and math.dist(face["normal"], normal) <= _DIRECTION_EPS, reason)
    # Use a vertex of this face to locate the actual plane, including tilted faces.
    start = 3 * mesh["triangles"][face["start"]]
    vertex = mesh["vertices"][start : start + 3]
    offset = math.fsum((p - q) * n for p, q, n in zip(center, vertex, face["normal"]))
    _require(abs(offset) <= _EPS, reason)
    rim = _circle_bounds(center, normal, radius)
    return face, rim


def _mouth(mesh, face_id, indexed, center, axis, radius):
    _, rim = _plane(mesh, face_id, radius, center, axis)
    bounds = indexed.items[f"face:{face_id}"].bounds_mm
    _require(all(bounds[i] - _EPS <= rim[i] and rim[i+3] <= bounds[i+3] + _EPS
                 for i in range(3)), "The staged rim lies outside its indexed mouth.")


def _wall(mesh, indexed, stage, start, end, axis):
    face = mesh["faces"][stage.face]
    reason = "The staged dimensions do not agree with their indexed wall."
    r0, r1 = stage.start_diameter_mm / 2, stage.end_diameter_mm / 2
    first = _circle_bounds(start, axis, r0)
    last = _circle_bounds(end, axis, r1)
    bounds = tuple((min if i < 3 else max)(a, b) for i, (a, b) in enumerate(zip(first, last)))
    item = indexed.items[f"face:{stage.face}"]
    _require(face["kind"].lower() == stage.kind
             and math.dist(item.bounds_mm, bounds) <= _EPS
             and openings._area(face, math.pi * (r0 + r1) * math.hypot(stage.depth_mm, r0 - r1)), reason)
    if stage.kind == "cylinder":
        _require(abs(r0 - r1) <= _EPS and abs(face["radius"] - r0) <= _EPS
                 and abs(face["radius"] - r1) <= _EPS
                 and openings._parallel(face["axis"], axis), reason)


def _verify_geometry(mesh, indexed, profile):
    first, pilot = profile.stages
    entry, axis = profile.entry_mm, profile.axis
    _require(openings._unit(axis), "The staged outward axis must be a unit vector.")
    transition = tuple(p - n * first.depth_mm for p, n in zip(entry, axis))
    exit_center = tuple(p - n * pilot.depth_mm for p, n in zip(transition, axis))
    _wall(mesh, indexed, first, entry, transition, axis)
    _wall(mesh, indexed, pilot, transition, exit_center, axis)
    _mouth(mesh, profile.entry_face, indexed, entry, axis, first.start_diameter_mm / 2)
    _mouth(mesh, profile.exit_face, indexed, exit_center, tuple(-n for n in axis),
           pilot.end_diameter_mm / 2)
    if profile.shoulder_face is not None:
        outer, inner = first.end_diameter_mm / 2, pilot.start_diameter_mm / 2
        face, rim = _plane(mesh, profile.shoulder_face, outer, transition, axis)
        bounds = indexed.items[f"face:{profile.shoulder_face}"].bounds_mm
        _require(math.dist(bounds, rim) <= _EPS
                 and openings._area(face, math.pi * (outer**2 - inner**2)),
                 "The staged transition does not agree with its indexed shoulder.")


def _verify_ownership(mesh, report, profiles):
    reason = "A staged wall or shoulder has conflicting face ownership."
    owned = [face for profile in profiles for face in profile.faces]
    members = set(owned)
    _require(len(members) == len(owned), reason)
    conflicts = {face for profile in profiles for face in (profile.entry_face, profile.exit_face)}
    conflicts.update(face for row in report["staged"]["excluded"] for face in row["faces"])
    floors = report["floors"]
    if floors is not None:
        conflicts.update(row["face"] for row in floors["excluded"])
        for row in floors["floors"]:
            conflicts.add(row["face"])
            conflicts.update(island["cap"] for island in row["islands"])
    _require(members.isdisjoint(conflicts), reason)

    # An original single-wall row can describe a member independently. A
    # shared claim or a larger original feature cannot own the same wall.
    walls = {stage.face for profile in profiles for stage in profile.stages}
    claimed = set()
    for feature in mesh["features"]:
        faces = feature["faces"]
        if not members.isdisjoint(faces):
            _require(len(faces) == 1 and faces[0] in walls and faces[0] not in claimed
                     and feature["kind"] in ("Through hole", "Bore segment"), reason)
            claimed.add(faces[0])
        _require(all(members.isdisjoint(island["faces"]) for island in feature.get("islands", ())),
                 reason)


def verified(body: Body) -> tuple[Profile, ...] | None:
    """Return an atomic observation snapshot, or None if staged evidence is absent."""
    try:
        _require(isinstance(body, Body) and body.assembly_v2 is False and "components" not in body.mesh,
                 "Open one original STEP solid to verify stepped profiles.")
        _require(type(body.raw) is bytes and body.raw, "Reopen the original STEP to verify profiles.")
        digest = sha256(body.raw).hexdigest()
        source_key = "step:" + digest
        mesh = body.mesh
        _require(mesh["schema"] == "qcam.part/1" and mesh["units"] in SOURCES
                 and mesh["step_id"] == digest and body.key == source_key,
                 "Reopen the original STEP to verify its identity and units.")
        part._validate(mesh, digest)
        indexed = part_review.index_part(mesh, source_key)
        _require(indexed == body.index, "Reopen the STEP to refresh the stepped profile index.")
        report = regions.inspect(body)
        if report is None or report["staged"] is None:
            return None
        identity = (source_key, indexed.geometry_digest, sha256(body.regions).hexdigest())
        profiles = tuple(
            Profile(*identity, row["kind"], tuple(row["entry_mm"]), tuple(row["axis"]),
                    row["entry_face"], row["exit_face"], row["shoulder_face"],
                    tuple(Stage(**stage) for stage in row["stages"]), row["volume_mm3"])
            for row in report["staged"]["openings"]
        )
        _verify_ownership(mesh, report, profiles)
        for profile in profiles:
            _verify_geometry(mesh, indexed, profile)
        return profiles
    except (part.PartError, ArithmeticError, AttributeError, IndexError, KeyError, RecursionError, TypeError):
        raise ValueError("Invalid stepped profile evidence. Reopen the original STEP.") from None


def member(profiles: tuple[Profile, ...] | None, faces: tuple[int, ...]) -> tuple[Profile, int] | None:
    """Link one exact owned wall to its unique profile and local stage index."""
    if (not profiles or type(faces) is not tuple or len(faces) != 1
            or type(faces[0]) is not int or faces[0] < 0):
        return None
    face = faces[0]
    match = None
    for profile in profiles:
        if face in (profile.entry_face, profile.exit_face, profile.shoulder_face):
            return None
        for i, stage in enumerate(profile.stages):
            if stage.face == face:
                if match is not None:
                    return None
                match = (profile, i)
    return match


def datums(body: Body, profiles: tuple[Profile, ...] | None) -> tuple[Datum, ...]:
    """List temporary datums for the exact current observation snapshot."""
    current = verified(body)
    _require(profiles == current, "The stepped profile datum choices are stale.")
    if not current:
        return ()
    first = current[0]
    identity = (first.source_key, first.geometry, first.receipt_sha256)
    choices = [Datum(profile.key, *identity, profile.entry_mm) for profile in current]
    for row in openings.scan_openings(body):
        if row.reason or row.kind not in ("Through hole", "Blind hole"):
            continue
        item = body.index.items.get(row.key)
        _require(row.key.startswith("feature:") and item is not None
                 and item.face_ids == row.faces and item.center_mm == row.center
                 and _finite_xyz(row.center), "An indexed opening datum is inconsistent.")
        choices.append(Datum(row.key, *identity, row.center))
    _require(len({datum.key for datum in choices}) == len(choices), "Duplicate stepped profile datum.")
    return tuple(choices)


def coordinates(profile: Profile, datum: Datum | None = None) -> tuple[_XYZ, float | None]:
    """Measure in model axes, with Euclidean spacing for a selected datum."""
    _require(isinstance(profile, Profile) and _finite_xyz(profile.entry_mm),
             "The stepped entry has invalid coordinates.")
    if datum is None:
        return profile.entry_mm, None
    _require(isinstance(datum, Datum) and datum.source_key == profile.source_key
             and datum.geometry == profile.geometry and datum.receipt_sha256 == profile.receipt_sha256
             and _finite_xyz(datum.center), "The datum does not match this stepped profile.")
    delta = tuple(p - q for p, q in zip(profile.entry_mm, datum.center))
    _require(_finite_xyz(delta), "The stepped entry spacing is not finite.")
    spacing = math.hypot(*delta)
    _require(math.isfinite(spacing), "The stepped entry spacing is not finite.")
    return delta, spacing

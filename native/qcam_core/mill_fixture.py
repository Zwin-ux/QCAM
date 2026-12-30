"""Process-local review of the pinned public Carvera vise assembly."""

from dataclasses import dataclass
from hashlib import sha256
from itertools import combinations
import json
import math
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic
from typing import NamedTuple, Optional


_SCHEMA = "qcam.workholding/1"
_SIZE = 180272
_SOURCE_ID = "2be8baa4b30d28b9b3b195b1c50d7a2e7f692a3dc2ba36a42e0c1c20036d3390"
_PROOF_ID = "015c408dd4889778583bd71055319c8912ff354a61eac19a4c1b747488bb016b"
_SOURCE_UNIT = "centimetre"
_WORKER = Path(__file__).resolve().parents[1] / "qcam_geometry" / "fixture_reader.py"
_MAX_SECONDS = 60
_MAX_REQUEST = 4096
_MAX_REPLY = 12 * 1024 * 1024
_MAX_OFFSET = 100000
_MAX_WORLD = _MAX_OFFSET + 1000
_POSITION_EPS = 1e-6
_VOLUME_EPS = 1e-5
_ZERO = (0.0, 0.0, 0.0)
_TRANSLATION = (3, 7, 11)
_ROTATION = (0, 1, 2, 4, 5, 6, 8, 9, 10)
_HEX_ID = re.compile(r"[0-9a-f]{64}")


# The numbered spindle transfer and XDE paths of this digest, in source order.
_SET = (
    ((1, 1), 5, "straight_jaw", "jaw"),
    ((1, 2), 5, "straight_jaw", "jaw"),
    ((2,), 6, "fixed_jaw", "jaw"),
    ((3,), 7, "sliding_jaw", "jaw"),
    ((4,), 8, "thrust_block", "support"),
    ((5,), 9, "thrust_pad", "support"),
    ((6,), 10, "clamp_shank", "clamp"),
    ((6,), 10, "clamp_head", "clamp"),
)
_LAYOUT = (
    ((1,), 2, "bed_reference", "reference"),
    *(((side, *path), definition, kind, role)
      for side in (2, 3) for path, definition, kind, role in _SET),
)
_LEAVES = tuple(dict.fromkeys(path for path, *_ in _LAYOUT))
_LEAF_INDEX = tuple(_LEAVES.index(path) for path, *_ in _LAYOUT)
_DEFAULT_ROLES = tuple(next(role for path, _, _, role in _LAYOUT if path == leaf) for leaf in _LEAVES)
_ROLES = frozenset((*_DEFAULT_ROLES, "vise_base", "parallel", "excluded_region"))
_UNVERIFIED = ("vise_base", "parallel", "excluded_region", "stock", "physical_registration", "clamping")
_PAIR_NUMBERS = tuple(combinations(range(1, len(_LAYOUT) + 1), 2))


class _Solid(NamedTuple):
    number: int
    path: tuple
    definition: int
    transform: tuple
    bounds: tuple
    volume: float


class _Pair(NamedTuple):
    numbers: tuple
    kind: str
    band: float
    shared: Optional[float]
    gap: Optional[float]


@dataclass(frozen=True, repr=False, eq=False)
class _State:
    __slots__ = ("revision_id", "previous", "raw", "offsets", "roles", "contacts",
                 "source_solids", "solids", "pairs", "display")

    revision_id: str
    previous: Optional[str]
    raw: bytes
    offsets: tuple
    roles: tuple
    contacts: tuple
    source_solids: tuple
    solids: tuple
    pairs: tuple
    display: tuple


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _encode(value):
    return json.dumps(value, separators=(",", ":"), allow_nan=False).encode("ascii")


def _digest(value):
    return sha256(_encode(value)).hexdigest()


def _number(value, low, high):
    return type(value) in (int, float) and low <= value <= high


def _vector(value, length, limit):
    return (type(value) is tuple and len(value) == length
            and all(_number(component, -limit, limit) for component in value))


def _offset(value):
    _require(_vector(value, 3, _MAX_OFFSET), "Supply a finite, bounded XYZ tuple.")
    return tuple(float(component) if component else 0.0 for component in value)


def _path(value):
    return type(value) is tuple and all(type(index) is int and index > 0 for index in value)


def _leaf(path):
    _require(_path(path) and path in _LEAVES, "Choose an existing placed leaf.")
    return _LEAVES.index(path)


def _check_original(raw):
    _require(type(raw) is bytes and len(raw) == _SIZE and sha256(raw).hexdigest() == _SOURCE_ID,
             "Supply the exact original Carvera vise STEP as bytes.")


def _read_bounded(path, limit):
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    _require(0 < len(data) <= limit, "Invalid fixture evidence file size.")
    return data


def _close(left, right, tolerance):
    return len(left) == len(right) and all(abs(a - b) <= tolerance for a, b in zip(left, right))


def _is_rigid(transform):
    a, b, c = (transform[i:i + 3] for i in (0, 4, 8))
    rows = (a, b, c)
    orthogonal = all(abs(math.fsum(x * y for x, y in zip(left, right)) - (i == j)) <= 1e-10
                     for i, left in enumerate(rows) for j, right in enumerate(rows))
    cross = (b[1] * c[2] - b[2] * c[1], b[2] * c[0] - b[0] * c[2], b[0] * c[1] - b[1] * c[0])
    return orthogonal and abs(math.fsum(x * y for x, y in zip(a, cross)) - 1.0) <= 1e-10


def _check_solids(solids):
    _require(type(solids) is tuple and len(solids) == len(_LAYOUT),
             "The reader did not return the complete ordered fixture solids.")
    for number, (row, (path, definition, _, _)) in enumerate(zip(solids, _LAYOUT), 1):
        _require(type(row) is _Solid and type(row.number) is int and row.number == number
                 and _path(row.path) and row.path == path and type(row.definition) is int
                 and row.definition == definition, "Invalid placed solid membership.")
        _require(_vector(row.transform, 12, _MAX_WORLD) and _is_rigid(row.transform),
                 "Invalid fixture rotation or translation.")
        _require(_vector(row.bounds, 6, _MAX_WORLD), "Invalid solid bounds.")
        spans = tuple(high - low for low, high in zip(row.bounds[:3], row.bounds[3:]))
        _require(all(span > 0 for span in spans)
                 and _number(row.volume, 0, math.prod(spans) + _VOLUME_EPS)
                 and row.volume > 0, "Invalid solid volume or dimensions.")
    for left, right in zip(solids, solids[1:]):
        _require(left.path != right.path or left.transform == right.transform,
                 "Solids on the same leaf disagree on placement.")


def _check_placement(source, current, offsets):
    for original, placed, index in zip(source, current, _LEAF_INDEX):
        offset = offsets[index]
        expected_position = tuple(original.transform[column] + shift
                                  for column, shift in zip(_TRANSLATION, offset))
        actual_position = tuple(placed.transform[column] for column in _TRANSLATION)
        bounds = tuple(value + shift for value, shift in zip(original.bounds, offset * 2))
        _require(all(placed.transform[i] == original.transform[i] for i in _ROTATION)
                 and _close(actual_position, expected_position, _POSITION_EPS)
                 and _close(placed.bounds, bounds, _POSITION_EPS)
                 and abs(placed.volume - original.volume) <= _VOLUME_EPS,
                 "The reader did not preserve the translated source solid.")


def _check_pair_envelope(row, left, right):
    # Pad each bound by the accepted coordinate error. Use the resulting
    # envelopes only to reject contradictions in the B-rep measurement.
    spans = tuple(min(left.bounds[i + 3], right.bounds[i + 3])
                  - max(left.bounds[i], right.bounds[i]) + 2 * _POSITION_EPS
                  for i in range(3))
    if row.kind == "overlap":
        _require(all(span >= 0 for span in spans)
                 and row.shared <= math.prod(spans) + _VOLUME_EPS,
                 "Pair overlap contradicts current solid bounds.")
    else:
        lower_bound = math.hypot(*(max(0.0, -span) for span in spans))
        distance_limit = row.gap if row.kind == "separated" else row.band
        _require(distance_limit + _POSITION_EPS >= lower_bound,
                 "Pair distance contradicts current solid bounds.")


def _check_pairs(pairs, solids):
    _require(type(pairs) is tuple and len(pairs) == len(_PAIR_NUMBERS),
             "The reader did not return every ordered solid pair.")
    for row, numbers in zip(pairs, _PAIR_NUMBERS):
        _require(type(row) is _Pair and type(row.numbers) is tuple and len(row.numbers) == 2
                 and all(type(number) is int for number in row.numbers)
                 and row.numbers == numbers, "Invalid solid pair membership.")
        _require(_number(row.band, 0.0001, _MAX_WORLD), "Invalid modeling band.")
        left, right = (solids[number - 1] for number in numbers)
        if row.kind == "overlap":
            limit = min(left.volume, right.volume) * (1 + 1e-6)
            valid = _number(row.shared, 1e-6, limit) and row.shared > 1e-6 and row.gap is None
        elif row.kind == "separated":
            valid = _number(row.gap, row.band, 4 * _MAX_WORLD) and row.gap > row.band and row.shared is None
        else:
            valid = row.kind == "uncertain" and row.shared is None and row.gap is None
        _require(type(row.kind) is str and valid, "Invalid pair classification or measurement.")
        _check_pair_envelope(row, left, right)


def _contacts(value, roles):
    _require(type(value) is tuple and len(value) <= len(_PAIR_NUMBERS),
             "Supply a tuple of distinct solid number pairs.")
    seen = set()
    for pair in value:
        _require(type(pair) is tuple and len(pair) == 2
                 and all(type(n) is int and 1 <= n <= len(_LAYOUT) for n in pair),
                 "Supply exactly two valid solid numbers for each declared pair.")
        left, right = sorted(pair)
        _require(left != right and (left, right) not in seen, "Duplicate or self contact.")
        _require(all(roles[_LEAF_INDEX[n - 1]] != "excluded_region" for n in (left, right)),
                 "Excluded regions cannot have expected-contact declarations.")
        seen.add((left, right))
    return tuple(sorted(seen))


def _revision(previous, offsets, roles, contacts, source_solids, solids, pairs):
    return _digest([_SCHEMA, _SOURCE_ID, _PROOF_ID, previous, offsets, roles, contacts,
                    source_solids, solids, pairs])


def _new_state(raw, previous, offsets, roles, contacts, source_solids, solids, pairs, display):
    revision_id = _revision(previous, offsets, roles, contacts, source_solids, solids, pairs)
    return _State(revision_id, previous, raw, offsets, roles, contacts, source_solids, solids, pairs, display)


def _check_state(state, current_id):
    _require(type(state) is _State and type(current_id) is str and _HEX_ID.fullmatch(current_id),
             "Supply the fixture state and its current revision ID.")
    try:
        _require(state.revision_id == current_id, "Stale fixture revision.")
        _check_original(state.raw)
        _require(state.previous is None or type(state.previous) is str and _HEX_ID.fullmatch(state.previous),
                 "Invalid fixture revision predecessor.")
        _require(type(state.offsets) is tuple and len(state.offsets) == len(_LEAVES)
                 and all(_offset(offset) == offset for offset in state.offsets),
                 "Invalid fixture offsets.")
        _require(type(state.roles) is tuple and len(state.roles) == len(_LEAVES)
                 and all(type(role) is str and role in _ROLES for role in state.roles),
                 "Invalid fixture roles.")
        _require(_contacts(state.contacts, state.roles) == state.contacts, "Invalid fixture declarations.")
        _check_solids(state.source_solids)
        _check_solids(state.solids)
        _check_placement(state.source_solids, state.solids, state.offsets)
        _check_pairs(state.pairs, state.solids)
        _require(_revision(state.previous, state.offsets, state.roles, state.contacts,
                           state.source_solids, state.solids, state.pairs) == current_id,
                 "The fixture revision does not match its evidence.")
    except (AttributeError, TypeError, OverflowError, RecursionError):
        raise ValueError("Invalid fixture state evidence.") from None


def _array(value):
    _require(type(value) is list, "Invalid fixture reader array.")
    return tuple(value)


def _decode_solids(rows):
    return tuple(_Solid(number, _array(path), definition, _array(transform), _array(bounds), volume)
                 for number, path, definition, transform, bounds, volume in _array(rows))


class Mesh(NamedTuple):
    vertices: tuple
    triangles: tuple

    def data(self):
        return dict(vertices=self.vertices, triangles=self.triangles)


class Witness(NamedTuple):
    points: tuple
    common: Optional[Mesh]


def _display_volume(vertices, indices):
    # Translate to a vertex so a large placement does not dominate the sum.
    origin = vertices[:3]
    points = [(x-origin[0], y-origin[1], z-origin[2])
              for x,y,z in zip(*[iter(vertices)]*3)]
    terms = []
    for i,j,k in zip(*[iter(indices)]*3):
        _require(i != j and j != k and k != i, "Collapsed fixture triangle.")
        x,y,z = points[i]
        a,b,c = points[j]
        d,e,f = points[k]
        terms.append(x*(b*f-c*e) + y*(c*d-a*f) + z*(a*e-b*d))
    return math.fsum(terms)/6


def _mesh(data, bounds, entire, measured):
    _require(type(data) is dict and set(data) == {"vertices", "triangles"},
             "Missing fixture display geometry.")
    vertices = _array(data["vertices"])
    indices = _array(data["triangles"])
    _require(12 <= len(vertices) <= 135000 and len(vertices) % 3 == 0
             and _vector(vertices, len(vertices), _MAX_WORLD)
             and 12 <= len(indices) <= 90000 and len(indices) % 3 == 0
             and all(type(i) is int and 0 <= i < len(vertices)//3 for i in indices),
             "Invalid fixture display mesh.")
    # Display tessellation has finite chord error. B-rep values alone govern the report.
    for axis in range(3):
        lo, hi = min(vertices[axis::3]), max(vertices[axis::3])
        _require(bounds[axis] - .04 <= lo < hi <= bounds[axis+3] + .04,
                 "Fixture display exceeds its solid envelope.")
        if entire:
            _require(abs(lo - bounds[axis]) < .04 and abs(hi - bounds[axis+3]) < .04,
                     "Fixture display bounds disagree with the solid.")
    # Guard against a missing or reversed surface even when its vertex
    # envelope is plausible. Never substitute a tessellated volume for B-rep.
    _require(math.isclose(_display_volume(vertices, indices), measured, rel_tol=.05),
             "Fixture display volume disagrees with its solid.")
    return Mesh(vertices, indices)


def _display(reply, solids, pairs):
    bodies, details = _array(reply["bodies"]), _array(reply["witnesses"])
    _require(len(bodies) == len(solids) and len(details) == len(pairs),
             "Incomplete fixture display.")
    models = tuple(_mesh(body, solid.bounds, True, solid.volume) for body, solid in zip(bodies, solids))
    result = []
    for row, detail in zip(pairs, details):
        points, common = _array(detail)
        envelopes = tuple(solids[i-1].bounds for i in row.numbers)
        if row.kind == "overlap":
            _require(points is None, "Conflicting overlap witness.")
            bounds = tuple((max if i < 3 else min)(x, y)
                           for i, (x, y) in enumerate(zip(*envelopes)))
            result.append(Witness((), None if common is None else _mesh(common, bounds, False, row.shared)))
        elif points is not None:
            segment = tuple(_array(p) for p in _array(points))
            _require(common is None and len(segment) == 2 and all(
                _vector(p, 3, _MAX_WORLD) and all(b[i]-_POSITION_EPS <= v <= b[i+3]+_POSITION_EPS
                                                  for i, v in enumerate(p))
                for b, p in zip(envelopes, segment)), "Distance witness outside its solid.")
            gap = math.dist(*segment)
            _require(abs(gap-row.gap) < _POSITION_EPS if row.kind == "separated"
                     else gap <= row.band+_POSITION_EPS, "Distance witness disagrees with the report.")
            result.append(Witness(segment, None))
        else:
            _require(row.kind == "uncertain" and common is None, "Incomplete distance witness.")
            result.append(Witness((), None))
    return models, tuple(result)


def _decode_reply(data, request, offsets):
    reply = json.loads(data)
    _require(data == _encode(reply) and type(reply) is dict
             and set(reply) == {"schema", "request_id", "sha256", "source_unit", "offsets",
                                "source_solids", "solids", "pairs", "bodies", "witnesses"}
             and reply["schema"] == _SCHEMA and reply["request_id"] == sha256(request).hexdigest()
             and reply["sha256"] == _SOURCE_ID and reply["source_unit"] == _SOURCE_UNIT
             and _encode(reply["offsets"]) == _encode(offsets),
             "The fixture reader reply does not match the request.")
    source = _decode_solids(reply["source_solids"])
    solids = _decode_solids(reply["solids"])
    pairs = tuple(_Pair(_array(numbers), kind, band, shared, gap)
                  for numbers, kind, band, shared, gap in _array(reply["pairs"]))
    _check_solids(source)
    _check_solids(solids)
    _check_placement(source, solids, offsets)
    _check_pairs(pairs, solids)
    return source, solids, pairs, _display(reply, solids, pairs)


def _check_cancel(cancel):
    _require(not cancel.is_set(), "Fixture assessment canceled.")


def _check_reader(reader, cancel):
    _require(isinstance(reader, Path) and reader.is_absolute(), "The configured STEP reader is required.")
    _require(isinstance(cancel, Event), "Supply a cancellation event.")
    _check_cancel(cancel)
    try:
        _require(reader.is_file() and os.access(reader, os.X_OK), "The configured STEP reader is required.")
    except OSError:
        raise ValueError("The configured STEP reader is unavailable.") from None


def _measure(raw, offsets, reader, cancel):
    request = _encode([_SCHEMA, _SOURCE_ID, offsets])
    _require(len(request) <= _MAX_REQUEST, "The fixture request exceeds its size limit.")
    deadline = monotonic() + _MAX_SECONDS
    try:
        with TemporaryDirectory(prefix="qcam-workholding-") as directory:
            root = Path(directory)
            for name, data in (("fixture.step", raw), ("request.json", request)):
                with (root / name).open("xb") as stream:
                    stream.write(data)
            _check_cancel(cancel)
            with subprocess.Popen([str(reader), "-IB", str(_WORKER)], cwd=root,
                                  stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL) as child:
                try:
                    while child.poll() is None:
                        remaining = deadline - monotonic()
                        _require(remaining > 0, "The fixture reader timed out.")
                        _check_cancel(cancel)
                        cancel.wait(min(remaining, 0.025))
                finally:
                    if child.poll() is None:
                        child.kill()
                _require(child.returncode == 0, "The reader could not verify fixture geometry.")
            _check_cancel(cancel)
            reply = _decode_reply(_read_bounded(root / "result.json", _MAX_REPLY), request, offsets)
        _check_cancel(cancel)
        _require(monotonic() <= deadline, "The fixture reader timed out.")
        return reply
    except (OSError, subprocess.SubprocessError, UnicodeError):
        raise ValueError("The pinned reader or public fixture evidence is unavailable.") from None
    except (AttributeError, KeyError, TypeError, OverflowError, RecursionError):
        raise ValueError("Invalid fixture reader evidence.") from None


def open_fixture(raw, reader, cancel):
    """Measure the exact original assembly in its source pose."""
    _check_original(raw)
    _check_reader(reader, cancel)
    offsets = (_ZERO,) * len(_LEAVES)
    source, solids, pairs, display = _measure(raw, offsets, reader, cancel)
    _require(source == solids, "The source pose and placed geometry disagree.")
    _check_cancel(cancel)
    return _new_state(raw, None, offsets, _DEFAULT_ROLES, (), source, solids, pairs, display)


def _without_incident(contacts, leaf):
    return tuple(pair for pair in contacts if all(_LEAF_INDEX[n - 1] != leaf for n in pair))


def place(state, current_id, path, offset_mm, reader, cancel):
    """Place the entire leaf at an absolute world translation from its source pose."""
    _check_state(state, current_id)
    leaf, offset = _leaf(path), _offset(offset_mm)
    _check_reader(reader, cancel)
    if offset == state.offsets[leaf]:
        return state
    offsets = state.offsets[:leaf] + (offset,) + state.offsets[leaf + 1:]
    source, solids, pairs, display = _measure(state.raw, offsets, reader, cancel)
    _require(source == state.source_solids, "The fixture source geometry changed.")
    _require(all(before == after for i, before, after in zip(_LEAF_INDEX, state.solids, solids)
                 if i != leaf), "An unrelated fixture solid changed.")
    _require(all(before == after for before, after in zip(state.pairs, pairs)
                 if all(_LEAF_INDEX[n - 1] != leaf for n in before.numbers)),
             "An unrelated fixture pair changed.")
    contacts = _without_incident(state.contacts, leaf)
    _check_cancel(cancel)
    return _new_state(state.raw, current_id, offsets, state.roles, contacts, source, solids, pairs, display)


def assign(state, current_id, path, role):
    """Assign an explicit review role to an existing leaf."""
    _check_state(state, current_id)
    leaf = _leaf(path)
    _require(type(role) is str and role in _ROLES, "Choose a supported review role.")
    if role == state.roles[leaf]:
        return state
    roles = state.roles[:leaf] + (role,) + state.roles[leaf + 1:]
    contacts = _without_incident(state.contacts, leaf)
    return _new_state(state.raw, current_id, state.offsets, roles, contacts,
                      state.source_solids, state.solids, state.pairs, state.display)


def declare(state, current_id, contacts):
    """Replace the exact occurrence-pair annotations for this revision."""
    _check_state(state, current_id)
    contacts = _contacts(contacts, state.roles)
    if contacts == state.contacts:
        return state
    return _new_state(state.raw, current_id, state.offsets, state.roles, contacts,
                      state.source_solids, state.solids, state.pairs, state.display)


def report(state, current_id):
    """Return a fresh static geometry and annotations report."""
    _check_state(state, current_id)
    solids = []
    for solid, (_, _, kind, _), leaf in zip(state.solids, _LAYOUT, _LEAF_INDEX):
        offset = state.offsets[leaf]
        placement_id = _digest([_SCHEMA, "placement", _SOURCE_ID, solid.path, solid.number,
                                offset, solid.transform])
        solids.append(dict(number=solid.number, path=list(solid.path), definition=solid.definition,
                           kind=kind, role=state.roles[leaf], offset_mm=list(offset),
                           transform=list(solid.transform), bounds_mm=list(solid.bounds),
                           volume_mm3=solid.volume, placement_id=placement_id))

    declared = set(state.contacts)
    pairs = []
    for row in state.pairs:
        left, right = (solids[number - 1] for number in row.numbers)
        expected = row.numbers in declared
        pair_id = _digest([_SCHEMA, "pair", left["placement_id"], right["placement_id"],
                           left["role"], right["role"], expected])
        pairs.append(dict(numbers=list(row.numbers), pair_id=pair_id, expected_touch=expected,
                          kind=row.kind, band_mm=row.band, shared_mm3=row.shared, gap_mm=row.gap))

    return dict(revision_id=state.revision_id, sha256=_SOURCE_ID, source_unit=_SOURCE_UNIT, units="mm",
                registered=False, unverified=list(_UNVERIFIED), solids=solids, pairs=pairs)

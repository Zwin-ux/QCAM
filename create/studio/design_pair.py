"""Self-contained comparisons between two manual designs. No external file references."""

from dataclasses import dataclass
from hashlib import sha256
import json
import math
import re
from typing import Optional

import design_plan
from studio import assembly_data, design_build, design_inspection

FORMAT = "qcam.design.comparison/1"
SIDES = ("before", "after")
FINISH = {"added": "blue", "removed": "amber"}
LIMIT = 2 * design_build.PLAN_LIMIT + 16384
# Up to eight seats, each with at most four bounded plane readings.
# Persisted comparisons retain their original, smaller limit and format.
REPLY_LIMIT = 512 * 1024
ERROR = "Couldn’t verify both designs and their material difference."
_CHANGED = "The saved comparison no longer matches both rebuilt designs."
_HASH = re.compile("[0-9a-f]{64}")


def _require(ok, message=ERROR):
    if not ok:
        raise ValueError(message)


def _keys(value, *names):
    _require(type(value) is dict and set(value) == set(names))


def _read(raw, limit):
    _require(type(raw) is bytes and 0 < len(raw) <= limit)
    try:
        return json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=design_plan._unique,
            parse_int=design_plan._parse_int,
            parse_constant=design_plan._constant,
        )
    except (ValueError, RecursionError, OverflowError):
        raise ValueError(ERROR) from None


def _encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")


def _hash(value):
    return sha256(value).hexdigest()


def _label(name):
    _require(
        type(name) is str
        and 0 < len(name) <= 180
        and name.isprintable()
        and name.strip() == name
        and name not in (".", "..")
        and not any(char in name for char in "/\\:"),
        "Use a part name with no paths or control characters.",
    )
    return name


def _digest(value):
    _require(type(value) is str and _HASH.fullmatch(value))
    return value


@dataclass(frozen=True)
class Snapshot:
    name: str
    plan: bytes
    step: Optional[str] = None

    def __post_init__(self):
        _label(self.name)
        _require(type(self.plan) is bytes and 0 < len(self.plan) <= design_build.PLAN_LIMIT)
        _require(design_plan.dumps(self.design()) == self.plan)
        if self.step is not None:
            _digest(self.step)

    def design(self):
        return design_plan.loads(self.plan.decode("utf-8"))


@dataclass(frozen=True)
class Pair:
    before: Snapshot
    after: Snapshot
    expected: Optional[bytes] = None

    def payload(self):
        """The private worker gets just the two validated designs."""
        return _encode({key: getattr(self, key).design() for key in SIDES})


def _number(v):
    _require(type(v) in (float, int) and abs(v) <= 1_000_000_001)
    return v


def _material(value, parts=None):
    _keys(value, *FINISH, "net_volume_mm3")
    for kind, side in (("added", "after"), ("removed", "before")):
        region = value[kind]
        _keys(region, "volume_mm3", "bounds_mm")
        amount = _number(region["volume_mm3"])
        box = region["bounds_mm"]
        if amount == 0:
            _require(box is None)
            continue
        design_build._stage(region)
        capacity = math.prod(hi - lo for lo, hi in zip(box, box[3:]))
        _require(amount <= capacity + max(1e-7, capacity * 1e-10))
        if parts:
            part = parts[side]["geometry"]
            envelope = part["bounds_mm"]
            _require(amount <= part["volume_mm3"] + max(1e-7, part["volume_mm3"] * 1e-10))
            _require(
                all(box[i] >= envelope[i] - 1e-7 and box[i + 3] <= envelope[i + 3] + 1e-7 for i in range(3))
            )
    net = _number(value["net_volume_mm3"])
    _require(net == math.fsum((value["added"]["volume_mm3"], -value["removed"]["volume_mm3"])))
    if parts:
        old, new = (parts[key]["geometry"]["volume_mm3"] for key in SIDES)
        _require(abs(math.fsum((new, -old, -net))) <= max(1e-7, max(old, new) * 1e-10))
    return value


def _match(value, expected):
    # The recorded numbers are evidence to reproduce, never an input to the geometry.
    for kind in FINISH:
        a, b = value[kind], expected[kind]
        _require((a["bounds_mm"] is None) == (b["bounds_mm"] is None), _CHANGED)
        if a["bounds_mm"] is not None:
            _require(math.dist(a["bounds_mm"], b["bounds_mm"]) <= 1e-7, _CHANGED)
            _require(math.isclose(a["volume_mm3"], b["volume_mm3"], rel_tol=1e-10, abs_tol=1e-12), _CHANGED)


def loads(raw):
    """Read untrusted, bounded JSON into immutable inputs. A rebuild must still succeed."""
    saved = _read(raw, LIMIT)
    _keys(saved, "format", "units", *SIDES, "material", "record_sha256")
    _require(saved["format"] == FORMAT and saved["units"] == "mm")
    entries = []
    for side in SIDES:
        entry = saved[side]
        _keys(entry, "name", "design", "design_sha256", "step_sha256")
        plan = design_plan.dumps(entry["design"])
        _require(_hash(plan) == entry["design_sha256"])
        entries.append(Snapshot(entry["name"], plan, _digest(entry["step_sha256"])))
    expected = _encode(_material(saved["material"]))
    digest = saved.pop("record_sha256")
    _require(digest == _hash(_encode(saved)))
    return Pair(*entries, expected)


def dumps(pair, report):
    """Capture both checked designs, with no paths, STEP payloads or generated meshes."""
    material = _material(report["material"], report)
    if pair.expected is not None:
        _match(material, _read(pair.expected, LIMIT))
    record = dict(format=FORMAT, units="mm", material=material)
    for side in SIDES:
        entry, receipt = getattr(pair, side), report[side]
        _require(receipt["plan"] == _hash(entry.plan))
        step = _digest(receipt["step"])
        _require(entry.step is None or step == entry.step, _CHANGED)
        record[side] = dict(
            name=entry.name, design=entry.design(), design_sha256=receipt["plan"], step_sha256=step
        )
    record["record_sha256"] = _hash(_encode(record))
    raw = _encode(record) + b"\n"
    _require(len(raw) <= LIMIT)
    return raw


def _fit_sections(report):
    """Retain the primary planes first. Never enlarge the worker reply budget."""
    remaining = REPLY_LIMIT - len(_encode(report))
    if remaining >= 0:
        return
    groups = report["inspection"]["sections"]
    for index in (3, 2, 1, 0):
        for group in reversed(groups):
            if index >= len(group):
                continue
            # Withhold an entire oversized comparison instead of dropping
            # spans or pretending either section is empty.
            saved = group[index]
            group[index] = dict.fromkeys(saved)
            remaining += len(_encode(saved)) - len(_encode(group[index]))
            if remaining >= 0:
                return
    _require(False)


def build(raw, folder):
    """Worker only. Render each difference directly from the checked solid cut."""
    import design_delta

    plans = _read(raw, LIMIT)
    _keys(plans, *SIDES)
    checked = [design_plan.validate(plans[key]) for key in SIDES]
    _require(not any(folder.iterdir()))
    inputs, report, models = [], {}, {}
    for side, plan in zip(SIDES, checked):
        sub = folder / side
        sub.mkdir(mode=0o700)
        models[side] = design_build.build_model(plan, sub)
        solid, receipt = models[side]
        identity = dict(plan_sha256=receipt["plan"], step_sha256=receipt["step"])
        inputs.append((solid, receipt["geometry"], identity))
        report[side] = receipt

    delta, shapes = design_delta.measure_verified(*inputs)
    material = {key: delta[key] for key in (*FINISH, "net_volume_mm3")}
    report["material"] = _material(material, report)
    report["meshes"] = {}
    for key, finish in FINISH.items():
        box = material[key]["bounds_mm"]
        digest = None
        if box is not None:
            mesh = design_build.mesh_bytes(shapes[key], finish)
            design_build.verify_mesh(mesh, box, finish)
            with (folder / (key + ".mesh")).open("xb") as f:
                f.write(mesh)
            digest = _hash(mesh)
        report["meshes"][key] = digest
    report["inspection"] = design_inspection.build(dict(zip(SIDES, checked)), models)
    _fit_sections(report)
    return report


def mesh_file(folder, report, key):
    """Read only the four fixed preview files and recheck their identities before display."""
    if key in SIDES:
        base, name, digest = folder / key, "part.mesh", report[key]["mesh"]
    else:
        _require(key in FINISH)
        base, name, digest = folder, key + ".mesh", _digest(report["meshes"][key])
    mesh = assembly_data._read(base, name, design_build.MESH_LIMIT)
    _require(_hash(mesh) == digest)
    return base / name, digest, mesh


def verify(raw, pair, folder):
    report = _read(raw, REPLY_LIMIT)
    _keys(report, *SIDES, "material", "meshes", "inspection")
    plans = {side: getattr(pair, side).design() for side in SIDES}
    for side in SIDES:
        design_build.verify(_encode(report[side]), plans[side], folder / side)
    dumps(pair, report)
    report["inspection"] = design_inspection.verify(report["inspection"], plans, report)
    _keys(report["meshes"], *FINISH)
    for key, finish in FINISH.items():
        box = report["material"][key]["bounds_mm"]
        if box is None:
            _require(report["meshes"][key] is None)
        else:
            _, _, mesh = mesh_file(folder, report, key)
            design_build.verify_mesh(mesh, box, finish)
    return report

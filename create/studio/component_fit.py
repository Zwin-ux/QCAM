"""Measure static common volumes for one editable solid in a bundled assembly."""

from importlib import import_module
import json
import math
from pathlib import Path
import sys

if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    sys.path[:0] = [str(root), str(root / "engine")]

import project
import schema

MAX_REQUEST = 8 * 1024
MAX_RESPONSE = 256 * 1024
OVERLAP_FLOOR_MM3 = 1e-6
_MAX_BODIES = 512
_DATUMS = {
    "robot": ("Base mounting face", -1),
    "inspection": ("Pan seating face", 1),
    "field": ("Inner plate face", -1),
    "orbital": ("Housing seating face", -1),
}
_REQUEST = "Send a bundled project and one component specification within 8 KiB."
_GEOMETRY = "Could not verify the solids and common volumes for this component fit."


class FitError(ValueError):
    """A path-free diagnostic for the local worker."""


def _require(condition, message=_GEOMETRY):
    if not condition:
        raise FitError(message)


def _reject_constant(_text):
    raise ValueError()


def decode(raw):
    """Decode one bounded JSON request without accepting paths or other arguments."""
    _require(type(raw) is bytes and 0 < len(raw) <= MAX_REQUEST, _REQUEST)
    try:
        request = json.loads(
            raw.decode("utf-8"), object_pairs_hook=schema._unique, parse_constant=_reject_constant
        )
    except (ValueError, RecursionError, OverflowError):
        raise FitError(_REQUEST) from None
    _require(type(request) is dict and set(request) == {"project", "spec"}, _REQUEST)
    name = request["project"]
    _require(type(name) is str and name in _DATUMS, "Choose a bundled project.")
    return name, schema.validate(request["spec"])


def _bounds(shape, *, conservative=False):
    from OCP.BRepBndLib import BRepBndLib
    from OCP.Bnd import Bnd_Box

    box = Bnd_Box()
    if conservative:
        BRepBndLib.Add_s(shape, box, False)
    else:
        BRepBndLib.AddOptimal_s(shape, box, False, False)
    _require(not box.IsVoid() and not box.IsOpen())
    bounds = box.Get()
    _require(all(map(math.isfinite, bounds)) and all(a < b for a, b in zip(bounds, bounds[3:])))
    return bounds


def _volume(solid):
    from OCP.BRepCheck import BRepCheck_NoError, BRepCheck_Shell
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    from OCP.TopAbs import TopAbs_SHELL
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    shells = TopExp_Explorer(solid, TopAbs_SHELL)
    _require(shells.More())
    while shells.More():
        shell = BRepCheck_Shell(TopoDS.Shell_s(shells.Current()))
        _require(shell.Closed() == BRepCheck_NoError)
        shells.Next()
    props = GProp_GProps()
    error = BRepGProp.VolumeProperties_s(solid, props, 1e-9, True, True)
    volume = props.Mass()
    _require(math.isfinite(error) and error >= 0 and math.isfinite(volume) and volume > 0)
    if error > 1e-5:
        # Nearly cancelling face integrals can inflate the relative error on
        # a trimmed, tilted cylinder. Require an independent Gauss-Kronrod pass
        # to meet the precision bound and agree on the actual enclosed mass.
        check = GProp_GProps()
        bound = BRepGProp.VolumePropertiesGK_s(solid, check, 1e-9, True, True, False, False, True)
        confirmed = check.Mass()
        _require(
            math.isfinite(bound)
            and 0 <= bound <= 1e-5
            and math.isfinite(confirmed)
            and confirmed > 0
            and math.isclose(volume, confirmed, rel_tol=1e-9, abs_tol=1e-9)
        )
        return confirmed
    return volume


def _measure(solid):
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.TopAbs import TopAbs_SOLID

    _require(not solid.IsNull() and solid.ShapeType() == TopAbs_SOLID and BRepCheck_Analyzer(solid).IsValid())
    return solid, _bounds(solid, conservative=True), _volume(solid)


def _could_touch(first, second):
    return all(max(first[i], second[i]) <= min(first[i + 3], second[i + 3]) for i in range(3))


def _common(first, second, capture=None):
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.TopAbs import TopAbs_SOLID
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopTools import TopTools_ListOfShape

    arguments, tools = TopTools_ListOfShape(), TopTools_ListOfShape()
    arguments.Append(first)
    tools.Append(second)
    operation = BRepAlgoAPI_Common()
    operation.SetArguments(arguments)
    operation.SetTools(tools)
    operation.SetRunParallel(False)
    operation.SetNonDestructive(True)
    operation.Build()
    _require(operation.IsDone())
    shape = operation.Shape()
    _require(not shape.IsNull() and BRepCheck_Analyzer(shape).IsValid())
    pieces = TopExp_Explorer(shape, TopAbs_SOLID)
    volumes = []
    while pieces.More():
        volumes.append(_volume(pieces.Current()))
        pieces.Next()
    amount = math.fsum(volumes)
    if capture is not None and amount > OVERLAP_FLOOR_MM3:
        capture.append(shape)
    return amount


def _pair(first, second, capture=None):
    solid, bounds, volume = first
    other, other_bounds, other_volume = second
    if not _could_touch(bounds, other_bounds):
        return 0.0, 0
    amount = _common(solid, other, capture)
    maximum = min(volume, other_volume)
    _require(
        math.isfinite(amount)
        and 0 <= amount
        and (amount <= maximum or math.isclose(amount, maximum, rel_tol=2e-6, abs_tol=OVERLAP_FLOOR_MM3))
    )
    return (amount if amount > OVERLAP_FLOOR_MM3 else 0.0), 1


def _status(before, after):
    if not before:
        return "new" if after else "clear"
    if not after:
        return "resolved"
    if abs(after - before) <= OVERLAP_FLOOR_MM3:
        return "unchanged"
    return "increased" if after > before else "reduced"


def _identity(index, body):
    return {"id": index, "solid_number": index + 1, "group": body.group, "name": body.name}


def _installed(body, original, candidate, face):
    """Keep the authored coordinate frame and one original cap in world space."""
    from OCP.gp import gp_Dir, gp_Pnt

    import exact
    from studio.assemblies.scene import Scene, transform

    old_half = original["thickness"] / 2
    exact._verify(Scene.move(body.shape, (0, 0, old_half)), original)
    label, sign = face
    cap_z = sign * old_half
    candidate_z = cap_z - candidate["thickness"] if sign > 0 else cap_z
    pose = transform(body.pos, body.rot)
    datum = {
        "label": label,
        "cap": "positive_local_z" if sign > 0 else "negative_local_z",
        "point_mm": gp_Pnt(0, 0, cap_z).Transformed(pose).Coord(),
        "normal": gp_Dir(0, 0, sign).Transformed(pose).Coord(),
    }
    baseline = _measure(body.located())
    if candidate == original:
        return baseline, baseline, datum, candidate_z
    solid = {"plate": exact._plate, "flange": exact._flange}[candidate["kind"]](candidate)
    exact._verify(solid, candidate)
    installed = Scene.move(Scene.move(solid, (0, 0, candidate_z)), body.pos, body.rot)
    return baseline, _measure(installed), datum, candidate_z


def study(name, target, source):
    """Return the numeric report with the exact solids used to draw it.

    The caller supplies a trusted, bundled definition. No user geometry,
    paths or code enter this routine. Capture the intersections in the same
    Boolean operation as the measurements, before tessellation.
    """
    from OCP.gp import gp_Pnt

    import exact
    from studio.assemblies.scene import Scene, transform

    with exact._step_session():
        scene = Scene()
        source.build(scene)
        _require(2 <= len(scene.bodies) <= _MAX_BODIES)
        editable = source.EDITABLE
        matches = [
            i
            for i, body in enumerate(scene.bodies)
            if (body.group, body.name) == (editable["group"], editable["name"])
        ]
        _require(len(matches) == 1)
        index = matches[0]
        selected = scene.bodies[index]
        original = schema.validate(editable["spec"])
        _require(
            original["kind"] in ("plate", "flange") and target["kind"] == original["kind"],
            "Keep the original component family for a fit comparison.",
        )
        before, after, datum, candidate_z = _installed(selected, original, target, _DATUMS[name])
        pose = transform(selected.pos, selected.rot)
        datum["candidate_model_origin_mm"] = gp_Pnt(0, 0, candidate_z).Transformed(pose).Coord()
        datum["rotation_xyz_deg"] = selected.rot
        intersections = {}
        neighbors = []
        tests = 0
        for i, body in enumerate(scene.bodies):
            if i == index:
                continue
            peer = _measure(body.located())
            matched = []
            old, old_test = _pair(before, peer, matched if after is before else None)
            new, new_test = (old, 0) if after is before else _pair(after, peer, matched)
            if matched:
                intersections[i] = matched[0]
            tests += old_test + new_test
            neighbors.append(
                {
                    **_identity(i, body),
                    "original_mm3": old,
                    "replacement_mm3": new,
                    "delta_mm3": new - old,
                    "status": _status(old, new),
                }
            )
        report = {
            "format": "qcam.component-fit/1",
            "project": name,
            "component": _identity(index, selected),
            "datum": datum,
            "original": {
                "spec": dict(original, units="mm"),
                "bounds_mm": _bounds(before[0]),
                "volume_mm3": before[2],
            },
            "replacement": {
                "spec": dict(target, units="mm"),
                "bounds_mm": _bounds(after[0]),
                "volume_mm3": after[2],
            },
            "overlap_floor_mm3": OVERLAP_FLOOR_MM3,
            "boolean_tests": tests,
            "neighbors": neighbors,
        }
        return report, scene, after[0], intersections


def compare(name, spec):
    """Compare original and candidate against the fixed bundled assembly solids."""
    _require(type(name) is str and name in _DATUMS, "Choose a bundled project.")
    target = schema.validate(spec)
    _require(project.has_step(), "Component fit requires the pinned local STEP kernel.")
    try:
        source = import_module("studio.assemblies." + name)
        return study(name, target, source)[0]
    except FitError:
        raise
    except Exception:
        raise FitError(_GEOMETRY) from None


def main():
    try:
        _require(len(sys.argv) == 1, _REQUEST)
        name, spec = decode(sys.stdin.buffer.read(MAX_REQUEST + 1))
        result = compare(name, spec)
        payload = json.dumps(result, ensure_ascii=True, allow_nan=False, separators=(",", ":"))
        _require(len(payload) <= MAX_RESPONSE, "The component fit report is too large.")
    except (FitError, schema.Invalid) as error:
        print(json.dumps({"error": str(error)}, ensure_ascii=True))
        return 1
    except Exception:
        print(json.dumps({"error": _GEOMETRY}))
        return 1
    print(payload)
    return 0


if __name__ == "__main__":
    sys.exit(main())

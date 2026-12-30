"""Read numbered STEP occurrences and align a chosen group in millimetres."""
from hashlib import sha256
import io
import math
import re

from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
from OCP.STEPConstruct import STEPConstruct_ExternRefs
from OCP.StepShape import StepShape_SolidModel
from OCP.TopAbs import TopAbs_COMPSOLID
from OCP.gp import gp_Trsf

if __package__:
    from . import step_engine as step
else:  # Isolated motion worker.
    import step_engine as step

MAX_SOLIDS = 128
MAX_SELECTED = 16


def _require(ok, message):
    if not ok:
        raise step.Rejected(message)


def _volume(shape):
    props = step.GProp_GProps()
    step.BRepGProp.VolumeProperties_s(shape, props, True, True, False)
    volume = props.Mass()
    _require(math.isfinite(volume) and volume > 0, "Expected a closed solid with positive volume.")
    return volume


def _occurrences(shape, depth=0):
    """Depth-first STEP transfer order. Iterator applies each parent placement."""
    _require(not shape.IsNull() and depth <= 12, "Empty or deeply nested STEP component.")
    if shape.ShapeType() == step.TopAbs_SOLID:
        yield shape
        return
    _require(shape.ShapeType() in (step.TopAbs_COMPOUND, TopAbs_COMPSOLID),
             "All components must be solids.")
    children = step.TopoDS_Iterator(shape)
    _require(children.More(), "Empty STEP component.")
    while children.More():
        yield from _occurrences(children.Value(), depth + 1)
        children.Next()


# Some STEP exporters omit descriptive labels on otherwise complete relations.
# OCP 7.7.2 flags these as failures. Never waive a missing reference, placement,
# geometric parameter, second error, or a diagnostic from a different entity.
_NAME_FIELDS = {
    "StepRepr_ItemDefinedTransformation": "name",
    "StepRepr_ShapeRepresentationRelationshipWithTransformation": "name",
    "StepRepr_ProductDefinitionShape": "property_definition.name",
}


def _missing_label(check):
    if check.NbFails() != 1 or not check.HasEntity():
        return False
    entity = check.Entity()
    field = _NAME_FIELDS.get(type(entity).__name__)
    return bool(field and check.CFail(1) == f"Parameter n0.1 ({field}) not a quoted String"
                and entity.Name() is None)


def _check_model(checks):
    checks.Start()
    while checks.More():
        check = checks.Value()
        if check.HasFailed():
            _require(_missing_label(check), "Invalid STEP records.")
        checks.Next()


def read_solids(raw, digest):
    """Return every solid occurrence in the original world frame, including repeats."""
    _require(type(raw) is bytes and 0 < len(raw) <= step.MAX_FILE and
             sha256(raw).hexdigest() == digest, "Check the STEP file size and identity.")
    _require(raw.lstrip().startswith(b"ISO-10303-21;") and raw.rstrip().endswith(b"END-ISO-10303-21;"),
             "Incomplete STEP file.")
    _require(not re.search(rb"\b(?:[A-Z0-9_]*(?:DOCUMENT|EXTERNAL)[A-Z0-9_]*\s*(?:\(|/\*)"
                           rb"|REFERENCE\s*(?:;|/\*))", raw.upper()),
             "External STEP references are unsupported.")

    reader = step.STEPControl_Reader()
    _require(reader.ReadStream("spindle.step", io.BytesIO(raw)) == step.IFSelect_RetDone,
             "Cannot read spindle STEP.")
    ws = reader.WS()
    refs = STEPConstruct_ExternRefs(ws)
    refs.LoadExternRefs()
    _require(not refs.NbExternRefs(), "External STEP references are unsupported.")
    _check_model(ws.ModelCheckList(False))
    lengths = step.Strings()
    reader.FileUnits(lengths, step.Strings(), step.Strings())
    units = {lengths.Value(i+1).ToCString().lower() for i in range(lengths.Length())}
    _require(len(units) == 1 and units <= {"millimetre", "millimeter", "inch", "metre", "centimetre"},
             "Unknown or mixed STEP length units.")
    reader.SetSystemLengthUnit(1.)
    _require(reader.NbRootsForTransfer() == 1 and reader.TransferRoots() == 1
             and reader.NbShapes() == 1, "Expected one complete embedded STEP root.")

    # One transferred root can still hide a failed or skipped body. Verify each
    # distinct source definition before numbering its placed occurrences.
    model = ws.Model()
    transfer = ws.TransferReader().TransientProcess()
    _require(transfer.CheckList(True).IsEmpty(True), "Incomplete STEP transfer.")
    declared = {s for s in (model.Value(i+1) for i in range(model.NbEntities()))
                if isinstance(s, StepShape_SolidModel)}
    mapped = {s for i in range(1, transfer.NbMapped()+1)
              if isinstance(s := transfer.Mapped(i), StepShape_SolidModel)
              and transfer.MapItem(i).HasResult()}
    _require(declared and declared == mapped, "STEP solid definitions did not transfer completely.")
    solids = []
    faces = 0
    for solid in _occurrences(reader.OneShape()):
        faces += step.objects(solid, step.TopAbs_FACE).Extent()
        _require(len(solids) < MAX_SOLIDS and faces <= 8000, "STEP exceeds the solid or face limit.")
        _require(step.BRepCheck_Analyzer(solid).IsValid(), "Invalid STEP solid.")
        _volume(solid)
        solids.append(solid)
    _require(len(solids) >= len(declared), "Missing STEP solid occurrence.")
    return solids


def describe_solids(solids):
    """Expose one-based occurrence numbers with bounds in mm and volumes in mm³."""
    result = []
    for i, solid in enumerate(solids, 1):
        bounds = list(step.box(solid))
        _require(all(math.isfinite(v) and abs(v) < 1e8 for v in bounds), "Invalid STEP bounds.")
        result.append(dict(index=i, bounds=bounds, volume=_volume(solid)))
    return result


def list_solids(raw, digest):
    return describe_solids(read_solids(raw, digest))


# Rows are signed, one-based input coordinates. The rotations preserve handedness.
_AXES = {"+X": (-3, 2, 1), "-X": (3, 2, -1), "+Y": (1, -3, 2),
         "-Y": (1, 3, -2), "+Z": (1, 2, 3), "-Z": (1, -2, -3)}


def _alignment(height, datum, axis):
    _require(type(axis) is str and axis in _AXES, "Choose a signed STEP axis.")
    _require(type(height) in (int, float) and 0 <= height <= 100000, "Invalid holder height.")
    _require(type(datum) in (list, tuple) and len(datum) == 3 and
             all(type(v) in (int, float) and -100000 <= v <= 100000 for v in datum),
             "Invalid spindle datum.")
    # p' = R (p - datum) + (0, 0, height). No per-solid centring or scaling.
    matrix = []
    for target, source in zip((0, 0, height), _AXES[axis]):
        row = [0, 0, 0]
        k = abs(source) - 1
        row[k] = 1 if source > 0 else -1
        matrix.extend((*row, target - row[k] * datum[k]))
    transform = gp_Trsf()
    transform.SetValues(*matrix)
    _require(not transform.IsNegative() and transform.ScaleFactor() == 1., "Invalid rigid transform.")
    return transform


def spindle_solids(raw, digest, height, indices, datum, axis):
    """Apply one rotation and translation to all selected source occurrences, in order."""
    _require(type(indices) in (list, tuple) and 1 <= len(indices) <= MAX_SELECTED
             and all(type(i) is int and 1 <= i <= MAX_SOLIDS for i in indices)
             and len(set(indices)) == len(indices), "Choose distinct numbered STEP solids.")
    transform = _alignment(height, datum, axis)
    solids = read_solids(raw, digest)
    _require(max(indices) <= len(solids), "Selected STEP solid is missing.")
    placed = []
    for i in indices:
        original = solids[i-1]
        shape = BRepBuilderAPI_Transform(original, transform, True).Shape()
        _require(not shape.IsNull() and shape.ShapeType() == step.TopAbs_SOLID
                 and step.BRepCheck_Analyzer(shape).IsValid()
                 and math.isclose(_volume(shape), _volume(original), rel_tol=1e-6, abs_tol=1e-6),
                 "Failed to align a selected STEP solid.")
        placed.append(shape)
    return placed

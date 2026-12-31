"""Build and verify exact STEP solids from validated millimetre dimensions."""

import math
import os
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from typing import Any, Iterator, NamedTuple, TypedDict

from OCP.Bnd import Bnd_Box
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepBuilderAPI import (
    BRepBuilderAPI_MakeEdge,
    BRepBuilderAPI_MakeFace,
    BRepBuilderAPI_MakePolygon,
    BRepBuilderAPI_MakeWire,
)
from OCP.BRepCheck import BRepCheck_Analyzer, BRepCheck_NoError, BRepCheck_Shell
from OCP.BRepGProp import BRepGProp
from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder, BRepPrimAPI_MakePrism
from OCP.GeomAbs import GeomAbs_Cylinder, GeomAbs_Plane
from OCP.gp import gp_Ax2, gp_Circ, gp_Dir, gp_Pln, gp_Pnt, gp_Vec
from OCP.GProp import GProp_GProps
from OCP.IFSelect import IFSelect_RetDone
from OCP.Interface import Interface_Static
from OCP.Message import Message
from OCP.STEPControl import (
    STEPControl_Controller,
    STEPControl_ManifoldSolidBrep,
    STEPControl_Reader,
    STEPControl_Writer,
)
from OCP.StepBasic import StepBasic_Product
from OCP.TCollection import TCollection_HAsciiString
from OCP.TopAbs import TopAbs_COMPOUND, TopAbs_FACE, TopAbs_REVERSED, TopAbs_SHELL, TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS, TopoDS_Edge, TopoDS_Iterator, TopoDS_Shape, TopoDS_Wire
from OCP.TopTools import TopTools_ListOfShape


class BuildResult(TypedDict):
    volume_mm3: float
    bounds_mm: list[float]
    solids: int


class _Plane(NamedTuple):
    axis: int
    outward: int
    coordinate: float


class _Cylinder(NamedTuple):
    # Model coordinate index along the axis, with the other two coordinates as its center.
    axis: int
    center: tuple[float, float]
    radius: float
    sweep: float = math.tau
    # A full cylinder has no required seam position.
    mid_direction: tuple[float, float] = (0.0, 0.0)


_CAD_LOCK = Lock()
_LINEAR_TOL_MM = 1e-7
_ANGULAR_TOL = 1e-7
_SURFACE_MISMATCH = "The STEP analytic surfaces do not match the requested dimensions"
_STEP_HEADER = (
    b"ISO-10303-21;\nHEADER;\n"
    b"FILE_DESCRIPTION(('Create model'),'2;1');\n"
    b"FILE_NAME('model.step','2000-01-01T00:00:00',(''),(''),"
    b"'Open CASCADE 7.7.2','Create','');\n"
    b"FILE_SCHEMA(('AUTOMOTIVE_DESIGN { 1 0 10303 214 1 1 1 1 }'));\n"
    b"ENDSEC;\nDATA;\n"
)


def _line(start: tuple[float, float], end: tuple[float, float]) -> TopoDS_Edge:
    return BRepBuilderAPI_MakeEdge(gp_Pnt(*start, 0), gp_Pnt(*end, 0)).Edge()


def _xy_circle(x: float, y: float, radius: float) -> gp_Circ:
    return gp_Circ(gp_Ax2(gp_Pnt(x, y, 0), gp_Dir(0, 0, 1), gp_Dir(1, 0, 0)), radius)


def _arc(x: float, y: float, radius: float, start: float, end: float) -> TopoDS_Edge:
    return BRepBuilderAPI_MakeEdge(_xy_circle(x, y, radius), math.radians(start), math.radians(end)).Edge()


def _wire(*edges: TopoDS_Edge) -> TopoDS_Wire:
    wire = BRepBuilderAPI_MakeWire()
    for edge in edges:
        wire.Add(edge)
    return wire.Wire()


def _polygon(points: list[gp_Pnt]) -> TopoDS_Wire:
    polygon = BRepBuilderAPI_MakePolygon()
    for point in points:
        polygon.Add(point)
    polygon.Close()
    return polygon.Wire()


def _circle_wire(x: float, y: float, radius: float) -> TopoDS_Wire:
    return _wire(BRepBuilderAPI_MakeEdge(_xy_circle(x, y, radius)).Edge())


def _plate_outline(x: float, y: float, r: float) -> TopoDS_Wire:
    if not r:
        return _polygon([gp_Pnt(a, b, 0) for a, b in [(-x, -y), (x, -y), (x, y), (-x, y)]])

    cx, cy = x - r, y - r
    return _wire(
        _line((-cx, -y), (cx, -y)),
        _arc(cx, -cy, r, -90, 0),
        _line((x, -cy), (x, cy)),
        _arc(cx, cy, r, 0, 90),
        _line((cx, y), (-cx, y)),
        _arc(-cx, cy, r, 90, 180),
        _line((-x, cy), (-x, -cy)),
        _arc(-cx, -cy, r, 180, 270),
    )


def _capsule(length: float, width: float) -> TopoDS_Wire:
    x = (length - width) / 2
    r = width / 2
    return _wire(
        _line((-x, -r), (x, -r)),
        _arc(x, 0, r, -90, 90),
        _line((x, r), (-x, r)),
        _arc(-x, 0, r, 90, 270),
    )


def _xy_prism(outline: TopoDS_Wire, holes: list[TopoDS_Wire], thickness: float) -> TopoDS_Shape:
    plane = gp_Pln(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1))
    face = BRepBuilderAPI_MakeFace(plane, outline)
    for hole in holes:
        face.Add(TopoDS.Wire_s(hole.Reversed()))
    return BRepPrimAPI_MakePrism(face.Face(), gp_Vec(0, 0, thickness)).Shape()


def _plate(spec: dict[str, Any]) -> TopoDS_Shape:
    x, y = spec["length"] / 2, spec["width"] / 2
    hole_radius = spec["hole_diameter"] / 2
    holes = []
    if hole_radius:
        hx, hy = x - spec["inset_x"], y - spec["inset_y"]
        holes.extend(_circle_wire(a, b, hole_radius) for a in (-hx, hx) for b in (-hy, hy))
    if spec["slot_width"]:
        holes.append(_capsule(spec["slot_length"], spec["slot_width"]))
    return _xy_prism(_plate_outline(x, y, spec["corner_radius"]), holes, spec["thickness"])


def _flange(spec: dict[str, Any]) -> TopoDS_Shape:
    holes = []
    if spec["bore_diameter"]:
        holes.append(_circle_wire(0, 0, spec["bore_diameter"] / 2))
    count = spec["bolt_count"]
    pitch_radius = spec["bolt_circle"] / 2
    for index in range(count):
        angle = math.tau * index / count
        x, y = pitch_radius * math.cos(angle), pitch_radius * math.sin(angle)
        holes.append(_circle_wire(x, y, spec["hole_diameter"] / 2))
    return _xy_prism(_circle_wire(0, 0, spec["diameter"] / 2), holes, spec["thickness"])


def _angle(spec: dict[str, Any]) -> TopoDS_Shape:
    length, width, height, t = (spec[key] for key in ("length", "width", "height", "thickness"))
    profile = [(0, 0), (width, 0), (width, t), (t, t), (t, height), (0, height)]
    wire = _polygon([gp_Pnt(-length / 2, y, z) for y, z in profile])
    face = BRepBuilderAPI_MakeFace(wire, True).Face()
    bracket = BRepPrimAPI_MakePrism(face, gp_Vec(length, 0, 0)).Shape()

    radius = spec["hole_diameter"] / 2
    if not radius:
        return bracket
    cx = length / 2 - spec["inset_x"]
    # Cross both wall faces while keeping the tools clear of the other leg.
    overshoot = 0.25
    tool_length = t + 2 * overshoot
    tools = TopTools_ListOfShape()
    for x in (-cx, cx):
        base = gp_Ax2(gp_Pnt(x, (width + t) / 2, -overshoot), gp_Dir(0, 0, 1))
        upright = gp_Ax2(gp_Pnt(x, -overshoot, (height + t) / 2), gp_Dir(0, 1, 0))
        tools.Append(BRepPrimAPI_MakeCylinder(base, radius, tool_length).Shape())
        tools.Append(BRepPrimAPI_MakeCylinder(upright, radius, tool_length).Shape())

    arguments = TopTools_ListOfShape()
    arguments.Append(bracket)
    cut = BRepAlgoAPI_Cut()
    cut.SetArguments(arguments)
    cut.SetTools(tools)
    cut.Build()
    if not cut.IsDone():
        raise RuntimeError("The bracket bores could not be built")
    return cut.Shape()


def _expected_measurements(spec: dict[str, Any]) -> tuple[list[float], float]:
    kind, t = spec["kind"], spec["thickness"]
    hole_area = math.pi * (spec["hole_diameter"] / 2) ** 2
    if kind == "flange":
        radius, bore = spec["diameter"] / 2, spec["bore_diameter"] / 2
        area = math.pi * (radius**2 - bore**2) - spec["bolt_count"] * hole_area
        return [-radius, -radius, 0, radius, radius, t], t * area

    length, width = spec["length"], spec["width"]
    if kind == "angle":
        height = spec["height"]
        return [-length / 2, 0, 0, length / 2, width, height], t * (
            length * (width + height - t) - 4 * hole_area
        )

    radius, slot_width = spec["corner_radius"], spec["slot_width"]
    slot_area = (spec["slot_length"] - slot_width) * slot_width + math.pi * (slot_width / 2) ** 2
    area = length * width - (4 - math.pi) * radius**2 - 4 * hole_area - slot_area
    return [-length / 2, -width / 2, 0, length / 2, width / 2, t], t * area


def _expected_surfaces(spec: dict[str, Any]) -> tuple[list[_Plane], list[_Cylinder]]:
    kind = spec["kind"]
    thickness = spec["thickness"]
    planes = [_Plane(2, -1, 0.0), _Plane(2, 1, thickness)]
    hole = spec["hole_diameter"] / 2
    if kind == "flange":
        cylinders = [_Cylinder(2, (0, 0), spec["diameter"] / 2)]
        if spec["bore_diameter"]:
            cylinders.append(_Cylinder(2, (0, 0), spec["bore_diameter"] / 2))
        pitch = spec["bolt_circle"] / 2
        count = spec["bolt_count"]
        for index in range(count):
            angle = math.tau * index / count
            cylinders.append(_Cylinder(2, (pitch * math.cos(angle), pitch * math.sin(angle)), hole))
        return planes, cylinders

    x, y = spec["length"] / 2, spec["width"] / 2
    planes.extend((_Plane(0, -1, -x), _Plane(0, 1, x)))
    cylinders = []
    if kind == "angle":
        planes.extend(
            (
                _Plane(1, -1, 0.0),
                _Plane(1, 1, thickness),
                _Plane(1, 1, spec["width"]),
                _Plane(2, 1, spec["height"]),
            )
        )
        if hole:
            hx = x - spec["inset_x"]
            base_y = y + thickness / 2
            upright_z = (spec["height"] + thickness) / 2
            for cx in (-hx, hx):
                cylinders.append(_Cylinder(2, (cx, base_y), hole))
                cylinders.append(_Cylinder(1, (cx, upright_z), hole))
        return planes, cylinders

    planes.extend((_Plane(1, -1, -y), _Plane(1, 1, y)))
    corner = spec["corner_radius"]
    if corner:
        diagonal = math.sqrt(0.5)
        for sx in (-1, 1):
            for sy in (-1, 1):
                center = (sx * (x - corner), sy * (y - corner))
                cylinders.append(_Cylinder(2, center, corner, math.pi / 2, (sx * diagonal, sy * diagonal)))
    if hole:
        hx, hy = x - spec["inset_x"], y - spec["inset_y"]
        cylinders.extend(_Cylinder(2, (cx, cy), hole) for cx in (-hx, hx) for cy in (-hy, hy))
    slot_width = spec["slot_width"]
    if slot_width:
        offset = (spec["slot_length"] - slot_width) / 2
        planes.extend((_Plane(1, 1, -slot_width / 2), _Plane(1, -1, slot_width / 2)))
        for sign in (-1, 1):
            cylinders.append(_Cylinder(2, (sign * offset, 0), slot_width / 2, math.pi, (sign, 0)))
    return planes, cylinders


def _measure_plane(surface: BRepAdaptor_Surface, reversed_face: bool) -> _Plane:
    plane = surface.Plane()
    normal = plane.Axis().Direction().Coord()
    axis = max(range(3), key=lambda index: abs(normal[index]))
    if math.hypot(*(component for index, component in enumerate(normal) if index != axis)) > _ANGULAR_TOL:
        raise RuntimeError(_SURFACE_MISMATCH)

    # The axis intercept is independent of the STEP plane's chosen origin.
    coordinate = math.fsum(a * b for a, b in zip(plane.Location().Coord(), normal)) / normal[axis]
    direction = -1 if normal[axis] < 0 else 1
    return _Plane(axis, -direction if reversed_face else direction, coordinate)


def _same_plane(actual: _Plane, expected: _Plane) -> bool:
    return (
        actual.axis == expected.axis
        and actual.outward == expected.outward
        and math.isclose(actual.coordinate, expected.coordinate, rel_tol=0, abs_tol=_LINEAR_TOL_MM)
    )


def _measure_cylinder(surface: BRepAdaptor_Surface, thickness: float) -> _Cylinder:
    cylinder = surface.Cylinder()
    line = cylinder.Axis()
    origin = line.Location().Coord()
    direction = line.Direction().Coord()
    axis = max(range(3), key=lambda index: abs(direction[index]))
    transverse = (0, 1) if axis == 2 else (0, 2)
    if axis == 0 or math.hypot(*(direction[i] for i in transverse)) > _ANGULAR_TOL:
        raise RuntimeError(_SURFACE_MISMATCH)

    v0, v1 = surface.FirstVParameter(), surface.LastVParameter()
    # The STEP representation may place the axis origin anywhere on the line.
    lower, upper = sorted((origin[axis] + direction[axis] * v for v in (v0, v1)))
    if not all(
        math.isclose(a, b, rel_tol=0, abs_tol=_LINEAR_TOL_MM) for a, b in ((lower, 0), (upper, thickness))
    ):
        raise RuntimeError(_SURFACE_MISMATCH)

    center = tuple(origin[i] for i in transverse)
    radius = cylinder.Radius()
    u0, u1 = surface.FirstUParameter(), surface.LastUParameter()
    sweep = u1 - u0
    mid_direction = (0.0, 0.0)
    if not math.isclose(sweep, math.tau, rel_tol=0, abs_tol=_ANGULAR_TOL):
        mid_v = (v0 + v1) / 2
        point = surface.Value((u0 + u1) / 2, mid_v).Coord()
        mid_direction = tuple((point[i] - (origin[i] + direction[i] * mid_v)) / radius for i in transverse)
    return _Cylinder(axis, center, radius, sweep, mid_direction)


def _same_cylinder(actual: _Cylinder, expected: _Cylinder) -> bool:
    return (
        actual.axis == expected.axis
        and math.dist(actual.center, expected.center) <= _LINEAR_TOL_MM
        and math.isclose(actual.radius, expected.radius, rel_tol=0, abs_tol=_LINEAR_TOL_MM)
        and math.isclose(actual.sweep, expected.sweep, rel_tol=0, abs_tol=_ANGULAR_TOL)
        and math.dist(actual.mid_direction, expected.mid_direction) <= _ANGULAR_TOL
    )


def _verify_surfaces(solid: TopoDS_Shape, spec: dict[str, Any]) -> None:
    planes, cylinders = _expected_surfaces(spec)
    faces = TopExp_Explorer(solid, TopAbs_FACE)
    while faces.More():
        face = TopoDS.Face_s(faces.Current())
        surface = BRepAdaptor_Surface(face, True)
        faces.Next()
        kind = surface.GetType()
        if kind == GeomAbs_Plane:
            plane = _measure_plane(surface, face.Orientation() == TopAbs_REVERSED)
            match = next((i for i, expected in enumerate(planes) if _same_plane(plane, expected)), None)
            if match is None:
                raise RuntimeError(_SURFACE_MISMATCH)
            del planes[match]
            continue
        if kind != GeomAbs_Cylinder:
            raise RuntimeError(_SURFACE_MISMATCH)
        cylinder = _measure_cylinder(surface, spec["thickness"])
        match = next((i for i, expected in enumerate(cylinders) if _same_cylinder(cylinder, expected)), None)
        if match is None:
            raise RuntimeError(_SURFACE_MISMATCH)
        del cylinders[match]
    if planes or cylinders:
        raise RuntimeError(_SURFACE_MISMATCH)


def _one_solid(shape: TopoDS_Shape) -> TopoDS_Shape:
    if shape.IsNull():
        raise RuntimeError("The model is empty")
    while shape.ShapeType() == TopAbs_COMPOUND:
        pieces = TopoDS_Iterator(shape)
        if not pieces.More():
            raise RuntimeError("The model is empty")
        shape = pieces.Value()
        pieces.Next()
        if pieces.More():
            raise RuntimeError("Expected one solid in the model")
    if shape.ShapeType() != TopAbs_SOLID:
        raise RuntimeError("Expected one solid in the model")
    return shape


def _verify(shape: TopoDS_Shape, spec: dict[str, Any]) -> BuildResult:
    solid = _one_solid(shape)
    shells = TopoDS_Iterator(solid)
    if not shells.More() or shells.Value().ShapeType() != TopAbs_SHELL:
        raise RuntimeError("Expected one closed shell in the solid")
    shell = BRepCheck_Shell(TopoDS.Shell_s(shells.Value()))
    shells.Next()
    if shells.More() or shell.Closed() != BRepCheck_NoError:
        raise RuntimeError("Expected one closed shell in the solid")
    if not BRepCheck_Analyzer(solid, True, False, True).IsValid():
        raise RuntimeError("The STEP solid did not pass geometry and topology checks")

    expected_bounds, expected_volume = _expected_measurements(spec)
    box = Bnd_Box()
    BRepBndLib.AddOptimal_s(solid, box, False, False)
    bounds = list(box.Get())
    if any(
        not math.isclose(a, b, rel_tol=0, abs_tol=_LINEAR_TOL_MM) for a, b in zip(bounds, expected_bounds)
    ):
        raise RuntimeError("The STEP extents or origin do not match the requested dimensions")

    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(solid, props, 1e-10, True, False)
    volume = props.Mass()
    if volume <= 0 or not math.isclose(volume, expected_volume, rel_tol=1e-9, abs_tol=1e-7):
        raise RuntimeError("The STEP volume does not match the requested dimensions")
    _verify_surfaces(solid, spec)
    return {"volume_mm3": volume, "bounds_mm": bounds, "solids": 1}


@contextmanager
def _step_session() -> Iterator[None]:
    # OCCT's default printer and STEP settings are process-wide.
    with _CAD_LOCK:
        printers = Message.DefaultMessenger_s().ChangePrinters()
        saved_printers = list(printers)
        parameters = {
            "xstep.cascade.unit": "MM",
            "write.step.unit": "MM",
            "write.step.schema": "AP214IS",
        }
        printers.Clear()
        try:
            STEPControl_Controller.Init_s()
            saved_values = {key: Interface_Static.CVal_s(key) for key in parameters}
            try:
                for key, value in parameters.items():
                    if not Interface_Static.SetCVal_s(key, value):
                        raise RuntimeError("The STEP exchange settings could not be configured")
                yield
            finally:
                for key, value in saved_values.items():
                    Interface_Static.SetCVal_s(key, value)
        finally:
            for printer in saved_printers:
                printers.Append(printer)


def _write_step(shape: TopoDS_Shape, path: Path) -> None:
    writer = STEPControl_Writer()
    if writer.Transfer(_one_solid(shape), STEPControl_ManifoldSolidBrep) != IFSelect_RetDone:
        raise RuntimeError("The solid could not be transferred to STEP")

    model = writer.Model()
    for number in range(1, model.NbEntities() + 1):
        entity = model.Value(number)
        if isinstance(entity, StepBasic_Product):
            entity.SetId(TCollection_HAsciiString("model"))
            entity.SetName(TCollection_HAsciiString("model"))

    if writer.Write(str(path)) != IFSelect_RetDone:
        raise RuntimeError("The STEP file could not be written")

    # Replace the writer's timestamp and header defaults before verification.
    header, marker, data = path.read_bytes().partition(b"\nDATA;\n")
    if not marker or b"AUTOMOTIVE_DESIGN" not in header or not data:
        raise RuntimeError("The STEP writer returned an unexpected file format")
    path.write_bytes(_STEP_HEADER + data)
    path.chmod(0o600)


def build(spec: dict[str, Any], destination: Path, *, beta: bool = False) -> BuildResult:
    """Publish a verified model.step to the caller's existing empty directory."""
    try:
        if next(destination.iterdir(), None) is not None:
            raise ValueError("The STEP output directory must be empty")
        with TemporaryDirectory(dir=destination) as temporary:
            staged = Path(temporary) / "model.step"
            with _step_session():
                shape = {"plate": _plate, "flange": _flange, "angle": _angle}[spec["kind"]](spec)
                _write_step(shape, staged)
                if beta:
                    # Restore the former header before reimporting a saved beta model.
                    original = staged.read_bytes()
                    if not original.startswith(_STEP_HEADER):
                        raise RuntimeError("Unexpected STEP header")
                    header = _STEP_HEADER.replace(b"Create", b"QCAM Create")
                    staged.write_bytes(header + original[len(_STEP_HEADER) :])
                reader = STEPControl_Reader()
                if reader.ReadFile(str(staged)) != IFSelect_RetDone:
                    raise RuntimeError("The STEP could not be read back")
                if reader.NbRootsForTransfer() != 1 or reader.TransferRoots() != 1:
                    raise RuntimeError("The STEP could not be read back as one model")
                result = _verify(reader.OneShape(), spec)
            os.link(staged, destination / "model.step")
            return result
    except OSError:
        raise RuntimeError("The STEP output directory could not be used") from None

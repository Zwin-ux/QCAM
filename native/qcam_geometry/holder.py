"""Nominal outside profile only. The isolated reader builds the solid."""
import math

MAX_SEGMENTS = 64


def validate_segments(segments):
    """Validate millimetre triples before import and again at the reader boundary."""
    if type(segments) not in (tuple, list) or not 1 <= len(segments) <= MAX_SEGMENTS:
        raise ValueError(f"Expected 1 to {MAX_SEGMENTS} holder segments.")
    total = 0.
    previous = None
    for segment in segments:
        if type(segment) not in (tuple, list) or len(segment) != 3:
            raise ValueError("Invalid holder segment.")
        if any(type(n) not in (int, float) or not 1e-5 <= n <= 100000 for n in segment):
            raise ValueError("Invalid holder dimension.")
        height, lower, upper = segment
        total += height
        if total > 100000:
            raise ValueError("Holder height exceeds the supported range.")
        # A very small radial step can collapse when the wire is closed.
        if previous is not None and 0 < abs(previous - lower) < 1e-5:
            raise ValueError("Holder step is below the supported resolution.")
        previous = upper


def holder_solid(segments):
    """Revolve consecutive (height, lower diameter, upper diameter) mm sections about +Z."""
    validate_segments(segments)
    # The GUI shares only validation and never imports Open CASCADE.
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakePolygon
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.BRepGProp import BRepGProp
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeRevol
    from OCP.GProp import GProp_GProps
    from OCP.TopAbs import TopAbs_SOLID
    from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt

    wire = BRepBuilderAPI_MakePolygon()
    origin = gp_Pnt(0, 0, 0)
    wire.Add(origin)
    previous = None
    z = expected = 0.
    for height, lower, upper in segments:
        if lower != previous:
            wire.Add(gp_Pnt(lower / 2, 0, z))
        z += height
        wire.Add(gp_Pnt(upper / 2, 0, z))
        previous = upper
        expected += math.pi * height * (lower**2 + lower * upper + upper**2) / 12
    wire.Add(gp_Pnt(0, 0, z))
    wire.Close()
    if not wire.IsDone():
        raise ValueError("Cannot close holder profile.")
    face = BRepBuilderAPI_MakeFace(wire.Wire(), True)
    if not face.IsDone():
        raise ValueError("Cannot form holder section.")
    rotation = BRepPrimAPI_MakeRevol(face.Face(), gp_Ax1(origin, gp_Dir(0, 0, 1)))
    if not rotation.IsDone():
        raise ValueError("Cannot revolve holder profile.")
    shape = rotation.Shape()
    if (shape.IsNull() or shape.ShapeType() != TopAbs_SOLID
            or not BRepCheck_Analyzer(shape).IsValid()):
        raise ValueError("Invalid holder solid.")
    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, props, True, True, False)
    if not math.isclose(props.Mass(), expected, rel_tol=1e-7):
        raise ValueError("Inconsistent holder volume.")
    return shape

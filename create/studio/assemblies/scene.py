"""Small solid modelling vocabulary for the bundled display projects.

Assembly definitions are trusted source. The live viewer takes packed triangles,
never Python code, files from the network or provider-generated instructions.
"""

from dataclasses import dataclass
from functools import lru_cache
import math

from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakePolygon, BRepBuilderAPI_Transform
from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet
from OCP.BRepPrimAPI import (
    BRepPrimAPI_MakeBox,
    BRepPrimAPI_MakeCone,
    BRepPrimAPI_MakeCylinder,
    BRepPrimAPI_MakePrism,
    BRepPrimAPI_MakeSphere,
)
from OCP.gp import gp_Ax1, gp_Ax2, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec
from OCP.TopAbs import TopAbs_EDGE, TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS
from OCP.TopTools import TopTools_ListOfShape

import exact

ZERO = (0.0, 0.0, 0.0)
AXES = ((1, 0, 0), (0, 1, 0), (0, 0, 1))


def triple(data):
    x, y, z = (float(v) for v in data)
    if not all(math.isfinite(v) for v in (x, y, z)):
        raise ValueError("Expected three finite coordinates.")
    return x, y, z


def transform(pos, rot):
    out = gp_Trsf()
    out.SetTranslation(gp_Vec(*triple(pos)))
    for axis, angle in reversed(tuple(zip(AXES, triple(rot)))):
        if angle:
            step = gp_Trsf()
            step.SetRotation(gp_Ax1(gp_Pnt(), gp_Dir(*axis)), math.radians(angle))
            out.Multiply(step)
    return out


def _axis(height):
    return gp_Ax2(gp_Pnt(0, 0, -height / 2), gp_Dir(0, 0, 1))


def single(shape):
    if shape.IsNull():
        raise ValueError("Missing assembly body.")
    if shape.ShapeType() == TopAbs_SOLID:
        return shape
    ex = TopExp_Explorer(shape, TopAbs_SOLID)
    if not ex.More():
        raise ValueError("Expected a solid body.")
    result = ex.Current()
    ex.Next()
    if ex.More():
        raise ValueError("Split disconnected parts into individual assembly bodies.")
    return result


@dataclass(frozen=True)
class Body:
    group: str
    name: str
    material: str
    shape: object
    pos: tuple
    rot: tuple
    explode: tuple

    def located(self):
        return Scene.move(self.shape, self.pos, self.rot)


class Scene:
    def __init__(self):
        self.bodies = []

    @staticmethod
    @lru_cache(maxsize=192)
    def box(size, r=0):
        x, y, z = triple(size)
        if r < 0 or 2 * r >= min(x, y, z):
            raise ValueError("Invalid edge round.")
        raw = BRepPrimAPI_MakeBox(gp_Pnt(-x / 2, -y / 2, -z / 2), x, y, z).Shape()
        if r == 0:
            return raw
        rounded = BRepFilletAPI_MakeFillet(raw)
        edges = TopExp_Explorer(raw, TopAbs_EDGE)
        seen = set()
        while edges.More():
            edge = TopoDS.Edge_s(edges.Current())
            # Shared edges occur twice with opposite orientation.
            key = edge.HashCode(2147483647)
            if key not in seen:
                rounded.Add(r, edge)
                seen.add(key)
            edges.Next()
        rounded.Build()
        if not rounded.IsDone():
            raise ValueError("Round failed.")
        return single(rounded.Shape())

    @staticmethod
    @lru_cache(maxsize=192)
    def slab(size, r=0):
        x, y, z = triple(size)
        if r < 0 or 2 * r >= min(x, y) or z <= 0:
            raise ValueError("Invalid plan radius.")
        face = BRepBuilderAPI_MakeFace(exact._plate_outline(x / 2, y / 2, r)).Face()
        return Scene.move(BRepPrimAPI_MakePrism(face, gp_Vec(0, 0, z)).Shape(), (0, 0, -z / 2))

    @staticmethod
    @lru_cache(maxsize=192)
    def cyl(radius, height, bore=0):
        if not 0 <= bore < radius or height <= 0:
            raise ValueError("Invalid cylinder.")
        raw = BRepPrimAPI_MakeCylinder(_axis(height), radius, height).Shape()
        if bore:
            return Scene.cut(raw, Scene.cyl(bore, height + 2))
        return raw

    @staticmethod
    @lru_cache(maxsize=128)
    def frustum(bottom_radius, top_radius, height):
        if bottom_radius == top_radius:
            return Scene.cyl(top_radius, height)
        return BRepPrimAPI_MakeCone(_axis(height), bottom_radius, top_radius, height).Shape()

    @staticmethod
    @lru_cache(maxsize=64)
    def sphere(radius):
        return BRepPrimAPI_MakeSphere(radius).Shape()

    @staticmethod
    def prism(points, height):
        loop = BRepBuilderAPI_MakePolygon()
        for x, y in points:
            loop.Add(gp_Pnt(x, y, -height / 2))
        loop.Close()
        face = BRepBuilderAPI_MakeFace(loop.Wire()).Face()
        return single(BRepPrimAPI_MakePrism(face, gp_Vec(0, 0, height)).Shape())

    @staticmethod
    def cut(shape, *tools):
        if not tools:
            return shape
        arguments = TopTools_ListOfShape()
        arguments.Append(shape)
        operands = TopTools_ListOfShape()
        for item in tools:
            operands.Append(item)
        operation = BRepAlgoAPI_Cut()
        operation.SetArguments(arguments)
        operation.SetTools(operands)
        operation.SetNonDestructive(True)
        operation.SetRunParallel(False)
        operation.Build()
        if not operation.IsDone():
            raise ValueError("Invalid cut.")
        return single(operation.Shape())

    @staticmethod
    def move(shape, pos=ZERO, rot=ZERO):
        if pos == rot == ZERO:
            return shape
        return BRepBuilderAPI_Transform(shape, transform(pos, rot), False).Shape()

    def add(self, group, name, material, shape, pos=ZERO, rot=ZERO, explode=ZERO):
        if not all(
            isinstance(v, str) and v.strip() and v.isprintable() and len(v) <= 60
            for v in (group, name, material)
        ):
            raise ValueError("Invalid project label.")
        try:
            shape = single(shape)
        except ValueError as error:
            raise ValueError(f"{group} / {name} must be a single body.") from error
        self.bodies.append(Body(group, name, material, shape, triple(pos), triple(rot), triple(explode)))

#!/usr/bin/env python3
"""Export the four original concept assemblies to verified AP214 STEP files."""

import argparse
from hashlib import sha256
from importlib import import_module
import json
import math
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from typing import NamedTuple


ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path[:0] = [str(ROOT), str(ROOT / "engine")]

import project  # noqa: E402
from studio import assembly_data as data  # noqa: E402


_LINEAR_MM = 2e-4
_TRANSLATION_MM = 1e-7
_ROTATION = 1e-9
_MEASURE_REL = 2e-6
_MEASURE_ABS = 1e-6
_RGB = 1e-6
_INDEX = "index.json"


class Placed(NamedTuple):
    number: int
    name: str
    component: object
    solid: object
    location: object


class Measures(NamedTuple):
    bounds: tuple[float, ...]
    volume: float
    area: float
    centroid: tuple[float, ...]


def _require(ok, text):
    if not ok:
        raise ValueError(text)


def _document():
    from OCP.TCollection import TCollection_ExtendedString
    from OCP.TDocStd import TDocStd_Document
    from OCP.XCAFDoc import XCAFDoc_DocumentTool

    doc = TDocStd_Document(TCollection_ExtendedString("MDTV-XCAF"))
    XCAFDoc_DocumentTool.SetLengthUnit_s(doc, 0.001)  # XCAF accepts metres per internal unit.
    return doc, XCAFDoc_DocumentTool.ShapeTool_s(doc.Main()), XCAFDoc_DocumentTool.ColorTool_s(doc.Main())


def _set_name(label, text):
    from OCP.TCollection import TCollection_ExtendedString
    from OCP.TDataStd import TDataStd_Name

    TDataStd_Name.Set_s(label, TCollection_ExtendedString(text, True))


def _name(label):
    from OCP.TDataStd import TDataStd_Name

    attr = TDataStd_Name()
    _require(label.FindAttribute(TDataStd_Name.GetID_s(), attr), "A STEP component lost its name.")
    return attr.Get().ToExtString()


def _rgb(material):
    return tuple(channel / 255 for channel in bytes.fromhex(data.MATERIALS[material][0]))


def _assemble(scene, title):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
    from OCP.Quantity import Quantity_Color, Quantity_TOC_sRGB
    from OCP.TopLoc import TopLoc_Location
    from OCP.XCAFDoc import XCAFDoc_ColorGen

    from studio.assemblies.scene import transform

    _require(scene.bodies, "An assembly must contain at least one solid.")
    doc, shapes, colors = _document()
    root = shapes.NewShape()
    _set_name(root, title)
    groups = {}
    placed = []
    identity = TopLoc_Location()
    for number, body in enumerate(scene.bodies, 1):
        if body.group not in groups:
            group = shapes.NewShape()
            _set_name(group, body.group)
            _set_name(shapes.AddComponent(root, group, identity), body.group)
            groups[body.group] = group
        part = shapes.NewShape()
        name = f"{number:03d} {body.name}"
        _set_name(part, name)
        # XCAF needs an identity-located definition so part names and colors carry through.
        # Incorporate the source solid's intrinsic placement into the occurrence once.
        # Distinct part topology keeps OCCT from interning reused primitive definitions.
        definition = BRepBuilderAPI_Copy(body.shape.Located(identity), False, False).Shape()
        shapes.SetShape(part, definition)
        colors.SetColor(part, Quantity_Color(*_rgb(body.material), Quantity_TOC_sRGB), XCAFDoc_ColorGen)
        location = TopLoc_Location(transform(body.pos, body.rot)).Multiplied(body.shape.Location())
        _set_name(shapes.AddComponent(groups[body.group], part, location), name)
        placed.append(Placed(number, name, body, body.located(), location))
    shapes.UpdateAssemblies()
    return doc, placed


def _bounds(shape):
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib

    box = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape, box, False, False)
    return tuple(box.Get())


def _measures(shape):
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    from OCP.TopAbs import TopAbs_SOLID

    _require(
        shape.ShapeType() == TopAbs_SOLID and BRepCheck_Analyzer(shape).IsValid(),
        "A source or reopened body is not a valid solid.",
    )
    mass, surface = GProp_GProps(), GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, mass, 1e-9, True, False)
    BRepGProp.SurfaceProperties_s(shape, surface, 1e-9, False)
    result = Measures(_bounds(shape), mass.Mass(), surface.Mass(), mass.CentreOfMass().Coord())
    _require(
        result.volume > 0
        and result.area > 0
        and all(map(math.isfinite, (*result.bounds, result.volume, result.area, *result.centroid))),
        "A solid has invalid geometric measurements.",
    )
    return result


def _vertices(shape):
    from OCP.BRep import BRep_Tool
    from OCP.TopAbs import TopAbs_VERTEX
    from OCP.TopExp import TopExp
    from OCP.TopoDS import TopoDS
    from OCP.TopTools import TopTools_IndexedMapOfShape

    mapped = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(shape, TopAbs_VERTEX, mapped)
    return [
        BRep_Tool.Pnt_s(TopoDS.Vertex_s(mapped.FindKey(i))).Coord() for i in range(1, mapped.Extent() + 1)
    ]


def _witnesses(source, target):
    """Check topological vertices, allowing an equivalent STEP seam repartition."""
    from OCP.BRep import BRep_Builder
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeVertex
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape
    from OCP.gp import gp_Pnt
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS_Compound

    source_points, candidates = _vertices(source), _vertices(target)
    _require(source_points and candidates, "A solid has no boundary witnesses.")
    worst, boundary = 0.0, None
    for point in source_points:
        distance = min(math.dist(point, other) for other in candidates)
        if distance > _LINEAR_MM:
            if boundary is None:
                boundary, builder = TopoDS_Compound(), BRep_Builder()
                builder.MakeCompound(boundary)
                faces = TopExp_Explorer(target, TopAbs_FACE)
                while faces.More():
                    builder.Add(boundary, faces.Current())
                    faces.Next()
            probe = BRepExtrema_DistShapeShape(BRepBuilderAPI_MakeVertex(gp_Pnt(*point)).Vertex(), boundary)
            _require(probe.IsDone(), "A STEP boundary witness could not be measured.")
            distance = probe.Value()
        _require(
            math.isfinite(distance) and distance <= _LINEAR_MM, "A STEP boundary differs from its source."
        )
        worst = max(worst, distance)
    return worst


def _location_error(expected, actual):
    a, b = expected.Transformation(), actual.Transformation()
    delta = [[abs(a.Value(i, j) - b.Value(i, j)) for j in range(1, 5)] for i in range(1, 4)]
    return max(row[3] for row in delta), max(max(row[:3]) for row in delta)


def _matching_solid(source, restored, location):
    old, new = _measures(source.solid), _measures(restored)
    bounds_error = max(abs(a - b) for a, b in zip(old.bounds, new.bounds))
    centroid_error = math.dist(old.centroid, new.centroid)
    translation_error, rotation_error = _location_error(source.location, location)
    _require(
        bounds_error <= _LINEAR_MM
        and centroid_error <= _LINEAR_MM
        and translation_error <= _TRANSLATION_MM
        and rotation_error <= _ROTATION,
        "A STEP body has changed bounds, centroid or placement.",
    )
    _require(
        math.isclose(old.volume, new.volume, rel_tol=_MEASURE_REL, abs_tol=_MEASURE_ABS)
        and math.isclose(old.area, new.area, rel_tol=_MEASURE_REL, abs_tol=_MEASURE_ABS),
        "A STEP body has changed BRep volume or surface area.",
    )
    witness_error = max(_witnesses(source.solid, restored), _witnesses(restored, source.solid))
    body = source.component
    return {
        "solid_number": source.number,
        "name": body.name,
        "step_label": source.name,
        "group": body.group,
        "material": body.material,
        "position_mm": list(body.pos),
        "rotation_deg": list(body.rot),
        "source_bounds_mm": list(old.bounds),
        "source_volume_mm3": old.volume,
        "step_bounds_mm": list(new.bounds),
        "step_volume_mm3": new.volume,
        "max_bounds_error_mm": bounds_error,
        "centroid_error_mm": centroid_error,
        "boundary_witness_error_mm": witness_error,
        "placement_translation_error_mm": translation_error,
        "placement_rotation_matrix_error": rotation_error,
        "area_error_mm2": abs(old.area - new.area),
        "volume_error_mm3": abs(old.volume - new.volume),
    }


def _references(label):
    from OCP.TDF import TDF_Label, TDF_LabelSequence
    from OCP.XCAFDoc import XCAFDoc_ShapeTool

    items = TDF_LabelSequence()
    _require(XCAFDoc_ShapeTool.GetComponents_s(label, items), "A STEP group lost its assembly hierarchy.")
    for i in range(1, items.Length() + 1):
        item, part = items.Value(i), TDF_Label()
        _require(
            XCAFDoc_ShapeTool.GetReferredShape_s(item, part),
            "A STEP assembly occurrence lost its definition.",
        )
        yield item, part


def _check_color(label, source):
    from OCP.Quantity import Quantity_Color, Quantity_TOC_sRGB
    from OCP.XCAFDoc import XCAFDoc_ColorGen, XCAFDoc_ColorSurf, XCAFDoc_ColorTool

    color = Quantity_Color()
    _require(
        XCAFDoc_ColorTool.GetColor_s(label, XCAFDoc_ColorSurf, color)
        or XCAFDoc_ColorTool.GetColor_s(label, XCAFDoc_ColorGen, color),
        "A STEP body lost its color.",
    )
    _require(
        math.dist(color.Values(Quantity_TOC_sRGB), _rgb(source.component.material)) <= _RGB,
        "A STEP body color differs from its source.",
    )


def _readback(path, title, placed):
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.STEPCAFControl import STEPCAFControl_Reader
    from OCP.TDF import TDF_LabelSequence
    from OCP.TopLoc import TopLoc_Location
    from OCP.XCAFDoc import XCAFDoc_ShapeTool

    doc, tool, _ = _document()
    reader = STEPCAFControl_Reader()
    _require(
        reader.ReadFile(str(path)) == IFSelect_RetDone and reader.Transfer(doc), "XCAF could not reopen STEP."
    )
    roots = TDF_LabelSequence()
    tool.GetFreeShapes(roots)
    _require(roots.Length() == 1 and _name(roots.Value(1)) == title, "STEP lost the expected root assembly.")
    expected = {item.name: item for item in placed}
    groups = {item.component.group for item in placed}
    readback = []
    for group_occ, group_ref in _references(roots.Value(1)):
        group = _name(group_ref)
        _require(group in groups and _name(group_occ) == group, f"STEP lost assembly group {group}.")
        translation, rotation = _location_error(TopLoc_Location(), XCAFDoc_ShapeTool.GetLocation_s(group_occ))
        _require(
            translation <= _TRANSLATION_MM and rotation <= _ROTATION, "STEP changed an assembly group pose."
        )
        groups.remove(group)
        for occurrence, part in _references(group_ref):
            label = _name(occurrence)
            source = expected.pop(label, None)
            _require(
                source is not None and source.component.group == group,
                f"STEP occurrence {label} is absent from its expected group.",
            )
            _require(_name(part) == label, f"STEP part definition for {label} has a different name.")
            try:
                _check_color(part, source)
                readback.append(
                    _matching_solid(
                        source,
                        XCAFDoc_ShapeTool.GetShape_s(occurrence),
                        XCAFDoc_ShapeTool.GetLocation_s(occurrence),
                    )
                )
            except ValueError as exc:
                raise ValueError(f"Solid {label}. {exc}") from exc
    _require(not groups and not expected, "STEP lost one or more components.")
    return sorted(readback, key=lambda item: item["solid_number"])


def _plain_readback(path, components):
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.STEPControl import STEPControl_Reader
    from OCP.TopAbs import TopAbs_SOLID
    from OCP.TopExp import TopExp_Explorer

    reader = STEPControl_Reader()
    _require(
        reader.ReadFile(str(path)) == IFSelect_RetDone
        and reader.NbRootsForTransfer() == 1
        and reader.TransferRoots() == 1,
        "Plain STEP reader could not reopen the assembly.",
    )
    shape = reader.OneShape()
    solids = TopExp_Explorer(shape, TopAbs_SOLID)
    count = 0
    while solids.More():
        solids.Next()
        count += 1
    _require(count == len(components), "Plain STEP reader sees a different solid count.")
    bounds = _bounds(shape)
    expected = [
        fn(item["source_bounds_mm"][i] for item in components)
        for fn, first in ((min, 0), (max, 3))
        for i in range(first, first + 3)
    ]
    _require(
        max(abs(a - b) for a, b in zip(bounds, expected)) <= _LINEAR_MM,
        "Plain STEP reader sees different assembly bounds.",
    )
    return {"solids": count, "bounds_mm": list(bounds)}


def _sanitize_header(path):
    raw = path.read_bytes()
    original, marker, payload = raw.partition(b"\nDATA;\n")
    _require(
        marker and b"AUTOMOTIVE_DESIGN" in original and payload.endswith(b"END-ISO-10303-21;\n"),
        "Unexpected STEP AP214 output.",
    )
    _require(
        b"LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT(.MILLI.,.METRE.)" in payload,
        "STEP output does not declare millimetres.",
    )
    header = (
        "ISO-10303-21;\nHEADER;\nFILE_DESCRIPTION(('QCAM concept assembly'),'2;1');\n"
        f"FILE_NAME('{path.name}','2000-01-01T00:00:00',('QCAM contributors'),(''),"
        "'Open CASCADE 7.7.2','QCAM Create','');\n"
        "FILE_SCHEMA(('AUTOMOTIVE_DESIGN { 1 0 10303 214 1 1 1 1 }'));\nENDSEC;\nDATA;\n"
    )

    clean = header.encode("ascii") + payload
    path.write_bytes(clean)
    return sha256(clean).hexdigest()


def _stable_occurrence_ids(writer, expected):
    from OCP.StepRepr import StepRepr_NextAssemblyUsageOccurrence
    from OCP.TCollection import TCollection_HAsciiString

    # Override OCCT's process-wide ID counter before the writer wraps the STEP lines.
    # Entity references and occurrence names keep their original links.
    model = writer.ChangeWriter().Model()
    count = 0
    for number in range(1, model.NbEntities() + 1):
        entity = model.Value(number)
        if isinstance(entity, StepRepr_NextAssemblyUsageOccurrence):
            entity.SetId(TCollection_HAsciiString(str(number)))
            count += 1
    _require(count == expected, "The STEP assembly has an unexpected occurrence count.")


def export_scene(name, title, scene, folder):
    """Write and check one built-in CAD scene inside the caller's staging directory."""
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.STEPCAFControl import STEPCAFControl_Controller, STEPCAFControl_Writer
    from OCP.STEPControl import STEPControl_AsIs
    import exact

    _require(name in data.NAMES, "Choose a built-in concept assembly.")
    path = folder / (name + ".step")
    with path.open("xb"):
        pass
    STEPCAFControl_Controller.Init_s()
    with exact._step_session():
        doc, placed = _assemble(scene, title)
        writer = STEPCAFControl_Writer()
        writer.SetNameMode(True)
        writer.SetColorMode(True)
        _require(writer.Transfer(doc, STEPControl_AsIs), "Could not transfer the STEP assembly.")
        _stable_occurrence_ids(writer, len(placed) + len({item.component.group for item in placed}))
        _require(writer.Write(str(path)) == IFSelect_RetDone, "Could not write the STEP assembly.")
        digest = _sanitize_header(path)
        items = _readback(path, title, placed)
        plain = _plain_readback(path, items)
    return {
        "id": name,
        "title": title,
        "file": path.name,
        "sha256": digest,
        "groups": list(dict.fromkeys(item["group"] for item in items)),
        "solids": len(items),
        "plain_step_reimport": plain,
        "components": items,
        "total_component_volume_mm3": math.fsum(item["step_volume_mm3"] for item in items),
    }


def _build_project(name, stage):
    from studio.assemblies.scene import Scene

    source_path = ROOT / "studio" / "assemblies" / (name + ".py")
    revision = sha256(source_path.read_bytes()).hexdigest()
    source = import_module("studio.assemblies." + name)
    scene = Scene()
    source.build(scene)
    result = export_scene(name, source.TITLE, scene, stage)
    _require(
        sha256(source_path.read_bytes()).hexdigest() == revision, "Assembly source changed during export."
    )
    result["source_sha256"] = revision
    return result


def export_projects(destination):
    """Reserve a fresh directory, then publish all four only after verification."""
    _require(project.has_step(), "Use the pinned cadquery-ocp 7.7.2 interpreter.")
    destination = Path(destination)
    destination.mkdir(mode=0o700)
    published = []
    try:
        with TemporaryDirectory(prefix="review-", dir=destination) as work:
            stage = Path(work)
            items = []
            for name in data.NAMES:
                try:
                    items.append(_build_project(name, stage))
                except (RuntimeError, ValueError) as exc:
                    raise ValueError(f"{name}. {exc}") from exc
            manifest = {
                "format": "qcam.project-step/1",
                "step_protocol": "AP214",
                "units": "mm",
                "license": "MIT",
                "license_notice": (ROOT / "LICENSE").read_text("utf-8"),
                "cadquery_ocp": project.OCP,
                "repeatability": "The verified geometry, placements and labels reproduce. OCCT may reorder STEP style records.",
                "projects": items,
                "review": {
                    "linear_mm": _LINEAR_MM,
                    "surface_volume_relative": _MEASURE_REL,
                    "surface_volume_absolute": _MEASURE_ABS,
                    "translation_mm": _TRANSLATION_MM,
                    "rotation_matrix": _ROTATION,
                    "color_srgb": _RGB,
                    "method": "Independent XCAF and plain STEP reimports of original concept solids.",
                },
            }
            (stage / _INDEX).write_text(
                json.dumps(manifest, sort_keys=True, allow_nan=False, indent=2) + "\n", encoding="utf-8"
            )
            for name in [item["file"] for item in items] + [_INDEX]:
                target = destination / name
                os.link(stage / name, target)
                published.append(target)
        return manifest
    except BaseException:
        for path in published:
            path.unlink(missing_ok=True)
        try:
            destination.rmdir()
        except OSError:
            pass
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path, help="A new directory in an existing parent directory")
    args = parser.parse_args()
    os.umask(0o077)
    try:
        manifest = export_projects(args.destination)
    except FileExistsError:
        parser.exit(1, "Choose a new output directory. Existing files were left in place.\n")
    except OSError:
        parser.exit(1, "Could not create or publish the STEP assembly directory.\n")
    except (RuntimeError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
    for item in manifest["projects"]:
        print(
            f"{item['file']} verified. {item['solids']} independent solids in {len(item['groups'])} groups."
        )
    print("index.json contains source identities and measured round-trip evidence.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

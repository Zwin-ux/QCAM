"""Part exports. Keep the original, verified part.zip byte-for-byte intact."""

import base64
from hashlib import sha256
import io
import json
from pathlib import Path
import shutil
import struct
import tempfile
import zipfile

import project
import schema
import viewer
from exchange import FACET, check_stl

MESH = {
    "glb": "Blender · GLB · metres",
    "gltf": "Web · glTF · metres",
    "obj": "Wavefront · OBJ · mm",
    "ply": "Mesh · PLY · mm",
    "3mf": "3D printing · 3MF · mm",
    "dxf": "CAD mesh · DXF 3D faces · mm",
}
ORIGINAL = {
    "step": "model.step",
    "stl": "model.stl",
    "scad": "model.scad",
    "png": "preview.png",
    "html": "model.html",
    "qpart": "parameters.json",
}
FORMATS = (*MESH, *ORIGINAL)
ALIASES = {"blender": "glb", "solidworks": "step", "fusion": "step", "freecad": "step", "openscad": "scad"}


def _mesh(stl):
    """Index the verified, single-precision triangles without changing their winding."""
    if len(stl) < 84:
        raise ValueError("Missing mesh.")
    count = struct.unpack_from("<I", stl, 80)[0]
    if not 4 <= count <= 100000 or len(stl) != 84 + count * FACET.size:
        raise ValueError("Invalid mesh size.")
    points, faces = {}, []
    for record in FACET.iter_unpack(memoryview(stl)[84:]):
        face = []
        for start in (3, 6, 9):
            xyz = record[start : start + 3]
            face.append(points.setdefault(xyz, len(points)))
        faces.append(tuple(face))
    return list(points), faces


def _revision_name(revision, parameters, stl):
    """Use checked dimensions, never a document title, path or conversation."""
    if type(revision) is not int or revision < 1:
        raise ValueError("Choose a saved or current revision.")
    spec = schema.parse(parameters)
    check_stl(stl, spec)
    label = f"R{revision:02d} · {viewer.TITLES[spec['kind']]}"
    if spec.get("slot_length"):
        size = f"{viewer.number(spec['slot_length'])} × {viewer.number(spec['slot_width'])} mm slot"
    elif spec["kind"] == "flange":
        size = f"Ø{viewer.number(spec['diameter'])} × {viewer.number(spec['thickness'])} mm"
    else:
        size = viewer.size_text(schema.expected(spec)["bounds_mm"])
    return f"{label} · {size}"


def _gltf(points, faces, binary, finish=None, *, name=None):
    # Right-handed Z-up mm to right-handed Y-up metres.
    xyz = struct.Struct("<3f")
    vertices = b"".join(xyz.pack(x / 1000, z / 1000, -y / 1000) for x, y, z in points)
    coords = tuple(zip(*xyz.iter_unpack(vertices)))
    indices = b"".join(struct.pack("<3I", *f) for f in faces)
    blob = vertices + indices
    buffer = {"byteLength": len(blob)}
    doc = {
        "asset": {"version": "2.0", "generator": "Create"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0, "name": "Create part"}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1}]}],
        "buffers": [buffer],
        "bufferViews": [
            {"buffer": 0, "byteLength": len(vertices), "target": 34962},
            {"buffer": 0, "byteOffset": len(vertices), "byteLength": len(indices), "target": 34963},
        ],
        "accessors": [
            {
                "bufferView": 0,
                "componentType": 5126,
                "count": len(points),
                "type": "VEC3",
                "min": list(map(min, coords)),
                "max": list(map(max, coords)),
            },
            {"bufferView": 1, "componentType": 5125, "count": 3 * len(faces), "type": "SCALAR"},
        ],
    }
    if name is not None:
        doc["nodes"][0]["name"] = name
        doc["meshes"][0]["name"] = name
    if finish is not None:
        color, roughness = finish

        # The studio palette is sRGB. glTF material factors are linear.
        def linear(channel):
            c = channel / 255
            return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

        doc["meshes"][0]["primitives"][0]["material"] = 0
        doc["materials"] = [
            {
                "name": "Create finish",
                "pbrMetallicRoughness": {
                    "baseColorFactor": [*(linear(c) for c in bytes.fromhex(color)), 1],
                    "metallicFactor": 0.65,
                    "roughnessFactor": roughness,
                },
            }
        ]
    if not binary:
        buffer["uri"] = "data:application/octet-stream;base64," + base64.b64encode(blob).decode("ascii")
    data = json.dumps(doc, allow_nan=False, separators=(",", ":")).encode("ascii")
    if not binary:
        return data
    data += b" " * (-len(data) % 4)
    return (
        struct.pack("<4sIII4s", b"glTF", 2, 28 + len(data) + len(blob), len(data), b"JSON")
        + data
        + struct.pack("<I4s", len(blob), b"BIN\0")
        + blob
    )


def _package(files):
    target = io.BytesIO()
    with zipfile.ZipFile(target, "w") as archive:
        for name, data in files.items():
            entry = zipfile.ZipInfo(name)
            entry.external_attr = 0o100600 << 16
            archive.writestr(entry, data, compress_type=zipfile.ZIP_DEFLATED)
    return target.getvalue()


def _pair(base, current, read, *, require_step):
    """Package a checked parent and child. read supplies only verified revision bytes."""
    if not 1 <= base < current:
        raise ValueError("Select a revision with an earlier parent.")
    files, models, records, meshes = {}, [], [], []
    for number in (base, current):
        mesh = read(number, "model.stl")
        params = read(number, "parameters.json")
        report = json.loads(read(number, "report.json"))
        spec = dict(schema.parse(params), units="mm")
        nominal = schema.expected(spec)
        if require_step and not report.get("step"):
            raise ValueError("Both revisions need a checked STEP solid.")
        step = read(number, "model.step") if report.get("step") else None
        inputs = {"model.stl": mesh, "parameters.json": params}
        if step is not None:
            inputs["model.step"] = step
        hashes = {name: sha256(data).hexdigest() for name, data in inputs.items()}
        if (
            json.loads(params) != spec
            or report.get("nominal") != nominal
            or (step is not None and (not step or report["step"].get("solids") != 1))
            or not report.get("stl", {}).get("closed_edges")
            or any(report.get("sha256", {}).get(k) != v for k, v in hashes.items())
        ):
            raise ValueError("The STEP and dimensions do not match the checked revision.")
        stem = f"rev-{number:02d}"
        models.append(spec)
        files[stem + ".qpart"] = params
        record = dict(
            revision=number,
            part=stem + ".qpart",
            part_sha256=hashes["parameters.json"],
            volume_mm3=nominal["volume_mm3"],
        )
        if step is not None:
            files[stem + ".step"] = step
            record.update(step=stem + ".step", step_sha256=hashes["model.step"])
        records.append(record)
        points, faces = _mesh(mesh)
        if len(points) > 65535:
            raise ValueError("Too many vertices for this comparison.")
        meshes.append(dict(points=points, faces=faces, size=viewer.size_text(nominal["bounds_mm"])))
    a, b = models
    if a["kind"] != b["kind"]:
        raise ValueError("Choose two revisions of the same part family.")
    changes = {
        key: dict(before=a[key], after=b[key], unit="count" if key == "bolt_count" else "mm")
        for key in sorted(a)
        if a[key] != b[key]
    }
    delta = round(records[1]["volume_mm3"] - records[0]["volume_mm3"], 6)
    summary = dict(
        parent=records[0],
        selected=records[1],
        kind=a["kind"],
        changes=changes,
        nominal_volume_delta_mm3=delta,
    )
    files["compare.html"] = viewer.comparison(summary, meshes, files)
    return files, summary


def comparison_page(base, current, read):
    files, _ = _pair(base, current, read, require_step=False)
    return files["compare.html"]


def mill_pair(base, current, read):
    files, summary = _pair(base, current, read, require_step=True)
    records = [summary["parent"], summary["selected"]]
    changes = summary["changes"]
    delta = summary["nominal_volume_delta_mm3"]
    files["changes.json"] = json.dumps(summary, indent=2, sort_keys=True, allow_nan=False).encode()
    lines = [
        f"{key.replace('_', ' ')}  {v['before']:g} -> {v['after']:g} {v['unit']}"
        for key, v in changes.items()
    ]
    files["README.txt"] = "\n".join(
        [
            f"Create Mill    Revision {base:02d} -> {current:02d}",
            "",
            "Extract this ZIP. Open compare.html in your browser or the STEP files in Create Mill.",
            f"Parent    {records[0]['step']}",
            f"Selected  {records[1]['step']}",
            "Use Open part in Create to edit either QPART.",
            "",
            *(lines or ["No dimension changes."]),
            f"Nominal volume change  {delta:+.6f} mm^3",
            "",
            "Geometry only. No toolpath, setup, clearance or machine verification.",
            "",
        ]
    ).encode()
    return _package(files)


def _printing(points, faces):
    vertices = "".join('<vertex x="%.9g" y="%.9g" z="%.9g"/>' % point for point in points)
    triangles = "".join('<triangle v1="%d" v2="%d" v3="%d"/>' % f for f in faces)
    model = (
        '<model unit="millimeter" xml:lang="en-US" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">'
        '<resources><object id="1" type="model"><mesh><vertices>'
        + vertices
        + "</vertices><triangles>"
        + triangles
        + "</triangles></mesh></object></resources>"
        '<build><item objectid="1"/></build></model>'
    )
    return _package(
        {
            "[Content_Types].xml": '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/></Types>',
            "_rels/.rels": '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Target="/3D/3dmodel.model" Id="rel0" '
            'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>',
            "3D/3dmodel.model": model,
        }
    )


def _dxf(points, faces):
    lines = [
        "0",
        "SECTION",
        "2",
        "HEADER",
        "9",
        "$ACADVER",
        "1",
        "AC1015",
        "9",
        "$INSUNITS",
        "70",
        "4",
        "0",
        "ENDSEC",
        "0",
        "SECTION",
        "2",
        "ENTITIES",
    ]
    for a, b, c in faces:
        lines.extend(("0", "3DFACE", "100", "AcDbEntity", "8", "0", "100", "AcDbFace"))
        for i, v in enumerate((a, b, c, c)):
            for group, value in zip((10, 20, 30), points[v]):
                lines.extend((str(group + i), format(value, ".9g")))
    lines.extend(("0", "ENDSEC", "0", "EOF", ""))
    return "\r\n".join(lines).encode("ascii")


def _convert(fmt, points, faces, finish=None, *, name=None):
    if fmt in ("glb", "gltf"):
        return _gltf(points, faces, fmt == "glb", finish, name=name)
    if fmt == "3mf":
        return _printing(points, faces)
    if fmt == "dxf":
        return _dxf(points, faces)
    if fmt == "obj":
        text = "# Create, millimetres, Z up\n" + "".join("v %.9g %.9g %.9g\n" % p for p in points)
        return (text + "".join(f"f {a + 1} {b + 1} {c + 1}\n" for a, b, c in faces)).encode("ascii")
    if fmt == "ply":
        header = (
            "ply\nformat binary_little_endian 1.0\ncomment millimetres, Z up\n"
            f"element vertex {len(points)}\nproperty float x\nproperty float y\nproperty float z\n"
            f"element face {len(faces)}\nproperty list uchar int vertex_indices\nend_header\n"
        )
        return (
            header.encode("ascii")
            + b"".join(struct.pack("<3f", *p) for p in points)
            + b"".join(struct.pack("<B3i", 3, *f) for f in faces)
        )
    raise ValueError("Unsupported export.")


class DesignMeshError(ValueError):
    """The display tessellation is unsuitable for the requested mesh export."""


def design_export(kind, plan, step, triangles, finish):
    """Encode the checked manual tessellation without inferring a catalog part."""
    if kind not in (*MESH, "stl", "zip"):
        raise ValueError("Unsupported design export.")
    import exchange

    points, faces, index = [], [], {}
    for triangle in triangles:
        face = []
        for xyz in triangle:
            # Periodic seams can differ by floating-point noise near zero.
            key = tuple(round(n, 6) for n in xyz)
            if key not in index:
                index[key] = len(points)
                points.append(xyz)
            face.append(index[key])
        if len(set(face)) != 3:
            raise DesignMeshError("Collapsed triangle in the part mesh.")
        faces.append(tuple(face))

    if kind in ("stl", "3mf", "zip"):
        # Require paired, opposite directed edges for a printing mesh.
        edges = set()
        for i, j, k in faces:
            for edge in ((i, j), (j, k), (k, i)):
                if edge in edges:
                    raise DesignMeshError("Repeated edge in the part mesh.")
                edges.add(edge)
        if not edges or any((b, a) not in edges for a, b in edges):
            raise DesignMeshError("Open edge in the part mesh.")

    def encode(fmt):
        if fmt == "stl":
            return exchange.stl([(points[a], points[b], points[c]) for a, b, c in faces])
        return _convert(fmt, points, faces, finish)

    if kind != "zip":
        return encode(kind)
    files = {"part.qdesign": plan, "model.step": step}
    for fmt in ("glb", "obj", "3mf", "stl"):
        files["model." + fmt] = encode(fmt)
    files["README.txt"] = (
        "Create manual design\n\n"
        "Open part.qdesign in Create to edit the full feature history.\n"
        "Import model.step for the solid in mm. STEP omits the feature history.\n"
        "Blender GLB includes the display finish in metres, Y up.\n"
        "STL, 3MF and OBJ use mm, Z up. Set OBJ and STL import units to mm.\n"
        "Meshes approximate curves. Check dimensions and printing settings separately.\n"
    ).encode("ascii")
    files["SHA256SUMS.txt"] = "".join(
        f"{sha256(raw).hexdigest()}  {name}\n" for name, raw in files.items()
    ).encode("ascii")
    return _package(files)


def exports(formats, read, *, revision=None):
    """Only the fixed model inventory can supply export bytes."""
    output = {}
    mesh = None
    name = None
    for fmt in formats:
        if fmt in ORIGINAL:
            key = ORIGINAL[fmt]
            data = read(key)
            if fmt == "html":
                # Change only the exported presentation. Original part archives are pinned by hash.
                data = data.replace(b"QCAM Create</title>", b"Create</title>", 1)
                data = data.replace(b"<strong>QCAM Create</strong>", b"<strong>Create</strong>", 1)
            output["model.qpart" if fmt == "qpart" else key] = data
        else:
            if fmt not in MESH:
                raise ValueError("Unsupported export.")
            if mesh is None:
                stl = read("model.stl")
                mesh = _mesh(stl)
            if fmt in ("glb", "gltf") and revision is not None and name is None:
                name = _revision_name(revision, read("parameters.json"), stl)
            output["model." + fmt] = _convert(fmt, *mesh, name=name)
    return output


def bundle(files):
    guide = (
        "Create\n\nGLB and glTF use metres, Y up. The other mesh files use millimetres, Z up.\n"
        "OBJ and PLY are unitless. Import at 1 unit = 1 mm. DXF contains triangulated 3D faces.\n"
        "When included, STEP is an exchange solid without the original parametric feature tree.\n"
        "Open model.qpart with File > Open part in Create to edit the dimensions.\n"
    )
    return _package({**files, "README.txt": guide})


def select(values, *, portable=False):
    """Resolve only known output names before any files are created."""
    if type(values) is not list or not 1 <= len(values) <= 16:
        raise schema.Invalid("Choose one or more export formats.")
    selected = []
    for item in values:
        if type(item) is not str or len(item) > 64:
            raise schema.Invalid("Choose an export format.")
        name = item.strip().casefold()
        if name == "all":
            selected.extend(f for f in FORMATS if f != "step" or (not portable and project.has_step()))
            continue
        name = ALIASES.get(name, name)
        if name not in FORMATS:
            raise schema.Invalid("Choose Blender, SolidWorks, all, or " + ", ".join(FORMATS) + ".")
        if name == "step" and (portable or not project.has_step()):
            raise schema.Invalid(
                "For STEP use the pinned cadquery-ocp 7.7.2 environment. Other formats work offline."
            )
        selected.append(name)
    return list(dict.fromkeys(selected))


def write(path, formats, *, desktop=False, before=None):
    # Extra files live beside the original folder. Its strict inventory stays valid.
    data = exports(formats, lambda key: (path / key).read_bytes())
    if before is not None:
        # Rebuild the baseline from dimensions in private scratch space. Never load an external path.
        mode = "step" if (path / "model.step").is_file() else "portable"
        with tempfile.TemporaryDirectory(prefix="create-before-") as temp:
            baseline, _ = project.generate(before, Path(temp), mode=mode, bundle=False)
            sources = {1: baseline, 2: path}
            data["compare.html"] = comparison_page(1, 2, lambda n, key: (sources[n] / key).read_bytes())
    folder = Path(tempfile.mkdtemp(prefix="exports-", dir=path.parent))
    try:
        for filename, blob in data.items():
            project._write(folder / filename, blob)
        project._write(folder / "exports.zip", bundle(data))
        return {
            "folder": "~/" + project.FOLDER + "/" + folder.name if desktop else str(folder),
            "files": [*data, "exports.zip"],
            "mesh_units": "GLB and glTF metres, other meshes mm",
        }
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise

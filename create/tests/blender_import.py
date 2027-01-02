"""Optional Blender check of the generated desktop GLBs. See the developer checks in README.md."""

import json
import math
from pathlib import Path
import sys
import tempfile


def main():
    import bmesh
    import bpy

    if not __debug__ or not bpy.app.background or bpy.data.filepath or "--factory-startup" not in sys.argv:
        raise SystemExit("Run in a fresh background Blender process with factory settings and assertions.")

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "engine"))
    import delivery_formats
    import exchange
    import library
    import portable
    import schema

    examples = library.examples()
    with tempfile.TemporaryDirectory(prefix="create-blender-") as folder:
        for example in examples:
            code = example["id"]
            spec = schema.validate(example["spec"])
            stl = exchange.stl(portable.triangles(spec))
            checked = exchange.check_stl(stl, spec)
            files = {"model.stl": stl, "parameters.json": json.dumps(spec).encode()}
            glb = delivery_formats.exports(["glb"], files.__getitem__, revision=1)["model.glb"]
            path = Path(folder) / "model.glb"
            with path.open("xb") as output:
                output.write(glb)

            before = set(bpy.context.scene.objects)
            assert bpy.ops.import_scene.gltf(filepath=str(path)) == {"FINISHED"}, code
            bpy.context.view_layer.update()
            (obj,) = set(bpy.context.scene.objects) - before
            assert obj.type == "MESH" and obj.name == obj.data.name and obj.name.startswith("R01 · "), code
            mesh = bmesh.new()
            try:
                mesh.from_mesh(obj.data)
                mesh.transform(obj.matrix_world)
                assert len(mesh.faces) == checked["triangles"], code
                assert all(edge.is_manifold and edge.is_contiguous for edge in mesh.edges), code
                bounds = [f(v.co[i] * 1000 for v in mesh.verts) for f in (min, max) for i in range(3)]
                assert max(abs(x - y) for x, y in zip(bounds, checked["bounds_mm"])) < 0.0001, code
                volume = mesh.calc_volume(signed=True) * 1e9
                assert math.isclose(volume, checked["volume_mm3"], rel_tol=1e-5), code
            finally:
                mesh.free()
                data = obj.data
                bpy.data.objects.remove(obj, do_unlink=True)
                bpy.data.meshes.remove(data)
                path.unlink()
    print(f"Blender {bpy.app.version_string} imported all {len(examples)} examples.")


if __name__ == "__main__":
    main()

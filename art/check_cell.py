"""Independent, offline regression against the exported surface triangles.

Checks the pictured holder across one range of positions. This test does not
establish collision-free movement or an exact distance to the real assembly.
"""
from pathlib import Path

import bpy
from mathutils import Matrix
from mathutils.bvhtree import BVHTree

bpy.ops.wm.read_factory_settings(use_empty=True)
path = Path(__file__).resolve().parents[1] / "desktop" / "models" / "cell.glb"
bpy.ops.import_scene.gltf(filepath=str(path))
parts = {obj.name: obj for obj in bpy.context.scene.objects if obj.type == "MESH"}
assert set(parts) == {"Vise", "Collet", "Spindle", "Upper", "Forearm"}
assert len({tuple(m.diffuse_color) for m in bpy.data.materials}) >= 6, "Lost material separation"


def surface(obj):
    mesh = obj.data
    mesh.calc_loop_triangles()
    return BVHTree.FromPolygons(
        [obj.matrix_world @ vertex.co for vertex in mesh.vertices],
        [tuple(triangle.vertices) for triangle in mesh.loop_triangles],
        all_triangles=True,
    )


# Blender Z is up. Hold the physical jaw fixed at +10 mm from the plate.
# Imported glTF coordinates use metres. The low face of the collet is its origin.
bpy.ops.mesh.primitive_cube_add(size=1, location=(.022, 0, -.0095))
jaw = bpy.context.object
jaw.data.transform(Matrix.Diagonal((.020, .068, .039, 1)))
bpy.context.view_layer.update()
target = surface(jaw)
holder = parts["Collet"]
for reach, overlap in [(24, True), (27.9, True), (28.1, False), (32, False)]:
    holder.location.z = (reach - 18) / 1000
    bpy.context.view_layer.update()
    assert bool(surface(holder).overlap(target)) == overlap, reach

print("Blender GLB checks passed for five components and four reference positions.")

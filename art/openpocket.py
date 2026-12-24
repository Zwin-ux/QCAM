"""Check one identified enclosure mesh against its CAD parameters, then convert it.

Run in Blender 5.3.1, with -- --write to regenerate the display GLB.
This is a reference check for the four known bores, not general feature discovery.
"""
import hashlib
import math
from pathlib import Path
import sys

import bpy
from mathutils import Matrix
from mathutils.bvhtree import BVHTree

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "examples/openpocket/openpocket-shell.stl"
OUTPUT = ROOT / "desktop/models/openpocket.glb"
assert hashlib.sha256(SOURCE.read_bytes()).hexdigest() == "c91cd49a34bdea7bed5642c1ec9eadf92eb3ce474d6f4fc006c8dc17b3ef63b6"

bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.wm.stl_import(filepath=str(SOURCE))
shell = bpy.context.object
shell.name = "OpenPocket"
mesh = shell.data
assert len(mesh.polygons) == 43688
assert all(abs(value - nominal) < .001 for value, nominal in zip(shell.dimensions, (80, 48, 12.6)))
tree = BVHTree.FromPolygons([v.co for v in mesh.vertices], [tuple(f.vertices) for f in mesh.polygons],
                            all_triangles=True)


def surface_z(x, y, below=False):
    hit = tree.ray_cast((x, y, -20 if below else 20), (0, 0, 1 if below else -1))
    assert hit[0] is not None
    return hit[0].z


for x in (-21, 21):
    for y in (-13, 13):
        # Follow the actual height discontinuity outwards along 16 rays.
        assert abs(surface_z(x, y) + 2.1) < .001
        assert abs(surface_z(x, y, True) + 3) < .001
        radii = []
        for i in range(16):
            a = math.pi * i / 8
            low, high = 0, 5.5
            assert abs(surface_z(x + high * math.cos(a), y + high * math.sin(a))) < .001
            for _ in range(17):
                r = (low + high) / 2
                if surface_z(x + r * math.cos(a), y + r * math.sin(a)) < -1:
                    low = r
                else:
                    high = r
            radii.append(low)
        assert all(abs(radius - 5.15) < .003 for radius in radii)
        print("Pocket", x, y, "radial range", round(min(radii), 4), round(max(radii), 4))
print("OpenPocket reference checks passed")

if "--write" in sys.argv:
    for face in mesh.polygons:
        face.use_smooth = True
    mesh.set_sharp_from_angle(angle=math.radians(32))
    mesh.transform(Matrix.Scale(.001, 4))
    mat = bpy.data.materials.new("Satin alloy")
    mat.use_nodes = True
    surface = mat.node_tree.nodes.get("Principled BSDF")
    surface.inputs["Base Color"].default_value = (.18, .24, .29, 1)
    surface.inputs["Metallic"].default_value = .52
    surface.inputs["Roughness"].default_value = .42
    mesh.materials.append(mat)
    bpy.ops.export_scene.gltf(filepath=str(OUTPUT), export_format="GLB", export_yup=True,
                              export_animations=False, export_cameras=False, export_lights=False)
else:
    # Compare the visual conversion with the source dimensions.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=str(OUTPUT))
    node = bpy.data.objects["OpenPocket"]
    assert len(node.data.polygons) == 43688
    assert all(abs(v * 1000 - n) < .002 for v, n in zip(node.dimensions, (80, 48, 12.6)))

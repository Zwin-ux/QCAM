"""Make the reusable machine components with Blender, then export metres to glTF.

Run with --background --factory-startup. Only the visual components live here.
All drawing dimensions below are mm in the desktop view's X, up, front axes.
"""
from math import cos, sin, pi
from pathlib import Path

import bpy
from mathutils import Matrix

TARGET = Path(__file__).resolve().parents[1] / "desktop" / "models" / "cell.glb"
bpy.ops.wm.read_factory_settings(use_empty=True)
batch = []


def finish(name, rgb, metal, roughness):
    material = bpy.data.materials.new(name)
    material.diffuse_color = tuple((v / 255) ** 2.2 for v in bytes.fromhex(rgb)) + (1,)
    material.metallic = metal
    material.roughness = roughness
    material.use_backface_culling = True
    material.use_nodes = True
    surface = material.node_tree.nodes.get("Principled BSDF")
    surface.inputs["Base Color"].default_value = material.diffuse_color
    surface.inputs["Metallic"].default_value = metal
    surface.inputs["Roughness"].default_value = roughness
    return material


cast = finish("Cast graphite", "263e47", .33, .46)
paint = finish("Porcelain enamel", "bdc8c9", .24, .31)
grip = finish("Nitrided steel", "39454d", .55, .35)
steel = finish("Bright steel", "95a1ab", .74, .35)
satin = finish("Ground slide", "73848d", .58, .44)
black = finish("Recess", "10191d", .17, .59)
copper = finish("Bronze seat", "ba8644", .54, .33)
trim = finish("Turquoise enamel", "4faaa5", .24, .32)


def shape(obj, material, radius):
    obj.data.materials.append(material)
    if radius:
        mod = obj.modifiers.new("Machined edge", 'BEVEL')
        mod.width = radius
        mod.segments = 3
        mod.harden_normals = True
        obj.modifiers.new("Face normals", 'WEIGHTED_NORMAL')
    batch.append(obj)
    return obj


def position(x, up, front):
    return (x, -front, up)


def block(at, size, material, bevel=.35, angle=0):
    bpy.ops.mesh.primitive_cube_add(size=1, location=position(*at))
    obj = bpy.context.object
    obj.data.transform(Matrix.Diagonal((size[0], size[2], size[1], 1)))
    obj.rotation_euler.z = angle
    return shape(obj, material, bevel)


def drum(at, radius, length, material, bevel=.25, axis="up", n=48, end=None):
    rotation = {"up": (0, 0, 0), "x": (0, pi / 2, 0), "z": (pi / 2, 0, 0)}[axis]
    bpy.ops.mesh.primitive_cone_add(vertices=n, radius1=radius, radius2=end or radius,
                                    depth=length, location=position(*at), rotation=rotation)
    obj = bpy.context.object
    if n > 8:
        for face in obj.data.polygons:
            face.use_smooth = len(face.vertices) == 4
    return shape(obj, material, min(bevel, length * .35))


def seal(name):
    # One static mesh per moving component, with shared materials.
    bpy.ops.object.select_all(action="DESELECT")
    for obj in batch:
        obj.select_set(True)
    bpy.context.view_layer.objects.active = batch[0]
    bpy.ops.object.convert(target="MESH")
    bpy.ops.object.join()
    part = bpy.context.object
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    part.name = name
    part.data.name = name
    part.data.transform(Matrix.Scale(.001, 4))
    batch.clear()


def screw(x, y, z, r):
    drum((x, y, z), r, .25, black, 0, n=24)
    drum((x, y + .25, z), r * .82, .7, steel, .16, n=24)
    drum((x, y + .62, z), r * .43, .06, black, 0, n=6)


def vise():
    block((-38, -56, 0), (198, 11, 86), cast, 2)
    block((-38, -50.7, 0), (191, .6, 79), grip, .2)
    block((-38, -45, 0), (146, 12, 80), cast, 1.4)
    for sign in [-1, 1]:
        block((-38, -39.6, sign * 26), (146, 1.6, 21), black)
        block((-38, -34, sign * 26), (142, 10, 19), satin, .75)
        block((-38, -27.5, sign * 26), (98, 3, 7), steel)
        for x in [-123, 47]:
            screw(x, -50.35, sign * 29, 5.6)
        for x in [-93, 17]:
            drum((x, -45, 40 * sign), 3.5, .7, grip, .2, "z")
            drum((x, -45, 40.4 * sign), 1.65, .2, black, 0, "z", 6)
    drum((-38, -34, 0), 5, 170, grip, .2, "x")
    for i in range(33):
        drum((-85 + i * 3, -34, 0), 5.4, 1.45, satin, .25, "x", 20)
    for x, radius, length, mat in [(39, 10, 7, grip), (44, 8.5, 3, copper), (53, 8, 16, steel),
                                   (61, 8.5, 3, grip), (67, 6.4, 11, satin)]:
        drum((x, -35, 0), radius, length, mat, .5, "x", 6 if x == 67 else 48)
    block((-38, -45, 40), (56, 7, .65), grip, .25)
    for i in range(-12, 13):
        height = 4 if i % 5 == 0 else 2
        block((-38 + 2 * i, -42.5 - height / 2, 40.4), (.34, height, .08), steel, 0)
    seal("Vise")


def spindle():
    # Holder nose at local zero. Nominal OD 34, scaled radially in Godot.
    for y, r, length, mat in [
        (1, 17, 2, steel), (7.5, 17, 11, grip), (13.5, 16.9, 1, steel),
        (18.4, 12.75, 2, black), (23.5, 13.35, 9, satin),
        (28.8, 17, 2.4, grip), (31, 15.4, 2, black), (33, 17, 2, steel),
        (39, 11.8, 10, grip), (44, 14, 2, satin)
    ]:
        drum((0, y, 0), r, length, mat, .3, n=80)
    drum((0, 16, 0), 16.95, 4, satin, .22, n=80, end=13)
    for i in range(12):
        a = i * pi / 6
        block((16.78 * sin(a), 8, 16.78 * cos(a)), (2.55, 8, .24), black, .1, a)
    seal("Collet")
    drum((0, 49, 0), 22.5, 8, steel, .7, n=80, end=28)
    for y, r, length, mat in [(54, 28, 2, black), (58, 29, 6, grip), (62, 28, 2, black),
                               (68, 29, 10, cast), (74, 29, 2, trim), (81, 29, 12, grip),
                               (88, 28, 2, black), (136, 29, 94, satin)]:
        drum((0, y, 0), r, length, mat, .45, n=80)
    for i in range(8):
        a = i * pi / 4
        block((28.85 * sin(a), 68, 28.85 * cos(a)), (3, 5, .3), black, .12, a)
    seal("Spindle")


def link(name, length, r):
    drum((length / 2, 0, 0), r, length - 5, paint, 2, "x", end=r * .77)
    block((length / 2, 0, 0), (length - 20, 1.72 * r, r * 1.62), paint, r * .48)
    for s in (-1, 1):
        block((length * .52, 0, s * r * .875), (length * .56, r * .69, r * .18), grip, .9)
        block((length * .52, 0, s * r * .974), (length * .44, .8, .14), trim, .05)
        for x in (.28, .76):
            drum((length * x, 0, s * r * .98), .95, .3, steel, .1, "z", 12)
    for radius, span, mat in [(1.34, 24, paint), (1.13, 26, grip), (1, 28, satin),
                              (.86, 29, paint), (.59, 30, grip), (.42, 31, trim)]:
        drum((0, 0, 0), r * radius, span, mat, .55, "z")
    for i in range(8):
        a = i * pi / 4
        drum((cos(a) * r * .72, sin(a) * r * .72, 14.55), 1, .3, black, .1, "z", 6)
    seal(name)


vise()
spindle()
link("Upper", 119, 14)
link("Forearm", 112, 11)
bpy.ops.export_scene.gltf(filepath=str(TARGET), export_format="GLB", export_yup=True,
                          export_animations=False, export_cameras=False, export_lights=False)

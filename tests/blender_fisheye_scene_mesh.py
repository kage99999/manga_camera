"""Run each case in a disposable factory-startup Blender process."""
import importlib
from pathlib import Path
import sys
import tempfile

import bpy
from array import array

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root.parent))
engine = importlib.import_module(root.name + '.gyogan_camera')
mode, when = sys.argv[-2:]
if when == 'history':
    sys.path.insert(0, str(root / 'tests'))
    from blender_fisheye_regression import FisheyeRegression
    from blender_regression import c
    FisheyeRegression.setUpClass()
else:
    engine.register(register_panel=False)
w = bpy.context.window
a = w.scene
obj = a.objects['Cube']
obj.location.x = 1
a.camera.location = (0, 0, 8)
a.camera.rotation_euler = (0, 0, 0)
a.gyogan.camera = a.camera
a.gyogan.enabled = True
a.gyogan.subdivision = 'SIMPLE'


def geometry(scene, source):
    w.scene = scene
    bpy.context.view_layer.update()
    evaluated = source.evaluated_get(bpy.context.evaluated_depsgraph_get())
    return [tuple(round(n, 4) for n in v.co) for v in evaluated.data.vertices]


def add():
    assert bpy.ops.gyogan.add_targets(split_shared=True) == {'FINISHED'}


def silhouette(scene):
    scene.render.engine = 'CYCLES'
    scene.cycles.device = 'CPU'
    scene.cycles.samples = 1
    scene.render.film_transparent = True
    scene.render.resolution_percentage = 100
    scene.render.resolution_x = scene.render.resolution_y = 64
    with tempfile.TemporaryDirectory(dir=root / 'dist') as folder:
        path = str(Path(folder) / 'image.png')
        scene.render.filepath = path
        bpy.ops.render.render(scene=scene.name, write_still=True)
        image = bpy.data.images.load(path)
        pixels = array('f', [0]) * len(image.pixels)
        image.pixels.foreach_get(pixels)
        bpy.data.images.remove(image)
        alpha = pixels[3::4]
        assert min(alpha) != max(alpha)
        return alpha


if when == 'rig':
    bpy.ops.object.armature_add()
    rig = bpy.context.object
    bone = rig.pose.bones[0]
    obj.vertex_groups.new(name=bone.name).add(list(range(len(obj.data.vertices))), 1, 'REPLACE')
    obj.modifiers.new('Skin', 'ARMATURE').object = rig
    engine.setup_armature(a, rig)
    engine.targets.reconcile(a)
    orig = a.gyogan.targets[0]
    ids = [(block.name, block.as_pointer()) for block in (orig.calculator, orig.output_rig, orig.outputs[0].output)]
    hidden = obj.hide_render
    bpy.ops.scene.new(type=mode)
    b = w.scene
    assert bpy.ops.gyogan.separate_scene_mesh() == {'CANCELLED'}
    expected = {'FINISHED'} if mode == 'FULL_COPY' else {'CANCELLED'}
    assert bpy.ops.gyogan.remove_all() == expected
    assert all(bpy.data.objects[name].as_pointer() == pointer for name, pointer in ids)
    assert obj.hide_render == hidden and orig.output_rig
    print('RIG PROTECTION OK', mode)
    sys.exit(0)

if when in {'after', 'clear', 'bounds', 'history', 'render'}:
    add()
    if when == 'history':
        a.gyogan.target_collection = obj.users_collection[0]
        stock = {'fisheye_state': c.fisheye_stock.capture(a)}
    if when == 'bounds':
        a.gyogan.effect_scope = 'CAMERA'
        engine.targets.reconcile(a)
        assert a.gyogan.targets[0].bounds_object
    engine.presets.create(a, name='Sword')

before = geometry(a, obj)
mods = [m.as_pointer() for m in obj.modifiers]
assert bpy.ops.scene.new(type=mode) == {'FINISHED'}
b = w.scene
if when == 'clear':
    assert bpy.ops.gyogan.remove_all() == {'FINISHED'}
    assert not b.gyogan.enabled and not b.gyogan.manual_targets
    assert geometry(a, obj) == before and [m.as_pointer() for m in obj.modifiers] == mods
    assert a.gyogan.presets[0].entries[0].source == obj
    print('DIRECT CLEAR OK', mode)
    sys.exit(0)
if when in {'after', 'bounds', 'history', 'render'}:
    assert engine.scene_mesh.locked(b)
    assert bpy.ops.gyogan.remove_target() == {'CANCELLED'}
    w.scene = a
    assert bpy.ops.gyogan.remove_all() == {'CANCELLED'}
    w.scene = b
    if when == 'history':
        bpy.ops.ed.undo_push(message='copied')
    assert bpy.ops.gyogan.separate_scene_mesh() == {'FINISHED'}
    assert not engine.scene_mesh.locked(a)
else:
    add()
local = b.gyogan.manual_targets[0].source
if when == 'history':
    an, bn = a.name, b.name
    bpy.ops.ed.undo_push(message='separated')
    assert bpy.ops.ed.undo() == {'FINISHED'}
    assert engine.scene_mesh.locked(bpy.data.scenes[bn])
    assert bpy.ops.ed.redo() == {'FINISHED'}
    with tempfile.TemporaryDirectory(dir=root / 'dist') as folder:
        path = str(Path(folder) / 'isolated.blend')
        bpy.context.preferences.filepaths.file_preview_type = 'NONE'
        bpy.ops.wm.save_as_mainfile(filepath=path)
        bpy.ops.wm.open_mainfile(filepath=path)
    w = bpy.context.window
    a, b = bpy.data.scenes[an], bpy.data.scenes[bn]
    obj = a.gyogan.manual_targets[0].source
    local = b.gyogan.manual_targets[0].source
    assert b.gyogan.presets[0].entries[0].source == local != obj
    plan = c.fisheye_stock.prepare(b, b.camera, stock)
    assert plan['resolved']['entries'] == [(local, 'MESH')]
    assert plan['resolved']['target_collection'] in local.users_collection
    c.fisheye_stock.apply(b, b.camera, plan)
    engine.targets.reconcile(b)
    mods = [m.as_pointer() for m in obj.modifiers]
assert local != obj
assert (local.data == obj.data) == (mode == 'LINK_COPY')
assert local.name in b.objects and obj.name not in b.objects
assert local.name not in a.objects and obj.name in a.objects
assert len([m for m in local.modifiers if m.type == 'NODES']) == 1
if when in {'after', 'bounds'}:
    assert b.gyogan.presets[0].entries[0].source == local
    assert a.gyogan.presets[0].entries[0].source == obj
    assert b.gyogan.targets[0].token != a.gyogan.targets[0].token
    assert b.gyogan.targets[0].node_group != a.gyogan.targets[0].node_group
b.gyogan.strength = 2.5
warped = geometry(b, local)
assert geometry(a, obj) == before
w.scene = b
if when == 'render':
    mask_a, mask_b = silhouette(a), silhouette(b)
    assert mask_a != mask_b
assert bpy.ops.gyogan.remove_all() == {'FINISHED'}
if when == 'render':
    assert silhouette(a) == mask_a and silhouette(b) != mask_b
assert not local.modifiers
assert geometry(b, local) != warped
assert geometry(a, obj) == before
assert [m.as_pointer() for m in obj.modifiers] == mods
print('SCENE MESH OK', mode, when)
if when == 'history':
    FisheyeRegression.tearDownClass()

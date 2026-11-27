"""Manual registration from grouping parents, in a disposable Blender scene."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from blender_fisheye_regression import FisheyeRegression, bpy, engine


class ParentTargets(FisheyeRegression):
    def setUp(self):
        super().setUp()
        self.settings.scope = 'SELECTED'
        self.settings.mode = 'MESH'

    def obj(self, name, data=None, parent=None):
        obj = bpy.data.objects.new(name, data)
        self.scene.collection.objects.link(obj)
        obj.parent = parent
        return obj

    def select(self, *objects):
        bpy.context.view_layer.update()
        for obj in list(bpy.context.selected_objects):
            obj.select_set(False)
        for obj in objects:
            obj.select_set(True)
        bpy.context.view_layer.objects.active = objects[0]

    def entries(self):
        return {(t.source, t.kind) for t in self.settings.manual_targets}

    def test_overlapping_roots_register_descendants_only_once(self):
        root = self.obj('GroupRoot')
        branch = self.obj('GroupRig', bpy.data.armatures.new('GroupBones'), root)
        a, b, c = [self.new_mesh('GroupMesh' + suffix) for suffix in 'ABC']
        a.parent, b.parent, c.parent = root, branch, b
        self.new_mesh('GroupUnrelated')
        curve = self.obj('GroupCurve', bpy.data.curves.new('GroupSpline', 'CURVE'), root)
        helper = self.new_mesh('GroupOwned')
        helper.parent = root
        helper[engine.OWNER] = 'test-helper'
        other = bpy.data.scenes.new('GroupOtherScene')
        foreign = bpy.data.objects.new('GroupForeign', a.data.copy())
        other.collection.objects.link(foreign)
        foreign.parent = root
        self.select(root)
        self.assertEqual(set(engine.collect_candidates(bpy.context)), {a, b, c})
        self.select(root, branch, a)
        self.assertEqual(bpy.ops.gyogan.add_targets(), {'FINISHED'})
        self.assertEqual(self.entries(), {(obj, 'MESH') for obj in (a, b, c)})
        self.assertEqual(len(self.settings.manual_targets), 3)
        self.assertEqual(set(bpy.context.selected_objects), {root, branch, a})
        self.assertEqual(bpy.context.view_layer.objects.active, root)
        self.assertEqual(bpy.ops.gyogan.add_targets(), {'CANCELLED'})
        self.assertEqual(len(self.settings.manual_targets), 3)
        self.select(curve)
        self.assertEqual(engine.collect_candidates(bpy.context), [curve])

    def test_mesh_selection_and_collection_do_not_expand_parents(self):
        root = self.obj('CollectionGroup')
        mesh, grandson = self.new_mesh('CollectionMesh'), self.new_mesh('CollectionGrandchild')
        mesh.parent, grandson.parent = root, mesh
        group = bpy.data.collections.new('RegistrationBoundary')
        self.scene.collection.children.link(group)
        group.objects.link(root)
        self.select(mesh)
        self.assertEqual(engine.collect_candidates(bpy.context), [mesh])
        self.settings.scope = 'COLLECTION'
        self.settings.target_collection = group
        self.assertEqual(engine.collect_candidates(bpy.context), [])

    def test_rig_skin_and_bone_parent_are_not_double_deformed(self):
        group = self.obj('CharacterGroup')
        rig = self.obj('CharacterRig', bpy.data.armatures.new('CharacterBones'), group)
        self.select(rig)
        bpy.ops.object.mode_set(mode='EDIT')
        bone = rig.data.edit_bones.new('Bone')
        bone.head, bone.tail = (0, 0, 0), (0, 1, 0)
        bpy.ops.object.mode_set(mode='OBJECT')
        skin, prop = self.new_mesh('Body'), self.new_mesh('Hat')
        skin.parent = rig
        skin.vertex_groups.new(name='Bone').add([0, 1, 2], 1, 'REPLACE')
        skin.modifiers.new('Skin', 'ARMATURE').object = rig
        prop.parent, prop.parent_type, prop.parent_bone = rig, 'BONE', 'Bone'
        self.select(rig)
        self.assertEqual(set(engine.collect_candidates(bpy.context)), {skin, prop})
        self.settings.mode = 'ARMATURE'
        self.assertEqual(set(engine.collect_candidates(bpy.context)), {rig, prop})
        self.select(group)
        self.assertEqual(bpy.ops.gyogan.add_targets(), {'FINISHED'})
        expected = {(rig, 'ARMATURE'), (prop, 'MESH')}
        self.assertEqual(self.entries(), expected)
        self.assertEqual(set(bpy.context.selected_objects), {group})
        self.assertEqual(set(engine.presets.snapshot(self.scene)['entries']), expected)
        entries = self.item()['fisheye_state']['entries']
        self.assertEqual({(e['name'], e['kind']) for e in entries},
                         {(rig.name, 'ARMATURE'), (prop.name, 'MESH')})
        self.assertEqual({(t.source, t.kind) for t in self.settings.targets}, expected)
        rig_target = next(t for t in self.settings.targets if t.kind == 'ARMATURE')
        self.assertEqual({entry.source for entry in rig_target.outputs}, {skin})
        self.settings.mode = 'MESH'
        self.select(rig)
        self.assertEqual(engine.collect_candidates(bpy.context), [])
        self.assertEqual(bpy.ops.gyogan.remove_target(), {'FINISHED'})
        self.assertFalse(self.entries())
        self.assertTrue(all(o.name in self.scene.objects for o in (rig, prop, skin)))

    def test_rigid_parent_only_and_external_rig_boundary(self):
        rig = self.obj('GroupingRig', bpy.data.armatures.new('GroupingBones'))
        accessory = self.new_mesh('GroupingAccessory')
        accessory.parent = rig
        self.settings.mode = 'ARMATURE'
        self.select(rig)
        self.assertEqual(bpy.ops.gyogan.add_targets(), {'FINISHED'})
        self.assertEqual(self.entries(), {(accessory, 'MESH')})
        group = self.obj('ExternalRoot')
        external = self.obj('ExternalRig', bpy.data.armatures.new('ExternalBones'))
        mesh = self.new_mesh('ExternalSkin')
        mesh.parent = group
        mesh.modifiers.new('ExternalBinding', 'ARMATURE').object = external
        self.select(group)
        self.assertEqual(engine.collect_candidates(bpy.context), [mesh])

    def test_named_targets_shared_across_presets_but_edits_are_isolated(self):
        p, s = engine.presets, self.settings
        root, other = self.obj('PresetGroup'), self.obj('UnrelatedGroup')
        a, b, c = [self.new_mesh('PresetMesh' + k) for k in 'ABC']
        a.parent, b.parent = root, a
        named = p.create(self.scene, name='Sword', empty=True).uuid
        saved_json = p._find(s, named).settings_json
        s.strength = 2
        self.select(root)
        self.assertEqual(bpy.ops.gyogan.add_targets(), {'FINISHED'})
        self.assertEqual(p._find(s, named).settings_json, saved_json)
        def sources(preset_id):
            return {e.source for e in p._find(s, preset_id).entries}
        self.assertEqual(sources(named), {a, b})
        s.preset_choice = 'NONE'
        self.assertEqual({o for o, _ in self.entries()}, {a, b})
        self.select(c)
        self.assertEqual(bpy.ops.gyogan.add_targets(), {'FINISHED'})
        second = p.create(self.scene, name='SwordAndShield').uuid
        self.assertEqual(sources(second), {a, b, c})
        self.assertEqual(sources(named), {a, b})
        self.select(other)
        self.assertEqual(bpy.ops.gyogan.remove_target(), {'CANCELLED'})
        self.assertEqual(sources(second), {a, b, c})
        self.select(root)
        self.assertEqual(bpy.ops.gyogan.remove_target(), {'FINISHED'})
        self.assertEqual(sources(second), {c})
        self.assertEqual(bpy.ops.gyogan.add_targets(), {'FINISHED'})
        self.assertEqual(sources(second), {a, b, c})
        s.active_index = next(i for i,t in enumerate(s.manual_targets) if t.source == a)
        self.assertEqual(bpy.ops.gyogan.remove_target(row_only=True), {'FINISHED'})
        self.assertEqual(sources(second), {b, c})
        s.preset_choice = named
        engine.targets.reconcile(self.scene)
        self.assertEqual({t.source for t in s.targets if t.active}, {a, b})
        self.assertEqual(sum(m.type == 'NODES' for m in b.modifiers), 1)
        self.assertEqual(bpy.ops.gyogan.remove_all(), {'FINISHED'})
        self.assertFalse(sources(named))
        self.assertEqual(sources(second), {b, c})
        s.preset_choice = second
        self.assertEqual({o for o, _ in self.entries()}, {b, c})
        s.preset_choice = 'NONE'
        self.assertEqual(bpy.ops.gyogan.remove_all(), {'FINISHED'})
        self.assertEqual(sources(second), {b, c})
        self.assertTrue(all(obj.name in self.scene.objects for obj in (root, a, b, c)))


if __name__ == '__main__':
    suite = unittest.TestSuite(ParentTargets(name) for name in ParentTargets.__dict__ if name.startswith('test_'))
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise SystemExit(1)

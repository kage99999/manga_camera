"""Compositor output preflight in an isolated Blender process."""
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import blender_regression as base

bpy, x = base.bpy, base.x
base.Regression.setUpClass()
case = base.Regression()
case.setUp()
scene = case.scene
folder = str(base.Regression.folder)
case.manager.output_folder_path = folder
tree = bpy.data.node_groups.new('Output preflight', 'CompositorNodeTree')
if hasattr(scene, 'compositing_node_group'):
    scene.compositing_node_group = tree
else:
    scene.use_nodes = True
    tree = scene.node_tree
node = tree.nodes.new('CompositorNodeOutputFile')
render = tree.nodes.new('CompositorNodeRLayers')
if hasattr(node, 'directory'):
    node.file_output_items.new('RGBA', 'Image')
    node.directory = folder
    node.file_name = 'nested/frame_'
else:
    node.base_path = folder
    node.file_slots[0].path = 'nested/frame_'
tree.links.new(render.outputs['Image'], node.inputs[0])
assert x._output_path_conflict(scene, folder) is None
with patch.object(x, '_report_status', side_effect=AssertionError('render started')):
    other = str(Path(folder).parent / 'other-output')
    if hasattr(node, 'directory'):
        node.directory = other
    else:
        node.base_path = other
    assert x._output_path_conflict(scene, folder)
    assert bpy.ops.camera.render_with_xmp() == {'CANCELLED'}
    node.mute = True
    assert x._output_path_conflict(scene, folder) is None
    node.mute = False
    scene.render.use_compositing = False
    assert x._output_path_conflict(scene, folder) is None
    scene.render.use_compositing = True
    assert x._output_path_conflict(scene, '') is None
base.Regression.tearDownClass()
print('XMP OUTPUT PREFLIGHT OK')

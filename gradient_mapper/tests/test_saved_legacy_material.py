"""Regression: an existing .blend with a legacy Emission surface is repaired."""
import pathlib
import sys
import tempfile

import bpy
import bmesh

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
import gradient_mapper as gm

image = bpy.data.images.new('Cronolith_Level.png', width=8, height=8)
image.pack()
name = 'GM | Cronolith_Level.png.001'


def old_material(name, tagged=False):
    mat = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    if tagged:
        mat['gm_material'] = True
    elif 'gm_material' in mat:
        del mat['gm_material']
    mat.use_nodes = True
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    nodes.clear()
    tex = nodes.new('ShaderNodeTexImage')
    tex.name = 'Renamed old atlas'
    tex.image = image
    uv = nodes.new('ShaderNodeUVMap')
    uv.uv_map = 'GradientUV'
    links.new(uv.outputs['UV'], tex.inputs['Vector'])
    emission = nodes.new('ShaderNodeEmission')
    links.new(tex.outputs['Color'], emission.inputs['Color'])
    out = nodes.new('ShaderNodeOutputMaterial')
    links.new(emission.outputs[0], out.inputs['Surface'])
    return mat


def check(name):
    mat = bpy.data.materials[name]
    assert mat.get('gm_material')
    nodes = mat.node_tree.nodes
    shaders = [n for n in nodes if any(s.type == 'SHADER' for s in n.outputs)]
    assert len(shaders) == 1 and shaders[0].type == 'BSDF_PRINCIPLED'
    bsdf = shaders[0]
    assert not bsdf.inputs['Emission Strength'].is_linked
    assert bsdf.inputs['Emission Strength'].default_value == 0
    assert bsdf.inputs['Base Color'].links[0].from_node.type == 'TEX_IMAGE'
    assert bsdf.inputs['Base Color'].links[0].from_node.image.name == 'Cronolith_Level.png'
    for output in (n for n in nodes if n.type == 'OUTPUT_MATERIAL'):
        assert output.inputs['Surface'].links[0].from_node == bsdf
    assert all(n.uv_map == 'UVMap' for n in nodes if n.type == 'UVMAP')
    return mat


# Reproduce the screenshot with an untagged, duplicated GM name and renamed
# atlas texture, and a preexisting GradientUV layer.
mat = old_material(name)
obj = bpy.context.object
obj.data.materials.clear()
obj.data.materials.append(mat)
unrelated = old_material('Unrelated emission')
obj.data.materials.append(unrelated)
legacy = obj.data.uv_layers.new(name='GradientUV')
mode = obj.data.attributes.new(name=gm.MODE, type='INT', domain='CORNER')
# Adding a custom-data attribute can invalidate prior UV RNA references.
legacy = obj.data.uv_layers['GradientUV']
before = [tuple(item.uv) for item in obj.data.uv_layers['UVMap'].data]
for i, item in enumerate(legacy.data):
    item.uv = (.25, .5)
    mode.data[i].value = 2 if i % 2 == 0 else 0

# Enabling the add-on repairs already loaded materials without a manual apply.
gm.register()
check(name)
assert [n for n in unrelated.node_tree.nodes if n.type == 'EMISSION']
assert len(obj.data.materials) == 2  # file-open repair is not material assignment
assert list(obj.data.uv_layers.keys()) == ['UVMap']
after = [tuple(item.uv) for item in obj.data.uv_layers['UVMap'].data]
assert all(after[i] == ((.25, .5) if i % 2 == 0 else before[i]) for i in range(len(after)))

# Recreate old material in a saved file; persistent load handler must repair
# it and other unselected legacy duplicates immediately on opening the file.
mat = old_material(name)
duplicate = old_material('GM | Cronolith_Level.png.002', tagged=True)
duplicate.use_fake_user = True
legacy = obj.data.uv_layers.new(name='GradientUV')
for i, item in enumerate(legacy.data):
    item.uv = (.75, .25)
with tempfile.TemporaryDirectory() as tmp:
    path = str(pathlib.Path(tmp) / 'legacy_gradient.blend')
    bpy.ops.wm.save_as_mainfile(filepath=path)
    bpy.ops.wm.open_mainfile(filepath=path)
    check(name)
    check('GM | Cronolith_Level.png.002')
    assert any(n.type == 'EMISSION' for n in bpy.data.materials['Unrelated emission'].node_tree.nodes)
    obj = bpy.context.object
    assert list(obj.data.uv_layers.keys()) == ['UVMap']
    after = [tuple(item.uv) for item in obj.data.uv_layers['UVMap'].data]
    assert all(after[i] == ((.75, .25) if i % 2 == 0 else before[i]) for i in range(len(after)))
    # Explicit material assignment consolidates the mesh to one slot.
    bpy.context.scene.gradient_mapper.image = bpy.data.images['Cronolith_Level.png']
    bpy.ops.object.mode_set(mode='EDIT')
    bpy.ops.mesh.select_all(action='SELECT')
    assert bpy.ops.gm.assign_material_selected() == {'FINISHED'}
    bm = bmesh.from_edit_mesh(obj.data)
    assert len(obj.data.materials) == 1
    assert all(face.material_index == 0 for face in bm.faces)
    assert list(bm.loops.layers.uv.keys()) == ['UVMap']
    check(obj.data.materials[0].name)
    bpy.ops.object.mode_set(mode='OBJECT')

gm.unregister()
assert gm.repair_gradient_materials_on_load not in bpy.app.handlers.load_post
print('LEGACY EMISSION MATERIAL LOAD REGRESSION PASSED')

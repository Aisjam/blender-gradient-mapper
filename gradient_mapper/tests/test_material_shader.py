"""Regression tests for the generated and migrated gradient atlas shader."""
import pathlib
import sys

import bpy
import bmesh

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
import gradient_mapper as gm

gm.register()
s = bpy.context.scene.gradient_mapper
assert bpy.ops.gm.generate_map() == {'FINISHED'}
image = s.image
obj = bpy.context.object
obj.data.materials.clear()
bpy.ops.object.mode_set(mode='EDIT')
bm = bmesh.from_edit_mesh(obj.data)
bm.faces.ensure_lookup_table()
for face in bm.faces:
    face.select_set(False)
bm.faces[0].select_set(True)
bm.select_flush_mode()
assert bpy.ops.gm.apply_material(profile='Diffuse') == {'FINISHED'}
bm = bmesh.from_edit_mesh(obj.data)
uv = bm.loops.layers.uv.get(gm.UV_NAME)
face = next(f for f in bm.faces if f.select)
other = next(f for f in bm.faces if not f.select)
original_uvs = [tuple(loop[uv].uv) for loop in face.loops]
mat = obj.data.materials[0]
assert mat.get('gm_material')
assert face.material_index == 0
assert other.material_index == 0
assert len(obj.data.materials) == 1
assert list(bm.loops.layers.uv.keys()) == ['UVMap']
nodes, links = mat.node_tree.nodes, mat.node_tree.links
tex = nodes.get('Gradient Map')
out = next(node for node in nodes if node.type == 'OUTPUT_MATERIAL')
assert tex.image == image
assert tex.interpolation == 'Linear'
assert tex.extension == 'EXTEND'
assert tex.inputs['Vector'].links[0].from_node.uv_map == gm.UV_NAME


def check_principled():
    bsdf = next(node for node in nodes if node.type == 'BSDF_PRINCIPLED')
    shader_nodes = [node for node in nodes if any(socket.type == 'SHADER' for socket in node.outputs)]
    assert shader_nodes == [bsdf]
    assert bsdf.inputs['Base Color'].links[0].from_socket == tex.outputs['Color']
    for output in (node for node in nodes if node.type == 'OUTPUT_MATERIAL'):
        assert output.inputs['Surface'].links[0].from_socket == bsdf.outputs['BSDF']
        assert not output.inputs['Volume'].is_linked
    assert not bsdf.inputs['Emission Strength'].is_linked
    assert not bsdf.inputs['Emission Color'].is_linked
    assert bsdf.inputs['Emission Strength'].default_value == 0.0
    assert tuple(bsdf.inputs['Emission Color'].default_value) == (0.0, 0.0, 0.0, 1.0)
    return bsdf


# New materials use Principled BSDF with the atlas as Base Color.
bsdf = check_principled()
assert len(nodes) == 4 and len(links) == 3

# Recreate a legacy emission graph with extra nodes, a mix and an alternate
# renderer output. The old migration guard skipped such graphs.
nodes.remove(bsdf)
legacy = nodes.new('ShaderNodeEmission')
legacy.location = (0, 0)
out.location = (220, 0)
links.new(tex.outputs['Color'], legacy.inputs['Color'])
custom = nodes.new('ShaderNodeValue')
links.new(custom.outputs[0], legacy.inputs['Strength'])
diffuse = nodes.new('ShaderNodeBsdfDiffuse')
mix = nodes.new('ShaderNodeMixShader')
links.new(legacy.outputs[0], mix.inputs[1])
links.new(diffuse.outputs[0], mix.inputs[2])
links.new(mix.outputs[0], out.inputs['Surface'])
secondary = nodes.new('ShaderNodeOutputMaterial')
secondary.target = 'CYCLES'
links.new(legacy.outputs[0], secondary.inputs['Surface'])

# Reapplying upgrades even a customized legacy graph in-place.
assert bpy.ops.gm.assign_material_selected() == {'FINISHED'}
assert obj.data.materials[0] == mat
assert [tuple(loop[uv].uv) for loop in face.loops] == original_uvs
bsdf = check_principled()
assert custom in list(nodes)
assert out.location.x == 330

# A Principled material with its emission inputs enabled is also repaired by
# normal profile application, not just the direct Assign Material operator.
bsdf.inputs['Roughness'].default_value = .73
bsdf.inputs['Emission Strength'].default_value = 2.0
links.new(tex.outputs['Color'], bsdf.inputs['Emission Color'])
links.new(custom.outputs[0], bsdf.inputs['Emission Strength'])
assert bpy.ops.gm.apply_material(profile='Diffuse') == {'FINISHED'}
assert obj.data.materials[0] == mat
assert check_principled() == bsdf
assert abs(bsdf.inputs['Roughness'].default_value - .73) < 1e-6

# Reused Principled materials retain user edits and the existing wrap behavior.
bsdf.inputs['Roughness'].default_value = .73
s.uv_boundary = 'REPEAT'
assert bpy.ops.gm.assign_material_selected() == {'FINISHED'}
assert check_principled() == bsdf
assert abs(bsdf.inputs['Roughness'].default_value - .73) < 1e-6
assert tex.extension == 'REPEAT'
assert [tuple(loop[uv].uv) for loop in face.loops] == original_uvs
assert len([m for m in bpy.data.materials if m.get('gm_material')]) == 1
assert face.material_index == 0
assert other.material_index == 0
assert len(obj.data.materials) == 1
assert list(bm.loops.layers.uv.keys()) == ['UVMap']

# The enforcement never modifies unrelated materials.
unrelated = bpy.data.materials.new('Unrelated emission')
unrelated.use_nodes = True
unrelated.node_tree.nodes.clear()
unrelated.node_tree.nodes.new('ShaderNodeEmission')
assert gm.shared_material(image) == mat
assert any(node.type == 'EMISSION' for node in unrelated.node_tree.nodes)

bpy.ops.object.mode_set(mode='OBJECT')
gm.unregister()
print("GRADIENT MATERIAL SHADER TESTS PASSED")

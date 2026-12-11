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
assert obj.data.materials[other.material_index] is None
nodes, links = mat.node_tree.nodes, mat.node_tree.links
tex = nodes.get('Gradient Map')
out = next(node for node in nodes if node.type == 'OUTPUT_MATERIAL')
assert tex.image == image
assert tex.interpolation == 'Linear'
assert tex.extension == 'EXTEND'
assert tex.inputs['Vector'].links[0].from_node.uv_map == gm.UV_NAME


def check_principled():
    bsdf = next(node for node in nodes if node.type == 'BSDF_PRINCIPLED')
    assert not any(node.type == 'EMISSION' for node in nodes)
    assert bsdf.inputs['Base Color'].links[0].from_socket == tex.outputs['Color']
    assert out.inputs['Surface'].links[0].from_socket == bsdf.outputs['BSDF']
    assert bsdf.inputs['Emission Strength'].default_value == 0.0
    return bsdf


# New materials use Principled BSDF with the atlas as Base Color.
bsdf = check_principled()
assert len(nodes) == 4 and len(links) == 3

# Recreate the original generated graph and confirm custom graphs are untouched.
nodes.remove(bsdf)
legacy = nodes.new('ShaderNodeEmission')
legacy.location = (0, 0)
out.location = (220, 0)
links.new(tex.outputs['Color'], legacy.inputs['Color'])
links.new(legacy.outputs[0], out.inputs['Surface'])
custom = nodes.new('ShaderNodeValue')
assert gm.shared_material(image) == mat
assert out.inputs['Surface'].links[0].from_node == legacy
nodes.remove(custom)

# Reapplying upgrades the original material in-place without changing UVs.
assert bpy.ops.gm.assign_material_selected() == {'FINISHED'}
assert obj.data.materials[0] == mat
assert [tuple(loop[uv].uv) for loop in face.loops] == original_uvs
bsdf = check_principled()
assert len(nodes) == 4 and len(links) == 3
assert out.location.x == 330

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
assert obj.data.materials[other.material_index] is None

bpy.ops.object.mode_set(mode='OBJECT')
gm.unregister()
print("GRADIENT MATERIAL SHADER TESTS PASSED")

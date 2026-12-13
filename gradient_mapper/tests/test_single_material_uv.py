"""Blender regressions: one BSDF material slot and no second generated UV."""
import pathlib
import sys

import bpy
import bmesh

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
import gradient_mapper as gm

gm.register()
settings = bpy.context.scene.gradient_mapper
assert bpy.ops.gm.generate_map() == {'FINISHED'}
assert gm.UV_NAME == 'UVMap'

obj = bpy.context.object
# Start with two old materials including an object-linked emission override.
obj.data.materials.clear()
for name in ('Old material', 'Other material'):
    obj.data.materials.append(bpy.data.materials.new(name))
for poly in obj.data.polygons:
    poly.material_index = poly.index % 2
override = bpy.data.materials.new('Old emission override')
override.use_nodes = True
override.node_tree.nodes.new('ShaderNodeEmission')
obj.material_slots[0].link = 'OBJECT'
obj.material_slots[0].material = override
bpy.ops.object.mode_set(mode='EDIT')
bm = bmesh.from_edit_mesh(obj.data)
bm.faces.ensure_lookup_table()
for face in bm.faces:
    face.select_set(False)
bm.faces[0].select_set(True)
bm.select_flush_mode()
selected = bm.faces[0]
other = bm.faces[1]
uv = bm.loops.layers.uv.get('UVMap')
original = [tuple(loop[uv].uv) for loop in other.loops]
assert len(bm.loops.layers.uv) == 1
# Staging a color before applying must not alter the existing ordinary UVMap.
before = [tuple(loop[uv].uv) for loop in selected.loops]
assert bpy.ops.gm.select_band(index=2) == {'FINISHED'}
assert [tuple(loop[uv].uv) for loop in selected.loops] == before
assert bpy.ops.gm.apply_material(profile='Diffuse') == {'FINISHED'}
assert len(obj.data.materials) == 1
assert obj.material_slots[0].link == 'DATA'
assert all(face.material_index == 0 for face in bm.faces)
mat = obj.data.materials[0]
assert mat.get('gm_material')
assert list(bm.loops.layers.uv.keys()) == ['UVMap']
assert [tuple(loop[uv].uv) for loop in other.loops] == original
mapped = [tuple(loop[uv].uv) for loop in selected.loops]

# Simulate a pre-v0.5.7 mesh with UVMap plus its separate GradientUV.
legacy = bm.loops.layers.uv.new('GradientUV')
uv = bm.loops.layers.uv.get('UVMap')
for loop, coord in zip(selected.loops, mapped):
    loop[legacy].uv = coord
    loop[uv].uv = (.01, .02)
for loop in other.loops:
    loop[legacy].uv = (.99, .99)
bmesh.update_edit_mesh(obj.data)
mat.node_tree.nodes.get('UV Map').uv_map = 'GradientUV'
assert bpy.ops.gm.assign_material_selected() == {'FINISHED'}
bm = bmesh.from_edit_mesh(obj.data)
uv = bm.loops.layers.uv.get('UVMap')
assert list(bm.loops.layers.uv.keys()) == ['UVMap']
assert [tuple(loop[uv].uv) for loop in selected.loops] == mapped
assert [tuple(loop[uv].uv) for loop in other.loops] == original
assert obj.data.materials[0] == mat and len(obj.data.materials) == 1
uv_nodes = [node for node in mat.node_tree.nodes if node.type == 'UVMAP']
assert len(uv_nodes) == 1 and uv_nodes[0].uv_map == 'UVMap'
assert any(node.type == 'BSDF_PRINCIPLED' for node in mat.node_tree.nodes)
assert all(node.type == 'BSDF_PRINCIPLED' for node in mat.node_tree.nodes
           if any(socket.type == 'SHADER' for socket in node.outputs))
bpy.ops.object.mode_set(mode='OBJECT')
assert len(obj.data.uv_layers) == 1
assert obj.data.uv_layers.active.name == 'UVMap'
assert obj.data.uv_layers['UVMap'].active_render

# Rename a single existing custom/legacy UV map instead of allocating a new
# layer; only create UVMap when the mesh has no UV map at all.
for original_name in ('AuthoredUV', 'GradientUV', None):
    bpy.ops.mesh.primitive_plane_add(size=2)
    mesh_obj = bpy.context.object
    if original_name is None:
        mesh_obj.data.uv_layers.remove(mesh_obj.data.uv_layers.active)
    else:
        mesh_obj.data.uv_layers.active.name = original_name
    bpy.ops.object.mode_set(mode='EDIT')
    bpy.ops.mesh.select_all(action='SELECT')
    assert bpy.ops.gm.apply_material(profile='Matte') == {'FINISHED'}
    bm = bmesh.from_edit_mesh(mesh_obj.data)
    assert list(bm.loops.layers.uv.keys()) == ['UVMap']
    assert len(mesh_obj.data.materials) == 1
    assert all(face.material_index == 0 for face in bm.faces)
    bpy.ops.object.mode_set(mode='OBJECT')
    assert list(mesh_obj.data.uv_layers.keys()) == ['UVMap']

gm.unregister()
print('SINGLE MATERIAL + UVMAP REGRESSION TESTS PASSED')

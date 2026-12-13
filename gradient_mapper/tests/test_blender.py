import sys, pathlib, math, tempfile
import bpy, bmesh
from mathutils import Vector
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[2]))
import gradient_mapper as gm
gm.register()
s=bpy.context.scene.gradient_mapper
assert s.bounds == 'SELECTION'
assert s.projection == 'TOP_DOWN'
assert s.x_scale == 'ZERO'
assert s.uv_boundary == 'CLAMP'
assert s.ao_enabled is False
assert abs(s.ao_boost-12.0) < 1e-7
assert s.resolution == '128'
assert gm.parse_suffix("Chronolith_128x8.png")== (128,8)
assert gm.parse_suffix("Chronolith_128x8.png.001")== (128,8)
assert bpy.ops.gm.generate_map()=={'FINISHED'}
im=s.image
assert tuple(im.size)==(128,128)
assert im.packed_file
assert s.bands==4
path=str(pathlib.Path(tempfile.mkdtemp())/"Test_128x4.png")
assert bpy.ops.gm.save_map(filepath=path)=={'FINISHED'}
assert pathlib.Path(path).exists()
assert bpy.ops.gm.load_map(filepath=path)=={'FINISHED'}
assert s.bands==4 and s.resolution=='128'
s.image=im
# Explicit preset reconstructs a four-band atlas even after changing options.
s.bands=8
assert bpy.ops.gm.generate_preset()=={'FINISHED'}
assert s.bands==4 and s.index==0
assert s.image.name.startswith('Gradient_4Color_128x4')
for i,expected in enumerate(gm.DEFAULTS):
    assert all(abs(s.colors[i].mid[c]-expected[1][c])<1e-5 for c in range(3))
# All generator resolutions are square, including the smallest power of two.
s.resolution='8'
assert bpy.ops.gm.generate_map()=={'FINISHED'}
assert tuple(s.image.size)==(8,8)
s.resolution='512'
assert bpy.ops.gm.generate_map()=={'FINISHED'}
assert tuple(s.image.size)==(512,512)
s.resolution='128'
s.image=im
obj=bpy.context.object
bpy.ops.object.mode_set(mode='EDIT')
bm=bmesh.from_edit_mesh(obj.data)
bm.faces.ensure_lookup_table()
for f in bm.faces: f.select_set(False)
bm.select_flush_mode()
# select only one vertical face
f=next(f for f in bm.faces if abs(f.normal.z)<.01)
f.select_set(True)
other=next(f2 for f2 in bm.faces if not f2.select)
old_uv=bm.loops.layers.uv.active
before=[tuple(l[old_uv].uv) for l in other.loops]
selected_before=[tuple(l[old_uv].uv) for l in f.loops]
# Picking before assignment stages the index, without touching any existing UVs.
assert bpy.ops.gm.select_band(index=2)=={'FINISHED'}
assert s.index==2 and s.band_page==0
assert [tuple(l[old_uv].uv) for l in f.loops]==selected_before
assert bm.loops.layers.uv.get(gm.UV_NAME).name == old_uv.name == 'UVMap'
assert len(bm.loops.layers.uv) == 1
s.ao_enabled=False
assert bpy.ops.gm.apply_material(profile="Diffuse")=={'FINISHED'}
bm=bmesh.from_edit_mesh(obj.data)
uv=bm.loops.layers.uv.get(gm.UV_NAME)
assert uv
assert all(abs(l[uv].uv.x-.625)<1e-6 for l in f.loops)
assert [tuple(l[old_uv].uv) for l in other.loops]==before
assert [tuple(l[uv].uv) for l in other.loops]==before
assert f.material_index == 0
assert obj.data.materials[0].get('gm_material')
assert other.material_index == 0
assert len(obj.data.materials) == 1
assert len(bm.loops.layers.uv) == 1
# A direct assign works on an already-mapped face without changing its UVs.
original_uvs=[tuple(l[uv].uv) for l in f.loops]
assert bpy.ops.gm.assign_material_selected()=={'FINISHED'}
assert f.material_index == 0
assert [tuple(l[uv].uv) for l in f.loops] == original_uvs
assert len([m for m in obj.data.materials if m and m.get('gm_material')])==1
def ys():return [l[uv].uv.y for l in f.loops]
def close(a,b):return all(abs(x-y)<1e-5 for x,y in zip(a,b))
a=ys()
assert bpy.ops.gm.adjust_uv(action='UP10')=={'FINISHED'}
assert close(ys(),[min(1,v+.1) for v in a])
a=ys()
assert bpy.ops.gm.adjust_uv(action='DOWN1')=={'FINISHED'}
assert close(ys(),[max(0,v-.01) for v in a])
a=ys()
assert bpy.ops.gm.adjust_uv(action='FLIP')=={'FINISHED'}
assert close(ys(),[1-v for v in a])
# Test all four contrast steps about the selected UV mean, including clipping.
for action,factor in [('CONTRAST_UP10',1.10),('CONTRAST_UP1',1.01),
                      ('CONTRAST_DOWN1',.99),('CONTRAST_DOWN10',.90)]:
    a=ys(); avg=sum(a)/len(a)
    xs=[l[uv].uv.x for l in f.loops]
    assert bpy.ops.gm.adjust_uv(action=action)=={'FINISHED'}
    assert close(ys(),[gm.clamp(avg+(v-avg)*factor) for v in a])
    assert close([l[uv].uv.x for l in f.loops],xs)
    assert [tuple(l[uv].uv) for l in other.loops]==before
# Direct band selection reassigns U, not V, on mapped faces only.
other.select_set(True)
a=ys()
assert bpy.ops.gm.select_band(index=1)=={'FINISHED'}
assert s.index==1
other.select_set(False)
assert [tuple(l[uv].uv) for l in other.loops]==before
assert close(ys(),a)
assert all(abs(l[uv].uv.x-.375)<1e-6 for l in f.loops)
a=ys();avg=sum(a)/len(a)
assert bpy.ops.gm.adjust_uv(action='FLAT')=={'FINISHED'}
assert close(ys(),[avg]*len(a))
# Legacy index operator remains available for scripted workflows.
s.index=3
assert bpy.ops.gm.adjust_uv(action='INDEX')=={'FINISHED'}
assert all(abs(l[uv].uv.x-.875)<1e-6 for l in f.loops)
for p in gm.PROFILES:
    assert bpy.ops.gm.apply_material(profile=p)=={'FINISHED'}
    assert all(0<=v<=1 for v in ys())
# Custom creates an editable, persistent native CurveMapping in a node tree.
assert s.show_custom_curve
node=gm.custom_curve_node(s)
assert node and node.bl_idname == 'ShaderNodeFloatCurve'
assert len(node.mapping.curves[0].points) >= 4
mapping=node.mapping
initial=gm.profile_value('Custom',.5,1,1,custom_mapping=mapping)
# Adding a control point changes the profile's evaluation, and subsequent
# clicks of Custom rebake the modified curve into the selected UV layer.
assert bpy.ops.gm.reset_custom_curve()=={'FINISHED'}
assert len(mapping.curves[0].points)==2
linear=gm.profile_value('Custom',.5,1,1,custom_mapping=mapping)
assert abs(linear-.5)<.02,linear
mapping.curves[0].points.new(.5,.95)
mapping.update()
new=gm.profile_value('Custom',.5,1,1,custom_mapping=mapping)
assert new > linear+.25,(new,linear)
assert bpy.ops.gm.apply_material(profile='Custom')=={'FINISHED'}
assert s.custom_curve_tree is not None
assert bpy.ops.gm.apply_material(profile='Solid Shaded')=={'FINISHED'}
assert close(ys(),[s.solid_value]*len(ys()))
assert len([m for m in bpy.data.materials if m.get('gm_material')])==1
# Direct assignment on a previously unmapped face initializes a solid UV sample.
f.select_set(False)
other.select_set(True)
assert bpy.ops.gm.assign_material_selected()=={'FINISHED'}
assert other.material_index == 0
assert all(abs(l[uv].uv.x-.875)<1e-6 and abs(l[uv].uv.y-s.solid_value)<1e-6 for l in other.loops)
other.select_set(False)
f.select_set(True)
# actual occlusion: scene cover just above an upward facing square
bpy.ops.object.mode_set(mode='OBJECT')
bpy.ops.object.select_all(action='DESELECT')
bpy.ops.mesh.primitive_grid_add(x_subdivisions=3,y_subdivisions=3,size=1,location=(0,0,4))
floor=bpy.context.object
bpy.ops.mesh.primitive_plane_add(size=3,location=(0,0,4.1))
cover=bpy.context.object
bpy.ops.object.select_all(action='DESELECT')
floor.select_set(True); bpy.context.view_layer.objects.active=floor
bpy.ops.object.mode_set(mode='EDIT')
bpy.ops.mesh.select_all(action='SELECT')
s.ao_enabled=False
assert bpy.ops.gm.apply_material(profile='Diffuse')=={'FINISHED'}
bm=bmesh.from_edit_mesh(floor.data)
uv=bm.loops.layers.uv.get(gm.UV_NAME)
def floor_values(): return [l[uv].uv.y for f in bm.faces for l in f.loops]
base=floor_values()
s.ao_enabled=True; s.scene_ao=True; s.ao_distance=.5; s.ao_strength=.6
s.ao_boost=1.0
assert bpy.ops.gm.recalculate_ao()=={'FINISHED'}
legacy_dark=floor_values()
s.ao_boost=12.0
assert bpy.ops.gm.recalculate_ao()=={'FINISHED'}
dark=floor_values()
assert all(new <= previous + 1e-6 for new,previous in zip(dark,legacy_dark)), (dark,legacy_dark)
assert any(new < previous - .005 for new,previous in zip(dark,legacy_dark)), (dark,legacy_dark)
assert max(dark)<min(base)-.05, (base,dark)
assert bpy.ops.gm.recalculate_ao()=={'FINISHED'}
assert close(floor_values(),dark)
s.ao_enabled=False
assert bpy.ops.gm.recalculate_ao()=={'FINISHED'}
assert close(floor_values(),base)
bpy.ops.object.mode_set(mode='OBJECT')
# Two detached quads at different absolute heights, in one mesh.
mesh=bpy.data.meshes.new("Floating regions")
mesh.from_pydata([(0,0,0),(1,0,0),(1,0,1),(0,0,1),
                  (0,0,10),(1,0,10),(1,0,11),(0,0,11)],[],[(0,1,2,3),(4,5,6,7)])
float_obj=bpy.data.objects.new("Floating regions",mesh)
bpy.context.collection.objects.link(float_obj)
bpy.ops.object.select_all(action='DESELECT')
float_obj.select_set(True); bpy.context.view_layer.objects.active=float_obj
bpy.ops.object.mode_set(mode='EDIT')
bpy.ops.mesh.select_all(action='SELECT')
s.height_mix=1.; s.bounds='ISLANDS'
assert bpy.ops.gm.apply_material(profile='Diffuse')=={'FINISHED'}
bm=bmesh.from_edit_mesh(mesh)
bm.verts.index_update()
uv=bm.loops.layers.uv.get(gm.UV_NAME)
for f in bm.faces:
    assert close(sorted(l[uv].uv.y for l in f.loops),[0,0,1,1])
s.bounds='SELECTION'
assert bpy.ops.gm.apply_material(profile='Diffuse')=={'FINISHED'}
bm.faces.ensure_lookup_table()
assert max(l[uv].uv.y for l in bm.faces[0].loops)<.1
assert min(l[uv].uv.y for l in bm.faces[1].loops)>.9
# Selecting only the floating top piece gives it full tonal range.
bpy.ops.mesh.select_all(action='DESELECT')
bm.faces[1].select_set(True)
assert bpy.ops.gm.apply_material(profile='Diffuse')=={'FINISHED'}
assert close(sorted(l[uv].uv.y for l in bm.faces[1].loops),[0,0,1,1])
# v0.5.0: X Scale, using selected bounds independently of the whole object.
s.x_scale='INDEX'; s.index=1
assert bpy.ops.gm.apply_material(profile='Diffuse')=={'FINISHED'}
xs=sorted(l[uv].uv.x for l in bm.faces[1].loops)
assert xs[0] >= .25 and xs[-1] <= .5 and xs[-1]-xs[0] > .20, xs
# Moving to another band keeps the intra-cell X shape and Y shading.
ys_before=[l[uv].uv.y for l in bm.faces[1].loops]
assert bpy.ops.gm.select_band(index=2)=={'FINISHED'}
shifted=sorted(l[uv].uv.x for l in bm.faces[1].loops)
assert close(shifted,[x+.25 for x in xs]),(xs,shifted)
assert close([l[uv].uv.y for l in bm.faces[1].loops],ys_before)
# One spans the whole atlas and isn't constrained by the selected index.
s.x_scale='ONE'
assert bpy.ops.gm.apply_material(profile='Diffuse')=={'FINISHED'}
full=sorted(l[uv].uv.x for l in bm.faces[1].loops)
assert full[0]<.01 and full[-1]>.99, full
assert bpy.ops.gm.select_band(index=3)=={'FINISHED'}
assert close(sorted(l[uv].uv.x for l in bm.faces[1].loops),full)
s.x_scale='ZERO'
assert bpy.ops.gm.apply_material(profile='Diffuse')=={'FINISHED'}
assert close([l[uv].uv.x for l in bm.faces[1].loops],[.875]*len(bm.faces[1].loops))
bpy.ops.object.mode_set(mode='OBJECT')
# Bent open-sleeve geometry: Topology Flow follows edge distance instead of
# collapsing to absolute world-height projection.
centers=[(0,0,0),(1,0,.25),(1.6,0,.95),(1.7,1,.4)]
vertices=[]
for x,y,z in centers:
    for dy,dz in [(-.2,-.2),(.2,-.2),(.2,.2),(-.2,.2)]:
        vertices.append((x,y+dy,z+dz))
faces=[]
for ring in range(3):
    for j in range(4):
        faces.append((ring*4+j,ring*4+(j+1)%4,
                      (ring+1)*4+(j+1)%4,(ring+1)*4+j))
mesh=bpy.data.meshes.new('Bent sleeve')
mesh.from_pydata(vertices,[],faces)
sleeve=bpy.data.objects.new('Bent sleeve',mesh)
bpy.context.collection.objects.link(sleeve)
bpy.ops.object.select_all(action='DESELECT')
sleeve.select_set(True)
bpy.context.view_layer.objects.active=sleeve
bpy.ops.object.mode_set(mode='EDIT')
bpy.ops.mesh.select_all(action='SELECT')
s.projection='TOPO_FLOW'; s.bounds='SELECTION'
s.height_mix=1.; s.ao_enabled=False
assert bpy.ops.gm.apply_material(profile='Diffuse')=={'FINISHED'}
bm=bmesh.from_edit_mesh(mesh)
uv=bm.loops.layers.uv.get(gm.UV_NAME)
ring_values={i:[] for i in range(4)}
for face in bm.faces:
    for l in face.loops:
        ring_values[l.vert.index//4].append(l[uv].uv.y)
ring_means=[sum(ring_values[i])/len(ring_values[i]) for i in range(4)]
assert ring_means[0]<ring_means[1]<ring_means[2]<ring_means[3],ring_means
assert ring_means[0]<.01 and ring_means[3]>.8
s.projection='TOP_DOWN'
bpy.ops.object.mode_set(mode='OBJECT')
# Page navigation never changes the selected band or geometry.
s.bands=24
prior=s.index
s.band_page=0
assert bpy.ops.gm.band_page(direction=1)=={'FINISHED'}
assert s.band_page==1 and s.index==prior
assert bpy.ops.gm.band_page(direction=1)=={'FINISHED'}
assert s.band_page==2 and s.index==prior
assert bpy.ops.gm.select_band(index=20)=={'FINISHED'}
assert s.index==20 and s.band_page==2
s.bands=4
assert s.index==3 and s.band_page==0
# v0.3.0: additional axes, wrap modes, repeated out-of-range UVs.
s.image=im; s.bands=4; s.index=0; s.height_mix=1.; s.ao_enabled=False
s.uv_boundary='REPEAT'; s.projection='WORLD_X'
bpy.ops.object.mode_set(mode='EDIT')
bpy.ops.mesh.select_all(action='SELECT')
assert bpy.ops.gm.apply_material(profile='Diffuse')=={'FINISHED'}
bm=bmesh.from_edit_mesh(mesh)
uv=bm.loops.layers.uv.get(gm.UV_NAME)
selected=[l for f in bm.faces for l in f.loops]
assert min(l[uv].uv.y for l in selected)<.05
assert max(l[uv].uv.y for l in selected)>.95
mat=sleeve.data.materials[bm.faces[0].material_index]
tex=mat.node_tree.nodes.get('Gradient Map')
assert tex.extension=='REPEAT'
assert bpy.ops.gm.adjust_uv(action='UP10')=={'FINISHED'}
assert max(l[uv].uv.y for l in selected)>1.05
prior=[l[uv].uv.y for l in selected]
assert bpy.ops.gm.adjust_uv(action='CONTRAST_UP10')=={'FINISHED'}
assert max(l[uv].uv.y for l in selected)>max(prior)
s.uv_boundary='MIRROR'
assert tex.extension=='MIRROR'
s.uv_boundary='CLAMP'
assert tex.extension=='EXTEND'
assert bpy.ops.gm.adjust_uv(action='UP10')=={'FINISHED'}
assert all(0<=l[uv].uv.y<=1 for l in selected)
for projected in ('WORLD_Y','LOCAL_Z','RADIAL'):
    s.projection=projected
    assert bpy.ops.gm.apply_material(profile='Diffuse')=={'FINISHED'}
    assert all(0<=l[uv].uv.y<=1 for l in selected)
bpy.ops.object.mode_set(mode='OBJECT')
gm.unregister()
print("ALL TESTS PASSED")
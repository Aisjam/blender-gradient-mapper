import sys, pathlib
from types import SimpleNamespace as NS
import bpy, bmesh
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
import gradient_mapper as gm

# Geometry and eligibility: the context mouse region is the sidebar, and only
# the Gradient Mapper tab, visible, enabled, and in mesh Edit Mode is eligible.
sidebar = NS(type='UI', x=750, y=120, width=250, height=500,
             active_panel_category='Gradient Mapper')
viewport = NS(type='WINDOW', x=0, y=120, width=1000, height=500)
area = NS(type='VIEW_3D', regions=[viewport, sidebar],
          spaces=NS(active=NS(show_region_ui=True)), tag_redraw=lambda: None)
settings = NS(hover_scroll=True, uv_boundary='CLAMP')
ctx = NS(mode='EDIT_MESH', area=area, region=sidebar,
         scene=NS(gradient_mapper=settings))
def wheel(x,y,kind='WHEELUPMOUSE', shift=False,ctrl=False):
    return NS(type=kind, value='PRESS', mouse_x=x, mouse_y=y,
              mouse_region_x=-999, mouse_region_y=-999,
              shift=shift,ctrl=ctrl)
assert gm.hover_scroll_context(ctx)
assert gm.GM_OT_HoverWheel.poll(ctx)
assert gm.GM_OT_HoverPanelScroll.poll(ctx)
assert gm.mouse_over_sidebar(area,wheel(750,120))
assert gm.mouse_over_sidebar(area,wheel(999,619))
for x,y in [(749,300),(1000,300),(800,119),(800,620)]:
    assert not gm.mouse_over_sidebar(area,wheel(x,y))
for category in ('Item','Tool','UNSUPPORTED',''):
    sidebar.active_panel_category=category
    assert not gm.hover_scroll_context(ctx)
sidebar.active_panel_category='Gradient Mapper'
for k, v, restore in [('mode','OBJECT','EDIT_MESH'),('region',viewport,sidebar)]:
    setattr(ctx,k,v)
    assert not gm.hover_scroll_context(ctx)
    setattr(ctx,k,restore)
area.spaces.active.show_region_ui=False
assert not gm.hover_scroll_context(ctx)
area.spaces.active.show_region_ui=True
settings.hover_scroll=False
assert not gm.hover_scroll_context(ctx)
settings.hover_scroll=True
sidebar.width=1
assert not gm.mouse_over_sidebar(area,wheel(750,300))
sidebar.width=250
assert not gm.mouse_over_sidebar(None,wheel(800,300))
assert not gm.mouse_over_sidebar(NS(type='IMAGE_EDITOR'),wheel(800,300))

# Real Blender keyconfig merge: our bindings precede the built-in wheel scroll,
# even when the default keys already exist. Four combinations in each direction.
bpy.utils.keyconfig_init()
gm.register()
s=bpy.context.scene.gradient_mapper
assert s.hover_scroll is True
kc=bpy.context.window_manager.keyconfigs
kc.update()
km=kc.user.keymaps['View2D Buttons List']
items=list(km.keymap_items)
ours=[k for k in items if k.idname in ('gm.hover_wheel','gm.hover_panel_scroll')]
assert len(ours)==10
assert items[:10]==ours
for shift,ctrl,up,down in [
    (False,False,'UP10','DOWN10'),(True,False,'UP1','DOWN1'),
    (False,True,'CONTRAST_UP10','CONTRAST_DOWN10'),
    (True,True,'CONTRAST_UP1','CONTRAST_DOWN1')]:
    for kind,expected in [('WHEELUPMOUSE',up),('WHEELDOWNMOUSE',down)]:
        assert gm.wheel_action(kind=='WHEELUPMOUSE',shift,ctrl)==expected
        k=next(i for i in ours if i.idname=='gm.hover_wheel' and i.type==kind
               and bool(i.shift)==shift and bool(i.ctrl)==ctrl and not i.alt)
        assert k.properties.action==expected
for k in [i for i in ours if i.idname=='gm.hover_panel_scroll']:
    assert k.alt and k.properties.up==(k.type=='WHEELUPMOUSE')
assert 'UNDO' in gm.GM_OT_HoverWheel.bl_options

# Real mesh UV changes, no modifier or shortcut needed. Ordinary unmapped
# UVMap corners are never adjusted by auto hover.
obj=bpy.context.object
bpy.ops.object.mode_set(mode='EDIT')
bpy.ops.mesh.select_all(action='SELECT')
bm=bmesh.from_edit_mesh(obj.data)
normal=bm.loops.layers.uv.active
assert normal is not None
old_uv=[tuple(l[normal].uv) for f in bm.faces for l in f.loops]
ctx.objects_in_mode_unique_data=[obj]
ctx.scene=bpy.context.scene
op=NS(action='UP10')
op.execute=lambda c: gm.GM_OT_HoverWheel.execute(op,c)
assert gm.GM_OT_HoverWheel.invoke(op,ctx,wheel(800,300))=={'CANCELLED','PASS_THROUGH'}
assert old_uv==[tuple(l[normal].uv) for f in bm.faces for l in f.loops]
uv=normal
mode=bm.loops.layers.int.new(gm.MODE)
for f in bm.faces:
    for n,l in enumerate(f.loops):
        l[uv].uv=(.25,.2+.15*n)
        l[mode]=1
assert len(bm.loops.layers.uv)==1
bmesh.update_edit_mesh(obj.data)
def ys():
    return [l[uv].uv.y for f in bm.faces for l in f.loops]
initial=ys()
assert gm.GM_OT_HoverWheel.invoke(op,ctx,wheel(400,300))=={'CANCELLED','PASS_THROUGH'}
assert initial==ys()
assert gm.GM_OT_HoverWheel.invoke(op,ctx,wheel(800,300))=={'FINISHED'}
assert all(abs(b-a-.1)<1e-6 for a,b in zip(initial,ys()))
op.action='DOWN1'
before=ys()
assert gm.GM_OT_HoverWheel.invoke(op,ctx,wheel(800,300,'WHEELDOWNMOUSE',shift=True))=={'FINISHED'}
assert all(abs(b-a+.01)<1e-6 for a,b in zip(before,ys()))
op.action='CONTRAST_UP10'
before=ys()
assert gm.GM_OT_HoverWheel.invoke(op,ctx,wheel(800,300,ctrl=True))=={'FINISHED'}
assert max(ys())-min(ys())>max(before)-min(before)
assert all(abs(l[uv].uv.x-.25)<1e-6 for f in bm.faces for l in f.loops)
assert len(bm.loops.layers.uv)==1
bpy.ops.mesh.select_all(action='DESELECT')
assert gm.GM_OT_HoverWheel.invoke(op,ctx,wheel(800,300))=={'CANCELLED','PASS_THROUGH'}

# Manual shortcut remains usable in the viewport.
bpy.ops.mesh.select_all(action='SELECT')
manual=NS(_origin_area=area)
before=ys()
assert gm.GM_OT_ScrollAdjust.modal(manual,ctx,wheel(400,300))=={'RUNNING_MODAL'}
assert all(abs(b-a-.1)<1e-6 for a,b in zip(before,ys()))

bpy.ops.object.mode_set(mode='OBJECT')
gm.unregister()
kc.update()
assert not any(k.idname.startswith('gm.hover_') for k in kc.user.keymaps['View2D Buttons List'].keymap_items)
print('AUTO HOVER, REAL UV, KEYMAP PRIORITY, AND UNREGISTER TESTS PASSED')

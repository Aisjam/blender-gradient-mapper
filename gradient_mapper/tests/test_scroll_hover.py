import sys, pathlib
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[2]))
import gradient_mapper as gm
# v0.5.3: hover detection uses absolute window coordinates, not the
# invocation region; wheel events outside the N-panel pass through.
from types import SimpleNamespace as NS
sidebar=NS(type='UI', x=750, y=120, width=250, height=500, active_panel_category='Gradient Mapper')
viewport=NS(type='WINDOW', x=0, y=120, width=1000, height=500)
area=NS(type='VIEW_3D', regions=[viewport,sidebar],
        spaces=NS(active=NS(show_region_ui=True)))
def wheel(x,y,kind='WHEELUPMOUSE',shift=False,ctrl=False):
    return NS(type=kind, value='PRESS', mouse_x=x, mouse_y=y,
              mouse_region_x=-999, mouse_region_y=-999, shift=shift, ctrl=ctrl)
assert gm.mouse_over_sidebar(area,wheel(750,120))
assert gm.mouse_over_sidebar(area,wheel(999,619))
for x,y in [(749,300),(1000,300),(800,119),(800,620)]:
    assert not gm.mouse_over_sidebar(area,wheel(x,y))
sidebar.active_panel_category='Item'
assert not gm.mouse_over_sidebar(area,wheel(800,300))
sidebar.active_panel_category='UNSUPPORTED'
assert gm.mouse_over_sidebar(area,wheel(800,300))
sidebar.active_panel_category='Gradient Mapper'
area.spaces.active.show_region_ui=False
assert not gm.mouse_over_sidebar(area,wheel(800,300))
area.spaces.active.show_region_ui=True
sidebar.width=1
assert not gm.mouse_over_sidebar(area,wheel(750,300))
sidebar.width=250
assert not gm.mouse_over_sidebar(None,wheel(800,300))
assert not gm.mouse_over_sidebar(NS(type='IMAGE_EDITOR'),wheel(800,300))
# The real modal method dispatches only sidebar wheel events and leaves the
# adjustment running when Blender receives an outside wheel event.
actions=[]
real_adjust=gm.adjust_uvs
gm.adjust_uvs=lambda context,action: actions.append(action)
try:
    area.tag_redraw=lambda: None
    modal=NS(_origin_area=area)
    ctx=NS(mode='EDIT_MESH',area=area)
    assert gm.GM_OT_ScrollAdjust.modal(modal,ctx,wheel(400,300))=={'RUNNING_MODAL','PASS_THROUGH'}
    assert actions==[]
    assert gm.GM_OT_ScrollAdjust.modal(modal,ctx,NS(type='N',value='PRESS',ctrl=False,alt=False,shift=False))=={'RUNNING_MODAL','PASS_THROUGH'}
    for shift,ctrl,up,down in [
        (False,False,'UP10','DOWN10'),(True,False,'UP1','DOWN1'),
        (False,True,'CONTRAST_UP10','CONTRAST_DOWN10'),
        (True,True,'CONTRAST_UP1','CONTRAST_DOWN1')]:
        for kind,expected in [('WHEELUPMOUSE',up),('WHEELDOWNMOUSE',down)]:
            assert gm.GM_OT_ScrollAdjust.modal(modal,ctx,wheel(800,300,kind,shift,ctrl))=={'RUNNING_MODAL'}
            assert actions[-1]==expected
    area.spaces.active.show_region_ui=False
    assert gm.GM_OT_ScrollAdjust.modal(modal,ctx,wheel(800,300))=={'RUNNING_MODAL','PASS_THROUGH'}
    assert len(actions)==8
finally:
    gm.adjust_uvs=real_adjust

print("SCROLL HOVER TESTS PASSED")

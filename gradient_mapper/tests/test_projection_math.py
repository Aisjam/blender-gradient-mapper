"""Standalone tests for the projection algorithms (no Blender installation needed).

Extracts the pure functions to test their geometric behaviour using small mesh
mocks; the full Blender operator tests live in test_blender.py.
"""
import ast
import heapq
import math
from pathlib import Path
from types import SimpleNamespace

SOURCE = Path(__file__).resolve().parents[1] / '__init__.py'
tree = ast.parse(SOURCE.read_text())
function_names = {'clamp', 'projected_screen_y', 'topology_flow_values'}
functions = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in function_names]

class Vec:
    def __init__(self, x, y, z): self.x, self.y, self.z = x, y, z
    def __getitem__(self, idx): return (self.x, self.y, self.z)[idx]
    def __add__(self, v): return Vec(self.x+v.x, self.y+v.y, self.z+v.z)
    def __sub__(self, v): return Vec(self.x-v.x, self.y-v.y, self.z-v.z)
    def __truediv__(self, x): return Vec(self.x/x, self.y/x, self.z/x)
    @property
    def length(self): return math.sqrt(self.x**2+self.y**2+self.z**2)
    def to_4d(self): return SimpleNamespace(x=self.x, y=self.y, z=self.z, w=1)

class Identity:
    def __matmul__(self, v): return v

class Vertex:
    def __init__(self, co): self.co=co

class Edge:
    def __init__(self, a, b): self.verts=(a,b); self.link_faces=[]

class Face:
    def __init__(self, verts, edges): self.verts=verts; self.edges=edges

def mesh(vertices, polygons):
    verts=[Vertex(Vec(*p)) for p in vertices]
    edges_by_key={}
    faces=[]
    for poly in polygons:
        edges=[]
        for i, vertex_index in enumerate(poly):
            nxt=poly[(i+1)%len(poly)]
            key=tuple(sorted((vertex_index,nxt)))
            if key not in edges_by_key:
                edges_by_key[key]=Edge(verts[vertex_index],verts[nxt])
            edges.append(edges_by_key[key])
        face=Face([verts[i] for i in poly],edges)
        for e in edges: e.link_faces.append(face)
        faces.append(face)
    return verts,faces

namespace={'heapq':heapq,'math':math,'Vector':lambda v:Vec(*v)}
exec(compile(ast.Module(body=functions,type_ignores=[]),str(SOURCE),'exec'), namespace)
flow=namespace['topology_flow_values']
screen=namespace['projected_screen_y']
obj=SimpleNamespace(matrix_world=Identity())

# Bent rectangular tube with four cross-section loops. Topology distance
# should increase around the bend even if absolute height is nonmonotonic.
centers=[(0.,0.,0.),(1.,0.,.25),(1.6,0.,.95),(1.7,1.,.4)]
vertices=[]
for x,y,z in centers:
    for dy,dz in [(-.2,-.2),(.2,-.2),(.2,.2),(-.2,.2)]:
        vertices.append((x,y+dy,z+dz))
polygons=[]
for ring in range(3):
    for j in range(4):
        a=ring*4+j; b=ring*4+(j+1)%4
        c=(ring+1)*4+(j+1)%4; d=(ring+1)*4+j
        polygons.append((a,b,c,d))
verts,faces=mesh(vertices,polygons)
out=flow(faces,obj)
means=[sum(out[verts[ring*4+j]] for j in range(4))/4 for ring in range(4)]
assert means[0] < .001, means
assert means[0] < means[1] < means[2] < means[3], means
assert means[-1] > .8, means

# A selected flat quad has one boundary loop, but must NOT collapse to flat.
verts,faces=mesh([(0,0,0),(2,0,0),(2,1,0),(0,1,0)],[(0,1,2,3)])
out=flow(faces,obj)
assert len(set(round(x,4) for x in out.values())) >= 2, out

# Screen projection uses the view matrix's clip-space Y, with W division.
view=SimpleNamespace(perspective_matrix=Identity(),view_matrix=Identity())
assert screen(view,Vec(4.,7.,2.)) == 7.
class Perspective:
    def __matmul__(self,v): return SimpleNamespace(y=v.y,w=2.)
view.perspective_matrix=Perspective()
assert screen(view,Vec(4.,7.,2.)) == 3.5
print('Projection math tests passed')

# Pure brightness/contrast transformations and UV boundary behaviour.
tree = ast.parse(SOURCE.read_text())
helper_names = {'bounded_uv_y', 'adjusted_value'}
helpers = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in helper_names]
helper_ns={'clamp':lambda n:max(0.,min(1.,n))}
exec(compile(ast.Module(body=helpers,type_ignores=[]),str(SOURCE),'exec'), helper_ns)
adjust=helper_ns['adjusted_value']
assert adjust('UP10',.95,.5,.1,.95,'CLAMP') == 1.
assert abs(adjust('UP10',.95,.5,.1,.95,'REPEAT')-1.05) < 1e-8
assert abs(adjust('DOWN10',.05,.5,.05,.9,'REPEAT')-(-.05)) < 1e-8
assert abs(adjust('CONTRAST_UP10',1.2,1.0,0.,1.2,'REPEAT') - 1.22) < 1e-8
assert abs(adjust('CONTRAST_UP1',.8,.5,0.,1.,'REPEAT') - .803) < 1e-8
assert abs(adjust('CONTRAST_DOWN10',.8,.5,0.,1.,'REPEAT') - .77) < 1e-8
assert abs(adjust('FLIP',2.25,.5,0.,2.25,'REPEAT') - (-1.25)) < 1e-8
assert abs(adjust('NORMALIZE',.7,.5,.2,.9,'CLAMP')-(.5/.7)) < 1e-8
assert abs(adjust('UP1',-4.,0.,-4.,1.,'MIRROR') - (-3.99)) < 1e-8
print('UV boundary and adjustment tests passed')

# v0.4.0: old reflection algorithms preserved under new labels, while
# Metallic and Glossy use compact, high-contrast parabolic highlights.
profile_nodes = [n for n in ast.parse(SOURCE.read_text()).body
                 if isinstance(n,ast.FunctionDef) and n.name in {'parabolic_peak','profile_value'}]
ns={'math':math,'clamp':lambda x:max(0.0,min(1.0,x))}
exec(compile(ast.Module(body=profile_nodes,type_ignores=[]),str(SOURCE),'exec'),ns)
profile=ns['profile_value']; peak=ns['parabolic_peak']
assert peak(.7,.7,.2) == 1.0
assert peak(.2,.7,.2) == 0.0
assert abs(peak(.8,.7,.2)-.75)<1e-8
assert profile('Metallic',.28,1,1)>.95
assert profile('Metallic',.53,1,1)<.1
assert profile('Metallic',.79,1,1)>.95
assert profile('Glossy',.7,1,1)>.9
assert profile('Glossy',.4,1,1)<.2
for height in [0,.125,.5,.75,1]:
    lit=1.
    old_metal=.07+.88*(1-abs((height*2*1.5+.12)%2-1))*(.72+.28*lit)
    old_gloss=min(1.,max(0.,.18+.27*height+.55*math.exp(-((height-.68)/.105)**2)))
    assert abs(profile('Folded Metal',height,1,1)-old_metal)<1e-8
    assert abs(profile('Soft Highlight',height,1,1)-old_gloss)<1e-8
class FakeCurveMapping:
    curves=[object()]
    def evaluate(self,curve,x): return 1.-x*x
assert abs(profile('Custom',.5,1,1,custom_mapping=FakeCurveMapping())-.75)<1e-8
assert abs(profile('Custom',.5,1,1)-.5)<1e-8
print('Quadratic reflections and custom response tests passed')

# v0.5.0: band-local U spread, full-atlas U spread, and index reassignments.
helpers = [n for n in ast.parse(SOURCE.read_text()).body if isinstance(n,ast.FunctionDef)
           and n.name in {'band_u','full_u','remap_band_u'}]
namespace={'clamp':lambda x:max(0.,min(1.,x)),
           'X_MODES':{'ZERO':0,'INDEX':1,'ONE':2}}
exec(compile(ast.Module(body=helpers,type_ignores=[]),str(SOURCE),'exec'), namespace)
band_u=namespace['band_u']; full_u=namespace['full_u']; remap=namespace['remap_band_u']
assert abs(band_u(2,4,.5,128)-.625)<1e-12
assert .50 < band_u(2,4,0.,128) < band_u(2,4,1.,128) < .75
assert full_u(0.,128)>0. and full_u(1.,128)<1.
assert abs(full_u(.5,128)-.5)<1e-12
for t in [0.,.1,.5,.9,1.]:
    first=band_u(1,4,t,128)
    moved=remap(first,t,2,4,128,1)
    assert abs(moved-first-.25)<1e-12,(first,moved)
assert remap(.612,.9,2,4,128,2)==.612  # One is full atlas, so index has no effect.
assert abs(remap(.612,.9,2,4,128,0)-.625)<1e-12
print('X Scale and index-preservation tests passed')

# v0.5.0: square generator, including band counts that do not divide width.
from array import array
from types import SimpleNamespace
nodes=[n for n in ast.parse(SOURCE.read_text()).body if isinstance(n,ast.FunctionDef) and n.name=='create_pixels']
ns={'array':array,'ensure_colors':lambda s:None}
exec(compile(ast.Module(body=nodes,type_ignores=[]),str(SOURCE),'exec'),ns)
colors=[SimpleNamespace(shadow=(i/8.,0.,0.),mid=(i/8.,0.,0.),highlight=(i/8.,0.,0.))
        for i in range(4)]
for resolution in [8,16,32,64,128,256,512]:
    settings=SimpleNamespace(resolution=str(resolution),bands=4,colors=colors)
    w,h,pixels=ns['create_pixels'](settings)
    assert (w,h)==(resolution,resolution)
    assert len(pixels)==resolution*resolution*4
    for i in range(4):
        x=((i*resolution)//4)+(resolution//8)
        pixel=(h//2*w+x)*4
        assert abs(pixels[pixel]-i/8)<1e-7,(resolution,i)
try:
    ns['create_pixels'](SimpleNamespace(resolution='8',bands=9,colors=colors))
    raise AssertionError('Expected too-many-bands validation')
except ValueError:
    pass
# Odd bands are still assigned to integral columns consistently.
odd_colors=colors[:3]
w,h,pixels=ns['create_pixels'](SimpleNamespace(resolution='128',bands=3,colors=odd_colors))
for x in range(128):
    pixel=(h//2*w+x)*4
    assert abs(pixels[pixel]-((x*3)//128)/8)<1e-7,(x,pixels[pixel])
print('Square atlas size and band-pixel tests passed')

# v0.5.1: isolate the pure material slot swap logic with lightweight stubs.
from types import SimpleNamespace as Namespace
names = {'material_slot'}
funcs = [n for n in ast.parse(SOURCE.read_text()).body
         if isinstance(n, ast.FunctionDef) and n.name in names]
slot_ns = {}
exec(compile(ast.Module(body=funcs, type_ignores=[]), str(SOURCE), 'exec'), slot_ns)
slot = slot_ns['material_slot']
class Face:
    def __init__(self, i=0): self.material_index = i
class MeshMaterials(list): pass
class MeshData:
    def __init__(self, materials): self.materials = MeshMaterials(materials)
class Obj:
    def __init__(self, materials): self.data = MeshData(materials)
gradient = object(); original = object()
# New mesh, all faces selected: one slot only.
f0, f1 = Face(), Face()
obj = Obj([])
assert slot(obj, gradient, Namespace(faces=[f0, f1]), [f0, f1]) == 0
assert obj.data.materials == [gradient]
# New mesh, subset selected: blank fallback keeps unselected faces unchanged.
f0, f1 = Face(), Face()
obj = Obj([])
assert slot(obj, gradient, Namespace(faces=[f0, f1]), [f0]) == 0
assert obj.data.materials == [gradient, None]
assert (f0.material_index, f1.material_index) == (1, 1)
f0.material_index = 0  # caller now assigns selected face to first slot
# Mesh with another material in first slot: swap existing assignments.
f0, f1 = Face(), Face()
obj = Obj([original])
assert slot(obj, gradient, Namespace(faces=[f0, f1]), [f0]) == 0
assert obj.data.materials == [gradient, original]
assert (f0.material_index, f1.material_index) == (1, 1)
# Old v0.5.0 material in second slot: reuse it, do not duplicate.
f0, f1 = Face(1), Face(0)
obj = Obj([None, gradient])
assert slot(obj, gradient, Namespace(faces=[f0, f1]), [f0]) == 0
assert obj.data.materials == [gradient, None]
assert (f0.material_index, f1.material_index) == (0, 1)
assert slot(obj, gradient, Namespace(faces=[f0, f1]), [f0]) == 0
assert len(obj.data.materials) == 2
print('Material slot remapping tests passed')

# v0.5.2: AO amplification is nonlinear but monotonic, with exact endpoints.
ao_funcs = [n for n in ast.parse(SOURCE.read_text()).body
            if isinstance(n, ast.FunctionDef) and n.name in
            {'clamp', 'bounded_uv_y', 'boosted_occlusion', 'shade_ao_uv'}]
ao_ns={'math': math}
exec(compile(ast.Module(body=ao_funcs,type_ignores=[]), str(SOURCE), 'exec'), ao_ns)
bo=ao_ns['boosted_occlusion']; shade=ao_ns['shade_ao_uv']
assert bo(0,12)==0 and bo(1,12)==1
for raw in (0.001,0.01,0.03,0.08,0.2,0.65):
    assert abs(bo(raw,1)-raw)<1e-9
    assert raw < bo(raw,12) < bo(raw,64) <= 1
    assert shade(.8,raw,1,12,'CLAMP') < shade(.8,raw,1,1,'CLAMP')
    assert shade(.8,raw,.5,12,'CLAMP') > shade(.8,raw,1,12,'CLAMP')
assert shade(.65,0,1,64,'CLAMP') == .65
assert shade(.65,1,1,64,'CLAMP') == 0
assert abs(shade(.65,.05,1,12,'CLAMP') - .65*(.95**12))<1e-7
assert shade(2.2,.05,1,12,'REPEAT') > shade(2.2,.05,1,12,'CLAMP')
print('AO Boost amplification, backwards compatibility and bounds tests passed')
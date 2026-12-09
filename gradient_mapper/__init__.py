"""Selection-driven gradient atlas UV texturing."""
bl_info = {
    "name": "Gradient Mapper", "author": "Aisjam", "version": (0, 2, 0),
    "blender": (4, 2, 0), "location": "View3D > Sidebar > Gradient Mapper",
    "description": "One texture, one material, selection-driven gradient UV shading",
    "category": "UV",
}

import math
import heapq
import re
from array import array
from pathlib import Path

import bpy
import bmesh
from bpy.props import (BoolProperty, CollectionProperty, EnumProperty,
                       FloatProperty, FloatVectorProperty, IntProperty,
                       PointerProperty, StringProperty)
from bpy_extras.io_utils import ImportHelper, ExportHelper
from mathutils import Vector
from mathutils.bvhtree import BVHTree

UV_NAME = "GradientUV"
DELTA = "_gm_ao_delta"
MODE = "_gm_mode"
PROFILES = ("Diffuse", "Matte", "Metallic", "Glossy", "Brushed", "Toon", "Solid Shaded")
DEFAULTS = (
    # A neutral grey plus blue, red, yellow; neutral/base colour is at V=0.5.
    ((.19,.19,.19), (.53,.53,.53), (.91,.91,.91)),
    ((.10,.14,.46), (.329,.392,1.0), (.76,.80,1.0)),
    ((.36,.025,.03), (1.0,.094,.098), (1.0,.72,.72)),
    ((.36,.25,.005), (1.0,.77,0.0), (1.0,.95,.66)),
)
TAU = 2 * math.pi

def clamp(v):
    return max(0.0, min(1.0, v))

def parse_suffix(name):
    # Also accept datablock duplicate suffix .001.
    match = re.search(r"_(\d+)x(\d+)(?:\.[a-zA-Z]+)?(?:\.\d{3})?$", name, re.I)
    return tuple(map(int, match.groups())) if match else None

def u_center(index, count):
    return (max(0, min(index, count-1)) + .5) / count

def profile_value(profile, h, normal_z, height_mix, repeats=1.5, phase=.12):
    # +Z light: upward normals bright, undersides dark. Height is selection-relative.
    light = clamp(.46 + .54 * normal_z)
    t = clamp(height_mix*h + (1-height_mix)*light)
    if profile == "Diffuse":
        return t
    if profile == "Matte":
        return .30 + .40*t
    if profile == "Metallic":
        return .07 + .88*(1-abs((h*2*repeats+phase)%2-1)) * (.72+.28*light)
    if profile == "Glossy":
        return clamp(.18 + .27*t + .55*math.exp(-((h-.68)/.105)**2))
    if profile == "Brushed":
        return .12 + .70*(.5-.5*math.cos(h*TAU*5))*(.72+.28*light)
    if profile == "Toon":
        return (.17,.5,.86)[min(2,int(t*3))]
    return .65

def update_preview(image):
    # Display a single continuous image, horizontally stretched for the N-panel.
    # No custom GPU draw handlers or external preview files are needed.
    w,h=image.size
    if not w or not h or w*h>8_388_608:
        return
    try:
        import numpy as np
        pixels=np.empty(w*h*4,dtype=np.float32)
        image.pixels.foreach_get(pixels)
        pixels=pixels.reshape(h,w,4)
        xs=np.linspace(0,w-1,128).astype(int)
        ys=np.linspace(0,h-1,64).astype(int)
        preview=image.preview_ensure()
        preview.image_size=(128,64)
        preview.image_pixels_float=pixels[ys[:,None],xs[None,:]].ravel()
    except (RuntimeError,ValueError,AttributeError):
        pass

def image_changed(s, context):
    if not s.image:
        return
    parsed = parse_suffix(Path(s.image.filepath).name) or parse_suffix(s.image.name)
    if parsed:
        h, n = parsed
        if 1 <= h <= 4096 and 1 <= n <= 256:
            s.resolution, s.bands = h, n
    elif s.image.size[1]:
        s.resolution = min(4096, s.image.size[1])
    s.index = min(s.index, s.bands-1)
    s.band_page = s.index // 8
    update_preview(s.image)

def bands_changed(s, context):
    s.index = min(s.index, s.bands-1)
    s.band_page = min(s.band_page, (s.bands-1)//8)

def index_changed(s, context):
    if s.index >= s.bands:
        s.index = s.bands-1

class GM_Color(bpy.types.PropertyGroup):
    shadow: FloatVectorProperty(name="Shadow", size=3, subtype='COLOR', min=0, max=1)
    mid: FloatVectorProperty(name="Midtone", size=3, subtype='COLOR', min=0, max=1)
    highlight: FloatVectorProperty(name="Highlight", size=3, subtype='COLOR', min=0, max=1)

class GM_Settings(bpy.types.PropertyGroup):
    image: PointerProperty(name="Image", type=bpy.types.Image, update=image_changed)
    bands: IntProperty(name="Band count", default=4, min=1, max=256, update=bands_changed)
    index: IntProperty(name="Index", default=0, min=0, max=255, update=index_changed)
    band_page: IntProperty(name="Band page", default=0, min=0, max=31)
    resolution: IntProperty(name="Gradient height", default=128, min=1, max=4096)
    band_width: IntProperty(name="Pixels per band", default=8, min=2, max=32)
    map_name: StringProperty(name="Map name", default="Gradient_Map")
    colors: CollectionProperty(type=GM_Color)
    bounds: EnumProperty(name="Bounds", items=[
        ('SELECTION','Selection','One range per selected object region'),
        ('ISLANDS','Connected Islands','Independent selected edge-connected regions'),
        ('OBJECT','Object','Use full object bounds')], default='SELECTION')
    projection: EnumProperty(name="Projection", items=[
        ('TOP_DOWN','Top Down (+Z)','Project selected geometry by world-space height and normals'),
        ('SCREEN','Screen (View)','Map vertical gradient from the current 3D viewport projection'),
        ('TOPO_FLOW','Topology Flow','Follow mesh edges from one open boundary to the other, useful on bent sleeves')
    ], default='TOP_DOWN')
    height_mix: FloatProperty(name="Height influence", default=.75, min=0,max=1, subtype='FACTOR')
    repeats: FloatProperty(name="Metal folds", default=1.5,min=.5,max=6)
    phase: FloatProperty(name="Metal phase", default=.12,min=0,max=2)
    solid_value: FloatProperty(name="Solid Y", default=.5, min=0,max=1, subtype='FACTOR')
    ao_enabled: BoolProperty(name="Apply AO", default=True)
    ao_strength: FloatProperty(name="Strength", default=.35,min=0,max=1, subtype='FACTOR')
    ao_distance: FloatProperty(name="Ray distance", default=.25,min=.00001, subtype='DISTANCE')
    rays: IntProperty(name="Samples", default=32,min=4,max=256)
    bias: FloatProperty(name="Normal bias", default=.0001,min=.000001, subtype='DISTANCE')
    self_ao: BoolProperty(name="Self occlusion", default=True)
    scene_ao: BoolProperty(name="Scene occlusion", default=False)
    smoothing: IntProperty(name="AO smoothing", default=2,min=0,max=10)
    falloff: BoolProperty(name="Distance falloff", default=True)
    assign_material: BoolProperty(name="Assign shared material", default=True)
    show_ao: BoolProperty(default=False, name="Ambient Occlusion")
    show_advanced: BoolProperty(default=False, name="Advanced Settings")
    show_colors: BoolProperty(default=False, name="Edit Gradient Colors")

def ensure_colors(s):
    while len(s.colors) < s.bands:
        i = len(s.colors)
        c = s.colors.add()
        if i < len(DEFAULTS):
            c.shadow,c.mid,c.highlight = DEFAULTS[i]
        else:
            import colorsys
            hue = (i*.61803398875)%1
            c.shadow = colorsys.hsv_to_rgb(hue,.65,.055)
            c.mid = colorsys.hsv_to_rgb(hue,.65,.58)
            c.highlight = colorsys.hsv_to_rgb(hue,.32,1)

def create_pixels(s):
    ensure_colors(s)
    width, height = s.bands*s.band_width, s.resolution
    if width*height > 8_388_608:
        raise ValueError("Map exceeds 8 million pixels; reduce height, bands or band width.")
    pixels = array('f')
    for y in range(height):
        t = y / max(1,height-1)
        for c in list(s.colors)[:s.bands]:
            a,b,k = (c.shadow,c.mid,t*2) if t<=.5 else (c.mid,c.highlight,(t-.5)*2)
            rgba = [a[j]+(b[j]-a[j])*k for j in range(3)] + [1.]
            pixels.extend(rgba*s.band_width)
    return width,height,pixels

def generate_map(s, reuse=False):
    width,height,pixels = create_pixels(s)
    safe_name = re.sub(r'[^\w.-]+','_',s.map_name.strip()).strip('._') or "Gradient_Map"
    name = f"{safe_name}_{height}x{s.bands}.png"
    image = s.image if reuse and s.image and s.image.get("gm_generated") and tuple(s.image.size)==(width,height) else None
    if image is None:
        image = bpy.data.images.new(name,width=width,height=height,alpha=False)
    image.pixels.foreach_set(pixels)
    image.update()
    image["gm_generated"] = True
    image["gm_bands"] = s.bands
    image.pack()
    s.image = image
    update_preview(image)
    return image

def generate_basic_preset(s):
    """Create a single four-band atlas: mid grey, blue, red, yellow.

    Each band varies vertically from shadow to highlight; the named colour is
    its V=0.5 midtone. The source/reference image provides the accent hues.
    """
    s.bands = 4
    s.band_page = 0
    s.index = 0
    s.map_name = 'Gradient_4Color'
    ensure_colors(s)
    for colour, defaults in zip(s.colors, DEFAULTS):
        colour.shadow, colour.mid, colour.highlight = defaults
    return generate_map(s)

def shared_material(image):
    # Reuse only add-on-owned materials referencing this exact image.
    for mat in bpy.data.materials:
        if mat.get("gm_material") and mat.use_nodes:
            tex = mat.node_tree.nodes.get("Gradient Map")
            if tex and tex.type == 'TEX_IMAGE' and tex.image == image:
                return mat
    mat = bpy.data.materials.new("GM | " + image.name)
    mat["gm_material"] = True
    mat.use_nodes = True
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    nodes.clear()
    uv = nodes.new("ShaderNodeUVMap")
    uv.uv_map = UV_NAME
    uv.location = (-540,0)
    tex = nodes.new("ShaderNodeTexImage")
    tex.name = "Gradient Map"
    tex.image = image
    tex.extension = 'EXTEND'
    tex.interpolation = 'Linear'
    tex.location = (-300,0)
    emission = nodes.new("ShaderNodeEmission")
    emission.location = (0,0)
    out = nodes.new("ShaderNodeOutputMaterial")
    out.location = (220,0)
    links.new(uv.outputs["UV"], tex.inputs["Vector"])
    links.new(tex.outputs["Color"], emission.inputs["Color"])
    links.new(emission.outputs[0], out.inputs["Surface"])
    return mat

def targets(context):
    for obj in context.objects_in_mode_unique_data:
        if obj.type != 'MESH':
            continue
        bm = bmesh.from_edit_mesh(obj.data)
        faces = [f for f in bm.faces if f.select and not f.hide]
        if faces:
            bm.normal_update()
            yield obj,bm,faces

def groups(faces, mode):
    if mode != 'ISLANDS':
        yield faces
        return
    remaining = set(faces)
    while remaining:
        seed = remaining.pop()
        group, stack = [seed],[seed]
        while stack:
            face = stack.pop()
            for e in face.edges:
                for other in e.link_faces:
                    if other in remaining:
                        remaining.remove(other)
                        group.append(other)
                        stack.append(other)
        yield group

def viewport_projection(context):
    """Return active 3D viewport data even when invoked from the N-panel region."""
    space = getattr(context, 'space_data', None)
    if space is None or space.type != 'VIEW_3D' or space.region_3d is None:
        raise ValueError("Screen projection requires a 3D Viewport. Open the N-panel in the view you want to project from.")
    return space.region_3d

def projected_screen_y(region_3d, position):
    """Perspective-correct viewport Y (clip-space Y divided by W)."""
    clip = region_3d.perspective_matrix @ position.to_4d()
    if abs(clip.w) < 1e-8:
        return (region_3d.view_matrix @ position.to_4d()).y
    return clip.y / clip.w

def topology_flow_values(region, obj):
    """Normalised geodesic distance from one selected open boundary.

    The distance travels ALONG mesh edges, not along an absolute X/Y/Z axis.
    Two sleeve opening rings map to 0 and about 1 even when bent.
    """
    region_set = set(region)
    verts = {v for f in region for v in f.verts}
    edges = {e for f in region for e in f.edges if e.verts[0] in verts and e.verts[1] in verts}
    if not verts:
        return {}
    positions = {v: obj.matrix_world @ v.co for v in verts}
    adjacency = {v: [] for v in verts}
    for e in edges:
        a, b = e.verts
        weight = (positions[a] - positions[b]).length
        adjacency[a].append((b, weight))
        adjacency[b].append((a, weight))

    # A boundary edge has only one selected face attached. Find connected
    # boundary loops, so the whole cuff gets V=0 rather than a single vertex.
    boundary = [e for e in edges if sum(f in region_set for f in e.link_faces) == 1]
    bound_adj = {}
    for e in boundary:
        a, b = e.verts
        bound_adj.setdefault(a, set()).add(b)
        bound_adj.setdefault(b, set()).add(a)
    loops = []
    remaining = set(bound_adj)
    while remaining:
        seed = remaining.pop()
        component = {seed}
        pending = [seed]
        while pending:
            for neighbor in bound_adj[pending.pop()]:
                if neighbor in remaining:
                    remaining.remove(neighbor)
                    component.add(neighbor)
                    pending.append(neighbor)
        loops.append(component)

    if len(loops) >= 2:
        # The two largest open rings are generally the start/end of a sleeve.
        rings = sorted(loops, key=lambda group: len(group), reverse=True)[:2]
        centers = [sum((positions[v] for v in ring), Vector((0, 0, 0))) / len(ring)
                   for ring in rings]
        difference = centers[1] - centers[0]
        axis = max(range(3), key=lambda i: abs(difference[i]))
        seeds = rings[0] if centers[0][axis] <= centers[1][axis] else rings[1]
    elif loops and len(loops[0]) < len(verts) * .65:
        # One genuine opening (for example a sleeve with its other end capped).
        seeds = loops[0]
    else:
        # Closed mesh or an open planar patch with perimeter-only boundary:
        # start from one end of the longest axis, not the entire perimeter.
        axis = max(range(3), key=lambda i: max(p[i] for p in positions.values()) -
                   min(p[i] for p in positions.values()))
        coord_min = min(p[axis] for p in positions.values())
        coord_max = max(p[axis] for p in positions.values())
        tolerance = max(1e-6, (coord_max-coord_min)*.025)
        seeds = {v for v in verts if positions[v][axis] <= coord_min + tolerance}

    # Multi-source Dijkstra returns world-space geodesic distances. Index is
    # a tie-breaker so BMesh vertex objects are never heap-compared.
    distances = {v: math.inf for v in verts}
    heap = []
    for ordinal, v in enumerate(seeds):
        distances[v] = 0.0
        heapq.heappush(heap, (0.0, ordinal, v))
    counter = len(heap)
    while heap:
        distance, _, v = heapq.heappop(heap)
        if distance > distances[v]:
            continue
        for other, weight in adjacency[v]:
            next_distance = distance + weight
            if next_distance < distances[other]:
                distances[other] = next_distance
                heapq.heappush(heap, (next_distance, counter, other))
                counter += 1
    maximum = max((d for d in distances.values() if math.isfinite(d)), default=0)
    if maximum < 1e-8:
        return {v: 0.5 for v in verts}
    return {v: clamp(distances[v] / maximum) if math.isfinite(distances[v]) else 0.5
            for v in verts}

def world_normal(obj, loop, normal_matrix):
    n = loop.vert.normal if loop.face.smooth else loop.face.normal
    n = normal_matrix @ n
    return n.normalized() if n.length_squared > 1e-18 else Vector((0,0,1))

def bvh_world(obj, bm=None, depsgraph=None):
    if bm is not None:
        bm.verts.index_update()
        verts = [obj.matrix_world @ v.co for v in bm.verts]
        polys = [tuple(v.index for v in f.verts) for f in bm.faces if not f.hide]
    else:
        evaluated = obj.evaluated_get(depsgraph)
        mesh = evaluated.to_mesh()
        try:
            verts = [evaluated.matrix_world @ v.co for v in mesh.vertices]
            polys = [tuple(p.vertices) for p in mesh.polygons]
        finally:
            evaluated.to_mesh_clear()
    return BVHTree.FromPolygons(verts,polys,all_triangles=False) if polys else None

def occluders(context, target, s, cache):
    trees=[]
    depsgraph=context.evaluated_depsgraph_get()
    for obj in context.view_layer.objects:
        if obj.type != 'MESH':
            continue
        if obj == target:
            if not s.self_ao:
                continue
        elif not s.scene_ao or not obj.visible_get():
            continue
        key=obj.as_pointer()
        if key not in cache:
            bm=bmesh.from_edit_mesh(obj.data) if obj.mode=='EDIT' else None
            cache[key]=bvh_world(obj,bm,depsgraph)
        if cache[key] is not None:
            trees.append(cache[key])
    return trees

def ambient_occlusion(point, normal, trees, s):
    if not trees or not s.ao_enabled or s.ao_strength <= 0:
        return 0.
    # Deterministic cosine-weighted hemisphere (golden-angle spiral).
    axis = Vector((0,0,1)) if abs(normal.z)<.99 else Vector((1,0,0))
    tangent = normal.cross(axis).normalized()
    bitangent = normal.cross(tangent)
    origin = point + normal*s.bias
    total=0.
    for i in range(s.rays):
        r=math.sqrt((i+.5)/s.rays)
        angle=i*math.pi*(3-math.sqrt(5))
        direction=(tangent*(r*math.cos(angle))+bitangent*(r*math.sin(angle))+normal*math.sqrt(1-r*r))
        closest=s.ao_distance
        hit=False
        for tree in trees:
            location, _, _, distance=tree.ray_cast(origin,direction,closest)
            if location is not None and distance is not None:
                closest=distance
                hit=True
        if hit:
            total += clamp(1-closest/s.ao_distance) if s.falloff else 1.
    return total/s.rays

def uv_layer(bm, create=False):
    layer=bm.loops.layers.uv.get(UV_NAME)
    if layer is None and create:
        old=bm.loops.layers.uv.active
        layer=bm.loops.layers.uv.new(UV_NAME)
        if old:
            for f in bm.faces:
                for l in f.loops:
                    l[layer].uv=l[old].uv
    return layer or (bm.loops.layers.uv.active if not create else None)

def ao_layers(bm):
    ints, floats=bm.loops.layers.int,bm.loops.layers.float
    return ints.get(MODE) or ints.new(MODE), floats.get(DELTA) or floats.new(DELTA)

def material_slot(obj, mat):
    for i,m in enumerate(obj.data.materials):
        if m==mat:
            return i
    if len(obj.data.materials)==0:
        obj.data.materials.append(None)
    obj.data.materials.append(mat)
    return len(obj.data.materials)-1

def update_mesh(obj):
    bmesh.update_edit_mesh(obj.data,loop_triangles=False,destructive=False)

def sample_selected_ao(obj,faces,normal_matrix,trees,s):
    if not trees or not s.ao_enabled or s.ao_strength<=0:
        return {}
    raw={}
    loop_keys={}
    for f in faces:
        for l in f.loops:
            n=world_normal(obj,l,normal_matrix)
            key=(l.vert,tuple(round(x,5) for x in n))
            loop_keys[l]=key
            if key not in raw:
                raw[key]=ambient_occlusion(obj.matrix_world @ l.vert.co,n,trees,s)
    # Smooth only along selected face edges with similar normals, preserving hard creases.
    if s.smoothing:
        adjacency={k:set() for k in raw}
        for f in faces:
            for l in f.loops:
                a,b=loop_keys[l],loop_keys[l.link_loop_next]
                if sum(x*y for x,y in zip(a[1],b[1]))>.5:
                    adjacency[a].add(b)
                    adjacency[b].add(a)
        for _ in range(s.smoothing):
            raw={k:(.5*v+.5*sum(raw[n] for n in adjacency[k])/len(adjacency[k]))
                 if adjacency[k] else v for k,v in raw.items()}
    return {l:raw[key] for l,key in loop_keys.items()}

def apply_profile(context, profile):
    s=context.scene.gradient_mapper
    if s.image is None:
        raise ValueError("Generate or load a gradient map first.")
    selected=list(targets(context))
    if not selected:
        raise ValueError("Select mesh faces in Edit Mode.")
    if s.bands > s.image.size[0]:
        raise ValueError("Band count exceeds image width.")
    s.index=min(s.index,s.bands-1)
    mat=shared_material(s.image) if s.assign_material else None
    cache={}
    count=0
    view = viewport_projection(context) if s.projection == 'SCREEN' else None
    front = (view.view_rotation @ Vector((0,0,1))).normalized() if view else None
    for obj,bm,faces in selected:
        uv=uv_layer(bm,True)
        modes,deltas=ao_layers(bm)
        slot=material_slot(obj,mat) if mat else None
        normal_matrix=obj.matrix_world.to_3x3().inverted_safe().transposed()
        solid=profile=="Solid Shaded"
        trees=occluders(context,obj,s,cache) if s.ao_enabled and not solid else []
        values=sample_selected_ao(obj,faces,normal_matrix,trees,s)
        # Topology Flow needs connected regions to avoid crossing empty space,
        # including when the overall bounds setting is Selection or Object.
        region_mode = 'ISLANDS' if s.projection == 'TOPO_FLOW' else s.bounds
        for region in groups(faces,region_mode):
            verts=list(bm.verts) if s.bounds=='OBJECT' and s.projection!='TOPO_FLOW' else {v for f in region for v in f.verts}
            if s.projection == 'TOPO_FLOW':
                flow=topology_flow_values(region,obj)
            elif s.projection == 'SCREEN':
                positions={v:projected_screen_y(view,obj.matrix_world @ v.co) for v in verts}
                low, high = min(positions.values()), max(positions.values())
                span=high-low
            else:
                positions={v:(obj.matrix_world @ v.co).z for v in verts}
                low, high = min(positions.values()), max(positions.values())
                span=high-low
            for f in region:
                if slot is not None:
                    f.material_index=slot
                count+=1
                for l in f.loops:
                    n=world_normal(obj,l,normal_matrix)
                    lighting_axis = n.dot(front) if front is not None else n.z
                    h=(flow[l.vert] if s.projection=='TOPO_FLOW' else
                       clamp((positions[l.vert]-low)/span) if span>1e-8 else
                       clamp(.46+.54*lighting_axis))
                    base=s.solid_value if solid else profile_value(profile,h,lighting_axis,s.height_mix,s.repeats,s.phase)
                    occ=0. if solid else values.get(l,0.)
                    v=clamp(base*(1-s.ao_strength*occ))
                    l[uv].uv=(u_center(s.index,s.bands),v)
                    l[modes]=2 if solid else 1
                    l[deltas]=base-v
        update_mesh(obj)
        # Make the exportable gradient map active; preserve other layers.
        obj.data.uv_layers.active=obj.data.uv_layers.get(UV_NAME)
        obj.data.uv_layers.get(UV_NAME).active_render=True
    return count

def adjust_uvs(context, action):
    s=context.scene.gradient_mapper
    count=0
    for obj,bm,faces in targets(context):
        uv=uv_layer(bm)
        if uv is None:
            continue
        if action=='INDEX' and not s.image:
            raise ValueError("Generate or load a gradient map first.")
        loops=[l for f in faces for l in f.loops]
        ys=[l[uv].uv.y for l in loops]
        avg=sum(ys)/len(ys)
        lo,hi=min(ys),max(ys)
        mode=bm.loops.layers.int.get(MODE)
        delta=bm.loops.layers.float.get(DELTA)
        def transform(v):
            if action=='UP10': return clamp(v+.10)
            if action=='DOWN10': return clamp(v-.10)
            if action=='UP1': return clamp(v+.01)
            if action=='DOWN1': return clamp(v-.01)
            if action=='FLIP': return 1-v
            if action=='FLAT': return avg
            if action in {'EXPAND','CONTRAST_UP10'}: return clamp(avg+(v-avg)*1.10)
            if action=='CONTRAST_UP1': return clamp(avg+(v-avg)*1.01)
            if action=='CONTRAST_DOWN1': return clamp(avg+(v-avg)*.99)
            if action in {'COMPRESS','CONTRAST_DOWN10'}: return clamp(avg+(v-avg)*.90)
            if action=='NORMALIZE': return clamp((v-lo)/(hi-lo)) if hi-lo>1e-8 else v
            return v
        for l in loops:
            if action=='INDEX':
                l[uv].uv.x=u_center(s.index,s.bands)
                continue
            old=l[uv].uv.y
            new=transform(old)
            l[uv].uv.y=new
            if mode and delta and l[mode]:
                if action=='FLAT':
                    l[mode]=2
                    l[delta]=0.
                else:
                    l[delta]=transform(clamp(old+l[delta]))-new
        count+=len(faces)
        update_mesh(obj)
    return count

def recalc_ao(context):
    s=context.scene.gradient_mapper
    cache={}
    count=0
    for obj,bm,faces in targets(context):
        uv=bm.loops.layers.uv.get(UV_NAME)
        mode=bm.loops.layers.int.get(MODE)
        delta=bm.loops.layers.float.get(DELTA)
        if not (uv and mode and delta):
            continue
        trees=occluders(context,obj,s,cache) if s.ao_enabled else []
        normal_matrix=obj.matrix_world.to_3x3().inverted_safe().transposed()
        values=sample_selected_ao(obj,[f for f in faces if any(l[mode]==1 for l in f.loops)],normal_matrix,trees,s)
        for f in faces:
            touched=False
            for l in f.loops:
                if l[mode]!=1:
                    continue
                old=l[uv].uv.y
                base=clamp(old+l[delta])
                n=world_normal(obj,l,normal_matrix)
                occ=values.get(l,0.)
                new=clamp(base*(1-s.ao_strength*occ))
                l[uv].uv.y=new
                l[delta]=base-new
                touched=True
            count+=int(touched)
        update_mesh(obj)
    return count

class GM_OT_Generate(bpy.types.Operator):
    bl_idname="gm.generate_map"
    bl_label="Generate Map"
    bl_options={'REGISTER','UNDO'}
    reuse: BoolProperty(default=False)
    def execute(self,context):
        try:
            im=generate_map(context.scene.gradient_mapper,self.reuse)
        except (RuntimeError,ValueError) as e:
            self.report({'ERROR'},str(e)); return {'CANCELLED'}
        self.report({'INFO'}, f"Created {im.name} ({im.size[0]} × {im.size[1]})")
        return {'FINISHED'}

class GM_OT_GeneratePreset(bpy.types.Operator):
    bl_idname="gm.generate_preset"
    bl_label="4-Colour Preset"
    bl_description="Create a single 4-band gradient atlas: mid grey, blue, red, yellow"
    bl_options={'REGISTER','UNDO'}
    def execute(self,context):
        try:
            im=generate_basic_preset(context.scene.gradient_mapper)
        except (RuntimeError,ValueError) as e:
            self.report({'ERROR'},str(e)); return {'CANCELLED'}
        self.report({'INFO'},f"Created {im.name}: Grey / Blue / Red / Yellow")
        return {'FINISHED'}

class GM_OT_Load(bpy.types.Operator,ImportHelper):
    bl_idname="gm.load_map"
    bl_label="Load Map"
    bl_options={'REGISTER','UNDO'}
    filter_glob: StringProperty(default="*.png;*.jpg;*.jpeg;*.tga;*.bmp;*.exr;*.tif;*.tiff;*.webp",options={'HIDDEN'})
    def execute(self,context):
        try:
            image=bpy.data.images.load(self.filepath,check_existing=True)
        except RuntimeError as e:
            self.report({'ERROR'},str(e)); return {'CANCELLED'}
        s=context.scene.gradient_mapper
        s.image=image
        image_changed(s,context)
        parsed=parse_suffix(Path(self.filepath).name)
        if not parsed:
            self.report({'WARNING'},"No _heightxbands suffix; set Band count manually.")
        elif parsed[0]!=image.size[1]:
            self.report({'WARNING'},"Suffix height differs from actual image height; check atlas settings.")
        return {'FINISHED'}

class GM_OT_Save(bpy.types.Operator,ExportHelper):
    bl_idname="gm.save_map"
    bl_label="Save Map PNG"
    filename_ext=".png"
    filter_glob: StringProperty(default="*.png",options={'HIDDEN'})
    @classmethod
    def poll(cls,context):
        return bool(context.scene.gradient_mapper.image)
    def invoke(self,context,event):
        s=context.scene.gradient_mapper
        name=re.sub(r'_(\d+)x(\d+)(?:\.[^.]+)?$','',Path(s.image.name).stem)
        self.filepath=f"{name}_{s.image.size[1]}x{s.bands}.png"
        return ExportHelper.invoke(self,context,event)
    def execute(self,context):
        s=context.scene.gradient_mapper
        im=s.image
        # Temporary copy avoids changing the original image's path/format.
        copy=im.copy()
        try:
            copy.filepath_raw=self.filepath
            copy.file_format='PNG'
            copy.save()
        except (RuntimeError,ValueError) as e:
            self.report({'ERROR'},str(e)); return {'CANCELLED'}
        finally:
            bpy.data.images.remove(copy)
        self.report({'INFO'},"Gradient map saved")
        return {'FINISHED'}

def select_band(context, index):
    """Pick the next material's band and recolor only already-mapped selected faces."""
    s=context.scene.gradient_mapper
    s.index=max(0,min(index,s.bands-1))
    s.band_page=s.index//8
    if context.mode!='EDIT_MESH' or not s.image:
        return 0
    if s.bands>s.image.size[0]:
        return 0
    count=0
    u=u_center(s.index,s.bands)
    for obj,bm,faces in targets(context):
        uv=bm.loops.layers.uv.get(UV_NAME)
        if uv is None:
            continue
        mode=bm.loops.layers.int.get(MODE)
        touched=0
        for f in faces:
            # Leave unassigned faces alone if the add-on tracks their status.
            # Imported meshes with a dedicated GradientUV but no metadata are
            # treated as already mapped.
            if mode is not None and not all(l[mode] for l in f.loops):
                continue
            for l in f.loops:
                l[uv].uv.x=u
            touched+=1
        if touched:
            update_mesh(obj)
            count+=touched
    return count

class GM_OT_SelectBand(bpy.types.Operator):
    bl_idname="gm.select_band"
    bl_label="Select Gradient Band"
    bl_description="Choose a color band and recolor selected gradient-mapped faces without changing their Y shading"
    bl_options={'REGISTER','UNDO'}
    index: IntProperty(min=0,max=255)
    def execute(self,context):
        count=select_band(context,self.index)
        if count:
            self.report({'INFO'},f"Recolored {count} faces")
        return {'FINISHED'}

class GM_OT_BandPage(bpy.types.Operator):
    bl_idname="gm.band_page"
    bl_label="Browse Gradient Bands"
    bl_description="Browse bands without changing the color or UVs"
    direction: IntProperty(default=1)
    def execute(self,context):
        s=context.scene.gradient_mapper
        s.band_page=max(0,min((s.bands-1)//8,s.band_page+self.direction))
        return {'FINISHED'}

class GM_OT_Index(bpy.types.Operator):
    bl_idname="gm.step_index"
    bl_label="Step Gradient Index"
    bl_options={'REGISTER','UNDO'}
    direction: IntProperty(default=1)
    def execute(self,context):
        s=context.scene.gradient_mapper
        select_band(context,(s.index+self.direction)%s.bands)
        return {'FINISHED'}

class EditOperator:
    @classmethod
    def poll(cls,context):
        return context.mode=='EDIT_MESH'

class GM_OT_Apply(EditOperator,bpy.types.Operator):
    bl_idname="gm.apply_material"
    bl_label="Apply Gradient Material"
    bl_options={'REGISTER','UNDO'}
    profile: EnumProperty(items=[(p,p,p) for p in PROFILES],default="Diffuse")
    def execute(self,context):
        try:
            count=apply_profile(context,self.profile)
        except ValueError as e:
            self.report({'WARNING'},str(e)); return {'CANCELLED'}
        self.report({'INFO'},f"{self.profile}: {count} faces")
        return {'FINISHED'}

TONE_ACTIONS=[('UP10','Lighten 10%'),('UP1','Lighten 1%'),('DOWN1','Darken 1%'),('DOWN10','Darken 10%')]
CONTRAST_ACTIONS=[('CONTRAST_UP10','Increase 10%'),('CONTRAST_UP1','Increase 1%'),
                  ('CONTRAST_DOWN1','Decrease 1%'),('CONTRAST_DOWN10','Decrease 10%')]
ACTIONS=TONE_ACTIONS+CONTRAST_ACTIONS+[
    ('FLIP','Flip Y'),('FLAT','Flatten Y'),('NORMALIZE','Normalize Y'),
    # Preserve the original operator actions for scripts and existing shortcuts.
    ('EXPAND','Expand Y'),('COMPRESS','Compress Y'),('INDEX','Change Gradient Index')]
class GM_OT_Adjust(EditOperator,bpy.types.Operator):
    bl_idname="gm.adjust_uv"
    bl_label="Adjust Gradient UVs"
    bl_options={'REGISTER','UNDO'}
    action: EnumProperty(items=[(key,name,name) for key,name in ACTIONS])
    def execute(self,context):
        try:
            count=adjust_uvs(context,self.action)
        except ValueError as e:
            self.report({'WARNING'},str(e)); return {'CANCELLED'}
        if not count:
            self.report({'WARNING'},"Select faces with a UV map."); return {'CANCELLED'}
        return {'FINISHED'}

class GM_OT_Recalculate(EditOperator,bpy.types.Operator):
    bl_idname="gm.recalculate_ao"
    bl_label="Recalculate AO"
    bl_options={'REGISTER','UNDO'}
    def execute(self,context):
        count=recalc_ao(context)
        if not count:
            self.report({'WARNING'},"Select previously gradient-mapped non-solid faces."); return {'CANCELLED'}
        self.report({'INFO'},f"Updated AO on {count} faces")
        return {'FINISHED'}

def fold(layout,s,prop,text):
    row=layout.row()
    row.prop(s,prop,text=text,icon='TRIA_DOWN' if getattr(s,prop) else 'TRIA_RIGHT',emboss=False)
    return getattr(s,prop)

class GM_PT_Panel(bpy.types.Panel):
    bl_idname="GM_PT_gradient_mapper"
    bl_label="Gradient Mapper"
    bl_space_type='VIEW_3D'
    bl_region_type='UI'
    bl_category="Gradient Mapper"
    def draw(self,context):
        s=context.scene.gradient_mapper
        layout=self.layout
        box=layout.box()
        box.label(text="Gradient Map")
        row=box.row(align=True)
        row.operator("gm.generate_map",text="Generate Map")
        row.operator("gm.load_map",text="Load Map",icon='FILE_FOLDER')
        box.operator("gm.generate_preset",text="4-Colour Preset: Grey / Blue / Red / Yellow",icon='COLOR')
        box.template_ID(s,"image")
        if s.image:
            # Single continuous image preview; the numbered buttons below
            # directly choose the corresponding U band.
            preview=s.image.preview
            if preview and preview.icon_id:
                box.template_icon(icon_value=preview.icon_id,scale=7)
        page=min(s.band_page,(s.bands-1)//8)
        start=page*8
        end=min(start+8,s.bands)
        row=box.row(align=True)
        row.scale_y=1.15
        for i in range(start,end):
            row.operator("gm.select_band",text=str(i),depress=(i==s.index)).index=i
        if s.bands>8:
            row=box.row(align=True)
            prev=row.row(align=True); prev.enabled=page>0
            prev.operator("gm.band_page",text="",icon='TRIA_LEFT').direction=-1
            row.label(text=f"Bands {start}–{end-1} / {s.bands}")
            nxt=row.row(align=True); nxt.enabled=end<s.bands
            nxt.operator("gm.band_page",text="",icon='TRIA_RIGHT').direction=1
        box.label(text=f"Index {s.index}  •  U = {u_center(s.index,s.bands):.4f}")
        if s.image:
            box.label(text=f"Image: {s.image.size[0]} × {s.image.size[1]} px")
            box.operator("gm.save_map",icon='EXPORT')
        box.prop(s,"resolution")
        box.prop(s,"bands")
        if s.image and s.bands>s.image.size[0]:
            box.label(text="More bands than pixels",icon='ERROR')
        if fold(box,s,"show_colors","Edit Gradient Colors"):
            box.prop(s,"map_name")
            box.prop(s,"band_width")
            if s.colors and s.index<len(s.colors):
                c=s.colors[s.index]
                box.prop(c,"shadow")
                box.prop(c,"mid")
                box.prop(c,"highlight")
                if s.image and s.image.get("gm_generated"):
                    box.operator("gm.generate_map",text="Update Generated Map").reuse=True
            else:
                box.label(text="Generate once to initialise colors")
        box=layout.box()
        box.label(text="Projection")
        box.prop(s,"bounds")
        box.prop(s,"projection",text="Type")
        if s.projection=='SCREEN':
            box.label(text="Uses current 3D viewport",icon='VIEW_CAMERA')
        elif s.projection=='TOPO_FLOW':
            box.label(text="Follows selected mesh edges",icon='MOD_CURVE')
            box.label(text="Flip Y to reverse flow")
        else:
            box.label(text="World lighting: +Z")
        box=layout.box()
        box.label(text="Apply Material")
        col=box.column(align=True)
        col.enabled=context.mode=='EDIT_MESH' and bool(s.image)
        for a,b in zip(PROFILES[0:6:2],PROFILES[1:6:2]):
            row=col.row(align=True)
            for p in (a,b):
                row.operator("gm.apply_material",text=p).profile=p
        col.operator("gm.apply_material",text="Solid Shaded").profile="Solid Shaded"
        if context.mode!='EDIT_MESH':
            box.label(text="Enter Edit Mode and select faces",icon='INFO')
        box=layout.box()
        box.label(text="UV Adjustments")
        col=box.column()
        col.enabled=context.mode=='EDIT_MESH'
        row=col.row(align=True)
        left=row.column(align=True); right=row.column(align=True)
        left.label(text="Tone"); right.label(text="Contrast")
        for key,name in TONE_ACTIONS:
            left.operator("gm.adjust_uv",text=name).action=key
        for key,name in CONTRAST_ACTIONS:
            right.operator("gm.adjust_uv",text=name).action=key
        col.operator("gm.adjust_uv",text="Flip Y").action='FLIP'
        box=layout.box()
        if fold(box,s,"show_ao","Ambient Occlusion"):
            box.prop(s,"ao_enabled")
            box.prop(s,"ao_strength")
            box.prop(s,"ao_distance")
            box.prop(s,"rays")
            box.prop(s,"self_ao")
            box.prop(s,"scene_ao")
            box.prop(s,"falloff")
            box.prop(s,"smoothing")
            box.prop(s,"bias")
            box.operator("gm.recalculate_ao")
        if fold(layout,s,"show_advanced","Advanced Settings"):
            layout.prop(s,"height_mix")
            layout.prop(s,"solid_value")
            layout.prop(s,"repeats")
            layout.prop(s,"phase")
            layout.prop(s,"assign_material")
            layout.operator("gm.adjust_uv",text="Normalize Y").action='NORMALIZE'

CLASSES=(GM_Color, GM_Settings, GM_OT_Generate, GM_OT_GeneratePreset, GM_OT_Load, GM_OT_Save, GM_OT_SelectBand, GM_OT_BandPage, GM_OT_Index,
         GM_OT_Apply, GM_OT_Adjust, GM_OT_Recalculate, GM_PT_Panel)

def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.gradient_mapper=PointerProperty(type=GM_Settings)

def unregister():
    del bpy.types.Scene.gradient_mapper
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)

if __name__ == "__main__":
    register()
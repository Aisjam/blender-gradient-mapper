"""Selection-driven gradient atlas UV texturing."""
bl_info = {
    "name": "Gradient Mapper", "author": "Aisjam", "version": (0, 5, 8),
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

UV_NAME = "UVMap"
LEGACY_UV_NAME = "GradientUV"
DELTA = "_gm_ao_delta"
MODE = "_gm_mode"
U_LOCAL = "_gm_u_local"
U_MODE = "_gm_u_mode"
# The former Metallic/Glossy algorithms are preserved as Folded Metal and
# Soft Highlight, after Brushed and Toon. Metallic and Glossy now use sharper,
# quadratic-response highlights.
PROFILES = ("Diffuse", "Matte", "Metallic", "Glossy", "Brushed", "Toon",
            "Folded Metal", "Soft Highlight", "Solid Shaded", "Custom")
DEFAULTS = (
    # A neutral grey plus blue, red, yellow; neutral/base colour is at V=0.5.
    ((.19,.19,.19), (.53,.53,.53), (.91,.91,.91)),
    ((.10,.14,.46), (.329,.392,1.0), (.76,.80,1.0)),
    ((.36,.025,.03), (1.0,.094,.098), (1.0,.72,.72)),
    ((.36,.25,.005), (1.0,.77,0.0), (1.0,.95,.66)),
)
TAU = 2 * math.pi
SIZES = tuple(8 * (2 ** i) for i in range(7))  # 8, 16, 32, 64, 128, 256, 512
X_MODES = {'ZERO': 0, 'INDEX': 1, 'ONE': 2}


def clamp(v):
    return max(0.0, min(1.0, v))

def parse_suffix(name):
    # Also accept datablock duplicate suffix .001.
    match = re.search(r"_(\d+)x(\d+)(?:\.[a-zA-Z]+)?(?:\.\d{3})?$", name, re.I)
    return tuple(map(int, match.groups())) if match else None

def bounded_uv_y(value, boundary):
    """UV Y mapping for edits; REPEAT and MIRROR intentionally stay unbounded.

    Sampling is controlled by the Image Texture node extension. This is key:
    wrapping the numeric V modulo 1 here loses useful repeat/mirror information
    when artists make further contrast and brightness edits.
    """
    return clamp(value) if boundary == 'CLAMP' else value

def adjusted_value(action, value, average, low, high, boundary='CLAMP'):
    """Pure adjustment shared by buttons and the scroll-wheel modal tool."""
    add = {'UP10': .10, 'UP1': .01, 'DOWN10': -.10, 'DOWN1': -.01}
    multiply = {'EXPAND': 1.10, 'CONTRAST_UP10': 1.10,
                'CONTRAST_UP1': 1.01, 'CONTRAST_DOWN1': .99,
                'COMPRESS': .90, 'CONTRAST_DOWN10': .90}
    if action in add:
        result = value + add[action]
    elif action in multiply:
        result = average + (value - average)*multiply[action]
    elif action == 'FLIP':
        # Reverse around the gradient's base-range midpoint, preserving wraps.
        result = 1.0 - value
    elif action == 'FLAT':
        result = average
    elif action == 'NORMALIZE' and high-low > 1e-8:
        result = (value-low)/(high-low)
    else:
        result = value
    return bounded_uv_y(result, boundary)

def boosted_occlusion(raw_ao, boost):
    """Nonlinear occlusion gain; 1.0 reproduces v0.5.1 shading.

    A surface close to an occluder may have only a few hemisphere rays hit.
    Raising the slider from Strength=0 to 1 cannot amplify that tiny fraction;
    exponentiating the *unoccluded* fraction makes low hit counts useful while
    preserving exactly 0 for open space and exactly 1 for fully blocked space.
    """
    raw_ao = clamp(raw_ao)
    return -math.expm1(max(1.0, boost) * math.log1p(-raw_ao)) if raw_ao < 1.0 else 1.0


def shade_ao_uv(base, raw_ao, strength, boost, boundary):
    """Apply stronger AO in UV Y, leaving band selection/U untouched."""
    shadow = clamp(strength) * boosted_occlusion(raw_ao, boost)
    return bounded_uv_y(base * (1.0 - shadow), boundary)


def u_center(index, count):
    return (max(0, min(index, count-1)) + .5) / count

def parabolic_peak(value, center, half_width):
    """Compact quadratic highlight: zero outside its horizontal support.

    Unlike Gaussian or triangle-wave bands, this gives a crisp but curved
    highlight. The vertex density determines how well it can be represented.
    """
    distance = (value-center) / max(1e-6, half_width)
    return max(0.0, 1.0 - distance*distance)


def profile_value(profile, h, normal_z, height_mix, repeats=1.5, phase=.12,
                  custom_mapping=None):
    # +Z light: upward normals bright, undersides dark. Height is selection-relative.
    light = clamp(.46 + .54 * normal_z)
    t = clamp(height_mix*h + (1-height_mix)*light)
    if profile == "Diffuse":
        return t
    if profile == "Matte":
        return .30 + .40*t
    if profile == "Metallic":
        # Two hard parabolic highlights separated by a dark reflection break.
        # More dramatic than the old triangular Folded Metal response.
        first = parabolic_peak(t, .28, .23)
        second = parabolic_peak(t, .79, .16)
        return .025 + .95 * max(first, second) * (.83 + .17*light)
    if profile == "Glossy":
        # A very narrow quadratic specular band on a relatively dark base.
        return clamp(.045 + .13*t + .82*parabolic_peak(t, .70, .165))
    if profile == "Folded Metal":
        # The original v0.3.0 Metallic behaviour, unchanged.
        return .07 + .88*(1-abs((h*2*repeats+phase)%2-1)) * (.72+.28*light)
    if profile == "Soft Highlight":
        # The original v0.3.0 Glossy behaviour, unchanged.
        return clamp(.18 + .27*t + .55*math.exp(-((h-.68)/.105)**2))
    if profile == "Custom":
        # Native editable Blender CurveMapping, evaluated at the projected
        # height/normal input and baked into Y like every other profile.
        if custom_mapping is None:
            return t
        return custom_mapping.evaluate(custom_mapping.curves[0], t)
    if profile == "Brushed":
        return .12 + .70*(.5-.5*math.cos(h*TAU*5))*(.72+.28*light)
    if profile == "Toon":
        return (.17,.5,.86)[min(2,int(t*3))]
    return .65

# UI-only thumbnails. They are icon previews in memory, not additional atlas
# textures/materials. Each thumbnail shares a column with its numbered index
# button, so they stay aligned as the sidebar is resized.
_BAND_PREVIEWS = None
_BAND_PIXELS = {}

def update_preview(image):
    """Invalidate stale swatches when an atlas is created/edited/loaded."""
    global _BAND_PREVIEWS
    _BAND_PIXELS.clear()
    if _BAND_PREVIEWS is not None:
        try:
            import bpy.utils.previews
            bpy.utils.previews.remove(_BAND_PREVIEWS)
        except (RuntimeError, ReferenceError, ValueError):
            pass
        _BAND_PREVIEWS = None


def band_icon(image, band, bands):
    """Return a per-band vertical-ramp icon from the *same* atlas image.

    Blender's normal image preview cannot be stretched independently on X/Y.
    This displays one swatch per band and its matching index button in the
    same UI column, avoiding the misalignment of a centred full-image icon.
    """
    global _BAND_PREVIEWS
    if image is None or bands < 1:
        return 0
    try:
        import numpy as np
        import bpy.utils.previews
        if _BAND_PREVIEWS is None:
            _BAND_PREVIEWS = bpy.utils.previews.new()
        w, h = image.size
        if w < 1 or h < 1 or w * h > 8_388_608:
            return 0
        key = f'{image.as_pointer()}_{bands}_{band}'
        if key not in _BAND_PREVIEWS:
            pixel_key = (image.as_pointer(), w, h)
            pixels = _BAND_PIXELS.get(pixel_key)
            if pixels is None:
                pixels = np.empty(w * h * 4, dtype=np.float32)
                image.pixels.foreach_get(pixels)
                pixels = pixels.reshape(h, w, 4)
                _BAND_PIXELS[pixel_key] = pixels
            # Each icon displays its FULL index cell, stretched to a square.
            # Imported atlases with horizontal detail are therefore previewed
            # faithfully rather than sampling only the centre column.
            x0 = band * w / bands
            x1 = (band+1) * w / bands
            xs = np.clip(np.linspace(x0, x1, 64, endpoint=False).astype(np.int32), 0, w-1)
            ys = np.linspace(0, h-1, 64).astype(np.int32)
            swatch = pixels[ys[:, None], xs[None, :], :]
            icon = _BAND_PREVIEWS.new(key)
            icon.image_size = (64, 64)
            icon.image_pixels_float = swatch.astype(np.float32).ravel()
        return _BAND_PREVIEWS[key].icon_id
    except (RuntimeError, ReferenceError, ValueError, AttributeError, TypeError, ImportError, KeyError):
        return 0


def band_u(index, count, local=0.5, image_width=128):
    """U strictly within a particular colour band, padded half a texel.

    INDEX uses the entire band width (minus filtering protection), ZERO uses
    local=0.5, and ONE is handled separately with the full image interval.
    """
    count=max(1,int(count))
    index=max(0,min(int(index),count-1))
    local=clamp(local)
    half_texel=min(.49, (0.5 * count) / max(1,image_width))
    inside=half_texel + local*(1-2*half_texel)
    return (index+inside) / count


def full_u(local, image_width=128):
    """U spanning the entire image but remaining inside the outer texels."""
    padding=min(.49, .5/max(1,image_width))
    return padding + clamp(local)*(1-2*padding)


def remap_band_u(old_u, local, target_index, bands, image_width, mode):
    """Reindex a mapped corner without destroying its X variation."""
    if mode == X_MODES['ONE']:
        return old_u  # Full-atlas mode is not a particular index.
    if mode == X_MODES['INDEX']:
        return band_u(target_index, bands, local, image_width)
    return band_u(target_index, bands, .5, image_width)

def image_changed(s, context):
    if not s.image:
        return
    parsed = parse_suffix(Path(s.image.filepath).name) or parse_suffix(s.image.name)
    if parsed:
        h, n = parsed
        if 1 <= n <= 256:
            s.bands = n
        if h in SIZES:
            s.resolution = str(h)
    elif s.image.size[1] in SIZES:
        s.resolution = str(s.image.size[1])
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
    resolution: EnumProperty(name="Gradient Size", description="Generated image dimensions (square, in pixels)",
        items=[(str(size), f"{size} × {size}", f"Generate a {size} × {size} pixel gradient atlas") for size in SIZES],
        default='128')
    map_name: StringProperty(name="Map name", default="Gradient_Map")
    colors: CollectionProperty(type=GM_Color)
    bounds: EnumProperty(name="Bounds", items=[
        ('SELECTION','Selection','One range per selected object region'),
        ('ISLANDS','Connected Islands','Independent selected edge-connected regions'),
        ('OBJECT','Object','Use full object bounds')], default='SELECTION')
    projection: EnumProperty(name="Projection", items=[
        ('TOP_DOWN','Top Down (+Z)','Project selected geometry by world-space height and normals'),
        ('SCREEN','Screen (View)','Map vertical gradient from the current 3D viewport projection'),
        ('TOPO_FLOW','Topology Flow','Follow mesh edges from one open boundary to the other, useful on bent sleeves'),
        ('WORLD_X','World X','Project along world X, useful for side-facing geometry'),
        ('WORLD_Y','World Y','Project along world Y, useful for front/back-facing geometry'),
        ('LOCAL_Z','Object Local Z','Project along local Z regardless of object rotation'),
        ('RADIAL','Radial (XY)','Project by distance from the selected region center in world XY')
    ], default='TOP_DOWN')
    x_scale: EnumProperty(name="X Scale", items=[
        ('ZERO','Zero','All selected U values sit at the selected band centre'),
        ('INDEX','Index','Use the full width of the selected colour band, inset by half a texel'),
        ('ONE','One','Map U across the entire image (0–1); band index does not constrain U')],
        default='ZERO')
    height_mix: FloatProperty(name="Height influence", default=.75, min=0,max=1, subtype='FACTOR')
    repeats: FloatProperty(name="Metal folds", default=1.5,min=.5,max=6)
    phase: FloatProperty(name="Metal phase", default=.12,min=0,max=2)
    solid_value: FloatProperty(name="Solid Y", default=.5, min=0,max=1, subtype='FACTOR')
    uv_boundary: EnumProperty(name="Vertical UV", description="How gradient V behaves outside 0–1", items=[
        ('CLAMP','Clamp','Keep V within 0–1, holding the edge colours'),
        ('REPEAT','Repeat','Let V extend past 0–1 and repeat the texture vertically'),
        ('MIRROR','Mirror','Let V extend past 0–1 and mirror the texture at each edge')],
        default='CLAMP', update=lambda self, context: update_uv_boundary(self, context))
    ao_enabled: BoolProperty(name="Ambient Occlusion", default=False,
                             description="Enable raycast AO and reveal its settings")
    ao_strength: FloatProperty(name="Strength", default=.35,min=0,max=1, subtype='FACTOR',
                               description="Amount of AO darkening applied to selected UVs")
    ao_boost: FloatProperty(name="Boost", default=12.,min=1.,max=64.,precision=1,
                            description="Amplify weak ray occlusion. 1 = original AO, 12 = noticeably stronger, 32+ = dramatic shadows")
    ao_distance: FloatProperty(name="Ray distance", default=.25,min=.00001, subtype='DISTANCE')
    rays: IntProperty(name="Samples", default=32,min=4,max=256)
    bias: FloatProperty(name="Normal bias", default=.0001,min=.000001, subtype='DISTANCE')
    self_ao: BoolProperty(name="Self occlusion", default=True)
    scene_ao: BoolProperty(name="Scene occlusion", default=False)
    smoothing: IntProperty(name="AO smoothing", default=2,min=0,max=10)
    falloff: BoolProperty(name="Distance falloff", default=True)
    show_ao: BoolProperty(default=False, name="Ambient Occlusion")
    hover_scroll: BoolProperty(name="Hover Scroll", default=True,
        description="Adjust gradient UVs with the wheel while hovering this tab in Edit Mode; Alt+Wheel scrolls the panel normally")
    show_advanced: BoolProperty(default=False, name="Advanced Settings")
    show_colors: BoolProperty(default=False, name="Edit Gradient Colors")
    show_custom_curve: BoolProperty(default=False, name="Custom Response Curve")
    # A node group stores Blender's native CurveMapping, independently of the
    # exported shader: only its evaluated UVs are ever exported.
    custom_curve_tree: PointerProperty(name="Custom Curve Data", type=bpy.types.NodeTree)

CUSTOM_NODE_NAME = "Gradient Mapper Custom Response"


def custom_curve_node(settings, create=False):
    """Get the scene's editable CurveMapping, backed by a persistent node tree.

    ShaderNodeFloatCurve exposes a native CurveMapping property and therefore
    supports layout.template_curve_mapping. The node group is *not* referenced
    by the game material, so all exported geometry remains ordinary UVs.
    """
    tree = settings.custom_curve_tree
    if tree is None and create:
        tree = bpy.data.node_groups.new("GM | Custom Response Curve", 'ShaderNodeTree')
        tree.use_fake_user = True  # Preserve the editor when no node uses it.
        settings.custom_curve_tree = tree
    if tree is None:
        return None
    node = tree.nodes.get(CUSTOM_NODE_NAME)
    if node is None and create:
        node = tree.nodes.new('ShaderNodeFloatCurve')
        node.name = CUSTOM_NODE_NAME
        node.label = "Custom UV Y Profile (not a runtime shader)"
        mapping = node.mapping
        mapping.initialize()
        mapping.clip_min_x, mapping.clip_max_x = 0.0, 1.0
        mapping.clip_min_y, mapping.clip_max_y = 0.0, 1.0
        mapping.use_clip = False  # Values outside 0–1 work with Repeat/Mirror.
        curve = mapping.curves[0]
        curve.points.new(.25, .10)
        curve.points.new(.75, .90)
        mapping.update()
    return node


def reset_custom_curve(settings):
    node = custom_curve_node(settings, create=True)
    mapping = node.mapping
    points = mapping.curves[0].points
    for point in tuple(points)[1:-1]:
        points.remove(point)
    remaining = sorted(tuple(points), key=lambda point: point.location.x)
    if len(remaining) == 2:
        remaining[0].location = (0.0, 0.0)
        remaining[-1].location = (1.0, 1.0)
        for point in remaining:
            point.handle_type = 'AUTO'
    mapping.update()
    return node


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
    """Create a square atlas; each of N bands occupies 1/N of the width."""
    ensure_colors(s)
    width = height = int(s.resolution)
    if s.bands > width:
        raise ValueError("Band count cannot exceed atlas width; select a larger Gradient Size.")
    if width * height > 8_388_608:
        raise ValueError("Map exceeds 8 million pixels; reduce resolution.")
    pixels = array('f')
    # Band boundaries are integer pixel columns, even if bands don't divide
    # evenly into image width. Every pixel belongs to precisely one band.
    index_for_x = [min(s.bands-1, (x * s.bands)//width) for x in range(width)]
    colors = list(s.colors)[:s.bands]
    for y in range(height):
        t = y / max(1,height-1)
        row_colors = []
        for c in colors:
            a,b,k = (c.shadow,c.mid,t*2) if t<=.5 else (c.mid,c.highlight,(t-.5)*2)
            row_colors.append(tuple(a[j]+(b[j]-a[j])*k for j in range(3))+(1.0,))
        for index in index_for_x:
            pixels.extend(row_colors[index])
    return width,height,pixels

def generate_map(s, reuse=False):
    width,height,pixels = create_pixels(s)
    safe_name = re.sub(r'[^\w.-]+','_',s.map_name.strip()).strip('._') or "Gradient_Map"
    name = f"{safe_name}_{height}x{s.bands}.png"
    image = s.image if reuse and s.image and s.image.get("gm_generated") and tuple(s.image.size)==(width,height) else None
    if image is None:
        image = bpy.data.images.new(name,width=width,height=height,alpha=False)
    else:
        # Reusing a now-square atlas can change band count without changing
        # dimensions; keep its suffix in sync for future reloads.
        image.name = name
        image.filepath = ''
    image.pixels.foreach_set(pixels)
    image.update()
    image["gm_generated"] = True
    image["gm_bands"] = s.bands
    image["gm_square"] = True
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

def is_gradient_material(mat):
    """Recognize original GM materials even when a copy lost its custom tag."""
    return mat is not None and (mat.get("gm_material") or mat.name.startswith("GM | "))


def material_atlas_node(mat, image=None):
    """Find the atlas by name, the surface color link, or a sole image node."""
    if not mat.use_nodes or mat.node_tree is None:
        return None
    nodes = mat.node_tree.nodes
    candidates = [node for node in nodes if node.type == 'TEX_IMAGE'
                  and node.image is not None and (image is None or node.image == image)]
    named = nodes.get("Gradient Map")
    if named in candidates:
        return named
    for output in (node for node in nodes if node.type == 'OUTPUT_MATERIAL'):
        for surface in output.inputs["Surface"].links:
            socket_name = {'EMISSION': 'Color', 'BSDF_PRINCIPLED': 'Base Color'}.get(surface.from_node.type)
            if socket_name:
                for color in surface.from_node.inputs[socket_name].links:
                    if color.from_node in candidates:
                        return color.from_node
    # Duplicated Blender materials get a .001 suffix even when their image
    # node was renamed. Prefer a unique image matching the old GM name.
    if mat.name.startswith("GM | "):
        atlas_name = mat.name[len("GM | "):]
        for name in (atlas_name, re.sub(r'\.\d{3,}$', '', atlas_name)):
            matches = [node for node in candidates if node.image.name == name]
            if len(matches) == 1:
                return matches[0]
    return candidates[0] if len(candidates) == 1 else None


def update_uv_boundary(settings, context):
    """Synchronise add-on materials to the atlas wrap mode, on settings change."""
    image = settings.image
    if image is None:
        return
    extension = 'EXTEND' if settings.uv_boundary == 'CLAMP' else settings.uv_boundary
    for mat in bpy.data.materials:
        if is_gradient_material(mat) and mat.library is None:
            node = material_atlas_node(mat, image)
            if node is not None:
                node.extension = extension

def connect_material_input(links, source, target):
    """Keep an existing correct link, otherwise enforce the requested link."""
    if len(target.links) == 1 and target.links[0].from_socket == source:
        return
    for link in list(target.links):
        links.remove(link)
    links.new(source, target)


def ensure_principled_material(mat, tex, boundary):
    """Always apply a non-emissive Principled BSDF surface to the atlas."""
    nodes, links = mat.node_tree.nodes, mat.node_tree.links

    if tex is not None:
        # Reuse a correctly mapped UV node, or restore the generated atlas mapping.
        uv = next((link.from_node for link in tex.inputs["Vector"].links
                   if link.from_node.type == 'UVMAP'), None)
        if uv is None:
            uv = next((node for node in nodes
                       if node.type == 'UVMAP' and node.uv_map == UV_NAME), None)
        if uv is None:
            uv = nodes.new("ShaderNodeUVMap")
            uv.location = (-540, 0)
        # Retarget older GradientUV nodes rather than adding a second UV node.
        for uv_node in nodes:
            if uv_node.type == 'UVMAP':
                uv_node.uv_map = UV_NAME
        tex.extension = 'EXTEND' if boundary == 'CLAMP' else boundary
        tex.mute = False
        connect_material_input(links, uv.outputs["UV"], tex.inputs["Vector"])

    outputs = [node for node in nodes if node.type == 'OUTPUT_MATERIAL']
    if not outputs:
        out = nodes.new("ShaderNodeOutputMaterial")
        out.location = (330, 0)
        outputs.append(out)

    # Prefer the Principled node already connected to the active output so its
    # roughness, metallic and other PBR settings survive repeated application.
    active = next((node for node in outputs if node.is_active_output), outputs[0])
    bsdf = next((link.from_node for link in active.inputs["Surface"].links
                 if link.from_node.type == 'BSDF_PRINCIPLED'), None)
    if bsdf is None:
        bsdf = next((node for node in nodes if node.type == 'BSDF_PRINCIPLED'), None)
    if bsdf is None:
        bsdf = nodes.new("ShaderNodeBsdfPrincipled")
        bsdf.location = (0, 0)

    # Do not return a legacy emission/mixed/custom shader simply because it
    # references the same atlas. Remove all competing shader-producing nodes,
    # including shader groups, while retaining non-shader PBR helper nodes.
    for node in list(nodes):
        if node != bsdf and any(socket.type == 'SHADER' for socket in node.outputs):
            nodes.remove(node)

    bsdf.mute = False
    if tex is not None:
        connect_material_input(links, tex.outputs["Color"], bsdf.inputs["Base Color"])
    # Even Principled itself must not contribute emission.
    for name, value in (("Emission Strength", 0.0), ("Emission Color", (0.0, 0.0, 0.0, 1.0))):
        socket = bsdf.inputs[name]
        for link in list(socket.links):
            links.remove(link)
        socket.default_value = value

    # Cover all render-engine output nodes, not only the currently active one.
    for out in outputs:
        connect_material_input(links, bsdf.outputs["BSDF"], out.inputs["Surface"])
        for link in list(out.inputs["Volume"].links):
            links.remove(link)
        if tuple(out.location) == (220.0, 0.0):
            out.location.x = 330


def shared_material(image, boundary='CLAMP'):
    # Reuse add-on-owned materials referencing this exact image, including
    # copied or older materials whose image node or custom tag was renamed.
    for mat in bpy.data.materials:
        if is_gradient_material(mat) and mat.library is None:
            tex = material_atlas_node(mat, image)
            if tex is not None:
                mat["gm_material"] = True
                tex.name = "Gradient Map"
                ensure_principled_material(mat, tex, boundary)
                return mat
    mat = bpy.data.materials.new("GM | " + image.name)
    mat["gm_material"] = True
    mat.use_nodes = True
    nodes = mat.node_tree.nodes
    nodes.clear()
    tex = nodes.new("ShaderNodeTexImage")
    tex.name = "Gradient Map"
    tex.image = image
    tex.interpolation = 'Linear'
    tex.location = (-300, 0)
    ensure_principled_material(mat, tex, boundary)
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

def projected_screen_x(region_3d, position):
    """Perspective-correct screen X, matching the screen Y projection."""
    clip = region_3d.perspective_matrix @ position.to_4d()
    if abs(clip.w) < 1e-8:
        return (region_3d.view_matrix @ position.to_4d()).x
    return clip.x / clip.w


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

def uv_layer(bm, create=False, obj=None):
    """Use UVMap in place; never create a second UV layer for gradient data."""
    layers = bm.loops.layers.uv
    layer = layers.get(UV_NAME)
    if not create:
        return layer

    legacy = layers.get(LEGACY_UV_NAME)
    if layer is None:
        # Rename the existing gradient/active UV map, or create UVMap only on
        # a mesh with no UV maps. The Blender mesh RNA rename also updates BMesh.
        source = legacy or layers.active
        if source is None:
            return layers.new(UV_NAME)
        obj.data.uv_layers[source.name].name = UV_NAME
        layer = layers.get(UV_NAME)
        if legacy is not None and bm.loops.layers.int.get(MODE) is None:
            mode = bm.loops.layers.int.new(MODE)
            for face in bm.faces:
                for loop in face.loops:
                    loop[mode] = 2
    elif legacy is not None:
        # Consolidate the old add-on layer into UVMap without overwriting the
        # original UVs of unmapped corners. Preserve other user-created maps.
        mode = bm.loops.layers.int.get(MODE)
        imported = mode is None
        if imported:
            mode = bm.loops.layers.int.new(MODE)
        for face in bm.faces:
            for loop in face.loops:
                if imported or loop[mode]:
                    loop[layer].uv = loop[legacy].uv
                    if imported:
                        loop[mode] = 2
        layers.remove(legacy)
        layer = layers.get(UV_NAME)
    return layer

def repair_mesh_uvmap(obj):
    """Migrate the old GM UV map in either Object or Edit Mode."""
    mesh = obj.data
    if mesh.library is not None:
        return
    if mesh.is_editmode:
        bm = bmesh.from_edit_mesh(mesh)
        uv_layer(bm, True, obj)
        bmesh.update_edit_mesh(mesh, loop_triangles=False, destructive=False)
    else:
        layers = mesh.uv_layers
        uv = layers.get(UV_NAME)
        legacy = layers.get(LEGACY_UV_NAME)
        imported = legacy is not None and mesh.attributes.get(MODE) is None
        if uv is None:
            source = legacy or layers.active
            if source is not None:
                source.name = UV_NAME
            else:
                layers.new(name=UV_NAME, do_init=False)
        elif legacy is not None:
            mode = mesh.attributes.get(MODE)
            for i in range(len(mesh.loops)):
                if mode is None or mode.data[i].value:
                    uv.data[i].uv = legacy.data[i].uv
            layers.remove(legacy)
        if imported:
            mode = mesh.attributes.new(name=MODE, type='INT', domain='CORNER')
            mode.data.foreach_set('value', [2] * len(mesh.loops))
    uv = mesh.uv_layers.get(UV_NAME)
    if uv is not None:
        mesh.uv_layers.active = uv
        uv.active_render = True


def repair_existing_gradient_materials():
    """Upgrade every local GM material, even before the user reapplies it."""
    repaired = set()
    for mat in bpy.data.materials:
        if not is_gradient_material(mat) or mat.library is not None:
            continue
        # Do not rely on the active image, current object or exact node name.
        mat.use_nodes = True
        tex = material_atlas_node(mat)
        if tex is not None:
            tex.name = "Gradient Map"
        boundary = tex.extension if tex is not None else 'CLAMP'
        ensure_principled_material(mat, tex, boundary)
        mat["gm_material"] = True
        repaired.add(mat)
    # Only migrate UVs on meshes actually using a repaired GM material.
    # Do not remove other material slots until explicit material application.
    seen = set()
    for obj in bpy.data.objects:
        if obj.type != 'MESH' or obj.data in seen:
            continue
        if any(slot.material in repaired for slot in obj.material_slots):
            repair_mesh_uvmap(obj)
            seen.add(obj.data)


@bpy.app.handlers.persistent
def repair_gradient_materials_on_load(_):
    repair_existing_gradient_materials()


def repair_gradient_materials_on_enable():
    repair_existing_gradient_materials()
    return None


def x_layers(bm):
    """Per-corner local U and mapping type, retained for band reassignment."""
    return (bm.loops.layers.float.get(U_LOCAL) or bm.loops.layers.float.new(U_LOCAL),
            bm.loops.layers.int.get(U_MODE) or bm.loops.layers.int.new(U_MODE))


def projected_x_value(vertex, obj, projection, view=None):
    """Orthogonal horizontal coordinate used for Index/One UV mapping.

    For axial X projections, World Y is lateral. For screen projection the
    viewport supplies X. For local Z, use local X; other modes use world X.
    """
    if projection == 'LOCAL_Z':
        return vertex.co.x
    wp = obj.matrix_world @ vertex.co
    if projection == 'SCREEN':
        return projected_screen_x(view, wp)
    if projection == 'WORLD_X':
        return wp.y
    return wp.x


def ao_layers(bm):
    ints, floats=bm.loops.layers.int,bm.loops.layers.float
    return ints.get(MODE) or ints.new(MODE), floats.get(DELTA) or floats.new(DELTA)

def material_slot(obj, mat, bm):
    """Enforce one data-linked material slot and index zero on every face."""
    slots = obj.data.materials
    if len(slots) != 1 or slots[0] != mat:
        slots.clear()
        slots.append(mat)
    # Object-linked overrides can otherwise hide the actual shared BSDF.
    obj.material_slots[0].link = 'DATA'
    obj.active_material_index = 0
    for face in bm.faces:
        face.material_index = 0
    return 0


def assign_material_to_selection(context):
    """Assign one atlas material to the mesh without rebaking selected mapped UVs."""
    s = context.scene.gradient_mapper
    if s.image is None:
        raise ValueError("Generate or load a gradient map first.")
    selected = list(targets(context))
    if not selected:
        raise ValueError("Select mesh faces in Edit Mode.")
    if s.bands > s.image.size[0]:
        raise ValueError("Band count exceeds image width.")
    mat = shared_material(s.image, s.uv_boundary)
    count = 0
    for obj, bm, faces in selected:
        uv = uv_layer(bm, True, obj)
        modes, deltas = ao_layers(bm)
        u_local, u_mode = x_layers(bm)
        slot = material_slot(obj, mat, bm)
        for face in faces:
            face.material_index = slot
            # Fresh faces start with the chosen band's midtone; existing
            # gradient-mapped faces retain their current U, V, and AO.
            for loop in face.loops:
                if not loop[modes]:
                    loop[uv].uv = (u_center(s.index, s.bands), s.solid_value)
                    loop[u_local] = .5
                    loop[u_mode] = X_MODES['ZERO']
                    loop[modes] = 2  # Flat sample until a profile is applied.
                    loop[deltas] = 0.0
            count += 1
        update_mesh(obj)
        gradient_uv = obj.data.uv_layers.get(UV_NAME)
        if gradient_uv is not None:
            obj.data.uv_layers.active = gradient_uv
            gradient_uv.active_render = True
    return count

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
    mat=shared_material(s.image, s.uv_boundary)
    custom_mapping = None
    if profile == "Custom":
        node = custom_curve_node(s, create=True)
        custom_mapping = node.mapping
        custom_mapping.update()  # Reflect newly dragged handles immediately.
    cache={}
    count=0
    view = viewport_projection(context) if s.projection == 'SCREEN' else None
    front = (view.view_rotation @ Vector((0,0,1))).normalized() if view else None
    for obj,bm,faces in selected:
        uv=uv_layer(bm,True,obj)
        modes,deltas=ao_layers(bm)
        u_local_layer,u_mode_layer=x_layers(bm)
        slot=material_slot(obj,mat,bm)
        normal_matrix=obj.matrix_world.to_3x3().inverted_safe().transposed()
        solid=profile=="Solid Shaded"
        trees=occluders(context,obj,s,cache) if s.ao_enabled and not solid else []
        values=sample_selected_ao(obj,faces,normal_matrix,trees,s)
        # Topology Flow needs connected regions to avoid crossing empty space,
        # including when the overall bounds setting is Selection or Object.
        region_mode = 'ISLANDS' if s.projection == 'TOPO_FLOW' else s.bounds
        for region in groups(faces,region_mode):
            verts=list(bm.verts) if s.bounds=='OBJECT' and s.projection!='TOPO_FLOW' else {v for f in region for v in f.verts}
            flow = None
            center = None
            if s.projection == 'TOPO_FLOW':
                flow=topology_flow_values(region,obj)
            else:
                if s.projection == 'RADIAL':
                    # The region's own center, not the object's origin, controls the radial gradient.
                    samples = {v for f in region for v in f.verts}
                    center = sum((obj.matrix_world @ v.co for v in samples), Vector((0,0,0))) / len(samples)
                def projected_value(vertex):
                    wp = obj.matrix_world @ vertex.co
                    if s.projection == 'SCREEN':
                        return projected_screen_y(view,wp)
                    if s.projection == 'WORLD_X':
                        return wp.x
                    if s.projection == 'WORLD_Y':
                        return wp.y
                    if s.projection == 'LOCAL_Z':
                        return vertex.co.z
                    if s.projection == 'RADIAL':
                        return math.hypot(wp.x-center.x, wp.y-center.y)
                    return wp.z
                positions={v:projected_value(v) for v in verts}
                low, high = min(positions.values()), max(positions.values())
                span=high-low
            # Use the same selected-region bounds principle for X as Y.
            x_positions = {v: projected_x_value(v, obj, s.projection, view) for v in verts}
            x_low, x_high = min(x_positions.values()), max(x_positions.values())
            x_span = x_high-x_low
            if s.projection == 'WORLD_X':
                light_axis = Vector((1,0,0))
            elif s.projection == 'WORLD_Y':
                light_axis = Vector((0,1,0))
            elif s.projection == 'LOCAL_Z':
                light_axis = (obj.matrix_world.to_3x3() @ Vector((0,0,1))).normalized()
            else:
                light_axis = Vector((0,0,1))
            for f in region:
                f.material_index=slot
                count+=1
                for l in f.loops:
                    n=world_normal(obj,l,normal_matrix)
                    if front is not None:
                        lighting_axis = n.dot(front)
                    elif s.projection == 'RADIAL':
                        point = obj.matrix_world @ l.vert.co
                        radial = Vector((point.x-center.x,point.y-center.y,0))
                        lighting_axis = n.dot(radial.normalized()) if radial.length_squared > 1e-12 else n.z
                    else:
                        lighting_axis = n.dot(light_axis)
                    h=(flow[l.vert] if s.projection=='TOPO_FLOW' else
                       clamp((positions[l.vert]-low)/span) if span>1e-8 else
                       clamp(.46+.54*lighting_axis))
                    base=(s.solid_value if solid else
                          profile_value(profile,h,lighting_axis,s.height_mix,
                                        s.repeats,s.phase,custom_mapping))
                    occ=0. if solid else values.get(l,0.)
                    v=shade_ao_uv(base,occ,s.ao_strength,s.ao_boost,s.uv_boundary)
                    local_x = clamp((x_positions[l.vert]-x_low)/x_span) if x_span>1e-8 else .5
                    if s.x_scale == 'ONE':
                        u = full_u(local_x, s.image.size[0])
                    elif s.x_scale == 'INDEX':
                        u = band_u(s.index, s.bands, local_x, s.image.size[0])
                    else:
                        u = band_u(s.index, s.bands, .5, s.image.size[0])
                    l[uv].uv=(u,v)
                    l[u_local_layer]=local_x
                    l[u_mode_layer]=X_MODES[s.x_scale]
                    l[modes]=2 if solid else 1
                    l[deltas]=base-v
        update_mesh(obj)
        # Use the standard UVMap as the active and render-active UV set.
        obj.data.uv_layers.active=obj.data.uv_layers.get(UV_NAME)
        obj.data.uv_layers.get(UV_NAME).active_render=True
    return count

def adjust_uvs(context, action, gradient_only=False):
    s=context.scene.gradient_mapper
    count=0
    for obj,bm,faces in targets(context):
        uv = uv_layer(bm)
        if uv is None:
            continue
        if gradient_only:
            # UVMap is also present on ordinary untextured meshes, so the
            # automatic hover tools must check actual gradient metadata.
            mapped = bm.loops.layers.int.get(MODE)
            if mapped is None:
                continue
            faces = [face for face in faces if all(loop[mapped] for loop in face.loops)]
            if not faces:
                continue
        if action=='INDEX' and not s.image:
            raise ValueError("Generate or load a gradient map first.")
        loops=[l for f in faces for l in f.loops]
        ys=[l[uv].uv.y for l in loops]
        avg=sum(ys)/len(ys)
        lo,hi=min(ys),max(ys)
        mode=bm.loops.layers.int.get(MODE)
        delta=bm.loops.layers.float.get(DELTA)
        x_local=bm.loops.layers.float.get(U_LOCAL)
        x_mode=bm.loops.layers.int.get(U_MODE)
        def transform(v):
            return adjusted_value(action, v, avg, lo, hi, s.uv_boundary)
        for l in loops:
            if action=='INDEX':
                local = l[x_local] if x_local is not None else .5
                mode_value = l[x_mode] if x_mode is not None else X_MODES['ZERO']
                l[uv].uv.x=remap_band_u(l[uv].uv.x,local,s.index,s.bands,s.image.size[0],mode_value)
                continue
            old=l[uv].uv.y
            new=transform(old)
            l[uv].uv.y=new
            if mode and delta and l[mode]:
                if action=='FLAT':
                    l[mode]=2
                    l[delta]=0.
                else:
                    l[delta]=transform(bounded_uv_y(old+l[delta], s.uv_boundary))-new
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
                base=bounded_uv_y(old+l[delta], s.uv_boundary)
                n=world_normal(obj,l,normal_matrix)
                occ=values.get(l,0.)
                new=shade_ao_uv(base,occ,s.ao_strength,s.ao_boost,s.uv_boundary)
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
    for obj,bm,faces in targets(context):
        uv=bm.loops.layers.uv.get(UV_NAME)
        if uv is None:
            continue
        mode=bm.loops.layers.int.get(MODE)
        x_local=bm.loops.layers.float.get(U_LOCAL)
        x_mode=bm.loops.layers.int.get(U_MODE)
        touched=0
        for f in faces:
            # UVMap alone no longer identifies a gradient-mapped face.
            if mode is None or not all(l[mode] for l in f.loops):
                continue
            for l in f.loops:
                local=l[x_local] if x_local is not None else .5
                mode_value=l[x_mode] if x_mode is not None else X_MODES['ZERO']
                l[uv].uv.x=remap_band_u(l[uv].uv.x,local,s.index,s.bands,s.image.size[0],mode_value)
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

class GM_OT_AssignMaterial(EditOperator, bpy.types.Operator):
    bl_idname = "gm.assign_material_selected"
    bl_label = "Assign Material to Selected"
    bl_description = ("Replace the mesh's material slots with one Principled BSDF atlas "
                      "material and initialize only unmapped selected UVMap corners")
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        try:
            count = assign_material_to_selection(context)
        except ValueError as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        self.report({'INFO'}, f"Assigned one Gradient Mapper material (slot 1); {count} selected faces")
        return {'FINISHED'}


class GM_OT_Apply(EditOperator,bpy.types.Operator):
    bl_idname="gm.apply_material"
    bl_label="Apply Gradient Material"
    bl_options={'REGISTER','UNDO'}
    profile: EnumProperty(items=[(p,p,p) for p in PROFILES],default="Diffuse")
    def execute(self,context):
        try:
            count=apply_profile(context,self.profile)
        except (ValueError, RuntimeError) as e:
            self.report({'WARNING'},str(e)); return {'CANCELLED'}
        if self.profile == "Custom":
            context.scene.gradient_mapper.show_custom_curve = True
        self.report({'INFO'},f"{self.profile}: {count} faces")
        return {'FINISHED'}

class GM_OT_ResetCustomCurve(bpy.types.Operator):
    bl_idname = "gm.reset_custom_curve"
    bl_label = "Reset Custom Curve"
    bl_description = "Reset the editable response curve to a linear ramp (then reapply Custom to bake UVs)"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        reset_custom_curve(context.scene.gradient_mapper)
        context.scene.gradient_mapper.show_custom_curve = True
        self.report({'INFO'}, "Custom curve reset. Reapply Custom to selected faces.")
        return {'FINISHED'}

BRIGHTNESS_ACTIONS=[('UP10','Lighten 10%'),('UP1','Lighten 1%'),('DOWN1','Darken 1%'),('DOWN10','Darken 10%')]
CONTRAST_ACTIONS=[('CONTRAST_UP10','Increase 10%'),('CONTRAST_UP1','Increase 1%'),
                  ('CONTRAST_DOWN1','Decrease 1%'),('CONTRAST_DOWN10','Decrease 10%')]
ACTIONS=BRIGHTNESS_ACTIONS+CONTRAST_ACTIONS+[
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

def mouse_over_sidebar(area, event):
    """Test window coordinates against the visible 3D View sidebar.

    A modal handler can retain its invocation region, so event.mouse_region_*
    and context.region are not reliable for detecting a subsequent hover.
    """
    if area is None or area.type != 'VIEW_3D':
        return False
    if not area.spaces.active.show_region_ui:
        return False
    x, y = event.mouse_x, event.mouse_y
    return any(
        region.type == 'UI' and region.width > 1 and region.height > 1
        and getattr(region, 'active_panel_category', None) in (None, '', 'UNSUPPORTED', 'Gradient Mapper')
        and region.x <= x < region.x + region.width
        and region.y <= y < region.y + region.height
        for region in area.regions
    )


def hover_scroll_context(context):
    """Restrict the shared sidebar keymap to this tab, in mesh edit mode."""
    area = context.area
    region = context.region
    settings = getattr(context.scene, 'gradient_mapper', None)
    return bool(
        context.mode == 'EDIT_MESH' and area and area.type == 'VIEW_3D'
        and area.spaces.active.show_region_ui
        and region and region.type == 'UI'
        and getattr(region, 'active_panel_category', None) == 'Gradient Mapper'
        and settings and settings.hover_scroll
    )


def wheel_action(increasing, shift=False, ctrl=False):
    if ctrl:
        return ('CONTRAST_UP1' if increasing else 'CONTRAST_DOWN1') if shift else ('CONTRAST_UP10' if increasing else 'CONTRAST_DOWN10')
    return ('UP1' if increasing else 'DOWN1') if shift else ('UP10' if increasing else 'DOWN10')


class GM_OT_HoverWheel(bpy.types.Operator):
    """One undoable UV change per wheel notch, no modal session required."""
    bl_idname = 'gm.hover_wheel'
    bl_label = 'Gradient Mapper Hover Scroll'
    bl_options = {'UNDO', 'INTERNAL'}
    action: EnumProperty(items=[(key, name, name) for key, name in BRIGHTNESS_ACTIONS + CONTRAST_ACTIONS])

    @classmethod
    def poll(cls, context):
        return hover_scroll_context(context)

    def invoke(self, context, event):
        if not mouse_over_sidebar(context.area, event):
            return {'CANCELLED', 'PASS_THROUGH'}
        return self.execute(context)

    def execute(self, context):
        # Auto-adjust only corners marked as mapped on the standard UVMap.
        if not adjust_uvs(context, self.action, gradient_only=True):
            return {'CANCELLED', 'PASS_THROUGH'}
        context.area.tag_redraw()
        return {'FINISHED'}


class GM_OT_HoverPanelScroll(bpy.types.Operator):
    """Alt+Wheel is an escape hatch for navigating the long N-panel."""
    bl_idname = 'gm.hover_panel_scroll'
    bl_label = 'Scroll Gradient Mapper Panel'
    bl_options = {'INTERNAL'}
    up: BoolProperty(default=True)

    @classmethod
    def poll(cls, context):
        return hover_scroll_context(context)

    def invoke(self, context, event):
        if not mouse_over_sidebar(context.area, event):
            return {'CANCELLED', 'PASS_THROUGH'}
        return self.execute(context)

    def execute(self, context):
        return (bpy.ops.view2d.scroll_up() if self.up else bpy.ops.view2d.scroll_down())


class GM_OT_ScrollAdjust(EditOperator, bpy.types.Operator):
    """Temporarily capture mouse wheel for the selected faces' UV Y values.

    Only while active: Wheel=brightness 10%, Shift+Wheel=brightness 1%,
    Ctrl+Wheel=contrast 10%, Ctrl+Shift+Wheel=contrast 1%.
    Enter/LMB confirms; Esc/RMB restores initial UVs and AO bookkeeping.
    Manual shortcut works in the originating 3D viewport.
    """
    bl_idname = 'gm.scroll_adjust'
    bl_label = 'Scroll Adjust Brightness / Contrast'
    bl_description = 'Manual wheel adjustments in the viewport; Shift fine; Ctrl contrast; Enter confirm, Esc cancel'
    bl_options = {'REGISTER','UNDO'}

    @classmethod
    def poll(cls,context):
        return context.mode == 'EDIT_MESH' and context.area is not None and context.area.type == 'VIEW_3D'

    def invoke(self, context, event):
        self._snapshot=[]
        for obj,bm,faces in targets(context):
            uv=uv_layer(bm)
            if uv is None:
                continue
            mode=bm.loops.layers.int.get(MODE)
            delta=bm.loops.layers.float.get(DELTA)
            original=[(loop, loop[uv].uv.y,
                       loop[delta] if delta else None,
                       loop[mode] if mode else None)
                      for face in faces for loop in face.loops]
            if original:
                self._snapshot.append((obj,uv,delta,mode,original))
        if not self._snapshot:
            self.report({'WARNING'}, 'Select mapped mesh faces to adjust')
            return {'CANCELLED'}
        self._origin_area=context.area
        self._origin_area.header_text_set('Gradient Mapper: Manual Adjust | Wheel: Brightness 10% | Shift: 1% | Ctrl: Contrast 10% | Ctrl+Shift: 1% | Enter/Click: Confirm | Esc/RMB: Cancel')
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def _end(self, context, restore):
        if restore:
            for obj,uv,delta,mode,original in self._snapshot:
                for loop, y, ao, category in original:
                    loop[uv].uv.y=y
                    if delta is not None:
                        loop[delta]=ao
                    if mode is not None:
                        loop[mode]=category
                update_mesh(obj)
        self._origin_area.header_text_set(None)
        return {'CANCELLED'} if restore else {'FINISHED'}

    def modal(self, context, event):
        if context.mode != 'EDIT_MESH':
            return self._end(context, True)
        if event.type in {'ESC','RIGHTMOUSE'} and event.value == 'PRESS':
            return self._end(context, True)
        if event.type in {'RET','NUMPAD_ENTER','LEFTMOUSE'} and event.value == 'PRESS':
            return self._end(context, False)
        if event.type == 'N' and not (event.ctrl or event.alt or event.shift):
            # Let the user open/close the sidebar without ending adjustment.
            return {'RUNNING_MODAL', 'PASS_THROUGH'}
        if event.type in {'WHEELUPMOUSE', 'WHEELDOWNMOUSE'}:
            if context.area != self._origin_area:
                return {'RUNNING_MODAL', 'PASS_THROUGH'}
            action = wheel_action(event.type == 'WHEELUPMOUSE', event.shift, event.ctrl)
            adjust_uvs(context, action)
            if context.area is not None:
                context.area.tag_redraw()
            return {'RUNNING_MODAL'}
        # Keep the selection stable until confirm or cancel.
        return {'RUNNING_MODAL'}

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
        # Every swatch and its matching index button share a column. The
        # combined image preview was centred and didn't line up with indexes.
        page=min(s.band_page,(s.bands-1)//8)
        start=page*8
        end=min(start+8,s.bands)
        row=box.row(align=True)
        count=end-start
        for i in range(start,end):
            col=row.column(align=True)
            if s.image:
                icon=band_icon(s.image,i,s.bands)
                if icon:
                    col.template_icon(icon_value=icon, scale=2.4 if count<=4 else 1.2)
            col.operator("gm.select_band",text=str(i),depress=(i==s.index)).index=i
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
        box.prop(s,"resolution",text="Gradient Size")
        box.prop(s,"bands")
        if s.image and s.bands>s.image.size[0]:
            box.label(text="More bands than pixels",icon='ERROR')
        if fold(box,s,"show_colors","Edit Gradient Colors"):
            box.prop(s,"map_name")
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
        box.prop(s,"uv_boundary",text="UV")
        box.prop(s,"x_scale",text="X Scale")
        box=layout.box()
        box.label(text="Apply Material")
        box.label(text="One material slot | UVMap", icon='INFO')
        col=box.column(align=True)
        col.enabled=context.mode=='EDIT_MESH' and bool(s.image)
        col.operator("gm.assign_material_selected", text="Assign Material to Selected", icon='MATERIAL')
        for a,b in zip(PROFILES[0:8:2],PROFILES[1:8:2]):
            row=col.row(align=True)
            for p in (a,b):
                row.operator("gm.apply_material",text=p).profile=p
        col.operator("gm.apply_material",text="Solid Shaded").profile="Solid Shaded"
        col.operator("gm.apply_material",text="Custom",icon='FCURVE').profile="Custom"
        # The curve is only created by the Custom or Reset operator, never by
        # drawing the panel. Editing it requires another click of Custom to
        # bake UVs (nothing remains procedural at game runtime).
        if fold(box,s,"show_custom_curve","Custom Response Curve"):
            node=custom_curve_node(s, create=False)
            if node is not None:
                box.template_curve_mapping(node,"mapping",type='NONE')
                box.operator("gm.reset_custom_curve",text="Reset Curve to Linear",icon='LOOP_BACK')
                box.label(text="Edit curve, then click Custom to apply")
            else:
                box.label(text="Click Custom to create an editable curve")
        if context.mode!='EDIT_MESH':
            box.label(text="Enter Edit Mode and select faces",icon='INFO')
        box=layout.box()
        box.label(text="UV Adjustments")
        col=box.column()
        col.enabled=context.mode=='EDIT_MESH'
        row=col.row(align=True)
        left=row.column(align=True); right=row.column(align=True)
        left.label(text="Brightness"); right.label(text="Contrast")
        for key,name in BRIGHTNESS_ACTIONS:
            left.operator("gm.adjust_uv",text=name).action=key
        for key,name in CONTRAST_ACTIONS:
            right.operator("gm.adjust_uv",text=name).action=key
        col.operator("gm.adjust_uv",text="Flip Y").action='FLIP'
        col.operator('gm.scroll_adjust',text='Manual Scroll (Ctrl+Alt+W)',icon='EVENT_W')
        box.prop(s, 'hover_scroll', text='Hover Scroll')
        if s.hover_scroll:
            box.label(text='Wheel: adjust  |  Alt+Wheel: scroll panel', icon='INFO')
        # AO and Advanced Settings are sibling sections, not nested.
        # The AO checkbox is simultaneously its enable and expand control.
        box=layout.box()
        box.prop(s,"ao_enabled",text="Ambient Occlusion")
        if s.ao_enabled:
            box.prop(s,"ao_strength")
            box.prop(s,"ao_boost")
            box.prop(s,"ao_distance")
            box.prop(s,"rays")
            box.prop(s,"self_ao")
            box.prop(s,"scene_ao")
            box.prop(s,"falloff")
            box.prop(s,"smoothing")
            box.prop(s,"bias")
            box.operator("gm.recalculate_ao")
        box=layout.box()
        if fold(box,s,"show_advanced","Advanced Settings"):
            box.prop(s,"height_mix")
            box.prop(s,"solid_value")
            box.prop(s,"repeats")
            box.prop(s,"phase")
            box.operator("gm.adjust_uv",text="Normalize Y").action='NORMALIZE'

CLASSES=(GM_Color, GM_Settings, GM_OT_Generate, GM_OT_GeneratePreset, GM_OT_Load, GM_OT_Save, GM_OT_SelectBand, GM_OT_BandPage, GM_OT_Index,
         GM_OT_AssignMaterial, GM_OT_Apply, GM_OT_ResetCustomCurve, GM_OT_Adjust, GM_OT_HoverWheel, GM_OT_HoverPanelScroll, GM_OT_ScrollAdjust, GM_OT_Recalculate, GM_PT_Panel)

ADDON_KEYMAPS = []

def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.gradient_mapper=PointerProperty(type=GM_Settings)
    # Repair saved .blend materials on enable and every file load. Blender
    # restricts bpy.data during preferences-driven add-on registration, so a
    # single deferred callback handles that case after registration completes.
    if repair_gradient_materials_on_load not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(repair_gradient_materials_on_load)
    if hasattr(bpy.data, "materials"):
        repair_existing_gradient_materials()
    elif not bpy.app.timers.is_registered(repair_gradient_materials_on_enable):
        bpy.app.timers.register(repair_gradient_materials_on_enable, first_interval=0.0)
    # Native sidebar keymap: no continuous background timer or modal listener.
    wm = bpy.context.window_manager
    config = wm.keyconfigs.addon if wm else None
    if config:
        km = config.keymaps.new(name='Mesh', space_type='EMPTY')
        kmi = km.keymap_items.new('gm.scroll_adjust', 'W', 'PRESS', ctrl=True, alt=True)
        ADDON_KEYMAPS.append((km,kmi))
        # ED_region_panels_init attaches this exact keymap to N-panel regions.
        # The operator poll limits our entries to Gradient Mapper in Edit Mode.
        km = config.keymaps.new(name='View2D Buttons List', space_type='EMPTY', region_type='WINDOW')
        for event_type in ('WHEELUPMOUSE', 'WHEELDOWNMOUSE'):
            increasing = event_type == 'WHEELUPMOUSE'
            for shift, ctrl in ((False, False), (True, False), (False, True), (True, True)):
                kmi = km.keymap_items.new('gm.hover_wheel', event_type, 'PRESS',
                                          shift=shift, ctrl=ctrl, head=True)
                kmi.properties.action = wheel_action(increasing, shift, ctrl)
                ADDON_KEYMAPS.append((km, kmi))
            kmi = km.keymap_items.new('gm.hover_panel_scroll', event_type, 'PRESS',
                                      alt=True, head=True)
            kmi.properties.up = increasing
            ADDON_KEYMAPS.append((km, kmi))

def unregister():
    if repair_gradient_materials_on_load in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(repair_gradient_materials_on_load)
    if bpy.app.timers.is_registered(repair_gradient_materials_on_enable):
        bpy.app.timers.unregister(repair_gradient_materials_on_enable)
    for km,kmi in ADDON_KEYMAPS:
        km.keymap_items.remove(kmi)
    ADDON_KEYMAPS.clear()
    global _BAND_PREVIEWS
    if _BAND_PREVIEWS is not None:
        try:
            from bpy.utils import previews
            previews.remove(_BAND_PREVIEWS)
        except (RuntimeError, ReferenceError, ValueError):
            pass
        _BAND_PREVIEWS = None
    _BAND_PIXELS.clear()
    del bpy.types.Scene.gradient_mapper
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)

if __name__ == "__main__":
    register()

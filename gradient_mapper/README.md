[← Back to Aisjam's Blender Tools](https://github.com/Aisjam/Blender)

# Gradient Mapper — v0.4.0

Selection-driven gradient atlas texturing for Blender. Apply stylised, top-down
UV shading to selected mesh faces, with raycast ambient occlusion, bend-aware topology flow, viewport screen
projection and precision UV tools. Material profiles share one image and one unlit material per atlas.
No external packages or runtime shader are required in your game.

## Install

1. Blender 4.2+: **Edit > Preferences > Add-ons > Install from Disk** (use the
   dropdown in the top-right, if required). Select the ZIP; do not extract it.
2. Enable **Gradient Mapper** if necessary.
3. In the 3D Viewport, press **N** and choose **Gradient Mapper**.
4. Generate or load a map, enter mesh Edit Mode, select faces, set the index
   and click a material button. Use Material Preview or Rendered shading to
   see the atlas.

Tested in Blender 4.3.2. Other Blender versions, including 5.x, are not yet
verified.

## Gradient map

- **4-Colour Preset** creates a fresh atlas ordered **Mid Grey / Blue / Red / Yellow**; each band has a shadow, midtone, and highlight ramp. Colours are based on the user's reference palette, and are not flat horizontal stripes. The midtone sits at V=0.5.
- Generate Map makes a packed single image with four editable bands by default.
  Default height 128 px; each band is 8 px wide (actual image 32 × 128).
- Load Map imports an existing single image; you can also select a Blender
  image datablock in the panel.
- Name maps with a suffix such as `Stone_128x8.png`: **128 is gradient height;
  8 is the number of equally spaced vertical bands**, not physical image
  width. The loader reads the suffix; otherwise enter the number manually.
- The index is zero-based, clamped to the band count. U = (index + 0.5) / bands.
  For four bands, the positions are .125, .375, .625 and .875.
- Click the numbered buttons directly below the map to choose a band. The
  selected button is highlighted. In Edit Mode, this also recolors selected
  previously mapped faces immediately, preserving V and AO. Unmapped faces
  retain their original UVs until a material is applied. Large atlases use
  pages of eight buttons; the page arrows do not change color or UVs.
- V=0 is dark and V=1 is light. The generated atlas follows this convention.
- Edit Gradient Colors: set shadow, midtone and highlight for the current band,
  then Update Generated Map. This updates the shared image when dimensions
  match. Generate Map makes a new image; existing materials keep their image.
- Save Map PNG exports an image for your game engine. Keep the suffix for
  automatic layout detection. Pack loaded external images manually if moving
  the .blend to another computer.
- The shared material is unlit (emission), with linear filtering and extend
  addressing. One material is created per image, not per band/profile. Applying
  a profile assigns it only to selected faces; existing slots are preserved.
  Set your game material to unlit if you want the baked appearance without
  additional lighting.

## Apply Material

Click any button to write U and V for selected faces immediately.

| Button | Behaviour |
|---|---|
| Diffuse | Selection-relative height blended with world +Z normal lighting |
| Matte | Reduced contrast |
| Metallic | **New**: two strong quadratic (parabolic) reflection peaks, with a dark break between them |
| Glossy | **New**: a narrow quadratic highlight over a much darker base |
| Brushed | Repeated narrow highlights (unchanged) |
| Toon | Quantised tonal values at mesh corners (unchanged) |
| Folded Metal | **Former Metallic**: the original triangle/folded Y algorithm, with adjustable folds and phase |
| Soft Highlight | **Former Glossy**: the original Gaussian specular band |
| Solid Shaded | Uniform V (default .50); ignores AO |
| Custom | User-adjustable response curve evaluated at projected height/normal values and baked into V |

### Custom response curve (v0.4.0)

Select faces, click the **Custom** button immediately below **Solid Shaded**, then
open **Custom Response Curve** beneath it. The add-on creates a native Blender
**Curve Mapping** widget where you can add/drag points, create S-curves, multiple
highlights, reversals and sharp transitions. The horizontal axis is the computed
projection/lighting intensity (0–1); vertical axis is the UV Y value used to
sample the selected gradient band.

- Click **Custom** once to create the scene's editable curve (it starts as a
  gentle S-shape) and shade the selected faces.
- Adjust the curve's control points in the N-panel.
- **Click Custom again to rebake** the changed profile to selected faces.
  The curve is not a live shader; existing UVs don't update until reapplied.
- **Reset Curve to Linear** restores a straight diagonal ramp. Reapply Custom
  afterward to update UVs.
- The curve is stored with the Blender scene in an internal node group. It is
  independent of the exported material, so exported assets still use one
  gradient image, one material and standard UV coordinates.
- Curve outputs may go outside 0–1 when Repeat or Mirror UV boundaries are
  enabled. Clamp limits the final UV to 0–1.
- Each click of Custom uses the current Selection / Connected Islands / Object
  bounds, projection direction, chosen colour index and ambient occlusion.

This is a **material-response curve** using Blender's built-in CurveMapping
editor. It is similar to editing an animation F-curve, but does *not* animate
anything or require keyframes.

Projection uses world coordinates, including non-applied object transforms.
Selection bounds are measured per selected object, regardless of its position
in the scene. **Connected Islands** gives each edge-connected selected component
its own height range. **Object** uses full object height. A horizontal region
with no height range falls back to normal lighting. Height influence (Advanced)
controls height vs normal lighting; 100% height maps the full selection from
bottom to top (before AO and profile shaping).

### Projection modes (v0.2.0)

**Default: Bounds = Selection; Projection = Top Down (+Z).** The selected
faces are normalized to their own height range (with optional normal lighting).
Projection is evaluated when you click a material button; switching modes alone
never modifies UVs.

- **Top Down (+Z)**: Original world-space Z height and normal lighting. Use for
  environments, floating assets, stonework and most props.
- **Screen (View)**: V follows projected screen Y from the *currently active
  3D viewport*, including perspective. Surface-facing shading uses the view
  direction. Rotate the view to your desired angle and apply; screen projection
  cannot be calculated without a 3D viewport. UVs are baked, not dynamic.
- **Topology Flow**: Finds open ends of the selected connected surface and
  measures shortest distances **along mesh edges**, making the gradient travel
  around bent sleeves, hoses, pipes, and curved strips. With two open loops,
  the lower one along their dominant axis is the start. With one opening, that
  boundary is the start. If there are no useful openings, the tool falls back
  to the lowest end along the mesh's longest axis. Use **Flip Y** to reverse
  the flow after applying. Each disconnected selected island is processed
  independently in this mode, even with Selection bounds.
- **World X / World Y**: Project along an alternative world axis, useful for
  side-facing walls, pillars, mechanical components and directional shading.
- **Object Local Z**: Use the object's own up axis; ideal for rotating identical
  assets while retaining their local gradient orientation.
- **Radial (XY)**: Gradient by distance from the selected surface's world-XY
  centre. Useful for circular patches, concentric details and rounded forms.
  This is radial distance, **not** cylindrical angle mapping.

The projection is still UV-based and uses your chosen material profile. Topology
Flow is a geodesic edge-distance *approximation*, not a full seam-aware UV
unwrapper, and complicated sleeve branches can require separate face selections.

All profiles use standard UV coordinates on the **GradientUV** layer. Existing
UV maps remain intact; the first application copies the prior active UV layer
into the new one so unselected faces retain their coordinates. The dedicated
layer is set active and render-active for export. UV tools use GradientUV when
present, otherwise the active UV map.

## UV Adjustments

| Brightness (left) | Contrast (right) |
|---|---|
| Lighten 10% (+.10 V) | Increase 10% (110% about selected mean) |
| Lighten 1% (+.01 V) | Increase 1% (101% about selected mean) |
| Darken 1% (−.01 V) | Decrease 1% (99% about selected mean) |
| Darken 10% (−.10 V) | Decrease 10% (90% about selected mean) |

Flip Y (1 − V) occupies a full-width row below the Brightness and Contrast
controls. **Flatten Y was removed from the panel** because Solid Shaded already
provides a one-click uniform tone; the legacy `FLAT` operator is still available
for scripts that need to preserve the existing Y average. With **Clamp**, UV Y values stay within [0,1]; Repeat and Mirror deliberately retain out-of-range Y values. The band picker
changes U only on already-mapped faces. Normalize Y (Advanced) remaps selected
min/max V to 0/1 unless already flat. Brightness is relative to the full texture
height, not a percentage of the current V. Contrast scales deviations from
the selected mean, preserving that mean unless values are clipped.

## Scroll adjustment shortcuts (v0.3.0)

Press **Ctrl+Alt+W** in the 3D Viewport while editing selected mesh faces, or
click **Scroll Adjust (Ctrl+Alt+W)** in the N-panel. The temporary modal tool
captures wheel events only until you confirm or cancel:

| Input (while tool active) | Action |
|---|---|
| Mouse wheel | Brightness ±10% per notch |
| Shift + wheel | Brightness ±1% per notch |
| Ctrl + wheel | Contrast ±10% per notch |
| Ctrl + Shift + wheel | Contrast ±1% per notch |
| Enter or left-click | Confirm |
| Escape or right-click | Cancel and restore UV Y and AO bookkeeping |

Scrolling up brightens/increases contrast; down darkens/decreases contrast.
**Outside this temporary mode**, wheel zoom works normally. The keyboard
shortcut can be remapped in Blender's Keymap preferences (add-on keymap, Mesh).

## Vertical UV boundary mode (v0.3.0)

Below the adjustments, **UV Y Boundary** offers:

- **Clamp** (default): Y edits stay in 0–1; the material's image node extends
  the edge colour when out of bounds.
- **Repeat**: Y may extend beyond 0–1 in either direction and the single atlas
  repeats vertically. You can keep brightening or expanding contrast instead
  of running into a clamp. U remains at the chosen band's centre.
- **Mirror**: Y may extend beyond 0–1, but the next cycle reads the gradient
  backwards; useful for mirrored metal highlights without a hard colour jump.

The image texture extension is kept in sync for the atlas's generated shared
material, including when switching modes on an already-assigned map. Since
Blender's repeat texture setting repeats **both** axes, it's important to keep
U inside the chosen band; Gradient Mapper does this automatically, but manual
U edits crossing atlas edges can sample other bands. **Repeat** may produce a
visible seam if the gradient is bright at one edge and dark at the other;
**Mirror** avoids an abrupt end-to-start jump for continuous ramps. This is
not a physically-based wrap shader: it's standard texture address mode.

Changing Clamp/Repeat/Mirror does not destructively rewrite existing UVs.
Subsequent brightness/contrast edits use the currently chosen boundary rule.

## Ambient Occlusion

Uses deterministic cosine-weighted BVH hemisphere raycasts in world space.
Default strength .35, radius .25 Blender units, 32 samples, normal bias .0001,
distance falloff and two smoothing passes. Self occlusion includes the edited
mesh, even unselected visible faces. Scene occlusion optionally includes
other visible mesh objects, evaluated with modifiers outside Edit Mode.
Smoothing follows selected face edges and avoids averaging dissimilar normals.

AO is stored as a per-corner UV displacement; Recalculate AO removes the
previous displacement and applies fresh occlusion, rather than accumulating
it. Solid/flattened regions are skipped. Disabling AO and recalculating restores
the underlying profile to the extent supported by clamp/rounding and manual
edits. UV operations maintain AO bookkeeping. External UV edits are interpreted
relative to the previous offset; reapply the material if you want to reset it.

## Limitations

- This is static baked shading, not real Fresnel/specular reflections or PBR.
- UV Y is linearly interpolated across triangles. Dense enough geometry is
  required for narrow highlights, repeated metallic folds, hard toon bands
  and small contact shadows. No topology is changed automatically.
- The sharp new quadratic Metallic/Glossy highlights may be absent on a
  single quad: add mesh rings or subdivide deliberately before applying.
- Custom Curve edits are only applied when you click Custom again. In particular,
  they are not real-time view-dependent specular effects.
- Scene AO can be expensive for many meshes or samples; start with self AO.
  Hidden edit faces are excluded from the raycast mesh. Edit-mode modifier
  output and custom split normals are not evaluated.
- Multi-object Edit Mode processes each unique mesh once; linked mesh instances
  share UV data. Make data single-user when instance-specific world shading
  is needed.
- Loading an atlas and selecting a band does not replace an existing material
  on faces; apply a material profile to bind the newly loaded image.
- Ctrl+Z is enabled on mesh-editing operators; interactive UI undo and the
  panel layout have not been manually verified in a running GUI.

## Demo and testing

The older v0.1.0 companion demo .blend shows the original seven profiles,
two independent floating-island gradients, and a floor/wall AO corner. That
scene was **not rebuilt** with the new v0.4.0 glossy/metallic profiles. The generated texture is packed.

Previous v0.1.1 headless Blender 4.3.2 tests exercised registration, atlas generation/packing,
PNG export/import, selected face isolation, all seven profiles, index, tone and contrast
operations, selection/island bounds and repeatable scene AO. Rendered the demo using Cycles for a visual check. Other
Blender versions are not certified.

Created by [Aisjam](https://aisjam.com.au/).

### v0.2.0 verification

- Portable projection-math tests run without Blender: bent sleeve flow, planar
  quad fallback and screen projection in clip space.
- Blender regression tests have been extended for the preset and Topology Flow.
- Blender 4.3+ interactive GUI runtime testing for v0.2.0 is still pending.

### v0.3.0 verification

- Pure Python UV transformation tests cover 1%/10% brightness and contrast,
  unbounded repeat/mirror coordinates, flip and normalize.
- Blender regression tests include vertical texture extension synchronisation,
  wrapped UV offsets, and new axis/radial projections, but must still be run
  inside Blender before marking 0.3.0 as Blender-verified.
- The Scroll Adjust modal operator and Ctrl+Alt+W keymap require an interactive
  Blender viewport test; this environment does not have Blender installed.

### v0.4.0 verification

- Pure-Python regression tests cover the new quadratic highlights and preserve
  the exact former Metallic/Glossy mathematical behaviours under their new
  names: Folded Metal and Soft Highlight.
- Blender regression tests have been extended for the Custom curve node, reset,
  mapped-curve evaluation and reapplication, but have **not yet** been run in
  Blender in this environment. N-panel curve editing requires GUI verification.